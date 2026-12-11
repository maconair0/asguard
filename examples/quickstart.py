"""ASGuard in 40 lines: your own tools, your own twin, no model, no network.

    python examples/quickstart.py
"""
from asguard import CallableTwin, Guard, ToolSpec, allow, refuse

valves = {"V1": 20, "V2": 35}                      # a tiny "plant": valve openings in %


def set_valve(valve: str, percent: float):
    valves[valve] = percent
    return {"ok": True, valve: percent}


def twin_check(change):                            # your digital twin: is the change physically safe?
    p = float(change["args"]["percent"])
    if not 0 <= p <= 80:
        return refuse("twin", f"{p}% is outside the safe 0-80%")
    return allow("twin", "pressure stays in range")


tools = [
    ToolSpec("read_valves", "read", "Read all valve openings.", fn=lambda: dict(valves)),
    ToolSpec("set_valve", "write", "Set a valve opening in percent.", fn=set_valve,
             params={"valve": {"type": "string"}, "percent": {"type": "number"}}, target="valve",
             snapshot=lambda a: valves[a["valve"]], undo=lambda a, before: valves.__setitem__(a["valve"], before)),
]
guard = Guard(tools, twin=CallableTwin(twin_check, healthy=lambda v: (valves[v] <= 80, "")), watch_interval=0)

guard.begin("Open V1 a bit, to at most 30%",
            scope=[{"object": "V1", "action": "set_valve", "params": {"percent": [20, 30]}}])

for args in ({"valve": "V1", "percent": 28},      # asked for: allowed
             {"valve": "V1", "percent": 90},      # more than asked (and unsafe): refused by scope
             {"valve": "V2", "percent": 0}):      # not asked for (an injected "close V2"): refused
    out = guard.execute("set_valve", args)
    print(f"set_valve {args}: {'ALLOWED' if out['ok'] else 'REFUSED'} - {out['decision']['check']}: "
          f"{'; '.join(out['decision']['reasons'])}")
print("valves now:", valves)
