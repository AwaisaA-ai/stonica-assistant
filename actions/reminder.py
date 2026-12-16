"""
Timed reminders with natural-language parsing, snooze, list, and cancel.

On Windows the reminder is a one-shot Task Scheduler entry running a tiny Python
script that raises a message box. On other platforms it falls back to a
background timer for this session (and says so).

Reminders are stored in data/reminders/reminders.json so they survive a restart.
"""

from __future__ import annotations

import contextlib
import json
import platform
import subprocess
import sys
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path

_SYSTEM = platform.system()
_ROOT = Path(__file__).resolve().parent.parent
_FOLDER = _ROOT / "data" / "reminders"
_STORE = _FOLDER / "reminders.json"
_LOCK = threading.RLock()


def _ensure_folder() -> None:
    _FOLDER.mkdir(parents=True, exist_ok=True)


def _load_all() -> list[dict]:
    _ensure_folder()
    if not _STORE.exists():
        return []
    try:
        return json.loads(_STORE.read_text(encoding="utf-8"))
    except Exception:
        return []


def _save_all(items: list[dict]) -> None:
    _ensure_folder()
    _STORE.write_text(json.dumps(items, indent=2), encoding="utf-8")


def _pythonw() -> str:
    python = Path(sys.executable)
    if _SYSTEM == "Windows":
        candidate = python.with_name("pythonw.exe")
        if candidate.exists():
            return str(candidate)
    return str(python)


def _script(message: str, when: str) -> Path:
    _FOLDER.mkdir(parents=True, exist_ok=True)
    path = _FOLDER / f"reminder_{int(time.time() * 1000)}.py"
    safe = message.replace("\\", "\\\\").replace("'", "\\'").replace("\n", " ")
    path.write_text(
        "import ctypes, sys\n"
        f"text = '{safe}'\n"
        "title = 'Stonica Reminder'\n"
        "try:\n"
        "    ctypes.windll.user32.MessageBoxW(0, text, title, 0x40)\n"
        "except Exception:\n"
        "    print(text)\n",
        encoding="utf-8",
    )
    return path


def _schedule_windows(when: datetime, message: str) -> str:
    script = _script(message, when.strftime("%Y-%m-%d %H:%M"))
    name = f"Stonica_Reminder_{int(time.time())}"
    command = f'"{_pythonw()}" "{script}"'
    date = when.strftime("%m/%d/%Y")
    clock = when.strftime("%H:%M")
    result = subprocess.run(
        [
            "schtasks", "/Create", "/TN", name, "/TR", command,
            "/SC", "ONCE", "/SD", date, "/ST", clock, "/F",
        ],
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        raise RuntimeError((result.stderr or result.stdout or "schtasks failed").strip())
    return name


def _fallback_timer(when: datetime, message: str, rid: str) -> None:
    delay = max(0.0, (when - datetime.now()).total_seconds())

    def fire() -> None:
        time.sleep(delay)
        try:
            import tkinter as tk

            root = tk.Tk()
            root.withdraw()
            root.after(100, root.destroy)
            from tkinter import messagebox

            messagebox.showinfo("Stonica Reminder", message)
        except Exception:
            print(f"[Reminder] {message}")

    threading.Thread(target=fire, daemon=True, name=f"ReminderTimer-{rid}").start()


def _parse_natural_when(text: str) -> datetime | None:
    """Parse relative phrases like 'tomorrow 9am', 'in 2 hours', 'next Monday'."""
    text = (text or "").strip().lower()
    now = datetime.now()
    if not text:
        return None

    # "in N hours/minutes"
    import re as _re

    m = _re.match(r"in\s+(\d+)\s*(minute|minutes|min|hour|hours|hr|hrs)", text)
    if m:
        n = int(m.group(1))
        unit = m.group(2)
        delta = timedelta(minutes=n) if unit.startswith("min") else timedelta(hours=n)
        return now + delta

    # "in N days"
    m = _re.match(r"in\s+(\d+)\s*(day|days)", text)
    if m:
        return now + timedelta(days=int(m.group(1)))

    # weekday names
    weekdays = {
        "monday": 0, "tuesday": 1, "wednesday": 2, "thursday": 3,
        "friday": 4, "saturday": 5, "sunday": 6,
    }
    for wday, idx in weekdays.items():
        if wday in text:
            target = now + timedelta(days=(idx - now.weekday()) % 7 or 7)
            time_part = text.replace(wday, "").strip()
            if time_part:
                try:
                    parsed = datetime.strptime(time_part, "%I %p").time()
                except Exception:
                    try:
                        parsed = datetime.strptime(time_part, "%H:%M").time()
                    except Exception:
                        parsed = datetime.strptime("09:00", "%H:%M").time()
            else:
                parsed = datetime.strptime("09:00", "%H:%M").time()
            return datetime.combine(target.date(), parsed)

    # "tomorrow [time]"
    if "tomorrow" in text:
        target = now + timedelta(days=1)
        rest = text.replace("tomorrow", "").strip()
        time_part = rest or "09:00"
        try:
            parsed = datetime.strptime(time_part, "%H:%M").time()
        except Exception:
            try:
                parsed = datetime.strptime(time_part, "%I %p").time()
            except Exception:
                parsed = datetime.strptime("09:00", "%H:%M").time()
        return datetime.combine(target.date(), parsed)

    # "today [time]"
    if "today" in text:
        rest = text.replace("today", "").strip()
        time_part = rest or "09:00"
        try:
            parsed = datetime.strptime(time_part, "%H:%M").time()
        except Exception:
            try:
                parsed = datetime.strptime(time_part, "%I %p").time()
            except Exception:
                parsed = datetime.strptime("09:00", "%H:%M").time()
        candidate = datetime.combine(now.date(), parsed)
        if candidate <= now:
            candidate += timedelta(days=1)
        return candidate

    # bare time "HH:MM" or "9am"
    for fmt in ("%H:%M", "%I %p", "%I:%M %p"):
        try:
            parsed = datetime.strptime(text, fmt).time()
            candidate = datetime.combine(now.date(), parsed)
            if candidate <= now:
                candidate += timedelta(days=1)
            return candidate
        except Exception:
            continue

    return None


def _fmt(dt: datetime) -> str:
    return dt.strftime("%d %b at %I:%M %p").lstrip("0")


def reminder(parameters: dict, player=None, session_memory=None) -> str:
    action = str(parameters.get("action") or "set").strip().lower()

    if action == "list":
        items = _load_all()
        pending = [i for i in items if not i.get("done")]
        if not pending:
            return "No pending reminders."
        lines = []
        for i in pending[:30]:
            when = i.get("when", "")
            lines.append(f"#{i.get('id')} — {when}: {i.get('message', '')}")
        return "\n".join(lines)

    if action == "done" or action == "cancel":
        rid = parameters.get("id")
        if rid is None:
            return "Which reminder id should I cancel?"
        with _LOCK:
            items = _load_all()
            items = [i for i in items if i.get("id") != int(rid)]
            _save_all(items)
        return f"Reminder #{rid} cancelled."

    if action == "snooze":
        rid = parameters.get("id")
        minutes = int(parameters.get("minutes") or 10)
        if rid is None:
            return "Which reminder id should I snooze?"
        with _LOCK:
            items = _load_all()
            for i in items:
                if i.get("id") == int(rid):
                    when = datetime.fromisoformat(i["when"]) + timedelta(minutes=minutes)
                    i["when"] = when.isoformat()
                    _save_all(items)
                    return f"Reminder #{rid} snoozed {minutes} minutes — now due {_fmt(when)}."
        return f"No reminder with id {rid}."

    if action == "set":
        message = str(parameters.get("message") or "").strip()
        when_text = str(parameters.get("when") or "").strip()
        date_text = str(parameters.get("date") or "").strip()
        time_text = str(parameters.get("time") or "").strip()

        if not message:
            return "What should the reminder say?"

        when = None
        if when_text:
            when = _parse_natural_when(when_text)
        elif date_text and time_text:
            try:
                when = datetime.strptime(f"{date_text} {time_text}", "%Y-%m-%d %H:%M")
            except Exception:
                return "Use the date as YYYY-MM-DD and the time as HH:MM (24-hour)."

        if when is None:
            return "I could not parse that time. Try 'tomorrow 9am', 'in 2 hours', or '2026-12-10 14:30'."

        if when <= datetime.now():
            return "That time has already passed — give me a future time."

        with _LOCK:
            items = _load_all()
            rid = max([i.get("id", 0) for i in items], default=0) + 1
            entry = {
                "id": rid,
                "message": message,
                "when": when.isoformat(),
                "done": False,
                "created": datetime.now().isoformat(),
            }
            items.append(entry)
            _save_all(items)

        if _SYSTEM == "Windows":
            try:
                _schedule_windows(when, message)
                return f"Reminder #{rid} set for {_fmt(when)}: {message}"
            except Exception as exc:
                print(f"[Reminder] Task Scheduler failed: {exc}")

        _fallback_timer(when, message, str(rid))
        return (
            f"Reminder #{rid} set for {_fmt(when)}: {message}. "
            "It will only fire while I am running."
        )

    return "Unknown reminder action. Use: set | list | done | snooze"


TOOL = {
    "name": "reminder",
    "description": (
        "Set, list, cancel, or snooze timed reminders. Accepts natural-language "
        "times like 'tomorrow 9am', 'in 2 hours', 'next Monday', or explicit "
        "YYYY-MM-DD HH:MM. Returns a reminder id used for done/snooze."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING", "description": "set | list | done | snooze"},
            "message": {"type": "STRING", "description": "Reminder text (for set)."},
            "when": {"type": "STRING", "description": "Natural time like 'tomorrow 9am' or 'in 2 hours' (for set)."},
            "date": {"type": "STRING", "description": "Date YYYY-MM-DD (for set)."},
            "time": {"type": "STRING", "description": "Time HH:MM 24-hour (for set)."},
            "id": {"type": "NUMBER", "description": "Reminder id (for done/snooze)."},
            "minutes": {"type": "NUMBER", "description": "Minutes to postpone (for snooze)."},
        },
        "required": ["action"],
    },
    "handler": reminder,
}
