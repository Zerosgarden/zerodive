"""Whole-system smoke test on a real Mac: native app + real brain + real ear, silent, speech from a file.

  PYTHON=/path/to/python-with-requirements  python3 tests/integration_run.py

What it does: renders two spoken sentences into a WAV with `say -o` (nothing is played), starts the development app
(`scripts/dev_run.sh --no-onboarding`) with APP_SILENT=1 and the ear reading that WAV instead of the microphone,
opens a Chromium test page (Playwright) in front, wakes the assistant through the control server and checks:
the time question is answered without the model, "scroll down" scrolls the test page, the app/brain/ear all exit.
"""
import json
import os
import re
import signal
import subprocess
import sys
import tempfile
import time
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PY = os.environ.get("PYTHON", sys.executable)
ok_all = []


def check(name, ok, info=""):
    ok_all.append(bool(ok))
    print(f"{'✓' if ok else '✗'} {name}  {str(info)[:240]}", flush=True)


def children(pid):
    out = subprocess.run(["pgrep", "-P", str(pid)], capture_output=True, text=True).stdout.split()
    return [int(x) for x in out]


def env_of(pid):
    out = subprocess.run(["ps", "-wwE", "-o", "command=", "-p", str(pid)], capture_output=True, text=True).stdout
    return dict(re.findall(r"\b(APP_PORT|APP_TOKEN)=(\S+)", out))


def get(port, token, path):
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", headers={"X-App-Token": token})
    with urllib.request.urlopen(req, timeout=5) as r:
        return json.loads(r.read() or b"{}")


tmp = Path(tempfile.mkdtemp(prefix="integration-"))
wav = tmp / "speech.wav"
subprocess.run(["say", "-v", "Anna", "-o", str(wav), "--file-format=WAVE", "--data-format=LEI16@48000",
                "[[slnc 1200]] Wie spät ist es? [[slnc 4500]] Scroll runter. [[slnc 3000]]"], check=True)

from playwright.sync_api import sync_playwright  # noqa: E402

page_html = "<!doctype html><title>Integration</title><body style='height:4000px;font:30px sans-serif'>Top</body>"
with sync_playwright() as p:
    browser = p.chromium.launch(headless=False, args=["--window-position=60,60", "--window-size=1100,760"])
    page = browser.new_page()
    page.goto("data:text/html," + urllib.parse.quote(page_html))
    time.sleep(1.0)
    env = dict(os.environ, PYTHON=PY, APP_SILENT="1", APP_EAR_ARGS=f"--file {wav}", APP_NO_SOUNDS="1")
    app = subprocess.Popen([str(ROOT / "scripts" / "dev_run.sh"), "--no-onboarding"], env=env,
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    try:
        brain = None
        for _ in range(240):                       # first run builds the Swift targets
            time.sleep(0.5)
            app_pid = next((int(x) for x in subprocess.run(["pgrep", "-f", str(ROOT / "build" / "Assistent") + "( |$)"],
                                                           capture_output=True, text=True).stdout.split()), None)
            if app_pid:
                kids = [k for k in children(app_pid) if "brain" in subprocess.run(
                    ["ps", "-o", "command=", "-p", str(k)], capture_output=True, text=True).stdout]
                if kids:
                    brain = kids[0]
                    break
        check("app started the brain", brain, f"brain pid {brain}")
        e = env_of(brain) if brain else {}
        port, token = e.get("APP_PORT"), e.get("APP_TOKEN")
        check("brain env has port + token", port and token, port)
        for _ in range(40):                        # control server up?
            try:
                get(port, token, "/hub")
                break
            except Exception:
                time.sleep(0.5)
        subprocess.run(["osascript", "-e", 'tell application "System Events" to set frontmost of (first process whose '
                        'name contains "Chrome for Testing") to true'], capture_output=True)
        time.sleep(0.6)
        # "scroll down" without coordinates scrolls where the mouse is: put the mouse over the test page
        try:
            import Quartz
            cx, cy = page.evaluate("[window.screenX + window.outerWidth/2, window.screenY + window.outerHeight/2]")
            Quartz.CGWarpMouseCursorPosition((cx, cy))
        except Exception as e:
            print(f"(could not move the mouse: {e})")
        get(port, token, "/toggle")               # wake: the ear starts reading the WAV as microphone
        answered = scrolled = False
        hub = {}
        for _ in range(60):
            time.sleep(0.5)
            hub = get(port, token, "/hub")
            texts = [h["text"] for h in hub.get("history", [])]
            answered = answered or any(re.search(r"\b\d{1,2}[:.]\d{2}\b|Uhr", t) for t in texts if t)
            scrolled = scrolled or page.evaluate("window.scrollY") > 50
            if answered and scrolled:
                break
        check("time question answered without the model", answered, [h["text"] for h in hub.get("history", [])])
        check("'Scroll runter' scrolled the test page", scrolled, f"scrollY={page.evaluate('window.scrollY')}")
        ear = [k for k in children(brain) if "Ear" in subprocess.run(["ps", "-o", "command=", "-p", str(k)],
                                                                       capture_output=True, text=True).stdout]
        check("brain started the ear", ear, ear)
    finally:
        pids = subprocess.run(["pgrep", "-f", str(ROOT / "build" / "Assistent") + "( |$)"], capture_output=True,
                              text=True).stdout.split()
        for x in pids:
            os.kill(int(x), signal.SIGTERM)
        time.sleep(3)
        left = subprocess.run(["pgrep", "-f", "AssistentEar|-B -m brain"], capture_output=True, text=True).stdout
        check("app, brain and ear exited", not left.strip(), left.strip())
        browser.close()
log = Path.home() / "Library/Logs/Assistent/brain.log"
print("--- brain.log (tail) ---")
print("\n".join(log.read_text(errors="replace").splitlines()[-25:]) if log.exists() else "(no log)")
print(f"\n{sum(ok_all)}/{len(ok_all)} passed")
sys.exit(0 if all(ok_all) else 1)
