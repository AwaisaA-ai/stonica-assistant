"""WhatsApp address book — read from the linked account, not a local file.

`list` (optionally with a query), `saved`, `search` and `check` are read-only
and go through the sidecar, so they see the real chats and named contacts of
the linked account. `export` writes the same list to a text file on the
Desktop. `save` is the only write to WhatsApp and stays behind the HUD gate.
"""

from __future__ import annotations

import contextlib
from pathlib import Path

from core import confirm as _confirm
from core import whatsapp_bridge as _wa


def _log(player, message: str) -> None:
    print(f"[WAContact] {message}")
    if player is None:
        return
    with contextlib.suppress(Exception):
        player.write_log(f"[WAContact] {message}")


def _offline_hint(exc: Exception) -> str:
    return (
        f"WhatsApp contacts read nahi ho paye: {exc}. "
        "Stonica chalayein aur WhatsApp ko QR se link karein, phir dobara poochein."
    )


def _not_linked(state: str) -> str:
    if state == "qr":
        return (
            "WhatsApp abhi linked nahi hai (QR scan pending). "
            "Stonica mein WhatsApp QR scan karein, phir contact list poochhein."
        )
    if state in ("off", "error", "disconnected", ""):
        return (
            f"WhatsApp bridge ready nahi hai (state: {state or 'off'}). "
            "Stonica chalayein taake sidecar boot ho."
        )
    return f"WhatsApp abhi ready nahi hai (state: {state})."


def _ensure_ready() -> str | None:
    state = _wa.state()
    if state in ("ready", "mock"):
        return None
    return _not_linked(state)


def _name(row: dict) -> str:
    return str(row.get("name") or row.get("pushname") or "").strip() or "?"


def _label(row: dict) -> str:
    name = _name(row)
    number = str(row.get("number") or "").strip()
    if row.get("lid"):
        return f"{name} — WhatsApp ID: {number}" if number else name
    suffix = " (saved)" if row.get("saved") else ""
    return f"{name} — +{number}{suffix}" if number else f"{name}{suffix}"


def _head(total: int, saved: int, query: str, matches: int, saved_only: bool, all_total: int) -> str:
    noun = "contact" if total == 1 else "contacts"
    verb = "hai" if total == 1 else "hain"
    if saved_only and total == 0:
        return (
            "WhatsApp Web saved-contacts ka flag nahi de raha (address-book sync "
            f"is session mein 0). Total named contacts: {all_total}. "
            "Total nikalne ke liye bolo 'total contacts kitne hain'."
        )
    if saved_only:
        head = f"WhatsApp me {total} saved {noun} {verb}"
    else:
        head = f"WhatsApp me total {total} {noun} {verb}"
        if saved:
            head += f" (saved: {saved})"
    if query:
        head += f" — '{query}' se {matches} match"
    return head + "."


def _fmt(
    rows: list[dict],
    total: int,
    saved: int,
    query: str,
    saved_only: bool = False,
    matches: int | None = None,
    all_total: int | None = None,
) -> str:
    head = _head(
        total,
        saved,
        query,
        matches if matches is not None else len(rows),
        saved_only,
        all_total if all_total is not None else total,
    )
    if not rows:
        return head if saved_only and total == 0 else head + " Koi contact nahi mila."
    body = "\n".join(_label(r) for r in rows)
    if total > len(rows):
        body += f"\n... (pehle {len(rows)} dikhaye, poore {total} hain)"
    return head + "\n" + body


def _read_page(query: str, limit: int, saved_only: bool = False) -> dict:
    return _wa.contacts_page(query, limit, saved_only=saved_only)


def _export_target(params: dict) -> Path:
    raw = str(params.get("path") or params.get("filename") or "").strip()
    if raw:
        target = Path(raw).expanduser()
        if not target.is_absolute():
            target = Path.home() / "Desktop" / target.name
    else:
        target = Path.home() / "Desktop" / "WhatsApp_Contacts.txt"
    target.parent.mkdir(parents=True, exist_ok=True)
    return target


def whatsapp_contact(parameters: dict, player=None, session_memory=None) -> str:
    params = parameters or {}
    action = str(params.get("action") or "list").strip().lower()
    query = str(params.get("query") or params.get("name") or "").strip()
    number = str(params.get("number") or "").strip()
    saved_only = action in ("saved", "saved_contacts")

    if action in ("list", "all", "count", "saved", "saved_contacts"):
        not_ready = _ensure_ready()
        if not_ready:
            return not_ready
        try:
            page = _read_page(query, 50, saved_only=saved_only)
        except _wa.BridgeUnavailable as exc:
            return _offline_hint(exc)
        rows = list(page.get("contacts") or [])
        total = int(page.get("total") or len(rows))
        saved = int(page.get("saved") or 0)
        matches = page.get("matches")
        all_total = page.get("all")
        return _fmt(
            rows,
            total,
            saved,
            query,
            saved_only=saved_only,
            matches=int(matches) if matches is not None else None,
            all_total=int(all_total) if all_total is not None else None,
        )

    if action == "export":
        not_ready = _ensure_ready()
        if not_ready:
            return not_ready
        try:
            page = _read_page(query, 5000, saved_only=saved_only)
        except _wa.BridgeUnavailable as exc:
            return _offline_hint(exc)
        rows = list(page.get("contacts") or [])
        total = int(page.get("total") or len(rows))
        matches = int(page.get("matches") or len(rows))
        if not rows:
            return f"WhatsApp me '{query}' se koi contact nahi mila — file nahi banayi." if query else "WhatsApp me koi contact nahi mila — file nahi banayi."
        target = _export_target(params)
        if query:
            title = f"WhatsApp contacts — {matches} match for '{query}'"
        else:
            title = f"WhatsApp contacts — {matches} people"
        lines = [title, "=" * max(10, len(title)), ""]
        for row in rows:
            name = _name(row)
            num = str(row.get("number") or "").strip()
            if row.get("lid"):
                lines.append(f"{name}\tWhatsApp ID: {num}")
            else:
                lines.append(f"{name}\t+{num}")
        target.write_text("\n".join(lines) + "\n", encoding="utf-8")
        _log(player, f"exported {len(rows)} contacts to {target}")
        return f"Saved {len(rows)} contacts to {target}."

    if action == "search":
        if not query:
            return "Kis naam ya number ko search karna hai?"
        not_ready = _ensure_ready()
        if not_ready:
            return not_ready
        try:
            page = _read_page(query, 50)
        except _wa.BridgeUnavailable as exc:
            return _offline_hint(exc)
        rows = list(page.get("contacts") or [])
        total = int(page.get("total") or len(rows))
        saved = int(page.get("saved") or 0)
        matches = int(page.get("matches") or len(rows))
        if not rows:
            return f"WhatsApp me '{query}' se koi contact nahi mila."
        return _fmt(rows, total, saved, query, matches=matches)

    if action == "check":
        target = number or query
        if not target:
            return "Number ya naam do jo check karna hai."
        not_ready = _ensure_ready()
        if not_ready:
            return not_ready
        try:
            found = _wa.find_contact(target)
        except _wa.BridgeUnavailable as exc:
            return _offline_hint(exc)
        if not found.get("found"):
            return f"WhatsApp me '{target}' nahi mila."
        saved_txt = "saved contact" if found.get("saved") else "chat/unsaved"
        return (
            f"WhatsApp me mila: {found.get('name') or '?'} "
            f"(+{found.get('number') or '?'}) — {saved_txt}."
        )

    if action == "save":
        name = str(params.get("name") or "").strip()
        if not number or not name:
            return "Save ke liye 'number' aur 'name' dono chahiye (country code ke saath)."
        if len(_wa.digits(number)) < 7:
            return "Number invalid hai — country code ke saath poora number do."
        not_ready = _ensure_ready()
        if not_ready:
            return not_ready
        try:
            existing = _wa.find_contact(number)
        except _wa.BridgeUnavailable as exc:
            return _offline_hint(exc)
        if existing.get("found") and existing.get("saved"):
            return (
                f"Ye number pehle se saved hai: {existing.get('name')} "
                f"(+{existing.get('number')}). Kuch nahi badla."
            )

        phone = _wa.digits(number)
        detail = (
            f"Stonica is about to SAVE this WhatsApp contact:\n"
            f"Name: {name}\nNumber: +{phone}\n\n"
            "This writes to your WhatsApp address book."
        )

        def run() -> str:
            try:
                _wa.save_contact(phone, name, str(params.get("last_name") or ""))
            except _wa.BridgeUnavailable as exc:
                _log(player, f"save failed: {exc}")
                return f"Contact save nahi hua: {exc}"
            _log(player, f"saved {name} +{phone}")
            return f"Contact saved: {name} (+{phone})."

        return _confirm.request(
            "whatsapp_save_contact",
            f"Save contact {name}?",
            detail,
            run,
        )

    return "Unknown action. Valid: list, saved, search, check, export, save."


TOOL = {
    "name": "whatsapp_contact",
    "description": (
        "WhatsApp contacts of the linked account. Use action=list (no query) to "
        "answer 'WhatsApp me kitne contacts hain' / 'poori contact list dikhao' — "
        "it returns the real total (named chats + named contacts) and the first "
        "50. Use action=saved for 'saved contacts kitne hain'. list with a query "
        "or search filters by name/number; check verifies one number/name. "
        "action=export writes the matching contacts (name + number) to a text "
        "file on the Desktop — use it whenever the user asks to save the contact "
        "list in a file, never transcribe contacts by hand. save adds a contact "
        "and ALWAYS needs the user to press CONFIRM on the HUD. "
        "list/saved/search/check/export are read-only. Do NOT use this to send."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {
                "type": "STRING",
                "enum": ["list", "saved", "search", "check", "export", "save"],
                "description": "list = all contacts + total count; saved = address-book only; search/check are lookups; export = write a text file; save writes to WhatsApp",
            },
            "number": {
                "type": "STRING",
                "description": "Phone number with country code (for check/save)",
            },
            "name": {
                "type": "STRING",
                "description": "Contact name to save (or a name to look up)",
            },
            "query": {
                "type": "STRING",
                "description": "Free-text filter for action=list, search or export (e.g. 'Awais')",
            },
            "filename": {
                "type": "STRING",
                "description": "For export: file name or full path (default Desktop/WhatsApp_Contacts.txt)",
            },
            "path": {
                "type": "STRING",
                "description": "For export: destination folder or full path",
            },
            "last_name": {
                "type": "STRING",
                "description": "Optional last name when saving",
            },
        },
        "required": ["action"],
    },
    "handler": whatsapp_contact,
}
