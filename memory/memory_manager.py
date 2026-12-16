# memory/memory_manager.py
"""
Long-term memory and explicit saved notes.

Two separate stores on purpose:

  long_term.json   — facts the assistant inferred and decided were worth keeping
                     (name, preferences, projects, people). Searchable on demand,
                     never silently truncated.
  saved_notes.json — things the user explicitly said "save this". Bodies live
                     here in full; the prompt only carries the titles, and the
                     model calls list_notes when it needs a body.

Everything is plain JSON so a user can open it, read it, edit it or delete it.
"""

from __future__ import annotations

import json
import re
import threading
import time
from datetime import datetime
from pathlib import Path

_BASE = Path(__file__).resolve().parent
MEMORY_FILE = _BASE / "long_term.json"
NOTES_FILE = _BASE / "saved_notes.json"
_LOCK = threading.RLock()

CATEGORIES = (
    "identity",
    "preferences",
    "projects",
    "people",
    "work",
    "devices",
    "notes",
)

# Cap what goes into the live prompt. Everything above the cap stays on disk and
# is reachable through recall_memory, so nothing is lost by capping the prompt.
PROMPT_BUDGET_CHARS = 4000


def _read_json(path: Path, default):
    try:
        if not path.exists():
            return default
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, type(default)) else default
    except Exception:
        return default


def _write_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)


# ── Long-term memory ────────────────────────────────────────────────────────

def load_memory() -> dict:
    with _LOCK:
        data = _read_json(MEMORY_FILE, {})
        if not isinstance(data, dict):
            return {}
        # Normalise old flat files into the {category: {key: {value, updated}}}
        # shape without destroying anything already stored.
        for category, items in list(data.items()):
            if not isinstance(items, dict):
                data[category] = {"_note": {"value": str(items), "updated": _now()}}
                continue
            for key, value in list(items.items()):
                if not isinstance(value, dict) or "value" not in value:
                    items[key] = {"value": value, "updated": _now()}
        return data


def save_memory(memory: dict) -> None:
    with _LOCK:
        _write_json(MEMORY_FILE, memory)


def update_memory(updates: dict) -> None:
    """Merge ``{category: {key: value}}`` (value may be a string or a record)."""
    with _LOCK:
        memory = load_memory()
        for category, items in (updates or {}).items():
            if not isinstance(items, dict):
                continue
            bucket = memory.setdefault(str(category), {})
            if not isinstance(bucket, dict):
                bucket = memory[str(category)] = {}
            for key, value in items.items():
                if isinstance(value, dict) and "value" in value:
                    record = dict(value)
                    record.setdefault("updated", _now())
                else:
                    record = {"value": str(value), "updated": _now()}
                bucket[str(key)] = record
        save_memory(memory)


def forget(category: str, key: str) -> bool:
    with _LOCK:
        memory = load_memory()
        bucket = memory.get(category)
        if isinstance(bucket, dict) and key in bucket:
            del bucket[key]
            if not bucket:
                memory.pop(category, None)
            save_memory(memory)
            return True
        return False


def format_memory_for_prompt(memory: dict | None = None) -> str:
    memory = memory if memory is not None else load_memory()
    if not memory:
        return ""
    lines = ["[WHAT YOU REMEMBER ABOUT THE USER]"]
    used = 0
    for category in sorted(memory, key=lambda c: (c not in CATEGORIES, c)):
        items = memory.get(category)
        if not isinstance(items, dict) or not items:
            continue
        lines.append(f"\n{category.title()}:")
        for key, record in items.items():
            value = record.get("value") if isinstance(record, dict) else record
            line = f"- {key}: {value}"
            if used + len(line) > PROMPT_BUDGET_CHARS:
                lines.append("- (more stored — call recall_memory to search it)")
                return "\n".join(lines)
            lines.append(line)
            used += len(line)
    return "\n".join(lines) + "\n"


def search_memory(query: str, limit: int = 8) -> str:
    query = (query or "").strip().lower()
    memory = load_memory()
    if not memory:
        return "I do not have anything stored about you yet."
    terms = [t for t in re.split(r"\W+", query) if len(t) > 1]
    hits: list[tuple[int, str]] = []
    for category, items in memory.items():
        if not isinstance(items, dict):
            continue
        for key, record in items.items():
            value = record.get("value") if isinstance(record, dict) else record
            haystack = f"{category} {key} {value}".lower()
            if not terms:
                score = 1
            else:
                score = sum(1 for term in terms if term in haystack)
            if score:
                updated = record.get("updated", "") if isinstance(record, dict) else ""
                hits.append((score, f"{category}/{key}: {value} ({updated})"))
    if not hits:
        return f"I could not find anything about '{query}' in memory."
    hits.sort(key=lambda pair: pair[0], reverse=True)
    lines = [h for _, h in hits[:limit]]
    return "From memory:\n" + "\n".join(f"- {line}" for line in lines)


def all_facts() -> list[dict]:
    """Flat list for the memory panel: category, key, value, updated."""
    out = []
    for category, items in load_memory().items():
        if not isinstance(items, dict):
            continue
        for key, record in items.items():
            value = record.get("value") if isinstance(record, dict) else record
            updated = record.get("updated", "") if isinstance(record, dict) else ""
            out.append(
                {"category": category, "key": key, "value": value, "updated": updated}
            )
    return out


# ── Saved notes (explicit "save this") ──────────────────────────────────────

def _load_notes() -> list[dict]:
    data = _read_json(NOTES_FILE, [])
    return data if isinstance(data, list) else []


def save_note(title: str, content: str) -> dict:
    title = (title or "").strip() or "Untitled note"
    content = (content or "").strip()
    if not content:
        return {"ok": False, "error": "the note was empty"}
    with _LOCK:
        notes = _load_notes()
        for note in notes:
            if note.get("title", "").lower() == title.lower():
                if note.get("content") == content:
                    return {
                        "ok": True,
                        "id": note.get("id"),
                        "title": note.get("title"),
                        "created": False,
                        "changed": False,
                    }
                note["content"] = content
                note["updated"] = _now()
                _write_json(NOTES_FILE, notes)
                return {
                    "ok": True,
                    "id": note.get("id"),
                    "title": note.get("title"),
                    "created": False,
                    "changed": True,
                }
        note = {
            "id": (max((n.get("id", 0) for n in notes), default=0) + 1),
            "title": title,
            "content": content,
            "created": _now(),
            "updated": _now(),
        }
        notes.append(note)
        _write_json(NOTES_FILE, notes)
        return {
            "ok": True,
            "id": note["id"],
            "title": title,
            "created": True,
            "changed": True,
        }


def list_notes(query: str = "") -> str:
    notes = _load_notes()
    if not notes:
        return "No notes have been saved yet."
    q = (query or "").strip().lower()
    if q:
        notes = [
            n
            for n in notes
            if q in n.get("title", "").lower() or q in n.get("content", "").lower()
        ]
        if not notes:
            return f"No saved note matches '{query}'."
    lines = []
    for note in notes:
        body = note.get("content", "")
        if q:
            lines.append(
                f"#{note.get('id')} — {note.get('title')} (saved {note.get('updated', '')})\n"
                f"{body}"
            )
        else:
            preview = body if len(body) <= 120 else body[:117] + "..."
            lines.append(
                f"#{note.get('id')} — {note.get('title')} (saved {note.get('updated', '')}): {preview}"
            )
    return "\n".join(lines)


def delete_note(id_or_title: str) -> dict:
    target = (id_or_title or "").strip()
    if not target:
        return {"ok": False, "error": "no note was named"}
    with _LOCK:
        notes = _load_notes()
        for index, note in enumerate(notes):
            if str(note.get("id")) == target or note.get("title", "").lower() == target.lower():
                removed = notes.pop(index)
                _write_json(NOTES_FILE, notes)
                return {"ok": True, "id": removed.get("id"), "title": removed.get("title")}
    return {"ok": False, "error": f"no note matched '{target}'"}


def format_notes_for_prompt() -> str:
    notes = _load_notes()
    if not notes:
        return ""
    lines = ["[SAVED NOTES — titles only; call list_notes for a body]"]
    for note in notes[-30:]:
        lines.append(f"- #{note.get('id')}: {note.get('title')}")
    return "\n".join(lines) + "\n"


def _now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M")
