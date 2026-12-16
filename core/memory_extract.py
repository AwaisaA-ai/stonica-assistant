"""
Pull durable personal facts out of a finished exchange.

Runs in the background after a turn, never on the voice path. The model is asked
for a small JSON list and anything that is not clearly a stable fact about the
user is dropped. Failure is silent: memory extraction must never cost a reply.
"""

from __future__ import annotations

import json
import threading

from core import gemini
from memory.memory_manager import update_memory

_PROMPT_HEAD = """From this exchange, extract only durable facts about the USER that
would still be true next week: their name, preferences, people, projects,
devices, work, recurring plans. Ignore one-off requests, questions, opinions
about the assistant, and anything the assistant said about itself.

Return ONLY a JSON array (possibly empty). Each item:
{"category": "identity|preferences|projects|people|work|devices|notes",
 "key": "short snake_case label", "value": "one short sentence"}
"""


def _prompt(user_text: str, assistant_text: str) -> str:
    # Built by concatenation, never str.format: the schema above is full of
    # braces and format() would read them as fields (KeyError: '"category"').
    return (
        _PROMPT_HEAD
        + "\nUSER: "
        + user_text[:2000]
        + "\nASSISTANT: "
        + assistant_text[:2000]
        + "\n"
    )


def extract(user_text: str, assistant_text: str) -> list[dict]:
    if not (user_text or "").strip() or not (assistant_text or "").strip():
        return []
    prompt = _prompt(user_text, assistant_text)
    data = gemini.as_json(prompt, tier=gemini.FAST, default=[])
    if isinstance(data, dict):
        data = [data]
    if not isinstance(data, list):
        return []
    facts = []
    for item in data[:8]:
        if not isinstance(item, dict):
            continue
        category = str(item.get("category") or "notes").strip().lower()
        key = str(item.get("key") or "").strip()
        value = str(item.get("value") or "").strip()
        if not key or not value or len(value) > 300:
            continue
        if category not in (
            "identity", "preferences", "projects", "people", "work", "devices", "notes"
        ):
            category = "notes"
        facts.append({"category": category, "key": key, "value": value})
    return facts


def extract_in_background(user_text: str, assistant_text: str) -> None:
    def worker() -> None:
        try:
            facts = extract(user_text, assistant_text)
            if not facts:
                return
            updates: dict[str, dict] = {}
            for fact in facts:
                updates.setdefault(fact["category"], {})[fact["key"]] = fact["value"]
            update_memory(updates)
            print(f"[Memory] extracted {len(facts)} fact(s)")
        except Exception as exc:
            print(f"[Memory] extraction skipped: {exc}")

    threading.Thread(target=worker, daemon=True, name="MemoryExtract").start()
