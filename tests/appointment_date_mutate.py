"""
Appointment dates (Task 74), mutation checks: break one rule at a time, run test_appointment_date.py,
report the failing tests. Every mutation must make at least one test fail.

Each worker breaks its own temporary copy of the app, never the working files, so four run at once.
Run from the repo root:  venv/Scripts/python tests/appointment_date_mutate.py
"""
import os
import re
import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from queue import Queue

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.environ.get('REPO', os.path.dirname(HERE))
WORKERS = 4
ROUTES = 'app/modules/appointment/routes.py'
FORM = 'app/templates/modules/appointment/form.html'
VIEW = 'app/templates/modules/appointment/view.html'
STORED = ", record.get('Appointment_Date'))"

MUTATIONS = {
    'today accepted': (ROUTES, "    if day <= today_mauritius():", "    if day < today_mauritius():"),
    'tomorrow refused': (ROUTES, "    if day <= today_mauritius():", "    if day <= today_mauritius() + timedelta(days=1):"),
    'no rule at all': (ROUTES, "    if day <= today_mauritius():", "    if False:"),
    'UTC in the check': (ROUTES, "    if day <= today_mauritius():",
                         "    from datetime import timezone\n    from app.modules.online_order import routes as o\n"
                         "    if day <= o.datetime.now(timezone.utc).date():"),
    'UTC for the min': (ROUTES, "    day = today_mauritius() + timedelta(days=1)",
                                 "    from datetime import timezone\n    from app.modules.online_order import routes as o\n"
                                 "    day = o.datetime.now(timezone.utc).date() + timedelta(days=1)"),
    'Sunday accepted': (ROUTES, "    if _is_sunday(day):", "    if False:"),
    'Saturday closed instead': (ROUTES, "day.weekday() == 6", "day.weekday() == 5"),
    'min falls on a Sunday': (ROUTES, "    return day + timedelta(days=1) if _is_sunday(day) else day", "    return day"),
    'unchanged date refused': (ROUTES, "    if stored and day.isoformat() == str(stored):", "    if False:"),
    'any date accepted once one is stored': (ROUTES, "    if stored and day.isoformat() == str(stored):", "    if stored:"),
    'edit forgets the stored date': (ROUTES, "_validate_booking_date(date_raw" + STORED, "_validate_booking_date(date_raw)"),
    'edit not checked': (ROUTES, "_validate_booking_date(date_raw" + STORED, "_validate_date(date_raw, 'Appointment Date')"),
    'create not checked': (ROUTES, "_validate_booking_date(date_raw)\n", "_validate_date(date_raw, 'Appointment Date')\n"),
    'confirm forgets the stored date': (ROUTES, "_validate_booking_date(form.get('Appointment_Date')" + STORED,
                                        "_validate_booking_date(form.get('Appointment_Date'))"),
    'confirm not checked': (ROUTES, "_validate_booking_date(form.get('Appointment_Date')" + STORED,
                            "_validate_date(form.get('Appointment_Date'), 'Appointment Date')"),
    'no min on the form': (FORM, "min       = min_date", "min       = ''"),
    'no min on the Confirm panel': (VIEW, "min      = min_date", "min      = ''"),
    'browser blocks the unchanged date on Edit': (FORM, '<form method="POST" novalidate>', '<form method="POST">'),
    'browser blocks the unchanged date on Confirm': (VIEW, "appt_id=appt_id) }}\" novalidate>", "appt_id=appt_id) }}\">"),
}

copies = Queue()
root = tempfile.mkdtemp(prefix='appt_date_mutate_')
for n in range(WORKERS):
    copy = os.path.join(root, str(n))
    for folder in ('app', 'tests'):
        shutil.copytree(os.path.join(REPO, folder), os.path.join(copy, folder),
                        ignore=shutil.ignore_patterns('__pycache__'))
    shutil.copy(os.path.join(REPO, 'config.py'), copy)
    copies.put(copy)

# The copies have no .env: the tests never use the real settings.
ENV = dict(os.environ, SUPABASE_URL='http://127.0.0.1:1', SUPABASE_ANON_KEY='e30.e30.e30', FLASK_SECRET_KEY='test',
           PYTHONDONTWRITEBYTECODE='1')


def run(copy):
    out = subprocess.run([sys.executable, '-W', 'ignore', os.path.join(copy, 'tests', 'test_appointment_date.py')],
                         capture_output=True, text=True, env=dict(ENV, REPO=copy)).stderr
    assert re.search(r'^Ran \d+ tests', out, re.M), out[-800:]
    return sorted(set(re.findall(r'^(?:FAIL|ERROR): (\w+)', out, re.M)))


def check(item):
    name, (path, old, new) = item
    copy = copies.get()
    full = os.path.join(copy, path)
    raw = open(full, 'rb').read()
    try:
        src = raw.decode('utf-8').replace('\r\n', '\n')
        assert src.count(old) == 1, f'{name}: {src.count(old)} matches'
        with open(full, 'w', encoding='utf-8', newline='') as f:
            f.write(src.replace(old, new))
        return name, run(copy)
    finally:
        with open(full, 'wb') as f:
            f.write(raw)
        copies.put(copy)


try:
    clean = run(os.path.join(root, '0'))
    assert not clean, f'tests fail without any mutation: {clean}'
    survived = 0
    with ThreadPoolExecutor(WORKERS) as pool:
        for name, failing in pool.map(check, MUTATIONS.items()):
            survived += not failing
            print(f'{name}: {len(failing)} failing -> {", ".join(failing) or "NONE (mutation survived!)"}')
    print(f'{len(MUTATIONS) - survived} of {len(MUTATIONS)} caught')
finally:
    shutil.rmtree(root, ignore_errors=True)
sys.exit(1 if survived else 0)
