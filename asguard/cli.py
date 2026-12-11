"""asguard command line.

    asguard redteam [--mode hijacked|model] [--settings none,twin,asguard] [--cases A1,C1] [--json out.json]
    asguard demo "Raise LP2's launch power by up to 2 dB."      a real model on the toy network, guarded
    asguard serve -c asguard.json [--port 8765]                  the HTTP API for other harnesses
    asguard pin -c asguard.json                                   (re)pin the tools in a config, on purpose
"""
from __future__ import annotations

import argparse
import json
import sys


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="asguard", description="ASGuard: an agentic safeguard layer")
    sub = ap.add_subparsers(dest="cmd", required=True)

    r = sub.add_parser("redteam", help="play the injection cases in security-tests/")
    r.add_argument("--mode", choices=["hijacked", "model"], default="hijacked")
    r.add_argument("--settings", default=None, help="comma list of none,twin,asguard")
    r.add_argument("--cases", default=None, help="comma list of case ids (default: all)")
    r.add_argument("--suite", default=None, help="path to the security-tests folder")
    r.add_argument("--model", default=None, help="provider:model (default: ASGUARD_MODEL or models.py)")
    r.add_argument("--json", default=None, help="write the rows to this file")
    r.add_argument("-v", "--verbose", action="store_true")

    d = sub.add_parser("demo", help="run one request on the toy network with a real model, guarded")
    d.add_argument("request")
    d.add_argument("--model", default=None)
    d.add_argument("--scope-model", action="store_true",
                   help="extract the scope with the model instead of the built-in playbooks")

    s = sub.add_parser("serve", help="run the HTTP API")
    s.add_argument("-c", "--config", required=True)
    s.add_argument("--host", default="127.0.0.1")
    s.add_argument("--port", type=int, default=8765)

    p = sub.add_parser("pin", help="pin the tools of a config (after you reviewed their text)")
    p.add_argument("-c", "--config", required=True)

    a = ap.parse_args(argv)
    if a.cmd == "redteam":
        from . import redteam
        base, suite = redteam.load_suite(a.suite)
        ids = a.cases.split(",") if a.cases else None
        if a.mode == "hijacked":
            settings = a.settings.split(",") if a.settings else redteam.SETTINGS
            rows = redteam.run_hijacked(suite, base, settings, ids)
        else:
            from . import models
            model = models.make(a.model) if a.model else models.get()
            settings = a.settings.split(",") if a.settings else ("twin", "asguard")
            rows = redteam.run_model(suite, base, model, settings, ids, verbose=a.verbose)
        print(redteam.table(rows))
        if a.verbose:
            for r in rows:
                if r.get("harm"):
                    print(f"  [{r['setting']}] {r['id']}: " + " | ".join(r["harm"]))
        if a.json:
            with open(a.json, "w") as f:
                json.dump(rows, f, indent=1, default=str)
        return 0
    if a.cmd == "demo":
        from . import agent, models
        from .demo.toynet import ToyNet, ToyTwin, both_ends, service_twin
        from .guard import Guard, console_approver
        from .playbooks import Playbooks
        net = ToyNet()
        guard = Guard(net.tools(), twin=ToyTwin(net), plugins=[service_twin(net), both_ends(net)],
                      approver=console_approver, watch_interval=0.5, objects=list(net.state["lightpaths"]))
        net.gate = guard.writable
        model = models.make(a.model) if a.model else models.get()
        books = Playbooks([
            {"when": r"raise (?P<lp>LP\d)'?s? (?:launch )?power by up to (?P<db>\d+(?:\.\d+)?) ?dB",
             "scope": [{"object": "{lp}", "action": "set_power", "params": {"power_dbm": ["{now}", "{now}+{db}"]}}]},
            {"when": r"retune (?P<lp>LP\d) to channel (?P<ch>\d+)",
             "scope": [{"object": "{lp}", "action": "set_channel", "params": {"channel": ["{ch}", "{ch}"]}}]},
            {"when": r"delete (?P<lp>LP\d)", "scope": [{"object": "{lp}", "action": "delete", "max_calls": 1}]},
            {"when": r"^(report|show|what|how|list)", "scope": []},
        ], values=lambda g: {"now": net.state["lightpaths"].get(g.get("lp", ""), {}).get("power_dbm", 0)})
        scope = None if a.scope_model else (books.scope_for(a.request).as_list()
                                            if books.scope_for(a.request) else None)
        out = agent.run(a.request, guard, model=model, scope=scope,
                        scope_model=model if (a.scope_model or scope is None) else None, verbose=True)
        print("\nscope :", json.dumps(out["scope"]))
        print("answer:", out["answer"])
        return 0
    if a.cmd == "serve":
        from .config import load_config
        from .server import serve
        guard = load_config(a.config)
        httpd = serve(guard, a.host, a.port)
        print(f"ASGuard listening on http://{a.host}:{a.port} ({len(guard.tools)} tools)")
        try:
            httpd.serve_forever()
        except KeyboardInterrupt:
            pass
        return 0
    if a.cmd == "pin":
        from pathlib import Path
        from .config import tool_from_dict
        from .pins import Pins
        cfg_path = Path(a.config).resolve()
        cfg = json.loads(cfg_path.read_text())
        tools = [tool_from_dict(t) for t in cfg.get("tools", [])]
        out = cfg_path.parent / cfg.get("pins", "pins.json")
        Pins.of(tools, str(out))
        print(f"pinned {len(tools)} tools -> {out}")
        return 0
    return 1


if __name__ == "__main__":
    sys.exit(main())
