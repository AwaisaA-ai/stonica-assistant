"""
Read-only WhatsApp MCP server for Stonica.

Why this file exists
--------------------
Gemini Live can call tools, but it cannot talk to WhatsApp. This is the thin
MCP server in between: it exposes *reading* (chats, messages, contacts,
search) and nothing else. There is no send/reply/delete tool here at all, so
even a prompt-injected message cannot make Stonica write to the account.
Sending is only reachable via the sidecar's /send endpoint, used by the
`send_message` action on machines without WhatsApp desktop; the MCP surface
stays read-only.

The actual WhatsApp connection lives in a Node sidecar (./sidecar/index.js,
whatsapp-web.js + your existing Chrome). That split matters: a browser crash
kills the sidecar, not Stonica, and the MCP server is restartable on its own.

Protocol
--------
Stonica (MCP stdio client)  <->  this file  <->  http://127.0.0.1:8771  <->  Node

The sidecar is started automatically the first time a tool is called. Its
local HTTP API is protected by the same random token as the MCP webhook, and
bound to 127.0.0.1 only.

Environment (supplied by core/mcp_manager.py)
---------------------------------------------
STONICA_BASE_DIR      repository root
STONICA_MCP_WEBHOOK   http://127.0.0.1:<port>/event  (optional; for QR/status)
STONICA_MCP_TOKEN     shared secret
WA_MOCK              1 = serve fixture data, no phone, no Chrome
WA_SIDECAR_PORT      default 8771
"""
from __future__ import annotations

import atexit
import json
import os
import shutil
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path

from mcp.server.fastmcp import FastMCP

BASE_DIR = Path(os.environ.get("STONICA_BASE_DIR") or Path(__file__).resolve().parents[2])
SIDECAR_DIR = Path(__file__).resolve().parent / "sidecar"
WEBHOOK = os.environ.get("STONICA_MCP_WEBHOOK", "").strip()
TOKEN = os.environ.get("STONICA_MCP_TOKEN", "").strip()
MOCK = os.environ.get("WA_MOCK", "").strip() in ("1", "true", "yes")
PORT = int(os.environ.get("WA_SIDECAR_PORT") or 8771)
BASE_URL = f"http://127.0.0.1:{PORT}"

mcp = FastMCP(
    "whatsapp-readonly",
    instructions=(
        "Read-only access to the user's own WhatsApp account. Use these tools "
        "to answer questions about chats, messages and contacts. You cannot "
        "send, reply, delete or modify anything — say so plainly if asked."
    ),
)

# ── sidecar plumbing ────────────────────────────────────────────────────────
_start_lock = threading.Lock()
_proc: subprocess.Popen | None = None
_start_error = ""
_fail_at = 0.0
_fail_msg = ""
_log_file = None


def _token() -> str:
    """Shared secret: env first, then the webhook token in the Stonica config."""
    if TOKEN:
        return TOKEN
    try:
        cfg = json.loads((BASE_DIR / "config" / "mcp_servers.json").read_text(encoding="utf-8"))
        return str((cfg.get("webhook") or {}).get("token") or "")
    except Exception:
        return ""


def _call(path: str, params: dict | None = None, timeout: float = 60.0) -> dict:
    url = BASE_URL + path
    if params:
        url += "?" + urllib.parse.urlencode({k: v for k, v in params.items() if v not in (None, "")})
    req = urllib.request.Request(url, headers={"X-Stonica-Token": _token()})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        # Surface what the bridge actually said instead of a bare "HTTP 500".
        try:
            detail = exc.read().decode("utf-8", "replace").strip()
            parsed = json.loads(detail)
            detail = str(parsed.get("error") or parsed.get("note") or detail)
        except Exception:
            detail = ""
        raise RuntimeError(f"bridge error {exc.code}: {detail or exc.reason}") from None
    except urllib.error.URLError as exc:
        raise RuntimeError(f"bridge unreachable: {exc.reason}") from None


def _healthy(timeout: float = 1.5) -> bool:
    try:
        _call("/health", timeout=timeout)
        return True
    except Exception:
        return False


def _node_exe() -> str:
    for name in ("node.exe", "node"):
        found = shutil.which(name)
        if found:
            return found
    # Typical Windows install, in case PATH was not inherited.
    fallback = Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "nodejs" / "node.exe"
    return str(fallback) if fallback.exists() else "node"


def _ensure_sidecar(timeout: float = 45.0) -> str:
    """Start the Node sidecar once. Returns '' on success, else an error.

    A failed start is cached for 20s so a broken bridge does not make *every*
    tool call wait for the full timeout; a healthy one is always checked first,
    so recovery is immediate once the sidecar is up.
    """
    global _proc, _start_error, _fail_msg, _log_file
    if _healthy():
        _fail_msg = ""
        return ""
    if _fail_msg and (time.monotonic() - _fail_at) < 20:
        return _fail_msg

    def failed(msg: str) -> str:
        global _fail_at, _fail_msg
        _fail_at = time.monotonic()
        _fail_msg = msg
        return msg

    index = SIDECAR_DIR / "index.js"
    if not index.exists():
        return failed(f"sidecar missing: {index}")
    if not (SIDECAR_DIR / "node_modules" / "whatsapp-web.js").exists() and not MOCK:
        return failed("sidecar dependencies are not installed — run: "
                      "cd mcp_servers/whatsapp/sidecar && npm install")
    with _start_lock:
        if _healthy():
            return ""
        if _proc is not None and _proc.poll() is None:
            pass  # already starting; wait below
        else:
            env = os.environ.copy()
            env.update({
                "STONICA_BASE_DIR": str(BASE_DIR),
                "STONICA_MCP_WEBHOOK": WEBHOOK,
                "STONICA_MCP_TOKEN": _token(),
                "WA_SIDECAR_PORT": str(PORT),
                "WA_MOCK": "1" if MOCK else "0",
                "PYTHONUNBUFFERED": "1",
            })
            try:
                # Keep the sidecar's own log: without it a failed start is
                # invisible (stdout/stderr used to go to DEVNULL).
                out = subprocess.DEVNULL
                try:
                    log_dir = BASE_DIR / "config" / "whatsapp_web"
                    log_dir.mkdir(parents=True, exist_ok=True)
                    log_path = log_dir / "sidecar.log"
                    if log_path.exists() and log_path.stat().st_size > 2 * 1024 * 1024:
                        log_path.unlink()
                    _log_file = open(log_path, "ab", buffering=0)
                    out = _log_file
                except Exception:
                    out = subprocess.DEVNULL
                _proc = subprocess.Popen(
                    [_node_exe(), str(index)],
                    cwd=str(SIDECAR_DIR),
                    env=env,
                    stdout=out,
                    stderr=out,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
            except Exception as exc:
                if _log_file is not None:
                    try:
                        _log_file.close()
                    except Exception:
                        pass
                    _log_file = None
                _start_error = str(exc)
                return failed(f"could not start sidecar: {exc}")
            _start_error = ""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if _healthy():
            _fail_msg = ""
            return ""
        if _proc is not None and _proc.poll() is not None:
            return failed(f"sidecar exited with code {_proc.returncode}")
        time.sleep(0.4)
    return failed("sidecar is still starting (WhatsApp Web is loading)")


def _stop_sidecar() -> None:
    global _log_file
    if _proc is not None and _proc.poll() is None:
        try:
            if os.name == "nt":
                # terminate() only kills node; Chrome was started by node and
                # would survive. /T kills the whole tree.
                subprocess.run(
                    ["taskkill", "/T", "/F", "/PID", str(_proc.pid)],
                    capture_output=True,
                )
            else:
                _proc.terminate()
        except Exception:
            pass
    if _log_file is not None:
        try:
            _log_file.close()
        except Exception:
            pass
        _log_file = None


atexit.register(_stop_sidecar)


def _boot() -> None:
    """Warm up in the background so the first tool call is not a 40s wait."""
    try:
        _ensure_sidecar()
    except Exception:
        pass


threading.Thread(target=_boot, name="wa-sidecar-boot", daemon=True).start()


def _fmt_ts(ts) -> str:
    try:
        value = float(ts)
        if value > 1e12:
            value /= 1000.0
        return datetime.fromtimestamp(value).strftime("%Y-%m-%d %H:%M")
    except Exception:
        return "?"


def _line(msg: dict) -> str:
    who = "Me" if msg.get("from_me") else (msg.get("sender") or msg.get("chat_name") or "?")
    body = str(msg.get("body") or "").replace("\n", " ").strip()
    if not body:
        body = f"[{msg.get('type') or 'media'}]"
    flag = " *" if msg.get("is_unread") else ""
    return f"{_fmt_ts(msg.get('timestamp'))} | {who}: {body}{flag}"


def _recent_line(msg: dict) -> str:
    who = "Me" if msg.get("from_me") else (msg.get("sender") or msg.get("chat_name") or "?")
    body = str(msg.get("body") or "").replace("\n", " ").strip()
    if not body:
        body = f"[{msg.get('type') or 'media'}]"
    return f"{_fmt_ts(msg.get('timestamp'))} | {msg.get('chat_name') or '?'} — {who}: {body[:300]}"


def _short(text: str, limit: int = 3800) -> str:
    text = str(text or "").strip()
    return text if len(text) <= limit else text[:limit] + "\n…(truncated)"


def _ready() -> str:
    """Common preamble: make sure the bridge is up, or explain why not."""
    err = _ensure_sidecar(timeout=25.0)
    if err:
        return err
    try:
        state = _call("/health", timeout=4)
    except Exception as exc:
        return f"WhatsApp bridge is unreachable: {exc}"
    status = str(state.get("state") or "")
    if status in ("starting", "loading"):
        # The first question after Stonica boots lands here: WhatsApp Web is
        # still restoring the saved session (~20-30s). Wait for it instead of
        # saying "not linked yet" while it is actually opening.
        deadline = time.monotonic() + 45.0
        while status in ("starting", "loading") and time.monotonic() < deadline:
            time.sleep(0.5)
            try:
                state = _call("/health", timeout=4)
            except Exception:
                break
            status = str(state.get("state") or "")
    if status != "ready":
        hint = {
            "qr": "a QR code is waiting — open config/whatsapp_web/qr.png and scan it from WhatsApp > Linked devices",
            "loading": "WhatsApp Web is still loading",
            "disconnected": "the phone link was lost",
            "starting": "the bridge is starting",
        }.get(status, status or "unknown state")
        return f"WhatsApp is not linked yet: {hint}."
    return ""


# ── tools ───────────────────────────────────────────────────────────────────

@mcp.tool()
def status() -> str:
    """Check whether WhatsApp is linked and the local bridge is running."""
    err = _ensure_sidecar(timeout=5.0)
    if err:
        return f"WhatsApp bridge: {err}"
    try:
        state = _call("/health", timeout=4)
    except Exception as exc:
        return f"WhatsApp bridge is unreachable: {exc}"
    lines = [f"state: {state.get('state')}"]
    if state.get("me"):
        lines.append(f"account: {state['me']}")
    if state.get("mock"):
        lines.append("mode: mock data (WA_MOCK=1)")
    if state.get("since"):
        lines.append(f"connected since: {state['since']}")
    if state.get("last_error"):
        lines.append(f"last error: {state['last_error']}")
    if state.get("state") != "ready":
        lines.append("QR: config/whatsapp_web/qr.png")
    return "\n".join(lines)


@mcp.tool()
def list_chats(limit: int = 15, unread_only: bool = False) -> str:
    """List recent WhatsApp chats.

    Args:
        limit: how many chats to return (1-50).
        unread_only: only chats with unread messages.
    """
    err = _ready()
    if err:
        return err
    limit = max(1, min(int(limit or 15), 50))
    try:
        data = _call("/chats", {"limit": limit, "unread_only": "1" if unread_only else ""})
    except Exception as exc:
        return f"Could not list chats: {exc}"
    chats = data.get("chats") or []
    if not chats:
        return "No unread chats." if unread_only else "No chats found."
    out = []
    for chat in chats:
        when = _fmt_ts(chat.get("timestamp"))
        unread = chat.get("unread") or 0
        mark = f" ({unread} unread)" if unread else ""
        kind = "group" if chat.get("is_group") else "chat"
        preview = str(chat.get("last_message") or "").replace("\n", " ")[:80]
        out.append(f"{when} | {chat.get('name')} [{kind}]{mark} | {preview}")
    return _short("\n".join(out))


@mcp.tool()
def list_messages(chat: str = "", limit: int = 20, days: int = 0) -> str:
    """Read messages from one chat, newest last.

    Args:
        chat: chat name, phone number or chat id. Empty = the latest messages across all chats.
        limit: how many messages (1-100).
        days: only messages from the last N days (0 = no date filter).
    """
    err = _ready()
    if err:
        return err
    limit = max(1, min(int(limit or 20), 100))
    if not str(chat or "").strip():
        # An empty chat used to 404. Give the model what it actually wants:
        # the latest activity across all chats.
        limit = min(limit, 50)
        try:
            data = _call("/recent", {"limit": limit})
        except Exception as exc:
            return f"Could not read recent messages: {exc}"
        messages = data.get("messages") or []
        if not messages:
            return "No recent messages found."
        return _short("Recent messages across all chats (newest first)\n"
                      + "\n".join(_recent_line(m) for m in messages))
    try:
        data = _call("/messages", {"chat": chat, "limit": limit, "days": int(days or 0)})
    except Exception as exc:
        return f"Could not read messages: {exc}"
    messages = data.get("messages") or []
    if not messages:
        target = chat or "the most recent chat"
        return f"No messages found for {target}."
    header = f"{data.get('chat_name') or chat or 'Latest chat'} ({len(messages)} messages)"
    return _short(header + "\n" + "\n".join(_line(m) for m in messages))


@mcp.tool()
def get_recent_messages(limit: int = 10, incoming_only: bool = False) -> str:
    """Latest messages across every chat, newest first, with the saved name of the sender.

    Use this when asked which message came in recently, or who sent the latest
    message — it merges the newest few messages from all chats.

    Args:
        limit: how many messages (1-50).
        incoming_only: only messages from other people, not your own.
    """
    err = _ready()
    if err:
        return err
    limit = max(1, min(int(limit or 10), 50))
    try:
        data = _call("/recent", {"limit": min(limit * 2, 100)})
    except Exception as exc:
        return f"Could not read recent messages: {exc}"
    messages = data.get("messages") or []
    if incoming_only:
        messages = [m for m in messages if not m.get("from_me")]
    messages = messages[:limit]
    if not messages:
        return "No recent messages found."
    return _short("Recent messages across all chats (newest first)\n"
                  + "\n".join(_recent_line(m) for m in messages))


@mcp.tool()
def get_chat_counts() -> str:
    """How many chats the account has, plus the WhatsApp contact totals.

    Use this when asked for the total number of chats, groups, unread chats or
    contacts. The contact count is the real WhatsApp address book + chats.
    """
    err = _ready()
    if err:
        return err
    try:
        data = _call("/counts", timeout=20)
    except Exception as exc:
        return f"Could not count chats: {exc}"
    total = int(data.get("total") or 0)
    personal = int(data.get("personal") or 0)
    groups = int(data.get("groups") or 0)
    unread = int(data.get("unread") or 0)
    contacts = int(data.get("contacts") or 0)
    contacts_saved = int(data.get("contacts_saved") or 0)
    tail = f"WhatsApp contacts: {contacts} total"
    if contacts_saved:
        tail += f" ({contacts_saved} saved)"
    return (
        f"Total chats: {total} ({personal} personal, {groups} groups). "
        f"Chats with unread messages: {unread}. {tail}."
    )


@mcp.tool()
def search_messages(query: str, chat: str = "", limit: int = 20) -> str:
    """Search message text across WhatsApp (or inside one chat).

    Args:
        query: words to look for; case-insensitive.
        chat: optional chat name/number/id to restrict the search.
        limit: how many results (1-50).
    """
    if not str(query or "").strip():
        return "Give me a search term."
    err = _ready()
    if err:
        return err
    limit = max(1, min(int(limit or 20), 50))
    try:
        data = _call("/search", {"q": query, "chat": chat, "limit": limit})
    except Exception as exc:
        return f"Search failed: {exc}"
    messages = data.get("messages") or []
    if not messages:
        return f"No messages matched '{query}'."
    out = []
    for msg in messages:
        chat_name = msg.get("chat_name") or "?"
        out.append(f"[{chat_name}] {_line(msg)}")
    return _short("\n".join(out))


@mcp.tool()
def search_contacts(query: str = "", limit: int = 15, saved_only: bool = False) -> str:
    """Find WhatsApp contacts by name or number, and see the total count.

    Args:
        query: part of a name or a phone number. Empty = first contacts.
        limit: how many contacts (1-50).
        saved_only: True = only contacts saved in the address book.
    """
    err = _ready()
    if err:
        return err
    limit = max(1, min(int(limit or 15), 50))
    params = {"q": query, "limit": limit}
    if saved_only:
        params["saved"] = 1
    try:
        data = _call("/contacts", params)
    except Exception as exc:
        return f"Could not look up contacts: {exc}"
    contacts = data.get("contacts") or []
    total = int(data.get("total") or 0)
    saved = int(data.get("saved") or 0)
    matches = int(data.get("matches") if data.get("matches") is not None else len(contacts))
    head = f"WhatsApp contacts: {total} total"
    if saved:
        head += f" ({saved} saved)"
    head += "."
    if query:
        head += f" Matches for '{query}': {matches}."
    if not contacts:
        return head + (" No contacts matched." if query else " No contacts found.")
    lines = [head]
    for c in contacts:
        label = c.get("name") or c.get("pushname") or "?"
        alias = str(c.get("pushname") or "").strip()
        if c.get("name") and alias and alias.lower() != label.lower():
            label = f"{label} (username: {alias})"
        number = str(c.get("number") or "")
        if c.get("lid"):
            # @lid ids are internal WhatsApp ids, not dialable phone numbers.
            lines.append(f"{label} — {number} (WhatsApp id)")
        else:
            line = f"{label} — +{number or '?'}"
            if c.get("saved"):
                line += " (saved)"
            lines.append(line)
    if total > len(contacts):
        lines.append(f"... showing the first {len(contacts)} of {total}.")
    return _short("\n".join(lines))


@mcp.tool()
def get_message_context(chat: str, message_id: str, radius: int = 3) -> str:
    """Read the messages immediately before and after one particular message.

    Args:
        chat: chat name/number/id the message belongs to.
        message_id: the message id ('id' field) from a previous listing.
        radius: how many messages on each side (1-10).
    """
    err = _ready()
    if err:
        return err
    radius = max(1, min(int(radius or 3), 10))
    try:
        data = _call("/context", {"chat": chat, "message_id": message_id, "radius": radius})
    except Exception as exc:
        return f"Could not load the context: {exc}"
    messages = data.get("messages") or []
    if not messages:
        return "Message not found in that chat."
    return _short(f"Context in {data.get('chat_name') or chat}\n"
                  + "\n".join(_line(m) for m in messages))


@mcp.tool()
def get_last_interaction(contact: str) -> str:
    """Summarise the most recent exchange with one contact.

    Args:
        contact: name or phone number; partial names are fine.
    """
    err = _ready()
    if err:
        return err
    try:
        data = _call("/last", {"contact": contact, "limit": 20})
    except Exception as exc:
        return f"Could not read that chat: {exc}"
    messages = data.get("messages") or []
    if not messages:
        return f"No conversation found with '{contact}'."
    name = data.get("chat_name") or contact
    last_in = next((m for m in reversed(messages) if not m.get("from_me")), None)
    last_out = next((m for m in reversed(messages) if m.get("from_me")), None)
    lines = [f"Last exchange with {name}:"]
    if last_in:
        lines.append(f"- they wrote ({_fmt_ts(last_in.get('timestamp'))}): "
                     f"{str(last_in.get('body') or '[' + str(last_in.get('type')) + ']')[:200]}")
    if last_out:
        lines.append(f"- you wrote ({_fmt_ts(last_out.get('timestamp'))}): "
                     f"{str(last_out.get('body') or '[' + str(last_out.get('type')) + ']')[:200]}")
    lines.append("Recent history:")
    lines.extend(_line(m) for m in messages[-8:])
    return _short("\n".join(lines))


@mcp.tool()
def get_unread() -> str:
    """Show every chat that currently has unread messages."""
    return list_chats(limit=30, unread_only=True)


if __name__ == "__main__":
    # stdio is what core/mcp_manager.py speaks; never expose this on a port.
    mcp.run()
