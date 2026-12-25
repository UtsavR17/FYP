-- Task 73: extra tables rules and functions for the LOCAL SQL test only
-- (tests/task73_sql_check.mjs). NEVER run this on Supabase. The functions are exact copies of the
-- shop repository: docs/Task67_Schema_Changes.sql (B1, B2) and docs/Task68_Schema_Changes.sql (B12).
ALTER TABLE public."Payment" DROP CONSTRAINT IF EXISTS "unique_appointment_payment";
ALTER TABLE public."Payment" ADD COLUMN IF NOT EXISTS "Online_Order_OrderID" INTEGER;
ALTER TABLE public."Payment" DROP CONSTRAINT IF EXISTS "Payment_requires_reference";
ALTER TABLE public."Payment" ADD CONSTRAINT "Payment_requires_reference" CHECK (
    "Sale_SaleID" IS NOT NULL OR "Appointment_AppointmentID" IS NOT NULL OR "Online_Order_OrderID" IS NOT NULL);
ALTER TABLE public."Appointment" ALTER COLUMN "Employee_EmployeeID" DROP NOT NULL;

CREATE OR REPLACE FUNCTION public.appointment_bill_total(p_appointment_id INTEGER)
RETURNS NUMERIC
LANGUAGE sql
STABLE
SECURITY DEFINER
SET search_path = public
AS $$
    SELECT ROUND(
        COALESCE((
            SELECT SUM(COALESCE(v."Cost", 0) * COALESCE(NULLIF(l."Quantity", 0), 1))
            FROM public."appointment_service" l
            JOIN public."Service" v ON v."ServiceID" = l."Service_ServiceID"
            WHERE l."Appointment_AppointmentID" = p_appointment_id), 0)
      + COALESCE((
            SELECT SUM(COALESCE(k."S_Price", 0) * COALESCE(l."Quantity", 0))
            FROM public."Appointment_Stock" l
            JOIN public."Stock" k ON k."Stock_ID" = l."Stock_Stock_ID"
            WHERE l."Appointment_AppointmentID" = p_appointment_id), 0), 2);
$$;

CREATE OR REPLACE FUNCTION public.bill_payment_type(
    p_total NUMERIC, p_earlier_payments BIGINT, p_amount NUMERIC)
RETURNS TEXT
LANGUAGE sql
IMMUTABLE
SET search_path = public
AS $$
    SELECT CASE
        WHEN p_earlier_payments > 0 THEN 'Instalment'
        WHEN p_amount >= p_total    THEN 'Full Payment'
        ELSE 'Deposit'
    END;
$$;

CREATE OR REPLACE FUNCTION public.record_online_bill_payment(
    p_bill_type TEXT, p_bill_id INTEGER, p_amount NUMERIC, p_payment_intent TEXT)
RETURNS TEXT
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = public
AS $$
DECLARE
    v_status   TEXT;
    v_existing RECORD;
    v_total    NUMERIC;
    v_paid     NUMERIC;
    v_count    BIGINT;
    v_order    RECORD;      -- Task 68
BEGIN
    IF p_bill_type IS NULL OR p_bill_type NOT IN ('Appointment', 'Reservation') THEN RAISE EXCEPTION 'UNKNOWN_BILL_TYPE'; END IF;
    IF p_amount IS NULL OR p_amount = 'NaN'::numeric OR p_amount <= 0
       OR p_amount <> ROUND(p_amount, 2) THEN
        RAISE EXCEPTION 'INVALID_AMOUNT';
    END IF;
    IF COALESCE(BTRIM(p_payment_intent), '') = '' THEN RAISE EXCEPTION 'INVALID_PAYMENT_INTENT'; END IF;

    -- Task 68: the balance of a motorbike reservation. Same steps and answers as below.
    IF p_bill_type = 'Reservation' THEN
        SELECT * INTO v_order FROM public."Online_Order"
        WHERE "OrderID" = p_bill_id AND "OrderType" = 'Reservation' FOR UPDATE;
        SELECT "Sale_SaleID" AS sale_id, "Online_Order_OrderID" AS order_id INTO v_existing
        FROM public."Payment" WHERE "StripePaymentIntentID" = p_payment_intent;
        IF FOUND THEN
            -- On the sale, or on the order after a cancellation.
            IF v_existing.sale_id = v_order."Sale_SaleID" OR v_existing.order_id = p_bill_id THEN
                RETURN 'already_paid';
            END IF;
            RAISE EXCEPTION 'PAYMENT_INTENT_IN_USE';
        END IF;
        -- Cancelled, collected, or fully refunded while the customer was on the Stripe page.
        IF v_order."Status" IS DISTINCT FROM 'Paid' OR v_order."Sale_SaleID" IS NULL
           OR (v_order."RefundedAmount" > 0 AND v_order."RefundedAmount" >= v_order."TotalAmount") THEN
            RETURN 'refund_required';
        END IF;
        -- Waits for a payment that is being saved at the counter.
        SELECT "TotalAmount" INTO v_total
        FROM public."Sale" WHERE "SaleID" = v_order."Sale_SaleID" FOR UPDATE;
        SELECT COALESCE(SUM("AmountPaid"), 0), COUNT(*) INTO v_paid, v_count
        FROM public."Payment" WHERE "Sale_SaleID" = v_order."Sale_SaleID";
        IF p_amount > v_total - v_paid THEN RETURN 'refund_required'; END IF;
        INSERT INTO public."Payment"
            ("PaymentDate", "AmountPaid", "PaymentMethod", "PaymentType", "Sale_SaleID", "StripePaymentIntentID")
        VALUES
            ((now() AT TIME ZONE 'Indian/Mauritius')::date, p_amount, 'Online',
             public.bill_payment_type(v_total, v_count, p_amount), v_order."Sale_SaleID", p_payment_intent);
        RETURN 'paid';
    END IF;

    -- FOR UPDATE, not a weaker lock: saving any payment for this appointment needs a share of the
    -- same row (foreign key), so a payment being saved at the counter is finished before the
    -- balance is read below, and two webhook calls for one appointment take turns.
    SELECT "Status" INTO v_status
    FROM public."Appointment" WHERE "AppointmentID" = p_bill_id FOR UPDATE;

    -- Before any other rule: a repeated event must never lead to a refund of a recorded payment.
    SELECT "Appointment_AppointmentID" AS appointment_id INTO v_existing
    FROM public."Payment" WHERE "StripePaymentIntentID" = p_payment_intent;
    IF FOUND THEN
        IF v_existing.appointment_id IS DISTINCT FROM p_bill_id THEN
            RAISE EXCEPTION 'PAYMENT_INTENT_IN_USE';
        END IF;
        RETURN 'already_paid';
    END IF;

    -- NULL status: the appointment was deleted while the customer was on the Stripe page.
    IF v_status IS DISTINCT FROM 'Completed' THEN RETURN 'refund_required'; END IF;

    v_total := public.appointment_bill_total(p_bill_id);
    SELECT COALESCE(SUM("AmountPaid"), 0), COUNT(*) INTO v_paid, v_count
    FROM public."Payment" WHERE "Appointment_AppointmentID" = p_bill_id;
    IF p_amount > v_total - v_paid THEN RETURN 'refund_required'; END IF;

    INSERT INTO public."Payment"
        ("PaymentDate", "AmountPaid", "PaymentMethod", "PaymentType",
         "Appointment_AppointmentID", "StripePaymentIntentID")
    VALUES
        ((now() AT TIME ZONE 'Indian/Mauritius')::date, p_amount, 'Online',
         public.bill_payment_type(v_total, v_count, p_amount), p_bill_id, p_payment_intent);
    RETURN 'paid';
END $$;

REVOKE ALL ON FUNCTION public.appointment_bill_total(INTEGER) FROM PUBLIC, anon, authenticated, service_role;
REVOKE ALL ON FUNCTION public.bill_payment_type(NUMERIC, BIGINT, NUMERIC) FROM PUBLIC, anon, authenticated, service_role;
REVOKE ALL ON FUNCTION public.record_online_bill_payment(TEXT, INTEGER, NUMERIC, TEXT) FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.record_online_bill_payment(TEXT, INTEGER, NUMERIC, TEXT) TO service_role;
