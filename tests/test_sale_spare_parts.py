"""
Sale spare-part tests (Sales Spare Parts, Stage 4): the Sale Type radios, GET /sales/parts,
the spare-part lines on Record Sale, items_json validation, the record_spare_part_sale call,
error handling (message only, rows kept, price refresh, no retry), the one-time form token,
the bike option labels and the em dashes removed from the sale form and the page title.
Fake Supabase + Flask test client.

record_spare_part_sale itself is verified by the SQL verification block (Section 4 of
database_codes/Sales_SpareParts.sql). Here it is replaced by db.rpc_handlers.

Run from the repo root:  venv/Scripts/python -W ignore tests/test_sale_spare_parts.py
"""
import html
import json
import os
import re
import unittest
from unittest import mock

import fake_supabase
from harness import APP, REPO, Base, url  # noqa: F401
from postgrest.exceptions import APIError
from test_fix1 import TODAY, base_tables

import app.modules.sale.routes as sale  # noqa: E402
from app.auth.decorators import ADMIN_SESSION_KEYS  # noqa: E402

PARTS = 'Spare Part'
AUDIT_FIELDS = ('Date_Created', 'Created_By', 'Date_Updated', 'Updated_By')
ITEM_KEYS = {'stock_id', 'quantity', 'warranty_months', 'expected_price'}
PART_KEYS = {'stock_id', 'label', 'part_name', 'brand', 'size', 'price', 'warranty', 'qoh'}
RECORDED = ('Sale {sale} recorded. Record the first payment below. '
            'Stock is deducted when the payment is saved.')


def tables():
    t = base_tables()
    t['Brand'] = [{'Brand_ID': 1, 'Brand_Name': 'Honda'}, {'Brand_ID': 2, 'Brand_Name': 'Bosch'},
                  {'Brand_ID': 3, 'Brand_Name': 'NGK'}]
    t['Category'] = [{'CAT_ID': 1, 'CAT_desc': 'Engine'}, {'CAT_ID': 2, 'CAT_desc': 'Brakes'},
                     {'CAT_ID': 3, 'CAT_desc': 'Lights'}]
    t['Spare_Parts'] = [
        {'SP_id': 101, 'SP_name': 'Spark Plug', 'Category_CAT_ID': 1, 'Model_Model_No': 1},
        {'SP_id': 102, 'SP_name': 'Air Filter', 'Category_CAT_ID': 1, 'Model_Model_No': 1},
        {'SP_id': 103, 'SP_name': 'Brake Pad', 'Category_CAT_ID': 2, 'Model_Model_No': 1},
        {'SP_id': 104, 'SP_name': 'Oil Filter', 'Category_CAT_ID': 1, 'Model_Model_No': 1},
        {'SP_id': 105, 'SP_name': 'Headlight Bulb', 'Category_CAT_ID': 3, 'Model_Model_No': 1},
    ]
    t['Stock'] = [
        {'Stock_ID': 501, 'Spare_Parts_SP_id': 101, 'Brand_Brand_ID': 3, 'Size': 'M10', 'QOH': 5,
         'S_Price': 150.0, 'Warranty': 6},
        {'Stock_ID': 502, 'Spare_Parts_SP_id': 101, 'Brand_Brand_ID': 2, 'Size': None, 'QOH': 2,
         'S_Price': 175.5, 'Warranty': 12},
        {'Stock_ID': 503, 'Spare_Parts_SP_id': 102, 'Brand_Brand_ID': 1, 'Size': '', 'QOH': 1,
         'S_Price': 400.0, 'Warranty': 0},
        {'Stock_ID': 504, 'Spare_Parts_SP_id': 103, 'Brand_Brand_ID': 2, 'Size': 'Front', 'QOH': 10,
         'S_Price': 800.0, 'Warranty': 200},
        {'Stock_ID': 505, 'Spare_Parts_SP_id': 105, 'Brand_Brand_ID': 1, 'Size': 'H4', 'QOH': 0,
         'S_Price': 50.0, 'Warranty': 3},
    ]
    t['Sale_Item'] = []
    return t


def line(stock_id=501, quantity=2, warranty=6, price=150.0, category=1, **over):
    data = {'category_id': category, 'stock_id': stock_id, 'quantity': quantity,
            'warranty_months': warranty, 'expected_price': price, 'label': 'Spark Plug (NGK) [M10]'}
    data.update(over)
    return data


def api_error(message, code='P0001'):
    return APIError({'message': message, 'code': code, 'hint': None, 'details': None})


def record_handler(db, params):
    """Stand-in for record_spare_part_sale: saves the sale and its lines, never the stock."""
    sale_id = max((s['SaleID'] for s in db.tables['Sale']), default=0) + 1
    prices = {s['Stock_ID']: s['S_Price'] for s in db.tables['Stock']}
    total = sum(prices[i['stock_id']] * i['quantity'] for i in params['p_items'])
    db.tables['Sale'].append({'SaleID': sale_id, 'SaleDate': params['p_sale_date'], 'TotalAmount': total,
                              'Customer_CustomerID': params['p_customer_id'], 'New_MotorBike_NB_ID': None,
                              'Employee_EmployeeID': params['p_employee_id'], 'SaleType': PARTS,
                              'StockDeducted': False})
    for i in params['p_items']:
        db.tables['Sale_Item'].append({'Sale_SaleID': sale_id, 'Stock_Stock_ID': i['stock_id'],
                                       'Quantity': i['quantity'], 'UnitPrice': prices[i['stock_id']],
                                       'Warranty_Months': i['warranty_months']})
    return sale_id


class PartsBase(Base):
    tables = staticmethod(tables)

    def setUp(self):
        super().setUp()
        self.db.rpc_handlers['record_spare_part_sale'] = record_handler

    def token(self):
        """Open Record Sale (as the browser does) and return the one-time token it issued."""
        self.get(url('sale.create'))
        with self.client.session_transaction() as s:
            return s.get('sale_form_token')

    def parts_form(self, lines=None, token=None, **over):
        data = {'SaleType': PARTS, 'form_token': self.token() if token is None else token,
                'Customer_CustomerID': '1', 'Employee_EmployeeID': '1', 'SaleDate': TODAY,
                'items_json': json.dumps([line()] if lines is None else lines)}
        data.update(over)
        return data

    def post_parts(self, lines=None, **over):
        return self.post(url('sale.create'), self.parts_form(lines, **over))

    def rpc_calls(self):
        return [p for name, p in self.db.rpc_calls if name == 'record_spare_part_sale']

    def parts(self, category):
        r = self.client.get(url('sale.parts_for_category', category_id=category))
        return r, r.get_json()

    def selects(self, table=None):
        return [e for e in self.db.log if len(e) == 3 and e[1] == 'select' and (table is None or e[0] == table)]

    def items_value(self, response):
        """The lines in the hidden items_json field (read from the raw, still escaped HTML)."""
        raw = response.get_data(as_text=True)
        m = re.search(r'name="items_json" id="items_json" value="([^"]*)"', raw)
        self.assertIsNotNone(m, 'items_json field missing')
        return json.loads(html.unescape(m.group(1)))


# --------------------------------------------------------------------------- the form
class SaleTypeForm(PartsBase):
    def test_type_radios_none_checked(self):
        _, page = self.get(url('sale.create'))
        radios = re.findall(r'<input[^>]*name="SaleType"[^>]*>', page)
        self.assertEqual(len(radios), 2)
        self.assertIn('value="Motorcycle"', radios[0])
        self.assertIn('value="Spare Part"', radios[1])
        for radio in radios:
            self.assertNotIn('checked', radio)
        self.assertIn('Sale Type', page)

    def test_sections_hidden_until_a_type_is_chosen(self):
        _, page = self.get(url('sale.create'))
        sections = re.findall(r'<div[^>]*data-sale-section="([^"]+)"[^>]*>', page)
        self.assertIn('Motorcycle', sections)
        self.assertIn(PARTS, sections)
        for tag in re.findall(r'<div[^>]*data-sale-section="[^"]+"[^>]*>', page):
            self.assertIn('hidden', tag)

    def test_categories_loaded_once_with_the_form(self):
        _, page = self.get(url('sale.create'))
        self.assertEqual(len(self.selects('Category')), 1)
        self.assertEqual(self.selects('Spare_Parts'), [])
        self.assertEqual(self.selects('Stock'), [])
        m = re.search(r'<script type="application/json" id="parts-categories">(.*?)</script>', page, re.S)
        cats = json.loads(m.group(1))
        self.assertEqual(cats, [{'id': 2, 'name': 'Brakes'}, {'id': 1, 'name': 'Engine'},
                                {'id': 3, 'name': 'Lights'}])

    def test_category_failure_still_renders(self):
        self.db.fail_tables.add('Category')
        r, page = self.get(url('sale.create'))
        self.assertEqual(r.status_code, 200)
        self.assertIn(sale.CATEGORIES_FAILED_MSG, page)
        self.assertIn('No spare-part categories were found.', page)

    def test_form_token_issued(self):
        _, page = self.get(url('sale.create'))
        with self.client.session_transaction() as s:
            token = s.get('sale_form_token')
        self.assertTrue(token)
        self.assertIn(f'name="form_token" value="{token}"', page)
        self.assertIn('sale_form_token', ADMIN_SESSION_KEYS)

    def test_parts_block_markup(self):
        _, page = self.get(url('sale.create'))
        form = page.split('id="saleForm"')[1].split('</form>')[0]
        self.assertIn('id="sale-parts-rows"', form)
        self.assertIn('name="items_json" id="items_json" value="[]"', form)
        self.assertIn('data-parts-url="/sales/parts"', form)
        self.assertIn('id="saleSubmit"', form)

    def test_edit_stays_motorcycle_only(self):
        _, page = self.get(url('sale.edit', sale_id=1))
        self.assertNotIn('name="SaleType"', page)
        self.assertNotIn('id="sale-parts"', page)
        self.assertNotIn('name="form_token"', page)
        for tag in re.findall(r'<div[^>]*data-sale-section="Motorcycle"[^>]*>', page):
            self.assertNotIn('hidden', tag)
        self.assertEqual(self.selects('Category'), [])

    def test_bike_options_show_price_and_vin(self):
        self.db.tables['New_MotorBike'].append({'NB_ID': 13, 'Model_Model_No': 2, 'Year': 2025, 'Status': 'Available',
                                                'VIN': None, 'Price': None, 'Color_Color': None})
        _, page = self.get(url('sale.create'))
        sel = page.split('id="New_MotorBike_NB_ID"')[1].split('</select>')[0]
        self.assertIn('12 - Honda CB Shine (2026), Black - Rs. 1,200.00 - VIN VIN-12', sel)
        self.assertIn('13 - Honda Wave 110 (2025) - price not set - VIN not recorded', sel)
        self.assertIn('- Select an Available Motorbike -', sel)
        # The fake returns every column, so the select list itself is checked.
        self.assertIn(('New_MotorBike', 'select', 'NB_ID, Year, Model_Model_No, Status, Price, Color_Color, VIN'),
                      self.db.log)

    def test_price_autofill_unchanged(self):
        _, page = self.get(url('sale.create'))
        m = re.search(r"id=\"bike-prices-data\" value='([^']*)'", page)
        self.assertEqual(json.loads(m.group(1)), {'12': 1200.0})
        self.assertIn('amountField.value = Number(bikePrices[selectedId]).toFixed(2);', page)

    def test_no_em_dash_on_the_form_or_title(self):
        _, page = self.get(url('sale.create'))
        self.assertNotIn('\u2014', page)
        self.assertIn('<title>Record Sale - Motorbike Admin</title>', page)
        _, page = self.get(url('sale.edit', sale_id=1))
        self.assertNotIn('\u2014', page)
        with open(os.path.join(REPO, 'app', 'templates', 'layout', 'base.html'), encoding='utf-8') as f:
            self.assertNotIn('\u2014', f.read())


# --------------------------------------------------------------------------- GET /sales/parts
class PartsEndpoint(PartsBase):
    def test_parts_of_a_category(self):
        r, data = self.parts(1)
        self.assertEqual(r.status_code, 200)
        self.assertEqual([p['stock_id'] for p in data], [503, 502, 501])
        for p in data:
            self.assertEqual(set(p), PART_KEYS)
        self.assertEqual(data[2], {'stock_id': 501, 'label': 'Spark Plug (NGK) [M10]', 'part_name': 'Spark Plug',
                                   'brand': 'NGK', 'size': 'M10', 'price': 150.0, 'warranty': 6, 'qoh': 5})
        self.assertEqual(data[1]['label'], 'Spark Plug (Bosch)')
        self.assertEqual(data[1]['size'], '')
        self.assertEqual(data[0]['label'], 'Air Filter (Honda)')

    def test_at_most_three_queries(self):
        self.parts(1)
        self.assertEqual([e[0] for e in self.selects()], ['Spare_Parts', 'Stock', 'Brand'])
        self.assertIn(('Spare_Parts', 'eq', 'Category_CAT_ID', 1), self.db.log)
        self.assertIn(('Stock', 'in', 'Spare_Parts_SP_id', (101, 102, 104)), self.db.log)
        self.assertIn(('Brand', 'in', 'Brand_ID', (1, 2, 3)), self.db.log)

    def test_only_stock_on_hand(self):
        _, data = self.parts(3)
        self.assertEqual(data, [])
        self.assertIn(('Stock', 'gt', 'QOH', 0), self.db.log)

    def test_python_filter_drops_empty_stock(self):
        # The database filter (gt) is one guard; the Python filter is the second one.
        with mock.patch.object(fake_supabase.Query, 'gt', lambda self, *a: self):
            _, data = self.parts(3)
        self.assertEqual(data, [])

    def test_python_filter_keeps_the_category(self):
        # A Stock row whose part is not in the category is never returned.
        with mock.patch.object(fake_supabase.Query, 'in_', lambda self, *a: self):
            _, data = self.parts(2)
        self.assertEqual([p['stock_id'] for p in data], [504])

    def test_category_without_parts_queries_once(self):
        r, data = self.parts(99)
        self.assertEqual((r.status_code, data), (200, []))
        self.assertEqual([e[0] for e in self.selects()], ['Spare_Parts'])

    def test_bad_category_refused(self):
        for bad in ('abc', '0', '-1', '', '1.5', 'true'):
            r = self.client.get(url('sale.parts_for_category') + f'?category_id={bad}')
            self.assertEqual(r.status_code, 400, bad)
            self.assertEqual(r.get_json(), {'error': 'Choose a valid category.'}, bad)
        r = self.client.get(url('sale.parts_for_category'))
        self.assertEqual(r.status_code, 400)
        self.assertEqual(self.selects(), [])

    def test_database_error_is_generic(self):
        self.db.raise_on[('Stock', 'select')] = Exception('secret detail')
        r, data = self.parts(1)
        self.assertEqual(r.status_code, 500)
        self.assertEqual(data, {'error': 'Could not load the spare parts. Please try again.'})

    def test_warranty_and_brand_fallbacks(self):
        self.db.tables['Stock'][3]['Brand_Brand_ID'] = 77
        _, data = self.parts(2)
        self.assertEqual(data[0]['label'], 'Brake Pad [Front]')
        self.assertEqual(data[0]['brand'], '')
        self.assertEqual(data[0]['warranty'], 200)

    def test_login_required(self):
        anon = APP.test_client()
        r = anon.get(url('sale.parts_for_category', category_id=1))
        self.assertEqual(r.status_code, 302)
        self.assertIn('/auth/login', r.headers['Location'])


# --------------------------------------------------------------------------- create
class PartsCreate(PartsBase):
    def test_records_through_the_function(self):
        lines = [line(), line(stock_id=503, quantity=1, warranty=0, price=400.0)]
        r, _, flashes = self.post_parts(lines)
        self.assertEqual(r.status_code, 302)
        self.assertTrue(r.headers['Location'].endswith(url('payment.create', sale=3)))
        self.assertEqual(flashes, [RECORDED.format(sale=3)])
        calls = self.rpc_calls()
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0], {
            'p_customer_id': 1, 'p_employee_id': 1, 'p_sale_date': TODAY,
            'p_items': [{'stock_id': 501, 'quantity': 2, 'warranty_months': 6, 'expected_price': 150.0},
                        {'stock_id': 503, 'quantity': 1, 'warranty_months': 0, 'expected_price': 400.0}]})

    def test_no_total_and_no_audit_fields_sent(self):
        self.post_parts()
        params = self.rpc_calls()[0]
        flat = json.dumps(params)
        self.assertNotIn('total', flat.lower())
        for field in AUDIT_FIELDS:
            self.assertNotIn(field, flat)
        for item in params['p_items']:
            self.assertEqual(set(item), ITEM_KEYS)

    def test_stock_never_touched(self):
        before = json.dumps(self.db.tables['Stock'], sort_keys=True)
        self.post_parts([line(), line(stock_id=504, quantity=3, warranty=12, price=800.0, category=2)])
        self.assertEqual(json.dumps(self.db.tables['Stock'], sort_keys=True), before)
        self.assertEqual([u for u in self.db.updates if u[0] == 'Stock'], [])
        self.assertEqual([i for i in self.db.inserts if i[0] in ('Sale', 'Sale_Item', 'Stock')], [])
        self.assertEqual([d for d in self.db.deletes if d[0] in ('Sale', 'Stock')], [])

    def test_source_never_writes_stock(self):
        with open(os.path.join(REPO, 'app', 'modules', 'sale', 'routes.py'), encoding='utf-8') as f:
            src = f.read()
        for chain in re.findall(r"table\('Stock'\)(.*?)\.execute\(\)", src, re.S):
            for op in ('.update(', '.insert(', '.upsert(', '.delete('):
                self.assertNotIn(op, chain)
        self.assertNotRegex(src, r"['\"]QOH['\"]\s*:")

    def test_salesperson_optional(self):
        r, _, _ = self.post_parts(Employee_EmployeeID='')
        self.assertEqual(r.status_code, 302)
        self.assertIsNone(self.rpc_calls()[0]['p_employee_id'])

    def test_salesperson_must_be_listed(self):
        for bad, msg in (('2', 'Please choose a salesperson from the list.'),
                         ('x', 'Invalid salesperson selection.')):
            r, page, _ = self.post_parts(Employee_EmployeeID=bad)
            self.assertEqual(r.status_code, 200, bad)
            self.assertIn(msg, page)
        self.assertEqual(self.rpc_calls(), [])

    def test_customer_checked(self):
        r, page, _ = self.post_parts(Customer_CustomerID='')
        self.assertIn('Customer is required.', page)
        r, page, _ = self.post_parts(Customer_CustomerID='99')
        self.assertIn('Please select a valid customer.', page)
        self.assertEqual(self.rpc_calls(), [])

    def test_posted_date_ignored(self):
        # Task 61: the server sets the sale date; a missing, invalid or forged posted date
        # neither blocks the sale nor reaches the database function.
        for posted in ('', '2026-13-40', '2020-01-01'):
            r, _, _ = self.post_parts(SaleDate=posted)
            self.assertEqual(r.status_code, 302, posted)
        self.assertEqual([c['p_sale_date'] for c in self.rpc_calls()], [TODAY] * 3)

    def test_line_validation(self):
        cases = [
            ('not json', 'The spare-part lines could not be read. Add the parts again.'),
            ('{"a": 1}', 'Add at least one spare part.'),
            ('[]', 'Add at least one spare part.'),
            (json.dumps([line(stock_id=500 + n, category=1) for n in range(51)]),
             'A sale can have at most 50 spare-part lines.'),
            (json.dumps(['x']), 'Line 1 could not be read. Remove it and add the part again.'),
            (json.dumps([line(stock_id=None)]), 'Line 1: choose a spare part.'),
            (json.dumps([line(stock_id=0)]), 'Line 1: choose a spare part.'),
            (json.dumps([line(stock_id=True)]), 'Line 1: choose a spare part.'),
            (json.dumps([line(stock_id='5x')]), 'Line 1: choose a spare part.'),
            (json.dumps([line(quantity=0)]), 'Line 1: the quantity must be a whole number of at least 1.'),
            (json.dumps([line(quantity=1.5)]), 'Line 1: the quantity must be a whole number of at least 1.'),
            (json.dumps([line(quantity='2.5')]), 'Line 1: the quantity must be a whole number of at least 1.'),
            (json.dumps([line(warranty=-1)]),
             'Line 1: the warranty must be a whole number of months from 0 to 120.'),
            (json.dumps([line(warranty=121)]),
             'Line 1: the warranty must be a whole number of months from 0 to 120.'),
            (json.dumps([line(warranty=6.5)]),
             'Line 1: the warranty must be a whole number of months from 0 to 120.'),
            (json.dumps([line(price=None)]), 'Line 1: the price is missing. Choose the part again.'),
            (json.dumps([line(price=-1)]), 'Line 1: the price is missing. Choose the part again.'),
            (json.dumps([line(price='NaN')]), 'Line 1: the price is missing. Choose the part again.'),
            (json.dumps([line(price='abc')]), 'Line 1: the price is missing. Choose the part again.'),
            (json.dumps([line(price='inf')]), 'Line 1: the price is missing. Choose the part again.'),
            (json.dumps([line(), line(quantity=0)]),
             'Line 2: the quantity must be a whole number of at least 1.'),
            (json.dumps([line(), line(quantity=1)]),
             'The same part appears on two lines. Combine them into one line.'),
        ]
        for raw, msg in cases:
            r, page, _ = self.post_parts(items_json=raw)
            self.assertEqual(r.status_code, 200, raw[:40])
            self.assertIn(msg, page, raw[:40])
        self.assertEqual(self.rpc_calls(), [])

    def test_accepted_edge_values(self):
        self.db.rpc_handlers['record_spare_part_sale'] = lambda db, params: 9
        lines = [line(quantity='3', warranty='120', price='150')] + \
                [line(stock_id=600 + n, quantity=1, warranty=0, price=0) for n in range(49)]
        r, _, _ = self.post_parts(lines)
        self.assertEqual(r.status_code, 302)
        items = self.rpc_calls()[0]['p_items']
        self.assertEqual(len(items), 50)
        self.assertEqual(items[0], {'stock_id': 501, 'quantity': 3, 'warranty_months': 120,
                                    'expected_price': 150.0})
        self.assertEqual(items[1]['expected_price'], 0.0)

    def test_rows_kept_after_a_refusal(self):
        lines = [line(), line(stock_id=503, quantity=0, price=400.0, label='Air Filter (Honda)')]
        r, page, _ = self.post_parts(lines)
        self.assertEqual(r.status_code, 200)
        kept = self.items_value(r)
        self.assertEqual([(k['stock_id'], k['quantity'], k['category_id']) for k in kept],
                         [(501, 2, 1), (503, 0, 1)])
        self.assertEqual(kept[1]['label'], 'Air Filter (Honda)')
        self.assertRegex(page, r'<input[^>]*value="Spare Part"[^>]*checked')
        self.assertRegex(page, r'<div[^>]*id="sale-parts"[^>]*data-sale-section="Spare Part"')
        tag = re.search(r'<div[^>]*id="sale-parts"[^>]*>', page, re.S).group(0)
        self.assertNotIn('hidden', tag)
        self.assertIn('Selected: Alice Martin', page)

    def test_sale_type_required(self):
        for value in (None, '', 'Bogus'):
            data = {'Customer_CustomerID': '1', 'New_MotorBike_NB_ID': '12', 'Employee_EmployeeID': '1',
                    'SaleDate': TODAY, 'TotalAmount': '1200'}
            if value is not None:
                data['SaleType'] = value
            r, page, _ = self.post(url('sale.create'), data)
            self.assertEqual(r.status_code, 200, value)
            self.assertIn('Choose the sale type: Motorcycle or Spare Parts.', page)
        self.assertEqual(len(self.rows('Sale')), 2)
        self.assertEqual(self.rpc_calls(), [])
        self.assertEqual(self.rows('New_MotorBike', NB_ID=12)[0]['Status'], 'Available')

    def test_motorcycle_path_unchanged(self):
        r, _, flashes = self.post(url('sale.create'), {
            'SaleType': 'Motorcycle', 'Customer_CustomerID': '1', 'New_MotorBike_NB_ID': '12',
            'Employee_EmployeeID': '1', 'SaleDate': TODAY, 'TotalAmount': '1200',
            'items_json': json.dumps([line()])})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(flashes, ['Sale 3 recorded. Record the first payment below.'])
        self.assertEqual(self.rpc_calls(), [])
        self.assertEqual(self.rows('New_MotorBike', NB_ID=12)[0]['Status'], 'Sold')


# --------------------------------------------------------------------------- errors from the database
class PartsErrors(PartsBase):
    def refuse(self, error):
        def handler(db, params):
            raise error
        self.db.rpc_handlers['record_spare_part_sale'] = handler

    def test_database_message_shown_alone(self):
        msg = 'Only 1 of Air Filter (Honda) in stock (requested 2).'
        self.refuse(api_error(msg))
        r, page, _ = self.post_parts([line(stock_id=503, quantity=2, price=400.0)])
        self.assertEqual(r.status_code, 200)
        self.assertIn(msg, page)
        self.assertNotIn('P0001', page)
        self.assertNotIn("'message'", page)
        self.assertEqual(self.items_value(r)[0]['stock_id'], 503)
        self.assertEqual(len(self.rpc_calls()), 1)
        self.assertEqual(len(self.rows('Sale')), 2)

    def test_not_authorised_shown(self):
        self.refuse(api_error('Not authorised.', code='42501'))
        _, page, _ = self.post_parts()
        self.assertIn('Not authorised.', page)
        self.assertNotIn('Could not record the sale: Not authorised.', page)

    def test_other_database_errors_prefixed(self):
        self.refuse(api_error('insert or update violates a check', code='23514'))
        _, page, _ = self.post_parts()
        self.assertIn('Could not record the sale: insert or update violates a check', page)

    def test_unknown_outcome_never_retried(self):
        self.refuse(Exception('read timed out, secret detail'))
        r, page, _ = self.post_parts()
        self.assertEqual(r.status_code, 200)
        self.assertIn('Could not confirm that the sale was saved. Check the Sales list before entering it again.',
                      page)
        self.assertNotIn('secret detail', page)
        self.assertEqual(len(self.rpc_calls()), 1)

    def test_price_change_refreshes_the_lines(self):
        self.db.tables['Stock'][0]['S_Price'] = 160.0
        self.refuse(api_error('The price of Spark Plug (NGK) [M10] changed to Rs. 160.00. '
                              'Reload the form and check the total.'))
        lines = [line(), line(stock_id=503, quantity=1, warranty=0, price=400.0)]
        r, page, _ = self.post_parts(lines)
        self.assertEqual(r.status_code, 200)
        self.assertIn('The price of Spark Plug (NGK) [M10] changed to Rs. 160.00.', page)
        self.assertIn(sale.PRICES_REFRESHED_MSG, page)
        kept = self.items_value(r)
        self.assertEqual(kept[0]['expected_price'], 160.0)
        self.assertEqual(kept[0]['price_was'], 150.0)
        self.assertEqual(kept[1]['expected_price'], 400.0)
        self.assertNotIn('price_was', kept[1])
        self.assertIn(('Stock', 'in', 'Stock_ID', (501, 503)), self.db.log)
        self.assertEqual(len(self.rpc_calls()), 1)

    def test_price_refresh_failure_still_shows_the_error(self):
        self.refuse(api_error('The price of Spark Plug (NGK) [M10] changed to Rs. 160.00. '
                              'Reload the form and check the total.'))
        self.db.raise_on[('Stock', 'select')] = Exception('down')
        r, page, _ = self.post_parts()
        self.assertEqual(r.status_code, 200)
        self.assertIn('changed to Rs. 160.00', page)
        self.assertNotIn(sale.PRICES_REFRESHED_MSG, page)
        self.assertEqual(self.items_value(r)[0]['expected_price'], 150.0)

    def test_other_errors_do_not_refresh_prices(self):
        self.refuse(api_error('Customer not found.'))
        _, page, _ = self.post_parts()
        self.assertNotIn(sale.PRICES_REFRESHED_MSG, page)
        self.assertEqual(self.selects('Stock'), [])

    def test_unreadable_sale_id(self):
        for returned in (None, 'abc', [], 0):
            self.db.rpc_handlers['record_spare_part_sale'] = lambda db, p, v=returned: v
            r, _, flashes = self.post_parts()
            self.assertEqual(r.status_code, 302, returned)
            self.assertTrue(r.headers['Location'].endswith(url('sale.index')), returned)
            self.assertEqual(flashes, [sale.PARTS_ID_UNREADABLE_MSG], returned)

    def test_sale_id_in_a_list(self):
        self.db.rpc_handlers['record_spare_part_sale'] = lambda db, p: [15]
        r, _, flashes = self.post_parts()
        self.assertTrue(r.headers['Location'].endswith(url('payment.create', sale=15)))
        self.assertEqual(flashes, [RECORDED.format(sale=15)])


# --------------------------------------------------------------------------- double submit
class PartsDoubleSubmit(PartsBase):
    def test_second_post_refused(self):
        data = self.parts_form()
        r, _, _ = self.post(url('sale.create'), data)
        self.assertEqual(r.status_code, 302)
        r, _, flashes = self.post(url('sale.create'), data)
        self.assertEqual(r.status_code, 302)
        self.assertTrue(r.headers['Location'].endswith(url('sale.index')))
        self.assertEqual(flashes, ['This sale appears to have already been submitted. '
                                   'Check the Sales list before trying again.'])
        self.assertEqual(len(self.rpc_calls()), 1)
        self.assertEqual(len(self.rows('Sale', SaleType=PARTS)), 1)

    def test_missing_or_wrong_token_refused(self):
        for token in ('', 'forged'):
            self.token()
            r, _, flashes = self.post(url('sale.create'), self.parts_form(token=token))
            self.assertEqual(r.status_code, 302, token)
            self.assertIn('already been submitted', flashes[0])
        self.assertEqual(self.rpc_calls(), [])

    def test_fresh_token_after_a_refusal(self):
        data = self.parts_form(items_json='[]')
        _, page, _ = self.post(url('sale.create'), data)
        with self.client.session_transaction() as s:
            fresh = s.get('sale_form_token')
        self.assertTrue(fresh)
        self.assertNotEqual(fresh, data['form_token'])
        self.assertIn(f'name="form_token" value="{fresh}"', page)
        r, _, _ = self.post(url('sale.create'), self.parts_form(token=fresh))
        self.assertEqual(r.status_code, 302)
        self.assertEqual(len(self.rpc_calls()), 1)

    def test_fresh_token_after_a_database_error(self):
        def handler(db, params):
            raise api_error('Customer not found.')
        self.db.rpc_handlers['record_spare_part_sale'] = handler
        data = self.parts_form()
        self.post(url('sale.create'), data)
        with self.client.session_transaction() as s:
            self.assertNotEqual(s.get('sale_form_token'), data['form_token'])
        r, _, flashes = self.post(url('sale.create'), data)
        self.assertIn('already been submitted', flashes[0])
        self.assertEqual(len(self.rpc_calls()), 1)


# --------------------------------------------------------------------------- sale_form.js
class PartsScript(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with open(os.path.join(REPO, 'app', 'static', 'js', 'sale_form.js'), encoding='utf-8') as f:
            cls.js = f.read()
        with open(os.path.join(REPO, 'app', 'templates', 'modules', 'sale', 'form.html'), encoding='utf-8') as f:
            cls.form = f.read()

    def test_limits(self):
        self.assertIn('var MAX_LINES = 50;', self.js)
        self.assertIn('var MAX_WARRANTY = 120;', self.js)
        self.assertIn("row.qty.min = '1';", self.js)
        self.assertIn('row.qty.max = String(part.qoh);', self.js)
        self.assertIn('if (row.part && qty > row.part.qoh) {', self.js)
        self.assertIn('if (months > MAX_WARRANTY) months = MAX_WARRANTY;', self.js)

    def test_cache_and_in_flight_guard(self):
        self.assertIn('if (!cache[categoryId]) {', self.js)
        self.assertIn("partsUrl + '?category_id=' + encodeURIComponent(categoryId)", self.js)
        self.assertIn('submitBtn.disabled = currentType() === PARTS_TYPE && pending > 0;', self.js)
        self.assertIn('if (seq !== row.loadSeq || rows.indexOf(row) < 0) return;', self.js)

    def test_part_chosen_elsewhere_disabled(self):
        self.assertIn("option.disabled = option.value !== '' && !!taken[option.value];", self.js)

    def test_serialised_lines(self):
        self.assertIn('itemsInput.value = JSON.stringify(lines);', self.js)
        for key in ('stock_id:', 'quantity:', 'warranty_months:', 'expected_price:', 'category_id:'):
            self.assertIn(key, self.js)

    def test_totals(self):
        self.assertIn('var line = row.part ? row.part.price * qty : 0;', self.js)
        self.assertIn('totalEl.textContent = money(total);', self.js)

    def test_safe_dom_only(self):
        self.assertNotIn('innerHTML', self.js)
        self.assertNotIn('console.log', self.js)
        self.assertNotIn('\u2014', self.js)
        self.assertNotIn('\u2014', self.form)

    def test_price_autofill_script_kept(self):
        self.assertIn("bikeSelect.addEventListener('change', function () {", self.form)
        self.assertIn("amountField.value = Number(bikePrices[selectedId]).toFixed(2);", self.form)


if __name__ == '__main__':
    unittest.main(verbosity=1)
