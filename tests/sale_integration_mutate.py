"""
Sale integration mutation checks (Sales Spare Parts, Stage 5): break one rule at a time, run
test_sale_integration.py, report the failing tests, then restore the file. Every mutation must
make at least one test fail.

Run from the repo root:  venv/Scripts/python tests/sale_integration_mutate.py
"""
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.environ.get('REPO', os.path.dirname(HERE))
PAY = 'app/modules/payment/routes.py'
PAY_FORM = 'app/templates/modules/payment/form.html'
SALE = 'app/modules/sale/routes.py'
VIEW = 'app/templates/modules/sale/view.html'
LIST = 'app/templates/modules/sale/list.html'
DASH = 'app/dashboard/routes.py'

MUTATIONS = {
    # Payment: the stock trigger's refusal
    'refusal not caught on create': (PAY,
        "                elif refusal:\n                    # Short stock on a spare-part sale",
        "                elif False:\n                    # Short stock on a spare-part sale"),
    'refusal not caught on edit': (PAY,
        "                elif refusal:\n                    # Moved onto a spare-part sale",
        "                elif False:\n                    # Moved onto a spare-part sale"),
    # Payment: the payment_sale_limit trigger's refusal
    'overpaid refusal not caught on create': (PAY,
        "                if overpaid:\n                    errors['AmountPaid'] = overpaid\n                elif refusal:\n                    # Short",
        "                if False:\n                    errors['AmountPaid'] = overpaid\n                elif refusal:\n                    # Short"),
    'overpaid refusal not caught on edit': (PAY,
        "                if overpaid:\n                    errors['AmountPaid'] = overpaid\n                elif refusal:\n                    # Moved",
        "                if False:\n                    errors['AmountPaid'] = overpaid\n                elif refusal:\n                    # Moved"),
    'overpaid code matched anywhere': (PAY,
        "OVERPAID_ERRORS.get((message if isinstance(message, str) else str(error)).strip())",
        "next((v for k, v in OVERPAID_ERRORS.items() if k in str(message or error)), None)"),
    'appointment refusal not known': (PAY,
        ", 'APPOINTMENT_OVERPAID': 'appointment'}", "}"),
    'appointment refusal speaks of a sale': (PAY,
        "'APPOINTMENT_OVERPAID': 'appointment'}", "'APPOINTMENT_OVERPAID': 'sale'}"),
    'amount left not said': (PAY,
        "OVERPAID_MSG.format(noun=noun, detail=detail)", "OVERPAID_MSG.format(noun=noun, detail='')"),
    'no advice after a refusal': (PAY,
        "the trigger cancelled the payment.\n                    flash_error(refusal)\n"
        "                    flash_warning(STOCK_REFUSED_ADVICE.format(sale=parsed.get('Sale_SaleID')))\n",
        "the trigger cancelled the payment.\n                    flash_error(refusal)\n"),
    'prefix accepted anywhere': (PAY,
        "    return message if message.startswith(STOCK_REFUSED_PREFIX) else None\n",
        "    return message if STOCK_REFUSED_PREFIX in message else None\n"),
    'refusal read from the raw error': (PAY,
        "    message = getattr(error, 'message', None)\n    if not isinstance(message, str):\n"
        "        message = str(error)\n    message = message.strip()\n    return message if",
        "    message = str(error).strip()\n    return message if"),
    # Payment: context of a spare-part sale
    'bike fields on a spare-part sale': (PAY,
        "        context['items_text'] = items['text']\n        return context\n",
        "        context['items_text'] = items['text']\n"),
    'no items summary': (PAY,
        "    if context['sale_type'] == SPARE_PART_SALE:\n",
        "    if False:\n"),
    'sale type not selected': (PAY,
        "        .select('SaleID, Customer_CustomerID, New_MotorBike_NB_ID, SaleDate, TotalAmount, SaleType')\n",
        "        .select('SaleID, Customer_CustomerID, New_MotorBike_NB_ID, SaleDate, TotalAmount')\n"),
    'every description shown': (PAY,
        "for r in rows[:ITEMS_SHOWN]]\n",
        "for r in rows]\n"),
    'remaining lines not counted': (PAY,
        "        text += f' and {len(rows) - ITEMS_SHOWN} more'\n",
        "        pass\n"),
    'units counted as lines': (PAY,
        "    units = sum(int(r.get('Quantity') or 0) for r in rows)\n",
        "    units = len(rows)\n"),
    'items row always hidden': (PAY_FORM,
        "class=\"payment-context-wide\" {% if not parts_sale %}hidden{% endif %}>",
        "class=\"payment-context-wide\" hidden>"),
    'bike row shown for spare parts': (PAY_FORM,
        "<div data-ctx-group=\"Motorcycle\" {% if parts_sale %}hidden{% endif %}><dt>Motorbike</dt>",
        "<div data-ctx-group=\"Motorcycle\" ><dt>Motorbike</dt>"),
    'card rows not switched by the script': (PAY_FORM,
        "            el.hidden = el.dataset.ctxGroup !== saleType;\n",
        "            el.hidden = false;\n"),
    # Sale view and edit
    'spare-part edit allowed': (SALE,
        "    if _is_parts_sale(record):\n        flash_error(PARTS_EDIT_BLOCKED_MSG)\n",
        "    if False:\n        flash_error(PARTS_EDIT_BLOCKED_MSG)\n"),
    'Edit button on a spare-part sale': (VIEW,
        "        {% if not is_parts %}\n        <a href=\"{{ url_for('sale.edit', sale_id=sale_id) }}\"",
        "        {% if true %}\n        <a href=\"{{ url_for('sale.edit', sale_id=sale_id) }}\""),
    'stock status inverted': (SALE,
        "(STOCK_DONE_TEXT if record.get('StockDeducted') else STOCK_PENDING_TEXT)",
        "(STOCK_PENDING_TEXT if record.get('StockDeducted') else STOCK_DONE_TEXT)"),
    'line total ignores the quantity': (SALE,
        "        row['_line_total'] = round(int(row.get('Quantity') or 0) * float(row.get('UnitPrice') or 0), 2)\n",
        "        row['_line_total'] = round(float(row.get('UnitPrice') or 0), 2)\n"),
    'view never loads the items': (SALE,
        "    if is_parts:\n        try:\n            items, items_total = _sale_items(sale_id)\n",
        "    if False:\n        try:\n            items, items_total = _sale_items(sale_id)\n"),
    # Sales list
    'no item counts on the list': (SALE,
        "    _label_parts_sales(pagination['records'])\n",
        ""),
    'items loaded for every sale': (SALE,
        "    _label_parts_sales(pagination['records'])\n",
        "    _label_parts_sales(all_records)\n"),
    'type filter ignored': (SALE,
        "    if type_filter:\n        all_records = [r for r in all_records if _sale_type(r) == type_filter]\n",
        "    if False:\n        all_records = [r for r in all_records if _sale_type(r) == type_filter]\n"),
    'missing type not read as Motorcycle': (SALE,
        "    return (record or {}).get('SaleType') or SALE_TYPE_MOTORCYCLE\n",
        "    return (record or {}).get('SaleType')\n"),
    'unknown type kept': (SALE,
        "    if type_filter not in (SALE_TYPE_MOTORCYCLE, SALE_TYPE_PARTS):\n        type_filter = ''\n",
        "    if False:\n        type_filter = ''\n"),
    'pages drop the type': (LIST,
        "search_query, params={'type': type_filter or None}) }}",
        "search_query) }}"),
    'spare parts not searchable': (SALE,
        "        sale['_bike_label'] = PARTS_LABEL if _is_parts_sale(sale) else bike_lookup.get(\n",
        "        sale['_bike_label'] = bike_lookup.get(\n"),
    # Delete
    'spare-part delete bypasses the function': (SALE,
        "    if _is_parts_sale(record):\n        return _delete_spare_part_sale(sale_id)\n",
        "    if False:\n        return _delete_spare_part_sale(sale_id)\n"),
    'database message hidden on delete': (SALE,
        "                flash_error(message.strip())\n",
        "                flash_error(PARTS_DELETE_FAILED_MSG)\n"),
    'other success message': (SALE,
        "    flash_success(PARTS_DELETED_MSG)\n",
        "    flash_success(f'Sale {sale_id} was deleted.')\n"),
    'unloaded sale still deleted': (SALE,
        "    if not record:\n        flash_error(SALE_LOAD_FAILED_MSG)\n        return redirect(url_for('sale.index'))\n",
        "    record = record or {}\n"),
    'load failure shown as a delete failure': (SALE,
        "        flash_error(SALE_LOAD_FAILED_MSG)\n",
        "        flash_error(PARTS_DELETE_FAILED_MSG)\n"),
    # Dashboard
    'spare-part sales counted as motorcycle': (DASH,
        "        if sale.get('SaleType') == 'Spare Part':\n",
        "        if False:\n"),
    'dashboard type not selected': (DASH,
        "            .select('SaleID, SaleDate, TotalAmount, SaleType')\n",
        "            .select('SaleID, SaleDate, TotalAmount')\n"),
    'old tile text': (DASH,
        "                     'Manage motorbike and spare part sales'),\n",
        "                     'Manage motorbike sales records'),\n"),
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
        out = subprocess.run([sys.executable, '-W', 'ignore', os.path.join(HERE, 'test_sale_integration.py')],
                             capture_output=True, text=True, env=env).stderr
        failing = sorted(set(re.findall(r'^(?:FAIL|ERROR): (\w+)', out, re.M)))
        survived += not failing
        print(f'{name}: {len(failing)} failing -> {", ".join(failing) or "NONE (mutation survived!)"}')
    finally:
        open(full, 'wb').write(raw)
sys.exit(1 if survived else 0)
