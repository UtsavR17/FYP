# Task 63: Automatic order processing and delivery by a driver (analysis and design)

Analysis and design only. Nothing was implemented, no SQL was run, no Supabase change was made.
Written 2026-12-20 from the Admin Panel (this repo, `main` at 47f5954), the shop repo
(`C:\dev\motorbike-client`, `main` at e447712), the SQL files in `database_codes/` and in Downloads
(`Employee_Portal.sql`, `Task54_SQL_Phase2_and_4.sql`), the vault note `DATABASE_SCHEMA.md`, and one
read-only metadata call to the Supabase connector (list of extensions, same project as `.env`).

All SQL below is a **proposal for you to review and run yourself**. Column and constraint names that
are not in a project file are marked "verify first".

---

## Part 1: how it works today

### 1.1 Statuses and transitions of `Online_Order`

Statuses (column `Status`): `Pending Payment`, `Paid`, `Processing`, `Ready for Pickup`,
`Out for Delivery`, `Completed`, `Cancelled`. Constants in
`app/modules/online_order/routes.py` lines 30 to 36.

| From | To | Who | How | Stock | Payment | Audit |
|---|---|---|---|---|---|---|
| (new) | Pending Payment | Customer (shop) | `create_online_order(...)` or `create_bike_reservation(...)` | checked, not taken | none | `Created_By` = customer email |
| Pending Payment | Paid | Stripe webhook (shop, service role) | `finalize_online_order(p_order_id, p_session_id, p_payment_intent)`, idempotent (`paid` / `already_paid` / `refund_required`) | decremented here | `Payment` row inserted; reservations also get a Sale and a Deposit payment | `Updated_By` = `system` (no `auth.uid()`) |
| Pending Payment | Cancelled | Webhook | `expire_online_order(...)` (session expired or failed) | none | none | `system` |
| Pending Payment | Cancelled | Customer | `cancel_my_pending_order(p_order_id)` | none | none | customer |
| Pending Payment | Cancelled | Staff | Admin Panel `cancel()` (`routes.py` 674): conditional `UPDATE ... WHERE Status = current` | none | none | staff email |
| Paid | Processing | Staff | Admin Panel `change_status()` (`routes.py` 622), button "Start Processing" | none | none | staff email |
| Processing | Ready for Pickup | Staff | same, only when `FulfilmentMethod = 'Pickup'` (`FULFILMENT_FOR_TARGET`) | none | none | staff |
| Processing | Out for Delivery | Staff | same, only when `FulfilmentMethod = 'Delivery'` | none | none | staff |
| Ready for Pickup / Out for Delivery | Completed | Staff | same, "Mark Completed" | none | none | staff |
| Paid / Processing | Cancelled | Staff | `cancel_paid_online_order(p_order_id)` | **restored** | refund done by hand in the Stripe Dashboard; the shop's `charge.refunded` webhook then records `RefundedAmount` and `RefundedAt` | staff |
| Reservation: Paid | Completed | Staff | `change_status()` with `RESERVATION_TRANSITIONS`, only when the sale balance is 0 | none | none | staff |
| Reservation: Paid | Cancelled | Staff | `cancel_bike_reservation(p_order_id)`: deletes the deposit payment and the sale, frees the bike | n/a | refund by hand | staff |

Rules in Python (`TRANSITIONS`, `RESERVATION_TRANSITIONS`, `CANCEL_WITH_RPC` in `routes.py` 50 to 75).
Every status change is a conditional update on the expected status, so a stale page cannot overwrite a
newer status (`ORDER_CHANGED_MSG`). `Out for Delivery` and `Ready for Pickup` cannot be cancelled.

**Audit:** the shared `set_audit_fields()` trigger (`database_codes/audit_triggers.sql`) fills
`Date_Updated` and `Updated_By` (the caller's email, or `system` without a login). There is **no status
history table**: only the last change is visible.

**Refunds:** `charge.refunded` (shop, `src/lib/stripe/webhook-router.ts` line 268) only records the
refunded amount; it never changes the status.

### 1.2 Delivery, pickup and reservations

- `OrderType`: `Parts` (has `Online_Order_Item` rows) or `Reservation` (no items, 10 percent deposit,
  always `FulfilmentMethod = 'Pickup'`, `ReservedUntil` = payment date + 7).
- `FulfilmentMethod`: `Delivery` or `Pickup`. Delivery orders carry `DeliveryStreet`, `DeliveryTown`,
  `DeliveryPostCode`, `DeliveryPhone` (null for pickup) and `EstimatedDate` (3 working days; pickup next
  working day).
- Pickup parts: Paid, Processing, Ready for Pickup, Completed. Reservations: Paid (shown "Reserved"),
  Completed ("Collected"). **Only `OrderType = 'Parts' AND FulfilmentMethod = 'Delivery'` is in scope.**

### 1.3 Employees and the Employee Portal

- `Employee` (`EmployeeID`, `FirstName`, `LastName`, `Phone`, `Email`, `Role_Role_ID`, `SupervisorID`,
  `AuthUserID`) and `Role` (`Role_ID`, `Role_Name`, `HourlyRate`, `CanTakeAppointments`).
- Portal (`app/modules/employee_portal/`): login with the employee's own Supabase account, an own anon
  client per request (`decorators.py`), never the service key. Pages: dashboard, attendance (clock in
  and out), pay, leave, jobs (take and release appointments), password.
- Database side (`Employee_Portal.sql`): `current_employee_id()`, `mu_today()`, views `my_employee_profile`,
  `my_attendance`, `my_pay_summary`, `my_leave_requests`, `my_jobs`, `available_appointments`; RPCs
  `clock_in`, `clock_out`, `apply_for_leave`, `cancel_my_leave`, `claim_appointment`, `release_appointment`.
- **No driver role or flag exists.** `CanTakeAppointments` is the model to copy: a role flag checked in
  SECURITY DEFINER functions that act only for `current_employee_id()`. A "My deliveries" page fits the
  existing pattern exactly (view plus RPC, like `my_jobs` plus `claim_appointment`).

### 1.4 How the shop reads an order

- `my_orders` (20 columns, `Task54_SQL_Phase2_and_4.sql`): `order_id`, `order_date`, `status`,
  `fulfilment`, `delivery_street`, `delivery_town`, `delivery_post_code`, `delivery_phone`,
  `estimated_date`, `total`, `paid_at`, `order_type`, `reserved_until`, `bike_description`,
  `bike_price`, `card_brand`, `card_last4`, `receipt_url`, `refunded_amount`, `refunded_at`.
  Filter: `Customer_CustomerID = current_customer_id()`.
- `my_order_items`: `order_id`, `stock_id`, `description`, `quantity`, `unit_price`.
- Labels: `src/lib/orders/status.ts` (parts: Awaiting payment, Paid, Processing, Ready for pickup,
  Out for delivery, Completed, Cancelled; reservations: Awaiting deposit, Reserved, Collected, Cancelled).
- **A step tracker already exists**: `src/app/account/orders/[orderId]/page.tsx`, `timeline()`, steps
  Paid, Processing, Out for delivery (or Ready for pickup), Completed. It is a server page: it shows the
  status at load time and does not refresh by itself.
- Emails: `Online_Order_Email` (send-once log, unique per order and type). Its CHECK already allows
  `status_out_for_delivery` and `status_completed`, but **nothing sends them today**.

**What the shop would need** (separate task): `my_orders` gains `processing_at`, `out_for_delivery_at`,
`delivered_at`, `driver_name` (first name only); the timeline shows the times and "Delivered" as the last
step for delivery orders; the order page refreshes every 20 to 30 seconds while the order is Paid,
Processing or Out for Delivery (status changes now happen without any customer action); the label of
`Completed` for a delivery order becomes "Delivered".

### 1.5 Existing automation

- Triggers: audit triggers, guard triggers (`guard_supplier_po*`, `guard_customer*`), stock and payment
  triggers of the sales module. **No trigger changes an online order's status.**
- Database functions: listed in 1.1 and 1.3. None runs on a timer.
- Scheduled jobs: none (no `pg_cron` job, no Render cron, no Flask thread).
- Extensions (Supabase connector, read-only): installed `plpgsql`, `pgcrypto`, `uuid-ossp`,
  `pg_stat_statements`, `supabase_vault`. **Available but not installed: `pg_cron` 1.6.4, `pg_net` 0.20.4,
  `pgmq`, `pgtap`.**

---

## Part 2: design

### Overview

One database job (`pg_cron`, every 30 seconds) moves delivery orders on by themselves:
**Paid, after X, to Processing; Processing, after Y and once a driver is found, to Out for Delivery with
the driver assigned.** The driver then presses "Mark as delivered" in the Employee Portal, which calls a
database function that checks the caller, and the order becomes **Completed** (shown as "Delivered").
Everything lives in the database, so it works while Render and the Admin Panel sleep, and the shop sees
the new status at once through `my_orders`.

### D1. How the timer runs

| Option | Works while Render sleeps | Shop sees the right status | Effort | Verdict |
|---|---|---|---|---|
| **pg_cron job in Supabase** | Yes (runs inside Postgres) | Yes | Low | **Recommended** |
| Lazy update when the order is read | Only when someone opens it; the shop reads a view, which cannot update | Needs an RPC on every read | Medium | No |
| Render cron job | Paid feature on Render | Yes | Medium | No |
| Background thread in Flask | No: the free service sleeps after 15 minutes | No | Low | No |

`pg_cron` 1.6 accepts `'30 seconds'` schedules, so the job can run every 30 seconds (every 10 for the
demo). The job is idempotent: each run only moves orders whose time is up, with conditional updates.

### D2. Timings

Kept in **one SQL function**, `online_order_delivery_timings()`, which returns two intervals. No table,
no schema change; to change them you run one `CREATE OR REPLACE` (both versions are in 3.1).

| Setting | Realistic | Demo |
|---|---|---|
| Paid to Processing (`processing_after`, from `PaidAt`) | 2 minutes | 20 seconds |
| Processing to Out for Delivery (`dispatch_after`, from `ProcessingAt`) | 5 minutes | 30 seconds |
| Job schedule | every 30 seconds | every 10 seconds |

Alternative (needs approval, new table): a one-row `Delivery_Setting` table that an Admin Panel page
could edit. Only worth it if staff must change the timings without SQL.

### D3. Driver assignment

New role flag `Role.CanDeliver` (like `CanTakeAppointments`). A driver is any employee whose role has
`CanDeliver`, who has a portal login (`AuthUserID`), and who is **not on leave today** (Applied or
Approved leave covering `mu_today()`, the same rule as `claim_appointment`).

| Option | Fair | Simple | Verdict |
|---|---|---|---|
| **Least open deliveries, then longest since the last dispatch** | Yes | Yes | **Recommended** (behaves like round robin when everyone is free) |
| Pure round robin | Ignores load | Needs a stored pointer | No |
| Fixed driver | No | Simplest | Only as a demo fallback |

- **No driver available:** the order stays `Processing`; the job tries again every run. The Admin Panel
  shows a "Waiting for a driver" badge (Processing, delivery, time is up, no driver) and a dashboard pill.
- **Driver goes on leave after assignment:** nothing automatic; the Admin Panel lets staff reassign
  (driver drop-down on the order). The driver still sees the order until reassigned.
- **Driver removed:** the foreign key is `ON DELETE SET NULL`; the job reassigns any `Out for Delivery`
  order without a driver on its next run.
- Clock-in is **not** required (it would block the demo). It can be added later to the driver query.

### D4. The driver's step

- Employee Portal page "My deliveries": open deliveries (Out for Delivery) with customer first name and
  last initial, address, phone, items, and recent delivered ones (last 7 days). Menu link shown only
  when `my_employee_profile.can_deliver` is true.
- Button "Mark as delivered" posts to the portal, which calls `mark_order_delivered(p_order_id)`
  (SECURITY DEFINER), which:
  1. refuses a caller who is not an employee (`NOT_EMPLOYEE`);
  2. locks the order row (`FOR UPDATE`) and refuses it unless `Driver_EmployeeID = current_employee_id()`
     (`NOT_YOUR_DELIVERY`);
  3. returns `false` if the order is already `Completed` (a double click or a second tab does nothing);
  4. refuses any other status (`NOT_OUT_FOR_DELIVERY`);
  5. sets `Status = 'Completed'`; a trigger stores `DeliveredAt = now()`. Who delivered: the driver is
     `Driver_EmployeeID`, and the audit trigger writes the driver's email to `Updated_By`.
- The portal also guards with a one-time form token and a POST-redirect-GET, as its other buttons do.

### D5. Final status name

**Keep the database value `Completed`.** Reasons: no CHECK constraint change, the Admin Panel filters,
`TRANSITIONS`, dashboard counts and the shop's reports already treat Completed as the end; reservations
and pickup orders already use it. Show it as **"Delivered"** for delivery orders (label only: shop
`status.ts`, Admin Panel view), with the time from `DeliveredAt`.

### D6. What the Admin Panel keeps

- **Manual override stays**: Start Processing, Mark Out for Delivery, Mark Completed still work. The same
  trigger sets the timestamps and, for Out for Delivery, assigns a driver if none was chosen (refused
  with a clear message if nobody is available).
- **Cancel** during Paid or Processing stays exactly as today (`cancel_paid_online_order` restores
  stock); the job ignores Cancelled orders. Out for Delivery stays not cancellable.
- **Race safety:** the job and every Admin action use conditional updates on the expected status and
  row locks, so a cancel and a timer step at the same moment cannot both win.
- **Refund in the automatic flow:** the job **skips** an order whose `RefundedAmount >= TotalAmount`
  (full refund recorded by the webhook) and the Admin Panel flags it "Refunded: cancel this order". It
  does not cancel by itself, because cancelling restores stock and that should stay a staff decision.
  Partial refunds do not stop the flow.
- **Visible log:** the order view shows a small timeline from `PaidAt`, `ProcessingAt`,
  `OutForDeliveryAt`, `DeliveredAt`, the driver, and `Updated_By` (`system` for job steps). A full
  history table is an option (needs approval) but not needed for this.

### D7. Customer emails (description only)

The send-once table already allows `status_out_for_delivery` and `status_completed`. To send them the
database must tell the shop: either a trigger with `pg_net` calling a protected shop route
(`/api/orders/status-email`, shared secret) or the shop polling for orders whose status changed. The
shop's `send-once.ts` then guarantees one email per order and type. Not planned unless you ask.

### D8. Pickup orders and reservations

Not touched. Every new rule filters `OrderType = 'Parts' AND FulfilmentMethod = 'Delivery'`: the job,
the timestamps trigger, the driver functions and the portal view. Pickup orders keep the manual
Processing, Ready for Pickup, Completed buttons; reservations keep Paid then Completed or Cancelled.

---

## Part 3: what it would take

### 3.1 SQL (proposals, for you to run; each with its rollback)

Run in this order. Before step 6, run `SELECT pg_get_viewdef('public.my_orders'::regclass, true);` and
check that it still has exactly the 20 columns listed in 1.4 (a view can only gain columns at the end).

**Step 1. Columns (schema change, needs approval)**

```sql
ALTER TABLE public."Role"
    ADD COLUMN IF NOT EXISTS "CanDeliver" BOOLEAN NOT NULL DEFAULT FALSE;

ALTER TABLE public."Online_Order"
    ADD COLUMN IF NOT EXISTS "Driver_EmployeeID" INTEGER,
    ADD COLUMN IF NOT EXISTS "ProcessingAt"      TIMESTAMPTZ,
    ADD COLUMN IF NOT EXISTS "OutForDeliveryAt"  TIMESTAMPTZ,
    ADD COLUMN IF NOT EXISTS "DeliveredAt"       TIMESTAMPTZ;

ALTER TABLE public."Online_Order"
    ADD CONSTRAINT "Online_Order_Driver_FK" FOREIGN KEY ("Driver_EmployeeID")
        REFERENCES public."Employee" ("EmployeeID") ON DELETE SET NULL,
    ADD CONSTRAINT "Online_Order_Driver_check"
        CHECK ("Driver_EmployeeID" IS NULL OR "FulfilmentMethod" = 'Delivery');

CREATE INDEX IF NOT EXISTS "Online_Order_driver_idx"
    ON public."Online_Order" ("Driver_EmployeeID") WHERE "Driver_EmployeeID" IS NOT NULL;

-- Example: let the role named Driver deliver (create the role in the Admin Panel first)
-- UPDATE public."Role" SET "CanDeliver" = TRUE WHERE "Role_Name" = 'Driver';
```

Rollback:

```sql
DROP INDEX IF EXISTS public."Online_Order_driver_idx";
ALTER TABLE public."Online_Order" DROP CONSTRAINT IF EXISTS "Online_Order_Driver_check",
                                  DROP CONSTRAINT IF EXISTS "Online_Order_Driver_FK",
                                  DROP COLUMN IF EXISTS "DeliveredAt",
                                  DROP COLUMN IF EXISTS "OutForDeliveryAt",
                                  DROP COLUMN IF EXISTS "ProcessingAt",
                                  DROP COLUMN IF EXISTS "Driver_EmployeeID";
ALTER TABLE public."Role" DROP COLUMN IF EXISTS "CanDeliver";
```

**Step 2. Timings and driver choice**

```sql
-- The only place the delays live. Realistic values; the demo version is below.
CREATE OR REPLACE FUNCTION public.online_order_delivery_timings(
    OUT processing_after INTERVAL, OUT dispatch_after INTERVAL)
LANGUAGE sql IMMUTABLE SET search_path = public AS $$
    SELECT INTERVAL '2 minutes', INTERVAL '5 minutes';
$$;

-- Demo values (run before the viva, then run the realistic version again after):
-- CREATE OR REPLACE FUNCTION public.online_order_delivery_timings(
--     OUT processing_after INTERVAL, OUT dispatch_after INTERVAL)
-- LANGUAGE sql IMMUTABLE SET search_path = public AS $$
--     SELECT INTERVAL '20 seconds', INTERVAL '30 seconds';
-- $$;

-- Least open deliveries, then the longest since their last dispatch, then lowest id.
CREATE OR REPLACE FUNCTION public.pick_delivery_driver()
RETURNS INTEGER LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public AS $$
    SELECT e."EmployeeID"
      FROM public."Employee" e
      JOIN public."Role" r ON r."Role_ID" = e."Role_Role_ID"
     WHERE r."CanDeliver"
       AND e."AuthUserID" IS NOT NULL
       AND NOT EXISTS (
           SELECT 1 FROM public."Leave_Request" l
            WHERE l."Employee_EmployeeID" = e."EmployeeID"
              AND l."Status" IN ('Applied', 'Approved')
              AND public.mu_today() BETWEEN l."StartDate" AND l."EndDate")
     ORDER BY (SELECT COUNT(*) FROM public."Online_Order" o
                WHERE o."Driver_EmployeeID" = e."EmployeeID"
                  AND o."Status" = 'Out for Delivery'),
              (SELECT MAX(o."OutForDeliveryAt") FROM public."Online_Order" o
                WHERE o."Driver_EmployeeID" = e."EmployeeID") NULLS FIRST,
              e."EmployeeID"
     LIMIT 1;
$$;

REVOKE ALL ON FUNCTION public.online_order_delivery_timings() FROM PUBLIC, anon, authenticated;
REVOKE ALL ON FUNCTION public.pick_delivery_driver()          FROM PUBLIC, anon, authenticated;
```

Rollback: `DROP FUNCTION IF EXISTS public.pick_delivery_driver(); DROP FUNCTION IF EXISTS public.online_order_delivery_timings();`

**Step 3. Timestamps and driver on every status change (also covers Admin Panel buttons)**

```sql
CREATE OR REPLACE FUNCTION public.online_order_delivery_steps()
RETURNS TRIGGER LANGUAGE plpgsql SECURITY DEFINER SET search_path = public AS $$
BEGIN
    IF NEW."Status" IS DISTINCT FROM OLD."Status"
       AND NEW."OrderType" = 'Parts' AND NEW."FulfilmentMethod" = 'Delivery' THEN
        IF NEW."Status" = 'Processing' THEN
            NEW."ProcessingAt" := now();
        ELSIF NEW."Status" = 'Out for Delivery' THEN
            IF NEW."Driver_EmployeeID" IS NULL THEN
                NEW."Driver_EmployeeID" := public.pick_delivery_driver();
                IF NEW."Driver_EmployeeID" IS NULL THEN
                    RAISE EXCEPTION 'NO_DRIVER_AVAILABLE';
                END IF;
            END IF;
            NEW."OutForDeliveryAt" := now();
        ELSIF NEW."Status" = 'Completed' THEN
            NEW."DeliveredAt" := now();
        END IF;
    END IF;
    RETURN NEW;
END $$;

DROP TRIGGER IF EXISTS "Online_Order_delivery_steps" ON public."Online_Order";
CREATE TRIGGER "Online_Order_delivery_steps"
    BEFORE UPDATE OF "Status" ON public."Online_Order"
    FOR EACH ROW EXECUTE FUNCTION public.online_order_delivery_steps();
```

Rollback: `DROP TRIGGER IF EXISTS "Online_Order_delivery_steps" ON public."Online_Order"; DROP FUNCTION IF EXISTS public.online_order_delivery_steps();`

**Step 4. The automatic steps (run by the job only)**

```sql
CREATE OR REPLACE FUNCTION public.advance_online_orders()
RETURNS INTEGER LANGUAGE plpgsql SECURITY DEFINER SET search_path = public AS $$
DECLARE
    t        RECORD;
    v_order  RECORD;
    v_driver INTEGER;
    v_count  INTEGER;
    v_moved  INTEGER := 0;
BEGIN
    -- one run at a time
    IF NOT pg_try_advisory_xact_lock(HASHTEXT('advance_online_orders')) THEN
        RETURN 0;
    END IF;
    SELECT * INTO t FROM public.online_order_delivery_timings();

    -- Paid to Processing
    WITH moved AS (
        UPDATE public."Online_Order"
           SET "Status" = 'Processing'
         WHERE "Status" = 'Paid'
           AND "OrderType" = 'Parts' AND "FulfilmentMethod" = 'Delivery'
           AND "PaidAt" <= now() - t.processing_after
           AND "RefundedAmount" < "TotalAmount"
        RETURNING 1)
    SELECT COUNT(*) INTO v_count FROM moved;
    v_moved := v_moved + v_count;

    -- Out for Delivery orders whose driver was removed get a new driver
    FOR v_order IN
        SELECT "OrderID" FROM public."Online_Order"
         WHERE "Status" = 'Out for Delivery' AND "Driver_EmployeeID" IS NULL
           AND "OrderType" = 'Parts' AND "FulfilmentMethod" = 'Delivery'
         FOR UPDATE SKIP LOCKED
    LOOP
        v_driver := public.pick_delivery_driver();
        EXIT WHEN v_driver IS NULL;
        UPDATE public."Online_Order" SET "Driver_EmployeeID" = v_driver
         WHERE "OrderID" = v_order."OrderID";
    END LOOP;

    -- Processing to Out for Delivery, oldest first, one at a time so each gets the least busy driver
    FOR v_order IN
        SELECT "OrderID" FROM public."Online_Order"
         WHERE "Status" = 'Processing'
           AND "OrderType" = 'Parts' AND "FulfilmentMethod" = 'Delivery'
           AND COALESCE("ProcessingAt", "PaidAt") <= now() - t.dispatch_after
           AND "RefundedAmount" < "TotalAmount"
         ORDER BY COALESCE("ProcessingAt", "PaidAt")
         FOR UPDATE SKIP LOCKED
    LOOP
        v_driver := public.pick_delivery_driver();
        EXIT WHEN v_driver IS NULL;          -- nobody available: wait for the next run
        UPDATE public."Online_Order"
           SET "Status" = 'Out for Delivery', "Driver_EmployeeID" = v_driver
         WHERE "OrderID" = v_order."OrderID" AND "Status" = 'Processing';
        v_moved := v_moved + 1;
    END LOOP;

    RETURN v_moved;
END $$;

REVOKE ALL ON FUNCTION public.advance_online_orders() FROM PUBLIC, anon, authenticated;
```

Rollback: `DROP FUNCTION IF EXISTS public.advance_online_orders();`

Note: orders that are already Paid or Processing when this goes live would move on at the first run.
If that is not wanted, move them on by hand first, or add `AND "PaidAt" >= '<go-live time>'` for the
first day.

**Step 5. The driver's button and list (Employee Portal)**

```sql
CREATE OR REPLACE FUNCTION public.mark_order_delivered(p_order_id INTEGER)
RETURNS BOOLEAN LANGUAGE plpgsql SECURITY DEFINER SET search_path = public AS $$
DECLARE
    v_emp   INTEGER := public.current_employee_id();
    v_order RECORD;
BEGIN
    IF v_emp IS NULL THEN RAISE EXCEPTION 'NOT_EMPLOYEE'; END IF;

    SELECT "Status", "Driver_EmployeeID" INTO v_order
      FROM public."Online_Order" WHERE "OrderID" = p_order_id FOR UPDATE;
    IF NOT FOUND OR v_order."Driver_EmployeeID" IS DISTINCT FROM v_emp THEN
        RAISE EXCEPTION 'NOT_YOUR_DELIVERY';
    END IF;
    IF v_order."Status" = 'Completed' THEN
        RETURN FALSE;                         -- already delivered: a second click does nothing
    END IF;
    IF v_order."Status" <> 'Out for Delivery' THEN
        RAISE EXCEPTION 'NOT_OUT_FOR_DELIVERY';
    END IF;

    UPDATE public."Online_Order" SET "Status" = 'Completed' WHERE "OrderID" = p_order_id;
    RETURN TRUE;
END $$;

REVOKE ALL ON FUNCTION public.mark_order_delivered(INTEGER) FROM PUBLIC, anon;
GRANT EXECUTE ON FUNCTION public.mark_order_delivered(INTEGER) TO authenticated;

-- The caller's deliveries: open ones and those delivered in the last 7 days.
CREATE OR REPLACE VIEW public.my_deliveries WITH (security_barrier = true) AS
SELECT o."OrderID"           AS order_id,
       o."Status"            AS status,
       (c."FirstName" || ' ' || UPPER(LEFT(c."LastName", 1)) || '.') AS customer_name,
       o."DeliveryStreet"    AS delivery_street,
       o."DeliveryTown"      AS delivery_town,
       o."DeliveryPostCode"  AS delivery_post_code,
       o."DeliveryPhone"     AS delivery_phone,
       o."OutForDeliveryAt"  AS out_for_delivery_at,
       o."DeliveredAt"       AS delivered_at,
       (SELECT STRING_AGG(i."ItemDescription" || ' x' || i."Quantity", ', '
                          ORDER BY i."ItemDescription")
          FROM public."Online_Order_Item" i
         WHERE i."Online_Order_OrderID" = o."OrderID") AS items
FROM public."Online_Order" o
JOIN public."Customer" c ON c."CustomerID" = o."Customer_CustomerID"
WHERE o."Driver_EmployeeID" = public.current_employee_id()
  AND (o."Status" = 'Out for Delivery'
       OR (o."Status" = 'Completed' AND o."DeliveredAt" > now() - INTERVAL '7 days'));

REVOKE ALL ON public.my_deliveries FROM PUBLIC, anon;
GRANT SELECT ON public.my_deliveries TO authenticated;

-- my_employee_profile gains one column at the end (the rest is unchanged from Employee_Portal.sql)
CREATE OR REPLACE VIEW public.my_employee_profile WITH (security_barrier = true) AS
SELECT e."EmployeeID"            AS employee_id,
       e."FirstName"             AS first_name,
       e."LastName"              AS last_name,
       e."Phone"                 AS phone,
       e."Email"                 AS email,
       r."Role_Name"             AS role_name,
       r."HourlyRate"            AS hourly_rate,
       r."CanTakeAppointments"   AS can_take_appointments,
       NULLIF(BTRIM(s."FirstName" || ' ' || s."LastName"), '') AS supervisor_name,
       r."CanDeliver"            AS can_deliver
FROM public."Employee" e
JOIN public."Role" r ON r."Role_ID" = e."Role_Role_ID"
LEFT JOIN public."Employee" s ON s."EmployeeID" = e."SupervisorID"
WHERE e."EmployeeID" = public.current_employee_id();
```

Rollback: `DROP VIEW IF EXISTS public.my_deliveries; DROP FUNCTION IF EXISTS public.mark_order_delivered(INTEGER);`
and re-run the original `my_employee_profile` from `Employee_Portal.sql` (a view cannot drop a column
with `CREATE OR REPLACE`, so: `DROP VIEW public.my_employee_profile;` then the original, then its
`REVOKE` and `GRANT` lines).

**Step 6. The shop's view (4 columns appended)**

```sql
CREATE OR REPLACE VIEW public.my_orders AS
SELECT o."OrderID"          AS order_id,
       o."OrderDate"        AS order_date,
       o."Status"           AS status,
       o."FulfilmentMethod" AS fulfilment,
       o."DeliveryStreet"   AS delivery_street,
       o."DeliveryTown"     AS delivery_town,
       o."DeliveryPostCode" AS delivery_post_code,
       o."DeliveryPhone"    AS delivery_phone,
       o."EstimatedDate"    AS estimated_date,
       o."TotalAmount"      AS total,
       o."PaidAt"           AS paid_at,
       o."OrderType"        AS order_type,
       o."ReservedUntil"    AS reserved_until,
       o."BikeDescription"  AS bike_description,
       o."BikePrice"        AS bike_price,
       o."CardBrand"        AS card_brand,
       o."CardLast4"        AS card_last4,
       o."ReceiptUrl"       AS receipt_url,
       o."RefundedAmount"   AS refunded_amount,
       o."RefundedAt"       AS refunded_at,
       o."ProcessingAt"     AS processing_at,
       o."OutForDeliveryAt" AS out_for_delivery_at,
       o."DeliveredAt"      AS delivered_at,
       (SELECT e."FirstName" FROM public."Employee" e
         WHERE e."EmployeeID" = o."Driver_EmployeeID") AS driver_name
FROM public."Online_Order" o
WHERE o."Customer_CustomerID" = public.current_customer_id();

NOTIFY pgrst, 'reload schema';
```

Rollback: run the Task 54 version again after `DROP VIEW public.my_orders;` (and its grants).

**Step 7. The job (extension, needs approval)**

Enable `pg_cron` in the Supabase Dashboard (Database, Extensions, `pg_cron`), or:

```sql
CREATE EXTENSION IF NOT EXISTS pg_cron;

SELECT cron.schedule('advance-online-orders', '30 seconds',
                     $$SELECT public.advance_online_orders()$$);
-- Demo: SELECT cron.alter_job((SELECT jobid FROM cron.job WHERE jobname = 'advance-online-orders'),
--                             schedule := '10 seconds');
```

Rollback: `SELECT cron.unschedule('advance-online-orders');` (and `DROP EXTENSION pg_cron;` if nothing
else uses it). Check runs with
`SELECT status, return_message, start_time FROM cron.job_run_details ORDER BY start_time DESC LIMIT 10;`

**Verification (read-only)**

```sql
SELECT column_name FROM information_schema.columns
 WHERE table_schema = 'public' AND table_name = 'my_orders' ORDER BY ordinal_position;   -- 24 rows
SELECT jobname, schedule, active FROM cron.job;
SELECT "OrderID", "Status", "PaidAt", "ProcessingAt", "OutForDeliveryAt", "DeliveredAt",
       "Driver_EmployeeID", "Updated_By"
  FROM public."Online_Order" WHERE "FulfilmentMethod" = 'Delivery' ORDER BY "OrderID" DESC LIMIT 10;
```

### 3.2 Code changes

**Admin Panel (this repo)**

| Where | Change |
|---|---|
| `app/modules/online_order/routes.py` | Read `Driver_EmployeeID`, the three timestamps and the driver name; "Waiting for a driver" and "Refunded: cancel this order" flags; map `NO_DRIVER_AVAILABLE` to a friendly message; staff reassign driver (POST, conditional update, only drivers with `CanDeliver`) |
| `templates/modules/online_order/view.html`, `list.html` | Timeline with times, driver, badges; label "Delivered" for completed delivery orders; filter "Waiting for a driver" |
| `app/modules/role/routes.py` and form | Checkbox "Can deliver orders" (`CanDeliver`) next to "Can take appointments" |
| `app/dashboard/routes.py` | One pill: delivery orders waiting for a driver (plus the counts function in Task 62 if done) |

**Employee Portal (this repo)**

| Where | Change |
|---|---|
| `app/modules/employee_portal/routes.py` | `/employee-portal/deliveries` (GET, reads `my_deliveries`), `/employee-portal/deliveries/<id>/delivered` (POST, one-time token, calls `mark_order_delivered`, maps `NOT_YOUR_DELIVERY`, `NOT_OUT_FOR_DELIVERY`, `false` = "already delivered") |
| `decorators.py` | `PROFILE_COLUMNS` gains `can_deliver` |
| `templates/employee_portal/base.html`, new `deliveries.html` | Menu link only when `can_deliver`; list and button |

**Shop (separate task, description only)**

| Where | Change |
|---|---|
| `src/lib/orders/my-order.ts` | Read the 4 new `my_orders` columns |
| `src/app/account/orders/[orderId]/page.tsx` | Timeline with times and driver first name; last step "Delivered" for delivery orders; refresh every 20 to 30 s while Paid, Processing or Out for Delivery |
| `src/lib/orders/status.ts` | `Completed` shown as "Delivered" for delivery orders |
| `tests/` | Timeline and label tests |

### 3.3 Effort, risks, order of work, demo

| Part | Hours |
|---|---|
| SQL steps 1 to 7 and verification (you run it) | 3 |
| Admin Panel changes and tests | 5 |
| Employee Portal page and tests | 4 |
| Shop changes and tests (separate task) | 3 |
| Live check script and demo rehearsal | 2 |
| **Total** | **about 17 hours** (14 without the shop) |

Risks:
- The job runs as the database owner and bypasses RLS: it must only ever touch delivery orders
  (every query filters `OrderType` and `FulfilmentMethod`; covered by the verification queries).
- Orders already in Paid or Processing at go-live move on at once (see the note in step 4).
- The new trigger raises `NO_DRIVER_AVAILABLE` on a manual Out for Delivery with nobody available: the
  Admin Panel must show it as a message, not an error page.
- `pg_cron` on the free Supabase plan is supported, but jobs stop while a free project is paused (after
  7 days without activity).
- Shop page refresh adds load (one small view read every 20 to 30 seconds per open order page).

Suggested order: SQL steps 1 to 3, then Admin Panel (manual buttons now set times and the driver);
step 5 and the Employee Portal page; step 4 and step 7 (automation on, with realistic timings); step 6
and the shop; finally the demo timings.

**Viva demo (about 2 minutes, demo timings, Render warmed up first):**
1. Shop: buy one part with delivery (Stripe test card). The order page shows Paid. (20 s)
2. Wait: Processing appears (about 20 s later), then Out for Delivery with the driver's first name
   (about 30 s later). Meanwhile show the Admin Panel order: times filled in by `system`. (60 s)
3. Employee Portal as the driver: "My deliveries" lists it; press Mark as delivered; press again to
   show nothing happens twice. (20 s)
4. Shop and Admin Panel: Delivered / Completed with the delivered time. (20 s)

### 3.4 Needs your supervisor's approval

1. New columns on `Online_Order`: `Driver_EmployeeID` (FK to `Employee`, ON DELETE SET NULL),
   `ProcessingAt`, `OutForDeliveryAt`, `DeliveredAt` (to know when each step happened and who delivers).
2. New column `Role.CanDeliver` (which roles may deliver; same pattern as `CanTakeAppointments`).
3. New check `Online_Order_Driver_check` (a driver only on delivery orders) and index on the driver.
4. Enabling the `pg_cron` extension and one scheduled job (the timer).
5. New trigger on `Online_Order` (timestamps and driver on every status change).
6. New view `my_deliveries`, new functions `advance_online_orders`, `pick_delivery_driver`,
   `mark_order_delivered`, `online_order_delivery_timings`; `my_orders` and `my_employee_profile` gain
   columns at the end.
7. Behaviour change: delivery orders no longer wait for staff between Paid and Out for Delivery.
8. Optional, not recommended now: a settings table for the timings, a status history table, and
   `pg_net` for status emails.

No existing column, status value or constraint is changed or removed.

### 3.5 Tests

- **Admin Panel and Employee Portal (fake client, existing style):** new `tests/test_delivery_flow.py`
  with `FakeSupabase` rpc handlers for `mark_order_delivered` and fixture orders: driver and timestamps
  shown; "Waiting for a driver" badge; reassign only to `CanDeliver` employees; `NO_DRIVER_AVAILABLE`
  message; portal list and button; double click shows "already delivered"; another driver's order
  refused; pickup orders and reservations unchanged (no driver controls). Plus
  `delivery_flow_mutate.py` in the style of the other mutation scripts.
- **Database (you run them):** the verification queries above, plus a scripted check like
  `tests/live_employee_portal_check.py`: create a delivery order in a test customer account, call
  `advance_online_orders()` with demo timings and confirm each step; sign in as the driver and as another
  employee and call `mark_order_delivered` (only the driver succeeds, the second call returns false);
  confirm that a pickup order and a reservation do not move.
- **Shop (separate task):** unit tests for the timeline and the "Delivered" label, and an extension of
  `scripts/orders-rls-check.mjs` for the 4 new `my_orders` columns.
