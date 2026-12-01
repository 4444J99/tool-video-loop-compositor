"""Viewer safety: flash measurement, the limiter, calm mode and the first-screen warning.

The measurement and the limiter in browser.safety.js are pure and run in Node on synthetic frames:
known luminances, flicker at known rates over large and small areas, bright-only and small changes,
cuts, noise and checkerboards. Every limited case is re-measured by a separate meter on the frames as
they reach the screen (at the contrast the limiter applied) and must stay at or under three flashes in
every second (one in calm mode); still and slow pictures must never be touched. The staged Studio is
then driven in headless Chrome: the warning and the calm-mode switch are on the first screen, the
system's reduced-motion setting turns calm mode on, the choice is kept, and a real flashing canvas on
the page is measured and greyed within a second.
"""
from __future__ import annotations

import json
import unittest
from pathlib import Path

import simvltanea.browser.test_browser_studio as harness
from simvltanea import subprocess_retry as retry

SAFETY = Path(__file__).with_name('browser.safety.js')

# Synthetic frames: W x H grey (or coloured) RGBA images; scene(t, x, y) gives one 0..255 sRGB grey.
HARNESS = r'''
const S = require(process.argv[1]);
const W = 48, H = 36;
function frame(scene, t) {
  const rgba = new Uint8ClampedArray(W * H * 4);
  for (let y = 0; y < H; y++) for (let x = 0; x < W; x++) {
    const v = scene(t, x, y), at = (y * W + x) * 4;
    rgba[at] = rgba[at + 1] = rgba[at + 2] = v; rgba[at + 3] = 255;
  }
  return rgba;
}
const square = hz => t => Math.floor(t * hz * 2 / 1000) % 2;
// A deterministic generator (mulberry32) for the noise scenes.
function random(seed) { return () => { seed |= 0; seed = seed + 0x6D2B79F5 | 0; let r = Math.imul(seed ^ seed >>> 15, 1 | seed);
  r = r + Math.imul(r ^ r >>> 7, 61 | r) ^ r; return ((r ^ r >>> 14) >>> 0) / 4294967296; }; }
function noise(seed, hz) { const next = random(seed), cells = new Map();
  return (t, x, y) => { const step = Math.floor(t * hz / 1000), key = `${step}:${x >> 1}:${y >> 1}`;
    if (!cells.has(key)) cells.set(key, next() < .5 ? 0 : 255); return cells.get(key); }; }
const SCENES = {
  still: () => 128,
  split: (t, x) => (x < W / 2 ? 255 : 0),
  slowFade: t => Math.round(127.5 + 127.5 * Math.sin(2 * Math.PI * t / 4000)),
  oneCut: t => (t < 1500 ? 20 : 235),
  cutEvery2s: t => (Math.floor(t / 2000) % 2 ? 235 : 20),
  flicker1: t => square(1)(t) ? 255 : 0,
  flicker3: t => square(3)(t) ? 255 : 0,
  flicker5: t => square(5)(t) ? 255 : 0,
  flicker10: t => square(10)(t) ? 255 : 0,
  flicker15: t => square(15)(t) ? 255 : 0,
  flicker25: t => square(25)(t) ? 255 : 0,
  halfFlicker10: (t, x) => (x < W / 2 ? (square(10)(t) ? 255 : 0) : 60),
  checker8: (t, x, y) => (((x >> 3) + (y >> 3)) % 2 ? square(8)(t) : 1 - square(8)(t)) ? 255 : 0,
  cuts7: t => (Math.floor(t / 140) % 2 ? 235 : 20),
  noise12: noise(7, 12),
  flickerThenStill: (t, x) => (t < 2000 ? (square(10)(t) ? 255 : 0) : (x < W / 2 ? 255 : 0)),
};
// Run a scene through a limiter, re-measuring the frames as drawn with an independent meter.
function limited(name, {calm = false, ms = 6000, fps = 60} = {}) {
  const limiter = new S.FlashLimiter({calm}), meter = new S.FlashMeter();
  let worst = 0, least = 1, clampedAt = null; const trace = [];
  for (let i = 0; i * 1000 / fps < ms; i++) {
    const t = i * 1000 / fps, raw = frame(SCENES[name], t);
    meter.push(t, S.cellLuminance(raw, W, H, S.COLS, S.ROWS, limiter.contrast));
    worst = Math.max(worst, meter.transitions());
    limiter.observe(t, raw, W, H);
    if (limiter.contrast < 1 && clampedAt === null) clampedAt = t;
    least = Math.min(least, limiter.contrast); trace.push(limiter.contrast);
  }
  return {worst, least, clampedAt, final: limiter.state(), cut: limiter.cutSeconds(.2), trace};
}
// Measure a scene unlimited: the most transitions in any second.
function measured(name, ms = 3000, fps = 60) {
  const meter = new S.FlashMeter(); let worst = 0;
  for (let i = 0; i * 1000 / fps < ms; i++) {
    const t = i * 1000 / fps;
    meter.push(t, S.cellLuminance(frame(SCENES[name], t), W, H)); worst = Math.max(worst, meter.transitions());
  }
  return worst;
}
'''


def run_node(body: str):
    completed = retry.run(['node', '-e', HARNESS + body, str(SAFETY)], capture_output=True, text=True, timeout=300)
    if completed.returncode:
        raise AssertionError(completed.stderr)
    return completed.stdout


def node_json(body: str):
    return json.loads(run_node(body))


class LuminanceTests(unittest.TestCase):
    def test_relative_luminance_is_the_wcag_formula(self):
        out = node_json(r'''process.stdout.write(JSON.stringify([[0,0,0],[1,1,1],[.5,.5,.5],[1,0,0],[0,1,0],[0,0,1],
          [.04045,.04045,.04045]].map(c => S.relativeLuminance(...c))));''')
        for value, expected in zip(out, (0, 1, 0.21404, 0.2126, 0.7152, 0.0722, 0.04045 / 12.92)):
            self.assertAlmostEqual(value, expected, places=5)

    def test_cells_are_equal_area_means_and_model_the_applied_contrast(self):
        out = node_json(r'''
const split = frame(SCENES.split, 0);
const full = Array.from(S.cellLuminance(split, W, H));
const flat = Array.from(S.cellLuminance(split, W, H, S.COLS, S.ROWS, 0));
const half = Array.from(S.cellLuminance(split, W, H, S.COLS, S.ROWS, .5));
// A cell straddling a sharp edge: 2 columns per cell here, so cell 0 of a 1-pixel stripe is a half mean.
const stripe = new Uint8ClampedArray(W * H * 4).fill(0);
for (let y = 0; y < H; y++) { const at = y * W * 4; stripe[at] = stripe[at + 1] = stripe[at + 2] = 255; }
const edge = S.cellLuminance(stripe, W, H)[0];
let refused = null; try { S.cellLuminance(new Uint8ClampedArray(4), 2, 2); } catch (error) { refused = error.message; }
process.stdout.write(JSON.stringify({cols: S.COLS, rows: S.ROWS, full, flat, half, edge, refused}));''')
        cols, rows = out['cols'], out['rows']
        self.assertEqual(len(out['full']), cols * rows)
        for row in range(rows):
            for col in range(cols):
                self.assertEqual(out['full'][row * cols + col], 1 if col < cols // 2 else 0)
        # contrast(0) is an even mid grey (sRGB .5) everywhere; contrast(.5) narrows the swing around it.
        self.assertTrue(all(abs(v - 0.21404) < 1e-5 for v in out['flat']))
        self.assertAlmostEqual(out['half'][0], 0.52252, places=4)   # sRGB .75
        self.assertAlmostEqual(out['half'][-1], 0.05087, places=4)  # sRGB .25
        self.assertAlmostEqual(out['edge'], 0.5)
        self.assertEqual(out['refused'], 'Invalid frame')


class FlashMeterTests(unittest.TestCase):
    def test_full_screen_flicker_counts_two_transitions_per_cycle(self):
        out = node_json(r'''process.stdout.write(JSON.stringify(
          ['flicker1', 'flicker3', 'flicker5', 'flicker10'].map(name => measured(name))));''')
        # A square wave at f Hz turns 2f times a second; frame timing may add one at a window edge.
        for worst, hz in zip(out, (1, 3, 5, 10)):
            self.assertIn(worst, (2 * hz, 2 * hz + 1), hz)

    def test_small_areas_bright_only_and_small_changes_are_not_flashes(self):
        out = node_json(r'''
function cells(lit) { // lit(col, row) on the 24 x 18 grid flickers at 10 Hz; everything else stays dark
  return (t, x, y) => (lit(Math.floor(x / 2), Math.floor(y / 2)) && square(10)(t) ? 255 : 20); }
Object.assign(SCENES, {
  // 11 of a region's 48 cells (23%) is below a quarter of any 8 x 6 block; 12 (25%) is not.
  small: cells((c, r) => c < 4 && r < 3 && !(c === 3 && r === 2)),
  quarter: cells((c, r) => c < 4 && r < 3),
  bright: t => (square(10)(t) ? 255 : 237),   // luminance 1.0 and 0.846: the darker state is not below 0.8
  slight: t => (square(10)(t) ? 152 : 142),   // 0.314 and 0.270: less than a tenth apart
  belowBright: t => (square(10)(t) ? 255 : 226), // 1.0 and 0.76: a real flash
});
process.stdout.write(JSON.stringify(Object.fromEntries(
  ['small', 'quarter', 'bright', 'slight', 'belowBright', 'still', 'slowFade', 'oneCut'].map(name => [name, measured(name, 6000)]))));''')
        self.assertEqual(out['small'], 0)
        self.assertGreaterEqual(out['quarter'], 20)
        self.assertEqual(out['bright'], 0)
        self.assertEqual(out['slight'], 0)
        self.assertGreaterEqual(out['belowBright'], 20)
        self.assertEqual(out['still'], 0)
        # A slow full swing turns once each way per cycle: never a flash within a second.
        self.assertLessEqual(out['slowFade'], 1)
        self.assertEqual(out['oneCut'], 1)

    def test_frames_must_arrive_in_order_on_the_meter_grid(self):
        out = node_json(r'''
const meter = new S.FlashMeter(), grid = new Float64Array(S.COLS * S.ROWS);
meter.push(10, grid); const errors = [];
try { meter.push(5, grid); } catch (error) { errors.push(error.message); }
try { meter.push(20, new Float64Array(3)); } catch (error) { errors.push(error.message); }
process.stdout.write(JSON.stringify(errors));''')
        self.assertEqual(out, ['Frames must arrive in time order', 'Frame grid does not match the meter'])


class FlashLimiterTests(unittest.TestCase):
    FLASHING = ['flicker5', 'flicker10', 'flicker15', 'flicker25', 'halfFlicker10', 'checker8', 'cuts7', 'noise12']

    def test_flashing_is_held_to_three_flashes_a_second_and_one_in_calm_mode(self):
        out = node_json(r'''
const names = %s;
process.stdout.write(JSON.stringify(Object.fromEntries(names.flatMap(name => [false, true].map(calm => {
  const {worst, least, clampedAt, final} = limited(name, {calm});
  return [`${name}:${calm}`, {worst, least, clampedAt, clamps: final.clamps}];
})))));''' % json.dumps(self.FLASHING))
        for name in self.FLASHING:
            standard, calm = out[f'{name}:false'], out[f'{name}:true']
            with self.subTest(scene=name):
                self.assertLessEqual(standard['worst'], 6, standard)      # three flashes
                self.assertLessEqual(calm['worst'], 3, calm)              # one flash
                self.assertEqual(standard['least'], 0, standard)          # greyed when it flashed
                self.assertGreaterEqual(standard['clamps'], 1)
                self.assertLess(standard['clampedAt'], 1000, standard)    # within the first second

    def test_still_slow_and_occasional_changes_are_never_touched(self):
        out = node_json(r'''
process.stdout.write(JSON.stringify(Object.fromEntries(['still', 'split', 'slowFade', 'oneCut', 'cutEvery2s', 'flicker1']
  .map(name => { const {least, final, cut} = limited(name, {ms: 8000}); return [name, {least, clamps: final.clamps, cut}]; }))));''')
        for name, result in out.items():
            with self.subTest(scene=name):
                self.assertEqual(result['least'], 1, result)
                self.assertEqual(result['clamps'], 0, result)
        self.assertEqual(out['still']['cut'], 0.2)

    def test_contrast_returns_once_the_flashing_stops(self):
        out = node_json(r'''
const standard = limited('flickerThenStill', {ms: 40000}), calm = limited('flickerThenStill', {calm: true, ms: 60000});
const firstFull = trace => trace.findIndex((c, i) => i > 120 && c === 1);
process.stdout.write(JSON.stringify({standard: firstFull(standard.trace) / 60, calm: firstFull(calm.trace) / 60,
  rising: standard.trace.slice(150).every((c, i, all) => i === 0 || c >= all[i - 1])}));''')
        # The flicker stops at 2 s; full contrast returns gradually, never stepping back down.
        self.assertGreater(out['standard'], 3)
        self.assertLess(out['standard'], 30)
        self.assertGreater(out['calm'], out['standard'])
        self.assertLess(out['calm'], 60)
        self.assertTrue(out['rising'])

    def test_cuts_are_softened_near_flashing_and_in_calm_mode(self):
        out = node_json(r'''
const quiet = new S.FlashLimiter(), calm = new S.FlashLimiter({calm: true});
const before = [quiet.cutSeconds(.2), quiet.cutSeconds(1.2), quiet.cutSeconds(0), calm.cutSeconds(0), calm.cutSeconds(3)];
const busy = new S.FlashLimiter();
for (let t = 0; t <= 400; t += 1000 / 60) busy.observe(t, frame(SCENES.flicker5, t), W, H);
const near = [busy.state().transitions, busy.state().contrast, busy.cutSeconds(.2)];
calm.setCalm(false);
process.stdout.write(JSON.stringify({before, near, released: calm.cutSeconds(.2)}));''')
        self.assertEqual(out['before'], [0.2, 1.2, 0, 2, 3])
        transitions, contrast, cut = out['near']
        self.assertGreaterEqual(transitions, 2)
        self.assertEqual(contrast, 1)
        self.assertEqual(cut, 1)
        self.assertEqual(out['released'], 0.2)

    def test_same_frames_give_the_same_bytes(self):
        body = r'''process.stdout.write(JSON.stringify(['flicker10', 'noise12', 'checker8', 'flickerThenStill']
          .map(name => limited(name, {ms: 8000}))));'''
        first, second = run_node(body), run_node(body)
        self.assertEqual(first, second)
        self.assertGreater(len(first), 1000)


class SafetyBrowserTests(unittest.TestCase):
    """The staged Studio in headless Chrome, through the same harness as test_browser_studio."""

    setUpClass = harness.StudioBrowserTests.__dict__['setUpClass']
    tearDownClass = harness.StudioBrowserTests.__dict__['tearDownClass']
    open = harness.StudioBrowserTests.open
    snapshot = harness.StudioBrowserTests.snapshot

    def test_first_screen_warns_and_offers_calm_mode(self):
        for width, height in ((360, 740), (1440, 900)):
            with self.subTest(width=width):
                page = self.open(width=width, height=height)
                self.assertTrue(page.is_visible('#safety'))
                self.assertIn('flash', page.inner_text('#safety').lower())
                switch = page.get_by_role('button', name='Calm mode', exact=True).first
                self.assertTrue(switch.is_visible())
                self.assertEqual(page.get_attribute('#calm', 'aria-pressed'), 'false')
                box = page.locator('#safety').bounding_box()
                corner = page.locator('#corner').bounding_box()
                bar = page.locator('#bar').bounding_box()
                self.assertGreaterEqual(box['x'], 0)
                self.assertLessEqual(box['x'] + box['width'], width)
                # Neither the page controls nor the play controls are covered.
                for other in (corner, bar):
                    apart = (box['x'] + box['width'] <= other['x'] or other['x'] + other['width'] <= box['x'] or
                             box['y'] + box['height'] <= other['y'] or other['y'] + other['height'] <= box['y'])
                    self.assertTrue(apart, (box, other))
                snap = self.snapshot(page)
                self.assertFalse(snap['calm'])
                self.assertTrue(snap['safetyNotice'])
                page.wait_for_function('() => SimvltaneaStudio.snapshot().safety.samples > 5')
                self.assertTrue(self.snapshot(page)['safety']['measurable'])

    def test_ok_dismisses_the_warning_for_this_browser(self):
        page = self.open()
        page.click('#safety-ok')
        self.assertFalse(page.is_visible('#safety'))
        page.reload()
        page.wait_for_function('() => window.SimvltaneaStudio && SimvltaneaStudio.snapshot().seed !== null')
        self.assertFalse(page.is_visible('#safety'))
        self.assertFalse(self.snapshot(page)['safetyNotice'])

    def test_a_press_elsewhere_puts_the_warning_away_for_this_visit_only(self):
        page = self.open()
        self.assertTrue(page.is_visible('#safety'))
        # A press inside the warning keeps it.
        page.locator('#safety-title').click()
        self.assertTrue(page.is_visible('#safety'))
        box = page.locator('#frame').bounding_box()
        page.mouse.click(box['x'] + box['width'] - 40, box['y'] + box['height'] / 2)
        page.wait_for_function("() => document.querySelector('#safety').hidden")
        # The panel the warning sat over can now be pressed.
        corner = page.locator('#stage .loop').first.bounding_box()
        hit = page.evaluate('([x, y]) => document.elementFromPoint(x, y).closest("#safety")',
                            [corner['x'] + 20, corner['y'] + 30])
        self.assertIsNone(hit)
        page.reload()
        page.wait_for_function('() => window.SimvltaneaStudio && SimvltaneaStudio.snapshot().seed !== null')
        self.assertTrue(page.is_visible('#safety'))

    def test_reduced_motion_turns_calm_mode_on_and_the_choice_is_kept(self):
        page = self.open(reduced_motion='reduce')
        snap = self.snapshot(page)
        self.assertTrue(snap['calm'])
        self.assertTrue(snap['held'])
        self.assertTrue(snap['safety']['calm'])
        self.assertEqual(page.get_attribute('#calm', 'aria-pressed'), 'true')
        self.assertEqual(page.evaluate('compositionRuntime.cutSeconds(0)'), 2)
        # ?calm=0 overrides the system setting.
        override = self.open('?calm=0', reduced_motion='reduce')
        self.assertFalse(self.snapshot(override)['calm'])
        # Switching it off is remembered here, over the system setting.
        page.click('#calm')
        page.wait_for_function('() => !SimvltaneaStudio.snapshot().calm')
        self.assertFalse(self.snapshot(page)['safety']['calm'])
        page.reload()
        page.wait_for_function('() => window.SimvltaneaStudio && SimvltaneaStudio.snapshot().seed !== null')
        self.assertFalse(self.snapshot(page)['calm'])

    def test_calm_mode_by_key_stops_changes_and_filters_and_softens_cuts(self):
        page = self.open()
        self.assertTrue(self.snapshot(page)['filters'])
        self.assertEqual(page.evaluate('compositionRuntime.cutSeconds(0.2)'), 0.2)
        page.locator('#stage').focus()
        page.keyboard.press('c')
        page.wait_for_function('() => SimvltaneaStudio.snapshot().calm')
        snap = self.snapshot(page)
        self.assertFalse(snap['filters'])
        self.assertTrue(page.is_disabled('#effects'))
        self.assertEqual(page.get_attribute('#about-calm', 'aria-pressed'), 'true')
        self.assertEqual(page.evaluate('compositionRuntime.cutSeconds(0.2)'), 2)
        self.assertIn('Calm mode on', snap['toast'])
        keys = page.evaluate("() => [...document.querySelectorAll('#key-list dt')].map(t => t.textContent)")
        self.assertIn('C', keys)
        page.keyboard.press('c')
        page.wait_for_function('() => !SimvltaneaStudio.snapshot().calm')
        self.assertTrue(self.snapshot(page)['filters'])

    def test_a_flashing_picture_is_measured_and_greyed_on_the_page(self):
        page = self.open()
        result = page.evaluate('''async () => {
          // A full-frame canvas panel flashing black and white at 10 Hz, inside its own guarded frame.
          const host = document.createElement('div'), layer = document.createElement('div');
          const box = document.createElement('div'), canvas = document.createElement('canvas');
          Object.assign(host.style, {position: 'fixed', inset: '0', zIndex: '-1'});
          box.className = 'loop'; Object.assign(box.style, {position: 'absolute', inset: '0'});
          canvas.width = 64; canvas.height = 48; Object.assign(canvas.style, {width: '100%', height: '100%'});
          box.append(canvas); layer.append(box); host.append(layer); document.body.append(host);
          const paint = canvas.getContext('2d'), began = performance.now();
          const guard = new SimvltaneaSafety.StageGuard(host, {layers: [layer]});
          let greyedAt = null, flashing = true;
          (function draw(now) {
            if (!flashing) return;
            paint.fillStyle = Math.floor((now - began) / 50) % 2 ? '#fff' : '#000'; paint.fillRect(0, 0, 64, 48);
            if (greyedAt === null && host.style.filter === 'contrast(0)') greyedAt = now - began;
            requestAnimationFrame(draw);
          })(began);
          guard.start();
          await new Promise(resolve => setTimeout(resolve, 2500));
          flashing = false; guard.stop();
          const state = guard.state(); host.remove();
          return {greyedAt, state};
        }''')
        self.assertIsNotNone(result['greyedAt'], result)
        self.assertLess(result['greyedAt'], 1000, result)
        self.assertGreaterEqual(result['state']['clamps'], 1)
        self.assertLessEqual(result['state']['peakTransitions'], 6)
        self.assertTrue(result['state']['measurable'])


if __name__ == '__main__':
    unittest.main()
