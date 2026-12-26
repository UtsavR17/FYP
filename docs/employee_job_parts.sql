-- =============================================================================================
-- Parts used on a job, added by the mechanic in the Employee Portal
--
-- WHAT THIS DOES (plain explanation for the supervisor)
--
-- A mechanic records the parts used on a job. They are saved in the same table as the parts an admin
-- adds ("Appointment_Stock"), so they show on the appointment in the Admin Panel and in the bill.
--
-- THE RULES (checked here, in the database, whatever the page sends)
--   1. Only on a job that is assigned to the mechanic, and only while it is Confirmed or In Progress.
--   2. The quantity is at least 1, and the part on this job is never more than the stock.
--   3. The price comes from "Stock". The functions take no price, and the views show none.
--   4. Adding or removing a part does not move the stock. The Admin Panel takes the parts from the
--      stock once, when an admin marks the appointment Completed, as today.
--   5. A part cannot be removed when the bill would fall below the amount already paid.
--
-- WHAT IS ADDED
--   Views      job_parts     the parts in stock, to choose from
--              my_job_parts  the parts on the jobs of the signed-in employee
--   Functions  add_my_job_part, remove_my_job_part, my_open_job (internal)
--
-- NOT changed: no table, column, trigger, policy or existing function. Employees still have no
-- direct access to any table.
--
-- HOW TO RUN: the checks of Part A, then Part B once as a whole, then the checks of Part C.
-- Safe to run twice. Rollback: Part D.
-- =============================================================================================


-- =============================================================================================
-- PART A. CHECKS BEFORE (read only, run them one by one)
-- =============================================================================================

-- A1. Objects this file needs. Expected: true in every column.
SELECT to_regprocedure('public.current_employee_id()')             IS NOT NULL AS current_employee,
       to_regprocedure('public.sale_item_label(text, text, text)') IS NOT NULL AS sale_item_label,
       to_regprocedure('public.appointment_bill_total(integer)')   IS NOT NULL AS bill_total,
       to_regclass('public.my_jobs')                               IS NOT NULL AS my_jobs,
       EXISTS (SELECT 1 FROM information_schema.columns
               WHERE table_schema = 'public' AND table_name = 'Role'
                 AND column_name = 'CanTakeAppointments')          AS mechanic_flag,
       EXISTS (SELECT 1 FROM pg_index i
               WHERE i.indrelid = 'public."Appointment_Stock"'::regclass AND i.indisprimary
                 AND i.indnkeyatts = 2)                            AS one_row_per_part;

-- A2. Who may use "Appointment_Stock" directly. Expected: every policy asks is_staff(). None may
--     simply say true.
SELECT policyname, cmd, roles::text, qual, with_check
FROM pg_policies WHERE schemaname = 'public' AND tablename = 'Appointment_Stock' ORDER BY 1;

-- A3. Triggers on "Appointment_Stock". Expected: no rows.
SELECT tgname, pg_get_triggerdef(oid) AS definition
FROM pg_trigger WHERE NOT tgisinternal AND tgrelid = 'public."Appointment_Stock"'::regclass;


-- =============================================================================================
-- PART B. THE CHANGE (run it once, as a whole)
-- =============================================================================================
BEGIN;

-- B1. The parts that can be added: in stock. Empty for a role that does not take appointments. No prices.
CREATE OR REPLACE VIEW public.job_parts WITH (security_barrier = true) AS
SELECT s."Stock_ID"  AS stock_id,
       c."CAT_desc"  AS category_name,
       public.sale_item_label(sp."SP_name", b."Brand_Name", s."Size") AS label,
       s."QOH"       AS in_stock
FROM public."Stock" s
JOIN public."Spare_Parts" sp ON sp."SP_id" = s."Spare_Parts_SP_id"
JOIN public."Category" c     ON c."CAT_ID" = sp."Category_CAT_ID"
JOIN public."Brand" b        ON b."Brand_ID" = s."Brand_Brand_ID"
WHERE s."QOH" > 0
  AND EXISTS (
        SELECT 1 FROM public."Employee" e
        JOIN public."Role" r ON r."Role_ID" = e."Role_Role_ID"
        WHERE e."EmployeeID" = public.current_employee_id() AND r."CanTakeAppointments");

-- B2. The parts on the jobs of the signed-in employee, also those an admin added.
CREATE OR REPLACE VIEW public.my_job_parts WITH (security_barrier = true) AS
SELECT l."Appointment_AppointmentID" AS appointment_id,
       l."Stock_Stock_ID"            AS stock_id,
       public.sale_item_label(sp."SP_name", b."Brand_Name", s."Size") AS label,
       l."Quantity"                  AS quantity
FROM public."Appointment_Stock" l
JOIN public."Appointment" ap ON ap."AppointmentID" = l."Appointment_AppointmentID"
JOIN public."Stock" s        ON s."Stock_ID" = l."Stock_Stock_ID"
JOIN public."Spare_Parts" sp ON sp."SP_id" = s."Spare_Parts_SP_id"
JOIN public."Brand" b        ON b."Brand_ID" = s."Brand_Brand_ID"
WHERE ap."Employee_EmployeeID" = public.current_employee_id();

-- B3. Internal: the checks that both functions below share. Raises NOT_EMPLOYEE, NOT_A_MECHANIC,
--     JOB_NOT_FOUND (also for the job of a colleague) or JOB_CLOSED, and locks the job.
--     The lock: an admin who completes the appointment, or a payment that is saved at this moment,
--     takes turns with the mechanic. So the parts, the stock and the bill are always read as they are.
CREATE OR REPLACE FUNCTION public.my_open_job(p_appointment_id INTEGER)
RETURNS VOID
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = public
AS $$
DECLARE
    v_employee INTEGER := public.current_employee_id();
    v_status   TEXT;
BEGIN
    IF v_employee IS NULL THEN RAISE EXCEPTION 'NOT_EMPLOYEE'; END IF;
    IF NOT EXISTS (SELECT 1 FROM public."Employee" e
                   JOIN public."Role" r ON r."Role_ID" = e."Role_Role_ID"
                   WHERE e."EmployeeID" = v_employee AND r."CanTakeAppointments") THEN
        RAISE EXCEPTION 'NOT_A_MECHANIC';
    END IF;
    SELECT "Status" INTO v_status FROM public."Appointment"
    WHERE "AppointmentID" = p_appointment_id AND "Employee_EmployeeID" = v_employee FOR NO KEY UPDATE;
    IF NOT FOUND THEN RAISE EXCEPTION 'JOB_NOT_FOUND'; END IF;
    IF v_status NOT IN ('Confirmed', 'In Progress') THEN RAISE EXCEPTION 'JOB_CLOSED'; END IF;
END $$;

-- B4. Add a part to one of the employee's own jobs. A part that is already there gets a higher
--     quantity. Returns the quantity that is now on the job.
--     p_shown_quantity is the quantity of this part the page showed (0 when it was not on the job).
--     When it is not the quantity of now, somebody changed the parts in the meantime or the form was
--     sent twice: PARTS_CHANGED, nothing is saved.
--     Raises the errors of B3, INVALID_QUANTITY, PART_NOT_FOUND, PARTS_CHANGED or
--     INSUFFICIENT_STOCK (with a sentence in the detail).
CREATE OR REPLACE FUNCTION public.add_my_job_part(
    p_appointment_id INTEGER, p_stock_id INTEGER, p_quantity INTEGER, p_shown_quantity INTEGER)
RETURNS INTEGER
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = public
AS $$
DECLARE
    v_part RECORD;
    v_now  INTEGER;
BEGIN
    PERFORM public.my_open_job(p_appointment_id);
    IF p_quantity IS NULL OR p_quantity NOT BETWEEN 1 AND 1000 THEN RAISE EXCEPTION 'INVALID_QUANTITY'; END IF;

    SELECT s."QOH" AS in_stock, public.sale_item_label(sp."SP_name", b."Brand_Name", s."Size") AS label INTO v_part
    FROM public."Stock" s
    JOIN public."Spare_Parts" sp ON sp."SP_id" = s."Spare_Parts_SP_id"
    JOIN public."Brand" b        ON b."Brand_ID" = s."Brand_Brand_ID"
    WHERE s."Stock_ID" = p_stock_id;
    IF NOT FOUND THEN RAISE EXCEPTION 'PART_NOT_FOUND'; END IF;

    SELECT COALESCE(MAX("Quantity"), 0) INTO v_now FROM public."Appointment_Stock"
    WHERE "Appointment_AppointmentID" = p_appointment_id AND "Stock_Stock_ID" = p_stock_id;
    IF p_shown_quantity IS DISTINCT FROM v_now THEN RAISE EXCEPTION 'PARTS_CHANGED'; END IF;

    IF v_now + p_quantity > v_part.in_stock THEN
        RAISE EXCEPTION 'INSUFFICIENT_STOCK' USING DETAIL =
            format('Only %s of %s in stock', v_part.in_stock, v_part.label)
            || CASE WHEN v_now > 0 THEN format(', and %s already on this job.', v_now) ELSE '.' END;
    END IF;

    INSERT INTO public."Appointment_Stock" AS l ("Appointment_AppointmentID", "Stock_Stock_ID", "Quantity")
    VALUES (p_appointment_id, p_stock_id, p_quantity)
    ON CONFLICT ("Appointment_AppointmentID", "Stock_Stock_ID")
        DO UPDATE SET "Quantity" = l."Quantity" + EXCLUDED."Quantity"
        WHERE l."Quantity" = v_now      -- not when an admin changed this part since it was read above
    RETURNING "Quantity" INTO v_now;
    IF NOT FOUND THEN RAISE EXCEPTION 'PARTS_CHANGED'; END IF;
    RETURN v_now;
END $$;

-- B5. Remove a part (its whole quantity) from one of the employee's own jobs. Returns the quantity
--     that was removed. p_shown_quantity as in B4: when it is not the quantity of now, PARTS_CHANGED.
--     Raises the errors of B3, PARTS_CHANGED or BILL_BELOW_PAID (nothing is removed).
CREATE OR REPLACE FUNCTION public.remove_my_job_part(
    p_appointment_id INTEGER, p_stock_id INTEGER, p_shown_quantity INTEGER)
RETURNS INTEGER
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = public
AS $$
DECLARE
    v_removed INTEGER;
BEGIN
    PERFORM public.my_open_job(p_appointment_id);

    DELETE FROM public."Appointment_Stock"
    WHERE "Appointment_AppointmentID" = p_appointment_id AND "Stock_Stock_ID" = p_stock_id
      AND "Quantity" = p_shown_quantity
    RETURNING "Quantity" INTO v_removed;
    IF NOT FOUND THEN RAISE EXCEPTION 'PARTS_CHANGED'; END IF;

    -- The bill without the part, with the function the payments use. The error undoes the removal.
    IF public.appointment_bill_total(p_appointment_id) <
       (SELECT COALESCE(SUM("AmountPaid"), 0) FROM public."Payment"
        WHERE "Appointment_AppointmentID" = p_appointment_id) THEN
        RAISE EXCEPTION 'BILL_BELOW_PAID';
    END IF;
    RETURN v_removed;
END $$;

-- B6. Who may use them: signed-in users only. For anybody but a mechanic they are empty or refuse.
REVOKE ALL ON FUNCTION public.my_open_job(INTEGER) FROM PUBLIC, anon, authenticated, service_role;
REVOKE ALL ON FUNCTION public.add_my_job_part(INTEGER, INTEGER, INTEGER, INTEGER)
    FROM PUBLIC, anon, authenticated, service_role;
REVOKE ALL ON FUNCTION public.remove_my_job_part(INTEGER, INTEGER, INTEGER)
    FROM PUBLIC, anon, authenticated, service_role;
GRANT EXECUTE ON FUNCTION public.add_my_job_part(INTEGER, INTEGER, INTEGER, INTEGER) TO authenticated;
GRANT EXECUTE ON FUNCTION public.remove_my_job_part(INTEGER, INTEGER, INTEGER)       TO authenticated;
REVOKE ALL ON public.job_parts, public.my_job_parts FROM PUBLIC, anon, authenticated, service_role;
GRANT SELECT ON public.job_parts, public.my_job_parts TO authenticated;

COMMIT;

-- Make the new views and functions visible to the API straight away.
NOTIFY pgrst, 'reload schema';


-- =============================================================================================
-- PART C. CHECKS AFTER
-- =============================================================================================

-- C1. Read only. Expected: 5 rows. anon and can_write are false everywhere; signed_in is true for all
--     but my_open_job, which is internal.
SELECT p.proname::text AS name, has_function_privilege('anon', p.oid, 'EXECUTE') AS anon,
       has_function_privilege('authenticated', p.oid, 'EXECUTE') AS signed_in, false AS can_write
FROM pg_proc p WHERE p.pronamespace = 'public'::regnamespace
  AND p.proname IN ('add_my_job_part', 'remove_my_job_part', 'my_open_job')
UNION ALL
SELECT v, has_table_privilege('anon', 'public.' || v, 'SELECT'),
       has_table_privilege('authenticated', 'public.' || v, 'SELECT'),
       has_table_privilege('authenticated', 'public.' || v, 'INSERT, UPDATE, DELETE')
FROM unnest(ARRAY['job_parts', 'my_job_parts']) v
ORDER BY 1;

-- C2. Self test. It makes a test job for a mechanic who has a portal login, adds and removes parts as
--     that mechanic, and undoes everything.
--     Expected: an ERROR that starts with "TEST RESULT (everything was undone)" and 13 lines "ok".
--     A line with WRONG is a problem: send me the whole text. Only id numbers are used up.
DO $$
DECLARE
    v_mechanic RECORD;
    v_stock    RECORD;
    v_appt     INTEGER;
    v_got      TEXT;
    v_out      TEXT := '';
    t          RECORD;
BEGIN
    SELECT e."EmployeeID" AS id, e."AuthUserID" AS login INTO v_mechanic
    FROM public."Employee" e JOIN public."Role" r ON r."Role_ID" = e."Role_Role_ID"
    WHERE r."CanTakeAppointments" AND e."AuthUserID" IS NOT NULL ORDER BY 1 LIMIT 1;
    IF NOT FOUND THEN RAISE EXCEPTION 'TEST NOT RUN: no mechanic has a portal login'; END IF;
    SELECT "Stock_ID" AS id, "QOH" AS qoh, "S_Price" AS price INTO v_stock FROM public."Stock"
    WHERE "QOH" BETWEEN 3 AND 900 AND "S_Price" > 0 ORDER BY 1 LIMIT 1;
    IF NOT FOUND THEN RAISE EXCEPTION 'TEST NOT RUN: no part with a price has 3 or more in stock'; END IF;

    INSERT INTO public."Appointment" ("Appointment_Date", "Appointment_time", "AppointmentType", "Status",
                                      "Customer_bike_BikeID", "Employee_EmployeeID")
    SELECT CURRENT_DATE, '08:30', 'Service', 'Confirmed', MIN("BikeID"), v_mechanic.id FROM public."Customer_bike"
    RETURNING "AppointmentID" INTO v_appt;
    PERFORM set_config('request.jwt.claims',
                       jsonb_build_object('sub', v_mechanic.login, 'role', 'authenticated')::text, true);

    -- quantity: how many to add, or NULL to remove the part. paid: what the customer has paid so far
    FOR t IN SELECT * FROM (VALUES
        (1,  'add 2',                          'Confirmed',   2,           0, 0,                 '2'),
        (2,  'the same form again',            'Confirmed',   2,           0, 0,                 'PARTS_CHANGED'),
        (3,  'one more, in progress',          'In Progress', 1,           2, 0,                 '3'),
        (4,  'more than the stock',            'In Progress', v_stock.qoh, 3, 0,                 'INSUFFICIENT_STOCK'),
        (5,  'quantity 0',                     'In Progress', 0,           3, 0,                 'INVALID_QUANTITY'),
        (6,  'remove a part that is paid',     'In Progress', NULL,        3, v_stock.price * 3, 'BILL_BELOW_PAID'),
        (7,  'remove an unpaid part',          'In Progress', NULL,        3, 0,                 '3'),
        (8,  'remove it again',                'In Progress', NULL,        3, 0,                 'PARTS_CHANGED'),
        (9,  'add 1',                          'In Progress', 1,           0, 0,                 '1'),
        (10, 'add after it was completed',     'Completed',   1,           1, 0,                 'JOB_CLOSED'),
        (11, 'remove after it was completed',  'Completed',   NULL,        1, 0,                 'JOB_CLOSED')
    ) AS x(n, label, status, quantity, shown, paid, expected) ORDER BY n
    LOOP
        UPDATE public."Appointment" SET "Status" = t.status WHERE "AppointmentID" = v_appt;
        DELETE FROM public."Payment" WHERE "Appointment_AppointmentID" = v_appt;
        IF t.paid > 0 THEN
            INSERT INTO public."Payment" ("PaymentDate", "AmountPaid", "PaymentMethod", "PaymentType", "Appointment_AppointmentID")
            VALUES (CURRENT_DATE, t.paid, 'Cash', 'Full Payment', v_appt);
        END IF;
        BEGIN
            IF t.quantity IS NULL THEN v_got := public.remove_my_job_part(v_appt, v_stock.id, t.shown)::text;
            ELSE v_got := public.add_my_job_part(v_appt, v_stock.id, t.quantity, t.shown)::text; END IF;
        EXCEPTION WHEN raise_exception THEN v_got := SQLERRM; END;
        v_out := v_out || E'\n' || CASE WHEN v_got = t.expected THEN 'ok' ELSE 'WRONG' END
                       || ': ' || t.label || ' gave ' || v_got;
    END LOOP;

    SELECT COALESCE(MAX(quantity), 0)::text INTO v_got FROM public.my_job_parts
    WHERE appointment_id = v_appt AND stock_id = v_stock.id;
    v_out := v_out || E'\n' || CASE WHEN v_got = '1' THEN 'ok' ELSE 'WRONG' END
                   || ': the mechanic sees a quantity of ' || v_got;
    SELECT CASE WHEN "QOH" = v_stock.qoh THEN 'ok' ELSE 'WRONG' END INTO v_got
    FROM public."Stock" WHERE "Stock_ID" = v_stock.id;
    v_out := v_out || E'\n' || v_got || ': the stock did not move';

    RAISE EXCEPTION 'TEST RESULT (everything was undone):%', v_out;
END $$;


-- =============================================================================================
-- PART D. ROLLBACK (commented out on purpose). Parts that were added stay on the appointments.
-- =============================================================================================
-- DROP FUNCTION IF EXISTS public.add_my_job_part(INTEGER, INTEGER, INTEGER, INTEGER);
-- DROP FUNCTION IF EXISTS public.remove_my_job_part(INTEGER, INTEGER, INTEGER);
-- DROP FUNCTION IF EXISTS public.my_open_job(INTEGER);
-- DROP VIEW IF EXISTS public.my_job_parts;
-- DROP VIEW IF EXISTS public.job_parts;
-- NOTIFY pgrst, 'reload schema';
