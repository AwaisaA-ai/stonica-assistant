"""Send one approved draft. Requires confirm=true."""

from __future__ import annotations

import contextlib

from actions._business_common import log
from core import business_db, whatsapp_bridge


def business_send_draft(parameters: dict, player=None, session_memory=None) -> str:
    draft_id = parameters.get("draft_id")
    confirm = parameters.get("confirm")
    if draft_id is None:
        return "I need the draft id."
    draft = business_db.get_draft(int(draft_id))
    if draft is None:
        return f"Draft #{draft_id} does not exist."
    if draft.get("status") == "sent":
        return f"Draft #{draft_id} was already sent."
    if confirm is not True:
        return (
            f"Draft #{draft_id} is still waiting for approval. Show it to the user "
            "and call again with confirm=true only after they say yes."
        )

    chat = draft.get("chat") or draft.get("client") or ""
    body = draft.get("body", "")
    result = whatsapp_bridge.send_message(chat, body)
    if not result.get("ok"):
        # The bridge may be off; try the send_message path (it owns the honest
        # error sentences). Only a real "Sent ..." result counts as success.
        try:
            from actions.send_message import send_message

            fallback = send_message(
                {"receiver": chat, "message_text": body, "platform": "WhatsApp"},
                player=player,
                _trusted=True,
            ) or ""
            if str(fallback).strip().lower().startswith("sent"):
                result = {"ok": True}
            else:
                return (
                    f"Could not send draft #{draft_id}: "
                    f"{result.get('error') or fallback}"
                )
        except Exception as exc:
            return f"Could not send draft #{draft_id}: {result.get('error') or exc}"

    business_db.mark_draft_sent(int(draft_id))
    log(f"sent draft #{draft_id} to {chat}", player)
    return f"Sent draft #{draft_id} to {chat}."


TOOL = {
    "name": "business_send_draft",
    "description": (
        "Sends ONE draft previously created by business_draft, only after the user "
        "explicitly approved that exact draft (confirm=true). Without approval it "
        "returns the draft as pending and sends nothing."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "draft_id": {"type": "NUMBER", "description": "The draft id."},
            "confirm": {"type": "BOOLEAN", "description": "true only after approval."},
        },
        "required": ["draft_id", "confirm"],
    },
    "handler": business_send_draft,
}
