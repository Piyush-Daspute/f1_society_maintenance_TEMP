"""Upload, review, approval, and import-history routes for bank statements."""
from __future__ import annotations

import hashlib
import json
import re
from datetime import date, datetime, timezone

from fastapi import APIRouter, BackgroundTasks, Depends, File, HTTPException, Query, UploadFile

from app import db, ledger
from app.bank_import.extractors import (
    StatementExtractionError,
    extract_excel,
    extract_pdf,
    validate_statement,
)
from app.bank_import.parser import (
    PARSER_VERSION,
    canonicalize_utr,
    normalize_description,
    parse_description,
)
from app.bank_import.receipts import outbox_retry_state, send_bank_receipt
from app.bank_import.schemas import (
    PaymentApprovalIn,
    ReceiptRetryIn,
    SenderMappingIn,
    TransactionCorrectionIn,
    TransactionAssignmentIn,
)
from app.payment_service import payment_rates, record_maintenance_payment, record_other_payment, society_today


router = APIRouter(prefix="/api/bank-import", tags=["bank-import"])


def connection():
    conn = db.connect()
    try:
        yield conn
    finally:
        conn.close()


def normalize_name(value):
    import re
    import unicodedata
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


def suggested_flat_id(conn, parsed):
    flat_number = parsed.possible_flat_number
    if flat_number:
        row = conn.execute(
            "SELECT id FROM flats WHERE flat_number=?",
            (flat_number,),
        ).fetchone()
        if row:
            return row["id"], (
                "confirmed" if parsed.flat_match_confidence == "explicit" else "possible"
            )

    normalized = normalize_name(parsed.remitter_name)
    if normalized:
        rows = conn.execute(
            "SELECT flat_id FROM bank_sender_mappings "
            "WHERE normalized_name=? AND active=1",
            (normalized,),
        ).fetchall()
        if len(rows) == 1:
            return rows[0]["flat_id"], "confirmed"
        if len(rows) > 1:
            return None, "ambiguous"
    return None, "no_match"


def _find_existing_import_reference(conn, reference, reference_type, row, remitter):
    if not reference or not reference_type:
        return None, None
    if reference_type == "utr":
        canonical = canonicalize_utr(reference)
        if not canonical:
            return None, None
        existing = conn.execute(
            "SELECT id, reference_verified FROM bank_import_transactions "
            "WHERE canonical_utr=? ORDER BY id LIMIT 1",
            (canonical,),
        ).fetchone()
        if existing:
            return (
                existing["id"],
                "confirmed" if existing["reference_verified"] else "possible",
            )
        return None, None
    if reference_type == "cheque" and row.value_date and row.credit_amount_minor and remitter:
        existing = conn.execute(
            "SELECT id FROM bank_import_transactions "
            "WHERE extracted_reference_type='cheque' "
            "AND COALESCE(extracted_transaction_id,statement_reference)=? "
            "AND value_date=? AND credit_amount_minor=? "
            "AND LOWER(COALESCE(extracted_remitter_name,''))=? "
            "ORDER BY id LIMIT 1",
            (reference, row.value_date, row.credit_amount_minor, remitter.lower()),
        ).fetchone()
        if existing:
            return existing["id"], "confirmed"
    return None, None


def _find_manual_payment(conn, reference, reference_type, value_date, amount_minor, flat_id):
    if not reference or reference_type not in {"utr", "cheque"}:
        return None
    payment_id = find_manual_payment_by_utr(conn, reference)
    if not payment_id:
        return None
    if reference_type == "utr":
        return payment_id
    payment = conn.execute("SELECT * FROM payments WHERE id=?", (payment_id,)).fetchone()
    if (
        payment
        and payment["payment_date"] == value_date
        and round(payment["amount"] * 100) == amount_minor
        and (flat_id is None or payment["flat_id"] == flat_id)
    ):
        return payment_id
    return None


def _include_duplicate_targets(conn, rows):
    items = []
    for row in rows:
        item = dict(row)
        payment_id = item.get("duplicate_payment_id")
        if not payment_id and item.get("duplicate_of_id"):
            duplicate = conn.execute(
                "SELECT linked_payment_id FROM bank_import_transactions WHERE id=?",
                (item["duplicate_of_id"],),
            ).fetchone()
            payment_id = duplicate["linked_payment_id"] if duplicate else None
        item["possible_payment_id"] = payment_id
        items.append(item)
    return items


@router.post("/upload")
async def upload_statement(
    file: UploadFile = File(...),
    conn=Depends(connection),
):
    data = await file.read()
    try:
        kind = validate_statement(file.filename or "statement", file.content_type, data)
        rows = extract_excel(data, file.filename or "statement.xlsx") if kind == "xlsx" else extract_pdf(data)
    except StatementExtractionError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    file_hash = hashlib.sha256(data).hexdigest()
    existing = conn.execute(
        "SELECT * FROM bank_statement_imports WHERE file_hash=?",
        (file_hash,),
    ).fetchone()
    if existing:
        return {
            "import_id": existing["id"],
            "filename": existing["original_filename"],
            "total_rows": existing["total_rows"],
            "pages_processed": existing["page_count"],
            "credit_transactions": existing["imported_rows"],
            "debit_transactions": existing["debit_rows"],
            "duplicate_rows": existing["duplicate_rows"],
            "review_rows": existing["review_rows"],
            "failed_rows": existing["failed_rows"],
            "status": "already_uploaded",
            "message": "This statement was already uploaded; existing transaction records were reused.",
        }

    dates = [row.post_date for row in rows if row.post_date] + [row.value_date for row in rows if row.value_date]
    statement_start = min(dates) if dates else None
    statement_end = max(dates) if dates else None
    page_count = max((row.source_page or 0 for row in rows), default=0)
    with conn:
        import_row = conn.execute(
            "INSERT INTO bank_statement_imports "
            "(original_filename, file_hash, uploaded_by, statement_period_start, "
            "statement_period_end, total_rows, extracted_rows, page_count, status) "
            "VALUES (?,?,?,?,?,?,?,?, 'running') RETURNING id, upload_timestamp",
            (file.filename or "statement", file_hash, "admin", statement_start, statement_end,
             len(rows), len(rows), page_count),
        ).fetchone()
        import_id = import_row["id"]

        imported = duplicate_count = debit_count = review_count = failed_count = 0
        credit_count = confirmed_duplicates = possible_duplicates = missing_descriptions = 0
        for row in rows:
            has_debit = row.debit_amount_minor is not None and row.debit_amount_minor > 0
            has_credit = row.credit_amount_minor is not None and row.credit_amount_minor > 0
            if has_debit and not has_credit:
                debit_count += 1
                continue
            if has_credit:
                credit_count += 1

            parsed = parse_description(row.original_description)
            flat_id, match_status = suggested_flat_id(conn, parsed)
            transaction_id = parsed.transaction_id or row.statement_reference or None
            reference_type = parsed.reference_type
            reference_verified = parsed.reference_verified
            if not parsed.transaction_id and row.statement_reference:
                if parsed.transaction_type == "Cheque deposit":
                    reference_type = "cheque"
                    reference_verified = True
                else:
                    reference_type = "statement_reference_candidate"
                    reference_verified = False
            remitter = parsed.remitter_name
            canonical = (
                canonicalize_utr(transaction_id)
                if reference_type == "utr" and reference_verified
                else None
            )
            duplicate_of = None
            duplicate_status = "none"
            duplicate_reason = None
            duplicate_payment_id = None
            if canonical:
                existing_duplicate, existing_duplicate_status = _find_existing_import_reference(
                    conn, transaction_id, reference_type, row, remitter
                )
                if existing_duplicate:
                    duplicate_of = existing_duplicate
                    duplicate_status = existing_duplicate_status
                duplicate_payment_id = _find_manual_payment(
                    conn, transaction_id, reference_type, row.value_date,
                    row.credit_amount_minor, flat_id,
                )
                if duplicate_payment_id:
                    duplicate_status = "confirmed"
                    duplicate_reason = "Verified transaction reference already exists on a payment."
                elif duplicate_of:
                    duplicate_reason = (
                        "Verified transaction reference already imported."
                        if duplicate_status == "confirmed"
                        else "Reference matches a legacy record whose reference was not verified."
                    )
            elif reference_type == "cheque" and reference_verified:
                existing_duplicate, existing_duplicate_status = _find_existing_import_reference(
                    conn, transaction_id, reference_type, row, remitter
                )
                if existing_duplicate:
                    duplicate_of = existing_duplicate
                    duplicate_status = existing_duplicate_status
                duplicate_payment_id = _find_manual_payment(
                    conn, transaction_id, reference_type, row.value_date,
                    row.credit_amount_minor, flat_id,
                )
                if duplicate_payment_id:
                    duplicate_status = "confirmed"
                    duplicate_reason = "Cheque reference and payment details match an existing payment."
                elif duplicate_of:
                    duplicate_reason = "Cheque reference and transaction details match an imported row."

            if duplicate_status == "none" and row.value_date and has_credit and remitter:
                normalized_remitter = normalize_name(remitter)
                candidates = conn.execute(
                    "SELECT id, extracted_remitter_name FROM bank_import_transactions "
                    "WHERE value_date=? AND credit_amount_minor=? ORDER BY id",
                    (row.value_date, row.credit_amount_minor),
                ).fetchall()
                for candidate in candidates:
                    if normalize_name(candidate["extracted_remitter_name"]) == normalized_remitter:
                        duplicate_of = candidate["id"]
                        duplicate_status = "possible"
                        duplicate_reason = "Value date, amount, and remitter match an earlier import."
                        break

            warnings = list(row.extraction_warnings) + list(parsed.parser_warnings)
            if row.debit_amount_minor is not None and row.credit_amount_minor is not None:
                warnings.append("debit_credit_ambiguous")
            if not has_credit and not has_debit:
                warnings.append("credit_amount_missing_or_invalid")
            status = "duplicate_candidate" if duplicate_status != "none" else (
                "parse_error" if warnings else "pending"
            )
            if duplicate_status == "possible":
                possible_duplicates += 1
            elif duplicate_status == "confirmed":
                confirmed_duplicates += 1
            if duplicate_status != "none":
                duplicate_count += 1
            if warnings:
                review_count += 1
            if not row.original_description:
                missing_descriptions += 1
            if status == "parse_error":
                failed_count += 1
            if duplicate_of or duplicate_payment_id:
                canonical = None

            last_error_code = next(iter(row.extraction_warnings), None)
            if not last_error_code:
                last_error_code = next(iter(parsed.parser_warnings), None)
            values = (
                f"statement-{import_id}-{row.source_row}", "", "",
                file.filename or "statement", import_row["upload_timestamp"],
                row.value_date, remitter, row.credit_amount_minor if has_credit else None,
                parsed.bank_identifier, transaction_id,
                canonical, "9292", "historical", PARSER_VERSION, status,
                flat_id, duplicate_of, last_error_code, import_id, row.post_date,
                row.value_date, row.original_description,
                normalize_description(row.original_description), row.statement_reference,
                parsed.transaction_type, transaction_id, remitter, parsed.uid,
                parsed.bank_identifier, parsed.possible_flat_number,
                parsed.payment_purpose, row.debit_amount_minor, row.credit_amount_minor,
                row.balance_minor, match_status, parsed.parser_status, row.source_row,
                file.filename or "statement", row.source_page, row.raw_extracted_text,
                row.ocr_confidence, json.dumps(row.extraction_warnings),
                json.dumps(parsed.parser_warnings), parsed.upi_identifier,
                parsed.credit_indicator, parsed.remitter_identifier,
                reference_type, bool(reference_verified),
                parsed.flat_match_confidence, duplicate_status, duplicate_reason,
                duplicate_payment_id,
            )
            inserted = conn.execute(
                "INSERT INTO bank_import_transactions "
                "(gmail_message_id, gmail_thread_id, sender_address, gmail_subject, "
                "gmail_received_at, transaction_date, remitter_name, amount_minor, ifsc, utr, "
                "canonical_utr, credited_account_suffix, import_mode, parser_version, status, "
                "flat_id, duplicate_of_id, last_error_code, import_id, post_date, value_date, "
                "original_description, normalized_description, statement_reference, "
                "extracted_transaction_type, extracted_transaction_id, extracted_remitter_name, "
                "extracted_uid, extracted_bank_identifier, extracted_flat_number, "
                "extracted_payment_purpose, debit_amount_minor, credit_amount_minor, "
                "balance_minor, match_status, parser_status, source_row, source_filename, "
                "source_page, raw_extracted_text, ocr_confidence, extraction_warnings, "
                "parser_warnings, extracted_upi_identifier, extracted_credit_indicator, "
                "extracted_remitter_identifier, extracted_reference_type, reference_verified, extracted_flat_confidence, "
                "duplicate_status, duplicate_reason, duplicate_payment_id) "
                "VALUES (" + ",".join(["?"] * len(values)) + ") RETURNING id",
                values,
            ).fetchone()
            if inserted:
                transaction_id = inserted["id"]
                imported += 1
                conn.execute(
                    "INSERT INTO bank_import_events "
                    "(transaction_id, event_type, actor, to_status, details_json) "
                    "VALUES (?,?,?, ?,?)",
                    (
                        transaction_id,
                        "imported", "admin", status,
                        json.dumps({"source": "statement", "filename": file.filename}),
                    ),
                )

        conn.execute(
            "UPDATE bank_statement_imports SET imported_rows=?, skipped_rows=?, "
            "failed_rows=?, debit_rows=?, duplicate_rows=?, review_rows=?, "
            "status='completed', error_summary='' WHERE id=?",
            (imported, debit_count, failed_count, debit_count, duplicate_count,
             review_count, import_id),
        )
    return {
        "import_id": import_id,
        "filename": file.filename,
        "total_rows": len(rows),
        "pages_processed": page_count,
        "credit_transactions": credit_count,
        "debit_transactions": debit_count,
        "duplicate_rows": duplicate_count,
        "possible_duplicates": possible_duplicates,
        "confirmed_duplicates": confirmed_duplicates,
        "review_rows": review_count,
        "failed_rows": failed_count,
        "missing_descriptions": missing_descriptions,
        "status": "completed",
        "statement_period_start": statement_start,
        "statement_period_end": statement_end,
    }


@router.get("/imports")
def import_history(
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    conn=Depends(connection),
):
    rows = conn.execute(
        "SELECT i.*, "
        "(SELECT COUNT(*) FROM bank_import_transactions t WHERE t.import_id=i.id AND t.status='approved') AS approved_count, "
        "(SELECT COUNT(*) FROM bank_import_transactions t WHERE t.import_id=i.id AND t.status='pending') AS pending_count, "
        "(SELECT COUNT(*) FROM bank_import_transactions t WHERE t.import_id=i.id AND t.status='ignored') AS ignored_count "
        "FROM bank_statement_imports i ORDER BY i.upload_timestamp DESC LIMIT ? OFFSET ?",
        (limit, offset),
    ).fetchall()
    return {"items": [dict(row) for row in rows], "limit": limit, "offset": offset}


@router.get("/imports/{import_id}/transactions")
def transactions_for_import(import_id: int, conn=Depends(connection)):
    import_row = conn.execute(
        "SELECT * FROM bank_statement_imports WHERE id=?",
        (import_id,),
    ).fetchone()
    if not import_row:
        raise HTTPException(status_code=404, detail="Statement import not found.")
    rows = conn.execute(
        "SELECT t.*, f.flat_number, f.owner_name "
        "FROM bank_import_transactions t "
        "LEFT JOIN flats f ON f.id=t.flat_id "
        "WHERE t.import_id=? ORDER BY t.source_row",
        (import_id,),
    ).fetchall()
    return {"import": dict(import_row), "items": _include_duplicate_targets(conn, rows)}


@router.get("/overview")
def overview(conn=Depends(connection)):
    counts = {
        row["status"]: row["count"]
        for row in conn.execute(
            "SELECT status, COUNT(*) AS count FROM bank_import_transactions GROUP BY status"
        )
    }
    last = conn.execute(
        "SELECT * FROM bank_statement_imports ORDER BY upload_timestamp DESC LIMIT 1"
    ).fetchone()
    return {"counts": counts, "last_import": dict(last) if last else None}


@router.get("/transactions")
def transactions(
    status: str | None = None,
    search: str = Query(default="", max_length=100),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    conn=Depends(connection),
):
    allowed = {"pending", "parse_error", "duplicate_candidate", "approved", "ignored"}
    if status and status not in allowed | {"processed"}:
        raise HTTPException(status_code=400, detail="Unsupported transaction status.")
    filters = []
    params = []
    if status == "processed":
        filters.append("t.status IN ('approved','ignored')")
    elif status:
        filters.append("t.status=?")
        params.append(status)
    if search.strip():
        pattern = f"%{search.strip().lower()}%"
        filters.append(
            "(LOWER(COALESCE(t.extracted_remitter_name,t.remitter_name,'')) LIKE ? "
            "OR LOWER(COALESCE(t.utr,'')) LIKE ? "
            "OR LOWER(COALESCE(t.original_description,'')) LIKE ? "
            "OR LOWER(COALESCE(f.flat_number,'')) LIKE ?)"
        )
        params.extend([pattern] * 4)
    where = " WHERE " + " AND ".join(filters) if filters else ""
    rows = conn.execute(
        "SELECT t.*, f.flat_number, f.owner_name, p.receipt_no, "
        "o.status AS receipt_status, o.last_error AS receipt_error "
        "FROM bank_import_transactions t "
        "LEFT JOIN flats f ON f.id=t.flat_id "
        "LEFT JOIN payments p ON p.id=t.linked_payment_id "
        "LEFT JOIN bank_receipt_outbox o ON o.transaction_id=t.id"
        + where
        + " ORDER BY COALESCE(t.value_date,t.post_date,t.created_at) DESC, t.id DESC "
        "LIMIT ? OFFSET ?",
        (*params, limit, offset),
    ).fetchall()
    return {"items": _include_duplicate_targets(conn, rows), "limit": limit, "offset": offset}


@router.get("/transactions/{transaction_id}/events")
def transaction_events(transaction_id: int, conn=Depends(connection)):
    if not conn.execute("SELECT 1 FROM bank_import_transactions WHERE id=?", (transaction_id,)).fetchone():
        raise HTTPException(status_code=404, detail="Bank transaction not found.")
    rows = conn.execute(
        "SELECT event_type, actor, from_status, to_status, details_json, created_at "
        "FROM bank_import_events WHERE transaction_id=? ORDER BY id",
        (transaction_id,),
    ).fetchall()
    return {"items": [dict(row) for row in rows]}


@router.get("/mappings")
def mappings(conn=Depends(connection)):
    rows = conn.execute(
        "SELECT m.*, f.flat_number FROM bank_sender_mappings m "
        "JOIN flats f ON f.id=m.flat_id ORDER BY m.normalized_name",
    ).fetchall()
    return {"items": [dict(row) for row in rows]}


@router.post("/mappings", status_code=201)
def create_mapping(data: SenderMappingIn, conn=Depends(connection)):
    normalized = normalize_name(data.display_name)
    if not normalized:
        raise HTTPException(status_code=400, detail="Enter a sender name.")
    if not conn.execute("SELECT 1 FROM flats WHERE id=?", (data.flat_id,)).fetchone():
        raise HTTPException(status_code=404, detail="Flat not found.")
    with conn:
        inserted = conn.execute(
            "INSERT INTO bank_sender_mappings "
            "(normalized_name, display_name, flat_id, active) "
            "VALUES (?,?,?,?) ON CONFLICT(normalized_name, flat_id) DO NOTHING "
            "RETURNING id",
            (normalized, data.display_name.strip(), data.flat_id, int(data.active)),
        ).fetchone()
    if not inserted:
        raise HTTPException(status_code=409, detail="This sender is already mapped to that flat.")
    return {"id": inserted["id"], "normalized_name": normalized}


@router.put("/mappings/{mapping_id}")
def update_mapping(mapping_id: int, data: SenderMappingIn, conn=Depends(connection)):
    normalized = normalize_name(data.display_name)
    if not conn.execute("SELECT 1 FROM bank_sender_mappings WHERE id=?", (mapping_id,)).fetchone():
        raise HTTPException(status_code=404, detail="Sender mapping not found.")
    with conn:
        conn.execute(
            "UPDATE bank_sender_mappings SET normalized_name=?, display_name=?, flat_id=?, "
            "active=?, updated_at=CURRENT_TIMESTAMP WHERE id=?",
            (normalized, data.display_name.strip(), data.flat_id, int(data.active), mapping_id),
        )
    return {"ok": True}


@router.post("/transactions/{transaction_id}/assignment")
def assign_transaction(transaction_id: int, data: TransactionAssignmentIn, conn=Depends(connection)):
    row = conn.execute("SELECT * FROM bank_import_transactions WHERE id=?", (transaction_id,)).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Bank transaction not found.")
    if row["status"] in {"approved", "ignored"}:
        raise HTTPException(status_code=409, detail="This transaction is no longer editable.")
    if data.flat_id is not None and not conn.execute("SELECT 1 FROM flats WHERE id=?", (data.flat_id,)).fetchone():
        raise HTTPException(status_code=404, detail="Flat not found.")
    if data.payment_category == "other" and not (data.other_comment or "").strip():
        raise HTTPException(status_code=400, detail="Other payment comment is required.")
    with conn:
        conn.execute(
            "UPDATE bank_import_transactions SET flat_id=?, payment_category=?, other_comment=?, "
            "match_status='manual', updated_at=CURRENT_TIMESTAMP WHERE id=?",
            (data.flat_id, data.payment_category, (data.other_comment or "").strip(), transaction_id),
        )
        conn.execute(
            "INSERT INTO bank_import_events "
            "(transaction_id,event_type,actor,from_status,to_status,details_json) "
            "VALUES (?,?,?,?,?,?)",
            (transaction_id, "assignment_updated", "admin", row["status"], row["status"],
             json.dumps({"flat_id": data.flat_id, "payment_category": data.payment_category,
                         "other_comment": (data.other_comment or "").strip()})),
        )
    return {"ok": True}


@router.post("/transactions/{transaction_id}/correction")
def correct_transaction(
    transaction_id: int,
    data: TransactionCorrectionIn,
    conn=Depends(connection),
):
    row = conn.execute(
        "SELECT * FROM bank_import_transactions WHERE id=?",
        (transaction_id,),
    ).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Bank transaction not found.")
    if row["status"] in {"approved", "ignored"} or row["linked_payment_id"]:
        raise HTTPException(status_code=409, detail="Approved or ignored transactions cannot be corrected.")

    model_dump = getattr(data, "model_dump", None)
    changes = model_dump(exclude_unset=True) if model_dump else data.dict(exclude_unset=True)
    if not changes:
        raise HTTPException(status_code=400, detail="Provide at least one corrected field.")
    for field in ("post_date", "value_date"):
        if field in changes:
            value = (changes[field] or "").strip()
            if value:
                try:
                    changes[field] = date.fromisoformat(value).isoformat()
                except ValueError as exc:
                    raise HTTPException(status_code=400, detail=f"The corrected {field.replace('_', ' ')} is invalid.") from exc
            else:
                changes[field] = None
    for field in (
        "transaction_id", "remitter_name", "bank_identifier", "remitter_identifier", "upi_identifier",
        "possible_flat_number", "payment_purpose",
    ):
        if field in changes:
            changes[field] = (changes[field] or "").strip() or None

    transaction_type = changes.get("transaction_type", row["extracted_transaction_type"])
    transaction_reference = changes.get("transaction_id", row["extracted_transaction_id"])
    reference_type = row["extracted_reference_type"]
    reference_verified = bool(row["reference_verified"])
    if "transaction_id" in changes or "transaction_type" in changes:
        transaction_reference = changes.get("transaction_id", row["extracted_transaction_id"])
        reference_type = None
        reference_verified = False
        if transaction_reference and transaction_type in {"NEFT", "IMPS", "UPI"}:
            if re.fullmatch(r"\d{8,25}", transaction_reference):
                reference_type = "utr"
                reference_verified = True
        elif transaction_reference and transaction_type == "Cheque deposit":
            if re.fullmatch(r"\d{4,12}", transaction_reference):
                reference_type = "cheque"
                reference_verified = True
        elif transaction_reference:
            reference_type = "manual_candidate"

    value_date = changes.get("value_date", row["value_date"])
    post_date = changes.get("post_date", row["post_date"])
    remitter = changes.get("remitter_name", row["extracted_remitter_name"])
    credit = changes.get("credit_amount_minor", row["credit_amount_minor"])
    debit = changes.get("debit_amount_minor", row["debit_amount_minor"])
    flat = changes.get("possible_flat_number", row["extracted_flat_number"])
    duplicate_of = None
    duplicate_payment_id = None
    duplicate_status = "none"
    duplicate_reason = None
    canonical = (
        canonicalize_utr(transaction_reference)
        if reference_type == "utr" and reference_verified
        else None
    )
    if canonical:
        existing = conn.execute(
            "SELECT id, reference_verified FROM bank_import_transactions "
            "WHERE canonical_utr=? AND id<>? ORDER BY id LIMIT 1",
            (canonical, transaction_id),
        ).fetchone()
        if existing:
            duplicate_of = existing["id"]
            duplicate_status = "confirmed" if existing["reference_verified"] else "possible"
            duplicate_reason = (
                "Verified transaction reference already imported."
                if duplicate_status == "confirmed"
                else "Reference matches a legacy record whose reference was not verified."
            )
        duplicate_payment_id = _find_manual_payment(
            conn, transaction_reference, reference_type, value_date, credit,
            changes.get("flat_id", row["flat_id"]),
        )
        if duplicate_payment_id:
            duplicate_status = "confirmed"
            duplicate_reason = "Verified transaction reference already exists on a payment."
    elif reference_type == "cheque" and reference_verified:
        existing = conn.execute(
            "SELECT id FROM bank_import_transactions "
            "WHERE extracted_reference_type='cheque' "
            "AND COALESCE(extracted_transaction_id,statement_reference)=? "
            "AND value_date=? AND credit_amount_minor=? "
            "AND LOWER(COALESCE(extracted_remitter_name,''))=? AND id<>? "
            "ORDER BY id LIMIT 1",
            (transaction_reference, value_date, credit, (remitter or "").lower(), transaction_id),
        ).fetchone()
        if existing:
            duplicate_of = existing["id"]
            duplicate_status = "confirmed"
            duplicate_reason = "Cheque reference and transaction details match an imported row."
        duplicate_payment_id = _find_manual_payment(
            conn, transaction_reference, reference_type, value_date, credit,
            changes.get("flat_id", row["flat_id"]),
        )
        if duplicate_payment_id:
            duplicate_status = "confirmed"
            duplicate_reason = "Cheque reference and payment details match an existing payment."

    if duplicate_status == "none" and value_date and credit and remitter:
        normalized_remitter = normalize_name(remitter)
        candidates = conn.execute(
            "SELECT id, extracted_remitter_name FROM bank_import_transactions "
            "WHERE value_date=? AND credit_amount_minor=? AND id<>? ORDER BY id",
            (value_date, credit, transaction_id),
        ).fetchall()
        for candidate in candidates:
            if normalize_name(candidate["extracted_remitter_name"]) == normalized_remitter:
                duplicate_of = candidate["id"]
                duplicate_status = "possible"
                duplicate_reason = "Value date, amount, and remitter match an earlier import."
                break

    extraction_warnings = json.loads(row["extraction_warnings"] or "[]")
    parser_warnings = json.loads(row["parser_warnings"] or "[]")
    if "post_date" in changes and post_date:
        extraction_warnings = [w for w in extraction_warnings if w != "post_date_missing_or_invalid"]
    if "value_date" in changes and value_date:
        extraction_warnings = [w for w in extraction_warnings if w != "value_date_missing_or_invalid"]
    if "credit_amount_minor" in changes or "debit_amount_minor" in changes:
        extraction_warnings = [
            w for w in extraction_warnings
            if w not in {"amount_missing_or_invalid", "credit_amount_missing_or_invalid", "debit_credit_ambiguous"}
        ]
    if credit and credit > 0 and debit and debit > 0:
        extraction_warnings.append("debit_credit_ambiguous")
    parser_validation_warnings = {
        "transaction_type_unrecognized",
        "transaction_reference_missing_or_ambiguous",
        "transaction_reference_unverified",
        "remitter_missing_or_ambiguous",
        "bank_identifier_missing_or_ambiguous",
        "remitter_identifier_missing_or_ambiguous",
    }
    parser_warnings = [w for w in parser_warnings if w not in parser_validation_warnings]
    bank_identifier = changes.get("bank_identifier", row["extracted_bank_identifier"])
    remitter_identifier = changes.get(
        "remitter_identifier", row["extracted_remitter_identifier"]
    )
    if transaction_type == "Other":
        parser_warnings.append("transaction_type_unrecognized")
    if not transaction_reference:
        parser_warnings.append("transaction_reference_missing_or_ambiguous")
    elif not reference_verified and transaction_type != "INB MBS":
        parser_warnings.append("transaction_reference_unverified")
    if not remitter:
        parser_warnings.append("remitter_missing_or_ambiguous")
    if transaction_type in {"NEFT", "IMPS", "UPI"} and not bank_identifier:
        parser_warnings.append("bank_identifier_missing_or_ambiguous")
    if transaction_type == "INB MBS" and not remitter_identifier:
        parser_warnings.append("remitter_identifier_missing_or_ambiguous")
    if transaction_type == "INB MBS" and reference_type == "candidate":
        parser_warnings.append("transaction_reference_unverified")
    if flat and "possible_flat_number" in changes:
        changes["flat_match_confidence"] = "manual"

    remaining_warnings = extraction_warnings + parser_warnings
    new_status = "duplicate_candidate" if duplicate_status != "none" else (
        "parse_error" if remaining_warnings or not value_date or not credit or credit <= 0 else "pending"
    )
    column_map = {
        "post_date": "post_date",
        "value_date": "value_date",
        "transaction_id": "extracted_transaction_id",
        "remitter_name": "extracted_remitter_name",
        "transaction_type": "extracted_transaction_type",
        "bank_identifier": "extracted_bank_identifier",
        "upi_identifier": "extracted_upi_identifier",
        "remitter_identifier": "extracted_remitter_identifier",
        "possible_flat_number": "extracted_flat_number",
        "payment_purpose": "extracted_payment_purpose",
        "credit_amount_minor": "credit_amount_minor",
        "debit_amount_minor": "debit_amount_minor",
    }
    updates = {column_map[field]: value for field, value in changes.items() if field in column_map}
    updates.update({
        "transaction_date": value_date,
        "remitter_name": remitter,
        "ifsc": bank_identifier,
        "utr": transaction_reference,
        "canonical_utr": canonical if duplicate_status == "none" else None,
        "extracted_reference_type": reference_type,
        "reference_verified": reference_verified,
        "extracted_flat_confidence": changes.get(
            "flat_match_confidence", row["extracted_flat_confidence"]
        ),
        "parser_status": "manual" if changes else row["parser_status"],
        "parser_warnings": json.dumps(parser_warnings),
        "extraction_warnings": json.dumps(extraction_warnings),
        "duplicate_status": duplicate_status,
        "duplicate_reason": duplicate_reason,
        "duplicate_of_id": duplicate_of,
        "duplicate_payment_id": duplicate_payment_id,
        "status": new_status,
        "last_error_code": next(iter(remaining_warnings), None),
        "updated_at": datetime.now(timezone.utc).isoformat(),
    })
    if "remitter_name" in changes:
        updates["extracted_remitter_name"] = remitter
    if "transaction_id" in changes:
        updates["utr"] = transaction_reference
    if "transaction_type" in changes:
        updates["extracted_transaction_type"] = transaction_type
    if "bank_identifier" in changes:
        updates["extracted_bank_identifier"] = changes["bank_identifier"]
    if "upi_identifier" in changes:
        updates["extracted_upi_identifier"] = changes["upi_identifier"]
    if "remitter_identifier" in changes:
        updates["extracted_remitter_identifier"] = changes["remitter_identifier"]
    if "possible_flat_number" in changes:
        updates["extracted_flat_number"] = flat
    if "payment_purpose" in changes:
        updates["extracted_payment_purpose"] = changes["payment_purpose"]
    if "credit_amount_minor" in changes:
        updates["amount_minor"] = credit if credit and credit > 0 else None
    set_clause = ", ".join(f"{column}=?" for column in updates)
    with conn:
        conn.execute(
            f"UPDATE bank_import_transactions SET {set_clause} WHERE id=?",
            (*updates.values(), transaction_id),
        )
        conn.execute(
            "INSERT INTO bank_import_events "
            "(transaction_id,event_type,actor,from_status,to_status,details_json) "
            "VALUES (?,?,?,?,?,?)",
            (transaction_id, "manual_correction", "admin", row["status"], new_status,
             json.dumps({"changed_fields": sorted(changes)})),
        )
    return {
        "ok": True,
        "status": new_status,
        "duplicate_status": duplicate_status,
        "review_warnings": remaining_warnings,
    }


@router.post("/transactions/{transaction_id}/approve")
def approve_transaction(
    transaction_id: int,
    data: PaymentApprovalIn,
    conn=Depends(connection),
):
    row = conn.execute("SELECT * FROM bank_import_transactions WHERE id=?", (transaction_id,)).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Bank transaction not found.")
    if row["status"] == "approved" and row["linked_payment_id"]:
        payment = conn.execute("SELECT receipt_no FROM payments WHERE id=?", (row["linked_payment_id"],)).fetchone()
        return {"transaction_id": transaction_id, "payment_id": row["linked_payment_id"],
                "receipt_no": payment["receipt_no"] if payment else None, "receipt_status": "separate_action"}
    if row["status"] not in {"pending", "duplicate_candidate"}:
        raise HTTPException(status_code=409, detail="This transaction cannot be approved.")
    if row["duplicate_status"] == "confirmed":
        raise HTTPException(
            status_code=409,
            detail="This transaction has a confirmed duplicate reference. Link the existing payment or resolve the duplicate before approval.",
        )
    if row["duplicate_status"] == "possible" and not data.confirm_possible_duplicate:
        raise HTTPException(
            status_code=409,
            detail="This transaction is a possible duplicate. Confirm the warning after review before approval.",
        )
    if not row["value_date"] and not row["transaction_date"]:
        raise HTTPException(status_code=409, detail="Value date is missing. Correct the extracted details before approval.")
    value_date = row["value_date"] or row["transaction_date"]
    try:
        payment_date = date.fromisoformat(value_date)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="The bank value date is invalid.") from exc
    amount_minor = row["credit_amount_minor"] or row["amount_minor"]
    if not amount_minor or amount_minor <= 0:
        raise HTTPException(status_code=400, detail="A positive credit amount is required.")
    if data.payment_category == "other" and not (data.other_comment or "").strip():
        raise HTTPException(status_code=400, detail="Other payment comment is required.")
    flat = conn.execute("SELECT * FROM flats WHERE id=?", (data.flat_id,)).fetchone()
    if not flat:
        raise HTTPException(status_code=404, detail="Flat not found.")

    reference = ""
    if row["reference_verified"] and row["extracted_reference_type"] in {"utr", "cheque"}:
        reference = row["extracted_transaction_id"] or row["utr"] or ""
    elif row["extracted_reference_type"] == "cheque":
        reference = row["statement_reference"] or ""
    canonical = canonicalize_utr(reference)
    if canonical:
        existing_payment = find_manual_payment_by_utr(conn, reference)
        if existing_payment:
            raise HTTPException(
                status_code=409,
                detail="A payment with this transaction reference already exists. Link it explicitly instead.",
            )

    approved_at = datetime.now(timezone.utc).isoformat()
    with conn:
        claimed = conn.execute(
            "UPDATE bank_import_transactions SET status='approved', flat_id=?, "
            "payment_category=?, other_comment=?, approved_by='admin', approved_at=?, "
            "processed_at=?, updated_at=? WHERE id=? "
            "AND status IN ('pending','duplicate_candidate') AND linked_payment_id IS NULL "
            "RETURNING id",
            (data.flat_id, data.payment_category, (data.other_comment or "").strip(),
             approved_at, approved_at, approved_at, transaction_id),
        ).fetchone()
        if not claimed:
            raise HTTPException(status_code=409, detail="This transaction was already handled.")

        amount = amount_minor / 100
        if data.payment_category == "maintenance":
            payment_id = record_maintenance_payment(
                conn, flat_id=data.flat_id, flat=flat, amount=amount,
                payment_date=payment_date, method="bank_transfer",
                now=society_today(), rates=payment_rates(conn),
                include_interest=False, reference=reference,
                notes=row["original_description"] or "Bank statement credit",
            )
        else:
            payment_id = record_other_payment(
                conn, flat_id=data.flat_id, amount=amount,
                payment_date=payment_date, method="bank_transfer",
                reason=(data.other_comment or "").strip(),
            )
        conn.execute(
            "UPDATE bank_import_transactions SET linked_payment_id=? WHERE id=?",
            (payment_id, transaction_id),
        )
        conn.execute(
            "INSERT INTO bank_import_events "
            "(transaction_id,event_type,actor,from_status,to_status,details_json) "
            "VALUES (?,?,?,?,?,?)",
            (transaction_id, "payment_approved", "admin", row["status"], "approved",
             json.dumps({"payment_id": payment_id, "payment_category": data.payment_category,
                         "payment_date": payment_date.isoformat()})),
        )
    payment = conn.execute("SELECT receipt_no FROM payments WHERE id=?", (payment_id,)).fetchone()
    return {"transaction_id": transaction_id, "payment_id": payment_id,
            "receipt_no": payment["receipt_no"], "receipt_status": "separate_action"}


@router.post("/transactions/{transaction_id}/link-payment")
def link_payment(transaction_id: int, data: PaymentApprovalIn, conn=Depends(connection)):
    row = conn.execute("SELECT * FROM bank_import_transactions WHERE id=?", (transaction_id,)).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Bank transaction not found.")
    if row["status"] == "approved" and row["linked_payment_id"]:
        return {"transaction_id": transaction_id, "payment_id": row["linked_payment_id"],
                "receipt_resent": False}
    if not row["reference_verified"] or row["extracted_reference_type"] not in {"utr", "cheque"}:
        raise HTTPException(status_code=409, detail="This transaction has no verified reference for safe payment matching.")
    reference = row["extracted_transaction_id"] or row["utr"] or ""
    payment_id = find_manual_payment_by_utr(conn, reference)
    if not payment_id:
        raise HTTPException(status_code=404, detail="No existing payment matches this reference.")
    payment = conn.execute("SELECT * FROM payments WHERE id=?", (payment_id,)).fetchone()
    expected_type = "maintenance" if data.payment_category == "maintenance" else "other"
    amount_minor = row["credit_amount_minor"] or row["amount_minor"]
    value_date = row["value_date"] or row["transaction_date"]
    if (
        payment["flat_id"] != data.flat_id
        or payment["payment_type"] != expected_type
        or round(payment["amount"] * 100) != amount_minor
        or payment["payment_date"] != value_date
    ):
        raise HTTPException(status_code=409, detail="The existing payment differs from this bank transaction.")
    approved_at = datetime.now(timezone.utc).isoformat()
    with conn:
        linked = conn.execute(
            "UPDATE bank_import_transactions SET status='approved', flat_id=?, "
            "payment_category=?, other_comment=?, linked_payment_id=?, approved_by='admin', "
            "approved_at=?, processed_at=?, updated_at=? WHERE id=? "
            "AND status IN ('pending','duplicate_candidate') AND linked_payment_id IS NULL "
            "RETURNING id",
            (data.flat_id, data.payment_category, (data.other_comment or "").strip(),
             payment_id, approved_at, approved_at, approved_at, transaction_id),
        ).fetchone()
        if not linked:
            raise HTTPException(status_code=409, detail="This transaction was already handled.")
        conn.execute(
            "INSERT INTO bank_import_events "
            "(transaction_id,event_type,actor,from_status,to_status,details_json) "
            "VALUES (?,?,?,?,?,?)",
            (transaction_id, "existing_payment_linked", "admin", row["status"], "approved",
             json.dumps({"payment_id": payment_id, "receipt_resent": False})),
        )
    return {"transaction_id": transaction_id, "payment_id": payment_id, "receipt_resent": False}


@router.post("/transactions/{transaction_id}/ignore")
def ignore_transaction(transaction_id: int, conn=Depends(connection)):
    row = conn.execute("SELECT status FROM bank_import_transactions WHERE id=?", (transaction_id,)).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Bank transaction not found.")
    if row["status"] in {"approved", "ignored"}:
        raise HTTPException(status_code=409, detail="This transaction is no longer editable.")
    with conn:
        conn.execute(
            "UPDATE bank_import_transactions SET status='ignored', updated_at=CURRENT_TIMESTAMP WHERE id=?",
            (transaction_id,),
        )
        conn.execute(
            "INSERT INTO bank_import_events "
            "(transaction_id,event_type,actor,from_status,to_status) VALUES (?,?,?,?,?)",
            (transaction_id, "ignored", "admin", row["status"], "ignored"),
        )
    return {"ok": True}


@router.post("/transactions/{transaction_id}/receipt")
@router.post("/transactions/{transaction_id}/receipt/send")
def send_receipt(
    transaction_id: int,
    background_tasks: BackgroundTasks,
    conn=Depends(connection),
):
    row = conn.execute(
        "SELECT linked_payment_id FROM bank_import_transactions WHERE id=?",
        (transaction_id,),
    ).fetchone()
    if not row or not row["linked_payment_id"]:
        raise HTTPException(status_code=409, detail="Approve and link a payment before sending a receipt.")
    flat = conn.execute(
        "SELECT f.email FROM payments p JOIN flats f ON f.id=p.flat_id "
        "WHERE p.id=?",
        (row["linked_payment_id"],),
    ).fetchone()
    recipient = (flat["email"] or "").strip() if flat else ""
    existing = conn.execute(
        "SELECT id FROM bank_receipt_outbox WHERE transaction_id=?",
        (transaction_id,),
    ).fetchone()
    with conn:
        if existing:
            outbox_id = existing["id"]
        else:
            outbox = conn.execute(
                "INSERT INTO bank_receipt_outbox "
                "(transaction_id,payment_id,status,recipient_email) "
                "VALUES (?,?, 'queued', ?) RETURNING id",
                (transaction_id, row["linked_payment_id"], recipient),
            ).fetchone()
            if outbox:
                outbox_id = outbox["id"]
            else:
                outbox_id = conn.execute(
                    "SELECT id FROM bank_receipt_outbox WHERE transaction_id=?",
                    (transaction_id,),
                ).fetchone()["id"]
    if not recipient:
        with conn:
            conn.execute(
                "UPDATE bank_receipt_outbox SET status='blocked_missing_email', "
                "recipient_email='' WHERE id=?",
                (outbox_id,),
            )
        raise HTTPException(status_code=409, detail="The selected flat has no saved email.")
    background_tasks.add_task(send_bank_receipt, outbox_id)
    return {"status": "queued", "outbox_id": outbox_id}


@router.post("/transactions/{transaction_id}/receipt/retry")
def retry_receipt(
    transaction_id: int,
    data: ReceiptRetryIn,
    background_tasks: BackgroundTasks,
    conn=Depends(connection),
):
    outbox = conn.execute(
        "SELECT id FROM bank_receipt_outbox WHERE transaction_id=?",
        (transaction_id,),
    ).fetchone()
    if not outbox:
        raise HTTPException(status_code=404, detail="Receipt delivery record not found.")
    try:
        outbox_id = outbox_retry_state(conn, outbox["id"], confirm_uncertain=data.confirm_uncertain)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    background_tasks.add_task(send_bank_receipt, outbox_id)
    return {"status": "queued"}
