"""
The business brain: drafts, summaries and lead reads.

Nothing here sends anything. A draft is composed, stored, shown to the user, and
sent only after an explicit confirm=true call. That separation is the whole
safety model of business mode.
"""

from __future__ import annotations

from core import gemini, business_db


def draft_reply(name: str, kind: str = "reply", context: str = "") -> dict:
    client = business_db.get_client(name)
    if client is None:
        return {"ok": False, "error": f"no CRM record for '{name}'"}

    history = []
    for note in client.get("notes", [])[:5]:
        history.append(f"note: {note.get('body')}")
    for quote in client.get("quotes", [])[:3]:
        history.append(f"quote: {quote.get('title')} {quote.get('amount')} {quote.get('currency')}")
    for project in client.get("projects", [])[:3]:
        history.append(f"project: {project.get('title')} ({project.get('status')})")

    prompt = (
        f"Write a short WhatsApp {kind} to {name}. Sound like a real business "
        f"owner: warm, specific, no emojis unless the history uses them, no "
        f"invented numbers. Use only these facts:\n"
        + "\n".join(history)
        + (f"\nExtra context from the user: {context}" if context else "")
        + "\nReturn only the message text."
    )
    body = gemini.text(prompt, tier=gemini.SMART, timeout_ms=30_000, default="")
    if not body:
        return {"ok": False, "error": "the model did not return a draft"}
    return business_db.create_draft(name, body, chat=client.get("phone", ""))


def summarize_inbox(messages: list[dict]) -> str:
    if not messages:
        return "The inbox is empty."
    text = "\n".join(
        f"{m.get('chat', m.get('from', '?'))}: {m.get('text', '')[:200]}" for m in messages[:40]
    )
    prompt = (
        "Summarise these WhatsApp messages for a busy business owner. Group by "
        "person, mark anything urgent or money-related, and end with the one "
        "thing to answer first. Short bullets, no preamble.\n\n" + text
    )
    return gemini.text(prompt, tier=gemini.SMART, timeout_ms=45_000, default="No summary available.")


def read_lead(name: str) -> str:
    client = business_db.get_client(name)
    if client is None:
        return f"No CRM record for '{name}'."
    parts = [f"{client['name']} — {client.get('company') or 'no company'}"]
    if client.get("phone"):
        parts.append(f"phone: {client['phone']}")
    if client.get("email"):
        parts.append(f"email: {client['email']}")
    parts.append(f"notes: {len(client.get('notes', []))}, quotes: {len(client.get('quotes', []))}")
    open_followups = [f for f in client.get("followups", []) if not f.get("done")]
    if open_followups:
        parts.append("follow-ups: " + "; ".join(f.get("what", "") for f in open_followups))
    return "\n".join(parts)
