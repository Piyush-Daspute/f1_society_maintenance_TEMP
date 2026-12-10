"""Srinidhi Society maintenance - one small FastAPI app + one HTML page."""
import base64
import hashlib
import hmac
import json
import os
import re
import time
from datetime import date, datetime
from pathlib import Path

from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parent.parent / ".env")

from fastapi import BackgroundTasks, Depends, FastAPI, Header, HTTPException  # noqa: E402
from fastapi.responses import FileResponse, Response  # noqa: E402
from pydantic import BaseModel  # noqa: E402

from app import db, ledger, mailer  # noqa: E402
from app.receipt_pdf import build_receipt  # noqa: E402

SOCIETY = os.getenv("SOCIETY_NAME", "Srinidhi Society")
APP_ENV = os.getenv("APP_ENV", "development").lower()
ADMIN_USER = os.getenv("ADMIN_USERNAME", "admin")
ADMIN_PASS = os.getenv("ADMIN_PASSWORD", "admin123")
SECRET_KEY = os.getenv("SECRET_KEY", "").strip()
if APP_ENV == "production":
    if not db.DATABASE_URL:
        raise RuntimeError("DATABASE_URL is required in production")
    if not SECRET_KEY or SECRET_KEY == "any-long-random-text":
        raise RuntimeError("SECRET_KEY must be configured in production")
    if ADMIN_PASS == "admin123" or ADMIN_PASS == "change-me":
        raise RuntimeError("ADMIN_PASSWORD must be changed in production")
SECRET = (SECRET_KEY or "srinidhi|" + ADMIN_PASS).encode()
METHODS = {"cash", "upi", "bank_transfer", "cheque"}
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")

app = FastAPI(title="Srinidhi Society Maintenance")
db.init_db()


def today():
    try:
        from zoneinfo import ZoneInfo
        return datetime.now(ZoneInfo(os.getenv("TZ_NAME", "Asia/Kolkata"))).date()
    except Exception:
        return date.today()


def label(ym):
    return date(int(ym[:4]), int(ym[5:]), 1).strftime("%B %Y")


# ── auth (tiny signed token, no extra libraries) ─────────────────────────────
def make_token():
    body = base64.urlsafe_b64encode(json.dumps({"exp": time.time() + 7 * 86400}).encode()).decode()
    sig = hmac.new(SECRET, body.encode(), hashlib.sha256).hexdigest()
    return f"{body}.{sig}"


def auth(authorization: str = Header(default="")):
    try:
        body, sig = authorization.removeprefix("Bearer ").split(".")
        good = hmac.new(SECRET, body.encode(), hashlib.sha256).hexdigest()
        if hmac.compare_digest(sig, good) and json.loads(base64.urlsafe_b64decode(body))["exp"] > time.time():
            return True
    except Exception:
        pass
    raise HTTPException(401, "Please sign in again")


def conn_dep():
    c = db.connect()
    try:
        yield c
    finally:
        c.close()


class Login(BaseModel):
    username: str
    password: str


@app.post("/api/login")
def login(d: Login):
    ok = hmac.compare_digest(d.username, ADMIN_USER) & hmac.compare_digest(d.password, ADMIN_PASS)
    if not ok:
        time.sleep(0.6)
        raise HTTPException(401, "Wrong username or password")
    return {"token": make_token()}


# ── helpers ──────────────────────────────────────────────────────────────────
def rates_list(c):
    return [dict(r) for r in c.execute("SELECT * FROM rates ORDER BY effective_from")]


def flat_state(c, flat, rates, now):
    pays = [dict(p) for p in c.execute(
        "SELECT id, payment_date, amount, interest_waived, interest_included FROM payments "
        "WHERE flat_id=? AND payment_type='maintenance'", (flat["id"],)
    )]
    return ledger.simulate(dict(flat), pays, rates, now)


def public_state(s):
    return {k: v for k, v in s.items() if k != "alloc"}


# ── dashboard ────────────────────────────────────────────────────────────────
@app.get("/api/dashboard")
def dashboard(c=Depends(conn_dep), _=Depends(auth)):
    now, rates = today(), rates_list(c)
    cur = now.strftime("%Y-%m")
    out, expected, collected, paid_n = [], 0.0, 0.0, 0
    for f in c.execute("SELECT * FROM flats ORDER BY flat_number"):
        s = flat_state(c, f, rates, now)
        st = s.get("status", "unpaid")
        paid_n += st == "paid"
        charge = s.get("charge_amount", 0)
        remaining = s.get("current_remaining", 0)
        expected += charge
        collected += max(0, round(charge - remaining, 2))
        out.append({"id": f["id"], "flat_number": f["flat_number"], "floor": f["floor"], "owner_name": f["owner_name"],
                    "email": f["email"],
                    "is_rented": bool(f["is_rented"]), "status": st, "overdue": s.get("overdue", False),
                    "total_due": s.get("maintenance_due", 0), "current_remaining": s.get("current_remaining", 0),
                    "maintenance_due": s.get("maintenance_due", 0), "interest_due": s.get("interest_due", 0),
                    "arrears": s.get("arrears", 0)})
    return {"society": SOCIETY, "month": label(cur), "started": cur >= ledger.START, "start_label": label(ledger.START),
            "flats": out, "paid_count": paid_n, "total_flats": len(out), "expected": expected, "collected": collected}


# ── one flat ─────────────────────────────────────────────────────────────────
def payment_row(r):
    return {k: r[k] for k in ("id", "receipt_no", "payment_date", "amount", "maintenance_applied", "interest_applied",
                              "interest_waived", "advance", "months_covered", "balance_after", "method", "reference",
                              "notes", "email_status", "email_error", "email_to", "payment_type", "receipt_reason",
                              "interest_included")}


@app.get("/api/flats/{flat_id}")
def flat_detail(flat_id: int, c=Depends(conn_dep), _=Depends(auth)):
    f = c.execute("SELECT * FROM flats WHERE id=?", (flat_id,)).fetchone()
    if not f:
        raise HTTPException(404, "Flat not found")
    now = today()
    s = flat_state(c, f, rates_list(c), now)
    pays = [payment_row(p) for p in c.execute("SELECT * FROM payments WHERE flat_id=? ORDER BY payment_date DESC, id DESC", (flat_id,))]
    return {"flat": {"id": f["id"], "flat_number": f["flat_number"], "floor": f["floor"], "owner_name": f["owner_name"],
                     "email": f["email"], "phone": f["phone"], "is_rented": bool(f["is_rented"])},
            "state": public_state(s), "month": label(s["cur"]), "today": now.isoformat(), "start": ledger.START + "-01",
            "payments": pays}


class FlatEdit(BaseModel):
    owner_name: str
    email: str = ""
    phone: str = ""
    is_rented: bool = False


@app.put("/api/flats/{flat_id}")
def flat_edit(flat_id: int, d: FlatEdit, c=Depends(conn_dep), _=Depends(auth)):
    email, name = d.email.strip(), d.owner_name.strip()
    if not name:
        raise HTTPException(400, "Owner name can't be empty")
    if email and not EMAIL_RE.match(email):
        raise HTTPException(400, "That email address doesn't look right")
    with c:
        n = c.execute("UPDATE flats SET owner_name=?, email=?, phone=?, is_rented=? WHERE id=?",
                      (name, email, d.phone.strip(), int(d.is_rented), flat_id)).rowcount
    if not n:
        raise HTTPException(404, "Flat not found")
    return {"ok": True}


# ── payments ─────────────────────────────────────────────────────────────────
class PayIn(BaseModel):
    amount: float
    payment_date: str
    method: str
    include_interest: bool = False
    interest_to_charge: float | None = None  # admin's override, asked BEFORE recording
    reference: str = ""
    notes: str = ""


def receipt_pdf_for(c, p, f):
    return build_receipt(
        mailer.get_cfg(c)["sender_name"] or SOCIETY, p["receipt_no"],
        date.fromisoformat(p["payment_date"]).strftime("%d-%m-%Y"), f["flat_number"], f["owner_name"], dict(p))


def email_receipt(payment_id: int):
    """Runs in the background after the response is sent. Never raises."""
    c = db.connect()
    try:
        p = c.execute("SELECT * FROM payments WHERE id=?", (payment_id,)).fetchone()
        f = c.execute("SELECT * FROM flats WHERE id=?", (p["flat_id"],)).fetchone()
        to = (f["email"] or "").strip()
        if not to:
            status, err = "no_email", ""
        else:
            try:
                cfg = mailer.get_cfg(c)
                pdf = receipt_pdf_for(c, p, f)
                received_on = date.fromisoformat(p["payment_date"]).strftime("%d %B %Y")
                if p["payment_type"] == "other":
                    body = (f"Dear {f['owner_name']},\n\nThank you. We have received Rs. {p['amount']:,.2f} on "
                            f"{received_on} for {p['receipt_reason']} for flat {f['flat_number']}.\n\n"
                            f"Your receipt ({p['receipt_no']}) is attached.\n\nRegards,\n{cfg['sender_name']}")
                    subject = f"Society receipt {p['receipt_no']} - Flat {f['flat_number']}"
                else:
                    body = (f"Dear {f['owner_name']},\n\nThank you. We have received Rs. {p['amount']:,.2f} on "
                            f"{received_on} towards the maintenance of flat {f['flat_number']}.\n\n"
                            f"Applied to: {p['months_covered'] or '-'}\n"
                            f"Balance outstanding: Rs. {p['balance_after']:,.2f}\n\n"
                            f"Your receipt ({p['receipt_no']}) is attached.\n\nRegards,\n{cfg['sender_name']}")
                    subject = f"Maintenance receipt {p['receipt_no']} - Flat {f['flat_number']}"
                mailer.send(cfg, to, subject, body, pdf, f"{p['receipt_no']}.pdf")
                status, err = "sent", ""
            except Exception as e:  # noqa: BLE001
                status, err = "failed", str(e)[:300]
        with c:
            c.execute("UPDATE payments SET email_status=?, email_error=?, email_to=? WHERE id=?", (status, err, to, payment_id))
    finally:
        c.close()


@app.post("/api/flats/{flat_id}/pay")
def pay(flat_id: int, d: PayIn, bg: BackgroundTasks, c=Depends(conn_dep), _=Depends(auth)):
    f = c.execute("SELECT * FROM flats WHERE id=?", (flat_id,)).fetchone()
    if not f:
        raise HTTPException(404, "Flat not found")
    now, rates = today(), rates_list(c)
    try:
        pdate = date.fromisoformat(d.payment_date)
    except ValueError:
        raise HTTPException(400, "Invalid date")
    if pdate > now:
        raise HTTPException(400, "Payment date can't be in the future")
    if pdate.strftime("%Y-%m") < ledger.START:
        raise HTTPException(400, f"Records start from {label(ledger.START)}")
    if d.method not in METHODS:
        raise HTTPException(400, "Pick a payment method")
    amount = round(d.amount, 2)
    if amount <= 0:
        raise HTTPException(400, "Amount must be more than zero")

    with c:
        cur = c.execute(
            "INSERT INTO payments (flat_id, payment_date, amount, method, interest_included, reference, notes) "
            "VALUES (?,?,?,?,?,?,?) RETURNING id",
            (flat_id, pdate.isoformat(), amount, d.method, int(d.include_interest), d.reference.strip(), d.notes.strip()),
        )
        pid = cur.fetchone()[0]
        pays = [dict(p) for p in c.execute(
            "SELECT id, payment_date, amount, interest_waived, interest_included FROM payments "
            "WHERE flat_id=? AND payment_type='maintenance'", (flat_id,)
        )]
        s = ledger.simulate(dict(f), pays, rates, now)
        waived = 0.0
        if d.include_interest and d.interest_to_charge is not None:
            owed = s["alloc"][pid]["pool_before"]
            chosen = min(max(round(d.interest_to_charge, 2), 0.0), owed)
            waived = round(owed - chosen, 2)
            for p in pays:
                if p["id"] == pid:
                    p["interest_waived"] = waived
            s = ledger.simulate(dict(f), pays, rates, now)
        a = s["alloc"][pid]
        parts = [label(m) for m in a["covered"]] + [label(m) + " (part)" for m in a["partial"]]
        if a["interest_applied"] > 0 and not parts:
            parts = ["Interest only"]
        if a["advance"] > 0:
            parts.append(f"Advance credit Rs. {a['advance']:,.2f}")
        c.execute("""UPDATE payments SET receipt_no=?, maintenance_applied=?, interest_applied=?, interest_waived=?,
                     interest_included=?, advance=?,
                     months_covered=?, balance_after=? WHERE id=?""",
                  (f"SR-{pid:06d}", a["maintenance_applied"], a["interest_applied"], a["interest_waived"],
                   int(d.include_interest), a["advance"],
                   ", ".join(parts), a["balance_after"], pid))
    bg.add_task(email_receipt, pid)
    return {"id": pid, "receipt_no": f"SR-{pid:06d}", "has_email": bool(f["email"].strip())}


class OtherPaymentIn(BaseModel):
    flat_id: int
    amount: float
    reason: str
    method: str


@app.post("/api/other-payments")
def other_payment(d: OtherPaymentIn, bg: BackgroundTasks, c=Depends(conn_dep), _=Depends(auth)):
    f = c.execute("SELECT * FROM flats WHERE id=?", (d.flat_id,)).fetchone()
    if not f:
        raise HTTPException(404, "Flat not found")
    amount = round(d.amount, 2)
    reason = d.reason.strip()
    if amount <= 0:
        raise HTTPException(400, "Amount must be more than zero")
    if not reason:
        raise HTTPException(400, "Enter a reason for this payment")
    if len(reason) > 200:
        raise HTTPException(400, "Reason must be 200 characters or fewer")
    if d.method not in METHODS:
        raise HTTPException(400, "Pick a payment method")
    payment_date = today().isoformat()
    with c:
        cur = c.execute(
            "INSERT INTO payments (flat_id, payment_date, amount, method, payment_type, receipt_reason) "
            "VALUES (?,?,?,?,?,?) RETURNING id",
            (d.flat_id, payment_date, amount, d.method, "other", reason),
        )
        pid = cur.fetchone()[0]
        receipt_no = f"SR-{pid:06d}"
        c.execute("UPDATE payments SET receipt_no=? WHERE id=?", (receipt_no, pid))
    bg.add_task(email_receipt, pid)
    return {"id": pid, "receipt_no": receipt_no, "has_email": bool(f["email"].strip())}


@app.get("/api/payments/{pid}")
def payment_status(pid: int, c=Depends(conn_dep), _=Depends(auth)):
    p = c.execute("SELECT * FROM payments WHERE id=?", (pid,)).fetchone()
    if not p:
        raise HTTPException(404, "Not found")
    return payment_row(p)


@app.post("/api/payments/{pid}/resend")
def resend(pid: int, bg: BackgroundTasks, c=Depends(conn_dep), _=Depends(auth)):
    if not c.execute("SELECT 1 FROM payments WHERE id=?", (pid,)).fetchone():
        raise HTTPException(404, "Not found")
    with c:
        c.execute("UPDATE payments SET email_status='pending', email_error='' WHERE id=?", (pid,))
    bg.add_task(email_receipt, pid)
    return {"ok": True}


@app.get("/api/payments/{pid}/receipt.pdf")
def receipt_pdf(pid: int, c=Depends(conn_dep), _=Depends(auth)):
    p = c.execute("SELECT * FROM payments WHERE id=?", (pid,)).fetchone()
    if not p:
        raise HTTPException(404, "Not found")
    f = c.execute("SELECT * FROM flats WHERE id=?", (p["flat_id"],)).fetchone()
    return Response(receipt_pdf_for(c, p, f), media_type="application/pdf",
                    headers={"Content-Disposition": f'inline; filename="{p["receipt_no"]}.pdf"'})


# ── settings ─────────────────────────────────────────────────────────────────
@app.get("/api/settings")
def get_settings(c=Depends(conn_dep), _=Depends(auth)):
    now = today()
    cur = max(now.strftime("%Y-%m"), ledger.START)
    r = ledger.rate_for(rates_list(c), cur)
    cfg = mailer.get_cfg(c)
    has_pay = bool(c.execute(
        "SELECT 1 FROM payments WHERE substr(payment_date,1,7)=? AND payment_type='maintenance'", (cur,)
    ).fetchone())
    return {"amount": r["amount"], "rented_amount": r["rented_amount"], "interest_percent": round(r["interest_rate"] * 100, 2),
            "current_label": label(cur), "next_label": label(ledger.next_ym(cur)), "current_locked": has_pay,
            "email": {"sender": cfg["sender"], "sender_name": cfg["sender_name"], "server": cfg["server"],
                      "port": cfg["port"], "password_set": bool(cfg["password"])}}


class RatesIn(BaseModel):
    amount: float
    rented_amount: float
    interest_percent: float
    apply_from: str  # "current" | "next"


@app.put("/api/settings/rates")
def set_rates(d: RatesIn, c=Depends(conn_dep), _=Depends(auth)):
    if d.amount < 0 or d.rented_amount < 0:
        raise HTTPException(400, "Amounts can't be negative")
    if not 0 <= d.interest_percent <= 5:
        raise HTTPException(400, "Interest must be between 0% and 5%")
    cur = max(today().strftime("%Y-%m"), ledger.START)
    if d.apply_from == "current":
        if c.execute(
            "SELECT 1 FROM payments WHERE substr(payment_date,1,7)=? AND payment_type='maintenance'", (cur,)
        ).fetchone():
            raise HTTPException(400, "Payments already exist this month - apply from next month instead")
        eff = cur
    else:
        eff = ledger.next_ym(cur)
    with c:  # one value for "all the future": drop any later schedule rows
        c.execute("DELETE FROM rates WHERE effective_from >= ?", (eff,))
        c.execute("INSERT INTO rates VALUES (?,?,?,?)", (eff, d.amount, d.rented_amount, round(d.interest_percent / 100, 4)))
    return {"effective_from": label(eff)}


class EmailIn(BaseModel):
    sender: str
    sender_name: str = ""
    password: str = ""  # blank = keep the saved one
    server: str = "smtp.gmail.com"
    port: int = 465


@app.put("/api/settings/email")
def set_email(d: EmailIn, c=Depends(conn_dep), _=Depends(auth)):
    if not EMAIL_RE.match(d.sender.strip()):
        raise HTTPException(400, "Sender email doesn't look right")
    old = mailer.get_cfg(c)
    if d.sender.strip().lower() != old["sender"].lower() and not d.password:
        raise HTTPException(400, "A new sender address needs its own App Password")
    with c:
        db.set_setting(c, "smtp_sender", d.sender.strip())
        db.set_setting(c, "sender_name", d.sender_name.strip() or SOCIETY)
        db.set_setting(c, "smtp_server", d.server.strip() or "smtp.gmail.com")
        db.set_setting(c, "smtp_port", str(d.port))
        if d.password:
            db.set_setting(c, "smtp_password", d.password.replace(" ", ""))
    return {"ok": True}


@app.post("/api/settings/email/test")
def test_email(c=Depends(conn_dep), _=Depends(auth)):
    cfg = mailer.get_cfg(c)
    try:
        mailer.send(cfg, cfg["sender"], f"Test from {cfg['sender_name']}",
                    "This is a test. Receipts will be sent from this address.")
    except RuntimeError as e:
        raise HTTPException(400, str(e))
    return {"ok": True, "to": cfg["sender"]}


STATIC = Path(__file__).resolve().parent / "static"


@app.get("/")
def index():
    return FileResponse(STATIC / "index.html")


@app.get("/healthz")
def healthz():
    conn = db.connect()
    try:
        conn.execute("SELECT 1").fetchone()
        return {"ok": True}
    finally:
        conn.close()


@app.get("/about")
def about():
    return FileResponse(STATIC / "about.html")


@app.get("/privacy")
def privacy():
    return FileResponse(STATIC / "privacy.html")


@app.get("/terms")
def terms():
    return FileResponse(STATIC / "terms.html")
