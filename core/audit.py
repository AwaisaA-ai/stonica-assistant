"""
Immutable audit log of every tool call: who asked, what ran, when, and the
result. Append-only — entries are never edited or deleted, which makes the log
suitable for compliance review and debugging.
"""

from __future__ import annotations

import json
import threading
from datetime import datetime
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
_LOG = _ROOT / "logs" / "audit.jsonl"
_LOCK = threading.RLock()


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def log_tool(tool_name: str, args: dict, result: str, ok: bool, actor: str = "user") -> None:
    """Append one audit record. Never raises — failures are silently swallowed."""
    entry = {
        "at": _now(),
        "actor": actor,
        "tool": tool_name,
        "args": args,
        "result": str(result)[:2000],
        "ok": bool(ok),
    }
    try:
        with _LOCK:
            _LOG.parent.mkdir(parents=True, exist_ok=True)
            with _LOG.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
    except Exception:
        pass


def read_audit(limit: int = 100, since: str | None = None) -> list[dict]:
    """Return the most recent audit records (newest first)."""
    if not _LOG.exists():
        return []
    records: list[dict] = []
    with _LOG.open("r", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
            except Exception:
                continue
            if since and rec.get("at", "") < since:
                continue
            records.append(rec)
    records.sort(key=lambda r: r.get("at", ""), reverse=True)
    return records[:limit]


def audit_summary() -> str:
    records = read_audit(limit=1000)
    if not records:
        return "No audit records yet."
    total = len(records)
    failed = sum(1 for r in records if not r.get("ok"))
    tools: dict[str, int] = {}
    for r in records:
        tools[r.get("tool", "?")] = tools.get(r.get("tool", "?"), 0) + 1
    top = sorted(tools.items(), key=lambda kv: kv[1], reverse=True)[:8]
    lines = [
        f"Audit: {total} tool calls, {failed} failed.",
        "Top tools:",
    ]
    lines.extend(f"- {name}: {count}" for name, count in top)
    return "\n".join(lines)
