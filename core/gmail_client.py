"""
Gmail over the Google API, with OAuth.

Credentials live in config/gmail_credentials.json; the token is cached in
config/gmail_token.json. Both are git-ignored. Every function returns a plain
string or a short error so the model can read the result; missing or broken
credentials are reported as a setup instruction, never as a stack trace.
"""

from __future__ import annotations

import base64
import json
from email.mime.text import MIMEText
from pathlib import Path

_CONFIG_DIR = Path(__file__).resolve().parent.parent / "config"
_CREDS = _CONFIG_DIR / "gmail_credentials.json"
_TOKEN = _CONFIG_DIR / "gmail_token.json"
# gmail.modify covers reading mail and label changes (mark as read); gmail.send
# covers sending and replies. Keep these in sync with the setup guide and
# GMAIL_SETUP.md.
_SCOPES = [
    "https://www.googleapis.com/auth/gmail.modify",
    "https://www.googleapis.com/auth/gmail.send",
]
_AUTH_TIMEOUT_SECONDS = 180


def inspect_credentials() -> tuple[bool, str]:
    """Return (usable, problem) for config/gmail_credentials.json.

    ``problem`` is "", "missing", "not_a_file", "unreadable", "not_desktop" or
    "invalid". A folder or a corrupt JSON file must not count as configured:
    reading it later would fail with a bare PermissionError or JSONDecodeError.
    """
    if not _CREDS.exists():
        return False, "missing"
    if not _CREDS.is_file():
        return False, "not_a_file"
    try:
        data = json.loads(_CREDS.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False, "unreadable"
    if not isinstance(data, dict):
        return False, "invalid"
    if "web" in data and "installed" not in data:
        return False, "not_desktop"
    client = data.get("installed")
    if not isinstance(client, dict):
        return False, "invalid"
    if not client.get("client_id") or not client.get("client_secret"):
        return False, "invalid"
    return True, ""


_CREDENTIAL_MESSAGES = {
    "missing": (
        "Gmail credentials are missing. Save the OAuth Desktop app client JSON "
        "as config/gmail_credentials.json."
    ),
    "not_a_file": (
        "config/gmail_credentials.json is a folder, not a file. Delete the "
        "folder, then save the downloaded OAuth client JSON with that exact name."
    ),
    "unreadable": (
        "config/gmail_credentials.json could not be read as JSON. Delete it and "
        "save the downloaded OAuth Desktop app client JSON again."
    ),
    "not_desktop": (
        "config/gmail_credentials.json is a Web application OAuth client. "
        "Create an OAuth client ID of type Desktop app and save that JSON instead."
    ),
    "invalid": (
        "config/gmail_credentials.json is not a valid OAuth Desktop app client "
        "file. Download it again from Google Cloud Console."
    ),
}


def credentials_error() -> str:
    """Human-readable reason the credentials file cannot be used, or ''."""
    ok, problem = inspect_credentials()
    if ok:
        return ""
    return _CREDENTIAL_MESSAGES.get(problem, _CREDENTIAL_MESSAGES["invalid"])


def has_credentials() -> bool:
    return inspect_credentials()[0]


def is_configured() -> bool:
    return has_credentials()


def has_token() -> bool:
    return _TOKEN.is_file()


def _save_token(creds) -> None:
    _CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    _TOKEN.write_text(creds.to_json(), encoding="utf-8")


def _service():
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials
    from googleapiclient.discovery import build

    ok, _problem = inspect_credentials()
    if not ok:
        raise RuntimeError(credentials_error())

    creds = None
    if has_token():
        try:
            # Load the token with the scopes it was issued for, so a token
            # minted before the scopes were fixed (or for another app) can be
            # detected and replaced instead of failing every API call.
            creds = Credentials.from_authorized_user_file(str(_TOKEN))
        except Exception:
            creds = None
        if creds is not None:
            granted = set(getattr(creds, "scopes", None) or [])
            if granted and not set(_SCOPES).issubset(granted):
                creds = None
        if creds is not None and creds.expired and creds.refresh_token:
            try:
                creds.refresh(Request())
                _save_token(creds)
            except Exception:
                # Refresh token revoked or expired: fall back to a fresh
                # browser sign-in instead of failing every Gmail request.
                creds = None

    if not creds or not creds.valid:
        from google_auth_oauthlib.flow import InstalledAppFlow

        flow = InstalledAppFlow.from_client_secrets_file(str(_CREDS), _SCOPES)
        try:
            creds = flow.run_local_server(
                port=0, timeout_seconds=_AUTH_TIMEOUT_SECONDS
            )
        except Exception as exc:
            raise RuntimeError(
                "Google sign-in was not completed "
                f"({type(exc).__name__}: {exc}). Ask again and approve access "
                "in the browser window."
            ) from exc
        _save_token(creds)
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
                f"• [{message['id']}] {headers.get('Subject', '(no subject)')} — "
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
