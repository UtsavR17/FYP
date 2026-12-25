"""
Task 52: live database check of the Employee Portal (Tasks 50 and 51).

WRITES TO THE LIVE SUPABASE PROJECT. Every row and auth user it creates is named ZZTEST or
zztest-..., its ids are recorded, and only those are deleted again in the finally block, even
when a check fails. Row counts are printed before and after.

  - The service-role key is used only to create, read back and delete the ZZTEST rows and auth
    users (and to count rows). It needs table privileges for service_role.
  - Every portal check runs as the test employee's own session (anon key plus their access
    token), exactly like the portal, so row level security, the views and the functions are
    really tested.
  - The Admin Panel checks run through the Flask test client, logged in as a temporary ZZTEST
    staff user (a Staff_User row for a ZZTEST auth user, removed at the end). A throwaway staff
    login is needed because the shared-login checks reset and delete a login that is also a
    staff login: if a check fails, only the ZZTEST login is affected, never a real account.

Run from the repo root with the project venv:
    venv/Scripts/python -W ignore tests/live_employee_portal_check.py
"""
import os
import re
import secrets
import subprocess
import sys
import traceback
from datetime import datetime, timedelta, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
sys.path.insert(0, REPO)
os.chdir(REPO)

from dotenv import load_dotenv  # noqa: E402
from supabase import create_client  # noqa: E402
from supabase.lib.client_options import ClientOptions  # noqa: E402


def env_file():
    """.env in this checkout, or in the main checkout when run from a git worktree."""
    local = os.path.join(REPO, '.env')
    if os.path.exists(local):
        return local
    common = subprocess.run(['git', 'rev-parse', '--git-common-dir'], cwd=REPO,
                            capture_output=True, text=True).stdout.strip()
    return os.path.join(os.path.dirname(os.path.abspath(os.path.join(REPO, common))), '.env')


load_dotenv(env_file())
URL = os.environ['SUPABASE_URL']
ANON = os.environ['SUPABASE_ANON_KEY']
SERVICE = os.environ['SUPABASE_SERVICE_KEY']

MU = timezone(timedelta(hours=4))
PREFIX = 'ZZTEST'
COUNT_TABLES = ('Employee', 'Role', 'Appointment', 'Customer', 'Leave_Request', 'Attendance',
                'Customer_bike', 'Supplier', 'Staff_User')
SHARED_MSG = 'This login is also used for another account'
HIDE_PASSWORD = (r'data-sp-keep-open>[^<]+<', 'data-sp-keep-open>(hidden)<')

svc = create_client(URL, SERVICE, options=ClientOptions(auto_refresh_token=False, persist_session=False))

results = []
created = {'auth': {}, 'roles': [], 'employees': [], 'customers': [], 'bikes': [], 'suppliers': [],
           'staff_auth': [], 'appointments': [], 'attendance': []}


# -----------------------------------------------------------------------------
# helpers
# -----------------------------------------------------------------------------

def record(check_id, name, ok, detail):
    results.append((check_id, name, ok, detail))
    print(f"[{'PASS' if ok else 'FAIL'}] {check_id} {name}: {detail}")


def err_text(e):
    return str(getattr(e, 'message', None) or e)


def hide(flashes):
    return [re.sub(HIDE_PASSWORD[0], HIDE_PASSWORD[1], f) for f in flashes]


def call(client, fn, params=None):
    """('ok', data) or ('err', message) for an RPC."""
    try:
        return 'ok', client.rpc(fn, params or {}).execute().data
    except Exception as e:
        return 'err', err_text(e)


def select(client, table, columns='*', **eq):
    """('ok', rows) or ('err', message)."""
    try:
        q = client.table(table).select(columns)
        for k, v in eq.items():
            q = q.eq(k, v)
        return 'ok', q.limit(50).execute().data or []
    except Exception as e:
        return 'err', err_text(e)


def count_rows():
    return {t: svc.table(t).select('*', count='exact').limit(1).execute().count for t in COUNT_TABLES}


def new_password():
    return secrets.token_urlsafe(18) + 'aA1'


def make_auth_user(key, email):
    password = new_password()
    user = svc.auth.admin.create_user({'email': email, 'password': password, 'email_confirm': True}).user
    created['auth'][key] = {'id': user.id, 'email': email, 'password': password}
    # a signup trigger could add a Customer row for every new auth user: record it, so it is removed
    for row in svc.table('Customer').select('CustomerID').eq('AuthUserID', user.id).execute().data or []:
        created['customers'].append(row['CustomerID'])
        print(f'  note: a Customer row ({row["CustomerID"]}) appeared for {email}; it will be removed')
    return user.id


def sign_in(email, password):
    """A fresh anon-key client signed in as this user, like the portal's per-request client."""
    c = create_client(URL, ANON, options=ClientOptions(auto_refresh_token=False, persist_session=False))
    r = c.auth.sign_in_with_password({'email': email, 'password': password})
    c.postgrest.auth(r.session.access_token)
    return c


def sign_out(c):
    try:
        c.auth.sign_out({'scope': 'local'})
    except Exception:
        pass


def can_sign_in(email, password):
    try:
        sign_out(sign_in(email, password))
        return True
    except Exception as e:
        return err_text(e)


def insert(table, payload, id_col):
    return svc.table(table).insert(payload).execute().data[0][id_col]


def rand_digits(n):
    return ''.join(secrets.choice('0123456789') for _ in range(n))


def mu_now():
    return datetime.now(MU)


def appt(bike_id, start):
    """A Pending, unassigned appointment at `start` (Mauritius time)."""
    appt_id = insert('Appointment', {
        'Customer_bike_BikeID': bike_id, 'Employee_EmployeeID': None,
        'Appointment_Date': start.date().isoformat(), 'Appointment_time': start.strftime('%H:%M:00'),
        'AppointmentType': 'Inspection', 'Status': 'Pending'}, 'AppointmentID')
    created['appointments'].append(appt_id)
    return appt_id


def appt_row(appt_id):
    return svc.table('Appointment').select('Status, Employee_EmployeeID').eq('AppointmentID', appt_id).execute().data[0]


def auth_user_exists(user_id):
    try:
        return svc.auth.admin.get_user_by_id(user_id).user is not None
    except Exception:
        return False


def zztest_leftovers():
    found = []
    for table, col, pattern in (('Employee', 'Email', 'zztest-%'), ('Customer', 'Email', 'zztest-%'),
                                ('Role', 'Role_Name', 'ZZTEST%'), ('Supplier', 'SupplierName', 'ZZTEST%')):
        rows = svc.table(table).select(col).ilike(col, pattern).execute().data or []
        found += [f'{table}.{col}={r[col]}' for r in rows]
    users = svc.auth.admin.list_users(page=1, per_page=1000)
    found += [f'auth user {u.email}' for u in users if (u.email or '').startswith('zztest-')]
    return found


# -----------------------------------------------------------------------------
# preflight
# -----------------------------------------------------------------------------

def preflight():
    try:
        before = count_rows()
    except Exception as e:
        print('STOP: the service-role key cannot read the tables:', err_text(e))
        print('Run the GRANT SQL for service_role first. Nothing was created.')
        sys.exit(2)
    leftovers = zztest_leftovers()
    if leftovers:
        print('STOP: ZZTEST data from an earlier run exists. Nothing was created:', leftovers)
        sys.exit(3)
    return before


# -----------------------------------------------------------------------------
# setup
# -----------------------------------------------------------------------------

def setup():
    model_no = svc.table('Model').select('Model_No').limit(1).execute().data[0]['Model_No']

    mech_role = insert('Role', {'Role_Name': 'ZZTEST Mechanic', 'HourlyRate': 250, 'CanTakeAppointments': True}, 'Role_ID')
    created['roles'].append(mech_role)
    clerk_role = insert('Role', {'Role_Name': 'ZZTEST Clerk', 'HourlyRate': 180, 'CanTakeAppointments': False}, 'Role_ID')
    created['roles'].append(clerk_role)

    ids = {}
    ids['mech_auth'] = make_auth_user('mech', 'zztest-mech@example.com')
    ids['clerk_auth'] = make_auth_user('clerk', 'zztest-clerk@example.com')
    ids['cust_auth'] = make_auth_user('cust', 'zztest-cust@example.com')
    ids['supp_auth'] = make_auth_user('supp', 'zztest-supp@example.com')
    ids['staff_auth'] = make_auth_user('staff', 'zztest-staff@example.com')

    def employee(last, role, email, auth_id):
        emp_id = insert('Employee', {'FirstName': PREFIX, 'LastName': last, 'Phone': '5' + rand_digits(7),
                                     'Role_Role_ID': role, 'Email': email, 'AuthUserID': auth_id}, 'EmployeeID')
        created['employees'].append(emp_id)
        return emp_id

    ids['M'] = employee('Mechanic', mech_role, 'zztest-mech@example.com', ids['mech_auth'])
    ids['N'] = employee('Clerk', clerk_role, 'zztest-clerk@example.com', ids['clerk_auth'])
    ids['P'] = employee('Portal', clerk_role, 'zztest-portal@example.com', None)
    # S and T get the customer and staff logins only after the identity checks (link_shared),
    # so those logins are not employees while part B runs
    ids['S'] = employee('Shared', clerk_role, 'zztest-shared@example.com', None)
    ids['T'] = employee('Stafflink', clerk_role, 'zztest-stafflink@example.com', None)

    ids['customer'] = insert('Customer', {
        'FirstName': PREFIX, 'LastName': 'Customer', 'PhoneNumber': '5' + rand_digits(7),
        'Email': 'zztest-cust@example.com', 'Street': 'ZZTEST Street', 'Town': 'ZZTEST Town',
        'NIC': 'Z' + rand_digits(13), 'AuthUserID': ids['cust_auth']}, 'CustomerID')
    created['customers'].append(ids['customer'])
    ids['bike'] = insert('Customer_bike', {
        'RegistrationNumber': 'ZZ' + rand_digits(4), 'Year': 2020, 'VIN': 'ZZTEST' + rand_digits(11),
        'Model_Model_No': model_no, 'Customer_CustomerID': ids['customer']}, 'BikeID')
    created['bikes'].append(ids['bike'])

    ids['supplier'] = insert('Supplier', {
        'SupplierName': 'ZZTEST Supplier', 'Phone': '5' + rand_digits(7), 'Email': 'zztest-supp@example.com',
        'Address': 'ZZTEST Address', 'Country': 'Mauritius', 'AuthUserID': ids['supp_auth']}, 'SupplierID')
    created['suppliers'].append(ids['supplier'])

    try:
        svc.table('Staff_User').insert({'AuthUserID': ids['staff_auth']}).execute()
    except Exception:
        svc.table('Staff_User').insert({'AuthUserID': ids['staff_auth'], 'Email': 'zztest-staff@example.com'}).execute()
    created['staff_auth'].append(ids['staff_auth'])

    today = mu_now().date()

    def at(days, hh, mm):
        return datetime(today.year, today.month, today.day, hh, mm, tzinfo=MU) + timedelta(days=days)

    ids['A1'] = appt(ids['bike'], at(5, 10, 0))
    ids['A2'] = appt(ids['bike'], at(6, 10, 0))
    ids['A3'] = appt(ids['bike'], at(6, 10, 30))
    ids['A_leave'] = appt(ids['bike'], at(10, 10, 0))
    ids['A_short'] = appt(ids['bike'], (mu_now() + timedelta(minutes=70)).replace(second=0, microsecond=0))
    ids['today'] = today
    return ids


# -----------------------------------------------------------------------------
# A. portal, as the employees themselves
# -----------------------------------------------------------------------------

def portal_checks(ids):
    a = created['auth']
    n = sign_in(a['clerk']['email'], a['clerk']['password'])
    m = sign_in(a['mech']['email'], a['mech']['password'])
    d = ids['today']

    st, rows = select(n, 'my_employee_profile')
    record('A1', 'my_employee_profile is the caller only (clerk)',
           st == 'ok' and len(rows) == 1 and rows[0]['employee_id'] == ids['N'], f'{st} {rows}')
    st, rows = select(m, 'my_employee_profile')
    record('A1', 'my_employee_profile is the caller only (mechanic)',
           st == 'ok' and len(rows) == 1 and rows[0]['employee_id'] == ids['M']
           and rows[0]['can_take_appointments'] is True, f'{st} {rows}')

    for table in ('Employee', 'Role', 'Appointment', 'Attendance', 'Leave_Request'):
        st, rows = select(n, table)
        record('A2', f'base table {table} hidden from the employee', st == 'err' or rows == [],
               f'error: {rows}' if st == 'err' else f'{len(rows)} rows')

    st, v = call(n, 'clock_in')
    record('A3', 'clock_in', st == 'ok' and isinstance(v, int), f'{st} {v}')
    st, v = call(n, 'clock_in')
    record('A3', 'second clock_in', st == 'err' and 'ALREADY_CLOCKED_IN' in v, f'{st} {v}')
    st, v = call(n, 'clock_out')
    record('A3', 'clock_out returns hours', st == 'ok' and v is not None and float(v) >= 0, f'{st} {v}')
    st, v = call(n, 'clock_out')
    record('A3', 'second clock_out', st == 'err' and 'NOT_CLOCKED_IN' in v, f'{st} {v}')

    def leave(client, kind, start, end, reason=None):
        return call(client, 'apply_for_leave', {'p_type': kind, 'p_start': start.isoformat(),
                                                'p_end': end.isoformat(), 'p_reason': reason})

    st, valid_id = leave(n, 'Annual', d + timedelta(days=20), d + timedelta(days=21), 'ZZTEST trip')
    record('A4', 'apply_for_leave valid', st == 'ok' and isinstance(valid_id, int), f'{st} {valid_id}')
    st, v = leave(n, 'Annual', d + timedelta(days=21), d + timedelta(days=22))
    record('A4', 'overlapping leave', st == 'err' and 'OVERLAP' in v, f'{st} {v}')
    st, v = leave(n, 'Annual', d - timedelta(days=1), d - timedelta(days=1))
    record('A4', 'leave in the past', st == 'err' and 'DATE_IN_PAST' in v, f'{st} {v}')
    st, sick_id = leave(n, 'Sick', d - timedelta(days=3), d - timedelta(days=3))
    record('A4', 'sick leave back-dated 3 days', st == 'ok' and isinstance(sick_id, int), f'{st} {sick_id}')
    st, v = leave(n, 'Annual', d + timedelta(days=40), d + timedelta(days=100))
    record('A4', 'leave over 60 days', st == 'err' and 'TOO_LONG' in v, f'{st} {v}')
    st, v = leave(n, 'Personal', d + timedelta(days=120), d + timedelta(days=120), 'x' * 256)
    record('A4', 'reason over 255 characters', st == 'err' and 'REASON_TOO_LONG' in v, f'{st} {v}')
    st, kept_id = leave(n, 'Personal', d + timedelta(days=30), d + timedelta(days=31))
    record('A4', 'leave kept for the admin checks', st == 'ok' and isinstance(kept_id, int), f'{st} {kept_id}')

    st, v = call(m, 'cancel_my_leave', {'p_leave_id': valid_id})
    record('A5', "cancel someone else's leave", st == 'ok' and v is False, f'{st} {v}')
    st, v = call(n, 'cancel_my_leave', {'p_leave_id': valid_id})
    record('A5', 'cancel future Applied leave', st == 'ok' and v is True, f'{st} {v}')
    st, v = call(n, 'cancel_my_leave', {'p_leave_id': sick_id})
    record('A5', 'cancel leave that already started', st == 'ok' and v is False, f'{st} {v}')

    st, rows = select(n, 'my_leave_requests')
    got = sorted(r['leave_id'] for r in rows) if st == 'ok' else rows
    record('A6', 'my_leave_requests is own data only', st == 'ok' and got == sorted([valid_id, sick_id, kept_id]),
           f'{st} ids {got}')
    st, rows = select(n, 'my_attendance')
    record('A6', 'my_attendance is own data only', st == 'ok' and len(rows) == 1,
           f'{st} {len(rows) if st == "ok" else rows} rows')
    st, rows = select(n, 'my_pay_summary')
    record('A6', 'my_pay_summary has the clerk month', st == 'ok' and len(rows) == 1, f'{st} {rows}')
    st, rows = select(m, 'my_attendance')
    record('A6', 'my_attendance empty for the mechanic', st == 'ok' and rows == [], f'{st} {rows}')
    st, rows = select(m, 'my_leave_requests')
    record('A6', "my_leave_requests has none of the clerk's leave", st == 'ok' and rows == [], f'{st} {rows}')

    st, v = call(n, 'claim_appointment', {'p_appointment_id': ids['A1']})
    record('A7', 'non-mechanic claim', st == 'err' and 'NOT_A_MECHANIC' in v, f'{st} {v}')
    st, rows = select(n, 'available_appointments')
    record('A7', 'available_appointments empty for a non-mechanic', st == 'ok' and rows == [],
           f'{st} {len(rows) if st == "ok" else rows} rows')
    st, rows = select(n, 'my_jobs')
    record('A7', 'my_jobs empty for a non-mechanic', st == 'ok' and rows == [], f'{st} {rows}')

    st, v = leave(m, 'Annual', d + timedelta(days=10), d + timedelta(days=10))
    record('A8', 'mechanic leave on the job day', st == 'ok', f'{st} {v}')
    st, rows = select(m, 'available_appointments')
    avail = [r['appointment_id'] for r in rows] if st == 'ok' else []
    mine = sorted(i for i in avail if i in created['appointments'])
    record('A8', 'available_appointments lists the open test jobs',
           st == 'ok' and ids['A1'] in avail and ids['A_short'] in avail, f'{st} test ids listed {mine}')
    record('A8', 'available_appointments hides the leave-day job', st == 'ok' and ids['A_leave'] not in avail,
           f'A_leave {ids["A_leave"]} listed: {ids["A_leave"] in avail}')

    st, v = call(m, 'claim_appointment', {'p_appointment_id': ids['A1']})
    row = appt_row(ids['A1'])
    record('A8', 'mechanic claims a Pending unassigned job',
           st == 'ok' and v is True and row['Status'] == 'Confirmed' and row['Employee_EmployeeID'] == ids['M'],
           f'{st} {v}; row {row}')
    st, v = call(m, 'claim_appointment', {'p_appointment_id': ids['A1']})
    record('A8', 'second claim', st == 'err' and 'NOT_AVAILABLE' in v, f'{st} {v}')
    st, v = call(m, 'claim_appointment', {'p_appointment_id': ids['A_leave']})
    record('A8', 'claim on a leave day', st == 'err' and 'ON_LEAVE' in v, f'{st} {v}')
    st, v = call(m, 'claim_appointment', {'p_appointment_id': ids['A2']})
    record('A8', 'claim job A2', st == 'ok' and v is True, f'{st} {v}')
    st, v = call(m, 'claim_appointment', {'p_appointment_id': ids['A3']})
    record('A8', 'claim a job 30 minutes after A2', st == 'err' and 'SLOT_CONFLICT' in v, f'{st} {v}')
    st, v = call(m, 'claim_appointment', {'p_appointment_id': ids['A_short']})
    record('A8', 'claim a job 70 minutes ahead', st == 'ok' and v is True, f'{st} {v}')
    st, v = call(m, 'release_appointment', {'p_appointment_id': ids['A_short']})
    record('A8', 'release less than 2 hours ahead', st == 'ok' and v is False, f'{st} {v}')
    st, v = call(m, 'release_appointment', {'p_appointment_id': ids['A1']})
    row = appt_row(ids['A1'])
    record('A8', 'release at least 2 hours ahead',
           st == 'ok' and v is True and row['Status'] == 'Pending' and row['Employee_EmployeeID'] is None,
           f'{st} {v}; row {row}')

    st, rows = select(m, 'my_jobs')
    jobs = {r['appointment_id']: r for r in rows} if st == 'ok' else {}
    names = sorted({r['customer_name'] for r in jobs.values()})
    keys = sorted(next(iter(jobs.values())).keys()) if jobs else []
    record('A9', 'my_jobs lists only the claimed jobs',
           st == 'ok' and sorted(jobs) == sorted([ids['A2'], ids['A_short']]), f'{st} ids {sorted(jobs)}')
    record('A9', 'customer_name is first name and last initial, no phone',
           names == ['ZZTEST C.'] and not any('phone' in k for k in keys), f'names {names}; columns {keys}')

    sign_out(n)
    sign_out(m)


# -----------------------------------------------------------------------------
# B. identity (and a D probe: can a staff session read Staff_User?)
# -----------------------------------------------------------------------------

def identity_checks(ids):
    a = created['auth']
    for key, label in (('staff', 'staff'), ('supp', 'supplier'), ('cust', 'customer')):
        c = sign_in(a[key]['email'], a[key]['password'])
        st, v = call(c, 'clock_in')
        record('B', f'{label} login clock_in', st == 'err' and 'NOT_EMPLOYEE' in v, f'{st} {v}')
        st, rows = select(c, 'my_employee_profile')
        record('B', f'{label} login my_employee_profile', st == 'ok' and rows == [], f'{st} {rows}')
        if key == 'staff':
            st, rows = select(c, 'Staff_User', 'AuthUserID', AuthUserID=ids['staff_auth'])
            print(f'  D probe: staff session reading its own Staff_User row: {st} {rows}')
        sign_out(c)


def link_shared(ids):
    """After part B: employee S shares the customer login, employee T shares the staff login."""
    svc.table('Employee').update({'AuthUserID': ids['cust_auth']}).eq('EmployeeID', ids['S']).execute()
    svc.table('Employee').update({'AuthUserID': ids['staff_auth']}).eq('EmployeeID', ids['T']).execute()


# -----------------------------------------------------------------------------
# C. Admin Panel routes (Flask test client, temporary ZZTEST staff user)
# -----------------------------------------------------------------------------

def admin_checks(ids):
    from app import create_app
    app = create_app()
    app.config.update(TESTING=True)
    client = app.test_client()
    a = created['auth']
    d = ids['today']

    def post(path, data=None):
        client.post(path, data=data or {})
        with client.session_transaction() as s:
            flashes = [str(msg) for _, msg in s.get('_flashes', [])]
            s.pop('_flashes', None)
        return flashes

    r = client.post('/auth/login', data={'email': a['staff']['email'], 'password': a['staff']['password']})
    logged_in = r.status_code == 302 and '/dashboard' in r.headers.get('Location', '')
    record('C0', 'admin login as the ZZTEST staff user', logged_in, f'{r.status_code} {r.headers.get("Location")}')
    if not logged_in:
        return

    # C1 create portal login
    flashes = post(f'/employees/{ids["P"]}/create-login')
    p_auth = svc.table('Employee').select('AuthUserID').eq('EmployeeID', ids['P']).execute().data[0]['AuthUserID']
    if p_auth:
        created['auth']['portal'] = {'id': p_auth, 'email': 'zztest-portal@example.com', 'password': None}
    shown = [f for f in flashes if 'data-sp-keep-open' in f]
    match = re.search(r'data-sp-keep-open>([^<]+)</code>', shown[0]) if shown else None
    signed = can_sign_in('zztest-portal@example.com', match.group(1)) if match else False
    record('C1', 'Create Portal Login', bool(p_auth) and bool(match) and signed is True,
           f'AuthUserID saved: {bool(p_auth)}; one-time password shown: {bool(match)}; '
           f'sign-in with it: {signed}; flash: {hide(flashes)}')

    # C2 reset on a portal-only login must work
    flashes = post(f'/employees/{ids["P"]}/reset-password')
    record('C2', 'Reset Portal Password on a portal-only employee works',
           any('Portal password reset' in f for f in flashes), f'flash: {hide(flashes)}')

    # C3 reset on a login that is also a customer login must be refused
    flashes = post(f'/employees/{ids["S"]}/reset-password')
    still = can_sign_in(a['cust']['email'], a['cust']['password'])
    record('C3', 'Reset refused for a login shared with a customer',
           any(SHARED_MSG in f for f in flashes) and still is True,
           f'flash: {hide(flashes)}; customer password unchanged: {still}')

    # D: reset on a login that is also a staff login must be refused (the Staff_User lookup)
    flashes = post(f'/employees/{ids["T"]}/reset-password')
    still = can_sign_in(a['staff']['email'], a['staff']['password'])
    record('D', 'Reset refused for a login shared with a staff user (Staff_User lookup)',
           any(SHARED_MSG in f for f in flashes) and still is True,
           f'flash: {hide(flashes)}; staff password unchanged: {still}')

    # C4 close an open shift
    clock_in = datetime.now(timezone.utc) - timedelta(hours=3)
    shift_id = insert('Attendance', {'Employee_EmployeeID': ids['M'], 'ClockIn': clock_in.isoformat()}, 'AttendanceID')
    created['attendance'].append(shift_id)
    out = (mu_now() - timedelta(hours=1)).strftime('%Y-%m-%dT%H:%M')
    flashes = post(f'/attendance/{shift_id}/close', {'clock_out': out})
    row = svc.table('Attendance').select('ClockOut').eq('AttendanceID', shift_id).execute().data[0]
    record('C4', 'Close shift on an open shift', row['ClockOut'] is not None and any('Shift closed' in f for f in flashes),
           f'ClockOut {row["ClockOut"]}; flash: {flashes}')

    # C5 pages render with the ZZTEST data
    r = client.get(f'/attendance/?month={mu_now():%Y-%m}')
    body = r.get_data(as_text=True)
    record('C5', 'Attendance page shows the ZZTEST shifts',
           r.status_code == 200 and 'ZZTEST Mechanic' in body and 'ZZTEST Clerk' in body,
           f'{r.status_code}; names present: {"ZZTEST Mechanic" in body}, {"ZZTEST Clerk" in body}')
    r = client.get(f'/employee-leaves/?employee={ids["N"]}')
    body = r.get_data(as_text=True)
    record('C5', 'Employee Leaves page shows the ZZTEST leave',
           r.status_code == 200 and 'ZZTEST Clerk' in body and 'Personal' in body,
           f'{r.status_code}; name present: {"ZZTEST Clerk" in body}')

    # C6 appointment leave warning
    leave_day = d + timedelta(days=30)
    if leave_day.weekday() == 6:                    # closed on Sundays (Task 74); the leave covers day 31 too
        leave_day += timedelta(days=1)
    flashes = post('/appointments/create', {
        'Customer_bike_BikeID': str(ids['bike']), 'Employee_EmployeeID': str(ids['N']),
        'Appointment_Date': leave_day.isoformat(), 'Appointment_time': '11:00',
        'AppointmentType': 'Inspection', 'Status': 'Confirmed'})
    for row in svc.table('Appointment').select('AppointmentID').eq('Customer_bike_BikeID', ids['bike']).execute().data or []:
        if row['AppointmentID'] not in created['appointments']:
            created['appointments'].append(row['AppointmentID'])
    record('C6', 'appointment on a leave day saves with the warning',
           any('created successfully' in f for f in flashes) and any('has applied for leave on' in f for f in flashes),
           f'flash: {flashes}')

    # C7 delete: a portal-only login is removed, shared logins are kept
    def deleted(emp_id):
        return not svc.table('Employee').select('EmployeeID').eq('EmployeeID', emp_id).execute().data

    existed = auth_user_exists(p_auth) if p_auth else False
    flashes = post(f'/employees/delete/{ids["P"]}')
    gone, left = deleted(ids['P']), auth_user_exists(p_auth) if p_auth else None
    record('C7', 'delete removes a portal-only auth user', gone and existed and left is False,
           f'row deleted: {gone}; auth user existed: {existed}, still exists: {left}; flash: {flashes}')
    flashes = post(f'/employees/delete/{ids["S"]}')
    gone, kept = deleted(ids['S']), auth_user_exists(ids['cust_auth'])
    record('C7', 'delete keeps a login shared with a customer', gone and kept,
           f'row deleted: {gone}; customer auth user kept: {kept}; flash: {flashes}')
    flashes = post(f'/employees/delete/{ids["T"]}')
    gone, kept = deleted(ids['T']), auth_user_exists(ids['staff_auth'])
    record('D', 'delete keeps a login shared with a staff user', gone and kept,
           f'row deleted: {gone}; staff auth user kept: {kept}; flash: {flashes}')

    client.get('/auth/logout')


# -----------------------------------------------------------------------------
# cleanup: only the recorded ZZTEST ids, children first
# -----------------------------------------------------------------------------

def cleanup():
    problems = []

    def step(label, fn):
        try:
            fn()
        except Exception as e:
            problems.append(f'{label}: {err_text(e)}')

    emp = created['employees']
    if emp:
        step('attendance', lambda: svc.table('Attendance').delete().in_('Employee_EmployeeID', emp).execute())
        step('leave', lambda: svc.table('Leave_Request').delete().in_('Employee_EmployeeID', emp).execute())
    if created['appointments']:
        step('appointments', lambda: svc.table('Appointment').delete().in_('AppointmentID', created['appointments']).execute())
    if emp:
        step('employees', lambda: svc.table('Employee').delete().in_('EmployeeID', emp).execute())
    if created['bikes']:
        step('customer bikes', lambda: svc.table('Customer_bike').delete().in_('BikeID', created['bikes']).execute())
    if created['customers']:
        step('customers', lambda: svc.table('Customer').delete().in_('CustomerID', created['customers']).execute())
    if created['suppliers']:
        step('suppliers', lambda: svc.table('Supplier').delete().in_('SupplierID', created['suppliers']).execute())
    if created['staff_auth']:
        step('staff users', lambda: svc.table('Staff_User').delete().in_('AuthUserID', created['staff_auth']).execute())
    if created['roles']:
        step('roles', lambda: svc.table('Role').delete().in_('Role_ID', created['roles']).execute())
    for user in created['auth'].values():
        if auth_user_exists(user['id']):
            step(f'auth user {user["email"]}', lambda uid=user['id']: svc.auth.admin.delete_user(uid))

    try:
        leftovers = zztest_leftovers()
    except Exception as e:
        leftovers = [f'leftover check failed: {err_text(e)}']
    return problems, leftovers


def main():
    before = preflight()
    print('Row counts before:', before)
    try:
        ids = setup()
        portal_checks(ids)
        identity_checks(ids)
        link_shared(ids)
        admin_checks(ids)
    except Exception:
        print('ERROR during the checks (cleanup still runs):')
        traceback.print_exc()
    finally:
        problems, leftovers = cleanup()
        after = count_rows()
        print()
        print('Row counts before:', before)
        print('Row counts after: ', after)
        print('Counts unchanged:', before == after)
        print('Cleanup problems:', problems or 'none')
        print('ZZTEST rows or auth users left:', leftovers or 'none')
        passed = sum(1 for r in results if r[2])
        print(f'Checks: {passed} PASS, {len(results) - passed} FAIL')
        for check_id, name, ok, detail in results:
            if not ok:
                print(f'  FAIL {check_id} {name}: {detail}')


if __name__ == '__main__':
    main()
