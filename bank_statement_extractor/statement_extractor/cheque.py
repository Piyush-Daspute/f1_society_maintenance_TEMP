"""Cheque-related and other non-sender narrations (cheque presented/cleared/credited, sweeps, fees)."""
from __future__ import annotations

import re

from .models import Issue, ParsedFields
from .normalize import join_wrapped
from .sender_parsers import clean_name, fix_digits

_GENERIC_PAYEE = {"sbi", "trf", "bt", "by tr", "trf to tdr"}


def _of_account(body, p: ParsedFields, role: str):
    """'<13 digit account> OF <name>' lines used by transfers; returns remaining header lines."""
    idx = next((i for i, ln in enumerate(body) if re.match(r"^[0-9OIl]{10,16}\s+OF\b", ln)), None)
    if idx is None:
        return body
    m = re.match(r"^(?P<acct>[0-9OIl]{10,16})\s+OF\b\s*(?P<name>.*)$", body[idx])
    p.account = fix_digits(m["acct"], p, "account number")
    p.name, p.name_role = clean_name(" ".join([m["name"]] + body[idx + 1:])), role
    p.candidates.append((p.account, "account"))
    return body[:idx]


def parse_cheque_presented(body, p: ParsedFields):
    s = " ".join(body)
    m = re.match(r"^Chq\s*No\.?\s*(?P<no>\d{4,8})\s+(?P<bank>[A-Za-z]{3})\s+(?P<payee>.+)$", s)
    if m:                                                   # "Chq No. 319510 UBI   MANGALAM SECURITY SERVICE"
        p.cheque_no_desc, p.bank_code = m["no"], m["bank"].upper()
        p.name, p.name_role = clean_name(m["payee"]), "Payee"
        return
    m = re.match(r"^Chq\s*(?:No\.?)?\s*(?P<no>\d{4,8})\s+Sess\s+(?P<sess>\d+)\s+(?P<payee>.+?)\s+(?P<ref>\d{6,10})$", s)
    if m:                                                   # "Chq 319557 Sess 6 MANGAL SECURITY FORCE 000048298"
        p.cheque_no_desc = m["no"]
        p.name, p.name_role = clean_name(m["payee"]), "Payee"
        p.other.append(f"Clearing session {m['sess']}; clearing serial {m['ref']}")
        p.candidates.append((m["ref"], "clearing serial"))
        return
    m = re.match(r"^Chq\s*(?:No\.?)?\s*(?P<no>\d{4,8})\b(?P<rest>.*)$", s)
    if m:
        p.cheque_no_desc = m["no"]
        p.issues.append(Issue("payee_unparsed", "review", "Cheque number found but bank / payee could not be separated"))
        p.other.append("Unparsed text after cheque number: " + m["rest"].strip())
        return
    if not s.strip():
        p.issues.append(Issue("payee_missing", "partial", "Description carries no cheque number or payee; only the cheque column identifies this row"))
        return
    p.issues.append(Issue("cheque_format", "review", "Cheque narration does not follow a known layout"))


def parse_cheque_dr_thru(body, p: ParsedFields):
    s = " ".join(body)
    m = re.match(r"^(?P<bank>[A-Za-z]{3})\s+(?P<serial>\d{5,9})\s*(?P<payee>.*)$", s)
    if not m:
        p.issues.append(Issue("cheque_format", "review", "'DR THRU CHQ' narration does not follow '<bank> <serial><payee>'"))
        return
    p.bank_code = m["bank"].upper()
    p.other.append(f"Instrument serial {m['serial']}")
    p.candidates.append((m["serial"], "instrument serial"))
    payee = clean_name(m["payee"])
    if payee.lower() in _GENERIC_PAYEE or not payee:
        if payee:
            p.remark = payee
        p.name_expected = False
        p.other.append("No payee name in the narration" + (f" (remark: '{payee}')" if payee else ""))
        p.issues.append(Issue("payee_missing", "partial", "Payee not stated (internal transfer or remark only)"))
    else:
        p.name, p.name_role = payee, "Payee"


def parse_cheque_xfer(body, p: ParsedFields):
    head = _of_account(body, p, "Payee")
    mode = " ".join(head).strip()
    if mode:
        p.remark = mode
    if not p.name:
        p.issues.append(Issue("payee_missing", "review", "Payee name could not be identified in the cheque transfer"))


def parse_cheque_clearing(body, p: ParsedFields):
    m = re.match(r"^(?P<bank>[A-Za-z]{3})\s+(?P<micr>\d[\d ]{7,10}\d)-(?P<no>\d{4,8})\s*$", body[0]) if body else None
    if not m:
        p.issues.append(Issue("cheque_format", "review", "'BY CLEARING / CHEQUE' narration does not follow '<bank> <MICR>-<cheque no>'"))
        return
    p.bank_code, p.cheque_no_desc = m["bank"].upper(), m["no"]
    p.other.append(f"Drawee bank MICR {m['micr'].replace(' ', '')}")
    for extra in body[1:]:
        if re.fullmatch(r"\d{9}", extra):
            p.other.append(f"Trailing code {extra}")
            p.candidates.append((extra, "bank code"))
    p.name_expected = False
    p.issues.append(Issue("depositor_unknown", "partial", "Depositor (who issued the cheque) is not stated in the bank narration",
                          "Identify the payer from the cheque or the society records"))


def parse_cheque_credit(body, p: ParsedFields):
    s = " ".join(body)
    m = re.match(r"^Chq\s*(?P<no>\d{4,8})\s+(?P<bank>[A-Za-z]{3})\s+PrBr\s+(?P<br>\d{4,6})$", s)
    if not m:
        p.issues.append(Issue("cheque_format", "review", "'CREDIT' cheque narration does not follow 'Chq <no> <bank> PrBr <branch>'"))
        return
    p.bank_code, p.cheque_no_desc = m["bank"].upper(), m["no"]
    p.other.append(f"Presenting branch {m['br']}")
    p.name_expected = False
    p.issues.append(Issue("depositor_unknown", "partial", "Depositor (who issued the cheque) is not stated in the bank narration",
                          "Identify the payer from the cheque or the society records"))


def parse_sweep(body, p: ParsedFields, narration: str, credit: bool):
    if credit:
        _of_account(body, p, "Own account")
        p.other.append("Sweep deposit from the society's own linked account")
    else:
        p.account = narration
        if narration:
            p.candidates.append((narration, "account"))
        p.other.append("Sweep transfer to the society's own linked account")
        p.name_expected = False


def parse_cash(body, p: ParsedFields):
    p.name_expected = False
    p.other.append("Cash withdrawal by cheque")


def parse_fees(body, p: ParsedFields):
    p.name_expected = False
    p.other.append("Bank charge: " + " ".join(body) if body else "Bank charge")
