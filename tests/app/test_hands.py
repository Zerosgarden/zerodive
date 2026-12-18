"""Hands end to end through the real app + fake brain: screenshot, click, mouse returns, never/needs_consent rules,
double/right click, click+type, keys, Return rules, drag, scroll, blocked site, cancel, user input aborts,
Esc Esc only while busy, drawing (hidden from the app's own screenshot).

Everything happens in an own Chromium test window; before every action the test checks that it is in front.
Needs: Playwright with Chromium, pyobjc-framework-Quartz, the permissions Accessibility + Screen Recording +
Input Monitoring for the program that runs the test.
Second mouse (default): clicks on buttons/links/fields happen through Accessibility and the real pointer never moves;
the user may move and click their own mouse meanwhile; typing stops when another app comes to the front.
Run:  python tests/app/test_hands.py [--share] [--classic]
      --share:   drawings/pointer visible to screencapture, saved to build/previews
      --classic: second mouse off (every click with the real mouse, pointer returned afterwards)
"""
import json
import os
import re
import subprocess
import sys
import threading
import time
import urllib.parse
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from harness import ROOT, App, check, summary  # noqa: E402
import Quartz  # noqa: E402
from playwright.sync_api import sync_playwright  # noqa: E402

RULES_NONE = {"never": ["buy", "buy now", "kaufen", "jetzt kaufen", "pay", "checkout", "acheter", "購入"],
              "needs_consent": ["send", "senden", "delete", "löschen", "sign in", "anmelden"],
              "allow_submit": False, "consented": {}, "blocked": []}
RULES_SEND_OK = dict(RULES_NONE, needs_consent=["delete", "löschen", "sign in", "anmelden"], allow_submit=True,
                     consented={"submit": ["send", "senden"]})

PAGE = """<!doctype html><meta charset=utf-8><title>Hands Test</title>
<body style="font:18px sans-serif;margin:0;height:3000px">
<div style="position:fixed;top:0;left:0;right:0;background:#fff;padding:10px;z-index:9">
<button id=next style="font-size:18px">Next</button>
<button id=buy style="font-size:18px">Buy now</button>
<button id=send style="font-size:18px">Send</button>
<span id=dbl style="padding:8px;background:#eee">Double-click here</span>
<span id=right style="padding:8px;background:#ddf">Right-click here</span>
<button id=buyfr style="font-size:18px">Acheter</button>
<button id=buyjp style="font-size:18px">今すぐ購入</button> <a id=lnk href="#x" style="font-size:18px">Link</a><br><br>
<input id=field style="width:300px;font-size:18px" placeholder="Search">
<textarea id=ta style="width:300px;height:40px"></textarea>
<div id=dragA style="display:inline-block;width:60px;height:30px;background:#fc8">A</div>
<div id=dragB style="display:inline-block;width:60px;height:30px;margin-left:120px;background:#8cf">B</div>
<button id=trash aria-label="Delete" style="width:70px;height:30px;margin-left:40px">Delete</button>
</div>
<script>
window.z={next:0,buy:0,send:0,dbl:0,right:0,enterField:0,enterTa:0,down:null,up:null,buyfr:0,buyjp:0,lnk:0};
lnk.onclick=e=>{z.lnk++;e.preventDefault()};
buyfr.onclick=()=>z.buyfr++; buyjp.onclick=()=>z.buyjp++;
next.onclick=()=>z.next++; buy.onclick=()=>z.buy++; send.onclick=()=>z.send++;
dbl.ondblclick=()=>z.dbl++; right.oncontextmenu=(e)=>{z.right++;e.preventDefault()};
field.onkeydown=e=>{if(e.key==='Enter')z.enterField++}; ta.onkeydown=e=>{if(e.key==='Enter')z.enterTa++};
document.addEventListener('mousedown',e=>z.down=[e.clientX,e.clientY]);
document.addEventListener('mouseup',e=>z.up=[e.clientX,e.clientY]);
</script></body>"""


def front_pid():
    asn = subprocess.run(["lsappinfo", "front"], capture_output=True, text=True).stdout.strip()
    out = subprocess.run(["lsappinfo", "info", "-only", "pid", asn], capture_output=True, text=True).stdout
    m = re.search(r'pid"?\s*=\s*(\d+)', out)
    return int(m.group(1)) if m else -1


def chromium_pid():
    out = subprocess.run(["ps", "-axo", "pid=,command="], capture_output=True, text=True).stdout
    for line in out.splitlines():
        pid, _, cmd = line.strip().partition(" ")
        if "Chrom" in cmd and "ms-playwright" in cmd and "--type=" not in cmd and "/Contents/MacOS/" in cmd:
            return int(pid)
    return -1


def bring_front(pid):
    subprocess.run(["osascript", "-e", f'tell application "System Events" to set frontmost of (first process whose unix id is {pid}) to true'],
                   capture_output=True)
    time.sleep(0.6)


share = "--share" in sys.argv
classic = "--classic" in sys.argv
WITHOUT = "without your mouse"
app = App(extra_args=["--share"] if share else [], defaults={"language": "en-US", "secondMouse": not classic})
print(f"mode: {'classic (real mouse)' if classic else 'second mouse'}", flush=True)
try:
    with sync_playwright() as p:
        b = p.chromium.launch(headless=False, args=["--window-position=90,90", "--window-size=900,640"])
        page = b.new_page()
        page.goto("data:text/html;charset=utf-8," + urllib.parse.quote(PAGE))
        pid = chromium_pid()
        bring_front(pid)
        check("test window is in front", front_pid() == pid, f"front {front_pid()} chromium {pid}")
        if front_pid() != pid:
            raise SystemExit("test window not in front – stopping (never act on other windows)")

        r = app.request({"type": "screenshot", "max_edge": 1280, "quality": 0.7})
        info = json.loads(r["text"]) if r.get("ok") == "1" else {}
        check("screenshot", r.get("ok") == "1" and os.path.exists(info.get("path", "")), {k: info.get(k) for k in ("w", "h", "app", "window", "mouse")})
        W, H = info.get("w", 1280), info.get("h", 832)
        area = Quartz.CGDisplayBounds(Quartz.CGMainDisplayID())
        check("screenshot ≤ 1280 px, screen aspect ratio", max(W, H) <= 1280 and abs(W / H - area.size.width / area.size.height) < 0.01, f"{W}×{H}")
        check("front app reported", "Chrom" in info.get("app", ""), info.get("app"))
        if info.get("path"):
            os.unlink(info["path"])

        def centre(sel):
            g = page.evaluate("""(sel)=>{const r=document.querySelector(sel).getBoundingClientRect();
                return [window.screenX + r.left + r.width/2, window.screenY + (window.outerHeight-window.innerHeight) + r.top + r.height/2]}""", sel)
            return ((g[0] - area.origin.x) * W / area.size.width, (g[1] - area.origin.y) * H / area.size.height)

        def z():
            return page.evaluate("window.z")

        def act(steps, rules=RULES_NONE, timeout=20):
            if front_pid() != pid:
                return {"ok": "?", "text": f"STOP: front is {front_pid()}"}
            return app.request({"type": "act", "w": W, "h": H, "steps": steps, "rules": rules}, timeout=timeout)

        mouse_before = Quartz.CGEventGetLocation(Quartz.CGEventCreate(None))
        x, y = centre("#next")
        r = act([{"op": "click", "x": x, "y": y, "line": "click next"}]); time.sleep(0.2)
        check("click on Next (first click already sees the button name)", r.get("ok") == "1" and z()["next"] == 1 and "Next" in r.get("text", ""), r.get("text"))
        mouse = Quartz.CGEventGetLocation(Quartz.CGEventCreate(None))
        check("mouse returns" if classic else "real pointer did not move", abs(mouse.x - mouse_before.x) < 2
              and abs(mouse.y - mouse_before.y) < 2, f"{mouse_before.x:.0f},{mouse_before.y:.0f} -> {mouse.x:.0f},{mouse.y:.0f}")
        if classic:
            check("classic: no second-mouse wording", WITHOUT not in r.get("text", ""), r.get("text"))
        else:
            check("second mouse: button pressed without the mouse", WITHOUT in r.get("text", ""), r.get("text"))

        def pointer():
            m = Quartz.CGEventGetLocation(Quartz.CGEventCreate(None))
            return (round(m.x), round(m.y))

        if not classic:
            for sel, key, what in (("#lnk", "lnk", "link"), ("#field", None, "field")):
                before_ptr = pointer()
                x, y = centre(sel)
                r = act([{"op": "click", "x": x, "y": y, "line": f"click {sel}"}]); time.sleep(0.2)
                moved = pointer() != before_ptr
                ok = r.get("ok") == "1" and WITHOUT in r.get("text", "") and not moved
                if key:
                    ok = ok and z()[key] == 1
                else:
                    ok = ok and page.evaluate("document.activeElement.id") == "field"
                check(f"second mouse: {what} without the mouse, pointer still", ok, f"{r.get('text')} moved={moved}")

        x, y = centre("#buy")
        r = act([{"op": "click", "x": x, "y": y, "line": "click buy"}]); time.sleep(0.2)
        check("“Buy now” refused (never)", r.get("ok") == "0" and z()["buy"] == 0, r.get("text"))

        x, y = centre("#send")
        r = act([{"op": "click", "x": x, "y": y, "line": "click send"}]); time.sleep(0.2)
        check("Send without consent refused", r.get("ok") == "0" and z()["send"] == 0, r.get("text"))
        r = act([{"op": "click", "x": x, "y": y, "line": "click send"}], rules=RULES_SEND_OK); time.sleep(0.2)
        check("Send with consent clicked + marked [consent:submit]", r.get("ok") == "1" and z()["send"] == 1
              and "[consent:submit]" in r.get("text", ""), r.get("text"))

        for sel, word in (("#buyfr", "Acheter"), ("#buyjp", "今すぐ購入")):
            x, y = centre(sel)
            r = act([{"op": "click", "x": x, "y": y, "line": f"click {sel}"}]); time.sleep(0.2)
            check(f"“{word}” refused (never, other language)", r.get("ok") == "0" and z()[sel[1:]] == 0, r.get("text"))

        x, y = centre("#dbl")
        r = act([{"op": "click", "x": x, "y": y, "count": 2, "line": "double dbl"}]); time.sleep(0.2)
        check("double click", r.get("ok") == "1" and z()["dbl"] == 1, r.get("text"))

        x, y = centre("#right")
        r = act([{"op": "click", "x": x, "y": y, "button": "right", "line": "rightclick"}]); time.sleep(0.2)
        check("right click", r.get("ok") == "1" and z()["right"] == 1, r.get("text"))
        if not classic:
            check("second mouse: right click via AXShowMenu", WITHOUT in r.get("text", ""), r.get("text"))

        x, y = centre("#field")
        r = act([{"op": "click", "x": x, "y": y, "line": "click field"}, {"op": "type", "text": "hello world", "line": 'type "hello world"'}])
        time.sleep(0.2)
        check("click into field + type", r.get("ok") == "1" and page.evaluate("field.value") == "hello world", r.get("text"))
        r = act([{"op": "key", "keys": "cmd+a", "line": "press cmd+a"}, {"op": "key", "keys": "delete", "line": "press delete"}])
        time.sleep(0.2)
        check("cmd+a + delete empties the field", r.get("ok") == "1" and page.evaluate("field.value") == "", r.get("text"))
        r = act([{"op": "key", "keys": "return", "line": "press return"}]); time.sleep(0.2)
        check("Return in a search field allowed", r.get("ok") == "1" and z()["enterField"] == 1, r.get("text"))

        x, y = centre("#ta")
        r = act([{"op": "click", "x": x, "y": y, "line": "click ta"}, {"op": "key", "keys": "return", "line": "press return"}]); time.sleep(0.2)
        check("Return in a text area without consent refused", r.get("ok") == "0" and z()["enterTa"] == 0, r.get("text"))
        if not classic:
            check("second mouse: text area focused via Accessibility", WITHOUT in r.get("text", "")
                  and page.evaluate("document.activeElement.id") == "ta", r.get("text"))
        r = act([{"op": "key", "keys": "return", "line": "press return"}], rules=RULES_SEND_OK); time.sleep(0.2)
        check("Return in a text area with allow_submit, marked [consent:submit]", r.get("ok") == "1" and z()["enterTa"] == 1
              and "[consent:submit]" in r.get("text", ""), r.get("text"))
        r = act([{"op": "key", "keys": "ctrl+return", "line": "press ctrl+return"}]); time.sleep(0.2)
        check("ctrl+Return in a text area without consent refused", r.get("ok") == "0" and z()["enterTa"] == 1, r.get("text"))
        page.evaluate("ta.value=''")
        r = app.request({"type": "type_text", "text": "line\rbreak", "enter": False}); time.sleep(0.3)
        check("type_text: a lone \\r is stripped (no Return)", r.get("ok") == "1" and page.evaluate("ta.value") == "linebreak"
              and z()["enterTa"] == 1, f"{r.get('text')} value={page.evaluate('ta.value')!r}")
        r = app.request({"type": "keys", "sequence": "return"}); time.sleep(0.2)
        check("keys: Return in a text area without allow_submit refused", r.get("ok") == "0" and z()["enterTa"] == 1, r.get("text"))
        r = app.request({"type": "keys", "sequence": "return", "allow_submit": True}); time.sleep(0.2)
        check("keys: Return with allow_submit, marked", r.get("ok") == "1" and z()["enterTa"] == 2
              and "[consent:submit]" in r.get("text", ""), r.get("text"))
        r = app.request({"type": "type_text", "text": "hi", "enter": True}); time.sleep(0.2)
        check("type_text enter in a text area without allow_submit refused (nothing typed)", r.get("ok") == "0"
              and z()["enterTa"] == 2, r.get("text"))
        # Return/Space on a focused button: same word checks as a click
        page.evaluate("buy.focus()"); time.sleep(0.2)
        r = act([{"op": "key", "keys": "space", "line": "press space"}], rules=RULES_SEND_OK); time.sleep(0.2)
        check("Space on a focused “Buy now” refused", r.get("ok") == "0" and z()["buy"] == 0, r.get("text"))
        page.evaluate("next.focus()"); time.sleep(0.2)
        r = act([{"op": "key", "keys": "return", "line": "press return"}]); time.sleep(0.2)
        check("Return on a focused button without consent refused", r.get("ok") == "0", r.get("text"))

        # type_text / keys messages (the text_tippen / tasten_druecken path)
        x, y = centre("#field")
        r = app.request({"type": "type_text", "text": "Grüße 😀", "enter": False, "click": [x, y, W, H]}); time.sleep(0.2)
        check("type_text with click (umlauts + emoji)", r.get("ok") == "1" and page.evaluate("field.value") == "Grüße 😀", r.get("text"))
        r = app.request({"type": "keys", "sequence": "delete*2"}); time.sleep(0.2)
        check("keys delete*2 (emoji = 2 deletes? at least shorter)", r.get("ok") == "1" and len(page.evaluate("field.value")) < 8, r.get("text"))
        r = app.request({"type": "keys", "sequence": "cmd+q"})
        check("keys outside the allow list refused", r.get("ok") == "0", r.get("text"))

        xa, ya = centre("#dragA")
        xb, yb = centre("#dragB")
        r = act([{"op": "drag", "x": xa, "y": ya, "x2": xb, "y2": yb, "line": "drag"}]); time.sleep(0.2)
        zz = z()
        box = page.evaluate("(()=>{const r=dragB.getBoundingClientRect();return [r.left,r.top,r.right,r.bottom]})()")
        check("drag ends on B", r.get("ok") == "1" and zz["up"] and box[0] <= zz["up"][0] <= box[2] and box[1] <= zz["up"][1] <= box[3],
              f"{r.get('text')} up={zz['up']} B={box}")
        xt, yt = centre("#trash")
        page.evaluate("z.up=null")
        r = act([{"op": "drag", "x": xa, "y": ya, "x2": xt, "y2": yt, "line": "drag to delete"}]); time.sleep(0.2)
        check("drag onto “Delete” without consent refused (drop target checked)", r.get("ok") == "0" and z()["up"] is None,
              r.get("text"))

        r = act([{"op": "scroll", "dx": 0, "dy": 400, "line": "scroll down"}]); time.sleep(0.5)
        y1 = page.evaluate("window.scrollY")
        check("scroll down (no x/y)", r.get("ok") == "1" and y1 > 50, f"scrollY={y1}")
        r = act([{"op": "scroll", "x": W * 0.3, "y": H * 0.6, "dx": 0, "dy": -400, "line": "scroll up"}]); time.sleep(0.5)
        y2 = page.evaluate("window.scrollY")
        check("scroll up (with x/y)", r.get("ok") == "1" and y2 < y1, f"scrollY {y1} -> {y2}")

        # blocked site: from the per-request rules, from the blocklist message
        page.evaluate("document.title='Example Broker Login'"); time.sleep(0.4)
        x, y = centre("#next")
        before = z()["next"]
        r = act([{"op": "click", "x": x, "y": y, "line": "click next"}], rules=dict(RULES_NONE, blocked=["examplebroker"])); time.sleep(0.2)
        check("blocked site (rules.blocked): click refused", r.get("ok") == "0" and z()["next"] == before, r.get("text"))
        app.send({"type": "blocklist", "sites": ["example broker"]}); time.sleep(0.3)
        r = act([{"op": "click", "x": x, "y": y, "line": "click next"}]); time.sleep(0.2)
        check("blocked site (blocklist message): click refused", r.get("ok") == "0" and z()["next"] == before, r.get("text"))
        app.send({"type": "blocklist", "sites": []})
        page.evaluate("document.title='Hands Test'"); time.sleep(0.3)

        if not classic:
            # the user moves + clicks their own mouse during a batch: the assistant keeps going, the pointer stays put
            x, y = centre("#next")
            before_next = z()["next"]
            ex, ey = centre("#dragB")
            spot = (area.origin.x + ex * area.size.width / W, area.origin.y + (ey + 250) * area.size.height / H)  # empty page area
            out = {}
            th = threading.Thread(target=lambda: out.update(act([{"op": "wait", "ms": 900, "line": "wait 900"},
                                                                 {"op": "click", "x": x, "y": y, "line": "click next"}])))
            th.start(); time.sleep(0.3)
            Quartz.CGWarpMouseCursorPosition(spot)
            for t in (Quartz.kCGEventMouseMoved, Quartz.kCGEventLeftMouseDown, Quartz.kCGEventLeftMouseUp):
                Quartz.CGEventPost(Quartz.kCGHIDEventTap, Quartz.CGEventCreateMouseEvent(None, t, spot, Quartz.kCGMouseButtonLeft))
                time.sleep(0.03)
            th.join(8)
            m = Quartz.CGEventGetLocation(Quartz.CGEventCreate(None))
            check("second mouse: user clicks meanwhile, assistant still clicks", out.get("ok") == "1"
                  and z()["next"] == before_next + 1, out.get("text"))
            check("second mouse: the pointer stays where the user put it", abs(m.x - spot[0]) < 2 and abs(m.y - spot[1]) < 2,
                  f"{m.x:.0f},{m.y:.0f} vs {spot[0]:.0f},{spot[1]:.0f}")

            # another app comes to the front while typing -> typing stops, nothing lands in the other app
            other_bin = Path("/tmp") / "apptest-other-window"
            subprocess.run(["swiftc", "-O", str(Path(__file__).resolve().parent / "other_window.swift"), "-o", str(other_bin)],
                           check=True, capture_output=True)
            other = subprocess.Popen([str(other_bin)], stdout=subprocess.PIPE, text=True)
            other.stdout.readline()            # READY
            bring_front(pid)
            if front_pid() == pid:
                page.evaluate("field.value=''")
                x, y = centre("#field")
                out = {}
                th = threading.Thread(target=lambda: out.update(app.request(
                    {"type": "type_text", "text": "x" * 4000, "enter": False, "click": [x, y, W, H]}, timeout=30)))
                th.start(); time.sleep(0.5)
                other.send_signal(__import__("signal").SIGUSR1)
                th.join(30)
                time.sleep(0.3)
                other.terminate()
                rest = other.communicate(timeout=5)[0]
                leaked = next((l[6:] for l in rest.splitlines() if l.startswith("FIELD:")), "?")
                typed = len(page.evaluate("field.value"))
                check("second mouse: typing stops when another app comes to the front", out.get("ok") == "0"
                      and "another app" in out.get("text", "") and 0 < typed < 4000 and leaked == "",
                      f"{out.get('text')} · typed {typed} · other window got {leaked!r}")

                # the user switches apps BETWEEN the click into the field and the typing: the text must not go
                # into the app that is now in front (it belongs to the field that was clicked)
                other = subprocess.Popen([str(other_bin)], stdout=subprocess.PIPE, text=True)
                other.stdout.readline()        # READY
                bring_front(pid)
                if front_pid() == pid:
                    page.evaluate("field.value=''")
                    x, y = centre("#field")
                    out = {}
                    th = threading.Thread(target=lambda: out.update(act(
                        [{"op": "click", "x": x, "y": y, "line": "click field"},
                         {"op": "wait", "ms": 1500, "line": "wait 1500"},
                         {"op": "type", "text": "hello", "line": 'type "hello"'}], timeout=20)))
                    th.start(); time.sleep(0.7)
                    other.send_signal(__import__("signal").SIGUSR1)
                    th.join(20)
                    time.sleep(0.3)
                    other.terminate()
                    rest = other.communicate(timeout=5)[0]
                    leaked = next((l[6:] for l in rest.splitlines() if l.startswith("FIELD:")), "?")
                    typed = page.evaluate("field.value")
                    check("second mouse: app switch between click and typing -> nothing typed anywhere",
                          out.get("ok") == "0" and "another app" in out.get("text", "") and typed == "" and leaked == "",
                          f"{out.get('text')} · page field {typed!r} · other window got {leaked!r}")
                else:
                    other.terminate()
            else:
                other.terminate()
            bring_front(pid)

        # cancel and real user input abort acting
        t0 = time.time()
        out = {}
        th = threading.Thread(target=lambda: out.update(act([{"op": "wait", "ms": 4000, "line": "wait 4000"}])))
        th.start(); time.sleep(0.5)
        app.send({"type": "cancel"})
        th.join(6)
        check("cancel stops acting", out.get("ok") == "0" and time.time() - t0 < 2.5, f"{time.time() - t0:.1f}s · {out.get('text')}")
        t0 = time.time()
        out = {}
        th = threading.Thread(target=lambda: out.update(act([{"op": "wait", "ms": 4000, "line": "wait 4000"}])))
        th.start(); time.sleep(0.5)
        for down in (True, False):   # F19 = harmless; without the app's tag = "the user"
            Quartz.CGEventPost(Quartz.kCGHIDEventTap, Quartz.CGEventCreateKeyboardEvent(None, 80, down))
        th.join(6)
        check("user's own key press stops acting", out.get("ok") == "0" and "user" in out.get("text", ""), f"{time.time() - t0:.1f}s · {out.get('text')}")
        if classic:
            # classic mode: the user's own CLICK also stops acting
            out = {}
            th = threading.Thread(target=lambda: out.update(act([{"op": "wait", "ms": 4000, "line": "wait 4000"}])))
            th.start(); time.sleep(0.5)
            ex, ey = centre("#dragB")      # an empty spot inside the test page (never click outside it)
            here = (area.origin.x + ex * area.size.width / W, area.origin.y + (ey + 250) * area.size.height / H)
            Quartz.CGWarpMouseCursorPosition(here)
            for t in (Quartz.kCGEventLeftMouseDown, Quartz.kCGEventLeftMouseUp):
                Quartz.CGEventPost(Quartz.kCGHIDEventTap, Quartz.CGEventCreateMouseEvent(None, t, here, Quartz.kCGMouseButtonLeft))
            th.join(6)
            check("classic: user's own click stops acting", out.get("ok") == "0", out.get("text"))

        # Esc Esc -> /app/stop only while busy (the test window is in front, Esc is harmless there)
        def esc():
            for down in (True, False):
                Quartz.CGEventPost(Quartz.kCGHIDEventTap, Quartz.CGEventCreateKeyboardEvent(None, 53, down))

        def stops():
            return [q for q in app.requests() if q["path"] == "/app/stop"]

        bring_front(pid)
        if front_pid() == pid:
            app.send({"type": "state", "active": True, "status": "listening", "you": "", "assistant": "", "seq": 2}); time.sleep(0.4)
            app.cmd({"cmd": "clear"})
            esc(); time.sleep(0.2); esc(); time.sleep(0.8)
            check("Esc Esc while listening: no stop", not stops())
            app.send({"type": "state", "active": True, "status": "thinking", "you": "", "assistant": "", "seq": 3}); time.sleep(0.4)
            esc(); time.sleep(0.2); esc(); time.sleep(0.8)
            check("Esc Esc while thinking: /app/stop", len(stops()) == 1, stops())
            app.cmd({"cmd": "clear"})
            esc(); time.sleep(1.3); esc(); time.sleep(0.8)
            check("Esc … 1.3 s … Esc: no stop", not stops())
            app.send({"type": "state", "active": False, "status": "sleeping", "you": "", "assistant": "", "seq": 4}); time.sleep(0.3)

        # drawing: never on the app's own screenshot; with --share visible to screencapture
        x, y = centre("#next")
        r = app.request({"type": "draw", "w": W, "h": H, "shapes": [
            {"shape": "point", "x": x, "y": y, "label": "Click here"}, {"shape": "circle", "x": x, "y": y, "r": 50},
            {"shape": "arrow", "x": x + 200, "y": y + 150, "x2": x + 20, "y2": y + 20},
            {"shape": "box", "x": x - 60, "y": y - 30, "w": 120, "h": 60}]})
        check("draw", r.get("ok") == "1", r.get("text"))
        time.sleep(1.2)
        r2 = app.request({"type": "screenshot", "max_edge": 1280, "quality": 0.7})
        i2 = json.loads(r2["text"]) if r2.get("ok") == "1" else {}
        if i2.get("path"):
            import shutil
            out_dir = ROOT / "build/previews"
            out_dir.mkdir(parents=True, exist_ok=True)
            shutil.copy(i2["path"], out_dir / "own_screenshot_with_drawing.jpg")
            os.unlink(i2["path"])
        if share:
            subprocess.run(["screencapture", "-x", str(ROOT / "build/previews/drawing.png")])
            if not classic:     # the orange pointer stays ~1.6 s after a click
                x2, y2 = centre("#next")
                act([{"op": "click", "x": x2, "y": y2, "line": "click next"}])
                subprocess.run(["screencapture", "-x", str(ROOT / "build/previews/second_mouse.png")])
        r = app.request({"type": "draw", "w": W, "h": H, "shapes": []})
        check("clear drawings", r.get("ok") == "1", r.get("text"))

        # payment page (served locally under /checkout/): never click or type there
        import http.server
        import socketserver

        class Page(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                raw = PAGE.replace("Hands Test", "Shop").encode()
                self.send_response(200); self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(raw))); self.end_headers(); self.wfile.write(raw)

            def log_message(self, *a):
                pass
        srv = socketserver.TCPServer(("127.0.0.1", 8785), Page)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            page.goto("http://127.0.0.1:8785/checkout/")
            time.sleep(0.8)
            bring_front(pid)
            r = app.request({"type": "screenshot", "max_edge": 1280, "quality": 0.7})
            i3 = json.loads(r["text"]) if r.get("ok") == "1" else {}
            if i3.get("path"):
                os.unlink(i3["path"])
            x, y = centre("#next")
            r = act([{"op": "click", "x": x, "y": y, "line": "click next"}]); time.sleep(0.2)
            check("payment page: click refused", r.get("ok") == "0" and z()["next"] == 0, r.get("text"))
            x, y = centre("#field")
            r = app.request({"type": "type_text", "text": "4111", "enter": False, "click": [x, y, W, H]}); time.sleep(0.2)
            check("payment page: typing refused", r.get("ok") == "0" and page.evaluate("field.value") == "", r.get("text"))
        finally:
            srv.shutdown(); srv.server_close()
        b.close()
finally:
    app.close()
print("\n".join("   " + z for z in app.log if z.startswith("[app] act") or "screenshot" in z or "draw" in z or "type_text" in z or "key route" in z))
sys.exit(summary())
