# Srinidhi Society - Maintenance

One FastAPI service serves the admin UI and API. Local development uses SQLite;
production uses Supabase PostgreSQL so data survives Render restarts and deploys.

## Local run

1. Copy `.env.example` to `.env`.
2. Set a non-default `ADMIN_PASSWORD` and `SECRET_KEY`.
3. Leave `DATABASE_URL` empty for local SQLite.
4. Windows: double-click `start.bat`; macOS/Linux: run `./start.sh`.
5. Open <http://localhost:8000>.

The first startup creates the schema and the default 28-flat seed only when the
database is empty. The local `society.db` file is ignored by Git.

## Deploy with Render + Supabase

Netlify is not required for this version because the frontend is already served
by FastAPI. Deploy the repository as one Render web service.

### 1. Create Supabase PostgreSQL

1. Create a Supabase project and set a strong database password.
2. Open **Connect**, choose the **Session pooler** connection string, and copy
   the URI. Do not use the browser `anon` key; this app connects directly to
   PostgreSQL.
3. Keep the URI private. It contains database credentials.

No tables or seed data need to be created manually. The app creates its
idempotent schema and the default flats/rates on first startup. This deployment
intentionally does not import the existing local `society.db`.

### 2. Create the Render service

1. Push this repository to GitHub.
2. In Render, choose **New > Blueprint** and select the repository, or create a
   Python web service manually.
3. Use:
   - Build command: `pip install -r requirements.txt`
   - Start command: `uvicorn app.main:app --host 0.0.0.0 --port $PORT`
   - Health check path: `/healthz`
4. Add these environment variables in Render:
   - `DATABASE_URL`: Supabase Session pooler URI
   - `APP_ENV`: `production`
   - `ADMIN_USERNAME`: a non-default username
   - `ADMIN_PASSWORD`: a long random password
   - `SECRET_KEY`: a long random value, kept stable across deploys
   - `SOCIETY_NAME`: the displayed society name
   - `TZ_NAME`: `Asia/Kolkata`
   - `SMTP_SENDER_MAIL`: Gmail sender address (optional fallback)
   - `SMTP_APP_KEY`: Gmail 16-character App Password (optional fallback)
   - `SMTP_SERVER`: `smtp.gmail.com`
   - `SMTP_PORT`: `465`
5. Deploy and wait for Render's `/healthz` check to pass.

The app's Settings page can save SMTP values into Supabase. For a first
deployment, setting the SMTP variables in Render is safer because the app
database currently stores the sender settings as ordinary application values.

### 3. Smoke-test production

1. Open the Render URL and confirm the login page loads.
2. Sign in with the Render admin credentials.
3. Confirm the dashboard shows 28 seeded flats.
4. Update one flat's owner details and refresh the page.
5. Record a small test payment and confirm the receipt PDF opens.
6. Configure Gmail and use **Settings > Send test email**.
7. Restart/redeploy the Render service and confirm the edited flat and payment
   remain. This verifies Supabase persistence.

### 4. Rollback

Render can redeploy the previous successful commit. Supabase is separate from
the application deployment, so rolling back the code does not erase database
rows. Before schema changes, create a Supabase backup/export.

## Application behavior

- **Grid:** every flat for the current month; green = paid, amber = part paid,
  grey = not paid, and a red badge marks earlier dues.
- **Payments:** interest is cleared first, then the oldest unpaid month; excess
  becomes advance credit.
- **Receipts:** a PDF can be opened from history and emailed over SMTP.
- **Billing:** billing starts October 2026 and rates apply from the selected
  effective month.

## Important production notes

- Never commit `.env`, `DATABASE_URL`, Gmail App Passwords, or `society.db`.
- Keep a stable `SECRET_KEY`; changing it invalidates existing login tokens.
- Start with one Render instance. If multiple instances are added later, move
  email delivery to a durable job queue instead of relying on in-process
  background tasks.
