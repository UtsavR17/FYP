"""
In-memory fake of the Supabase backend as seen by the Employee Portal (Task 50).

Every call to `new_client()` stands in for `new_anon_client()`: a fresh anon client. The
backend keeps Auth users, issued tokens, and per-employee view rows (my_employee_profile,
my_attendance, my_pay_summary, my_leave_requests, my_jobs, available_appointments,
delivery_orders), and
implements the portal functions (clock_in, clock_out, apply_for_leave, cancel_my_leave,
claim_appointment, release_appointment, mark_order_delivered) with their error codes.

Like the real database, a client can read only the views and only after postgrest.auth()
with a valid token; any base table raises a permission error. Every call is recorded in
`calls` as (client_number, kind, name), and each view query's column list in `selects`.

Test controls:
  expired          access tokens that set_session() must refresh (new pair issued)
  fail_set_session set_session() raises (expired refresh token)
  fail_views       view names whose reads raise
  rpc_errors       rpc name -> error code raised (e.g. {'claim_appointment': 'ON_LEAVE'})
  rpc_results      rpc name -> value returned instead of the default behaviour
  fail_update_user update_user() raises with this message
"""
import copy
import itertools
from datetime import datetime, timedelta, timezone

from fake_supabase import FakeSupabase

MU = timezone(timedelta(hours=4))

VIEWS = ('my_employee_profile', 'my_attendance', 'my_pay_summary', 'my_leave_requests',
         'my_jobs', 'available_appointments', 'delivery_orders',
         # Task 70 (employee_sales_fake.py)
         'sale_bikes', 'sale_parts', 'my_sales', 'my_sale_items', 'my_sale_payments',
         # Parts used on a job (test_employee_job_parts.py)
         'job_parts', 'my_job_parts')


class FakeAPIError(Exception):
    """Shaped like postgrest's APIError (message, code)."""
    def __init__(self, message, code='P0001'):
        super().__init__(message)
        self.message, self.code = message, code


class FakeAuthApiError(Exception):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.message, self.status = message, status


class _Obj:
    def __init__(self, **kw):
        self.__dict__.update(kw)


def auth_response(access, refresh, user_id, email):
    return _Obj(session=_Obj(access_token=access, refresh_token=refresh),
                user=_Obj(id=user_id, email=email))


class PortalBackend:
    def __init__(self):
        self.users = {}        # email -> {'id', 'password'}
        self.data = {}         # user id -> FakeSupabase holding that user's view rows
        self.access = {}       # access token -> user id
        self.refresh = {}      # refresh token -> user id
        self.clients = []
        self.calls = []
        self.selects = []      # (view, columns)
        self.expired = set()
        self.fail_set_session = False
        self.fail_views = set()
        self.rpc_errors = {}
        self.rpc_results = {}
        self.fail_update_user = None
        self._ids = itertools.count(1)

    # -- setup ---------------------------------------------------------------
    def add_user(self, email, password='Secret123', user_id=None, profile=None, **views):
        user_id = user_id or f'user-{len(self.users) + 1}'
        self.users[email.lower()] = {'id': user_id, 'password': password, 'email': email}
        tables = {name: [] for name in VIEWS}
        if profile is not None:
            tables['my_employee_profile'] = [profile]
        for name, rows in views.items():
            tables[name] = rows
        db = FakeSupabase(tables)
        self.data[user_id] = db
        self._install_rpcs(user_id, db)
        return user_id

    def issue(self, user_id):
        n = next(self._ids)
        access, refresh = f'acc-{user_id}-{n}', f'ref-{user_id}-{n}'
        self.access[access] = user_id
        self.refresh[refresh] = user_id
        return access, refresh

    def new_client(self):
        client = PortalClient(self, len(self.clients) + 1)
        self.clients.append(client)
        return client

    def view(self, user_id, name):
        return self.data[user_id].tables.setdefault(name, [])

    # -- portal functions --------------------------------------------------------
    def _install_rpcs(self, user_id, db):
        backend = self

        def raise_code(name):
            code = backend.rpc_errors.get(name)
            if code:
                raise FakeAPIError(code)

        def clock_in(db, params):
            raise_code('clock_in')
            shifts = db.tables['my_attendance']
            if any(s.get('is_open') for s in shifts):
                raise FakeAPIError('ALREADY_CLOCKED_IN')
            new_id = max([s['attendance_id'] for s in shifts], default=0) + 1
            shifts.append({'attendance_id': new_id, 'clock_in': datetime.now(timezone.utc).isoformat(),
                           'clock_out': None, 'is_open': True, 'hours': 0, 'capped': False})
            return new_id

        def clock_out(db, params):
            raise_code('clock_out')
            open_rows = [s for s in db.tables['my_attendance'] if s.get('is_open')]
            if not open_rows:
                raise FakeAPIError('NOT_CLOCKED_IN')
            hours = backend.rpc_results.get('clock_out', 7.5)
            open_rows[0].update(clock_out=datetime.now(timezone.utc).isoformat(), is_open=False, hours=hours)
            return hours

        def apply_for_leave(db, params):
            raise_code('apply_for_leave')
            rows = db.tables['my_leave_requests']
            new_id = max([r['leave_id'] for r in rows], default=0) + 1
            start = datetime.strptime(params['p_start'], '%Y-%m-%d').date()
            end = datetime.strptime(params['p_end'], '%Y-%m-%d').date()
            rows.append({'leave_id': new_id, 'leave_type': params['p_type'], 'start_date': params['p_start'],
                         'end_date': params['p_end'], 'days': (end - start).days + 1,
                         'reason': params['p_reason'], 'status': 'Applied',
                         'applied_date': datetime.now(MU).isoformat()})   # timestamptz, as in the view
            return new_id

        def cancel_my_leave(db, params):
            raise_code('cancel_my_leave')
            if 'cancel_my_leave' in backend.rpc_results:
                return backend.rpc_results['cancel_my_leave']
            today = datetime.now(MU).date().isoformat()
            for r in db.tables['my_leave_requests']:
                if r['leave_id'] == params['p_leave_id'] and r['status'] == 'Applied' and r['start_date'] > today:
                    r['status'] = 'Cancelled'
                    return True
            return False

        def claim_appointment(db, params):
            raise_code('claim_appointment')
            if 'claim_appointment' in backend.rpc_results:
                return backend.rpc_results['claim_appointment']
            avail = db.tables['available_appointments']
            match = [a for a in avail if a['appointment_id'] == params['p_appointment_id']]
            if not match:
                raise FakeAPIError('NOT_AVAILABLE')
            avail.remove(match[0])
            db.tables['my_jobs'].append(dict(match[0], status='Confirmed'))
            return True

        def release_appointment(db, params):
            raise_code('release_appointment')
            if 'release_appointment' in backend.rpc_results:
                return backend.rpc_results['release_appointment']
            jobs = db.tables['my_jobs']
            match = [j for j in jobs if j['appointment_id'] == params['p_appointment_id']
                     and j['status'] == 'Confirmed']
            if not match:
                return False
            jobs.remove(match[0])
            return True

        def mark_order_delivered(db, params):
            raise_code('mark_order_delivered')
            if 'mark_order_delivered' in backend.rpc_results:
                return backend.rpc_results['mark_order_delivered']
            role = (db.tables['my_employee_profile'] or [{}])[0].get('role_name') or ''
            if role.strip().lower() != 'delivery':
                raise FakeAPIError('NOT_DELIVERY_STAFF')
            orders = db.tables['delivery_orders']
            match = [o for o in orders if o['order_id'] == params['p_order_id']]
            if not match:
                raise FakeAPIError('NOT_OUT_FOR_DELIVERY')
            orders.remove(match[0])
            return True

        db.rpc_handlers.update({
            'clock_in': clock_in, 'clock_out': clock_out, 'apply_for_leave': apply_for_leave,
            'cancel_my_leave': cancel_my_leave, 'claim_appointment': claim_appointment,
            'release_appointment': release_appointment, 'mark_order_delivered': mark_order_delivered,
        })


class _Postgrest:
    def __init__(self, client):
        self.client = client

    def auth(self, token):
        self.client.backend.calls.append((self.client.number, 'postgrest.auth', token))
        self.client.authorised = self.client.backend.access.get(token)


class _Auth:
    def __init__(self, client):
        self.client = client

    @property
    def backend(self):
        return self.client.backend

    def sign_in_with_password(self, credentials):
        email = (credentials.get('email') or '').lower()
        self.backend.calls.append((self.client.number, 'sign_in', email))
        user = self.backend.users.get(email)
        if not user or user['password'] != credentials.get('password'):
            raise FakeAuthApiError('Invalid login credentials')
        access, refresh = self.backend.issue(user['id'])
        self.client.user_id = user['id']
        return auth_response(access, refresh, user['id'], user['email'])

    def set_session(self, access, refresh):
        self.backend.calls.append((self.client.number, 'set_session', access))
        if self.backend.fail_set_session or refresh not in self.backend.refresh:
            raise FakeAuthApiError('Invalid Refresh Token')
        user_id = self.backend.refresh[refresh]
        if access in self.backend.expired or access not in self.backend.access:
            access, refresh = self.backend.issue(user_id)
        self.client.user_id = user_id
        return auth_response(access, refresh, user_id, None)

    def sign_out(self, options=None):
        self.backend.calls.append((self.client.number, 'sign_out', (options or {}).get('scope')))

    def update_user(self, attributes):
        self.backend.calls.append((self.client.number, 'update_user', None))
        if self.backend.fail_update_user:
            raise FakeAuthApiError(self.backend.fail_update_user, status=422)
        if not self.client.user_id:
            raise FakeAuthApiError('Auth session missing!', status=401)
        for user in self.backend.users.values():
            if user['id'] == self.client.user_id:
                user['password'] = attributes['password']
        return _Obj(user=_Obj(id=self.client.user_id))


class PortalClient:
    def __init__(self, backend, number):
        self.backend = backend
        self.number = number
        self.user_id = None
        self.authorised = None
        self.auth = _Auth(self)
        self.postgrest = _Postgrest(self)

    def _db(self, kind, name):
        self.backend.calls.append((self.number, kind, name))
        if not self.authorised:
            raise FakeAPIError('permission denied (anon)', code='42501')
        return self.backend.data[self.authorised]

    def table(self, name):
        db = self._db('table', name)
        if name not in VIEWS:
            raise FakeAPIError(f'permission denied for table {name}', code='42501')
        if name in self.backend.fail_views:
            raise FakeAPIError('simulated view failure', code='XX000')
        backend = self.backend
        query = db.table(name)
        original_select = query.select

        def select(columns='*', **kw):
            backend.selects.append((name, columns))
            return original_select(columns, **kw)
        query.select = select
        return query

    def rpc(self, name, params=None):
        return self._db('rpc', name).rpc(name, copy.deepcopy(params or {}))
