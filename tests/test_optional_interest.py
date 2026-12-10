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


class OptionalInterestTests(unittest.TestCase):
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

    def record_payment(self, include_interest):
        conn = db.connect()
        try:
            with patch("app.main.today", return_value=date(2026, 11, 25)):
                result = main.pay(
                    1,
                    main.PayIn(
                        amount=3000,
                        payment_date="2026-11-10",
                        method="cash",
                        include_interest=include_interest,
                    ),
                    main.BackgroundTasks(),
                    conn,
                    True,
                )
                detail = main.flat_detail(1, conn, True)
            payment = next(p for p in detail["payments"] if p["id"] == result["id"])
            return detail["state"], payment
        finally:
            conn.close()

    def test_interest_is_calculated_but_not_applied_by_default(self):
        state, payment = self.record_payment(include_interest=False)

        self.assertEqual(payment["interest_included"], 0)
        self.assertEqual(payment["interest_applied"], 0)
        self.assertEqual(state["maintenance_due"], 3000)
        self.assertEqual(state["interest_due"], 45)
        self.assertEqual(state["total_due"], 3000)

    def test_opt_in_payment_applies_accrued_interest(self):
        state, payment = self.record_payment(include_interest=True)

        self.assertEqual(payment["interest_included"], 1)
        self.assertEqual(payment["interest_applied"], 45)
        self.assertEqual(state["maintenance_due"], 3045)
        self.assertEqual(state["interest_due"], 0)


if __name__ == "__main__":
    unittest.main()
