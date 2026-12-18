"""Time and date without the model: a pure "what time is it" is answered at once (the model has no clock and
needs seconds), and every question to the model gets a short time hint ("how long until 6 pm" still works)."""

import re
from datetime import datetime

from . import config

_DAYS = {"de": ["Montag", "Dienstag", "Mittwoch", "Donnerstag", "Freitag", "Samstag", "Sonntag"],
         "en": ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]}
_MONTHS = {"de": ["Januar", "Februar", "März", "April", "Mai", "Juni", "Juli", "August", "September", "Oktober",
                  "November", "Dezember"],
           "en": ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
                  "November", "December"]}

# Filler words that do not change the question ("hey, tell me, what time is it actually?")
_FILLER = {
    # de
    "hey", "hallo", "ok", "okay", "sag", "sagen", "mal", "mir", "bitte", "eigentlich", "gerade", "jetzt", "denn",
    "kannst", "du", "weißt", "weisst", "noch", "schnell", "kurz", "so", "uns",
    # en
    "hi", "hello", "please", "can", "could", "you", "tell", "me", "now", "right", "currently", "quickly", "do",
    "know", "actually", "again", "just", "us",
}

_TIME = {
    # de
    "wie spät ist es", "wie spät es ist", "wie spät", "wie spät haben wir", "wie spät haben wirs",
    "wie viel uhr ist es", "wieviel uhr ist es", "wie viel uhr es ist", "wieviel uhr es ist", "wie viel uhr",
    "wieviel uhr", "wie viel uhr haben wir", "wieviel uhr haben wir", "uhrzeit", "die uhrzeit",
    "was ist die uhrzeit", "welche uhrzeit ist es", "welche uhrzeit haben wir", "was für eine uhrzeit haben wir",
    "was haben wir für eine uhrzeit",
    # en
    "what time is it", "what's the time", "whats the time", "what is the time", "the time", "time",
    "what time it is", "what's the time now", "current time", "the current time", "what time",
}
_DATE = {
    # de
    "welcher tag ist heute", "welcher tag ist", "welchen tag haben wir", "welchen tag haben wir heute",
    "was ist heute für ein tag", "was für ein tag ist heute", "was ist heute", "welcher wochentag ist heute",
    "welchen wochentag haben wir", "welchen wochentag haben wir heute", "was für ein wochentag ist heute",
    "was ist heute für ein wochentag", "welches datum ist heute", "welches datum haben wir",
    "welches datum haben wir heute", "welches datum", "was ist das datum", "was ist heute für ein datum",
    "das datum", "datum", "das heutige datum", "der wievielte ist heute", "den wievielten haben wir",
    "den wievielten haben wir heute",
    # en
    "what day is it", "what day is it today", "what day is today", "which day is it", "which day is today",
    "what's the date", "whats the date", "what is the date", "what's the date today", "what is the date today",
    "what's today's date", "whats todays date", "what is today's date", "today's date", "todays date", "date",
    "the date", "what date is it", "what date is it today", "what date is today", "what's today",
    "what is today",
}


def _core(text):
    """lower case, without punctuation, filler words and the assistant's name."""
    t = (text or "").lower().replace("’", "'")
    words = re.sub(r"[^\w' äöüß]+", " ", t).split()
    name = config.APP_NAME.lower()
    return " ".join(w for w in words if w not in _FILLER and w != name)


def _lang(lang):
    return "de" if (lang or config.LANG_SHORT).startswith("de") else "en"


def _clock(now, lang):
    if _lang(lang) == "de":
        return f"Es ist {now.hour} Uhr." if now.minute == 0 else f"Es ist {now.hour} Uhr {now.minute}."
    full = config.LANG if lang is None else lang
    if full in ("en-US", "en") or full.endswith("-US"):
        h = now.hour % 12 or 12
        suffix = "AM" if now.hour < 12 else "PM"
        return f"It's {h} {suffix}." if now.minute == 0 else f"It's {h}:{now.minute:02d} {suffix}."
    return f"It's {now.hour:02d}:{now.minute:02d}."


def _day(now, lang):
    lg = _lang(lang)
    day, month = _DAYS[lg][now.weekday()], _MONTHS[lg][now.month - 1]
    if lg == "de":
        return f"Heute ist {day}, der {now.day}. {month}."
    full = config.LANG if lang is None else lang
    if full in ("en-US", "en") or full.endswith("-US"):
        return f"Today is {day}, {month} {now.day}."
    return f"Today is {day}, {now.day} {month}."


def answer(text, now=None, lang=None):
    """Spoken answer to a PURE time/date question, else None (then the model answers)."""
    now = now or datetime.now()
    core = _core(text)
    if core in _TIME:
        return _clock(now, lang)
    if core in _DATE:
        return _day(now, lang)
    return None


def hint(now=None):
    """Time hint appended to every question to the model."""
    now = now or datetime.now()
    return (f"[System: It is {_DAYS['en'][now.weekday()]}, {now:%Y-%m-%d}, {now:%H:%M} local time on the user's "
            "Mac. Mention it only if it matters for the question.]")
