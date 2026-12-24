"""
Sale integration tests (Sales Spare Parts, Stage 5): spare-part sales in the Payment module
(card, sale-info, DEC-5 rules, the "Payment not recorded:" refusal on create and edit), the
Sale view (items, stock status, no Edit), the Edit block, the Sales list (labels, Type filter,
search), delete through delete_spare_part_sale, the dashboard sales series split and the
Sales tile. Fake Supabase + Flask test client.

The stock trigger (payment_deduct_stock) and delete_spare_part_sale cannot run in the fake
client: they are covered by the SQL verification block (T5 to T10). Here their refusals are
simulated with db.raise_on and db.rpc_handlers.

Run from the repo root:  venv/Scripts/python -W ignore tests/test_sale_integration.py
"""
import json
import os
import re
import unittest
from datetime import date

from harness import APP, REPO, url  # noqa: F401
from postgrest.exceptions import APIError
from test_fix1 import TODAY, Fix1Base
from test_sale_spare_parts import tables as parts_tables

import app.dashboard.routes as dash  # noqa: E402
import app.modules.payment.routes as pay  # noqa: E402
import app.modules.sale.routes as sale  # noqa: E402

PARTS = 'Spare Part'
SHORT = ('Payment not recorded: only 1 of Air Filter (Honda) left in stock but this sale needs 2. '
         'Delete this sale and enter a new one with the quantity available.')
BIKE_KEYS = {'bike', 'vin', 'brand', 'model', 'year', 'colour'}


def api_error(message, code='P0001'):
    return APIError({'message': message, 'code': code, 'hint': None, 'details': None})


def raiser(error):
    """An rpc handler that fails with error."""
    def handler(db, params):
        raise error
    return handler


def parts_sale(sale_id, customer, total, deducted=False, sale_date='2026-10-10', employee=1):
    return {'SaleID': sale_id, 'Customer_CustomerID': customer, 'New_MotorBike_NB_ID': None,
            'Employee_EmployeeID': employee, 'SaleDate': sale_date, 'TotalAmount': total,
            'SaleType': PARTS, 'StockDeducted': deducted}


def item(item_id, sale_id, stock_id, description, quantity, price, warranty):
    return {'SaleItemID': item_id, 'Sale_SaleID': sale_id, 'Stock_Stock_ID': stock_id,
            'ItemDescription': description, 'Quantity': quantity, 'UnitPrice': price,
            'Warranty_Months': warranty}


def tables():
    t = parts_tables()
    t['Sale'][0]['SaleType'] = 'Motorcycle'          # Sale 2 keeps no SaleType: read as Motorcycle
    t['Sale'] += [parts_sale(3, 1, 700.0), parts_sale(4, 2, 800.0, deducted=True, employee=None)]
    t['Sale_Item'] = [
        item(1, 3, 501, 'Spark Plug (NGK) [M10]', 2, 150.0, 6),
        item(2, 3, 503, 'Air Filter (Honda)', 1, 400.0, 0),
        item(3, 4, 504, 'Brake Pad (Bosch) [Front]', 1, 800.0, 12),
    ]
    t['Payment'].append({'PaymentID': 60, 'Sale_SaleID': 4, 'Appointment_AppointmentID': None,
                         'Online_Order_OrderID': None, 'StripePaymentIntentID': None, 'PaymentDate': '2026-10-11',
                         'AmountPaid': 800.0, 'PaymentMethod': 'Cash', 'PaymentType': 'Full Payment'})
    return t


class IntegrationBase(Fix1Base):
    tables = staticmethod(tables)

    def selects(self, table):
        return [e for e in self.db.log if len(e) == 3 and e[0] == table and e[1] == 'select']

    def stock_writes(self):
        return ([u for u in self.db.updates if u[0] == 'Stock'] + [i for i in self.db.inserts if i[0] == 'Stock']
                + [d for d in self.db.deletes if d[0] == 'Stock'])

    def add_items(self, sale_id, count):
        for n in range(count):
            self.db.tables['Sale_Item'].append(item(100 + n, sale_id, 600 + n, f'Part {n + 1}', 1, 10.0, 0))


# --------------------------------------------------------------------------- payment card and sale-info
class PaymentContext(IntegrationBase):
    def test_sale_info_for_a_spare_part_sale(self):
        r = self.client.get(url('payment.sale_info', sale_id=3))
        data = r.get_json()
        self.assertEqual(r.status_code, 200)
        self.assertEqual(data['sale_type'], PARTS)
        self.assertEqual(data['items_summary'], {
            'lines': 2, 'units': 3, 'descriptions': ['Spark Plug (NGK) [M10]', 'Air Filter (Honda)'],
            'text': 'Spare parts: 2 lines, 3 units - Spark Plug (NGK) [M10], Air Filter (Honda)'})
        self.assertEqual(data['items_text'], data['items_summary']['text'])
        self.assertEqual(BIKE_KEYS & set(data), set())
        self.assertEqual((data['total_amount'], data['total_paid'], data['remaining']), (700.0, 0.0, 700.0))
        self.assertEqual(data['customer_name'], 'Alice Martin')
        self.assertEqual(len(self.selects('Sale_Item')), 1)
        self.assertEqual(self.selects('New_MotorBike'), [])
        # The fake returns every column, so the select list itself is checked.
        self.assertIn(('Sale', 'select', 'SaleID, Customer_CustomerID, New_MotorBike_NB_ID, SaleDate, TotalAmount, '
                                         'SaleType'), self.db.log)

    def test_only_three_descriptions(self):
        self.add_items(3, 2)
        data = self.client.get(url('payment.sale_info', sale_id=3)).get_json()
        summary = data['items_summary']
        self.assertEqual((summary['lines'], summary['units']), (4, 5))
        self.assertEqual(len(summary['descriptions']), 3)
        self.assertTrue(summary['text'].endswith('Spark Plug (NGK) [M10], Air Filter (Honda), Part 1 and 1 more'))

    def test_singular_wording(self):
        data = self.client.get(url('payment.sale_info', sale_id=4)).get_json()
        self.assertEqual(data['items_text'], 'Spare parts: 1 line, 1 unit - Brake Pad (Bosch) [Front]')

    def test_motorcycle_sale_info_unchanged(self):
        data = self.client.get(url('payment.sale_info', sale_id=1)).get_json()
        self.assertEqual(data['sale_type'], 'Motorcycle')
        self.assertEqual(data['bike'], 'Honda CB Shine (2025), Red')
        self.assertEqual(data['vin'], 'VIN-SHINE-10')
        self.assertNotIn('items_summary', data)
        self.assertEqual(self.selects('Sale_Item'), [])
        self.assertEqual(self.client.get(url('payment.sale_info', sale_id=2)).get_json()['sale_type'], 'Motorcycle')

    def test_items_failure_is_a_load_error(self):
        self.db.fail_tables.add('Sale_Item')
        r = self.client.get(url('payment.sale_info', sale_id=3))
        self.assertEqual((r.status_code, r.get_json()), (500, {'error': 'Could not load the sale.'}))

    def test_payment_card_shows_the_parts(self):
        _, page = self.get(url('payment.create', sale=3))
        self.assertIn('data-ctx="items_text">Spare parts: 2 lines, 3 units - Spark Plug (NGK) [M10], '
                      'Air Filter (Honda)<', page)
        for tag in re.findall(r'<div data-ctx-group="Motorcycle"[^>]*>', page):
            self.assertIn('hidden', tag)
        self.assertEqual(len(re.findall(r'<div data-ctx-group="Motorcycle"[^>]*>', page)), 2)
        self.assertNotRegex(page, r'<div data-ctx-group="Spare Part"[^>]*hidden')
        self.assertIn('Alice Martin', page)

    def test_payment_card_for_a_motorcycle_sale(self):
        _, page = self.get(url('payment.create', sale=1))
        self.assertIn('data-ctx="bike">Honda CB Shine (2025), Red<', page)
        self.assertRegex(page, r'<div data-ctx-group="Spare Part"[^>]*hidden')
        self.assertNotRegex(page, r'<div data-ctx-group="Motorcycle"[^>]*hidden')

    def test_card_script_switches_the_rows(self):
        _, page = self.get(url('payment.create', sale=1))
        self.assertIn("var saleType = data.sale_type || 'Motorcycle';", page)
        self.assertIn('el.hidden = el.dataset.ctxGroup !== saleType;', page)

    def test_sale_options_and_list_labels(self):
        options = dict(pay._get_sale_options())
        self.assertTrue(options[3].startswith('Sale 3 - Alice Martin (2026-10-10)'), options[3])
        self.assertNotIn(4, options)                     # fully paid
        r, page = self.get(url('payment.index'))
        self.assertEqual(r.status_code, 200)
        self.assertIn('4 - Bob Lee', page)


# --------------------------------------------------------------------------- payments on a spare-part sale
class PartsPayments(IntegrationBase):
    def test_dec5_rules_still_apply(self):
        _, page, _ = self.pay_sale(3, 'Full Payment', 500)
        self.assertIn('A full payment must settle the remaining balance of Rs. 700.00.', page)
        _, page, _ = self.pay_sale(3, 'Deposit', 700)
        self.assertIn('A deposit must be less than the total of Rs. 700.00. Choose Full Payment to pay everything.',
                      page)
        _, page, _ = self.pay_sale(3, 'Instalment', 100)
        self.assertIn('Record the deposit first. Instalments can only follow a deposit.', page)
        self.assertEqual(self.payments(Sale_SaleID=3), [])
        r, _, flashes = self.pay_sale(3, 'Deposit', 200)
        self.assertEqual(r.status_code, 302, flashes)
        self.assertEqual(len(self.payments(Sale_SaleID=3)), 1)

    def test_fully_paid_spare_part_sale(self):
        r, _, flashes = self.post(url('payment.create', sale=4), {})
        self.assertEqual(r.status_code, 302)
        r = self.client.get(url('payment.create', sale=4))
        self.assertEqual(r.status_code, 302)

    def test_short_stock_refusal_on_create(self):
        self.db.raise_on[('Payment', 'insert')] = api_error(SHORT)
        _, _, token = self.new_token(url('payment.create', sale=3))
        r, page, _ = self.post(url('payment.create', sale=3), {
            'form_token': token, 'reference_type': 'sale', 'Sale_SaleID': '3', 'PaymentType': 'Full Payment',
            'AmountPaid': '700', 'PaymentDate': TODAY, 'PaymentMethod': 'Card'})
        self.assertEqual(r.status_code, 200)
        self.assertIn(SHORT, page)
        self.assertIn('Nothing was saved. If the stock cannot be supplied, open Sale 3 and delete it, '
                      'then record a new sale with the quantity available.', page)
        self.assertNotIn('Could not record payment', page)
        self.assertNotIn("'code'", page)
        self.assertEqual(self.payments(Sale_SaleID=3), [])
        self.assertRegex(page, r'name="AmountPaid"[^>]*value="700"')
        self.assertRegex(page, r'value="Card"\s+selected>')
        fresh = re.search(r'name="form_token" value="([^"]+)"', page).group(1)
        self.assertNotEqual(fresh, token)
        with self.client.session_transaction() as s:
            self.assertEqual(s.get('payment_form_token'), fresh)

    def test_other_errors_still_reported(self):
        self.db.raise_on[('Payment', 'insert')] = Exception('connection reset')
        _, page, _ = self.pay_sale(3, 'Full Payment', 700)
        self.assertIn('Could not record payment: connection reset', page)
        self.assertNotIn('open Sale 3 and delete it', page)
        self.assertEqual(self.payments(Sale_SaleID=3), [])
        self.db.raise_on[('Payment', 'insert')] = Exception('duplicate key value violates unique constraint')
        _, page, _ = self.pay_appt(102, 'Full Payment', 500)
        self.assertIn('This appointment already has a conflicting payment record.', page)
        self.assertNotIn('Nothing was saved.', page)

    def test_refusal_text_must_start_the_message(self):
        self.assertEqual(pay._stock_refusal(api_error(SHORT)), SHORT)
        self.assertEqual(pay._stock_refusal(Exception(SHORT)), SHORT)
        self.assertIsNone(pay._stock_refusal(api_error('Payment rejected: Payment not recorded: x')))
        self.assertIsNone(pay._stock_refusal(Exception('boom')))

    def test_short_stock_refusal_on_edit(self):
        self.add_payment(70, 'Deposit', 100, sale=1)
        self.db.raise_on[('Payment', 'update')] = api_error(SHORT)
        r, page, _ = self.post(url('payment.edit', payment_id=70), {
            'Sale_SaleID': '3', 'PaymentType': 'Deposit', 'AmountPaid': '100', 'PaymentDate': TODAY,
            'PaymentMethod': 'Cash'})
        self.assertEqual(r.status_code, 200)
        self.assertIn(SHORT, page)
        self.assertIn('open Sale 3 and delete it', page)
        self.assertNotIn('Could not update payment', page)
        self.assertEqual(self.rows('Payment', PaymentID=70)[0]['Sale_SaleID'], 1)

    def test_sale_paid_by_somebody_else_in_the_meantime(self):
        """payment_sale_limit trigger: the form check passed, then another payment was saved first."""
        for detail in ('Only Rs. 200.00 is left to pay on this sale.', 'This sale is already fully paid.'):
            error = APIError({'message': 'SALE_OVERPAID', 'code': 'P0001', 'hint': None, 'details': detail})
            self.db.raise_on[('Payment', 'insert')] = error
            r, page, _ = self.pay_sale(3, 'Full Payment', 700)
            self.assertEqual(r.status_code, 200)
            self.assertIn('Nothing was saved: the balance of this sale changed in the meantime. ' + detail
                          + ' Check the payments of the sale before trying again.', page)
            for other in ('Could not record payment', 'SALE_OVERPAID', 'open Sale 3 and delete it'):
                self.assertNotIn(other, page)
        self.assertEqual(self.payments(Sale_SaleID=3), [])

        self.add_payment(70, 'Deposit', 100, sale=1)
        self.db.raise_on[('Payment', 'update')] = error
        r, page, _ = self.post(url('payment.edit', payment_id=70), {
            'Sale_SaleID': '1', 'PaymentType': 'Deposit', 'AmountPaid': '150', 'PaymentDate': TODAY,
            'PaymentMethod': 'Cash'})
        self.assertIn('the balance of this sale changed in the meantime. This sale is already fully paid.', page)
        self.assertNotIn('Could not update payment', page)

    def test_appointment_paid_by_somebody_else_in_the_meantime(self):
        """payment_appointment_limit trigger (Task 73): the same on an appointment, on create and edit."""
        def refuse(action, detail):
            self.db.raise_on[('Payment', action)] = APIError(
                {'message': 'APPOINTMENT_OVERPAID', 'code': 'P0001', 'hint': None, 'details': detail})

        for detail in ('Only Rs. 200.00 is left to pay on this appointment.',
                       'This appointment is already fully paid.'):
            refuse('insert', detail)
            r, page, _ = self.pay_appt(102, 'Full Payment', 500)
            self.assertEqual(r.status_code, 200)
            self.assertIn('Nothing was saved: the balance of this appointment changed in the meantime. ' + detail
                          + ' Check the payments of the appointment before trying again.', page)
            for other in ('Could not record payment', 'APPOINTMENT_OVERPAID', 'conflicting payment record',
                          'of this sale'):
                self.assertNotIn(other, page)
        self.assertEqual(self.payments(Appointment_AppointmentID=102), [])

        self.add_payment(71, 'Deposit', 100, appt=102)
        refuse('update', 'Only Rs. 120.00 is left to pay on this appointment.')
        r, page, _ = self.post(url('payment.edit', payment_id=71), {
            'Appointment_AppointmentID': '102', 'PaymentType': 'Deposit', 'AmountPaid': '150',
            'PaymentDate': TODAY, 'PaymentMethod': 'Cash'})
        self.assertEqual(r.status_code, 200)
        self.assertIn('the balance of this appointment changed in the meantime. Only Rs. 120.00 is left to pay on '
                      'this appointment. Check the payments of the appointment', page)
        self.assertNotIn('Could not update payment', page)
        self.assertEqual(self.payments(PaymentID=71)[0]['AmountPaid'], 100)

    def test_overpaid_refusal_is_the_whole_message(self):
        self.assertIsNone(pay._overpaid_refusal(Exception('x SALE_OVERPAID')))
        self.assertIsNone(pay._overpaid_refusal(api_error('x APPOINTMENT_OVERPAID')))
        self.assertIsNone(pay._overpaid_refusal(api_error(SHORT)))
        self.assertEqual(pay._overpaid_refusal(api_error('SALE_OVERPAID')),
                         'Nothing was saved: the balance of this sale changed in the meantime. '
                         'Check the payments of the sale before trying again.')

    def test_edit_moves_a_payment_when_stock_allows(self):
        self.add_payment(70, 'Deposit', 100, sale=1)
        r, _, flashes = self.post(url('payment.edit', payment_id=70), {
            'Sale_SaleID': '3', 'PaymentType': 'Deposit', 'AmountPaid': '100', 'PaymentDate': TODAY,
            'PaymentMethod': 'Cash'})
        self.assertEqual(r.status_code, 302, flashes)
        self.assertEqual(self.rows('Payment', PaymentID=70)[0]['Sale_SaleID'], 3)
        self.assertEqual(self.stock_writes(), [])

    def test_edit_page_card_for_a_spare_part_sale(self):
        _, page = self.get(url('payment.edit', payment_id=60))
        self.assertIn('data-ctx="items_text">Spare parts: 1 line, 1 unit - Brake Pad (Bosch) [Front]<', page)


# --------------------------------------------------------------------------- sale view and edit
class PartsView(IntegrationBase):
    def test_items_card(self):
        r, page = self.get(url('sale.view', sale_id=3))
        self.assertEqual(r.status_code, 200)
        card = page.split('id="sale-items"')[1]
        self.assertIn('Spark Plug (NGK) [M10]', card)
        self.assertRegex(card, r'<td class="text-end">2</td>\s*<td class="text-end">Rs. 150.00</td>\s*'
                               r'<td class="text-end">6</td>\s*<td class="text-end">Rs. 300.00</td>')
        self.assertRegex(card, r'Air Filter \(Honda\)</td>\s*<td class="text-end">1</td>\s*'
                               r'<td class="text-end">Rs. 400.00</td>\s*<td class="text-end">0</td>\s*'
                               r'<td class="text-end">Rs. 400.00</td>')
        self.assertRegex(card, r'Grand Total</th>\s*<th class="text-end">Rs. 700.00</th>')
        self.assertEqual(len(self.selects('Sale_Item')), 1)
        self.assertEqual(self.selects('New_MotorBike'), [])

    def test_stock_status_line(self):
        _, page = self.get(url('sale.view', sale_id=3))
        self.assertIn('Stock: not deducted yet (deducted when the first payment is recorded)', page)
        _, page = self.get(url('sale.view', sale_id=4))
        self.assertRegex(page, r'id="sale-stock-status">\s*Stock: deducted\s*<')

    def test_no_edit_and_no_motorbike(self):
        _, page = self.get(url('sale.view', sale_id=3))
        self.assertNotIn(url('sale.edit', sale_id=3), page)
        self.assertNotIn('Edit Sale', page)
        self.assertNotIn('>Motorbike<', page)
        _, page = self.get(url('sale.view', sale_id=1))
        self.assertIn(url('sale.edit', sale_id=1), page)
        self.assertNotIn('id="sale-items"', page)
        self.assertNotIn('Stock: ', page)
        self.assertIn('Honda CB Shine (2025), Red', page)

    def test_items_failure(self):
        self.db.fail_tables.add('Sale_Item')
        r, page = self.get(url('sale.view', sale_id=3))
        self.assertEqual(r.status_code, 200)
        self.assertIn('Could not load the items of this sale.', page)

    def test_no_em_dash_on_the_sale_page(self):
        for sale_id in (2, 3):
            _, page = self.get(url('sale.view', sale_id=sale_id))
            self.assertNotIn('\u2014', page)

    def test_edit_blocked(self):
        for method in ('get', 'post'):
            r = getattr(self.client, method)(url('sale.edit', sale_id=3), data={
                'Customer_CustomerID': '2', 'SaleDate': TODAY, 'TotalAmount': '1'})
            self.assertEqual(r.status_code, 302, method)
            self.assertTrue(r.headers['Location'].endswith(url('sale.view', sale_id=3)), method)
            with self.client.session_transaction() as s:
                flashes = [m for _, m in s.pop('_flashes', [])]
            self.assertEqual(flashes, ['Spare part sales cannot be edited. '
                                       'Delete and re-enter the sale if payments have not been taken.'], method)
        self.assertEqual([u for u in self.db.updates if u[0] == 'Sale'], [])

    def test_motorcycle_edit_still_opens(self):
        r, page = self.get(url('sale.edit', sale_id=1))
        self.assertEqual(r.status_code, 200)
        self.assertIn('Edit Sale 1', page)


# --------------------------------------------------------------------------- sales list
class PartsList(IntegrationBase):
    def labels(self, page):
        return dict(re.findall(r'<td style="width:100px;">\s*<strong>(\d+)</strong>.*?'
                               r'<span class="role-badge">([^<]*)</span>', page, re.S))

    def test_parts_labels_from_one_query(self):
        _, page = self.get(url('sale.index'))
        labels = self.labels(page)
        self.assertEqual(labels['3'], 'Spare parts (2 items)')
        self.assertEqual(labels['4'], 'Spare parts (1 item)')
        self.assertEqual(labels['1'], '10 - Honda CB Shine (2025), Red')
        self.assertEqual(len(self.selects('Sale_Item')), 1)
        self.assertIn(('Sale_Item', 'in', 'Sale_SaleID', (4, 3)), self.db.log)

    def test_items_only_for_the_page(self):
        for n in range(5, 16):
            self.db.tables['Sale'].append(parts_sale(n, 1, 10.0))
        self.get(url('sale.index'))
        ids = [e[3] for e in self.db.log if e[:3] == ('Sale_Item', 'in', 'Sale_SaleID')]
        self.assertEqual(len(ids), 1)
        self.assertEqual(len(ids[0]), 10)
        self.assertNotIn(3, ids[0])

    def test_items_failure_keeps_the_page(self):
        self.db.fail_tables.add('Sale_Item')
        r, page = self.get(url('sale.index'))
        self.assertEqual(r.status_code, 200)
        self.assertEqual(self.labels(page)['3'], 'Spare parts')

    def test_type_filter(self):
        _, page = self.get(url('sale.index', type=PARTS))
        self.assertEqual(sorted(self.labels(page)), ['3', '4'])
        self.assertRegex(page, r'<option value="Spare Part"\s+selected>')
        _, page = self.get(url('sale.index', type='Motorcycle'))
        self.assertEqual(sorted(self.labels(page)), ['1', '2'])
        for bad in ('', 'Bogus'):
            _, page = self.get(url('sale.index', type=bad))
            self.assertEqual(sorted(self.labels(page)), ['1', '2', '3', '4'])
        self.assertRegex(page, r'<option value=""\s+selected>All</option>')

    def test_search_still_works(self):
        for q, expected in (('alice', ['1', '3']), ('3', ['3']), ('sam', ['1', '3']), ('bob', ['4']),
                            ('spare', ['3', '4']), ('shine', ['1'])):
            _, page = self.get(url('sale.index', q=q))
            self.assertEqual(sorted(self.labels(page)), expected, q)
        _, page = self.get(url('sale.index', q='alice', type=PARTS))
        self.assertEqual(sorted(self.labels(page)), ['3'])
        self.assertIn('<input type="hidden" name="q" value="alice">', page)

    def test_pagination_keeps_the_type(self):
        for n in range(5, 16):
            self.db.tables['Sale'].append(parts_sale(n, 1, 10.0))
        _, page = self.get(url('sale.index', type=PARTS))
        self.assertIn('type=Spare+Part', page)

    def test_wording(self):
        _, page = self.get(url('sale.index'))
        self.assertIn('Manage motorbike and spare part sales', page)
        _, page = self.get(url('sale.index', type=PARTS, q='nobody'))
        self.assertIn('No sales match these filters.', page)


# --------------------------------------------------------------------------- delete
class PartsDelete(IntegrationBase):
    def setUp(self):
        super().setUp()

        def handler(db, params):
            sid = params['p_sale_id']
            if any(p.get('Sale_SaleID') == sid for p in db.tables['Payment']):
                raise api_error('This sale has payments. Delete the payments first.')
            db.tables['Sale_Item'] = [i for i in db.tables['Sale_Item'] if i['Sale_SaleID'] != sid]
            db.tables['Sale'] = [s for s in db.tables['Sale'] if s['SaleID'] != sid]
            return None
        self.db.rpc_handlers['delete_spare_part_sale'] = handler

    def rpc_calls(self):
        return [p for name, p in self.db.rpc_calls if name == 'delete_spare_part_sale']

    def test_unpaid_sale_deleted_through_the_function(self):
        r, _, flashes = self.post(url('sale.delete', sale_id=3))
        self.assertEqual(r.status_code, 302)
        self.assertTrue(r.headers['Location'].endswith(url('sale.index')))
        self.assertEqual(flashes, ['Sale deleted.'])
        self.assertEqual(self.rpc_calls(), [{'p_sale_id': 3}])
        self.assertEqual(self.rows('Sale', SaleID=3), [])
        self.assertEqual([d for d in self.db.deletes if d[0] in ('Sale', 'Sale_Item')], [])
        self.assertEqual(self.stock_writes(), [])

    def test_sale_with_payments_refused(self):
        r, _, flashes = self.post(url('sale.delete', sale_id=4))
        self.assertEqual(flashes, ['This sale has payments. Delete the payments first.'])
        self.assertEqual(len(self.rows('Sale', SaleID=4)), 1)
        self.assertEqual(self.rpc_calls(), [{'p_sale_id': 4}])

    def test_other_errors(self):
        self.db.rpc_handlers['delete_spare_part_sale'] = raiser(Exception('secret'))
        _, _, flashes = self.post(url('sale.delete', sale_id=3))
        self.assertEqual(flashes, ['Could not delete the sale. Please try again.'])
        self.db.rpc_handlers['delete_spare_part_sale'] = raiser(
            api_error('permission denied for table Sale', code='42P01'))
        _, _, flashes = self.post(url('sale.delete', sale_id=3))
        self.assertEqual(flashes, ['Could not delete the sale: permission denied for table Sale'])
        self.assertEqual(len(self.rows('Sale', SaleID=3)), 1)

    def test_motorcycle_delete_unchanged(self):
        self.db.tables['Payment'] = [p for p in self.db.tables['Payment'] if p.get('Sale_SaleID') != 1]
        r, _, flashes = self.post(url('sale.delete', sale_id=1))
        self.assertEqual(flashes, ['Sale 1 was deleted and the motorbike has been reset to Available.'])
        self.assertEqual(self.rows('Sale', SaleID=1), [])
        self.assertEqual(self.rows('New_MotorBike', NB_ID=10)[0]['Status'], 'Available')
        self.assertEqual(self.rpc_calls(), [])
        self.assertIn(('Sale', 1), self.db.deletes)

    def test_sale_not_loaded_deletes_nothing(self):
        self.db.tables['Payment'] = [p for p in self.db.tables['Payment'] if p.get('Sale_SaleID') != 1]
        self.db.raise_on[('Sale', 'select')] = Exception('connection reset')
        for sale_id in (1, 3):
            r, _, flashes = self.post(url('sale.delete', sale_id=sale_id))
            self.assertTrue(r.headers['Location'].endswith(url('sale.index')))
            self.assertEqual(flashes, ['Could not load the sale, please try again.'])
        self.assertEqual(self.rpc_calls(), [])
        self.assertEqual(self.db.deletes, [])
        self.assertEqual(len(self.rows('Sale', SaleID=1)), 1)
        self.assertEqual(len(self.rows('Sale', SaleID=3)), 1)
        self.assertEqual(self.rows('New_MotorBike', NB_ID=10)[0]['Status'], 'Sold')
        self.assertEqual([u for u in self.db.updates if u[0] == 'New_MotorBike'], [])

    def test_unknown_sale_deletes_nothing(self):
        _, _, flashes = self.post(url('sale.delete', sale_id=99))
        self.assertEqual(flashes, ['Could not load the sale, please try again.'])
        self.assertEqual(self.db.deletes, [])
        self.assertEqual(self.rpc_calls(), [])

    def test_reservation_check_runs_first(self):
        self.db.tables['Online_Order'].append({'OrderID': 8, 'Sale_SaleID': 3, 'OrderType': 'Reservation',
                                               'Customer_CustomerID': 1})
        _, _, flashes = self.post(url('sale.delete', sale_id=3))
        self.assertIn('belongs to online reservation', flashes[0])
        self.assertEqual(self.rpc_calls(), [])


# --------------------------------------------------------------------------- dashboard
class PartsDashboard(IntegrationBase):
    def series(self):
        return dash._get_sales_series([(2026, 10)], date(2026, 10, 1), date(2026, 11, 1), {})

    def test_series_split(self):
        motorcycle, parts = self.series()
        self.assertEqual(motorcycle, [1900.0])        # Sales 1 and 2 (no SaleType = Motorcycle)
        self.assertEqual(parts, [1500.0])             # Sales 3 and 4
        self.assertIn(('Sale', 'select', 'SaleID, SaleDate, TotalAmount, SaleType'), self.db.log)

    def test_tile_and_page(self):
        r, page = self.get(url('dashboard.index'))
        self.assertEqual(r.status_code, 200)
        self.assertIn('Manage motorbike and spare part sales', page)
        self.assertNotIn('Manage motorbike sales records', page)

    def test_recent_payment_on_a_spare_part_sale(self):
        self.db.tables['Payment'][-1]['PaymentDate'] = TODAY
        r, page = self.get(url('dashboard.index'))
        self.assertEqual(r.status_code, 200)
        self.assertIn(url('sale.view', sale_id=4), page)


# --------------------------------------------------------------------------- stock is never written by the app
class NoStockWrites(IntegrationBase):
    SOURCES = ('app/modules/sale/routes.py', 'app/modules/payment/routes.py', 'app/dashboard/routes.py')

    def test_source_never_writes_stock(self):
        for rel in self.SOURCES:
            with open(os.path.join(REPO, *rel.split('/')), encoding='utf-8') as f:
                src = f.read()
            for chain in re.findall(r"table\(\s*'Stock'\s*\)(.*?)\.execute\(\)", src, re.S):
                for op in ('.update(', '.insert(', '.upsert(', '.delete('):
                    self.assertNotIn(op, chain, rel)
            self.assertNotRegex(src, r"['\"]QOH['\"]\s*:", rel)

    def test_sale_and_payment_routes_leave_stock_alone(self):
        before = json.dumps(self.db.tables['Stock'], sort_keys=True)
        self.get(url('sale.index'))
        self.get(url('sale.view', sale_id=3))
        self.pay_sale(3, 'Full Payment', 700)
        self.add_payment(70, 'Deposit', 100, sale=1)
        self.post(url('payment.edit', payment_id=70), {
            'Sale_SaleID': '4', 'PaymentType': 'Deposit', 'AmountPaid': '100', 'PaymentDate': TODAY,
            'PaymentMethod': 'Cash'})
        self.db.rpc_handlers['delete_spare_part_sale'] = lambda db, p: None
        self.post(url('sale.delete', sale_id=3))
        self.get(url('dashboard.index'))
        self.assertEqual(json.dumps(self.db.tables['Stock'], sort_keys=True), before)
        self.assertEqual(self.stock_writes(), [])


if __name__ == '__main__':
    unittest.main(verbosity=1)
