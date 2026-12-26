"""
Employee Portal data helpers (Task 50).

Every helper takes the per-request employee client as its first argument.
The portal reads only the my_* views, available_appointments and
delivery_orders (explicit columns, never select *) and changes data only
through the portal functions (clock_in, clock_out, apply_for_leave,
cancel_my_leave, claim_appointment, release_appointment,
mark_order_delivered). Base tables are never queried.
The sales pages (Task 70) have their own helpers in sales.py, the parts of a job in job_parts.py.
"""
from datetime import date, datetime, timedelta, timezone


MAURITIUS_TZ = timezone(timedelta(hours=4))

# -- Explicit view columns (never select *) ----------------------------------
ATTENDANCE_COLUMNS = 'attendance_id, clock_in, clock_out, is_open, hours, capped'
PAY_COLUMNS = 'month_start, hours_worked, hourly_rate, estimated_pay'
LEAVE_COLUMNS = 'leave_id, leave_type, start_date, end_date, days, reason, status, applied_date'
JOB_COLUMNS = (
    'appointment_id, appointment_date, appointment_time, appointment_type, status, '
    'bike_label, registration_number, customer_name, services'
)
DELIVERY_COLUMNS = (
    'order_id, customer_name, delivery_street, delivery_town, delivery_post_code, '
    'delivery_phone, estimated_date, items'
)

RECENT_SHIFTS = 30
PAY_MONTHS = 6
PAST_JOB_DAYS = 30

# -- Leave rules (same as apply_for_leave in the database) --------------------
LEAVE_TYPES = ('Annual', 'Sick', 'Personal', 'Other')
LEAVE_STATUSES = ('Applied', 'Approved', 'Rejected', 'Cancelled')
ACTIVE_LEAVE_STATUSES = ('Applied', 'Approved')
MAX_LEAVE_DAYS = 60
SICK_BACKDATE_DAYS = 3
MAX_REASON_LENGTH = 255

# -- Jobs ----------------------------------------------------------------------
RELEASE_NOTICE = timedelta(hours=2)
INACTIVE_JOB_STATUSES = ('Cancelled', 'No Show')

# -- Password ------------------------------------------------------------------
PASSWORD_MIN = 8
PASSWORD_MAX = 72

# -- Error codes raised by the portal functions (PostgREST `message`) ----------
ERROR_CODES = (
    'NOT_EMPLOYEE', 'ALREADY_CLOCKED_IN', 'NOT_CLOCKED_IN',
    'INVALID_TYPE', 'INVALID_DATES', 'TOO_LONG', 'DATE_IN_PAST', 'REASON_TOO_LONG', 'OVERLAP',
    'NOT_A_MECHANIC', 'NOT_AVAILABLE', 'ON_LEAVE', 'SLOT_CONFLICT',
    'NOT_DELIVERY_STAFF', 'ORDER_NOT_FOUND', 'NOT_OUT_FOR_DELIVERY', 'ORDER_REFUNDED',
    # Sales pages (Task 70); their messages are in sales.py
    'NOT_SALES_STAFF', 'INVALID_CUSTOMER', 'CUSTOMER_NIC_EXISTS', 'CUSTOMER_PHONE_EXISTS',
    'CUSTOMER_NOT_FOUND', 'BIKE_UNAVAILABLE', 'BIKE_HELD', 'INVALID_PRICE', 'PRICE_CHANGED',
    'INVALID_ITEMS', 'INVALID_QUANTITY', 'DUPLICATE_ITEM', 'ITEM_NOT_FOUND', 'INSUFFICIENT_STOCK',
    'DUPLICATE_SALE', 'SALE_NOT_FOUND', 'INVALID_METHOD', 'INVALID_PAYMENT_TYPE', 'INVALID_AMOUNT',
    'ALREADY_PAID', 'BALANCE_CHANGED', 'FULL_PAYMENT_AMOUNT', 'DEPOSIT_NOT_FIRST', 'DEPOSIT_TOO_HIGH',
    'DEPOSIT_REQUIRED', 'EXCEEDS_BALANCE',
    # Parts used on a job; their messages are in job_parts.py
    'JOB_NOT_FOUND', 'JOB_CLOSED', 'PART_NOT_FOUND', 'PARTS_CHANGED', 'BILL_BELOW_PAID',
)

NOT_LINKED_MSG = 'This login is not linked to an employee account.'

CLOCK_MESSAGES = {
    'ALREADY_CLOCKED_IN': 'You are already clocked in.',
    'NOT_CLOCKED_IN': 'You are not clocked in.',
    'NOT_EMPLOYEE': NOT_LINKED_MSG,
}

LEAVE_MESSAGES = {
    'NOT_EMPLOYEE':    ('', NOT_LINKED_MSG),
    'INVALID_TYPE':    ('leave_type', 'Please choose a valid leave type.'),
    'INVALID_DATES':   ('end_date', 'The end date must be on or after the start date.'),
    'TOO_LONG':        ('end_date', f'A leave request can cover at most {MAX_LEAVE_DAYS} days.'),
    'DATE_IN_PAST':    ('start_date', 'The start date cannot be in the past. '
                                      f'Sick leave may start up to {SICK_BACKDATE_DAYS} days ago.'),
    'REASON_TOO_LONG': ('reason', f'The reason must be {MAX_REASON_LENGTH} characters or fewer.'),
    'OVERLAP':         ('start_date', 'You already have leave applied for or approved on some of these dates.'),
}

CLAIM_MESSAGES = {
    'NOT_EMPLOYEE':   NOT_LINKED_MSG,
    'NOT_A_MECHANIC': 'Only staff who take appointments can take jobs.',
    'NOT_AVAILABLE':  'Someone else took this job or it is no longer available.',
    'ON_LEAVE':       'You have applied for leave on that day.',
    'SLOT_CONFLICT':  'You already have a job at that time.',
}
RELEASE_REFUSED_MSG = 'This job can no longer be released online. Please contact your manager.'

# Errors of mark_order_delivered (Task 66); {order} is the order number
DELIVERY_MESSAGES = {
    'NOT_EMPLOYEE':         NOT_LINKED_MSG,
    'NOT_DELIVERY_STAFF':   'Only delivery staff can mark orders as delivered.',
    'ORDER_NOT_FOUND':      'Order {order} was not found.',
    'NOT_OUT_FOR_DELIVERY': 'Order {order} was already marked as delivered or its status has changed. '
                            'Nothing was changed.',
    'ORDER_REFUNDED':       'Order {order} was fully refunded. Do not hand over the goods: '
                            'bring them back to the shop.',
}
# No clear answer from the database: the change may or may not have been saved
DELIVERY_UNKNOWN_MSG = ('Order {order} could not be confirmed as delivered. '
                        'If it is still in the list, please try again.')


# =============================================================================
# TIME AND FORMATTING
# =============================================================================

def mauritius_now():
    return datetime.now(MAURITIUS_TZ)


def mauritius_today():
    """Today's date in Mauritius time (UTC+4)."""
    return mauritius_now().date()


def to_mauritius(value):
    """ISO timestamp (any offset; naive means UTC) -> aware Mauritius datetime, or None."""
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace('Z', '+00:00'))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(MAURITIUS_TZ)


def parse_date(raw_value):
    """'2026-12-11' -> date; anything else -> None."""
    try:
        return datetime.strptime(str(raw_value or '').strip()[:10], '%Y-%m-%d').date()
    except ValueError:
        return None


def format_date(value):
    """date or ISO text -> '11 Dec 2026'; '' when missing."""
    if isinstance(value, datetime):
        value = value.date()
    if not isinstance(value, date):
        value = parse_date(value)
    return value.strftime('%d %b %Y') if value else ''


def format_time(raw_value):
    """'09:30:00' -> '09:30'; '' when missing."""
    text = str(raw_value or '')
    return text[:5] if len(text) >= 5 else text


def format_money(value):
    """1234.5 -> 'Rs. 1,234.50'."""
    try:
        amount = float(value or 0)
    except (TypeError, ValueError):
        amount = 0.0
    return f'Rs. {amount:,.2f}'


def format_hours(value):
    """7.5 -> '7.50'."""
    try:
        return f'{float(value or 0):,.2f}'
    except (TypeError, ValueError):
        return '0.00'


def as_number(value):
    try:
        return float(value or 0)
    except (TypeError, ValueError):
        return 0.0


def month_start(day):
    return day.replace(day=1)


def months_back(first_of_month, count):
    """First day of the month `count` months before `first_of_month`."""
    year, month = first_of_month.year, first_of_month.month - count
    while month < 1:
        month += 12
        year -= 1
    return date(year, month, 1)


def month_label(value):
    value = parse_date(value)
    return value.strftime('%B %Y') if value else ''


# =============================================================================
# ERRORS
# =============================================================================

def error_text(error):
    """Plain message text from a Supabase / PostgREST exception."""
    return str(getattr(error, 'message', None) or error)


def error_code(error):
    """The portal function error code inside the exception (e.g. 'OVERLAP'), or None."""
    text = error_text(error).upper()
    # Longest first, so NOT_CLOCKED_IN is never read as a shorter code
    for code in sorted(ERROR_CODES, key=len, reverse=True):
        if code in text:
            return code
    return None


# =============================================================================
# READS (views only)
# =============================================================================

def get_open_shift(client):
    rows = (
        client.table('my_attendance').select(ATTENDANCE_COLUMNS)
        .eq('is_open', True).order('clock_in', desc=True).limit(1).execute()
    ).data or []
    return rows[0] if rows else None


def get_recent_shifts(client, limit=RECENT_SHIFTS):
    return (
        client.table('my_attendance').select(ATTENDANCE_COLUMNS)
        .order('clock_in', desc=True).limit(limit).execute()
    ).data or []


def get_pay_months(client, since):
    return (
        client.table('my_pay_summary').select(PAY_COLUMNS)
        .gte('month_start', since.isoformat()).order('month_start', desc=True).execute()
    ).data or []


def get_leaves(client):
    return (
        client.table('my_leave_requests').select(LEAVE_COLUMNS)
        .order('start_date', desc=True).execute()
    ).data or []


def get_next_leave(client, today):
    rows = (
        client.table('my_leave_requests').select(LEAVE_COLUMNS)
        .in_('status', list(ACTIVE_LEAVE_STATUSES)).gte('end_date', today.isoformat())
        .order('start_date').limit(1).execute()
    ).data or []
    return rows[0] if rows else None


def get_my_jobs(client, since):
    return (
        client.table('my_jobs').select(JOB_COLUMNS)
        .gte('appointment_date', since.isoformat())
        .order('appointment_date').order('appointment_time').execute()
    ).data or []


def get_available_jobs(client):
    return (
        client.table('available_appointments').select(JOB_COLUMNS)
        .order('appointment_date').order('appointment_time').execute()
    ).data or []


def get_deliveries(client):
    """Every order out for delivery, oldest order first (empty for other roles)."""
    return (
        client.table('delivery_orders').select(DELIVERY_COLUMNS)
        .order('order_id').execute()
    ).data or []


# =============================================================================
# SHAPING
# =============================================================================

def shape_shift(row):
    """Add display fields to a my_attendance row (Mauritius time)."""
    clock_in = to_mauritius(row.get('clock_in'))
    clock_out = to_mauritius(row.get('clock_out'))
    is_open = row.get('is_open') is True or clock_out is None
    out_text = ''
    if clock_out:
        out_text = clock_out.strftime('%H:%M')
        if clock_in and clock_out.date() != clock_in.date():
            out_text += clock_out.strftime(' (%d %b)')
    return dict(
        row,
        _date=format_date(clock_in) if clock_in else '',
        _in=clock_in.strftime('%H:%M') if clock_in else '',
        _out=out_text,
        _open=is_open,
        _capped=row.get('capped') is True,
        _hours=format_hours(0 if is_open else row.get('hours')),
    )


def shape_pay(rows, current_month):
    """Pay rows with labels, and the totals for the displayed months."""
    shaped = []
    for row in rows:
        start = parse_date(row.get('month_start'))
        shaped.append(dict(
            row,
            _label=month_label(row.get('month_start')),
            _current=start == current_month,
            _hours=format_hours(row.get('hours_worked')),
            _rate=format_money(row.get('hourly_rate')),
            _pay=format_money(row.get('estimated_pay')),
        ))
    totals = {
        'hours': format_hours(sum(as_number(r.get('hours_worked')) for r in rows)),
        'pay': format_money(round(sum(as_number(r.get('estimated_pay')) for r in rows), 2)),
    }
    return shaped, totals


def can_cancel_leave(row, today):
    start = parse_date(row.get('start_date'))
    return row.get('status') == 'Applied' and start is not None and start > today


def shape_leave(row, today):
    return dict(
        row,
        _type=row.get('leave_type') or '',
        _start=format_date(row.get('start_date')),
        _end=format_date(row.get('end_date')),
        # applied_date is a timestamptz (UTC): show its Mauritius date
        _applied=format_date(to_mauritius(row.get('applied_date')) or row.get('applied_date')),
        _status_class=(row.get('status') or '').lower(),
        _can_cancel=can_cancel_leave(row, today),
    )


def job_start(row):
    """Appointment start as an aware Mauritius datetime, or None."""
    day = parse_date(row.get('appointment_date'))
    if not day:
        return None
    text = format_time(row.get('appointment_time')) or '00:00'
    try:
        hours, minutes = (int(p) for p in text.split(':')[:2])
    except ValueError:
        hours, minutes = 0, 0
    return datetime(day.year, day.month, day.day, hours, minutes, tzinfo=MAURITIUS_TZ)


def can_release(row, now):
    start = job_start(row)
    return row.get('status') == 'Confirmed' and start is not None and start - now >= RELEASE_NOTICE


def shape_job(row, now=None):
    now = now or mauritius_now()
    status = row.get('status') or ''
    return dict(
        row,
        _date=format_date(row.get('appointment_date')),
        _time=format_time(row.get('appointment_time')),
        _status_class=status.lower().replace(' ', '-'),
        _type_class=(row.get('appointment_type') or 'other').lower(),
        _can_release=can_release(row, now),
        _has_parts_page=status in ('Confirmed', 'In Progress', 'Completed'),
    )


def split_jobs(rows, today, now=None):
    """Upcoming jobs (today onwards, soonest first), then the last 30 days (newest first)."""
    shaped = [shape_job(r, now) for r in rows]
    upcoming = [j for j in shaped if (parse_date(j.get('appointment_date')) or today) >= today]
    past = [j for j in shaped if (parse_date(j.get('appointment_date')) or today) < today]
    past.sort(key=lambda j: (str(j.get('appointment_date')), str(j.get('appointment_time'))), reverse=True)
    return upcoming, past


def shape_delivery(row):
    """Address on one line, a dialable phone link and the expected date."""
    phone = (row.get('delivery_phone') or '').strip()
    parts = (row.get('delivery_street'), row.get('delivery_town'), row.get('delivery_post_code'))
    return dict(
        row,
        _customer=row.get('customer_name') or 'Name not available',
        _address=', '.join(p.strip() for p in parts if p and p.strip()),
        _phone=phone,
        _tel=''.join(c for c in phone if c.isdigit() or c == '+'),
        _expected=format_date(row.get('estimated_date')),
    )


def employee_name(profile):
    return f"{profile.get('first_name') or ''} {profile.get('last_name') or ''}".strip()


# =============================================================================
# VALIDATION
# =============================================================================

def min_leave_start(leave_type, today):
    """Earliest allowed start date for a leave type."""
    if leave_type == 'Sick':
        return today - timedelta(days=SICK_BACKDATE_DAYS)
    return today


def overlaps(start, end, leaves):
    """True when [start, end] overlaps any of the employee's Applied or Approved leave."""
    for row in leaves or []:
        if row.get('status') not in ACTIVE_LEAVE_STATUSES:
            continue
        other_start = parse_date(row.get('start_date'))
        other_end = parse_date(row.get('end_date'))
        if other_start and other_end and start <= other_end and other_start <= end:
            return True
    return False


def validate_leave(form, today, existing_leaves):
    """
    Server-side check of a leave application (same rules as apply_for_leave).
    Returns (clean_values, errors); errors maps a field name to its message.
    """
    errors = {}
    leave_type = (form.get('leave_type') or '').strip()
    start = parse_date(form.get('start_date'))
    end = parse_date(form.get('end_date'))
    reason = (form.get('reason') or '').strip()

    if not leave_type:
        errors['leave_type'] = 'Leave type is required.'
    elif leave_type not in LEAVE_TYPES:
        errors['leave_type'] = 'Please choose a valid leave type.'

    if not (form.get('start_date') or '').strip():
        errors['start_date'] = 'Start date is required.'
    elif not start:
        errors['start_date'] = 'Please enter a valid start date.'

    if not (form.get('end_date') or '').strip():
        errors['end_date'] = 'End date is required.'
    elif not end:
        errors['end_date'] = 'Please enter a valid end date.'

    if start and 'leave_type' not in errors and start < min_leave_start(leave_type, today):
        if leave_type == 'Sick':
            errors['start_date'] = f'Sick leave can start at most {SICK_BACKDATE_DAYS} days ago.'
        else:
            errors['start_date'] = 'The start date cannot be in the past.'

    if start and end:
        if end < start:
            errors['end_date'] = 'The end date must be on or after the start date.'
        elif (end - start).days + 1 > MAX_LEAVE_DAYS:
            errors['end_date'] = f'A leave request can cover at most {MAX_LEAVE_DAYS} days.'

    if len(reason) > MAX_REASON_LENGTH:
        errors['reason'] = f'The reason must be {MAX_REASON_LENGTH} characters or fewer.'

    if not errors and overlaps(start, end, existing_leaves):
        errors['start_date'] = 'You already have leave applied for or approved on some of these dates.'

    clean = {'leave_type': leave_type, 'start_date': start, 'end_date': end, 'reason': reason}
    return clean, errors


def validate_new_password(password, confirm):
    """Errors for the new password fields (8 to 72 characters, a letter and a number)."""
    errors = {}
    if not password:
        errors['new_password'] = 'New password is required.'
    elif len(password) < PASSWORD_MIN or len(password) > PASSWORD_MAX:
        errors['new_password'] = f'The new password must be {PASSWORD_MIN} to {PASSWORD_MAX} characters long.'
    elif not any(c.isalpha() for c in password) or not any(c.isdigit() for c in password):
        errors['new_password'] = 'The new password must contain at least one letter and one number.'

    if not errors and confirm != password:
        errors['confirm_password'] = 'The two new passwords do not match.'
    return errors
