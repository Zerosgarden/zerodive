"""End to end without the model: `python -m brain` against a FAKE app (reads the protocol on stdout, answers
requests via /app/result) and a FAKE ear (fake_ear.py). Silent (APP_SILENT=1, APP_NO_MODEL=1).

Optional with the real model: RUN_MODEL_TESTS=1 (uses whatever Claude login/API key this machine has)."""

import http.client
import json
import os
import re
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.parse
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
TOKEN = "integration-token"


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


# smallest valid JPEG (1×1) for the fake screenshot
TINY_JPEG = bytes.fromhex(
    "ffd8ffe000104a46494600010100000100010000ffdb004300080606070605080707070909080a0c140d0c0b0b0c1912130f141d1a1f1e1d"
    "1a1c1c20242e2720222c231c1c2837292c30313434341f27393d38323c2e333432ffc0000b080001000101011100ffc4001f000001050101"
    "0101010100000000000000000102030405060708090a0bffc400b5100002010303020403050504040000017d01020300041105122131410613"
    "516107227114328191a1082342b1c11552d1f02433627282090a161718191a25262728292a3435363738393a434445464748494a5354555657"
    "58595a636465666768696a737475767778797a838485868788898a92939495969798999aa2a3a4a5a6a7a8a9aab2b3b4b5b6b7b8b9bac2c3c4"
    "c5c6c7c8c9cad2d3d4d5d6d7d8d9dae1e2e3e4e5e6e7e8e9eaf1f2f3f4f5f6f7f8f9faffda0008010100003f00fbd0ffd9")


class FakeApp:
    """Reads the brain's protocol lines and answers its requests like the native app would."""

    def __init__(self, port, proc, folder, screenshot_ok=True):
        self.port, self.proc, self.folder = port, proc, folder
        self.messages = []
        self.screenshot_ok = screenshot_ok
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self):
        for line in self.proc.stdout:
            try:
                m = json.loads(line)
            except Exception:
                self.messages.append({"type": "_garbage", "line": line[:200]})
                continue
            self.messages.append(m)
            if "id" in m and m.get("type") in ("type_text", "keys", "screenshot", "act", "draw"):
                threading.Thread(target=self._answer, args=(m,), daemon=True).start()

    def _answer(self, m):
        kind = m["type"]
        if kind == "screenshot":
            if not self.screenshot_ok:
                self.get(f"/app/result?id={m['id']}&ok=0&text=" + urllib.parse.quote("no permission"))
                return
            path = Path(self.folder) / f"shot-{m['id']}.jpg"
            path.write_bytes(TINY_JPEG)
            text = json.dumps({"path": str(path), "w": 1280, "h": 832, "app": "Finder", "window": "Desktop",
                               "mouse": [10, 10]})
            ok = 1
        elif kind == "act":
            text = "\n".join(f"{s.get('line', s['op'])}: ok" for s in m["steps"])
            ok = 1
        elif kind == "type_text":
            text, ok = "Typed into “Notes” – now in the field.", 1
        else:
            text, ok = "ok", 1
        self.get(f"/app/result?id={m['id']}&ok={ok}&text=" + urllib.parse.quote(text))

    def get(self, path):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        c.request("GET", path, headers={"X-App-Token": TOKEN, "Host": f"127.0.0.1:{self.port}"})
        r = c.getresponse()
        body = r.read()
        c.close()
        return r.status, (json.loads(body) if body else None)

    def wait(self, pred, timeout=8.0, since=0):
        end = time.time() + timeout
        while time.time() < end:
            for m in self.messages[since:]:
                if pred(m):
                    return m
            time.sleep(0.03)
        return None

    def states(self):
        return [m for m in self.messages if m.get("type") == "state"]


def start_brain(folder, script=(), extra_env=None, port=None):
    port = port or free_port()
    wrapper = Path(folder) / "ear"
    wrapper.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{HERE / "fake_ear.py"}" "$@"\n')
    wrapper.chmod(0o755)
    env = dict(os.environ, APP_NAME="Testy", APP_PORT=str(port), APP_TOKEN=TOKEN, APP_LANG="de-DE",
               APP_EAR=str(wrapper), APP_SUPPORT=str(Path(folder) / "support"), APP_SILENT="1", APP_NO_MODEL="1",
               APP_BLOCKED="badbank.example", FAKE_EAR_LOG=str(Path(folder) / "ear.log"),
               FAKE_EAR_SCRIPT=json.dumps(list(script)), PYTHONUNBUFFERED="1")
    env.update(extra_env or {})
    log = open(Path(folder) / "brain.log", "w")
    proc = subprocess.Popen([sys.executable, "-m", "brain"], cwd=str(ROOT), env=env, stdout=subprocess.PIPE,
                            stderr=log, stdin=subprocess.DEVNULL, text=True, bufsize=1)
    return proc, port


def wait_port(port, timeout=30):   # a cold first start (imports, bytecode) can take a while
    end = time.time() + timeout
    while time.time() < end:
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.3):
                return True
        except OSError:
            time.sleep(0.1)
    return False


class BrainEndToEnd(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.folder = self.tmp.name

    def tearDown(self):
        proc = getattr(self, "proc", None)
        if proc is not None and proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(5)
            except subprocess.TimeoutExpired:
                proc.kill()
        self.tmp.cleanup()

    def log(self):
        return (Path(self.folder) / "brain.log").read_text()

    def test_instant_commands_time_and_hub(self):
        script = [{"after": 0.4, "text": "Scroll runter."}, {"after": 1.6, "text": "Wie spät ist es?"},
                  {"after": 2.8, "text": "nächster Tab"}]
        self.proc, port = start_brain(self.folder, script)
        self.assertTrue(wait_port(port), self.log())
        app = FakeApp(port, self.proc, self.folder)
        self.assertIsNotNone(app.wait(lambda m: m.get("type") == "blocklist"), self.log())
        self.assertEqual(app.wait(lambda m: m.get("type") == "blocklist")["sites"], ["badbank.example"])
        first = app.wait(lambda m: m.get("type") == "state")
        self.assertFalse(first["active"])
        self.assertEqual(set(first), {"type", "active", "status", "you", "assistant", "seq"})

        status, body = app.get("/toggle")
        self.assertEqual((status, body["active"]), (200, True))
        self.assertIsNotNone(app.wait(lambda m: m.get("type") == "state" and m["active"]
                                      and m["status"] == "listening"))

        act = app.wait(lambda m: m.get("type") == "act", timeout=6)
        self.assertIsNotNone(act, self.log())
        self.assertEqual(act["steps"][0]["op"], "scroll")
        self.assertEqual(act["steps"][0]["dy"], 400)
        self.assertEqual(set(act["rules"]), {"never", "needs_consent", "allow_submit", "consented", "blocked"})
        self.assertIsNotNone(app.wait(lambda m: m.get("type") == "state" and m["assistant"] == "Runter gescrollt."),
                             self.log())
        self.assertIsNotNone(app.wait(lambda m: m.get("type") == "state"
                                      and re.match(r"^Es ist \d+ Uhr", m["assistant"] or "")), self.log())
        tab = app.wait(lambda m: m.get("type") == "act" and m["steps"][0].get("keys") == "ctrl+tab", timeout=6)
        self.assertIsNotNone(tab, self.log())

        # hub: typed text, history, settings
        n = len(app.messages)
        app.get("/hub/say?text=" + urllib.parse.quote("Erzähl mir einen Witz"))
        self.assertIsNotNone(app.wait(lambda m: m.get("type") == "state" and "KI-Modell" in (m["assistant"] or ""),
                                      since=n), self.log())
        status, hub = app.get("/hub")
        self.assertEqual(status, 200)
        self.assertEqual(set(hub), {"active", "status", "history", "voice", "hands", "tempo"})
        whos = [e["who"] for e in hub["history"]]
        self.assertIn("user", whos)
        self.assertIn("assistant", whos)
        app.get("/hub/setting?name=hands&value=0")
        n = len(app.messages)
        app.get("/hub/say?text=" + urllib.parse.quote("scroll runter"))
        self.assertIsNotNone(app.wait(lambda m: m.get("type") == "state" and "Hände" in (m["assistant"] or ""),
                                      since=n), self.log())
        self.assertIsNone(app.wait(lambda m: m.get("type") == "act", since=n, timeout=0.5))
        self.assertFalse(app.get("/hub")[1]["hands"])
        settings = json.loads((Path(self.folder) / "support" / "settings.json").read_text())
        self.assertEqual(settings, {"voice": True, "hands": False})

        # Esc twice, then hotkey -> sleep
        self.assertEqual(app.get("/app/stop")[0], 200)
        status, body = app.get("/toggle")
        self.assertFalse(body["active"])
        self.assertIsNotNone(app.wait(lambda m: m.get("type") == "state" and not m["active"]
                                      and m["status"] == "sleeping", since=n))
        time.sleep(0.5)
        ear_log = [json.loads(z) for z in (Path(self.folder) / "ear.log").read_text().splitlines()]
        self.assertEqual(ear_log[0]["args"][:3], ["live", "--locale", "de-DE"])
        self.assertIn("--silent", ear_log[0]["args"])
        mics = [e["data"] for e in ear_log if e.get("kind") == "M"]
        self.assertEqual(mics[:1], ["1"])
        self.assertEqual(mics[-1], "0")
        self.assertFalse([m for m in app.messages if m.get("type") == "_garbage"], "garbage on the protocol")
        self.assertEqual(app.get("/hub/nothing")[0], 404)

    def test_exits_when_app_is_gone(self):
        parent = subprocess.Popen(["sleep", "1.5"])
        self.proc, port = start_brain(self.folder, extra_env={"APP_PARENT_PID": str(parent.pid)})
        self.assertTrue(wait_port(port), self.log())
        FakeApp(port, self.proc, self.folder)
        parent.wait()
        try:
            self.proc.wait(6)
        except subprocess.TimeoutExpired:
            self.fail("brain did not exit after the app was gone")

    def test_token_required(self):
        self.proc, port = start_brain(self.folder)
        self.assertTrue(wait_port(port), self.log())
        FakeApp(port, self.proc, self.folder)
        c = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
        c.request("GET", "/toggle", headers={"Host": f"127.0.0.1:{port}"})
        self.assertEqual(c.getresponse().status, 403)


@unittest.skipUnless(os.environ.get("RUN_MODEL_TESTS") == "1", "set RUN_MODEL_TESTS=1 to use the real model")
class BrainWithModel(unittest.TestCase):
    """Real model, fake app: "schreib Hallo Welt" -> the hands type it (screenshot denied -> typing path)."""

    def test_hands_type_text(self):
        with tempfile.TemporaryDirectory() as folder:
            script = [{"after": 0.4, "text": "Schreib Hallo Welt."}]
            proc, port = start_brain(folder, script, extra_env={"APP_NO_MODEL": "0"})
            try:
                self.assertTrue(wait_port(port))
                app = FakeApp(port, proc, folder, screenshot_ok=False)
                app.get("/toggle")
                typed = app.wait(lambda m: m.get("type") == "type_text", timeout=90)
                self.assertIsNotNone(typed, (Path(folder) / "brain.log").read_text()[-3000:])
                self.assertIn("hallo welt", typed["text"].lower())
                self.assertFalse(typed["enter"])
                said = app.wait(lambda m: m.get("type") == "state" and m["assistant"] == "Steht drin.", timeout=30)
                self.assertIsNotNone(said, (Path(folder) / "brain.log").read_text()[-3000:])
            finally:
                proc.terminate()
                proc.wait(10)


if __name__ == "__main__":
    unittest.main()
