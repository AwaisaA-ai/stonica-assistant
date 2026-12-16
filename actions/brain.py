"""
Second Brain: typed, searchable long-term memory.

`remember` writes one belief, `recall` searches, `forget` removes by id, and
`import` accepts lines shaped `subject: value`.
"""

from __future__ import annotations

import contextlib

from core import second_brain


def brain(parameters: dict, player=None, session_memory=None) -> str:
    action = str(parameters.get("action") or "status").strip().lower()

    if action in ("remember", "save", "add"):
        subject = str(parameters.get("subject") or "").strip()
        value = str(parameters.get("value") or "").strip()
        if not subject or not value:
            return "I need both a subject and a value to remember."
        kind = str(parameters.get("type") or "notes").strip().lower()
        predicate = str(parameters.get("predicate") or "").strip()
        evidence = str(parameters.get("evidence") or "said by the user").strip()
        text = f"{subject} {predicate + ' ' if predicate else ''}{value}".strip()
        result = second_brain.remember(f"[{kind}] {text} — {evidence}")
        if player is not None:
            with contextlib.suppress(Exception):
                player.write_log(f"SYS: {result}")
        return result

    if action in ("recall", "search", "find"):
        query = str(parameters.get("query") or parameters.get("subject") or "").strip()
        return second_brain.recall(query)

    if action in ("status", "stats"):
        return second_brain.status()

    if action == "import":
        text = str(parameters.get("value") or parameters.get("evidence") or "").strip()
        if not text:
            return "Paste the lines to import."
        return second_brain.import_text(text)

    if action in ("forget", "delete", "remove"):
        subject = str(parameters.get("subject") or parameters.get("query") or "").strip()
        if not subject:
            return "What should I forget?"
        return second_brain.forget(subject)

    return f"Unknown brain action '{action}'."


TOOL = {
    "name": "brain",
    "description": (
        "Second Brain — durable personal memory. Use for 'yaad rakho', "
        "'tumhe mere baare me kya pata', 'bhool jao'. Actions: status, remember, "
        "recall, import, forget."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING", "description": "status | remember | recall | import | forget"},
            "subject": {"type": "STRING", "description": "Who or what the belief is about."},
            "value": {"type": "STRING", "description": "The fact itself."},
            "type": {"type": "STRING", "description": "identity | preference | goal | project | habit | decision | constraint"},
            "predicate": {"type": "STRING", "description": "Tag such as prefers or works_at."},
            "evidence": {"type": "STRING", "description": "Where this came from."},
            "confidence": {"type": "NUMBER", "description": "0.0 to 1.0."},
            "query": {"type": "STRING", "description": "Search term."},
            "limit": {"type": "NUMBER", "description": "Max results."},
            "id": {"type": "NUMBER", "description": "Belief id."},
        },
        "required": [],
    },
    "handler": brain,
}
