"""
Employee Leaves (Task 50, Stage B): read-only list of the leave applied for in the
Employee Portal. No create, edit or delete routes: approval is a later phase.

Filters are whitelisted, kept in the pagination links, and applied in the query;
the name search runs on the names resolved from one batched Employee lookup.
Audit columns are never selected or shown.
"""
from datetime import datetime, timedelta, timezone

from flask import render_template, request

from app.auth.decorators import login_required
from app.modules.employee_leave import bp
from app.supabase_client import supabase
from app.utils.flash_messages import flash_error
from app.utils.pagination import paginate
from app.utils.text import norm

MU_TZ = timezone(timedelta(hours=4))
STATUSES = ('Applied', 'Approved', 'Rejected', 'Cancelled')
LEAVE_COLUMNS = 'LeaveID, Employee_EmployeeID, LeaveType, StartDate, EndDate, Status, AppliedAt'
PAGE_SIZE = 1000          # rows per request when reading past the API row cap
SEARCH_MAX = 60


def mauritius_today():
    return datetime.now(MU_TZ).date()


def _parse_date(value):
    try:
        return datetime.strptime(str(value or '')[:10], '%Y-%m-%d').date()
    except ValueError:
        return None


def _format_date(value):
    parsed = _parse_date(value)
    return parsed.strftime('%d %b %Y') if parsed else ''


def _applied_date(value):
    """AppliedAt (timestamptz) -> '11 Dec 2026' in Mauritius time."""
    if not value:
        return ''
    try:
        parsed = datetime.fromisoformat(str(value).replace('Z', '+00:00'))
    except ValueError:
        return _format_date(value)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(MU_TZ).strftime('%d %b %Y')


def _days(row):
    start, end = _parse_date(row.get('StartDate')), _parse_date(row.get('EndDate'))
    return (end - start).days + 1 if start and end else None


def _employee_lookup():
    """{EmployeeID: 'First Last'} for every employee, from one query (selector and names)."""
    rows = (
        supabase.table('Employee')
        .select('EmployeeID, FirstName, LastName')
        .order('LastName')
        .execute()
    ).data or []
    return {r['EmployeeID']: f"{r.get('FirstName') or ''} {r.get('LastName') or ''}".strip() for r in rows}


def _fetch_leaves(status_filter, current_only, employee_filter, today):
    """Every leave row matching the whitelisted filters, newest first."""
    rows, start = [], 0
    while True:
        query = supabase.table('Leave_Request').select(LEAVE_COLUMNS)
        if status_filter:
            query = query.eq('Status', status_filter)
        if current_only:
            query = query.gte('EndDate', today.isoformat())
        if employee_filter:
            query = query.eq('Employee_EmployeeID', employee_filter)
        batch = (
            query.order('AppliedAt', desc=True)
            .order('LeaveID', desc=True)
            .range(start, start + PAGE_SIZE - 1)
            .execute()
        ).data or []
        rows.extend(batch)
        if len(batch) < PAGE_SIZE:
            return rows
        start += PAGE_SIZE


@bp.route('/')
@login_required
def index():
    search_query = request.args.get('q', '').strip()[:SEARCH_MAX]
    page = request.args.get('page', 1, type=int)
    status_filter = request.args.get('status', '').strip()
    if status_filter not in STATUSES:
        status_filter = ''
    current_only = request.args.get('current', '') == '1'

    try:
        employees = _employee_lookup()
    except Exception:
        employees = {}
        flash_error('Could not load the employee names.')

    employee_filter = request.args.get('employee', '', type=str).strip()
    employee_filter = int(employee_filter) if employee_filter.isdigit() else None
    if employee_filter not in employees:
        employee_filter = None

    today = mauritius_today()
    try:
        records = _fetch_leaves(status_filter, current_only, employee_filter, today)
    except Exception:
        records = []
        flash_error('Could not load the leave requests. Please refresh the page.')

    for r in records:
        r['_employee'] = employees.get(r.get('Employee_EmployeeID'), 'Unknown employee')
        r['_start'] = _format_date(r.get('StartDate'))
        r['_end'] = _format_date(r.get('EndDate'))
        r['_days'] = _days(r)
        r['_applied'] = _applied_date(r.get('AppliedAt'))
        r['_status_css'] = (r.get('Status') or '').lower()

    if search_query:
        words = norm(search_query).split()
        records = [r for r in records if all(w in norm(r['_employee']) for w in words)]

    pagination = paginate(records, page, per_page=10)
    filters_on = bool(search_query or status_filter or current_only or employee_filter)

    return render_template(
        'modules/employee_leave/list.html',
        pagination=pagination,
        search_query=search_query,
        status_filter=status_filter,
        current_only=current_only,
        employee_filter=employee_filter,
        statuses=STATUSES,
        employee_options=sorted(employees.items(), key=lambda kv: kv[1].lower()),
        filters_on=filters_on,
        page_params={
            'status': status_filter or None,
            'current': '1' if current_only else None,
            'employee': employee_filter,
        },
    )
