import os
import sys
import tempfile
import types
import unittest

from fastapi.testclient import TestClient

from app import db

_tmp = tempfile.TemporaryDirectory()
_orig = db.DB_PATH
db.DB_PATH = os.path.join(_tmp.name, "import.db")
from app import extractor_api, main  # noqa: E402
db.DB_PATH = _orig

from statement_extractor.models import RawRow  # noqa: E402
from statement_extractor.transaction_builder import build_transaction  # noqa: E402

FOOT = "\nAT 16902 ANAND NAGAR, THANE\n(WEST )"
IMPS = "DEP TFR\nIMPS/509100000001/ICI-XX422-\nRAVI K/F1501Apri\n0098300000095" + FOOT


def tx(desc, credit="3,000.00", row=1, date="01-11-2026"):
    raw = RawRow(page=1, row_on_page=row, method="excel", post_date=date, value_date=date, description=desc, credit=credit)
    t = build_transaction(raw, row)
    return t


class ExtractorTabTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.old = (db.DB_PATH, db.DATABASE_URL)
        db.DB_PATH, db.DATABASE_URL = os.path.join(self.dir.name, "t.db"), ""
        db.init_db()
        c = db.connect()
        extractor_api.ensure_tables(c)
        c.execute("UPDATE flats SET email='a@example.com' WHERE flat_number='501'")
        c.execute("INSERT OR IGNORE INTO flats (flat_number, floor, owner_name, email) VALUES ('501', 5, 'Ravi', 'a@example.com')")
        c.commit()
        self.flat = c.execute("SELECT id FROM flats WHERE flat_number='501'").fetchone()["id"]
        self.noemail = c.execute("SELECT id FROM flats WHERE flat_number='101'").fetchone()["id"]
        c.close()
        self.client = TestClient(main.app, headers={"Authorization": "Bearer " + main.make_token()})
        self.txs = [tx(IMPS), tx(IMPS.replace("509100000001", "509100000002"), row=2),
                    tx(IMPS, credit="", row=3)]
        self.txs[2].direction = "Debit"
        self.job = "job1"
        extractor_api._ext.JOBS[self.job] = {"result": types.SimpleNamespace(transactions=self.txs, meta={}, row_images={}),
                                             "filename": "x.xlsx", "folder": self.dir.name}

    def tearDown(self):
        extractor_api._ext.JOBS.pop(self.job, None)
        db.DB_PATH, db.DATABASE_URL = self.old
        self.dir.cleanup()

    def url(self, tail):
        return f"/api/extractor/jobs/{self.job}{tail}"

    def test_requires_sign_in(self):
        assert TestClient(main.app).get("/api/extractor/status").status_code == 401

    def test_flat_number_is_only_a_suggestion(self):
        links = self.client.get(self.url("/links")).json()
        assert links["1"]["flat_id"] is None and links["1"]["suggestion"]["flat_id"] == self.flat
        r = self.client.post(self.url("/transactions/1/receipt"), json={})
        assert r.status_code == 409 and "flat" in r.json()["detail"].lower()

    def test_assign_then_send_once(self):
        assert self.client.put(self.url("/transactions/1/flat"), json={"flat_id": self.flat}).status_code == 200
        r = self.client.post(self.url("/transactions/1/receipt"), json={})
        assert r.status_code == 200, r.text
        assert r.json()["receipt_no"].startswith("SR-") and r.json()["email_to"] == "a@example.com"
        c = db.connect()
        p = c.execute("SELECT * FROM payments WHERE id=?", (r.json()["payment_id"],)).fetchone()
        assert (p["flat_id"], p["amount"], p["payment_date"], p["reference"]) == (self.flat, 3000.0, "2026-11-01", "509100000001")
        c.close()
        again = self.client.post(self.url("/transactions/1/receipt"), json={})
        assert again.status_code == 409
        assert self.client.get(self.url("/links")).json()["1"]["payment_id"] == r.json()["payment_id"]

    def test_same_reference_in_payments_is_blocked(self):
        self.client.put(self.url("/transactions/1/flat"), json={"flat_id": self.flat})
        self.client.post(self.url("/transactions/1/receipt"), json={})
        dup = tx(IMPS, row=9)
        self.txs.append(dup)
        self.client.put(self.url("/transactions/9/flat"), json={"flat_id": self.flat})
        r = self.client.post(self.url("/transactions/9/receipt"), json={})
        assert r.status_code == 409 and "already exists" in r.json()["detail"]

    def test_flat_without_email_records_nothing(self):
        self.client.put(self.url("/transactions/2/flat"), json={"flat_id": self.noemail})
        r = self.client.post(self.url("/transactions/2/receipt"), json={})
        assert r.status_code == 409 and "no saved email" in r.json()["detail"]
        c = db.connect()
        assert c.execute("SELECT COUNT(*) FROM payments").fetchone()[0] == 0
        c.close()

    def test_debits_and_unreviewed_partial_rows_are_blocked(self):
        links = self.client.get(self.url("/links")).json()
        assert "credits" in links["3"]["blocked"]
        self.txs[1].status = "Partial"
        assert self.client.get(self.url("/links")).json()["2"]["blocked"]
        self.client.put(self.url("/transactions/2/flat"), json={"flat_id": self.flat})
        assert self.client.post(self.url("/transactions/2/receipt"), json={}).status_code == 409
        self.txs[1].reviewed = True
        assert self.client.post(self.url("/transactions/2/receipt"), json={}).status_code == 200

    def test_old_dates_need_other_category_with_reason(self):
        old = tx(IMPS, row=5, date="01-04-2025")
        old.transaction_id = "509199999999"
        self.txs.append(old)
        self.client.put(self.url("/transactions/5/flat"), json={"flat_id": self.flat})
        assert self.client.post(self.url("/transactions/5/receipt"), json={}).status_code == 400
        assert self.client.post(self.url("/transactions/5/receipt"), json={"category": "other"}).status_code == 400
        ok = self.client.post(self.url("/transactions/5/receipt"), json={"category": "other", "comment": "Maintenance Apr 2025"})
        assert ok.status_code == 200, ok.text

    def test_assign_suggested_only_fills_empty(self):
        assert self.client.post(self.url("/assign-suggested")).json()["assigned"] == 2
        assert self.client.post(self.url("/assign-suggested")).json()["assigned"] == 0

    def test_app_shutdown_cleans_extraction_job(self):
        with TestClient(main.app):
            assert os.path.isdir(self.dir.name)
        assert not os.path.exists(self.dir.name)
        assert self.job not in extractor_api._ext.JOBS


if __name__ == "__main__":
    unittest.main()
