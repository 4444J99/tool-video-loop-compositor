"""The Studio accessibility audit (issue 220): the staged Studio passes it, and each check fails a broken page.

The Studio half stages and serves the real Studio and runs the whole audit in headless Chromium, as
``python3 -m tools.verification.verify_studio_accessibility`` does. The other half gives the audit small pages
with one fault each, so a check that silently stopped finding anything would fail here.

Requires Python Playwright and a Chromium (``PORTVS_BROWSER_EXECUTABLE`` or one on PATH). Missing tools fail;
nothing skips.
"""
from __future__ import annotations

import contextlib
import io
import unittest

from simvltanea.browser import silent_launch
from tools.verification import verify_studio_accessibility as audit
from tools.verification.verify_library_playback import browser_executable

ACCESSIBLE = '''<!doctype html><html lang="en"><head><title>Fixture</title><style>
body{margin:0;background:#000;color:#fff;font:16px system-ui}
button{background:#000;color:#fff;border:1px solid #fff;padding:8px}
:focus-visible{outline:2px solid #fff;outline-offset:2px}
</style></head><body><main><h1>Fixture</h1>
<div role="toolbar" aria-label="Tools" style="display:flex;gap:8px"><button id="one">One</button><button id="two">Two</button></div>
<p id="said" role="status" aria-live="polite"></p>
</main></body></html>'''


def page_with(body: str, style: str = '', head: str = '') -> str:
    return (f'<!doctype html><html lang="en"><head><title>Fixture</title>{head}<style>body{{margin:0;background:#000;'
            f'color:#fff;font:16px system-ui}}button{{background:#000;color:#fff;border:1px solid #fff;padding:8px}}'
            f':focus-visible{{outline:2px solid #fff;outline-offset:2px}}{style}</style></head><body><main><h1>Fixture</h1>'
            f'{body}</main></body></html>')


class StudioAuditTests(unittest.TestCase):
    """The staged Studio, audited end to end."""

    @classmethod
    def setUpClass(cls):
        cls.report = audit.audit_studio()

    def test_the_studio_passes_every_check(self):
        self.assertEqual(self.report['violations'], [])
        self.assertTrue(self.report['passed'])
        self.assertEqual(self.report['schema'], 'simvltanea.studio-accessibility/1')
        self.assertEqual(sorted(self.report['states']), sorted([
            'first visit 1280x720', 'first visit 390x844', 'field 1280x720', 'field 390x844',
            'dialog #about', 'dialog #filter-settings', 'dialog #library', 'dialog #compositions',
            'dialog #export-settings']))
        for name, record in self.report['states'].items():
            self.assertGreater(record['named'], 0, name)
            self.assertGreater(record['contrast_checked'], 0, name)

    def test_every_live_change_is_announced(self):
        expected = {'sound on at the first press', 'a panel tapped for a new clip', *(name for name, _ in audit.ANNOUNCED_KEYS)}
        self.assertEqual(set(self.report['announcements']), expected)
        self.assertTrue(all(self.report['announcements'].values()), self.report['announcements'])

    def test_focus_follows_the_layout(self):
        first = self.report['states']['first visit 1280x720']['tab_order']
        # The welcome card is the first stop; the page toolbar at the top comes before the control bar below.
        self.assertEqual(first[0], '#welcome-play')
        field = self.report['states']['field 1280x720']['tab_order']
        self.assertLess(field.index('#help'), field.index('#play'))
        self.assertEqual(field[field.index('#play'):field.index('#play') + 4], ['#play', '#shuffle', '#fewer', '#more'])
        # A modal dialog keeps Tab inside it: none of its stops is a control of the page behind.
        for name in ('dialog #filter-settings', 'dialog #library', 'dialog #compositions', 'dialog #export-settings'):
            stops = self.report['states'][name]['tab_order']
            self.assertTrue(stops, name)
            self.assertFalse(set(stops) & set(first), (name, stops))

    def test_the_report_is_the_same_bytes_every_time(self):
        once = audit.audit_studio(parts=('first_visit', 'dialogs'))
        again = audit.audit_studio(parts=('first_visit', 'dialogs'))
        self.assertEqual(audit.report_text(once), audit.report_text(again))
        self.assertEqual(once['states']['first visit 1280x720'], self.report['states']['first visit 1280x720'])
        self.assertNotIn('127.0.0.1', audit.report_text(once))

    def test_unknown_parts_are_refused(self):
        with self.assertRaises(ValueError):
            audit.Audit(None, 'http://127.0.0.1/').run(('everything',))

    def test_command_reports_the_verdict(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = audit.main([])
        self.assertEqual(code, 0, out.getvalue())
        self.assertIn('studio accessibility: passed (9 states, 0 violations)', out.getvalue())


class AuditFindsFaultsTests(unittest.TestCase):
    """One fault per page: the matching check must report it, and a clean page reports nothing."""

    @classmethod
    def setUpClass(cls):
        from playwright.sync_api import sync_playwright
        cls.pw = sync_playwright().start()
        cls.browser = silent_launch(cls.pw.chromium, executable_path=browser_executable(), headless=True,
                                    args=['--no-sandbox', '--disable-dev-shm-usage'])

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.pw.stop()

    def load(self, html: str):
        context = self.browser.new_context(viewport={'width': 800, 'height': 600})
        self.addCleanup(context.close)
        page = context.new_page()
        page.set_content(html)
        page.add_script_tag(content=audit.AUDIT_SCRIPT)
        return audit.Audit(self.browser, 'about:blank'), page

    def found(self, html: str, check: str, *args) -> list[str]:
        runner, page = self.load(html)
        getattr(runner, check)(page, 'fixture', *args)
        return runner.violations

    def assertFound(self, violations: list[str], fragment: str):
        self.assertTrue(any(fragment in violation for violation in violations), (fragment, violations))

    def test_a_clean_page_has_no_findings(self):
        runner, page = self.load(ACCESSIBLE)
        runner.audit_state(page, 'fixture')
        self.assertEqual(runner.violations, [])
        self.assertEqual(runner.states['fixture']['tab_order'], ['#one', '#two'])

    def test_unnamed_controls_and_unsayable_names(self):
        violations = self.found(page_with('<button id="icon"><svg width="20" height="20"></svg></button>'
                                          '<button id="cross" aria-label="×">x</button>'), 'names')
        self.assertFound(violations, '#icon (button) has no accessible name')
        self.assertFound(violations, '#cross (button) has no accessible name (only "×")')

    def test_missing_states(self):
        violations = self.found(page_with(
            '<div role="radiogroup" aria-label="Pick"><div id="r" role="radio" tabindex="0">A</div></div>'
            '<button id="pop" aria-haspopup="dialog">Open</button>'
            '<input id="s" type="range" aria-label="Level">'), 'names')
        self.assertFound(violations, '#r (radio) exposes no checked state')
        self.assertFound(violations, '#pop opens a popup but has no aria-expanded and aria-controls')

    def test_broken_references_and_page_structure(self):
        html = ('<!doctype html><html><head><title> </title></head><body>'
                '<button aria-describedby="nowhere">Go</button><p id="twice">a</p><p id="twice">b</p>'
                '<button tabindex="3">Jump</button><div aria-live="assertive">x</div>'
                '<div aria-hidden="true"><button id="hid">Hidden</button></div></body></html>')
        violations = self.found(html, 'names')
        for fragment in ('aria-describedby names a missing id "nowhere"', 'id "twice" is used 2 times',
                         'positive tabindex', 'interrupts (assertive)', 'the page declares no language',
                         'the page has no title', 'exactly one h1', 'no main landmark',
                         '#hid is focusable inside aria-hidden content'):
            self.assertFound(violations, fragment)

    def test_low_contrast_text_and_icons(self):
        violations = self.found(page_with(
            '<p id="grey" style="color:#777;background:#888">Grey on grey</p>'
            '<div style="position:fixed;bottom:0;background:rgba(0,0,0,.3)"><p id="glass">Over the picture</p></div>'
            '<button id="faint" aria-label="Faint" style="color:#222"><svg width="20" height="20"></svg></button>'
            '<button id="off" disabled style="color:#111">Off</button>'), 'contrast')
        self.assertFound(violations, '#grey text contrast')
        # White text on a light veil fails once the picture behind it is white.
        self.assertFound(violations, '#glass text contrast')
        self.assertFound(violations, '#faint icon contrast')
        self.assertFalse(any('#off' in violation for violation in violations), violations)

    def test_missing_focus_ring(self):
        violations = self.found(page_with('<button id="plain">Plain</button>', style='#plain:focus-visible{outline:none}'),
                                'focus_order')
        self.assertFound(violations, '#plain shows no focus ring')

    def test_focus_against_the_layout(self):
        violations = self.found(page_with(
            '<div role="toolbar" aria-label="Reversed" style="display:flex;flex-direction:row-reverse;width:300px">'
            '<button id="a">A</button><button id="b">B</button></div>'), 'focus_order')
        self.assertFound(violations, 'focus moves from #a left to #b')
        violations = self.found(page_with(
            '<section id="low" aria-label="Low" style="position:fixed;bottom:0"><button>Low</button></section>'
            '<section id="high" aria-label="High" style="position:fixed;top:0"><button>High</button></section>'),
            'focus_order')
        self.assertFound(violations, 'focus reaches #high after #low, but #high comes first on screen')

    def test_a_wrapping_toolbar_reads_row_by_row(self):
        # The phone dock wraps: the step from the end of one row to the start of the next is reading order.
        violations = self.found(page_with(
            '<div role="toolbar" aria-label="Wrapped" style="display:flex;flex-wrap:wrap;width:100px">'
            '<button id="a" style="width:44px;height:44px">A</button><button id="b" style="width:44px;height:44px">B</button>'
            '<button id="c" style="width:44px;height:44px">C</button></div>'), 'focus_order')
        self.assertFalse([v for v in violations if 'focus moves' in v], violations)

    def test_a_focus_trap(self):
        violations = self.found(page_with(
            '<input id="trap" aria-label="Trap"><button id="after">After</button>',
            head='<script>addEventListener("keydown", e => { if (e.key === "Tab" && document.activeElement.id === "trap") '
                 'e.preventDefault(); }, true);</script>'), 'focus_order', '#trap')
        self.assertFound(violations, 'never reached')

    def test_a_dialog_that_strands_focus(self):
        runner, page = self.load(page_with(
            '<button id="open" aria-haspopup="dialog" aria-expanded="false" aria-controls="box">Open</button>'
            '<div id="box" role="dialog" aria-label="Box" hidden><button>Inside</button></div>'))
        # It shows the box but leaves focus on the button.
        page.evaluate('''() => { const open = document.querySelector("#open"), box = document.querySelector("#box");
          open.addEventListener("click", () => { box.hidden = false; open.setAttribute("aria-expanded", "true"); }); }''')
        runner.check_dialog(page, '#open', '#box')
        self.assertFound(runner.violations, 'opening #box from the keyboard did not move focus into it')

    def test_a_change_nobody_hears(self):
        runner, page = self.load(page_with(
            '<button id="quiet">Quiet</button><button id="loud">Loud</button><p id="note"></p>'
            '<p id="said" role="status" aria-live="polite"></p>'))
        page.evaluate('''() => {
          document.querySelector("#quiet").onclick = () => { document.querySelector("#note").textContent = "changed"; };
          document.querySelector("#loud").onclick = () => { document.querySelector("#said").textContent = "Changed."; };
          StudioAccessibilityAudit.listen(); }''')
        self.assertFalse(runner.check_announced(page, 'fixture', 'quiet', lambda: page.click('#quiet')))
        self.assertTrue(runner.check_announced(page, 'fixture', 'loud', lambda: page.click('#loud')))
        self.assertEqual(runner.violations, ['fixture: quiet changes the Studio without a polite announcement'])

    def test_reading_order_helper(self):
        top = {'left': 0, 'top': 0, 'right': 100, 'bottom': 50}
        bottom = {'left': 0, 'top': 400, 'right': 100, 'bottom': 450}
        right = {'left': 500, 'top': 10, 'right': 600, 'bottom': 40}
        self.assertTrue(audit.before(top, bottom))
        self.assertFalse(audit.before(bottom, top))
        self.assertTrue(audit.before(top, right))
        self.assertFalse(audit.before(right, top))


if __name__ == '__main__':
    unittest.main()
