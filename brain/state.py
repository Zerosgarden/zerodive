"""The one shared state: awake or asleep, what the assistant is doing, the caption texts and the short history
for the hub. Observers (the app link) are told about every change at once."""

import collections
import re
import threading
import time

from . import config

SLEEPING = "sleeping"
LISTENING = "listening"
THINKING = "thinking"
WORKING = "working"      # operating the screen
SPEAKING = "speaking"

_active = threading.Event()
_lock = threading.Lock()
_status = SLEEPING
_display = {"you": "", "assistant": "", "seq": 0}
_history = collections.deque(maxlen=40)
_history_nr = 0
_observers = []


def observe(fn):
    """fn(snapshot) is called after every change (from the changing thread; must not block)."""
    _observers.append(fn)


def snapshot():
    with _lock:
        return {"active": _active.is_set(), "status": _status, **_display}


def _notify():
    if not _observers:
        return
    s = snapshot()
    for fn in list(_observers):
        try:
            fn(s)
        except Exception:
            pass


def is_active():
    return _active.is_set()


def set_active(on):
    if on:
        _active.set()
        set_status(LISTENING)
    else:
        _active.clear()
        set_status(SLEEPING)
    _notify()
    return _active.is_set()


def wait_active(seconds):
    return _active.wait(seconds)


def set_status(s):
    global _status
    with _lock:
        old = _status
        _status = s
    if old != s:
        _notify()


def get_status():
    with _lock:
        return _status


def set_text(you=None, assistant=None):
    """New caption. "" clears a line, None leaves it as it is."""
    with _lock:
        if you is not None:
            _display["you"] = you[:200]
        if assistant is not None:
            _display["assistant"] = assistant[:4000]
        _display["seq"] += 1
    _notify()


def get_display():
    with _lock:
        return dict(_display)


def history_add(who, text):
    """who: "user" | "assistant"."""
    global _history_nr
    text = (text or "").strip()
    if not text:
        return
    with _lock:
        _history_nr += 1
        _history.append({"nr": _history_nr, "who": who, "text": text[:1200], "t": time.time()})


def get_history(count=20):
    with _lock:
        return list(_history)[-count:]


def _address_pattern():
    name = re.escape(config.APP_NAME.lower())
    return re.compile(rf"^\s*(?:(?:hey|hi|hallo|hello|ok|okay|yo|na|und|also|ja|äh|ähm|so)[\s,]+)?{name}\b"
                      r"[\s,.!?:;\-–—]*", re.IGNORECASE)


def strip_address(text):
    """Remove an address only at the very start ("<Name>, …", "Hey <Name>, …"). The name in the middle of a
    sentence stays ("Write: this is <Name>. Hello …"). The name alone stays unchanged."""
    if not text:
        return text
    m = _address_pattern().match(text)
    if not m:
        return text
    rest = text[m.end():].strip()
    return rest or text
