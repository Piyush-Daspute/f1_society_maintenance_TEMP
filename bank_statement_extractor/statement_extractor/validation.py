"""Date and amount validation (no guessing: anything that fails is returned as None)."""
from __future__ import annotations

import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

# Indian digit grouping: 1,23,456.78 / 14,90,000.00 / 999.00. OCR slips almost always break it.
_INDIAN = re.compile(r"^(?:\d{1,3}|\d{1,2}(?:,\d{2})*,\d{3})(?:\.\d{2})$")
_PLAIN = re.compile(r"^\d+\.\d{2}$")
_DATE = re.compile(r"^(\d{1,2})[-/.](\d{1,2})[-/.](\d{4})$")


def parse_date(text) -> date | None:
    if text is None:
        return None
    if isinstance(text, datetime):
        return text.date()
    if isinstance(text, date):
        return text
    raw = re.sub(r"\s+", "", str(text))
    m = _DATE.match(raw)
    if m:
        d, mth, y = map(int, m.groups())
        try:
            parsed = date(y, mth, d)
        except ValueError:
            return None
        return parsed if 2000 <= parsed.year <= 2100 else None
    for fmt in ("%Y-%m-%d", "%d-%b-%Y", "%d %b %Y", "%d-%b-%y"):
        try:
            return datetime.strptime(str(text).strip(), fmt).date()
        except ValueError:
            continue
    return None


def parse_amount(text) -> tuple[Decimal | None, bool]:
    """Return (amount, grouping_ok). grouping_ok is False when the text is not valid
    Indian/plain currency formatting, which is the usual symptom of an OCR slip."""
    if text is None:
        return None, True
    if isinstance(text, (int, float, Decimal)):
        try:
            return Decimal(str(text)).quantize(Decimal("0.01")), True
        except InvalidOperation:
            return None, False
    raw = str(text).strip().replace("\u20b9", "").replace("Rs.", "").replace(" ", "")
    if not raw:
        return None, True
    ok = bool(_INDIAN.match(raw) or _PLAIN.match(raw))
    try:
        value = Decimal(raw.replace(",", ""))
    except InvalidOperation:
        return None, False
    if not value.is_finite() or value < 0:
        return None, False
    return value.quantize(Decimal("0.01")), ok


def levenshtein(a: str, b: str) -> int:
    if a == b:
        return 0
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]
