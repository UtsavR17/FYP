-- Task 70: extra base objects for the LOCAL SQL test only (tests/task70_sql_check.mjs).
-- NEVER run this on Supabase. The tables themselves come from database_codes/ (creating_tables.sql,
-- phase_3.sql, adding_uniqueness.sql and Sales_SpareParts.sql); this file adds what is not there.

-- @@ PART 1: stand-ins for Supabase, run before the tables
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
CREATE FUNCTION public.is_staff() RETURNS BOOLEAN LANGUAGE sql STABLE SECURITY DEFINER
SET search_path = public AS $$
    SELECT EXISTS (SELECT 1 FROM public."Staff_User" WHERE "AuthUserID" = auth.uid());
$$;

-- @@ PART 2: later changes, run after the tables
ALTER TABLE public."Stock" ALTER COLUMN "Size" DROP NOT NULL;
ALTER TABLE public."Payment" ADD COLUMN "StripePaymentIntentID" VARCHAR(255);
ALTER TABLE public."Employee" ADD COLUMN "AuthUserID" UUID UNIQUE REFERENCES auth.users (id);
ALTER TABLE public."Stock" ALTER COLUMN "Updated_By" TYPE VARCHAR(100), ALTER COLUMN "Created_By" TYPE VARCHAR(100);

-- Since Task 35 only staff may use the tables directly
DO $$ DECLARE t TEXT; BEGIN
    FOREACH t IN ARRAY ARRAY['Employee', 'Role', 'Customer', 'Brand', 'Model', 'Category', 'Spare_Parts', 'Stock',
                             'New_MotorBike', 'Sale', 'Payment'] LOOP
        EXECUTE format('ALTER TABLE public.%I ENABLE ROW LEVEL SECURITY', t);
        EXECUTE format('DROP POLICY IF EXISTS "admin_full_access" ON public.%I', t);
        EXECUTE format('CREATE POLICY "admin_full_access" ON public.%I FOR ALL TO authenticated
                        USING (public.is_staff()) WITH CHECK (public.is_staff())', t);
    END LOOP; END $$;

-- ---- Copied from Employee_Portal.sql (Task 50) ----
CREATE TABLE IF NOT EXISTS public."Attendance" (
    "AttendanceID"        INTEGER      GENERATED ALWAYS AS IDENTITY,
    "Employee_EmployeeID" INTEGER      NOT NULL,
    "ClockIn"             TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    "ClockOut"            TIMESTAMPTZ,
    "Date_Created"        TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    "Created_By"          VARCHAR(100) NOT NULL DEFAULT 'system',
    "Date_Updated"        TIMESTAMPTZ,
    "Updated_By"          VARCHAR(100),
    CONSTRAINT "Attendance_PK" PRIMARY KEY ("AttendanceID"),
    CONSTRAINT "Attendance_Employee_FK" FOREIGN KEY ("Employee_EmployeeID")
        REFERENCES public."Employee" ("EmployeeID"),
    CONSTRAINT "Attendance_Times_check"
        CHECK ("ClockOut" IS NULL OR "ClockOut" > "ClockIn")
);
CREATE UNIQUE INDEX IF NOT EXISTS "Attendance_one_open_shift"
    ON public."Attendance" ("Employee_EmployeeID")
    WHERE "ClockOut" IS NULL;
CREATE OR REPLACE TRIGGER audit_attendance
    BEFORE INSERT OR UPDATE ON public."Attendance"
    FOR EACH ROW EXECUTE FUNCTION set_audit_fields();
ALTER TABLE public."Attendance"    ENABLE ROW LEVEL SECURITY;
CREATE POLICY "admin_full_access" ON public."Attendance"
    FOR ALL TO authenticated
    USING (public.is_staff()) WITH CHECK (public.is_staff());

CREATE OR REPLACE FUNCTION public.current_employee_id()
RETURNS INTEGER LANGUAGE sql STABLE SECURITY DEFINER
SET search_path = public AS $$
    SELECT "EmployeeID" FROM public."Employee" WHERE "AuthUserID" = auth.uid();
$$;
CREATE OR REPLACE FUNCTION public.mu_today()
RETURNS DATE LANGUAGE sql STABLE
SET search_path = public AS $$
    SELECT (NOW() AT TIME ZONE 'Indian/Mauritius')::date;
$$;
CREATE OR REPLACE FUNCTION public.shift_hours(p_in TIMESTAMPTZ, p_out TIMESTAMPTZ)
RETURNS NUMERIC LANGUAGE sql IMMUTABLE
SET search_path = public AS $$
    SELECT CASE
        WHEN p_out IS NULL THEN 0::numeric
        ELSE ROUND(LEAST(12, EXTRACT(EPOCH FROM (p_out - p_in)) / 3600.0)::numeric, 2)
    END;
$$;
CREATE OR REPLACE FUNCTION public.clock_in()
RETURNS INTEGER LANGUAGE plpgsql SECURITY DEFINER
SET search_path = public AS $$
DECLARE
    v_emp INTEGER := public.current_employee_id();
    v_id  INTEGER;
BEGIN
    IF v_emp IS NULL THEN RAISE EXCEPTION 'NOT_EMPLOYEE'; END IF;
    BEGIN
        INSERT INTO public."Attendance" ("Employee_EmployeeID", "ClockIn")
        VALUES (v_emp, clock_timestamp())
        RETURNING "AttendanceID" INTO v_id;
    EXCEPTION WHEN unique_violation THEN
        RAISE EXCEPTION 'ALREADY_CLOCKED_IN';
    END;
    RETURN v_id;
END $$;
CREATE OR REPLACE FUNCTION public.clock_out()
RETURNS NUMERIC LANGUAGE plpgsql SECURITY DEFINER
SET search_path = public AS $$
DECLARE
    v_emp INTEGER := public.current_employee_id();
    v_in  TIMESTAMPTZ;
    v_out TIMESTAMPTZ := clock_timestamp();
BEGIN
    IF v_emp IS NULL THEN RAISE EXCEPTION 'NOT_EMPLOYEE'; END IF;
    UPDATE public."Attendance"
       SET "ClockOut" = v_out
     WHERE "Employee_EmployeeID" = v_emp AND "ClockOut" IS NULL
    RETURNING "ClockIn" INTO v_in;
    IF NOT FOUND THEN RAISE EXCEPTION 'NOT_CLOCKED_IN'; END IF;
    RETURN public.shift_hours(v_in, v_out);
END $$;

-- ---- From Task68_Schema_Changes.sql (shop repo): only the columns that a hold uses ----
CREATE TABLE public."Reservation_Application" (
    "ApplicationID"        INTEGER       GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    "Customer_CustomerID"  INTEGER       NOT NULL,
    "New_MotorBike_NB_ID"  INTEGER       NOT NULL,
    "Status"               VARCHAR(10)   NOT NULL DEFAULT 'Pending',
    "DecideBy"             TIMESTAMPTZ   NOT NULL,
    "PayBy"                TIMESTAMPTZ
);
ALTER TABLE public."Reservation_Application" ENABLE ROW LEVEL SECURITY;
CREATE OR REPLACE VIEW public.reservation_holds AS
SELECT "ApplicationID" AS application_id, "New_MotorBike_NB_ID" AS bike_id,
       "Customer_CustomerID" AS customer_id, "Status" AS status
FROM public."Reservation_Application"
WHERE ("Status" = 'Pending'  AND "DecideBy" > now())
   OR ("Status" = 'Approved' AND "PayBy"    > now());
REVOKE ALL ON public.reservation_holds FROM PUBLIC, anon, authenticated, service_role;
