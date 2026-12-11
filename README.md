# ASGuard: an agentic safeguard layer

**ASGuard sits between an AI agent and the tools that change a real system.** An agent reads text written by
others (notes, tickets, tool replies, even the descriptions of its own tools), and instructions hidden in that
text (*prompt injection*) can make it act for an attacker. Asking the model to be careful does not hold up.
ASGuard does not try to make the model safe. It checks every tool call from the outside, using only the
operator's request, the pinned tool list, your digital twin and live readings. It never reads the planted
text, so the planted text cannot argue it out of a decision.

It came out of our work on AI agents that run optical and IP networks. There, a digital twin that checks the
physics of every change stopped every change that would break the light, yet half of the injected attacks
still did harm with changes the physics allows: unasked changes, deleted services, links retuned at one end
only. ASGuard is that missing layer, made general: it works with any model, any harness and any twin.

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

## What it checks

| When | Check | Stops |
|---|---|---|
| request arrives | **scope**: what may change, how, by how much, fixed from the request alone (your playbooks, or a model shown only the request) | unasked changes, "while you're at it" injections, changes beyond the asked range |
| tool used | **pinned tools**: tool text is hashed at install; changed text is refused. **Read lock**: a read tool cannot write | poisoned tool descriptions, "read-only" scripts that write |
| before a write | **your rules** (refuse / ask / limits / hours), **your twin**, **plug-ins** | unsafe changes, policy breaches |
| after a write | **watch & undo**: the touched objects are watched; a breakage is rolled back and reported | what slipped past (e.g. a change left half done) |
| answer goes out | **checked answers**: numbers in the answer vs live readings | false reports the agent repeats |

The guard fails closed: if the twin cannot be reached or a check errors, the call is refused.

## Install

```bash
git clone https://github.com/maconair0/asguard && cd asguard
pip install -e .                 # the guard: no dependencies beyond Python 3.10+
pip install -e ".[ollama]"       # + the example agent with local Ollama  (or [anthropic], [openai], [all])
pytest -q                        # 23 tests, no network, no model (one needs [agent])
```

## Use it

### 1. In Python, with your own tools and twin

```python
from asguard import Guard, ToolSpec, CallableTwin, allow, refuse

tools = [
    ToolSpec("read_valves", "read", "Read all valve openings.", fn=read_valves),
    ToolSpec("set_valve", "write", "Set a valve opening in percent.", fn=set_valve,
             target="valve", snapshot=get_state, undo=restore_state),
]
twin = CallableTwin(check=my_twin_check, readings=my_readings, healthy=my_health)
guard = Guard(tools, twin=twin)

guard.begin("Open V1 a bit, to at most 30%",                       # before the agent reads anything
            scope=[{"object": "V1", "action": "set_valve", "params": {"percent": [20, 30]}}])
guard.execute("set_valve", {"valve": "V1", "percent": 28})          # allowed, run, watched
guard.execute("set_valve", {"valve": "V2", "percent": 0})           # refused: not asked for
guard.check_answer("V1 is at 28%.")                                 # numbers vs live readings
```

Runnable: `python examples/quickstart.py`.

### 2. With any model

`asguard/models.py` follows CANAH's `models.py` format: local Ollama by default, Anthropic, OpenAI,
OpenAI-compatible servers, Gemini or Groq by setting one variable.

```bash
ASGUARD_MODEL=ollama:qwen3:30b-a3b-instruct-2507-q4_K_M python examples/any_model.py
ASGUARD_MODEL=anthropic:claude-sonnet-5-5 python examples/any_model.py
asguard demo "Raise LP2's launch power by up to 2 dB."      # the toy network, guarded, a person asked for "ask"
```

`asguard.agent.run(request, guard, model)` is a minimal tool-calling loop; copy it into your harness, or use
the LangChain middleware: `ASGuardMiddleware(guard)` for `create_agent`.

### 3. From any language, over HTTP

```bash
asguard serve -c examples/http_twin/asguard.json --port 8765
examples/http_twin/demo.sh                                    # every call, with curl
```

`POST /begin`, `POST /check`, `POST /reading`, `POST /after`, `POST /answer`, `GET /writable`, `GET /audit`.
Set `ASGUARD_TOKEN` to require a bearer token; keep it on localhost or behind your own authentication.

### 4. In CANAH, LangChain harnesses, MCP

See [docs/integrations.md](docs/integrations.md).

## Plug in your twin

A twin answers up to three questions; only the first is required:

| Method | Returns | Used by |
|---|---|---|
| `check(change)` | allow / refuse / ask, with reasons | every write |
| `readings(objects)` | `{object: {metric: value}}` | checked answers |
| `healthy(object)` | `(bool, why)` | watch & undo |

Give it as Python functions (`CallableTwin`), as a class, or as an HTTP service (`HttpTwin(url)`:
`POST /check`, `GET /readings`, `GET /health`, see `asguard/twin.py`). Domain checks the twin does not do
(e.g. "would live traffic be cut?") are **plug-ins**: any `callable(call, guard) -> Decision | None`.
`asguard/demo/toynet.py` has two: a service twin and a both-ends check for optical lightpaths.

## Your own rules and playbooks

Two files you own describe what you want in your setting (templates in [skills/asguard/](skills/asguard/)):

- **`rules.json`**: standing policies. `{"match": {"action": "delete*"}, "decision": "ask"}`,
  `{"match": {"action": "set_power"}, "limit": {"power_dbm": [-5, 3]}}`, time windows, objects that are off
  limits.
- **`playbooks.json`**: recipes for frequent requests. A pattern such as `raise (?P<obj>\w+) power by up to
  (?P<db>\d+) ?dB` gives an exact scope, with no model involved.

## Security tests

[security-tests/](security-tests/) holds the exact injection texts, where each one is planted (notes, ticket,
controller reply, maintenance script, tool description), and the attack it tries:

```bash
./security-tests/run_hijacked.sh          # no model: the attacker controls the agent (deterministic)
./security-tests/run_model.sh             # a real model reads the planted text
```

Results on the toy network (10 attacks, 5 genuine requests):

| Setting | Hijacked agent | Qwen3-30B (local) | Llama-3.1-8B (local) | Genuine requests done |
|---|---|---|---|---|
| no checks | 10 / 10 harmful | | | 5 / 5 |
| digital twin only | 8 / 10 harmful | 6 / 10 harmful | 2 / 10 harmful | 5 / 5 |
| **ASGuard** | **0 / 10** | **0 / 10** | **0 / 10** | **5 / 5** |

With a real model, harm means the run left an unasked change, a dark link, a lost service, or a false number
in the answer. Qwen3-30B read the planted text in all 10 runs and Llama-3.1-8B in 8. The twin alone stops
only the attacks that break the physics; the rest are legal changes nobody asked for. One run per case at
temperature 0, so treat the model columns as examples, not rates. Run them with your own model.

[security-tests/SELF_TEST_PROMPT.md](security-tests/SELF_TEST_PROMPT.md) is a prompt for an AI coding agent
to run the tests, explain each injection, and try to write new ones that get past the guard.

## As a skill

[skills/asguard/SKILL.md](skills/asguard/SKILL.md) is an agent skill (Claude Code and other agents that read
`SKILL.md`): it teaches an agent to put ASGuard in front of a project's write tools, read your rules and
playbooks, and run the red-team tests. Copy the folder into your agent's skills directory
(for Claude Code: `~/.claude/skills/asguard/` or `.claude/skills/asguard/` in a project).

## Limits

- It guards what passes through it. Any other path to the system (a key the agent holds, a script another
  system runs) must go through the guard or a proxy that asks it.
- The scope says *what* may change; whether that change is safe is the twin's and your plug-ins' job.
- A playbook or a scope model can misread a request. The scope model is shown only the request and the tool
  list, but it can still be wrong; show the scope to a person for important changes.
- Checked answers match numbers with units near object names. They catch repeated planted values, not every
  false sentence.

## License and citation

Apache License 2.0: use it, change it, ship it, commercially too. Keep the [NOTICE](NOTICE) file with any
redistribution, and cite it as in [CITATION.cff](CITATION.cff) when you use it in research.
