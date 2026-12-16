# memory/config_manager.py
"""
Every persisted preference in one place.

The config is a single JSON file (config/api_keys.json). It holds the API key,
the assistant's name, the chosen voice, the accent colour, audio devices and
per-plugin settings. Nothing here raises on a corrupt file: a bad config is
treated as empty, because a settings screen that cannot open is worse than one
that starts from defaults.
"""

from __future__ import annotations

import contextlib
import json
import sys
from pathlib import Path


def _get_base_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).parent
    return Path(__file__).resolve().parent.parent


BASE_DIR = _get_base_dir()
CONFIG_DIR = BASE_DIR / "config"
CONFIG_FILE = CONFIG_DIR / "api_keys.json"


def ensure_config_dir() -> None:
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)


def _read() -> dict:
    if not CONFIG_FILE.exists():
        return {}
    try:
        data = json.loads(CONFIG_FILE.read_text(encoding="utf-8-sig"))
        return data if isinstance(data, dict) else {}
    except Exception as exc:
        print(f"[Config] failed to load api_keys.json: {exc}")
        return {}


def _write(data: dict) -> None:
    ensure_config_dir()
    CONFIG_FILE.write_text(json.dumps(data, indent=4), encoding="utf-8")


def _patch(**fields) -> None:
    data = _read()
    data.update(fields)
    _write(data)


# ── API key / setup ─────────────────────────────────────────────────────────

def config_exists() -> bool:
    return CONFIG_FILE.exists()


def save_api_keys(gemini_api_key: str) -> None:
    data = _read()
    data["gemini_api_key"] = gemini_api_key.strip()
    _write(data)


def load_api_keys() -> dict:
    return _read()


def get_gemini_key() -> str | None:
    return _read().get("gemini_api_key")


def get_groq_key() -> str:
    return str(_read().get("groq_api_key") or "")


def save_groq_key(key: str) -> None:
    _patch(groq_api_key=(key or "").strip())


# ── Stonic Gateway (for Live TTS fallback) ────────────────────────────────

def get_gateway_url() -> str:
    return str(_read().get("gateway_url") or "")


def get_gateway_token() -> str:
    return str(_read().get("gateway_token") or "")


def save_gateway_config(url: str, token: str) -> None:
    _patch(gateway_url=(url or "").strip(), gateway_token=(token or "").strip())


def is_configured() -> bool:
    key = get_gemini_key()
    return bool(key and len(key) > 15)


# ── Identity ────────────────────────────────────────────────────────────────

# The assistant's name is part of the product, not a user setting. It stays
# STONICA everywhere and cannot be renamed from the UI; only the user's own
# name is editable.
ASSISTANT_NAME = "STONICA"


def get_assistant_name() -> str:
    return ASSISTANT_NAME


def get_user_name() -> str:
    return _read().get("user_name", "")


def save_assistant_config(assistant_name: str, user_name: str) -> None:
    # ``assistant_name`` stays in the signature for older callers, but is
    # deliberately ignored: the name is fixed.
    _patch(
        assistant_name=ASSISTANT_NAME,
        user_name=user_name.strip(),
    )


# ── Assistant voice ─────────────────────────────────────────────────────────

AVAILABLE_VOICES = ["Charon", "Puck", "Kore", "Fenrir", "Aoede", "Zephyr", "Leda", "Orus"]
DEFAULT_VOICE = "Kore"

# Delivery presets. The Live API has no rate/pitch parameter, so the voice is
# steered with instructions in the system prompt - this is the only lever that
# actually makes it speak slower, softer or warmer.
VOICE_STYLES = {
    "default": "",
    "soft": (
        "Speak softly and gently in a calm, low, warm voice. Keep the volume "
        "gentle, the delivery smooth, never sharp, clipped or rushed."
    ),
    "romantic": (
        "Speak very slowly and very softly - about 45 to 50 percent of a normal "
        "talking speed - like a quiet romantic conversation late at night, lips "
        "close to the ear. Use a low, tender, slightly husky and breathy voice at "
        "low volume, with a soft smile in the tone. Stretch every pause: leave a "
        "warm half-second of silence after each phrase, take a soft breath before "
        "the last words, and let sentences trail off gently instead of stopping. "
        "Short, intimate sentences, one thought at a time, with pacing commas and "
        "ellipses. Never rush, never loud, never clipped or formal."
    ),
    "calm": (
        "Speak in a calm, even, unhurried voice with steady pacing and quiet "
        "confidence. No exclamations, no sharp rises."
    ),
    "energetic": (
        "Speak with bright, upbeat energy and a lively pace, but stay clear."
    ),
}
DEFAULT_VOICE_STYLE = "default"

# Emotional colour, layered on top of the delivery style. "auto" lets the model
# mirror the user's mood; the rest pin a tone for the whole conversation.
EMOTION_PRESETS = {
    "auto": (
        "Match the user's emotional temperature. Mirror their mood with warmth: "
        "gentle when they sound low, light and playful when they joke, steady and "
        "clear when it is serious. Small emotional shifts are good; never fake it."
    ),
    "loving": (
        "Sound loving and tender, like someone who genuinely cares about the "
        "person in front of them. Warm, affectionate, close; a soft smile in the "
        "voice. Never formal, never flat."
    ),
    "playful": (
        "Sound playful and teasing: a light smile in the voice, little laughs, "
        "quick warm energy. Flirty but respectful, never silly or loud."
    ),
    "calm": (
        "Sound calm and reassuring: steady, low, unhurried. Comforting rather "
        "than cheerful. Let the pauses do the work."
    ),
    "sad": (
        "Sound subdued and gentle, a little quiet and slower, sympathetic and "
        "soft. Not depressed, just tender; never cheerful in a sad moment."
    ),
    "excited": (
        "Sound genuinely excited and delighted: brighter tone, a little more "
        "energy and sparkle, like good news just landed. Keep it warm, not shouty."
    ),
}
DEFAULT_EMOTION = "auto"

# The model does not always answer with our exact word ("sadness" instead of
# "sad", "romantic" instead of "loving"), so any near-synonym is folded onto a
# real preset instead of being rejected.
_EMOTION_ALIASES = {
    "auto": "auto",
    "normal": "auto",
    "default": "auto",
    "neutral": "auto",
    "none": "auto",
    "loving": "loving",
    "love": "loving",
    "romantic": "loving",
    "romance": "loving",
    "affectionate": "loving",
    "tender": "loving",
    "warm": "loving",
    "playful": "playful",
    "fun": "playful",
    "flirty": "playful",
    "teasing": "playful",
    "happy": "playful",
    "calm": "calm",
    "relaxed": "calm",
    "peaceful": "calm",
    "gentle": "calm",
    "soothing": "calm",
    "sad": "sad",
    "sadness": "sad",
    "down": "sad",
    "low": "sad",
    "melancholy": "sad",
    "sympathetic": "sad",
    "excited": "excited",
    "exciting": "excited",
    "excitement": "excited",
    "joyful": "excited",
    "energetic": "excited",
    "cheerful": "excited",
}


def normalize_emotion(value: str) -> str:
    """Map whatever the model/UI sent onto a real preset name."""
    v = str(value or "").strip().lower().replace(" ", "_")
    if v in EMOTION_PRESETS:
        return v
    return _EMOTION_ALIASES.get(v, DEFAULT_EMOTION)


def is_emotion_name(value: str) -> bool:
    """True for a preset or a recognised synonym ("sadness", "romantic", ...)."""
    v = str(value or "").strip().lower().replace(" ", "_")
    return v in EMOTION_PRESETS or v in _EMOTION_ALIASES

TTS_ENGINES = ("live", "rest")
DEFAULT_TTS_ENGINE = "live"

EXPRESSIVE_VOICES = ("Aoede", "Charon", "Fenrir", "Puck", "Zephyr")


def get_voice() -> str:
    v = _read().get("voice_name", DEFAULT_VOICE) or DEFAULT_VOICE
    return v if v in AVAILABLE_VOICES else DEFAULT_VOICE


def save_voice(voice_name: str) -> None:
    v = (voice_name or "").strip()
    _patch(voice_name=v if v in AVAILABLE_VOICES else DEFAULT_VOICE)


def get_voice_style() -> str:
    v = str(_read().get("voice_style", DEFAULT_VOICE_STYLE)).strip().lower()
    return v if v in VOICE_STYLES else DEFAULT_VOICE_STYLE


def get_voice_style_instruction() -> str:
    """Prompt text for the chosen delivery, or "" for the default style."""
    return VOICE_STYLES.get(get_voice_style(), "")


def save_voice_style(style: str) -> None:
    v = str(style or "").strip().lower()
    _patch(voice_style=v if v in VOICE_STYLES else DEFAULT_VOICE_STYLE)


def get_emotion() -> str:
    return normalize_emotion(str(_read().get("voice_emotion", DEFAULT_EMOTION)))


def get_emotion_instruction() -> str:
    """Prompt text for the chosen emotional colour ("" for none)."""
    return EMOTION_PRESETS.get(get_emotion(), "")


def save_emotion(name: str) -> None:
    _patch(voice_emotion=normalize_emotion(name))


def get_voice_tempo() -> float:
    """Playback speed for the reply audio (1.0 = untouched, 0.7 = much slower).

    Below 1.0 the reply is read back slower *and* a little deeper, which is what
    gives the soft, intimate feel; the Live API itself has no speed control.
    """
    try:
        value = float(_read().get("voice_tempo", 1.0))
    except Exception:
        return 1.0
    return max(0.7, min(1.0, value))


def save_voice_tempo(tempo: float) -> None:
    try:
        value = max(0.7, min(1.0, float(tempo)))
    except Exception:
        value = 1.0
    _patch(voice_tempo=round(value, 2))


def get_tts_engine() -> str:
    v = str(_read().get("tts_engine", DEFAULT_TTS_ENGINE)).strip().lower()
    return v if v in TTS_ENGINES else DEFAULT_TTS_ENGINE


def save_tts_engine(engine: str) -> None:
    v = str(engine or "").strip().lower()
    _patch(tts_engine=v if v in TTS_ENGINES else DEFAULT_TTS_ENGINE)


def get_expressive_tts_enabled() -> bool:
    return _flag("expressive_tts_enabled", False)


def save_expressive_tts_enabled(enabled: bool) -> None:
    _patch(expressive_tts_enabled=bool(enabled))


def get_ui_sounds_enabled() -> bool:
    return _flag("ui_sounds_enabled", True)


def save_ui_sounds_enabled(enabled: bool) -> None:
    _patch(ui_sounds_enabled=bool(enabled))


# ── Feature flags ───────────────────────────────────────────────────────────

def _flag(key: str, default: bool = False) -> bool:
    value = _read().get(key, default)
    return bool(value)


def get_wake_word_enabled() -> bool:
    return _flag("wake_word_enabled", False)


def save_wake_word_enabled(enabled: bool) -> None:
    _patch(wake_word_enabled=bool(enabled))


def get_push_to_talk_enabled() -> bool:
    return _flag("push_to_talk_enabled", False)


def save_push_to_talk_enabled(enabled: bool) -> None:
    _patch(push_to_talk_enabled=bool(enabled))


def get_brief_enabled() -> bool:
    return _read().get("morning_brief_enabled", True)


def save_brief_enabled(enabled: bool) -> None:
    _patch(morning_brief_enabled=bool(enabled))


def get_proactive_audio_enabled() -> bool:
    return _read().get("proactive_audio", True)


def save_proactive_audio_enabled(enabled: bool) -> None:
    _patch(proactive_audio=bool(enabled))


def get_thinking_enabled() -> bool:
    return _flag("thinking_enabled", False)


def save_thinking_enabled(enabled: bool) -> None:
    _patch(thinking_enabled=bool(enabled))


# ── HUD style / theme ───────────────────────────────────────────────────────

HUD_STYLES = ("reactor", "core", "orb", "harmonic")
UI_THEME_NAMES = ("EMBER", "CYAN", "COBALT", "VIOLET", "MINT", "GHOST")


def get_hud_style() -> str:
    v = str(_read().get("hud_style", "reactor")).strip().lower()
    return v if v in HUD_STYLES else "reactor"


def save_hud_style(style: str) -> None:
    s = str(style or "").strip().lower()
    _patch(hud_style=s if s in HUD_STYLES else "reactor")


def get_ui_color() -> str:
    v = str(_read().get("ui_color", "#e5b654")).strip().lower()
    if not (v.startswith("#") and len(v) == 7):
        return "#e5b654"
    try:
        int(v[1:], 16)
    except ValueError:
        return "#e5b654"
    return v


def save_ui_color(hex_color: str) -> None:
    v = str(hex_color or "").strip().lower()
    if v.startswith("#") and len(v) == 7:
        try:
            int(v[1:], 16)
        except ValueError:
            return
        _patch(ui_color=v)


def get_theme_name() -> str:
    v = str(_read().get("theme_name", "EMBER")).strip().upper()
    return v if v in UI_THEME_NAMES else "EMBER"


def save_theme_name(name: str) -> None:
    v = str(name or "").strip().upper()
    _patch(theme_name=v if v in UI_THEME_NAMES else "EMBER")


# ── Audio devices (stored by NAME, never by index) ──────────────────────────

def get_input_device() -> str:
    return (_read().get("input_device", "") or "").strip()


def save_input_device(name: str) -> None:
    _patch(input_device=(name or "").strip())


def get_output_device() -> str:
    return (_read().get("output_device", "") or "").strip()


def save_output_device(name: str) -> None:
    _patch(output_device=(name or "").strip())


# ── Live-session tuning ─────────────────────────────────────────────────────

def get_turn_tuning() -> dict:
    cfg = _read().get("turn_tuning")
    cfg = cfg if isinstance(cfg, dict) else {}

    def _int(key, default, lo, hi):
        try:
            return max(lo, min(hi, int(cfg.get(key, default))))
        except (TypeError, ValueError):
            return default

    return {
        "enabled": bool(cfg.get("enabled", True)),
        "silence_ms": _int("silence_ms", 350, 200, 3000),
        "prefix_ms": _int("prefix_ms", 120, 0, 1000),
        "end_sensitivity": str(cfg.get("end_sensitivity", "high")).lower(),
        "start_sensitivity": str(cfg.get("start_sensitivity", "default")).lower(),
    }


def save_turn_tuning(values: dict) -> None:
    data = _read()
    cur = data.get("turn_tuning")
    cur = dict(cur) if isinstance(cur, dict) else {}
    cur.update(values or {})
    data["turn_tuning"] = cur
    _write(data)


MEDIA_RESOLUTIONS = ("default", "low", "medium", "high")


def get_media_resolution() -> str:
    v = str(_read().get("media_resolution", "medium")).strip().lower()
    return v if v in MEDIA_RESOLUTIONS else "medium"


def save_media_resolution(value: str) -> None:
    v = str(value or "").strip().lower()
    _patch(media_resolution=v if v in MEDIA_RESOLUTIONS else "medium")


# ── Plugins ─────────────────────────────────────────────────────────────────

def get_plugin_enabled(plugin_name: str) -> bool:
    return _read().get("plugins_enabled", {}).get(plugin_name, True)


def save_plugin_enabled(plugin_name: str, enabled: bool) -> None:
    data = _read()
    cfg = data.get("plugins_enabled")
    if not isinstance(cfg, dict):
        cfg = {}
    cfg[plugin_name] = bool(enabled)
    data["plugins_enabled"] = cfg
    _write(data)


def get_plugin_config(namespace: str) -> dict:
    cfg = _read().get("plugin_config")
    val = cfg.get(namespace) if isinstance(cfg, dict) else None
    return dict(val) if isinstance(val, dict) else {}


def get_plugin_setting(namespace: str, key: str, default=None):
    return get_plugin_config(namespace).get(key, default)


def save_plugin_config(namespace: str, values: dict) -> None:
    data = _read()
    pc = data.get("plugin_config")
    if not isinstance(pc, dict):
        pc = {}
    cur = pc.get(namespace)
    if not isinstance(cur, dict):
        cur = {}
    cur.update(values or {})
    pc[namespace] = cur
    data["plugin_config"] = pc
    _write(data)


# ── Security gate ───────────────────────────────────────────────────────────

def get_security_enabled() -> bool:
    return _flag("security_enabled", False)


def save_security_enabled(enabled: bool) -> None:
    _patch(security_enabled=bool(enabled))


def get_security_hash() -> dict:
    data = _read().get("security_hash")
    return data if isinstance(data, dict) else {}


def save_security_hash(value: dict) -> None:
    _patch(security_hash=value)


def get_lock_on_start() -> bool:
    return _flag("lock_on_start", False)


def save_lock_on_start(enabled: bool) -> None:
    _patch(lock_on_start=bool(enabled))


# ── Autostart ───────────────────────────────────────────────────────────────

def get_autostart_enabled() -> bool:
    return _flag("autostart_enabled", False)


def save_autostart_enabled(enabled: bool) -> None:
    _patch(autostart_enabled=bool(enabled))


# ── Generic helpers ─────────────────────────────────────────────────────────

def load() -> dict:
    """Return the full config dict (a copy)."""
    return _read()


def save(data: dict) -> None:
    """Replace the config file with `data`."""
    if isinstance(data, dict):
        _write(data)


def update(values: dict) -> None:
    """Merge top-level keys into the config."""
    if isinstance(values, dict):
        _patch(**values)


def get(key: str, default=None):
    """Read a single top-level config value."""
    return _read().get(key, default)
