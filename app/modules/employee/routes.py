import secrets
from datetime import datetime, timedelta, timezone

from flask import render_template, request, redirect, url_for
from markupsafe import Markup
from app.modules.employee import bp
from app.auth.decorators import login_required
from app.supabase_client import supabase
from app.utils.pagination import paginate
from app.utils.flash_messages import flash_success, flash_error, flash_warning, flash_info
from app.utils.validators import required_fields, is_valid_email
from app.utils.text import norm


# -- Employee Portal support (Task 50) -----------------------------------------
MU_TZ = timezone(timedelta(hours=4))
EMAIL_MAX = 100
EMAIL_DUPLICATE_MSG = 'This email is already used by another employee.'
EMAIL_UNIQUE_INDEX = 'employee_email_unique_ci'
PORTAL_LOGIN_PATH = '/employee-portal/login'
ACTIVE_LEAVE_STATUSES = ('Applied', 'Approved')
SHARED_LOGIN_MSG = (
    'This login is also used for another account (online shop, supplier, staff or another '
    'employee). The password cannot be reset here.'
)
SHARED_LOGIN_KEPT_MSG = 'Employee deleted. The linked login was kept.'
NO_EMAIL_FOR_LOGIN_MSG = (
    'Add an email address to this employee and save it before creating a portal login.'
)


def _mauritius_today():
    return datetime.now(MU_TZ).date()


def _validate_email(raw_value):
    """
    Optional employee email (Task 50). Returns (value, error): the value is stored
    lower-cased, and an empty field is saved as NULL.
    """
    value = (raw_value or '').strip().lower()
    if not value:
        return None, None
    if len(value) > EMAIL_MAX:
        return None, f'Email must not exceed {EMAIL_MAX} characters.'
    if not is_valid_email(value):
        return None, 'Please enter a valid email address.'
    return value, None


def _is_duplicate_email_error(error):
    """True for the unique violation on Employee_Email_unique_ci."""
    text = str(getattr(error, 'message', None) or error).lower()
    code = str(getattr(error, 'code', '') or '')
    return EMAIL_UNIQUE_INDEX in text or (
        (code == '23505' or 'duplicate' in text or 'unique' in text) and 'email' in text
    )


def _employees_on_leave(today):
    """
    EmployeeIDs whose Applied or Approved leave covers `today` (Mauritius date),
    from one batched query. A failure gives an empty set (no badge).
    """
    try:
        rows = (
            supabase.table('Leave_Request')
            .select('Employee_EmployeeID')
            .in_('Status', list(ACTIVE_LEAVE_STATUSES))
            .lte('StartDate', today.isoformat())
            .gte('EndDate', today.isoformat())
            .execute()
        ).data or []
    except Exception:
        return set()
    return {r.get('Employee_EmployeeID') for r in rows}


def _get_form_options(exclude_employee_id=None):
    """
    Fetch dropdown options for the Employee Create and Edit forms.

    Args:
        exclude_employee_id: EmployeeID to exclude from the Supervisor
                             dropdown. Pass the current employee's ID
                             on Edit to prevent self-referencing.

    Returns:
        role_options:       list of (Role_ID, Role_Name) tuples
        supervisor_options: list of (EmployeeID, Full Name) tuples
    """
    role_options = []
    supervisor_options = []

    try:
        role_result = (
            supabase.table('Role')
            .select('Role_ID, Role_Name')
            .order('Role_Name')
            .execute()
        )
        role_options = [
            (r['Role_ID'], r['Role_Name'])
            for r in (role_result.data or [])
        ]
    except Exception:
        pass

    try:
        emp_result = (
            supabase.table('Employee')
            .select('EmployeeID, FirstName, LastName')
            .order('LastName')
            .execute()
        )
        supervisor_options = [
            (
                e['EmployeeID'],
                f"{e['FirstName']} {e['LastName']}"
            )
            for e in (emp_result.data or [])
            if e['EmployeeID'] != exclude_employee_id
        ]
    except Exception:
        pass

    return role_options, supervisor_options


@bp.route('/')
@login_required
def index():
    search_query = request.args.get('q', '').strip()
    page = request.args.get('page', 1, type=int)

    try:
        emp_result = (
            supabase.table('Employee')
            .select('*')
            .order('LastName')
            .execute()
        )
        all_records = emp_result.data or []
    except Exception as e:
        flash_error(f'Could not load employees: {str(e)}')
        all_records = []

    # Build lookup dicts for Role and Supervisor display
    try:
        role_result = (
            supabase.table('Role')
            .select('Role_ID, Role_Name')
            .execute()
        )
        role_lookup = {
            r['Role_ID']: r['Role_Name']
            for r in (role_result.data or [])
        }
    except Exception:
        role_lookup = {}

    emp_lookup = {
        e['EmployeeID']: f"{e['FirstName']} {e['LastName']}"
        for e in all_records
    }

    # Enrich each record with resolved display values
    for emp in all_records:
        emp['_role_name'] = role_lookup.get(
            emp.get('Role_Role_ID'), '—'
        )
        emp['_supervisor_name'] = emp_lookup.get(
            emp.get('SupervisorID'), '—'
        )

    # Portal and leave badges (Task 50): one batched leave query, never per row
    on_leave = _employees_on_leave(_mauritius_today()) if all_records else set()
    for emp in all_records:
        emp['_has_login'] = bool(emp.get('AuthUserID'))
        emp['_on_leave'] = emp.get('EmployeeID') in on_leave

    # Search across enriched fields
    if search_query:
        q = search_query.lower()
        all_records = [
            r for r in all_records
            if q in norm(r.get('FirstName'))
            or q in norm(r.get('LastName'))
            or q in norm(f"{r.get('FirstName') or ''} {r.get('LastName') or ''}")
            or q in norm(r.get('Phone'))
            or q in norm(r.get('_role_name'))
            or q in norm(r.get('Email'))
        ]

    pagination = paginate(all_records, page, per_page=10)

    return render_template(
        'modules/employee/list.html',
        pagination=pagination,
        search_query=search_query
    )


@bp.route('/create', methods=['GET', 'POST'])
@login_required
def create():
    form_data = {}
    errors = {}
    role_options, supervisor_options = _get_form_options()

    if request.method == 'POST':
        form_data = request.form.to_dict()

        first_name       = form_data.get('FirstName', '').strip()
        last_name        = form_data.get('LastName', '').strip()
        phone            = form_data.get('Phone', '').strip()
        role_id_raw      = form_data.get('Role_Role_ID', '').strip()
        supervisor_id_raw = form_data.get('SupervisorID', '').strip()

        missing = required_fields(
            form_data, ['FirstName', 'LastName', 'Phone', 'Role_Role_ID']
        )

        if 'FirstName' in missing:
            errors['FirstName'] = 'First name is required.'
        elif len(first_name) > 50:
            errors['FirstName'] = 'First name must not exceed 50 characters.'

        if 'LastName' in missing:
            errors['LastName'] = 'Last name is required.'
        elif len(last_name) > 50:
            errors['LastName'] = 'Last name must not exceed 50 characters.'

        if 'Phone' in missing:
            errors['Phone'] = 'Phone number is required.'
        elif len(phone) > 20:
            errors['Phone'] = 'Phone number must not exceed 20 characters.'

        role_id = None
        if 'Role_Role_ID' in missing:
            errors['Role_Role_ID'] = 'Role is required.'
        else:
            try:
                role_id = int(role_id_raw)
            except ValueError:
                errors['Role_Role_ID'] = 'Please select a valid role.'

        supervisor_id = None
        if supervisor_id_raw:
            try:
                supervisor_id = int(supervisor_id_raw)
            except ValueError:
                errors['SupervisorID'] = 'Invalid supervisor selection.'

        email_value, email_error = _validate_email(form_data.get('Email'))
        if email_error:
            errors['Email'] = email_error

        if not errors:
            try:
                supabase.table('Employee').insert({
                    'FirstName':    first_name,
                    'LastName':     last_name,
                    'Phone':        phone,
                    'Role_Role_ID': role_id,
                    'SupervisorID': supervisor_id,
                    'Email':        email_value,
                }).execute()
                flash_success(
                    f'Employee "{first_name} {last_name}" was added successfully.'
                )
                return redirect(url_for('employee.index'))
            except Exception as e:
                if _is_duplicate_email_error(e):
                    errors['Email'] = EMAIL_DUPLICATE_MSG
                else:
                    flash_error(f'Could not add employee: {str(e)}')

    return render_template(
        'modules/employee/form.html',
        form_data=form_data,
        errors=errors,
        is_edit=False,
        role_options=role_options,
        supervisor_options=supervisor_options
    )


@bp.route('/edit/<int:employee_id>', methods=['GET', 'POST'])
@login_required
def edit(employee_id):
    try:
        result = (
            supabase.table('Employee')
            .select('*')
            .eq('EmployeeID', employee_id)
            .single()
            .execute()
        )
        record = result.data
    except Exception:
        flash_error(f'Employee ID {employee_id} was not found.')
        return redirect(url_for('employee.index'))

    errors = {}
    form_data = record.copy()

    # Exclude the current employee from their own Supervisor dropdown
    role_options, supervisor_options = _get_form_options(
        exclude_employee_id=employee_id
    )

    if request.method == 'POST':
        form_data = request.form.to_dict()

        first_name        = form_data.get('FirstName', '').strip()
        last_name         = form_data.get('LastName', '').strip()
        phone             = form_data.get('Phone', '').strip()
        role_id_raw       = form_data.get('Role_Role_ID', '').strip()
        supervisor_id_raw = form_data.get('SupervisorID', '').strip()

        missing = required_fields(
            form_data, ['FirstName', 'LastName', 'Phone', 'Role_Role_ID']
        )

        if 'FirstName' in missing:
            errors['FirstName'] = 'First name is required.'
        elif len(first_name) > 50:
            errors['FirstName'] = 'First name must not exceed 50 characters.'

        if 'LastName' in missing:
            errors['LastName'] = 'Last name is required.'
        elif len(last_name) > 50:
            errors['LastName'] = 'Last name must not exceed 50 characters.'

        if 'Phone' in missing:
            errors['Phone'] = 'Phone number is required.'
        elif len(phone) > 20:
            errors['Phone'] = 'Phone number must not exceed 20 characters.'

        role_id = None
        if 'Role_Role_ID' in missing:
            errors['Role_Role_ID'] = 'Role is required.'
        else:
            try:
                role_id = int(role_id_raw)
            except ValueError:
                errors['Role_Role_ID'] = 'Please select a valid role.'

        supervisor_id = None
        if supervisor_id_raw:
            try:
                supervisor_id = int(supervisor_id_raw)
            except ValueError:
                errors['SupervisorID'] = 'Invalid supervisor selection.'

        email_value, email_error = _validate_email(form_data.get('Email'))
        if email_error:
            errors['Email'] = email_error

        if not errors:
            try:
                supabase.table('Employee').update({
                    'FirstName':    first_name,
                    'LastName':     last_name,
                    'Phone':        phone,
                    'Role_Role_ID': role_id,
                    'SupervisorID': supervisor_id,
                    'Email':        email_value,
                }).eq('EmployeeID', employee_id).execute()
                flash_success(
                    f'Employee "{first_name} {last_name}" was updated successfully.'
                )
                return redirect(url_for('employee.index'))
            except Exception as e:
                if _is_duplicate_email_error(e):
                    errors['Email'] = EMAIL_DUPLICATE_MSG
                else:
                    flash_error(f'Could not update employee: {str(e)}')

    auth_user_id = record.get('AuthUserID')
    return render_template(
        'modules/employee/form.html',
        form_data=form_data,
        errors=errors,
        is_edit=True,
        record=record,
        role_options=role_options,
        supervisor_options=supervisor_options,
        has_login=bool(auth_user_id),
        login_shared=_login_is_shared(auth_user_id, employee_id) if auth_user_id else False,
        shared_login_msg=SHARED_LOGIN_MSG,
        portal_login_url=request.url_root.rstrip('/') + PORTAL_LOGIN_PATH,
    )


@bp.route('/delete/<int:employee_id>', methods=['POST'])
@login_required
def delete(employee_id):
    auth_user_id = None
    try:
        result = (
            supabase.table('Employee')
            .select('FirstName, LastName, AuthUserID')
            .eq('EmployeeID', employee_id)
            .single()
            .execute()
        )
        data = result.data
        full_name = f"{data.get('FirstName', '')} {data.get('LastName', '')}".strip()
        if not full_name:
            full_name = f'ID {employee_id}'
        auth_user_id = data.get('AuthUserID')
    except Exception:
        full_name = f'ID {employee_id}'

    # Decided before the row is deleted (Task 50): a shared login belongs to another
    # account too and must survive.
    login_shared = _login_is_shared(auth_user_id, employee_id) if auth_user_id else False

    try:
        deleted = supabase.table('Employee').delete().eq('EmployeeID', employee_id).execute()
        flash_success(f'Employee "{full_name}" was deleted successfully.')
        if auth_user_id and deleted.data:
            if login_shared:
                flash_info(SHARED_LOGIN_KEPT_MSG)
            else:
                # Portal-only login: the employee row is gone, so it has nothing left to open
                _delete_portal_user(auth_user_id, full_name)
    except Exception as e:
        error_msg = str(e)
        if 'foreign key' in error_msg.lower() or 'violates' in error_msg.lower():
            if _is_supervisor(employee_id, error_msg):
                flash_error(
                    f'Cannot delete "{full_name}" because they are listed as a '
                    f'supervisor for one or more other employees. '
                    f'Reassign those employees to a different supervisor first.'
                )
            else:
                flash_error(
                    f'Cannot delete "{full_name}" because they have leave, attendance, '
                    f'appointment or sale records. These records must be kept.'
                )
        else:
            flash_error(f'Could not delete employee: {error_msg}')

    return redirect(url_for('employee.index'))


def _is_supervisor(employee_id, error_msg):
    """
    True when the delete was blocked because other employees report to this one.
    Checked with a lookup; when the lookup fails the error text decides.
    """
    try:
        rows = (
            supabase.table('Employee')
            .select('EmployeeID')
            .eq('SupervisorID', employee_id)
            .limit(1)
            .execute()
        ).data or []
        return bool(rows)
    except Exception:
        return 'supervisor' in error_msg.lower()


# =============================================================================
# EMPLOYEE PORTAL LOGIN (Task 50)
# The admin creates the employee's Supabase Auth user and links it through
# Employee.AuthUserID. The service-role client is used only for the three auth
# admin calls below (create, reset password, delete) and the read-only
# shared-login lookups, imported lazily, and a reset or delete happens only
# after the shared-login check.
# =============================================================================

def _get_service_client():
    """
    Lazily import the service-role client so it is only loaded by these routes.
    Returns (client, None) or (None, error_message).
    """
    try:
        from app.supabase_admin_client import supabase_admin
        return supabase_admin, None
    except Exception:
        return None, (
            'Portal logins are not configured on this server. '
            'Add SUPABASE_SERVICE_KEY to the .env file and restart the app.'
        )


def _auth_error_reason(error):
    """Short, safe reason text from a Supabase Auth API error (never a stack trace)."""
    message = getattr(error, 'message', None)
    if getattr(error, 'status', None) and message:
        return message
    return 'the authentication service did not respond as expected'


def _is_email_taken_error(error):
    code = str(getattr(error, 'code', '') or '').lower()
    message = str(getattr(error, 'message', '') or error).lower()
    return code in ('email_exists', 'user_already_exists') or 'already' in message


def _flash_temporary_password(intro, password):
    """
    Show the temporary password once. It is never stored or logged; the
    data-sp-keep-open marker stops this alert from auto-dismissing.
    """
    flash_success(Markup(
        '{intro} Give this temporary password to the employee now, it will not be '
        'shown again: <code class="sp-temp-password" data-sp-keep-open>{pw}</code>'
    ).format(intro=intro, pw=password))


def _login_is_shared(auth_user_id, employee_id):
    """
    True when this login is not portal-only: the same AuthUserID is also used by a
    Customer, a Supplier, any Supplier_Application, another Employee or Staff_User.

    The lookups use the service-role client, like the customer login_is_protected
    helper (Task 52): Staff_User has no read policy for staff sessions, so the staff
    session cannot see it. No client or any lookup failure counts as shared, so a reset
    or deletion is never risked on another account.
    """
    if not auth_user_id:
        return False
    admin_client, config_error = _get_service_client()
    if config_error or admin_client is None:
        return True
    checks = (
        ('Customer', 'CustomerID'),
        ('Supplier', 'SupplierID'),
        ('Supplier_Application', 'ApplicationID'),
        ('Staff_User', 'AuthUserID'),
    )
    try:
        for table, column in checks:
            rows = (
                admin_client.table(table)
                .select(column)
                .eq('AuthUserID', auth_user_id)
                .limit(1)
                .execute()
            ).data or []
            if rows:
                return True
        others = (
            admin_client.table('Employee')
            .select('EmployeeID')
            .eq('AuthUserID', auth_user_id)
            .neq('EmployeeID', employee_id)
            .limit(1)
            .execute()
        ).data or []
    except Exception:
        return True
    return bool(others)


def _delete_portal_user(auth_user_id, full_name):
    """Remove the Auth user of a deleted employee. Failure only produces a warning."""
    admin_client, config_error = _get_service_client()
    if not config_error:
        try:
            admin_client.auth.admin.delete_user(auth_user_id)
            return
        except Exception:
            pass
    flash_warning(
        f'Employee "{full_name}" was deleted, but their portal login could not be '
        f'removed. Delete that user from Supabase Authentication manually.'
    )


def _get_employee_for_login(employee_id):
    """(record, None) or (None, redirect) for the portal login routes."""
    try:
        record = (
            supabase.table('Employee')
            .select('EmployeeID, FirstName, LastName, Email, AuthUserID')
            .eq('EmployeeID', employee_id)
            .single()
            .execute()
        ).data
    except Exception:
        record = None
    if not record:
        flash_error(f'Employee ID {employee_id} was not found.')
        return None, redirect(url_for('employee.index'))
    return record, None


def _full_name(record):
    return f"{record.get('FirstName') or ''} {record.get('LastName') or ''}".strip()


@bp.route('/<int:employee_id>/create-login', methods=['POST'])
@login_required
def create_login(employee_id):
    record, redir = _get_employee_for_login(employee_id)
    if redir:
        return redir
    back = redirect(url_for('employee.edit', employee_id=employee_id))

    if record.get('AuthUserID'):
        flash_error(f'Employee "{_full_name(record)}" already has a portal login.')
        return back

    email_value = (record.get('Email') or '').strip().lower()
    if not email_value:
        flash_error(NO_EMAIL_FOR_LOGIN_MSG)
        return back

    admin_client, config_error = _get_service_client()
    if config_error:
        flash_error(config_error)
        return back

    temp_password = secrets.token_urlsafe(10)
    try:
        created = admin_client.auth.admin.create_user({
            'email':         email_value,
            'password':      temp_password,
            'email_confirm': True,
        })
        new_user_id = created.user.id
    except Exception as e:
        if _is_email_taken_error(e):
            flash_error(
                'This email address is already registered for another login. '
                'Use a different email for this employee, save it, and try again.'
            )
        else:
            flash_error(f'Could not create the portal login: {_auth_error_reason(e)}.')
        return back

    # Link only while the employee still has no login (two admins at the same time)
    linked = False
    try:
        result = (
            supabase.table('Employee')
            .update({'AuthUserID': new_user_id})
            .eq('EmployeeID', employee_id)
            .is_('AuthUserID', 'null')
            .execute()
        )
        linked = bool(result.data)
    except Exception:
        linked = False

    if linked:
        _flash_temporary_password(f'Portal login created for {email_value}.', temp_password)
        return back

    # Never leave an Auth user that no employee points to
    try:
        admin_client.auth.admin.delete_user(new_user_id)
    except Exception:
        pass
    flash_error(
        'The login could not be linked to this employee, so it was removed again. '
        'Reload the employee and try again.'
    )
    return back


@bp.route('/<int:employee_id>/reset-password', methods=['POST'])
@login_required
def reset_portal_password(employee_id):
    record, redir = _get_employee_for_login(employee_id)
    if redir:
        return redir
    back = redirect(url_for('employee.edit', employee_id=employee_id))

    auth_user_id = record.get('AuthUserID')
    if not auth_user_id:
        flash_error('This employee does not have a portal login yet.')
        return back

    # Never change the password of a shared login (the button is hidden too, but a
    # forged POST must be refused here).
    if _login_is_shared(auth_user_id, employee_id):
        flash_error(SHARED_LOGIN_MSG)
        return back

    admin_client, config_error = _get_service_client()
    if config_error:
        flash_error(config_error)
        return back

    temp_password = secrets.token_urlsafe(10)
    try:
        admin_client.auth.admin.update_user_by_id(auth_user_id, {'password': temp_password})
    except Exception as e:
        flash_error(f'Could not reset the portal password: {_auth_error_reason(e)}.')
        return back

    _flash_temporary_password(f'Portal password reset for "{_full_name(record)}".', temp_password)
    return back
