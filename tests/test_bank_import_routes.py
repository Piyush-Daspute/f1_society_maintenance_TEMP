import io
import os
import tempfile
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient
from openpyxl import Workbook

from app import db, main


def workbook_bytes():
    output = io.BytesIO()
    wb = Workbook()
    ws = wb.active
    ws.title = "Statement"
    ws.append(["Post date", "Value date", "Description", "Cheque/Reference", "Debit", "Credit", "Balance"])
    ws.append(["09-10-2026", "10-10-2026", "UPI/CR/102516515948/DAS ANIK/HDFC/702", "102516515948", None, "3,000.00", "20,000.00"])
    ws.append(["09-10-2026", "10-10-2026", "ATM WITHDRAWAL", "ATM", "500.00", None, "19,500.00"])
    wb.save(output)
    return output.getvalue()


def duplicate_candidate_workbook_bytes():
    output = io.BytesIO()
    wb = Workbook()
    ws = wb.active
    ws.title = "Statement"
    ws.append(["Post date", "Value date", "Description", "Cheque/Reference", "Debit", "Credit", "Balance"])
    ws.append(["09-10-2026", "10-10-2026", "UPI/CR/102516515948/ALICE SENDER/HDFC/aliceupi/704", "102516515948", None, "3,000.00", "20,000.00"])
    ws.append(["09-10-2026", "10-10-2026", "UPI/CR/102516515949/ALICE SENDER/HDFC/aliceupi/704", "102516515949", None, "3,000.00", "23,000.00"])
    wb.save(output)
    return output.getvalue()


def neft_repeated_narration_reference_workbook_bytes():
    output = io.BytesIO()
    wb = Workbook()
    ws = wb.active
    ws.title = "Statement"
    ws.append(["Post date", "Value date", "Description", "Cheque/Reference", "Debit", "Credit", "Balance"])
    ws.append(["09-10-2026", "10-10-2026", "NEFT*UBIN0825905*001983939274*ALICE SENDER", "0099509044300", None, "3,000.00", "20,000.00"])
    ws.append(["09-10-2026", "10-10-2026", "NEFT*UBIN0825905*001983939275*BOB SENDER", "0099509044300", None, "3,000.00", "23,000.00"])
    wb.save(output)
    return output.getvalue()


class BankStatementRouteTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.original_path = db.DB_PATH
        self.original_url = db.DATABASE_URL
        db.DB_PATH = os.path.join(self.temp_dir.name, "routes.db")
        db.DATABASE_URL = ""
        db.init_db()
        conn = db.connect()
        from app.bank_import.migrations import apply_migrations
        apply_migrations(conn, "sqlite")
        conn.close()
        self.client = TestClient(main.app)
        login = self.client.post("/api/login", json={"username": main.ADMIN_USER, "password": main.ADMIN_PASS})
        self.assertEqual(login.status_code, 200)
        self.headers = {"Authorization": "Bearer " + login.json()["token"]}

    def tearDown(self):
        db.DB_PATH = self.original_path
        db.DATABASE_URL = self.original_url
        self.temp_dir.cleanup()

    def test_upload_requires_auth_and_is_idempotent(self):
        response = self.client.post(
            "/api/bank-import/upload",
            files={"file": ("statement.xlsx", workbook_bytes(), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
        )
        self.assertEqual(response.status_code, 401)

        first = self.client.post(
            "/api/bank-import/upload",
            headers=self.headers,
            files={"file": ("statement.xlsx", workbook_bytes(), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
        )
        self.assertEqual(first.status_code, 200, first.text)
        summary = first.json()
        self.assertEqual(summary["credit_transactions"], 1)
        self.assertEqual(summary["debit_transactions"], 1)

        second = self.client.post(
            "/api/bank-import/upload",
            headers=self.headers,
            files={"file": ("statement.xlsx", workbook_bytes(), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
        )
        self.assertEqual(second.status_code, 200)
        self.assertEqual(second.json()["status"], "already_uploaded")

    def test_approval_uses_value_date_and_separate_receipt_action(self):
        conn = db.connect()
        conn.execute("UPDATE flats SET email=? WHERE id=1", ("flat@example.test",))
        conn.commit()
        conn.close()
        upload = self.client.post(
            "/api/bank-import/upload",
            headers=self.headers,
            files={"file": ("statement.xlsx", workbook_bytes(), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
        )
        import_id = upload.json()["import_id"]
        items = self.client.get(
            f"/api/bank-import/imports/{import_id}/transactions",
            headers=self.headers,
        ).json()["items"]
        transaction_id = next(item["id"] for item in items if item["credit_amount_minor"])

        with patch("app.bank_import.routes.send_bank_receipt") as send:
            response = self.client.post(
                f"/api/bank-import/transactions/{transaction_id}/approve",
                headers=self.headers,
                json={"flat_id": 1, "payment_category": "maintenance", "other_comment": ""},
            )
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["receipt_status"], "separate_action")
        send.assert_not_called()

        conn = db.connect()
        payment = conn.execute(
            "SELECT payment_date, amount, payment_type, method FROM payments "
            "WHERE id=(SELECT linked_payment_id FROM bank_import_transactions WHERE id=?)",
            (transaction_id,),
        ).fetchone()
        conn.close()
        self.assertEqual(payment["payment_date"], "2026-10-10")
        self.assertEqual(payment["amount"], 3000)
        self.assertEqual(payment["payment_type"], "maintenance")
        self.assertEqual(payment["method"], "bank_transfer")

    def test_other_requires_comment_and_missing_receipt_email_does_not_block_approval(self):
        upload = self.client.post(
            "/api/bank-import/upload",
            headers=self.headers,
            files={"file": ("statement.xlsx", workbook_bytes(), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
        )
        import_id = upload.json()["import_id"]
        items = self.client.get(
            f"/api/bank-import/imports/{import_id}/transactions",
            headers=self.headers,
        ).json()["items"]
        transaction_id = next(item["id"] for item in items if item["credit_amount_minor"])

        blocked = self.client.post(
            f"/api/bank-import/transactions/{transaction_id}/approve",
            headers=self.headers,
            json={"flat_id": 1, "payment_category": "other", "other_comment": "  "},
        )
        self.assertEqual(blocked.status_code, 400)

        approved = self.client.post(
            f"/api/bank-import/transactions/{transaction_id}/approve",
            headers=self.headers,
            json={"flat_id": 1, "payment_category": "other", "other_comment": "Society event contribution"},
        )
        self.assertEqual(approved.status_code, 200, approved.text)

        receipt = self.client.post(
            f"/api/bank-import/transactions/{transaction_id}/receipt/send",
            headers=self.headers,
        )
        self.assertEqual(receipt.status_code, 409)

    def test_generic_neft_narration_reference_does_not_mark_distinct_utr_duplicates(self):
        response = self.client.post(
            "/api/bank-import/upload",
            headers=self.headers,
            files={"file": ("neft.xlsx", neft_repeated_narration_reference_workbook_bytes(),
                            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
        )
        self.assertEqual(response.status_code, 200, response.text)
        items = self.client.get(
            f"/api/bank-import/imports/{response.json()['import_id']}/transactions",
            headers=self.headers,
        ).json()["items"]
        self.assertEqual(len(items), 2)
        self.assertEqual({item["statement_reference"] for item in items}, {"0099509044300"})
        self.assertEqual({item["extracted_transaction_id"] for item in items},
                         {"001983939274", "001983939275"})
        self.assertTrue(all(not item["reference_verified"] for item in items))
        self.assertTrue(all(item["duplicate_status"] == "none" for item in items))

    def test_possible_duplicates_require_explicit_confirmation_and_preserve_narration(self):
        response = self.client.post(
            "/api/bank-import/upload",
            headers=self.headers,
            files={"file": ("similar.xlsx", duplicate_candidate_workbook_bytes(),
                            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
        )
        self.assertEqual(response.status_code, 200, response.text)
        import_id = response.json()["import_id"]
        items = self.client.get(
            f"/api/bank-import/imports/{import_id}/transactions",
            headers=self.headers,
        ).json()["items"]
        self.assertEqual(len(items), 2)

        for item in items:
            corrected = self.client.post(
                f"/api/bank-import/transactions/{item['id']}/correction",
                headers=self.headers,
                json={
                    "post_date": "2026-10-09",
                    "value_date": "2026-10-10",
                    "transaction_id": None,
                    "remitter_name": "ALICE SENDER",
                    "transaction_type": "Other",
                    "bank_identifier": None,
                    "remitter_identifier": None,
                    "upi_identifier": None,
                    "possible_flat_number": None,
                    "payment_purpose": None,
                    "credit_amount_minor": 300000,
                    "debit_amount_minor": None,
                },
            )
            self.assertEqual(corrected.status_code, 200, corrected.text)

        items = self.client.get(
            f"/api/bank-import/imports/{import_id}/transactions",
            headers=self.headers,
        ).json()["items"]
        candidate = next(item for item in items if item["duplicate_status"] == "possible")
        self.assertTrue(candidate["original_description"].startswith("UPI/CR/"))
        self.assertEqual(candidate["status"], "duplicate_candidate")
        self.assertEqual(
            self.client.post(
                f"/api/bank-import/transactions/{candidate['id']}/approve",
                headers=self.headers,
                json={"flat_id": 1, "payment_category": "maintenance", "other_comment": ""},
            ).status_code,
            409,
        )
        approved = self.client.post(
            f"/api/bank-import/transactions/{candidate['id']}/approve",
            headers=self.headers,
            json={
                "flat_id": 1,
                "payment_category": "maintenance",
                "other_comment": "",
                "confirm_possible_duplicate": True,
            },
        )
        self.assertEqual(approved.status_code, 200, approved.text)
