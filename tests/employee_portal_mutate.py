"""
Task 50 Stage A mutation checks: break one Employee Portal rule at a time, run
test_employee_portal.py, report the failing tests, then restore the file. Every mutation must
make at least one test fail.

Run from the repo root:  venv/Scripts/python tests/employee_portal_mutate.py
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

MUTATIONS = {
    'mechanic gate removed from the Jobs page': (ROUTES,
        "@bp.route('/jobs')\n@employee_login_required\n@mechanic_required\n",
        "@bp.route('/jobs')\n@employee_login_required\n"),
    'mechanic gate removed from Take job': (ROUTES,
        "@bp.route('/jobs/<int:appointment_id>/take', methods=['POST'])\n@employee_login_required\n@mechanic_required\n",
        "@bp.route('/jobs/<int:appointment_id>/take', methods=['POST'])\n@employee_login_required\n"),
    'mechanic gate always passes': (DECORATORS,
        "    return profile.get('can_take_appointments') is True\n",
        "    return True\n"),
    'Jobs link shown to every role': (BASE,
        "                    {% if ep_is_mechanic %}\n",
        "                    {% if true %}\n"),
    'employee-session check removed': (DECORATORS,
        "        if not profile or str(profile.get('employee_id')) != str(session.get('employee_id')):\n",
        "        if False:\n"),
    'employee check ignores the session id': (DECORATORS,
        "        if not profile or str(profile.get('employee_id')) != str(session.get('employee_id')):\n",
        "        if not profile:\n"),
    'sign-in on the shared admin client instead of a throwaway client': (ROUTES,
        "            client = new_anon_client()\n            auth_response = None\n",
        "            from app.supabase_client import supabase as client\n            auth_response = None\n"),
    'non-employee login accepted': (ROUTES,
        "                if profile and profile.get('employee_id') is not None:\n",
        "                if True:\n"),
    'refreshed tokens not written back': (DECORATORS,
        "        session['employee_access_token'] = new_access\n",
        "        pass\n"),
    'logout clears every session key': (DECORATORS,
        "    for key in EMPLOYEE_SESSION_KEYS:\n        session.pop(key, None)\n",
        "    session.clear()\n"),
    'password re-authentication skipped': (ROUTES,
        "                checker.auth.sign_in_with_password({\n",
        "                (lambda creds: None)({\n"),
    'sick leave back-dating not allowed': (SERVICES,
        "        return today - timedelta(days=SICK_BACKDATE_DAYS)\n",
        "        return today\n"),
    'leave length check removed': (SERVICES,
        "        elif (end - start).days + 1 > MAX_LEAVE_DAYS:\n",
        "        elif False:\n"),
    'overlap check removed': (SERVICES,
        "    if not errors and overlaps(start, end, existing_leaves):\n",
        "    if False:\n"),
    'cancel offered for leave starting today': (SERVICES,
        "    return row.get('status') == 'Applied' and start is not None and start > today\n",
        "    return row.get('status') == 'Applied' and start is not None and start >= today\n"),
    'release offered inside the 2 hour notice': (SERVICES,
        "RELEASE_NOTICE = timedelta(hours=2)\n",
        "RELEASE_NOTICE = timedelta(hours=0)\n"),
    'select all on the attendance view': (SERVICES,
        "ATTENDANCE_COLUMNS = 'attendance_id, clock_in, clock_out, is_open, hours, capped'\n",
        "ATTENDANCE_COLUMNS = '*'\n"),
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
        out = subprocess.run([sys.executable, '-W', 'ignore', os.path.join(HERE, 'test_employee_portal.py')],
                             capture_output=True, text=True, env=env).stderr
        failing = sorted(set(re.findall(r'^(?:FAIL|ERROR): (\w+)', out, re.M)))
        survived += not failing
        print(f'{name}: {len(failing)} failing -> {", ".join(failing) or "NONE (mutation survived!)"}')
    finally:
        open(full, 'wb').write(raw)
sys.exit(1 if survived else 0)
