"""
The HTTP bridge to the WhatsApp sidecar.

The sidecar owns the linked WhatsApp session; this module only talks to its
local webhook. Every call degrades cleanly when the sidecar is not running, so
the rest of the assistant keeps working.

Settings come from config/mcp_servers.json: the sidecar is the `whatsapp`
entry under `servers`, and the shared secret is the webhook token.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path

import requests

_CONFIG = Path(__file__).resolve().parent.parent / "config" / "mcp_servers.json"
_DEFAULT_PORT = 8771


def _settings() -> dict:
    try:
        data = json.loads(_CONFIG.read_text(encoding="utf-8"))
    except Exception:
        data = {}
    if not isinstance(data, dict):
        data = {}
    server = ((data.get("servers") or {}).get("whatsapp") or {})
    webhook = data.get("webhook") or {}
    legacy = data.get("whatsapp") or {}
    port = os.environ.get("WA_SIDECAR_PORT") or _DEFAULT_PORT
    return {
        "enabled": bool(server.get("enabled", legacy.get("enabled", False))),
        "url": str(legacy.get("url") or f"http://127.0.0.1:{port}"),
        "token": str(legacy.get("token") or webhook.get("token") or ""),
    }


def base_url() -> str:
    return str(_settings().get("url") or f"http://127.0.0.1:{_DEFAULT_PORT}").rstrip("/")


def token() -> str:
    return str(_settings().get("token") or "")


def _headers() -> dict:
    return {"Authorization": f"Bearer {token()}", "X-Stonica-Token": token()} if token() else {}


def is_enabled() -> bool:
    return bool(_settings().get("enabled"))


def state() -> str:
    try:
        response = requests.get(f"{base_url()}/health", headers=_headers(), timeout=4)
        return str(response.json().get("state") or "unknown")
    except Exception:
        return "off"


def send_message(chat: str, text: str) -> dict:
    if not chat or not text:
        return {"ok": False, "error": "a chat and a message are both required"}
    try:
        response = requests.post(
            f"{base_url()}/send",
            json={"chat": chat, "message": text},
            headers=_headers(),
            timeout=60,
        )
        data = response.json() if response.content else {}
        if not isinstance(data, dict):
            data = {}
        if not response.ok and not data.get("error"):
            data["error"] = f"bridge answered HTTP {response.status_code}"
        return {"ok": bool(response.ok), **data}
    except Exception as exc:
        return {"ok": False, "error": f"WhatsApp sidecar unreachable: {exc}"}


def recent_messages(limit: int = 30) -> list[dict]:
    try:
        response = requests.get(
            f"{base_url()}/recent",
            params={"limit": limit},
            headers=_headers(),
            timeout=20,
        )
        data = response.json()
        if isinstance(data, list):
            return data
        if isinstance(data, dict):
            messages = data.get("messages")
            return list(messages) if isinstance(messages, list) else []
        return []
    except Exception:
        return []


class BridgeUnavailable(RuntimeError):
    """Sidecar is down, not linked, or returned an error."""


def digits(value) -> str:
    """Phone digits only, for comparing unlike number formats."""
    return re.sub(r"\D", "", str(value or ""))


def api(
    path: str,
    params: dict | None = None,
    payload: dict | None = None,
    timeout: float = 8.0,
) -> dict:
    """Call an authenticated sidecar endpoint. Raises BridgeUnavailable."""
    if not token():
        raise BridgeUnavailable("bridge token missing (config/mcp_servers.json)")
    method = "POST" if payload is not None else "GET"
    try:
        response = requests.request(
            method,
            base_url() + path,
            params=params,
            json=payload,
            headers=_headers(),
            timeout=timeout,
        )
    except Exception as exc:
        raise BridgeUnavailable(f"{path}: {exc}") from exc
    data: dict = {}
    if response.content:
        try:
            data = response.json()
        except Exception:
            data = {}
    if not isinstance(data, dict):
        data = {}
    if not response.ok:
        detail = str(data.get("error") or "").strip()
        raise BridgeUnavailable(
            f"{path}: HTTP {response.status_code}" + (f" {detail}" if detail else "")
        )
    return data


def contacts_page(query: str = "", limit: int = 50, saved_only: bool = False) -> dict:
    """Read the linked account's contacts: {contacts, total, matches, saved, all}."""
    q = str(query or "").strip()
    params: dict = {"q": q or None, "limit": max(1, min(int(limit), 5000))}
    if saved_only:
        params["saved"] = 1
    return api("/contacts", params)


def contacts(query: str = "", limit: int = 15) -> list[dict]:
    """Read-only contact lookup through the sidecar."""
    return list(contacts_page(query, limit).get("contacts") or [])


def find_contact(receiver: str) -> dict:
    """Best-effort check whether a name/number exists in WhatsApp.

    Returns a dict with `found` (True/False), plus name/number/saved when found.
    Raises BridgeUnavailable when the lookup could not be completed — callers
    must then treat the recipient as UNVERIFIED, not as "not found".
    """
    raw = str(receiver or "").strip()
    needle = digits(raw)
    query = needle if len(needle) >= 7 else raw
    if not query:
        return {"found": False}

    rows = contacts(query, 20)
    for contact in rows:
        name = str(contact.get("name") or contact.get("pushname") or "").strip()
        number = digits(contact.get("number"))
        if contact.get("lid") and not number.isdigit():
            continue
        if raw and name.lower() == raw.lower():
            return {
                "found": True,
                "name": name,
                "number": number,
                "saved": bool(contact.get("saved")),
                "matched": "name",
            }
        if needle and number:
            if number == needle:
                exact = True
            elif len(needle) >= 10 and len(number) >= 10:
                exact = number[-10:] == needle[-10:]
            else:
                exact = False
            if exact:
                return {
                    "found": True,
                    "name": name,
                    "number": number,
                    "saved": bool(contact.get("saved")),
                    "matched": "number",
                }
    return {"found": False}


def save_contact(number: str, name: str, last_name: str = "") -> dict:
    """Explicitly save a contact. Only called behind the HUD confirmation gate."""
    phone = digits(number)
    first = str(name or "").strip()
    if len(phone) < 7:
        raise BridgeUnavailable("valid phone number with country code required")
    if not first:
        raise BridgeUnavailable("contact name required")
    return api(
        "/contact/save",
        payload={"number": phone, "first_name": first, "last_name": last_name},
        timeout=25.0,
    )
