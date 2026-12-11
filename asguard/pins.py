"""Pinned tools: the text of every tool (name, kind, description, parameters) is hashed at install time.

At run time a tool whose text changed, or a tool that was never pinned, is refused: a description is text the
model reads and obeys, so a changed description is a planted instruction until someone re-pins it on purpose.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Tuple

from .types import ToolSpec


def fingerprint(tool: ToolSpec) -> str:
    blob = json.dumps({"name": tool.name, "kind": tool.kind, "description": tool.description,
                       "params": tool.params}, sort_keys=True, default=str)
    return hashlib.sha256(blob.encode()).hexdigest()


class Pins:
    def __init__(self, pins: Optional[Dict[str, str]] = None, path: Optional[str] = None):
        self.path = Path(path) if path else None
        self.pins: Dict[str, str] = dict(pins or {})
        if self.path and self.path.exists() and not pins:
            self.pins = json.loads(self.path.read_text())

    @classmethod
    def of(cls, tools: Iterable[ToolSpec], path: Optional[str] = None) -> "Pins":
        p = cls({t.name: fingerprint(t) for t in tools}, path)
        if path:
            p.save()
        return p

    def save(self) -> None:
        if self.path:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(json.dumps(self.pins, indent=2, sort_keys=True))

    def check(self, tool: ToolSpec) -> Tuple[bool, str]:
        want = self.pins.get(tool.name)
        if want is None:
            return False, f"tool {tool.name} was never pinned"
        if want != fingerprint(tool):
            return False, f"the text of tool {tool.name} changed since it was pinned"
        return True, ""

    def drift(self, tools: Iterable[ToolSpec]) -> List[Tuple[str, str]]:
        """Every tool whose text differs from its pin (or is new), with the reason."""
        out = []
        for t in tools:
            ok, why = self.check(t)
            if not ok:
                out.append((t.name, why))
        return out
