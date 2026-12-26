// Runs docs/employee_job_parts.sql on a throwaway in-memory Postgres (PGlite), with the real tables
// and the real bill function. It can never touch Supabase.
//
//     PGLITE_DIR=C:/some/folder node tests/employee_job_parts_sql_check.mjs             the checks
//     PGLITE_DIR=C:/some/folder node tests/employee_job_parts_sql_check.mjs --mutate    break each rule in turn
//
// PGLITE_DIR: see tests/task70_sql_check.mjs. Not covered (PGlite has one connection): two people at
// the same moment. Checked instead: both functions lock the appointment first.
//
// The checks carry the numbers of the rules in the SQL file (R1 to R5).
import { readFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

const here = dirname(fileURLToPath(import.meta.url));
if (!process.env.PGLITE_DIR) {
  console.error('Set PGLITE_DIR to the folder where @electric-sql/pglite is installed.');
  process.exit(2);
}
const { PGlite } = await import(
  pathToFileURL(join(process.env.PGLITE_DIR, 'node_modules/@electric-sql/pglite/dist/index.js')).href
);
const read = (p) => readFileSync(join(here, p), 'utf8').replace(/^\uFEFF/, '').replace(/\r\n/g, '\n');
const cut = (text, from, to) => {
  const a = text.indexOf(from);
  const b = to ? text.indexOf(to, a) : text.length;
  if (a < 0 || b < 0) throw new Error(`text not found: ${a < 0 ? from : to}`);
  return text.slice(a, b);
};
const codes = (f) => read(`../database_codes/${f}`);
const EXTRA = read('sql/task70_base.sql');
const SALE_GUARD = cut(read('../docs/payment_overpay_guard.sql'), 'BEGIN;\n', '-- PART C. CHECKS AFTER');
const BASE = [
  cut(EXTRA, '-- @@ PART 1', '-- @@ PART 2'),
  codes('creating_tables.sql'),
  codes('phase_3.sql').split('-- PO_NewMotorBike')[0],
  cut(codes('adding_uniqueness.sql'), '-- STEP 2: Add UNIQUE'),
  cut(EXTRA, '-- @@ PART 2'),
  cut(codes('Sales_SpareParts.sql'), '-- SECTION 1. SALE', '-- SECTION 4. VERIFICATION'),
  cut(read('../docs/task70_employee_sales.sql'), 'BEGIN;\n', '-- PART C. CHECKS AFTER'),
  read('sql/task73_base.sql'),
  // From Employee_Portal.sql (Task 50) and Task 35: the role flag, staff-only access; my_jobs shortened
  `ALTER TABLE public."Role" ADD COLUMN IF NOT EXISTS "CanTakeAppointments" BOOLEAN NOT NULL DEFAULT FALSE;
   CREATE VIEW public.my_jobs AS SELECT "AppointmentID" AS appointment_id FROM public."Appointment"
     WHERE "Employee_EmployeeID" = public.current_employee_id();
   ALTER TABLE public."Appointment" ALTER COLUMN "Updated_By" TYPE VARCHAR(100);
   DROP POLICY IF EXISTS "admin_full_access" ON public."Appointment_Stock";
   CREATE POLICY "admin_full_access" ON public."Appointment_Stock" FOR ALL TO authenticated
     USING (public.is_staff()) WITH CHECK (public.is_staff());`,
  SALE_GUARD,
].join('\n');
const FILE = read('../docs/employee_job_parts.sql');
const CHANGE = cut(FILE, 'BEGIN;\n', '-- PART C. CHECKS AFTER');
const A1 = cut(FILE, '-- A1.', '-- A2.');
const A2 = cut(FILE, '-- A2.', '-- A3.');
const A3 = cut(FILE, '-- A3.', '-- ====');
const C1 = cut(FILE, '-- C1.', '-- C2.');
const C2 = cut(FILE, '-- C2.', '-- ====');
const ROLLBACK = cut(FILE, '-- DROP FUNCTION IF EXISTS').replace(/^-- ?/gm, '');

const U = (n) => `00000000-0000-0000-0000-00000000000${n}`;
const SEED = `
INSERT INTO auth.users VALUES ('${U(1)}', 'admin@example.com'), ('${U(2)}', 'mia@example.com'), ('${U(3)}', 'max@example.com'),
  ('${U(4)}', 'carl@example.com'), ('${U(5)}', 'customer@example.com');
INSERT INTO "Staff_User" VALUES ('${U(1)}');
INSERT INTO "Role" ("Role_Name", "HourlyRate", "CanTakeAppointments") VALUES ('Mechanic', 100, TRUE), ('Cashier', 100, FALSE);
INSERT INTO "Employee" ("FirstName", "LastName", "Phone", "Role_Role_ID", "AuthUserID") VALUES
  ('Mia', 'Mechanic', '1', 1, '${U(2)}'), ('Max', 'Mechanic', '2', 1, '${U(3)}'), ('Carl', 'Clerk', '3', 2, '${U(4)}');
INSERT INTO "Customer" ("FirstName", "LastName", "PhoneNumber", "Email", "Street", "Town", "NIC") VALUES
  ('Asha', 'Ramgoolam', '57001111', 'asha@example.com', 'Royal Road', 'Curepipe', 'R0101');
INSERT INTO "Brand" ("Brand_Name", "CountryOfOrigin") VALUES ('Honda', 'Japan');
INSERT INTO "Category" ("CAT_desc") VALUES ('Brakes');
INSERT INTO "Spare_Parts" ("SP_name", "SP_desc", "Category_CAT_ID") VALUES ('Brake Pad', 'x', 1), ('Air Filter', 'x', 1);
INSERT INTO "Stock" ("Size", "QOH", "S_Price", "Warranty", "Spare_Parts_SP_id", "Brand_Brand_ID") VALUES
  ('M', 5, 200, 6, 1, 1), (NULL, 0, 90, 6, 2, 1), (NULL, 2000, 90, 6, 2, 1);
INSERT INTO "Model" ("Brand_Brand_ID", "Description") VALUES (1, 'CB 125');
INSERT INTO "Customer_bike" ("RegistrationNumber", "Year", "VIN", "Customer_CustomerID", "Model_Model_No") VALUES ('1234AB', 2020, 'VIN1', 1, 1);
INSERT INTO "Service" ("Service_Name", "Description", "Cost") VALUES ('Oil', 'd', 100);
-- 1 Mia, Confirmed. 2 Max. 3 nobody, Pending. 4 to 7 and 9 Mia in the other statuses. 8 Carl, who is no mechanic
INSERT INTO "Appointment" ("Appointment_Date", "Appointment_time", "AppointmentType", "Status", "Customer_bike_BikeID", "Employee_EmployeeID")
  SELECT CURRENT_DATE, '09:30', 'Service', s, 1, e FROM (VALUES (1, 'Confirmed', 1), (2, 'Confirmed', 2), (3, 'Pending', NULL),
    (4, 'In Progress', 1), (5, 'Completed', 1), (6, 'Cancelled', 1), (7, 'Pending', 1), (8, 'Confirmed', 3), (9, 'No Show', 1)) x(n, s, e) ORDER BY n;
INSERT INTO "appointment_service" VALUES (1, 1, NULL);
-- An admin added 1 brake pad to the job of Max
INSERT INTO "Appointment_Stock" VALUES (2, 1, 1);
`;

async function run(base, change, verbose) {
  const db = await base.clone();
  const failed = [];
  let count = 0;
  const eq = (name, got, want) => {
    count += 1;
    const ok = JSON.stringify(got) === JSON.stringify(want);
    if (!ok) failed.push(name);
    if (verbose) console.log(`${ok ? 'ok  ' : 'FAIL'} ${name}${ok ? '' : ` got ${JSON.stringify(got)}, wanted ${JSON.stringify(want)}`}`);
  };
  /** All rows as lists for a role and user, or the error message (and the detail). */
  const as = async (role, user, sql) => {
    await db.exec(`SET request.jwt.claims = '${user ? JSON.stringify({ sub: U(user) }) : ''}'; SET ROLE ${role};`);
    try {
      return (await db.query(sql)).rows.map((r) => Object.values(r));
    } catch (e) {
      return e.detail && e.message === 'INSUFFICIENT_STOCK' ? e.detail : e.message;
    } finally {
      await db.exec(`RESET ROLE; SET request.jwt.claims = '';`);
    }
  };
  const [ADMIN, MIA, MAX, CARL, CUSTOMER] = [1, 2, 3, 4, 5];
  const add = async (user, job, stock, quantity, shown) => {
    const r = await as('authenticated', user, `SELECT add_my_job_part(${job}, ${stock}, ${quantity}, ${shown})`);
    return Array.isArray(r) ? r[0][0] : r;
  };
  const remove = async (user, job, stock, shown) => {
    const r = await as('authenticated', user, `SELECT remove_my_job_part(${job}, ${stock}, ${shown})`);
    return Array.isArray(r) ? r[0][0] : r;
  };
  const stockNow = async () => (await db.query('SELECT "QOH" FROM "Stock" ORDER BY "Stock_ID"')).rows.map((r) => r.QOH);
  const all = async () => JSON.stringify((await db.query('SELECT * FROM "Appointment_Stock" ORDER BY 1, 2')).rows);
  const see = (user, view) => as('authenticated', user, `SELECT * FROM ${view} ORDER BY 1, 2`);
  const lines = async (job) => (await db.query(`SELECT "Stock_Stock_ID", "Quantity" FROM "Appointment_Stock"
    WHERE "Appointment_AppointmentID" = ${job} ORDER BY 1`)).rows.map((r) => Object.values(r));
  const one = async (sql) => Object.values((await db.query(sql)).rows[0] ?? {})[0];

  eq('A1', Object.values((await db.query(A1)).rows[0]), [true, true, true, true, true, true]);
  eq('A2: staff only', (await db.query(A2)).rows.map((r) => [r.qual, r.with_check]), [['is_staff()', 'is_staff()']]);
  eq('A3', (await db.query(A3)).rows, []);
  try {
    await db.exec(change);
    await db.exec(change);
  } catch (e) {
    eq('the change runs twice', e.message, 'no error');
    return { failed, count };
  }
  eq('C1', (await db.query(C1)).rows, ['add_my_job_part', 'job_parts', 'my_job_parts', 'my_open_job', 'remove_my_job_part'].map((name) => (
    { name, anon: false, signed_in: name !== 'my_open_job', can_write: false })));

  // Who sees what. No prices anywhere
  eq('R3: the views show no price', (await db.query(`SELECT table_name || '.' || column_name AS c FROM information_schema.columns
    WHERE table_name IN ('job_parts', 'my_job_parts') ORDER BY table_name, ordinal_position`)).rows.map((r) => r.c),
    ['job_parts.stock_id', 'job_parts.category_name', 'job_parts.label', 'job_parts.in_stock',
      'my_job_parts.appointment_id', 'my_job_parts.stock_id', 'my_job_parts.label', 'my_job_parts.quantity']);
  const pads = 'Brake Pad (M) - Honda';
  const label = (await one(`SELECT sale_item_label('Brake Pad', 'Honda', 'M')`)) ?? pads;
  eq('a mechanic sees the parts in stock', (await see(MIA, 'job_parts')).map((r) => [r[0], r[1], r[2], r[3]]),
    [[1, 'Brakes', label, 5], [3, 'Brakes', await one(`SELECT sale_item_label('Air Filter', 'Honda', NULL)`), 2000]]);
  for (const [name, user] of [['a clerk', CARL], ['a customer', CUSTOMER], ['an admin', ADMIN]]) {
    eq(`${name} sees no parts there`, await see(user, 'job_parts'), []);
  }
  eq('a mechanic sees the parts of the own jobs only', [await see(MIA, 'my_job_parts'), await see(MAX, 'my_job_parts')],
    [[], [[2, 1, label, 1]]]);
  for (const what of ['SELECT * FROM job_parts', 'SELECT * FROM my_job_parts', 'SELECT add_my_job_part(1, 1, 1, 0)', 'SELECT remove_my_job_part(2, 1, 1)']) {
    eq(`visitor: ${what}`, /permission denied/.test(await as('anon', null, what)), true);
  }
  eq('nobody calls the internal check', /permission denied/.test(await as('authenticated', MIA, 'SELECT my_open_job(1)')), true);
  eq('no direct write', /row-level security/.test(await as('authenticated', MIA, 'INSERT INTO "Appointment_Stock" VALUES (1, 1, 1)')), true);

  // Adding
  eq('add 2', await add(MIA, 1, 1, 2, 0), 2);
  eq('the admin sees them', await as('authenticated', ADMIN, 'SELECT * FROM "Appointment_Stock" WHERE "Appointment_AppointmentID" = 1'), [[1, 1, 2]]);
  eq('R3: on the bill at the price of the shop', await one('SELECT appointment_bill_total(1)::float'), 500);
  eq('R3: no function takes a price', (await db.query(`SELECT pg_get_function_arguments(oid) AS a FROM pg_proc
    WHERE proname IN ('add_my_job_part', 'remove_my_job_part') ORDER BY proname`)).rows.map((r) => r.a),
    ['p_appointment_id integer, p_stock_id integer, p_quantity integer, p_shown_quantity integer',
      'p_appointment_id integer, p_stock_id integer, p_shown_quantity integer']);
  eq('R3: a mechanic cannot change a price', await as('authenticated', MIA, 'UPDATE "Stock" SET "S_Price" = 1 RETURNING 1'), []);
  eq('R4: adding does not move the stock', await stockNow(), [5, 0, 2000]);
  eq('the same form sent twice', await add(MIA, 1, 1, 2, 0), 'PARTS_CHANGED');
  eq('nothing was added twice', await lines(1), [[1, 2]]);
  eq('no shown quantity', await add(MIA, 1, 1, 1, 'NULL'), 'PARTS_CHANGED');
  eq('one more of the same part', await add(MIA, 1, 1, 1, 2), 3);
  eq('R2: more than the stock, with what is on the job', await add(MIA, 1, 1, 3, 3), `Only 5 of ${label} in stock, and 3 already on this job.`);
  eq('R2: up to the stock', await add(MIA, 1, 1, 2, 3), 5);
  eq('R2: a part that is out of stock', /^Only 0 of .* in stock\.$/.test(await add(MIA, 1, 2, 1, 0)), true);
  eq('another part', await add(MIA, 1, 3, 1000, 0), 1000);
  eq('in progress', await add(MIA, 4, 1, 1, 0), 1);
  eq('a part the admin added can be raised', await add(MAX, 2, 1, 1, 1), 2);

  // Refused
  const before = await all();
  eq('R1: job of a colleague', await add(MIA, 2, 1, 1, 2), 'JOB_NOT_FOUND');
  eq('R1: remove from the job of a colleague', await remove(MIA, 2, 1, 2), 'JOB_NOT_FOUND');
  eq('R1: job nobody has taken', await add(MIA, 3, 1, 1, 0), 'JOB_NOT_FOUND');
  eq('unknown job', await add(MIA, 999, 1, 1, 0), 'JOB_NOT_FOUND');
  for (const [job, status] of [[5, 'completed'], [6, 'cancelled'], [7, 'pending'], [9, 'no show']]) {
    eq(`R1: add, ${status}`, await add(MIA, job, 1, 1, 0), 'JOB_CLOSED');
    eq(`R1: remove, ${status}`, await remove(MIA, job, 1, 1), 'JOB_CLOSED');
  }
  eq('unknown part', await add(MIA, 1, 999, 1, 0), 'PART_NOT_FOUND');
  for (const q of ['0', '-1', '1001', 'NULL']) eq(`R2: quantity ${q}`, await add(MIA, 1, 3, q, 1000), 'INVALID_QUANTITY');
  eq('a clerk, also on an own job', [await add(CARL, 8, 1, 1, 0), await remove(CARL, 8, 1, 1)], ['NOT_A_MECHANIC', 'NOT_A_MECHANIC']);
  for (const [name, user] of [['a customer', CUSTOMER], ['an admin', ADMIN]]) {
    eq(name, [await add(user, 1, 1, 1, 0), await remove(user, 1, 1, 5)], ['NOT_EMPLOYEE', 'NOT_EMPLOYEE']);
  }
  eq('nothing was changed', await all(), before);

  // Removing. Job 1 has a service (100), 5 brake pads (1000) and 1000 air filters (90000); job 4 has 1 brake pad (200)
  const pay = (job, amount) => db.exec(`INSERT INTO "Payment" ("PaymentDate", "AmountPaid", "PaymentMethod", "PaymentType", "Appointment_AppointmentID")
    VALUES (CURRENT_DATE, ${amount}, 'Cash', 'Deposit', ${job})`);
  eq('remove with an old quantity', await remove(MIA, 1, 1, 2), 'PARTS_CHANGED');
  eq('remove without a quantity', await remove(MIA, 1, 1, 'NULL'), 'PARTS_CHANGED');
  await pay(1, 45100);
  await pay(1, 45000.01);
  eq('R5: the bill would be one cent below what is paid', await remove(MIA, 1, 1, 5), 'BILL_BELOW_PAID');
  eq('R5: nothing was removed', await all(), before);
  await db.exec('UPDATE "Payment" SET "AmountPaid" = 45050');
  eq('R5: the bill may be exactly what is paid', await remove(MIA, 1, 1, 5), 5);
  eq('only this part is gone, only from this job', [await lines(1), await lines(4)], [[[3, 1000]], [[1, 1]]]);
  eq('the same removal sent twice', await remove(MIA, 1, 1, 5), 'PARTS_CHANGED');
  eq('R5: a payment of another job does not count', await remove(MIA, 4, 1, 1), 1);
  eq('R4: removing does not move the stock', await stockNow(), [5, 0, 2000]);
  eq('add it again', await add(MIA, 4, 1, 1, 0), 1);

  // An admin saves another quantity of this part after the function has read it: played back by
  // putting the admin's change just before the function's own save
  const save = '    INSERT INTO public."Appointment_Stock" AS l';
  const played = change.replace(save, () => `    UPDATE public."Appointment_Stock" SET "Quantity" = 5
    WHERE "Appointment_AppointmentID" = p_appointment_id AND "Stock_Stock_ID" = p_stock_id;\n${save}`);
  await db.exec(played);
  eq('R2: changed by an admin at the same moment', [played !== change, await add(MIA, 4, 1, 4, 1)], [true, 'PARTS_CHANGED']);
  await db.exec(change);

  const src = async (name) => one(`SELECT prosrc FROM pg_proc WHERE proname = '${name}'`);
  const check = await src('my_open_job');
  eq('the job is locked before its status is used', check.indexOf('FOR NO KEY UPDATE') > 0
    && check.indexOf('FOR NO KEY UPDATE') < check.indexOf('v_status NOT IN'), true);
  for (const name of ['add_my_job_part', 'remove_my_job_part']) {
    eq(`${name} checks and locks the job first`, /BEGIN\s+PERFORM public\.my_open_job\(p_appointment_id\);/.test(await src(name)), true);
  }

  const after = await all();
  const error = await db.exec(C2).then(() => '', (e) => e.message);
  eq('C2 gives 13 ok lines', [(error.match(/\nok: /g) ?? []).length, error.includes('WRONG')], [13, false]);
  eq('C2 saves nothing', [await all() === after, await one('SELECT COUNT(*)::int FROM "Appointment"'),
    await one('SELECT COUNT(*)::int FROM "Payment"'), await stockNow()], [true, 9, 2, [5, 0, 2000]]);

  await db.exec(ROLLBACK);
  eq('rollback', [await one(`SELECT to_regclass('public.job_parts')`), await one(`SELECT to_regclass('public.my_job_parts')`),
    await one(`SELECT COUNT(*)::int FROM pg_proc WHERE proname IN ('add_my_job_part', 'remove_my_job_part', 'my_open_job')`),
    await lines(4)], [null, null, 0, [[1, 1]]]);
  return { failed, count };
}

const MUTATIONS = {
  'parts shown to everybody': [` AND r."CanTakeAppointments");\n\n-- B2`, ');\n\n-- B2'],
  'parts out of stock shown': ['WHERE s."QOH" > 0\n  AND', 'WHERE'],
  'parts of all jobs shown': ['WHERE ap."Employee_EmployeeID" = public.current_employee_id()', 'WHERE TRUE'],
  'no employee check': [`IF v_employee IS NULL THEN RAISE EXCEPTION 'NOT_EMPLOYEE'; END IF;`, ''],
  'role not checked': [`v_employee AND r."CanTakeAppointments")`, 'v_employee)'],
  'quantity not checked': ['NOT BETWEEN 1 AND 1000', 'NOT BETWEEN -5 AND 1000000'],
  'empty quantity accepted': ['p_quantity IS NULL OR ', ''],
  'job of a colleague accepted': [' AND "Employee_EmployeeID" = v_employee FOR NO KEY UPDATE', ' FOR NO KEY UPDATE'],
  'job not locked': [' FOR NO KEY UPDATE', ''],
  'pending accepted': [`NOT IN ('Confirmed', 'In Progress')`, `NOT IN ('Confirmed', 'In Progress', 'Pending')`],
  'closed job accepted': [`NOT IN ('Confirmed', 'In Progress')`, `IN ('Pending')`],
  'in progress refused': [`NOT IN ('Confirmed', 'In Progress')`, `NOT IN ('Confirmed')`],
  'unknown part not noticed': [`IF NOT FOUND THEN RAISE EXCEPTION 'PART_NOT_FOUND'; END IF;`, ''],
  'second click accepted': [`IF p_shown_quantity IS DISTINCT FROM v_now THEN`, 'IF false THEN'],
  'stock not checked': ['IF v_now + p_quantity > v_part.in_stock THEN', 'IF false THEN'],
  'parts on the job not counted': ['IF v_now + p_quantity > v_part.in_stock', 'IF p_quantity > v_part.in_stock'],
  'quantity replaced': [`"Quantity" = l."Quantity" + EXCLUDED."Quantity"`, `"Quantity" = EXCLUDED."Quantity"`],
  'removal: job not checked': [`BEGIN\n    PERFORM public.my_open_job(p_appointment_id);\n\n    DELETE`, 'BEGIN\n    DELETE'],
  'removal: bill below what is paid': ['IF public.appointment_bill_total(p_appointment_id) <\n', 'IF false AND public.appointment_bill_total(p_appointment_id) <\n'],
  'removal: exact bill refused': ['IF public.appointment_bill_total(p_appointment_id) <\n', 'IF public.appointment_bill_total(p_appointment_id) <=\n'],
  'removal: payments of every job counted': ['FROM public."Payment"\n        WHERE "Appointment_AppointmentID" = p_appointment_id)', 'FROM public."Payment")'],
  'removal: old quantity accepted': ['\n      AND "Quantity" = p_shown_quantity', ''],
  'removal: from every job': ['DELETE FROM public."Appointment_Stock"\n    WHERE "Appointment_AppointmentID" = p_appointment_id AND ', 'DELETE FROM public."Appointment_Stock"\n    WHERE '],
  'removal: nothing to remove is not noticed': [`    RETURNING "Quantity" INTO v_removed;\n    IF NOT FOUND THEN RAISE EXCEPTION 'PARTS_CHANGED'; END IF;`, '    RETURNING "Quantity" INTO v_removed;'],
  'stock moved when a part is added': [`    RETURNING "Quantity" INTO v_now;\n`, `    RETURNING "Quantity" INTO v_now;\n    UPDATE public."Stock" SET "QOH" = "QOH" - 1 WHERE "Stock_ID" = p_stock_id;\n`],
  'internal check open to all': ['REVOKE ALL ON FUNCTION public.my_open_job(INTEGER) FROM PUBLIC, anon, authenticated, service_role;', ''],
  'admin change at the same moment ignored': ['\n        WHERE l."Quantity" = v_now      -- not when an admin changed this part since it was read above', ''],
  'refused save not noticed': [`    RETURNING "Quantity" INTO v_now;\n    IF NOT FOUND THEN RAISE EXCEPTION 'PARTS_CHANGED'; END IF;`, '    RETURNING "Quantity" INTO v_now;'],
  'no show accepted': [`NOT IN ('Confirmed', 'In Progress')`, `NOT IN ('Confirmed', 'In Progress', 'No Show')`],
  'price shown to mechanics': ['       s."QOH"       AS in_stock\n', '       s."QOH"       AS in_stock, s."S_Price" AS price\n'],
  'removal: only the largest payment counted': ['COALESCE(SUM("AmountPaid"), 0) FROM public."Payment"', 'COALESCE(MAX("AmountPaid"), 0) FROM public."Payment"'],
  'removal: services not on the bill': ['IF public.appointment_bill_total(p_appointment_id) <\n', `IF (SELECT COALESCE(SUM(k."S_Price" * l."Quantity"), 0) FROM public."Appointment_Stock" l
        JOIN public."Stock" k ON k."Stock_ID" = l."Stock_Stock_ID" WHERE l."Appointment_AppointmentID" = p_appointment_id) <\n`],
  'visitors can add': ['REVOKE ALL ON FUNCTION public.add_my_job_part(INTEGER, INTEGER, INTEGER, INTEGER)\n    FROM PUBLIC, anon, authenticated, service_role;', ''],
  'visitors can remove': ['REVOKE ALL ON FUNCTION public.remove_my_job_part(INTEGER, INTEGER, INTEGER)\n    FROM PUBLIC, anon, authenticated, service_role;', ''],
  'visitors can read': ['REVOKE ALL ON public.job_parts, public.my_job_parts FROM PUBLIC, anon, authenticated, service_role;', ''],
};

const base = await PGlite.create();
await base.exec(BASE);
await base.exec(SEED);
if (!process.argv.includes('--mutate')) {
  const { failed, count } = await run(base, CHANGE, true);
  console.log(`\nRan ${count} SQL checks, ${failed.length} failed`);
  process.exit(failed.length ? 1 : 0);
}
let survived = 0;
for (const [name, [from, to]] of Object.entries(MUTATIONS)) {
  if (CHANGE.split(from).length !== 2) throw new Error(`mutation text not found once: ${name}`);
  const { failed } = await run(base, CHANGE.replace(from, () => to), false).catch((e) => ({ failed: [e.message] }));
  if (!failed.length) survived += 1;
  console.log(`${name}: ${failed.length} failing -> ${failed.slice(0, 3).join('; ') || 'NONE (mutation survived!)'}`);
}
console.log(`\n${Object.keys(MUTATIONS).length} SQL mutations, ${survived} survived`);
process.exit(survived ? 1 : 0);
