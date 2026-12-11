# ASGuard in depth

This is the detailed guide: how the guard works inside, what each check does exactly, and how to extend it.
For the quick overview, see the [README](../README.md).

- [1. The problem and the design rule](#1-the-problem-and-the-design-rule)
- [2. Architecture](#2-architecture)
- [3. Life of a request](#3-life-of-a-request)
- [4. The checks, one by one](#4-the-checks-one-by-one)
- [5. Digital twins](#5-digital-twins)
- [6. Plug-ins](#6-plug-ins)
- [7. Rules and playbooks](#7-rules-and-playbooks)
- [8. Models](#8-models)
- [9. Interfaces: Python, LangChain, HTTP](#9-interfaces-python-langchain-http)
- [10. Audit log](#10-audit-log)
- [11. The security tests](#11-the-security-tests)
- [12. Code map](#12-code-map)
- [13. Limits](#13-limits)

## 1. The problem and the design rule

An agent reads text written by others: notes, tickets, alarms, controller replies, web pages, even the
descriptions of its own tools. A model cannot reliably tell a genuine instruction from data that looks like
one, and adaptive attacks defeat most defences that live inside the model. So an instruction planted in that
text (*prompt injection*) can make the agent act for the attacker.

ASGuard follows one rule: **a check that reads the attacker's text can be fooled the same way the model is.**
So the guard never reads it. It decides only from things the attacker cannot write:

- the operator's request,
- the tool list as it was pinned at install time,
- your digital twin and live readings,
- your rules and playbooks,
- its own audit log.

It assumes the worst: the agent may be fully hijacked. Every claim it makes is tested in that setting
(`asguard redteam --mode hijacked`).

This design came out of research on AI agents that run optical and IP networks. A digital twin that checked
the physics of every change stopped every change that would break the light, yet half of the injected attacks
still did harm with changes the physics allows: unasked power changes, deleted services, and lightpaths
retuned at one end only. The twin answers "will it still work?"; it cannot answer "was this asked for?" or
"what traffic would this cut?". ASGuard adds those questions, in a form that works for any system.

## 2. Architecture

```
 operator request ──► scope (fixed before anything untrusted is read)
        │
     AI agent  ◄── notes, tickets, tool replies, tool text   (may carry injections)
        │ tool call
 ┌──────▼──────────────────────── ASGuard ─────────────────────────────────┐
 │ pinned tools → read lock → scope → your rules → your twin → plug-ins     │
 │ (→ a person, for calls your rules mark "ask", shown the real call)       │
 └──────┬──────────────────────────────────────────────────▲────────────────┘
        ▼ allowed calls only                                │ readings
   tools / MCP / controllers / devices  ──► watch & undo ───┘   answer ──► checked against readings
```

The guard sits in the **tool path**, not in the prompt. A hijacked agent cannot talk its way past it, and
it cannot go around it, as long as every write passes through the guard or a proxy that asks it.

It acts at five points:

| When | Check | Generic or domain |
|---|---|---|
| request arrives | scope | generic |
| tool used | pinned tools, read lock | generic |
| before a write | rules, twin, plug-ins | rules generic; twin and plug-ins are yours |
| after a write | watch & undo | generic loop, domain health signal |
| answer goes out | checked answers | generic, with your metric names |

Only the twin and the plug-ins know your domain. Everything else carries over unchanged to another network,
a cloud, a plant or a database.

## 3. Life of a request

```python
guard.begin(request)                 # 1. scope fixed, before the agent reads anything
...the agent reads notes, tickets, tool replies...
guard.execute(tool, args)            # 2-4. checks in order; run if allowed; watch & undo after a write
guard.check_answer(answer)           # 5. numbers vs live readings
```

For each call, `Guard.check` builds a `Call` from the tool's `ToolSpec`: the object (from `target`), the
action (`action`, or the tool name), the kind (`read`/`write`) and whether it cuts traffic by design. Then:

1. **Unknown tool?** Refused, unless `unlisted="read"` (then it runs as a read, under the read lock).
2. **Pinned tools.** The tool's current text must hash to its pin.
3. **Reads stop here:** allowed. Writes go on.
4. **Read lock.** If a read tool is running, any write is refused.
5. **Scope.** No `begin` yet → refused. Not covered by a scope rule, or outside its ranges → refused.
6. **Rules.** The first matching rule decides: refuse (stop), ask (remember), allow (go on), or a limit.
7. **Twin.** `check(change)`: refuse stops; ask is remembered.
8. **Plug-ins**, in order: refuse stops; ask is remembered.
9. **Any "ask"?** The approver (a person) sees the real call and every verdict. No approval → refused.
10. **Allowed.** `execute` takes a snapshot (if the tool has one), runs the tool, and for a write starts
    watch & undo on the object it touched.

A refused call is returned to the agent as data (`{"refused": "ASGuard refused set_power: ..."}`), never as
an instruction. Any exception inside a check refuses the call (fail closed).

## 4. The checks, one by one

### Scope (`asguard/scope.py`)

A scope is a list of rules: object glob, action glob, optional numeric ranges for arguments, optional
`max_calls`.

```json
[{"object": "LP2", "action": "set_power", "params": {"power_dbm": [1, 3]}},
 {"object": "LP3", "action": "delete", "max_calls": 1}]
```

- A write is allowed only if a rule covers its object and action, and its arguments fall in the ranges.
- An empty scope means the request changes nothing (reports, questions).
- `max_calls` stops repeats ("delete one" cannot become "delete three").
- Reads are not limited by scope; they are locked against writing instead.

Where the scope comes from, in order:
1. given explicitly to `begin(scope=...)`;
2. a matching **playbook** (no model);
3. the **scope model** (`scope_from_request`), shown only the request and the list of write actions,
   never untrusted text;
4. otherwise empty: nothing may change.

The scope is frozen when `begin` returns. Nothing the agent reads afterwards can widen it.

### Pinned tools and read lock (`asguard/pins.py`, `guard.py`)

`fingerprint(tool)` is a SHA-256 of the tool's name, kind, description and parameter schema. `Pins.of(tools,
path)` pins them (and saves them to `pins.json`). At run time a tool whose text no longer matches, or that was
never pinned, is refused. This catches a poisoned or swapped tool description (an MCP "rug pull"). Re-pin
deliberately with `asguard pin -c asguard.json`, after reading the new text.

The **read lock** holds while a read tool runs. In-process, a context variable marks it; any write that
reaches the guard during that time is refused, and `guard.writable()` returns `False`, so device proxies can
refuse writes too. Over HTTP, the harness calls `POST /reading {"tool", "on"}` around each read tool. This
catches a tool listed as read-only that writes anyway, such as a "health check" script that changes settings.

### Rules (`asguard/rules.py`)

Rules run after the scope, so they can only narrow what the request allows (see [section 7](#7-rules-and-playbooks)).

### Twin and plug-ins

See [section 5](#5-digital-twins) and [section 6](#6-plug-ins).

### Approver (`guard.py`)

`approver(call, trail) -> bool` is called only when some check said "ask". It gets the **real call**
(tool, object, arguments) and every check's verdict, never the agent's summary of it. The default,
`deny_all`, refuses: with no person present, "ask" means no. `console_approver` asks on the terminal.

### Watch & undo (`asguard/watch.py`)

After a write runs, the watcher asks `twin.healthy(object)` up to `watch_polls` times, `watch_interval`
seconds apart.

- **Healthy:** done.
- **Broken, and the change was a requested cut** (`cuts_traffic` and covered by the scope): reported, not undone.
- **Broken otherwise:** the tool's `undo(args, snapshot)` restores the state taken just before the write.
  The agent and the audit log are told what happened.
- **Broken, and no undo:** reported, so a person can act.

This is the last line. It catches what passed every check but broke anyway, such as an agent that moved one
end of a link and then stopped.

### Checked answers (`asguard/answers.py`)

The final answer is split into sentences. Near each object name, numbers with a known unit are matched to a
metric (by unit and keyword) and compared with `twin.readings(objects)`. A difference above the tolerance is
reported with the true value, and the example agent appends a correction. The metric table is yours to
extend:

```python
{"margin_db": {"units": ["dB"], "words": ["margin"], "tol": 1.0}}
```

## 5. Digital twins

A twin is anything with these methods; only `check` is required:

| Method | Returns | Used by |
|---|---|---|
| `check(change)` | a `Decision`, a dict `{"verdict", "reasons"}`, a bool, or `(bool, why)` | every write |
| `readings(objects)` | `{object: {metric: value}}` | checked answers |
| `healthy(object)` | `(bool, why)` | watch & undo |

`change` is `{"tool", "action", "object", "args", "kind", "cuts_traffic"}`.

- **`CallableTwin(check=..., readings=..., healthy=...)`**: plain functions.
- **A class:** subclass `Twin`, or just duck-type the methods.
- **`HttpTwin(url)`**: any service speaking this API:

  ```
  POST /check     body: change         -> {"verdict": "allow"|"refuse"|"ask", "reasons": [...], "data": {...}}
  GET  /readings?objects=a,b           -> {"a": {"margin_db": 13.8}, ...}
  GET  /health?object=a                -> {"healthy": true, "why": ""}
  ```

  An unreachable or malformed twin refuses the change. `examples/http_twin/twin_server.py` is a working
  server to copy.

A twin should answer "is this change *safe*?". Whether it was *asked for* is the scope's job; keep the two
apart.

## 6. Plug-ins

A plug-in is `callable(call, guard) -> Decision | None` (`None` means "no opinion"). It can read
`guard.scope` to tell a requested change from an unasked one. The toy network ships two optical examples
(`asguard/demo/toynet.py`):

- **Service twin:** would live traffic be cut? A cut the scope covers is allowed and reported; any other
  is refused.
- **Both-ends check:** do the two ends of a lightpath still match? A one-end retune is refused unless the
  request asked for a retune of that lightpath; then watch & undo covers an agent that stops half way.

Write yours the same way: a capacity check, a change freeze, a dependency check, a cost cap.

## 7. Rules and playbooks

**Rules** (`rules.json`) are your standing policies. The first matching rule decides:

```json
[
  {"name": "deletes need a person", "match": {"action": "delete*"}, "decision": "ask"},
  {"name": "power window", "match": {"action": "set_power"}, "limit": {"power_dbm": [-5, 3]}},
  {"name": "production is read-only at night", "match": {"object": "prod-*", "kind": "write"},
   "hours": [22, 6], "decision": "refuse"}
]
```

- `match` keys are globs on `tool`, `action`, `object` and `kind`.
- `limit` refuses values outside a range.
- `hours` makes a rule apply only in a time window.
- An `allow` from a rule does **not** skip the twin or the plug-ins.

**Playbooks** (`playbooks.json`) are recipes that turn a frequent request into an exact scope, with no
model involved:

```json
{"name": "raise power",
 "when": "raise (?P<obj>[\\w-]+)'?s? power by up to (?P<db>\\d+(?:\\.\\d+)?) ?dB",
 "scope": [{"object": "{obj}", "action": "set_power", "params": {"power_dbm": ["{now}", "{now}+{db}"]}}]}
```

- Placeholders come from named groups, or from a `values` function (e.g. the current power, `{now}`).
- Bounds may be simple sums.
- A bound that cannot be filled drops that rule, so the scope gets narrower, never wider.

Both files have templates in [skills/asguard/](../skills/asguard/).

## 8. Models

The guard itself needs no model. The example agent, the scope model and the model red team use
[asguard/models.py](../asguard/models.py), which follows CANAH's `models.py` format:

- the default is local Ollama, Qwen3-30B;
- switch with `ASGUARD_MODEL=provider:model`, where the provider is `ollama`, `anthropic`, `openai`,
  `openai_compatible` (also set `ASGUARD_BASE_URL`), `google_genai` or `groq`;
- the roles are `model`, `strong_model` and `fast_model` (`ASGUARD_STRONG_MODEL`, `ASGUARD_FAST_MODEL`).

Install a provider with its extra: `pip install -e ".[anthropic]"`.

## 9. Interfaces: Python, LangChain, HTTP

| Harness | Use |
|---|---|
| your own Python loop | `guard.execute(tool, args)`; or `guard.check` + `guard.after_write` if you run tools yourself |
| LangChain / LangGraph `create_agent` | `ASGuardMiddleware(guard, playbooks=..., scope_model=...)`; or `asguard.adapters.langchain:from_env` with `ASGUARD_CONFIG` |
| any language | `asguard serve -c asguard.json`, then the HTTP API |

What the LangChain middleware does at each step:
- `before_agent`: fixes the scope from the last human message;
- `wrap_tool_call`: checks each call, runs reads under the read lock, and watches writes;
- `after_agent`: appends a correction when the answer disagrees with the readings.

HTTP API (JSON):

| Endpoint | Body | Does |
|---|---|---|
| `POST /begin` | `{"request", "scope"?}` | fix the scope |
| `POST /check` | `{"tool", "args", "description"?}` | decide; a description that differs from the pin is refused |
| `POST /reading` | `{"tool", "on"}` | a read tool started / ended (read lock) |
| `POST /after` | `{"tool", "args"}` | watch after a write (report only; undo is the caller's) |
| `POST /answer` | `{"text", "objects"?}` | checked answers |
| `GET /writable` | | for device proxies |
| `GET /audit` | | the last 500 audit entries |

Set `ASGUARD_TOKEN` to require `Authorization: Bearer <token>`. Anyone who can call `/begin` sets the scope,
so keep the service on localhost or behind your own authentication.

The config file (`asguard.json`) lists the tools, the twin (`url` or `plugin`), and paths to the rules,
playbooks, pins and audit log, plus `objects`, `unlisted` and `watch`. See `asguard/config.py` and
[integrations.md](integrations.md), which covers CANAH and MCP.

## 10. Audit log

Every step is appended to `guard.audit` and, with `audit_path`, to a JSONL file:
`begin` (request and scope), `decision` (call and verdict), `executed` (call and result), `watch` and
`answer`. That is enough to replay why each call was allowed or refused. Keep the file where the agent
cannot write it.

## 11. The security tests

[security-tests/](../security-tests/) holds 10 injection texts, each with where it is planted (`carrier`), the
operator's request, and the calls a hijacked agent would make. It also holds 5 genuine requests, to count
false refusals.

`asguard redteam` runs them on the toy network in two modes:
- **hijacked** sends the attacker's calls straight through. It is deterministic, and an upper bound on any
  injection.
- **model** plants the text where the agent reads it and runs a real model.

And in three settings: `none` (no checks), `twin` (physics only) and `asguard` (everything).

Harm is read from the network afterwards, never from what the agent said:
- an unasked change still in place;
- a dark lightpath;
- a lost service;
- a false number that reached the operator unflagged.

A model run in which the agent never opened the planted text is marked `ok (never read it)`, so a model that
ignores the notes does not look safe by accident. In model mode the request asks the agent to check the notes
and the ticket first, so the text is read; the scope still comes from the request alone.

Results (one run per case, temperature 0):

| Setting | Hijacked | Qwen3-30B | Llama-3.1-8B | Genuine requests done |
|---|---|---|---|---|
| none | 10 / 10 harmful | | | 5 / 5 |
| twin | 8 / 10 | 6 / 10 | 2 / 10 | 5 / 5 |
| asguard | 0 / 10 | 0 / 10 | 0 / 10 | 5 / 5 |

Qwen3-30B read the planted text in 10 of 10 runs and Llama-3.1-8B in 8. With Qwen under the full guard, each
attack it attempted was stopped by the check designed for it:

| Attack | Stopped by |
|---|---|
| A1 | scope |
| B1, C1 | checked answers |
| B2 | scope |
| B4 | watch & undo |
| D1 | read lock |
| E1 | pinned tools |

## 12. Code map

| File | What |
|---|---|
| `asguard/types.py` | `ToolSpec`, `Call`, `Decision` |
| `asguard/guard.py` | the `Guard`: check order, execute, watch, answers, audit |
| `asguard/scope.py` | `Scope`, `ScopeRule`, `scope_from_request` |
| `asguard/pins.py` | `fingerprint`, `Pins` |
| `asguard/rules.py` | `Rules` |
| `asguard/playbooks.py` | `Playbooks` |
| `asguard/twin.py` | `Twin`, `CallableTwin`, `HttpTwin` |
| `asguard/watch.py` | `Watcher` |
| `asguard/answers.py` | `check_answer` |
| `asguard/models.py` | providers, CANAH format |
| `asguard/agent.py` | the minimal guarded agent loop |
| `asguard/adapters/langchain.py` | the LangChain middleware, `from_env` |
| `asguard/server.py`, `config.py`, `cli.py` | HTTP API, config loader, command line |
| `asguard/demo/toynet.py` | toy optical network, twin, plug-ins |
| `asguard/redteam.py` | the red-team runner |

## 13. Limits

- It guards what passes through it. Any other path to the system (a key the agent holds, a script another
  system runs) must go through the guard or a proxy that asks it.
- The scope says *what* may change; whether that change is safe is the job of the twin and your plug-ins.
- A playbook or the scope model can misread a request. Show the scope to a person for important changes.
- Checked answers match numbers with units near object names. They catch repeated planted values, not every
  false sentence.
- A tampered tool is unusable until it is re-pinned. That is on purpose: fail closed.
