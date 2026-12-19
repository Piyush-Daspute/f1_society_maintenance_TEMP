"""Description normalization: tidy the text for parsing without ever touching the original."""
from __future__ import annotations

import difflib
import re
import unicodedata

CATEGORIES = ("DEP TFR", "CAS PRES CHQ", "DR THRU CHQ", "CAS CHQ XFER WD", "BY CLEARING / CHEQUE",
              "CAS CASH CHEQUE", "SWEEP TFR DR", "SWEEP TRF CREDT", "CREDIT", "AC KEEPING FEES")
_FOOTER = re.compile(r"^\W*AT\s+\d{4,6}\b", re.I)
_NARRATION = re.compile(r"^\W{0,2}(\d{10,14})\W{0,2}$")


def normalize_description(raw: str) -> tuple[str, list[str]]:
    """Return (normalized_text, fixes). Fixes lists every character-level repair that was applied."""
    fixes: list[str] = []
    text = unicodedata.normalize("NFKC", raw or "").replace("\r\n", "\n").replace("\r", "\n")
    text = text.replace("\u2018", "'").replace("\u2019", "'").replace("\u201c", '"').replace("\u201d", '"')
    lines = [re.sub(r"[ \t]{4,}", "   ", re.sub(r"\t", " ", ln)).strip() for ln in text.split("\n")]
    lines = [ln for ln in lines if ln]
    if lines:
        first = re.sub(r"\s+", " ", lines[0]).upper()
        if first not in CATEGORIES and not re.match(r"^(IMPS|NEFT|UPI|INB)\b", first):
            match = difflib.get_close_matches(first, CATEGORIES, n=1, cutoff=0.78)
            if match:
                fixes.append(f"category '{lines[0]}' read as '{match[0]}'")
                lines[0] = match[0]
        else:
            lines[0] = first if first in CATEGORIES else lines[0]
    for i, ln in enumerate(lines):
        new = ln.replace("_", "")                                    # table-border debris; never part of a narration
        new = re.sub(r"(?<![A-Za-z])([A-Z]{2})[|!l](?=[\s|/]|$)", r"\1I", new)           # UP| / IC! / ICl -> UPI / ICI
        new = re.sub(r"(?<=[A-Za-z])\|+(?=\s|$)", "", new)            # 'UBI|' -> 'UBI'
        new = re.sub(r"^Ch[g9]\b", "Chq", new)                       # 'Chg 319557' -> 'Chq 319557'
        new = re.sub(r"^NEF\s+T\*", "NEFT*", new)
        new = re.sub(r"^IMP[S$5]/", "IMPS/", new)
        new = re.sub(r"^UP[Il1|]/", "UPI/", new)
        new = re.sub(r"^NEF[TI1]\*", "NEFT*", new)
        if new != ln:
            fixes.append(f"line '{ln[:34]}' repaired to '{new[:34]}'")
            lines[i] = new
    return "\n".join(lines), fixes


def split_description(lines: list[str]):
    """-> (category, body_lines, narration_code, footer_lines). The narration code is the bare
    10-14 digit line the bank prints before the branch footer; it is not a transaction id."""
    category = ""
    if lines and lines[0].upper() in CATEGORIES:
        category, lines = lines[0].upper(), lines[1:]
    footer: list[str] = []
    for i, ln in enumerate(lines):
        if _FOOTER.match(ln):
            footer, lines = lines[i:], lines[:i]
            break
    narration = ""
    if lines and _NARRATION.match(lines[-1]):
        narration, lines = _NARRATION.match(lines[-1]).group(1), lines[:-1]
    return category, list(lines), narration, footer


def join_wrapped(lines: list[str]) -> str:
    """Re-join a description that the statement wrapped at the cell width. A wrap right after
    '/', '-' or '*' (or right before '/' or '*') carries no space; any other wrap was a space."""
    out = ""
    for ln in lines:
        if not out:
            out = ln
        elif out.endswith(("/", "-", "*")) or ln.startswith(("/", "*")):
            out += ln
        else:
            out += " " + ln
    return out
