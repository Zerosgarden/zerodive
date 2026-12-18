"""Pure logic: conversation (talk), time answers, screen parser + safety rules, URL guard. No audio, no app.
Run: python -m unittest discover -s tests/brain -t ."""

import asyncio
import os
import time
import unittest
from datetime import datetime

os.environ.setdefault("APP_NAME", "Testy")
os.environ.setdefault("APP_LANG", "de-DE")
os.environ.setdefault("APP_BLOCKED", "badbank.example,trade-site.example")

from brain import config, i18n, safety, screen, state, talk, timeinfo, tools  # noqa: E402


class TalkTests(unittest.TestCase):
    def test_hallucinations(self):
        for text, want in [("Thank you.", True), ("you", True), ("  ", True), ("Danke dir", False),
                           ("Öffne Safari", False), ("Untertitel im Auftrag des ZDF", True), ("Open Safari", False)]:
            self.assertEqual(talk.is_hallucination(text), want, text)

    def test_stop(self):
        for text, want in [("Stopp!", True), ("Testy, stopp.", True), ("Halt, halt", True), ("Hör auf.", True),
                           ("Stopp stopp stopp!", True), ("Stock.", True), ("Halt die Klappe und hör zu was ich sage", False),
                           ("Musik", False), ("Okay stopp jetzt", True), ("Stopp das Video", False),
                           ("sei still bitte", True), ("Warte mal.", True), ("Nein, mach lieber Spotify auf", False),
                           ("halt", True), ("Stopp, öffne lieber YouTube und such nach Lofi", False),
                           ("Stop!", True), ("Never mind.", True), ("Please stop now", True), ("Hold on", True),
                           ("Stop the video", False), ("Cancel that and open Safari instead", False)]:
            self.assertEqual(talk.is_stop(text), want, text)

    def test_backchannel(self):
        for text, want in [("Ja.", True), ("Mhm", True), ("okay", True), ("Ja, mach das", False),
                           ("Yeah", True), ("Got it.", True), ("Yes, do it", False)]:
            self.assertEqual(talk.is_backchannel(text), want, text)

    def test_echo(self):
        said = ["Safari ist geöffnet und liegt jetzt vorn.", "Soll ich noch etwas suchen?"]
        for text, want in [("Safari ist geöffnet", True), ("liegt jetzt vorn soll ich", True), ("ja", False),
                           ("Öffne lieber Chrome", False), ("Soll ich noch", True), ("geöffnet", False),
                           ("ist geöff", False)]:
            self.assertEqual(talk.is_echo(text, said), want, text)
        said = ["Klick bitte einmal kurz auf eine leere Stelle, dann mach ich Visual Studio Code auf."]
        self.assertFalse(talk.is_echo("Visual Studio", said, min_words=3))
        self.assertTrue(talk.is_echo("dann mach ich Visual Studio Code auf", said, min_words=3))
        self.assertTrue(talk.is_echo("Visual Studio", said))

    def test_collector(self):
        is_open = lambda t: t.rstrip(" .").lower().endswith(("und", "der", "die", "das", "mit"))
        c = talk.Collector(sentence_open=is_open,
                           complete_now=lambda t: t.lower().startswith("öffne ") and len(t.split()) == 2)
        self.assertIsNone(c.segment("Wie spät ist es", 10.0))
        self.assertIsNone(c.tick(10.1))
        self.assertEqual(c.tick(10.16), "Wie spät ist es")
        c.speech_start()
        self.assertIsNone(c.segment("Mach mir einen Plan für morgen und", 20.0))
        self.assertIsNone(c.tick(20.5))
        c.speech_start()
        self.assertIsNone(c.segment("schreib ihn ins Log", 20.8))
        self.assertEqual(c.tick(21.0), "Mach mir einen Plan für morgen und schreib ihn ins Log")
        c.speech_start()
        self.assertEqual(c.segment("Öffne Safari", 30.0), "Öffne Safari")
        c.speech_start()
        self.assertIsNone(c.segment("", 40.0))
        self.assertIsNone(c.tick(41.0))
        c.speech_start()
        self.assertIsNone(c.tick(50.0))

    def test_sentence_open(self):
        for text, want in [("Mach mir einen Plan und", True), ("Wie spät ist es", False), ("Ich will", True),
                           ("dass ich Milch kaufen muss", False), ("ok", False), ("Wo", False),
                           ("Tell me about the", True), ("How are you", False), ("Can you help me", False),
                           ("What is this for", False), ("I want pizza and", True), ("Thanks", False)]:
            self.assertEqual(talk.sentence_open(text), want, text)

    def test_sentence_stream(self):
        out = []
        s = talk.SentenceStream(out.append)
        for piece in ["Klar", ". Die Haupt", "stadt von Frankreich ist Paris. Dort leben",
                      " etwa zwei Millionen Menschen.", " Noch was?"]:
            s.add(piece)
        s.end()
        self.assertEqual(out, ["Klar. Die Hauptstadt von Frankreich ist Paris.", "Dort leben etwa zwei Millionen Menschen.",
                               "Noch was?"])
        out = []
        s = talk.SentenceStream(out.append)
        s.add("Ich schaue mir das kurz an, damit ich dir genau sagen kann, was da los ist und")
        self.assertEqual(out, ["Ich schaue mir das kurz an,"])
        out = []
        s = talk.SentenceStream(out.append)
        s.add("Es ist 3.5 Grad warm. Morgen wird es kälter.")
        s.end()
        self.assertEqual(out, ["Es ist 3.5 Grad warm.", "Morgen wird es kälter."])

    def test_strip_address(self):
        for text, want in [("Testy, wie spät ist es?", "wie spät ist es?"), ("Hey Testy öffne Safari", "öffne Safari"),
                           ("okay testy: schreib hallo", "schreib hallo"),
                           ("Schreib. Das ist Testy, hallo.", "Schreib. Das ist Testy, hallo."),
                           ("Testy", "Testy"), ("Testyfication is fun", "Testyfication is fun"),
                           ("Hello Testy, open Safari", "open Safari")]:
            self.assertEqual(state.strip_address(text), want, text)


class TimeTests(unittest.TestCase):
    T = datetime(2026, 12, 17, 16, 5)

    def test_german(self):
        for text, want in [("wie spät ist es", "Es ist 16 Uhr 5."), ("Sag mal, wie spät ist es eigentlich?", "Es ist 16 Uhr 5."),
                           ("Kannst du mir sagen, wie viel Uhr es ist?", "Es ist 16 Uhr 5."),
                           ("Testy wie spät ist es", "Es ist 16 Uhr 5."),
                           ("welcher Tag ist heute", "Heute ist Donnerstag, der 17. Dezember."),
                           ("Den Wievielten haben wir heute?", "Heute ist Donnerstag, der 17. Dezember."),
                           ("wie spät ist es in Tokio", None), ("wie spät ist es und wie wird das Wetter", None),
                           ("wie lange noch bis 18 Uhr", None), ("öffne die Uhr", None)]:
            self.assertEqual(timeinfo.answer(text, self.T, lang="de-DE"), want, text)
        self.assertEqual(timeinfo.answer("wie spät", datetime(2026, 12, 17, 9, 0), lang="de-DE"), "Es ist 9 Uhr.")

    def test_english(self):
        for text, want in [("What time is it?", "It's 4:05 PM."), ("Hey, can you tell me the time?", "It's 4:05 PM."),
                           ("what's the date today", "Today is Thursday, December 17."),
                           ("What time is it in Tokyo?", None), ("what time does the store open", None)]:
            self.assertEqual(timeinfo.answer(text, self.T, lang="en-US"), want, text)
        self.assertEqual(timeinfo.answer("what time is it", self.T, lang="en-GB"), "It's 16:05.")
        self.assertEqual(timeinfo.answer("what's the date", self.T, lang="en-GB"), "Today is Thursday, 17 December.")

    def test_hint(self):
        self.assertIn("2026-12-17", timeinfo.hint(self.T))


class ScreenParserTests(unittest.TestCase):
    def test_lines(self):
        self.assertEqual(screen.parse_line("click 100 200"),
                         {"op": "click", "x": 100, "y": 200, "button": "left", "count": 1, "line": "click 100 200"})
        self.assertEqual(screen.parse_line("- `click(10, 20)`")["x"], 10)
        self.assertEqual(screen.parse_line("rightclick 5 6")["button"], "right")
        self.assertEqual(screen.parse_line("click 5 6 right")["button"], "right")
        self.assertEqual(screen.parse_line("double 5 6")["count"], 2)
        self.assertEqual(screen.parse_line("drag 1 2 3 4")["y2"], 4)
        self.assertEqual(screen.parse_line("scroll 640 400 0 360")["dy"], 360)
        self.assertEqual(screen.parse_line("scroll down")["dy"], 400)
        self.assertEqual(screen.parse_line("scroll up 200")["dy"], -200)
        self.assertNotIn("x", screen.parse_line("scroll down"))
        self.assertEqual(screen.parse_line('type "Hallo „Welt“"')["text"], "Hallo „Welt“")
        self.assertEqual(screen.parse_line('type "Hello, you (yes)"')["text"], "Hello, you (yes)")
        self.assertEqual(screen.parse_line("type „Servus“")["text"], "Servus")
        self.assertEqual(screen.parse_line('type "a\\nb"')["text"], "a b")
        self.assertEqual(screen.parse_line('type "a\\nb"', "and send it")["text"], "a\nb")
        self.assertEqual(screen.parse_line("press Cmd+T")["keys"], "cmd+t")
        self.assertEqual(screen.parse_line("press cmd++")["keys"], "cmd+plus")
        self.assertEqual(screen.parse_line("press cmd+=")["keys"], "cmd+equal")
        self.assertEqual(screen.parse_line("press delete*3")["keys"], "delete*3")
        self.assertEqual(screen.parse_line("press control+shift+tab")["keys"], "ctrl+shift+tab")
        self.assertEqual(screen.parse_line("wait 300")["ms"], 300)
        self.assertEqual(screen.parse_line('open "Safari"'), ("open", "Safari"))
        self.assertIsNone(screen.parse_line("note this is fine"))
        with self.assertRaises(screen.ScreenError):
            screen.parse_line("hack 1 2")
        with self.assertRaises(screen.ScreenError):
            screen.parse_line("click 5")

    def test_key_policy(self):
        cases = [("press cmd+q", "", False), ("press cmd+q", "beende Spotify", True), ("press cmd+q", "quit Spotify", True),
                 ("press cmd+w", "", False), ("press cmd+ctrl+q", "sperr den mac", False),
                 ("press cmd+alt+escape", "force quit everything", False), ("press cmd+delete", "", False),
                 ("press cmd+delete", "lösch die Datei", True), ("press cmd+delete", "delete the file", True),
                 ("press cmd+return", "", False), ("press cmd+return", "schick ab", True),
                 ("press cmd+return", "send it", True), ("press return", "", True)]
        for line, said, allowed in cases:
            try:
                screen.parse_line(line, said)
                got = True
            except screen.ScreenError:
                got = False
            self.assertEqual(got, allowed, f"{line} / {said!r}")

    def test_consents_and_rules(self):
        self.assertEqual(screen.consents("schreib hallo und schick es ab"), {"submit"})
        self.assertIn("delete", screen.consents("lösch die Mail"))
        self.assertIn("delete", screen.consents("delete that email"))
        self.assertEqual(screen.consents("klick auf den blauen Knopf"), set())
        self.assertEqual(screen.consents("click the blue button"), set())
        self.assertIn("quit", screen.consents("mach Spotify zu"))
        self.assertIn("sign_in", screen.consents("log in to my account"))
        r = screen.rules("click next")
        self.assertIn("send", r["needs_consent"])
        self.assertFalse(r["allow_submit"])
        r = screen.rules("send the message")
        self.assertNotIn("send", r["needs_consent"])
        self.assertTrue(r["allow_submit"])
        self.assertIn("buy", screen.rules("buy it")["never"])
        self.assertIn("kaufen", screen.rules("kauf das")["never"])
        self.assertEqual(r["blocked"], ["badbank.example", "trade-site.example"])

    def test_blocked(self):
        self.assertIsNotNone(screen.blocked("open badbank.example please"))
        self.assertIsNotNone(screen.blocked("geh auf Trade-Site.example"))
        self.assertIsNotNone(screen.blocked("open https://www.BADBANK.example/login"))
        self.assertIsNone(screen.blocked("open youtube.com"))
        with self.assertRaises(screen.ScreenError):
            screen.run_lines('open "https://badbank.example"', "")

    def test_instant_de_en(self):
        self.assertEqual(screen.find_instant("scroll runter")[1]["dy"], screen.SCROLL_NORMAL)
        self.assertEqual(screen.find_instant("Scroll down.")[1]["dy"], screen.SCROLL_NORMAL)
        self.assertEqual(screen.find_instant("scroll up a bit")[1]["dy"], -screen.SCROLL_BIT)
        self.assertEqual(screen.find_instant("nächster Tab")[1]["keys"], "ctrl+tab")
        self.assertEqual(screen.find_instant("next tab")[1]["keys"], "ctrl+tab")
        self.assertEqual(screen.find_instant("close the tab")[1]["keys"], "cmd+w")
        self.assertEqual(screen.find_instant("zoom in")[1]["keys"], "cmd+plus")
        self.assertEqual(screen.find_instant("lauter")[0], "volume")
        self.assertEqual(screen.find_instant("volume down")[0], "volume")
        self.assertEqual(screen.find_instant("Pause")[0], "pause")
        screen._last_scroll.update(t=0.0, dy=0)
        self.assertIsNone(screen.find_instant("nochmal"))
        self.assertIsNone(screen.find_instant("again"))
        screen._last_scroll.update(t=time.monotonic(), dy=400)
        self.assertEqual(screen.find_instant("nochmal")[1]["dy"], 400)
        self.assertEqual(screen.find_instant("a bit more")[1]["dy"], 200)
        self.assertIsNone(screen.find_instant("what is the capital of France"))

    def test_screen_sentences(self):
        self.assertTrue(screen.is_screen_sentence("klick auf den Knopf"))
        self.assertTrue(screen.is_screen_sentence("click the blue button"))
        self.assertTrue(screen.is_screen_sentence("type hello into the search box"))
        self.assertFalse(screen.is_screen_sentence("what are the opening hours of the museum"))
        self.assertFalse(screen.is_screen_sentence("wie wird das Wetter morgen"))
        self.assertTrue(screen.TYPE_SENTENCE.search("schreib hallo"))
        self.assertTrue(screen.TYPE_SENTENCE.search("type hello"))

    def test_quick_open_recognition(self):
        if not os.path.exists("/Applications/Safari.app") and not os.path.exists("/System/Applications/Safari.app") \
                and not os.path.exists("/System/Cryptexes/App/System/Applications/Safari.app"):
            self.skipTest("no Safari")
        found = screen.find_open("öffne Safari")
        self.assertIsNotNone(found)
        self.assertEqual(screen.find_open("open youtube")[1], ("web", "https://www.youtube.com"))
        self.assertIsNone(screen.find_open("open youtube and search for cats"))
        self.assertIsNone(screen.find_open("öffne YouTube und such nach Lofi"))
        self.assertTrue(screen.is_complete_command("Testy, scroll down"))

    def test_draw_parsing(self):
        sent = {}

        class FakeLink:
            def draw(self, shapes, w, h):
                sent.update(shapes=shapes, w=w, h=h)
                return True, "drawn"

            def blocklist(self, sites):
                pass
        old = screen.LINK
        screen.LINK = FakeLink()
        screen.LAST_SHOT.update(w=1280, h=832)
        try:
            screen.draw('point 10 20 "Here"\ncircle 5 6 30\narrow 1 2 3 4\nbox 1 2 3 4\nclear')
            self.assertEqual([s["shape"] for s in sent["shapes"]], ["point", "circle", "arrow", "box"])
            self.assertEqual(sent["shapes"][0]["label"], "Here")
            with self.assertRaises(screen.ScreenError):
                screen.draw("click 1 2")
        finally:
            screen.LINK = old


class ToolTests(unittest.TestCase):
    def test_keys_sentence(self):
        self.assertEqual(tools.keys_sentence("return"), i18n.t("submitted"))
        self.assertEqual(tools.keys_sentence("cmd+z"), i18n.t("undone"))
        self.assertEqual(tools.keys_sentence("cmd+a delete"), i18n.t("deleted"))
        self.assertIsNone(tools.keys_sentence("cmd+a"))
        self.assertIsNone(tools.keys_sentence("left*3"))

    def test_type_text_needs_consent_for_enter(self):
        tools.USER_SENTENCE["text"] = "schreib hallo"
        result = asyncio.run(tools.t_type_text.handler({"text": "hallo", "enter": True}))
        self.assertTrue(result.get("is_error"))
        tools.USER_SENTENCE["text"] = ""


class SafetyTests(unittest.TestCase):
    def test_internal_urls(self):
        for url, internal in [("http://localhost:8080/x", True), ("http://127.0.0.1/", True), ("http://127.1/", True),
                              ("http://2130706433/", True), ("http://0x7f000001/", True), ("http://[::1]:80/", True),
                              ("http://[::ffff:127.0.0.1]/", True), ("http://10.1.2.3/", True), ("http://192.168.1.1", True),
                              ("http://172.20.0.1/", True), ("http://169.254.169.254/latest", True),
                              ("http://printer.local/", True), ("http://intranet/", True), ("file:///etc/passwd", True),
                              ("http://user@127.0.0.1:8790/hub", True), ("https://example.com/page", False),
                              ("https://8.8.8.8/", False), ("https://de.wikipedia.org/wiki/Paris", False)]:
            self.assertEqual(safety.is_internal_url(url), internal, url)

    def test_can_use_tool(self):
        run = lambda name, data: asyncio.run(safety.can_use_tool(name, data, None))
        self.assertEqual(type(run("WebSearch", {"query": "x"})).__name__, "PermissionResultAllow")
        self.assertEqual(type(run("WebFetch", {"url": "https://example.com"})).__name__, "PermissionResultAllow")
        self.assertEqual(type(run("WebFetch", {"url": "http://127.0.0.1:8790/hub"})).__name__, "PermissionResultDeny")
        self.assertEqual(type(run("WebFetch", {"url": "https://www.badbank.example/"})).__name__, "PermissionResultDeny")
        self.assertEqual(type(run("Bash", {"command": "ls"})).__name__, "PermissionResultDeny")
        self.assertEqual(type(run("Write", {"file_path": "/tmp/x"})).__name__, "PermissionResultDeny")
        self.assertEqual(type(run("mcp__mac__act", {"lines": "click 1 2"})).__name__, "PermissionResultAllow")


class I18nTests(unittest.TestCase):
    def test_lookup(self):
        self.assertEqual(i18n.t("done", "de"), "Erledigt.")
        self.assertEqual(i18n.t("done", "fr"), "Done.")
        self.assertEqual(i18n.t("is_open", "en", name="Safari"), "Safari is open.")
        self.assertIn("Runter gescrollt.", screen.instant_successes())
        self.assertIn("Scrolled down.", screen.instant_successes())

    def test_default_voice(self):
        self.assertEqual(config.default_voice("de-DE"), "de-DE-ConradNeural")
        self.assertTrue(config.default_voice("de-LU").startswith("de-"))
        self.assertEqual(config.default_voice("xx-YY"), "system")


if __name__ == "__main__":
    unittest.main()
