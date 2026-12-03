"""verify_live_studio drives a real, locally staged Studio site end to end.

It is run against a site built the same way the live site is (stage_studio plus a
validated public-demo library), so the check exercises the same code path it runs
against https://loop-compositor-studio.pages.dev/ without touching the network.
"""
from __future__ import annotations

import contextlib
import hashlib
import http.server
import io
import json
import shutil
import tempfile
import threading
import unittest
from unittest import mock
from functools import partial
from pathlib import Path

from simvltanea import subprocess_retry as retry
from simvltanea.browser import silent_launch, stage_studio
from tools.publishing.stage_library_site import stage_library_site
from tools.verification import verify_live_studio as live

FFMPEG = unittest.skipUnless(shutil.which('ffmpeg'), 'ffmpeg prerequisite')

# Four tiny clips with sound per panel; the unison starting point names pool indexes
# up to 139, so the library needs at least 140 clips for it to resolve.
CLIPS = tuple((round(0.4 + index * 0.02, 2), index * 37, 200 + index * 41) for index in range(140))
ROOT = Path(tempfile.mkdtemp(prefix='verify-live-studio-test-'))
# The staged site is served one directory down, as a deployment under a sub-path would be:
# the check must visit it there, and the host root has no Studio.
SUB_PATH = 'staging/'
# The modes ordered on data a public-demo/1 library never gives the Studio (capture time,
# motion, luma, hue): they refuse on every deployed library and must be reported as refused.
ABSENT_AXIS_MODES = {'chronological', 'reverse_chronological', 'oldest_meets_newest', 'newest_meets_oldest',
                     'round_clips', 'calm_to_intense', 'dark_to_light', 'rainbow'}

FREEZE_FIRST_PANEL_FRAMES = '''() => {
  const node = [...compositionRuntime.nodes.values()][0], frozen = {...node.decoded};
  Object.defineProperty(node, 'decoded', {get: () => frozen, set: () => {}, configurable: true});
}'''

SILENCE_FIRST_PANEL_GRAPH = '''() => {
  const node = [...compositionRuntime.nodes.values()][0];
  node.audio.filter.disconnect();
}'''


class QuietHandler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


def make_library(folder: Path) -> Path:
    """Forward H.264/AAC clips with a manifest (simvltanea.public-demo/1), no capture metadata."""
    raw = folder / 'raw'
    library = folder / 'library'
    (library / 'clips').mkdir(parents=True)
    raw.mkdir()
    clips = []
    for number, (seconds, hue, tone) in enumerate(CLIPS):
        width, height = (128, 96) if number % 2 == 0 else (96, 128)
        source = raw / f'clip-{number}.mp4'
        retry.run([tool('ffmpeg'), '-v', 'error', '-y',
                   '-f', 'lavfi', '-i', f'testsrc2=size={width}x{height}:rate=30,hue=h={hue}',
                   '-f', 'lavfi', '-i', f'sine=frequency={tone}:sample_rate=44100', '-t', f'{seconds:.2f}',
                   '-c:v', 'libx264', '-preset', 'ultrafast', '-threads', '1', '-pix_fmt', 'yuv420p',
                   '-c:a', 'aac', '-ac', '1', '-b:a', '64k', '-shortest', '-map_metadata', '-1',
                   '-fflags', '+bitexact', '-flags', '+bitexact', '-movflags', '+faststart', str(source)],
                  check=True, timeout=60)
        data = source.read_bytes()
        clip_id = hashlib.sha256(data).hexdigest()[:12]
        (library / 'clips' / f'{clip_id}.mp4').write_bytes(data)
        clips.append({'id': clip_id, 'file': f'clips/{clip_id}.mp4', 'width': width, 'height': height,
                      'orientation': 'portrait' if height > width else 'landscape',
                      'duration_seconds': seconds, 'bytes': len(data),
                      'tags': {'keywords': ['test'], 'mood': ['calm'], 'shot': 'wide', 'palette': ['grey']},
                      'variants': {}})
    manifest = {'schema': 'simvltanea.public-demo/1', 'clips': clips}
    (library / 'manifest.json').write_text(json.dumps(manifest, indent=1) + '\n', encoding='utf-8')
    return library


def build_site(folder: Path) -> Path:
    studio = folder / 'studio'
    library = make_library(folder / 'library-src')
    stage_studio(studio)
    site = folder / 'served' / SUB_PATH.rstrip('/')
    stage_library_site(studio, library, site)
    return site


def tool(name: str) -> str:
    found = shutil.which(name)
    if not found:
        raise RuntimeError(f'{name} must be on PATH (no skip substituted)')
    return found


class StagedSite:
    """The staged Studio, served under SUB_PATH; nothing is served at the host root."""
    def __init__(self):
        self.build = ROOT / 'build'
        if self.build.exists():
            shutil.rmtree(self.build)
        self.build.mkdir(parents=True)
        self.site = build_site(self.build)
        self.server = http.server.ThreadingHTTPServer(('127.0.0.1', 0),
                                                       partial(QuietHandler, directory=str(self.site.parent)))
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.origin = f'http://127.0.0.1:{self.server.server_port}'
        self.url = f'{self.origin}/{SUB_PATH}'

    def close(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=30)


class BrokenSite:
    """A page that never becomes a Studio: the check must fail."""
    def __init__(self):
        self.root = Path(tempfile.mkdtemp(prefix='broken-studio-'))
        (self.root / 'watch.html').write_text(
            '<!doctype html><title>broken</title><script>console.error("boom");</script>',
            encoding='utf-8')
        self.server = http.server.ThreadingHTTPServer(('127.0.0.1', 0),
                                                       partial(QuietHandler, directory=str(self.root)))
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.origin = f'http://127.0.0.1:{self.server.server_port}'

    def close(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=30)
        shutil.rmtree(self.root, ignore_errors=True)


class VerdictTests(unittest.TestCase):
    """The pure parts of the check: which refusals, audio readings and URLs it accepts."""

    def test_only_an_absent_library_axis_refusal_is_accepted(self):
        for axis in ('captured_at', 'motion', 'luma', 'hue'):
            refusal = (f'need 4 clips with a value on order.axis={axis}, have 0; add the data '
                       '(captured_at comes from tools.media.index_clips) or set order.missing')
            self.assertEqual(live.refusal_is_absent_axis(refusal), axis)
        for refusal in (None, '', 'need 4 clips with a value on order.axis=captured_at, have 2; add the data',
                        'need 4 clips with a value on order.axis=duration, have 0; add the data',
                        'pool has 3 clips after exclusion, need 4'):
            self.assertIsNone(live.refusal_is_absent_axis(refusal), refusal)

    @staticmethod
    def probe(**panel):
        base = {'id': 'p0', 'bound': True, 'peak': 0.2, 'hasAudio': None, 'muted': False, 'audioBytes': 100}
        return {'state': 'running', 'enabled': True, 'master': 0.3, 'panels': [{**base, **panel}]}

    def test_a_sounding_bound_graph_passes(self):
        self.assertEqual(live.audio_failures(self.probe(), 1), [])

    def test_an_unbound_or_silent_graph_fails(self):
        self.assertIn('panel p0 has no audio binding', live.audio_failures(self.probe(bound=False), 1))
        self.assertTrue(any('graph is silent' in f for f in live.audio_failures(self.probe(peak=0.0), 1)))
        self.assertTrue(any('decoded no audio' in f for f in live.audio_failures(self.probe(audioBytes=0), 1)))
        silent_master = {**self.probe(), 'master': 0.0}
        self.assertTrue(any('master input is silent' in f for f in live.audio_failures(silent_master, 1)))
        suspended = {**self.probe(), 'state': 'suspended', 'enabled': False}
        self.assertTrue(any('audio context suspended' in f for f in live.audio_failures(suspended, 1)))
        self.assertEqual(live.audio_failures(None, 1), ['no audio context'])
        self.assertTrue(live.audio_failures(self.probe(), 4), 'one panel where four are expected')

    def test_a_clip_without_sound_must_be_bound_but_need_not_sound(self):
        self.assertEqual(live.audio_failures(self.probe(hasAudio=False, peak=0.0, audioBytes=0), 1), [])
        self.assertEqual(live.audio_failures(self.probe(hasAudio=False, muted=True, peak=0.0, audioBytes=0), 1), [])
        self.assertTrue(live.audio_failures(self.probe(hasAudio=False, bound=False), 1))

    def test_a_muted_panel_with_sound_fails(self):
        """Every panel opens unmuted, so a muted, silent starting point is not healthy."""
        failures = live.audio_failures(self.probe(muted=True, peak=0.0, audioBytes=0), 1)
        self.assertIn('panel p0 is muted', failures)
        self.assertIn('panel p0 is muted', live.audio_failures(self.probe(muted=True), 1))

    def test_settled_waits_out_a_provisional_selection(self):
        """No panel count is read while the Studio plays a provisional selection."""
        class Page:
            def __init__(self):
                self.waits = [False, False, True]  # provisional, then pendingSelection, then the full roll
                self.calls = []

            def evaluate(self, js):
                self.calls.append(js)
                if js == 'SimvltaneaStudio.snapshot()':
                    return {'panels': 4, 'provisional': False, 'pendingSelection': False}
                self.assertion = js
                return self.waits.pop(0)

        visit = live.Visit.__new__(live.Visit)
        visit.page = Page()
        with mock.patch.object(live.time, 'sleep'):
            self.assertEqual(visit.settled()['panels'], 4)
        self.assertIn('!s.provisional', visit.page.assertion)
        self.assertIn('!s.pendingSelection', visit.page.assertion)
        self.assertEqual(len(visit.page.calls), 4)

    def test_the_site_path_is_kept(self):
        self.assertEqual(live.site_root('https://host/staging'), 'https://host/staging/')
        self.assertEqual(live.site_root('https://host/staging/'), 'https://host/staging/')
        self.assertEqual(live.site_root('https://host'), 'https://host/')


@FFMPEG
class LiveStudioCheckTests(unittest.TestCase):
    """The whole check against a staged site (skipped as a class, setup included, without ffmpeg)."""

    @classmethod
    def setUpClass(cls):
        cls.staged = StagedSite()
        cls.broken = BrokenSite()

    @classmethod
    def tearDownClass(cls):
        cls.staged.close()
        cls.broken.close()
        shutil.rmtree(ROOT, ignore_errors=True)

    def run_check(self, url: str, *extra: str) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = live.main(['--url', url, *extra])
        return code, out.getvalue(), err.getvalue()

    @contextlib.contextmanager
    def staged_visit(self):
        """A Visit on the staged starting point, four panels playing with sound on."""
        from playwright.sync_api import sync_playwright
        problems: list[str] = []
        with sync_playwright() as pw:
            browser = silent_launch(pw.chromium, executable_path=live.browser_executable(), headless=True,
                                    args=['--no-sandbox', '--disable-dev-shm-usage'])
            try:
                visit = live.Visit(browser, self.staged.url, live.WATCH + '?' + live.STARTING_POINT_SEARCH,
                                   problems)
                try:
                    visit.sound_on()
                    visit.playing(live.PANELS)
                    yield visit
                finally:
                    visit.close()
            finally:
                browser.close()

    def test_live_studio_check_passes_against_staged_site(self):
        receipt = ROOT / 'receipt.json'
        code, out, err = self.run_check(self.staged.url, '--receipt', str(receipt))
        self.assertEqual(code, 0, f'the staged Studio should pass the live check:\n{out}\n{err}')
        report = json.loads(receipt.read_text(encoding='utf-8'))
        self.assertEqual(report['url'], self.staged.url, 'the check must keep the site path')
        self.assertTrue(report['clean'])
        self.assertEqual(report['problems'], [])
        self.assertEqual(len(report['modes']), len(live.PLAY_MODES))
        # The modes ordered on capture time or picture analysis refuse on a public-demo/1 library
        # (it carries neither) and are reported as refused, never as played.
        self.assertEqual(set(report['refused_modes']), ABSENT_AXIS_MODES)
        for mode in ABSENT_AXIS_MODES:
            self.assertIn(f'refused for missing library data (Studio played its random roll): {mode}:', out)

    def test_the_host_root_is_not_checked_in_place_of_the_site_path(self):
        code, _, err = self.run_check(self.staged.origin + '/')
        self.assertNotEqual(code, 0, 'there is no Studio at the host root; the check must not pass there')
        self.assertIn('watch.html', err)

    def test_live_studio_check_fails_on_a_site_that_is_not_a_studio(self):
        code, _, err = self.run_check(self.broken.origin)
        self.assertNotEqual(code, 0, 'a non-Studio page should fail the live check')
        self.assertIn('problem: console error: boom', err,
                      'the browser diagnostics gathered before the failure must be reported')

    def test_a_panel_that_stops_presenting_frames_fails_while_its_clock_moves(self):
        with self.staged_visit() as visit:
            visit.advancing()  # healthy first
            visit.page.evaluate(FREEZE_FIRST_PANEL_FRAMES)
            before = visit.runtime()['panels'][0]['time']
            with self.assertRaises(live.LiveStudioError):
                visit.advancing(timeout_ms=3000)
            self.assertNotEqual(visit.runtime()['panels'][0]['time'], before, 'the media clock kept moving')

    def test_a_panel_graph_that_carries_no_signal_fails(self):
        with self.staged_visit() as visit:
            visit.audio(live.PANELS)  # healthy first
            # Cut one panel's graph upstream of its gain: still bound and decoding, but silent.
            visit.page.evaluate(SILENCE_FIRST_PANEL_GRAPH)
            # Let the analysers' windows drain the samples from before the cut, then forget them.
            visit.page.wait_for_timeout(1000)
            visit.page.evaluate('() => window.__liveStudioAudioProbe.peaks.clear()')
            with self.assertRaisesRegex(live.LiveStudioError, 'graph is silent'):
                visit.audio(live.PANELS, timeout_ms=3000)


if __name__ == '__main__':
    unittest.main()
