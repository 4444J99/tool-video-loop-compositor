"""The browser Studio benchmark (issue 243): a deterministic synthetic library, a sound report, and the budget.

``StudioBudgetTests`` is the gate: it stages the real Studio over a 5,000-clip public library and a 500-clip
folder, drives it in a silent headless Chromium, and fails when the time to the first frame, the median clip
change or the median shuffle (in calibration units) or the heap after ten minutes of evolving is over
``fixtures/studio-benchmark/budget.json``. A library over budget is measured once more before the test fails.

``PhoneBudgetTests`` holds the phone profile (issue 290) to ``fixtures/studio-benchmark/budget-phone.json`` the
same way: the public library at four panels in a 390x844 touch viewport at device scale factor 3, the CPU
slowed four times and the network held to slow 4G through the DevTools protocol. It is emulation on a desktop
CPU, not a phone.

Requires FFmpeg, Python Playwright and a Chromium (``PORTVS_BROWSER_EXECUTABLE`` or one on PATH). Missing tools
fail; nothing skips.
"""
from __future__ import annotations

import copy
import hashlib
import io
import json
import struct
import tempfile
import unittest
import urllib.request
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

from simvltanea import subprocess_retry as retry
from tools.media import studio_benchmark as sb
from tools.paths import WORK_DIR

TEST_ROOT = WORK_DIR / 'studio-benchmark-test'


class FixtureTests(unittest.TestCase):
    """The synthetic libraries, without a browser."""

    @classmethod
    def setUpClass(cls):
        cls.bases = sb.build_base_clips()

    def test_the_base_clips_mix_portrait_and_landscape(self):
        self.assertEqual(len(self.bases), sb.FIXTURE_CLIPS)
        shapes = {(base['width'], base['height']) for base in self.bases}
        self.assertEqual(shapes, {(144, 192), (192, 144)})
        self.assertTrue(all(2 <= base['duration_seconds'] <= 3.1 for base in self.bases))

    def test_every_entry_has_its_own_bytes_and_a_valid_trailing_box(self):
        base = self.bases[0]['data']
        a, b = sb.entry_bytes(base, 'library', 0), sb.entry_bytes(base, 'library', 1)
        self.assertNotEqual(hashlib.sha256(a).digest(), hashlib.sha256(b).digest())
        self.assertTrue(a.startswith(base))
        size, kind = struct.unpack('>I4s', a[len(base):len(base) + 8])
        self.assertEqual((size, kind), (len(a) - len(base), b'free'))
        self.assertNotEqual(sb.entry_bytes(base, 'folder', 0), a)

    def test_the_library_manifest_is_valid_and_the_same_bytes_every_time(self):
        from tools.publishing.stage_library_site import validate_manifest
        manifest, served = sb.build_library(self.bases, 5000)
        again, _ = sb.build_library(self.bases, 5000)
        self.assertEqual(sb.manifest_text(manifest), sb.manifest_text(again))
        self.assertEqual(len(manifest['clips']), 5000)
        self.assertEqual(len(served), 5000)
        self.assertEqual(len(validate_manifest(json.loads(sb.manifest_text(manifest)))), 5000)
        for clip in manifest['clips'][:50]:
            number, index = served[clip['id']]
            data = sb.entry_bytes(self.bases[number]['data'], 'library', index)
            self.assertEqual((len(data), hashlib.sha256(data).hexdigest()[:12]), (clip['bytes'], clip['id']))
        # A smaller library is the first entries of a larger one.
        small, _ = sb.build_library(self.bases, 40)
        self.assertEqual(small['clips'], manifest['clips'][:40])

    def test_the_folder_is_the_same_bytes_every_time(self):
        folder = TEST_ROOT / 'folder-check'
        first = sb.build_folder(self.bases, 30, folder)
        stats = sorted((path.relative_to(folder).as_posix(), path.stat().st_size, int(path.stat().st_mtime))
                       for path in folder.rglob('*.mp4'))
        self.assertEqual(sb.build_folder(self.bases, 30, folder), first)
        self.assertEqual(len(stats), 30)
        self.assertEqual(stats[0], ('set-00/clip-0000.mp4', len(sb.entry_bytes(self.bases[0]['data'], 'folder', 0)),
                                    sb.FOLDER_MTIME))
        self.assertNotEqual(sb.build_folder(self.bases, 31, folder), first)

    def test_the_server_assembles_each_clip_and_refuses_unknown_ones(self):
        manifest, served = sb.build_library(self.bases, 20)
        site = TEST_ROOT / 'site-check'
        sb.stage_site(site / 'public', manifest)
        with sb.served(site, self.bases, served) as origin:
            clip = manifest['clips'][7]
            data = urllib.request.urlopen(f"{origin}/public/library/{clip['file']}").read()
            self.assertEqual(hashlib.sha256(data).hexdigest()[:12], clip['id'])
            listed = json.loads(urllib.request.urlopen(f'{origin}/public/library/manifest.json').read())
            self.assertEqual(listed, json.loads(sb.manifest_text(manifest)))
            with self.assertRaises(urllib.error.HTTPError):
                urllib.request.urlopen(f'{origin}/public/library/clips/000000000000.mp4')

    def test_the_library_mix_spreads_the_panels(self):
        self.assertEqual(sb.library_mix({'library_size': 5000, 'panels': 5, 'seed': 11}), 's11.1011.2011.3011.4011')


def report_with(first=800.0, change=240.0, shuffle=5000.0, heap=6.0, calibration=20.0, error=None):
    kind = {'clips': 5000, 'panels': 5, 'first_frame_ms': first, 'change_median_ms': change, 'change_max_ms': change,
            'shuffle_median_ms': shuffle, 'shuffle_max_ms': shuffle, 'heap_start_mib': 5.0,
            'heap_after_evolve_mib': heap, 'evolve': {'composition_seconds': 600.0, 'clips_changed': 9,
                                                      'wall_ms': 30000, 'error': error,
                                                      'failures': 0 if error is None else 1}, 'page_errors': []}
    kind['units'] = {key: round(kind[key] / calibration, 3) for key in sb.REPORTED_TIMES}
    kind['calibration_ms'] = calibration
    return {'schema': sb.SCHEMA, 'environment': {'browser': 'test', 'cpus': 4},
            'parameters': {'library_size': 5000, 'folder_size': 500, 'panels': 5, 'seed': 11, 'changes': 3,
                           'shuffles': 1, 'evolve_seconds': 600, 'parallel': True},
            'kinds': {'library': kind, 'folder': copy.deepcopy(kind)}}


<<<<<<< HEAD
# Runs the page script's ``bench.evolve`` in Node against a stand-in runtime, clock and Studio. A replacement is
# selected at composition time ``select_at``; its clip then takes ``fetch_frames`` real animation frames to arrive
# (the Studio's ``pendingSelection`` holds meanwhile, with no node busy) and ``decode_frames`` more to decode
# (``node.busy``) before the panel shows it. Fetching and decoding count only real frames, as in a browser.
EVOLVE_HARNESS = r'''
const vm = require('vm');
const {pageScript, seconds, selectAt, fetchFrames, decodeFrames, noAccessor, fadeTicks = 0} = JSON.parse(require('fs').readFileSync(0, 'utf8'));
const world = {phase: 'idle', left: 0, selectedAt: null, liveAt: null, pendingFrames: 0, pendingTicks: 0,
  fadeLeft: 0, fadeTicksRun: 0, fadeFrames: 0, selection: false};
const node = {item: {name: 'first'}, busy: false};
const clock = {simTime: 0, running: true, frameId: 7, requestFrame: () => 7, cancelFrame: () => {}};
const runtime = {clock, fade: null, nodes: new Map([[1, node]]), report() {}, error: null, running: true};
clock.boundTick = () => {
  clock.simTime += 0.1;
  if (world.phase === 'idle' && world.selectedAt === null && clock.simTime >= selectAt) {
    world.phase = 'fetch'; world.left = fetchFrames; world.selectedAt = clock.simTime; world.selection = true;
  } else if (world.phase === 'fetch') world.pendingTicks += 1;
  // After the clip goes live, its crossfade runs for fadeTicks steps of the Studio's own clock.
  // As in Session.replacePrepared, the node stays busy until its crossfade ends.
  // launch() clears pendingSelection in its finish(), after the crossfade and promotion.
  if (world.fadeLeft > 0) {
    world.fadeTicksRun += 1;
    if (--world.fadeLeft === 0) { runtime.fade = null; node.busy = false; world.selection = false; }
  }
  clock.frameId = clock.requestFrame(clock.boundTick);
};
const onFrame = () => {
  if (world.phase === 'fetch') {
    world.pendingFrames += 1;
    if (--world.left <= 0) { world.phase = 'decode'; world.left = decodeFrames; node.busy = true; }
  } else if (world.phase === 'decode' && --world.left <= 0) {
    world.phase = 'idle'; node.item = {name: 'second'}; world.liveAt = clock.simTime;
    if (fadeTicks) { world.fadeLeft = fadeTicks; runtime.fade = {}; } else { node.busy = false; world.selection = false; }
  }
  if (world.fadeLeft > 0 && world.phase === 'idle' && world.liveAt !== null) world.fadeFrames += 1;
};
let stopped = false;
const queued = [];
const sandbox = {
  console, performance, MessageChannel, localStorage: {setItem() {}}, addEventListener() {},
  // One frame runs every callback queued before it, as in a browser.
  requestAnimationFrame: fn => {
    if (!queued.length) setTimeout(() => {
      if (stopped) return;
      const due = queued.splice(0);
      onFrame();
      for (const callback of due) callback(performance.now());
    }, 0);
    queued.push(fn);
    return queued.length;
  },
  compositionRuntime: runtime,
  // As in browser.studio.js: pendingSelection holds from the selection until the replacement has finished.
  SimvltaneaStudio: {selectionPending: () => world.selection, snapshot: () => ({selection: [], panels: 1})},
};
if (noAccessor) delete sandbox.SimvltaneaStudio.selectionPending;
sandbox.window = sandbox;
vm.createContext(sandbox);
vm.runInContext(pageScript, sandbox);
sandbox.StudioBenchmark.evolve(seconds, 60000).then(result => {
  stopped = true;
  process.stdout.write(JSON.stringify({result, selectedAt: world.selectedAt, liveAt: world.liveAt,
    pendingFrames: world.pendingFrames, pendingTicks: world.pendingTicks, fadeTicksRun: world.fadeTicksRun,
    fadeFrames: world.fadeFrames}));
  process.exit(0);
}, error => { stopped = true; process.stdout.write(JSON.stringify({rejected: String(error && error.message || error)})); process.exit(0); });
'''


def evolve_in_node(page_script: str, *, seconds=60.0, select_at=5.0, fetch_frames=40, decode_frames=5,
                   no_accessor=False, fade_ticks=0) -> dict:
    payload = {'pageScript': page_script, 'seconds': seconds, 'selectAt': select_at, 'fetchFrames': fetch_frames,
               'decodeFrames': decode_frames, 'noAccessor': no_accessor, 'fadeTicks': fade_ticks}
    completed = retry.run(['node', '-e', EVOLVE_HARNESS], input=json.dumps(payload), capture_output=True,
                          text=True, timeout=120, check=False)
    if completed.returncode:
        raise AssertionError(f'node failed: {completed.stderr}')
    return json.loads(completed.stdout)


class EvolvePacingTests(unittest.TestCase):
    """Issue 303: while a replacement fetches or decodes, composition time follows real frames."""

    def test_a_replacement_still_fetching_holds_the_clock_to_real_frames(self):
        out = evolve_in_node(sb.PAGE_SCRIPT)
        self.assertEqual(out['result']['changes'], 1, out)
        self.assertIsNone(out['result']['error'])
        # While the clip was fetching, the clock waited a real frame every REPLACE_TICKS (3) steps: no run ahead.
        self.assertLessEqual(out['pendingTicks'], 3 * out['pendingFrames'], out)
        # Selection to live: three steps per real frame, for the fetch and the decode alike.
        self.assertLessEqual(out['liveAt'] - out['selectedAt'], (3 * (40 + 5) + 3) * 0.1, out)
        self.assertGreaterEqual(out['result']['composition_seconds'], 60.0)

    def test_idle_time_is_still_accelerated(self):
        out = evolve_in_node(sb.PAGE_SCRIPT)
        result = out['result']
        self.assertGreater(result['accelerated_ticks'], 400, result)
        self.assertLess(result['real_ticks'], 100, result)
        self.assertEqual(result['accelerated_ticks'] + result['real_ticks'] >= 600, True, result)

    def test_a_long_fetch_completes_instead_of_running_the_clock_out(self):
        # A fetch of 300 real frames (about 5 s at 60 Hz, a slow-4G clip) inside two minutes of composition time.
        out = evolve_in_node(sb.PAGE_SCRIPT, seconds=120.0, select_at=5.0, fetch_frames=300)
        self.assertEqual(out['result']['changes'], 1, out)
        self.assertLessEqual(out['liveAt'] - out['selectedAt'], (3 * (300 + 5) + 3) * 0.1, out)

    def test_ignoring_the_pending_selection_reproduces_issue_303(self):
        # The same script reading only node.busy and the fade, as before the fix: the clock runs through the whole
        # minute while the fetch waits for real frames, and no clip changes.
        before = sb.PAGE_SCRIPT.replace('const replacing = selectionPending();', 'const replacing = false;')
        self.assertNotEqual(before, sb.PAGE_SCRIPT)
        out = evolve_in_node(before, fetch_frames=300)
        self.assertEqual(out['result']['changes'], 0, out)
        self.assertIsNone(out['liveAt'])

    def test_a_crossfade_is_paced_with_the_rest_of_its_replacement(self):
        # A 30 s crossfade (300 steps) after the clip is live, with its node busy and the selection still pending
        # as in the runtime, waits one real frame per 3 steps: faster than real time by the same factor as the
        # fetch, which is what keeps a ten-minute evolve under StudioBudgetTests' wall bound.
        out = evolve_in_node(sb.PAGE_SCRIPT, fade_ticks=300)
        self.assertEqual(out['result']['changes'], 1, out)
        self.assertEqual(out['fadeTicksRun'], 300, out)
        self.assertLessEqual(out['fadeFrames'], 300 // 3 + 2, out)
        self.assertGreaterEqual(out['fadeFrames'], 300 // 3 - 2, out)

    def test_a_studio_without_the_accessor_fails_instead_of_pacing_like_issue_303(self):
        out = evolve_in_node(sb.PAGE_SCRIPT, no_accessor=True)
        self.assertIn('selectionPending', out.get('rejected', ''), out)

    def test_the_real_studio_exposes_a_live_selection_pending_accessor(self):
        # The benchmark throws without this accessor (test above); this keeps the Studio publishing it on
        # SimvltaneaStudio, reading the variable launch() sets before a library fetch, without starting a browser.
        studio = (Path(sb.__file__).parents[2] / 'src/simvltanea/browser/browser.studio.js').read_text()
        published = studio[studio.index('root.SimvltaneaStudio = Object.assign({}, api, {'):]
        published = published[:published.index('snapshot: () => ({')]
        self.assertIn('selectionPending: () => pendingSelection,', published)
        self.assertIn('pendingSelection = true;', studio)

    def test_both_tick_kinds_are_reported(self):
        raw = {'clips': 10, 'panels': 1, 'first_frame_ms': 1, 'change_ms': [2], 'shuffle_ms': [3],
               'heap_start_mib': 4, 'heap_after_evolve_mib': 5, 'page_errors': [],
               'evolve': {'composition_seconds': 600.05, 'changes': 2, 'wall_ms': 6, 'error': None,
                          'failures': 0, 'accelerated_ticks': 5900, 'real_ticks': 101}}
        evolved = sb.summarize(raw, 1)['evolve']
        self.assertEqual(evolved['accelerated_ticks'], 5900)
        self.assertEqual(evolved['real_ticks'], 101)


||||||| bd37161
=======
# Runs the page script's ``bench.evolve`` in Node against a stand-in runtime, clock and Studio. A replacement is
# selected at composition time ``select_at``; its clip then takes ``fetch_frames`` real animation frames to arrive
# (the Studio's ``pendingSelection`` holds meanwhile, with no node busy) and ``decode_frames`` more to decode
# (``node.busy``) before the panel shows it. Fetching and decoding count only real frames, as in a browser.
EVOLVE_HARNESS = r'''
const vm = require('vm');
const {pageScript, seconds, selectAt, fetchFrames, decodeFrames, noAccessor, fadeTicks = 0, otherBusy = null}
  = JSON.parse(require('fs').readFileSync(0, 'utf8'));
const world = {phase: 'idle', left: 0, selectedAt: null, liveAt: null, pendingFrames: 0, pendingTicks: 0,
  fadeLeft: 0, fadeTicksRun: 0, fadeFrames: 0, selection: false, otherTicks: 0, otherFrames: 0};
// Busy work with no selection pending, between composition times otherBusy.from and otherBusy.to: a node busy on its
// own ('node'), the Studio's snapshot reporting busy ('studio'), or a library fetch in flight ('library').
const otherOn = () => otherBusy !== null && clock.simTime >= otherBusy.from && clock.simTime < otherBusy.to;
const node = {item: {name: 'first'}, busy: false};
const clock = {simTime: 0, running: true, frameId: 7, requestFrame: () => 7, cancelFrame: () => {}};
const other = {node: false, studio: false, library: false};
const runtime = {clock, fade: null, nodes: new Map([[1, node]]), report() {}, error: null, running: true};
clock.boundTick = () => {
  clock.simTime += 0.1;
  if (otherBusy !== null) {
    const on = otherOn();
    if (on) world.otherTicks += 1;
    for (const kind of Object.keys(other)) other[kind] = on && otherBusy.kind === kind;
    if (otherBusy.kind === 'node') node.busy = on;
  }
  if (world.phase === 'idle' && world.selectedAt === null && clock.simTime >= selectAt) {
    world.phase = 'fetch'; world.left = fetchFrames; world.selectedAt = clock.simTime; world.selection = true;
  } else if (world.phase === 'fetch') world.pendingTicks += 1;
  // After the clip goes live, its crossfade runs for fadeTicks steps of the Studio's own clock.
  // As in Session.replacePrepared, the node stays busy until its crossfade ends.
  // launch() clears pendingSelection in its finish(), after the crossfade and promotion.
  if (world.fadeLeft > 0) {
    world.fadeTicksRun += 1;
    if (--world.fadeLeft === 0) { runtime.fade = null; node.busy = false; world.selection = false; }
  }
  clock.frameId = clock.requestFrame(clock.boundTick);
};
const onFrame = () => {
  if (otherOn()) world.otherFrames += 1;
  if (world.phase === 'fetch') {
    world.pendingFrames += 1;
    if (--world.left <= 0) { world.phase = 'decode'; world.left = decodeFrames; node.busy = true; }
  } else if (world.phase === 'decode' && --world.left <= 0) {
    world.phase = 'idle'; node.item = {name: 'second'}; world.liveAt = clock.simTime;
    if (fadeTicks) { world.fadeLeft = fadeTicks; runtime.fade = {}; } else { node.busy = false; world.selection = false; }
  }
  if (world.fadeLeft > 0 && world.phase === 'idle' && world.liveAt !== null) world.fadeFrames += 1;
};
let stopped = false;
const queued = [];
const sandbox = {
  console, performance, MessageChannel, URLSearchParams, location: {search: ''}, localStorage: {setItem() {}},
  addEventListener() {},
  // One frame runs every callback queued before it, as in a browser.
  requestAnimationFrame: fn => {
    if (!queued.length) setTimeout(() => {
      if (stopped) return;
      const due = queued.splice(0);
      onFrame();
      for (const callback of due) callback(performance.now());
    }, 0);
    queued.push(fn);
    return queued.length;
  },
  compositionRuntime: runtime,
  // As in browser.studio.js: pendingSelection holds from the selection until the replacement has finished.
  SimvltaneaStudio: {selectionPending: () => world.selection,
    snapshot: () => ({selection: [], panels: 1, busy: other.studio, library: {inflight: other.library ? ['clip'] : []}})},
};
if (noAccessor) delete sandbox.SimvltaneaStudio.selectionPending;
sandbox.window = sandbox;
vm.createContext(sandbox);
vm.runInContext(pageScript, sandbox);
sandbox.StudioBenchmark.evolve(seconds, 60000).then(result => {
  stopped = true;
  process.stdout.write(JSON.stringify({result, selectedAt: world.selectedAt, liveAt: world.liveAt,
    pendingFrames: world.pendingFrames, pendingTicks: world.pendingTicks, fadeTicksRun: world.fadeTicksRun,
    fadeFrames: world.fadeFrames, otherTicks: world.otherTicks, otherFrames: world.otherFrames}));
  process.exit(0);
}, error => { stopped = true; process.stdout.write(JSON.stringify({rejected: String(error && error.message || error)})); process.exit(0); });
'''


def evolve_in_node(page_script: str, *, seconds=60.0, select_at=5.0, fetch_frames=40, decode_frames=5,
                   no_accessor=False, fade_ticks=0, other_busy=None) -> dict:
    payload = {'pageScript': page_script, 'seconds': seconds, 'selectAt': select_at, 'fetchFrames': fetch_frames,
               'decodeFrames': decode_frames, 'noAccessor': no_accessor, 'fadeTicks': fade_ticks,
               'otherBusy': other_busy}
    completed = retry.run(['node', '-e', EVOLVE_HARNESS], input=json.dumps(payload), capture_output=True,
                          text=True, timeout=120, check=False)
    if completed.returncode:
        raise AssertionError(f'node failed: {completed.stderr}')
    return json.loads(completed.stdout)


class EvolvePacingTests(unittest.TestCase):
    """Issue 303: while a replacement fetches or decodes, composition time follows real frames."""

    def test_a_replacement_still_fetching_holds_the_clock_to_real_frames(self):
        out = evolve_in_node(sb.PAGE_SCRIPT)
        self.assertEqual(out['result']['changes'], 1, out)
        self.assertIsNone(out['result']['error'])
        # While the clip was fetching, the clock waited a real frame every REPLACE_TICKS (3) steps: no run ahead.
        self.assertLessEqual(out['pendingTicks'], 3 * out['pendingFrames'], out)
        # Selection to live: three steps per real frame, for the fetch and the decode alike.
        self.assertLessEqual(out['liveAt'] - out['selectedAt'], (3 * (40 + 5) + 3) * 0.1, out)
        self.assertGreaterEqual(out['result']['composition_seconds'], 60.0)

    def test_idle_time_is_still_accelerated(self):
        out = evolve_in_node(sb.PAGE_SCRIPT)
        result = out['result']
        self.assertGreater(result['accelerated_ticks'], 400, result)
        self.assertLess(result['real_ticks'], 100, result)
        self.assertEqual(result['accelerated_ticks'] + result['real_ticks'] >= 600, True, result)

    def test_a_long_fetch_completes_instead_of_running_the_clock_out(self):
        # A fetch of 300 real frames (about 5 s at 60 Hz, a slow-4G clip) inside two minutes of composition time.
        out = evolve_in_node(sb.PAGE_SCRIPT, seconds=120.0, select_at=5.0, fetch_frames=300)
        self.assertEqual(out['result']['changes'], 1, out)
        self.assertLessEqual(out['liveAt'] - out['selectedAt'], (3 * (300 + 5) + 3) * 0.1, out)

    def test_ignoring_the_pending_selection_reproduces_issue_303(self):
        # The same script reading only node.busy and the fade, as before the fix: the clock runs through the whole
        # minute while the fetch waits for real frames, and no clip changes.
        before = (sb.PAGE_SCRIPT
                  .replace('const replacing = selectionPending();', 'const replacing = false;')
                  .replace('while (selectionPending() || ', 'while ('))
        self.assertNotEqual(before, sb.PAGE_SCRIPT)
        out = evolve_in_node(before, fetch_frames=300)
        self.assertEqual(out['result']['changes'], 0, out)
        self.assertIsNone(out['liveAt'])

    def test_a_crossfade_is_paced_with_the_rest_of_its_replacement(self):
        # A 30 s crossfade (300 steps) after the clip is live, with its node busy and the selection still pending
        # as in the runtime, waits one real frame per 3 steps: faster than real time by the same factor as the
        # fetch, which is what keeps a ten-minute evolve under StudioBudgetTests' wall bound.
        out = evolve_in_node(sb.PAGE_SCRIPT, fade_ticks=300)
        self.assertEqual(out['result']['changes'], 1, out)
        self.assertEqual(out['fadeTicksRun'], 300, out)
        self.assertLessEqual(out['fadeFrames'], 300 // 3 + 2, out)
        self.assertGreaterEqual(out['fadeFrames'], 300 // 3 - 2, out)

    def test_busy_work_with_no_selection_pending_waits_one_frame_per_busy_ticks_steps(self):
        # 30 s (300 steps) of busy work with no replacement selected: a node busy on its own, the Studio reporting
        # busy, or a library prefetch in flight (the loading() signal kept from #304). Each waits one real frame
        # per BUSY_TICKS (16) steps, not one per REPLACE_TICKS (3) and not none.
        for kind in ('node', 'studio', 'library'):
            with self.subTest(kind=kind):
                out = evolve_in_node(sb.PAGE_SCRIPT, select_at=1000.0, other_busy={'kind': kind, 'from': 10.0, 'to': 40.0})
                self.assertEqual(out['result']['changes'], 0, out)
                self.assertIsNone(out['selectedAt'], out)
                self.assertGreaterEqual(out['otherTicks'], 299, out)
                self.assertLessEqual(out['otherTicks'], 301, out)
                self.assertGreaterEqual(out['otherFrames'], 300 // 16 - 2, out)
                self.assertLessEqual(out['otherFrames'], 300 // 16 + 2, out)

    def test_dropping_the_loading_signal_stops_pacing_a_library_fetch(self):
        # Without loading() in the busy check, a library prefetch with nothing else busy is idle time: the clock
        # races through it. The test above therefore depends on the loading() signal, not on chance.
        before = sb.PAGE_SCRIPT.replace(' || loading();', ';')
        self.assertNotEqual(before, sb.PAGE_SCRIPT)
        out = evolve_in_node(before, select_at=1000.0, other_busy={'kind': 'library', 'from': 10.0, 'to': 40.0})
        self.assertGreaterEqual(out['otherTicks'], 299, out)
        self.assertLessEqual(out['otherFrames'], 2, out)

    def test_a_studio_without_the_accessor_fails_instead_of_pacing_like_issue_303(self):
        out = evolve_in_node(sb.PAGE_SCRIPT, no_accessor=True)
        self.assertIn('selectionPending', out.get('rejected', ''), out)

    def test_the_real_studio_exposes_a_live_selection_pending_accessor(self):
        # The benchmark throws without this accessor (test above); this keeps the Studio publishing it on
        # SimvltaneaStudio, reading the variable launch() sets before a library fetch, without starting a browser.
        studio = (Path(sb.__file__).parents[2] / 'src/simvltanea/browser/browser.studio.js').read_text()
        published = studio[studio.index('root.SimvltaneaStudio = Object.assign({}, api, {'):]
        published = published[:published.index('snapshot: () => ({')]
        self.assertIn('selectionPending: () => pendingSelection,', published)
        self.assertIn('pendingSelection = true;', studio)

    def test_both_tick_kinds_are_reported(self):
        raw = {'clips': 10, 'panels': 1, 'first_frame_ms': 1, 'change_ms': [2], 'shuffle_ms': [3],
               'heap_start_mib': 4, 'heap_after_evolve_mib': 5, 'page_errors': [],
               'evolve': {'composition_seconds': 600.05, 'changes': 2, 'wall_ms': 6, 'error': None,
                          'failures': 0, 'accelerated_ticks': 5900, 'real_ticks': 101,
                          'replacement_ticks': 90}}
        evolved = sb.summarize(raw, 1)['evolve']
        self.assertEqual(evolved['accelerated_ticks'], 5900)
        self.assertEqual(evolved['real_ticks'], 101)
        self.assertEqual(evolved['replacement_ticks'], 90)


>>>>>>> origin/main
class BudgetArithmeticTests(unittest.TestCase):
    def test_a_budget_from_a_report_passes_it_and_a_slower_run_fails(self):
        report = report_with()
        budget = sb.budget_from_report(report)
        self.assertEqual(budget['schema'], sb.BUDGET_SCHEMA)
        self.assertEqual(sb.over_budget(report, budget), [])
        self.assertEqual(budget['kinds']['library']['time_units']['first_frame_ms'], 80.0)
        slow = report_with(change=600.0)
        problems = sb.over_budget(slow, budget)
        self.assertEqual(len(problems), 2)
        self.assertTrue(all('change_median_ms' in line for line in problems))
        self.assertIn('heap after evolving', ' '.join(sb.over_budget(report_with(heap=30.0), budget)))

    def test_floors_keep_tiny_numbers_from_becoming_tight_budgets(self):
        budget = sb.budget_from_report(report_with(change=1.0, heap=1.0))
        self.assertEqual(budget['kinds']['library']['time_units']['change_median_ms'], sb.TIME_FLOOR_UNITS)
        self.assertEqual(budget['kinds']['library']['heap_after_evolve_mib'], sb.HEAP_FLOOR_MIB)

    def test_a_failure_while_evolving_or_a_page_error_fails_the_budget(self):
        budget = sb.budget_from_report(report_with())
        self.assertIn('failed while evolving', ' '.join(sb.over_budget(report_with(error='boom'), budget)))
        report = report_with()
        report['kinds']['folder']['page_errors'] = ['TypeError: x']
        self.assertIn('page errors', ' '.join(sb.over_budget(report, budget)))
        del budget['kinds']['folder']
        self.assertIn('folder: no budget recorded', sb.over_budget(report_with(), budget))

    def test_the_budget_file_loads_and_covers_both_libraries(self):
        budget = sb.load_budget()
        self.assertEqual(sorted(budget['kinds']), sorted(sb.KINDS))
        self.assertGreaterEqual(budget['parameters']['library_size'], 5000)
        self.assertGreaterEqual(budget['parameters']['folder_size'], 500)
        self.assertGreaterEqual(budget['parameters']['evolve_seconds'], 600)
        with tempfile.TemporaryDirectory() as folder:
            wrong = Path(folder) / 'budget.json'
            wrong.write_text(json.dumps({'schema': 'other'}), encoding='utf-8')
            with self.assertRaises(ValueError):
                sb.load_budget(wrong)

    def test_the_command_refuses_a_library_over_the_studio_limit(self):
        err = io.StringIO()
        with redirect_stderr(err), redirect_stdout(io.StringIO()):
            self.assertEqual(sb.main(['--library-size', '5001']), 2)
        self.assertIn('--library-size', err.getvalue())


def phone_report(first=11000.0, change=1800.0, shuffle=8000.0, heap=6.0, calibration=20.0, counts=(4,)):
    report = report_with(first=first, change=change, shuffle=shuffle, heap=heap, calibration=calibration)
    kind = report['kinds']['library']
    kind.update({'panels': counts[0], 'host_calibration_ms': calibration / 4, 'cpu_throttling_rate': 4.0})
    report['kinds'] = {sb.phone_kind(count): {**copy.deepcopy(kind), 'panels': count} for count in counts}
    report['parameters'].update({'profile': 'phone', 'parallel': False, 'panels': counts[0], **sb.phone_parameters(counts)})
    return report


class PhoneProfileTests(unittest.TestCase):
    """The phone profile's settings, report and budget, without a browser."""

    def test_slow_4g_is_lighthouses_preset_as_devtools_applies_it(self):
        conditions = sb.network_conditions()
        # 150 ms round trip x 3.75; 1,638.4 and 750 kbit/s x 0.9, in bytes a second.
        self.assertEqual(conditions, {'offline': False, 'latency': 562.5, 'downloadThroughput': 188743.68,
                                      'uploadThroughput': 86400.0, 'connectionType': 'cellular4g'})
        self.assertEqual(sb.network_conditions(), conditions)

    def test_the_phone_is_a_touch_viewport_with_a_four_times_slower_cpu(self):
        params = sb.phone_parameters()
        self.assertEqual(params['viewport'], {'width': 390, 'height': 844})
        self.assertEqual((params['device_scale_factor'], params['touch'], params['phone_calibration_ms']), (3, True, 75.0))
        self.assertEqual(params['panel_counts'], [4])
        self.assertEqual(sb.phone_kind(4), 'library-4-panels')
        low, high = sb.PHONE_CPU_TOLERANCE
        self.assertTrue(low < 1 < high)

    def test_the_cpu_is_slowed_to_a_fixed_reference_time_not_by_a_fixed_factor(self):
        # Four times the gate machine's ~19 ms: Lighthouse's mid-tier phone, in calibration units.
        self.assertEqual(sb.PHONE_CALIBRATION_MS, 75.0)
        self.assertEqual(sb.throttling_rate(18.75), 4.0)
        self.assertEqual(sb.throttling_rate(7.5), 10.0)   # a faster machine is slowed more
        self.assertEqual(sb.throttling_rate(75.0), 1.0)
        with self.assertRaises(sb.Unprepared):
            sb.throttling_rate(80.0)                       # a machine slower than the phone cannot emulate it
        with self.assertRaises(ValueError):
            sb.throttling_rate(0)

    def test_a_phone_budget_records_its_profile_and_holds_like_the_desktop_one(self):
        report = phone_report(counts=(4, 3))
        budget = sb.budget_from_report(report)
        self.assertEqual(budget['parameters']['profile'], 'phone')
        self.assertEqual(budget['parameters']['panel_counts'], [4, 3])
        self.assertEqual(budget['parameters']['network'], sb.network_conditions())
        self.assertEqual(sorted(budget['kinds']), ['library-3-panels', 'library-4-panels'])
        self.assertEqual(budget['recorded_with']['host_calibration_ms']['library-4-panels'], 5.0)
        self.assertEqual(budget['recorded_with']['cpu_throttling_rate']['library-4-panels'], 4.0)
        self.assertIn('--profile phone', budget['about'])
        self.assertIn('on the emulated phone', budget['about'])
        self.assertEqual(budget['kinds']['library-4-panels']['time_units']['first_frame_ms'], 1100.0)
        self.assertEqual(sb.over_budget(report, budget), [])
        self.assertEqual(len(sb.over_budget(phone_report(counts=(4, 3), shuffle=20000.0), budget)), 2)
        self.assertEqual(json.dumps(budget, sort_keys=True), json.dumps(sb.budget_from_report(report), sort_keys=True))

    def test_a_phone_budget_must_name_every_panel_count(self):
        budget = sb.budget_from_report(phone_report())
        budget['parameters']['panel_counts'] = [4, 12]
        with self.assertRaises(ValueError):
            sb.check_budget(budget)

    def test_the_phone_table_names_the_emulation(self):
        text = sb.format_table(phone_report())
        self.assertIn('emulated phone (390x844 @3x, touch, CPU slowed to a 75 ms reference, slow 4G)', text)
        self.assertIn('library-4-panels', text)
        header, row = text.splitlines()[1:]
        self.assertEqual(header.index('calib') + len('calib'), row.index('ms', len('library-4-panels')) + len('ms'))

    def test_the_phone_profile_refuses_bad_settings_before_measuring(self):
        with self.assertRaises(ValueError):
            sb.run_benchmark(profile='tablet')
        with self.assertRaises(ValueError):
            sb.run_benchmark(profile='phone', panel_counts=())
        with self.assertRaises(ValueError):
            sb.run_benchmark(profile='phone', panel_counts=(4, 4))
        self.assertEqual(sb.build_parser().parse_args(['--profile', 'phone', '--check-budget']).check_budget, '')

    def test_the_phone_budget_file_loads_and_measures_the_public_library_at_four_panels(self):
        budget = sb.load_budget(sb.PHONE_BUDGET_FILE)
        params = budget['parameters']
        self.assertEqual(params['profile'], 'phone')
        self.assertEqual(params['panel_counts'], list(sb.PHONE_PANEL_COUNTS))
        self.assertEqual(sorted(budget['kinds']), sorted(sb.phone_kind(count) for count in sb.PHONE_PANEL_COUNTS))
        self.assertEqual({key: params[key] for key in ('viewport', 'device_scale_factor', 'touch', 'phone_calibration_ms',
                                                       'network')},
                         {key: value for key, value in sb.phone_parameters().items() if key != 'panel_counts'})
        self.assertGreaterEqual(params['library_size'], 5000)
        self.assertGreaterEqual(params['evolve_seconds'], 600)
        desktop = sb.load_budget()
        # The phone is held to its own budget, beside the desktop one and in the same units.
        self.assertEqual(budget['margins'], desktop['margins'])
        self.assertEqual(budget['schema'], desktop['schema'])


# A stand-in for the Studio the page script drives: a runtime whose clock ticks only when asked (as the Studio's
# does), nodes that change clip every 3 s of composition time with a 2 s crossfade, and a snapshot.
FAKE_STUDIO = r'''
(() => {
  const nodes = new Map([1, 2, 3].map(k => [k, {item: {name: `clip-${k}`}, busy: false, decks: [],
    media: {readyState: 4, videoWidth: 64}}]));
  const r = window.compositionRuntime = {error: null, running: true, nodes, fade: null, reports: 0,
    report(error) { this.reports += 1; }};
  const clock = r.clock = {simTime: 0, running: true, frameId: null, ticks: 0,
    requestFrame: fn => requestAnimationFrame(fn), cancelFrame: id => cancelAnimationFrame(id)};
  let next = 3, generation = 0;
  clock.boundTick = () => {
    clock.ticks += 1; clock.simTime += .1;
    if (r.fade && clock.simTime >= r.fade.end) {
      r.fade = null;
      // A replacement that fails as its crossfade ends: Session.report, never r.error or a page error.
      if (window.failAtFadeEnd) r.report(new Error('the incoming clip could not be decoded'), null);
    }
    if (!r.fade && clock.simTime >= next) {
      generation += 1; next += 3;
      [...nodes.values()][generation % 3].item = {name: `clip-new-${generation}`};
      r.fade = {end: clock.simTime + 2};
    }
    clock.frameId = clock.requestFrame(clock.boundTick);
  };
  // Still until the benchmark evolves it, so its composition time starts at 0.
  window.fakeSnapshot = {selection: ['clip-1', 'clip-2'], panels: 2};
  window.fakeSelectionPending = false;
  window.SimvltaneaStudio = {
    // Counted, so a test can wait for the page script to have looked at the Studio.
    snapshot: () => { window.snapshotReads = (window.snapshotReads || 0) + 1; return window.fakeSnapshot; },
    selectionPending: () => Boolean(window.fakeSelectionPending),
  };
})();
'''


class PageScriptTests(unittest.TestCase):
    """The page script on a stand-in Studio: what it waits for and what it counts (#269, #273)."""

    @classmethod
    def setUpClass(cls):
        from playwright.sync_api import sync_playwright
        cls.pw = sync_playwright().start()
        cls.browser = sb._launch(cls.pw, sb.browser_executable())

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.pw.stop()

    def page(self, query='?mix=s0.1.2'):
        context = self.browser.new_context()
        self.addCleanup(context.close)
        page = context.new_page()
        page.route('http://bench.test/**', lambda route: route.fulfill(body='<!doctype html><title>bench</title>',
                                                                      content_type='text/html'))
        page.add_init_script(FAKE_STUDIO)
        page.add_init_script(sb.PAGE_SCRIPT)
        page.goto('http://bench.test/watch.html' + query)
        return page

    def test_the_first_frame_waits_for_every_requested_panel(self):
        page = self.page()
        # A provisional composition of two of the three panels asked for, on screen: not the first frame.
        reads = page.evaluate("() => { compositionRuntime.nodes.delete(3); return window.snapshotReads || 0; }")
        # watchFirst has looked at the provisional composition at least twice since then (once may have begun before).
        page.wait_for_function(f'(window.snapshotReads || 0) >= {reads + 2}', timeout=5000)
        self.assertEqual(page.evaluate('StudioBenchmark.requested'), 3)
        self.assertIsNone(page.evaluate('StudioBenchmark.first'))
        page.evaluate("""() => { compositionRuntime.nodes.set(3, {item: {name: 'clip-3'}, busy: false, decks: [],
          media: {readyState: 4, videoWidth: 64}}); window.fakeSnapshot = {selection: ['clip-1', 'clip-2', 'clip-3'], panels: 3}; }""")
        page.wait_for_function('StudioBenchmark.first !== null', timeout=5000)

    def test_evolving_settles_a_crossfade_begun_at_its_end_and_counts_its_failure(self):
        page = self.page()
        # 10 s of composition time: the replacement at 9 s is still crossfading (to 11 s) when the interval ends,
        # and fails as it ends. The clock is restored so it can finish, and its failure is counted.
        result = page.evaluate("""async () => { window.failAtFadeEnd = true;
          const result = await StudioBenchmark.evolve(10, 20000);
          return {...result, fade: compositionRuntime.fade, reports: compositionRuntime.reports,
            restored: compositionRuntime.clock.requestFrame.toString().includes('requestAnimationFrame')}; }""")
        self.assertIsNone(result['fade'])
        self.assertTrue(result['restored'])
        self.assertGreaterEqual(result['composition_seconds'], 10)
        self.assertLess(result['composition_seconds'], 10.2)
        self.assertGreater(result['changes'], 0)
        # Replacements at 3 s and 6 s ended inside the interval, the one at 9 s after it: all three failed.
        self.assertEqual(result['failures'], 3, result)
        self.assertEqual(result['reports'], 3)
        self.assertEqual(result['error'], '; '.join(['the incoming clip could not be decoded'] * 3))
        # The clock runs on after evolving, on real animation frames.
        ticks = page.evaluate('compositionRuntime.clock.ticks')
        page.wait_for_function(f'compositionRuntime.clock.ticks > {ticks + 3}', timeout=5000)

    def test_evolving_settles_a_fetching_replacement_and_counts_its_failure(self):
        page = self.page()
        # A replacement still fetching when the accelerated interval ends (selectionPending() holds while r.fade is
        # null and no node is busy): the post-interval settle loop waits until the fetch settles and counts its failure.
        result = page.evaluate("""async () => {
          const r = compositionRuntime, clock = r.clock, baseTick = clock.boundTick;
          let started = false, settled = false, sawClearFadeAndIdle = false;
          clock.boundTick = () => {
            baseTick();
            if (!started && clock.simTime >= 1.5) {
              started = true;
              window.fakeSelectionPending = true;
              // Clear and fail after real animation frames on the restored clock, before FAKE_STUDIO's first fade at 3 s.
              let wait = 6;
              (function step() {
                if (--wait > 0) { requestAnimationFrame(step); return; }
                sawClearFadeAndIdle = r.fade === null && ![...r.nodes.values()].some(n => n.busy);
                window.fakeSelectionPending = false;
                settled = true;
                r.report(new Error('the replacement clip could not be fetched'), null);
              })();
            }
          };
          const result = await StudioBenchmark.evolve(2, 20000);
          return {...result, settled, sawClearFadeAndIdle, pending: SimvltaneaStudio.selectionPending(),
            reports: r.reports};
        }""")
        self.assertTrue(result['settled'])
        self.assertTrue(result['sawClearFadeAndIdle'])
        self.assertFalse(result['pending'])
        self.assertGreaterEqual(result['composition_seconds'], 2)
        self.assertLess(result['composition_seconds'], 2.2)
        self.assertEqual(result['failures'], 1, result)
        self.assertEqual(result['reports'], 1)
        self.assertEqual(result['error'], 'the replacement clip could not be fetched')


class StudioBudgetTests(unittest.TestCase):
    """The real Studio on 5,000 public clips and a 500-clip folder, held to the recorded budget."""

    @classmethod
    def setUpClass(cls):
        cls.budget = sb.load_budget()
        cls.report, cls.problems = sb.check_budget(cls.budget)

    def test_both_libraries_are_within_budget(self):
        self.assertEqual(self.problems, [], json.dumps(self.report['kinds'], indent=1, sort_keys=True))

    def test_the_run_did_what_it_measures(self):
        params = self.budget['parameters']
        library, folder = self.report['kinds']['library'], self.report['kinds']['folder']
        self.assertEqual(library['clips'], params['library_size'])
        self.assertEqual((folder['clips'], folder['refused']), (params['folder_size'], 0))
        for kind in (library, folder):
            self.assertEqual(kind['panels'], sb.DEFAULTS['panels'])
            self.assertEqual(kind['page_errors'], [])
            self.assertIsNone(kind['evolve']['error'])
            # A replacement that failed is handled by the runtime without a page error; it is counted here.
            self.assertEqual(kind['evolve']['failures'], 0)
            self.assertGreaterEqual(kind['evolve']['composition_seconds'], params['evolve_seconds'])
            # Ten minutes of composition time is evolved without waiting ten minutes, and the field changes.
            self.assertLess(kind['evolve']['wall_ms'], params['evolve_seconds'] * 1000 / 4)
            self.assertGreater(kind['evolve']['clips_changed'], 0)
            # This value comes from polling the real Studio during real replacements. Unlike a source-text
            # assertion, it fails if the accessor is absent, disconnected from launch(), or never becomes true.
            self.assertGreater(kind['evolve']['replacement_ticks'], 0)
            self.assertLess(kind['evolve']['replacement_ticks'],
                            kind['evolve']['accelerated_ticks'] + kind['evolve']['real_ticks'])
            self.assertTrue(all(kind['units'][key] > 0 for key in sb.REPORTED_TIMES))

    def test_the_fixture_is_deterministic(self):
        bases = sb.build_base_clips()
        manifest, _ = sb.build_library(bases, self.budget['parameters']['library_size'])
        self.assertEqual(hashlib.sha256(sb.manifest_text(manifest).encode()).hexdigest(),
                         self.report['fixture']['library_manifest_sha256'])
        self.assertEqual(sb.build_folder(bases, self.budget['parameters']['folder_size'],
                                         TEST_ROOT / 'folder-repeat'), self.report['fixture']['folder_sha256'])



class PhoneBudgetTests(unittest.TestCase):
    """The real Studio on 5,000 public clips on the emulated phone, held to the recorded phone budget."""

    @classmethod
    def setUpClass(cls):
        cls.budget = sb.load_budget(sb.PHONE_BUDGET_FILE)
        cls.report, cls.problems = sb.check_budget(cls.budget)

    def test_the_phone_is_within_budget(self):
        self.assertEqual(self.problems, [], json.dumps(self.report['kinds'], indent=1, sort_keys=True))

    def test_the_run_did_what_it_measures_on_the_emulated_phone(self):
        params = self.budget['parameters']
        self.assertEqual(self.report['parameters']['profile'], 'phone')
        self.assertEqual(sorted(self.report['kinds']), sorted(sb.phone_kind(count) for count in params['panel_counts']))
        low, high = (sb.PHONE_CALIBRATION_MS * bound for bound in sb.PHONE_CPU_TOLERANCE)
        for count in params['panel_counts']:
            kind = self.report['kinds'][sb.phone_kind(count)]
            self.assertEqual(kind['clips'], params['library_size'])
            self.assertEqual(kind['panels'], count)
            self.assertEqual(kind['page_errors'], [])
            self.assertIsNone(kind['evolve']['error'])
            self.assertEqual(kind['evolve']['failures'], 0)
            self.assertGreaterEqual(kind['evolve']['composition_seconds'], params['evolve_seconds'])
            self.assertGreater(kind['evolve']['clips_changed'], 0)
            # The CPU was slowed until the reference workload took the emulated phone's time.
            self.assertTrue(low <= kind['calibration_ms'] <= high, kind['calibration_ms'])
            self.assertGreater(kind['cpu_throttling_rate'], 1)
            self.assertGreater(kind['calibration_ms'], kind['host_calibration_ms'])
            # The network was slowed: the page, the manifest and a clip are three round trips of 562.5 ms.
            self.assertGreater(kind['first_frame_ms'], 3 * sb.network_conditions()['latency'])
            self.assertTrue(all(kind['units'][key] > 0 for key in sb.REPORTED_TIMES))


if __name__ == '__main__':
    unittest.main()
