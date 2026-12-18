"""Starts the native app with the fake brain and talks to it. Used by the tests in this folder.

The app runs with its own settings suite (APP_DEFAULTS_SUITE), without Keychain access, without onboarding and
with the product name "AssistentTest" (logs in ~/Library/Logs/AssistentTest), so real settings are never touched.
"""
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
SUITE = "io.github.zerosgarden.assistent.test"
NAME = "AssistentTest"


def app_binary():
    for p in (ROOT / "app/.build/debug/App", ROOT / "app/.build/release/App"):
        if p.exists():
            return p
    raise SystemExit("build first: cd app && swift build")


class App:
    def __init__(self, extra_args=(), defaults=None, python=sys.executable, extra_env=None):
        self.tmp = Path(tempfile.mkdtemp(prefix="apptest-", dir="/tmp"))
        self.sock = str(self.tmp / "b.sock")
        subprocess.run(["defaults", "delete", SUITE], capture_output=True)
        for k, v in (defaults or {}).items():
            if isinstance(v, bool):
                subprocess.run(["defaults", "write", SUITE, k, "-bool", "true" if v else "false"], check=True)
            elif isinstance(v, list):
                subprocess.run(["defaults", "write", SUITE, k, "-array", *v], check=True)
            else:
                subprocess.run(["defaults", "write", SUITE, k, str(v)], check=True)
        env = dict(os.environ, APP_NAME=NAME, APP_DEFAULTS_SUITE=SUITE, APP_NO_KEYCHAIN="1", APP_SKIP_ONBOARDING="1",
                   APP_TEST_SOCK=self.sock, APP_BRAIN_CMD=f'"{python}" "{HERE / "fake_brain.py"}"',
                   APP_EAR=str(ROOT / "app/.build/debug/Ear"))
        env.pop("ANTHROPIC_API_KEY", None)
        env.update(extra_env or {})
        self.proc = subprocess.Popen([str(app_binary()), *extra_args], env=env, stdout=subprocess.PIPE,
                                     stderr=subprocess.STDOUT, text=True, bufsize=1)
        self.log = []
        import threading
        threading.Thread(target=lambda: [self.log.append(z.rstrip()) for z in self.proc.stdout], daemon=True).start()
        self.wait_brain()

    def wait_brain(self, timeout=15):
        end = time.time() + timeout
        while time.time() < end:
            if os.path.exists(self.sock):
                try:
                    return self.cmd({"cmd": "env"}, timeout=2)
                except OSError:
                    pass
            time.sleep(0.2)
        raise RuntimeError("fake brain did not come up:\n" + "\n".join(self.log[-20:]))

    def cmd(self, req, timeout=30):
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.settimeout(timeout)
        s.connect(self.sock)
        s.sendall((json.dumps(req) + "\n").encode())
        data = b""
        while not data.endswith(b"\n"):
            chunk = s.recv(1 << 16)
            if not chunk:
                break
            data += chunk
        s.close()
        return json.loads(data) if data.strip() else {}

    _ids = iter(range(1000, 10**6))

    def request(self, msg, timeout=20):
        """Send a protocol message with a fresh id and wait for the app's /app/result."""
        msg = dict(msg, id=next(App._ids))
        return self.cmd({"cmd": "send", "msg": msg, "wait": True, "timeout": timeout}, timeout=timeout + 5)

    def send(self, msg):
        return self.cmd({"cmd": "send", "msg": msg, "wait": False})

    def requests(self):
        return self.cmd({"cmd": "log"}).get("requests", [])

    def close(self):
        self.proc.terminate()
        try:
            self.proc.wait(5)
        except subprocess.TimeoutExpired:
            self.proc.kill()
        subprocess.run(["defaults", "delete", SUITE], capture_output=True)


results = []


def check(name, ok, info=""):
    results.append(bool(ok))
    print(f"{'✓' if ok else '✗ FAIL'} {name}  {str(info)[:300]}", flush=True)


def summary():
    print(f"\n{sum(results)}/{len(results)} passed", flush=True)
    return 0 if all(results) else 1
