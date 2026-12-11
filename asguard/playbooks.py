"""Playbooks: the operator's own recipes for known kinds of request.

A playbook turns a request that matches a pattern into a fixed scope, with no model involved, so the most
common requests get an exact, reviewable scope. Requests no playbook matches fall back to the scope model
(if any) or to "changes nothing".

    [
      {"name": "raise power",
       "when": "raise (?P<lp>LP\\\\d+)'?s? power by up to (?P<db>\\\\d+(?:\\\\.\\\\d+)?) ?dB",
       "scope": [{"object": "{lp}", "action": "set_power", "params": {"power_dbm": ["{now}", "{now}+{db}"]}}],
       "note": "never more than the asked dB, never another lightpath"},
      {"name": "retune", "when": "retune (?P<lp>LP\\\\d+) to channel (?P<ch>\\\\d+)",
       "scope": [{"object": "{lp}", "action": "set_channel", "params": {"channel": ["{ch}", "{ch}"]}}]},
      {"name": "report", "when": "^(report|show|what|how)", "scope": []}
    ]

Placeholders {name} are filled from the pattern's named groups. A numeric bound may be a simple sum or
difference ("{now}+{db}"); `values` supplies extra names such as the current power ("now") per object.
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from .scope import Scope


def _fill(x: Any, env: Dict[str, Any]) -> Any:
    if isinstance(x, str):
        s = re.sub(r"\{(\w+)\}", lambda m: str(env.get(m.group(1), m.group(0))), x)
        if re.fullmatch(r"[-+]?\d+(\.\d+)?([-+]\d+(\.\d+)?)*", s.replace(" ", "")):
            return sum(float(t) for t in re.findall(r"[-+]?\d+(?:\.\d+)?", s.replace(" ", "")))
        return s
    if isinstance(x, list):
        return [_fill(v, env) for v in x]
    if isinstance(x, dict):
        return {k: _fill(v, env) for k, v in x.items()}
    return x


class Playbooks:
    def __init__(self, books: List[Dict[str, Any]],
                 values: Optional[Callable[[Dict[str, str]], Dict[str, Any]]] = None):
        self.books = books
        self.values = values

    @classmethod
    def load(cls, path: str, values=None) -> "Playbooks":
        data = json.loads(Path(path).read_text())
        return cls(data.get("playbooks", data) if isinstance(data, dict) else data, values)

    def match(self, request: str) -> Optional[Dict[str, Any]]:
        for b in self.books:
            m = re.search(b["when"], request, re.I)
            if m:
                return {"book": b, "groups": {k: v for k, v in m.groupdict().items() if v is not None}}
        return None

    def scope_for(self, request: str) -> Optional[Scope]:
        hit = self.match(request)
        if hit is None:
            return None
        env = dict(hit["groups"])
        if self.values:
            env.update(self.values(env))
        rules, kept = _fill(hit["book"].get("scope", []), env), []
        for r in rules:
            params = r.get("params") or {}
            if any(not (isinstance(v, list) and len(v) == 2 and all(isinstance(n, float) for n in v))
                   for v in params.values()):
                continue      # a bound could not be filled: drop the rule (narrower scope, never wider)
            for k, v in params.items():
                params[k] = sorted(v)
            if "{" in str(r.get("object", "")):
                continue
            kept.append(r)
        return Scope(kept, request)
