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


def cache_dir(name):
    base = Path.home() / "Library" / "Caches" / APP_NAME / name
    base.mkdir(parents=True, exist_ok=True)
    return base
