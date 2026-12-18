"""The app as the brain's parent: launch, environment, token, log, protocol robustness, restart after a crash.
(Esc Esc is tested in test_hands.py, where a test window is guaranteed to be in front.)

Run:  python3 tests/app/test_brain_process.py      (after: cd app && swift build)
"""
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from harness import App, NAME, check, summary  # noqa: E402

app = App(defaults={"blockedSites": ["bank.example", "broker.example"], "language": "de-DE"},
          extra_env={"GITHUB_TOKEN": "ghp_test", "AWS_SECRET_ACCESS_KEY": "aws_test", "OPENAI_API_KEY": "sk-other",
                     "SSH_AUTH_SOCK": "/tmp/ssh.sock"})
try:
    info = app.cmd({"cmd": "env"})
    env = info["env"]
    keys = set(info.get("keys", []))
    check("env allow-list: no GITHUB_TOKEN / AWS / other API keys / SSH agent",
          not keys & {"GITHUB_TOKEN", "AWS_SECRET_ACCESS_KEY", "OPENAI_API_KEY", "SSH_AUTH_SOCK"}, sorted(keys)[:40])
    check("env allow-list keeps PATH and HOME", {"PATH", "HOME"} <= keys)
    check("brain started by the app (ppid = app pid; /bin/sh exec keeps it direct)",
          info["ppid"] == app.proc.pid, f"ppid {info['ppid']} app {app.proc.pid}")
    check("APP_PARENT_PID = app pid", env.get("APP_PARENT_PID") == str(app.proc.pid))
    check("APP_PORT is a port", env.get("APP_PORT", "").isdigit() and 1024 < int(env["APP_PORT"]) < 65536, env.get("APP_PORT"))
    check("APP_TOKEN random and long", len(env.get("APP_TOKEN", "")) >= 30)
    check("APP_NAME", env.get("APP_NAME") == NAME)
    check("APP_LANG from settings", env.get("APP_LANG") == "de-DE", env.get("APP_LANG"))
    check("APP_VOICE default for the language", env.get("APP_VOICE") == "de-DE-ConradNeural", env.get("APP_VOICE"))
    check("APP_EAR points to the Ear", env.get("APP_EAR", "").endswith("/Ear") and os.path.exists(env["APP_EAR"]), env.get("APP_EAR"))
    check("APP_SUPPORT exists", os.path.isdir(env.get("APP_SUPPORT", "/nonexistent")), env.get("APP_SUPPORT"))
    check("APP_BLOCKED from settings", env.get("APP_BLOCKED") == "bank.example,broker.example", env.get("APP_BLOCKED"))
    check("bytecode/user-site off", env.get("PYTHONDONTWRITEBYTECODE") == "1" and env.get("PYTHONNOUSERSITE") == "1")
    check("APP_BRAIN_CMD not passed on", "APP_BRAIN_CMD" not in env)
    check("no API key without Keychain", "ANTHROPIC_API_KEY" not in env)

    # stderr -> brain.log
    log = Path.home() / f"Library/Logs/{NAME}/brain.log"
    time.sleep(0.5)
    check("brain stderr goes to brain.log", log.exists() and "fake brain stderr marker" in log.read_text(errors="ignore"))

    # protocol robustness: garbage and unknown types do not crash the app
    app.cmd({"cmd": "raw", "line": "this is not json"})
    app.send({"type": "no_such_type"})
    app.send({"type": "state", "active": True, "status": "thinking", "you": "test", "assistant": "", "seq": 1})
    time.sleep(0.5)
    check("app survives garbage + unknown messages", app.proc.poll() is None)

    # an over-long line (3 MB without a newline) is dropped, the protocol keeps working afterwards
    app.cmd({"cmd": "longline", "n": 3_000_000})
    app.cmd({"cmd": "raw", "line": ""})                    # ends the long line
    time.sleep(0.5)
    r = app.request({"type": "draw", "w": 1280, "h": 832, "shapes": []})
    check("over-long stdout line dropped, next request still answered", r.get("ok") == "1" and app.proc.poll() is None, r)
    check("app log mentions the dropped line", any("over-long line" in z for z in app.log), [z for z in app.log if "brain stdout" in z][-2:])

    # every request carries the token
    app.cmd({"cmd": "clear"})
    r = app.request({"type": "draw", "w": 1280, "h": 832, "shapes": []})
    check("request answered via /app/result (draw clear)", r.get("ok") == "1", r)
    reqs = app.requests()
    check("all app requests carry the right token", reqs and all(q["token_ok"] for q in reqs), reqs[-3:])

    # crash -> restart (at most every 10 s)
    old = app.cmd({"cmd": "env"})
    t0 = time.time()
    try:
        app.cmd({"cmd": "exit", "code": 3}, timeout=3)
    except Exception:
        pass
    os.unlink(app.sock) if os.path.exists(app.sock) else None
    new = app.wait_brain(timeout=20)
    dt = time.time() - t0
    check("crashed brain is restarted", new["pid"] != old["pid"], f"{old['pid']} -> {new['pid']} after {dt:.1f} s")
    check("restart waits until 10 s after the last start", 3 <= dt <= 14, f"{dt:.1f} s")
    check("fresh port/token after restart", new["env"]["APP_TOKEN"] != old["env"]["APP_TOKEN"])
    check("app log mentions the restart", any("brain restart in" in z for z in app.log), [z for z in app.log if "brain" in z][-3:])
finally:
    pid_brain = None
    try:
        pid_brain = app.cmd({"cmd": "env"}, timeout=2)["pid"]
    except Exception:
        pass
    app.close()
    if pid_brain:
        time.sleep(2.5)
        alive = True
        try:
            os.kill(pid_brain, 0)
        except OSError:
            alive = False
        check("brain ends with the app", not alive)

# after 5 crashes within 2 minutes the app stops restarting (no endless loop) and says so
app = App(extra_env={"APP_RESTART_DELAY": "0.3"})
try:
    pids = []
    for i in range(5):
        pids.append(app.cmd({"cmd": "env"})["pid"])
        try:
            app.cmd({"cmd": "exit", "code": 3}, timeout=3)
        except Exception:
            pass
        if os.path.exists(app.sock):
            os.unlink(app.sock)
        if i < 4:
            app.wait_brain(timeout=10)
    time.sleep(3)
    check("no restart after the 5th crash in a row", not os.path.exists(app.sock), pids)
    check("app log says it gave up", any("not restarting" in z for z in app.log), [z for z in app.log if "brain" in z][-3:])
    check("app itself keeps running", app.proc.poll() is None)
finally:
    app.close()

sys.exit(summary())
