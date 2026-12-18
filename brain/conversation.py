"""The live conversation.

* While awake the assistant ALWAYS listens – also while it thinks, works or speaks.
* If the user talks in between, the voice pauses at once; then the sentence decides:
  "stop" -> everything off · "yes/mhm" -> continue · an addition while it only thought -> included ·
  otherwise -> cancel the old task, do the new one (Claude learns what it was interrupted at).
* Hotkey while busy = stop everything and sleep; Esc twice (from the app) = stop, stay awake.
* Claude's answer is spoken sentence by sentence while Claude is still writing.
* Screen sentences first go to the fast "hands" (own Claude connection with a fresh screenshot); if it is not a
  screen task they answer HANDOFF and the assistant answers.
"""

import asyncio
import os
import re
import subprocess
import time
import traceback

from claude_agent_sdk import AssistantMessage, ResultMessage, StreamEvent, TextBlock, ToolUseBlock

from . import config, i18n, prompts, screen, state, talk, timeinfo, tools, voice
from .ear import EarError, LiveEar

TINK = "/System/Library/Sounds/Tink.aiff"
POP = "/System/Library/Sounds/Pop.aiff"
IDLE_SLEEP = 12.0              # s of silence in a conversation -> back to sleep
HANDS_FRESH_AT = 60000         # tokens per screen task after which the hands start a fresh session
ASSISTANT_FRESH_AFTER = 15 * 60  # s asleep after which the assistant's history starts fresh (cache is cold)
ASSISTANT_FRESH_AT = 100000    # tokens of one question after which the assistant starts fresh

EAR = None                     # LiveEar
SESSION = None                 # Session
LOOP = None
LINK = None
_LAST_TOGGLE = {"t": 0.0, "before": False}    # hub (triple tap) undoes the first tap's toggle
_QUIET_WAKE_UNTIL = [0.0]
TEMPO = {"text": ""}

_AND_THEN = re.compile(r"^\s*(und|dann|danach|außerdem|ausserdem|zusätzlich|und dann|and|then|and then|also|plus)\b",
                       re.IGNORECASE)
_GOODBYE = re.compile(r"^(tschüss|tschuess|auf wiedersehen|gute nacht|bis später|goodbye|bye bye|good night|"
                      r"see you)\b", re.IGNORECASE)


def _sound(path, through_ear=False):
    if config.SILENT or not os.path.exists(path):
        return
    if through_ear and EAR is not None and EAR.mic_on and EAR.running:
        EAR.play(path)        # through the ear -> removed from the mic again
        return
    subprocess.Popen(["afplay", "-v", "0.6", path], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     env=config.child_env())


def _set_tempo(text):
    TEMPO["text"] = text


def _tokens(usage):
    if not usage:
        return None
    total = 0
    for field in ("input_tokens", "output_tokens", "cache_creation_input_tokens", "cache_read_input_tokens"):
        v = usage.get(field) if isinstance(usage, dict) else getattr(usage, field, None)
        if isinstance(v, (int, float)):
            total += int(v)
    return total or None


class ModelUnavailable(RuntimeError):
    pass


class Brain:
    """A lasting Claude connection that can be cancelled safely: after a cancel, a cleanup task fetches the rest of
    the old answer BEFORE the next question is asked (otherwise the next question would read that rest)."""

    def __init__(self, client, name):
        self.client = client
        self.name = name
        self.lock = asyncio.Lock()
        self.cleanup = None
        self.open = False
        self.size = 0
        self.questions = 0
        self.without_history = False    # fresh session -> next question gets the short conversation summary

    async def _drain(self):
        try:
            await self.client.interrupt()
        except Exception:
            pass
        seen = False
        try:
            async with asyncio.timeout(5):
                async for msg in self.client.receive_response():
                    if isinstance(msg, ResultMessage):
                        seen = True
                        break
        except Exception:
            pass
        if not seen:
            print(f"   [{self.name}] rest of the old answer did not arrive -> fresh connection")
            await self._reconnect()
        self.open = False

    async def _reconnect(self):
        try:
            await self.client.disconnect()
        except Exception:
            pass
        try:
            await self.client.connect()
        except Exception as e:
            print(f"   [{self.name}] reconnect failed: {e}")

    async def fresh(self, reason=""):
        """New session without the old history (faster once the history got big). Only when idle."""
        if self.client is None:
            return
        self.without_history = True
        async with self.lock:
            await self._ready()
            await self._reconnect()
            self.open = False
            self.size = 0
            self.without_history = True
            print(f"   [{self.name}] fresh session ({reason})")

    async def _ready(self):
        if self.cleanup is None and self.open:
            self.cleanup = asyncio.ensure_future(self._drain())
        if self.cleanup is not None:
            try:
                await asyncio.shield(self.cleanup)
            except asyncio.CancelledError:
                if not self.cleanup.done():
                    raise
            except Exception:
                pass
            self.cleanup = None

    async def ask(self, prompt, image=None, on_text=None, on_block_end=None, on_tool=None):
        """Returns (text, usage, tool_ran). on_text(piece) gets the text word by word."""
        if self.client is None:
            raise ModelUnavailable()
        async with self.lock:
            await self._ready()
            self.open = True
            self.questions += 1
            text, usage, tool_ran = "", None, False

            async def with_image():
                yield {"type": "user", "parent_tool_use_id": None, "message": {"role": "user", "content": [
                    {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": image}},
                    {"type": "text", "text": prompt}]}}

            try:
                await self.client.query(with_image() if image else prompt)
                async for msg in self.client.receive_response():
                    if isinstance(msg, StreamEvent):
                        if msg.parent_tool_use_id:
                            continue
                        ev = msg.event or {}
                        if ev.get("type") == "content_block_delta":
                            d = ev.get("delta") or {}
                            if d.get("type") == "text_delta" and on_text:
                                on_text(d.get("text", ""))
                        elif ev.get("type") == "content_block_stop" and on_block_end:
                            on_block_end()
                    elif isinstance(msg, AssistantMessage):
                        for b in msg.content:
                            if isinstance(b, ToolUseBlock):
                                tool_ran = True
                                if on_tool:
                                    on_tool(b)
                            elif isinstance(b, TextBlock):
                                if text and not text[-1].isspace():
                                    text += " "
                                text += b.text
                    elif isinstance(msg, ResultMessage):
                        usage = getattr(msg, "usage", None)
                        self.size = _tokens(usage) or 0
                        break
                self.open = False
            except asyncio.CancelledError:
                # cancelled: interrupting Claude + fetching the rest runs in the background; the next question
                # waits for it. So the cancel is instant for the user.
                self.cleanup = asyncio.ensure_future(self._drain())
                raise
        return text.strip(), usage, tool_ran


class Session:
    """What the assistant is doing right now. Lives in the asyncio loop; busy() may be read from other threads."""

    def __init__(self, brain, hands, loop):
        self.brain = brain
        self.hands = hands
        self.loop = loop
        self.q = asyncio.Queue()
        self.job = None
        self.job_text = ""
        self.job_start = 0.0
        self.acted = False            # a tool ran (screen …) -> not "only thought" any more
        self.confirmed = False        # task already confirmed (instant confirmation), the model only finishes
        self.utterance = None         # what the assistant is saying (voice.Utterance)
        self.paused = False
        self.paused_since = 0.0
        self.status_before = None
        self.end_time = time.monotonic()
        self.last_instant = None      # (time, sentence, result) – context for Claude

    # --- state ---
    def job_running(self):
        return self.job is not None and not self.job.done()

    def busy(self):
        sp = voice.SPEAKER
        return self.job_running() or (sp is not None and sp.busy)

    def only_thought(self):
        return self.job_running() and not self.acted and (self.utterance is None or not self.utterance.spoken)

    def wake(self):
        """From another thread: let the listener run a round at once (e.g. after the hotkey)."""
        self.loop.call_soon_threadsafe(self.q.put_nowait, {"event": "_wake"})

    # --- interventions ---
    def pause(self):
        """The user starts talking while the assistant speaks -> pause the voice (not drop)."""
        if EAR is not None and EAR.playing and not self.paused and self.job_running():
            EAR.pause()
            self.paused = True
            self.paused_since = time.monotonic()
        if self.status_before is None and (self.job_running() or self.paused):
            self.status_before = state.get_status()
            state.set_status(state.LISTENING)

    def resume(self):
        """False alarm or only "mhm" -> continue speaking/working as before."""
        if self.paused and EAR is not None:
            EAR.resume()
        self.paused = False
        if self.status_before is not None:
            if self.job_running():
                state.set_status(self.status_before)
            self.status_before = None

    def cancel(self, stop_hands=True):
        """End the current work + voice at once (stays awake)."""
        voice.stop()
        if self.utterance is not None:
            self.utterance.cancel()
        self.paused = False
        self.status_before = None
        was_acting = self.acted or state.get_status() == state.WORKING
        if self.job_running():
            self.job.cancel()
        if stop_hands and was_acting:
            screen.stop()
        self.job_text = ""
        self.end_time = time.monotonic()

    def emergency_stop(self, reason="key"):
        print(f"[stop] {reason} -> everything stopped")
        self.cancel()
        screen.stop()
        state.set_text(assistant=i18n.t("stopped"))
        if state.is_active():
            state.set_status(state.LISTENING)

    def all_off(self, reason="hotkey"):
        """Hotkey while awake: stop work and voice, sleep (mic closed, glow/caption/drawings off)."""
        if self.busy() or self.paused:
            print(f"[stop] {reason} -> everything stopped")
            self.cancel(stop_hands=False)
        screen.stop()
        self.q.put_nowait({"event": "_wake"})

    # --- tasks ---
    def say(self, text):
        self._go(f"(message) {text[:60]}", lambda: speak(self, text), acted=True)

    def start(self, said, context=None):
        self._go(said, lambda: handle(self, said, context or {}))

    def _go(self, text, task, acted=False):
        self.job_text = text
        self.job_start = time.monotonic()
        self.acted = acted
        self.confirmed = False
        self.utterance = None
        self.status_before = None
        self.paused = False
        self.job = asyncio.create_task(self._wrap(text, task))

    async def _wrap(self, text, task):
        me = asyncio.current_task()
        try:
            await task()
        except asyncio.CancelledError:
            print(f"   [cancelled] {text[:60]!r}")
        except Exception as e:
            traceback.print_exc()
            if self.utterance is not None:
                self.utterance.cancel()
            if self.job is me:
                try:
                    await speak(self, i18n.t("problem", error=e))
                except BaseException:
                    pass
        finally:
            if self.job is me:
                self.end_time = time.monotonic()
                self.status_before = None
                self.paused = False
                state.set_status(state.LISTENING if state.is_active() else state.SLEEPING)


async def wait_utterance(session, u):
    try:
        while not u.done.is_set():
            await asyncio.sleep(0.03)
    except asyncio.CancelledError:
        u.cancel()
        voice.stop()
        raise


async def speak(session, text):
    """Say a whole text (cancellable), caption + status included."""
    if not text:
        return
    print(f"\n[{config.APP_NAME}]: {text}\n")
    state.set_text(assistant=text)
    state.history_add("assistant", text)
    state.set_status(state.SPEAKING)
    u = voice.speaker().utterance()
    session.utterance = u
    for s in voice.split_sentences(text):
        u.say(s)
    u.end()
    await wait_utterance(session, u)


def _summary(entries):
    return "\n".join(f"{'User' if e['who'] == 'user' else 'Assistant'}: {e['text'][:300]}" for e in entries)


async def handle(session, said, context):
    """One request from the user (runs as its own cancellable task)."""
    print(f"[you]: {said}")
    # Consent comes only from THIS sentence (never carried over from an interrupted one), and any tool work that
    # still runs for the previous sentence stops at its next step.
    tools.set_sentence(said)
    state.set_text(you=said, assistant="")
    state.history_add("user", said)
    if _GOODBYE.match(said.strip()) and len(said.split()) <= 4:
        await speak(session, i18n.t("bye"))
        state.set_active(False)
        return

    clock = timeinfo.answer(said)
    if clock:
        await speak(session, clock)
        return

    if screen.find_instant(said):
        state.set_status(state.WORKING)
        t0 = time.monotonic()
        result = await asyncio.to_thread(screen.instant_command, said)
        if result:
            session.acted = True
            session.last_instant = (time.monotonic(), said, result)
            _set_tempo(f"instant ({time.monotonic() - t0:.1f} s)")
            state.set_text(assistant=result)
            if result not in screen.instant_successes():
                await speak(session, result)
            else:
                state.history_add("assistant", result)
            return

    t0 = time.monotonic()
    quick = await asyncio.to_thread(screen.quick_open, said)
    if quick:
        session.acted = True
        session.last_instant = (time.monotonic(), said, quick)
        _set_tempo(f"opened after {time.monotonic() - t0:.1f} s")
        await speak(session, quick)
        return

    # ---- thinking (Claude); the answer is spoken sentence by sentence while Claude still writes ----
    state.set_status(state.THINKING)
    extras = []
    if context.get("both"):
        extras.append(f"[System: The user interrupted you while you were working on “{context['interrupted']}” "
                      "and continued with “and/then …”: they want BOTH. Finish the interrupted task (only if it is "
                      "not done yet), then do the new one.]")
    elif context.get("interrupted"):
        extras.append(f"[System: The user just interrupted you while you were working on “{context['interrupted']}”. "
                      "If the new sentence adds to or corrects it, consider both; otherwise only do the new one. Do "
                      "not repeat what you already said.]")
    if session.last_instant and time.monotonic() - session.last_instant[0] < 60:
        extras.append(f"[System: Just done without you: “{session.last_instant[1]}” -> {session.last_instant[2]}]")
    extras.append(timeinfo.hint())

    image, image_info = None, {}
    at_screen = screen.hands_allowed() and screen.is_screen_sentence(said)
    if at_screen and session.hands.client is not None:
        try:
            image, image_info = await asyncio.to_thread(screen.look)
        except Exception as e:
            print(f"[screen] no screenshot: {e}")
            image = None
    hands_without_image = at_screen and not image and bool(screen.TYPE_SENTENCE.search(said))

    t0 = time.monotonic()
    try:
        if (image or hands_without_image) and session.hands.client is not None:
            h_extras = list(extras)
            if tools.LAST_TYPED["text"] and time.monotonic() - tools.LAST_TYPED["t"] < 600:
                typed = tools.LAST_TYPED["text"]
                h_extras.insert(0, f"[System: Last typed with type_text: “{typed[:300]}” ({len(typed)} characters).]")
            if session.hands.without_history:
                session.hands.without_history = False
                before = [e for e in state.get_history(7)[:-1] if time.time() - e["t"] < 30 * 60]
                if before:
                    h_extras.insert(0, "[System: New session. The conversation so far (short):\n"
                                       + _summary(before) + "]")
            shot = (f"The image above is the user's screen right now ({screen.info_text(image_info)})."
                    if image else "No image (the screenshot failed just now).")
            h_prompt = (f"{said}\n\n[System: {shot} After act you automatically get the new screenshot. If this is "
                        "not a screen task, ignore the image.]\n\n" + "\n".join(h_extras))

            def on_tool(_b):
                session.acted = True
            confirmed = {"sentence": None, "utterance": None, "runs": 0}

            def confirm(sentence):
                if confirmed["sentence"] is not None:
                    return
                confirmed.update(sentence=sentence, runs=tools.TOOL_RUNS["n"])
                session.confirmed = True
                print(f"\n[{config.APP_NAME}]: {sentence}   (instant, without the last model round)\n")
                state.set_text(assistant=sentence)
                state.history_add("assistant", sentence)
                state.set_status(state.SPEAKING)
                u = voice.speaker().utterance()
                session.utterance = u
                u.say(sentence)
                u.end()
                confirmed["utterance"] = u
                _set_tempo(f"screen task {time.monotonic() - t0:.1f} s")

                async def listen_after():
                    # said – the model still writes invisibly -> glow already back to "listening"
                    while not u.done.is_set():
                        await asyncio.sleep(0.05)
                    if session.confirmed and session.job_running() and state.get_status() == state.SPEAKING:
                        state.set_status(state.LISTENING if state.is_active() else state.SLEEPING)
                asyncio.ensure_future(listen_after())
            tools.CONFIRMER["fn"] = confirm
            try:
                answer, usage, tool_ran = await session.hands.ask(h_prompt, image=image, on_tool=on_tool)
            finally:
                tools.CONFIRMER["fn"] = None
            handoff = answer.strip().strip(".").upper() == prompts.HANDOFF
            if confirmed["sentence"] is not None:
                more_after = tools.TOOL_RUNS["n"] > confirmed["runs"]
                await wait_utterance(session, confirmed["utterance"])
                if more_after and answer and not handoff:
                    await speak(session, answer)       # multi-step task: still say the end
                return
            if not handoff:
                if not answer and tool_ran:
                    answer = i18n.t("done")
                _set_tempo(f"screen task {time.monotonic() - t0:.1f} s")
                await speak(session, answer)
                return

        # the assistant thinks – word by word -> sentence by sentence into the voice
        u = voice.speaker().utterance()
        session.utterance = u
        said_so_far = []

        def sentence(s):
            if not said_so_far:
                state.set_status(state.SPEAKING)
                print(f"   [first sentence after {time.monotonic() - t0:.2f} s]")
                _set_tempo(f"first sentence after {time.monotonic() - t0:.1f} s")
            said_so_far.append(s)
            u.say(s)
            state.set_text(assistant=" ".join(said_so_far)[-4000:])

        def on_tool(_b):
            session.acted = True
        stream = talk.SentenceStream(sentence)
        if session.brain.without_history:
            session.brain.without_history = False
            before = [e for e in state.get_history(9)[:-1] if time.time() - e["t"] < 30 * 60]
            if before:
                extras.insert(0, "[System: New session. The conversation so far (short):\n" + _summary(before) + "]")
        try:
            answer, usage, tool_ran = await session.brain.ask(
                f"{said}\n\n" + "\n".join(extras), on_text=stream.add, on_block_end=stream.block_end, on_tool=on_tool)
        except ModelUnavailable:
            u.cancel()
            await speak(session, i18n.t("no_model"))
            return
        except BaseException:
            u.cancel()
            raise
        stream.end()
        if not stream.all.strip() and answer:
            for s in voice.split_sentences(answer):      # nothing came word by word -> say the whole text
                sentence(s)
        if not said_so_far and tool_ran:
            sentence(i18n.t("done"))
        u.end()
        print(f"\n[{config.APP_NAME}]: {' '.join(said_so_far) or answer}\n")
        state.history_add("assistant", " ".join(said_so_far) or answer)
        await wait_utterance(session, u)
    except ModelUnavailable:
        await speak(session, i18n.t("no_model"))


def _question_open(session):
    """The assistant's last sentence was a question -> "yes"/"okay" is an answer, not a mere "mhm"."""
    spoken = session.utterance.spoken if session.utterance is not None else []
    return bool(spoken) and spoken[-1].rstrip().endswith("?")


async def on_thought(session, text):
    """The user finished saying something. Decide what happens with it."""
    text = state.strip_address(text)
    if talk.is_stop(text):
        if session.busy() or session.paused:
            session.emergency_stop(f"“{text}”")
        else:
            print(f"   [stop] {text!r} (nothing to stop)")
        return
    if session.job_running() or session.paused:
        if talk.is_backchannel(text) and not _question_open(session):
            print(f"   [backchannel] {text!r} -> continue")
            session.resume()
            return
        if session.confirmed:
            print(f"   [new] {session.job_text[:40]!r} was already done -> {text!r}")
            session.cancel(stop_hands=False)
            session.start(text)
            return
        if session.only_thought() and session.job_text and time.monotonic() - session.job_start < 30:
            joined = f"{session.job_text} {text}"
            print(f"   [continuation] Claude had said nothing yet -> again with: {joined!r}")
            session.cancel(stop_hands=False)
            session.start(joined)
            return
        old = session.job_text
        print(f"   [interrupted] {old[:50]!r} -> {text!r}")
        session.cancel()
        context = {"interrupted": old} if old and not old.startswith("(message)") else {}
        if context and _AND_THEN.match(text):
            context["both"] = True
        session.start(text, context)
        return
    session.start(text)


# ---------------------------------------------------------------------------
# Listening
# ---------------------------------------------------------------------------
def _start_ear(receive):
    global EAR
    try:
        e = LiveEar()
    except EarError as err:
        print(f"[ear] not available: {err}")
        EAR = None
        voice.EAR = None
        return None
    e.receiver(receive)
    EAR = e
    voice.EAR = e
    print(f"[ear] live: mic + recognition + voice (echo cancellation {'on' if e.aec else 'OFF'})")
    return e


async def listen_loop(brain_client, hands_client, loop):
    """Listens all the time while awake. Returns only when cancelled."""
    global SESSION, LOOP
    session = Session(Brain(brain_client, "assistant"), Brain(hands_client, "hands"), loop)
    SESSION = session
    LOOP = loop

    def receive(ev):
        loop.call_soon_threadsafe(session.q.put_nowait, ev)

    if EAR is None:
        await asyncio.to_thread(_start_ear, receive)
    elif EAR is not None:
        EAR.receiver(receive)
    collector = talk.Collector(sentence_open=talk.sentence_open, complete_now=screen.is_complete_command)
    now = time.monotonic()
    z = {"mic_wanted": False, "mic_on_since": 0.0, "last_activity": now, "asleep_since": now,
         "last_round": 0.0, "seg_time": 0.0, "receive": receive, "ear_retry": now}
    while True:
        try:
            await listen_round(session, collector, z)
        except (SystemExit, asyncio.CancelledError):
            raise
        except Exception:
            traceback.print_exc()        # never lose the whole loop
            await asyncio.sleep(0.3)


def live_text(collector_text, clear=True):
    clean = state.strip_address(collector_text)
    state.set_text(you=clean if len(clean) <= 160 else "…" + clean[-160:], assistant="" if clear else None)


async def listen_round(session, collector, z):
    global EAR
    now = time.monotonic()
    active = state.is_active()
    ear = EAR

    # ---- the mic follows on/off ----
    if active != z["mic_wanted"]:
        z["mic_wanted"] = active
        collector.discard()
        if active:
            ok = ear is not None and await asyncio.to_thread(ear.mic, True)
            if ok:
                z["mic_on_since"] = z["last_activity"] = time.monotonic()
                if voice.SPEAKER is not None:
                    voice.SPEAKER.warm_up()
                if time.monotonic() > _QUIET_WAKE_UNTIL[0]:
                    _sound(TINK, through_ear=True)
                if not session.busy():
                    state.set_status(state.LISTENING)
                print("... listening ...")
            elif ear is None:
                z["last_activity"] = time.monotonic()      # no ear: awake for typed requests only
                if not session.busy():
                    state.set_status(state.LISTENING)
            else:
                print("[ear] mic did not start -> sleeping")
                state.set_active(False)
                z["mic_wanted"] = False
        else:
            if session.busy():
                session.cancel()
            if ear is not None:
                await asyncio.to_thread(ear.mic, False)
            state.set_status(state.SLEEPING)
            state.set_text(you="", assistant="")
            z["asleep_since"] = time.monotonic()
            print("... sleeping ...")
    elif ear is not None and z["mic_wanted"] and not ear.mic_on and now - z["mic_on_since"] > 1.5:
        print("[ear] mic is off (device gone?) -> sleeping")
        state.set_active(False)
    elif ear is not None and not z["mic_wanted"] and ear.mic_on:
        await asyncio.to_thread(ear.mic, False)       # came on late -> off again

    # ---- next event from the ear (or wait a little) ----
    try:
        wait = 0.05 if collector.active or session.paused else (0.2 if z["mic_wanted"] or session.busy() else 1.0)
        ev = await asyncio.wait_for(session.q.get(), wait)
    except (asyncio.TimeoutError, TimeoutError):
        ev = None
    now = time.monotonic()
    kind = ev.get("event") if ev else None
    awake = z["mic_wanted"] and state.is_active()
    if kind in ("speech_start", "speech_sure", "partial", "segment") and not awake:
        kind = None              # leftovers that arrived while falling asleep
    sp = voice.SPEAKER
    since = sp.since_spoken() if sp is not None else 1e9
    recent = (lambda sec: sp.recently_spoken(sec)) if sp is not None else (lambda sec: [])
    playing = ear is not None and ear.playing
    if ear is not None and ear.aec:
        # Apple removes our own voice -> only check while really playing, and only from 3 words
        echo_possible, echo_min, echo_window = (playing or session.paused or since < 1.0), 3, 20
    else:
        echo_possible, echo_min, echo_window = (playing or session.paused or since < 2.5), 2, 60

    if kind == "speech_start":
        collector.speech_start()
        z["last_activity"] = now
        if sp is not None:
            sp.warm_up()
    elif kind == "speech_sure":
        z["last_activity"] = now
        session.pause()
    elif kind == "partial":
        text = ev.get("text", "")
        if not (echo_possible and talk.is_echo(text, recent(echo_window), echo_min)):
            live_text(collector.live(text), clear=not session.busy())
    elif kind == "segment":
        z["last_activity"] = now
        text = (ev.get("text") or "").strip()
        reason = ""
        if text and talk.is_hallucination(text):
            reason = "noise word"
        elif text and echo_possible and talk.is_echo(text, recent(echo_window), echo_min):
            reason = "own echo"
        print(f"   [ear] {text!r}{' -> dropped (' + reason + ')' if reason else ''} "
              f"(finalize {float(ev.get('finalize', 0) or 0):.2f} s, speech {float(ev.get('duration', 0) or 0):.1f} s)")
        if reason:
            text = ""
        z["seg_time"] = now
        thought = collector.segment(text, now)
        if not text and not collector.active and (session.paused or session.status_before is not None):
            session.resume()      # only noise/echo -> just continue
        if thought:
            await on_thought(session, thought)
    elif kind == "gone":
        print("[ear] ear process ended -> restarting it")
        EAR = None
        voice.EAR = None
        await asyncio.to_thread(_start_ear, z["receive"])
        z["mic_wanted"] = False      # switched on again above if awake
        z["ear_retry"] = time.monotonic()
    elif kind == "error":
        print(f"[ear] error: {ev.get('text')}")
    elif kind == "info":
        print(f"[ear] {ev.get('text')}")
    elif kind == "_say":
        await on_thought(session, ev.get("text", ""))

    thought = collector.tick(time.monotonic())
    if thought:
        await on_thought(session, thought)

    now = time.monotonic()
    if session.paused and not collector.active and now - session.paused_since > 2.0:
        session.resume()      # false alarm without a segment (e.g. knocking) -> continue after 2 s

    # silence in the conversation -> sleep (counted from the end of the last work / word)
    if (active and z["mic_wanted"] and not session.busy() and not collector.active
            and now - max(z["last_activity"], session.end_time) > IDLE_SLEEP):
        print("... quiet -> sleeping ...")
        state.set_active(False)

    if now - z["last_round"] > 2.0:
        z["last_round"] = now
        calm = not session.busy() and not collector.active
        # the hands keep every screenshot in their history -> each task slower. Big -> fresh.
        if calm and session.hands.size > HANDS_FRESH_AT:
            session.hands.size = 0
            asyncio.ensure_future(session.hands.fresh("history got big"))
        if calm and session.brain.size > ASSISTANT_FRESH_AT:
            session.brain.size = 0
            asyncio.ensure_future(session.brain.fresh("history got big"))
        if not active and session.brain.questions > 0 and now - z["asleep_since"] > ASSISTANT_FRESH_AFTER:
            session.brain.questions = 0
            asyncio.ensure_future(session.brain.fresh("slept long"))
        if EAR is None and config.EAR and now - z["ear_retry"] > 30:
            z["ear_retry"] = now
            await asyncio.to_thread(_start_ear, z["receive"])
            z["mic_wanted"] = False


# ---------------------------------------------------------------------------
# Requests from the app (HTTP thread)
# ---------------------------------------------------------------------------
def toggle():
    """Hotkey: awake (or busy while asleep) -> stop everything and sleep; asleep -> wake up. Any thread."""
    before = state.is_active()
    _LAST_TOGGLE.update(t=time.monotonic(), before=before)
    session = SESSION
    if session is None:
        return state.set_active(not before)
    if before or session.busy():
        voice.stop()
        screen.cancel_work()          # running tool work stops at its next step, right now
        state.set_active(False)
        state.set_text(you="", assistant="")
        session.loop.call_soon_threadsafe(session.all_off, "hotkey")
        _sound(POP)
        return False
    state.set_active(True)
    session.wake()
    return True


def hub_data():
    return {"active": state.is_active(), "status": state.get_status(),
            "history": [{"nr": e["nr"], "who": e["who"], "text": e["text"]} for e in state.get_history(20)],
            "voice": config.setting("voice"), "hands": config.setting("hands"), "tempo": TEMPO["text"]}


def handle_request(path, query):
    """Runs in the HTTP thread. Returns JSON data (None = unknown path)."""
    value = lambda name: (query.get(name) or [""])[0]
    session = SESSION
    if path == "/toggle":
        now_active = toggle()
        return {"active": bool(now_active), "status": state.get_status()}
    if path == "/app/stop":
        voice.stop()
        screen.cancel_work()
        if session is not None:
            session.loop.call_soon_threadsafe(session.emergency_stop, "Esc Esc")
        return {"ok": True}
    if path == "/app/result":
        try:
            nr = int(value("id") or 0)
        except ValueError:
            return {"ok": False}
        if LINK is not None:
            LINK.result(nr, value("ok") == "1", value("text"))
        return {"ok": True}
    if path == "/hub":
        return hub_data()
    if path == "/hub/open":
        t = _LAST_TOGGLE
        if session is not None and time.monotonic() - t["t"] < 1.5 and state.is_active() != t["before"]:
            t["t"] = 0.0
            if t["before"]:
                _QUIET_WAKE_UNTIL[0] = time.monotonic() + 2.0
                state.set_active(True)
            else:
                state.set_active(False)
                state.set_text(you="", assistant="")
            session.wake()
            print(f"[hub] open -> back {'awake' if t['before'] else 'asleep'} as before")
        else:
            print("[hub] open")
        return hub_data()
    if path == "/hub/say":
        text = value("text").strip()[:2000]
        if text and session is not None:
            print(f"[hub] typed: {text!r}")
            session.loop.call_soon_threadsafe(session.q.put_nowait, {"event": "_say", "text": text})
        return hub_data()
    if path == "/hub/setting":
        name, on = value("name"), value("value") == "1"
        if name == "voice":
            config.save_setting("voice", on)
            if not on:
                voice.stop()
            print(f"[hub] voice {'on' if on else 'off (text only)'}")
        elif name == "hands":
            config.save_setting("hands", on)
            if not on:
                screen.stop()
            print(f"[hub] hands {'on' if on else 'off (no screen)'}")
        return hub_data()
    return None
