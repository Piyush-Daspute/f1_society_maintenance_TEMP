"""Description parser: dispatches a description to the transaction-specific parser."""
from __future__ import annotations

from . import cheque, sender_parsers as sp
from .models import Issue, ParsedFields
from .normalize import normalize_description, split_description
from .payment_type import detect
from .bank_codes import bank_name_for
from .remark import analyze_remark


def parse_description(raw: str) -> tuple[ParsedFields, str, dict]:
    """-> (parsed fields, normalized_description, remark analysis). `raw` is never modified."""
    normalized, fixes = normalize_description(raw)
    lines = normalized.split("\n") if normalized else []
    category, body, narration, footer = split_description(lines)
    p = ParsedFields(category=category, narration_code=narration, fixes=list(fixes))
    p.payment_type, p.kind, p.direction_hint = detect(category, body)
    if not normalized:
        p.issues.append(Issue("description_missing", "review", "Description is empty"))
        return p, normalized, {}
    k = p.kind
    if k == "imps":
        sp.parse_imps(body, p)
    elif k == "neft":
        sp.parse_neft(body, p)
    elif k == "upi":
        sp.parse_upi(body, p)
    elif k == "inb":
        sp.parse_inb(body, p)
    elif k == "cheque_presented":
        cheque.parse_cheque_presented(body, p)
    elif k == "cheque_dr_thru":
        cheque.parse_cheque_dr_thru(body, p)
    elif k == "cheque_xfer":
        cheque.parse_cheque_xfer(body, p)
    elif k == "cheque_clearing":
        cheque.parse_cheque_clearing(body, p)
    elif k == "cheque_credit":
        cheque.parse_cheque_credit(body, p)
    elif k in ("sweep_dr", "sweep_cr"):
        cheque.parse_sweep(body, p, narration, credit=(k == "sweep_cr"))
    elif k == "cash_cheque":
        cheque.parse_cash(body, p)
    elif k == "fees":
        cheque.parse_fees(body, p)
    else:
        p.issues.append(Issue("type_unrecognized", "review", "Payment type / narration layout not recognised",
                              "Read the original description and fill the fields manually"))
    if k in ("imps", "neft", "upi", "inb") and category and category != "DEP TFR":
        p.issues.append(Issue("category_unexpected", "review", f"Narration starts with '{category}', not DEP TFR"))
    # generic narration code: never a transaction id (analysed across rows later)
    if narration and k not in ("sweep_dr",):
        p.candidates.append((narration, "narration code"))
    remark_info = analyze_remark(p.remark, p.uid) if k in ("imps", "upi", "inb") else {}
    if k == "upi" and p.remark:
        remark_info = analyze_remark(p.remark, p.uid)
    p.bank_name = bank_name_for(p.bank_code) if hasattr(p, "bank_name") else ""
    return p, normalized, remark_info
