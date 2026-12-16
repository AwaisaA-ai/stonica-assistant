"""
Local wake-word detection for Stonica ("Hey Jarvis").

Design goals:
  * ZERO cost when the feature is off — openwakeword is imported only inside
    start()/install helpers, never at module load.
  * ZERO latency on the audio path — the microphone callback only does a cheap,
    non-blocking queue push; inference runs in this module's own thread.
  * Fully local & offline — audio fed here never leaves the machine.

openwakeword ships small ONNX models and runs comfortably on a CPU. The
pretrained wake phrase used here is "Hey Jarvis".
"""

from __future__ import annotations

import contextlib
import queue
import subprocess
import sys
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

WAKE_MODEL = "hey_jarvis"
DEFAULT_THRESHOLD = 0.5
SAMPLE_RATE = 16000


def _package_dir() -> Path | None:
    """Locate openwakeword without importing it (importing onnxruntime can
    freeze the UI thread for seconds)."""
    try:
        import importlib.util

        spec = importlib.util.find_spec("openwakeword")
        if spec is None:
            return None
        if spec.submodule_search_locations:
            return Path(list(spec.submodule_search_locations)[0])
        if spec.origin:
            return Path(spec.origin).resolve().parent
    except Exception:
        pass
    return None


def is_installed() -> bool:
    return _package_dir() is not None


def is_ready() -> bool:
    base = _package_dir()
    if base is None:
        return False
    try:
        models_dir = base / "resources" / "models"
        if not models_dir.is_dir():
            return False
        has_wake = any(models_dir.glob(f"{WAKE_MODEL}*.onnx")) or any(
            models_dir.glob(f"{WAKE_MODEL}*.tflite")
        )
        has_mel = any(models_dir.glob("melspectrogram*.onnx")) or any(
            models_dir.glob("melspectrogram*.tflite")
        )
        has_emb = any(models_dir.glob("embedding_model*.onnx")) or any(
            models_dir.glob("embedding_model*.tflite")
        )
        return bool(has_wake and has_mel and has_emb)
    except Exception:
        return False


def install_and_download(
    logger: Callable[[str], None] = print,
    notify: Callable[[str], None] | None = None,
) -> tuple[bool, str]:
    _tell = notify or (lambda _msg: None)
    try:
        if not is_installed():
            logger("Wake word: installing openwakeword (one-time)…")
            _tell("Wake word: installing openwakeword (one-time)…")
            try:
                result = subprocess.run(
                    [
                        sys.executable,
                        "-m",
                        "pip",
                        "install",
                        "--no-input",
                        "--disable-pip-version-check",
                        "--prefer-binary",
                        "openwakeword",
                    ],
                    capture_output=True,
                    text=True,
                    timeout=420,
                )
            except subprocess.TimeoutExpired:
                return (
                    False,
                    "pip install timed out after 7 minutes - check your internet "
                    "connection and try again.",
                )
            if result.returncode != 0:
                tail = (result.stderr or result.stdout or "").strip().splitlines()[-1:] or [""]
                return False, f"pip install failed: {tail[0][:160]}"

        logger("Wake word: downloading models…")
        _tell("Wake word: downloading models…")
        try:
            import openwakeword.utils as utils

            try:
                utils.download_models([WAKE_MODEL])
            except TypeError:
                utils.download_models()
        except Exception as exc:
            return False, f"model download failed: {exc}"

        if not is_ready():
            return False, "installed, but the wake model could not be loaded."
        logger("Wake word: ready.")
        _tell("Wake word ready.")
        return True, "Wake word installed and ready."
    except Exception as exc:
        return False, f"setup error: {exc}"


class WakeWordDetector:
    """Runs the wake model in a dedicated thread. The mic thread calls feed()."""

    def __init__(
        self,
        on_detect: Callable[[], None],
        threshold: float = DEFAULT_THRESHOLD,
        logger: Callable[[str], None] = print,
        notify: Callable[[str], None] | None = None,
    ):
        self._on_detect = on_detect
        self._threshold = threshold
        self._logger = logger
        self._notify = notify or (lambda _msg: None)
        self._queue: queue.Queue = queue.Queue(maxsize=50)
        self._thread: threading.Thread | None = None
        self._running = False
        self._model = None
        self._ready = False

    def start(self) -> bool:
        if self._running:
            return True
        try:
            from openwakeword.model import Model

            self._model = Model(wakeword_models=[WAKE_MODEL], inference_framework="onnx")
        except Exception as exc:
            self._logger(f"Wake word: could not load model — {exc}")
            self._notify("Wake word unavailable — use the WAKE NOW button.")
            self._model = None
            return False
        self._running = True
        self._ready = True
        self._thread = threading.Thread(target=self._loop, daemon=True, name="WakeWordThread")
        self._thread.start()
        self._logger("Wake word: listening for 'Hey Jarvis'.")
        return True

    def stop(self) -> None:
        self._running = False
        with contextlib.suppress(Exception):
            self._queue.put_nowait(None)
        self._model = None
        self._ready = False

    @property
    def ready(self) -> bool:
        return self._ready

    def feed(self, frame_int16: Any) -> None:
        if not self._running:
            return
        try:
            data = (
                frame_int16[:, 0].copy()
                if getattr(frame_int16, "ndim", 1) > 1
                else frame_int16.copy()
            )
            self._queue.put_nowait(data)
        except queue.Full:
            pass
        except Exception:
            pass

    def _loop(self) -> None:
        import numpy as np

        while self._running:
            try:
                frame = self._queue.get()
                if frame is None or not self._running:
                    break
                scores = self._model.predict(np.asarray(frame, dtype=np.int16))
                score = 0.0
                if isinstance(scores, dict):
                    for model_name, model_score in scores.items():
                        if "stonica" in model_name.lower():
                            score = max(score, float(model_score))
                    if score == 0.0 and scores:
                        score = max(float(v) for v in scores.values())
                if score >= self._threshold:
                    self._drain()
                    try:
                        self._on_detect()
                    except Exception as exc:
                        self._logger(f"Wake word: on_detect error — {exc}")
            except Exception as exc:
                self._logger(f"Wake word: inference error — {exc}")

    def _drain(self) -> None:
        try:
            while True:
                self._queue.get_nowait()
        except Exception:
            pass
