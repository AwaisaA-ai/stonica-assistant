"""
Telling the user's voice apart from our own coming back through the speakers.

The echo tail: for a moment after a reply ends, sound is still leaving the
speakers, because writing to an audio device returns when the buffer accepts the
audio and not when the room has finished with it. Streaming the microphone
during that gap is how an assistant hears its own last sentence and answers
itself. This module lets the tail drop our own voice while still passing a user
who replies instantly, instead of blanket-muting.

It compares *content*, not loudness: both streams are reduced to band energies,
and as much of the recent output as fits is subtracted from the microphone
block. Pure echo cancels to almost nothing; a second voice cannot be cancelled
by ours, because its formants sit in bands where ours were weak.
"""

from __future__ import annotations

import time

import numpy as np

_BAND_EDGES = (200, 400, 700, 1100, 1700, 2600, 3800, 5200, 7000)

_HISTORY_S = 1.5
_MIN_LEVEL = 0.06
_MIN_USER = 0.15
_HEAD_Q = 97
_HEAD_MULT = 1.15
_UNRELIABLE_FLOOR = 0.22
_BLOCKS_NORMAL = 5
_BLOCKS_NOISY = 12
_FLOOR_WINDOW = 60
_FLOOR_Q = 35
_WARMUP = 16
_RELEARN_RUN = 28


def band_energies(pcm, sr: int) -> np.ndarray:
    signal = np.asarray(pcm, dtype=np.float32)
    if signal.size < 64:
        return np.zeros(len(_BAND_EDGES) - 1, dtype=np.float32)
    signal = signal - signal.mean()
    frame_count = 1 << (int(signal.size) - 1).bit_length()
    magnitude = np.abs(np.fft.rfft((signal * np.hanning(signal.size)), n=frame_count))
    freqs = np.fft.rfftfreq(frame_count, 1.0 / sr)
    energies = np.empty(len(_BAND_EDGES) - 1, dtype=np.float32)
    for index in range(len(_BAND_EDGES) - 1):
        band_mask = (freqs >= _BAND_EDGES[index]) & (freqs < _BAND_EDGES[index + 1])
        energies[index] = float(magnitude[band_mask].sum())
    return energies


class EchoGuard:
    def __init__(self) -> None:
        self._history: list[tuple[float, np.ndarray, float]] = []
        self._gain = 0.6
        self._calibration_samples = 0
        self._last_sim = 0.0
        self._residuals: list[float] = []
        self._floor = 0.10
        self._consecutive_speech_blocks = 0
        self._head_residual = 0.13

    @property
    def gain(self) -> float:
        return self._gain

    @property
    def calibrated(self) -> bool:
        return self._calibration_samples >= 8

    @property
    def floor(self) -> float:
        return self._floor

    @property
    def reliable(self) -> bool:
        return self._floor < _UNRELIABLE_FLOOR

    @property
    def threshold(self) -> float:
        return max(_MIN_USER, self._head_residual * _HEAD_MULT)

    @property
    def required_blocks(self) -> int:
        return _BLOCKS_NORMAL if self.reliable else _BLOCKS_NOISY

    @property
    def last_similarity(self) -> float:
        return self._last_sim

    def reset(self) -> None:
        self._history.clear()
        self._last_sim = 0.0

    def note_output(self, pcm, sr: int, level: float, when: float | None = None) -> None:
        try:
            recorded_at = time.monotonic() if when is None else when
            self._history.append((recorded_at, band_energies(pcm, sr), float(level)))
            cutoff = recorded_at - _HISTORY_S
            if len(self._history) > 8:
                self._history = [e for e in self._history if e[0] >= cutoff]
        except Exception:
            pass

    def is_user_speech(self, pcm, sr: int, level: float, when: float | None = None) -> bool:
        try:
            if level < _MIN_LEVEL:
                if self._history and max(e[2] for e in self._history) > 0.15:
                    self._residuals.append(0.0)
                    if len(self._residuals) > _FLOOR_WINDOW:
                        del self._residuals[:-_FLOOR_WINDOW]
                    if len(self._residuals) >= _WARMUP:
                        self._floor = float(np.percentile(self._residuals, _FLOOR_Q))
                        self._head_residual = float(np.percentile(self._residuals, _HEAD_Q))
                self._consecutive_speech_blocks = 0
                return False
            if not self._history:
                return True

            checked_at = time.monotonic() if when is None else when
            bands = band_energies(pcm, sr)
            total = float(bands.sum())
            if total <= 1e-9:
                return False

            best_residual, best_level = 1.0, 0.0
            for history_time, reference, reference_level in self._history:
                if history_time > checked_at or checked_at - history_time > _HISTORY_S:
                    continue
                reference_power = float(np.dot(reference, reference))
                if reference_power < 1e-12:
                    continue
                alpha = max(0.0, float(np.dot(bands, reference)) / reference_power)
                residual = np.maximum(bands - alpha * reference, 0.0)
                ratio = float(residual.sum()) / total
                if ratio < best_residual:
                    best_residual, best_level = ratio, reference_level
            self._last_sim = 1.0 - best_residual

            if best_level <= 0.0:
                return True

            warming = len(self._residuals) < _WARMUP
            threshold = self.threshold
            speech = (not warming) and best_residual >= threshold

            if speech:
                self._consecutive_speech_blocks += 1
                if self._consecutive_speech_blocks > _RELEARN_RUN:
                    self._residuals.clear()
                    self._consecutive_speech_blocks = 0
                    return False
                return True

            self._consecutive_speech_blocks = 0
            self._residuals.append(best_residual)
            if len(self._residuals) > _FLOOR_WINDOW:
                del self._residuals[:-_FLOOR_WINDOW]
            if len(self._residuals) >= _WARMUP:
                self._floor = float(np.percentile(self._residuals, _FLOOR_Q))
                self._head_residual = float(np.percentile(self._residuals, _HEAD_Q))
            if warming:
                return False

            if best_residual <= self._floor * 1.15 and best_level > 0.05:
                observed_ratio = level / max(best_level, 1e-6)
                self._gain += (min(observed_ratio, 3.0) - self._gain) * 0.08
                self._calibration_samples = min(self._calibration_samples + 1, 999)
            return False
        except Exception:
            return False
