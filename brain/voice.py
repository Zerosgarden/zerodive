"""The assistant's voice: sentence by sentence while Claude is still writing.

* Online voice (edge-tts, free, no key): each sentence becomes an MP3 (up to 3 generated in parallel), played in
  order. Opening a connection costs ~1 s per sentence, so a few websocket connections are kept warm (_EdgeLine);
  on an open connection a sentence is ready after ~0.3 s.
* APP_VOICE=system (or when the online voice fails): the macOS voice via `say -o file.aiff`, offline.
* Playback goes through the ear while the mic is on (Apple then removes our own voice from the mic, so the user
  can talk while the assistant speaks); otherwise through `afplay`.
* APP_SILENT=1 (tests): nothing is generated or played; sentences only count as spoken.

Short frequent sentences ("Done.") are cached on disk after their first generation."""

import asyncio
import collections
import hashlib
import os
import queue
import re
import shutil
import subprocess
import tempfile
import threading
import time

from . import config

EAR = None          # ear.LiveEar, set by the conversation
_SENTENCE_END = re.compile(r"(?<=[.!?…])\s+(?=[A-ZÄÖÜ0-9„\"(])")

CACHE_MAX_CHARS = 60
CACHE_MAX_FILES = 400


def split_sentences(text, minimum=25):
    """Split an answer into sentences; very short pieces ("Okay.") are joined to the next one."""
    parts = [p.strip() for p in _SENTENCE_END.split((text or "").strip()) if p.strip()]
    sentences, buf = [], ""
    for p in parts:
        buf = (buf + " " + p).strip()
        if len(buf) >= minimum:
            sentences.append(buf)
            buf = ""
    if buf:
        if sentences and len(buf) < minimum:
            sentences[-1] += " " + buf
        else:
            sentences.append(buf)
    return sentences or [text]


def _cache_path(sentence):
    if not sentence or len(sentence) > CACHE_MAX_CHARS:
        return None
    key = hashlib.sha1(f"{config.VOICE}|{config.VOICE_RATE}|{sentence.strip()}".encode("utf-8")).hexdigest()
    ext = "aiff" if config.VOICE == "system" else "mp3"
    return os.path.join(config.cache_dir("voice"), f"{key}.{ext}")


def _remember(source, target):
    try:
        if os.path.getsize(source) < 500:
            return
        tmp = target + ".tmp"
        shutil.copyfile(source, tmp)
        os.replace(tmp, target)
        folder = os.path.dirname(target)
        files = [os.path.join(folder, f) for f in os.listdir(folder) if not f.endswith(".tmp")]
        if len(files) > CACHE_MAX_FILES:
            files.sort(key=os.path.getmtime)
            for old in files[:len(files) - CACHE_MAX_FILES]:
                os.remove(old)
    except Exception:
        pass


# ---------------------------------------------------------------------------
# macOS voice (offline)
# ---------------------------------------------------------------------------
_system_voice = {"name": None, "checked": False}


def system_voice_name():
    """Best installed macOS voice for the language (Premium/Enhanced first), or None for the default."""
    if _system_voice["checked"]:
        return _system_voice["name"]
    _system_voice["checked"] = True
    try:
        out = subprocess.run(["say", "-v", "?"], capture_output=True, text=True, timeout=5,
                             env=config.child_env()).stdout
    except Exception:
        return None
    want = config.LANG.replace("-", "_").lower()
    short = config.LANG_SHORT
    exact, same_lang = [], []
    for line in out.splitlines():
        m = re.match(r"^(.+?)\s+([a-z]{2,3}_[A-Za-z0-9]{2,4})\s+#", line)
        if not m:
            continue
        name, loc = m.group(1).strip(), m.group(2).lower()
        if loc == want:
            exact.append(name)
        elif loc.split("_")[0] == short:
            same_lang.append(name)
    for group in (exact, same_lang):
        if group:
            best = sorted(group, key=lambda n: (("premium" not in n.lower()) and ("enhanced" not in n.lower())
                                                 and ("erweitert" not in n.lower())))
            _system_voice["name"] = best[0]
            return best[0]
    return None


def system_say(sentence, path):
    """Sentence -> AIFF file with the macOS voice (silent: only writes the file)."""
    cmd = ["say", "-o", path]
    name = system_voice_name()
    if name:
        cmd += ["-v", name]
    subprocess.run(cmd + ["--", sentence], capture_output=True, timeout=30, check=True, env=config.child_env())
    return path


# ---------------------------------------------------------------------------
# Online voice: warm websocket connections (edge-tts 7.3.1 internals, pinned in requirements.txt)
# ---------------------------------------------------------------------------
class _EdgeLine:
    WARM = 2            # keep this many connected
    MAX = 3             # keep at most this many
    MAX_IDLE = 18.0     # s unused -> reconnect (the service closes idle connections after 20–60 s)

    def __init__(self):
        self._free = []       # [(ws, last_used)]
        self._building = 0
        self._session = None
        self.errors = 0

    async def _connect(self):
        import aiohttp
        from edge_tts import communicate as C
        from edge_tts.constants import SEC_MS_GEC_VERSION, WSS_HEADERS, WSS_URL
        from edge_tts.drm import DRM
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession(trust_env=True)
        ws = await self._session.ws_connect(
            f"{WSS_URL}&ConnectionId={C.connect_id()}&Sec-MS-GEC={DRM.generate_sec_ms_gec()}"
            f"&Sec-MS-GEC-Version={SEC_MS_GEC_VERSION}",
            compress=15, headers=DRM.headers_with_muid(WSS_HEADERS), ssl=C._SSL_CTX)
        try:
            await ws.send_str(
                f"X-Timestamp:{C.date_to_string()}\r\nContent-Type:application/json; charset=utf-8\r\n"
                "Path:speech.config\r\n\r\n"
                '{"context":{"synthesis":{"audio":{"metadataoptions":{"sentenceBoundaryEnabled":"true",'
                '"wordBoundaryEnabled":"false"},"outputFormat":"audio-24khz-48kbitrate-mono-mp3"}}}}\r\n')
        except BaseException:
            asyncio.ensure_future(self._close(ws))
            raise
        return ws

    @staticmethod
    async def _close(ws):
        try:
            await ws.close()
        except Exception:
            pass

    def _tidy(self):
        now = time.monotonic()
        good = []
        for ws, t in self._free:
            if not ws.closed and now - t < self.MAX_IDLE:
                good.append((ws, t))
            else:
                asyncio.ensure_future(self._close(ws))
        self._free = good

    async def warm_up(self):
        self._tidy()
        while len(self._free) + self._building < self.WARM:
            self._building += 1
            asyncio.ensure_future(self._build())

    async def _build(self):
        try:
            ws = await asyncio.wait_for(self._connect(), 6)
            self._free.append((ws, time.monotonic()))
        except Exception as e:
            self.errors += 1
            if self.errors <= 3:
                print(f"[voice] could not connect ({type(e).__name__}: {e})")
        finally:
            self._building -= 1

    async def _take(self):
        self._tidy()
        if self._free:
            return self._free.pop()[0]
        return await asyncio.wait_for(self._connect(), 6)

    def _give_back(self, ws):
        if len(self._free) < self.MAX and not ws.closed:
            self._free.append((ws, time.monotonic()))
        else:
            asyncio.ensure_future(self._close(ws))

    async def generate(self, sentence, path):
        """Sentence -> MP3 (24 kHz mono). Two attempts (a closed connection -> a fresh one)."""
        import aiohttp
        from xml.sax.saxutils import escape
        from edge_tts import communicate as C
        from edge_tts.data_classes import TTSConfig
        tc = TTSConfig(config.VOICE, config.VOICE_RATE, "+0%", "+0Hz", "SentenceBoundary")
        ssml = C.mkssml(tc, escape(C.remove_incompatible_characters(sentence)))
        last = None
        for _attempt in range(2):
            ws = await self._take()
            try:
                await ws.send_str(C.ssml_headers_plus_data(C.connect_id(), C.date_to_string(), ssml))
                data = bytearray()
                while True:
                    m = await asyncio.wait_for(ws.receive(), 8)
                    if m.type == aiohttp.WSMsgType.TEXT:
                        if "Path:turn.end" in m.data:
                            break
                    elif m.type == aiohttp.WSMsgType.BINARY:
                        if len(m.data) < 2:
                            continue
                        hl = int.from_bytes(m.data[:2], "big")
                        head = m.data[2:2 + hl]
                        if b"Path:audio" in head and b"audio/mpeg" in head:
                            data += m.data[2 + hl:]
                    else:
                        raise ConnectionError(f"connection closed ({m.type.name})")
                if len(data) < 200:
                    raise ValueError("no audio received")
                with open(path, "wb") as f:
                    f.write(data)
                self._give_back(ws)
                self.errors = 0
                return path
            except asyncio.CancelledError:
                asyncio.ensure_future(self._close(ws))
                raise
            except Exception as e:
                last = e
                await self._close(ws)
                for old, _t in self._free:          # the others are just as old -> probably closed too
                    asyncio.ensure_future(self._close(old))
                self._free = []
        raise last


# ---------------------------------------------------------------------------
# Utterances
# ---------------------------------------------------------------------------
class Utterance:
    """One thing the assistant says, filled sentence by sentence – also while Claude is still writing.
    say(s) appends, end() closes, cancel() drops the rest. `done` is set when everything was spoken/cancelled."""

    def __init__(self, gen=0):
        self.q = queue.Queue()
        self.done = threading.Event()
        self.cancelled = False
        self.spoken = []
        self.gen = gen

    def say(self, s):
        if s and s.strip() and not self.cancelled:
            self.q.put(s.strip())

    def end(self):
        self.q.put(None)

    def cancel(self):
        self.cancelled = True
        self.q.put(None)


class Speaker:
    def __init__(self):
        self._cmd = queue.Queue()
        self._idle = threading.Event()
        self._idle.set()
        self._state = threading.Lock()
        self._end_time = 0.0
        self._gen = 0                  # every stop() increments -> older utterances count as stopped
        self._current = None
        self._recent = collections.deque(maxlen=16)   # (time, sentence) for echo detection
        self._counter = 0
        self._afplay = None
        self._warm_time = 0.0
        self._loop = asyncio.new_event_loop()
        threading.Thread(target=self._loop.run_forever, daemon=True, name="voice-loop").start()
        self._line = _EdgeLine()
        threading.Thread(target=self._run, daemon=True, name="voice").start()

    # --- public ---
    @property
    def busy(self):
        return not self._idle.is_set()

    def warm_up(self):
        """Connect the online voice already (non-blocking, at most every 2 s)."""
        if config.SILENT or config.VOICE == "system" or time.monotonic() - self._warm_time < 2.0:
            return
        self._warm_time = time.monotonic()
        asyncio.run_coroutine_threadsafe(self._line.warm_up(), self._loop)

    def utterance(self):
        u = Utterance(self._gen)
        with self._state:
            self._idle.clear()
            self._cmd.put(u)
        return u

    def speak(self, text):
        u = self.utterance()
        for s in split_sentences(text):
            u.say(s)
        u.end()
        return u

    def stop(self):
        """Drop what is being said AND everything queued (any thread)."""
        self._gen += 1
        while True:
            try:
                u = self._cmd.get_nowait()
            except queue.Empty:
                break
            u.cancelled = True
            u.done.set()
        ear = EAR
        if ear is not None:
            ear.stop()
        p = self._afplay
        if p is not None and p.poll() is None:
            try:
                p.terminate()
            except Exception:
                pass
        with self._state:
            if self._current is None and self._cmd.empty():
                self._idle.set()

    def since_spoken(self):
        """Seconds since the assistant last finished speaking (0 while speaking)."""
        if self.busy:
            return 0.0
        return time.monotonic() - self._end_time if self._end_time else 1e9

    def recently_spoken(self, seconds=12.0):
        now = time.monotonic()
        return [s for t, s in list(self._recent) if now - t < seconds]

    def wait_idle(self, timeout=None):
        return self._idle.wait(timeout)

    def prewarm(self, sentences):
        """Generate frequent short sentences in the background (cache)."""
        if config.SILENT:
            return

        async def all_of_them():
            for s in sentences:
                target = _cache_path(s)
                if not target or os.path.exists(target):
                    continue
                tmp = target + ".new." + target.rsplit(".", 1)[-1]
                try:
                    await self._generate_file(s, tmp)
                    _remember(tmp, target)
                except Exception:
                    pass
                finally:
                    try:
                        os.remove(tmp)
                    except Exception:
                        pass
        asyncio.run_coroutine_threadsafe(all_of_them(), self._loop)

    # --- inside ---
    def _stopped(self, u):
        return u.cancelled or u.gen != self._gen

    def _run(self):
        while True:
            u = self._cmd.get()
            if self._stopped(u):
                u.done.set()
            else:
                self._idle.clear()
                self._current = u
                try:
                    asyncio.run_coroutine_threadsafe(self._play(u), self._loop).result()
                except Exception as e:
                    print(f"[voice] error: {e}")
                finally:
                    self._current = None
                    self._end_time = time.monotonic()
                    u.done.set()
            with self._state:
                if self._cmd.empty():
                    self._idle.set()

    async def _generate_file(self, sentence, path):
        if config.VOICE == "system":
            return await asyncio.to_thread(system_say, sentence, path)
        try:
            return await self._line.generate(sentence, path)
        except asyncio.CancelledError:
            raise
        except Exception as e:
            print(f"[voice] online voice failed ({type(e).__name__}) -> macOS voice")
            aiff = path.rsplit(".", 1)[0] + ".aiff"
            return await asyncio.to_thread(system_say, sentence, aiff)

    async def _play(self, u):
        self._counter += 1
        nr = self._counter
        limit = asyncio.Semaphore(3)
        jobs = []          # (sentence, task)
        files = []
        ear_ids = []
        source_closed = False
        i = 0

        async def generate(k, sentence):
            if not config.setting("voice") or config.SILENT:
                return None                       # text only
            cached = _cache_path(sentence)
            if cached and os.path.exists(cached):
                return cached
            ext = "aiff" if config.VOICE == "system" else "mp3"
            path = os.path.join(tempfile.gettempdir(), f"{config.APP_NAME.lower()}_tts_{os.getpid()}_{nr}_{k}.{ext}")
            async with limit:
                path = await self._generate_file(sentence, path)
            files.append(path)
            if cached and path.endswith(ext):
                _remember(path, cached)
            return path

        try:
            while not self._stopped(u):
                while not source_closed:
                    try:
                        s = u.q.get_nowait()
                    except queue.Empty:
                        break
                    if s is None:
                        source_closed = True
                        break
                    jobs.append((s, asyncio.create_task(generate(len(jobs), s))))
                if i >= len(jobs):
                    if source_closed:
                        break
                    await asyncio.sleep(0.01)
                    continue
                sentence, job = jobs[i]
                if not job.done():
                    await asyncio.sleep(0.01)
                    continue
                i += 1
                try:
                    path = job.result()
                except Exception as e:
                    print(f"[voice] could not speak {sentence[:40]!r}: {e}")
                    continue
                self._recent.append((time.monotonic(), sentence))
                u.spoken.append(sentence)
                if path is None:
                    await asyncio.sleep(0.02)      # text only: counts as said
                    continue
                ear = EAR
                if ear is not None and ear.mic_on and ear.running:
                    ear_ids.append(ear.play(path))  # queues seamlessly
                    continue
                self._afplay = await asyncio.to_thread(
                    lambda: subprocess.Popen(["afplay", path], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                             env=config.child_env()))
                while self._afplay.poll() is None:
                    if self._stopped(u):
                        self._afplay.terminate()
                        break
                    await asyncio.sleep(0.02)
            # through the ear: wait until everything was played
            while ear_ids and not self._stopped(u):
                ear = EAR
                if ear is None or not ear.running or all(ear.played(x) for x in ear_ids):
                    break
                await asyncio.sleep(0.02)
            if ear_ids and self._stopped(u) and EAR is not None:
                EAR.stop()
        finally:
            for _, job in jobs:
                job.cancel()
            await asyncio.gather(*(j for _, j in jobs), return_exceptions=True)
            for f in files:
                if not f.startswith(str(config.cache_dir("voice"))):
                    try:
                        os.remove(f)
                    except Exception:
                        pass


SPEAKER = None


def speaker():
    global SPEAKER
    if SPEAKER is None:
        SPEAKER = Speaker()
    return SPEAKER


def stop():
    if SPEAKER is not None:
        SPEAKER.stop()
    elif EAR is not None:
        EAR.stop()
