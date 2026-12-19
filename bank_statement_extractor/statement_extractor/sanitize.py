"""Anonymizer: produce shareable output (sample files, test fixtures) with no real names or identifiers.
Deterministic: the same real value always maps to the same fake value, so patterns (repeat payers,
repeat bank codes, uniqueness of references) stay intact."""
from __future__ import annotations

import copy
import hashlib
import re

_FIRST = ["ASHA", "BIMAL", "CHETAN", "DEEPA", "ESHAN", "FARHAN", "GITA", "HARSH", "INDU", "JAY", "KIRAN", "LATA", "MANOJ", "NEHA", "OMKAR", "PRIYA"]
_LAST = ["SHARMA", "PATEL", "NAIR", "IYER", "KULKARNI", "JOSHI", "VERMA", "REDDY", "SINGH", "MEHTA", "DESAI", "BOSE"]


def _h(value: str, salt: str = "") -> int:
    return int(hashlib.sha256((salt + value.upper()).encode()).hexdigest(), 16)


def fake_name(name: str) -> str:
    if not name:
        return name
    n = _h(name)
    return f"{_FIRST[n % len(_FIRST)]} {_LAST[(n // 16) % len(_LAST)]}"


def fake_digits(value: str) -> str:
    out, n = [], _h(value, "d")
    for i, ch in enumerate(value):
        if ch.isdigit():
            out.append(str((int(ch) + (n >> (i * 3)) % 9 + 1) % 10))
        else:
            out.append(ch)
    return "".join(out)


def fake_token(value: str) -> str:
    if not value:
        return value
    n = _h(value, "t")
    return "".join(str((n >> i) % 10) if c.isdigit() else chr(97 + (n >> i) % 26) if c.islower() else chr(65 + (n >> i) % 26) if c.isupper() else c
                   for i, c in enumerate(value))


_NAME_MESSAGES = {"name_outlier", "name_chars", "ocr_unresolved", "ocr_voted", "code_outlier", "name_suffix", "remark_cheque",
                  "date_ocr_disagree", "amount_ocr_disagree", "cheque_ocr_disagree"}


def _flex(name: str) -> str:
    return r"\s*".join(re.escape(w) for w in name.split())


def sanitize_transaction(t):
    s = copy.deepcopy(t)
    text = t.original_description
    if t.sender_name and t.name_role != "Own account":
        base = t.sender_name
        variants = {base, re.sub(r"\*.*$", "", base)}
        variants |= {" ".join(base.split()[:k]) for k in range(1, len(base.split()))}
        for real in sorted((v for v in variants if len(v) >= 3), key=len, reverse=True):
            text = re.sub(_flex(real), fake_name(base), text, flags=re.I) if real == base else text
        for real in sorted((v for v in variants if len(v) >= 3 and v != base), key=len, reverse=True):
            text = re.sub(_flex(real), fake_name(base), text, flags=re.I)
    if t.sender_name and t.name_role != "Own account":
        for w in re.split(r"[\s*]+", t.sender_name):
            if len(w) >= 4:
                text = re.sub(re.escape(w), "XXXX", text, flags=re.I)
        text = re.sub(r"ATIT", "XXXX", text, flags=re.I)
    text = re.sub(r"[A-Z]{6,}\d{2,}[A-Za-z0-9]*", "TAG000", text)
    text = re.sub(r"SUKUR", "SOCIETY", text, flags=re.I)
    if t.sender_uid:
        text = re.sub(re.escape(t.sender_uid), fake_token(t.sender_uid), text, flags=re.I)
    text = re.sub(r"(?<![\d])(\d[\d ]{6,}\d)(?![\d])", lambda m: fake_digits(m.group(1)) if len(m.group(1).replace(" ", "")) >= 8 else m.group(1), text)
    s.original_description = text
    s.normalized_description = ""
    s.sender_name = fake_name(t.sender_name) if t.sender_name and t.name_role != "Own account" else t.sender_name
    s.sender_uid = fake_token(t.sender_uid) if t.sender_uid else ""
    s.transaction_id = fake_digits(t.transaction_id) if t.transaction_id else ""
    s.account_identifier = fake_digits(t.account_identifier) if t.account_identifier and not t.account_identifier.startswith("XX") else t.account_identifier
    s.candidate_references, s.other_details, s.remark, s.raw_ocr, s.edited_fields = [], [], "", {}, {}
    s.issues = [i for i in s.issues if i.severity != "info"]
    for i in s.issues:
        i.suggestion = ""
        if i.code in _NAME_MESSAGES:
            i.message = f"({i.code}: details removed in the sanitized sample)"
    return s
