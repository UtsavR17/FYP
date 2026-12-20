# Bike World: Admin Panel, Supplier Portal and Employee Portal (Flask)

The staff-facing Flask app of the Motorbike Sales and Servicing Management System. Supabase is
the database, auth and storage. The customer shop is a separate Next.js app.

## Run it locally

Requires Python 3.14 (see `.python-version`).

```powershell
py -m venv venv
venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
Copy-Item .env.example .env   # then fill in the values
py run.py                     # http://127.0.0.1:5000
```

`FLASK_DEBUG=true` in `.env` turns on Flask debug mode for `py run.py`. gunicorn does not run on
Windows, so locally keep using `py run.py`. Tests: see `tests/README.md`.

## Deploying to Render

The app runs on Render as one free web service (`render.yaml`), behind Render's HTTPS.

| Setting | Value |
|---|---|
| Runtime | Python 3.14 (from `.python-version`) |
| Build command | `pip install -r requirements.txt` |
| Start command | `gunicorn run:app --bind 0.0.0.0:$PORT --workers 2 --timeout 120` |
| Health check | `/healthz` (public, no login, no database call) |

Keep gunicorn's default sync workers (no `--threads`). Every request sets the signed-in user's
Supabase session on the worker's shared client, so one worker must handle one request at a time.

**Environment variables** (Render Dashboard, the service, Environment). Names only: values are
never committed.

| Name | Required | Purpose |
|---|---|---|
| `APP_ENV` | Yes on Render | Set to `production`. The app then refuses to start without `FLASK_SECRET_KEY`, sends the session cookie over HTTPS only (Secure) and keeps debug off |
| `FLASK_SECRET_KEY` | Yes on Render | Long random string that signs the session cookie. Generate one with `python -c "import secrets; print(secrets.token_hex(32))"` |
| `SUPABASE_URL` | Yes | Supabase project URL |
| `SUPABASE_ANON_KEY` | Yes | Supabase anon (public) key |
| `SUPABASE_SERVICE_KEY` | Yes | Service-role key, server only: portal login management and shared-login checks. It is never sent to the browser |
| `FLASK_DEBUG` | No | Local only. Ignored when `APP_ENV=production` |
| `AUTH_RECHECK_SECONDS` | No | Seconds between full checks of a staff login with Supabase Auth; between checks the session is trusted. Default 300, `0` checks on every page. Not needed on Render unless you want another value |
| `PORT` | Set by Render | Default 10000. gunicorn binds to it |

In production the session cookie is HttpOnly, SameSite=Lax and Secure, and the app trusts one
proxy (Render's load balancer) for the scheme, host and client address, so absolute links such as
the Employee Portal login link shown to staff use `https://`.

### Steps

1. Render Dashboard, New, Blueprint: connect the GitHub repository and the branch to deploy.
   Render reads `render.yaml`. Before the first deploy, choose the `region` nearest the Supabase
   project in `render.yaml` (it cannot be changed later). Enter the values for `APP_ENV`
   (`production`), `FLASK_SECRET_KEY`, `SUPABASE_URL`, `SUPABASE_ANON_KEY` and
   `SUPABASE_SERVICE_KEY`, then apply. Open `https://<service>.onrender.com/healthz`: it
   answers `ok`.
2. **Free tier:** the service sleeps after 15 minutes without traffic, and waking it takes about
   a minute (30 to 60 seconds). Before a demo, open `/healthz` a few minutes earlier. The disk is
   temporary, which is fine because product images and supplier documents live in Supabase
   Storage. Free services cannot send mail on ports 25, 465 or 587, and this app sends no email.
3. **Supabase Auth, URL configuration:** nothing to add for this app. It signs staff, suppliers
   and employees in with email and password, creates portal logins with the email already
   confirmed, and uses no Supabase redirect URL. Only if a Supabase email link flow is added
   later, add `https://<service>.onrender.com` under Authentication, URL Configuration,
   Redirect URLs.
4. **Client shop:** the Supplier Portal login URL is
   `https://<service>.onrender.com/supplier-portal/login`. Set that full URL as
   `NEXT_PUBLIC_SUPPLIER_PORTAL_URL` on the shop's host and redeploy the shop.
5. **Smoke test** on `https://<service>.onrender.com`:
   - Staff login at `/auth/login`.
   - The dashboard loads with its charts.
   - Create a record (for example a colour) and see it in the list.
   - Upload a product image on a spare part (JPG, PNG or WebP, up to 2 MB) and see it shown.
   - Supplier Portal login at `/supplier-portal/login` with a supplier account.
   - Employee Portal login at `/employee-portal/login` with an employee account.
   - Log out of each, and check that the address bar stays on `https://`.
