"""
Screen text reading shared by the mouse tools.

The mouse tools need one thing from OCR: "where on screen is this word?".
Two engines can answer it:

* Tesseract, through ``pytesseract``, when the binary is installed.
* The OCR engine that ships with Windows (``Windows.Media.Ocr``), which needs
  no installer and no administrator rights.

Coordinates are returned in screenshot pixels, which is what ``pyautogui``
clicks, and small text is upscaled before recognition because UI fonts are
often below the comfortable size of both engines.
"""

from __future__ import annotations

import asyncio
import contextlib
import io
import re
import shutil
import threading
from pathlib import Path

_TESSERACT_PATHS = (
    r"C:\Program Files\Tesseract-OCR\tesseract.exe",
    r"C:\Program Files (x86)\Tesseract-OCR\tesseract.exe",
)

# Text smaller than this is upscaled before recognition; the scale is divided
# back out of every coordinate, so callers always work in real pixels.
_UPSCALE_BELOW = 2200
_MAX_UPSCALE_PIXELS = 12_000_000


class OcrUnavailable(RuntimeError):
    """No OCR engine could be loaded on this machine."""


def _normalise(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", str(text).lower()).strip()


def normalise(text: str) -> str:
    return _normalise(text)


def _tesseract():
    with contextlib.suppress(Exception):
        import pytesseract
        from PIL import Image  # noqa: F401  (pytesseract needs Pillow)

        binary = shutil.which("tesseract")
        if not binary:
            for candidate in _TESSERACT_PATHS:
                if Path(candidate).exists():
                    binary = candidate
                    break
        if not binary:
            return None
        pytesseract.pytesseract.tesseract_cmd = binary
        return pytesseract
    return None


def _windows_ocr():
    with contextlib.suppress(Exception):
        from winrt.windows.media.ocr import OcrEngine  # noqa: F401
        from winrt.windows.graphics.imaging import BitmapDecoder  # noqa: F401

        return True
    return False


def backend() -> str | None:
    """Name of the engine that will be used, or None when none is available."""
    if _tesseract() is not None:
        return "tesseract"
    if _windows_ocr():
        return "windows"
    return None


def _scale_for(image) -> float:
    width, height = image.size
    if width >= _UPSCALE_BELOW or width * height * 4 > _MAX_UPSCALE_PIXELS:
        return 1.0
    return 2.0


def _scales_for(image) -> tuple[float, ...]:
    """Native first (fast), then upscaled (reads small UI text better)."""
    upscale = _scale_for(image)
    return (1.0,) if upscale == 1.0 else (1.0, upscale)


def _words_tesseract(image, scale: float) -> list[dict]:
    engine = _tesseract()
    if engine is None:
        return []
    data = engine.image_to_data(image, output_type=engine.Output.DICT)
    words: list[dict] = []
    for index, text in enumerate(data.get("text", [])):
        if not str(text).strip():
            continue
        with contextlib.suppress(Exception):
            words.append(
                {
                    "text": str(text).strip(),
                    "left": int(data["left"][index]) / scale,
                    "top": int(data["top"][index]) / scale,
                    "width": int(data["width"][index]) / scale,
                    "height": int(data["height"][index]) / scale,
                }
            )
    return words


async def _windows_words_async(image, scale: float) -> list[dict]:
    from winrt.windows.graphics.imaging import BitmapDecoder
    from winrt.windows.globalization import Language
    from winrt.windows.media.ocr import OcrEngine
    from winrt.windows.storage.streams import DataWriter, InMemoryRandomAccessStream

    engine = OcrEngine.try_create_from_user_profile_languages()
    if engine is None:
        engine = OcrEngine.try_create_from_language(Language("en-US"))
    if engine is None:
        raise OcrUnavailable("Windows OCR has no language pack installed.")

    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    stream = InMemoryRandomAccessStream()
    writer = DataWriter(stream.get_output_stream_at(0))
    writer.write_bytes(buffer.getvalue())
    await writer.store_async()
    await writer.flush_async()
    stream.seek(0)

    decoder = await BitmapDecoder.create_async(stream)
    bitmap = await decoder.get_software_bitmap_async()
    result = await engine.recognize_async(bitmap)

    words: list[dict] = []
    for line in result.lines:
        for word in line.words:
            rect = word.bounding_rect
            words.append(
                {
                    "text": str(word.text),
                    "left": float(rect.x) / scale,
                    "top": float(rect.y) / scale,
                    "width": float(rect.width) / scale,
                    "height": float(rect.height) / scale,
                }
            )
    return words


def _run_async(coro_factory):
    """Windows OCR is async; the tool handlers are sync and may already be
    inside an event loop, so the coroutine always runs on its own thread."""
    box: dict = {}

    def worker() -> None:
        try:
            box["value"] = asyncio.run(coro_factory())
        except BaseException as exc:  # noqa: BLE001 - re-raised in the caller
            box["error"] = exc

    thread = threading.Thread(target=worker, name="ocr", daemon=True)
    thread.start()
    thread.join()
    if "error" in box:
        raise box["error"]
    return box.get("value")


def words(image, scale: float | None = None) -> list[dict]:
    """Every recognised word with its box in original screenshot pixels."""
    if scale is None:
        scale = _scale_for(image)
    if scale != 1.0:
        try:
            from PIL import Image

            image = image.resize(
                (int(image.width * scale), int(image.height * scale)),
                Image.LANCZOS,
            )
        except Exception:
            scale = 1.0

    engine = _tesseract()
    if engine is not None:
        found = _words_tesseract(image, scale)
        if found:
            return found

    if _windows_ocr():
        try:
            return _run_async(lambda: _windows_words_async(image, scale)) or []
        except OcrUnavailable:
            raise
        except Exception:
            return []

    if engine is None:
        raise OcrUnavailable(
            "No OCR engine is available (Windows OCR or Tesseract)."
        )
    return []


def _union(words: list[dict]) -> dict:
    left = min(w["left"] for w in words)
    top = min(w["top"] for w in words)
    right = max(w["left"] + w["width"] for w in words)
    bottom = max(w["top"] + w["height"] for w in words)
    return {
        "text": " ".join(w["text"] for w in words),
        "left": left,
        "top": top,
        "width": right - left,
        "height": bottom - top,
        "x": left + (right - left) / 2,
        "y": top + (bottom - top) / 2,
    }


def _same_line(a: dict, b: dict) -> bool:
    centre_a = a["top"] + a["height"] / 2
    centre_b = b["top"] + b["height"] / 2
    tallest = max(a["height"], b["height"], 1)
    return abs(centre_a - centre_b) <= tallest * 0.6


def _match(recognised: list[dict], tokens: list[str]) -> dict | None:
    # Whole phrase first (a button label can be two or three words).
    wanted = " ".join(tokens)
    count = len(tokens)
    for start in range(len(recognised) - count + 1):
        window = recognised[start : start + count]
        if not all(_same_line(window[0], item) for item in window[1:]):
            continue
        if " ".join(_normalise(w["text"]) for w in window) == wanted:
            return _union(window)

    # Then a single word, exact first, substring after.
    for word in recognised:
        if _normalise(word["text"]) == wanted:
            return _union([word])
    for word in recognised:
        if wanted in _normalise(word["text"]):
            return _union([word])
    return None


def find(image, needle: str) -> dict | None:
    """Locate text in an image.

    Returns ``{"text", "left", "top", "width", "height", "x", "y"}`` in
    screenshot pixels, or None when the text is not on screen.
    """
    tokens = _normalise(needle).split()
    if not tokens:
        return None

    for scale in _scales_for(image):
        recognised = words(image, scale)
        hit = _match(recognised, tokens)
        if hit:
            return hit
    return None


def find_text(image, needle: str) -> tuple[int, int] | None:
    """Backwards-compatible helper returning just the click point."""
    hit = find(image, needle)
    return (int(hit["x"]), int(hit["y"])) if hit else None
