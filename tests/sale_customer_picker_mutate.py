"""
Sale customer picker mutation checks (Sales Spare Parts, Stage 3): break one rule at a time, run
test_sale_customer_picker.py, report the failing tests, then restore the file. Every mutation must
make at least one test fail.

Run from the repo root:  venv/Scripts/python tests/sale_customer_picker_mutate.py
"""
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.environ.get('REPO', os.path.dirname(HERE))
ROUTES = 'app/modules/sale/routes.py'
FORM = 'app/templates/modules/sale/form.html'
JS = 'app/static/js/sale_form.js'

MUTATIONS = {
    'one character is enough to search': (ROUTES,
        "CUSTOMER_SEARCH_MIN = 2\n",
        "CUSTOMER_SEARCH_MIN = 1\n"),
    'filter characters kept': (ROUTES,
        "CUSTOMER_SEARCH_STRIP = str.maketrans('', '', ',()%*\"\\\\')\n",
        "CUSTOMER_SEARCH_STRIP = str.maketrans('', '', '')\n"),
    'only the first word is matched': (ROUTES,
        "    matches = [r for r in rows if all(t in haystack(r) for t in tokens)]\n",
        "    matches = [r for r in rows if all(t in haystack(r) for t in tokens[:1])]\n"),
    'no Python-side filter': (ROUTES,
        "    matches = [r for r in rows if all(t in haystack(r) for t in tokens)]\n",
        "    matches = rows\n"),
    'more than twenty results': (ROUTES,
        "    return [_customer_json(r) for r in matches[:CUSTOMER_SEARCH_LIMIT]]\n",
        "    return [_customer_json(r) for r in matches]\n"),
    'database filter on the last word': (ROUTES,
        "    pattern = f'*{tokens[0]}*'\n",
        "    pattern = f'*{tokens[-1]}*'\n"),
    'NIC not in the database filter': (ROUTES,
        "             f'NIC.ilike.{pattern},PhoneNumber.ilike.{pattern}')\n",
        "             f'PhoneNumber.ilike.{pattern}')\n"),
    'not ordered by last name': (ROUTES,
        "        .order('LastName')\n        .order('FirstName')\n        .limit(CUSTOMER_SEARCH_LIMIT",
        "        .order('FirstName')\n        .limit(CUSTOMER_SEARCH_LIMIT"),
    'same row count for several words': (ROUTES,
        "        .limit(CUSTOMER_SEARCH_LIMIT if len(tokens) == 1 else CUSTOMER_SEARCH_FETCH)\n",
        "        .limit(CUSTOMER_SEARCH_LIMIT)\n"),
    'every column read for the picker': (ROUTES,
        "CUSTOMER_PICK_COLUMNS = 'CustomerID, FirstName, LastName, NIC, PhoneNumber'\n",
        "CUSTOMER_PICK_COLUMNS = '*'\n"),
    'picker entry leaks the email': (ROUTES,
        "        'phone': phone,\n    }\n",
        "        'phone': phone,\n        'email': row.get('Email'),\n    }\n"),
    'quick-add header not required': (ROUTES,
        "    if request.headers.get(QUICK_ADD_HEADER) != QUICK_ADD_HEADER_VALUE:\n",
        "    if False:\n"),
    'quick-add skips validation': (ROUTES,
        "    cleaned, errors = validate_customer(data)\n    if errors:\n"
        "        return jsonify({'ok': False, 'errors': errors}), 400\n",
        "    cleaned, errors = validate_customer(data)\n    if False:\n"
        "        return jsonify({'ok': False, 'errors': errors}), 400\n"),
    'quick-add validation errors not 400': (ROUTES,
        "        return jsonify({'ok': False, 'errors': errors}), 400\n",
        "        return jsonify({'ok': False, 'errors': errors})\n"),
    'duplicate check removed': (ROUTES,
        "    if duplicate:\n        return jsonify({'ok': False, 'duplicate': duplicate}), 409\n\n",
        "    if False:\n        return jsonify({'ok': False, 'duplicate': duplicate}), 409\n\n"),
    'phone duplicates not checked': (ROUTES,
        "    for field, value in (('NIC', nic), ('PhoneNumber', phone)):\n",
        "    for field, value in (('NIC', nic),):\n"),
    'duplicate check failure ignored': (ROUTES,
        "    except Exception:\n        return jsonify({'ok': False, 'errors': {'form': DUPLICATE_CHECK_FAILED_MSG}}), 500\n",
        "    except Exception:\n        duplicate = None\n"),
    'email warning removed': (ROUTES,
        "    if email_in_use:\n        body['warning'] = CUSTOMER_EMAIL_WARNING\n",
        "    if False:\n        body['warning'] = CUSTOMER_EMAIL_WARNING\n"),
    'email compared case-sensitively': (ROUTES,
        "    return any(norm(r.get('Email')) == norm(email) for r in rows)\n",
        "    return any(r.get('Email') == email for r in rows)\n"),
    'race fallback does not look up the customer': (ROUTES,
        "            if duplicate:\n                return jsonify({'ok': False, 'duplicate': duplicate}), 409\n"
        "            field = _duplicate_field_from_error(error_text)\n",
        "            if False:\n                return jsonify({'ok': False, 'duplicate': duplicate}), 409\n"
        "            field = _duplicate_field_from_error(error_text)\n"),
    'race fallback does not name the field': (ROUTES,
        "            if field:\n                return jsonify({'ok': False, 'errors': {field: DUPLICATE_FIELD_MSGS[field]}}), 409\n",
        "            if False:\n                return jsonify({'ok': False, 'errors': {field: DUPLICATE_FIELD_MSGS[field]}}), 409\n"),
    'unknown customer accepted on the sale': (ROUTES,
        "    if entry is None:\n        return None, None, CUSTOMER_INVALID_MSG\n",
        "    if False:\n        return None, None, CUSTOMER_INVALID_MSG\n"),
    'customer check failure ignored': (ROUTES,
        "    except Exception:\n        return customer_id, None, CUSTOMER_CHECK_FAILED_MSG\n",
        "    except Exception:\n        return customer_id, None, None\n"),
    'unknown customer id kept in the form': (ROUTES,
        "                form_data['Customer_CustomerID'] = ''\n\n        nb_id = None\n        if not nb_id_raw:\n",
        "                pass\n\n        nb_id = None\n        if not nb_id_raw:\n"),
    'edit does not preselect the customer': (ROUTES,
        "            selected_customer = _selected_customer(record['Customer_CustomerID'])\n",
        "            selected_customer = None\n"),
    'picker shows nothing without a readable customer': (FORM,
        "                        {%- elif picked_id %}Selected: Customer {{ picked_id }}\n",
        "                        {%- elif False %}Selected: Customer {{ picked_id }}\n"),
    'script not loaded': (FORM,
        "<script src=\"{{ url_for('static', filename='js/sale_form.js') }}\"></script>\n",
        "\n"),
    'quick-add modal inside the sale form': (FORM,
        "        </div>\n\n    </form>\n</div>\n",
        "        </div>\n\n<div id=\"quickAddCustomerForm\"></div>\n    </form>\n</div>\n"),
    'debounce changed': (JS,
        "    var DEBOUNCE_MS = 250;\n",
        "    var DEBOUNCE_MS = 0;\n"),
    'stale results not ignored': (JS,
        "                if (seq !== requestSeq) return;          // a newer search is on its way\n",
        "\n"),
    'quick-add without the script header': (JS,
        "                'X-Requested-With': 'XMLHttpRequest'\n",
        "                'X-Custom': 'none'\n"),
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
        out = subprocess.run([sys.executable, '-W', 'ignore', os.path.join(HERE, 'test_sale_customer_picker.py')],
                             capture_output=True, text=True, env=env).stderr
        failing = sorted(set(re.findall(r'^(?:FAIL|ERROR): (\w+)', out, re.M)))
        survived += not failing
        print(f'{name}: {len(failing)} failing -> {", ".join(failing) or "NONE (mutation survived!)"}')
    finally:
        open(full, 'wb').write(raw)
sys.exit(1 if survived else 0)
