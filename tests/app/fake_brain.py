"""A stand-in brain for testing the native app (no AI, no audio).

The app starts it exactly like the real brain (APP_BRAIN_CMD). It
  * prints protocol lines (docs/ARCHITECTURE.md) on stdout when a test asks for it,
  * runs the control server on APP_PORT and checks X-App-Token on every request,
  * records every request the app makes, and answers /hub with sample data,
  * listens on the unix socket APP_TEST_SOCK for test commands (one JSON line in, one JSON line out):
      {"cmd": "send", "msg": {...}, "wait": true, "timeout": 20}  -> the app's /app/result for msg["id"]
      {"cmd": "log"} -> all requests so far     {"cmd": "env"} -> environment + pids
      {"cmd": "clear"}                          {"cmd": "exit", "code": 3} -> exits (crash test)
"""
import json
import os
import socket
import sys
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PROTO = sys.stdout
sys.stdout = sys.stderr          # like the real brain: stdout is only for the protocol
PORT = int(os.environ["APP_PORT"])
TOKEN = os.environ["APP_TOKEN"]
SOCK = os.environ["APP_TEST_SOCK"]
requests_log = []
results = {}
waiters = {}
lock = threading.Lock()


def send(msg):
    PROTO.write(json.dumps(msg, ensure_ascii=False) + "\n")
    PROTO.flush()


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        u = urllib.parse.urlparse(self.path)
        q = {k: v[0] for k, v in urllib.parse.parse_qs(u.query).items()}
        ok_token = self.headers.get("X-App-Token") == TOKEN
        with lock:
            requests_log.append({"path": u.path, "query": q, "token_ok": ok_token})
        if not ok_token:
            self.send_response(403); self.end_headers(); return
        if u.path == "/app/result":
            nr = int(q.get("id", "0"))
            with lock:
                results[nr] = q
                ev = waiters.get(nr)
            if ev:
                ev.set()
            body = {"ok": True}
        elif u.path.startswith("/hub"):
            body = {"active": True, "status": "listening", "voice": True, "hands": True, "tempo": "1.2 s",
                    "history": [{"nr": 1, "who": "user", "text": "hello"}, {"nr": 2, "who": "assistant", "text": "hi"}]}
        else:
            body = {"ok": True}
        raw = json.dumps(body).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def log_message(self, *a):
        pass


def control(conn):
    with conn:
        f = conn.makefile("rwb")
        line = f.readline()
        if not line:
            return
        req = json.loads(line)
        cmd = req.get("cmd")
        out = {}
        if cmd == "send":
            msg = req["msg"]
            nr = msg.get("id")
            ev = threading.Event()
            if nr is not None and req.get("wait"):
                with lock:
                    waiters[nr] = ev
            send(msg)
            if nr is not None and req.get("wait"):
                ev.wait(req.get("timeout", 20))
                with lock:
                    out = results.get(nr, {"ok": "?", "text": "no answer"})
            else:
                out = {"sent": True}
        elif cmd == "raw":
            PROTO.write(req["line"] + "\n"); PROTO.flush()
            out = {"sent": True}
        elif cmd == "log":
            with lock:
                out = {"requests": list(requests_log)}
        elif cmd == "clear":
            with lock:
                requests_log.clear()
            out = {"ok": True}
        elif cmd == "env":
            out = {"env": {k: v for k, v in os.environ.items() if k.startswith(("APP_", "PYTHON", "ANTHROPIC"))},
                   "keys": sorted(os.environ), "pid": os.getpid(), "ppid": os.getppid()}
        elif cmd == "longline":
            PROTO.write("x" * int(req.get("n", 3_000_000)))       # no newline: an over-long line
            PROTO.flush()
            out = {"sent": True}
        elif cmd == "exit":
            f.write((json.dumps({"bye": True}) + "\n").encode()); f.flush()
            os._exit(int(req.get("code", 3)))
        f.write((json.dumps(out) + "\n").encode())
        f.flush()


def main():
    server = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    print("fake brain stderr marker", flush=True)      # goes to stderr -> brain.log
    try:
        os.unlink(SOCK)
    except FileNotFoundError:
        pass
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.bind(SOCK)
    s.listen(8)
    send({"type": "state", "active": False, "status": "sleeping", "you": "", "assistant": "", "seq": 0})
    # exit when the app is gone (like the real brain)
    parent = int(os.environ.get("APP_PARENT_PID", "0"))

    def watch():
        import time
        while True:
            time.sleep(1)
            try:
                os.kill(parent, 0)
            except OSError:
                os._exit(0)
    if parent:
        threading.Thread(target=watch, daemon=True).start()
    while True:
        conn, _ = s.accept()
        threading.Thread(target=control, args=(conn,), daemon=True).start()


if __name__ == "__main__":
    main()
