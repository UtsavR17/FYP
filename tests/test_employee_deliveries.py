"""
Task 66: Employee Portal Deliveries page (delivery staff mark orders as delivered).

Uses the fake portal backend. The database rules themselves (who sees the view, refunds, two
people pressing at once) are checked by tests/task66_sql_check.mjs.

Run from the repo root:  venv/Scripts/python -W ignore tests/test_employee_deliveries.py
"""
import os
import re
import unittest

from harness import REPO
from test_employee_portal import AUDIT_LABELS, P, PortalBase, profile

PAGE = f'{P}/deliveries'
REFUSED = 'The Deliveries page is only available to delivery staff.'
VIEW_COLUMNS = {'order_id', 'customer_name', 'delivery_street', 'delivery_town', 'delivery_post_code',
                'delivery_phone', 'estimated_date', 'items'}


def order(order_id, **kw):
    row = {'order_id': order_id, 'customer_name': 'Alice M.', 'delivery_street': '12 Royal Road',
           'delivery_town': 'Curepipe', 'delivery_post_code': '74213', 'delivery_phone': '+230 5700 1234',
           'estimated_date': '2026-12-24', 'items': 'Brake pad x2, Chain x1'}
    row.update(kw)
    return row


class DeliveryBase(PortalBase):
    def add_driver(self, orders=(), role='Delivery'):
        user = dict(profile(9, False, 'Dan', 'Driver', 150), role_name=role)
        return self.backend.add_user('dan@shop.mu', profile=user, delivery_orders=list(orders))

    def driver(self, *orders, **kw):
        self.add_driver(orders, **kw)
        self.login('dan@shop.mu')

    def deliver(self, order_id):
        return self.post(f'{PAGE}/{order_id}/delivered')

    def left(self):
        return [o['order_id'] for o in self.backend.view('user-1', 'delivery_orders')]


class ListTests(DeliveryBase):
    def test_every_order_oldest_first(self):
        self.driver(order(31), order(12), order(25))
        r, body = self.get(PAGE)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(re.findall(r'ep-delivery-title">Order (\d+)<', body), ['12', '25', '31'])
        self.assertIn('<span class="record-count-badge">3</span>', body)
        self.assert_shared_client_untouched()

    def test_order_details(self):
        self.driver(order(12))
        r, body = self.get(PAGE)
        for text in ('Alice M.', '12 Royal Road, Curepipe, 74213', 'Brake pad x2, Chain x1', 'Expected 24 Dec 2026'):
            self.assertIn(text, body)
        self.assertIn('href="tel:+23057001234">+230 5700 1234</a>', body)

    def test_missing_details(self):
        self.driver(order(12, customer_name=None, delivery_street=None, delivery_town='Curepipe',
                          delivery_post_code=None, delivery_phone=None, estimated_date=None, items=None))
        r, body = self.get(PAGE)
        self.assertEqual(r.status_code, 200)
        self.assertIn('<span>Curepipe</span>', body)
        self.assertIn('No phone given', body)
        self.assertNotIn('href="tel:', body)
        self.assertNotIn('Expected', body)
        self.assertNotIn('None', body)

    def test_customer_text_is_escaped(self):
        self.driver(order(12, customer_name='<b>"x"</b>', delivery_street='<script>alert(1)</script>'))
        raw = self.client.get(PAGE).get_data(as_text=True)
        self.assertNotIn('<script>alert(1)', raw)
        self.assertNotIn('<b>"x"', raw)

    def test_empty_list(self):
        self.driver()
        r, body = self.get(PAGE)
        self.assertIn('There are no orders out for delivery right now.', body)

    def test_load_failure_is_not_shown_as_an_empty_list(self):
        self.driver(order(12))
        self.backend.fail_views.add('delivery_orders')
        r, body = self.get(PAGE)
        self.assertEqual(r.status_code, 200)
        self.assertIn('The deliveries could not be loaded. Please refresh the page.', body)
        self.assertNotIn('There are no orders out for delivery', body)

    def test_only_the_columns_of_the_view_are_read(self):
        self.driver(order(12))
        self.get(PAGE)
        columns = [c for view, c in self.backend.selects if view == 'delivery_orders']
        self.assertEqual([{c.strip() for c in text.split(',')} for text in columns], [VIEW_COLUMNS])
        sql = open(os.path.join(REPO, 'docs', 'Task66_Schema_Changes.sql'), encoding='utf-8').read()
        view = sql[sql.index('CREATE OR REPLACE VIEW public.delivery_orders'):]
        view = view[:view.index('FROM public."Online_Order" o\n')]
        self.assertEqual(set(re.findall(r'AS ([a-z_]+)(?:,|\n)', view)), VIEW_COLUMNS)


class ButtonTests(DeliveryBase):
    def test_one_button_per_order_with_a_confirm_step(self):
        self.driver(order(12), order(25))
        r, body = self.get(PAGE)
        main = body[body.index('<main'):body.index('</main>')]
        self.assertEqual(main.count('<button'), 2)
        for n in (12, 25):
            form = main[main.index(f'action="{PAGE}/{n}/delivered"'):]
            form = form[:form.index('</form>')]
            self.assertIn('data-ep-once', form)
            self.assertIn(f'data-ep-confirm="Mark order {n} for Alice M. as delivered?', form)

    def test_delivered(self):
        self.driver(order(12), order(25))
        r, flashes = self.deliver(12)
        self.assertTrue(r.headers['Location'].endswith(PAGE))
        self.assertEqual(flashes, ['Order 12 was marked as delivered.'])
        self.assertEqual(self.left(), [25])
        self.assertEqual(len(self.rpc_calls('mark_order_delivered')), 1)
        self.assertEqual(self.backend.data['user-1'].rpc_calls, [('mark_order_delivered', {'p_order_id': 12})])
        self.assert_shared_client_untouched()

    def test_already_delivered(self):
        """Two employees press Delivered, or a stale page: a message, never an error page."""
        self.driver(order(12))
        self.deliver(12)
        r, body = self.follow(f'{PAGE}/12/delivered')
        self.assertEqual(r.status_code, 200)
        self.assertIn('Order 12 was already marked as delivered or its status has changed. Nothing was changed.', body)
        self.assertNotIn('Order 12 was marked as delivered.', body)

    def test_every_database_error_has_its_message(self):
        self.driver(order(12))
        for code, text in (
                ('ORDER_REFUNDED', 'Order 12 was fully refunded. Do not hand over the goods: '
                                   'bring them back to the shop.'),
                ('NOT_OUT_FOR_DELIVERY', 'Order 12 was already marked as delivered or its status has changed. '
                                         'Nothing was changed.'),
                ('ORDER_NOT_FOUND', 'Order 12 was not found.'),
                ('NOT_DELIVERY_STAFF', 'Only delivery staff can mark orders as delivered.'),
                ('NOT_EMPLOYEE', 'This login is not linked to an employee account.'),
                ('connection reset', 'Order 12 could not be confirmed as delivered. '
                                     'If it is still in the list, please try again.')):
            self.backend.rpc_errors['mark_order_delivered'] = code
            r, flashes = self.deliver(12)
            self.assertEqual(r.status_code, 302, code)
            self.assertEqual(flashes, [text], code)
        self.assertEqual(self.left(), [12])

    def test_no_clear_answer_is_not_a_success(self):
        self.driver(order(12))
        for answer in (None, False):
            self.backend.rpc_results['mark_order_delivered'] = answer
            r, flashes = self.deliver(12)
            self.assertIn('could not be confirmed as delivered', flashes[0])

    def test_post_only_and_integer_ids(self):
        self.driver(order(12))
        self.assertEqual(self.client.get(f'{PAGE}/12/delivered').status_code, 405)
        self.assertEqual(self.client.post(f'{PAGE}/abc/delivered').status_code, 404)
        self.assertEqual(self.client.post(PAGE).status_code, 405)
        self.assertEqual(self.rpc_calls('mark_order_delivered'), [])


class AccessTests(DeliveryBase):
    def test_link_only_for_the_delivery_role(self):
        self.driver()
        r, body = self.get(f'{P}/')
        self.assertIn(f'href="{PAGE}"', body)
        self.assertNotIn(f'href="{P}/jobs"', body)

    def test_role_name_matches_like_the_database(self):
        self.driver(order(12), role=' DELIVERY ')
        r, body = self.get(PAGE)
        self.assertIn('Order 12', body)

    def test_other_roles_refused_on_the_server(self):
        self.add_mechanic(delivery_orders=[order(12)])
        self.add_clerk(delivery_orders=[order(12)])
        self.add_driver([order(12)], role='Delivery Manager')
        self.backend.add_user('nora@shop.mu', profile=dict(profile(10, False), role_name=None),
                              delivery_orders=[order(12)])
        for email in ('mia@shop.mu', 'carl@shop.mu', 'dan@shop.mu', 'nora@shop.mu'):
            self.login(email)
            r, body = self.get(f'{P}/')
            self.assertNotIn('Deliveries', body, email)
            r = self.client.get(PAGE)
            self.assertTrue(r.headers['Location'].endswith(f'{P}/'), email)
            r, flashes = self.deliver(12)
            self.assertTrue(r.headers['Location'].endswith(f'{P}/'), email)
            self.assertIn(REFUSED, flashes, email)
            self.client.post(f'{P}/logout')
        self.assertEqual(self.rpc_calls('mark_order_delivered'), [])
        self.assertNotIn('delivery_orders', [c[2] for c in self.backend.calls])

    def test_anonymous_and_other_sessions_go_to_login(self):
        with self.client.session_transaction() as s:
            s['access_token'] = 'admin'
            s['supplier_access_token'] = 'supplier'
        for r in (self.client.get(PAGE), self.client.post(f'{PAGE}/12/delivered')):
            self.assertIn(f'{P}/login', r.headers['Location'])
        self.assertEqual(self.backend.calls, [])

    def test_no_audit_labels(self):
        self.driver(order(12))
        r, body = self.get(PAGE)
        for label in AUDIT_LABELS:
            self.assertNotIn(label, body)

    def test_no_long_dashes(self):
        for path in ('app/templates/employee_portal/deliveries.html', 'app/modules/employee_portal/routes.py',
                     'app/modules/employee_portal/services.py', 'app/modules/employee_portal/decorators.py',
                     'tests/test_employee_deliveries.py', 'tests/employee_deliveries_mutate.py'):
            text = open(os.path.join(REPO, path), encoding='utf-8').read()
            self.assertFalse({chr(0x2013), chr(0x2014)} & set(text), path)


if __name__ == '__main__':
    unittest.main()
