"""The sustained poll keeps ordered observations when the host collector stalls,
times every stage of the observation path separately, reports buffer overflow,
and still attributes gaps and freezes correctly; no browser required."""
from __future__ import annotations

import json
from pathlib import Path
from simvltanea import subprocess_retry as retry
import unittest

from simvltanea.browser.test_webkit_verifier import PARKED_BLOB, classify_resources

MODULE = Path(__file__).with_name('verify_webkit_sustained.js')
DIAGNOSTICS = Path(__file__).with_name('webkit_sampler_diagnostics.js')


def node_run(program: str, *arguments: str) -> dict:
    completed = retry.run(['node', '-e', program, *arguments], check=True,
                          capture_output=True, text=True, timeout=20)
    return json.loads(completed.stdout)


class StubPage:
    """A page whose evaluate can be delayed (host collector lag) and frozen."""


class ObservationSessionTests(unittest.TestCase):
    def run_session(self, duration_ms: int, sample_ms: int, evaluate_delay_ms: int,
                    append_delay_ms: int = 0, freeze_from_ms: int | None = None,
                    freeze_to_ms: int | None = None) -> dict:
        return node_run(r'''
(async () => {
const {observeSession} = require(process.argv[1]);
const {decodeFreezes} = require(process.argv[2]);
const journal = {records: [], append: async (type, value) => {
  if (%d > 0) await new Promise(resolve => setTimeout(resolve, %d));
  journal.records.push({type, wall: value.wall});
}};
let wall = 0;
const page = {
  evaluate: async () => {
    if (%d > 0) await new Promise(resolve => setTimeout(resolve, %d));
    wall += %d;
    const frozen = wall >= %s && wall < %s;
    return {wall, simTime: frozen ? 20 : wall / 1000,
      decks: [{id: 'loop-1', deck: 0, populated: true, paused: false, ready: 4,
        callbacks: frozen ? 0 : wall, quality: {totalVideoFrames: frozen ? 0 : wall}}],
      nodes: [], running: true, hidden: false, audioState: 'running', lastFailure: null,
      foregroundLimit: 4, populated: 1, playing: frozen ? 0 : 1, standbys: 0, maxStandbys: 1};
  }
};
const session = await observeSession(page, journal, {durationMs: %d, sampleMs: %d});
process.stdout.write(JSON.stringify({
  samples: session.samples.length, overflowed: session.overflowed, coarse: session.coarse.length,
  walls: session.samples.map(sample => sample.wall),
  recordWalls: journal.records.filter(record => record.type === 'sample').map(record => record.wall),
  measurements: session.samples.map(sample => sample.measurement),
  freeze: decodeFreezes(session.samples),
}));
})().catch(error => { console.error(error); process.exitCode = 1; });
''' % (append_delay_ms, append_delay_ms, evaluate_delay_ms, evaluate_delay_ms, sample_ms,
       str(freeze_from_ms) if freeze_from_ms is not None else 'null',
       str(freeze_to_ms) if freeze_to_ms is not None else 'null',
       duration_ms, sample_ms), str(MODULE), str(DIAGNOSTICS))

    def test_sampling_keeps_ordered_observations_and_times_each_stage(self):
        # The host collector is delayed 100 ms per sample: evaluation, not
        # journaling, is where the time goes.
        out = self.run_session(6000, 137, 100)
        self.assertGreaterEqual(out['samples'], 12)
        self.assertLessEqual(out['samples'], 35)
        walls = out['walls']
        self.assertEqual(walls, sorted(walls))
        self.assertTrue(all(b > a for a, b in zip(walls, walls[1:])), walls)
        # Delivery order matches observation order and nothing is lost.
        self.assertEqual(out['recordWalls'], walls)
        for measurement in out['measurements']:
            self.assertIsInstance(measurement['evaluateMs'], (int, float))
            self.assertGreaterEqual(measurement['evaluateMs'], 0)
            for key in ('enqueuedMs', 'queuedMs', 'writtenMs'):
                self.assertIsInstance(measurement[key], (int, float))
                self.assertGreaterEqual(measurement[key], 0)
        # The captured delay shows up in evaluation time, not in queueing.
        self.assertTrue(any(m['evaluateMs'] > 100 for m in out['measurements']), out['measurements'])
        self.assertGreaterEqual(out['coarse'], 1)
        for measurement in out['measurements']:
            coarse = measurement.get('coarseMs')
            if coarse is not None:
                self.assertIsInstance(coarse, (int, float))
                self.assertGreaterEqual(coarse, 0)

    def test_a_slow_journal_overflows_the_bounded_buffer_and_counts_it(self):
        # Sampling is twice as fast as the journal can write: the bounded
        # buffer overflows, the overflow is counted, and delivered records
        # still arrive in observation order.
        out = self.run_session(3000, 5, 0, append_delay_ms=10)
        self.assertGreater(out['overflowed'], 0, out)
        recordWalls = out['recordWalls']
        self.assertEqual(recordWalls, sorted(recordWalls))
        self.assertTrue(all(b > a for a, b in zip(recordWalls, recordWalls[1:])), recordWalls)
        self.assertLess(len(recordWalls), out['samples'])

    PAGE = r'''
let wall = 0;
const page = {evaluate: async () => { wall += 50; return {wall, simTime: wall / 1000,
  decks: [], nodes: [], running: true, hidden: false, audioState: 'running', lastFailure: null,
  foregroundLimit: 4, populated: 1, playing: 1, standbys: 0, maxStandbys: 1}; }};
'''

    def test_a_journal_failure_rejects_the_session_without_an_unhandled_rejection(self):
        out = node_run(r'''
const {observeSession} = require(process.argv[1]);
let unhandled = 0; process.on('unhandledRejection', () => { unhandled++; });
''' + self.PAGE + r'''
const journal = {append: async () => { throw new Error('journal stream error'); }};
const samples = [], coarse = [];
(async () => {
  let message = null;
  try { await observeSession(page, journal, {durationMs: 2000, sampleMs: 10, samples, coarse}); }
  catch (error) { message = error.message; }
  await new Promise(resolve => setTimeout(resolve, 50));
  process.stdout.write(JSON.stringify({message, unhandled, kept: samples.length}));
})();
''', str(MODULE))
        self.assertEqual(out['message'], 'journal stream error')
        self.assertEqual(out['unhandled'], 0)
        # Observations taken before the failure stay in the caller's arrays.
        self.assertGreaterEqual(out['kept'], 1)

    def test_a_later_observation_failure_keeps_earlier_samples(self):
        out = node_run(r'''
const {observeSession} = require(process.argv[1]);
''' + self.PAGE + r'''
let calls = 0; const inner = page.evaluate;
page.evaluate = async () => { if (++calls > 5) throw new Error('browser gone'); return inner(); };
const journal = {append: async () => {}};
const samples = [], coarse = [];
(async () => {
  let message = null;
  try { await observeSession(page, journal, {durationMs: 2000, sampleMs: 10, samples, coarse}); }
  catch (error) { message = error.message; }
  process.stdout.write(JSON.stringify({message, kept: samples.length, coarse: coarse.length}));
})();
''', str(MODULE))
        self.assertEqual(out['message'], 'browser gone')
        self.assertGreaterEqual(out['kept'], 3)
        self.assertGreaterEqual(out['coarse'], 1)

    def test_delivery_timings_are_persisted_in_the_journal(self):
        out = node_run(r'''
const {observeSession} = require(process.argv[1]);
''' + self.PAGE + r'''
const records = [];
const journal = {append: async (type, value) => { records.push({type, json: JSON.stringify(value)}); }};
(async () => {
  const session = await observeSession(page, journal, {durationMs: 300, sampleMs: 10});
  const rows = records.filter(r => r.type === 'sample').map(r => JSON.parse(r.json));
  const timings = records.filter(r => r.type === 'sample-timing').map(r => JSON.parse(r.json));
  process.stdout.write(JSON.stringify({samples: session.samples.length, rows: rows.length,
    queuedInRow: rows.every(row => Number.isFinite(row.measurement.queuedMs)),
    timings: timings.length,
    timingsValid: timings.every(t => Number.isFinite(t.queuedMs) && Number.isFinite(t.writtenMs)),
    walls: timings.map(t => t.wall), rowWalls: rows.map(row => row.wall)}));
})();
''', str(MODULE))
        self.assertGreater(out['rows'], 0)
        self.assertTrue(out['queuedInRow'])
        self.assertEqual(out['timings'], out['rows'])
        self.assertTrue(out['timingsValid'])
        self.assertEqual(out['walls'], out['rowWalls'])

    def test_the_writer_drains_before_a_failing_session_returns(self):
        out = node_run(r'''
const {observeSession} = require(process.argv[1]);
''' + self.PAGE + r'''
let calls = 0; const inner = page.evaluate;
page.evaluate = async () => { if (++calls > 4) throw new Error('browser gone'); return inner(); };
const delivered = []; let closed = false, afterClose = 0;
const journal = {append: async (type, value) => {
  await new Promise(resolve => setTimeout(resolve, 80));
  if (closed) afterClose++;
  delivered.push(type);
}};
const samples = [], coarse = [];
(async () => {
  let message = null;
  try { await observeSession(page, journal, {durationMs: 2000, sampleMs: 1, samples, coarse}); }
  catch (error) { message = error.message; }
  closed = true;
  await new Promise(resolve => setTimeout(resolve, 300));
  process.stdout.write(JSON.stringify({message, kept: samples.length, afterClose,
    delivered: delivered.filter(type => type === 'sample').length}));
})();
''', str(MODULE))
        self.assertEqual(out['message'], 'browser gone')
        self.assertEqual(out['afterClose'], 0)
        self.assertEqual(out['delivered'], out['kept'])

    def test_queue_time_excludes_the_coarse_snapshot(self):
        out = node_run(r'''
const {observeSession} = require(process.argv[1]);
''' + self.PAGE + r'''
const inner = page.evaluate;
global.SimvltaneaStudio = {snapshot: () => ({})};
page.evaluate = async fn => {
  if (typeof fn === 'function' && String(fn).includes('SimvltaneaStudio')) {
    await new Promise(resolve => setTimeout(resolve, 150)); return {};
  }
  return inner();
};
const journal = {append: async () => {}};
(async () => {
  const session = await observeSession(page, journal, {durationMs: 100, sampleMs: 10});
  const first = session.samples[0].measurement;
  process.stdout.write(JSON.stringify({coarseMs: first.coarseMs, queuedMs: first.queuedMs}));
})();
''', str(MODULE))
        self.assertGreaterEqual(out['coarseMs'], 140)
        self.assertLess(out['queuedMs'], 50)

    def test_an_observer_delay_is_attributed_to_the_host_not_the_page(self):
        out = node_run(r'''
const diagnostics = require(process.argv[1]);
const row = (wall, sim, callbacks) => ({wall, simTime: sim, decks: [{id: 'loop-1',
  deck: 0, populated: true, paused: false, ready: 4, callbacks,
  quality: {totalVideoFrames: callbacks}}], nodes: [],
  runner: {sentAtMs: wall, returnedAtMs: wall + 10, eventLoopLagMs: 0, loadAvg1: 0}});
// The host takes 1.5 s to answer one poll while the page's clock and callbacks
// keep advancing: the gap belongs to the observer.
process.stdout.write(JSON.stringify(diagnostics.samplerGaps([
  row(10000, 10.0, 1000),
  row(11500, 11.5, 1150),
])));
''', str(DIAGNOSTICS))
        self.assertEqual(out['count'], 1)
        self.assertEqual(out['gaps'][0]['gapMs'], 1500)
        self.assertTrue(out['gaps'][0]['pageAlive'])
        self.assertEqual(out['pageAliveCount'], 1)

    def test_a_frozen_page_gap_is_not_attributed_to_the_observer(self):
        out = node_run(r'''
const diagnostics = require(process.argv[1]);
const row = (wall, sim, callbacks) => ({wall, simTime: sim, decks: [{id: 'loop-1',
  deck: 0, populated: true, paused: false, ready: 4, callbacks,
  quality: {totalVideoFrames: callbacks}}], nodes: [],
  runner: {sentAtMs: wall, returnedAtMs: wall + 10, eventLoopLagMs: 0, loadAvg1: 0}});
// The page stopped during the gap: that is a page stall, not host lag.
process.stdout.write(JSON.stringify(diagnostics.samplerGaps([
  row(10000, 10.0, 1000),
  row(11500, 10.0, 1000),
])));
''', str(DIAGNOSTICS))
        self.assertEqual(out['count'], 1)
        self.assertFalse(out['gaps'][0]['pageAlive'])
        self.assertEqual(out['pageAliveCount'], 0)

    def test_a_real_page_freeze_between_samples_is_reported(self):
        out = self.run_session(6000, 137, 0, freeze_from_ms=1500, freeze_to_ms=4000)
        self.assertGreater(out['freeze']['count'], 0, out)
        self.assertGreaterEqual(out['freeze']['longestMs'], 1400)


class ArchivedFailingReceiptTests(unittest.TestCase):
    # Replay shape of hosted run 48766974444 (issue 727): the sampler lost its
    # observations around the cancelled read and again around promotion while
    # WebKit's clock and the deck's frame callbacks kept advancing. One observer
    # gap may be bridged when the page proves it ran; the second one may not.
    def parked_receipt(self, extra: str = '') -> dict:
        parked = 'globalThis.parkedCase = ' + json.dumps({
            'id': 'loop-2', 'before': 38178, 'error': 38504, 'first': 38429,
            'parked': 38642, 'lastPark': 42006, 'resume': 42157,
            'frames': [42163, 42196], 'visible': 42196, 'promoted': 44896,
        }) + ';\n' + PARKED_BLOB
        alignment = '''
for (const row of parkRows) {
  row.simTime = row.wall / 1000;
  if (row.wall > parkedCase.visible) row.decks[1].callbacks = row.wall;
}
// A second host gap opens between the last visible row and promotion while the
// page is frozen, so no observer gap can bridge it any more and the cancelled
// read cannot be admitted as a recovered loading standby.
parkRows.at(-2).wall = parkedCase.visible + 700;
for (const row of parkRows) {
  if (row.wall >= parkedCase.visible + 700) {
    row.simTime = (parkedCase.visible + 700) / 1000;
    row.decks[1].callbacks = 0;
  }
}
'''
        return classify_resources(parked + alignment + extra)

    def test_archived_two_gap_receipt_stays_red_without_extra_observations(self):
        summary = self.parked_receipt()
        self.assertFalse(summary['pass'], summary)
        self.assertEqual(summary['resourceErrors']['admittedPreparations'], [])
        self.assertGreater(len(summary['resourceErrors']['unexpected']), 0, summary)

    def test_a_swapped_epoch_inside_the_lost_window_still_refuses(self):
        summary = self.parked_receipt('''
for (const row of parkRows) {
  if (row.wall >= parkedCase.visible + 700 && row.decks[1]) {
    row.decks[1].progress.epoch = 2;
    row.decks[1].progress.url = 'blob:http://127.0.0.1/swapped';
  }
}
''')
        self.assertFalse(summary['pass'], summary)
        self.assertEqual(summary['resourceErrors']['admittedPreparations'], [])

    def test_a_native_error_inside_the_lost_window_still_refuses(self):
        summary = self.parked_receipt('''
const row = result.prelude.samples.find(row => row.wall >= parkedCase.visible + 700);
row.nodes[0].nativeError = {code: 3, message: 'decode failure'};
''')
        self.assertFalse(summary['pass'], summary)
        self.assertEqual(summary['resourceErrors']['admittedPreparations'], [])


if __name__ == '__main__':
    unittest.main()
