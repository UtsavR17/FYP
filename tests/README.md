# Admin Panel tests

Fake-client tests: an in-memory fake of supabase-py plus Flask's test client. They need no
database and make no network calls. The harness replaces `app.supabase_admin_client` with a
fake module, so the real service key in `.env` is never loaded by a test.

Run from the repo root with the project venv:

```bash
venv/Scripts/python -W ignore tests/test_smoke.py
venv/Scripts/python -W ignore tests/test_fix5.py
venv/Scripts/python tests/fix5_mutate.py
```

| File | What it covers |
|---|---|
| `fake_supabase.py` | Fake client: query builder, rpc, storage, and an `auth.admin` recorder (users with `banned_until`, simulated failures) |
| `harness.py` | Flask app, `install()`, `url()`, and the `Base` test case with `get`, `post` and `rows` |
| `test_smoke.py` | Every Admin GET route renders without a server error |
| `test_fix1.py`, `fix1_mutate.py` | Fix Phase 1: payments and sales |
| `test_fix2.py`, `fix2_mutate.py` | Fix Phase 2: PO receiving gate and compatibility feedback |
| `test_fix3.py`, `fix3_mutate.py` | Fix Phase 3: appointment workflow |
| `test_empty_fields.py` | Empty optional fields render empty, never "None" |
| `test_fix5.py` | Fix Phase 5: customer history, delete rules, online account deactivation |
| `fix5_mutate.py` | Breaks each Phase 5 rule in turn; every change must fail a test |
| `test_fix7_ids.py` | Fix Phase 7: plain numeric ids on every page, type badges, flash and modal texts, searches by number and old forms |
| `test_fix7_ui.py` | Fix Phase 7: collapsible sidebar markup and logic, unpaid online order wording, portal brand hint |
| `fixtures_ids.py`, `record_searches.py` | Search dataset, and the search results recorded on main before Phase 7 |
| `fix7_mutate.py` | Breaks the id helper, the search normaliser and the Phase 7 wording in turn |
| `test_appt_create_status.py`, `appt_create_mutate.py` | Appointment Create: only Pending or Confirmed offered and accepted, employee required, Edit and the transition table unchanged |
| `test_sale_flow.py`, `sale_flow_mutate.py` | Sale Create goes to the locked payment page (fallbacks to the Sale view or the list), double submit refused, no Edit in the Sales list, Edit kept on the Sale view |
| `test_sale_hardening.py`, `sale_hardening_mutate.py` | Sales Spare Parts Stage 1: motorbike must be Available on Create (and on Edit when the bike changes), sale removed again when the bike cannot be marked Sold, shared customer validator used by Customer Create and Edit, Stock delete message names sales |
| `test_sale_customer_picker.py`, `sale_customer_picker_mutate.py` | Sales Spare Parts Stage 3: customer search (2 characters, filter characters removed, every word matched, 20 results, no email or address), Add New Customer (script header, shared validator, NIC and phone duplicates, email warning, unique race), the picker on Sale Create and Edit, sale_form.js |
| `test_sale_spare_parts.py`, `sale_spare_parts_mutate.py` | Sales Spare Parts Stage 4: Sale Type radios (none chosen, required), GET /sales/parts (category check, 3 queries, stock on hand only, sorted labels), spare-part lines (1 to 50, quantity, warranty 0 to 120, price, no duplicates), record_spare_part_sale called without a total and never a Stock write, database message shown alone with the lines kept, price refresh, no retry, one-time form token, bike options with price and VIN, no em dash on the form or page title |
| `test_sale_integration.py`, `sale_integration_mutate.py` | Sales Spare Parts Stage 5: spare-part sales in Payments (sale-info and card with items instead of the bike, DEC-5 rules, the "Payment not recorded:" refusal on create and edit), Sale view items and stock status, Edit blocked, Sales list labels from one query, Type filter and search, delete through delete_spare_part_sale, nothing deleted when the sale cannot be loaded, motorcycle delete unchanged, dashboard series split and Sales tile, no Stock write from the sale, payment or dashboard routes |
| `test_employee_portal.py`, `employee_portal_fake.py`, `employee_portal_mutate.py` | Task 50 Stage A: Employee Portal login and session isolation (throwaway sign-in, token write-back, expiry, admin and supplier sessions untouched), dashboard, attendance (clock in and out, capped and open shifts), pay estimate, leave (every rule and database error code, cancel), mechanic-only jobs (take and release, every error, stale pages), password change, and security checks (shared client never used, views only, no select all, no audit labels) |
| `test_admin_employee_portal.py`, `admin_employee_portal_mutate.py` | Task 50 Stage B: Admin Panel support for the Employee Portal. Role mechanic flag, Employee email (validation, lower case, duplicates), portal login create and reset (one-time password, link race, shared logins refused, failed lookups fail safe), safe delete (shared login kept, friendly foreign key messages), list badges, Employee Leaves list (filters, whitelist, pagination), Attendance (12 hour cap, per-shift rounding, Mauritius month bounds, Close shift rules and race), appointment leave warning, dashboard pills and sidebar |
| `test_deploy_ready.py`, `deploy_ready_mutate.py` | Task 59 Render readiness: public /healthz (no login, no database call), production settings (APP_ENV=production refuses to start without FLASK_SECRET_KEY, debug off, Secure HttpOnly SameSite=Lax cookie), ProxyFix for one proxy only in production, pinned requirements with gunicorn, render.yaml and .env.example with names only, the README section, no dash characters, no local disk writes and no hardcoded local addresses |
| `test_sale_date_locked.py`, `sale_date_locked_mutate.py` | Task 61 sale date set by the server: a new Motorcycle or Spare Part sale gets today's date in Mauritius (UTC+4) and a posted SaleDate (forged, empty or invalid) is ignored; the date is passed explicitly to the insert and to record_spare_part_sale; just after 20:00 UTC is already the next day, just before midnight Mauritius time is still the same day; an edit never writes the date; the field is shown disabled with no name and a "Set automatically" hint |
| `test_admin_performance.py`, `admin_performance_mutate.py` | Task 64 performance fixes: dashboard counts from one `dashboard_counts` RPC with the same numbers as the old queries (checked against the SQL file's keys), fallback to the old queries when the function is missing with one warning and no second RPC for 10 minutes; the staff login checked with one `get_user` at most every `AUTH_RECHECK_SECONDS` (default 300), an expired token always checked, login starting and logout clearing the interval, a revoked user logged out at the next check, no `set_session` and no client rebuild, each request's own token on the shared client; parallel dashboard reads in a fixed order with at most 6 workers, no request context in workers and one failure not breaking the others; a failed count shows a dash and "unavailable", never 0; no dash characters in the new files |
| `test_dashboard_read_retry.py`, `dashboard_read_retry_mutate.py` | Task 65 Supabase connections and dropped reads: every client the app creates (shared, service-role, both portals) uses HTTP/1.1 instead of one shared HTTP/2 connection, and one central transport (`app/utils/read_retry.py`) retries a read once after httpx ReadError, WriteError, RemoteProtocolError or ConnectError: GET, HEAD and the read-only `dashboard_counts` and `is_staff` functions, never writes, write RPCs, sign-in, other errors or timeouts, never twice; the retry survives the REST client rebuilds after sign-in and sign-out and covers auth `get_user`; the log shows method and path only; a dashboard list whose read still failed says it is unavailable instead of looking empty, and Today's appointments and Payments received show a dash |

Set `REPO=<other checkout>` to run the suites against another worktree.
