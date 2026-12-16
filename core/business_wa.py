"""
Business-layer WhatsApp client.

A thin alias over core/whatsapp_bridge.py so the business actions and any future
sidecar work share one transport. `WAError` keeps the old call sites readable.
"""

from __future__ import annotations

from core import whatsapp_bridge


class WAError(RuntimeError):
    """A bridge call failed (unreachable, unauthorised, or returned an error)."""


def enabled() -> bool:
    return whatsapp_bridge.is_enabled()


def base_url() -> str:
    return whatsapp_bridge.base_url()


def state() -> str:
    return whatsapp_bridge.state()


def send(chat: str, text: str) -> dict:
    result = whatsapp_bridge.send_message(chat, text)
    if not result.get("ok"):
        raise WAError(result.get("error") or "send failed")
    return result


def messages(limit: int = 30) -> list[dict]:
    return whatsapp_bridge.recent_messages(limit=limit)
