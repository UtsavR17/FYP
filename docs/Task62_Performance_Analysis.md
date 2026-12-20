# Task 62: Why every Admin Panel page feels slow

Analysis only: no application behaviour was changed. Measured on 2026-12-20 on the local laptop
(Windows, Mauritius) against the cloud Supabase project, plus public probes of the Render service.

## 0. Short answer

Every page is slow because of **round trips, not database work**. From this laptop one Supabase call
costs about **240 ms** whatever it does (measured: health check 240 ms, small selects 233 to 260 ms).
Every page makes these calls **one after another**:

- 2 auth calls before the page code even starts (about 500 ms),
- a brand new HTTP client on every page, which costs **about 600 ms** of CPU on this laptop,
- then the page's own queries, all sequential: 2 (spare parts) to 9 (sales list) to **43 (dashboard)**.

Template rendering (2 to 86 ms) and the browser assets (warm: under 300 ms) are minor.

## 1. How it was measured

- **Profiling helper** `tools/profile_app.py`: a separate launcher used instead of `run.py`, which
  refuses to start unless `APP_PROFILE=1`. Nothing in `app/` imports it, so the app, its tests and
  Render are unaffected (an earlier version inside `create_app()` tripped the deploy guards in
  `tests/test_deploy_ready.py`, so it was moved out). It wraps `httpx.Client.send` (every Supabase REST,
  RPC, auth and storage call goes through it), counts new HTTP clients and new TCP/TLS connections, and
  times Jinja rendering with Flask's template signals. It logs method and URL path only: no headers,
  tokens, query strings or bodies. It is in its own commit named "profiling helper" so it can be dropped.
  Run: `$env:APP_PROFILE = "1"; venv/Scripts/python tools/profile_app.py`
- Local server: the launcher above with `APP_PROFILE=1`, `FLASK_DEBUG=false`. Pages opened in the browser pane
  while signed in as staff; each page measured 2 or more times (dashboard 9 times). Browser timings from
  the Navigation and Resource Timing APIs.
- Latency probes: raw TCP and TLS to the Supabase host, warm and cold HTTPS calls to `/auth/v1/health`.
- Render: `curl` timings of `/healthz`, `/auth/login` and a static file on
  `https://bike-world-admin.onrender.com` (public pages only).
- CPU probes: time to build `httpx.Client()`, the PostgREST client and a Supabase client.

**Not measured:** signed-in pages on Render (would need a login from this session); latency between
Render (Frankfurt) and Supabase (Ireland, eu-west-1, as stated by the user); database-side query
plans (no SQL allowed); a cold first visit with an empty browser cache for every page (only the login
page was measured cold).

## 2. Measurements

### 2.1 Network

| Probe | Result |
|---|---|
| DNS for the Supabase host | 52 ms; resolves to Cloudflare (edge in Mauritius, `cf-ray ... -MRU`) |
| TCP connect to the edge | median 22 ms |
| TLS handshake | median 83 ms |
| Warm HTTPS call (`/auth/v1/health`) | median **244 ms**, min 240 ms |
| Warm small REST select | median 258 ms |
| Cold first call (new connection) | **1387 ms** |
| Render `/healthz` while asleep | **32.9 s** (free plan wake-up) |
| Render `/healthz` warm | 274 ms to 939 ms TTFB from Mauritius |
| Render `/auth/login` warm | 349 ms, 903 B (brotli) |

The Cloudflare edge is local, so the 240 ms is the distance from the edge to the Supabase origin.
Warm REST calls take 233 to 260 ms, the same as the health check: **the database itself spends almost
nothing per query** (under about 20 ms). Every call costs one long round trip.

### 2.2 Server side per page (local, signed in)

| Page | Server total | Supabase calls (in order) | Time in calls | Render | HTML |
|---|---|---|---|---|---|
| Login GET | 1 to 35 ms | 0 | 0 | 0 to 8 ms | 2.8 KB |
| Login POST | 1.5 to 3.5 s | auth `token`, rpc `is_staff` (+ `logout` if refused) | 0.9 to 1.7 s | 0 | redirect |
| **Dashboard** | **12.5 to 17.9 s** | 2 auth + **43 REST**, all sequential | 11.7 to 14.1 s | 2 to 71 ms | 55 KB |
| Spare parts list | 1.76 to 2.37 s | auth `user`, auth `user`, Spare_Parts, Category | 1.1 to 1.3 s | 2 to 72 ms | 32 KB |
| Sales list | 3.46 to 3.95 s | auth x2, Sale, Customer, Employee, Brand, Model, New_MotorBike, Payment, Online_Order, Sale_Item | 2.8 to 3.1 s | 2 to 4 ms | 31 KB |
| Sale create (form) | 2.92 to 2.96 s | auth x2, Brand, Model, New_MotorBike, Role, Employee, Category | 2.25 to 2.31 s | 2 ms | 28 KB |
| Purchase order list | 1.77 to 2.76 s | auth x2, PurchaseOrder, Supplier | 1.2 to 2.0 s | 2 to 86 ms | 30 KB |
| Purchase order view | 2.93 to 3.29 s | auth x2, PurchaseOrder, Supplier, PurchaseOrderItem, Spare_Parts, PO_NewMotorBike, Brand, Model | 2.3 to 2.5 s | 1 to 51 ms | 20 KB |
| Supplier portal login POST | 3.26 s | auth `token`, Supplier | 1.6 s | 0 | redirect |
| Supplier portal home | 3.81 s | auth `user`, rpc `current_supplier_id`, PurchaseOrder, PurchaseOrderItem, PO_NewMotorBike, Supplier_Product, Supplier_Model | 2.0 s | 19 ms | 7 KB |

Dashboard call order (identical on all 9 runs): `auth/user`, `auth/user`, then 20 table counts (Color,
Category, Brand, Model, Spare_Parts, Stock, Service, Role, Employee, Supplier, Compatibility,
PurchaseOrder, Customer, Customer_bike, New_MotorBike, Appointment, Sale, Payment, Online_Order,
Supplier_Application), 9 status counts (Online_Order x3, Supplier_Application, Appointment,
Leave_Request x2, Attendance x2), then Appointment, Sale, Appointment_Stock, Stock, Online_Order, Stock,
Spare_Parts, Brand, Payment, New_MotorBike, Appointment, PurchaseOrder, Supplier, Payment.

**The gap between "total" and "time in calls" is about 600 to 700 ms on every page**, even pages with
only 4 calls. Measured cause (section 3.2): building a new HTTP client.

### 2.3 Browser side

| Page | TTFB | DOMContentLoaded | Requests | Transferred (warm cache) | Render-blocking |
|---|---|---|---|---|---|
| Login (first visit, cold cache) | 91 ms | 1102 ms | 6 | 156 KB | 4 stylesheets |
| Dashboard | 12552 ms | 12782 ms | 10 | 75 KB (Chart.js, dashboard.js) | 4 |
| Sales list | 3821 ms | 3915 ms | 8 | 1 KB | 4 |
| Sale create | 2974 ms | 3088 ms | 9 | 28 KB | 4 |
| Spare parts list | 1803 ms | 1859 ms | 10 | 1 KB (2 product images 369 to 439 ms) | 4 |
| Purchase order view | 3302 ms | 3352 ms | 8 | 1 KB | 4 |

Every page loads 4 render-blocking stylesheets: Bootstrap 5.3.3 (jsDelivr), Font Awesome 6.5.0 full
`all.min.css` (cdnjs), Google Fonts Inter (5 weights) and `admin.css` (77 KB). On a cold cache the Google
Fonts CSS alone took 893 ms and the login page needed 2.2 s to load although the server answered in
35 ms. Once cached, assets add only 50 to 300 ms after TTFB: **the browser mostly waits for the server**.
Static files are served with `Cache-Control: no-cache`, so each one is revalidated on every page.

## 3. Causes, with evidence

### 3.1 The login decorator: 2 auth round trips on every page (confirmed)

`app/auth/decorators.py` calls `supabase.auth.set_session(...)` and then `supabase.auth.get_user(...)`.
In the installed gotrue 2.12.4, `set_session` itself calls `get_user` when the token is not expired
(`gotrue/_sync/gotrue_client.py`, line 704). So **every protected page calls `/auth/v1/user` twice**,
seen in every profile: 2 x 230 to 960 ms, typically **about 500 ms per page**.

### 3.2 A new HTTP client on every page: about 600 ms of CPU locally (confirmed)

After `set_session`, gotrue sends a `TOKEN_REFRESHED` event; `supabase/_sync/client.py`
(`_listen_to_auth_events`, line 290) then sets `self._postgrest = None`. The next query builds a new
PostgREST client with a new `httpx.Client` and a new TLS connection (profiler: `new_clients=1`, `new_conn`
1 to 4 on every page). Measured on this laptop:

| Operation | Median |
|---|---|
| `httpx.Client()` | **600 ms** |
| PostgREST client re-created after the auth event | 614 ms |
| `create_client()` (supplier portal, per request) | 752 ms |
| `ssl.create_default_context()` | 67 ms |

This matches the 600 to 700 ms gap on every page. The supplier portal builds a whole new Supabase client
per request by design (`new_anon_client()`, for session isolation), so it pays this twice
(`new_clients=2`). On Render (Linux) creating a client is usually much cheaper, but the free instance
has a small CPU share; this was not measured there. The old clients are never closed, so their
connections stay open until garbage collection.

### 3.3 Dashboard: 43 sequential queries (confirmed)

`_get_dashboard_counts()` runs 20 table counts in a loop plus 9 status counts, each its own round trip,
and `index()` then calls about 14 more helpers one after another. Nothing runs in parallel. At about
270 ms each that is **11.7 to 14.1 s of waiting**, 85 to 90 percent of the page time.
The 20 counts use `select('*', count='exact')` without `head=True`, so they also download every row of
every table just to read the count. All of these are independent of each other: they can run in
parallel, or be answered by one database function in one round trip.

### 3.4 N+1 and whole-table lookups (partly confirmed)

- Lists resolve names with one extra query per related table, not per row (no classic per-row N+1 was
  seen in the measured pages). Sales list: 9 sequential queries, purchase order view: 7, sale create: 6.
  These can mostly be replaced with PostgREST embedded selects (one call with joins).
- Queries inside loops exist (`execute()` inside `for`), mostly chunked `.in_()` lookups of 100 ids:
  `dashboard/routes.py` 69, 261, 278, 424; `appointment/routes.py` 196, 216, 1222, 1230;
  `payment/routes.py` 76, 174, 183, 201, 226; `online_order/routes.py` 334, 365;
  `attendance/routes.py` 152; `employee_leave/routes.py` 84; `supplier_application/routes.py` 143;
  `employee/routes.py` 541; `sale/routes.py` 451; `compatibility/routes.py` 337;
  `supplier_portal/routes.py` 773. With today's data volume these run once per page; they grow with
  data.

### 3.5 `select('*')` and no database pagination (confirmed, low impact today)

64 `select('*')` calls in `app/`. All 22 list modules load the whole table and paginate in Python
(`app/utils/pagination.py`). Measured REST calls take the same time as an empty health check, so today
the payload size is not the bottleneck. It becomes one as tables grow (sales, payments, appointments).

### 3.6 Missing indexes (evidence against, for now)

Only one explicit index exists in `database_codes/` (`Sale_Item_stock_idx`). Postgres does not index
foreign keys automatically. But the measured per-query database time is near zero (calls equal the
network round trip), so indexes would not change the page times today. Candidate SQL for later is in
section 4.3.

### 3.7 Network latency and location (confirmed, the multiplier for everything)

Each call costs about 240 ms from this laptop: the Supabase project is in **Ireland (eu-west-1)**, so
every call goes from Mauritius to Ireland and back. Render runs in Frankfurt, which is the nearest
Render region to Ireland (Render offers Oregon, Ohio, Virginia, Frankfurt and Singapore). A
Frankfurt to Dublin round trip is typically about 20 to 30 ms (estimate, not measured from Render), so
on Render each call should cost about a tenth of what it costs locally: the dashboard's 45 calls would
take roughly 1 to 1.5 s instead of 12 to 14 s, other pages about 0.1 to 0.3 s of calls. Render warm
`/healthz` takes 274 ms from Mauritius, so a user in Mauritius still pays about 250 ms per page to reach
Render. **Consequence: the Render site should already feel much faster than the local app**, and the
local app will always be slow while it talks to Ireland from Mauritius; the fixes in section 4 cut the
number of calls, which helps both.

### 3.8 Template cost (evidence against)

Rendering takes 1 to 86 ms (most pages 2 to 7 ms), HTML 7 to 55 KB. Not a cause.

### 3.9 Static assets (minor, confirmed)

4 render-blocking stylesheets from 3 external hosts plus Google Fonts; Font Awesome full set; Chart.js
from jsDelivr on the dashboard. `Cache-Control: no-cache` on Flask static files (revalidated each page).
Render already compresses with brotli. Costs 50 to 300 ms warm and about 1 to 2 s on a cold first visit.

### 3.10 Render free plan (confirmed)

- Sleep after 15 minutes idle: the measured wake-up was **32.9 s**.
- 2 sync gunicorn workers: one dashboard request holds a worker for its whole duration (12 s or more if
  Supabase is far), so two people opening the dashboard at once block every other request.
- Small shared CPU: client creation cost (3.2) is not measured there.

### 3.11 Side finding (not performance): calls that fail silently

In 4 of 9 dashboard runs one REST call ended with an exception after 5 to 11 ms (profiler status `None`,
for example `Supplier_Application`, `Spare_Parts`, `Appointment_Stock`). The dashboard catches it and
shows **0** for that tile. Most likely a reused keep-alive connection that the server had closed; the
cause was not confirmed. Worth a separate check because users see wrong counts.

Also outside this task: when an access token expires, `set_session` refreshes it but the new tokens are
never written back to the Flask session, so the next requests keep refreshing with an old refresh token.

## 4. Ranked fixes (not implemented)

Savings are per page view, from the local measurements (one call is about 250 ms here). "Render saving"
depends on the Supabase region (section 3.7).

### 4.1 Quick wins (under one hour each)

| Rank | Fix | Saving per page (local) | Effort | Risk | Type |
|---|---|---|---|---|---|
| 1 | Drop the second `get_user` in `login_required` (`set_session` already validates the token) | about 250 ms on every page | 0.25 h | Low | Code |
| 2 | Dashboard counts with `head=True` (or `count='exact'` with `.limit(1)`), so no rows are downloaded | bytes only today; grows with data | 0.25 h | Low | Code |
| 3 | Static files: `SEND_FILE_MAX_AGE_DEFAULT` (for example 1 day) plus a version query string on `admin.css` and the JS files | 8 revalidations per page, 50 to 200 ms | 0.5 h | Low | Setting |
| 4 | Google Fonts: load 3 weights instead of 5 and add `preconnect`, or use the system font | 0.5 to 0.9 s on a cold first visit | 0.5 h | Low (look changes slightly) | Code |
| 5 | Keep the free Render service warm before a demo (open `/healthz`), as documented | the 33 s wake-up | 0 h | None | Habit |

### 4.2 Medium

| Rank | Fix | Saving per page (local) | Effort | Risk | Type |
|---|---|---|---|---|---|
| 1 | **One database function for the dashboard counts** (29 counts in 1 call, SQL below) | **about 7 s** (29 calls to 1) | 2 h | Low | SQL + code |
| 2 | Run the remaining independent dashboard queries in parallel (a small thread pool on the same client, no session change inside) or move them into the same function | 3 to 3.5 s (14 calls to about 3 rounds) | 3 h | Medium (shared client) | Code |
| 3 | Stop re-creating the REST client: validate the session at most every few minutes (cache the result in the Flask session) and set the token with `supabase.postgrest.auth(token)` instead of `set_session` on other requests | about 600 ms CPU + 500 ms auth = **about 1.1 s on every page** | 3 h | Medium: a revoked login keeps working until the next check (a few minutes); audit triggers still see `auth.uid()` from the JWT | Code |
| 4 | Embedded selects (joins) for the sales list, sale create and purchase order view | Sales list 2 s, PO view 1.5 s, sale create 1 s | 2 to 4 h | Medium (same output must be kept; tests exist) | Code |
| 5 | Supplier portal: reuse one anon client per worker for building requests and only set the supplier token per request, or keep a per-session client cache | about 0.6 to 1.2 s per portal page | 3 h | Medium: the isolation rule of Task 35 must hold | Code |

Together, ranks 1 to 3 would bring the dashboard from about 13 to 17 s to about 2 to 3 s locally,
and every other page down by about 1.1 s locally.

### 4.3 Not worth it now

| Fix | Why not now |
|---|---|
| Indexes on foreign keys | Database time per call is near zero today. Do them when tables grow (SQL below). |
| Database pagination for every list | Payload is not the bottleneck yet; it changes many modules. |
| Self-hosting Bootstrap / Font Awesome | Cached after the first visit; 50 to 300 ms at most. |
| Template optimisation | 2 to 86 ms per page. |
| More gunicorn workers on the free plan | 512 MB RAM; fixing the round trips helps more. |

### 4.4 SQL (for you to run; nothing was run)

Dashboard counts in one call (same filters as `_get_dashboard_counts`; runs with the caller's rights, so
RLS still applies). Today's date uses the Mauritius time zone like the app.

```sql
CREATE OR REPLACE FUNCTION public.dashboard_counts()
RETURNS jsonb
LANGUAGE sql
STABLE
SECURITY INVOKER
SET search_path = public
AS $$
  WITH today AS (SELECT (now() AT TIME ZONE 'Indian/Mauritius')::date AS d)
  SELECT jsonb_build_object(
    'color',                (SELECT count(*) FROM "Color"),
    'category',             (SELECT count(*) FROM "Category"),
    'brand',                (SELECT count(*) FROM "Brand"),
    'model',                (SELECT count(*) FROM "Model"),
    'spare_parts',          (SELECT count(*) FROM "Spare_Parts"),
    'stock',                (SELECT count(*) FROM "Stock"),
    'service',              (SELECT count(*) FROM "Service"),
    'role',                 (SELECT count(*) FROM "Role"),
    'employee',             (SELECT count(*) FROM "Employee"),
    'supplier',             (SELECT count(*) FROM "Supplier"),
    'compatibility',        (SELECT count(*) FROM "Compatibility"),
    'purchase_order',       (SELECT count(*) FROM "PurchaseOrder"),
    'customer',             (SELECT count(*) FROM "Customer"),
    'customer_bike',        (SELECT count(*) FROM "Customer_bike"),
    'new_motorbike',        (SELECT count(*) FROM "New_MotorBike"),
    'appointment',          (SELECT count(*) FROM "Appointment"),
    'sale',                 (SELECT count(*) FROM "Sale"),
    'payment',              (SELECT count(*) FROM "Payment"),
    'online_order',         (SELECT count(*) FROM "Online_Order"),
    'supplier_application', (SELECT count(*) FROM "Supplier_Application"),
    'online_order_to_process', (SELECT count(*) FROM "Online_Order"
                                WHERE "OrderType" = 'Parts' AND "Status" = 'Paid'),
    'online_order_reserved',   (SELECT count(*) FROM "Online_Order"
                                WHERE "OrderType" = 'Reservation' AND "Status" = 'Paid'),
    'online_order_overdue',    (SELECT count(*) FROM "Online_Order", today
                                WHERE "OrderType" = 'Reservation' AND "Status" = 'Paid'
                                  AND "ReservedUntil" < today.d),
    'supplier_application_pending', (SELECT count(*) FROM "Supplier_Application"
                                     WHERE "Status" = 'Pending'),
    'appointment_to_confirm',  (SELECT count(*) FROM "Appointment"
                                WHERE "Status" = 'Pending' AND "Employee_EmployeeID" IS NULL),
    'employee_leave',          (SELECT count(*) FROM "Leave_Request"),
    'employee_on_leave_today', (SELECT count(DISTINCT "Employee_EmployeeID") FROM "Leave_Request", today
                                WHERE "Status" IN ('Applied', 'Approved')
                                  AND "StartDate" <= today.d AND "EndDate" >= today.d),
    'attendance',              (SELECT count(*) FROM "Attendance"),
    'attendance_open',         (SELECT count(*) FROM "Attendance" WHERE "ClockOut" IS NULL)
  );
$$;

GRANT EXECUTE ON FUNCTION public.dashboard_counts() TO authenticated;
```

Candidate indexes for later (foreign keys used in `.eq()` and `.in_()` filters; check first in the
Supabase table editor that an index or unique constraint does not already start with the column):

```sql
CREATE INDEX IF NOT EXISTS "PurchaseOrder_supplier_idx"     ON public."PurchaseOrder" ("Supplier_SupplierID");
CREATE INDEX IF NOT EXISTS "PurchaseOrderItem_po_idx"       ON public."PurchaseOrderItem" ("PurchaseOrder_ID");
CREATE INDEX IF NOT EXISTS "PO_NewMotorBike_po_idx"         ON public."PO_NewMotorBike" ("PurchaseOrder_ID");
CREATE INDEX IF NOT EXISTS "Supplier_Product_supplier_idx"  ON public."Supplier_Product" ("Supplier_SupplierID");
CREATE INDEX IF NOT EXISTS "Supplier_Model_supplier_idx"    ON public."Supplier_Model" ("Supplier_SupplierID");
CREATE INDEX IF NOT EXISTS "Appointment_Stock_appt_idx"     ON public."Appointment_Stock" ("Appointment_AppointmentID");
CREATE INDEX IF NOT EXISTS "appointment_service_appt_idx"   ON public."appointment_service" ("Appointment_AppointmentID");
CREATE INDEX IF NOT EXISTS "Payment_sale_idx"               ON public."Payment" ("Sale_SaleID");
CREATE INDEX IF NOT EXISTS "Payment_appt_idx"               ON public."Payment" ("Appointment_AppointmentID");
CREATE INDEX IF NOT EXISTS "Sale_customer_idx"              ON public."Sale" ("Customer_CustomerID");
CREATE INDEX IF NOT EXISTS "Sale_Item_sale_idx"             ON public."Sale_Item" ("Sale_SaleID");
```

## 5. Decisions for you

1. **Regions: no change needed.** Supabase is in Ireland (eu-west-1) and Render in Frankfurt, the
   nearest Render region. Moving Supabase is not worth it.
2. **Session check cache (4.2 rank 3):** how long a revoked or deleted staff login may keep working
   (suggested: 5 minutes).
3. **Which fixes to do** in the follow-up task. Suggested order: 4.1 rank 1, 4.2 ranks 1 and 3, then
   4.2 rank 4.
4. **The profiling helper:** keep it (off by default) for re-measuring after the fixes, or drop its
   commit.

## Outcome (Task 64)

Branch `feature-admin-performance`. Done: fix 1 (dashboard counts in one RPC, with a fallback),
fix 2 (login checked at most every `AUTH_RECHECK_SECONDS`, default 300, and no HTTP client rebuild),
fix 3 (dashboard reads in a pool of at most 6 threads), fix 5 (one `get_user`, no `set_session`) and
the correctness fix (a failed count shows "-" and "unavailable", never 0). Not done: fix 4 (joins on
the sales list, PO view and sale create), anything from Task 63, any region change.

### Before and after

Same laptop in Mauritius, same signed-in staff user, same data, local Flask server with the
profiling helper (not committed). "Before" is `main` at `d518d39`; "after" is this branch, with the
`dashboard_counts()` SQL **not yet run**, so the dashboard still uses the separate count queries
(the fallback).

| Page | Supabase calls before | Supabase calls after | Total time before | Total time after |
|---|---|---|---|---|
| Dashboard `/dashboard/` | 45 (2 auth + 43 REST) | 43 REST, 0 auth (1 auth every 5 min) | 12.3 to 16.3 s | 7.2 to 8.4 s |
| Sales list `/sales/` | 11 (2 auth + 9 REST) | 9 REST | 3.68 to 3.77 s | 2.35 to 2.37 s |
| PO view `/purchase-order/view/47` | 9 (2 auth + 7 REST) | 7 REST | 3.03 to 3.47 s | 1.76 to 2.09 s |

Per page, every page except the dashboard got about 1.3 s faster: two auth round trips (about
0.5 s) and the rebuilt PostgREST HTTP client (about 0.6 to 0.8 s) are gone. When the 5 minute
check is due, that one request pays one `get_user` call (about 0.25 s).

The dashboard gain is smaller than the estimate so far, and the reason is clear from the timings:
the 29 count queries still run one after the other inside one worker, about 7 s on their own, and
the other nine reads finish in parallel well before them. That worker is the whole page time.
Once `docs/Task64_SQL_dashboard_counts.sql` is run, those 29 calls become one RPC (about 0.3 s),
so the dashboard should drop to the slowest remaining read, expected about 1 to 2 s locally. That
last number is an estimate: it could not be measured here because SQL is only run by the user.

### Behaviour changes made on purpose

- A revoked, banned or deleted staff login keeps working for at most `AUTH_RECHECK_SECONDS`
  (default 300) after its last check: the interval Task 64 asked for and section 5 suggested. Row level security still
  applies on every query (each request sends its own token), an expired token is always re-checked
  at once, and `AUTH_RECHECK_SECONDS=0` restores a check on every page.
- Logout now revokes the session's own token with `auth.admin.sign_out(token)` instead of
  `auth.sign_out()`, because the shared client no longer holds a per-request Supabase session.
- A failed count shows "-" with "unavailable" instead of 0, on the module tiles and on the
  Bikes available and Low-stock KPI cards. Each failure is logged once with the tile key and the
  error type only.

### Tests

New suite `tests/test_admin_performance.py` and mutation script `tests/admin_performance_mutate.py`
(every mutation caught). All earlier suites still pass.
