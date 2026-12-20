"""
Dashboard reads after a dropped connection, with the Flask test client and the in-memory fake
(no database, no network).

  Retry        every dashboard read goes through _reads; execute() is retried once after
               httpx.ReadError, WriteError, RemoteProtocolError or ConnectError, never after other
               errors or timeouts; the dashboard_counts RPC is retried too, so one dropped
               connection no longer sends the counts to the slow fallback
  Unavailable  a list whose read failed (upcoming appointments, open purchase orders, low stock,
               recent payments) says it is unavailable instead of looking empty; the Today's
               appointments and Payments received cards show a dash instead of 0 / MUR 0

Run from the repo root:  venv/Scripts/python -W ignore tests/test_dashboard_read_retry.py
"""
import os
import re
import unittest
from datetime import timedelta

import httpx

from harness import REPO, url  # noqa: F401  (harness sets sys.path and REPO)
from test_admin_performance import PerfBase, seed, sql_counts  # noqa: E402

import app.dashboard.routes as dash  # noqa: E402

EM, EN = chr(0x2014), chr(0x2013)
UNAVAILABLE_LIST = 'This list is unavailable right now. Refresh the page to try again.'
RETRYABLE = (httpx.ReadError, httpx.WriteError, httpx.RemoteProtocolError, httpx.ConnectError)

UPCOMING_COLUMNS = 'AppointmentID, Appointment_Date, Appointment_time'
SUMMARY_COLUMNS = 'AppointmentID, Appointment_Date, Status'
OPEN_PO_COLUMNS = 'PurchaseOrderID, ExpectedDate'
RECENT_PAYMENT_COLUMNS = 'PaymentID, PaymentDate, AmountPaid, PaymentType'
MONTH_PAYMENT_COLUMNS = 'PaymentID, AmountPaid'


def tables():
    t = seed()
    future = (dash._today() + timedelta(days=3)).isoformat()
    t['Appointment'].append({'AppointmentID': 4, 'Status': 'Confirmed', 'Employee_EmployeeID': 1,
                             'Appointment_Date': future, 'Appointment_time': '10:00:00',
                             'AppointmentType': 'Service', 'Customer_bike_BikeID': None})
    t['PurchaseOrder'] = [{'PurchaseOrderID': 47, 'Status': 'Pending', 'ExpectedDate': future,
                           'Supplier_SupplierID': 1, 'SupplierStage': 'Sent'}]
    t['Payment'] = [{'PaymentID': 9, 'PaymentDate': dash._today().isoformat(), 'AmountPaid': 250,
                     'PaymentType': 'Deposit', 'Sale_SaleID': 1}]
    return t


class RetryBase(PerfBase):
    tables = staticmethod(tables)

    def setUp(self):
        super().setUp()
        self.db.rpc_handlers['dashboard_counts'] = lambda db, p: sql_counts(db.tables, dash._today().isoformat())

    def fail(self, table, columns, error, times=1):
        """Raise `error` on the next `times` selects of `table` whose columns start with `columns`."""
        left = {'n': times}

        def hook(query):
            if str(query.columns).startswith(columns) and left['n'] > 0:
                left['n'] -= 1
                return error
            return None
        self.db.raise_on[(table, 'select')] = hook

    def selects(self, table, columns):
        return len([e for e in self.db.log if e[0] == table and e[1] == 'select'
                    and str(e[2]).startswith(columns)])

    def card(self, body, heading):
        start = body.index(heading)
        end = body.find('dash-card-footer', start)
        return body[start:end]


# =============================================================================================
# Retry
# =============================================================================================

class ReadRetry(RetryBase):
    def test_dropped_connection_is_retried_and_the_list_shows(self):
        self.fail('Appointment', UPCOMING_COLUMNS, httpx.ReadError('connection dropped'))
        with self.assertLogs('app.dashboard.routes', 'WARNING') as logs:
            r, body = self.get(url('dashboard.index'))
        self.assertEqual(r.status_code, 200)
        self.assertEqual(self.selects('Appointment', UPCOMING_COLUMNS), 2)
        self.assertIn(url('appointment.view', appt_id=4), body)
        self.assertNotIn(UNAVAILABLE_LIST, body)
        self.assertEqual(len([m for m in logs.output if 'retried after a dropped connection (ReadError)' in m]), 1)

    def test_every_retryable_error_is_retried_once(self):
        for error in RETRYABLE:
            self.db.log.clear()
            self.fail('Appointment', UPCOMING_COLUMNS, error('dropped'))
            r, body = self.get(url('dashboard.index'))
            self.assertEqual(self.selects('Appointment', UPCOMING_COLUMNS), 2, error.__name__)
            self.assertIn(url('appointment.view', appt_id=4), body, error.__name__)

    def test_second_failure_is_not_retried_again(self):
        self.fail('Appointment', UPCOMING_COLUMNS, httpx.ReadError('dropped'), times=5)
        r, body = self.get(url('dashboard.index'))
        self.assertEqual(r.status_code, 200)
        self.assertEqual(self.selects('Appointment', UPCOMING_COLUMNS), 2)
        self.assertIn(UNAVAILABLE_LIST, self.card(body, 'Upcoming appointments'))

    def test_other_errors_are_not_retried(self):
        for error in (Exception('permission denied'), httpx.ReadTimeout('slow'), ValueError('bad')):
            self.db.log.clear()
            self.fail('Appointment', UPCOMING_COLUMNS, error)
            self.get(url('dashboard.index'))
            self.assertEqual(self.selects('Appointment', UPCOMING_COLUMNS), 1, type(error).__name__)

    def test_counts_rpc_is_retried_instead_of_falling_back(self):
        calls = {'n': 0}

        def handler(db, params):
            calls['n'] += 1
            if calls['n'] == 1:
                raise httpx.ReadError('dropped')
            return sql_counts(db.tables, dash._today().isoformat())
        self.db.rpc_handlers['dashboard_counts'] = handler
        r, body = self.get(url('dashboard.index'))
        self.assertEqual(calls['n'], 2)
        self.assertEqual([e for e in self.db.log if e[0] == 'Color'], [])     # no fallback queries
        self.assertIn('3 records', body)

    def test_paged_reads_are_retried(self):
        self.fail('Appointment', SUMMARY_COLUMNS, httpx.RemoteProtocolError('dropped'))
        r, body = self.get(url('dashboard.index'))
        self.assertEqual(self.selects('Appointment', SUMMARY_COLUMNS), 2)
        self.assertNotIn('dash-unavailable', body)

    def test_retry_helper_directly(self):
        calls = []

        def execute():
            calls.append(1)
            if len(calls) == 1:
                raise httpx.ConnectError('dropped')
            return 'ok'
        self.assertEqual(dash._execute_read(execute), 'ok')
        self.assertEqual(len(calls), 2)

    def test_builder_wrapper_keeps_chaining_and_values(self):
        wrapped = dash._reads.table('Color').select('*', count='exact').order('ColorID')
        self.assertIsInstance(wrapped, dash._RetryingBuilder)
        self.assertEqual(wrapped.table, 'Color')                     # plain attributes pass through
        self.assertEqual(len(wrapped.execute().data), 3)


class AllDashboardReadsRetry(unittest.TestCase):
    def source(self):
        with open(os.path.join(REPO, 'app', 'dashboard', 'routes.py'), encoding='utf-8') as f:
            return f.read()

    def test_no_direct_client_calls_outside_the_wrapper(self):
        src = self.source()
        body = src[src.index('_reads = _Reads()'):]
        self.assertNotIn('supabase.table(', body)
        self.assertNotIn('supabase.rpc(', body)
        self.assertNotIn('supabase.storage', body)
        self.assertGreaterEqual(body.count('_reads.table('), 20)
        self.assertEqual(body.count("_reads.rpc(COUNTS_RPC)"), 1)

    def test_the_dashboard_never_writes(self):
        src = self.source()
        for op in ('.insert(', '.update(', '.upsert(', '.delete('):
            self.assertNotIn(op, src)

    def test_only_transport_errors_are_retried(self):
        self.assertEqual(set(dash.RETRYABLE_ERRORS), set(RETRYABLE))
        for error in dash.RETRYABLE_ERRORS:
            self.assertFalse(issubclass(error, httpx.TimeoutException), error)


# =============================================================================================
# Unavailable lists and amounts
# =============================================================================================

class UnavailableLists(RetryBase):
    def test_upcoming_appointments(self):
        self.fail('Appointment', UPCOMING_COLUMNS, Exception('db down'))
        with self.assertLogs('app.dashboard.routes', 'WARNING') as logs:
            r, body = self.get(url('dashboard.index'))
        card = self.card(body, 'Upcoming appointments')
        self.assertIn(UNAVAILABLE_LIST, card)
        self.assertNotIn('You are all caught up', card)
        self.assertEqual(len([m for m in logs.output if '"upcoming_appointments" unavailable (Exception)' in m]), 1)

    def test_open_purchase_orders(self):
        self.fail('PurchaseOrder', OPEN_PO_COLUMNS, Exception('db down'))
        r, body = self.get(url('dashboard.index'))
        card = self.card(body, 'Open purchase orders')
        self.assertIn(UNAVAILABLE_LIST, card)
        self.assertNotIn('No open purchase orders.', card)

    def test_low_stock(self):
        self.db.fail_tables.add('Stock')
        r, body = self.get(url('dashboard.index'))
        card = self.card(body, '<!-- Low-stock items -->')
        self.assertIn(UNAVAILABLE_LIST, card)
        self.assertNotIn('Stock levels look healthy', card)

    def test_recent_payments(self):
        self.fail('Payment', RECENT_PAYMENT_COLUMNS, Exception('db down'))
        r, body = self.get(url('dashboard.index'))
        card = self.card(body, 'Recent payments')
        self.assertIn(UNAVAILABLE_LIST, card)
        self.assertNotIn('No payments recorded yet.', card)

    def test_empty_lists_keep_their_normal_message(self):
        for name in ('Appointment', 'PurchaseOrder', 'Payment'):
            self.db.tables[name] = []
        self.db.tables['Stock'] = [{'Stock_ID': 1, 'QOH': 50}]
        r, body = self.get(url('dashboard.index'))
        self.assertNotIn(UNAVAILABLE_LIST, body)
        for message in ('You are all caught up', 'No open purchase orders.',
                        'Stock levels look healthy', 'No payments recorded yet.'):
            self.assertIn(message, body)

    def test_a_job_that_raises_makes_its_list_unavailable(self):
        original = dash._fetch_recent_payments
        dash._fetch_recent_payments = lambda: 1 / 0
        try:
            r, body = self.get(url('dashboard.index'))
        finally:
            dash._fetch_recent_payments = original
        self.assertEqual(r.status_code, 200)
        self.assertIn(UNAVAILABLE_LIST, self.card(body, 'Recent payments'))
        self.assertEqual(body.count(UNAVAILABLE_LIST), 1)


class UnavailableAmounts(RetryBase):
    def kpi(self, body, label):
        m = re.search(re.escape(label) + r'.*?dash-kpi-value([^>]*)>(.*?)</span>\s*</span>', body, re.S)
        self.assertIsNotNone(m, label)
        return m.group(1), m.group(2)

    def test_todays_appointments_dash_not_zero(self):
        self.fail('Appointment', SUMMARY_COLUMNS, Exception('db down'))
        r, body = self.get(url('dashboard.index'))
        attrs, value = self.kpi(body, "Today's appointments")
        self.assertIn('dash-unavailable', attrs)
        self.assertIn('unavailable', value)

    def test_payments_this_month_dash_not_mur_zero(self):
        self.fail('Payment', MONTH_PAYMENT_COLUMNS, Exception('db down'))
        r, body = self.get(url('dashboard.index'))
        attrs, value = self.kpi(body, 'Payments received')
        self.assertIn('dash-unavailable', attrs)
        self.assertNotIn('MUR 0', value)

    def test_amounts_show_normally_when_the_reads_work(self):
        r, body = self.get(url('dashboard.index'))
        attrs, value = self.kpi(body, 'Payments received')
        self.assertNotIn('dash-unavailable', attrs)
        self.assertIn('MUR 250', value)
        attrs, value = self.kpi(body, "Today's appointments")
        self.assertEqual(value.strip(), '0')

    def test_whole_appointments_job_failing_shows_a_dash(self):
        original = dash._get_appointment_summary
        dash._get_appointment_summary = lambda *a: 1 / 0
        try:
            r, body = self.get(url('dashboard.index'))
        finally:
            dash._get_appointment_summary = original
        attrs, _ = self.kpi(body, "Today's appointments")
        self.assertIn('dash-unavailable', attrs)


class NoDashes(unittest.TestCase):
    def test_new_files_have_no_em_or_en_dash(self):
        for rel in ('tests/test_dashboard_read_retry.py', 'tests/dashboard_read_retry_mutate.py'):
            with open(os.path.join(REPO, *rel.split('/')), encoding='utf-8') as f:
                text = f.read()
            self.assertNotIn(EM, text, rel)
            self.assertNotIn(EN, text, rel)


if __name__ == '__main__':
    unittest.main(verbosity=1)
