"""The play modes in the browser (#285): browser.play.js held to byte parity with Python's play engine.

One table of requests (a pool, a loop count, a mode or a full configuration, a seed, a family and its layouts,
a duration) runs through Python's ``schedule_play`` and through ``SimvltaneaPlay.schedulePlay``, in Node and in
headless Chromium. Every preset ``python3 -m tools.media.play_state --list-modes`` lists is run with several
seeds and loop counts, over pools at the edges the play tests use (empty, one clip, exactly N clips, never-tagged
clips, a pool with every exclusion reason, a pool larger than ``limits.max_candidates``) and every path shape and
setting a preset does not reach (playlist, follow, diverge, pingpong, swaps, pins, anchors, cue encoding, missing
values). For every request the three answers must be the same text: the schedule (initial clips, every change),
the order and the clocks, or the same refusal.

The pieces are held to Python on their own as well: SHA-256 and the counter draws, the integer softmax, the seeded
sample and shuffle, configuration validation and its messages, eligibility, capture times, and the library
records the Studio plays. What the port does not cover throws PlayUnportedError, and that is tested too.

Node runs through subprocess_retry (docs/governance/TEST_CHILD_PROCESSES.md). Chromium and Node are required:
nothing skips.
"""
from __future__ import annotations

import hashlib
import json
import shutil
import sys
import unittest
from pathlib import Path
from typing import Any

from simvltanea import subprocess_retry as retry
from simvltanea.authoring import play_engine as pe
from simvltanea.authoring import play_library as pl
from simvltanea.authoring.play_config import PlayError, validate_config
from simvltanea.authoring.play_order import parse_captured_at
from simvltanea.authoring.play_pool import eligible_pool
from simvltanea.authoring.play_presets import PRESET_TABLE, descriptions, get_preset
from simvltanea.authoring.play_rng import draw64, sample_indices, shuffled, weighted_pick
from simvltanea.authoring.test_gravity_pool import make_pool, strip_tags
from simvltanea.browser.silent_browser import silent_launch
from simvltanea.browser.test_browser_runtime import browser_executable

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
PLAY = HERE / 'browser.play.js'
SEEDS = (0, 1, 'text', 2 ** 53 - 1)
FIELDS = (('authored', 2), ('authored', 3), ('authored', 7), ('strips', 5), ('strips', 12))
PLAIN = {'novelty': 0.0, 'recency': 0.0, 'cooldown': 0.0}

# Each call is [function name, *JSON arguments]; the answer is {ok, value} or {ok: false, name, message}.
DRIVER = r'''
const P = require(process.argv[1]);
let input = '';
process.stdin.on('data', chunk => { input += chunk; }).on('end', () => {
  const calls = JSON.parse(input);
  process.stdout.write(JSON.stringify(calls.map(([name, ...args]) => {
    try { return {ok: true, value: P[name](...args)}; }
    catch (error) { return {ok: false, name: error.name, message: error.message}; }
  })));
});
'''
# The schedule requests, in a page or in Node: [pool index, n, mode, seed, family, seconds] -> the same answer shape.
SCHEDULES = r'''
(P, pools, layouts, requests) => requests.map(([pool, n, mode, seed, family, seconds]) => {
  try {
    const result = P.schedulePlay(pools[pool], n, mode, {seed, durationSeconds: seconds, fps: 24, family,
      layouts: layouts[`${family}:${n}`] || null});
    const value = {initial: result.schedule.initial, changes: result.schedule.changes, order: result.order,
      loop_ids: result.loop_ids, frames: result.schedule.frames};
    if (result.clocks) value.clocks = result.clocks.map(clock => [clock.loop, clock.rate, clock.offset]);
    return JSON.stringify({ok: true, value});
  } catch (error) { return JSON.stringify({ok: false, name: error.name, message: error.message}); }
})
'''
NODE_SCHEDULES = (f'const P = require(process.argv[1]); const run = {SCHEDULES};\n'
                  "let input = ''; process.stdin.on('data', c => { input += c; }).on('end', () => {\n"
                  '  const {pools, layouts, requests} = JSON.parse(input);\n'
                  '  process.stdout.write(JSON.stringify(run(P, pools, layouts, requests))); });\n')


def node(script: str, payload: Any) -> Any:
    executable = shutil.which('node')
    if not executable:
        raise RuntimeError('Node.js 22 is required for play-mode parity (no skip substituted)')
    done = retry.run([executable, '-e', script, str(PLAY)], input=json.dumps(payload), capture_output=True, text=True,
                     timeout=600)
    if done.returncode:
        raise AssertionError(done.stderr)
    return json.loads(done.stdout)


def calls(*items: list) -> list[dict]:
    return node(DRIVER, list(items))


def tagged_eligible(count: int) -> list[dict]:
    eligible = pe.eligible_pool(make_pool(120), get_preset('sticky')['exclusion'])[0]
    return [r for r in eligible if 'captured_at' in r][:count]


def python_answer(pool: list, n: int, mode: Any, seed: Any, family: str, seconds: float) -> str:
    try:
        config = get_preset(mode) if isinstance(mode, str) else mode
        result = pe.schedule_play(list(pool), n, config, seconds, 24, seed,
                                  layout_preset='strips' if family == 'strips' else None)
    except PlayError as error:
        return json.dumps({'ok': False, 'name': 'PlayError', 'message': str(error)})
    schedule = result['schedule']
    value = {'initial': schedule.initial, 'changes': schedule.changes, 'order': result['order'],
             'loop_ids': schedule.loop_ids, 'frames': schedule.frames}
    if result['config']['clocking']['mode'] != 'off':
        value['clocks'] = [[loop['id'], loop['rate'], loop['offset']] for loop in result['state']['loops']]
    return json.dumps({'ok': True, 'value': value})


def canonical(text: str) -> str:
    return json.dumps(json.loads(text), sort_keys=True, separators=(',', ':'))


def layouts_for(requests: list) -> dict[str, Any]:
    out = {}
    for _, n, _, _, family, _ in requests:
        if isinstance(n, int) and 2 <= n <= (7 if family == 'authored' else 12):
            out[f'{family}:{n}'] = pl.family_base_state(family, n)['layouts']
    return out


def overlay(base: str | None, **sections: Any) -> dict:
    """A full configuration: a preset (or the starting values) with sections overlaid, as plain JSON."""
    return validate_config(sections, get_preset(base) if base else None)


class Matrix:
    """The schedule requests and the pools they name, built once."""

    def __init__(self) -> None:
        mixed = make_pool(120)                                 # every exclusion reason, a few untagged, missing times
        exact = {n: tagged_eligible(n) for n in (2, 3, 5)}
        untagged = strip_tags(make_pool(40))
        large = make_pool(900)                                 # more eligible clips than limits.max_candidates
        library = pl.library_pool(_library_clips(16))
        self.pools = [mixed, exact[2], exact[3], exact[5], untagged, large, [], mixed[:1], library]
        self.requests: list[list] = []
        add = self.requests.append
        for mode in PRESET_TABLE:
            for seed in SEEDS[:3]:
                for family, n in FIELDS:
                    add([0, n, mode, seed, family, 30])
            add([0, 4, mode, SEEDS[3], 'authored', 90])
            add([0, 2, mode, 5, 'strips', 1])                 # one second: a single hold
            for n, index in ((2, 1), (3, 2), (5, 3)):          # exactly N eligible clips
                add([index, n, mode, 3, 'authored', 30])
            add([6, 2, mode, 0, 'authored', 30])               # empty
            add([7, 2, mode, 0, 'strips', 30])                 # one clip
            add([4, 3, mode, 2, 'authored', 30])               # never tagged: refused under every preset
            add([4, 3, overlay(mode, exclusion={'require_safety_clear': False}), 2, 'authored', 30])
            add([8, 5, pl.library_config(mode), 11, 'strips', 120])
            add([8, 3, pl.library_config(mode), 'library', 'authored', 120])
        for mode in ('sticky', 'random', 'chronological', 'round_tags', 'calm_to_intense'):
            add([5, 3, mode, 9, 'authored', 30])               # sampled candidates
        shapes = [
            overlay('sticky', path={'shape': 'playlist'}),
            overlay('sticky', path={'shape': 'playlist', 'window': 3}),
            overlay('sticky', path={'shape': 'follow'}),
            overlay('sticky', order={'axis': 'luma'}, path={'shape': 'diverge', 'wrap': 'bounce'}),
            overlay('sticky', order={'axis': 'luma'}, path={'shape': 'diverge', 'wrap': 'stop', 'groups': 'halves'}),
            overlay('sticky', order={'axis': 'hue', 'direction': 'descending'}, path={'shape': 'pingpong', 'step': 3}),
            overlay('sticky', order={'axis': 'captured_at', 'missing': 'end'}, path={'shape': 'sequential', 'direction': 'backward'}),
            overlay('sticky', order={'axis': 'captured_at', 'missing': 'random'}, path={'shape': 'sequential', 'wrap': 'stop'}),
            overlay('sticky', order={'axis': 'shot'}, path={'shape': 'converge', 'on_meet': 'stop'}, timing=PLAIN),
            overlay('sticky', order={'axis': 'time_of_day'}, path={'shape': 'converge', 'on_meet': 'hold', 'first_end': 'high'}),
            overlay('sticky', order={'axis': 'motion_level'}, path={'shape': 'converge', 'on_meet': 'restart', 'window': 2}),
            overlay('sticky', order={'axis': 'duration'}, path={'shape': 'sequential', 'window': 5}),
            overlay('sticky', order={'axis': 'saturation'}, path={'shape': 'sequential', 'spread': 'together'}),
            overlay('sticky', order={'axis': 'luma_spread', 'missing': 'end'}, path={'shape': 'sequential'}),
            overlay('sticky', timing={'swap_interval': 2.0, 'stagger': 0.0}),
            overlay('opposites', timing={'swap_interval': 0.25, 'synchronized': True}),
            overlay('sticky', relation={'anchors': ['clip-003', 'clip-010'], 'anchor_pull': 1.5}),
            overlay('sticky', path={'pins': [['loop-2', 'clip-005']]}),
            overlay('sticky', encoding={'events': 'cue'}, timing={'hold_min': 1.0, 'hold_max': 1.5, 'cooldown': 0.0}),
            overlay('sticky', timing={'cooldown': 600.0, 'recency': 2.0, 'recency_window': 20.0, 'novelty': 2.0}),
            overlay('sticky', relation={'independence': 1.0, 'adjacency': 0.0, 'temperature': 4.0}),
            overlay('sticky', relation={'weights': {'subjects': -1.0, 'keywords': 1.0, 'orientation': 0.7}}),
            overlay('round_clips', path={'base': 'playlist'}),
            overlay('round_clips', path={'base': 'random', 'delay_beats': 4}),
            overlay('round_clips', path={'base': 'follow'}, relation={'strength': 3.0}),
            overlay('round_clips', path={'base': 'converge'}),
            overlay('round_clips', path={'base': 'diverge', 'wrap': 'bounce'}),
            overlay('round_clips', path={'base': 'pingpong', 'window': 2}),
            overlay('round_tags', path={'tag': 'motion_level'}),
            overlay('round_tags', path={'tag': 'environment', 'base': 'sequential'}, order={'axis': 'hue'}),
            overlay('phasing', clocking={'master_rate': '3/2', 'phases': 'seeded', 'drift_max': '1/50'}),
            overlay('polyrhythm', clocking={'master_rate': '8'}),           # a loop above rate 8: refused
            overlay('sticky', path={'pins': [['loop-9', 'clip-005']]}),        # a pin on an absent loop: refused
            overlay('sticky', limits={'max_events': 100}),                  # over the budget: refused
            overlay('sticky', relation={'anchors': ['nowhere']}),           # an anchor outside the pool: refused
        ]
        for config in shapes:
            for seed in (0, 'text'):
                add([0, 3, config, seed, 'authored', 45])
                add([0, 6, config, seed, 'strips', 20])
        for n, family in ((1, 'strips'), (8, 'authored'), (13, 'strips'), (2.5, 'authored')):
            add([0, n, 'sticky', 0, family, 30])
        add([0, 3, 'sticky', 0, 'authored', 0.001])            # no whole frame
        add([0, 3, 'sticky', 0, 'authored', 601])              # over MAX_FRAMES
        add([0, 3, 'no_such_mode', 0, 'authored', 30])
        add([0, 3, 'sticky', True, 'authored', 30])
        add([0, 3, 'sticky', 2 ** 53, 'authored', 30])


def _library_clips(count: int) -> list[dict]:
    """Public-demo manifest clips with the tags build_public_demo publishes (synthetic ids and values)."""
    moods, colours, shots = ('calm', 'joyful', 'eerie', 'energetic'), ('red', 'blue', 'gold', 'green'), ('close_up', 'medium', 'wide')
    out = []
    for i in range(count):
        clip_id = hashlib.sha256(f'library-{i}'.encode()).hexdigest()[:12]
        width, height = (480, 360) if i % 3 else (270, 480)
        out.append({'id': clip_id, 'file': f'clips/{clip_id}.mp4', 'width': width, 'height': height,
                    'orientation': 'portrait' if height > width else 'landscape', 'duration_seconds': round(2 + i * 0.37, 3),
                    'bytes': 1000 + i, 'tags': {'keywords': ['beach', 'sun'][: i % 3], 'mood': [moods[i % 4]],
                                                'shot': shots[i % 3] if i % 5 else None,
                                                'palette': [colours[i % 4], colours[(i + 1) % 4]]}})
    return out


class PlayParityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.matrix = Matrix()
        requests = cls.matrix.requests
        cls.layouts = layouts_for(requests)
        cls.python = [python_answer(cls.matrix.pools[pool], n, mode, seed, family, seconds)
                      for pool, n, mode, seed, family, seconds in requests]
        cls.node = node(NODE_SCHEDULES, {'pools': cls.matrix.pools, 'layouts': cls.layouts, 'requests': requests})

    def test_every_request_gives_python_schedule_or_refusal_in_node(self):
        self.assertEqual(len(self.node), len(self.python))
        for request, python, script in zip(self.matrix.requests, self.python, self.node):
            label = json.dumps(request[1:])[:200]
            with self.subTest(request=label):
                self.assertEqual(canonical(script), canonical(python))

    def test_the_matrix_covers_every_preset_and_plays_most_requests(self):
        played = sum(1 for answer in self.python if json.loads(answer)['ok'])
        self.assertGreater(played, len(self.python) * 0.6)
        listed = json.loads(retry.run([sys.executable, '-m', 'tools.media.play_state', '--list-modes', '--json'],
                                      capture_output=True, text=True, check=True, cwd=ROOT, timeout=120).stdout)
        modes = {request[2] for request in self.matrix.requests if isinstance(request[2], str)}
        self.assertEqual(set(listed) - modes, set())
        # Every preset plays somewhere in the matrix (a refusal everywhere would prove nothing).
        for mode in listed:
            answers = [json.loads(a)['ok'] for r, a in zip(self.matrix.requests, self.python) if r[2] == mode]
            self.assertTrue(any(answers), mode)
        # Changes happen, the clocks appear for the clocking presets, and the large pool samples candidates.
        self.assertTrue(any(len(json.loads(a)['value']['changes']) > 20 for a in self.python if json.loads(a)['ok']))
        self.assertTrue(any('clocks' in json.loads(a).get('value', {}) for a in self.python))

    def test_headless_chromium_gives_the_same_answers(self):
        from playwright.sync_api import sync_playwright
        with sync_playwright() as playwright:
            browser = silent_launch(playwright.chromium, executable_path=browser_executable(), headless=True,
                                    args=['--no-sandbox', '--disable-dev-shm-usage'])
            try:
                page = browser.new_page()
                page.set_content('<!doctype html><title>play</title>')
                page.add_script_tag(content=PLAY.read_text(encoding='utf-8'))
                answers = page.evaluate(f'([pools, layouts, requests]) => ({SCHEDULES})(SimvltaneaPlay, pools, layouts, requests)',
                                        [self.matrix.pools, self.layouts, self.matrix.requests])
            finally:
                browser.close()
        self.assertEqual(answers, self.node)


class PresetAndConfigParityTests(unittest.TestCase):
    def test_the_preset_table_and_descriptions_are_pythons(self):
        out = calls(['descriptions'], *[['getPreset', name] for name in PRESET_TABLE])
        self.assertEqual(list(out[0]['value']), list(PRESET_TABLE))
        self.assertEqual(out[0]['value'], descriptions())
        for name, answer in zip(PRESET_TABLE, out[1:]):
            with self.subTest(preset=name):
                self.assertEqual(answer['value'], get_preset(name))

    def test_validation_gives_pythons_configuration_or_message(self):
        corpus = [
            {}, {'seed': 'abc'}, {'seed': -7}, {'seed': 2 ** 53}, {'seed': 'x' * 201}, {'seed': 1.5}, {'seed': None},
            {'shape': 'random'}, {'order': []}, {'order': {'axis': 'colour'}}, {'order': {'nope': 1, 'axis': 'luma'}},
            {'path': {'step': 0}}, {'path': {'step': 2.0}}, {'path': {'step': 2.5}}, {'path': {'window': True}},
            {'relation': {'strength': 5}}, {'relation': {'strength': '1'}}, {'relation': {'temperature': 0.05}},
            {'relation': {'weights': {'colour': 1}}}, {'relation': {'weights': {'color': 1.5}}}, {'relation': {'weights': []}},
            {'relation': {'anchors': 'abc'}}, {'relation': {'anchors': ['ok', 'not ok']}}, {'relation': {'anchors': ['b', 'a', 'b']}},
            {'path': {'pins': [['loop-1', 'a'], ['loop-1', 'b']]}}, {'path': {'pins': [['loop-1', 'a'], ['loop-2', 'a']]}},
            {'path': {'pins': [['loop-2', 'b'], ['loop-1', 'a']]}}, {'path': {'pins': [['loop-1']]}},
            {'timing': {'hold_min': 5, 'hold_max': 4}}, {'timing': {'swap_interval': 0.1}}, {'timing': {'synchronized': 1}},
            {'path': {'shape': 'converge'}}, {'path': {'shape': 'round'}},
            {'path': {'shape': 'round', 'base': 'pingpong'}, 'timing': {'synchronized': True, 'hold_max': 4}},
            {'path': {'shape': 'round', 'base': 'random'}, 'timing': {'synchronized': True, 'hold_min': 5, 'hold_max': 5}},
            {'path': {'shape': 'round', 'base': 'sequential', 'wrap': 'stop'}, 'order': {'axis': 'luma'},
             'timing': {'synchronized': True, 'hold_max': 4}},
            {'path': {'shape': 'round', 'base': 'random', 'delay_beats': 1}, 'timing': {'synchronized': True, 'hold_max': 4}},
            {'path': {'shape': 'sequential'}, 'order': {'axis': 'luma'}, 'timing': {'swap_interval': 1}},
            {'exclusion': {'exclude_privacy_flags': ['license_plate', 'readable_text', 'license_plate']}},
            {'exclusion': {'exclude_privacy_flags': ['faces']}}, {'exclusion': {'exclude_ids': ['B', 'a']}},
            {'clocking': {'mode': 'sync', 'drift': ['1/100']}}, {'clocking': {'mode': 'sync', 'drift': 'seeded'}},
            {'clocking': {'ratios': ['3/2', 0.25, 2, '0.5']}}, {'clocking': {'ratios': []}}, {'clocking': {'ratios': ['1/0']}},
            {'clocking': {'ratios': [1e-05]}}, {'clocking': {'ratios': ['1.5/2']}}, {'clocking': {'phases': ['1']}},
            {'clocking': {'phases': 'even'}}, {'clocking': {'phases': 'odd'}}, {'clocking': {'drift': 'seeded'}},
            {'clocking': {'master_rate': '1/2000'}}, {'clocking': {'cycle_seconds': 3600}}, {'clocking': {'drift_max': '1/49'}},
            {'limits': {'max_candidates': 7}}, {'limits': {'max_score_ops': 10_000_000_000}}, {'encoding': {'events': 'tape'}},
            {'unknown': {}}, [],
        ]
        out = calls(*[['validateConfig', raw] for raw in corpus])
        for raw, answer in zip(corpus, out):
            with self.subTest(config=json.dumps(raw)[:120]):
                try:
                    expected = validate_config(raw)
                except PlayError as error:
                    self.assertEqual((answer['ok'], answer.get('message')), (False, str(error)))
                else:
                    self.assertTrue(answer['ok'], answer)
                    self.assertEqual(answer['value'], expected)


class PrimitiveParityTests(unittest.TestCase):
    def test_sha256_and_the_counter_draws_are_pythons(self):
        texts = ['', 'a', 'abc' * 50, 'naïve', '雪', '\U0001f600 emoji', 'x' * 55, 'y' * 56, 'z' * 64, 'q' * 1000]
        domains = [[0], ['text'], [2 ** 53 - 1, 'pick', 'loop-1', [3]], [-5, 'cand', 'loop-12', ['init']],
                   ['é\n"\\\t', 'voice', 7, 'scan'], [1, 'round', ['round', 240]]]
        out = calls(*[['sha256Hex', text] for text in texts], *[['draw64', *domain] for domain in domains])
        self.assertEqual([a['value'] for a in out[:len(texts)]], [hashlib.sha256(t.encode()).hexdigest() for t in texts])
        self.assertEqual([a['value'] for a in out[len(texts):]], [str(draw64(*domain)) for domain in domains])

    def test_softmax_sample_and_shuffle_are_pythons(self):
        picks = [(['a', 'b', 'c'], [0, 16, -40], 2 ** 63), (['a', 'b'], [-2000, 0], 2 ** 64 - 1), (['x', 'y', 'z'], [5, 5, 5], 0),
                 (['p', 'q'], [0, -16 * 63], 2 ** 64 - 2)]
        samples = [(12345, 1000, 400), (2 ** 64 - 1, 50, 8), (7, 5, 9)]
        shuffles = [(['c0001', 'c0002', 'c0003', 'c0010'], 0, 'deck', 1), (['b', 'a'], 'seed', 'order-none')]
        out = calls(*[['weightedPick', items, n16, str(u)] for items, n16, u in picks],
                    *[['sampleIndices', str(seed), size, count] for seed, size, count in samples],
                    *[['shuffled', items, seed, *domain] for items, seed, *domain in shuffles])
        expected = ([weighted_pick(items, n16, u) for items, n16, u in picks] +
                    [sample_indices(seed, size, count) for seed, size, count in samples] +
                    [shuffled(items, seed, *domain) for items, seed, *domain in shuffles])
        self.assertEqual([a['value'] for a in out], expected)

    def test_capture_times_are_pythons_or_named_unported(self):
        ported = ['2024-03-01', '2024-03-01T12:00', '2024-03-01T12:00:00+00:00', '2024-03-01 12:00:59.5',
                  '2024-03-01T12:00:00.123456-05:30', '2024-03-01T12:00:00,1+14:00', '2024-03-01T23:59:59.999999Z',
                  '1969-12-31T23:59:59.999999Z', '0001-01-01T00:00:00+00:01', '9999-12-31T23:59:59.999999-23:59',
                  '2024-02-29', '2023-02-29', '2024-13-01', '2024-00-10', '2024-04-31', '0000-01-01',
                  '2024-03-01T12:60', '2024-03-01T12:00:60', '2024-03-01T12:00+24:00', '2024-03-01T12:00+23:60',
                  '  2024-03-01T01:02:03Z\x1c', None, 7, '', '   ', 'x' * 65, '1700000000.5Z' * 0 or '2024-03-01T12:00:00Z']
        unported = ['20240301', '2024-W09-5', '2024-03-01T12', '2024-03-01T1200', '2024-03-01X12:00', 'yesterday',
                    '2024-03-01T12:00:00.1234567', '2024-03-01T12:00:00+0100', '２０２４-03-01', '2024-03-01T24:00', '2024-03-01T24:01']
        out = calls(*[['parseCapturedAt', value] for value in ported + unported])
        for value, answer in zip(ported, out):
            with self.subTest(value=value):
                self.assertEqual(answer, {'ok': True, 'value': parse_captured_at(value)})
        for value, answer in zip(unported, out[len(ported):]):
            with self.subTest(value=value):
                self.assertEqual(answer['name'], 'PlayUnportedError')
                self.assertTrue(answer['message'].startswith('not ported to the browser: a capture time'))

    def test_eligibility_and_duration_checks_are_pythons(self):
        base = {'sha256': 'a' * 64, 'duration': 3.0, 'analysis': {'safety': {'verdict': 'clear'}}}
        durations = [3, 0, 1, 0.05, 0.049, 0.0416666, 0.041666, 0.04, 1e6, 1000000.5, -2, True, None, [], '2.5', ' 2.5 ',
                     '0.04', '4e-2', '1e6', '1e7', '1E-1', '.5', '5.', 'inf', '-Infinity', 'NaN', 'sNaN3', '1/2', 'abc', '',
                     '0.0416666666', '1e-99999999', '1e99999999', '\xa03　', 1e-7]
        pool = [{**base, 'id': f'd{i}', 'sha256': f'{i:064x}', 'duration': d} for i, d in enumerate(durations)]
        pool += [
            {**base, 'id': 'noduration', 'sha256': 'b' * 64, 'duration': None} | {}, {'id': 'nokey', 'sha256': 'c' * 64},
            {**base, 'id': 'badsha', 'sha256': 'A' * 64}, {**base, 'id': 'path', 'sha256': 'd' * 64, 'path': 3},
            {**base, 'id': 'dup1', 'sha256': 'e' * 64}, {**base, 'id': 'dup2', 'sha256': 'e' * 64},
            {**base, 'id': 'review', 'sha256': 'f' * 64, 'needs_review': []}, {**base, 'id': 'error', 'sha256': '1' * 64, 'error': 0},
            {**base, 'id': 'nan', 'sha256': '2' * 64, 'needs_review': {'x': 1}},
            {**base, 'id': 'flag', 'sha256': '3' * 64, 'analysis': {'safety': {'verdict': 'clear'}, 'privacy': {'readable_text': 'x' * 41}}},
            {**base, 'id': 'flag2', 'sha256': '4' * 64, 'analysis': {'safety': {'verdict': 'clear'}, 'privacy': {'license_plate': 0.0}}},
            {**base, 'id': 'level', 'sha256': '5' * 64, 'analysis': {'safety': {'verdict': 'clear'}, 'privacy': {'sharing_sensitivity': '\x85HIGH '}}},
            {**base, 'id': 'level2', 'sha256': '6' * 64, 'analysis': {'safety': {'verdict': 'clear'}, 'privacy': {'sharing_sensitivity': 3}}},
            {**base, 'id': 'people', 'sha256': '7' * 64, 'analysis': {'safety': {'verdict': 'clear'}, 'people': None}},
            {**base, 'id': 'empty', 'sha256': '8' * 64, 'analysis': {}}, {**base, 'id': 'list', 'sha256': '9' * 64, 'analysis': []},
            {**base, 'id': 'excludedtwin', 'sha256': ' ' + 'F' * 64 + '\n', 'needs_review': True},
            {**base, 'id': 'twin', 'sha256': 'f' * 64 if False else 'ff' * 32},
            {**base, 'id': 'skipme'},
        ]
        settings = [get_preset('sticky')['exclusion'],
                    {**get_preset('sticky')['exclusion'], 'untagged_policy': 'exclude', 'require_safety_clear': False,
                     'exclude_ids': ['SKIPME'], 'exclude_minors': False, 'max_sharing_sensitivity': 'high'}]
        out = calls(*[['eligiblePool', pool, exclusion] for exclusion in settings])
        for exclusion, answer in zip(settings, out):
            keep, excluded = eligible_pool(pool, exclusion)
            self.assertTrue(answer['ok'], answer)
            self.assertEqual([r['id'] for r in answer['value']['eligible']], [r['id'] for r in keep])
            self.assertEqual(answer['value']['excluded'], excluded)
        unported = calls(['eligiblePool', [{**base, 'id': 'u', 'duration': '1_0'}], settings[0]],
                         ['eligiblePool', [{**base, 'id': 'v', 'duration': '٣'}], settings[0]])
        self.assertEqual([a['name'] for a in unported], ['PlayUnportedError', 'PlayUnportedError'])

    def test_keywords_with_non_ascii_letters_are_named_unported_only_when_weighted(self):
        pool = [{'id': f'k{i}', 'sha256': f'{i:064x}', 'duration': 3,
                 'analysis': {'safety': {'verdict': 'clear'}, 'keywords': ['Straße' if i == 0 else 'beach']}} for i in range(4)]
        layouts = pl.family_base_state('authored', 2)['layouts']
        weighted, unweighted = calls(
            ['schedulePlay', pool, 2, 'sticky', {'layouts': layouts}],
            ['schedulePlay', pool, 2, overlay('sticky', relation={'weights': {'keywords': 0.0}}), {'layouts': layouts}])
        self.assertEqual(weighted['name'], 'PlayUnportedError')
        self.assertIn('keyword with non-ASCII letters', weighted['message'])
        self.assertTrue(unweighted['ok'])
        self.assertEqual(unweighted['value']['schedule']['initial'],
                         pe.schedule_play(pool, 2, overlay('sticky', relation={'weights': {'keywords': 0.0}}), 60, 24)['schedule'].initial)

    def test_an_unknown_family_is_named_unported(self):
        answer = calls(['schedulePlay', make_pool(20), 3, 'sticky', {'family': 'grid'}])[0]
        self.assertEqual((answer['name'], answer['message']),
                         ('PlayUnportedError', "not ported to the browser: the layout family 'grid' (only ['authored', 'strips'])"))


class LibraryParityTests(unittest.TestCase):
    def test_library_records_and_configurations_are_pythons(self):
        clips = _library_clips(9) + [{'id': '0123456789ab', 'file': 'clips/0123456789ab.mp4', 'width': 2, 'height': 4,
                                      'orientation': 'portrait', 'duration_seconds': 1, 'bytes': 9}]
        out = calls(['libraryPool', clips], *[['libraryConfig', mode] for mode in PRESET_TABLE])
        self.assertEqual(out[0]['value'], pl.library_pool(clips))
        for mode, answer in zip(PRESET_TABLE, out[1:]):
            with self.subTest(mode=mode):
                self.assertEqual(answer['value'], pl.library_config(mode))
                self.assertFalse(answer['value']['exclusion']['require_safety_clear'])

    def test_library_schedule_is_schedule_play_over_the_library_pool(self):
        clips = _library_clips(12)
        result = pl.library_schedule(clips, 'magnetic', 4, 'strips', 6)
        direct = pe.schedule_play(pl.library_pool(clips), 6, pl.library_config('magnetic'), 120, 24, 4, layout_preset='strips')
        self.assertEqual(result['schedule'], direct['schedule'])
        with self.assertRaisesRegex(PlayError, 'family must be one of'):
            pl.library_schedule(clips, 'magnetic', 4, 'grid', 6)


if __name__ == '__main__':
    unittest.main()
