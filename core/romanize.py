"""
Turn non-Latin scripts into readable Roman text for the HUD activity log.

The live API transcribes speech in the script of the spoken language (Devanagari
for Hindi, Arabic script for Urdu), while the user reads and writes Roman Urdu.
This module only converts text for *display*: the original text is still what
gets stored and sent to the model.

Devanagari goes through indic_transliteration (ITRANS) and is then cleaned into
friendly lowercase Roman. Other scripts (Urdu, Arabic, ...) fall back to
Unidecode. Latin text is returned untouched.
"""

from __future__ import annotations

import re
import unicodedata

_DEVANAGARI = re.compile(r"[\u0900-\u097F]")

# ITRANS uses capitals for sounds that Roman Urdu writes with plain letters.
_ITRANS_CHARS = {
    "A": "a", "I": "i", "U": "u", "T": "t", "D": "d", "R": "r",
    "S": "sh", "N": "n", "J": "j", "Y": "y", "M": "n",
}

# Punctuation that only exists in the non-Latin scripts.
_PUNCTUATION = {
    "\u0964": ".",  # Devanagari danda
    "\u0965": ".",
    "\u06d4": ".",  # Urdu full stop
    "\u060c": ",",  # Arabic comma
    "\u061b": ";",
    "\u061f": "?",
}


def _clean_itrans(text: str) -> str:
    text = text.replace("|", ".")
    text = re.sub(r"\.([Nnm])", r"\1", text)  # anusvara: .N .n .m
    text = text.replace("~", "n")
    text = "".join(_ITRANS_CHARS.get(ch, ch) for ch in text)
    text = text.lower()
    text = re.sub(r" +", " ", text)
    return text


def _devanagari(text: str) -> str:
    try:
        from indic_transliteration import sanscript

        raw = sanscript.transliterate(text, sanscript.DEVANAGARI, sanscript.ITRANS)
    except Exception:
        return text
    return _clean_itrans(raw)


def _unidecode(text: str) -> str:
    try:
        from unidecode import unidecode

        return unidecode(text).strip().lower()
    except Exception:
        return text


def _is_letter(ch: str) -> bool:
    # Combining marks (Devanagari matras, Urdu diacritics) belong to the
    # preceding letter - splitting them off breaks transliteration.
    return unicodedata.category(ch)[0] in ("L", "M")


def _chunks(text: str):
    """Split into (chunk, is_non_latin_letters) pieces."""
    chunks: list[tuple[str, bool]] = []
    current: list[str] = []
    current_foreign = False
    for ch in text:
        foreign = ord(ch) > 127 and _is_letter(ch)
        if current and foreign != current_foreign:
            chunks.append(("".join(current), current_foreign))
            current = []
        current.append(ch)
        current_foreign = foreign
    if current:
        chunks.append(("".join(current), current_foreign))
    return chunks


def romanize(text: str) -> str:
    """Best-effort Roman rendering of any non-Latin text in ``text``."""
    text = str(text or "")
    if not text or text.isascii():
        return text
    out: list[str] = []
    for chunk, foreign in _chunks(text):
        if not foreign:
            out.append(chunk)
        elif _DEVANAGARI.search(chunk):
            out.append(_devanagari(chunk))
        else:
            out.append(_unidecode(chunk))
    result = "".join(out)
    for source, target in _PUNCTUATION.items():
        result = result.replace(source, target)
    return result
