"""
Take back what the assistant did.

Only reversible operations are recorded: files it moved, renamed, created or
wrote, and settings it changed. Shell commands and messages sent are not
undoable and are never put on the stack.
"""

from __future__ import annotations

import threading
import time


class UndoStack:
    def __init__(self, limit: int = 50):
        self._items: list[dict] = []
        self._lock = threading.Lock()
        self._limit = limit

    def push(self, description: str, undo) -> None:
        with self._lock:
            self._items.append(
                {"description": description, "undo": undo, "at": time.time()}
            )
            del self._items[:-self._limit]

    def history(self) -> list[str]:
        with self._lock:
            return [item["description"] for item in reversed(self._items)]

    def undo_last(self) -> str:
        with self._lock:
            if not self._items:
                return "There is nothing to undo."
            item = self._items.pop()
        try:
            item["undo"]()
            return f"Undone: {item['description']}"
        except Exception as exc:
            return f"Could not undo '{item['description']}': {exc}"

    def clear(self) -> None:
        with self._lock:
            self._items.clear()


undo_stack = UndoStack()
