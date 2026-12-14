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
import shutil
import sys
import tempfile
import unittest
from unittest import mock
from pathlib import Path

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
            'dialog #export-settings', 'dialog #clocking-settings', 'cycle display 1280x720', 'cycle display 390x844',
            'trouble 1280x720', 'trouble 390x844', 'check.html 1280x720', 'check.html 390x844',
            '404.html 1280x720', '404.html 390x844']))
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
        for name in ('dialog #filter-settings', 'dialog #library', 'dialog #compositions', 'dialog #export-settings',
                     'dialog #clocking-settings'):
            stops = self.report['states'][name]['tab_order']
            self.assertTrue(stops, name)
            self.assertFalse(set(stops) & set(first), (name, stops))

    def test_the_surfaces_added_since_the_first_audit(self):
        # The cycle display is a named region whose text is measured over the picture; nothing else is lost.
        for size in ('1280x720', '390x844'):
            cycles, field = self.report['states'][f'cycle display {size}'], self.report['states'][f'field {size}']
            self.assertGreater(cycles['named'], field['named'], size)
            self.assertGreater(cycles['contrast_checked'], field['contrast_checked'], size)
            self.assertEqual(cycles['tab_order'], field['tab_order'], size)
            # With nothing to play, Try again is the only stop: every control around it is set aside.
            self.assertEqual(self.report['states'][f'trouble {size}']['tab_order'], ['#trouble-retry'], size)
            # The device check frames the Studio: its link, then the frame as one stop.
            self.assertEqual(self.report['states'][f'check.html {size}']['tab_order'], ['#device-check a', '#check-frame'])
            # The 404 page lists every version as a link without an id: each stop is keyed by its path, so none repeats.
            stops = self.report['states'][f'404.html {size}']['tab_order']
            self.assertEqual(stops[:3], ['header > a', '#q', 'main > form > button'], size)
            self.assertGreater(len(stops), 3, size)
            self.assertEqual(len(stops), len(set(stops)), size)
        self.assertTrue(self.report['announcements']['cycle display'])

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
        self.assertIn('studio accessibility: passed (18 states, 0 violations)', out.getvalue())


class FaultFixture(unittest.TestCase):
    """A browser, and small pages to audit one at a time (no tests of its own)."""

    @classmethod
    def setUpClass(cls):
        from playwright.sync_api import sync_playwright
        executable = browser_executable()
        cls.pw = sync_playwright().start()
        cls.browser = silent_launch(cls.pw.chromium, executable_path=executable, headless=True,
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



class AuditFindsFaultsTests(FaultFixture):
    """One fault per page: the matching check must report it, and a clean page reports nothing."""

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

    def test_a_decorative_shadow_is_not_a_focus_ring(self):
        # Codex review of #237: the Studio's dialogs carry a permanent drop shadow; without an outline that
        # shadow is no focus indicator.
        violations = self.found(page_with('<button id="shadowed">Shadowed</button>',
                                          style='#shadowed{box-shadow:0 8px 24px rgba(0,0,0,.6)}'
                                                '#shadowed:focus-visible{outline:none}'), 'focus_order')
        self.assertFound(violations, '#shadowed shows no focus ring')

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

    def test_a_framed_page_is_one_stop(self):
        frame = ('<iframe id="inner" title="Inner page" style="width:300px;height:120px" '
                 'srcdoc="&lt;button&gt;One&lt;/button&gt;&lt;button&gt;Two&lt;/button&gt;&lt;button&gt;Three&lt;/button&gt;">'
                 '</iframe>')
        runner, page = self.load(page_with(f'<button id="before">Before</button>{frame}<button id="after">After</button>'))
        page.wait_for_function("() => document.querySelector('#inner').contentDocument.querySelectorAll('button').length === 3")
        runner.audit_state(page, 'fixture')
        self.assertEqual(runner.violations, [])
        self.assertEqual(runner.states['fixture']['tab_order'], ['#before', '#inner', '#after'])

    def test_an_untitled_frame_has_no_name(self):
        violations = self.found(page_with('<iframe id="bare" srcdoc="&lt;p&gt;x&lt;/p&gt;"></iframe>'), 'names')
        self.assertFound(violations, '#bare (Iframe) has no accessible name')

    def test_reading_order_helper(self):
        top = {'left': 0, 'top': 0, 'right': 100, 'bottom': 50}
        bottom = {'left': 0, 'top': 400, 'right': 100, 'bottom': 450}
        right = {'left': 500, 'top': 10, 'right': 600, 'bottom': 40}
        self.assertTrue(audit.before(top, bottom))
        self.assertFalse(audit.before(bottom, top))
        self.assertTrue(audit.before(top, right))
        self.assertFalse(audit.before(right, top))


class FaultyAudit(audit.Audit):
    """The audit with one fault put into every page it opens, once the page's own markup is in place."""

    def __init__(self, browser, url: str, fault: str):
        super().__init__(browser, url)
        self.script = audit.AUDIT_SCRIPT + f"\ndocument.addEventListener('DOMContentLoaded', () => {{ {fault} }});"


class AuditFindsStudioFaultsTests(unittest.TestCase):
    """Each surface the audit visits beyond the field and the first dialogs, broken on purpose in the real Studio."""

    @classmethod
    def setUpClass(cls):
        from playwright.sync_api import sync_playwright
        cls.root = Path(tempfile.mkdtemp(prefix='studio-a11y-faults-'))
        audit.audit_studio(root=cls.root, parts=())  # stages the Studio and the 404 page, audits nothing
        cls.server = audit.served(cls.root / 'site')
        cls.origin = cls.server.__enter__()
        executable = browser_executable()
        cls.pw = sync_playwright().start()
        cls.browser = silent_launch(cls.pw.chromium, executable_path=executable, headless=True,
                                    args=['--no-sandbox', '--disable-dev-shm-usage'])

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.pw.stop()
        cls.server.__exit__(None, None, None)
        shutil.rmtree(cls.root, ignore_errors=True)

    def run_part(self, fault: str, part: str) -> list[str]:
        runner = FaultyAudit(self.browser, f'{self.origin}/watch.html', fault)
        getattr(runner, part)()
        return runner.violations

    def assertFound(self, violations: list[str], *fragments: str):
        self.assertTrue(any(all(fragment in violation for fragment in fragments) for violation in violations),
                        (fragments, violations))

    def test_an_unnamed_clocking_dialog(self):
        violations = self.run_part("document.querySelector('#clocking-settings').removeAttribute('aria-labelledby');",
                                   'dialogs')
        self.assertFound(violations, 'dialog #clocking-settings', '#clocking-settings (dialog) has no accessible name')

    def test_a_cycle_display_that_talks_over_everything(self):
        violations = self.run_part("document.querySelector('#cycles').setAttribute('aria-live', 'polite');", 'cycles')
        self.assertFound(violations, 'cycle display 1280x720', '#cycles redraws many times a second inside a live region')

    def test_a_cycle_display_that_is_an_implicit_live_region(self):
        violations = self.run_part("document.querySelector('#cycles').setAttribute('role', 'status');", 'cycles')
        self.assertFound(violations, 'cycle display 1280x720', '#cycles redraws many times a second inside a live region')

    def test_a_cycle_display_inside_an_output_element(self):
        violations = self.run_part("const c = document.querySelector('#cycles'), o = document.createElement('output'); "
                                   "c.before(o); o.append(c);", 'cycles')
        self.assertFound(violations, 'cycle display 390x844', '#cycles redraws many times a second inside a live region')

    def test_a_cycle_display_behind_an_aria_live_off_boundary_is_not_live(self):
        """The nearest explicit aria-live decides: "off" inside a polite region turns announcements off."""
        violations = self.run_part(
            "const c = document.querySelector('#cycles'), outer = document.createElement('div'), "
            "inner = document.createElement('div'); outer.setAttribute('aria-live', 'polite'); "
            "inner.setAttribute('aria-live', 'off'); c.before(outer); outer.append(inner); inner.append(c);", 'cycles')
        self.assertFalse([violation for violation in violations if 'inside a live region' in violation], violations)

    def test_a_cycle_display_inside_a_status_region_with_an_off_boundary_is_not_live(self):
        violations = self.run_part(
            "const c = document.querySelector('#cycles'), outer = document.createElement('div'), "
            "inner = document.createElement('div'); outer.setAttribute('role', 'status'); "
            "inner.setAttribute('aria-live', 'off'); c.before(outer); outer.append(inner); inner.append(c);", 'cycles')
        self.assertFalse([violation for violation in violations if 'inside a live region' in violation], violations)

    def test_a_cycle_display_inside_a_polite_region_with_no_off_boundary_is_live(self):
        violations = self.run_part(
            "const c = document.querySelector('#cycles'), outer = document.createElement('div'), "
            "inner = document.createElement('div'); outer.setAttribute('aria-live', 'polite'); "
            "c.before(outer); outer.append(inner); inner.append(c);", 'cycles')
        self.assertFound(violations, 'cycle display 1280x720', '#cycles redraws many times a second inside a live region')

    def test_a_trouble_panel_whose_shortcuts_still_open_a_dialog(self):
        violations = self.run_part(
            "document.addEventListener('keydown', event => { if (event.key === 'g' && "
            "!document.querySelector('#trouble').hidden) document.querySelector('#clocking-settings').showModal(); }, true);",
            'trouble')
        self.assertFound(violations, 'trouble 1280x720',
                         'shortcut keys behind the trouble panel opened #clocking-settings')

    def test_a_trouble_panel_that_leaves_the_controls_reachable(self):
        violations = self.run_part(
            "new MutationObserver(changes => changes.forEach(change => change.target.removeAttribute('inert')))"
            ".observe(document.body, {subtree: true, attributeFilter: ['inert']});", 'trouble')
        self.assertFound(violations, 'trouble 390x844', 'focus reaches #trouble after #corner')

    def test_an_untitled_device_check_frame(self):
        violations = self.run_part("const frame = document.querySelector('#check-frame'); "
                                   "if (frame) frame.removeAttribute('title');", 'pages')
        self.assertFound(violations, 'check.html 1280x720', '#check-frame (Iframe) has no accessible name')

    def test_a_faint_not_found_page(self):
        violations = self.run_part("if (location.pathname.endsWith('404.html')) "
                                   "document.body.style.setProperty('color', '#222', 'important');", 'pages')
        self.assertFound(violations, '404.html 390x844', 'text contrast')



GOOD_PUBLIC_PAGE = (
    '<!doctype html><html lang="en"><head><meta charset="utf-8"><title>About</title><style>'
    'body{margin:0;background:#fff;color:#111;font:16px system-ui}a{color:#039}'
    ':focus-visible{outline:2px solid #039;outline-offset:2px}'
    '@media (prefers-color-scheme:dark){body{background:#000;color:#fff}a{color:#9cf}:focus-visible{outline-color:#9cf}}'
    '</style></head><body><header><a href="/">SIMVLTANEA home</a></header><main><h1>About</h1>'
    '<h2>Why</h2><p>Loops on their own clocks.</p><img src="x.png" alt="A still of four panels">'
    '</main></body></html>')


class PublicPageStructureTests(FaultFixture):
    """#373: the structure checks fail a page with one planted fault each, and pass a sound page."""

    def test_a_sound_page_has_no_structure_findings(self):
        self.assertEqual(self.found(GOOD_PUBLIC_PAGE, 'structure'), [])

    def test_a_missing_alt_fails(self):
        self.assertFound(self.found(GOOD_PUBLIC_PAGE.replace(' alt="A still of four panels"', ''), 'structure'),
                         'is an image with no alt attribute')

    def test_an_empty_alt_is_decoration_and_passes(self):
        self.assertEqual(self.found(GOOD_PUBLIC_PAGE.replace('alt="A still of four panels"', 'alt=""'), 'structure'), [])

    def test_a_missing_h1_fails(self):
        runner, page = self.load(GOOD_PUBLIC_PAGE.replace('<h1>About</h1>', ''))
        runner.names(page, 'fixture')
        self.assertFound(runner.violations, 'the page needs exactly one h1')
        self.assertFound(self.found(GOOD_PUBLIC_PAGE.replace('<h1>About</h1>', ''), 'structure'),
                         'is the first heading but is level 2, not 1')

    def test_the_h1_of_a_hidden_view_is_not_a_second_h1(self):
        shell = GOOD_PUBLIC_PAGE.replace('</main>', '<section hidden><h1>Process</h1></section></main>')
        runner, page = self.load(shell)
        runner.names(page, 'fixture')
        self.assertEqual([item for item in runner.violations if 'h1' in item], [])
        self.assertEqual(self.found(shell, 'structure'), [])

    def test_a_second_visible_h1_fails(self):
        runner, page = self.load(GOOD_PUBLIC_PAGE.replace('</main>', '<section><h1>Process</h1></section></main>'))
        runner.names(page, 'fixture')
        self.assertFound(runner.violations, 'the page needs exactly one h1')

    def test_a_skipped_heading_level_fails(self):
        self.assertFound(self.found(GOOD_PUBLIC_PAGE.replace('<h2>Why</h2>', '<h3>Why</h3>'), 'structure'),
                         'is level 3 after level 1 (a level is skipped)')

    def test_a_page_without_a_main_landmark_fails(self):
        self.assertFound(self.found(GOOD_PUBLIC_PAGE.replace('<main>', '<div>').replace('</main>', '</div>'), 'structure'),
                         'exactly one main landmark, not 0')

    def test_text_outside_every_landmark_fails_and_a_live_region_is_exempt(self):
        outside = GOOD_PUBLIC_PAGE.replace('</main>', '</main><p>Stray words</p>')
        self.assertFound(self.found(outside, 'structure'), 'holds text outside every landmark')
        status = GOOD_PUBLIC_PAGE.replace('</main>', '</main><p role="status">Saved</p>')
        self.assertEqual(self.found(status, 'structure'), [])

    def test_unhelpful_and_ambiguous_link_names_fail(self):
        generic = GOOD_PUBLIC_PAGE.replace('</main>', '<a href="/more">click here</a></main>')
        self.assertFound(self.found(generic, 'structure'), 'do not say where it goes')
        twins = GOOD_PUBLIC_PAGE.replace('</main>', '<a href="/a">Details</a><a href="/b">Details</a></main>')
        self.assertFound(self.found(twins, 'structure'), 'both named "Details" but go to different places')

    def test_two_navigations_must_be_told_apart(self):
        navs = GOOD_PUBLIC_PAGE.replace('</main>', '</main><nav><a href="/a">A page</a></nav><nav><a href="/b">B page</a></nav>')
        self.assertFound(self.found(navs, 'structure'), 'not told apart by a unique name')

    def test_motion_under_reduced_motion_fails(self):
        moving = GOOD_PUBLIC_PAGE.replace('</style>', '@keyframes spin{to{transform:rotate(1turn)}}'
                                          'h1{animation:spin 2s linear infinite}</style>')
        context = self.browser.new_context(viewport={'width': 800, 'height': 600}, reduced_motion='reduce')
        self.addCleanup(context.close)
        page = context.new_page()
        page.set_content(moving)
        page.add_script_tag(content=audit.AUDIT_SCRIPT)
        runner = audit.Audit(self.browser, 'about:blank')
        runner.motion(page, 'fixture')
        self.assertFound(runner.violations, 'runs spin under prefers-reduced-motion')
        page.set_content(GOOD_PUBLIC_PAGE)
        page.add_script_tag(content=audit.AUDIT_SCRIPT)
        clean = audit.Audit(self.browser, 'about:blank')
        clean.motion(page, 'fixture')
        self.assertEqual(clean.violations, [])

    def test_the_folded_away_parts_of_a_page_are_not_tab_stops_until_opened(self):
        folded = GOOD_PUBLIC_PAGE.replace('</main>', '<details><summary>More</summary><a href="/x">Inside</a></details></main>')
        runner, page = self.load(folded)
        self.assertEqual(page.evaluate('StudioAccessibilityAudit.tabbable()'), ['a', 'summary'])
        page.evaluate("document.querySelector('details').open = true")
        self.assertEqual(page.evaluate('StudioAccessibilityAudit.tabbable()'), ['a', 'summary', 'a'])


class PublicSiteAuditTests(unittest.TestCase):
    """The whole walk: the pages of the built site, and a planted site, through ``audit_public_site``."""

    def audit_pages(self, **pages: str) -> dict:
        site = Path(tempfile.mkdtemp(prefix='public-audit-'))
        self.addCleanup(shutil.rmtree, site, ignore_errors=True)
        for name, text in pages.items():
            (site / name.replace('_html', '.html')).write_text(text, encoding='utf-8')
        return audit.audit_public_site(site)

    def test_every_page_the_build_emits_outside_the_studio_passes(self):
        root = Path(tempfile.mkdtemp(prefix='public-audit-build-'))
        self.addCleanup(shutil.rmtree, root, ignore_errors=True)
        report = audit.audit_public_site(root=root)
        self.assertEqual(report['violations'], [])
        self.assertTrue(report['passed'])
        self.assertEqual(report['schema'], 'simvltanea.public-pages-accessibility/1')
        self.assertIn('iterations.html', report['pages'])
        self.assertEqual(len([name for name in report['pages']
                              if name.startswith('iterations/') and not name.startswith('iterations/era/')]), 12)
        self.assertEqual(sorted(name for name in report['pages'] if name.startswith('iterations/era/')),
                         [f'iterations/era/{era}/index.html' for era in ('portvs', 'simvltanea', 'tripticks')])
        for name in report['pages']:
            for size in ('1280x720', '390x844'):
                for scheme in ('light', 'dark'):
                    self.assertIn(f'{name} {size} {scheme}', report['states'])
            self.assertIn(f'{name} reduced motion', report['states'])

    def test_a_sound_page_passes_in_both_schemes(self):
        report = self.audit_pages(about_html=GOOD_PUBLIC_PAGE)
        self.assertEqual(report['violations'], [])
        self.assertEqual(sorted(report['states']), sorted(
            [f'about.html {size} {scheme}' for size in ('1280x720', '390x844') for scheme in ('light', 'dark')]
            + ['about.html reduced motion']))

    def test_a_planted_missing_alt_and_missing_h1_each_fail(self):
        report = self.audit_pages(about_html=GOOD_PUBLIC_PAGE.replace(' alt="A still of four panels"', ''),
                                  process_html=GOOD_PUBLIC_PAGE.replace('<h1>About</h1>', '<h2>About</h2>'))
        self.assertFalse(report['passed'])
        text = '\n'.join(report['violations'])
        self.assertIn('about.html 1280x720 light: ', text)
        self.assertIn('is an image with no alt attribute', text)
        self.assertIn('process.html 1280x720 dark: the page needs exactly one h1', text)

    def test_a_page_that_fails_only_in_the_dark_scheme_fails(self):
        dark_only = GOOD_PUBLIC_PAGE.replace('a{color:#9cf}', 'a{color:#012}')
        report = self.audit_pages(about_html=dark_only)
        self.assertFalse(report['passed'])
        self.assertTrue(all(' dark: ' in violation for violation in report['violations']), report['violations'])
        self.assertTrue(any('contrast' in violation for violation in report['violations']))

    def test_a_site_with_no_public_page_fails_rather_than_passes_empty(self):
        report = self.audit_pages(watch_html=GOOD_PUBLIC_PAGE)  # a Studio page: audited elsewhere
        self.assertFalse(report['passed'])
        self.assertIn('no public page', report['violations'][0])

    def test_a_directory_that_is_not_a_site_is_a_setup_failure(self):
        with self.assertRaises(audit.AuditSetupError):
            audit.audit_public_site(Path('/nonexistent-site-for-audit'))


class BrowserBeforePlaywrightTests(unittest.TestCase):
    """Codex review of #237: with only Playwright's bundled Chromium installed, browser_executable() opens its own
    sync_playwright() to find it, which Playwright refuses once another is running. The suites resolve first."""

    def test_each_suite_resolves_the_browser_before_starting_playwright(self):
        module, real = sys.modules[__name__], browser_executable

        def bundled_only() -> str:
            from playwright.sync_api import sync_playwright
            with sync_playwright():  # what the resolver does when no browser is pinned or on PATH
                pass
            return real()

        with mock.patch.object(module, 'browser_executable', bundled_only):
            for suite in (AuditFindsFaultsTests, AuditFindsStudioFaultsTests, PublicPageStructureTests):
                with self.subTest(suite=suite.__name__):
                    suite.setUpClass()
                    suite.tearDownClass()


if __name__ == '__main__':
    unittest.main()
