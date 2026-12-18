"""Configuration from the environment the native app passes in (see docs/ARCHITECTURE.md) plus a small
settings file for the switches that live in the brain (voice on/off, hands on/off)."""

import json
import os
import secrets
import shlex
from pathlib import Path

APP_NAME = os.environ.get("APP_NAME") or "Assistent"
PORT = int(os.environ.get("APP_PORT") or "8790")
TOKEN = os.environ.get("APP_TOKEN") or secrets.token_urlsafe(24)
LANG = os.environ.get("APP_LANG") or "en-US"
LANG_SHORT = LANG.split("-")[0].split("_")[0].lower()
EAR = os.environ.get("APP_EAR") or ""
EAR_ARGS = shlex.split(os.environ.get("APP_EAR_ARGS", ""))          # tests: --file x.wav --silent
SUPPORT = Path(os.environ.get("APP_SUPPORT") or (Path.home() / "Library" / "Application Support" / APP_NAME))
PARENT_PID = int(os.environ.get("APP_PARENT_PID") or "0")
BLOCKED = [s.strip().lower() for s in (os.environ.get("APP_BLOCKED") or "").split(",") if s.strip()]
MODEL = os.environ.get("APP_MODEL") or "claude-opus-5-5"
EFFORT = os.environ.get("APP_EFFORT") or "low"
HANDS_MODEL = os.environ.get("APP_HANDS_MODEL") or MODEL
HANDS_EFFORT = os.environ.get("APP_HANDS_EFFORT") or EFFORT
SILENT = os.environ.get("APP_SILENT") == "1"            # never make a sound (tests)
NO_MODEL = os.environ.get("APP_NO_MODEL") == "1"        # tests: run without Claude (instant paths only)

LANGUAGE_NAMES = {
    "de": "German", "en": "English", "fr": "French", "es": "Spanish", "it": "Italian", "pt": "Portuguese",
    "nl": "Dutch", "pl": "Polish", "tr": "Turkish", "ja": "Japanese", "zh": "Chinese", "ko": "Korean",
    "ru": "Russian", "sv": "Swedish", "da": "Danish", "nb": "Norwegian", "no": "Norwegian", "fi": "Finnish",
    "uk": "Ukrainian", "cs": "Czech", "ar": "Arabic", "hi": "Hindi", "el": "Greek", "hu": "Hungarian",
    "ro": "Romanian", "he": "Hebrew", "id": "Indonesian", "th": "Thai", "vi": "Vietnamese", "ca": "Catalan",
}
LANGUAGE_NAME = LANGUAGE_NAMES.get(LANG_SHORT, LANG)

# Natural online voices (edge-tts). Anything missing falls back by language, then to the macOS voice.
DEFAULT_VOICES = {
    "de-DE": "de-DE-ConradNeural", "de-AT": "de-AT-JonasNeural", "de-CH": "de-CH-JanNeural",
    "en-US": "en-US-AndrewNeural", "en-GB": "en-GB-RyanNeural", "en-AU": "en-AU-WilliamNeural",
    "en-CA": "en-CA-LiamNeural", "en-IN": "en-IN-PrabhatNeural", "fr-FR": "fr-FR-HenriNeural",
    "fr-CA": "fr-CA-JeanNeural", "es-ES": "es-ES-AlvaroNeural", "es-MX": "es-MX-JorgeNeural",
    "it-IT": "it-IT-DiegoNeural", "pt-BR": "pt-BR-AntonioNeural", "pt-PT": "pt-PT-DuarteNeural",
    "nl-NL": "nl-NL-MaartenNeural", "pl-PL": "pl-PL-MarekNeural", "tr-TR": "tr-TR-AhmetNeural",
    "ja-JP": "ja-JP-KeitaNeural", "zh-CN": "zh-CN-YunxiNeural", "ko-KR": "ko-KR-InJoonNeural",
    "ru-RU": "ru-RU-DmitryNeural", "sv-SE": "sv-SE-MattiasNeural", "da-DK": "da-DK-JeppeNeural",
    "nb-NO": "nb-NO-FinnNeural", "fi-FI": "fi-FI-HarriNeural", "uk-UA": "uk-UA-OstapNeural",
    "cs-CZ": "cs-CZ-AntoninNeural", "ar-SA": "ar-SA-HamedNeural", "hi-IN": "hi-IN-MadhurNeural",
}


def default_voice(lang):
    if lang in DEFAULT_VOICES:
        return DEFAULT_VOICES[lang]
    short = lang.split("-")[0].lower()
    for code, voice in DEFAULT_VOICES.items():
        if code.split("-")[0].lower() == short:
            return voice
    return "system"


VOICE = os.environ.get("APP_VOICE") or default_voice(LANG)
VOICE_RATE = os.environ.get("APP_VOICE_RATE") or "+5%"

SETTINGS_FILE = SUPPORT / "settings.json"
_settings = {"voice": True, "hands": True}


def load_settings():
    try:
        data = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
        for key in _settings:
            if key in data:
                _settings[key] = bool(data[key])
    except Exception:
        pass
    return dict(_settings)


def save_setting(key, value):
    _settings[key] = bool(value)
    try:
        SETTINGS_FILE.parent.mkdir(parents=True, exist_ok=True)
        tmp = SETTINGS_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(_settings), encoding="utf-8")
        os.replace(tmp, SETTINGS_FILE)
    except Exception as e:
        print(f"[settings] could not save: {e}")


def setting(key):
    return _settings.get(key, True)


def private_dir(path):
    """Create a folder only the user can read (0700), also when it already existed with looser rights."""
    path.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(path, 0o700)
    except OSError:
        pass
    return path


def cache_dir(name):
    return private_dir(Path.home() / "Library" / "Caches" / APP_NAME / name)


# The app writes screenshots here (screen-<digits>.jpg); the brain reads and deletes them.
SHOTS = Path.home() / "Library" / "Caches" / APP_NAME / "screenshots"
# Claude's own state (sessions, transcripts) lives in the app's support folder, never in ~/.claude, so no user
# hooks, MCP servers or permission rules from a Claude Code install can load into the assistant.
CLAUDE_DIR = SUPPORT / "claude"

# Child processes (ear, afplay, say, osascript, open) do not need secrets.
_SECRET_PREFIXES = ("ANTHROPIC_", "AWS_", "GOOGLE_", "AZURE_", "CLOUD_ML_", "CLAUDE_CODE_", "VERTEX_")
_SECRET_NAMES = {"APP_TOKEN", "CLAUDE_CONFIG_DIR", "GITHUB_TOKEN", "GH_TOKEN"}


def child_env():
    return {k: v for k, v in os.environ.items()
            if k not in _SECRET_NAMES and not k.startswith(_SECRET_PREFIXES)}
