"""A fake ear speaking the ear protocol from docs/ARCHITECTURE.md – silent, for tests.

When the mic is switched on it "hears" the sentences from FAKE_EAR_SCRIPT (JSON list of {"after": s, "text": …},
seconds after the first mic-on). Play commands are answered at once (nothing audible). Every command is appended to
FAKE_EAR_LOG (one JSON line each)."""

import json
import os
import struct
import sys
import threading
import time

LOG = os.environ.get("FAKE_EAR_LOG")
SCRIPT = json.loads(os.environ.get("FAKE_EAR_SCRIPT") or "[]")
lock = threading.Lock()
mic = {"on": False, "started": False}


def say(event, **fields):
    with lock:
        sys.stdout.write(json.dumps({"event": event, **fields}) + "\n")
        sys.stdout.flush()


def log(**entry):
    if LOG:
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(json.dumps(entry) + "\n")


def hear():
    t0 = time.monotonic()
    for item in SCRIPT:
        while time.monotonic() - t0 < item["after"]:
            time.sleep(0.02)
        if not mic["on"]:
            continue
        text = item["text"]
        say("speech_start", t=time.monotonic())
        time.sleep(0.05)
        say("speech_sure", t=time.monotonic())
        say("partial", text=text[: max(1, len(text) // 2)])
        time.sleep(0.05)
        say("segment", text=text, duration=0.8, finalize=0.05, t=time.monotonic())


def main():
    log(args=sys.argv[1:])
    say("ready", aec=True)
    inp = sys.stdin.buffer
    while True:
        head = inp.read(5)
        if len(head) < 5:
            break
        kind = chr(head[0])
        (n,) = struct.unpack("<I", head[1:])
        data = inp.read(n).decode("utf-8") if n else ""
        log(kind=kind, data=data)
        if kind == "M":
            mic["on"] = data == "1"
            say("mic", on=mic["on"], aec=True)
            if mic["on"] and not mic["started"]:
                mic["started"] = True
                threading.Thread(target=hear, daemon=True).start()
        elif kind == "P":
            pid, _, path = data.partition("\t")
            say("playing", id=pid, duration=0.05)
            time.sleep(0.02)
            say("played", id=pid, ok=True)


if __name__ == "__main__":
    main()
