import os
import tempfile
import unittest

from app import db


class DatabaseCompatibilityTests(unittest.TestCase):
    def test_local_sqlite_bootstrap_and_returning_insert(self):
        original_path = db.DB_PATH
        original_url = db.DATABASE_URL
        with tempfile.TemporaryDirectory() as directory:
            try:
                db.DB_PATH = os.path.join(directory, "test.db")
                db.DATABASE_URL = ""
                db.init_db()
                conn = db.connect()
                try:
                    self.assertEqual(conn.execute("SELECT COUNT(*) FROM flats").fetchone()[0], 28)
                    row = conn.execute(
                        "INSERT INTO payments (flat_id, payment_date, amount, method) "
                        "VALUES (?,?,?,?) RETURNING id",
                        (1, "2026-11-07", 1, "cash"),
                    ).fetchone()
                    self.assertIsInstance(row[0], int)
                finally:
                    conn.close()
            finally:
                db.DB_PATH = original_path
                db.DATABASE_URL = original_url


if __name__ == "__main__":
    unittest.main()
