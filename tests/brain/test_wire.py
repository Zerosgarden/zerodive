"""The two wires: control server (token, Host check, refusals) and the app link (protocol lines, requests)."""

import http.client
import json
import os
import socket
import threading
import time
import unittest

os.environ.setdefault("APP_NAME", "Testy")

from brain import app_link, control_server, state  # noqa: E402


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def get(port, path, token=None, host=None, method="GET", origin=None):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
    headers = {"Host": host or f"127.0.0.1:{port}"}
    if token is not None:
        headers["X-App-Token"] = token
    if origin:
        headers["Origin"] = origin
    c.request(method, path, headers=headers)
    r = c.getresponse()
    body = r.read()
    allow = r.getheader("Access-Control-Allow-Origin")
    c.close()
    return r.status, (json.loads(body) if body else None), allow


class ControlServerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.port = free_port()
        cls.calls = []

        def handle(path, query):
            cls.calls.append((path, query))
            return {"ok": True, "path": path}
        cls.server = control_server.start(cls.port, "secret-token", handle)

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()

    def test_needs_token(self):
        self.assertEqual(get(self.port, "/hub")[0], 403)
        self.assertEqual(get(self.port, "/toggle", token="wrong")[0], 403)
        self.assertEqual(get(self.port, "/app/result?id=1", token="")[0], 403)

    def test_with_token(self):
        status, body, _ = get(self.port, "/hub/say?text=hallo%20welt", token="secret-token")
        self.assertEqual(status, 200)
        self.assertEqual(self.calls[-1], ("/hub/say", {"text": ["hallo welt"]}))

    def test_host_check(self):
        self.assertEqual(get(self.port, "/hub", token="secret-token", host="evil.example")[0], 403)
        self.assertEqual(get(self.port, "/hub", token="secret-token", host=f"localhost:{self.port}")[0], 200)

    def test_unknown_and_methods(self):
        self.assertEqual(get(self.port, "/nope", token="secret-token")[0], 404)
        self.assertEqual(get(self.port, "/status", token="secret-token")[0], 404)
        self.assertEqual(get(self.port, "/hub", token="secret-token", method="POST")[0], 405)
        self.assertEqual(get(self.port, "/hub", token="secret-token", method="OPTIONS")[0], 405)

    def test_no_cors(self):
        _, _, allow = get(self.port, "/hub", token="secret-token", origin="https://evil.example")
        self.assertIsNone(allow)

    def test_port_taken(self):
        self.assertIsNone(control_server.start(self.port, "x", lambda p, q: {}))


class AppLinkTests(unittest.TestCase):
    def setUp(self):
        r, w = os.pipe()
        self.reader = os.fdopen(r, "rb")
        self.writer = os.fdopen(w, "wb", buffering=0)
        self.link = app_link.AppLink(self.writer)
        self.lines = []
        threading.Thread(target=self._read, daemon=True).start()

    def tearDown(self):
        try:
            self.writer.close()
        except Exception:
            pass

    def _read(self):
        for line in self.reader:
            self.lines.append(json.loads(line))

    def _wait(self, pred, timeout=3):
        end = time.time() + timeout
        while time.time() < end:
            hit = [m for m in self.lines if pred(m)]
            if hit:
                return hit[-1]
            time.sleep(0.02)
        return None

    def test_state_lines(self):
        state.set_text(you="hallo", assistant="hi")
        m = self._wait(lambda m: m.get("type") == "state" and m.get("you") == "hallo")
        self.assertIsNotNone(m)
        self.assertEqual(set(m), {"type", "active", "status", "you", "assistant", "seq"})

    def test_request_answered(self):
        def answer():
            m = self._wait(lambda m: m.get("type") == "type_text")
            self.link.result(m["id"], True, "now in the field")
        threading.Thread(target=answer, daemon=True).start()
        ok, text = self.link.type_text("hallo", enter=False, timeout=3, click=(10, 20, 1280, 832))
        self.assertTrue(ok)
        self.assertEqual(text, "now in the field")
        m = self._wait(lambda m: m.get("type") == "type_text")
        self.assertEqual(m["click"], [10.0, 20.0, 1280.0, 832.0])
        self.assertEqual(m["enter"], False)

    def test_request_timeout(self):
        ok, text = self.link.screenshot(timeout=0.3)
        self.assertFalse(ok)
        self.assertTrue(text)

    def test_messages(self):
        self.link.blocklist(["a.example"])
        self.link.cancel()
        self.assertIsNotNone(self._wait(lambda m: m == {"type": "blocklist", "sites": ["a.example"]}))
        self.assertIsNotNone(self._wait(lambda m: m == {"type": "cancel"}))

    def test_act_and_draw_shape(self):
        def answer():
            for kind in ("act", "draw"):
                m = self._wait(lambda m, k=kind: m.get("type") == k)
                self.link.result(m["id"], True, "ok")
        threading.Thread(target=answer, daemon=True).start()
        self.assertTrue(self.link.act([{"op": "click", "x": 1, "y": 2, "line": "click 1 2"}], 1280, 832,
                                      {"never": [], "needs_consent": [], "allow_submit": False, "blocked": []},
                                      timeout=3)[0])
        self.assertTrue(self.link.draw([{"shape": "circle", "x": 1, "y": 2, "r": 3}], 1280, 832, timeout=3)[0])
        m = self._wait(lambda m: m.get("type") == "act")
        self.assertEqual((m["w"], m["h"]), (1280, 832))
        self.assertIn("rules", m)

    def test_gone(self):
        gone = threading.Event()
        r, w = os.pipe()
        link = app_link.AppLink(os.fdopen(w, "wb", buffering=0), on_gone=gone.set)
        os.close(r)
        state.set_text(you="x")
        self.assertTrue(gone.wait(3))
        self.assertFalse(link.connected)


if __name__ == "__main__":
    unittest.main()
