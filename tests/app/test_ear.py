"""Ear (speech engine), silently: --languages, --install for an installed language (no download), and live mode
with a WAV file instead of the microphone (--file) and silent playback (--silent).

The test speech is rendered with `say -o` into a file (nothing is played). Uses the first installed language.
Run:  python3 tests/app/test_ear.py      (after: cd app && swift build)
"""
import json
import os
import struct
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from harness import ROOT, check, summary  # noqa: E402

EAR = str(ROOT / "app/.build/debug/Ear")
SENTENCES = {"de": ("Öffne bitte den Rechner und such nach Katzen.", ["rechner", "katzen"]),
             "en": ("Please open the calculator and search for cats.", ["calculator", "cats"])}

out = subprocess.run([EAR, "--languages"], capture_output=True, text=True, timeout=60).stdout
langs = json.loads(out)["languages"]
installed = [l for l in langs if l["installed"]]
check("--languages lists languages", len(langs) > 10, f"{len(langs)} languages, installed: {[l['id'] for l in installed]}")
usable = [l for l in installed if l["id"].split("-")[0] in SENTENCES]
if not usable:
    print("no installed language with a test sentence – skipping the live part (no downloads in tests)")
    sys.exit(summary())
lang = usable[0]["id"]

t0 = time.time()
p = subprocess.run([EAR, "--install", lang], capture_output=True, text=True, timeout=60)
events = [json.loads(z) for z in p.stdout.splitlines() if z.strip()]
check("--install of an installed language: done at once, no download",
      p.returncode == 0 and events and events[-1].get("event") == "installed" and not any(e.get("event") == "progress" for e in events),
      f"{time.time() - t0:.1f} s {events}")

# test speech: rendered into a file, never played; 1.5 s silence at the end so the segment closes
tmp = Path(tempfile.mkdtemp(prefix="eartest-", dir="/tmp"))
text, words = SENTENCES[lang.split("-")[0]]
voices = subprocess.run(["say", "-v", "?"], capture_output=True, text=True).stdout
voice = next((z.split()[0] for z in voices.splitlines() if lang.replace("-", "_") in z), None)
cmd = ["say", "-o", str(tmp / "s.aiff")] + (["-v", voice] if voice else []) + ["[[slnc 600]] " + text + " [[slnc 1500]]"]
subprocess.run(cmd, check=True)
subprocess.run(["afconvert", "-f", "WAVE", "-d", "LEI16@16000", str(tmp / "s.aiff"), str(tmp / "s.wav")], check=True)
subprocess.run(["afconvert", "-f", "WAVE", "-d", "LEI16@24000", str(tmp / "s.aiff"), str(tmp / "play.wav")], check=True)


def frame(kind, payload=b""):
    return kind.encode() + struct.pack("<I", len(payload)) + payload


ear = subprocess.Popen([EAR, "live", "--locale", lang, "--file", str(tmp / "s.wav"), "--silent"],
                       stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
got = []
lock = threading.Lock()


def read():
    for line in ear.stdout:
        try:
            e = json.loads(line)
        except Exception:
            continue
        e["_t"] = time.time()
        with lock:
            got.append(e)


threading.Thread(target=read, daemon=True).start()


def wait_for(name, timeout):
    end = time.time() + timeout
    while time.time() < end:
        with lock:
            for e in got:
                if e.get("event") == name:
                    return e
        time.sleep(0.05)
    return None


ready = wait_for("ready", 30)
check("live: ready", ready is not None, ready)
ear.stdin.write(frame("M", b"1")); ear.stdin.flush()
mic = wait_for("mic", 5)
check("live: mic on (file)", mic and mic.get("on") is True and mic.get("file") is True, mic)
seg = wait_for("segment", 20)
check("live: speech_start before the segment", wait_for("speech_start", 1) is not None)
partial = wait_for("partial", 1)
check("live: partial text while speaking", partial is not None and partial.get("text"), partial)
recognized = (seg or {}).get("text", "").lower()
check("live: segment with the spoken words", seg is not None and all(w in recognized for w in words),
      f"{seg and seg.get('text')!r} duration={seg and round(seg.get('duration', 0), 2)} finalize={seg and round(seg.get('finalize', 0), 3)}")

ear.stdin.write(frame("P", f"a1\t{tmp / 'play.wav'}".encode())); ear.stdin.flush()
playing = wait_for("playing", 5)
check("playback (silent): playing with duration", playing and playing.get("id") == "a1" and playing.get("duration", 0) > 1, playing)
ear.stdin.write(frame("P", f"a2\t{tmp / 'play.wav'}".encode())); ear.stdin.flush()
time.sleep(0.3)
ear.stdin.write(frame("X")); ear.stdin.flush()
time.sleep(0.5)
with lock:
    played = [e for e in got if e.get("event") == "played"]
check("stop (X): queued audio reported as stopped", {e.get("id") for e in played} >= {"a1", "a2"} and all(not e.get("ok") for e in played), played)
ear.stdin.close()
try:
    ear.wait(5)
    check("ear exits when stdin closes", True)
except subprocess.TimeoutExpired:
    ear.kill()
    check("ear exits when stdin closes", False)
sys.exit(summary())
