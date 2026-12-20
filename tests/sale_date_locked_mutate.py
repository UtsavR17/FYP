"""
Sale date mutation checks (Task 61): break one rule at a time, run test_sale_date_locked.py,
report the failing tests, then restore the file. Every mutation must make at least one test fail.

Run from the repo root:  venv/Scripts/python tests/sale_date_locked_mutate.py
"""
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.environ.get('REPO', os.path.dirname(HERE))
ROUTES = 'app/modules/sale/routes.py'
FORM = 'app/templates/modules/sale/form.html'

# The UTC date, read through the same (test-frozen) clock as today_mauritius().
UTC_DATE = ("__import__('app.modules.online_order.routes', fromlist=['x']).datetime"
            ".now(__import__('datetime').timezone.utc).date().isoformat()")

MUTATIONS = {
    # How the date is produced
    'UTC date instead of the Mauritius date': (ROUTES,
        "    return today_mauritius().isoformat()\n",
        f"    return {UTC_DATE}\n"),
    'server local date on the empty form': (ROUTES,
        "        form_data = {'SaleDate': _server_sale_date()}\n",
        "        form_data = {'SaleDate': __import__('datetime').date.today().isoformat()}\n"),
    # Create ignores the posted date
    'posted date kept on create': (ROUTES,
        "        form_data['SaleDate'] = _server_sale_date()\n",
        ""),
    'posted date wins on create': (ROUTES,
        "        form_data['SaleDate'] = _server_sale_date()\n",
        "        form_data.setdefault('SaleDate', _server_sale_date())\n"),
    'motorcycle sale takes the posted date': (ROUTES,
        "        sale_date   = form_data['SaleDate']\n",
        "        sale_date   = request.form.get('SaleDate') or form_data['SaleDate']\n"),
    'spare part sale takes the posted date': (ROUTES,
        "    sale_date = form_data['SaleDate']\n\n    employee_id",
        "    sale_date = request.form.get('SaleDate') or form_data['SaleDate']\n\n    employee_id"),
    # Set explicitly, not left to a database default
    'insert leaves the date to the database': (ROUTES,
        "                    'SaleDate':            sale_date,\n",
        ""),
    'database function gets no date': (ROUTES,
        "            'p_sale_date':   sale_date,\n",
        "            'p_sale_date':   None,\n"),
    # Edit keeps the stored date
    'edit writes the posted date': (ROUTES,
        "                    'Employee_EmployeeID': employee_id,\n                    'TotalAmount':         total_amount,\n"
        "                }).eq('SaleID', sale_id)",
        "                    'Employee_EmployeeID': employee_id,\n                    'SaleDate': request.form.get('SaleDate'),\n"
        "                    'TotalAmount':         total_amount,\n                }).eq('SaleID', sale_id)"),
    'edit moves the date to today': (ROUTES,
        "                    'Employee_EmployeeID': employee_id,\n                    'TotalAmount':         total_amount,\n"
        "                }).eq('SaleID', sale_id)",
        "                    'Employee_EmployeeID': employee_id,\n                    'SaleDate': _server_sale_date(),\n"
        "                    'TotalAmount':         total_amount,\n                }).eq('SaleID', sale_id)"),
    'edit shows the posted date again': (ROUTES,
        "        form_data['SaleDate'] = record.get('SaleDate')\n",
        "        form_data.setdefault('SaleDate', record.get('SaleDate'))\n"),
    # The locked field
    'date field posted with the form': (FORM,
        '<input type="date" class="form-control" id="SaleDate"\n',
        '<input type="date" class="form-control" id="SaleDate" name="SaleDate"\n'),
    'date field editable': (FORM,
        'disabled aria-describedby="SaleDate-help">', 'aria-describedby="SaleDate-help">'),
    'stored timestamp not cut to a date': (FORM,
        "((form_data.get('SaleDate') or '')|string)[:10]", "((form_data.get('SaleDate') or '')|string)"),
    'create hint removed': (FORM,
        "{% else %}Set automatically to today's date (Mauritius time). It cannot be changed.{% endif %}",
        "{% else %}The date the sale was completed.{% endif %}"),
    'edit hint removed': (FORM,
        "{% if is_edit %}Set automatically when the sale was recorded. It cannot be changed.",
        "{% if is_edit %}The date the sale was completed."),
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
        out = subprocess.run([sys.executable, '-W', 'ignore', os.path.join(HERE, 'test_sale_date_locked.py')],
                             capture_output=True, text=True, env=env).stderr
        failing = sorted(set(re.findall(r'^(?:FAIL|ERROR): (\w+)', out, re.M)))
        survived += not failing
        print(f'{name}: {len(failing)} failing -> {", ".join(failing) or "NONE (mutation survived!)"}')
    finally:
        open(full, 'wb').write(raw)
sys.exit(1 if survived else 0)
