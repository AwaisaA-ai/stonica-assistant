"""
Gmail over the Google API, with OAuth.

Credentials live in config/gmail_credentials.json; the token is cached in
config/gmail_token.json. Both are git-ignored. Every function returns a plain
string or a small dict so the model can read the result; missing credentials are
reported as a setup instruction, never as a stack trace.
"""

from __future__ import annotations

import base64
from email.mime.text import MIMEText
from pathlib import Path

_CONFIG_DIR = Path(__file__).resolve().parent.parent / "config"
_CREDS = _CONFIG_DIR / "gmail_credentials.json"
_TOKEN = _CONFIG_DIR / "gmail_token.json"
_SCOPES = [
    "https://www.googleapis.com/auth/gmail.readonly",
    "https://www.googleapis.com/auth/gmail.send",
]


def is_configured() -> bool:
    return _CREDS.exists()


def _service():
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials
    from googleapiclient.discovery import build

    creds = None
    if _TOKEN.exists():
        try:
            creds = Credentials.from_authorized_user_file(str(_TOKEN), _SCOPES)
        except Exception:
            creds = None
    if creds and creds.expired and creds.refresh_token:
        creds.refresh(Request())
        _TOKEN.write_text(creds.to_json(), encoding="utf-8")
    if not creds or not creds.valid:
        if not _CREDS.exists():
            raise RuntimeError(
                "Gmail is not set up. Download the OAuth client file from Google "
                "Cloud and save it as config/gmail_credentials.json."
            )
        from google_auth_oauthlib.flow import InstalledAppFlow

        flow = InstalledAppFlow.from_client_secrets_file(str(_CREDS), _SCOPES)
        creds = flow.run_local_server(port=0)
        _TOKEN.write_text(creds.to_json(), encoding="utf-8")
    return build("gmail", "v1", credentials=creds)


def list_unread(limit: int = 10) -> str:
    try:
        service = _service()
        result = service.users().messages().list(
            userId="me", q="is:unread", maxResults=limit
        ).execute()
        messages = result.get("messages", [])
        if not messages:
            return "No unread mail."
        lines = []
        for message in messages:
            data = service.users().messages().get(
                userId="me", id=message["id"], format="metadata",
                metadataHeaders=["From", "Subject", "Date"],
            ).execute()
            headers = {
                h["name"]: h["value"] for h in data.get("payload", {}).get("headers", [])
            }
            lines.append(
                f"• {headers.get('Subject', '(no subject)')} — "
                f"{headers.get('From', '?')} ({headers.get('Date', '')[:16]})"
            )
        return "\n".join(lines)
    except Exception as exc:
        return f"Gmail unavailable: {exc}"


def send(to: str, subject: str, body: str) -> str:
    try:
        service = _service()
        message = MIMEText(body)
        message["to"] = to
        message["subject"] = subject
        raw = base64.urlsafe_b64encode(message.as_bytes()).decode("ascii")
        service.users().messages().send(userId="me", body={"raw": raw}).execute()
        return f"Email sent to {to}."
    except Exception as exc:
        return f"Could not send email: {exc}"
