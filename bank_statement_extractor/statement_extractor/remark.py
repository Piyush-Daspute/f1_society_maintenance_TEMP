"""Remark analysis: flat number, purpose and months from the free-text part of a narration.
Everything here is a *hint*: flat numbers are only reported with a confidence level."""
from __future__ import annotations

import re

MONTHS = {"jan": "Jan", "feb": "Feb", "mar": "Mar", "apr": "Apr", "may": "May", "jun": "Jun",
          "jul": "Jul", "aug": "Aug", "sep": "Sep", "oct": "Oct", "nov": "Nov", "dec": "Dec"}


def analyze_remark(remark: str, uid_tag: str = "") -> dict:
    text = remark or ""
    out = {"flat": "", "flat_confidence": "", "purpose": "", "months": [], "notes": []}
    explicit = re.search(r"(?<![A-Za-z0-9])F\s?1\s?([1-9]\d{2})(?!\d)", text, re.I)
    tag = re.search(r"[A-Z]{4,}([1-9]\d{2})(?=[A-Za-z]|$)", text)
    bare = re.search(r"(?<![\dA-Za-z])([1-7]0[1-9])(?!\d)", text) or re.search(r"(?<!\d)([1-7]0[1-9])(?=[A-Za-z])", text)
    truncated = re.search(r"(?<![A-Za-z0-9])F\s?[1iIl]\s?(\d{1,2})(?!\d)", text)
    if explicit:
        out["flat"], out["flat_confidence"] = explicit.group(1), "explicit"
    elif tag:
        out["flat"], out["flat_confidence"] = tag.group(1), "possible"
    elif bare:
        out["flat"], out["flat_confidence"] = bare.group(1), "possible"
    elif truncated:
        out["notes"].append(f"Flat reference looks truncated in the bank narration ('{truncated.group(0)}'); not guessed")
    purposes = []
    low = text.lower()
    if re.search(r"maint|\bmnt|\bmain\b|main charge|main crg", low):
        purposes.append("Maintenance")
    if re.search(r"soc(?:iety)?\s*charge", low):
        purposes.append("Society charges")
    if "noc" in low:
        purposes.append("NOC")
    if "park" in low:
        purposes.append("Parking")
    if "propert" in low:
        purposes.append("Property tax")
    out["purpose"] = ", ".join(dict.fromkeys(purposes))
    seen = []
    for m in re.finditer(r"(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)", low):
        if MONTHS[m.group(1)] not in seen:
            seen.append(MONTHS[m.group(1)])
    out["months"] = seen
    shop = re.search(r"shop\s*(?:no\.?)?\s*-?\s*(\d+)", low)
    if shop:
        out["notes"].append(f"Shop {shop.group(1)} mentioned in remark")
    if re.search(r"\bchq\s*\d{5,}", low):
        out["notes"].append("Remark mentions a cheque number even though the payment mode is not a cheque")
    return out
