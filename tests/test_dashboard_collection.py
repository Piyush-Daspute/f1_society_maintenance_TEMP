import os
import tempfile
import unittest
from datetime import date
from unittest.mock import patch

from app import db


_import_db = tempfile.TemporaryDirectory()
_original_import_path = db.DB_PATH
db.DB_PATH = os.path.join(_import_db.name, "import.db")
from app import main  # noqa: E402
db.DB_PATH = _original_import_path
_import_db.cleanup()


class DashboardCollectionTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.original_path = db.DB_PATH
        self.original_url = db.DATABASE_URL
        db.DB_PATH = os.path.join(self.temp_dir.name, "test.db")
        db.DATABASE_URL = ""
        db.init_db()

    def tearDown(self):
        db.DB_PATH = self.original_path
        db.DATABASE_URL = self.original_url
        self.temp_dir.cleanup()

    def test_collection_counts_only_current_month_share_of_multi_month_payment(self):
        conn = db.connect()
        try:
            with patch("app.main.today", return_value=date(2026, 11, 25)):
                main.pay(
                    1,
                    main.PayIn(amount=6000, payment_date="2026-11-10", method="cash"),
                    main.BackgroundTasks(),
                    conn,
                    True,
                )
                dashboard = main.dashboard(conn, True)

            self.assertEqual(dashboard["collected"], 3000)
        finally:
            conn.close()


if __name__ == "__main__":
    unittest.main()
