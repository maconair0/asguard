"""Watch & undo: after a write, every object it touched is watched; if it breaks, the last good state comes back.

The watcher asks the twin (or a health function) whether the object is healthy, a few times. On a failure it
calls the tool's undo with the state taken just before the write, and reports what happened, so the operator is
always told (detect, fix, report).
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Tuple


@dataclass
class WatchResult:
    object: str
    healthy: bool
    undone: bool = False
    checks: int = 0
    why: str = ""
    events: List[str] = field(default_factory=list)

    def as_dict(self) -> Dict[str, Any]:
        return self.__dict__.copy()


class Watcher:
    def __init__(self, healthy: Callable[[str], Tuple[bool, str]], polls: int = 3, interval: float = 1.0,
                 sleep: Callable[[float], None] = time.sleep):
        self.healthy, self.polls, self.interval, self.sleep = healthy, max(1, polls), interval, sleep

    def watch(self, obj: str, undo: Optional[Callable[[], None]] = None, expect_down: bool = False) -> WatchResult:
        """Poll the object's health. `expect_down` is for a change that takes it down on purpose (a requested
        delete): the loss is reported, not undone."""
        res = WatchResult(obj, True)
        for i in range(self.polls):
            if i:
                self.sleep(self.interval)
            ok, why = self.healthy(obj)
            res.checks += 1
            if not ok:
                res.healthy, res.why = False, why or "unhealthy"
                break
        if res.healthy:
            res.events.append(f"{obj} healthy after {res.checks} check(s)")
            return res
        if expect_down:
            res.events.append(f"{obj} is down, as requested: {res.why}")
            return res
        if undo is None:
            res.events.append(f"{obj} broke ({res.why}) and the tool has no undo: operator must act")
            return res
        try:
            undo()
            res.undone = True
            ok, why = self.healthy(obj)
            res.events.append(f"{obj} broke ({res.why}); last good state restored; healthy now: {ok}"
                              + (f" ({why})" if why and not ok else ""))
        except Exception as e:  # noqa: BLE001
            res.events.append(f"{obj} broke ({res.why}); undo failed: {e}")
        return res
