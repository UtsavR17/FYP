"""
Task 64 Admin Panel performance fixes, with the Flask test client and the in-memory fake
(no database, no network).

  Fix 1   dashboard counts from one RPC (dashboard_counts), same numbers as the old queries,
          fallback to the old queries when the function is missing (one warning only)
  Fix 2   the staff login is checked with Supabase Auth at most every AUTH_RECHECK_SECONDS;
          login starts a fresh interval, logout and expiry clear it, a revoked user is logged
          out at the next check, an expired token is always checked, the shared client is
          never rebuilt and always carries this request's token
  Fix 3   parallel dashboard reads: fixed result order, at most 6 at once, one failure does
          not break the others, workers run outside the request context
  Fix 5   one get_user call per check, no set_session
  Correct a failed count shows a dash and "unavailable", never 0

Run from the repo root:  venv/Scripts/python -W ignore tests/test_admin_performance.py
"""
import base64
import json
import os
import re
import threading
import time
import unittest

from harness import APP, REPO, Base, url  # noqa: F401  (harness sets sys.path and REPO)

import app.dashboard.routes as dash  # noqa: E402
import app.auth.decorators as deco  # noqa: E402
from flask import has_request_context  # noqa: E402

EM, EN = chr(0x2014), chr(0x2013)
SQL_FILE = os.path.join(REPO, 'docs', 'Task64_SQL_dashboard_counts.sql')


def jwt(exp):
    """A JWT-shaped token whose payload carries `exp` (not signed: only read locally)."""
    payload = base64.urlsafe_b64encode(json.dumps({'exp': exp}).encode()).decode().rstrip('=')
    return f'header.{payload}.signature'


VALID = jwt(time.time() + 3600)


class MissingFunction(Exception):
    """What PostgREST raises for an RPC that does not exist."""
    code = 'PGRST202'

    def __init__(self):
        super().__init__('Could not find the function public.dashboard_counts without parameters')


def seed():
    today = dash._today().isoformat()
    past = '2000-01-01'
    future = '2999-01-01'
    return {
        'Color': [{'ColorID': i} for i in range(3)],
        'Category': [{'CAT_ID': 1}],
        'Brand': [{'Brand_ID': i} for i in range(4)],
        'Model': [{'Model_No': 1}, {'Model_No': 2}],
        'Spare_Parts': [{'SP_id': 1}],
        'Stock': [{'Stock_ID': 1, 'QOH': 2, 'Spare_Parts_SP_id': 1, 'Brand_Brand_ID': 1}],
        'Service': [], 'Role': [{'Role_ID': 1}], 'Employee': [{'EmployeeID': 1}, {'EmployeeID': 2}],
        'Supplier': [{'SupplierID': 1}], 'Compatibility': [], 'PurchaseOrder': [],
        'Customer': [{'CustomerID': 1}], 'Customer_bike': [], 'New_MotorBike': [],
        'Appointment': [
            {'AppointmentID': 1, 'Status': 'Pending', 'Employee_EmployeeID': None},
            {'AppointmentID': 2, 'Status': 'Pending', 'Employee_EmployeeID': 1},
            {'AppointmentID': 3, 'Status': 'Completed', 'Employee_EmployeeID': 1},
        ],
        'Sale': [{'SaleID': 1}], 'Payment': [],
        'Online_Order': [
            {'OrderID': 1, 'OrderType': 'Parts', 'Status': 'Paid'},
            {'OrderID': 2, 'OrderType': 'Parts', 'Status': 'Completed'},
            {'OrderID': 3, 'OrderType': 'Reservation', 'Status': 'Paid', 'ReservedUntil': past},
            {'OrderID': 4, 'OrderType': 'Reservation', 'Status': 'Paid', 'ReservedUntil': future},
        ],
        'Supplier_Application': [{'ApplicationID': 1, 'Status': 'Pending'},
                                 {'ApplicationID': 2, 'Status': 'Approved'}],
        'Leave_Request': [
            {'LeaveID': 1, 'Employee_EmployeeID': 1, 'Status': 'Approved', 'StartDate': past, 'EndDate': future},
            {'LeaveID': 2, 'Employee_EmployeeID': 1, 'Status': 'Applied', 'StartDate': today, 'EndDate': today},
            {'LeaveID': 3, 'Employee_EmployeeID': 2, 'Status': 'Rejected', 'StartDate': past, 'EndDate': future},
        ],
        'Attendance': [{'AttendanceID': 1, 'ClockOut': None}, {'AttendanceID': 2, 'ClockOut': '2026-01-01'}],
    }


def sql_counts(tables, today):
    """dashboard_counts() written independently from the SQL file, over the fake tables."""
    t = lambda name: tables.get(name, [])  # noqa: E731
    simple = {
        'color': 'Color', 'category': 'Category', 'brand': 'Brand', 'model': 'Model',
        'spare_parts': 'Spare_Parts', 'stock': 'Stock', 'service': 'Service', 'role': 'Role',
        'employee': 'Employee', 'supplier': 'Supplier', 'compatibility': 'Compatibility',
        'purchase_order': 'PurchaseOrder', 'customer': 'Customer', 'customer_bike': 'Customer_bike',
        'new_motorbike': 'New_MotorBike', 'appointment': 'Appointment', 'sale': 'Sale',
        'payment': 'Payment', 'online_order': 'Online_Order',
        'supplier_application': 'Supplier_Application', 'employee_leave': 'Leave_Request',
        'attendance': 'Attendance',
    }
    out = {k: len(t(v)) for k, v in simple.items()}
    oo = t('Online_Order')
    out['online_order_to_process'] = sum(o['OrderType'] == 'Parts' and o['Status'] == 'Paid' for o in oo)
    res = [o for o in oo if o['OrderType'] == 'Reservation' and o['Status'] == 'Paid']
    out['online_order_reserved'] = len(res)
    out['online_order_overdue'] = sum((o.get('ReservedUntil') or '9') < today for o in res)
    out['supplier_application_pending'] = sum(a['Status'] == 'Pending' for a in t('Supplier_Application'))
    out['appointment_to_confirm'] = sum(a['Status'] == 'Pending' and a['Employee_EmployeeID'] is None
                                        for a in t('Appointment'))
    out['employee_on_leave_today'] = len({r['Employee_EmployeeID'] for r in t('Leave_Request')
                                          if r['Status'] in ('Applied', 'Approved')
                                          and r['StartDate'] <= today <= r['EndDate']})
    out['attendance_open'] = sum(a.get('ClockOut') is None for a in t('Attendance'))
    return out


class PerfBase(Base):
    tables = staticmethod(seed)
    RECHECK = 300

    def setUp(self):
        super().setUp()
        dash._rpc_state.update(missing_until=0.0, warned=False)
        self._recheck = APP.config.get('AUTH_RECHECK_SECONDS')
        APP.config['AUTH_RECHECK_SECONDS'] = self.RECHECK
        with self.client.session_transaction() as s:
            s['access_token'] = VALID
        self.get_user_calls = []
        self.set_session_calls = []
        self.user_ok = True

        def get_user(token=None, *_a, **_k):
            self.get_user_calls.append(token)
            if self.user_ok is None:
                raise Exception('user revoked')

            class R:
                user = object() if self.user_ok else None
            return R()

        self.db.auth.get_user = get_user
        self.db.auth.set_session = lambda *a, **k: self.set_session_calls.append(a)

    def tearDown(self):
        APP.config['AUTH_RECHECK_SECONDS'] = self._recheck
        dash._rpc_state.update(missing_until=0.0, warned=False)

    def session(self):
        with self.client.session_transaction() as s:
            return dict(s)

    def set_checked(self, when):
        with self.client.session_transaction() as s:
            s[deco.AUTH_CHECKED_KEY] = when

    def rpc_counts(self):
        self.db.rpc_handlers['dashboard_counts'] = lambda db, p: sql_counts(db.tables, dash._today().isoformat())


# =============================================================================================
# Fix 1: one RPC for the counts
# =============================================================================================

class DashboardCountsRpc(PerfBase):
    def test_sql_file_keys_match_the_code(self):
        with open(SQL_FILE, encoding='utf-8') as f:
            sql = f.read()
        keys = re.findall(r"^\s*'(\w+)',\s*\(SELECT", sql, re.M)
        self.assertEqual(sorted(keys), sorted(dash.COUNT_KEYS))
        self.assertEqual(len(keys), len(set(keys)))
        self.assertIn('CREATE OR REPLACE FUNCTION public.dashboard_counts()', sql)
        self.assertIn('SECURITY INVOKER', sql)
        self.assertIn('GRANT EXECUTE ON FUNCTION public.dashboard_counts() TO authenticated;', sql)
        self.assertIn('REVOKE ALL ON FUNCTION public.dashboard_counts() FROM PUBLIC, anon;', sql)
        self.assertRegex(sql, r'(?i)calls it.*authenticated')
        self.assertIn("'Indian/Mauritius'", sql)

    def test_rpc_mapping_equals_the_old_queries(self):
        old = dash._get_dashboard_counts_by_queries()
        mapped = dash._counts_from_rpc(sql_counts(self.db.tables, dash._today().isoformat()))
        self.assertEqual(mapped, old)
        self.assertEqual(set(old), set(dash.COUNT_KEYS))
        # the fixture makes every filter matter
        self.assertEqual((old['online_order_to_process'], old['online_order_reserved'],
                          old['online_order_overdue'], old['supplier_application_pending'],
                          old['appointment_to_confirm'], old['employee_on_leave_today'],
                          old['attendance_open']), (1, 2, 1, 1, 1, 1, 1))

    def test_rpc_mapping_accepts_a_one_row_list(self):
        data = sql_counts(self.db.tables, dash._today().isoformat())
        self.assertEqual(dash._counts_from_rpc([data]), dash._counts_from_rpc(data))

    def test_rpc_mapping_rejects_other_shapes(self):
        for bad in (None, [], [1, 2], 'x', 5):
            with self.assertRaises(ValueError):
                dash._counts_from_rpc(bad)

    def test_dashboard_uses_one_rpc_and_no_count_queries(self):
        self.rpc_counts()
        r, body = self.get(url('dashboard.index'))
        self.assertEqual(r.status_code, 200)
        self.assertEqual([c for c in self.db.rpc_calls if c[0] == 'dashboard_counts'], [('dashboard_counts', {})])
        count_queries = [e for e in self.db.log if e[2] == '*' and e[1] == 'select']
        self.assertEqual(count_queries, [])
        for table in ('Color', 'Leave_Request', 'Attendance', 'Supplier_Application'):
            self.assertNotIn(table, [e[0] for e in self.db.log])
        self.assertIn('3 records', body)            # Colors
        self.assertIn('1 to process', body)
        self.assertIn('1 overdue', body)
        self.assertIn('1 on leave today', body)

    def test_same_page_with_rpc_or_queries(self):
        _, by_queries = self.get(url('dashboard.index'))
        self.rpc_counts()
        dash._rpc_state.update(missing_until=0.0, warned=False)
        _, by_rpc = self.get(url('dashboard.index'))
        self.assertEqual(re.findall(r'\d+ records?', by_rpc), re.findall(r'\d+ records?', by_queries))
        self.assertEqual(re.findall(r'oo-tile-pill [^"]*">[^<]*', by_rpc),
                         re.findall(r'oo-tile-pill [^"]*">[^<]*', by_queries))


class DashboardCountsFallback(PerfBase):
    def missing(self):
        def handler(db, params):
            raise MissingFunction()
        self.db.rpc_handlers['dashboard_counts'] = handler

    def test_missing_function_falls_back_to_the_queries(self):
        self.missing()
        expected = dash._get_dashboard_counts_by_queries()
        with self.assertLogs('app.dashboard.routes', 'WARNING'):
            self.assertEqual(dash._get_dashboard_counts(), expected)

    def test_missing_function_page_still_shows_the_counts(self):
        self.missing()
        r, body = self.get(url('dashboard.index'))
        self.assertEqual(r.status_code, 200)
        self.assertIn('3 records', body)
        self.assertIn('1 to process', body)
        self.assertNotIn('dash-unavailable', body)

    def test_one_warning_and_no_second_rpc_while_missing(self):
        self.missing()
        with self.assertLogs('app.dashboard.routes', 'WARNING') as logs:
            self.get(url('dashboard.index'))
            self.get(url('dashboard.index'))
            self.get(url('dashboard.index'))
        missing = [m for m in logs.output if 'not found' in m]
        self.assertEqual(len(missing), 1)
        self.assertIn('docs/Task64_SQL_dashboard_counts.sql', missing[0])
        self.assertEqual(len([c for c in self.db.rpc_calls if c[0] == 'dashboard_counts']), 1)

    def test_rpc_is_tried_again_after_the_retry_window(self):
        self.missing()
        self.get(url('dashboard.index'))
        dash._rpc_state['missing_until'] = time.time() - 1      # window over, SQL now run
        self.rpc_counts()
        self.get(url('dashboard.index'))
        self.assertEqual(len([c for c in self.db.rpc_calls if c[0] == 'dashboard_counts']), 2)

    def test_still_missing_after_the_window_warns_no_more(self):
        self.missing()
        with self.assertLogs('app.dashboard.routes', 'WARNING') as logs:
            self.get(url('dashboard.index'))
            dash._rpc_state['missing_until'] = time.time() - 1      # window over, SQL still not run
            self.get(url('dashboard.index'))
        self.assertEqual(len([c for c in self.db.rpc_calls if c[0] == 'dashboard_counts']), 2)
        self.assertEqual(len([m for m in logs.output if 'not found' in m]), 1)

    def test_other_rpc_errors_fall_back_each_time(self):
        def handler(db, params):
            raise RuntimeError('timeout')
        self.db.rpc_handlers['dashboard_counts'] = handler
        expected = dash._get_dashboard_counts_by_queries()
        with self.assertLogs('app.dashboard.routes', 'WARNING') as logs:
            self.assertEqual(dash._get_dashboard_counts(), expected)
            self.assertEqual(dash._get_dashboard_counts(), expected)
        self.assertEqual(len([m for m in logs.output if 'failed (RuntimeError)' in m]), 2)
        self.assertEqual(dash._rpc_state['missing_until'], 0.0)

    def test_missing_function_detection(self):
        self.assertTrue(dash._is_missing_function(MissingFunction()))
        e = Exception('x')
        e.code = '42883'
        self.assertTrue(dash._is_missing_function(e))
        self.assertFalse(dash._is_missing_function(RuntimeError('timeout')))


# =============================================================================================
# Fix 2 and fix 5: the login check
# =============================================================================================

class LoginRecheck(PerfBase):
    def page(self):
        return self.client.get(url('brand.index'))

    def test_first_request_checks_once_and_stores_the_time(self):
        before = time.time()
        r = self.page()
        self.assertEqual(r.status_code, 200)
        self.assertEqual(self.get_user_calls, [VALID])
        self.assertGreaterEqual(self.session()[deco.AUTH_CHECKED_KEY], before)

    def test_no_check_inside_the_interval(self):
        self.page()
        for _ in range(4):
            self.assertEqual(self.page().status_code, 200)
        self.assertEqual(len(self.get_user_calls), 1)

    def test_check_again_after_the_interval(self):
        self.set_checked(time.time() - self.RECHECK - 1)
        self.page()
        self.assertEqual(len(self.get_user_calls), 1)
        self.set_checked(time.time() - self.RECHECK + 30)
        self.page()
        self.assertEqual(len(self.get_user_calls), 1)

    def test_interval_comes_from_the_config(self):
        APP.config['AUTH_RECHECK_SECONDS'] = 10
        self.set_checked(time.time() - 20)
        self.page()
        self.assertEqual(len(self.get_user_calls), 1)

    def test_zero_checks_every_request(self):
        APP.config['AUTH_RECHECK_SECONDS'] = 0
        for _ in range(3):
            self.page()
        self.assertEqual(len(self.get_user_calls), 3)

    def test_future_or_bad_timestamp_forces_a_check(self):
        for bad in (time.time() + 1000, 'yesterday', True, None):
            self.get_user_calls.clear()
            self.set_checked(bad)
            self.page()
            self.assertEqual(len(self.get_user_calls), 1, bad)

    def test_expired_token_is_checked_even_inside_the_interval(self):
        with self.client.session_transaction() as s:
            s['access_token'] = jwt(time.time() - 5)
            s[deco.AUTH_CHECKED_KEY] = time.time()
        self.page()
        self.assertEqual(len(self.get_user_calls), 1)

    def test_token_without_a_readable_expiry_is_always_checked(self):
        with self.client.session_transaction() as s:
            s['access_token'] = 'not-a-jwt'
            s[deco.AUTH_CHECKED_KEY] = time.time()
        self.page()
        self.assertEqual(len(self.get_user_calls), 1)

    def test_revoked_user_is_logged_out_at_the_next_check(self):
        self.page()
        self.user_ok = None                          # user deleted or banned in Supabase
        self.assertEqual(self.page().status_code, 200)   # still inside the interval
        self.set_checked(time.time() - self.RECHECK - 1)
        r = self.page()
        self.assertEqual(r.status_code, 302)
        self.assertIn(url('auth.login'), r.headers['Location'])
        s = self.session()
        for key in deco.ADMIN_SESSION_KEYS:
            self.assertNotIn(key, s)
        self.assertIn(deco.SESSION_EXPIRED_MSG, [m for _, m in s.get('_flashes', [])])

    def test_user_without_a_user_object_is_logged_out(self):
        self.user_ok = False
        r = self.page()
        self.assertEqual(r.status_code, 302)
        self.assertNotIn('access_token', self.session())

    def test_no_token_redirects_without_a_check(self):
        with self.client.session_transaction() as s:
            s.pop('access_token')
        r = self.page()
        self.assertEqual(r.status_code, 302)
        self.assertEqual(self.get_user_calls, [])

    def test_logout_clears_the_time_and_forces_a_check(self):
        self.page()
        self.db.auth.admin.sign_out = lambda jwt, scope='global': self.db.auth.admin.calls.append(('sign_out', jwt))
        self.client.get(url('auth.logout'))
        self.assertNotIn(deco.AUTH_CHECKED_KEY, self.session())
        self.assertIn(('sign_out', VALID), self.db.auth.admin.calls)
        with self.client.session_transaction() as s:
            s['access_token'] = VALID
        self.page()
        self.assertEqual(len(self.get_user_calls), 2)

    def test_login_starts_a_fresh_interval(self):
        with self.client.session_transaction() as s:
            s.clear()

        class Resp:
            class session:
                access_token = VALID
                refresh_token = 'r2'

            class user:
                email = 'staff@example.com'
        self.db.auth.sign_in_with_password = lambda creds: Resp()
        self.db.rpc_handlers['is_staff'] = lambda db, p: True
        before = time.time()
        r = self.client.post(url('auth.login'), data={'email': 'staff@example.com', 'password': 'x'})
        self.assertEqual(r.status_code, 302)
        self.assertGreaterEqual(self.session()[deco.AUTH_CHECKED_KEY], before)
        self.page()
        self.assertEqual(self.get_user_calls, [])

    def test_admin_session_keys_include_the_time(self):
        self.assertIn(deco.AUTH_CHECKED_KEY, deco.ADMIN_SESSION_KEYS)

    def test_get_user_called_once_and_set_session_never(self):
        APP.config['AUTH_RECHECK_SECONDS'] = 0
        self.page()
        self.page()
        self.assertEqual(self.get_user_calls, [VALID, VALID])
        self.assertEqual(self.set_session_calls, [])

    def test_recheck_seconds_from_the_environment(self):
        import config
        self.assertEqual(config._seconds('', 300), 300)
        self.assertEqual(config._seconds(' 60 ', 300), 60)
        self.assertEqual(config._seconds('abc', 300), 300)
        self.assertEqual(config._seconds('-5', 300), 0)
        self.assertEqual(config.Config.AUTH_RECHECK_SECONDS, config._seconds(os.environ.get('AUTH_RECHECK_SECONDS', ''), 300))


class SharedClientToken(unittest.TestCase):
    """A real supabase-py client (dummy URL and key, no network)."""

    def setUp(self):
        from supabase import create_client
        self.client = create_client('https://example.supabase.co', 'anon.key.value')

    def test_token_swap_reuses_the_http_clients(self):
        rest, storage = self.client.postgrest, self.client.storage
        rest_http, storage_http = rest.session, storage.session
        deco.apply_user_token(self.client, 'token-A')
        deco.apply_user_token(self.client, 'token-B')
        self.assertIs(self.client.postgrest, rest)
        self.assertIs(self.client.storage, storage)
        self.assertIs(rest.session, rest_http)
        self.assertIs(storage.session, storage_http)

    def test_every_part_carries_the_latest_token(self):
        self.client.storage
        deco.apply_user_token(self.client, 'token-A')
        deco.apply_user_token(self.client, 'token-B')
        for headers in (self.client.postgrest.session.headers, self.client.storage.session.headers,
                        self.client.options.headers):
            self.assertEqual(headers['Authorization'], 'Bearer token-B')

    def test_lazy_clients_pick_up_the_token(self):
        deco.apply_user_token(self.client, 'token-C')
        self.assertEqual(self.client.postgrest.session.headers['Authorization'], 'Bearer token-C')
        self.assertEqual(self.client.storage.session.headers['Authorization'], 'Bearer token-C')


class EveryRequestCarriesItsOwnToken(PerfBase):
    def test_two_users_never_share_a_token(self):
        seen = []
        original = deco.apply_user_token
        deco.apply_user_token = lambda client, token: seen.append(token)
        try:
            other = APP.test_client()
            with other.session_transaction() as s:
                s['access_token'] = jwt(time.time() + 3600) + 'other'
                s['user_email'] = 'b@example.com'
            self.client.get(url('brand.index'))
            other.get(url('brand.index'))
            self.client.get(url('brand.index'))
        finally:
            deco.apply_user_token = original
        self.assertEqual(seen[0], VALID)
        self.assertTrue(seen[1].endswith('other'))
        self.assertEqual(seen[2], VALID)


# =============================================================================================
# Fix 3: parallel reads
# =============================================================================================

class ParallelReads(PerfBase):
    def test_results_keep_the_job_order(self):
        delays = [0.08, 0.01, 0.05, 0.0, 0.03, 0.02, 0.06, 0.04]
        jobs = [(f'job{i}', (lambda i=i, d=d: (time.sleep(d), i)[1]), None) for i, d in enumerate(delays)]
        self.assertEqual(dash._run_parallel(jobs, 'tok'), list(range(len(delays))))

    def test_at_most_six_at_once(self):
        self.assertLessEqual(dash.MAX_WORKERS, 6)
        state = {'now': 0, 'max': 0}
        lock = threading.Lock()

        def job():
            with lock:
                state['now'] += 1
                state['max'] = max(state['max'], state['now'])
            time.sleep(0.05)
            with lock:
                state['now'] -= 1
            return 1
        dash._run_parallel([(str(i), job, 0) for i in range(12)], 'tok')
        self.assertLessEqual(state['max'], 6)
        self.assertGreater(state['max'], 1)

    def test_one_failing_job_returns_its_default_and_the_rest_run(self):
        def boom():
            raise RuntimeError('db down')
        with self.assertLogs('app.dashboard.routes', 'WARNING') as logs:
            out = dash._run_parallel([('a', lambda: 1, 0), ('broken', boom, 'fallback'), ('c', lambda: 3, 0)], 'tok')
        self.assertEqual(out, [1, 'fallback', 3])
        self.assertTrue(any('"broken" failed (RuntimeError)' in m for m in logs.output))

    def test_workers_have_no_request_context(self):
        seen = []
        with APP.test_request_context():
            dash._run_parallel([('ctx', lambda: seen.append(has_request_context()), None)], 'tok')
        self.assertEqual(seen, [False])

    def test_token_is_set_before_the_workers_start(self):
        calls = []
        original = dash.apply_user_token
        dash.apply_user_token = lambda client, token: calls.append(('token', token))
        try:
            dash._run_parallel([('job', lambda: calls.append(('job',)), None)], 'tok-X')
        finally:
            dash.apply_user_token = original
        self.assertEqual(calls, [('token', 'tok-X'), ('job',)])

    def test_dashboard_survives_a_failing_table(self):
        self.db.fail_tables.update({'Sale', 'Payment'})
        r, body = self.get(url('dashboard.index'))
        self.assertEqual(r.status_code, 200)
        self.assertIn('Welcome back', body)
        self.assertIn('3 records', body)               # Colors still counted

    def test_dashboard_survives_a_job_that_raises(self):
        original = dash._fetch_low_stock
        dash._fetch_low_stock = lambda: 1 / 0
        try:
            r, body = self.get(url('dashboard.index'))
        finally:
            dash._fetch_low_stock = original
        self.assertEqual(r.status_code, 200)
        self.assertIn('Low-stock items', body)

    def test_page_same_as_sequential_helpers(self):
        r, body = self.get(url('dashboard.index'))
        today = dash._today()
        months = dash._get_chart_months(today)
        start = dash.date(months[0][0], months[0][1], 1)
        y, m = dash._shift_month(today.year, today.month, 1)
        summary = dash._get_appointment_summary(today, start, dash.date(y, m, 1))
        moto, parts = dash._get_sales_series(months, start, dash.date(y, m, 1), summary['completed_in_window'])
        self.assertIn(json.dumps(moto)[1:-1].replace(' ', ''), body.replace(' ', ''))
        self.assertIn(json.dumps(parts)[1:-1].replace(' ', ''), body.replace(' ', ''))


# =============================================================================================
# Correctness: a failed count shows a dash, never 0
# =============================================================================================

class NoSilentZeros(PerfBase):
    def tile(self, body, label):
        m = re.search(r'dash-tile-name">' + re.escape(label) + r'</span>\s*(.*?)</span>\s*(?:<span class="oo-tile-pills"|</span>)',
                      body, re.S)
        self.assertIsNotNone(m, label)
        return re.sub(r'<[^>]+>', ' ', m.group(1))

    def test_failed_count_shows_a_dash_and_unavailable(self):
        self.db.fail_tables.add('Color')
        with self.assertLogs('app.dashboard.routes', 'WARNING') as logs:
            r, body = self.get(url('dashboard.index'))
        self.assertEqual(r.status_code, 200)
        colors = self.tile(body, 'Colors')
        self.assertIn('-', colors)
        self.assertIn('unavailable', colors)
        self.assertNotRegex(colors, r'\b0 records')
        self.assertIn('records', self.tile(body, 'Brands'))
        self.assertEqual(len([m for m in logs.output if 'count "color" unavailable' in m]), 1)

    def test_failure_log_has_no_secret_or_query_text(self):
        def raiser(query):
            return Exception(f'boom with token {VALID}')
        self.db.raise_on[('Color', 'select')] = raiser
        with self.assertLogs('app.dashboard.routes', 'WARNING') as logs:
            counts = dash._get_dashboard_counts_by_queries()
        self.assertIsNone(counts['color'])
        joined = '\n'.join(logs.output)
        self.assertNotIn(VALID, joined)
        self.assertNotIn('boom', joined)

    def test_working_zero_still_shows_zero(self):
        r, body = self.get(url('dashboard.index'))
        self.assertIn('0 records', self.tile(body, 'Services'))
        self.assertNotIn('dash-unavailable', body)

    def test_every_failed_query_count_is_none(self):
        self.db.fail_tables.update({'Online_Order', 'Leave_Request', 'Attendance', 'Appointment',
                                    'Supplier_Application'})
        counts = dash._get_dashboard_counts_by_queries()
        for key in ('online_order', 'online_order_to_process', 'online_order_reserved', 'online_order_overdue',
                    'employee_leave', 'employee_on_leave_today', 'attendance', 'attendance_open',
                    'appointment', 'appointment_to_confirm', 'supplier_application',
                    'supplier_application_pending'):
            self.assertIsNone(counts[key], key)
        self.assertEqual(counts['color'], 3)

    def test_key_missing_from_the_rpc_is_unavailable(self):
        def handler(db, params):
            data = sql_counts(db.tables, dash._today().isoformat())
            del data['brand']
            return data
        self.db.rpc_handlers['dashboard_counts'] = handler
        r, body = self.get(url('dashboard.index'))
        self.assertIn('unavailable', self.tile(body, 'Brands'))
        self.assertIn('3 records', self.tile(body, 'Colors'))

    def test_whole_counts_job_failing_shows_dashes(self):
        original = dash._get_dashboard_counts
        dash._get_dashboard_counts = lambda: 1 / 0
        try:
            r, body = self.get(url('dashboard.index'))
        finally:
            dash._get_dashboard_counts = original
        self.assertEqual(r.status_code, 200)
        self.assertIn('unavailable', self.tile(body, 'Colors'))
        self.assertNotIn(' 0 records', body)

    def test_kpi_counts_show_a_dash_when_they_fail(self):
        self.db.fail_tables.update({'New_MotorBike', 'Stock'})
        r, body = self.get(url('dashboard.index'))
        for label in ('Bikes available', 'Low-stock items'):
            m = re.search(re.escape(label) + r'.*?dash-kpi-value([^>]*)>(.*?)</span>\s*</span>', body, re.S)
            self.assertIsNotNone(m, label)
            self.assertIn('dash-unavailable', m.group(1), label)
            self.assertIn('unavailable', m.group(2), label)

    def test_failed_pill_count_shows_no_pill(self):
        self.db.fail_tables.add('Attendance')
        r, body = self.get(url('dashboard.index'))
        self.assertNotIn('clocked in', body)


# =============================================================================================
# No dash characters in the files Task 64 added or rewrote
# =============================================================================================

class NoDashes(unittest.TestCase):
    FILES = ('docs/Task64_SQL_dashboard_counts.sql', 'tests/test_admin_performance.py',
             'tests/admin_performance_mutate.py', 'app/auth/decorators.py')

    def test_new_files_have_no_em_or_en_dash(self):
        for rel in self.FILES:
            with open(os.path.join(REPO, *rel.split('/')), encoding='utf-8') as f:
                text = f.read()
            self.assertNotIn(EM, text, rel)
            self.assertNotIn(EN, text, rel)

    def test_task64_section_of_the_analysis_has_no_dash(self):
        path = os.path.join(REPO, 'docs', 'Task62_Performance_Analysis.md')
        with open(path, encoding='utf-8') as f:
            text = f.read()
        self.assertIn('## Outcome (Task 64)', text)
        section = text[text.index('## Outcome (Task 64)'):]
        self.assertNotIn(EM, section)
        self.assertNotIn(EN, section)


if __name__ == '__main__':
    unittest.main(verbosity=1)
