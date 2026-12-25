"""
Dark mode (Task 71), mutation checks: break one rule at a time, run test_dark_mode.py, report the
failing tests. Every mutation must make at least one test fail.

Each worker breaks its own temporary copy of the app, never the working files, so four run at once.
Needs Node (the behaviour tests). Run from the repo root:  venv/Scripts/python tests/dark_mode_mutate.py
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
CSS = 'app/static/css/admin.css'
JS = 'app/static/js/admin.js'
DASH = 'app/static/js/dashboard.js'
BASE = 'app/templates/layout/base.html'
TOGGLE = 'app/templates/components/theme_toggle.html'
INCLUDE = "{% include 'components/theme_toggle.html' %}"

MUTATIONS = {
    'dark by default': (BASE, "var theme = 'light';", "var theme = 'dark';"),
    'stored choice ignored on load': (BASE, "if (window.localStorage.getItem('theme') === 'dark') theme = 'dark';", ""),
    'early script not protected': (BASE, "            try {\n                if (window.localStorage", "            {\n                if (window.localStorage"),
    'waiting background is another colour': (BASE, "background-color: #10161f", "background-color: #000000"),
    'no button in the Admin header': ('app/templates/layout/admin_layout.html', INCLUDE, ""),
    'no button on the Admin login': ('app/templates/auth/login.html', INCLUDE, ""),
    'no button on the supplier login': ('app/templates/supplier_portal/login.html', INCLUDE, ""),
    'no button on the employee login': ('app/templates/employee_portal/login.html', INCLUDE, ""),
    'no button in the Supplier Portal': ('app/templates/supplier_portal/base.html', INCLUDE, ""),
    'no button in the Employee Portal': ('app/templates/employee_portal/base.html', INCLUDE, ""),
    'button submits forms': (TOGGLE, '<button type="button"', '<button type="submit"'),
    'button has no name': (TOGGLE, 'aria-label="Dark mode" ', ''),
    'choice not remembered': (JS, "window.localStorage.setItem(THEME_KEY, theme);", ""),
    'blocked storage stops the script': (JS, "        } catch (e) { return null; }    // storage unavailable", "        } finally { }"),
    'pressed state not updated': (JS, "        root.setAttribute('data-bs-theme', theme);\n        syncButtons();\n", "        root.setAttribute('data-bs-theme', theme);\n"),
    'charts not told': (JS, "        window.dispatchEvent(new Event('themechange'));\n", ""),
    'colours fade during the change': (JS, "        root.classList.add('theme-switching');", ""),
    'fading stays off': (JS, "        root.classList.remove('theme-switching');\n", ""),
    'prints in dark': (JS, "        applyTheme('light');\n", ""),
    'stays light after printing': (JS, "        if (printedFrom !== null) applyTheme(printedFrom);\n", ""),
    'second beforeprint forgets the theme': (JS, "if (printedFrom === null) printedFrom", "printedFrom"),
    'other tab not followed': (JS, "event.key === THEME_KEY || event.key === null", "false"),
    'any storage change counts': (JS, "if (event.key === THEME_KEY || event.key === null) followStored", "followStored"),
    'Back button shows the old theme': (JS, "        if (event.persisted) followStored();\n", ""),
    'other tab changes the printed page': (JS, "        if (printedFrom !== null) printedFrom = theme;\n        else applyTheme(theme);", "        applyTheme(theme);"),
    'charts not removed first': (DASH, "charts.forEach(function (chart) { if (chart) chart.destroy(); });", ""),
    'charts keep the old colours': (DASH, "            theme = readTheme(root);\n", ""),
    'colour written in a rule': (CSS, "    background-color: var(--overlay-bg);", "    background-color: rgba(0, 0, 0, 0.5);"),
    'colour written in a template': ('app/templates/auth/login.html', '<h1 class="login-title">', '<h1 class="login-title" style="color:#1a2332">'),
    'variable that does not exist': (CSS, "    background-color: var(--overlay-bg);", "    background-color: var(--overlay);"),
    'dark value missing': (CSS, "    --card-bg: #1b2534;\n", ""),
    'light muted text as before': (CSS, "--text-muted: #5f6876;", "--text-muted: #9ca3af;"),
    'light button as before': (CSS, "--accent-fill: #c2540a;", "--accent-fill: #e67e22;"),
    'dark badge too dim': (CSS, "--info-text: #8db8ff;", "--info-text: #1d4ed8;"),
    'menu heading as before': (CSS, "--sidebar-section-label: #8793a5;", "--sidebar-section-label: #4a5568;"),
    'chart colour not hex': (CSS, "--dash-series-parts: #6ea8fe;", "--dash-series-parts: rgb(110, 168, 254);"),
    'disabled buttons faded': (CSS, "    border-color: var(--border-color);\n    opacity: 1;", "    border-color: var(--border-color);\n    opacity: 0.65;"),
}

copies = Queue()
root = tempfile.mkdtemp(prefix='dark_mutate_')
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
    out = subprocess.run([sys.executable, '-W', 'ignore', os.path.join(copy, 'tests', 'test_dark_mode.py')],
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
