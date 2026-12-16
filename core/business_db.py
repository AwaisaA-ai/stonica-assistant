"""
The CRM: clients, notes, quotes, projects, follow-ups and drafts in SQLite.

Money and dates are stored as the user typed them; the assistant is told never
to invent a number that is not in a row. Everything is one small database under
data/business.db, so it can be backed up by copying one file.
"""

from __future__ import annotations

import sqlite3
import threading
from datetime import datetime, timedelta
from pathlib import Path

_DB = Path(__file__).resolve().parent.parent / "data" / "business.db"
_LOCK = threading.RLock()

_SCHEMA = """
CREATE TABLE IF NOT EXISTS clients (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE,
    phone TEXT DEFAULT '',
    email TEXT DEFAULT '',
    company TEXT DEFAULT '',
    tags TEXT DEFAULT '',
    created TEXT NOT NULL,
    updated TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS notes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    client_id INTEGER,
    body TEXT NOT NULL,
    created TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS quotes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    client_id INTEGER,
    title TEXT NOT NULL,
    amount TEXT DEFAULT '',
    currency TEXT DEFAULT '',
    status TEXT DEFAULT 'draft',
    detail TEXT DEFAULT '',
    created TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS projects (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    client_id INTEGER,
    title TEXT NOT NULL,
    status TEXT DEFAULT 'active',
    detail TEXT DEFAULT '',
    created TEXT NOT NULL,
    delivered TEXT DEFAULT ''
);
CREATE TABLE IF NOT EXISTS followups (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    client_id INTEGER,
    what TEXT NOT NULL,
    due TEXT DEFAULT '',
    done INTEGER DEFAULT 0,
    created TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS drafts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    client_id INTEGER,
    chat TEXT DEFAULT '',
    body TEXT NOT NULL,
    status TEXT DEFAULT 'pending',
    created TEXT NOT NULL,
    sent TEXT DEFAULT ''
);
CREATE TABLE IF NOT EXISTS invoices (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    client_id INTEGER,
    invoice_number TEXT NOT NULL,
    amount TEXT DEFAULT '',
    currency TEXT DEFAULT 'PKR',
    status TEXT DEFAULT 'unpaid',
    due_date TEXT DEFAULT '',
    issued_date TEXT NOT NULL,
    paid_date TEXT DEFAULT '',
    detail TEXT DEFAULT '',
    created TEXT NOT NULL
);
"""


def _now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M")


def _connect() -> sqlite3.Connection:
    _DB.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(_DB), timeout=10)
    conn.row_factory = sqlite3.Row
    conn.executescript(_SCHEMA)
    return conn


def _client(conn: sqlite3.Connection, name: str) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM clients WHERE lower(name) = lower(?)", ((name or "").strip(),)
    ).fetchone()


def upsert_client(name: str, **fields) -> dict:
    name = (name or "").strip()
    if not name:
        return {"ok": False, "error": "a client needs a name"}
    with _LOCK:
        conn = _connect()
        row = _client(conn, name)
        if row is None:
            cursor = conn.execute(
                "INSERT INTO clients (name, phone, email, company, tags, created, updated) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    name,
                    fields.get("phone", ""), fields.get("email", ""),
                    fields.get("company", ""), fields.get("tags", ""),
                    _now(), _now(),
                ),
            )
            client_id = cursor.lastrowid
            created = True
        else:
            client_id = row["id"]
            conn.execute(
                "UPDATE clients SET phone=?, email=?, company=?, tags=?, updated=? WHERE id=?",
                (
                    fields.get("phone", row["phone"]), fields.get("email", row["email"]),
                    fields.get("company", row["company"]), fields.get("tags", row["tags"]),
                    _now(), client_id,
                ),
            )
            created = False
        conn.commit()
        conn.close()
        return {"ok": True, "id": client_id, "created": created, "name": name}


def get_client(name: str) -> dict | None:
    with _LOCK:
        conn = _connect()
        row = _client(conn, name)
        if row is None:
            conn.close()
            return None
        client = dict(row)
        client["notes"] = [
            dict(r) for r in conn.execute(
                "SELECT * FROM notes WHERE client_id=? ORDER BY id DESC", (row["id"],)
            ).fetchall()
        ]
        client["quotes"] = [
            dict(r) for r in conn.execute(
                "SELECT * FROM quotes WHERE client_id=? ORDER BY id DESC", (row["id"],)
            ).fetchall()
        ]
        client["projects"] = [
            dict(r) for r in conn.execute(
                "SELECT * FROM projects WHERE client_id=? ORDER BY id DESC", (row["id"],)
            ).fetchall()
        ]
        client["followups"] = [
            dict(r) for r in conn.execute(
                "SELECT * FROM followups WHERE client_id=? ORDER BY id DESC", (row["id"],)
            ).fetchall()
        ]
        conn.close()
        return client


def list_clients(query: str = "") -> list[dict]:
    with _LOCK:
        conn = _connect()
        if query:
            rows = conn.execute(
                "SELECT * FROM clients WHERE name LIKE ? OR company LIKE ? ORDER BY name",
                (f"%{query}%", f"%{query}%"),
            ).fetchall()
        else:
            rows = conn.execute("SELECT * FROM clients ORDER BY name").fetchall()
        conn.close()
        return [dict(r) for r in rows]


def add_note(name: str, body: str) -> dict:
    client = upsert_client(name)
    if not client.get("ok"):
        return client
    with _LOCK:
        conn = _connect()
        conn.execute(
            "INSERT INTO notes (client_id, body, created) VALUES (?, ?, ?)",
            (client["id"], body.strip(), _now()),
        )
        conn.commit()
        conn.close()
    return {"ok": True, "client": name, "note": body.strip()}


def add_quote(name: str, title: str, amount: str = "", currency: str = "", detail: str = "") -> dict:
    client = upsert_client(name)
    if not client.get("ok"):
        return client
    with _LOCK:
        conn = _connect()
        cursor = conn.execute(
            "INSERT INTO quotes (client_id, title, amount, currency, detail, created) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (client["id"], title.strip(), str(amount).strip(), currency.strip(), detail.strip(), _now()),
        )
        conn.commit()
        quote_id = cursor.lastrowid
        conn.close()
    return {"ok": True, "id": quote_id, "client": name, "amount": amount}


def add_project(name: str, title: str, detail: str = "", status: str = "active") -> dict:
    client = upsert_client(name)
    if not client.get("ok"):
        return client
    with _LOCK:
        conn = _connect()
        cursor = conn.execute(
            "INSERT INTO projects (client_id, title, status, detail, created) "
            "VALUES (?, ?, ?, ?, ?)",
            (client["id"], title.strip(), status, detail.strip(), _now()),
        )
        conn.commit()
        project_id = cursor.lastrowid
        conn.close()
    return {"ok": True, "id": project_id, "client": name, "project": title}


def add_followup(name: str, what: str, due: str = "") -> dict:
    client = upsert_client(name)
    if not client.get("ok"):
        return client
    with _LOCK:
        conn = _connect()
        cursor = conn.execute(
            "INSERT INTO followups (client_id, what, due, created) VALUES (?, ?, ?, ?)",
            (client["id"], what.strip(), due.strip(), _now()),
        )
        conn.commit()
        followup_id = cursor.lastrowid
        conn.close()
    return {"ok": True, "id": followup_id, "client": name, "what": what}


def list_followups(due_only: bool = False) -> list[dict]:
    with _LOCK:
        conn = _connect()
        sql = (
            "SELECT f.*, c.name AS client FROM followups f "
            "JOIN clients c ON c.id = f.client_id"
        )
        params = ()
        if due_only:
            sql += " WHERE f.done = 0 AND (f.due = '' OR f.due <= ?)"
            params = (datetime.now().strftime("%Y-%m-%d"),)
        sql += " ORDER BY f.done, f.due, f.id"
        rows = conn.execute(sql, params).fetchall()
        conn.close()
        return [dict(r) for r in rows]


def complete_followup(followup_id: int) -> bool:
    with _LOCK:
        conn = _connect()
        conn.execute("UPDATE followups SET done=1 WHERE id=?", (followup_id,))
        conn.commit()
        conn.close()
    return True


def create_draft(name: str, body: str, chat: str = "") -> dict:
    client = upsert_client(name)
    if not client.get("ok"):
        return client
    with _LOCK:
        conn = _connect()
        cursor = conn.execute(
            "INSERT INTO drafts (client_id, chat, body, created) VALUES (?, ?, ?, ?)",
            (client["id"], chat.strip(), body.strip(), _now()),
        )
        conn.commit()
        draft_id = cursor.lastrowid
        conn.close()
    return {"ok": True, "id": draft_id, "client": name, "body": body.strip()}


def get_draft(draft_id: int) -> dict | None:
    with _LOCK:
        conn = _connect()
        row = conn.execute(
            "SELECT d.*, c.name AS client FROM drafts d JOIN clients c ON c.id=d.client_id "
            "WHERE d.id=?",
            (draft_id,),
        ).fetchone()
        conn.close()
        return dict(row) if row else None


def mark_draft_sent(draft_id: int) -> bool:
    with _LOCK:
        conn = _connect()
        conn.execute(
            "UPDATE drafts SET status='sent', sent=? WHERE id=?", (_now(), draft_id)
        )
        conn.commit()
        conn.close()
    return True


def add_invoice(client_name: str, amount: str, currency: str = "PKR",
                due_date: str = "", detail: str = "", invoice_number: str = "") -> dict:
    client = upsert_client(client_name)
    if not client.get("ok"):
        return client
    if not invoice_number:
        invoice_number = f"INV-{client['id']:04d}"
    issued = _now().split(" ")[0]
    with _LOCK:
        conn = _connect()
        cursor = conn.execute(
            "INSERT INTO invoices (client_id, invoice_number, amount, currency, status, "
            "due_date, issued_date, detail, created) "
            "VALUES (?, ?, ?, ?, 'unpaid', ?, ?, ?, ?)",
            (client["id"], invoice_number, str(amount).strip(), currency.strip(),
             due_date.strip(), issued, detail.strip(), _now()),
        )
        conn.commit()
        invoice_id = cursor.lastrowid
        conn.close()
    return {"ok": True, "id": invoice_id, "client": client_name,
            "invoice_number": invoice_number, "amount": amount}


def list_invoices(status: str = "") -> list[dict]:
    with _LOCK:
        conn = _connect()
        sql = (
            "SELECT i.*, c.name AS client FROM invoices i "
            "JOIN clients c ON c.id = i.client_id"
        )
        params = ()
        if status:
            sql += " WHERE i.status = ?"
            params = (status,)
        sql += " ORDER BY i.created DESC"
        rows = conn.execute(sql, params).fetchall()
        conn.close()
        return [dict(r) for r in rows]


def get_invoice(invoice_id: int) -> dict | None:
    with _LOCK:
        conn = _connect()
        row = conn.execute(
            "SELECT i.*, c.name AS client, c.phone, c.email, c.company "
            "FROM invoices i JOIN clients c ON c.id = i.client_id WHERE i.id=?",
            (invoice_id,),
        ).fetchone()
        conn.close()
        return dict(row) if row else None


def mark_invoice_paid(invoice_id: int) -> bool:
    with _LOCK:
        conn = _connect()
        conn.execute(
            "UPDATE invoices SET status='paid', paid_date=? WHERE id=?",
            (_now(), invoice_id),
        )
        conn.commit()
        conn.close()
    return True


def stats() -> dict:
    with _LOCK:
        conn = _connect()
        out = {}
        for table in ("clients", "notes", "quotes", "projects", "followups", "drafts", "invoices"):
            out[table] = conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
        conn.close()
        return out


def export_rows() -> dict[str, list[dict]]:
    with _LOCK:
        conn = _connect()
        out = {}
        for table in ("clients", "notes", "quotes", "projects", "followups", "drafts"):
            out[table] = [dict(r) for r in conn.execute(f"SELECT * FROM {table}").fetchall()]
        conn.close()
        return out
