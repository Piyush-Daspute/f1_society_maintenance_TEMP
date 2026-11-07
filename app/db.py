import os
import sqlite3
from pathlib import Path

DB_PATH = os.getenv("DB_PATH") or str(Path(__file__).resolve().parent.parent / "society.db")

SCHEMA = """
CREATE TABLE IF NOT EXISTS flats (
  id INTEGER PRIMARY KEY, flat_number TEXT UNIQUE NOT NULL, floor INTEGER NOT NULL,
  owner_name TEXT NOT NULL DEFAULT '', email TEXT NOT NULL DEFAULT '', phone TEXT NOT NULL DEFAULT '',
  is_rented INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS payments (
  id INTEGER PRIMARY KEY, flat_id INTEGER NOT NULL REFERENCES flats(id),
  receipt_no TEXT, payment_date TEXT NOT NULL, amount REAL NOT NULL,
  maintenance_applied REAL NOT NULL DEFAULT 0, interest_applied REAL NOT NULL DEFAULT 0,
  interest_waived REAL NOT NULL DEFAULT 0, advance REAL NOT NULL DEFAULT 0,
  months_covered TEXT NOT NULL DEFAULT '', balance_after REAL NOT NULL DEFAULT 0,
  method TEXT NOT NULL, reference TEXT NOT NULL DEFAULT '', notes TEXT NOT NULL DEFAULT '',
  email_status TEXT NOT NULL DEFAULT 'pending', email_error TEXT NOT NULL DEFAULT '',
  email_to TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS rates (
  effective_from TEXT PRIMARY KEY, amount REAL NOT NULL, rented_amount REAL NOT NULL, interest_rate REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""


def connect():
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)  # one connection per request, never shared
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def init_db():
    conn = connect()
    with conn:
        conn.executescript(SCHEMA)
        if not conn.execute("SELECT 1 FROM rates").fetchone():
            conn.execute("INSERT INTO rates VALUES ('2026-10', 3000, 3200, 0.015)")
        if not conn.execute("SELECT 1 FROM flats").fetchone():
            for floor in range(1, 8):
                for unit in range(1, 5):
                    conn.execute(
                        "INSERT INTO flats (flat_number, floor, owner_name) VALUES (?,?,?)",
                        (f"{floor}0{unit}", floor, f"Owner {floor}0{unit}"),
                    )
    conn.close()


def get_setting(conn, key, default=""):
    row = conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    return row["value"] if row else default


def set_setting(conn, key, value):
    conn.execute("INSERT INTO settings VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, value))
