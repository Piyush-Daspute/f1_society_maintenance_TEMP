import os
import re
import tempfile
import unittest

from app import db
from app.receipt_pdf import build_receipt


_import_db = tempfile.TemporaryDirectory()
_original_import_path = db.DB_PATH
db.DB_PATH = os.path.join(_import_db.name, "import.db")
from app import main  # noqa: E402
db.DB_PATH = _original_import_path
_import_db.cleanup()


class OtherReceiptTests(unittest.TestCase):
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

    def test_other_receipt_is_separate_and_shares_receipt_sequence(self):
        conn = db.connect()
        try:
            conn.execute("UPDATE flats SET email=? WHERE id=1", ("flat@example.com",))
            conn.commit()
        finally:
            conn.close()

        conn = db.connect()
        try:
            before = main.flat_detail(1, conn, True)["state"]
            bg = main.BackgroundTasks()
            other = main.other_payment(main.OtherPaymentIn(
                flat_id=1,
                amount=125.5,
                reason="Parking contribution <winter>",
                method="upi",
            ), bg, conn, True)
            self.assertEqual(other["receipt_no"], "SR-000001")
            self.assertTrue(other["has_email"])
            self.assertEqual(len(bg.tasks), 1)
            self.assertEqual(bg.tasks[0].func, main.email_receipt)
            self.assertEqual(bg.tasks[0].args, (other["id"],))

            after = main.flat_detail(1, conn, True)
            self.assertEqual(after["state"]["total_due"], before["total_due"])
            payment = after["payments"][0]
            self.assertEqual(payment["payment_type"], "other")
            self.assertEqual(payment["receipt_reason"], "Parking contribution <winter>")
            self.assertEqual(main.dashboard(conn, True)["collected"], 0)
            self.assertFalse(main.get_settings(conn, True)["current_locked"])
            rates = main.RatesIn(amount=3000, rented_amount=3200, interest_percent=1.5, apply_from="current")
            self.assertEqual(main.set_rates(rates, conn, True)["effective_from"], main.label(main.today().strftime("%Y-%m")))

            pdf = main.receipt_pdf(other["id"], conn, True)
            self.assertTrue(pdf.body.startswith(b"%PDF"))

            maintenance = main.pay(1, main.PayIn(
                amount=1,
                payment_date=main.today().isoformat(),
                method="cash",
            ), main.BackgroundTasks(), conn, True)
            self.assertEqual(maintenance["receipt_no"], "SR-000002")
            self.assertTrue(main.get_settings(conn, True)["current_locked"])
        finally:
            conn.close()

    def test_database_bootstrap_adds_columns_to_existing_schema(self):
        regular_path = db.DB_PATH
        db.DB_PATH = os.path.join(self.temp_dir.name, "legacy.db")
        conn = db.connect()
        try:
            conn.execute("CREATE TABLE payments (id INTEGER PRIMARY KEY, flat_id INTEGER NOT NULL)")
            conn.commit()
        finally:
            conn.close()
        try:
            db.init_db()
            conn = db.connect()
            try:
                columns = {row["name"] for row in conn.execute("PRAGMA table_info(payments)")}
            finally:
                conn.close()
        finally:
            db.DB_PATH = regular_path
        self.assertIn("payment_type", columns)
        self.assertIn("receipt_reason", columns)
        self.assertIn("interest_included", columns)

    def test_both_receipt_layouts_fit_on_one_page(self):
        common = {
            "amount": 1000,
            "method": "upi",
            "reference": "1A234",
            "maintenance_applied": 6000,
            "interest_applied": 45,
            "interest_waived": 0,
            "balance_after": 0,
            "advance": 3955,
            "months_covered": "October 2026, November 2026, Advance credit Rs. 3,955.00",
        }
        receipts = [
            build_receipt("Srinidhi Society", "SR-000001", "13-11-2026", "501",
                          "A long owner name for a layout check", common),
            build_receipt("Srinidhi Society", "SR-000002", "13-11-2026", "501",
                          "A long owner name for a layout check",
                          {**common, "payment_type": "other", "receipt_reason": "Parking Charge"}),
        ]
        for pdf in receipts:
            self.assertTrue(pdf.startswith(b"%PDF"))
            self.assertEqual(len(re.findall(rb"/Type\s*/Page\b", pdf)), 1)


if __name__ == "__main__":
    unittest.main()
