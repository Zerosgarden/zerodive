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
| `type_text` | `id, text, enter, click?` | type into the focused field. `click` = `[x, y, w, h]` (pixel in the last screenshot + its size): click that text field first |
| `keys` | `id, sequence, click?` | key sequence inside a text field, fixed allow list (`"cmd+a delete"`, `"delete*10"`) |
| `screenshot` | `id, max_edge, quality` | result text = JSON `{path, w, h, app, window, mouse}` (JPEG file, the brain reads and deletes it) |
| `act` | `id, w, h, steps, rules` | `steps`: list of `{op, line, …}` with `op` ∈ `click {x,y,button,count}`, `move {x,y}`, `drag {x,y,x2,y2}`, `scroll {x?,y?,dx,dy}`, `key {keys}`, `type {text}`, `wait {ms}`. `rules`: `{never:[words], needs_consent:[words], allow_submit:bool, blocked:[sites]}` |
| `draw` | `id, w, h, shapes` | guide overlay, never clicks. `shapes`: `{shape: point {x,y,label}, circle {x,y,r}, arrow {x,y,x2,y2}, box {x,y,w,h}}`; empty list = clear |
| `blocklist` | `sites` | blocked sites, the app re-checks them before every click/keystroke |
| `cancel` | – | stop typing/acting now, remove drawings |

Every request with an `id` is answered by the app with `/app/result` (below), text in the user's language.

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

The server binds `127.0.0.1` only, checks the `Host` header, requires the token on every path and never sends CORS
headers.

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
| `ANTHROPIC_API_KEY` | from the Keychain (service = bundle id). Cloud alternatives (`CLAUDE_CODE_USE_BEDROCK=1` …) pass through |
| `APP_MODEL`, `APP_EFFORT` | optional overrides (default `claude-opus-5-5`, `low`) |

## Development (without building the .app)

`scripts/dev_run.sh` builds both Swift executables into `build/` and starts the native app with
`APP_BRAIN_CMD="<venv python> -m brain"` and `APP_EAR=build/<APP_NAME>Ear`, so Python changes need no rebuild.
