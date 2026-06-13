"""SQLite database for API key management and usage tracking."""

import sqlite3
import os
import secrets
import hashlib
import time
from pathlib import Path

DB_PATH = Path(__file__).parent / "data" / "api.db"


def get_db():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(DB_PATH))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def init_db():
    conn = get_db()
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS api_keys (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            key TEXT UNIQUE NOT NULL,
            label TEXT DEFAULT '',
            email TEXT DEFAULT '',
            created_at INTEGER NOT NULL,
            is_active INTEGER DEFAULT 1
        );

        CREATE TABLE IF NOT EXISTS plans (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT UNIQUE NOT NULL,
            monthly_limit INTEGER NOT NULL,
            price_cents INTEGER NOT NULL,
            stripe_price_id TEXT DEFAULT ''
        );

        CREATE TABLE IF NOT EXISTS subscriptions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            api_key_id INTEGER NOT NULL REFERENCES api_keys(id),
            plan_id INTEGER NOT NULL REFERENCES plans(id),
            stripe_subscription_id TEXT DEFAULT '',
            current_period_start INTEGER,
            current_period_end INTEGER,
            is_active INTEGER DEFAULT 1,
            created_at INTEGER NOT NULL
        );

        CREATE TABLE IF NOT EXISTS usage_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            api_key_id INTEGER NOT NULL REFERENCES api_keys(id),
            endpoint TEXT NOT NULL,
            input_size INTEGER DEFAULT 0,
            output_size INTEGER DEFAULT 0,
            created_at INTEGER NOT NULL
        );

        CREATE TABLE IF NOT EXISTS config (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        );

        CREATE INDEX IF NOT EXISTS idx_usage_key_period
            ON usage_log(api_key_id, created_at);
        CREATE INDEX IF NOT EXISTS idx_subscriptions_key
            ON subscriptions(api_key_id);
    """)

    # Seed default plans if empty
    existing = conn.execute("SELECT COUNT(*) FROM plans").fetchone()[0]
    if existing == 0:
        conn.executemany(
            "INSERT INTO plans (name, monthly_limit, price_cents, stripe_price_id) VALUES (?, ?, ?, ?)",
            [
                ("Free", 50, 0, ""),
                ("Starter", 500, 500, ""),      # $5/mo
                ("Pro", 2000, 1000, ""),         # $10/mo
                ("Unlimited", 100000, 3000, ""), # $30/mo
            ],
        )

    # Generate a demo API key for testing
    demo = conn.execute("SELECT key FROM api_keys WHERE label='demo'").fetchone()
    if demo is None:
        api_key = "img_" + secrets.token_hex(16)
        conn.execute(
            "INSERT INTO api_keys (key, label, created_at) VALUES (?, ?, ?)",
            (api_key, "demo", int(time.time())),
        )
        print(f"  Demo API key: {api_key}")

    conn.commit()
    conn.close()


def create_api_key(label="", email=""):
    conn = get_db()
    raw_key = "img_" + secrets.token_hex(16)
    conn.execute(
        "INSERT INTO api_keys (key, label, email, created_at) VALUES (?, ?, ?, ?)",
        (raw_key, label, email, int(time.time())),
    )
    conn.commit()
    key_id = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
    conn.close()
    return raw_key, key_id


def lookup_key(raw_key):
    conn = get_db()
    row = conn.execute(
        "SELECT id, key, is_active FROM api_keys WHERE key=? AND is_active=1",
        (raw_key,),
    ).fetchone()
    conn.close()
    return dict(row) if row else None


def get_usage_in_period(api_key_id, start_ts, end_ts):
    conn = get_db()
    row = conn.execute(
        "SELECT COUNT(*) as count, COALESCE(SUM(input_size),0) as total_in FROM usage_log "
        "WHERE api_key_id=? AND created_at BETWEEN ? AND ?",
        (api_key_id, start_ts, end_ts),
    ).fetchone()
    conn.close()
    return dict(row)


def get_current_plan(api_key_id):
    conn = get_db()
    row = conn.execute(
        "SELECT p.name, p.monthly_limit, s.current_period_start, s.current_period_end "
        "FROM subscriptions s JOIN plans p ON s.plan_id=p.id "
        "WHERE s.api_key_id=? AND s.is_active=1 "
        "ORDER BY s.id DESC LIMIT 1",
        (api_key_id,),
    ).fetchone()
    conn.close()
    return dict(row) if row else None

def get_usage_stats(api_key_id, start_ts, end_ts):
    """Get detailed usage statistics broken down by endpoint and day."""
    conn = get_db()
    # Total stats
    total = conn.execute(
        "SELECT COUNT(*) as total_requests, COALESCE(SUM(input_size),0) as total_input_bytes, "
        "COALESCE(SUM(output_size),0) as total_output_bytes FROM usage_log "
        "WHERE api_key_id=? AND created_at BETWEEN ? AND ?",
        (api_key_id, start_ts, end_ts),
    ).fetchone()
    # Breakdown by endpoint
    by_endpoint = conn.execute(
        "SELECT endpoint, COUNT(*) as count, COALESCE(SUM(input_size),0) as total_in_bytes, "
        "COALESCE(SUM(output_size),0) as total_out_bytes FROM usage_log "
        "WHERE api_key_id=? AND created_at BETWEEN ? AND ? "
        "GROUP BY endpoint ORDER BY count DESC",
        (api_key_id, start_ts, end_ts),
    ).fetchall()
    # Daily breakdown (last 7 days)
    daily = conn.execute(
        "SELECT DATE(created_at, 'unixepoch') as day, COUNT(*) as count, "
        "COALESCE(SUM(input_size),0) as bytes FROM usage_log "
        "WHERE api_key_id=? AND created_at BETWEEN ? AND ? "
        "GROUP BY day ORDER BY day DESC LIMIT 30",
        (api_key_id, start_ts, end_ts),
    ).fetchall()
    conn.close()
    return {
        "total_requests": total["total_requests"],
        "total_input_bytes": total["total_input_bytes"],
        "total_output_bytes": total["total_output_bytes"],
        "by_endpoint": [dict(r) for r in by_endpoint],
        "daily": [dict(r) for r in daily],
    }

def log_usage(api_key_id, endpoint, input_size, output_size):
    conn = get_db()
    conn.execute(
        "INSERT INTO usage_log (api_key_id, endpoint, input_size, output_size, created_at) "
        "VALUES (?, ?, ?, ?, ?)",
        (api_key_id, endpoint, input_size, output_size, int(time.time())),
    )
    conn.commit()
    conn.close()


def set_stripe_price_id(plan_name, price_id):
    conn = get_db()
    conn.execute("UPDATE plans SET stripe_price_id=? WHERE name=?", (price_id, plan_name))
    conn.commit()
    conn.close()


def get_plan_by_name(name):
    conn = get_db()
    row = conn.execute("SELECT * FROM plans WHERE name=?", (name,)).fetchone()
    conn.close()
    return dict(row) if row else None


def get_all_plans():
    conn = get_db()
    rows = conn.execute("SELECT * FROM plans ORDER BY price_cents").fetchall()
    conn.close()
    return [dict(r) for r in rows]


def activate_subscription(api_key_id, plan_name, stripe_sub_id="", period_start=0, period_end=0):
    conn = get_db()
    plan = conn.execute("SELECT id FROM plans WHERE name=?", (plan_name,)).fetchone()
    if not plan:
        conn.close()
        return False
    conn.execute(
        "INSERT INTO subscriptions (api_key_id, plan_id, stripe_subscription_id, "
        "current_period_start, current_period_end, is_active, created_at) "
        "VALUES (?, ?, ?, ?, ?, 1, ?)",
        (api_key_id, plan["id"], stripe_sub_id, period_start, period_end, int(time.time())),
    )
    conn.commit()
    conn.close()
    return True

def get_or_create_rapidapi_key():
    """Get or create a shared API key for RapidAPI proxy traffic."""
    conn = get_db()
    row = conn.execute("SELECT id, key FROM api_keys WHERE label='rapidapi'").fetchone()
    if row:
        conn.close()
        return row["id"]
    raw_key = "rapidapi_" + secrets.token_hex(16)
    conn.execute(
        "INSERT INTO api_keys (key, label, created_at) VALUES (?, ?, ?)",
        (raw_key, "rapidapi", int(time.time())),
    )
    conn.commit()
    key_id = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
    conn.close()
    return key_id
