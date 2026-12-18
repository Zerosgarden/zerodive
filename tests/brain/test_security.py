"""Security rules of the brain (from the security review): payment words in many languages, strict consent
(word boundaries, negation, used up once, never carried over), cancel generation, key chords, URL guard (SSRF),
`open` guard, control characters, screenshot path, Claude isolation, secret-free child env, control server limits.
Run: python -m unittest discover -s tests/brain -t ."""

import asyncio
import os
import socket
import stat
import tempfile
import time
import unittest
import urllib.request
from pathlib import Path

os.environ.setdefault("APP_NAME", "Testy")
os.environ.setdefault("APP_LANG", "de-DE")
os.environ.setdefault("APP_BLOCKED", "badbank.example,trade-site.example")

from brain import config, control_server, screen, tools, urlguard  # noqa: E402
from brain import __main__ as brain_main  # noqa: E402


_TMP = Path(tempfile.mkdtemp(prefix="brain-sec-"))


def setUpModule():
    # never touch the real support/cache folders
    config.SUPPORT = _TMP / "support"
    config.CLAUDE_DIR = config.SUPPORT / "claude"
    config.SHOTS = _TMP / "shots"


class FakeLink:
    """Stands in for the app: records requests, answers act/type_text/keys with configurable texts."""

    def __init__(self, act_answers=None, on_act=None):
        self.acts, self.typed, self.keyed = [], [], []
        self.act_answers = list(act_answers or [])
        self.on_act = on_act

    def act(self, steps, w, h, rules, timeout=30):
        self.acts.append((steps, rules))
        if self.on_act:
            self.on_act(len(self.acts))
        return self.act_answers.pop(0) if self.act_answers else (True, "ok")

    def type_text(self, text, enter=False, timeout=8.0, click=None, allow_submit=False):
        self.typed.append((text, enter, allow_submit))
        return True, "Typed into “X” – now in the field." + (" Submitted." if enter else "")

    def keys(self, sequence, timeout=8.0, click=None, allow_submit=False):
        self.keyed.append((sequence, allow_submit))
        return True, f"Pressed: {sequence}. [consent:submit]" if allow_submit else f"Pressed: {sequence}."

    def blocklist(self, sites):
        pass

    def cancel(self):
        pass


def with_link(link):
    class Ctx:
        def __enter__(self):
            self.old_s, self.old_t = screen.LINK, tools.LINK
            screen.LINK, tools.LINK = link, link
            screen.LAST_SHOT.update(w=1280, h=832)
            return link

        def __exit__(self, *a):
            screen.LINK, tools.LINK = self.old_s, self.old_t
            tools.set_sentence("")
    return Ctx()


class NeverWords(unittest.TestCase):
    def test_languages(self):
        never = set(screen.NEVER_WORDS)
        for w in ["buy now", "place your order", "confirm order", "continue to payment", "subscribe", "acheter",
                  "payer", "comprar", "pagar", "acquista", "kopen", "afrekenen", "kup teraz", "satın al", "購入",
                  "支払う", "购买", "支付", "купить", "оплатить", "kaufen", "zur kasse"]:
            self.assertIn(w, never, w)
        self.assertNotIn("add to cart", never)
        self.assertNotIn("in den warenkorb", never)


class Consent(unittest.TestCase):
    def test_word_boundaries(self):
        for said, want in [("postpone the meeting", set()), ("I live close to the station", set()),
                           ("leave a comment", set()), ("allow me to think", set()), ("enter your name", set()),
                           ("press enter", {"submit"}), ("send it", {"submit"}), ("schick es ab", {"submit"}),
                           ("lösch die Mail", {"delete"}), ("close the window", {"quit"}),
                           ("melde dich an", {"sign_in"}), ("log in to my account", {"sign_in"}),
                           ("mach Spotify zu", {"quit"}), ("absenden bitte", {"submit"})]:
            self.assertEqual(screen.consents(said), want, said)

    def test_negation_drops_everything(self):
        for said in ["don't send it", "do not delete anything", "schick es nicht ab", "lösch keine Datei",
                     "never close this", "send it, no wait", "ohne abzuschicken"]:
            self.assertEqual(screen.consents(said), set(), said)

    def test_rules_carry_consented_words(self):
        r = screen.rules("send the message")
        self.assertTrue(r["allow_submit"])
        self.assertIn("send", r["consented"]["submit"])
        self.assertNotIn("send", r["needs_consent"])
        r = screen.rules("send the message", consumed={"submit"})
        self.assertFalse(r["allow_submit"])
        self.assertIn("send", r["needs_consent"])

    def test_consent_used_up_and_not_carried_over(self):
        link = FakeLink(act_answers=[(True, "click 1 2: ok, button “Send” [consent:submit]"), (True, "ok")])
        with with_link(link):
            tools.set_sentence("send the message")
            ok, lines = screen.run_lines("click 1 2")
            self.assertTrue(ok)
            self.assertNotIn("[consent:", " ".join(lines))           # markers are not shown to the model
            self.assertTrue(link.acts[0][1]["allow_submit"])
            screen.run_lines("click 3 4")                             # same sentence, consent is used up
            self.assertFalse(link.acts[1][1]["allow_submit"])
            self.assertIn("send", link.acts[1][1]["needs_consent"])
            tools.set_sentence("click next")                          # new sentence: nothing carried over
            screen.run_lines("click 5 6")
            self.assertFalse(link.acts[2][1]["allow_submit"])

    def test_key_consent_used_up(self):
        with with_link(FakeLink()):
            tools.set_sentence("quit Spotify")
            ok, _ = screen.run_lines("press cmd+q")
            self.assertTrue(ok)
            with self.assertRaises(screen.ScreenError):
                screen.run_lines("press cmd+q")

    def test_type_text_enter_once(self):
        link = FakeLink()
        with with_link(link):
            tools.set_sentence("schreib hallo und schick es ab")
            r1 = asyncio.run(tools.t_type_text.handler({"text": "hallo", "enter": True}))
            self.assertFalse(r1.get("is_error"), r1)
            self.assertTrue(link.typed[0][2])                          # allow_submit passed to the app
            r2 = asyncio.run(tools.t_type_text.handler({"text": "nochmal", "enter": True}))
            self.assertTrue(r2.get("is_error"))

    def test_press_keys_return_once(self):
        link = FakeLink()
        with with_link(link):
            tools.set_sentence("press enter")
            r1 = asyncio.run(tools.t_press_keys.handler({"keys": "return"}))
            self.assertFalse(r1.get("is_error"), r1)
            self.assertNotIn("[consent:", r1["content"][0]["text"])
            r2 = asyncio.run(tools.t_press_keys.handler({"keys": "return"}))
            self.assertTrue(r2.get("is_error"))
            tools.set_sentence("tippe weiter")
            r3 = asyncio.run(tools.t_press_keys.handler({"keys": "ctrl+return"}))
            self.assertTrue(r3.get("is_error"))


class Cancel(unittest.TestCase):
    def test_run_lines_stops_between_parts(self):
        link = FakeLink(on_act=lambda n: screen.cancel_work() if n == 1 else None)
        with with_link(link):
            tools.set_sentence("klick weiter")
            # if the cancel did not work, the open below would raise (internal address) – nothing is opened
            ok, lines = screen.run_lines('click 1 2\nopen "http://127.0.0.1:1/x"\nclick 3 4')
            self.assertFalse(ok)
            self.assertEqual(len(link.acts), 1)                     # nothing after the cancel
            self.assertIn(screen.i18n.t("work_cancelled"), lines)

    def test_new_sentence_cancels_old_work(self):
        gen = screen.work_generation()
        tools.set_sentence("etwas Neues")
        self.assertTrue(screen.cancelled(gen))

    def test_stop_cancels(self):
        gen = screen.work_generation()
        with with_link(FakeLink()):
            screen.stop()
        self.assertTrue(screen.cancelled(gen))


class Keys(unittest.TestCase):
    def test_never_chords(self):
        for chord in ["cmd+space", "cmd+tab", "cmd+shift+tab", "ctrl+space", "cmd+ctrl+q", "cmd+alt+escape"]:
            with self.assertRaises(screen.ScreenError, msg=chord):
                screen.check_keys(chord, "send it and quit and delete everything")

    def test_modified_return_needs_consent(self):
        for chord in ["ctrl+return", "alt+return", "cmd+return", "cmd+shift+return"]:
            with self.assertRaises(screen.ScreenError, msg=chord):
                screen.check_keys(chord, "")
            self.assertTrue(screen.check_keys(chord, "send it"))


class TextCleaning(unittest.TestCase):
    def test_control_characters(self):
        self.assertEqual(screen.clean_text("a\rb"), "ab")
        self.assertEqual(screen.clean_text("a\r\nb"), "a\nb")
        self.assertEqual(screen.clean_text("x\u2028y\u2029z\u0085!"), "xyz!")
        self.assertEqual(screen.clean_text("tab\tok\x1b[31m"), "tab\tok[31m")
        self.assertEqual(screen.clean_text("bidi\u202eevil"), "bidievil")
        self.assertEqual(screen.parse_line('type "a\rb"')["text"], "ab")

    def test_type_text_tool_strips(self):
        link = FakeLink()
        with with_link(link):
            tools.set_sentence("schreib das")
            asyncio.run(tools.t_type_text.handler({"text": "eins\rzwei\u2028drei"}))
            self.assertEqual(link.typed[0][0], "einszweidrei")


class UrlGuard(unittest.TestCase):
    def setUp(self):
        table = {"example.com": ["93.184.215.14"], "de.wikipedia.org": ["185.15.59.224"],
                 "evil.example": ["127.0.0.1"], "rebind.example": ["8.8.8.8", "10.0.0.5"],
                 "cgnat.example": ["100.64.1.2"], "v6.example": ["fd00::1"]}
        self.old = urlguard.RESOLVE["fn"]
        urlguard.RESOLVE["fn"] = lambda host, timeout=2.0: table.get(host, [])

    def tearDown(self):
        urlguard.RESOLVE["fn"] = self.old

    def test_cases(self):
        internal = ["http://127.0.0.1/", "http://0177.0.0.1/", "http://0x7f.0.0.1/", "http://127.1/",
                    "http://2130706433/", "http://0x7f000001/", "http://127.0.0.1\\@evil.com/",
                    "http://user@example.com/", "http://[::1]/", "http://[::ffff:127.0.0.1]/",
                    "http://[fd00::1]/", "http://[fe80::1]/", "http://169.254.169.254/latest",
                    "http://10.1.2.3/", "http://evil.example/", "http://rebind.example/", "http://cgnat.example/",
                    "http://v6.example/", "http://unknown-name.example/", "http://intranet/", "file:///etc/passwd",
                    "http://exa mple.com/", "http://printer.local/", "http://127.0.0.01/", "ftp://example.com/"]
        public = ["https://example.com/page", "https://de.wikipedia.org/wiki/Paris", "https://8.8.8.8/",
                  "https://example.com:443/x?y=1"]
        for url in internal:
            self.assertTrue(urlguard.is_internal_url(url), url)
        for url in public:
            self.assertFalse(urlguard.is_internal_url(url), url)

    def test_hex_looking_names_are_names(self):
        table = {"cafe.de": ["81.169.145.66"], "face.be": ["1.1.1.1"]}
        urlguard.RESOLVE["fn"] = lambda host, timeout=2.0: table.get(host, [])
        self.assertFalse(urlguard.is_internal_url("https://cafe.de/"))
        self.assertFalse(urlguard.is_internal_url("https://face.be/"))

    def test_payment_and_mailto(self):
        for url in ["https://www.paypal.com/checkoutnow", "https://shop.example/checkout/step1",
                    "https://checkout.stripe.com/c/pay", "https://shop.example/kasse", "https://x.example/pay/123",
                    "https://shop.example/billing"]:
            self.assertTrue(urlguard.is_payment_url(url), url)
        for url in ["https://example.com/", "https://shop.example/cart", "https://payload.example/x"]:
            self.assertFalse(urlguard.is_payment_url(url), url)
        self.assertTrue(urlguard.mailto_ok("mailto:friend@example.com"))
        for url in ["mailto:a@example.com?body=secret", "mailto:a@example.com?cc=b@example.com",
                    "mailto:a@example.com,b@example.com", "mailto:a@example.com?subject=x"]:
            self.assertFalse(urlguard.mailto_ok(url), url)

    def test_open_refuses(self):
        for target in ["http://127.0.0.1:8080/admin", "http://192.168.1.1", "192.168.1.1",
                       "https://www.paypal.com/checkoutnow", "mailto:a@example.com?body=hi"]:
            url = target if "://" in target or target.startswith("mailto:") else "https://" + target
            self.assertIsNotNone(screen.web_refusal(url), target)
        self.assertIsNone(screen.web_refusal("https://example.com/"))
        with self.assertRaises(screen.ScreenError):
            screen.run_lines('open "http://127.0.0.1:8790/hub"', "")

    def test_never_open_apps(self):
        for name in ["Terminal", "Shortcuts", "Kurzbefehle", "Script Editor", "Automator", "iTerm"]:
            self.assertIn(name.lower(), screen._APP_NEVER)
            found = screen.find_target(name)
            self.assertTrue(found is None or found[0] != "app", name)


class Blocklist(unittest.TestCase):
    def test_domains_and_words(self):
        sites = ["x.com", "badbank.example", "ab", "chase"]
        self.assertEqual(screen.site_entries(sites), [("domain", "x.com"), ("domain", "badbank.example"),
                                                       ("word", "chase")])
        self.assertIsNotNone(screen.blocked("open https://x.com/home", sites))
        self.assertIsNotNone(screen.blocked("open https://www.x.com/", sites))
        self.assertIsNone(screen.blocked("open https://box.com/", sites))
        self.assertIsNotNone(screen.blocked("online.badbank.example/login", sites))
        self.assertIsNone(screen.blocked("mybadbank.example", sites))


class ScreenshotPath(unittest.TestCase):
    def test_only_own_files(self):
        config.SHOTS.mkdir(parents=True, exist_ok=True)
        good = config.SHOTS / "screen-123456000001.jpg"
        good.write_bytes(b"\xff\xd8jpeg")
        outside = Path(tempfile.mkdtemp()) / "screen-1.jpg"
        outside.write_bytes(b"secret")
        self.assertEqual(screen.shot_path(str(good)), good.resolve())
        self.assertIsNone(screen.shot_path(str(outside)))
        self.assertIsNone(screen.shot_path(str(config.SHOTS / "../screenshots/notes.txt")))
        self.assertIsNone(screen.shot_path(str(config.SHOTS / "screen-x.jpg")))

        class ShotLink(FakeLink):
            def __init__(self, path):
                super().__init__()
                self.path = path

            def screenshot(self, max_edge=1280, quality=0.7, timeout=6.0):
                import json
                return True, json.dumps({"path": str(self.path), "w": 10, "h": 10})
        with with_link(ShotLink(outside)):
            with self.assertRaises(screen.ScreenError):
                screen.look()
        self.assertTrue(outside.exists())                          # never deleted
        with with_link(ShotLink(good)):
            b64, info = screen.look()
            self.assertTrue(b64)
        self.assertFalse(good.exists())                            # read once, then deleted

    def test_sweep(self):
        config.SHOTS.mkdir(parents=True, exist_ok=True)
        old = config.SHOTS / "screen-999000000001.jpg"
        old.write_bytes(b"x")
        os.utime(old, (time.time() - 120, time.time() - 120))
        screen._sweep_shots()
        self.assertFalse(old.exists())


class Isolation(unittest.TestCase):
    def test_options(self):
        assistant, hands = brain_main._options()
        self.assertEqual(assistant.tools, ["WebSearch", "WebFetch"])
        self.assertEqual(assistant.allowed_tools, ["WebSearch"] + tools.TOOL_NAMES)
        self.assertEqual(hands.tools, [])
        self.assertEqual(hands.allowed_tools, tools.TOOL_NAMES)
        self.assertEqual(tools.TOOL_NAMES, ["mcp__mac__screenshot", "mcp__mac__act", "mcp__mac__draw",
                                            "mcp__mac__stop", "mcp__mac__type_text", "mcp__mac__press_keys"])
        for opt in (assistant, hands):
            self.assertEqual(opt.setting_sources, [])
            self.assertEqual(opt.env["APP_TOKEN"], "")
            if os.environ.get("APP_KEEP_CLAUDE_CONFIG") != "1":
                self.assertEqual(opt.env["CLAUDE_CONFIG_DIR"], str(config.CLAUDE_DIR))
                self.assertEqual(stat.S_IMODE(config.CLAUDE_DIR.stat().st_mode), 0o700)

    def test_transcripts_cleaned(self):
        folder = config.CLAUDE_DIR / "projects" / "x"
        folder.mkdir(parents=True, exist_ok=True)
        old, new = folder / "old.jsonl", folder / "new.jsonl"
        old.write_text("{}")
        new.write_text("{}")
        os.utime(old, (time.time() - 3 * 86400, time.time() - 3 * 86400))
        brain_main._clean_transcripts()
        self.assertFalse(old.exists())
        self.assertTrue(new.exists())

    def test_child_env_has_no_secrets(self):
        os.environ.update(ANTHROPIC_API_KEY="sk-test", APP_TOKEN="tok", AWS_SECRET_ACCESS_KEY="a", GITHUB_TOKEN="g")
        try:
            env = config.child_env()
            for k in ("ANTHROPIC_API_KEY", "APP_TOKEN", "AWS_SECRET_ACCESS_KEY", "GITHUB_TOKEN"):
                self.assertNotIn(k, env)
            self.assertIn("PATH", env)
        finally:
            for k in ("ANTHROPIC_API_KEY", "AWS_SECRET_ACCESS_KEY", "GITHUB_TOKEN"):
                os.environ.pop(k, None)

    def test_cache_dirs_private(self):
        d = config.cache_dir("permtest")
        self.assertEqual(stat.S_IMODE(d.stat().st_mode), 0o700)


class ServerLimits(unittest.TestCase):
    def test_timeout_and_cap(self):
        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
        s.close()
        old_timeout, old_cap = control_server.SOCKET_TIMEOUT, control_server.MAX_HANDLERS
        control_server.SOCKET_TIMEOUT, control_server.MAX_HANDLERS = 1, 3
        server = control_server.start(port, "tok", lambda path, q: {"ok": True})
        try:
            idle = [socket.create_connection(("127.0.0.1", port)) for _ in range(3)]   # hold all slots
            time.sleep(0.2)
            extra = socket.create_connection(("127.0.0.1", port))
            extra.sendall(b"GET /hub HTTP/1.1\r\nHost: 127.0.0.1:%d\r\nX-App-Token: tok\r\n\r\n" % port)
            extra.settimeout(3)
            try:
                got = extra.recv(100)
            except ConnectionResetError:
                got = b""
            self.assertEqual(got, b"")                               # dropped: no free slot
            extra.close()
            time.sleep(1.6)                                          # idle connections time out -> slots free
            req = urllib.request.Request(f"http://127.0.0.1:{port}/hub", headers={"X-App-Token": "tok"})
            with urllib.request.urlopen(req, timeout=3) as r:
                self.assertEqual(r.status, 200)
            for c in idle:
                c.close()
        finally:
            server.shutdown()
            server.server_close()
            control_server.SOCKET_TIMEOUT, control_server.MAX_HANDLERS = old_timeout, old_cap


if __name__ == "__main__":
    unittest.main()
