from decimal import Decimal
import pytest
from statement_extractor import consistency
from statement_extractor.models import RawRow
from statement_extractor.transaction_builder import build_transaction
from statement_extractor.validation import parse_amount, parse_date

FOOT = "\nAT 16902 ANAND NAGAR, THANE\n(WEST )"


def raw(desc, credit="", debit="", cheque="", post="01-04-2025", value="01-04-2025", **kw):
    return RawRow(page=1, row_on_page=1, method="excel", post_date=post, value_date=value, description=desc,
                  credit=credit, debit=debit, cheque=cheque, **kw)


IMPS = "DEP TFR\nIMPS/509100000001/ICI-XX422-\nRAVI K/F1501Apri\n0098300000095" + FOOT


def test_credit_row_complete():
    t = build_transaction(raw(IMPS, credit="3,000.00"), 1)
    assert (t.direction, t.amount, t.payment_type, t.sender_name, t.transaction_id) == ("Credit", Decimal("3000.00"), "IMPS", "RAVI K", "509100000001")
    assert t.status == "Successful" and t.flat_number == "501" and t.post_date.isoformat() == "2025-04-01"


def test_indian_grouping_amounts():
    assert parse_amount("14,90,000.00") == (Decimal("1490000.00"), True)
    assert parse_amount("8,99,404.00")[0] == Decimal("899404.00")
    assert parse_amount("1,49,0,000.00")[1] is False        # OCR comma slip
    assert parse_amount("3000.0")[1] is False


def test_invalid_amount_formatting_requires_review():
    t = build_transaction(raw(IMPS, credit="3,0000.00"), 1)
    assert t.status == "Requires manual review" and "amount_format" in {i.code for i in t.issues}


def test_missing_amount_and_both_amounts():
    assert "amount_missing" in {i.code for i in build_transaction(raw(IMPS), 1).issues}
    assert "debit_credit_both" in {i.code for i in build_transaction(raw(IMPS, credit="1.00", debit="1.00"), 1).issues}


def test_date_validation():
    assert parse_date("31-02-2025") is None and parse_date("01-04-2025").isoformat() == "2025-04-01"
    t = build_transaction(raw(IMPS, credit="3,000.00", post="01-04-2028", value="01-04-2025"), 1)
    assert "dates_differ" in {i.code for i in t.issues}
    assert "date_invalid" in {i.code for i in build_transaction(raw(IMPS, credit="3,000.00", post="32-04-2025"), 1).issues}


def test_debit_cheque_uses_column_and_cross_checks_description():
    t = build_transaction(raw("CAS PRES CHQ\nChq No. 319510 UBI   MANGALAM\nSECURITY SERVICE", debit="21,000.00", cheque="319510"), 1)
    assert (t.direction, t.cheque_number, t.cheque_source, t.name_role) == ("Debit", "319510", "column + description", "Payee")
    assert t.status == "Successful"


def test_cheque_column_conflict_is_flagged():
    t = build_transaction(raw("CAS PRES CHQ\nChq No. 319510 UBI   MANGALAM\nSECURITY SERVICE", debit="21,000.00", cheque="319511"), 1)
    assert "cheque_conflict" in {i.code for i in t.issues} and t.cheque_number == "319511"


def test_cheque_number_only_in_column_and_leading_zeros_kept():
    t = build_transaction(raw("BY CLEARING / CHEQUE\nICI   400229011-000096\n400002335", credit="25,000.00", cheque="000096"), 1)
    assert t.cheque_number == "000096" and t.status == "Partial" and t.sender_name == ""


def test_cheque_number_only_in_description():
    t = build_transaction(raw("CREDIT\nChq 426941 AXS PrBr 16902", credit="25,000.00"), 1)
    assert t.cheque_number == "426941" and t.cheque_source.startswith("description")


def test_cheque_missing_everywhere():
    t = build_transaction(raw("CAS PRES CHQ", debit="2,500.00"), 1)
    assert "payee_missing" in {i.code for i in t.issues} and "cheque_missing" in {i.code for i in t.issues}


def test_direction_conflict():
    t = build_transaction(raw(IMPS, debit="3,000.00"), 1)
    assert "direction_conflict" in {i.code for i in t.issues} and t.direction == "Debit"


def test_debit_preserved_for_sweep():
    t = build_transaction(raw("SWEEP TFR DR\n0044656714365" + FOOT, debit="14,90,000.00"), 1)
    assert t.direction == "Debit" and t.amount == Decimal("1490000.00") and t.status == "Successful"


def test_name_with_symbols_is_flagged():
    t = build_transaction(raw("DEP TFR\nIMPS/509100000001/ICI-XX422-\nPARTHA S$/201\n0098300000095" + FOOT, credit="3,000.00"), 1)
    assert "name_chars" in {i.code for i in t.issues}


def test_unrecognised_row_is_kept_not_dropped():
    t = build_transaction(raw("SOMETHING NEW", credit="1.00"), 1)
    assert t.status == "Requires manual review" and t.original_description == "SOMETHING NEW" and t.amount == Decimal("1.00")


# ---- cross-row checks
def make(desc, amt, post="01-04-2025"):
    return build_transaction(raw(desc, credit=amt, post=post, value=post), 0)


def test_similar_amounts_and_descriptions_are_never_merged():
    a = make(IMPS, "3,000.00")
    b = make(IMPS.replace("509100000001", "509100000002"), "3,000.00")
    rows = [a, b]
    for i, t in enumerate(rows, 1):
        t.row_number = i
    consistency.run(rows)
    assert len(rows) == 2 and not any(i.code == "duplicate_txn_id" for t in rows for i in t.issues)


def test_duplicate_transaction_id_flags_both_rows():
    rows = [make(IMPS, "3,000.00"), make(IMPS, "3,000.00")]
    for i, t in enumerate(rows, 1):
        t.row_number = i
    consistency.run(rows)
    assert all("duplicate_txn_id" in {i.code for i in t.issues} for t in rows)


def test_generic_narration_code_is_labelled_not_a_transaction_id():
    neft = lambda utr: "DEP TFR\nNEFT*UBIN0000001*" + utr[:10] + "\n" + utr[10:] + "*ASHA KUMAR PATIL\n0099509044300" + FOOT
    rows = [make(neft("001900000074"), "3,000.00"), make(neft("001900000075"), "3,000.00")]
    for i, t in enumerate(rows, 1):
        t.row_number = i
    consistency.run(rows)
    assert rows[0].transaction_id != rows[1].transaction_id
    assert "NOT a transaction ID" in rows[0].candidate_references[0]


def test_ifsc_outlier_one_char_from_frequent_code():
    rows = []
    for k in range(6):
        rows.append(make(f"DEP TFR\nNEFT*ICIC0SF0002*ICIN1090000\n0{k}001*ASHA KUMAR PATIL\n0099509044300" + FOOT, "3,000.00"))
    rows.append(make("DEP TFR\nNEFT*ICIC0SF0003*ICIN1090000\n09001*ASHA KUMAR PATIL\n0099509044300" + FOOT, "3,000.00"))
    for i, t in enumerate(rows, 1):
        t.row_number = i
    consistency.run(rows)
    assert "code_outlier" in {i.code for i in rows[-1].issues}


def test_out_of_sequence_date_flagged():
    rows = [make(IMPS.replace("0001", f"00{i}0"), "3,000.00", post=d) for i, d in enumerate(["01-04-2025", "02-04-2025", "05-04-2024", "04-04-2025"])]
    for i, t in enumerate(rows, 1):
        t.row_number = i
    consistency.run(rows)
    assert "date_out_of_order" in {i.code for i in rows[2].issues}


def test_name_outlier_against_frequent_name_same_account():
    mk = lambda name, n: make(f"DEP TFR\nIMPS/50910000{n:04d}/ICI-XX995-\n{name}/304\n0098300000095" + FOOT, "3,000.00")
    rows = [mk("PRAMOD M", i) for i in range(4)] + [mk("PRAMOD WM", 9)]
    for i, t in enumerate(rows, 1):
        t.row_number = i
    consistency.run(rows)
    assert "name_outlier" in {i.code for i in rows[-1].issues}
