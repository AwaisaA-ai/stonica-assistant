"""
Global push-to-talk chord.

On Windows the chord is genuinely global: it works while another application has
focus, implemented by polling two virtual-key codes thirty times a second, with
no new dependency and no message loop. On macOS and Linux there is no
dependency-free way to read global key state, so the caller binds the chord
inside the window instead — and the log says so rather than pretending.
"""

from __future__ import annotations

import contextlib
import platform
import threading
import time
from collections.abc import Callable


class PushToTalk:
    def __init__(self, on_hold: Callable[[bool], None]):
        self._on_hold = on_hold
        self._held = False
        self._running = False
        self._thread: threading.Thread | None = None
        self.global_hotkey = platform.system() == "Windows"

    def start(self) -> bool:
        if self._running:
            return True
        if not self.global_hotkey:
            return False
        self._running = True
        self._thread = threading.Thread(target=self._loop, daemon=True, name="PushToTalk")
        self._thread.start()
        return True

    def stop(self) -> None:
        self._running = False
        if self._held:
            self._held = False
            with contextlib.suppress(Exception):
                self._on_hold(False)

    def _loop(self) -> None:
        import ctypes

        user32 = ctypes.windll.user32
        VK_CONTROL, VK_SPACE = 0x11, 0x20
        while self._running:
            try:
                down = bool(user32.GetAsyncKeyState(VK_CONTROL) & 0x8000) and bool(
                    user32.GetAsyncKeyState(VK_SPACE) & 0x8000
                )
                if down != self._held:
                    self._held = down
                    self._on_hold(down)
            except Exception:
                pass
            time.sleep(1.0 / 30.0)
