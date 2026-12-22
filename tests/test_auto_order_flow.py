"""
Automatic order flow after payment (Task 66): the Admin Panel side, with the Flask test client and
the in-memory fake (no database, no network).

  Wording     the order view and list explain the automatic flow with the limit read from the
              database function auto_delivery_limit(); until the SQL is run (function missing) the
              manual workflow wording stays; the limit is asked for once, then cached
  Delivered   a Completed home delivery is shown as "Delivered"; the stored value stays Completed;
              pickup orders and reservations keep "Completed"
  Buttons     staff can still move an order of Rs 5,000 or more by hand; cancelling is unchanged
  SQL file    docs/Task66_Schema_Changes.sql: the limit is in one place, names match the code

The database rules (trigger, view, function) are tested on a local Postgres by
tests/task66_sql_check.mjs, not here: the fake has no triggers.

Run from the repo root:  venv/Scripts/python -W ignore tests/test_auto_order_flow.py
"""
import os
import re
import unittest
from unittest import mock

from harness import REPO, Base, url
import fixtures_ids  # noqa: E402

from app.modules.online_order import auto_flow  # noqa: E402
from app.modules.online_order import routes as oo  # noqa: E402

EM, EN = chr(0x2014), chr(0x2013)

# id: (status, fulfilment, total)
ORDERS = {
    101: ('Paid', 'Delivery', 4999.99),
    102: ('Paid', 'Delivery', 5000),
    103: ('Paid', 'Delivery', 5000.01),
    104: ('Processing', 'Delivery', 9000),
    105: ('Out for Delivery', 'Delivery', 900),
    106: ('Out for Delivery', 'Delivery', 9000),
    107: ('Completed', 'Delivery', 900),
    108: ('Ready for Pickup', 'Pickup', 150),
    109: ('Ready for Pickup', 'Pickup', 12000),
    110: ('Paid', 'Pickup', 150),
    111: ('Completed', 'Pickup', 150),
    112: ('Pending Payment', 'Delivery', 900),
    113: ('Cancelled', 'Delivery', 900),
}
RESERVED, COLLECTED = 120, 121


def tables():
    t = fixtures_ids.tables()
    t['Online_Order'] = [
        {'OrderID': i, 'OrderDate': '2026-12-22', 'Customer_CustomerID': 1, 'Status': status,
         'FulfilmentMethod': method, 'OrderType': 'Parts', 'TotalAmount': total, 'Sale_SaleID': None,
         'PaidAt': None if status == 'Pending Payment' else '2026-12-22T06:00:00+00:00'}
        for i, (status, method, total) in ORDERS.items()
    ] + [
        {'OrderID': i, 'OrderDate': '2026-12-22', 'Customer_CustomerID': 1, 'Status': status,
         'FulfilmentMethod': 'Pickup', 'OrderType': 'Reservation', 'TotalAmount': 100,
         'BikeDescription': 'Honda CB', 'BikePrice': 1000, 'ReservedUntil': '2099-01-01',
         'Sale_SaleID': None, 'PaidAt': '2026-12-22T06:00:00+00:00'}
        for i, status in ((RESERVED, 'Paid'), (COLLECTED, 'Completed'))
    ]
    t['Online_Order_Item'] = []
    t['Payment'] = []
    return t


def flat(text):
    return re.sub(r'\s+', ' ', text)


class FlowBase(Base):
    tables = staticmethod(tables)
    installed = True

    def setUp(self):
        super().setUp()
        self.addCleanup(auto_flow._cache.update, value=None, until=0.0)
        auto_flow._cache.update(value=None, until=0.0)
        if self.installed:
            self.db.rpc_handlers['auto_delivery_limit'] = lambda db, p: 5000

    def view(self, order_id):
        r, body = self.get(url('online_order.view', order_id=order_id))
        self.assertEqual(r.status_code, 200)
        return flat(body)

    def hint(self, order_id):
        """The text under the action buttons."""
        body = self.view(order_id)
        start = body.index('Actions</p>')
        return body[start:body.index('Order Summary', start)]

    def badge(self, order_id):
        return re.search(r'<span class="po-status-badge oo-status-\w+">([^<]+)</span>', self.view(order_id)).group(1)

    def list_page(self, **args):
        r, body = self.get(url('online_order.index', **args))
        self.assertEqual(r.status_code, 200)
        return flat(body)

    def limit_calls(self):
        return [c for c in self.db.rpc_calls if c[0] == 'auto_delivery_limit']


class ViewWording(FlowBase):
    def test_delivery_at_or_over_the_limit_is_for_staff(self):
        for order_id in (102, 103, 104):
            hint = self.hint(order_id)
            self.assertIn('Delivery orders of Rs. 5,000 or more are handled by staff: Paid, Processing, '
                          'Out for Delivery, Delivered.', hint)
            self.assertNotIn('automatically', hint)

    def test_paid_delivery_under_the_limit_says_it_was_not_moved(self):
        hint = self.hint(101)
        self.assertIn('Delivery orders under Rs. 5,000 now go to Out for Delivery automatically', hint)
        self.assertIn('Move it by hand', hint)
        self.assertNotIn('handled by staff', hint)

    def test_out_for_delivery(self):
        for order_id in (105, 106):
            hint = self.hint(order_id)
            self.assertIn('A delivery employee marks the order Delivered in the Employee Portal.', hint)
            self.assertIn('It can no longer be cancelled here.', hint)

    def test_ready_for_pickup_at_any_amount(self):
        for order_id in (108, 109):
            hint = self.hint(order_id)
            self.assertIn('Pickup orders go to Ready for Pickup automatically when they are paid.', hint)
            self.assertIn('Mark the order Completed when the customer collects it.', hint)
            self.assertNotIn('Delivered', hint)

    def test_paid_pickup_says_it_was_not_moved(self):
        self.assertIn('but this one did not. Move it by hand: Paid, Processing, Ready for Pickup, Completed.',
                      self.hint(110))

    def test_unpaid_wording_unchanged(self):
        self.assertIn('Unpaid orders are also cancelled automatically when the payment page expires.', self.hint(112))

    def test_reservation_wording_unchanged(self):
        hint = self.hint(RESERVED)
        self.assertIn('Workflow: Paid (deposit received, motorbike held)', hint)
        self.assertNotIn('Ready for Pickup', hint)
        self.assertEqual(self.limit_calls(), [])

    def test_finished_orders_show_no_actions_and_do_not_ask_for_the_limit(self):
        for order_id in (107, 111, 113):
            self.assertNotIn('Actions</p>', self.view(order_id))
        self.assertEqual(self.limit_calls(), [])

    def test_another_limit_changes_the_wording(self):
        self.db.rpc_handlers['auto_delivery_limit'] = lambda db, p: 7500.5
        self.assertIn('Delivery orders under Rs. 7,500.50 now go', self.hint(102))


class NotInstalledYet(FlowBase):
    """Before the user runs the SQL: no handler, so the rpc raises like a missing function."""
    installed = False

    def test_manual_wording_stays(self):
        for order_id in (101, 102, 105):
            self.assertIn('Workflow: Paid, Processing, Out for Delivery, Delivered.', self.hint(order_id))
        for order_id in (108, 110):
            self.assertIn('Workflow: Paid, Processing, Ready for Pickup, Completed.', self.hint(order_id))

    def test_list_has_no_automatic_line(self):
        body = self.list_page()
        self.assertNotIn('automatically', body)
        self.assertIn('Online Orders', body)


class LimitCache(FlowBase):
    def test_asked_once_then_cached(self):
        self.list_page()
        self.view(102)
        self.view(105)
        self.assertEqual(len(self.limit_calls()), 1)

    def test_asked_again_after_the_cache_time(self):
        with mock.patch.object(auto_flow.time, 'monotonic', return_value=1000.0):
            self.view(102)
        with mock.patch.object(auto_flow.time, 'monotonic', return_value=1000.0 + 599):
            self.view(102)
        self.assertEqual(len(self.limit_calls()), 1)
        with mock.patch.object(auto_flow.time, 'monotonic', return_value=1000.0 + 600):
            self.view(102)
        self.assertEqual(len(self.limit_calls()), 2)

    def test_a_failure_is_asked_again_after_a_minute(self):
        self.db.rpc_handlers.clear()
        with mock.patch.object(auto_flow.time, 'monotonic', return_value=1000.0):
            self.assertIn('Workflow: Paid', self.hint(102))
        self.db.rpc_handlers['auto_delivery_limit'] = lambda db, p: 5000
        with mock.patch.object(auto_flow.time, 'monotonic', return_value=1059.0):
            self.assertIn('Workflow: Paid', self.hint(102))
        with mock.patch.object(auto_flow.time, 'monotonic', return_value=1060.0):
            self.assertIn('handled by staff', self.hint(102))

    def test_a_failure_clears_an_old_limit(self):
        with mock.patch.object(auto_flow.time, 'monotonic', return_value=1000.0):
            self.assertIn('handled by staff', self.hint(102))
        self.db.rpc_handlers.clear()     # the SQL was rolled back
        with mock.patch.object(auto_flow.time, 'monotonic', return_value=2000.0):
            self.assertIn('Workflow: Paid', self.hint(102))

    def test_an_empty_answer_is_a_failure(self):
        self.db.rpc_handlers['auto_delivery_limit'] = lambda db, p: None
        self.assertIn('Workflow: Paid', self.hint(102))


class DeliveredLabel(FlowBase):
    def test_view_badges(self):
        self.assertEqual(self.badge(107), 'Delivered')
        self.assertEqual(self.badge(111), 'Completed')
        self.assertEqual(self.badge(COLLECTED), 'Completed')
        self.assertEqual(self.badge(105), 'Out for Delivery')

    def test_list_badges(self):
        body = self.list_page(status='Completed')
        labels = re.findall(r'<span class="po-status-badge oo-status-completed">([^<]+)</span>', body)
        self.assertEqual(sorted(labels), ['Completed', 'Completed', 'Delivered'])

    def test_filter_keeps_the_stored_value(self):
        body = self.list_page(status='Completed')
        self.assertIn('<option value="Completed" selected>Completed (or Delivered)</option>', body)
        self.assertNotIn('value="Delivered"', body)

    def test_button_label_and_stored_value(self):
        body = self.view(105)
        self.assertIn('Mark Delivered', body)
        self.assertNotIn('Mark Completed', body)
        self.assertIn('name="new_status" value="Completed"', body)
        self.assertIn('Mark Completed', self.view(108))
        _, _, flashes = self.post(url('online_order.change_status', order_id=105),
                                  {'new_status': 'Completed', 'expected_status': 'Out for Delivery'})
        self.assertEqual(self.rows('Online_Order', OrderID=105)[0]['Status'], 'Completed')
        self.assertTrue(any('is now "Delivered"' in m for m in flashes), flashes)

    def test_delivered_is_not_a_status(self):
        self.assertNotIn('Delivered', oo.STATUSES)
        _, _, flashes = self.post(url('online_order.change_status', order_id=105), {'new_status': 'Delivered'})
        self.assertEqual(self.rows('Online_Order', OrderID=105)[0]['Status'], 'Out for Delivery')
        self.assertIn('Please choose a valid status.', flashes)

    def test_pickup_flash_says_completed(self):
        _, _, flashes = self.post(url('online_order.change_status', order_id=108), {'new_status': 'Completed'})
        self.assertTrue(any('is now "Completed"' in m for m in flashes), flashes)


class ListWording(FlowBase):
    def test_line_explains_the_flow(self):
        body = self.list_page()
        self.assertIn('pickup orders go to Ready for Pickup and deliveries under Rs. 5,000 go to Out for '
                      'Delivery automatically. Paid deliveries of Rs. 5,000 or more wait for staff.', body)


class StaffButtons(FlowBase):
    def move(self, order_id, current, target):
        self.post(url('online_order.change_status', order_id=order_id),
                  {'new_status': target, 'expected_status': current})
        return self.rows('Online_Order', OrderID=order_id)[0]['Status']

    def test_big_delivery_by_hand_to_the_end(self):
        self.assertIn('Start Processing', self.view(102))
        self.assertEqual(self.move(102, 'Paid', 'Processing'), 'Processing')
        self.assertIn('Mark Out for Delivery', self.view(102))
        self.assertEqual(self.move(102, 'Processing', 'Out for Delivery'), 'Out for Delivery')
        self.assertEqual(self.move(102, 'Out for Delivery', 'Completed'), 'Completed')

    def test_paid_orders_still_cancellable(self):
        self.db.rpc_handlers['cancel_paid_online_order'] = lambda db, p: True
        for order_id in (102, 104):
            self.assertIn('Cancel Order', self.view(order_id))
        self.post(url('online_order.cancel', order_id=102), {'expected_status': 'Paid'})
        self.assertIn(('cancel_paid_online_order', {'p_order_id': 102}), self.db.rpc_calls)

    def test_later_orders_still_not_cancellable(self):
        for order_id in (105, 108):
            self.assertNotIn('Cancel Order', self.view(order_id))
            self.post(url('online_order.cancel', order_id=order_id))
            self.assertEqual(self.rows('Online_Order', OrderID=order_id)[0]['Status'], ORDERS[order_id][0])
        self.assertNotIn('cancel_paid_online_order', [c[0] for c in self.db.rpc_calls])

    def test_the_admin_panel_never_moves_an_order_by_itself(self):
        self.list_page()
        for order_id in ORDERS:
            self.view(order_id)
        self.assertEqual(self.db.updates, [])


class SqlFile(unittest.TestCase):
    sql = open(os.path.join(REPO, 'docs', 'Task66_Schema_Changes.sql'), encoding='utf-8').read().replace('\r\n', '\n')
    code = '\n'.join(line.split('--')[0] for line in sql.split('\n'))

    def test_limit_in_one_place(self):
        self.assertEqual(len(re.findall(r'5[, _]?000', self.code.replace('50000000', ''))), 1)
        for name in ('auto_flow.py', 'routes.py'):
            source = open(os.path.join(REPO, 'app', 'modules', 'online_order', name), encoding='utf-8').read()
            source = re.sub(r"'''.*?'''|\"\"\".*?\"\"\"", '', source, flags=re.S)
            self.assertNotRegex(source, r'5[,_]?000')

    def test_names_match_the_code(self):
        self.assertIn(f'CREATE OR REPLACE FUNCTION public.{auto_flow.LIMIT_RPC}()', self.code)
        self.assertIn(f'GRANT EXECUTE ON FUNCTION public.{auto_flow.LIMIT_RPC}()         TO authenticated', self.code)

    def test_statuses_exist_in_the_app(self):
        for status in re.findall(r'"Status" := \'([^\']+)\'', self.code):
            self.assertIn(status, oo.STATUSES)

    def test_no_table_change(self):
        self.assertNotRegex(self.code, r'(?i)\b(ALTER|CREATE|DROP)\s+TABLE\b')


class NoDashes(unittest.TestCase):
    def test_new_and_changed_files(self):
        for path in ('app/modules/online_order/auto_flow.py', 'app/modules/online_order/routes.py',
                     'app/templates/modules/online_order/view.html', 'app/templates/modules/online_order/list.html',
                     'docs/Task66_Schema_Changes.sql', 'tests/test_auto_order_flow.py',
                     'tests/auto_order_flow_mutate.py', 'tests/task66_sql_check.mjs', 'tests/sql/task66_base.sql'):
            text = open(os.path.join(REPO, path), encoding='utf-8').read()
            self.assertFalse(EM in text or EN in text, path)


if __name__ == '__main__':
    unittest.main()
