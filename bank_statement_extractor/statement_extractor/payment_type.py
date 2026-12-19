"""Payment type identification from the category line and the first narration line."""
from __future__ import annotations

import re

CATEGORY_TYPES = {
    "CAS PRES CHQ": ("Cheque", "cheque_presented", "Debit"),
    "DR THRU CHQ": ("Cheque", "cheque_dr_thru", "Debit"),
    "CAS CHQ XFER WD": ("Cheque", "cheque_xfer", "Debit"),
    "BY CLEARING / CHEQUE": ("Cheque", "cheque_clearing", "Credit"),
    "CAS CASH CHEQUE": ("Cash Withdrawal", "cash_cheque", "Debit"),
    "SWEEP TFR DR": ("Sweep Transfer", "sweep_dr", "Debit"),
    "SWEEP TRF CREDT": ("Sweep Transfer", "sweep_cr", "Credit"),
    "AC KEEPING FEES": ("Bank Charges", "fees", "Debit"),
}


def detect(category: str, body: list[str]) -> tuple[str, str, str]:
    """-> (payment_type, parser_key, direction_hint)"""
    first = body[0] if body else ""
    if category in CATEGORY_TYPES:
        return CATEGORY_TYPES[category]
    if category == "CREDIT":
        if re.match(r"^Chq\b", first, re.I):
            return "Cheque", "cheque_credit", "Credit"
        return "Other", "other", "Credit"
    if re.match(r"^IMPS/", first, re.I):
        return "IMPS", "imps", "Credit" if category == "DEP TFR" else ""
    if re.match(r"^NEFT\*", first, re.I):
        return "NEFT", "neft", "Credit" if category == "DEP TFR" else ""
    if re.match(r"^UPI/", first, re.I):
        return "UPI", "upi", "Credit" if category == "DEP TFR" else ""
    if re.match(r"^INB\b", first, re.I):
        return ("INB MBS" if re.match(r"^INB\s*MBS\b", first, re.I) else "INB"), "inb", "Credit" if category == "DEP TFR" else ""
    text = " ".join(body).upper()
    for kw, key in (("IMPS", "imps"), ("NEFT", "neft"), ("UPI", "upi")):
        if re.search(rf"\b{kw}\b", text):
            return kw, key, ""        # keyword seen but not in the expected position -> parsers will flag it
    return "Other", "other", ""
