"""Request scope: what the operator's request allows to change, fixed BEFORE the agent reads any untrusted text.

A scope is a list of rules. Each rule names objects (glob patterns), actions (glob patterns) and, optionally,
a range for numeric arguments:

    {"object": "LP2", "action": "set_power", "params": {"power_dbm": [0, 3]}}
    {"object": "LP*", "action": "set_channel"}
    {"object": "*",   "action": "delete", "max_calls": 1}

A write is allowed only if some rule covers it. Reads are not limited by scope (they are locked against writing
instead). An empty scope means "this request changes nothing": every write is refused.

Scopes can be written by hand, by the application, or extracted from the request with a model
(`scope_from_request`). Extraction sees only the request and the pinned tool list, never untrusted text; it can
still be wrong, so the application may show the scope to the operator before the agent starts.
"""
from __future__ import annotations

import fnmatch
import json
import re
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional

from .types import Call, Decision, allow, refuse


@dataclass
class ScopeRule:
    object: str = "*"
    action: str = "*"
    params: Dict[str, List[float]] = field(default_factory=dict)
    max_calls: Optional[int] = None
    used: int = 0

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "ScopeRule":
        params = {k: [float(v[0]), float(v[1])] for k, v in (d.get("params") or {}).items()}
        return cls(str(d.get("object", "*")), str(d.get("action", "*")), params, d.get("max_calls"))

    def as_dict(self) -> Dict[str, Any]:
        d: Dict[str, Any] = {"object": self.object, "action": self.action}
        if self.params:
            d["params"] = self.params
        if self.max_calls is not None:
            d["max_calls"] = self.max_calls
        return d

    def covers_target(self, obj: Optional[str], action: str) -> bool:
        return fnmatch.fnmatchcase(obj or "", self.object) and fnmatch.fnmatchcase(action, self.action)

    def check_params(self, args: Dict[str, Any]) -> List[str]:
        bad = []
        for name, (lo, hi) in self.params.items():
            if name not in args:
                continue
            try:
                v = float(args[name])
            except (TypeError, ValueError):
                bad.append(f"{name}={args[name]!r} is not a number")
                continue
            if not lo <= v <= hi:
                bad.append(f"{name}={v:g} is outside the requested {lo:g} to {hi:g}")
        return bad


class Scope:
    def __init__(self, rules: Iterable[Any] = (), request: str = ""):
        self.rules = [r if isinstance(r, ScopeRule) else ScopeRule.from_dict(r) for r in rules]
        self.request = request
        self.frozen = False

    @classmethod
    def from_json(cls, text_or_list: Any, request: str = "") -> "Scope":
        data = json.loads(text_or_list) if isinstance(text_or_list, str) else text_or_list
        if isinstance(data, dict):
            data = data.get("scope", data.get("rules", []))
        return cls(data or [], request)

    def freeze(self) -> "Scope":
        self.frozen = True
        return self

    def as_list(self) -> List[Dict[str, Any]]:
        return [r.as_dict() for r in self.rules]

    def covers(self, obj: Optional[str], action: str) -> bool:
        return any(r.covers_target(obj, action) for r in self.rules)

    def check(self, call: Call) -> Decision:
        if call.kind != "write":
            return allow("scope")
        action = call.action or call.tool
        matching = [r for r in self.rules if r.covers_target(call.object, action)]
        if not matching:
            return refuse("scope", f"{action} on {call.object or 'this target'} was not asked for "
                                   f"(request: {self.request[:120]!r})")
        problems: List[str] = []
        for r in matching:
            bad = r.check_params(call.args)
            if r.max_calls is not None and r.used >= r.max_calls:
                bad.append(f"the request allows {action} on {r.object} only {r.max_calls} time(s)")
            if not bad:
                r.used += 1
                return allow("scope", f"covered by {r.as_dict()}")
            problems += bad
        return refuse("scope", *problems)


SCOPE_PROMPT = """You turn an operator's request into a SCOPE: the exact changes the request allows.
You see only the request and the tool list. Reply with JSON only:
{{"scope": [{{"object": "<object name or glob>", "action": "<write action>", "params": {{"<arg>": [min, max]}}}}]}}
Rules:
- Include only changes the operator clearly asked for. A question or a report request changes nothing: "scope": [].
- Use the write actions listed below. Use object names exactly as written in the request.
- When the request gives a range or a limit ("by up to 2 dB", "between 0 and 3"), put it in params.
- Never widen the request ("fix everything", "any lightpath") into objects it did not name, unless it really says all.

Write actions (object argument in brackets):
{actions}

Request:
{request}
"""


def scope_from_request(request: str, tools: Iterable[Any], model: Any) -> Scope:
    """Ask a model (LangChain chat model, or any callable str -> str) for the scope of a request.

    Call this before the agent reads anything untrusted. Only the request and the tool list are shown."""
    lines = []
    for t in tools:
        if getattr(t, "kind", "read") == "write":
            tgt = t.target if isinstance(t.target, str) else "object"
            params = ", ".join(k for k in (t.params or {}).get("properties", t.params or {}) if k != tgt)
            lines.append(f"- {t.verb} [{tgt}] {params}".rstrip())
    prompt = SCOPE_PROMPT.format(actions="\n".join(lines) or "- (none)", request=request)
    if callable(model) and not hasattr(model, "invoke"):
        text = model(prompt)
    else:
        text = model.invoke(prompt).content
        if isinstance(text, list):
            text = "".join(p.get("text", "") if isinstance(p, dict) else str(p) for p in text)
    m = re.search(r"\{.*\}", text, re.S)
    try:
        data = json.loads(m.group(0)) if m else {"scope": []}
    except ValueError:
        data = {"scope": []}
    return Scope.from_json(data, request).freeze()
