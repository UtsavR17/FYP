// Runs docs/payment_overpay_guard.sql on a throwaway in-memory Postgres (PGlite), with the real tables,
// the real stock trigger and the real Employee Portal payment function. It can never touch Supabase.
//
//     PGLITE_DIR=C:/some/folder node tests/payment_overpay_sql_check.mjs             the checks
//     PGLITE_DIR=C:/some/folder node tests/payment_overpay_sql_check.mjs --mutate    break each rule in turn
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
const BASE = [
  cut(EXTRA, '-- @@ PART 1', '-- @@ PART 2'),
  codes('creating_tables.sql'),
  codes('phase_3.sql').split('-- PO_NewMotorBike')[0],
  cut(codes('adding_uniqueness.sql'), '-- STEP 2: Add UNIQUE'),
  cut(EXTRA, '-- @@ PART 2'),
  cut(codes('Sales_SpareParts.sql'), '-- SECTION 1. SALE', '-- SECTION 4. VERIFICATION'),
  cut(read('../docs/task70_employee_sales.sql'), 'BEGIN;\n', '-- PART C. CHECKS AFTER'),
  // Since Task 40 a payment can belong to an online order only
  `ALTER TABLE "Payment" ADD COLUMN IF NOT EXISTS "Online_Order_OrderID" INTEGER;
   ALTER TABLE "Payment" DROP CONSTRAINT IF EXISTS "Payment_requires_reference";
   ALTER TABLE "Payment" ADD CONSTRAINT "Payment_requires_reference" CHECK ("Sale_SaleID" IS NOT NULL
     OR "Appointment_AppointmentID" IS NOT NULL OR "Online_Order_OrderID" IS NOT NULL);`,
].join('\n');
const FILE = read('../docs/payment_overpay_guard.sql');
const CHANGE = cut(FILE, 'BEGIN;\n', '-- PART C. CHECKS AFTER');
const A2 = cut(FILE, '-- A2.', '-- ====');
const C1 = cut(FILE, '-- C1.', '-- C2.');
const C2 = cut(FILE, '-- C2.', '-- C3.');
const TABS = [...cut(FILE, '-- C3.', '-- PART D').matchAll(/\/\*\n([\s\S]*?)\*\//g)].map((m) => m[1]);
const ROLLBACK = cut(FILE, '-- DROP TRIGGER  IF EXISTS').replace(/^-- ?/gm, '');

const U = (n) => `00000000-0000-0000-0000-00000000000${n}`;
const SEED = `
INSERT INTO auth.users VALUES ('${U(1)}', 'admin@example.com'), ('${U(2)}', 'sara@example.com');
INSERT INTO "Staff_User" VALUES ('${U(1)}');
INSERT INTO "Role" ("Role_Name", "HourlyRate") VALUES ('Sales', 100);
INSERT INTO "Employee" ("FirstName", "LastName", "Phone", "Role_Role_ID", "AuthUserID") VALUES ('Sara', 'Seller', '1', 1, '${U(2)}');
INSERT INTO "Attendance" ("Employee_EmployeeID") VALUES (1);
INSERT INTO "Customer" ("FirstName", "LastName", "PhoneNumber", "Email", "Street", "Town", "NIC") VALUES
  ('Asha', 'Ramgoolam', '57001111', 'asha@example.com', 'Royal Road', 'Curepipe', 'R0101');
INSERT INTO "Brand" ("Brand_Name", "CountryOfOrigin") VALUES ('Honda', 'Japan');
INSERT INTO "Category" ("CAT_desc") VALUES ('Brakes');
INSERT INTO "Spare_Parts" ("SP_name", "SP_desc", "Category_CAT_ID") VALUES ('Brake Pad', 'x', 1);
INSERT INTO "Stock" ("Size", "QOH", "S_Price", "Warranty", "Spare_Parts_SP_id", "Brand_Brand_ID") VALUES ('M', 10, 500, 6, 1, 1);
-- 1: two brake pads (1000), sold by Sara. 2 and 3: 1000 each. 4: overpaid before the change. 5: total 0
INSERT INTO "Sale" ("SaleDate", "TotalAmount", "Customer_CustomerID", "Employee_EmployeeID", "SaleType")
  SELECT CURRENT_DATE, t, 1, 1, 'Spare Part' FROM unnest(ARRAY[1000, 1000, 1000, 1000, 0]) t;
INSERT INTO "Sale_Item" ("Sale_SaleID", "Stock_Stock_ID", "ItemDescription", "Quantity", "UnitPrice", "Warranty_Months")
  VALUES (1, 1, 'Brake Pad', 2, 500, 6);
INSERT INTO "Payment" ("PaymentDate", "AmountPaid", "PaymentMethod", "PaymentType", "Sale_SaleID") VALUES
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
  const as = async (user, sql) => {
    await db.exec(`SET request.jwt.claims = '${JSON.stringify({ sub: U(user) })}'; SET ROLE authenticated;`);
    try {
      const r = await db.query(sql);
      return r.affectedRows || Object.values(r.rows[0] ?? {})[0] || 0;
    } catch (e) {
      return e.message === 'SALE_OVERPAID' ? e.detail : e.message;
    } finally {
      await db.exec(`RESET ROLE; SET request.jwt.claims = '';`);
    }
  };
  const admin = (sql) => as(1, sql);
  const insert = (sale, amount, more = ['', '']) =>
    `INSERT INTO "Payment" ("PaymentDate", "AmountPaid", "PaymentMethod", "PaymentType", "Sale_SaleID"${more[0]})
     VALUES (CURRENT_DATE, ${amount}, 'Cash', 'Deposit', ${sale}${more[1]})`;
  const one = async (sql) => Object.values((await db.query(sql)).rows[0] ?? {})[0];
  const paid = (sale) => one(`SELECT COALESCE(SUM("AmountPaid"), 0)::float FROM "Payment" WHERE "Sale_SaleID" = ${sale}`);
  const last = () => one('SELECT MAX("PaymentID") FROM "Payment"');
  const LEFT = (x) => `Only Rs. ${x} is left to pay on this sale.`;
  const FULL = 'This sale is already fully paid.';

  try {
    await db.exec(change);
    await db.exec(change);
  } catch (e) {
    eq('the change runs twice', e.message, 'no error');
    return { failed, count };
  }

  eq('A2 finds the overpaid sale', (await db.query(A2)).rows.map((r) => r.sale), [4]);
  const c1 = (await db.query(C1)).rows.map(({ definition, ...rest }) => ({ ...rest, after: /_trg AFTER INSERT OR UPDATE OF/.test(definition) }));
  eq('C1', c1, [{ tgname: 'payment_a_sale_limit_trg', enabled: 'O', anon: false, signed_in: false, after: true }]);

  // A user who may not save payments learns nothing about a sale: the answer is that of the access rules
  const DENIED = 'new row violates row-level security policy for table "Payment"';
  for (const [name, sale] of [['with a balance', 2], ['overpaid', 4], ['with total 0', 5]]) {
    eq(`no staff login, sale ${name}`, await as(2, insert(sale, 99999)), DENIED);
  }
  eq('visitor', await db.exec(`SET ROLE anon; ${insert(2, 99999)}`).then(() => 'saved', (e) => e.message), DENIED);
  await db.exec('RESET ROLE');
  const order = await db.query(`SELECT tgname FROM pg_trigger WHERE tgrelid = '"Payment"'::regclass AND tgname LIKE 'payment%' ORDER BY tgname`);
  eq('it runs before the stock triggers', order.rows[0].tgname, 'payment_a_sale_limit_trg');

  // The gap: both people checked a balance of 1000, then both save
  eq('first of two full payments', await admin(insert(2, 1000)), 1);
  eq('second of two full payments', await admin(insert(2, 1000)), FULL);
  eq('one full payment is saved', await paid(2), 1000);
  eq('an admin deposit', await admin(insert(1, 300)), 1);
  eq('it takes the stock', await one('SELECT "QOH" FROM "Stock"'), 8);
  eq('an old amount of the Admin form', await admin(insert(1, 1000)), LEFT('700.00'));
  eq('one cent too much', await admin(insert(1, 700.01)), LEFT('700.00'));
  eq('employee: the portal function answers first',
    await as(2, `SELECT record_my_sale_payment(1, 'Full Payment', 'Cash', 1000, 1000)`), 'BALANCE_CHANGED');
  eq('employee: the exact balance is not refused', await as(2, `SELECT record_my_sale_payment(1, 'Full Payment', 'Cash', 700, 700)`), '0.00');
  eq('paid in full', await paid(1), 1000);
  eq('the stock moved once', await one('SELECT "QOH" FROM "Stock"'), 8);

  // A refused first payment leaves the stock alone
  await db.exec(`INSERT INTO "Sale" ("SaleDate", "TotalAmount", "Customer_CustomerID", "SaleType") VALUES (CURRENT_DATE, 500, 1, 'Spare Part');
    INSERT INTO "Sale_Item" ("Sale_SaleID", "Stock_Stock_ID", "ItemDescription", "Quantity", "UnitPrice", "Warranty_Months") VALUES (6, 1, 'Brake Pad', 1, 500, 6);`);
  eq('first payment too high', await admin(insert(6, 501)), LEFT('500.00'));
  eq('stock untouched', await one('SELECT "QOH" FROM "Stock"'), 8);
  eq('stock not marked as taken', await one('SELECT "StockDeducted" FROM "Sale" WHERE "SaleID" = 6'), false);

  // Several rows in one statement, and amounts that are not numbers
  eq('two rows in one insert', await admin(insert(3, 600) + `, (CURRENT_DATE, 600, 'Cash', 'Instalment', 3)`), LEFT('400.00'));
  eq('neither is saved', await paid(3), 0);
  eq('NaN', await admin(insert(3, `'NaN'`)), LEFT('1,000.00'));
  eq('sale with total 0', await admin(insert(5, 1)), FULL);
  eq('unknown sale: the foreign key answers', /Payment_Sale_FK/.test(await admin(insert(999, 5))), true);

  // Editing in the Admin Panel (it always sends every column)
  eq('deposit on sale 3', await admin(insert(3, 400)), 1);
  const id = await last();
  const edit = (set, pid = id) => admin(`UPDATE "Payment" SET ${set} WHERE "PaymentID" = ${pid}`);
  eq('raise it within the total', await edit('"AmountPaid" = 1000, "Sale_SaleID" = 3'), 1);
  eq('raise it above the total', await edit('"AmountPaid" = 1000.01, "Sale_SaleID" = 3'), LEFT('1,000.00'));
  eq('lower it', await edit('"AmountPaid" = 400, "Sale_SaleID" = 3'), 1);
  eq('move it to a paid sale', await edit('"AmountPaid" = 400, "Sale_SaleID" = 2'), FULL);
  eq('move and lower it, still too much', await edit('"AmountPaid" = 1, "Sale_SaleID" = 2'), FULL);
  eq('move it without sending the amount', await edit('"Sale_SaleID" = 2'), FULL);
  eq('move it to a sale with room', await edit('"AmountPaid" = 400, "Sale_SaleID" = 6'), 1);
  eq('and back', await edit('"AmountPaid" = 400, "Sale_SaleID" = 3'), 1);

  // A sale that was overpaid before the change can be corrected
  eq('overpaid: change the method', await edit(`"AmountPaid" = 700, "Sale_SaleID" = 4, "PaymentMethod" = 'Card'`, 2), 1);
  eq('overpaid: nothing more', await admin(insert(4, 1)), FULL);
  eq('overpaid: not higher', await edit('"AmountPaid" = 701', 2), LEFT('300.00'));
  eq('overpaid: lower', await edit('"AmountPaid" = 650', 2), 1);
  eq('overpaid: delete a payment', await admin('DELETE FROM "Payment" WHERE "PaymentID" = 2'), 1);
  eq('then the rest can be paid', await admin(insert(4, 300)), 1);

  // What must keep working: payments without a sale, a cancelled reservation, the refund answer
  eq('payment of an online order', await admin(insert('NULL', 99999, [', "Online_Order_OrderID"', ', 1'])), 1);
  eq('payment moved from the sale to its order', await edit('"Sale_SaleID" = NULL, "Online_Order_OrderID" = 1'), 1);
  await db.exec(`DO $$ BEGIN BEGIN ${insert(2, 5)}; EXCEPTION WHEN raise_exception THEN PERFORM set_config('t.r', 'refund_required', false); END; END $$;`);
  eq('an online function can answer refund_required', await one(`SELECT current_setting('t.r', true)`), 'refund_required');
  eq('nobody calls the function', /permission denied/.test(await admin('SELECT payment_sale_limit()')), true);

  // The lock comes before the sum, and only on the sale of this payment
  const src = await one(`SELECT prosrc FROM pg_proc WHERE proname = 'payment_sale_limit'`);
  const lock = src.indexOf('FROM public."Sale" WHERE "SaleID" = NEW."Sale_SaleID" FOR NO KEY UPDATE');
  eq('the sale is locked before the sum', lock > 0 && lock < src.indexOf('SUM("AmountPaid")'), true);
  eq('a new look at the data for each step', await one(`SELECT provolatile FROM pg_proc WHERE proname = 'payment_sale_limit'`), 'v');

  const before = await one('SELECT COUNT(*)::int FROM "Payment"');
  const error = await db.exec(C2).then(() => '', (e) => e.message);
  eq('C2 gives 5 ok lines', [(error.match(/\nok: /g) ?? []).length, error.includes('WRONG')], [5, false]);
  const tabs = [];
  for (const sql of TABS) {
    tabs.push(await db.exec(sql.replace('"SaleID" = 0', '"SaleID" = 6').replace('pg_sleep(20)', 'pg_sleep(0)')).then(() => '', (e) => e.message.slice(0, 5)));
  }
  eq('C3: both tabs end with an error', tabs, ['TAB 1', 'WRONG']);
  eq('C2 and C3 save nothing', await one('SELECT COUNT(*)::int FROM "Payment"'), before);

  await db.exec(ROLLBACK);
  eq('rollback: the trigger is gone', (await db.query(C1)).rows.length, 0);
  eq('rollback: as before', await admin(insert(2, 1)), 1);
  return { failed, count };
}

const MUTATIONS = {
  'limit not checked': ['IF NEW."AmountPaid" > v_left THEN', 'IF false THEN'],
  'exact balance refused': ['IF NEW."AmountPaid" > v_left THEN', 'IF NEW."AmountPaid" >= v_left THEN'],
  'sale not locked': [' FOR NO KEY UPDATE', ''],
  'own amount counted on an edit': [` AND "PaymentID" IS DISTINCT FROM NEW."PaymentID"`, ''],
  'overpaid sale cannot be corrected': ['AND NEW."AmountPaid" <= OLD."AmountPaid" THEN', 'AND false THEN'],
  'raising on the same sale not checked': ['AND NEW."AmountPaid" <= OLD."AmountPaid" THEN', 'THEN'],
  'moving to another sale not checked': [`NEW."Sale_SaleID" IS NOT DISTINCT FROM OLD."Sale_SaleID"\n       AND`, ''],
  'edits not covered': ['AFTER INSERT OR UPDATE OF "AmountPaid", "Sale_SaleID"', 'AFTER INSERT'],
  'balance told to users without access': ['    AFTER INSERT OR UPDATE OF', '    BEFORE INSERT OR UPDATE OF'],
  'moves not covered': ['UPDATE OF "AmountPaid", "Sale_SaleID"', 'UPDATE OF "AmountPaid"'],
  'paid sale has no message of its own': ['WHEN v_left <= 0 THEN', 'WHEN false THEN'],
  'anyone can call it': ['REVOKE ALL ON FUNCTION public.payment_sale_limit() FROM PUBLIC, anon, authenticated, service_role;', ''],
  'cannot run twice': ['DROP TRIGGER IF EXISTS payment_a_sale_limit_trg ON public."Payment";', ''],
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
