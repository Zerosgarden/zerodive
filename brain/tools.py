"""The Mac tools for Claude (in-process MCP server "mac"): screenshot, act, draw, stop, type_text, press_keys.

Safety is enforced in screen.py and again in the app (never buy/pay; send/delete/sign in/quit only with the
user's own consent; blocked sites). screen.SENTENCE holds what the user just said – the consent rules read it, and
a consent that was used once (Return to send, a "Delete" button …) is used up for the rest of that sentence."""

import asyncio
import time

from claude_agent_sdk import create_sdk_mcp_server, tool

from . import i18n, screen, state

LINK = None                                  # app_link.AppLink
LAST_TYPED = {"t": 0.0, "text": ""}          # what type_text last put into a field ("delete that again")
TOOL_RUNS = {"n": 0}

# Instant confirmation: when the app reports "it's in the field", the conversation speaks right away instead of
# waiting for the model's last round (~1.5–2 s). The hands set CONFIRMER["fn"].
CONFIRMER = {"fn": None}


def connect(link):
    global LINK
    LINK = link


def _started():
    TOOL_RUNS["n"] += 1


def set_sentence(text):
    """A new user sentence: fresh consents (nothing carries over), running work of the old one stops."""
    screen.SENTENCE.set(text)


def _granted():
    said, consumed, gen = screen.SENTENCE.snapshot()
    return screen.granted(said, consumed), gen


def _spend(info, groups, gen):
    """Record consents the app reports as used ("[consent:x]") plus `groups`; return the text without markers."""
    marked, text = screen.used_consents(info)
    screen.SENTENCE.consume(marked | set(groups), gen)
    return text


def _confirm(sentence):
    fn = CONFIRMER["fn"]
    if fn is not None and sentence:
        fn(sentence)


def keys_sentence(sequence):
    """Short confirmation for a key sequence – only for unambiguous ones, else None (the model speaks)."""
    parts = [p.split("*")[0] for p in sequence.lower().split()]
    if any(p in ("return", "enter") for p in parts):
        return i18n.t("submitted")
    if parts == ["cmd+z"]:
        return i18n.t("undone")
    deleting = ("delete", "backspace", "forwarddelete", "alt+delete", "cmd+delete", "cmd+a")
    if parts and all(p in deleting for p in parts) and any(p != "cmd+a" for p in parts):
        return i18n.t("deleted")
    return None


def _text(t, error=False):
    answer = {"content": [{"type": "text", "text": t}]}
    if error:
        answer["is_error"] = True
    return answer


def _working():
    state.set_status(state.WORKING)


def _work_done():
    """Back to "thinking" – but only while "working" is still shown (a late tool must not overwrite "sleeping")."""
    if state.get_status() == state.WORKING:
        state.set_status(state.THINKING)


def _hands_off():
    if screen.hands_allowed():
        return None
    return _text(i18n.t("hands_off"), error=True)


def _image(jpeg, info, before=""):
    return [{"type": "text", "text": (before + " " if before else "") + screen.info_text(info)},
            {"type": "image", "data": jpeg, "mimeType": "image/jpeg"}]


def _click(args):
    """x/y in the last screenshot -> (x, y, w, h) for the app, or an error answer."""
    if args.get("x") is None or args.get("y") is None:
        return None, None
    w, h = screen.LAST_SHOT["w"], screen.LAST_SHOT["h"]
    if not (w and h):
        return None, _text(i18n.t("no_screenshot"), error=True)
    return (float(args["x"]), float(args["y"]), float(w), float(h)), None


@tool("screenshot",
      "Takes a fresh screenshot of the Mac (~0.2 s) and tells you which app is in front and where the mouse is. "
      "Coordinates for act, type_text, press_keys and draw are pixels in THIS image.",
      {})
async def t_screenshot(args):
    _started()
    off = _hands_off()
    if off:
        return off
    try:
        jpeg, info = await asyncio.to_thread(screen.look)
    except screen.ScreenError as e:
        return _text(str(e), error=True)
    return {"content": _image(jpeg, info)}


@tool("act",
      "Operates the Mac with the real mouse and keyboard – one line per step, few lines per call. Grammar: "
      "click X Y | double X Y | rightclick X Y | move X Y | drag X1 Y1 X2 Y2 | scroll X Y DX DY (DY > 0 = down, in "
      "image pixels; 400 = a good chunk) | scroll down | scroll up | type \"text\" (only into an active text field) | "
      "press cmd+t | press return | wait 500 | open \"Safari\" | open \"https://example.com\". X/Y = pixels in the "
      "last screenshot. The answer says per line what was hit (e.g. button “Next”), then a new screenshot follows "
      "automatically. Hard rules in the app: buy/pay buttons never; send, delete, sign in, quit only if the user "
      "said so in their own sentence; blocked sites never. If something is refused, do not try another way – tell "
      "the user.",
      {"lines": str})
async def t_act(args):
    _started()
    off = _hands_off()
    if off:
        return off
    _working()
    try:
        ok, results = await asyncio.to_thread(screen.run_lines, args.get("lines", ""))
    except screen.ScreenError as e:
        _work_done()
        return _text(str(e), error=True)
    content = [{"type": "text", "text": "\n".join(map(str, results or [])) or "done"}]
    await asyncio.sleep(0.3)        # let the screen react
    try:
        jpeg, info = await asyncio.to_thread(screen.look)
        content += _image(jpeg, info, "New screenshot after the commands:")
    except screen.ScreenError:
        pass
    _work_done()
    answer = {"content": content}
    if not ok:
        answer["is_error"] = True
    return answer


@tool("draw",
      "Guide mode: marks something on the screen WITHOUT clicking (for “show me where/how …”). One line per "
      "drawing: point X Y \"short label\" | circle X Y R | arrow X1 Y1 X2 Y2 | box X Y W H. Coordinates = pixels in "
      "the last screenshot. Old drawings disappear; new ones after 15 s or when the user clicks.",
      {"lines": str})
async def t_draw(args):
    _started()
    off = _hands_off()
    if off:
        return off
    try:
        return _text(await asyncio.to_thread(screen.draw, args.get("lines", "")))
    except screen.ScreenError as e:
        return _text(str(e), error=True)


@tool("stop", "Stops at once everything the hands are doing on the screen (clicking, typing, drawing).", {})
async def t_stop(args):
    _started()
    return _text(await asyncio.to_thread(screen.stop))


@tool("type_text",
      "Types text into a text field – fast, also in VS Code, Chrome and Electron apps. With x/y (pixels in the last "
      "screenshot, centre of the text field) the helper first really clicks into that field (only if there is a "
      "text field there), then types. Without x/y: into the field that has the cursor. The answer says where the "
      "text landed: “is now in the field” = surely in; “no text field active” / “nothing arrived” = nothing was "
      "typed or nothing arrived. Line breaks are typed as Shift+Return. enter=true presses Return afterwards "
      "(send) – only if the user says send/submit/enter; if the text did not arrive, nothing is sent. Never types "
      "into password fields.",
      {"type": "object", "properties": {
          "text": {"type": "string"},
          "enter": {"type": "boolean", "description": "press Return afterwards (send) – only if the user says so"},
          "x": {"type": "integer", "description": "optional: pixel in the last screenshot, centre of the text field"},
          "y": {"type": "integer", "description": "optional: pixel in the last screenshot, centre of the text field"}},
       "required": ["text"]})
async def t_type_text(args):
    _started()
    off = _hands_off()
    if off:
        return off
    text = screen.clean_text(str(args.get("text") or ""))
    enter = bool(args.get("enter"))
    given, gen = _granted()
    work = screen.work_generation()
    if enter and "submit" not in given:
        return _text("Sending (enter=true) only if the user says send/submit/enter in this sentence (and only once) – "
                     "type without enter.", error=True)
    click, error = _click(args)
    if error:
        return error
    reason = screen.blocked(text)
    if reason:
        return _text(reason, error=True)
    if LINK is None:
        return _text(i18n.t("app_missing"), error=True)
    if screen.cancelled(work):
        return _text(i18n.t("work_cancelled"), error=True)
    _working()
    try:
        ok, info = await asyncio.to_thread(LINK.type_text, text, enter, 8.0, click, "submit" in given)
    finally:
        _work_done()
    info = _spend(info, {"submit"} if ok and enter else set(), gen)
    if ok:
        LAST_TYPED.update(t=time.monotonic(), text=text)
        if info.startswith("in_field") or "now in the field" in info or "steht jetzt im Feld" in info:
            _confirm(i18n.t("submitted") if enter else i18n.t("typed_ok"))
    return _text(info, error=not ok)


@tool("press_keys",
      "Presses keys inside the text field that has the cursor (also VS Code/Chrome): to delete, select, undo. Space "
      "separates steps, *N repeats. Examples: \"delete*10\" = delete 10 characters backwards · \"cmd+a delete\" = "
      "delete everything in the field · \"alt+delete\" = delete the last word · \"cmd+z\" = undo · \"return\" = send "
      "(only if the user says so). Allowed: delete, forwarddelete, return, tab, escape, arrows, home/end, space, "
      "shift/alt/cmd with arrows, alt+delete, cmd+a/z/c/x/v/delete, cmd+shift+z. With x/y (pixels in the last "
      "screenshot, centre of the field) the helper first really clicks into that field (cursor at the end). The "
      "answer says what is in the field afterwards. App shortcuts (cmd+t …) go through act with press.",
      {"type": "object", "properties": {
          "keys": {"type": "string"},
          "x": {"type": "integer", "description": "optional: pixel in the last screenshot, centre of the text field"},
          "y": {"type": "integer", "description": "optional: pixel in the last screenshot, centre of the text field"}},
       "required": ["keys"]})
async def t_press_keys(args):
    _started()
    off = _hands_off()
    if off:
        return off
    sequence = str(args.get("keys") or "").strip()
    given, gen = _granted()
    work = screen.work_generation()
    returns = any(p.split("*")[0].split("+")[-1] in ("return", "enter") for p in sequence.lower().split())
    if returns and "submit" not in given:
        return _text("Return (send) only if the user says send/submit/enter in this sentence (and only once).",
                     error=True)
    click, error = _click(args)
    if error:
        return error
    if LINK is None:
        return _text(i18n.t("app_missing"), error=True)
    if screen.cancelled(work):
        return _text(i18n.t("work_cancelled"), error=True)
    _working()
    try:
        ok, info = await asyncio.to_thread(LINK.keys, sequence, 8.0, click, "submit" in given)
    finally:
        _work_done()
    info = _spend(info, {"submit"} if ok and returns else set(), gen)
    if ok:
        _confirm(keys_sentence(sequence))
    return _text(info, error=not ok)


ALL_TOOLS = [t_screenshot, t_act, t_draw, t_stop, t_type_text, t_press_keys]
TOOL_NAMES = [f"mcp__mac__{name}" for name in ("screenshot", "act", "draw", "stop", "type_text", "press_keys")]


def server():
    return create_sdk_mcp_server(name="mac", version="1.0.0", tools=ALL_TOOLS)
