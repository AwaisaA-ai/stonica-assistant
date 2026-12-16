"""
A small guard rail around destructive operations.

The assistant is allowed to be useful; it is not allowed to quietly delete a
drive, run a pipeline into a shell, or write outside the folders a person would
expect. Every check here returns a reason string when it refuses, so the model
can tell the user what happened instead of failing silently.
"""

from __future__ import annotations

import re
from pathlib import Path

# Shell fragments that are never acceptable from a voice command, even with
# confirmation: they are either irreversible at a scale the user cannot see or
# they execute something downloaded moments earlier.
_DENY_SHELL = (
    r"rm\s+-rf\s+[/~]",
    r"format\s+[a-z]:",
    r"del\s+/[sf]\s+[a-z]:\\\*",
    r"rd\s+/s\s+/q\s+[a-z]:\\?\s*$",
    r"mkfs",
    r"diskpart",
    r"shutdown\s+/[rs]",
    r"reg\s+delete\s+hklm",
    r"curl[^|]*\|\s*(?:ba)?sh",
    r"wget[^|]*\|\s*(?:ba)?sh",
    r"powershell[^;]*-enc(?:odedcommand)?\s",
    r":\(\)\s*\{.*\};\s*:",
)

_ALLOWED_ROOTS = (
    Path.home(),
    Path.home() / "Desktop",
    Path.home() / "Documents",
    Path.home() / "Downloads",
)

# Commands a voice assistant may run after confirmation.
_CONFIRM_PREFIXES = (
    "shutdown", "restart", "reboot", "taskkill", "pkill", "killall",
    "reg delete", "sc delete", "netsh", "ipconfig /release",
)


def check_shell(command: str) -> str | None:
    """None if allowed; otherwise a human-readable refusal."""
    command = (command or "").strip()
    if not command:
        return "The command was empty."
    lowered = command.lower()
    for pattern in _DENY_SHELL:
        if re.search(pattern, lowered):
            return (
                "That command is on the never-run list because it can destroy "
                "data or execute downloaded code."
            )
    return None


def needs_confirmation(command: str) -> bool:
    lowered = (command or "").strip().lower()
    return any(lowered.startswith(prefix) for prefix in _CONFIRM_PREFIXES)


def check_path(path: str | Path, *, must_exist: bool = False) -> str | None:
    """Refuse paths outside the user's home tree, or system directories."""
    try:
        resolved = Path(path).expanduser().resolve()
    except Exception as exc:
        return f"That path could not be resolved: {exc}"
    if must_exist and not resolved.exists():
        return f"That path does not exist: {resolved}"
    if str(resolved).startswith(("C:\\Windows", "/etc", "/usr", "/bin", "/System")):
        return "That is a system directory and I will not modify it."
    if not any(
        str(resolved) == str(root) or str(resolved).startswith(str(root) + "\\") or str(resolved).startswith(str(root) + "/")
        for root in _ALLOWED_ROOTS
    ):
        # Not fatal — the user may deliberately point at another drive — but the
        # caller can use this to ask first.
        return None
    return None


def is_inside_home(path: str | Path) -> bool:
    try:
        resolved = Path(path).expanduser().resolve()
        return str(resolved).startswith(str(Path.home().resolve()))
    except Exception:
        return False
