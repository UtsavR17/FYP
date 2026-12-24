// Task 70: runs docs/task70_employee_sales.sql on a throwaway in-memory Postgres (PGlite) and checks
// every rule against the real tables and the real stock trigger (database_codes/).
//
// It can never touch Supabase: there is no connection string, no .env and no network code here.
// The database lives in this process and disappears when it ends.
//
// PGlite is not a dependency of this project. Install it in any folder outside the repo:
//     npm install @electric-sql/pglite
// Then, from the repo root (PGLITE_DIR = the folder where you ran npm install):
//     PGLITE_DIR=C:/some/folder node tests/task70_sql_check.mjs                the checks
//     PGLITE_DIR=C:/some/folder node tests/task70_sql_check.mjs --mutate       break each SQL rule in turn
//     PGLITE_DIR=C:/some/folder node tests/task70_sql_check.mjs --mutate 1/4   only the first quarter
//
// Not covered (PGlite has one connection): two requests at the same moment. What is checked instead
// is that the locks are in the functions, and what the second request meets once the first is saved.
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
const PARTS = codes('Sales_SpareParts.sql');
const BASE = [
  cut(EXTRA, '-- @@ PART 1', '-- @@ PART 2'),
  codes('creating_tables.sql'),
  codes('phase_3.sql').split('-- PO_NewMotorBike')[0],
  cut(codes('adding_uniqueness.sql'), '-- STEP 2: Add UNIQUE'),
  cut(EXTRA, '-- @@ PART 2'),
  cut(PARTS, '-- SECTION 1. SALE', '-- SECTION 4. VERIFICATION'),
].join('\n');

const FILE = read('../docs/task70_employee_sales.sql');
const CHECKS_BEFORE = cut(FILE, '-- A1. Names', '-- PART B. THE CHANGE');
const CHANGE = cut(FILE, 'BEGIN;\n', '-- PART C. CHECKS AFTER');
const CHECKS_AFTER = cut(FILE, '-- C1. Read only', '-- C4. OPTIONAL');
const SELF_TEST = cut(FILE, '/*\nDO $$', '*/').slice(3);
const ROLLBACK = cut(FILE, '-- DROP VIEW     IF EXISTS').replace(/^-- ?/gm, '');

const U = (n) => `00000000-0000-0000-0000-00000000000${n}`;
const USERS = { staff: U(1), sara: U(2), sam: U(3), mechanic: U(4), driver: U(5), customer: U(6) };
const MAIL = (n) => `${n}.long.address@motorbike-shop.example.com`;   // longer than 20 characters

const SEED = `
INSERT INTO auth.users VALUES ${Object.entries(USERS).map(([n, id]) => `('${id}', '${MAIL(n)}')`).join(', ')};
INSERT INTO "Staff_User" VALUES ('${USERS.staff}');
INSERT INTO "Role" ("Role_Name", "HourlyRate") VALUES ('Sales', 100), ('Mechanic', 100), ('Delivery', 100);
INSERT INTO "Employee" ("FirstName", "LastName", "Phone", "Role_Role_ID", "AuthUserID") VALUES
  ('Sara', 'Seller', '1', 1, '${USERS.sara}'), ('Sam', 'Seller', '2', 1, '${USERS.sam}'),
  ('Max', 'Mechanic', '3', 2, '${USERS.mechanic}'), ('Dev', 'Driver', '4', 3, '${USERS.driver}');
INSERT INTO "Customer" ("FirstName", "LastName", "PhoneNumber", "Email", "Street", "Town", "NIC") VALUES
  ('Asha', 'Ramgoolam', '57001111', 'asha@example.com', 'Royal Road', 'Curepipe', 'R0101'),
  ('Ben', 'Li_100%', '57002222', 'ben@example.com', 'Main Road', 'Ebene', 'L0202');
INSERT INTO "Brand" ("Brand_Name", "CountryOfOrigin") VALUES ('Honda', 'Japan');
INSERT INTO "Color" ("Color") VALUES ('Red');
INSERT INTO "Model" ("Brand_Brand_ID", "Description") VALUES (1, 'CB125');
INSERT INTO "Category" ("CAT_desc") VALUES ('Brakes');
INSERT INTO "Spare_Parts" ("SP_name", "SP_desc", "Category_CAT_ID") VALUES ('Brake Pad', 'x', 1), ('Oil Filter', 'x', 1);
INSERT INTO "Stock" ("Size", "QOH", "S_Price", "Warranty", "Spare_Parts_SP_id", "Brand_Brand_ID") VALUES
  ('M', 10, 250.50, 6, 1, 1), (NULL, 4, 100, 500, 2, 1), ('L', 0, 80, 0, 1, 1), ('S', 5, 0, 0, 1, 1);
INSERT INTO "New_MotorBike" ("Year", "Price", "VIN", "Status", "Model_Model_No", "Color_Color", "Warranty_Months",
  "EngineCC", "FuelType", "Transmission", "FuelTankCapacity") VALUES
  ${[['A', 100000, 'Available'], ['B', 90000, 'Sold'], ['C', 80000, 'Available'], ['D', 70000, 'Available'],
    ['E', 60000, 'Available'], ['F', 0, 'Available'], ['G', 50000, 'Available'], ['H', 40000, 'Available']]
    .map(([v, p, s]) => `(2026, ${p}, 'VIN-${v}', '${s}', 1, 'Red', 24, 125, 'Petrol', 'Manual', 10)`).join(', ')};
-- 3 pending in time, 4 approved in time, 5 pending too late, 7 approved too late
INSERT INTO "Reservation_Application" ("Customer_CustomerID", "New_MotorBike_NB_ID", "Status", "DecideBy", "PayBy") VALUES
  (1, 3, 'Pending', now() + interval '1 day', NULL), (1, 4, 'Approved', now() - interval '1 day', now() + interval '1 day'),
  (2, 5, 'Pending', now() - interval '1 minute', NULL), (2, 7, 'Approved', now() - interval '3 days', now() - interval '1 minute');
`;

/** Runs every check against one version of the SQL; returns the names of the failed checks. */
async function run(base, change, verbose) {
  const db = await base.clone();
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
  const row = async (sql) => (await db.query(sql)).rows[0];
  /** Runs one query as a Supabase role and user; returns { rows } or { error, detail }. */
  const as = async (user, sql, role = 'authenticated') => {
    await db.exec(`SET request.jwt.claims = '${user ? JSON.stringify({ sub: USERS[user] }) : ''}'; SET ROLE ${role};`);
    try {
      const r = await db.query(sql);
      return { rows: r.rows, affected: r.affectedRows };
    } catch (e) {
      return { error: e.message, detail: e.detail };
    } finally {
      await db.exec(`RESET ROLE; SET request.jwt.claims = '';`);
    }
  };
  /** Value of a one-value query, or the error message. */
  const val = async (user, sql, role) => {
    const r = await as(user, sql, role);
    return r.error ?? Object.values(r.rows[0] ?? {})[0];
  };
  const bikeSale = (user, bike, price, customer = 1) => val(user, `SELECT create_my_bike_sale(${customer}, ${bike}, ${price})`);
  const partSql = (items, customer = 1) =>
    `SELECT create_my_parts_sale(${customer}, ${items === null ? 'NULL' : `'${JSON.stringify(items)}'`})`;
  const partSale = (user, items, customer) => val(user, partSql(items, customer));
  const line = (stock_id, quantity, shown_price) => ({ stock_id, quantity, shown_price });
  const pay = (user, sale, type, amount, balance, method = 'Cash') =>
    val(user, `SELECT record_my_sale_payment(${sale}, ${type === null ? 'NULL' : `'${type}'`}, ${method === null ? 'NULL' : `'${method}'`}, ${amount}, ${balance})`)
      .then((v) => (Number.isNaN(Number(v)) ? v : Number(v)));
  const counts = () => row(`SELECT (SELECT count(*)::int FROM "Sale") AS sales, (SELECT count(*)::int FROM "Payment") AS payments,
    (SELECT count(*)::int FROM "Customer") AS customers, (SELECT sum("QOH")::int FROM "Stock") AS stock`);
  const customerSql = (over = {}) => {
    const v = { first: 'Cara', last: 'Doe', phone: '57003333', email: 'cara@example.com', street: 'Church St', town: 'Rose Hill', nic: 'D0303', home: null, post: null, ...over };
    return `SELECT add_sale_customer(${Object.values(v).map((x) => (x === null ? 'NULL' : `'${x}'`)).join(', ')})`;
  };
  const VIEWS = ['sale_bikes', 'sale_parts', 'my_sales', 'my_sale_items', 'my_sale_payments'];
  const CALLS = {
    search: `SELECT * FROM search_sale_customers('asha')`,
    customer: customerSql(),
    bike: 'SELECT create_my_bike_sale(1, 1, 100000)',
    parts: partSql([line(1, 1, 250.5)]),
    payment: `SELECT record_my_sale_payment(1, 'Full Payment', 'Cash', 1, 1)`,
  };

  try {
    await db.exec(CHECKS_BEFORE);
    await db.exec(change);
    await db.exec(change);
    check('the file runs twice without an error', true);
    await db.exec(CHECKS_AFTER);
    eq('audit columns are all 100 wide', await one(`SELECT count(*)::int FROM information_schema.columns WHERE table_schema = 'public'
      AND column_name IN ('Created_By', 'Updated_By') AND character_maximum_length < 100
      AND table_name IN ('Customer', 'New_MotorBike', 'Sale', 'Sale_Item', 'Payment', 'Stock')`), 0);

    // Who is refused. The other three employees are clocked in, so only the role stops them.
    for (const who of ['mechanic', 'driver', 'sam']) await val(who, 'SELECT clock_in()');
    // One sale of Sam's, so that "sees nothing" means something
    const samSale = await partSale('sam', [line(2, 1, 100)], 2);
    eq('Sam records and pays a sale', [Number.isInteger(samSale), await pay('sam', samSale, 'Deposit', 10, 100)], [true, 90]);
    const start = await counts();
    for (const [who, code] of [['mechanic', 'NOT_SALES_STAFF'], ['driver', 'NOT_SALES_STAFF'], ['customer', 'NOT_EMPLOYEE'],
      ['staff', 'NOT_EMPLOYEE'], ['sara', 'NOT_CLOCKED_IN']]) {
      for (const [name, sql] of Object.entries(CALLS)) eq(`${who}: ${name} refused`, await val(who, sql), code);
      for (const v of VIEWS) eq(`${who}: ${v} is empty`, (await as(who, `SELECT * FROM ${v}`)).rows, []);
    }
    for (const [name, sql] of Object.entries(CALLS)) check(`visitor: ${name} refused`, /permission denied/.test(await val(null, sql, 'anon')));
    for (const v of VIEWS) check(`visitor: ${v} refused`, /permission denied/.test(String((await as(null, `SELECT * FROM ${v}`, 'anon')).error)));
    for (const f of ['is_sales_employee()', 'can_sell_now()']) check(`visitor: ${f} refused`, /permission denied/.test(await val(null, `SELECT ${f}`, 'anon')));
    check('the internal check cannot be called', /permission denied/.test(await val('sara', 'SELECT sales_employee_on_shift()')));
    eq('refusals change nothing', await counts(), start);

    await val('sara', 'SELECT clock_in()');
    eq('clocked in: may sell', await val('sara', 'SELECT can_sell_now()'), true);
    for (const [name, want] of [[' SALES ', true], ['Salesperson', false], ['Sales', true]]) {
      await db.exec(`UPDATE "Role" SET "Role_Name" = '${name}' WHERE "Role_ID" = 1`);
      eq(`role name "${name}"`, await val('sara', 'SELECT is_sales_employee()'), want);
    }

    // No direct access to the tables, and the views are read only
    for (const t of ['Sale', 'Sale_Item', 'Payment', 'Customer', 'Stock', 'New_MotorBike', 'Attendance']) {
      eq(`${t}: nothing read directly`, (await as('sara', `SELECT * FROM "${t}"`)).rows, []);
      eq(`${t}: nothing deleted directly`, (await as('sara', `DELETE FROM "${t}"`)).affected, 0);
    }
    check('no direct payment', /row-level security/.test(await val('sara', `INSERT INTO "Payment" ("PaymentDate", "AmountPaid", "PaymentMethod", "PaymentType", "Sale_SaleID") VALUES (now(), 1, 'Cash', 'Deposit', ${samSale})`)));
    for (const v of VIEWS) check(`${v} is read only`, /permission denied|cannot/.test(String((await as('sara', `DELETE FROM ${v}`)).error)));

    // What can be sold
    const bikes = (await as('sara', 'SELECT * FROM sale_bikes ORDER BY bike_id')).rows;
    eq('bikes: Available, priced, not held', bikes.map((b) => b.bike_id), [1, 5, 7, 8]);
    eq('bike columns', bikes[0], { bike_id: 1, brand: 'Honda', model: 'CB125', year: 2026, color: 'Red', vin: 'VIN-A', price: '100000.00', warranty_months: 24 });
    const parts = (await as('sara', 'SELECT * FROM sale_parts ORDER BY stock_id')).rows;
    eq('parts: in stock and priced', parts.map((p) => p.stock_id), [1, 2]);
    eq('part columns', parts[0], { stock_id: 1, category_id: 1, category_name: 'Brakes', label: 'Brake Pad (Honda) [M]', price: '250.50', in_stock: 10, warranty_months: 6 });
    eq('warranty is at most 120', parts[1].warranty_months, 120);

    // Customers
    const search = async (q) => { const r = await as('sara', `SELECT * FROM search_sale_customers('${q}')`); return r.error ?? r.rows.map((x) => x.customer_id); };
    eq('search: columns', (await as('sara', `SELECT * FROM search_sale_customers('asha')`)).rows, [{ customer_id: 1, customer_name: 'Asha Ramgoolam', nic: 'R0101', phone: '57001111' }]);
    eq('search: words in any order, any case', await search('  RAMG   asha '), [1]);
    eq('search: every word must match', await search('asha ben'), []);
    eq('search: NIC', await search('l0202'), [2]);
    eq('search: phone', await search('5700'), [2, 1]);
    eq('search: one character is too short', await search('a'), []);
    eq('search: a comma is ignored', await search('Ramgoolam, Asha'), [1]);
    eq('search: only tabs', (await as('sara', `SELECT * FROM search_sale_customers(E'\\t\\t')`)).rows, []);
    eq('search: empty', await search('  '), []);
    eq('search: % and _ are ordinary characters', [await search('%%'), await search('i_1')], [[], [2]]);
    await db.exec(`INSERT INTO "Customer" ("FirstName", "LastName", "PhoneNumber", "Email", "Street", "Town", "NIC")
      SELECT 'Zed', 'Bulk', '9' || n, 'z@example.com', 'x', 'x', 'Z' || n FROM generate_series(1, 25) n`);
    eq('search: at most 20', (await search('zed')).length, 20);

    const add = async (over) => { const r = await as('sara', customerSql(over)); return r.error ? [r.error, r.detail] : Object.values(r.rows[0])[0]; };
    const cara = await add({ first: ' Cara ', post: ' ' });
    eq('customer added', cara, { customer_id: cara.customer_id, email_in_use: false });
    eq('customer saved, trimmed, with the employee as creator', await row(`SELECT "FirstName" AS f, "PostCode" AS p, "NIC" AS n, "Created_By" AS by FROM "Customer" WHERE "CustomerID" = ${cara.customer_id}`),
      { f: 'Cara', p: null, n: 'D0303', by: MAIL('sara') });
    eq('same NIC', (await add({ phone: '57009999' }))[0], 'CUSTOMER_NIC_EXISTS');
    eq('same NIC with a tab after it', (await add({ phone: '57009999', nic: 'D0303\t' }))[0], 'CUSTOMER_NIC_EXISTS');
    eq('a tab is not a name', await add({ nic: 'N8', phone: '8888', first: '\t', last: '\n' }), ['INVALID_CUSTOMER', 'FirstName']);
    const viv = await add({ first: 'viv', last: 'vuv', nic: 'V1', phone: 'v1v' });
    eq('no letter is trimmed', await one(`SELECT "FirstName" || "LastName" || "PhoneNumber" FROM "Customer" WHERE "CustomerID" = ${viv.customer_id}`), 'vivvuvv1v');
    eq('same phone', (await add({ nic: 'X1' }))[0], 'CUSTOMER_PHONE_EXISTS');
    eq('same email is only a warning', (await add({ nic: 'X2', phone: '2', email: 'CARA@example.com' })).email_in_use, true);
    for (const [name, over, column] of [['no first name', { first: ' ' }, 'FirstName'], ['no last name', { last: null }, 'LastName'], ['no phone', { phone: '' }, 'PhoneNumber'],
      ['no email', { email: null }, 'Email'], ['no street', { street: '' }, 'Street'], ['no town', { town: '' }, 'Town'], ['no NIC', { nic: ' ' }, 'NIC'],
      ['long first name', { first: 'x'.repeat(51) }, 'FirstName'], ['long phone', { phone: '1'.repeat(21) }, 'PhoneNumber'], ['long home number', { home: '1'.repeat(21) }, 'HomeNumber'],
      ['long post code', { post: '1'.repeat(11) }, 'PostCode'], ['long town', { town: 'x'.repeat(61) }, 'Town'], ['email without @', { email: 'a.b' }, 'Email'],
      ['email with two @', { email: 'a@b@c.d' }, 'Email'], ['email without a dot', { email: 'a@b' }, 'Email']]) {
      eq(`customer refused: ${name}`, await add({ nic: 'N9', phone: '9999', ...over }), ['INVALID_CUSTOMER', column]);
    }
    // Two people add the same person at the same moment: the check passes and the unique rule stops the second
    await db.exec(`CREATE FUNCTION test_race() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN IF NEW."Town" = 'nic' THEN NEW."NIC" := 'R0101'; END IF;
      IF NEW."Town" = 'phone' THEN NEW."PhoneNumber" := '57001111'; END IF; RETURN NEW; END $$;
      CREATE TRIGGER a_test_race BEFORE INSERT ON "Customer" FOR EACH ROW EXECUTE FUNCTION test_race()`);
    eq('race on the NIC', (await add({ nic: 'Q1', phone: 'Q1', town: 'nic' }))[0], 'CUSTOMER_NIC_EXISTS');
    eq('race on the phone', (await add({ nic: 'Q1', phone: 'Q1', town: 'phone' }))[0], 'CUSTOMER_PHONE_EXISTS');
    await db.exec('DROP TRIGGER a_test_race ON "Customer"');

    // Motorbike sales
    const s0 = await counts();
    eq('bike: unknown customer', await bikeSale('sara', 1, 100000, 9999), 'CUSTOMER_NOT_FOUND');
    eq('bike: no customer', await bikeSale('sara', 1, 100000, 'NULL'), 'CUSTOMER_NOT_FOUND');
    eq('bike: Sold', await bikeSale('sara', 2, 90000), 'BIKE_UNAVAILABLE');
    eq('bike: unknown', await bikeSale('sara', 999, 1), 'BIKE_UNAVAILABLE');
    eq('bike: held, waiting for staff', await bikeSale('sara', 3, 80000), 'BIKE_HELD');
    eq('bike: held, waiting for the deposit', await bikeSale('sara', 4, 70000), 'BIKE_HELD');
    eq('bike: no price', await bikeSale('sara', 6, 0), 'INVALID_PRICE');
    eq('bike: changed price', await bikeSale('sara', 1, 1), 'PRICE_CHANGED');
    eq('bike: missing price', await bikeSale('sara', 1, 'NULL'), 'PRICE_CHANGED');
    eq('bike: refusals change nothing', [await counts(), await one('SELECT "Status" FROM "New_MotorBike" WHERE "NB_ID" = 1')], [s0, 'Available']);
    const bs = await bikeSale('sara', 1, 100000);
    eq('bike sold: price, date, employee, type and creator', await row(`SELECT "TotalAmount" AS t, "SaleDate" = mu_today() AS today, "Employee_EmployeeID" AS e, "SaleType" AS k,
      "Customer_CustomerID" AS c, "New_MotorBike_NB_ID" AS b, "Created_By" AS by FROM "Sale" WHERE "SaleID" = ${bs}`),
    { t: '100000.00', today: true, e: 1, k: 'Motorcycle', c: 1, b: 1, by: MAIL('sara') });
    eq('bike sold: status and who changed it', await row('SELECT "Status" AS s, "Updated_By" AS by FROM "New_MotorBike" WHERE "NB_ID" = 1'), { s: 'Sold', by: MAIL('sara') });
    eq('the second sale of the same bike', await bikeSale('sam', 1, 100000), 'BIKE_UNAVAILABLE');
    await db.exec(`UPDATE "New_MotorBike" SET "Status" = 'Available' WHERE "NB_ID" = 1`);
    eq('a sale saved by the Admin Panel at the same moment', await bikeSale('sam', 1, 100000), 'BIKE_UNAVAILABLE');
    await db.exec(`UPDATE "New_MotorBike" SET "Status" = 'Sold' WHERE "NB_ID" = 1`);
    check('a bike whose application is too late can be sold', Number.isInteger(await bikeSale('sara', 5, 60000)));
    check('a bike whose deposit is too late can be sold', Number.isInteger(await bikeSale('sara', 7, 50000)));
    eq('sold bikes leave the list', (await as('sara', 'SELECT bike_id FROM sale_bikes')).rows, [{ bike_id: 8 }]);

    // Spare part sales
    const s1 = await counts();
    const refuse = async (name, items, code, detail) => {
      const r = await as('sara', partSql(items));
      eq(`parts: ${name}`, detail === undefined ? r.error : [r.error, r.detail], detail === undefined ? code : [code, detail]);
    };
    await refuse('nothing', null, 'INVALID_ITEMS');
    await refuse('no lines', [], 'INVALID_ITEMS');
    await refuse('not a list', { stock_id: 1 }, 'INVALID_ITEMS');
    await refuse('lines that are not lines', [1, 2], 'INVALID_ITEMS');
    await refuse('51 lines', Array.from({ length: 51 }, (_, i) => line(i + 1, 1, 1)), 'INVALID_ITEMS');
    await refuse('half a part', [line(1, 1.5, 250.5)], 'INVALID_ITEMS');
    await refuse('text as quantity', [line(1, 'x', 250.5)], 'INVALID_ITEMS');
    await refuse('a huge quantity', [line(1, 99999999999, 250.5)], 'INVALID_ITEMS');
    await refuse('quantity 0', [line(1, 0, 250.5)], 'INVALID_QUANTITY', 'The quantity of Brake Pad (Honda) [M] must be a whole number of at least 1.');
    await refuse('quantity below 0', [line(1, -1, 250.5)], 'INVALID_QUANTITY');
    await refuse('no quantity', [line(1, null, 250.5)], 'INVALID_QUANTITY');
    await refuse('more than the stock', [line(1, 11, 250.5)], 'INSUFFICIENT_STOCK', 'Only 10 of Brake Pad (Honda) [M] in stock (requested 11).');
    await refuse('second line above the stock', [line(1, 1, 250.5), line(2, 4, 100)], 'INSUFFICIENT_STOCK');
    await refuse('changed price', [line(1, 1, 1)], 'PRICE_CHANGED', 'The price of Brake Pad (Honda) [M] is Rs. 250.50.');
    await refuse('missing price', [{ stock_id: 1, quantity: 1 }], 'PRICE_CHANGED');
    await refuse('part without a price', [line(4, 1, 0)], 'INVALID_PRICE', 'Brake Pad (Honda) [S] has no price.');
    await refuse('unknown part', [line(99, 1, 1)], 'ITEM_NOT_FOUND');
    await refuse('no part', [line(null, 1, 1)], 'ITEM_NOT_FOUND');
    await refuse('the same part twice', [line(1, 1, 250.5), line(1, 2, 250.5)], 'DUPLICATE_ITEM');
    eq('parts: unknown customer', await partSale('sara', [line(1, 1, 250.5)], 9999), 'CUSTOMER_NOT_FOUND');
    eq('parts: refusals change nothing', await counts(), s1);

    const extra = { ...line(1, 2, 250.5), price: 1, employee_id: 2, total: 1, warranty_months: 99 };
    const ps = await partSale('sara', [extra, line(2, 3, 100)]);
    eq('parts sale: total, employee and type; other values in the request are ignored', await row(`SELECT "TotalAmount" AS t, "Employee_EmployeeID" AS e, "SaleType" AS k, "StockDeducted" AS d,
      "SaleDate" = mu_today() AS today FROM "Sale" WHERE "SaleID" = ${ps}`), { t: '801.00', e: 1, k: 'Spare Part', d: false, today: true });
    eq('parts sale: lines', (await as('sara', `SELECT description, quantity, unit_price, line_total, warranty_months FROM my_sale_items WHERE sale_id = ${ps} ORDER BY item_id`)).rows,
      [{ description: 'Brake Pad (Honda) [M]', quantity: 2, unit_price: '250.50', line_total: '501.00', warranty_months: 6 },
        { description: 'Oil Filter (Honda)', quantity: 3, unit_price: '100.00', line_total: '300.00', warranty_months: 120 }]);
    eq('saving a sale does not take stock', (await counts()).stock, s1.stock);
    eq('the same sale sent twice', await partSale('sara', [line(2, 3, 100), line(1, 2, 250.5)]), 'DUPLICATE_SALE');
    check('same total, other lines: accepted', Number.isInteger(await partSale('sara', [line(1, 2, 250.5), line(2, 2, 100)])));
    check('same lines, other customer: accepted', Number.isInteger(await partSale('sara', [line(1, 2, 250.5), line(2, 3, 100)], 2)));
    check('same lines, other employee: accepted', Number.isInteger(await partSale('sam', [line(1, 2, 250.5), line(2, 3, 100)])));
    await db.exec(`ALTER TABLE "Sale" DISABLE TRIGGER audit_sale; UPDATE "Sale" SET "Date_Created" = now() - interval '61 seconds'; ALTER TABLE "Sale" ENABLE TRIGGER audit_sale`);
    const again = await partSale('sara', [line(1, 2, 250.5), line(2, 3, 100)]);
    check('the same sale more than a minute later: accepted', Number.isInteger(again));

    // Payments
    const p0 = await counts();
    eq('pay: no method', await pay('sara', bs, 'Deposit', 10, 100000, null), 'INVALID_METHOD');
    for (const m of ['Online', 'Bank Transfer', 'cash']) eq(`pay: method ${m}`, await pay('sara', bs, 'Deposit', 10, 100000, m), 'INVALID_METHOD');
    eq('pay: unknown type', [await pay('sara', bs, 'Gift', 10, 100000), await pay('sara', bs, null, 10, 100000)], ['INVALID_PAYMENT_TYPE', 'INVALID_PAYMENT_TYPE']);
    for (const a of ['NULL', 0, -5, 10.005, `'NaN'`]) eq(`pay: amount ${a}`, await pay('sara', bs, 'Deposit', a, 100000), 'INVALID_AMOUNT');
    eq(`pay: a colleague's sale`, await pay('sam', bs, 'Deposit', 10, 100000), 'SALE_NOT_FOUND');
    eq('pay: unknown sale', await pay('sara', 9999, 'Deposit', 10, 100000), 'SALE_NOT_FOUND');
    eq('pay: instalment before a deposit', await pay('sara', bs, 'Instalment', 10, 100000), 'DEPOSIT_REQUIRED');
    eq('pay: full payment below the balance', await pay('sara', bs, 'Full Payment', 99999, 100000), 'FULL_PAYMENT_AMOUNT');
    eq('pay: full payment above the balance', await pay('sara', bs, 'Full Payment', 100001, 100000), 'FULL_PAYMENT_AMOUNT');
    eq('pay: a deposit of the whole price', await pay('sara', bs, 'Deposit', 100000, 100000), 'DEPOSIT_TOO_HIGH');
    eq('pay: stale balance', [await pay('sara', bs, 'Deposit', 10, 5), await pay('sara', bs, 'Deposit', 10, 'NULL')], ['BALANCE_CHANGED', 'BALANCE_CHANGED']);
    eq('pay: refusals change nothing', await counts(), p0);

    const state = (id) => as('sara', `SELECT paid::float AS paid, balance::float AS balance, payment_status AS status FROM my_sales WHERE sale_id = ${id}`).then((r) => r.rows[0]);
    eq('state: Unpaid', await state(bs), { paid: 0, balance: 100000, status: 'Unpaid' });
    eq('pay: deposit', await pay('sara', bs, 'Deposit', 10000, 100000, 'Card'), 90000);
    eq('payment saved', await row(`SELECT "PaymentDate" = mu_today() AS today, "AmountPaid" AS a, "PaymentMethod" AS m, "PaymentType" AS t, "Created_By" AS by FROM "Payment" WHERE "Sale_SaleID" = ${bs}`),
      { today: true, a: '10000.00', m: 'Card', t: 'Deposit', by: MAIL('sara') });
    eq('state: Part paid', await state(bs), { paid: 10000, balance: 90000, status: 'Part paid' });
    eq('the same deposit sent twice', await pay('sara', bs, 'Deposit', 10000, 100000, 'Card'), 'BALANCE_CHANGED');
    eq('a second deposit', await pay('sara', bs, 'Deposit', 10000, 90000), 'DEPOSIT_NOT_FIRST');
    eq('pay: instalment', await pay('sara', bs, 'Instalment', 20000, 90000), 70000);
    eq('the same instalment sent twice', await pay('sara', bs, 'Instalment', 20000, 90000), 'BALANCE_CHANGED');
    eq('pay: more than the balance', await pay('sara', bs, 'Instalment', 70000.01, 70000), 'EXCEEDS_BALANCE');
    eq('pay: the last instalment', await pay('sara', bs, 'Instalment', 70000, 70000), 0);
    eq('state: Paid', await state(bs), { paid: 100000, balance: 0, status: 'Paid' });
    eq('pay: already paid', await pay('sara', bs, 'Full Payment', 1, 0), 'ALREADY_PAID');
    eq('a motorbike sale takes no parts', (await counts()).stock, p0.stock);

    // Stock: once, at the first payment, and refused when short
    eq('parts: first payment', [await pay('sara', ps, 'Deposit', 1, 801), (await counts()).stock], [800, p0.stock - 5]);
    eq('parts: stock taken', await one(`SELECT "StockDeducted" FROM "Sale" WHERE "SaleID" = ${ps}`), true);
    eq('parts: later payment takes no more', [await pay('sara', ps, 'Full Payment', 800, 800), (await counts()).stock], [0, p0.stock - 5]);
    const s2 = await counts();
    check('parts: the stock is gone at the first payment', /^Payment not recorded: only 0 of Oil Filter/.test(await pay('sara', again, 'Full Payment', 801, 801)));
    eq('parts: nothing saved then', await counts(), s2);

    // An online reservation deposit counts as the deposit
    await db.exec(`INSERT INTO "Sale" ("SaleDate", "TotalAmount", "Customer_CustomerID", "New_MotorBike_NB_ID", "Employee_EmployeeID") VALUES (now(), 90000, 1, 2, 1);
      INSERT INTO "Payment" ("PaymentDate", "AmountPaid", "PaymentMethod", "PaymentType", "Sale_SaleID", "StripePaymentIntentID")
      SELECT now(), 9000, 'Online', 'Full Payment', "SaleID", 'pi_1' FROM "Sale" WHERE "New_MotorBike_NB_ID" = 2`);
    const rs = await one('SELECT "SaleID" FROM "Sale" WHERE "New_MotorBike_NB_ID" = 2');
    eq('an online deposit allows an instalment', await pay('sara', rs, 'Instalment', 1000, 81000), 80000);

    // Own sales only
    const mine = (await as('sara', 'SELECT sale_id FROM my_sales ORDER BY 1')).rows.map((r) => r.sale_id);
    eq('own sales only', mine, (await db.query('SELECT "SaleID" AS id FROM "Sale" WHERE "Employee_EmployeeID" = 1 ORDER BY 1')).rows.map((r) => r.id));
    eq(`a colleague's sale, lines and payments are hidden`, await Promise.all([0, 1, 2].map((i) => i)).then(async () => {
      const out = [];
      for (const v of ['my_sales', 'my_sale_items', 'my_sale_payments']) out.push((await as('sara', `SELECT * FROM ${v} WHERE sale_id = ${samSale}`)).rows.length);
      return out;
    }), [0, 0, 0]);
    eq('a bike sale in the list', (await as('sara', `SELECT sale_type, customer_name, description, vin, total FROM my_sales WHERE sale_id = ${bs}`)).rows[0],
      { sale_type: 'Motorcycle', customer_name: 'Asha Ramgoolam', description: 'Honda CB125 (2026), Red', vin: 'VIN-A', total: '100000.00' });
    eq('a parts sale in the list', (await as('sara', `SELECT sale_type, description, vin FROM my_sales WHERE sale_id = ${ps}`)).rows[0],
      { sale_type: 'Spare Part', description: 'Brake Pad (Honda) [M] x2, Oil Filter (Honda) x3', vin: null });
    eq('payments in the list', (await as('sara', `SELECT amount::float AS a, payment_method AS m, payment_type AS t FROM my_sale_payments WHERE sale_id = ${bs} ORDER BY payment_id`)).rows,
      [{ a: 10000, m: 'Card', t: 'Deposit' }, { a: 20000, m: 'Cash', t: 'Instalment' }, { a: 70000, m: 'Cash', t: 'Instalment' }]);

    // Clocked out again, and the Admin Panel function
    await val('sara', 'SELECT clock_out()');
    eq('clocked out: no payment', await pay('sara', again, 'Deposit', 1, 801), 'NOT_CLOCKED_IN');
    eq('clocked out: no list', (await as('sara', 'SELECT * FROM my_sales')).rows, []);
    check('staff still sell parts in the Admin Panel', Number.isInteger(await val('staff', `SELECT record_spare_part_sale(1, 1, now()::date, '[{"stock_id": 1, "quantity": 1, "warranty_months": 0, "expected_price": 250.5}]')`)));

    // The locks (two requests at the same moment cannot be run here)
    const source = async (f) => (await one(`SELECT prosrc FROM pg_proc WHERE proname = '${f}'`));
    check('lock: the motorbike row', /"NB_ID" = p_bike_id FOR NO KEY UPDATE/.test(await source('create_my_bike_sale')));
    check('lock: the sale row', /"Employee_EmployeeID" = v_employee FOR UPDATE/.test(await source('record_my_sale_payment')));
    check('lock: one parts sale at a time per employee', /pg_advisory_xact_lock/.test(await source('create_my_parts_sale')));

    // The self test in part C, then the rollback
    await db.exec('UPDATE "Stock" SET "QOH" = 3 WHERE "Stock_ID" = 2');
    const before = await counts();
    const self = await db.exec(SELF_TEST).then(() => 'no error', (e) => e.message);
    eq('part C4: seven ok lines, none wrong', [(self.match(/\nok:/g) ?? []).length, /WRONG|skipped|SKIPPED/.test(self)], [7, false]);
    if (verbose) console.log(self);
    eq('part C4 leaves nothing behind', await counts(), before);
    await db.exec(`SET request.jwt.claims = ''`);
    await db.exec(ROLLBACK);
    eq('rollback removes every new object', await one(`SELECT (SELECT count(*) FROM pg_proc WHERE proname IN ('is_sales_employee', 'can_sell_now', 'sales_employee_on_shift',
      'search_sale_customers', 'add_sale_customer', 'create_my_bike_sale', 'create_my_parts_sale', 'record_my_sale_payment'))::int
      + (SELECT count(*) FROM pg_views WHERE viewname IN ('${VIEWS.join("', '")}'))::int`), 0);
    eq('rollback keeps the sales', await counts(), before);
  } catch (e) {
    check(`stopped early: ${e.message}`, false);
  } finally {
    await db.close();
  }
  return { failed, count };
}

const MUTATIONS = {
  'audit columns not widened': ['      AND character_maximum_length < 100', '      AND character_maximum_length < 0'],
  'every employee is sales staff': [`\n          AND LOWER(BTRIM(r."Role_Name")) = 'sales')`, ')'],
  'role name must match capitals': [`LOWER(BTRIM(r."Role_Name")) = 'sales'`, `r."Role_Name" = 'Sales'`],
  'a closed shift is enough': [`\n          AND a."ClockOut" IS NULL);`, ');'],
  'anybody on shift is enough': [`a."Employee_EmployeeID" = public.current_employee_id()\n          AND `, ''],
  'employee check removed': [`    IF v_employee IS NULL THEN RAISE EXCEPTION 'NOT_EMPLOYEE'; END IF;\n`, ''],
  'role check removed': [`    IF NOT public.is_sales_employee() THEN RAISE EXCEPTION 'NOT_SALES_STAFF'; END IF;\n`, ''],
  'shift check removed': [`    IF NOT public.can_sell_now() THEN RAISE EXCEPTION 'NOT_CLOCKED_IN'; END IF;\n`, ''],
  'sold bikes listed': [`nb."Status" = 'Available'\n  AND nb."Price"`, `nb."Price"`],
  'bikes without a price listed': [`\n  AND nb."Price" > 0`, ''],
  'held bikes listed': [`\n  AND NOT EXISTS (SELECT 1 FROM public.reservation_holds h WHERE h.bike_id = nb."NB_ID")`, ''],
  'bike list open': [`WHERE h.bike_id = nb."NB_ID")\n  AND (SELECT public.can_sell_now());`, `WHERE h.bike_id = nb."NB_ID");`],
  'parts out of stock listed': [`WHERE s."QOH" > 0\n  AND`, 'WHERE'],
  'parts without a price listed': [`  AND s."S_Price" > 0\n`, ''],
  'part list open': [`  AND s."S_Price" > 0\n  AND (SELECT public.can_sell_now());`, `  AND s."S_Price" > 0;`],
  'sales of everybody listed': [`WHERE s."Employee_EmployeeID" = public.current_employee_id()\n  AND (SELECT`, 'WHERE (SELECT'],
  'sales listed when clocked out': [`WHERE s."Employee_EmployeeID" = public.current_employee_id()\n  AND (SELECT public.can_sell_now());`, `WHERE s."Employee_EmployeeID" = public.current_employee_id();`],
  'part paid shown as unpaid': [`WHEN p.paid > 0                THEN 'Part paid'`, `WHEN p.paid < 0                THEN 'Part paid'`],
  'paid needs more than the total': [`WHEN p.paid >= s."TotalAmount"`, `WHEN p.paid > s."TotalAmount"`],
  'lines of everybody': [`\nWHERE i."Sale_SaleID" IN (SELECT sale_id FROM public.my_sales);`, ';'],
  'payments of everybody': [`\nWHERE x."Sale_SaleID" IN (SELECT sale_id FROM public.my_sales);`, ';'],
  'search open': [`    PERFORM public.sales_employee_on_shift();\n    IF LENGTH(v_search)`, '    IF LENGTH(v_search)'],
  'search with one character': ['IF LENGTH(v_search) < 2', 'IF LENGTH(v_search) < 1'],
  'search keeps the comma': [`',()%*"\\', '')`, `'', '')`],
  'customer name not trimmed of tabs': [`    p_first_name := BTRIM(p_first_name, E' \\t\\n\\r\\f\\x0B');\n`, '    p_first_name := BTRIM(p_first_name);\n'],
  'NIC not trimmed of tabs': [`    p_nic := BTRIM(p_nic, E' \\t\\n\\r\\f\\x0B');\n`, '    p_nic := BTRIM(p_nic);\n'],
  'search without a limit': ['\n    LIMIT 20;', ';'],
  'customer form open': [`    PERFORM public.sales_employee_on_shift();\n\n    -- Spaces`, '    -- Spaces'],
  'required fields not checked': [`(f.required AND COALESCE(f.value, '') = '')`, '(false)'],
  'lengths not checked': ['       OR LENGTH(f.value) > f.max_length\n', ''],
  'email not checked': [`       OR (f.name = 'Email' AND f.value !~ '^[^@]+@[^@]*\\.[^@]*$')\n`, ''],
  'customer race gives the wrong field': [`    IF v_constraint ILIKE '%phone%' THEN RAISE EXCEPTION 'CUSTOMER_PHONE_EXISTS'; END IF;\n`, ''],
  'bike customer not checked': [`"CustomerID" = p_customer_id) THEN\n        RAISE EXCEPTION 'CUSTOMER_NOT_FOUND';\n    END IF;\n\n    -- Two sales`, `"CustomerID" = p_customer_id) THEN\n        NULL;\n    END IF;\n\n    -- Two sales`],
  'bike row not locked': ['"NB_ID" = p_bike_id FOR NO KEY UPDATE;', '"NB_ID" = p_bike_id;'],
  'any status can be sold': [`    IF v_status IS DISTINCT FROM 'Available' THEN RAISE EXCEPTION 'BIKE_UNAVAILABLE'; END IF;\n`, ''],
  'held bikes can be sold': [`        RAISE EXCEPTION 'BIKE_HELD';`, '        NULL;'],
  'bike without a price can be sold': [`    IF v_price <= 0 THEN RAISE EXCEPTION 'INVALID_PRICE'; END IF;\n`, ''],
  'bike price not compared': [`    IF p_shown_price IS DISTINCT FROM v_price THEN RAISE EXCEPTION 'PRICE_CHANGED'; END IF;\n`, ''],
  'missing bike price accepted': ['p_shown_price IS DISTINCT FROM v_price', 'p_shown_price <> v_price'],
  'bike price from the request': [`(public.mu_today(), v_price, p_customer_id, p_bike_id`, `(public.mu_today(), p_shown_price + 1, p_customer_id, p_bike_id`],
  'bike stays Available': [`    UPDATE public."New_MotorBike" SET "Status" = 'Sold' WHERE "NB_ID" = p_bike_id;\n`, ''],
  'no employee on a bike sale': [`p_bike_id, v_employee, 'Motorcycle')`, `p_bike_id, NULL, 'Motorcycle')`],
  'parts: number of lines not checked': ['NOT BETWEEN 1 AND 50', 'NOT BETWEEN 1 AND 60'],
  'parts: same part twice accepted': [`        RAISE EXCEPTION 'DUPLICATE_ITEM';`, '        NULL;'],
  'parts: unknown part': [`        IF NOT v_line.found THEN RAISE EXCEPTION 'ITEM_NOT_FOUND'; END IF;\n`, ''],
  'parts: quantity 0 accepted': ['v_line.quantity < 1 THEN', 'v_line.quantity < 0 THEN'],
  'parts: no quantity accepted': ['v_line.quantity IS NULL OR ', ''],
  'parts: price 0 accepted': ['IF v_line.price <= 0 THEN', 'IF v_line.price < 0 THEN'],
  'parts: price not compared': ['v_line.shown_price IS DISTINCT FROM v_line.price', 'false'],
  'parts: missing price accepted': ['v_line.shown_price IS DISTINCT FROM v_line.price', 'v_line.shown_price <> v_line.price'],
  'parts: stock not checked': ['v_line.quantity > v_line.in_stock', 'false'],
  'parts: one above the stock accepted': ['v_line.quantity > v_line.in_stock', 'v_line.quantity > v_line.in_stock + 1'],
  'parts: warranty not limited': [`'warranty', LEAST(GREATEST(s."Warranty", 0), 120)`, `'warranty', s."Warranty"`],
  'parts: double click accepted': [`        RAISE EXCEPTION 'DUPLICATE_SALE';`, '        NULL;'],
  'parts: double click ignores the customer': [`AND s."Customer_CustomerID" = p_customer_id\n`, '\n'],
  'parts: double click ignores the time': [`          AND s."Date_Created" > now() - INTERVAL '1 minute'\n`, ''],
  'parts: double click lock removed': [`    PERFORM pg_advisory_xact_lock(HASHTEXT('parts_sale_' || v_employee::text));\n`, ''],
  'parts: no employee': [`NULL, v_employee, 'Spare Part')`, `NULL, NULL, 'Spare Part')`],
  'pay: other methods accepted': [`NOT IN ('Cash', 'Card')`, `NOT IN ('Cash', 'Card', 'Online', 'Bank Transfer', 'cash')`],
  'pay: no method accepted': ['p_method IS NULL OR ', ''],
  'pay: no type accepted': ['p_type IS NULL OR ', ''],
  'pay: amount 0 accepted': ['OR p_amount <= 0 ', 'OR p_amount < 0 '],
  'pay: NaN accepted': [`OR p_amount = 'NaN'::numeric `, ''],
  'pay: fractions of a cent accepted': [' OR p_amount <> ROUND(p_amount, 2)', ''],
  'pay: sales of colleagues': [` AND "Employee_EmployeeID" = v_employee FOR UPDATE;`, ' FOR UPDATE;'],
  'pay: sale row not locked': [`"Employee_EmployeeID" = v_employee FOR UPDATE;`, `"Employee_EmployeeID" = v_employee;`],
  'pay: unknown sale': [`    IF NOT FOUND THEN RAISE EXCEPTION 'SALE_NOT_FOUND'; END IF;\n`, ''],
  'pay: online deposit not counted': [` OR "StripePaymentIntentID" IS NOT NULL`, ''],
  'pay: paid sale accepted': [`    IF v_balance <= 0 THEN RAISE EXCEPTION 'ALREADY_PAID'; END IF;\n`, ''],
  'pay: form sent twice accepted': [`    IF p_shown_balance IS DISTINCT FROM v_balance THEN RAISE EXCEPTION 'BALANCE_CHANGED'; END IF;\n`, ''],
  'pay: missing balance accepted': ['p_shown_balance IS DISTINCT FROM v_balance', 'p_shown_balance <> v_balance'],
  'pay: full payment of any amount': [`p_type = 'Full Payment' AND p_amount <> v_balance`, 'false'],
  'pay: second deposit': [`p_type = 'Deposit' AND v_count > 0`, 'false'],
  'pay: deposit of the whole price': [`p_type = 'Deposit' AND p_amount >= v_total`, `p_type = 'Deposit' AND p_amount > v_total`],
  'pay: instalment first': [`p_type = 'Instalment' AND NOT v_deposit`, 'false'],
  'pay: overpayment': [`    IF p_amount > v_balance THEN RAISE EXCEPTION 'EXCEEDS_BALANCE'; END IF;\n`, ''],
  'internal check callable': ['REVOKE ALL ON FUNCTION public.sales_employee_on_shift() FROM PUBLIC, anon, authenticated, service_role;', ''],
  'functions open to visitors': [` FROM PUBLIC, anon, service_role';`, ` FROM service_role';`],
  'views open to visitors': ['    FROM PUBLIC, anon, authenticated, service_role;\nGRANT SELECT ON public.sale_bikes', '    FROM service_role;\nGRANT SELECT ON public.sale_bikes'],
};

const base = await PGlite.create();
await base.exec(BASE);
await base.exec(SEED);

if (!process.argv.includes('--mutate')) {
  const { failed, count } = await run(base, CHANGE, true);
  console.log(`\nRan ${count} SQL checks, ${failed.length} failed`);
  process.exit(failed.length ? 1 : 0);
}
const [part, parts] = (process.argv[process.argv.indexOf('--mutate') + 1] ?? '1/1').split('/').map(Number);
let survived = 0;
let done = 0;
for (const [name, [from, to]] of Object.entries(MUTATIONS).filter((_, i) => i % parts === part - 1)) {
  if (CHANGE.split(from).length !== 2) throw new Error(`mutation text not found once: ${name}`);
  const { failed } = await run(base, CHANGE.replace(from, () => to), false);
  done += 1;
  if (!failed.length) survived += 1;
  console.log(`${name}: ${failed.length} failing -> ${failed.slice(0, 3).join('; ') || 'NONE (mutation survived!)'}`);
}
console.log(`\n${done} SQL mutations, ${survived} survived`);
process.exit(survived ? 1 : 0);
