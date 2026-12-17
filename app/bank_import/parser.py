"""Deterministic parser for SBI-style bank statement descriptions."""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass


PARSER_VERSION = "2"


@dataclass(frozen=True)
class ParsedDescription:
    transaction_type: str
    transaction_id: str | None
    reference_type: str | None
    reference_verified: bool
    remitter_name: str | None
    remitter_identifier: str | None
    uid: str | None
    upi_identifier: str | None
    credit_indicator: str | None
    bank_identifier: str | None
    possible_flat_number: str | None
    flat_match_confidence: str | None
    payment_purpose: str | None
    parser_warnings: tuple[str, ...]
    parser_status: str
    normalized_description: str


@dataclass(frozen=True)
class LegacyParsedTransaction:
    transaction_date: str | None = None
    remitter_name: str | None = None
    amount_minor: int | None = None
    ifsc: str | None = None
    utr: str | None = None
    canonical_utr: str | None = None
    credited_account_suffix: str | None = None
    errors: tuple[str, ...] = ()


def normalize_description(value: str) -> str:
    text = unicodedata.normalize("NFKC", value or "")
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r" *\n *", "\n", text)
    return text.strip()


def detect_transaction_type(text: str) -> str:
    upper = text.upper()
    if re.search(r"\bIMPS\b", upper):
        return "IMPS"
    if re.search(r"\bNEFT\b", upper):
        return "NEFT"
    if re.search(r"\bUPI\b", upper):
        return "UPI"
    if re.search(r"\bINB\s*MBS\b", upper):
        return "INB MBS"
    if re.search(r"\b(?:CAS\s+PRES\s+CHQ|CHQ(?:UE)?(?:\s+NO\.?)?)\b", upper):
        return "Cheque deposit"
    return "Other"


def extract_reference(text: str, transaction_type: str) -> tuple[str | None, str | None, bool]:
    if transaction_type == "IMPS":
        match = re.search(r"\bIMPS\s*/\s*(\d{8,25})\b", text, re.I)
        return (match.group(1) if match else None, "utr" if match else None, bool(match))
    if transaction_type == "UPI":
        match = re.search(r"\bUPI\s*/\s*(CR|DR)\s*/\s*(\d{8,25})\b", text, re.I)
        return (match.group(2) if match else None, "utr" if match else None, bool(match))
    if transaction_type == "NEFT":
        match = re.search(
            r"\bNEFT\s*\*\s*([A-Z]{4}0[A-Z0-9]{6})\s*\*\s*([0-9][0-9\s]{7,30}?)\s*\*",
            text,
            re.I,
        )
        if match:
            reference = re.sub(r"\D", "", match.group(2))
            if 8 <= len(reference) <= 25:
                return reference, "candidate", False
        return None, None, False
    if transaction_type == "INB MBS":
        match = re.search(r"\b(\d{10,18})\s+OF\b", text, re.I)
        return (match.group(1) if match else None, "candidate" if match else None, False)
    if transaction_type == "Cheque deposit":
        match = re.search(r"\b(?:CHQ|CHEQUE)\s*(?:NO\.?)?\s*[:#/-]?\s*(\d{4,})", text, re.I)
        return (match.group(1).strip() if match else None, "cheque" if match else None, bool(match))
    return (None, None, False)


def _upi_components(text: str) -> tuple[str, str, str, str] | None:
    match = re.search(
        r"\bUPI\s*/\s*(?:CR|DR)\s*/\s*\d{8,25}\s*/(.*?)(?=\n\s*\d{10,}\b|\n\s*AT\b|$)",
        text,
        re.I | re.S,
    )
    if not match:
        return None
    fields = [re.sub(r"\s+", " ", part).strip() for part in match.group(1).split("/")]
    if len(fields) < 3:
        return None
    if len(fields) >= 4:
        upi_identifier, flat_number = fields[2], fields[3]
    elif re.fullmatch(r"\d{3,4}", fields[2]):
        upi_identifier, flat_number = "", fields[2]
    else:
        upi_identifier, flat_number = fields[2], ""
    return fields[0], fields[1], upi_identifier, flat_number


def extract_remitter(text: str, transaction_type: str) -> tuple[str | None, str | None]:
    if transaction_type == "IMPS":
        match = re.search(r"\bIMPS\s*/\s*\d{8,25}\s*/\s*([^/\n]+)", text, re.I)
        if match:
            segment = match.group(1).strip()
            bank = extract_bank_identifier(segment)
            if bank and segment.upper().startswith(bank.upper()):
                segment = segment[len(bank):].lstrip("- ")
            remitter = re.split(r"\bF\s*\d", segment, maxsplit=1)[0].strip(" /-")
            return (remitter or None, None)
    if transaction_type == "NEFT":
        match = re.search(
            r"\bNEFT\s*\*\s*[A-Z]{4}0[A-Z0-9]{6}\s*\*\s*[0-9][0-9\s]{7,30}?\s*\*\s*([^\n*]+)",
            text,
            re.I,
        )
        if match:
            name = re.sub(r"\s+", " ", match.group(1)).strip(" /-")
            return (name or None, None)
    if transaction_type == "UPI":
        components = _upi_components(text)
        if components:
            return (components[0].strip(" /") or None, None)
    if transaction_type == "INB MBS":
        match = re.search(
            r"\bOF\s+(?:Mr\.?\s*)?(.+?)(?=\n\s*(?:AT\b|\d{10,}\s+OF\b)|$)",
            text,
            re.I | re.S,
        )
        if match:
            name = re.sub(r"[^A-Z .'-]", " ", match.group(1), flags=re.I)
            name = re.sub(r"\s+", " ", name).strip(" /.-")
            return (name or None, None)
    if transaction_type == "Cheque deposit":
        match = re.search(r"\b(?:CHQ|CHEQUE)\s*(?:NO\.?)?\s*[:#/-]?\s*\d+\s*(.*)", text, re.I | re.S)
        if match:
            parts = []
            for line in match.group(1).splitlines():
                line = line.strip()
                if not line or re.match(r"AT\b", line, re.I):
                    break
                parts.append(line)
            name = re.sub(r"\s+", " ", " ".join(parts)).strip(" /")
            bank = extract_bank_identifier(name)
            if bank and name.upper().startswith(bank):
                name = name[len(bank):].strip(" -/")
            return (name or None, None)
    return (None, None)


def extract_flat_candidate(text: str) -> tuple[str | None, str | None]:
    explicit_patterns = (
        r"\bF\s*([0-9])\s+([0-9]{3})\b",
        r"\bF\s*([0-9]{3,4})(?=\b|[A-Z])",
        r"/F\s*([0-9]{3,4})(?=\b|[A-Z])",
        r"\bFLAT\s*[-#:]?\s*([0-9]{3,4})\b",
        r"[A-Z]+\s*([1-9][0-9]{2,3})(?=MAINT|NOC|APRIL)",
    )
    for pattern in explicit_patterns:
        match = re.search(pattern, text, re.I)
        if match:
            value = "".join(re.sub(r"\D", "", group or "") for group in match.groups())
            return (value or None, "explicit" if value else None)
    if detect_transaction_type(text) == "UPI":
        components = _upi_components(text)
        if components and re.fullmatch(r"\d{3,4}", components[3]):
            return components[3], "possible"
    return None, None


def extract_flat(text: str) -> str | None:
    return extract_flat_candidate(text)[0]


def extract_bank_identifier(text: str) -> str | None:
    ifsc = re.search(r"\b[A-Z]{4}0[A-Z0-9]{6}\b", text, re.I)
    if ifsc:
        return ifsc.group(0).upper()
    compact = re.search(r"\b(?:ICI|KMB)-(?:XX|X{1,2})\d{2,}\b", text, re.I)
    if compact:
        return compact.group(0).upper()
    match = re.search(
        r"\b(?:ICICI|ICI|KMB|HDFC|UBIN|UBI|SBI|KKB|KOTAK|AXIS|UTIB|BARB|IDFB|YESB)[A-Z0-9-]*\b",
        text,
        re.I,
    )
    return match.group(0).upper() if match else None


def extract_payment_purpose(text: str) -> str | None:
    upper = text.upper()
    if "MAINTENANCE" in upper or "MAINT" in upper:
        return "Maintenance"
    if "NOC" in upper:
        return "NOC"
    match = re.search(r"\bF\s*\d(?:\s*\d{3}|\d{3,4})([A-Z]{2,12})\b", text, re.I)
    if match:
        return match.group(1)
    return None


def extract_remitter_identifier(text: str, transaction_type: str) -> str | None:
    if transaction_type == "INB MBS":
        match = re.search(
            r"\bINB\s*MBS\s*\n?\s*([A-Z][A-Z0-9]{2,}?)(?=\d{3,4}(?:MAINT|NOC|APRIL))",
            text,
            re.I,
        )
        return match.group(1).upper() if match else None
    return None


def extract_uid(text: str) -> str | None:
    match = re.search(r"\bUID\s*[:=]\s*([A-Z0-9._@-]{4,80})\b", text, re.I)
    return match.group(1) if match else None


def parse_description(original_description: str) -> ParsedDescription:
    original = original_description or ""
    normalized = normalize_description(original)
    transaction_type = detect_transaction_type(normalized)
    transaction_id, reference_type, reference_verified = extract_reference(normalized, transaction_type)
    remitter, _ = extract_remitter(normalized, transaction_type)
    remitter_identifier = extract_remitter_identifier(normalized, transaction_type)
    uid = extract_uid(normalized)
    upi_parts = _upi_components(normalized)
    credit_indicator = None
    credit_match = re.search(r"\bUPI\s*/\s*(CR|DR)\s*/", normalized, re.I)
    if credit_match:
        credit_indicator = credit_match.group(1).upper()
    upi_identifier = None
    if upi_parts:
        upi_identifier = upi_parts[2] or None
    bank_identifier = extract_bank_identifier(normalized)
    flat, flat_confidence = extract_flat_candidate(normalized)
    purpose = extract_payment_purpose(normalized)
    warnings = []
    if transaction_type == "Other":
        warnings.append("transaction_type_unrecognized")
    elif not transaction_id:
        warnings.append("transaction_reference_missing_or_ambiguous")
    elif reference_type == "candidate":
        warnings.append("transaction_reference_unverified")
    if not remitter:
        warnings.append("remitter_missing_or_ambiguous")
    if transaction_type in {"NEFT", "IMPS", "UPI"} and not bank_identifier:
        warnings.append("bank_identifier_missing_or_ambiguous")
    if transaction_type == "INB MBS":
        if not remitter_identifier:
            warnings.append("remitter_identifier_missing_or_ambiguous")
        if reference_type == "candidate":
            warnings.append("transaction_reference_unverified")
    status = "needs_review" if warnings else "parsed"
    return ParsedDescription(
        transaction_type=transaction_type,
        transaction_id=transaction_id,
        reference_type=reference_type,
        reference_verified=reference_verified,
        remitter_name=remitter,
        remitter_identifier=remitter_identifier,
        uid=uid,
        upi_identifier=upi_identifier,
        credit_indicator=credit_indicator,
        bank_identifier=bank_identifier,
        possible_flat_number=flat,
        flat_match_confidence=flat_confidence,
        payment_purpose=purpose,
        parser_warnings=tuple(warnings),
        parser_status=status,
        normalized_description=normalized,
    )


def canonicalize_utr(value: str | None) -> str | None:
    canonical = re.sub(r"[^A-Z0-9]", "", (value or "").upper())
    return canonical or None


# Backward-compatible wrapper for existing callers and tests.
def parse_transaction(plain_body="", html_body=""):
    text = "\n".join(part for part in (plain_body or "", html_body or "") if part)
    parsed = parse_description(text)
    account_match = re.search(r"\b(?:XX|X{0,2}|\\*{0,2})9292\b", text, re.I)
    debit = re.search(r"\b(?:debit(?:ed)?|withdraw(?:al)?|DR)\b", text, re.I)
    errors = []
    if not account_match or debit:
        return LegacyParsedTransaction(errors=("not_target_credit",))
    amount_match = re.search(r"(?:INR|Rs\.?|₹)\s*([\d,]+(?:\.\d{1,2})?)", text, re.I)
    amount_minor = None
    if amount_match:
        try:
            amount_minor = int(round(float(amount_match.group(1).replace(",", "")) * 100))
        except ValueError:
            pass
    date_match = re.search(r"(?:Date|Transaction Date|Value Date)\s*[:=-]?\s*(\d{1,2}[-/]\d{1,2}[-/]\d{4}|\d{4}-\d{2}-\d{2})", text, re.I)
    transaction_date = None
    if date_match:
        raw = date_match.group(1)
        for fmt in ("%d-%m-%Y", "%d/%m/%Y", "%Y-%m-%d"):
            try:
                from datetime import datetime
                transaction_date = datetime.strptime(raw, fmt).date().isoformat()
                break
            except ValueError:
                pass
    if amount_minor is None:
        errors.append("amount_missing_or_invalid")
    if transaction_date is None:
        errors.append("transaction_date_missing_or_invalid")
    if not parsed.remitter_name:
        remitter_match = re.search(r"(?:Remitter Name|Sent by|Sender)\s*[:=-]\s*([^\r\n]+)", text, re.I)
        if remitter_match:
            parsed_remitter = remitter_match.group(1).strip()
        else:
            parsed_remitter = None
    else:
        parsed_remitter = parsed.remitter_name
    if not parsed_remitter:
        errors.append("remitter_missing_or_ambiguous")
    return LegacyParsedTransaction(
        transaction_date=transaction_date,
        remitter_name=parsed_remitter,
        amount_minor=amount_minor,
        ifsc=parsed.bank_identifier,
        utr=parsed.transaction_id,
        canonical_utr=canonicalize_utr(parsed.transaction_id),
        credited_account_suffix="9292",
        errors=tuple(errors),
    )
