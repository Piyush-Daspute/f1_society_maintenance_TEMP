"""Statement-import matching helpers shared by routes and tests."""
import re
import unicodedata

from app.bank_import.parser import canonicalize_utr


def normalize_remitter_name(value):
    normalized = unicodedata.normalize("NFKC", value or "").casefold()
    normalized = re.sub(r"[^\w\s]", " ", normalized, flags=re.UNICODE)
    return " ".join(normalized.split())


def find_manual_payment_by_utr(conn, utr):
    canonical = canonicalize_utr(utr)
    if not canonical:
        return None
    for row in conn.execute("SELECT id, reference FROM payments WHERE reference<>''"):
        if canonicalize_utr(row["reference"]) == canonical:
            return row["id"]
    return None
