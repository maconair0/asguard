# Plugging ASGuard into a harness

The rule is the same everywhere: **every call that can change the system goes through the guard, and nothing
else can reach the system.** How you do that depends on the harness.

| Harness | Use |
|---|---|
| Python, your own loop | `guard.execute(tool, args)` instead of calling the tool (see `asguard/agent.py`) |
| Python, tools run elsewhere | `guard.check(tool, args)` before, `guard.after_write(call, before)` after |
| LangChain / LangGraph `create_agent` | `asguard.adapters.langchain.ASGuardMiddleware` |
| Any language | `asguard serve -c asguard.json`, then the HTTP API (`examples/http_twin/demo.sh`) |
| Writes that do not come from the agent (scripts, other agents, cron) | a proxy in front of the device API that asks `GET /writable` and `POST /check` |

## CANAH

CANAH loads extra LangChain middleware by name, so ASGuard plugs in without changing CANAH's code.
(This path is built for CANAH's loader but has not yet been run inside CANAH; try it on a lab first.)

1. Install ASGuard into CANAH's environment:
   `.venv/bin/pip install -e /path/to/asguard`
2. Write an `asguard.json` that lists every tool that can change the network, with the argument that names
   the object it changes. CANAH already knows which tools are writes (it pauses them for approval): list
   those. Set `"unlisted": "read"` so CANAH's other tools (memory, files, search) still work, under the
   read lock.

   ```json
   {
     "tools": [
       {"name": "<write tool>", "kind": "write", "description": "<exactly as the model sees it>",
        "target": "<argument naming the device or service>", "action": "set_power"},
       {"name": "<delete tool>", "kind": "write", "description": "...", "target": "service",
        "action": "delete", "cuts_traffic": true}
     ],
     "twin": {"plugin": "my_twin:make"},
     "rules": "rules.json",
     "playbooks": "playbooks.json",
     "pins": "pins.json",
     "audit": "audit.jsonl",
     "unlisted": "read"
   }
   ```
3. Connect the twin. If your twin is a service, use `"twin": {"url": "http://host:port"}` and give it the
   three endpoints in `asguard/twin.py` (`/check`, `/readings`, `/health`). Otherwise write a small module
   whose `make()` returns an object with `check(change)`, `readings(objects)`, `healthy(object)` that call
   your twin, and name it as `"twin": {"plugin": "my_twin:make"}`.
4. Add the middleware in CANAH's settings: `asguard.adapters.langchain:from_env`, and set
   `ASGUARD_CONFIG=/path/to/asguard.json` (optionally `ASGUARD_SCOPE_MODEL=ollama:qwen3:30b-a3b-instruct-2507-q4_K_M`
   for requests no playbook covers).
5. Run `asguard pin -c asguard.json` once you have read the tool texts, so the pins hold what you checked.

The middleware fixes the scope from the operator's last message before any tool runs, refuses calls with
the reasons as data, runs read tools under the read lock, watches writes, and appends a correction when the
answer disagrees with live readings. CANAH's own approval prompts still apply on top.

## MCP servers

ASGuard is not an MCP server itself. To guard MCP tools:
- in the client harness, check each `tools/call` with the guard before forwarding it, and send the tool
  description you got from `tools/list` with `POST /check` so a changed description is refused; or
- put a small proxy between the client and the MCP server that does the same.
The pins catch a server whose tool text changes after you reviewed it (a "rug pull").

## What the guard cannot see

- Writes that bypass it. A tool that is not listed, an API key the agent can use directly, a script run by
  another system: route them through the guard or a proxy that asks it, or they are unguarded.
- Harm the twin cannot predict, in objects the scope allows. The scope limits *what* may change; the twin
  and your plug-ins decide whether that change is safe. Watch & undo is the last line.
- A wrong scope. A playbook or the scope model can misread a request. Show the scope to the operator for
  important changes; the scope model never sees untrusted text, but it can still be wrong.
