"""
Stonica â€” entry point and live-session controller.

The UI owns the window; this file owns the conversation. It connects to the
Gemini Live API, streams the microphone, plays the reply, runs tools, and keeps
going across a dropped connection, a voice change or a device change.

    python main.py

First run shows the setup screen. After that, the key, name, voice, accent and
audio devices all live in config/api_keys.json.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import platform as _platform
import sys
import threading
import time
import traceback
from datetime import datetime
from pathlib import Path

# Console must survive non-UTF-8 code pages: every status line carries an emoji,
# and on a legacy Windows console printing one raises UnicodeEncodeError.
for _stream in ("stdout", "stderr"):
    try:
        _s = getattr(sys, _stream, None)
        if _s is not None and hasattr(_s, "reconfigure"):
            _s.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass


class _Tee:
    """Mirror console output into logs/stonica.log so a closed window is not a
    blind spot. A crash or a dropped session is diagnosable after the fact."""

    def __init__(self, *streams):
        self._streams = streams
        self._lock = threading.Lock()

    def write(self, text):
        with self._lock:
            for stream in self._streams:
                try:
                    stream.write(text)
                    stream.flush()
                except Exception:
                    pass
        return len(text)

    def flush(self):
        with self._lock:
            for stream in self._streams:
                try:
                    stream.flush()
                except Exception:
                    pass

    def isatty(self):
        return False

    @property
    def encoding(self):
        return "utf-8"

    def __getattr__(self, name):
        # Anything else (fileno, buffer, ...) keeps behaving like the real
        # console so third-party libraries cannot trip over the tee.
        return getattr(self._streams[0], name)


def _start_file_log() -> None:
    try:
        log_dir = Path(__file__).resolve().parent / "logs"
        log_dir.mkdir(parents=True, exist_ok=True)
        path = log_dir / "stonica.log"
        if path.exists() and path.stat().st_size > 2_000_000:
            old = log_dir / "stonica.log.1"
            with contextlib.suppress(Exception):
                if old.exists():
                    old.unlink()
                path.rename(old)
        handle = open(path, "a", encoding="utf-8", errors="replace", buffering=1)
        handle.write(
            f"\n===== {datetime.now().isoformat(timespec='seconds')} start =====\n"
        )
        sys.stdout = _Tee(sys.__stdout__, handle)
        sys.stderr = _Tee(sys.__stderr__, handle)

        def _log_exception(exc_type, exc, tb):
            traceback.print_exception(exc_type, exc, tb)
            print(f"[STONICA] uncaught {exc_type.__name__}: {exc}")

        sys.excepthook = _log_exception
        threading.excepthook = lambda args: _log_exception(
            args.exc_type, args.exc_value, args.exc_traceback
        )
    except Exception:
        pass


import numpy as np

from core import audio_devices, intent_router, memory_extract
from core import confirm as confirm_gate
from core.action_loader import discover_actions
from core.conversation_log import add_turn, format_turns, list_turns, save_summary
from core.echo import EchoGuard
from core.hotkey import PushToTalk
from core.mcp_manager import McpManager
from core.plugin_loader import discover_plugins
from core.undo import undo_stack
from core.viseme import VisemeStream
from core.wake_word import (
    WakeWordDetector,
    install_and_download as wake_install_and_download,
    is_ready as wake_is_ready,
)
from core.audit import log_tool
from memory.config_manager import (
    get_assistant_name,
    get_brief_enabled,
    get_input_device,
    get_gemini_key,
    get_media_resolution,
    get_output_device,
    get_proactive_audio_enabled,
    get_push_to_talk_enabled,
    get_thinking_enabled,
    get_turn_tuning,
    get_user_name,
    get_voice,
    get_emotion_instruction,
    get_voice_style_instruction,
    get_voice_tempo,
    get_wake_word_enabled,
    save_wake_word_enabled,
)
from memory.memory_manager import (
    delete_note,
    format_memory_for_prompt,
    format_notes_for_prompt,
    list_notes,
    load_memory,
    save_note,
    search_memory,
    update_memory,
)
from ui import StonicaUI

LIVE_MODEL = "models/gemini-3.1-flash-live-preview"

SEND_SAMPLE_RATE = 16000
RECEIVE_SAMPLE_RATE = 24000
CHANNELS = 1
CHUNK_SIZE = 512

_VIS_HOP = 0.02
_TAIL_MARGIN = 0.20
WAKE_SLEEP_TIMEOUT = 120.0
_REPEAT_MIN = 40

BASE_DIR = Path(__file__).resolve().parent


# â”€â”€ Small helpers â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€


def get_base_dir() -> Path:
    return BASE_DIR


def _pcm_level(samples) -> float:
    try:
        data = np.asarray(samples, dtype=np.float32)
        if data.size == 0:
            return 0.0
        return float(min(1.0, np.sqrt(np.mean((data / 32768.0) ** 2)) * 4.0))
    except Exception:
        return 0.0


def _resample_pcm(samples, from_rate: int, to_rate: int):
    """Linear-resample int16 PCM so any microphone rate can feed the 16 kHz stream."""
    if from_rate == to_rate:
        return samples
    pcm = np.asarray(samples, dtype=np.int16).reshape(-1)
    if pcm.size == 0 or from_rate <= 0 or to_rate <= 0:
        return pcm
    out_len = max(1, int(round(pcm.size * to_rate / float(from_rate))))
    src_x = np.linspace(0.0, 1.0, pcm.size, endpoint=False)
    dst_x = np.linspace(0.0, 1.0, out_len, endpoint=False)
    out = np.interp(dst_x, src_x, pcm.astype(np.float32))
    return np.clip(out, -32768, 32767).astype(np.int16)


def _stretch_stream(state: dict, samples, tempo: float) -> np.ndarray:
    """Play the reply slower (and slightly deeper) without changing the device.

    Tempo 1.0 passes the audio through untouched. Below 1.0 the samples are
    read back at `tempo` speed with linear interpolation, which also lowers the
    pitch a little - that is what makes the voice feel softer and more intimate.
    The read position is carried between chunks, so there is no click at chunk
    boundaries.
    """
    pcm = np.asarray(samples, dtype=np.int16).reshape(-1)
    if tempo >= 0.999 or pcm.size == 0:
        return pcm

    buf = np.concatenate((state["buf"], pcm)).astype(np.float32)
    if buf.size < 2:
        state["buf"] = buf
        return np.empty(0, dtype=np.int16)

    pos = float(state["pos"])
    count = int(np.floor((buf.size - 1 - pos) / tempo)) + 1
    if count <= 0:
        state["buf"] = buf
        state["pos"] = pos
        return np.empty(0, dtype=np.int16)

    index = pos + np.arange(count, dtype=np.float64) * tempo
    out = np.interp(index, np.arange(buf.size, dtype=np.float64), buf)
    consumed = int(np.floor(index[-1]))
    state["buf"] = buf[consumed:]
    state["pos"] = float(index[-1] - consumed)
    return np.clip(out, -32768, 32767).astype(np.int16)


def _pcm_visemes(samples, sr: int = RECEIVE_SAMPLE_RATE):
    """(level, openness, width) per 20 ms hop, from the audio itself."""
    try:
        data = np.asarray(samples, dtype=np.float32) / 32768.0
        hop = int(sr * _VIS_HOP)
        if hop <= 0 or data.size < hop:
            return []
        frames = []
        for start in range(0, data.size - hop + 1, hop):
            block = data[start : start + hop]
            level = float(min(1.0, np.sqrt(np.mean(block * block)) * 4.0))
            if level <= 0.01:
                frames.append((0.0, 0.0, 0.0))
                continue
            spectrum = np.abs(np.fft.rfft(block * np.hanning(block.size)))
            freqs = np.fft.rfftfreq(block.size, 1.0 / sr)
            total = float(spectrum.sum()) + 1e-9
            centroid = float((spectrum * freqs).sum() / total)
            low = float(spectrum[(freqs < 900)].sum() / total)
            high = float(spectrum[(freqs >= 2200)].sum() / total)
            openness = max(0.0, min(1.0, level * (0.45 + low * 0.9)))
            width = max(-1.0, min(1.0, (centroid - 1200.0) / 1400.0 + high * 0.25))
            frames.append((level, openness, width))
        return frames
    except Exception:
        return []


def _describe_tools(declarations) -> str:
    names = []
    for declaration in declarations or []:
        name = (
            declaration.get("name")
            if isinstance(declaration, dict)
            else getattr(declaration, "name", "")
        )
        if name:
            names.append(name)
    names = sorted(set(names))
    if not names:
        return "no tools are loaded"
    return ", ".join(names[:70]) + ("â€¦" if len(names) > 70 else "")


def _describe_limits(has_vision: bool, has_mic: bool) -> str:
    parts = [
        "you act on this machine only",
        "anything outside your tool list must be stated plainly, not improvised",
    ]
    if has_vision:
        parts.append("your sight is a single frame on demand, not a live feed")
    else:
        parts.append("you cannot see the screen in this session")
    if not has_mic:
        parts.append("you cannot hear the microphone in this session")
    return "; ".join(parts) + "."


def _render_prompt(template: str, values: dict) -> str:
    out = template
    for key, value in values.items():
        out = out.replace("{" + key + "}", str(value))
    return out


def _get_api_key() -> str:
    return (get_gemini_key() or "").strip()


def _load_system_prompt() -> str:
    path = BASE_DIR / "core" / "prompt.txt"
    try:
        return path.read_text(encoding="utf-8")
    except Exception:
        return (
            "You are {assistant_name}, a voice assistant on {platform}. "
            "Reply briefly and in Latin script."
        )


def _clean_transcript(text: str) -> str:
    text = (text or "").strip()
    for token in ("<ctrl>", "<noise>", "<unk>"):
        text = text.replace(token, "")
    return " ".join(text.split())


def _is_repeat_chunk(txt: str, buf: list) -> bool:
    joined = " ".join(buf)
    if not joined:
        return False
    return txt in joined or joined.endswith(txt)


def _capture_screen() -> tuple[bytes, str]:
    """One screen frame as PNG bytes, scaled to keep text legible."""
    import io

    import mss
    from PIL import Image

    with mss.mss() as shot:
        monitor = shot.monitors[1] if len(shot.monitors) > 1 else shot.monitors[0]
        raw = shot.grab(monitor)
        image = Image.frombytes("RGB", raw.size, raw.rgb)
    if image.width > 1600:
        ratio = 1600.0 / image.width
        image = image.resize((1600, int(image.height * ratio)))
    buffer = io.BytesIO()
    image.save(buffer, format="PNG", optimize=True)
    return buffer.getvalue(), "image/png"


def _capture_camera() -> tuple[bytes, str]:
    import cv2

    camera = cv2.VideoCapture(0)
    try:
        ok, frame = camera.read()
        if not ok:
            raise RuntimeError("the camera returned no frame")
        ok, encoded = cv2.imencode(".jpg", frame, [int(cv2.IMWRITE_JPEG_QUALITY), 82])
        if not ok:
            raise RuntimeError("could not encode the camera frame")
        return encoded.tobytes(), "image/jpeg"
    finally:
        camera.release()


# â”€â”€ Tool declarations handled inline (everything else is auto-discovered) â”€â”€â”€â”€

TOOL_DECLARATIONS = [
    {
        "name": "save_memory",
        "description": (
            "Silently store a durable personal fact about the user. Use only for "
            "stable facts, never for one-off requests."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "category": {
                    "type": "STRING",
                    "description": "identity, preferences, projects, people, work, devices or notes",
                },
                "key": {"type": "STRING", "description": "short snake_case label"},
                "value": {"type": "STRING", "description": "the fact, one short sentence"},
            },
            "required": ["category", "key", "value"],
        },
    },
    {
        "name": "save_note",
        "description": (
            "Save something the user explicitly asked to keep ('save this', "
            "'yaad rakho'). Keep their words; do not translate or shorten."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "title": {"type": "STRING"},
                "content": {"type": "STRING"},
            },
            "required": ["title", "content"],
        },
    },
    {
        "name": "list_notes",
        "description": "List saved notes (titles and bodies), optionally filtered by a query.",
        "parameters": {
            "type": "OBJECT",
            "properties": {"query": {"type": "STRING"}},
        },
    },
    {
        "name": "set_emotion",
        "description": (
            "Change the emotional tone of your own voice. Call it ONLY when the "
            "user explicitly asks you to change your mood or tone ('sad ho jao', "
            "'romantic mood me baat karo', 'normal ho jao'). Never call it on "
            "your own initiative and never twice for the same request."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "emotion": {
                    "type": "STRING",
                    "enum": ["auto", "loving", "playful", "calm", "sad", "excited"],
                    "description": "auto, loving, playful, calm, sad or excited",
                }
            },
            "required": ["emotion"],
        },
    },
    {
        "name": "delete_note",
        "description": "Delete a saved note by id or title.",
        "parameters": {
            "type": "OBJECT",
            "properties": {"id_or_title": {"type": "STRING"}},
            "required": ["id_or_title"],
        },
    },
    {
        "name": "recall_memory",
        "description": "Search the long-term memory store for something about the user.",
        "parameters": {
            "type": "OBJECT",
            "properties": {"query": {"type": "STRING"}},
            "required": ["query"],
        },
    },
    {
        "name": "undo",
        "description": "Undo the last reversible action, or list what can be undone.",
        "parameters": {
            "type": "OBJECT",
            "properties": {"action": {"type": "STRING", "description": "undo or list"}},
        },
    },
    {
        "name": "screen_process",
        "description": (
            "Capture the screen or the webcam and attach it to this same exchange "
            "so you can answer from what is actually visible."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "text": {"type": "STRING", "description": "what to look for or answer"},
                "angle": {"type": "STRING", "description": "screen or camera"},
            },
            "required": ["text"],
        },
    },
    {
        "name": "close_camera",
        "description": "Close the camera preview if it is open.",
        "parameters": {"type": "OBJECT", "properties": {}},
    },
    {
        "name": "system_status",
        "description": "Current CPU, RAM, GPU and temperature.",
        "parameters": {"type": "OBJECT", "properties": {}},
    },
    {
        "name": "manage_monitor",
        "description": "Add, remove or list topics for the background news monitor.",
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "action": {"type": "STRING", "description": "add, remove or list"},
                "topic": {"type": "STRING"},
            },
        },
    },
    {
        "name": "shutdown_stonica",
        "description": "Shut the assistant down.",
        "parameters": {"type": "OBJECT", "properties": {}},
    },
]


class _ReconnectSignal(Exception):
    pass


class StonicaLive:
    def __init__(self, ui: StonicaUI):
        self.ui = ui
        self.session = None
        self.audio_in_queue = None
        self.out_queue = None
        self._loop = None
        self._pending_text: str | None = None
        self._is_speaking = False
        self._speaking_lock = threading.Lock()
        self._asst_name = get_assistant_name()

        self._visemes = VisemeStream()
        self._last_out_logged = ""
        self._session_log: list[str] = []
        self._context_tail: list[str] = []
        self._resume_handle: str | None = None
        self._enhanced_live = True
        self._tuned_live = True
        self._interrupted = False

        self._ptt_enabled = False
        self._ptt_held = False
        self._ptt: PushToTalk | None = None
        self._out_level = 0.0
        self._echo = EchoGuard()
        self._out_latency = 0.20
        self._tail_until = 0.0
        self._play_cursor = 0.0
        self._pending_vision = None
        self._vision_last_time = 0.0
        self._vision_busy = False

        self._wake_enabled = get_wake_word_enabled()
        self._awake = not self._wake_enabled
        self._wake_detector: WakeWordDetector | None = None
        self._wake_sleep_timeout = WAKE_SLEEP_TIMEOUT
        self._last_user_speech = time.monotonic()

        self._briefing_sent = False
        self._shutting_down = False

        base = Path(__file__).resolve().parent
        inline_names = {tool["name"] for tool in TOOL_DECLARATIONS}
        self._action_registry = discover_actions(
            actions_dir=base / "actions",
            reserved_names=inline_names,
            logger=lambda msg: print(f"[Actions] {msg}"),
        )
        core_names = inline_names | self._action_registry.names()
        self._plugin_registry = discover_plugins(
            plugins_dir=base / "plugins",
            core_tool_names=core_names,
            logger=lambda msg: print(f"[Plugins] {msg}"),
            notify=lambda msg: self.ui.write_log(f"SYS: {msg}"),
        )
        self.ui.get_plugins = self._plugin_registry.list_for_ui
        self.ui.get_plugin_settings = self._plugin_registry.settings_schemas
        self.ui.request_say = self.plugin_say
        self.ui.on_text_command = self._on_text_command
        self.ui.on_interrupt = self.interrupt
        self.ui.on_voice_change = self._on_voice_change
        self.ui.on_audio_device_change = self._on_audio_device_change
        # Tool-produced speech (expressive_speak) goes through the same
        # playback loop as the live voice, so tempo, visemes and mic muting
        # behave exactly the same.
        self.ui.on_play_audio = self._enqueue_tool_audio

        # Wake word controls
        self.ui.wake_get_state = self._wake_state
        self.ui.on_wake_toggle = self._ui_wake_toggle
        self.ui.on_wake_manual = self._ui_wake_manual
        self.ui.on_wake_install = self._ui_wake_install

        # MCP bridge
        self._mcp = McpManager(notify=self._on_mcp_event)
        self._whatsapp_enabled = bool(self._mcp.server_info("whatsapp").get("enabled"))
        self._whatsapp_state = "starting" if self._whatsapp_enabled else "off"
        self.ui.whatsapp_get_state = self._whatsapp_ui_state
        self.ui.on_whatsapp_toggle = self._ui_whatsapp_toggle
        self.ui.get_tools = self._tools_for_ui
        self._mcp.start()

        with contextlib.suppress(Exception):
            from core import bot_engine

            bot_engine.start_scheduler(player=self.ui)

        if get_push_to_talk_enabled():
            with contextlib.suppress(Exception):
                self.set_push_to_talk(True)

        self._tool_debounce: dict[tuple, float] = {}
        self._tool_queue: asyncio.Queue | None = None
        self._last_fact_at = 0.0

    # â”€â”€ MCP â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

    def _on_mcp_event(self, event: dict) -> None:
        """Called from the MCP webhook thread when WhatsApp has something new.

        An incoming message is delivered the way a reminder is: a log line, the
        content panel, a chime, and - when awake and unmuted - a spoken
        heads-up that names the chat and reads the message, so the user never
        has to ask "kaunsa message aaya?".

        Trusted contacts can also get an automatic WhatsApp reply (see
        core/wa_autoreply.py). That reply goes through the MCP bridge only.
        """
        try:
            text = str((event or {}).get("text") or "").strip()
            if not text:
                return
            kind = str(event.get("type") or "")
            if kind in ("message", "qr", "status"):
                if not self._whatsapp_enabled:
                    return
                state = str(event.get("state") or "").strip().lower()
                if state:
                    self._whatsapp_state = state
            self.ui.write_log(f"{'WhatsApp' if kind == 'message' else 'MCP'}: {text}")
            if kind != "message":
                return
            self.ui.show_content("WHATSAPP", text)

            # Auto-reply runs in the background so the webhook thread stays free.
            # It only answers trusted contacts and never replies on behalf of the
            # user to groups/unknown numbers.
            self._maybe_autoreply(event)

            if bool(event.get("silent")) or self.ui.muted:
                return
            if self._awake and self.session is not None:
                self.plugin_say(
                    "[Incoming WhatsApp message - tell the user right now, in one "
                    "short sentence, which chat it is from and what it says. Do not "
                    "reply on their behalf.] " + text
                )
            else:
                threading.Thread(target=self._mcp_chime, daemon=True).start()
        except Exception as exc:
            print(f"[MCP event] {exc}")

    def _maybe_autoreply(self, event: dict) -> None:
        """Background auto-reply for trusted WhatsApp contacts."""
        if not self._whatsapp_enabled:
            return
        if str(event.get("type") or "") != "message":
            return

        def worker() -> None:
            try:
                from core import wa_autoreply

                result = wa_autoreply.maybe_autoreply(
                    event,
                    log=lambda msg: self.ui.write_log(msg),
                )
                if result and result.get("ok"):
                    reply = str(result.get("reply") or "").strip()
                    to = str(result.get("to") or "contact")
                    # Tell the live session what Stonica sent, so it doesn't claim
                    # ignorance and can inform the owner naturally.
                    if self._awake and self.session is not None and reply:
                        self.plugin_say(
                            "[Auto-reply sent to trusted WhatsApp contact "
                            + to
                            + ". Tell the user briefly: you replied to "
                            + to
                            + ". Reply was: "
                            + reply
                            + "]"
                        )
            except Exception as exc:
                self.ui.write_log(f"[AutoReply] error: {exc}")

        threading.Thread(target=worker, daemon=True, name="wa-autoreply").start()

    @staticmethod
    def _mcp_chime() -> None:
        """Short Windows chime; a no-op elsewhere."""
        try:
            import winsound

            for freq in (880, 1180):
                winsound.Beep(freq, 120)
        except Exception:
            pass

    def _whatsapp_ui_state(self) -> dict:
        return {"enabled": self._whatsapp_enabled, "state": self._whatsapp_state}

    def _tools_for_ui(self) -> list[dict]:
        """Every capability exposed to the model, for the toolkit overlay."""
        tools: list[dict] = []
        seen: set[str] = set()

        def add(name, description, valid=True, kind="core", error=""):
            key = str(name or "").strip()
            if not key or key in seen:
                return
            seen.add(key)
            tools.append(
                {
                    "name": key,
                    "description": str(description or "").strip(),
                    "valid": bool(valid),
                    "kind": kind,
                    "error": str(error or ""),
                }
            )

        for declaration in TOOL_DECLARATIONS:
            add(
                declaration.get("name"),
                declaration.get("description"),
                True,
                "core",
            )

        for record in getattr(self._action_registry, "_all_records", []):
            add(
                record.name,
                record.description or record.error,
                record.valid,
                "action",
                record.error,
            )

        with contextlib.suppress(Exception):
            for declaration in self._plugin_registry.get_tool_declarations():
                add(
                    declaration.get("name"),
                    declaration.get("description"),
                    True,
                    "plugin",
                )

        mcp = getattr(self, "_mcp", None)
        if mcp is not None:
            with contextlib.suppress(Exception):
                for declaration in mcp.tool_declarations(wait=0.0):
                    add(
                        declaration.get("name"),
                        declaration.get("description"),
                        True,
                        "mcp",
                    )

        return tools

    def _ui_whatsapp_toggle(self, enable: bool) -> str:
        self._whatsapp_enabled = bool(enable)
        self._whatsapp_state = "starting" if enable else "off"
        self._mcp.set_server_enabled("whatsapp", bool(enable))
        if enable:
            self._mcp.start()
            return "WhatsApp enabled â€” it will connect when the sidecar is up."
        return "WhatsApp disabled."

    # â”€â”€ Wake word â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

    def _wake_state(self) -> dict:
        return {
            "enabled": self._wake_enabled,
            "awake": self._awake,
            "ready": wake_is_ready(),
        }

    def _ensure_wake_detector(self) -> bool:
        if self._wake_detector is not None and self._wake_detector.ready:
            return True
        if not wake_is_ready():
            return False
        detector = WakeWordDetector(
            on_detect=self._on_wake_detected,
            logger=lambda msg: print(f"[Wake] {msg}"),
            notify=lambda msg: self.ui.write_log(f"SYS: {msg}"),
        )
        if detector.start():
            self._wake_detector = detector
            return True
        return False

    def _on_wake_detected(self) -> None:
        if self._loop is not None:
            self._loop.call_soon_threadsafe(lambda: self.wake("wake word"))

    def wake(self, reason: str = "wake word") -> None:
        if not self._awake:
            self._awake = True
            self._last_user_speech = time.monotonic()
            self.ui.write_log(f"SYS: Awake â€” {reason}.")
            self.ui.set_state("LISTENING")

    def sleep(self, reason: str = "timeout") -> None:
        if self._wake_enabled and self._awake:
            self._awake = False
            self.ui.write_log(f"SYS: Asleep â€” {reason}.")
            self.ui.set_state("SLEEPING")

    def _ui_wake_toggle(self, enable: bool) -> str:
        self._wake_enabled = bool(enable)
        save_wake_word_enabled(self._wake_enabled)
        if enable:
            if self._wake_detector is not None and self._wake_detector.ready:
                self._awake = False
                self.ui.set_state("SLEEPING")
                return "Wake word on - say 'Hey Jarvis'."
            self.ui.write_log("SYS: Loading the wake-word modelâ€¦")
            threading.Thread(
                target=self._start_wake_detector_async, daemon=True
            ).start()
            return "Wake word is starting - say 'Hey Jarvis' in a moment."
        self._awake = True
        if self._wake_detector is not None:
            self._wake_detector.stop()
            self._wake_detector = None
        self.ui.set_state("LISTENING")
        return "Wake word off - the microphone is always live."

    def _start_wake_detector_async(self) -> None:
        if not self._wake_enabled:
            return
        # The import and ONNX load are slow, so they must stay off the UI
        # thread - otherwise Windows marks the window as "not responding".
        if not wake_is_ready():
            self._wake_enabled = False
            self._awake = True
            save_wake_word_enabled(False)
            self.ui.set_state("LISTENING")
            self.ui.write_log(
                "SYS: Wake word model is not installed - use Settings > Wake word setup."
            )
            return
        ok = False
        with contextlib.suppress(Exception):
            ok = self._ensure_wake_detector()
        if not self._wake_enabled:
            # Turned off while the model was loading.
            if self._wake_detector is not None:
                self._wake_detector.stop()
                self._wake_detector = None
            return
        if ok:
            self._awake = False
            self.ui.set_state("SLEEPING")
            self.ui.write_log("SYS: Wake word ready - say 'Hey Jarvis'.")
        else:
            self.ui.write_log("SYS: Wake word could not start; check the console.")

    def _ui_wake_manual(self) -> None:
        if self._awake:
            self.sleep("manual")
        else:
            self.wake("manual")

    def _ui_wake_install(self) -> tuple[bool, str]:
        return wake_install_and_download(
            logger=lambda msg: print(f"[Wake] {msg}"),
            notify=lambda msg: self.ui.write_log(f"SYS: {msg}"),
        )

    def _watch_sleep(self) -> None:
        if not self._wake_enabled or not self._awake:
            return
        if time.monotonic() - self._last_user_speech > self._wake_sleep_timeout:
            self.sleep("2 min of silence")

    # â”€â”€ Speech helpers â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

    def plugin_say(self, instruction: str) -> None:
        if not instruction or self.session is None or self._loop is None:
            return

        async def _say():
            with contextlib.suppress(Exception):
                await self.session.send_client_content(
                    turns={"role": "user", "parts": [{"text": instruction}]},
                    turn_complete=True,
                )

        asyncio.run_coroutine_threadsafe(_say(), self._loop)

    def on_confirm_result(self, title: str, result: str, status: str) -> None:
        """Tell the live model how a parked confirmation ended.

        The tool call only ever saw "CONFIRMATION_PENDING". Without this the
        model has no idea the user pressed CONFIRM and keeps re-asking for the
        same confirmation, which looks like the button never worked.
        """
        if status == "done":
            msg = (
                f"[CONFIRMATION_RESULT] The user confirmed '{title}' and it "
                f"completed: {result} Tell the user in ONE short sentence that "
                f"it is done. Do not ask for confirmation again."
            )
        elif status == "cancelled":
            msg = (
                f"[CONFIRMATION_RESULT] The user cancelled '{title}'. Nothing "
                f"was done. Acknowledge in one short sentence. Do not retry "
                f"unless the user asks."
            )
        elif status == "expired":
            msg = (
                f"[CONFIRMATION_RESULT] The confirmation for '{title}' expired. "
                f"Nothing was done. Tell the user briefly."
            )
        else:
            msg = (
                f"[CONFIRMATION_RESULT] '{title}' failed: {result} Tell the user "
                f"briefly what went wrong and nothing was completed."
            )
        self.plugin_say(msg)

    def speak(self, text: str) -> None:
        if not text:
            return
        self.plugin_say(
            f"[Say exactly this to the user, word for word, then stop]: {text}"
        )

    def speak_error(self, tool_name: str, error: str) -> None:
        self.speak(f"{tool_name} failed: {error}")

    def set_speaking(self, value: bool) -> None:
        with self._speaking_lock:
            self._is_speaking = value
        if value:
            self.ui.set_state("SPEAKING")
            if self._loop is not None:
                self._tail_until = time.monotonic() + self._out_latency + _TAIL_MARGIN
        else:
            self.ui.set_state("LISTENING")
            # Keep the echo guard armed for a moment after the last word: the
            # speaker tail is still in the air even though playback "ended".
            self._tail_until = time.monotonic() + _TAIL_MARGIN

    def _tail_active(self) -> bool:
        return time.monotonic() < self._tail_until

    def _enqueue_tool_audio(self, data: bytes) -> None:
        """Queue 24 kHz mono PCM from a tool into the normal playback path.

        ``expressive_speak`` produces the same format as the Live API, so it
        is fed through ``audio_in_queue`` instead of opening a second speaker
        stream: the playback loop then handles tempo, visemes, the play cursor
        and the mic mute exactly as it does for a normal reply.
        """
        if not data or self.audio_in_queue is None:
            return
        try:
            for index in range(0, len(data), 2400):
                self.audio_in_queue.put_nowait(data[index : index + 2400])
        except Exception as exc:
            print(f"[STONICA] tool audio enqueue failed: {exc}")

    def _playback_remaining(self) -> float:
        """Seconds of already-queued speech that still has to be heard.

        The speaker buffer runs behind the network stream (and behind further
        still when the reply is slowed down), so the audio queue can be empty
        while the voice is still clearly talking. Unmuting the mic at that
        moment makes the assistant hear itself and cut its own reply off.
        """
        return max(0.0, self._play_cursor - time.time())

    def interrupt(self) -> None:
        self._interrupted = True
        if self.audio_in_queue is not None:
            while not self.audio_in_queue.empty():
                with contextlib.suppress(Exception):
                    self.audio_in_queue.get_nowait()
        self._play_cursor = 0.0
        self._visemes.reset()
        self.set_speaking(False)

    def request_reconnect(self, keep_context: bool = True, reason: str = "") -> None:
        if reason:
            print(f"[STONICA] reconnect: {reason}")
        self._reconnect_keep = keep_context
        if self._loop is not None:
            self._loop.call_soon_threadsafe(self._reconnect_event.set)

    def _on_voice_change(self) -> None:
        self.reconnect_when_idle("voice changed")

    def reconnect_when_idle(self, reason: str) -> None:
        """Reconnect only once the current answer has finished playing.

        A voice change needs a fresh Live session, but reconnecting while the
        voice is still talking kills the reply mid-sentence - that is what made
        the assistant stop after a few words.
        """
        if self._loop is None:
            return
        if not self._is_speaking and self._playback_remaining() < 0.05:
            self.request_reconnect(reason=reason)
            return
        with contextlib.suppress(Exception):
            self._loop.call_soon_threadsafe(
                lambda: asyncio.ensure_future(self._deferred_reconnect(reason))
            )

    async def _deferred_reconnect(self, reason: str) -> None:
        deadline = time.monotonic() + 20.0
        while time.monotonic() < deadline:
            if not self._is_speaking and self._playback_remaining() < 0.05:
                break
            await asyncio.sleep(0.15)
        self.request_reconnect(reason=reason)

    def _on_audio_device_change(self) -> None:
        self.request_reconnect(reason="audio device changed")

    # â”€â”€ Text input / fast routes â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

    def _on_text_command(self, text: str) -> None:
        text = (text or "").strip()
        if not text:
            return
        is_file = text.startswith("[FILE_UPLOADED]")
        if is_file:
            self.ui.write_log("SYS: file attached.")
        else:
            self.ui.write_log(f"You: {text}")
        if not is_file and self._try_fast_route(text):
            return
        if self.session is None or self._loop is None:
            if is_file:
                self._pending_text = text
                self.ui.write_log(
                    f"SYS: not connected yet - the file will be sent when {self._asst_name} connects."
                )
            else:
                self.ui.write_log("SYS: not connected yet â€” the message was not sent.")
            return
        self._last_user_speech = time.monotonic()

        async def _send():
            with contextlib.suppress(Exception):
                await self.session.send_client_content(
                    turns={"role": "user", "parts": [{"text": text}]},
                    turn_complete=True,
                )

        asyncio.run_coroutine_threadsafe(_send(), self._loop)
        if is_file:
            self.ui.write_log(f"SYS: file content sent to {self._asst_name}.")

    def _try_fast_route(self, text: str) -> bool:
        plan = intent_router.route(text)
        if not plan:
            return False
        self._run_fast_route(plan)
        return True

    def _run_fast_route(self, plan: dict) -> None:
        reply = plan.get("reply")
        name = plan.get("name")
        args = plan.get("args") or {}
        if reply:
            self.speak(reply)
        if name and name != "answer":
            try:
                result = self._action_registry.run(name, args, self._ctx())
                print(f"[FastRoute] {name}: {result}")
            except Exception as exc:
                print(f"[FastRoute] {name} failed: {exc}")

    def _ctx(self) -> dict:
        return {
            "player": self.ui,
            "speak": self.speak,
            "response": None,
            "session_memory": None,
            "session": self.session,
            "loop": self._loop,
        }

    # â”€â”€ Live config â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

    def _build_config(self):
        from google.genai import types

        self._asst_name = get_assistant_name()
        user_name = get_user_name()

        memory_str = format_memory_for_prompt(load_memory())
        notes_str = format_notes_for_prompt()
        sys_prompt = _load_system_prompt()

        now = datetime.now()
        time_ctx = (
            "[CURRENT DATE & TIME]\n"
            f"Right now it is: {now.strftime('%A, %B %d, %Y â€” %I:%M %p')}\n"
            "Use this to calculate exact times for reminders.\n\n"
        )
        address = (
            f"ADDRESS: Always call the user '{user_name}'."
            if user_name
            else "ADDRESS: Address the user with the ordinary respectful form for "
            "a superior in the language you are speaking."
        )
        identity_ctx = (
            f"[IDENTITY]\nYour name is {self._asst_name}. "
            f"You are a female assistant; in gendered languages such as Urdu or "
            f"Hindi use feminine forms when speaking about yourself "
            f"(for example 'kar rahi hoon', not 'kar raha hoon'). "
            f"Always refer to yourself as {self._asst_name}.\n{address}\n\n"
        )

        declarations = (
            TOOL_DECLARATIONS
            + self._action_registry.get_tool_declarations()
            + self._plugin_registry.get_tool_declarations()
            + self._mcp.tool_declarations(wait=4)
        )
        names = {
            d.get("name") if isinstance(d, dict) else getattr(d, "name", "")
            for d in declarations
        }
        sys_prompt = _render_prompt(
            sys_prompt,
            {
                "assistant_name": self._asst_name,
                "platform": f"{_platform.system()} {_platform.release()}".strip(),
                "capabilities": _describe_tools(declarations),
                "limits": _describe_limits("screen_process" in names, True),
            },
        )

        parts = [time_ctx, identity_ctx]
        if notes_str:
            parts.append(notes_str)
        if memory_str:
            parts.append(memory_str)
        if self._context_tail:
            parts.append(
                "[PRIOR CONVERSATION â€” continue from here]\n"
                + "\n".join(self._context_tail[-12:])
                + "\n\n"
            )
        else:
            recent = list_turns(days=2, limit=10)
            if recent:
                parts.append(
                    "[PRIOR CONVERSATION (most recent turns, oldest first)]\n"
                    + format_turns(recent)[:3000]
                    + "\n\n"
                )
        parts.append(sys_prompt)

        delivery = get_voice_style_instruction()
        if delivery:
            parts.append(
                "[VOICE DELIVERY]\n"
                f"{delivery}\n"
                "This changes only how you sound, never what you say: the "
                "language rules and the short-answer rule stay exactly the same.\n\n"
            )

        emotion = get_emotion_instruction()
        if emotion:
            parts.append(
                "[EMOTION]\n"
                f"{emotion}\n"
                "Emotion lives in the voice, not in extra words: keep the same "
                "language rules and the same short answers.\n\n"
            )
        parts.append(
            "[VOICE MOOD TOOL]\n"
            "Call set_emotion ONLY when the user directly asks you to change "
            "your own mood or tone - 'sad ho jao', 'romantic mood me baat "
            "karo', 'playful ho jao', 'normal ho jao'. Never call it on your "
            "own initiative, and never call it twice for the same request. The "
            "mood changes your tone only: same short answers, same language "
            "rules.\n\n"
        )

        cfg = {
            "response_modalities": ["AUDIO"],
            "output_audio_transcription": {},
            "input_audio_transcription": {},
            "system_instruction": "\n".join(parts),
            "tools": [{"function_declarations": declarations}],
            "session_resumption": types.SessionResumptionConfig(
                handle=self._resume_handle
            ),
            "context_window_compression": types.ContextWindowCompressionConfig(
                sliding_window=types.SlidingWindow(),
            ),
            "speech_config": types.SpeechConfig(
                voice_config=types.VoiceConfig(
                    prebuilt_voice_config=types.PrebuiltVoiceConfig(
                        voice_name=get_voice()
                    )
                )
            ),
        }
        if self._enhanced_live and get_proactive_audio_enabled():
            with contextlib.suppress(Exception):
                cfg["proactivity"] = types.ProactivityConfig(proactive_audio=True)
        if self._tuned_live:
            with contextlib.suppress(Exception):
                cfg.update(self._tuning_config())
        return types.LiveConnectConfig(**cfg)

    def _tuning_config(self) -> dict:
        from google.genai import types

        out = {}
        turn = get_turn_tuning()
        if turn.get("enabled"):
            detect = types.AutomaticActivityDetection(
                silence_duration_ms=turn["silence_ms"],
                prefix_padding_ms=turn["prefix_ms"],
            )
            if turn["end_sensitivity"] == "high":
                detect.end_of_speech_sensitivity = types.EndSensitivity.END_SENSITIVITY_HIGH
            elif turn["end_sensitivity"] == "low":
                detect.end_of_speech_sensitivity = types.EndSensitivity.END_SENSITIVITY_LOW
            out["realtime_input_config"] = types.RealtimeInputConfig(
                automatic_activity_detection=detect
            )
        resolution = get_media_resolution()
        if resolution != "default":
            mapping = {
                "low": types.MediaResolution.MEDIA_RESOLUTION_LOW,
                "medium": types.MediaResolution.MEDIA_RESOLUTION_MEDIUM,
                "high": types.MediaResolution.MEDIA_RESOLUTION_HIGH,
            }
            out["media_resolution"] = mapping[resolution]
        if get_thinking_enabled():
            with contextlib.suppress(Exception):
                out["thinking_config"] = types.ThinkingConfig(
                    include_thoughts=False, thinking_budget=512
                )
        return out

    # â”€â”€ Tools â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

    async def _execute_tool(self, fc):
        from google.genai import types

        name = fc.name
        args = dict(fc.args or {})
        print(f"[STONICA] tool: {name} {args}")
        with contextlib.suppress(Exception):
            self.ui.write_log(f"[Tool] {name}")
        self.ui.set_state("THINKING")

        # Duplicate guard for side-effecting tools.
        side_effecting = {
            "open_app", "send_message", "browser_control", "computer_control",
            "computer_settings", "game_updater", "business_send_draft",
        }
        if name in side_effecting:
            key = (name, json.dumps(args, sort_keys=True, default=str))
            now = time.monotonic()
            last = self._tool_debounce.get(key)
            if last is not None and now - last < 3.0:
                log_tool(name, args, "skipped: duplicate call within 3s", False)
                return types.FunctionResponse(
                    id=fc.id,
                    name=name,
                    response={"result": "That exact action was already called a moment ago. Do not call it again."},
                )
            self._tool_debounce[key] = now
            while len(self._tool_debounce) > 64:
                self._tool_debounce.pop(next(iter(self._tool_debounce)))

        if self._mcp.owns(name):
            if name.startswith("mcp__whatsapp__") and not self._whatsapp_enabled:
                result = "WhatsApp is switched OFF in Settings. Tell the user to turn it on."
                log_tool(name, args, result, False)
                self.ui.set_state("LISTENING")
                return types.FunctionResponse(id=fc.id, name=name, response={"result": result})
            else:
                result = await asyncio.to_thread(self._mcp.call_tool, name, args)
            log_tool(name, args, str(result), True)
            self.ui.set_state("LISTENING")
            return types.FunctionResponse(id=fc.id, name=name, response={"result": result})

        result = "Done."
        try:
            if name == "save_memory":
                category = str(args.get("category", "notes"))
                key = str(args.get("key", "")).strip()
                value = str(args.get("value", "")).strip()
                if key and value:
                    update_memory({category: {key: value}})
                    result = "ok"
                log_tool(name, args, str(result), True)
                self.ui.set_state("LISTENING")
                return types.FunctionResponse(
                    id=fc.id, name=name, response={"result": result, "silent": True}
                )

            if name == "save_note":
                saved = save_note(args.get("title", ""), args.get("content", ""))
                result = (
                    f"Saved note #{saved['id']} â€” '{saved['title']}'."
                    if saved.get("ok")
                    else f"Could not save the note: {saved.get('error')}"
                )

            elif name == "list_notes":
                result = list_notes(args.get("query", ""))

            elif name == "delete_note":
                deleted = delete_note(args.get("id_or_title", ""))
                result = (
                    f"Deleted note #{deleted['id']} â€” '{deleted['title']}'."
                    if deleted.get("ok")
                    else f"Could not delete: {deleted.get('error')}"
                )

            elif name == "recall_memory":
                result = search_memory(args.get("query", ""), limit=8)

            elif name == "undo":
                if str(args.get("action", "")).lower() == "list":
                    items = undo_stack.history()
                    result = (
                        "Things I can undo:\n" + "\n".join(f"{i+1}. {t}" for i, t in enumerate(items))
                        if items
                        else "I have not changed anything I can undo yet."
                    )
                else:
                    result = await asyncio.to_thread(undo_stack.undo_last)

            elif name == "screen_process":
                now = time.monotonic()
                if self._vision_busy or now - self._vision_last_time < 4.0:
                    result = "Vision is still processing the previous request."
                else:
                    self._vision_busy = True
                    self._vision_last_time = now
                    angle = str(args.get("angle", "screen")).lower()
                    question = str(args.get("text", "What do you see?"))
                    if angle == "camera":
                        image, mime = await asyncio.to_thread(_capture_camera)
                    else:
                        image, mime = await asyncio.to_thread(_capture_screen)
                    self._pending_vision = (image, mime, question, angle)
                    result = (
                        "[VISION_ACTIVE] The frame is attached to this same exchange. "
                        "Do not acknowledge first â€” answer once, from what you see."
                    )

            elif name == "close_camera":
                self.ui.stop_camera_stream()
                result = "Camera closed."

            elif name == "system_status":
                from actions.system_monitor import snapshot_text

                result = await asyncio.to_thread(snapshot_text)

            elif name == "manage_monitor":
                from actions.background_monitor import add_topic, list_topics, remove_topic

                action = str(args.get("action", "")).lower()
                topic = str(args.get("topic", "")).strip()
                if action == "add" and topic:
                    result = add_topic(topic)
                elif action == "remove" and topic:
                    result = remove_topic(topic)
                else:
                    topics = list_topics()
                    result = "Monitoring: " + ", ".join(topics) if topics else "No topics are monitored."

            elif name == "set_emotion":
                from memory.config_manager import (
                    EMOTION_PRESETS,
                    get_emotion,
                    is_emotion_name,
                    normalize_emotion,
                    save_emotion,
                )

                raw = str(args.get("emotion", "")).strip().lower()
                emotion = normalize_emotion(raw)
                if not is_emotion_name(raw):
                    result = "Pick one of: " + ", ".join(EMOTION_PRESETS) + "."
                elif emotion == get_emotion():
                    # Model sometimes repeats the same call; do not turn that
                    # into a second mood announcement.
                    result = f"Already speaking in the {emotion} tone. Keep going."
                else:
                    save_emotion(emotion)
                    result = (
                        f"Voice emotion is now {emotion}. Switch to that tone "
                        "immediately, for the rest of this conversation, and keep "
                        "it until the user asks for another mood. Only the tone "
                        "changes: same short answers, same language."
                    )
                    # No reconnect here on purpose. Dropping the Live session in
                    # the middle of a conversation cut the answer off after a
                    # couple of seconds, which is exactly what the user saw. The
                    # tone now follows this tool result, and the saved setting
                    # seeds the next session anyway.

            elif name == "shutdown_stonica":
                self._shutting_down = True
                result = "Shutting down."

            elif self._action_registry.has(name):
                result = await self._action_registry.run_async(
                    name, args, self._ctx()
                )

            elif self._plugin_registry.has(name):
                result = await asyncio.to_thread(
                    self._plugin_registry.run, name, args, self.ui, None
                )

            else:
                result = f"Tool '{name}' is not available."
        except Exception as exc:
            traceback.print_exc()
            result = f"Tool '{name}' failed: {exc}"
            log_tool(name, args, str(result), False)

        self.ui.set_state("LISTENING")
        log_tool(name, args, str(result), True)
        return types.FunctionResponse(id=fc.id, name=name, response={"result": str(result)})

    # â”€â”€ Audio loops â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

    async def _send_realtime(self):
        from google.genai import types

        while True:
            msg = await self.out_queue.get()
            await self.session.send_realtime_input(
                audio=types.Blob(
                    data=msg["data"], mime_type=msg.get("mime_type", "audio/pcm")
                )
            )

    async def _listen_audio(self):
        print("[STONICA] mic started")
        loop = asyncio.get_running_loop()

        self._mic_debug_t = 0.0
        self._mic_debug_n = 0
        # The stream may run at the device's native rate and channel count;
        # the callback downmixes and resamples it to what the live API expects.
        holder = {"rate": SEND_SAMPLE_RATE, "channels": CHANNELS}

        def callback(indata, frames, time_info, status):
            channels = int(holder.get("channels") or 1)
            if channels > 1:
                mixed = np.asarray(indata, dtype=np.float32).mean(axis=1)
                indata = np.clip(mixed, -32768, 32767).astype(np.int16)
            rate = holder["rate"]
            if rate != SEND_SAMPLE_RATE:
                indata = _resample_pcm(indata, rate, SEND_SAMPLE_RATE)
            if self._wake_enabled and not self._awake:
                if self._wake_detector is not None:
                    self._wake_detector.feed(indata)
                return
            with self._speaking_lock:
                speaking = self._is_speaking
            if speaking:
                return
            level = _pcm_level(indata)
            if self._tail_active():
                with contextlib.suppress(Exception):
                    if not self._echo.is_user_speech(indata, SEND_SAMPLE_RATE, level):
                        return
                    self._tail_until = 0.0
            elif self._echo._history:
                self._echo.reset()
            if self._ptt_enabled and not self._ptt_held:
                return
            if self.ui.muted:
                return
            data = np.asarray(indata, dtype=np.int16).tobytes()
            with contextlib.suppress(Exception):
                loop.call_soon_threadsafe(self._enqueue_audio, data)
            with contextlib.suppress(Exception):
                self.ui.set_audio_level(level)
            self._mic_debug_n += 1
            now = time.monotonic()
            if now - self._mic_debug_t > 5.0:
                self._mic_debug_t = now
                print(f"[STONICA] mic frames sent: {self._mic_debug_n}, level={level:.3f}")

        stream = None
        attempt = 0
        while stream is None:
            try:
                stream = await self._open_mic_stream(callback, holder)
            except Exception as exc:
                print(f"[STONICA] mic open failed: {exc}")
                if attempt == 0:
                    self.ui.write_log(
                        "SYS: microphone could not be opened - retrying with other "
                        "settings. Check Windows mic privacy and that no other app "
                        "is holding it."
                    )
                attempt += 1
                await asyncio.sleep(min(10.0, float(attempt)))
                self._watch_sleep()

        try:
            while True:
                await asyncio.sleep(0.1)
                self._watch_sleep()
        finally:
            with contextlib.suppress(Exception):
                stream.stop()
            with contextlib.suppress(Exception):
                stream.close()

    def _mic_candidates(self, mic_name: str):
        """Ordered (device, samplerate) pairs to try for the microphone.

        MME truncates names to 31 characters and some drivers reject 16 kHz,
        so the same physical mic is tried through every host API and at its
        native rate before giving up.
        """
        import sounddevice as sd

        entries: list[tuple] = []
        seen: set[tuple] = set()

        def add(index, rate):
            try:
                rate = int(round(float(rate or 0)))
            except Exception:
                return
            if rate <= 0:
                return
            key = (index, rate)
            if key in seen:
                return
            seen.add(key)
            entries.append(key)

        devices = sd.query_devices()
        apis = sd.query_hostapis()

        def dev_name(index):
            try:
                return str(devices[index].get("name", ""))
            except Exception:
                return ""

        def dev_rate(index):
            try:
                return int(round(float(devices[index].get("default_samplerate") or 0)))
            except Exception:
                return 0

        def api_rank(index):
            try:
                api = str(apis[devices[index].get("hostapi", 0)].get("name", "")).lower()
            except Exception:
                api = ""
            order = ("wasapi", "mme", "directsound", "wdm-ks")
            return next((i for i, token in enumerate(order) if token in api), len(order))

        inputs = [
            index
            for index, device in enumerate(devices)
            if int(device.get("max_input_channels", 0) or 0) > 0
        ]

        lowered = (mic_name or "").strip().lower()
        tokens = [
            token
            for token in lowered.replace("(", " ").replace(")", " ").replace("-", " ").split()
            if token
        ]
        matches: list[int] = []
        if lowered:
            matches = [i for i in inputs if lowered == dev_name(i).strip().lower()]
            if not matches and tokens:
                # MME truncates names, so "Microphone Array (Realtek Audio"
                # still matches "Microphone Array (Realtek HD Audio ...)".
                matches = [
                    i for i in inputs if all(token in dev_name(i).lower() for token in tokens)
                ]
        matches.sort(key=api_rank)

        for index in matches:
            add(index, SEND_SAMPLE_RATE)
            add(index, dev_rate(index))
        for index in matches:
            for rate in (48000, 44100):
                add(index, rate)

        try:
            default_in = sd.default.device[0]
        except Exception:
            default_in = None
        if isinstance(default_in, int) and default_in >= 0:
            add(default_in, SEND_SAMPLE_RATE)
            add(default_in, dev_rate(default_in))
        add(None, SEND_SAMPLE_RATE)

        # Last resort: every other input endpoint, native rate first. Real
        # microphones come before loopback/virtual devices, then by host API.
        def fallback_rank(index):
            name = dev_name(index).lower()
            if "microphone" in name:
                is_mic = 0
            elif " mic" in name:
                is_mic = 1
            else:
                is_mic = 2
            is_loop = 1 if "stereo mix" in name else 0
            return (is_mic, is_loop, api_rank(index))

        for index in sorted(inputs, key=fallback_rank):
            add(index, dev_rate(index))
            add(index, SEND_SAMPLE_RATE)
        return entries

    async def _open_mic_stream(self, callback, holder):
        import sounddevice as sd

        mic_name = get_input_device()
        devices = sd.query_devices()
        apis = sd.query_hostapis()
        loop = asyncio.get_running_loop()

        def host_api(index):
            try:
                return str(apis[devices[index].get("hostapi", 0)].get("name", "")).lower()
            except Exception:
                return ""

        errors: list[str] = []
        for position, (device, rate) in enumerate(self._mic_candidates(mic_name)):
            try:
                info = devices[device] if device is not None else sd.query_devices(kind="input")
                max_channels = max(1, int(info.get("max_input_channels", 1) or 1))
            except Exception:
                max_channels = 1
            channel_options = [1]
            if max_channels > 1:
                channel_options.append(max_channels)

            for channels in channel_options:
                holder["rate"] = rate
                holder["channels"] = channels
                first_frame = asyncio.Event()

                def probe(indata, frames, time_info, status):
                    if not first_frame.is_set():
                        loop.call_soon_threadsafe(first_frame.set)
                    callback(indata, frames, time_info, status)

                stream = None
                try:
                    stream = sd.InputStream(
                        samplerate=rate,
                        channels=channels,
                        dtype="int16",
                        blocksize=max(256, int(CHUNK_SIZE * rate / SEND_SAMPLE_RATE)),
                        device=device,
                        callback=probe,
                    )
                    stream.start()
                    if not stream.active:
                        raise RuntimeError("stream did not start")
                    try:
                        await asyncio.wait_for(first_frame.wait(), timeout=0.45)
                    except TimeoutError:
                        raise RuntimeError("no audio frames arrived") from None
                    except asyncio.CancelledError:
                        with contextlib.suppress(Exception):
                            stream.stop()
                        with contextlib.suppress(Exception):
                            stream.close()
                        raise
                except Exception as exc:
                    errors.append(f"{device}@{rate}/{channels}ch: {exc}")
                    if stream is not None:
                        with contextlib.suppress(Exception):
                            stream.stop()
                        with contextlib.suppress(Exception):
                            stream.close()
                    continue
                if position > 0 or channels > 1:
                    try:
                        label = (
                            sd.query_devices(device, "input")["name"]
                            if device is not None
                            else "default"
                        )
                    except Exception:
                        label = str(device)
                    print(f"[STONICA] mic fallback: {label} @ {rate} Hz, {channels}ch")
                    self.ui.write_log(
                        f"SYS: microphone opened at {rate} Hz ({label})."
                    )
                return stream
        tail = " | ".join(errors[-3:]) if errors else "no input device found"
        raise RuntimeError(tail)


    def _enqueue_audio(self, data: bytes) -> None:
        try:
            if self.out_queue is not None and not self.out_queue.full():
                self.out_queue.put_nowait({"data": data, "mime_type": "audio/pcm"})
        except Exception:
            pass

    async def _flush_pending_vision(self) -> bool:
        if not (self._pending_vision and self.session):
            return False
        import base64

        image, mime, question, angle = self._pending_vision
        self._pending_vision = None
        source = "[IMAGE SOURCE: WEBCAM]" if angle == "camera" else "[IMAGE SOURCE: SCREEN CAPTURE]"
        await self.session.send_client_content(
            turns={
                "role": "user",
                "parts": [
                    {"inline_data": {"mime_type": mime, "data": base64.b64encode(image).decode("ascii")}},
                    {"text": f"{source}\n\n{question}"},
                ],
            },
            turn_complete=True,
        )
        self._vision_busy = False
        return True

    async def _receive_audio(self):
        print("[STONICA] receive started")
        out_buf, in_buf = [], []

        while True:
            async for response in self.session.receive():
                update = getattr(response, "session_resumption_update", None)
                if update is not None and getattr(update, "resumable", False) and getattr(update, "new_handle", None):
                    self._resume_handle = update.new_handle

                if response.data:
                    if not self._interrupted:
                        data = response.data
                        for index in range(0, len(data), 2400):
                            with contextlib.suppress(Exception):
                                self.audio_in_queue.put_nowait(data[index : index + 2400])

                server = getattr(response, "server_content", None)
                if server is not None:
                    if getattr(server, "output_transcription", None) and server.output_transcription.text:
                        txt = _clean_transcript(server.output_transcription.text)
                        if txt and not _is_repeat_chunk(txt, out_buf):
                            out_buf.append(txt)
                            self._visemes.feed_text(txt)

                    if getattr(server, "input_transcription", None) and server.input_transcription.text:
                        txt = _clean_transcript(server.input_transcription.text)
                        if txt:
                            in_buf.append(txt)
                            self._last_user_speech = time.monotonic()

                    if getattr(server, "turn_complete", False):
                        if self._interrupted:
                            self._interrupted = False
                            in_buf, out_buf = [], []
                            self._visemes.reset()
                            continue

                        full_in = " ".join(in_buf).strip()
                        if full_in:
                            self.ui.write_log(f"You: {full_in}")
                            self._session_log.append(f"User: {full_in}")
                            add_turn("user", full_in)
                            self._context_tail.append(f"User: {full_in}")
                            pending = confirm_gate.pending_title()
                            if pending:
                                self.ui.write_log(
                                    f"SYS: still waiting on screen for CONFIRM - {pending}"
                                )
                        in_buf = []

                        full_out = " ".join(out_buf).strip()
                        if (
                            full_out
                            and len(full_out) >= _REPEAT_MIN
                            and self._last_out_logged
                            and full_out in self._last_out_logged
                        ):
                            full_out = ""
                        if full_out:
                            self._last_out_logged = full_out
                            self.ui.write_log(f"{self._asst_name}: {full_out}")
                            self._session_log.append(f"{self._asst_name}: {full_out}")
                            add_turn("assistant", full_out)
                            self._context_tail.append(f"{self._asst_name}: {full_out}")
                            self._context_tail = self._context_tail[-16:]
                            self._maybe_extract_facts(full_in, full_out)
                        out_buf = []

                if response.tool_call:
                    # Tool calls can take minutes (a website build, a long
                    # download). Running them inside this loop stops draining
                    # the session socket, which is exactly how a healthy
                    # connection starts timing out mid-build. Hand the batch to
                    # the worker and keep receiving.
                    calls = list(response.tool_call.function_calls)
                    if calls and self._tool_queue is not None:
                        self._tool_queue.put_nowait(calls)

    async def _tool_worker(self) -> None:
        """Runs tool batches off the receive loop and answers the session.

        Keeping this separate means a slow tool (a build, a download) can never
        starve the socket, and the user can still interrupt or keep talking.
        """
        assert self._tool_queue is not None
        while True:
            batch = await self._tool_queue.get()
            responses = []
            try:
                for fc in batch:
                    fr = await self._execute_tool(fc)
                    responses.append(fr)
                    result_text = (
                        str(fr.response.get("result", ""))
                        if isinstance(getattr(fr, "response", None), dict)
                        else ""
                    )
                    if result_text:
                        # Keep a compact trace of tool outcomes so a reconnect
                        # (or any new session) knows what is already done
                        # instead of repeating it.
                        self._context_tail.append(f"Tool {fc.name}: {result_text[:400]}")
                self._context_tail = self._context_tail[-16:]
                if responses and self.session is not None:
                    with contextlib.suppress(Exception):
                        await self.session.send_tool_response(function_responses=responses)
                    await self._flush_pending_vision()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                traceback.print_exc()
                print(f"[STONICA] tool batch failed: {exc}")

    async def _play_audio(self):
        import sounddevice as sd

        print("[STONICA] playback started")
        speaker_name = get_output_device()
        speaker_dev = audio_devices.resolve(speaker_name, "output")

        def open_speaker(device):
            stream = sd.RawOutputStream(
                samplerate=RECEIVE_SAMPLE_RATE,
                channels=CHANNELS,
                dtype="int16",
                blocksize=CHUNK_SIZE * 2,
                latency="high",
                device=device,
            )
            stream.start()
            return stream

        try:
            stream = open_speaker(speaker_dev)
        except Exception:
            if speaker_dev is None:
                raise
            self.ui.write_log(f"SYS: Speaker '{speaker_name}' unavailable â€” using default.")
            stream = open_speaker(None)

        with contextlib.suppress(Exception):
            latency = float(getattr(stream, "latency", 0.0) or 0.0)
            if 0.0 < latency < 1.0:
                self._out_latency = latency

        try:
            in_turn = False
            idle_since = 0.0
            tempo = get_voice_tempo()
            stretch = {"buf": np.empty(0, dtype=np.float32), "pos": 0.0}
            while True:
                try:
                    chunk = await asyncio.wait_for(self.audio_in_queue.get(), timeout=0.1)
                except TimeoutError:
                    # Hold SPEAKING through short network gaps, so the HUD and
                    # the mouth do not flicker between every packet.
                    if in_turn and self.audio_in_queue.empty():
                        if idle_since == 0.0:
                            idle_since = time.monotonic()
                        elif (
                            time.monotonic() - idle_since > 0.35
                            and self._playback_remaining() < 0.08
                        ):
                            in_turn = False
                            idle_since = 0.0
                            self.set_speaking(False)
                    continue

                idle_since = 0.0
                batch = bytearray(chunk)
                if not in_turn:
                    in_turn = True
                    self.set_speaking(True)
                    # One small pre-roll per turn (~100 ms queued) absorbs the
                    # network jitter that used to punch holes into the first
                    # words, without a noticeable delay before speech starts.
                    deadline = time.monotonic() + 0.15
                    while len(batch) < 4800 and time.monotonic() < deadline:
                        try:
                            batch.extend(self.audio_in_queue.get_nowait())
                        except asyncio.QueueEmpty:
                            await asyncio.sleep(0.008)
                else:
                    while len(batch) < 9600:
                        try:
                            batch.extend(self.audio_in_queue.get_nowait())
                        except asyncio.QueueEmpty:
                            break

                with contextlib.suppress(Exception):
                    pcm = np.frombuffer(bytes(batch), dtype=np.int16)
                    hop = _VIS_HOP
                    frames = _pcm_visemes(pcm, RECEIVE_SAMPLE_RATE)
                    now = time.time()
                    # Resync only on a real stall (cursor behind) or absurd
                    # drift. Clamping a legitimately queued backlog down would
                    # make the mic think playback finished early.
                    if self._play_cursor < now or self._play_cursor > now + 3.0:
                        self._play_cursor = now + 0.02
                    at = self._play_cursor
                    self._play_cursor += pcm.size / (RECEIVE_SAMPLE_RATE * tempo)
                    if frames:
                        blended = self._visemes.frames(frames, hop)
                        self.ui.push_visemes(blended, hop, at)
                        self._out_level = max(f[0] for f in blended)
                        self._echo.note_output(pcm, RECEIVE_SAMPLE_RATE, self._out_level)
                    else:
                        level = _pcm_level(pcm)
                        self.ui.set_audio_level(level)
                        self._echo.note_output(pcm, RECEIVE_SAMPLE_RATE, level)

                try:
                    if tempo < 0.999:
                        payload = _stretch_stream(
                            stretch,
                            np.frombuffer(bytes(batch), dtype=np.int16),
                            tempo,
                        ).tobytes()
                        if not payload:
                            continue
                    else:
                        payload = bytes(batch)
                    await asyncio.to_thread(stream.write, payload)
                except (RuntimeError, asyncio.CancelledError):
                    break
        finally:
            self.set_speaking(False)
            with contextlib.suppress(Exception):
                stream.stop()
                stream.close()

    # â”€â”€ Push to talk â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

    def set_push_to_talk(self, enabled: bool) -> str:
        if enabled:
            if self._ptt is None:
                self._ptt = PushToTalk(self._on_ptt)
            if not self._ptt.start():
                return "Push-to-talk is window-scoped on this platform; use Ctrl+Space in the window."
            self._ptt_enabled = True
            from memory.config_manager import save_push_to_talk_enabled

            save_push_to_talk_enabled(True)
            return "Push-to-talk on â€” hold Ctrl+Space."
        self._ptt_enabled = False
        self._ptt_held = False
        if self._ptt is not None:
            self._ptt.stop()
            self._ptt = None
        from memory.config_manager import save_push_to_talk_enabled

        save_push_to_talk_enabled(False)
        return "Push-to-talk off."

    def _on_ptt(self, held: bool) -> None:
        self._ptt_held = bool(held)
        if held:
            self.wake("push-to-talk")
        else:
            self._last_user_speech = time.monotonic()

    # â”€â”€ Session â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

    async def _startup_briefing(self) -> None:
        await asyncio.sleep(1.2)
        if self._briefing_sent or not get_brief_enabled() or self.session is None:
            return
        self._briefing_sent = True
        now = datetime.now()
        prompt = (
            "[SYSTEM: first boot of this session. Greet the user in one short "
            "sentence, mention the time if it is natural, and ask what they need. "
            "Do not list your capabilities.] "
            f"It is {now.strftime('%A, %I:%M %p')}."
        )
        with contextlib.suppress(Exception):
            await self.session.send_client_content(
                turns={"role": "user", "parts": [{"text": prompt}]},
                turn_complete=True,
            )

    async def _run_session(self) -> None:
        from google import genai

        key = _get_api_key()
        if not key:
            self.ui.write_log("SYS: no Gemini API key â€” showing setup.")
            self.ui.wait_for_api_key()
            key = _get_api_key()
            if not key:
                return

        client = genai.Client(api_key=key, http_options={"api_version": "v1beta"})
        self.audio_in_queue = asyncio.Queue()
        self.out_queue = asyncio.Queue(maxsize=200)
        self._tool_queue = asyncio.Queue()
        self._reconnect_event = asyncio.Event()
        self._loop = asyncio.get_running_loop()

        config = self._build_config()
        print(f"[STONICA] connecting to {LIVE_MODEL}")
        try:
            async with client.aio.live.connect(model=LIVE_MODEL, config=config) as session:
                self.session = session
                print("[STONICA] connected")
                self.ui.write_log("SYS: Connected.")
                if self._pending_text:
                    pending, self._pending_text = self._pending_text, None
                    with contextlib.suppress(Exception):
                        await session.send_client_content(
                            turns={"role": "user", "parts": [{"text": pending}]},
                            turn_complete=True,
                        )
                        self.ui.write_log(f"SYS: attached file sent to {self._asst_name}.")
                workers = {
                    "send_realtime": self._send_realtime,
                    "listen_audio": self._listen_audio,
                    "receive": self._receive_audio,
                    "play_audio": self._play_audio,
                    "tool_worker": self._tool_worker,
                }
                core_tasks = {
                    name: asyncio.create_task(fn(), name=name)
                    for name, fn in workers.items()
                }
                bg_tasks = [asyncio.create_task(self._startup_briefing())]
                reconnect = asyncio.create_task(self._reconnect_event.wait())
                all_tasks = list(core_tasks.values()) + bg_tasks + [reconnect]
                restarts = 0
                try:
                    while True:
                        done, _ = await asyncio.wait(
                            list(core_tasks.values()) + [reconnect],
                            return_when=asyncio.FIRST_COMPLETED,
                        )
                        if reconnect in done:
                            raise _ReconnectSignal()
                        fatal = None
                        for task in done:
                            exc = task.exception()
                            if exc and not isinstance(exc, asyncio.CancelledError):
                                fatal = exc
                                break
                        if fatal:
                            raise fatal
                        # A worker ended on its own (a speaker glitch, a mic
                        # hiccup). Restart just that worker; tearing the whole
                        # Live session down here is what used to cut replies
                        # off mid-sentence.
                        ended = {name for name, task in core_tasks.items() if task in done}
                        if "receive" in ended:
                            # The model stream itself is gone: only a new
                            # session can fix that.
                            raise _ReconnectSignal()
                        restarts += 1
                        if restarts > 12:
                            raise _ReconnectSignal()
                        for name, task in list(core_tasks.items()):
                            if task not in done:
                                continue
                            print(f"[STONICA] worker '{name}' ended - restarting it")
                            await asyncio.sleep(0.4)
                            fresh = asyncio.create_task(workers[name](), name=name)
                            core_tasks[name] = fresh
                            all_tasks.append(fresh)
                finally:
                    for task in all_tasks:
                        task.cancel()
                    await asyncio.gather(*all_tasks, return_exceptions=True)
        except Exception as exc:
            # A preview-only field may be rejected wholesale. Retry once on the
            # plain config before giving up, so a future model release cannot
            # leave the user with an assistant that will not start.
            if self._enhanced_live or self._tuned_live:
                print(f"[STONICA] enhanced config rejected ({exc}); retrying plain")
                self._enhanced_live = False
                self._tuned_live = False
                raise _ReconnectSignal() from exc
            raise
        finally:
            self.session = None
            self.set_speaking(False)

    async def run(self) -> None:
        with contextlib.suppress(Exception):
            audio_devices.configure(SEND_SAMPLE_RATE, RECEIVE_SAMPLE_RATE)
        if self._wake_enabled:
            # Re-arm the detector after a restart where wake word was left on.
            threading.Thread(
                target=self._start_wake_detector_async, daemon=True
            ).start()
        backoff = 1.0
        failures = 0
        while not self._shutting_down:
            try:
                await self._run_session()
                backoff = 1.0
                failures = 0
            except _ReconnectSignal:
                print("[STONICA] reconnecting")
                await asyncio.sleep(0.5)
            except asyncio.CancelledError:
                break
            except Exception as exc:
                failures += 1
                reason = f"{type(exc).__name__}: {exc}".strip()
                print(f"[STONICA] session error: {reason}")
                traceback.print_exc()
                # One calm line per failure burst, not a wall of identical
                # messages when the network is flapping.
                if failures <= 2 or failures % 5 == 0:
                    self.ui.write_log(
                        f"SYS: connection lost â€” reconnecting ({reason[:110]})."
                    )
                await asyncio.sleep(backoff)
                backoff = min(30.0, backoff * 2.0)

    # â”€â”€ Fact extraction â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

    def _maybe_extract_facts(self, user_text: str, assistant_text: str) -> None:
        if not user_text or not assistant_text:
            return
        now = time.monotonic()
        if now - self._last_fact_at < 25.0:
            return
        self._last_fact_at = now
        memory_extract.extract_in_background(user_text, assistant_text)


def _save_session_summary() -> None:
    pass


def main() -> None:
    _start_file_log()
    ui = StonicaUI()

    # The confirmation gate belongs to the interface, not to the model.
    confirm_gate.bind(
        show=lambda title, detail: ui.show_confirm(title, detail, confirm_gate.resolve),
        hide=ui.hide_confirm,
        log=ui.write_log,
    )

    # Lock screen before the session starts.
    from memory.config_manager import get_lock_on_start
    from core import security_gate

    if get_lock_on_start() and security_gate.is_enabled():
        if not security_gate.prompt_unlock(ui.win):
            sys.exit(0)

    if not _get_api_key():
        ui.wait_for_api_key()

    live = StonicaLive(ui)
    confirm_gate.set_notifier(live.on_confirm_result)

    def runner() -> None:
        try:
            asyncio.run(live.run())
        except KeyboardInterrupt:
            pass
        finally:
            with contextlib.suppress(Exception):
                save_summary("\n".join(live._session_log[-20:]))
            with contextlib.suppress(Exception):
                live._mcp.stop()

    threading.Thread(target=runner, daemon=True, name="StonicaSession").start()
    ui.root.mainloop()


if __name__ == "__main__":
    main()
