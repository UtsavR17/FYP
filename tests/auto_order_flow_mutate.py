"""
Automatic order flow (Task 66), Admin Panel mutation checks: break one rule at a time, run
test_auto_order_flow.py, report the failing tests, then restore the file. Every mutation must make
at least one test fail. The SQL rules have their own: tests/task66_sql_check.mjs --mutate.

Run from the repo root:  venv/Scripts/python tests/auto_order_flow_mutate.py
"""
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.environ.get('REPO', os.path.dirname(HERE))
FLOW = 'app/modules/online_order/auto_flow.py'
ROUTES = 'app/modules/online_order/routes.py'
VIEW = 'app/templates/modules/online_order/view.html'
LIST = 'app/templates/modules/online_order/list.html'
SQL = 'docs/Task66_Schema_Changes.sql'

MUTATIONS = {
    'limit wording is inclusive': (FLOW,
        "float(order.get('TotalAmount') or 0) < limit:", "float(order.get('TotalAmount') or 0) <= limit:"),
    'limit wording ignores the total': (FLOW,
        "if waiting and float(order.get('TotalAmount') or 0) < limit:", "if waiting and False:"),
    'limit hardcoded': (FLOW,
        "    amount = format_limit(limit)\n    if waiting", "    amount = 'Rs. 5,000'\n    if waiting"),
    'limit never cached': (FLOW,
        "    if now < _cache['until']:\n        return _cache['value']\n", ""),
    'limit cached for ever': (FLOW,
        "    if now < _cache['until']:\n", "    if _cache['until']:\n"),
    'failure cached as long as a value': (FLOW,
        "FAILURE_CACHE_SECONDS = 60 ", "FAILURE_CACHE_SECONDS = 600 "),
    'failure keeps the old limit': (FLOW,
        "        value, keep = None, FAILURE_CACHE_SECONDS\n",
        "        value, keep = _cache['value'], FAILURE_CACHE_SECONDS\n"),
    'missing function treated as installed': (FLOW,
        "    if limit is None:\n        return ('Workflow", "    limit = limit or 5000.0\n    if limit is None:\n        return ('Workflow"),
    'list line shown before the SQL is run': (FLOW,
        "    if limit is None:\n        return None\n", "    limit = limit or 5000.0\n"),
    'pickup shows delivery wording': (FLOW,
        "    if not delivery:\n", "    if False:\n"),
    'paid pickup says it was moved': (FLOW,
        "    if not delivery:\n        if waiting:\n", "    if not delivery:\n        if False:\n"),
    'unpaid wording lost': (FLOW,
        "    if status == 'Pending Payment':\n", "    if False:\n"),
    'cents dropped from the limit': (FLOW,
        "    return f'Rs. {limit:,.0f}' if limit == int(limit) else f'Rs. {limit:,.2f}'\n",
        "    return f'Rs. {limit:,.0f}'\n"),
    'delivered label on pickup': (FLOW,
        "order.get('FulfilmentMethod') == 'Delivery'", "True"),
    'delivered label on every status': (FLOW,
        "if status == 'Completed' and is_home_delivery(order)", "if is_home_delivery(order)"),
    'delivered label off': (FLOW,
        "    return DELIVERED_LABEL if status == 'Completed' and is_home_delivery(order) else status\n",
        "    return status\n"),
    'button says completed': (ROUTES,
        "    if target == STATUS_COMPLETED and auto_flow.is_home_delivery(order):\n        return DELIVERED_ACTION_LABEL\n", ""),
    'message says completed': (ROUTES,
        "        label = auto_flow.status_label(dict(order, Status=new_status))\n", "        label = new_status\n"),
    'limit asked for finished orders': (ROUTES,
        "                       if has_actions else None),\n", "                       ),\n"),
    'automatic delivery cancellable': (ROUTES,
        "CANCEL_WITH_RPC = [STATUS_PAID, STATUS_PROCESSING]", "CANCEL_WITH_RPC = [STATUS_PAID, STATUS_PROCESSING, STATUS_DELIVERY]"),
    'start processing removed': (ROUTES,
        "    STATUS_PAID:       [STATUS_PROCESSING],\n    STATUS_PROCESSING: [", "    STATUS_PROCESSING: ["),
    'view badge shows the stored value': (VIEW, "{{ status_label }}</span>", "{{ order.Status }}</span>"),
    'view hint removed': (VIEW, "        {{ workflow_hint }}\n", ""),
    'list badge shows the stored value': (LIST, "{{ row._status_label }}</span>", "{{ row.Status }}</span>"),
    'list line removed': (LIST, "</i>{{ flow_hint }}\n", "</i>\n"),
    'filter label lost': (LIST, "{{ 'Completed (or Delivered)' if s == 'Completed' else s }}", "{{ s }}"),
    'second copy of the limit in the SQL': (SQL,
        '          AND NEW."TotalAmount" < public.auto_delivery_limit() THEN', '          AND NEW."TotalAmount" < 5000 THEN'),
    'limit function renamed in the SQL': (SQL,
        "CREATE OR REPLACE FUNCTION public.auto_delivery_limit()", "CREATE OR REPLACE FUNCTION public.delivery_limit()"),
    'status misspelt in the SQL': (SQL,
        "NEW.\"Status\" := 'Out for Delivery';", "NEW.\"Status\" := 'Out For Delivery';"),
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
        out = subprocess.run([sys.executable, '-W', 'ignore', os.path.join(HERE, 'test_auto_order_flow.py')],
                             capture_output=True, text=True, env=env).stderr
        failing = sorted(set(re.findall(r'^(?:FAIL|ERROR): (\w+)', out, re.M)))
        survived += not failing
        print(f'{name}: {len(failing)} failing -> {", ".join(failing) or "NONE (mutation survived!)"}')
    finally:
        open(full, 'wb').write(raw)
sys.exit(1 if survived else 0)
