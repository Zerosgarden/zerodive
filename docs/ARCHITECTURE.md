# Architecture

The product name comes from `project.env` (`APP_NAME`, `BUNDLE_ID`). Nothing else hard-codes it:
Swift reads it from `Bundle.main` (or the env var `APP_NAME` in development), Python reads the env var `APP_NAME`
(default `Assistent`).

```
<APP_NAME>.app/
  Contents/MacOS/<APP_NAME>          native app (Swift): menu bar, hotkeys, glow, caption pill, hub, hands, onboarding
  Contents/MacOS/<APP_NAME>Ear       speech engine (Swift): mic + echo cancellation + on-device speech recognition
                                     + voice playback
  Contents/Resources/python/         embedded Python runtime (python-build-standalone) with site-packages
  Contents/Resources/brain/          the Python package `brain` (conversation, Claude Agent SDK, tools)
```

One app bundle owns every macOS permission (Microphone, Screen Recording, Accessibility, Input Monitoring):
LaunchServices starts the native app, the app starts the brain, the brain starts the ear. Child processes are
attributed to the app, so the user grants each permission once, to one app.

## Processes and channels

```
 native app ──spawn──▶ brain (python -m brain) ──spawn──▶ ear
    ▲  │                 │ ▲                               │ ▲
    │  └─ reads stdout ◀─┘ │   framed stdin / JSON stdout ─┘ │
    └── HTTP 127.0.0.1:APP_PORT (header X-App-Token) ◀── app ┘
```

### brain → app: JSON lines on the brain's stdout

The brain keeps the original `sys.stdout` for this protocol and redirects everything else (`print`, logging) to
**stderr**; the app appends stderr to `~/Library/Logs/<APP_NAME>/brain.log`. One JSON object per line, field `type`:

| `type` | fields | meaning |
|---|---|---|
| `state` | `active, status, you, assistant, seq` | glow/caption/hub. `status` ∈ `sleeping`, `listening`, `thinking`, `working`, `speaking`. `you` = what the user said, `assistant` = what the assistant says, `seq` increments when the texts change |
| `type_text` | `id, text, enter, allow_submit, click?` | type into the focused field. `click` = `[x, y, w, h]` (pixel in the last screenshot + its size): click that text field first. `allow_submit` = the user consented to sending in this sentence |
| `keys` | `id, sequence, allow_submit, click?` | key sequence inside a text field, fixed allow list (`"cmd+a delete"`, `"delete*10"`) |
| `screenshot` | `id, max_edge, quality` | result text = JSON `{path, w, h, app, window, mouse}`. The JPEG is `~/Library/Caches/<APP_NAME>/screenshots/screen-<digits>.jpg` (random per-launch prefix + id); the brain accepts no other path, reads the file once and deletes it; the app deletes files nobody picked up after 30 s and sweeps the folder at start |
| `act` | `id, w, h, steps, rules` | `steps`: list of `{op, line, …}` with `op` ∈ `click {x,y,button,count}`, `move {x,y}`, `drag {x,y,x2,y2}`, `scroll {x?,y?,dx,dy}`, `key {keys}`, `type {text}`, `wait {ms}`. `rules`: `{never:[words], needs_consent:[words], allow_submit:bool, consented:{group:[words]}, blocked:[sites]}` |
| `draw` | `id, w, h, shapes` | guide overlay, never clicks. `shapes`: `{shape: point {x,y,label}, circle {x,y,r}, arrow {x,y,x2,y2}, box {x,y,w,h}}`; empty list = clear |
| `blocklist` | `sites` | blocked sites, the app re-checks them before every click/keystroke |
| `cancel` | – | stop typing/acting now, remove drawings |

Every request with an `id` is answered by the app with `/app/result` (below), text in the user's language.
When an action was allowed only because of the user's consent (a button from `consented`, Return with
`allow_submit`), the app appends ` [consent:<group>]` to that result line. The brain removes the marker and treats
that consent as used up for the rest of the sentence (consent never carries over to the next sentence and is void
if the sentence contains a negation).

### Safety rules the app enforces itself (before every click/keystroke)

* never-words on the element under the click (and under the drop point of a drag; word-boundary match, plain
  substring for languages without spaces), re-checked right before the click; needs-consent words only with consent;
* no clicks, typing or keys on payment/checkout pages (payment hosts or checkout-like paths) or blocked sites
  (entries with a dot = domains incl. subdomains, others = words of at least 3 letters);
* Return (any modifier) only in a single-line text/search field outside a dialog, otherwise only with `allow_submit`;
  Return/Space on a focused button and Return with a default button get the same word checks as a click;
* terminals (Terminal, iTerm2, Warp, kitty, Alacritty, Ghostty, WezTerm, Hyper, Tabby, and integrated terminals whose
  focused element is labelled "terminal"): never Return in any form, never `ctrl+m/j/o`, never text with line breaks;
* typed text loses control characters (a lone `\r`, U+2028/2029/0085, bidi overrides);
* no password fields / Secure Input; nothing is clicked without the Accessibility permission.

### How clicks are executed (second mouse)

With the setting `secondMouse` (default on) the app shows its own orange pointer (an overlay, click-through, hidden
from screenshots) that glides to each target, and acts without the user's pointer, so the user can keep using it:

| step | how | real pointer |
|---|---|---|
| left click on a button, link, checkbox, menu item, tab … (or a small clickable `AXGroup`) | `AXPress` on that element or its nearest pressable ancestor | stays |
| left click on a text field / `type_text` with `click` | the field's app is brought to the front, `AXFocused = true`, caret to the end | stays |
| right click | `AXShowMenu` where offered | stays |
| scroll | scroll event posted to the session tap with a location | stays |
| typing / keys | keyboard events; before every chunk the app checks (system-wide Accessibility, immediate) that the target app is still in front – if the user switched apps, it stops | stays |
| double click / right click on non-buttons, empty areas, drag, hover | real mouse events | moved for the step, put back right after it |

Measured on macOS 26: per-process events (`CGEvent.postToPid`, the classic "background" trick) do not reach Chrome
at all; `AXPress` and AX focus do; session-tap scrolls with a location leave the pointer alone, session-tap clicks do
not. The safety checks run on the element under the click point and its ancestors before any of these paths, so the
pressed ancestor is covered. While the second mouse is on, only the user's key presses stop acting (their mouse is
theirs); with it off, the user's clicks stop acting too and every click uses the real mouse.

### app → brain: HTTP GET `http://127.0.0.1:$APP_PORT/<path>` with header `X-App-Token: $APP_TOKEN`

| path | meaning |
|---|---|
| `/toggle` | hotkey pressed (right ⌥ tap / ⌃⌥Space): wake up, or stop everything and sleep |
| `/app/stop` | Esc pressed twice while the assistant was busy: stop, stay awake |
| `/app/result?id=&ok=1&text=` | answer to a brain request |
| `/hub` | JSON `{active, status, history:[{nr, who: user|assistant, text}], voice, hands, tempo}` |
| `/hub/open` | hub opened by ⌥⌥⌥ (the first tap's toggle is undone) |
| `/hub/say?text=` | text typed into the hub, handled like speech |
| `/hub/setting?name=voice|hands&value=1|0` | switches that live in the brain |

The server binds `127.0.0.1` only, checks the `Host` header, requires the token on every path, never sends CORS
headers, drops idle connections after 10 s and serves at most 16 requests at a time.

### brain ↔ ear

`$APP_EAR live --locale <bcp47> [--aec 0] [--silent] [--file x.wav] [--levels]`

* stdin, framed: 1 byte kind + 4 bytes little-endian length + payload. Kinds: `M` `"1"/"0"` mic on/off · `P`
  `"<id>\t<path>"` play an audio file (queued) · `X` stop playback now · `H` pause · `W` resume · `E` end the current
  speech segment now.
* stdout, JSON lines with field `event`: `ready` · `mic {on, aec}` · `speech_start {t}` · `speech_sure {t}` ·
  `partial {text}` · `segment {text, duration, finalize, t}` · `playing {id, duration}` · `played {id, ok}` ·
  `info {text}` · `error {text}`.
* Other modes: `$APP_EAR --languages` prints one JSON line `{languages: [{id, name, installed}]}`;
  `$APP_EAR --install <bcp47>` downloads the on-device speech model and prints
  `{event: "progress", fraction}` lines, then `{event: "installed"}` or `{event: "error", text}`.

## Environment the app passes to the brain

| Variable | Meaning |
|---|---|
| `APP_NAME` | product name |
| `APP_PORT`, `APP_TOKEN` | local control server (free port chosen by the app, random token per launch) |
| `APP_LANG` | BCP-47 language, e.g. `de-DE`, `en-US` |
| `APP_VOICE` | voice id (edge-tts name, e.g. `de-DE-ConradNeural`) or `system` (macOS voice, offline) |
| `APP_EAR` | absolute path of the ear executable |
| `APP_SUPPORT` | `~/Library/Application Support/<APP_NAME>` (settings.json, caches) |
| `APP_PARENT_PID` | the app's pid – the brain exits when the app is gone |
| `APP_BLOCKED` | comma-separated blocked sites from the settings |
| `ANTHROPIC_API_KEY` | from the Keychain (service = bundle id, `WhenUnlockedThisDeviceOnly`). Cloud alternatives (`CLAUDE_CODE_USE_BEDROCK=1` …) pass through |
| `APP_MODEL`, `APP_EFFORT` | optional overrides (default `claude-opus-5-5`, `low`) |

The brain gets an **allow-list** environment, not the app's whole environment: `PATH HOME USER LOGNAME LANG LC_*
TMPDIR SHELL TERM`, proxies, `APP_*`, `ANTHROPIC_API_KEY`/`ANTHROPIC_BASE_URL`, `CLAUDE_CODE_USE_*`, and cloud
credentials (`AWS_*`, `GOOGLE_*`/`CLOUD_ML_*`, `AZURE_*`) only when the matching `CLAUDE_CODE_USE_*` is set.
Development overrides (`APP_BRAIN_CMD`, `APP_EAR`, `APP_EAR_ARGS`, `APP_RESTART_DELAY` …) are ignored in a bundled
app. The brain starts the ear, `afplay`, `say`, `osascript` and `open` without the API key or the token. The Claude CLI
runs with `setting_sources=[]` and `CLAUDE_CONFIG_DIR=$APP_SUPPORT/claude` (0700) – no hooks, MCP servers or
permission rules from a Claude Code install – and transcripts older than a day are deleted at start.

A crashed brain is restarted at most every 10 s; after 5 crashes within 2 minutes the app stops and shows an error in
the menu bar and the hub. Logs (`~/Library/Logs/<APP_NAME>`, folder 0700, files 0600) rotate at 5 MB.

## Development (without building the .app)

`scripts/dev_run.sh` builds both Swift executables into `build/` and starts the native app with
`APP_BRAIN_CMD="<venv python> -m brain"` and `APP_EAR=build/<APP_NAME>Ear`, so Python changes need no rebuild.
