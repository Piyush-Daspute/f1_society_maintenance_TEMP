"""Turns a RawRow into a validated Transaction (dates, amounts, cheque reconciliation, OCR cross-checks)."""
from __future__ import annotations

import re
from decimal import Decimal

from . import bank_codes
from .description_parser import parse_description
from .models import Issue, RawRow, Transaction
from .scoring import score_transaction
from .validation import parse_amount, parse_date

CHEQUE_EXPECTED = {"cheque_presented", "cheque_dr_thru", "cheque_xfer", "cheque_clearing", "cash_cheque"}


def _digits_only(s: str) -> str:
    return re.sub(r"\D", "", s or "")


def build_transaction(raw: RawRow, row_number: int) -> Transaction:
    t = Transaction(row_number=row_number, page=raw.page, original_description=raw.description,
                    raw_cheque_column=raw.cheque)
    issues: list[Issue] = []
    ocr_row = raw.method == "ocr"

    # ---- dates
    t.post_date, t.value_date = parse_date(raw.post_date), parse_date(raw.value_date)
    for col, val in (("Post date", t.post_date), ("Value date", t.value_date)):
        if val is None:
            issues.append(Issue("date_invalid", "review", f"{col} is missing or not a valid date (read as '{raw.post_date if col.startswith('Post') else raw.value_date}')"))
    if ocr_row:
        for col, val in (("post_date", t.post_date), ("value_date", t.value_date)):
            alt = parse_date(raw.date_alt.get(col, ""))
            if val and alt and alt != val:
                issues.append(Issue("date_ocr_disagree", "review", f"Two OCR passes read the {col.replace('_', ' ')} differently",
                                    f"Second pass read {alt.strftime('%d-%m-%Y')}"))
    if t.post_date and t.value_date and t.post_date != t.value_date:
        issues.append(Issue("dates_differ", "review", "Post date and value date differ (they are identical elsewhere on this statement)",
                            "Verify both dates against the statement image; they can legitimately differ"))

    # ---- amount & direction
    debit, d_ok = parse_amount(raw.debit)
    credit, c_ok = parse_amount(raw.credit)
    for name, val, ok, txt in (("Debit", debit, d_ok, raw.debit), ("Credit", credit, c_ok, raw.credit)):
        if txt and (val is None or not ok):
            issues.append(Issue("amount_format", "review", f"{name} amount '{txt}' is not valid currency formatting (likely an OCR slip)",
                                "Check the amount digits and comma placement against the statement image"))
    if ocr_row:
        for name, val, txt in (("debit", debit, raw.debit), ("credit", credit, raw.credit)):
            alt, _ = parse_amount(raw.amount_alt.get(name, ""))
            if (txt or raw.amount_alt.get(name)) and alt != val:
                issues.append(Issue("amount_ocr_disagree", "review", f"Two OCR passes read the {name} amount differently",
                                    f"Second pass read '{raw.amount_alt.get(name, '')}'"))
    if debit is not None and credit is not None:
        issues.append(Issue("debit_credit_both", "review", "Both a debit and a credit amount were read for this row"))
        t.amount, t.direction = None, ""
    elif debit is not None:
        t.amount, t.direction = debit, "Debit"
    elif credit is not None:
        t.amount, t.direction = credit, "Credit"
    else:
        issues.append(Issue("amount_missing", "review", "No debit or credit amount could be read for this row"))
    if t.amount is not None and t.amount == 0:
        issues.append(Issue("amount_zero", "review", "Amount is zero"))
    bal, bal_ok = parse_amount(re.sub(r"(?i)\s*(cr|dr)\.?$", "", raw.balance or ""))
    if bal is not None and bal_ok:
        t.balance = bal

    # ---- description
    parsed, t.normalized_description, remark = parse_description(raw.description)
    issues.extend(parsed.issues)
    if ocr_row and raw.ocr_vote.startswith(("majority", "shape-valid")):
        how = "by majority" if raw.ocr_vote.startswith("majority") else "as the only reading that passes the structural checks"
        issues.append(Issue("ocr_voted", "partial", f"OCR passes did not agree unanimously; the reading used was chosen {how} ({raw.ocr_vote.split(' ')[1]} passes)",
                            ("Other reading: " + raw.description_alt.replace("\n", " | ")) if raw.description_alt else ""))
    elif ocr_row and raw.ocr_vote == "unresolved":
        issues.append(Issue("ocr_unresolved", "review", "OCR readings of this description disagree and no reading won a clear majority",
                            "Candidates: " + " || ".join(dict.fromkeys(c.replace("\n", " | ") for c in raw.description_candidates))[:600]))
    t.statement_category, t.payment_type = parsed.category, parsed.payment_type
    t.name_role, t.sender_name, t.sender_uid = parsed.name_role, parsed.name, parsed.uid
    t.bank_code, t.ifsc, t.account_identifier = parsed.bank_code, parsed.ifsc, parsed.account
    t.bank_name = bank_codes.bank_name_for(parsed.bank_code)
    t.transaction_id, t.transaction_id_type = parsed.tx_id, parsed.tx_id_type
    t.remark = parsed.remark
    if remark:
        t.flat_number, t.flat_confidence = remark.get("flat", ""), remark.get("flat_confidence", "")
        t.purpose = remark.get("purpose", "")
        if remark.get("months"):
            parsed.other.append("Months mentioned: " + ", ".join(remark["months"]))
        parsed.other.extend(remark.get("notes", []))
        if any("cheque number even though" in n for n in remark.get("notes", [])):
            issues.append(Issue("remark_cheque", "review", "Remark mentions a cheque number but the payment mode is not a cheque",
                                "Confirm whether this credit is the cheque mentioned in the remark"))
    t.other_details = list(parsed.other)
    t.candidate_references = [f"{v} [{k}]" for v, k in parsed.candidates]

    # ---- cheque number: separate column is authoritative, description is a cross-check
    col = raw.cheque.strip()
    if col and not col.isdigit():
        issues.append(Issue("cheque_col_format", "review", f"Cheque/reference column '{col}' is not numeric"))
    desc_no = parsed.cheque_no_desc
    if col and desc_no:
        if col == desc_no:
            t.cheque_number, t.cheque_source = col, "column + description"
        else:
            t.cheque_number, t.cheque_source = col, "column (conflicts with description)"
            issues.append(Issue("cheque_conflict", "review", f"Cheque column says {col} but the description says {desc_no}",
                                f"Use the number printed on the cheque; column={col}, description={desc_no}"))
    elif col:
        t.cheque_number, t.cheque_source = col, "column"
        if parsed.kind.startswith("sweep"):
            t.other_details.append("Cheque/reference column on a sweep entry refers to the related cheque")
    elif desc_no:
        t.cheque_number, t.cheque_source = desc_no, "description (column empty)"
        t.other_details.append("Cheque number taken from the description; the cheque column is empty")
    elif parsed.kind in CHEQUE_EXPECTED or parsed.kind == "cheque_credit":
        issues.append(Issue("cheque_missing", "review", "No cheque number in the column or in the description"))
    if ocr_row and col:
        alt = raw.amount_alt.get("cheque", "")
        if alt and alt != col:
            issues.append(Issue("cheque_ocr_disagree", "review", "Two OCR passes read the cheque column differently", f"Second pass read '{alt}'"))

    # ---- direction vs narration
    if parsed.direction_hint and t.direction and parsed.direction_hint != t.direction:
        issues.append(Issue("direction_conflict", "review",
                            f"Narration implies a {parsed.direction_hint.lower()} but the amount is in the {t.direction.lower()} column"))

    # ---- OCR repairs are reported, not hidden
    for fix in parsed.fixes:
        issues.append(Issue("ocr_repair", "info", "OCR repair applied while parsing: " + fix))

    if parsed.name and re.search(r"[^A-Za-z .'&-]", parsed.name):
        issues.append(Issue("name_chars", "review", f"Name '{parsed.name}' contains digits or symbols (likely an OCR slip)",
                            "Check the name against the statement image"))
    for note in raw.notes:
        issues.append(Issue("row_note", "info", note))
    # ---- sender expected?
    if parsed.name_expected and not parsed.name and parsed.kind not in ("other", "") and \
            not any(i.code in ("name_missing", "payee_missing", "payee_unparsed", "type_unrecognized") for i in issues):
        issues.append(Issue("name_missing", "review", "Name could not be identified"))

    t.issues = issues
    confs = [c for c in (raw.cell_conf.get(k) for k in ("description", "debit", "credit", "post_date", "value_date", "cheque")) if c is not None]
    t.confidence, t.status = score_transaction(issues, confs if ocr_row else [], fixes=len(parsed.fixes))
    t.raw_ocr = {"description": raw.description, "description_candidates": raw.description_candidates, "ocr_vote": raw.ocr_vote,
                 "cells": {"post_date": raw.post_date, "value_date": raw.value_date, "cheque": raw.cheque,
                           "debit": raw.debit, "credit": raw.credit, "balance": raw.balance},
                 "second_pass": {**raw.date_alt, **raw.amount_alt}, "confidence": raw.cell_conf, "method": raw.method,
                 "narration_code": parsed.narration_code}
    return t
