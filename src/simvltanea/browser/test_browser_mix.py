"""Panels that listen to each other: ducking and crossfades from the loudness envelopes.

browser.mix.js is pure and runs in Node on synthetic 10 Hz envelopes, the same shape the library
manifest carries (rms_envelope, envelope_hz, lufs_integrated, peak_dbfs). The proofs cover:

* off by default: interaction 0 leaves every panel at unity, live and in the export;
* a steady panel yields when another peaks above it, by up to 12 dB at full interaction, half that at 50;
* loudness matching comes first, so two clips recorded far apart but matched do not duck each other;
* a muted, silent or envelope-less panel never makes another yield;
* the yield attacks fast and releases slowly, and the envelope wraps as the clip loops;
* the live follower and the export's ducking track give the same gains for the same input;
* equal-power crossfades keep the summed power at one, and the live runtime crosses with them;
* the export schedules the ducking on each panel's gain, the same points every render;
* the interaction is saved with the composition (file and link), left out at 0 so older files keep
  their bytes, and refused when malformed;
* the same input gives the same bytes;
* in the staged Studio (headless Chromium), a quiet steady panel yields while a bursting panel peaks
  when ?listen=100, never when the interaction is off, and the slider and the address follow the value.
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
from pathlib import Path

from simvltanea import subprocess_retry as retry

HERE = Path(__file__).parent
MIX = HERE / 'browser.mix.js'
FORMAT = 'simvltanea.composition/2'


def node(body: str, payload=None):
    script = ("const M = require(process.argv[1] + '/browser.mix.js'); let input = '';\n"
              "process.stdin.on('data', chunk => { input += chunk; }).on('end', () => {\n"
              "  const data = input ? JSON.parse(input) : null;\n" + body + "\n});")
    completed = retry.run(['node', '-e', script, str(HERE)], input=json.dumps(payload),
                          capture_output=True, text=True, timeout=60)
    if completed.returncode:
        raise AssertionError(completed.stderr)
    return json.loads(completed.stdout)


def clip(envelope, lufs=-20.0, peak=-3.0, has_audio=True):
    return {'has_audio': has_audio, 'envelope_hz': 10, 'rms_envelope': envelope,
            'lufs_integrated': lufs if has_audio else None, 'peak_dbfs': peak if has_audio else None}


def steady(level, seconds):
    return [level] * int(seconds * 10)


def burst(base, peak, seconds, start, end):
    return [peak if start * 10 <= index < end * 10 else base for index in range(int(seconds * 10))]


def segments(seconds, offset=0.0, rate=1.0):
    return [{'start': 0, 'end': seconds, 'offset': offset, 'rate': rate}]


def db(gain):
    return 20 * math.log10(gain)


TRACK = "const out = M.duckingTrack(data.tracks, data.interaction, data.seconds);\n" \
        "process.stdout.write(JSON.stringify(out.map(points => Array.from(points))));"


class DuckingTests(unittest.TestCase):
    """The ducking rule on synthetic envelopes."""

    def track(self, tracks, interaction, seconds):
        return node(TRACK, {'tracks': tracks, 'interaction': interaction, 'seconds': seconds})

    def test_interaction_is_off_by_default_and_leaves_every_panel_at_unity(self):
        quiet, loud = clip(steady(0.05, 4)), clip(burst(0.05, 0.9, 4, 1, 2))
        tracks = [{'asset': quiet, 'segments': segments(4)}, {'asset': loud, 'segments': segments(4)}]
        out = self.track(tracks, 0, 4)
        self.assertEqual(len(out), 2)
        self.assertEqual({len(points) for points in out}, {41})
        self.assertEqual({value for points in out for value in points}, {1.0})
        defaults = node('process.stdout.write(JSON.stringify([M.INTERACTION_DEFAULT, M.duckTargets([-10, -40], 0),'
                        ' M.parseInteraction(null), M.parseInteraction("abc"), M.parseInteraction("101"),'
                        ' M.parseInteraction("40")]));')
        self.assertEqual(defaults, [0, [0, 0], 0, 0, 0, 40])

    def test_a_steady_panel_yields_when_another_peaks_and_comes_back(self):
        quiet, loud = clip(steady(0.05, 6)), clip(burst(0.05, 0.8, 6, 2, 3))
        tracks = [{'asset': quiet, 'segments': segments(6)}, {'asset': loud, 'segments': segments(6)}]
        full = self.track(tracks, 100, 6)
        steady_panel, peaking_panel = full
        # Before the peak the two are level: nobody yields.
        self.assertEqual(steady_panel[:20], [1.0] * 20)
        # During the peak (0.8 is 24 dB over 0.05): the steady panel reaches the full 12 dB yield.
        self.assertAlmostEqual(db(min(steady_panel[20:31])), -12.0, delta=0.05)
        self.assertLess(db(steady_panel[22]), -11.0, 'the attack takes hold within 0.2 s')
        # The peaking panel itself never yields.
        self.assertEqual(set(peaking_panel), {1.0})
        # After the peak it comes back slowly (release 0.6 s), and is home within two seconds.
        self.assertLess(steady_panel[31], steady_panel[33])
        self.assertLess(db(steady_panel[32]), -3.0, 'the release is slower than the attack')
        self.assertGreater(steady_panel[52], 0.97)
        # Half the interaction, half the depth.
        half = self.track(tracks, 50, 6)[0]
        self.assertAlmostEqual(db(min(half)), -6.0, delta=0.05)

    def test_depth_follows_how_far_the_other_panel_stands_above(self):
        out = node('process.stdout.write(JSON.stringify([[-30, -24], [-30, -36], [-30, -18], [-30, -6], [-30, -30],'
                   ' [null, -10], [-80, -70], [-20, -26, -8]].map(levels => M.duckTargets(levels, 100))));')
        # 6 dB above: half depth; below: none; 12 dB or more above: full; level: none.
        self.assertEqual(out[0], [6.0, 0])
        self.assertEqual(out[1], [0, 6.0])
        self.assertEqual(out[2], [12.0, 0])
        self.assertEqual(out[3], [12.0, 0])
        self.assertEqual(out[4], [0, 0])
        # A panel taking no part neither yields nor makes others yield.
        self.assertEqual(out[5], [0, 0])
        # Nothing above the silence floor peaks.
        self.assertEqual(out[6], [0, 0])
        # Each panel yields to the loudest other panel.
        self.assertEqual(out[7], [12.0, 12.0, 0])

    def test_a_panel_that_takes_the_lead_comes_back_at_once(self):
        # B sits 12 dB under A for two seconds (so it yields fully), then bursts 12 dB over A.
        a = clip(steady(0.2, 4))
        b = clip([0.05] * 20 + [0.8] * 20)
        out = self.track([{'asset': a, 'segments': segments(4)}, {'asset': b, 'segments': segments(4)}], 100, 4)
        self.assertAlmostEqual(db(out[1][19]), -12.0, delta=0.05)
        # Leading, B is back within 0.3 s at the attack (the 0.6 s release would still hold it 7 dB down);
        # A yields as fast.
        self.assertGreater(out[1][22], 0.95)
        self.assertLess(db(out[0][22]), -11.0)
        leaders = node('process.stdout.write(JSON.stringify([[-10, -20], [-20, -20], [-10, null], [-10], [-70, -80],'
                       ' [-30, -10, -10]].map(M.leadingPanels)));')
        self.assertEqual(leaders, [[True, False], [False, False], [False, False], [False], [False, False],
                                   [False, False, False]])

    def test_loudness_matching_comes_before_comparing(self):
        # The same programme recorded 18 dB apart: matched, neither stands above the other.
        loud = clip(steady(0.4, 3), lufs=-8.0, peak=-2.0)
        soft = clip(steady(0.4 / 10 ** (18 / 20), 3), lufs=-26.0, peak=-20.0)
        tracks = [{'asset': loud, 'segments': segments(3)}, {'asset': soft, 'segments': segments(3)}]
        out = self.track(tracks, 100, 3)
        self.assertGreater(min(out[0] + out[1]), 0.999)
        levels = node('process.stdout.write(JSON.stringify(data.map(asset => M.levelDb(asset, 1.0))));', [loud, soft])
        self.assertAlmostEqual(levels[0], levels[1], places=6)

    def test_muted_silent_and_unmeasured_panels_never_make_another_yield(self):
        quiet, loud = clip(steady(0.05, 3)), clip(steady(0.9, 3))
        silent = clip(steady(0.0, 3), has_audio=False)
        cases = {
            'muted': [{'asset': quiet, 'segments': segments(3)}, {'asset': loud, 'segments': segments(3), 'muted': True}],
            'silent': [{'asset': quiet, 'segments': segments(3)}, {'asset': silent, 'segments': segments(3)}],
            'unmeasured': [{'asset': quiet, 'segments': segments(3)}, {'asset': None, 'segments': segments(3)}],
            'held': [{'asset': quiet, 'segments': segments(3)}, {'asset': loud, 'segments': []}],
        }
        for name, tracks in cases.items():
            with self.subTest(name):
                out = self.track(tracks, 100, 3)
                self.assertEqual({value for points in out for value in points}, {1.0})

    def test_the_envelope_wraps_as_the_clip_loops_and_follows_the_segment(self):
        # A 1 s clip peaking in its second half, looped for 3 s, against a steady panel.
        loud = clip(burst(0.05, 0.8, 1, 0.5, 1))
        quiet = clip(steady(0.05, 1))
        tracks = [{'asset': quiet, 'segments': segments(3)}, {'asset': loud, 'segments': segments(3)}]
        out = self.track(tracks, 100, 3)[0]
        for cycle in range(3):
            self.assertLess(db(out[cycle * 10 + 8]), -10.0, f'the peak in cycle {cycle} makes the steady panel yield')
        # Starting the loud loop half way through its cycle moves the yield half a second earlier.
        shifted = [{'asset': quiet, 'segments': segments(3)}, {'asset': loud, 'segments': segments(3, offset=0.5)}]
        early = self.track(shifted, 100, 3)[0]
        self.assertLess(db(early[3]), -10.0)
        self.assertEqual(out[3], 1.0)
        levels = node('const a = data; process.stdout.write(JSON.stringify([M.levelDb(a, 0.7), M.levelDb(a, 1.7),'
                      ' M.levelDb(a, -0.3), M.levelDb(a, 0.2), M.levelDb(null, 1), M.levelDb(a, NaN)]));', loud)
        self.assertEqual(levels[0], levels[1])
        self.assertEqual(levels[0], levels[2])
        self.assertLess(levels[3], levels[0])
        self.assertEqual(levels[4:], [None, None])

    def test_the_live_follower_and_the_export_track_agree(self):
        quiet, loud = clip(steady(0.05, 4)), clip(burst(0.05, 0.8, 4, 1, 2))
        tracks = [{'asset': quiet, 'segments': segments(4)}, {'asset': loud, 'segments': segments(4)}]
        out = node(r'''
const exported = M.duckingTrack(data.tracks, 70, 4).map(points => Array.from(points));
const ducker = M.createDucker(), live = [[], []];
for (let k = 0; k <= 40; k++) {
  const levels = data.tracks.map(track => M.levelDb(track.asset, k / 10));
  ducker.step(['a', 'b'], levels, 70, 0.1).forEach((gain, index) => live[index].push(gain));
}
// A slot that leaves is forgotten; it starts again from unity.
ducker.step(['b'], [-20], 70, 0.1);
process.stdout.write(JSON.stringify({exported, live, forgotten: ducker.reduction('a')}));''', {'tracks': tracks})
        self.assertEqual(out['exported'], out['live'])
        self.assertEqual(out['forgotten'], 0)

    def test_the_same_input_gives_the_same_bytes(self):
        quiet, loud = clip(steady(0.05, 5)), clip(burst(0.03, 0.7, 5, 1.2, 2.9))
        tracks = [{'asset': quiet, 'segments': segments(5)}, {'asset': loud, 'segments': segments(5, offset=0.3)},
                  {'asset': clip(burst(0.2, 0.05, 5, 2, 4)), 'segments': segments(5, rate=1.0)}]
        script = "process.stdout.write(JSON.stringify(M.duckingTrack(data.tracks, 65, 5).map(p => Array.from(p))));"
        first = node(script, {'tracks': tracks})
        second = node(script, {'tracks': tracks})
        digest = lambda value: hashlib.sha256(json.dumps(value).encode()).hexdigest()
        self.assertEqual(digest(first), digest(second))
        self.assertTrue(any(value < 1 for points in first for value in points))

    def test_malformed_input_is_refused_plainly(self):
        out = node(r'''
const attempt = fn => { try { fn(); return null; } catch (error) { return error.name; } };
process.stdout.write(JSON.stringify([attempt(() => M.duckingTrack(null, 50, 1)),
  attempt(() => M.duckingTrack([], 50, 0)), [0, 100, 50, 101, -1, 2.5, '40', null].map(M.normalizeInteraction)]));''')
        self.assertEqual(out[:2], ['TypeError', 'RangeError'])
        self.assertEqual(out[2], [0, 100, 50, None, None, None, None, None])


class CrossfadeTests(unittest.TestCase):
    """Equal-power crossfades at clip changes."""

    def test_equal_power_keeps_the_summed_power_at_one(self):
        out = node('process.stdout.write(JSON.stringify([-0.5, 0, 0.1, 0.25, 0.5, 0.75, 0.9, 1, 2, NaN]'
                   '.map(M.equalPowerWeights)));')
        self.assertEqual(out[0], {'outgoing': 1, 'incoming': 0})
        self.assertEqual(out[1], {'outgoing': 1, 'incoming': 0})
        self.assertEqual(out[7], {'outgoing': 0, 'incoming': 1})
        self.assertEqual(out[8], {'outgoing': 0, 'incoming': 1})
        self.assertEqual(out[9], {'outgoing': 1, 'incoming': 0})
        for weights in out:
            self.assertAlmostEqual(weights['outgoing'] ** 2 + weights['incoming'] ** 2, 1.0, places=12)
        self.assertAlmostEqual(out[4]['incoming'], math.sqrt(0.5), places=12)
        # A linear fade would dip to half power (-3 dB) at the midpoint; this does not.
        self.assertAlmostEqual(out[4]['outgoing'] + out[4]['incoming'], math.sqrt(2), places=12)

    def test_the_live_runtime_crosses_clips_with_equal_power(self):
        out = node(r'''
const {Session} = require(process.argv[1] + '/browser.live.js');
const deck = () => ({media: {muted: false, dataset: {}, style: {opacity: '1'}}, weight: 1, binding: null});
const session = Object.create(Session.prototype), outgoing = deck(), incoming = deck();
incoming.weight = 0;
const node = {id: 'one', decks: [outgoing, incoming], active: outgoing, resting: false};
Object.assign(session, {nodes: new Map([['one', node]]), audio: {enabled: true, context: {state: 'running', currentTime: 0}},
  sound: {enabled: true}, running: true, options: {}, effectsEnabled: false, proof: null, clock: {simTime: 0}});
const seen = [];
session.fade = {node, outgoing, incoming, began: 10, duration: 2, finish() { seen.push('finished'); }};
for (const time of [10, 10.5, 11, 11.5]) {
  session.tick(time);
  seen.push({time, outgoing: outgoing.weight, incoming: incoming.weight, expected: M.equalPowerWeights((time - 10) / 2)});
}
session.tick(12);
seen.push({outgoing: outgoing.weight, incoming: incoming.weight, fade: session.fade});
process.stdout.write(JSON.stringify(seen));''')
        for step in out[:4]:
            self.assertAlmostEqual(step['outgoing'], step['expected']['outgoing'], places=12)
            self.assertAlmostEqual(step['incoming'], step['expected']['incoming'], places=12)
        self.assertEqual(out[4], 'finished')
        self.assertEqual(out[5], {'outgoing': 0, 'incoming': 1, 'fade': None})


class PanelLevelTests(unittest.TestCase):
    """A panel's level through a clip change comes from every deck it sounds (Codex review of #223, #310)."""

    def level(self, decks):
        return node('process.stdout.write(JSON.stringify(M.panelLevelDb(data)));', decks)

    def test_a_loud_incoming_deck_leads_its_panel_through_the_crossfade(self):
        quiet, loud = clip(steady(0.05, 3)), clip(steady(0.9, 3))
        alone = self.level([{'asset': quiet, 'seconds': 1, 'weight': 1}])
        crossing = self.level([{'asset': quiet, 'seconds': 1, 'weight': math.cos(math.pi / 4)},
                               {'asset': loud, 'seconds': 0.2, 'weight': math.sin(math.pi / 4)}])
        loud_alone = self.level([{'asset': loud, 'seconds': 0.2, 'weight': 1}])
        self.assertGreater(crossing, alone + 20)
        # Each deck counts at its crossfade weight: -3 dB at the midpoint of an equal-power fade.
        self.assertAlmostEqual(crossing, loud_alone + 20 * math.log10(math.sin(math.pi / 4)), places=9)
        # A deck at weight 0 (not yet entered) takes no part.
        self.assertEqual(self.level([{'asset': quiet, 'seconds': 1, 'weight': 1}, {'asset': loud, 'seconds': 0, 'weight': 0}]),
                         alone)

    def test_an_analyser_deck_does_not_rescale_an_enveloped_deck(self):
        # CodeRabbit review of 2b52d7b on #310: through a crossfade one deck reads its envelope and the other
        # the analyser. The analyser's decaying maximum must not change the envelope's scale: its loudest
        # sample stays exactly 1, tick after tick.
        out = node('''const meter = M.createEnergyMeter(), asset = data;
          const peak = [];
          for (let tick = 0; tick < 5; tick += 1) { peak.push(meter.envelope(asset, 1.25)); meter.analyser(0); }
          const alone = M.createEnergyMeter();
          process.stdout.write(JSON.stringify({peak, quiet: meter.envelope(asset, 0), alone: alone.envelope(asset, 0),
            analyser: [alone.analyser(0.2), alone.analyser(0.1), alone.analyser(0)]}));''',
                   clip(burst(0.02, 0.1, 3, 1.2, 1.3)))
        self.assertEqual(out['peak'], [1, 1, 1, 1, 1])
        self.assertAlmostEqual(out['quiet'], 0.2, places=12)
        self.assertEqual(out['quiet'], out['alone'])
        # The analyser keeps its own adaptive maximum: a new loudest reading is 1, a later one is relative to it.
        self.assertEqual(out['analyser'][0], 1)
        self.assertAlmostEqual(out['analyser'][1], 0.1 / (0.2 * 0.995), places=12)
        self.assertEqual(out['analyser'][2], 0)

    def test_a_deck_without_an_envelope_never_stands_in_as_a_leader(self):
        quiet = clip(steady(0.01, 3))
        # An incoming clip without audio (null level) at full weight: the panel keeps the measured deck's level.
        self.assertEqual(self.level([{'asset': quiet, 'seconds': 1, 'weight': 0.5}, {'asset': None, 'seconds': 1, 'weight': 1}]),
                         self.level([{'asset': quiet, 'seconds': 1, 'weight': 0.5}]))
        self.assertIsNone(self.level([{'asset': None, 'seconds': 1, 'weight': 1}]))
        self.assertIsNone(self.level([]))
        # Fed to the ducker, a null panel makes no one yield: [null, -20] stays a panel at unity.
        targets = node('process.stdout.write(JSON.stringify(M.duckTargets([M.panelLevelDb(data), -20], 100)));',
                       [{'asset': None, 'seconds': 1, 'weight': 1}])
        self.assertEqual(targets, [0, 0])

    def test_the_studio_measures_panels_with_it(self):
        source = (HERE / 'browser.studio.js').read_text(encoding='utf-8')
        self.assertIn('Mix.panelLevelDb(node.decks', source)


class ExportDuckingTests(unittest.TestCase):
    """The export schedules the ducking on each panel's gain."""

    def test_render_sound_ramps_each_panel_through_its_ducking_points(self):
        out = node(r'''
const E = require(process.argv[1] + '/browser.export.js');
const renders = [];
function makeContext() {
  const log = [];
  class Param { constructor(name) { this.name = name; this.value = 0; }
    setValueAtTime(v, t) { log.push([this.name, 'set', v, t]); }
    linearRampToValueAtTime(v, t) { log.push([this.name, 'ramp', v, t]); } }
  let gains = 0;
  globalThis.OfflineAudioContext = class {
    constructor(options) { this.options = options; this.destination = {}; }
    createGain() { const node = {gain: new Param(`gain-${gains++}`), connect() {}}; return node; }
    createStereoPanner() { return {pan: new Param('pan'), connect() {}}; }
    createBufferSource() { return {playbackRate: new Param('rate'), connect() {}, start() {}}; }
    async decodeAudioData() { return null; }
    async startRendering() { return {getChannelData: () => new Float32Array(this.options.length)}; }
  };
  return log;
}
(async () => {
  const plan = {fps: 24, frames: 48, layout_keyframes: [{layouts: {landscape: {cells: [
      {loop: 'a', rect: ['0', '0', '1/2', '1']}, {loop: 'b', rect: ['1/2', '0', '1/2', '1']}]}}}],
    tracks: [{id: 'a', spans: [{frame: 0, source: 's1', source_offset: '0', rate: '1', held: false}]},
             {id: 'b', spans: [{frame: 0, source: 's2', source_offset: '0', rate: '1', held: false}]}]};
  const sources = new Map([['s1', {}], ['s2', {}]]);
  const request = {seconds: 2, orientation: 'landscape'};
  for (let run = 0; run < 2; run++) {
    const log = makeContext();
    const automation = [Float64Array.from([1, 0.5, 0.25]), Float64Array.from([1, 1, 1])];
    await E.renderSound(plan, request, sources, {volume: 0.7, gains: [0.8, 0.4], automation, automationHz: 10}, null);
    renders.push(log);
  }
  const plain = makeContext();
  await E.renderSound(plan, request, sources, {volume: 0.7, gains: [0.8, 0.4]}, null);
  process.stdout.write(JSON.stringify({renders, plain}));
})();''')
        first = out['renders'][0]
        self.assertEqual(out['renders'][1], first, 'the same mix schedules the same points')
        names = list(dict.fromkeys(event[0] for event in first))
        self.assertEqual(len(names), 2, 'one automated gain per panel')
        panel, other = ([event for event in first if event[0] == name] for name in names)
        self.assertEqual([event[1] for event in panel], ['set', 'ramp', 'ramp'])
        self.assertEqual([round(event[2], 9) for event in panel], [0.8, 0.4, 0.2])
        self.assertEqual([round(event[3], 9) for event in panel], [0, 0.1, 0.2])
        self.assertEqual([round(event[2], 9) for event in other], [0.4, 0.4, 0.4])
        self.assertEqual(out['plain'], [], 'without interaction nothing is scheduled')


class CompositionInteractionTests(unittest.TestCase):
    """The interaction is saved with the composition."""

    def studio(self, body, payload=None):
        script = ("const S = require(process.argv[1] + '/browser.studio.js'); let input = '';\n"
                  "process.stdin.on('data', chunk => { input += chunk; }).on('end', () => {\n"
                  "  const data = input ? JSON.parse(input) : null;\n" + body + "\n});")
        completed = retry.run(['node', '-e', script, str(HERE)], input=json.dumps(payload),
                              capture_output=True, text=True, timeout=60)
        if completed.returncode:
            raise AssertionError(completed.stderr)
        return json.loads(completed.stdout)

    def test_file_and_link_carry_the_interaction_and_leave_it_out_when_off(self):
        out = self.studio(r'''
const base = {format: 'simvltanea.composition/1', name: 'Rooms', seed: 12, roll: 2, mix: 's1.2.3'};
const on = S.compositionFile({...base, interaction: 40}), off = S.compositionFile({...base, interaction: 0});
const parsed = S.parseCompositionFile(on);
process.stdout.write(JSON.stringify({on, off, plain: S.compositionFile(base), parsed,
  link: S.compositionSearch(parsed), back: S.compositionFile(S.compositionFromSearch('?' + S.compositionSearch(parsed))),
  older: S.parseCompositionFile(off).interaction,
  links: ['?seed=1&listen=55', '?seed=1&listen=101', '?seed=1&listen=-4', '?seed=1&listen=x', '?seed=1']
    .map(q => S.compositionFromSearch(q).interaction)}));''')
        on = json.loads(out['on'])
        self.assertEqual(on['interaction'], 40)
        self.assertEqual(list(on)[-1], 'interaction', 'the new field is last, after every older one')
        self.assertNotIn('interaction', json.loads(out['off']))
        self.assertEqual(out['off'], out['plain'], 'a composition without interaction keeps its exact bytes')
        self.assertEqual(out['parsed']['interaction'], 40)
        self.assertEqual(out['link'], 'seed=12&rv=2&mix=s1.2.3&listen=40&name=Rooms')
        self.assertEqual(out['back'], out['on'], 'the link and the file carry the same record')
        self.assertEqual(out['older'], 0)
        self.assertEqual(out['links'], [55, 0, 0, 0, 0])

    def test_a_malformed_interaction_is_refused_with_a_reason(self):
        out = self.studio(r'''
process.stdout.write(JSON.stringify([101, -1, 2.5, '40', null, true].map(value => {
  try { S.normalizeComposition({format: 'simvltanea.composition/1', seed: 1, interaction: value}); return null; }
  catch (error) { return error.message; }
})));''')
        for message in out:
            self.assertEqual(message, 'This composition cannot be opened: the interaction must be a whole number from 0 to 100.')


class StudioDuckingBrowserTests(unittest.TestCase):
    """Two library clips in the staged Studio: one steady and quiet, one that bursts once a cycle."""

    @classmethod
    def setUpClass(cls):
        from playwright.sync_api import sync_playwright
        from simvltanea.browser import stage_studio
        from simvltanea.browser import test_browser_studio as studio_proofs
        from simvltanea.browser.silent_browser import silent_launch
        from simvltanea.browser.test_browser_runtime import browser_executable
        from simvltanea.paths import WORK_DIR
        from tools.media.build_boomerangs import audio_facts
        from tools.publishing.stage_library_site import stage_library_site
        cls.studio_proofs = studio_proofs
        root = WORK_DIR / 'browser-studio-mix'
        library, sites, raw = root / 'library', root / 'sites', root / 'raw'
        raw.mkdir(parents=True, exist_ok=True)
        for path in (library, sites):
            if path.exists():
                shutil.rmtree(path)
        (library / 'clips').mkdir(parents=True)
        # A steady tone at -50 dBFS (loudness matching may lift it only 12 dB) and a tone that bursts
        # from -40 to -6 dBFS for half a second of every two.
        voices = (('steady', '0.003162*sin(2*PI*440*t)'),
                  ('burst', 'if(between(mod(t\\,2)\\,0.6\\,1.1)\\,0.5\\,0.01)*sin(2*PI*520*t)'))
        clips = []
        for number, (name, expression) in enumerate(voices):
            source = raw / f'{name}.mp4'
            if not source.exists():
                retry.run([studio_proofs.tool('ffmpeg'), '-v', 'error', '-y', '-f', 'lavfi', '-i',
                           f'testsrc2=size=192x144:rate=24,hue=h={number * 90}', '-f', 'lavfi', '-i',
                           f'aevalsrc={expression}:s=48000', '-t', '2', '-c:v', 'libx264', '-preset', 'ultrafast',
                           '-pix_fmt', 'yuv420p', '-c:a', 'aac', '-ac', '1', '-b:a', '128k', '-shortest',
                           '-map_metadata', '-1', '-movflags', '+faststart', str(source)], check=True, timeout=300)
            data = source.read_bytes()
            clip_id = hashlib.sha256(data).hexdigest()[:12]
            (library / 'clips' / f'{clip_id}.mp4').write_bytes(data)
            seconds = round(float(studio_proofs.probe(source)['format']['duration']), 3)
            clips.append({'id': clip_id, 'file': f'clips/{clip_id}.mp4', 'width': 192, 'height': 144,
                          'orientation': 'landscape', 'duration_seconds': seconds, 'bytes': len(data),
                          **audio_facts(source, seconds, True), 'voice': name})
        clips.sort(key=lambda item: item['id'])
        cls.voices = [clip.pop('voice') for clip in clips]
        manifest = {'schema': 'simvltanea.public-demo/1', 'clips': clips}
        (library / 'manifest.json').write_text(json.dumps(manifest, indent=2) + '\n', encoding='utf-8')
        studio = sites / 'studio-out'
        stage_studio(studio)
        stage_library_site(studio, library, sites / 'good')
        cls.server = http.server.ThreadingHTTPServer(('127.0.0.1', 0),
                                                     functools.partial(studio_proofs.QuietHandler, directory=str(sites)))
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

    def open(self, query):
        from simvltanea.browser.silent_browser import init_script as silent_init_script
        context = self.browser.new_context(viewport={'width': 1280, 'height': 720})
        self.addCleanup(context.close)
        page = context.new_page()
        page.errors = []
        page.on('pageerror', lambda error: page.errors.append(str(error)))
        page.add_init_script(silent_init_script())
        page.goto(f'{self.origin}/good/watch.html{query}')
        page.wait_for_function('() => window.SimvltaneaStudio && window.SimvltaneaStudio.snapshot && '
                               'window.compositionRuntime && SimvltaneaStudio.snapshot().seed !== null')
        self.addCleanup(lambda: self.assertEqual(page.errors, []))
        self.studio_proofs.StudioBrowserTests.playing(self, page, 2)
        return page

    def sample(self, page, seconds=4.5):
        """Each panel's ducking factor and mix gain, read every 50 ms for `seconds` (two clip cycles)."""
        return page.evaluate('''async seconds => {
          const reads = [];
          for (let at = 0; at < seconds * 1000; at += 50) {
            const snap = SimvltaneaStudio.snapshot(), nodes = [...compositionRuntime.nodes.values()];
            reads.push({ducking: snap.ducking, gains: nodes.map(n => n.targetGain)});
            await new Promise(resolve => setTimeout(resolve, 50));
          }
          return reads;
        }''', seconds)

    def test_a_quiet_panel_yields_while_the_other_peaks_only_when_they_listen(self):
        steady = self.voices.index('steady')
        page = self.open(f'?seed=1&mix=s{steady}.{1 - steady}&evolve=0&fx=0&listen=100')
        self.assertEqual(page.evaluate('SimvltaneaStudio.snapshot().interaction'), 100)
        self.assertEqual((page.input_value('#mix-listen'), page.text_content('#mix-listen-value')), ('100', '100%'))
        reads = [read for read in self.sample(page) if len(read['ducking']) == 2]
        quiet = [read['ducking'][0] for read in reads]
        loud = [read['ducking'][1] for read in reads]
        self.assertGreater(len(quiet), 40)
        # Once a cycle the bursting panel peaks far above: the steady panel yields close to the full 12 dB...
        self.assertLess(db(min(quiet)), -9.0, quiet)
        # ...and between bursts it comes back.
        self.assertGreater(max(quiet), 0.9, quiet)
        # While the steady panel yields, the bursting panel (the one peaking) plays at full level; between
        # its bursts it is the quieter one and yields in turn.
        self.assertTrue(any(db(q) < -9.0 and l > 0.99 for q, l in zip(quiet, loud)), list(zip(quiet, loud)))
        self.assertLess(min(loud), 0.9, loud)
        # The yield is in the gain the runtime plays: no mix gain above its ducking factor.
        for read in reads:
            self.assertLessEqual(read['gains'][0], read['ducking'][0] + 1e-6)

        # The slider turns it off: the address forgets ?listen and every panel is back at unity.
        page.evaluate('''() => { const slider = document.querySelector('#mix-listen');
          slider.value = '0'; slider.dispatchEvent(new Event('input', {bubbles: true})); }''')
        self.assertNotIn('listen=', page.evaluate('location.search'))
        self.assertEqual(page.text_content('#mix-listen-value'), 'Off')
        page.wait_for_function('() => SimvltaneaStudio.snapshot().ducking.every(value => value > 0.999)', timeout=5000)

    def test_off_by_default_nobody_yields(self):
        steady = self.voices.index('steady')
        page = self.open(f'?seed=1&mix=s{steady}.{1 - steady}&evolve=0&fx=0')
        self.assertEqual(page.evaluate('SimvltaneaStudio.snapshot().interaction'), 0)
        self.assertEqual(page.text_content('#mix-listen-value'), 'Off')
        values = {value for read in self.sample(page, 2.5) for value in read['ducking']}
        self.assertEqual(values, {1})


if __name__ == '__main__':
    unittest.main()
