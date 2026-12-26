"""
Mutation checks of the parts page in the Employee Portal: break one rule at a time, run
test_employee_job_parts.py, report the failing tests, then restore the file. Every mutation must
make a test fail.

Run from the repo root:  venv/Scripts/python tests/employee_job_parts_mutate.py [i/n]
With i/n only that share of the mutations runs (use one copy of the repository per share).
"""
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.environ.get('REPO', os.path.dirname(HERE))
ROUTES = 'app/modules/employee_portal/routes.py'
PARTS = 'app/modules/employee_portal/job_parts.py'
SERVICES = 'app/modules/employee_portal/services.py'
T = 'app/templates/employee_portal/'

MUTATIONS = {
    'page open to every role': (ROUTES, "parts')\n@employee_login_required\n@mechanic_required\n", "parts')\n@employee_login_required\n"),
    'adding open to every role': (ROUTES, "parts', methods=['POST'])\n@employee_login_required\n@mechanic_required\n", "parts', methods=['POST'])\n@employee_login_required\n"),
    'job of somebody else shown': (PARTS, ".eq('appointment_id', appointment_id)\n            .limit(1)", ".limit(1)"),
    'parts of every job shown': (PARTS, ".eq('appointment_id', appointment_id)\n            .order", ".order"),
    'pending jobs count as open': (PARTS, "('Confirmed', 'In Progress')", "('Pending', 'Confirmed', 'In Progress')"),
    'form on a closed job': (ROUTES, "    is_open = job.get('status') in jp.OPEN_STATUSES\n", "    is_open = True\n"),
    'quantity on the job not sent': (PARTS, "on_job.get(row['stock_id'], 0)", "0"),
    'part not checked': (PARTS, "        errors['part'] = PART_REQUIRED\n", "        pass\n"),
    'quantity not checked': (PARTS, "        errors['quantity'] = QUANTITY_MSG\n", "        pass\n"),
    'no highest quantity': (PARTS, " or quantity > MAX_QUANTITY", ""),
    'number of parts left not said': (PARTS, "        message = detail.strip()\n", "        pass\n"),
    'form errors lost': (ROUTES, "        if code in jp.FORM_ERRORS:\n", "        if False:\n"),
    'job errors lost when adding': (ROUTES, "        if code in jp.LEAVE_ERRORS:\n            flash_error(jp.LEAVE_ERRORS[code])\n            return redirect(url_for('employee_portal.jobs'))\n        if code in jp.FORM", "        if code in jp.FORM"),
    'job errors lost when removing': (ROUTES, "        if code in jp.LEAVE_ERRORS:\n            flash_error(jp.LEAVE_ERRORS[code])\n            return redirect(url_for('employee_portal.jobs'))\n        if code in jp.REMOVE", "        if code in jp.REMOVE"),
    'removal open to every role': (ROUTES, "remove', methods=['POST'])\n@employee_login_required\n@mechanic_required\n", "remove', methods=['POST'])\n@employee_login_required\n"),
    'removal without a part is sent': (ROUTES, "    if stock_id is None:\n        flash_error(jp.PART_REQUIRED)\n", "    if False:\n        flash_error(jp.PART_REQUIRED)\n"),
    'refused removal has no message': (ROUTES, "        if code in jp.REMOVE_ERRORS:\n", "        if False:\n"),
    'unclear removal is a success': (ROUTES, "    if jp.parse_id(removed) is None:\n", "    if False:\n"),
    'paid bill has no message': (SERVICES, ", 'BILL_BELOW_PAID'", ""),
    'removal offered on a closed job': (T + 'job_parts.html', "                        {% if is_open %}\n", "                        {% if true %}\n"),
    'removal without a question': (T + 'job_parts.html', 'data-ep-confirm="Remove', 'data-x="Remove'),
    'unclear answer is a success': (ROUTES, "    if jp.parse_id(quantity) is None:\n        flash_warning", "    if False:\n        flash_warning"),
    'refusal lost without parts': (ROUTES, "    if not choices:\n", "    if False:\n"),
    'load failure shown as no stock': (T + 'job_parts.html', "{% elif failed %}", "{% elif false %}"),
    'load failure shown as no parts': (T + 'job_parts.html', "{% elif not failed %}", "{% else %}"),
    'form sent twice': (T + 'job_parts.html', "data-ep-once data-ep-confirm=\"Add", "data-ep-confirm=\"Add"),
    'chosen part lost': (T + 'job_parts.html', "{% if picked == part.stock_id %}selected{% endif %}", ""),
    'release does not mention the parts': (T + '_job_table.html', " Parts that were added stay on the job: remove them first if they were not used.", ""),
    'link on cancelled jobs': (SERVICES, "status in ('Confirmed', 'In Progress', 'Completed')", "True"),
    'a code missing from the list': (SERVICES, "'JOB_CLOSED', ", ""),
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
        out = subprocess.run([sys.executable, '-W', 'ignore', os.path.join(HERE, 'test_employee_job_parts.py')],
                             capture_output=True, text=True, env=dict(os.environ, REPO=REPO)).stderr
        failing = sorted(set(re.findall(r'^(?:FAIL|ERROR): (\w+)', out, re.M)))
        survived += not failing
        print(f'{name}: {len(failing)} failing -> {", ".join(failing) or "NONE (mutation survived!)"}', flush=True)
    finally:
        open(full, 'wb').write(raw)
sys.exit(1 if survived else 0)
