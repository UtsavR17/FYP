"""
Task 71: dark mode of the Admin Panel, the Supplier Portal and the Employee Portal.

Checked here: the early theme script and the button on every kind of page, no colour written
outside the variable blocks of admin.css (such a colour would stay the same in both themes), a
contrast of at least 4.5 to 1 for the text and background pairs in both themes, and, with Node when
it is installed, what admin.js and the early script do (default, button, storage blocked, another
tab, printing). Every page was also measured in Chrome in both themes at 360 and 1440 pixels.

Run from the repo root:  venv/Scripts/python -W ignore tests/test_dark_mode.py
"""
import glob
import json
import re
import shutil
import subprocess
import unittest

from harness import APP, Base, url
import test_smoke

CSS = 'app/static/css/admin.css'
JS = 'app/static/js/admin.js'
DASHBOARD = 'app/static/js/dashboard.js'
BASE = 'app/templates/layout/base.html'
COLOUR = re.compile(r'#[0-9a-fA-F]{3,8}\b|\b(?:rgb|hsl)a?\(')


def read(path):
    with open(path, encoding='utf-8') as fh:
        return fh.read()


def no_comments(css):
    return re.sub(r'/\*.*?\*/', '', css, flags=re.S)


def variables(css, selector):
    """The variables of every top-level block with exactly this selector."""
    found = {}
    for block in re.findall(r'(?:^|\})\s*' + re.escape(selector) + r'\s*\{([^{}]*)\}', no_comments(css)):
        found.update(re.findall(r'(--[\w-]+):\s*([^;]+);', block))
    return found


class Pages(Base):
    tables = staticmethod(test_smoke.tables)

    def check(self, body, name):
        head = body[:body.index('</head>')]
        self.assertEqual(body.count('data-theme-toggle'), 1, name)
        button = re.search(r'<button[^>]*data-theme-toggle[^>]*>', body).group(0)
        for part in ('type="button"', 'aria-label="Dark mode"', 'aria-pressed="false"'):
            self.assertIn(part, button, name)
        self.assertIn('theme-icon-moon', body)
        self.assertIn('theme-icon-sun', body)
        # Before every stylesheet, or a dark page would start white
        self.assertLess(head.index("setAttribute('data-bs-theme'"), head.index('rel="stylesheet"'), name)

    def test_admin_pages(self):
        for endpoint, kw in (('dashboard.index', {}), ('sale.index', {}), ('customer.edit', {'customer_id': 1}),
                             ('appointment.view', {'appt_id': 1}), ('purchase_order.view', {'po_id': 1})):
            r, body = self.get(url(endpoint, **kw))
            self.assertEqual(r.status_code, 200, endpoint)
            self.check(body, endpoint)

    def test_login_pages(self):
        for endpoint in ('auth.login', 'supplier_portal.login', 'employee_portal.login'):
            r = APP.test_client().get(url(endpoint))
            self.assertEqual(r.status_code, 200, endpoint)
            self.check(r.get_data(as_text=True), endpoint)

    def test_portal_layouts(self):
        for portal in ('supplier_portal', 'employee_portal'):
            with APP.test_request_context():
                self.check(APP.jinja_env.get_template(f'{portal}/base.html').render(
                    request=type('R', (), {'endpoint': ''}), session={}), portal)

    def test_portal_button_is_outside_the_folded_menu(self):
        """On a phone the menu is folded; the button must still be there. After it, so that the Tab key
        follows the order on a desktop screen."""
        for portal in ('supplier_portal', 'employee_portal'):
            text = read(f'app/templates/{portal}/base.html')
            menu = text[text.index('<div class="collapse navbar-collapse"'):text.index('theme_toggle.html')]
            self.assertEqual(menu.count('<div'), menu.count('</div>'), portal)


class Colours(unittest.TestCase):
    css = read(CSS)
    light = variables(css, ':root')
    dark = {**light, **variables(css, '[data-bs-theme="dark"]')}

    def test_no_colour_outside_the_variables(self):
        plain = no_comments(self.css)
        rules = re.sub(r'(?:^|(?<=\}))\s*(?::root|\[data-bs-theme="dark"\])\s*\{[^{}]*\}', '', plain)
        self.assertGreater(len(rules), 50000)
        self.assertEqual([line.strip() for line in rules.splitlines() if COLOUR.search(line)], [])

    def test_no_colour_in_templates(self):
        found = []
        for path in glob.glob('app/templates/**/*.html', recursive=True):
            text = re.sub(r'href="#[^"]*"|data-bs-target="#[^"]*"|\{#.*?#\}|<!--.*?-->', '', read(path), flags=re.S)
            found += [(path.replace('\\', '/'), c) for c in COLOUR.findall(text)]
        # The background shown while the stylesheets load
        self.assertEqual(found, [(BASE, self.dark['--content-bg'])])

    def test_every_used_variable_exists(self):
        used = set(re.findall(r'var\((--[\w-]+)', self.css))
        for path in glob.glob('app/templates/**/*.html', recursive=True):
            used |= set(re.findall(r'var\((--[\w-]+)', read(path)))
        self.assertEqual(sorted(v for v in used if not v.startswith('--bs-') and v not in self.light), [])

    def test_every_colour_has_a_dark_value(self):
        same = {'--accent', '--accent-fill', '--accent-fill-hover', '--on-accent', '--fill-neutral', '--fill-primary',
                '--fill-success', '--fill-danger', '--warning-line', '--dash-tooltip-text', '--sidebar-text-hover',
                '--sidebar-hover-bg', '--sidebar-active-border', '--sidebar-section-label', '--sidebar-scrollbar',
                '--sidebar-danger-bg', '--sidebar-danger-text'}
        own = variables(self.css, '[data-bs-theme="dark"]')
        self.assertEqual({n for n, v in self.light.items() if COLOUR.search(v) and n not in own}, same)

    # -- contrast -----------------------------------------------------------
    @staticmethod
    def rgba(value):
        if value.startswith('#'):
            return [int(value[i:i + 2], 16) for i in (1, 3, 5)] + [1]
        return [float(x) for x in re.findall(r'[\d.]+', value)]

    @classmethod
    def ratio(cls, names, text, *layers):
        """Contrast of the text variable on the layers, the first layer at the bottom."""
        base = cls.rgba(names[layers[0]])[:3]
        for layer in layers[1:]:
            *top, alpha = cls.rgba(names[layer])
            base = [t * alpha + b * (1 - alpha) for t, b in zip(top, base)]

        def light(rgb):
            r, g, b = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in (x / 255 for x in rgb)]
            return 0.2126 * r + 0.7152 * g + 0.0722 * b
        a, b = sorted((light(cls.rgba(names[text])[:3]), light(base)), reverse=True)
        return (a + 0.05) / (b + 0.05)

    def test_contrast_formula(self):
        self.assertAlmostEqual(self.ratio({'w': '#ffffff', 'b': '#000000'}, 'w', 'b'), 21)
        self.assertAlmostEqual(self.ratio({'w': '#ffffff', 'o': '#e67e22'}, 'w', 'o'), 2.85, 1)

    def test_text_contrast_in_both_themes(self):
        pairs = [(text, (surface,)) for text in ('--text-primary', '--text-secondary', '--text-muted')
                 for surface in ('--card-bg', '--content-bg', '--input-bg', '--surface-subtle', '--surface-muted',
                                 '--surface-disabled', '--surface-accent', '--success-notice', '--warning-notice',
                                 '--danger-notice', '--teal-notice')]
        pairs += [(f'--{tone}-text', (surface, f'--{tone}-bg')) for surface in ('--card-bg', '--surface-subtle')
                  for tone in ('success', 'warning', 'info', 'danger', 'neutral', 'orange', 'teal', 'sky', 'indigo')]
        pairs += [('--accent-text', (s, '--accent-soft')) for s in ('--card-bg', '--content-bg')]
        pairs += [('--text-muted', ('--card-bg', '--accent-soft')), ('--indigo-text', ('--card-bg', '--indigo-bg-strong')),
                  ('--danger-text', ('--card-bg', '--danger-row')), ('--code-text', ('--surface-subtle',)),
                  ('--bs-link-color', ('--surface-subtle',)), ('--dash-tooltip-text', ('--dash-tooltip-bg',)),
                  ('--on-accent', ('--accent-fill',)), ('--on-accent', ('--accent-fill-hover',))]
        pairs += [('--on-accent', (f'--fill-{x}',)) for x in ('neutral', 'primary', 'success', 'danger')]
        pairs += [('--sidebar-text', ('--sidebar-bg',)), ('--sidebar-section-label', ('--sidebar-bg',)),
                  ('--sidebar-active-text', ('--sidebar-bg', '--sidebar-active-bg')),
                  ('--sidebar-text-hover', ('--sidebar-bg', '--sidebar-hover-bg')),
                  ('--sidebar-danger-text', ('--sidebar-bg', '--sidebar-danger-bg'))]
        low = [(theme, text, layers, round(self.ratio(names, text, *layers), 2))
               for theme, names in (('light', self.light), ('dark', self.dark)) for text, layers in pairs
               if self.ratio(names, text, *layers) < 4.5]
        self.assertEqual(low, [])

    def test_disabled_buttons_are_not_faded(self):
        rule = re.search(r'\.btn:disabled,\s*\.btn\.disabled\s*\{([^}]*)\}', self.css).group(1)
        self.assertIn('opacity: 1', rule)
        self.assertIn('color: var(--text-muted)', rule)
        for path in glob.glob('app/templates/**/*.html', recursive=True):
            self.assertNotRegex(read(path), r'opacity:\s*0?\.', path)


class Charts(unittest.TestCase):
    js = read(DASHBOARD)

    def test_charts_are_drawn_again_with_the_new_colours(self):
        handler = self.js[self.js.index("addEventListener('themechange'"):]
        order = [handler.index(x) for x in ('animation = false', 'chart.destroy()', 'readTheme(root)', 'initSalesChart(')]
        self.assertEqual(order, sorted(order))
        self.assertEqual(self.js.count('return new Chart('), 2)

    def test_chart_colours_are_hex_in_both_themes(self):
        """hexToRgba in dashboard.js reads hex only."""
        for names in (Colours.light, Colours.dark):
            series = {n: v for n, v in names.items() if n.startswith('--dash-')}
            self.assertEqual(len(series), 10)
            for name, value in series.items():
                self.assertRegex(value, r'^#[0-9a-f]{6}$', name)
                self.assertIn(name.replace('--dash-status-', '') if 'status' in name else name, self.js.lower().replace(' ', '-'))


RUNNER = r"""
const fs = require('fs'), vm = require('vm');
const read = (path) => fs.readFileSync(path, 'utf8').replace(/\r\n/g, '\n');
const base = read('app/templates/layout/base.html');
const early = base.match(/<script>([\s\S]*?)<\/script>/)[1];
const admin = read('app/static/js/admin.js');
const code = admin.slice(admin.indexOf('(function () {'), admin.indexOf("document.addEventListener('DOMContentLoaded', function () {\n\n    // ---"));
function page(stored, blocked) {
    const attrs = {}, classes = new Set(), on = {}, docOn = {}, log = [], button = { attrs: {}, on: {} };
    button.setAttribute = (k, v) => { button.attrs[k] = v; };
    button.addEventListener = (k, f) => { button.on[k] = f; };
    const store = { theme: stored };
    const storage = { getItem: (k) => store[k] ?? null, setItem: (k, v) => { store[k] = v; } };
    const window = {
        get localStorage() { if (blocked) throw new Error('denied'); return storage; },
        addEventListener: (k, f) => { on[k] = f; },
        dispatchEvent: (e) => log.push(e.type + ':' + attrs['data-bs-theme'] + ':' + classes.has('theme-switching')),
    };
    const document = {
        documentElement: { setAttribute: (k, v) => { attrs[k] = v; }, getAttribute: (k) => attrs[k] ?? null,
            classList: { add: (c) => classes.add(c), remove: (c) => classes.delete(c) }, offsetWidth: 1 },
        querySelectorAll: () => [button], addEventListener: (k, f) => { docOn[k] = f; },
    };
    const world = vm.createContext({ window, document, Event: class { constructor(t) { this.type = t; } } });
    vm.runInContext(early, world);
    const first = attrs['data-bs-theme'];
    vm.runInContext(code, world);
    docOn.DOMContentLoaded();
    return { first, now: () => attrs['data-bs-theme'], pressed: () => button.attrs['aria-pressed'],
        click: () => button.on.click(), fire: (k, e = {}) => on[k](e), store, log, classes };
}
const out = {};
let p = page(undefined); out.default = [p.first, p.pressed()];
p.click(); out.click = [p.now(), p.pressed(), p.store.theme]; out.event = [...p.log]; out.cleared = p.classes.size;
p.click(); out.back = [p.now(), p.pressed(), p.store.theme];
p = page('dark'); out.stored = [p.first, p.pressed()];
out.unknown = page('purple').first;
p.fire('beforeprint'); p.fire('beforeprint'); out.print = [p.now(), p.store.theme];
p.fire('afterprint'); out.printed = [p.now(), p.store.theme];
p.store.theme = 'light'; p.fire('storage', { key: 'adminSidebar' }); out.otherKey = p.now();
p.fire('storage', { key: 'theme' }); out.otherTab = p.now();
p.store.theme = 'dark'; p.fire('pageshow', { persisted: false }); out.fresh = p.now();
p.fire('pageshow', { persisted: true }); out.restored = p.now();
p = page('dark'); p.fire('beforeprint'); p.store.theme = 'light'; p.fire('storage', { key: 'theme' }); p.fire('afterprint');
out.changedToLight = p.now();
p = page('light'); p.fire('beforeprint'); p.store.theme = 'dark'; p.fire('storage', { key: 'theme' });
out.changedToDark = [p.now()]; p.fire('afterprint'); out.changedToDark.push(p.now());
p = page('light'); p.fire('beforeprint'); p.fire('afterprint'); out.lightPrint = [p.now(), p.log.length];
p = page('dark', true); out.blocked = [p.first]; p.click(); out.blocked.push(p.now());
p.fire('pageshow', { persisted: true }); p.fire('storage', { key: null }); out.blocked.push(p.now());
console.log(JSON.stringify(out));
"""


@unittest.skipUnless(shutil.which('node'), 'Node is not installed')
class Behaviour(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        done = subprocess.run(['node', '-'], input=RUNNER, capture_output=True, text=True, encoding='utf-8')
        if done.returncode:
            raise AssertionError(done.stderr)
        cls.out = json.loads(done.stdout)

    def test_light_is_the_default(self):
        self.assertEqual(self.out['default'], ['light', 'false'])
        self.assertEqual(self.out['unknown'], 'light')

    def test_button_switches_and_remembers(self):
        self.assertEqual(self.out['click'], ['dark', 'true', 'dark'])
        self.assertEqual(self.out['back'], ['light', 'false', 'light'])
        self.assertEqual(self.out['stored'], ['dark', 'true'])

    def test_charts_are_told_after_the_change_and_nothing_fades(self):
        self.assertEqual(self.out['event'], ['themechange:dark:true'])
        self.assertEqual(self.out['cleared'], 0)

    def test_printing_is_light_and_does_not_change_the_choice(self):
        self.assertEqual(self.out['print'], ['light', 'dark'])
        self.assertEqual(self.out['printed'], ['dark', 'dark'])
        self.assertEqual(self.out['lightPrint'], ['light', 0])

    def test_choice_made_in_another_tab_while_printing(self):
        self.assertEqual(self.out['changedToLight'], 'light')
        self.assertEqual(self.out['changedToDark'], ['light', 'dark'])

    def test_other_tabs_and_the_back_button(self):
        self.assertEqual(self.out['otherKey'], 'dark')
        self.assertEqual(self.out['otherTab'], 'light')
        self.assertEqual(self.out['fresh'], 'light')
        self.assertEqual(self.out['restored'], 'dark')

    def test_blocked_storage(self):
        self.assertEqual(self.out['blocked'], ['light', 'dark', 'dark'])


if __name__ == '__main__':
    unittest.main(verbosity=1)
