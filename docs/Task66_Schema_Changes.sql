-- =============================================================================================
-- Task 66: automatic order flow after payment, and delivery by an employee.
--
-- WHAT THIS DOES (plain explanation for the supervisor)
--
-- Today every online spare part order waits at "Paid" until a staff member moves it on by hand.
-- After this change, at the moment the payment is confirmed:
--
--   Home delivery, total under Rs 5,000      goes straight to "Out for Delivery"
--   Home delivery, total Rs 5,000 or more    stays "Paid"; staff handle it by hand as today
--   Store pickup, any amount                 goes straight to "Ready for Pickup"
--   Motorbike reservation                    not affected
--
-- An employee whose role is named "Delivery" sees one shared list of the orders that are out for
-- delivery and presses Delivered. The order then becomes "Completed". An order that was fully
-- refunded is not in the list and cannot be marked delivered, so refunded goods are not handed over.
--
-- What is added: four small functions, one trigger and one view.
-- What is NOT changed: no table, no column, no status value, no constraint, no access policy and
-- no existing function. Orders that are already Paid or Processing are not touched, because the
-- trigger acts only on the change from "Pending Payment" to "Paid".
--
-- HOW TO RUN
--   1. Part A: read-only checks. Run each query on its own and look at the result.
--   2. Part B: the change. Run the whole part once. It is one transaction (all or nothing) and it
--      is safe to run again.
--   3. Admin Panel, Roles: add a role named exactly Delivery (choose its hourly rate) and give it
--      to the delivery employees. They also need a portal login.
--   4. Part C: checks after the change.
--   Part D is the rollback. It is commented out.
-- =============================================================================================


-- =============================================================================================
-- PART A. CHECKS BEFORE THE CHANGE (read only, run each query on its own)
-- =============================================================================================

-- A1. The live payment function. Expected: it sets "Status" = 'Paid' in an UPDATE of
--     "Online_Order", and it never reads "Status" again after that UPDATE.
SELECT pg_get_functiondef('public.finalize_online_order(integer, text, text)'::regprocedure);

-- A2. Triggers on the two tables. Expected: audit_online_order on "Online_Order"; the audit
--     trigger, payment_deduct_stock_trg and payment_deduct_stock_move_trg on "Payment".
SELECT tgrelid::regclass AS on_table, tgname, pg_get_triggerdef(oid) AS definition
FROM pg_trigger
WHERE NOT tgisinternal
  AND tgrelid IN ('public."Online_Order"'::regclass, 'public."Payment"'::regclass)
ORDER BY 1, 2;

-- A3. Who may read or change orders directly. Expected: one policy, admin_full_access, with
--     is_staff() in both columns.
SELECT policyname, cmd, roles, qual, with_check
FROM pg_policies
WHERE schemaname = 'public' AND tablename = 'Online_Order';

-- A4. Names used below that already exist. Expected: no rows the first time.
SELECT 'function' AS kind, proname::text AS name FROM pg_proc
WHERE pronamespace = 'public'::regnamespace
  AND proname IN ('auto_delivery_limit', 'auto_order_flow', 'is_delivery_employee', 'mark_order_delivered')
UNION ALL
SELECT 'view', table_name::text FROM information_schema.tables
WHERE table_schema = 'public' AND table_name = 'delivery_orders';


-- =============================================================================================
-- PART B. THE CHANGE (run the whole part; safe to run again)
-- =============================================================================================
BEGIN;

-- B1. The limit, in rupees. This is the ONLY place it is defined. To change it, edit the number
--     here and run this statement again. "Strictly under" is decided in B2 with the < sign.
CREATE OR REPLACE FUNCTION public.auto_delivery_limit()
RETURNS NUMERIC
LANGUAGE sql
IMMUTABLE
SET search_path = public
AS $$
    SELECT 5000::numeric;
$$;

-- B2. The automatic step. It only changes the status that is about to be saved, so it is part of
--     the same transaction as the payment: both are saved, or neither is.
--     It must never raise an error: finalize_online_order answers a raised error by cancelling
--     the order and refunding the customer.
--     SECURITY DEFINER so it can always read the limit, whoever saves the order.
CREATE OR REPLACE FUNCTION public.auto_order_flow()
RETURNS TRIGGER
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = public
AS $$
BEGIN
    IF NEW."FulfilmentMethod" = 'Pickup' THEN
        NEW."Status" := 'Ready for Pickup';
    ELSIF NEW."FulfilmentMethod" = 'Delivery'
          AND NEW."TotalAmount" < public.auto_delivery_limit() THEN
        NEW."Status" := 'Out for Delivery';
    END IF;
    RETURN NEW;      -- anything else stays Paid, for staff
END $$;

-- The WHEN line is what protects reservations, orders that are already Paid or Processing, the
-- staff buttons and cancellations: for all of those the function is not even called.
CREATE OR REPLACE TRIGGER auto_order_flow_trg
    BEFORE UPDATE OF "Status" ON public."Online_Order"
    FOR EACH ROW
    WHEN (OLD."Status" = 'Pending Payment'
          AND NEW."Status" = 'Paid'
          AND NEW."OrderType" = 'Parts')
    EXECUTE FUNCTION public.auto_order_flow();

-- B3. Is the signed-in user an employee with the delivery role? The role is recognised by its
--     name (a row in "Role"), so no new column is needed. Capital letters do not matter.
CREATE OR REPLACE FUNCTION public.is_delivery_employee()
RETURNS BOOLEAN
LANGUAGE sql
STABLE
SECURITY DEFINER
SET search_path = public
AS $$
    SELECT EXISTS (
        SELECT 1
        FROM public."Employee" e
        JOIN public."Role" r ON r."Role_ID" = e."Role_Role_ID"
        WHERE e."EmployeeID" = public.current_employee_id()
          AND LOWER(BTRIM(r."Role_Name")) = 'delivery');
$$;

-- B4. The shared delivery list. Empty for everyone who does not have the delivery role.
--     Same pattern as my_jobs: customer shown as first name and last initial. No email, prices,
--     payment details or audit columns. Fully refunded orders are left out; a partly refunded
--     order stays in the list, because some of its goods are still paid for.
CREATE OR REPLACE VIEW public.delivery_orders WITH (security_barrier = true) AS
SELECT o."OrderID"          AS order_id,
       (c."FirstName" || ' ' || UPPER(LEFT(c."LastName", 1)) || '.') AS customer_name,
       o."DeliveryStreet"   AS delivery_street,
       o."DeliveryTown"     AS delivery_town,
       o."DeliveryPostCode" AS delivery_post_code,
       o."DeliveryPhone"    AS delivery_phone,
       o."EstimatedDate"    AS estimated_date,
       (SELECT STRING_AGG(i."ItemDescription" || ' x' || i."Quantity"::text, ', '
                          ORDER BY i."OrderItemID")
          FROM public."Online_Order_Item" i
         WHERE i."Online_Order_OrderID" = o."OrderID") AS items
FROM public."Online_Order" o
JOIN public."Customer" c ON c."CustomerID" = o."Customer_CustomerID"
WHERE o."Status" = 'Out for Delivery'
  AND o."OrderType" = 'Parts'
  AND o."FulfilmentMethod" = 'Delivery'
  AND NOT (o."RefundedAmount" > 0 AND o."RefundedAmount" >= o."TotalAmount")
  AND (SELECT public.is_delivery_employee());

-- B5. The Delivered button. Returns TRUE when the order became Completed; otherwise it raises one
--     of: NOT_EMPLOYEE, NOT_DELIVERY_STAFF, ORDER_NOT_FOUND, NOT_OUT_FOR_DELIVERY,
--     ORDER_REFUNDED (the order is out for delivery but was fully refunded).
--     FOR UPDATE makes two people pressing at the same moment queue up: the first succeeds and
--     the second gets NOT_OUT_FOR_DELIVERY. The audit trigger writes the employee's email.
CREATE OR REPLACE FUNCTION public.mark_order_delivered(p_order_id INTEGER)
RETURNS BOOLEAN
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = public
AS $$
DECLARE
    v_order RECORD;
BEGIN
    IF public.current_employee_id() IS NULL THEN RAISE EXCEPTION 'NOT_EMPLOYEE'; END IF;
    IF NOT public.is_delivery_employee() THEN RAISE EXCEPTION 'NOT_DELIVERY_STAFF'; END IF;

    SELECT "Status", "OrderType", "FulfilmentMethod", "RefundedAmount", "TotalAmount" INTO v_order
    FROM public."Online_Order" WHERE "OrderID" = p_order_id FOR UPDATE;
    IF NOT FOUND THEN RAISE EXCEPTION 'ORDER_NOT_FOUND'; END IF;

    IF v_order."Status" <> 'Out for Delivery'
       OR v_order."OrderType" <> 'Parts'
       OR v_order."FulfilmentMethod" <> 'Delivery' THEN
        RAISE EXCEPTION 'NOT_OUT_FOR_DELIVERY';
    END IF;
    IF v_order."RefundedAmount" > 0 AND v_order."RefundedAmount" >= v_order."TotalAmount" THEN
        RAISE EXCEPTION 'ORDER_REFUNDED';
    END IF;

    UPDATE public."Online_Order" SET "Status" = 'Completed' WHERE "OrderID" = p_order_id;
    RETURN TRUE;
END $$;

-- B6. Who may use them. Never anonymous visitors. The trigger function cannot be called directly.
REVOKE ALL ON FUNCTION public.auto_order_flow()             FROM PUBLIC, anon, authenticated;
REVOKE ALL ON FUNCTION public.auto_delivery_limit()         FROM PUBLIC, anon;
REVOKE ALL ON FUNCTION public.is_delivery_employee()        FROM PUBLIC, anon;
REVOKE ALL ON FUNCTION public.mark_order_delivered(INTEGER) FROM PUBLIC, anon;
GRANT EXECUTE ON FUNCTION public.auto_delivery_limit()         TO authenticated;
GRANT EXECUTE ON FUNCTION public.is_delivery_employee()        TO authenticated;
GRANT EXECUTE ON FUNCTION public.mark_order_delivered(INTEGER) TO authenticated;

REVOKE ALL ON public.delivery_orders FROM PUBLIC, anon, authenticated;
GRANT SELECT ON public.delivery_orders TO authenticated;

COMMIT;

-- Make the new view and functions visible to the API straight away.
NOTIFY pgrst, 'reload schema';


-- =============================================================================================
-- PART C. CHECKS AFTER THE CHANGE
-- =============================================================================================

-- C1. Read only. Expected: one row, enabled = O.
SELECT tgname, tgenabled AS enabled, pg_get_triggerdef(oid) AS definition
FROM pg_trigger WHERE tgname = 'auto_order_flow_trg';

-- C2. Read only. Expected: the role Delivery and how many of its employees have a portal login.
SELECT r."Role_Name", COUNT(e."EmployeeID") AS employees, COUNT(e."AuthUserID") AS with_login
FROM public."Role" r
LEFT JOIN public."Employee" e ON e."Role_Role_ID" = r."Role_ID"
WHERE LOWER(BTRIM(r."Role_Name")) = 'delivery'
GROUP BY r."Role_Name";

-- C3. OPTIONAL test of every rule. It creates test orders and then ALWAYS ends with an error on
--     purpose, so everything is undone and the result is shown as the error text. Every line
--     must say ok. No stock or payment is touched. Order numbers are not reused, so the next
--     real order number skips by the number of test orders.
--     To run it, remove the two comment marks around the block.
/*
DO $$
DECLARE
    v_customer INTEGER;
    v_bike     INTEGER;
    v_id       INTEGER;
    v_got      TEXT;
    v_result   TEXT := '';
    t          RECORD;
BEGIN
    SELECT "CustomerID" INTO v_customer FROM public."Customer" ORDER BY 1 LIMIT 1;
    SELECT b."NB_ID" INTO v_bike FROM public."New_MotorBike" b
     WHERE NOT EXISTS (SELECT 1 FROM public."Online_Order" o
                        WHERE o."New_MotorBike_NB_ID" = b."NB_ID"
                          AND o."Status" IN ('Paid', 'Completed'))
     ORDER BY 1 LIMIT 1;

    FOR t IN SELECT * FROM (VALUES
        ('Parts',       'Delivery', public.auto_delivery_limit() - 0.01, 'Out for Delivery'),
        ('Parts',       'Delivery', public.auto_delivery_limit(),        'Paid'),
        ('Parts',       'Delivery', public.auto_delivery_limit() + 0.01, 'Paid'),
        ('Parts',       'Pickup',   100.00,                              'Ready for Pickup'),
        ('Parts',       'Pickup',   public.auto_delivery_limit() * 2,    'Ready for Pickup'),
        ('Reservation', 'Pickup',   100.00,                              'Paid')
    ) AS x(kind, fulfilment, total, expected)
    LOOP
        IF t.kind = 'Reservation' AND v_bike IS NULL THEN
            v_result := v_result || E'\nskipped: no free motorbike for the reservation test';
            CONTINUE;
        END IF;
        INSERT INTO public."Online_Order"
            ("Customer_CustomerID", "OrderType", "FulfilmentMethod", "TotalAmount",
             "DeliveryStreet", "DeliveryTown", "DeliveryPhone",
             "New_MotorBike_NB_ID", "BikeDescription", "BikePrice", "ReservedUntil")
        VALUES
            (v_customer, t.kind, t.fulfilment, t.total,
             CASE WHEN t.fulfilment = 'Delivery' THEN 'Test street' END,
             CASE WHEN t.fulfilment = 'Delivery' THEN 'Test town' END,
             CASE WHEN t.fulfilment = 'Delivery' THEN '50000000' END,
             CASE WHEN t.kind = 'Reservation' THEN v_bike END,
             CASE WHEN t.kind = 'Reservation' THEN 'Test bike' END,
             CASE WHEN t.kind = 'Reservation' THEN 1000 END,
             CASE WHEN t.kind = 'Reservation' THEN CURRENT_DATE + 7 END)
        RETURNING "OrderID" INTO v_id;

        UPDATE public."Online_Order" SET "Status" = 'Paid', "PaidAt" = now() WHERE "OrderID" = v_id;
        SELECT "Status" INTO v_got FROM public."Online_Order" WHERE "OrderID" = v_id;
        v_result := v_result || E'\n' || CASE WHEN v_got = t.expected THEN 'ok' ELSE 'WRONG' END
                    || ': ' || t.kind || ', ' || t.fulfilment || ', Rs ' || t.total::text
                    || ' became ' || v_got;
    END LOOP;

    RAISE EXCEPTION 'TEST RESULT (everything was undone):%', v_result;
END $$;
*/


-- =============================================================================================
-- PART D. ROLLBACK (commented out on purpose)
--
-- To pause only the automatic step and keep the delivery list, run just the first statement.
-- Orders already moved keep their status; staff finish them with the normal Admin Panel buttons.
-- =============================================================================================
-- DROP TRIGGER  IF EXISTS auto_order_flow_trg ON public."Online_Order";
--
-- DROP FUNCTION IF EXISTS public.auto_order_flow();
-- DROP FUNCTION IF EXISTS public.mark_order_delivered(INTEGER);
-- DROP VIEW     IF EXISTS public.delivery_orders;
-- DROP FUNCTION IF EXISTS public.is_delivery_employee();
-- DROP FUNCTION IF EXISTS public.auto_delivery_limit();
-- NOTIFY pgrst, 'reload schema';
