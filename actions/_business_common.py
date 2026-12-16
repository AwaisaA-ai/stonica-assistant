"""Shared formatting and lookups for the business actions."""

from __future__ import annotations

import contextlib
from datetime import datetime, timedelta

from core import business_db


def client_or_none(name: str) -> dict | None:
    return business_db.get_client(name)


def find_client(query: str) -> dict | None:
    query = (query or "").strip()
    if not query:
        return None
    exact = business_db.get_client(query)
    if exact:
        return exact
    matches = business_db.list_clients(query)
    return matches[0] if matches else None


def log(message: str, player=None) -> None:
    print(f"[Business] {message}")
    if player is not None:
        with contextlib.suppress(Exception):
            player.write_log(f"BUSINESS: {message}")


def format_client(client: dict) -> str:
    lines = [f"{client.get('name')}"]
    for label, key in (("Company", "company"), ("Phone", "phone"), ("Email", "email")):
        if client.get(key):
            lines.append(f"{label}: {client[key]}")
    if client.get("tags"):
        lines.append(f"Tags: {client['tags']}")
    lines.append(f"Added: {client.get('created', '?')}")
    if client.get("notes"):
        lines.append(f"\nNotes ({len(client['notes'])}):")
        for note in client["notes"][:5]:
            lines.append(f"- {note.get('created', '')[:10]}  {note.get('body', '')}")
    if client.get("quotes"):
        lines.append(f"\nQuotes ({len(client['quotes'])}):")
        for quote in client["quotes"][:5]:
            lines.append(
                f"- {quote.get('title')}  {quote.get('amount', '')} {quote.get('currency', '')} "
                f"[{quote.get('status')}]"
            )
    if client.get("projects"):
        lines.append(f"\nProjects ({len(client['projects'])}):")
        for project in client["projects"][:5]:
            lines.append(f"- {project.get('title')} [{project.get('status')}]")
    open_followups = [f for f in client.get("followups", []) if not f.get("done")]
    if open_followups:
        lines.append(f"\nOpen follow-ups ({len(open_followups)}):")
        for followup in open_followups[:5]:
            lines.append(f"- {followup.get('what')} (due {followup.get('due') or 'any time'})")
    return "\n".join(lines)


def crm_overview() -> str:
    stats = business_db.stats()
    clients = business_db.list_clients()
    lines = [
        f"CRM: {stats.get('clients', 0)} clients, {stats.get('notes', 0)} notes, "
        f"{stats.get('quotes', 0)} quotes, {stats.get('projects', 0)} projects, "
        f"{stats.get('followups', 0)} follow-ups, {stats.get('drafts', 0)} drafts."
    ]
    if clients:
        lines.append("")
        lines.extend(
            f"- {client['name']}"
            + (f" ({client['company']})" if client.get("company") else "")
            for client in clients[:25]
        )
    return "\n".join(lines)


def parse_due(value: str) -> str:
    value = (value or "").strip().lower()
    today = datetime.now().date()
    if not value or value in ("none", "later"):
        return ""
    if value == "today":
        return today.isoformat()
    if value == "tomorrow":
        return (today + timedelta(days=1)).isoformat()
    if value.startswith("+"):
        with contextlib.suppress(Exception):
            days = int(value[1:].rstrip("d"))
            return (today + timedelta(days=days)).isoformat()
    try:
        return datetime.strptime(value, "%Y-%m-%d").date().isoformat()
    except Exception:
        return value
