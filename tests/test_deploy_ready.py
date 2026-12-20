"""
Deployment readiness (Task 59): the public /healthz route, the production settings
(APP_ENV=production), proxy and cookie handling, and the deploy files (requirements.txt,
render.yaml, .env.example, .python-version, README.md).

Run from the repo root:  venv/Scripts/python -W ignore tests/test_deploy_ready.py
"""
import importlib.util
import os
import re
import unittest
from unittest import mock

from harness import APP, Base, REPO

EM_DASH = chr(0x2014)
EN_DASH = chr(0x2013)
DEV_KEY = 'dev-fallback-key'
LONG_KEY = 'k' * 40
PRODUCTION = {'APP_ENV': 'production', 'FLASK_SECRET_KEY': LONG_KEY}

# Every environment variable the app reads (see .env.example and README.md).
RUNTIME_NAMES = {'APP_ENV', 'FLASK_SECRET_KEY', 'FLASK_DEBUG', 'SUPABASE_URL', 'SUPABASE_ANON_KEY',
                 'SUPABASE_SERVICE_KEY', 'AUTH_RECHECK_SECONDS'}
# The ones Render asks for in render.yaml (FLASK_DEBUG is local only, AUTH_RECHECK_SECONDS is
# optional with a default (Task 64), PORT is set by Render).
RENDER_NAMES = RUNTIME_NAMES - {'FLASK_DEBUG', 'AUTH_RECHECK_SECONDS'}
START_COMMAND = 'gunicorn run:app --bind 0.0.0.0:$PORT --workers 2 --timeout 120'


def read(path):
    with open(os.path.join(REPO, path), encoding='utf-8') as f:
        return f.read().replace('\r\n', '\n')


def load_config(env):
    """A fresh copy of config.py under exactly this environment (no .env file is read)."""
    spec = importlib.util.spec_from_file_location('config_under_test', os.path.join(REPO, 'config.py'))
    module = importlib.util.module_from_spec(spec)
    with mock.patch.dict(os.environ, env, clear=True), mock.patch('dotenv.load_dotenv', lambda *a, **k: False):
        spec.loader.exec_module(module)
    return module


def app_files(*suffixes):
    for root, _dirs, files in os.walk(os.path.join(REPO, 'app')):
        if '__pycache__' in root:
            continue
        for name in files:
            if name.endswith(suffixes):
                path = os.path.join(root, name)
                yield os.path.relpath(path, REPO), read(os.path.relpath(path, REPO))


# --------------------------------------------------------------------------- /healthz
class HealthCheck(Base):
    def test_public_ok_without_a_session_or_a_database_call(self):
        client = APP.test_client()                      # no session at all
        r = client.get('/healthz')
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.get_data(as_text=True), 'ok')
        self.assertEqual(r.mimetype, 'text/plain')
        self.assertEqual(r.headers.get('Cache-Control'), 'no-store')
        self.assertEqual(self.db.log, [])
        self.assertEqual(self.db.rpc_calls, [])

    def test_head_is_answered_too(self):
        self.assertEqual(APP.test_client().head('/healthz').status_code, 200)

    def test_other_pages_still_need_a_login(self):
        r = APP.test_client().get('/dashboard/')
        self.assertEqual(r.status_code, 302)
        self.assertIn('/auth/login', r.headers['Location'])

    def test_in_no_menu_or_template(self):
        _, page = self.get('/colors/')
        self.assertIn('Sign Out', page)
        self.assertNotIn('healthz', page)
        for name, text in app_files('.html'):
            self.assertNotIn('healthz', text, name)


# --------------------------------------------------------------------------- settings
class DevelopmentSettings(unittest.TestCase):
    def test_defaults(self):
        mod = load_config({})
        cfg = mod.Config
        self.assertFalse(mod.IS_PRODUCTION)
        self.assertEqual(cfg.SECRET_KEY, DEV_KEY)
        self.assertFalse(cfg.DEBUG)
        self.assertTrue(cfg.SESSION_COOKIE_HTTPONLY)
        self.assertEqual(cfg.SESSION_COOKIE_SAMESITE, 'Lax')
        self.assertFalse(cfg.SESSION_COOKIE_SECURE)
        self.assertFalse(cfg.TRUST_PROXY)

    def test_debug_only_when_asked_for(self):
        self.assertTrue(load_config({'FLASK_DEBUG': 'true'}).Config.DEBUG)
        self.assertTrue(load_config({'FLASK_DEBUG': 'TRUE'}).Config.DEBUG)
        self.assertFalse(load_config({'FLASK_DEBUG': 'false'}).Config.DEBUG)
        self.assertFalse(load_config({'FLASK_DEBUG': ''}).Config.DEBUG)

    def test_secret_key_comes_from_the_environment(self):
        self.assertEqual(load_config({'FLASK_SECRET_KEY': 'local-key'}).Config.SECRET_KEY, 'local-key')

    def test_blank_secret_falls_back_to_the_dev_key(self):
        self.assertEqual(load_config({'FLASK_SECRET_KEY': ''}).Config.SECRET_KEY, DEV_KEY)

    def test_any_other_app_env_is_development(self):
        mod = load_config({'APP_ENV': 'staging'})          # no key needed, nothing production
        self.assertFalse(mod.IS_PRODUCTION)
        self.assertFalse(mod.Config.SESSION_COOKIE_SECURE)


class ProductionSettings(unittest.TestCase):
    def test_refuses_to_start_without_a_secret_key(self):
        with self.assertRaises(RuntimeError) as ctx:
            load_config({'APP_ENV': 'production'})
        self.assertIn('FLASK_SECRET_KEY', str(ctx.exception))

    def test_refuses_a_blank_or_the_dev_secret_key(self):
        for key in ('', '   ', DEV_KEY):
            with self.assertRaises(RuntimeError, msg=repr(key)):
                load_config({'APP_ENV': 'production', 'FLASK_SECRET_KEY': key})

    def test_the_message_never_contains_the_key(self):
        with self.assertRaises(RuntimeError) as ctx:
            load_config({'APP_ENV': 'production', 'FLASK_SECRET_KEY': DEV_KEY})
        self.assertNotIn(DEV_KEY, str(ctx.exception))

    def test_settings_with_a_secret_key(self):
        mod = load_config(PRODUCTION)
        cfg = mod.Config
        self.assertTrue(mod.IS_PRODUCTION)
        self.assertEqual(cfg.SECRET_KEY, LONG_KEY)
        self.assertTrue(cfg.SESSION_COOKIE_SECURE)
        self.assertTrue(cfg.SESSION_COOKIE_HTTPONLY)
        self.assertEqual(cfg.SESSION_COOKIE_SAMESITE, 'Lax')
        self.assertTrue(cfg.TRUST_PROXY)

    def test_debug_is_never_on(self):
        self.assertFalse(load_config(dict(PRODUCTION, FLASK_DEBUG='true')).Config.DEBUG)

    def test_the_name_is_case_and_space_tolerant(self):
        self.assertTrue(load_config({'APP_ENV': ' Production ', 'FLASK_SECRET_KEY': LONG_KEY}).IS_PRODUCTION)


# --------------------------------------------------------------------------- proxy and cookies
class ProxyAndCookies(unittest.TestCase):
    HEADERS = {'X-Forwarded-Proto': 'https', 'X-Forwarded-Host': 'admin.example.com',
               'X-Forwarded-For': '203.0.113.7'}

    def make_app(self, **settings):
        """A fresh app built with these Config values, plus two probe routes (before any request)."""
        import config
        from app import create_app
        with mock.patch.multiple(config.Config, **settings):
            app = create_app()
        app.config.update(TESTING=True, SECRET_KEY='test')

        @app.route('/__probe')
        def probe():
            from flask import request
            return f'{request.url_root}|{request.remote_addr}|{request.scheme}'

        @app.route('/__cookie')
        def cookie():
            from flask import session
            session['probe'] = 1
            return 'set'
        return app

    def production_app(self):
        return self.make_app(TRUST_PROXY=True, SESSION_COOKIE_SECURE=True)

    def development_app(self):
        return self.make_app(TRUST_PROXY=False, SESSION_COOKIE_SECURE=False)

    def test_production_trusts_the_proxy_headers(self):
        body = self.production_app().test_client().get('/__probe', headers=self.HEADERS).get_data(as_text=True)
        self.assertEqual(body, 'https://admin.example.com/|203.0.113.7|https')

    def test_only_one_proxy_is_trusted(self):
        headers = dict(self.HEADERS, **{'X-Forwarded-For': '198.51.100.9, 203.0.113.7'})
        body = self.production_app().test_client().get('/__probe', headers=headers).get_data(as_text=True)
        self.assertEqual(body.split('|')[1], '203.0.113.7')

    def test_development_ignores_the_proxy_headers(self):
        body = self.development_app().test_client().get('/__probe', headers=self.HEADERS).get_data(as_text=True)
        self.assertEqual(body, 'http://localhost/|127.0.0.1|http')

    def test_production_cookie_is_secure_httponly_lax(self):
        cookie = self.production_app().test_client().get('/__cookie').headers.get('Set-Cookie')
        for flag in ('Secure', 'HttpOnly', 'SameSite=Lax'):
            self.assertIn(flag, cookie)

    def test_development_cookie_is_httponly_lax_but_not_secure(self):
        cookie = self.development_app().test_client().get('/__cookie').headers.get('Set-Cookie')
        self.assertIn('HttpOnly', cookie)
        self.assertIn('SameSite=Lax', cookie)
        self.assertNotIn('Secure', cookie)

    def test_the_running_app_uses_the_cookie_settings(self):
        self.assertTrue(APP.config['SESSION_COOKIE_HTTPONLY'])
        self.assertEqual(APP.config['SESSION_COOKIE_SAMESITE'], 'Lax')


# --------------------------------------------------------------------------- deploy files
class DeployFiles(unittest.TestCase):
    def test_requirements_are_pinned_and_include_gunicorn(self):
        lines = [l.strip() for l in read('requirements.txt').splitlines() if l.strip()]
        for line in lines:
            self.assertRegex(line, r'^[A-Za-z0-9_.-]+==\d[\w.]*$', line)
        names = {l.split('==')[0].lower() for l in lines}
        self.assertEqual(names, {'flask', 'python-dotenv', 'supabase', 'gunicorn'})

    def test_gunicorn_target_exists(self):
        import run
        from flask import Flask
        self.assertIsInstance(run.app, Flask)
        self.assertIn('/healthz', {rule.rule for rule in run.app.url_map.iter_rules()})

    def test_render_blueprint(self):
        text = read('render.yaml')
        for line in ('runtime: python', 'plan: free', 'healthCheckPath: /healthz',
                     'buildCommand: pip install -r requirements.txt'):
            self.assertRegex(text, rf'(?m)^\s+{re.escape(line)}$')
        self.assertEqual(re.search(r'(?m)^\s+startCommand: (.+)$', text).group(1), START_COMMAND)
        self.assertNotIn('--threads', START_COMMAND)
        self.assertEqual(len(re.findall(r'(?m)^\s+- type: web$', text)), 1)

    def test_render_env_vars_are_names_only(self):
        lines = read('render.yaml').splitlines()
        names = []
        for i, line in enumerate(lines):
            match = re.match(r'^\s+- key: (\w+)$', line)
            if match:
                names.append(match.group(1))
                self.assertEqual(lines[i + 1].strip(), 'sync: false', match.group(1))
        self.assertEqual(sorted(names), sorted(RENDER_NAMES))
        self.assertNotRegex('\n'.join(lines), r'(?m)^\s+value:')

    def test_env_example_lists_every_variable_the_code_reads(self):
        pattern = (r"environ(?:\.get\(|\[)\s*['\"]([A-Z][A-Z0-9_]*)['\"]|getenv\(\s*['\"]([A-Z][A-Z0-9_]*)['\"]")
        used = set()
        sources = [('config.py', read('config.py'))] + list(app_files('.py'))
        for _name, text in sources:
            for a, b in re.findall(pattern, text):
                used.add(a or b)
        self.assertEqual(used, RUNTIME_NAMES)

        lines = read('.env.example').splitlines()
        listed = []
        for i, line in enumerate(lines):
            if re.match(r'^[A-Z][A-Z0-9_]*=', line):
                self.assertRegex(line, r'^[A-Z][A-Z0-9_]*=$', 'no value may be written here')
                self.assertTrue(lines[i - 1].startswith('# '), f'{line} needs a comment line above it')
                listed.append(line[:-1])
        self.assertEqual(sorted(listed), sorted(RUNTIME_NAMES))

    def test_readme_section(self):
        text = read('README.md')
        self.assertIn('## Deploying to Render', text)
        self.assertIn(START_COMMAND, text)
        for name in RUNTIME_NAMES:
            self.assertIn(f'`{name}`', text)
        for needle in ('/healthz', 'https://<service>.onrender.com/supplier-portal/login', '/employee-portal/login',
                       'NEXT_PUBLIC_SUPPLIER_PORTAL_URL', 'after 15 minutes', 'Supabase Auth, URL configuration'):
            self.assertIn(needle, text)

    def test_python_version_file(self):
        self.assertRegex(read('.python-version').strip(), r'^3\.\d+(\.\d+)?$')

    def test_env_is_ignored_but_the_example_is_not(self):
        patterns = [l.strip() for l in read('.gitignore').splitlines() if l.strip() and not l.startswith('#')]
        self.assertIn('.env', patterns)
        for pattern in patterns:
            self.assertNotIn(pattern, ('.env*', '.env.*', '*.example'))

    def test_no_dash_characters_in_the_new_files(self):
        for path in ('config.py', 'requirements.txt', 'render.yaml', '.env.example', '.python-version',
                     'README.md', 'tests/test_deploy_ready.py', 'tests/deploy_ready_mutate.py'):
            text = read(path)
            self.assertNotIn(EM_DASH, text, path)
            self.assertNotIn(EN_DASH, text, path)


# --------------------------------------------------------------------------- what Render cannot keep
class ProductionSafety(unittest.TestCase):
    def test_nothing_is_written_to_local_disk(self):
        patterns = (r'\.save\(', r'\btempfile\b', r'\bos\.makedirs\b', r'''open\([^)\n]*['"][wax][b+]*['"]''')
        for name, text in app_files('.py'):
            for pattern in patterns:
                self.assertNotRegex(text, pattern, f'{name}: local disk does not persist on Render')

    def test_no_hardcoded_local_address(self):
        for name, text in app_files('.py', '.html', '.js'):
            for needle in ('127.0.0.1', 'localhost', ':5000'):
                self.assertNotIn(needle, text, name)
            self.assertNotRegex(text, r'http://(?!www\.w3\.org)', name)


if __name__ == '__main__':
    unittest.main()
