import logging
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone

import httpx
from flask import render_template, session, url_for
from app.dashboard import bp
from app.auth.decorators import apply_user_token, login_required
from app.supabase_client import supabase


# -- Dashboard settings (Task 34) --------------------------------------------

# Mauritius is UTC+4 all year (no DST). A fixed offset avoids needing
# zoneinfo/tzdata on Windows.
MU_TZ = timezone(timedelta(hours=4))

# Stock at or below this quantity on hand counts as "low stock".
LOW_STOCK_THRESHOLD = 5

CHART_MONTHS = 6       # months shown on the sales line chart
TABLE_LIMIT = 5        # rows shown in each "needs attention" table
IN_CHUNK_SIZE = 100    # max ids per .in_() lookup
PAGE_SIZE = 1000       # PostgREST default max rows per request

APPOINTMENT_STATUSES = [
    'Pending', 'Confirmed', 'In Progress', 'Completed', 'Cancelled', 'No Show',
]
UPCOMING_STATUSES = ['Pending', 'Confirmed', 'In Progress']
OPEN_PO_STATUSES = ['Pending', 'Partially Received']

# Online parts orders that count as sales (the customer has paid; Task 42).
ONLINE_PARTS_SOLD_STATUSES = [
    'Paid', 'Processing', 'Ready for Pickup', 'Out for Delivery', 'Completed',
]

log = logging.getLogger(__name__)

# -- Dashboard counts in one call (Task 64, fix 1) -----------------------------
# The database function dashboard_counts() (docs/Task64_SQL_dashboard_counts.sql) returns every
# count below as one JSON object. Until it exists the separate queries are used instead.
COUNTS_RPC = 'dashboard_counts'
COUNT_KEYS = (
    'color', 'category', 'brand', 'model', 'spare_parts', 'stock', 'service', 'role',
    'employee', 'supplier', 'compatibility', 'purchase_order', 'customer', 'customer_bike',
    'new_motorbike', 'appointment', 'sale', 'payment', 'online_order', 'supplier_application',
    'online_order_to_process', 'online_order_reserved', 'online_order_overdue',
    'supplier_application_pending', 'appointment_to_confirm', 'employee_leave',
    'employee_on_leave_today', 'attendance', 'attendance_open',
)
# After the function is reported missing, the separate queries are used without asking again
# for this long, so a deploy before the SQL costs one extra call per 10 minutes, not per page.
RPC_MISSING_RETRY_SECONDS = 600
_rpc_state = {'missing_until': 0.0, 'warned': False}
_rpc_lock = threading.Lock()


# -- One retry for reads after a dropped connection ------------------------------
# The shared client talks HTTP/2 over one connection, so when Supabase or the network drops it,
# every read in flight fails at once within a few milliseconds (httpx.ReadError and friends,
# no HTTP status). Every query on the dashboard is a read (selects and the STABLE
# dashboard_counts function), so sending it again is safe: it is retried once, on a new
# connection. Errors with an HTTP status (permissions, bad filters) and timeouts are not retried.
RETRYABLE_ERRORS = (httpx.ReadError, httpx.WriteError, httpx.RemoteProtocolError, httpx.ConnectError)


def _execute_read(execute):
    """Call a read query's execute(); after a dropped connection, call it once more."""
    try:
        return execute()
    except RETRYABLE_ERRORS as e:
        log.warning('Dashboard read retried after a dropped connection (%s).', type(e).__name__)
        return execute()


class _RetryingBuilder:
    """Wraps a query builder so that every builder it returns, down to execute(), retries."""

    def __init__(self, builder):
        self._builder = builder

    def __getattr__(self, name):
        attr = getattr(self._builder, name)
        if name == 'execute':
            return lambda: _execute_read(attr)
        if not callable(attr):
            return attr

        def call(*args, **kwargs):
            out = attr(*args, **kwargs)
            return _RetryingBuilder(out) if hasattr(out, 'execute') else out
        return call


class _Reads:
    """
    Read-only entry point for this module: _reads.table(...) and _reads.rpc(...) behave like
    supabase.table(...) and supabase.rpc(...), with the retry above on execute(). It looks up
    the shared `supabase` client at call time. Use it for reads only, never for writes.
    """

    def table(self, name):
        return _RetryingBuilder(supabase.table(name))

    def rpc(self, name, params=None):
        return _RetryingBuilder(supabase.rpc(name, params or {}))


_reads = _Reads()


def _is_missing_function(error):
    """True when PostgREST says the function does not exist (the SQL has not been run yet)."""
    code = str(getattr(error, 'code', '') or '')
    return code in ('PGRST202', '42883') or 'Could not find the function' in str(error)


def _counts_from_rpc(data):
    """Map the dashboard_counts() JSON to the counts dict; a missing or bad value is None."""
    if isinstance(data, list) and len(data) == 1:
        data = data[0]
    if not isinstance(data, dict):
        raise ValueError('dashboard_counts returned an unexpected shape')
    counts = {}
    for key in COUNT_KEYS:
        value = data.get(key)
        if isinstance(value, int) and not isinstance(value, bool):
            counts[key] = value
        else:
            counts[key] = _count_failed(key, ValueError('missing from dashboard_counts'))
    return counts


def _get_dashboard_counts():
    """
    Every dashboard count in one database call (dashboard_counts). If that function is missing
    or fails, the separate queries below give the same numbers.
    """
    now = time.time()
    if now >= _rpc_state['missing_until']:
        try:
            return _counts_from_rpc(_reads.rpc(COUNTS_RPC).execute().data)
        except Exception as e:
            if _is_missing_function(e):
                with _rpc_lock:
                    _rpc_state['missing_until'] = now + RPC_MISSING_RETRY_SECONDS
                    first = not _rpc_state['warned']
                    _rpc_state['warned'] = True
                if first:
                    log.warning('Database function %s() not found: using separate count queries '
                                'until docs/Task64_SQL_dashboard_counts.sql is run.', COUNTS_RPC)
            else:
                log.warning('Database function %s() failed (%s): using separate count queries.',
                            COUNTS_RPC, type(e).__name__)
    return _get_dashboard_counts_by_queries()


def _count_failed(key, error):
    """
    A count that could not be read: log it once, with the tile's key and the error type only
    (no query text, no token), and return None so the tile shows a dash instead of 0.
    """
    log.warning('Dashboard count "%s" unavailable (%s).', key, type(error).__name__)
    return None


def _read_failed(name, error):
    """
    A dashboard list or amount that could not be read: log it once with its name and the error
    type only, and return None so the page says "unavailable" instead of showing an empty list
    or a zero.
    """
    log.warning('Dashboard read "%s" unavailable (%s).', name, type(error).__name__)
    return None


def _get_dashboard_counts_by_queries():
    """
    Query the total record count for each Phase 1 table.
    Each query is wrapped individually so a single failure
    does not crash the entire dashboard.
    Returns a dict mapping a short key to an integer count, or to None when that
    count could not be read (the tile then shows a dash, never 0; Task 64).
    """
    queries = [
        ('color',       'Color'),
        ('category',    'Category'),
        ('brand',       'Brand'),
        ('model',       'Model'),
        ('spare_parts', 'Spare_Parts'),
        ('stock',       'Stock'),
        ('service',     'Service'),
        ('role',        'Role'),
        ('employee',    'Employee'),
        ('supplier',    'Supplier'),
        ('compatibility', 'Compatibility'),
        ('purchase_order', 'PurchaseOrder'),
        ('customer', 'Customer'),
        ('customer_bike', 'Customer_bike'),
        ('new_motorbike', 'New_MotorBike'),
        ('appointment', 'Appointment'),
        ('sale','Sale'),
        ('payment', 'Payment'),
        ('online_order', 'Online_Order'),
        ('supplier_application', 'Supplier_Application'),
    ]

    counts = {}
    for key, table_name in queries:
        try:
            result = _reads.table(table_name).select(
                '*', count='exact'
            ).execute()
            counts[key] = result.count if result.count is not None else 0
        except Exception as e:
            counts[key] = _count_failed(key, e)

    # Online orders waiting for staff (Task 40, split by type in Task 42).
    # Each count has its own try, like every count.
    try:
        result = (
            _reads.table('Online_Order')
            .select('OrderID', count='exact')
            .eq('OrderType', 'Parts')
            .eq('Status', 'Paid')
            .execute()
        )
        counts['online_order_to_process'] = result.count or 0
    except Exception as e:
        counts['online_order_to_process'] = _count_failed('online_order_to_process', e)

    try:
        result = (
            _reads.table('Online_Order')
            .select('OrderID', count='exact')
            .eq('OrderType', 'Reservation')
            .eq('Status', 'Paid')
            .execute()
        )
        counts['online_order_reserved'] = result.count or 0
    except Exception as e:
        counts['online_order_reserved'] = _count_failed('online_order_reserved', e)

    try:
        result = (
            _reads.table('Online_Order')
            .select('OrderID', count='exact')
            .eq('OrderType', 'Reservation')
            .eq('Status', 'Paid')
            .lt('ReservedUntil', _today().isoformat())
            .execute()
        )
        counts['online_order_overdue'] = result.count or 0
    except Exception as e:
        counts['online_order_overdue'] = _count_failed('online_order_overdue', e)

    # Supplier applications waiting for review (Task 46). Its own try, like every count.
    try:
        result = (
            _reads.table('Supplier_Application')
            .select('ApplicationID', count='exact')
            .eq('Status', 'Pending')
            .execute()
        )
        counts['supplier_application_pending'] = result.count or 0
    except Exception as e:
        counts['supplier_application_pending'] = _count_failed('supplier_application_pending', e)

    # Online bookings waiting for confirmation (Task 44): Pending with no employee.
    try:
        result = (
            _reads.table('Appointment')
            .select('AppointmentID', count='exact')
            .eq('Status', 'Pending')
            .is_('Employee_EmployeeID', 'null')
            .execute()
        )
        counts['appointment_to_confirm'] = result.count or 0
    except Exception as e:
        counts['appointment_to_confirm'] = _count_failed('appointment_to_confirm', e)

    # Employee Portal (Task 50). Every count has its own try, like every count.
    try:
        result = _reads.table('Leave_Request').select('LeaveID', count='exact').execute()
        counts['employee_leave'] = result.count or 0
    except Exception as e:
        counts['employee_leave'] = _count_failed('employee_leave', e)

    try:
        today = _today().isoformat()
        rows = (
            _reads.table('Leave_Request')
            .select('Employee_EmployeeID')
            .in_('Status', ['Applied', 'Approved'])
            .lte('StartDate', today)
            .gte('EndDate', today)
            .execute()
        ).data or []
        counts['employee_on_leave_today'] = len({r.get('Employee_EmployeeID') for r in rows})
    except Exception as e:
        counts['employee_on_leave_today'] = _count_failed('employee_on_leave_today', e)

    try:
        result = _reads.table('Attendance').select('AttendanceID', count='exact').execute()
        counts['attendance'] = result.count or 0
    except Exception as e:
        counts['attendance'] = _count_failed('attendance', e)

    try:
        result = (
            _reads.table('Attendance')
            .select('AttendanceID', count='exact')
            .is_('ClockOut', 'null')
            .execute()
        )
        counts['attendance_open'] = result.count or 0
    except Exception as e:
        counts['attendance_open'] = _count_failed('attendance_open', e)

    return counts


# -- Small helpers -------------------------------------------------------------

def _today():
    """Today's date in Mauritius time."""
    return datetime.now(MU_TZ).date()


def _shift_month(year, month, delta):
    """Return (year, month) moved by delta months."""
    index = year * 12 + (month - 1) + delta
    return index // 12, index % 12 + 1


def _parse_date(value):
    """Parse 'YYYY-MM-DD' (or an ISO timestamp) into a date, else None."""
    if not value:
        return None
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def _to_float(value):
    try:
        return float(value or 0)
    except (TypeError, ValueError):
        return 0.0


def _mauritius_date(value):
    """ISO timestamp (naive = UTC) -> its calendar date in Mauritius time, else None."""
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace('Z', '+00:00'))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(MU_TZ).date()


def _format_mur(amount):
    """Full money format: 'MUR 428,500.00'."""
    return f'MUR {amount:,.2f}'


def _format_mur_compact(amount):
    """Compact money format for KPI cards: 'MUR 428.5K', 'MUR 1.2M'."""
    for limit, suffix in ((1_000_000, 'M'), (1_000, 'K')):
        if abs(amount) >= limit:
            short = f'{amount / limit:.1f}'.rstrip('0').rstrip('.')
            return f'MUR {short}{suffix}'
    return _format_mur(amount)


def _format_short_date(d, today):
    """'2 Oct', with the year added when it is not the current year."""
    if not d:
        return '-'
    label = f'{d.day} {d:%b}'
    return label if d.year == today.year else f'{label} {d.year}'


def _chunks(values, size=IN_CHUNK_SIZE):
    values = list(values)
    for start in range(0, len(values), size):
        yield values[start:start + size]


def _fetch_all(build_query):
    """
    Run a select and keep paging with .range() until every row is read,
    so tables larger than the PostgREST row cap are not silently cut off.
    build_query must return a fresh, ordered query builder each call.
    """
    rows = []
    start = 0
    while True:
        batch = build_query().range(start, start + PAGE_SIZE - 1).execute().data or []
        rows.extend(batch)
        if len(batch) < PAGE_SIZE:
            return rows
        start += PAGE_SIZE


def _lookup(table, key_column, columns, ids):
    """
    Resolve related rows with one .in_() query per 100 ids.
    Returns {key: row}. A failing chunk is skipped, not raised.
    """
    ids = sorted({i for i in ids if i is not None})
    found = {}
    for chunk in _chunks(ids):
        try:
            result = (
                _reads.table(table)
                .select(columns)
                .in_(key_column, chunk)
                .execute()
            )
            for row in (result.data or []):
                found[row[key_column]] = row
        except Exception:
            continue
    return found


def _welcome_name():
    """
    The session only stores the user's email, so the welcome name is the
    first alphabetic part of the email's local part, title-cased
    (e.g. 'utsav.ramjattan@x.com' -> 'Utsav'). Falls back to 'Admin'.
    """
    email = (session.get('user_email') or '').strip()
    local = email.split('@', 1)[0] if email else ''
    parts = [p for p in re.split(r'[^A-Za-z]+', local) if p]
    if parts:
        return parts[0].title()
    return local.title() if local else 'Admin'


# -- Data helpers --------------------------------------------------------------

def _empty_appointment_summary():
    return {
        'today_count': 0,
        'status_counts': {s: 0 for s in APPOINTMENT_STATUSES},
        'completed_in_window': {},   # AppointmentID -> date
    }


def _unavailable_appointment_summary():
    """The summary used when the whole appointments job failed: no KPI number, empty charts."""
    summary = _empty_appointment_summary()
    summary['today_count'] = None
    return summary


def _get_appointment_summary(today, window_start, window_end):
    """
    One paged query over Appointment (id, date, status) feeds three widgets:
    today's appointment KPI, the status donut, and the list of Completed
    appointments inside the chart window (used for parts sales).
    """
    summary = _empty_appointment_summary()
    try:
        rows = _fetch_all(lambda: (
            _reads.table('Appointment')
            .select('AppointmentID, Appointment_Date, Status')
            .order('AppointmentID')
        ))
    except Exception as e:
        summary['today_count'] = _read_failed('appointments', e)
        return summary

    for row in rows:
        status = row.get('Status')
        appt_date = _parse_date(row.get('Appointment_Date'))
        if status in summary['status_counts']:
            summary['status_counts'][status] += 1
        if appt_date == today and status != 'Cancelled':
            summary['today_count'] += 1
        if (status == 'Completed' and appt_date
                and window_start <= appt_date < window_end):
            summary['completed_in_window'][row['AppointmentID']] = appt_date

    return summary


def _get_bikes_available_count():
    try:
        result = (
            _reads.table('New_MotorBike')
            .select('NB_ID', count='exact')
            .eq('Status', 'Available')
            .limit(1)
            .execute()
        )
        return result.count or 0
    except Exception as e:
        return _count_failed('bikes_available', e)


def _get_payments_this_month(today):
    """SUM(AmountPaid) for payments dated in the current calendar month."""
    month_start = today.replace(day=1)
    next_year, next_month = _shift_month(today.year, today.month, 1)
    month_end = date(next_year, next_month, 1)
    try:
        rows = _fetch_all(lambda: (
            _reads.table('Payment')
            .select('PaymentID, AmountPaid')
            .gte('PaymentDate', month_start.isoformat())
            .lt('PaymentDate', month_end.isoformat())
            .order('PaymentID')
        ))
    except Exception as e:
        return _read_failed('payments_this_month', e)
    return sum(_to_float(r.get('AmountPaid')) for r in rows)


def _get_chart_months(today):
    """The last CHART_MONTHS calendar months, oldest first, as (year, month)."""
    return [
        _shift_month(today.year, today.month, offset)
        for offset in range(-(CHART_MONTHS - 1), 1)
    ]


def _get_sales_rows(window_start, window_end):
    """Sales dated inside the chart window (motorcycle and spare part sales)."""
    try:
        return _fetch_all(lambda: (
            _reads.table('Sale')
            .select('SaleID, SaleDate, TotalAmount, SaleType')
            .gte('SaleDate', window_start.isoformat())
            .lt('SaleDate', window_end.isoformat())
            .order('SaleID')
        ))
    except Exception:
        return []


def _get_parts_usage(completed_in_window):
    """Spare parts used in the given Completed appointments, and the price of each stock item."""
    usage = []
    for chunk in _chunks(completed_in_window.keys()):
        try:
            result = (
                _reads.table('Appointment_Stock')
                .select('Appointment_AppointmentID, Stock_Stock_ID, Quantity')
                .in_('Appointment_AppointmentID', chunk)
                .execute()
            )
            usage.extend(result.data or [])
        except Exception:
            continue

    prices = _lookup(
        'Stock', 'Stock_ID', 'Stock_ID, S_Price',
        (u.get('Stock_Stock_ID') for u in usage),
    )
    return usage, prices


def _combine_sales_series(months, sales, usage, prices, completed_in_window, online_parts):
    """Monthly motorcycle and parts totals from the rows read by the three helpers above."""
    index = {ym: i for i, ym in enumerate(months)}
    motorcycle = [0.0] * len(months)
    parts = [0.0] * len(months)

    for sale in sales:
        sale_date = _parse_date(sale.get('SaleDate'))
        slot = index.get((sale_date.year, sale_date.month)) if sale_date else None
        if slot is None:
            continue
        if sale.get('SaleType') == 'Spare Part':
            parts[slot] += _to_float(sale.get('TotalAmount'))
        else:
            motorcycle[slot] += _to_float(sale.get('TotalAmount'))

    for u in usage:
        appt_date = completed_in_window.get(u.get('Appointment_AppointmentID'))
        slot = index.get((appt_date.year, appt_date.month)) if appt_date else None
        if slot is None:
            continue
        price = _to_float(prices.get(u.get('Stock_Stock_ID'), {}).get('S_Price'))
        parts[slot] += _to_float(u.get('Quantity')) * price

    for month_index, amount in online_parts:
        parts[month_index] += amount

    return [round(v, 2) for v in motorcycle], [round(v, 2) for v in parts]


def _get_sales_series(months, window_start, window_end, completed_in_window):
    """
    Monthly motorcycle sales and parts sales (MUR) for the line chart.

    Motorcycle sales: SUM(Sale.TotalAmount) of SaleType 'Motorcycle' by month of SaleDate.
    Spare-part sales (SaleType 'Spare Part') are added to the parts series instead.
    Parts sales: there is no parts-sales table, so this is the value of
    spare parts used in Completed appointments:
    SUM(Appointment_Stock.Quantity * Stock.S_Price) by month of
    Appointment_Date. Note: S_Price is the CURRENT selling price; the
    schema keeps no price snapshot per appointment.
    Plus online parts orders (Task 42): SUM(Online_Order.TotalAmount) for
    OrderType 'Parts' in a paid status, by the Mauritius month of PaidAt.
    Reservations are not added here: their Sale is in the motorcycle series.

    The dashboard runs the three reads in parallel (Task 64); this sequential version gives
    the same result.
    """
    index = {ym: i for i, ym in enumerate(months)}
    usage, prices = _get_parts_usage(completed_in_window)
    return _combine_sales_series(
        months, _get_sales_rows(window_start, window_end), usage, prices, completed_in_window,
        _get_online_parts_by_month(index, window_start, window_end),
    )


def _get_online_parts_by_month(index, window_start, window_end):
    """
    [(chart slot, TotalAmount)] for paid online parts orders. The query is one
    day wider than the window on each side (PaidAt is stored in UTC); the
    Mauritius month of PaidAt then decides the slot exactly.
    """
    try:
        orders = _fetch_all(lambda: (
            _reads.table('Online_Order')
            .select('OrderID, PaidAt, TotalAmount')
            .eq('OrderType', 'Parts')
            .in_('Status', ONLINE_PARTS_SOLD_STATUSES)
            .gte('PaidAt', (window_start - timedelta(days=1)).isoformat())
            .lt('PaidAt', (window_end + timedelta(days=1)).isoformat())
            .order('OrderID')
        ))
    except Exception:
        return []

    out = []
    for o in orders:
        paid_on = _mauritius_date(o.get('PaidAt'))
        slot = index.get((paid_on.year, paid_on.month)) if paid_on else None
        if slot is not None:
            out.append((slot, _to_float(o.get('TotalAmount'))))
    return out


def _get_month_labels(months):
    """'May', 'Jun'... or 'Dec 25', 'Jan 26' when the window spans two years."""
    spans_years = months[0][0] != months[-1][0]
    labels = []
    for year, month in months:
        d = date(year, month, 1)
        labels.append(f'{d:%b %y}' if spans_years else f'{d:%b}')
    return labels


def _fetch_upcoming_appointments(today):
    """Rows for the next TABLE_LIMIT open appointments from today onwards (no links: worker safe)."""
    try:
        result = (
            _reads.table('Appointment')
            .select('AppointmentID, Appointment_Date, Appointment_time, '
                    'AppointmentType, Status, Customer_bike_BikeID, Employee_EmployeeID')
            .gte('Appointment_Date', today.isoformat())
            .in_('Status', UPCOMING_STATUSES)
            .order('Appointment_Date')
            .order('Appointment_time')
            .order('AppointmentID')
            .limit(TABLE_LIMIT)
            .execute()
        )
        rows = result.data or []
    except Exception as e:
        return _read_failed('upcoming_appointments', e), {}, {}

    bikes = _lookup(
        'Customer_bike', 'BikeID',
        'BikeID, RegistrationNumber, Customer_CustomerID',
        (r.get('Customer_bike_BikeID') for r in rows),
    )
    customers = _lookup(
        'Customer', 'CustomerID', 'CustomerID, FirstName, LastName',
        (b.get('Customer_CustomerID') for b in bikes.values()),
    )
    return rows, bikes, customers


def _build_upcoming_appointments(fetched, today):
    """Table rows (with links) for the upcoming appointments read by the worker."""
    rows, bikes, customers = fetched
    if rows is None:
        return None          # read failed: the card says "unavailable"
    items = []
    for r in rows:
        appt_date = _parse_date(r.get('Appointment_Date'))
        time_label = str(r.get('Appointment_time') or '')[:5]
        if appt_date == today:
            when = time_label or 'Today'
        else:
            when = f"{appt_date:%d %b} {time_label}".strip() if appt_date else '-'

        bike = bikes.get(r.get('Customer_bike_BikeID'), {})
        customer = customers.get(bike.get('Customer_CustomerID'), {})
        first = (customer.get('FirstName') or '').strip()
        last = (customer.get('LastName') or '').strip()
        name = f'{first} {last[:1]}.' if first and last else (first or last or '-')

        items.append({
            'id': r['AppointmentID'],
            'when': when,
            'is_today': appt_date == today,
            'customer': name,
            'bike': bike.get('RegistrationNumber') or '-',
            'type': r.get('AppointmentType') or '-',
            'status': r.get('Status') or '-',
            'unassigned': r.get('Employee_EmployeeID') is None,
            'url': url_for('appointment.view', appt_id=r['AppointmentID']),
        })
    return items


def _fetch_open_purchase_orders():
    """Rows for the Pending / Partially Received POs, soonest expected first (nulls last)."""
    try:
        # Postgres sorts NULLs last on ascending order by default.
        result = (
            _reads.table('PurchaseOrder')
            .select('PurchaseOrderID, ExpectedDate, Status, Supplier_SupplierID, SupplierStage')
            .in_('Status', OPEN_PO_STATUSES)
            .order('ExpectedDate')
            .order('PurchaseOrderID')
            .limit(TABLE_LIMIT)
            .execute()
        )
        rows = result.data or []
    except Exception as e:
        return _read_failed('open_purchase_orders', e), {}

    suppliers = _lookup(
        'Supplier', 'SupplierID', 'SupplierID, SupplierName',
        (r.get('Supplier_SupplierID') for r in rows),
    )
    return rows, suppliers


def _build_open_purchase_orders(fetched, today):
    """Table rows (with links) for the open purchase orders read by the worker."""
    rows, suppliers = fetched
    if rows is None:
        return None          # read failed: the card says "unavailable"
    items = []
    for r in rows:
        expected = _parse_date(r.get('ExpectedDate'))
        items.append({
            'id': r['PurchaseOrderID'],
            'supplier': suppliers.get(
                r.get('Supplier_SupplierID'), {}
            ).get('SupplierName') or '-',
            'expected': _format_short_date(expected, today),
            'overdue': bool(expected and expected < today),
            'status': r.get('Status') or '-',
            'stage': r.get('SupplierStage') or 'Draft',
            'url': url_for('purchase_order.view', po_id=r['PurchaseOrderID']),
        })
    return items


def _fetch_low_stock():
    """
    Lowest-QOH stock rows at or below LOW_STOCK_THRESHOLD.
    count='exact' returns the full low-stock total for the KPI card in
    the same request as the top rows for the table.
    Returns (total_count, rows, parts, brands).
    """
    try:
        result = (
            _reads.table('Stock')
            .select('Stock_ID, Spare_Parts_SP_id, Brand_Brand_ID, Size, QOH',
                    count='exact')
            .lte('QOH', LOW_STOCK_THRESHOLD)
            .order('QOH')
            .order('Stock_ID')
            .limit(TABLE_LIMIT)
            .execute()
        )
        rows = result.data or []
        total = result.count or 0
    except Exception as e:
        return _count_failed('low_stock', e), None, {}, {}

    parts = _lookup(
        'Spare_Parts', 'SP_id', 'SP_id, SP_name',
        (r.get('Spare_Parts_SP_id') for r in rows),
    )
    brands = _lookup(
        'Brand', 'Brand_ID', 'Brand_ID, Brand_Name',
        (r.get('Brand_Brand_ID') for r in rows),
    )
    return total, rows, parts, brands


def _build_low_stock(fetched):
    """(total_count, table rows with links) from what the worker read."""
    total, rows, parts, brands = fetched
    if rows is None:
        return total, None   # read failed: the card says "unavailable"
    items = []
    for r in rows:
        qoh = int(_to_float(r.get('QOH')))
        items.append({
            'id': r['Stock_ID'],
            'part': parts.get(r.get('Spare_Parts_SP_id'), {}).get('SP_name') or '-',
            'brand': brands.get(r.get('Brand_Brand_ID'), {}).get('Brand_Name') or '-',
            'size': (r.get('Size') or '').strip() or '-',
            'qoh': qoh,
            'url': url_for('stock.edit', stock_id=r['Stock_ID']),
        })
    return total, items


def _fetch_recent_payments():
    """The latest TABLE_LIMIT payments, newest first (no links: worker safe)."""
    try:
        result = (
            _reads.table('Payment')
            .select('PaymentID, PaymentDate, AmountPaid, PaymentType, '
                    'Sale_SaleID, Appointment_AppointmentID, Online_Order_OrderID')
            .order('PaymentDate', desc=True)
            .order('PaymentID', desc=True)
            .limit(TABLE_LIMIT)
            .execute()
        )
        return result.data or []
    except Exception as e:
        return _read_failed('recent_payments', e)


def _build_recent_payments(rows, today):
    """Table rows (with links) for the latest payments read by the worker."""
    if rows is None:
        return None          # read failed: the card says "unavailable"
    items = []
    for r in rows:
        sale_id = r.get('Sale_SaleID')
        appt_id = r.get('Appointment_AppointmentID')
        order_id = r.get('Online_Order_OrderID')
        if sale_id:
            ref_type, ref_id = 'Sale', sale_id
            link = url_for('sale.view', sale_id=sale_id)
        elif appt_id:
            ref_type, ref_id = 'Appointment', appt_id
            link = url_for('appointment.view', appt_id=appt_id)
        elif order_id:
            ref_type, ref_id = 'Online order', order_id
            link = url_for('online_order.view', order_id=order_id)
        else:
            ref_type, ref_id = None, None
            link = url_for('payment.edit', payment_id=r['PaymentID'])

        items.append({
            'id': r['PaymentID'],
            'ref_type': ref_type,
            'ref_id': ref_id,
            'type': r.get('PaymentType') or '-',
            'amount': _format_mur(_to_float(r.get('AmountPaid'))),
            'date': _format_short_date(_parse_date(r.get('PaymentDate')), today),
            'url': link,
        })
    return items


# -- Parallel reads (Task 64, fix 3) ---------------------------------------------

MAX_WORKERS = 6


def _run_parallel(jobs, access_token):
    """
    Run independent reads in a small thread pool and return their results in the order of
    `jobs` ([(name, callable, default)]), whatever order they finish in.

    Threads have no Flask request context, so the caller passes everything in. The access token
    is put on the shared client here, in the request thread, before any worker starts (the same
    token login_required already set; no worker reads the session). A job that raises does not
    stop the others: its result is its default and the error is logged with the job name.
    """
    apply_user_token(supabase, access_token)

    def guarded(name, job, default):
        try:
            return job()
        except Exception as e:
            log.warning('Dashboard read "%s" failed (%s).', name, type(e).__name__)
            return default

    with ThreadPoolExecutor(max_workers=min(MAX_WORKERS, len(jobs)) or 1,
                            thread_name_prefix='dashboard') as pool:
        futures = [pool.submit(guarded, name, job, default) for name, job, default in jobs]
        return [f.result() for f in futures]


def _online_order_pills(counts):
    """Pills on the Online Orders tile; zero counts are left out."""
    pills = []
    if counts.get('online_order_to_process'):
        pills.append({'text': f"{counts['online_order_to_process']} to process", 'css': ''})
    if counts.get('online_order_reserved'):
        pills.append({'text': f"{counts['online_order_reserved']} reserved", 'css': 'oo-tile-pill-reserved'})
    if counts.get('online_order_overdue'):
        pills.append({'text': f"{counts['online_order_overdue']} overdue", 'css': 'oo-tile-pill-overdue'})
    return pills


def _supplier_application_pills(counts):
    """'N pending' pill on the Supplier Applications tile; left out when zero."""
    n = counts.get('supplier_application_pending')
    return [{'text': f'{n} pending', 'css': 'sa-tile-pill-pending'}] if n else []


def _appointment_pills(counts):
    """'N to confirm' pill on the Appointments tile; left out when zero."""
    n = counts.get('appointment_to_confirm')
    return [{'text': f'{n} to confirm', 'css': 'appt-tile-pill-confirm'}] if n else []


def _employee_leave_pills(counts):
    """'N on leave today' pill on the Employee Leaves tile (Task 50); left out when zero."""
    n = counts.get('employee_on_leave_today')
    return [{'text': f'{n} on leave today', 'css': 'emp-tile-pill-leave'}] if n else []


def _attendance_pills(counts):
    """'N clocked in' pill on the Attendance tile (Task 50): open shifts; left out when zero."""
    n = counts.get('attendance_open')
    return [{'text': f'{n} clocked in', 'css': 'emp-tile-pill-open'}] if n else []


def _build_module_groups(counts):
    """The module tiles, grouped by day-to-day function."""
    def tile(key, label, icon, endpoint, desc):
        return {
            'label': label,
            'count': counts.get(key),     # None = unavailable: the tile shows a dash
            'icon':  icon,
            'url':   url_for(endpoint),
            'desc':  desc,
        }

    return [
        {
            'title': 'Master Data',
            'icon':  'fa-database',
            'tiles': [
                tile('brand', 'Brands', 'fa-copyright', 'brand.index',
                     'Manage bike and part brands'),
                tile('model', 'Models', 'fa-motorcycle', 'model.index',
                     'Manage motorbike models'),
                tile('color', 'Colors', 'fa-palette', 'color.index',
                     'Manage available motorbike colors'),
                tile('category', 'Categories', 'fa-tags', 'category.index',
                     'Manage spare part categories'),
                tile('role', 'Roles', 'fa-id-badge', 'role.index',
                     'Manage employee roles and rates'),
                tile('employee', 'Employees', 'fa-user-tie', 'employee.index',
                     'Manage staff records'),
                dict(tile('employee_leave', 'Employee Leaves', 'fa-calendar-minus',
                          'employee_leave.index', 'Leave applied for in the Employee Portal'),
                     pills=_employee_leave_pills(counts)),
                dict(tile('attendance', 'Attendance', 'fa-clock', 'attendance.index',
                          'Shifts and estimated pay from the Employee Portal'),
                     pills=_attendance_pills(counts)),
                tile('service', 'Services', 'fa-wrench', 'service.index',
                     'Manage workshop services'),
                tile('supplier', 'Suppliers', 'fa-truck', 'supplier.index',
                     'Manage supplier information'),
                dict(tile('supplier_application', 'Supplier Applications', 'fa-file-signature',
                          'supplier_application.index', 'Review requests to become a supplier'),
                     pills=_supplier_application_pills(counts)),
            ],
        },
        {
            'title': 'Inventory & Purchasing',
            'icon':  'fa-boxes-stacked',
            'tiles': [
                tile('stock', 'Stock', 'fa-boxes-stacked', 'stock.index',
                     'Manage stock inventory levels'),
                tile('spare_parts', 'Spare Parts', 'fa-gears', 'spare_parts.index',
                     'Manage spare parts catalogue'),
                tile('purchase_order', 'Purchase Orders', 'fa-file-invoice',
                     'purchase_order.index', 'Manage supplier purchase orders'),
                tile('compatibility', 'Compatibility', 'fa-link',
                     'compatibility.index', 'Manage stock-to-model compatibility'),
                tile('new_motorbike', 'New Motorbikes', 'fa-motorcycle',
                     'new_motorbike.index', 'Manage new motorbike inventory'),
            ],
        },
        {
            'title': 'Customers & Sales',
            'icon':  'fa-users',
            'tiles': [
                tile('customer', 'Customers', 'fa-users', 'customer.index',
                     'Manage customer records'),
                tile('customer_bike', 'Customer Bikes', 'fa-motorcycle',
                     'customer_bike.index', 'Manage registered customer motorbikes'),
                tile('sale', 'Sales', 'fa-handshake', 'sale.index',
                     'Manage motorbike and spare part sales'),
                dict(tile('online_order', 'Online Orders', 'fa-bag-shopping',
                          'online_order.index',
                          'Process spare part orders and bike reservations placed online'),
                     pills=_online_order_pills(counts)),
            ],
        },
        {
            'title': 'Service & Payments',
            'icon':  'fa-screwdriver-wrench',
            'tiles': [
                dict(tile('appointment', 'Appointments', 'fa-calendar-check',
                          'appointment.index', 'Manage service and repair appointments'),
                     pills=_appointment_pills(counts)),
                tile('payment', 'Payments', 'fa-credit-card', 'payment.index',
                     'Manage payment records'),
            ],
        },
    ]


@bp.route('/')
@login_required
def index():
    today = _today()
    months = _get_chart_months(today)
    index_of = {ym: i for i, ym in enumerate(months)}
    window_start = date(months[0][0], months[0][1], 1)
    end_year, end_month = _shift_month(today.year, today.month, 1)
    window_end = date(end_year, end_month, 1)

    def appointments_and_parts_usage():
        summary = _get_appointment_summary(today, window_start, window_end)
        return summary, _get_parts_usage(summary['completed_in_window'])

    # Independent reads, run in parallel (Task 64, fix 3). The workers get every value they need
    # here, including the access token; they never touch session, request or url_for.
    (counts, (appt_summary, (usage, prices)), sales_rows, online_parts, low_stock_fetched,
     payments_month, bikes_available, upcoming_fetched, open_po_fetched,
     recent_payment_rows) = _run_parallel([
        ('counts',          _get_dashboard_counts,            {}),
        ('appointments',    appointments_and_parts_usage,     (_unavailable_appointment_summary(), ([], {}))),
        ('sales',           lambda: _get_sales_rows(window_start, window_end), []),
        ('online parts',    lambda: _get_online_parts_by_month(index_of, window_start, window_end), []),
        ('low stock',       _fetch_low_stock,                 (None, None, {}, {})),
        ('payments',        lambda: _get_payments_this_month(today), None),
        ('bikes available', _get_bikes_available_count,       None),
        ('upcoming',        lambda: _fetch_upcoming_appointments(today), (None, {}, {})),
        ('open orders',     _fetch_open_purchase_orders,      (None, {})),
        ('recent payments', _fetch_recent_payments,           None),
    ], session.get('access_token'))

    motorcycle_sales, parts_sales = _combine_sales_series(
        months, sales_rows, usage, prices, appt_summary['completed_in_window'], online_parts)
    low_stock_total, low_stock_items = _build_low_stock(low_stock_fetched)

    kpis = [
        {
            'label': "Today's appointments",
            'value': appt_summary['today_count'],
            'icon':  'fa-calendar-day',
            'url':   url_for('appointment.index'),
        },
        {
            'label': 'Bikes available',
            'value': bikes_available,
            'icon':  'fa-motorcycle',
            'url':   url_for('new_motorbike.index'),
        },
        {
            'label': 'Low-stock items',
            'value': low_stock_total,
            'icon':  'fa-triangle-exclamation',
            'url':   url_for('stock.index'),
        },
        {
            'label': 'Payments received',
            'period': 'This month',
            'value': None if payments_month is None else _format_mur_compact(payments_month),
            'title': None if payments_month is None else _format_mur(payments_month),
            'icon':  'fa-arrow-trend-up',
            'url':   url_for('payment.index'),
        },
    ]

    status_counts = [appt_summary['status_counts'][s] for s in APPOINTMENT_STATUSES]
    chart_data = {
        'months':      _get_month_labels(months),
        'motorcycle':  motorcycle_sales,
        'parts':       parts_sales,
        'statuses':    APPOINTMENT_STATUSES,
        'statusCounts': status_counts,
    }

    module_groups = _build_module_groups(counts)

    return render_template(
        'dashboard/index.html',
        welcome_name=_welcome_name(),
        today_label=f'{today:%A}, {today.day} {today:%B %Y}',
        kpis=kpis,
        chart_data=chart_data,
        status_total=sum(status_counts),
        upcoming=_build_upcoming_appointments(upcoming_fetched, today),
        open_pos=_build_open_purchase_orders(open_po_fetched, today),
        low_stock=low_stock_items,
        low_stock_threshold=LOW_STOCK_THRESHOLD,
        recent_payments=_build_recent_payments(recent_payment_rows, today),
        module_groups=module_groups,
        module_total=sum(len(g['tiles']) for g in module_groups),
    )
