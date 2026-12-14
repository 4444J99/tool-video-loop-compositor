"""Executed proofs that an exported video holds the same flash limit as the screen (browser.export.js with
browser.safety.js).

The export's guard runs under Node on synthetic frames: it measures in the export's own time, writes the
limiter's contrast into the frame, lengthens cuts like the screen and reports a deterministic summary.
The staged Studio then exports in headless Chromium: a composition of synthetic clips flashing at 6 Hz is
decoded from the written file with FFmpeg and re-measured by the same rule (browser.safety.js under Node):
no region exceeds six transitions in any second (three in calm mode), while the same export with the
limiter switched off (a test-only switch) does, so the check can fail. A composition that does not flash
writes the same bytes with and without the limiter; a cut becomes a crossfade in calm mode and stays a
cut otherwise; the dialog says what the limiter did; and a page that cannot read its frames refuses to
export. Every input is synthetic and every output stays under var/work.

Requires Python Playwright, an installed Chrome/Chromium with H.264 decoding, FFmpeg and Node.js.
Missing tools fail; nothing skips.
"""
from __future__ import annotations

import base64
import functools
import http.server
import json
import shutil
import threading
import unittest
from pathlib import Path

from simvltanea import subprocess_retry as retry
from simvltanea.browser import stage_studio
from simvltanea.browser.browser_runtime import HERE
from simvltanea.browser.silent_browser import init_script as silent_init_script, silent_launch
from simvltanea.browser.test_browser_runtime import browser_executable
from simvltanea.browser.test_browser_studio import QuietHandler, tool
from simvltanea.paths import WORK_DIR

EXPORT_JS = HERE / 'browser.export.js'
SAFETY_JS = HERE / 'browser.safety.js'
ROOT = WORK_DIR / 'browser-export-safety'
SITE = ROOT / 'site'
OUTPUT = ROOT / 'output'
CLIPS = ROOT / 'clips'
SUBPATH = 'studio'
UNCHECKED = 'The export could not read its own frames to check them for flashing, so no file was written.'
# Synthetic clips that flash the whole picture black and white at 6 Hz (two frames each at 24 fps),
# each with its own length and tone so each has its own fingerprint.
FLASHING = [('flash-6hz-a.mp4', 1.5, 330), ('flash-6hz-b.mp4', 2.0, 440), ('flash-6hz-c.mp4', 2.5, 550)]


def node(script: str, payload=None) -> object:
    completed = retry.run([tool('node'), '-e', script, str(EXPORT_JS), str(SAFETY_JS)],
                          input=json.dumps(payload), capture_output=True, text=True, timeout=300)
    if completed.returncode:
        raise AssertionError(completed.stderr)
    return json.loads(completed.stdout)


def flashing_clips() -> list[Path]:
    CLIPS.mkdir(parents=True, exist_ok=True)
    paths = []
    for name, seconds, tone in FLASHING:
        target = CLIPS / name
        if not target.exists():
            retry.run([tool('ffmpeg'), '-v', 'error', '-y', '-f', 'lavfi', '-i', 'color=c=black:s=192x144:r=24',
                       '-f', 'lavfi', '-i', f'sine=frequency={tone}:sample_rate=48000',
                       '-vf', "drawbox=x=0:y=0:w=iw:h=ih:color=white:t=fill:enable='lt(mod(n\\,4)\\,2)'",
                       '-t', str(seconds), '-c:v', 'libx264', '-preset', 'ultrafast', '-pix_fmt', 'yuv420p',
                       '-c:a', 'aac', '-shortest', str(target)], check=True, timeout=300)
        paths.append(target)
    return paths


MEASURE = r'''
const S = require(process.argv[2]), fs = require('fs');
const {path, width, height, fps} = JSON.parse(fs.readFileSync(0, 'utf8'));
const data = fs.readFileSync(path), size = width * height * 4, meter = new S.FlashMeter();
let worst = 0, frames = 0;
for (let at = 0; at + size <= data.length; at += size, frames++) {
  meter.push(frames * 1000 / fps, S.cellColour(data.subarray(at, at + size), width, height));
  worst = Math.max(worst, meter.worstTransitions());
}
console.log(JSON.stringify({worst, frames}));'''


def measure_file(path: Path) -> dict:
    """Decode every frame of an exported file with FFmpeg and run the screen's rule over them: the most
    transitions of either kind (luminance or red) any region made in any one second, and the number of frames."""
    raw = path.with_suffix('.rgba')
    retry.run([tool('ffmpeg'), '-v', 'error', '-y', '-i', str(path), '-vf', 'scale=72:54:flags=area',
               '-pix_fmt', 'rgba', '-f', 'rawvideo', str(raw)], check=True, timeout=300)
    return node(MEASURE, {'path': str(raw), 'width': 72, 'height': 54, 'fps': 24})


class ExportGuardTests(unittest.TestCase):
    """The export's guard, under Node."""

    def run_guard(self, scene: str, calm=False, limit=True, frames=96):
        return node(r'''
const E = require(process.argv[1]), S = require(process.argv[2]);
const {scene, calm, limit, frames} = JSON.parse(require('fs').readFileSync(0, 'utf8'));
const W = 72, H = 54;
const value = {
  flash6: f => (Math.floor(f / 2) % 2 ? 0 : 255),
  still: () => 128,
  fade: f => Math.round(255 * f / 96),
  // Saturated red and a grey of the same luminance at 6 Hz: a red flash with no luminance flash.
  red6: f => (Math.floor(f / 2) % 2 ? [127, 127, 127] : [255, 0, 0]),
  // Colour pairs whose flashing sits at a red or luminance bound once the limiter reduces contrast: the
  // unrounded model of contrast() and the rounded bytes written to the file fall either side of it.
  edgeRed: f => (f % 2 ? [112, 94, 30] : [238, 8, 32]),
  edgeLuminance: f => (f % 2 ? [70, 195, 104] : [232, 35, 48]),
  edgeCodex: f => (Math.floor(f / 2) % 2 ? [115, 145, 33] : [255, 24, 15]),
}[scene];
const guard = new E.ExportFlashGuard({calm, limit}), check = new S.FlashMeter();
const contrasts = [], cuts = [];
let worst = 0, worstLuminance = 0;
for (let f = 0; f < frames; f++) {
  cuts.push(guard.cutFrames());
  const v = value(f), [r, g, b] = Array.isArray(v) ? v : [v, v, v];
  const rgba = new Uint8ClampedArray(W * H * 4);
  for (let at = 0; at < rgba.length; at += 4) { rgba[at] = r; rgba[at + 1] = g; rgba[at + 2] = b; rgba[at + 3] = 255; }
  const contrast = guard.measure(f, rgba);
  contrasts.push(contrast);
  // What the file holds: the frame written at that contrast, re-measured independently.
  S.applyContrast(rgba, contrast);
  check.push(f * 1000 / 24, S.cellColour(rgba, W, H));
  worst = Math.max(worst, check.worstTransitions()); worstLuminance = Math.max(worstLuminance, check.transitions());
}
console.log(JSON.stringify({contrasts, cuts, worst, worstLuminance, summary: guard.summary(), line: E.flashSummaryLine(guard.summary())}));''',
                    {'scene': scene, 'calm': calm, 'limit': limit, 'frames': frames})

    def test_red_flashing_frames_are_held_by_the_same_rule_as_the_screen(self):
        # Saturated red against an equal-luminance grey: no luminance flash, so only the red rule acts.
        unlimited = self.run_guard('red6', limit=False)
        self.assertEqual(unlimited['worstLuminance'], 0, unlimited)
        self.assertGreater(unlimited['worst'], 6, unlimited)
        self.assertGreater(unlimited['summary']['peakTransitions'], 6, unlimited['summary'])
        for calm, most in ((False, 6), (True, 3)):
            with self.subTest(calm=calm):
                result = self.run_guard('red6', calm=calm)
                self.assertLessEqual(result['worst'], most, result['summary'])
                self.assertGreaterEqual(result['summary']['clamps'], 1, result['summary'])
                self.assertLessEqual(result['summary']['peakTransitions'], most, result['summary'])
        self.assertEqual(self.run_guard('red6'), self.run_guard('red6'))

    def test_the_limit_holds_on_the_rounded_bytes_written_to_the_file(self):
        # Regression: the guard measured an unrounded model of the contrast it wrote while the file holds
        # applyContrast's rounded bytes, so flashing at a bound could pass in the file (up to 25
        # transitions a second for edgeLuminance at 12 Hz) while the guard reported six or fewer. The
        # independent meter here measures exactly what is written; twenty seconds covers several
        # rounds of greying and recovery.
        for scene in ('edgeRed', 'edgeLuminance', 'edgeCodex'):
            for calm, most in ((False, 6), (True, 3)):
                with self.subTest(scene=scene, calm=calm):
                    result = self.run_guard(scene, calm=calm, frames=480)
                    self.assertLessEqual(result['worst'], most, result['summary'])
                    self.assertLessEqual(result['summary']['peakTransitions'], most, result['summary'])
                    self.assertGreaterEqual(result['summary']['clamps'], 1, result['summary'])

    def test_flashing_frames_are_written_under_three_flashes_a_second(self):
        result = self.run_guard('flash6')
        self.assertLessEqual(result['worst'], 6)
        self.assertIn(0, result['contrasts'])
        summary = result['summary']
        self.assertTrue(summary['limited'])
        self.assertGreater(summary['clamps'], 0)
        self.assertEqual((summary['frames'], summary['maxFlashes'], summary['calm']), (96, 3, False))
        self.assertTrue(result['line'].startswith('Flashing check: the picture was greyed '), result['line'])
        self.assertTrue(result['line'].endswith(' to stay under 3 flashes a second.'), result['line'])
        # Near flashing a cut would be lengthened, exactly as on screen.
        self.assertIn(24, result['cuts'])

    def test_the_guard_counts_a_step_the_screen_would_just_miss(self):
        """An encoder moves written colours by a few levels, so the export's guard counts transitions at a
        smaller luminance step than the screen's meter, and a flicker of 0.08 that the screen would not
        count is greyed (calm exports once measured 4 transitions in the file against the limit of 3)."""
        result = node(r'''
const E = require(process.argv[1]), S = require(process.argv[2]);
const W = S.SAMPLE_WIDTH, H = S.SAMPLE_HEIGHT;
// Grey 100 and grey 100 plus a luminance step of 0.08 (linear relative luminance), alternating each frame.
const level = target => { let lo = 0, hi = 255; while (hi - lo > 1) { const m = (lo + hi) >> 1; (S.relativeLuminance(m / 255, m / 255, m / 255) < target ? lo = m : hi = m); } return hi; };
const low = level(.2), high = level(.28);
const frame = grey => { const a = new Uint8ClampedArray(W * H * 4); for (let i = 0; i < a.length; i += 4) { a[i] = a[i + 1] = a[i + 2] = grey; a[i + 3] = 255; } return a; };
const guard = new E.ExportFlashGuard({calm: true}), screen = new S.FlashMeter();
let screenWorst = 0, contrasts = [];
for (let f = 0; f < 72; f++) {
  const rgba = frame(f % 2 ? high : low);
  contrasts.push(guard.measure(f, rgba));
  screen.push(f * 1000 / 24, S.cellColour(rgba, W, H)); screenWorst = Math.max(screenWorst, screen.worstTransitions());
}
console.log(JSON.stringify({screenWorst, clamps: guard.summary().clamps, lowest: Math.min(...contrasts), step: S.relativeLuminance(high / 255, high / 255, high / 255) - S.relativeLuminance(low / 255, low / 255, low / 255)}));
''')
        self.assertLess(result['step'], 0.1)
        self.assertGreater(result['step'], 0.07)
        self.assertEqual(result['screenWorst'], 0, 'the screen does not count so small a step')
        self.assertGreater(result['clamps'], 0, 'the export guard does')
        self.assertLess(result['lowest'], 1)

    def test_calm_mode_writes_at_most_one_flash_a_second(self):
        result = self.run_guard('flash6', calm=True)
        self.assertLessEqual(result['worst'], 3)
        self.assertEqual(result['summary']['maxFlashes'], 1)
        self.assertTrue(result['summary']['calm'])
        self.assertIn('to stay under one flash a second', result['line'])
        self.assertEqual(set(result['cuts']), {48}, 'calm mode makes every cut a two-second crossfade')

    def test_the_switch_off_writes_the_flashing_frames_and_says_so(self):
        result = self.run_guard('flash6', limit=False)
        self.assertGreater(result['worst'], 6)
        self.assertEqual(set(result['contrasts']), {1})
        self.assertEqual(set(result['cuts']), {0})
        self.assertFalse(result['summary']['limited'])
        self.assertGreater(result['summary']['peakTransitions'], 6)
        self.assertTrue(result['line'].startswith('Flashing check: measured, not limited'))

    def test_pictures_that_do_not_flash_are_untouched_and_the_summary_is_repeatable(self):
        for scene in ('still', 'fade'):
            result = self.run_guard(scene)
            self.assertEqual(set(result['contrasts']), {1}, scene)
            self.assertEqual(set(result['cuts']), {0}, scene)
            self.assertFalse(result['summary']['limited'])
            self.assertEqual(result['line'], 'Flashing check: nothing flashed past 3 flashes a second; the picture is as composed.')
        self.assertEqual(self.run_guard('flash6'), self.run_guard('flash6'))

    def test_contrast_is_written_as_the_model_measures_it_and_cuts_and_fades_are_found(self):
        result = node(r'''
const E = require(process.argv[1]), S = require(process.argv[2]);
const pixels = Uint8ClampedArray.from([0, 128, 255, 7, 64, 191, 200, 255]);
const half = S.applyContrast(Uint8ClampedArray.from(pixels), .5), grey = S.applyContrast(Uint8ClampedArray.from(pixels), 0);
const same = S.applyContrast(Uint8ClampedArray.from(pixels), 1);
// Measured at a contrast or written at it and measured as is: the same cells within a byte's rounding.
const frame = new Uint8ClampedArray(72 * 54 * 4).fill(30);
const modelled = S.cellLuminance(frame, 72, 54, S.COLS, S.ROWS, .4);
const written = S.cellLuminance(S.applyContrast(Uint8ClampedArray.from(frame), .4), 72, 54);
const shown = sources => sources.map((source, index) => ({track: `loop-${index + 1}`, source}));
console.log(JSON.stringify({half: [...half], grey: [...grey], same: [...same],
  error: Math.max(...modelled.map((value, index) => Math.abs(value - written[index]))),
  cuts: E.cutTracks(shown(['a', 'b', 'c']), shown(['a', 'c', 'b'])), none: E.cutTracks(shown(['a']), shown(['a'])),
  first: E.cutTracks(null, shown(['a'])), alphas: [0, 1, 2].map(k => E.fadeAlpha(k, 3)),
  missing: (() => { try { new E.ExportFlashGuard({safety: null}); return null; } catch (error) { return [error.name, error.message]; } })(),
  size: [new E.ExportFlashGuard().width, new E.ExportFlashGuard().height]}));''')
        self.assertEqual(result['half'], [64, 128, 191, 7, 96, 159, 164, 255])
        self.assertEqual(result['grey'], [128, 128, 128, 7, 128, 128, 128, 255])
        self.assertEqual(result['same'], [0, 128, 255, 7, 64, 191, 200, 255])
        self.assertLess(result['error'], 0.005)
        self.assertEqual(result['cuts'], ['loop-2', 'loop-3'])
        self.assertEqual((result['none'], result['first']), ([], []))
        self.assertEqual(result['alphas'], [0.25, 0.5, 0.75])
        self.assertEqual(result['missing'], ['ExportError', UNCHECKED])
        self.assertEqual(result['size'], [72, 54])


class ExportSafetyBrowserTests(unittest.TestCase):
    """The staged Studio's export, headless, measured from the written file."""

    @classmethod
    def setUpClass(cls):
        from playwright.sync_api import sync_playwright
        cls.clips = flashing_clips()
        if SITE.exists():
            shutil.rmtree(SITE)
        stage_studio(SITE / SUBPATH)
        OUTPUT.mkdir(parents=True, exist_ok=True)
        cls.server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), functools.partial(QuietHandler, directory=str(SITE)))
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.url = f'http://127.0.0.1:{cls.server.server_port}/{SUBPATH}/watch.html'
        cls.pw = sync_playwright().start()
        cls.browser = silent_launch(cls.pw.chromium, executable_path=browser_executable(), headless=True,
                                    args=['--no-sandbox', '--disable-dev-shm-usage'])

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.pw.stop()
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join()

    def open(self, query='?seed=42', init_script=None):
        context = self.browser.new_context(viewport={'width': 960, 'height': 540})
        self.addCleanup(context.close)
        page = context.new_page()
        page.errors = []
        page.on('pageerror', lambda error: page.errors.append(str(error)))
        page.add_init_script(silent_init_script() + '\n' + (init_script or ''))
        page.goto(self.url + query)
        page.wait_for_function('() => window.SimvltaneaStudio && SimvltaneaStudio.snapshot && '
                               'SimvltaneaStudio.snapshot().seed !== null')
        self.addCleanup(lambda: self.assertEqual(page.errors, []))
        return page

    def open_flashing(self, query='?seed=7'):
        page = self.open(query)
        page.set_input_files('#files', [str(path) for path in self.clips])
        page.wait_for_function('() => { const s = SimvltaneaStudio.snapshot(); return s.source === "own" && !s.busy && '
                               's.loops.length === 3 && s.selection.length >= 1; }', timeout=60000)
        return page

    def export(self, page, name, seconds=3, width=160, height=90, limit=True):
        """Export through the studio's API; returns (path, the result without its bytes)."""
        result = page.evaluate('''async ([seconds, width, height, limitFlashes]) => {
          const r = await SimvltaneaStudio.exportComposition({seconds, width, height, limitFlashes});
          const bytes = new Uint8Array(await r.blob.arrayBuffer());
          let text = ''; for (let at = 0; at < bytes.length; at += 32768) text += String.fromCharCode(...bytes.subarray(at, at + 32768));
          return {name: r.name, sha256: r.sha256, safety: r.safety, bytes: btoa(text)};
        }''', [seconds, width, height, limit])
        path = OUTPUT / name
        path.write_bytes(base64.b64decode(result.pop('bytes')))
        return path, result

    def test_a_flashing_composition_is_written_under_the_limit_and_fails_without_it(self):
        page = self.open_flashing()
        unlimited_path, unlimited = self.export(page, 'flash-unlimited.webm', limit=False)
        unlimited_measure = measure_file(unlimited_path)
        self.assertEqual(unlimited_measure['frames'], 72)
        self.assertGreater(unlimited_measure['worst'], 6, 'without the limiter the file flashes, so the check can fail')
        self.assertFalse(unlimited['safety']['limited'])
        limited_path, limited = self.export(page, 'flash-limited.webm')
        limited_measure = measure_file(limited_path)
        self.assertEqual(limited_measure['frames'], 72)
        self.assertLessEqual(limited_measure['worst'], 6, 'no region may exceed six transitions in any second')
        summary = limited['safety']
        self.assertEqual((summary['checked'], summary['limit'], summary['limited'], summary['calm']), (True, True, True, False))
        self.assertGreater(summary['clamps'], 0)
        self.assertEqual(summary['frames'], 72)
        # Deterministic: the same composition and seed give the same file and the same summary.
        _, again = self.export(page, 'flash-limited-again.webm')
        self.assertEqual((again['sha256'], again['safety']), (limited['sha256'], summary))

    def test_calm_mode_exports_with_calm_limits(self):
        page = self.open_flashing('?seed=7&calm=1')
        path, result = self.export(page, 'flash-calm.webm')
        measured = measure_file(path)
        self.assertLessEqual(measured['worst'], 3, 'calm mode allows at most one flash a second')
        self.assertTrue(result['safety']['calm'])
        self.assertEqual(result['safety']['maxFlashes'], 1)
        self.assertTrue(result['safety']['limited'])

    def test_a_composition_that_does_not_flash_writes_the_same_bytes_as_without_the_limiter(self):
        page = self.open('?seed=42')
        path, limited = self.export(page, 'still-limited.webm', seconds=2)
        _, unlimited = self.export(page, 'still-unlimited.webm', seconds=2, limit=False)
        self.assertFalse(limited['safety']['limited'])
        self.assertEqual((limited['safety']['clamps'], limited['safety']['greyedFrames'], limited['safety']['softenedCuts']), (0, 0, 0))
        self.assertEqual(limited['sha256'], unlimited['sha256'])
        self.assertLessEqual(measure_file(path)['worst'], 6)

    def test_the_dialog_says_what_the_limiter_did(self):
        page = self.open_flashing()
        page.click('#export', force=True)
        page.wait_for_function("() => !document.querySelector('#export-start').disabled")
        self.assertTrue(page.evaluate("document.querySelector('#export-flashes').hidden"))
        page.fill('#export-seconds', '2')
        page.select_option('#export-size', '360')
        page.wait_for_function("() => !document.querySelector('#export-start').disabled")
        page.click('#export-start')
        page.wait_for_function("() => !document.querySelector('#export-save').hidden", timeout=180000)
        line = page.text_content('#export-flashes')
        self.assertFalse(page.evaluate("document.querySelector('#export-flashes').hidden"))
        self.assertRegex(line, r'^Flashing check: the picture was greyed (once|\d+ times) to stay under 3 flashes a second\.$')
        snapshot = page.evaluate('SimvltaneaStudio.snapshot().export')
        self.assertEqual(snapshot['flashes'], line)
        self.assertTrue(snapshot['safety']['limited'])

    CUT_SCRIPT = '''async ([calm, limitFlashes, greys]) => {
          const E = SimvltaneaExport, C = SimvltaneaCompiler;
          const sources = [{id: 'dark', path: 'media/dark.webm', sha256: 'd'.repeat(64), duration: '1'},
                           {id: 'mid', path: 'media/mid.webm', sha256: 'f'.repeat(64), duration: '1'}];
          const layouts = C.bindLayouts(C.stripsLayouts(2), ['loop-1', 'loop-2']);
          const state = C.buildState({sources, frames: 72, fps: 24, seed: 1, layouts, slice: C.stripsSlice(2),
            loops: [{id: 'loop-1', source: 'dark', offset: '0/24'}, {id: 'loop-2', source: 'mid', offset: '0/24'}]});
          state.events = [{op: 'swap', frame: 24, a: 'loop-1', b: 'loop-2'}];
          const plan = C.compilePlan(state);
          const solid = grey => (context, size) => { context.fillStyle = `rgb(${grey},${grey},${grey})`; context.fillRect(0, 0, size, size); };
          const drawings = new Map([['dark', solid(greys[0])], ['mid', solid(greys[1])]]);
          const used = new Map(plan.sources.map(source => [source.id, {draw: drawings.get(source.id), period: 1}]));
          const request = E.exportRequest({seconds: 3, width: 160, height: 90});
          const r = await E.renderExport({plan, sources: used, request, mix: {volume: 0, gains: [0, 0]}, seed: 1, calm, limitFlashes});
          const bytes = new Uint8Array(await r.blob.arrayBuffer());
          let text = ''; for (let at = 0; at < bytes.length; at += 32768) text += String.fromCharCode(...bytes.subarray(at, at + 32768));
          const left = f => E.sampleFrame(plan, f)[0].source;
          return {safety: r.safety, bytes: btoa(text), sources: [left(23), left(24)]};
        }'''

    def test_a_cut_becomes_a_crossfade_in_calm_mode_and_stays_a_cut_otherwise(self):
        page = self.open('?seed=3')
        script = self.CUT_SCRIPT
        runs = {}
        for name, calm, limit in (('calm', True, True), ('standard', False, True), ('unlimited', False, False)):
            result = page.evaluate(script, [calm, limit, [20, 160]])
            path = OUTPUT / f'cut-{name}.webm'
            path.write_bytes(base64.b64decode(result.pop('bytes')))
            runs[name] = (path, result)
        self.assertEqual(runs['calm'][1]['sources'], ['dark', 'mid'], 'the swap is a cut on the left panel at frame 24')
        self.assertEqual(runs['calm'][1]['safety']['softenedCuts'], 2)
        self.assertEqual(runs['standard'][1]['safety']['softenedCuts'], 0)
        self.assertFalse(runs['standard'][1]['safety']['limited'])
        self.assertEqual(runs['standard'][0].read_bytes(), runs['unlimited'][0].read_bytes(),
                         'with no flashing, a standard export is the export without the limiter')
        soft, cut = self.left_means(runs['calm'][0]), self.left_means(runs['standard'][0])
        self.assertEqual((len(soft), len(cut)), (72, 72))
        # Standard: the left panel jumps from dark to mid grey in one frame.
        jump = cut[24] - cut[23]
        self.assertGreater(jump, 100)
        self.assertEqual(max(abs(cut[at + 1] - cut[at]) for at in range(71)), jump)
        # Calm: the same cut dissolves; no frame-to-frame step comes near the hard cut's, the picture only
        # brightens from where it was, and a quarter second in it is still part way.
        self.assertEqual(soft[:24], cut[:24])
        self.assertLess(max(abs(soft[at + 1] - soft[at]) for at in range(71)), jump / 2)
        self.assertTrue(all(soft[at + 1] >= soft[at] - 2 for at in range(23, 71)), soft)
        self.assertTrue(soft[23] + 2 < soft[30] < cut[24] - 20, soft)

    def test_a_crossfade_between_equal_pictures_keeps_their_brightness(self):
        # #263 follow-up: drawing the outgoing still at 1 - a under the incoming picture at a dimmed every softened
        # cut (still * (1 - a)^2 + incoming * a: 75% at the midpoint), even between two identical pictures.
        page = self.open('?seed=3')
        result = page.evaluate(self.CUT_SCRIPT, [True, True, [160, 160]])
        self.assertEqual(result['sources'], ['dark', 'mid'])
        self.assertEqual(result['safety']['softenedCuts'], 2)
        path = OUTPUT / 'cut-equal.webm'
        path.write_bytes(base64.b64decode(result.pop('bytes')))
        means = self.left_means(path)
        self.assertEqual(len(means), 72)
        self.assertLessEqual(max(means) - min(means), 4, means)

    def test_a_crossfade_to_a_letterboxed_clip_fades_its_bars_in_too(self):
        # #263 (4762630208): in a contain cell, a wide incoming clip leaves bars above and below its picture. The
        # outgoing picture there must fade to the bars' black with the rest of the cut, not stay whole until the
        # fade ends and then vanish (a delayed hard cut).
        wide = CLIPS / 'wide-dark.mp4'
        if not wide.exists():
            CLIPS.mkdir(parents=True, exist_ok=True)
            retry.run([tool('ffmpeg'), '-v', 'error', '-y', '-f', 'lavfi', '-i', 'color=c=0x303030:s=256x48:r=24',
                       '-t', '1', '-c:v', 'libx264', '-preset', 'ultrafast', '-pix_fmt', 'yuv420p', str(wide)],
                      check=True, timeout=300)
        page = self.open('?seed=3')
        result = page.evaluate('''async ([wideBytes]) => {
          const E = SimvltaneaExport, C = SimvltaneaCompiler;
          const sources = [{id: 'bright', path: 'media/bright.webm', sha256: 'b'.repeat(64), duration: '1'},
                           {id: 'wide', path: 'media/wide.mp4', sha256: 'e'.repeat(64), duration: '1'}];
          const layouts = C.bindLayouts(C.stripsLayouts(2), ['loop-1', 'loop-2']);
          for (const layout of Object.values(layouts)) { layout.full_bleed = false; for (const cell of layout.cells) cell.fit = 'contain'; }
          const state = C.buildState({sources, frames: 72, fps: 24, seed: 1, layouts, slice: null,
            loops: [{id: 'loop-1', source: 'bright', offset: '0/24'}, {id: 'loop-2', source: 'wide', offset: '0/24'}]});
          state.events = [{op: 'swap', frame: 24, a: 'loop-1', b: 'loop-2'}];
          const plan = C.compilePlan(state);
          const blob = new Blob([Uint8Array.from(atob(wideBytes), c => c.charCodeAt(0))], {type: 'video/mp4'});
          const bright = (context, size) => { context.fillStyle = 'rgb(64,64,64)'; context.fillRect(0, 0, size, size); };
          const used = new Map(plan.sources.map(source => [source.id, source.id === 'wide' ? {blob} : {draw: bright, period: 1}]));
          const request = E.exportRequest({seconds: 3, width: 160, height: 90});
          const r = await E.renderExport({plan, sources: used, request, mix: {volume: 0, gains: [0, 0]}, seed: 1,
            calm: true, limitFlashes: true});
          const bytes = new Uint8Array(await r.blob.arrayBuffer());
          let text = \'\'; for (let at = 0; at < bytes.length; at += 32768) text += String.fromCharCode(...bytes.subarray(at, at + 32768));
          const left = f => E.sampleFrame(plan, f)[0].source;
          return {safety: r.safety, bytes: btoa(text), sources: [left(23), left(24)]};
        }''', [base64.b64encode(wide.read_bytes()).decode()])
        self.assertEqual(result['sources'], ['bright', 'wide'])
        self.assertGreaterEqual(result['safety']['softenedCuts'], 1)
        path = OUTPUT / 'cut-letterbox.webm'
        path.write_bytes(base64.b64decode(result.pop('bytes')))
        # The left cell is about 80 x 90: the square picture before the cut fills rows 5 to 85, the wide clip after
        # it about rows 38 to 52. Rows 12 to 30 are in the incoming clip's top bar.
        completed = retry.run([tool('ffmpeg'), '-v', 'error', '-i', str(path), '-vf', 'crop=60:18:10:12,scale=1:1:flags=area',
                               '-pix_fmt', 'gray', '-f', 'rawvideo', '-'], check=True, capture_output=True, timeout=300)
        bar = list(completed.stdout)
        self.assertEqual(len(bar), 72)
        # Dark pictures (well under a flash's change in luminance), so the limiter never greys the frame.
        self.assertEqual(result['safety']['greyedFrames'], 0, result['safety'])
        before, after = bar[20], bar[71]
        self.assertGreater(before - after, 30, bar)   # the bright picture, then the bar's black
        steps = [bar[at + 1] - bar[at] for at in range(23, 71)]
        # A dissolve: the bar darkens a little at a time, never in one step anywhere near the whole change.
        self.assertLess(max(-step for step in steps), (before - after) / 3, bar)
        self.assertLess(bar[47], before - (before - after) / 4, bar)   # one second in, well on its way
        self.assertGreater(bar[47], after + (before - after) / 4, bar)

    def left_means(self, path: Path) -> list[float]:
        """The mean grey of the left quarter of every decoded frame (inside the left panel)."""
        completed = retry.run([tool('ffmpeg'), '-v', 'error', '-i', str(path), '-vf', 'crop=iw/4:ih:0:0,scale=4:4:flags=area',
                               '-pix_fmt', 'gray', '-f', 'rawvideo', '-'], check=True, capture_output=True, timeout=300)
        data = completed.stdout
        return [sum(data[at:at + 16]) / 16 for at in range(0, len(data), 16)]

    def test_frames_that_cannot_be_read_refuse_the_export(self):
        page = self.open('?seed=42', init_script='''
          const read = CanvasRenderingContext2D.prototype.getImageData;
          CanvasRenderingContext2D.prototype.getImageData = function (...args) {
            if (window.refuseReads) throw new DOMException('The canvas has been tainted', 'SecurityError');
            return read.apply(this, args);
          };''')
        refused = page.evaluate('''() => { window.refuseReads = true;
          return SimvltaneaStudio.exportComposition({seconds: 1, width: 160, height: 90})
            .then(() => null, error => [error.name, error.message]); }''')
        self.assertEqual(refused, ['ExportError', UNCHECKED])


if __name__ == '__main__':
    unittest.main()
