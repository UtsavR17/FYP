"""
Employee Portal authentication (Task 50).

Same isolation pattern as the Supplier Portal (Task 35):
  - The Admin Panel shares one module-level Supabase client. The portal never
    touches it. Every portal request builds its OWN client from the anon key
    and authenticates it with the employee's tokens, so database rules (the
    my_* views and the portal functions) decide what the employee sees.
  - The employee's tokens live under their own Flask session keys
    (EMPLOYEE_SESSION_KEYS). Portal logout clears only those keys; admin and
    supplier logout never clear them.
  - No service-role key is used anywhere in the portal.
"""
from functools import wraps

from flask import g, redirect, session, url_for
from supabase import Client, create_client
from supabase.lib.client_options import ClientOptions

# Only the URL and anon key constants are imported: never the shared client
from app.supabase_client import SUPABASE_ANON_KEY, SUPABASE_URL
from app.modules.employee_portal.services import get_open_shift
from app.utils.flash_messages import flash_error, flash_warning
from app.utils.read_retry import install_read_retry


EMPLOYEE_SESSION_KEYS = (
    'employee_access_token',
    'employee_refresh_token',
    'employee_id',
    'employee_name',
    'employee_email',
)

# Explicit column list of the my_employee_profile view (never select *)
PROFILE_COLUMNS = (
    'employee_id, first_name, last_name, phone, email, role_name, '
    'hourly_rate, can_take_appointments, supervisor_name'
)

NOT_LINKED_MSG = 'This login is not linked to an employee account.'
EXPIRED_MSG = 'Your employee session has expired. Please sign in again.'
NOT_MECHANIC_MSG = 'The Jobs page is only available to staff who take appointments.'
NOT_DELIVERY_MSG = 'The Deliveries page is only available to delivery staff.'

# Task 66: the delivery role is recognised by its name, exactly as the database
# function is_delivery_employee() does it (spaces around it and capitals ignored)
DELIVERY_ROLE = 'delivery'

# Task 70: the same for the sales role (database function is_sales_employee)
SALES_ROLE = 'sales'
NOT_SALES_MSG = 'The sales pages are only available to sales staff.'
CLOCK_IN_FIRST_MSG = 'Clock in first. The sales pages work only while you are clocked in.'
SHIFT_CHECK_FAILED_MSG = 'Could not check whether you are clocked in. Please try again.'


class EmployeeSessionError(Exception):
    """The stored employee tokens are missing, expired or rejected."""


def new_anon_client() -> Client:
    """
    A fresh, unauthenticated client using the same URL and anon key as the
    admin client. auto_refresh_token is off so no background Timer thread is
    started (it would rotate the refresh token behind the session's back).
    Reads are retried once after a dropped connection (Task 65); writes never are.
    """
    return install_read_retry(create_client(
        SUPABASE_URL,
        SUPABASE_ANON_KEY,
        options=ClientOptions(auto_refresh_token=False, persist_session=False),
    ))


def clear_employee_session():
    """Remove only the employee portal keys from the Flask session."""
    for key in EMPLOYEE_SESSION_KEYS:
        session.pop(key, None)


def get_employee_client() -> Client:
    """
    Return a client authenticated as the logged-in employee for this request.

    set_session() refreshes the access token when it has expired; the
    (possibly new) token pair is written back to the Flask session. The
    PostgREST client is then explicitly authorised with the access token so
    every query runs as the employee.

    Raises EmployeeSessionError on any failure.
    """
    cached = g.get('employee_client')
    if cached is not None:
        return cached

    access_token = session.get('employee_access_token')
    refresh_token = session.get('employee_refresh_token')
    if not access_token or not refresh_token:
        raise EmployeeSessionError('No employee session.')

    try:
        client = new_anon_client()
        response = client.auth.set_session(access_token, refresh_token)
        if not response or not response.session or not response.session.access_token:
            raise EmployeeSessionError('Employee session could not be restored.')

        new_access = response.session.access_token
        new_refresh = response.session.refresh_token or refresh_token
        session['employee_access_token'] = new_access
        session['employee_refresh_token'] = new_refresh

        client.postgrest.auth(new_access)
    except EmployeeSessionError:
        raise
    except Exception as e:
        raise EmployeeSessionError('Employee session could not be restored.') from e

    g.employee_client = client
    return client


def load_profile(client):
    """The caller's my_employee_profile row, or None when the login is not an employee."""
    result = client.table('my_employee_profile').select(PROFILE_COLUMNS).limit(1).execute()
    rows = result.data or []
    return rows[0] if rows else None


def sign_out_quietly(client):
    """Revoke only this client's session; errors are ignored."""
    try:
        client.auth.sign_out({'scope': 'local'})
    except Exception:
        pass


def employee_login_required(f):
    """
    Portal equivalent of @login_required.

    1. Requires the employee tokens in the Flask session (an admin or
       supplier session does not count).
    2. Restores a per-request employee client (get_employee_client).
    3. Confirms the JWT still maps to the employee stored in the session by
       reading the caller's my_employee_profile row. An unlinked or deleted
       employee is signed out immediately.
    The profile row is kept in g.employee_profile for the page and the
    navigation. On any failure only the employee keys are cleared and the
    browser is sent to the portal login page.
    """
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if not session.get('employee_access_token'):
            return redirect(url_for('employee_portal.login'))

        try:
            client = get_employee_client()
            profile = load_profile(client)
        except Exception:
            clear_employee_session()
            flash_warning(EXPIRED_MSG)
            return redirect(url_for('employee_portal.login'))

        if not profile or str(profile.get('employee_id')) != str(session.get('employee_id')):
            sign_out_quietly(client)
            clear_employee_session()
            flash_error(NOT_LINKED_MSG)
            return redirect(url_for('employee_portal.login'))

        g.employee_profile = profile
        return f(*args, **kwargs)
    return decorated_function


def is_mechanic():
    """True when the logged-in employee's role may take appointments."""
    profile = g.get('employee_profile') or {}
    return profile.get('can_take_appointments') is True


def mechanic_required(f):
    """
    Server-side gate for the Jobs page and its actions. Use below
    @employee_login_required. Other roles are sent back to the dashboard.
    """
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if not is_mechanic():
            flash_error(NOT_MECHANIC_MSG)
            return redirect(url_for('employee_portal.dashboard'))
        return f(*args, **kwargs)
    return decorated_function


def is_delivery_staff():
    """True when the logged-in employee has the delivery role (Task 66)."""
    profile = g.get('employee_profile') or {}
    return (profile.get('role_name') or '').strip().lower() == DELIVERY_ROLE


def delivery_required(f):
    """
    Server-side gate for the Deliveries page and its action. Use below
    @employee_login_required. Other roles are sent back to the dashboard.
    The database checks the role again in the view and in the function.
    """
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if not is_delivery_staff():
            flash_error(NOT_DELIVERY_MSG)
            return redirect(url_for('employee_portal.dashboard'))
        return f(*args, **kwargs)
    return decorated_function


def is_sales_staff():
    """True when the logged-in employee has the sales role (Task 70)."""
    profile = g.get('employee_profile') or {}
    return (profile.get('role_name') or '').strip().lower() == SALES_ROLE


def sales_required(f):
    """
    Server-side gate for the sales pages: the sales role AND an open shift. Use below
    @employee_login_required. Everyone else is sent back to the dashboard. The database checks
    both again in every sales view and function.
    """
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if not is_sales_staff():
            flash_error(NOT_SALES_MSG)
            return redirect(url_for('employee_portal.dashboard'))
        try:
            clocked_in = get_open_shift(get_employee_client()) is not None
        except Exception:
            flash_error(SHIFT_CHECK_FAILED_MSG)
            return redirect(url_for('employee_portal.dashboard'))
        if not clocked_in:
            flash_warning(CLOCK_IN_FIRST_MSG)
            return redirect(url_for('employee_portal.dashboard'))
        return f(*args, **kwargs)
    return decorated_function
