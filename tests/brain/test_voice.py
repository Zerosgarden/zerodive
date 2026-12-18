"""voice.py with a FAKE ear (never audible): the macOS voice writes files offline; the online voice is only tested
with RUN_NET_TESTS=1 (needs the internet)."""

import os
import shutil
import threading
import unittest

os.environ.setdefault("APP_NAME", "Testy")

from brain import config, voice  # noqa: E402


class FakeEar:
    mic_on = True
    running = True
    playing = False

    def __init__(self):
        self.files, self.done = [], set()

    def play(self, path):
        self.files.append((path, os.path.getsize(path)))
        pid = f"p{len(self.files)}"
        threading.Timer(0.03, lambda: self.done.add(pid)).start()
        return pid

    def played(self, pid):
        return pid in self.done

    def stop(self):
        pass


def speak_with(voice_id, text):
    old_voice, old_silent = config.VOICE, config.SILENT
    config.VOICE, config.SILENT = voice_id, False
    ear = FakeEar()
    voice.EAR = ear
    try:
        sp = voice.Speaker()
        u = sp.speak(text)
        ok = u.done.wait(40)
        return ok, u, ear, sp
    finally:
        config.VOICE, config.SILENT = old_voice, old_silent
        voice.EAR = None


class VoiceTests(unittest.TestCase):
    def test_split(self):
        self.assertEqual(voice.split_sentences("Okay. Das ist ein längerer Satz hier. Und noch einer, bitte schön."),
                         ["Okay. Das ist ein längerer Satz hier.", "Und noch einer, bitte schön."])

    @unittest.skipUnless(shutil.which("say"), "macOS voice not available")
    def test_system_voice_through_fake_ear(self):
        ok, u, ear, _ = speak_with("system", "This is a short offline test. And a second sentence follows here.")
        self.assertTrue(ok)
        self.assertEqual(len(u.spoken), 2)
        self.assertEqual(len(ear.files), 2)
        self.assertTrue(all(size > 1000 for _, size in ear.files))

    @unittest.skipUnless(shutil.which("say"), "macOS voice not available")
    def test_stop_drops_everything(self):
        old = config.VOICE, config.SILENT
        config.VOICE, config.SILENT = "system", False
        voice.EAR = FakeEar()
        try:
            sp = voice.Speaker()
            u1 = sp.utterance()
            u1.say("A first sentence that will be stopped right away.")
            u2 = sp.speak("This second one was queued and must be dropped too.")
            sp.stop()
            u1.end()
            self.assertTrue(u2.done.wait(5))
            self.assertTrue(u2.cancelled)
            self.assertTrue(sp.wait_idle(10))
        finally:
            config.VOICE, config.SILENT = old
            voice.EAR = None

    def test_silent_and_voice_off(self):
        old = config.SILENT
        config.SILENT = True
        try:
            sp = voice.Speaker()
            u = sp.speak("Nothing is generated in silent mode.")
            self.assertTrue(u.done.wait(5))
            self.assertEqual(u.spoken, ["Nothing is generated in silent mode."])
            self.assertLess(sp.since_spoken(), 5)
            self.assertIn("Nothing is generated in silent mode.", sp.recently_spoken())
        finally:
            config.SILENT = old

    @unittest.skipUnless(os.environ.get("RUN_NET_TESTS") == "1", "set RUN_NET_TESTS=1 for the online voice")
    def test_online_voice_through_fake_ear(self):
        ok, u, ear, _ = speak_with("de-DE-ConradNeural", "Hallo, das ist ein kurzer Test. Und hier kommt noch ein zweiter Satz.")
        self.assertTrue(ok)
        self.assertEqual(len(ear.files), 2)
        self.assertTrue(all(path.endswith(".mp3") and size > 1000 for path, size in ear.files))


if __name__ == "__main__":
    unittest.main()
