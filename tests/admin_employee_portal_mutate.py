"""
Task 50 Stage B mutation checks: break one Admin Panel employee rule at a time, run
test_admin_employee_portal.py, report the failing tests, then restore the file. Every mutation
must make at least one test fail.

Run from the repo root:  venv/Scripts/python tests/admin_employee_portal_mutate.py
"""
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.environ.get('REPO', os.path.dirname(HERE))
EMPLOYEE = 'app/modules/employee/routes.py'
ATTENDANCE = 'app/modules/attendance/routes.py'
LEAVES = 'app/modules/employee_leave/routes.py'
ROLE = 'app/modules/role/routes.py'
APPOINTMENT = 'app/modules/appointment/routes.py'
DASHBOARD = 'app/dashboard/routes.py'

MUTATIONS = {
    'reset skips the shared-login check': (EMPLOYEE,
        "    if _login_is_shared(auth_user_id, employee_id):\n        flash_error(SHARED_LOGIN_MSG)\n",
        "    if False:\n        flash_error(SHARED_LOGIN_MSG)\n"),
    'delete skips the shared-login check': (EMPLOYEE,
        "    login_shared = _login_is_shared(auth_user_id, employee_id) if auth_user_id else False\n",
        "    login_shared = False\n"),
    'failed shared lookup counts as portal-only': (EMPLOYEE,
        "    except Exception:\n        return True\n    return bool(others)\n",
        "    except Exception:\n        return False\n    return bool(others)\n"),
    'shared lookups use the staff session (cannot read Staff_User live)': (EMPLOYEE,
        "            rows = (\n                admin_client.table(table)\n",
        "            rows = (\n                supabase.table(table)\n"),
    'missing service client counts as portal-only': (EMPLOYEE,
        "    if config_error or admin_client is None:\n        return True\n",
        "    if config_error or admin_client is None:\n        return False\n"),
    'shared check ignores Staff_User': (EMPLOYEE,
        "        ('Staff_User', 'AuthUserID'),\n",
        ""),
    'shared check counts the employee itself': (EMPLOYEE,
        "            .neq('EmployeeID', employee_id)\n",
        ""),
    'login link not conditional on an empty AuthUserID': (EMPLOYEE,
        "            .is_('AuthUserID', 'null')\n",
        ""),
    'unlinked auth user left behind': (EMPLOYEE,
        "        admin_client.auth.admin.delete_user(new_user_id)\n",
        "        pass\n"),
    'leave badge counts every status': (EMPLOYEE,
        "            .in_('Status', list(ACTIVE_LEAVE_STATUSES))\n",
        ""),
    'email not lower-cased': (EMPLOYEE,
        "    value = (raw_value or '').strip().lower()\n",
        "    value = (raw_value or '').strip()\n"),
    'close shift allows a time before clock in': (ATTENDANCE,
        "    if clock_out <= clock_in:\n",
        "    if False:\n"),
    'close shift allows a future time': (ATTENDANCE,
        "    if clock_out > now:\n",
        "    if False:\n"),
    'close shift allows more than 16 hours': (ATTENDANCE,
        "    if clock_out - clock_in > timedelta(hours=MAX_CLOSE_HOURS):\n",
        "    if False:\n"),
    'close shift update without the open-shift row check': (ATTENDANCE,
        "            .is_('ClockOut', 'null')\n",
        ""),
    'close shift on an already closed shift': (ATTENDANCE,
        "    if shift.get('ClockOut') is not None:\n        flash_error(CHANGED_MSG)\n",
        "    if False:\n        flash_error(CHANGED_MSG)\n"),
    'shift not capped at 12 hours': (ATTENDANCE,
        "    return round(min(real, MAX_PAID_HOURS), 2), real > MAX_PAID_HOURS\n",
        "    return round(real, 2), real > MAX_PAID_HOURS\n"),
    'shift hours not rounded per shift': (ATTENDANCE,
        "    return round(min(real, MAX_PAID_HOURS), 2), real > MAX_PAID_HOURS\n",
        "    return min(real, MAX_PAID_HOURS), real > MAX_PAID_HOURS\n"),
    'month bounds in UTC instead of Mauritius time': (ATTENDANCE,
        "    start = datetime(year, month, 1, tzinfo=MU_TZ)\n"
        "    end = datetime(year + (month == 12), month % 12 + 1, 1, tzinfo=MU_TZ)\n",
        "    start = datetime(year, month, 1, tzinfo=timezone.utc)\n"
        "    end = datetime(year + (month == 12), month % 12 + 1, 1, tzinfo=timezone.utc)\n"),
    'leave status filter not whitelisted': (LEAVES,
        "    if status_filter not in STATUSES:\n        status_filter = ''\n",
        "    if False:\n        status_filter = ''\n"),
    'role checkbox ignored': (ROLE,
        "    return form_data.get('CanTakeAppointments') in ('on', 'true', '1', True)\n",
        "    return False\n"),
    'appointment leave warning removed': (APPOINTMENT,
        "        flash_warning(f'Note: {name} has applied for leave on {day}.')\n",
        "        pass\n"),
    'appointment warning counts rejected leave': (APPOINTMENT,
        "            .in_('Status', ['Applied', 'Approved'])\n",
        ""),
    'clocked-in pill never shown': (DASHBOARD,
        "    return [{'text': f'{n} clocked in', 'css': 'emp-tile-pill-open'}] if n else []\n",
        "    return []\n"),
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
        out = subprocess.run([sys.executable, '-W', 'ignore', os.path.join(HERE, 'test_admin_employee_portal.py')],
                             capture_output=True, text=True, env=env).stderr
        failing = sorted(set(re.findall(r'^(?:FAIL|ERROR): (\w+)', out, re.M)))
        survived += not failing
        print(f'{name}: {len(failing)} failing -> {", ".join(failing) or "NONE (mutation survived!)"}')
    finally:
        open(full, 'wb').write(raw)
sys.exit(1 if survived else 0)
