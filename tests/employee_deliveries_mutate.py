"""
Task 66 mutation checks: break one Deliveries rule at a time, run test_employee_deliveries.py,
report the failing tests, then restore the file. Every mutation must make a test fail.

Run from the repo root:  venv/Scripts/python tests/employee_deliveries_mutate.py
"""
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.environ.get('REPO', os.path.dirname(HERE))
ROUTES = 'app/modules/employee_portal/routes.py'
DECORATORS = 'app/modules/employee_portal/decorators.py'
SERVICES = 'app/modules/employee_portal/services.py'
BASE = 'app/templates/employee_portal/base.html'
PAGE = 'app/templates/employee_portal/deliveries.html'

MUTATIONS = {
    'delivery gate removed from the page': (ROUTES,
        "@bp.route('/deliveries')\n@employee_login_required\n@delivery_required\n",
        "@bp.route('/deliveries')\n@employee_login_required\n"),
    'delivery gate removed from the action': (ROUTES,
        "delivered', methods=['POST'])\n@employee_login_required\n@delivery_required\n",
        "delivered', methods=['POST'])\n@employee_login_required\n"),
    'any role name containing delivery passes': (DECORATORS,
        "(profile.get('role_name') or '').strip().lower() == DELIVERY_ROLE\n",
        "DELIVERY_ROLE in (profile.get('role_name') or '').strip().lower()\n"),
    'role name compared exactly': (DECORATORS,
        "(profile.get('role_name') or '').strip().lower() == DELIVERY_ROLE\n",
        "profile.get('role_name') == 'Delivery'\n"),
    'link shown to every role': (BASE,
        "{% if ep_is_delivery %}\n", "{% if true %}\n"),
    'action allowed with GET': (ROUTES,
        "@bp.route('/deliveries/<int:order_id>/delivered', methods=['POST'])\n",
        "@bp.route('/deliveries/<int:order_id>/delivered', methods=['GET', 'POST'])\n"),
    'list not sorted': (SERVICES,
        "        .order('order_id').execute()\n", "        .execute()\n"),
    'newest order first': (SERVICES,
        "        .order('order_id').execute()\n", "        .order('order_id', desc=True).execute()\n"),
    'a column the view does not have': (SERVICES,
        "    'delivery_phone, estimated_date, items'\n", "    'delivery_phone, estimated_date, items, total_amount'\n"),
    'load failure shown as an empty list': (PAGE,
        "{% elif not failed %}\n", "{% else %}\n"),
    'confirm step removed': (PAGE,
        " data-ep-confirm=", " data-other="),
    'double click protection removed': (PAGE,
        "data-ep-once data-ep-confirm", "data-ep-confirm"),
    'any answer counts as delivered': (ROUTES,
        "    if delivered is True:\n", "    if True:\n"),
    'already delivered has no message of its own': (SERVICES,
        "    'NOT_DELIVERY_STAFF', 'ORDER_NOT_FOUND', 'NOT_OUT_FOR_DELIVERY', 'ORDER_REFUNDED',\n",
        "    'NOT_DELIVERY_STAFF', 'ORDER_NOT_FOUND', 'ORDER_REFUNDED',\n"),
    'refunded order has no message of its own': (SERVICES,
        "    'NOT_DELIVERY_STAFF', 'ORDER_NOT_FOUND', 'NOT_OUT_FOR_DELIVERY', 'ORDER_REFUNDED',\n",
        "    'NOT_DELIVERY_STAFF', 'ORDER_NOT_FOUND', 'NOT_OUT_FOR_DELIVERY',\n"),
    'wrong order sent to the database': (ROUTES,
        "{'p_order_id': order_id}", "{'p_order_id': order_id + 1}"),
    'phone is not a link': (PAGE,
        "{% if order._tel %}\n", "{% if false %}\n"),
}

survived = 0
for name, (path, old, new) in MUTATIONS.items():
    full = os.path.join(REPO, path)
    raw = open(full, 'rb').read()
    src = raw.decode('utf-8')
    crlf = '\r\n' in src
    src = src.replace('\r\n', '\n')
    assert src.count(old) == 1, name
    mutated = src.replace(old, new)
    open(full, 'w', encoding='utf-8', newline='').write(mutated.replace('\n', '\r\n') if crlf else mutated)
    try:
        env = dict(os.environ, REPO=REPO)
        out = subprocess.run([sys.executable, '-W', 'ignore', os.path.join(HERE, 'test_employee_deliveries.py')],
                             capture_output=True, text=True, env=env).stderr
        failing = sorted(set(re.findall(r'^(?:FAIL|ERROR): (\w+)', out, re.M)))
        survived += not failing
        print(f'{name}: {len(failing)} failing -> {", ".join(failing) or "NONE (mutation survived!)"}')
    finally:
        open(full, 'wb').write(raw)
sys.exit(1 if survived else 0)
