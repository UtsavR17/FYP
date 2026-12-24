"""
Reservation applications (Task 69), mutation checks: break one rule at a time, run
test_reservation_applications.py, report the failing tests. Every mutation must make at least one
test fail.

Each worker breaks its own temporary copy of the app, never the working files, so four run at once
(about two minutes). Run from the repo root:  venv/Scripts/python tests/reservation_applications_mutate.py
"""
import os
import re
import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from queue import Queue

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.environ.get('REPO', os.path.dirname(HERE))
WORKERS = 4
DATA = 'app/modules/reservation_application/data.py'
ROUTES = 'app/modules/reservation_application/routes.py'
LIST = 'app/templates/modules/reservation_application/list.html'
VIEW = 'app/templates/modules/reservation_application/view.html'
DASH = 'app/dashboard/routes.py'
SALE = 'app/modules/sale/routes.py'
ORDER = 'app/modules/online_order/routes.py'
FLOW = 'app/modules/online_order/auto_flow.py'
REFUNDS = 'app/modules/online_order/refunds.py'
ORDER_VIEW = 'app/templates/modules/online_order/view.html'
APPT_VIEW = 'app/templates/modules/appointment/view.html'
ACCOUNTS = 'app/modules/customer/accounts.py'
BIKE = 'app/modules/new_motorbike/routes.py'
MENU = 'app/templates/layout/admin_layout.html'

MUTATIONS = {
    'approved application no longer holds': (DATA, "(STATUS_PENDING, STATUS_APPROVED)", "(STATUS_PENDING,)"),
    'pending application no longer holds': (DATA, "(STATUS_PENDING, STATUS_APPROVED)", "(STATUS_APPROVED,)"),
    'every application holds': (DATA, " if row.get('status') in HOLDING_STATUSES", ""),
    'list open without a login': (ROUTES, "@bp.route('/')\n@login_required\n", "@bp.route('/')\n"),
    'document open without a login': (ROUTES, "/document/<kind>')\n@login_required\n", "/document/<kind>')\n"),
    'approve open without a login': (ROUTES, "/approve', methods=['POST'])\n@login_required\n", "/approve', methods=['POST'])\n"),
    'approve by a link': (ROUTES, "/approve', methods=['POST'])", "/approve', methods=['GET', 'POST'])"),
    'default filter lost': (ROUTES, "        status_filter = STATUS_PENDING\n", "        status_filter = STATUS_ALL\n"),
    'search by number lost': (ROUTES, "row.get('application_id') == app_id:\n        return True", "False:\n        return True"),
    'paths handed to the template': (ROUTES, "for k, v in row.items() if k not in PATH_COLUMNS}", "for k, v in row.items()}\n    row['price_note'] = row\n    row['customer_name'] += str(row.get('bank_statement_path'))"),
    'UTC times': (ROUTES, "row[key] = to_mauritius_time(row.get(key))", "row[key] = row.get(key)"),
    'database text shown': (ROUTES, "else LOAD_FAILED_MSG)", "else str(error))"),
    'documents swapped': (ROUTES, "('proof_of_address_path', 'Proof of address')", "('bank_statement_path', 'Proof of address')"),
    'long-lived link': (ROUTES, "SIGNED_URL_SECONDS = 60", "SIGNED_URL_SECONDS = 86400"),
    'link kept by the browser': (ROUTES, "    response.headers['Cache-Control'] = 'no-store'\n", ""),
    'path logged': (ROUTES, "        flash_error(DOCUMENT_FAILED_MSG)\n", "        flash_error(DOCUMENT_FAILED_MSG)\n        import logging; logging.warning('failed %s', row)\n"),
    'reason not checked': (ROUTES, "    error = reason_error(reason)\n", "    error = None\n"),
    'reason not trimmed': (ROUTES, "(request.form.get('reason') or '').strip()", "(request.form.get('reason') or '')"),
    'expired message lost': (ROUTES, "    'APPLICATION_EXPIRED': (", "    'APPLICATION_OLD': ("),
    'decided message lost': (ROUTES, "    'NOT_PENDING': ", "    'NOT_WAITING': "),
    'deadline missing from the approval': (ROUTES, "f'{to_mauritius_time(pay_by)} (Mauritius time)", "f'soon (Mauritius time)"),
    'buttons on decided applications': (ROUTES, "is_pending=row.get('status') == STATUS_PENDING", "is_pending=True"),
    'decided page without the reason': (VIEW, "{{ application.rejection_reason }}", ""),
    'expiry reason wrong': (VIEW, "{% if application.pay_by %}The deposit", "{% if false %}The deposit"),
    'deadline column lost': (LIST, "{{ row.deadline }}", ""),
    'menu entry lost': (MENU, "<a href=\"{{ url_for('reservation_application.index') }}\"", "<a href=\"#\""),
    'expired counted as pending': (DASH, "q.eq('Status', 'Pending').gt('DecideBy', now)", "q.eq('Status', 'Pending')"),
    'every status counted as pending': (DASH, "q.eq('Status', 'Pending').gt('DecideBy', now)", "q.gt('DecideBy', now)"),
    'count dropped with the live function': (DASH, "{**counts, **application_counts}", "{**application_counts, **counts, 'reservation_application_pending': 0}"),
    'held bike offered': (SALE, "            if b['NB_ID'] in held:\n                continue\n", ""),
    'held bike sold when posted': (SALE, "if application_id else None", "if False else None"),
    'unreadable holds ignored in silence': (SALE, "            flash_warning(HELD_BIKES_FAILED_MSG)\n", "            pass\n"),
    'delivery always collected': (FLOW, "    return order.get('FulfilmentMethod') == 'Delivery'\n", "    return order.get('OrderType') != 'Reservation' and order.get('FulfilmentMethod') == 'Delivery'\n"),
    'completed with a balance': (ORDER, "        if balance_due > 0.005:\n            return BALANCE_DUE_MSG\n", ""),
    'button with a balance': (ORDER, "show_complete and balance is not None and balance <= 0.005", "show_complete"),
    'refund list only before cancelling': (ORDER, "if cancel_paid or (status == STATUS_CANCELLED and order.get('StripePaymentIntentID')):", "if cancel_paid:"),
    'refund list only after cancelling': (ORDER, "if cancel_paid or (status == STATUS_CANCELLED and order.get('StripePaymentIntentID')):", "if status == STATUS_CANCELLED:"),
    'refund list asked for unpaid orders': (ORDER, "(status == STATUS_CANCELLED and order.get('StripePaymentIntentID'))", "status == STATUS_CANCELLED"),
    'counter payment message lost': (ORDER, "    if 'SALE_HAS_PAYMENTS' in text:", "    if 'SALE_PAYMENTS' in text:"),
    'counter payment not announced': (ORDER, "any(not p.get('StripePaymentIntentID') for p in sale_payments)", "False"),
    'only the first payment listed': (REFUNDS, "    for row in rows:\n", "    for row in rows[:1]:\n"),
    'balance refund shown as known': (REFUNDS, "if kind != 'Deposit' or refunded is None:", "if False:"),
    'partial refund shown as done': (REFUNDS, "    if float(refunded) < amount:\n", "    if False:\n"),
    'unreadable refunds look like none': (REFUNDS, "        return None\n", "        return []\n"),
    'refund amount lost': (ORDER_VIEW, "Rs. {{ '{:,.2f}'.format(r.amount) }}", ""),
    'address hidden on reservations': (ORDER_VIEW, "{% if order.FulfilmentMethod == 'Pickup' %}\n            <p", "{% if is_reservation or order.FulfilmentMethod == 'Pickup' %}\n            <p"),
    'pencil on online payments': (APPT_VIEW, "{% if pmt._locked %}", "{% if false %}"),
    'pencil on no payment': (APPT_VIEW, "{% if pmt._locked %}", "{% if true %}"),
    'customer with an application deleted': (ACCOUNTS, " or self.applications)", ")"),
    'held bike set to Sold by hand': (BIKE, "                errors['Status'] = held_error\n", "                pass\n"),
    'unreadable holds let a bike be set to Sold': (BIKE, "        return HELD_CHECK_FAILED_MSG\n", "        return None\n"),
    'held check on every edit': (BIKE, "new_status != 'Sold' or old_status == 'Sold'", "False"),
    'sold bike can no longer be edited': (BIKE, " or old_status == 'Sold':", ":"),
    'motorbike message lost': (BIKE, "if 'Reservation_Application' in error_msg or _has_application(nb_id):", "if False:"),
    'motorbike message only by constraint name': (BIKE, " or _has_application(nb_id):", ":"),
}

copies = Queue()
root = tempfile.mkdtemp(prefix='ra_mutate_')
for n in range(WORKERS):
    copy = os.path.join(root, str(n))
    for folder in ('app', 'tests'):
        shutil.copytree(os.path.join(REPO, folder), os.path.join(copy, folder),
                        ignore=shutil.ignore_patterns('__pycache__'))
    shutil.copy(os.path.join(REPO, 'config.py'), copy)
    copies.put(copy)

# The copies have no .env: the tests never use the real settings.
ENV = dict(os.environ, SUPABASE_URL='http://127.0.0.1:1', SUPABASE_ANON_KEY='e30.e30.e30', FLASK_SECRET_KEY='test',
           PYTHONDONTWRITEBYTECODE='1')


def run(copy):
    out = subprocess.run([sys.executable, '-W', 'ignore', os.path.join(copy, 'tests', 'test_reservation_applications.py')],
                         capture_output=True, text=True, env=dict(ENV, REPO=copy)).stderr
    assert re.search(r'^Ran \d+ tests', out, re.M), out[-800:]
    return sorted(set(re.findall(r'^(?:FAIL|ERROR): (\w+)', out, re.M)))


def check(item):
    name, (path, old, new) = item
    copy = copies.get()
    full = os.path.join(copy, path)
    raw = open(full, 'rb').read()
    try:
        src = raw.decode('utf-8').replace('\r\n', '\n')
        assert src.count(old) == 1, f'{name}: {src.count(old)} matches'
        with open(full, 'w', encoding='utf-8', newline='') as f:
            f.write(src.replace(old, new))
        return name, run(copy)
    finally:
        with open(full, 'wb') as f:
            f.write(raw)
        copies.put(copy)


try:
    clean = run(os.path.join(root, '0'))
    assert not clean, f'tests fail without any mutation: {clean}'
    survived = 0
    with ThreadPoolExecutor(WORKERS) as pool:
        for name, failing in pool.map(check, MUTATIONS.items()):
            survived += not failing
            print(f'{name}: {len(failing)} failing -> {", ".join(failing) or "NONE (mutation survived!)"}')
    print(f'{len(MUTATIONS) - survived} of {len(MUTATIONS)} caught')
finally:
    shutil.rmtree(root, ignore_errors=True)
sys.exit(1 if survived else 0)
