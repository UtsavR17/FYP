"""
Task 50 Stage B: Admin Panel support for the Employee Portal.

Role mechanic flag, Employee email and portal login (create, reset, delete, shared logins),
Employee list badges, Employee Leaves list, Attendance summary and Close shift, the
appointment leave warning, dashboard tiles and the sidebar.

Run from the repo root:  venv/Scripts/python -W ignore tests/test_admin_employee_portal.py
"""
import html
import os
import re
import subprocess
import unittest
from datetime import datetime, timedelta, timezone

from harness import APP, REPO, Base

import app.modules.attendance.routes as att

MU = timezone(timedelta(hours=4))
UTC = timezone.utc
AUDIT_LABELS = ('Created_By', 'Updated_By', 'Date_Created', 'Date_Updated', 'Created By', 'Updated By',
                'Date Created', 'Last Updated')
SHARED_MSG = ('This login is also used for another account (online shop, supplier, staff or another '
              'employee). The password cannot be reset here.')


def today():
    return datetime.now(MU).date()


def iso(d):
    return d.isoformat()


def utc_iso(dt):
    return dt.astimezone(UTC).isoformat()


def tables():
    t = today()
    return {
        'Role': [{'Role_ID': 1, 'Role_Name': 'Mechanic', 'HourlyRate': 250, 'CanTakeAppointments': True},
                 {'Role_ID': 2, 'Role_Name': 'Cashier', 'HourlyRate': 180.5, 'CanTakeAppointments': False}],
        'Employee': [
            {'EmployeeID': 1, 'FirstName': 'Mia', 'LastName': 'Mechanic', 'Phone': '5001', 'Role_Role_ID': 1,
             'SupervisorID': 3, 'Email': 'mia@shop.mu', 'AuthUserID': 'auth-mia'},
            {'EmployeeID': 2, 'FirstName': 'Carl', 'LastName': 'Clerk', 'Phone': '5002', 'Role_Role_ID': 2,
             'SupervisorID': 3, 'Email': None, 'AuthUserID': None},
            {'EmployeeID': 3, 'FirstName': 'Sam', 'LastName': 'Boss', 'Phone': '5003', 'Role_Role_ID': 2,
             'SupervisorID': None, 'Email': 'sam@shop.mu', 'AuthUserID': None},
            {'EmployeeID': 4, 'FirstName': 'Pia', 'LastName': 'Parts', 'Phone': '5004', 'Role_Role_ID': 1,
             'SupervisorID': None, 'Email': 'pia@shop.mu', 'AuthUserID': None},
        ],
        'Customer': [], 'Supplier': [], 'Supplier_Application': [], 'Staff_User': [],
        'Leave_Request': [
            {'LeaveID': 1, 'Employee_EmployeeID': 1, 'LeaveType': 'Annual', 'StartDate': iso(t),
             'EndDate': iso(t + timedelta(days=2)), 'Reason': 'Trip', 'Status': 'Applied',
             'AppliedAt': '2026-12-10T21:00:00+00:00', 'Created_By': 'x@y'},
            {'LeaveID': 2, 'Employee_EmployeeID': 2, 'LeaveType': 'Sick', 'StartDate': iso(t - timedelta(days=9)),
             'EndDate': iso(t - timedelta(days=8)), 'Reason': None, 'Status': 'Approved',
             'AppliedAt': '2026-11-01T08:00:00+00:00', 'Created_By': 'x@y'},
            {'LeaveID': 3, 'Employee_EmployeeID': 4, 'LeaveType': 'Personal', 'StartDate': iso(t),
             'EndDate': iso(t + timedelta(days=2)), 'Reason': None, 'Status': 'Rejected',
             'AppliedAt': '2026-11-02T08:00:00+00:00', 'Created_By': 'x@y'},
        ],
        'Attendance': [],
        'Customer_bike': [{'BikeID': 1, 'RegistrationNumber': 'AB1', 'VIN': 'V1', 'Year': 2019,
                           'Model_Model_No': 1, 'Customer_CustomerID': 1}],
        'Model': [{'Model_No': 1, 'Brand_Brand_ID': 1, 'Description': 'CB Shine'}],
        'Brand': [{'Brand_ID': 1, 'Brand_Name': 'Honda'}],
        'Appointment': [{'AppointmentID': 1, 'Customer_bike_BikeID': 1, 'Employee_EmployeeID': 2,
                         'Appointment_Date': iso(t + timedelta(days=30)), 'Appointment_time': '09:00:00',
                         'AppointmentType': 'Service', 'Status': 'Confirmed'}],
    }


class AdminBase(Base):
    tables = staticmethod(tables)

    def setUp(self):
        super().setUp()
        self.db.auth.admin.add_user('auth-mia', 'mia@shop.mu')

    def flashes_after(self, path, data=None):
        r, body, flashes = self.post(path, data)
        return r, [html.unescape(str(f)) for f in flashes]

    def admin(self):
        return self.db.auth.admin

    def log_ops(self, table, op='select'):
        return [e for e in self.db.log if len(e) == 3 and e[0] == table and e[1] == op]


# =============================================================================
# 1. PAGES RENDER
# =============================================================================

class PagesTests(AdminBase):
    def test_new_and_changed_pages_render(self):
        for path in ('/employee-leaves/', '/attendance/', '/employees/', '/employees/edit/1', '/employees/edit/2',
                     '/employees/create', '/roles/', '/roles/create', '/roles/edit/1', '/dashboard/',
                     '/appointments/create', '/appointments/'):
            r, body = self.get(path)
            self.assertEqual(r.status_code, 200, path)
            self.assertNotIn('Traceback', body)
            for label in AUDIT_LABELS:
                self.assertNotIn(label, body, (path, label))

    def test_new_routes_require_login(self):
        with self.client.session_transaction() as s:
            s.clear()
        for path in ('/employee-leaves/', '/attendance/'):
            r = self.client.get(path)
            self.assertIn('/auth/login', r.headers['Location'], path)
        for path in ('/attendance/1/close', '/employees/1/create-login', '/employees/1/reset-password'):
            r = self.client.post(path)
            self.assertIn('/auth/login', r.headers['Location'], path)
        self.assertEqual(self.admin().calls, [])

    def test_state_changes_are_post_only(self):
        for path in ('/attendance/1/close', '/employees/1/create-login', '/employees/1/reset-password'):
            self.assertEqual(self.client.get(path).status_code, 405, path)
        endpoints = {r.endpoint: r.methods for r in APP.url_map.iter_rules()}
        self.assertEqual(endpoints['employee_leave.index'] - {'HEAD', 'OPTIONS'}, {'GET'})
        self.assertNotIn('employee_leave.create', endpoints)
        self.assertEqual([e for e in endpoints if e.startswith('employee_leave.')], ['employee_leave.index'])
        self.assertEqual(sorted(e for e in endpoints if e.startswith('attendance.')),
                         ['attendance.close_shift', 'attendance.index'])


# =============================================================================
# 2. ROLE MECHANIC FLAG
# =============================================================================

class RoleTests(AdminBase):
    def test_create_with_and_without_checkbox(self):
        self.post('/roles/create', {'Role_Name': 'Fitter', 'HourlyRate': '200', 'CanTakeAppointments': 'on'})
        self.post('/roles/create', {'Role_Name': 'Cleaner', 'HourlyRate': '100'})
        self.assertIs(self.rows('Role', Role_Name='Fitter')[0]['CanTakeAppointments'], True)
        self.assertIs(self.rows('Role', Role_Name='Cleaner')[0]['CanTakeAppointments'], False)

    def test_edit_shows_and_saves_flag(self):
        r, body = self.get('/roles/edit/1')
        self.assertRegex(body, r'id="CanTakeAppointments"\s+name="CanTakeAppointments" value="on"\s+checked')
        r, body = self.get('/roles/edit/2')
        self.assertNotRegex(body, r'name="CanTakeAppointments" value="on"\s+checked')
        self.post('/roles/edit/1', {'Role_Name': 'Mechanic', 'HourlyRate': '250'})
        self.assertIs(self.rows('Role', Role_ID=1)[0]['CanTakeAppointments'], False)
        self.post('/roles/edit/2', {'Role_Name': 'Cashier', 'HourlyRate': '180.5', 'CanTakeAppointments': 'on'})
        self.assertIs(self.rows('Role', Role_ID=2)[0]['CanTakeAppointments'], True)

    def test_validation_unchanged_and_checkbox_kept_on_error(self):
        r, body, _ = self.post('/roles/create', {'Role_Name': '', 'HourlyRate': 'x', 'CanTakeAppointments': 'on'})
        self.assertIn('Role name is required.', body)
        self.assertIn('Hourly rate must be a valid number of 0 or more.', body)
        self.assertRegex(body, r'value="on"\s+checked')
        self.assertEqual(len(self.rows('Role')), 2)

    def test_list_mechanic_column(self):
        r, body = self.get('/roles/')
        self.assertIn('<th>Mechanic</th>', body)
        self.assertIn('emp-flag-badge emp-flag-yes">Yes', body)
        self.assertIn('emp-flag-badge emp-flag-no">No', body)


# =============================================================================
# 3. EMPLOYEE EMAIL, PORTAL LOGIN, DELETE AND LIST
# =============================================================================

def employee_form(**kw):
    data = {'FirstName': 'New', 'LastName': 'Person', 'Phone': '5999', 'Role_Role_ID': '2', 'SupervisorID': '',
            'Email': ''}
    data.update(kw)
    return data


class EmployeeEmailTests(AdminBase):
    def test_email_normalised_and_empty_saved_as_null(self):
        self.post('/employees/create', employee_form(Email='  New.Person@Shop.MU '))
        self.assertEqual(self.rows('Employee', FirstName='New')[0]['Email'], 'new.person@shop.mu')
        self.post('/employees/create', employee_form(FirstName='Blank'))
        self.assertIsNone(self.rows('Employee', FirstName='Blank')[0]['Email'])
        self.post('/employees/edit/1', employee_form(FirstName='Mia', LastName='Mechanic', Email=''))
        self.assertIsNone(self.rows('Employee', EmployeeID=1)[0]['Email'])
        self.post('/employees/edit/2', employee_form(FirstName='Carl', Email='CARL@Shop.mu'))
        self.assertEqual(self.rows('Employee', EmployeeID=2)[0]['Email'], 'carl@shop.mu')

    def test_email_validation(self):
        r, body, _ = self.post('/employees/create', employee_form(Email='not-an-email'))
        self.assertIn('Please enter a valid email address.', body)
        r, body, _ = self.post('/employees/create', employee_form(Email='a' * 93 + '@shop.mu'))
        self.assertIn('Email must not exceed 100 characters.', body)
        self.assertEqual(self.rows('Employee', FirstName='New'), [])
        # Other field errors are collected with the email error
        r, body, _ = self.post('/employees/create', employee_form(FirstName='', Email='bad'))
        self.assertIn('First name is required.', body)
        self.assertIn('Please enter a valid email address.', body)

    def test_duplicate_email(self):
        dup = Exception('duplicate key value violates unique constraint "Employee_Email_unique_ci"')
        self.db.raise_on[('Employee', 'insert')] = dup
        r, body, flashes = self.post('/employees/create', employee_form(Email='mia@shop.mu'))
        self.assertIn('This email is already used by another employee.', body)
        self.assertEqual(flashes, [])
        self.db.raise_on[('Employee', 'update')] = dup
        r, body, flashes = self.post('/employees/edit/2', employee_form(FirstName='Carl', Email='mia@shop.mu'))
        self.assertIn('This email is already used by another employee.', body)

    def test_other_insert_errors_unchanged(self):
        self.db.raise_on[('Employee', 'insert')] = Exception('network down')
        r, body, flashes = self.post('/employees/create', employee_form(Email='x@y.mu'))
        self.assertIn('Could not add employee: network down', body)

    def test_email_search(self):
        r, body = self.get('/employees/?q=pia@shop')
        self.assertIn('Pia', body)
        self.assertNotIn('Carl', body)
        r, body = self.get('/employees/?q=5002')          # phone search unchanged
        self.assertIn('Carl', body)


class PortalLoginTests(AdminBase):
    def test_edit_page_portal_card(self):
        r, body = self.get('/employees/edit/4')
        self.assertIn('Portal Access', body)
        self.assertIn('action="/employees/4/create-login"', body)
        r, body = self.get('/employees/edit/2')
        self.assertIn('Add an email address above and save the employee before creating a portal login.', body)
        self.assertNotIn('action="/employees/2/create-login"', body)
        r, body = self.get('/employees/edit/1')
        self.assertIn('Portal login active', body)
        self.assertIn('http://localhost/employee-portal/login', body)
        self.assertIn('action="/employees/1/reset-password"', body)
        self.assertNotIn('create-login', body)
        r, body = self.get('/employees/create')
        self.assertNotIn('Portal Access', body)

    def test_create_login_success_shows_password_once(self):
        r, flashes = self.flashes_after('/employees/4/create-login')
        self.assertTrue(r.headers['Location'].endswith('/employees/edit/4'))
        self.assertEqual(self.admin().calls, [('create_user', 'pia@shop.mu')])
        attrs = self.admin().attributes[0][1]
        self.assertTrue(attrs['email_confirm'])
        password = attrs['password']
        self.assertGreaterEqual(len(password), 12)
        self.assertEqual(self.rows('Employee', EmployeeID=4)[0]['AuthUserID'], 'new-portal-user')
        self.assertEqual(len(flashes), 1)
        self.assertIn('Portal login created for pia@shop.mu.', flashes[0])
        self.assertIn(f'data-sp-keep-open>{password}</code>', flashes[0])
        # Stored nowhere: no table row or write payload holds the password
        self.assertNotIn(password, repr(self.db.tables))
        self.assertNotIn(password, repr(self.db.updates) + repr(self.db.inserts))
        # Shown once: the next page has no password
        r, body = self.get('/employees/edit/4')
        self.assertNotIn(password, body)
        # The link update is conditional on AuthUserID still being empty
        self.assertIn(('Employee', 'is', 'AuthUserID', 'null'), self.db.log)

    def test_create_login_needs_email(self):
        r, flashes = self.flashes_after('/employees/2/create-login')
        self.assertIn('Add an email address to this employee and save it before creating a portal login.', flashes)
        self.assertEqual(self.admin().calls, [])

    def test_create_login_refused_when_login_exists(self):
        r, flashes = self.flashes_after('/employees/1/create-login')
        self.assertIn('Employee "Mia Mechanic" already has a portal login.', flashes)
        self.assertEqual(self.admin().calls, [])

    def test_create_login_duplicate_auth_email(self):
        self.admin().fail_ops.add('create_user')
        r, flashes = self.flashes_after('/employees/4/create-login')
        self.assertTrue(any('already registered for another login. Use a different email' in f for f in flashes))
        self.assertIsNone(self.rows('Employee', EmployeeID=4)[0]['AuthUserID'])

    def test_link_failure_deletes_new_auth_user(self):
        self.db.raise_on[('Employee', 'update')] = Exception('network down')
        r, flashes = self.flashes_after('/employees/4/create-login')
        self.assertEqual(self.admin().calls, [('create_user', 'pia@shop.mu'), ('delete_user', 'new-portal-user')])
        self.assertTrue(any('could not be linked to this employee, so it was removed again' in f for f in flashes))
        self.assertFalse(any('data-sp-keep-open' in f for f in flashes))

    def test_link_race_deletes_new_auth_user(self):
        def someone_else_linked(db):
            db.tables['Employee'][3]['AuthUserID'] = 'auth-other-admin'
        self.db.before_update['Employee'] = someone_else_linked
        r, flashes = self.flashes_after('/employees/4/create-login')
        self.assertIn(('delete_user', 'new-portal-user'), self.admin().calls)
        self.assertEqual(self.rows('Employee', EmployeeID=4)[0]['AuthUserID'], 'auth-other-admin')

    def test_reset_portal_only_login(self):
        r, flashes = self.flashes_after('/employees/1/reset-password')
        self.assertEqual(self.admin().calls, [('update_user_by_id', 'auth-mia')])
        password = self.admin().attributes[0][1]['password']
        self.assertIn('Portal password reset for "Mia Mechanic".', flashes[0])
        self.assertIn(f'data-sp-keep-open>{password}</code>', flashes[0])

    def test_reset_without_login(self):
        r, flashes = self.flashes_after('/employees/4/reset-password')
        self.assertIn('This employee does not have a portal login yet.', flashes)
        self.assertEqual(self.admin().calls, [])

    def shared_cases(self):
        return {
            'Customer': {'CustomerID': 9, 'AuthUserID': 'auth-mia'},
            'Supplier': {'SupplierID': 9, 'AuthUserID': 'auth-mia'},
            'Supplier_Application': {'ApplicationID': 9, 'AuthUserID': 'auth-mia', 'Status': 'Rejected'},
            'Staff_User': {'AuthUserID': 'auth-mia'},
            'Employee': {'EmployeeID': 9, 'FirstName': 'Twin', 'LastName': 'Login', 'AuthUserID': 'auth-mia'},
        }

    def test_reset_refused_for_every_shared_login(self):
        for table, row in self.shared_cases().items():
            self.setUp()
            self.db.tables[table].append(row)
            r, flashes = self.flashes_after('/employees/1/reset-password')
            self.assertIn(SHARED_MSG, flashes, table)
            self.assertEqual(self.admin().calls, [], table)
            r, body = self.get('/employees/edit/1')
            self.assertNotIn('action="/employees/1/reset-password"', body, table)
            self.assertIn(SHARED_MSG, body, table)

    def test_reset_refused_when_lookup_fails(self):
        for table in ('Customer', 'Supplier', 'Supplier_Application', 'Staff_User', 'Employee'):
            self.setUp()
            if table == 'Employee':
                # only the "another employee" lookup fails, not the record load
                self.db.raise_on[('Employee', 'select')] = (
                    lambda q: Exception('rls') if any(e[:2] == ('Employee', 'neq') for e in q.db.log[-3:]) else None)
            else:
                self.db.fail_tables.add(table)
            r, flashes = self.flashes_after('/employees/1/reset-password')
            self.assertIn(SHARED_MSG, flashes, table)
            self.assertEqual(self.admin().calls, [], table)

    def test_forged_reset_post_refused(self):
        """The button is hidden for a shared login; a hand-made POST is refused on the server."""
        self.db.tables['Customer'].append({'CustomerID': 9, 'AuthUserID': 'auth-mia'})
        r = self.client.post('/employees/1/reset-password')
        self.assertEqual(r.status_code, 302)
        self.assertEqual(self.admin().calls, [])

    def test_service_role_used_only_for_auth_calls(self):
        self.flashes_after('/employees/4/create-login')
        self.flashes_after('/employees/1/reset-password')
        ops = {c[0] for c in self.admin().calls}
        self.assertTrue(ops <= {'create_user', 'update_user_by_id', 'delete_user'})
        source = open(os.path.join(REPO, 'app', 'modules', 'employee', 'routes.py'), encoding='utf-8').read()
        self.assertEqual(source.count('from app.supabase_admin_client import supabase_admin'), 1)
        self.assertEqual(len(re.findall(r'admin_client\.auth\.admin\.\w+', source)), 4)  # create, delete x2, update
        # the service client only reads (the shared-login lookups, Task 52), never writes a table
        table_ops = re.findall(r'admin_client\.table\([^)]*\)\s*\.(\w+)', source)
        self.assertTrue(table_ops)
        self.assertEqual(set(table_ops), {'select'})
        for module in ('attendance', 'employee_leave'):
            for name in os.listdir(os.path.join(REPO, 'app', 'modules', module)):
                if name.endswith('.py'):
                    text = open(os.path.join(REPO, 'app', 'modules', module, name), encoding='utf-8').read()
                    self.assertNotIn('supabase_admin', text)
                    self.assertNotIn('.or_(', text)

    def test_password_never_logged(self):
        source = open(os.path.join(REPO, 'app', 'modules', 'employee', 'routes.py'), encoding='utf-8').read()
        self.assertNotIn('print(', source)
        self.assertNotIn('logging', source)
        self.assertNotIn('logger', source)


class StaffUserLookupTests(AdminBase):
    """
    Task 52 (live finding): Staff_User has no read policy for staff sessions, so the staff
    session gets "permission denied". The shared-login lookups must use the service client.
    """
    def setUp(self):
        super().setUp()
        import harness
        from fake_supabase import FakeSupabase
        self.service = FakeSupabase({})
        self.service.tables = self.db.tables          # same rows, separate client and log
        self.service.auth = self.db.auth              # auth admin calls recorded in one place
        harness.FAKE_ADMIN_MODULE.supabase_admin = self.service
        self.db.raise_on[('Staff_User', 'select')] = Exception('permission denied for table Staff_User')

    def test_portal_only_reset_works_when_staff_session_cannot_read_staff_user(self):
        r, flashes = self.flashes_after('/employees/1/reset-password')
        self.assertTrue(any('Portal password reset for "Mia Mechanic".' in f for f in flashes), flashes)
        self.assertEqual(self.admin().calls, [('update_user_by_id', 'auth-mia')])
        self.assertIn(('Staff_User', 'select', 'AuthUserID'), self.service.log)
        self.assertNotIn('Staff_User', [e[0] for e in self.db.log])

    def test_staff_login_refused_through_the_service_client(self):
        self.db.tables['Staff_User'].append({'AuthUserID': 'auth-mia'})
        r, flashes = self.flashes_after('/employees/1/reset-password')
        self.assertIn(SHARED_MSG, flashes)
        self.assertEqual(self.admin().calls, [])
        r, body = self.get('/employees/edit/1')
        self.assertNotIn('action="/employees/1/reset-password"', body)

    def test_portal_only_login_deleted_and_staff_login_kept(self):
        r, flashes = self.flashes_after('/employees/delete/1')
        self.assertEqual(self.admin().calls, [('delete_user', 'auth-mia')])
        self.setUp()
        self.db.tables['Staff_User'].append({'AuthUserID': 'auth-mia'})
        r, flashes = self.flashes_after('/employees/delete/1')
        self.assertIn('Employee deleted. The linked login was kept.', flashes)
        self.assertEqual(self.admin().calls, [])

    def test_no_service_client_counts_as_shared(self):
        import harness
        harness.FAKE_ADMIN_MODULE.supabase_admin = None
        r, flashes = self.flashes_after('/employees/1/reset-password')
        self.assertIn(SHARED_MSG, flashes)
        self.assertEqual(self.admin().calls, [])


class DeleteTests(AdminBase):
    def test_portal_only_login_deleted_with_employee(self):
        r, flashes = self.flashes_after('/employees/delete/1')
        self.assertIn('Employee "Mia Mechanic" was deleted successfully.', flashes)
        self.assertEqual(self.admin().calls, [('delete_user', 'auth-mia')])
        self.assertEqual(self.rows('Employee', EmployeeID=1), [])

    def test_shared_login_kept_on_delete(self):
        for table, row in PortalLoginTests.shared_cases(self).items():
            self.setUp()
            self.db.tables[table].append(row)
            r, flashes = self.flashes_after('/employees/delete/1')
            self.assertIn('Employee deleted. The linked login was kept.', flashes, table)
            self.assertEqual(self.admin().calls, [], table)
            self.assertEqual(self.rows('Employee', EmployeeID=1), [], table)

    def test_lookup_failure_keeps_login(self):
        self.db.fail_tables.add('Staff_User')
        r, flashes = self.flashes_after('/employees/delete/1')
        self.assertIn('Employee deleted. The linked login was kept.', flashes)
        self.assertEqual(self.admin().calls, [])

    def test_shared_check_runs_before_the_row_is_deleted(self):
        self.flashes_after('/employees/delete/1')
        ops = [(e[0], e[1]) for e in self.db.log if len(e) == 3]
        first_lookup = ops.index(('Customer', 'select'))
        delete_at = ops.index(('Employee', 'delete'))
        self.assertLess(first_lookup, delete_at)

    def test_foreign_key_block_is_friendly(self):
        self.db.raise_on[('Employee', 'delete')] = Exception(
            'update or delete on table "Employee" violates foreign key constraint '
            '"Leave_Request_Employee_EmployeeID_fkey" on table "Leave_Request"')
        self.db.tables['Employee'][0]['SupervisorID'] = None
        self.db.tables['Employee'][1]['SupervisorID'] = None
        r, flashes = self.flashes_after('/employees/delete/1')
        self.assertIn('Cannot delete "Mia Mechanic" because they have leave, attendance, appointment or sale '
                      'records. These records must be kept.', flashes)
        self.assertEqual(self.admin().calls, [])
        self.assertFalse(any('was deleted' in f for f in flashes))

    def test_supervisor_message_kept(self):
        self.db.raise_on[('Employee', 'delete')] = Exception(
            'update or delete on table "Employee" violates foreign key constraint '
            '"Employee_Supervisor_FK" on table "Employee"')
        r, flashes = self.flashes_after('/employees/delete/3')
        self.assertIn('Cannot delete "Sam Boss" because they are listed as a supervisor for one or more other '
                      'employees. Reassign those employees to a different supervisor first.', flashes)

    def test_employee_without_login_deletes_no_auth_user(self):
        r, flashes = self.flashes_after('/employees/delete/4')
        self.assertEqual(self.admin().calls, [])
        self.assertNotIn('Customer', [e[0] for e in self.db.log])


class EmployeeListTests(AdminBase):
    def test_badges_and_email_column(self):
        r, body = self.get('/employees/')
        self.assertIn('<th>Email</th>', body)
        self.assertIn('mia@shop.mu', body)
        mia = body[body.index('Mia Mechanic'):body.index('Mia Mechanic') + 400]
        self.assertIn('emp-list-badge-portal', mia)
        self.assertIn('emp-list-badge-leave', mia)            # Applied leave covers today
        pia = body[body.index('Pia Parts'):body.index('Pia Parts') + 400]
        self.assertNotIn('emp-list-badge-leave', pia)         # Rejected leave does not count
        self.assertNotIn('emp-list-badge-portal', pia)
        carl = body[body.index('Carl Clerk'):body.index('Carl Clerk') + 400]
        self.assertNotIn('emp-list-badge-leave', carl)        # past leave does not count

    def test_one_batched_leave_query(self):
        self.get('/employees/')
        self.assertEqual(len(self.log_ops('Leave_Request')), 1)
        self.assertIn(('Leave_Request', 'lte', 'StartDate', iso(today())), self.db.log)
        self.assertIn(('Leave_Request', 'gte', 'EndDate', iso(today())), self.db.log)

    def test_leave_lookup_failure_hides_badge_only(self):
        self.db.fail_tables.add('Leave_Request')
        r, body = self.get('/employees/')
        self.assertEqual(r.status_code, 200)
        self.assertNotIn('emp-list-badge-leave', body)
        self.assertIn('emp-list-badge-portal', body)


# =============================================================================
# 4. EMPLOYEE LEAVES LIST
# =============================================================================

class LeaveListTests(AdminBase):
    def test_list_columns_and_order(self):
        r, body = self.get('/employee-leaves/')
        for header in ('Employee', 'Type', 'From', 'To', 'Days', 'Status', 'Applied'):
            self.assertIn(f'<th>{header}</th>', body)
        self.assertIn('Mia Mechanic', body)
        self.assertIn('el-status-badge el-status-applied', body)
        self.assertIn('el-status-badge el-status-approved', body)
        self.assertIn('el-status-badge el-status-rejected', body)
        self.assertIn('11 Dec 2026', body)          # AppliedAt 21:00 UTC on 10 Dec is 11 Dec in Mauritius
        self.assertLess(body.index('Mia Mechanic'), body.index('Pia Parts'))   # newest applied first
        self.assertIn(('Leave_Request', 'select', 'LeaveID, Employee_EmployeeID, LeaveType, StartDate, EndDate, '
                                                  'Status, AppliedAt'), self.db.log)
        self.assertNotIn('Reason', body)

    def test_days_column(self):
        r, body = self.get('/employee-leaves/?employee=1')
        self.assertRegex(body, r'<td>3</td>')

    def test_filters(self):
        r, body = self.get('/employee-leaves/?status=Approved')
        self.assertIn('Carl Clerk', body)
        self.assertNotIn('<strong>Mia Mechanic</strong>', body)
        r, body = self.get('/employee-leaves/?current=1')
        self.assertIn('<strong>Mia Mechanic</strong>', body)
        self.assertIn('<strong>Pia Parts</strong>', body)
        self.assertNotIn('<strong>Carl Clerk</strong>', body)
        r, body = self.get('/employee-leaves/?employee=4')
        self.assertIn('<strong>Pia Parts</strong>', body)
        self.assertNotIn('<strong>Mia Mechanic</strong>', body)

    def test_whitelist(self):
        r, body = self.get('/employee-leaves/?status=Bogus&employee=999&current=yes')
        self.assertEqual(r.status_code, 200)
        self.assertEqual(body.count('<tr>') - 1, 3)        # header row plus all three leaves
        self.assertNotIn(('Leave_Request', 'eq', 'Status', 'Bogus'), self.db.log)
        r, body = self.get("/employee-leaves/?employee=1%20or%201=1")
        self.assertEqual(r.status_code, 200)
        self.assertFalse([e for e in self.db.log if len(e) == 4 and e[2] == 'Employee_EmployeeID'
                          and e[0] == 'Leave_Request' and e[1] == 'eq' and e[3] not in (1, 2, 3, 4)])

    def test_search_by_name(self):
        r, body = self.get('/employee-leaves/?q=pia%20par')
        self.assertIn('<strong>Pia Parts</strong>', body)
        self.assertNotIn('<strong>Mia Mechanic</strong>', body)
        r, body = self.get('/employee-leaves/?q=nobody')
        self.assertIn('No leave requests match these filters.', body)

    def test_empty_state(self):
        self.db.tables['Leave_Request'] = []
        r, body = self.get('/employee-leaves/')
        self.assertIn('No leave requests yet. Leave applied for in the Employee Portal appears here.', body)

    def test_pagination_keeps_filters(self):
        t = today()
        self.db.tables['Leave_Request'] = [
            {'LeaveID': i, 'Employee_EmployeeID': 1, 'LeaveType': 'Annual', 'StartDate': iso(t + timedelta(days=i)),
             'EndDate': iso(t + timedelta(days=i)), 'Status': 'Applied', 'AppliedAt': f'2026-12-01T{i:02d}:00:00+00:00'}
            for i in range(1, 16)]
        r, body = self.get('/employee-leaves/?status=Applied&current=1&employee=1&q=mia')
        links = re.findall(r'href="(/employee-leaves/\?[^"]*page=2[^"]*)"', body)
        self.assertTrue(links)
        for part in ('status=Applied', 'current=1', 'employee=1', 'q=mia'):
            self.assertIn(part, links[0].replace('&amp;', '&'))
        r, body = self.get('/employee-leaves/?status=Applied&current=1&employee=1&q=mia&page=2')
        self.assertEqual(body.count('<strong>Mia Mechanic</strong>'), 5)

    def test_names_from_one_batched_lookup(self):
        self.get('/employee-leaves/')
        self.assertEqual(len(self.log_ops('Employee')), 1)
        self.assertEqual(len(self.log_ops('Leave_Request')), 1)

    def test_no_audit_labels(self):
        r, body = self.get('/employee-leaves/')
        for label in AUDIT_LABELS + ('x@y',):
            self.assertNotIn(label, body)

    def test_load_failure_is_friendly(self):
        self.db.fail_tables.add('Leave_Request')
        r, body = self.get('/employee-leaves/')
        self.assertEqual(r.status_code, 200)
        self.assertIn('Could not load the leave requests.', body)


# =============================================================================
# 5. ATTENDANCE
# =============================================================================

def shift(att_id, emp_id, clock_in, clock_out=None):
    return {'AttendanceID': att_id, 'Employee_EmployeeID': emp_id, 'ClockIn': utc_iso(clock_in),
            'ClockOut': utc_iso(clock_out) if clock_out else None, 'Created_By': 'x@y'}


class AttendanceTests(AdminBase):
    def mu(self, *args):
        return datetime(*args, tzinfo=MU)

    def november(self):
        return [
            shift(1, 1, self.mu(2026, 11, 2, 8), self.mu(2026, 11, 2, 16)),             # 8.00
            shift(2, 1, self.mu(2026, 11, 3, 8), self.mu(2026, 11, 3, 21)),             # 13 h, capped 12.00
            shift(3, 1, self.mu(2026, 11, 4, 8), self.mu(2026, 11, 4, 15, 20)),         # 7.33
            shift(4, 1, self.mu(2026, 11, 5, 8)),                                       # open, 0
            shift(5, 2, self.mu(2026, 11, 6, 9), self.mu(2026, 11, 6, 10, 0, 20)),      # 1.0056 -> 1.01
            shift(6, 2, self.mu(2026, 11, 7, 9), self.mu(2026, 11, 7, 10, 0, 20)),      # 1.01
            shift(7, 4, self.mu(2026, 10, 31, 23, 59), self.mu(2026, 11, 1, 7, 59)),    # October (MU)
            shift(8, 4, self.mu(2026, 12, 1, 0, 30), self.mu(2026, 12, 1, 8, 30)),      # December (MU)
        ]

    def test_summary_maths(self):
        self.db.tables['Attendance'] = self.november()
        r, body = self.get('/attendance/?month=2026-11')
        summaries = {s['name']: s for s in self.render_summaries('2026-11')}
        mia, carl = summaries['Mia Mechanic'], summaries['Carl Clerk']
        self.assertEqual(mia['hours'], 27.33)
        self.assertEqual(mia['pay'], 6832.5)
        self.assertEqual((mia['shifts'], mia['open'], mia['capped']), (4, 1, 1))
        self.assertEqual(carl['hours'], 2.02)                 # rounded per shift, then summed
        self.assertEqual(carl['pay'], round(2.02 * 180.5, 2))
        self.assertNotIn('Pia Parts', summaries)
        self.assertIn('Rs. 6,832.50', body)
        self.assertIn('Rs. 364.61', body)
        self.assertIn('Open shift', body)
        self.assertIn('Capped shift', body)
        self.assertIn("Estimated pay is a gross estimate: clocked hours times the role's hourly rate.", body)
        self.assertIn('27.33', body)

    def render_summaries(self, month):
        employees = att._load_employees()
        rates = att._load_rates()
        rows = att._fetch_shifts(*att.month_bounds_utc(*map(int, month.split('-'))), None)
        for s in rows:
            s['_hours'], s['_capped'] = att.shift_hours(s['ClockIn'], s['ClockOut'])
            s['_open'] = s['ClockOut'] is None
        return att.summarise(rows, employees, rates)

    def test_month_boundaries_in_mauritius_time(self):
        self.assertEqual(att.month_bounds_utc(2026, 12),
                         ('2026-11-30T20:00:00+00:00', '2026-12-31T20:00:00+00:00'))
        self.assertEqual(att.month_bounds_utc(2026, 1)[0], '2025-12-31T20:00:00+00:00')
        self.db.tables['Attendance'] = [
            shift(1, 1, datetime(2026, 11, 30, 19, 59, tzinfo=UTC), datetime(2026, 11, 30, 21, 0, tzinfo=UTC)),
            shift(2, 2, datetime(2026, 11, 30, 20, 0, tzinfo=UTC), datetime(2026, 11, 30, 22, 0, tzinfo=UTC)),
        ]
        r, body = self.get('/attendance/?month=2026-11')
        self.assertIn('Mia Mechanic', body)
        self.assertNotIn('<strong>Carl Clerk</strong>', body)
        r, body = self.get('/attendance/?month=2026-12')
        self.assertIn('<strong>Carl Clerk</strong>', body)
        self.assertIn('01 Dec 2026', body)
        self.assertNotIn('<strong>Mia Mechanic</strong>', body)

    def test_default_and_invalid_month(self):
        now = datetime.now(MU)
        for path in ('/attendance/', '/attendance/?month=2026-13', '/attendance/?month=abc'):
            r, body = self.get(path)
            self.assertIn(f'value="{now:%Y-%m}"', body, path)
            self.assertIn(now.strftime('%B %Y'), body)

    def test_employee_filter(self):
        self.db.tables['Attendance'] = self.november()
        r, body = self.get('/attendance/?month=2026-11&employee=2')
        self.assertIn('<strong>Carl Clerk</strong>', body)
        self.assertNotIn('<strong>Mia Mechanic</strong>', body)
        r, body = self.get('/attendance/?month=2026-11&employee=99')
        self.assertIn('<strong>Mia Mechanic</strong>', body)   # unknown id ignored

    def test_shifts_table(self):
        self.db.tables['Attendance'] = self.november()
        r, body = self.get('/attendance/?month=2026-11')
        self.assertIn('att-row-open', body)
        self.assertIn('Capped at 12 h', body)
        self.assertIn('>Open</span>', body)
        self.assertLess(body.index('07 Nov 2026'), body.index('02 Nov 2026'))      # newest first
        self.assertEqual(body.count('data-bs-target="#closeShiftModal"'), 1)
        for label in AUDIT_LABELS + ('x@y',):
            self.assertNotIn(label, body)

    def test_pagination_keeps_filters(self):
        self.db.tables['Attendance'] = [
            shift(i, 1, self.mu(2026, 11, 1 + i % 28, 8), self.mu(2026, 11, 1 + i % 28, 9)) for i in range(1, 26)]
        r, body = self.get('/attendance/?month=2026-11&employee=1')
        links = [h.replace('&amp;', '&') for h in re.findall(r'href="(/attendance/\?[^"]*page=2[^"]*)"', body)]
        self.assertTrue(links)
        self.assertIn('month=2026-11', links[0])
        self.assertIn('employee=1', links[0])

    def test_load_failures_are_friendly(self):
        self.db.fail_tables.update({'Attendance', 'Role'})
        r, body = self.get('/attendance/')
        self.assertEqual(r.status_code, 200)
        self.assertIn('Could not load the attendance.', body)


class CloseShiftTests(AdminBase):
    def setUp(self):
        super().setUp()
        self.now = datetime.now(MU).replace(second=0, microsecond=0)
        self.db.tables['Attendance'] = [
            shift(1, 1, self.now - timedelta(hours=5)),
            shift(2, 2, self.now - timedelta(hours=20)),
            shift(3, 4, self.now - timedelta(hours=9), self.now - timedelta(hours=1)),
        ]

    def close(self, att_id, when, **extra):
        data = {'clock_out': when.strftime('%Y-%m-%dT%H:%M') if isinstance(when, datetime) else when}
        data.update(extra)
        return self.flashes_after(f'/attendance/{att_id}/close', data)

    def clock_out(self, att_id):
        return self.rows('Attendance', AttendanceID=att_id)[0]['ClockOut']

    def test_valid_close(self):
        when = self.now - timedelta(hours=1)
        r, flashes = self.close(1, when, month='2026-11', employee='1', page='2')
        self.assertEqual(self.clock_out(1), when.isoformat())
        self.assertTrue(flashes[0].startswith(f'Shift closed at {when:%H:%M on %d %b %Y}. It counts 4.00 hours.'))
        self.assertIn(('Attendance', 'eq', 'AttendanceID', 1), self.db.log)
        self.assertIn(('Attendance', 'is', 'ClockOut', 'null'), self.db.log)
        location = r.headers['Location']
        for part in ('month=2026-11', 'employee=1', 'page=2'):
            self.assertIn(part, location)

    def test_before_clock_in_refused(self):
        r, flashes = self.close(1, self.now - timedelta(hours=6))
        self.assertTrue(flashes[0].startswith('The clock-out time must be after the clock-in time'))
        self.assertIsNone(self.clock_out(1))
        r, flashes = self.close(1, self.now - timedelta(hours=5))      # equal to clock in
        self.assertTrue(flashes[0].startswith('The clock-out time must be after the clock-in time'))

    def test_future_refused(self):
        r, flashes = self.close(1, self.now + timedelta(minutes=2))
        self.assertIn('The clock-out time cannot be in the future.', flashes[0])
        self.assertIsNone(self.clock_out(1))

    def test_over_16_hours_refused(self):
        r, flashes = self.close(2, self.now - timedelta(hours=3))      # 17 hours after clock in
        self.assertIn('The clock-out time must be at most 16 hours after the clock-in time.', flashes[0])
        self.assertIsNone(self.clock_out(2))
        r, flashes = self.close(2, self.now - timedelta(hours=4))      # exactly 16 hours: allowed
        self.assertTrue(flashes[0].startswith('Shift closed at'))
        self.assertIn('only 12 are counted', flashes[0])

    def test_errors_shown_together(self):
        r, flashes = self.close(2, self.now + timedelta(hours=1))      # future and 21 hours
        self.assertEqual(len(flashes), 1)
        self.assertIn('cannot be in the future', flashes[0])
        self.assertIn('at most 16 hours', flashes[0])

    def test_already_closed(self):
        before = self.clock_out(3)
        r, flashes = self.close(3, self.now - timedelta(minutes=30))
        self.assertIn('This shift has changed. Refresh and try again.', flashes)
        self.assertEqual(self.clock_out(3), before)
        self.assertEqual([u for u in self.db.updates if u[0] == 'Attendance'], [])

    def test_race_closed_meanwhile(self):
        def closed_by_someone(db):
            db.tables['Attendance'][0]['ClockOut'] = '2026-12-01T00:00:00+00:00'
        self.db.before_update['Attendance'] = closed_by_someone
        r, flashes = self.close(1, self.now - timedelta(hours=1))
        self.assertIn('This shift has changed. Refresh and try again.', flashes)
        self.assertEqual(self.clock_out(1), '2026-12-01T00:00:00+00:00')

    def test_bad_input(self):
        r, flashes = self.close(1, '')
        self.assertIn('Enter the clock-out date and time.', flashes)
        r, flashes = self.close(1, '12/12/2026 10:00')
        self.assertIn('Enter a valid clock-out date and time.', flashes)
        r, flashes = self.close(99, self.now - timedelta(hours=1))
        self.assertIn('This shift was not found.', flashes)
        r, flashes = self.close(1, self.now - timedelta(hours=1), month='2026-11&x=1', employee='1 or 1', page='-1')
        self.assertTrue(r.headers['Location'].endswith('/attendance/'))

    def test_update_error_is_friendly(self):
        self.db.raise_on[('Attendance', 'update')] = Exception('trigger said no')
        r, flashes = self.close(1, self.now - timedelta(hours=1))
        self.assertIn('The shift could not be closed. Please try again.', flashes)

    def test_get_refused(self):
        self.assertEqual(self.client.get('/attendance/1/close').status_code, 405)

    def test_only_clock_out_is_written(self):
        self.close(1, self.now - timedelta(hours=1))
        writes = [u for u in self.db.updates if u[0] == 'Attendance']
        self.assertEqual([sorted(w[1]) for w in writes], [['ClockOut']])
        self.assertEqual([i for i in self.db.inserts if i[0] == 'Attendance'], [])


# =============================================================================
# 6. APPOINTMENT LEAVE WARNING
# =============================================================================

def open_day(days):
    """The day that many days ahead, or the next one when it is a Sunday (closed, Task 74)."""
    day = today() + timedelta(days=days)
    return day + timedelta(days=1) if day.weekday() == 6 else day


def appointment_form(emp_id, day, **kw):
    data = {'Customer_bike_BikeID': '1', 'Employee_EmployeeID': str(emp_id), 'Appointment_Date': iso(day),
            'Appointment_time': '10:00', 'AppointmentType': 'Service', 'Status': 'Confirmed'}
    data.update(kw)
    return data


class AppointmentWarningTests(AdminBase):
    def test_create_on_leave_day_saves_with_warning(self):
        day = open_day(1)
        r, flashes = self.flashes_after('/appointments/create', appointment_form(1, day))
        self.assertIn('Appointment was created successfully.', flashes)
        self.assertIn(f'Note: Mia Mechanic has applied for leave on {day:%d %b %Y}.', flashes)
        self.assertEqual(len(self.rows('Appointment')), 2)
        self.assertEqual(len(self.log_ops('Leave_Request')), 1)

    def test_no_leave_no_warning(self):
        day = open_day(10)
        r, flashes = self.flashes_after('/appointments/create', appointment_form(1, day))
        self.assertEqual(flashes, ['Appointment was created successfully.'])
        r, flashes = self.flashes_after('/appointments/create', appointment_form(4, open_day(1)))   # Rejected leave
        self.assertEqual(flashes, ['Appointment was created successfully.'])

    def test_edit_on_leave_day_saves_with_warning(self):
        day = open_day(1)
        r, flashes = self.flashes_after('/appointments/edit/1', appointment_form(1, day, expected_status='Confirmed'))
        self.assertIn('Appointment 1 was updated successfully.', flashes)
        self.assertIn(f'Note: Mia Mechanic has applied for leave on {day:%d %b %Y}.', flashes)
        self.assertEqual(self.rows('Appointment', AppointmentID=1)[0]['Employee_EmployeeID'], 1)

    def test_validation_and_failures_unchanged(self):
        r, body, flashes = self.post('/appointments/create', appointment_form('', open_day(1)))
        self.assertIn('Employee is required.', body)
        self.assertEqual(self.log_ops('Leave_Request'), [])
        self.db.fail_tables.add('Leave_Request')
        r, flashes = self.flashes_after('/appointments/create', appointment_form(1, open_day(1)))
        self.assertEqual(flashes, ['Appointment was created successfully.'])


# =============================================================================
# 7. DASHBOARD AND SIDEBAR
# =============================================================================

class DashboardTests(AdminBase):
    def test_tiles_and_pills(self):
        self.db.tables['Attendance'] = [shift(1, 1, datetime.now(MU) - timedelta(hours=2)),
                                        shift(2, 2, datetime.now(MU) - timedelta(hours=3)),
                                        shift(3, 4, datetime.now(MU) - timedelta(hours=9),
                                              datetime.now(MU) - timedelta(hours=1))]
        r, body = self.get('/dashboard/')
        self.assertIn('Employee Leaves', body)
        self.assertIn('1 on leave today', body)
        self.assertIn('2 clocked in', body)
        self.assertIn('emp-tile-pill-leave', body)
        self.assertIn('emp-tile-pill-open', body)
        self.assertIn('href="/employee-leaves/"', body)
        self.assertIn('href="/attendance/"', body)

    def test_failure_isolation(self):
        self.db.fail_tables.update({'Leave_Request', 'Attendance'})
        r, body = self.get('/dashboard/')
        self.assertEqual(r.status_code, 200)
        self.assertIn('Employee Leaves', body)
        self.assertNotIn('on leave today', body)
        self.assertNotIn('clocked in', body)
        self.assertIn('Supplier Applications', body)

    def test_no_pills_when_zero(self):
        self.db.tables['Leave_Request'] = []
        r, body = self.get('/dashboard/')
        self.assertNotIn('on leave today', body)
        self.assertNotIn('clocked in', body)

    def test_sidebar_entries_and_active_links(self):
        def active(body, label):
            m = re.search(r'<a href="[^"]*"\s+class="nav-link ?(active)?"[^>]*>\s*(?:<!--.*?-->\s*)?<span>'
                          + label + '</span>', body)
            return bool(m and m.group(1))
        r, body = self.get('/employee-leaves/')
        self.assertTrue(active(body, 'Employee Leaves'))
        self.assertFalse(active(body, 'Attendance'))
        self.assertFalse(active(body, 'Employees'))
        r, body = self.get('/attendance/')
        self.assertTrue(active(body, 'Attendance'))
        self.assertFalse(active(body, 'Employee Leaves'))
        r, body = self.get('/employees/')
        self.assertTrue(active(body, 'Employees'))
        self.assertFalse(active(body, 'Employee Leaves'))
        self.assertFalse(active(body, 'Attendance'))


# =============================================================================
# 8. SOURCE CHECKS
# =============================================================================

class SourceTests(unittest.TestCase):
    NEW_FILES = ('app/modules/employee_leave/routes.py', 'app/modules/attendance/routes.py',
                 'app/templates/modules/employee_leave/list.html', 'app/templates/modules/attendance/list.html',
                 'tests/test_admin_employee_portal.py', 'tests/admin_employee_portal_mutate.py')

    def test_no_em_dash_in_new_files(self):
        for path in self.NEW_FILES:
            self.assertNotIn(chr(0x2014), open(os.path.join(REPO, path), encoding='utf-8').read(), path)

    def test_no_select_all_or_audit_in_new_modules(self):
        for path in self.NEW_FILES[:2]:
            text = open(os.path.join(REPO, path), encoding='utf-8').read()
            self.assertNotRegex(text, r"select\(\s*['\"]\*")
            self.assertNotIn('Created_By', text)
            self.assertNotIn('Updated_By', text)

    def test_css_section_marked(self):
        css = open(os.path.join(REPO, 'app', 'static', 'css', 'admin.css'), encoding='utf-8').read()
        self.assertIn('EMPLOYEE PORTAL ADMIN (Task 50)', css)

    def test_no_em_dash_in_added_lines(self):
        """Every line this task adds to an existing file (diff against main) is free of em dashes."""
        diff = subprocess.run(['git', 'diff', 'main', '--', 'app', 'tests'], cwd=REPO,
                              capture_output=True, text=True, encoding='utf-8').stdout
        self.assertTrue(diff)
        added = [line for line in diff.splitlines() if line.startswith('+') and not line.startswith('+++')]
        self.assertEqual([line for line in added if chr(0x2014) in line], [])

if __name__ == '__main__':
    unittest.main()
