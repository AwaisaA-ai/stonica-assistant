"""Read the local CRM."""

from __future__ import annotations

import contextlib

from actions._business_common import crm_overview, format_client, log
from core import business_db


def business_client(parameters: dict, player=None, session_memory=None) -> str:
    name = str(parameters.get("name") or "").strip()
    if not name:
        text = crm_overview()
        if player is not None:
            with contextlib.suppress(Exception):
                player.show_content("CRM", text)
        return text

    client = business_db.get_client(name)
    if client is None:
        matches = business_db.list_clients(name)
        if not matches:
            return f"No CRM record for '{name}'."
        client = business_db.get_client(matches[0]["name"])
    text = format_client(client)
    log(f"read {client['name']}", player)
    if player is not None:
        with contextlib.suppress(Exception):
            player.show_content("CLIENT", text)
    return text


TOOL = {
    "name": "business_client",
    "description": (
        "Reads the local business CRM. Without a name, lists all clients. With a "
        "name, shows the full record: notes, quotes, projects and follow-ups."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "name": {"type": "STRING", "description": "Client name; omit to list all."},
        },
        "required": [],
    },
    "handler": business_client,
}
