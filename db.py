"""SQLite helpers and schema."""
import sqlite3
from datetime import datetime, timezone

from flask import current_app, g

SCHEMA = """
CREATE TABLE IF NOT EXISTS merchants (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    business_name TEXT NOT NULL,
    email TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,
    api_key TEXT NOT NULL UNIQUE,
    webhook_url TEXT NOT NULL DEFAULT '',
    webhook_secret TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS payment_links (
    id TEXT PRIMARY KEY,
    merchant_id INTEGER NOT NULL REFERENCES merchants(id) ON DELETE CASCADE,
    title TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    amount INTEGER NOT NULL,              -- paise
    active INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS transactions (
    id TEXT PRIMARY KEY,
    merchant_id INTEGER NOT NULL REFERENCES merchants(id) ON DELETE CASCADE,
    link_id TEXT,
    amount INTEGER NOT NULL,              -- paise
    currency TEXT NOT NULL DEFAULT 'INR',
    method TEXT NOT NULL,
    provider TEXT,
    status TEXT NOT NULL,                 -- success | failed | blocked | pending
    fail_reason TEXT NOT NULL DEFAULT '',
    customer_name TEXT NOT NULL DEFAULT '',
    customer_email TEXT NOT NULL DEFAULT '',
    customer_city TEXT NOT NULL DEFAULT '',
    ip TEXT NOT NULL DEFAULT '',
    instrument TEXT NOT NULL DEFAULT '',  -- masked only, never a full card number
    risk_score INTEGER NOT NULL DEFAULT 0,
    risk_level TEXT NOT NULL DEFAULT 'low',
    risk_reasons TEXT NOT NULL DEFAULT '[]',
    route_note TEXT NOT NULL DEFAULT '',
    scenario TEXT NOT NULL DEFAULT '',
    fee INTEGER NOT NULL DEFAULT 0,
    latency_ms INTEGER NOT NULL DEFAULT 0,
    refunded INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_txn_m_time ON transactions(merchant_id, created_at);
CREATE INDEX IF NOT EXISTS idx_txn_m_status ON transactions(merchant_id, status);
CREATE INDEX IF NOT EXISTS idx_txn_time ON transactions(created_at);
CREATE INDEX IF NOT EXISTS idx_txn_email ON transactions(merchant_id, customer_email, created_at);
CREATE INDEX IF NOT EXISTS idx_txn_ip ON transactions(merchant_id, ip, created_at);

CREATE TABLE IF NOT EXISTS refunds (
    id TEXT PRIMARY KEY,
    txn_id TEXT NOT NULL REFERENCES transactions(id) ON DELETE CASCADE,
    merchant_id INTEGER NOT NULL,
    amount INTEGER NOT NULL,
    reason TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS webhook_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    merchant_id INTEGER NOT NULL,
    event TEXT NOT NULL,
    txn_id TEXT,
    status TEXT NOT NULL,                 -- queued | delivered | failed | skipped
    response_code INTEGER,
    created_at TEXT NOT NULL
);
"""


def utcnow():
    return datetime.now(timezone.utc).replace(tzinfo=None, microsecond=0)


def fmt(dt):
    return dt.strftime("%Y-%m-%d %H:%M:%S")


def connect(path):
    con = sqlite3.connect(path, timeout=15)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("PRAGMA foreign_keys=ON")
    return con


def get_db():
    if "db" not in g:
        g.db = connect(current_app.config["DATABASE"])
    return g.db


def close_db(_exc=None):
    con = g.pop("db", None)
    if con is not None:
        con.close()


def init_db():
    con = get_db()
    con.executescript(SCHEMA)
    con.commit()


def query(sql, args=(), one=False):
    cur = get_db().execute(sql, args)
    rows = cur.fetchall()
    cur.close()
    if one:
        return rows[0] if rows else None
    return rows


def execute(sql, args=()):
    con = get_db()
    cur = con.execute(sql, args)
    con.commit()
    return cur
