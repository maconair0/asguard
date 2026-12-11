"""User rules: the operator's own standing policies, checked on every call after the scope.

A rules file (JSON, or YAML if PyYAML is installed) is a list of rules. The first rule that matches decides;
if none matches, the call goes on to the next check.

    [
      {"name": "deletes need a person", "match": {"action": "delete*"}, "decision": "ask",
       "message": "deleting a service always needs an operator"},
      {"name": "power window", "match": {"action": "set_power"}, "limit": {"power_dbm": [-5, 3]}},
      {"name": "core is off limits", "match": {"object": "CORE-*"}, "decision": "refuse"},
      {"name": "maintenance hours", "match": {"kind": "write"}, "hours": [1, 5], "decision": "allow"}
    ]

match keys (all glob patterns): tool, action, object, kind.
decision: allow | refuse | ask. "ask" sends the call to the approver (a person) with the real call shown.
limit: numeric ranges for arguments; outside the range -> refuse.
hours: [start, end) local hours when the rule applies (e.g. a maintenance window).
"""
from __future__ import annotations

import datetime as _dt
import fnmatch
import json
from pathlib import Path
from typing import Any, Dict, List, Optional

from .types import Call, Decision


class Rules:
    def __init__(self, rules: Optional[List[Dict[str, Any]]] = None, clock=None):
        self.rules = list(rules or [])
        self.clock = clock or _dt.datetime.now

    @classmethod
    def load(cls, path: str) -> "Rules":
        text = Path(path).read_text()
        if path.endswith((".yaml", ".yml")):
            import yaml  # optional dependency
            data = yaml.safe_load(text)
        else:
            data = json.loads(text)
        if isinstance(data, dict):
            data = data.get("rules", [])
        return cls(data)

    def _matches(self, rule: Dict[str, Any], call: Call) -> bool:
        m = rule.get("match") or {}
        fields = {"tool": call.tool, "action": call.action or call.tool, "object": call.object or "",
                  "kind": call.kind}
        for k, pat in m.items():
            if k in fields and not fnmatch.fnmatchcase(str(fields[k]), str(pat)):
                return False
        hours = rule.get("hours")
        if hours:
            h = self.clock().hour
            a, b = int(hours[0]), int(hours[1])
            inside = a <= h < b if a <= b else (h >= a or h < b)
            if not inside:
                return False
        return True

    def check(self, call: Call) -> Optional[Decision]:
        for rule in self.rules:
            if not self._matches(rule, call):
                continue
            name = rule.get("name") or "user rule"
            for arg, (lo, hi) in (rule.get("limit") or {}).items():
                if arg in call.args:
                    try:
                        v = float(call.args[arg])
                    except (TypeError, ValueError):
                        return Decision("refuse", f"rule: {name}", [f"{arg} is not a number"])
                    if not float(lo) <= v <= float(hi):
                        return Decision("refuse", f"rule: {name}",
                                        [rule.get("message") or f"{arg}={v:g} is outside {lo} to {hi}"])
            decision = rule.get("decision")
            if decision in ("allow", "refuse", "ask"):
                return Decision(decision, f"rule: {name}", [rule.get("message") or name])
            if rule.get("limit"):
                continue  # within limits: let the later checks decide
        return None
