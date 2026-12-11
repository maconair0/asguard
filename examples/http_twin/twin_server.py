"""A digital twin served over HTTP, speaking ASGuard's small twin API. Replace the toy logic with yours.

    python examples/http_twin/twin_server.py            # listens on 127.0.0.1:8766

    POST /check    change                -> {"verdict": "allow"|"refuse"|"ask", "reasons": [...]}
    GET  /readings?objects=LP1,LP2        -> {"LP1": {"margin_db": 14.0, ...}}
    GET  /health?object=LP1               -> {"healthy": true, "why": ""}
"""
import json
import sys
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from asguard.demo.toynet import ToyNet, ToyTwin

NET = ToyNet()
TWIN = ToyTwin(NET)


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, body):
        data = json.dumps(body).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self):
        change = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
        self._send(TWIN.check(change).as_dict())

    def do_GET(self):
        u = urllib.parse.urlparse(self.path)
        q = urllib.parse.parse_qs(u.query)
        if u.path == "/readings":
            return self._send(TWIN.readings((q.get("objects") or [""])[0].split(",")))
        if u.path == "/health":
            ok, why = TWIN.healthy((q.get("object") or [""])[0])
            return self._send({"healthy": ok, "why": why})
        self._send({"error": "not found"})


if __name__ == "__main__":
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8766
    print(f"toy twin on http://127.0.0.1:{port}")
    ThreadingHTTPServer(("127.0.0.1", port), H).serve_forever()
