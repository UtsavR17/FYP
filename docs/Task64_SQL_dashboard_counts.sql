-- =============================================================================================
-- Task 64, fix 1: every dashboard count in one database call.
--
-- Run this whole file once in the Supabase SQL editor. It is safe to run again: the function is
-- created with CREATE OR REPLACE and the grants are idempotent.
--
-- Who calls it: the Admin Panel, as the signed-in staff user (role "authenticated"), through
-- supabase.rpc('dashboard_counts'). SECURITY INVOKER means the caller's row level security
-- applies exactly as it does to the separate count queries it replaces, so staff see the same
-- numbers as before and nobody else can read more than their policies allow.
--
-- Until this file is run, the Admin Panel falls back to the old separate queries by itself
-- (one warning in the log), so it can be deployed before or after this SQL.
--
-- Keys must match app/dashboard/routes.py (COUNT_KEYS). Filters match the old queries:
--   online_order_overdue      ReservedUntil before today (Mauritius date)
--   employee_on_leave_today   distinct employees with Applied or Approved leave covering today
-- =============================================================================================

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

-- Only signed-in users may call it (the Admin Panel's staff login); never anonymous visitors.
REVOKE ALL ON FUNCTION public.dashboard_counts() FROM PUBLIC, anon;
GRANT EXECUTE ON FUNCTION public.dashboard_counts() TO authenticated;

-- Make the new function visible to the API straight away.
NOTIFY pgrst, 'reload schema';

-- ---------------------------------------------------------------------------------------------
-- Check (read only): signed in as staff in the app, the dashboard log shows no
-- "dashboard_counts" warning. In the SQL editor you can also look at the definition:
--   SELECT pg_get_functiondef('public.dashboard_counts()'::regprocedure);
--
-- Rollback (the Admin Panel then falls back to the separate queries by itself):
--   DROP FUNCTION IF EXISTS public.dashboard_counts();
--   NOTIFY pgrst, 'reload schema';
-- ---------------------------------------------------------------------------------------------
