"""Local control server: the native app's way into the brain (see docs/ARCHITECTURE.md).

Security: binds 127.0.0.1 only, checks the Host header (DNS rebinding), requires the per-launch token
(header X-App-Token) on EVERY path, answers only GET and never sends CORS headers – a web page in a browser
can neither trigger anything nor read what the user said."""

import json
import secrets
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

PATHS = ("/toggle", "/app/stop", "/app/result", "/hub", "/hub/open", "/hub/say", "/hub/setting")


def host_ok(host, port):
    return (host or "").strip().lower() in (f"127.0.0.1:{port}", f"localhost:{port}")


def start(port, token, handle):
    """handle(path, query: dict[str, list[str]]) -> JSON-able object, or None for an unknown path.
    Runs in a daemon thread. Returns the server, or None if the port is taken."""
    secret = token.encode("utf-8")

    class Handler(BaseHTTPRequestHandler):
        def _json(self, obj, code=200):
            raw = json.dumps(obj, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def _refuse(self):
            self._json({"error": "forbidden"}, code=403)

        def do_GET(self):
            path = self.path.split("?", 1)[0].rstrip("/") or "/"
            if not host_ok(self.headers.get("Host"), port):
                return self._refuse()
            given = self.headers.get("X-App-Token", "").encode("utf-8", "replace")
            if not secrets.compare_digest(given, secret):
                return self._refuse()
            if path not in PATHS:
                return self._json({"error": "unknown path"}, code=404)
            try:
                answer = handle(path, parse_qs(urlparse(self.path).query))
            except Exception as e:
                return self._json({"error": str(e)}, code=500)
            if answer is None:
                return self._json({"error": "unknown path"}, code=404)
            self._json(answer)

        def _not_allowed(self):
            self._json({"error": "method not allowed"}, code=405)

        do_POST = do_PUT = do_DELETE = do_PATCH = do_OPTIONS = _not_allowed

        def log_message(self, *args):
            pass

    try:
        server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    except OSError as e:
        print(f"[control] port {port} is taken ({e})")
        return None
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True, name="control-server").start()
    print(f"[control] listening on 127.0.0.1:{port}")
    return server
