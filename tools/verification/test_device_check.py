"""The device check page, its receipt and the receipt verifier (issue 231)."""
from __future__ import annotations

import contextlib
import copy
import hashlib
import io
import json
import re
import shutil
import sys
import types
import unittest
from unittest import mock
from pathlib import Path

from simvltanea import subprocess_retry as retry
from simvltanea.browser import STUDIO_FILES, browser_executable, silent_launch, stage_studio
from simvltanea.browser.browser_check import CHECK_CONTENT_SECURITY_POLICY, CHECK_FILES, CHECK_HTML
from simvltanea.browser.browser_studio import INDEX_HTML, studio_files
from tools.paths import PROOFS_DIR, REPO_ROOT
from tools.publishing.build_studio_site import source_commit
from tools.publishing.stage_library_site import FORBIDDEN_METADATA
from tools.verification import run_device_check as runner
from tools.verification import verify_device_receipt as verifier

SCRIPT = REPO_ROOT / 'src' / 'simvltanea' / 'browser' / 'browser.check.js'
ROOT = PROOFS_DIR / 'device-check-tests'
needs_ffmpeg = unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'),
                                   'ffmpeg/ffprobe not installed (system prerequisite)')
needs_node = unittest.skipUnless(shutil.which('node'), 'node not installed')

IPHONE = ('Mozilla/5.0 (iPhone; CPU iPhone OS 18_1 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) '
          'Version/18.1 Mobile/15E148 Safari/604.1')
IPHONE_CHROME = ('Mozilla/5.0 (iPhone; CPU iPhone OS 17_6_1 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) '
                 'CriOS/131.0.6778.73 Mobile/15E148 Safari/604.1')
IPAD_DESKTOP = ('Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) '
                'Version/18.2 Safari/605.1.15')
ANDROID = ('Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 (KHTML, like Gecko) '
           'Chrome/131.0.0.0 Mobile Safari/537.36')


def node(expression: str):
    """Evaluate ``expression`` with the page script's API bound to ``check``; returns its JSON value."""
    program = (f'require({json.dumps(str(SCRIPT))}); const check = globalThis.SimvltaneaDeviceCheck;\n'
               f'process.stdout.write(JSON.stringify((() => {{ {expression} }})()));')
    done = retry.run(['node', '-e', program], capture_output=True, text=True, timeout=60)
    if done.returncode != 0:
        raise AssertionError(done.stderr)
    return json.loads(done.stdout)


def finished_run(**changes) -> dict:
    """A complete, passing set of measurements, as the page hands them to ``receipt``."""
    run = {'seconds': 60, 'settle_ms': 1200, 'sound_started': True, 'orientation_changes': 2, 'hidden_ms': 0, 'resets': [], 'errors': [],
           'panels': [{'panel': number, 'clip': f'{number:012x}', 'started': True, 'method': 'frame-callback',
                       'frames': 1400, 'samples': 600, 'advancing_samples': 598, 'rms_micro': 20000 + number,
                       'stalls_ms': [], 'longest_stall_ms': 210} for number in range(1, 5)]}
    run.update(changes)
    return run


CONTEXT = {'commit': None, 'device': {'user_agent': IPHONE, 'platform': 'iPhone', 'os': 'iOS 18.1',
                                      'browser': 'Safari 18.1', 'engine': 'WebKit', 'touch_points': 5},
           'viewport': {'width': 390, 'height': 844, 'pixel_ratio_percent': 300}}


def make_receipt(run: dict | None = None, commit: str | None = None) -> dict:
    context = {**CONTEXT, 'commit': commit or source_commit()}
    return node(f'return check.receipt({json.dumps(run or finished_run())}, {json.dumps(context)});')


@needs_node
class ReceiptFormatTests(unittest.TestCase):
    """The page's canonical JSON and SHA-256 are the verifier's, byte for byte."""

    def test_page_sha256_matches_hashlib_at_every_padding_edge(self):
        texts = ['', 'abc', 'a' * 55, 'a' * 56, 'a' * 63, 'a' * 64, 'a' * 65, 'café ✓ 日本', 'x' * 1000]
        hashes = node(f'return {json.dumps(texts)}.map(check.sha256Hex);')
        self.assertEqual(hashes, [hashlib.sha256(text.encode()).hexdigest() for text in texts])

    def test_canonical_json_is_the_verifiers(self):
        value = {'b': [1, {'z': None, 'a': True}], 'a': 'é "quoted" \\ /', 'c': -7, 'd': {}}
        self.assertEqual(node(f'return check.canonical({json.dumps(value)});'), verifier.canonical(value))

    def test_receipts_carry_integers_only(self):
        with self.assertRaises(AssertionError):
            node('return check.canonical({rms: 0.5});')
        receipt = make_receipt()
        receipt['panels'][0]['rms_micro'] = 0.5
        path = ROOT / 'fraction.json'
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(receipt))
        with self.assertRaises(verifier.Unreadable):
            verifier.load(path)

    def test_the_same_results_give_the_same_bytes(self):
        first = node(f'const r = check.receipt({json.dumps(finished_run())}, {json.dumps({**CONTEXT, "commit": "a" * 40})});'
                     'return check.canonical(r);')
        again = node(f'const r = check.receipt({json.dumps(finished_run())}, {json.dumps({**CONTEXT, "commit": "a" * 40})});'
                     'return check.canonical(r);')
        self.assertEqual(first, again)
        receipt = json.loads(first)
        self.assertEqual(verifier.canonical(receipt), first)
        self.assertEqual(verifier.digest(receipt), receipt['digest'])

    def test_a_passing_receipt_is_accepted_and_a_tampered_copy_refused(self):
        receipt = make_receipt()
        self.assertEqual(verifier.check(receipt), [])
        self.assertEqual(verifier.check(receipt, platform='iPhone'), [])
        tampered = copy.deepcopy(receipt)
        tampered['panels'][2]['frames'] += 1
        self.assertIn('the digest does not match the receipt: it was edited or copied incompletely',
                      verifier.check(tampered))

    def test_failing_items_are_refused_even_with_a_true_digest(self):
        run = finished_run(orientation_changes=0)
        receipt = make_receipt(run)
        self.assertFalse(receipt['passed'])
        problems = verifier.check(receipt)
        self.assertIn('orientation failed: The screen was not turned during the check.', problems)
        self.assertIn('the receipt says the check did not pass', problems)
        # Flipping the verdict by hand breaks the digest.
        forged = copy.deepcopy(receipt)
        forged['passed'] = True
        forged['results'][4]['passed'] = True
        self.assertIn('the digest does not match the receipt: it was edited or copied incompletely',
                      verifier.check(forged))

    def test_the_commit_must_exist_here(self):
        self.assertIn(f'commit {"0" * 40} does not exist in this repository',
                      verifier.check(make_receipt(commit='0' * 40)))
        unnamed = node(f'return check.receipt({json.dumps(finished_run())}, {json.dumps(CONTEXT)});')
        self.assertIn('the receipt names no build commit (open check.html on a site built by build_studio_site)',
                      verifier.check(unnamed))

    def test_platform_can_be_required(self):
        receipt = make_receipt()
        self.assertEqual(verifier.check(receipt, platform='iPhone'), [])
        self.assertIn('the receipt was made on iPhone, not iPad', verifier.check(receipt, platform='iPad'))

    def test_command_line_exit_codes(self):
        ROOT.mkdir(parents=True, exist_ok=True)
        good, bad, junk = ROOT / 'good.json', ROOT / 'bad.json', ROOT / 'junk.json'
        receipt = make_receipt()
        good.write_text(verifier.canonical(receipt) + '\n')
        bad.write_text(verifier.canonical({**receipt, 'seconds': 59}))
        junk.write_text('not a receipt')
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(verifier.main([str(good), '--platform', 'iPhone']), 0)
            self.assertEqual(verifier.main([str(bad)]), verifier.EXIT_REFUSED)
        self.assertIn('ACCEPTED: iPhone, iOS 18.1, Safari 18.1 (WebKit), viewport 390x844', out.getvalue())
        self.assertIn('REFUSED', out.getvalue())
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(verifier.main([str(junk)]), verifier.EXIT_UNREADABLE)


@needs_node
class JudgingTests(unittest.TestCase):
    """Each item passes or fails in plain words."""

    def results(self, **changes):
        return {row['item']: (row['passed'], row['words'])
                for row in node(f'return check.judge({json.dumps(finished_run(**changes))});')}

    def test_a_complete_run_passes_every_item_in_order(self):
        rows = node(f'return check.judge({json.dumps(finished_run())});')
        self.assertEqual([row['item'] for row in rows], list(verifier.ITEMS))
        self.assertTrue(all(row['passed'] for row in rows))
        self.assertEqual(rows[4]['words'], 'The screen was turned 2 times and no loop was reset or replaced.')

    def test_each_failure_is_named(self):
        run = finished_run()
        run['panels'][1].update(longest_stall_ms=2500, stalls_ms=[2500])
        self.assertEqual(self.results(panels=run['panels'])['stalls'],
                         (False, 'Panel 2 (clip 000000000002) froze for 2.5 s.'))
        self.assertEqual(self.results(sound_started=False)['sound'], (False, 'Sound did not start after the tap.'))
        quiet = finished_run()['panels']
        quiet[3]['rms_micro'] = 0
        self.assertEqual(self.results(panels=quiet)['sound'],
                         (False, 'Panel 4 (clip 000000000004) carried no sound into the mix.'))
        self.assertEqual(self.results(hidden_ms=4200)['foreground'],
                         (False, 'The page was off screen for 4.2 s, so the run does not count.'))
        self.assertEqual(self.results(resets=[{'words': 'Panel 1 was restarted (clip 000000000001).'}])['orientation'],
                         (False, 'Panel 1 was restarted (clip 000000000001).'))
        slow = finished_run()['panels']
        slow[0]['frames'] = 120
        self.assertEqual(self.results(panels=slow)['frames'], (False, 'Panel 1 (clip 000000000001) showed too few new frames.'))
        polled = finished_run()['panels']
        for panel in polled:
            panel.update(method='current-time', frames=0)
        self.assertTrue(self.results(panels=polled)['frames'][0], 'currentTime progress counts without frame callbacks')

    def test_device_descriptor_from_the_user_agent(self):
        cases = node(f'''return [[{json.dumps(IPHONE)}, 5], [{json.dumps(IPHONE_CHROME)}, 5], [{json.dumps(IPAD_DESKTOP)}, 5],
          [{json.dumps(IPAD_DESKTOP)}, 0], [{json.dumps(ANDROID)}, 5]].map(([ua, touch]) => check.describeDevice(ua, touch));''')
        summary = [(case['platform'], case['os'], case['browser'], case['engine']) for case in cases]
        self.assertEqual(summary, [('iPhone', 'iOS 18.1', 'Safari 18.1', 'WebKit'),
                                   ('iPhone', 'iOS 17.6.1', 'Chrome 131.0.6778.73', 'WebKit'),
                                   ('iPad', 'iPadOS 18.2', 'Safari 18.2', 'WebKit'),
                                   ('Mac', 'macOS 10.15.7', 'Safari 18.2', 'WebKit'),
                                   ('Android', 'Android 14', 'Chrome 131.0.0.0', 'Blink')])
        self.assertEqual(cases[0]['user_agent'], IPHONE)


@needs_node
class MeasurementTests(unittest.TestCase):
    """The page's measurements, each as the page takes it (Codex review of #261)."""

    def test_a_hidden_interval_between_samples_is_counted(self):
        # Hidden at 1000 ms and visible again at 1400 ms, with no sample in between.
        self.assertEqual(node('const c = check.visibilityClock(true, 0); c.change(false, 1000); c.change(true, 1400);'
                              'return c.total(60000);'), 400)

    def test_a_page_still_hidden_at_the_end_counts_to_the_end(self):
        self.assertEqual(node('const c = check.visibilityClock(true, 0); c.change(false, 59000); return c.total(60000);'),
                         1000)
        self.assertEqual(node('const c = check.visibilityClock(false, 0); return c.total(60000);'), 60000)
        # A repeated hidden event does not restart the interval.
        self.assertEqual(node('const c = check.visibilityClock(true, 0); c.change(false, 100); c.change(false, 500);'
                              'c.change(true, 700); return c.total(1000);'), 600)
        self.assertEqual(self.judged(hidden_ms=1000)[0], False)

    def judged(self, **changes):
        row = node(f'return check.judge({json.dumps(finished_run(**changes))}).find(r => r.item === "foreground");')
        return row['passed'], row['words']

    def test_with_frame_callbacks_only_a_presented_frame_is_progress(self):
        self.assertEqual(node('return [check.advanced(true, 0, true), check.advanced(true, 1, false),'
                              'check.advanced(false, 0, true), check.advanced(false, 0, false)];'),
                         [False, True, True, False])

    def test_a_reported_failure_is_an_error_naming_its_panel(self):
        rows = node('return check.reportedErrors([{message: "play() was rejected", panel: 2},'
                    '{message: "clock tick failed", panel: 0}], []);')
        self.assertEqual(rows, [
            ['reported:2:play() was rejected', 'Panel 2: the Studio reported: play() was rejected.',
             {'kind': 'runtime', 'panel': 2, 'clip': '', 'code': 0}],
            ['reported:0:clock tick failed', 'The Studio reported: clock tick failed.',
             {'kind': 'runtime', 'panel': 0, 'clip': '', 'code': 0}]])

    def test_a_report_from_a_panel_whose_clip_failed_natively_is_not_repeated(self):
        media = {'kind': 'media', 'panel': 3, 'clip': 'abc', 'code': 3,
                 'words': 'Panel 3 could not play clip abc: the browser could not decode it (media error 3).'}
        rows = node(f'return check.reportedErrors([{{message: "Incoming clip could not be decoded", panel: 3}},'
                    f'{{message: "x", panel: 1}}], [{json.dumps(media)}]);')
        self.assertEqual([row[0] for row in rows], ['reported:1:x'])

    def test_orientation_is_the_layout_the_studio_applied(self):
        # A landscape frame inside a portrait page: the Studio's own layout decides.
        self.assertEqual(node('return check.layoutOrientation({compositionRuntime: {orientation: "landscape"},'
                              'innerWidth: 375, innerHeight: 548});'), 'landscape')
        self.assertEqual(node('return check.layoutOrientation({compositionRuntime: {orientation: null},'
                              'document: {querySelector: () => ({getBoundingClientRect: () => ({width: 343, height: 340})})},'
                              'innerWidth: 375, innerHeight: 548});'), 'landscape')
        self.assertEqual(node('return check.layoutOrientation({innerWidth: 375, innerHeight: 548});'), 'portrait')

    def test_the_page_measures_with_these(self):
        source = SCRIPT.read_text(encoding='utf-8')
        begin = source[source.index('  function begin(view)'):]
        for call in ('visibilityClock(', 'hidden.total(', 'advanced(frameCallbacks', 'reportedErrors(',
                     'layoutOrientation(view)', "addEventListener('visibilitychange'"):
            self.assertIn(call, begin)
        # The wrapper hands the Studio's own handler the panel node Session.report passed.
        self.assertIn('priorOnError(error, node)', begin)


class StagedPageTests(unittest.TestCase):
    """The page is part of the staged Studio and reaches nothing beyond the site's own files."""

    def test_check_page_is_staged_with_the_studio(self):
        self.assertTrue(set(CHECK_FILES) <= set(STUDIO_FILES))
        files = studio_files()
        self.assertEqual(files['check.html'], CHECK_HTML.encode())
        self.assertEqual(files['check.js'], SCRIPT.read_bytes())
        output = ROOT / 'staged'
        shutil.rmtree(output, ignore_errors=True)
        stage_studio(output)
        self.assertEqual((output / 'check.js').read_bytes(), SCRIPT.read_bytes())

    def test_help_overlay_links_the_check(self):
        about = INDEX_HTML[INDEX_HTML.index('<div id="about"'):INDEX_HTML.index('<div id="toast"')]
        self.assertIn('<a id="about-check" href="check.html" target="_top">Check this device</a>', about)

    def test_page_makes_no_request_beyond_its_own_site(self):
        self.assertNotRegex(CHECK_CONTENT_SECURITY_POLICY, r'https?:|\*')
        self.assertIn("default-src 'none'", CHECK_CONTENT_SECURITY_POLICY)
        script = SCRIPT.read_text(encoding='utf-8')
        self.assertEqual(re.findall(r"fetch\(\s*'([^']*)'", script), ['build.json'])
        self.assertEqual(script.count('fetch('), 1)
        self.assertNotRegex(script + CHECK_HTML, r'https?://|XMLHttpRequest|sendBeacon|WebSocket|EventSource')


def fake_playwright_module(playwright_instance):
    """Stand in for `playwright.sync_api`, so the mocked probe tests run where the optional package is absent."""
    api = types.ModuleType('playwright.sync_api')
    api.sync_playwright = lambda: playwright_instance
    package = types.ModuleType('playwright')
    package.sync_api = api
    return mock.patch.dict(sys.modules, {'playwright': package, 'playwright.sync_api': api})


class FrameShapeTests(unittest.TestCase):
    """The Studio's frame takes the page's orientation, so turning any phone turns the Studio's layout."""

    VIEWPORTS = ((375, 548), (548, 375), (320, 568), (568, 320), (390, 844), (844, 390), (1280, 800))

    @staticmethod
    def probe() -> list[list[int]]:
        try:
            from playwright.sync_api import sync_playwright
        except ImportError as error:
            raise unittest.SkipTest(f'Playwright is not available: {error}') from None
        try:
            executable = browser_executable()
        except RuntimeError as error:
            if 'Installed Chromium/Chrome is required' in str(error):
                raise unittest.SkipTest(f'Playwright Chromium is not available: {error}') from None
            raise AssertionError(f'Chromium frame probe failed: {error}') from None
        shapes: list[list[int]] = []
        try:
            with sync_playwright() as playwright:
                browser = silent_launch(playwright.chromium, headless=True, executable_path=executable,
                                        args=['--no-sandbox', '--disable-dev-shm-usage'])
                try:
                    for width, height in FrameShapeTests.VIEWPORTS:
                        context = browser.new_context(viewport={'width': width, 'height': height})
                        try:
                            page = context.new_page()
                            page.set_content(CHECK_HTML)
                            shapes.append(page.eval_on_selector(
                                '#check-frame', 'frame => [frame.clientWidth, frame.clientHeight]'))
                        finally:
                            context.close()
                finally:
                    browser.close()
        except Exception as error:
            message = str(error)
            unavailable = ("Executable doesn't exist", 'browserType.launch: Executable',
                           'Please run the following command to download new browsers')
            if any(marker in message for marker in unavailable):
                raise unittest.SkipTest(f'Playwright Chromium is not available: {message[-200:]}') from None
            raise AssertionError(f'Chromium frame probe failed: {message[-500:]}') from None
        return shapes

    def test_frame_follows_the_page_orientation_on_small_phones(self):
        shapes = self.probe()
        portrait = [shapes[0], shapes[2], shapes[4]]
        landscape = [shapes[1], shapes[3], shapes[5], shapes[6]]
        self.assertTrue(all(height > width for width, height in portrait), shapes)
        self.assertTrue(all(width > height for width, height in landscape), shapes)

    def test_a_page_measurement_failure_is_not_skipped(self):
        class FakePage:
            def set_content(self, _html: str) -> None:
                pass

            def eval_on_selector(self, _selector: str, _expr: str):
                raise RuntimeError('Error: failed to find element matching selector "#check-frame"')

        class FakeContext:
            def new_page(self) -> FakePage:
                return FakePage()

            def close(self) -> None:
                pass

        class FakeBrowser:
            def new_context(self, **_kwargs) -> FakeContext:
                return FakeContext()

            def close(self) -> None:
                pass

        class FakePlaywright:
            chromium = object()

            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return False

        with mock.patch.object(sys.modules[__name__], 'browser_executable', return_value='/fake/chromium'), \
                fake_playwright_module(FakePlaywright()), \
                mock.patch.object(sys.modules[__name__], 'silent_launch', return_value=FakeBrowser()), \
                self.assertRaisesRegex(AssertionError, 'frame probe failed'):
            self.probe()

        with mock.patch.object(
                sys.modules[__name__], 'browser_executable',
                side_effect=RuntimeError('PORTVS_BROWSER_EXECUTABLE does not exist')), \
                fake_playwright_module(FakePlaywright()), \
                self.assertRaisesRegex(AssertionError, 'frame probe failed'):
            self.probe()

    def test_a_confirmed_missing_chromium_installation_is_skipped(self):
        class FakePlaywright:
            chromium = object()

            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return False

        with mock.patch.object(
                sys.modules[__name__], 'browser_executable',
                side_effect=RuntimeError('Installed Chromium/Chrome is required; set PORTVS_BROWSER_EXECUTABLE')), \
                fake_playwright_module(FakePlaywright()), \
                self.assertRaises(unittest.SkipTest):
            self.probe()

        with mock.patch.object(sys.modules[__name__], 'browser_executable', return_value='/fake/chromium'), \
                fake_playwright_module(FakePlaywright()), \
                mock.patch.object(sys.modules[__name__], 'silent_launch',
                                  side_effect=RuntimeError("browserType.launch: Executable doesn't exist")), \
                self.assertRaises(unittest.SkipTest):
            self.probe()


@needs_ffmpeg
@needs_node
class HeadlessDeviceCheckTests(unittest.TestCase):
    """Chromium loads the page over fixture clips, is tapped once, is turned, and finishes with a receipt."""

    @classmethod
    def setUpClass(cls):
        cls.commit = source_commit()
        cls.good_site = runner.build_fixture_site(ROOT / 'chromium-good', commit=cls.commit)
        cls.broken_site = runner.build_fixture_site(ROOT / 'chromium-broken', broken=True, commit=cls.commit)
        manifest = json.loads((cls.broken_site / 'library' / 'manifest.json').read_text(encoding='utf-8'))
        [cls.broken_clip] = [clip['id'] for clip in manifest['clips'] if (cls.broken_site / 'library' / clip['file'])
                             .read_bytes().startswith(runner.UNDECODABLE)]
        cls.played = sorted(clip['id'] for clip in manifest['clips'])[:4]
        cls.good, cls.broken = runner.run_pages([cls.good_site, cls.broken_site], 'chromium')

    def test_fixture_run_passes_and_the_verifier_accepts_it(self):
        receipt = self.good['receipt']
        failed = [row for row in receipt['results'] if not row['passed']]
        self.assertEqual(failed, [])
        self.assertTrue(receipt['passed'])
        self.assertEqual(receipt['commit'], self.commit)
        self.assertEqual(receipt['seconds'], runner.RUN_SECONDS)
        self.assertEqual(receipt['orientation_changes'], 2)
        self.assertEqual(len({panel['clip'] for panel in receipt['panels']}), 4)
        self.assertTrue(all(panel['method'] == 'frame-callback' and panel['frames'] > 0 and
                            panel['rms_micro'] >= 1000 for panel in receipt['panels']), receipt['panels'])
        self.assertEqual(receipt['device']['engine'], 'Blink')
        self.assertEqual(self.good['items'], [{'item': row['item'], 'passed': True, 'text': f"Pass {row['words']}"}
                                              for row in receipt['results']])
        self.assertEqual(self.good['problems'], [])
        path = ROOT / 'chromium-good' / 'receipt.json'
        path.write_text(self.good['shown'] + '\n', encoding='utf-8')
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(verifier.main([str(path)]), 0, out.getvalue())

    def test_receipt_shown_is_canonical_and_digested(self):
        for run in (self.good, self.broken):
            self.assertEqual(run['shown'], run['text'])
            self.assertEqual(verifier.canonical(run['receipt']), run['text'])
            self.assertEqual(verifier.digest(run['receipt']), run['receipt']['digest'])

    def test_a_tampered_copy_is_refused(self):
        tampered = copy.deepcopy(self.good['receipt'])
        tampered['panels'][0]['longest_stall_ms'] = 0
        self.assertIn('the digest does not match the receipt: it was edited or copied incompletely',
                      verifier.check(tampered))

    def test_an_undecodable_clip_fails_in_plain_words(self):
        receipt = self.broken['receipt']
        self.assertIn(self.broken_clip, self.played)
        self.assertEqual(sorted(panel['clip'] for panel in receipt['panels']), self.played)
        self.assertFalse(receipt['passed'])
        results = {row['item']: row for row in receipt['results']}
        self.assertFalse(results['errors']['passed'])
        self.assertRegex(results['errors']['words'],
                         rf'Panel \d could not play clip {self.broken_clip}: the browser .*\(media error \d\)\.')
        self.assertFalse(results['panels']['passed'])
        self.assertIn(f'(clip {self.broken_clip}) never started', results['panels']['words'])
        # The other panels were fine: only the broken clip's panel is named.
        self.assertTrue(results['orientation']['passed'])
        self.assertTrue(results['foreground']['passed'])
        problems = verifier.check(receipt)
        self.assertIn(f"errors failed: {results['errors']['words']}", problems)
        failing = [row for row in self.broken['items'] if not row['passed']]
        self.assertIn({'item': 'errors', 'passed': False, 'text': f"Fail {results['errors']['words']}"}, failing)

    def test_no_request_leaves_the_site(self):
        for run, site in ((self.good, self.good_site), (self.broken, self.broken_site)):
            staged = {f"{run['origin']}/{path.relative_to(site).as_posix()}" for path in site.rglob('*') if path.is_file()}
            outside = [url for url in run['requests'] if not url.startswith(('blob:', 'data:')) and
                       url.split('?')[0] not in staged]
            self.assertEqual(outside, [], 'requests outside the staged site')
            self.assertIn(f"{run['origin']}/build.json", run['requests'])

    def test_fixture_clips_carry_no_capture_metadata(self):
        for site in (self.good_site, self.broken_site):
            for clip in (site / 'library' / 'clips').iterdir():
                data = clip.read_bytes()
                for marker in FORBIDDEN_METADATA:
                    self.assertNotIn(marker, data, clip.name)


def webkit_installed() -> bool:
    try:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as playwright:
            path = playwright.webkit.executable_path
    except Exception:  # noqa: BLE001 - no Playwright or no driver means no WebKit here
        return False
    return bool(path) and Path(path).is_file()


@needs_ffmpeg
@needs_node
@unittest.skipUnless(webkit_installed(), "Playwright's WebKit is not installed here")
class HeadlessWebKitDeviceCheckTests(unittest.TestCase):
    """Where Playwright's WebKit runs (the macOS WebKit job's engine), the same page passes on WebKit."""

    def test_fixture_run_passes_on_webkit(self):
        site = runner.build_fixture_site(ROOT / 'webkit-good')
        [run] = runner.run_pages([site], 'webkit')
        receipt = run['receipt']
        self.assertEqual([row for row in receipt['results'] if not row['passed']], [])
        self.assertEqual(receipt['device']['engine'], 'WebKit')
        self.assertEqual(verifier.check(receipt), [])


if __name__ == '__main__':
    unittest.main()
