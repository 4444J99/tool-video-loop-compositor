"""Viewer safety: flash measurement, the limiter, calm mode and the first-screen warning.

The measurement and the limiter in browser.safety.js are pure and run in Node on synthetic frames:
known luminances, flicker at known rates over large and small areas, bright-only and small changes,
cuts, noise and checkerboards. Every limited case is re-measured by a separate meter on the frames as
they reach the screen (at the contrast the limiter applied) and must stay at or under three flashes in
every second (one in calm mode); still and slow pictures must never be touched. The staged Studio is
then driven in headless Chrome: the warning and the calm-mode switch are on the first screen, the
system's reduced-motion setting turns calm mode on, the choice is kept, and a real flashing canvas on
the page is measured and greyed within a second.

Red flashes (WCAG 2.2's saturated-red rule) are measured the same way on coloured frames: a red and
grey alternation at constant luminance is counted as red flashing and missed by the luminance rule
alone, reds below the chromaticity bounds and steady reds are not counted, and a saturated red canvas
flashing on the page is held to three flashes a second.
"""
from __future__ import annotations

import base64
import json
import shutil
import tempfile
import unittest
from pathlib import Path

import simvltanea.browser.test_browser_studio as harness
from simvltanea import subprocess_retry as retry
from tools.media import flash_traces as ft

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
// Coloured frames: paint(t, x, y) gives one [r, g, b] in 0..255 sRGB.
function colourFrame(paint, t) {
  const rgba = new Uint8ClampedArray(W * H * 4);
  for (let y = 0; y < H; y++) for (let x = 0; x < W; x++) {
    const [r, g, b] = paint(t, x, y), at = (y * W + x) * 4;
    rgba[at] = r; rgba[at + 1] = g; rgba[at + 2] = b; rgba[at + 3] = 255;
  }
  return rgba;
}
// The grey whose relative luminance is closest to pure red's (0.2126).
const RED_GREY = (() => { let best = 0; for (let v = 0; v < 256; v++)
  if (Math.abs(S.relativeLuminance(v / 255, v / 255, v / 255) - .2126) <
      Math.abs(S.relativeLuminance(best / 255, best / 255, best / 255) - .2126)) best = v; return best; })();
const alternate = (hz, a, b) => t => (square(hz)(t) ? a : b);
const COLOURS = {
  redGrey4: alternate(4, [255, 0, 0], [RED_GREY, RED_GREY, RED_GREY]),
  redGrey10: alternate(10, [255, 0, 0], [RED_GREY, RED_GREY, RED_GREY]),
  redBlack4: alternate(4, [255, 0, 0], [0, 0, 0]),
  redGreen6: (t, x) => (x < W / 2 ? (square(6)(t) ? [255, 0, 0] : [0, 90, 0]) : [0, 0, 0]),
  // R / (R + G + B) 0.73 on linear light: a pink that is not saturated red.
  pinkGrey4: alternate(4, [255, 120, 120], [161, 161, 161]),
  // Both saturated red, but less than 0.2 apart in u'v'.
  redRed4: alternate(4, [255, 0, 0], [255, 30, 30]),
  steadyRed: () => [255, 0, 0],
  // A red / grey flash at 10 Hz after a first frame that is neither: no earlier state may hide it.
  pinkThenRedGrey: t => (t === 0 ? [255, 120, 120] : alternate(10, [255, 0, 0], [RED_GREY, RED_GREY, RED_GREY])(t)),
  orangeThenRedGrey: t => (t < 500 ? [255, 60, 0] : alternate(10, [255, 0, 0], [RED_GREY, RED_GREY, RED_GREY])(t)),
  greenThenRedGrey: t => (t < 500 ? [0, 90, 0] : alternate(10, [RED_GREY, RED_GREY, RED_GREY], [255, 0, 0])(t)),
  // After a turn towards red (green, then orange), a red flash whose states are both less red than the orange:
  // the reddest state is not the one farthest from them in u'v' (#268), so no ratio extreme may stand for it.
  greenOrangeThenMagentaOlive: t => (t < 250 ? [0, 96, 0] : t < 500 ? [224, 96, 0] :
    alternate(10, [224, 0, 112], [96, 112, 64])(t)),
  redFadeIn: t => [Math.min(255, Math.round(t / 3000 * 255)), 0, 0],
};
// Measure a coloured scene unlimited: the most luminance and red transitions in any second.
function measuredColour(name, ms = 3000, fps = 60) {
  const meter = new S.FlashMeter(); let luminance = 0, red = 0;
  for (let i = 0; i * 1000 / fps < ms; i++) {
    const t = i * 1000 / fps;
    meter.push(t, S.cellColour(colourFrame(COLOURS[name], t), W, H));
    luminance = Math.max(luminance, meter.transitions()); red = Math.max(red, meter.redTransitions());
  }
  return {luminance, red};
}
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
  let worst = 0, worstRed = 0, least = 1, clampedAt = null; const trace = [];
  for (let i = 0; i * 1000 / fps < ms; i++) {
    const t = i * 1000 / fps, raw = name in COLOURS ? colourFrame(COLOURS[name], t) : frame(SCENES[name], t);
    meter.push(t, S.cellColour(raw, W, H, S.COLS, S.ROWS, limiter.contrast));
    worst = Math.max(worst, meter.transitions()); worstRed = Math.max(worstRed, meter.redTransitions());
    limiter.observe(t, raw, W, H);
    if (limiter.contrast < 1 && clampedAt === null) clampedAt = t;
    least = Math.min(least, limiter.contrast); trace.push(limiter.contrast);
  }
  return {worst, worstRed, least, clampedAt, final: limiter.state(), cut: limiter.cutSeconds(.2), trace};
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
    def test_initial_mid_grey_cannot_hide_later_flashing_extremes(self):
        out = node_json(r'''
const meter = new S.FlashMeter({cols: 1, rows: 1, regionCols: 1, regionRows: 1});
const linear = byte => { const v = byte / 255; return v <= .04045 ? v / 12.92 : ((v + .055) / 1.055) ** 2.4; };
meter.push(0, [linear(188)]);
for (let t = 50; t <= 1000; t += 50) meter.push(t, [linear((t / 50) % 2 ? 174 : 200)]);
process.stdout.write(JSON.stringify(meter.transitions()));''')
        self.assertGreaterEqual(out, 10)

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


class RedFlashTests(unittest.TestCase):
    """WCAG 2.2's red flash rule on synthetic coloured frames, on the same grid, regions and timing."""

    def test_chromaticity_and_the_saturated_red_test_are_the_wcag_formulas(self):
        out = node_json(r'''
const lin = v => S.relativeLuminance(v / 255, 0, 0) / .2126;  // sRGB byte to linear light
process.stdout.write(JSON.stringify({
  red: S.chromaticity(1, 0, 0), white: S.chromaticity(1, 1, 1), none: S.chromaticity(0, 0, 0),
  ratios: [S.redRatio(1, 0, 0), S.redRatio(0, 0, 0), S.redRatio(1, lin(120), lin(120))],
  pairs: {redGrey: S.redTransition([1, 0, 0], [.2126, .2126, .2126]), redBlack: S.redTransition([1, 0, 0], [0, 0, 0]),
    pinkGrey: S.redTransition([1, lin(120), lin(120)], [.35, .35, .35]), redRed: S.redTransition([1, 0, 0], [1, lin(30), lin(30)]),
    greyGreen: S.redTransition([.2, .2, .2], [0, .3, 0]), same: S.redTransition([1, 0, 0], [1, 0, 0])},
  constants: [S.RED_RATIO, S.RED_DISTANCE, S.COLS, S.ROWS],
  grey: RED_GREY, greyLuminance: S.relativeLuminance(RED_GREY / 255, RED_GREY / 255, RED_GREY / 255),
  colour: (() => { const c = S.cellColour(colourFrame(COLOURS.steadyRed, 0), W, H);
    return [c.luminance[0], c.red[0], c.green[0], c.blue[0], c.luminance.length]; })(),
  luminanceSame: Array.from(S.cellLuminance(frame(SCENES.split, 0), W, H)).join() ===
    Array.from(S.cellColour(frame(SCENES.split, 0), W, H).luminance).join(),
}));''')
        # sRGB red and D65 white in the CIE 1976 UCS diagram.
        self.assertAlmostEqual(out['red'][0], 0.4507, places=3)
        self.assertAlmostEqual(out['red'][1], 0.5229, places=3)
        self.assertAlmostEqual(out['white'][0], 0.1978, places=3)
        self.assertAlmostEqual(out['white'][1], 0.4683, places=3)
        self.assertIsNone(out['none'])
        self.assertEqual(out['ratios'][:2], [1, 0])
        self.assertLess(out['ratios'][2], 0.8)
        self.assertGreater(out['ratios'][2], 0.7)
        self.assertEqual(out['pairs'], {'redGrey': True, 'redBlack': True, 'pinkGrey': False, 'redRed': False,
                                        'greyGreen': False, 'same': False})
        self.assertEqual(out['constants'], [0.8, 0.2, 24, 18])
        # The grey matches red's luminance to well under the luminance rule's tenth.
        self.assertLess(abs(out['greyLuminance'] - 0.2126), 0.01)
        self.assertAlmostEqual(out['colour'][0], 0.2126, places=6)
        self.assertEqual(out['colour'][1:], [1, 0, 0, 24 * 18])
        self.assertTrue(out['luminanceSame'])

    def test_red_flashing_at_constant_luminance_is_counted_and_the_luminance_rule_misses_it(self):
        out = node_json(r'''process.stdout.write(JSON.stringify(Object.fromEntries(
          ['redGrey4', 'redGrey10', 'redBlack4', 'redGreen6'].map(name => [name, measuredColour(name, 4000)]))));''')
        # A 4 Hz red / grey square wave makes 8 red transitions a second (four flashes) ...
        self.assertIn(out['redGrey4']['red'], (8, 9), out)
        self.assertIn(out['redGrey10']['red'], (20, 21), out)
        # ... and no luminance transition at all: the gap the red rule closes.
        self.assertEqual(out['redGrey4']['luminance'], 0, out)
        self.assertEqual(out['redGrey10']['luminance'], 0, out)
        # Red to black is both; red to dark green over half the frame is red flashing too.
        self.assertIn(out['redBlack4']['red'], (8, 9), out)
        self.assertIn(out['redBlack4']['luminance'], (8, 9), out)
        self.assertIn(out['redGreen6']['red'], (12, 13), out)

    def test_an_earlier_colour_never_hides_a_later_red_flash(self):
        # Regression: a first state near red but not saturated (pink) made pink-to-red too small and
        # pink-to-grey not red, so the reference never moved and the red / grey flash was never counted.
        out = node_json(r'''
const names = ['pinkThenRedGrey', 'orangeThenRedGrey', 'greenThenRedGrey', 'greenOrangeThenMagentaOlive'];
process.stdout.write(JSON.stringify({measured: Object.fromEntries(names.map(name => [name, measuredColour(name, 3000)])),
  limited: Object.fromEntries(names.map(name => { const {worstRed, clampedAt, final} = limited(name, {ms: 3000});
    return [name, {worstRed, clampedAt, clamps: final.clamps}]; }))}));''')
        for name, counts in out['measured'].items():
            with self.subTest(scene=name):
                self.assertGreaterEqual(counts['red'], 20, counts)       # 10 Hz: two red transitions a cycle
                self.assertLessEqual(counts['luminance'], 1, counts)     # the lead-in's one change, never a flash
                limited = out['limited'][name]
                self.assertLessEqual(limited['worstRed'], 6, limited)
                self.assertGreaterEqual(limited['clamps'], 1, limited)
                self.assertLess(limited['clampedAt'], 1500, limited)

    def test_unsaturated_close_and_steady_reds_are_not_red_flashes(self):
        out = node_json(r'''process.stdout.write(JSON.stringify(Object.fromEntries(
          ['pinkGrey4', 'redRed4', 'steadyRed', 'redFadeIn'].map(name => [name, measuredColour(name, 4000)]))));''')
        self.assertEqual(out['pinkGrey4'], {'luminance': 0, 'red': 0})
        self.assertEqual(out['redRed4'], {'luminance': 0, 'red': 0})
        self.assertEqual(out['steadyRed'], {'luminance': 0, 'red': 0})
        # A slow fade up from black to red turns once: never a flash.
        self.assertLessEqual(out['redFadeIn']['red'], 1)

    def test_the_limiter_holds_red_flashing_to_three_a_second_and_one_in_calm_mode(self):
        out = node_json(r'''
const names = ['redGrey4', 'redGrey10', 'redGreen6'];
const luminanceOnly = (() => { const limiter = new S.FlashLimiter();
  for (let i = 0; i < 360; i++) { const t = i * 1000 / 60;
    limiter.observeLuminance(t, S.cellLuminance(colourFrame(COLOURS.redGrey10, t), W, H, S.COLS, S.ROWS, limiter.contrast)); }
  return limiter.state(); })();
process.stdout.write(JSON.stringify({luminanceOnly, scenes: Object.fromEntries(names.flatMap(name => [false, true].map(calm => {
  const {worst, worstRed, least, clampedAt, final} = limited(name, {calm});
  return [`${name}:${calm}`, {worst, worstRed, least, clampedAt, final}];
})))}));''')
        # Without the red rule the limiter never acts on a red / grey flash.
        self.assertEqual(out['luminanceOnly']['clamps'], 0)
        self.assertEqual(out['luminanceOnly']['redTransitions'], 0)
        for name in ('redGrey4', 'redGrey10', 'redGreen6'):
            standard, calm = out['scenes'][f'{name}:false'], out['scenes'][f'{name}:true']
            with self.subTest(scene=name):
                self.assertLessEqual(standard['worstRed'], 6, standard)   # three red flashes
                self.assertLessEqual(standard['worst'], 6, standard)
                self.assertLessEqual(calm['worstRed'], 3, calm)           # one in calm mode
                self.assertLessEqual(calm['worst'], 3, calm)
                self.assertEqual(standard['least'], 0, standard)
                self.assertGreaterEqual(standard['final']['clamps'], 1)
                self.assertLess(standard['clampedAt'], 1000, standard)
                self.assertLessEqual(standard['final']['peakRedTransitions'], 6, standard)
                self.assertLessEqual(calm['final']['peakRedTransitions'], 3, calm)
                for key in ('redTransitions', 'redFlashes', 'peakRedTransitions'):
                    self.assertIn(key, standard['final'])

    def test_steady_and_unsaturated_colour_is_never_touched(self):
        out = node_json(r'''process.stdout.write(JSON.stringify(Object.fromEntries(['steadyRed', 'pinkGrey4', 'redRed4', 'redFadeIn']
          .map(name => { const {least, final} = limited(name, {ms: 6000}); return [name, {least, clamps: final.clamps}]; }))));''')
        for name, result in out.items():
            with self.subTest(scene=name):
                self.assertEqual(result, {'least': 1, 'clamps': 0})

    def test_red_cuts_soften_and_the_same_frames_give_the_same_bytes(self):
        near = node_json(r'''
const busy = new S.FlashLimiter();
for (let t = 0; t <= 300; t += 1000 / 60) busy.observe(t, colourFrame(COLOURS.redGrey4, t), W, H);
process.stdout.write(JSON.stringify([busy.state().redTransitions, busy.state().transitions, busy.cutSeconds(.2)]));''')
        self.assertGreaterEqual(near[0], 2)
        self.assertEqual(near[1], 0)
        self.assertEqual(near[2], 1)
        body = r'''process.stdout.write(JSON.stringify(['redGrey10', 'redGreen6', 'pinkGrey4'].map(name => limited(name, {ms: 4000}))));'''
        first, second = run_node(body), run_node(body)
        self.assertEqual(first, second)
        self.assertGreater(len(first), 1000)

    def test_meter_refuses_colour_grids_that_do_not_match(self):
        out = node_json(r'''
const meter = new S.FlashMeter(), n = S.COLS * S.ROWS, errors = [];
try { meter.push(0, {luminance: new Float64Array(n), red: new Float64Array(n), green: new Float64Array(3), blue: new Float64Array(n)}); }
catch (error) { errors.push(error.message); }
process.stdout.write(JSON.stringify(errors));''')
        self.assertEqual(out, ['Frame grid does not match the meter'])


# StageGuard's element path in Node, on a fake page: `count` videos in the quadrants of a 720 x 540 stage, each a
# solid colour given by colourAt(video, k); a fake 2D context composes them, and globalThis.reads counts every
# read of a <video> back into a canvas.
FAKE_PAGE = r'''
// A fake page for StageGuard in Node: four videos in quadrants, solid colours, a canvas that composes them.
function fakePage(S, colourAt, {count = 4} = {}) {
  const W = 72, H = 54;
  class Context {
    constructor(canvas) { this.canvas = canvas; this.fillStyle = '#000'; this.globalAlpha = 1; this.filter = 'none'; }
    save() {} restore() {} beginPath() {} rect() {} clip() {}
    fillRect() { if (this.canvas.pixels) this.canvas.pixels.fill(0); }
    drawImage(source, ...args) {
      const colour = source.tagName === 'VIDEO' ? (globalThis.reads++, source.colour()) : source.colour;
      if (!this.canvas.pixels) { this.canvas.colour = colour; return; }   // a tile: keeps what was read
      const [x, y, w, h] = args.slice(-4);
      for (let py = Math.max(0, Math.round(y)); py < Math.min(H, Math.round(y + h)); py++)
        for (let px = Math.max(0, Math.round(x)); px < Math.min(W, Math.round(x + w)); px++) {
          const at = (py * W + px) * 4; this.canvas.pixels.set([...colour, 255], at);
        }
    }
    getImageData() { return {data: this.canvas.pixels}; }
  }
  let made = 0;
  globalThis.document = {createElement: () => {
    const canvas = {width: 0, height: 0, pixels: made++ === 0 ? new Uint8ClampedArray(W * H * 4) : null, colour: [0, 0, 0]};
    canvas.getContext = () => new Context(canvas); return canvas; }};
  globalThis.getComputedStyle = () => ({opacity: '1', display: 'block', visibility: 'visible', filter: 'none', zIndex: 'auto'});
  globalThis.Node = {DOCUMENT_POSITION_FOLLOWING: 4};
  const rect = (x, y, w, h) => ({left: x, top: y, width: w, height: h});
  const videos = [], boxes = [];
  for (let k = 0; k < count; k++) {
    const r = rect((k % 2) * 360, Math.floor(k / 2) * 270, 360, 270);
    const video = {tagName: 'VIDEO', videoWidth: 64, videoHeight: 48, readyState: 2, paused: false, currentTime: 0,
      currentSrc: 'clip.mp4', getBoundingClientRect: () => r, colour: () => colourAt(video, k), order: k,
      // Document order, as the guard sorts the media it draws (4: the other follows this one).
      compareDocumentPosition: other => (other.order > k ? 4 : 2)};
    videos.push(video);
    boxes.push({getBoundingClientRect: () => r, querySelectorAll: () => [video]});
  }
  const layer = {querySelectorAll: () => boxes};
  const target = {getBoundingClientRect: () => rect(0, 0, 720, 540), style: {setProperty() {}, removeProperty() {}}};
  return {videos, target, guard: options => new S.StageGuard(target, {layers: [layer], videoFrames: false, ...options})};
}
'''


class TraceFramingTests(unittest.TestCase):
    def test_the_trace_crop_follows_the_displayed_object_position_and_fit(self):
        out = node_json(FAKE_PAGE + r'''
const clipSize = [1920, 1080], shownBox = {width: 100, height: 100};
const framing = position => S.coverFraming({objectFit: 'cover', objectPosition: position}, clipSize, shownBox);
process.stdout.write(JSON.stringify({centre: framing('50% 50%'), left: framing('0% 50%'), right: framing('100% 0%'),
  contain: S.coverFraming({objectFit: 'contain', objectPosition: '50% 50%'}, clipSize, shownBox),
  keyword: framing('left top')}));''')
        self.assertAlmostEqual(out['centre']['fw'], 0.5625)
        self.assertEqual((out['centre']['px'], out['left']['px'], out['right']['px'], out['right']['py']), (0.5, 0, 1, 0))
        self.assertIsNone(out['contain'])
        self.assertIsNone(out['keyword'])

    def test_a_zoomed_display_that_falls_below_two_trace_pixels_is_refused(self):
        """A 1/200 source slice maps to a fraction of a 72 px trace pixel; do not trust it."""
        out = node_json(FAKE_PAGE + r'''
const framing = {fw: 1, fh: 1, px: 0.5, py: 0.5};
const trace = {width: 72, height: 40};
const media = {left: -9950, top: -5950, width: 20000, height: 12000};  // zoom 200, centred
const box = {left: 0, top: 0, width: 100, height: 100};
const ordinary = {left: 0, top: 0, width: 100, height: 100};
process.stdout.write(JSON.stringify({
  zoomed: S.traceResolvesDisplay(framing, trace, media, box),
  full: S.traceResolvesDisplay(framing, trace, ordinary, box),
}));''')
        self.assertFalse(out['zoomed'], out)
        self.assertTrue(out['full'], out)


class StageGuardElementPathTests(unittest.TestCase):
    """The element path (no VideoFrame) measured deterministically: frames at exactly 60 Hz."""

    def test_default_element_path_samples_every_rendering_update(self):
        # The Studio does not pass intervalMs. Sampling its element fallback every 30 ms aliases a 60 fps
        # black/white source to one phase, so a 30 Hz flash is never seen or limited.
        out = node_json(FAKE_PAGE + r'''
globalThis.reads = 0;
const page = fakePage(S, video => video.colourNow, {count: 1});
const [video] = page.videos, guard = page.guard({});
for (let frame = 0; frame < 180; frame++) {
  video.colourNow = frame % 2 ? [255, 255, 255] : [0, 0, 0];
  video.currentTime = frame / 60;
  guard.tick(frame * 1000 / 60);
}
process.stdout.write(JSON.stringify(guard.state()));''')
        self.assertEqual(out['samples'], 180, out)
        self.assertGreaterEqual(out['clamps'], 1, out)

    def test_zero_size_stage_keeps_webkit_cuts_soft_until_visible(self):
        out = node_json(FAKE_PAGE + r'''
const webkitPage = fakePage(S, () => [0, 0, 0]);
let webkitRect = {left: 0, top: 0, width: 0, height: 0};
webkitPage.target.getBoundingClientRect = () => webkitRect;
const webkitGuard = webkitPage.guard({liveReads: false});
webkitGuard.draw(0);
const hiddenWebkit = {fullyMeasured: webkitGuard.fullyMeasured,
  cut: webkitGuard.cutSeconds(.2), unread: webkitGuard.untracedShown};

const livePage = fakePage(S, () => [0, 0, 0]);
livePage.target.getBoundingClientRect = () => ({left: 0, top: 0, width: 0, height: 0});
const liveGuard = livePage.guard({liveReads: true});
liveGuard.draw(0);
const hiddenLive = {fullyMeasured: liveGuard.fullyMeasured, unread: liveGuard.untracedShown};

// Once layout has a size, only videos that can actually paint are counted.
webkitPage.videos[0].videoWidth = 0;
webkitRect = {left: 0, top: 0, width: 720, height: 540};
webkitGuard.draw(1);
const visibleWebkit = {fullyMeasured: webkitGuard.fullyMeasured, unread: webkitGuard.untracedShown};
process.stdout.write(JSON.stringify({hiddenWebkit, hiddenLive, visibleWebkit}));''')
        self.assertEqual(out['hiddenWebkit'], {'fullyMeasured': False, 'cut': 1, 'unread': 4})
        self.assertEqual(out['hiddenLive'], {'fullyMeasured': True, 'unread': 0})
        self.assertEqual(out['visibleWebkit'], {'fullyMeasured': False, 'unread': 3})

    def test_four_videos_flashing_in_step_at_15_hz_are_limited(self):
        # #280: two reads a sample of four videos read each one every fourth frame, a 15 Hz flash's own period,
        # so every read of a video saw the same phase: no transition, no clamp, while the screen flashed.
        out = node_json(FAKE_PAGE + r'''
function run(options) {
  globalThis.reads = 0;
  // Every video flashes black and white in step, a half period (1/30 s) at a time; times sit off the edges.
  const page = fakePage(S, video => (Math.floor(video.currentTime * 30) % 2 ? [255, 255, 255] : [0, 0, 0]));
  const guard = page.guard(options);
  let most = 0;
  for (let frame = 0; frame < 180; frame++) {
    const now = frame * 1000 / 60;
    for (const video of page.videos) video.currentTime = now / 1000 + .005;
    const before = reads; guard.sample(now); most = Math.max(most, reads - before);
  }
  const {clamps, peakTransitions, samples, videoSource} = guard.state();
  return {clamps, peakTransitions, samples, videoSource, most, budget: Number.isFinite(guard.videoBudget) ? guard.videoBudget : null};
}
// Sampled every 30 ms (every other frame), as the element path was when two reads a sample aliased.
process.stdout.write(JSON.stringify({standard: run({intervalMs: 30}), budgeted: run({intervalMs: 30, videoBudget: 2})}));''')
        standard, budgeted = out['standard'], out['budgeted']
        self.assertEqual((standard['videoSource'], standard['samples'], standard['budget']), ('elements', 90, None))
        self.assertEqual(standard['most'], 4, 'every moving video is read once a sample')
        self.assertGreaterEqual(standard['clamps'], 1, standard)
        self.assertLessEqual(standard['peakTransitions'], 6, standard)
        # The aliasing itself, so this test can fail: a budget of two reads sees a still picture.
        self.assertEqual((budgeted['most'], budgeted['clamps']), (2, 0), budgeted)
        self.assertLessEqual(budgeted['peakTransitions'], 1, budgeted)

    def test_a_paused_video_given_a_new_source_is_read_again(self):
        # A held span may swap a paused video's source for another of the same size at the same time: the
        # picture read for the old source must not stand for the new one.
        out = node_json(FAKE_PAGE + r'''
globalThis.reads = 0;
const page = fakePage(S, video => (video.currentSrc === 'b.mp4' ? [255, 255, 255] : [0, 0, 0]), {count: 1});
const [video] = page.videos, guard = page.guard({});
Object.assign(video, {paused: true, currentTime: 0, currentSrc: 'a.mp4'});
guard.sample(0); const first = reads;
guard.sample(100); const still = reads;
video.currentSrc = 'b.mp4';
guard.sample(200);
process.stdout.write(JSON.stringify({first, still, after: reads, pixel: Array.from(guard.canvas.pixels.slice(0, 3))}));''')
        self.assertEqual((out['first'], out['still']), (1, 1), 'a paused video whose time has not moved is read once')
        self.assertEqual(out['after'], 2, out)
        self.assertEqual(out['pixel'], [255, 255, 255], 'the new source is what is measured')

    def test_webkit_disables_live_video_reads_and_softens_cuts(self):
        out = node_json(FAKE_PAGE + r'''
let rvfcCalls = 0, videoFrameCalls = 0;
globalThis.requestAnimationFrame = () => 1;
globalThis.cancelAnimationFrame = () => {};
globalThis.HTMLVideoElement = {
  prototype: {
    requestVideoFrameCallback: () => { rvfcCalls++; return 1; },
    cancelVideoFrameCallback: () => {},
  },
};
globalThis.VideoFrame = function () { videoFrameCalls++; return {close() {}}; };
const setVendor = vendor => Object.defineProperty(globalThis, 'navigator',
  {value: {vendor}, configurable: true, writable: true});

// 1. Apple WebKit with flashing <video> elements: no live reads, cuts softened.
globalThis.reads = 0;
setVendor('Apple Computer, Inc.');
const videoPage = fakePage(S, video => video.colourNow);
const target = {getBoundingClientRect: () => ({left: 0, top: 0, width: 720, height: 540}),
  style: {setProperty() {}, removeProperty() {}}};
const videoBoxes = videoPage.videos.map(v => ({getBoundingClientRect: v.getBoundingClientRect, querySelectorAll: () => [v]}));
const videoLayer = {querySelectorAll: () => videoBoxes};
const webkitGuard = new S.StageGuard(target, {layers: [videoLayer]});
const beforeSample = {fullyMeasured: webkitGuard.state().fullyMeasured, cut: webkitGuard.cutSeconds(.2)};
webkitGuard.start();
for (let frame = 0; frame < 30; frame++) {
  for (const v of videoPage.videos) {
    v.colourNow = frame % 2 ? [255, 255, 255] : [0, 0, 0];
    v.currentTime = frame / 60;
  }
  webkitGuard.tick(frame * 1000 / 60);
}
const videoState = webkitGuard.state();
const standardCut = webkitGuard.cutSeconds(.2);
webkitGuard.setCalm(true);
const calmCut = webkitGuard.cutSeconds(.2);
webkitGuard.stop();

// 2. Apple WebKit with a flashing <canvas> and no <video>: canvas is still measured and clamped.
fakePage(S, () => [0, 0, 0], {count: 0});
let canvasColour = [0, 0, 0];
const rect = {left: 0, top: 0, width: 720, height: 540};
const canvasMedia = {tagName: 'CANVAS', width: 64, height: 48, getBoundingClientRect: () => rect,
  get colour() { return canvasColour; }, compareDocumentPosition: () => 2};
const canvasLayer = {querySelectorAll: () => [{getBoundingClientRect: () => rect, querySelectorAll: () => [canvasMedia]}]};
const canvasGuard = new S.StageGuard(target, {layers: [canvasLayer]});
canvasGuard.start();
for (let frame = 0; frame < 120; frame++) {
  canvasColour = Math.floor(frame / 3) % 2 ? [255, 255, 255] : [0, 0, 0];
  canvasGuard.tick(frame * 1000 / 60);
}
const canvasState = canvasGuard.state();
canvasGuard.stop();

// 3. Non-WebKit defaults liveReads to true; explicit {liveReads: true} overrides WebKit default.
const overrideGuard = new S.StageGuard(target, {layers: [videoLayer], liveReads: true});
setVendor('Google Inc.');
const chromeGuard = new S.StageGuard(target, {layers: [videoLayer]});

process.stdout.write(JSON.stringify({
  reads: globalThis.reads, rvfcCalls, videoFrameCalls,
  videoState, standardCut, calmCut, beforeSample,
  canvasState,
  overrideLiveReads: overrideGuard.liveReads,
  chromeLiveReads: chromeGuard.liveReads,
  chromeFullyMeasured: chromeGuard.state().fullyMeasured,
}));''')
        self.assertEqual((out['reads'], out['rvfcCalls'], out['videoFrameCalls']), (0, 0, 0), out)
        self.assertFalse(out['videoState']['liveReads'], out)
        self.assertTrue(out['videoState']['measurable'], out)
        self.assertFalse(out['videoState']['fullyMeasured'], out)
        self.assertEqual((out['standardCut'], out['calmCut']), (1, 2), out)
        # Before the first sample an unread video is assumed on show: cuts are already softened.
        self.assertFalse(out['beforeSample']['fullyMeasured'], out)
        self.assertEqual(out['beforeSample']['cut'], 1, out)
        self.assertFalse(out['canvasState']['liveReads'], out)
        self.assertTrue(out['canvasState']['fullyMeasured'], out)
        self.assertGreaterEqual(out['canvasState']['clamps'], 1, out)
        self.assertLess(out['canvasState']['contrast'], 1, out)
        self.assertTrue(out['overrideLiveReads'], out)
        self.assertTrue(out['chromeLiveReads'], out)
        self.assertTrue(out['chromeFullyMeasured'], out)

    def test_incoming_untraced_webkit_clip_keeps_the_cut_floor(self):
        """A drain cut asks before the incoming clip is visible; without a loaded trace, soften it."""
        out = node_json(FAKE_PAGE + r'''
Object.defineProperty(globalThis, 'navigator', {value: {vendor: 'Apple Computer, Inc.'}, configurable: true});
const page = fakePage(S, () => [0, 0, 0], {count: 0});
const guard = page.guard({liveReads: false});
// No videos on show: fully measured, so a bare .2 s request would stand — unless the incoming is untraced.
const emptyStage = {fullyMeasured: guard.fullyMeasured, bare: guard.cutSeconds(.2),
  incomingUntraced: guard.cutSeconds(.2, {incomingTraced: false}),
  incomingTraced: guard.cutSeconds(.2, {incomingTraced: true})};
guard.setCalm(true);
const calmIncoming = {incomingUntraced: guard.cutSeconds(.2, {incomingTraced: false})};
process.stdout.write(JSON.stringify({emptyStage, calmIncoming}));''')
        self.assertTrue(out['emptyStage']['fullyMeasured'], out)
        self.assertEqual(out['emptyStage']['bare'], .2, out)
        self.assertEqual(out['emptyStage']['incomingUntraced'], 1, out)
        self.assertEqual(out['emptyStage']['incomingTraced'], .2, out)
        self.assertEqual(out['calmIncoming']['incomingUntraced'], 2, out)

    def test_contain_fit_is_not_treated_as_a_measurable_incoming_trace(self):
        """Studio only marks incomingTraced for cover fit; contain must keep the WebKit floor."""
        out = node_json(FAKE_PAGE + r'''
Object.defineProperty(globalThis, 'navigator', {value: {vendor: 'Apple Computer, Inc.'}, configurable: true});
const page = fakePage(S, () => [0, 0, 0], {count: 0});
const guard = page.guard({liveReads: false});
const cover = guard.cutSeconds(.2, {incomingTraced: true});
const contain = guard.cutSeconds(.2, {incomingTraced: false});
process.stdout.write(JSON.stringify({cover, contain, fullyMeasured: guard.fullyMeasured}));''')
        self.assertTrue(out['fullyMeasured'], out)
        self.assertEqual(out['cover'], .2, out)
        self.assertEqual(out['contain'], 1, out)

    def test_incoming_trace_requires_a_resolvable_cover_crop(self):
        """A loaded cover-fit trace still fails closed when the crop is under two trace pixels."""
        out = node_json(FAKE_PAGE + r'''
const trace = {width: 72, height: 54, fps: 30, frames: 1, pixels: new Uint8Array(72 * 54 * 3)};
const style = () => ({objectFit: 'cover', objectPosition: '50% 50%'});
const full = {
  videoWidth: 640, videoHeight: 360,
  getBoundingClientRect: () => ({left: 0, top: 0, width: 320, height: 180, right: 320, bottom: 180}),
  ownerDocument: {defaultView: {getComputedStyle: style}}
};
// Zoom 200 on a 100×100 panel: only 1/200 of the media box is visible (under two trace pixels).
const zoomed = {
  videoWidth: 640, videoHeight: 360,
  getBoundingClientRect: () => ({left: -9950, top: -5950, width: 20000, height: 12000,
    right: 10050, bottom: 6050}),
  ownerDocument: {defaultView: {getComputedStyle: style}}
};
const panel = {left: 0, top: 0, width: 320, height: 180, right: 320, bottom: 180};
const zoomClip = {left: 0, top: 0, width: 100, height: 100, right: 100, bottom: 100};
const ok = S.incomingTraceMeasurable({incomingFit: 'cover', incomingMedia: full}, trace, panel);
const cropped = S.incomingTraceMeasurable({incomingFit: 'cover', incomingMedia: zoomed}, trace, zoomClip);
const contain = S.incomingTraceMeasurable({incomingFit: 'contain', incomingMedia: full}, trace, panel);
const missing = S.incomingTraceMeasurable({incomingFit: 'cover', incomingSha256: 'x'}, trace, panel);
process.stdout.write(JSON.stringify({ok, cropped, contain, missing}));''')
        self.assertTrue(out['ok'], out)
        self.assertFalse(out['cropped'], out)
        self.assertFalse(out['contain'], out)
        self.assertFalse(out['missing'], out)

    def test_unready_video_without_dimensions_keeps_cuts_soft(self):
        """readyState < 2 often reports 0×0; still count it unmeasured before rejecting size."""
        out = node_json(FAKE_PAGE + r'''
Object.defineProperty(globalThis, 'navigator', {value: {vendor: 'Apple Computer, Inc.'}, configurable: true});
const page = fakePage(S, () => [0, 0, 0], {count: 1});
page.videos[0].readyState = 0;
page.videos[0].videoWidth = 0;
page.videos[0].videoHeight = 0;
const guard = page.guard({liveReads: false});
guard.draw(0);
process.stdout.write(JSON.stringify({fullyMeasured: guard.fullyMeasured, untraced: guard.untracedShown,
  cut: guard.cutSeconds(.2)}));''')
        self.assertFalse(out['fullyMeasured'], out)
        self.assertGreaterEqual(out['untraced'], 1, out)
        self.assertEqual(out['cut'], 1, out)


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

    def test_welcome_buttons_stay_under_the_press_that_puts_the_warning_away(self):
        # Codex review of #217: on a short phone screen, putting the warning away shows the welcome card's key
        # list again. That must wait for the release, or the button moves out from under the finger.
        for button in ('#welcome-own', '#welcome-play'):
            with self.subTest(button=button):
                page = self.open(width=360, height=740)
                self.assertTrue(page.is_visible('#safety') and page.is_visible(button))
                before = page.locator(button).bounding_box()
                x, y = before['x'] + before['width'] / 2, before['y'] + before['height'] / 2
                page.evaluate("""b => { window.pressed = 0;
                  document.querySelector(b).addEventListener('click', () => { window.pressed++; }); }""", button)
                page.mouse.move(x, y)
                page.mouse.down()
                self.assertEqual(page.locator(button).bounding_box(), before)
                page.mouse.up()
                # The button's own click came, and with it the welcome card went.
                page.wait_for_function('() => window.pressed === 1 && !SimvltaneaStudio.snapshot().welcome')
                page.wait_for_function("() => document.querySelector('#safety').hidden")

    def test_only_the_pressing_pointers_release_puts_the_warning_away(self):
        # CodeRabbit review of 2b52d7b on #310: finger B lifting while finger A still presses a welcome button
        # must not hide the warning (which would move the button out from under A).
        page = self.open(width=360, height=740)
        self.assertTrue(page.is_visible('#safety') and page.is_visible('#welcome-play'))
        before = page.locator('#welcome-play').bounding_box()
        page.evaluate("""() => {
          const button = document.querySelector('#welcome-play');
          const fire = (type, id) => button.dispatchEvent(new PointerEvent(type, {pointerId: id, bubbles: true,
            isPrimary: id === 1, pointerType: 'touch'}));
          window.__fire = fire;
          // Finger 2 presses and lifts while finger 1 holds; a release of a pointer never pressed is ignored.
          fire('pointerdown', 1); fire('pointerdown', 2); fire('pointerup', 2); fire('pointercancel', 3);
        }""")
        page.wait_for_timeout(100)
        self.assertFalse(page.evaluate("() => document.querySelector('#safety').hidden"))
        self.assertEqual(page.locator('#welcome-play').bounding_box(), before)
        page.evaluate("() => window.__fire('pointerup', 1)")
        page.wait_for_function("() => document.querySelector('#safety').hidden")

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

    def test_many_flashing_videos_are_measured_with_a_bounded_number_of_reads(self):
        """Reading a video back is the costly step (macOS WebKit playback stalled when every video was read every sample)."""
        page = self.open()
        result = page.evaluate('''async () => {
          // Four live-stream videos filling one guarded frame, each fed by a canvas flashing black and white at 10 Hz.
          const host = document.createElement('div'), layer = document.createElement('div'), canvases = [], videos = [];
          Object.assign(host.style, {position: 'fixed', inset: '0', zIndex: '-1'});
          for (let index = 0; index < 4; index++) {
            const box = document.createElement('div'), canvas = document.createElement('canvas'), video = document.createElement('video');
            box.className = 'loop'; Object.assign(box.style, {position: 'absolute', inset: '0'});
            canvas.width = 64; canvas.height = 48;
            video.muted = true; video.playsInline = true; video.srcObject = canvas.captureStream(30);
            Object.assign(video.style, {width: '100%', height: '100%'});
            box.append(video); layer.append(box); canvases.push(canvas); videos.push(video);
          }
          host.append(layer); document.body.append(host);
          const began = performance.now();
          let flashing = true;
          (function paint(now) {
            if (!flashing) return;
            for (const canvas of canvases) {
              const context = canvas.getContext('2d');
              context.fillStyle = Math.floor((now - began) / 50) % 2 ? '#fff' : '#000'; context.fillRect(0, 0, 64, 48);
            }
            requestAnimationFrame(paint);
          })(began);
          for (const video of videos) await video.play();
          await new Promise(resolve => { const wait = () => videos.every(video => video.readyState >= 2) ? resolve() : setTimeout(wait, 20); wait(); });
          const draw = CanvasRenderingContext2D.prototype.drawImage; let reads = 0;
          CanvasRenderingContext2D.prototype.drawImage = function (source, ...rest) {
            if (source instanceof HTMLVideoElement) reads++;
            return draw.call(this, source, ...rest);
          };
          const guard = new SimvltaneaSafety.StageGuard(host, {layers: [layer]});
          let greyedAt = null;
          const watch = setInterval(() => { if (greyedAt === null && host.style.filter === 'contrast(0)') greyedAt = performance.now() - began; }, 10);
          guard.start();
          await new Promise(resolve => setTimeout(resolve, 2500));
          flashing = false; guard.stop(); clearInterval(watch);
          CanvasRenderingContext2D.prototype.drawImage = draw;
          const state = guard.state(); host.remove();
          return {greyedAt, began, reads, state, budget: Number.isFinite(guard.videoBudget) ? guard.videoBudget : null};
        }''')
        self.assertTrue(result['state']['measurable'], result)
        self.assertGreater(result['state']['samples'], 20, result)
        self.assertIsNone(result['budget'], 'no budget of reads: every moving video is measured every sample (#280)')
        # Never more than one read per video per sample.
        self.assertLessEqual(result['reads'], 4 * result['state']['samples'], result)
        self.assertGreaterEqual(result['state']['clamps'], 1, result)
        self.assertLessEqual(result['state']['peakTransitions'], 6, result)

    FLASHING_VIDEOS = r"""
          // Four live-stream videos filling one guarded frame, each fed by a canvas flashing black and white (10 Hz
          // unless OPTIONS.hz says otherwise), all in step.
          const HALF_PERIOD_MS = 500 / (OPTIONS.hz || 10);
          const host = document.createElement('div'), layer = document.createElement('div'), canvases = [], videos = [];
          Object.assign(host.style, {position: 'fixed', inset: '0', zIndex: '-1'});
          for (let index = 0; index < 4; index++) {
            const box = document.createElement('div'), canvas = document.createElement('canvas'), video = document.createElement('video');
            box.className = 'loop'; Object.assign(box.style, {position: 'absolute', inset: '0'});
            canvas.width = 64; canvas.height = 48;
            video.muted = true; video.playsInline = true; video.srcObject = canvas.captureStream(OPTIONS.hz ? 60 : 30);
            Object.assign(video.style, {width: '100%', height: '100%'});
            box.append(video); layer.append(box); canvases.push(canvas); videos.push(video);
          }
          host.append(layer); document.body.append(host);
          const began = performance.now();
          let flashing = true;
          (function paint(now) {
            if (!flashing) return;
            for (const canvas of canvases) {
              const context = canvas.getContext('2d');
              context.fillStyle = Math.floor((now - began) / HALF_PERIOD_MS) % 2 ? '#fff' : '#000'; context.fillRect(0, 0, 64, 48);
            }
            requestAnimationFrame(paint);
          })(began);
          for (const video of videos) await video.play();
          await new Promise(resolve => { const wait = () => videos.every(video => video.readyState >= 2) ? resolve() : setTimeout(wait, 20); wait(); });
          const draw = CanvasRenderingContext2D.prototype.drawImage, close = VideoFrame.prototype.close;
          let reads = 0, frameDraws = 0, closes = 0;
          CanvasRenderingContext2D.prototype.drawImage = function (source, ...rest) {
            if (source instanceof HTMLVideoElement) reads++;
            if (source instanceof VideoFrame) frameDraws++;
            return draw.call(this, source, ...rest);
          };
          VideoFrame.prototype.close = function () { closes++; return close.call(this); };
          const {hz, ...guardOptions} = OPTIONS;
          const guard = new SimvltaneaSafety.StageGuard(host, {layers: [layer], ...guardOptions});
          // Video reads made by each sample of the guard (and only by it).
          const perSample = [], sample = guard.sample.bind(guard);
          guard.sample = (...args) => { const before = reads; sample(...args); perSample.push(reads - before); };
          let greyedAt = null;
          const watch = setInterval(() => { if (greyedAt === null && host.style.filter === 'contrast(0)') greyedAt = performance.now() - began; }, 10);
          guard.start();
          await new Promise(resolve => setTimeout(resolve, 2500));
          flashing = false;
          const held = guard.frames.size;
          guard.stop(); clearInterval(watch);
          CanvasRenderingContext2D.prototype.drawImage = draw; VideoFrame.prototype.close = close;
          const state = guard.state(); host.remove();
          return {greyedAt, reads, frameDraws, closes, held, left: guard.frames.size, taken: guard.framesTaken, state,
            budget: Number.isFinite(guard.videoBudget) ? guard.videoBudget : null, mostReads: Math.max(0, ...perSample)};
    """

    def flashing_videos(self, options):
        page = self.open()
        return page.evaluate('async () => { const OPTIONS = %s; %s }' % (json.dumps(options), self.FLASHING_VIDEOS))

    def test_videos_are_measured_from_presented_frames_and_never_read_back(self):
        """Where VideoFrame and requestVideoFrameCallback exist, no <video> element is drawn into a canvas."""
        result = self.flashing_videos({})
        state = result['state']
        self.assertEqual(state['videoSource'], 'frames', result)
        self.assertTrue(state['measurable'], result)
        self.assertGreater(state['samples'], 20, result)
        self.assertEqual(result['reads'], 0, result)
        self.assertGreater(result['frameDraws'], 0, result)
        self.assertEqual(result['held'], 4, result)       # one frame held per video on show
        # A frame is taken at most once a sample per video (4 videos), never on every presentation.
        self.assertLessEqual(result['taken'], 4 * (state['samples'] + 1), result)
        # Every frame taken is closed once replaced or once the guard stops.
        self.assertEqual(result['closes'], result['taken'], result)
        self.assertEqual(result['left'], 0, result)
        self.assertIsNotNone(result['greyedAt'], result)
        self.assertGreaterEqual(state['clamps'], 1, result)
        self.assertLessEqual(state['peakTransitions'], 6, result)

    def test_videos_presenting_in_one_update_are_measured_together(self):
        """A crossfade of two complementary flashing decks is a steady grey: no phantom flash between their frames."""
        page = self.open()
        result = page.evaluate(r"""async () => {
          // Two stacked decks: the lower one opaque, the upper at half opacity. Each update the lower turns white
          // while the upper turns black, and back, so the composed picture is the same grey every time.
          const host = document.createElement('div'), layer = document.createElement('div'), videos = [];
          Object.assign(host.style, {position: 'fixed', inset: '0', zIndex: '-1'});
          for (const opacity of ['1', '.5']) {
            const box = document.createElement('div'), canvas = document.createElement('canvas'), video = document.createElement('video');
            box.className = 'loop'; Object.assign(box.style, {position: 'absolute', inset: '0', opacity});
            canvas.width = 64; canvas.height = 48; canvas.getContext('2d').fillRect(0, 0, 64, 48);
            video.muted = true; video.playsInline = true; video.srcObject = canvas.captureStream(30);
            Object.assign(video.style, {width: '100%', height: '100%'});
            box.append(video); layer.append(box); videos.push(video);
          }
          host.append(layer); document.body.append(host);
          for (const video of videos) await video.play();
          await new Promise(resolve => { const wait = () => videos.every(video => video.readyState >= 2) ? resolve() : setTimeout(wait, 20); wait(); });
          // Presentation is driven by hand: each video's frame callbacks wait in a queue until an update runs them.
          const queue = [];
          for (const video of videos) {
            video.requestVideoFrameCallback = callback => { queue.push(callback); return queue.length; };
            video.cancelVideoFrameCallback = () => {};
          }
          const solid = grey => { const canvas = new OffscreenCanvas(64, 48), context = canvas.getContext('2d');
            context.fillStyle = grey; context.fillRect(0, 0, 64, 48); return canvas; };
          const white = solid('#fff'), black = solid('#000');
          let phase = 0;
          const guard = new SimvltaneaSafety.StageGuard(host, {layers: [layer]});
          guard.take = (media, record, now) => {
            const lowerWhite = phase % 2 === 0, lower = media === videos[0];
            record.frame?.close();
            record.frame = new VideoFrame(lower === lowerWhite ? white : black, {timestamp: phase});
            record.time = media.currentTime; record.at = now; guard.framesTaken++;
            return true;
          };
          guard.running = true;
          guard.tick(0);                                     // takes both first frames and starts watching
          for (let update = 1; update <= 60; update++) {
            phase = update;
            const now = update * 1000 / 60;
            for (const callback of queue.splice(0)) callback(now);   // both videos present in this update
            guard.tick(now);                                 // then the animation frame measures
          }
          guard.stop();
          const state = guard.state(); host.remove();
          return {state, filter: host.style.filter, taken: guard.framesTaken};
        }""")
        state = result['state']
        self.assertEqual(state['videoSource'], 'frames', result)
        self.assertEqual(state['samples'], 61, result)      # once per update, not once per video
        self.assertEqual(result['taken'], 2 * 61, result)
        self.assertEqual(state['peakTransitions'], 0, result)
        self.assertEqual(state['clamps'], 0, result)
        self.assertEqual(result['filter'], '', result)

    def test_overlapping_decks_are_composed_in_their_css_paint_order(self):
        """A crossfade whose incoming deck comes first in the DOM but sits above by z-index is measured as shown."""
        page = self.open()
        result = page.evaluate(r"""() => {
          const host = document.createElement('div'), layer = document.createElement('div');
          Object.assign(host.style, {position: 'fixed', inset: '0', zIndex: '-1'});
          // As replacePrepared() leaves a reused first deck: incoming 80% white above, outgoing opaque black below.
          const deck = (fill, opacity, zIndex) => {
            const box = document.createElement('div'), canvas = document.createElement('canvas');
            box.className = 'loop'; Object.assign(box.style, {position: 'absolute', inset: '0', opacity, zIndex});
            canvas.width = 64; canvas.height = 48;
            const paint = canvas.getContext('2d'); paint.fillStyle = fill; paint.fillRect(0, 0, 64, 48);
            Object.assign(canvas.style, {width: '100%', height: '100%'});
            box.append(canvas); layer.append(box);
          };
          deck('#fff', '.8', '2');
          deck('#000', '1', '1');
          host.append(layer); document.body.append(host);
          const guard = new SimvltaneaSafety.StageGuard(host, {layers: [layer]});
          const measure = () => {
            guard.draw(0);
            const {data} = guard.context.getImageData(0, 0, guard.canvas.width, guard.canvas.height);
            let sum = 0; for (let at = 0; at < data.length; at += 4) sum += data[at];
            return sum / (data.length / 4);
          };
          const above = measure();
          // Lowering the incoming deck under the opaque black one makes the picture black.
          layer.children[0].style.zIndex = '0';
          const below = measure();
          host.remove();
          return {above, below};
        }""")
        self.assertAlmostEqual(result['above'], 204, delta=2, msg=result)
        self.assertAlmostEqual(result['below'], 0, delta=2, msg=result)

    def test_presented_frame_forces_sample_before_interval_expires(self):
        """A frame callback cannot be aliased away by a positive sampling interval."""
        page = self.open()
        result = page.evaluate(r"""() => {
          const host = document.createElement('div');
          const guard = new SimvltaneaSafety.StageGuard(host, {intervalMs: 30});
          const media = document.createElement('video');
          let callback;
          media.requestVideoFrameCallback = next => { callback = next; return 1; };
          media.cancelVideoFrameCallback = () => {};
          const record = {frame: null, time: NaN, at: -Infinity, handle: null, presented: false};
          guard.frames.set(media, record); guard.running = true;
          const samples = [];
          guard.sample = (now, force) => samples.push({now, force});
          guard.watch(media, record);
          guard.tick(0);
          callback(1);
          guard.tick(1);
          guard.stop();
          return samples;
        }""")
        self.assertEqual(result, [{'now': 0, 'force': False}, {'now': 1, 'force': True}])

    def test_duplicate_presented_frame_callback_does_not_force_another_sample(self):
        """WebKit callback churn must not pin the same decoder picture a second time."""
        page = self.open()
        result = page.evaluate(r"""() => {
          const host = document.createElement('div');
          const guard = new SimvltaneaSafety.StageGuard(host, {intervalMs: 30});
          const media = document.createElement('video');
          const callbacks = [];
          media.requestVideoFrameCallback = next => { callbacks.push(next); return callbacks.length; };
          media.cancelVideoFrameCallback = () => {};
          const record = {frame: null, time: NaN, at: -Infinity, handle: null, presented: false,
            presentedFrames: null, presentationSource: null};
          guard.frames.set(media, record); guard.running = true;
          const samples = [];
          guard.sample = (now, force) => samples.push({now, force});
          guard.watch(media, record);
          callbacks.shift()(1, {presentedFrames: 7});
          guard.tick(1);
          callbacks.shift()(2, {presentedFrames: 7});
          guard.tick(2);
          callbacks.shift()(3, {presentedFrames: 8});
          guard.tick(3);
          guard.stop();
          return samples;
        }""")
        self.assertEqual(result, [{'now': 1, 'force': True}, {'now': 2, 'force': False},
                                  {'now': 3, 'force': True}])

    def test_without_video_frames_each_sample_reads_each_video_at_most_once(self):
        result = self.flashing_videos({'videoFrames': False})
        state = result['state']
        self.assertEqual(state['videoSource'], 'elements', result)
        self.assertEqual(result['taken'], 0, result)
        self.assertGreater(state['samples'], 20, result)
        self.assertGreater(result['reads'], 0, result)
        self.assertIsNone(result['budget'], result)
        # Every sample on its own reads each of the four videos at most once.
        self.assertLessEqual(result['mostReads'], 4, result)
        self.assertGreaterEqual(state['clamps'], 1, result)
        self.assertLessEqual(state['peakTransitions'], 6, result)

    def test_without_video_frames_a_flash_at_the_videos_own_read_rate_is_still_limited(self):
        """#280: with four videos and two reads a sample, each video was read every fourth frame at 60 Hz, so
        four videos flashing in step at 15 Hz were seen in the same phase every time and never limited."""
        result = self.flashing_videos({'videoFrames': False, 'hz': 15})
        state = result['state']
        self.assertEqual(state['videoSource'], 'elements', result)
        self.assertGreater(state['samples'], 20, result)
        self.assertLessEqual(result['mostReads'], 4, result)
        self.assertIsNotNone(result['greyedAt'], result)
        self.assertGreaterEqual(state['clamps'], 1, result)
        self.assertLessEqual(state['peakTransitions'], 6, result)

    def test_a_browser_that_refuses_video_frames_falls_back_to_reading_elements(self):
        page = self.open()
        page.evaluate("""() => { const Native = VideoFrame;
          window.VideoFrame = class extends Native {
            constructor(source, ...rest) { if (source instanceof HTMLVideoElement) throw new DOMException('refused', 'NotSupportedError');
              super(source, ...rest); } }; }""")
        result = page.evaluate('async () => { const OPTIONS = {}; %s }' % self.FLASHING_VIDEOS)
        state = result['state']
        self.assertEqual(state['videoSource'], 'elements', result)
        self.assertTrue(state['measurable'], result)
        self.assertEqual(result['taken'], 0, result)
        self.assertGreater(result['reads'], 0, result)
        self.assertLessEqual(result['mostReads'], 4, result)
        self.assertGreaterEqual(state['clamps'], 1, result)
        self.assertLessEqual(state['peakTransitions'], 6, result)

    def test_a_browser_that_refuses_video_frames_later_falls_back_to_budgeted_reads(self):
        """A refusal after frames were taken must not leave the guard measuring the last frame it held."""
        page = self.open()
        page.evaluate("""() => { const Native = VideoFrame; let made = 0;
          window.VideoFrame = class extends Native {
            constructor(source, ...rest) {
              // Only the fixture's own videos (fed by a stream) count: the Studio page's guard takes frames too.
              if (source instanceof HTMLVideoElement && source.srcObject && ++made > 12)
                throw new DOMException('refused', 'NotSupportedError');
              super(source, ...rest); } }; }""")
        result = page.evaluate('async () => { const OPTIONS = {}; %s }' % self.FLASHING_VIDEOS)
        state = result['state']
        self.assertEqual(result['taken'], 12, result)
        self.assertEqual(state['videoSource'], 'elements', result)
        self.assertTrue(state['measurable'], result)
        self.assertGreater(result['reads'], 0, result)
        self.assertEqual(result['closes'], result['taken'], result)
        self.assertGreaterEqual(state['clamps'], 1, result)
        self.assertLessEqual(state['peakTransitions'], 6, result)

    def test_each_sample_measures_the_frame_shown_then_not_one_phase_of_a_fast_video(self):
        """A 50 fps video alternating every frame, sampled every 30 ms on a 100 Hz display: every sample
        holds the frame the video shows at that moment, so both phases reach the meter."""
        page = self.open()
        result = page.evaluate(r"""() => {
          const Native = window.VideoFrame, nativeWatch = HTMLVideoElement.prototype.requestVideoFrameCallback;
          let shown = 0, pending = [], closes = 0;
          window.VideoFrame = class { constructor(media) { this.phase = shown; } close() { closes++; } };
          HTMLVideoElement.prototype.requestVideoFrameCallback = function (callback) { pending.push(callback); return pending.length; };
          try {
            const video = document.createElement('video');
            const guard = new SimvltaneaSafety.StageGuard(document.createElement('div'));
            guard.running = true;
            const held = [], expected = [];
            for (let now = 0; now <= 1200; now += 10) {          // 100 Hz display
              if (now % 20 === 0) {                              // 50 fps: a new frame of the other phase
                shown = (now / 20) % 2;
                const due = pending; pending = []; for (const callback of due) callback(now);
              }
              if (now % 30 === 0) {                              // the guard's 30 ms sample
                if (!guard.takeFrames([{media: video}], now)) return {refused: true};
                held.push(guard.frames.get(video).frame.phase); expected.push(shown);
              }
            }
            const usable = guard.videoFrames, taken = guard.framesTaken;
            guard.running = false; guard.forget(video);
            return {held, expected, usable, taken, closes};
          } finally {
            window.VideoFrame = Native; HTMLVideoElement.prototype.requestVideoFrameCallback = nativeWatch;
          }
        }""")
        self.assertTrue(result['usable'], result)
        self.assertNotIn('refused', result)
        self.assertEqual(result['held'], result['expected'], result)
        self.assertEqual(set(result['held']), {0, 1}, result)
        self.assertLessEqual(result['taken'], len(result['held']), result)
        self.assertEqual(result['closes'], result['taken'], result)

    def test_a_paused_video_is_taken_once_and_again_only_when_its_time_moves(self):
        page = self.open()
        page.wait_for_function("() => [...document.querySelectorAll('#stage video')].some(video => video.readyState >= 2 && video.currentSrc)")
        result = page.evaluate(r"""async () => {
          const source = [...document.querySelectorAll('#stage video')].find(video => video.readyState >= 2 && video.currentSrc);
          const host = document.createElement('div'), layer = document.createElement('div');
          const box = document.createElement('div'), video = document.createElement('video');
          Object.assign(host.style, {position: 'fixed', inset: '0', zIndex: '-1'});
          box.className = 'loop'; Object.assign(box.style, {position: 'absolute', inset: '0'});
          video.muted = true; video.preload = 'auto'; video.src = source.currentSrc;
          Object.assign(video.style, {width: '100%', height: '100%'});
          box.append(video); layer.append(box); host.append(layer); document.body.append(host);
          await new Promise(resolve => video.readyState >= 2 ? resolve() : video.addEventListener('loadeddata', resolve, {once: true}));
          const wait = ms => new Promise(resolve => setTimeout(resolve, ms));
          const guard = new SimvltaneaSafety.StageGuard(host, {layers: [layer]});
          guard.start();
          await wait(600);
          const still = guard.framesTaken, samples = guard.samples;
          await wait(600);
          const stillAfter = guard.framesTaken, samplesAfter = guard.samples;
          video.currentTime = Math.min(video.duration / 2, video.currentTime + .5);
          await new Promise(resolve => video.addEventListener('seeked', resolve, {once: true}));
          await wait(300);
          const moved = guard.framesTaken;
          await wait(600);
          const movedAfter = guard.framesTaken;
          guard.stop(); host.remove();
          return {still, stillAfter, samples, samplesAfter, moved, movedAfter, state: guard.state()};
        }""")
        self.assertEqual(result['state']['videoSource'], 'frames', result)
        self.assertGreater(result['samplesAfter'], result['samples'], result)
        self.assertEqual(result['still'], 1, result)                  # taken once on sight
        self.assertEqual(result['stillAfter'], 1, result)             # never again while its time stands
        self.assertGreater(result['moved'], result['stillAfter'], result)  # its time moved: taken again
        self.assertEqual(result['movedAfter'], result['moved'], result)

    def test_a_saturated_red_flashing_picture_is_held_to_three_flashes_on_the_page(self):
        page = self.open()
        result = page.evaluate('''async () => {
          // A full-frame canvas panel flashing saturated red and a grey of the same luminance at 10 Hz.
          const host = document.createElement('div'), layer = document.createElement('div');
          const box = document.createElement('div'), canvas = document.createElement('canvas');
          Object.assign(host.style, {position: 'fixed', inset: '0', zIndex: '-1'});
          box.className = 'loop'; Object.assign(box.style, {position: 'absolute', inset: '0'});
          canvas.width = 64; canvas.height = 48; Object.assign(canvas.style, {width: '100%', height: '100%'});
          box.append(canvas); layer.append(box); host.append(layer); document.body.append(host);
          const paint = canvas.getContext('2d'), began = performance.now();
          const guard = new SimvltaneaSafety.StageGuard(host, {layers: [layer]});
          // An independent meter re-measures every sample as it reaches the screen.
          const meter = new SimvltaneaSafety.FlashMeter(), sample = guard.limiter.observe.bind(guard.limiter);
          let worstRed = 0, worst = 0;
          guard.limiter.observe = (t, rgba, w, h) => {
            meter.push(t, SimvltaneaSafety.cellColour(rgba, w, h, SimvltaneaSafety.COLS, SimvltaneaSafety.ROWS, guard.limiter.contrast));
            worstRed = Math.max(worstRed, meter.redTransitions()); worst = Math.max(worst, meter.transitions());
            return sample(t, rgba, w, h);
          };
          let greyedAt = null, flashing = true;
          (function draw(now) {
            if (!flashing) return;
            paint.fillStyle = Math.floor((now - began) / 50) % 2 ? '#ff0000' : '#7f7f7f'; paint.fillRect(0, 0, 64, 48);
            if (greyedAt === null && host.style.filter === 'contrast(0)') greyedAt = now - began;
            requestAnimationFrame(draw);
          })(began);
          guard.start();
          await new Promise(resolve => setTimeout(resolve, 3000));
          flashing = false; guard.stop();
          const state = guard.state(); host.remove();
          return {greyedAt, state, worstRed, worst};
        }''')
        self.assertIsNotNone(result['greyedAt'], result)
        self.assertLess(result['greyedAt'], 1000, result)
        self.assertGreaterEqual(result['state']['clamps'], 1, result)
        self.assertGreaterEqual(result['state']['peakRedTransitions'], 4, result)  # it was red flashing
        self.assertLessEqual(result['state']['peakRedTransitions'], 6, result)     # never over three flashes
        self.assertLessEqual(result['worstRed'], 6, result)
        self.assertLessEqual(result['worst'], 6, result)
        self.assertTrue(result['state']['measurable'])



FFMPEG = unittest.skipUnless(shutil.which('ffmpeg'), 'FFmpeg prerequisite')
# White for 3 frames, black for 3 (10 Hz flashing) at 30 fps, and a steady mid grey.
FLASHING = "nullsrc=s=64x48:r=30:d=3,geq=lum='if(lt(mod(N\\,6)\\,3)\\,255\\,0)':cb=128:cr=128"
STEADY = 'color=c=0x808080:s=64x48:r=30:d=3'


def fixture_clip(folder: Path, name: str, source: str) -> Path:
    path = folder / f'{name}.webm'
    retry.run(['ffmpeg', '-v', 'error', '-y', '-f', 'lavfi', '-i', source, '-t', '3', '-r', '30',
               '-c:v', 'libvpx', '-b:v', '1M', '-auto-alt-ref', '0', str(path)], check=True, timeout=120)
    return path


class TraceTests(unittest.TestCase):
    """browser.safety.js reads a trace and looks up its frames exactly as tools/media/flash_traces.py does."""

    def test_parse_and_lookup_match_the_python_tools(self):
        pixels = bytes((index * 7) % 256 for index in range(16 * 12 * 3 * 5))
        data = ft.pack_trace(16, 12, 30, pixels)
        parsed = ft.parse_trace(data)
        times = [0, -1, 0.0333, 1 / 30, 0.1, 0.1666, 4 / 30, 0.2, 9]
        result = node_json(f"""
          const bytes = Uint8Array.from(Buffer.from({json.dumps(base64.b64encode(data).decode())}, 'base64'));
          const trace = S.parseTrace(bytes.buffer);
          const damaged = [bytes.slice(0, -1), Uint8Array.from([...bytes, 0]), Uint8Array.from([88, ...bytes.slice(1)])];
          const rgba = S.traceFrameRGBA(trace, 3);
          console.log(JSON.stringify({{header: [trace.width, trace.height, trace.fps, trace.frames],
            indices: {json.dumps(times)}.map(t => S.traceFrameIndex(trace, t)),
            frame3: Array.from(rgba.filter((_, i) => i % 4 !== 3)), alpha: rgba.filter((_, i) => i % 4 === 3).every(v => v === 255),
            refused: damaged.map(d => S.parseTrace(d) === null), version: S.TRACE_VERSION}}));
        """)
        self.assertEqual(result['header'], [16, 12, 30, 5])
        self.assertEqual(result['indices'], [ft.frame_index(parsed, t) for t in times])
        self.assertEqual(bytes(result['frame3']), ft.frame_pixels(parsed, 3))
        self.assertTrue(result['alpha'])
        self.assertEqual(result['refused'], [True, True, True])
        self.assertEqual(result['version'], ft.TRACE_VERSION)


@FFMPEG
class TraceBrowserTests(unittest.TestCase):
    """In headless Chrome, a guard measuring real clips from their traces decides as one reading them live."""

    setUpClass = harness.StudioBrowserTests.__dict__['setUpClass']
    tearDownClass = harness.StudioBrowserTests.__dict__['tearDownClass']
    open = harness.StudioBrowserTests.open

    RUN = """async ({clip, trace, mode}) => {
      const bytes = value => Uint8Array.from(atob(value), c => c.charCodeAt(0));
      const host = document.createElement('div'), layer = document.createElement('div'), box = document.createElement('div');
      const video = document.createElement('video');
      Object.assign(host.style, {position: 'fixed', inset: '0', zIndex: '-1'});
      box.className = 'loop'; Object.assign(box.style, {position: 'absolute', inset: '0'});
      video.muted = true; video.loop = true; video.playsInline = true;
      video.src = URL.createObjectURL(new Blob([bytes(clip)], {type: 'video/webm'}));
      Object.assign(video.style, {width: '100%', height: '100%', objectFit: 'cover'});
      box.append(video); layer.append(box); host.append(layer); document.body.append(host);
      await video.play();
      await new Promise(resolve => { const wait = () => video.readyState >= 2 ? resolve() : setTimeout(wait, 20); wait(); });
      const parsed = SimvltaneaSafety.parseTrace(bytes(trace).buffer);
      const draw = CanvasRenderingContext2D.prototype.drawImage; let reads = 0;
      CanvasRenderingContext2D.prototype.drawImage = function (source, ...rest) {
        if (source instanceof HTMLVideoElement) reads++;
        return draw.call(this, source, ...rest);
      };
      const options = {layers: [layer]};
      if (mode === 'trace') options.traceFor = media => (media === video ? parsed : null);
      if (mode === 'trace' || mode === 'untraced') options.liveReads = false;
      if (mode === 'live') options.videoFrames = false;
      const guard = new SimvltaneaSafety.StageGuard(host, options);
      // Counted in media time, not wall time or frames: a loaded runner may render few frames a second, and
      // what the guard must do is clamp within a second of the clip's own playing time (the video loops, so
      // currentTime is unwrapped).
      let clampedAt = null, clampedMedia = null, played = 0, last = video.currentTime; const began = performance.now();
      const watch = setInterval(() => {
        const now = video.currentTime; played += now >= last ? now - last : now + (video.duration - last); last = now;
        if (clampedAt === null && guard.limiter.contrast < 1) { clampedAt = performance.now() - began; clampedMedia = played; }
      }, 10);
      // Headless Chrome renders almost no frames while nothing on the page changes (a few a second, which cannot
      // see a 5 Hz flash): keep it painting as a browser showing a playing deck does.
      const beat = document.createElement('div');
      Object.assign(beat.style, {position: 'fixed', left: '0', top: '0', width: '1px', height: '1px', zIndex: '-2'});
      document.body.append(beat);
      let beating = true, tickNo = 0;
      const keepPainting = () => { if (!beating) return; beat.style.opacity = String(++tickNo % 2 ? 0.5 : 0.6); requestAnimationFrame(keepPainting); };
      requestAnimationFrame(keepPainting);
      guard.start();
      // Long enough for 2.5 s of the clip to play, however slowly this machine plays it (at most 15 s).
      while (played < 2.5 && performance.now() - began < 15000) await new Promise(resolve => setTimeout(resolve, 50));
      const cut = guard.cutSeconds(0);
      guard.stop(); clearInterval(watch); beating = false; beat.remove();
      CanvasRenderingContext2D.prototype.drawImage = draw;
      const state = guard.state(); host.remove(); URL.revokeObjectURL(video.src);
      played = Math.round(played * 1000) / 1000;
      return {state, reads, clampedAt, clampedMedia, played, cut, parsed: Boolean(parsed)};
    }"""

    def run_clip(self, name: str, source: str, mode: str) -> dict:
        with tempfile.TemporaryDirectory() as folder:
            clip = fixture_clip(Path(folder), name, source)
            trace = ft.generate_trace(clip, 64, 48)
            page = self.open()
            return page.evaluate(self.RUN, {'clip': base64.b64encode(clip.read_bytes()).decode(),
                                            'trace': base64.b64encode(trace).decode(), 'mode': mode})

    def test_traces_and_live_reads_agree_on_a_flashing_and_a_steady_clip(self):
        for name, source, flashing in (('flashing', FLASHING, True), ('steady', STEADY, False)):
            decisions = {}
            for mode in ('live', 'frames', 'trace'):
                with self.subTest(clip=name, mode=mode):
                    result = self.run_clip(name, source, mode)
                    state = result['state']
                    self.assertTrue(result['parsed'], result)
                    self.assertTrue(state['measurable'], result)
                    # Headless Chrome runs animation frames slowly, and a loaded runner plays slowly: count what
                    # the clip played, not frames or wall time.
                    self.assertGreaterEqual(result['played'], 2.5, result)
                    self.assertGreater(state['samples'], 5, result)
                    if mode == 'trace':
                        # Measured from the trace alone: the video is never drawn into a canvas.
                        self.assertEqual(result['reads'], 0, result)
                        self.assertEqual(state['traces']['shown'], 1, result)
                        self.assertEqual(state['traces']['untraced'], 0, result)
                        self.assertGreater(state['traces']['framesDrawn'], 5 if flashing else 0, result)
                        self.assertTrue(state['fullyMeasured'], result)
                    decisions[mode] = (state['clamps'] > 0, state['peakTransitions'] >= 2, result['cut'] > 0)
                    if flashing:
                        self.assertGreater(state['clamps'], 0, result)
                        self.assertIsNotNone(result['clampedAt'], result)
                        self.assertLess(result['clampedMedia'], 1.0, result)    # greyed within a second of playing
                    else:
                        self.assertEqual(state['clamps'], 0, result)
                        self.assertEqual(state['peakTransitions'], 0, result)
                        self.assertEqual(result['cut'], 0, result)
            # The same limiter decision whether the picture came from the video or from its trace.
            self.assertEqual(len(set(decisions.values())), 1, (name, decisions))

    def test_an_untraced_video_that_may_not_be_read_is_left_unread_and_cuts_are_softened(self):
        result = self.run_clip('steady', STEADY, 'untraced')
        state = result['state']
        self.assertEqual(result['reads'], 0, result)
        self.assertFalse(state['liveReads'], result)
        self.assertEqual(state['traces']['untraced'], 1, result)
        self.assertFalse(state['fullyMeasured'], result)
        self.assertGreater(result['cut'], 0, result)    # cannot measure: every cut is softened
        self.assertEqual(state['clamps'], 0, result)

    def test_an_ios_browser_with_another_vendor_string_is_still_not_read_back(self):
        page = self.open()
        result = page.evaluate("""() => {
          const host = document.createElement('div'), answer = {};
          const read = () => new SimvltaneaSafety.StageGuard(host, {layers: []}).liveReads;
          const patch = (name, value) => Object.defineProperty(navigator, name, {get: () => value, configurable: true});
          answer.chrome = read();
          patch('userAgent', 'Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15 CriOS/120 Mobile/15E148');
          answer.ios = read();
          patch('userAgent', 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15'); patch('maxTouchPoints', 5);
          answer.ipadDesktop = read();
          return answer;
        }""")
        self.assertEqual(result, {'chrome': True, 'ios': False, 'ipadDesktop': False})


if __name__ == '__main__':
    unittest.main()
