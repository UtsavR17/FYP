-- =============================================================================================
-- A sale can never be paid more than its total
--
-- The gap: the Admin Panel reads the balance of a sale, checks the amount, and saves the payment in
-- a second step. When two people pay the same sale at the same moment (an admin and a sales person,
-- or two admins), both checks can pass and the sale is overpaid.
--
-- The fix: a trigger on "Payment". It locks the sale, so that two payments of one sale take turns,
-- adds up what is really paid, and refuses the payment when the total would be passed. It covers
-- every way a payment is saved: Admin Panel, Employee Portal and online.
--
-- What does not change: payments that are already saved (also on a sale that is overpaid today),
-- payments of appointments and of online parts orders, and the functions of Tasks 66 to 70.
--
-- How to run it: the checks of Part A, then Part B once as a whole, then the checks of Part C.
-- Safe to run twice. Rollback: Part D.
-- =============================================================================================


-- =============================================================================================
-- PART A. CHECKS BEFORE (read only, run them one by one)
-- =============================================================================================

-- A1. The triggers on "Payment" today. Expected: audit_payment, payment_deduct_stock_move_trg and
--     payment_deduct_stock_trg. (payment_a_sale_limit_trg is there only when Part B already ran.)
SELECT tgname, tgenabled AS enabled
FROM pg_trigger WHERE NOT tgisinternal AND tgrelid = 'public."Payment"'::regclass
ORDER BY tgname;

-- A2. Sales that are overpaid today. Expected: no rows. Any row stays as it is and does not stop
--     Part B: an admin can lower or delete a payment of that sale in the Admin Panel.
SELECT s."SaleID" AS sale, s."TotalAmount" AS total, SUM(p."AmountPaid") AS paid
FROM public."Sale" s JOIN public."Payment" p ON p."Sale_SaleID" = s."SaleID"
GROUP BY s."SaleID", s."TotalAmount"
HAVING SUM(p."AmountPaid") > s."TotalAmount"
ORDER BY s."SaleID";


-- =============================================================================================
-- PART B. THE CHANGE (run it once, as a whole)
-- =============================================================================================
BEGIN;

-- Raises SALE_OVERPAID with a sentence for the page in the detail. It is an ordinary
-- raise_exception, so finalize_online_order still turns it into a refund.
CREATE OR REPLACE FUNCTION public.payment_sale_limit()
RETURNS trigger
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = public
AS $$
DECLARE
    v_total NUMERIC;
    v_left  NUMERIC;
BEGIN
    -- A payment that stays on its sale may always keep or lower its amount. So the date or the
    -- method of a payment can still be corrected on a sale that was overpaid in the past.
    IF TG_OP = 'UPDATE' AND NEW."Sale_SaleID" IS NOT DISTINCT FROM OLD."Sale_SaleID"
       AND NEW."AmountPaid" <= OLD."AmountPaid" THEN
        RETURN NEW;
    END IF;

    -- The same lock as the stock trigger. A second payment of this sale waits here until the first
    -- one is saved, and the sum below then includes it.
    SELECT "TotalAmount" INTO v_total
    FROM public."Sale" WHERE "SaleID" = NEW."Sale_SaleID" FOR NO KEY UPDATE;
    IF NOT FOUND THEN RETURN NEW; END IF;      -- cannot happen: the foreign key refused it already

    SELECT v_total - COALESCE(SUM("AmountPaid"), 0) INTO v_left
    FROM public."Payment"
    WHERE "Sale_SaleID" = NEW."Sale_SaleID" AND "PaymentID" IS DISTINCT FROM NEW."PaymentID";

    IF NEW."AmountPaid" > v_left THEN
        RAISE EXCEPTION 'SALE_OVERPAID' USING DETAIL = CASE
            WHEN v_left <= 0 THEN 'This sale is already fully paid.'
            ELSE format('Only Rs. %s is left to pay on this sale.', to_char(v_left, 'FM999,999,990.00')) END;
    END IF;
    RETURN NEW;
END $$;

-- Only the trigger uses it: nobody can call it directly.
REVOKE ALL ON FUNCTION public.payment_sale_limit() FROM PUBLIC, anon, authenticated, service_role;

-- AFTER, not BEFORE: Postgres checks the access rules (row level security) between the two. A user
-- who may not save payments is then refused before this trigger can say anything about the sale. A
-- BEFORE trigger would tell any signed-in customer the balance of any sale.
-- The "a" in the name makes it run before the stock triggers. A refused payment undoes everything.
DROP TRIGGER IF EXISTS payment_a_sale_limit_trg ON public."Payment";
CREATE TRIGGER payment_a_sale_limit_trg
    AFTER INSERT OR UPDATE OF "AmountPaid", "Sale_SaleID" ON public."Payment"
    FOR EACH ROW
    WHEN (NEW."Sale_SaleID" IS NOT NULL)
    EXECUTE FUNCTION public.payment_sale_limit();

COMMIT;


-- =============================================================================================
-- PART C. CHECKS AFTER
-- =============================================================================================

-- C1. Read only. Expected: one row, enabled = O, anon = false, signed_in = false,
--     and the definition starts with CREATE TRIGGER payment_a_sale_limit_trg AFTER INSERT.
SELECT t.tgname, t.tgenabled AS enabled,
       has_function_privilege('anon', t.tgfoid, 'EXECUTE')          AS anon,
       has_function_privilege('authenticated', t.tgfoid, 'EXECUTE') AS signed_in,
       pg_get_triggerdef(t.oid) AS definition
FROM pg_trigger t
WHERE t.tgrelid = 'public."Payment"'::regclass AND t.tgname = 'payment_a_sale_limit_trg';

-- C2. Self test. It makes a small sale for an existing customer, pays it, and undoes everything.
--     Expected: an ERROR that starts with "TEST RESULT (everything was undone)" and 5 lines "ok".
--     A line with WRONG is a problem: send me the whole text. Only id numbers are used up.
DO $$
DECLARE
    v_sale INTEGER;
    v_pay  INTEGER;
    v_got  TEXT;
    v_out  TEXT := '';
BEGIN
    INSERT INTO public."Sale" ("SaleDate", "TotalAmount", "Customer_CustomerID", "SaleType")
    SELECT CURRENT_DATE, 1000, MIN("CustomerID"), 'Spare Part' FROM public."Customer"
    RETURNING "SaleID" INTO v_sale;

    INSERT INTO public."Payment" ("PaymentDate", "AmountPaid", "PaymentMethod", "PaymentType", "Sale_SaleID")
    VALUES (CURRENT_DATE, 200, 'Cash', 'Deposit', v_sale) RETURNING "PaymentID" INTO v_pay;
    v_out := v_out || E'\nok: a deposit of 200 on 1000 was saved';

    BEGIN
        INSERT INTO public."Payment" ("PaymentDate", "AmountPaid", "PaymentMethod", "PaymentType", "Sale_SaleID")
        VALUES (CURRENT_DATE, 800.01, 'Cash', 'Instalment', v_sale);
        v_got := 'accepted';
    EXCEPTION WHEN raise_exception THEN GET STACKED DIAGNOSTICS v_got = PG_EXCEPTION_DETAIL; END;
    v_out := v_out || E'\n' || CASE WHEN v_got = 'Only Rs. 800.00 is left to pay on this sale.'
        THEN 'ok' ELSE 'WRONG' END || ': one cent too much gave ' || v_got;

    INSERT INTO public."Payment" ("PaymentDate", "AmountPaid", "PaymentMethod", "PaymentType", "Sale_SaleID")
    VALUES (CURRENT_DATE, 800, 'Card', 'Full Payment', v_sale);
    v_out := v_out || E'\nok: the exact balance was saved';

    BEGIN
        UPDATE public."Payment" SET "AmountPaid" = 201 WHERE "PaymentID" = v_pay;
        v_got := 'accepted';
    EXCEPTION WHEN raise_exception THEN GET STACKED DIAGNOSTICS v_got = PG_EXCEPTION_DETAIL; END;
    v_out := v_out || E'\n' || CASE WHEN v_got = 'Only Rs. 200.00 is left to pay on this sale.'
        THEN 'ok' ELSE 'WRONG' END || ': raising the deposit gave ' || v_got;

    UPDATE public."Payment" SET "AmountPaid" = 150, "PaymentMethod" = 'Card' WHERE "PaymentID" = v_pay;
    v_out := v_out || E'\nok: lowering the deposit was saved';

    RAISE EXCEPTION 'TEST RESULT (everything was undone):%', v_out;
END $$;

-- C3. OPTIONAL: two payments at the same moment. Nothing is saved. Open two tabs of the SQL Editor.
--     1. In both tabs, replace 0 (after "SaleID" =) with the number of one unpaid MOTORBIKE sale.
--     2. Run tab 1. While it still runs (20 seconds), run tab 2.
--     Expected in tab 2, after about 3 seconds: "canceling statement due to lock timeout". That
--     shows that the second payment waits for the first one.
--
--     Tab 1:
/*
DO $$ BEGIN
    INSERT INTO public."Payment" ("PaymentDate", "AmountPaid", "PaymentMethod", "PaymentType", "Sale_SaleID")
    SELECT CURRENT_DATE, 1, 'Cash', 'Deposit', "SaleID" FROM public."Sale" WHERE "SaleID" = 0;
    PERFORM pg_sleep(20);
    RAISE EXCEPTION 'TAB 1 DONE (nothing was saved)';
END $$;
*/
--     Tab 2:
/*
DO $$ BEGIN
    SET LOCAL lock_timeout = '3s';
    INSERT INTO public."Payment" ("PaymentDate", "AmountPaid", "PaymentMethod", "PaymentType", "Sale_SaleID")
    SELECT CURRENT_DATE, 1, 'Cash', 'Deposit', "SaleID" FROM public."Sale" WHERE "SaleID" = 0;
    RAISE EXCEPTION 'WRONG: tab 2 did not wait (nothing was saved)';
END $$;
*/


-- =============================================================================================
-- PART D. ROLLBACK (commented out on purpose). Payments stay as they are.
-- =============================================================================================
-- DROP TRIGGER  IF EXISTS payment_a_sale_limit_trg ON public."Payment";
-- DROP FUNCTION IF EXISTS public.payment_sale_limit();
