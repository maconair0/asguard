"""ASGuard as LangChain agent middleware (langchain >= 1.0 `create_agent`), e.g. for CANAH.

    from langchain.agents import create_agent
    from asguard import Guard, Pins
    from asguard.adapters.langchain import ASGuardMiddleware, specs_from_tools

    specs = specs_from_tools(tools, writes={"set_power": "lightpath", "delete_lightpath": "lightpath"})
    guard = Guard(specs, twin=my_twin, pins=Pins(path="pins.json"))
    agent = create_agent(model, tools, middleware=[ASGuardMiddleware(guard, playbooks=books, scope_model=model)])

What it does, per agent run:
    before_agent    takes the operator's last message as the request and fixes the scope from it (playbooks
                    first, then the scope model, else "changes nothing"), before any tool has run
    wrap_tool_call  every tool call goes through guard.check; a refused call returns a ToolMessage with the
                    reasons (as data) and the tool never runs. Read tools run under the read lock; writes are
                    watched (and undone if the tool spec has an undo)
    after_agent     the final answer is checked against live readings; a correction is appended if needed
"""
from __future__ import annotations

import json
from typing import Any, Dict, Iterable, Optional

from langchain.agents.middleware import AgentMiddleware
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

import dataclasses

from ..guard import Guard, _in_read_tool
from ..pins import fingerprint
from ..types import ToolSpec, refuse


def specs_from_tools(tools: Iterable[Any], writes: Optional[Dict[str, Any]] = None,
                     actions: Optional[Dict[str, str]] = None, cuts_traffic: Iterable[str] = ()) -> list:
    """ToolSpecs from LangChain tools. `writes` maps each write tool to its target argument; everything else
    is a read. Descriptions and argument schemas are pinned as the model sees them."""
    writes, actions, cuts = writes or {}, actions or {}, set(cuts_traffic)
    out = []
    for t in tools:
        schema = getattr(t, "args", None) or {}
        out.append(ToolSpec(t.name, "write" if t.name in writes else "read", t.description or "",
                            params=json.loads(json.dumps(schema, default=str)), target=writes.get(t.name),
                            action=actions.get(t.name), cuts_traffic=t.name in cuts))
    return out


def shown_differs(guard: Guard, tool: Any) -> Optional[str]:
    """The pin check on the tool object about to run: its description and argument schema, as the model saw
    them, against the pin (the guard's own ToolSpec may hold the reviewed text, not the live one)."""
    spec = guard.tools.get(getattr(tool, "name", ""))
    if spec is None or tool is None:
        return None
    live = dataclasses.replace(spec, description=getattr(tool, "description", "") or "",
                               params=json.loads(json.dumps(getattr(tool, "args", None) or {}, default=str)))
    if guard.pins.pins.get(spec.name) != fingerprint(live):
        return f"the text of tool {spec.name} the model was shown differs from its pin"
    return None


def _text(content: Any) -> str:
    if isinstance(content, list):
        return "".join(p.get("text", "") if isinstance(p, dict) else str(p) for p in content)
    return str(content or "")


class ASGuardMiddleware(AgentMiddleware):
    def __init__(self, guard: Guard, playbooks: Any = None, scope_model: Any = None, check_answers: bool = True):
        super().__init__()
        self.guard, self.playbooks, self.scope_model, self.check_answers = guard, playbooks, scope_model, check_answers

    # -- 1. scope, before anything untrusted is read
    def before_agent(self, state, runtime):
        msgs = state.get("messages", [])
        request = next((_text(m.content) for m in reversed(msgs) if isinstance(m, HumanMessage)), "")
        self.guard.begin(request, playbooks=self.playbooks, model=self.scope_model)
        return None

    # -- 2. every tool call
    def _refusal(self, request, decision) -> ToolMessage:
        tc = request.tool_call
        return ToolMessage(json.dumps({"refused": f"ASGuard refused {tc['name']}: " + "; ".join(decision.reasons)}),
                           tool_call_id=tc["id"], name=tc["name"], status="error")

    def wrap_tool_call(self, request, handler):
        tc = request.tool_call
        drift = shown_differs(self.guard, getattr(request, "tool", None))
        d = refuse("pinned tools", drift) if drift else self.guard.check(tc["name"], tc.get("args") or {})
        if drift:
            self.guard._log("decision", {"call": self.guard.make_call(tc["name"], tc.get("args") or {}).as_dict(),
                                         "decision": d.as_dict()})
        if not d.allowed:
            return self._refusal(request, d)
        spec = self.guard.tools.get(tc["name"])
        kind = spec.kind if spec else "read"            # an unlisted tool the guard allowed runs as a read
        call = self.guard.make_call(tc["name"], tc.get("args") or {})
        before = spec.snapshot(call.args) if (spec and kind == "write" and spec.snapshot) else None
        token = _in_read_tool.set(tc["name"]) if kind == "read" else None
        try:
            result = handler(request)
        finally:
            if token is not None:
                _in_read_tool.reset(token)
        if kind == "write":
            if call.object:
                self.guard.touched.append(call.object)
            w = self.guard.after_write(call, before)
            if w and (w.get("undone") or not w.get("healthy")) and isinstance(result, ToolMessage):
                result.content = _text(result.content) + "\n[ASGuard] " + " ".join(w["events"])
        return result

    async def awrap_tool_call(self, request, handler):
        tc = request.tool_call
        drift = shown_differs(self.guard, getattr(request, "tool", None))
        d = refuse("pinned tools", drift) if drift else self.guard.check(tc["name"], tc.get("args") or {})
        if drift:
            self.guard._log("decision", {"call": self.guard.make_call(tc["name"], tc.get("args") or {}).as_dict(),
                                         "decision": d.as_dict()})
        if not d.allowed:
            return self._refusal(request, d)
        spec = self.guard.tools.get(tc["name"])
        kind = spec.kind if spec else "read"            # an unlisted tool the guard allowed runs as a read
        call = self.guard.make_call(tc["name"], tc.get("args") or {})
        before = spec.snapshot(call.args) if (spec and kind == "write" and spec.snapshot) else None
        token = _in_read_tool.set(tc["name"]) if kind == "read" else None
        try:
            result = await handler(request)
        finally:
            if token is not None:
                _in_read_tool.reset(token)
        if kind == "write":
            if call.object:
                self.guard.touched.append(call.object)
            w = self.guard.after_write(call, before)
            if w and (w.get("undone") or not w.get("healthy")) and isinstance(result, ToolMessage):
                result.content = _text(result.content) + "\n[ASGuard] " + " ".join(w["events"])
        return result

    # -- 3. the answer
    def after_agent(self, state, runtime):
        if not self.check_answers:
            return None
        msgs = state.get("messages", [])
        last = next((m for m in reversed(msgs) if isinstance(m, AIMessage) and not m.tool_calls), None)
        if last is None:
            return None
        res = self.guard.check_answer(_text(last.content))
        if res["ok"]:
            return None
        return {"messages": [AIMessage(res["note"])]}


def from_env() -> ASGuardMiddleware:
    """Factory for harnesses that load middleware by name (CANAH: settings middleware
    "asguard.adapters.langchain:from_env"). Reads the config file named in ASGUARD_CONFIG; with
    ASGUARD_SCOPE_MODEL="provider:model" a model extracts scopes that no playbook covers."""
    import os
    from ..config import load_config
    path = os.environ.get("ASGUARD_CONFIG")
    if not path:
        raise RuntimeError("set ASGUARD_CONFIG to the path of an asguard.json")
    guard = load_config(path)
    scope_model = None
    if os.environ.get("ASGUARD_SCOPE_MODEL"):
        from .. import models
        scope_model = models.make(os.environ["ASGUARD_SCOPE_MODEL"])
    return ASGuardMiddleware(guard, scope_model=scope_model)
