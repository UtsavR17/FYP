# Task 62: Why every page of the Admin Panel feels slow

Analysis only. No application behaviour was changed, no SQL was run and nothing was pushed.

## 0. How this was measured

| Source | What it gives | When |
|---|---|---|
| Live profile of the local app (`APP_PROFILE=1` timing helper, signed in, laptop in Mauritius, real Supabase project) | Total server time, every Supabase call in order with its time, template render time, HTML size, new HTTP clients and connections per request | 2026-12-20, 15:04 to 15:10 |
| The test fake (`tests/harness.py`, in memory, no network) | Exact number and order of Supabase queries for pages the live run did not open (sale create, purchase order view and others) | 2026-12-20 |
| Network probes from the laptop | DNS, TCP, TLS and warm request time to Supabase; Render `/healthz` | 2026-12-20 |
| `curl` and the Flask test client | Size and time of every CDN asset, cache and compression headers of static files | 2026-12-20 |
| Reading the code and `venv/Lib/site-packages` (supabase-py 2.10.0, gotrue) | Why the calls happen | 2026-12-20 |

**Not measured, and why:**
- Signed-in pages on Render: this needs a staff login, and Claude does not type passwords into a login form. The only Render number is the public `/healthz`.
- Browser load time per page (waterfall): same reason. Asset sizes and download times were measured with `curl` instead.
- The Supabase project region: not visible from here. See section 2.7.
- Live timing of the sale create form and the purchase order view: their query counts come from the fake. Their times below are estimated from the measured cost per call.

## 1. Measurements (Part 1)

### 1.1 Cost of one Supabase round trip from the laptop

| Probe | Result |
|---|---|
| DNS | 19 ms |
| TCP connect to the Cloudflare edge (served from MRU, Mauritius) | median 15 ms |
| TLS handshake | median 83 ms |
| `GET /auth/v1/health`, new connection | 583 ms |
| `GET /auth/v1/health`, warm connection | median 241 ms (min 231) |
| Small REST select, warm connection | median 248 ms (min 244) |
| Supabase calls inside real page requests (all 75 calls below) | 240 to 440 ms, typical 250 to 300 ms |

The edge is in Mauritius (15 ms), but every request still travels from the edge to the Supabase origin and back: about **230 ms per round trip** before the database does any work. Database work itself is small: the same tiny select costs the same as an auth health check.

### 1.2 Pages, live (signed in, local app)

| Page | Total server time | Supabase calls (auth + REST + RPC) | Time in Supabase calls | Render time | HTML |
|---|---|---|---|---|---|
| `POST /auth/login` (staff) | 1,522 to 3,544 ms | 2 (token 992 ms, `rpc/is_staff` 417 ms) | 1,410 to 1,706 ms | under 1 ms | redirect |
| `GET /dashboard/` (9 loads) | **13,541 to 17,893 ms, median 16,424 ms** | **45** (2 auth + 43 REST) | 12,410 ms (first load) | 2 to 71 ms | 56.7 KB |
| `GET /spare-parts/` | 2,366 ms | 4 (2 auth + 2 REST) | 1,322 ms | 72 ms (first render) | 33.0 KB |
| `GET /sales/` | 3,949 ms | 11 (2 auth + 9 REST) | 3,081 ms | 4 ms | 31.9 KB |
| `POST /supplier-portal/login` | 3,256 ms | 2 (token 1,219 ms, Supplier 374 ms) | 1,593 ms | 0 ms | redirect |
| `GET /supplier-portal/` (home) | 3,814 ms | 7 (1 auth + 1 RPC + 5 REST) | 1,985 ms | 19 ms | 7.2 KB |
| `GET /auth/logout` | 413 ms | 1 | 408 ms | 0 ms | redirect |
| `GET /auth/login` (form only) | 1 to 35 ms | 0 | 0 | under 8 ms | 2.8 KB |

Every call ran one after the other: no two calls overlapped in any request.

**Call order, sales list** (each line is one round trip, in order):
`auth/v1/user` 308, `auth/v1/user` 252, Sale 286, Customer 262, Employee 257, Brand 264, Model 287, New_MotorBike 282, Payment 281, Online_Order 351, Sale_Item 250 (ms).

**Call order, dashboard** (ms): `auth/v1/user` 266, `auth/v1/user` 255, then 20 whole-table counts (Color 333, Category 274, Brand 285, Model 295, Spare_Parts 303, Stock 323, Service 321, Role 325, Employee 298, Supplier 305, Compatibility 259, PurchaseOrder 389, Customer 259, Customer_bike 252, New_MotorBike 253, Appointment 251, Sale 252, Payment 263, Online_Order 292, Supplier_Application 271), then 23 more: Online_Order x3 (pending counts), Supplier_Application, Appointment, Leave_Request x2, Attendance x2, Appointment (summary), Sale (chart), Appointment_Stock, Stock, Online_Order (chart), Stock (low stock), Spare_Parts, Brand, Payment (month total), New_MotorBike (available), Appointment (upcoming), PurchaseOrder (open), Supplier, Payment (recent).

**Call order, supplier portal home:** `auth/v1/user` 287, `rpc/current_supplier_id` 295, PurchaseOrder 292, PurchaseOrderItem 282, PO_NewMotorBike 284, Supplier_Product 296, Supplier_Model 249.

### 1.3 Time not spent in Supabase calls

| Page | Total | In calls | Render | Left over |
|---|---|---|---|---|
| Dashboard | 13,541 ms | 12,410 ms | 71 ms | 1,060 ms |
| Spare parts list | 2,366 ms | 1,322 ms | 72 ms | 972 ms |
| Sales list | 3,949 ms | 3,081 ms | 4 ms | 864 ms |
| Supplier portal home | 3,814 ms | 1,985 ms | 19 ms | 1,810 ms |

The profile recorded 1 or 2 new HTTP clients and 1 or 2 new TCP/TLS connections (46 to 208 ms to connect) on every signed-in request. Building one new Supabase REST client on this laptop was then timed on its own: **median 602 ms** (it creates a new httpx client and loads the TLS certificate store). Client rebuild plus new connections explains most of the 0.9 to 1.8 s left over (section 2.2).

### 1.4 Pages the live run did not open (query counts from the fake)

The fake gives the same counts as the live run where both exist (dashboard 41 to 43 REST queries, sales list 8 to 9), so these are reliable.

| Page | REST queries (plus 2 auth calls) | Estimated time from Mauritius (270 ms per call plus about 0.9 s client rebuild) |
|---|---|---|
| Sale create form | 6: Brand, Model, New_MotorBike, Role, Employee, Category | about 3.1 s |
| Purchase order view | 7: PurchaseOrder, Supplier, PurchaseOrderItem, Spare_Parts, PO_NewMotorBike, Brand, Model | about 3.3 s |
| Purchase order list | 2 | about 2.0 s |
| Payments list | 6 | about 3.1 s |
| Appointments list | 6 | about 3.1 s |

### 1.5 Browser assets (every Admin page uses `layout/base.html`)

| Asset | Where | Size on the wire | Download from the laptop | Blocks first paint |
|---|---|---|---|---|
| bootstrap.min.css 5.3.3 | jsDelivr | 22.7 KB | 380 ms | Yes (in head) |
| font-awesome all.min.css 6.5.0 | cdnjs | 18.9 KB | 448 ms | Yes (in head) |
| Google Fonts css2 (Inter, 5 weights) | fonts.googleapis.com | 1.1 KB, then font files | 782 ms | Yes (in head) |
| admin.css | own server | 78.7 KB (12.0 KB if gzipped) | local | Yes (in head) |
| fa-solid-900.woff2 | cdnjs | 156.5 KB | 72 ms | Icons only |
| bootstrap.bundle.min.js | jsDelivr | 21.2 KB | 77 ms | No (end of body) |
| admin.js | own server | 15.4 KB (3.9 KB gzipped) | local | No (end of body) |
| chart.umd.min.js 4.4.1 (dashboard only) | jsDelivr | 60.2 KB | 68 ms | No (end of page) |
| dashboard.js / sale_form.js | own server | 15.5 KB / 27.8 KB | local | No |

About 8 requests and 330 KB per page (9 requests and 390 KB on the dashboard) on the first visit. CDN files are cached by the browser for a long time, so later clicks reuse them. The app's own static files are sent with `Cache-Control: no-cache`, so the browser asks again on every page (an ETag answer, normally a 304). Locally Flask sends them uncompressed; on Render they arrive compressed (`Content-Encoding: br` from Render's edge).

### 1.6 Render

`GET https://bike-world-admin.onrender.com/healthz` from the laptop: 384 to 436 ms (no Supabase call, service awake). Render is in Frankfurt (`render.yaml`), so every page from Mauritius pays about 0.4 s on top of its server time. Signed-in pages on Render were not measured (section 0).

## 2. Causes (Part 2)

### 2.1 The login decorator: 2 auth round trips on every page (evidence: for)

`app/auth/decorators.py`, `login_required`, runs on every protected route:
1. `supabase.auth.set_session(access_token, refresh_token)`. In gotrue (`gotrue_client.py`, `set_session`, line 704) this already calls `self.get_user(access_token)`: one `GET /auth/v1/user`.
2. `supabase.auth.get_user(access_token)`: a second, identical `GET /auth/v1/user`.

The live profile shows both calls at the start of every signed-in page: **2 round trips, about 520 ms per page**, about 260 ms of it repeated work. It does not call `is_staff` per request: that RPC runs only at login (417 ms). The supplier portal check makes 1 auth call and 1 RPC (`current_supplier_id`).

### 2.2 Restoring the session rebuilds the Supabase client on every request (evidence: for)

The app has one shared client per process (`app/supabase_client.py`). `set_session` saves the session and fires the `SIGNED_IN` event. supabase-py listens for it (`supabase/_sync/client.py`, `_listen_to_auth_events`, line 290) and throws away its REST, storage and functions clients. The next query builds a new REST client (new httpx client, TLS certificate store loaded again: 602 ms on this laptop) and opens a new TLS connection (46 to 208 ms measured). So the connection pool never survives from one request to the next. This is the 0.9 to 1.8 s "left over" in section 1.3. On Render's Linux CPU the rebuild is likely cheaper, but it was not measured there. `set_session` also starts a new token auto-refresh timer thread on every request (gotrue `_start_auto_refresh_token`): small, but never needed in a server.

Setting the session on a shared client is safe only because gunicorn runs sync workers (one request at a time per process), as `render.yaml` says.

### 2.3 Dashboard: 43 sequential queries (evidence: for, the largest single cause)

`app/dashboard/routes.py`:
- `_get_dashboard_counts` (line 36) loops over 20 tables with `select('*', count='exact')`: it downloads every row of every table just to read the count, one table after the other. 20 round trips, about 5.8 s.
- Then 23 more independent queries for pending counts, leave, attendance, chart series, low stock, upcoming appointments, open purchase orders and recent payments, also one after the other: about 6.6 s.
- None depend on each other except the name lookups, which already batch with `in_()` (`_lookup`, line 268).
- Template render is 2 to 71 ms and the HTML 57 KB: not a cause.

They could run in parallel (a thread pool over the shared REST client within one request), or most of them could become one database function.

### 2.4 N+1 patterns (evidence: against, for the pages measured)

A scan of `app/` for `.execute()` inside loops found 20 places. On read pages they are all batched: chunked `in_()` lookups (`_lookup`, `_customer_lookup`, `_rows_in`, `_appointment_totals`) or `.range()` paging (`_fetch_all`). There is no "one query per row" on the pages measured. The per-row loops are on write paths only (`compatibility.create`, `_deduct_stock_for_appointment`, `ship_motorbikes`). The real pattern is "one query per related table, in sequence": the sales list makes 9, the purchase order view 7.

### 2.5 select `*` and no pagination in the database (evidence: for, but small today)

19 route files use `select('*')`. `app/utils/pagination.py` slices a list in Python after the whole table is fetched ("For large datasets in future phases, consider switching to ... .range"). With demo-sized tables each call still costs about 250 to 300 ms, the same as a tiny select. So today the cost is the number of round trips, not the payload. It will grow with real data, and the dashboard counts already fetch whole tables for nothing.

### 2.6 Missing indexes (evidence: against, for now)

The schema files define almost no indexes of their own beyond primary keys and unique constraints. One example is `Sale_Item_stock_idx`; `Sale_Item (Sale_SaleID, ...)` is covered by its unique constraint. Postgres does not index foreign key columns by itself. But with demo data, a query that uses no index costs the same as one that does: the measured 250 ms is network. Indexes are worth adding before the data grows, not to fix today's slowness. Candidate SQL is in section 3.3: do not run it as part of the speed fix.

### 2.7 Network latency (evidence: for, the root multiplier)

From the laptop, one round trip costs about 230 to 300 ms; every page makes 4 to 45 of them in sequence. The Cloudflare edge answers from Mauritius in 15 ms, so most of that time is the path from the edge to the Supabase project's region. The region is not visible from here. Frankfurt or another European region would fit the measured time, but this is a guess. If Render (Frankfurt) is in the same region as Supabase, each call from Render costs a few ms instead of 250 ms, and the dashboard would fall from about 13 s to about 1 to 2 s there with no code change. If they are far apart, Render is slow for the same reason as the laptop.

### 2.8 Template cost (evidence: against)

Render times are 0.3 to 72 ms. The largest number was the first render of a template (Jinja compiles and caches it); later renders of the dashboard took 2 to 6 ms. The largest HTML is the dashboard at 57 KB. Not a cause.

### 2.9 Static assets (evidence: for, minor and first visit only)

Three render-blocking CSS files from three CDNs plus Google Fonts take 0.4 to 0.8 s on a first visit from Mauritius, and the browser caches them afterwards. Own static files: `no-cache` (one revalidation request each per page), and no gzip when running locally (admin.css is 79 KB instead of 12 KB). Render's edge compresses them. Next to 2 to 17 s of server time this is small.

### 2.10 Render free plan (evidence: for, partly measured)

- A sleeping service takes 30 to 60 s to wake after 15 minutes idle. This is documented in README; it was not triggered here.
- Shared CPU: the 602 ms client rebuild is CPU bound, so it is likely to cost something there too. Not measured on Render.
- Two sync workers: a dashboard request holds one worker for its whole duration (13 to 18 s from Mauritius). Two people loading it at the same time leave no worker for anyone else, and further clicks wait in the queue.

## 3. Ranked fixes (Part 3)

Savings are per page load from the laptop in Mauritius, using the measured cost of 260 ms per round trip and 0.6 to 0.9 s per client rebuild. On Render the round-trip savings shrink if Supabase is in the same region.

### 3.1 Quick wins (under one hour)

| Rank | Fix | Saving per page | Effort | Risk | Kind |
|---|---|---|---|---|---|
| 1 | Drop the second `get_user` in `login_required`: `set_session` already validates the token with the same call and raises on an invalid one | about 260 ms on every signed-in page | 1 h | Low to medium: today an expired access token is refreshed by `set_session` and then rejected by the second call, so the user is sent to login. Without the second call, either keep that redirect when `set_session` had to refresh, or save the refreshed tokens in the Flask session. Add a test for an expired token | Code |
| 2 | Dashboard counts: use `count='exact'` with `head=True` (or `.limit(0)`) instead of downloading every row | Payload only today (ms), grows with data; round trips unchanged | 0.5 h | Low | Code |
| 3 | Own static files: set `SEND_FILE_MAX_AGE_DEFAULT` (for example 1 day) | About 3 revalidation requests per page (about 0.4 s each to Render from Mauritius, partly parallel) | 0.5 h | Low: a changed CSS file can stay cached until the max age passes, unless a version query is added to the URL | Setting |
| 4 | Add `<link rel="preconnect">` for the three CDN hosts and fonts.gstatic.com | About 0.1 to 0.3 s, first visit only | 0.25 h | Very low | Template |

### 3.2 Medium

| Rank | Fix | Saving per page | Effort | Risk | Kind |
|---|---|---|---|---|---|
| 5 | Stop the per-request client rebuild. Instead of `set_session` on the shared client, set the user's JWT on the REST client for this request (`supabase.postgrest.auth(access_token)`, and the same for storage where uploads need it). Validate the token with one `get_user`. | 0.6 to 1.8 s on every signed-in page locally (client rebuild plus new TLS connection); also removes the timer thread | 2 to 3 h | Medium: audit triggers rely on `auth.uid()`, so every write path (including storage uploads) must still carry the user's JWT; cover with tests | Code |
| 6 | Run the dashboard's independent queries in parallel (thread pool of about 8 over the same request's client) | 43 sequential calls become about 6 waves: about 12.4 s down to about 2 s | 3 h | Medium: errors must stay per widget as now; keep sync gunicorn workers | Code |
| 7 | One database function for the 20 dashboard counts (`dashboard_counts()`, SQL below), called once | 20 calls become 1: about 5.2 s saved (about 5.5 s down to about 0.3 s); combines with fix 6 | 2 h plus SQL | Low to medium: must keep RLS (SECURITY INVOKER) | SQL plus code |
| 8 | Cache the staff check in the Flask session for a few minutes (store when the token was last checked; skip `get_user` until then, still refresh when the JWT `exp` has passed) | 260 ms more per page (with fix 1, auth goes from 2 round trips to 0 on most clicks) | 2 h | Medium: a disabled or deleted staff account keeps access until the cache expires (for example 5 minutes) | Code |
| 9 | List and view pages: fetch related names in parallel, or in one call with PostgREST embedding (`select('*, Customer(FirstName, LastName), ...')`) | Sales list 9 calls to 1 to 2: about 2 s; purchase order view 7 to 1 to 2: about 1.5 s; sale create form 6 to 1 wave: about 1.3 s | 1 to 2 h per page | Medium: embedding depends on foreign keys being declared; same RLS | Code |
| 10 | Confirm the Supabase region and keep Render in the same one (already Frankfurt) | On Render: each call drops from tens or hundreds of ms to a few ms | 0.25 h to check (Supabase Dashboard, Project Settings, General); a new Render service if it does not match, because the region cannot be changed | None | Setting |

SQL for fix 7 (for you to run in a later task; nothing was run):

```sql
CREATE OR REPLACE FUNCTION public.dashboard_counts()
RETURNS jsonb
LANGUAGE sql
STABLE
SECURITY INVOKER
SET search_path = public
AS $$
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
    'supplier_application', (SELECT count(*) FROM "Supplier_Application")
  );
$$;

GRANT EXECUTE ON FUNCTION public.dashboard_counts() TO authenticated;
```

### 3.3 Not worth it now

| Fix | Why not now |
|---|---|
| Indexes | Today each query costs about the same with or without them (network bound). Worth adding before real data grows. Candidates are below; check each column name and that no index exists yet (`\d "Table"`) before running. |
| Database-level pagination (`.range()` in list pages) | Tables are small; the saving is payload, not round trips. Do it when a list passes a few hundred rows. |
| Self-hosting Bootstrap, Font Awesome and fonts | First visit only (about 0.4 to 0.8 s); browsers cache CDN files. Preconnect (fix 4) gets part of it for 15 minutes of work. |
| Gzip in Flask | Render's edge already compresses; it only matters locally, where the files come from the same laptop. |
| Template changes | Render time is 2 to 72 ms. |
| Paid Render plan or more workers | Helps the 30 to 60 s wake-up and concurrent users, not the per-click time. Decide after fixes 1, 5 and 6. A keep-awake ping on `/healthz` before a demo is free. |

Candidate indexes (optional, later):

```sql
CREATE INDEX IF NOT EXISTS "PurchaseOrderItem_po_idx"          ON public."PurchaseOrderItem" ("PurchaseOrder_ID");
CREATE INDEX IF NOT EXISTS "PO_NewMotorBike_po_idx"            ON public."PO_NewMotorBike" ("PurchaseOrder_ID");
CREATE INDEX IF NOT EXISTS "PurchaseOrder_supplier_idx"        ON public."PurchaseOrder" ("Supplier_SupplierID");
CREATE INDEX IF NOT EXISTS "Payment_sale_idx"                  ON public."Payment" ("Sale_SaleID");
CREATE INDEX IF NOT EXISTS "Payment_appointment_idx"           ON public."Payment" ("Appointment_AppointmentID");
CREATE INDEX IF NOT EXISTS "Appointment_Stock_appointment_idx" ON public."Appointment_Stock" ("Appointment_AppointmentID");
CREATE INDEX IF NOT EXISTS "Appointment_bike_idx"              ON public."Appointment" ("Customer_bike_BikeID");
CREATE INDEX IF NOT EXISTS "Online_Order_status_type_idx"      ON public."Online_Order" ("Status", "OrderType");
```

## 4. Expected result if fixes 1, 5, 6 and 7 are done (laptop, Mauritius)

| Page | Now | After (estimate) |
|---|---|---|
| Dashboard | 13.5 to 17.9 s | about 1.5 to 2.5 s |
| Sales list | 3.9 s | about 2.5 s (about 0.8 s with fix 9) |
| Spare parts list | 2.4 s | about 0.8 s |
| Sale create form | about 3.1 s (estimated) | about 1.9 s (about 0.6 s with fix 9) |

## 5. Decisions for you

1. Which fixes to do, and in which task.
2. The Supabase project region (Supabase Dashboard, Project Settings, General), to confirm Render Frankfurt is next to it.
3. For fix 8: how long a cached staff check may last (a removed staff member keeps access that long).
4. Whether to run the dashboard function SQL (fix 7) and, later, the indexes.
5. A signed-in run on Render: if you sign in yourself in the browser pane, the same profile can be taken on Render to confirm section 2.7.
