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
        out = node('process.stdout.write(JSON.stringify(data.map(v => attempt(() => K.normalizeClocking(v)))));', cases)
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
  none: K.clockingSearchEntries(null)}));''', [TABLE[0][0], TABLE[1][0], TABLE[2][0], {'mode': 'sync'}])
        self.assertEqual(out['searches'][0], 'clock=sync&ratios=1%2C3%2F2%2C2&phases=0%2C1%2F4%2C1%2F2')
        self.assertEqual(out['searches'][1], 'clock=sync&cr=1%2F2&cycle=67%2F12&phases=even')
        self.assertEqual(out['searches'][3], 'clock=sync')
        self.assertEqual(out['back'], out['records'])
        # A link the page would not play as clocked reads as off, never as half a clocking.
        self.assertEqual(out['lenient'][:4], [None, None, None, None])
        self.assertEqual(out['lenient'][4]['ratios'], ['1', '3/2'])
        self.assertEqual(out['typed'], [['1', '3/2', '2'], 'even', None, None, ['-1/50', '1/50']])
        self.assertEqual(out['none'], [])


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


if __name__ == '__main__':
    unittest.main()
