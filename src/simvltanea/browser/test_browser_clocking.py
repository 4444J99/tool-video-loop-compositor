"""Clocking in the Studio (#238): browser.clocking.js held to play_clock, the link, and the panels on screen.

The module is the Studio's copy of src/simvltanea/authoring/play_clock.py: the same settings, read the same way
(play_config's rational rules), the same exact rates, offsets, realignment interval and cycle positions. Node
runs the JavaScript on a table of settings and Python's play_clock computes the same quantities; every value
must match as text. Then the staged Studio, over a synthetic library in headless Chromium, opens a clocked
link: every panel plays at its rate from its phase, the cycle display shows the clocks, the dialog applies and
refuses settings as a file would, and turning clocking off returns every panel to rate 1 and drops it from the
address.
"""
from __future__ import annotations

import json
import unittest
from fractions import Fraction
from pathlib import Path

from simvltanea import subprocess_retry as retry
from simvltanea.authoring import composition as c
from simvltanea.authoring import play_clock as pk
from simvltanea.authoring import play_config as pc
from simvltanea.authoring.play_encode import base_state_for

HERE = Path(__file__).resolve().parent
CLOCKING = HERE / 'browser.clocking.js'


def node(body: str, payload=None):
    script = ("const K = require(process.argv[1]); let input = '';\n"
              "process.stdin.on('data', chunk => { input += chunk; }).on('end', () => {\n"
              "  const data = JSON.parse(input);\n"
              "  const attempt = fn => { try { return {ok: true, value: fn()}; } catch (error) { return {ok: false, message: error.message}; } };\n"
              + body + "\n});")
    completed = retry.run(['node', '-e', script, str(CLOCKING)], input=json.dumps(payload),
                          capture_output=True, text=True, timeout=120)
    if completed.returncode:
        raise AssertionError(completed.stderr)
    return json.loads(completed.stdout)


def python_clocking(values):
    """play_config's reading of a clocking section (the Studio's keys only)."""
    return pc.validate_config({'clocking': values})['clocking']


# Settings both sides accept, with the panel counts they are resolved for.
TABLE = [
    ({'mode': 'sync', 'cycle_seconds': '4', 'ratios': ['1', '3/2', '2'], 'phases': ['0', '1/4', '1/2']}, [1, 2, 3, 5]),
    ({'mode': 'sync', 'master_rate': '1/2', 'cycle_seconds': '67/12', 'ratios': ['1'], 'phases': 'even'}, [1, 4, 7, 12]),
    ({'mode': 'free', 'cycle_seconds': '3', 'ratios': ['1', '2/3'], 'phases': ['0.25'],
      'drift': ['1/200', '-1/100', '0']}, [2, 3, 6]),
    ({'mode': 'free', 'master_rate': '7/3', 'cycle_seconds': '1/4', 'ratios': ['3/7', '9/7', '1'],
      'phases': ['0', '999/1000'], 'drift': ['1/50', '-1/50', '1/999']}, [3, 4, 9]),
    ({'mode': 'sync', 'master_rate': 8, 'ratios': [1], 'phases': [0]}, [1, 12]),
    ({'mode': 'free', 'master_rate': '1/16', 'ratios': ['1'], 'drift': ['1/50']}, [1]),
]


class ParityTests(unittest.TestCase):
    """The JavaScript gives play_clock's numbers, as text, for the same settings."""

    def test_rationals_are_read_exactly_as_play_config_reads_them(self):
        values = [2, '3/2', '6/4', '0.25', 0.5, 4.0, '8', '1/16', '1/17', '81/10', 0, -1, '1/1001', 'abc', '1/0',
                  '1.5/2', ' 1', '1e3', True, None, [1], '0.001', '0.0005', '999/1000', '1000/999', '3.000']
        out = node('process.stdout.write(JSON.stringify(data.map(v => K.canonicalRational(v, "1/16", "8"))));', values)
        for value, got in zip(values, out):
            try:
                want = pc._rational(value, 'x', '1/16', '8')
            except pc.PlayError:
                want = None
            with self.subTest(value=value):
                self.assertEqual(got, want)

    def test_rates_offsets_and_realignment_match_play_clock(self):
        out = node(r'''
process.stdout.write(JSON.stringify(data.map(([values, counts]) => {
  const clocking = K.normalizeClocking(values);
  return {clocking, counts: counts.map(n => {
    const clocks = K.resolveClocks(clocking, n);
    return {clocks, realign: K.realignmentSeconds(clocks.map(c => c.rate), K.cycleLocal(clocking)),
            positions: [0, 1, 37, 241].map(frame => K.cyclePositions(clocking, n, `${frame}/24`))};
  })};
})));''', TABLE)
        for (values, counts), result in zip(TABLE, out):
            reference = python_clocking(values)
            # The canonical record is play_config's section, without what the Studio does not offer.
            self.assertEqual(result['clocking'], {key: reference[key] for key in
                                                  ('mode', 'master_rate', 'cycle_seconds', 'ratios', 'phases', 'drift')})
            for n, got in zip(counts, result['counts']):
                with self.subTest(values=values, panels=n):
                    ids = [f'loop-{k + 1}' for k in range(n)]
                    clocks = pk.resolve_clocks(reference, ids, seed=0)
                    self.assertEqual([{key: str(clock[key]) for key in ('ratio', 'phase', 'drift', 'rate', 'offset')}
                                      for clock in clocks], got['clocks'])
                    length = pk.cycle_local(reference)
                    self.assertEqual(str(pk.realignment_seconds([clock['rate'] for clock in clocks], length)),
                                     got['realign'])
                    if 2 <= n <= 7:
                        # The cycle display's positions are play_clock.cycle_positions on a clocked state.
                        state = pk.apply_clocking(base_state_for(n), reference, 0)
                        state['frames'] = 24 * 60
                        c.validate_state(state)
                        for frame, positions in zip((0, 1, 37, 241), got['positions']):
                            expected = pk.cycle_positions(state, frame, reference)
                            self.assertEqual([{'rate': str(p['rate']), 'ratio': str(p['ratio']), 'local': str(p['local']),
                                               'cycle': p['cycle'], 'phase': str(p['phase']),
                                               'seconds_to_boundary': str(p['seconds_to_boundary'])}
                                              for p in expected], positions)

    def test_a_rate_the_browser_cannot_play_is_refused_naming_the_panel(self):
        cases = [({'mode': 'sync', 'master_rate': '8', 'ratios': ['1', '2']}, 12),
                 ({'mode': 'sync', 'master_rate': '1/16', 'ratios': ['1', '1/2']}, 2),
                 ({'mode': 'free', 'master_rate': '8', 'drift': ['0', '1/100']}, 3),
                 ({'mode': 'sync', 'master_rate': '8', 'ratios': ['1', '2']}, 1)]
        out = node('process.stdout.write(JSON.stringify(data.map(([v, n]) => attempt(() => K.normalizeClocking(v, n)))));',
                   cases)
        self.assertEqual(out[0]['message'], 'panel 2 would play at rate 16, outside 1/16 to 8')
        self.assertEqual(out[1]['message'], 'panel 2 would play at rate 1/32, outside 1/16 to 8')
        self.assertEqual(out[2]['message'], 'panel 2 would play at rate 202/25, outside 1/16 to 8')
        # One panel at master rate 8 and ratio 1 plays; only the panel count decides.
        self.assertTrue(out[3]['ok'])
        # Python allows any rate above 0 (an offline render); the browser cannot play below 1/16.
        clocks = pk.resolve_clocks(python_clocking(cases[1][0]), ['a', 'b'], 0)
        self.assertEqual(clocks[1]['rate'], Fraction(1, 32))

    def test_settings_outside_the_model_are_refused_and_off_is_no_clocking(self):
        cases = [5, [], {'mode': 'fast'}, {'mode': 'sync', 'tempo': 1}, {'mode': 'sync', 'drift': ['1/100']},
                 {'mode': 'sync', 'phases': ['1']}, {'mode': 'sync', 'phases': 'seeded'}, {'mode': 'free', 'drift': 'seeded'},
                 {'mode': 'sync', 'ratios': []}, {'mode': 'sync', 'ratios': ['1'] * 13}, {'mode': 'sync', 'cycle_seconds': '1/5'},
                 {'mode': 'off', 'ratios': ['3']}, {}, {'mode': 'off', 'ratios': ['99']}]
        # Read as composition format versions 2 to 4 read clocking: no seeded values (version 5, #287, adds them).
        out = node('process.stdout.write(JSON.stringify(data.map(v => attempt(() => K.normalizeClocking(v, 12, {seeded: false})))));',
                   cases)
        messages = [item.get('message') for item in out]
        self.assertEqual(messages[:11], [
            'the clocking must be a record', 'the clocking must be a record', 'the clocking mode must be off, free or sync',
            'unknown clocking setting "tempo"', 'sync clocking cannot drift', 'the clocking setting phases is out of range',
            'the clocking setting phases is out of range', 'the clocking setting drift is out of range',
            'the clocking setting ratios is out of range', 'the clocking setting ratios is out of range',
            'the clocking setting cycle_seconds is out of range'])
        self.assertEqual(out[11], {'ok': True, 'value': None})
        self.assertEqual(out[12], {'ok': True, 'value': None})
        # Off still checks what is written.
        self.assertEqual(messages[13], 'the clocking setting ratios is out of range')


# Seeded settings (#287), each with the seeds and panel counts they are resolved for.
SEEDED_TABLE = [
    {'mode': 'sync', 'cycle_seconds': '4', 'ratios': ['1', '3/2', '2'], 'phases': 'seeded'},
    {'mode': 'free', 'phases': 'seeded', 'drift': 'seeded', 'drift_max': '1/100'},
    {'mode': 'free', 'master_rate': '7/3', 'cycle_seconds': '3/2', 'ratios': ['3/7', '1'], 'phases': ['0', '1/4'],
     'drift': 'seeded'},
    {'mode': 'free', 'master_rate': '1/2', 'phases': 'even', 'drift': 'seeded', 'drift_max': '1/50'},
    {'mode': 'free', 'master_rate': '7/2', 'ratios': ['1/2', '2'], 'phases': 'seeded', 'drift': 'seeded', 'drift_max': '1/1000'},
]
SEEDS = [0, 1, 31, 4242, 2 ** 32 - 1]
COUNTS = [1, 2, 3, 5, 7, 12]
SEEDED_SCRIPT = r'''(K, table, seeds, counts) => table.map(values => {
  const clocking = K.normalizeClocking(values);
  return {clocking, clocks: seeds.map(seed => counts.map(n => K.resolveClocks(clocking, n, seed))),
    positions: seeds.map(seed => K.cyclePositions(clocking, 3, '37/24', seed))};
})'''


def python_seeded(values: dict, seed: int, n: int) -> list[dict]:
    clocks = pk.resolve_clocks(python_clocking(values), [f'loop-{k + 1}' for k in range(n)], seed)
    return [{key: str(clock[key]) for key in ('ratio', 'phase', 'drift', 'rate', 'offset')} for clock in clocks]


class SeededParityTests(unittest.TestCase):
    """Seeded phases and drift (#287): the Studio draws play_clock's values, in Node and in headless Chromium."""

    @classmethod
    def setUpClass(cls):
        cls.node = node(f'process.stdout.write(JSON.stringify(({SEEDED_SCRIPT})(K, data.table, data.seeds, data.counts)));',
                        {'table': SEEDED_TABLE, 'seeds': SEEDS, 'counts': COUNTS})

    def test_seeded_phases_and_drift_equal_play_clocks_for_every_seed_and_panel_count(self):
        for values, result in zip(SEEDED_TABLE, self.node):
            reference = python_clocking(values)
            # The record keeps `seeded` as written, and drift_max only beside a seeded drift.
            expected = {key: reference[key] for key in ('mode', 'master_rate', 'cycle_seconds', 'ratios', 'phases', 'drift')}
            if reference['drift'] == 'seeded':
                expected['drift_max'] = reference['drift_max']
            self.assertEqual(result['clocking'], expected)
            for seed, by_count in zip(SEEDS, result['clocks']):
                for n, clocks in zip(COUNTS, by_count):
                    with self.subTest(values=values, seed=seed, panels=n):
                        self.assertEqual(clocks, python_seeded(values, seed, n))
            for seed, positions in zip(SEEDS, result['positions']):
                state = pk.apply_clocking(base_state_for(3), reference, seed)
                state['frames'] = 24 * 60
                c.validate_state(state)
                self.assertEqual([{'rate': str(p['rate']), 'ratio': str(p['ratio']), 'local': str(p['local']),
                                   'cycle': p['cycle'], 'phase': str(p['phase']),
                                   'seconds_to_boundary': str(p['seconds_to_boundary'])}
                                  for p in pk.cycle_positions(state, 37, reference)], positions)
        # The draws do differ between seeds and between panels: the table is not trivially equal.
        phases = {clock['phase'] for seed in self.node[1]['clocks'] for clock in seed[-1]}
        self.assertGreater(len(phases), 20)

    def test_headless_chromium_draws_the_same_clocks(self):
        from playwright.sync_api import sync_playwright
        from simvltanea.browser.silent_browser import silent_launch
        from simvltanea.browser.test_browser_runtime import browser_executable
        with sync_playwright() as playwright:
            browser = silent_launch(playwright.chromium, executable_path=browser_executable(), headless=True,
                                    args=['--no-sandbox', '--disable-dev-shm-usage'])
            try:
                page = browser.new_page()
                page.set_content('<!doctype html><title>clocking</title>')
                page.add_script_tag(content=(HERE / 'browser.play.js').read_text(encoding='utf-8'))
                page.add_script_tag(content=CLOCKING.read_text(encoding='utf-8'))
                out = page.evaluate(f'([table, seeds, counts]) => ({SEEDED_SCRIPT})(SimvltaneaClocking, table, seeds, counts)',
                                    [SEEDED_TABLE, SEEDS, COUNTS])
            finally:
                browser.close()
        self.assertEqual(out, self.node)

    def test_seeded_clocks_need_a_seed_and_their_range_holds_for_every_seed(self):
        out = node(r'''process.stdout.write(JSON.stringify([
  attempt(() => K.resolveClocks(K.normalizeClocking({mode: 'sync', phases: 'seeded'}), 2)),
  attempt(() => K.normalizeClocking({mode: 'free', master_rate: '8', drift: 'seeded'}, 1)),
  attempt(() => K.normalizeClocking({mode: 'free', master_rate: '1/16', drift: 'seeded', drift_max: '1/1000'}, 1)),
  attempt(() => K.normalizeClocking({mode: 'free', drift_max: '1/100'}, 1)),
  attempt(() => K.normalizeClocking({mode: 'free', drift: 'seeded', drift_max: '1/40'}, 1)),
  K.isSeeded(K.normalizeClocking({mode: 'sync', phases: 'seeded'})), K.isSeeded(K.normalizeClocking({mode: 'sync'})),
  K.isSeeded(null)]));''')
        self.assertEqual(out[0]['message'], "seeded clocking needs the composition's seed")
        self.assertEqual(out[1]['message'], 'panel 1 would play at rate 201/25, outside 1/16 to 8')
        self.assertEqual(out[2]['message'], 'panel 1 would play at rate 999/16000, outside 1/16 to 8')
        self.assertEqual(out[3]['message'], 'drift_max needs seeded drift')
        self.assertEqual(out[4]['message'], 'the clocking setting drift_max is out of range')
        self.assertEqual(out[5:], [True, False, False])
        # Every seeded drift play_clock draws lies within the bound the check uses, so checking both bounds covers every seed.
        reference = python_clocking({'mode': 'free', 'drift': 'seeded'})
        for seed in range(200):
            drift = pk.resolve_clocks(reference, ['loop-1', 'loop-2'], seed)[1]['drift']
            self.assertLessEqual(abs(drift), Fraction(1, 200))


class KeptPanelsTests(unittest.TestCase):
    """An opened composition with some clips missing keeps each surviving panel's own clock (#267)."""

    def test_each_kept_panel_keeps_its_clock_and_the_record_can_be_saved_again(self):
        cases = [
            [{'mode': 'sync', 'ratios': ['1', '2', '3'], 'phases': ['0', '1/4', '1/2']}, 3, [0, 2], None],
            [{'mode': 'sync', 'ratios': ['1', '3/2'], 'phases': 'even'}, 4, [1, 3], None],
            [{'mode': 'free', 'ratios': ['1', '2'], 'phases': 'seeded', 'drift': 'seeded', 'drift_max': '1/100'}, 2, [1], 3],
            [{'mode': 'free', 'ratios': ['1'], 'phases': 'seeded', 'drift': 'seeded', 'drift_max': '1/50'}, 6, [5, 0, 3], 41],
            [{'mode': 'free', 'ratios': ['1', '2/3'], 'drift': ['1/200', '-1/100', '0']}, 3, [2, 1], None],
        ]
        out = node(r'''
const cases = data.map(([values, panels, slots, seed]) => {
  const record = K.normalizeClocking(values, panels);
  const kept = K.keepPanels(record, slots, panels, seed);
  return {original: K.resolveClocks(record, panels, seed), kept, resolved: K.resolveClocks(kept, slots.length, seed),
    // What a saved file of it reads back as (format 5 reads seeded values; the kept record has none).
    reread: attempt(() => K.normalizeClocking(JSON.parse(JSON.stringify(kept)), slots.length, {seeded: false}))};
});
const same = K.normalizeClocking({mode: 'sync', ratios: ['1', '2']}, 2);
process.stdout.write(JSON.stringify({cases, same: K.keepPanels(same, [0, 1], 2) === same, none: K.keepPanels(null, [1], 3)}));''', cases)
        self.assertTrue(out['same'], 'a record whose panels all stay in place is kept as it is')
        self.assertIsNone(out['none'])
        # The example the review gave: ratios 1, 2, 3 without the middle clip play at 1 and 3, not 1 and 2.
        self.assertEqual([clock['rate'] for clock in out['cases'][0]['resolved']], ['1', '3'])
        # The seeded-drift regression from the review: seed 3 draws 97/25000 for the surviving second panel.
        # That value cannot be serialized directly (composition rationals have denominator <= 1000), so the
        # partial composition stores the nearest safe value towards zero and drops seeded-only drift_max.
        seeded = out['cases'][2]
        self.assertEqual(seeded['original'][1]['drift'], '97/25000')
        self.assertEqual(seeded['kept']['drift'], ['1/258'])
        self.assertNotIn('drift_max', seeded['kept'])
        self.assertTrue(seeded['reread']['ok'], seeded)
        for (_values, _panels, slots, _seed), case in zip(cases, out['cases'], strict=True):
            with self.subTest(slots=slots):
                self.assertTrue(case['reread']['ok'], case)
                self.assertEqual(case['reread']['value'], case['kept'])
                self.assertNotIn('drift_max', case['kept'])
                for at, slot in enumerate(slots):
                    before, after = case['original'][slot], case['resolved'][at]
                    self.assertEqual((after['ratio'], after['phase']), (before['ratio'], before['phase']))
                    # A drawn drift keeps its value to within a denominator of 1000, never past it.
                    old, new = Fraction(before['drift']), Fraction(after['drift'])
                    self.assertLessEqual(abs(new), abs(old))
                    self.assertLessEqual(new.denominator, 1000)
                    self.assertLess(abs(new - old), Fraction(1, 1000))
                    if Fraction(before['drift']).denominator <= 1000:
                        self.assertEqual(after, before)


class LinkTests(unittest.TestCase):
    def test_the_link_carries_the_clocking_and_reads_back_the_same(self):
        out = node(r'''
const records = data.map(v => K.normalizeClocking(v));
const search = record => new URLSearchParams(K.clockingSearchEntries(record)).toString();
process.stdout.write(JSON.stringify({
  searches: records.map(search),
  back: records.map(record => K.clockingFromSearch('?' + search(record))),
  records,
  lenient: ['?clock=fast&ratios=2', '?clock=sync&ratios=99', '?ratios=2', '?clock=sync&phases=even&drift=1%2F100',
            '?clock=free&ratios=1,3/2&phases=0.5'].map(q => K.clockingFromSearch(q)),
  typed: [['1, 3/2  2', 'ratios'], ['EVEN', 'phases'], ['0;1', 'phases'], ['', 'ratios'], ['-1/50 1/50', 'drift']]
    .map(([text, key]) => K.parseListText(text, key)),
  none: K.clockingSearchEntries(null),
  seeded: ['?clock=free&phases=seeded&drift=seeded&dmax=1%2F100', '?clock=sync&phases=seeded', '?clock=free&drift=seeded',
           '?clock=sync&drift=seeded', '?clock=free&dmax=1%2F100', '?clock=free&drift=seeded&dmax=1%2F10']
    .map(q => { const record = K.clockingFromSearch(q); return {record, search: record && search(record)}; }),
  typedSeeded: [['SEEDED', 'phases'], [' seeded ', 'drift'], ['seeded', 'ratios']].map(([text, key]) => K.parseListText(text, key))}));''',
                   [TABLE[0][0], TABLE[1][0], TABLE[2][0], {'mode': 'sync'}])
        self.assertEqual(out['searches'][0], 'clock=sync&ratios=1%2C3%2F2%2C2&phases=0%2C1%2F4%2C1%2F2')
        self.assertEqual(out['searches'][1], 'clock=sync&cr=1%2F2&cycle=67%2F12&phases=even')
        self.assertEqual(out['searches'][3], 'clock=sync')
        self.assertEqual(out['back'], out['records'])
        # A link the page would not play as clocked reads as off, never as half a clocking.
        self.assertEqual(out['lenient'][:4], [None, None, None, None])
        self.assertEqual(out['lenient'][4]['ratios'], ['1', '3/2'])
        self.assertEqual(out['typed'], [['1', '3/2', '2'], 'even', None, None, ['-1/50', '1/50']])
        self.assertEqual(out['none'], [])
        # Seeded clocking (#287) keeps `seeded` in the link as written; dmax appears only beside a seeded drift.
        seeded = out['seeded']
        self.assertEqual(seeded[0]['search'], 'clock=free&phases=seeded&drift=seeded&dmax=1%2F100')
        self.assertEqual((seeded[0]['record']['phases'], seeded[0]['record']['drift_max']), ('seeded', '1/100'))
        self.assertEqual(seeded[1]['search'], 'clock=sync&phases=seeded')
        # drift_max at its default (1/200) is left out of the link, like every default, and reads back as it.
        self.assertEqual(seeded[2]['search'], 'clock=free&drift=seeded')
        self.assertEqual(seeded[2]['record']['drift_max'], '1/200')
        self.assertEqual([item['record'] for item in seeded[3:]], [None, None, None])
        self.assertEqual(out['typedSeeded'], ['seeded', 'seeded', None])


class StudioClockingBrowserTests(unittest.TestCase):
    """The staged Studio over a synthetic library: a clocked link, the display, the dialog."""

    @classmethod
    def setUpClass(cls):
        from simvltanea.browser import test_browser_studio as harness
        cls.harness = harness.StudioLibraryTests
        cls.harness.setUpClass.__func__(cls)

    @classmethod
    def tearDownClass(cls):
        cls.harness.tearDownClass.__func__(cls)

    def open(self, query):
        page = self.harness.open(self, query=query)
        self.harness.playing(self, page, 3)
        return page

    def clocked(self, page):
        """Wait until every panel is on the current clock, then return the clocking snapshot and media."""
        page.wait_for_function('''() => { const c = SimvltaneaStudio.snapshot().clocking;
          return c.epoch !== null && c.clocks && c.rates.length === c.clocks.length &&
            c.rates.every((rate, k) => { const [n, d = '1'] = c.clocks[k].rate.split('/');
              return Math.abs(rate - Number(n) / Number(d)) < 1e-9; }); }''', timeout=30000)
        return page.evaluate('''() => { const c = SimvltaneaStudio.snapshot().clocking, r = compositionRuntime;
          const nodes = [...r.nodes.values()].sort((a, b) => a.ordinal - b.ordinal);
          return {...c, now: r.clock.simTime, media: nodes.map(n => ({time: n.media.currentTime, duration: n.media.duration,
            rate: n.media.playbackRate}))}; }''')

    def test_a_clocked_link_plays_every_panel_at_its_rate_from_its_phase(self):
        query = '?seed=99&mix=s0.1.2&evolve=0&clock=sync&cycle=2&ratios=1%2C3%2F2%2C2&phases=0%2C1%2F4%2C1%2F2'
        page = self.open(query)
        state = self.clocked(page)
        self.assertEqual(state['record'], {'mode': 'sync', 'master_rate': '1', 'cycle_seconds': '2',
                                           'ratios': ['1', '3/2', '2'], 'phases': ['0', '1/4', '1/2'], 'drift': ['0']})
        self.assertEqual([clock['rate'] for clock in state['clocks']], ['1', '3/2', '2'])
        self.assertEqual([clock['offset'] for clock in state['clocks']], ['0', '1/2', '1'])
        self.assertEqual([media['rate'] for media in state['media']], [1, 1.5, 2])
        # Each panel stands where its clock says: offset + elapsed * rate, wrapped at the clip's end.
        elapsed = state['now'] - state['epoch']
        for clock, media in zip(state['clocks'], state['media']):
            expected = (float(Fraction(clock['offset'])) + elapsed * float(Fraction(clock['rate']))) % media['duration']
            gap = abs(media['time'] - expected)
            self.assertLess(min(gap, media['duration'] - gap), 0.35, (clock, media, elapsed))
        # The saved composition and its link carry the clocking.
        record = page.evaluate('() => SimvltaneaStudio.normalizeComposition(SimvltaneaStudio.compositionFromSearch(location.search))')
        self.assertEqual(record['clocking'], state['record'])
        self.assertIn('clock=sync', page.evaluate('location.search'))

    def test_the_cycle_display_shows_the_clocks_and_the_realignment(self):
        page = self.open('?seed=99&mix=s0.1.2&evolve=0&clock=sync&cycle=2&ratios=1%2C3%2F2%2C2')
        self.clocked(page)
        self.assertTrue(page.is_hidden('#cycles'))
        page.keyboard.press('d')
        page.wait_for_function("() => document.querySelectorAll('#cycles-list li').length === 3")
        self.assertTrue(page.is_visible('#cycles'))
        # Rates 1, 3/2 and 2 over a 2-second cycle are all back at their phases every 4 seconds.
        self.assertIn('every loop is back at its start every 4 s', page.text_content('#cycles-head'))
        texts = page.eval_on_selector_all('#cycles-list .cyc-text', 'items => items.map(i => i.textContent)')
        self.assertEqual([text.split(' · ')[0] for text in texts], ['×1', '×3/2', '×2'])
        labels = page.eval_on_selector_all('#cycles-list li', 'items => items.map(i => i.getAttribute("aria-label"))')
        self.assertTrue(all(label.startswith(f'Panel {k + 1}: ') for k, label in enumerate(labels)), labels)
        page.keyboard.press('d')
        self.assertTrue(page.is_hidden('#cycles'))
        self.assertFalse(self.harness.snapshot(self, page)['clocking']['shown'])

    def test_the_export_plays_each_panel_at_its_rate_from_its_phase(self):
        export = '''async () => { const r = await SimvltaneaStudio.exportComposition({seconds: 1, width: 160, height: 90});
          return {sha256: r.sha256, size: r.blob.size}; }'''
        base = '?seed=99&mix=s0.1.2&evolve=0'
        plain = self.open(base)
        unclocked = plain.evaluate(export)
        clocked_page = self.open(base + '&clock=sync&cycle=2&ratios=1%2C3%2F2%2C2&phases=0%2C1%2F4%2C1%2F2')
        self.clocked(clocked_page)
        first, second = clocked_page.evaluate(export), clocked_page.evaluate(export)
        self.assertGreater(first['size'], 0)
        # Deterministic, and not the unclocked export: the panels start at their phases and run at their rates.
        self.assertEqual(first, second)
        self.assertNotEqual(first['sha256'], unclocked['sha256'])

    def expected_seeded(self, record: dict, seed: int, n: int) -> list[dict]:
        values = {key: value for key, value in record.items()}
        return python_seeded(values, seed, n)

    def test_a_seeded_link_plays_play_clocks_drawn_clocks_and_a_shuffle_draws_again(self):
        query = '?seed=99&evolve=0&clock=free&phases=seeded&drift=seeded&dmax=1%2F50'
        page = self.harness.open(self, query=query)
        snap = self.harness.settled(self, page)
        state = self.clocked(page)
        self.assertEqual(state['record'], {'mode': 'free', 'master_rate': '1', 'cycle_seconds': '4', 'ratios': ['1'],
                                           'phases': 'seeded', 'drift': 'seeded', 'drift_max': '1/50'})
        self.assertEqual(state['clocks'], self.expected_seeded(state['record'], 99, snap['panels']))
        for clock, media in zip(state['clocks'], state['media']):
            self.assertAlmostEqual(media['rate'], float(Fraction(clock['rate'])), places=9)
        # The cycle display shows each drawn drift.
        page.keyboard.press('d')
        page.wait_for_function('n => document.querySelectorAll("#cycles-list li").length === n', arg=snap['panels'])
        texts = page.eval_on_selector_all('#cycles-list .cyc-text', 'items => items.map(i => i.textContent)')
        self.assertEqual([text.split(' · ')[0] for text in texts],
                         [f"×1 ({clock['drift']} drift)" if clock['drift'] != '0' else '×1' for clock in state['clocks']])
        # The file and the link keep `seeded` as written, in composition format version 5.
        written = json.loads(page.evaluate('SimvltaneaStudio.compositionFile(SimvltaneaStudio.compositionFromSearch(location.search))'))
        self.assertEqual((written['format'], written['clocking']['phases'], written['clocking']['drift']),
                         ('simvltanea.composition/5', 'seeded', 'seeded'))
        # A shuffle draws a new seed, and with it new phases and drifts.
        page.keyboard.press('r')
        page.wait_for_function('seed => SimvltaneaStudio.snapshot().seed !== seed', arg=99)
        after = self.harness.settled(self, page)
        state = self.clocked(page)
        self.assertEqual(state['clocks'], self.expected_seeded(state['record'], after['seed'], after['panels']))
        self.assertIn('phases=seeded', page.evaluate('location.search'))

    def test_a_seeded_export_is_deterministic_and_uses_the_drawn_clocks(self):
        export = '''async () => { const r = await SimvltaneaStudio.exportComposition({seconds: 1, width: 160, height: 90});
          return {sha256: r.sha256, size: r.blob.size}; }'''
        base = '?seed=99&mix=s0.1.2&evolve=0&clock=sync&cycle=2'
        written = self.open(base + '&phases=0%2C1%2F4%2C1%2F2')
        self.clocked(written)
        plain = written.evaluate(export)
        seeded_page = self.open(base + '&phases=seeded')
        state = self.clocked(seeded_page)
        self.assertEqual(state['clocks'], self.expected_seeded(state['record'], 99, 3))
        first, second = seeded_page.evaluate(export), seeded_page.evaluate(export)
        self.assertGreater(first['size'], 0)
        self.assertEqual(first, second)
        self.assertNotEqual(first['sha256'], plain['sha256'])

    def test_the_dialog_offers_seeded_phases_and_drift(self):
        page = self.open('?seed=99&mix=s0.1.2&evolve=0')
        page.keyboard.press('g')
        page.wait_for_function("() => document.querySelector('#clocking-settings').open")
        page.select_option('#clk-mode', 'free')
        self.assertTrue(page.is_visible('#clk-drift-seeded'))
        self.assertTrue(page.is_hidden('#clk-dmax-row'))
        page.check('#clk-phases-seeded')
        self.assertTrue(page.is_disabled('#clk-phases'))
        page.check('#clk-drift-seeded')
        self.assertTrue(page.is_visible('#clk-dmax'))
        page.fill('#clk-dmax', '1/10')
        page.click('#clk-apply')
        self.assertEqual(page.text_content('#clk-status'), 'Not applied: the clocking setting drift_max is out of range.')
        page.fill('#clk-dmax', '1/100')
        page.click('#clk-apply')
        state = self.clocked(page)
        self.assertEqual((state['record']['phases'], state['record']['drift'], state['record']['drift_max']),
                         ('seeded', 'seeded', '1/100'))
        self.assertEqual(state['clocks'], self.expected_seeded(state['record'], 99, 3))
        search = page.evaluate('location.search')
        self.assertIn('phases=seeded', search)
        self.assertIn('dmax=1%2F100', search)
        # Reopened, the dialog shows what it applied.
        page.keyboard.press('Escape')
        page.keyboard.press('g')
        page.wait_for_function("() => document.querySelector('#clocking-settings').open")
        self.assertTrue(page.is_checked('#clk-phases-seeded') and page.is_checked('#clk-drift-seeded'))
        self.assertEqual(page.input_value('#clk-dmax'), '1/100')
        # Sync has no drift: the drift choices hide, and seeded phases stay.
        page.select_option('#clk-mode', 'sync')
        self.assertTrue(page.is_hidden('#clk-drift-seeded') and page.is_hidden('#clk-dmax-row'))
        page.click('#clk-apply')
        state = self.clocked(page)
        self.assertEqual((state['record']['mode'], state['record']['phases'], state['record']['drift']), ('sync', 'seeded', ['0']))

    def test_the_dialog_applies_refuses_and_turns_clocking_off(self):
        page = self.open('?seed=99&mix=s0.1.2&evolve=0')
        self.assertIsNone(self.harness.snapshot(self, page)['clocking']['record'])
        page.keyboard.press('g')
        page.wait_for_function("() => document.querySelector('#clocking-settings').open")
        page.select_option('#clk-mode', 'sync')
        page.fill('#clk-ratios', '1, 9')
        page.click('#clk-apply')
        self.assertEqual(page.text_content('#clk-status'), 'Not applied: the clocking setting ratios is out of range.')
        self.assertIsNone(self.harness.snapshot(self, page)['clocking']['record'])
        page.fill('#clk-master', '4')
        page.fill('#clk-ratios', '1, 3')
        page.click('#clk-apply')
        self.assertEqual(page.text_content('#clk-status'), 'Not applied: panel 2 would play at rate 12, outside 1/16 to 8.')
        page.fill('#clk-master', '1/2')
        page.fill('#clk-ratios', '1, 3/2, 2')
        page.fill('#clk-phases', 'even')
        page.click('#clk-apply')
        state = self.clocked(page)
        self.assertEqual([clock['rate'] for clock in state['clocks']], ['1/2', '3/4', '1'])
        self.assertEqual([clock['phase'] for clock in state['clocks']], ['0', '1/3', '2/3'])
        self.assertEqual(page.evaluate('new URLSearchParams(location.search).get("cr")'), '1/2')
        page.click('#clk-off')
        page.wait_for_function('() => [...compositionRuntime.nodes.values()].every(n => n.media.playbackRate === 1)')
        search = page.evaluate('location.search')
        for key in ('clock=', 'cr=', 'ratios=', 'phases='):
            self.assertNotIn(key, search)
        self.assertIsNone(self.harness.snapshot(self, page)['clocking']['record'])
        page.keyboard.press('Escape')
        page.wait_for_function("() => !document.querySelector('#clocking-settings').open")


    # ---- Codex review of #260 ----

    def test_a_list_entry_past_the_last_panel_does_not_turn_the_clocks_off(self):
        # Rate 16 for a third panel would be refused for twelve panels; this link has two, as its file reader says.
        page = self.harness.open(self, query='?seed=99&mix=s0.1&evolve=0&clock=sync&cr=2&ratios=1%2C1%2C8')
        self.harness.playing(self, page, 2)
        state = self.clocked(page)
        self.assertEqual((state['record']['master_rate'], state['record']['ratios']), ('2', ['1', '1', '8']))
        self.assertEqual([media['rate'] for media in state['media']], [2, 2])
        record = page.evaluate('() => SimvltaneaStudio.normalizeComposition(SimvltaneaStudio.compositionFromSearch(location.search))')
        self.assertEqual(record['clocking'], state['record'])

    def test_a_panel_more_than_the_clocking_can_play_is_refused_with_the_reason(self):
        # Codex review of 2490eb7 on #310: the link's third ratio (rate 16) is fine for two panels only.
        page = self.harness.open(self, query='?seed=99&mix=s0.1&evolve=0&clock=sync&cr=2&ratios=1%2C1%2C8')
        self.harness.playing(self, page, 2)
        self.clocked(page)
        page.evaluate('document.activeElement.blur()')
        page.keyboard.press('+')
        page.wait_for_function('() => /^Not 3 panels: .*rate 16/.test(document.querySelector("#toast").textContent)',
                               timeout=5000)
        snapshot = self.harness.snapshot(self, page)
        self.assertEqual(snapshot['panels'], 2)
        self.assertEqual([media['rate'] for media in self.clocked(page)['media']], [2, 2])

    def test_a_family_change_the_clocking_cannot_play_turns_it_off_and_says_why(self):
        # Claude review of 9b671ec on #310: the clocking must not switch itself off in silence and leave the
        # address carrying it, or the link would not reproduce what is on screen. The link's clocking was
        # checked for its one strip; Authored mosaics start at two panels, and the second plays at rate 16.
        page = self.harness.open(self, query='?seed=99&mix=s0&evolve=0&clock=sync&cr=2&ratios=1%2C8')
        self.harness.playing(self, page, 1)
        self.assertEqual([media['rate'] for media in self.clocked(page)['media']], [2])
        self.assertEqual(self.harness.snapshot(self, page)['family'], 'strips')
        page.evaluate("() => document.querySelector('#families button[data-family=\"authored\"]').click()")
        page.wait_for_function("() => SimvltaneaStudio.snapshot().family === 'authored'", timeout=10000)
        self.assertEqual(self.harness.snapshot(self, page)['panels'], 2)
        page.wait_for_function('() => /^Clocking off for 2 panels: panel 2 would play at rate 16/.test(document.querySelector("#toast").textContent)',
                               timeout=10000)
        page.wait_for_function('() => SimvltaneaStudio.snapshot().clocking.record === null', timeout=5000)
        search = page.evaluate('location.search')
        self.assertNotIn('clock=', search)
        self.assertNotIn('ratios=', search)
        page.wait_for_function('() => [...compositionRuntime.nodes.values()].every(n => !n.active || n.active.media.playbackRate === 1)',
                               timeout=10000)
        record = page.evaluate('() => SimvltaneaStudio.normalizeComposition(SimvltaneaStudio.compositionFromSearch(location.search))')
        self.assertIsNone(record.get('clocking'))

    def test_a_voice_made_when_sound_comes_on_later_follows_its_panels_clock(self):
        page = self.harness.open(self, query='?gen=1&seed=5&evolve=0&clock=sync&cr=2')
        self.harness.playing(self, page, None)
        state = self.clocked(page)
        self.assertTrue(all(media['rate'] == 2 for media in state['media']))
        self.assertTrue(all(voice is None for voice in state['voices']), 'no voices before sound is on')
        page.evaluate("document.querySelector('#speaker').click()")
        page.wait_for_function('() => SimvltaneaStudio.snapshot().clocking.voices.every(v => v !== null)', timeout=30000)
        for voice in self.clocked(page)['voices']:
            self.assertAlmostEqual(voice['period'], voice['seconds'] / 2, places=9)

    def test_turning_clocking_off_while_paused_after_a_new_clocking_returns_every_panel_to_rate_1(self):
        page = self.open('?seed=99&mix=s0.1.2&evolve=0&clock=sync&cr=2')
        self.clocked(page)
        page.evaluate("document.querySelector('#play').click()")
        page.wait_for_function('() => SimvltaneaStudio.snapshot().paused && !compositionRuntime.running')
        page.keyboard.press('g')
        page.wait_for_function("() => document.querySelector('#clocking-settings').open")
        page.fill('#clk-master', '3/2')
        page.click('#clk-apply')
        self.assertIsNone(self.harness.snapshot(self, page)['clocking']['epoch'])
        page.click('#clk-off')
        page.wait_for_function('() => [...compositionRuntime.nodes.values()].every(n => n.decks.every(d => '
                               'd.media.playbackRate === 1 && d.media.defaultPlaybackRate === 1))', timeout=5000)
        self.assertTrue(self.harness.snapshot(self, page)['paused'])


    def test_panels_kept_through_a_change_of_count_take_their_new_even_phases(self):
        page = self.harness.open(self, query='?seed=99&mix=s0.1.2.3&evolve=0&clock=sync&cycle=4&phases=even')
        self.harness.playing(self, page, 4)
        self.assertEqual([clock['offset'] for clock in self.clocked(page)['clocks']], ['0', '1', '2', '3'])
        page.evaluate('document.activeElement.blur()')
        page.keyboard.press('-')
        self.harness.playing(self, page, 3)
        # Every panel, kept or not, stands where its new clock says: offset + elapsed * rate, wrapped at the end.
        page.wait_for_function('''() => { const c = SimvltaneaStudio.snapshot().clocking, r = compositionRuntime;
          if (!c.clocks || c.clocks.length !== 3 || c.epoch === null) return false;
          const nodes = [...r.nodes.values()].sort((a, b) => a.ordinal - b.ordinal);
          return nodes.length === 3 && nodes.every((n, k) => { const [a, b = '1'] = c.clocks[k].offset.split('/');
            const d = n.media.duration, want = (Number(a) / Number(b) + (r.clock.simTime - c.epoch)) % d;
            const gap = Math.abs(n.media.currentTime - want); return Math.min(gap, d - gap) < 0.35; }); }''', timeout=15000)
        self.assertEqual([clock['offset'] for clock in self.clocked(page)['clocks']], ['0', '4/3', '8/3'])


    def test_an_incoming_clip_plays_on_its_panels_clock_through_the_crossfade(self):
        page = self.open('?seed=99&mix=s0.1.2&evolve=0&clock=sync&cr=2')
        self.clocked(page)
        # Sample the incoming deck's rate on every frame of the crossfade that the next clip brings.
        page.evaluate('''() => { window.fadeRates = [];
          const look = () => { const f = compositionRuntime.fade;
            if (f && f.incoming && f.incoming.media) window.fadeRates.push(f.incoming.media.playbackRate);
            requestAnimationFrame(look); }; look(); }''')
        page.evaluate('document.activeElement.blur()')
        page.keyboard.press('1')
        page.keyboard.press('n')
        page.wait_for_function('() => window.fadeRates.length > 10 && !compositionRuntime.fade', timeout=30000)
        rates = page.evaluate('window.fadeRates')
        self.assertEqual(rates[-1], 2)
        self.assertGreater(rates.count(2), len(rates) * 0.8, rates)


if __name__ == '__main__':
    unittest.main()
