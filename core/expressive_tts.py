"""
Expressive TTS for Stonica — Gemini 3.8 TTS with style tags and sound effects.
Based on Stonic AI's tts_gemini.py, adapted for Stonica's architecture.
"""

from __future__ import annotations

import asyncio
import re
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Any, AsyncGenerator, Iterator

# Lazy imports for optional dependencies
_genai = None
_types = None
_logger = None
_ErrorFrame = None
_TTSAudioRawFrame = None
_GeminiTTSService = None
_Aggregation = None
_AggregationType = None
_SkipTagsAggregator = None
_assert_given = None


def _import_pipecat():
    global _ErrorFrame, _TTSAudioRawFrame, _GeminiTTSService, _Aggregation, _AggregationType, _SkipTagsAggregator, _assert_given
    if _ErrorFrame is None:
        try:
            from pipecat.frames.frames import ErrorFrame, TTSAudioRawFrame
            from pipecat.services.google.tts import GeminiTTSService
            from pipecat.utils.text.base_text_aggregator import Aggregation, AggregationType
            from pipecat.utils.text.skip_tags_aggregator import SkipTagsAggregator
            from pipecat.utils.types import assert_given
            _ErrorFrame = ErrorFrame
            _TTSAudioRawFrame = TTSAudioRawFrame
            _GeminiTTSService = GeminiTTSService
            _Aggregation = Aggregation
            _AggregationType = AggregationType
            _SkipTagsAggregator = SkipTagsAggregator
            _assert_given = assert_given
        except ImportError:
            pass


def _import_genai():
    global _genai, _types, _logger
    if _genai is None:
        try:
            from google import genai
            from google.genai import types
            from loguru import logger
            _genai = genai
            _types = types
            _logger = logger
        except ImportError:
            pass


_import_genai()

# pipecat is an optional dependency. The module still has to import without it:
# previously the class below subclassed a name that only existed inside
# _import_pipecat, so this whole action was rejected at startup ("Action
# rejected: expressive_speak.py"). Small stand-ins keep it importable, and the
# action itself degrades to its own "unavailable" message.
if _SkipTagsAggregator is None:

    class SkipTagsAggregator:  # type: ignore[no-redef]
        def __init__(self, *args, **kwargs):
            self._text = ""
            self._aggregation_type = _AggregationType or "sentence"

        async def aggregate(self, text):
            if False:
                yield None

else:
    SkipTagsAggregator = _SkipTagsAggregator  # type: ignore[assignment]

if _Aggregation is None:

    class Aggregation:  # type: ignore[no-redef]
        def __init__(self, text: str = "", type=None):
            self.text = text
            self.type = type

else:
    Aggregation = _Aggregation  # type: ignore[assignment,misc]

if _AggregationType is None:

    class AggregationType:  # type: ignore[no-redef]
        SENTENCE = "sentence"
        TOKEN = "token"
        WORD = "word"

else:
    AggregationType = _AggregationType  # type: ignore[assignment,misc]

if _GeminiTTSService is None:

    class GeminiTTSService:  # type: ignore[no-redef]
        """Stand-in so the pipecat service class can be defined without it.

        The action that actually speaks uses KeySpeech (direct API), so this
        base is never instantiated when pipecat is absent.
        """

        def __init__(self, *args, **kwargs):
            self.chunk_size = 0
            self.sample_rate = 24000
            self._text_aggregation_mode = AggregationType.TOKEN

else:
    GeminiTTSService = _GeminiTTSService  # type: ignore[assignment,misc]


# ─── Style & Sound parsing ────────────────────────────────────────────────

_BRACKET = re.compile(r"\[([^\[\]]*)\]")
_PARAGRAPH_BREAK = re.compile(r"\n\s*\n")

# Gemini 3.8 TTS supported sounds (ai.google.dev, speech generation)
SOUNDS = frozenset(
    "argh, breath, heavy breath, exhales, cackle, cheer, chuckle, cough, cry, gasp, giggle, groan, growl, "
    "grunt, grr, hiss, laugh, moan, pant, pff, phew, scream, shout, shriek, sigh, sneeze, snicker, snort, sob, "
    "throat-clearing, tsk, whimper, whispers, yawn, short pause, long pause".split(", ")
)

_DIRECTION = re.compile(r"[A-Za-z][A-Za-z ,'\-]{0,80}")
_BACK_TO_BASE = {"", "neutral", "normal"}


def tts_request(*, model: str, voice: str, text: str, style: str = "") -> dict[str, Any]:
    """Gemini 3.8 TTS request payload."""
    part: dict[str, Any] = {"text": text}
    if style:
        part["speech_metadata"] = {"style": style}
    return {
        "model": model,
        "contents": [{"role": "user", "parts": [part]}],
        "config": _types.GenerateContentConfig(
            response_modalities=["AUDIO"],
            speech_config=_types.SpeechConfig(voice_config=_types.VoiceConfig(voice=voice)),
        ),
    }


def audio_from_chunk(chunk: Any) -> Iterator[bytes]:
    """Extract audio bytes from Gemini response chunk."""
    candidate = chunk.candidates[0] if chunk.candidates else None
    for part in (candidate.content.parts if candidate and candidate.content else None) or []:
        if part.inline_data and part.inline_data.data:
            yield part.inline_data.data


def _sound(name: str) -> str | None:
    """Convert bracket sound name to Gemini TTS tag."""
    name = name.lower()
    stem = name.removesuffix("ing")
    for candidate in (name, name.removesuffix("s"), stem, f"{stem}e", f"short {name}"):
        if candidate in SOUNDS:
            return candidate
    words = name.split()
    return _sound(words[1]) if len(words) == 2 else None


def split_directions(text: str, style: str, base: str = "") -> tuple[list[tuple[str, str]], str]:
    """Parse [style] tags and [sound] tags from text."""
    segments: list[tuple[str, str]] = []
    spoken = ""

    def flush() -> None:
        nonlocal spoken
        line = " ".join(spoken.replace("[", " ").replace("]", " ").split())
        spoken = ""
        if any(char.isalnum() for char in line):
            segments.append((style, line))

    position = 0
    for match in _BRACKET.finditer(text):
        spoken += text[position : match.start()]
        position = match.end()
        inner = match.group(1).strip()
        sound = _sound(inner)
        if sound:
            spoken += f"<{sound}>"
        elif not inner or _DIRECTION.fullmatch(inner):
            flush()
            style = base if inner.lower() in _BACK_TO_BASE else inner
        else:
            spoken += f" {inner} "
    spoken += text[position:]
    flush()
    return segments, style


def split_reply(text: str, style: str, base: str = "") -> tuple[list[tuple[str, str]], str]:
    """Split reply into (style, spoken_text) segments, respecting paragraphs."""
    segments: list[tuple[str, str]] = []
    for index, paragraph in enumerate(_PARAGRAPH_BREAK.split(text)):
        if index:
            style = base
        parts, style = split_directions(paragraph, style, base)
        for part_style, spoken in parts:
            if segments and segments[-1][0] == part_style:
                segments[-1] = (part_style, f"{segments[-1][1]} {spoken}")
            else:
                segments.append((part_style, spoken))
    return segments, style


# ─── Reply chunking (first sentence fast, rest batched) ──────────────────

class ReplyChunkAggregator(SkipTagsAggregator):
    """Aggregate LLM tokens into TTS requests with smart batching."""

    def __init__(self, *, min_chars: int, next_min_chars: int, max_hold_secs: float, **kwargs):
        super().__init__([("[", "]")], **kwargs)
        self._min_chars = min_chars
        self._next_min_chars = next_min_chars
        self._max_hold_secs = max_hold_secs
        self._sent = 0
        self._held = ""
        self._held_since = 0.0

    @property
    def text(self) -> Aggregation:
        return Aggregation(text=f"{self._held}{self._text}".strip(" "), type=AggregationType.SENTENCE)

    async def aggregate(self, text: str) -> AsyncGenerator[Aggregation, None]:
        if self._aggregation_type == AggregationType.TOKEN:
            async for token in super().aggregate(text):
                yield token
            return

        async for sentence in super().aggregate(text):
            if self._sent == 0:
                self._sent = 1
                yield sentence
                continue
            if not self._held:
                self._held_since = time.monotonic()
            joiner = "" if not self._held or sentence.text.startswith("\n") else " "
            self._held += f"{joiner}{sentence.text}"
            if len(self._held) >= (self._min_chars if self._sent == 1 else self._next_min_chars):
                yield self._release()

        if self._held and time.monotonic() - self._held_since >= self._max_hold_secs:
            yield self._release()

    def _release(self) -> Aggregation:
        held, self._held = self._held, ""
        self._sent += 1
        return Aggregation(text=held, type=AggregationType.SENTENCE)

    async def flush(self) -> Aggregation | None:
        held, self._held = self._held, ""
        rest = await super().flush()
        self._sent = 0
        if self._aggregation_type == AggregationType.TOKEN:
            return rest
        tail = rest.text if rest else ""
        joiner = "" if not held or not tail or tail.startswith("\n") else " "
        text = f"{held}{joiner}{tail}"
        return Aggregation(text=text, type=AggregationType.SENTENCE) if text.strip() else None

    async def handle_interruption(self):
        await super().handle_interruption()
        self._held = ""
        self._sent = 0

    async def reset(self):
        await super().reset()
        self._held = ""
        self._sent = 0


# ─── Rate limit budget tracking ──────────────────────────────────────────

RATE_WINDOW_SECS = 60.0
DEFAULT_RETRY_SECS = 15.0
DAILY_QUOTA_BLOCK_SECS = 30 * 60.0
LIMIT_MEMORY_SECS = 5 * 60.0
MAX_WAIT_SECS = 6.0
STANDARD_INSTEAD_AFTER_SECS = 0.5

_LIMIT_CODES = {"gemini_daily_quota": "daily", "gemini_rate_limit": "rate"}

_RETRY_IN = re.compile(r"retry in (?:(\d+)h)?(?:(\d+)m)?([\d.]+)s", re.IGNORECASE)
_RETRY_DELAY = re.compile(r"retrydelay\W{0,8}([\d.]+)s", re.IGNORECASE)
_QUOTA_LIMIT = re.compile(r"limit:\s*(\d+)", re.IGNORECASE)


def _status_code(error: BaseException) -> int | None:
    for name in ("code", "status_code", "status"):
        value = getattr(error, name, None)
        if isinstance(value, int) and not isinstance(value, bool):
            return value
    return None


def classify_google_error(error: BaseException) -> str:
    text = str(error).lower()
    code = _status_code(error)
    if code == 429 or "resource_exhausted" in text or "quota" in text:
        return "daily" if "per_day" in text or "perday" in text or "per day" in text else "rate"
    if code in (401, 403) or "api key not valid" in text or "api_key_invalid" in text or "permission_denied" in text:
        return "auth"
    return "other"


def retry_secs(error: BaseException) -> float | None:
    text = str(error)
    match = _RETRY_IN.search(text)
    if match:
        hours, minutes, seconds = match.groups()
        return int(hours or 0) * 3600 + int(minutes or 0) * 60 + float(seconds) + 0.5
    match = _RETRY_DELAY.search(text)
    return float(match.group(1)) + 0.5 if match else None


@dataclass
class Budget:
    started: deque[float] = field(default_factory=deque)
    limit: int | None = None
    limit_at: float = 0.0
    daily_limit: int | None = None
    blocked_until: float = 0.0

    def wait_secs(self, now: float) -> float:
        while self.started and now - self.started[0] >= RATE_WINDOW_SECS:
            self.started.popleft()
        if self.limit is not None and now - self.limit_at >= LIMIT_MEMORY_SECS:
            self.limit = None
        wait = max(0.0, self.blocked_until - now)
        if self.limit is not None and len(self.started) >= self.limit:
            wait = max(wait, self.started[0] + RATE_WINDOW_SECS - now)
        return wait

    def hit_limit(self, error: BaseException, now: float, daily: bool) -> None:
        told = _QUOTA_LIMIT.search(str(error))
        if daily:
            self.daily_limit = int(told.group(1)) if told else None
            self.blocked_until = now + (retry_secs(error) or DAILY_QUOTA_BLOCK_SECS)
            return
        self.limit = max(1, int(told.group(1)) if told else len(self.started) - 1)
        self.limit_at = now
        self.blocked_until = now + (retry_secs(error) or DEFAULT_RETRY_SECS)


_budgets: dict[tuple[str, str], Budget] = {}


def _budget(key: str, model: str) -> Budget:
    import hashlib
    fingerprint = hashlib.sha256(key.encode()).hexdigest()[:16]
    return _budgets.setdefault((fingerprint, model), Budget())


@dataclass
class Lane:
    name: str
    key_name: str
    client: _genai.Client
    model: str
    budget: Budget


class SpeechLanes:
    """Multiple API keys/models for fallback."""

    def __init__(self, *, keys: list[tuple[str, str]], models: list[str]):
        key_of: dict[str, str] = {}
        for name, key in keys:
            if key and key not in key_of.values():
                key_of[name] = key
        self._clients = {name: _genai.Client(api_key=key) for name, key in key_of.items()}
        self._dead: dict[str, str] = {}
        self._lanes: list[Lane] = []
        for key_name, client in self._clients.items():
            for index, model in enumerate(dict.fromkeys(m for m in models if m)):
                name = key_name if index == 0 else f"{key_name}/alt"
                self._lanes.append(Lane(name, key_name, client, model, _budget(key_of[key_name], model)))
        if not self._lanes:
            raise RuntimeError("Gemini key missing")

    @property
    def primary(self) -> Lane:
        return self._lanes[0]

    def blocked_secs(self) -> float:
        now = time.monotonic()
        waits = [lane.budget.wait_secs(now) for lane in self._lanes if lane.key_name not in self._dead]
        return min(waits) if waits else 0.0

    async def check_key(self) -> None:
        lane = self.primary
        try:
            await lane.client.aio.models.get(model=lane.model)
        except Exception as error:
            if classify_google_error(error) == "auth":
                self._dead[lane.key_name] = str(error)[:200]
                if all(other.key_name in self._dead for other in self._lanes):
                    raise RuntimeError(f"Gemini key invalid: {error}") from error

    async def synthesize(self, build: callable, max_wait: float = MAX_WAIT_SECS) -> AsyncGenerator[bytes, None]:
        skipped: set[str] = set()
        reasons: list[str] = []
        deadline = time.monotonic() + max_wait
        while True:
            now = time.monotonic()
            open_lanes = [lane for lane in self._lanes if lane.name not in skipped and lane.key_name not in self._dead]
            if not open_lanes:
                raise RuntimeError(f"All lanes exhausted: {reasons}")
            waits = [(lane.budget.wait_secs(now), lane) for lane in open_lanes]
            wait, lane = min(waits, key=lambda item: item[0])
            if wait > 0:
                if now + wait > deadline:
                    raise RuntimeError(f"Timeout waiting for lane: {reasons}")
                await asyncio.sleep(wait + 0.05)
                continue

            lane.budget.started.append(now)
            started = False
            try:
                async for chunk in await lane.client.aio.models.generate_content_stream(**build(lane.model)):
                    for audio in audio_from_chunk(chunk):
                        started = True
                        yield audio
            except Exception as error:
                if started:
                    raise
                kind = classify_google_error(error)
                reasons.append(kind)
                if kind in ("rate", "daily"):
                    lane.budget.hit_limit(error, time.monotonic(), daily=kind == "daily")
                elif kind == "auth":
                    self._dead[lane.key_name] = str(error)[:200]
                else:
                    skipped.add(lane.name)
                continue
            if started:
                return
            skipped.add(lane.name)
            reasons.append("silent")

    async def close(self) -> None:
        for client in self._clients.values():
            try:
                await client.aio.aclose()
            except Exception:
                pass


class SpeechUnavailable(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


# ─── KeySpeech: Gemini 3.8 TTS ──────────────────────────────────────────

class KeySpeech:
    def __init__(self, *, lanes: SpeechLanes, voice: str):
        self._lanes = lanes
        self._voice = voice

    async def check(self) -> None:
        await self._lanes.check_key()

    def blocked_secs(self) -> float:
        return self._lanes.blocked_secs()

    async def speak(self, text: str, style: str, max_wait: float = MAX_WAIT_SECS) -> AsyncGenerator[bytes, None]:
        def build(model: str) -> dict[str, Any]:
            return tts_request(model=model, voice=self._voice, text=text, style=style)
        async for audio in self._lanes.synthesize(build, max_wait):
            yield audio

    async def close(self) -> None:
        await self._lanes.close()


# ─── LiveSpeech fallback (Gemini Live API) ──────────────────────────────

LIVE_SESSION_MAX_AGE_SECS = 7 * 60
LIVE_CONNECT_TIMEOUT_SECS = 15.0
LIVE_ROTATE_AFTER_SECS = 1.5
LIVE_TOKEN_PATH = "/v1/byok/live-token"


def live_line(text: str, style: str) -> str:
    return f"DELIVERY: {style}\nLINE: {text}"


class GatewayRefused(Exception):
    def __init__(self, status: int, kind: str, message: str):
        super().__init__(f"{status} {kind}: {message}")
        self.status, self.kind, self.message = status, kind, message


class LiveTokens:
    def __init__(self, *, gateway: str, token: str, headers: dict[str, str], model: str, timeout: float = LIVE_CONNECT_TIMEOUT_SECS):
        self._url = f"{gateway}{LIVE_TOKEN_PATH}"
        self._headers = {"authorization": f"Bearer {token}", **headers}
        self._model = model
        self._timeout = timeout

    async def __call__(self) -> str:
        import httpx
        body = {
            "model": self._model,
            "setup": {"model": f"models/{self._model}", "systemInstruction": {"parts": [{"text": ""}]}},
        }
        try:
            async with httpx.AsyncClient(timeout=self._timeout) as http:
                response = await http.post(self._url, json=body, headers=self._headers)
        except httpx.HTTPError as error:
            raise GatewayRefused(0, "network", f"Gateway unreachable: {error}") from error
        try:
            data = response.json()
        except ValueError:
            data = {}
        if response.status_code != 200:
            inner = data.get("error") if isinstance(data, dict) and isinstance(data.get("error"), dict) else {}
            kind = str(inner.get("type") or "")
            message = " ".join(str(inner.get("message") or "").split())[:200]
            raise GatewayRefused(response.status_code, kind, f"{message}".strip() or f"HTTP {response.status_code}")
        name = str(data.get("token") or "") if isinstance(data, dict) else ""
        if not name.startswith("auth_tokens/"):
            raise GatewayRefused(502, "byok_upstream", "token_failed")
        return name


def live_client(token: str) -> Any:
    import warnings
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        return _genai.Client(api_key=token, http_options=_types.HttpOptions(api_version="v1alpha"))


class LiveSpeech:
    def __init__(self, *, model: str, voice: str, mint: callable, make_client: callable = live_client):
        self._mint = mint
        self._make_client = make_client
        self._client: Any = None
        self._model = model
        self._voice = voice
        self._config = _types.LiveConnectConfig(
            response_modalities=[_types.Modality.AUDIO],
            speech_config=_types.SpeechConfig(
                voice_config=_types.VoiceConfig(prebuilt_voice_config=_types.PrebuiltVoiceConfig(voice_name=voice))
            ),
        )
        self._session: Any = None
        self._session_ctx: Any = None
        self._opened_at = 0.0
        self._used = False
        self._connecting: asyncio.Task | None = None
        self._rotating: asyncio.Task | None = None

    async def check(self) -> None:
        try:
            await self._ready()
        except Exception as error:
            raise RuntimeError(f"Live unavailable: {error}") from error

    async def new_reply(self) -> None:
        if self._used:
            self._reconnect()

    async def _open(self) -> None:
        await self._close_session()
        token = await asyncio.wait_for(self._mint(), LIVE_CONNECT_TIMEOUT_SECS)
        self._client = self._make_client(token)
        self._session_ctx = self._client.aio.live.connect(model=self._model, config=self._config)
        self._session = await asyncio.wait_for(self._session_ctx.__aenter__(), LIVE_CONNECT_TIMEOUT_SECS)
        self._opened_at = time.monotonic()
        self._used = False

    async def _close_session(self) -> None:
        context, self._session_ctx, self._session = self._session_ctx, None, None
        client, self._client = self._client, None
        if context is not None:
            try:
                await context.__aexit__(None, None, None)
            except Exception:
                pass
        if client is not None:
            try:
                await client.aio.aclose()
            except Exception:
                pass

    def _reconnect(self) -> None:
        self._cancel_rotation()
        if self._connecting is not None and not self._connecting.done():
            return
        self._session = None
        self._connecting = asyncio.create_task(self._open())

    def _rotate_soon(self) -> None:
        self._cancel_rotation()
        self._rotating = asyncio.create_task(self._rotate_later())

    async def _rotate_later(self) -> None:
        await asyncio.sleep(LIVE_ROTATE_AFTER_SECS)
        self._rotating = None
        self._reconnect()

    def _cancel_rotation(self) -> None:
        task, self._rotating = self._rotating, None
        if task is not None and not task.done() and task is not asyncio.current_task():
            task.cancel()

    async def _ready(self) -> Any:
        expired = self._session is not None and time.monotonic() - self._opened_at > LIVE_SESSION_MAX_AGE_SECS
        if self._session is None or expired:
            if self._connecting is None or self._connecting.done():
                self._reconnect()
            await self._connecting
        return self._session

    async def speak(self, text: str, style: str) -> AsyncGenerator[bytes, None]:
        self._cancel_rotation()
        finished = False
        try:
            session = await self._ready()
            self._used = True
            await session.send_client_content(
                turns=_types.Content(role="user", parts=[_types.Part(text=live_line(text, style))]),
                turn_complete=True,
            )
            got_audio = False
            async for message in session.receive():
                if message.data:
                    got_audio = True
                    yield message.data
                if message.server_content and message.server_content.turn_complete:
                    finished = True
                    break
            if not got_audio:
                raise RuntimeError("No audio from Live")
        finally:
            if finished and time.monotonic() - self._opened_at <= LIVE_SESSION_MAX_AGE_SECS:
                self._rotate_soon()
            else:
                self._reconnect()

    async def close(self) -> None:
        self._cancel_rotation()
        task, self._connecting = self._connecting, None
        if task is not None and not task.done():
            task.cancel()
        await self._close_session()


# ─── ExpressiveSpeech: TTS primary, Live fallback on quota ──────────────

class ExpressiveSpeech:
    def __init__(
        self,
        *,
        key: KeySpeech,
        make_standard: callable,
        notify: callable = None,
    ):
        self._key = key
        self._make_standard = make_standard
        self._standard: Any = None
        self._notify = notify
        self._told = ""

    def _standard_speaker(self) -> Any:
        if self._standard is None:
            self._standard = self._make_standard()
        return self._standard

    async def check(self) -> None:
        await self._key.check()
        if self._key.blocked_secs() > RATE_WINDOW_SECS * 2:
            await self._standard_speaker().check()

    async def new_reply(self) -> None:
        await self._key.new_reply()
        if self._standard is not None:
            await self._standard.new_reply()

    async def _tell(self, why: str) -> None:
        if self._told == why or self._told == "daily":
            return
        self._told = why
        if self._notify is not None:
            try:
                await self._notify({"type": "stonic-voice", "voice": "standard", "why": why})
            except Exception:
                pass

    async def speak(self, text: str, style: str) -> AsyncGenerator[bytes, None]:
        started = False
        try:
            async for audio in self._key.speak(text, style, max_wait=STANDARD_INSTEAD_AFTER_SECS):
                started = True
                yield audio
            return
        except SpeechUnavailable as error:
            if started or error.code not in _LIMIT_CODES:
                raise
            why = _LIMIT_CODES[error.code]
        await self._tell(why)
        async for audio in self._standard_speaker().speak(text, style):
            yield audio

    async def close(self) -> None:
        await self._key.close()
        if self._standard is not None:
            await self._standard.close()


# ─── Service: GeminiDirectedTTSService ───────────────────────────────────

class ExpressiveTTSService(GeminiTTSService):
    def __init__(
        self,
        *,
        speaker: ExpressiveSpeech,
        style: str = "",
        chunk_min_chars: int = 220,
        chunk_next_min_chars: int = 400,
        chunk_max_hold_secs: float = 1.0,
        **kwargs,
    ):
        self._speaker = speaker
        super().__init__(use_genai=True, **kwargs)
        self._base_style = style.strip()
        self._style = self._base_style
        self._check_task: asyncio.Task | None = None
        self._text_aggregator = ReplyChunkAggregator(
            min_chars=chunk_min_chars,
            next_min_chars=chunk_next_min_chars,
            max_hold_secs=chunk_max_hold_secs,
            aggregation_type=self._text_aggregation_mode,
        )

    def _create_client(self, credentials: str | None, credentials_path: str | None) -> Any:
        return None

    async def start(self, frame):
        await super().start(frame)
        self._check_task = asyncio.create_task(self._check())

    async def _check(self) -> None:
        try:
            await self._speaker.check()
        except Exception as error:
            await self.push_error(error_msg=f"expressive_tts: {error}")

    async def _close_client(self):
        task, self._check_task = self._check_task, None
        if task is not None and not task.done():
            task.cancel()
        await self._speaker.close()

    async def on_turn_context_created(self, context_id: str):
        await super().on_turn_context_created(context_id)
        self._style = self._base_style
        await self._speaker.new_reply()

    async def _push_tts_frames(self, src_frame, *args, **kwargs):
        if src_frame.text.lstrip().startswith("\n"):
            self._style = self._base_style
        await super()._push_tts_frames(src_frame, *args, **kwargs)

    async def _run_genai_tts(self, text: str, context_id: str):
        from stonic_expressive_tts import split_reply, starts_paragraph
        segments, self._style = split_reply(text, self._style, self._base_style)
        chunk_size = self.chunk_size or self.sample_rate or 24000
        first_chunk = True
        try:
            for style, spoken in segments:
                await self.start_tts_usage_metrics(spoken)
                buffer = b""
                async for audio in self._speaker.speak(spoken, style):
                    if first_chunk:
                        await self.stop_ttfb_metrics()
                        first_chunk = False
                    buffer += audio
                    while len(buffer) >= chunk_size:
                        piece, buffer = buffer[:chunk_size], buffer[chunk_size:]
                        yield TTSAudioRawFrame(piece, self.sample_rate, 1, context_id=context_id)
                buffer = buffer[: len(buffer) - (len(buffer) % 2)]
                if buffer:
                    yield TTSAudioRawFrame(buffer, self.sample_rate, 1, context_id=context_id)
        except SpeechUnavailable as error:
            yield ErrorFrame(error=f"expressive_tts:{error.code}: {error}")
        except Exception as error:
            yield ErrorFrame(error=f"Voice error: {error}")