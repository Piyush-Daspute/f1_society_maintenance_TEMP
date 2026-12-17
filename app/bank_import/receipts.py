"""Outbox delivery for receipts created from approved bank transactions."""
from datetime import datetime, timedelta, timezone

from app import db

OUTBOX_LEASE_SECONDS = 600


def _now():
    return datetime.now(timezone.utc)


def _as_utc(value):
    if isinstance(value, datetime):
        parsed = value
    else:
        parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def send_bank_receipt(outbox_id):
    conn = db.connect()
    try:
        now = _now()
        with conn:
            claimed = conn.execute(
                "UPDATE bank_receipt_outbox SET status='sending', attempt_count=attempt_count+1, "
                "last_attempt_at=?, lease_expires_at=?, updated_at=? "
                "WHERE id=? AND status='queued' RETURNING payment_id, recipient_email",
                (now.isoformat(), (now + timedelta(seconds=OUTBOX_LEASE_SECONDS)).isoformat(),
                 now.isoformat(), outbox_id),
            ).fetchone()
        if not claimed:
            return
        payment_id = claimed["payment_id"]
        recipient_email = claimed["recipient_email"]
    finally:
        conn.close()

    try:
        from app.main import email_receipt
        result = email_receipt(payment_id, recipient_email=recipient_email)
    except Exception:
        conn = db.connect()
        try:
            with conn:
                conn.execute(
                    "UPDATE bank_receipt_outbox SET status='unknown', "
                    "last_error='receipt_delivery_interrupted', lease_expires_at=NULL, "
                    "updated_at=? WHERE id=? AND status='sending'",
                    (_now().isoformat(), outbox_id),
                )
        finally:
            conn.close()
        raise

    now = _now()
    status = "sent" if result["status"] == "sent" else "failed"
    conn = db.connect()
    try:
        with conn:
            conn.execute(
                "UPDATE bank_receipt_outbox SET status=?, last_error=?, "
                "sent_at=?, lease_expires_at=NULL, updated_at=? "
                "WHERE id=? AND status='sending'",
                (status, result["error"] or None,
                 now.isoformat() if status == "sent" else None,
                 now.isoformat(), outbox_id),
            )
    finally:
        conn.close()


def outbox_retry_state(conn, outbox_id, confirm_uncertain=False):
    row = conn.execute(
        "SELECT status, lease_expires_at FROM bank_receipt_outbox WHERE id=?",
        (outbox_id,),
    ).fetchone()
    if not row:
        raise LookupError("Receipt outbox entry not found.")
    status = row["status"]
    now = _now()
    if status == "sent":
        raise ValueError("This receipt has already been sent.")
    if status == "sending":
        lease_expires = _as_utc(row["lease_expires_at"]) if row["lease_expires_at"] else now
        if lease_expires > now:
            raise ValueError("Receipt delivery is still in progress.")
        with conn:
            conn.execute(
                "UPDATE bank_receipt_outbox SET status='unknown', lease_expires_at=NULL, "
                "last_error='delivery_status_uncertain', updated_at=? "
                "WHERE id=? AND status='sending'",
                (now.isoformat(), outbox_id),
            )
        raise ValueError(
            "The previous email attempt may have completed. Check the recipient mailbox before retrying."
        )
    if status == "unknown" and not confirm_uncertain:
        raise ValueError(
            "Email delivery is uncertain. Confirm you checked the recipient mailbox before retrying."
        )
    if status not in {"queued", "failed", "unknown"}:
        raise ValueError("This receipt cannot be retried in its current state.")
    with conn:
        queued = conn.execute(
            "UPDATE bank_receipt_outbox SET status='queued', last_error=NULL, "
            "lease_expires_at=NULL, updated_at=? WHERE id=? AND status=? RETURNING id",
            (now.isoformat(), outbox_id, status),
        ).fetchone()
    if not queued:
        raise ValueError("Receipt state changed; refresh and try again.")
    return outbox_id
