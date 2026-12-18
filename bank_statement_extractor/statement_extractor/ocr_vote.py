"""Multi-pass OCR voting for the description cell.

Two OCR passes (different scales) are compared by the *fields they parse to*, not by raw text, so harmless
differences (stray punctuation) are ignored while a changed digit or letter in a reference, name or cheque
number is caught. If the passes disagree or a reading does not parse cleanly, extra passes are run and the
reading that most passes agree on wins. If no reading wins clearly, the row is marked 'unresolved' and is
sent to manual review with every candidate listed."""
from __future__ import annotations

import collections
import re

from .description_parser import parse_description


def signature(text: str):
    p, _, _ = parse_description(text)
    key = (p.kind, p.tx_id, p.ifsc, p.bank_code.upper(), p.account, re.sub(r"\s+", " ", p.name).upper(), p.uid.lower(),
           p.cheque_no_desc, p.narration_code, re.sub(r"\s+", "", p.remark).lower())
    clean = not any(i.severity == "review" for i in p.issues)
    return key, clean


def resolve(candidates: list[str]) -> tuple[str, str, str]:
    """-> (chosen_text, vote_status, runner_up_text)"""
    sigs = [signature(c) for c in candidates]
    groups = collections.OrderedDict()
    for text, (key, clean) in zip(candidates, sigs):
        g = groups.setdefault(key, {"clean": clean, "texts": []})
        g["texts"].append(text)
    ranked = sorted(groups.values(), key=lambda g: (g["clean"], len(g["texts"])), reverse=True)
    best = ranked[0]
    total = len(candidates)
    others = ranked[1:]
    runner = others[0]["texts"][0] if others else ""
    if len(groups) == 1 and best["clean"]:
        return best["texts"][0], "agree", ""
    clear = best["clean"] and len(best["texts"]) >= 2 and all(
        (not o["clean"]) or len(o["texts"]) < len(best["texts"]) for o in others)
    if clear and len(best["texts"]) * 2 > total:
        return best["texts"][0], f"majority {len(best['texts'])}/{total}", runner
    clean_groups = [g for g in ranked if g["clean"]]
    if len(clean_groups) == 1 and len(best["texts"]) >= 1 and best["clean"] and len(groups) > 1:
        # only one reading passes every structural check (reference length, IFSC shape, ...)
        return best["texts"][0], f"shape-valid {len(best['texts'])}/{total}", runner
    return candidates[0], "unresolved", runner
