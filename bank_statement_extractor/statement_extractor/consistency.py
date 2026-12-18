"""Cross-row checks. These catch what a single row cannot show: OCR slips that produce a
plausible-looking but unique value, and generic codes that look like references."""
from __future__ import annotations

import collections

from .models import Issue
from .scoring import score_transaction
from .validation import levenshtein


def _add(t, issue: Issue):
    t.issues.append(issue)


def run(transactions: list, ocr_confs: dict | None = None) -> dict:
    stats: dict = {}
    # ---- 1. chronological order (statement is sorted by post date)
    dated = [t for t in transactions if t.post_date]
    for i, t in enumerate(dated):
        prev = dated[i - 1].post_date if i else None
        nxt = dated[i + 1].post_date if i + 1 < len(dated) else None
        if (prev and t.post_date < prev and (nxt is None or nxt >= prev)) or \
           (nxt and t.post_date > nxt and (prev is None or prev <= nxt)):
            lo = prev.strftime("%d-%m-%Y") if prev else "start"
            hi = nxt.strftime("%d-%m-%Y") if nxt else "end"
            _add(t, Issue("date_out_of_order", "review", f"Post date {t.post_date.strftime('%d-%m-%Y')} is out of sequence with its neighbours",
                          f"Expected between {lo} and {hi}; check the date digits"))
    # ---- 2. transaction ids must be unique; a repeat is flagged on every row involved (never merged)
    by_id = collections.defaultdict(list)
    for t in transactions:
        if t.transaction_id:
            by_id[t.transaction_id].append(t)
    for tid, rows in by_id.items():
        if len(rows) > 1:
            where = ", ".join(f"row {r.row_number}" for r in rows)
            for r in rows:
                _add(r, Issue("duplicate_txn_id", "review", f"Transaction ID {tid} appears on more than one row ({where})",
                              "Either an OCR slip or a genuine duplicate; the rows were NOT merged"))
    stats["duplicate_transaction_ids"] = sum(1 for v in by_id.values() if len(v) > 1)
    # ---- 3. rare IFSC / bank codes that are one character away from a frequent one
    for attr, label in (("ifsc", "IFSC"), ("bank_code", "bank code")):
        counts = collections.Counter(getattr(t, attr) for t in transactions if getattr(t, attr))
        for t in transactions:
            val = getattr(t, attr)
            if val and counts[val] == 1:
                near = [(c, n) for c, n in counts.items() if c != val and n >= 4 and levenshtein(c, val) == 1 and len(c) == len(val)]
                if near:
                    c, n = max(near, key=lambda x: x[1])
                    _add(t, Issue("code_outlier", "review", f"{label} '{val}' (seen {counts[val]}×) is one character from '{c}' (seen {n}×)",
                                  f"Possible OCR slip; did you mean {c}?"))
    # ---- 3b. a name seen once that is 1-2 edits from a frequent name on the same account / UPI id / IFSC
    name_counts = collections.Counter(t.sender_name.upper() for t in transactions if t.sender_name and t.name_role == "Sender")
    for t in transactions:
        n = t.sender_name.upper()
        if not n or t.name_role != "Sender" or name_counts[n] != 1:
            continue
        key = lambda x: (x.account_identifier or x.sender_uid or x.ifsc)
        near = [(c, k) for c, k in name_counts.items() if k >= 3 and c != n and 0 < levenshtein(c, n) <= 2 and
                any(key(o) and key(o) == key(t) and o.sender_name.upper() == c for o in transactions)]
        if near:
            c, k = max(near, key=lambda x: x[1])
            _add(t, Issue("name_outlier", "review", f"Sender name '{t.sender_name}' (seen once) is almost identical to '{c}' (seen {k}×) from the same account/UPI id",
                          f"Possible OCR slip; did you mean '{c}'?"))
    # ---- 4. classify long numeric codes by how often they repeat
    code_counts = collections.Counter()
    for t in transactions:
        for ref in t.candidate_references:
            code_counts[ref.split(" [")[0]] += 1
    for t in transactions:
        labelled = []
        for ref in t.candidate_references:
            value, kind = ref.split(" [")[0], ref.split(" [")[1].rstrip("]")
            n = code_counts[value]
            if kind == "narration code":
                labelled.append(f"{value} - bank narration code, repeats on {n} row(s); NOT a transaction ID" if n > 1 else f"{value} - bank narration code (not a transaction ID)")
            elif kind == "account":
                labelled.append(f"{value} - account number" + (f", on {n} rows" if n > 1 else ""))
            else:
                labelled.append(f"{value} - {kind}" + (f", on {n} rows" if n > 1 else ""))
        t.candidate_references = labelled
    # ---- 5. recompute confidence / status because issues changed
    for t in transactions:
        confs = []
        rc = (ocr_confs or {}).get(t.row_number)
        if rc:
            confs = rc
        t.confidence, t.status = score_transaction(t.issues, confs, fixes=sum(1 for i in t.issues if i.code == "ocr_repair"))
    return stats
