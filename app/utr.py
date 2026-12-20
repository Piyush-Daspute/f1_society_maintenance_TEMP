"""Helpers for comparing bank transaction references (UTR / RRN / cheque numbers)."""
import re


def canonicalize_utr(value: str | None) -> str | None:
    """Upper-case and strip everything except letters and digits. Returns None for an empty value."""
    canonical = re.sub(r"[^A-Z0-9]", "", (value or "").upper())
    return canonical or None


def find_manual_payment_by_utr(conn, utr):
    """Id of an existing payment whose saved reference equals this one (ignoring case and punctuation)."""
    canonical = canonicalize_utr(utr)
    if not canonical:
        return None
    for row in conn.execute("SELECT id, reference FROM payments WHERE reference<>''"):
        if canonicalize_utr(row["reference"]) == canonical:
            return row["id"]
    return None
