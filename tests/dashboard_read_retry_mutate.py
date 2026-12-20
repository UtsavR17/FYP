"""
Supabase read retry (Task 65) and dashboard "unavailable" lists, mutation checks: break one rule at a time, run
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
RETRY = 'app/utils/read_retry.py'
CLIENT = 'app/supabase_client.py'
ADMIN_CLIENT = 'app/supabase_admin_client.py'
EMPLOYEE = 'app/modules/employee_portal/decorators.py'
SUPPLIER = 'app/modules/supplier_portal/decorators.py'

MUTATIONS = {
    # Central retry (app/utils/read_retry.py)
    'no retry': (RETRY,
        "            return self.inner.handle_request(request)\n\n    def close",
        "            raise\n\n    def close"),
    'retry not logged': (RETRY,
        "            log.warning('Supabase read retried after a dropped connection (%s): %s %s',\n"
        "                        type(e).__name__, request.method, request.url.path)\n",
        ""),
    'log shows the query string': (RETRY,
        "type(e).__name__, request.method, request.url.path)\n",
        "type(e).__name__, request.method, request.url)\n"),
    'writes retried too': (RETRY,
        "            if not is_read(request):\n                raise\n",
        ""),
    'every error retried': (RETRY,
        "        except RETRYABLE_ERRORS as e:\n",
        "        except Exception as e:\n"),
    'retried twice': (RETRY,
        "            return self.inner.handle_request(request)\n\n    def close",
        "            try:\n                return self.inner.handle_request(request)\n"
        "            except RETRYABLE_ERRORS:\n                return self.inner.handle_request(request)\n\n    def close"),
    'read error not retried': (RETRY,
        "RETRYABLE_ERRORS = (httpx.ReadError, httpx.WriteError,",
        "RETRYABLE_ERRORS = (httpx.WriteError,"),
    'timeouts retried': (RETRY,
        "httpx.RemoteProtocolError, httpx.ConnectError)\n",
        "httpx.RemoteProtocolError, httpx.ConnectError, httpx.TimeoutException)\n"),
    'head not a read': (RETRY,
        "READ_METHODS = ('GET', 'HEAD')\n",
        "READ_METHODS = ('GET',)\n"),
    'post to any function retried': (RETRY,
        "        return any(path.endswith('/rest/v1/rpc/' + name) for name in READ_ONLY_RPCS)\n",
        "        return '/rest/v1/rpc/' in path\n"),
    'loose function name match': (RETRY,
        "        return any(path.endswith('/rest/v1/rpc/' + name) for name in READ_ONLY_RPCS)\n",
        "        return any(name in path for name in READ_ONLY_RPCS)\n"),
    'dashboard_counts not retried': (RETRY,
        "READ_ONLY_RPCS = ('dashboard_counts', 'is_staff')\n",
        "READ_ONLY_RPCS = ('is_staff',)\n"),
    'rebuilt rest client loses the retry': (RETRY,
        "        wrap_http_client(postgrest.session)\n        return postgrest\n",
        "        return postgrest\n"),
    'already built rest client not wrapped': (RETRY,
        "    if getattr(client, '_postgrest', None) is not None:\n        wrap_http_client(client._postgrest.session)\n",
        ""),
    'auth client not wrapped': (RETRY,
        "    wrap_http_client(getattr(auth, '_http_client', None))\n",
        ""),
    'wrapped twice': (RETRY,
        "    if http_client is None or isinstance(http_client._transport, ReadRetryTransport):\n",
        "    if http_client is None:\n"),
    'back to http2': (RETRY,
        "    return httpx.HTTPTransport(http2=False)\n",
        "    return httpx.HTTPTransport(http2=True)\n"),
    'supabase http2 transport kept': (RETRY,
        "    http_client._transport = ReadRetryTransport(http1_transport())\n",
        "    http_client._transport = ReadRetryTransport(old)\n"),
    'close not passed on': (RETRY,
        "    def close(self):\n        self.inner.close()\n",
        "    def close(self):\n        pass\n"),
    'shared client without the retry': (CLIENT,
        "supabase: Client = install_read_retry(create_client(SUPABASE_URL, SUPABASE_ANON_KEY))",
        "supabase: Client = create_client(SUPABASE_URL, SUPABASE_ANON_KEY)"),
    'service client without the retry': (ADMIN_CLIENT,
        "supabase_admin: Client = install_read_retry(create_client(",
        "supabase_admin: Client = (create_client("),
    'employee portal client without the retry': (EMPLOYEE,
        "    return install_read_retry(create_client(\n",
        "    return (create_client(\n"),
    'supplier portal client without the retry': (SUPPLIER,
        "    return install_read_retry(create_client(\n",
        "    return (create_client(\n"),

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
