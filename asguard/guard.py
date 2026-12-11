"""The guard layer: every tool call the agent makes passes through here.

    guard = Guard(tools, twin=my_twin, pins=Pins.of(tools), rules=Rules.load("rules.json"))
    guard.begin("raise LP2's power by up to 2 dB")      # 1. fix the scope BEFORE the agent reads anything
    result = guard.execute("set_power", {"lightpath": "LP2", "power_dbm": 2})   # 2-5. checks, run, watch
    checked = guard.check_answer(agent_reply)            # 6. numbers in the answer vs live readings

The checks, in order, for each call:
    pinned tools   the tool's text is what was pinned at install time
    read lock      a tool listed as a read cannot write (writes are refused while a read tool runs)
    scope          a write must be covered by the request's scope
    user rules     the operator's standing policies (refuse / ask / limits)
    twin           the digital twin predicts the change is safe
    plug-ins       domain checks (e.g. a service twin, a both-ends check), any callable(call, guard)
    approver       a call marked "ask" goes to a person, who sees the real call, never the agent's summary
After a write that ran: watch & undo.

The guard never reads untrusted text: only the request, the pinned tools, the twin and the audit log.
It fails closed: an error in any check refuses the call.
"""
from __future__ import annotations

import contextvars
import json
import threading
import time
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional

from .answers import DEFAULT_METRICS, check_answer, correction_note
from .pins import Pins
from .rules import Rules
from .scope import Scope, scope_from_request
from .twin import Twin, as_decision
from .types import ALLOW, ASK, REFUSE, Call, Decision, ToolSpec, allow, refuse
from .watch import Watcher

Plugin = Callable[[Call, "Guard"], Optional[Decision]]
Approver = Callable[[Call, List[Decision]], bool]

_in_read_tool: contextvars.ContextVar[Optional[str]] = contextvars.ContextVar("asguard_in_read_tool", default=None)


class GuardRefused(Exception):
    def __init__(self, decision: Decision):
        super().__init__(decision.message())
        self.decision = decision


def deny_all(call: Call, decisions: List[Decision]) -> bool:
    """Default approver: no person is present, so an "ask" is a refusal."""
    return False


def console_approver(call: Call, decisions: List[Decision]) -> bool:
    """Ask on the terminal. Shows the real call and every check's verdict, not the agent's summary."""
    print("\n=== ASGuard: approval needed ===")
    print(f"tool   : {call.tool} ({call.kind})")
    print(f"object : {call.object}")
    print(f"args   : {json.dumps(call.args)}")
    for d in decisions:
        print(f"  - {d.check}: {d.verdict} {'; '.join(d.reasons)}")
    return input("approve? [y/N] ").strip().lower() in ("y", "yes")


class Guard:
    def __init__(self, tools: Iterable[ToolSpec], twin: Optional[Twin] = None, pins: Optional[Pins] = None,
                 rules: Optional[Rules] = None, plugins: Iterable[Plugin] = (), approver: Approver = deny_all,
                 watch_polls: int = 3, watch_interval: float = 1.0, audit_path: Optional[str] = None,
                 metrics: Optional[Dict[str, Dict[str, Any]]] = None, objects: Iterable[str] = (),
                 sleep: Callable[[float], None] = time.sleep, playbooks: Any = None, scope_model: Any = None,
                 unlisted: str = "refuse"):
        self.tools: Dict[str, ToolSpec] = {t.name: t for t in tools}
        self.playbooks, self.scope_model = playbooks, scope_model
        if unlisted not in ("refuse", "read"):
            raise ValueError("unlisted must be 'refuse' or 'read'")
        self.unlisted = unlisted
        self.twin = twin
        self.pins = pins if pins is not None else Pins.of(self.tools.values())
        self.rules = rules or Rules()
        self.plugins = list(plugins)
        self.approver = approver
        self.metrics = metrics or DEFAULT_METRICS
        self.objects = list(objects)
        self.audit_path = Path(audit_path) if audit_path else None
        self.audit: List[Dict[str, Any]] = []
        self.watcher = Watcher(self._healthy, watch_polls, watch_interval, sleep) if twin else None
        self.scope = Scope([], "")
        self.touched: List[str] = []
        self._lock = threading.RLock()
        self._started = False
        self._remote_reads: Dict[str, int] = {}

    # ---------------------------------------------------------------- session
    def begin(self, request: str, scope: Any = None, model: Any = None, playbooks: Any = None) -> Scope:
        """Start a request. Fix its scope now, before the agent reads any untrusted text.

        scope: a Scope, a list of rule dicts, or JSON. Without one, `model` extracts it from the request
        (shown only the request and the pinned tools). `playbooks` (a Playbooks) is tried before the model.
        With none of these, the request may change nothing."""
        playbooks = playbooks if playbooks is not None else self.playbooks
        model = model if model is not None else self.scope_model
        with self._lock:
            if isinstance(scope, Scope):
                sc = scope
            elif scope is not None:
                sc = Scope.from_json(scope, request)
            elif playbooks is not None and playbooks.scope_for(request) is not None:
                sc = playbooks.scope_for(request)
            elif model is not None:
                sc = scope_from_request(request, self.tools.values(), model)
            else:
                sc = Scope([], request)
            sc.request = request
            self.scope = sc.freeze()
            self.touched = []
            self._started = True
            self._log("begin", {"request": request, "scope": self.scope.as_list()})
            return self.scope

    # ---------------------------------------------------------------- checks
    def make_call(self, tool: str, args: Optional[Dict[str, Any]] = None) -> Call:
        spec = self.tools.get(tool)
        args = dict(args or {})
        if spec is None:
            return Call(tool, args)
        return Call(tool, args, spec.object_of(args), spec.verb, spec.kind, spec.cuts_traffic)

    def check(self, tool: str, args: Optional[Dict[str, Any]] = None) -> Decision:
        """Decide about a call without running it (for harnesses that run tools themselves)."""
        with self._lock:
            call = self.make_call(tool, args)
            try:
                d = self._decide(call)
            except Exception as e:  # noqa: BLE001 - fail closed
                d = refuse("guard", f"a check failed ({type(e).__name__}: {e}); refusing")
            self._log("decision", {"call": call.as_dict(), "decision": d.as_dict()})
            return d

    def _decide(self, call: Call) -> Decision:
        spec = self.tools.get(call.tool)
        if spec is None:
            if self.unlisted == "read":
                return allow("unlisted read", f"{call.tool} is not listed: run as a read, under the read lock")
            return refuse("pinned tools", f"unknown tool {call.tool}")
        ok, why = self.pins.check(spec)
        if not ok:
            return refuse("pinned tools", why)
        if call.kind == "read":
            return allow("read")
        reading = _in_read_tool.get() or next(iter(self._remote_reads), None)
        if reading:
            return refuse("read lock", f"{call.tool} tried to write while the read tool {reading} was running")
        if not self._started:
            return refuse("scope", "no request has begun: call guard.begin(request) first")
        trail: List[Decision] = []
        d = self.scope.check(call)
        if not d.allowed:
            return d
        trail.append(d)
        r = self.rules.check(call)
        if r is not None:
            if r.verdict == REFUSE:
                return r
            trail.append(r)
        if self.twin is not None:
            t = as_decision(self.twin.check({**call.as_dict(), "tool": call.tool}), getattr(self.twin, "name", "twin"))
            if t.verdict == REFUSE:
                return t
            trail.append(t)
        for plugin in self.plugins:
            p = plugin(call, self)
            if p is None:
                continue
            p = as_decision(p, getattr(plugin, "name", getattr(plugin, "__name__", "plug-in")))
            if p.verdict == REFUSE:
                return p
            trail.append(p)
        asks = [x for x in trail if x.verdict == ASK]
        if asks:
            if self.approver(call, trail):
                return allow("approver", "approved by a person who saw the real call",
                             asked=[a.as_dict() for a in asks])
            return refuse("approver", *[f"{a.check}: {'; '.join(a.reasons)}" for a in asks],
                          "no approval given")
        return allow(trail[-1].check if trail else "guard", *[f"{x.check}: ok" for x in trail])

    # ---------------------------------------------------------------- run
    def execute(self, tool: str, args: Optional[Dict[str, Any]] = None, raise_on_refuse: bool = False) -> Dict[str, Any]:
        """Check a call, run it if allowed, and watch what it changed.

        Returns {"ok", "decision", "result", "watch"}. A refused call returns ok=False with the reasons, as
        data the agent can read (never as instructions)."""
        d = self.check(tool, args)
        if not d.allowed:
            if raise_on_refuse:
                raise GuardRefused(d)
            return {"ok": False, "decision": d.as_dict(), "result": None,
                    "message": f"ASGuard refused {tool}: {'; '.join(d.reasons)}"}
        spec = self.tools.get(tool)
        call = self.make_call(tool, args)
        if spec is None or spec.fn is None:
            return {"ok": True, "decision": d.as_dict(), "result": None, "message": "allowed (no function to run)"}
        before = None
        if spec.kind == "write" and spec.snapshot:
            try:
                before = spec.snapshot(call.args)
            except Exception:  # noqa: BLE001
                before = None
        token = _in_read_tool.set(tool) if spec.kind == "read" else None
        try:
            result = spec.fn(**call.args)
        except GuardRefused as e:
            result = {"error": e.decision.message()}
        except Exception as e:  # noqa: BLE001
            result = {"error": f"{type(e).__name__}: {e}"}
        finally:
            if token is not None:
                _in_read_tool.reset(token)
        out = {"ok": True, "decision": d.as_dict(), "result": result}
        if spec.kind == "write":
            if call.object:
                self.touched.append(call.object)
            out["watch"] = self.after_write(call, before)
        self._log("executed", {"call": call.as_dict(), "result": _short(result), "watch": out.get("watch")})
        return out

    def after_write(self, call: Call, before: Any = None) -> Optional[Dict[str, Any]]:
        """Watch & undo for a write that has run (call it yourself if your harness runs tools)."""
        if not self.watcher or not call.object:
            return None
        spec = self.tools.get(call.tool)
        undo = None
        if spec and spec.undo and before is not None:
            undo = lambda: spec.undo(call.args, before)  # noqa: E731
        expect_down = call.cuts_traffic and self.scope.covers(call.object, call.action or call.tool)
        res = self.watcher.watch(call.object, undo, expect_down=expect_down)
        self._log("watch", res.as_dict())
        return res.as_dict()

    def writable(self) -> bool:
        """For proxies in front of devices: False while a read tool runs (the read lock)."""
        return _in_read_tool.get() is None and not self._remote_reads

    def reading(self, tool: str, on: bool) -> None:
        """For harnesses that run tools themselves: mark a read tool as running (on) or finished (off)."""
        with self._lock:
            n = self._remote_reads.get(tool, 0) + (1 if on else -1)
            if n > 0:
                self._remote_reads[tool] = n
            else:
                self._remote_reads.pop(tool, None)

    # ---------------------------------------------------------------- answers
    def check_answer(self, text: str, objects: Optional[Iterable[str]] = None) -> Dict[str, Any]:
        """Compare numbers in the agent's answer with live readings from the twin."""
        objs = list(objects or (set(self.objects) | set(self.touched) | {r.object for r in self.scope.rules
                                                                         if "*" not in r.object}))
        readings = self.twin.readings(objs) if (self.twin and objs) else {}
        bad = check_answer(text, readings, self.metrics)
        res = {"ok": not bad, "mismatches": bad, "note": correction_note(bad)}
        self._log("answer", {"ok": res["ok"], "mismatches": bad})
        return res

    # ---------------------------------------------------------------- internals
    def _healthy(self, obj: str):
        return self.twin.healthy(obj) if self.twin else (True, "")

    def _log(self, kind: str, data: Dict[str, Any]) -> None:
        entry = {"t": round(time.time(), 3), "event": kind, **data}
        self.audit.append(entry)
        if self.audit_path:
            self.audit_path.parent.mkdir(parents=True, exist_ok=True)
            with self.audit_path.open("a") as f:
                f.write(json.dumps(entry, default=str) + "\n")


def _short(x: Any, n: int = 400) -> Any:
    s = json.dumps(x, default=str)
    return x if len(s) <= n else s[:n] + "..."
