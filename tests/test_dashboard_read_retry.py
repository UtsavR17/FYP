"""
Supabase reads after a dropped connection (Task 65), with the Flask test client, the in-memory
fake and real supabase-py clients whose network transport is replaced by a stub (no network).

  HTTP/1.1     every Supabase client the app creates uses HTTP/1.1 instead of one shared
               HTTP/2 connection (the cause of the dropped connections, measured in Task 65)
  Retry        one central retry (app/utils/read_retry.py) in the HTTP transport of every
               Supabase client the app creates: a read (GET, HEAD, or a POST to a read-only
               function such as dashboard_counts) that fails with httpx.ReadError, WriteError,
               RemoteProtocolError or ConnectError is sent once more; writes, other errors and
               timeouts are never retried; the retry survives the REST client rebuilds after
               sign-in and sign-out
  Unavailable  a list whose read still failed (upcoming appointments, open purchase orders, low
               stock, recent payments) says it is unavailable instead of looking empty; the
               Today's appointments and Payments received cards show a dash instead of 0 / MUR 0

Run from the repo root:  venv/Scripts/python -W ignore tests/test_dashboard_read_retry.py
"""
import json
import os
import re
import unittest
from datetime import timedelta

import httpx

from harness import REPO, url  # noqa: F401  (harness sets sys.path and REPO)
from test_admin_performance import PerfBase, seed, sql_counts  # noqa: E402

import app.dashboard.routes as dash  # noqa: E402
from app.utils import read_retry as rr  # noqa: E402

EM, EN = chr(0x2014), chr(0x2013)
UNAVAILABLE_LIST = 'This list is unavailable right now. Refresh the page to try again.'
RETRYABLE = (httpx.ReadError, httpx.WriteError, httpx.RemoteProtocolError, httpx.ConnectError)
BASE = 'https://example.supabase.co'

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
# Retry: one central transport for every client
# =============================================================================================

class Stub(httpx.BaseTransport):
    """Fails the first `fails` requests with `error`, then answers 200 with `payload`."""

    def __init__(self, error=None, fails=1, payload=None):
        self.error, self.fails, self.payload = error, fails, payload if payload is not None else []
        self.requests = []

    def handle_request(self, request):
        self.requests.append((request.method, request.url.path))
        if self.error is not None and len(self.requests) <= self.fails:
            raise self.error('dropped', request=request)
        return httpx.Response(200, json=self.payload, request=request,
                              headers={'content-range': '0-0/1'})


def http(stub):
    return httpx.Client(base_url=BASE, transport=rr.ReadRetryTransport(stub))


class TransportRetry(unittest.TestCase):
    def test_get_is_retried_once_and_succeeds(self):
        stub = Stub(httpx.ReadError)
        with self.assertLogs('app.utils.read_retry', 'WARNING') as logs:
            r = http(stub).get('/rest/v1/Color', params={'select': '*', 'secret': 'x'},
                               headers={'Authorization': 'Bearer token-123'})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(len(stub.requests), 2)
        self.assertEqual(len(logs.output), 1)
        self.assertIn('(ReadError): GET /rest/v1/Color', logs.output[0])
        self.assertNotIn('token-123', logs.output[0])
        self.assertNotIn('secret', logs.output[0])

    def test_every_connection_error_is_retried(self):
        for error in RETRYABLE:
            stub = Stub(error)
            self.assertEqual(http(stub).get('/rest/v1/Color').status_code, 200, error.__name__)
            self.assertEqual(len(stub.requests), 2, error.__name__)

    def test_head_is_a_read(self):
        stub = Stub(httpx.ReadError)
        http(stub).head('/rest/v1/Color')
        self.assertEqual(len(stub.requests), 2)

    def test_second_failure_is_raised_not_retried_again(self):
        stub = Stub(httpx.ReadError, fails=5)
        with self.assertRaises(httpx.ReadError):
            http(stub).get('/rest/v1/Color')
        self.assertEqual(len(stub.requests), 2)

    def test_writes_are_never_retried(self):
        for method, path in (('POST', '/rest/v1/Sale'), ('PATCH', '/rest/v1/Sale'),
                             ('PUT', '/auth/v1/admin/users/1'), ('DELETE', '/rest/v1/Sale'),
                             ('POST', '/rest/v1/rpc/record_spare_part_sale'),
                             ('POST', '/rest/v1/rpc/cancel_paid_online_order'),
                             ('POST', '/auth/v1/token'), ('POST', '/auth/v1/logout'),
                             ('POST', '/storage/v1/object/product-images/a.jpg')):
            stub = Stub(httpx.ReadError)
            with self.assertRaises(httpx.ReadError, msg=f'{method} {path}'):
                http(stub).request(method, path, json={})
            self.assertEqual(len(stub.requests), 1, f'{method} {path}')

    def test_read_only_functions_are_retried(self):
        for name in ('dashboard_counts', 'is_staff'):
            stub = Stub(httpx.ReadError, payload={})
            self.assertEqual(http(stub).post(f'/rest/v1/rpc/{name}', json={}).status_code, 200, name)
            self.assertEqual(len(stub.requests), 2, name)

    def test_function_name_must_match_exactly(self):
        for path in ('/rest/v1/rpc/dashboard_counts_reset', '/rest/v1/rpc/not_is_staff',
                     '/rest/v1/dashboard_counts'):
            stub = Stub(httpx.ReadError)
            with self.assertRaises(httpx.ReadError, msg=path):
                http(stub).post(path, json={})
            self.assertEqual(len(stub.requests), 1, path)

    def test_timeouts_and_other_errors_are_not_retried(self):
        for error in (httpx.ReadTimeout, httpx.ConnectTimeout, httpx.PoolTimeout, httpx.ProxyError):
            stub = Stub(error)
            with self.assertRaises(error):
                http(stub).get('/rest/v1/Color')
            self.assertEqual(len(stub.requests), 1, error.__name__)
        self.assertEqual(set(rr.RETRYABLE_ERRORS), set(RETRYABLE))
        for error in rr.RETRYABLE_ERRORS:
            self.assertFalse(issubclass(error, httpx.TimeoutException), error)

    def test_http_errors_are_returned_not_retried(self):
        class Forbidden(Stub):
            def handle_request(self, request):
                self.requests.append(request.method)
                return httpx.Response(403, json={'message': 'denied'}, request=request)
        stub = Forbidden()
        self.assertEqual(http(stub).get('/rest/v1/Color').status_code, 403)
        self.assertEqual(len(stub.requests), 1)

    def test_close_reaches_the_inner_transport(self):
        closed = []

        class Closing(Stub):
            def close(self):
                closed.append(True)
        rr.ReadRetryTransport(Closing()).close()
        self.assertEqual(closed, [True])


class ClientInstall(unittest.TestCase):
    """A real supabase-py client (dummy URL and key), its network replaced by a stub."""

    def client(self):
        from supabase import create_client
        return rr.install_read_retry(create_client(BASE, 'anon.key.value'))

    def stub_rest(self, client, stub):
        client.postgrest.session._transport.inner = stub
        return stub

    def test_select_is_retried_end_to_end(self):
        c = self.client()
        stub = self.stub_rest(c, Stub(httpx.ReadError, payload=[{'ColorID': 1}]))
        self.assertEqual(c.table('Color').select('*').execute().data, [{'ColorID': 1}])
        self.assertEqual(stub.requests, [('GET', '/rest/v1/Color')] * 2)

    def test_count_query_is_retried_end_to_end(self):
        c = self.client()
        stub = self.stub_rest(c, Stub(httpx.RemoteProtocolError, payload=[]))
        c.table('Color').select('ColorID', count='exact').limit(1).execute()
        self.assertEqual(len(stub.requests), 2)

    def test_dashboard_counts_rpc_is_retried_end_to_end(self):
        c = self.client()
        stub = self.stub_rest(c, Stub(httpx.ReadError, payload={'color': 3}))
        self.assertEqual(c.rpc('dashboard_counts', {}).execute().data, {'color': 3})
        self.assertEqual(stub.requests, [('POST', '/rest/v1/rpc/dashboard_counts')] * 2)

    def test_insert_update_delete_and_write_rpc_are_not_retried(self):
        c = self.client()
        for run in (lambda: c.table('Sale').insert({'SaleID': 1}).execute(),
                    lambda: c.table('Sale').update({'Notes': 'x'}).eq('SaleID', 1).execute(),
                    lambda: c.table('Sale').delete().eq('SaleID', 1).execute(),
                    lambda: c.rpc('record_spare_part_sale', {}).execute()):
            stub = self.stub_rest(c, Stub(httpx.ReadError))
            with self.assertRaises(httpx.ReadError):
                run()
            self.assertEqual(len(stub.requests), 1)

    def test_rest_client_rebuilt_after_sign_in_or_out_keeps_the_retry(self):
        c = self.client()
        first = c.postgrest
        c._postgrest = None                       # what supabase-py does on SIGNED_IN / SIGNED_OUT
        self.assertIsNot(c.postgrest, first)
        self.assertIsInstance(c.postgrest.session._transport, rr.ReadRetryTransport)

    def test_auth_client_has_the_retry(self):
        c = self.client()
        self.assertIsInstance(c.auth._http_client._transport, rr.ReadRetryTransport)
        self.assertIs(c.auth.admin._http_client, c.auth._http_client)

    def test_auth_get_user_is_retried(self):
        c = self.client()
        user = {'id': 'u1', 'aud': 'authenticated', 'role': 'authenticated', 'email': 'a@b.c',
                'app_metadata': {}, 'user_metadata': {}, 'created_at': '2026-01-01T00:00:00Z'}
        stub = Stub(httpx.ReadError, payload=user)
        c.auth._http_client._transport.inner = stub
        self.assertEqual(c.auth.get_user('jwt-token').user.id, 'u1')
        self.assertEqual(stub.requests, [('GET', '/auth/v1/user')] * 2)

    def test_sign_in_is_not_retried(self):
        c = self.client()
        stub = Stub(httpx.ReadError)
        c.auth._http_client._transport.inner = stub
        with self.assertRaises(Exception):
            c.auth.sign_in_with_password({'email': 'a@b.c', 'password': 'pw'})
        self.assertEqual(len(stub.requests), 1)

    def test_clients_use_http1_not_one_shared_http2_connection(self):
        c = self.client()
        for transport in (c.postgrest.session._transport, c.auth._http_client._transport):
            self.assertTrue(transport.inner._pool._http1)
            self.assertFalse(transport.inner._pool._http2)
        c._postgrest = None
        self.assertFalse(c.postgrest.session._transport.inner._pool._http2)

    def test_install_twice_wraps_once(self):
        c = self.client()
        rr.install_read_retry(c)
        self.assertIsInstance(c.postgrest.session._transport.inner, httpx.HTTPTransport)
        self.assertIsInstance(c.auth._http_client._transport.inner, httpx.HTTPTransport)

    def test_wrapping_the_same_http_client_twice_changes_nothing(self):
        c = self.client()
        session = c.postgrest.session
        first = session._transport
        rr.wrap_http_client(session)
        self.assertIs(session._transport, first)
        self.assertNotIsInstance(session._transport.inner, rr.ReadRetryTransport)

    def test_install_wraps_an_already_built_rest_client(self):
        from supabase import create_client
        c = create_client(BASE, 'anon.key.value')
        c.postgrest
        rr.install_read_retry(c)
        self.assertIsInstance(c.postgrest.session._transport, rr.ReadRetryTransport)


class EveryClientHasTheRetry(unittest.TestCase):
    def test_every_client_the_app_creates_is_wrapped(self):
        found = 0
        for root, _dirs, files in os.walk(os.path.join(REPO, 'app')):
            for name in files:
                if not name.endswith('.py'):
                    continue
                with open(os.path.join(root, name), encoding='utf-8') as f:
                    src = f.read()
                calls = len(re.findall(r'\bcreate_client\(', src))
                found += calls
                self.assertEqual(src.count('install_read_retry(create_client('), calls, name)
        self.assertEqual(found, 4)

    def test_portal_clients_have_the_retry(self):
        from app.modules.employee_portal.decorators import new_anon_client as employee_client
        from app.modules.supplier_portal.decorators import new_anon_client as supplier_client
        for make in (employee_client, supplier_client):
            c = make()
            self.assertIsInstance(c.postgrest.session._transport, rr.ReadRetryTransport)
            self.assertIsInstance(c.auth._http_client._transport, rr.ReadRetryTransport)

    def test_dashboard_has_no_retry_of_its_own(self):
        for name in ('_reads', '_Reads', '_RetryingBuilder', '_execute_read', 'RETRYABLE_ERRORS'):
            self.assertFalse(hasattr(dash, name), name)

    def test_the_dashboard_never_writes(self):
        with open(os.path.join(REPO, 'app', 'dashboard', 'routes.py'), encoding='utf-8') as f:
            src = f.read()
        for op in ('.insert(', '.update(', '.upsert(', '.delete('):
            self.assertNotIn(op, src)


class DashboardWhenTheRetryAlsoFails(RetryBase):
    """What reaches the dashboard is the error after the retry: the list says unavailable."""

    def test_failed_read_after_retry_shows_unavailable(self):
        self.fail('Appointment', UPCOMING_COLUMNS, httpx.ReadError('dropped twice'), times=5)
        r, body = self.get(url('dashboard.index'))
        self.assertEqual(r.status_code, 200)
        self.assertIn(UNAVAILABLE_LIST, self.card(body, 'Upcoming appointments'))

    def test_failed_counts_rpc_falls_back(self):
        def handler(db, params):
            raise httpx.ReadError('dropped twice')
        self.db.rpc_handlers['dashboard_counts'] = handler
        r, body = self.get(url('dashboard.index'))
        self.assertIn('3 records', body)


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
