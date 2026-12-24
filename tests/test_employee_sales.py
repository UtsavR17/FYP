"""
Task 70: Employee Portal sales pages (motorbikes and spare parts, sales staff on shift only).

Uses the fake portal backend. The database rules themselves are checked by
tests/task70_sql_check.mjs.

Run from the repo root:  venv/Scripts/python -W ignore tests/test_employee_sales.py
"""
import html
import json
import os
import re
import unittest
from datetime import datetime, timezone

from harness import REPO
from employee_sales_fake import SalesError, Shop, bike, customer, part
from test_employee_portal import AUDIT_LABELS, P, PortalBase, profile

import app.modules.employee_portal.sales as sl
import app.modules.employee_portal.services as svc

HOME = f'{P}/'
BIKES, PARTS = f'{P}/sales/motorbikes', f'{P}/sales/parts'
REFUSED = 'The sales pages are only available to sales staff.'
CLOCK_IN = 'Clock in first. The sales pages work only while you are clocked in.'
RPCS = ('search_sale_customers', 'add_sale_customer', 'create_my_bike_sale', 'create_my_parts_sale',
        'record_my_sale_payment')
WALK_IN = {'FirstName': 'Bob', 'LastName': 'Lee', 'PhoneNumber': '57009999', 'Email': 'bob@mail.mu',
           'Street': '1 Main Road', 'Town': 'Curepipe', 'NIC': 'B999', 'HomeNumber': '', 'PostCode': ''}
SQL = open(os.path.join(REPO, 'docs', 'task70_employee_sales.sql'), encoding='utf-8').read()


def shift(is_open=True):
    return {'attendance_id': 1, 'clock_in': datetime.now(timezone.utc).isoformat(), 'clock_out': None,
            'is_open': is_open, 'hours': 0, 'capped': False}


class SalesBase(PortalBase):
    def setUp(self):
        super().setUp()
        self.shop = Shop([bike(1), bike(2, 120000.0, color='Blue'), bike(3, held=True), bike(4, status='Sold')],
                         [part(1), part(2, 99.99, 3), part(3, in_stock=0)],
                         [customer(1), customer(2, 'Carl Dow', 'C222', '57002222', 'carl@mail.mu')])

    def add_seller(self, name='Sam', emp_id=20, role='Sales', on_shift=True):
        user = dict(profile(emp_id, False, name, 'Seller', 200), role_name=role)
        user_id = self.backend.add_user(f'{name.lower()}@shop.mu', profile=user,
                                        my_attendance=[shift()] if on_shift else [])
        self.shop.attach(self.backend, user_id)
        return user_id

    def seller(self, **kw):
        user_id = self.add_seller(**kw)
        self.login(f"{kw.get('name', 'Sam').lower()}@shop.mu")
        return user_id

    def sell_bike(self, bike_value='1:100000.00', customer_id='1', **extra):
        return self.post(f'{BIKES}/new', dict({'customer_id': customer_id, 'customer_label': 'Alice',
                                               'bike': bike_value}, **extra))

    def sell_parts(self, *lines, customer_id='1', **extra):
        items = [{'stock_id': s, 'quantity': q, 'shown_price': p} for s, q, p in lines]
        return self.post(f'{PARTS}/new', dict({'customer_id': customer_id, 'items_json': json.dumps(items)}, **extra))

    def pay(self, sale_id, kind, amount, balance, method='Cash', **extra):
        return self.post(f'{P}/sales/{sale_id}/payments', dict(
            {'type': kind, 'amount': amount, 'shown_balance': balance, 'method': method}, **extra))

    def text(self, response):
        return html.unescape(response.get_data(as_text=True))

    def sales_calls(self):
        return [c[2] for c in self.backend.calls if c[2] in RPCS + ('sale_bikes', 'sale_parts', 'my_sales',
                                                                    'my_sale_items', 'my_sale_payments')]


REQUESTS = (('GET', BIKES), ('GET', PARTS), ('GET', f'{BIKES}/new'), ('GET', f'{PARTS}/new'),
            ('POST', f'{BIKES}/new'), ('POST', f'{PARTS}/new'), ('GET', f'{P}/sales/1'),
            ('GET', f'{P}/sales/1/payments'), ('POST', f'{P}/sales/1/payments'), ('GET', f'{P}/sales/customers?q=alice'),
            ('POST', f'{P}/sales/customers/add'))
FORM = {'customer_id': '1', 'bike': '1:100000.00', 'items_json': '[{"stock_id":1,"quantity":1,"shown_price":"250.50"}]',
        'type': 'Full Payment', 'method': 'Cash', 'amount': '1000', 'shown_balance': '1000.00'}


class AccessTests(SalesBase):
    def assert_all_refused(self, where, message=None):
        for method, path in REQUESTS:
            r = self.client.open(path, method=method, data=FORM if method == 'POST' else None,
                                 headers={'X-Requested-With': 'XMLHttpRequest'})
            self.assertEqual(r.status_code, 302, path)
            self.assertTrue(r.headers['Location'].endswith(where), path)
            with self.client.session_transaction() as s:
                flashes = [m for _, m in s.pop('_flashes', [])]
            if message:
                self.assertEqual(flashes, [message], path)
        self.assertEqual(self.sales_calls(), [])

    def test_every_sales_address_is_covered(self):
        from harness import APP
        rules = {re.sub(r'<int:sale_id>', '1', r.rule) for r in APP.url_map.iter_rules() if '/employee-portal/sales' in r.rule}
        rules = {x for rule in rules for x in (rule.replace('<any(motorbikes, parts):area>', 'motorbikes'),
                                              rule.replace('<any(motorbikes, parts):area>', 'parts'))}
        self.assertEqual(rules, {path.split('?')[0] for _, path in REQUESTS})

    def test_mechanic_delivery_and_similar_roles_refused(self):
        self.shop.add_sale(20)
        for n, role in enumerate(('Mechanic', 'Delivery', 'Sales Manager', 'Salesperson', None)):
            self.backend.calls.clear()
            self.seller(name=f'User{n}', emp_id=20, role=role)
            r, body = self.get(HOME)
            self.assertNotIn('/employee-portal/sales', body, role)
            self.assertNotIn('Clock in to open Sales', body, role)
            self.assert_all_refused(HOME, REFUSED)
            self.client.post(f'{P}/logout')

    def test_signed_out_visitor_refused(self):
        with self.client.session_transaction() as s:
            s['access_token'], s['supplier_access_token'] = 'admin', 'supplier'
        for method, path in REQUESTS:
            r = self.client.open(path, method=method)
            self.assertIn(f'{P}/login', r.headers['Location'], path)
        self.assertEqual(self.backend.calls, [])

    def test_not_clocked_in_refused(self):
        self.shop.add_sale(20)
        self.seller(on_shift=False)
        self.assert_all_refused(HOME, CLOCK_IN)
        self.assertEqual((len(self.shop.sales), self.shop.payments), (1, []))

    def test_shift_check_failure_refuses(self):
        self.seller()
        self.backend.fail_views.add('my_attendance')
        self.assert_all_refused(HOME, 'Could not check whether you are clocked in. Please try again.')

    def test_shift_ended_while_the_page_was_open(self):
        """The page check passed, then the database says the shift or the role is gone."""
        self.shop.add_sale(20)
        self.seller()
        for code, message in (('NOT_CLOCKED_IN', CLOCK_IN), ('NOT_SALES_STAFF', REFUSED),
                              ('NOT_EMPLOYEE', svc.NOT_LINKED_MSG)):
            for name in RPCS:
                self.backend.rpc_errors[name] = code
            for r, flashes in (self.sell_bike(), self.sell_parts((1, 1, '250.50')),
                               self.pay(1, 'Full Payment', '1000', '1000.00')):
                self.assertTrue(r.headers['Location'].endswith(HOME), code)
                self.assertEqual(flashes, [message])
            r = self.client.post(f'{P}/sales/customers/add', json=WALK_IN, headers={'X-Requested-With': 'XMLHttpRequest'})
            self.assertEqual((r.status_code, r.get_json()['errors']), (403, {'form': message}))

    def test_home_buttons_follow_the_shift(self):
        self.seller(on_shift=False)
        r, body = self.get(HOME)
        self.assertIn('Clock in to open Sales and Spare Parts.', body)
        self.assertNotIn(f'href="{BIKES}"', body)
        r, body = self.follow(f'{P}/attendance/clock-in', {'next': 'dashboard'})
        self.assertRegex(body, rf'href="{BIKES}">\s*<i[^>]*></i>Sales\s*</a>')
        self.assertRegex(body, rf'href="{PARTS}">\s*<i[^>]*></i>Spare Parts\s*</a>')

    def test_role_name_matches_like_the_database(self):
        self.seller(role=' SALES ')
        self.assertEqual(self.get(BIKES)[0].status_code, 200)

    def test_no_edit_or_delete(self):
        from harness import APP
        for rule in APP.url_map.iter_rules():
            if '/employee-portal/sales' in rule.rule:
                self.assertNotRegex(rule.rule, 'edit|delete|update')
                self.assertFalse({'PUT', 'PATCH', 'DELETE'} & rule.methods)
        self.shop.add_sale(20)
        self.shop.add_payment(1, 100)
        self.seller()
        r, body = self.get(f'{P}/sales/1')
        main = body[body.index('<main'):body.index('</main>')]
        self.assertEqual(re.findall(r'<form[^>]*action="([^"]+)"', main), [f'{P}/sales/1/payments'])


class ListTests(SalesBase):
    def ids(self, path):
        r, body = self.get(path)
        self.assertEqual(r.status_code, 200)
        return re.findall(r'ep-delivery-title">Sale (\d+)<', body)

    def test_tabs_show_only_own_sales_of_the_area(self):
        self.shop.add_sale(20)                          # 1 unpaid
        self.shop.add_sale(20)                          # 2 part paid
        self.shop.add_sale(20)                          # 3 paid
        self.shop.add_sale(21)                          # 4 a colleague's
        self.shop.add_sale(20, 'Spare Part')            # 5 parts
        self.shop.add_sale(20)                          # 6 unpaid, newest
        self.shop.add_payment(2, 100)
        self.shop.add_payment(3, 1000, 'Full Payment')
        self.seller()
        for path, expected in ((BIKES, ['6', '1']), (f'{BIKES}?tab=unpaid', ['6', '1']), (f'{BIKES}?tab=part-paid', ['2']),
                               (f'{BIKES}?tab=paid', ['3']), (f'{BIKES}?tab=zzz', ['6', '1']), (PARTS, ['5']),
                               (f'{PARTS}?tab=paid', [])):
            self.assertEqual(self.ids(path), expected, path)
        self.assert_shared_client_untouched()

    def test_tab_labels_and_empty_text(self):
        self.seller()
        r, body = self.get(f'{PARTS}?tab=part-paid')
        self.assertEqual(re.findall(r'tab=[a-z-]+">([^<]+)</a>', body), ['Unpaid', 'Part paid', 'Paid'])
        self.assertIn('You have no part paid sales here.', body)

    def test_load_failure_is_not_an_empty_list(self):
        self.seller()
        self.backend.fail_views.add('my_sales')
        r, body = self.get(BIKES)
        self.assertIn('Your sales could not be loaded. Please refresh the page.', body)
        self.assertNotIn('You have no', body)

    def test_long_list_says_it_is_cut(self):
        for _ in range(sl.SALES_SHOWN + 1):
            self.shop.add_sale(20)
        self.seller()
        self.assertEqual(len(self.ids(BIKES)), sl.SALES_SHOWN)
        self.assertIn('Only the newest 100 sales are shown.', self.get(BIKES)[1])

    def test_columns_are_those_of_the_views(self):
        for name, columns in (('sale_bikes', sl.BIKE_COLUMNS), ('sale_parts', sl.PART_COLUMNS), ('my_sales', sl.SALE_COLUMNS),
                              ('my_sale_items', sl.ITEM_COLUMNS), ('my_sale_payments', sl.PAYMENT_COLUMNS)):
            view = SQL[SQL.index(f'CREATE OR REPLACE VIEW public.{name} '):]
            view = view[:re.search(r'\nFROM ', view).start()]
            existing = set(re.findall(r'AS ([a-z_]+)(?:,|\s*$)', view, re.M))
            self.assertTrue({c.strip() for c in columns.split(',')} <= existing, name)


class BikeSaleTests(SalesBase):
    def test_only_available_bikes_offered(self):
        self.seller()
        r, body = self.get(f'{BIKES}/new')
        self.assertEqual(re.findall(r'<option value="(\d+:[\d.]+)"', body), ['1:100000.00', '2:120000.00'])
        self.assertIn('1 - Honda CB Shine (2026), Red - Rs. 100,000.00', body)

    def test_sale_saved(self):
        self.seller()
        r, flashes = self.sell_bike()
        self.assertTrue(r.headers['Location'].endswith(f'{P}/sales/1'))
        self.assertEqual(flashes, ['Sale 1 recorded. Record the first payment below.'])
        self.assertEqual(self.backend.data['user-1'].rpc_calls, [
            ('create_my_bike_sale', {'p_customer_id': 1, 'p_bike_id': 1, 'p_shown_price': '100000.00'})])
        self.assert_shared_client_untouched()

    def test_held_or_sold_bike_sent_directly(self):
        self.seller()
        for value, message in (('3:100000.00', 'This motorbike is held for a reservation application.'),
                               ('4:100000.00', 'This motorbike is no longer available.'),
                               ('99:100000.00', 'This motorbike is no longer available.')):
            r, _ = self.sell_bike(value)
            self.assertEqual(r.status_code, 200)
            self.assertIn(message, self.text(r))
        self.assertEqual(self.shop.sales, [])

    def test_second_sale_of_the_same_bike_fails(self):
        self.seller()
        self.assertEqual(self.sell_bike()[0].status_code, 302)
        r, _ = self.sell_bike(customer_id='2')
        self.assertIn('This motorbike is no longer available.', self.text(r))
        self.assertEqual(len(self.shop.sales), 1)

    def test_changed_price_or_employee_is_not_accepted(self):
        self.seller()
        r, _ = self.sell_bike('1:1.00')
        self.assertIn('The price of this motorbike is now Rs. 100,000.00 (it was Rs. 1.00). Check it, then save again.', self.text(r))
        self.assertEqual(self.shop.sales, [])
        self.sell_bike(employee_id='99', Employee_EmployeeID='99', TotalAmount='1', price='1', SaleDate='2020-01-01')
        self.assertEqual((self.shop.sales[0]['employee_id'], self.shop.sales[0]['total']), (20, 100000.0))
        self.assertEqual(set(self.backend.data['user-1'].rpc_calls[-1][1]), {'p_customer_id', 'p_bike_id', 'p_shown_price'})

    def test_missing_choices(self):
        self.seller()
        for value in ('', 'x', '1', '1:', ':5', '1:-5', '0:5', '1:nan', '1:1.234'):
            r, _ = self.sell_bike(value, customer_id='')
            self.assertIn('Customer is required.', self.text(r))
            self.assertIn('Motorbike is required.', self.text(r))
        self.assertEqual(self.rpc_calls('create_my_bike_sale'), [])

    def test_choices_are_kept_after_an_error(self):
        self.seller()
        r, _ = self.sell_bike(customer_id='77', customer_label='Zed <b>')
        body = r.get_data(as_text=True)
        self.assertIn('Please select a valid customer.', body)
        self.assertIn('value="Zed &lt;b&gt;"', body)
        self.assertRegex(body, r'<option value="1:100000.00" selected')

    def test_changed_price_is_said_after_any_refusal(self):
        self.seller()
        r, _ = self.sell_bike('1:90000.00', customer_id='')
        self.assertIn('Customer is required.', self.text(r))
        self.assertIn('The price of this motorbike is now Rs. 100,000.00 (it was Rs. 90,000.00).', self.text(r))
        self.assertNotIn('is now Rs.', self.text(self.sell_bike(customer_id='')[0]))

    def test_refusal_is_said_when_the_list_is_empty_or_fails(self):
        self.shop.bikes = [bike(1)]
        self.seller()
        self.sell_bike()
        r, flashes = self.sell_bike()
        self.assertIn('There are no motorbikes available', self.text(r))
        self.assertIn('If you have just saved this sale, open it from your Sales list.', self.text(r))
        self.backend.fail_views.add('sale_parts')
        self.assertIn('Only 5 of Brake pad 1 in stock (requested 6).', self.text(self.sell_parts((1, 6, '250.50'))[0]))

    def test_crafted_input_gets_a_message(self):
        self.seller()
        self.assertIn('Customer is required.', self.text(self.sell_bike(customer_id='1' * 5000)[0]))
        self.assertIn('Motorbike is required.', self.text(self.sell_bike('1' * 5000 + ':1')[0]))
        r, _ = self.post(f'{PARTS}/new', {'customer_id': '1', 'items_json': '[' * 200000})
        self.assertIn(sl.PARTS_UNREADABLE, self.text(r))

    def test_no_clear_answer(self):
        self.seller()
        self.backend.rpc_errors['create_my_bike_sale'] = 'connection reset'
        r, flashes = self.sell_bike()
        self.assertTrue(r.headers['Location'].endswith(BIKES))
        self.assertEqual(flashes, [sl.SALE_UNKNOWN_MSG])
        del self.backend.rpc_errors['create_my_bike_sale']
        self.backend.rpc_results['create_my_bike_sale'] = None
        self.assertEqual(self.sell_bike()[1], [sl.SALE_UNKNOWN_MSG])

    def test_no_bikes_and_load_failure(self):
        self.shop.bikes = []
        self.seller()
        self.assertIn('There are no motorbikes available for sale right now.', self.get(f'{BIKES}/new')[1])
        self.backend.fail_views.add('sale_bikes')
        r, body = self.get(f'{BIKES}/new')
        self.assertIn('The list of items could not be loaded.', body)
        self.assertNotIn('There are no motorbikes', body)


class PartsSaleTests(SalesBase):
    def test_page_offers_stock_with_exact_prices(self):
        self.shop.parts.append(part(9, label='</script><b>x'))
        self.seller()
        raw = self.client.get(f'{PARTS}/new').get_data(as_text=True)
        data = json.loads(re.search(r'id="partsData">(.*?)</script>', raw, re.S).group(1))
        self.assertEqual([(p['id'], p['price'], p['stock']) for p in data], [(9, '250.50', 5), (1, '250.50', 5), (2, '99.99', 3)])
        self.assertNotIn('<b>x', raw)

    def test_more_parts_than_one_answer_of_the_api(self):
        self.shop.parts = [part(n) for n in range(1, 1202)]
        self.seller()
        raw = self.client.get(f'{PARTS}/new').get_data(as_text=True)
        self.assertEqual(len(json.loads(re.search(r'id="partsData">(.*?)</script>', raw, re.S).group(1))), 1201)

    def test_sale_saved_and_stock_untouched(self):
        self.seller()
        r, flashes = self.sell_parts((1, '2', '250.50'), (2, 1, '99.99'))
        self.assertTrue(r.headers['Location'].endswith(f'{P}/sales/1'))
        self.assertEqual(self.backend.data['user-1'].rpc_calls, [('create_my_parts_sale', {'p_customer_id': 1, 'p_items': [
            {'stock_id': 1, 'quantity': 2, 'shown_price': '250.50'}, {'stock_id': 2, 'quantity': 1, 'shown_price': '99.99'}]})])
        self.assertEqual(self.shop.sales[0]['total'], 600.99)
        r, body = self.get(f'{P}/sales/1')
        for text in ('Brake pad 1', '2 x Rs. 250.50, warranty 6 months', 'Rs. 501.00', 'Rs. 600.99'):
            self.assertIn(text, body)

    def test_bad_quantities_refused(self):
        self.seller()
        for quantity in (0, -1, '0', '-3', 1.5, '1.5', '', None, True, 'x', '1e3'):
            r, _ = self.sell_parts((1, quantity, '250.50'))
            self.assertIn('Line 1: the quantity must be a whole number of at least 1.', self.text(r), repr(quantity))
        self.assertEqual(self.rpc_calls('create_my_parts_sale'), [])
        r, _ = self.sell_parts((1, 6, '250.50'))
        self.assertIn('Only 5 of Brake pad 1 in stock (requested 6).', self.text(r))
        self.assertEqual(self.shop.sales, [])

    def test_changed_price_refused_and_extra_fields_dropped(self):
        self.seller()
        r, _ = self.sell_parts((1, 1, '1.00'))
        self.assertIn('The price of Brake pad 1 is Rs. 250.50. Check the total, then save again.', self.text(r))
        items = [{'stock_id': 1, 'quantity': 1, 'shown_price': '250.50', 'unit_price': 1, 'employee_id': 9}]
        self.post(f'{PARTS}/new', {'customer_id': '1', 'items_json': json.dumps(items), 'employee_id': '9'})
        self.assertEqual(set(self.backend.data['user-1'].rpc_calls[-1][1]['p_items'][0]), {'stock_id', 'quantity', 'shown_price'})
        self.assertEqual((self.shop.sales[0]['employee_id'], self.shop.sales[0]['total']), (20, 250.5))

    def test_unreadable_lines(self):
        self.seller()
        for text, message in (('', sl.PARTS_REQUIRED), ('[]', sl.PARTS_REQUIRED), ('{', sl.PARTS_UNREADABLE),
                              ('{}', sl.PARTS_UNREADABLE), ('[1]', sl.PARTS_UNREADABLE), ('null', sl.PARTS_UNREADABLE),
                              ('[{}]', 'Line 1: choose a spare part.'), (json.dumps([{}] * 51), 'at most 50 spare-part lines'),
                              ('[{"stock_id":1,"quantity":1}]', 'Line 1: the price is missing.')):
            r, _ = self.post(f'{PARTS}/new', {'customer_id': '1', 'items_json': text})
            self.assertIn(message, self.text(r), text)
        self.assertEqual(self.rpc_calls('create_my_parts_sale'), [])

    def test_same_part_twice_and_unknown_part(self):
        self.seller()
        self.assertIn('Combine them into one line.', self.text(self.sell_parts((1, 1, '250.50'), (1, 1, '250.50'))[0]))
        self.assertIn('One of the parts no longer exists.', self.text(self.sell_parts((77, 1, '5.00'))[0]))

    def test_double_submit(self):
        self.seller()
        self.sell_parts((1, 1, '250.50'))
        r, flashes = self.sell_parts((1, 1, '250.50'))
        self.assertTrue(r.headers['Location'].endswith(PARTS))
        self.assertEqual(flashes, [sl.DUPLICATE_SALE_MSG])
        self.assertEqual(len(self.shop.sales), 1)


class CustomerTests(SalesBase):
    def add(self, header=True, **changes):
        return self.client.post(f'{P}/sales/customers/add', json=dict(WALK_IN, **changes),
                                headers={'X-Requested-With': 'XMLHttpRequest'} if header else {})

    def test_search(self):
        self.seller()
        r = self.client.get(f'{P}/sales/customers?q=alice')
        self.assertEqual(r.get_json(), [{'id': 1, 'name': 'Alice Martin', 'nic': 'A123', 'phone': '57001111',
                                         'label': 'Alice Martin (NIC A123, 57001111)'}])
        self.assertEqual(self.client.get(f'{P}/sales/customers?q=a').get_json(), [])
        self.assertEqual(self.client.get(f'{P}/sales/customers').get_json(), [])
        self.backend.rpc_errors['search_sale_customers'] = 'boom'
        self.assertEqual(self.client.get(f'{P}/sales/customers?q=alice').status_code, 500)

    def test_add_walk_in(self):
        self.seller()
        body = self.add(FirstName='  Bob ').get_json()
        self.assertEqual((body['ok'], body['customer']['id'], body['customer']['name']), (True, 3, 'Bob Lee'))
        self.assertNotIn('warning', body)
        params = self.backend.data['user-1'].rpc_calls[-1][1]
        self.assertEqual((params['p_first_name'], params['p_home_number'], params['p_town']), ('Bob', None, 'Curepipe'))
        self.assertEqual(self.add(NIC='Z1', PhoneNumber='1', Email='ALICE@mail.mu').get_json()['warning'], sl.CUSTOMER_EMAIL_WARNING)

    def test_admin_rules_and_messages(self):
        self.seller()
        r = self.add(FirstName='', Email='nope', NIC='x' * 21)
        self.assertEqual((r.status_code, r.get_json()['errors']), (400, {
            'FirstName': 'First name is required.', 'Email': 'Please enter a valid email address.',
            'NIC': 'NIC must not exceed 20 characters.'}))
        self.assertEqual(self.client.post(f'{P}/sales/customers/add', json=[1],
                                          headers={'X-Requested-With': 'XMLHttpRequest'}).status_code, 400)
        self.assertEqual(self.rpc_calls('add_sale_customer'), [])

    def test_duplicates_offer_the_existing_customer(self):
        self.seller()
        for change, field in (({'NIC': 'A123'}, 'NIC'), ({'PhoneNumber': '57001111'}, 'PhoneNumber')):
            r = self.add(**change)
            self.assertEqual(r.status_code, 409)
            self.assertEqual((r.get_json()['duplicate']['id'], r.get_json()['duplicate']['field']), (1, field))
        self.backend.rpc_errors['search_sale_customers'] = 'boom'
        self.assertEqual(self.add(NIC='A123').get_json()['errors'], {'NIC': 'A customer with this NIC number already exists.'})
        self.assertEqual(len(self.shop.customers), 2)

    def test_header_needed_and_unknown_error(self):
        self.seller()
        self.assertEqual(self.add(header=False).status_code, 400)
        self.assertEqual(self.rpc_calls('add_sale_customer'), [])
        self.backend.rpc_errors['add_sale_customer'] = 'boom'
        r = self.add()
        self.assertEqual((r.status_code, r.get_json()['errors']), (500, {'form': sl.CUSTOMER_ADD_FAILED}))


class PaymentTests(SalesBase):
    def setUp(self):
        super().setUp()
        self.shop.add_sale(20)
        self.shop.add_sale(21)
        self.seller()

    def options(self, sale_id=1):
        body = self.get(f'{P}/sales/{sale_id}')[1]
        block = body[body.index('name="type"'):]
        return re.findall(r'<option value="([^"]+)"', block[:block.index('</select>')])

    def test_deposit_instalment_then_full(self):
        self.assertEqual(self.options(), ['Full Payment', 'Deposit'])
        self.assertEqual(self.pay(1, 'Deposit', '200', '1000.00')[1], ['Payment recorded. Rs. 800.00 is left to pay.'])
        self.assertEqual(self.options(), ['Full Payment', 'Instalment'])
        self.pay(1, 'Instalment', '300.50', '800.00', 'Card')
        self.assertEqual(self.pay(1, 'Full Payment', '499.50', '499.50')[1], ['Payment recorded. This sale is fully paid.'])
        body = self.get(f'{P}/sales/1')[1]
        self.assertNotIn('Record a Payment', body)
        self.assertEqual([p['amount'] for p in self.shop.payments], [200.0, 300.5, 499.5])
        self.assertEqual(self.backend.data['user-1'].rpc_calls[0], ('record_my_sale_payment', {
            'p_sale_id': 1, 'p_type': 'Deposit', 'p_method': 'Cash', 'p_amount': '200.00', 'p_shown_balance': '1000.00'}))
        self.assert_shared_client_untouched()

    def test_refused_payments(self):
        for kind, amount, message in (
                ('Instalment', '100', 'Record the deposit first.'),
                ('Full Payment', '900', 'A full payment must settle the remaining balance of Rs. 1,000.00.'),
                ('Full Payment', '1100', 'A full payment must settle the remaining balance of Rs. 1,000.00.'),
                ('Deposit', '1000', 'A deposit must be less than the total of Rs. 1,000.00.')):
            r, _ = self.pay(1, kind, amount, '1000.00')
            self.assertEqual(r.status_code, 200)
            self.assertIn(message, self.text(r))
        self.assertEqual(self.shop.payments, [])
        self.shop.add_payment(1, 100)
        self.assertIn('Amount paid exceeds the remaining balance of Rs. 900.00', self.text(self.pay(1, 'Instalment', '900.01', '900.00')[0]))
        self.assertIn('A deposit can only be the first payment', self.text(self.pay(1, 'Deposit', '10', '900.00')[0]))
        self.assertEqual(len(self.shop.payments), 1)

    def test_bad_form_values(self):
        for amount in ('', '0', '-5', 'x', '1.234', 'nan', 'inf', '1e99'):
            r, _ = self.pay(1, 'Deposit', amount, '1000.00')
            self.assertIn('Amount paid must be a number greater than 0', self.text(r), amount)
        self.assertIn('Please select a valid payment method.', self.text(self.pay(1, 'Deposit', '5', '1000.00', 'Online')[0]))
        self.assertIn('Please select a valid payment type.', self.text(self.pay(1, 'Refund', '5', '1000.00')[0]))
        self.assertEqual(self.rpc_calls('record_my_sale_payment'), [])

    def test_double_submit_saves_one_payment(self):
        self.pay(1, 'Deposit', '200', '1000.00')
        r, flashes = self.pay(1, 'Deposit', '200', '1000.00')
        self.assertTrue(r.headers['Location'].endswith(f'{P}/sales/1'))
        self.assertEqual(flashes, [sl.BALANCE_CHANGED_MSG])
        self.pay(1, 'Full Payment', '800', '800.00')
        self.assertEqual(self.pay(1, 'Full Payment', '800', '800.00')[1], ['This sale is already fully paid.'])
        self.assertEqual(len(self.shop.payments), 2)

    def test_missing_balance_is_refused(self):
        self.assertEqual(self.pay(1, 'Deposit', '200', '')[1], [sl.BALANCE_CHANGED_MSG])
        self.assertEqual(self.shop.payments, [])

    def test_colleagues_sale(self):
        for sale_id in (2, 99):
            r = self.client.get(f'{P}/sales/{sale_id}')
            self.assertTrue(r.headers['Location'].endswith(HOME))
            with self.client.session_transaction() as s:
                self.assertEqual([m for _, m in s.pop('_flashes')], [f'Sale {sale_id} was not found in your sales.'])
            r, flashes = self.pay(sale_id, 'Full Payment', '1000', '1000.00')
            self.assertTrue(r.headers['Location'].endswith(HOME))
            self.assertEqual(flashes, [f'Sale {sale_id} was not found in your sales.'])
        self.assertEqual(self.shop.payments, [])

    def test_stock_gone_before_the_first_payment(self):
        self.backend.rpc_errors['record_my_sale_payment'] = SalesError(
            'Payment not recorded: only 1 of Brake pad in stock, this sale needs 2. Delete this sale and record it again.')
        r, flashes = self.pay(1, 'Full Payment', '1000', '1000.00')
        self.assertEqual(flashes, ['Payment not recorded: only 1 of Brake pad in stock, this sale needs 2.',
                                   sl.STOCK_REFUSED_ADVICE])

    def test_no_clear_answer(self):
        self.backend.rpc_errors['record_my_sale_payment'] = 'connection reset'
        self.assertEqual(self.pay(1, 'Deposit', '200', '1000.00')[1], [sl.PAYMENT_UNKNOWN_MSG])
        del self.backend.rpc_errors['record_my_sale_payment']
        self.backend.rpc_results['record_my_sale_payment'] = None
        self.assertEqual(self.pay(1, 'Deposit', '200', '1000.00')[1], [sl.PAYMENT_UNKNOWN_MSG])

    def test_online_deposit_allows_instalments(self):
        self.assertEqual(sl.allowed_types([{'payment_type': 'Full Payment', 'payment_method': 'Online'}]),
                         ('Full Payment', 'Instalment'))

    def test_payments_address_opened_directly(self):
        r = self.client.get(f'{P}/sales/1/payments')
        self.assertTrue(r.headers['Location'].endswith(f'{P}/sales/1'))

    def test_view_failure(self):
        self.backend.fail_views.add('my_sale_payments')
        r, body = self.get(f'{P}/sales/1')
        self.assertTrue(r.headers['Location'].endswith(HOME))


class ContractTests(SalesBase):
    def test_every_database_error_has_a_message(self):
        codes = {c for c in re.findall(r"RAISE EXCEPTION '([A-Z_]+)'", SQL)}
        self.assertGreater(len(codes), 25)
        self.assertTrue(codes <= set(svc.ERROR_CODES), codes - set(svc.ERROR_CODES))
        handled = (set(sl.SHIFT_MESSAGES) | set(sl.SALE_ERRORS) | set(sl.PAYMENT_ERRORS) | set(sl.DUPLICATE_CUSTOMERS)
                   | {'DUPLICATE_SALE', 'SALE_NOT_FOUND', 'ALREADY_PAID', 'BALANCE_CHANGED', 'INVALID_CUSTOMER'})
        self.assertEqual(codes - handled, set())
        for code in codes:
            self.assertEqual(svc.error_code(SalesError(code)), code)

    def test_parameters_match_the_functions(self):
        self.shop.add_sale(20)
        self.seller()
        self.sell_bike()
        self.sell_parts((1, 1, '250.50'))
        self.pay(1, 'Deposit', '5', '1000.00')
        self.client.get(f'{P}/sales/customers?q=al')
        self.client.post(f'{P}/sales/customers/add', json=WALK_IN, headers={'X-Requested-With': 'XMLHttpRequest'})
        calls = dict(self.backend.data['user-1'].rpc_calls)
        self.assertEqual(set(calls), set(RPCS))
        for name, params in calls.items():
            signature = re.search(rf'CREATE OR REPLACE FUNCTION public\.{name}\s*\((.*?)\)\s*RETURNS', SQL, re.S).group(1)
            self.assertEqual(set(re.findall(r'\b(p_\w+)', signature)), set(params), name)

    def test_every_form_sends_once_and_asks_first(self):
        self.shop.add_sale(20)
        self.seller()
        for path in (f'{BIKES}/new', f'{PARTS}/new', f'{P}/sales/1'):
            body = self.get(path)[1]
            main = body[body.index('<main'):body.index('</main>')]
            form = re.search(r'<form method="POST".*?>', main, re.S).group(0)
            self.assertIn('data-ep-once', form, path)
            self.assertIn('data-ep-confirm="Save this', form, path)

    def test_no_audit_labels_or_long_dashes(self):
        self.shop.add_sale(20)
        self.seller()
        for path in (BIKES, f'{BIKES}/new', f'{PARTS}/new', f'{P}/sales/1'):
            body = self.get(path)[1]
            for label in AUDIT_LABELS:
                self.assertNotIn(label, body)
        T = 'app/templates/employee_portal/'
        for path in ('app/modules/employee_portal/sales.py', 'app/modules/employee_portal/sales_routes.py',
                     'app/modules/employee_portal/decorators.py', 'app/static/js/employee_sale_parts.js',
                     T + 'sales.html', T + 'sale_view.html', T + 'sale_new_motorbikes.html', T + 'sale_new_parts.html',
                     T + '_customer_picker.html', T + 'dashboard.html', 'tests/test_employee_sales.py',
                     'tests/employee_sales_fake.py', 'tests/employee_sales_mutate.py'):
            text = open(os.path.join(REPO, path), encoding='utf-8').read()
            self.assertFalse({chr(0x2013), chr(0x2014)} & set(text), path)


if __name__ == '__main__':
    unittest.main()
