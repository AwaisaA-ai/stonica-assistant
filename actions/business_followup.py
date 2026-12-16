"""Follow-ups: list what is due, add one, or mark one done."""

from __future__ import annotations

from actions._business_common import log, parse_due
from core import business_db


def _format(followup: dict) -> str:
    due = followup.get("due") or "any time"
    done = "done" if followup.get("done") else "open"
    return (
        f"#{followup.get('id')} {followup.get('client', '?')}: "
        f"{followup.get('what', '')} — due {due} [{done}]"
    )


def business_followup(parameters: dict, player=None, session_memory=None) -> str:
    action = str(parameters.get("action") or "list").strip().lower()

    if action == "add":
        name = str(parameters.get("name") or "").strip()
        task = str(parameters.get("task") or parameters.get("notes") or "").strip()
        if not name or not task:
            return "I need a client name and what to follow up on."
        result = business_db.add_followup(name, task, parse_due(str(parameters.get("due") or "")))
        if not result.get("ok"):
            return f"Could not add the follow-up: {result.get('error')}"
        log(f"follow-up for {name}", player)
        return f"Follow-up #{result['id']} added for {name}: {task}."

    if action == "done":
        followup_id = parameters.get("id")
        if followup_id is None:
            return "Which follow-up id is done?"
        business_db.complete_followup(int(followup_id))
        return f"Follow-up #{followup_id} marked done."

    due_only = parameters.get("due") in (None, "", "due", "today") and action == "list"
    items = business_db.list_followups(due_only=due_only)
    if not items:
        return "No follow-ups need action right now."
    return "\n".join(_format(item) for item in items[:30])


TOOL = {
    "name": "business_followup",
    "description": (
        "Lists follow-ups that need action, adds one, or marks one done. Actions: "
        "list, add, done. due accepts today | tomorrow | +3d | YYYY-MM-DD. For "
        "done pass the id shown in the list."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING", "description": "list | add | done"},
            "name": {"type": "STRING", "description": "Client name."},
            "task": {"type": "STRING", "description": "What to follow up on."},
            "due": {"type": "STRING", "description": "today | tomorrow | +3d | YYYY-MM-DD"},
            "kind": {"type": "STRING", "description": "followup | payment | check_in | delivery"},
            "amount": {"type": "NUMBER", "description": "Amount tied to it."},
            "currency": {"type": "STRING", "description": "PKR, USD, etc."},
            "priority": {"type": "NUMBER", "description": "1 high, 2 normal, 3 low."},
            "id": {"type": "NUMBER", "description": "Follow-up id for done."},
            "notes": {"type": "STRING", "description": "Extra detail."},
        },
        "required": [],
    },
    "handler": business_followup,
}
