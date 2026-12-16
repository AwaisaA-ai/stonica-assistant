"""
A confirmation the model cannot forge.

A tool parameter such as `confirmed=true` is written by the model, so it proves
nothing. The only trustworthy confirmation comes from the interface: the user
presses a button on the HUD.

Flow:
  1. An action calls `request(...)` and passes the callable that does the real
     work.
  2. The banner is shown with CONFIRM / CANCEL and the call returns immediately
     with a sentence for the model to say out loud. The conversation keeps
     going.
  3. Only when the user presses CONFIRM does `resolve()` run the stored callable
     on a worker thread.

Nothing here blocks the Qt thread or the Live session.
"""

from __future__ import annotations

import contextlib
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass

TIMEOUT_SECONDS = 90.0


@dataclass
class _Pending:
    key: str
    title: str
    detail: str
    run: Callable[[], str]
    at: float


_pending: _Pending | None = None
_lock = threading.Lock()

_show_cb: Callable[[str, str], None] | None = None
_hide_cb: Callable[[], None] | None = None
_log_cb: Callable[[str], None] | None = None
_done_cb: Callable[[str, str, str], None] | None = None


def bind(
    show: Callable[[str, str], None] | None,
    hide: Callable[[], None] | None,
    log: Callable[[str], None] | None = None,
) -> None:
    """Wire the gate to the HUD once, at startup."""
    global _show_cb, _hide_cb, _log_cb
    _show_cb, _hide_cb, _log_cb = show, hide, log


def set_notifier(cb: Callable[[str, str, str], None] | None) -> None:
    """Register the callback that tells the live session how it ended.

    Called with (title, result, status) where status is one of "done",
    "cancelled", "expired" or "failed". Without it the model only remembers
    its own CONFIRMATION_PENDING reply and keeps asking again after the user
    already pressed CONFIRM.
    """
    global _done_cb
    _done_cb = cb


def _notify(title: str, result: str, status: str) -> None:
    if _done_cb is None:
        return
    with contextlib.suppress(Exception):
        _done_cb(title, result, status)


def _log(message: str) -> None:
    if _log_cb is None:
        return
    with contextlib.suppress(Exception):
        _log_cb(message)


def _describe(title: str) -> str:
    return (
        f"[CONFIRMATION_PENDING] A confirmation is waiting on screen for: {title}. "
        "Say one short sentence in the user's language asking them to confirm it "
        "on the HUD. Do not claim it is done."
    )


def request(key: str, title: str, detail: str, run: Callable[[], str]) -> str:
    """Park an irreversible action behind the on-screen gate."""
    global _pending

    if _show_cb is None:
        return (
            f"I cannot confirm '{title}' right now because the interface is not "
            "available, so I have not done it."
        )

    with _lock:
        _pending = _Pending(
            key=key, title=title, detail=detail, run=run, at=time.monotonic()
        )

    try:
        _show_cb(title, detail)
    except Exception as exc:
        with _lock:
            _pending = None
        return f"Could not ask for confirmation: {exc}. Nothing was done."

    _log(f"SYS: awaiting confirmation — {title}")
    return _describe(title)


def resolve(accepted: bool) -> None:
    """Called by the UI when the user presses CONFIRM or CANCEL."""
    global _pending

    with _lock:
        item, _pending = _pending, None

    if _hide_cb is not None:
        with contextlib.suppress(Exception):
            _hide_cb()

    if item is None:
        return
    if time.monotonic() - item.at > TIMEOUT_SECONDS:
        _log(f"SYS: confirmation expired — {item.title}")
        _notify(item.title, "expired", "expired")
        return
    if not accepted:
        _log(f"SYS: cancelled — {item.title}")
        _notify(item.title, "cancelled", "cancelled")
        return

    def worker() -> None:
        try:
            result = item.run() or "Done."
            _log(f"SYS: confirmed — {item.title}. {result}")
            _notify(item.title, str(result), "done")
        except Exception as exc:
            _log(f"ERR: {item.title} failed — {exc}")
            _notify(item.title, str(exc), "failed")

    threading.Thread(target=worker, daemon=True, name=f"confirm-{item.key}").start()


def pending_title() -> str:
    """The title of the waiting confirmation, or '' when nothing is waiting."""
    with _lock:
        if _pending is None:
            return ""
        if time.monotonic() - _pending.at > TIMEOUT_SECONDS:
            return ""
        return _pending.title


def ask(ui, title: str, detail: str, timeout: float = 45.0) -> bool:
    """Blocking confirmation for callers that can afford to wait.

    Kept for direct action use; the tool layer prefers `request()`.
    """
    if ui is None or not hasattr(ui, "show_confirm"):
        return False
    done = threading.Event()
    answer = {"accepted": False}

    def answered(accepted: bool) -> None:
        answer["accepted"] = bool(accepted)
        done.set()

    try:
        ui.show_confirm(title, detail, answered)
    except TypeError:
        # Older facade without the callback parameter.
        try:
            ui.show_confirm(title, detail)
        except Exception:
            return False
        previous = getattr(ui, "on_confirm", None)

        def _cb(accepted: bool) -> None:
            answer["accepted"] = bool(accepted)
            done.set()

        try:
            ui.on_confirm = _cb
        except Exception:
            if previous is not None:
                ui.on_confirm = previous
            return False
    except Exception:
        return False

    done.wait(max(1.0, timeout))
    if hasattr(ui, "hide_confirm"):
        with contextlib.suppress(Exception):
            ui.hide_confirm()
    return answer["accepted"]
