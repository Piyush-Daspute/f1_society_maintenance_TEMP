"""Plain data containers shared by every stage of the pipeline."""
from __future__ import annotations

from dataclasses import dataclass, field, asdict
from datetime import date
from decimal import Decimal


@dataclass
class RawRow:
    """One table row exactly as read from the file, before any interpretation."""
    page: int
    row_on_page: int
    method: str                      # "text" | "ocr" | "excel"
    post_date: str = ""
    value_date: str = ""
    description: str = ""            # complete description, line breaks preserved
    cheque: str = ""                 # separate Cheque No / Reference column
    debit: str = ""
    credit: str = ""
    balance: str = ""
    description_alt: str = ""        # a differing OCR reading, if any (for the review screen)
    description_candidates: list = field(default_factory=list)   # every OCR pass reading
    ocr_vote: str = ""                # "agree" | "majority 3/4" | "unresolved" | ""
    amount_alt: dict = field(default_factory=dict)   # {"debit": "...", "credit": "..."}
    date_alt: dict = field(default_factory=dict)
    cell_conf: dict = field(default_factory=dict)    # mean OCR confidence per column (0-100)
    notes: list = field(default_factory=list)
    image_png: bytes | None = None   # crop of the row, used by the review screen
    source_row: int | None = None    # spreadsheet row number when read from Excel


@dataclass
class Issue:
    code: str
    severity: str                    # "review" | "partial" | "info"
    message: str
    suggestion: str = ""


@dataclass
class Transaction:
    row_number: int = 0
    page: int | None = None
    post_date: date | None = None
    value_date: date | None = None
    original_description: str = ""
    normalized_description: str = ""
    statement_category: str = ""     # first line of the bank narration, e.g. "DEP TFR"
    payment_type: str = ""
    name_role: str = ""              # "Sender" | "Payee" | "Own account" | ""
    sender_name: str = ""
    sender_uid: str = ""             # UPI handle / remitter tag
    bank_code: str = ""              # IFSC prefix or the short bank code printed by the bank
    bank_name: str = ""              # only filled for well-known codes, marked as inferred
    ifsc: str = ""
    account_identifier: str = ""     # masked a/c (IMPS), sender/payee a/c (INB, transfers)
    transaction_id: str = ""
    transaction_id_type: str = ""    # "UTR" | "UPI RRN" | "IMPS RRN"
    cheque_number: str = ""
    cheque_source: str = ""          # "column" | "description" | "column+description" | ""
    amount: Decimal | None = None
    direction: str = ""              # "Credit" | "Debit"
    balance: Decimal | None = None
    flat_number: str = ""
    flat_confidence: str = ""        # "explicit" | "possible"
    purpose: str = ""
    remark: str = ""
    other_details: list = field(default_factory=list)
    candidate_references: list = field(default_factory=list)
    status: str = ""                 # "Successful" | "Partial" | "Requires manual review"
    confidence: float = 0.0
    issues: list = field(default_factory=list)
    raw_cheque_column: str = ""
    raw_ocr: dict = field(default_factory=dict)
    edited_fields: dict = field(default_factory=dict)   # field -> original extracted value
    reviewed: bool = False

    def to_dict(self):
        d = asdict(self)
        for k in ("post_date", "value_date"):
            d[k] = d[k].isoformat() if d[k] else ""
        for k in ("amount", "balance"):
            d[k] = str(d[k]) if d[k] is not None else ""
        return d


@dataclass
class ParsedFields:
    """Result of parsing one description. Every field is blank unless it was positively identified."""
    category: str = ""
    payment_type: str = ""
    kind: str = ""                   # internal parser key, e.g. "imps", "cheque_presented"
    direction_hint: str = ""         # what the narration itself implies: "Credit" | "Debit" | ""
    name: str = ""
    name_role: str = ""
    uid: str = ""
    bank_code: str = ""
    ifsc: str = ""
    account: str = ""
    tx_id: str = ""
    tx_id_type: str = ""
    cheque_no_desc: str = ""
    remark: str = ""
    narration_code: str = ""
    other: list = field(default_factory=list)
    candidates: list = field(default_factory=list)   # [(value, kind)]
    issues: list = field(default_factory=list)
    fixes: list = field(default_factory=list)        # OCR repairs applied to the normalized text
    name_expected: bool = True
