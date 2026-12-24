// Task 73: runs docs/task73_appointment_payment_limit.sql on a throwaway in-memory Postgres (PGlite), with
// the real tables, the real sale guard and the real online bill functions. It can never touch Supabase.
//
//     PGLITE_DIR=C:/some/folder node tests/task73_sql_check.mjs             the checks
//     PGLITE_DIR=C:/some/folder node tests/task73_sql_check.mjs --mutate    break each rule in turn
//
// PGLITE_DIR: see tests/task70_sql_check.mjs. Not covered (PGlite has one connection): two payments
// at the same moment. Checked instead: the lock comes before the sum. Part C3 of the SQL file shows
// the waiting on the real database.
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
  SALE_GUARD,
].join('\n');
const FILE = read('../docs/task73_appointment_payment_limit.sql');
const CHANGE = cut(FILE, 'BEGIN;\n', '-- PART C. CHECKS AFTER');
const A = ['-- A1.', '-- A2.', '-- A3.', '-- ===='].reduce((all, x, i, l) => (i < 3 ? [...all, cut(FILE, x, l[i + 1])] : all), []);
const C1 = cut(FILE, '-- C1.', '-- C2.');
const C2 = cut(FILE, '-- C2.', '-- C3.');
const TABS = [...cut(FILE, '-- C3.', '-- PART D').matchAll(/\/\*\n([\s\S]*?)\*\//g)].map((m) => m[1]);
const ROLLBACK = cut(FILE, '-- DROP TRIGGER  IF EXISTS').replace(/^-- ?/gm, '');

const U = (n) => `00000000-0000-0000-0000-00000000000${n}`;
const SEED = `
INSERT INTO auth.users VALUES ('${U(1)}', 'admin@example.com'), ('${U(2)}', 'asha@example.com');
INSERT INTO "Staff_User" VALUES ('${U(1)}');
INSERT INTO "Customer" ("FirstName", "LastName", "PhoneNumber", "Email", "Street", "Town", "NIC") VALUES
  ('Asha', 'Ramgoolam', '57001111', 'asha@example.com', 'Royal Road', 'Curepipe', 'R0101');
INSERT INTO "Brand" ("Brand_Name", "CountryOfOrigin") VALUES ('Honda', 'Japan');
INSERT INTO "Category" ("CAT_desc") VALUES ('Brakes');
INSERT INTO "Spare_Parts" ("SP_name", "SP_desc", "Category_CAT_ID") VALUES ('Brake Pad', 'x', 1);
INSERT INTO "Stock" ("Size", "QOH", "S_Price", "Warranty", "Spare_Parts_SP_id", "Brand_Brand_ID") VALUES ('M', 10, 200.25, 6, 1, 1);
INSERT INTO "Model" ("Brand_Brand_ID", "Description") VALUES (1, 'CB 125');
INSERT INTO "Customer_bike" ("RegistrationNumber", "Year", "VIN", "Customer_CustomerID", "Model_Model_No") VALUES ('1234AB', 2020, 'VIN1', 1, 1);
INSERT INTO "Service" ("Service_Name", "Description", "Cost") VALUES ('Oil', 'd', 599.50), ('Wash', 'd', 100);
-- 1 to 4, 6 and 7: Oil once (no quantity) + 2 parts = 1000. 5: nothing on the bill. 7: Pending
INSERT INTO "Appointment" ("Appointment_Date", "Appointment_time", "AppointmentType", "Status", "Customer_bike_BikeID")
  SELECT CURRENT_DATE, '09:30', 'Service', CASE WHEN n = 7 THEN 'Pending' ELSE 'Completed' END, 1 FROM generate_series(1, 7) n;
INSERT INTO "appointment_service" SELECT n, 1, CASE WHEN n = 2 THEN 0 END FROM generate_series(1, 7) n WHERE n <> 5;
INSERT INTO "Appointment_Stock" SELECT n, 1, 2 FROM generate_series(1, 7) n WHERE n <> 5;
INSERT INTO "Sale" ("SaleDate", "TotalAmount", "Customer_CustomerID", "SaleType") VALUES (CURRENT_DATE, 100, 1, 'Spare Part');
-- 4 was overpaid before the change
INSERT INTO "Payment" ("PaymentDate", "AmountPaid", "PaymentMethod", "PaymentType", "Appointment_AppointmentID") VALUES
  (CURRENT_DATE, 700, 'Cash', 'Deposit', 4), (CURRENT_DATE, 700, 'Cash', 'Full Payment', 4);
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
  const as = async (role, user, sql) => {
    await db.exec(`SET request.jwt.claims = '${user ? JSON.stringify({ sub: U(user) }) : ''}'; SET ROLE ${role};`);
    try {
      const r = await db.query(sql);
      return r.affectedRows || Object.values(r.rows[0] ?? {})[0] || 0;
    } catch (e) {
      return /^(APPOINTMENT|SALE)_OVERPAID$/.test(e.message) ? e.detail : e.message;
    } finally {
      await db.exec(`RESET ROLE; SET request.jwt.claims = '';`);
    }
  };
  const admin = (sql) => as('authenticated', 1, sql);
  const online = (appt, amount, pi) =>
    as('service_role', null, `SELECT record_online_bill_payment('Appointment', ${appt}, ${amount}, '${pi}')`);
  const insert = (appt, amount) =>
    `INSERT INTO "Payment" ("PaymentDate", "AmountPaid", "PaymentMethod", "PaymentType", "Appointment_AppointmentID")
     VALUES (CURRENT_DATE, ${amount}, 'Cash', 'Deposit', ${appt})`;
  const one = async (sql) => Object.values((await db.query(sql)).rows[0] ?? {})[0];
  const paid = (appt) => one(`SELECT COALESCE(SUM("AmountPaid"), 0)::float FROM "Payment" WHERE "Appointment_AppointmentID" = ${appt}`);
  const last = () => one('SELECT MAX("PaymentID") FROM "Payment"');
  const LEFT = (x) => `Only Rs. ${x} is left to pay on this appointment.`;
  const FULL = 'This appointment is already fully paid.';

  eq('A1', (await db.query(A[0])).rows.map((r) => r.ready), [true, true, true, true, true]);
  eq('A2: the two ways to work out the bill agree', (await db.query(A[1])).rows, []);
  eq('A3 finds the overpaid appointment', (await db.query(A[2])).rows.map((r) => [r.appointment, r.bill, r.paid]), [[4, '1000.00', '1400.00']]);
  try {
    await db.exec(change);
    await db.exec(change);
  } catch (e) {
    eq('the change runs twice', e.message, 'no error');
    return { failed, count };
  }
  eq('C1', (await db.query(C1)).rows, ['payment_a_appointment_limit_trg', 'payment_a_sale_limit_trg'].map((tgname) => (
    { tgname, enabled: 'O', anon: false, signed_in: false, after_access_check: true })));

  // A customer or visitor learns nothing about a bill: the answer is that of the access rules
  const DENIED = 'new row violates row-level security policy for table "Payment"';
  for (const [name, appt] of [['with a balance', 1], ['overpaid', 4], ['without a bill', 5]]) {
    eq(`customer, appointment ${name}`, await as('authenticated', 2, insert(appt, 99999)), DENIED);
  }
  eq('visitor', await as('anon', null, insert(1, 99999)), DENIED);
  eq('customer cannot edit either', await as('authenticated', 2, 'UPDATE "Payment" SET "AmountPaid" = 99999'), 0);
  eq('nobody calls the function', /permission denied/.test(await admin('SELECT payment_appointment_limit()')), true);

  // The gap: both people checked a balance of 1000, then both save
  eq('first of two full payments', await admin(insert(1, 1000)), 1);
  eq('second of two full payments', await admin(insert(1, 1000)), FULL);
  eq('one full payment is saved', await paid(1), 1000);

  // Counter first, then online: refund_required, not an error. And the other way round
  eq('a deposit at the counter', await admin(insert(2, 300)), 1);
  eq('online above the balance is refunded', await online(2, 700.01, 'pi_a'), 'refund_required');
  eq('online part payment', await online(2, 500, 'pi_b'), 'paid');
  eq('the same event again', await online(2, 500, 'pi_b'), 'already_paid');
  eq('counter: one cent too much', await admin(insert(2, 200.01)), LEFT('200.00'));
  eq('online: the exact balance', await online(2, 200, 'pi_c'), 'paid');
  eq('online: nothing left', await online(2, 500, 'pi_d'), 'refund_required');
  eq('online: not completed', await online(7, 500, 'pi_e'), 'refund_required');
  eq('paid in full', await paid(2), 1000);

  // Several rows in one statement, no number, no bill, no appointment
  eq('two rows in one insert', await admin(insert(3, 600) + `, (CURRENT_DATE, 600, 'Cash', 'Instalment', 3)`), LEFT('400.00'));
  eq('neither is saved', await paid(3), 0);
  eq('NaN', await admin(insert(3, `'NaN'`)), LEFT('1,000.00'));
  eq('nothing on the bill', await admin(insert(5, 1)), FULL);
  eq('unknown appointment: the foreign key answers', /Payment_Appointment_FK/.test(await admin(insert(999, 5))), true);

  // Editing in the Admin Panel (it always sends every column)
  eq('deposit on 3', await admin(insert(3, 400)), 1);
  const id = await last();
  const edit = (set, pid = id) => admin(`UPDATE "Payment" SET ${set} WHERE "PaymentID" = ${pid}`);
  eq('raise it within the bill', await edit('"AmountPaid" = 1000, "Appointment_AppointmentID" = 3'), 1);
  eq('raise it above the bill', await edit('"AmountPaid" = 1000.01, "Appointment_AppointmentID" = 3'), LEFT('1,000.00'));
  eq('lower it', await edit('"AmountPaid" = 400, "Appointment_AppointmentID" = 3'), 1);
  eq('move it to a paid appointment', await edit('"AmountPaid" = 400, "Appointment_AppointmentID" = 2'), FULL);
  eq('move and lower it, still too much', await edit('"AmountPaid" = 1, "Appointment_AppointmentID" = 2'), FULL);
  eq('move it without sending the amount', await edit('"Appointment_AppointmentID" = 2'), FULL);
  eq('move it to one with room', await edit('"AmountPaid" = 400, "Appointment_AppointmentID" = 6'), 1);
  eq('and back', await edit('"AmountPaid" = 400, "Appointment_AppointmentID" = 3'), 1);

  // The bill grows and shrinks with its lines
  await db.exec(`INSERT INTO "appointment_service" VALUES (1, 2, 3)`);
  eq('a service of 300 was added', await admin(insert(1, 300.01)), LEFT('300.00'));
  eq('it can be paid', await admin(insert(1, 300)), 1);
  await db.exec(`DELETE FROM "appointment_service" WHERE "Appointment_AppointmentID" = 1 AND "Service_ServiceID" = 2`);
  eq('the bill became smaller: the date can still be corrected', await edit('"AmountPaid" = 300, "Appointment_AppointmentID" = 1, "PaymentDate" = CURRENT_DATE - 1', await last()), 1);

  // Overpaid before the change
  eq('overpaid: change the method', await edit(`"AmountPaid" = 700, "Appointment_AppointmentID" = 4, "PaymentMethod" = 'Card'`, 2), 1);
  eq('overpaid: nothing more', await admin(insert(4, 1)), FULL);
  eq('overpaid: not higher', await edit('"AmountPaid" = 701', 2), LEFT('300.00'));
  eq('overpaid: lower', await edit('"AmountPaid" = 650', 2), 1);
  eq('overpaid: delete a payment', await admin('DELETE FROM "Payment" WHERE "PaymentID" = 2'), 1);
  eq('then the rest can be paid', await admin(insert(4, 300)), 1);

  // The sale guard as before; other payments are not touched
  const sale = (amount) => insert('1', amount).replace('Appointment_AppointmentID', 'Sale_SaleID');
  eq('sale: too much', await admin(sale(100.01)), 'Only Rs. 100.00 is left to pay on this sale.');
  eq('sale: exact', await admin(sale(100)), 1);
  eq('sale: full', await admin(sale(1)), 'This sale is already fully paid.');
  eq('payment of an online order', await admin(insert(1, 99999).replace('Appointment_AppointmentID', 'Online_Order_OrderID')), 1);

  // The lock comes before the sum
  const src = await one(`SELECT prosrc FROM pg_proc WHERE proname = 'payment_appointment_limit'`);
  const lock = src.indexOf('WHERE "AppointmentID" = NEW."Appointment_AppointmentID" FOR NO KEY UPDATE');
  eq('the appointment is locked before the sum', lock > 0 && lock < src.indexOf('SUM("AmountPaid")'), true);
  eq('a new look at the data for each step', await one(`SELECT provolatile FROM pg_proc WHERE proname = 'payment_appointment_limit'`), 'v');

  const before = await one('SELECT COUNT(*)::int FROM "Payment"');
  const error = await db.exec(C2).then(() => '', (e) => e.message);
  eq('C2 gives 8 ok lines', [(error.match(/\nok: /g) ?? []).length, error.includes('WRONG')], [8, false]);
  const tabs = [];
  for (const sql of TABS) {
    tabs.push(await db.exec(sql.replace('"AppointmentID" = 0', '"AppointmentID" = 6').replace('pg_sleep(20)', 'pg_sleep(0)')).then(() => '', (e) => e.message.slice(0, 5)));
  }
  eq('C3: both tabs end with an error', tabs, ['TAB 1', 'WRONG']);
  eq('C2 and C3 save nothing', await one('SELECT COUNT(*)::int FROM "Payment"'), before);

  await db.exec(ROLLBACK);
  eq('rollback: only the sale guard is left', (await db.query(C1)).rows.map((r) => r.tgname), ['payment_a_sale_limit_trg']);
  eq('rollback: as before', await admin(insert(1, 1)), 1);
  return { failed, count };
}

const MUTATIONS = {
  'limit not checked': ['IF NEW."AmountPaid" > v_left THEN', 'IF false THEN'],
  'exact balance refused': ['IF NEW."AmountPaid" > v_left THEN', 'IF NEW."AmountPaid" >= v_left THEN'],
  'appointment not locked': [' FOR NO KEY UPDATE', ''],
  'own amount counted': [`\n      AND "PaymentID" IS DISTINCT FROM NEW."PaymentID"`, ''],
  'overpaid bill cannot be corrected': ['AND NEW."AmountPaid" <= OLD."AmountPaid" THEN', 'AND false THEN'],
  'raising on the same appointment not checked': ['\n       AND NEW."AmountPaid" <= OLD."AmountPaid" THEN', ' THEN'],
  'moving not checked': [`\n       AND NEW."Appointment_AppointmentID" IS NOT DISTINCT FROM OLD."Appointment_AppointmentID"`, ''],
  'edits not covered': ['AFTER INSERT OR UPDATE OF "AmountPaid", "Appointment_AppointmentID"', 'AFTER INSERT'],
  'moves not covered': ['UPDATE OF "AmountPaid", "Appointment_AppointmentID"', 'UPDATE OF "AmountPaid"'],
  'balance told to users without access': ['    AFTER INSERT OR UPDATE OF', '    BEFORE INSERT OR UPDATE OF'],
  'paid bill has no message of its own': ['WHEN v_left <= 0 THEN', 'WHEN false THEN'],
  'anyone can call it': ['REVOKE ALL ON FUNCTION public.payment_appointment_limit() FROM PUBLIC, anon, authenticated, service_role;', ''],
  'the caller\'s rights are used': ['SECURITY DEFINER\n', ''],
  'cannot run twice': ['DROP TRIGGER IF EXISTS payment_a_appointment_limit_trg ON public."Payment";', ''],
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
