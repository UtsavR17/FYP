// Runs docs/employee_job_parts.sql on a throwaway in-memory Postgres (PGlite), with the real tables
// and the real bill function. It can never touch Supabase.
//
//     PGLITE_DIR=C:/some/folder node tests/employee_job_parts_sql_check.mjs             the checks
//     PGLITE_DIR=C:/some/folder node tests/employee_job_parts_sql_check.mjs --mutate    break each rule in turn
//
// PGLITE_DIR: see tests/task70_sql_check.mjs. Not covered (PGlite has one connection): two people at
// the same moment. Checked instead: the appointment is locked before its status is used.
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
-- 1 Mia, Confirmed. 2 Max. 3 nobody, Pending. 4 to 7 Mia in the other statuses. 8 Carl, who is no mechanic
INSERT INTO "Appointment" ("Appointment_Date", "Appointment_time", "AppointmentType", "Status", "Customer_bike_BikeID", "Employee_EmployeeID")
  SELECT CURRENT_DATE, '09:30', 'Service', s, 1, e FROM (VALUES (1, 'Confirmed', 1), (2, 'Confirmed', 2), (3, 'Pending', NULL),
    (4, 'In Progress', 1), (5, 'Completed', 1), (6, 'Cancelled', 1), (7, 'Pending', 1), (8, 'Confirmed', 3)) x(n, s, e) ORDER BY n;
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
  const see = (user, view) => as('authenticated', user, `SELECT * FROM ${view} ORDER BY 1, 2`);
  const lines = async (job) => (await db.query(`SELECT "Stock_Stock_ID", "Quantity" FROM "Appointment_Stock"
    WHERE "Appointment_AppointmentID" = ${job} ORDER BY 1`)).rows.map((r) => Object.values(r));
  const one = async (sql) => Object.values((await db.query(sql)).rows[0] ?? {})[0];

  eq('A1', Object.values((await db.query(A1)).rows[0]), [true, true, true, true, true]);
  eq('A2: staff only', (await db.query(A2)).rows.map((r) => [r.qual, r.with_check]), [['is_staff()', 'is_staff()']]);
  eq('A3', (await db.query(A3)).rows, []);
  try {
    await db.exec(change);
    await db.exec(change);
  } catch (e) {
    eq('the change runs twice', e.message, 'no error');
    return { failed, count };
  }
  eq('C1', (await db.query(C1)).rows, ['add_my_job_part', 'job_parts', 'my_job_parts'].map((name) => (
    { name, anon: false, signed_in: true, can_write: false })));

  // Who sees what. No prices anywhere
  const pads = 'Brake Pad (M) - Honda';
  const label = (await one(`SELECT sale_item_label('Brake Pad', 'Honda', 'M')`)) ?? pads;
  eq('a mechanic sees the parts in stock', (await see(MIA, 'job_parts')).map((r) => [r[0], r[1], r[2], r[3]]),
    [[1, 'Brakes', label, 5], [3, 'Brakes', await one(`SELECT sale_item_label('Air Filter', 'Honda', NULL)`), 2000]]);
  for (const [name, user] of [['a clerk', CARL], ['a customer', CUSTOMER], ['an admin', ADMIN]]) {
    eq(`${name} sees no parts there`, await see(user, 'job_parts'), []);
  }
  eq('a mechanic sees the parts of the own jobs only', [await see(MIA, 'my_job_parts'), await see(MAX, 'my_job_parts')],
    [[], [[2, 1, label, 1]]]);
  for (const what of ['SELECT * FROM job_parts', 'SELECT * FROM my_job_parts', 'SELECT add_my_job_part(1, 1, 1, 0)']) {
    eq(`visitor: ${what}`, /permission denied/.test(await as('anon', null, what)), true);
  }
  eq('no direct write', /row-level security/.test(await as('authenticated', MIA, 'INSERT INTO "Appointment_Stock" VALUES (1, 1, 1)')), true);

  // Adding
  eq('add 2', await add(MIA, 1, 1, 2, 0), 2);
  eq('the admin sees them', await as('authenticated', ADMIN, 'SELECT * FROM "Appointment_Stock" WHERE "Appointment_AppointmentID" = 1'), [[1, 1, 2]]);
  eq('they are on the bill', await one('SELECT appointment_bill_total(1)::float'), 400);
  eq('the stock moves only when the job is completed', await one('SELECT "QOH" FROM "Stock" WHERE "Stock_ID" = 1'), 5);
  eq('the same form sent twice', await add(MIA, 1, 1, 2, 0), 'PARTS_CHANGED');
  eq('nothing was added twice', await lines(1), [[1, 2]]);
  eq('no shown quantity', await add(MIA, 1, 1, 1, 'NULL'), 'PARTS_CHANGED');
  eq('one more of the same part', await add(MIA, 1, 1, 1, 2), 3);
  eq('more than the stock, with what is on the job', await add(MIA, 1, 1, 3, 3), `Only 5 of ${label} in stock, and 3 already on this job.`);
  eq('up to the stock', await add(MIA, 1, 1, 2, 3), 5);
  eq('a part that is out of stock', /^Only 0 of .* in stock\.$/.test(await add(MIA, 1, 2, 1, 0)), true);
  eq('another part', await add(MIA, 1, 3, 1000, 0), 1000);
  eq('in progress', await add(MIA, 4, 1, 1, 0), 1);
  eq('a part the admin added can be raised', await add(MAX, 2, 1, 1, 1), 2);

  // Refused
  const before = JSON.stringify((await db.query('SELECT * FROM "Appointment_Stock" ORDER BY 1, 2')).rows);
  eq('job of a colleague', await add(MIA, 2, 1, 1, 2), 'JOB_NOT_FOUND');
  eq('job of nobody', await add(MIA, 3, 1, 1, 0), 'JOB_NOT_FOUND');
  eq('unknown job', await add(MIA, 999, 1, 1, 0), 'JOB_NOT_FOUND');
  for (const [job, status] of [[5, 'completed'], [6, 'cancelled'], [7, 'pending']]) eq(status, await add(MIA, job, 1, 1, 0), 'JOB_CLOSED');
  eq('unknown part', await add(MIA, 1, 999, 1, 0), 'PART_NOT_FOUND');
  for (const q of ['0', '-1', '1001', 'NULL']) eq(`quantity ${q}`, await add(MIA, 1, 3, q, 1000), 'INVALID_QUANTITY');
  eq('a clerk, also on an own job', await add(CARL, 8, 1, 1, 0), 'NOT_A_MECHANIC');
  for (const [name, user] of [['a customer', CUSTOMER], ['an admin', ADMIN]]) eq(name, await add(user, 1, 1, 1, 0), 'NOT_EMPLOYEE');
  eq('nothing was changed', JSON.stringify((await db.query('SELECT * FROM "Appointment_Stock" ORDER BY 1, 2')).rows), before);

  const src = await one(`SELECT prosrc FROM pg_proc WHERE proname = 'add_my_job_part'`);
  const lock = src.indexOf('"Employee_EmployeeID" = v_employee FOR NO KEY UPDATE');
  eq('the job is locked before its status and parts are used', lock > 0 && lock < src.indexOf('v_status NOT IN') && lock < src.indexOf('INTO v_now'), true);

  const error = await db.exec(C2).then(() => '', (e) => e.message);
  eq('C2 gives 7 ok lines', [(error.match(/\nok: /g) ?? []).length, error.includes('WRONG')], [7, false]);
  eq('C2 saves nothing', [JSON.stringify((await db.query('SELECT * FROM "Appointment_Stock" ORDER BY 1, 2')).rows) === before,
    await one('SELECT COUNT(*)::int FROM "Appointment"')], [true, 8]);

  await db.exec(ROLLBACK);
  eq('rollback', [await one(`SELECT to_regclass('public.job_parts')`), await one(`SELECT to_regclass('public.my_job_parts')`),
    await one(`SELECT COUNT(*)::int FROM pg_proc WHERE proname = 'add_my_job_part'`), await lines(4)], [null, null, 0, [[1, 1]]]);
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
  'visitors can call it': ['    FROM PUBLIC, anon, authenticated, service_role;\nGRANT EXECUTE', '    FROM service_role;\nGRANT EXECUTE'],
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
