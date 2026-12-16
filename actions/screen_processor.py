"""
Backwards-compatible screen and camera capture entry points.

The real capture code lives in actions/_vision.py. This module keeps the
`_capture_screen()` / `_capture_camera()` names that older call sites and any
existing user scripts may import, so nothing breaks after the refactor.
"""

from __future__ import annotations

import contextlib
from pathlib import Path

from actions._vision import capture_camera, capture_screen


def _compress(image: bytes, source_format: str = "PNG") -> tuple[bytes, str]:
    """Kept for old call sites; _vision already returns compressed JPEG/PNG."""
    mime = "image/png" if source_format.upper() == "PNG" else f"image/{source_format.lower()}"
    return image, mime


def _capture_screen() -> tuple[bytes, str]:
    return capture_screen()


def _capture_camera() -> tuple[bytes, str]:
    return capture_camera()


def _detect_camera_index() -> int:
    """The first camera index OpenCV can open, or 0."""
    with contextlib.suppress(Exception):
        import cv2

        for index in range(6):
            camera = cv2.VideoCapture(index)
            try:
                if camera.isOpened() and camera.read()[0]:
                    return index
            finally:
                camera.release()
    return 0


def _get_camera_index() -> int:
    """Stored preference if present, otherwise the detected index."""
    with contextlib.suppress(Exception):
        from memory import config_manager

        value = config_manager.get_plugin_setting("system", "camera_index")
        if value is not None:
            return int(value)
    index = _detect_camera_index()
    with contextlib.suppress(Exception):
        from memory import config_manager

        config_manager.save_plugin_config("system", {"camera_index": index})
    return index


def _save_frame(image: bytes, path: str | Path) -> str:
    target = Path(path).expanduser()
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(image)
    return str(target)
