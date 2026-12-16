"""Everything Stonica has heard and said, searchable across sessions."""

from __future__ import annotations

import contextlib

from core import conversation_log


def conversation(parameters: dict, player=None, session_memory=None) -> str:
    action = str(parameters.get("action") or "recent").strip().lower()
    query = str(parameters.get("query") or "").strip()
    limit = int(parameters.get("limit") or 8)

    if action == "search":
        if not query:
            return "What should I search the conversation history for?"
        turns = conversation_log.search(query, limit=max(1, min(40, limit)))
        if not turns:
            return f"I found nothing about '{query}' in the saved conversations."
        return conversation_log.format_turns(turns)

    if action == "stats":
        stats = conversation_log.stats()
        return f"{stats['turns']} saved turns since {stats['since']}."

    turns = conversation_log.list_turns(days=15, limit=max(1, min(40, limit)))
    if not turns:
        return "There is no saved conversation yet."
    text = conversation_log.format_turns(turns)
    if player is not None:
        with contextlib.suppress(Exception):
            player.show_content("CONVERSATION", text)
    return text


TOOL = {
    "name": "conversation",
    "description": (
        "Recalls recent conversation or searches everything Stonica has heard and "
        "said in the last two weeks. Actions: recent, search, stats."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING", "description": "recent | search | stats"},
            "query": {"type": "STRING", "description": "Keyword to search for."},
            "limit": {"type": "NUMBER", "description": "How many turns to show."},
        },
        "required": [],
    },
    "handler": conversation,
}
