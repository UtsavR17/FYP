"""
Dashboard read retry and "unavailable" lists, mutation checks: break one rule at a time, run
test_dashboard_read_retry.py, report the failing tests, then restore the file. Every mutation
must make at least one test fail.

Run from the repo root:  venv/Scripts/python tests/dashboard_read_retry_mutate.py
"""
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.environ.get('REPO', os.path.dirname(HERE))
DASH = 'app/dashboard/routes.py'
TEMPLATE = 'app/templates/dashboard/index.html'

MUTATIONS = {
    # Retry
    'no retry': (DASH,
        "        log.warning('Dashboard read retried after a dropped connection (%s).', type(e).__name__)\n"
        "        return execute()\n",
        "        raise\n"),
    'retry not logged': (DASH,
        "        log.warning('Dashboard read retried after a dropped connection (%s).', type(e).__name__)\n",
        ""),
    'every error retried': (DASH,
        "    except RETRYABLE_ERRORS as e:\n",
        "    except Exception as e:\n"),
    'retried twice': (DASH,
        "        return execute()\n\n\nclass _RetryingBuilder:",
        "        try:\n            return execute()\n        except RETRYABLE_ERRORS:\n            return execute()\n\n\n"
        "class _RetryingBuilder:"),
    'read error not retried': (DASH,
        "RETRYABLE_ERRORS = (httpx.ReadError, httpx.WriteError,",
        "RETRYABLE_ERRORS = (httpx.WriteError,"),
    'timeouts retried': (DASH,
        "httpx.RemoteProtocolError, httpx.ConnectError)\n",
        "httpx.RemoteProtocolError, httpx.ConnectError, httpx.ReadTimeout)\n"),
    'execute not wrapped': (DASH,
        "            return lambda: _execute_read(attr)\n",
        "            return attr\n"),
    'chained builders not wrapped': (DASH,
        "            return _RetryingBuilder(out) if hasattr(out, 'execute') else out\n",
        "            return out\n"),
    'rpc bypasses the retry': (DASH,
        "_reads.rpc(COUNTS_RPC).execute().data",
        "supabase.rpc(COUNTS_RPC).execute().data"),
    'upcoming bypasses the retry': (DASH,
        "            _reads.table('Appointment')\n            .select('AppointmentID, Appointment_Date, Appointment_time, '\n",
        "            supabase.table('Appointment')\n            .select('AppointmentID, Appointment_Date, Appointment_time, '\n"),

    # Unavailable lists and amounts
    'failed upcoming looks empty': (DASH,
        "        return _read_failed('upcoming_appointments', e), {}, {}\n",
        "        return [], {}, {}\n"),
    'failed open orders look empty': (DASH,
        "        return _read_failed('open_purchase_orders', e), {}\n",
        "        return [], {}\n"),
    'failed low stock looks empty': (DASH,
        "        return _count_failed('low_stock', e), None, {}, {}\n",
        "        return _count_failed('low_stock', e), [], {}, {}\n"),
    'failed recent payments look empty': (DASH,
        "        return _read_failed('recent_payments', e)\n",
        "        return []\n"),
    'failed read not logged': (DASH,
        "    log.warning('Dashboard read \"%s\" unavailable (%s).', name, type(error).__name__)\n    return None\n",
        "    return None\n"),
    'payments this month back to 0': (DASH,
        "        return _read_failed('payments_this_month', e)\n",
        "        return 0.0\n"),
    'todays appointments back to 0': (DASH,
        "        summary['today_count'] = _read_failed('appointments', e)\n",
        "        pass\n"),
    'job default looks empty': (DASH,
        "_fetch_recent_payments,           None),",
        "_fetch_recent_payments,           []),"),
    'whole appointments job shows 0': (DASH,
        "    summary['today_count'] = None\n    return summary\n",
        "    return summary\n"),
    'template hides unavailable lists': (TEMPLATE,
        "                {% elif upcoming is none %}\n",
        "                {% elif false %}\n"),
    'template hides unavailable payments': (TEMPLATE,
        "                {% elif recent_payments is none %}\n",
        "                {% elif false %}\n"),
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
        out = subprocess.run([sys.executable, '-W', 'ignore', os.path.join(HERE, 'test_dashboard_read_retry.py')],
                             capture_output=True, text=True, env=env).stderr
        failing = sorted(set(re.findall(r'^(?:FAIL|ERROR): (\w+)', out, re.M)))
        survived += not failing
        print(f'{name}: {len(failing)} failing -> {", ".join(failing) or "NONE (mutation survived!)"}')
    finally:
        open(full, 'wb').write(raw)
sys.exit(1 if survived else 0)
