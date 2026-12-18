"""Confidence scoring and extraction status."""
from __future__ import annotations

PENALTY = {"review": 0.30, "partial": 0.08, "info": 0.03}


def confidence_label(score: float) -> str:
    return "High" if score >= 0.90 else "Medium" if score >= 0.70 else "Low"


def score_transaction(issues, ocr_confs: list, fixes: int = 0) -> tuple[float, str]:
    """Score = mean OCR confidence (1.0 for text/Excel sources) minus a penalty per issue.
    Status comes only from issue severity: any 'review' issue -> manual review."""
    base = (sum(ocr_confs) / len(ocr_confs) / 100.0) if ocr_confs else 0.98
    base = min(base, 0.99)
    review = [i for i in issues if i.severity == "review"]
    score = base
    for i, issue in enumerate(sorted(issues, key=lambda x: ("review", "partial", "info").index(x.severity))):
        score -= PENALTY[issue.severity] * (0.4 if issue.severity == "review" and i else 1.0)
    score -= 0.03 * fixes
    score = max(0.05, min(0.99, score))
    if review:
        return round(min(score, 0.69), 2), "Requires manual review"
    if any(i.severity == "partial" for i in issues):
        return round(score, 2), "Partial"
    return round(score, 2), "Successful"
