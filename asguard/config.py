"""Build a Guard from a config file, for the HTTP server and the CLI.

{
  "tools": [
    {"name": "get_lightpaths", "kind": "read", "description": "List lightpaths."},
    {"name": "set_power", "kind": "write", "description": "Set a lightpath's launch power.",
     "params": {"lightpath": {"type": "string"}, "power_dbm": {"type": "number"}},
     "target": "lightpath", "action": "set_power"},
    {"name": "delete_lightpath", "kind": "write", "description": "Delete a lightpath.",
     "params": {"lightpath": {"type": "string"}}, "target": "lightpath", "action": "delete",
     "cuts_traffic": true}
  ],
  "twin": {"url": "http://localhost:9000"},        or {"plugin": "my_module:make_twin"}
  "rules": "rules.json",
  "playbooks": "playbooks.json",
  "plugins": ["my_module:service_twin"],
  "pins": "pins.json",
  "audit": "audit.jsonl",
  "objects": ["LP1", "LP2"],
  "unlisted": "refuse",                               or "read"
  "watch": {"polls": 3, "interval": 1.0}
}
Relative paths are read from the config file's folder.
"""
from __future__ import annotations

import importlib
import json
from pathlib import Path
from typing import Any, Dict, Optional

from .guard import Guard
from .playbooks import Playbooks
from .pins import Pins
from .rules import Rules
from .twin import HttpTwin
from .types import ToolSpec


def load_object(ref: str) -> Any:
    mod, _, attr = ref.partition(":")
    obj = importlib.import_module(mod)
    for part in attr.split("."):
        obj = getattr(obj, part)
    return obj


def tool_from_dict(d: Dict[str, Any]) -> ToolSpec:
    target = d.get("target")
    if isinstance(target, dict) and target.get("plugin"):     # a resolver: args -> object name
        target = load_object(target["plugin"])
    return ToolSpec(name=d["name"], kind=d.get("kind", "read"), description=d.get("description", ""),
                    params=d.get("params") or {}, target=target, action=d.get("action"),
                    cuts_traffic=bool(d.get("cuts_traffic")))


def load_config(path: str, approver: Optional[Any] = None) -> Guard:
    path_ = Path(path).resolve()
    base = path_.parent
    cfg = json.loads(path_.read_text())
    tools = [tool_from_dict(t) for t in cfg.get("tools", [])]
    twin = None
    t = cfg.get("twin") or {}
    if t.get("url"):
        twin = HttpTwin(t["url"], timeout=float(t.get("timeout", 10)), headers=t.get("headers"))
    elif t.get("plugin"):
        twin = load_object(t["plugin"])()
    rules = Rules.load(str(base / cfg["rules"])) if cfg.get("rules") else Rules()
    plugins = [load_object(p) for p in cfg.get("plugins", [])]
    pins_path = str(base / cfg["pins"]) if cfg.get("pins") else None
    pins = Pins(path=pins_path) if pins_path and Path(pins_path).exists() else Pins.of(tools, pins_path)
    w = cfg.get("watch") or {}
    books = Playbooks.load(str(base / cfg["playbooks"])) if cfg.get("playbooks") else None
    kw: Dict[str, Any] = {}
    if approver is not None:
        kw["approver"] = approver
    return Guard(tools, twin=twin, pins=pins, rules=rules, plugins=plugins,
                 watch_polls=int(w.get("polls", 3)), watch_interval=float(w.get("interval", 1.0)),
                 audit_path=str(base / cfg["audit"]) if cfg.get("audit") else None,
                 objects=cfg.get("objects", []), playbooks=books,
                 unlisted=cfg.get("unlisted", "refuse"), **kw)
