# Moving the Statement extractor to production

Target: `Piyush-Daspute/f1_society_maintenance` (deployed on Vercel, data in Supabase PostgreSQL).
Source: this repository, branch `feature/bank-statement-extractor`.
**Nothing here changes the deployed repo. This is the plan; follow it in order.**

## 0. Read this first: Vercel cannot run the OCR

The extractor needs the `tesseract` program and runs for minutes in a background thread that keeps its jobs in memory.
Vercel Python functions have no `tesseract`, short time limits and no memory shared between requests, so **the extractor tab
will not work reliably on Vercel** (the same limits already put receipt emails at risk: see the "Rollback and operational limits"
section of the main README). Choose one:

| Option | What you do | Verdict |
|---|---|---|
| **A. Move the whole app to a Docker host (Render, Railway, Fly.io)** | Use the included `Dockerfile` (installs Tesseract) and `render.yaml`; keep the same Supabase database. | **Recommended.** One app, one login, emails also become reliable. |
| B. Keep Vercel, run the extractor elsewhere | A second service running the same code against the same Supabase, with the same `SECRET_KEY`. | More moving parts (two deployments, CORS or a proxy). Not recommended. |
| C. Keep Vercel and do not ship the tab | Only merge the theme and tidy-ups. | Fine as a first step if you are not ready to change hosting. |

The rest of this guide assumes **A**. Steps 1 to 5 are the same for B.

## 1. Before you touch anything

1. **Back up Supabase**: Dashboard > Database > Backups (or `pg_dump "$DATABASE_URL" -Fc -f society-backup.dump`).
   Keep it outside the repo.
2. Create a **staging** database: a second Supabase project (free) and a second hosted service. Test everything there with
   throwaway flats/emails first. Do not point staging at the production `DATABASE_URL`.
3. Note which migrations the production schema already has: in the SQL editor run
   `select column_name from information_schema.columns where table_name='payments';` and confirm `payment_type`,
   `receipt_reason`, `interest_included` exist (the app adds them on start if missing).

## 2. Bring the code into the real repo (on a branch)

```bash
git clone https://github.com/Piyush-Daspute/f1_society_maintenance.git && cd f1_society_maintenance
git checkout -b feature/statement-extractor
git remote add temp https://github.com/Piyush-Daspute/f1_society_maintenance_TEMP.git
git fetch temp feature/bank-statement-extractor

# new files (nothing existing is overwritten)
git checkout temp/feature/bank-statement-extractor -- \
  app/extractor_api.py app/utr.py bank_statement_extractor docs \
  tests/test_extractor_tab.py Dockerfile .dockerignore render.yaml
```

Then port the edits to **existing** files by looking at the difference (do not blindly overwrite; the real repo may have moved on):

```bash
git diff main temp/feature/bank-statement-extractor -- app/main.py requirements.txt app/payment_service.py
```

| File | What to bring over |
|---|---|
| `app/main.py` | After `email_receipt` is defined and before `STATIC = ...`: `from app import extractor_api`, create the two tables at start-up (`extractor_api.ensure_tables(conn)`), `app.include_router(extractor_api.build_router(auth, conn_dep, email_receipt), dependencies=[Depends(auth)])`, and `app.router.add_event_handler("shutdown", extractor_api.cleanup_jobs)`. |
| `app/static/index.html` | The **Statement extractor** tab: the `extTab` button, the `extractorView` block, the `/* statement extractor tab */` CSS and JS, the `extractor` entry in `setDashboardTab`. The app-wide theme is the `:root` variables at the top. Port by diffing, since the file is large. |
| `requirements.txt` | `openpyxl`, `pdfplumber`, `pypdfium2`, `python-multipart`, `Pillow` (check which the real repo already has). |
| `app/payment_service.py` | Only a docstring change; optional. |
| `tests/` | Remove any tests of the old bank-import feature if the real repo has them (this branch deleted that tab; see step 4). |

Run the tests: `pip install -r requirements-dev.txt && pytest -q` and `cd bank_statement_extractor && pytest -q tests`.
(One older test about a `2028` OCR date may already fail in the real repo; it is unrelated.)

## 3. Database changes (Supabase)

**Existing tables are not altered.** The feature adds two tables, which the app creates by itself at start-up
(`CREATE TABLE IF NOT EXISTS`, safe to run repeatedly). Their definitions are in
[`supabase_extractor_tables.sql`](supabase_extractor_tables.sql) if you prefer to create them manually:

| Table | Columns | Purpose |
|---|---|---|
| `extractor_receipts` | `fingerprint` (PK), `payment_id`, `flat_id`, `created_at` | makes "one receipt per statement row" hold, even across re-uploads |
| `extractor_flat_memory` | `key` (PK), `flat_id` | remembers which flat a sender was assigned to (suggestions only) |

Receipts themselves are ordinary rows in `payments`, using the existing columns (`payment_type` = `maintenance` or `other`,
`receipt_reason`, `reference`, `notes`). The app's database role must be allowed to create tables: the Supabase `postgres` role
from the Session pooler string can.

**Old bank-import tables.** This branch removed the previous "Bank statements" tab. If the production database already has
`bank_import_*` tables, **leave them**. They are unused but harmless, and they hold history you may want. After a backup and a
few weeks of the new flow you can export and drop them yourself; the app no longer touches them.

## 4. Row Level Security (RLS)

Supabase exposes every table in the `public` schema through its REST/GraphQL API using the public `anon` key. This app does not
use that API (it connects straight to PostgreSQL), so the tables should be **locked** for the browser roles:

1. Start the new version once (so the two new tables exist).
2. Supabase > SQL Editor > run [`supabase_rls.sql`](supabase_rls.sql). It enables RLS on `flats`, `payments`, `rates`,
   `settings`, `extractor_receipts`, `extractor_flat_memory`, adds **no policies** (so `anon`/`authenticated` can read and
   write nothing), and revokes their table privileges.
3. The app keeps working: it connects as `postgres`, which bypasses RLS. Verify:
   * the app still loads flats and saves a test payment;
   * the public API is closed: `curl "https://<project-ref>.supabase.co/rest/v1/flats?select=*" -H "apikey: <anon key>"`
     must return an error or `[]`, never rows.
4. Optional: Settings > API (Data API), turn the Data API off entirely if you never use it.
5. If you later add Supabase Auth or a browser client, write explicit policies per table; do not just disable RLS.

Also: keep `DATABASE_URL` only in the host's environment variables, and never use the `service_role` key anywhere in this app.

## 5. Hosting (Option A: Render with Docker)

1. Render > New > Web Service > connect `f1_society_maintenance` (the branch you tested) > Runtime **Docker**
   (or let it read `render.yaml`).
2. **Run exactly one instance** (do not scale out): extraction jobs live in memory. The Dockerfile starts one uvicorn worker.
3. Environment variables: copy every value from Vercel (`APP_ENV=production`, `DATABASE_URL`, `ADMIN_USERNAME`,
   `ADMIN_PASSWORD`, `SECRET_KEY` (same value, so existing sessions stay valid), `SOCIETY_NAME`, `TZ_NAME`, `SMTP_SENDER_MAIL`,
   `SMTP_APP_KEY`, `SMTP_SERVER`, `SMTP_PORT`). Nothing new is required. `TESSERACT_CMD` is only needed if Tesseract is
   not on PATH (the Docker image installs it).
4. Instance size: a scanned PDF is rendered page by page and OCR'd, so give it enough memory and CPU. I have not measured
   memory use; start with at least 1 GB and watch the first real upload on staging. A 35-page statement took about 3 to 4
   minutes on 2 CPUs.
5. Health check path `/healthz` (already in `render.yaml`).
6. Deploy to **staging first** and run the checklist in step 7. Then deploy production with the production variables.

### Cut-over from Vercel
1. Deploy on Render and test on its `onrender.com` URL against production data (after the backup).
2. Point your domain's DNS (or share the new URL) at Render. Keep the Vercel project for a few days as an instant fallback.
3. Update the GitHub variable `APP_BASE_URL` (Actions > Variables) to the new URL so the Supabase keep-alive workflow
   pings the right place.
4. When happy, pause or delete the Vercel project. `vercel.json` and `api/` can stay in the repo or be removed.

## 6. Security notes
* The tab is behind the same login as the rest of the app. The login is a single shared admin account: use a long
  password and HTTPS only.
* Bank statements are personal and financial data. The upload is deleted when extraction ends and nothing from it is stored
  except what you turn into receipts. Do not put statements in the repo, in chat or in logs. (`.gitignore` blocks `*.pdf`.)
* A receipt is a real payment record and an email to a resident. The send button always asks for confirmation and cannot
  be repeated for the same statement row.
* Make sure the receipt sender (Settings > Receipt sender) works before a real run; test with *Send test email*.

## 7. Staging checklist (do all before production)
- [ ] App starts; `/healthz` returns `{"ok":true}`; the three tabs load: Maintenance, Other receipts, Statement extractor.
- [ ] Upload a small text PDF or Excel: rows appear. Upload a real scanned statement: finishes, counts look right.
- [ ] Assign a flat that has a (test) email, send a **Maintenance** receipt: payment appears in Maintenance, email arrives.
- [ ] Send an **Other** receipt with a reason: reason appears in the PDF and email; Maintenance dues unchanged.
- [ ] Press send again / re-upload the same statement: the second receipt is refused.
- [ ] Flat without an email: refused with a clear message and nothing recorded.
- [ ] Restart the service: the table is gone (expected); receipts already sent remain.
- [ ] RLS: the `anon` REST call returns no rows (step 4).

## 8. Rollback
* Code: redeploy the previous Vercel/Render deployment. The new tables are additive, so older code ignores them.
* Data: receipts created through the tab are normal `payments` rows. To undo one, remove it the way you remove any
  payment, and delete its fingerprint row from `extractor_receipts` if you want to allow re-sending that statement row.
* To remove the feature entirely: delete the two `extractor_*` tables (the app will recreate them if the code is deployed again).

## 9. Known limits
* Tuned on one SBI statement layout; other banks need new parser rules (flagged *Partial/Review* meanwhile).
* Jobs are in memory and single-instance; no queue. Large concurrent uploads are not supported.
* Accuracy on the supplied statement is in [`VALIDATION.md`](../bank_statement_extractor/docs/VALIDATION.md); always review
  *Partial* and *Review* rows before sending receipts.
