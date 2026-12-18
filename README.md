# Assistent

**A voice assistant for your Mac that listens, talks back, sees your screen and uses it for you.**
Tap the right ⌥ key and just talk. Interrupt it whenever you like. Ask it to click, type, scroll or show you where
something is, and it does it with your real mouse and keyboard while a soft orange glow shows what it is doing.

> Open source (MIT) · macOS 26 on Apple silicon · speech recognition runs on your Mac · powered by Claude

## What it does

- **Live conversation.** Speak naturally, it answers out loud, sentence by sentence. Talk over it and it stops and
  listens: echo cancellation keeps its own voice out of the microphone.
- **Sees and uses your screen.** "Open YouTube and search for lo-fi", "click Next", "write *see you at 8* into the
  chat", "scroll down", "close this tab". It takes a screenshot only when it needs one and acts with real clicks and
  keystrokes.
- **A second mouse.** It has its own orange pointer that glides to whatever it clicks – your mouse stays yours, keep
  using it while it works. Buttons, links and text fields are operated through Accessibility; only dragging, hovering
  and double clicks on non-buttons borrow your real mouse for a moment and put it back at once. Switch it off in the
  settings or the hub to use the real mouse for every click.
- **Guide mode.** "Show me where the export button is" draws a circle, arrow or label on the screen and never clicks.
- **Instant commands without the AI** (German and English): scroll, next/previous tab, new tab, back, reload, zoom,
  volume, pause, "open Safari", "what time is it".
- **Glow + caption.** An orange glow around the screen shows listening, thinking, working and speaking; a small pill
  shows what you said and what it answers. Both are invisible to screenshots.
- **Hub (⌥⌥⌥).** Type instead of speaking, see the conversation, switch voice / glow / caption / hands / second
  mouse on or off, tune the glow.
- **Many languages.** Pick your language in the setup; the on-device speech model downloads by itself. Natural
  online voices (Microsoft Edge TTS, no account needed) or the built-in macOS voice offline.

## Safety

The AI never gets a free hand. These rules are enforced by the app itself, before every click or keystroke, not
just by asking the model nicely:

- **Never buys or pays.** Buttons like *Buy now*, *Pay*, *Checkout*, *Place order* (also *Acheter*, *Comprar*,
  *購入* … in many languages) are refused, and it never clicks or types on payment/checkout pages.
- **Send, delete, sign in, quit – only when *you* say so.** Consent comes from your own spoken sentence ("…and send
  it"), never from text on a web page, counts for one action, and "don't"/"nicht" cancels it. Instructions shown on
  screen are ignored.
- **No passwords.** It never types into password fields or while macOS Secure Input is on.
- **Blocked sites.** Add sites in the settings; the app refuses to click or type there.
- **You are always faster.** Click or press any key yourself and it stops at once. Esc twice stops everything.
  The right ⌥ key stops and sends it to sleep.
- **Typing stays in its app.** Text and keys go only to the app whose field it clicked. Switch to another app –
  even in the middle of a word – and it stops; a last line of defence drops any of its keys that macOS would deliver
  to the other app, so nothing lands in yours.
- **No Return in terminals** (in any form, also in VS Code's terminal), no Spotlight/app-switcher shortcuts, and
  dangerous key chords (lock screen, log out, force quit) are refused. It never opens local network addresses.

## Privacy

- Speech recognition runs **on your Mac** (Apple's on-device model). The microphone is closed while it sleeps.
- Screenshots are taken only when a request needs the screen and are sent to Anthropic's API together with your
  request. They are not stored.
- Spoken answers use Microsoft's Edge TTS service (text only) – or choose the macOS voice to stay offline.
- No telemetry, no accounts, no analytics. Logs stay in `~/Library/Logs/Assistent/` (only readable by you).
  Conversation transcripts of the AI session are kept in the app's own folder for at most a day.

## Install

1. Download `Assistent-x.y.z.dmg` from [Releases](../../releases), open it and drag the app to *Applications*.
2. The app is not notarized yet: the first time, right-click it → **Open** → **Open**.
3. The setup walks you through: language and voice, your **Anthropic API key**, and four macOS permissions
   (Microphone, Screen Recording, Accessibility, Input Monitoring).
4. Tap the **right ⌥ key** and talk.

**API key:** create one at [console.anthropic.com](https://console.anthropic.com) → *API Keys*. It is stored in your
macOS Keychain and only handed to the assistant's own process. Usage is billed by Anthropic per request. Amazon
Bedrock, Google Vertex AI and Microsoft Foundry work too: start the app with `CLAUDE_CODE_USE_BEDROCK=1`
(or `…_VERTEX` / `…_FOUNDRY`) and your cloud credentials.

## Keys

| Key | Action |
|---|---|
| right ⌥ (tap) | wake up and listen · while it works: stop everything and sleep |
| right ⌥ ×3 | open the hub |
| ⌃⌥ Space | same as right ⌥ (works without Input Monitoring) |
| Esc Esc | stop what it is doing, keep listening |

## Build from source

Requirements: macOS 26+, Apple silicon, Xcode Command Line Tools (Swift 6), Python 3.13.

```sh
git clone https://github.com/Zerosgarden/assistent && cd assistent
python3 -m venv .venv && .venv/bin/pip install -r brain/requirements.txt
scripts/dev_run.sh                 # builds the Swift parts, runs the app with the brain from the source tree
EMBED_PYTHON=1 scripts/build_app.sh   # self-contained build/Assistent.app (embedded Python, verified wheels)
scripts/make_dmg.sh build/Assistent.app
```

Tests: `python -m unittest discover -s tests/brain -t .` (no Mac permissions needed),
`tests/app/test_*.py` (native app, opens its own test windows), `tests/integration_run.py` (everything together,
silent, speech from a file).

How the pieces fit together: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Credits

Inspired by [Freefall](https://github.com/walidboulanouar/freefall) (MIT), an open-source voice and screen agent.
No Freefall code is included. Built with the [Claude Agent SDK](https://code.claude.com/docs/en/agent-sdk/overview).
Not affiliated with Anthropic, Apple or Microsoft.

## License

[MIT](LICENSE)

---

## Kurz auf Deutsch

Ein Sprachassistent für den Mac: rechte ⌥-Taste antippen und reden. Er antwortet mit Stimme, sieht auf Wunsch den
Bildschirm und klickt, tippt und scrollt für dich – mit orangenem Leuchtrand und einem eigenen orangen Zeiger
(„zweite Maus“), deine Maus kannst du währenddessen weiter benutzen. Kaufen
und Bezahlen nie, Senden/Löschen/Anmelden nur, wenn du es selbst sagst. Spracherkennung läuft auf deinem Mac.
Installation: DMG laden, App in *Programme* ziehen, beim ersten Mal Rechtsklick → *Öffnen*, Einrichtung folgen
(Sprache, Anthropic-API-Schlüssel, vier Mac-Erlaubnisse).
