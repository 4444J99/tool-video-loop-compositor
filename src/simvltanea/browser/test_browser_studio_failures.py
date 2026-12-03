"""When things go wrong in the Studio, the visitor is told plainly and the page recovers (issue 212).

Each failure a visitor can meet is simulated against the real staged Studio and its synthetic public
library, served on one origin and driven in headless Chromium:

- a library clip that will not load (HTTP 404), or arrives damaged, is skipped with one short notice and
  another clip plays in its panel;
- a browser that cannot play the library's codec gets the built-in loops and a notice naming the codec;
- a missing library stays silent, while an unreachable or invalid one says why the built-ins play;
- a slow network shows a loading line and starts the first composition with the clips that arrived,
  then brings in the rest without changing the address;
- a page whose layouts cannot load, or a browser without the features the page needs, gets one plain
  explanation instead of a black screen;
- an insecure address says why the library and the visitor's own videos are off.

The notices, the loading line, the early start and the feature check are also checked as pure functions
in Node. Every clip is synthetic (see ``test_browser_studio.prepare_library``).
"""
from __future__ import annotations

import json
import unittest
from pathlib import Path

from simvltanea import subprocess_retry as retry
from simvltanea.browser import test_browser_studio as studio_tests

HERE = Path(__file__).resolve().parent
SUPPORT_JS = HERE / 'browser.support.js'

PURE = r'''
const S = require(process.argv[1]);
const support = require(process.argv[2]);
const out = {};
out.advice = {hevc: S.codecAdvice('HEVC'), prores: S.codecAdvice('ProRes 422'), none: S.codecAdvice(null)};
out.failure = {
  kind: S.clipFailure({kind: 'damaged', detail: 'x'}),
  network: S.clipFailure(new TypeError('Failed to fetch')),
  other: S.clipFailure(new Error('boom')),
};
out.notice = {
  one404: S.clipFailureNotice([{kind: 'network', detail: 'HTTP 404'}]),
  two404: S.clipFailureNotice([{kind: 'network', detail: 'HTTP 404'}, {kind: 'network', detail: 'HTTP 404'}]),
  damaged: S.clipFailureNotice([{kind: 'damaged', detail: "its size differs from the library's list"}]),
  hevc: S.clipFailureNotice([{kind: 'codec', codec: 'HEVC'}]),
  av1Fewer: S.clipFailureNotice([{kind: 'codec', codec: 'AV1'}, {kind: 'codec', codec: 'AV1'}], false),
  none: S.clipFailureNotice([]),
};
out.library = {
  http: S.libraryFailureNotice({kind: 'network', detail: 'HTTP 500'}),
  invalid: S.libraryFailureNotice({kind: 'damaged', detail: 'its list of clips is not valid'}),
  codec: S.libraryFailureNotice({kind: 'codec', codec: 'HEVC'}),
  unknown: S.libraryFailureNotice(null),
};
out.loading = {
  bytes: S.loadingText({ready: 2, total: 4, received: 3141592, bytes: 8000000}),
  over: S.loadingText({ready: 4, total: 4, received: 9e6, bytes: 8e6}),
  one: S.loadingText({ready: 0, total: 1}),
};
const families = {strips: [1, 2, 3, 4, 5, 6], authored: [2, 3, 4]};
const requested = {seed: 7, family: 'authored', panels: 4, loops: [9, 3, 5, 1], style: {z1: '2'}};
const early = S.earlySelection(requested, [3, 1], families);
out.early = {
  authored: {...early, retained: [...early.retained]},
  strips: S.earlySelection({...requested, family: 'authored'}, [3], families),
  none: S.earlySelection(requested, [], families),
  complete: S.earlySelection(requested, [9, 3, 5, 1], families),
  untouched: requested.loops.join(),
};
const fullScope = {structuredClone() {}, Promise, Map, Set, WeakMap, URLSearchParams, fetch() {},
  AbortController: function () {}, HTMLVideoElement: function () {}, ResizeObserver: function () {},
  MutationObserver: function () {}, document: {createElement: () => ({canPlayType: () => ''})}};
const without = name => { const scope = {...fullScope}; delete scope[name]; return scope; };
out.support = {
  labels: support.REQUIRED_LABELS,
  full: support.missingFeatures(fullScope),
  noClone: support.missingFeatures(without('structuredClone')),
  noFetch: support.missingFeatures(without('fetch')),
  noVideo: support.missingFeatures({...fullScope, document: {createElement: () => ({})}}),
  noObservers: support.missingFeatures(without('ResizeObserver')),
  empty: support.missingFeatures({}),
  one: support.explanation(['fetch']),
  two: support.explanation(['fetch', 'video playback']),
};
process.stdout.write(JSON.stringify(out));
'''


class FailureTextTests(unittest.TestCase):
    """The notices, loading line, early start and feature check, as pure functions."""

    @classmethod
    def setUpClass(cls):
        result = retry.run(['node', '-e', PURE, str(studio_tests.STUDIO_JS), str(SUPPORT_JS)],
                           capture_output=True, text=True, timeout=60)
        if result.returncode:
            raise AssertionError(result.stderr)
        cls.out = json.loads(result.stdout)

    def test_unsupported_codecs_suggest_the_fix(self):
        advice = self.out['advice']
        self.assertIn('Safari, or Chrome on a Mac', advice['hevc'])
        self.assertIn('H.264', advice['hevc'])
        self.assertIn('ffmpeg -c:v libx264 -pix_fmt yuv420p', advice['prores'])
        self.assertIn('HandBrake', advice['prores'])
        self.assertEqual(advice['none'], 'It may be damaged or not a video; an H.264 MP4 plays in every browser.')

    def test_failures_are_classified(self):
        failure = self.out['failure']
        self.assertEqual(failure['kind'], {'kind': 'damaged', 'detail': 'x', 'codec': None})
        self.assertEqual(failure['network'], {'kind': 'network', 'detail': 'the network failed', 'codec': None})
        self.assertEqual(failure['other'], {'kind': 'network', 'detail': 'boom', 'codec': None})

    def test_clip_notices_are_one_plain_sentence_or_two(self):
        notice = self.out['notice']
        self.assertEqual(notice['one404'], 'A clip could not be loaded (HTTP 404) and was skipped. '
                                           'Another plays in its place.')
        self.assertEqual(notice['two404'], '2 clips could not be loaded (HTTP 404) and were skipped. '
                                           'Others play in their place.')
        self.assertEqual(notice['damaged'], "A clip arrived damaged (its size differs from the library's list) "
                                            'and was skipped. Another plays in its place.')
        self.assertEqual(notice['hevc'], 'A clip was skipped: this browser cannot play HEVC video. Safari, or '
                                         'Chrome on a Mac, plays HEVC. Another plays in its place.')
        self.assertEqual(notice['av1Fewer'], '2 clips were skipped: this browser cannot play AV1 video. An H.264 '
                                             'copy would play everywhere. Fewer panels play.')
        self.assertEqual(notice['none'], '')

    def test_library_notices_say_the_built_ins_play(self):
        library = self.out['library']
        self.assertEqual(library['http'], 'The clip library could not be loaded (HTTP 500), so the built-in '
                                          'loops play instead.')
        self.assertEqual(library['invalid'], 'The clip library could not be loaded (its list of clips is not '
                                             'valid), so the built-in loops play instead.')
        self.assertEqual(library['codec'], "This browser cannot play the clip library's HEVC video, so the "
                                           'built-in loops play instead. Safari, or Chrome on a Mac, plays them.')
        self.assertEqual(library['unknown'], 'The clip library could not be loaded, so the built-in loops play '
                                             'instead.')

    def test_loading_line_counts_clips_and_bytes(self):
        loading = self.out['loading']
        self.assertEqual(loading['bytes'], 'Loading: 2 of 4 clips ready · 3.1 of 8.0 MB')
        self.assertEqual(loading['over'], 'Loading: 4 of 4 clips ready · 8.0 of 8.0 MB')
        self.assertEqual(loading['one'], 'Loading: 0 of 1 clip ready')

    def test_early_selection_uses_the_arrived_clips_in_a_family_that_offers_them(self):
        early = self.out['early']
        self.assertEqual(early['authored'], {'seed': 7, 'family': 'authored', 'panels': 2, 'loops': [3, 1],
                                             'style': {'z1': '2'}, 'retained': []})
        self.assertEqual((early['strips']['family'], early['strips']['panels'], early['strips']['loops']),
                         ('strips', 1, [3]))
        self.assertIsNone(early['none'])
        self.assertIsNone(early['complete'])
        self.assertEqual(early['untouched'], '9,3,5,1')

    def test_feature_check_names_what_is_missing(self):
        support = self.out['support']
        self.assertEqual(support['full'], [])
        self.assertEqual(support['noClone'], ['a current JavaScript engine'])
        self.assertEqual(support['noFetch'], ['fetch'])
        self.assertEqual(support['noVideo'], ['video playback'])
        self.assertEqual(support['noObservers'], ['layout observers'])
        self.assertEqual(support['empty'], support['labels'])
        self.assertEqual(support['one'], 'This browser cannot run the studio: it lacks fetch. Open this page in a '
                                         'current Chrome, Edge, Firefox or Safari (2022 or later).')
        self.assertIn('it lacks fetch and video playback.', support['two'])

    def test_feature_check_parses_as_es5(self):
        source = SUPPORT_JS.read_text()
        for token in ('=>', '`', 'const ', 'let ', 'class ', '?.', '??', '...'):
            self.assertNotIn(token, source, f'support.js must stay ES5 so old browsers can run it: {token!r}')


SLOW_CLIPS = r'''(() => {
  // Lets the first `allow` clip requests through and holds every later one until releaseClips().
  window.clipGate = {allow: 2, seen: 0, held: []};
  const nativeFetch = window.fetch;
  window.fetch = function (url, ...rest) {
    const text = String(url);
    if (!text.includes('/library/clips/') || clipGate.seen++ < clipGate.allow) return nativeFetch.call(this, url, ...rest);
    return new Promise(resolve => clipGate.held.push(() => resolve(nativeFetch.call(this, url, ...rest))));
  };
  window.releaseClips = () => { const held = clipGate.held.splice(0); clipGate.allow = Infinity; held.forEach(go => go()); };
})();'''

LATE_CLIPS = r'''(() => {
  // Holds every clip request; release(n) lets the first n held through, fail() makes every held one fail as
  // the network does. Requests after either pass straight through.
  window.clipGate = {held: [], open: false, failed: []};
  const nativeFetch = window.fetch;
  window.fetch = function (url, ...rest) {
    if (!String(url).includes('/library/clips/') || clipGate.open) return nativeFetch.call(this, url, ...rest);
    return new Promise((resolve, reject) => clipGate.held.push({go: () => resolve(nativeFetch.call(this, url, ...rest)),
      fail: () => { clipGate.failed.push(String(url).split('/').pop().slice(0, -4)); reject(new TypeError('Failed to fetch')); }}));
  };
  window.releaseClips = count => clipGate.held.splice(0, count).forEach(request => request.go());
  window.failClips = () => { const held = clipGate.held.splice(0); clipGate.open = true; held.forEach(request => request.fail()); };
})();'''


class StudioFailureBrowserTests(unittest.TestCase):
    """Each failure simulated in headless Chromium against a staged Studio and synthetic library."""

    @classmethod
    def setUpClass(cls):
        studio_tests.StudioLibraryTests.setUpClass.__func__(cls)

    @classmethod
    def tearDownClass(cls):
        studio_tests.StudioLibraryTests.tearDownClass.__func__(cls)

    open = studio_tests.StudioLibraryTests.open
    roll = studio_tests.StudioLibraryTests.roll
    snapshot = studio_tests.StudioLibraryTests.snapshot
    playing = studio_tests.StudioLibraryTests.playing
    showing = studio_tests.StudioLibraryTests.showing
    clip_requests = studio_tests.StudioLibraryTests.clip_requests

    def page(self, query='', init_script=None, route=None, wait=True):
        """A fresh page; `route(page)` installs request routes before the first load."""
        context = self.browser.new_context(viewport={'width': 1280, 'height': 720})
        self.addCleanup(context.close)
        page = context.new_page()
        page.requests, page.errors = [], []
        page.on('request', lambda request: page.requests.append(request.url))
        page.on('pageerror', lambda error: page.errors.append(str(error)))
        page.add_init_script(studio_tests.silent_init_script() + '\n' + (init_script or ''))
        if route:
            route(page)
        page.goto(f'{self.origin}/good/watch.html{query}')
        if wait:
            page.wait_for_function('() => window.SimvltaneaStudio && SimvltaneaStudio.snapshot && '
                                   'SimvltaneaStudio.snapshot().seed !== null')
        self.addCleanup(lambda: self.assertEqual(page.errors, []))
        return page

    def toast_seen(self, page, text, timeout=30000):
        page.wait_for_function('t => document.querySelector("#toast").textContent === t', arg=text, timeout=timeout)

    def test_a_clip_that_will_not_load_is_skipped_with_a_notice_and_replaced(self):
        expected = self.roll(4242)
        missing = expected['ids'][1]
        page = self.page('?seed=4242&evolve=0', route=lambda page: page.route(
            f'**/library/clips/{missing}.mp4', lambda route: route.fulfill(status=404)))
        self.toast_seen(page, 'A clip could not be loaded (HTTP 404) and was skipped. Another plays in its place.')
        state = self.playing(page, len(expected['ids']))
        playing = [sha[:12] for sha in state['sha']]
        self.assertNotIn(missing, playing)
        self.assertEqual(len(set(playing)), len(expected['ids']))
        snapshot = self.snapshot(page)
        self.assertEqual((snapshot['source'], snapshot['library']['broken']), ('library', 1))
        # No panel is left without a clip: every panel shows decoded frames.
        self.assertTrue(page.evaluate('() => [...compositionRuntime.nodes.values()].every(n => n.media.videoWidth > 0)'))

    def test_a_damaged_clip_is_skipped_with_a_notice_and_replaced(self):
        expected = self.roll(4242)
        damaged = expected['ids'][0]
        page = self.page('?seed=4242&evolve=0', route=lambda page: page.route(
            f'**/library/clips/{damaged}.mp4',
            lambda route: route.fulfill(status=200, body=b'\0' * 1024, headers={'Content-Type': 'video/mp4'})))
        self.toast_seen(page, "A clip arrived damaged (its size differs from the library's list) and was skipped. "
                              'Another plays in its place.')
        state = self.playing(page, len(expected['ids']))
        self.assertNotIn(damaged, [sha[:12] for sha in state['sha']])

    def test_a_library_codec_the_browser_cannot_play_names_it_and_the_built_ins_play(self):
        # This browser "cannot play" H.264 in MP4: every library clip is refused by its codec check.
        refuse_h264 = r'''(() => {
          const native = HTMLMediaElement.prototype.canPlayType;
          HTMLMediaElement.prototype.canPlayType = function (type) {
            return /codecs="avc1/.test(String(type)) ? '' : native.call(this, type);
          };
        })();'''
        page = self.page('?seed=4242', init_script=refuse_h264)
        page.wait_for_function('() => SimvltaneaStudio.snapshot().source === "builtin"', timeout=45000)
        self.toast_seen(page, "This browser cannot play the clip library's H.264 video, so the built-in loops "
                              'play instead.')
        self.playing(page, self.snapshot(page)['panels'])

    def test_a_missing_library_is_silent(self):
        page = self.page('', route=lambda page: page.route('**/library/manifest.json',
                                                           lambda route: route.fulfill(status=404)))
        snapshot = self.snapshot(page)
        self.assertEqual(snapshot['source'], 'builtin')
        self.playing(page, snapshot['panels'])
        self.assertEqual(page.inner_text('#toast'), '')

    def test_an_unreachable_or_invalid_library_says_why_the_built_ins_play(self):
        cases = {
            'HTTP 500': lambda route: route.fulfill(status=500),
            'the network failed': lambda route: route.abort('connectionfailed'),
            'its list of clips is not valid': lambda route: route.fulfill(status=200, body='{"schema": "nope"}',
                                                                          headers={'Content-Type': 'application/json'}),
        }
        for detail, handler in cases.items():
            with self.subTest(detail=detail):
                page = self.page('', route=lambda page: page.route('**/library/manifest.json', handler))
                self.toast_seen(page, f'The clip library could not be loaded ({detail}), so the built-in loops '
                                      'play instead.')
                snapshot = self.snapshot(page)
                self.assertEqual(snapshot['source'], 'builtin')
                self.playing(page, snapshot['panels'])
                self.assertEqual(self.clip_requests(page), [])

    def test_a_slow_network_shows_progress_and_starts_with_what_has_loaded(self):
        expected = self.roll(4242)
        self.assertEqual(len(expected['ids']), 4, 'seed 4242 must roll four panels for this proof')
        page = self.page('?seed=4242&evolve=0', init_script=SLOW_CLIPS)
        # The loading line appears and counts the two clips that arrived.
        page.wait_for_function('() => !document.querySelector("#loading").hidden', timeout=15000)
        page.wait_for_function('() => document.querySelector("#loading-text").textContent.startsWith('
                               '"Loading: 2 of 4 clips ready")', timeout=15000)
        self.assertRegex(page.inner_text('#loading-text'), r'^Loading: 2 of 4 clips ready · \d+\.\d of \d+\.\d MB$')
        # The first composition starts with them, without waiting for the rest.
        early = self.playing(page, 2)
        self.assertTrue({sha[:12] for sha in early['sha']} <= set(expected['ids']))
        self.assertFalse(page.locator('#loading').is_hidden())
        self.assertEqual(page.evaluate('location.search'), '?seed=4242&evolve=0')
        # The rest arrive: the whole roll plays, the line goes, and the address still names the roll.
        page.evaluate('releaseClips()')
        self.showing(page, expected['ids'])
        page.wait_for_function('() => document.querySelector("#loading").hidden')
        self.assertEqual(page.evaluate('location.search'), '?seed=4242&evolve=0')
        snapshot = self.snapshot(page)
        self.assertEqual((snapshot['family'], snapshot['panels']), (expected['family'], 4))

    def test_clips_that_arrive_after_the_deadline_start_without_waiting_for_a_stalled_one(self):
        # Codex review of #248: nothing has arrived at the early-start deadline (2.5 s); two clips come at 3 s
        # while the others stay stalled. The Studio starts with the two instead of waiting for the batch.
        expected = self.roll(4242)
        page = self.page('?seed=4242&evolve=0', init_script=LATE_CLIPS)
        page.wait_for_function('() => clipGate.held.length >= 2', timeout=15000)
        page.wait_for_timeout(3000)
        self.assertEqual(page.evaluate('[...compositionRuntime.nodes.values()].length'), 0)
        page.evaluate('releaseClips(2)')
        early = self.playing(page, 2)
        self.assertTrue({sha[:12] for sha in early['sha']} <= set(expected['ids']))
        self.assertEqual(page.evaluate('clipGate.held.length'), 2, 'the stalled clips are still outstanding')

    def test_a_batch_that_fails_after_the_deadline_is_repaired_not_relaunched(self):
        # The clips being fetched at the deadline fail: the failed batch goes to repairSelection (other clips,
        # with a notice) rather than launching the same failed clips again, and no failed clip is fetched twice.
        page = self.page('?seed=4242&evolve=0', init_script=LATE_CLIPS)
        page.wait_for_function('() => clipGate.held.length >= 2', timeout=15000)
        page.wait_for_timeout(3000)
        page.evaluate('failClips()')
        page.wait_for_function('() => /could not be loaded/.test(document.querySelector("#toast").textContent)',
                               timeout=30000)
        failed = page.evaluate('clipGate.failed')
        self.assertEqual(len(failed), 2)
        playing = self.playing(page, self.snapshot(page)['panels'])
        self.assertEqual(self.snapshot(page)['library']['broken'], 2)
        self.assertFalse({sha[:12] for sha in playing['sha']} & set(failed))
        # The held requests never reached the network, so any request for a failed clip is a second fetch.
        self.assertEqual([clip for clip in self.clip_requests(page) if clip in failed], [],
                         'a failed clip was fetched again')

    def test_a_shuffle_during_a_slow_start_is_not_overridden(self):
        page = self.page('?seed=4242&evolve=0', init_script=SLOW_CLIPS)
        self.playing(page, 2)
        page.evaluate('() => { clipGate.allow = Infinity; }')
        page.keyboard.press('r')
        page.wait_for_function('() => SimvltaneaStudio.snapshot().seed !== 4242')
        shuffled = self.snapshot(page)['seed']
        page.evaluate('releaseClips()')
        page.wait_for_function('() => !compositionRuntime.starting && SimvltaneaStudio.snapshot().selection.length > 0')
        page.wait_for_timeout(1500)
        self.assertEqual(self.snapshot(page)['seed'], shuffled)

    def test_layouts_that_cannot_load_get_one_plain_explanation_and_a_retry(self):
        page = self.page('', wait=False, route=lambda page: page.route('**/layouts.json',
                                                                       lambda route: route.fulfill(status=404)))
        page.wait_for_function('() => !document.querySelector("#trouble").hidden', timeout=30000)
        self.assertEqual(page.inner_text('#trouble-text'), 'The page could not load its layouts (HTTP 404), so '
                                                           'nothing can play. Check the connection and try again.')
        self.assertTrue(page.locator('#trouble-retry').is_visible())
        self.assertEqual(page.locator('#trouble').get_attribute('aria-live'), 'polite')
        # The controls behind the panel are set aside, so their keys do nothing: no dialog opens over it.
        page.wait_for_function('() => document.activeElement === document.querySelector("#trouble-retry")')
        for key in ('g', 'G', 's', 'o', 't', 'v', '?', 'd', 'r', 'l', 'ArrowUp'):
            page.keyboard.press(key)
        page.wait_for_timeout(300)
        self.assertEqual(page.evaluate('() => [...document.querySelectorAll("dialog")].filter(d => d.open)'
                                       '.map(d => d.id)'), [])
        self.assertTrue(page.locator('#about').is_hidden())
        self.assertEqual(page.evaluate('() => document.activeElement.id'), 'trouble-retry')
        page.unroute('**/layouts.json')
        page.click('#trouble-retry')
        page.wait_for_function('() => window.SimvltaneaStudio?.snapshot && SimvltaneaStudio.snapshot().seed !== null')
        self.assertTrue(page.locator('#trouble').is_hidden())
        self.playing(page, self.snapshot(page)['panels'])

    def test_an_explanation_that_arrives_while_about_is_open_is_not_hidden_behind_it(self):
        held = []
        page = self.page('', wait=False, route=lambda page: page.route('**/layouts.json', lambda route: held.append(route)))
        page.wait_for_function('() => !document.querySelector("#help").hidden && document.readyState === "complete"')
        page.wait_for_function('() => (document.querySelector("#help").click(), '
                               '!document.querySelector("#about").hidden)')
        while not held:
            page.wait_for_timeout(50)
        held[0].fulfill(status=404)
        page.wait_for_function('() => !document.querySelector("#trouble").hidden', timeout=30000)
        self.assertTrue(page.locator('#about').is_hidden())
        box = page.locator('#trouble-retry').bounding_box()
        top = page.evaluate('([x, y]) => document.elementFromPoint(x, y).id', [box['x'] + box['width'] / 2,
                                                                             box['y'] + box['height'] / 2])
        self.assertEqual(top, 'trouble-retry')
        z = page.evaluate('[getComputedStyle(document.querySelector("#trouble")).zIndex, '
                          'getComputedStyle(document.querySelector("#about")).zIndex].map(Number)')
        self.assertGreater(z[0], z[1])

    def test_a_browser_without_the_needed_features_gets_one_plain_explanation(self):
        page = self.page('', wait=False, init_script='delete window.structuredClone;')
        page.wait_for_function('() => !document.querySelector("#trouble").hidden', timeout=15000)
        self.assertEqual(page.inner_text('#trouble-text'),
                         'This browser cannot run the studio: it lacks a current JavaScript engine. Open this page '
                         'in a current Chrome, Edge, Firefox or Safari (2022 or later).')
        self.assertTrue(page.locator('#trouble-retry').is_hidden())
        self.assertTrue(page.locator('#bar').is_hidden())
        self.assertEqual(page.evaluate('document.querySelector("#studio").dataset.unsupported'), 'true')
        page.wait_for_timeout(1000)
        # Nothing starts behind the explanation: no library request, no runtime.
        self.assertEqual([url for url in page.requests if '/library/' in url], [])
        self.assertFalse(page.evaluate('Boolean(window.compositionRuntime && compositionRuntime.nodes.size)'))

    def test_an_insecure_address_says_why_the_library_is_off(self):
        page = self.page('', init_script="Object.defineProperty(window, 'isSecureContext', {value: false});")
        self.toast_seen(page, 'This address is not secure, so the clip library and your own videos are off; the '
                              'built-in loops play. Open it over HTTPS, or on localhost, for both.')
        self.assertEqual(self.snapshot(page)['source'], 'builtin')
        self.assertEqual([url for url in page.requests if '/library/' in url], [])

    def test_no_notice_when_nothing_goes_wrong(self):
        page = self.page('?seed=4242&evolve=0')
        self.showing(page, self.roll(4242)['ids'])
        self.assertEqual(page.inner_text('#toast'), '')
        self.assertTrue(page.locator('#trouble').is_hidden())
        self.assertTrue(page.locator('#loading').is_hidden())


if __name__ == '__main__':
    unittest.main()
