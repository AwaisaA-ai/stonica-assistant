"""Trusted contacts for unattended messaging.

A contact in this list can be messaged without the HUD confirmation. Trust is
only granted after the user types the confirmation password, which is stored
as a salted PBKDF2 hash — never in plaintext, and never written to a log.

If the password is missing or wrong, nothing is trusted and `send_message`
keeps asking for confirmation on every single send.
"""

from __future__ import annotations

import base64
import contextlib
import hashlib
import json
import os
import re
import threading
import time
from pathlib import Path

_FILE = Path(__file__).resolve().parent.parent / "config" / "trusted_contacts.json"
_ITERATIONS = 200_000
_lock = threading.RLock()

# Auto-reply defaults. A trusted contact is answered automatically unless the
# user turned it off for that contact, or globally. These are only defaults;
# the file can carry an "autoreply" object.
_AUTOREPLY_DEFAULTS = {"enabled": True, "cooldown": 10.0, "max_per_hour": 40}


def _read() -> dict:
    try:
        data = json.loads(_FILE.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _write(data: dict) -> None:
    _FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = _FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, _FILE)


def _norm(value) -> str:
    return re.sub(r"\s+", " ", str(value or "").strip().lower())


def _digits(value) -> str:
    return re.sub(r"\D", "", str(value or ""))


def _platform(value) -> str:
    text = _norm(value)
    if text in ("wa", "whatsapp", "whatsapp desktop", "whatsapp web", "whatsapp business"):
        return "whatsapp"
    return text or "whatsapp"


# ── confirmation password ────────────────────────────────────────────────

def has_password() -> bool:
    pin = _read().get("pin") or {}
    return bool(pin.get("salt") and pin.get("hash"))


def set_password(new_password: str, current_password: str = "") -> tuple[bool, str]:
    """Create or change the confirmation password. Returns (ok, message)."""
    new = str(new_password or "").strip()
    if len(new) < 4:
        return False, "Password kam az kam 4 characters ka hona chahiye."
    data = _read()
    if data.get("pin"):
        if not verify_password(current_password):
            return False, "Purana password ghalat hai — password change nahi hua."
    salt = base64.b64encode(os.urandom(16)).decode("ascii")
    digest = hashlib.pbkdf2_hmac(
        "sha256", new.encode("utf-8"), base64.b64decode(salt), _ITERATIONS
    )
    data["pin"] = {
        "salt": salt,
        "hash": base64.b64encode(digest).decode("ascii"),
        "iterations": _ITERATIONS,
        "set_at": int(time.time()),
    }
    with _lock:
        _write(data)
    return True, "Confirmation password set."


def verify_password(password: str) -> bool:
    pin = _read().get("pin") or {}
    if not pin.get("salt") or not pin.get("hash"):
        return False
    try:
        digest = hashlib.pbkdf2_hmac(
            "sha256",
            str(password or "").encode("utf-8"),
            base64.b64decode(pin["salt"]),
            int(pin.get("iterations", _ITERATIONS)),
        )
        return base64.b64encode(digest).decode("ascii") == pin["hash"]
    except Exception:
        return False


# ── trusted contacts ─────────────────────────────────────────────────────

def list_trusted(platform: str = "") -> list[dict]:
    rows = [c for c in (_read().get("contacts") or []) if isinstance(c, dict)]
    if platform:
        want = _platform(platform)
        rows = [c for c in rows if _platform(c.get("platform")) == want]
    return rows


def is_trusted(receiver: str, platform: str = "whatsapp") -> bool:
    """True when this exact contact was trusted for this platform."""
    name = _norm(receiver)
    if not name:
        return False
    number = _digits(receiver)
    key = number[-10:] if len(number) > 10 else number
    for row in list_trusted(_platform(platform)):
        if _norm(row.get("receiver")) == name:
            return True
        row_number = _digits(row.get("number") or "")
        row_key = row_number[-10:] if len(row_number) > 10 else row_number
        if key and row_key and len(key) >= 7 and key == row_key:
            return True
    return False


def add(receiver: str, platform: str = "whatsapp", note: str = "", number: str = "") -> dict | None:
    name = str(receiver or "").strip()
    if not name:
        return None
    entry = {
        "receiver": name,
        "platform": _platform(platform),
        "number": _digits(number),
        "note": str(note or "").strip(),
        "added_at": int(time.time()),
        "autoreply": True,
    }
    with _lock:
        data = _read()
        rows = [c for c in (data.get("contacts") or []) if isinstance(c, dict)]
        previous = next(
            (
                c
                for c in rows
                if _platform(c.get("platform")) == entry["platform"]
                and _norm(c.get("receiver")) == _norm(name)
            ),
            None,
        )
        if previous is not None and previous.get("autoreply") is False:
            # Re-trusting must not silently switch an auto-reply back on.
            entry["autoreply"] = False
        rows = [
            c
            for c in rows
            if not (
                _platform(c.get("platform")) == entry["platform"]
                and _norm(c.get("receiver")) == _norm(name)
            )
        ]
        rows.append(entry)
        data["contacts"] = rows
        _write(data)
    return entry


def remove(receiver: str, platform: str = "") -> bool:
    name = _norm(receiver)
    if not name:
        return False
    want = _platform(platform) if platform else ""
    with _lock:
        data = _read()
        rows = [c for c in (data.get("contacts") or []) if isinstance(c, dict)]
        kept: list[dict] = []
        removed = 0
        for contact in rows:
            same = _norm(contact.get("receiver")) == name
            if want and _platform(contact.get("platform")) != want:
                same = False
            if same:
                removed += 1
            else:
                kept.append(contact)
        if removed:
            data["contacts"] = kept
            _write(data)
    return removed > 0


# -- auto-reply -------------------------------------------------------------

def match_trusted(*candidates, platform: str = "") -> dict | None:
    """Find the trusted row behind one of these values.

    Incoming WhatsApp events carry a saved chat name, a pushname, and a chat id
    (`92300...@c.us` or `...@lid`), while the trusted row stores the name the
    user typed and optionally a number. Match either the name or the last 10
    digits of the number.
    """
    wanted: list[str] = []
    for value in candidates:
        text = str(value or "").strip()
        if not text:
            continue
        wanted.append(text)
        digits = _digits(text)
        if len(digits) >= 7:
            wanted.append(digits)
    if not wanted:
        return None
    rows = list_trusted(_platform(platform) if platform else "")
    for row in rows:
        name = _norm(row.get("receiver"))
        row_digits = _digits(row.get("number") or "")
        row_key = row_digits[-10:] if len(row_digits) > 10 else row_digits
        for value in wanted:
            if name and _norm(value) == name:
                return row
            digits = _digits(value)
            key = digits[-10:] if len(digits) > 10 else digits
            if (
                key
                and row_key
                and len(key) >= 7
                and len(row_key) >= 7
                and key == row_key
            ):
                return row
    return None


def autoreply_settings() -> dict:
    data = _read().get("autoreply")
    if not isinstance(data, dict):
        data = {}
    out = dict(_AUTOREPLY_DEFAULTS)
    if "enabled" in data:
        out["enabled"] = bool(data.get("enabled"))
    with contextlib.suppress(Exception):
        out["cooldown"] = max(0.0, float(data.get("cooldown", out["cooldown"])))
    with contextlib.suppress(Exception):
        out["max_per_hour"] = max(1, int(data.get("max_per_hour", out["max_per_hour"])))
    return out


def set_autoreply(enabled: bool) -> dict:
    """Turn auto-reply for trusted contacts on or off globally."""
    with _lock:
        data = _read()
        cfg = data.get("autoreply")
        if not isinstance(cfg, dict):
            cfg = {}
        cfg["enabled"] = bool(enabled)
        data["autoreply"] = cfg
        _write(data)
    return autoreply_settings()


def set_contact_autoreply(receiver: str, enabled: bool) -> bool:
    """Turn auto-reply on/off for one trusted contact. False when not found."""
    name = _norm(receiver)
    if not name:
        return False
    changed = False
    with _lock:
        data = _read()
        rows = [c for c in (data.get("contacts") or []) if isinstance(c, dict)]
        for row in rows:
            if _norm(row.get("receiver")) == name:
                row["autoreply"] = bool(enabled)
                changed = True
        if changed:
            data["contacts"] = rows
            _write(data)
    return changed


def autoreply_allowed(*candidates, platform: str = "whatsapp") -> dict | None:
    """The trusted row when this sender may get an automatic reply, else None."""
    if not autoreply_settings().get("enabled"):
        return None
    row = match_trusted(*candidates, platform=platform)
    if row is None:
        return None
    if row.get("autoreply") is False:
        return None
    return row
