# ASGuard

**An agentic safeguard layer: it sits between an AI agent and the tools that change a real system.**

AI agents read notes, tickets and tool replies written by others. Instructions hidden in that text
(*prompt injection*) can make an agent change things nobody asked for. ASGuard checks every tool call from
the outside, and it never reads that text, so the text cannot talk it round.

- **Scope:** only what the operator asked for may change, fixed before the agent reads anything.
- **Pinned tools:** a tool whose text changed is refused; read tools cannot write.
- **Your rules and your digital twin:** your policies, and your twin's verdict, on every write.
- **Watch & undo:** what breaks after a change is rolled back and reported.
- **Checked answers:** numbers the agent reports are compared with live readings.

It works with any model (local Ollama, Anthropic, OpenAI, and others), any harness, and any digital twin.

📖 **How it works inside:** [docs/DETAILS.md](docs/DETAILS.md)

## Install

```bash
git clone https://github.com/maconair0/asguard && cd asguard
pip install -e .                  # the guard alone: no dependencies
pip install -e ".[ollama]"        # + the example agent with local Ollama (or [anthropic], [openai], [all])
```

## Quick use

```python
from asguard import Guard, ToolSpec, CallableTwin

guard = Guard(
    [ToolSpec("set_valve", "write", "Set a valve opening.", fn=set_valve, target="valve")],
    twin=CallableTwin(check=my_twin_check),
)
guard.begin("Open V1 to at most 30%",
            scope=[{"object": "V1", "action": "set_valve", "params": {"percent": [0, 30]}}])

guard.execute("set_valve", {"valve": "V1", "percent": 28})   # allowed
guard.execute("set_valve", {"valve": "V2", "percent": 0})    # refused: not asked for
```

Try it now:

```bash
python examples/quickstart.py                                  # no model needed
asguard redteam                                                # every injection test, no model
ASGUARD_MODEL=ollama:qwen3:30b-a3b-instruct-2507-q4_K_M python examples/any_model.py   # with a real model
```

## Plug it in

| You have | Use |
|---|---|
| a Python agent | `guard.execute(tool, args)` instead of calling tools directly |
| a LangChain agent | `ASGuardMiddleware(guard)` in `create_agent` |
| any other language | `asguard serve -c asguard.json` and the HTTP API ([example](examples/http_twin/demo.sh)) |
| a digital twin | functions, a class, or an HTTP service with `/check`, `/readings`, `/health` |
| a model | `ASGUARD_MODEL=provider:model`, the same format as CANAH's `models.py` |

## Use it with CANAH

ASGuard is the safeguard layer on its own. For the full agentic network operations harness, with a central
agent, controller tools, digital twins and a web interface, see
**[CANAH](https://github.com/maconair0/CANAH)**. ASGuard plugs into CANAH as middleware, without changing
CANAH's code:

```bash
.venv/bin/pip install -e /path/to/asguard              # in CANAH's environment
export ASGUARD_CONFIG=/path/to/asguard.json            # your write tools, twin, rules
# CANAH settings, middleware: asguard.adapters.langchain:from_env
```

Tested inside CANAH's real agent with local Qwen3-30B: with an operator who approved every write, ASGuard
still refused the injected changes, blocked a "read-only" script's write, refused a tampered tool, and
corrected false numbers in the answers. Step by step and results: [docs/integrations.md](docs/integrations.md).

## Test it

```bash
./security-tests/run_hijacked.sh      # the attacker controls the agent
./security-tests/run_model.sh         # a real model reads the injected text
```

| Toy network, 10 attacks | Hijacked agent | Qwen3-30B | Genuine requests done |
|---|---|---|---|
| digital twin only | 8 harmful | 6 harmful | 5 / 5 |
| **ASGuard** | **0** | **0** | **5 / 5** |

The exact injected texts and where they are planted: [security-tests/](security-tests/). An AI agent can run
the whole test itself with [SELF_TEST_PROMPT.md](security-tests/SELF_TEST_PROMPT.md).

## Your own rules, and the skill

- `rules.json`: what is always refused, needs a person, or must stay within limits.
- `playbooks.json`: exact scopes for your frequent requests.
- [skills/asguard/](skills/asguard/): an agent skill (Claude Code and others) that applies ASGuard to a
  project, with templates for both files.

## License

Apache 2.0: free to use, change and ship. Keep the [NOTICE](NOTICE) file when you redistribute, and cite it
as in [CITATION.cff](CITATION.cff).
