"""
Gmail through the official OAuth API.

Reads, searches, drafts, sends and replies. Credentials are shared with
core/gmail_client.py, which owns the token refresh.
"""

from __future__ import annotations

import base64
import contextlib
from email.mime.text import MIMEText

from core import confirm as _confirm
from core import gmail_client


def _headers(payload: dict) -> dict:
    return {h.get("name", ""): h.get("value", "") for h in payload.get("headers", [])}


def _header(value: str) -> str:
    """Fold a value onto one line so a newline cannot inject a header."""
    return " ".join(str(value).split())


def _body(payload: dict) -> str:
    chunks = []
    if payload.get("body", {}).get("data"):
        with contextlib.suppress(Exception):
            chunks.append(
                base64.urlsafe_b64decode(payload["body"]["data"]).decode("utf-8", "replace")
            )
    for part in payload.get("parts", []) or []:
        mime = part.get("mimeType", "")
        if mime.startswith("multipart"):
            chunks.append(_body(part))
        elif mime == "text/plain" and part.get("body", {}).get("data"):
            with contextlib.suppress(Exception):
                chunks.append(
                    base64.urlsafe_b64decode(part["body"]["data"]).decode("utf-8", "replace")
                )
    return "\n".join(chunk for chunk in chunks if chunk).strip()


def _list(service, query: str, limit: int) -> str:
    result = service.users().messages().list(
        userId="me", q=query, maxResults=max(1, min(25, limit))
    ).execute()
    messages = result.get("messages", [])
    if not messages:
        return "No messages matched."
    lines = []
    for message in messages:
        data = service.users().messages().get(
            userId="me", id=message["id"], format="metadata",
            metadataHeaders=["From", "Subject", "Date"],
        ).execute()
        headers = _headers(data.get("payload", {}))
        lines.append(
            f"• [{message['id']}] {headers.get('Subject', '(no subject)')} — "
            f"{headers.get('From', '?')} ({headers.get('Date', '')[:16]})"
        )
    return "\n".join(lines)


def _read(service, message_id: str) -> str:
    data = service.users().messages().get(
        userId="me", id=message_id, format="full"
    ).execute()
    headers = _headers(data.get("payload", {}))
    body = _body(data.get("payload", {})) or data.get("snippet", "")
    return (
        f"From: {headers.get('From', '?')}\n"
        f"Subject: {headers.get('Subject', '(no subject)')}\n"
        f"Date: {headers.get('Date', '')}\n\n"
        f"{body[:6000]}"
    )


def _raw(to: str, subject: str, body: str) -> dict:
    message = MIMEText(body)
    message["to"] = _header(to)
    message["subject"] = _header(subject)
    return {"raw": base64.urlsafe_b64encode(message.as_bytes()).decode("ascii")}


def _setup_guide() -> str:
    """Step-by-step Gmail setup for a first-time user."""
    return (
        "Gmail is not set up yet. One-time setup (about 2 minutes):\n"
        "1. Open https://console.cloud.google.com/ and sign in with your Google account.\n"
        "2. Create a project (e.g. Stonica-Local), then APIs & Services → Library → enable Gmail API.\n"
        "3. OAuth consent screen → External → Create → App name \"Stonica\".\n"
        "   Add scopes: gmail.modify and gmail.send (modify includes reading).\n"
        "   Test users → add your own Gmail address.\n"
        "4. Credentials → Create credentials → OAuth client ID → Desktop app → download JSON.\n"
        "5. Save the downloaded file as config/gmail_credentials.json (next to api_keys.json).\n"
        "6. Start Stonica and ask for your mail — the browser opens for sign-in,\n"
        "   and the token is saved to config/gmail_token.json.\n"
        "After that you can say: unread mails, search <name>, read a mail, send a mail, reply."
    )


def gmail(parameters: dict, player=None, session_memory=None) -> str:
    action = str(parameters.get("action") or "").strip().lower()
    if not action:
        return "Which Gmail action should I perform?"

    problem = gmail_client.credentials_error()

    if action == "setup":
        return f"{problem}\n\n{_setup_guide()}" if problem else _setup_guide()

    if action == "status":
        if problem:
            return f"{problem}\n\n{_setup_guide()}"
        if gmail_client.has_token():
            return "Gmail is set up and ready — you can ask me to read, search, send or reply to mail."
        return (
            "Gmail credentials are saved but you haven't signed in yet. "
            "Ask me 'gmail status' again after you complete the browser sign-in, "
            "or just ask for your unread mail — it will open the browser for consent."
        )

    if problem:
        return f"{problem}\n\n{_setup_guide()}"

    try:
        service = gmail_client._service()
    except Exception as exc:
        return f"Gmail could not start: {exc}"

    query = str(parameters.get("query") or "").strip()
    try:
        limit = int(parameters.get("max_results") or 10)
    except (TypeError, ValueError):
        limit = 10
    limit = max(1, min(25, limit))
    message_id = str(parameters.get("message_id") or "").strip().strip("[]").strip()
    to = str(parameters.get("to") or "").strip()
    subject = str(parameters.get("subject") or "").strip()
    body = str(parameters.get("body") or "").strip()

    try:
        if action in ("unread", "inbox"):
            return _list(service, query or "is:unread in:inbox", limit)

        if action in ("search", "list"):
            return _list(service, query or "in:inbox", limit)

        if action in ("read", "open"):
            if not message_id:
                return "I need the message id from a previous search."
            return _read(service, message_id)

        if action in ("draft", "compose"):
            if not to or not subject:
                return "A draft needs a recipient and a subject."
            draft = service.users().drafts().create(
                userId="me", body={"message": _raw(to, subject, body)}
            ).execute()
            return f"Draft saved (id {draft.get('id', '?')}) for {to}."

        if action in ("send", "email"):
            if not to or not subject:
                return "An email needs a recipient and a subject."

            def run_send() -> str:
                try:
                    service.users().messages().send(
                        userId="me", body=_raw(to, subject, body)
                    ).execute()
                    return f"Email sent to {to}."
                except Exception as exc:
                    return f"Email send failed: {exc}"

            return _confirm.request(
                "gmail_send",
                f"Send email to {to}?",
                f"Subject: {subject}\n\n{body[:900]}",
                run_send,
            )

        if action == "reply":
            if not message_id or not body:
                return "A reply needs the message id and the body text."
            original = service.users().messages().get(
                userId="me", id=message_id, format="metadata",
                metadataHeaders=["From", "Subject", "Message-ID"],
            ).execute()
            headers = _headers(original.get("payload", {}))
            thread_id = str(original.get("threadId") or "")
            reply_subject = headers.get("Subject", "")
            if not reply_subject.lower().startswith("re:"):
                reply_subject = "Re: " + reply_subject
            reply_to = headers.get("From") or to or ""
            if not reply_to:
                return "I don't know who to reply to — the original message has no From address."
            original_msg_id = headers.get("Message-ID", "")

            def run_reply() -> str:
                try:
                    # Threading headers make Gmail group the reply under the
                    # original message instead of starting a new conversation.
                    msg = MIMEText(body)
                    msg["to"] = _header(reply_to)
                    msg["subject"] = _header(reply_subject)
                    if original_msg_id:
                        msg["In-Reply-To"] = original_msg_id
                        msg["References"] = original_msg_id
                    payload: dict = {
                        "raw": base64.urlsafe_b64encode(msg.as_bytes()).decode("ascii")
                    }
                    # threadId must be the thread id returned by the API; a
                    # message id here is rejected by Gmail with a 400.
                    if thread_id:
                        payload["threadId"] = thread_id
                    service.users().messages().send(
                        userId="me", body=payload
                    ).execute()
                    return f"Replied to {reply_to}."
                except Exception as exc:
                    return f"Reply failed: {exc}"

            return _confirm.request(
                "gmail_reply",
                f"Reply to {reply_to}?",
                f"Subject: {reply_subject}\n\n{body[:900]}",
                run_reply,
            )

        if action in ("mark_read", "read_mark"):
            if not message_id:
                return "I need a message id."

            def run_mark() -> str:
                try:
                    service.users().messages().modify(
                        userId="me", id=message_id, body={"removeLabelIds": ["UNREAD"]}
                    ).execute()
                    return "Marked as read."
                except Exception as exc:
                    return f"Mark as read failed: {exc}"

            return _confirm.request(
                "gmail_mark_read",
                f"Mark message {message_id[:10]} as read?",
                "This changes the message state in Gmail.",
                run_mark,
            )

        return f"Unknown Gmail action '{action}'."
    except Exception as exc:
        return f"Gmail {action} failed: {exc}"


TOOL = {
    "name": "gmail",
    "description": (
        "Gmail through the OAuth API: setup, status, unread, search, read, draft, send, reply, "
        "mark_read. Use this for every Gmail request — not browser_control. "
        "If Gmail is not set up, any Gmail request returns the step-by-step setup guide."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING", "description": "The Gmail operation."},
            "query": {"type": "STRING", "description": "Gmail search syntax."},
            "max_results": {"type": "NUMBER", "description": "How many messages."},
            "message_id": {"type": "STRING", "description": "Message id."},
            "to": {"type": "STRING", "description": "Recipient."},
            "subject": {"type": "STRING", "description": "Subject."},
            "body": {"type": "STRING", "description": "Message text."},
        },
        "required": ["action"],
    },
    "handler": gmail,
}
