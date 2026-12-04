"""Headless proof that every Studio panel is audible, mixed and level-matched.

Four synthetic library clips carry tones recorded 18 dB apart, with the loudness
fields (lufs_integrated, peak_dbfs, rms_envelope) measured by the same code the
library build uses. The staged Studio plays all four at once in headless
Chromium. The proof covers:

* sound waits for the first gesture (the browser's autoplay rule) and then
  starts on that gesture;
* every panel's Web Audio chain runs from its media source to the context
  destination through the master volume, compressor and soft limiter, and
  carries signal;
* each clip is turned toward one loudness target from its manifest fields, so
  four clips recorded 18 dB apart reach the mix within 1.5 dB of each other;
* per-panel volume (J/K and the slider) and per-panel mute act on one panel
  only, and the master level moves the master bus.

Everything is generated under var/work at test time. Missing FFmpeg, Node or a
browser fails; nothing skips.
"""
from __future__ import annotations

import functools
import hashlib
import http.server
import json
import math
import shutil
import threading
import unittest

from simvltanea import subprocess_retry as retry
from simvltanea.browser import stage_studio
from simvltanea.browser.browser_runtime import HERE
from simvltanea.browser.silent_browser import init_script as silent_init_script, silent_launch
from simvltanea.browser.test_browser_runtime import browser_executable
from simvltanea.browser import test_browser_studio as studio_proofs
from simvltanea.paths import WORK_DIR
from tools.media.build_boomerangs import audio_facts
from tools.publishing.stage_library_site import stage_library_site

AUDIO_JS = HERE / 'browser.audio.js'
ROOT = WORK_DIR / 'browser-studio-sound'
LIBRARY = ROOT / 'library'
SITES = ROOT / 'sites'
# (tone in Hz, sine peak in dBFS): four clips recorded 18 dB apart, all inside the matching range.
TONES = ((440, -6.0), (520, -12.0), (600, -18.0), (680, -24.0))
SECONDS = 2.0
TARGET, MAX_BOOST, MAX_CUT, CEILING = -20.0, 12.0, 24.0, -1.0

# Records every Web Audio connection, so a test can walk each panel's chain to the destination.
GRAPH_PROBE = r'''(() => {
  const connect = AudioNode.prototype.connect;
  window.audioEdges = new Map();
  AudioNode.prototype.connect = function (target, ...ports) {
    const result = connect.call(this, target, ...ports);
    if (target instanceof AudioNode) {
      if (!audioEdges.has(this)) audioEdges.set(this, new Set());
      audioEdges.get(this).add(target);
    }
    return result;
  };
  window.panelChain = node => {
    const start = node.audio && node.audio.source;
    if (!start) return null;
    const destination = start.context.destination, seen = new Map([[start, null]]), queue = [start];
    while (queue.length) {
      const current = queue.shift();
      if (current === destination) {
        const path = [];
        for (let step = current; step; step = seen.get(step)) path.unshift(step.constructor.name);
        return path;
      }
      for (const next of audioEdges.get(current) || []) if (!seen.has(next)) { seen.set(next, current); queue.push(next); }
    }
    return null;
  };
  window.panelMeters = new Map();
  window.meterPanels = () => {
    for (const node of compositionRuntime.nodes.values()) {
      const binding = node.audio;
      if (!binding || (panelMeters.get(node.id) || {}).binding === binding) continue;
      const context = binding.source.context, before = context.createAnalyser(), after = context.createAnalyser();
      before.fftSize = after.fftSize = 2048;
      connect.call(binding.source, before);
      connect.call(binding.gain, after);
      panelMeters.set(node.id, {binding, before, after});
    }
  };
  const rms = analyser => {
    const samples = new Float32Array(analyser.fftSize);
    analyser.getFloatTimeDomainData(samples);
    let power = 0;
    for (const value of samples) power += value * value;
    return Math.sqrt(power / samples.length);
  };
  window.panelLevels = () => Object.fromEntries([...panelMeters].map(([id, meter]) =>
    [id, {source: rms(meter.before), out: rms(meter.after), gain: meter.binding.gain.gain.value,
      target: meter.binding.target}]));
})();'''


def expected_db(clip: dict) -> float:
    """The loudness correction the Studio applies, restated independently of the JavaScript."""
    lufs, peak = clip.get('lufs_integrated'), clip.get('peak_dbfs')
    if clip.get('has_audio') is not True or not isinstance(lufs, (int, float)) or not math.isfinite(lufs):
        return 0.0
    db = max(-MAX_CUT, min(MAX_BOOST, TARGET - lufs))
    if db > 0 and isinstance(peak, (int, float)) and math.isfinite(peak):
        db = min(db, max(0.0, CEILING - peak))
    return db


def expected_gain(clip: dict) -> float:
    return round(10 ** (expected_db(clip) / 20) * 1e6) / 1e6


def ffmpeg(*arguments: str) -> None:
    retry.run([studio_proofs.tool('ffmpeg'), '-v', 'error', '-y', *arguments], check=True, timeout=300)


def prepare_library() -> dict:
    """Four clips with measured loudness fields, written as a simvltanea.public-demo/1 library."""
    raw = ROOT / 'raw'
    raw.mkdir(parents=True, exist_ok=True)
    if LIBRARY.exists():
        shutil.rmtree(LIBRARY)
    (LIBRARY / 'clips').mkdir(parents=True)
    clips = []
    for number, (hz, peak) in enumerate(TONES):
        width, height = (144, 192) if number % 2 == 0 else (192, 144)
        source = raw / f'tone-{hz}.mp4'
        if not source.exists():
            amplitude = 10 ** (peak / 20)
            ffmpeg('-f', 'lavfi', '-i', f'testsrc2=size={width}x{height}:rate=24,hue=h={number * 60}',
                   '-f', 'lavfi', '-i', f'aevalsrc={amplitude:.6f}*sin(2*PI*{hz}*t):s=48000',
                   '-t', f'{SECONDS}', '-c:v', 'libx264', '-preset', 'ultrafast', '-pix_fmt', 'yuv420p',
                   '-c:a', 'aac', '-ac', '1', '-b:a', '128k', '-shortest', '-map_metadata', '-1',
                   '-movflags', '+faststart', str(source))
        data = source.read_bytes()
        clip_id = hashlib.sha256(data).hexdigest()[:12]
        (LIBRARY / 'clips' / f'{clip_id}.mp4').write_bytes(data)
        seconds = round(float(studio_proofs.probe(source)['format']['duration']), 3)
        clips.append({'id': clip_id, 'file': f'clips/{clip_id}.mp4', 'width': width, 'height': height,
                      'orientation': 'portrait' if height > width else 'landscape', 'duration_seconds': seconds,
                      'bytes': len(data), **audio_facts(source, seconds, True)})
    clips.sort(key=lambda clip: clip['id'])
    manifest = {'schema': 'simvltanea.public-demo/1', 'clips': clips}
    (LIBRARY / 'manifest.json').write_text(json.dumps(manifest, indent=2) + '\n', encoding='utf-8')
    return manifest


class LoudnessMatchTests(unittest.TestCase):
    """The production loudness function, run in Node, against the rule restated above."""

    def run_node(self, assets):
        script = r'''const A = require(process.argv[1]); let input = '';
          process.stdin.on('data', d => input += d).on('end', () => {
            const assets = JSON.parse(input);
            process.stdout.write(JSON.stringify({gains: assets.map(A.loudnessGain), again: assets.map(A.loudnessGain),
              constants: [A.LOUDNESS_TARGET_LUFS, A.LOUDNESS_MAX_BOOST_DB, A.LOUDNESS_MAX_CUT_DB,
                A.LOUDNESS_PEAK_CEILING_DBFS]}));
          });'''
        completed = retry.run([studio_proofs.tool('node'), '-e', script, str(AUDIO_JS)], input=json.dumps(assets),
                              capture_output=True, text=True, check=True, timeout=60)
        return json.loads(completed.stdout)

    def test_gain_follows_the_manifest_fields_and_is_deterministic(self):
        assets = [
            {'has_audio': True, 'lufs_integrated': -20.0, 'peak_dbfs': -3.0},   # on target
            {'has_audio': True, 'lufs_integrated': -8.0, 'peak_dbfs': -0.5},    # 12 dB cut
            {'has_audio': True, 'lufs_integrated': -29.0, 'peak_dbfs': -20.0},  # 9 dB boost
            {'has_audio': True, 'lufs_integrated': -50.0, 'peak_dbfs': -30.0},  # boost capped at 12 dB
            {'has_audio': True, 'lufs_integrated': -30.0, 'peak_dbfs': -4.0},   # boost capped by the peak ceiling
            {'has_audio': True, 'lufs_integrated': -30.0, 'peak_dbfs': 0.5},    # hot peak: no boost, no forced cut
            {'has_audio': True, 'lufs_integrated': 10.0, 'peak_dbfs': 12.0},    # cut capped at 24 dB
            {'has_audio': True, 'lufs_integrated': None, 'peak_dbfs': -6.0},    # unmeasured: unity
            {'has_audio': False, 'lufs_integrated': None, 'peak_dbfs': None},   # silent: unity
            {'has_audio': True, 'lufs_integrated': -30.0},                      # no peak known: loudness alone
            None, {}, {'has_audio': 'yes', 'lufs_integrated': -40.0},
        ]
        out = self.run_node(assets)
        self.assertEqual(out['constants'], [TARGET, MAX_BOOST, MAX_CUT, CEILING])
        self.assertEqual(out['gains'], out['again'])
        self.assertEqual(out['gains'], [expected_gain(asset or {}) for asset in assets])
        decibels = [round(20 * math.log10(gain), 3) for gain in out['gains']]
        self.assertEqual(decibels, [0.0, -12.0, 9.0, 12.0, 3.0, 0.0, -24.0, 0.0, 0.0, 10.0, 0.0, 0.0, 0.0])

    def test_clips_far_apart_arrive_together(self):
        assets = [{'has_audio': True, 'lufs_integrated': lufs, 'peak_dbfs': lufs + 6} for lufs in (-8, -14, -26, -31)]
        gains = self.run_node(assets)['gains']
        matched = [asset['lufs_integrated'] + 20 * math.log10(gain) for asset, gain in zip(assets, gains)]
        self.assertLess(max(matched) - min(matched), 0.001)


class FourPanelSoundTests(unittest.TestCase):
    """Four library clips at once, after a real click, in headless Chromium."""

    @classmethod
    def setUpClass(cls):
        from playwright.sync_api import sync_playwright
        cls.manifest = prepare_library()
        cls.ids = [clip['id'] for clip in cls.manifest['clips']]
        cls.by_id = {clip['id']: clip for clip in cls.manifest['clips']}
        if SITES.exists():
            shutil.rmtree(SITES)
        studio = SITES / 'studio-out'
        stage_studio(studio)
        stage_library_site(studio, LIBRARY, SITES / 'good')
        cls.server = http.server.ThreadingHTTPServer(('127.0.0.1', 0),
                                                     functools.partial(studio_proofs.QuietHandler, directory=str(SITES)))
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.origin = f'http://127.0.0.1:{cls.server.server_port}'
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

    snapshot = studio_proofs.StudioBrowserTests.snapshot
    settled = studio_proofs.StudioBrowserTests.settled
    playing = studio_proofs.StudioBrowserTests.playing
    unlock = studio_proofs.StudioBrowserTests.unlock

    def open(self, query):
        context = self.browser.new_context(viewport={'width': 1280, 'height': 720})
        self.addCleanup(context.close)
        page = context.new_page()
        page.errors = []
        page.on('pageerror', lambda error: page.errors.append(str(error)))
        page.add_init_script(silent_init_script() + '\n' + GRAPH_PROBE)
        page.goto(f'{self.origin}/good/watch.html{query}')
        page.wait_for_function('() => window.SimvltaneaStudio && window.SimvltaneaStudio.snapshot && '
                               'window.compositionRuntime && SimvltaneaStudio.snapshot().seed !== null')
        self.addCleanup(lambda: self.assertEqual(page.errors, []))
        return page

    def showing(self, page):
        page.wait_for_function('ids => { const r = compositionRuntime; return r.error || (r.plan && '
                               'r.plan.sources.map(s => s.sha256.slice(0, 12)).join() === ids.join()); }',
                               arg=self.ids, timeout=45000)
        state = self.playing(page, 4)
        self.assertEqual([sha[:12] for sha in state['sha']], self.ids)

    def levels(self, page):
        return page.evaluate('panelLevels()')

    def wait_levels(self, page, predicate, timeout=15000):
        page.wait_for_function(f'() => {{ const l = panelLevels(); return {predicate}; }}', timeout=timeout)
        return self.levels(page)

    def test_four_panels_are_connected_audible_matched_and_individually_controlled(self):
        # Filters off and evolution held, so each panel's gain is the mix gain times its level and loudness.
        page = self.open('?seed=1&mix=s0.1.2.3&evolve=0&fx=0')
        self.showing(page)
        self.assertEqual(self.snapshot(page)['panels'], 4)

        # Before any gesture: no audio context, every video muted, the speaker asks for a tap.
        locked = page.evaluate('''() => ({context: compositionRuntime.audio.context,
          muted: [...document.querySelectorAll('#stage video[data-deck=active]')].map(v => v.muted),
          label: document.querySelector('#speaker').getAttribute('aria-label')})''')
        self.assertEqual(locked, {'context': None, 'muted': [True] * 4, 'label': 'Tap for sound'})
        self.assertEqual(self.snapshot(page)['sound'], 'locked')

        # The first click starts sound on that gesture.
        self.unlock(page)
        self.assertEqual(self.snapshot(page)['sound'], 'on')
        page.wait_for_function('() => [...compositionRuntime.nodes.values()].every(n => n.audio)')

        # Every panel's chain reaches the destination through master volume, compressor and limiter.
        chains = page.evaluate('[...compositionRuntime.nodes.values()].map(n => [n.id, panelChain(n)])')
        self.assertEqual([chain[0] for chain in chains], ['loop-1', 'loop-2', 'loop-3', 'loop-4'])
        for loop, chain in chains:
            with self.subTest(loop=loop):
                self.assertIsNotNone(chain, f'{loop} is not connected to the destination')
                self.assertEqual(chain[0], 'MediaElementAudioSourceNode')
                self.assertEqual(chain[-1], 'AudioDestinationNode')
                for kind in ('BiquadFilterNode', 'StereoPannerNode', 'GainNode',
                             'DynamicsCompressorNode', 'WaveShaperNode'):
                    self.assertIn(kind, chain)
                self.assertEqual(chain.index('DynamicsCompressorNode') < chain.index('WaveShaperNode'), True)

        # Every panel carries signal, before and after its own gain.
        page.evaluate('meterPanels()')
        levels = self.wait_levels(page, 'Object.keys(l).length === 4 && '
                                        'Object.values(l).every(p => p.source > 0.003 && p.out > 0.0005)')
        self.assertEqual(sorted(levels), ['loop-1', 'loop-2', 'loop-3', 'loop-4'])

        # Loudness: each panel's gain carries its clip's correction from the manifest fields.
        runtime = page.evaluate('''() => compositionRuntime.snapshot().loops.map(l => ({id: l.id, level: l.level,
          loudness: l.loudness}))''')
        nodes = page.evaluate('''() => [...compositionRuntime.nodes.values()].map(n => ({id: n.id,
          clip: n.item.asset.id, mix: n.targetGain, level: n.level, target: n.audio.target}))''')
        for state, loop in zip(runtime, nodes):
            clip = self.by_id[loop['clip']]
            with self.subTest(loop=loop['id']):
                self.assertEqual(state['level'], 1)
                self.assertEqual(state['loudness'], expected_gain(clip))
                self.assertAlmostEqual(loop['target'], loop['mix'] * expected_gain(clip), delta=1e-5)
        # Tones recorded 18 dB apart reach the mix within 1.5 dB once matched (median of ten reads).
        reads = []
        for _ in range(10):
            reads.append(self.levels(page))
            page.wait_for_timeout(60)
        clip_of = {loop['id']: self.by_id[loop['clip']] for loop in nodes}
        raw, matched = {}, {}
        for loop_id, clip in clip_of.items():
            source = sorted(read[loop_id]['source'] for read in reads)[5]
            raw[loop_id] = 20 * math.log10(source)
            matched[loop_id] = raw[loop_id] + expected_db(clip)
        self.assertGreater(max(raw.values()) - min(raw.values()), 15, raw)
        self.assertLess(max(matched.values()) - min(matched.values()), 1.5, matched)

        # Per-panel volume: J lowers only the chosen panel, in steps of 10%, and K raises it again.
        page.evaluate('document.activeElement && document.activeElement.blur()')
        page.keyboard.press('2')
        for _ in range(5):
            page.keyboard.press('j')
        self.assertEqual(self.snapshot(page)['panelLevels'], [1, 0.5, 1, 1])
        self.assertEqual(page.get_attribute('#panel-volume', 'aria-label'), 'Panel 2 volume')
        self.assertEqual(page.input_value('#panel-volume'), '50')
        page.focus('#panel-volume')
        page.keyboard.press('4')
        self.assertEqual(page.input_value('#panel-volume'), '100')
        page.keyboard.press('2')
        self.assertEqual(page.evaluate('compositionRuntime.snapshot().loops.map(l => l.level)'), [1, 0.5, 1, 1])
        # At one instant, every panel's gain is its mix gain times its own level times its loudness match.
        page.wait_for_function('''levels => [...compositionRuntime.nodes.values()].every((n, i) =>
          Math.abs(n.audio.target - n.targetGain * levels[i] * compositionRuntime.deckLoudness(n.active)) < 1e-5)''',
                               arg=[1, 0.5, 1, 1])
        page.keyboard.press('k')
        self.assertEqual(self.snapshot(page)['panelLevels'], [1, 0.6, 1, 1])

        # The slider sets the chosen panel's level too.
        page.keyboard.press('4')
        self.assertEqual(page.get_attribute('#panel-volume', 'aria-label'), 'Panel 4 volume')
        page.evaluate('''() => { const s = document.querySelector('#panel-volume'); s.value = '30';
          s.dispatchEvent(new Event('input', {bubbles: true})); s.dispatchEvent(new Event('change', {bubbles: true})); }''')
        self.assertEqual(self.snapshot(page)['panelLevels'], [1, 0.6, 1, 0.3])

        # Muting panel 3 silences it while the other three keep sounding.
        page.keyboard.press('3')
        page.keyboard.press('x')
        self.assertEqual(self.snapshot(page)['mutedPanels'], [2])
        self.wait_levels(page, "l['loop-3'].out < 0.0001 && ['loop-1', 'loop-2', 'loop-4'].every(id => l[id].out > 0.0003)")
        page.keyboard.press('x')
        self.wait_levels(page, "Object.values(l).every(p => p.out > 0.0003)")

        # The master level drives the master bus; M turns all sound off and on.
        page.evaluate('''() => { const s = document.querySelector('#volume'); s.value = '35';
          s.dispatchEvent(new Event('input', {bubbles: true})); }''')
        page.wait_for_function('() => Math.abs(compositionRuntime.master.volume.gain.value - 0.35) < 0.01')
        self.assertEqual(self.snapshot(page)['volume'], 0.35)
        page.keyboard.press('m')
        page.wait_for_function('() => compositionRuntime.master.volume.gain.value < 0.001')
        page.keyboard.press('m')
        page.wait_for_function('() => Math.abs(compositionRuntime.master.volume.gain.value - 0.35) < 0.01')


if __name__ == '__main__':
    unittest.main()
