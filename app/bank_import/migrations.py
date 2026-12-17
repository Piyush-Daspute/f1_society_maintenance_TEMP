"""Explicit, versioned schema migrations for bank transaction import."""
import argparse
import os
from pathlib import Path

from app import db

SQLITE_MIGRATION_001 = """
CREATE TABLE IF NOT EXISTS bank_oauth_connection (
  singleton INTEGER PRIMARY KEY CHECK (singleton = 1),
  mailbox_email TEXT NOT NULL DEFAULT '',
  granted_scopes TEXT NOT NULL DEFAULT '[]',
  encrypted_refresh_token TEXT,
  encryption_key_version INTEGER,
  pending_state_hash TEXT,
  pending_code_verifier_encrypted TEXT,
  pending_state_expires_at TEXT,
  connected_at TEXT,
  revoked_at TEXT,
  updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS bank_import_transactions (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  gmail_message_id TEXT NOT NULL UNIQUE,
  gmail_thread_id TEXT NOT NULL DEFAULT '',
  sender_address TEXT NOT NULL,
  gmail_subject TEXT NOT NULL DEFAULT '',
  gmail_received_at TEXT NOT NULL,
  transaction_date TEXT,
  remitter_name TEXT,
  remitter_account_masked TEXT,
  amount_minor INTEGER CHECK (amount_minor IS NULL OR amount_minor > 0),
  currency TEXT NOT NULL DEFAULT 'INR',
  ifsc TEXT,
  utr TEXT,
  canonical_utr TEXT,
  credited_account_suffix TEXT NOT NULL CHECK (credited_account_suffix = '9292'),
  import_mode TEXT NOT NULL CHECK (import_mode IN ('historical', 'incremental')),
  parser_version TEXT,
  status TEXT NOT NULL DEFAULT 'pending'
    CHECK (status IN ('pending', 'parse_error', 'duplicate_candidate', 'approved', 'ignored')),
  flat_id INTEGER REFERENCES flats(id) ON DELETE RESTRICT,
  payment_category TEXT
    CHECK (payment_category IS NULL OR payment_category IN ('maintenance', 'other')),
  linked_payment_id INTEGER UNIQUE REFERENCES payments(id) ON DELETE RESTRICT,
  duplicate_of_id INTEGER REFERENCES bank_import_transactions(id) ON DELETE RESTRICT,
  processing_attempts INTEGER NOT NULL DEFAULT 0 CHECK (processing_attempts >= 0),
  last_error_code TEXT,
  last_error TEXT,
  last_attempt_at TEXT,
  approved_by TEXT,
  approved_at TEXT,
  processed_at TEXT,
  created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE UNIQUE INDEX IF NOT EXISTS ux_bank_import_canonical_utr
  ON bank_import_transactions (credited_account_suffix, canonical_utr)
  WHERE canonical_utr IS NOT NULL AND canonical_utr <> '';
CREATE INDEX IF NOT EXISTS ix_bank_import_status_received
  ON bank_import_transactions (status, gmail_received_at);
CREATE INDEX IF NOT EXISTS ix_bank_import_flat_date
  ON bank_import_transactions (flat_id, transaction_date);
CREATE INDEX IF NOT EXISTS ix_bank_import_utr
  ON bank_import_transactions (credited_account_suffix, utr);
CREATE TABLE IF NOT EXISTS bank_sender_mappings (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  normalized_name TEXT NOT NULL,
  display_name TEXT NOT NULL,
  flat_id INTEGER NOT NULL REFERENCES flats(id) ON DELETE RESTRICT,
  active INTEGER NOT NULL DEFAULT 1 CHECK (active IN (0, 1)),
  created_by TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  UNIQUE (normalized_name, flat_id)
);
CREATE INDEX IF NOT EXISTS ix_bank_sender_mappings_name_active
  ON bank_sender_mappings (normalized_name, active);
CREATE TABLE IF NOT EXISTS bank_sync_control (
  control_key TEXT PRIMARY KEY CHECK (control_key = 'gmail'),
  high_water_received_at TEXT,
  lease_owner TEXT,
  lease_expires_at TEXT,
  updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS bank_sync_runs (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  run_mode TEXT NOT NULL CHECK (run_mode IN ('historical', 'incremental', 'manual')),
  status TEXT NOT NULL CHECK (status IN ('running', 'completed', 'partial', 'failed')),
  range_start TEXT,
  range_end TEXT,
  next_page_token TEXT,
  scanned_count INTEGER NOT NULL DEFAULT 0,
  imported_count INTEGER NOT NULL DEFAULT 0,
  ignored_count INTEGER NOT NULL DEFAULT 0,
  duplicate_count INTEGER NOT NULL DEFAULT 0,
  parse_error_count INTEGER NOT NULL DEFAULT 0,
  started_by TEXT NOT NULL DEFAULT '',
  started_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  finished_at TEXT,
  sanitized_error TEXT
);
CREATE INDEX IF NOT EXISTS ix_bank_sync_runs_started
  ON bank_sync_runs (started_at);
CREATE TABLE IF NOT EXISTS bank_import_events (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  transaction_id INTEGER NOT NULL REFERENCES bank_import_transactions(id) ON DELETE RESTRICT,
  event_type TEXT NOT NULL,
  actor TEXT NOT NULL DEFAULT '',
  from_status TEXT,
  to_status TEXT,
  details_json TEXT NOT NULL DEFAULT '{}',
  created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS ix_bank_import_events_transaction
  ON bank_import_events (transaction_id, created_at);
CREATE TABLE IF NOT EXISTS bank_receipt_outbox (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  transaction_id INTEGER NOT NULL UNIQUE
    REFERENCES bank_import_transactions(id) ON DELETE RESTRICT,
  payment_id INTEGER NOT NULL UNIQUE REFERENCES payments(id) ON DELETE RESTRICT,
  status TEXT NOT NULL CHECK (
    status IN ('queued', 'sending', 'sent', 'failed', 'unknown', 'blocked_missing_email')
  ),
  recipient_email TEXT,
  attempt_count INTEGER NOT NULL DEFAULT 0 CHECK (attempt_count >= 0),
  last_error TEXT,
  lease_expires_at TEXT,
  queued_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  last_attempt_at TEXT,
  sent_at TEXT,
  updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
"""

POSTGRES_MIGRATION_001 = """
CREATE TABLE IF NOT EXISTS bank_oauth_connection (
  singleton SMALLINT PRIMARY KEY CHECK (singleton = 1),
  mailbox_email TEXT NOT NULL DEFAULT '',
  granted_scopes TEXT NOT NULL DEFAULT '[]',
  encrypted_refresh_token TEXT,
  encryption_key_version INTEGER,
  pending_state_hash TEXT,
  pending_code_verifier_encrypted TEXT,
  pending_state_expires_at TIMESTAMPTZ,
  connected_at TIMESTAMPTZ,
  revoked_at TIMESTAMPTZ,
  updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS bank_import_transactions (
  id BIGSERIAL PRIMARY KEY,
  gmail_message_id TEXT NOT NULL UNIQUE,
  gmail_thread_id TEXT NOT NULL DEFAULT '',
  sender_address TEXT NOT NULL,
  gmail_subject TEXT NOT NULL DEFAULT '',
  gmail_received_at TIMESTAMPTZ NOT NULL,
  transaction_date DATE,
  remitter_name TEXT,
  remitter_account_masked TEXT,
  amount_minor BIGINT CHECK (amount_minor IS NULL OR amount_minor > 0),
  currency TEXT NOT NULL DEFAULT 'INR',
  ifsc TEXT,
  utr TEXT,
  canonical_utr TEXT,
  credited_account_suffix TEXT NOT NULL CHECK (credited_account_suffix = '9292'),
  import_mode TEXT NOT NULL CHECK (import_mode IN ('historical', 'incremental')),
  parser_version TEXT,
  status TEXT NOT NULL DEFAULT 'pending'
    CHECK (status IN ('pending', 'parse_error', 'duplicate_candidate', 'approved', 'ignored')),
  flat_id BIGINT REFERENCES flats(id) ON DELETE RESTRICT,
  payment_category TEXT
    CHECK (payment_category IS NULL OR payment_category IN ('maintenance', 'other')),
  linked_payment_id BIGINT UNIQUE REFERENCES payments(id) ON DELETE RESTRICT,
  duplicate_of_id BIGINT REFERENCES bank_import_transactions(id) ON DELETE RESTRICT,
  processing_attempts INTEGER NOT NULL DEFAULT 0 CHECK (processing_attempts >= 0),
  last_error_code TEXT,
  last_error TEXT,
  last_attempt_at TIMESTAMPTZ,
  approved_by TEXT,
  approved_at TIMESTAMPTZ,
  processed_at TIMESTAMPTZ,
  created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE UNIQUE INDEX IF NOT EXISTS ux_bank_import_canonical_utr
  ON bank_import_transactions (credited_account_suffix, canonical_utr)
  WHERE canonical_utr IS NOT NULL AND canonical_utr <> '';
CREATE INDEX IF NOT EXISTS ix_bank_import_status_received
  ON bank_import_transactions (status, gmail_received_at);
CREATE INDEX IF NOT EXISTS ix_bank_import_flat_date
  ON bank_import_transactions (flat_id, transaction_date);
CREATE INDEX IF NOT EXISTS ix_bank_import_utr
  ON bank_import_transactions (credited_account_suffix, utr);
CREATE TABLE IF NOT EXISTS bank_sender_mappings (
  id BIGSERIAL PRIMARY KEY,
  normalized_name TEXT NOT NULL,
  display_name TEXT NOT NULL,
  flat_id BIGINT NOT NULL REFERENCES flats(id) ON DELETE RESTRICT,
  active SMALLINT NOT NULL DEFAULT 1 CHECK (active IN (0, 1)),
  created_by TEXT NOT NULL DEFAULT '',
  created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
  UNIQUE (normalized_name, flat_id)
);
CREATE INDEX IF NOT EXISTS ix_bank_sender_mappings_name_active
  ON bank_sender_mappings (normalized_name, active);
CREATE TABLE IF NOT EXISTS bank_sync_control (
  control_key TEXT PRIMARY KEY CHECK (control_key = 'gmail'),
  high_water_received_at TIMESTAMPTZ,
  lease_owner TEXT,
  lease_expires_at TIMESTAMPTZ,
  updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS bank_sync_runs (
  id BIGSERIAL PRIMARY KEY,
  run_mode TEXT NOT NULL CHECK (run_mode IN ('historical', 'incremental', 'manual')),
  status TEXT NOT NULL CHECK (status IN ('running', 'completed', 'partial', 'failed')),
  range_start DATE,
  range_end DATE,
  next_page_token TEXT,
  scanned_count INTEGER NOT NULL DEFAULT 0,
  imported_count INTEGER NOT NULL DEFAULT 0,
  ignored_count INTEGER NOT NULL DEFAULT 0,
  duplicate_count INTEGER NOT NULL DEFAULT 0,
  parse_error_count INTEGER NOT NULL DEFAULT 0,
  started_by TEXT NOT NULL DEFAULT '',
  started_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
  finished_at TIMESTAMPTZ,
  sanitized_error TEXT
);
CREATE INDEX IF NOT EXISTS ix_bank_sync_runs_started
  ON bank_sync_runs (started_at);
CREATE TABLE IF NOT EXISTS bank_import_events (
  id BIGSERIAL PRIMARY KEY,
  transaction_id BIGINT NOT NULL REFERENCES bank_import_transactions(id) ON DELETE RESTRICT,
  event_type TEXT NOT NULL,
  actor TEXT NOT NULL DEFAULT '',
  from_status TEXT,
  to_status TEXT,
  details_json TEXT NOT NULL DEFAULT '{}',
  created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS ix_bank_import_events_transaction
  ON bank_import_events (transaction_id, created_at);
CREATE TABLE IF NOT EXISTS bank_receipt_outbox (
  id BIGSERIAL PRIMARY KEY,
  transaction_id BIGINT NOT NULL UNIQUE
    REFERENCES bank_import_transactions(id) ON DELETE RESTRICT,
  payment_id BIGINT NOT NULL UNIQUE REFERENCES payments(id) ON DELETE RESTRICT,
  status TEXT NOT NULL CHECK (
    status IN ('queued', 'sending', 'sent', 'failed', 'unknown', 'blocked_missing_email')
  ),
  recipient_email TEXT,
  attempt_count INTEGER NOT NULL DEFAULT 0 CHECK (attempt_count >= 0),
  last_error TEXT,
  lease_expires_at TIMESTAMPTZ,
  queued_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
  last_attempt_at TIMESTAMPTZ,
  sent_at TIMESTAMPTZ,
  updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);
"""

SQLITE_MIGRATION_002 = """
DROP TABLE IF EXISTS bank_sync_runs;
DROP TABLE IF EXISTS bank_sync_control;
DROP TABLE IF EXISTS bank_oauth_connection;
CREATE TABLE IF NOT EXISTS bank_statement_imports (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  original_filename TEXT NOT NULL,
  file_hash TEXT NOT NULL UNIQUE,
  upload_timestamp TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  uploaded_by TEXT NOT NULL DEFAULT 'admin',
  statement_period_start TEXT,
  statement_period_end TEXT,
  total_rows INTEGER NOT NULL DEFAULT 0,
  extracted_rows INTEGER NOT NULL DEFAULT 0,
  imported_rows INTEGER NOT NULL DEFAULT 0,
  skipped_rows INTEGER NOT NULL DEFAULT 0,
  failed_rows INTEGER NOT NULL DEFAULT 0,
  debit_rows INTEGER NOT NULL DEFAULT 0,
  duplicate_rows INTEGER NOT NULL DEFAULT 0,
  review_rows INTEGER NOT NULL DEFAULT 0,
  status TEXT NOT NULL DEFAULT 'completed'
    CHECK (status IN ('running','completed','partial','failed')),
  error_summary TEXT NOT NULL DEFAULT ''
);
ALTER TABLE bank_import_transactions ADD COLUMN import_id INTEGER REFERENCES bank_statement_imports(id) ON DELETE RESTRICT;
ALTER TABLE bank_import_transactions ADD COLUMN source_key TEXT;
CREATE UNIQUE INDEX IF NOT EXISTS ux_bank_import_source_key
  ON bank_import_transactions (source_key)
  WHERE source_key IS NOT NULL AND source_key <> '';
ALTER TABLE bank_import_transactions ADD COLUMN post_date TEXT;
ALTER TABLE bank_import_transactions ADD COLUMN value_date TEXT;
ALTER TABLE bank_import_transactions ADD COLUMN original_description TEXT;
ALTER TABLE bank_import_transactions ADD COLUMN normalized_description TEXT;
ALTER TABLE bank_import_transactions ADD COLUMN statement_reference TEXT;
ALTER TABLE bank_import_transactions ADD COLUMN extracted_transaction_type TEXT;
ALTER TABLE bank_import_transactions ADD COLUMN extracted_transaction_id TEXT;
ALTER TABLE bank_import_transactions ADD COLUMN extracted_remitter_name TEXT;
ALTER TABLE bank_import_transactions ADD COLUMN extracted_uid TEXT;
ALTER TABLE bank_import_transactions ADD COLUMN extracted_bank_identifier TEXT;
ALTER TABLE bank_import_transactions ADD COLUMN extracted_flat_number TEXT;
ALTER TABLE bank_import_transactions ADD COLUMN extracted_payment_purpose TEXT;
ALTER TABLE bank_import_transactions ADD COLUMN debit_amount_minor INTEGER;
ALTER TABLE bank_import_transactions ADD COLUMN credit_amount_minor INTEGER;
ALTER TABLE bank_import_transactions ADD COLUMN balance_minor INTEGER;
ALTER TABLE bank_import_transactions ADD COLUMN match_status TEXT;
ALTER TABLE bank_import_transactions ADD COLUMN other_comment TEXT;
ALTER TABLE bank_import_transactions ADD COLUMN parser_status TEXT;
ALTER TABLE bank_import_transactions ADD COLUMN source_row INTEGER;
ALTER TABLE bank_import_transactions ADD COLUMN source_filename TEXT;
CREATE UNIQUE INDEX IF NOT EXISTS ux_bank_import_statement_row
  ON bank_import_transactions (import_id, source_row)
  WHERE import_id IS NOT NULL AND source_row IS NOT NULL;
CREATE INDEX IF NOT EXISTS ix_bank_statement_import_upload
  ON bank_statement_imports (upload_timestamp);
CREATE INDEX IF NOT EXISTS ix_bank_import_value_date
  ON bank_import_transactions (value_date);
"""

POSTGRES_MIGRATION_002 = """
DROP TABLE IF EXISTS bank_sync_runs;
DROP TABLE IF EXISTS bank_sync_control;
DROP TABLE IF EXISTS bank_oauth_connection;
CREATE TABLE IF NOT EXISTS bank_statement_imports (
  id BIGSERIAL PRIMARY KEY,
  original_filename TEXT NOT NULL,
  file_hash TEXT NOT NULL UNIQUE,
  upload_timestamp TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
  uploaded_by TEXT NOT NULL DEFAULT 'admin',
  statement_period_start DATE,
  statement_period_end DATE,
  total_rows INTEGER NOT NULL DEFAULT 0,
  extracted_rows INTEGER NOT NULL DEFAULT 0,
  imported_rows INTEGER NOT NULL DEFAULT 0,
  skipped_rows INTEGER NOT NULL DEFAULT 0,
  failed_rows INTEGER NOT NULL DEFAULT 0,
  debit_rows INTEGER NOT NULL DEFAULT 0,
  duplicate_rows INTEGER NOT NULL DEFAULT 0,
  review_rows INTEGER NOT NULL DEFAULT 0,
  status TEXT NOT NULL DEFAULT 'completed'
    CHECK (status IN ('running','completed','partial','failed')),
  error_summary TEXT NOT NULL DEFAULT ''
);
ALTER TABLE bank_import_transactions ADD COLUMN IF NOT EXISTS import_id BIGINT REFERENCES bank_statement_imports(id) ON DELETE RESTRICT;
ALTER TABLE bank_import_transactions ADD COLUMN IF NOT EXISTS source_key TEXT;
CREATE UNIQUE INDEX IF NOT EXISTS ux_bank_import_source_key
  ON bank_import_transactions (source_key)
  WHERE source_key IS NOT NULL AND source_key <> '';
ALTER TABLE bank_import_transactions ADD COLUMN IF NOT EXISTS post_date DATE;
ALTER TABLE bank_import_transactions ADD COLUMN IF NOT EXISTS value_date DATE;
ALTER TABLE bank_import_transactions ADD COLUMN IF NOT EXISTS original_description TEXT;
ALTER TABLE bank_import_transactions ADD COLUMN IF NOT EXISTS normalized_description TEXT;
ALTER TABLE bank_import_transactions ADD COLUMN IF NOT EXISTS statement_reference TEXT;
ALTER TABLE bank_import_transactions ADD COLUMN IF NOT EXISTS extracted_transaction_type TEXT;
ALTER TABLE bank_import_transactions ADD COLUMN IF NOT EXISTS extracted_transaction_id TEXT;
ALTER TABLE bank_import_transactions ADD COLUMN IF NOT EXISTS extracted_remitter_name TEXT;
ALTER TABLE bank_import_transactions ADD COLUMN IF NOT EXISTS extracted_uid TEXT;
ALTER TABLE bank_import_transactions ADD COLUMN IF NOT EXISTS extracted_bank_identifier TEXT;
ALTER TABLE bank_import_transactions ADD COLUMN IF NOT EXISTS extracted_flat_number TEXT;
ALTER TABLE bank_import_transactions ADD COLUMN IF NOT EXISTS extracted_payment_purpose TEXT;
ALTER TABLE bank_import_transactions ADD COLUMN IF NOT EXISTS debit_amount_minor BIGINT;
ALTER TABLE bank_import_transactions ADD COLUMN IF NOT EXISTS credit_amount_minor BIGINT;
ALTER TABLE bank_import_transactions ADD COLUMN IF NOT EXISTS balance_minor BIGINT;
ALTER TABLE bank_import_transactions ADD COLUMN IF NOT EXISTS match_status TEXT;
ALTER TABLE bank_import_transactions ADD COLUMN IF NOT EXISTS other_comment TEXT;
ALTER TABLE bank_import_transactions ADD COLUMN IF NOT EXISTS parser_status TEXT;
ALTER TABLE bank_import_transactions ADD COLUMN IF NOT EXISTS source_row INTEGER;
ALTER TABLE bank_import_transactions ADD COLUMN IF NOT EXISTS source_filename TEXT;
CREATE UNIQUE INDEX IF NOT EXISTS ux_bank_import_statement_row
  ON bank_import_transactions (import_id, source_row)
  WHERE import_id IS NOT NULL AND source_row IS NOT NULL;
CREATE INDEX IF NOT EXISTS ix_bank_statement_import_upload
  ON bank_statement_imports (upload_timestamp);
CREATE INDEX IF NOT EXISTS ix_bank_import_value_date
  ON bank_import_transactions (value_date);
"""

SQLITE_MIGRATION_003 = """
ALTER TABLE bank_statement_imports ADD COLUMN page_count INTEGER NOT NULL DEFAULT 0;
ALTER TABLE bank_import_transactions ADD COLUMN source_page INTEGER;
ALTER TABLE bank_import_transactions ADD COLUMN raw_extracted_text TEXT NOT NULL DEFAULT '';
ALTER TABLE bank_import_transactions ADD COLUMN ocr_confidence REAL;
ALTER TABLE bank_import_transactions ADD COLUMN extraction_warnings TEXT NOT NULL DEFAULT '[]';
ALTER TABLE bank_import_transactions ADD COLUMN parser_warnings TEXT NOT NULL DEFAULT '[]';
ALTER TABLE bank_import_transactions ADD COLUMN extracted_upi_identifier TEXT;
ALTER TABLE bank_import_transactions ADD COLUMN extracted_credit_indicator TEXT;
ALTER TABLE bank_import_transactions ADD COLUMN extracted_remitter_identifier TEXT;
ALTER TABLE bank_import_transactions ADD COLUMN extracted_reference_type TEXT;
ALTER TABLE bank_import_transactions ADD COLUMN reference_verified INTEGER NOT NULL DEFAULT 0;
ALTER TABLE bank_import_transactions ADD COLUMN extracted_flat_confidence TEXT;
ALTER TABLE bank_import_transactions ADD COLUMN duplicate_status TEXT NOT NULL DEFAULT 'none'
  CHECK (duplicate_status IN ('none','possible','confirmed'));
ALTER TABLE bank_import_transactions ADD COLUMN duplicate_reason TEXT;
ALTER TABLE bank_import_transactions ADD COLUMN duplicate_payment_id INTEGER
  REFERENCES payments(id) ON DELETE RESTRICT;
CREATE INDEX IF NOT EXISTS ix_bank_import_duplicate_status
  ON bank_import_transactions (duplicate_status, status);
"""

POSTGRES_MIGRATION_003 = """
ALTER TABLE bank_statement_imports ADD COLUMN IF NOT EXISTS page_count INTEGER NOT NULL DEFAULT 0;
ALTER TABLE bank_import_transactions ADD COLUMN IF NOT EXISTS source_page INTEGER;
ALTER TABLE bank_import_transactions ADD COLUMN IF NOT EXISTS raw_extracted_text TEXT NOT NULL DEFAULT '';
ALTER TABLE bank_import_transactions ADD COLUMN IF NOT EXISTS ocr_confidence DOUBLE PRECISION;
ALTER TABLE bank_import_transactions ADD COLUMN IF NOT EXISTS extraction_warnings TEXT NOT NULL DEFAULT '[]';
ALTER TABLE bank_import_transactions ADD COLUMN IF NOT EXISTS parser_warnings TEXT NOT NULL DEFAULT '[]';
ALTER TABLE bank_import_transactions ADD COLUMN IF NOT EXISTS extracted_upi_identifier TEXT;
ALTER TABLE bank_import_transactions ADD COLUMN IF NOT EXISTS extracted_credit_indicator TEXT;
ALTER TABLE bank_import_transactions ADD COLUMN IF NOT EXISTS extracted_remitter_identifier TEXT;
ALTER TABLE bank_import_transactions ADD COLUMN IF NOT EXISTS extracted_reference_type TEXT;
ALTER TABLE bank_import_transactions ADD COLUMN IF NOT EXISTS reference_verified BOOLEAN NOT NULL DEFAULT FALSE;
ALTER TABLE bank_import_transactions ADD COLUMN IF NOT EXISTS extracted_flat_confidence TEXT;
ALTER TABLE bank_import_transactions ADD COLUMN IF NOT EXISTS duplicate_status TEXT NOT NULL DEFAULT 'none'
  CHECK (duplicate_status IN ('none','possible','confirmed'));
ALTER TABLE bank_import_transactions ADD COLUMN IF NOT EXISTS duplicate_reason TEXT;
ALTER TABLE bank_import_transactions ADD COLUMN IF NOT EXISTS duplicate_payment_id BIGINT
  REFERENCES payments(id) ON DELETE RESTRICT;
CREATE INDEX IF NOT EXISTS ix_bank_import_duplicate_status
  ON bank_import_transactions (duplicate_status, status);
"""

MIGRATIONS = {
    "001_bank_import": {
        "sqlite": SQLITE_MIGRATION_001,
        "postgres": POSTGRES_MIGRATION_001,
    },
    "002_statement_import": {
        "sqlite": SQLITE_MIGRATION_002,
        "postgres": POSTGRES_MIGRATION_002,
    },
    "003_safe_statement_review": {
        "sqlite": SQLITE_MIGRATION_003,
        "postgres": POSTGRES_MIGRATION_003,
    },
}


def apply_migrations(conn, dialect):
    if dialect not in {"sqlite", "postgres"}:
        raise ValueError(f"Unsupported database dialect: {dialect}")

    script = MIGRATIONS["001_bank_import"][dialect]
    if dialect == "sqlite":
        conn.execute("BEGIN IMMEDIATE")

    applied = []
    try:
        if dialect == "sqlite":
            conn.execute(
                "CREATE TABLE IF NOT EXISTS bank_import_schema_migrations ("
                "version TEXT PRIMARY KEY, applied_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)"
            )
        else:
            conn.execute(
                "CREATE TABLE IF NOT EXISTS bank_import_schema_migrations ("
                "version TEXT PRIMARY KEY, applied_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP)"
            )

        for version, migration in MIGRATIONS.items():
            if conn.execute(
                "SELECT 1 FROM bank_import_schema_migrations WHERE version=?", (version,)
            ).fetchone():
                continue
            for statement in migration[dialect].split(";"):
                if statement.strip():
                    conn.execute(statement)
            conn.execute(
                "INSERT INTO bank_import_schema_migrations (version) VALUES (?)",
                (version,),
            )
            applied.append(version)
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    return applied


def migrate_configured_database():
    dialect = "postgres" if db.DATABASE_URL else "sqlite"
    conn = db.connect()
    try:
        if dialect == "sqlite":
            existing = {
                row["name"] for row in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                )
            }
        else:
            existing = {
                row["table_name"] for row in conn.execute(
                    "SELECT table_name FROM information_schema.tables "
                    "WHERE table_schema=current_schema()"
                )
            }
        missing = {"flats", "payments"} - existing
        if missing:
            raise RuntimeError(
                "Initialize the existing application database before applying "
                "bank-import migrations; missing core tables: "
                + ", ".join(sorted(missing))
            )
        return apply_migrations(conn, dialect)
    finally:
        conn.close()


def main():
    parser = argparse.ArgumentParser(description="Apply bank-import database migrations.")
    parser.add_argument(
        "--apply",
        action="store_true",
        help="Apply migrations to the database selected by DATABASE_URL or DB_PATH.",
    )
    parser.add_argument(
        "--sqlite",
        action="store_true",
        help="Force the local SQLite database, even if DATABASE_URL is configured.",
    )
    args = parser.parse_args()
    if not args.apply:
        parser.error("Pass --apply explicitly to change the selected database.")

    from dotenv import load_dotenv

    project_root = Path(__file__).resolve().parents[2]
    load_dotenv(project_root / ".env")
    db.DATABASE_URL = "" if args.sqlite else os.getenv("DATABASE_URL", "").strip()
    db.DB_PATH = os.getenv("DB_PATH") or str(project_root / "society.db")
    applied = migrate_configured_database()
    print("Applied: " + (", ".join(applied) if applied else "no pending migrations"))


if __name__ == "__main__":
    main()
