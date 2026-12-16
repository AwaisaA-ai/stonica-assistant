"""
Text -> mouth shape, fused with the audio the avatar is actually speaking.

Formant analysis of the audio gives excellent timing and a decent read on
vowels, but it is blind to exactly the consonants lip-reading depends on: /m/,
/b/ and /p/ are made with the lips pressed shut, and nothing in the spectrum
reliably says "the lips are closed". The transcript knows those consonants for
certain. So the text supplies which shape, the audio supplies when and how
strongly, and the two are blended.

Language independence: every character is reduced to one of the 26 bare Latin
letters (Unicode decomposition for accents, transliteration for Cyrillic and
Greek). Scripts whose spelling does not reveal pronunciation fall back to the
audio-only mouth, which is physics and therefore language-independent too.
"""

from __future__ import annotations

import unicodedata
from collections import deque

# (openness 0..1, width -1..+1, closure 0..1)
VISEMES: dict[str, tuple[float, float, float]] = {
    "REST": (0.00, 0.00, 0.00),
    "AA": (0.92, -0.05, 0.00),
    "E": (0.52, 0.42, 0.00),
    "I": (0.20, 0.62, 0.00),
    "O": (0.55, -0.52, 0.00),
    "U": (0.26, -0.74, 0.00),
    "MBP": (0.00, 0.00, 1.00),
    "FV": (0.10, 0.22, 0.55),
    "S": (0.16, 0.42, 0.00),
    "L": (0.36, 0.18, 0.00),
    "TD": (0.28, 0.12, 0.00),
    "K": (0.30, -0.04, 0.00),
    "R": (0.28, -0.16, 0.00),
}

_DURATION_WEIGHTS = {
    "REST": 1.0, "AA": 1.15, "E": 1.05, "I": 1.0, "O": 1.1, "U": 1.05,
    "MBP": 0.5, "FV": 0.8, "S": 0.9, "L": 0.65, "TD": 0.5, "K": 0.55, "R": 0.55,
}

_LETTER_VISEMES = {
    "a": "AA", "e": "E", "i": "I", "y": "I", "o": "O", "u": "U", "w": "U",
    "b": "MBP", "p": "MBP", "m": "MBP",
    "f": "FV", "v": "FV",
    "s": "S", "z": "S", "c": "S", "j": "S", "x": "S",
    "l": "L", "t": "TD", "d": "TD", "n": "TD",
    "k": "K", "g": "K", "h": "K", "q": "K", "r": "R",
}

_UNDECOMPOSED = {
    "ı": "i", "ø": "o", "đ": "d", "ħ": "h", "ŀ": "l", "ŧ": "t", "ß": "s",
    "æ": "a", "œ": "o", "þ": "t", "ð": "d", "ŋ": "n", "ł": "l",
}

_CYRILLIC = {
    "а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "е": "e", "ё": "e",
    "ж": "j", "з": "z", "и": "i", "й": "i", "к": "k", "л": "l", "м": "m",
    "н": "n", "о": "o", "п": "p", "р": "r", "с": "s", "т": "t", "у": "u",
    "ф": "f", "х": "h", "ц": "s", "ч": "s", "ш": "s", "щ": "s", "ъ": "",
    "ы": "i", "ь": "", "э": "e", "ю": "u", "я": "a", "і": "i", "ї": "i",
    "є": "e", "ґ": "g", "ў": "u",
}

_GREEK = {
    "α": "a", "β": "v", "γ": "g", "δ": "d", "ε": "e", "ζ": "z", "η": "i",
    "θ": "t", "ι": "i", "κ": "k", "λ": "l", "μ": "m", "ν": "n", "ξ": "s",
    "ο": "o", "π": "p", "ρ": "r", "σ": "s", "ς": "s", "τ": "t", "υ": "i",
    "φ": "f", "χ": "h", "ψ": "s", "ω": "o",
}

_MIN_COVERAGE = 0.55

_DIGRAPH = {
    "sh": "S", "ch": "S", "ts": "S", "th": "TD", "ck": "K", "ng": "K",
    "gh": "K", "ph": "FV", "oo": "U", "ou": "O", "ow": "O", "wh": "U",
    "ee": "I", "ea": "I", "ie": "I", "qu": "K",
}

_PAUSE = set(".,;:!?…\n")


def to_latin(ch: str) -> str:
    lowered = ch.lower()
    if "a" <= lowered <= "z":
        return lowered
    if lowered in _UNDECOMPOSED:
        return _UNDECOMPOSED[lowered]
    if lowered in _CYRILLIC:
        return _CYRILLIC[lowered]
    if lowered in _GREEK:
        return _GREEK[lowered]
    base = "".join(
        mark for mark in unicodedata.normalize("NFD", lowered)
        if not unicodedata.combining(mark)
    )
    if len(base) == 1 and "a" <= base <= "z":
        return base
    if base and base != lowered:
        return to_latin(base[0])
    return ""


def coverage(text: str) -> float:
    letters = [c for c in (text or "") if c.isalpha()]
    if not letters:
        return 0.0
    return sum(1 for c in letters if to_latin(c)) / len(letters)


def text_to_visemes(text: str) -> list[tuple[str, float]]:
    lowered = (text or "").lower()
    if coverage(lowered) < _MIN_COVERAGE:
        return []

    visemes: list[tuple[str, float]] = []
    index, length = 0, len(lowered)
    while index < length:
        ch = lowered[index]
        if ch in _PAUSE:
            visemes.append(("REST", 1.4))
            index += 1
            continue
        if ch.isspace():
            if visemes and visemes[-1][0] != "REST":
                visemes.append((visemes[-1][0], 0.35))
            index += 1
            continue

        two = to_latin(ch) + (to_latin(lowered[index + 1]) if index + 1 < length else "")
        if len(two) == 2 and two in _DIGRAPH:
            shape = _DIGRAPH[two]
            index += 2
        else:
            base = to_latin(ch)
            index += 1
            if not base:
                continue
            shape = _LETTER_VISEMES.get(base)
            if shape is None:
                continue
        if visemes and visemes[-1][0] == shape:
            continue
        visemes.append((shape, _DURATION_WEIGHTS[shape]))
    return visemes


class VisemeStream:
    """Fuses the transcript's shape sequence onto the audio's timing."""

    _MIN_STEP = 0.045
    _MAX_STEP = 0.105

    def __init__(self) -> None:
        self._queue: deque[tuple[str, float]] = deque()
        self._current = ("REST", 1.0)
        self._carry = 0.0

    def reset(self) -> None:
        self._queue.clear()
        self._current = ("REST", 1.0)
        self._carry = 0.0

    def feed_text(self, text: str) -> None:
        for item in text_to_visemes(text):
            self._queue.append(item)
        while len(self._queue) > 600:
            self._queue.popleft()

    @property
    def pending(self) -> int:
        return len(self._queue)

    def _step_seconds(self) -> float:
        backlog = min(1.0, len(self._queue) / 45.0)
        return self._MAX_STEP - (self._MAX_STEP - self._MIN_STEP) * backlog

    def frames(self, audio, hop: float):
        """Blend audio frames [(level, openness, width)] with the text queue."""
        blended = []
        for level, a_open, a_wide in audio:
            if level <= 0.0:
                blended.append((0.0, 0.0, 0.0))
                continue

            self._carry += hop / max(1e-3, self._step_seconds() * self._current[1])
            while self._carry >= 1.0 and self._queue:
                self._current = self._queue.popleft()
                self._carry -= 1.0
            if self._carry >= 1.0:
                self._carry = 1.0

            text_open, text_wide, closure = VISEMES.get(
                self._current[0], VISEMES["REST"]
            )
            if self._queue or self._current[0] != "REST":
                openness = 0.72 * text_open + 0.28 * a_open
                width = 0.78 * text_wide + 0.22 * a_wide
            else:
                openness, width = a_open, a_wide
                closure = 0.0
            openness *= 1.0 - closure
            blended.append(
                (level, max(0.0, min(1.0, openness)), max(-1.0, min(1.0, width)))
            )
        return blended
