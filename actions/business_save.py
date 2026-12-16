"""Write clients, notes, quotes and projects into the CRM."""

from __future__ import annotations

from actions._business_common import log
from core import business_db


def business_save(parameters: dict, player=None, session_memory=None) -> str:
    action = str(parameters.get("action") or "").strip().lower()
    name = str(parameters.get("name") or "").strip()
    if not action or not name:
        return "I need an action and a client name."

    try:
        if action == "client":
            fields = {
                key: str(parameters.get(key) or "")
                for key in ("phone", "email", "company", "tags")
                if parameters.get(key)
            }
            if parameters.get("stage"):
                fields["tags"] = (fields.get("tags", "") + f",stage:{parameters['stage']}").strip(", ")
            result = business_db.upsert_client(name, **fields)
            if not result.get("ok"):
                return f"Could not save the client: {result.get('error')}"
            verb = "Added" if result.get("created") else "Updated"
            log(f"{verb} client {name}", player)
            return f"{verb} client '{name}'."

        if action == "note":
            body = str(parameters.get("message") or parameters.get("notes") or "").strip()
            if not body:
                return "What should the note say?"
            kind = str(parameters.get("kind") or "note").strip()
            result = business_db.add_note(name, f"[{kind}] {body}")
            if not result.get("ok"):
                return f"Could not save the note: {result.get('error')}"
            log(f"noted for {name}", player)
            return f"Added a {kind} note for '{name}'."

        if action == "quote":
            title = str(parameters.get("title") or "Quote").strip()
            amount = parameters.get("amount")
            if amount is None:
                return "A quote needs an amount."
            result = business_db.add_quote(
                name, title, str(amount),
                str(parameters.get("currency") or ""),
                str(parameters.get("notes") or ""),
            )
            if not result.get("ok"):
                return f"Could not save the quote: {result.get('error')}"
            log(f"quote {amount} for {name}", player)
            return f"Saved quote #{result['id']} for '{name}': {amount} {parameters.get('currency') or ''}."

        if action == "project":
            title = str(parameters.get("title") or "").strip()
            if not title:
                return "A project needs a title."
            result = business_db.add_project(
                name, title,
                str(parameters.get("notes") or ""),
                str(parameters.get("status") or "active"),
            )
            if not result.get("ok"):
                return f"Could not save the project: {result.get('error')}"
            log(f"project {title} for {name}", player)
            return f"Saved project '{title}' for '{name}'."

        return f"Unknown save action '{action}'. Use client, note, quote or project."
    except Exception as exc:
        return f"CRM save failed: {exc}"


TOOL = {
    "name": "business_save",
    "description": (
        "Writes to the local CRM: action=client adds/updates a client, note logs "
        "an interaction, quote stores a quote, project stores a project. Stages: "
        "lead | contacted | quoted | won | paid | lost. Call only when the user "
        "asks to save/update something; never invent amounts or dates."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING", "description": "client | note | quote | project"},
            "name": {"type": "STRING", "description": "Client name."},
            "phone": {"type": "STRING", "description": "Phone number."},
            "email": {"type": "STRING", "description": "Email address."},
            "company": {"type": "STRING", "description": "Company name."},
            "stage": {"type": "STRING", "description": "lead | contacted | quoted | won | paid | lost"},
            "currency": {"type": "STRING", "description": "PKR, USD, etc."},
            "notes": {"type": "STRING", "description": "Free text notes."},
            "message": {"type": "STRING", "description": "Note text."},
            "kind": {"type": "STRING", "description": "note | call | whatsapp | email"},
            "title": {"type": "STRING", "description": "Quote or project title."},
            "amount": {"type": "NUMBER", "description": "Quote amount."},
            "price": {"type": "NUMBER", "description": "Alias for amount."},
            "status": {"type": "STRING", "description": "Quote or project status."},
            "due_date": {"type": "STRING", "description": "YYYY-MM-DD."},
            "url": {"type": "STRING", "description": "Project link."},
        },
        "required": ["action", "name"],
    },
    "handler": business_save,
}
