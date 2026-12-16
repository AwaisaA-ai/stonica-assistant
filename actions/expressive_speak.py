"""
Expressive speech tool - generates emotional speech using Gemini 3.8 TTS.
Can be called by the model to speak with style tags and sound effects.
"""

from __future__ import annotations

import asyncio
import contextlib
import re
from typing import Any

from core.expressive_tts import (
    ExpressiveSpeech,
    KeySpeech,
    LiveSpeech,
    LiveTokens,
    SpeechLanes,
    SpeechUnavailable,
)
from memory import config_manager as cfg


def byok_headers(provider: str, api_key: str, purpose: str) -> dict[str, str]:
    """Build headers for BYOK (Bring Your Own Key) gateway requests."""
    return {
        "x-stonic-provider": provider,
        "x-stonic-api-key": api_key,
        "x-stonic-purpose": purpose,
    }


async def _build_expressive_speaker():
    """Build the expressive speaker from config."""
    voice = cfg.get_voice()
    gemini_key = cfg.get_gemini_key()
    if not gemini_key:
        raise RuntimeError("Gemini API key not configured")

    # 3.8 TTS is the only family that accepts speech_metadata.style, which is
    # what makes the female voice actually sound warm instead of just saying
    # warm words. The lite model is the fallback and supports it too.
    lanes = SpeechLanes(
        keys=[("key", gemini_key), ("backup", gemini_key)],
        models=["gemini-3.8-flash-tts", "gemini-3.8-flash-lite-tts"],
    )
    key_speech = KeySpeech(lanes=lanes, voice=voice)

    # Build Live fallback (requires gateway)
    gateway_url = cfg.get("gateway_url", "")
    gateway_token = cfg.get("gateway_token", "")
    live_speech = None
    if gateway_url and gateway_token:
        headers = byok_headers("gemini", gemini_key, "tts")
        mint = LiveTokens(
            gateway=gateway_url,
            token=gateway_token,
            headers=headers,
            model="gemini-3.1-flash-live-preview",
        )
        live_speech = LiveSpeech(
            model="gemini-3.1-flash-live-preview",
            voice=voice,
            mint=mint,
        )

    if live_speech:
        return ExpressiveSpeech(key=key_speech, make_standard=lambda: live_speech)
    else:
        return ExpressiveSpeech(key=key_speech, make_standard=lambda: key_speech)


_EXPRESSIVE_SPEAKER = None
_SPEAKER_LOCK = asyncio.Lock()


async def _get_speaker():
    global _EXPRESSIVE_SPEAKER
    async with _SPEAKER_LOCK:
        if _EXPRESSIVE_SPEAKER is None:
            _EXPRESSIVE_SPEAKER = await _build_expressive_speaker()
        return _EXPRESSIVE_SPEAKER


async def expressive_speak(parameters: dict, player=None, session_memory=None) -> str:
    """
    Speak text with expressive TTS (emotions, sounds).
    
    Text can include style tags like [soft and slow], [excited], [whispers]
    and sound tags like [sigh], [laugh], [gasp], [cry], etc.
    
    Example:
    "[soft and slow] Sir... [sigh] I understand. [steady] Let me help you."
    """
    text = str(parameters.get("text") or "").strip()
    if not text:
        return "No text to speak."

    style = str(parameters.get("style") or "").strip()

    try:
        speaker = await _get_speaker()
        await speaker.check()

        # Combine base style with text styles
        full_text = text
        if style:
            full_text = f"[{style}] {text}"

        if player is None or not callable(getattr(player, "play_audio", None)):
            return "Expressive speech needs an audio player, and none is connected."

        # Stream every chunk to the player as it is generated. The live
        # playback queue then starts speaking straight away instead of after
        # the whole utterance has been rendered.
        played = 0
        async for audio in speaker.speak(full_text, ""):
            if not audio:
                continue
            player.play_audio(audio)
            played += 1

        if not played:
            return "No audio generated."

        # The live session never transcribes tool-generated speech, so write it
        # to the activity log here; otherwise the user hears a reply that the
        # log says never happened.
        spoken = " ".join(re.sub(r"\[[^\]]*\]", "", text).split())
        if spoken:
            with contextlib.suppress(Exception):
                player.write_log(f"{cfg.get_assistant_name()}: {spoken}")

        return f"Spoke expressively ({played} chunks)."

    except SpeechUnavailable as e:
        return f"Expressive TTS unavailable: {e.code} - {e}"
    except Exception as e:
        return f"Expressive speech failed: {e}"


TOOL = {
    "name": "expressive_speak",
    "description": (
        "Speak text with emotional expression using Gemini 3.8 TTS. "
        "Supports style tags: [soft and slow], [excited], [whispers], [angry], [sad], "
        "[happy], [calm], [serious], [playful], [dramatic], [gentle], [firm], "
        "[nervous], [confident], [bored], [surprised], [neutral]. "
        "Supports sound tags: [sigh], [laugh], [gasp], [cry], [chuckle], [groan], "
        "[scream], [whisper], [yawn], [cough], [sneeze], [pause], [breath]. "
        "Example: '[soft and slow] Hello... [sigh] How are you? [cheerful] Great!' "
        "The text is spoken aloud to the user immediately; do not repeat it or add "
        "a second reply after calling this. Use it only when the user explicitly "
        "asks for a special emotional delivery or sound effects - for normal "
        "answers, just reply with your own voice."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "text": {"type": "STRING", "description": "Text to speak with style/sound tags."},
            "style": {"type": "STRING", "description": "Base style for the whole utterance."},
        },
        "required": ["text"],
    },
    "handler": expressive_speak,
}