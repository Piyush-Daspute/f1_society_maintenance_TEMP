"""Shared payment-recording operations used by manual and statement-extractor flows."""
import os
from datetime import date, datetime
from zoneinfo import ZoneInfo

from app import ledger


def society_today():
    return datetime.now(ZoneInfo(os.getenv("TZ_NAME", "Asia/Kolkata"))).date()


def payment_rates(conn):
    return [dict(row) for row in conn.execute("SELECT * FROM rates ORDER BY effective_from")]


def month_label(year_month):
    year, month = year_month.split("-", 1)
    return date(int(year), int(month), 1).strftime("%B %Y")


def record_maintenance_payment(
    conn,
    *,
    flat_id,
    flat,
    amount,
    payment_date,
    method,
    now,
    rates,
    include_interest=False,
    interest_to_charge=None,
    reference="",
    notes="",
):
    cursor = conn.execute(
        "INSERT INTO payments "
        "(flat_id, payment_date, amount, method, interest_included, reference, notes, payment_type) "
        "VALUES (?,?,?,?,?,?,?,'maintenance') RETURNING id",
        (flat_id, payment_date.isoformat(), amount, method, int(include_interest),
         reference.strip(), notes.strip()),
    )
    payment_id = cursor.fetchone()[0]
    payments = [dict(row) for row in conn.execute(
        "SELECT id, payment_date, amount, interest_waived, interest_included FROM payments "
        "WHERE flat_id=? AND payment_type='maintenance'",
        (flat_id,),
    )]
    allocation = ledger.simulate(dict(flat), payments, rates, now)["alloc"][payment_id]
    waived = 0.0
    if include_interest and interest_to_charge is not None:
        chosen = min(max(round(interest_to_charge, 2), 0.0), allocation["pool_before"])
        waived = round(allocation["pool_before"] - chosen, 2)
        for payment in payments:
            if payment["id"] == payment_id:
                payment["interest_waived"] = waived
        allocation = ledger.simulate(dict(flat), payments, rates, now)["alloc"][payment_id]

    covered = [month_label(month) for month in allocation["covered"]]
    covered.extend(month_label(month) + " (part)" for month in allocation["partial"])
    if allocation["interest_applied"] > 0 and not covered:
        covered = ["Interest only"]
    if allocation["advance"] > 0:
        covered.append(f"Advance credit Rs. {allocation['advance']:,.2f}")
    conn.execute(
        "UPDATE payments SET receipt_no=?, maintenance_applied=?, interest_applied=?, "
        "interest_waived=?, interest_included=?, advance=?, months_covered=?, "
        "balance_after=? WHERE id=?",
        (f"SR-{payment_id:06d}", allocation["maintenance_applied"],
         allocation["interest_applied"], allocation["interest_waived"],
         int(include_interest), allocation["advance"], ", ".join(covered),
         allocation["balance_after"], payment_id),
    )
    return payment_id


def record_other_payment(conn, *, flat_id, amount, payment_date, method, reason):
    cursor = conn.execute(
        "INSERT INTO payments "
        "(flat_id, payment_date, amount, method, payment_type, receipt_reason) "
        "VALUES (?,?,?,?,?,?) RETURNING id",
        (flat_id, payment_date.isoformat(), amount, method, "other", reason),
    )
    payment_id = cursor.fetchone()[0]
    conn.execute(
        "UPDATE payments SET receipt_no=? WHERE id=?",
        (f"SR-{payment_id:06d}", payment_id),
    )
    return payment_id
