"""
Send a message through WhatsApp or Telegram.

Desktop apps are driven by keyboard and clipboard: open the app, search the
contact, paste, Enter. WhatsApp's `wa.me` link is the fallback when the desktop
app is not installed — it opens the chat with the text ready, and the user
presses send, which is honest about what actually happened.
"""

from __future__ import annotations

import contextlib
import platform
import time
import webbrowser
from urllib.parse import quote_plus

from core import confirm as _confirm
from core import trust_store

_SYSTEM = platform.system()


def _gui():
    import pyautogui

    pyautogui.FAILSAFE = False
    pyautogui.PAUSE = 0.06
    return pyautogui


def _paste(text: str) -> None:
    gui = _gui()
    try:
        import pyperclip

        pyperclip.copy(text)
        gui.hotkey("ctrl", "v")
    except Exception:
        gui.write(text, interval=0.01)


def _focus(title_word: str) -> bool:
    try:
        import pygetwindow as gw

        for window in gw.getAllWindows():
            if title_word.lower() in (window.title or "").lower():
                with contextlib.suppress(Exception):
                    window.activate()
                    time.sleep(0.4)
                return True
    except Exception:
        pass
    return False


def _open_app(name: str) -> bool:
    try:
        import subprocess

        if _SYSTEM == "Windows":
            import os

            os.startfile(name)  # type: ignore[attr-defined]
        elif _SYSTEM == "Darwin":
            subprocess.Popen(["open", "-a", name])
        else:
            subprocess.Popen([name.lower()])
        time.sleep(2.2)
        return True
    except Exception:
        return False


def _contact_suggestions(receiver: str) -> str:
    """Names that look like the requested contact, for an honest failure."""
    try:
        from core import whatsapp_bridge

        rows = whatsapp_bridge.contacts(receiver, 8)
        if not rows:
            first = str(receiver or "").split(" ")[0]
            rows = whatsapp_bridge.contacts(first, 8)
        labels = []
        for row in rows[:6]:
            name = str(row.get("name") or row.get("pushname") or "").strip()
            if not name:
                continue
            number = str(row.get("number") or "").strip()
            labels.append(f"{name} (+{number})" if number and not row.get("lid") else name)
        if labels:
            return " Milte-julte contacts: " + "; ".join(labels) + ". Sahi naam batao."
    except Exception:
        pass
    return ""


def _send_whatsapp(receiver: str, message: str) -> str:
    bridge_error = ""
    used_bridge = False
    try:
        from core import whatsapp_bridge

        if whatsapp_bridge.is_enabled():
            used_bridge = True
            result = whatsapp_bridge.send_message(receiver, message)
            if result.get("ok"):
                return f"Sent the WhatsApp message to {result.get('to') or receiver}."
            bridge_error = str(result.get("error") or "unknown error").strip()
    except Exception as exc:
        bridge_error = str(exc)

    # The linked sidecar is the source of truth. Never pretend a browser tab or
    # GUI automation sent something, and never open WhatsApp Desktop/Web behind
    # the user's back when the MCP bridge is enabled.
    if used_bridge:
        return (
            f"WhatsApp bridge se message nahi gaya: {bridge_error}. "
            "Kuch send nahi hua." + _contact_suggestions(receiver)
        )

    if not _focus("whatsapp"):
        if not _open_app("WhatsApp"):
            url = f"https://wa.me/?text={quote_plus(message)}"
            webbrowser.open(url)
            extra = f" (WhatsApp Web bridge said: {bridge_error})" if bridge_error else ""
            return (
                "WhatsApp Desktop is not available, so I opened WhatsApp Web "
                f"with the message ready — press send there.{extra}"
            )
    gui = _gui()
    gui.hotkey("ctrl", "f")
    time.sleep(0.2)
    gui.write(receiver, interval=0.03)
    time.sleep(0.9)
    gui.press("enter")
    time.sleep(0.5)
    _paste(message)
    time.sleep(0.2)
    gui.press("enter")
    return f"Sent the WhatsApp message to {receiver}."


def _send_telegram(receiver: str, message: str) -> str:
    if not _focus("telegram"):
        if not _open_app("Telegram"):
            return "Telegram Desktop is not installed, so I could not send that."
    gui = _gui()
    gui.hotkey("ctrl", "f")
    time.sleep(0.2)
    gui.write(receiver, interval=0.03)
    time.sleep(0.9)
    gui.press("enter")
    time.sleep(0.5)
    _paste(message)
    gui.press("enter")
    return f"Sent the Telegram message to {receiver}."


def _dispatch(platform_name: str, receiver: str, text: str, player) -> str:
    if "whatsapp" in platform_name or platform_name == "wa":
        result = _send_whatsapp(receiver, text)
    elif "telegram" in platform_name:
        result = _send_telegram(receiver, text)
    elif "email" in platform_name or "gmail" in platform_name:
        return "Use the gmail tool for email."
    else:
        return f"I do not have a sending path for '{platform_name}'."

    if player is not None:
        with contextlib.suppress(Exception):
            player.write_log(f"SYS: {result}")
    return result


def send_message(
    parameters: dict,
    player=None,
    session_memory=None,
    *,
    _trusted: bool = False,
) -> str:
    """Send a message. Sending is gated behind the on-screen confirmation.

    Two ways to skip the gate:
      * `_trusted` — a Python-only flag for internal callers whose recipient
        was already approved (an accepted CRM draft, for example). It is not
        part of the tool schema, so the model cannot set it.
      * a contact the user explicitly trusted (see `trusted_contact`), which
        required the confirmation password. Untrusted contacts keep asking
        every single time.
    """
    receiver = str(parameters.get("receiver") or "").strip()
    text = str(parameters.get("message_text") or parameters.get("message") or "").strip()
    platform_name = str(parameters.get("platform") or "WhatsApp").strip().lower()
    if not receiver or not text:
        return "I need a recipient and a message."

    run = lambda: _dispatch(platform_name, receiver, text, player)
    if _trusted or trust_store.is_trusted(receiver, platform_name):
        if not _trusted and player is not None:
            with contextlib.suppress(Exception):
                player.write_log(
                    f"SYS: trusted contact — sending to {receiver} without confirmation"
                )
        try:
            return run()
        except Exception as exc:
            return f"Sending failed: {exc}"

    return _confirm.request(
        "send_message",
        f"Message {receiver} on {platform_name.title()}?",
        f"Stonica is about to send this to {receiver} ({platform_name.title()}):\n\n{text}",
        run,
    )


TOOL = {
    "name": "send_message",
    "description": (
        "Sends a text message through WhatsApp or Telegram. Give the contact "
        "name exactly as it appears in the app. To send anything you MUST call "
        "this tool - never narrate it. The result is either CONFIRMATION_PENDING "
        "(a CONFIRM / CANCEL banner is now on screen) or a 'Sent ...' sentence. "
        "Do not say 'request bhej di', 'confirmation bheji' or 'message sent' "
        "unless this tool returned exactly that - if you did not call it, "
        "nothing is waiting. If the user trusted this contact via the "
        "trusted_contact tool, the confirmation is skipped automatically."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "receiver": {"type": "STRING", "description": "Contact name."},
            "message_text": {"type": "STRING", "description": "The message to send."},
            "platform": {"type": "STRING", "description": "WhatsApp or Telegram."},
        },
        "required": ["receiver", "message_text", "platform"],
    },
    "handler": send_message,
}
