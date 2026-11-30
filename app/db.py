"""SQLite storage: accounts (businesses), users, drafts, daily usage and an audit log."""
from __future__ import annotations

import sqlite3
from datetime import datetime, timezone

from werkzeug.security import generate_password_hash

PLAN_LIMITS = {"free": 3, "pro": 25}  # drafts per account per UTC day (demo values, not real pricing)
ROLES = ("admin", "viewer")

SCHEMA = """
CREATE TABLE IF NOT EXISTS accounts (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL UNIQUE,
    plan TEXT NOT NULL CHECK (plan IN ('free', 'pro'))
);
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY,
    account_id INTEGER NOT NULL REFERENCES accounts(id),
    username TEXT NOT NULL UNIQUE COLLATE NOCASE,
    password_hash TEXT NOT NULL,
    role TEXT NOT NULL CHECK (role IN ('admin', 'viewer')),
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS drafts (
    id INTEGER PRIMARY KEY,
    account_id INTEGER NOT NULL REFERENCES accounts(id),
    created_by INTEGER NOT NULL REFERENCES users(id),
    star_rating INTEGER NOT NULL,
    service TEXT NOT NULL,
    review_text TEXT NOT NULL,
    draft_text TEXT NOT NULL,
    retrieved TEXT NOT NULL,
    mode TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS usage (
    account_id INTEGER NOT NULL REFERENCES accounts(id),
    day TEXT NOT NULL,
    drafts INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (account_id, day)
);
CREATE TABLE IF NOT EXISTS audit (
    id INTEGER PRIMARY KEY,
    at TEXT NOT NULL,
    account_id INTEGER,
    username TEXT,
    event TEXT NOT NULL,
    detail TEXT
);
"""


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def today() -> str:
    return datetime.now(timezone.utc).date().isoformat()


def connect(path: str) -> sqlite3.Connection:
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA)
    conn.commit()


def audit(conn, event: str, username: str | None = None, account_id: int | None = None, detail: str = "") -> None:
    conn.execute("INSERT INTO audit (at, account_id, username, event, detail) VALUES (?, ?, ?, ?, ?)",
                 (now(), account_id, username, event, detail[:500]))
    conn.commit()


def create_account(conn, name: str, plan: str = "free") -> int:
    cur = conn.execute("INSERT INTO accounts (name, plan) VALUES (?, ?)", (name, plan))
    conn.commit()
    return cur.lastrowid


def create_user(conn, account_id: int, username: str, password: str, role: str) -> int:
    if role not in ROLES:
        raise ValueError("role must be admin or viewer")
    if len(password) < 12:
        raise ValueError("password must be at least 12 characters")
    cur = conn.execute(
        "INSERT INTO users (account_id, username, password_hash, role, created_at) VALUES (?, ?, ?, ?, ?)",
        (account_id, username.strip(), generate_password_hash(password, method="scrypt"), role, now()))
    conn.commit()
    return cur.lastrowid


def drafts_used_today(conn, account_id: int) -> int:
    row = conn.execute("SELECT drafts FROM usage WHERE account_id = ? AND day = ?", (account_id, today())).fetchone()
    return row["drafts"] if row else 0


def try_consume_draft(conn, account_id: int, plan: str) -> bool:
    """Atomically use one draft from today's allowance. Returns False if the plan's limit is reached."""
    limit = PLAN_LIMITS[plan]
    conn.execute("INSERT OR IGNORE INTO usage (account_id, day, drafts) VALUES (?, ?, 0)", (account_id, today()))
    cur = conn.execute("UPDATE usage SET drafts = drafts + 1 WHERE account_id = ? AND day = ? AND drafts < ?",
                       (account_id, today(), limit))
    conn.commit()
    return cur.rowcount == 1


def seed_demo(conn, admin_password: str | None, viewer_password: str | None) -> list[str]:
    """Create the sample business and its two demo users if they don't exist. Returns what was created."""
    created = []
    if not conn.execute("SELECT 1 FROM accounts WHERE name = ?", ("Northfield Roofing (sample)",)).fetchone():
        acct = create_account(conn, "Northfield Roofing (sample)", "free")
        created.append("account")
        if admin_password:
            create_user(conn, acct, "demo-admin", admin_password, "admin")
            created.append("demo-admin")
        if viewer_password:
            create_user(conn, acct, "demo-viewer", viewer_password, "viewer")
            created.append("demo-viewer")
    return created
