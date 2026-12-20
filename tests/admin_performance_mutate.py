"""
Task 64 performance fixes mutation checks: break one rule at a time, run
test_admin_performance.py, report the failing tests, then restore the file. Every mutation must
make at least one test fail.

Run from the repo root:  venv/Scripts/python tests/admin_performance_mutate.py
"""
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.environ.get('REPO', os.path.dirname(HERE))
DASH = 'app/dashboard/routes.py'
AUTH = 'app/auth/decorators.py'
LOGIN = 'app/auth/routes.py'
TEMPLATE = 'app/templates/dashboard/index.html'
SQL = 'docs/Task64_SQL_dashboard_counts.sql'

MUTATIONS = {
    # Fix 1: RPC and fallback
    'rpc result mapped to zeros': (DASH,
        "            counts[key] = value\n",
        "            counts[key] = 0\n"),
    'no fallback when the rpc fails': (DASH,
        "                            COUNTS_RPC, type(e).__name__)\n    return _get_dashboard_counts_by_queries()\n",
        "                            COUNTS_RPC, type(e).__name__)\n    return {}\n"),
    'missing function warned on every request': (DASH,
        "                    first = not _rpc_state['warned']\n",
        "                    first = True\n"),
    'missing function asked for on every request': (DASH,
        "                    _rpc_state['missing_until'] = now + RPC_MISSING_RETRY_SECONDS\n",
        "                    _rpc_state['missing_until'] = 0.0\n"),
    'missing function never asked for again': (DASH,
        "    if now >= _rpc_state['missing_until']:\n",
        "    if _rpc_state['missing_until'] == 0.0:\n"),
    'rpc not used': (DASH,
        "            return _counts_from_rpc(supabase.rpc(COUNTS_RPC).execute().data)\n",
        "            raise RuntimeError('rpc off')\n"),
    'sql key renamed': (SQL,
        "    'attendance_open',         (SELECT",
        "    'attendance_opened',       (SELECT"),
    'sql callable by anon': (SQL,
        "REVOKE ALL ON FUNCTION public.dashboard_counts() FROM PUBLIC, anon;\n",
        "\n"),

    # Fix 2 and 5: the login check
    'recheck interval ignored (check every request)': (AUTH,
        "    if interval <= 0 or checked_at > now or now - checked_at >= interval:\n",
        "    if True:\n"),
    'never checked again after the first check': (AUTH,
        "    if interval <= 0 or checked_at > now or now - checked_at >= interval:\n",
        "    if interval <= 0:\n"),
    'expired token trusted inside the interval': (AUTH,
        "    return expires_at is None or expires_at <= now\n",
        "    return False\n"),
    'check time not stored': (AUTH,
        "            session[AUTH_CHECKED_KEY] = now\n",
        "            pass\n"),
    'revoked user not logged out': (AUTH,
        "                    raise Exception('Session invalid or expired.')\n",
        "                    pass\n"),
    'logout keeps the check time': (AUTH,
        "                      'sale_form_token', AUTH_CHECKED_KEY)\n",
        "                      'sale_form_token')\n"),
    'login does not start an interval': (LOGIN,
        "                    session[AUTH_CHECKED_KEY] = time.time()\n",
        "                    pass\n"),
    'logout does not sign out the own token': (LOGIN,
        "            supabase.auth.admin.sign_out(access_token)\n",
        "            pass\n"),
    'token not put on the client': (AUTH,
        "        apply_user_token(supabase, access_token)\n        return f(*args, **kwargs)\n",
        "        return f(*args, **kwargs)\n"),
    'rest client rebuilt instead of reused': (AUTH,
        "    if postgrest is not None:\n        postgrest.auth(token)\n",
        "    if postgrest is not None:\n        client._postgrest = None\n"),
    'storage client keeps the old token': (AUTH,
        "        storage.session.headers['Authorization'] = header\n",
        "        pass\n"),
    'set_session back with get_user (fix 5)': (AUTH,
        "                user_response = supabase.auth.get_user(access_token)\n",
        "                supabase.auth.set_session(access_token, session.get('refresh_token', ''))\n"
        "                user_response = supabase.auth.get_user(access_token)\n"),

    # Fix 3: parallel reads
    'results in finish order': (DASH,
        "        return [f.result() for f in futures]\n",
        "        from concurrent.futures import as_completed\n"
        "        return [f.result() for f in as_completed(futures)]\n"),
    'more than six workers': (DASH,
        "MAX_WORKERS = 6\n",
        "MAX_WORKERS = 12\n"),
    'one failing job breaks the page': (DASH,
        "            log.warning('Dashboard read \"%s\" failed (%s).', name, type(e).__name__)\n            return default\n",
        "            raise\n"),
    'token not set before the workers': (DASH,
        "    apply_user_token(supabase, access_token)\n\n    def guarded",
        "\n    def guarded"),

    # Correctness: dash, not 0
    'failed count shown as 0': (DASH,
        "    log.warning('Dashboard count \"%s\" unavailable (%s).', key, type(error).__name__)\n    return None\n",
        "    log.warning('Dashboard count \"%s\" unavailable (%s).', key, type(error).__name__)\n    return 0\n"),
    'failed count not logged': (DASH,
        "    log.warning('Dashboard count \"%s\" unavailable (%s).', key, type(error).__name__)\n    return None\n",
        "    return None\n"),
    'log shows the error text': (DASH,
        "    log.warning('Dashboard count \"%s\" unavailable (%s).', key, type(error).__name__)\n",
        "    log.warning('Dashboard count \"%s\" unavailable (%s).', key, error)\n"),
    'tile turns unavailable into 0': (DASH,
        "            'count': counts.get(key),",
        "            'count': counts.get(key) or 0,"),
    'missing rpc key shown as 0': (DASH,
        "            counts[key] = _count_failed(key, ValueError('missing from dashboard_counts'))\n",
        "            counts[key] = 0\n"),
    'template hides the dash': (TEMPLATE,
        "                                    {% if t.count is none %}\n",
        "                                    {% if false %}\n"),
    'kpi shows None': (TEMPLATE,
        "                    {% if kpi.value is none %}\n",
        "                    {% if false %}\n"),
    'bikes available failure shown as 0': (DASH,
        "        return _count_failed('bikes_available', e)\n",
        "        return 0\n"),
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
        out = subprocess.run([sys.executable, '-W', 'ignore', os.path.join(HERE, 'test_admin_performance.py')],
                             capture_output=True, text=True, env=env).stderr
        failing = sorted(set(re.findall(r'^(?:FAIL|ERROR): (\w+)', out, re.M)))
        survived += not failing
        print(f'{name}: {len(failing)} failing -> {", ".join(failing) or "NONE (mutation survived!)"}')
    finally:
        open(full, 'wb').write(raw)
sys.exit(1 if survived else 0)
