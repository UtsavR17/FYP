"""
Task 50 Stage A: Employee Portal (/employee-portal).

Fake backend (employee_portal_fake.py) plus Flask's test client. The shared admin client is
the harness FakeSupabase; every test that drives the portal checks it was never used.

Run from the repo root:  venv/Scripts/python -W ignore tests/test_employee_portal.py
"""
import glob
import html
import os
import re
import unittest
from datetime import datetime, timedelta

from harness import APP, REPO, install
from fake_supabase import FakeSupabase
from employee_portal_fake import MU, VIEWS, PortalBackend

import app.modules.employee_portal.decorators as ep_dec
import app.modules.employee_portal.routes as ep_routes
import app.modules.employee_portal.services as ep_svc
import app.modules.supplier_portal.decorators as sp_dec
import app.modules.supplier_portal.routes as sp_routes

P = '/employee-portal'
EMP_KEYS = ('employee_access_token', 'employee_refresh_token', 'employee_id', 'employee_name', 'employee_email')
AUDIT_LABELS = ('Created_By', 'Updated_By', 'Date_Created', 'Date_Updated', 'Created By', 'Updated By',
                'Date Created', 'Last Updated', 'Audit')


def today():
    return datetime.now(MU).date()


def iso(d):
    return d.isoformat()


def profile(emp_id=7, mechanic=True, first='Mia', last='Mechanic', rate=250):
    return {'employee_id': emp_id, 'first_name': first, 'last_name': last, 'phone': '57001234',
            'email': f'{first.lower()}@shop.mu', 'role_name': 'Mechanic' if mechanic else 'Cashier',
            'hourly_rate': rate, 'can_take_appointments': mechanic, 'supervisor_name': 'Sam Boss'}


def job(appt_id, day, time='10:00:00', status='Confirmed', **kw):
    row = {'appointment_id': appt_id, 'appointment_date': iso(day), 'appointment_time': time,
           'appointment_type': 'Service', 'status': status, 'bike_label': 'Honda CB Shine',
           'registration_number': 'AB 123', 'customer_name': 'Alice M.', 'services': 'Oil change'}
    row.update(kw)
    return row


class PortalBase(unittest.TestCase):
    def setUp(self):
        self.db = FakeSupabase({})          # the shared admin client: must stay untouched
        install(self.db)
        self.backend = PortalBackend()
        self._saved = [(m, m.new_anon_client) for m in (ep_dec, ep_routes, sp_dec, sp_routes)]
        for module, _ in self._saved:
            module.new_anon_client = self.backend.new_client
        self.client = APP.test_client()

    def tearDown(self):
        for module, original in self._saved:
            module.new_anon_client = original

    # -- helpers -------------------------------------------------------------
    def add_mechanic(self, **views):
        return self.backend.add_user('mia@shop.mu', profile=profile(), **views)

    def add_clerk(self, **views):
        return self.backend.add_user('carl@shop.mu', profile=profile(8, False, 'Carl', 'Clerk', 180.5), **views)

    def login(self, email='mia@shop.mu', password='Secret123'):
        r = self.client.post(f'{P}/login', data={'email': email, 'password': password})
        return r

    def get(self, path):
        r = self.client.get(path)
        return r, html.unescape(r.get_data(as_text=True))

    def post(self, path, data=None):
        r = self.client.post(path, data=data or {})
        with self.client.session_transaction() as s:
            flashes = [m for _, m in s.get('_flashes', [])]
            s.pop('_flashes', None)
        return r, flashes

    def session(self):
        with self.client.session_transaction() as s:
            return dict(s)

    def follow(self, path, data=None):
        r = self.client.post(path, data=data or {}, follow_redirects=True)
        return r, html.unescape(r.get_data(as_text=True))

    def assert_shared_client_untouched(self):
        self.assertEqual(self.db.log, [])
        self.assertEqual(self.db.rpc_calls, [])
        self.assertEqual(self.db.auth.admin.calls, [])

    def rpc_calls(self, name):
        return [c for c in self.backend.calls if c[1] == 'rpc' and c[2] == name]


# =============================================================================
# 1. LOGIN, SESSIONS AND ISOLATION
# =============================================================================

class LoginTests(PortalBase):
    def test_login_success_sets_only_employee_keys(self):
        self.add_mechanic()
        r = self.login()
        self.assertEqual(r.status_code, 302)
        self.assertTrue(r.headers['Location'].endswith(f'{P}/'))
        s = self.session()
        self.assertEqual(s['employee_id'], 7)
        self.assertEqual(s['employee_name'], 'Mia Mechanic')
        self.assertEqual(s['employee_email'], 'mia@shop.mu')
        self.assertTrue(s['employee_access_token'].startswith('acc-'))
        self.assertNotIn('access_token', s)
        self.assertNotIn('supplier_access_token', s)
        self.assert_shared_client_untouched()

    def test_sign_in_happens_on_a_throwaway_client(self):
        self.add_mechanic()
        self.login()
        sign_ins = [c for c in self.backend.calls if c[1] == 'sign_in']
        self.assertEqual(len(sign_ins), 1)
        self.assertEqual(self.backend.clients[sign_ins[0][0] - 1].number, sign_ins[0][0])
        self.assert_shared_client_untouched()

    def test_wrong_password_generic_error(self):
        self.add_mechanic()
        r, body = self.follow(f'{P}/login', {'email': 'mia@shop.mu', 'password': 'nope'})
        self.assertIn('Invalid email or password. Please try again.', body)
        self.assertNotIn('employee_access_token', self.session())
        r, body = self.follow(f'{P}/login', {'email': 'nobody@shop.mu', 'password': 'nope'})
        self.assertIn('Invalid email or password. Please try again.', body)

    def test_missing_fields(self):
        r, body = self.follow(f'{P}/login', {'email': '', 'password': ''})
        self.assertIn('Email and password are required.', body)

    def test_unlinked_supplier_staff_logins_rejected_and_signed_out(self):
        for email in ('supplier@parts.mu', 'staff@shop.mu', 'customer@mail.mu'):
            self.backend.add_user(email)          # Auth user without an employee profile row
            r, body = self.follow(f'{P}/login', {'email': email, 'password': 'Secret123'})
            self.assertIn('This login is not linked to an employee account.', body)
            self.assertNotIn('employee_access_token', self.session())
        sign_outs = [c for c in self.backend.calls if c[1] == 'sign_out']
        self.assertEqual(len(sign_outs), 3)
        self.assert_shared_client_untouched()

    def test_profile_lookup_failure(self):
        self.add_mechanic()
        self.backend.fail_views.add('my_employee_profile')
        r, body = self.follow(f'{P}/login', {'email': 'mia@shop.mu', 'password': 'Secret123'})
        self.assertIn('Your employee account could not be loaded. Please try again.', body)
        self.assertNotIn('employee_access_token', self.session())

    def test_login_page_helper_line(self):
        r, body = self.get(f'{P}/login')
        self.assertEqual(r.status_code, 200)
        self.assertIn('Your login is created by the administrator. Use Change password after your first sign in.',
                      body)

    def test_already_logged_in_goes_to_dashboard(self):
        self.add_mechanic()
        self.login()
        r = self.client.get(f'{P}/login')
        self.assertEqual(r.status_code, 302)
        self.assertTrue(r.headers['Location'].endswith(f'{P}/'))

    def test_logout_keeps_admin_and_supplier_sessions(self):
        self.add_mechanic()
        with self.client.session_transaction() as s:
            s.update(access_token='admin-tok', refresh_token='admin-ref', user_email='staff@shop.mu',
                     supplier_access_token='sup-tok', supplier_refresh_token='sup-ref', supplier_id=3)
        self.login()
        r, flashes = self.post(f'{P}/logout')
        self.assertEqual(r.status_code, 302)
        s = self.session()
        for key in EMP_KEYS:
            self.assertNotIn(key, s)
        self.assertEqual(s['access_token'], 'admin-tok')
        self.assertEqual(s['supplier_access_token'], 'sup-tok')
        self.assertIn(('sign_out' in [c[1] for c in self.backend.calls]), (True,))

    def test_logout_is_post_only(self):
        self.assertEqual(self.client.get(f'{P}/logout').status_code, 405)

    def test_admin_and_supplier_logout_keep_employee_session(self):
        self.add_mechanic()
        self.login()
        with self.client.session_transaction() as s:
            s.update(access_token='admin-tok', refresh_token='admin-ref',
                     supplier_access_token='sup-tok', supplier_refresh_token='sup-ref', supplier_id=3)
        self.client.get('/auth/logout')
        self.client.post('/supplier-portal/logout')
        s = self.session()
        self.assertNotIn('access_token', s)
        self.assertNotIn('supplier_access_token', s)
        for key in EMP_KEYS:
            self.assertIn(key, s)

    def test_admin_or_supplier_session_does_not_grant_access(self):
        with self.client.session_transaction() as s:
            s.update(access_token='admin-tok', refresh_token='r', user_email='staff@shop.mu',
                     supplier_access_token='sup-tok', supplier_refresh_token='sup-ref', supplier_id=3)
        r = self.client.get(f'{P}/')
        self.assertEqual(r.status_code, 302)
        self.assertIn(f'{P}/login', r.headers['Location'])

    def test_employee_session_does_not_grant_admin_or_supplier(self):
        self.add_mechanic()
        self.login()
        r = self.client.get('/dashboard/')
        self.assertIn('/auth/login', r.headers['Location'])
        r = self.client.get('/supplier-portal/')
        self.assertIn('/supplier-portal/login', r.headers['Location'])

    def test_admin_login_still_rejects_employee_credentials(self):
        """Verify only: the admin login requires is_staff(), which is false for an employee."""
        class Resp:
            class session:
                access_token, refresh_token = 'emp-acc', 'emp-ref'

            class user:
                email = 'mia@shop.mu'
        self.db.auth.sign_in_with_password = lambda creds: Resp()
        self.db.auth.sign_out = lambda *a, **k: None
        self.db.rpc_handlers['is_staff'] = lambda db, params: False
        r = self.client.post('/auth/login', data={'email': 'mia@shop.mu', 'password': 'Secret123'},
                             follow_redirects=True)
        body = html.unescape(r.get_data(as_text=True))
        self.assertIn('This account is not authorised for the Admin Panel.', body)
        self.assertNotIn('access_token', self.session())

    def test_token_refresh_is_written_back(self):
        self.add_mechanic()
        self.login()
        before = self.session()
        self.backend.expired.add(before['employee_access_token'])
        r, body = self.get(f'{P}/')
        self.assertEqual(r.status_code, 200)
        after = self.session()
        self.assertNotEqual(after['employee_access_token'], before['employee_access_token'])
        self.assertNotEqual(after['employee_refresh_token'], before['employee_refresh_token'])
        self.assertIn(after['employee_access_token'], self.backend.access)

    def test_expired_session_redirects_and_clears_only_employee_keys(self):
        self.add_mechanic()
        self.login()
        with self.client.session_transaction() as s:
            s['access_token'] = 'admin-tok'
        self.backend.fail_set_session = True
        r, flashes = self.post(f'{P}/attendance/clock-in')
        self.assertIn(f'{P}/login', r.headers['Location'])
        self.assertIn('Your employee session has expired. Please sign in again.', flashes)
        s = self.session()
        for key in EMP_KEYS:
            self.assertNotIn(key, s)
        self.assertEqual(s['access_token'], 'admin-tok')
        self.assertEqual(self.rpc_calls('clock_in'), [])

    def test_unlinked_after_login_is_signed_out(self):
        uid = self.add_mechanic()
        self.login()
        self.backend.data[uid].tables['my_employee_profile'] = []     # link removed by the admin
        r = self.client.get(f'{P}/pay')
        self.assertIn(f'{P}/login', r.headers['Location'])
        s = self.session()
        self.assertNotIn('employee_access_token', s)
        self.assertIn('This login is not linked to an employee account.', [m for _, m in s.get('_flashes', [])])

    def test_session_employee_id_mismatch_signed_out(self):
        self.add_mechanic()
        self.login()
        with self.client.session_transaction() as s:
            s['employee_id'] = 99
        r = self.client.get(f'{P}/')
        self.assertIn(f'{P}/login', r.headers['Location'])
        self.assertNotIn('employee_access_token', self.session())

    def test_anonymous_requests_redirect_to_login(self):
        for path in ('/', '/attendance', '/pay', '/leave', '/jobs', '/password'):
            r = self.client.get(P + path)
            self.assertEqual(r.status_code, 302, path)
            self.assertIn(f'{P}/login', r.headers['Location'])
        for path in ('/attendance/clock-in', '/attendance/clock-out', '/leave/apply', '/leave/1/cancel',
                     '/jobs/1/take', '/jobs/1/release', '/password'):
            r = self.client.post(P + path)
            self.assertEqual(r.status_code, 302, path)
            self.assertIn(f'{P}/login', r.headers['Location'])
        self.assertEqual(self.backend.calls, [])


# =============================================================================
# 2. RENDERING
# =============================================================================

class RenderTests(PortalBase):
    def mechanic_with_data(self):
        t = today()
        now_utc = datetime.now(MU).astimezone()
        return self.add_mechanic(
            my_attendance=[
                {'attendance_id': 1, 'clock_in': '2026-11-02T04:00:00+00:00', 'clock_out': '2026-11-02T12:00:00+00:00',
                 'is_open': False, 'hours': 8, 'capped': False},
            ],
            my_pay_summary=[{'month_start': iso(t.replace(day=1)), 'hours_worked': 42.5, 'hourly_rate': 250,
                             'estimated_pay': 10625}],
            my_leave_requests=[{'leave_id': 1, 'leave_type': 'Annual', 'start_date': iso(t + timedelta(days=5)),
                                'end_date': iso(t + timedelta(days=6)), 'days': 2, 'reason': None,
                                'status': 'Applied', 'applied_date': iso(t)}],
            my_jobs=[job(11, t, '23:59:00'), job(12, t, '23:58:00', status='Cancelled'),
                     job(13, t + timedelta(days=1))],
            available_appointments=[job(21, t + timedelta(days=2), status='Pending'),
                                    job(22, t + timedelta(days=3), status='Pending')],
        ) if now_utc else None

    def test_mechanic_dashboard(self):
        self.mechanic_with_data()
        self.login()
        r, body = self.get(f'{P}/')
        self.assertEqual(r.status_code, 200)
        self.assertIn('Hello, Mia', body)
        self.assertIn('Mechanic', body)
        self.assertIn('Rs. 250.00 per hour', body)
        self.assertIn('Not clocked in', body)
        self.assertIn('42.50', body)
        self.assertIn('Rs. 10,625.00', body)
        self.assertIn('Annual: ', body)
        self.assertRegex(body, r'Jobs Today</span>\s*<span class="sp-stat-value">1</span>')
        self.assertRegex(body, r'Available Jobs</span>\s*<span class="sp-stat-value">2</span>')
        self.assertIn(f'href="{P}/jobs"', body)
        self.assert_shared_client_untouched()

    def test_non_mechanic_has_no_jobs_link_and_url_refused(self):
        self.add_clerk(available_appointments=[job(21, today() + timedelta(days=2), status='Pending')])
        self.login('carl@shop.mu')
        r, body = self.get(f'{P}/')
        self.assertEqual(r.status_code, 200)
        self.assertIn('Rs. 180.50 per hour', body)
        self.assertNotIn(f'href="{P}/jobs"', body)
        self.assertNotIn('Available Jobs', body)
        r, flashes = self.post(f'{P}/jobs/21/take')
        self.assertTrue(r.headers['Location'].endswith(f'{P}/'))
        self.assertIn('The Jobs page is only available to staff who take appointments.', flashes)
        r = self.client.get(f'{P}/jobs')
        self.assertEqual(r.status_code, 302)
        self.assertTrue(r.headers['Location'].endswith(f'{P}/'))
        self.client.post(f'{P}/jobs/21/release')
        self.assertEqual(self.rpc_calls('claim_appointment') + self.rpc_calls('release_appointment'), [])
        self.assertNotIn('available_appointments', [c[2] for c in self.backend.calls])

    def test_employee_with_no_data(self):
        self.add_mechanic()
        self.login()
        r, body = self.get(f'{P}/')
        self.assertIn('Not clocked in', body)
        self.assertIn('0.00', body)
        self.assertIn('Rs. 0.00', body)
        self.assertIn('No upcoming leave', body)
        r, body = self.get(f'{P}/attendance')
        self.assertIn('No shifts recorded yet.', body)
        r, body = self.get(f'{P}/pay')
        self.assertIn('No pay to show yet.', body)
        r, body = self.get(f'{P}/leave')
        self.assertIn('You have not applied for leave yet.', body)
        r, body = self.get(f'{P}/jobs')
        self.assertIn('No jobs are assigned to you.', body)
        self.assertIn('There are no jobs available right now.', body)
        r, body = self.get(f'{P}/password')
        self.assertEqual(r.status_code, 200)

    def test_open_shift_shown_on_dashboard_and_attendance(self):
        self.add_mechanic(my_attendance=[
            {'attendance_id': 5, 'clock_in': '2026-12-01T04:05:00+00:00', 'clock_out': None,
             'is_open': True, 'hours': 0, 'capped': False}])
        self.login()
        r, body = self.get(f'{P}/')
        self.assertIn('Clocked in since 08:05', body)      # 04:05 UTC is 08:05 in Mauritius
        self.assertIn(f'action="{P}/attendance/clock-out"', body)
        self.assertNotIn(f'action="{P}/attendance/clock-in"', body)
        r, body = self.get(f'{P}/attendance')
        self.assertIn('ep-row-open', body)
        self.assertIn('>Open</span>', body)
        self.assertIn('01 Dec 2026', body)

    def test_capped_shift_note(self):
        self.add_mechanic(my_attendance=[
            {'attendance_id': 6, 'clock_in': '2026-12-01T04:00:00+00:00', 'clock_out': '2026-12-02T06:00:00+00:00',
             'is_open': False, 'hours': 12, 'capped': True},
            {'attendance_id': 4, 'clock_in': '2026-11-30T04:00:00+00:00', 'clock_out': '2026-11-30T12:30:00+00:00',
             'is_open': False, 'hours': 8.5, 'capped': False}])
        self.login()
        r, body = self.get(f'{P}/attendance')
        self.assertEqual(body.count('Counted as 12 hours. Ask your manager to correct it.'), 1)
        self.assertIn('12.00', body)
        self.assertIn('10:00 (02 Dec)', body)    # clock out on another day shows the date
        self.assertIn('8.50', body)

    def test_attendance_lists_30_most_recent(self):
        rows = [{'attendance_id': i, 'clock_in': f'2026-10-{i:02d}T04:00:00+00:00',
                 'clock_out': f'2026-10-{i:02d}T08:00:00+00:00', 'is_open': False, 'hours': 4, 'capped': False}
                for i in range(1, 32)]
        self.add_mechanic(my_attendance=rows)
        self.login()
        r, body = self.get(f'{P}/attendance')
        self.assertEqual(body.count('<tr class="">'), 30)
        self.assertIn('31 Oct 2026', body)
        self.assertNotIn('01 Oct 2026', body)

    def test_view_failure_shows_friendly_message(self):
        self.add_mechanic()
        self.login()
        self.backend.fail_views.update({'my_attendance', 'my_pay_summary', 'my_leave_requests', 'my_jobs',
                                        'available_appointments'})
        for path, text in (('/', 'Some of your information could not be loaded.'),
                           ('/attendance', 'Your attendance could not be loaded.'),
                           ('/pay', 'Your pay summary could not be loaded.'),
                           ('/leave', 'Your leave requests could not be loaded.'),
                           ('/jobs', 'Your jobs could not be loaded.')):
            r, body = self.get(P + path)
            self.assertEqual(r.status_code, 200, path)
            self.assertIn(text, body)
            self.assertNotIn('Traceback', body)


# =============================================================================
# 3. CLOCK IN AND OUT
# =============================================================================

class ClockTests(PortalBase):
    def setUp(self):
        super().setUp()
        self.uid = self.add_mechanic()
        self.login()

    def shifts(self):
        return self.backend.view(self.uid, 'my_attendance')

    def test_clock_in_then_out(self):
        r, flashes = self.post(f'{P}/attendance/clock-in')
        self.assertTrue(r.headers['Location'].endswith(f'{P}/attendance'))
        self.assertTrue(any(m.startswith('You clocked in at ') for m in flashes))
        self.assertTrue(self.shifts()[0]['is_open'])
        r, flashes = self.post(f'{P}/attendance/clock-out')
        self.assertIn('You clocked out. This shift counts 7.50 hours.', flashes)
        self.assertFalse(self.shifts()[0]['is_open'])
        self.assert_shared_client_untouched()

    def test_double_clock_in(self):
        self.post(f'{P}/attendance/clock-in')
        r, flashes = self.post(f'{P}/attendance/clock-in')
        self.assertIn('You are already clocked in.', flashes)
        self.assertEqual(len(self.shifts()), 1)

    def test_clock_out_when_not_clocked_in(self):
        r, flashes = self.post(f'{P}/attendance/clock-out')
        self.assertIn('You are not clocked in.', flashes)

    def test_double_submit_clock_out(self):
        self.post(f'{P}/attendance/clock-in')
        r1, f1 = self.post(f'{P}/attendance/clock-out')
        r2, f2 = self.post(f'{P}/attendance/clock-out')
        self.assertEqual((r1.status_code, r2.status_code), (302, 302))
        self.assertIn('You are not clocked in.', f2)
        self.assertEqual(len(self.shifts()), 1)

    def test_clock_forms_block_double_click(self):
        r, body = self.get(f'{P}/attendance')
        self.assertRegex(body, r'<form method="POST" action="/employee-portal/attendance/clock-in" data-ep-once>')
        self.assertIn("form.dataset.epSent === '1'", body)
        self.assertIn('button.disabled = true', body)

    def test_hours_message_rounds_to_two_decimals(self):
        self.post(f'{P}/attendance/clock-in')
        self.backend.rpc_results['clock_out'] = 12
        r, flashes = self.post(f'{P}/attendance/clock-out')
        self.assertIn('You clocked out. This shift counts 12.00 hours.', flashes)

    def test_return_to_dashboard(self):
        r, flashes = self.post(f'{P}/attendance/clock-in', {'next': 'dashboard'})
        self.assertTrue(r.headers['Location'].endswith(f'{P}/'))
        r, flashes = self.post(f'{P}/attendance/clock-out', {'next': 'https://evil.example'})
        self.assertTrue(r.headers['Location'].endswith(f'{P}/attendance'))

    def test_unexpected_error_is_friendly(self):
        self.backend.rpc_errors['clock_in'] = 'connection reset'
        r, flashes = self.post(f'{P}/attendance/clock-in')
        self.assertIn('Could not clock you in. Please try again.', flashes)
        self.backend.rpc_errors['clock_out'] = 'NOT_EMPLOYEE'
        r, flashes = self.post(f'{P}/attendance/clock-out')
        self.assertIn('This login is not linked to an employee account.', flashes)

    def test_get_refused_on_actions(self):
        for path in ('/attendance/clock-in', '/attendance/clock-out'):
            self.assertEqual(self.client.get(P + path).status_code, 405)


# =============================================================================
# 4. LEAVE
# =============================================================================

class LeaveTests(PortalBase):
    def setUp(self):
        super().setUp()
        t = today()
        self.uid = self.add_mechanic(my_leave_requests=[
            {'leave_id': 1, 'leave_type': 'Annual', 'start_date': iso(t + timedelta(days=10)),
             'end_date': iso(t + timedelta(days=12)), 'days': 3, 'reason': 'Trip', 'status': 'Applied',
             'applied_date': iso(t - timedelta(days=1))},
            {'leave_id': 2, 'leave_type': 'Sick', 'start_date': iso(t - timedelta(days=20)),
             'end_date': iso(t - timedelta(days=19)), 'days': 2, 'reason': None, 'status': 'Approved',
             'applied_date': iso(t - timedelta(days=20))},
            {'leave_id': 3, 'leave_type': 'Personal', 'start_date': iso(t + timedelta(days=30)),
             'end_date': iso(t + timedelta(days=30)), 'days': 1, 'reason': None, 'status': 'Rejected',
             'applied_date': iso(t)},
            {'leave_id': 4, 'leave_type': 'Other', 'start_date': iso(t + timedelta(days=40)),
             'end_date': iso(t + timedelta(days=41)), 'days': 2, 'reason': None, 'status': 'Cancelled',
             'applied_date': iso(t)},
            {'leave_id': 5, 'leave_type': 'Annual', 'start_date': iso(t),
             'end_date': iso(t + timedelta(days=1)), 'days': 2, 'reason': None, 'status': 'Applied',
             'applied_date': iso(t - timedelta(days=3))},
        ])
        self.login()

    def apply(self, **fields):
        data = {'leave_type': 'Annual', 'start_date': iso(today() + timedelta(days=60)),
                'end_date': iso(today() + timedelta(days=61)), 'reason': ''}
        data.update(fields)
        r = self.client.post(f'{P}/leave/apply', data=data)
        return r, html.unescape(r.get_data(as_text=True))

    def test_form_and_list_render(self):
        r, body = self.get(f'{P}/leave')
        t = today()
        self.assertIn(f'min="{iso(t)}"', body)
        self.assertIn(f'data-min-sick="{iso(t - timedelta(days=3))}"', body)
        self.assertIn('<span id="reasonCount">0</span> / 255 characters', body)
        for status in ('applied', 'approved', 'rejected', 'cancelled'):
            self.assertIn(f'ep-leave-badge ep-leave-{status}', body)
        # Cancel only for Applied leave starting after today (leave 1), not leave 5 (starts today)
        self.assertIn(f'action="{P}/leave/1/cancel"', body)
        for leave_id in (2, 3, 4, 5):
            self.assertNotIn(f'action="{P}/leave/{leave_id}/cancel"', body)
        self.assertIn('data-ep-confirm="Cancel this annual leave from', body)

    def test_applied_date_shown_in_mauritius_time(self):
        """applied_date is a UTC timestamptz: 21:30 UTC on 10 Dec is 11 Dec in Mauritius."""
        rows = self.backend.data[self.uid].tables['my_leave_requests']
        rows[0]['applied_date'] = '2026-12-10T21:30:00+00:00'
        r, body = self.get(f'{P}/leave')
        row = body[body.index(f'action="{P}/leave/1/cancel"') - 2000:body.index(f'action="{P}/leave/1/cancel"')]
        self.assertIn('11 Dec 2026', row)
        self.assertNotIn('10 Dec 2026', row)

    def test_apply_success(self):
        start, end = today() + timedelta(days=60), today() + timedelta(days=61)
        r = self.client.post(f'{P}/leave/apply', data={'leave_type': 'Annual', 'start_date': iso(start),
                                                       'end_date': iso(end), 'reason': ' Family '},
                             follow_redirects=True)
        body = html.unescape(r.get_data(as_text=True))
        self.assertIn('Your leave application was recorded. Approval is not required at this stage.', body)
        call = [c for c in self.backend.data[self.uid].rpc_calls if c[0] == 'apply_for_leave'][0]
        self.assertEqual(call[1], {'p_type': 'Annual', 'p_start': iso(start), 'p_end': iso(end), 'p_reason': 'Family'})
        self.assertEqual(self.backend.view(self.uid, 'my_leave_requests')[-1]['status'], 'Applied')
        self.assert_shared_client_untouched()

    def test_empty_reason_sent_as_null(self):
        self.apply()
        call = [c for c in self.backend.data[self.uid].rpc_calls if c[0] == 'apply_for_leave'][0]
        self.assertIsNone(call[1]['p_reason'])

    def assert_refused(self, body, message):
        self.assertIn(message, body)
        self.assertEqual(self.rpc_calls('apply_for_leave'), [])

    def test_all_missing_errors_shown_together(self):
        r, body = self.apply(leave_type='', start_date='', end_date='')
        self.assertEqual(r.status_code, 200)
        for msg in ('Leave type is required.', 'Start date is required.', 'End date is required.'):
            self.assertIn(msg, body)
        self.assertEqual(self.rpc_calls('apply_for_leave'), [])

    def test_invalid_type_and_dates(self):
        r, body = self.apply(leave_type='Holiday', start_date='31/12/2026', end_date='x')
        self.assertIn('Please choose a valid leave type.', body)
        self.assertIn('Please enter a valid start date.', body)
        self.assertIn('Please enter a valid end date.', body)
        self.assertEqual(self.rpc_calls('apply_for_leave'), [])

    def test_end_before_start(self):
        r, body = self.apply(start_date=iso(today() + timedelta(days=60)), end_date=iso(today() + timedelta(days=59)))
        self.assert_refused(body, 'The end date must be on or after the start date.')

    def test_max_60_days(self):
        start = today() + timedelta(days=100)
        r, body = self.apply(start_date=iso(start), end_date=iso(start + timedelta(days=60)))
        self.assert_refused(body, 'A leave request can cover at most 60 days.')
        r, body = self.apply(start_date=iso(start), end_date=iso(start + timedelta(days=59)))
        self.assertEqual(r.status_code, 302)

    def test_start_in_past_refused(self):
        r, body = self.apply(start_date=iso(today() - timedelta(days=1)), end_date=iso(today()))
        self.assert_refused(body, 'The start date cannot be in the past.')

    def test_backdated_sick_leave(self):
        r, body = self.apply(leave_type='Sick', start_date=iso(today() - timedelta(days=4)),
                             end_date=iso(today() - timedelta(days=4)))
        self.assert_refused(body, 'Sick leave can start at most 3 days ago.')
        self.assertIn(f'min="{iso(today() - timedelta(days=3))}"', body)     # Sick keeps the sick min
        r, body = self.apply(leave_type='Sick', start_date=iso(today() - timedelta(days=3)),
                             end_date=iso(today() - timedelta(days=3)))
        self.assertEqual(r.status_code, 302)

    def test_reason_length_and_counter(self):
        r, body = self.apply(reason='x' * 256)
        self.assert_refused(body, 'The reason must be 255 characters or fewer.')
        self.assertIn('<span id="reasonCount">256</span> / 255 characters', body)
        r, body = self.apply(reason='y' * 255)
        self.assertEqual(r.status_code, 302)

    def test_overlap_with_own_leave(self):
        t = today()
        r, body = self.apply(start_date=iso(t + timedelta(days=12)), end_date=iso(t + timedelta(days=14)))
        self.assert_refused(body, 'You already have leave applied for or approved on some of these dates.')
        # Overlap with Cancelled or Rejected leave is allowed
        r, body = self.apply(start_date=iso(t + timedelta(days=40)), end_date=iso(t + timedelta(days=41)))
        self.assertEqual(r.status_code, 302)

    def test_every_database_error_is_mapped(self):
        for code, (field, message) in ep_svc.LEAVE_MESSAGES.items():
            self.backend.rpc_errors['apply_for_leave'] = code
            r = self.client.post(f'{P}/leave/apply', data={
                'leave_type': 'Annual', 'start_date': iso(today() + timedelta(days=70)),
                'end_date': iso(today() + timedelta(days=70))}, follow_redirects=True)
            body = html.unescape(r.get_data(as_text=True))
            self.assertIn(message, body, code)
            self.assertNotIn(code, body)
        self.backend.rpc_errors['apply_for_leave'] = 'something odd'
        r, body = self.apply()
        self.assertIn('Your leave application could not be recorded. Please try again.', body)

    def test_cancel_allowed(self):
        r, flashes = self.post(f'{P}/leave/1/cancel')
        self.assertIn('Your leave request was cancelled.', flashes)
        self.assertEqual(self.backend.view(self.uid, 'my_leave_requests')[0]['status'], 'Cancelled')

    def test_cancel_not_allowed(self):
        for leave_id in (5, 2, 999):
            r, flashes = self.post(f'{P}/leave/{leave_id}/cancel')
            self.assertEqual(r.status_code, 302)
            self.assertTrue(any('can no longer be cancelled' in m for m in flashes), leave_id)

    def test_cancel_error_is_friendly(self):
        self.backend.rpc_errors['cancel_my_leave'] = 'boom'
        r, flashes = self.post(f'{P}/leave/1/cancel')
        self.assertIn('Your leave request could not be cancelled. Please try again.', flashes)

    def test_get_refused_on_actions(self):
        self.assertEqual(self.client.get(f'{P}/leave/apply').status_code, 405)
        self.assertEqual(self.client.get(f'{P}/leave/1/cancel').status_code, 405)


# =============================================================================
# 5. JOBS
# =============================================================================

class JobsTests(PortalBase):
    def setUp(self):
        super().setUp()
        t = today()
        soon = datetime.now(MU) + timedelta(hours=1)
        self.uid = self.add_mechanic(
            my_jobs=[job(11, t + timedelta(days=2), '09:00:00'),
                     job(12, soon.date(), soon.strftime('%H:%M:00')),
                     job(13, t - timedelta(days=5), status='Completed'),
                     job(14, t + timedelta(days=1), status='In Progress')],
            available_appointments=[job(21, t + timedelta(days=3), '11:30:00', status='Pending',
                                        customer_name='Bob K.', services=None)])
        self.login()

    def test_jobs_page(self):
        r, body = self.get(f'{P}/jobs')
        self.assertEqual(r.status_code, 200)
        self.assertIn('Alice M.', body)
        self.assertIn('Bob K.', body)
        self.assertIn('Not specified', body)
        self.assertIn('Honda CB Shine', body)
        self.assertIn('AB 123', body)
        self.assertIn('11:30', body)
        self.assertIn(f'action="{P}/jobs/21/take"', body)
        self.assertIn(f'action="{P}/jobs/11/release"', body)       # Confirmed, 2 days ahead
        self.assertNotIn(f'action="{P}/jobs/12/release"', body)    # Confirmed, starts within 2 hours
        self.assertNotIn(f'action="{P}/jobs/14/release"', body)    # not Confirmed
        self.assertIn('data-ep-confirm="Take the job on', body)
        self.assertIn('data-ep-confirm="Release the job on', body)
        # Upcoming first, then the last 30 days
        self.assertLess(body.index(f'{P}/jobs/11/release'), body.index('Last 30 Days'))
        self.assertGreater(body.index('appt-status-completed'), body.index('Last 30 Days'))
        self.assertNotIn('57001234', body)
        self.assertNotRegex(body.lower(), r'phone')

    def test_take_job_success(self):
        r, flashes = self.post(f'{P}/jobs/21/take')
        self.assertTrue(r.headers['Location'].endswith(f'{P}/jobs'))
        self.assertIn('The job is now yours and has been confirmed.', flashes)
        self.assertEqual(self.backend.view(self.uid, 'my_jobs')[-1]['status'], 'Confirmed')
        self.assert_shared_client_untouched()

    def test_take_job_errors(self):
        expected = {
            'NOT_AVAILABLE': 'Someone else took this job or it is no longer available.',
            'ON_LEAVE': 'You have applied for leave on that day.',
            'SLOT_CONFLICT': 'You already have a job at that time.',
            'NOT_A_MECHANIC': 'Only staff who take appointments can take jobs.',
            'NOT_EMPLOYEE': 'This login is not linked to an employee account.',
            'weird failure': 'The job could not be taken. Please try again.',
        }
        for code, message in expected.items():
            self.backend.rpc_errors['claim_appointment'] = code
            r, flashes = self.post(f'{P}/jobs/21/take')
            self.assertEqual(r.status_code, 302)
            self.assertIn(message, flashes, code)

    def test_take_false_result(self):
        self.backend.rpc_results['claim_appointment'] = False
        r, flashes = self.post(f'{P}/jobs/21/take')
        self.assertIn('Someone else took this job or it is no longer available.', flashes)

    def test_stale_page_never_errors(self):
        self.post(f'{P}/jobs/21/take')
        r, flashes = self.post(f'{P}/jobs/21/take')         # second tab, job already gone
        self.assertEqual(r.status_code, 302)
        self.assertIn('Someone else took this job or it is no longer available.', flashes)
        r, flashes = self.post(f'{P}/jobs/999999/release')
        self.assertEqual(r.status_code, 302)
        self.assertIn('This job can no longer be released online. Please contact your manager.', flashes)

    def test_release(self):
        r, flashes = self.post(f'{P}/jobs/11/release')
        self.assertIn('The job was released and is available to other mechanics again.', flashes)
        self.backend.rpc_results['release_appointment'] = False
        r, flashes = self.post(f'{P}/jobs/12/release')
        self.assertIn('This job can no longer be released online. Please contact your manager.', flashes)
        self.backend.rpc_errors['release_appointment'] = 'boom'
        r, flashes = self.post(f'{P}/jobs/12/release')
        self.assertIn('The job could not be released. Please try again.', flashes)

    def test_get_refused_on_actions(self):
        self.assertEqual(self.client.get(f'{P}/jobs/21/take').status_code, 405)
        self.assertEqual(self.client.get(f'{P}/jobs/11/release').status_code, 405)

    def test_ids_must_be_integers(self):
        self.assertEqual(self.client.post(f'{P}/jobs/abc/take').status_code, 404)


# =============================================================================
# 6. PAY
# =============================================================================

class PayTests(PortalBase):
    def test_pay_table(self):
        this = today().replace(day=1)
        two_ago = ep_svc.months_back(this, 2)
        eight_ago = ep_svc.months_back(this, 8)
        self.add_mechanic(my_pay_summary=[
            {'month_start': iso(this), 'hours_worked': 10.25, 'hourly_rate': 250, 'estimated_pay': 2562.5},
            {'month_start': iso(two_ago), 'hours_worked': 100, 'hourly_rate': 250, 'estimated_pay': 25000},
            {'month_start': iso(eight_ago), 'hours_worked': 1, 'hourly_rate': 250, 'estimated_pay': 250},
        ])
        self.login()
        r, body = self.get(f'{P}/pay')
        self.assertIn(this.strftime('%B %Y'), body)
        self.assertIn(two_ago.strftime('%B %Y'), body)
        self.assertNotIn(eight_ago.strftime('%B %Y'), body)
        self.assertEqual(body.count('ep-row-current'), 1)
        self.assertIn('This month', body)
        self.assertIn('Rs. 2,562.50', body)
        self.assertIn('Rs. 25,000.00', body)
        self.assertRegex(body, r'Total</th>\s*<th class="text-end">110.25</th>\s*<th></th>\s*'
                               r'<th class="text-end">Rs. 27,562.50</th>')
        self.assertIn('This is a gross estimate based on clocked hours multiplied by your role\'s hourly rate. '
                      'It does not include deductions, contributions or adjustments and is not a payslip.', body)
        self.assertLess(body.index(this.strftime('%B %Y')), body.index(two_ago.strftime('%B %Y')))
        self.assertIn(('my_pay_summary', 'gte', 'month_start', iso(ep_svc.months_back(this, 5))),
                      self.backend.data['user-1'].log)

    def test_pay_empty_state(self):
        self.add_mechanic()
        self.login()
        r, body = self.get(f'{P}/pay')
        self.assertIn('No pay to show yet.', body)
        self.assertIn('is not a payslip', body)

    def test_months_back(self):
        from datetime import date
        self.assertEqual(ep_svc.months_back(date(2027, 1, 1), 5), date(2026, 8, 1))
        self.assertEqual(ep_svc.months_back(date(2026, 12, 1), 11), date(2026, 1, 1))
        self.assertEqual(ep_svc.months_back(date(2026, 12, 1), 12), date(2025, 12, 1))


# =============================================================================
# 7. PASSWORD
# =============================================================================

class PasswordTests(PortalBase):
    def setUp(self):
        super().setUp()
        self.add_mechanic()
        self.login()
        self.tokens = (self.session()['employee_access_token'], self.session()['employee_refresh_token'])

    def change(self, current='Secret123', new='NewPass99', confirm=None):
        r = self.client.post(f'{P}/password', data={'current_password': current, 'new_password': new,
                                                    'confirm_password': new if confirm is None else confirm})
        return r, html.unescape(r.get_data(as_text=True))

    def updates(self):
        return [c for c in self.backend.calls if c[1] == 'update_user']

    def test_wrong_current_password(self):
        r, body = self.change(current='wrong')
        self.assertIn('The current password is incorrect.', body)
        self.assertEqual(self.updates(), [])

    def test_weak_passwords(self):
        for new, message in (('short1', 'must be 8 to 72 characters long'),
                             ('a1' * 37, 'must be 8 to 72 characters long'),
                             ('lettersonly', 'at least one letter and one number'),
                             ('1234567890', 'at least one letter and one number'),
                             ('', 'New password is required.')):
            sign_ins = len([c for c in self.backend.calls if c[1] == 'sign_in'])
            r, body = self.change(new=new)
            self.assertIn(message, body, new)
            self.assertEqual(len([c for c in self.backend.calls if c[1] == 'sign_in']), sign_ins)
        r, body = self.change(confirm='Different1')
        self.assertIn('The two new passwords do not match.', body)
        self.assertEqual(self.updates(), [])

    def test_success_keeps_session(self):
        r = self.client.post(f'{P}/password', data={'current_password': 'Secret123', 'new_password': 'NewPass99',
                                                    'confirm_password': 'NewPass99'}, follow_redirects=True)
        body = html.unescape(r.get_data(as_text=True))
        self.assertIn('Your password was changed.', body)
        update = self.updates()[0]
        employee_client = self.backend.clients[update[0] - 1]
        self.assertEqual(employee_client.authorised, 'user-1')
        # Re-authentication ran on a different, throwaway client that was signed out again
        check = [c for c in self.backend.calls if c[1] == 'sign_in'][-1]
        self.assertNotEqual(check[0], update[0])
        self.assertIn((check[0], 'sign_out', 'local'), self.backend.calls)
        self.assertEqual(self.backend.users['mia@shop.mu']['password'], 'NewPass99')
        self.assertEqual((self.session()['employee_access_token'], self.session()['employee_refresh_token']),
                         self.tokens)
        r, body = self.get(f'{P}/')
        self.assertEqual(r.status_code, 200)
        self.assert_shared_client_untouched()

    def test_update_failure_friendly(self):
        self.backend.fail_update_user = 'New password should be different from the old password.'
        r, body = self.change()
        self.assertIn('The new password must be different from the current one.', body)
        self.backend.fail_update_user = 'network down'
        r, body = self.change()
        self.assertIn('Your password could not be changed. Please try again.', body)


# =============================================================================
# 8. SECURITY CHECKS
# =============================================================================

PORTAL_FILES = sorted(glob.glob(os.path.join(REPO, 'app', 'modules', 'employee_portal', '*.py'))
                      + glob.glob(os.path.join(REPO, 'app', 'templates', 'employee_portal', '*.html')))


class SecurityTests(PortalBase):
    def full_journey(self):
        t = today()
        uid = self.add_mechanic(
            my_attendance=[{'attendance_id': 1, 'clock_in': '2026-12-01T04:00:00+00:00',
                            'clock_out': '2026-12-01T10:00:00+00:00', 'is_open': False, 'hours': 6, 'capped': True}],
            my_pay_summary=[{'month_start': iso(t.replace(day=1)), 'hours_worked': 6, 'hourly_rate': 250,
                             'estimated_pay': 1500}],
            my_leave_requests=[{'leave_id': 1, 'leave_type': 'Annual', 'start_date': iso(t + timedelta(days=9)),
                                'end_date': iso(t + timedelta(days=9)), 'days': 1, 'reason': 'x',
                                'status': 'Applied', 'applied_date': iso(t)}],
            my_jobs=[job(11, t + timedelta(days=2))],
            available_appointments=[job(21, t + timedelta(days=3), status='Pending')])
        self.login()
        bodies = []
        for path in ('/', '/attendance', '/pay', '/leave', '/jobs', '/password', '/login'):
            r, body = self.get(P + path)
            bodies.append(body)
        for path, data in (('/attendance/clock-in', {}), ('/attendance/clock-out', {}),
                           ('/leave/apply', {'leave_type': 'Annual', 'start_date': iso(t + timedelta(days=20)),
                                             'end_date': iso(t + timedelta(days=20))}),
                           ('/leave/1/cancel', {}), ('/jobs/21/take', {}), ('/jobs/11/release', {}),
                           ('/password', {'current_password': 'Secret123', 'new_password': 'Another12',
                                          'confirm_password': 'Another12'})):
            r, body = self.follow(P + path, data)
            self.assertEqual(r.status_code, 200, path)
            bodies.append(body)
        self.client.post(f'{P}/logout')
        r, body = self.get(f'{P}/login')
        bodies.append(body)
        return uid, bodies

    def test_shared_client_never_used(self):
        self.full_journey()
        self.assert_shared_client_untouched()
        self.assertTrue(self.backend.calls)

    def test_only_views_and_portal_functions(self):
        self.full_journey()
        tables = {c[2] for c in self.backend.calls if c[1] == 'table'}
        self.assertTrue(tables <= set(VIEWS), tables)
        rpcs = {c[2] for c in self.backend.calls if c[1] == 'rpc'}
        self.assertTrue(rpcs <= {'clock_in', 'clock_out', 'apply_for_leave', 'cancel_my_leave',
                                 'claim_appointment', 'release_appointment'}, rpcs)

    def test_no_select_all(self):
        self.full_journey()
        self.assertTrue(self.backend.selects)
        for view, columns in self.backend.selects:
            self.assertNotIn('*', columns, view)
        for path in PORTAL_FILES:
            if path.endswith('.py'):
                self.assertNotRegex(open(path, encoding='utf-8').read(), r"select\(\s*['\"]\*", path)

    def test_no_audit_labels_or_em_dash(self):
        uid, bodies = self.full_journey()
        for body in bodies:
            for label in AUDIT_LABELS:
                self.assertNotIn(label, body)
            self.assertNotIn('Traceback', body)
        files = PORTAL_FILES + [os.path.join(REPO, 'tests', 'test_employee_portal.py'),
                                os.path.join(REPO, 'tests', 'employee_portal_fake.py'),
                                os.path.join(REPO, 'tests', 'employee_portal_mutate.py')]
        for path in files:
            self.assertNotIn(chr(0x2014), open(path, encoding='utf-8').read(), path)

    def test_no_shared_client_or_service_role_in_portal_code(self):
        for path in PORTAL_FILES:
            text = open(path, encoding='utf-8').read()
            self.assertNotIn('supabase_admin', text, path)
            self.assertNotIn('SERVICE_KEY', text, path)
            self.assertNotRegex(text, r'from app\.supabase_client import [^\n]*\bsupabase\b', path)
        decorators = open(os.path.join(REPO, 'app', 'modules', 'employee_portal', 'decorators.py'),
                          encoding='utf-8').read()
        self.assertIn('auto_refresh_token=False', decorators)

    def test_every_state_change_is_post(self):
        for rule in APP.url_map.iter_rules():
            if not rule.endpoint.startswith('employee_portal.'):
                continue
            name = rule.endpoint.split('.', 1)[1]
            if name in ('login', 'password', 'new_sale'):
                self.assertEqual(rule.methods - {'HEAD', 'OPTIONS'}, {'GET', 'POST'}, name)
            elif name in ('dashboard', 'attendance', 'pay', 'leave', 'jobs', 'deliveries', 'sales', 'sale_view',
                          'sale_payments', 'sale_customers', 'job_parts'):
                self.assertEqual(rule.methods - {'HEAD', 'OPTIONS'}, {'GET'}, name)
            else:
                self.assertEqual(rule.methods - {'OPTIONS'}, {'POST'}, name)

    def test_other_employee_data_never_requested(self):
        self.full_journey()
        log = self.backend.data['user-1'].log
        self.assertFalse([e for e in log if len(e) == 4 and e[2] in ('employee_id', 'Employee_EmployeeID')])


if __name__ == '__main__':
    unittest.main()
