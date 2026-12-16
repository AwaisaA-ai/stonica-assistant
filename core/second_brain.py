"""
The Second Brain: one small, searchable store of what the user asked to keep.

`remember` writes, `recall` searches, `status` counts. The heavy lifting lives
in memory_manager; this module is the tool-facing surface.
"""

from __future__ import annotations

import re

from memory.memory_manager import (
    all_facts,
    forget as forget_fact,
    load_memory,
    search_memory,
    update_memory,
)


def remember(text: str) -> str:
    text = (text or "").strip()
    if not text:
        return "Nothing to remember — the request was empty."
    key = re.sub(r"[^a-z0-9]+", "_", text.lower())[:48].strip("_") or "note"
    update_memory({"notes": {key: text}})
    return f"Remembered: {text}"


def recall(query: str = "") -> str:
    return search_memory(query, limit=10)


def status() -> str:
    facts = all_facts()
    if not facts:
        return "The Second Brain is empty."
    categories: dict[str, int] = {}
    for fact in facts:
        categories[fact["category"]] = categories.get(fact["category"], 0) + 1
    parts = ", ".join(f"{name}: {count}" for name, count in sorted(categories.items()))
    return f"{len(facts)} stored fact(s) — {parts}."


def forget(subject: str) -> str:
    """Remove stored facts whose key or value mentions `subject`."""
    needle = (subject or "").strip().lower()
    if not needle:
        return "What should I forget?"
    removed = 0
    for fact in all_facts():
        if needle in fact["key"].lower() or needle in fact["value"].lower():
            if forget_fact(fact["category"], fact["key"]):
                removed += 1
    if not removed:
        return f"I found nothing stored about '{subject}'."
    return f"Forgot {removed} fact(s) about '{subject}'."


def import_text(text: str) -> str:
    """Import lines shaped `category/key: value` (or `key: value`)."""
    added = 0
    updates: dict[str, dict] = {}
    for line in (text or "").splitlines():
        line = line.strip().lstrip("-• ").strip()
        if not line or ":" not in line:
            continue
        head, value = line.split(":", 1)
        value = value.strip()
        if not value:
            continue
        if "/" in head:
            category, key = head.split("/", 1)
        else:
            category, key = "notes", head
        category = category.strip().lower() or "notes"
        key = re.sub(r"[^a-z0-9_]+", "_", key.strip().lower())[:48].strip("_")
        if not key:
            continue
        updates.setdefault(category, {})[key] = value
        added += 1
    if not updates:
        return "No importable lines found."
    update_memory(updates)
    return f"Imported {added} fact(s)."
