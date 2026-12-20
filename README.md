# Srinidhi Society - Maintenance

A small admin app for a housing society: record maintenance and other payments, email receipts, and turn a bank
statement into structured transactions and receipts. One FastAPI service serves the UI and the API. Local development
uses SQLite; production uses Supabase PostgreSQL.

## What is in the app (three tabs)

| Tab | Purpose |
|---|---|
| **Maintenance** | Floor-by-floor grid of 28 flats: record a monthly maintenance payment, see dues, interest and advance, email the receipt. |
| **Other receipts** | Receipts for anything that is not monthly maintenance (parking, repairs, deposits...) with a reason. |
| **Statement extractor** | Upload a bank statement (scanned PDF, text PDF, Excel), extract sender / type / transaction ID / cheque number, assign each credit to a flat, and send a receipt per transaction. See [docs/STATEMENT_EXTRACTOR.md](docs/STATEMENT_EXTRACTOR.md). |

Settings (receipt sender, rates, test email) are under the gear icon.

## Documentation

| File | Contents |
|---|---|
| [docs/STATEMENT_EXTRACTOR.md](docs/STATEMENT_EXTRACTOR.md) | How the extractor tab works and how it extracts |
| [docs/PRODUCTION.md](docs/PRODUCTION.md) | Moving it into the deployed repo: hosting, Supabase tables, RLS, cut-over, rollback |
| [docs/supabase_rls.sql](docs/supabase_rls.sql), [docs/supabase_extractor_tables.sql](docs/supabase_extractor_tables.sql) | SQL to run in Supabase |
| [bank_statement_extractor/README.md](bank_statement_extractor/README.md) | The extraction library and its command line |
| [bank_statement_extractor/docs/](bank_statement_extractor/docs) | Statement formats found, validation results |

## Project layout

```text
app/                      FastAPI app (main.py, db.py, ledger.py, payment_service.py, mailer.py, receipt_pdf.py,
                          extractor_api.py = extractor tab backend, utr.py, static/ = the web pages)
bank_statement_extractor/ OCR + parsing library, CLI and its tests (imported by app/extractor_api.py)
tests/                    app tests (database, ledger, receipts, extractor receipt flow)
api/index.py, vercel.json Vercel entry point;  Dockerfile, render.yaml = Docker hosting (needed for OCR)
docs/                     documentation and SQL
```

## Local run

1. Copy `.env.example` to `.env`.
2. Set a non-default `ADMIN_PASSWORD` and `SECRET_KEY`.
3. Leave `DATABASE_URL` empty for local SQLite.
4. For scanned PDFs install [Tesseract OCR](https://github.com/tesseract-ocr/tesseract) (on PATH, or set `TESSERACT_CMD`).
5. Windows: double-click `start.bat`; macOS/Linux: run `./start.sh`.
6. Open <http://localhost:8000>.

Tests: `pip install -r requirements-dev.txt && pytest -q`, then `cd bank_statement_extractor && pytest -q tests`.

> The Statement extractor needs Tesseract and a long-running server process, so it works locally and on Docker hosts
> (Render, Railway, Fly) but **not reliably on Vercel serverless**. See [docs/PRODUCTION.md](docs/PRODUCTION.md).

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
