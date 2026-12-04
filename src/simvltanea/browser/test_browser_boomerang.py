"""Boomerang loops for your own clips, built on this device (browser.boomerang.js).

The pure helpers run in Node first: the frame order (forward, then back without either turnaround
frame), the exact length, the sound rule shared with tools/media/build_boomerangs.py (forward audio,
headroom, 64-sample edge fades), the encoded size and the one-line refusals over a cap.

Headless Chromium then builds the variant of a synthetic clip whose frames carry their own number
as a grey level, and FFmpeg reads the result back: the frames come forward then reverse with no
duplicated turnaround frame, the frame count and duration are exact, the sound lasts as long, and a
second build gives the same bytes.

Finally a folder of clips plays in the staged Studio: choosing loop direction (↔) builds each
panel's variant one at a time with its progress on the panel, the panels play them, a clip over the
length cap is refused in one line and keeps playing forward, nothing is requested from anywhere,
and turning ↔ off returns to forward loops without restarting the panel that never changed. Without
WebCodecs the button stays hidden.
"""
from __future__ import annotations

import base64
import hashlib
import json
import shutil
import tempfile
import unittest
from fractions import Fraction
from pathlib import Path

import simvltanea.browser.test_browser_studio as harness
from simvltanea import subprocess_retry as retry
from simvltanea import subprocess_retry as retry

HERE = Path(__file__).resolve().parent
BOOMERANG = HERE / 'browser.boomerang.js'
FOLDER = harness.ROOT / 'own-boomerangs'
NUMBERED = harness.ROOT / 'boomerang-numbered.mp4'
NO_HANDLES = 'delete window.showDirectoryPicker; delete window.showOpenFilePicker;'
NUMBERED_FRAMES = 12
LONG_SECONDS = 21


def run_node(body: str, payload=None):
    script = "const B = require(process.argv[1]); let input = '';\n" \
             "process.stdin.on('data', chunk => { input += chunk; }).on('end', async () => {\n" \
             "  const data = JSON.parse(input);\n" + body + "\n});"
    completed = retry.run(['node', '-e', script, str(BOOMERANG)], input=json.dumps(payload),
                          capture_output=True, text=True, timeout=120)
    if completed.returncode:
        raise AssertionError(completed.stderr)
    return json.loads(completed.stdout)


def numbered_clip() -> Path:
    """A 24 fps clip whose frame k is a flat grey of luma 16 + 16k, with a 330 Hz tone."""
    if not NUMBERED.exists():
        NUMBERED.parent.mkdir(parents=True, exist_ok=True)
        harness.ffmpeg('-f', 'lavfi', '-i', f'color=c=black:s=64x48:r=24:d={NUMBERED_FRAMES / 24}',
                       '-f', 'lavfi', '-i', 'sine=frequency=330:sample_rate=48000',
                       '-vf', "format=gray,geq=lum='16+16*N',format=yuv420p", '-t', str(NUMBERED_FRAMES / 24),
                       '-c:v', 'libx264', '-preset', 'ultrafast', '-g', '1', '-c:a', 'aac', '-shortest',
                       str(NUMBERED))
    return NUMBERED


def frame_lumas(path: Path) -> list[float]:
    """The mean luma of every decoded frame of `path`."""
    completed = retry.run([harness.tool('ffmpeg'), '-v', 'error', '-i', str(path), '-map', '0:v:0',
                           '-vf', 'scale=8:8,format=gray', '-f', 'rawvideo', '-'],
                          capture_output=True, timeout=120, check=True)
    data = completed.stdout
    return [sum(data[at:at + 64]) / 64 for at in range(0, len(data), 64)]


def streams(path: Path) -> dict:
    completed = retry.run([harness.tool('ffprobe'), '-v', 'error', '-count_frames', '-show_streams',
                           '-show_format', '-of', 'json', str(path)], capture_output=True, text=True,
                          timeout=120, check=True)
    return json.loads(completed.stdout)


class BoomerangHelperTests(unittest.TestCase):
    """The pure rules, under Node."""

    def test_frames_go_forward_then_back_without_repeating_either_turnaround(self):
        out = run_node('''
const result = {};
for (const m of data) result[m] = {order: B.boomerangFrames(m), length: B.boomerangLength(m)};
let refused = 0;
for (const bad of [0, 1, 2, 2.5, -4, NaN]) { try { B.boomerangFrames(bad); } catch (e) { refused++; } }
result.refused = refused;
process.stdout.write(JSON.stringify(result));''', [3, 4, 12, 480])
        self.assertEqual(out['refused'], 6)
        self.assertEqual(out['3']['order'], [0, 1, 2, 1])
        self.assertEqual(out['12']['order'], list(range(12)) + list(range(10, 0, -1)))
        for m in (3, 4, 12, 480):
            order, length = out[str(m)]['order'], out[str(m)]['length']
            self.assertEqual(len(order), 2 * m - 2)
            self.assertEqual(length['frames'], 2 * m - 2)
            self.assertEqual(Fraction(length['seconds']).limit_denominator(48), Fraction(2 * m - 2, 24))
            self.assertEqual(length['samples'], (2 * m - 2) * 2000)
            # Played as a loop, no frame follows itself: neither the far end nor the wrap freezes.
            looped = order + order[:1]
            self.assertTrue(all(a != b for a, b in zip(looped, looped[1:])))
            self.assertEqual(order.count(m - 1), 1)
            self.assertEqual(order.count(0), 1)

    def test_the_sound_plays_forward_twice_with_headroom_and_edge_fades(self):
        out = run_node('''
const m = data.frames, spf = B.SAMPLES_PER_FRAME;
// Every sample carries its own frame and position: frame k's samples are 0.01 * (k + 1) * sign.
const channel = sign => Float32Array.from({length: data.length}, (_, i) => sign * 0.01 * (Math.floor(i / spf) + 1));
const built = B.boomerangSound([channel(1), channel(-1)], m);
const quiet = B.boomerangSound([new Float32Array(10), new Float32Array(10)], m);
const loud = B.boomerangSound([Float32Array.from({length: 4000}, () => 0.5), new Float32Array(0)], m);
process.stdout.write(JSON.stringify({length: built.channels[0].length, gain: built.gain, peak: built.peak,
  hasAudio: built.hasAudio, left: Array.from(built.channels[0]), right: Array.from(built.channels[1]),
  quiet: {gain: quiet.gain, hasAudio: quiet.hasAudio, max: Math.max(...quiet.channels[0].map(Math.abs))},
  loud: {gain: loud.gain, tail: loud.channels[0][2 * spf + 100], right: loud.channels[1][100]}}));''',
                       {'frames': 6, 'length': 6 * 2000 + 777})
        spf, m = 2000, 6
        self.assertEqual(out['length'], (2 * m - 2) * spf)
        self.assertAlmostEqual(out['peak'], 0.06, places=6)
        self.assertEqual(out['gain'], 1)  # a peak under 0.85 is not raised
        self.assertTrue(out['hasAudio'])
        expected_frames = list(range(m)) + list(range(1, m - 1))  # forward, then forward again from frame 1
        for index, frame in enumerate(expected_frames):
            middle = index * spf + spf // 2
            self.assertAlmostEqual(out['left'][middle], 0.01 * (frame + 1), places=6, msg=index)
            self.assertAlmostEqual(out['right'][middle], -0.01 * (frame + 1), places=6, msg=index)
        # The source past M frames (777 samples here) is never used; 64-sample linear fades at both ends.
        self.assertEqual(out['left'][0], 0)
        self.assertAlmostEqual(out['left'][32], 0.01 * 32 / 64, places=6)
        self.assertEqual(out['left'][-1], 0)
        self.assertAlmostEqual(out['left'][-33], 0.01 * (m - 2 + 1) * 32 / 64, places=6)
        self.assertEqual(out['quiet'], {'gain': 1, 'hasAudio': False, 'max': 0})
        # A peak of 0.5 times 1.7 = 0.85: scaled to exactly the headroom; a short track ends in silence.
        loud = run_node('''
const s = B.boomerangSound([Float32Array.from({length: 4000}, () => 1.7 * 0.5)], 6);
process.stdout.write(JSON.stringify({gain: s.gain, value: s.channels[0][1000], after: s.channels[0][5000]}));''')
        self.assertAlmostEqual(loud['gain'], 0.85 / 0.85, places=6)
        self.assertAlmostEqual(out['loud']['gain'], 1)
        self.assertEqual(out['loud']['tail'], 0)
        self.assertEqual(out['loud']['right'], 0)
        hot = run_node('''
const s = B.boomerangSound([Float32Array.from({length: 2000 * 6}, (_, i) => i === 3000 ? -1.7 : 0.2)], 6);
process.stdout.write(JSON.stringify({gain: s.gain, value: s.channels[0][1000], peak: s.peak}));''')
        self.assertAlmostEqual(hot['peak'], 1.7, places=5)
        self.assertAlmostEqual(hot['gain'], 0.5, places=6)
        self.assertAlmostEqual(hot['value'], 0.1, places=6)
        self.assertEqual(loud['after'], 0)

    def test_caps_are_said_in_one_plain_line(self):
        out = run_node('''
const f = B.FPS;
process.stdout.write(JSON.stringify({
  ok: B.boomerangRefusal({name: 'a.mov', frames: 20 * f, bytes: 256 * 1024 * 1024}),
  long: B.boomerangRefusal({name: 'Clips/long.mov', frames: 20 * f + 1, bytes: 10}),
  big: B.boomerangRefusal({name: 'big.mov', frames: 48, bytes: 256 * 1024 * 1024 + 1}),
  short: B.boomerangRefusal({name: 'blink.mp4', frames: 2, bytes: 10}),
  sizes: [B.encodeSize(1080, 1920), B.encodeSize(3840, 2160), B.encodeSize(191, 143), B.encodeSize(1, 1)],
  caps: [B.MAX_SECONDS, B.MAX_SOURCE_BYTES, B.MAX_SIDE, B.CACHE_BYTES],
  supported: [B.supported({}), B.supported({VideoEncoder() {}, VideoFrame() {}, AudioEncoder() {}, AudioData() {},
    OfflineAudioContext() {}})]}));''')
        self.assertIsNone(out['ok'])
        self.assertEqual(out['long'], 'Clips/long.mov lasts 20 s; boomerang loops are built for clips up to 20 s, '
                                      'so it keeps playing forward.')
        self.assertEqual(out['big'], 'big.mov is 257 MiB; boomerang loops are built from files up to 256 MiB, '
                                     'so it keeps playing forward.')
        self.assertIn('too short', out['short'])
        for line in (out['long'], out['big'], out['short']):
            self.assertNotIn('\n', line)
        self.assertEqual(out['sizes'], [{'width': 1080, 'height': 1920}, {'width': 1920, 'height': 1080},
                                        {'width': 192, 'height': 144}, {'width': 2, 'height': 2}])
        self.assertEqual(out['caps'], [20, 256 * 1024 * 1024, 1920, 512 * 1024 * 1024])
        self.assertEqual(out['supported'], [False, True])

    def test_pixels_become_limited_range_bt601(self):
        out = run_node('''
const pixel = (r, g, b) => Array.from(B.rgbaToI420(Uint8Array.from({length: 16}, (_, i) => [r, g, b, 255][i % 4]), 2, 2));
const ramp = Uint8Array.from({length: 4 * 4 * 2}, (_, i) => (i % 4 === 3 ? 255 : Math.floor(i / 4) * 30));
process.stdout.write(JSON.stringify({black: pixel(0, 0, 0), white: pixel(255, 255, 255), grey: pixel(128, 128, 128),
  red: pixel(255, 0, 0), blue: pixel(0, 0, 255), ramp: Array.from(B.rgbaToI420(ramp, 4, 2))}));''')
        self.assertEqual(out['black'], [16] * 4 + [128, 128])
        self.assertEqual(out['white'], [235] * 4 + [128, 128])
        self.assertEqual(out['grey'], [126] * 4 + [128, 128])
        self.assertEqual(out['red'], [81] * 4 + [90, 240])  # Y = 16 + 65.481
        self.assertEqual(out['blue'], [41] * 4 + [240, 110])
        # 4 x 2 pixels: eight lumas in order, then one chroma sample per 2 x 2 block.
        self.assertEqual(len(out['ramp']), 8 + 2 + 2)
        self.assertEqual(out['ramp'][:8], sorted(out['ramp'][:8]))

    def test_the_caps_are_stated_in_the_guide(self):
        guide = (HERE.parents[2] / 'docs' / 'authoring' / 'BROWSER_STUDIO.md').read_text()
        for words in ('20 seconds', '256 MiB', '512 MiB', '1920'):
            self.assertIn(words, guide)


STUDIO = Path(__file__).with_name('browser.studio.js')


class OwnBoomerangBookkeepingTests(unittest.TestCase):
    """The Studio's bookkeeping for boomerangs of your own clips (#266), run in Node on the Studio's own source."""

    def run_js(self, body):
        script = r'''
const fs = require('node:fs'), assert = require('node:assert/strict');
const source = fs.readFileSync(process.argv[1], 'utf8');
const extract = (start, end) => { const at = source.indexOf(start); assert.ok(at >= 0, start);
  const until = source.indexOf(end, at); assert.ok(until > at, end); return source.slice(at, until); };
const assets = extract('  const assetFor = item =>', '\n  const builtOnDemand') + '\n' + extract('  const builtOnDemand', ';\n') + ';';
const trim = extract('  function trimBoomerangs(local)', '\n  async function readLocalBoomerang');
const load = extract('  function loadClip(item', '\n  }\n') + '\n  }';
const repair = extract('  function scheduleLoopModeRepair(', '\n  function guardAll');
''' + body + "\nconsole.log('complete');"
        result = retry.run(['node', '-e', script, str(STUDIO)], capture_output=True, text=True, timeout=120)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('complete', result.stdout)

    def test_a_forward_clip_of_your_own_is_repaired_once_boomerang_is_chosen_and_prefetched_while_forward(self):
        self.run_js(r'''
const run = Function('assert', `
let loopMode = 'forward';
const library = {failedAssets: new Set()}, made = new Map();
const localBoomerangAsset = clip => (clip.local ? made.get(clip.id) || made.set(clip.id, {id: 'boomerang-' + clip.id, local: true}).get(clip.id) : null);
${assets}
const own = {id: 'c1', local: true}, published = {id: 'p1', variants: {boomerang: {id: 'p1-b'}}};
// A forward resident of your own clip is held with no asset; a published one with its clip.
const ownForward = {clip: own, asset: null}, publishedForward = {clip: published, asset: published};
assert.equal(playsOtherAsset(ownForward), false);
assert.equal(playsOtherAsset(publishedForward), false);
// Spares: your own clip itself is prepared in forward mode (prefetching it is not building anything).
assert.equal(builtOnDemand(ownForward, assetFor(ownForward)), false);
loopMode = 'boomerang';
// Boomerang chosen: both residents now play the wrong asset, so a deferred handoff is retried for both.
assert.equal(playsOtherAsset(ownForward), true);
assert.equal(playsOtherAsset(publishedForward), true);
// ...and a boomerang of your own clip is built only for a panel, never for a spare.
assert.equal(builtOnDemand(ownForward, assetFor(ownForward)), true);
assert.equal(builtOnDemand(publishedForward, assetFor(publishedForward)), false);
const ownBoomerang = {clip: own, asset: assetFor(ownForward)};
assert.equal(playsOtherAsset(ownBoomerang), false);
library.failedAssets.add('boomerang-c1');
assert.equal(playsOtherAsset(ownBoomerang), true, 'a failed variant returns the panel to its clip');
`); run(assert);''')

    def test_spares_of_your_own_clips_are_fetched_forward_and_never_built_as_boomerangs(self):
        # loadClip's guard (#266): a spare of your own clip is read and checked while forward loops play, so the
        # next shuffle is ready; a boomerang of it is built only for a panel.
        self.run_js(r'''
const run = Function('assert', `
let loopMode = 'forward';
const made = new Map(), fetched = [];
const library = {failedAssets: new Set(), inflight: new Map(), broken: new Set(), failures: new Map()};
const localBoomerangAsset = clip => made.get(clip.id) || made.set(clip.id, {id: 'boomerang-' + clip.id, local: true}).get(clip.id);
const fetchQueue = {run: (name, task, priority) => { fetched.push([name, priority]); return task(); }, promote() {}};
const fetchAsset = async (item, asset) => asset.id;
const remember = () => {}, clipFailure = error => error;
${assets}
${load}
const spare = () => ({name: 'c1', index: 0, clip: {id: 'c1', local: true}, sha256: null});
return (async () => {
  assert.equal(await loadClip(spare(), 'spare'), 'c1');
  assert.deepEqual(fetched, [['c1', 'spare']]);
  loopMode = 'boomerang';
  assert.equal(await loadClip(spare(), 'spare'), false);
  assert.deepEqual(fetched, [['c1', 'spare']], 'no boomerang is built for a spare');
  assert.equal(await loadClip(spare(), 'panel'), 'boomerang-c1');
  assert.deepEqual(fetched, [['c1', 'spare'], ['c1', 'panel']]);
})();
`); run(assert).then(() => console.log('complete'), error => { console.error(error); process.exit(1); });''')

    def test_a_deferred_handoff_of_your_own_forward_clip_is_tried_again(self):
        # scheduleLoopModeRepair (#266): a panel of your own clip that stayed forward when boomerang was chosen
        # (its incoming decoder was not ready) is retried, like a published clip's panel.
        self.run_js(r'''
const run = Function('assert', `
let loopMode = 'boomerang', repairTimer = null, hold = false, paused = false;
const made = new Map(), timers = [], launches = [], records = [];
const library = {failedAssets: new Set()};
const localBoomerangAsset = clip => made.get(clip.id) || made.set(clip.id, {id: 'boomerang-' + clip.id, local: true}).get(clip.id);
const document = {hidden: false}, deferredHeld = new Set([0]);
const setTimeout = fn => { timers.push(fn); return timers.length; }, clearTimeout = () => {};
const repairDelayMs = () => 10, runtime = () => ({record: (...args) => records.push(args)});
const launch = options => launches.push(options);
${assets}
const resident = {clip: {id: 'c1', local: true}, asset: null};
let selection = {loops: [0, 1], retained: new Map([[0, resident]])};
${repair}
scheduleLoopModeRepair(3, [{}, {}], new Set(['loop-1']));
timers.shift()();
assert.deepEqual(launches, [{shareMix: true, repair: {attempts: 2}}]);
assert.equal(selection.retained.has(0), false, 'the forward resident is let go so the panel can hand off');
assert.equal(deferredHeld.has(0), false);
assert.deepEqual(records[0][2], {slots: [0], remaining: 2});
`); run(assert);''')

    def test_evicting_a_boomerang_lets_go_of_every_copy_of_it(self):
        self.run_js(r'''
const run = Function('assert', `
const Boomerang = {CACHE_BYTES: 100};
const clips = ['a', 'b', 'c'].map(id => ({id, local: true}));
const library = {items: clips.map(clip => ({name: clip.id, clip, file: null, sha256: null, asset: null})), cache: new Map()};
const local = {boomerangs: new Map()};
// Three built boomerangs of 60 bytes each, read into their items and the item cache; c is on screen.
for (const item of library.items) {
  const built = {size: 60, blob: {bytes: 60}};
  local.boomerangs.set(item.clip.id, built);
  Object.assign(item, {file: built.blob, sha256: 'x' + item.name, asset: {id: 'boomerang-' + item.clip.id, local: true}});
  library.cache.set(item.name, item);
}
// b plays forward now: its item holds its clip, not the variant, and keeps it.
Object.assign(library.items[1], {asset: null, file: {bytes: 10}});
const selectedItems = () => [library.items[2]];
// Nothing else holds a clip: no accepted session, live deck or prefetch.
const keptIds = () => new Set(['c']);
${trim}
assert.equal(trimBoomerangs(local), true);
assert.deepEqual([...local.boomerangs.keys()], ['c']);
const [a, b, c] = library.items;
// a's variant is gone from the item and the cache too, so nothing still holds its bytes.
assert.equal(a.file, null); assert.equal(a.sha256, null); assert.equal(a.asset, null);
assert.equal(library.cache.has('a'), false);
// b's item holds its own clip, which eviction of the variant leaves alone; c is on screen and kept.
assert.deepEqual(b.file, {bytes: 10}); assert.equal(library.cache.has('b'), true);
assert.equal(c.asset.id, 'boomerang-c'); assert.equal(library.cache.has('c'), true);
`); run(assert);''')

    def test_evicting_a_boomerang_keeps_an_item_the_session_still_plays(self):
        self.run_js(r'''
const run = Function('assert', `
const Boomerang = {CACHE_BYTES: 100};
const clips = ['a', 'b', 'c'].map(id => ({id, local: true}));
const library = {items: clips.map(clip => ({name: clip.id, clip, file: null, sha256: null, asset: null})), cache: new Map()};
const local = {boomerangs: new Map()};
for (const item of library.items) {
  const built = {size: 60, blob: {bytes: 60}};
  local.boomerangs.set(item.clip.id, built);
  Object.assign(item, {file: built.blob, sha256: 'x' + item.name, asset: {id: 'boomerang-' + item.clip.id, local: true}});
  library.cache.set(item.name, item);
}
// A launch is in flight: c is the new selection, while the accepted session still plays a.
const selectedItems = () => [library.items[2]];
const keptIds = () => new Set(['a', 'c']);
${trim}
assert.equal(trimBoomerangs(local), true);
assert.deepEqual([...local.boomerangs.keys()], ['c']);
const [a, b] = library.items;
// a's build leaves the boomerang budget, but its item keeps the Blob, digest and asset the session reads.
assert.deepEqual(a.file, {bytes: 60}); assert.equal(a.sha256, 'xa'); assert.equal(a.asset.id, 'boomerang-a');
assert.equal(library.cache.has('a'), true);
// b is held by nothing, so its copies go.
assert.equal(b.file, null); assert.equal(b.sha256, null); assert.equal(library.cache.has('b'), false);
`); run(assert);''')


class BoomerangBrowserTests(unittest.TestCase):
    """The builder and the Studio in headless Chromium."""

    open = harness.StudioBrowserTests.open
    snapshot = harness.StudioBrowserTests.snapshot
    settled = harness.StudioBrowserTests.settled
    playing = harness.StudioBrowserTests.playing
    allowed = harness.StudioBrowserTests.allowed

    @classmethod
    def setUpClass(cls):
        harness.StudioBrowserTests.__dict__['setUpClass'].__func__(cls)
        numbered_clip()
        if FOLDER.exists():
            shutil.rmtree(FOLDER)
        clips = FOLDER / 'Clips'
        clips.mkdir(parents=True)
        cls.short = []
        for name, _, _ in harness.LOOPS[:3]:
            shutil.copyfile(cls.fixtures[name], clips / name)
            cls.short.append(clips / name)
        cls.long = clips / 'long.mp4'
        harness.ffmpeg('-f', 'lavfi', '-i', 'testsrc2=size=96x72:rate=24', '-f', 'lavfi', '-i',
                       'sine=frequency=220:sample_rate=48000', '-t', str(LONG_SECONDS), '-c:v', 'libx264',
                       '-preset', 'ultrafast', '-pix_fmt', 'yuv420p', '-c:a', 'aac', '-shortest', str(cls.long))

    tearDownClass = harness.StudioBrowserTests.__dict__['tearDownClass']

    def build(self, page, path: Path, frames: int) -> bytes:
        data = base64.b64encode(path.read_bytes()).decode()
        encoded = page.evaluate('''async ({data, frames}) => {
          const blob = new Blob([Uint8Array.from(atob(data), c => c.charCodeAt(0))], {type: 'video/mp4'});
          const progress = [];
          const result = await SimvltaneaBoomerang.buildBoomerang({blob, frames, width: 64, height: 48,
            onProgress: p => progress.push(p.done + '/' + p.total)});
          const bytes = new Uint8Array(await result.blob.arrayBuffer());
          let text = ''; for (const b of bytes) text += String.fromCharCode(b);
          return {bytes: btoa(text), frames: result.frames, seconds: result.seconds, width: result.width,
            height: result.height, hasAudio: result.hasAudio, type: result.blob.type, progress};
        }''', {'data': data, 'frames': frames})
        expected = 2 * frames - 2
        self.assertEqual((encoded['frames'], encoded['width'], encoded['height'], encoded['type']),
                         (expected, 64, 48, 'video/webm'))
        self.assertEqual(Fraction(encoded['seconds']).limit_denominator(48), Fraction(expected, 24))
        self.assertTrue(encoded['hasAudio'])
        self.assertEqual(encoded['progress'][0], f'0/{expected}')
        self.assertEqual(encoded['progress'][-1], f'{expected}/{expected}')
        return base64.b64decode(encoded['bytes'])

    def test_a_numbered_clip_becomes_forward_then_reverse_with_exact_length_and_the_same_bytes(self):
        page = self.open('?seconds=30&evolve=0', init_script=NO_HANDLES)
        first = self.build(page, NUMBERED, NUMBERED_FRAMES)
        second = self.build(page, NUMBERED, NUMBERED_FRAMES)
        self.assertEqual(hashlib.sha256(first).hexdigest(), hashlib.sha256(second).hexdigest())
        with tempfile.TemporaryDirectory() as temporary:
            variant = Path(temporary) / 'variant.webm'
            variant.write_bytes(first)
            facts = streams(variant)
            video = [s for s in facts['streams'] if s['codec_type'] == 'video']
            audio = [s for s in facts['streams'] if s['codec_type'] == 'audio']
            self.assertEqual(len(video), 1)
            self.assertEqual(len(audio), 1)
            self.assertIn(video[0]['codec_name'], ('vp8', 'vp9'))
            self.assertEqual((audio[0]['codec_name'], audio[0]['sample_rate'], audio[0]['channels']), ('opus', '48000', 2))
            expected = 2 * NUMBERED_FRAMES - 2
            self.assertEqual(int(video[0]['nb_read_frames']), expected)
            self.assertAlmostEqual(float(facts['format']['duration']), expected / 24, delta=0.001)
            # Each output frame is matched to the source frame of nearest grey. The clip is tagged full range
            # and the variant limited range, so FFmpeg's raw luma differs by an affine map: both sequences
            # are compared on their own 0..1 scale. (The levels as the browser shows them are checked below.)
            source = frame_lumas(NUMBERED)
            self.assertEqual(len(source), NUMBERED_FRAMES)
            output = frame_lumas(variant)
            scale = lambda values: [(v - min(values)) / (max(values) - min(values)) for v in values]
            source, output = scale(source), scale(output)
            step = min(b - a for a, b in zip(source, source[1:]))
            numbers = []
            for luma in output:
                distance, number = min((abs(luma - level), number) for number, level in enumerate(source))
                self.assertLess(distance, step / 4)
                numbers.append(number)
            self.assertEqual(numbers, list(range(NUMBERED_FRAMES)) + list(range(NUMBERED_FRAMES - 2, 0, -1)))
            # The sound lasts as long as the picture and is not silent.
            measured = retry.run([harness.tool('ffmpeg'), '-v', 'error', '-i', str(variant), '-map', '0:a:0',
                                  '-f', 'f32le', '-ac', '1', '-ar', '48000', '-'], capture_output=True,
                                 timeout=120, check=True).stdout
            samples = len(measured) // 4
            self.assertAlmostEqual(samples / 48000, expected / 24, delta=0.03)
            self.assertGreater(max(abs(value) for value in memoryview(measured).cast('f')), 0.05)

    def test_the_variant_plays_at_the_levels_of_the_forward_clip(self):
        page = self.open('?seconds=30&evolve=0', init_script=NO_HANDLES)
        data = base64.b64encode(NUMBERED.read_bytes()).decode()
        levels = page.evaluate('''async ({data}) => {
          const blob = new Blob([Uint8Array.from(atob(data), c => c.charCodeAt(0))], {type: 'video/mp4'});
          const built = await SimvltaneaBoomerang.buildBoomerang({blob, frames: 12, width: 64, height: 48});
          const read = async (source, seconds) => {
            const video = document.createElement('video'); video.muted = true; video.src = URL.createObjectURL(source);
            await new Promise(resolve => { video.onloadeddata = resolve; });
            video.currentTime = seconds; await new Promise(resolve => { video.onseeked = resolve; });
            await new Promise(resolve => setTimeout(resolve, 250));  // the seeked frame reaches drawImage
            const canvas = document.createElement('canvas'); canvas.width = 64; canvas.height = 48;
            const g = canvas.getContext('2d'); g.drawImage(video, 0, 0);
            return Array.from(g.getImageData(32, 24, 1, 1).data.slice(0, 3));
          };
          const out = [];
          for (const k of [0, 5, 11]) out.push([await read(blob, (k + .5) / 24), await read(built.blob, (k + .5) / 24)]);
          return out; }''', {'data': data})
        for forward, boomerang in levels:
            for a, b in zip(forward, boomerang):
                self.assertLessEqual(abs(a - b), 3, levels)

    def choose_folder(self, page):
        page.set_input_files('#lib-folder-input', str(FOLDER / 'Clips'))
        page.wait_for_function("() => SimvltaneaStudio.snapshot().source === 'local' && !SimvltaneaStudio.snapshot().busy",
                               timeout=90000)
        return self.snapshot(page)

    def residents(self, page):
        return page.evaluate('''() => [...compositionRuntime.nodes.values()].map(n => ({id: n.id, clip: n.item.clip.id,
          path: n.item.clip.path, asset: n.item.asset ? n.item.asset.id : null, sha: n.item.sha256,
          type: n.item.type, duration: n.media.duration, frames: n.item.quantized.frames}))''')

    def test_loop_direction_builds_own_clips_boomerangs_on_the_device(self):
        page = self.open('?seconds=30&evolve=0', init_script=NO_HANDLES)
        snap = self.choose_folder(page)
        self.assertEqual(snap['local']['clips'], 4)
        self.playing(page, 4)
        self.settled(page)
        # Your own clips start forward, and ↔ is offered because this browser has WebCodecs.
        self.assertEqual(self.snapshot(page)['loopMode'], 'forward')
        self.assertTrue(page.is_visible('#loop-mode'))
        self.assertEqual(page.get_attribute('#loop-mode', 'aria-label'), 'Play boomerang loops')
        self.assertEqual(self.snapshot(page)['boomerangs'], {'available': True, 'building': None, 'built': [], 'failed': []})
        before = self.residents(page)
        self.assertTrue(all(r['asset'] is None for r in before))
        long_id = next(r['clip'] for r in before if r['path'] == 'long.mp4')
        page.evaluate('''() => {
          window.boomerangSeen = {badges: [], most: 0, toasts: []};
          window.longPanelMedia = [...compositionRuntime.nodes.values()].find(n => n.item.clip.path === 'long.mp4').media;
          const look = () => {
            const badges = [...document.querySelectorAll('#stage .loop-build')];
            boomerangSeen.most = Math.max(boomerangSeen.most, badges.length);
            for (const badge of badges) boomerangSeen.badges.push(badge.closest('.loop').dataset.loopId + ' ' + badge.textContent);
            const toast = document.querySelector('#toast').textContent;
            if (toast && boomerangSeen.toasts.at(-1) !== toast) boomerangSeen.toasts.push(toast);
          };
          new MutationObserver(look).observe(document.body, {subtree: true, childList: true, characterData: true});
        }''')

        page.keyboard.press('b')
        self.assertEqual(self.snapshot(page)['loopMode'], 'boomerang')
        page.wait_for_function('() => SimvltaneaStudio.snapshot().boomerangs.built.length === 3', timeout=180000)
        page.wait_for_function('''() => [...compositionRuntime.nodes.values()].filter(n => n.item.asset).length === 3
          && [...compositionRuntime.nodes.values()].every(n => !n.busy)''', timeout=60000)
        self.settled(page)
        self.playing(page, 4)
        seen = page.evaluate('boomerangSeen')
        # One build at a time, each shown on its own panel with its progress.
        self.assertEqual(seen['most'], 1)
        self.assertTrue(any(text.endswith('Boomerang 0%') for text in seen['badges']), seen['badges'][:5])
        self.assertTrue(any(text.endswith('%') and not text.endswith(' 0%') for text in seen['badges']))
        self.assertEqual(page.locator('#stage .loop-build').count(), 0)
        # The clip over the cap is refused in one line and keeps playing forward, in the same element.
        self.assertIn(f'long.mp4 lasts {LONG_SECONDS} s; boomerang loops are built for clips up to 20 s, '
                      'so it keeps playing forward.', seen['toasts'])
        self.assertEqual(self.snapshot(page)['boomerangs']['failed'], [long_id])
        self.assertTrue(page.evaluate('''() => [...compositionRuntime.nodes.values()]
          .find(n => n.item.clip.path === 'long.mp4').media === longPanelMedia'''))
        lengths = {path.name: None for path in self.short}
        for resident in self.residents(page):
            if resident['clip'] == long_id:
                self.assertIsNone(resident['asset'])
                continue
            self.assertEqual(resident['asset'], f'boomerang-{resident["clip"]}')
            self.assertEqual(resident['type'], 'video/webm')
            forward = next(r for r in before if r['clip'] == resident['clip'])
            self.assertEqual(resident['frames'], 2 * forward['frames'] - 2)
            self.assertAlmostEqual(resident['duration'], resident['frames'] / 24, delta=0.03)
            self.assertNotEqual(resident['sha'], forward['sha'])
            lengths[resident['path']] = resident['frames']
        self.assertTrue(all(lengths.values()), lengths)
        self.assertTrue(page.is_visible('#loop-mode'))
        # Nothing leaves the device: no request beyond the staged Studio.
        self.assertEqual(self.allowed(page), [])

        # Turning it off returns to forward loops; the panel that never changed is not restarted.
        page.evaluate('''() => { window.restarts = 0;
          longPanelMedia.addEventListener('emptied', () => { restarts++; }); }''')
        page.keyboard.press('b')
        self.assertEqual(self.snapshot(page)['loopMode'], 'forward')
        page.wait_for_function('''() => [...compositionRuntime.nodes.values()].every(n => !n.item.asset && !n.busy)''',
                               timeout=60000)
        self.settled(page)
        self.playing(page, 4)
        after = self.residents(page)
        self.assertEqual(sorted((r['clip'], r['sha']) for r in after), sorted((r['clip'], r['sha']) for r in before))
        self.assertTrue(page.evaluate('''() => [...compositionRuntime.nodes.values()]
          .find(n => n.item.clip.path === 'long.mp4').media === longPanelMedia && restarts === 0'''))
        # Built variants are kept for the visit: ↔ again plays them without building anything.
        page.evaluate('boomerangSeen.badges = []')
        page.keyboard.press('b')
        page.wait_for_function('''() => [...compositionRuntime.nodes.values()].filter(n => n.item.asset).length === 3
          && [...compositionRuntime.nodes.values()].every(n => !n.busy)''', timeout=60000)
        self.assertEqual(page.evaluate('boomerangSeen.badges'), [])
        self.assertEqual(sorted(self.snapshot(page)['boomerangs']['built']), sorted(r['clip'] for r in before if r['clip'] != long_id))
        self.assertEqual(page.errors, [])

    def test_without_webcodecs_the_button_stays_hidden_and_own_clips_play_forward(self):
        page = self.open('?seconds=30&evolve=0', init_script=NO_HANDLES + ' delete window.VideoEncoder;')
        self.choose_folder(page)
        self.playing(page, 4)
        self.assertTrue(page.is_hidden('#loop-mode'))
        self.assertFalse(self.snapshot(page)['boomerangs']['available'])
        self.assertTrue(all(r['asset'] is None for r in self.residents(page)))


if __name__ == '__main__':
    unittest.main()
