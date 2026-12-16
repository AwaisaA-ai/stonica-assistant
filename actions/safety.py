"""
Folder safety scopes: writable, read-only, and ask-first.

The file is config/safety.json. This is a *declaration* the assistant reads; the
enforcement lives in core/safety.py and in the individual file tools.
"""

from __future__ import annotations

import contextlib
import json
from pathlib import Path

_FILE = Path(__file__).resolve().parent.parent / "config" / "safety.json"

_DEFAULTS = {
    "writable": [str(Path.home() / "Desktop"), str(Path.home() / "Documents"), str(Path.home() / "Downloads")],
    "readonly": [],
    "ask": [],
}


def _load() -> dict:
    try:
        data = json.loads(_FILE.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            for key in _DEFAULTS:
                data.setdefault(key, list(_DEFAULTS[key]))
            return data
    except Exception:
        pass
    return {key: list(value) for key, value in _DEFAULTS.items()}


def _save(data: dict) -> None:
    _FILE.parent.mkdir(parents=True, exist_ok=True)
    _FILE.write_text(json.dumps(data, indent=2), encoding="utf-8")


def _scope_of(path: str, data: dict) -> str:
    resolved = str(Path(path).expanduser().resolve())
    for scope in ("writable", "readonly", "ask"):
        for root in data.get(scope, []):
            root_resolved = str(Path(root).expanduser().resolve())
            if resolved == root_resolved or resolved.startswith(root_resolved + "\\") or resolved.startswith(root_resolved + "/"):
                return scope
    return "ask"


def safety(parameters: dict, player=None, session_memory=None) -> str:
    action = str(parameters.get("action") or "status").strip().lower()
    path = str(parameters.get("path") or "").strip()
    paths = parameters.get("paths") or ([path] if path else [])
    data = _load()

    if action == "status":
        lines = []
        for scope in ("writable", "readonly", "ask"):
            lines.append(f"{scope.upper()}: " + (", ".join(data.get(scope, [])) or "none"))
        return "\n".join(lines)

    if action == "check":
        if not path:
            return "Which path should I check?"
        return f"{path} is in the {_scope_of(path, data)} scope."

    if action.startswith("add_") or action.startswith("remove_"):
        verb, scope = action.split("_", 1)
        if scope not in ("writable", "readonly", "ask"):
            return f"Unknown scope '{scope}'."
        targets = [str(p) for p in paths if str(p).strip()]
        if not targets:
            return "Give me at least one folder path."
        if verb == "add":
            data[scope] = list(dict.fromkeys(data.get(scope, []) + targets))
        else:
            lowered = {t.lower() for t in targets}
            data[scope] = [p for p in data.get(scope, []) if p.lower() not in lowered]
        _save(data)
        return f"{verb.title()}ed {len(targets)} path(s) to the {scope} scope."

    return f"Unknown safety action '{action}'."


TOOL = {
    "name": "safety",
    "description": (
        "Shows or edits folder safety scopes (writable, read-only, ask-first). "
        "Actions: status, check, add_writable, add_readonly, add_ask, "
        "remove_writable, remove_readonly, remove_ask."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING", "description": "The safety action."},
            "path": {"type": "STRING", "description": "A single path."},
            "paths": {"type": "ARRAY", "items": {"type": "STRING"}, "description": "Folder paths."},
        },
        "required": [],
    },
    "handler": safety,
}
