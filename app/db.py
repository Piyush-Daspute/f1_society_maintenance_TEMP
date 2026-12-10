import os
import sqlite3
from pathlib import Path

DB_PATH = os.getenv("DB_PATH") or str(Path(__file__).resolve().parent.parent / "society.db")
DATABASE_URL = os.getenv("DATABASE_URL", "").strip()

SQLITE_SCHEMA = """
CREATE TABLE IF NOT EXISTS flats (
  id INTEGER PRIMARY KEY, flat_number TEXT UNIQUE NOT NULL, floor INTEGER NOT NULL,
  owner_name TEXT NOT NULL DEFAULT '', email TEXT NOT NULL DEFAULT '', phone TEXT NOT NULL DEFAULT '',
  is_rented INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS payments (
  id INTEGER PRIMARY KEY, flat_id INTEGER NOT NULL REFERENCES flats(id),
  receipt_no TEXT, payment_date TEXT NOT NULL, amount REAL NOT NULL,
  maintenance_applied REAL NOT NULL DEFAULT 0, interest_applied REAL NOT NULL DEFAULT 0,
  interest_waived REAL NOT NULL DEFAULT 0, interest_included INTEGER NOT NULL DEFAULT 1,
  advance REAL NOT NULL DEFAULT 0,
  months_covered TEXT NOT NULL DEFAULT '', balance_after REAL NOT NULL DEFAULT 0,
  method TEXT NOT NULL, reference TEXT NOT NULL DEFAULT '', notes TEXT NOT NULL DEFAULT '',
  email_status TEXT NOT NULL DEFAULT 'pending', email_error TEXT NOT NULL DEFAULT '',
  email_to TEXT NOT NULL DEFAULT '',
  payment_type TEXT NOT NULL DEFAULT 'maintenance', receipt_reason TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS rates (
  effective_from TEXT PRIMARY KEY, amount REAL NOT NULL, rented_amount REAL NOT NULL, interest_rate REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""

POSTGRES_SCHEMA = """
CREATE TABLE IF NOT EXISTS flats (
  id BIGSERIAL PRIMARY KEY, flat_number TEXT UNIQUE NOT NULL, floor INTEGER NOT NULL,
  owner_name TEXT NOT NULL DEFAULT '', email TEXT NOT NULL DEFAULT '', phone TEXT NOT NULL DEFAULT '',
  is_rented INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS payments (
  id BIGSERIAL PRIMARY KEY, flat_id BIGINT NOT NULL REFERENCES flats(id),
  receipt_no TEXT, payment_date TEXT NOT NULL, amount DOUBLE PRECISION NOT NULL,
  maintenance_applied DOUBLE PRECISION NOT NULL DEFAULT 0,
  interest_applied DOUBLE PRECISION NOT NULL DEFAULT 0,
  interest_waived DOUBLE PRECISION NOT NULL DEFAULT 0, interest_included INTEGER NOT NULL DEFAULT 1,
  advance DOUBLE PRECISION NOT NULL DEFAULT 0,
  months_covered TEXT NOT NULL DEFAULT '', balance_after DOUBLE PRECISION NOT NULL DEFAULT 0,
  method TEXT NOT NULL, reference TEXT NOT NULL DEFAULT '', notes TEXT NOT NULL DEFAULT '',
  email_status TEXT NOT NULL DEFAULT 'pending', email_error TEXT NOT NULL DEFAULT '',
  email_to TEXT NOT NULL DEFAULT '',
  payment_type TEXT NOT NULL DEFAULT 'maintenance', receipt_reason TEXT NOT NULL DEFAULT '',
  created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS rates (
  effective_from TEXT PRIMARY KEY, amount DOUBLE PRECISION NOT NULL,
  rented_amount DOUBLE PRECISION NOT NULL, interest_rate DOUBLE PRECISION NOT NULL
);
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""


class Row(dict):
    """Mapping row that also preserves the existing SQLite-style index access."""

    def __init__(self, values, columns):
        super().__init__(zip(columns, values))
        self._columns = columns

    def __getitem__(self, key):
        if isinstance(key, int):
            key = self._columns[key]
        return super().__getitem__(key)


class PostgresCursor:
    def __init__(self, cursor):
        self._cursor = cursor

    def __iter__(self):
        return iter(self.fetchall())

    def execute(self, query, params=()):
        self._cursor.execute(query.replace("?", "%s"), params)
        return self

    def fetchone(self):
        values = self._cursor.fetchone()
        return None if values is None else Row(values, [d.name for d in self._cursor.description])

    def fetchall(self):
        columns = [d.name for d in self._cursor.description]
        return [Row(values, columns) for values in self._cursor.fetchall()]

    @property
    def rowcount(self):
        return self._cursor.rowcount


class PostgresConnection:
    def __init__(self, connection):
        self._connection = connection

    def execute(self, query, params=()):
        return PostgresCursor(self._connection.execute(query.replace("?", "%s"), params))

    def commit(self):
        self._connection.commit()

    def rollback(self):
        self._connection.rollback()

    def close(self):
        self._connection.close()

    def __enter__(self):
        self._connection.__enter__()
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        return self._connection.__exit__(exc_type, exc_value, traceback)


def connect():
    if not DATABASE_URL:
        conn = sqlite3.connect(DB_PATH, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys=ON")
        return conn

    try:
        import psycopg
    except ImportError as exc:
        raise RuntimeError("DATABASE_URL is set but psycopg is not installed") from exc
    return PostgresConnection(psycopg.connect(DATABASE_URL, connect_timeout=10))


def init_db():
    conn = connect()
    schema = POSTGRES_SCHEMA if DATABASE_URL else SQLITE_SCHEMA
    try:
        if DATABASE_URL:
            for statement in schema.split(";"):
                if statement.strip():
                    conn.execute(statement)
        else:
            conn.executescript(schema)
        if DATABASE_URL:
            columns = {row["column_name"] for row in conn.execute(
                "SELECT column_name FROM information_schema.columns WHERE table_name='payments'"
            )}
        else:
            columns = {row["name"] for row in conn.execute("PRAGMA table_info(payments)")}
        if "payment_type" not in columns:
            conn.execute("ALTER TABLE payments ADD COLUMN payment_type TEXT NOT NULL DEFAULT 'maintenance'")
        if "receipt_reason" not in columns:
            conn.execute("ALTER TABLE payments ADD COLUMN receipt_reason TEXT NOT NULL DEFAULT ''")
        if "interest_included" not in columns:
            conn.execute("ALTER TABLE payments ADD COLUMN interest_included INTEGER NOT NULL DEFAULT 1")
        with conn:
            if not conn.execute("SELECT 1 FROM rates").fetchone():
                conn.execute("INSERT INTO rates VALUES ('2026-10', 3000, 3200, 0.015)")
            if not conn.execute("SELECT 1 FROM flats").fetchone():
                for floor in range(1, 8):
                    for unit in range(1, 5):
                        conn.execute(
                            "INSERT INTO flats (flat_number, floor, owner_name) VALUES (?,?,?)",
                            (f"{floor}0{unit}", floor, f"Owner {floor}0{unit}"),
                        )
    finally:
        conn.close()


def get_setting(conn, key, default=""):
    row = conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    return row["value"] if row else default


def set_setting(conn, key, value):
    conn.execute(
        "INSERT INTO settings VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (key, value),
    )
