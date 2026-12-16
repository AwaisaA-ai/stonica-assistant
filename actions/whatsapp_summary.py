"""Summarise the WhatsApp inbox in plain language."""

from __future__ import annotations

import contextlib

from actions.business_inbox import _messages
from core import business_brain


def whatsapp_summary(parameters: dict, player=None, session_memory=None) -> str:
    limit = int(parameters.get("limit") or 25)
    messages = _messages(limit)
    if not messages:
        return "The WhatsApp inbox is empty or not connected."
    summary = business_brain.summarize_inbox(messages)
    if player is not None:
        with contextlib.suppress(Exception):
            player.show_content("WHATSAPP SUMMARY", summary)
    return summary


TOOL = {
    "name": "whatsapp_summary",
    "description": "Summarises what is happening in the WhatsApp inbox right now, grouped by person.",
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "limit": {"type": "NUMBER", "description": "How many chats to summarise."},
        },
        "required": [],
    },
    "handler": whatsapp_summary,
}
