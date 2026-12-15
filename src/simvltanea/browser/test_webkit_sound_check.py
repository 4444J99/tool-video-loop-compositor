"""Four-panel sound check on generated tone clips, run in WebKit on the hosted macOS job (#717).

The Studio opens a four-panel library whose clips each carry one distinct tone (440, 520, 600 and 680 Hz, generated
by FFmpeg from synthetic sources, never a private clip). After the first user gesture the check demands, for every panel:

* the video element is unmuted (``muted`` false) with ``volume`` above zero, as the Studio asked for it;
* ``currentTime`` advances over two seconds;
* the Web Audio context is ``running``;
* a Web Audio analyser tapped after the panel's own gain shows energy at the panel's own tone, well above its
  energy at the other three tones.

WebKit refuses autoplay with sound before a gesture, so the check sends a real click and records that in the JSON
(``gesture``) instead of skipping. The result is written to ``sound-check.json`` in the evidence folder
(``SOUND_CHECK_EVIDENCE``, default ``var/proofs/webkit-sound``). The negative case mutes one panel and must fail the
same check, naming that panel. Nothing here is audible: ``silent_browser`` keeps the host silent and these taps read
the signal before the muted destination.

``SOUND_CHECK_ENGINE`` picks the engine (``webkit`` by default; ``chromium`` lets this check be exercised on a Linux
host that has no WebKit). On the macOS job ``SILENT_BROWSER_REQUIRE_WEBKIT=1`` makes a missing WebKit a failure.
"""
from __future__ import annotations

import functools
import hashlib
import http.server
import json
import os
import shutil
import threading
import unittest
from pathlib import Path

from simvltanea.browser import stage_studio
from simvltanea.browser import test_browser_studio as studio_proofs
from simvltanea.browser.silent_browser import init_script as silent_init_script, silent_launch
from simvltanea.browser.test_browser_runtime import browser_executable
from simvltanea.browser import test_browser_studio_sound as tone_library
from simvltanea.browser.test_browser_studio_sound import GRAPH_PROBE
from simvltanea.paths import PROOFS_DIR, WORK_DIR
from tools.publishing.stage_library_site import stage_library_site

ROOT = WORK_DIR / 'webkit-sound-check'
LOOPS = ('loop-1', 'loop-2', 'loop-3', 'loop-4')
ADVANCE_SECONDS = 2.0
MIN_ADVANCES = 8          # of about twenty 100 ms reads; a boomerang clip runs backwards on its return pass,
                          # and WebKit can hold currentTime still while frames decode, so a change in either the clock or the frame counter
                          # counts as moving and a frozen panel counts none
MIN_LATE_ADVANCES = 3     # of the last ten reads: a panel that freezes before the window ends fails
MIN_TONE_AMPLITUDE = 0.0003
MIN_TONE_RATIO = 4.0      # own tone against the loudest of the other three
SEEK_RECOVERY_MS = 3000   # the runtime may take this long to recover a loop-wrap seek (verify_webkit_sustained.js)

TAP = r'''(() => {
  const goertzel = (samples, hz, rate) => {
    const w = 2 * Math.PI * hz / rate, k = 2 * Math.cos(w);
    let a = 0, b = 0;
    for (const x of samples) { const c = x + k * a - b; b = a; a = c; }
    return Math.sqrt(Math.max(0, a * a + b * b - k * a * b)) * 2 / samples.length;
  };
  window.toneEnergy = (hzList) => {
    const out = {};
    for (const [id, meter] of panelMeters) {
      const rate = meter.after.context.sampleRate, samples = new Float32Array(meter.after.fftSize);
      meter.after.getFloatTimeDomainData(samples);
      out[id] = hzList.map(hz => goertzel(samples, hz, rate));
    }
    return out;
  };
  window.panelState = () => ({
    context: compositionRuntime.audio.context ? compositionRuntime.audio.context.state : null,
    videos: [...compositionRuntime.nodes.values()].map(n => ({id: n.id, clip: n.item.asset.id,
      muted: n.media.muted, volume: n.media.volume, time: n.media.currentTime, paused: n.media.paused,
      ready: n.media.readyState, seeking: n.media.seeking, ended: n.media.ended, rate: n.media.playbackRate,
      phase: n.phase, callbacks: n.callbacks})),
  });
})();'''


def moved(before: dict, after: dict) -> bool:
    """A panel moved between two reads when its media clock changed or the player decoded another frame.

    WebKit can hold ``currentTime`` still for a second while frames keep decoding (hosted macOS run, loop-3: time fixed
    at 1.34 while the frame counter went 29 to 68), so the clock alone would fail a playing panel. A frozen panel
    changes neither."""
    return before['time'] != after['time'] or before['callbacks'] != after['callbacks']


def stalled_in_wrap_seek(panels: dict) -> list[str]:
    """Panels whose window ended stopped inside a seek: WebKit's loop restart, still waiting to be recovered."""
    return sorted(loop for loop, panel in panels.items()
                  if panel['late'] < MIN_LATE_ADVANCES and panel['trace'][-1]['seeking'])


def judge(observed: dict, tones: dict[str, int]) -> list[str]:
    """Every reason the four panels do not sound, as sentences naming the panel; empty means all four play.

    ``observed``: ``context`` (audio context state), ``panels`` (loop id -> {clip, muted, volume, advances,
    energy: [amplitude at each tone in ``hz``]}) and ``hz`` (the four tone frequencies, in energy order)."""
    problems = []
    if observed['context'] != 'running':
        problems.append(f"audio context is {observed['context']!r}, not 'running'")
    panels = observed['panels']
    if sorted(panels) != sorted(LOOPS):
        problems.append(f'expected panels {list(LOOPS)}, found {sorted(panels)}')
    for loop, panel in sorted(panels.items()):
        own = observed['hz'].index(tones[panel['clip']])
        if panel['muted'] is not False:
            problems.append(f'{loop} is muted')
        if not panel['volume'] > 0:
            problems.append(f"{loop} volume is {panel['volume']}")
        if panel['late'] < MIN_LATE_ADVANCES:
            problems.append(f"{loop} playback moved {panel['late']} times in the last second, below {MIN_LATE_ADVANCES}")
        if panel['advances'] < MIN_ADVANCES:
            problems.append(f"{loop} playback moved {panel['advances']} times, below {MIN_ADVANCES}")
        energy = panel['energy']
        others = max(value for index, value in enumerate(energy) if index != own)
        if not energy[own] > MIN_TONE_AMPLITUDE:
            problems.append(f"{loop} shows no energy at {observed['hz'][own]} Hz ({energy[own]:.6f})")
        elif not energy[own] > MIN_TONE_RATIO * others:
            problems.append(f"{loop} tone at {observed['hz'][own]} Hz is not above the other tones")
    return problems


class WebKitSoundCheck(unittest.TestCase):
    """Four fixture clips at once, after a real click, in the engine named by SOUND_CHECK_ENGINE."""

    @classmethod
    def setUpClass(cls):
        from playwright.sync_api import sync_playwright
        cls.engine = os.environ.get('SOUND_CHECK_ENGINE', 'webkit')
        # Four tone clips generated with FFmpeg under var/work (the repository keeps no media outside var/).
        cls.manifest = tone_library.prepare_library()
        raw = tone_library.ROOT / 'raw'
        cls.tones = {hashlib.sha256((raw / f'tone-{hz}.mp4').read_bytes()).hexdigest()[:12]: hz
                     for hz, _ in tone_library.TONES}
        cls.ids = [clip['id'] for clip in cls.manifest['clips']]
        cls.hz = sorted(cls.tones.values())
        cls.evidence = Path(os.environ.get('SOUND_CHECK_EVIDENCE') or PROOFS_DIR / 'webkit-sound')
        cls.evidence.mkdir(parents=True, exist_ok=True)
        sites = ROOT / 'sites'
        if sites.exists():
            shutil.rmtree(sites)
        studio = sites / 'studio-out'
        stage_studio(studio)
        stage_library_site(studio, tone_library.LIBRARY, sites / 'good')
        cls.server = http.server.ThreadingHTTPServer(
            ('127.0.0.1', 0), functools.partial(studio_proofs.QuietHandler, directory=str(sites)))
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.origin = f'http://127.0.0.1:{cls.server.server_port}'
        cls.pw = sync_playwright().start()
        try:
            if cls.engine == 'chromium':
                cls.browser = silent_launch(cls.pw.chromium, executable_path=browser_executable(), headless=True,
                                            args=['--no-sandbox', '--disable-dev-shm-usage'])
            else:
                cls.browser = silent_launch(getattr(cls.pw, cls.engine), headless=True)
        except Exception as error:
            cls.pw.stop()
            cls.server.shutdown()
            cls.server.server_close()
            missing = "Executable doesn't exist" in str(error)
            if not missing or os.environ.get('SILENT_BROWSER_REQUIRE_WEBKIT') == '1':
                raise  # the macOS WebKit job sets the variable: a missing WebKit there is a failure, never a skip
            raise unittest.SkipTest(f'{cls.engine} is not installed here: {str(error).splitlines()[0]}')

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.pw.stop()
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join()

    snapshot = studio_proofs.StudioBrowserTests.snapshot
    playing = studio_proofs.StudioBrowserTests.playing

    def open_studio(self):
        context = self.browser.new_context(viewport={'width': 1280, 'height': 720})
        self.addCleanup(context.close)
        page = context.new_page()
        page.errors = []
        page.on('pageerror', lambda error: page.errors.append(str(error)))
        page.add_init_script(silent_init_script() + '\n' + GRAPH_PROBE + '\n' + TAP)
        page.goto(f'{self.origin}/good/watch.html?seed=1&mix=s0.1.2.3&evolve=0&fx=0')
        page.wait_for_function('() => window.SimvltaneaStudio && window.SimvltaneaStudio.snapshot && '
                               'window.compositionRuntime && SimvltaneaStudio.snapshot().seed !== null')
        self.addCleanup(lambda: self.assertEqual(page.errors, []))
        page.wait_for_function('ids => { const r = compositionRuntime; return r.error || (r.plan && '
                               'r.plan.sources.map(s => s.sha256.slice(0, 12)).join() === ids.join()); }',
                               arg=self.ids, timeout=60000)
        self.playing(page, 4, timeout=60000)
        return page

    def gesture(self, page) -> dict:
        """The first user gesture: a real click on the stage. Returns what the page said before and after it."""
        before = page.evaluate('''() => ({context: compositionRuntime.audio.context ?
          compositionRuntime.audio.context.state : null, sound: SimvltaneaStudio.snapshot().sound})''')
        box = page.locator('#frame').bounding_box()
        page.mouse.click(box['x'] + box['width'] / 2, box['y'] + box['height'] / 2)
        page.wait_for_function('''() => { const r = compositionRuntime;
          return r.error || (r.running && r.audio.enabled && r.audio.context && r.audio.context.state === 'running'); }''',
                               timeout=30000)
        page.wait_for_function('() => [...compositionRuntime.nodes.values()].every(n => n.audio)')
        page.evaluate('meterPanels()')
        return {'sent': 'mouse click on the stage', 'before': before,
                'after': page.evaluate('() => ({context: compositionRuntime.audio.context.state, '
                                       'sound: SimvltaneaStudio.snapshot().sound})')}

    def observe(self, page) -> dict:
        """One window of reads, taken again once if a panel ended it stuck in its loop-restart seek.

        The second window is judged in full, so a panel that does not recover, or recovers silent, still fails."""
        from playwright.sync_api import TimeoutError as PlaywrightTimeoutError
        first = self.read_window(page)
        stalled = stalled_in_wrap_seek(first['panels'])
        if not stalled:
            return first
        try:
            page.wait_for_function('ids => ids.every(id => !compositionRuntime.nodes.get(id).media.seeking)',
                                   arg=stalled, timeout=SEEK_RECOVERY_MS)
        except PlaywrightTimeoutError:
            # Persistent stall: keep the window's traces so judge and record still produce the failure evidence.
            return dict(first, seek_recovery_timed_out={'panels': stalled, 'timeout_ms': SEEK_RECOVERY_MS})
        return dict(self.read_window(page), retried_after_wrap_seek={'panels': stalled, 'first_window': first})

    def read_window(self, page) -> dict:
        """Two seconds of reads: element state, currentTime steps and the strongest tone energy at each panel."""
        reads, energy = [], {}
        for _ in range(int(ADVANCE_SECONDS * 10) + 1):
            reads.append(page.evaluate('panelState()'))
            for loop, row in page.evaluate('toneEnergy(%s)' % json.dumps(self.hz)).items():
                best = energy.setdefault(loop, [0.0] * len(self.hz))
                energy[loop] = [max(a, b) for a, b in zip(best, row)]
            page.wait_for_timeout(100)
        panels = {}
        for loop in LOOPS:
            rows = [next(video for video in read['videos'] if video['id'] == loop) for read in reads]
            panels[loop] = {'clip': rows[-1]['clip'], 'muted': rows[-1]['muted'], 'volume': rows[-1]['volume'],
                            'advances': sum(1 for a, b in zip(rows, rows[1:]) if moved(a, b)),
                            'trace': [{k: row[k] for k in ('time', 'paused', 'ready', 'seeking', 'ended', 'rate', 'phase', 'callbacks')}
                                      for row in rows],
                            'late': sum(1 for a, b in zip(rows[-11:], rows[-10:]) if moved(a, b)),
                            'energy': energy.get(loop, [0.0] * len(self.hz))}
        return {'context': reads[-1]['context'], 'hz': self.hz, 'panels': panels}

    def record(self, name, gesture, observed, problems):
        result = {'schema': 'simvltanea.webkit-sound-check/1', 'engine': self.engine, 'case': name,
                  'ok': not problems, 'problems': problems, 'gesture': gesture,
                  'tones_hz_by_clip': self.tones, 'observed': observed}
        (self.evidence / f'sound-check-{name}.json').write_text(json.dumps(result, indent=2) + '\n', encoding='utf-8')
        if name == 'all-four-unmuted':
            (self.evidence / 'sound-check.json').write_text(json.dumps(result, indent=2) + '\n', encoding='utf-8')
        return result

    def test_moved_counts_a_stale_clock_with_decoding_frames_but_not_a_frozen_panel(self):
        row = {'time': 1.34, 'callbacks': 29}
        self.assertTrue(moved(row, {'time': 1.34, 'callbacks': 36}))   # WebKit: clock held, frames decoding
        self.assertTrue(moved(row, {'time': 1.2, 'callbacks': 29}))    # clock changed (boomerang return pass)
        self.assertFalse(moved(row, dict(row)))                        # frozen: neither changes

    def test_a_panel_that_never_leaves_its_seek_keeps_the_first_window_as_evidence(self):
        from playwright.sync_api import TimeoutError as PlaywrightTimeoutError
        first = {'panels': {'loop-1': {'late': 0, 'trace': [{'seeking': True}]}}}

        class Page:
            def wait_for_function(self, *args, **kwargs):
                raise PlaywrightTimeoutError('stuck seeking')

        case = self.__class__.__new__(self.__class__)
        case.read_window = lambda page: first
        observed = case.observe(Page())
        self.assertEqual(observed['panels'], first['panels'])
        self.assertEqual(observed['seek_recovery_timed_out']['panels'], ['loop-1'])

    def test_only_a_panel_stopped_inside_a_seek_earns_a_second_window(self):
        panel = lambda late, seeking: {'late': late, 'trace': [{'seeking': seeking}]}
        self.assertEqual(stalled_in_wrap_seek({'loop-1': panel(0, True), 'loop-2': panel(9, True),
                                               'loop-3': panel(0, False), 'loop-4': panel(10, False)}), ['loop-1'])

    def test_judge_names_every_failure(self):
        good = {'context': 'running', 'hz': [440, 520, 600, 680], 'panels': {
            loop: {'clip': clip, 'muted': False, 'volume': 1, 'advances': 12, 'late': 6,
                   'energy': [0.05 if hz == self.tones[clip] else 0.001 for hz in (440, 520, 600, 680)]}
            for loop, clip in zip(LOOPS, self.ids)}}
        self.assertEqual(judge(good, self.tones), [])
        for field, value, text in (('muted', True, 'is muted'), ('volume', 0, 'volume is 0'),
                                   ('advances', 2, 'moved 2 times'), ('late', 0, 'last second'), ('energy', [0.0] * 4, 'no energy')):
            bad = json.loads(json.dumps(good))
            bad['panels']['loop-2'][field] = value
            problems = judge(bad, self.tones)
            self.assertTrue(problems and all(text in p or 'loop-2' in p for p in problems), (field, problems))
            self.assertTrue(any('loop-2' in p and text in p for p in problems), (field, problems))
        suspended = dict(good, context='suspended')
        self.assertEqual(judge(suspended, self.tones), ["audio context is 'suspended', not 'running'"])

    def test_four_panels_play_four_tones_after_the_first_gesture(self):
        page = self.open_studio()
        locked = page.evaluate('''() => [...document.querySelectorAll('#stage video[data-deck=active]')]
          .map(v => v.muted)''')
        self.assertEqual(locked, [True] * 4, 'sound must wait for the first gesture')
        gesture = self.gesture(page)
        self.assertEqual(gesture['after']['context'], 'running')
        observed = self.observe(page)
        problems = judge(observed, self.tones)
        self.record('all-four-unmuted', gesture, observed, problems)
        self.assertEqual(problems, [])

    def test_one_muted_panel_fails_the_check(self):
        page = self.open_studio()
        gesture = self.gesture(page)
        page.evaluate('document.activeElement && document.activeElement.blur()')
        page.keyboard.press('3')
        page.keyboard.press('x')
        self.assertEqual(self.snapshot(page)['mutedPanels'], [2])
        observed = self.observe(page)
        problems = judge(observed, self.tones)
        self.record('loop-3-muted', gesture, observed, problems)
        self.assertTrue(problems, 'a muted panel must fail the sound check')
        self.assertTrue(all(problem.startswith('loop-3') for problem in problems), problems)
        self.assertTrue(any('no energy' in problem or 'is muted' in problem for problem in problems), problems)


if __name__ == '__main__':
    unittest.main()
