"""
Shared image helpers for the vision actions.

One place that turns a screen or camera frame into a PNG/JPEG blob and asks the
model about it. Both look_at_screen and the inline screen_process path use it.
"""

from __future__ import annotations

import base64
import contextlib
import io


def capture_screen(max_width: int = 1600) -> tuple[bytes, str]:
    import mss
    from PIL import Image

    with mss.mss() as shot:
        monitor = shot.monitors[1] if len(shot.monitors) > 1 else shot.monitors[0]
        raw = shot.grab(monitor)
        image = Image.frombytes("RGB", raw.size, raw.rgb)
    if image.width > max_width:
        ratio = max_width / float(image.width)
        image = image.resize((max_width, int(image.height * ratio)))
    buffer = io.BytesIO()
    image.save(buffer, format="PNG", optimize=True)
    return buffer.getvalue(), "image/png"


def capture_camera() -> tuple[bytes, str]:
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


def describe(image: bytes, mime: str, question: str, timeout_ms: int = 45_000) -> str:
    """Ask Gemini about one frame. Returns plain text, never raises."""
    from google.genai import types

    from core import gemini

    prompt = (
        "You are looking at a single frame from the user's machine. Answer the "
        "question using only what is visible. Be specific about names, numbers "
        "and on-screen text. If the answer is not visible, say so plainly.\n\n"
        f"QUESTION: {question or 'Describe what is on screen.'}"
    )
    contents = [
        types.Part.from_bytes(data=image, mime_type=mime),
        prompt,
    ]
    try:
        answer = gemini.text(
            contents, tier=gemini.SMART, timeout_ms=timeout_ms, default=""
        )
    except Exception as exc:
        return f"Vision failed: {exc}"
    return answer or "I could not read that frame clearly."


def b64(image: bytes) -> str:
    return base64.b64encode(image).decode("ascii")


def save_png(image: bytes, path: str) -> str:
    from pathlib import Path

    target = Path(path).expanduser()
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(image)
    return str(target)


with contextlib.suppress(Exception):
    pass
