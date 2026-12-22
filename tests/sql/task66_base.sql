-- Task 66: base schema for the LOCAL SQL test only (tests/task66_sql_check.mjs).
-- NEVER run this on Supabase. It builds a throwaway in-memory database.
--
-- Part 1 is a small stand-in for the Supabase roles, auth schema and the tables the order SQL needs.
-- Part 2 is copied word for word from the SQL that was run on the real project (Tasks 39, 40, 41,
-- 50 and 54, the audit trigger and the sales stock trigger), so the new trigger is tested against
-- the real finalize_online_order.

-- =====================================================================
-- PART 1: stand-ins
-- =====================================================================
CREATE ROLE anon;
CREATE ROLE authenticated;
CREATE ROLE service_role BYPASSRLS;
CREATE SCHEMA auth;
CREATE TABLE auth.users (id UUID PRIMARY KEY, email TEXT);
CREATE FUNCTION auth.uid() RETURNS UUID LANGUAGE sql STABLE AS $$
    SELECT (NULLIF(current_setting('request.jwt.claims', true), '')::jsonb ->> 'sub')::uuid;
$$;
GRANT USAGE ON SCHEMA public, auth TO anon, authenticated, service_role;
GRANT EXECUTE ON FUNCTION auth.uid() TO anon, authenticated, service_role;
-- Supabase gives new objects in public to all three roles by default
ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT ALL ON TABLES TO anon, authenticated, service_role;
ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT ALL ON FUNCTIONS TO anon, authenticated, service_role;

CREATE TABLE public."Staff_User" ("AuthUserID" UUID PRIMARY KEY);
CREATE TABLE public."Role" (
    "Role_ID" INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    "Role_Name" VARCHAR(15) NOT NULL UNIQUE, "HourlyRate" NUMERIC(10,2) NOT NULL);
CREATE TABLE public."Employee" (
    "EmployeeID" INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    "FirstName" VARCHAR(50) NOT NULL, "LastName" VARCHAR(50) NOT NULL,
    "Role_Role_ID" INTEGER NOT NULL REFERENCES public."Role" ("Role_ID"),
    "AuthUserID" UUID UNIQUE REFERENCES auth.users (id));
CREATE TABLE public."Customer" (
    "CustomerID" INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    "FirstName" VARCHAR(50) NOT NULL, "LastName" VARCHAR(50) NOT NULL, "Email" VARCHAR(100) NOT NULL);
CREATE TABLE public."Stock" (
    "Stock_ID" INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY, "QOH" INTEGER NOT NULL CHECK ("QOH" >= 0));
CREATE TABLE public."New_MotorBike" (
    "NB_ID" INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY, "Status" VARCHAR(20) NOT NULL);
CREATE TABLE public."Sale" (
    "SaleID" INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    "SaleDate" DATE NOT NULL, "TotalAmount" NUMERIC(10,2) NOT NULL,
    "Customer_CustomerID" INTEGER NOT NULL, "New_MotorBike_NB_ID" INTEGER,
    "SaleType" VARCHAR(20) NOT NULL DEFAULT 'Motorcycle', "StockDeducted" BOOLEAN NOT NULL DEFAULT FALSE);
CREATE TABLE public."Sale_Item" (
    "Sale_SaleID" INTEGER, "Stock_Stock_ID" INTEGER, "ItemDescription" VARCHAR(200), "Quantity" INTEGER);
CREATE TABLE public."Payment" (
    "PaymentID" INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    "PaymentDate" DATE NOT NULL, "AmountPaid" NUMERIC(10,2) NOT NULL,
    "PaymentMethod" VARCHAR(20) NOT NULL, "PaymentType" VARCHAR(20) NOT NULL,
    "Sale_SaleID" INTEGER, "Appointment_AppointmentID" INTEGER,
    "Date_Created" TIMESTAMPTZ NOT NULL DEFAULT NOW(), "Created_By" VARCHAR(100) NOT NULL DEFAULT 'system',
    "Date_Updated" TIMESTAMPTZ, "Updated_By" VARCHAR(100));
ALTER TABLE public."Employee" ENABLE ROW LEVEL SECURITY;
ALTER TABLE public."Role"     ENABLE ROW LEVEL SECURITY;
ALTER TABLE public."Customer" ENABLE ROW LEVEL SECURITY;

CREATE FUNCTION public.is_staff() RETURNS BOOLEAN LANGUAGE sql STABLE SECURITY DEFINER
SET search_path = public AS $$
    SELECT EXISTS (SELECT 1 FROM public."Staff_User" WHERE "AuthUserID" = auth.uid());
$$;

-- =====================================================================
-- PART 2: copied from the SQL run on the real project
-- =====================================================================

-- ---- Audit trigger function ----
CREATE OR REPLACE FUNCTION set_audit_fields()
RETURNS TRIGGER AS $$
BEGIN
    IF (TG_OP = 'INSERT') THEN
        NEW."Date_Created" := NOW();
        NEW."Created_By"  := COALESCE(
            (SELECT email FROM auth.users WHERE id = auth.uid()),
            'system'
        );
        -- On INSERT, ensuring update fields are NULL
        NEW."Date_Updated" := NULL;
        NEW."Updated_By"   := NULL;

    ELSIF (TG_OP = 'UPDATE') THEN
        -- Preserve  original Date_Created and Created_By - pas overwrite them
        NEW."Date_Created" := OLD."Date_Created";
        NEW."Created_By"   := OLD."Created_By";
        -- Set the update audit fields
        NEW."Date_Updated" := NOW();
        NEW."Updated_By"   := COALESCE(
            (SELECT email FROM auth.users WHERE id = auth.uid()),
            'system'
        );
    END IF;

    RETURN NEW;
END;
$$ LANGUAGE plpgsql SECURITY DEFINER;

-- ---- Task 39: orders, access rules and payment references ----
-- 2. Online orders
CREATE TABLE IF NOT EXISTS public."Online_Order" (
    "OrderID"             INTEGER       GENERATED ALWAYS AS IDENTITY,
    "OrderDate"           DATE          NOT NULL
                          DEFAULT ((now() AT TIME ZONE 'Indian/Mauritius')::date),
    "Customer_CustomerID" INTEGER       NOT NULL,
    "Status"              VARCHAR(20)   NOT NULL DEFAULT 'Pending Payment',
    "FulfilmentMethod"    VARCHAR(10)   NOT NULL,
    "DeliveryStreet"      VARCHAR(50),
    "DeliveryTown"        VARCHAR(60),
    "DeliveryPostCode"    VARCHAR(10),
    "DeliveryPhone"       VARCHAR(20),
    "EstimatedDate"       DATE,
    "TotalAmount"         NUMERIC(10,2) NOT NULL,
    "StripeSessionID"     VARCHAR(255),
    "PaidAt"              TIMESTAMPTZ,
    "Date_Created"        TIMESTAMPTZ   NOT NULL DEFAULT NOW(),
    "Created_By"          VARCHAR(100)  NOT NULL DEFAULT 'system',
    "Date_Updated"        TIMESTAMPTZ,
    "Updated_By"          VARCHAR(100),

    CONSTRAINT "Online_Order_PK" PRIMARY KEY ("OrderID"),
    CONSTRAINT "Online_Order_Customer_FK" FOREIGN KEY ("Customer_CustomerID")
        REFERENCES public."Customer" ("CustomerID"),
    CONSTRAINT "Online_Order_Status_check" CHECK ("Status" IN
        ('Pending Payment', 'Paid', 'Processing', 'Ready for Pickup',
         'Out for Delivery', 'Completed', 'Cancelled')),
    CONSTRAINT "Online_Order_Fulfilment_check"
        CHECK ("FulfilmentMethod" IN ('Delivery', 'Pickup')),
    CONSTRAINT "Online_Order_Delivery_check" CHECK (
        "FulfilmentMethod" = 'Pickup'
        OR ("DeliveryStreet" IS NOT NULL AND "DeliveryTown" IS NOT NULL
            AND "DeliveryPhone" IS NOT NULL)),
    CONSTRAINT "Online_Order_Total_check" CHECK ("TotalAmount" >= 0),
    CONSTRAINT "Online_Order_StripeSession_unique" UNIQUE ("StripeSessionID")
);

CREATE OR REPLACE TRIGGER audit_online_order
    BEFORE INSERT OR UPDATE ON public."Online_Order"
    FOR EACH ROW EXECUTE FUNCTION set_audit_fields();

CREATE TABLE IF NOT EXISTS public."Online_Order_Item" (
    "OrderItemID"          INTEGER       GENERATED ALWAYS AS IDENTITY,
    "Online_Order_OrderID" INTEGER       NOT NULL,
    "Stock_Stock_ID"       INTEGER       NOT NULL,
    "ItemDescription"      VARCHAR(200)  NOT NULL,
    "Quantity"             INTEGER       NOT NULL,
    "UnitPrice"            NUMERIC(10,2) NOT NULL,

    CONSTRAINT "Online_Order_Item_PK" PRIMARY KEY ("OrderItemID"),
    CONSTRAINT "Online_Order_Item_Order_FK" FOREIGN KEY ("Online_Order_OrderID")
        REFERENCES public."Online_Order" ("OrderID"),
    CONSTRAINT "Online_Order_Item_Stock_FK" FOREIGN KEY ("Stock_Stock_ID")
        REFERENCES public."Stock" ("Stock_ID"),
    CONSTRAINT "Online_Order_Item_Qty_check" CHECK ("Quantity" BETWEEN 1 AND 10),
    CONSTRAINT "Online_Order_Item_unique" UNIQUE ("Online_Order_OrderID", "Stock_Stock_ID")
);

REVOKE ALL ON public."Online_Order", public."Online_Order_Item" FROM anon, authenticated;
GRANT SELECT, INSERT, UPDATE, DELETE ON public."Online_Order", public."Online_Order_Item"
    TO authenticated;
ALTER TABLE public."Online_Order"      ENABLE ROW LEVEL SECURITY;
ALTER TABLE public."Online_Order_Item" ENABLE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS "admin_full_access" ON public."Online_Order";
CREATE POLICY "admin_full_access" ON public."Online_Order"
    FOR ALL TO authenticated
    USING (public.is_staff()) WITH CHECK (public.is_staff());
DROP POLICY IF EXISTS "admin_full_access" ON public."Online_Order_Item";
CREATE POLICY "admin_full_access" ON public."Online_Order_Item"
    FOR ALL TO authenticated
    USING (public.is_staff()) WITH CHECK (public.is_staff());
-- Customers get NO direct table access: they use the views and functions below.

-- 3. Payment can now reference an online order, and stores the Stripe id
ALTER TABLE public."Payment"
    ADD COLUMN IF NOT EXISTS "Online_Order_OrderID"    INTEGER
        REFERENCES public."Online_Order" ("OrderID"),
    ADD COLUMN IF NOT EXISTS "StripePaymentIntentID"   VARCHAR(255);

CREATE UNIQUE INDEX IF NOT EXISTS "Payment_StripePI_unique"
    ON public."Payment" ("StripePaymentIntentID")
    WHERE "StripePaymentIntentID" IS NOT NULL;

-- Replace the old "sale or appointment" check with "at least one of three"
DO $$
DECLARE c RECORD;
BEGIN
    FOR c IN
        SELECT conname FROM pg_constraint
        WHERE conrelid = 'public."Payment"'::regclass AND contype = 'c'
          AND pg_get_constraintdef(oid) ILIKE '%Sale_SaleID%'
          AND pg_get_constraintdef(oid) ILIKE '%Appointment_AppointmentID%'
    LOOP
        EXECUTE format('ALTER TABLE public."Payment" DROP CONSTRAINT %I', c.conname);
    END LOOP;
END $$;

ALTER TABLE public."Payment"
    ADD CONSTRAINT "Payment_requires_reference" CHECK (
        num_nonnulls("Sale_SaleID", "Appointment_AppointmentID", "Online_Order_OrderID") >= 1);
ALTER TABLE public."Payment" DROP CONSTRAINT IF EXISTS "Payment_order_exclusive";
ALTER TABLE public."Payment"
    ADD CONSTRAINT "Payment_order_exclusive" CHECK (
        "Online_Order_OrderID" IS NULL
        OR ("Sale_SaleID" IS NULL AND "Appointment_AppointmentID" IS NULL));

-- ---- Audit trigger on Payment ----
CREATE OR REPLACE TRIGGER audit_payment
    BEFORE INSERT OR UPDATE ON public."Payment"
    FOR EACH ROW EXECUTE FUNCTION set_audit_fields();

-- ---- Task 39: expired checkout ----
CREATE OR REPLACE FUNCTION public.expire_online_order(p_order_id INTEGER, p_session_id TEXT)
RETURNS BOOLEAN LANGUAGE plpgsql SECURITY DEFINER SET search_path = public AS $$
BEGIN
    UPDATE public."Online_Order" SET "Status" = 'Cancelled'
    WHERE "OrderID" = p_order_id
      AND "StripeSessionID" = p_session_id
      AND "Status" = 'Pending Payment';
    RETURN FOUND;
END $$;

-- ---- Task 40: staff cancellation ----
CREATE OR REPLACE FUNCTION public.cancel_paid_online_order(p_order_id INTEGER)
RETURNS BOOLEAN LANGUAGE plpgsql SECURITY DEFINER
SET search_path = public AS $$
DECLARE
    v_status TEXT;
    v_item   RECORD;
BEGIN
    IF NOT public.is_staff() THEN
        RAISE EXCEPTION 'NOT_STAFF';
    END IF;

    SELECT "Status" INTO v_status
    FROM public."Online_Order" WHERE "OrderID" = p_order_id FOR UPDATE;
    IF NOT FOUND THEN RAISE EXCEPTION 'ORDER_NOT_FOUND'; END IF;
    IF v_status NOT IN ('Paid', 'Processing') THEN
        RAISE EXCEPTION 'NOT_CANCELLABLE';
    END IF;

    FOR v_item IN
        SELECT * FROM public."Online_Order_Item" WHERE "Online_Order_OrderID" = p_order_id
    LOOP
        UPDATE public."Stock" SET "QOH" = "QOH" + v_item."Quantity"
        WHERE "Stock_ID" = v_item."Stock_Stock_ID";
    END LOOP;

    UPDATE public."Online_Order" SET "Status" = 'Cancelled' WHERE "OrderID" = p_order_id;
    RETURN TRUE;
END $$;

REVOKE ALL ON FUNCTION public.cancel_paid_online_order(INTEGER) FROM PUBLIC, anon;
GRANT EXECUTE ON FUNCTION public.cancel_paid_online_order(INTEGER) TO authenticated;

-- ---- Task 41: reservation columns and rules ----
ALTER TABLE public."Online_Order"
    ADD COLUMN IF NOT EXISTS "OrderType"             VARCHAR(12)   NOT NULL DEFAULT 'Parts',
    ADD COLUMN IF NOT EXISTS "New_MotorBike_NB_ID"   INTEGER
        REFERENCES public."New_MotorBike" ("NB_ID"),
    ADD COLUMN IF NOT EXISTS "Sale_SaleID"           INTEGER
        REFERENCES public."Sale" ("SaleID"),
    ADD COLUMN IF NOT EXISTS "BikeDescription"       VARCHAR(200),
    ADD COLUMN IF NOT EXISTS "BikePrice"             NUMERIC(10,2),
    ADD COLUMN IF NOT EXISTS "ReservedUntil"         DATE,
    ADD COLUMN IF NOT EXISTS "StripePaymentIntentID" VARCHAR(255);

ALTER TABLE public."Online_Order" DROP CONSTRAINT IF EXISTS "Online_Order_Type_check";
ALTER TABLE public."Online_Order"
    ADD CONSTRAINT "Online_Order_Type_check"
        CHECK ("OrderType" IN ('Parts', 'Reservation'));

ALTER TABLE public."Online_Order" DROP CONSTRAINT IF EXISTS "Online_Order_Reservation_check";
ALTER TABLE public."Online_Order"
    ADD CONSTRAINT "Online_Order_Reservation_check" CHECK (
        ("OrderType" = 'Parts'
            AND "New_MotorBike_NB_ID" IS NULL AND "Sale_SaleID" IS NULL)
        OR ("OrderType" = 'Reservation'
            AND "New_MotorBike_NB_ID" IS NOT NULL
            AND "BikeDescription" IS NOT NULL AND "BikePrice" IS NOT NULL
            AND "ReservedUntil" IS NOT NULL AND "FulfilmentMethod" = 'Pickup'));

-- at most one paid or collected reservation per bike, and one order per sale
CREATE UNIQUE INDEX IF NOT EXISTS "Online_Order_one_active_reservation_per_bike"
    ON public."Online_Order" ("New_MotorBike_NB_ID")
    WHERE "OrderType" = 'Reservation' AND "Status" IN ('Paid', 'Completed');
CREATE UNIQUE INDEX IF NOT EXISTS "Online_Order_sale_unique"
    ON public."Online_Order" ("Sale_SaleID") WHERE "Sale_SaleID" IS NOT NULL;

-- ---- Task 41: the payment function ----
CREATE OR REPLACE FUNCTION public.finalize_online_order(
    p_order_id INTEGER, p_session_id TEXT, p_payment_intent TEXT)
RETURNS TEXT LANGUAGE plpgsql SECURITY DEFINER SET search_path = public AS $$
DECLARE
    v_order       RECORD;
    v_item        RECORD;
    v_bike_status TEXT;
    v_sale_id     INTEGER;
    v_today       DATE := (now() AT TIME ZONE 'Indian/Mauritius')::date;
BEGIN
    SELECT * INTO v_order FROM public."Online_Order"
    WHERE "OrderID" = p_order_id FOR UPDATE;
    IF NOT FOUND THEN RAISE EXCEPTION 'ORDER_NOT_FOUND'; END IF;
    IF v_order."StripeSessionID" IS DISTINCT FROM p_session_id THEN
        RAISE EXCEPTION 'SESSION_MISMATCH';
    END IF;

    IF v_order."Status" <> 'Pending Payment' THEN
        IF v_order."PaidAt" IS NOT NULL THEN RETURN 'already_paid'; END IF;
        RETURN 'refund_required';
    END IF;

    BEGIN
        IF v_order."OrderType" = 'Reservation' THEN
            SELECT "Status" INTO v_bike_status FROM public."New_MotorBike"
            WHERE "NB_ID" = v_order."New_MotorBike_NB_ID" FOR UPDATE;
            IF NOT FOUND OR v_bike_status <> 'Available' THEN
                RAISE EXCEPTION 'BIKE_UNAVAILABLE';
            END IF;

            UPDATE public."New_MotorBike" SET "Status" = 'Sold'
            WHERE "NB_ID" = v_order."New_MotorBike_NB_ID";

            INSERT INTO public."Sale"
                ("SaleDate", "TotalAmount", "Customer_CustomerID", "New_MotorBike_NB_ID")
            VALUES
                (v_today, v_order."BikePrice", v_order."Customer_CustomerID",
                 v_order."New_MotorBike_NB_ID")
            RETURNING "SaleID" INTO v_sale_id;

            UPDATE public."Online_Order"
            SET "Status" = 'Paid', "PaidAt" = now(), "Sale_SaleID" = v_sale_id,
                "ReservedUntil" = v_today + 7, "StripePaymentIntentID" = p_payment_intent
            WHERE "OrderID" = p_order_id;

            INSERT INTO public."Payment"
                ("PaymentDate", "AmountPaid", "PaymentMethod", "PaymentType",
                 "Sale_SaleID", "StripePaymentIntentID")
            VALUES
                (v_today, v_order."TotalAmount", 'Online', 'Deposit',
                 v_sale_id, p_payment_intent);
        ELSE
            FOR v_item IN
                SELECT * FROM public."Online_Order_Item"
                WHERE "Online_Order_OrderID" = p_order_id
            LOOP
                UPDATE public."Stock" SET "QOH" = "QOH" - v_item."Quantity"
                WHERE "Stock_ID" = v_item."Stock_Stock_ID" AND "QOH" >= v_item."Quantity";
                IF NOT FOUND THEN RAISE EXCEPTION 'INSUFFICIENT_STOCK'; END IF;
            END LOOP;

            UPDATE public."Online_Order"
            SET "Status" = 'Paid', "PaidAt" = now(), "StripePaymentIntentID" = p_payment_intent
            WHERE "OrderID" = p_order_id;

            INSERT INTO public."Payment"
                ("PaymentDate", "AmountPaid", "PaymentMethod", "PaymentType",
                 "Online_Order_OrderID", "StripePaymentIntentID")
            VALUES
                (v_today, v_order."TotalAmount", 'Online', 'Full Payment',
                 p_order_id, p_payment_intent);
        END IF;
    EXCEPTION WHEN raise_exception THEN
        UPDATE public."Online_Order" SET "Status" = 'Cancelled' WHERE "OrderID" = p_order_id;
        RETURN 'refund_required';
    END;

    RETURN 'paid';
END $$;

REVOKE ALL ON FUNCTION public.finalize_online_order(INTEGER, TEXT, TEXT)
    FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.finalize_online_order(INTEGER, TEXT, TEXT) TO service_role;

-- ---- Task 54: card and refund details ----
ALTER TABLE public."Online_Order"
    ADD COLUMN IF NOT EXISTS "StripeChargeID" VARCHAR(255),
    ADD COLUMN IF NOT EXISTS "CardBrand"      VARCHAR(20),
    ADD COLUMN IF NOT EXISTS "CardLast4"      VARCHAR(4),
    ADD COLUMN IF NOT EXISTS "ReceiptUrl"     TEXT,
    ADD COLUMN IF NOT EXISTS "RefundedAmount" NUMERIC(10,2) NOT NULL DEFAULT 0,
    ADD COLUMN IF NOT EXISTS "RefundedAt"     TIMESTAMPTZ;

ALTER TABLE public."Online_Order" DROP CONSTRAINT IF EXISTS "Online_Order_Refund_check";
ALTER TABLE public."Online_Order"
    ADD CONSTRAINT "Online_Order_Refund_check"
        CHECK ("RefundedAmount" >= 0 AND "RefundedAmount" <= "TotalAmount");

ALTER TABLE public."Online_Order" DROP CONSTRAINT IF EXISTS "Online_Order_CardLast4_check";
ALTER TABLE public."Online_Order"
    ADD CONSTRAINT "Online_Order_CardLast4_check"
        CHECK ("CardLast4" IS NULL OR "CardLast4" ~ '^[0-9]{4}$');

-- Refund events find the order by its PaymentIntent (run check 3 first)
CREATE UNIQUE INDEX IF NOT EXISTS "Online_Order_StripePI_unique"
    ON public."Online_Order" ("StripePaymentIntentID")
    WHERE "StripePaymentIntentID" IS NOT NULL;

-- ---- Sales: stock taken by a payment ----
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

-- ---- Task 50: who is signed in ----
CREATE OR REPLACE FUNCTION public.current_employee_id()
RETURNS INTEGER LANGUAGE sql STABLE SECURITY DEFINER
SET search_path = public AS $$
    SELECT "EmployeeID" FROM public."Employee" WHERE "AuthUserID" = auth.uid();
$$;


REVOKE ALL ON FUNCTION public.current_employee_id() FROM PUBLIC, anon;
GRANT EXECUTE ON FUNCTION public.current_employee_id() TO authenticated;
