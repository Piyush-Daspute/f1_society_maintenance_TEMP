"""Runs only when you supply your own statement and a verified-rows file:
    STATEMENT_PDF=path/to/statement.pdf VERIFIED_ROWS=path/to/verified_rows.json pytest tests/test_real_statement.py
verified_rows.json is a list of {row, post_date, value_date, amount, direction, payment_type, cheque_number,
transaction_id, sender_name, bank}. The safety property tested is: a row may only differ from the verified value
if the tool flagged it (status != Successful). Nothing may be silently wrong."""
import json, os
import pytest
from statement_extractor.pipeline import extract_statement

PDF, TRUTH = os.getenv("STATEMENT_PDF"), os.getenv("VERIFIED_ROWS")
pytestmark = pytest.mark.skipif(not (PDF and TRUTH and os.path.exists(PDF) and os.path.exists(TRUTH)), reason="no real statement supplied")


def test_no_silent_errors_on_verified_rows():
    res = extract_statement(PDF, want_images=False)
    rows = {t.row_number: t for t in res.transactions}
    truth = json.load(open(TRUTH, encoding="utf-8"))
    silent = []
    for d in truth:
        t = rows[d["row"]]
        got = dict(post_date=t.post_date.isoformat(), value_date=t.value_date.isoformat(), amount=str(t.amount), direction=t.direction,
                   payment_type=t.payment_type, cheque_number=t.cheque_number, transaction_id=t.transaction_id,
                   sender_name=t.sender_name, bank=(t.ifsc or t.bank_code))
        wrong = [k for k in got if got[k] != d[k]]
        if wrong and t.status == "Successful":
            silent.append((d["row"], wrong))
    assert not silent, f"silently wrong rows: {silent}"
    assert len(res.transactions) == 371 or os.getenv("EXPECTED_ROWS") is None
