"""
Sale spare-part mutation checks (Sales Spare Parts, Stage 4): break one rule at a time, run
test_sale_spare_parts.py, report the failing tests, then restore the file. Every mutation must
make at least one test fail.

Run from the repo root:  venv/Scripts/python tests/sale_spare_parts_mutate.py
"""
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.environ.get('REPO', os.path.dirname(HERE))
ROUTES = 'app/modules/sale/routes.py'
FORM = 'app/templates/modules/sale/form.html'
BASE = 'app/templates/layout/base.html'
JS = 'app/static/js/sale_form.js'
AUTH = 'app/auth/decorators.py'

MUTATIONS = {
    # GET /sales/parts
    'database stock filter removed': (ROUTES,
        "        .gt('QOH', 0)\n",
        ""),
    'Python stock filter removed': (ROUTES,
        "             and (_strict_int(s.get('QOH')) or 0) > 0\n",
        ""),
    'Python category filter removed': (ROUTES,
        "             if s.get('Spare_Parts_SP_id') in names\n             and",
        "             if"),
    'parts not sorted': (ROUTES,
        "    items.sort(key=lambda i: (norm(i['part_name']), norm(i['brand']), norm(i['size']), i['stock_id']))\n",
        ""),
    'zero or negative category accepted': (ROUTES,
        "    if category_id is None or category_id <= 0:\n        return jsonify({'error': CATEGORY_INVALID_MSG}), 400\n",
        "    if category_id is None:\n        return jsonify({'error': CATEGORY_INVALID_MSG}), 400\n"),
    'brand missing from the label': (ROUTES,
        "        label += f' ({str(brand).strip()})'\n",
        "        label += ''\n"),
    'stock warranty not used': (ROUTES,
        "            'warranty': max(0, _strict_int(s.get('Warranty')) or 0),\n",
        "            'warranty': 0,\n"),
    # Create: type, token, validation
    'sale type not required': (ROUTES,
        "            errors['SaleType'] = SALE_TYPE_REQUIRED_MSG\n",
        "            pass\n"),
    'wrong spare-part type value': (ROUTES,
        "        if sale_type == SALE_TYPE_PARTS:\n",
        "        if sale_type == 'Spare Parts':\n"),
    'form token not checked': (ROUTES,
        "    if not posted_token or posted_token != session_token:\n",
        "    if False:\n"),
    'form token reusable': (ROUTES,
        "    session_token = session.pop(SALE_FORM_TOKEN_KEY, None)\n",
        "    session_token = session.get(SALE_FORM_TOKEN_KEY)\n"),
    'token not cleared on logout': (AUTH,
        "                      'sale_form_token', AUTH_CHECKED_KEY)\n",
        "                      AUTH_CHECKED_KEY)\n"),
    'customer not checked': (ROUTES,
        "    if customer_error:\n        errors['Customer_CustomerID'] = customer_error\n        if customer_id is None:\n            form_data['Customer_CustomerID'] = ''\n\n    sale_date = form_data",
        "    if False:\n        errors['Customer_CustomerID'] = customer_error\n        if customer_id is None:\n            form_data['Customer_CustomerID'] = ''\n\n    sale_date = form_data"),
    'salesperson not checked': (ROUTES,
        "        return None, 'Invalid salesperson selection.'\n    if employee_id not in {eid for eid, _ in employee_options}:\n",
        "        return None, 'Invalid salesperson selection.'\n    if False:\n"),
    '51 lines accepted': (ROUTES,
        "    if len(data) > MAX_SALE_LINES:\n",
        "    if len(data) > MAX_SALE_LINES + 1:\n"),
    'quantity 0 accepted': (ROUTES,
        "        if quantity is None or quantity < 1:\n",
        "        if quantity is None or quantity < 0:\n"),
    'warranty above 120 accepted': (ROUTES,
        "        if warranty is None or not 0 <= warranty <= MAX_WARRANTY_MONTHS:\n",
        "        if warranty is None or not 0 <= warranty:\n"),
    'duplicate parts accepted': (ROUTES,
        "        if stock_id in seen:\n",
        "        if False:\n"),
    'booleans read as numbers': (ROUTES,
        "    if isinstance(value, bool):\n        return None\n    if isinstance(value, int):\n",
        "    if isinstance(value, int):\n"),
    'infinite price accepted': (ROUTES,
        "    return price if math.isfinite(price) and price >= 0 else None\n",
        "    return price if price >= 0 else None\n"),
    'rows not kept after a refusal': (ROUTES,
        "    if errors:\n        return errors, selected_customer, json.dumps(preserved)\n",
        "    if errors:\n        return errors, selected_customer, '[]'\n"),
    # The database call
    'a total is sent': (ROUTES,
        "            'p_items':       items,\n",
        "            'p_items':       items,\n            'p_total':       0,\n"),
    'stock updated from Python': (ROUTES,
        "    sale_id = _rpc_sale_id(result.data)\n",
        "    supabase.table('Stock').update({'QOH': 0}).eq('Stock_ID', items[0]['stock_id']).execute()\n"
        "    sale_id = _rpc_sale_id(result.data)\n"),
    'raw error shown': (ROUTES,
        "            return message.strip()\n",
        "            return str(error)\n"),
    'unknown outcome shows the exception': (ROUTES,
        "    return PARTS_SAVE_UNKNOWN_MSG\n",
        "    return str(error)\n"),
    'prices not refreshed': (ROUTES,
        "        if _is_price_change(message) and _refresh_prices(preserved):\n",
        "        if False:\n"),
    'old price not kept': (ROUTES,
        "            line['price_was'] = old\n",
        "            pass\n"),
    'sale id not checked': (ROUTES,
        "    return sale_id if sale_id and sale_id > 0 else None\n",
        "    return sale_id\n"),
    'success goes to the sale view': (ROUTES,
        "    return redirect(url_for('payment.create', sale=sale_id))\n",
        "    return redirect(url_for('sale.view', sale_id=sale_id))\n"),
    # Bike options and em dashes
    'VIN not selected': (ROUTES,
        "            .select('NB_ID, Year, Model_Model_No, Status, Price, Color_Color, VIN')\n",
        "            .select('NB_ID, Year, Model_Model_No, Status, Price, Color_Color')\n"),
    'price missing from the bike option': (ROUTES,
        "    return f\"{_bike_label_from_row(b, model_lookup)} - {price_text} - VIN {vin or 'not recorded'}\"\n",
        "    return f\"{_bike_label_from_row(b, model_lookup)} - VIN {vin or 'not recorded'}\"\n"),
    'em dash back in the bike placeholder': (FORM,
        "                    empty_label = '- Select an Available Motorbike -'\n",
        "                    empty_label = '\u2014 Select an Available Motorbike \u2014'\n"),
    'em dash back in the page title': (BASE,
        "{% endblock %} - Motorbike Admin</title>",
        "{% endblock %} \u2014 Motorbike Admin</title>"),
    # Template and script
    'first type preselected': (FORM,
        "                           {% if sale_type == value %}checked{% endif %} required>\n",
        "                           {% if loop.first %}checked{% endif %} required>\n"),
    'spare-part lines always shown': (FORM,
        "             {% if sale_type != 'Spare Part' %}hidden{% endif %}>\n",
        "             >\n"),
    'part chosen elsewhere not disabled': (JS,
        "                option.disabled = option.value !== '' && !!taken[option.value];\n",
        "                option.disabled = false;\n"),
    'quantity above stock allowed': (JS,
        "        if (row.part && qty > row.part.qoh) {\n",
        "        if (false) {\n"),
    'save not disabled while loading': (JS,
        "        if (submitBtn) submitBtn.disabled = currentType() === PARTS_TYPE && pending > 0;\n",
        "        if (submitBtn) submitBtn.disabled = false;\n"),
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
        out = subprocess.run([sys.executable, '-W', 'ignore', os.path.join(HERE, 'test_sale_spare_parts.py')],
                             capture_output=True, text=True, env=env).stderr
        failing = sorted(set(re.findall(r'^(?:FAIL|ERROR): (\w+)', out, re.M)))
        survived += not failing
        print(f'{name}: {len(failing)} failing -> {", ".join(failing) or "NONE (mutation survived!)"}')
    finally:
        open(full, 'wb').write(raw)
sys.exit(1 if survived else 0)
