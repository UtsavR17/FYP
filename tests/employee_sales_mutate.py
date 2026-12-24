"""
Task 70 mutation checks: break one sales page rule at a time, run test_employee_sales.py, report
the failing tests, then restore the file. Every mutation must make a test fail.

Run from the repo root:  venv/Scripts/python tests/employee_sales_mutate.py [i/n]
With i/n only that share of the mutations runs (use one copy of the repository per share).
"""
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.environ.get('REPO', os.path.dirname(HERE))
ROUTES = 'app/modules/employee_portal/sales_routes.py'
SALES = 'app/modules/employee_portal/sales.py'
GATE = 'app/modules/employee_portal/decorators.py'
SERVICES = 'app/modules/employee_portal/services.py'
T = 'app/templates/employee_portal/'

MUTATIONS = {
    'role check removed': (GATE, "        if not is_sales_staff():\n", "        if False:\n"),
    'any role name containing sales passes': (GATE, ".strip().lower() == SALES_ROLE\n", ".strip().lower().startswith(SALES_ROLE)\n"),
    'role name compared exactly': (GATE, "(profile.get('role_name') or '').strip().lower() == SALES_ROLE", "profile.get('role_name') == 'Sales'"),
    'shift check removed': (GATE, "        if not clocked_in:\n", "        if False:\n"),
    'failed shift check lets everyone in': (GATE,
        "            flash_error(SHIFT_CHECK_FAILED_MSG)\n            return redirect(url_for('employee_portal.dashboard'))\n",
        "            clocked_in = True\n"),
    'home buttons without a shift': (T + 'dashboard.html', "{% if ep_is_sales %}\n{% if open_shift %}", "{% if ep_is_sales %}\n{% if true %}"),
    'home buttons for every role': (T + 'dashboard.html', "{% if ep_is_sales %}", "{% if true %}"),
    'tab ignored': (SALES, ".eq('payment_status', status)", ""),
    'area ignored': (SALES, ".eq('sale_type', sale_type)", ""),
    'oldest sales first': (SALES, ".order('sale_id', desc=True)", ".order('sale_id')"),
    'cut list says nothing': (T + 'sales.html', "{% if sales | length >= shown %}", "{% if false %}"),
    'load failure shown as an empty list': (T + 'sales.html', "{% elif not failed %}", "{% else %}"),
    'bike load failure shown as no bikes': (T + 'sale_new_motorbikes.html', "{% elif not failed %}", "{% else %}"),
    'only the first page of parts': (SALES, "        if len(page) < READ_PAGE:\n", "        if True:\n"),
    'customer not required': (ROUTES, "        errors['customer'] = sl.CUSTOMER_REQUIRED\n", "        pass\n"),
    'bike not required': (ROUTES, "            errors['item'] = sl.BIKE_REQUIRED\n", "            pass\n"),
    'line problems ignored': (ROUTES, "            errors['item'] = problem\n", "            pass\n"),
    'zero accepted as a number': (SALES, "0 < int(text) < 2**31", "0 <= int(text) < 2**31"),
    'zero amount accepted': (SALES, "amount <= 0 or", "amount < 0 or"),
    'three decimals accepted': (SALES, " or amount != round(amount, 2)", ""),
    'quantity not checked': (SALES, "        if parse_id(quantity) is None:\n", "        if False:\n"),
    'line price not checked': (SALES, "        if parse_amount(price) is None:\n", "        if False:\n"),
    'line limit removed': (SALES, "    if len(data) > MAX_LINES:\n", "    if False:\n"),
    'extra line fields sent on': (SALES, "        lines.append({'stock_id'", "        lines.append({**line, 'stock_id'"),
    'refused sale loses its message': (ROUTES, "        if code in sl.SALE_ERRORS:\n", "        if False:\n"),
    'part not named in the message': (SALES, "    if code in DETAIL_CODES and", "    if False and"),
    'double sale has no message': (ROUTES, "        if code == 'DUPLICATE_SALE':\n", "        if False:\n"),
    'unclear sale answer is a success': (ROUTES, "    if sl.parse_id(sale_id) is None:\n", "    if False:\n"),
    'ended shift ignored on a sale': (ROUTES,
        "        if ended:\n            return ended\n        if code == 'DUPLICATE_SALE':\n", "        if code == 'DUPLICATE_SALE':\n"),
    'ended shift ignored on a payment': (ROUTES,
        "        if ended:\n            return ended\n        if code in sl.PAYMENT_ERRORS:\n", "        if code in sl.PAYMENT_ERRORS:\n"),
    'ended shift ignored on a new customer': (ROUTES, "        if code in sl.SHIFT_MESSAGES:\n            return jsonify", "        if False:\n            return jsonify"),
    'customer header not checked': (ROUTES, "    if request.headers.get('X-Requested-With') != 'XMLHttpRequest':\n", "    if False:\n"),
    'customer rules skipped': (ROUTES, "    if errors:\n        return jsonify", "    if False:\n        return jsonify"),
    'existing customer not offered': (ROUTES, "        if duplicate:\n", "        if False:\n"),
    'same email has no warning': (ROUTES, "    if result.get('email_in_use') is True:\n", "    if False:\n"),
    'search error hidden': (ROUTES, "        return jsonify({'error': sl.CUSTOMER_SEARCH_FAILED}), 500\n", "        rows = []\n"),
    'payment type not checked': (ROUTES, "    if form['type'] not in sl.TYPES:\n", "    if False:\n"),
    'payment method not checked': (ROUTES, "    if form['method'] not in sl.METHODS:\n", "    if False:\n"),
    'online payments allowed': (SALES, "METHODS = ('Cash', 'Card')", "METHODS = ('Cash', 'Card', 'Online')"),
    'payment amount not checked': (ROUTES, "    if amount is None:\n", "    if False:\n"),
    'balance shown not sent': (ROUTES, "sl.parse_amount(form['shown_balance'])", "None"),
    'refused payment loses its message': (ROUTES, "        if code in sl.PAYMENT_ERRORS:\n", "        if False:\n"),
    'stock refusal has no message': (ROUTES, "        if refusal:\n", "        if False:\n"),
    'stock refusal keeps the staff advice': (SALES, "    return text.split(STOCK_REFUSED_STAFF_ADVICE)[0]\n", "    return text\n"),
    'changed balance has no message': (ROUTES, "'BALANCE_CHANGED': sl.BALANCE_CHANGED_MSG", "'X': sl.BALANCE_CHANGED_MSG"),
    'paid sale has no message': (ROUTES, "'ALREADY_PAID': sl.ALREADY_PAID_MSG", "'X': sl.ALREADY_PAID_MSG"),
    'unclear payment answer is a success': (ROUTES, "    if left is None:\n        flash_warning(sl.PAYMENT_UNKNOWN_MSG)\n    elif", "    if"),
    'instalment offered first': (SALES, "        return (TYPE_FULL, TYPE_DEPOSIT)\n", "        return TYPES\n"),
    'online deposit not counted': (SALES, " or p.get('payment_method') == 'Online'", ""),
    'payment form on a paid sale': (T + 'sale_view.html', "{% if sale._open %}", "{% if true %}"),
    'missing sale shown': (ROUTES, "        if sale is None:\n", "        if False:\n"),
    'payment sent twice': (T + 'sale_view.html', "data-ep-once data-ep-confirm", "data-ep-confirm"),
    'bike sale sent twice': (T + 'sale_new_motorbikes.html', "data-ep-once data-ep-confirm", "data-ep-confirm"),
    'parts sale without a question': (T + 'sale_new_parts.html', "data-ep-once data-ep-confirm=", "data-ep-once data-x="),
    'changed bike price not said': (ROUTES, " and sl.plain_amount(bike['price']) != picked[1]:", " and False:"),
    'refusal lost with an empty list': (ROUTES, "    if not items:\n", "    if False:\n"),
    'long numbers crash': (SALES, " and len(text) <= 10", ""),
    'deep nesting crashes': (SALES, "except (ValueError, RecursionError):", "except ValueError:"),
    'a code missing from the list': (SERVICES, "'BIKE_UNAVAILABLE', 'BIKE_HELD',", "'BIKE_UNAVAILABLE',"),
}

share, shares = (int(x) for x in (sys.argv[1] if len(sys.argv) > 1 else '1/1').split('/'))
survived = 0
for name, (path, old, new) in list(MUTATIONS.items())[share - 1::shares]:
    full = os.path.join(REPO, path)
    raw = open(full, 'rb').read()
    src = raw.decode('utf-8')
    crlf = '\r\n' in src
    src = src.replace('\r\n', '\n')
    assert src.count(old) == 1, (name, src.count(old))
    mutated = src.replace(old, new)
    open(full, 'w', encoding='utf-8', newline='').write(mutated.replace('\n', '\r\n') if crlf else mutated)
    try:
        out = subprocess.run([sys.executable, '-W', 'ignore', os.path.join(HERE, 'test_employee_sales.py')],
                             capture_output=True, text=True, env=dict(os.environ, REPO=REPO)).stderr
        failing = sorted(set(re.findall(r'^(?:FAIL|ERROR): (\w+)', out, re.M)))
        survived += not failing
        print(f'{name}: {len(failing)} failing -> {", ".join(failing) or "NONE (mutation survived!)"}', flush=True)
    finally:
        open(full, 'wb').write(raw)
sys.exit(1 if survived else 0)
