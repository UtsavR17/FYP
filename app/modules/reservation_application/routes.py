"""
Reservation Applications (Task 69).

A customer who wants to reserve a motorbike applies on the Client Side with a proof of address
and a bank statement. Staff approve or reject here within 3 days; the motorbike is held
meanwhile. An approved customer has 48 hours to pay the deposit online, which creates the
reservation in Online Orders. Every rule is enforced by the database functions, so the buttons
only call them and explain the answer. There are no create, edit or delete routes.

The documents are private. Their storage paths never reach a template or a log: the document
route signs a link that works for one minute and sends the browser straight to it.
"""
from flask import abort, make_response, redirect, render_template, request, url_for
from app.modules.reservation_application import bp
from app.modules.reservation_application.data import (
    STATUS_APPROVED, STATUS_PAID, STATUS_PENDING, STATUSES, fetch_applications,
)
from app.auth.decorators import login_required
from app.supabase_client import supabase
from app.modules.online_order.routes import to_mauritius_time
from app.modules.supplier_application.routes import (
    REASON_MAX, REASON_MIN, STATUS_ALL, clean_search, map_rpc_error, reason_error,
)
from app.utils.pagination import paginate
from app.utils.flash_messages import flash_success, flash_error
from app.utils.ids import parse_id_query, typed_id

BUCKET = 'reservation-documents'
SIGNED_URL_SECONDS = 60

# Name in the URL -> (column of list_reservation_applications, label)
DOCUMENTS = {
    'proof-of-address': ('proof_of_address_path', 'Proof of address'),
    'bank-statement': ('bank_statement_path', 'Bank statement'),
}
PATH_COLUMNS = [column for column, _ in DOCUMENTS.values()]

NOT_STAFF_MSG = 'Only staff members can review applications. Sign in with a staff account.'
LOAD_FAILED_MSG = 'Could not load the reservation applications. Please try again.'
DOCUMENT_FAILED_MSG = ('The document could not be opened right now. Try again; if it keeps failing, '
                       'the file may be missing.')

REVIEW_ERRORS = {
    'NOT_PENDING': 'This application has already been reviewed.',
    'APPLICATION_EXPIRED': ('This application has expired: nobody decided within 3 days. '
                            'The motorbike is no longer held for this customer, who can apply again.'),
    'APPLICATION_NOT_FOUND': 'This application was not found. It may have been removed.',
    'BIKE_UNAVAILABLE': ('This motorbike is no longer available, so the application cannot be approved. '
                         'Reject it and tell the customer why.'),
    'INVALID_REASON': reason_error(''),
    'NOT_STAFF': NOT_STAFF_MSG,
}


# -- Helpers -------------------------------------------------------------------

def matches_search(row, query):
    """Application number (5 or #5), or customer or motorbike contains the query."""
    app_id = parse_id_query(query, 'application')
    if app_id is not None and row.get('application_id') == app_id:
        return True
    needle = query.lower()
    return any(needle in str(row.get(k) or '').lower() for k in ('customer_name', 'bike_description'))


def _for_page(row):
    """The row for a template: Mauritius times added, storage paths removed."""
    row = {k: v for k, v in row.items() if k not in PATH_COLUMNS}
    for key in ('submitted_at', 'decide_by', 'reviewed_at', 'pay_by'):
        row[key] = to_mauritius_time(row.get(key))
    row['price'] = f"Rs. {float(row['bike_price']):,.2f}" if row.get('bike_price') is not None else '-'
    row['deadline'] = {
        STATUS_PENDING: f"Decide by {row['decide_by']}",
        STATUS_APPROVED: f"Pay by {row['pay_by']}",
    }.get(row.get('status'), '-')
    return row


def _load_failed(error):
    """Flash why the applications could not be read, without the database's own text."""
    flash_error(NOT_STAFF_MSG if 'NOT_STAFF' in str(error) else LOAD_FAILED_MSG)


def _get_application(application_id):
    """The row (with its storage paths), or None after flashing why it cannot be shown."""
    try:
        rows = fetch_applications(supabase)
    except Exception as e:
        _load_failed(e)
        return None
    for row in rows:
        if row.get('application_id') == application_id:
            return row
    flash_error(f'{typed_id("application", application_id)} was not found.')
    return None


def _to_view(application_id):
    return redirect(url_for('reservation_application.view', application_id=application_id))


# -- Routes ---------------------------------------------------------------------

@bp.route('/')
@login_required
def index():
    status_filter = request.args.get('status', '').strip()
    if status_filter != STATUS_ALL and status_filter not in STATUSES:
        status_filter = STATUS_PENDING
    search_query = clean_search(request.args.get('q'))

    try:
        records = fetch_applications(supabase)
    except Exception as e:
        _load_failed(e)
        records = []

    if status_filter != STATUS_ALL:
        records = [r for r in records if r.get('status') == status_filter]
    if search_query:
        records = [r for r in records if matches_search(r, search_query)]

    return render_template(
        'modules/reservation_application/list.html',
        pagination=paginate([_for_page(r) for r in records], request.args.get('page', 1, type=int), per_page=10),
        search_query=search_query,
        status_filter=status_filter,
        statuses=STATUSES,
        status_all=STATUS_ALL,
    )


@bp.route('/view/<int:application_id>')
@login_required
def view(application_id):
    row = _get_application(application_id)
    if row is None:
        return redirect(url_for('reservation_application.index'))
    return render_template(
        'modules/reservation_application/view.html',
        application=_for_page(row),
        is_pending=row.get('status') == STATUS_PENDING,
        is_paid=row.get('status') == STATUS_PAID,
        documents=[(kind, label) for kind, (_, label) in DOCUMENTS.items()],
        reason_min=REASON_MIN,
        reason_max=REASON_MAX,
    )


@bp.route('/<int:application_id>/document/<kind>')
@login_required
def document(application_id, kind):
    """Open one document: a fresh link, valid for SIGNED_URL_SECONDS, signed with the staff login."""
    if kind not in DOCUMENTS:
        abort(404)
    row = _get_application(application_id)
    if row is None:
        return redirect(url_for('reservation_application.index'))
    try:
        signed = supabase.storage.from_(BUCKET).create_signed_url(row[DOCUMENTS[kind][0]], SIGNED_URL_SECONDS)
        link = signed.get('signedURL') or signed['signedUrl']
    except Exception:
        # The error is not shown or logged: it can hold the storage path.
        flash_error(DOCUMENT_FAILED_MSG)
        return _to_view(application_id)
    response = make_response(redirect(link))
    response.headers['Cache-Control'] = 'no-store'
    response.headers['Referrer-Policy'] = 'no-referrer'
    return response


@bp.route('/<int:application_id>/approve', methods=['POST'])
@login_required
def approve(application_id):
    try:
        pay_by = supabase.rpc('approve_reservation_application',
                              {'p_application_id': application_id}).execute().data
    except Exception as e:
        flash_error(map_rpc_error(str(e), REVIEW_ERRORS))
        return _to_view(application_id)
    flash_success(
        f'{typed_id("application", application_id)} approved. The customer has until '
        f'{to_mauritius_time(pay_by)} (Mauritius time) to pay the deposit online. They see this on '
        'their account; they are not emailed, so you may want to call them.'
    )
    return _to_view(application_id)


@bp.route('/<int:application_id>/reject', methods=['POST'])
@login_required
def reject(application_id):
    reason = (request.form.get('reason') or '').strip()
    error = reason_error(reason)
    if error:
        flash_error(error)
        return _to_view(application_id)
    try:
        supabase.rpc('reject_reservation_application',
                     {'p_application_id': application_id, 'p_reason': reason}).execute()
    except Exception as e:
        flash_error(map_rpc_error(str(e), REVIEW_ERRORS))
        return _to_view(application_id)
    flash_success(
        f'{typed_id("application", application_id)} rejected. The motorbike is no longer held for this '
        'customer. They see the reason on their account.'
    )
    return _to_view(application_id)
