"""
One place where the assistant's one-shot Gemini calls are made.

The live conversation runs on the Live API and is not what this file is about.
Everything else — reading a screenshot, parsing a flight page, turning a request
into a shell command — needs a single request/response call with a timeout, a
fallback and one model list to edit.

THE LADDER
    Live, one throwaway session, leads because it draws on a different quota
    pool from the REST text models. On the free tier it is the TEXT pool that
    runs dry; putting Live first means ordinary use stops spending it. REST
    models sit behind Live, and the rolling `-latest` aliases sit behind the
    pinned names because those were the ones having a bad day.

    A Live turn cannot carry grounding metadata, so grounded search stays on
    REST — see SEARCH.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import sys
import threading
import time
from pathlib import Path
from typing import Any

if getattr(sys, "frozen", False):
    _BASE = Path(sys.executable).parent
else:
    _BASE = Path(__file__).resolve().parent.parent

_KEY_FILE = _BASE / "config" / "api_keys.json"

FAST = "fast"
SMART = "smart"
SEARCH = "search"
TEXT = "text"
LIVE = "live"

# Pinned model names retire without warning - a retired one answers 404 "no
# longer available to new users". When a tier starts failing, list the models
# the key can actually use and update the names here; every ladder ends on a
# lite model so one busy model is never fatal.
_LADDERS = {
    FAST: (LIVE, "gemini-3.5-flash-lite", "gemini-3.1-flash-lite"),
    SMART: (LIVE, "gemini-3.8-flash", "gemini-3.5-flash-lite", "gemini-3.1-flash-lite"),
    SEARCH: ("gemini-3.5-flash-lite", "gemini-3.8-flash"),
    TEXT: ("gemini-3.5-flash-lite", "gemini-3.7-flash", "gemini-3.8-flash"),
}

_LIVE_FALLBACK = "models/gemini-3.1-flash-live-preview"
_LAST_ERRORS: list[str] = []

_ONE_SHOT_SYSTEM = (
    "You are a data-processing function, not an assistant and not in a "
    "conversation. There is no person listening to you. Produce exactly the "
    "output the request asks for and nothing else: no greeting, no "
    "acknowledgement, no 'Understood', no explanation, no closing remark, no "
    "restating of the question. If the request asks for JSON, emit only the "
    "JSON. If it asks for code, emit only the code. If it asks for one word, "
    "emit that one word. Preserve the exact spelling, punctuation, capitals "
    "and whitespace of anything you are asked to copy or return."
)

DEFAULT_TIMEOUT_MS = 10_000
MIN_TIMEOUT_MS = 10_000

_LIVE_SLOTS = threading.BoundedSemaphore(3)
_LIVE_SLOT_WAIT = 3.0

_key_lock = threading.Lock()
_cached_key: str | None = None

_COOLDOWN_SECONDS = 300
_cooldown: dict[str, float] = {}
_cool_lock = threading.Lock()


def last_errors() -> list[str]:
    return list(_LAST_ERRORS)


def _cool(model: str) -> None:
    with _cool_lock:
        _cooldown[model] = time.monotonic() + _COOLDOWN_SECONDS


def _cooling(model: str) -> bool:
    with _cool_lock:
        until = _cooldown.get(model, 0.0)
        if until and time.monotonic() < until:
            return True
        _cooldown.pop(model, None)
        return False


def api_key(refresh: bool = False) -> str:
    global _cached_key
    with _key_lock:
        if _cached_key is not None and not refresh:
            return _cached_key
        try:
            data = json.loads(_KEY_FILE.read_text(encoding="utf-8"))
            _cached_key = str(data.get("gemini_api_key") or "")
        except Exception:
            _cached_key = ""
        return _cached_key


def client(timeout_ms: int = DEFAULT_TIMEOUT_MS, key: str = ""):
    from google import genai
    from google.genai import types as gtypes

    key = key or api_key()
    if not key:
        raise RuntimeError("no Gemini API key is configured")
    return genai.Client(
        api_key=key,
        http_options=gtypes.HttpOptions(timeout=max(MIN_TIMEOUT_MS, int(timeout_ms))),
    )


class _Reply:
    __slots__ = ("text",)

    def __init__(self, text: str):
        self.text = text


def _live_model() -> str:
    return getattr(sys.modules.get("main"), "LIVE_MODEL", None) or _LIVE_FALLBACK


def _to_live_parts(contents: Any) -> list[dict]:
    import base64

    items = contents if isinstance(contents, (list, tuple)) else [contents]
    parts: list[dict] = []
    for item in items:
        if isinstance(item, str):
            parts.append({"text": item})
            continue
        blob = getattr(item, "inline_data", None)
        if blob is not None:
            data = getattr(blob, "data", None)
            mime_type = getattr(blob, "mime_type", None) or "application/octet-stream"
            if isinstance(data, bytes):
                data = base64.b64encode(data).decode("ascii")
            parts.append({"inline_data": {"mime_type": mime_type, "data": data}})
            continue
        item_text = getattr(item, "text", None)
        if item_text:
            parts.append({"text": item_text})
            continue
        if isinstance(item, dict):
            parts.append(item)
    return parts


async def _live_turn(parts: list, system: str, key: str, timeout_s: float) -> str:
    from google import genai
    from google.genai import types as gtypes

    live_client = genai.Client(api_key=key, http_options={"api_version": "v1beta"})
    connect_config = {
        "response_modalities": ["AUDIO"],
        "output_audio_transcription": {},
        "system_instruction": _ONE_SHOT_SYSTEM + (f"\n\n{system}" if system else ""),
    }

    connection = live_client.aio.live.connect(
        model=_live_model(), config=gtypes.LiveConnectConfig(**connect_config)
    )
    session = await asyncio.wait_for(connection.__aenter__(), 30)
    try:
        await session.send_client_content(
            turns={"role": "user", "parts": parts}, turn_complete=True
        )
        chunks: list[str] = []

        async def drain() -> None:
            async for response in session.receive():
                server_content = getattr(response, "server_content", None)
                transcription = getattr(server_content, "output_transcription", None)
                if transcription is not None and transcription.text:
                    chunks.append(transcription.text)

        await asyncio.wait_for(drain(), timeout=timeout_s)
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(drain(), timeout=1.5)
        return "".join(chunks).strip()
    finally:
        with contextlib.suppress(Exception):
            await connection.__aexit__(None, None, None)


def _live_call(contents: Any, config: Any, timeout_ms: int, key: str):
    system = ""
    if config is not None:
        system = (
            getattr(config, "system_instruction", None)
            or (config.get("system_instruction") if isinstance(config, dict) else "")
            or ""
        )

    parts = _to_live_parts(contents)
    if not parts:
        return None

    if not _LIVE_SLOTS.acquire(timeout=_LIVE_SLOT_WAIT):
        raise RuntimeError("no free Live slot — leaving them for the conversation")

    result_box: dict[str, object] = {}

    def runner() -> None:
        try:
            result_box["text"] = asyncio.run(
                _live_turn(parts, str(system), key, max(10.0, timeout_ms / 1000.0))
            )
        except BaseException as exc:  # noqa: BLE001
            result_box["error"] = exc

    try:
        thread = threading.Thread(target=runner, daemon=True, name="gemini-live-oneshot")
        thread.start()
        thread.join(timeout=max(15.0, timeout_ms / 1000.0 + 20.0))
    finally:
        _LIVE_SLOTS.release()
    if "error" in result_box:
        raise result_box["error"]
    reply_text = result_box.get("text")
    return _Reply(reply_text) if reply_text else None


def call(
    contents: Any,
    tier: str = FAST,
    config: Any = None,
    timeout_ms: int = DEFAULT_TIMEOUT_MS,
    key: str = "",
):
    """Run one generation, walking the ladder until one answers."""
    ladder = _LADDERS.get(tier)
    if ladder is None:
        ladder = (tier,) + tuple(m for m in _LADDERS[SMART] if m != tier)

    resolved_key = key or api_key()
    if not resolved_key:
        print("[Gemini] no Gemini API key is configured")
        _LAST_ERRORS.clear()
        _LAST_ERRORS.append("no Gemini API key is configured")
        return None

    _LAST_ERRORS.clear()
    shared_client = None
    models_to_try = [m for m in ladder if not _cooling(m)] or list(ladder)
    for model_name in models_to_try:
        try:
            if model_name == LIVE:
                reply = _live_call(contents, config, timeout_ms, resolved_key)
                if reply is not None:
                    return reply
                raise RuntimeError("the Live turn came back empty")
            if shared_client is None:
                shared_client = client(timeout_ms=timeout_ms, key=resolved_key)
            request_kwargs = {"model": model_name, "contents": contents}
            if config is not None:
                request_kwargs["config"] = config
            return shared_client.models.generate_content(**request_kwargs)
        except Exception as exc:
            message = str(exc)
            _LAST_ERRORS.append(f"{model_name}: {type(exc).__name__}: {message[:160]}")
            if "429" in message or "RESOURCE_EXHAUSTED" in message:
                if getattr(config, "tools", None):
                    # Grounding quota is separate from the model's own quota and
                    # is usually simply not on the plan. Parking the model here
                    # would break every plain text call for the next five
                    # minutes, so leave it alone.
                    print(f"[Gemini] {model_name}: grounding quota refused (model not cooled)")
                else:
                    _cool(model_name)
                    print(f"[Gemini] {model_name}: out of quota — cooling down")
            else:
                print(f"[Gemini] {model_name}: {type(exc).__name__}: {message[:140]}")
    return None


def text(
    contents: Any,
    tier: str = FAST,
    config: Any = None,
    timeout_ms: int = DEFAULT_TIMEOUT_MS,
    key: str = "",
    default: str = "",
) -> str:
    response = call(contents, tier=tier, config=config, timeout_ms=timeout_ms, key=key)
    if response is None:
        return default
    return (getattr(response, "text", None) or "").strip() or default


def _parse_json(raw: str):
    """Pull the first JSON value out of a model reply.

    The old version sliced from the first "{" to the last "}", which turned a
    JSON array into its bare objects and made ``json.loads`` fail with
    "Extra data" - every extraction after that silently returned nothing.
    ``raw_decode`` instead stops at the end of the first complete value, so
    arrays, single objects, fenced blocks and trailing prose all work.
    """
    text = raw.strip()
    if text.startswith("```"):
        parts = text.split("```")
        if len(parts) >= 2:
            text = parts[1]
        if text.lstrip().lower().startswith("json"):
            text = text.lstrip()[4:]
    decoder = json.JSONDecoder()
    starts = sorted(p for p in (text.find("["), text.find("{")) if p >= 0)
    for start in starts:
        try:
            value, _ = decoder.raw_decode(text, start)
            return value
        except Exception:
            continue
    try:
        return json.loads(text)
    except Exception:
        return None


def as_json(
    contents: Any,
    tier: str = FAST,
    config: Any = None,
    timeout_ms: int = DEFAULT_TIMEOUT_MS,
    key: str = "",
    default=None,
):
    raw = text(contents, tier=tier, config=config, timeout_ms=timeout_ms, key=key)
    if not raw:
        return default
    parsed = _parse_json(raw)
    if parsed is None:
        print(f"[Gemini] reply was not JSON: {raw[:120]!r}")
        return default
    return parsed
