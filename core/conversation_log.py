"""
Persistent conversation history (SQLite).

Every user and assistant turn is written here, so "what did we talk about
yesterday" survives a compacted context, a restart and a dropped session.
"""

from __future__ import annotations

import sqlite3
import threading
from datetime import datetime, timedelta
from pathlib import Path

_DB = Path(__file__).resolve().parent.parent / "memory" / "conversations.db"
_LOCK = threading.Lock()


def _connect() -> sqlite3.Connection:
    _DB.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(_DB), timeout=10)
    conn.execute(
        "CREATE TABLE IF NOT EXISTS turns ("
        "id INTEGER PRIMARY KEY AUTOINCREMENT,"
        "ts TEXT NOT NULL,"
        "role TEXT NOT NULL,"
        "text TEXT NOT NULL,"
        "session TEXT)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_turns_ts ON turns(ts)"
    )
    return conn


def add_turn(role: str, text: str, session: str = "") -> None:
    text = (text or "").strip()
    if not text:
        return
    with _LOCK:
        try:
            conn = _connect()
            conn.execute(
                "INSERT INTO turns (ts, role, text, session) VALUES (?, ?, ?, ?)",
                (datetime.now().isoformat(timespec="seconds"), role, text, session),
            )
            conn.commit()
            conn.close()
        except Exception as exc:
            print(f"[Conversation] could not save turn: {exc}")


def list_turns(days: int = 2, limit: int = 20) -> list[dict]:
    cutoff = (datetime.now() - timedelta(days=max(0, days))).isoformat(timespec="seconds")
    with _LOCK:
        try:
            conn = _connect()
            rows = conn.execute(
                "SELECT ts, role, text FROM turns WHERE ts >= ? ORDER BY id DESC LIMIT ?",
                (cutoff, limit),
            ).fetchall()
            conn.close()
            return [
                {"ts": ts, "role": role, "text": text}
                for ts, role, text in reversed(rows)
            ]
        except Exception as exc:
            print(f"[Conversation] read failed: {exc}")
            return []


def search(query: str, limit: int = 12) -> list[dict]:
    terms = [t for t in (query or "").split() if len(t) > 1]
    if not terms:
        return list_turns(days=7, limit=limit)
    clause = " AND ".join(["text LIKE ?"] * len(terms))
    params = [f"%{term}%" for term in terms] + [limit]
    with _LOCK:
        try:
            conn = _connect()
            rows = conn.execute(
                f"SELECT ts, role, text FROM turns WHERE {clause} ORDER BY id DESC LIMIT ?",
                params,
            ).fetchall()
            conn.close()
            return [{"ts": ts, "role": role, "text": text} for ts, role, text in rows]
        except Exception:
            return []


def stats() -> dict:
    with _LOCK:
        try:
            conn = _connect()
            total = conn.execute("SELECT COUNT(*) FROM turns").fetchone()[0]
            first = conn.execute("SELECT MIN(ts) FROM turns").fetchone()[0]
            conn.close()
            return {"turns": total, "since": first or "—"}
        except Exception:
            return {"turns": 0, "since": "—"}


def format_turns(turns: list[dict]) -> str:
    return "\n".join(
        f"[{turn['ts'][:16]}] {turn['role']}: {turn['text']}" for turn in turns
    )


def save_summary(summary: str) -> None:
    if not (summary or "").strip():
        return
    with _LOCK:
        try:
            conn = _connect()
            conn.execute(
                "INSERT INTO turns (ts, role, text, session) VALUES (?, ?, ?, ?)",
                (datetime.now().isoformat(timespec="seconds"), "summary", summary, ""),
            )
            conn.commit()
            conn.close()
        except Exception:
            pass
