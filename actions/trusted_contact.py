"""Trusted contacts — message someone without a HUD confirmation each time.

The list is unlocked with ONE confirmation password. The user says "ye mera
dost hai, bar bar confirmation na lo", Stonica asks for the password, and only
the right password marks that contact as trusted. A wrong or missing password
changes nothing, so every send keeps asking for confirmation.

The password is compared against a PBKDF2 hash and is never stored or logged.
"""

from __future__ import annotations

import contextlib

from core import trust_store


def _log(player, message: str) -> None:
    print(f"[Trust] {message}")
    if player is not None:
        with contextlib.suppress(Exception):
            player.write_log(f"Trust: {message}")


def _fmt(rows: list[dict]) -> str:
    auto = trust_store.autoreply_settings()
    global_state = "ON" if auto.get("enabled") else "OFF"
    if not rows:
        return (
            f"Auto-reply (trusted contacts): {global_state}.\n"
            "Abhi koi trusted contact nahi hai — har message par confirmation poochunga. "
            "Kisi ko trust karne ke liye bolo: 'ye mera dost hai, bar bar confirmation na lo'."
        )
    lines = []
    for row in rows:
        label = str(row.get("receiver") or "?")
        extra = []
        if row.get("number"):
            extra.append("+" + str(row["number"]))
        if row.get("platform"):
            extra.append(str(row["platform"]))
        if row.get("note"):
            extra.append(str(row["note"]))
        extra.append("auto-reply ON" if row.get("autoreply") is not False else "auto-reply OFF")
        lines.append(f"{label} ({', '.join(extra)})" if extra else label)
    return (
        f"Trusted contacts ({len(lines)}) — inko bina confirmation message bhej sakta hoon. "
        f"Auto-reply (global): {global_state}:\n" + "\n".join(lines)
    )


def trusted_contact(parameters: dict, player=None, session_memory=None) -> str:
    params = parameters or {}
    action = str(params.get("action") or "list").strip().lower()
    receiver = str(params.get("receiver") or params.get("name") or "").strip()
    password = str(params.get("password") or "").strip()
    platform_name = str(params.get("platform") or "whatsapp")
    note = str(params.get("note") or "")
    number = str(params.get("number") or "")

    if action in ("list", "show", "trusted"):
        return _fmt(
            trust_store.list_trusted(platform_name if params.get("platform") else "")
        )

    if action in ("set_password", "password"):
        new = str(params.get("new_password") or password or "").strip()
        if not new:
            return "Naya confirmation password batao (kam az kam 4 characters)."
        ok, message = trust_store.set_password(
            new, str(params.get("current_password") or "")
        )
        if ok:
            _log(player, "confirmation password set")
        return message

    if action == "trust":
        if not receiver:
            return "Kis contact ko trust karna hai? Naam batao."
        if not trust_store.has_password():
            # First-time flow: the password the user gives now becomes the
            # confirmation password, and this contact is trusted in the same step.
            if not password:
                return (
                    f"{receiver} ko trusted banane ke liye confirmation password set karna hoga "
                    "(pehli dafa). User se naya password poocho (kam az kam 4 characters). "
                    "Jab user password bata de, isi action=trust call me `password` ke saath "
                    "dobara call karo — main password set karke contact trusted kar dunga."
                )
            ok, msg = trust_store.set_password(password)
            if not ok:
                return msg
            _log(player, "confirmation password set (first trust)")
            entry = trust_store.add(receiver, platform_name, note=note, number=number)
            if not entry:
                return "Password set ho gaya, lekin contact naam khali tha isliye trust nahi hua."
            _log(player, f"trusted {receiver} ({entry.get('platform')})")
            return (
                f"Password set ho gaya aur {receiver} ab trusted hai ({entry.get('platform')}). "
                "Aage se isko bina confirmation message bhej sakta hoon, aur iske WhatsApp "
                "messages ka auto-reply bhi ON hai. Hataana ho to 'untrust' bolo."
            )
        if not password:
            return (
                f"{receiver} ko trusted banane ke liye confirmation password chahiye. "
                "Password batao — sahi hua to aage se bina confirmation message bhejunga, "
                "warna har baar confirmation poochta rahunga."
            )
        if not trust_store.verify_password(password):
            return (
                "Password ghalat hai — trust nahi kiya. "
                "Har message par confirmation poochta rahunga."
            )
        entry = trust_store.add(receiver, platform_name, note=note, number=number)
        if not entry:
            return "Contact trust nahi ho paya (naam khali tha)."
        _log(player, f"trusted {receiver} ({entry.get('platform')})")
        return (
            f"Ho gaya — {receiver} ab trusted hai ({entry.get('platform')}). "
            "Aage se isko bina confirmation message bhej sakta hoon, aur iske WhatsApp "
            "messages ka auto-reply bhi ON hai. Hataana ho to 'untrust' bolo."
        )

    if action in ("untrust", "remove", "forget"):
        if not receiver:
            return "Kis contact ko untrust karna hai?"
        if trust_store.remove(receiver, platform_name if params.get("platform") else ""):
            _log(player, f"untrusted {receiver}")
            return (
                f"{receiver} ab trusted nahi hai — har message par phir confirmation poochunga."
            )
        return f"{receiver} trusted list me nahi mila."

    if action in ("autoreply", "auto_reply", "autoreply_status", "auto"):
        enabled = params.get("enabled")
        if receiver:
            # Per-contact toggle.
            if enabled is None:
                # toggle: show current
                row = trust_store.match_trusted(receiver, platform=platform_name)
                if row is None:
                    return f"{receiver} trusted list me nahi mila."
                state = "ON" if row.get("autoreply") is not False else "OFF"
                return f"{row.get('receiver')} ka auto-reply {state} hai."
            want = bool(enabled)
            if not trust_store.is_trusted(receiver, platform_name):
                return f"{receiver} trusted list me nahi hai. Pehle trust karo, phir auto-reply set hoga."
            trust_store.set_contact_autoreply(receiver, want)
            _log(player, f"autoreply {'on' if want else 'off'} for {receiver}")
            return (
                f"{receiver} ke liye auto-reply {'ON' if want else 'OFF'} kar diya. "
                + (
                    "Ab iske aane wale WhatsApp messages ka jawab Stonica khud dega."
                    if want
                    else "Ab iske messages par Stonica khud reply nahi karega (sirf announce karega)."
                )
            )
        # Global toggle / status.
        if enabled is None:
            cfg = trust_store.autoreply_settings()
            return (
                f"Trusted contacts ka auto-reply {'ON' if cfg.get('enabled') else 'OFF'} hai. "
                f"(cooldown {int(cfg.get('cooldown', 10))}s, max {cfg.get('max_per_hour', 40)}/hour per chat)"
            )
        cfg = trust_store.set_autoreply(bool(enabled))
        _log(player, f"global autoreply {'on' if cfg.get('enabled') else 'off'}")
        return (
            f"Trusted contacts ka auto-reply {'ON' if cfg.get('enabled') else 'OFF'} kar diya."
        )

    return "Unknown action. Valid: list, trust, untrust, set_password, autoreply."


TOOL = {
    "name": "trusted_contact",
    "description": (
        "Manage contacts that can be messaged WITHOUT the HUD confirmation, and "
        "control auto-reply for trusted contacts. "
        "Use action=trust when the user says 'is contact ko trusted me add karo / "
        "bar bar confirmation na lo / khud reply karo'. FLOW: ask the user for the "
        "confirmation password (never guess). Then call action=trust with receiver+password. "
        "If NO password is set yet, the same trust call sets that password for the first "
        "time AND trusts the contact (one step) — so ask the user to choose a password. "
        "If a password is already set, verify with it. Wrong/missing password changes nothing. "
        "Trusted contacts get AUTO-REPLY by default (Stonica auto-replies to their incoming "
        "WhatsApp messages). action=autoreply: global on/off with `enabled` (no receiver) or "
        "per-contact on/off when `receiver` is given. list shows contacts + auto-reply state. "
        "untrust revokes a contact. NEVER invent/reuse/read back a password."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {
                "type": "STRING",
                "enum": ["list", "trust", "untrust", "set_password", "autoreply"],
                "description": "list=show; trust/untrust=add/remove; set_password=set/change password; autoreply=global or per-contact on/off",
            },
            "receiver": {
                "type": "STRING",
                "description": "Contact name exactly as in WhatsApp (for trust/untrust).",
            },
            "number": {
                "type": "STRING",
                "description": "Optional phone number with country code.",
            },
            "platform": {
                "type": "STRING",
                "description": "WhatsApp (default) or Telegram.",
            },
            "password": {
                "type": "STRING",
                "description": "The confirmation password the user just said.",
            },
            "new_password": {
                "type": "STRING",
                "description": "New password for action=set_password.",
            },
            "current_password": {
                "type": "STRING",
                "description": "Existing password when changing it.",
            },
            "note": {
                "type": "STRING",
                "description": "Optional note, for example 'dost'.",
            },
            "enabled": {
                "type": "BOOLEAN",
                "description": "For action=autoreply: true=ON, false=OFF (global if no receiver, else that contact).",
            },
        },
        "required": ["action"],
    },
    "handler": trusted_contact,
}
