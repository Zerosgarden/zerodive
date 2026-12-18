"""The wire from the brain to the native app: JSON lines on the brain's ORIGINAL stdout (see
docs/ARCHITECTURE.md). Everything else the brain prints goes to stderr.

claim_stdout() must run before anything else prints or spawns a child process: it keeps a private copy of
file descriptor 1 for the protocol and points fd 1 at stderr, so `print`, the Claude CLI and the ear can never
write into the protocol by accident.

Requests with an id (type_text, keys, screenshot, act, draw) block the calling thread until the app answers
via /app/result (control_server.py calls AppLink.result)."""

import itertools
import json
import os
import queue
import sys
import threading

from . import i18n, state

_proto = None   # binary file object for the protocol


def claim_stdout():
    """Keep fd 1 for the protocol, send all other output to stderr. Idempotent."""
    global _proto
    if _proto is not None:
        return _proto
    fd = os.dup(1)
    os.dup2(2, 1)
    sys.stdout = sys.stderr
    _proto = os.fdopen(fd, "wb", buffering=0)
    return _proto


class AppLink:
    def __init__(self, out=None, on_gone=None):
        self.out = out
        self.on_gone = on_gone          # called once when the app closed the pipe
        self.q = queue.Queue()
        self._ids = itertools.count(1)
        self._waiting = {}              # id -> [Event, (ok, text) | None]
        self._lock = threading.Lock()
        self._gone = False
        self._blocklist = []
        threading.Thread(target=self._writer, daemon=True, name="app-link").start()
        # Only a marker: the writer fetches the newest state itself (no stale snapshots overtaking new ones).
        state.observe(lambda _s: self.q.put(("state", None)))
        self.q.put(("state", None))

    @property
    def connected(self):
        return self.out is not None and not self._gone

    def _writer(self):
        while True:
            items = [self.q.get()]
            while True:                 # everything that is waiting at once: only the NEWEST state counts
                try:
                    items.append(self.q.get_nowait())
                except queue.Empty:
                    break
            lines, new_state = [], False
            for kind, data in items:
                if kind == "state":
                    new_state = True
                else:
                    lines.append({"type": kind, **data})
            if new_state:
                lines.append({"type": "state", **state.snapshot()})
            if self.out is None or self._gone:
                continue
            try:
                self.out.write("".join(json.dumps(m, ensure_ascii=False) + "\n" for m in lines).encode("utf-8"))
            except (BrokenPipeError, OSError, ValueError):
                self._gone = True
                self._release_all()
                if self.on_gone:
                    try:
                        self.on_gone()
                    except Exception:
                        pass

    def _release_all(self):
        with self._lock:
            for entry in self._waiting.values():
                entry[0].set()

    def send(self, kind, data=None):
        """Fire-and-forget message (blocklist, cancel)."""
        self.q.put((kind, dict(data or {})))

    def request(self, kind, data, timeout):
        """Send {"type": kind, "id": …, **data} and wait for /app/result. Returns (ok, text)."""
        if not self.connected:
            return False, i18n.t("app_missing")
        nr = next(self._ids)
        ev = threading.Event()
        with self._lock:
            self._waiting[nr] = [ev, None]
        self.q.put((kind, {"id": nr, **data}))
        ev.wait(timeout)
        with self._lock:
            _, answer = self._waiting.pop(nr, [None, None])
        if answer is None:
            return False, i18n.t("app_missing")
        return answer

    def result(self, nr, ok, text):
        with self._lock:
            entry = self._waiting.get(nr)
            if entry is not None:
                entry[1] = (bool(ok), text or "")
                entry[0].set()

    # --- the requests from docs/ARCHITECTURE.md ---
    def type_text(self, text, enter=False, timeout=8.0, click=None, allow_submit=False):
        data = {"text": text, "enter": bool(enter), "allow_submit": bool(allow_submit)}
        if click:
            data["click"] = [float(v) for v in click]
        return self.request("type_text", data, timeout + len(text) / 300)

    def keys(self, sequence, timeout=8.0, click=None, allow_submit=False):
        data = {"sequence": sequence, "allow_submit": bool(allow_submit)}
        if click:
            data["click"] = [float(v) for v in click]
        return self.request("keys", data, timeout)

    def screenshot(self, max_edge=1280, quality=0.7, timeout=6.0):
        return self.request("screenshot", {"max_edge": int(max_edge), "quality": float(quality)}, timeout)

    def act(self, steps, w, h, rules, timeout=30.0):
        return self.request("act", {"w": w, "h": h, "steps": steps, "rules": rules}, timeout)

    def draw(self, shapes, w, h, timeout=5.0):
        return self.request("draw", {"w": w, "h": h, "shapes": shapes}, timeout)

    def blocklist(self, sites):
        self._blocklist = list(sites)
        self.send("blocklist", {"sites": self._blocklist})

    def cancel(self):
        """Stop typing/acting now and remove drawings."""
        self.send("cancel")
