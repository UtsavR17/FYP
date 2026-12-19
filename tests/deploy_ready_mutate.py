"""
Deployment readiness mutation checks (Task 59): break one rule at a time, run
test_deploy_ready.py, report the failing tests, then restore the file. Every mutation must make
at least one test fail.

Run from the repo root:  venv/Scripts/python tests/deploy_ready_mutate.py
"""
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.environ.get('REPO', os.path.dirname(HERE))
EM = chr(0x2014)
EN = chr(0x2013)
CONFIG = 'config.py'
INIT = 'app/__init__.py'
REQ = 'requirements.txt'
RENDER = 'render.yaml'
ENVEX = '.env.example'
README = 'README.md'
PYVER = '.python-version'
GITIGNORE = '.gitignore'

MUTATIONS = {
    # config.py: production rules
    'production does not need a secret key': (CONFIG,
        "if IS_PRODUCTION and (not _secret_key.strip()", "if False and (not _secret_key.strip()"),
    'dev key accepted in production': (CONFIG,
        "(not _secret_key.strip() or _secret_key == DEV_SECRET_KEY)", "(not _secret_key.strip())"),
    'blank key accepted in production': (CONFIG,
        "(not _secret_key.strip() or", "(not _secret_key or"),
    'secret key shown in the error': (CONFIG,
        "'FLASK_SECRET_KEY must be set to a long random value when APP_ENV=production.'",
        "'FLASK_SECRET_KEY must be set; got ' + _secret_key + '.'"),
    'production name is case sensitive': (CONFIG,
        "APP_ENV = os.environ.get('APP_ENV', '').strip().lower()", "APP_ENV = os.environ.get('APP_ENV', '')"),
    'no dev key for local work': (CONFIG,
        "SECRET_KEY = _secret_key or DEV_SECRET_KEY", "SECRET_KEY = _secret_key"),
    'debug allowed in production': (CONFIG,
        "DEBUG = (not IS_PRODUCTION) and os.environ", "DEBUG = True and os.environ"),
    'debug on by default': (CONFIG,
        "os.environ.get('FLASK_DEBUG', 'False')", "os.environ.get('FLASK_DEBUG', 'True')"),
    'cookie not Secure in production': (CONFIG,
        "SESSION_COOKIE_SECURE = IS_PRODUCTION", "SESSION_COOKIE_SECURE = False"),
    'cookie Secure locally': (CONFIG,
        "SESSION_COOKIE_SECURE = IS_PRODUCTION", "SESSION_COOKIE_SECURE = True"),
    'cookie not HttpOnly': (CONFIG,
        "SESSION_COOKIE_HTTPONLY = True", "SESSION_COOKIE_HTTPONLY = False"),
    'cookie SameSite not Lax': (CONFIG,
        "SESSION_COOKIE_SAMESITE = 'Lax'", "SESSION_COOKIE_SAMESITE = 'None'"),
    'proxy not trusted in production': (CONFIG,
        "TRUST_PROXY = IS_PRODUCTION", "TRUST_PROXY = False"),
    'proxy trusted locally': (CONFIG,
        "TRUST_PROXY = IS_PRODUCTION", "TRUST_PROXY = True"),
    # app/__init__.py: proxy and /healthz
    'ProxyFix never applied': (INIT,
        "    if app.config.get('TRUST_PROXY'):\n        app.wsgi_app", "    if False:\n        app.wsgi_app"),
    'ProxyFix always applied': (INIT,
        "    if app.config.get('TRUST_PROXY'):\n", "    if True:\n"),
    'ProxyFix ignores the scheme': (INIT,
        "x_for=1, x_proto=1, x_host=1", "x_for=1, x_proto=0, x_host=1"),
    'ProxyFix trusts two proxies': (INIT,
        "x_for=1, x_proto=1, x_host=1", "x_for=2, x_proto=1, x_host=1"),
    'health route needs a login': (INIT,
        "    def healthz():\n",
        "    def healthz():\n        from flask import session\n        if not session.get('access_token'):\n"
        "            return redirect(url_for('auth.login'))\n"),
    'health route calls the database': (INIT,
        "        return 'ok', 200, {",
        "        supabase.table('Color').select('Color').limit(1).execute()\n        return 'ok', 200, {"),
    'health body changed': (INIT, "return 'ok', 200", "return 'healthy', 200"),
    'health status not 200': (INIT, "'ok', 200, {", "'ok', 500, {"),
    'health answer cached': (INIT, "'Cache-Control': 'no-store'", "'Cache-Control': 'max-age=60'"),
    'health route renamed': (INIT, "@app.route('/healthz')", "@app.route('/health')"),
    # requirements.txt
    'gunicorn missing': (REQ, "gunicorn==27.0.1\n", ""),
    'gunicorn unpinned': (REQ, "gunicorn==27.0.1", "gunicorn"),
    'flask unpinned': (REQ, "Flask==3.1.0", "Flask>=3.1.0"),
    # render.yaml
    'threads added to gunicorn': (RENDER, "--workers 2 --timeout 120\n", "--workers 2 --threads 4 --timeout 120\n"),
    'wrong gunicorn target': (RENDER, "startCommand: gunicorn run:app", "startCommand: gunicorn app:app"),
    'port not taken from PORT': (RENDER, "--bind 0.0.0.0:$PORT", "--bind 0.0.0.0:5000"),
    'worker count changed': (RENDER, "--workers 2", "--workers 4"),
    'health check path removed': (RENDER, "healthCheckPath: /healthz", "healthCheckPath: /"),
    'paid plan': (RENDER, "plan: free", "plan: starter"),
    'secret value committed': (RENDER,
        "      - key: FLASK_SECRET_KEY\n        sync: false\n", "      - key: FLASK_SECRET_KEY\n        value: abc\n"),
    'env var missing from the blueprint': (RENDER,
        "      # Supabase project URL.\n      - key: SUPABASE_URL\n        sync: false\n", ""),
    # .env.example
    'value written in the env example': (ENVEX, "SUPABASE_URL=\n", "SUPABASE_URL=https://x.supabase.co\n"),
    'variable missing from the env example': (ENVEX, "\nAPP_ENV=\n", "\n"),
    'comment missing above a variable': (ENVEX,
        "# Local only: true turns on Flask debug mode for py run.py. Ignored in production.\nFLASK_DEBUG=\n",
        "FLASK_DEBUG=\n"),
    # README.md
    'README section missing': (README, "## Deploying to Render", "## Deployment"),
    'README start command differs': (README, "--workers 2 --timeout 120`", "--workers 3 --timeout 120`"),
    'README supplier portal URL wrong': (README,
        "`https://<service>.onrender.com/supplier-portal/login`. Set", "`https://<service>.onrender.com/login`. Set"),
    'README free tier note missing': (README, "after 15 minutes without traffic", "after a while without traffic"),
    # other files
    'python version file malformed': (PYVER, "3.14\n", "python3.14\n"),
    'env no longer git-ignored': (GITIGNORE, ".env\n__pycache__/", "__pycache__/"),
    'em dash in the blueprint': (RENDER, "# Render Blueprint: one free", "# Render Blueprint " + EM + " one free"),
    'en dash in the env example': (ENVEX, "# Names only: never", "# Names only " + EN + " never"),
    # what Render cannot keep
    'upload written to local disk': (
        'app/utils/product_images.py',
        "    if folder not in FOLDERS:\n", "    open('upload.tmp', 'wb')\n    if folder not in FOLDERS:\n"),
    'hardcoded local address': (
        'app/templates/layout/base.html',
        "<!-- Custom Admin CSS -->", "<!-- http://localhost:5000 -->\n    <!-- Custom Admin CSS -->"),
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
        out = subprocess.run([sys.executable, '-W', 'ignore', os.path.join(HERE, 'test_deploy_ready.py')],
                             capture_output=True, text=True, env=env).stderr
        failing = sorted(set(re.findall(r'^(?:FAIL|ERROR): (\w+)', out, re.M)))
        survived += not failing
        print(f'{name}: {len(failing)} failing -> {", ".join(failing) or "NONE (mutation survived!)"}')
    finally:
        open(full, 'wb').write(raw)
sys.exit(1 if survived else 0)
