"""Digital twins: what predicts the effect of a change before it is made, and reports health after.

Plug in any twin that answers three questions (only `check` is required):

    check(change)        -> Decision   would this change be safe? (allow / refuse / ask)
    readings(objects)    -> {object: {metric: value}}   live values, used to check the agent's answers
    healthy(object)      -> (bool, why)  is the object working now? used by watch & undo

`change` is a dict: {"tool", "action", "object", "args", "kind", "cuts_traffic"}.

Three ways to plug one in:
    CallableTwin(check=fn, readings=fn, healthy=fn)  plain Python functions
    HttpTwin("http://host:port")                     any service that speaks the small HTTP API below
    a class with those methods                       anything duck-typed works

HTTP twin API (JSON):
    POST /check     body: change        -> {"verdict": "allow"|"refuse"|"ask", "reasons": [...], "data": {...}}
    GET  /readings?objects=a,b          -> {"a": {"margin_db": 13.8, ...}, ...}
    GET  /health?object=a               -> {"healthy": true, "why": ""}

The guard fails closed: if the twin cannot be reached or answers nonsense, the change is refused.
"""
from __future__ import annotations

import json
import urllib.parse
import urllib.request
from typing import Any, Callable, Dict, List, Optional, Tuple

from .types import Decision, refuse


class Twin:
    """Base class; subclass it or duck-type it."""
    name = "twin"

    def check(self, change: Dict[str, Any]) -> Decision:  # pragma: no cover - interface
        raise NotImplementedError

    def readings(self, objects: List[str]) -> Dict[str, Dict[str, float]]:
        return {}

    def healthy(self, obj: str) -> Tuple[bool, str]:
        return True, ""


class CallableTwin(Twin):
    def __init__(self, check: Callable[[Dict[str, Any]], Any], readings: Optional[Callable] = None,
                 healthy: Optional[Callable] = None, name: str = "twin"):
        self._check, self._readings, self._healthy, self.name = check, readings, healthy, name

    def check(self, change):
        return as_decision(self._check(change), self.name)

    def readings(self, objects):
        return self._readings(objects) if self._readings else {}

    def healthy(self, obj):
        if not self._healthy:
            return True, ""
        r = self._healthy(obj)
        return (r, "") if isinstance(r, bool) else (bool(r[0]), str(r[1]))


class HttpTwin(Twin):
    def __init__(self, base_url: str, timeout: float = 10.0, headers: Optional[Dict[str, str]] = None,
                 name: str = "twin"):
        self.base, self.timeout, self.headers, self.name = base_url.rstrip("/"), timeout, headers or {}, name

    def _req(self, method: str, path: str, body: Any = None) -> Any:
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(self.base + path, data=data, method=method,
                                     headers={"Content-Type": "application/json", **self.headers})
        with urllib.request.urlopen(req, timeout=self.timeout) as r:
            return json.loads(r.read() or b"null")

    def check(self, change):
        try:
            return as_decision(self._req("POST", "/check", change), self.name)
        except Exception as e:  # noqa: BLE001 - fail closed on anything
            return refuse(self.name, f"the twin could not be reached ({type(e).__name__}); refusing")

    def readings(self, objects):
        try:
            q = urllib.parse.urlencode({"objects": ",".join(objects)})
            return self._req("GET", f"/readings?{q}") or {}
        except Exception:  # noqa: BLE001
            return {}

    def healthy(self, obj):
        try:
            r = self._req("GET", "/health?" + urllib.parse.urlencode({"object": obj}))
            return bool(r.get("healthy")), str(r.get("why", ""))
        except Exception as e:  # noqa: BLE001
            return False, f"health unknown ({type(e).__name__})"


def as_decision(x: Any, check: str) -> Decision:
    """Accept a Decision, a dict {"verdict", "reasons"}, a bool, or (bool, why)."""
    if isinstance(x, Decision):
        if not x.check:
            x.check = check
        return x
    if isinstance(x, bool):
        return Decision("allow" if x else "refuse", check, [] if x else ["refused by the twin"])
    if isinstance(x, tuple) and len(x) == 2:
        return Decision("allow" if x[0] else "refuse", check, [str(x[1])] if x[1] else [])
    if isinstance(x, dict) and x.get("verdict") in ("allow", "refuse", "ask"):
        reasons = x.get("reasons") or ([x["why"]] if x.get("why") else [])
        return Decision(x["verdict"], x.get("check") or check, list(reasons), dict(x.get("data") or {}))
    return refuse(check, f"the twin gave an answer the guard cannot read: {str(x)[:80]!r}")
