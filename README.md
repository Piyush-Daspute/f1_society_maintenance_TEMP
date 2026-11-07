# Srinidhi Society – Maintenance (v2, simplified)

One small Python app + one HTML page. No Node, no Docker, no PostgreSQL – data lives in `society.db`.

## Run
1. Copy `.env.example` to `.env` and set `ADMIN_PASSWORD` (if you skip this, login is `admin` / `admin123`).
2. Windows: double-click `start.bat`   |   Mac/Linux: `./start.sh`
3. Open http://localhost:8000

## Using it
- **Grid** – every flat for the current month: green = paid, amber = part paid, grey = not paid, red badge = has earlier dues.
- **Click a flat** – left page: record a payment (the interest override comes first, before the amount). Right page: owner name / email / contact (top) and payment history (bottom).
- **Receipts** – after each payment a PDF receipt is emailed to the flat's saved email. History shows Emailed / Failed, with *Resend* and *Receipt PDF*.
- **Settings** – maintenance amounts + interest slider (applies from this or next month, never to past months) and the receipt sender email.

## Gmail sender
Settings > Receipt sender: enter the Gmail address and a 16-character **App Password**
(Google Account > Security > 2-Step Verification > App passwords). Use "Send test email" to check.

## Billing rules
- Billing starts **October 2026**. Nothing earlier exists.
- Interest is charged at the end of each month on whatever is still unpaid (compounding). Pay within the month = no interest.
- A payment clears interest first, then the oldest unpaid month. Extra money becomes advance credit.
- "Interest to charge" on the payment form can be lowered to waive interest; the waived amount is shown on the receipt.

## Files
`app/main.py` (API) · `app/ledger.py` (billing rules) · `app/mailer.py` · `app/receipt_pdf.py` · `app/static/index.html` (the whole UI)
