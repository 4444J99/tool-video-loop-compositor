"""Viewer safety: the guard's GPU path for videos (issue #284).

On macOS WebKit, drawing a playing <video> into a 2D canvas that is then read, or taking a VideoFrame
from it, copies the picture out of the media pipeline and starved playback. There the guard reduces each
video to its small picture on the GPU (WebGL 2 texImage2D, mipmapped) and reads back only those small
pictures. WebKit cannot run here, so the path is forced in headless Chrome with `videoSource: 'gl'` and
held to the same limits as the other paths: flashing videos are greyed and held to three flashes a
second, no <video> is drawn into a 2D canvas and no VideoFrame is taken, the picture it measures matches
what the element path measures, and a lost WebGL context falls back to presented frames.
"""
from __future__ import annotations

import json
import unittest
from pathlib import Path

import simvltanea.browser.test_browser_studio as harness
from simvltanea import subprocess_retry as retry
from simvltanea.browser import test_browser_safety as safety

SAFETY = Path(__file__).with_name('browser.safety.js')


class VideoSourceChoiceTests(unittest.TestCase):
    def test_webkit_with_webgl2_samples_on_the_gpu_and_everything_else_keeps_its_path(self):
        script = r'''
const S = require(process.argv[1]), apple = 'Apple Computer, Inc.', google = 'Google Inc.';
const cases = [
  [{vendor: apple, gl: true, frames: true}, 'gl'],
  [{vendor: apple, gl: false, frames: true}, 'frames'],
  [{vendor: apple, gl: false, frames: false}, 'elements'],
  [{vendor: google, gl: true, frames: true}, 'frames'],
  [{vendor: '', gl: true, frames: false}, 'elements'],
  [{vendor: google, gl: true, frames: true, requested: 'gl'}, 'gl'],
  [{vendor: google, gl: false, frames: true, requested: 'gl'}, 'frames'],
  [{vendor: apple, gl: true, frames: true, requested: 'elements'}, 'elements'],
  [{vendor: apple, gl: true, frames: true, requested: 'frames'}, 'frames'],
];
process.stdout.write(JSON.stringify(cases.map(([input, expected]) => [S.videoSourceFor(input), expected])));'''
        out = retry.run(['node', '-e', script, str(SAFETY)], check=True, capture_output=True, text=True, timeout=60).stdout
        for got, expected in json.loads(out):
            self.assertEqual(got, expected)


def _patched(script: str, edits) -> str:
    """The shared flashing-videos script, also reporting the GPU path's uploads; each anchor must be found."""
    for old, new in edits:
        if script.count(old) != 1:
            raise AssertionError(f'the flashing-videos script no longer has {old!r} once')
        script = script.replace(old, new)
    return script


class GpuSafetyBrowserTests(unittest.TestCase):
    """The staged Studio in headless Chrome, through the same harness as test_browser_studio."""

    setUpClass = harness.StudioBrowserTests.__dict__['setUpClass']
    tearDownClass = harness.StudioBrowserTests.__dict__['tearDownClass']
    open = harness.StudioBrowserTests.open
    FLASHING_VIDEOS = _patched(safety.SafetyBrowserTests.FLASHING_VIDEOS, (
        ('const state = guard.state(); host.remove();',
         'const state = guard.state(), uploaded = guard.tilesUploaded, released = guard.gpu === null; host.remove();'),
        ('return {greyedAt,', 'return {uploaded, released, greyedAt,')))

    def flashing_videos(self, page, options):
        return page.evaluate('async () => { const OPTIONS = %s; %s }' % (json.dumps(options), self.FLASHING_VIDEOS))

    def test_flashing_videos_are_measured_on_the_gpu_and_never_read_back_from_the_element(self):
        result = self.flashing_videos(self.open(), {'videoSource': 'gl'})
        state = result['state']
        self.assertEqual(state['videoSource'], 'gl', result)
        self.assertTrue(state['measurable'], result)
        self.assertGreater(state['samples'], 20, result)
        self.assertEqual(result['reads'], 0, result)        # no <video> drawn into a 2D canvas
        self.assertEqual(result['frameDraws'], 0, result)   # and no VideoFrame
        self.assertEqual(result['taken'], 0, result)
        self.assertGreater(result['uploaded'], 0, result)
        # At most every video once a sample.
        self.assertLessEqual(result['uploaded'], 4 * state['samples'], result)
        self.assertTrue(result['released'], result)        # stopping lets the WebGL context go
        self.assertIsNotNone(result['greyedAt'], result)
        self.assertGreaterEqual(state['clamps'], 1, result)
        self.assertLessEqual(state['peakTransitions'], 6, result)

    def test_a_webkit_browser_with_live_reads_turned_on_chooses_the_gpu_path_by_itself(self):
        page = self.open()
        page.evaluate("() => Object.defineProperty(Navigator.prototype, 'vendor', {get: () => 'Apple Computer, Inc.', configurable: true})")
        result = self.flashing_videos(page, {'liveReads': True})
        self.assertEqual(result['state']['videoSource'], 'gl', result)
        self.assertEqual(result['reads'], 0, result)
        self.assertEqual(result['taken'], 0, result)
        self.assertGreaterEqual(result['state']['clamps'], 1, result)
        self.assertLessEqual(result['state']['peakTransitions'], 6, result)

    def test_the_gpu_measures_the_same_picture_as_the_element_and_the_same_bytes_twice(self):
        page = self.open()
        page.wait_for_function("() => [...document.querySelectorAll('#stage video')].some(video => video.readyState >= 2 && video.currentSrc)")
        result = page.evaluate(r"""async () => {
          const source = [...document.querySelectorAll('#stage video')].find(video => video.readyState >= 2 && video.currentSrc);
          const host = document.createElement('div'), layer = document.createElement('div');
          const box = document.createElement('div'), video = document.createElement('video');
          Object.assign(host.style, {position: 'fixed', inset: '0', zIndex: '-1'});
          box.className = 'loop'; Object.assign(box.style, {position: 'absolute', left: '10%', top: '5%', width: '60%', height: '80%'});
          video.muted = true; video.preload = 'auto'; video.src = source.currentSrc;
          Object.assign(video.style, {width: '100%', height: '100%', objectFit: 'cover'});
          box.append(video); layer.append(box); host.append(layer); document.body.append(host);
          await new Promise(resolve => video.readyState >= 2 ? resolve() : video.addEventListener('loadeddata', resolve, {once: true}));
          video.currentTime = Math.min(video.duration / 3, 1);
          await new Promise(resolve => video.addEventListener('seeked', resolve, {once: true}));
          const S = SimvltaneaSafety, measure = options => {
            const guard = new S.StageGuard(host, {layers: [layer], ...options});
            guard.draw(performance.now());
            const {width, height} = guard.canvas;
            const pixels = guard.context.getImageData(0, 0, width, height).data;
            const source = guard.state().videoSource; guard.stop();
            return {source, pixels: Array.from(pixels), cells: Array.from(S.cellLuminance(pixels, width, height))};
          };
          const gpu = measure({videoSource: 'gl'}), again = measure({videoSource: 'gl'}), element = measure({videoFrames: false});
          host.remove();
          const differences = gpu.cells.map((value, index) => Math.abs(value - element.cells[index]));
          const lit = gpu.cells.filter(value => value > 0).length;
          const sorted = [...differences].sort((a, b) => a - b);
          return {sources: [gpu.source, again.source, element.source], same: gpu.pixels.join() === again.pixels.join(),
            worst: sorted[sorted.length - 1], p95: sorted[Math.floor(.95 * (sorted.length - 1))],
            mean: differences.reduce((a, b) => a + b, 0) / differences.length, lit, cells: gpu.cells.length,
            delta: S.TRANSITION_DELTA};
        }""")
        self.assertEqual(result['sources'], ['gl', 'gl', 'elements'], result)
        self.assertTrue(result['same'], result)                 # same input, same bytes
        self.assertGreater(result['lit'], result['cells'] // 3, result)  # the video was drawn, not black
        # Both reduce the same frame to the same small picture; only the resampling filter differs (mipmaps
        # against the 2D canvas's), and most where a cell straddles a sharp edge of the frame. Overall they agree
        # closely, and no cell differs by as much as one transition, so the path cannot make or hide one.
        self.assertLess(result['mean'], .01, result)
        self.assertLess(result['p95'], .02, result)
        self.assertLess(result['worst'], result['delta'], result)

    def test_a_sample_never_waits_on_the_gpu_and_measures_once_the_read_arrives(self):
        page = self.open()
        result = page.evaluate(r"""async () => {
          const host = document.createElement('div'), layer = document.createElement('div'), box = document.createElement('div');
          const canvas = document.createElement('canvas'), video = document.createElement('video');
          Object.assign(host.style, {position: 'fixed', inset: '0', zIndex: '-1'});
          box.className = 'loop'; Object.assign(box.style, {position: 'absolute', inset: '0'});
          canvas.width = 64; canvas.height = 48; canvas.getContext('2d').fillStyle = '#fff';
          canvas.getContext('2d').fillRect(0, 0, 64, 48);
          video.muted = true; video.srcObject = canvas.captureStream(30); Object.assign(video.style, {width: '100%', height: '100%'});
          box.append(video); layer.append(box); host.append(layer); document.body.append(host);
          await video.play();
          await new Promise(resolve => { const wait = () => video.readyState >= 2 ? resolve() : setTimeout(wait, 20); wait(); });
          const S = SimvltaneaSafety, guard = new S.StageGuard(host, {layers: [layer], videoSource: 'gl'});
          // The GPU is made to report every read as unfinished; a sample must not wait for it.
          let finished = false; guard.gpu.ready = () => finished;
          const log = [];
          const step = now => { guard.sample(now); log.push({now, samples: guard.samples, pending: Boolean(guard.pending)}); };
          const wait = ms => new Promise(resolve => setTimeout(resolve, ms));  // the live video moves on
          step(1000);                        // begins a read, measures nothing yet
          step(1016); step(1050);            // the read has not arrived: still nothing measured, no new read
          finished = true; await wait(100);
          step(1066);                        // arrived: measured now, and the next read begins on the same frame
          const afterArrival = guard.samples, nextBegun = Boolean(guard.pending), uploads = guard.gpu.uploads;
          finished = false;                  // the next read never reports finished
          step(1066 + S.GPU_WAIT_MS - 1);    // still waiting
          const beforeBackstop = guard.samples;
          step(1066 + S.GPU_WAIT_MS);        // the reader waits for the GPU once GPU_WAIT_MS has passed
          const state = guard.state();
          // Animation frames at 30 Hz: every frame measures the read begun on the frame before and begins the next.
          const before = {samples: guard.samples, uploads: guard.gpu.uploads};
          finished = true;
          let t = 2000;
          for (let frame = 0; frame < 6; frame++) { await wait(40); step(t); t += 1000 / 30; }
          const at30 = {samples: guard.samples - before.samples, uploads: guard.gpu.uploads - before.uploads};
          guard.stop(); host.remove();
          return {log, afterArrival, nextBegun, uploads, beforeBackstop, state, at30, limit: S.GPU_WAIT_MS};
        }""")
        log = result['log']
        self.assertEqual(result['limit'], 100)
        self.assertEqual([entry['samples'] for entry in log[:3]], [0, 0, 0], result)
        self.assertEqual([entry['pending'] for entry in log[:3]], [True, True, True], result)
        self.assertEqual(result['afterArrival'], 1, result)
        self.assertTrue(result['nextBegun'], result)
        self.assertEqual(result['uploads'], 2, result)
        self.assertEqual(result['beforeBackstop'], 1, result)
        self.assertGreaterEqual(result['state']['samples'], 2, result)
        # Sampling keeps the animation frame rate: six 30 Hz frames, six uploads, a measurement on each but the
        # first (whose read was begun on that frame) or on all six (the backstop's read is measured on the first).
        self.assertEqual(result['at30']['uploads'], 6, result)
        self.assertIn(result['at30']['samples'], (5, 6), result)
        self.assertEqual(result['state']['videoSource'], 'gl', result)
        self.assertTrue(result['state']['measurable'], result)

    def test_the_gpu_keeps_a_videos_transparency_as_the_2d_canvas_does(self):
        page = self.open()
        result = page.evaluate(r"""() => {
          // A source whose left half is white at half opacity and right half fully transparent.
          const source = document.createElement('canvas'); source.width = 64; source.height = 32;
          const paint = source.getContext('2d');
          paint.fillStyle = 'rgba(255, 255, 255, 0.5)'; paint.fillRect(0, 0, 32, 32);
          const reader = new SimvltaneaSafety.VideoTileReader();
          const [tile] = reader.read([{media: source, natural: [64, 32], w: 8, h: 4, crop: [0, 0, 64, 32]}]);
          reader.release();
          const at = (x, y) => Array.from(tile.slice((y * 8 + x) * 4, (y * 8 + x) * 4 + 4));
          return {left: at(1, 1), right: at(6, 2)};
        }""")
        red, green, blue, alpha = result['left']
        self.assertTrue(all(value >= 250 for value in (red, green, blue)), result)  # white, not darkened
        self.assertLessEqual(abs(alpha - 128), 2, result)                          # half opacity kept
        self.assertEqual(result['right'][3], 0, result)                             # transparent stays transparent

    def test_a_read_that_arrives_later_is_measured_with_the_scene_shown_when_it_began(self):
        page = self.open()
        result = page.evaluate(r"""async () => {
          // A canvas panel on the left and a playing video on the right.
          const host = document.createElement('div'), layer = document.createElement('div');
          Object.assign(host.style, {position: 'fixed', inset: '0', zIndex: '-1'});
          const left = document.createElement('div'), right = document.createElement('div');
          left.className = right.className = 'loop';
          Object.assign(left.style, {position: 'absolute', left: '0', top: '0', width: '50%', height: '100%'});
          Object.assign(right.style, {position: 'absolute', left: '50%', top: '0', width: '50%', height: '100%'});
          const panel = document.createElement('canvas'); panel.width = 32; panel.height = 32;
          Object.assign(panel.style, {width: '100%', height: '100%'});
          const feed = document.createElement('canvas'); feed.width = 32; feed.height = 32;
          feed.getContext('2d').fillStyle = '#808080'; feed.getContext('2d').fillRect(0, 0, 32, 32);
          const video = document.createElement('video'); video.muted = true; video.srcObject = feed.captureStream(30);
          Object.assign(video.style, {width: '100%', height: '100%'});
          left.append(panel); right.append(video); layer.append(left, right); host.append(layer); document.body.append(host);
          await video.play();
          await new Promise(resolve => { const wait = () => video.readyState >= 2 ? resolve() : setTimeout(wait, 20); wait(); });
          const paint = colour => { const c = panel.getContext('2d'); c.fillStyle = colour; c.fillRect(0, 0, 32, 32); };
          const guard = new SimvltaneaSafety.StageGuard(host, {layers: [layer], videoSource: 'gl'});
          let finished = false; guard.gpu.ready = () => finished;
          // What the limiter is given, per measurement.
          const seen = [], observe = guard.limiter.observe.bind(guard.limiter);
          guard.limiter.observe = (t, rgba, w, h) => { seen.push({t, rgba: Uint8ClampedArray.from(rgba), w}); return observe(t, rgba, w, h); };
          paint('#ffffff');
          guard.sample(1000);                       // the read begins while the panel is white
          const begun = Boolean(guard.pending);
          paint('#000000');                         // the panel turns black before the read arrives
          finished = true;
          guard.sample(1016);                       // arrived: measured (a newer sample may follow on the same frame)
          const {width, height} = guard.canvas, first = seen[0], pixels = first.rgba;
          const at = (x, y) => Array.from(pixels.slice((y * width + x) * 4, (y * width + x) * 4 + 3));
          const result = {begun, at: first.t, times: seen.map(entry => entry.t), panel: at(Math.floor(width / 4), Math.floor(height / 2)),
            video: at(Math.floor(3 * width / 4), Math.floor(height / 2))};
          guard.stop(); host.remove();
          return result;
        }""")
        self.assertTrue(result['begun'], result)
        # The read begun at 1000 is measured first, at the time its scene was shown; any newer picture measured
        # on the same frame comes after it, so no two observations share a time.
        self.assertEqual(result['at'], 1000, result)
        self.assertEqual(result['times'], sorted(set(result['times'])), result)
        # The panel as it was when the videos were uploaded (white), not as it is when the read arrived (black).
        self.assertTrue(all(value >= 250 for value in result['panel']), result)
        self.assertTrue(all(100 <= value <= 156 for value in result['video']), result)  # the grey video

    def test_a_tile_keeps_the_source_its_video_played_when_it_was_uploaded(self):
        page = self.open()
        result = page.evaluate(r"""() => {
          const host = document.createElement('div'), layer = document.createElement('div');
          const guard = new SimvltaneaSafety.StageGuard(host, {layers: [layer], videoSource: 'gl'});
          const video = document.createElement('video'); video.src = 'data:video/mp4;base64,AAAA';
          const part = {media: video, natural: [8, 8], w: 2, h: 2};
          // Uploaded while it played source A; it plays B by the time the read arrives.
          guard.keepTiles([{part, tile: undefined, time: 0, source: 'A'}], [new Uint8ClampedArray(16)], 0);
          const tile = guard.tiles.get(video);
          guard.stop();
          return {source: tile.source, now: video.currentSrc || video.src};
        }""")
        self.assertEqual(result['source'], 'A', result)
        self.assertNotEqual(result['now'], 'A', result)

    def test_a_lost_webgl_context_falls_back_to_presented_frames_and_keeps_measuring(self):
        page = self.open()
        result = page.evaluate(r"""async () => {
          const host = document.createElement('div'), layer = document.createElement('div'), box = document.createElement('div');
          const canvas = document.createElement('canvas'), video = document.createElement('video');
          Object.assign(host.style, {position: 'fixed', inset: '0', zIndex: '-1'});
          box.className = 'loop'; Object.assign(box.style, {position: 'absolute', inset: '0'});
          canvas.width = 64; canvas.height = 48;
          video.muted = true; video.srcObject = canvas.captureStream(30); Object.assign(video.style, {width: '100%', height: '100%'});
          box.append(video); layer.append(box); host.append(layer); document.body.append(host);
          let flashing = true; const began = performance.now();
          (function paint(now) {
            if (!flashing) return;
            const context = canvas.getContext('2d');
            context.fillStyle = Math.floor((now - began) / 50) % 2 ? '#fff' : '#000'; context.fillRect(0, 0, 64, 48);
            requestAnimationFrame(paint);
          })(began);
          await video.play();
          await new Promise(resolve => { const wait = () => video.readyState >= 2 ? resolve() : setTimeout(wait, 20); wait(); });
          const guard = new SimvltaneaSafety.StageGuard(host, {layers: [layer], videoSource: 'gl'});
          guard.start();
          await new Promise(resolve => setTimeout(resolve, 300));
          const before = {source: guard.state().videoSource, uploaded: guard.tilesUploaded};
          guard.gpu.gl.getExtension('WEBGL_lose_context').loseContext();
          await new Promise(resolve => setTimeout(resolve, 200));
          const samples = guard.samples;
          await new Promise(resolve => setTimeout(resolve, 1500));
          flashing = false;
          const state = guard.state(), taken = guard.framesTaken; guard.stop(); host.remove();
          return {before, state, taken, samples};
        }""")
        self.assertEqual(result['before']['source'], 'gl', result)
        self.assertGreater(result['before']['uploaded'], 0, result)
        self.assertEqual(result['state']['videoSource'], 'frames', result)
        self.assertTrue(result['state']['measurable'], result)
        self.assertGreater(result['state']['samples'], result['samples'] + 20, result)
        self.assertGreater(result['taken'], 0, result)
        self.assertGreaterEqual(result['state']['clamps'], 1, result)
        self.assertLessEqual(result['state']['peakTransitions'], 6, result)


if __name__ == '__main__':
    unittest.main()
