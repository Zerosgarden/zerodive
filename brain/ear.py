"""The ear: `$APP_EAR live --locale <bcp47>` (app/Sources/Ear). It opens the microphone itself with Apple's voice
processing (echo cancellation, noise filter), detects when the user speaks, transcribes on device, and also
plays the assistant's voice through the same audio path – so the assistant hears the user even while it talks.

stdin: framed commands (1 byte kind + 4 bytes little-endian length + payload):
  M "1"/"0" mic on/off · P "<id>\\t<path>" play a file (queued) · X stop playback · H pause · W resume ·
  E end the current speech segment now
stdout: JSON lines with field "event": ready · mic{on, aec} · speech_start · speech_sure · partial{text} ·
  segment{text, duration, finalize, t} · playing{id, duration} · played{id, ok} · info{text} · error{text}
The receiver additionally gets {"event": "gone"} when the ear process ended."""

import json
import struct
import subprocess
import threading
import time
from pathlib import Path

from . import config


class EarError(RuntimeError):
    pass


class LiveEar:
    def __init__(self, program=None, locale=None, extra=None, start_wait=15.0):
        program = program or config.EAR
        if not program or not Path(program).exists():
            raise EarError(f"ear executable not found: {program!r}")
        extra = list(config.EAR_ARGS if extra is None else extra)
        if config.SILENT and "--silent" not in extra:
            extra.append("--silent")
        self._lock = threading.Lock()
        self._receiver = None
        self._open = {}              # play id -> Event (set when played or cancelled)
        self._ok = {}
        self._nr = 0
        self._ready = threading.Event()
        self._progress_at = 0.0      # last download progress (the ear fetches a missing speech model before `ready`)
        self.download = None         # fraction 0..1 while the speech model downloads
        self._mic_ev = threading.Event()
        self._start_error = None
        self.mic_on = False
        self.aec = False
        self.gone = False
        self.proc = subprocess.Popen([str(program), "live", "--locale", locale or config.LANG, *extra],
                                     stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=None, bufsize=0,
                                     env=config.child_env())   # no API key, no token for the ear
        threading.Thread(target=self._read, daemon=True, name="ear-reader").start()
        # Wait for `ready`. A missing speech model is downloaded first (progress events): keep waiting as long as
        # progress keeps arriving (at most 15 min), otherwise give up after start_wait.
        start = time.monotonic()
        while not self._ready.wait(0.5):
            now = time.monotonic()
            if now - max(start, self._progress_at) > start_wait or now - start > 900:
                break
        if not self._ready.is_set() or self._start_error:
            reason = self._start_error or "not ready in time"
            self.close()
            raise EarError(f"ear: {reason}")

    def _read(self):
        for line in self.proc.stdout:
            try:
                ev = json.loads(line)
            except Exception:
                continue
            kind = ev.get("event")
            if kind == "ready":
                self.aec = bool(ev.get("aec", self.aec))
                self.download = None
                self._ready.set()
                continue
            if kind == "progress":
                self._progress_at = time.monotonic()
                self.download = float(ev.get("fraction") or 0.0)
                print(f"[ear] downloading speech model: {self.download * 100:.0f} %")
            if kind == "error" and not self._ready.is_set():
                self._start_error = ev.get("text", "error")
                self._ready.set()
                continue
            if kind == "mic":
                self.mic_on = bool(ev.get("on"))
                if "aec" in ev:
                    self.aec = bool(ev.get("aec"))
                self._mic_ev.set()
            elif kind == "error" and not self.mic_on:
                self._mic_ev.set()          # mic start failed -> release whoever waits
            elif kind == "played":
                with self._lock:
                    e = self._open.pop(ev.get("id"), None)
                    self._ok[ev.get("id")] = bool(ev.get("ok"))
                if e:
                    e.set()
            fn = self._receiver
            if fn:
                try:
                    fn(ev)
                except Exception as error:
                    print(f"[ear] receiver error: {error}")
        self.gone = True
        self.mic_on = False
        with self._lock:
            for e in self._open.values():
                e.set()
            self._open.clear()
        self._ready.set()
        self._mic_ev.set()
        fn = self._receiver
        if fn:
            try:
                fn({"event": "gone"})
            except Exception:
                pass

    @property
    def running(self):
        return not self.gone and self.proc.poll() is None

    def receiver(self, fn):
        self._receiver = fn

    def _send(self, kind, data=b""):
        with self._lock:
            try:
                self.proc.stdin.write(kind + struct.pack("<I", len(data)) + data)
            except (BrokenPipeError, OSError, ValueError) as e:
                raise EarError(f"ear not reachable: {e}")

    def mic(self, on, wait=3.0):
        """Mic on/off; waits for the confirmation. True if the mic is now in the wanted state."""
        if self.mic_on == on:
            return True
        self._mic_ev.clear()
        self._send(b"M", b"1" if on else b"0")
        self._mic_ev.wait(wait)
        return self.mic_on == on

    def play(self, path):
        """Queue an audio file. Returns an id for played()."""
        with self._lock:
            self._nr += 1
            pid = f"s{self._nr}"
            self._open[pid] = threading.Event()
        try:
            self._send(b"P", f"{pid}\t{path}".encode("utf-8"))
        except EarError:
            with self._lock:
                e = self._open.pop(pid, None)
                self._ok[pid] = False
            if e:
                e.set()
        return pid

    def played(self, pid):
        with self._lock:
            e = self._open.get(pid)
        return e is None or e.is_set()

    def result(self, pid):
        return self._ok.get(pid)

    @property
    def playing(self):
        with self._lock:
            return bool(self._open)

    def _quiet(self, kind):
        try:
            self._send(kind)
        except EarError:
            pass

    def stop(self):
        self._quiet(b"X")

    def pause(self):
        self._quiet(b"H")

    def resume(self):
        self._quiet(b"W")

    def end_segment(self):
        self._quiet(b"E")

    def close(self):
        try:
            self.proc.stdin.close()
        except Exception:
            pass
        try:
            self.proc.wait(timeout=2)
        except Exception:
            self.proc.kill()
