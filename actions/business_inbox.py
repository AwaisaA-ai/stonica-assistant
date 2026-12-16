"""Read the WhatsApp inbox and say what needs attention."""

from __future__ import annotations

import contextlib

from actions._business_common import log
from core import business_db, business_brain, whatsapp_bridge


def _normalise(message: dict) -> dict:
    """The sidecar speaks body/chat_name/sender; the business layer wants text/chat/from."""
    return {
        "chat": message.get("chat") or message.get("chat_name") or message.get("chat_id") or "?",
        "from": message.get("from") or message.get("sender") or "?",
        "text": message.get("text") or message.get("body") or "",
        "time": message.get("time") or message.get("timestamp") or "",
    }


def _messages(limit: int) -> list[dict]:
    messages = whatsapp_bridge.recent_messages(limit=max(5, limit * 3))
    if messages:
        return [_normalise(message) for message in messages]
    # Fall back to the MCP sidecar's local store when the HTTP bridge is off.
    with contextlib.suppress(Exception):
        import json
        from pathlib import Path

        store = Path(__file__).resolve().parent.parent / "mcp_servers" / "whatsapp" / "store.json"
        data = json.loads(store.read_text(encoding="utf-8"))
        out = []
        for chat in data.get("chats", [])[:limit]:
            for message in chat.get("messages", [])[-3:]:
                out.append(
                    {
                        "chat": chat.get("name", "?"),
                        "from": message.get("from", "?"),
                        "text": message.get("text", ""),
                        "time": message.get("time", ""),
                    }
                )
        return out
    return []


def business_inbox(parameters: dict, player=None, session_memory=None) -> str:
    limit = int(parameters.get("limit") or 25)
    create_leads = bool(parameters.get("create_leads"))
    messages = _messages(limit)
    if not messages:
        return (
            "The WhatsApp inbox is empty or not connected. Link WhatsApp in "
            "Settings, or enable the sidecar, then try again."
        )

    summary = business_brain.summarize_inbox(messages)
    lines = [summary, ""]

    if create_leads:
        known = {c["name"].lower() for c in business_db.list_clients()}
        created = []
        for message in messages:
            chat = str(message.get("chat") or "").strip()
            if chat and chat.lower() not in known:
                result = business_db.upsert_client(chat, tags="lead,whatsapp")
                if result.get("ok"):
                    created.append(chat)
                    known.add(chat.lower())
        if created:
            lines.append("Saved as new leads: " + ", ".join(created))

    text = "\n".join(lines).strip()
    log("inbox checked", player)
    if player is not None:
        with contextlib.suppress(Exception):
            player.show_content("WHATSAPP INBOX", text)
    return text


TOOL = {
    "name": "business_inbox",
    "description": (
        "Reads the WhatsApp inbox and reports what needs attention: new leads, "
        "price/payment questions, anything urgent. Scans only; it never sends. "
        "Set create_leads=true ONLY when the user explicitly asks to save the "
        "chats as CRM leads."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "limit": {"type": "NUMBER", "description": "How many chats to scan."},
            "create_leads": {"type": "BOOLEAN", "description": "Save unknown chats as leads."},
        },
        "required": [],
    },
    "handler": business_inbox,
}
