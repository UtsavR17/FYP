// Task 66: runs docs/Task66_Schema_Changes.sql on a throwaway in-memory Postgres (PGlite) and
// checks every rule against the real finalize_online_order (tests/sql/task66_base.sql).
//
// It can never touch Supabase: there is no connection string, no .env and no network code here.
// The database lives in this process and disappears when it ends.
//
// PGlite is not a dependency of this project. Install it in any folder outside the repo:
//     npm install @electric-sql/pglite
// Then, from the repo root (PGLITE_DIR = the folder where you ran npm install):
//     PGLITE_DIR=C:/some/folder node tests/task66_sql_check.mjs            the checks
//     PGLITE_DIR=C:/some/folder node tests/task66_sql_check.mjs --mutate   break each SQL rule in turn
//
// Not covered (PGlite has one connection): two people pressing Delivered at the same moment, and
// Supabase itself (API exposure, the live versions of the functions and policies).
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

const read = (p) => readFileSync(join(here, p), 'utf8').replace(/\r\n/g, '\n');
const BASE = read('sql/task66_base.sql');
const FILE = read('../docs/Task66_Schema_Changes.sql');
const between = (a, b) => FILE.slice(FILE.indexOf(a), FILE.indexOf(b));
const CHANGE = between('BEGIN;\n', '-- PART C. CHECKS AFTER');
const SELF_TEST = FILE.slice(FILE.indexOf('/*\nDO $$') + 3, FILE.indexOf('*/', FILE.indexOf('/*\nDO $$')));
const ROLLBACK = FILE.slice(FILE.indexOf('-- DROP TRIGGER  IF EXISTS')).replace(/^-- ?/gm, '');

const U = (n) => `00000000-0000-0000-0000-00000000000${n}`;
const USERS = { staff: U(1), driver: U(2), mechanic: U(3), customer: U(4), driver2: U(5) };

const SEED = `
INSERT INTO auth.users VALUES ${Object.entries(USERS).map(([n, id]) => `('${id}', '${n}@example.com')`).join(', ')};
INSERT INTO "Staff_User" VALUES ('${USERS.staff}');
INSERT INTO "Role" ("Role_Name", "HourlyRate") VALUES ('Delivery', 100), ('Mechanic', 100);
INSERT INTO "Employee" ("FirstName", "LastName", "Role_Role_ID", "AuthUserID") VALUES
  ('Dev', 'Driver', 1, '${USERS.driver}'), ('Max', 'Mechanic', 2, '${USERS.mechanic}'), ('Dina', 'Driver', 1, '${USERS.driver2}');
INSERT INTO "Customer" ("FirstName", "LastName", "Email") VALUES ('Asha', 'ramgoolam', 'asha@example.com');
INSERT INTO "Stock" ("QOH") VALUES (100), (100), (1);
INSERT INTO "New_MotorBike" ("Status") VALUES ('Available'), ('Available');
GRANT SELECT ON ALL TABLES IN SCHEMA public TO authenticated;
`;

/** Runs every check against one version of the SQL; returns the names of the failed checks. */
async function run(change, verbose) {
  const db = await PGlite.create();
  const failed = [];
  let count = 0;
  const check = (name, ok, detail = '') => {
    count += 1;
    if (!ok) failed.push(name);
    if (verbose) console.log(`${ok ? 'ok  ' : 'FAIL'} ${name}${ok ? '' : ` ${detail}`}`);
  };
  const eq = (name, got, want) =>
    check(name, JSON.stringify(got) === JSON.stringify(want), `got ${JSON.stringify(got)}, wanted ${JSON.stringify(want)}`);

  const one = async (sql) => Object.values((await db.query(sql)).rows[0] ?? {})[0];
  const status = (id) => one(`SELECT "Status" FROM "Online_Order" WHERE "OrderID" = ${id}`);
  /** Runs one query as a Supabase role and user; returns { rows } or { error }. */
  const as = async (role, user, sql) => {
    await db.exec(`SET request.jwt.claims = '${user ? JSON.stringify({ sub: USERS[user] }) : ''}'; SET ROLE ${role};`);
    try {
      const r = await db.query(sql);
      return { rows: r.rows, affected: r.affectedRows };
    } catch (e) {
      return { error: e.message };
    } finally {
      await db.exec(`RESET ROLE; SET request.jwt.claims = '';`);
    }
  };
  let n = 0;
  const order = async (fulfilment, total, { stock = 1, qty = 2, start = 'Pending Payment' } = {}) => {
    n += 1;
    const d = fulfilment === 'Delivery';
    const id = await one(`INSERT INTO "Online_Order"
      ("Customer_CustomerID", "FulfilmentMethod", "TotalAmount", "StripeSessionID", "Status", "DeliveryStreet", "DeliveryTown", "DeliveryPostCode", "DeliveryPhone", "EstimatedDate")
      VALUES (1, '${fulfilment}', ${total}, 'cs_${n}', '${start}', ${d ? "'1 Royal Road', 'Curepipe', '74000', '57000000'" : 'NULL, NULL, NULL, NULL'}, '2026-12-29') RETURNING "OrderID"`);
    await db.exec(`INSERT INTO "Online_Order_Item" ("Online_Order_OrderID", "Stock_Stock_ID", "ItemDescription", "Quantity", "UnitPrice") VALUES (${id}, ${stock}, 'Brake Pad - Honda', ${qty}, ${total})`);
    return { id, session: `cs_${n}`, pi: `pi_${n}` };
  };
  const finalize = (o) =>
    as('service_role', null, `SELECT finalize_online_order(${o.id}, '${o.session}', '${o.pi}') AS r`).then((r) => r.error ?? r.rows[0].r);
  const deliver = (user, id, role = 'authenticated') =>
    as(role, user, `SELECT mark_order_delivered(${id}) AS r`).then((r) => r.error ?? r.rows[0].r);

  try {
    await db.exec(BASE);
    await db.exec(SEED);
    const oldPaid = await order('Delivery', 100, { start: 'Paid' });
    const oldPickup = await order('Pickup', 100, { start: 'Paid' });
    const oldProcessing = await order('Delivery', 100, { start: 'Processing' });
    const before = await order('Delivery', 100);
    eq('before the change a paid order stays Paid', [await finalize(before), await status(before.id)], ['paid', 'Paid']);

    await db.exec(change);
    await db.exec(change);
    check('the file runs twice without an error', true);

    // The rule, through the real payment function
    for (const [name, fulfilment, total, want] of [
      ['delivery at 4,999.99', 'Delivery', 4999.99, 'Out for Delivery'],
      ['small delivery', 'Delivery', 150, 'Out for Delivery'],
      ['delivery at exactly 5,000', 'Delivery', 5000, 'Paid'],
      ['delivery at 5,000.01', 'Delivery', 5000.01, 'Paid'],
      ['delivery at 12,000', 'Delivery', 12000, 'Paid'],
      ['small pickup', 'Pickup', 150, 'Ready for Pickup'],
      ['pickup at exactly 5,000', 'Pickup', 5000, 'Ready for Pickup'],
      ['pickup at 12,000', 'Pickup', 12000, 'Ready for Pickup'],
    ]) {
      const o = await order(fulfilment, total);
      const qoh = await one('SELECT "QOH" FROM "Stock" WHERE "Stock_ID" = 1');
      eq(`${name}: finalize answers paid`, await finalize(o), 'paid');
      eq(`${name}: status`, await status(o.id), want);
      eq(`${name}: a repeated Stripe event`, await finalize(o), 'already_paid');
      eq(`${name}: status after the repeat`, await status(o.id), want);
      const row = (await db.query(`SELECT "PaidAt" IS NOT NULL AS paid, "StripePaymentIntentID" AS pi, "Updated_By" AS by,
        (SELECT count(*)::int FROM "Payment" p WHERE p."Online_Order_OrderID" = o."OrderID" AND p."AmountPaid" = o."TotalAmount") AS payments,
        (SELECT "QOH" FROM "Stock" WHERE "Stock_ID" = 1) AS qoh FROM "Online_Order" o WHERE "OrderID" = ${o.id}`)).rows[0];
      eq(`${name}: payment, stock once, audit`, row, { paid: true, pi: o.pi, by: 'system', payments: 1, qoh: qoh - 2 });
    }

    // Sold out: cancelled and refunded as before, stock untouched
    const sold = await order('Delivery', 100, { stock: 3, qty: 2 });
    eq('sold out: refund_required and Cancelled', [await finalize(sold), await status(sold.id)], ['refund_required', 'Cancelled']);
    eq('sold out: stock not changed', await one('SELECT "QOH" FROM "Stock" WHERE "Stock_ID" = 3'), 1);
    const expired = await order('Pickup', 100);
    await as('service_role', null, `SELECT expire_online_order(${expired.id}, '${expired.session}')`);
    eq('expired checkout is Cancelled', await status(expired.id), 'Cancelled');

    // Reservation: still Paid, with its sale and deposit
    const res = await one(`INSERT INTO "Online_Order" ("Customer_CustomerID", "FulfilmentMethod", "OrderType", "New_MotorBike_NB_ID", "BikeDescription", "BikePrice", "ReservedUntil", "TotalAmount", "StripeSessionID")
      VALUES (1, 'Pickup', 'Reservation', 1, 'Honda CB', 1000, '2026-12-30', 100, 'cs_res') RETURNING "OrderID"`);
    eq('reservation: finalize answers paid', await finalize({ id: res, session: 'cs_res', pi: 'pi_res' }), 'paid');
    eq('reservation: stays Paid', await status(res), 'Paid');
    eq('reservation: deposit on its sale', await one(`SELECT count(*)::int FROM "Payment" p JOIN "Online_Order" o ON o."Sale_SaleID" = p."Sale_SaleID" WHERE o."OrderID" = ${res}`), 1);

    // Orders that existed before the change
    eq('old Paid delivery not touched', await status(oldPaid.id), 'Paid');
    eq('old Paid pickup not touched', await status(oldPickup.id), 'Paid');
    eq('old Processing not touched', await status(oldProcessing.id), 'Processing');
    const staffSet = (id, s) => as('authenticated', 'staff', `UPDATE "Online_Order" SET "Status" = '${s}' WHERE "OrderID" = ${id}`);
    await staffSet(oldPaid.id, 'Paid');
    eq('saving an old Paid order again does not move it', await status(oldPaid.id), 'Paid');
    await db.exec(`UPDATE "Online_Order" SET "CardBrand" = 'visa' WHERE "OrderID" = ${oldPaid.id}`);
    eq('saving card details does not move an order', await status(oldPaid.id), 'Paid');

    // Staff buttons at 5,000 or more, and cancelling
    const big = await order('Delivery', 5000);
    await finalize(big);
    await staffSet(big.id, 'Processing');
    eq('staff: Start Processing still works', await status(big.id), 'Processing');
    await staffSet(big.id, 'Out for Delivery');
    eq('staff: Mark Out for Delivery still works', await status(big.id), 'Out for Delivery');
    const small = await order('Delivery', 900);
    await finalize(small);
    const cancel = (id) => as('authenticated', 'staff', `SELECT cancel_paid_online_order(${id}) AS r`).then((r) => r.error ?? r.rows[0].r);
    eq('an automatic delivery cannot be cancelled', await cancel(small.id), 'NOT_CANCELLABLE');
    const big2 = await order('Delivery', 7000);
    await finalize(big2);
    eq('a Paid order of 7,000 can still be cancelled', [await cancel(big2.id), await status(big2.id)], [true, 'Cancelled']);

    // delivery_orders
    const list = async (role, user) => {
      const r = await as(role, user, 'SELECT * FROM delivery_orders ORDER BY order_id');
      return r.error ?? r.rows;
    };
    const wanted = (await db.query(`SELECT "OrderID" AS id FROM "Online_Order" WHERE "Status" = 'Out for Delivery' ORDER BY 1`)).rows.map((r) => r.id);
    const seen = await list('authenticated', 'driver');
    eq('driver sees every Out for Delivery order', seen.map?.((r) => r.order_id), wanted);
    eq('both drivers share the list', (await list('authenticated', 'driver2')).length, wanted.length);
    eq('columns', Object.keys(seen[0] ?? {}), ['order_id', 'customer_name', 'delivery_street', 'delivery_town', 'delivery_post_code', 'delivery_phone', 'estimated_date', 'items']);
    eq('name shortened, items listed', [seen[0]?.customer_name, seen[0]?.items], ['Asha R.', 'Brake Pad - Honda x2']);
    for (const who of ['mechanic', 'staff', 'customer']) eq(`${who} sees an empty list`, await list('authenticated', who), []);
    check('anonymous visitors are refused the list', /permission denied for view delivery_orders/.test(String(await list('anon', null))));
    check('the list is read only', /cannot|permission denied/.test((await as('authenticated', 'driver', `UPDATE delivery_orders SET delivery_town = 'x'`)).error ?? ''));
    eq('driver reads no order directly', (await as('authenticated', 'driver', 'SELECT * FROM "Online_Order"')).rows, []);
    eq('driver changes no order directly', (await as('authenticated', 'driver', `UPDATE "Online_Order" SET "Status" = 'Completed'`)).affected, 0);
    eq('driver reads no customer directly', (await as('authenticated', 'driver', 'SELECT * FROM "Customer"')).rows, []);

    // mark_order_delivered
    eq('mechanic is refused', await deliver('mechanic', small.id), 'NOT_DELIVERY_STAFF');
    eq('staff who are not employees are refused', await deliver('staff', small.id), 'NOT_EMPLOYEE');
    eq('customer is refused', await deliver('customer', small.id), 'NOT_EMPLOYEE');
    check('anonymous visitors are refused', /permission denied/.test(String(await deliver(null, small.id, 'anon'))));
    eq('refusals change nothing', await status(small.id), 'Out for Delivery');
    eq('unknown order', await deliver('driver', 99999), 'ORDER_NOT_FOUND');
    eq('a Paid order is refused', await deliver('driver', oldPaid.id), 'NOT_OUT_FOR_DELIVERY');
    eq('a pickup order is refused', await deliver('driver', oldPickup.id), 'NOT_OUT_FOR_DELIVERY');
    eq('a reservation is refused', await deliver('driver', res), 'NOT_OUT_FOR_DELIVERY');
    eq('driver delivers', [await deliver('driver', small.id), await status(small.id)], [true, 'Completed']);
    eq('who delivered is in Updated_By', await one(`SELECT "Updated_By" FROM "Online_Order" WHERE "OrderID" = ${small.id}`), 'driver@example.com');
    eq('second press is refused', await deliver('driver2', small.id), 'NOT_OUT_FOR_DELIVERY');
    eq('a big order sent out by staff can be delivered', await deliver('driver2', big.id), true);
    const still = (await list('authenticated', 'driver')).map((r) => r.order_id);
    check('delivered orders leave the list', !still.includes(small.id) && !still.includes(big.id));

    // Refunds
    const refund = (id, amount) => db.exec(`UPDATE "Online_Order" SET "RefundedAmount" = ${amount}, "RefundedAt" = now() WHERE "OrderID" = ${id}`);
    const full = await order('Delivery', 800);
    const part = await order('Delivery', 800);
    await finalize(full);
    await finalize(part);
    await refund(full.id, 800);
    await refund(part.id, 799.99);
    const ids = (await list('authenticated', 'driver')).map((r) => r.order_id);
    check('a fully refunded order is not in the list', !ids.includes(full.id));
    check('a partly refunded order is in the list', ids.includes(part.id));
    eq('a fully refunded order is refused', [await deliver('driver', full.id), await status(full.id)], ['ORDER_REFUNDED', 'Out for Delivery']);
    eq('a partly refunded order can be delivered', await deliver('driver', part.id), true);
    await refund(part.id, 800);
    eq('delivered then refunded: still not out for delivery', await deliver('driver', part.id), 'NOT_OUT_FOR_DELIVERY');

    // Role name, limit and permissions
    const role = (name) => db.exec(`UPDATE "Role" SET "Role_Name" = '${name}' WHERE "Role_ID" = 1`);
    const isDriver = () => as('authenticated', 'driver', 'SELECT is_delivery_employee() AS r').then((r) => r.rows[0].r);
    await role(' DELIVERY ');
    eq('role name: capitals and spaces do not matter', await isDriver(), true);
    await role('Delivery lead');
    eq('role name: any other name has no access', await isDriver(), false);
    await role('Delivery');
    eq('signed-in users can read the limit', Number((await as('authenticated', 'staff', 'SELECT auto_delivery_limit() AS r')).rows?.[0]?.r), 5000);
    for (const f of ['auto_delivery_limit()', 'is_delivery_employee()']) {
      check(`anonymous visitors cannot call ${f}`, /permission denied/.test((await as('anon', null, `SELECT ${f}`)).error ?? ''));
    }
    eq('the trigger function is closed to signed-in users', await one(`SELECT has_function_privilege('authenticated', 'auto_order_flow()', 'EXECUTE')`), false);
    await db.exec(change.replace('SELECT 5000::numeric;', 'SELECT 200::numeric;'));
    const at200 = [await order('Delivery', 199.99), await order('Delivery', 200)];
    for (const o of at200) await finalize(o);
    eq('changing the one number changes the rule', [await status(at200[0].id), await status(at200[1].id)], ['Out for Delivery', 'Paid']);
    await db.exec(change);

    // The self test in part C, then the rollback
    const total = await one('SELECT count(*)::int FROM "Online_Order"');
    const self = await db.exec(SELF_TEST).then(() => 'no error', (e) => e.message);
    eq('part C3: six ok lines, none wrong', [(self.match(/\nok:/g) ?? []).length, /WRONG|skipped/.test(self)], [6, false]);
    eq('part C3 leaves no order behind', await one('SELECT count(*)::int FROM "Online_Order"'), total);
    await db.exec(ROLLBACK);
    const after = await order('Delivery', 100);
    eq('rollback: a paid order stays Paid again', [await finalize(after), await status(after.id)], ['paid', 'Paid']);
    eq('rollback removes every new object', await one(`SELECT (SELECT count(*) FROM pg_proc WHERE proname IN ('auto_delivery_limit', 'auto_order_flow', 'is_delivery_employee', 'mark_order_delivered'))::int + (SELECT count(*) FROM pg_views WHERE viewname = 'delivery_orders')::int`), 0);
  } catch (e) {
    check(`stopped early: ${e.message}`, false);
  } finally {
    await db.close();
  }
  return { failed, count };
}

const MUTATIONS = {
  'limit is inclusive': ['NEW."TotalAmount" < public.auto', 'NEW."TotalAmount" <= public.auto'],
  'limit changed': ['SELECT 5000::numeric;', 'SELECT 5001::numeric;'],
  'limit ignored': [`\n          AND NEW."TotalAmount" < public.auto_delivery_limit() THEN`, ' THEN'],
  'pickup not moved': [`NEW."Status" := 'Ready for Pickup';`, 'NULL;'],
  'pickup sent out': [`NEW."Status" := 'Ready for Pickup';`, `NEW."Status" := 'Out for Delivery';`],
  'reservations moved too': [`\n          AND NEW."OrderType" = 'Parts')`, ')'],
  'acts on any change to Paid': [`OLD."Status" = 'Pending Payment'\n          AND `, ''],
  'acts on every status change': [`\n          AND NEW."Status" = 'Paid'\n`, '\n'],
  'trigger raises an error': [`    RETURN NEW;      -- anything`, `    RAISE EXCEPTION 'X'; RETURN NEW;      -- anything`],
  'any employee is delivery staff': [`\n          AND LOWER(BTRIM(r."Role_Name")) = 'delivery')`, ')'],
  'role name must match capitals': [`LOWER(BTRIM(r."Role_Name")) = 'delivery'`, `r."Role_Name" = 'Delivery'`],
  'list open to everyone': ['\n  AND (SELECT public.is_delivery_employee())', ''],
  'list shows every status': [`o."Status" = 'Out for Delivery'\n  AND `, ''],
  'list shows refunded orders': [`\n  AND NOT (o."RefundedAmount" > 0 AND o."RefundedAmount" >= o."TotalAmount")`, ''],
  'list hides partly refunded orders': [`(o."RefundedAmount" > 0 AND o."RefundedAmount" >= o."TotalAmount")`, '(o."RefundedAmount" > 0)'],
  'full last name shown': ['UPPER(LEFT(c."LastName", 1))', 'c."LastName"'],
  'list readable by visitors': ['REVOKE ALL ON public.delivery_orders FROM PUBLIC, anon, authenticated;', ''],
  'employee check removed': [`    IF public.current_employee_id() IS NULL THEN RAISE EXCEPTION 'NOT_EMPLOYEE'; END IF;\n`, ''],
  'delivery role check removed': [`    IF NOT public.is_delivery_employee() THEN RAISE EXCEPTION 'NOT_DELIVERY_STAFF'; END IF;\n`, ''],
  'any status can be delivered': [`v_order."Status" <> 'Out for Delivery'\n       OR `, ''],
  'refunded orders can be delivered': [`        RAISE EXCEPTION 'ORDER_REFUNDED';`, '        NULL;'],
  'partly refunded orders refused': [`v_order."RefundedAmount" > 0 AND v_order."RefundedAmount" >= v_order."TotalAmount"`, 'v_order."RefundedAmount" > 0'],
  'unknown order not reported': [`    IF NOT FOUND THEN RAISE EXCEPTION 'ORDER_NOT_FOUND'; END IF;\n`, ''],
  'delivered button open to visitors': ['REVOKE ALL ON FUNCTION public.mark_order_delivered(INTEGER) FROM PUBLIC, anon;', ''],
  'trigger function callable': ['REVOKE ALL ON FUNCTION public.auto_order_flow()             FROM PUBLIC, anon, authenticated;', ''],
  'staff cannot read the limit': ['REVOKE ALL ON FUNCTION public.auto_delivery_limit()         FROM PUBLIC, anon;\n',
    'REVOKE ALL ON FUNCTION public.auto_delivery_limit() FROM PUBLIC, anon, authenticated;\n', 'GRANT EXECUTE ON FUNCTION public.auto_delivery_limit()         TO authenticated;', ''],
};

if (!process.argv.includes('--mutate')) {
  const { failed, count } = await run(CHANGE, true);
  console.log(`\nRan ${count} SQL checks, ${failed.length} failed`);
  process.exit(failed.length ? 1 : 0);
}
let survived = 0;
for (const [name, pairs] of Object.entries(MUTATIONS)) {
  let sql = CHANGE;
  for (let i = 0; i < pairs.length; i += 2) {
    if (sql.split(pairs[i]).length !== 2) throw new Error(`mutation text not found once: ${name}`);
    sql = sql.replace(pairs[i], () => pairs[i + 1]);
  }
  const { failed } = await run(sql, false);
  if (!failed.length) survived += 1;
  console.log(`${name}: ${failed.length} failing -> ${failed.slice(0, 3).join('; ') || 'NONE (mutation survived!)'}`);
}
console.log(`\n${Object.keys(MUTATIONS).length} SQL mutations, ${survived} survived`);
process.exit(survived ? 1 : 0);
