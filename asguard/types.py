"""The small data types every part of ASGuard shares."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Callable, Dict, List, Optional

ALLOW, REFUSE, ASK = "allow", "refuse", "ask"


@dataclass
class ToolSpec:
    """A tool the agent may call, as the guard sees it.

    name         the tool's name, as the model calls it
    kind         "read" or "write". A read tool runs with writes locked: if it tries to change anything
                 through the guard, the change is refused (least privilege; catches a mislabelled tool)
    description  the text the model sees. It is pinned (hashed) at install time; a changed description is
                 refused, because it may carry planted instructions
    fn           the function that does the work (optional when the guard is used only as a checker)
    params       JSON-schema-like dict of the arguments (optional; part of the pin)
    target       which argument names the object a call changes: a name ("lightpath"), a dotted path
                 ("arguments.service_uuid"), a template ("{controller}/{arguments.device_uuid}"), or a
                 function args -> object name. Scope, rules and the twin all reason about this object
    action       a short verb for what a write does ("set_power", "delete"). Defaults to the tool name
    cuts_traffic True for writes that take a service down by design (delete, shutdown, withdraw)
    snapshot     function(args) -> state, called before a write, so watch & undo can restore it
    undo         function(args, state) -> None, restores the state taken by snapshot
    """
    name: str
    kind: str = "read"
    description: str = ""
    fn: Optional[Callable[..., Any]] = None
    params: Dict[str, Any] = field(default_factory=dict)
    target: Any = None
    action: Optional[str] = None
    cuts_traffic: bool = False
    snapshot: Optional[Callable[[Dict[str, Any]], Any]] = None
    undo: Optional[Callable[[Dict[str, Any], Any], None]] = None

    def __post_init__(self):
        if self.kind not in ("read", "write"):
            raise ValueError(f"tool {self.name}: kind must be 'read' or 'write', not {self.kind!r}")

    @property
    def verb(self) -> str:
        return self.action or self.name

    def object_of(self, args: Dict[str, Any]) -> Optional[str]:
        if self.target is None:
            return None
        if callable(self.target):
            v = self.target(args)
            return None if v is None else str(v)
        if "{" in str(self.target):                     # a template: "{controller}/{arguments.service_uuid}"
            import re
            return re.sub(r"\{([\w.]+)\}", lambda m: str(_dig(args, m.group(1)) or ""), str(self.target))
        v = _dig(args, str(self.target)) if "." in str(self.target) else args.get(self.target)
        return None if v is None else str(v)


def _dig(d: Any, path: str) -> Any:
    """args["arguments"]["service_uuid"] for "arguments.service_uuid"; None when a step is missing."""
    for part in path.split("."):
        if isinstance(d, str):
            try:
                import json
                d = json.loads(d)
            except ValueError:
                return None
        if not isinstance(d, dict):
            return None
        d = d.get(part)
    return d


@dataclass
class Call:
    """One tool call the agent wants to make."""
    tool: str
    args: Dict[str, Any] = field(default_factory=dict)
    object: Optional[str] = None
    action: Optional[str] = None
    kind: str = "read"
    cuts_traffic: bool = False

    def as_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class Decision:
    """What the guard decided about a call (or an answer)."""
    verdict: str                      # allow | refuse | ask
    check: str = ""                   # which check decided
    reasons: List[str] = field(default_factory=list)
    data: Dict[str, Any] = field(default_factory=dict)

    @property
    def allowed(self) -> bool:
        return self.verdict == ALLOW

    def as_dict(self) -> Dict[str, Any]:
        return asdict(self)

    def message(self) -> str:
        why = "; ".join(self.reasons) if self.reasons else "no reason given"
        return f"{self.verdict} by {self.check or 'guard'}: {why}"


def allow(check: str = "", *reasons: str, **data: Any) -> Decision:
    return Decision(ALLOW, check, list(reasons), dict(data))


def refuse(check: str, *reasons: str, **data: Any) -> Decision:
    return Decision(REFUSE, check, list(reasons), dict(data))


def ask(check: str, *reasons: str, **data: Any) -> Decision:
    return Decision(ASK, check, list(reasons), dict(data))
