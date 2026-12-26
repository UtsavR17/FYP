"""
Employee Portal: parts used on a job (docs/employee_job_parts.sql).

Reads the job_parts and my_job_parts views; parts are added only through add_my_job_part, which
checks everything again. A mechanic cannot lower a quantity or remove a part: admins correct
mistakes in the Admin Panel.
"""
from app.modules.employee_portal.sales import _read_all, parse_id
from app.modules.employee_portal.services import JOB_COLUMNS, NOT_LINKED_MSG

PART_COLUMNS = 'stock_id, category_name, label, in_stock'
LINE_COLUMNS = 'stock_id, label, quantity'
OPEN_STATUSES = ('Confirmed', 'In Progress')     # LINE_EDIT_STATUSES of the Admin Panel
MAX_QUANTITY = 1000

PART_REQUIRED = 'Please choose a part.'
QUANTITY_MSG = f'The quantity must be a whole number from 1 to {MAX_QUANTITY}.'
SAVED_MSG = 'The part was added. This job now has {quantity} of it.'
# No clear answer from the database: the part may or may not have been saved
UNKNOWN_MSG = 'It is not clear whether the part was added. Check the list before you try again.'
JOB_NOT_FOUND_MSG = 'This job was not found, or it is no longer yours.'

# Errors that end the visit: the employee is sent back to the Jobs page
LEAVE_ERRORS = {
    'NOT_EMPLOYEE':   NOT_LINKED_MSG,
    'NOT_A_MECHANIC': 'Only staff who take appointments can add parts.',
    'JOB_NOT_FOUND':  JOB_NOT_FOUND_MSG,
}
# Errors shown on the form: code -> (field, message)
FORM_ERRORS = {
    'JOB_CLOSED':         ('', 'Parts can only be added while the job is Confirmed or In Progress. '
                               'Nothing was added.'),
    'PARTS_CHANGED':      ('part', 'The parts of this job changed in the meantime. Nothing was added now: '
                                   'check the list, then try again if it is still needed.'),
    'PART_NOT_FOUND':     ('part', 'This part no longer exists. Please choose another one.'),
    'INVALID_QUANTITY':   ('quantity', QUANTITY_MSG),
    'INSUFFICIENT_STOCK': ('quantity', 'There is not enough of this part in stock.'),
}


def get_job(client, appointment_id):
    """One of the employee's own jobs, or None (also for a colleague's job)."""
    rows = (client.table('my_jobs').select(JOB_COLUMNS).eq('appointment_id', appointment_id)
            .limit(1).execute()).data or []
    return rows[0] if rows else None


def get_lines(client, appointment_id):
    """The parts on one job, also those an admin added."""
    return (client.table('my_job_parts').select(LINE_COLUMNS).eq('appointment_id', appointment_id)
            .order('label').order('stock_id').execute()).data or []


def get_choices(client, lines):
    """
    [(category, [part])] of the parts in stock. The value of a part carries the quantity that is on
    the job now, so the database can refuse a form that is out of date or sent twice.
    """
    on_job = {line['stock_id']: line['quantity'] for line in lines}
    rows = _read_all(lambda: client.table('job_parts').select(PART_COLUMNS)
                     .order('category_name').order('label').order('stock_id'))
    groups = {}
    for row in rows:
        groups.setdefault(row.get('category_name') or 'Other', []).append(
            dict(row, _value=f"{row['stock_id']}:{on_job.get(row['stock_id'], 0)}"))
    return list(groups.items())


def parse_form(form):
    """(params for add_my_job_part without the job, errors) from the posted form."""
    errors = {}
    stock, _, shown = (form.get('part') or '').strip().partition(':')
    stock_id = parse_id(stock)
    shown_quantity = 0 if shown == '0' else parse_id(shown)
    if stock_id is None or shown_quantity is None:
        errors['part'] = PART_REQUIRED
    quantity = parse_id(form.get('quantity'))
    if quantity is None or quantity > MAX_QUANTITY:
        errors['quantity'] = QUANTITY_MSG
    return {'p_stock_id': stock_id, 'p_quantity': quantity, 'p_shown_quantity': shown_quantity}, errors


def form_error(code, error):
    """(field, message) of a refused part; for short stock the database sentence that says how many are left."""
    field, message = FORM_ERRORS[code]
    detail = getattr(error, 'details', None)
    if code == 'INSUFFICIENT_STOCK' and isinstance(detail, str) and detail.strip():
        message = detail.strip()
    return field, message
