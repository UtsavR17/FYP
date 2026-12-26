"""
Employee Portal routes (Task 50).

Rules that hold for every route here:
  - Every page requires an employee session (@employee_login_required).
  - Every query runs through get_employee_client() (a per-request client
    authenticated as the employee) against the my_* views and the portal
    functions. The shared admin client and the service-role key are never used.
  - Every state change is a POST. Only record ids come from the browser, and
    the database functions check them again.
  - Any failure shows a friendly message, never an error page.
"""
from datetime import timedelta

from flask import g, redirect, render_template, request, session, url_for

from app.modules.employee_portal import bp
from app.modules.employee_portal import job_parts as jp
from app.modules.employee_portal import services as svc
from app.modules.employee_portal.decorators import (
    NOT_LINKED_MSG,
    clear_employee_session,
    delivery_required,
    employee_login_required,
    get_employee_client,
    is_delivery_staff,
    is_mechanic,
    is_sales_staff,
    load_profile,
    mechanic_required,
    new_anon_client,
    sign_out_quietly,
)
from app.utils.flash_messages import flash_error, flash_info, flash_success, flash_warning


LOAD_ERROR = 'Some of your information could not be loaded. Please refresh the page.'
ACTION_ERROR = 'Something went wrong. Please try again.'
LEAVE_SUCCESS = 'Your leave application was recorded. Approval is not required at this stage.'


@bp.context_processor
def portal_helpers():
    """Display helpers for the portal templates only."""
    return {
        'ep_money': svc.format_money,
        'ep_hours': svc.format_hours,
        'ep_is_mechanic': is_mechanic(),
        'ep_is_delivery': is_delivery_staff(),
        'ep_is_sales': is_sales_staff(),
    }


def _profile():
    return g.get('employee_profile') or {}


# =============================================================================
# AUTHENTICATION
# =============================================================================

@bp.route('/login', methods=['GET', 'POST'])
def login():
    """
    Employee sign in. Uses a throwaway client (never the shared admin client),
    then confirms the Auth user is linked to an Employee row (my_employee_profile)
    before creating the employee session.
    """
    if session.get('employee_access_token'):
        return redirect(url_for('employee_portal.dashboard'))

    error = None
    email = ''

    if request.method == 'POST':
        email = request.form.get('email', '').strip()
        password = request.form.get('password', '')

        if not email or not password:
            error = 'Email and password are required.'
        else:
            client = new_anon_client()
            auth_response = None
            try:
                auth_response = client.auth.sign_in_with_password({
                    'email':    email,
                    'password': password,
                })
            except Exception:
                error = 'Invalid email or password. Please try again.'

            if auth_response is not None:
                profile, lookup_failed = None, False
                try:
                    client.postgrest.auth(auth_response.session.access_token)
                    profile = load_profile(client)
                except Exception:
                    lookup_failed = True

                if profile and profile.get('employee_id') is not None:
                    clear_employee_session()
                    session['employee_access_token']  = auth_response.session.access_token
                    session['employee_refresh_token'] = auth_response.session.refresh_token
                    session['employee_id']            = profile['employee_id']
                    session['employee_name']          = svc.employee_name(profile)
                    session['employee_email']         = auth_response.user.email
                    return redirect(url_for('employee_portal.dashboard'))

                sign_out_quietly(client)
                if lookup_failed:
                    flash_error('Your employee account could not be loaded. Please try again.')
                else:
                    flash_error(NOT_LINKED_MSG)

    return render_template('employee_portal/login.html', error=error, email=email)


@bp.route('/logout', methods=['POST'])
def logout():
    """Sign out on an employee client and clear only the employee session keys."""
    access_token = session.get('employee_access_token')
    refresh_token = session.get('employee_refresh_token')
    if access_token and refresh_token:
        try:
            client = new_anon_client()
            client.auth.set_session(access_token, refresh_token)
            client.auth.sign_out({'scope': 'local'})
        except Exception:
            pass
    clear_employee_session()
    flash_info('You have been signed out of the Employee Portal.')
    return redirect(url_for('employee_portal.login'))


# =============================================================================
# DASHBOARD
# =============================================================================

@bp.route('/')
@employee_login_required
def dashboard():
    client = get_employee_client()
    today = svc.mauritius_today()
    this_month = svc.month_start(today)
    failed = False

    open_shift = None
    try:
        open_shift = svc.get_open_shift(client)
    except Exception:
        failed = True

    month_hours, month_pay = 0.0, 0.0
    try:
        for row in svc.get_pay_months(client, this_month):
            if svc.parse_date(row.get('month_start')) == this_month:
                month_hours = svc.as_number(row.get('hours_worked'))
                month_pay = svc.as_number(row.get('estimated_pay'))
    except Exception:
        failed = True

    next_leave = None
    try:
        row = svc.get_next_leave(client, today)
        next_leave = svc.shape_leave(row, today) if row else None
    except Exception:
        failed = True

    jobs_today, jobs_available = None, None
    if is_mechanic():
        try:
            jobs_today = sum(
                1 for j in svc.get_my_jobs(client, today)
                if svc.parse_date(j.get('appointment_date')) == today
                and j.get('status') not in svc.INACTIVE_JOB_STATUSES
            )
            jobs_available = len(svc.get_available_jobs(client))
        except Exception:
            failed = True

    if failed:
        flash_error(LOAD_ERROR)

    return render_template(
        'employee_portal/dashboard.html',
        profile=_profile(),
        open_shift=svc.shape_shift(open_shift) if open_shift else None,
        month_label=svc.month_label(this_month),
        month_hours=month_hours,
        month_pay=month_pay,
        next_leave=next_leave,
        jobs_today=jobs_today,
        jobs_available=jobs_available,
    )


# =============================================================================
# ATTENDANCE (clock in and out)
# =============================================================================

@bp.route('/attendance')
@employee_login_required
def attendance():
    client = get_employee_client()
    shifts = []
    try:
        shifts = [svc.shape_shift(r) for r in svc.get_recent_shifts(client)]
    except Exception:
        flash_error('Your attendance could not be loaded. Please refresh the page.')
    open_shift = next((s for s in shifts if s['_open']), None)
    return render_template('employee_portal/attendance.html', shifts=shifts, open_shift=open_shift)


def _back_to(default_endpoint):
    """Return to the dashboard or attendance page the form was posted from."""
    target = request.form.get('next')
    if target == 'dashboard':
        return redirect(url_for('employee_portal.dashboard'))
    return redirect(url_for(default_endpoint))


@bp.route('/attendance/clock-in', methods=['POST'])
@employee_login_required
def clock_in():
    client = get_employee_client()
    try:
        client.rpc('clock_in').execute()
        time_now = svc.mauritius_now().strftime('%H:%M')
        flash_success(f'You clocked in at {time_now}.')
    except Exception as e:
        code = svc.error_code(e)
        if code in svc.CLOCK_MESSAGES:
            flash_warning(svc.CLOCK_MESSAGES[code])
        else:
            flash_error('Could not clock you in. Please try again.')
    return _back_to('employee_portal.attendance')


@bp.route('/attendance/clock-out', methods=['POST'])
@employee_login_required
def clock_out():
    client = get_employee_client()
    try:
        hours = client.rpc('clock_out').execute().data
        flash_success(f'You clocked out. This shift counts {svc.format_hours(hours)} hours.')
    except Exception as e:
        code = svc.error_code(e)
        if code in svc.CLOCK_MESSAGES:
            flash_warning(svc.CLOCK_MESSAGES[code])
        else:
            flash_error('Could not clock you out. Please try again.')
    return _back_to('employee_portal.attendance')


# =============================================================================
# PAY (gross estimate)
# =============================================================================

@bp.route('/pay')
@employee_login_required
def pay():
    client = get_employee_client()
    this_month = svc.month_start(svc.mauritius_today())
    since = svc.months_back(this_month, svc.PAY_MONTHS - 1)
    rows = []
    try:
        rows = svc.get_pay_months(client, since)
    except Exception:
        flash_error('Your pay summary could not be loaded. Please refresh the page.')
    months, totals = svc.shape_pay(rows, this_month)
    return render_template('employee_portal/pay.html', months=months, totals=totals,
                           profile=_profile())


# =============================================================================
# LEAVE (apply only, no approval step yet)
# =============================================================================

def _render_leave(leaves, form_data=None, errors=None, today=None):
    today = today or svc.mauritius_today()
    return render_template(
        'employee_portal/leave.html',
        leaves=[svc.shape_leave(r, today) for r in leaves],
        form_data=form_data or {},
        errors=errors or {},
        leave_types=svc.LEAVE_TYPES,
        max_reason=svc.MAX_REASON_LENGTH,
        min_start=today.isoformat(),
        min_start_sick=svc.min_leave_start('Sick', today).isoformat(),
    )


@bp.route('/leave')
@employee_login_required
def leave():
    client = get_employee_client()
    leaves = []
    try:
        leaves = svc.get_leaves(client)
    except Exception:
        flash_error('Your leave requests could not be loaded. Please refresh the page.')
    return _render_leave(leaves)


@bp.route('/leave/apply', methods=['POST'])
@employee_login_required
def apply_leave():
    client = get_employee_client()
    today = svc.mauritius_today()
    form_data = {k: request.form.get(k, '') for k in ('leave_type', 'start_date', 'end_date', 'reason')}

    leaves = []
    try:
        leaves = svc.get_leaves(client)
    except Exception:
        leaves = []

    clean, errors = svc.validate_leave(form_data, today, leaves)
    if not errors:
        try:
            client.rpc('apply_for_leave', {
                'p_type':   clean['leave_type'],
                'p_start':  clean['start_date'].isoformat(),
                'p_end':    clean['end_date'].isoformat(),
                'p_reason': clean['reason'] or None,
            }).execute()
            flash_success(LEAVE_SUCCESS)
            return redirect(url_for('employee_portal.leave'))
        except Exception as e:
            field, message = svc.LEAVE_MESSAGES.get(
                svc.error_code(e), ('', 'Your leave application could not be recorded. Please try again.')
            )
            if field:
                errors[field] = message
            else:
                flash_error(message)

    return _render_leave(leaves, form_data, errors, today)


@bp.route('/leave/<int:leave_id>/cancel', methods=['POST'])
@employee_login_required
def cancel_leave(leave_id):
    client = get_employee_client()
    try:
        cancelled = client.rpc('cancel_my_leave', {'p_leave_id': leave_id}).execute().data
    except Exception:
        flash_error('Your leave request could not be cancelled. Please try again.')
        return redirect(url_for('employee_portal.leave'))

    if cancelled is True:
        flash_success('Your leave request was cancelled.')
    else:
        flash_warning('This leave request can no longer be cancelled. Only applied leave '
                      'that has not started yet can be cancelled.')
    return redirect(url_for('employee_portal.leave'))


# =============================================================================
# JOBS (mechanics only)
# =============================================================================

@bp.route('/jobs')
@employee_login_required
@mechanic_required
def jobs():
    client = get_employee_client()
    today = svc.mauritius_today()
    now = svc.mauritius_now()

    upcoming, past, available = [], [], []
    try:
        upcoming, past = svc.split_jobs(
            svc.get_my_jobs(client, today - timedelta(days=svc.PAST_JOB_DAYS)), today, now
        )
    except Exception:
        flash_error('Your jobs could not be loaded. Please refresh the page.')
    try:
        available = [svc.shape_job(r, now) for r in svc.get_available_jobs(client)]
    except Exception:
        flash_error('The available jobs could not be loaded. Please refresh the page.')

    return render_template('employee_portal/jobs.html', upcoming=upcoming, past=past,
                           available=available)


@bp.route('/jobs/<int:appointment_id>/take', methods=['POST'])
@employee_login_required
@mechanic_required
def take_job(appointment_id):
    client = get_employee_client()
    try:
        taken = client.rpc('claim_appointment', {'p_appointment_id': appointment_id}).execute().data
    except Exception as e:
        flash_error(svc.CLAIM_MESSAGES.get(svc.error_code(e), 'The job could not be taken. Please try again.'))
        return redirect(url_for('employee_portal.jobs'))

    if taken is True:
        flash_success('The job is now yours and has been confirmed.')
    else:
        flash_error(svc.CLAIM_MESSAGES['NOT_AVAILABLE'])
    return redirect(url_for('employee_portal.jobs'))


@bp.route('/jobs/<int:appointment_id>/release', methods=['POST'])
@employee_login_required
@mechanic_required
def release_job(appointment_id):
    client = get_employee_client()
    try:
        released = client.rpc('release_appointment', {'p_appointment_id': appointment_id}).execute().data
    except Exception:
        flash_error('The job could not be released. Please try again.')
        return redirect(url_for('employee_portal.jobs'))

    if released is True:
        flash_success('The job was released and is available to other mechanics again.')
    else:
        flash_warning(svc.RELEASE_REFUSED_MSG)
    return redirect(url_for('employee_portal.jobs'))


# =============================================================================
# PARTS USED ON A JOB (mechanics only, their own jobs)
# =============================================================================

def _render_job_parts(client, appointment_id, form=None, errors=None):
    """The parts page of one job, with fresh lists, or a redirect when the job is not the employee's."""
    form, errors = form or {}, errors or {}
    try:
        job = jp.get_job(client, appointment_id)
    except Exception:
        flash_error('The job could not be loaded. Please try again.')
        return redirect(url_for('employee_portal.jobs'))
    if job is None:
        flash_error(jp.JOB_NOT_FOUND_MSG)
        return redirect(url_for('employee_portal.jobs'))

    is_open = job.get('status') in jp.OPEN_STATUSES
    lines, choices, failed = [], [], False
    try:
        lines = jp.get_lines(client, appointment_id)
        choices = jp.get_choices(client, lines) if is_open else []
    except Exception:
        failed = True
        flash_error('The parts could not be loaded. Please refresh the page.')
    if not choices:
        # The form is not shown without parts: say here why the part was refused
        for message in errors.values():
            flash_error(message)
    return render_template('employee_portal/job_parts.html', job=svc.shape_job(job), lines=lines, choices=choices,
                           is_open=is_open, failed=failed, form=form, errors=errors,
                           picked=jp.parse_id((form.get('part') or '').partition(':')[0]),
                           max_quantity=jp.MAX_QUANTITY)


@bp.route('/jobs/<int:appointment_id>/parts')
@employee_login_required
@mechanic_required
def job_parts(appointment_id):
    return _render_job_parts(get_employee_client(), appointment_id)


@bp.route('/jobs/<int:appointment_id>/parts', methods=['POST'])
@employee_login_required
@mechanic_required
def add_job_part(appointment_id):
    client = get_employee_client()
    form = {k: request.form.get(k, '') for k in ('part', 'quantity')}
    params, errors = jp.parse_form(form)
    if errors:
        return _render_job_parts(client, appointment_id, form, errors)

    try:
        quantity = client.rpc('add_my_job_part', {'p_appointment_id': appointment_id, **params}).execute().data
    except Exception as e:
        code = svc.error_code(e)
        if code in jp.LEAVE_ERRORS:
            flash_error(jp.LEAVE_ERRORS[code])
            return redirect(url_for('employee_portal.jobs'))
        if code in jp.FORM_ERRORS:
            field, message = jp.form_error(code, e)
            if field:
                return _render_job_parts(client, appointment_id, form, {field: message})
            flash_error(message)
            return redirect(url_for('employee_portal.job_parts', appointment_id=appointment_id))
        quantity = None

    if jp.parse_id(quantity) is None:
        flash_warning(jp.UNKNOWN_MSG)
    else:
        flash_success(jp.SAVED_MSG.format(quantity=quantity))
    return redirect(url_for('employee_portal.job_parts', appointment_id=appointment_id))


@bp.route('/jobs/<int:appointment_id>/parts/remove', methods=['POST'])
@employee_login_required
@mechanic_required
def remove_job_part(appointment_id):
    client = get_employee_client()
    back = redirect(url_for('employee_portal.job_parts', appointment_id=appointment_id))
    stock_id, shown_quantity = jp.parse_part(request.form.get('part'))
    if stock_id is None:
        flash_error(jp.PART_REQUIRED)
        return back

    try:
        removed = client.rpc('remove_my_job_part', {
            'p_appointment_id': appointment_id, 'p_stock_id': stock_id, 'p_shown_quantity': shown_quantity,
        }).execute().data
    except Exception as e:
        code = svc.error_code(e)
        if code in jp.LEAVE_ERRORS:
            flash_error(jp.LEAVE_ERRORS[code])
            return redirect(url_for('employee_portal.jobs'))
        if code in jp.REMOVE_ERRORS:
            flash_error(jp.REMOVE_ERRORS[code])
            return back
        removed = None

    if jp.parse_id(removed) is None:
        flash_warning(jp.UNKNOWN_MSG)
    else:
        flash_success(jp.REMOVED_MSG)
    return back


# =============================================================================
# DELIVERIES (delivery staff only, Task 66)
# =============================================================================

@bp.route('/deliveries')
@employee_login_required
@delivery_required
def deliveries():
    client = get_employee_client()
    orders, failed = [], False
    try:
        orders = [svc.shape_delivery(r) for r in svc.get_deliveries(client)]
    except Exception:
        failed = True
        flash_error('The deliveries could not be loaded. Please refresh the page.')
    return render_template('employee_portal/deliveries.html', orders=orders, failed=failed)


@bp.route('/deliveries/<int:order_id>/delivered', methods=['POST'])
@employee_login_required
@delivery_required
def mark_delivered(order_id):
    client = get_employee_client()
    try:
        delivered = client.rpc('mark_order_delivered', {'p_order_id': order_id}).execute().data
    except Exception as e:
        message = svc.DELIVERY_MESSAGES.get(svc.error_code(e), svc.DELIVERY_UNKNOWN_MSG)
        flash_warning(message.format(order=order_id))
        return redirect(url_for('employee_portal.deliveries'))

    if delivered is True:
        flash_success(f'Order {order_id} was marked as delivered.')
    else:
        flash_warning(svc.DELIVERY_UNKNOWN_MSG.format(order=order_id))
    return redirect(url_for('employee_portal.deliveries'))


# =============================================================================
# PASSWORD
# =============================================================================

@bp.route('/password', methods=['GET', 'POST'])
@employee_login_required
def password():
    errors = {}
    if request.method == 'POST':
        current = request.form.get('current_password', '')
        new = request.form.get('new_password', '')
        confirm = request.form.get('confirm_password', '')

        if not current:
            errors['current_password'] = 'Current password is required.'
        errors.update(svc.validate_new_password(new, confirm))

        if not errors:
            # Re-authenticate on a throwaway client: the employee session is not touched
            checker = new_anon_client()
            try:
                checker.auth.sign_in_with_password({
                    'email':    session.get('employee_email', ''),
                    'password': current,
                })
            except Exception:
                errors['current_password'] = 'The current password is incorrect.'
            else:
                sign_out_quietly(checker)

        if not errors:
            try:
                get_employee_client().auth.update_user({'password': new})
                flash_success('Your password was changed. Use the new password next time you sign in.')
                return redirect(url_for('employee_portal.password'))
            except Exception as e:
                text = svc.error_text(e).lower()
                if 'different from the old' in text or 'same' in text:
                    errors['new_password'] = 'The new password must be different from the current one.'
                elif 'weak' in text:
                    errors['new_password'] = 'This password is too weak. Please choose a stronger one.'
                else:
                    flash_error('Your password could not be changed. Please try again.')

    return render_template('employee_portal/password.html', errors=errors)
