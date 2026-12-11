-- =============================================================================
-- SALES: SPARE-PART SALES (stock is deducted when the FIRST PAYMENT is recorded)
-- Run in the Supabase SQL Editor, one numbered section at a time, in order.
-- Nothing here touches the Client Side code. Existing motorcycle sales keep working:
-- every existing Sale row becomes SaleType 'Motorcycle'.
--
-- Stock rule implemented here:
--   * Saving a spare-part sale checks that the stock is available but does NOT change it.
--   * The first Payment recorded for the sale deducts the stock, exactly once, in the
--     same transaction as the payment. If the stock is no longer there, the payment is
--     refused with a clear message and nothing is saved.
--   * Deleting a spare-part sale returns the stock only if it was already deducted.
-- =============================================================================


-- =============================================================================
-- SECTION 0. READ-ONLY CHECK (run first, changes nothing)
-- Lists every function and view that mentions the Sale table. Expected: the
-- reservation and checkout functions and the my_orders view. None of them may
-- depend on New_MotorBike_NB_ID being NOT NULL for a spare-part sale, because
-- they only ever see Motorcycle sales. Send me the list if anything looks odd.
-- Also lists existing triggers on Payment, so the new one does not clash.
-- =============================================================================
SELECT p.proname AS name, 'function' AS kind
FROM pg_proc p
JOIN pg_namespace n ON n.oid = p.pronamespace
WHERE n.nspname = 'public' AND p.prokind = 'f'
  AND pg_get_functiondef(p.oid) ILIKE '%Sale%'
UNION ALL
SELECT viewname::text, 'view'
FROM pg_views
WHERE schemaname = 'public' AND definition ILIKE '%Sale%'
UNION ALL
SELECT tgname::text, 'trigger on Payment'
FROM pg_trigger
WHERE tgrelid = 'public."Payment"'::regclass AND NOT tgisinternal
ORDER BY 2, 1;


-- =============================================================================
-- SECTION 1. SALE: add the sale type, allow "no motorbike" for spare-part sales
-- Existing rows all have a bike, so they pass the new checks as 'Motorcycle'.
-- UNIQUE on New_MotorBike_NB_ID stays: PostgreSQL treats NULLs as distinct, so
-- many spare-part sales (bike NULL) are allowed, and one bike is still sold once.
-- StockDeducted records whether this spare-part sale has already taken its stock,
-- so stock can never be taken twice, even if payments are later deleted and re-entered.
-- =============================================================================
ALTER TABLE public."Sale"
    ADD COLUMN IF NOT EXISTS "SaleType" VARCHAR(20) NOT NULL DEFAULT 'Motorcycle';

ALTER TABLE public."Sale"
    ADD COLUMN IF NOT EXISTS "StockDeducted" BOOLEAN NOT NULL DEFAULT FALSE;

ALTER TABLE public."Sale"
    ALTER COLUMN "New_MotorBike_NB_ID" DROP NOT NULL;

ALTER TABLE public."Sale"
    DROP CONSTRAINT IF EXISTS "Sale_type_check";
ALTER TABLE public."Sale"
    ADD CONSTRAINT "Sale_type_check"
    CHECK ("SaleType" IN ('Motorcycle', 'Spare Part'));

ALTER TABLE public."Sale"
    DROP CONSTRAINT IF EXISTS "Sale_type_bike_check";
ALTER TABLE public."Sale"
    ADD CONSTRAINT "Sale_type_bike_check"
    CHECK (
        ("SaleType" = 'Motorcycle' AND "New_MotorBike_NB_ID" IS NOT NULL)
        OR
        ("SaleType" = 'Spare Part' AND "New_MotorBike_NB_ID" IS NULL)
    );

ALTER TABLE public."Sale"
    DROP CONSTRAINT IF EXISTS "Sale_stock_deducted_check";
ALTER TABLE public."Sale"
    ADD CONSTRAINT "Sale_stock_deducted_check"
    CHECK ("StockDeducted" = FALSE OR "SaleType" = 'Spare Part');


-- =============================================================================
-- SECTION 2. SALE_ITEM: the lines of a spare-part sale
-- Mirrors Online_Order_Item (stock row, description snapshot, quantity, unit
-- price) and adds the warranty chosen for this sale. Price, description and
-- warranty are snapshots: later changes to Stock never rewrite a past sale.
-- RESTRICT on both keys: a sale with lines can only be removed through
-- delete_spare_part_sale, and a stock row that was sold cannot be deleted.
-- =============================================================================
CREATE TABLE IF NOT EXISTS public."Sale_Item" (
    "SaleItemID"      INTEGER       GENERATED ALWAYS AS IDENTITY,
    "Sale_SaleID"     INTEGER       NOT NULL,
    "Stock_Stock_ID"  INTEGER       NOT NULL,
    "ItemDescription" VARCHAR(150)  NOT NULL,
    "Quantity"        INTEGER       NOT NULL,
    "UnitPrice"       NUMERIC(10,2) NOT NULL,
    "Warranty_Months" INTEGER       NOT NULL DEFAULT 0,
    "Date_Created"    TIMESTAMPTZ   NOT NULL DEFAULT NOW(),
    "Created_By"      VARCHAR(100)  NOT NULL DEFAULT 'system',
    "Date_Updated"    TIMESTAMPTZ,
    "Updated_By"      VARCHAR(100),

    CONSTRAINT "Sale_Item_PK" PRIMARY KEY ("SaleItemID"),
    CONSTRAINT "Sale_Item_Sale_FK" FOREIGN KEY ("Sale_SaleID")
        REFERENCES public."Sale" ("SaleID") ON DELETE RESTRICT,
    CONSTRAINT "Sale_Item_Stock_FK" FOREIGN KEY ("Stock_Stock_ID")
        REFERENCES public."Stock" ("Stock_ID") ON DELETE RESTRICT,
    CONSTRAINT "Sale_Item_quantity_check" CHECK ("Quantity" > 0),
    CONSTRAINT "Sale_Item_price_check" CHECK ("UnitPrice" >= 0),
    CONSTRAINT "Sale_Item_warranty_check" CHECK ("Warranty_Months" BETWEEN 0 AND 120),
    CONSTRAINT "Sale_Item_one_line_per_stock" UNIQUE ("Sale_SaleID", "Stock_Stock_ID")
);

CREATE INDEX IF NOT EXISTS "Sale_Item_stock_idx" ON public."Sale_Item" ("Stock_Stock_ID");

CREATE OR REPLACE TRIGGER audit_sale_item
    BEFORE INSERT OR UPDATE ON public."Sale_Item"
    FOR EACH ROW EXECUTE FUNCTION set_audit_fields();

ALTER TABLE public."Sale_Item" ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON public."Sale_Item" FROM PUBLIC, anon;
GRANT SELECT, INSERT, UPDATE, DELETE ON public."Sale_Item" TO authenticated;

DROP POLICY IF EXISTS "admin_full_access" ON public."Sale_Item";
CREATE POLICY "admin_full_access" ON public."Sale_Item"
    FOR ALL TO authenticated
    USING (public.is_staff())
    WITH CHECK (public.is_staff());


-- =============================================================================
-- SECTION 3. FUNCTIONS AND TRIGGER (one transaction each: all or nothing)
-- The two functions run as the signed-in staff member (SECURITY INVOKER), so Row
-- Level Security still applies and the audit columns record the staff email.
-- is_staff() is checked again inside as a second lock. Not callable by anon.
-- =============================================================================

-- 3.1 Label used for the ItemDescription snapshot: 'Name (Brand) [Size]'
CREATE OR REPLACE FUNCTION public.sale_item_label(p_name text, p_brand text, p_size text)
RETURNS text
LANGUAGE sql
IMMUTABLE
SET search_path = public
AS $fn$
    SELECT p_name
        || CASE WHEN nullif(btrim(p_brand), '') IS NOT NULL
                THEN ' (' || btrim(p_brand) || ')' ELSE '' END
        || CASE WHEN nullif(btrim(p_size), '') IS NOT NULL
                THEN ' [' || btrim(p_size) || ']' ELSE '' END
$fn$;


-- 3.2 Record a spare-part sale. Does NOT change stock.
-- p_items: [{"stock_id":5,"quantity":2,"warranty_months":6,"expected_price":120.00}, ...]
-- The price charged is ALWAYS the current Stock.S_Price. expected_price is only the
-- price the admin saw on screen: if it differs, the sale is refused so the admin
-- never charges a different amount from the one displayed.
-- Quantity is checked against current stock as an early warning. It is checked again,
-- under lock, when the first payment is recorded (section 3.3).
CREATE OR REPLACE FUNCTION public.record_spare_part_sale(
    p_customer_id integer,
    p_employee_id integer,
    p_sale_date   date,
    p_items       jsonb
)
RETURNS integer
LANGUAGE plpgsql
SET search_path = public
AS $fn$
DECLARE
    v_line    record;
    v_total   numeric(10,2) := 0;
    v_sale_id integer;
    v_desc    text;
BEGIN
    IF NOT public.is_staff() THEN
        RAISE EXCEPTION 'Not authorised.' USING ERRCODE = '42501';
    END IF;

    IF p_sale_date IS NULL THEN
        RAISE EXCEPTION 'Sale date is required.';
    END IF;
    IF p_items IS NULL OR jsonb_typeof(p_items) <> 'array' OR jsonb_array_length(p_items) = 0 THEN
        RAISE EXCEPTION 'Add at least one spare part.';
    END IF;
    IF jsonb_array_length(p_items) > 50 THEN
        RAISE EXCEPTION 'A sale can have at most 50 spare-part lines.';
    END IF;
    IF NOT EXISTS (SELECT 1 FROM "Customer" WHERE "CustomerID" = p_customer_id) THEN
        RAISE EXCEPTION 'Customer not found.';
    END IF;
    IF p_employee_id IS NOT NULL
       AND NOT EXISTS (SELECT 1 FROM "Employee" WHERE "EmployeeID" = p_employee_id) THEN
        RAISE EXCEPTION 'Salesperson not found.';
    END IF;

    IF EXISTS (
        SELECT 1
        FROM jsonb_to_recordset(p_items)
             AS x(stock_id integer, quantity integer, warranty_months integer, expected_price numeric)
        WHERE x.stock_id IS NULL
           OR x.quantity IS NULL OR x.quantity < 1
           OR x.warranty_months IS NULL OR x.warranty_months NOT BETWEEN 0 AND 120
           OR x.expected_price IS NULL OR x.expected_price < 0
    ) THEN
        RAISE EXCEPTION 'Every line needs a part, a quantity of at least 1, a warranty of 0 to 120 months and a price.';
    END IF;

    IF (SELECT count(*) <> count(DISTINCT x.stock_id)
        FROM jsonb_to_recordset(p_items) AS x(stock_id integer)) THEN
        RAISE EXCEPTION 'The same part appears on two lines. Combine them into one line.';
    END IF;

    -- Validate against current data and add up the total from the catalogue price.
    FOR v_line IN
        SELECT x.stock_id, x.quantity, x.expected_price,
               s."Stock_ID" AS found_id, s."QOH" AS qoh, s."S_Price" AS price,
               sp."SP_name" AS sp_name, b."Brand_Name" AS brand_name, s."Size" AS size
        FROM jsonb_to_recordset(p_items)
             AS x(stock_id integer, quantity integer, warranty_months integer, expected_price numeric)
        LEFT JOIN "Stock" s        ON s."Stock_ID" = x.stock_id
        LEFT JOIN "Spare_Parts" sp ON sp."SP_id" = s."Spare_Parts_SP_id"
        LEFT JOIN "Brand" b        ON b."Brand_ID" = s."Brand_Brand_ID"
        ORDER BY x.stock_id
    LOOP
        IF v_line.found_id IS NULL THEN
            RAISE EXCEPTION 'Stock record % no longer exists. Reload the form.', v_line.stock_id;
        END IF;
        v_desc := public.sale_item_label(v_line.sp_name, v_line.brand_name, v_line.size);
        IF v_line.price <> v_line.expected_price THEN
            RAISE EXCEPTION 'The price of % changed to Rs. %. Reload the form and check the total.',
                v_desc, to_char(v_line.price, 'FM999,999,990.00');
        END IF;
        IF v_line.qoh < v_line.quantity THEN
            RAISE EXCEPTION 'Only % of % in stock (requested %).', v_line.qoh, v_desc, v_line.quantity;
        END IF;
        v_total := v_total + v_line.price * v_line.quantity;
    END LOOP;

    INSERT INTO "Sale" ("SaleDate", "TotalAmount", "Customer_CustomerID",
                        "New_MotorBike_NB_ID", "Employee_EmployeeID", "SaleType")
    VALUES (p_sale_date, v_total, p_customer_id, NULL, p_employee_id, 'Spare Part')
    RETURNING "SaleID" INTO v_sale_id;

    INSERT INTO "Sale_Item" ("Sale_SaleID", "Stock_Stock_ID", "ItemDescription",
                             "Quantity", "UnitPrice", "Warranty_Months")
    SELECT v_sale_id, x.stock_id,
           left(public.sale_item_label(sp."SP_name", b."Brand_Name", s."Size"), 150),
           x.quantity, s."S_Price", x.warranty_months
    FROM jsonb_to_recordset(p_items)
         AS x(stock_id integer, quantity integer, warranty_months integer)
    JOIN "Stock" s        ON s."Stock_ID" = x.stock_id
    JOIN "Spare_Parts" sp ON sp."SP_id" = s."Spare_Parts_SP_id"
    JOIN "Brand" b        ON b."Brand_ID" = s."Brand_Brand_ID";

    RETURN v_sale_id;
END;
$fn$;


-- 3.3 Deduct stock when the first payment of a spare-part sale is recorded.
-- SECURITY DEFINER so it never fails for payments written by other roles (for example the
-- shop's reservation deposit function): it only reads the Sale type and returns at once for
-- anything that is not a Spare Part sale. Spare-part payments can only be created by staff (RLS on Payment).
-- Fires AFTER INSERT on Payment, and also when a payment is moved onto another sale, inside the payment's own transaction. If the stock is
-- not there any more the exception cancels the payment too, so there is never a payment
-- without its stock movement. Motorcycle sales, appointment payments and online-order
-- payments return immediately and are not affected.
-- FOR NO KEY UPDATE (not FOR UPDATE) on Sale: two people paying the same sale at the
-- same moment queue up instead of deadlocking. The second one then sees
-- StockDeducted = true and does nothing.
CREATE OR REPLACE FUNCTION public.payment_deduct_stock()
RETURNS trigger
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = public
AS $fn$
DECLARE
    v_type text;
    v_done boolean;
    v_line record;
BEGIN
    SELECT "SaleType", "StockDeducted" INTO v_type, v_done
    FROM "Sale" WHERE "SaleID" = NEW."Sale_SaleID"
    FOR NO KEY UPDATE;

    IF NOT FOUND OR v_type <> 'Spare Part' OR v_done THEN
        RETURN NEW;
    END IF;

    PERFORM 1
    FROM "Stock"
    WHERE "Stock_ID" IN (SELECT "Stock_Stock_ID" FROM "Sale_Item" WHERE "Sale_SaleID" = NEW."Sale_SaleID")
    ORDER BY "Stock_ID"
    FOR UPDATE;

    FOR v_line IN
        SELECT i."ItemDescription" AS descr, i."Quantity" AS qty, s."QOH" AS qoh
        FROM "Sale_Item" i
        JOIN "Stock" s ON s."Stock_ID" = i."Stock_Stock_ID"
        WHERE i."Sale_SaleID" = NEW."Sale_SaleID"
        ORDER BY i."Stock_Stock_ID"
    LOOP
        IF v_line.qoh < v_line.qty THEN
            RAISE EXCEPTION 'Payment not recorded: only % of % left in stock but this sale needs %. Delete this sale and enter a new one with the quantity available.',
                v_line.qoh, v_line.descr, v_line.qty;
        END IF;
    END LOOP;

    UPDATE "Stock" s
    SET "QOH" = s."QOH" - i."Quantity"
    FROM "Sale_Item" i
    WHERE i."Sale_SaleID" = NEW."Sale_SaleID"
      AND s."Stock_ID" = i."Stock_Stock_ID";

    UPDATE "Sale" SET "StockDeducted" = TRUE WHERE "SaleID" = NEW."Sale_SaleID";

    RETURN NEW;
END;
$fn$;

DROP TRIGGER IF EXISTS payment_deduct_stock_trg ON public."Payment";
CREATE TRIGGER payment_deduct_stock_trg
    AFTER INSERT ON public."Payment"
    FOR EACH ROW
    WHEN (NEW."Sale_SaleID" IS NOT NULL)
    EXECUTE FUNCTION public.payment_deduct_stock();

DROP TRIGGER IF EXISTS payment_deduct_stock_move_trg ON public."Payment";
CREATE TRIGGER payment_deduct_stock_move_trg
    AFTER UPDATE OF "Sale_SaleID" ON public."Payment"
    FOR EACH ROW
    WHEN (NEW."Sale_SaleID" IS NOT NULL AND NEW."Sale_SaleID" IS DISTINCT FROM OLD."Sale_SaleID")
    EXECUTE FUNCTION public.payment_deduct_stock();


-- 3.4 Delete a spare-part sale. Refused when payments exist.
-- Returns the stock only if it was already deducted (a payment was recorded earlier
-- and later deleted). An unpaid sale never took stock, so nothing is returned.
CREATE OR REPLACE FUNCTION public.delete_spare_part_sale(p_sale_id integer)
RETURNS void
LANGUAGE plpgsql
SET search_path = public
AS $fn$
DECLARE
    v_type text;
    v_done boolean;
BEGIN
    IF NOT public.is_staff() THEN
        RAISE EXCEPTION 'Not authorised.' USING ERRCODE = '42501';
    END IF;

    SELECT "SaleType", "StockDeducted" INTO v_type, v_done
    FROM "Sale" WHERE "SaleID" = p_sale_id FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'Sale not found.';
    END IF;
    IF v_type <> 'Spare Part' THEN
        RAISE EXCEPTION 'This is not a spare-part sale.';
    END IF;
    IF EXISTS (SELECT 1 FROM "Payment" WHERE "Sale_SaleID" = p_sale_id) THEN
        RAISE EXCEPTION 'This sale has payments. Delete the payments first.';
    END IF;

    IF v_done THEN
        PERFORM 1
        FROM "Stock"
        WHERE "Stock_ID" IN (SELECT "Stock_Stock_ID" FROM "Sale_Item" WHERE "Sale_SaleID" = p_sale_id)
        ORDER BY "Stock_ID"
        FOR UPDATE;

        UPDATE "Stock" s
        SET "QOH" = s."QOH" + i."Quantity"
        FROM "Sale_Item" i
        WHERE i."Sale_SaleID" = p_sale_id
          AND s."Stock_ID" = i."Stock_Stock_ID";
    END IF;

    DELETE FROM "Sale_Item" WHERE "Sale_SaleID" = p_sale_id;
    DELETE FROM "Sale" WHERE "SaleID" = p_sale_id;
END;
$fn$;


-- 3.5 Permissions: signed-in users only (the functions themselves then require staff).
REVOKE ALL ON FUNCTION public.sale_item_label(text, text, text) FROM PUBLIC, anon;
REVOKE ALL ON FUNCTION public.record_spare_part_sale(integer, integer, date, jsonb) FROM PUBLIC, anon;
REVOKE ALL ON FUNCTION public.delete_spare_part_sale(integer) FROM PUBLIC, anon;
REVOKE ALL ON FUNCTION public.payment_deduct_stock() FROM PUBLIC, anon;
GRANT EXECUTE ON FUNCTION public.sale_item_label(text, text, text) TO authenticated;
GRANT EXECUTE ON FUNCTION public.record_spare_part_sale(integer, integer, date, jsonb) TO authenticated;
GRANT EXECUTE ON FUNCTION public.delete_spare_part_sale(integer) TO authenticated;

NOTIFY pgrst, 'reload schema';


-- =============================================================================
-- SECTION 4. VERIFICATION (safe: everything is rolled back on purpose)
-- Replace PUT_ADMIN_EMAIL_HERE with the email of an Admin Panel login that is in
-- Staff_User. Needs at least one Customer and one Stock row with QOH >= 3.
-- Expected result: an ERROR whose message starts with "ALL CHECKS PASSED".
-- Any other message names the check that failed. Nothing is saved either way.
-- =============================================================================
BEGIN;

SELECT set_config(
    'request.jwt.claims',
    json_build_object(
        'sub',  (SELECT id::text FROM auth.users WHERE email = 'PUT_ADMIN_EMAIL_HERE'),
        'role', 'authenticated'
    )::text,
    true
);
SET LOCAL ROLE authenticated;

DO $test$
DECLARE
    v_cust   integer;
    v_stock  record;
    v_sale   integer;
    v_sale2  integer;
    v_bike   integer;
    v_before integer;
    v_qoh    integer;
    v_msg    text;
BEGIN
    SELECT "CustomerID" INTO v_cust FROM "Customer" ORDER BY "CustomerID" LIMIT 1;
    SELECT "Stock_ID" AS id, "QOH" AS qoh, "S_Price" AS price
      INTO v_stock FROM "Stock" WHERE "QOH" >= 3 ORDER BY "Stock_ID" LIMIT 1;
    IF v_cust IS NULL OR v_stock.id IS NULL THEN
        RAISE EXCEPTION 'SETUP: need one customer and one stock row with QOH >= 3';
    END IF;
    v_before := v_stock.qoh;

    -- T1: saving a sale does NOT touch stock; total comes from the catalogue price
    v_sale := record_spare_part_sale(v_cust, NULL, CURRENT_DATE,
        jsonb_build_array(jsonb_build_object(
            'stock_id', v_stock.id, 'quantity', 2, 'warranty_months', 6,
            'expected_price', v_stock.price)));
    SELECT "QOH" INTO v_qoh FROM "Stock" WHERE "Stock_ID" = v_stock.id;
    IF v_qoh <> v_before THEN
        RAISE EXCEPTION 'T1 FAILED: stock changed when the sale was saved (% -> %)', v_before, v_qoh;
    END IF;
    IF (SELECT "TotalAmount" FROM "Sale" WHERE "SaleID" = v_sale) <> v_stock.price * 2 THEN
        RAISE EXCEPTION 'T1 FAILED: total is not price x quantity';
    END IF;
    IF (SELECT "SaleType" FROM "Sale" WHERE "SaleID" = v_sale) <> 'Spare Part' THEN
        RAISE EXCEPTION 'T1 FAILED: SaleType';
    END IF;
    IF (SELECT "StockDeducted" FROM "Sale" WHERE "SaleID" = v_sale) THEN
        RAISE EXCEPTION 'T1 FAILED: StockDeducted already true';
    END IF;
    IF (SELECT "Warranty_Months" FROM "Sale_Item" WHERE "Sale_SaleID" = v_sale) <> 6 THEN
        RAISE EXCEPTION 'T1 FAILED: warranty snapshot';
    END IF;

    -- T2: more than the stock is refused at save and nothing is created
    BEGIN
        PERFORM record_spare_part_sale(v_cust, NULL, CURRENT_DATE,
            jsonb_build_array(jsonb_build_object(
                'stock_id', v_stock.id, 'quantity', v_before + 1, 'warranty_months', 0,
                'expected_price', v_stock.price)));
        RAISE EXCEPTION 'T2 FAILED: oversell accepted at save';
    EXCEPTION WHEN raise_exception THEN
        GET STACKED DIAGNOSTICS v_msg = MESSAGE_TEXT;
        IF v_msg LIKE 'T2 FAILED%' THEN RAISE; END IF;
    END;

    -- T3: a stale on-screen price is refused
    BEGIN
        PERFORM record_spare_part_sale(v_cust, NULL, CURRENT_DATE,
            jsonb_build_array(jsonb_build_object(
                'stock_id', v_stock.id, 'quantity', 1, 'warranty_months', 0,
                'expected_price', v_stock.price + 1)));
        RAISE EXCEPTION 'T3 FAILED: stale price accepted';
    EXCEPTION WHEN raise_exception THEN
        GET STACKED DIAGNOSTICS v_msg = MESSAGE_TEXT;
        IF v_msg LIKE 'T3 FAILED%' THEN RAISE; END IF;
    END;

    -- T4: the same part twice is refused
    BEGIN
        PERFORM record_spare_part_sale(v_cust, NULL, CURRENT_DATE,
            jsonb_build_array(
                jsonb_build_object('stock_id', v_stock.id, 'quantity', 1, 'warranty_months', 0, 'expected_price', v_stock.price),
                jsonb_build_object('stock_id', v_stock.id, 'quantity', 1, 'warranty_months', 0, 'expected_price', v_stock.price)));
        RAISE EXCEPTION 'T4 FAILED: duplicate line accepted';
    EXCEPTION WHEN raise_exception THEN
        GET STACKED DIAGNOSTICS v_msg = MESSAGE_TEXT;
        IF v_msg LIKE 'T4 FAILED%' THEN RAISE; END IF;
    END;

    -- T5: the FIRST payment deducts the stock once; a second payment does not deduct again
    -- (if this insert fails on a Payment CHECK constraint, tell me the error: the test data needs
    -- adjusting, not the functions)
    INSERT INTO "Payment" ("PaymentDate", "AmountPaid", "PaymentMethod", "PaymentType", "Sale_SaleID")
    VALUES (CURRENT_DATE, 1, 'Cash', 'Deposit', v_sale);
    SELECT "QOH" INTO v_qoh FROM "Stock" WHERE "Stock_ID" = v_stock.id;
    IF v_qoh <> v_before - 2 THEN
        RAISE EXCEPTION 'T5 FAILED: first payment did not deduct exactly 2 (% -> %)', v_before, v_qoh;
    END IF;
    IF NOT (SELECT "StockDeducted" FROM "Sale" WHERE "SaleID" = v_sale) THEN
        RAISE EXCEPTION 'T5 FAILED: StockDeducted not set';
    END IF;
    INSERT INTO "Payment" ("PaymentDate", "AmountPaid", "PaymentMethod", "PaymentType", "Sale_SaleID")
    VALUES (CURRENT_DATE, 1, 'Cash', 'Deposit', v_sale);
    IF (SELECT "QOH" FROM "Stock" WHERE "Stock_ID" = v_stock.id) <> v_before - 2 THEN
        RAISE EXCEPTION 'T5 FAILED: second payment deducted stock again';
    END IF;

    -- T6: payments block deleting the sale
    BEGIN
        PERFORM delete_spare_part_sale(v_sale);
        RAISE EXCEPTION 'T6 FAILED: sale with payments was deleted';
    EXCEPTION WHEN raise_exception THEN
        GET STACKED DIAGNOSTICS v_msg = MESSAGE_TEXT;
        IF v_msg LIKE 'T6 FAILED%' THEN RAISE; END IF;
    END;

    -- T7: after the payments are removed, deleting the sale returns the deducted stock
    DELETE FROM "Payment" WHERE "Sale_SaleID" = v_sale;
    PERFORM delete_spare_part_sale(v_sale);
    IF (SELECT "QOH" FROM "Stock" WHERE "Stock_ID" = v_stock.id) <> v_before THEN
        RAISE EXCEPTION 'T7 FAILED: stock not returned';
    END IF;
    IF EXISTS (SELECT 1 FROM "Sale" WHERE "SaleID" = v_sale)
       OR EXISTS (SELECT 1 FROM "Sale_Item" WHERE "Sale_SaleID" = v_sale) THEN
        RAISE EXCEPTION 'T7 FAILED: sale or lines still present';
    END IF;

    -- T8: deleting an UNPAID sale changes no stock
    v_sale := record_spare_part_sale(v_cust, NULL, CURRENT_DATE,
        jsonb_build_array(jsonb_build_object(
            'stock_id', v_stock.id, 'quantity', 1, 'warranty_months', 0,
            'expected_price', v_stock.price)));
    PERFORM delete_spare_part_sale(v_sale);
    IF (SELECT "QOH" FROM "Stock" WHERE "Stock_ID" = v_stock.id) <> v_before THEN
        RAISE EXCEPTION 'T8 FAILED: deleting an unpaid sale changed stock';
    END IF;

    -- T9: if the stock was used elsewhere before the first payment, the payment is refused
    -- and NOTHING is saved (no payment row, no stock change, flag stays false)
    v_sale := record_spare_part_sale(v_cust, NULL, CURRENT_DATE,
        jsonb_build_array(jsonb_build_object(
            'stock_id', v_stock.id, 'quantity', 2, 'warranty_months', 0,
            'expected_price', v_stock.price)));
    UPDATE "Stock" SET "QOH" = 1 WHERE "Stock_ID" = v_stock.id;
    BEGIN
        INSERT INTO "Payment" ("PaymentDate", "AmountPaid", "PaymentMethod", "PaymentType", "Sale_SaleID")
        VALUES (CURRENT_DATE, 1, 'Cash', 'Deposit', v_sale);
        RAISE EXCEPTION 'T9 FAILED: payment accepted although stock is short';
    EXCEPTION WHEN raise_exception THEN
        GET STACKED DIAGNOSTICS v_msg = MESSAGE_TEXT;
        IF v_msg LIKE 'T9 FAILED%' THEN RAISE; END IF;
    END;
    IF EXISTS (SELECT 1 FROM "Payment" WHERE "Sale_SaleID" = v_sale)
       OR (SELECT "QOH" FROM "Stock" WHERE "Stock_ID" = v_stock.id) <> 1
       OR (SELECT "StockDeducted" FROM "Sale" WHERE "SaleID" = v_sale) THEN
        RAISE EXCEPTION 'T9 FAILED: refused payment left something behind';
    END IF;
    UPDATE "Stock" SET "QOH" = v_before WHERE "Stock_ID" = v_stock.id;
    PERFORM delete_spare_part_sale(v_sale);

    -- T10: payments on a motorcycle sale are unaffected by the trigger
    SELECT "SaleID" INTO v_sale2 FROM "Sale" WHERE "SaleType" = 'Motorcycle' ORDER BY "SaleID" LIMIT 1;
    IF v_sale2 IS NOT NULL THEN
        INSERT INTO "Payment" ("PaymentDate", "AmountPaid", "PaymentMethod", "PaymentType", "Sale_SaleID")
        VALUES (CURRENT_DATE, 1, 'Cash', 'Deposit', v_sale2);
        IF (SELECT "QOH" FROM "Stock" WHERE "Stock_ID" = v_stock.id) <> v_before THEN
            RAISE EXCEPTION 'T10 FAILED: a motorcycle payment changed stock';
        END IF;
        DELETE FROM "Payment" WHERE "Sale_SaleID" = v_sale2 AND "AmountPaid" = 1 AND "PaymentDate" = CURRENT_DATE
            AND "Date_Created" >= now() - interval '1 minute';
    END IF;

    -- T12: moving an existing payment onto an unpaid spare-part sale also deducts its stock
    v_sale := record_spare_part_sale(v_cust, NULL, CURRENT_DATE,
        jsonb_build_array(jsonb_build_object(
            'stock_id', v_stock.id, 'quantity', 2, 'warranty_months', 0,
            'expected_price', v_stock.price)));
    IF v_sale2 IS NOT NULL THEN
        INSERT INTO "Payment" ("PaymentDate", "AmountPaid", "PaymentMethod", "PaymentType", "Sale_SaleID")
        VALUES (CURRENT_DATE, 1, 'Cash', 'Deposit', v_sale2);
        UPDATE "Payment" SET "Sale_SaleID" = v_sale
        WHERE "Sale_SaleID" = v_sale2 AND "AmountPaid" = 1 AND "Date_Created" >= now() - interval '1 minute';
        IF (SELECT "QOH" FROM "Stock" WHERE "Stock_ID" = v_stock.id) <> v_before - 2 THEN
            RAISE EXCEPTION 'T12 FAILED: moving a payment onto a spare-part sale did not deduct stock';
        END IF;
    END IF;

    -- T11: a Motorcycle sale without a bike is impossible (check constraint)
    BEGIN
        INSERT INTO "Sale" ("SaleDate", "TotalAmount", "Customer_CustomerID", "New_MotorBike_NB_ID", "SaleType")
        VALUES (CURRENT_DATE, 1, v_cust, NULL, 'Motorcycle');
        RAISE EXCEPTION 'T11 FAILED: motorcycle sale without a bike accepted';
    EXCEPTION WHEN check_violation THEN
        NULL;
    END;

    RAISE EXCEPTION 'ALL CHECKS PASSED. Nothing was saved (rolled back on purpose).';
END;
$test$;

ROLLBACK;


-- =============================================================================
-- SECTION 5. OPTIONAL: stock can never go negative (defence in depth)
-- NOT VALID applies the rule to every new change but does not re-check old rows,
-- so it cannot fail on existing data. Run the check first; if it returns rows,
-- fix those quantities in Admin > Stock before adding the constraint.
-- =============================================================================
-- SELECT "Stock_ID", "QOH" FROM public."Stock" WHERE "QOH" < 0;
-- ALTER TABLE public."Stock"
--     ADD CONSTRAINT "Stock_QOH_nonnegative" CHECK ("QOH" >= 0) NOT VALID;
