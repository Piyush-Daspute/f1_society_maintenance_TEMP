# Srinidhi Society - Maintenance

One FastAPI service serves the admin UI and API. Local development uses SQLite;
production uses Supabase PostgreSQL so data survives Vercel deployments.

## Local run

1. Copy `.env.example` to `.env`.
2. Set a non-default `ADMIN_PASSWORD` and `SECRET_KEY`.
3. Leave `DATABASE_URL` empty for local SQLite.
4. Windows: double-click `start.bat`; macOS/Linux: run `./start.sh`.
5. Open <http://localhost:8000>.

The first startup creates the schema and the default 28-flat seed only when the
database is empty. The local `society.db` file is ignored by Git.

## Deploy with Vercel + Supabase

The frontend and FastAPI API are deployed together as one Vercel Python
serverless function. Netlify and Render are not required for this setup.

### 1. Create Supabase PostgreSQL

1. Create a Supabase project and set a strong database password.
2. Open **Connect**, choose the **Session pooler** connection string, and copy
   the URI. Do not use the browser `anon` key; this app connects directly to
   PostgreSQL.
3. Keep the URI private. It contains database credentials.

No tables or seed data need to be created manually. The app creates its
idempotent schema and the default flats/rates on first startup. This deployment
intentionally does not import the existing local `society.db`.

### 2. Configure Vercel

1. Push this repository to GitHub.
2. In Vercel, choose **Add New > Project**, import the GitHub repository, and
   keep the repository root as the project root.
3. Vercel detects [vercel.json](./vercel.json) and uses
   [api/index.py](./api/index.py) as the Python entrypoint. Do not configure a
   `uvicorn` start command; Vercel invokes the ASGI app itself.
4. Open **Project Settings > Environment Variables** and add each variable to
   the **Production** environment:
   - `APP_ENV` = `production`
   - `DATABASE_URL` = Supabase **Session pooler** PostgreSQL URI
   - `ADMIN_USERNAME` = a new non-default username
   - `ADMIN_PASSWORD` = a long random password
   - `SECRET_KEY` = a long random value, kept stable across deploys
   - `SOCIETY_NAME` = `Srinidhi Society`
   - `TZ_NAME` = `Asia/Kolkata`
   - `SMTP_SENDER_MAIL` = Gmail sender address
   - `SMTP_APP_KEY` = 16-character Gmail App Password
   - `SMTP_SERVER` = `smtp.gmail.com`
   - `SMTP_PORT` = `465`
5. Click **Save**, then deploy or redeploy. Environment-variable changes apply
   to new deployments, not already-running deployments.
6. If you also use Vercel Preview deployments, add the same variables to
   **Preview**. Use a separate Supabase project or database for Preview if you
   do not want test data mixed with production.

### Keep the Supabase project active

The app's `/healthz` endpoint runs `SELECT 1` against its configured database.
The **Supabase keepalive** GitHub Actions workflow calls this endpoint daily:

1. In the GitHub repository, open **Settings > Secrets and variables > Actions
   > Variables** and add `APP_BASE_URL` with the Vercel production URL
   (for example, `https://your-app.vercel.app`, without a trailing slash).
2. Open **Actions** and enable workflows if prompted.
3. Run **Supabase keepalive** once with **Run workflow** to verify it. Scheduled
   runs occur daily at 03:30 UTC (09:00 India time).

The workflow fails visibly if the URL is missing or the database check fails.
This best-effort ping is not a guarantee against Supabase pausing a project;
review Supabase's current Free plan inactivity policy.

### 3. Local environment variables

Never commit `.env` or `.env.*.local`. For local development, copy
[.env.example](./.env.example) to `.env` and set:

```text
APP_ENV=development
DATABASE_URL=
ADMIN_USERNAME=admin
ADMIN_PASSWORD=your-local-password
SECRET_KEY=your-local-secret
```

Leave `DATABASE_URL` empty to use the ignored local `society.db`. To test the
production database locally, put the Supabase URI in `.env` temporarily and
never commit that file.

### 4. Supabase connection details

1. In Supabase, open **Connect**.
2. Select the **Session pooler** connection string, not the browser `anon` key.
3. Copy the complete PostgreSQL URI, including its password, into Vercel's
   `DATABASE_URL` value.
4. If the URI contains special characters in the password, use the URI exactly
   as Supabase provides it; do not expose it in GitHub, screenshots, or chat.
5. The app creates its tables and the default 28 flats/rate on first startup
   when the database is empty. Existing local `society.db` data is not imported.

### 5. Gmail SMTP setup

1. Enable 2-Step Verification on the Gmail account.
2. Create a Google **App Password**; do not use the normal Gmail password.
3. Put the 16-character App Password in Vercel as `SMTP_APP_KEY`.
4. Set `SMTP_SENDER_MAIL` to the same Gmail address.
5. Keep `SMTP_SERVER=smtp.gmail.com` and `SMTP_PORT=465`.
6. After saving Vercel variables, redeploy and use **Settings > Send test email**.

### 6. Production smoke test

1. Open the Vercel deployment URL and confirm the login page loads.
2. Sign in with `ADMIN_USERNAME`/`ADMIN_PASSWORD`.
3. Open `/healthz`; it should return `{"ok":true}`.
4. Confirm the dashboard shows 28 seeded flats.
5. Edit a flat and refresh the page.
6. Record a small test payment and open its receipt PDF.
7. Use **Settings > Send test email**.
8. Redeploy and confirm the edited flat and payment remain in Supabase.

### 7. Rollback and operational limits

Vercel can redeploy a previous deployment from the Deployments page. Supabase
is separate from Vercel, so rolling back application code does not erase rows.
Create a Supabase backup before schema changes.

Each Vercel request is serverless; it does not provide a persistent local
filesystem. That is why production must use Supabase and must not use SQLite.
Start with one deployment and test receipt delivery after every email-related
change. The current email sender runs as a FastAPI background task; verify the
receipt email in production because serverless platforms may terminate work
after a response. If delivery is intermittent, move email delivery to a
durable queue or a dedicated email function.

### Bank-import schema rollout

The bank-import schema is versioned separately and is not applied during app
startup. Local development uses SQLite at `society.db` unless `DB_PATH` is set.
Initialize the existing application first so `flats` and `payments` are present.
To explicitly apply the migration to local SQLite, run
`python -m app.bank_import.migrations --apply --sqlite`; the flag ignores
`DATABASE_URL` so it cannot select Supabase. Migration tests use fresh files or
a temporary copy of the local database and never overwrite the original.

The migrations add bank-import tables and review metadata without rewriting
existing transaction descriptions, payment records, approval events, or links.
PostgreSQL compatibility is maintained in the migration, but has not been
tested against Supabase. Staging review, backup, deployment, and production
migration remain separate approval steps.

Scanned/image-only PDF statements are rendered locally with `pypdfium2` and
processed with Tesseract OCR. Install Tesseract with English language data and
make `tesseract` available on `PATH`, or set `TESSERACT_CMD` to its executable.
OCR is column-aware; uncertain dates, amounts, or narration are retained with
review warnings instead of being inferred. The original narration and raw
extracted fields are stored separately. Only verified UTRs or cheque identities
are used for confirmed duplicate checks; matching date/amount/remitter details
are shown as possible duplicates and require explicit review before approval.
Existing imported rows are not automatically reprocessed by schema migrations.

### Statement upload

Use the Bank Statement Transactions tab to upload `.xlsx` or text-based `.pdf`
statements. Legacy `.xls` and scanned/image-only PDFs are not supported in the
current release. Uploads are size-limited, validated by content, extracted
locally, and de-duplicated by file hash. Debit rows remain in import diagnostics
but are not added to the approval queue.

### Bank receipt approval

Imported credits stay pending until an admin selects a flat and classifies the
payment. Approval records a maintenance payment through the existing ledger
allocation, or an Other payment with a mandatory comment, using the original
bank value date and bank-transfer method. The payment and bank-transaction link
are committed together. Receipt generation and email delivery are separate
explicit actions. A matching manual payment can be linked by reference without
creating another payment or resending its receipt.

Run the local test suite with `python -m pip install -r requirements-dev.txt`
followed by `python -m unittest discover -s tests -v`.

## Application behavior

- **Grid:** every flat for the current month; green = paid, amber = part paid,
  grey = not paid, and a red badge marks earlier dues.
- **Monthly collection:** counts only maintenance paid toward the current
  month's charge, not the full amount of a payment covering multiple months.
- **Payments:** calculated interest is shown separately and is not included by
  default. The payment form has an opt-in checkbox to include it; when selected,
  interest is cleared first, then the oldest unpaid maintenance month. Without
  it, payments go to the oldest unpaid maintenance month and accrued interest
  remains calculated and outstanding. Excess becomes advance credit.
- **Receipts:** maintenance receipts and separate other-payment receipts can
  be opened as PDFs and emailed over SMTP. Other receipts use the same
  sequential receipt numbers but do not change maintenance balances.
- **Billing:** billing starts October 2026 and rates apply from the selected
  effective month.

## Important production notes

- Never commit `.env`, `DATABASE_URL`, Gmail App Passwords, or `society.db`.
- Keep a stable `SECRET_KEY`; changing it invalidates existing login tokens.
- If email delivery is intermittent on Vercel, move it to a durable job queue
  instead of relying on in-process background tasks.


## Statement extractor tab (added on branch `feature/bank-statement-extractor`)

A **Statement extractor** tab sits beside Maintenance / Other receipts / Bank statements. It runs the OCR extractor in
`bank_statement_extractor/` (see its README) inside the app, behind the normal sign-in.

1. Upload a PDF (scanned or text) or Excel statement and press *Extract transactions*.
2. For each credit choose the flat in the **Flat** column. *Fill suggested flats* only fills empty choices (from earlier
   assignments of the same sender, or a flat number found in the description) and sends nothing.
3. Press **Send receipt** on one transaction. This asks for confirmation, records the payment (method from the payment
   type, reference = the real transaction ID/cheque number only) and emails the receipt PDF to the flat's saved email.
   Only *Successful* rows (or rows you ticked "I have checked this row") can be sent; debits cannot.
4. Safety: a row can produce one receipt only (fingerprint table `extractor_receipts`, also across re-uploads); an
   existing payment with the same reference blocks a second one; a flat without a saved email blocks the send before
   anything is recorded. Rows dated before the ledger start (`ledger.START`) must be sent as an "Other" receipt with a reason.

Needs the `tesseract` binary for scanned PDFs (set `TESSERACT_CMD` if needed) and a long-running host: extraction jobs are
kept in memory, so on serverless hosts (Vercel) the tab will not work reliably; Render or a local run is fine.

Theme: the whole app now uses the extractor's colours; the primary button colour is `--btn` in `app/static/index.html`.
