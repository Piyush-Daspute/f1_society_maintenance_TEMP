"""Transaction-specific parsers for credit narrations: IMPS, NEFT, UPI and INB (internet banking)."""
from __future__ import annotations

import re

from .bank_codes import IFSC_RE, repair_ifsc
from .models import Issue, ParsedFields
from .normalize import join_wrapped

_TITLE = re.compile(r"^(?:Mr|Mrs|Ms|Miss|Shri|Smt|Dr|M/s)\.?\s+", re.I)
_DIGIT_FIX = str.maketrans({"O": "0", "o": "0", "I": "1", "l": "1", "|": "1"})
UTR_SHAPES = (r"[A-Z0-9]{16}", r"\d{12}")          # ICIC/HDFC/AXIS/KOTAK are 16 chars, Union Bank 12 digits


def fix_digits(token: str, p: ParsedFields, what: str) -> str:
    if " " in token:
        p.fixes.append(f"{what} '{token}' had a stray space removed")
        token = token.replace(" ", "")
    fixed = token.translate(_DIGIT_FIX)
    if fixed != token:
        p.fixes.append(f"{what} '{token}' read as '{fixed}'")
    return fixed


def clean_name(name: str) -> str:
    return _TITLE.sub("", re.sub(r"\s+", " ", name or "").strip(" /-*"))


def parse_imps(body, p: ParsedFields):
    s = join_wrapped(body)
    m = re.match(r"^IMPS/(?P<ref>[0-9OIl ]{10,16})/(?P<bank>[A-Za-z0-9]{2,6})-(?P<acct>[Xx*]{1,4}[0-9OIl]{2,4})-(?P<rest>.*)$", s)
    if not m:
        m2 = re.match(r"^IMPS/(?P<ref>[0-9OIl ]{10,16})/(?P<rest>.*)$", s)
        if not m2:
            p.issues.append(Issue("imps_format", "review", "IMPS narration does not follow the expected IMPS/<ref>/<bank>-<a/c>-<name>/<remark> layout"))
            return
        p.tx_id, p.tx_id_type = fix_digits(m2["ref"], p, "IMPS reference"), "IMPS RRN"
        p.remark = m2["rest"].strip()
        p.issues.append(Issue("imps_partial", "review", "IMPS bank code / masked account / sender name could not be separated"))
        return
    p.tx_id, p.tx_id_type = fix_digits(m["ref"], p, "IMPS reference"), "IMPS RRN"
    p.bank_code, p.account = m["bank"].upper(), m["acct"].upper().replace("*", "X")
    rest = m["rest"]
    if "/" in rest:
        name, remark = rest.split("/", 1)
    else:
        name, remark = rest, ""
    p.name, p.name_role, p.remark = clean_name(name), "Sender", remark.strip()
    if len(p.tx_id) != 12:
        p.issues.append(Issue("imps_ref_length", "review", f"IMPS reference has {len(p.tx_id)} digits, expected 12", "Check the digits against the statement image"))
    if not p.name:
        p.issues.append(Issue("name_missing", "review", "Sender name could not be identified"))


def _repair_utr(ref: str, p: ParsedFields) -> str:
    m = re.match(r"^(ICIN|IN|HDFCH|AXOIR|AXOMB|KKBKH|SBINR|SBIN)(.*)$", ref)
    if m and not m.group(2).isdigit():
        fixed = m.group(1) + m.group(2).translate(_DIGIT_FIX)
        if fixed != ref:
            p.fixes.append(f"UTR '{ref}' read as '{fixed}'")
            return fixed
    if re.fullmatch(r"[0-9OIl]{12}", ref) and not ref.isdigit():
        return fix_digits(ref, p, "UTR")
    return ref


def parse_neft(body, p: ParsedFields):
    if not body:
        return
    def _sep(x):
        x = re.sub(r"[\"'\u00b0^]+\*", "*", x)
        return re.sub(r"(?<=\d)[\"'\u00b0](?=[A-Z0-9])", "*", x)
    s, i = _sep(body[0]), 1
    while s.count("*") < 3 and i < len(body):       # the UTR is hard-wrapped mid-number: no space
        s += _sep(body[i])
        i += 1
    tail = body[i:]
    if any(re.search(r"[\"'\u00b0^]", ln) for ln in body[:i]):
        p.fixes.append("NEFT separator '*' was read as a quote mark")
    parts = s.split("*")
    if len(parts) < 4:
        p.issues.append(Issue("neft_format", "review", "NEFT narration does not follow NEFT*<IFSC>*<UTR>*<name>"))
        return
    ifsc, repaired = repair_ifsc(parts[1])
    if repaired:
        p.fixes.append(f"IFSC '{parts[1]}' read as '{ifsc}' (5th IFSC character is always 0)")
    p.ifsc, p.bank_code = ifsc, ifsc[:4]
    if not IFSC_RE.match(ifsc):
        p.issues.append(Issue("ifsc_shape", "review", f"'{ifsc}' is not a valid IFSC shape (4 letters, 0, 6 letters/digits)"))
    ref = _repair_utr(re.sub(r"\s+", "", parts[2]).upper(), p)
    p.tx_id, p.tx_id_type = ref, "UTR"
    if not any(re.fullmatch(shape, ref) for shape in UTR_SHAPES):
        p.issues.append(Issue("utr_shape", "review", f"UTR '{ref}' has an unusual length/format ({len(ref)} characters)",
                              "NEFT UTRs on this statement are 16 letters/digits (or 12 digits); check for a dropped or extra character"))
    name = parts[3]
    if tail:
        name += " " + " ".join(tail)
    p.name, p.name_role = clean_name(name), "Sender"
    if len(parts) > 4:
        extra = "*".join(parts[4:]).strip()
        p.other.append(f"Extra text after the sender name: '*{extra}' (likely a truncated name part; kept out of Sender Name)")
        p.issues.append(Issue("name_suffix", "info", f"Sender name is followed by '*{extra}' in the narration"))
    if not p.name:
        p.issues.append(Issue("name_missing", "review", "Sender name could not be identified"))


def parse_upi(body, p: ParsedFields):
    s = join_wrapped(body)
    m = re.match(r"^UPI/(?P<dir>CR|DR)/(?P<ref>[0-9OIl ]{10,16})/(?P<rest>.*)$", s)
    if not m:
        p.issues.append(Issue("upi_format", "review", "UPI narration does not follow UPI/CR|DR/<ref>/<name>/<bank>/<upi id>/<remark>"))
        return
    p.direction_hint = "Credit" if m["dir"] == "CR" else "Debit"
    p.tx_id, p.tx_id_type = fix_digits(m["ref"], p, "UPI reference"), "UPI RRN"
    if len(p.tx_id) != 12:
        p.issues.append(Issue("upi_ref_length", "review", f"UPI reference has {len(p.tx_id)} digits, expected 12", "Check the digits against the statement image"))
    fields = m["rest"].split("/", 3)
    if len(fields) < 3:
        p.issues.append(Issue("upi_partial", "review", "UPI narration is missing the bank / UPI id fields"))
        p.name, p.name_role = clean_name(fields[0]), "Sender"
        return
    name, bank, uid = fields[0], fields[1].strip(), fields[2].strip()
    p.name, p.name_role = clean_name(name), "Sender"
    p.bank_code, p.uid = bank.upper(), uid
    p.remark = fields[3].strip() if len(fields) > 3 else ""
    if not re.fullmatch(r"[A-Z]{4}", p.bank_code):
        p.issues.append(Issue("upi_bank", "review", f"UPI bank code '{bank}' is not a 4-letter code"))
    if not p.name:
        p.issues.append(Issue("name_missing", "review", "Sender name could not be identified"))
    if not p.uid:
        p.issues.append(Issue("uid_missing", "partial", "UPI id not present in the narration"))
    if re.fullmatch(r"\d{10}", p.uid):
        p.other.append("UPI id is a 10-digit mobile number")


def parse_inb(body, p: ParsedFields):
    of_idx = next((i for i, ln in enumerate(body) if re.match(r"^[0-9OIl]{10,16}\s+OF\b", ln)), None)
    first = re.sub(r"^INB\s*(?:MBS)?\s*", "", body[0], flags=re.I) if body else ""
    if of_idx is None:
        p.issues.append(Issue("inb_format", "review", "INB narration has no '<account> OF <name>' line"))
        p.remark = join_wrapped([first] + body[1:]).strip()
        return
    remark_lines = ([first] if first else []) + body[1:of_idx]
    p.remark = " ".join(remark_lines).strip()
    m = re.match(r"^(?P<acct>[0-9OIl]{10,16})\s+OF\b\s*(?P<name>.*)$", body[of_idx])
    p.account = fix_digits(m["acct"], p, "account number")
    name = " ".join([m["name"]] + body[of_idx + 1:])
    p.name, p.name_role = clean_name(name), "Sender"
    tag = re.match(r"^([A-Z]{4,}?)([1-9]\d{2})(?=[A-Za-z]|$)", p.remark.replace(" ", ""))
    if tag:
        p.uid = tag.group(1)
    p.candidates.append((p.account, "account"))
    if not p.name:
        p.issues.append(Issue("name_missing", "review", "Sender name could not be identified"))
    if not p.remark:
        p.issues.append(Issue("remark_missing", "info", "No remark text on this internet-banking transfer"))
