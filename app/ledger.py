"""Billing engine: replays a flat's history month by month.

Rules (kept deliberately simple):
  * A charge is added on the 1st of every month, starting START.
  * A payment optionally clears accrued interest first, then the oldest unpaid
    month (FIFO). If interest is not included, the payment goes to maintenance
    and the calculated interest remains outstanding.
  * At the END of every month that has closed, interest is charged on whatever
    is still unpaid (unpaid maintenance + unpaid interest, i.e. compounding).
    Pay inside the month and no interest is ever charged.
  * The interest rate and maintenance amount come from the `rates` schedule,
    so changing them only affects the months from the chosen month onward.
  * `interest_waived` on a payment is the part of the accrued interest the admin
    chose not to charge when recording that payment.
"""

START = "2026-10"  # first billing month (YYYY-MM)


def ym_range(start, end):
    y, m = int(start[:4]), int(start[5:])
    ey, em = int(end[:4]), int(end[5:])
    while (y, m) <= (ey, em):
        yield f"{y:04d}-{m:02d}"
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)


def next_ym(ym):
    y, m = int(ym[:4]), int(ym[5:])
    return f"{y + 1:04d}-01" if m == 12 else f"{y:04d}-{m + 1:02d}"


def rate_for(rates, ym):
    chosen = rates[0]
    for r in rates:  # rates sorted by effective_from
        if r["effective_from"] <= ym:
            chosen = r
    return chosen


def simulate(flat, payments, rates, today):
    cur = today.strftime("%Y-%m")
    if cur < START:
        return {"started": False, "cur": cur, "alloc": {}}

    by_month = {}
    for p in sorted(payments, key=lambda p: (p["payment_date"], p["id"])):
        by_month.setdefault(p["payment_date"][:7], []).append(p)

    charges, pool, credit, alloc = [], 0.0, 0.0, {}

    for ym in ym_range(START, cur):
        r = rate_for(rates, ym)
        amt = float(r["rented_amount"] if flat["is_rented"] else r["amount"])
        use = min(credit, amt)
        credit = round(credit - use, 2)
        charges.append({"ym": ym, "amount": amt, "remaining": round(amt - use, 2)})

        for p in by_month.get(ym, []):
            pool_before = pool
            pay = round(float(p["amount"]), 2)
            interest_included = bool(p.get("interest_included", True))
            waive = min(max(float(p["interest_waived"] or 0), 0.0), pool) if interest_included else 0.0
            pool = round(pool - waive, 2)
            ip = min(pay, pool) if interest_included else 0.0
            pool = round(pool - ip, 2)
            pay = round(pay - ip, 2)

            covered, partial, mp = [], [], 0.0
            for c in charges:
                if pay <= 0:
                    break
                if c["remaining"] > 0:
                    m = min(pay, c["remaining"])
                    c["remaining"] = round(c["remaining"] - m, 2)
                    pay = round(pay - m, 2)
                    mp += m
                    (covered if c["remaining"] == 0 else partial).append(c["ym"])
            credit = round(credit + pay, 2)
            alloc[p["id"]] = {
                "interest_applied": round(ip, 2),
                "maintenance_applied": round(mp, 2),
                "advance": pay,
                "interest_waived": round(waive, 2),
                "pool_before": pool_before,
                "covered": covered,
                "partial": partial,
                "balance_after": round(sum(c["remaining"] for c in charges) + pool, 2),
            }

        if ym < cur:  # month closed -> interest on what is still unpaid
            base = sum(c["remaining"] for c in charges) + pool
            pool = round(pool + base * float(r["interest_rate"]), 2)

    this = charges[-1]
    arrears = round(sum(c["remaining"] for c in charges[:-1]), 2)
    maint_total = round(sum(c["remaining"] for c in charges), 2)
    if this["remaining"] <= 0:
        status = "paid"
    elif this["remaining"] < this["amount"]:
        status = "partial"
    else:
        status = "unpaid"
    return {
        "started": True,
        "cur": cur,
        "status": status,
        "charge_amount": this["amount"],
        "current_remaining": this["remaining"],
        "arrears": arrears,
        "interest_due": round(pool, 2),
        "maintenance_due": maint_total,
        "total_due": maint_total,
        "credit": credit,
        "overdue": arrears > 0 or pool > 0,
        "alloc": alloc,
    }
