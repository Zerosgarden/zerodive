"""Spoken/UI strings in the user's language (German and English built in, English is the fallback).
Claude itself always answers in the user's language; this table only covers what the brain says without Claude."""

from . import config

STRINGS = {
    "typed_ok": {"de": "Steht drin.", "en": "Done, it's in."},
    "submitted": {"de": "Abgeschickt.", "en": "Sent."},
    "deleted": {"de": "Gelöscht.", "en": "Deleted."},
    "undone": {"de": "Rückgängig gemacht.", "en": "Undone."},
    "done": {"de": "Erledigt.", "en": "Done."},
    "okay": {"de": "Okay.", "en": "Okay."},
    "stopped": {"de": "Gestoppt.", "en": "Stopped."},
    "bye": {"de": "Bis später.", "en": "See you later."},
    "problem": {"de": "Es gab ein Problem: {error}", "en": "Something went wrong: {error}"},
    "no_model": {"de": "Ich erreiche gerade kein KI-Modell. Ist ein API-Schlüssel eingetragen?",
                 "en": "I can't reach the AI model right now. Is an API key set up?"},
    "hands_off": {"de": "Die Hände sind ausgeschaltet – ich sehe und bediene den Bildschirm gerade nicht.",
                  "en": "Hands are switched off, so I can't see or control the screen right now."},
    "app_missing": {"de": "Die Mac-App antwortet gerade nicht.", "en": "The Mac app is not responding right now."},
    "no_screenshot": {"de": "Ich habe noch kein Bildschirmfoto – erst ansehen, dann mit x und y.",
                      "en": "I don't have a screenshot yet – take one first, then use x and y."},
    "blocked_site": {"de": "Diese Seite ist in den Einstellungen gesperrt.",
                     "en": "That site is blocked in the settings."},
    "submit_needs_consent": {"de": "Abschicken nur, wenn du es ausdrücklich sagst.",
                             "en": "I only send things when you explicitly say so."},
    "mailto_refused": {"de": "Mail-Links mit vorausgefülltem Text oder mehreren Empfängern öffne ich nicht.",
                       "en": "I don't open mail links with prefilled text or several recipients."},
    "internal_refused": {"de": "Lokale oder interne Adressen öffne ich nicht.",
                         "en": "I don't open local or internal addresses."},
    "payment_refused": {"de": "Bezahl- und Kassenseiten öffne ich nicht.",
                        "en": "I don't open payment or checkout pages."},
    "work_cancelled": {"de": "Abgebrochen – der Rest wurde nicht ausgeführt.",
                       "en": "Cancelled – the rest was not done."},
    # quick open
    "is_open": {"de": "{name} ist offen.", "en": "{name} is open."},
    "are_open": {"de": "{name} sind offen.", "en": "{name} are open."},
    "open_failed": {"de": "{name} ließ sich nicht öffnen.", "en": "I couldn't open {name}."},
    # instant commands (shown as caption, not spoken)
    "scrolled_down": {"de": "Runter gescrollt.", "en": "Scrolled down."},
    "scrolled_up": {"de": "Hoch gescrollt.", "en": "Scrolled up."},
    "bit_down": {"de": "Ein Stück runter.", "en": "A bit down."},
    "bit_up": {"de": "Ein Stück hoch.", "en": "A bit up."},
    "again": {"de": "Nochmal.", "en": "Again."},
    "bit_more": {"de": "Ein bisschen mehr.", "en": "A bit more."},
    "next_tab": {"de": "Nächster Tab.", "en": "Next tab."},
    "prev_tab": {"de": "Vorheriger Tab.", "en": "Previous tab."},
    "new_tab": {"de": "Neuer Tab.", "en": "New tab."},
    "close_tab": {"de": "Tab geschlossen.", "en": "Tab closed."},
    "reloaded": {"de": "Neu geladen.", "en": "Reloaded."},
    "back": {"de": "Zurück.", "en": "Back."},
    "forward": {"de": "Vorwärts.", "en": "Forward."},
    "zoom_in": {"de": "Größer.", "en": "Zoomed in."},
    "zoom_out": {"de": "Kleiner.", "en": "Zoomed out."},
    "louder": {"de": "Lauter.", "en": "Louder."},
    "quieter": {"de": "Leiser.", "en": "Quieter."},
    "muted": {"de": "Ton aus.", "en": "Muted."},
    "unmuted": {"de": "Ton an.", "en": "Sound on."},
}


def t(key, lang=None, **values):
    entry = STRINGS.get(key, {})
    lang = (lang or config.LANG_SHORT)
    text = entry.get(lang) or entry.get("en") or key
    return text.format(**values) if values else text


def all_languages(key):
    """Every translation of a key (to recognise our own confirmations, whatever the language)."""
    return set(STRINGS.get(key, {}).values())
