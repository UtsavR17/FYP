-- =============================================================================================
-- Task 70: the Sales role in the Employee Portal.
--
-- WHAT THIS DOES (plain explanation for the supervisor)
--
-- An employee whose role is named "Sales" can, while clocked in:
--   1. sell one motorbike that is Available and not held by a reservation application;
--   2. sell spare parts over the counter, within the stock;
--   3. find a customer, or add a walk-in customer;
--   4. record Cash or Card payments on their own sales (Full Payment, Deposit, Instalment);
--   5. see their own sales, with what is paid and what is left.
--
-- The database decides the price, the date and the salesperson. The page cannot change them.
-- The sales person cannot edit or delete anything: staff correct mistakes in the Admin Panel.
-- Stock moves exactly as today: the existing trigger takes the parts at the first payment.
--
-- WHAT IS ADDED
--   Helpers    is_sales_employee, can_sell_now, sales_employee_on_shift (internal)
--   Views      sale_bikes, sale_parts, my_sales, my_sale_items, my_sale_payments
--   Functions  search_sale_customers, add_sale_customer, create_my_bike_sale,
--              create_my_parts_sale, record_my_sale_payment
--
-- WHAT IS CHANGED
--   Only the width of the audit columns "Created_By" and "Updated_By", to 100 characters, and only
--   on the tables below that are still narrower. The audit trigger writes the employee's email
--   there. "New_MotorBike" was created with 20 characters, so a sale by an employee with a longer
--   email would fail.
--
-- NOT changed: no existing function, view, trigger, constraint, access policy or status value.
-- Employees still have no direct access to any table.
--
-- HOW TO RUN
--   1. Part A: read-only checks. Run each query on its own and compare with "Expected".
--   2. Part B: the change. Run the whole part once. It is one transaction (all or nothing) and it
--      is safe to run again.
--   3. Admin Panel, Roles: add a role named exactly Sales (choose its hourly rate) and give it to
--      the sales employees. They also need a portal login.
--   4. Part C: checks after the change.
--   Part D is the rollback. It is commented out.
-- =============================================================================================


-- =============================================================================================
-- PART A. CHECKS BEFORE THE CHANGE (read only, run each query on its own)
-- =============================================================================================

-- A1. Names used below that already exist. Expected: no rows the first time.
SELECT 'function' AS kind, proname::text AS name FROM pg_proc
WHERE pronamespace = 'public'::regnamespace
  AND proname IN ('is_sales_employee', 'can_sell_now', 'sales_employee_on_shift', 'search_sale_customers',
                  'add_sale_customer', 'create_my_bike_sale', 'create_my_parts_sale', 'record_my_sale_payment')
UNION ALL
SELECT 'view', relname::text FROM pg_class
WHERE relnamespace = 'public'::regnamespace
  AND relname IN ('sale_bikes', 'sale_parts', 'my_sales', 'my_sale_items', 'my_sale_payments');

-- A2. Objects this file needs. Expected: true in every column.
SELECT to_regprocedure('public.current_employee_id()')              IS NOT NULL AS current_employee,
       to_regprocedure('public.mu_today()')                         IS NOT NULL AS mu_today,
       to_regprocedure('public.sale_item_label(text, text, text)')  IS NOT NULL AS sale_item_label,
       to_regclass('public.reservation_holds')                      IS NOT NULL AS reservation_holds,
       to_regclass('public."Attendance"')                           IS NOT NULL AS attendance,
       to_regclass('public."Sale_Item"')                            IS NOT NULL AS sale_item;

-- A3. Width of the audit columns. Any row with less than 100 is widened by B1.
SELECT table_name, column_name, character_maximum_length AS width
FROM information_schema.columns
WHERE table_schema = 'public' AND column_name IN ('Created_By', 'Updated_By')
  AND table_name IN ('Customer', 'New_MotorBike', 'Sale', 'Sale_Item', 'Payment', 'Stock')
ORDER BY 1, 2;

-- A4. Unique rules the functions rely on. Expected: one on "New_MotorBike_NB_ID" of "Sale", one on
--     "NIC" and one on "PhoneNumber" of "Customer".
SELECT conrelid::regclass::text AS on_table, conname, pg_get_constraintdef(oid) AS definition
FROM pg_constraint
WHERE contype = 'u' AND conrelid IN ('public."Sale"'::regclass, 'public."Customer"'::regclass)
ORDER BY 1, 2;

-- A5. The triggers on "Payment". Expected: audit_payment, payment_deduct_stock_move_trg and
--     payment_deduct_stock_trg, all with enabled = O.
SELECT tgname, tgenabled AS enabled, pg_get_triggerdef(oid) AS definition
FROM pg_trigger
WHERE NOT tgisinternal AND tgrelid = 'public."Payment"'::regclass
ORDER BY 1;

-- A6. Who may use the tables directly. Expected: every policy asks is_staff(), except the policies of
--     "Customer" that ask for the customer's own row. None may simply say true.
SELECT tablename, policyname, cmd, roles::text, qual, with_check
FROM pg_policies
WHERE schemaname = 'public'
  AND tablename IN ('Customer', 'New_MotorBike', 'Sale', 'Sale_Item', 'Payment', 'Stock', 'Attendance')
ORDER BY 1, 2;

-- A7. Sales roles today, and their employees. The Admin sale form offers the roles "Sales" and
--     "Salesperson"; the portal opens the sales pages only to the role "Sales".
SELECT r."Role_Name", COUNT(e."EmployeeID") AS employees, COUNT(e."AuthUserID") AS with_login
FROM public."Role" r
LEFT JOIN public."Employee" e ON e."Role_Role_ID" = r."Role_ID"
WHERE r."Role_Name" ILIKE '%sale%'
GROUP BY r."Role_Name";


-- =============================================================================================
-- PART B. THE CHANGE (run the whole part; safe to run again)
-- =============================================================================================
BEGIN;

-- B1. Room for the employee's email in the audit columns. Does nothing where it is already 100.
DO $$
DECLARE c RECORD;
BEGIN
    FOR c IN
        SELECT table_name, column_name FROM information_schema.columns
        WHERE table_schema = 'public' AND column_name IN ('Created_By', 'Updated_By')
          AND table_name IN ('Customer', 'New_MotorBike', 'Sale', 'Sale_Item', 'Payment', 'Stock')
          AND character_maximum_length < 100
    LOOP
        EXECUTE format('ALTER TABLE public.%I ALTER COLUMN %I TYPE VARCHAR(100)', c.table_name, c.column_name);
    END LOOP;
END $$;

-- B2. Is the signed-in user an employee with the Sales role? The role is recognised by its name,
--     like the Delivery role (spaces around it and capital letters do not matter).
CREATE OR REPLACE FUNCTION public.is_sales_employee()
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
          AND LOWER(BTRIM(r."Role_Name")) = 'sales');
$$;

-- B3. The Sales role AND an open shift. Every view below uses it, so they are empty for anybody else
--     and for a sales person who is not clocked in.
CREATE OR REPLACE FUNCTION public.can_sell_now()
RETURNS BOOLEAN
LANGUAGE sql
STABLE
SECURITY DEFINER
SET search_path = public
AS $$
    SELECT public.is_sales_employee() AND EXISTS (
        SELECT 1 FROM public."Attendance" a
        WHERE a."Employee_EmployeeID" = public.current_employee_id()
          AND a."ClockOut" IS NULL);
$$;

-- B4. Internal: the same check for the functions below. Returns the employee number, or raises
--     NOT_EMPLOYEE, NOT_SALES_STAFF or NOT_CLOCKED_IN.
CREATE OR REPLACE FUNCTION public.sales_employee_on_shift()
RETURNS INTEGER
LANGUAGE plpgsql
STABLE
SECURITY DEFINER
SET search_path = public
AS $$
DECLARE
    v_employee INTEGER := public.current_employee_id();
BEGIN
    IF v_employee IS NULL THEN RAISE EXCEPTION 'NOT_EMPLOYEE'; END IF;
    IF NOT public.is_sales_employee() THEN RAISE EXCEPTION 'NOT_SALES_STAFF'; END IF;
    IF NOT public.can_sell_now() THEN RAISE EXCEPTION 'NOT_CLOCKED_IN'; END IF;
    RETURN v_employee;
END $$;

-- B5. Motorbikes that can be sold now: Available, not held (reservation_holds is the only place
--     that says what "held" means) and with a price.
CREATE OR REPLACE VIEW public.sale_bikes WITH (security_barrier = true) AS
SELECT nb."NB_ID"           AS bike_id,
       b."Brand_Name"       AS brand,
       m."Description"      AS model,
       nb."Year"            AS year,
       nb."Color_Color"     AS color,
       nb."VIN"             AS vin,
       nb."Price"           AS price,
       nb."Warranty_Months" AS warranty_months
FROM public."New_MotorBike" nb
JOIN public."Model" m ON m."Model_No" = nb."Model_Model_No"
JOIN public."Brand" b ON b."Brand_ID" = m."Brand_Brand_ID"
WHERE nb."Status" = 'Available'
  AND nb."Price" > 0
  AND NOT EXISTS (SELECT 1 FROM public.reservation_holds h WHERE h.bike_id = nb."NB_ID")
  AND (SELECT public.can_sell_now());

-- B6. Spare parts in stock, with a price. The warranty is the one of the stock record.
CREATE OR REPLACE VIEW public.sale_parts WITH (security_barrier = true) AS
SELECT s."Stock_ID"    AS stock_id,
       c."CAT_ID"      AS category_id,
       c."CAT_desc"    AS category_name,
       public.sale_item_label(sp."SP_name", b."Brand_Name", s."Size") AS label,
       s."S_Price"     AS price,
       s."QOH"         AS in_stock,
       LEAST(GREATEST(s."Warranty", 0), 120) AS warranty_months
FROM public."Stock" s
JOIN public."Spare_Parts" sp ON sp."SP_id" = s."Spare_Parts_SP_id"
JOIN public."Category" c     ON c."CAT_ID" = sp."Category_CAT_ID"
JOIN public."Brand" b        ON b."Brand_ID" = s."Brand_Brand_ID"
WHERE s."QOH" > 0
  AND s."S_Price" > 0
  AND (SELECT public.can_sell_now());

-- B7. The sales of the signed-in employee. payment_status is Unpaid, Part paid or Paid, with the
--     same rule as the Admin Panel (nothing left to pay means Paid).
CREATE OR REPLACE VIEW public.my_sales WITH (security_barrier = true) AS
SELECT s."SaleID"        AS sale_id,
       s."SaleType"      AS sale_type,
       s."SaleDate"      AS sale_date,
       c."FirstName" || ' ' || c."LastName" AS customer_name,
       CASE WHEN s."SaleType" = 'Spare Part'
            THEN (SELECT STRING_AGG(i."ItemDescription" || ' x' || i."Quantity"::text, ', ' ORDER BY i."SaleItemID")
                  FROM public."Sale_Item" i WHERE i."Sale_SaleID" = s."SaleID")
            ELSE b."Brand_Name" || ' ' || m."Description" || ' (' || nb."Year"::text || '), ' || nb."Color_Color"
       END               AS description,
       nb."VIN"          AS vin,
       s."TotalAmount"   AS total,
       p.paid            AS paid,
       GREATEST(s."TotalAmount" - p.paid, 0) AS balance,
       CASE WHEN p.paid >= s."TotalAmount" THEN 'Paid'
            WHEN p.paid > 0                THEN 'Part paid'
            ELSE 'Unpaid' END AS payment_status
FROM public."Sale" s
JOIN public."Customer" c ON c."CustomerID" = s."Customer_CustomerID"
LEFT JOIN public."New_MotorBike" nb ON nb."NB_ID" = s."New_MotorBike_NB_ID"
LEFT JOIN public."Model" m ON m."Model_No" = nb."Model_Model_No"
LEFT JOIN public."Brand" b ON b."Brand_ID" = m."Brand_Brand_ID"
CROSS JOIN LATERAL (SELECT COALESCE(SUM(x."AmountPaid"), 0) AS paid
                    FROM public."Payment" x WHERE x."Sale_SaleID" = s."SaleID") p
WHERE s."Employee_EmployeeID" = public.current_employee_id()
  AND (SELECT public.can_sell_now());

-- B8. The lines and the payments of those sales. Both read my_sales, so its rules apply here too.
CREATE OR REPLACE VIEW public.my_sale_items WITH (security_barrier = true) AS
SELECT i."Sale_SaleID"     AS sale_id,
       i."SaleItemID"      AS item_id,
       i."ItemDescription" AS description,
       i."Quantity"        AS quantity,
       i."UnitPrice"       AS unit_price,
       i."Quantity" * i."UnitPrice" AS line_total,
       i."Warranty_Months" AS warranty_months
FROM public."Sale_Item" i
WHERE i."Sale_SaleID" IN (SELECT sale_id FROM public.my_sales);

CREATE OR REPLACE VIEW public.my_sale_payments WITH (security_barrier = true) AS
SELECT x."Sale_SaleID"   AS sale_id,
       x."PaymentID"     AS payment_id,
       x."PaymentDate"   AS payment_date,
       x."AmountPaid"    AS amount,
       x."PaymentMethod" AS payment_method,
       x."PaymentType"   AS payment_type
FROM public."Payment" x
WHERE x."Sale_SaleID" IN (SELECT sale_id FROM public.my_sales);

-- B9. Find a customer by name, NIC or phone. Every word must match. At least 2 characters, at most
--     20 answers, and no email or address: the same limits as the Admin sale form, which also
--     ignores the characters , ( ) % * " and \ ("Ramgoolam, Asha" finds Asha Ramgoolam).
CREATE OR REPLACE FUNCTION public.search_sale_customers(p_search TEXT)
RETURNS TABLE (customer_id INTEGER, customer_name TEXT, nic TEXT, phone TEXT)
LANGUAGE plpgsql
STABLE
SECURITY DEFINER
SET search_path = public
AS $$
DECLARE
    v_search TEXT := LOWER(BTRIM(TRANSLATE(COALESCE(p_search, ''), ',()%*"\', ''), E' \t\n\r\f\x0B'));
BEGIN
    PERFORM public.sales_employee_on_shift();
    IF LENGTH(v_search) < 2 THEN RETURN; END IF;
    RETURN QUERY
    SELECT c."CustomerID", (c."FirstName" || ' ' || c."LastName")::text, c."NIC"::text, c."PhoneNumber"::text
    FROM public."Customer" c
    WHERE NOT EXISTS (
        SELECT 1 FROM regexp_split_to_table(v_search, '\s+') AS word
        WHERE STRPOS(LOWER(CONCAT_WS(' ', c."FirstName", c."LastName", c."NIC", c."PhoneNumber")), word) = 0)
    ORDER BY c."LastName", c."FirstName", c."CustomerID"
    LIMIT 20;
END $$;

-- B10. Add a walk-in customer, with the rules of the Admin Panel (customer_validation.py). The page
--      checks each field first and shows its own message; this is the second lock.
--      Returns {customer_id, email_in_use}. Raises INVALID_CUSTOMER (detail = the column),
--      CUSTOMER_NIC_EXISTS or CUSTOMER_PHONE_EXISTS.
CREATE OR REPLACE FUNCTION public.add_sale_customer(
    p_first_name TEXT, p_last_name TEXT, p_phone TEXT, p_email TEXT, p_street TEXT, p_town TEXT,
    p_nic TEXT, p_home_number TEXT DEFAULT NULL, p_post_code TEXT DEFAULT NULL)
RETURNS JSONB
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = public
AS $$
DECLARE
    v_field        TEXT;
    v_email_in_use BOOLEAN;
    v_constraint   TEXT;
    v_id           INTEGER;
BEGIN
    PERFORM public.sales_employee_on_shift();

    -- Spaces, tabs and line breaks around a value never count.
    p_first_name := BTRIM(p_first_name, E' \t\n\r\f\x0B');
    p_last_name := BTRIM(p_last_name, E' \t\n\r\f\x0B');
    p_phone := BTRIM(p_phone, E' \t\n\r\f\x0B');
    p_home_number := BTRIM(p_home_number, E' \t\n\r\f\x0B');
    p_email := BTRIM(p_email, E' \t\n\r\f\x0B');
    p_street := BTRIM(p_street, E' \t\n\r\f\x0B');
    p_town := BTRIM(p_town, E' \t\n\r\f\x0B');
    p_post_code := BTRIM(p_post_code, E' \t\n\r\f\x0B');
    p_nic := BTRIM(p_nic, E' \t\n\r\f\x0B');

    SELECT f.name INTO v_field
    FROM (VALUES
        (1, 'FirstName',   p_first_name,  50, true),
        (2, 'LastName',    p_last_name,   50, true),
        (3, 'PhoneNumber', p_phone,       20, true),
        (4, 'HomeNumber',  p_home_number, 20, false),
        (5, 'Email',       p_email,      100, true),
        (6, 'Street',      p_street,      50, true),
        (7, 'Town',        p_town,        60, true),
        (8, 'PostCode',    p_post_code,   10, false),
        (9, 'NIC',         p_nic,         20, true)
    ) AS f(n, name, value, max_length, required)
    WHERE (f.required AND COALESCE(f.value, '') = '')
       OR LENGTH(f.value) > f.max_length
       OR (f.name = 'Email' AND f.value !~ '^[^@]+@[^@]*\.[^@]*$')
    ORDER BY f.n
    LIMIT 1;
    IF FOUND THEN RAISE EXCEPTION 'INVALID_CUSTOMER' USING DETAIL = v_field; END IF;

    IF EXISTS (SELECT 1 FROM public."Customer" WHERE "NIC" = p_nic) THEN
        RAISE EXCEPTION 'CUSTOMER_NIC_EXISTS';
    END IF;
    IF EXISTS (SELECT 1 FROM public."Customer" WHERE "PhoneNumber" = p_phone) THEN
        RAISE EXCEPTION 'CUSTOMER_PHONE_EXISTS';
    END IF;
    v_email_in_use := EXISTS (SELECT 1 FROM public."Customer" WHERE LOWER(BTRIM("Email")) = LOWER(p_email));

    INSERT INTO public."Customer"
        ("FirstName", "LastName", "PhoneNumber", "HomeNumber", "Email", "Street", "Town", "PostCode", "NIC")
    VALUES
        (p_first_name, p_last_name, p_phone, NULLIF(p_home_number, ''), p_email,
         p_street, p_town, NULLIF(p_post_code, ''), p_nic)
    RETURNING "CustomerID" INTO v_id;
    RETURN jsonb_build_object('customer_id', v_id, 'email_in_use', v_email_in_use);
EXCEPTION WHEN unique_violation THEN
    -- Somebody else added the same person at the same moment.
    GET STACKED DIAGNOSTICS v_constraint = CONSTRAINT_NAME;
    IF v_constraint ILIKE '%phone%' THEN RAISE EXCEPTION 'CUSTOMER_PHONE_EXISTS'; END IF;
    RAISE EXCEPTION 'CUSTOMER_NIC_EXISTS';
END $$;

-- B11. Sell a motorbike. Returns the sale number. There is no price or employee to set: p_shown_price
--      is only the price the page showed, and the sale is refused when it is not the price of today.
--      Raises CUSTOMER_NOT_FOUND, BIKE_UNAVAILABLE, BIKE_HELD, INVALID_PRICE or PRICE_CHANGED.
CREATE OR REPLACE FUNCTION public.create_my_bike_sale(
    p_customer_id INTEGER, p_bike_id INTEGER, p_shown_price NUMERIC)
RETURNS INTEGER
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = public
AS $$
DECLARE
    v_employee INTEGER := public.sales_employee_on_shift();
    v_status   TEXT;
    v_price    NUMERIC;
    v_sale_id  INTEGER;
BEGIN
    IF NOT EXISTS (SELECT 1 FROM public."Customer" WHERE "CustomerID" = p_customer_id) THEN
        RAISE EXCEPTION 'CUSTOMER_NOT_FOUND';
    END IF;

    -- Two sales, or a sale and an online application, for the same motorbike take turns here. The
    -- second one then finds it Sold or held. NO KEY: a sale that the Admin Panel is saving at this
    -- moment is not blocked by this lock, so the two can never wait for each other (a deadlock).
    SELECT "Status", "Price" INTO v_status, v_price
    FROM public."New_MotorBike" WHERE "NB_ID" = p_bike_id FOR NO KEY UPDATE;
    IF v_status IS DISTINCT FROM 'Available' THEN RAISE EXCEPTION 'BIKE_UNAVAILABLE'; END IF;
    IF EXISTS (SELECT 1 FROM public.reservation_holds WHERE bike_id = p_bike_id) THEN
        RAISE EXCEPTION 'BIKE_HELD';
    END IF;
    IF v_price <= 0 THEN RAISE EXCEPTION 'INVALID_PRICE'; END IF;
    IF p_shown_price IS DISTINCT FROM v_price THEN RAISE EXCEPTION 'PRICE_CHANGED'; END IF;

    INSERT INTO public."Sale"
        ("SaleDate", "TotalAmount", "Customer_CustomerID", "New_MotorBike_NB_ID", "Employee_EmployeeID", "SaleType")
    VALUES
        (public.mu_today(), v_price, p_customer_id, p_bike_id, v_employee, 'Motorcycle')
    RETURNING "SaleID" INTO v_sale_id;
    UPDATE public."New_MotorBike" SET "Status" = 'Sold' WHERE "NB_ID" = p_bike_id;
    RETURN v_sale_id;
EXCEPTION WHEN unique_violation THEN
    -- The Admin Panel saved a sale of this motorbike at the same moment.
    RAISE EXCEPTION 'BIKE_UNAVAILABLE';
END $$;

-- B12. Sell spare parts. Returns the sale number. Stock is checked here and taken at the first
--      payment, as in the Admin Panel. record_spare_part_sale cannot be reused: it accepts staff only.
--      p_items: [{"stock_id": 5, "quantity": 2, "shown_price": 120.00}, ...], 1 to 50 lines.
--      The price, description and warranty come from the stock record; shown_price works as in B11.
--      Raises CUSTOMER_NOT_FOUND, INVALID_ITEMS, INVALID_QUANTITY, DUPLICATE_ITEM, ITEM_NOT_FOUND,
--      INVALID_PRICE, PRICE_CHANGED, INSUFFICIENT_STOCK or DUPLICATE_SALE. INVALID_QUANTITY,
--      INVALID_PRICE, PRICE_CHANGED and INSUFFICIENT_STOCK carry a detail: a sentence that the page
--      can show.
CREATE OR REPLACE FUNCTION public.create_my_parts_sale(p_customer_id INTEGER, p_items JSONB)
RETURNS INTEGER
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = public
AS $$
DECLARE
    v_employee INTEGER := public.sales_employee_on_shift();
    v_lines    JSONB;
    v_line     RECORD;
    v_total    NUMERIC := 0;
    v_sale_id  INTEGER;
BEGIN
    IF NOT EXISTS (SELECT 1 FROM public."Customer" WHERE "CustomerID" = p_customer_id) THEN
        RAISE EXCEPTION 'CUSTOMER_NOT_FOUND';
    END IF;
    IF p_items IS NULL OR jsonb_typeof(p_items) <> 'array' THEN RAISE EXCEPTION 'INVALID_ITEMS'; END IF;
    IF jsonb_array_length(p_items) NOT BETWEEN 1 AND 50 THEN RAISE EXCEPTION 'INVALID_ITEMS'; END IF;

    -- One read of the stock for the checks, the total and the saved lines, so they always agree.
    BEGIN
        SELECT jsonb_agg(jsonb_build_object(
                   'stock_id', x.stock_id, 'quantity', x.quantity, 'shown_price', x.shown_price,
                   'found', sp."SP_id" IS NOT NULL, 'price', s."S_Price", 'in_stock', s."QOH",
                   'warranty', LEAST(GREATEST(s."Warranty", 0), 120),
                   'label', LEFT(public.sale_item_label(sp."SP_name", b."Brand_Name", s."Size"), 150)))
        INTO v_lines
        FROM jsonb_to_recordset(p_items) AS x(stock_id INTEGER, quantity INTEGER, shown_price NUMERIC)
        LEFT JOIN public."Stock" s        ON s."Stock_ID" = x.stock_id
        LEFT JOIN public."Spare_Parts" sp ON sp."SP_id" = s."Spare_Parts_SP_id"
        LEFT JOIN public."Brand" b        ON b."Brand_ID" = s."Brand_Brand_ID";
    EXCEPTION WHEN data_exception THEN
        RAISE EXCEPTION 'INVALID_ITEMS';      -- not a list of lines, or not whole numbers
    END;

    IF (SELECT COUNT(*) <> COUNT(DISTINCT l ->> 'stock_id') FROM jsonb_array_elements(v_lines) l
        WHERE l ->> 'stock_id' IS NOT NULL) THEN
        RAISE EXCEPTION 'DUPLICATE_ITEM';
    END IF;

    FOR v_line IN
        SELECT * FROM jsonb_to_recordset(v_lines) AS l(stock_id INTEGER, quantity INTEGER, shown_price NUMERIC,
            found BOOLEAN, price NUMERIC, in_stock INTEGER, label TEXT)
        ORDER BY l.stock_id
    LOOP
        IF NOT v_line.found THEN RAISE EXCEPTION 'ITEM_NOT_FOUND'; END IF;
        IF v_line.quantity IS NULL OR v_line.quantity < 1 THEN
            RAISE EXCEPTION 'INVALID_QUANTITY'
                USING DETAIL = format('The quantity of %s must be a whole number of at least 1.', v_line.label);
        END IF;
        IF v_line.price <= 0 THEN
            RAISE EXCEPTION 'INVALID_PRICE' USING DETAIL = format('%s has no price.', v_line.label);
        END IF;
        IF v_line.shown_price IS DISTINCT FROM v_line.price THEN
            RAISE EXCEPTION 'PRICE_CHANGED' USING DETAIL = format('The price of %s is Rs. %s.',
                v_line.label, to_char(v_line.price, 'FM999,999,990.00'));
        END IF;
        IF v_line.quantity > v_line.in_stock THEN
            RAISE EXCEPTION 'INSUFFICIENT_STOCK' USING DETAIL = format('Only %s of %s in stock (requested %s).',
                v_line.in_stock, v_line.label, v_line.quantity);
        END IF;
        v_total := v_total + v_line.price * v_line.quantity;
    END LOOP;

    -- A double click: the same employee, customer and lines within one minute. The lock makes the
    -- second click wait until the first sale is saved, so that it can be seen here.
    PERFORM pg_advisory_xact_lock(HASHTEXT('parts_sale_' || v_employee::text));
    IF EXISTS (
        SELECT 1 FROM public."Sale" s
        WHERE s."Employee_EmployeeID" = v_employee AND s."Customer_CustomerID" = p_customer_id
          AND s."SaleType" = 'Spare Part' AND s."TotalAmount" = v_total
          AND s."Date_Created" > now() - INTERVAL '1 minute'
          AND (SELECT jsonb_object_agg(i."Stock_Stock_ID", i."Quantity") FROM public."Sale_Item" i
               WHERE i."Sale_SaleID" = s."SaleID")
            = (SELECT jsonb_object_agg(l ->> 'stock_id', l -> 'quantity') FROM jsonb_array_elements(v_lines) l)
    ) THEN
        RAISE EXCEPTION 'DUPLICATE_SALE';
    END IF;

    INSERT INTO public."Sale"
        ("SaleDate", "TotalAmount", "Customer_CustomerID", "New_MotorBike_NB_ID", "Employee_EmployeeID", "SaleType")
    VALUES
        (public.mu_today(), v_total, p_customer_id, NULL, v_employee, 'Spare Part')
    RETURNING "SaleID" INTO v_sale_id;
    INSERT INTO public."Sale_Item"
        ("Sale_SaleID", "Stock_Stock_ID", "ItemDescription", "Quantity", "UnitPrice", "Warranty_Months")
    SELECT v_sale_id, l.stock_id, l.label, l.quantity, l.price, l.warranty
    FROM jsonb_to_recordset(v_lines) AS l(stock_id INTEGER, label TEXT, quantity INTEGER, price NUMERIC, warranty INTEGER)
    ORDER BY l.stock_id;
    RETURN v_sale_id;
END $$;

-- B13. Record a payment on one of the employee's own sales. Returns the balance that is left. The
--      date is today. The rules are those of the Admin Panel (check_payment_rules).
--      p_shown_balance is the balance the page showed. When it is not the balance of now, somebody
--      has paid in the meantime or the form was sent twice: BALANCE_CHANGED, nothing is saved.
--      Raises SALE_NOT_FOUND (also for a colleague's sale), INVALID_METHOD, INVALID_PAYMENT_TYPE,
--      INVALID_AMOUNT, ALREADY_PAID, BALANCE_CHANGED, FULL_PAYMENT_AMOUNT, DEPOSIT_NOT_FIRST,
--      DEPOSIT_TOO_HIGH, DEPOSIT_REQUIRED or EXCEEDS_BALANCE. The stock trigger can also refuse
--      with its own text, which starts with "Payment not recorded:". Its last sentence ("Delete this
--      sale ...") is for staff: the page must say to ask an admin instead.
CREATE OR REPLACE FUNCTION public.record_my_sale_payment(
    p_sale_id INTEGER, p_type TEXT, p_method TEXT, p_amount NUMERIC, p_shown_balance NUMERIC)
RETURNS NUMERIC
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = public
AS $$
DECLARE
    v_employee INTEGER := public.sales_employee_on_shift();
    v_total    NUMERIC;
    v_balance  NUMERIC;
    v_count    BIGINT;
    v_deposit  BOOLEAN;
BEGIN
    IF p_method IS NULL OR p_method NOT IN ('Cash', 'Card') THEN RAISE EXCEPTION 'INVALID_METHOD'; END IF;
    IF p_type IS NULL OR p_type NOT IN ('Full Payment', 'Deposit', 'Instalment') THEN
        RAISE EXCEPTION 'INVALID_PAYMENT_TYPE';
    END IF;
    IF p_amount IS NULL OR p_amount = 'NaN'::numeric OR p_amount <= 0 OR p_amount <> ROUND(p_amount, 2) THEN
        RAISE EXCEPTION 'INVALID_AMOUNT';
    END IF;

    -- FOR UPDATE: two calls of this function for one sale take turns, and the second one reads the
    -- balance that the first one left. It also waits for a payment that the Admin Panel is saving
    -- (foreign key). It cannot protect the other direction: the Admin Panel checks the balance
    -- first and saves in a second step, without checking again.
    SELECT "TotalAmount" INTO v_total
    FROM public."Sale" WHERE "SaleID" = p_sale_id AND "Employee_EmployeeID" = v_employee FOR UPDATE;
    IF NOT FOUND THEN RAISE EXCEPTION 'SALE_NOT_FOUND'; END IF;

    -- An online payment on a sale is the reservation deposit, whatever its type says.
    SELECT v_total - COALESCE(SUM("AmountPaid"), 0), COUNT(*),
           COALESCE(BOOL_OR("PaymentType" = 'Deposit' OR "StripePaymentIntentID" IS NOT NULL), false)
    INTO v_balance, v_count, v_deposit
    FROM public."Payment" WHERE "Sale_SaleID" = p_sale_id;

    IF v_balance <= 0 THEN RAISE EXCEPTION 'ALREADY_PAID'; END IF;
    IF p_shown_balance IS DISTINCT FROM v_balance THEN RAISE EXCEPTION 'BALANCE_CHANGED'; END IF;
    IF p_type = 'Full Payment' AND p_amount <> v_balance THEN RAISE EXCEPTION 'FULL_PAYMENT_AMOUNT'; END IF;
    IF p_type = 'Deposit' AND v_count > 0 THEN RAISE EXCEPTION 'DEPOSIT_NOT_FIRST'; END IF;
    IF p_type = 'Deposit' AND p_amount >= v_total THEN RAISE EXCEPTION 'DEPOSIT_TOO_HIGH'; END IF;
    IF p_type = 'Instalment' AND NOT v_deposit THEN RAISE EXCEPTION 'DEPOSIT_REQUIRED'; END IF;
    IF p_amount > v_balance THEN RAISE EXCEPTION 'EXCEEDS_BALANCE'; END IF;

    INSERT INTO public."Payment" ("PaymentDate", "AmountPaid", "PaymentMethod", "PaymentType", "Sale_SaleID")
    VALUES (public.mu_today(), p_amount, p_method, p_type, p_sale_id);
    RETURN v_balance - p_amount;
END $$;

-- B14. Who may use them: signed-in users, and each one checks the role and the shift. Never
--      anonymous visitors. The internal check cannot be called directly.
REVOKE ALL ON FUNCTION public.sales_employee_on_shift() FROM PUBLIC, anon, authenticated, service_role;
DO $$
DECLARE f TEXT;
BEGIN
    FOREACH f IN ARRAY ARRAY[
        'is_sales_employee()',
        'can_sell_now()',
        'search_sale_customers(TEXT)',
        'add_sale_customer(TEXT, TEXT, TEXT, TEXT, TEXT, TEXT, TEXT, TEXT, TEXT)',
        'create_my_bike_sale(INTEGER, INTEGER, NUMERIC)',
        'create_my_parts_sale(INTEGER, JSONB)',
        'record_my_sale_payment(INTEGER, TEXT, TEXT, NUMERIC, NUMERIC)'] LOOP
        EXECUTE 'REVOKE ALL ON FUNCTION public.' || f || ' FROM PUBLIC, anon, service_role';
        EXECUTE 'GRANT EXECUTE ON FUNCTION public.' || f || ' TO authenticated';
    END LOOP;
END $$;

REVOKE ALL ON public.sale_bikes, public.sale_parts, public.my_sales, public.my_sale_items, public.my_sale_payments
    FROM PUBLIC, anon, authenticated, service_role;
GRANT SELECT ON public.sale_bikes, public.sale_parts, public.my_sales, public.my_sale_items, public.my_sale_payments
    TO authenticated;

COMMIT;

-- Make the new views and functions visible to the API straight away.
NOTIFY pgrst, 'reload schema';


-- =============================================================================================
-- PART C. CHECKS AFTER THE CHANGE
-- =============================================================================================

-- C1. Read only. Expected: 8 rows. anon is false everywhere; signed_in is true everywhere except
--     sales_employee_on_shift.
SELECT proname AS function,
       has_function_privilege('anon', oid, 'EXECUTE')          AS anon,
       has_function_privilege('authenticated', oid, 'EXECUTE') AS signed_in
FROM pg_proc
WHERE pronamespace = 'public'::regnamespace
  AND proname IN ('is_sales_employee', 'can_sell_now', 'sales_employee_on_shift', 'search_sale_customers',
                  'add_sale_customer', 'create_my_bike_sale', 'create_my_parts_sale', 'record_my_sale_payment')
ORDER BY 1;

-- C2. Read only. Expected: 5 rows, visitor false, signed_in true, can_change false.
SELECT relname AS view_name,
       has_table_privilege('anon', oid, 'SELECT')                         AS visitor,
       has_table_privilege('authenticated', oid, 'SELECT')                AS signed_in,
       has_table_privilege('authenticated', oid, 'INSERT, UPDATE, DELETE') AS can_change
FROM pg_class
WHERE relnamespace = 'public'::regnamespace
  AND relname IN ('sale_bikes', 'sale_parts', 'my_sales', 'my_sale_items', 'my_sale_payments')
ORDER BY 1;

-- C3. Read only, after you created the role. Expected: the role Sales, its employees and logins.
SELECT r."Role_Name", COUNT(e."EmployeeID") AS employees, COUNT(e."AuthUserID") AS with_login
FROM public."Role" r
LEFT JOIN public."Employee" e ON e."Role_Role_ID" = r."Role_ID"
WHERE LOWER(BTRIM(r."Role_Name")) = 'sales'
GROUP BY r."Role_Name";

-- C4. OPTIONAL test of the main rules, as a real Sales employee who has a login. It sells a real
--     motorbike and a real part and then ALWAYS ends with an error on purpose, so everything is
--     undone and the result is shown as the error text. Every line must say ok. Numbers are not
--     reused, so the next real shift, sale and payment numbers skip a few.
--     To run it, remove the two comment marks around the block.
/*
DO $$
DECLARE
    v_user  UUID;
    v_emp   INTEGER;
    v_cust  INTEGER;
    v_bike  RECORD;
    v_part  RECORD;
    v_sale  INTEGER;
    v_items JSONB;
    v_got   TEXT;
    v_out   TEXT := '';
BEGIN
    SELECT e."AuthUserID", e."EmployeeID" INTO v_user, v_emp
    FROM public."Employee" e JOIN public."Role" r ON r."Role_ID" = e."Role_Role_ID"
    WHERE LOWER(BTRIM(r."Role_Name")) = 'sales' AND e."AuthUserID" IS NOT NULL LIMIT 1;
    SELECT "CustomerID" INTO v_cust FROM public."Customer" ORDER BY 1 LIMIT 1;
    IF v_user IS NULL OR v_cust IS NULL THEN
        RAISE EXCEPTION 'TEST SKIPPED: needs a Sales employee with a login, and a customer';
    END IF;
    PERFORM set_config('request.jwt.claims', jsonb_build_object('sub', v_user)::text, true);

    -- Not clocked in
    UPDATE public."Attendance" SET "ClockOut" = clock_timestamp()
    WHERE "Employee_EmployeeID" = v_emp AND "ClockOut" IS NULL;
    BEGIN PERFORM public.create_my_bike_sale(v_cust, 1, 1); v_got := 'accepted';
    EXCEPTION WHEN raise_exception THEN v_got := SQLERRM; END;
    v_out := v_out || E'\n' || CASE WHEN v_got = 'NOT_CLOCKED_IN' AND NOT EXISTS (SELECT 1 FROM public.sale_bikes)
        THEN 'ok' ELSE 'WRONG' END || ': not clocked in gave ' || v_got;
    PERFORM public.clock_in();

    -- A motorbike: a changed price, the sale, the same motorbike again
    SELECT * INTO v_bike FROM public.sale_bikes ORDER BY price LIMIT 1;
    IF v_bike.bike_id IS NULL THEN v_out := v_out || E'\nskipped: no motorbike for sale';
    ELSE
        BEGIN PERFORM public.create_my_bike_sale(v_cust, v_bike.bike_id, 1); v_got := 'accepted';
        EXCEPTION WHEN raise_exception THEN v_got := SQLERRM; END;
        v_out := v_out || E'\n' || CASE WHEN v_got = 'PRICE_CHANGED' THEN 'ok' ELSE 'WRONG' END || ': a changed price gave ' || v_got;
        v_sale := public.create_my_bike_sale(v_cust, v_bike.bike_id, v_bike.price);
        BEGIN PERFORM public.create_my_bike_sale(v_cust, v_bike.bike_id, v_bike.price); v_got := 'accepted';
        EXCEPTION WHEN raise_exception THEN v_got := SQLERRM; END;
        v_out := v_out || E'\n' || CASE WHEN v_got = 'BIKE_UNAVAILABLE' THEN 'ok' ELSE 'WRONG' END || ': selling it twice gave ' || v_got;
    END IF;

    -- A spare part: too many, the sale, an instalment first, a full payment, the same payment again
    SELECT * INTO v_part FROM public.sale_parts ORDER BY price LIMIT 1;
    IF v_part.stock_id IS NULL THEN v_out := v_out || E'\nskipped: no spare part in stock';
    ELSE
        v_items := jsonb_build_array(jsonb_build_object('stock_id', v_part.stock_id, 'quantity', v_part.in_stock + 1, 'shown_price', v_part.price));
        BEGIN PERFORM public.create_my_parts_sale(v_cust, v_items); v_got := 'accepted';
        EXCEPTION WHEN raise_exception THEN v_got := SQLERRM; END;
        v_out := v_out || E'\n' || CASE WHEN v_got = 'INSUFFICIENT_STOCK' THEN 'ok' ELSE 'WRONG' END || ': more than the stock gave ' || v_got;
        v_sale := public.create_my_parts_sale(v_cust, jsonb_set(v_items, '{0,quantity}', '1'));
        BEGIN PERFORM public.record_my_sale_payment(v_sale, 'Instalment', 'Cash', v_part.price, v_part.price); v_got := 'accepted';
        EXCEPTION WHEN raise_exception THEN v_got := SQLERRM; END;
        v_out := v_out || E'\n' || CASE WHEN v_got = 'DEPOSIT_REQUIRED' THEN 'ok' ELSE 'WRONG' END || ': an instalment first gave ' || v_got;
        PERFORM public.record_my_sale_payment(v_sale, 'Full Payment', 'Cash', v_part.price, v_part.price);
        v_got := (SELECT "QOH" FROM public."Stock" WHERE "Stock_ID" = v_part.stock_id)::text;
        v_out := v_out || E'\n' || CASE WHEN v_got = (v_part.in_stock - 1)::text THEN 'ok' ELSE 'WRONG' END
            || ': the payment moved the stock from ' || v_part.in_stock || ' to ' || v_got;
        BEGIN PERFORM public.record_my_sale_payment(v_sale, 'Full Payment', 'Cash', v_part.price, v_part.price); v_got := 'accepted';
        EXCEPTION WHEN raise_exception THEN v_got := SQLERRM; END;
        v_out := v_out || E'\n' || CASE WHEN v_got = 'ALREADY_PAID' THEN 'ok' ELSE 'WRONG' END || ': the same payment again gave ' || v_got;
    END IF;

    RAISE EXCEPTION 'TEST RESULT (everything was undone):%', v_out;
END $$;
*/


-- =============================================================================================
-- PART D. ROLLBACK (commented out on purpose)
--
-- Removes the sales pages' views and functions. Sales, payments and customers that were already
-- recorded stay. The wider audit columns also stay: they harm nothing.
-- =============================================================================================
-- DROP VIEW     IF EXISTS public.my_sale_payments;
-- DROP VIEW     IF EXISTS public.my_sale_items;
-- DROP VIEW     IF EXISTS public.my_sales;
-- DROP VIEW     IF EXISTS public.sale_parts;
-- DROP VIEW     IF EXISTS public.sale_bikes;
-- DROP FUNCTION IF EXISTS public.record_my_sale_payment(INTEGER, TEXT, TEXT, NUMERIC, NUMERIC);
-- DROP FUNCTION IF EXISTS public.create_my_parts_sale(INTEGER, JSONB);
-- DROP FUNCTION IF EXISTS public.create_my_bike_sale(INTEGER, INTEGER, NUMERIC);
-- DROP FUNCTION IF EXISTS public.add_sale_customer(TEXT, TEXT, TEXT, TEXT, TEXT, TEXT, TEXT, TEXT, TEXT);
-- DROP FUNCTION IF EXISTS public.search_sale_customers(TEXT);
-- DROP FUNCTION IF EXISTS public.sales_employee_on_shift();
-- DROP FUNCTION IF EXISTS public.can_sell_now();
-- DROP FUNCTION IF EXISTS public.is_sales_employee();
-- NOTIFY pgrst, 'reload schema';
