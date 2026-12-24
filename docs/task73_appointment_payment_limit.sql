-- =============================================================================================
-- Task 73: an appointment can never be paid more than its bill
--
-- The gap: the Admin Panel reads the balance of an appointment, checks the amount, and saves the
-- payment in a second step. When two people pay the same bill at the same moment (two admins, or an
-- admin at the counter and the customer online), both checks can pass and the bill is overpaid.
--
-- The fix: a trigger on "Payment", like the one for sales (docs/payment_overpay_guard.sql). It locks
-- the appointment, so that two payments of one appointment take turns, adds up what is really paid,
-- and refuses the payment when the bill would be passed. New payments, edited payments and payments
-- moved to another appointment are covered, from the Admin Panel and online.
--
-- The bill is worked out by appointment_bill_total (Task 67), the function the online payments use.
-- It has the same rules as the Admin Panel; check A2 compares them for every appointment.
--
-- What does not change: payments that are already saved, payments of sales and online orders, the
-- sale guard, and the functions of Tasks 67 and 68. An online payment above the balance is still
-- answered with refund_required by record_online_bill_payment, before this trigger is reached.
--
-- How to run it: the checks of Part A, then Part B once as a whole, then the checks of Part C.
-- Safe to run twice. Rollback: Part D.
-- =============================================================================================


-- =============================================================================================
-- PART A. CHECKS BEFORE (read only, run them one by one)
-- =============================================================================================

-- A1. Expected: 5 rows, and none with ready = false.
SELECT 'function appointment_bill_total (Task 67)' AS needed,
       to_regprocedure('public.appointment_bill_total(integer)') IS NOT NULL AS ready
UNION ALL
SELECT 'function record_online_bill_payment (Task 68)',
       to_regprocedure('public.record_online_bill_payment(text,integer,numeric,text)') IS NOT NULL
UNION ALL
SELECT 'trigger ' || n, EXISTS (SELECT 1 FROM pg_trigger
                                WHERE tgrelid = 'public."Payment"'::regclass AND tgname = n AND tgenabled = 'O')
FROM unnest(ARRAY['payment_a_sale_limit_trg', 'payment_deduct_stock_trg', 'payment_deduct_stock_move_trg']) n;

-- A2. Appointments whose bill is not the same with the rules of the Admin Panel (written out here
--     again) and with appointment_bill_total. Expected: no rows. IF THERE IS ANY ROW, STOP: do not
--     run Part B and send me the result.
SELECT * FROM (
    SELECT a."AppointmentID" AS appointment,
           (SELECT COALESCE(SUM(v."Cost" * CASE WHEN COALESCE(l."Quantity", 0) = 0 THEN 1 ELSE l."Quantity" END), 0)
            FROM public."appointment_service" l JOIN public."Service" v ON v."ServiceID" = l."Service_ServiceID"
            WHERE l."Appointment_AppointmentID" = a."AppointmentID")
         + (SELECT COALESCE(SUM(k."S_Price" * l."Quantity"), 0)
            FROM public."Appointment_Stock" l JOIN public."Stock" k ON k."Stock_ID" = l."Stock_Stock_ID"
            WHERE l."Appointment_AppointmentID" = a."AppointmentID") AS admin_rules,
           public.appointment_bill_total(a."AppointmentID") AS bill_function
    FROM public."Appointment" a) x
WHERE admin_rules IS DISTINCT FROM bill_function
ORDER BY appointment;

-- A3. Appointments that are overpaid today. Expected: no rows. Any row stays as it is and does not
--     stop Part B: an admin can lower or delete a payment of that appointment in the Admin Panel.
--     (Online payments are locked there: those need a refund in Stripe.)
SELECT x.* FROM (
    SELECT p."Appointment_AppointmentID" AS appointment,
           public.appointment_bill_total(p."Appointment_AppointmentID") AS bill,
           SUM(p."AmountPaid") AS paid,
           COUNT(p."StripePaymentIntentID") AS online_payments
    FROM public."Payment" p
    WHERE p."Appointment_AppointmentID" IS NOT NULL
    GROUP BY p."Appointment_AppointmentID") x
WHERE x.paid > x.bill
ORDER BY x.appointment;


-- =============================================================================================
-- PART B. THE CHANGE (run it once, as a whole)
-- =============================================================================================
BEGIN;

-- Raises APPOINTMENT_OVERPAID with a sentence for the page in the detail.
CREATE OR REPLACE FUNCTION public.payment_appointment_limit()
RETURNS trigger
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = public
AS $$
DECLARE
    v_left NUMERIC;
BEGIN
    -- A payment that stays on its appointment may always keep or lower its amount. So the date or
    -- the method of a payment can still be corrected when the bill was overpaid in the past, or
    -- became smaller later.
    IF TG_OP = 'UPDATE'
       AND NEW."Appointment_AppointmentID" IS NOT DISTINCT FROM OLD."Appointment_AppointmentID"
       AND NEW."AmountPaid" <= OLD."AmountPaid" THEN
        RETURN NEW;
    END IF;

    -- A second payment of this appointment waits here until the first one is saved, and the sum
    -- below then includes it. (The row exists: the foreign key was checked before.)
    PERFORM 1 FROM public."Appointment"
    WHERE "AppointmentID" = NEW."Appointment_AppointmentID" FOR NO KEY UPDATE;

    SELECT public.appointment_bill_total(NEW."Appointment_AppointmentID") - COALESCE(SUM("AmountPaid"), 0)
    INTO v_left
    FROM public."Payment"
    WHERE "Appointment_AppointmentID" = NEW."Appointment_AppointmentID"
      AND "PaymentID" IS DISTINCT FROM NEW."PaymentID";

    IF NEW."AmountPaid" > v_left THEN
        RAISE EXCEPTION 'APPOINTMENT_OVERPAID' USING DETAIL = CASE
            WHEN v_left <= 0 THEN 'This appointment is already fully paid.'
            ELSE format('Only Rs. %s is left to pay on this appointment.', to_char(v_left, 'FM999,999,990.00')) END;
    END IF;
    RETURN NEW;
END $$;

-- Only the trigger uses it: nobody can call it directly.
REVOKE ALL ON FUNCTION public.payment_appointment_limit() FROM PUBLIC, anon, authenticated, service_role;

-- AFTER, not BEFORE: Postgres checks the access rules (row level security) between the two. A user
-- who may not save payments is then refused before this trigger can say anything about the bill. A
-- BEFORE trigger would tell any signed-in customer the balance of any appointment.
DROP TRIGGER IF EXISTS payment_a_appointment_limit_trg ON public."Payment";
CREATE TRIGGER payment_a_appointment_limit_trg
    AFTER INSERT OR UPDATE OF "AmountPaid", "Appointment_AppointmentID" ON public."Payment"
    FOR EACH ROW
    WHEN (NEW."Appointment_AppointmentID" IS NOT NULL)
    EXECUTE FUNCTION public.payment_appointment_limit();

COMMIT;


-- =============================================================================================
-- PART C. CHECKS AFTER
-- =============================================================================================

-- C1. Read only. Expected: two rows, payment_a_appointment_limit_trg and payment_a_sale_limit_trg,
--     both with enabled = O, anon = false, signed_in = false, after_access_check = true.
SELECT t.tgname, t.tgenabled AS enabled,
       has_function_privilege('anon', t.tgfoid, 'EXECUTE')          AS anon,
       has_function_privilege('authenticated', t.tgfoid, 'EXECUTE') AS signed_in,
       pg_get_triggerdef(t.oid) LIKE '% AFTER INSERT OR UPDATE OF %' AS after_access_check
FROM pg_trigger t
WHERE t.tgrelid = 'public."Payment"'::regclass AND t.tgname LIKE 'payment\_a\_%'
ORDER BY t.tgname;

-- C2. Self test. It makes a test service of 1000 and a test appointment for an existing motorcycle,
--     pays it, and undoes everything.
--     Expected: an ERROR that starts with "TEST RESULT (everything was undone)" and 8 lines "ok".
--     A line with WRONG is a problem: send me the whole text. Only id numbers are used up.
DO $$
DECLARE
    v_service INTEGER;
    v_appt    INTEGER;
    v_pay     INTEGER;
    v_got     TEXT;
    v_out     TEXT := '';
BEGIN
    INSERT INTO public."Service" ("Service_Name", "Description", "Cost")
    VALUES ('Task 73 test service', 'Task 73 test', 1000) RETURNING "ServiceID" INTO v_service;
    INSERT INTO public."Appointment"
        ("Appointment_Date", "Appointment_time", "AppointmentType", "Status", "Customer_bike_BikeID")
    SELECT CURRENT_DATE, '08:30', 'Service', 'Completed', MIN("BikeID") FROM public."Customer_bike"
    RETURNING "AppointmentID" INTO v_appt;
    INSERT INTO public."appointment_service" ("Appointment_AppointmentID", "Service_ServiceID", "Quantity")
    VALUES (v_appt, v_service, NULL);

    INSERT INTO public."Payment" ("PaymentDate", "AmountPaid", "PaymentMethod", "PaymentType", "Appointment_AppointmentID")
    VALUES (CURRENT_DATE, 200, 'Cash', 'Deposit', v_appt) RETURNING "PaymentID" INTO v_pay;
    v_out := v_out || E'\nok: a deposit of 200 on 1000 was saved';

    BEGIN
        INSERT INTO public."Payment" ("PaymentDate", "AmountPaid", "PaymentMethod", "PaymentType", "Appointment_AppointmentID")
        VALUES (CURRENT_DATE, 800.01, 'Cash', 'Instalment', v_appt);
        v_got := 'accepted';
    EXCEPTION WHEN raise_exception THEN GET STACKED DIAGNOSTICS v_got = PG_EXCEPTION_DETAIL; END;
    v_out := v_out || E'\n' || CASE WHEN v_got = 'Only Rs. 800.00 is left to pay on this appointment.'
        THEN 'ok' ELSE 'WRONG' END || ': one cent too much gave ' || v_got;

    v_got := public.record_online_bill_payment('Appointment', v_appt, 800.01, 'pi_task73_a');
    v_out := v_out || E'\n' || CASE WHEN v_got = 'refund_required'
        THEN 'ok' ELSE 'WRONG' END || ': one cent too much online gave ' || v_got;

    v_got := public.record_online_bill_payment('Appointment', v_appt, 800, 'pi_task73_b');
    v_out := v_out || E'\n' || CASE WHEN v_got = 'paid'
        THEN 'ok' ELSE 'WRONG' END || ': the exact balance online gave ' || v_got;

    v_got := public.record_online_bill_payment('Appointment', v_appt, 800, 'pi_task73_b');
    v_out := v_out || E'\n' || CASE WHEN v_got = 'already_paid'
        THEN 'ok' ELSE 'WRONG' END || ': the same online payment again gave ' || v_got;

    BEGIN
        INSERT INTO public."Payment" ("PaymentDate", "AmountPaid", "PaymentMethod", "PaymentType", "Appointment_AppointmentID")
        VALUES (CURRENT_DATE, 1, 'Cash', 'Instalment', v_appt);
        v_got := 'accepted';
    EXCEPTION WHEN raise_exception THEN GET STACKED DIAGNOSTICS v_got = PG_EXCEPTION_DETAIL; END;
    v_out := v_out || E'\n' || CASE WHEN v_got = 'This appointment is already fully paid.'
        THEN 'ok' ELSE 'WRONG' END || ': one more payment gave ' || v_got;

    BEGIN
        UPDATE public."Payment" SET "AmountPaid" = 201 WHERE "PaymentID" = v_pay;
        v_got := 'accepted';
    EXCEPTION WHEN raise_exception THEN GET STACKED DIAGNOSTICS v_got = PG_EXCEPTION_DETAIL; END;
    v_out := v_out || E'\n' || CASE WHEN v_got = 'Only Rs. 200.00 is left to pay on this appointment.'
        THEN 'ok' ELSE 'WRONG' END || ': raising the deposit gave ' || v_got;

    UPDATE public."Payment" SET "AmountPaid" = 150, "PaymentMethod" = 'Card' WHERE "PaymentID" = v_pay;
    v_out := v_out || E'\nok: lowering the deposit was saved';

    RAISE EXCEPTION 'TEST RESULT (everything was undone):%', v_out;
END $$;

-- C3. OPTIONAL: two payments at the same moment. Nothing is saved. Open two tabs of the SQL Editor.
--     1. In both tabs, replace 0 (after "AppointmentID" =) with the number of one appointment that
--        still has at least Rs 1 to pay.
--     2. Run tab 1. While it still runs (20 seconds), run tab 2.
--     Expected in tab 2, after about 3 seconds: "canceling statement due to lock timeout". That
--     shows that the second payment waits for the first one.
--
--     Tab 1:
/*
DO $$ BEGIN
    INSERT INTO public."Payment" ("PaymentDate", "AmountPaid", "PaymentMethod", "PaymentType", "Appointment_AppointmentID")
    SELECT CURRENT_DATE, 1, 'Cash', 'Deposit', "AppointmentID" FROM public."Appointment" WHERE "AppointmentID" = 0;
    PERFORM pg_sleep(20);
    RAISE EXCEPTION 'TAB 1 DONE (nothing was saved)';
END $$;
*/
--     Tab 2:
/*
DO $$ BEGIN
    SET LOCAL lock_timeout = '3s';
    INSERT INTO public."Payment" ("PaymentDate", "AmountPaid", "PaymentMethod", "PaymentType", "Appointment_AppointmentID")
    SELECT CURRENT_DATE, 1, 'Cash', 'Deposit', "AppointmentID" FROM public."Appointment" WHERE "AppointmentID" = 0;
    RAISE EXCEPTION 'WRONG: tab 2 did not wait (nothing was saved)';
END $$;
*/


-- =============================================================================================
-- PART D. ROLLBACK (commented out on purpose). Payments stay as they are, and so does the sale guard.
-- =============================================================================================
-- DROP TRIGGER  IF EXISTS payment_a_appointment_limit_trg ON public."Payment";
-- DROP FUNCTION IF EXISTS public.payment_appointment_limit();
