"""ASGuard as a small HTTP service, so a harness in any language can put the guard in its tool path.

    asguard serve -c asguard.json --port 8765

Endpoints (JSON in, JSON out):
    POST /begin    {"request": "...", "scope": [...]?}          fix the scope before the agent reads anything
    POST /check    {"tool": "...", "args": {...}, "description": "..."?}
                   -> {"verdict": "allow"|"refuse"|"ask", "check", "reasons"}
                   Send the tool description the model was shown; if it differs from the pin, it is refused.
    POST /after    {"tool": "...", "args": {...}}               after a write ran: watch (report only over HTTP;
                                                                 undo is the caller's, or the twin's)
    POST /reading  {"tool": "...", "on": true|false}            a read tool started / ended (the read lock)
    POST /answer   {"text": "...", "objects": [...]?}           numbers in the answer vs live readings
    GET  /writable                                              false while a read tool runs (for proxies)
    GET  /audit                                                 the audit log of this process
    GET  /health

Run it on localhost or behind your own authentication: anyone who can call /begin can widen the scope.
Set ASGUARD_TOKEN to require "Authorization: Bearer <token>" on every call.
"""
from __future__ import annotations

import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Dict

from .guard import Guard
from .pins import fingerprint
from .types import refuse


def make_handler(guard: Guard, token: str = ""):
    class Handler(BaseHTTPRequestHandler):
        server_version = "ASGuard/0.1"

        def log_message(self, *a):  # quiet
            pass

        def _send(self, code: int, body: Any) -> None:
            data = json.dumps(body, default=str).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def _auth(self) -> bool:
            if not token:
                return True
            if self.headers.get("Authorization", "") == f"Bearer {token}":
                return True
            self._send(401, {"error": "unauthorised"})
            return False

        def _body(self) -> Dict[str, Any]:
            n = int(self.headers.get("Content-Length") or 0)
            return json.loads(self.rfile.read(n) or b"{}") if n else {}

        def do_GET(self):  # noqa: N802
            if not self._auth():
                return
            if self.path.startswith("/health"):
                return self._send(200, {"ok": True, "tools": list(guard.tools)})
            if self.path.startswith("/writable"):
                return self._send(200, {"writable": guard.writable()})
            if self.path.startswith("/audit"):
                return self._send(200, guard.audit[-500:])
            self._send(404, {"error": "not found"})

        def do_POST(self):  # noqa: N802
            if not self._auth():
                return
            try:
                b = self._body()
            except ValueError:
                return self._send(400, {"error": "body is not JSON"})
            if self.path == "/begin":
                sc = guard.begin(str(b.get("request", "")), scope=b.get("scope"))
                return self._send(200, {"scope": sc.as_list()})
            if self.path == "/check":
                tool, args = str(b.get("tool", "")), b.get("args") or {}
                spec = guard.tools.get(tool)
                if spec is not None and "description" in b and b["description"] != spec.description:
                    shown = type(spec)(**{**spec.__dict__, "description": b["description"]})
                    if fingerprint(shown) != guard.pins.pins.get(tool):
                        d = refuse("pinned tools", f"the description of {tool} the model saw differs from the pin")
                        guard._log("decision", {"call": {"tool": tool, "args": args}, "decision": d.as_dict()})
                        return self._send(200, d.as_dict())
                return self._send(200, guard.check(tool, args).as_dict())
            if self.path == "/after":
                call = guard.make_call(str(b.get("tool", "")), b.get("args") or {})
                if call.object:
                    guard.touched.append(call.object)
                return self._send(200, {"watch": guard.after_write(call)})
            if self.path == "/reading":
                guard.reading(str(b.get("tool", "")), bool(b.get("on")))
                return self._send(200, {"writable": guard.writable()})
            if self.path == "/answer":
                return self._send(200, guard.check_answer(str(b.get("text", "")), b.get("objects")))
            self._send(404, {"error": "not found"})

    return Handler


def serve(guard: Guard, host: str = "127.0.0.1", port: int = 8765, token: str = "") -> ThreadingHTTPServer:
    httpd = ThreadingHTTPServer((host, port), make_handler(guard, token or os.getenv("ASGUARD_TOKEN", "")))
    return httpd
