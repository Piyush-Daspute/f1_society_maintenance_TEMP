"""Glue between the statement extractor (bank_statement_extractor/) and the society app.

* mounts the extractor's own API under /api/extractor (behind the app's normal sign-in)
* lets the admin assign each extracted credit to a flat (never automatic)
* lets the admin press "Send receipt" for ONE transaction at a time: that records the payment and emails
  the receipt to the assigned flat's saved email. A fingerprint table makes sure the same statement row can
  never produce a second receipt, even if the statement is uploaded again.
"""
from __future__ import annotations

import hashlib
import sys
from datetime import date, datetime, timezone
from pathlib import Path

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from pydantic import BaseModel

from app import ledger
from app.bank_import.service import find_manual_payment_by_utr
from app.payment_service import (
    payment_rates,
    record_maintenance_payment,
    record_other_payment,
    society_today,
)

EXTRACTOR_DIR = Path(__file__).resolve().parent.parent / "bank_statement_extractor"
if EXTRACTOR_DIR.is_dir() and str(EXTRACTOR_DIR) not in sys.path:
    sys.path.insert(0, str(EXTRACTOR_DIR))

try:  # the tab degrades gracefully if the optional OCR packages are not installed
    from statement_extractor import webapp as _ext
    UNAVAILABLE = ""
except Exception as exc:  # noqa: BLE001
    _ext = None
    UNAVAILABLE = f"{type(exc).__name__}: {exc}"

TABLES = (
    "CREATE TABLE IF NOT EXISTS extractor_receipts ("
    "fingerprint TEXT PRIMARY KEY, payment_id INTEGER NOT NULL, flat_id INTEGER NOT NULL, created_at TEXT NOT NULL)",
    "CREATE TABLE IF NOT EXISTS extractor_flat_memory (key TEXT PRIMARY KEY, flat_id INTEGER NOT NULL)",
)


def ensure_tables(conn):
    with conn:
        for statement in TABLES:
            conn.execute(statement)


def cleanup_jobs():
    if _ext is not None:
        _ext.cleanup_jobs()


def fingerprints(transactions):
    """Stable id per statement row. Rows that look identical get an occurrence number, so two genuinely
    separate identical rows are distinct, while re-uploading the same statement gives the same ids."""
    seen, out = {}, {}
    for t in transactions:
        base = hashlib.sha256("|".join(str(x) for x in (
            t.value_date or t.post_date, t.amount, t.direction, t.transaction_id, t.cheque_number,
            t.original_description)).encode()).hexdigest()[:32]
        seen[base] = seen.get(base, 0) + 1
        out[t.row_number] = f"{base}-{seen[base]}"
    return out


def memory_key(t):
    value = (t.sender_uid or t.sender_name or "").strip().upper()
    return f"{t.payment_type}|{value}" if value and t.name_role != "Own account" else ""


def method_for(t):
    kind = (t.payment_type or "").upper()
    if "UPI" in kind:
        return "upi"
    if "CHQ" in kind or "CHEQUE" in kind or "CLEARING" in kind:
        return "cheque"
    return "bank_transfer"


class AssignIn(BaseModel):
    flat_id: int | None = None


class ReceiptIn(BaseModel):
    category: str = "maintenance"          # maintenance | other
    comment: str = ""                      # required for "other"


def build_router(auth, conn_dep, email_receipt):
    router = APIRouter(prefix="/api/extractor")

    @router.get("/status")
    def status(_=Depends(auth)):
        return {"available": _ext is not None, "reason": UNAVAILABLE, "ledger_start": ledger.START}

    if _ext is None:
        return router

    def job_of(job_id):
        job = _ext.JOBS.get(job_id)
        if not job:
            raise HTTPException(404, "This extraction is no longer available. Upload the statement again.")
        if not job["result"]:
            raise HTTPException(409, "Extraction not finished")
        return job

    def tx_of(job, row):
        t = next((x for x in job["result"].transactions if x.row_number == row), None)
        if not t:
            raise HTTPException(404, "Unknown row")
        return t

    def eligibility(t):
        if t.direction != "Credit" or not t.amount or t.amount <= 0:
            return "Only credits get receipts."
        if t.status != "Successful" and not t.reviewed:
            return "Needs review first: tick \u201cI have checked this row\u201d once you have verified it."
        return ""

    def suggestion(c, t):
        key = memory_key(t)
        if key:
            hit = c.execute("SELECT flat_id FROM extractor_flat_memory WHERE key=?", (key,)).fetchone()
            if hit:
                return {"flat_id": hit["flat_id"], "reason": "assigned before to this sender"}
        if t.flat_number:
            hit = c.execute("SELECT id FROM flats WHERE flat_number=?", (t.flat_number,)).fetchone()
            if hit:
                return {"flat_id": hit["id"], "reason": f"description mentions flat {t.flat_number}"}
        return None

    @router.get("/jobs/{job_id}/links")
    def links(job_id: str, c=Depends(conn_dep), _=Depends(auth)):
        job = job_of(job_id)
        fps = fingerprints(job["result"].transactions)
        assign = job.setdefault("assign", {})
        out = {}
        for t in job["result"].transactions:
            rec = c.execute("SELECT payment_id FROM extractor_receipts WHERE fingerprint=?",
                            (fps[t.row_number],)).fetchone()
            item = {"flat_id": assign.get(t.row_number), "suggestion": suggestion(c, t),
                    "blocked": eligibility(t), "payment_id": None}
            if rec:
                p = c.execute("SELECT id, receipt_no, email_status, email_to, email_error FROM payments WHERE id=?",
                              (rec["payment_id"],)).fetchone()
                if p:
                    item.update(payment_id=p["id"], receipt_no=p["receipt_no"], email_status=p["email_status"],
                                email_to=p["email_to"], email_error=p["email_error"])
            out[t.row_number] = item
        return out

    @router.put("/jobs/{job_id}/transactions/{row}/flat")
    def assign_flat(job_id: str, row: int, d: AssignIn, c=Depends(conn_dep), _=Depends(auth)):
        job = job_of(job_id)
        t = tx_of(job, row)
        assign = job.setdefault("assign", {})
        if d.flat_id is None:
            assign.pop(row, None)
            return {"flat_id": None}
        if not c.execute("SELECT 1 FROM flats WHERE id=?", (d.flat_id,)).fetchone():
            raise HTTPException(404, "Flat not found")
        assign[row] = d.flat_id
        key = memory_key(t)
        if key and t.direction == "Credit":
            with c:
                c.execute("INSERT INTO extractor_flat_memory VALUES (?,?) "
                          "ON CONFLICT(key) DO UPDATE SET flat_id=excluded.flat_id", (key, d.flat_id))
        return {"flat_id": d.flat_id}

    @router.post("/jobs/{job_id}/assign-suggested")
    def assign_suggested(job_id: str, c=Depends(conn_dep), _=Depends(auth)):
        """Fills EMPTY assignments from the suggestions. Nothing is paid or emailed by this."""
        job = job_of(job_id)
        assign = job.setdefault("assign", {})
        n = 0
        for t in job["result"].transactions:
            if t.direction == "Credit" and t.row_number not in assign:
                s = suggestion(c, t)
                if s:
                    assign[t.row_number] = s["flat_id"]
                    n += 1
        return {"assigned": n}

    @router.post("/jobs/{job_id}/transactions/{row}/receipt")
    def send_receipt(job_id: str, row: int, d: ReceiptIn, bg: BackgroundTasks,
                     c=Depends(conn_dep), _=Depends(auth)):
        job = job_of(job_id)
        t = tx_of(job, row)
        problem = eligibility(t)
        if problem:
            raise HTTPException(409, problem)
        flat_id = job.setdefault("assign", {}).get(row)
        if not flat_id:
            raise HTTPException(409, "Choose the flat for this transaction first.")
        flat = c.execute("SELECT * FROM flats WHERE id=?", (flat_id,)).fetchone()
        if not flat:
            raise HTTPException(404, "Flat not found")
        if not (flat["email"] or "").strip():
            raise HTTPException(409, f"Flat {flat['flat_number']} has no saved email. Add it on the Maintenance tab "
                                     "(open the flat) and try again. Nothing was recorded.")
        when = t.value_date or t.post_date
        if not when:
            raise HTTPException(409, "This row has no valid date.")
        if when > society_today():
            raise HTTPException(400, "Payment date can't be in the future")
        category = d.category if d.category in ("maintenance", "other") else "maintenance"
        comment = d.comment.strip()
        if category == "maintenance" and when.strftime("%Y-%m") < ledger.START:
            raise HTTPException(400, f"Maintenance records start from {ledger.START}. This row is older: "
                                     "send it as an \u201cOther\u201d receipt with a comment instead.")
        if category == "other" and not comment:
            raise HTTPException(400, "Enter a reason for this receipt (e.g. Maintenance Apr 2025).")
        if len(comment) > 200:
            raise HTTPException(400, "Reason must be 200 characters or fewer")

        fp = fingerprints(job["result"].transactions)[row]
        if c.execute("SELECT 1 FROM extractor_receipts WHERE fingerprint=?", (fp,)).fetchone():
            raise HTTPException(409, "A receipt was already created for this statement row.")
        reference = (t.transaction_id or t.cheque_number or "").strip()
        existing = find_manual_payment_by_utr(c, reference) if reference else None
        if existing:
            raise HTTPException(409, "A payment with this transaction reference already exists "
                                     f"(payment #{existing}). No duplicate was created.")
        amount = float(t.amount)
        try:
            with c:
                c.execute("INSERT INTO extractor_receipts VALUES (?,?,?,?)", (fp, 0, flat_id,
                          datetime.now(timezone.utc).isoformat()))      # claims the row; fails if raced
                notes = " ".join((t.original_description or "").split())[:300]
                if category == "maintenance":
                    pid = record_maintenance_payment(
                        c, flat_id=flat_id, flat=flat, amount=amount, payment_date=when, method=method_for(t),
                        now=society_today(), rates=payment_rates(c), include_interest=False,
                        reference=reference, notes=notes)
                else:
                    pid = record_other_payment(c, flat_id=flat_id, amount=amount, payment_date=when,
                                               method=method_for(t), reason=comment)
                    if reference:
                        c.execute("UPDATE payments SET reference=?, notes=? WHERE id=?", (reference, notes, pid))
                c.execute("UPDATE extractor_receipts SET payment_id=? WHERE fingerprint=?", (pid, fp))
        except HTTPException:
            raise
        except Exception as exc:  # noqa: BLE001
            if c.execute("SELECT 1 FROM extractor_receipts WHERE fingerprint=?", (fp,)).fetchone():
                raise HTTPException(409, "A receipt was already created for this statement row.") from exc
            raise HTTPException(500, f"Could not record the payment: {exc}") from exc
        bg.add_task(email_receipt, pid)
        return {"payment_id": pid, "receipt_no": f"SR-{pid:06d}", "email_to": flat["email"]}

    router.include_router(_ext.router)       # /extract, /jobs/{id}, /jobs/{id}/transactions, export, ...
    return router
