"""
Attendance (Task 50, Stage B): the shifts clocked in the Employee Portal, a monthly
summary per employee with the estimated gross pay, and closing a forgotten open shift.

Pay rule (same as the portal views): each shift counts at most 12 hours, rounded to
2 decimals per shift, then summed; an open shift counts 0 hours. Estimated pay is
those hours times the role's current hourly rate. Months are Mauritius months
(UTC+4): a shift belongs to the month of its clock-in in Mauritius time.

The only change allowed here is setting ClockOut on an open shift, with a
conditional update. Audit columns are never selected or shown.
"""
import re
from datetime import datetime, timedelta, timezone

from flask import redirect, render_template, request, url_for

from app.auth.decorators import login_required
from app.modules.attendance import bp
from app.supabase_client import supabase
from app.utils.flash_messages import flash_error, flash_success
from app.utils.pagination import paginate

MU_TZ = timezone(timedelta(hours=4))
MAX_PAID_HOURS = 12
MAX_CLOSE_HOURS = 16
PER_PAGE = 20
PAGE_SIZE = 1000          # rows per request when reading past the API row cap
ATTENDANCE_COLUMNS = 'AttendanceID, Employee_EmployeeID, ClockIn, ClockOut'
MONTH_PATTERN = re.compile(r'^(\d{4})-(\d{2})$')
CHANGED_MSG = 'This shift has changed. Refresh and try again.'
PAY_NOTE = "Estimated pay is a gross estimate: clocked hours times the role's hourly rate."


# =============================================================================
# HELPERS
# =============================================================================

def mauritius_now():
    return datetime.now(MU_TZ)


def to_mauritius(value):
    """ISO timestamp (naive means UTC) -> aware Mauritius datetime, or None."""
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace('Z', '+00:00'))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(MU_TZ)


def parse_month(raw_value, now=None):
    """'2026-12' -> (2026, 12). Anything else gives the current Mauritius month."""
    match = MONTH_PATTERN.match((raw_value or '').strip())
    if match:
        year, month = int(match.group(1)), int(match.group(2))
        if 2000 <= year <= 2100 and 1 <= month <= 12:
            return year, month
    now = now or mauritius_now()
    return now.year, now.month


def month_bounds_utc(year, month):
    """[start, end) of a Mauritius month as UTC ISO strings (20:00 UTC the day before)."""
    start = datetime(year, month, 1, tzinfo=MU_TZ)
    end = datetime(year + (month == 12), month % 12 + 1, 1, tzinfo=MU_TZ)
    return (start.astimezone(timezone.utc).isoformat(), end.astimezone(timezone.utc).isoformat())


def shift_hours(clock_in, clock_out):
    """
    (hours, capped) for one shift: at most 12 hours, rounded to 2 decimals.
    An open shift (no clock out) counts 0 hours.
    """
    start, end = to_mauritius(clock_in), to_mauritius(clock_out)
    if not start or not end:
        return 0.0, False
    real = max((end - start).total_seconds() / 3600, 0)
    return round(min(real, MAX_PAID_HOURS), 2), real > MAX_PAID_HOURS


def summarise(shifts, employees, rates):
    """One summary per employee: hours, rate, estimated pay, shifts, open and capped flags."""
    summary = {}
    for s in shifts:
        emp_id = s.get('Employee_EmployeeID')
        item = summary.setdefault(emp_id, {
            'employee_id': emp_id,
            'name': employees.get(emp_id, {}).get('name', 'Unknown employee'),
            'hours': 0.0, 'shifts': 0, 'open': 0, 'capped': 0,
        })
        item['hours'] += s['_hours']
        item['shifts'] += 1
        item['open'] += 1 if s['_open'] else 0
        item['capped'] += 1 if s['_capped'] else 0
    for item in summary.values():
        item['hours'] = round(item['hours'], 2)
        role_id = employees.get(item['employee_id'], {}).get('role_id')
        rate = rates.get(role_id)
        item['rate'] = rate
        item['pay'] = round(item['hours'] * rate, 2) if rate is not None else None
    return sorted(summary.values(), key=lambda i: i['name'].lower())


def _money(value):
    return f'Rs. {value:,.2f}' if value is not None else 'No rate'


def _load_employees():
    """{EmployeeID: {'name', 'role_id'}} from one query."""
    rows = (
        supabase.table('Employee')
        .select('EmployeeID, FirstName, LastName, Role_Role_ID')
        .order('LastName')
        .execute()
    ).data or []
    return {
        r['EmployeeID']: {
            'name': f"{r.get('FirstName') or ''} {r.get('LastName') or ''}".strip(),
            'role_id': r.get('Role_Role_ID'),
        }
        for r in rows
    }


def _load_rates():
    """{Role_ID: HourlyRate} from one query."""
    rows = supabase.table('Role').select('Role_ID, HourlyRate').execute().data or []
    rates = {}
    for r in rows:
        try:
            rates[r['Role_ID']] = float(r.get('HourlyRate'))
        except (TypeError, ValueError):
            rates[r['Role_ID']] = None
    return rates


def _fetch_shifts(start_utc, end_utc, employee_filter):
    rows, start = [], 0
    while True:
        query = (
            supabase.table('Attendance').select(ATTENDANCE_COLUMNS)
            .gte('ClockIn', start_utc).lt('ClockIn', end_utc)
        )
        if employee_filter:
            query = query.eq('Employee_EmployeeID', employee_filter)
        batch = (
            query.order('ClockIn', desc=True)
            .order('AttendanceID', desc=True)
            .range(start, start + PAGE_SIZE - 1)
            .execute()
        ).data or []
        rows.extend(batch)
        if len(batch) < PAGE_SIZE:
            return rows
        start += PAGE_SIZE


def _employee_filter(raw_value, employees):
    raw_value = (raw_value or '').strip()
    value = int(raw_value) if raw_value.isdigit() else None
    return value if value in employees else None


# =============================================================================
# LIST AND SUMMARY
# =============================================================================

@bp.route('/')
@login_required
def index():
    now = mauritius_now()
    year, month = parse_month(request.args.get('month'), now)
    month_value = f'{year:04d}-{month:02d}'
    page = request.args.get('page', 1, type=int)

    employees, rates = {}, {}
    try:
        employees = _load_employees()
    except Exception:
        flash_error('Could not load the employees.')
    try:
        rates = _load_rates()
    except Exception:
        flash_error('Could not load the hourly rates, so pay cannot be estimated.')

    employee_filter = _employee_filter(request.args.get('employee'), employees)

    shifts = []
    try:
        shifts = _fetch_shifts(*month_bounds_utc(year, month), employee_filter)
    except Exception:
        flash_error('Could not load the attendance. Please refresh the page.')

    for s in shifts:
        clock_in, clock_out = to_mauritius(s.get('ClockIn')), to_mauritius(s.get('ClockOut'))
        s['_hours'], s['_capped'] = shift_hours(s.get('ClockIn'), s.get('ClockOut'))
        s['_open'] = s.get('ClockOut') is None
        s['_employee'] = employees.get(s.get('Employee_EmployeeID'), {}).get('name', 'Unknown employee')
        s['_date'] = clock_in.strftime('%d %b %Y') if clock_in else ''
        s['_in'] = clock_in.strftime('%H:%M') if clock_in else ''
        s['_out'] = ''
        if clock_out:
            s['_out'] = clock_out.strftime('%H:%M')
            if clock_in and clock_out.date() != clock_in.date():
                s['_out'] += clock_out.strftime(' (%d %b)')
        # Values for the Close shift modal (datetime-local, Mauritius time)
        if s['_open'] and clock_in:
            latest = min(clock_in + timedelta(hours=MAX_CLOSE_HOURS), now)
            s['_close_min'] = clock_in.strftime('%Y-%m-%dT%H:%M')
            s['_close_max'] = latest.strftime('%Y-%m-%dT%H:%M')
            s['_clock_in_text'] = clock_in.strftime('%d %b %Y %H:%M')

    summaries = summarise(shifts, employees, rates)
    for item in summaries:
        item['_rate'] = _money(item['rate'])
        item['_pay'] = _money(item['pay'])

    pagination = paginate(shifts, page, per_page=PER_PAGE)
    month_label = datetime(year, month, 1).strftime('%B %Y')

    return render_template(
        'modules/attendance/list.html',
        pagination=pagination,
        summaries=summaries,
        month_value=month_value,
        month_label=month_label,
        employee_filter=employee_filter,
        employee_options=sorted(((k, v['name']) for k, v in employees.items()), key=lambda kv: kv[1].lower()),
        page_params={'month': month_value, 'employee': employee_filter},
        pay_note=PAY_NOTE,
        max_paid_hours=MAX_PAID_HOURS,
        max_close_hours=MAX_CLOSE_HOURS,
    )


# =============================================================================
# CLOSE AN OPEN SHIFT
# =============================================================================

def _back_to_list():
    """Return to the list with the (whitelisted) month, employee and page kept."""
    month = request.form.get('month', '')
    params = {'month': month if MONTH_PATTERN.match(month) else None}
    employee = request.form.get('employee', '')
    params['employee'] = int(employee) if employee.isdigit() else None
    page = request.form.get('page', '')
    params['page'] = int(page) if page.isdigit() and int(page) > 1 else None
    return redirect(url_for('attendance.index', **{k: v for k, v in params.items() if v}))


def parse_clock_out(raw_value):
    """'2026-12-11T18:30' (Mauritius time) -> aware datetime, or None."""
    try:
        parsed = datetime.strptime((raw_value or '').strip(), '%Y-%m-%dT%H:%M')
    except ValueError:
        return None
    return parsed.replace(tzinfo=MU_TZ)


def validate_clock_out(clock_in, clock_out, now):
    """Every problem with the chosen clock-out time (empty list when it is valid)."""
    errors = []
    if clock_out <= clock_in:
        errors.append('The clock-out time must be after the clock-in time '
                      f'({clock_in.strftime("%d %b %Y %H:%M")}).')
    if clock_out > now:
        errors.append('The clock-out time cannot be in the future.')
    if clock_out - clock_in > timedelta(hours=MAX_CLOSE_HOURS):
        errors.append(f'The clock-out time must be at most {MAX_CLOSE_HOURS} hours after the clock-in time.')
    return errors


@bp.route('/<int:attendance_id>/close', methods=['POST'])
@login_required
def close_shift(attendance_id):
    raw_value = request.form.get('clock_out', '')
    clock_out = parse_clock_out(raw_value)
    if not raw_value.strip():
        flash_error('Enter the clock-out date and time.')
        return _back_to_list()
    if clock_out is None:
        flash_error('Enter a valid clock-out date and time.')
        return _back_to_list()

    try:
        rows = (
            supabase.table('Attendance').select(ATTENDANCE_COLUMNS)
            .eq('AttendanceID', attendance_id).limit(1).execute()
        ).data or []
    except Exception:
        flash_error('The shift could not be loaded. Please try again.')
        return _back_to_list()
    if not rows:
        flash_error('This shift was not found.')
        return _back_to_list()
    shift = rows[0]
    if shift.get('ClockOut') is not None:
        flash_error(CHANGED_MSG)
        return _back_to_list()

    clock_in = to_mauritius(shift.get('ClockIn'))
    if clock_in is None:
        flash_error('This shift has no valid clock-in time.')
        return _back_to_list()

    errors = validate_clock_out(clock_in, clock_out, mauritius_now())
    if errors:
        flash_error(' '.join(errors))
        return _back_to_list()

    try:
        updated = (
            supabase.table('Attendance')
            .update({'ClockOut': clock_out.isoformat()})
            .eq('AttendanceID', attendance_id)
            .is_('ClockOut', 'null')
            .execute()
        )
    except Exception:
        flash_error('The shift could not be closed. Please try again.')
        return _back_to_list()

    if not updated.data:
        flash_error(CHANGED_MSG)
        return _back_to_list()

    hours, capped = shift_hours(shift.get('ClockIn'), clock_out.isoformat())
    message = f'Shift closed at {clock_out.strftime("%H:%M on %d %b %Y")}. It counts {hours:.2f} hours.'
    if capped:
        message += f' The shift is longer than {MAX_PAID_HOURS} hours, so only {MAX_PAID_HOURS} are counted.'
    flash_success(message)
    return _back_to_list()
