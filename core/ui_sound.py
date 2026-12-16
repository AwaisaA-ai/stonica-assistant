"""
UI click/hover sounds for Stonica, modelled on Stonic AI's sci-fi HUD pack.

Sounds live in assets/audio/ (copied from the Stonic AI SFX pack):
  button.wav          -> button press      (volume 0.25, like Stonic)
  hover_button.wav    -> button hover      (volume 0.25)
  hover.wav           -> generic hover     (volume 0.15)
  04_ui_click.wav     -> soft UI press     (volume 0.10)
  02_hologram_panel_open.wav -> panel/overlay open (volume 0.22)
  05_access_granted.wav      -> success    (volume 0.25)
  06_soft_error.wav          -> soft error (volume 0.25)
  09_notification.wav        -> notification (volume 0.25)

Playback uses Qt's QSoundEffect (volume control, no extra dependency) with a
winsound fallback on Windows. Hover sounds are throttled so sweeping the mouse
across a row of buttons does not machine-gun.
"""

from __future__ import annotations

import contextlib
import time
from pathlib import Path

_SOUNDS_DIR = Path(__file__).resolve().parent.parent / "assets" / "audio"

# name -> (filename, volume)
_SOUNDS = {
    "click": ("button.wav", 0.25),
    "press": ("04_ui_click.wav", 0.10),
    "hover": ("hover_button.wav", 0.25),
    "hover_soft": ("hover.wav", 0.15),
    "panel_open": ("02_hologram_panel_open.wav", 0.22),
    "success": ("05_access_granted.wav", 0.25),
    "error": ("06_soft_error.wav", 0.25),
    "notification": ("09_notification.wav", 0.25),
}

_effects: dict[str, object] = {}
_last_hover = 0.0
_HOVER_MIN_INTERVAL = 0.12
_enabled: bool | None = None


def _is_enabled() -> bool:
    global _enabled
    if _enabled is None:
        try:
            from memory import config_manager as cfg

            _enabled = cfg.get_ui_sounds_enabled()
        except Exception:
            _enabled = True
    return bool(_enabled)


def set_enabled(enabled: bool) -> None:
    global _enabled
    _enabled = bool(enabled)


def _effect(name: str):
    if name in _effects:
        return _effects[name]
    filename, _volume = _SOUNDS[name]
    path = _SOUNDS_DIR / filename
    if not path.exists():
        _effects[name] = None
        return None
    effect = None
    with contextlib.suppress(Exception):
        from PyQt6.QtCore import QUrl
        from PyQt6.QtMultimedia import QSoundEffect

        effect = QSoundEffect()
        effect.setSource(QUrl.fromLocalFile(str(path)))
        effect.setVolume(_volume)
    _effects[name] = effect
    return effect


def play(name: str) -> bool:
    """Play a named UI sound. Returns True when playback was triggered."""
    if name not in _SOUNDS or not _is_enabled():
        return False
    effect = _effect(name)
    if effect is not None:
        with contextlib.suppress(Exception):
            if effect.isPlaying():
                effect.stop()
            effect.play()
            return True
    # winsound fallback (Windows, no volume control)
    filename, _volume = _SOUNDS[name]
    path = _SOUNDS_DIR / filename
    if not path.exists():
        return False
    try:
        import winsound

        winsound.PlaySound(str(path), winsound.SND_FILENAME | winsound.SND_ASYNC)
        return True
    except Exception:
        return False


def play_hover() -> bool:
    global _last_hover
    now = time.monotonic()
    if now - _last_hover < _HOVER_MIN_INTERVAL:
        return False
    _last_hover = now
    return play("hover")


def play_click() -> bool:
    return play("click")


def play_press() -> bool:
    return play("press")


def play_panel_open() -> bool:
    return play("panel_open")


def play_success() -> bool:
    return play("success")


def play_error() -> bool:
    return play("error")


def play_notification() -> bool:
    return play("notification")
