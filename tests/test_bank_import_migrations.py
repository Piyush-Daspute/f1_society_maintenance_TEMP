import os
import tempfile
import unittest

from app import db
from app.bank_import.migrations import apply_migrations


class BankStatementMigrationTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.original_path = db.DB_PATH
        db.DB_PATH = os.path.join(self.temp_dir.name, "migration.db")
        db.DATABASE_URL = ""
        db.init_db()

    def tearDown(self):
        db.DB_PATH = self.original_path
        db.DATABASE_URL = ""
        self.temp_dir.cleanup()

    def test_additive_migrations_preserve_flats_and_payments(self):
        conn = db.connect()
        payment_id = conn.execute(
            "INSERT INTO payments (flat_id,payment_date,amount,method) "
            "VALUES (?,?,?,?) RETURNING id",
            (1, "2026-10-10", 1200, "bank_transfer"),
        ).fetchone()["id"]
        conn.commit()

        first = apply_migrations(conn, "sqlite")
        second = apply_migrations(conn, "sqlite")
        tables = {
            row["name"] for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            )
        }
        columns = {row["name"] for row in conn.execute("PRAGMA table_info(bank_import_transactions)")}
        payment = conn.execute("SELECT id,amount FROM payments WHERE id=?", (payment_id,)).fetchone()

        self.assertEqual(first, [
            "001_bank_import",
            "002_statement_import",
            "003_safe_statement_review",
        ])
        self.assertEqual(second, [])
        self.assertIn("bank_statement_imports", tables)
        self.assertNotIn("bank_oauth_connection", tables)
        self.assertNotIn("bank_sync_control", tables)
        self.assertIn("original_description", columns)
        self.assertIn("value_date", columns)
        self.assertIn("credit_amount_minor", columns)
        self.assertIn("raw_extracted_text", columns)
        self.assertIn("duplicate_status", columns)
        self.assertIn("extracted_upi_identifier", columns)
        self.assertEqual(payment["id"], payment_id)
        conn.close()
