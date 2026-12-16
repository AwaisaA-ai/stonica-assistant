"""
Prepare a WhatsApp draft and store it for review.

Nothing is sent here. The draft id is returned so business_send_draft can send it
only after the user explicitly approves.
"""

from __future__ import annotations

import contextlib

from actions._business_common import log
from core import business_brain, business_db


def business_draft(parameters: dict, player=None, session_memory=None) -> str:
    chat = str(parameters.get("chat") or parameters.get("name") or "").strip()
    intent = str(parameters.get("intent") or "reply").strip().lower()
    message = str(parameters.get("message") or "").strip()
    amount = parameters.get("amount")
    currency = str(parameters.get("currency") or "").strip()
    reason = str(parameters.get("reason") or "").strip()

    if not chat:
        return "Which chat should the draft go to?"

    if not message:
        result = business_brain.draft_reply(chat, kind=intent, context=reason)
        if not result.get("ok"):
            return f"I could not draft that: {result.get('error')}"
        draft_id = result["id"]
        message = result.get("body", "")
    else:
        result = business_db.create_draft(chat, message, chat=chat)
        if not result.get("ok"):
            return f"Could not save the draft: {result.get('error')}"
        draft_id = result["id"]

    if intent in ("quote", "payment") and amount is not None:
        with contextlib.suppress(Exception):
            business_db.add_quote(
                chat, f"{intent.title()} draft #{draft_id}", str(amount), currency, reason
            )

    log(f"draft #{draft_id} for {chat}", player)
    return (
        f"Draft #{draft_id} for {chat} ({intent}):\n\n{message}\n\n"
        "Say 'bhej do' to approve it, or tell me what to change."
    )


TOOL = {
    "name": "business_draft",
    "description": (
        "Prepares a WhatsApp reply/quote/payment/follow-up draft and saves it for "
        "review. intent is reply | quote | payment | followup. It never sends: "
        "show the draft to the user and wait for approval before calling "
        "business_send_draft. Returns a draft id."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "chat": {"type": "STRING", "description": "WhatsApp chat/contact name."},
            "intent": {"type": "STRING", "description": "reply | quote | payment | followup"},
            "message": {"type": "STRING", "description": "Exact message text, if known."},
            "amount": {"type": "NUMBER", "description": "Quote/payment amount."},
            "currency": {"type": "STRING", "description": "PKR, USD, etc."},
            "reason": {"type": "STRING", "description": "Why this is being sent."},
        },
        "required": ["chat"],
    },
    "handler": business_draft,
}
