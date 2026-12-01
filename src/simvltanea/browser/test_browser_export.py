"""Executed proofs for the studio's video export (browser.export.js and its studio wiring).

The pure helpers run under Node: request limits, seeded phases, plan sampling against a plan compiled
by browser.compiler.js, whole-pixel cells with the live bleed and rounded corners, framing, panning,
voices already sounding at the starting phase, the two-input summing ladder and the
WebM writer, whose output is walked element by element here. The pipeline then runs headless in the
installed Chrome on the staged studio at a small size (160 x 90 and 640 x 360, one to three seconds):
FFmpeg must read a VP8 + Opus WebM of the requested size and length, with audible sound; the same
composition and seed must give the same bytes in the same page and after a reload; the dialog must
show progress and offer the file; and a browser without WebCodecs must be told so in one sentence.
Every input is synthetic (built-in drawings, or FFmpeg test clips under var/work); outputs stay there.

Requires Python Playwright, an installed Chrome/Chromium with H.264 decoding, FFmpeg/ffprobe and
Node.js. Missing tools fail; nothing skips.
"""
from __future__ import annotations

import base64
import functools
import http.server
import json
import re
import shutil
import struct
import threading
import unittest
from pathlib import Path

from simvltanea import subprocess_retry as retry
from simvltanea.browser import stage_studio
from simvltanea.browser.browser_runtime import HERE
from simvltanea.browser.silent_browser import init_script as silent_init_script, silent_launch
from simvltanea.browser.test_browser_runtime import browser_executable
from simvltanea.browser.test_browser_studio import LOOPS, QuietHandler, prepare_fixtures, tool
from simvltanea.paths import WORK_DIR

EXPORT_JS = HERE / 'browser.export.js'
COMPILER_JS = HERE / 'browser.compiler.js'
ROOT = WORK_DIR / 'browser-export'
SITE = ROOT / 'site'
OUTPUT = ROOT / 'output'
SUBPATH = 'studio'


def node(script: str, payload=None, extra=()) -> object:
    completed = retry.run([tool('node'), '-e', script, str(EXPORT_JS), str(COMPILER_JS), *extra],
                          input=json.dumps(payload), capture_output=True, text=True, timeout=120)
    if completed.returncode:
        raise AssertionError(completed.stderr)
    return json.loads(completed.stdout)


def ffprobe(path: Path) -> dict:
    completed = retry.run([tool('ffprobe'), '-v', 'error', '-count_frames', '-show_entries',
                           'stream=codec_type,codec_name,width,height,channels,sample_rate,nb_read_frames:'
                           'format=duration,format_name', '-of', 'json', str(path)],
                          check=True, capture_output=True, text=True, timeout=120)
    return json.loads(completed.stdout)


def decode_errors(path: Path) -> str:
    completed = retry.run([tool('ffmpeg'), '-v', 'error', '-i', str(path), '-f', 'null', '-'],
                          capture_output=True, text=True, timeout=120)
    return completed.stderr.strip() if completed.returncode == 0 else f'exit {completed.returncode}: {completed.stderr}'


def max_volume(path: Path) -> float:
    completed = retry.run([tool('ffmpeg'), '-v', 'info', '-i', str(path), '-vn', '-af', 'volumedetect', '-f', 'null', '-'],
                          check=True, capture_output=True, text=True, timeout=120)
    found = re.search(r'max_volume: (-?[\d.]+|-inf) dB', completed.stderr)
    assert found, completed.stderr
    return float('-inf') if found.group(1) == '-inf' else float(found.group(1))


# ---- A small EBML reader, enough to check the WebM writer's structure -----------------------------

def read_vint(data: bytes, at: int, keep_marker: bool) -> tuple[int, int]:
    first = data[at]
    length = 1
    while length <= 8 and not first & (0x80 >> (length - 1)):
        length += 1
    if length > 8:
        raise ValueError(f'bad vint at {at}')
    value = first if keep_marker else first & (0xff >> length)
    for byte in data[at + 1:at + length]:
        value = (value << 8) | byte
    return value, length


def elements(data: bytes, start: int, end: int) -> list[tuple[int, int, int]]:
    """(id, body start, body end) of each element in data[start:end]; sizes must nest exactly."""
    found, at = [], start
    while at < end:
        element_id, id_length = read_vint(data, at, True)
        size, size_length = read_vint(data, at + id_length, False)
        body = at + id_length + size_length
        if body + size > end:
            raise ValueError(f'element {element_id:#x} at {at} overruns its parent')
        found.append((element_id, body, body + size))
        at = body + size
    return found


def child(data: bytes, parent: tuple[int, int, int], element_id: int) -> list[tuple[int, int, int]]:
    return [item for item in elements(data, parent[1], parent[2]) if item[0] == element_id]


def uint(data: bytes, item: tuple[int, int, int]) -> int:
    return int.from_bytes(data[item[1]:item[2]], 'big')


class ExportHelperTests(unittest.TestCase):
    """The pure helpers, under Node."""

    def test_requests_are_checked_with_one_plain_sentence(self):
        result = node(r'''
const E = require(process.argv[1]);
const attempt = request => { try { return E.exportRequest(request); } catch (error) { return {error: error.message, name: error.name}; } };
console.log(JSON.stringify({
  ok: attempt({seconds: 2, width: 160, height: 90}), portrait: attempt({seconds: 300, width: 360, height: 640}),
  zero: attempt({seconds: 0, width: 160, height: 90}), long: attempt({seconds: 301, width: 160, height: 90}),
  fraction: attempt({seconds: 1.5, width: 160, height: 90}), odd: attempt({seconds: 2, width: 161, height: 90}),
  small: attempt({seconds: 2, width: 62, height: 90}), large: attempt({seconds: 2, width: 160, height: 3842}),
  sizes: ['landscape', 'portrait'].map(shape => E.sizeChoices(shape)),
}));''')
        self.assertEqual(result['ok'], {'seconds': 2, 'width': 160, 'height': 90, 'fps': 24, 'frames': 48,
                                        'orientation': 'landscape'})
        self.assertEqual(result['portrait']['orientation'], 'portrait')
        self.assertEqual(result['portrait']['frames'], 7200)
        for key in ('zero', 'long', 'fraction'):
            self.assertEqual(result[key], {'error': 'Choose a length of 1 to 300 whole seconds.', 'name': 'ExportError'})
        self.assertEqual(result['odd']['error'], 'The width must be an even number of pixels from 64 to 3840.')
        self.assertEqual(result['small']['error'], 'The width must be an even number of pixels from 64 to 3840.')
        self.assertEqual(result['large']['error'], 'The height must be an even number of pixels from 64 to 3840.')
        landscape, portrait = result['sizes']
        self.assertEqual([(size['width'], size['height']) for size in landscape], [(640, 360), (1280, 720), (1920, 1080)])
        self.assertEqual([(size['width'], size['height']) for size in portrait], [(360, 640), (720, 1280), (1080, 1920)])

    def test_seeded_offsets_are_repeatable_whole_frames_inside_each_loop(self):
        result = node(r'''
const E = require(process.argv[1]);
const frames = [6, 29, 30, 126, 72];
console.log(JSON.stringify({a: E.exportOffsets(7, frames), b: E.exportOffsets(7, frames), c: E.exportOffsets(8, frames),
  refused: (() => { try { E.exportOffsets(1, [0]); return null; } catch (error) { return error.message; } })()}));''')
        self.assertEqual(result['a'], result['b'])
        self.assertNotEqual(result['a'], result['c'])
        for offset, frames in zip(result['a'], [6, 29, 30, 126, 72]):
            numerator, denominator = map(int, offset.split('/'))
            self.assertEqual(denominator, 24)
            self.assertTrue(0 <= numerator < frames)
        self.assertEqual(result['refused'], 'Every loop needs at least one whole frame.')

    def test_plan_sampling_follows_spans_wraps_and_slices(self):
        result = node(r'''
const E = require(process.argv[1]), C = require(process.argv[2]);
const sources = [{id: 'a', path: 'media/a.mp4', sha256: 'a'.repeat(64), duration: '1'},
                 {id: 'b', path: 'media/b.mp4', sha256: 'b'.repeat(64), duration: '3/2'}];
const layouts = C.stripsLayouts(2);
const bound = C.bindLayouts(layouts, ['loop-1', 'loop-2']);
const plan = C.compile({sources, frames: 72, fps: 24, seed: 9, layouts: bound, slice: C.stripsSlice(2),
  loops: [{id: 'loop-1', source: 'a', offset: '12/24'}, {id: 'loop-2', source: 'b', offset: '0/24'}]});
const at = frame => E.sampleFrame(plan, frame).map(item => [item.source, +item.time.toFixed(6), item.slice !== null]);
console.log(JSON.stringify({f0: at(0), f11: at(11), f12: at(12), f36: at(36), f71: at(71),
  segments: plan.tracks.map(track => E.trackSegments(plan, track)),
  boxes: E.cellBoxes(plan.layout_keyframes[0].layouts.landscape, 161, 90),
  portrait: E.cellBoxes(plan.layout_keyframes[0].layouts.portrait, 90, 161),
  pans: plan.layout_keyframes[0].layouts.landscape.cells.map(cell => [E.panFor(cell, 'landscape'), E.panFor(cell, 'portrait')])}));''')
        # loop-1 starts half way through its 1 s source and wraps at frame 12.
        self.assertEqual(result['f0'], [['a', 0.5, True], ['b', 0, True]])
        self.assertEqual(result['f11'][0], ['a', round(0.5 + 11 / 24, 6), True])
        self.assertEqual(result['f12'][0], ['a', 0, True])
        # Frame 36: loop-1 at 0.5 + 1.5 = 2 s wraps to 0; loop-2 at 1.5 s wraps to 0.
        self.assertEqual(result['f36'], [['a', 0, True], ['b', 0, True]])
        self.assertEqual(result['f71'][1], ['b', round(71 / 24 - 1.5, 6), True])
        segments = result['segments']
        self.assertEqual([(s['start'], s['end'], s['offset']) for s in segments[0]],
                         [(0, 0.5, 0.5), (0.5, 1.5, 0), (1.5, 2.5, 0), (2.5, 3, 0)])
        self.assertEqual([(s['start'], s['end'], s['offset']) for s in segments[1]], [(0, 1.5, 0), (1.5, 3, 0)])
        # Whole-pixel cells tile the canvas: shared edges agree and nothing is left uncovered.
        boxes = sorted(result['boxes'], key=lambda box: box['x'])
        self.assertEqual(boxes[0]['x'], 0)
        self.assertEqual(boxes[0]['x'] + boxes[0]['w'], boxes[1]['x'])
        self.assertEqual(boxes[1]['x'] + boxes[1]['w'], 161)
        self.assertTrue(all(box['y'] == 0 and box['h'] == 90 for box in boxes))
        rows = sorted(result['portrait'], key=lambda box: box['y'])
        self.assertEqual(rows[0]['y'] + rows[0]['h'], rows[1]['y'])
        self.assertEqual(rows[1]['y'] + rows[1]['h'], 161)
        self.assertEqual(sorted(pan for pan, _ in result['pans']), [-0.5, 0.5])
        self.assertEqual([portrait for _, portrait in result['pans']], [0, 0])

    def test_placement_fits_the_slice_window_like_the_live_studio(self):
        result = node(r'''
const E = require(process.argv[1]);
const layout = {cells: []}, box = {x: 10, y: 0, w: 100, h: 50};
const cover = E.placement({rect: ['0', '0', '1', '1'], fit: 'cover', focal: ['1/2', '1/2']}, box, layout, 'landscape', 200, 200);
const contain = E.placement({rect: ['0', '0', '1', '1'], fit: 'contain', focal: ['0', '1/2']}, box, layout, 'landscape', 200, 200);
const slice = E.placement({rect: ['0', '0', '1', '1'], fit: 'cover', focal: ['1/2', '1/2']}, box, layout, 'landscape', 200, 100,
  [0.25, 0.5, 0.5, 0.5]);
const jitterLayout = {presentation: {lateral_jitter: '1/10'}, cells: []};
const jitter = E.placement({rect: ['0', '0', '1/2', '1'], fit: 'cover', focal: ['1/2', '1/2'], lateral_offset: '1/20'},
  {x: 0, y: 0, w: 50, h: 100}, jitterLayout, 'landscape', 100, 100);
console.log(JSON.stringify({cover, contain, slice, jitter,
  overlap: E.intersect({x: 0, y: 0, w: 10, h: 10}, {x: 5, y: 5, w: 10, h: 10}), apart: E.intersect({x: 0, y: 0, w: 1, h: 1}, {x: 2, y: 2, w: 1, h: 1})}));''')
        # Cover: a square source fills the 100 x 50 box by width, centred vertically.
        self.assertEqual(result['cover']['draw'], {'x': 10, 'y': -25, 'w': 100, 'h': 100})
        # Contain: the whole source fits by height, pinned left by the focal point.
        self.assertEqual(result['contain']['draw'], {'x': 10, 'y': 0, 'w': 50, 'h': 50})
        self.assertEqual(result['contain']['window'], {'x': 10, 'y': 0, 'w': 50, 'h': 50})
        # A 100 x 50 window at (50, 50) of a 200 x 100 source fills the box exactly at scale 1.
        self.assertEqual(result['slice']['scale'], 1)
        self.assertEqual(result['slice']['draw'], {'x': 10 - 50, 'y': -50, 'w': 200, 'h': 100})
        self.assertEqual(result['slice']['window'], {'x': 10, 'y': 0, 'w': 100, 'h': 50})
        # Jitter overscans a half-width strip along y (it spans the full height), shifted by the offset.
        jitter = result['jitter']['window']
        self.assertAlmostEqual(jitter['h'], 120)
        self.assertAlmostEqual(jitter['y'], (0.05 - 0.1) * 100)
        self.assertEqual(result['overlap'], {'x': 5, 'y': 5, 'w': 5, 'h': 5})
        self.assertIsNone(result['apart'])

    def test_presented_cells_carry_the_live_bleed_and_rounded_corners(self):
        layout_file = HERE.parents[2] / 'fixtures' / 'layouts' / 'valid' / 'grid-4-bleed-pair.json'
        result = node(r'''
const E = require(process.argv[1]), live = require(process.argv[1].replace('browser.export.js', 'browser.live.js'));
const pair = JSON.parse(require('fs').readFileSync(process.argv[3], 'utf8')), layout = pair.landscape;
console.log(JSON.stringify({live: E.presentedCells(layout, 400, 200, live.rasterLayout(layout, 400, 200, 1)),
  plain: E.presentedCells(layout, 400, 200)}));''', extra=[str(layout_file)])
        plain = [(cell['box']['x'], cell['box']['y'], cell['box']['w'], cell['box']['h']) for cell in result['plain']]
        self.assertEqual(plain, [(0, 0, 200, 100), (200, 0, 200, 100), (0, 100, 200, 100), (200, 100, 200, 100)])
        self.assertTrue(all(cell['radii'] == [0, 0, 0, 0] for cell in result['plain']))
        cells = result['live']
        self.assertEqual([cell['cell']['loop'] for cell in cells], ['loop-1', 'loop-2', 'loop-3', 'loop-4'])
        # The first cell bleeds under its later neighbours and is not rounded; it is painted first.
        first = cells[0]['box']
        self.assertEqual((first['x'], first['y']), (0, 0))
        self.assertGreater(first['w'], 200)
        self.assertGreater(first['h'], 100)
        self.assertEqual(cells[0]['radii'], [0, 0, 0, 0])
        # A later cell is rounded on the sides it shares with earlier cells, at the live radius.
        self.assertTrue(any(radius > 0 for radius in cells[3]['radii']), cells[3])
        self.assertEqual(cells[3]['radii'][0], max(cells[3]['radii']))

    def test_a_voice_sounding_before_the_starting_phase_is_kept(self):
        result = node(r'''
const fs = require('fs'), source = fs.readFileSync(process.argv[1].replace('browser.export.js', 'browser.studio.js'), 'utf8');
const extract = (start, end) => { const at = source.indexOf(start), until = source.indexOf(end, at); return source.slice(at, until); };
const voices = extract('  const VOICES = {', '\n  };\n') + '\n  };\n';
const helpers = extract('  function voiceLength(item) {', '  async function exportComposition');
const sung = [];
const run = Function('sung', `const sing = (context, out, event, when, period) => sung.push([event.type, +when.toFixed(6)]);
  ${voices}\n${helpers}\nreturn {voiceLength, builtinVoice};`);
const {voiceLength, builtinVoice} = run(sung);
const drift = {name: 'drift', quantized: {seconds: 4}};
const voice = builtinVoice(drift), out = () => ({});
// A loop that starts 2.875 s into its 4 s cycle: its pad began 2.875 s before the export starts.
voice(null, out, {offset: 2.875, start: 5.2, end: 6.2, rate: 1, lead: 5.2});
const first = sung.splice(0);
// A later segment (after a wrap) has no lead: only onsets inside it.
voice(null, out, {offset: 0, start: 6.325, end: 10.325, rate: 1, lead: 0});
console.log(JSON.stringify({length: voiceLength(drift), first, later: sung}));''')
        self.assertAlmostEqual(result['length'], 5.2)
        self.assertEqual(result['first'], [['pad', 2.325]])  # 5.2 - 2.875: inside the render's lead-in
        self.assertEqual(result['later'], [['pad', 6.325]])

    def test_summing_ladder_never_gives_a_node_more_than_two_inputs(self):
        result = node(r'''
const E = require(process.argv[1]);
const inputs = new Map();
const context = {createGain() { const node = {connect(target) { inputs.set(target, (inputs.get(target) || 0) + 1); }}; return node; }};
const sink = {name: 'sink'}, add = E.ladder(context, sink);
for (let index = 0; index < 50; index++) { const rung = add(); inputs.set(rung, (inputs.get(rung) || 0) + 1); }
console.log(JSON.stringify({max: Math.max(...inputs.values()), sink: inputs.get(sink), nodes: inputs.size}));''')
        self.assertEqual(result, {'max': 2, 'sink': 1, 'nodes': 51})

    def test_webm_writer_nests_every_element_and_indexes_every_key_frame(self):
        result = node(r'''
const E = require(process.argv[1]);
const chunk = (timestamp, key, size, fill) => ({timestamp, duration: 41667, key, data: new Uint8Array(size).fill(fill)});
const video = Array.from({length: 120}, (_, frame) => chunk(Math.round(frame * 1e6 / 24), frame % 48 === 0, 300 + frame, 1));
const audio = Array.from({length: 250}, (_, index) => chunk(index * 20000, true, 40, 2));
const bytes = E.writeWebM({width: 160, height: 90, videoCodec: 'V_VP8', video, audio, audioCodecPrivate: E.opusHead(312),
  audioCodecDelayUs: 6500, durationUs: 5e6});
const again = E.writeWebM({width: 160, height: 90, videoCodec: 'V_VP8', video, audio, audioCodecPrivate: E.opusHead(312),
  audioCodecDelayUs: 6500, durationUs: 5e6});
console.log(JSON.stringify({bytes: Buffer.from(bytes).toString('base64'), same: Buffer.compare(Buffer.from(bytes), Buffer.from(again)) === 0,
  name: E.exportFileName(4294967295, 160, 90, 5)}));''')
        self.assertTrue(result['same'])
        self.assertEqual(result['name'], 'simvltanea-4294967295-160x90-5s.webm')
        data = base64.b64decode(result['bytes'])
        top = elements(data, 0, len(data))
        self.assertEqual([item[0] for item in top], [0x1a45dfa3, 0x18538067])
        header, segment = top
        self.assertEqual(data[child(data, header, 0x4282)[0][1]:child(data, header, 0x4282)[0][2]], b'webm')
        self.assertEqual(segment[2], len(data))
        level1 = elements(data, segment[1], segment[2])
        ids = [item[0] for item in level1]
        self.assertEqual(ids[:3], [0x114d9b74, 0x1549a966, 0x1654ae6b])
        self.assertEqual(ids[-1], 0x1c53bb6b)
        clusters = [item for item in level1 if item[0] == 0x1f43b675]
        self.assertEqual(len(clusters), 3)  # one per key frame, every two seconds
        # SeekHead positions point at the elements they name.
        for seek in child(data, level1[0], 0x4dbb):
            target_id = int.from_bytes(data[child(data, seek, 0x53ab)[0][1]:child(data, seek, 0x53ab)[0][2]], 'big')
            position = uint(data, child(data, seek, 0x53ac)[0])
            self.assertEqual(read_vint(data, segment[1] + position, True)[0], target_id)
        # Every cue names a cluster at its time.
        cues = child(data, level1[-1], 0xbb)
        self.assertEqual([uint(data, child(data, cue, 0xb3)[0]) for cue in cues], [0, 2000, 4000])
        for cue, cluster in zip(cues, clusters):
            position = uint(data, child(data, child(data, cue, 0xb7)[0], 0xf1)[0])
            self.assertEqual(read_vint(data, segment[1] + position, True)[0], 0x1f43b675)
            self.assertEqual(uint(data, child(data, cluster, 0xe7)[0]), uint(data, child(data, cue, 0xb3)[0]))
        # Blocks: 120 video and 250 audio, in time order, the first block of each cluster a video key frame.
        counts = {1: 0, 2: 0}
        last_time = -1
        for cluster in clusters:
            cluster_time = uint(data, child(data, cluster, 0xe7)[0])
            blocks = child(data, cluster, 0xa3)
            first_track = data[blocks[0][1]] & 0x7f
            self.assertEqual((first_track, data[blocks[0][1] + 3] & 0x80), (1, 0x80))
            for block in blocks:
                track = data[block[1]] & 0x7f
                relative = struct.unpack('>h', data[block[1] + 1:block[1] + 3])[0]
                self.assertGreaterEqual(cluster_time + relative, last_time)
                last_time = cluster_time + relative
                counts[track] += 1
        self.assertEqual(counts, {1: 120, 2: 250})
        tracks = child(data, level1[2], 0xae)
        codec = [data[child(data, track, 0x86)[0][1]:child(data, track, 0x86)[0][2]] for track in tracks]
        self.assertEqual(codec, [b'V_VP8', b'A_OPUS'])
        private = child(data, tracks[1], 0x63a2)[0]
        self.assertEqual(data[private[1]:private[1] + 8], b'OpusHead')
        self.assertEqual(uint(data, child(data, tracks[1], 0x56aa)[0]), 6500000)


class ExportBrowserTests(unittest.TestCase):
    """The staged studio exports headless at a small size."""

    @classmethod
    def setUpClass(cls):
        from playwright.sync_api import sync_playwright
        cls.fixtures = prepare_fixtures()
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

    def export(self, page, name, seconds=2, width=160, height=90):
        """Export through the studio's API; returns (path, sha256, the page's snapshot of the composition)."""
        result = page.evaluate('''async ([seconds, width, height]) => {
          const r = await SimvltaneaStudio.exportComposition({seconds, width, height});
          const bytes = new Uint8Array(await r.blob.arrayBuffer());
          let text = ''; for (let at = 0; at < bytes.length; at += 32768) text += String.fromCharCode(...bytes.subarray(at, at + 32768));
          const s = SimvltaneaStudio.snapshot();
          return {name: r.name, sha256: r.sha256, seed: r.seed, bytes: btoa(text), selection: s.selection, family: s.family};
        }''', [seconds, width, height])
        path = OUTPUT / name
        path.write_bytes(base64.b64decode(result['bytes']))
        return path, result

    def assert_video(self, path, seconds, width, height):
        facts = ffprobe(path)
        self.assertEqual(facts['format']['format_name'], 'matroska,webm')
        self.assertAlmostEqual(float(facts['format']['duration']), seconds, delta=0.05)
        video = [stream for stream in facts['streams'] if stream['codec_type'] == 'video']
        audio = [stream for stream in facts['streams'] if stream['codec_type'] == 'audio']
        self.assertEqual(len(video), 1)
        self.assertEqual(len(audio), 1)
        self.assertEqual((video[0]['codec_name'], video[0]['width'], video[0]['height']), ('vp8', width, height))
        self.assertEqual(int(video[0]['nb_read_frames']), seconds * 24)
        self.assertEqual((audio[0]['codec_name'], int(audio[0]['sample_rate']), audio[0]['channels']), ('opus', 48000, 2))
        self.assertEqual(decode_errors(path), '')

    def test_builtin_composition_exports_with_sound_and_the_same_bytes_every_time(self):
        page = self.open('?seed=42')
        first, result = self.export(page, 'builtin-a.webm')
        self.assertEqual(result['name'], 'simvltanea-42-160x90-2s.webm')
        self.assert_video(first, 2, 160, 90)
        self.assertGreater(max_volume(first), -50, 'the generated voices must be audible in the export')
        _, again = self.export(page, 'builtin-b.webm')
        self.assertEqual(again['sha256'], result['sha256'], 'the same composition and seed must give the same bytes')
        # A fresh load of the same seed rolls the same composition, and the export is byte-identical.
        reloaded = self.open('?seed=42')
        _, fresh = self.export(reloaded, 'builtin-c.webm')
        self.assertEqual((fresh['selection'], fresh['family']), (result['selection'], result['family']))
        self.assertEqual(fresh['sha256'], result['sha256'])
        _, other = self.export(self.open('?seed=43'), 'builtin-d.webm')
        self.assertNotEqual(other['sha256'], result['sha256'])

    def test_own_videos_export_their_own_sound_and_portrait_shape(self):
        page = self.open('?seed=7')
        paths = [str(self.fixtures[name]) for name, _, _ in LOOPS[:3]]
        page.set_input_files('#files', paths)
        page.wait_for_function('() => { const s = SimvltaneaStudio.snapshot(); return s.source === "own" && !s.busy && '
                               's.loops.length === 3 && s.selection.length >= 1; }', timeout=60000)
        path, result = self.export(page, 'own-a.webm', seconds=3, width=90, height=160)
        self.assert_video(path, 3, 90, 160)
        # The fixtures carry a 330 Hz tone; at about 1/sqrt(N) per loop it is well above silence.
        self.assertGreater(max_volume(path), -30)
        _, again = self.export(page, 'own-b.webm', seconds=3, width=90, height=160)
        self.assertEqual(again['sha256'], result['sha256'])

    def test_a_layout_file_with_rounded_bleeding_cells_exports(self):
        page = self.open('?seed=9')
        layout_file = HERE.parents[2] / 'fixtures' / 'layouts' / 'valid' / 'grid-4-bleed-pair.json'
        page.set_input_files('#files', [str(self.fixtures[name]) for name, _, _ in LOOPS[:4]] + [str(layout_file)])
        page.wait_for_function('() => { const s = SimvltaneaStudio.snapshot(); return s.source === "own" && !s.busy && '
                               's.loops.length === 4 && s.layoutFile !== null; }', timeout=60000)
        if page.evaluate('SimvltaneaStudio.snapshot().family') != 'file':
            page.keyboard.press('l')
            page.wait_for_function('() => SimvltaneaStudio.snapshot().family === "file"')
        page.wait_for_function('() => SimvltaneaStudio.snapshot().panels === 4')
        path, result = self.export(page, 'layout-file.webm', seconds=1, width=320, height=180)
        self.assertEqual(result['family'], 'file')
        self.assert_video(path, 1, 320, 180)

    def test_dialog_shows_progress_and_offers_the_file(self):
        page = self.open('?seed=5')
        keys = page.evaluate("[...document.querySelectorAll('#key-list dt')].map(term => term.textContent)")
        self.assertIn('V', keys)
        page.keyboard.press('v')
        page.wait_for_function("() => document.querySelector('#export-settings').open")
        self.assertEqual(page.input_value('#export-shape'), 'landscape')
        self.assertEqual(page.eval_on_selector_all('#export-size option', 'options => options.map(option => option.textContent)'),
                         ['360p (640 × 360)', '720p (1280 × 720)', '1080p (1920 × 1080)'])
        self.assertIn('Seed 5', page.text_content('#export-seed'))
        page.wait_for_function("() => !document.querySelector('#export-start').disabled")
        page.fill('#export-seconds', '1')
        page.select_option('#export-size', '360')
        page.wait_for_function("() => !document.querySelector('#export-start').disabled")
        progress = page.evaluate('''() => { window.exportProgress = [];
          new MutationObserver(() => exportProgress.push(document.querySelector('#export-status').textContent))
            .observe(document.querySelector('#export-status'), {childList: true, characterData: true, subtree: true}); }''')
        self.assertIsNone(progress)
        page.click('#export-start')
        page.wait_for_function("() => !document.querySelector('#export-save').hidden", timeout=120000)
        seen = page.evaluate('exportProgress')
        self.assertIn('Rendering the sound…', seen)
        self.assertTrue(any(re.fullmatch(r'Frame \d+ of 24 \(\d+%\)', text) for text in seen), seen)
        self.assertIn('Frame 24 of 24 (100%)', seen)
        self.assertEqual(page.text_content('#export-status'), 'Done: 1 seconds at 640 × 360.')
        self.assertEqual(page.evaluate("document.querySelector('#export-progress').value"), 1)
        save = page.evaluate('''() => { const a = document.querySelector('#export-save');
          return {download: a.download, href: a.href.slice(0, 5), text: a.textContent, focused: document.activeElement === a}; }''')
        self.assertEqual(save['download'], 'simvltanea-5-640x360-1s.webm')
        self.assertEqual(save['href'], 'blob:')
        self.assertTrue(save['text'].startswith('Save simvltanea-5-640x360-1s.webm ('))
        self.assertTrue(save['focused'])
        with page.expect_download() as download:
            page.click('#export-save')
        target = OUTPUT / 'dialog.webm'
        download.value.save_as(target)
        self.assert_video(target, 1, 640, 360)
        snapshot = page.evaluate('SimvltaneaStudio.snapshot().export')
        self.assertEqual((snapshot['phase'], snapshot['running'], snapshot['file']['name']),
                         ('done', False, 'simvltanea-5-640x360-1s.webm'))
        page.keyboard.press('Escape')
        page.wait_for_function("() => !document.querySelector('#export-settings').open")
        self.assertEqual(page.evaluate("document.querySelector('#export').getAttribute('aria-expanded')"), 'false')

    def test_cancel_stops_an_export(self):
        page = self.open('?seed=11')
        page.click('#export', force=True)
        page.wait_for_function("() => !document.querySelector('#export-start').disabled")
        page.fill('#export-seconds', '120')
        page.wait_for_function("() => !document.querySelector('#export-start').disabled")
        page.click('#export-start')
        page.wait_for_function("() => document.querySelector('#export-status').textContent.startsWith('Frame ')", timeout=120000)
        page.click('#export-cancel')
        page.wait_for_function("() => document.querySelector('#export-status').textContent === 'Export cancelled.'", timeout=60000)
        self.assertTrue(page.evaluate("document.querySelector('#export-save').hidden"))
        self.assertFalse(page.evaluate("document.querySelector('#export-start').disabled"))

    def test_a_browser_without_webcodecs_is_told_so(self):
        page = self.open('?seed=3', init_script='delete window.VideoEncoder; delete window.AudioEncoder;')
        page.click('#export', force=True)
        page.wait_for_function("() => document.querySelector('#export-status').textContent.length > 0")
        message = page.text_content('#export-status')
        self.assertEqual(message, 'This browser cannot export video: it has no video encoding (WebCodecs VideoEncoder), '
                                  'no sound encoding (WebCodecs AudioEncoder). Current Chrome, Edge or Firefox can export; '
                                  'the composition keeps playing here.')
        self.assertTrue(page.evaluate("document.querySelector('#export-start').disabled"))
        refused = page.evaluate('''() => SimvltaneaStudio.exportComposition({seconds: 1, width: 160, height: 90})
          .then(() => null, error => [error.name, error.message])''')
        self.assertEqual(refused, ['ExportError', message])
        self.assertEqual(page.evaluate('compositionRuntime.error'), None)


if __name__ == '__main__':
    unittest.main()
