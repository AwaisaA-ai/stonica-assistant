"""
MCP client bridge for Stonica.

Stonica speaks the Gemini Live API, not MCP. This module is the translator
between the two:

  * it starts the MCP servers listed in config/mcp_servers.json — local ones
    over stdio, remote ones over Streamable HTTP,
  * converts their tools into Gemini function declarations (namespaced so two
    servers can both have a "search" tool),
  * routes the model's tool calls back to the right server,
  * and receives push events (new WhatsApp message, QR ready, ...) over a
    localhost-only webhook so Stonica can *tell* the user something happened
    without being asked first.

Read-only by default: a server whose config says "read_only": true has every
tool whose name looks like a write action hidden from the model AND refused at
call time. A server can also list "allow_tools" (only these exist) or
"exclude_tools" (hide exactly these), which is how the Playwright bridge keeps
its DOM actions but never exposes code execution or file upload. The WhatsApp
server that ships with this module exposes no send tools at all; the filters
exist so a future server cannot quietly hand the model a "send" button.

Design notes
------------
MCP is async and long-lived; Stonica's Live loop is async too but its config is
built synchronously. Rather than sprinkle `await` through main.py, the bridge
runs its own asyncio loop on a daemon thread. The public methods are ordinary
blocking calls, which is exactly what `run_in_executor` expects. A broken MCP
server can therefore never stall the voice session: it is reported as text and
skipped.

The webhook is deliberately tiny: stdlib http.server bound to 127.0.0.1, a
shared token, and one POST endpoint. No MCP server is trusted with anything
more than "tell the user this arrived".
"""

from __future__ import annotations

import asyncio
import contextlib
import copy
import hashlib
import json
import os
import re
import secrets
import subprocess
import sys
import threading
import time
import traceback
import weakref
from collections import OrderedDict, deque
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

try:
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client
    from mcp.client.streamable_http import streamablehttp_client
except ImportError:  # pragma: no cover - reported, not raised
    ClientSession = None  # type: ignore[assignment]
    StdioServerParameters = None  # type: ignore[assignment]
    stdio_client = None  # type: ignore[assignment]
    streamablehttp_client = None  # type: ignore[assignment]


_BASE_DIR = Path(__file__).resolve().parent.parent

# Tool names that look like they change something on the other side. Compared
# against whole underscore/dot/dash separated tokens, so "get_message_context"
# and "list_messages" stay available while "send_message" does not.
_WRITE_TOKENS = frozenset(
    {
        "send",
        "post",
        "put",
        "patch",
        "delete",
        "remove",
        "create",
        "update",
        "edit",
        "write",
        "upload",
        "download",
        "forward",
        "reply",
        "react",
        "reaction",
        "poll",
        "block",
        "unblock",
        "mute",
        "unmute",
        "archive",
        "pin",
        "unpin",
        "leave",
        "join",
        "invite",
        "mark",
        "clear",
        "truncate",
        "drop",
        "exec",
        "execute",
        "run",
        "shell",
        "kill",
        "start",
        "stop",
        "set",
        "add",
        "save",
        "rename",
        "move",
        "copy",
        "schedule",
        "publish",
        # Browser/UI actions are writes too: a read-only server may inspect a
        # page (snapshot/find/get) but must not click, type, navigate or upload.
        "click",
        "type",
        "fill",
        "press",
        "select",
        "navigate",
        "drag",
        "upload",
    }
)

_NAME_SAFE = re.compile(r"[^A-Za-z0-9_]")
_GEMINI_NAME_MAX = 64
_RESULT_LIMIT = 12_000
# Accessibility snapshots put the sidebar/history first and the actual main
# content (including the chat input) at the very end. Truncating only the tail
# cut that input off. Snapshot/find results get a larger budget and keep both
# ends so the page's main controls survive truncation.
_TOOL_RESULT_LIMITS = {
    "browser_snapshot": 32_000,
    "browser_find": 16_000,
}
_HEAD_TAIL_RESULTS = frozenset({"browser_snapshot", "browser_find"})
_HEAD_KEEP = 4_000

_PLAYWRIGHT_EXTENSION_ID = "mmlmfjhmonkocbjadbfplnigmagldckm"


def _browser_user_data_dirs() -> dict[str, Path]:
    home = Path.home()
    if sys.platform == "win32":
        local = Path(os.environ.get("LOCALAPPDATA") or home / "AppData" / "Local")
        return {
            "chrome": local / "Google" / "Chrome" / "User Data",
            "msedge": local / "Microsoft" / "Edge" / "User Data",
        }
    if sys.platform == "darwin":
        support = home / "Library" / "Application Support"
        return {
            "chrome": support / "Google" / "Chrome",
            "msedge": support / "Microsoft" / "Edge",
        }
    config = Path(os.environ.get("XDG_CONFIG_HOME") or home / ".config")
    return {
        "chrome": config / "google-chrome",
        "msedge": config / "microsoft-edge",
    }


def _extension_profile(browser: str, user_data: Path | None = None) -> str | None:
    """Name of the browser profile that has the Playwright Extension installed.

    Prefers the profile Chrome/Edge last used (Local State -> profile.last_used),
    then "Default", then any "Profile N".
    """
    if user_data is None:
        user_data = _browser_user_data_dirs().get(browser)
    if user_data is None or not user_data.is_dir():
        return None
    candidates: list[str] = []
    try:
        state = json.loads((user_data / "Local State").read_text(encoding="utf-8"))
        last_used = str((state.get("profile") or {}).get("last_used") or "").strip()
        if last_used:
            candidates.append(last_used)
    except Exception:
        pass
    candidates.append("Default")
    try:
        candidates.extend(
            sorted(entry.name for entry in user_data.iterdir() if entry.is_dir())
        )
    except Exception:
        pass
    seen: set[str] = set()
    for name in candidates:
        if not name or name in seen or not name.startswith(("Default", "Profile ")):
            continue
        seen.add(name)
        if (user_data / name / "Extensions" / _PLAYWRIGHT_EXTENSION_ID).is_dir():
            return name
    return None


def _with_extension_profile(args: list[str]) -> list[str]:
    """Point Playwright MCP at the profile that actually holds the extension.

    With ``--extension`` Playwright opens/validates the "Default" Chrome
    profile unless told otherwise, so a browser whose active profile is
    "Profile 5" fails with "Playwright Extension not found in ...\\Default".
    """
    if "--extension" not in args:
        return args
    if any(
        a == "--profile-dir-name" or a.startswith("--profile-dir-name=")
        for a in args
    ):
        return args
    if any(
        a == "--cdp-endpoint" or a.startswith("--cdp-endpoint=") for a in args
    ):
        return args
    browser = "chrome"
    if "--browser" in args:
        index = args.index("--browser")
        if index + 1 < len(args):
            browser = args[index + 1]
    elif any(a.startswith("--browser=") for a in args):
        browser = next(a.split("=", 1)[1] for a in args if a.startswith("--browser="))
    if browser not in ("chrome", "msedge"):
        return args
    profile = _extension_profile(browser)
    if profile:
        return [*args, "--profile-dir-name", profile]
    return args


_DEFAULT_CONFIG: dict[str, Any] = {
    "webhook": {"port": 8770, "token": ""},
    "notifications": {
        "enabled": True,
        "groups": "notify",  # notify | ignore
        "quiet_hours": "",  # e.g. "23:00-08:00"
        "max_per_minute": 6,
        "mute": [],  # chat names or ids
    },
    "servers": {
        "whatsapp": {
            "enabled": True,
            "read_only": True,
            "command": "python",
            "args": ["mcp_servers/whatsapp/server.py"],
            "cwd": ".",
            "env": {},
        },
        "playwright": {
            # Opt-in. The normal browser_control path drives the visible Chrome
            # window directly and handles everyday use; the Playwright
            # extension adds DOM-level tools, enable it in config/mcp_servers.json
            # when you want that mode.
            "enabled": False,
            "read_only": False,
            "command": "npx.cmd",
            # Extension mode drives the user's own Chrome tab group, so their
            # existing logins (Gmail, portals, dashboards) just work. Narrow
            # allowlist: DOM navigation/form tools only - no code execution
            # exposed to the model, no cookie/storage writes, no file uploads,
            # no browser close. browser_control uses an internal fixed
            # browser_evaluate helper for scrolling and page text.
            "args": [
                "-y",
                "@playwright/mcp@latest",
                "--extension",
                "--browser",
                "chrome",
                "--session-name",
                "Stonica",
                "--session-color",
                "cyan",
                "--timeout-action",
                "10000",
                "--timeout-navigation",
                "60000",
            ],
            "allow_tools": [
                "browser_navigate",
                "browser_navigate_back",
                "browser_snapshot",
                "browser_find",
                "browser_click",
                "browser_type",
                "browser_fill_form",
                "browser_select_option",
                "browser_press_key",
                "browser_hover",
                "browser_tabs",
                "browser_take_screenshot",
                "browser_wait_for",
            ],
            # npx checks the registry for @latest on every spawn, which can take
            # a minute on a cold cache; the default 25s would time out.
            "timeout": 120,
            "cwd": ".",
            "env": {},
        },
    },
}


def _log_default(line: str) -> None:
    print(f"[MCP] {line}")


def _load_json(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _deep_merge(base: dict, incoming: dict) -> dict:
    out = dict(base)
    for key, value in incoming.items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _deep_merge(out[key], value)
        else:
            out[key] = value
    return out


def _safe_token(value: str) -> str:
    text = _NAME_SAFE.sub("_", (value or "").strip())
    return re.sub(r"_{2,}", "_", text).strip("_") or "server"


def _alias_tool_name(name: str) -> str:
    """Repair the doubled separator the model sometimes invents.

    ``mcp__playwright__browser__snapshot`` -> ``mcp__playwright__browser_snapshot``.
    """
    text = str(name or "").strip()
    parts = text.split("__")
    if len(parts) == 4 and parts[0] == "mcp" and all(parts[1:]):
        return f"mcp__{parts[1]}__{parts[2]}_{parts[3]}"
    return text


def _gemini_name(server: str, tool: str) -> str:
    """A stable, unique, Gemini-legal function name (<= 64 chars)."""
    server_part = _safe_token(server)[:14]
    tool_part = _safe_token(tool)[:40]
    name = f"mcp__{server_part}__{tool_part}"
    if len(name) <= _GEMINI_NAME_MAX:
        return name
    digest = hashlib.sha1(name.encode("utf-8")).hexdigest()[:6]
    return f"{name[: _GEMINI_NAME_MAX - 7]}_{digest}"


def _json_type(value: Any) -> str | None:
    if isinstance(value, bool):
        return "BOOLEAN"
    if isinstance(value, (int, float)):
        return "NUMBER"
    if isinstance(value, str):
        return "STRING"
    if isinstance(value, list):
        return "ARRAY"
    if isinstance(value, dict):
        return "OBJECT"
    return None


def _convert_schema(node: Any, root: dict, depth: int = 0) -> dict:
    """JSON Schema (MCP) -> the subset Gemini accepts. Best effort, never raises.

    MCP servers generate their schemas with Pydantic/FastMCP, so the common
    shape is simple. We deliberately drop keywords Gemini does not understand
    (default, $schema, pattern, additionalProperties, ...) instead of letting a
    strict validator reject the whole tool list.
    """
    if depth > 12 or not isinstance(node, dict):
        return {"type": "STRING"}

    if "$ref" in node:
        ref = str(node.get("$ref", ""))
        name = ref.rsplit("/", 1)[-1]
        target = (root.get("$defs") or {}).get(name) or (
            root.get("definitions") or {}
        ).get(name)
        if isinstance(target, dict):
            merged = {**target, **{k: v for k, v in node.items() if k != "$ref"}}
            return _convert_schema(merged, root, depth + 1)
        return {"type": "STRING"}

    for combinator in ("allOf", "oneOf", "anyOf"):
        options = node.get(combinator)
        if not isinstance(options, list) or not options:
            continue
        if combinator == "allOf":
            merged: dict = {}
            for option in options:
                if isinstance(option, dict):
                    merged = _deep_merge(merged, option)
            merged.update({k: v for k, v in node.items() if k != "allOf"})
            return _convert_schema(merged, root, depth + 1)
        non_null = [
            o for o in options if isinstance(o, dict) and o.get("type") != "null"
        ]
        chosen = (non_null or [o for o in options if isinstance(o, dict)] or [{}])[0]
        merged = {**chosen}
        for key in ("description", "title"):
            if node.get(key) and not merged.get(key):
                merged[key] = node[key]
        return _convert_schema(merged, root, depth + 1)

    raw_type = node.get("type")
    if isinstance(raw_type, list):
        raw_type = next((t for t in raw_type if t != "null"), None)
    schema_type = str(raw_type or "").upper()
    if schema_type not in ("STRING", "NUMBER", "INTEGER", "BOOLEAN", "ARRAY", "OBJECT"):
        if "properties" in node:
            schema_type = "OBJECT"
        elif "items" in node:
            schema_type = "ARRAY"
        elif "enum" in node:
            first = (node.get("enum") or [None])[0]
            schema_type = _json_type(first) or "STRING"
        elif "const" in node:
            schema_type = _json_type(node.get("const")) or "STRING"
        else:
            schema_type = "STRING"

    out: dict[str, Any] = {"type": schema_type}

    desc = node.get("description")
    if isinstance(desc, str) and desc.strip():
        out["description"] = desc.strip()[:300]

    enum = node.get("enum")
    if enum is None and "const" in node:
        enum = [node["const"]]
    if isinstance(enum, list) and 0 < len(enum) <= 60:
        values = [v for v in enum if isinstance(v, (str, int, float, bool))]
        if len(values) == len(enum):
            out["enum"] = [str(v) if schema_type == "STRING" else v for v in values]

    if schema_type == "OBJECT":
        raw_props = node.get("properties") or {}
        props: dict[str, Any] = {}
        if isinstance(raw_props, dict):
            for key, value in list(raw_props.items())[:30]:
                if re.fullmatch(r"[A-Za-z0-9_.\-]{1,64}", str(key)):
                    props[str(key)] = _convert_schema(value, root, depth + 1)
        out["properties"] = props
        required = [k for k in (node.get("required") or []) if k in props]
        if required:
            out["required"] = required[:30]

    if schema_type == "ARRAY":
        out["items"] = _convert_schema(
            node.get("items") or {"type": "STRING"}, root, depth + 1
        )

    return out


def _parameters_schema(schema: Any) -> dict:
    root = schema if isinstance(schema, dict) else {}
    converted = _convert_schema(root, root)
    if converted.get("type") != "OBJECT":
        converted = {"type": "OBJECT", "properties": {"value": converted}}
    converted.setdefault("properties", {})
    return converted


def _truncate_result(text: str, tool_name: str = "") -> str:
    """Keep tool output within budget without losing the useful end of a page.

    Generic outputs keep their head. Page snapshots/find results keep the head
    AND the tail (main content lives at the end of an accessibility tree) and
    tell the model how to fetch a smaller slice with browser_find.
    """
    limit = _TOOL_RESULT_LIMITS.get(tool_name, _RESULT_LIMIT)
    if len(text) <= limit:
        return text
    if tool_name in _HEAD_TAIL_RESULTS:
        head = min(_HEAD_KEEP, limit // 4)
        tail = limit - head
        omitted = len(text) - head - tail
        marker = (
            f"\n…({omitted} chars omitted from the middle — use "
            "mcp__playwright__browser_find with text or regex to locate a specific "
            "element and its ref)…\n"
        )
        return text[:head] + marker + text[-tail:]
    return text[:limit] + "\n…(truncated)"


def _format_call_result(result: Any, tool_name: str = "") -> str:
    """Flatten an MCP CallToolResult into text the model can read."""
    pieces: list[str] = []
    for block in getattr(result, "content", None) or []:
        kind = getattr(block, "type", "")
        if kind == "text":
            pieces.append(str(getattr(block, "text", "")))
        elif kind == "image":
            pieces.append("[image returned by tool — not displayed in this phase]")
        elif kind == "resource":
            resource = getattr(block, "resource", None)
            text = getattr(resource, "text", None)
            pieces.append(str(text) if text else "[resource returned]")
        else:
            pieces.append(str(block))
    text = "\n".join(p for p in pieces if p).strip()
    if not text:
        structured = getattr(result, "structuredContent", None)
        text = (
            json.dumps(structured, ensure_ascii=False) if structured else "(no output)"
        )
    if getattr(result, "isError", False):
        text = "Error: " + text
    return _truncate_result(text, tool_name)


def _exception_detail(exc: BaseException) -> str:
    """Deepest readable message from an ExceptionGroup.

    anyio wraps subprocess failures in a TaskGroup error whose str() is just
    "unhandled errors in a TaskGroup (1 sub-exception)", which hid the real
    cause (a missing command, a bad argument) from the log.
    """
    parts: list[str] = []

    def walk(error: BaseException) -> None:
        if isinstance(error, BaseExceptionGroup):
            for sub in error.exceptions:
                walk(sub)
            return
        text = str(error).strip()
        # Some exceptions carry no message at all (TimeoutError, CancelledError);
        # the type name is then the only thing that explains the failure.
        parts.append(f"{type(error).__name__}: {text}" if text else type(error).__name__)

    walk(exc)
    return "; ".join(dict.fromkeys(parts)) or str(exc)


@dataclass
class _ServerState:
    name: str
    config: dict
    task: asyncio.Task | None = None
    session: Any = None
    tools: list = field(default_factory=list)
    connected: asyncio.Event | None = None
    stop: asyncio.Event | None = None
    error: str = ""
    last_attempt: float = 0.0

    @property
    def read_only(self) -> bool:
        return bool(self.config.get("read_only", True))

    @property
    def enabled(self) -> bool:
        return bool(self.config.get("enabled", True))


class _WebhookHandler(BaseHTTPRequestHandler):
    """Localhost-only push endpoint used by MCP servers.

    ``do_GET``/``do_POST`` keep their names because ``BaseHTTPRequestHandler``
    dispatches on them; that is also why they look unlike PEP 8 functions.
    """

    server_version = "StonicaMCP/1"

    def _send(self, code: int, payload: dict) -> None:
        body = json.dumps(payload).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:
        manager: McpManager = self.server.manager  # type: ignore[attr-defined]
        if self.path.split("?", 1)[0] != "/health":
            self._send(404, {"error": "not found"})
            return
        self._send(200, {"ok": True, "status": manager.status()})

    def do_POST(self) -> None:
        manager: McpManager = self.server.manager  # type: ignore[attr-defined]
        if self.path.split("?", 1)[0] != "/event":
            self._send(404, {"error": "not found"})
            return
        token = self.headers.get("X-Stonica-Token", "")
        if not token or not secrets.compare_digest(token, manager.token):
            self._send(403, {"error": "forbidden"})
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            length = 0
        if length <= 0 or length > 262_144:
            self._send(400, {"error": "bad length"})
            return
        try:
            data = json.loads(self.rfile.read(length).decode("utf-8"))
            if not isinstance(data, dict):
                raise ValueError("event must be an object")
        except Exception as exc:
            self._send(400, {"error": str(exc)})
            return
        # Same module, and the handler exists to forward one call: reaching
        # into the manager's private method is deliberate here.
        manager._handle_event(data)
        self._send(200, {"ok": True})

    def log_message(self, _fmt: str, *_args: Any) -> None:
        return


_active_manager_ref: weakref.ReferenceType["McpManager"] | None = None


def active_manager() -> "McpManager | None":
    """The running bridge, or None.

    Lets a local tool share an MCP server's session: browser_control asks the
    Playwright server to navigate, so navigation and the DOM tools (snapshot,
    click, ...) use the *same* Chrome tab instead of opening two tabs.
    """
    manager = _active_manager_ref() if _active_manager_ref is not None else None
    if manager is None:
        return None
    if manager._shutdown.is_set() or manager._loop is None:
        return None
    return manager


class McpManager:
    """Blocking facade over a background MCP client loop."""

    def __init__(
        self,
        config_path: Path | str | None = None,
        notify: Callable[[dict], None] | None = None,
        logger: Callable[[str], None] | None = None,
        base_dir: Path | None = None,
    ) -> None:
        self.base_dir = Path(base_dir) if base_dir else _BASE_DIR
        self.config_path = (
            Path(config_path)
            if config_path
            else self.base_dir / "config" / "mcp_servers.json"
        )
        self._notify_cb = notify or (lambda _event: None)
        self._log = logger or _log_default

        self._config: dict = {}
        self._servers: dict[str, _ServerState] = {}
        self._tool_map: dict[str, tuple[_ServerState, str]] = {}
        self._declarations: list[dict] = []

        self._loop: asyncio.AbstractEventLoop | None = None
        self._thread: threading.Thread | None = None
        self._shutdown = threading.Event()
        self._ready = threading.Event()
        self._httpd: ThreadingHTTPServer | None = None
        self._http_thread: threading.Thread | None = None
        self._actual_port = 0

        self._seen: OrderedDict[str, float] = OrderedDict()
        self._notify_times: deque[float] = deque()
        self._qr_last_open = 0.0
        self._lock = threading.RLock()

        self._load_config()

    # ── configuration ───────────────────────────────────────────────────────

    @property
    def token(self) -> str:
        """Shared secret that both the webhook and the MCP servers know."""
        return str((self._config.get("webhook") or {}).get("token") or "")

    def _load_config(self) -> None:
        on_disk = _load_json(self.config_path) if self.config_path.exists() else {}
        merged_config = _deep_merge(copy.deepcopy(_DEFAULT_CONFIG), on_disk)
        webhook = merged_config.setdefault("webhook", {})
        if not webhook.get("token"):
            webhook["token"] = secrets.token_urlsafe(24)
        self._config = merged_config
        # Persist merged defaults + generated token once, so the sidecar and
        # the user see a stable token across runs.
        try:
            self.config_path.parent.mkdir(parents=True, exist_ok=True)
            self.config_path.write_text(
                json.dumps(merged_config, indent=2, ensure_ascii=False) + "\n",
                encoding="utf-8",
            )
        except Exception as exc:
            self._log(f"could not save {self.config_path.name}: {exc}")

        self._servers = {}
        for name, server_cfg in (merged_config.get("servers") or {}).items():
            if not isinstance(server_cfg, dict):
                continue
            self._servers[str(name)] = _ServerState(name=str(name), config=server_cfg)

    def notifications_config(self) -> dict:
        """Snapshot of the notification rules: enabled, groups, quiet_hours,
        max_per_minute and the mute list."""
        return dict(self._config.get("notifications") or {})

    def _save_config(self) -> None:
        """Persist the live config (callers already hold self._lock)."""
        try:
            self.config_path.parent.mkdir(parents=True, exist_ok=True)
            self.config_path.write_text(
                json.dumps(self._config, indent=2, ensure_ascii=False) + "\n",
                encoding="utf-8",
            )
        except Exception as exc:
            self._log(f"could not save {self.config_path.name}: {exc}")

    def server_info(self, name: str) -> dict:
        """One server's live state, for the settings UI.

        `connecting` means "wanted and started, but no session yet" — the UI
        uses it to show CONNECTING/SCAN QR instead of a stale OFF.
        """
        with self._lock:
            state = self._servers.get(str(name))
            if state is None:
                return {
                    "enabled": False,
                    "connected": False,
                    "connecting": False,
                    "tools": 0,
                    "error": "unknown server",
                }
            connected = state.session is not None
            return {
                "enabled": state.enabled,
                "connected": connected,
                "connecting": state.enabled and not connected,
                "tools": len(state.tools),
                "error": state.error,
            }

    def set_server_enabled(self, name: str, enabled: bool) -> bool:
        """Switch one integration on or off and remember the choice.

        Turning the WhatsApp server off closes its stdio process, which in
        turn kills the Node sidecar tree (see mcp_servers/whatsapp/server.py)
        and with it the phone link — no connection and no events at all.
        Turning it on starts a fresh task.

        Returns True when the server will be on afterwards. A server the user
        just asked to start cannot honour that while the bridge loop is down,
        in which case the persisted flag is rolled back to off.
        """
        enabled = bool(enabled)
        with self._lock:
            state = self._servers.get(str(name))
            if state is None:
                self._log(f"cannot toggle unknown server: {name}")
                return False
            state.config["enabled"] = enabled
            self._save_config()

        if enabled and (self._loop is None or ClientSession is None):
            self._log(f"{name}: cannot start — MCP bridge is not running")
            with self._lock:
                state.config["enabled"] = False
                self._save_config()
            return False

        if self._loop is not None:
            try:
                asyncio.run_coroutine_threadsafe(
                    self._apply_server_enabled(state), self._loop
                )
            except Exception as exc:
                self._log(f"{name}: could not apply enabled={enabled}: {exc}")
                return False
        self._log(f"{name}: {'enabled' if enabled else 'disabled'}")
        return enabled

    async def _apply_server_enabled(self, state: _ServerState) -> None:
        """Stop the running task, then restart only if still enabled.

        Both a stop and a restart go through here so toggling quickly cannot
        leave two tasks fighting over one state object.
        """
        if state.task is not None and not state.task.done():
            if state.stop is not None:
                state.stop.set()
            try:
                await asyncio.wait_for(state.task, timeout=12.0)
            except Exception:
                pass
        state.task = None
        if state.enabled:
            self._start_server(state)
        else:
            state.session = None
            state.tools = []
            with self._lock:
                self._rebuild_declarations()

    # ── public API ──────────────────────────────────────────────────────────

    def start(self) -> None:
        """Start the webhook and the background loop. Calling it twice is a
        no-op, so callers do not need to track the state themselves."""
        global _active_manager_ref
        if ClientSession is None:
            self._log("the 'mcp' package is missing — pip install mcp")
            self._ready.set()
            return
        if self._thread and self._thread.is_alive():
            _active_manager_ref = weakref.ref(self)
            return
        self._start_webhook()
        _active_manager_ref = weakref.ref(self)
        self._thread = threading.Thread(
            target=self._thread_main, name="stonica-mcp", daemon=True
        )
        self._thread.start()
        self._log(
            f"bridge starting — {len(self._servers)} server(s), "
            f"events on 127.0.0.1:{self._actual_port or '?'}"
        )

    def stop(self, timeout: float = 6.0) -> None:
        """Ask the loop to shut down and close the webhook. Safe on a manager
        that was never started."""
        global _active_manager_ref
        self._shutdown.set()
        if _active_manager_ref is not None and _active_manager_ref() is self:
            _active_manager_ref = None
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=timeout)
        if self._httpd is not None:
            try:
                self._httpd.shutdown()
                self._httpd.server_close()
            except Exception:
                pass
            self._httpd = None

    def tool_declarations(self, wait: float = 0.0) -> list[dict]:
        """Gemini function declarations for every connected MCP tool."""
        if wait > 0 and not self._ready.is_set() and not self._ready.wait(wait):
            self._log(f"tools not ready after {wait:.0f}s — continuing without them")
        with self._lock:
            return [dict(decl) for decl in self._declarations]

    def owns(self, name: str) -> bool:
        """True when ``name`` belongs to a declaration this bridge produced."""
        return str(name or "").startswith("mcp__")

    def call_tool(
        self, full_name: str, arguments: dict | None, timeout: float = 90.0
    ) -> str:
        """Run one MCP tool by its namespaced name and return text for the
        model. Never raises: failures come back as a readable message."""
        with self._lock:
            entry = self._tool_map.get(full_name)
            if entry is None:
                fixed = _alias_tool_name(full_name)
                if fixed != full_name:
                    full_name = fixed
                    entry = self._tool_map.get(full_name)
        if entry is None:
            return f"Unknown MCP tool: {full_name}"
        state, original = entry
        if not self._tool_allowed(state, original):
            if state.read_only and self._looks_writeful(original):
                return (
                    f"MCP tool '{original}' is a write action and this server is "
                    f"read-only. Refusing to run it."
                )
            return f"MCP tool '{original}' is not enabled for this server."
        if state.session is None or self._loop is None:
            return f"The '{state.name}' MCP server is not connected" + (
                f": {state.error}" if state.error else "."
            )

        future = asyncio.run_coroutine_threadsafe(
            self._call_async(state, original, dict(arguments or {})), self._loop
        )
        try:
            return future.result(timeout=timeout)
        except TimeoutError:
            future.cancel()
            return f"MCP tool '{original}' timed out after {timeout:.0f}s."
        except Exception as exc:
            self._log(f"{state.name}/{original} failed: {exc}")
            return f"MCP tool '{original}' failed: {exc}"

    def call_internal_tool(
        self,
        server: str,
        tool: str,
        arguments: dict | None = None,
        timeout: float = 30.0,
    ) -> str:
        """Call a server tool that is deliberately NOT shown to the model.

        Built-in actions (browser_control) use this for fixed helper calls on
        the same live connection - e.g. Playwright's browser_evaluate to scroll
        the Playwright tab or read its text. The allowlist still decides what
        the model can call; helpers only bypass ``allow_tools``, never
        ``read_only`` or ``exclude_tools``.
        """
        with self._lock:
            state = self._servers.get(server)
            original = ""
            if state is not None:
                original = next(
                    (
                        str(getattr(t, "name", "") or "")
                        for t in state.tools
                        if str(getattr(t, "name", "") or "") == tool
                    ),
                    "",
                )
        if state is None or not original:
            return f"Unknown MCP tool: {server}/{tool}"
        config = getattr(state, "config", None) or {}
        excluded = config.get("exclude_tools") or []
        if isinstance(excluded, str):
            excluded = [excluded]
        if original.lower() in {
            str(x).strip().lower() for x in excluded if str(x).strip()
        }:
            return f"MCP tool '{original}' is not enabled for this server."
        if state.read_only and self._looks_writeful(original):
            return (
                f"MCP tool '{original}' is a write action and this server is "
                f"read-only. Refusing to run it."
            )
        if state.session is None or self._loop is None:
            return f"The '{state.name}' MCP server is not connected" + (
                f": {state.error}" if state.error else "."
            )
        future = asyncio.run_coroutine_threadsafe(
            self._call_async(state, original, dict(arguments or {})),
            self._loop,
        )
        try:
            return future.result(timeout=timeout)
        except TimeoutError:
            future.cancel()
            return f"MCP tool '{original}' timed out after {timeout:.0f}s."
        except Exception as exc:
            self._log(f"{state.name}/{original} failed: {exc}")
            return f"MCP tool '{original}' failed: {exc}"

    def status(self) -> str:
        """Compact per-server state, used by ``/health`` and the boot log."""
        lines = []
        for state in self._servers.values():
            if not state.enabled:
                lines.append(f"{state.name}: disabled")
            elif state.session is not None:
                lines.append(f"{state.name}: connected ({len(state.tools)} tools)")
            else:
                lines.append(f"{state.name}: {state.error or 'starting'}")
        return "; ".join(lines) or "no MCP servers configured"

    # ── read-only guard ─────────────────────────────────────────────────────

    @staticmethod
    def _looks_writeful(tool_name: str) -> bool:
        tokens = [t for t in re.split(r"[^a-z0-9]+", (tool_name or "").lower()) if t]
        return any(token in _WRITE_TOKENS for token in tokens)

    def _tool_allowed(self, state: "_ServerState", tool_name: str) -> bool:
        """True when this tool may be shown to the model and called.

        ``allow_tools`` is an allowlist (when present, nothing else exists),
        ``exclude_tools`` is a denylist, and read-only still blocks anything
        that looks like a write. Keys are case-insensitive.
        """
        name = (tool_name or "").strip().lower()
        config = getattr(state, "config", None) or {}

        def names(key: str) -> set[str]:
            raw = config.get(key) or []
            if isinstance(raw, str):
                raw = [raw]
            return {
                str(item).strip().lower()
                for item in raw
                if str(item).strip()
            }

        allow = names("allow_tools")
        if allow and name not in allow:
            return False
        if name in names("exclude_tools"):
            return False
        return not (state.read_only and self._looks_writeful(tool_name))

    # ── webhook ─────────────────────────────────────────────────────────────

    def _start_webhook(self) -> None:
        if self._httpd is not None:
            return
        requested = int((self._config.get("webhook") or {}).get("port") or 8770)
        last_error: Exception | None = None
        # 8771 belongs to the WhatsApp sidecar; taking it when the preferred
        # port is busy would make the sidecar fail to start with EADDRINUSE.
        candidates = [requested] + [
            p for p in range(requested + 1, requested + 12) if p != 8771
        ]
        for port in candidates:
            try:
                httpd = ThreadingHTTPServer(("127.0.0.1", port), _WebhookHandler)
                httpd.manager = self  # type: ignore[attr-defined]
                httpd.daemon_threads = True
                self._httpd = httpd
                self._actual_port = port
                break
            except OSError as exc:
                last_error = exc
                continue
        if self._httpd is None:
            self._log(f"webhook could not start on port {requested}: {last_error}")
            return
        self._http_thread = threading.Thread(
            target=self._httpd.serve_forever, name="stonica-mcp-webhook", daemon=True
        )
        self._http_thread.start()

    def _handle_event(self, event: dict) -> None:
        event_type = str(event.get("type") or "").strip().lower()
        try:
            if event_type == "qr":
                # WhatsApp rotates the QR every ~20s. Open the image once, then
                # just keep the file current: popping the viewer back to the
                # front every few seconds would fight whatever the user is doing.
                now = time.monotonic()
                first = (now - self._qr_last_open) > 300.0
                if first:
                    self._open_qr(str(event.get("path") or ""))
                    self._qr_last_open = now
                self._emit(
                    {
                        "type": "qr",
                        "text": (
                            "WhatsApp linking QR is ready — scan it from your phone "
                            "(config/whatsapp_web/qr.png if the window closed)."
                            if first
                            else "WhatsApp QR refreshed — still waiting for the scan."
                        ),
                        "path": event.get("path"),
                        "silent": not first,
                    }
                )
                return
            if event_type == "status":
                state = str(event.get("state") or "").strip() or "unknown"
                name = str(event.get("name") or "WhatsApp")
                self._emit(
                    {
                        "type": "status",
                        "text": f"{name}: {state}",
                        "state": state,
                        "name": name,
                        "silent": True,
                    }
                )
                return
            if event_type != "message":
                self._log(f"ignored event type: {event_type or '(missing)'}")
                return
            self._handle_message(event)
        except Exception as exc:
            self._log(f"event handler error: {exc}")
            traceback.print_exc()

    def _handle_message(self, event: dict) -> None:
        notify_cfg = self.notifications_config()
        if not notify_cfg.get("enabled", True):
            self._log("notification skipped: notifications disabled")
            return
        if event.get("from_me"):
            return
        if event.get("is_status"):
            return
        chat_id = str(event.get("chat_id") or "")
        chat_name = str(event.get("chat_name") or chat_id or "Chat")
        mute = {
            str(m).strip().lower()
            for m in (notify_cfg.get("mute") or [])
            if str(m).strip()
        }
        if chat_id.lower() in mute or chat_name.lower() in mute:
            return
        if (
            event.get("is_group")
            and str(notify_cfg.get("groups") or "notify").lower() == "ignore"
        ):
            return

        msg_id = str(event.get("id") or "")
        if msg_id:
            with self._lock:
                if msg_id in self._seen:
                    return
                self._seen[msg_id] = time.time()
                while len(self._seen) > 600:
                    self._seen.popitem(last=False)

        quiet = self._in_quiet_hours(str(notify_cfg.get("quiet_hours") or ""))
        if not quiet:
            now = time.monotonic()
            # Sliding one-minute window: drop timestamps older than 60 s.
            while self._notify_times and now - self._notify_times[0] > 60.0:
                self._notify_times.popleft()
            limit = max(1, int(notify_cfg.get("max_per_minute") or 6))
            if len(self._notify_times) >= limit:
                self._log("notification skipped: rate limit")
                return
            self._notify_times.append(now)

        sender = str(event.get("sender_name") or event.get("sender") or chat_name)
        body = re.sub(r"\s+", " ", str(event.get("body") or "")).strip()
        if not body:
            body = "[media message]"
        body = body[:300]
        label = (
            f"{chat_name} — {sender}"
            if event.get("is_group") and sender != chat_name
            else sender
        )
        text = f"WhatsApp — {label}: {body}"
        self._emit(
            {
                "type": "message",
                "text": text,
                "sender": sender,
                "body": body,
                "chat_id": chat_id,
                "chat_name": chat_name,
                "is_group": bool(event.get("is_group")),
                "silent": quiet,
                "event_id": msg_id,
            }
        )

    def _emit(self, event: dict) -> None:
        try:
            self._notify_cb(event)
        except Exception as exc:
            self._log(f"notify callback failed: {exc}")

    def _open_qr(self, path: str) -> None:
        if not path:
            return
        try:
            resolved = Path(path).resolve()
            allowed = (self.base_dir / "config" / "whatsapp_web").resolve()
            if allowed not in resolved.parents and resolved.parent != allowed:
                self._log("refused to open QR outside config/whatsapp_web")
                return
            if not resolved.exists():
                return
            if sys.platform == "win32":
                os.startfile(str(resolved))  # type: ignore[attr-defined]
            elif sys.platform == "darwin":
                subprocess.Popen(["open", str(resolved)])
            else:
                subprocess.Popen(["xdg-open", str(resolved)])
        except Exception as exc:
            self._log(f"could not open QR: {exc}")

    @staticmethod
    def _in_quiet_hours(spec: str) -> bool:
        spec = (spec or "").strip()
        if not spec or "-" not in spec:
            return False
        try:
            start_s, end_s = [s.strip() for s in spec.split("-", 1)]
            start = datetime.strptime(start_s, "%H:%M").time()
            end = datetime.strptime(end_s, "%H:%M").time()
        except ValueError:
            return False
        now = datetime.now().time()
        if start <= end:
            return start <= now < end
        return now >= start or now < end

    # ── asyncio loop ────────────────────────────────────────────────────────

    def _thread_main(self) -> None:
        loop = asyncio.new_event_loop()
        self._loop = loop
        asyncio.set_event_loop(loop)
        try:
            loop.run_until_complete(self._supervise())
        except Exception as exc:
            self._log(f"loop crashed: {exc}")
            traceback.print_exc()
        finally:
            self._ready.set()
            # Shutting down a loop that a cancelled task already tore down can
            # raise; the loop is being discarded either way.
            with contextlib.suppress(Exception):
                loop.close()
            self._loop = None

    async def _supervise(self) -> None:
        for state in self._servers.values():
            if state.enabled:
                self._start_server(state)
        # Give the first round a bounded chance so _build_config can include
        # the tools. A slow or broken server must not hold the boot forever.
        deadline = time.monotonic() + 20.0
        while time.monotonic() < deadline:
            if all(
                (state.connected and state.connected.is_set())
                for state in self._servers.values()
                if state.enabled
            ):
                break
            await asyncio.sleep(0.25)
        self._ready.set()
        with self._lock:
            self._rebuild_declarations()
        self._log(
            f"ready — {len(self._declarations)} read-only tool(s): "
            + ", ".join(sorted(d["name"] for d in self._declarations))[:400]
        )

        while not self._shutdown.is_set():
            await asyncio.sleep(1.0)
            now = time.monotonic()
            for state in self._servers.values():
                if not state.enabled:
                    continue
                if (state.task is None or state.task.done()) and (
                    now - state.last_attempt >= 20.0
                ):
                    self._start_server(state)
        for state in self._servers.values():
            if state.stop is not None:
                state.stop.set()
        tasks = [s.task for s in self._servers.values() if s.task is not None]
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)

    def _start_server(self, state: _ServerState) -> None:
        state.last_attempt = time.monotonic()
        state.connected = asyncio.Event()
        state.stop = asyncio.Event()
        state.task = asyncio.create_task(self._serve_server(state))

    async def _serve_server(self, state: _ServerState) -> None:
        server_cfg = state.config
        command = str(server_cfg.get("command") or "").strip()
        if command in ("python", "python3"):
            command = sys.executable
        args = [str(a) for a in (server_cfg.get("args") or [])]
        args = _with_extension_profile(args)
        cwd = server_cfg.get("cwd")
        cwd_path = (self.base_dir / str(cwd)).resolve() if cwd else self.base_dir
        env = os.environ.copy()
        env.update({str(k): str(v) for k, v in (server_cfg.get("env") or {}).items()})
        env.update(
            {
                "STONICA_MCP_TOKEN": self.token,
                "STONICA_MCP_SERVER": state.name,
                "STONICA_BASE_DIR": str(self.base_dir),
                "PYTHONUNBUFFERED": "1",
                "PYTHONIOENCODING": "utf-8",
            }
        )
        if self._actual_port:
            env["STONICA_MCP_WEBHOOK"] = f"http://127.0.0.1:{self._actual_port}/event"
        timeout = float(server_cfg.get("timeout") or 25.0)

        try:
            # Remote servers (URL-based) speak Streamable HTTP; local servers
            # (whatsapp) speak stdio over a spawned process.
            if str(server_cfg.get("url") or "").strip():
                stream_cm: Any = streamablehttp_client(
                    str(server_cfg.get("url")).rstrip("/"),
                    headers={
                        "MCP-Protocol-Version": "2025-06-18",
                        "Accept": "application/json, text/event-stream",
                    },
                    timeout=timeout,
                )
            else:
                stream_cm = stdio_client(
                    StdioServerParameters(
                        command=command, args=args, env=env, cwd=str(cwd_path)
                    )
                )
            async with stream_cm as streams:
                read_stream, write_stream = streams[0], streams[1]
                async with ClientSession(read_stream, write_stream) as session:
                    await asyncio.wait_for(session.initialize(), timeout=timeout)
                    listed = await asyncio.wait_for(
                        session.list_tools(), timeout=timeout
                    )
                    state.session = session
                    state.tools = list(getattr(listed, "tools", None) or [])
                    state.error = ""
                    state.connected.set()  # type: ignore[union-attr]
                    with self._lock:
                        self._rebuild_declarations()
                    self._log(f"{state.name}: connected ({len(state.tools)} tools)")
                    await state.stop.wait()  # type: ignore[union-attr]
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            detail = _exception_detail(exc)
            state.error = detail
            self._log(f"{state.name}: failed — {detail}")
        finally:
            state.session = None
            state.tools = []
            if state.connected is not None:
                state.connected.set()
            with self._lock:
                self._rebuild_declarations()

    async def _call_async(self, state: _ServerState, tool_name: str, args: dict) -> str:
        if state.session is None:
            return f"The '{state.name}' MCP server is not connected."
        result = await state.session.call_tool(tool_name, arguments=args)
        return _format_call_result(result, tool_name)

    def _rebuild_declarations(self) -> None:
        """Caller holds self._lock."""
        declarations: list[dict] = []
        tool_map: dict[str, tuple[_ServerState, str]] = {}
        for state in self._servers.values():
            if state.session is None:
                continue
            for tool in state.tools:
                original = str(getattr(tool, "name", "") or "").strip()
                if not original:
                    continue
                if not self._tool_allowed(state, original):
                    continue
                full = _gemini_name(state.name, original)
                if full in tool_map:
                    continue
                desc = str(getattr(tool, "description", "") or "").strip()
                desc = f"[{state.name}] {desc or original}"
                declarations.append(
                    {
                        "name": full,
                        "description": desc[:900],
                        "parameters": _parameters_schema(
                            getattr(tool, "inputSchema", None)
                        ),
                    }
                )
                tool_map[full] = (state, original)
        self._declarations = sorted(declarations, key=lambda d: d["name"])
        self._tool_map = tool_map


# Convenience for scripts/tests: a manager that is already running.
def start_manager(**kwargs: Any) -> McpManager:
    manager = McpManager(**kwargs)
    manager.start()
    return manager
