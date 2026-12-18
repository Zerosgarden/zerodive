"""The hands: everything the assistant does on the Mac screen, through the native app (docs/ARCHITECTURE.md).

  look()                 -> screenshot (JPEG base64) + info (front app, window, mouse)
  run_lines(lines, said) -> click X Y | double X Y | rightclick X Y | move X Y | drag X1 Y1 X2 Y2 |
                            scroll X Y DX DY | scroll down|up [N] | type "text" | press cmd+t | wait 500 | open "Safari"
  draw(lines)            -> point X Y "label" | circle X Y R | arrow X1 Y1 X2 Y2 | box X Y W H | clear
  stop()                 -> cancel everything now, remove drawings
  instant_command(said)  -> "scroll down", "next tab", "louder" … without the model (German + English)
  quick_open(said)       -> "open Safari" / "öffne YouTube" without the model

Coordinates are pixels in the last screenshot. Safety is deterministic and decided BEFORE the app acts:
  * Buy/pay buttons are never pressed (NEVER_WORDS) – the app reads the element under the click via
    Accessibility and refuses.
  * Send / delete / sign in / quit only when the USER's own sentence asked for it (consents(said)) – never because
    a web page or the model says so. This protects against instructions hidden in web pages.
  * Consent is strict: explicit verbs only, any negation ("don't", "nicht" …) cancels all consent, it never
    carries over to the next sentence, and it is used up: once an action needed it (the app marks such results
    with "[consent:<group>]"), the same sentence cannot use that consent again.
  * Key combos that lock, log out, force quit or open Spotlight/the app switcher are refused; cmd+q/w/delete and
    modified Return need the user's consent.
  * Sites from the settings (APP_BLOCKED) are refused here and again in the app; `open` refuses internal
    addresses, payment pages and mailto links with prefilled content.
  * Typed text loses control characters (a lone carriage return would otherwise act as Return).
  * A shared cancel generation stops multi-part work between parts (stop, Esc, hotkey, new sentence)."""

import base64
import json
import os
import re
import subprocess
import threading
import time
from pathlib import Path

from . import config, i18n, urlguard

LINK = None              # app_link.AppLink, set by connect()
SHOT_MAX_EDGE = 1280     # longest edge of a screenshot (never upscaled)
SHOT_QUALITY = 0.7


class ScreenError(Exception):
    """Readable message for the model / the user."""


def connect(link):
    global LINK
    LINK = link
    try:
        link.blocklist(config.BLOCKED)
    except Exception:
        pass


def hands_allowed():
    return config.setting("hands")


def _link():
    if LINK is None:
        raise ScreenError(i18n.t("app_missing"))
    return LINK


# ---------------------------------------------------------------------------
# Blocked sites (text check; the app checks window titles / page addresses again)
# ---------------------------------------------------------------------------
def _flat(text):
    """lower case, without spaces/dots/dashes: "Example Shop.com" -> "exampleshopcom"."""
    return re.sub(r"[\s.\-_/:]+", "", (text or "").lower())


def site_entries(sites):
    """Blocked-site entries -> [("domain", "bank.example") | ("word", "bank")]. Entries with a dot are domains
    (matched as whole host names, subdomains included); others are words (at least 3 letters/digits)."""
    out = []
    for site in sites or []:
        e = re.sub(r"^[a-z][a-z0-9+.\-]*://", "", (site or "").strip().lower()).split("/")[0].strip(".")
        if "." in e and re.fullmatch(r"[a-z0-9.\-]+", e):
            out.append(("domain", e))
        elif "." not in e and len(_flat(e)) >= 3:
            out.append(("word", _flat(e)))
    return out


def blocked(text, sites=None):
    """Reason (str) if the text mentions a blocked site, else None."""
    sites = config.BLOCKED if sites is None else sites
    raw, flat = (text or "").lower(), _flat(text)
    for kind, entry in site_entries(sites):
        if kind == "domain":
            if re.search(rf"(?<![a-z0-9\-]){re.escape(entry)}(?![a-z0-9\-])", raw):
                return i18n.t("blocked_site")
        elif entry in flat:
            return i18n.t("blocked_site")
    return None


# ---------------------------------------------------------------------------
# What the user said themselves (deterministic, from THEIR sentence, never from the screen)
# ---------------------------------------------------------------------------
NEVER_WORDS = [
    # en
    "buy", "buy now", "pay", "pay now", "checkout", "check out", "place order", "order now", "purchase",
    "complete purchase", "transfer money", "send money", "donate", "top up", "deposit", "withdraw", "swap",
    "subscribe now", "start subscription", "upgrade now", "add payment method", "1 click", "buy with 1 click",
    # de
    "kaufen", "jetzt kaufen", "kaufe", "bezahlen", "jetzt bezahlen", "jetzt zahlen", "zur kasse", "kasse",
    "bestellen", "jetzt bestellen", "zahlungspflichtig bestellen", "kaufen und bezahlen", "überweisen",
    "überweisung", "geld senden", "spenden", "guthaben aufladen", "einzahlen", "auszahlen", "abo abschließen",
    "jetzt upgraden", "mit 1 click kaufen", "zahlungsmethode hinzufügen",
    # en (more)
    "place your order", "confirm order", "confirm purchase", "complete order", "continue to payment",
    "proceed to checkout", "proceed to payment", "pay with", "subscribe", "send payment", "confirm payment",
    # fr
    "acheter", "acheter maintenant", "payer", "payer maintenant", "commander", "passer la commande",
    "valider la commande", "valider le paiement", "paiement", "s'abonner", "abonner",
    # es
    "comprar", "comprar ahora", "pagar", "pagar ahora", "realizar pedido", "finalizar compra", "tramitar pedido",
    "suscribirse", "suscribirme",
    # it
    "acquista", "acquista ora", "compra", "compra ora", "paga", "paga ora", "ordina", "procedi al pagamento",
    "abbonati", "conferma ordine",
    # pt
    "comprar agora", "finalizar pedido", "fazer pedido", "assinar", "confirmar pagamento",
    # nl
    "kopen", "nu kopen", "betalen", "nu betalen", "bestellen", "afrekenen", "abonneren",
    # pl
    "kup", "kup teraz", "zapłać", "zaplac", "zamów", "zamow", "do kasy", "subskrybuj",
    # tr
    "satın al", "satin al", "öde", "ödeme yap", "sipariş ver", "siparis ver", "abone ol",
    # ja / zh (matched as plain substrings by the app – no spaces between words)
    "購入", "今すぐ購入", "支払う", "支払い", "注文する", "注文を確定", "購読",
    "购买", "立即购买", "支付", "付款", "结算", "下单", "提交订单", "订阅",
    # ru
    "купить", "оплатить", "оформить заказ", "заказать", "подписаться",
]
CONSENT_WORDS = {
    "submit": ["send", "send now", "submit", "post", "publish", "tweet", "comment", "reply",
               "senden", "absenden", "abschicken", "posten", "veröffentlichen", "einreichen", "jetzt senden",
               "kommentieren", "antworten",
               "envoyer", "publier", "enviar", "publicar", "invia", "pubblica", "verzenden", "versturen",
               "wyślij", "wyslij", "gönder", "gonder", "送信", "发送", "发布", "отправить", "опубликовать"],
    "delete": ["delete", "remove", "trash", "move to trash", "empty trash", "uninstall", "delete account",
               "cancel subscription", "discard", "erase", "clear all",
               "löschen", "entfernen", "papierkorb", "in den papierkorb legen", "papierkorb leeren",
               "deinstallieren", "konto löschen", "kündigen", "leeren", "verwerfen",
               "supprimer", "effacer", "eliminar", "borrar", "elimina", "cancella", "verwijderen", "usuń", "usun",
               "sil", "削除", "删除", "удалить"],
    "sign_in": ["log in", "login", "sign in", "sign up", "register", "create account", "continue with google",
                "continue with apple", "authorize", "allow access", "grant access",
                "anmelden", "einloggen", "registrieren", "konto erstellen", "mit google anmelden",
                "mit apple anmelden", "autorisieren", "zulassen"],
    "quit": ["quit", "force quit", "restart", "shut down", "log out", "sign out",
             "beenden", "sofort beenden", "neustart", "ausschalten", "abmelden"],
}
_CONSENT_SAID = {
    "submit": re.compile(
        r"\b(send\w*|sende|senden|schick\w*|verschick\w*|abschick\w*|absend\w*|post (it|this|that|the)\b|"
        r"posten|poste (es|das|ihn|sie)|publish\w*|veröffentlich\w*|veroeffentlich\w*|submit\w*|tweet\w*|"
        r"(press|hit|drück\w*|drueck\w*|tipp\w*) (auf )?(enter|return|eingabe\w*)|eingabetaste|"
        r"confirm\w*|bestätig\w*|bestaetig\w*|kommentier\w*|post a comment|reply (to|with)\b|antworte\w* (ihm|ihr|darauf|mit)|"
        r"teil\w* (es|das|ihn|sie)|share (it|this|that))\b", re.IGNORECASE),
    "delete": re.compile(
        r"\b(lösch\w*|loesch\w*|entfern\w*|delete\w*|remove\w*|erase\w*|trash\w*|papierkorb|uninstall\w*|"
        r"deinstallier\w*|kündig\w*|kuendig\w*|unsubscribe\w*|discard\w*|verwirf|verwerf\w*|weg damit|wegmach\w*|"
        r"get rid of|clear (it|this|that|all|everything))\b", re.IGNORECASE),
    "sign_in": re.compile(
        r"\b(anmeld\w*|melde? (dich|mich) an|einlogg\w*|logg? (dich|mich) ein|log ?in|login|sign ?in|sign ?up|"
        r"registrier\w*|register|autorisier\w*|authori[sz]e\w*|grant access)\b", re.IGNORECASE),
    "quit": re.compile(
        r"\b(beend\w*|quit\w*|schließ\w*|schliess\w*|close(?! to\b)\w*|zumach\w*|mach\w* (\w+ ){1,3}zu|"
        r"neustart\w*|neu starten|restart\w*|ausschalt\w*|shut ?down|abmeld\w*|melde? (dich|mich) ab|"
        r"ausloggen|log ?out|sign ?out|exit)\b", re.IGNORECASE),
}
# Any of these anywhere in the sentence cancels ALL consent ("don't send it", "schick es nicht ab").
_NEGATION = re.compile(r"(\b(nicht|nichts|kein|keine|keinen|keinem|keiner|nie|niemals|ohne|don['’]?t|do not|doesn['’]?t|"
                       r"never|not|no|nope|dont)\b)", re.IGNORECASE)


def consents(said):
    """Which sensitive things did the user explicitly ask for in their sentence? Subset of CONSENT_WORDS.
    Explicit verbs only; a negation anywhere in the sentence means no consent at all."""
    t = said or ""
    if _NEGATION.search(t):
        return set()
    return {group for group, pattern in _CONSENT_SAID.items() if pattern.search(t)}


def granted(said, consumed=()):
    """Consents of this sentence that are not used up yet."""
    return consents(said) - set(consumed or ())


def rules(said, consumed=()):
    """Word lists for the app (it checks the element under every click BEFORE clicking). `consented` lists the
    words of the groups the user allowed – the app marks an action that needed them with "[consent:<group>]"."""
    given = granted(said, consumed)
    needs = [w for group, words in CONSENT_WORDS.items() if group not in given for w in words]
    return {"never": NEVER_WORDS, "needs_consent": needs, "allow_submit": "submit" in given,
            "consented": {group: CONSENT_WORDS[group] for group in sorted(given)},
            "blocked": list(config.BLOCKED)}


# --- the user's current sentence: consent is per sentence and used up once spent ---
class Sentence:
    def __init__(self):
        self.lock = threading.Lock()
        self.text = ""
        self.consumed = set()
        self.gen = 0

    def set(self, text):
        with self.lock:
            self.text = text or ""
            self.consumed = set()
            self.gen += 1
        cancel_work()            # work that still runs for the previous sentence stops at its next step

    def snapshot(self):
        with self.lock:
            return self.text, frozenset(self.consumed), self.gen

    def consume(self, groups, gen):
        with self.lock:
            if gen == self.gen:
                self.consumed |= set(groups)


SENTENCE = Sentence()
_CONSENT_MARK = re.compile(r"\s*\[consent:([a-z_]+)\]")


def used_consents(text):
    """Groups the app marked as used in a result text, and the text without the markers."""
    groups = set(_CONSENT_MARK.findall(text or ""))
    return groups, _CONSENT_MARK.sub("", text or "")


# --- shared cancel generation (stop / Esc / hotkey / new sentence) ---
_CANCEL = {"gen": 0}
_cancel_lock = threading.Lock()


def cancel_work():
    with _cancel_lock:
        _CANCEL["gen"] += 1


def work_generation():
    with _cancel_lock:
        return _CANCEL["gen"]


def cancelled(gen):
    return work_generation() != gen


# ---------------------------------------------------------------------------
# Keys
# ---------------------------------------------------------------------------
_MODS = {"command": "cmd", "cmd": "cmd", "meta": "cmd", "super": "cmd", "win": "cmd", "⌘": "cmd",
         "option": "alt", "opt": "alt", "alt": "alt", "⌥": "alt", "control": "ctrl", "ctrl": "ctrl", "ctl": "ctrl",
         "⌃": "ctrl", "shift": "shift", "⇧": "shift"}
_KEYS = {"enter": "return", "return": "return", "esc": "escape", "escape": "escape", "del": "forwarddelete",
         "backspace": "delete", "delete": "delete", "forwarddelete": "forwarddelete", "tab": "tab", "space": "space",
         "leertaste": "space", "left": "left", "right": "right", "up": "up", "down": "down", "home": "home",
         "end": "end", "pageup": "pageup", "pagedown": "pagedown", "page_up": "pageup", "page_down": "pagedown",
         "plus": "plus", "=": "equal", "equal": "equal", "equals": "equal", "minus": "minus", "-": "minus",
         "[": "leftbracket", "]": "rightbracket", ",": "comma", ".": "period", "/": "slash",
         "arrowleft": "left", "arrowright": "right", "arrowup": "up", "arrowdown": "down",
         **{f"f{i}": f"f{i}" for i in range(1, 13)}}
# never: lock screen, log out, force quit, empty trash without asking
COMBO_NEVER = {"cmd+ctrl+q", "cmd+shift+q", "alt+cmd+shift+q", "alt+cmd+escape", "alt+cmd+shift+escape",
               "alt+cmd+shift+delete", "cmd+ctrl+power", "alt+cmd+power", "cmd+ctrl+eject",
               # Spotlight / app switcher: a way around "never open Terminal/Shortcuts" and the per-app checks
               "cmd+space", "alt+cmd+space", "ctrl+space", "cmd+tab", "cmd+shift+tab"}
COMBO_CONSENT = {
    "cmd+q": "quit", "cmd+w": "quit", "alt+cmd+w": "quit", "cmd+shift+w": "quit",
    "cmd+delete": "delete", "cmd+shift+delete": "delete", "alt+cmd+delete": "delete",
    "cmd+return": "submit", "cmd+shift+d": "submit", "cmd+shift+return": "submit",
    "ctrl+return": "submit", "alt+return": "submit", "alt+cmd+return": "submit", "cmd+ctrl+return": "submit",
    "alt+shift+return": "submit", "ctrl+shift+return": "submit",
}
_CONSENT_NAME = {"quit": {"de": "schließen/beenden", "en": "close/quit"},
                 "delete": {"de": "löschen", "en": "delete"},
                 "submit": {"de": "abschicken", "en": "send"}}


def _combo(raw):
    """'Cmd+Shift+T' -> 'cmd+shift+t'; 'cmd++' -> 'cmd+plus'."""
    t = raw.strip().lower()
    times = ""
    m = re.match(r"^(.*?)\*(\d+)$", t)
    if m:
        t, times = m.group(1), "*" + m.group(2)
    if t == "+":
        t = "plus"
    elif t.endswith("++"):
        t = t[:-1] + "plus"
    parts = [p for p in t.split("+") if p]
    if not parts:
        raise ScreenError(f"Empty key: {raw}")
    *mods, key = parts
    norm = set()
    for x in mods:
        if x not in _MODS:
            raise ScreenError(f"Unknown modifier '{x}' in {raw}")
        norm.add(_MODS[x])
    key = _KEYS.get(key, key)
    if len(key) != 1 and key not in _KEYS.values():
        raise ScreenError(f"Unknown key '{key}' in {raw}")
    return "+".join(sorted(norm) + [key]) + times


def keys_and_consents(sequence, said="", consumed=()):
    """Normalise a key sequence for 'press' and apply the rules. Returns (normalised, consent groups it uses)."""
    given = granted(said, consumed)
    out, uses = [], set()
    for part in (sequence or "").split():
        k = _combo(part)
        bare = k.split("*")[0]
        if bare in COMBO_NEVER:
            raise ScreenError(f"The shortcut {part} is never allowed (it locks, logs out, force quits or opens "
                              "Spotlight/the app switcher).")
        group = COMBO_CONSENT.get(bare)
        if group and group not in given:
            what = _CONSENT_NAME[group].get(config.LANG_SHORT, _CONSENT_NAME[group]["en"])
            raise ScreenError(f"{part} would {what} – only when the user explicitly says so.")
        if group:
            uses.add(group)
        out.append(k)
    if not out:
        raise ScreenError("No key given.")
    return " ".join(out), uses


def check_keys(sequence, said="", consumed=()):
    """Normalise a key sequence for 'press' and apply the rules. Returns the normalised sequence."""
    return keys_and_consents(sequence, said, consumed)[0]


# Control characters must never reach the keyboard: a lone \r would act as Return, U+2028/2029/0085 as line breaks.
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f\u0085\u2028\u2029\u200e\u200f\u202a-\u202e\u2066-\u2069]")


def clean_text(text):
    """Keep \n and \t, drop every other control character (incl. \r and Unicode line/paragraph separators)."""
    return _CONTROL.sub("", (text or "").replace("\r\n", "\n"))


# ---------------------------------------------------------------------------
# Screenshot
# ---------------------------------------------------------------------------
LAST_SHOT = {"w": 0, "h": 0, "t": 0.0}   # pixel size of the last screenshot (for coordinates)
_SHOT_NAME = re.compile(r"^screen-\d+\.jpg$")


def shot_path(raw_path):
    """The app's screenshot file – only a file named screen-<digits>.jpg directly inside the app's screenshot cache
    folder is accepted (never read or delete anything else, whatever the reply says)."""
    folder = config.SHOTS.resolve()
    try:
        p = Path(raw_path).resolve(strict=True)
    except (OSError, RuntimeError, TypeError, ValueError):
        return None
    if p.parent != folder or not _SHOT_NAME.match(p.name) or not p.is_file():
        return None
    return p


def _sweep_shots(max_age=30.0):
    """Screenshots nobody picked up (a request timed out) are removed after a while."""
    try:
        now = time.time()
        for f in config.SHOTS.glob("screen-*.jpg"):
            if _SHOT_NAME.match(f.name) and now - f.stat().st_mtime > max_age:
                f.unlink()
    except OSError:
        pass


def look():
    """Fresh screenshot. Returns (jpeg_b64, info) with info = {w, h, app, window, mouse}."""
    ok, text = _link().screenshot(SHOT_MAX_EDGE, SHOT_QUALITY)
    if not ok:
        raise ScreenError(text)
    path = None
    try:
        info = json.loads(text)
        path = shot_path(info.pop("path", ""))
        if path is None:
            raise ValueError("unexpected file")
        raw = path.read_bytes()
    except Exception as e:
        raise ScreenError(f"The screenshot arrived broken ({e}).")
    finally:
        if path is not None:
            try:
                path.unlink()
            except Exception:
                pass
        _sweep_shots()
    LAST_SHOT.update(w=int(info.get("w") or 0), h=int(info.get("h") or 0), t=time.monotonic())
    return base64.b64encode(raw).decode("ascii"), info


def info_text(info):
    parts = [f"image {info.get('w')}×{info.get('h')} px"]
    if info.get("app"):
        parts.append(f"front app: {info['app']}" + (f" – “{info['window'][:80]}”" if info.get("window") else ""))
    if info.get("mouse"):
        parts.append(f"mouse at {info['mouse'][0]},{info['mouse'][1]}")
    return " · ".join(parts)


# ---------------------------------------------------------------------------
# Command lines -> steps for the app
# ---------------------------------------------------------------------------
_NUM = r"(-?\d+(?:\.\d+)?)"
_OPEN_Q = "\"„“«‚'"
_CLOSE_Q = "\"“”»‘'"
_SCROLL_WORD = {"down": 1, "runter": 1, "unten": 1, "up": -1, "hoch": -1, "rauf": -1, "oben": -1}


def _clean_line(z):
    z = (z or "").strip()
    z = re.sub(r"^\s*(?:[-*•]|\d+[.)])\s+", "", z)        # bullets
    z = z.strip("`").strip()
    if not any(c in z for c in _OPEN_Q):                  # click(10, 20) -> click 10 20
        z = re.sub(r"[(),]", " ", z)
    return re.sub(r"[ \t]+", " ", z).strip()


def _quoted(rest):
    """'"Hello „world“"' -> 'Hello „world“' (only the outer pair goes)."""
    t = (rest or "").strip()
    if len(t) >= 2 and t[0] in _OPEN_Q and t[-1] in _CLOSE_Q:
        return t[1:-1]
    return t.strip(_OPEN_Q + _CLOSE_Q)


def parse_line(line, said="", consumed=()):
    """One command line -> step dict for the app, ("open", target) or None (prose/empty)."""
    z = _clean_line(line)
    if not z:
        return None
    m = re.match(r"^(\w+)\b\s*(.*)$", z)
    if not m:
        return None
    verb, rest = m.group(1).lower(), m.group(2).strip()
    nums = [float(x) for x in re.findall(_NUM, rest)] if not any(c in rest for c in _OPEN_Q) else []

    def need(n):
        if len(nums) < n:
            raise ScreenError(f"'{line.strip()}': numbers missing (X Y in pixels of the last screenshot).")

    if verb in ("click", "klick", "klicke", "tap"):
        need(2)
        button = "right" if re.search(r"\b(right|rechts)\b", rest) else \
            "middle" if re.search(r"\b(middle|mitte)\b", rest) else "left"
        count = 2 if re.search(r"\bx2\b|\bdouble\b", rest) else 3 if re.search(r"\bx3\b|\btriple\b", rest) else 1
        return {"op": "click", "x": nums[0], "y": nums[1], "button": button, "count": count, "line": z}
    if verb in ("rightclick", "right_click", "rechtsklick", "contextclick"):
        need(2)
        return {"op": "click", "x": nums[0], "y": nums[1], "button": "right", "count": 1, "line": z}
    if verb in ("double", "doubleclick", "dblclick", "doppelklick", "double_click"):
        need(2)
        return {"op": "click", "x": nums[0], "y": nums[1], "button": "left", "count": 2, "line": z}
    if verb in ("triple", "tripleclick", "triple_click"):
        need(2)
        return {"op": "click", "x": nums[0], "y": nums[1], "button": "left", "count": 3, "line": z}
    if verb in ("move", "hover", "mouse_move"):
        need(2)
        return {"op": "move", "x": nums[0], "y": nums[1], "line": z}
    if verb in ("drag", "ziehe", "ziehen"):
        need(4)
        return {"op": "drag", "x": nums[0], "y": nums[1], "x2": nums[2], "y2": nums[3], "line": z}
    if verb in ("scroll", "scrolle", "scrollen"):
        direction = next((d for w, d in _SCROLL_WORD.items() if re.search(rf"\b{w}\b", rest.lower())), None)
        if direction is not None:          # scroll down [N] (N pixels, else 400) at the mouse / window centre
            amount = nums[-1] if nums else 400
            return {"op": "scroll", "dx": 0, "dy": direction * abs(amount), "line": z}
        need(4)
        return {"op": "scroll", "x": nums[0], "y": nums[1], "dx": nums[2], "dy": nums[3], "line": z}
    if verb in ("type", "write", "tippe", "schreib"):
        text = clean_text(_quoted(rest).replace("\\n", "\n").replace("\\t", "\t"))
        if not text:
            raise ScreenError(f"'{line.strip()}': no text in quotes.")
        if len(text) > 2000:
            raise ScreenError("Text too long (at most 2000 characters).")
        reason = blocked(text)
        if reason:
            raise ScreenError(reason)
        if "\n" in text and "submit" not in granted(said, consumed):
            text = text.replace("\n", " ")   # a line break would mean "send" in chats
        return {"op": "type", "text": text, "line": z}
    if verb in ("press", "key", "keys", "hotkey", "keypress", "drück", "drücke", "druecke"):
        keys, uses = keys_and_consents(rest, said, consumed)
        step = {"op": "key", "keys": keys, "line": z}
        if uses:
            step["uses"] = sorted(uses)          # consent groups this step spends (the app ignores the field)
        return step
    if verb in ("wait", "sleep", "pause", "warte"):
        ms = nums[0] if nums else 500
        return {"op": "wait", "ms": max(0, min(10000, ms)), "line": z}
    if verb in ("open", "öffne", "oeffne", "launch"):
        target = _quoted(rest).strip()
        if not target:
            raise ScreenError(f"'{line.strip()}': what should I open?")
        return ("open", target)
    if verb in ("say", "note", "done", "comment"):
        return None
    raise ScreenError(f"Unknown command '{verb}'. Allowed: click, double, rightclick, move, drag, scroll, type, "
                      "press, wait, open.")


_WEB = re.compile(r"^(https?://|mailto:)", re.IGNORECASE)
_DOMAIN = re.compile(r"^[a-z0-9-]+(\.[a-z0-9-]+)+(/\S*)?$", re.IGNORECASE)
_BROWSERS = {"safari": "Safari", "google chrome": "Google Chrome", "chrome": "Google Chrome", "firefox": "Firefox",
             "arc": "Arc", "brave browser": "Brave Browser", "microsoft edge": "Microsoft Edge"}


def web_refusal(url):
    """Why this web address must not be opened (None = fine): only public http(s) pages and plain mailto
    addresses, never local/private addresses, never payment/checkout pages."""
    if url.lower().startswith("mailto:"):
        return None if urlguard.mailto_ok(url) else i18n.t("mailto_refused")
    if urlguard.is_internal_url(url):
        return i18n.t("internal_refused")
    if urlguard.is_payment_url(url):
        return i18n.t("payment_refused")
    return None


def _open(target, browser):
    """open "Safari" / open "https://…" – on the Mac itself, in front. Returns (result line, browser)."""
    reason = blocked(target)
    if reason:
        raise ScreenError(reason)
    if _WEB.match(target) or _DOMAIN.match(target):
        url = target if _WEB.match(target) else "https://" + target
        reason = web_refusal(url)
        if reason:
            raise ScreenError(reason)
        r = subprocess.run(["open", "-a", browser, url] if browser else ["open", url], capture_output=True, timeout=15,
                           env=config.child_env())
        ok = r.returncode == 0
        return (f'open "{target}" ({"ok" + (", in " + browser if browser else "") if ok else "failed"})'), browser
    found = find_target(target)
    if not found or found[0] != "app":
        raise ScreenError(f"I don't know '{target}' as an app. Only apps from the Applications folders.")
    name = found[1]
    r = subprocess.run(["open", "-a", name], capture_output=True, timeout=15, env=config.child_env())
    if name.lower() in _BROWSERS:
        browser = _BROWSERS[name.lower()]
    return (f'open "{name}" (ok)' if r.returncode == 0 else f'open "{name}" (failed)'), browser


def run_lines(lines, said=None):
    """Run command lines (see module doc). said = the user's sentence (for consents); None = the current
    SENTENCE (its used-up consents count, and what this call uses up is recorded). Returns (ok, result lines)."""
    work = work_generation()
    if said is None:
        said, consumed, sentence_gen = SENTENCE.snapshot()
    else:
        consumed, sentence_gen = frozenset(), None
    if isinstance(lines, str):
        lines = [z for z in lines.splitlines() if z.strip()]
    for z in lines:
        reason = blocked(z)
        if reason:
            raise ScreenError(reason)
    parts = []                      # [("steps", [...]) | ("open", target)]
    for z in lines:
        s = parse_line(z, said, consumed)
        if s is None:
            continue
        if isinstance(s, tuple):
            parts.append(s)
        elif parts and parts[-1][0] == "steps":
            parts[-1][1].append(s)
        else:
            parts.append(("steps", [s]))
    if not parts:
        raise ScreenError("No executable line found.")
    w, h = LAST_SHOT["w"], LAST_SHOT["h"]
    needs_shot = any(k == "steps" and any("x" in s for s in v) for k, v in parts)
    if needs_shot and not (w and h):
        raise ScreenError(i18n.t("no_screenshot"))
    used = set()
    results, browser, ok = [], None, True
    for kind, what in parts:
        if cancelled(work):
            results.append(i18n.t("work_cancelled"))
            ok = False
            break
        if kind == "open":
            line, browser = _open(what, browser)
            results.append(line)
            if line.endswith("(failed)"):
                ok = False
                break
            time.sleep(0.4)
            continue
        r = rules(said, set(consumed) | used)
        good, text = _link().act(what, w, h, r, timeout=20 + sum(s.get("ms", 0) for s in what) / 1000)
        marked, text = used_consents(text)
        used |= marked
        if good:
            for s in what:
                used |= set(s.get("uses", ()))
        results.extend(text.splitlines() or [text])
        if not good:
            ok = False
            break
    if sentence_gen is not None and used:
        SENTENCE.consume(used, sentence_gen)
    return ok, results


# ---------------------------------------------------------------------------
# Guide mode (only draws, never clicks)
# ---------------------------------------------------------------------------
def draw(lines):
    """point X Y "label" | circle X Y R | arrow X1 Y1 X2 Y2 | box X Y W H | clear. Old drawings disappear."""
    if isinstance(lines, str):
        lines = [z for z in lines.splitlines() if z.strip()]
    w, h = LAST_SHOT["w"], LAST_SHOT["h"]
    shapes = []
    for raw in lines:
        z = _clean_line(raw)
        m = re.match(r"^(\w+)\b\s*(.*)$", z)
        if not m:
            continue
        verb, rest = m.group(1).lower(), m.group(2)
        label = ""
        q = next((i for i, c in enumerate(rest) if c in _OPEN_Q), -1)
        if q >= 0:
            label = _quoted(rest[q:])
            rest = rest[:q]
        nums = [float(x) for x in re.findall(_NUM, re.sub(r"[(),]", " ", rest))]
        reason = blocked(label)
        if reason:
            raise ScreenError(reason)
        if verb == "clear":
            continue
        if verb in ("point", "label", "mark") and len(nums) >= 2:
            shapes.append({"shape": "point", "x": nums[0], "y": nums[1], "label": label[:120]})
        elif verb == "circle" and len(nums) >= 2:
            shapes.append({"shape": "circle", "x": nums[0], "y": nums[1], "r": nums[2] if len(nums) > 2 else 40})
        elif verb == "arrow" and len(nums) >= 4:
            shapes.append({"shape": "arrow", "x": nums[0], "y": nums[1], "x2": nums[2], "y2": nums[3]})
        elif verb in ("box", "highlight", "rect") and len(nums) >= 4:
            shapes.append({"shape": "box", "x": nums[0], "y": nums[1], "w": nums[2], "h": nums[3]})
        else:
            raise ScreenError(f"Guide mode only draws (point/circle/arrow/box/clear), not: {raw.strip()}")
    if shapes and not (w and h):
        raise ScreenError(i18n.t("no_screenshot"))
    ok, text = _link().draw(shapes, w, h)
    if not ok:
        raise ScreenError(text)
    return text


def stop():
    """Stop typing/clicking at once, remove drawings."""
    cancel_work()
    if LINK is not None:
        LINK.cancel()
    return i18n.t("stopped")


# ---------------------------------------------------------------------------
# Quick open: "open Safari" / "öffne YouTube" without the model
# ---------------------------------------------------------------------------
_APP_DIRS = ("/Applications", "/System/Applications", "/System/Applications/Utilities",
             str(Path.home() / "Applications"))
# never via quick open / open: passwords, terminals, installers, script tools
_APP_NEVER = {"passwords", "passwörter", "terminal", "migration assistant", "migrationsassistent", "disk utility",
              "festplattendienstprogramm", "script editor", "skripteditor", "automator", "shortcuts", "kurzbefehle",
              "keychain access", "schlüsselbundverwaltung", "iterm", "iterm2", "warp", "ghostty", "kitty", "alacritty",
              "wezterm", "hyper", "tabby", "boot camp assistant", "installer", "claude code url handler"}
_ALIASES = {
    # de
    "notizen": "Notes", "kalender": "Calendar", "rechner": "Calculator", "taschenrechner": "Calculator",
    "nachrichten": "Messages", "fotos": "Photos", "erinnerungen": "Reminders", "karten": "Maps", "musik": "Music",
    "einstellungen": "System Settings", "systemeinstellungen": "System Settings", "wetter": "Weather",
    "uhr": "Clock", "vorschau": "Preview", "kontakte": "Contacts", "bücher": "Books", "kamera": "Photo Booth",
    "sprachmemos": "VoiceMemos", "aktien": "Stocks", "telefon": "Phone", "spiele": "Games", "schach": "Chess",
    # en
    "settings": "System Settings", "system settings": "System Settings", "calculator": "Calculator",
    "notes": "Notes", "calendar": "Calendar", "messages": "Messages", "photos": "Photos", "reminders": "Reminders",
    "maps": "Maps", "music": "Music", "weather": "Weather", "clock": "Clock", "preview": "Preview",
    "contacts": "Contacts", "books": "Books", "camera": "Photo Booth", "voice memos": "VoiceMemos",
    "stocks": "Stocks", "phone": "Phone", "games": "Games", "chess": "Chess", "mail": "Mail",
    # both
    "chrome": "Google Chrome", "vs code": "Visual Studio Code", "vscode": "Visual Studio Code",
    "app store": "App Store",
}
_PLURAL_DE = {"notizen", "nachrichten", "fotos", "erinnerungen", "karten", "einstellungen", "systemeinstellungen",
              "kontakte", "bücher", "sprachmemos", "aktien", "spiele"}


def _sites():
    de = config.LANG_SHORT == "de"
    return {"youtube": "https://www.youtube.com", "google": "https://www.google.com",
            "tiktok": "https://www.tiktok.com", "wikipedia": f"https://{config.LANG_SHORT}.wikipedia.org",
            "twitch": "https://www.twitch.tv", "netflix": "https://www.netflix.com", "github": "https://github.com",
            "instagram": "https://www.instagram.com", "amazon": "https://www.amazon.de" if de else "https://www.amazon.com",
            "reddit": "https://www.reddit.com", "gmail": "https://mail.google.com"}


_OPEN_SENTENCE = re.compile(
    r"^(?:bitte\s+|kannst du\s+|kannst du mir\s+|please\s+|can you\s+|could you\s+)?"
    r"(?:öffne|oeffne|starte|start|mach|mache|öffnen|starten|open|launch|bring up|pull up)\s+(?:mir\s+|me\s+)?"
    r"(?:mal\s+)?(?:bitte\s+)?(?:die app\s+|das programm\s+|die seite\s+|die webseite\s+|the app\s+|the website\s+)?"
    r"(.+?)"
    r"(?:\s+auf|\s+an|\s+up)?(?:\s+bitte|\s+mal|\s+please|\s+for me)?\s*[.!?]?\s*$", re.IGNORECASE)
_MORE_TASK = re.compile(r"\b(und|dann|danach|such|suche|schreib|klick|spiel|geh|and|then|search|type|write|click|"
                        r"play|go)\b", re.IGNORECASE)
_OPEN_PART = re.compile(r"\b(?:öffne|oeffne|starte|mach|open|launch)\s+(?:mir\s+|mal\s+|bitte\s+|die app\s+|the\s+)*"
                        r"([\wäöüß.\-]+(?:\s+[\wäöüß.\-]+)?)", re.IGNORECASE)


def _apps():
    found = {}
    for folder in _APP_DIRS:
        try:
            for name in os.listdir(folder):
                if name.endswith(".app"):
                    found[name[:-4].lower()] = name[:-4]
        except OSError:
            pass
    return found


def find_target(word):
    """'safari' -> ('app', 'Safari'); 'youtube' -> ('web', url); unknown -> None."""
    w = word.strip().strip("\"„“").lower()
    w = re.sub(r"^(die|das|der|den|the|my)\s+", "", w)
    apps = _apps()
    sites = _sites()
    name = _ALIASES.get(w)
    if name and name.lower() in apps:
        w = name.lower()
    if w in apps and w not in _APP_NEVER:
        return ("app", apps[w])
    if w in sites:
        return ("web", sites[w])
    # cut-off words from speech recognition ("safar" -> Safari): unique prefix from 4 letters
    if len(w) >= 4 and " " not in w:
        candidates = {apps[a] for a in apps if a.startswith(w) and a not in _APP_NEVER}
        candidates |= {apps[n.lower()] for d, n in _ALIASES.items() if d.startswith(w) and n.lower() in apps}
        site_hits = {u for k, u in sites.items() if k.startswith(w)}
        if len(candidates) == 1 and not site_hits:
            return ("app", candidates.pop())
        if len(site_hits) == 1 and not candidates:
            return ("web", site_hits.pop())
    if _DOMAIN.match(w) and " " not in w:
        return ("web", "https://" + w)
    return None


def _without_address(said):
    name = re.escape(config.APP_NAME.lower())
    return re.sub(rf"^.*?\b(hey\s+|hi\s+|hallo\s+|ok\s+)?{name}\b[\s,.!?]*", "", (said or "").strip(),
                  count=1, flags=re.IGNORECASE)


def find_open(said):
    """Recognise only: (word, target) for a pure open command, else None."""
    t = _without_address(said)
    m = _OPEN_SENTENCE.match(t)
    if m and not _MORE_TASK.search(m.group(1)):
        target = find_target(m.group(1))
        if target:
            return (m.group(1), target)
    for m in _OPEN_PART.finditer(t):
        rest = t[m.end():]
        if _MORE_TASK.search(rest):
            return None
        for word in (m.group(1), m.group(1).split()[0]):
            target = find_target(word)
            if target:
                return (word, target)
    return None


def quick_open(said):
    """Pure open commands without the model. Returns the spoken answer or None (not mine -> the model)."""
    reason = blocked(said)
    if reason and _OPEN_SENTENCE.match(_without_address(said)):
        return reason
    found = find_open(said)
    if not found:
        return None
    word, (kind, what) = found
    reason = blocked(what) or blocked(word)
    if reason:
        return reason
    if kind == "web":
        reason = web_refusal(what)
        if reason:
            return reason
    try:
        if kind == "web":
            subprocess.run(["open", what], capture_output=True, timeout=10, env=config.child_env())
            name = {"youtube": "YouTube", "tiktok": "TikTok", "github": "GitHub"}.get(
                word.strip().lower(), word.strip().capitalize())
            return i18n.t("is_open", name=name)
        r = subprocess.run(["open", "-a", what], capture_output=True, timeout=15, env=config.child_env())
        if r.returncode != 0:
            return i18n.t("open_failed", name=what)
        spoken = re.sub(r"^(die|das|der|den|the|my)\s+", "", word.strip().strip("\"„“").lower())
        if _ALIASES.get(spoken) == what and spoken not in ("chrome", "vscode", "vs code", "app store"):
            name = spoken.title()
            if spoken in _PLURAL_DE and config.LANG_SHORT == "de":
                return i18n.t("are_open", name=name)
            return i18n.t("is_open", name=name)
        return i18n.t("is_open", name=what)
    except subprocess.TimeoutExpired:
        return i18n.t("open_failed", name=what)


def is_complete_command(said):
    """For the listener: is the text already a complete instant/open command (send at once)?"""
    t = _without_address(said)
    return bool(t) and bool(find_instant(t) or find_open(t))


# ---------------------------------------------------------------------------
# Instant commands (German + English, no model, < 0.3 s). 40 px = one scroll line.
# ---------------------------------------------------------------------------
SCROLL_NORMAL = 400
SCROLL_BIT = 140
_FILL = re.compile(r"\b(bitte|mal|doch|einfach|jetzt|hey|kannst du|könntest du|kurz|please|can you|could you|"
                   r"just|now)\b[,]?", re.IGNORECASE)
_BIT_DE = r"(ein (bisschen|bissel|stück|wenig)|etwas|leicht)"
_BIT_EN = r"(a (little|bit|little bit|tiny bit)|slightly)"
_INSTANT = [
    # (pattern, step, caption key)
    (rf"^(scroll\w*|geh\w*) {_BIT_DE} (runter|nach unten|herunter)$|^{_BIT_DE} (runter|nach unten)( scrollen)?$"
     rf"|^scroll down {_BIT_EN}$|^scroll {_BIT_EN} down$",
     {"op": "scroll", "dx": 0, "dy": SCROLL_BIT}, "bit_down"),
    (rf"^(scroll\w*|geh\w*) {_BIT_DE} (hoch|rauf|nach oben)$|^{_BIT_DE} (hoch|rauf|nach oben)( scrollen)?$"
     rf"|^scroll up {_BIT_EN}$|^scroll {_BIT_EN} up$",
     {"op": "scroll", "dx": 0, "dy": -SCROLL_BIT}, "bit_up"),
    (r"^(scroll\w* )?(runter|nach unten|herunter)( scrollen)?$|^runterscrollen$|^scroll\w*$|^scroll down$"
     r"|^page down$|^go down$",
     {"op": "scroll", "dx": 0, "dy": SCROLL_NORMAL}, "scrolled_down"),
    (r"^(scroll\w* )?(hoch|rauf|nach oben)( scrollen)?$|^hochscrollen$|^scroll up$|^page up$|^go up$",
     {"op": "scroll", "dx": 0, "dy": -SCROLL_NORMAL}, "scrolled_up"),
    (r"^(noch ?mal|nochmal|noch einmal|weiter|mehr|noch mehr|weiter so|again|once more|more|keep scrolling"
     r"|scroll more|keep going)$", "again", "again"),
    (rf"^(noch )?{_BIT_DE} mehr$|^noch {_BIT_DE}$|^{_BIT_EN} more$|^bit more$", "bit_more", "bit_more"),
    (r"^(nächste[rnms]?|zum nächsten) tab$|^tab weiter$|^(go to the |switch to the )?next tab$",
     {"op": "key", "keys": "ctrl+tab"}, "next_tab"),
    (r"^(vorherige[rnms]?|letzte[rnms]?|zum vorherigen|zum letzten) tab$|^tab zurück$"
     r"|^(go to the |switch to the )?(previous|prev|last) tab$",
     {"op": "key", "keys": "ctrl+shift+tab"}, "prev_tab"),
    (r"^(einen |ein )?neue[rnms]? tab( auf| öffnen)?$|^(öffne|mach) (einen |ein )?neue[rnms]? tab( auf)?$"
     r"|^(open )?(a )?new tab$",
     {"op": "key", "keys": "cmd+t"}, "new_tab"),
    (r"^(schließ\w*|schliess\w*|mach) (den |diesen )?tab( zu)?$|^tab (schließen|zu)$|^close (the |this )?tab$",
     {"op": "key", "keys": "cmd+w"}, "close_tab"),
    (r"^(neu laden|aktualisier\w*|seite neu laden|lad\w* (die seite )?neu)$|^(reload|refresh)( the page| this page)?$",
     {"op": "key", "keys": "cmd+r"}, "reloaded"),
    (r"^(geh\w* )?zurück$|^eine seite zurück$|^(go )?back$",
     {"op": "key", "keys": "cmd+leftbracket"}, "back"),
    (r"^(geh\w* )?(vor|vorwärts)$|^eine seite vor$|^(go )?forward$",
     {"op": "key", "keys": "cmd+rightbracket"}, "forward"),
    (r"^(zoom\w* )?(rein|hinein)$|^reinzoomen$|^(mach\w* )?(größer)$|^zoom in$|^(make it )?bigger$",
     {"op": "key", "keys": "cmd+plus"}, "zoom_in"),
    (r"^(zoom\w* )?(raus|heraus)$|^rauszoomen$|^(mach\w* )?(kleiner)$|^zoom out$|^(make it )?smaller$",
     {"op": "key", "keys": "cmd+minus"}, "zoom_out"),
]
_VOLUME = [
    (r"^(mach\w* )?(lauter|ton lauter)$|^(louder|volume up|turn it up)$", +12, "louder"),
    (r"^(mach\w* )?(leiser|ton leiser)$|^(quieter|volume down|turn it down)$", -12, "quieter"),
    (r"^(ton aus|stumm|mute|stummschalten|mute the sound)$", "off", "muted"),
    (r"^(ton an|ton wieder an|laut|unmute|sound on)$", "on", "unmuted"),
]
_PAUSE = re.compile(r"^(pause|pausier\w*|stopp? (das )?(video|lied|musik)|play|abspielen|weiter abspielen|"
                    r"spiel weiter|weiterspielen|resume|stop the (video|music|song)|pause the (video|music|song))$")
_last_scroll = {"t": 0.0, "dy": 0}   # "again"/"more" only right after a scroll


def instant_successes():
    """Captions that are shown but not spoken (success is visible on screen)."""
    keys = [k for _, _, k in _INSTANT] + [k for _, _, k in _VOLUME] + ["okay"]
    return {txt for k in keys for txt in i18n.all_languages(k)}


def _clean(said):
    t = _FILL.sub(" ", (said or "").lower())
    t = re.sub(r"[.!?,;:]+", " ", t)
    return re.sub(r"\s+", " ", t).strip()


def _volume(step):
    if step == "off":
        script = "set volume output muted true"
    elif step == "on":
        script = "set volume output muted false"
    else:
        script = (f"set v to (output volume of (get volume settings)) + ({step})\n"
                  "if v > 100 then set v to 100\nif v < 0 then set v to 0\n"
                  "set volume output volume v\nset volume output muted false")
    subprocess.run(["osascript", "-e", script], capture_output=True, timeout=5, env=config.child_env())


def _front_app():
    r = subprocess.run(["osascript", "-e", 'tell application "System Events" to get name of first '
                        'application process whose frontmost is true'], capture_output=True, text=True, timeout=5,
                       env=config.child_env())
    return r.stdout.strip()


def find_instant(said):
    """Only recognise: ("volume", step, key) | ("pause", None, None) | ("hand", step, key) | None."""
    t = _clean(_without_address(said))
    if not t or len(t) > 40:
        return None
    for pattern, step, key in _VOLUME:
        if re.match(pattern, t):
            return ("volume", step, key)
    if _PAUSE.match(t):
        return ("pause", None, None)
    for pattern, step, key in _INSTANT:
        if re.match(pattern, t):
            if step in ("again", "bit_more"):
                if time.monotonic() - _last_scroll["t"] > 15 or not _last_scroll["dy"]:
                    return None   # no scroll just before -> normal conversation
                dy = _last_scroll["dy"] if step == "again" else int(_last_scroll["dy"] / 2) or 40
                step = {"op": "scroll", "dx": 0, "dy": dy}
            return ("hand", dict(step), key)
    return None


def instant_command(said):
    """Short control sentences without the model. Returns the caption/answer or None (not mine)."""
    hit = find_instant(said)
    if not hit:
        return None
    kind, step, key = hit
    if kind == "volume":
        _volume(step)
        return i18n.t(key)
    if kind == "pause":
        if _front_app() == "Spotify":
            subprocess.run(["osascript", "-e", 'tell application "Spotify" to playpause'], capture_output=True,
                           timeout=5, env=config.child_env())
            return i18n.t("okay")
        step, key = {"op": "key", "keys": "space"}, "okay"   # videos/players: space = pause/play
    if not hands_allowed():
        return i18n.t("hands_off")
    step["line"] = said.strip()[:40]
    # the user said it themselves (e.g. "close tab") -> their words count as consent
    ok, text = _link().act([step], LAST_SHOT["w"] or 1, LAST_SHOT["h"] or 1, rules(said), timeout=8)
    if not ok:
        return text.split(": ", 1)[-1] if text else i18n.t("app_missing")
    if step["op"] == "scroll":
        _last_scroll.update(t=time.monotonic(), dy=step["dy"])
    return i18n.t(key)


# ---------------------------------------------------------------------------
# Screen sentences (the fast hands look at a fresh screenshot first)
# ---------------------------------------------------------------------------
_SCREEN_WORDS = re.compile(
    # de
    r"\b(klick\w*|drück\w*|tipp\w*|schreib\w*|such\w*|scroll\w*|öffne\w*|oeffne\w*|mach\w* .*\b(auf|zu)\b|"
    r"schließ\w*|schliess\w*|geh\w* (auf|zu|in)|spiele?\b|starte?\w*|bildschirm|fenster|tab\b|"
    r"browser|safari|chrome|youtube|spotify|seite|markier\w*|kopier\w*|einfüg\w*|lösch\w*|loesch\w*|"
    r"rückgängig|rueckgaengig|entfern\w*|korrigier\w*|abschick\w*|schick\w*\s+(?:das\s+|es\s+)?ab|eingabetaste|"
    r"geh\w* zurück|nächste[sn]? (lied|video|song|tab|seite|folge)|pause|lauter|leiser|zoom\w*|"
    r"wähl\w*|anmach\w*|ausmach\w*|zeig\w* (mir )?(wo|wie|was|den|die|das)|was (siehst|steht|ist) (du|da|hier|auf)|"
    r"schau\w* (mal )?(auf|nach|hier)|"
    # en
    r"click\w*|press\b|tap\b|type\b|typing|write\b|search\b|searching|scroll\w*|open\b|close\b|go to|navigate|"
    r"screen|window|select\w*|copy\b|paste\b|delete\b|remove\b|undo\b|submit\b|send\b|"
    r"show me (where|how)|what('s| is) on (my |the )?screen|what do you see|look at|"
    r"next (song|video|tab|page)|previous (song|video|tab|page)|play\b|mute\b|drag\w*|"
    r"fill (in|out)|log ?in|sign ?in|sign ?up)\b",
    re.IGNORECASE)
TYPE_SENTENCE = re.compile(
    r"\b(schreib\w*|tipp\w*|eintipp\w*|eingeb\w*|gib\b.*\bein\b|lösch\w*|loesch\w*|entfern\w*|"
    r"rückgängig|rueckgaengig|markier\w*|korrigier\w*|abschick\w*|schick\w*\s+(?:das\s+|es\s+)?ab\b|"
    r"eingabetaste|enter\b|type\b|write\b|delete\b|erase\b|remove\b|undo\b|select (all|everything)|"
    r"correct\b|submit\b|send (it|this|that)\b)", re.IGNORECASE)


def is_screen_sentence(text):
    return bool(_SCREEN_WORDS.search(text or ""))
