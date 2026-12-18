"""Pure conversation logic, no audio (testable silently): what is noise, what is our own echo, what means
"stop", when has the user finished a thought, and how a streamed answer becomes sentences. German + English.

The ear reports finished speech segments ~0.2 s after the last word; the Collector joins segments into one
thought and waits a little longer when the sentence sounds unfinished ("… and", "… the")."""

import re

from . import config

# Apple's recogniser sometimes turns noise into these phrases
HALLUCINATIONS = {
    "you", "thank you", "thanks", "thank you very much", "thank you so much", "bye", "bye bye",
    "thanks for watching", "thank you for watching", "the end", "so", "uh", "um", "hmm hmm",
    "untertitel im auftrag des zdf", "untertitel der amara org community", "untertitelung des zdf",
    "vielen dank fürs zuschauen", "danke fürs zuschauen", "copyright", "music", "musik",
}

# The user wants the assistant to stop at once (said alone, at most a few words)
_STOP_CORE = {
    # de
    "stopp", "stop", "halt", "hör auf", "hoer auf", "aufhören", "aufhoeren", "abbrechen", "brich ab", "sei still",
    "ruhe", "pst", "psst", "schluss", "schluss jetzt", "stopp stopp", "stop stop", "halt stopp", "stopp halt",
    "hör mal auf", "lass es", "vergiss es", "egal", "nicht mehr", "warte", "warte mal", "moment", "einen moment",
    "sekunde", "eine sekunde", "abbruch", "klappe",
    # en
    "cancel", "shut up", "be quiet", "quiet", "enough", "that's enough", "thats enough", "never mind",
    "nevermind", "forget it", "wait", "hold on", "one second", "one moment", "stop it", "abort", "stop talking",
}
# single words that mean stop alone, also repeated ("stop stop stop"). Apple often hears a short "Stopp." as "Stock."
_STOP_SINGLE = {"stopp", "stop", "halt", "stock", "stopf", "ruhe", "pst", "psst", "schluss", "abbrechen",
                "aufhören", "cancel", "quiet", "enough", "abort"}
_STOP_FILL = {"bitte", "jetzt", "mal", "okay", "ok", "nein", "nee", "alter", "hey", "doch", "einfach", "sofort",
              "schon", "please", "now", "no", "just", "right"}

# Short backchannels while listening – the assistant simply continues
BACKCHANNELS = {
    "ja", "jaja", "ja ja", "mhm", "hm", "hmm", "aha", "okay", "ok", "okay okay", "genau", "ja genau", "ach so",
    "achso", "stimmt", "cool", "alles klar", "jo", "jap", "jep", "richtig", "verstehe", "ah", "oh", "ja okay",
    "okay ja", "super", "gut", "sehr gut", "nice", "krass", "ah okay", "ah ja",
    "yes", "yeah", "yep", "yup", "uh huh", "right", "sure", "got it", "i see", "alright", "all right", "good",
    "great", "exactly", "true", "makes sense", "oh okay", "ah right",
}


def norm(text):
    t = (text or "").lower().replace("’", "'")
    t = re.sub(r"[^\wäöüß' ]+", " ", t)
    return re.sub(r"\s+", " ", t).strip()


def is_hallucination(text):
    n = norm(text)
    return not n or n in HALLUCINATIONS


def is_stop(text):
    n = norm(text)
    if not n:
        return False
    if n in _STOP_CORE:
        return True
    name = config.APP_NAME.lower()
    words = [w for w in n.split() if w not in _STOP_FILL and w != name]
    if not words:
        return False
    if all(w in _STOP_SINGLE for w in words):
        return True
    if len(words) > 3:
        return False
    return " ".join(words) in _STOP_CORE


def is_backchannel(text):
    return norm(text) in BACKCHANNELS


def is_echo(text, spoken, min_words=2):
    """True if the recognised text is probably the assistant's own voice (speaker -> mic).
    spoken: sentences the assistant said just now. min_words: shorter texts never count as echo (with Apple's echo
    cancellation 3 – a real "Visual Studio" from the user must not be thrown away)."""
    w = norm(text).split()
    ref_text = norm(" ".join(spoken or []))
    if not w or not ref_text or len(w) < min_words:
        return False
    if len(w) >= 2 and f" {' '.join(w)} " in f" {ref_text} ":     # whole words, not word parts
        return True
    if len(w) < 3:
        return False
    ref = set(ref_text.split())
    hits = sum(1 for x in w if x in ref) / len(w)
    return hits >= 0.75


# ---------------------------------------------------------------------------
# Does the sentence sound unfinished? (local, microseconds; in doubt: unfinished = keep listening)
# ---------------------------------------------------------------------------
_OPEN_LAST = {
    # de connectors, fillers, prepositions, determiners, pronouns
    "und", "oder", "aber", "sondern", "denn", "sowie", "beziehungsweise", "bzw", "weil", "dass", "damit", "sodass",
    "obwohl", "wenn", "falls", "ob", "während", "bevor", "nachdem", "sobald", "seit", "indem", "als", "wie", "dann",
    "also", "deshalb", "trotzdem", "jedoch", "außerdem", "ähm", "äh", "öhm", "hm", "mhm", "tja", "naja", "quasi",
    "sozusagen", "halt", "eben", "irgendwie", "eigentlich", "vielleicht", "in", "im", "an", "am", "auf", "aus",
    "bei", "beim", "mit", "nach", "von", "vom", "zu", "zum", "zur", "über", "unter", "vor", "hinter", "neben",
    "zwischen", "durch", "für", "gegen", "ohne", "um", "wegen", "bis", "ab", "der", "die", "das", "den", "dem",
    "des", "ein", "eine", "einen", "einem", "einer", "eines", "kein", "keine", "mein", "meine", "meinen", "dein",
    "deine", "sein", "seine", "unser", "unsere", "diese", "dieser", "dieses", "ich", "du", "er", "wir", "man",
    "mir", "mich", "dir", "dich", "uns", "euch", "ihm", "ihn", "ihnen",
    # en: only strong signals (English ends questions with prepositions/pronouns: "what is it for", "help me")
    "and", "or", "but", "because", "if", "whether", "although", "though", "unless", "than", "um", "uh", "er",
    "erm", "uhm", "into", "onto", "between", "through", "without", "the", "a", "an", "my", "your", "our",
    "their", "i", "we",
}
_MODAL = {
    "will", "willst", "wollen", "kann", "kannst", "können", "muss", "musst", "müssen", "soll", "sollst", "sollen",
    "möchte", "möchtest", "mag", "darf", "habe", "hab", "hast", "haben", "werde", "wirst", "werden", "würde",
    "could", "should", "would", "must", "might",
}
_SUBORDINATE = {"dass", "weil", "wenn", "falls", "ob", "damit", "obwohl", "während", "bevor", "nachdem", "sobald",
                "indem", "that", "because", "if", "when", "while", "whether"}
_SHORT_DONE = {"ja", "nein", "danke", "stopp", "stop", "ok", "okay", "klar", "genau", "weiter", "abbrechen",
               "hallo", "gut", "fertig", "yes", "no", "thanks", "thank you", "sure", "hello", "hi", "cancel", "done",
               "next"}
_W_SOLO = {"wo", "was", "wer", "wie", "wann", "warum", "wieso", "where", "what", "who", "how", "when", "why", "which"}


def sentence_open(text):
    t = (text or "").strip()
    if not t:
        return True
    low = t.lower()
    words = re.findall(r"[\wäöüÄÖÜß']+", low)
    n = len(words)
    last = words[-1] if words else ""
    if norm(low) in _SHORT_DONE:
        return False
    if n == 1 and last in _W_SOLO:
        return False
    if t.endswith((":", "-", "–", "—", ",", "/", "...", "…")):
        return True
    if t.endswith((".", "?", "!")):
        return False
    if last in _OPEN_LAST:
        return True
    if last in _MODAL and not any(w in _SUBORDINATE for w in words):
        return True
    if n < 3:
        return True
    return False


# ---------------------------------------------------------------------------
# Segments -> one thought
# ---------------------------------------------------------------------------
PATIENCE_DONE = 0.15   # s after a complete sentence: wait this long for an appended word
PATIENCE_OPEN = 1.0    # s after "… and", "… the": wait longer


class Collector:
    """speech_start() when speech begins, segment(text) when a segment is finished, tick() regularly.
    segment()/tick() return the finished thought (or None)."""

    def __init__(self, sentence_open=None, complete_now=None, patience_done=PATIENCE_DONE,
                 patience_open=PATIENCE_OPEN):
        self.sentence_open = sentence_open or (lambda t: False)
        self.complete_now = complete_now
        self.patience_done = patience_done
        self.patience_open = patience_open
        self.discard()

    def discard(self):
        self.acc = ""
        self.speaking = False
        self.wait_until = None

    @property
    def active(self):
        """The user is in the middle of a thought (speaking, or we are still waiting for more)."""
        return self.speaking or bool(self.acc)

    def speech_start(self):
        self.speaking = True
        self.wait_until = None

    def live(self, partial):
        return (self.acc + " " + (partial or "")).strip()

    def _patience(self):
        try:
            return self.patience_open if self.sentence_open(self.acc) else self.patience_done
        except Exception:
            return self.patience_done

    def segment(self, text, now):
        self.speaking = False
        text = (text or "").strip()
        if text:
            self.acc = (self.acc + " " + text).strip()
        if not self.acc:
            self.wait_until = None
            return None
        if text and self.complete_now is not None:
            try:
                if self.complete_now(self.acc):
                    return self._finish()
            except Exception:
                pass
        self.wait_until = now + self._patience()
        return None

    def tick(self, now):
        if self.acc and not self.speaking and self.wait_until is not None and now >= self.wait_until:
            return self._finish()
        return None

    def _finish(self):
        t = self.acc
        self.discard()
        return t


# ---------------------------------------------------------------------------
# Text stream (Claude writes word by word) -> sentences for the voice
# ---------------------------------------------------------------------------
_BOUNDARY = re.compile(r"(?<=[.!?…:])\s+(?=[A-ZÄÖÜ0-9„\"(»])")
_COMMA = re.compile(r"(?<=[,;–—])\s+")


class SentenceStream:
    """Gets text pieces (add) and passes finished sentences to emit(sentence).
    The FIRST sentence may already end at a comma (faster first sound)."""

    def __init__(self, emit, minimum=25, first_minimum=8, first_comma=45):
        self.emit = emit
        self.minimum = minimum
        self.first_minimum = first_minimum
        self.first_comma = first_comma
        self.buf = ""
        self.count = 0
        self.all = ""

    def add(self, piece):
        if not piece:
            return
        self.buf += piece
        self.all += piece
        while True:
            minimum = self.first_minimum if self.count == 0 else self.minimum
            cut = None
            for m in _BOUNDARY.finditer(self.buf):
                if m.start() >= minimum:
                    cut = m
                    break
            if cut is None and self.count == 0 and len(self.buf) >= self.first_comma:
                for m in _COMMA.finditer(self.buf):
                    if m.start() >= 20:
                        cut = m
                        break
            if cut is None:
                return
            sentence = self.buf[:cut.start()].strip()
            self.buf = self.buf[cut.end():]
            if sentence:
                self.count += 1
                self.emit(sentence)

    def block_end(self):
        """End of a text block (e.g. before a tool): speak the rest now."""
        rest = self.buf.strip()
        self.buf = ""
        if rest:
            self.count += 1
            self.emit(rest)

    def end(self):
        self.block_end()
