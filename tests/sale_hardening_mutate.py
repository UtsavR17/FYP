"""
Sale hardening mutation checks (Sales Spare Parts, Stage 1): break one rule at a time, run
test_sale_hardening.py, report the failing tests, then restore the file. Every mutation must make
at least one test fail.

Run from the repo root:  venv/Scripts/python tests/sale_hardening_mutate.py
"""
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.environ.get('REPO', os.path.dirname(HERE))
ROUTES = 'app/modules/sale/routes.py'
VALIDATION = 'app/utils/customer_validation.py'
CUSTOMER = 'app/modules/customer/routes.py'
STOCK = 'app/modules/stock/routes.py'

MUTATIONS = {
    'stray pydantic import restored': (ROUTES,
        "from flask import render_template, request, redirect, url_for\n",
        "from pydantic_core.core_schema import ExpectedSerializationTypes\n"
        "from flask import render_template, request, redirect, url_for\n"),
    'any bike status accepted': (ROUTES,
        "    if rows and rows[0].get('Status') == 'Available':\n",
        "    if rows:\n"),
    'bike in another sale gets the generic message': (ROUTES,
        "        if held:\n            return BIKE_ALREADY_SOLD_MSG\n",
        "        if held:\n            return BIKE_UNAVAILABLE_MSG\n"),
    'create skips the bike check': (ROUTES,
        "        bike_check_failed = False\n        if not errors:\n",
        "        bike_check_failed = False\n        if False:\n"),
    'create inserts after a failed check': (ROUTES,
        "        if not errors and not bike_check_failed:\n            try:\n"
        "                result = supabase.table('Sale').insert({\n",
        "        if not errors:\n            try:\n"
        "                result = supabase.table('Sale').insert({\n"),
    'edit rechecks an unchanged bike': (ROUTES,
        "        if not errors and not bike_locked and nb_id != original_nb_id:\n",
        "        if not errors and not bike_locked:\n"),
    'edit skips the bike check': (ROUTES,
        "        if not errors and not bike_locked and nb_id != original_nb_id:\n",
        "        if False:\n"),
    'edit updates after a failed check': (ROUTES,
        "        if not errors and not bike_check_failed:\n            try:\n"
        "                supabase.table('Sale').update({\n",
        "        if not errors:\n            try:\n"
        "                supabase.table('Sale').update({\n"),
    'bike status always reported as updated': (ROUTES,
        "    return bool(result.data)\n",
        "    return True\n"),
    'bike status error reported as success': (ROUTES,
        "    except Exception:\n        return False\n    return bool(result.data)\n",
        "    except Exception:\n        return True\n    return bool(result.data)\n"),
    'no rollback when the bike stays Available': (ROUTES,
        "                if not _set_bike_status(nb_id, 'Sold'):\n",
        "                if not _set_bike_status(nb_id, 'Sold') and False:\n"),
    'rollback does not delete the sale': (ROUTES,
        "        query.execute()\n        return True\n",
        "        return True\n"),
    'insert race message removed': (ROUTES,
        "            except _SaleRolledBack:\n                pass\n            except Exception as e:\n"
        "                error_msg = str(e)\n"
        "                if 'duplicate' in error_msg.lower() or 'unique' in error_msg.lower():\n",
        "            except _SaleRolledBack:\n                pass\n            except Exception as e:\n"
        "                error_msg = str(e)\n"
        "                if False:\n"),
    'email format no longer checked': (VALIDATION,
        "    elif not is_valid_email(values['Email']):\n",
        "    elif False:\n"),
    'town limit loosened': (VALIDATION,
        "    elif len(values['Town']) > 60:\n",
        "    elif len(values['Town']) > 61:\n"),
    'town no longer required': (VALIDATION,
        "'Email', 'Street', 'Town', 'NIC')\n",
        "'Email', 'Street', 'NIC')\n"),
    'blank optional fields stored as empty text': (VALIDATION,
        "        cleaned[f] = cleaned[f] or None\n",
        "        cleaned[f] = cleaned[f]\n"),
    'values no longer trimmed': (VALIDATION,
        "    return str(value).strip()\n",
        "    return str(value)\n"),
    'customer create saves the raw form': (CUSTOMER,
        "supabase.table('Customer').insert(cleaned).execute()",
        "supabase.table('Customer').insert(form_data).execute()"),
    'customer edit saves the raw form': (CUSTOMER,
        "supabase.table('Customer').update(cleaned).eq('CustomerID', customer_id).execute()",
        "supabase.table('Customer').update(form_data).eq('CustomerID', customer_id).execute()"),
    'stock delete message without sales': (STOCK,
        "purchase order, appointment or sale records",
        "purchase order or appointment records"),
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
        out = subprocess.run([sys.executable, '-W', 'ignore', os.path.join(HERE, 'test_sale_hardening.py')],
                             capture_output=True, text=True, env=env).stderr
        failing = sorted(set(re.findall(r'^(?:FAIL|ERROR): (\w+)', out, re.M)))
        survived += not failing
        print(f'{name}: {len(failing)} failing -> {", ".join(failing) or "NONE (mutation survived!)"}')
    finally:
        open(full, 'wb').write(raw)
sys.exit(1 if survived else 0)
