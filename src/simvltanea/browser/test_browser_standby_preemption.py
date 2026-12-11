"""A standby preempted by a new preparation retires its held source before
its blob read is cancelled, so the cancel is owned by an engine event
(workforce #699): a ready, paused standby's cancelled read must never show
up as an unattributed request failure."""
import json
from pathlib import Path
from simvltanea import subprocess_retry as retry
import unittest

LIVE = Path(__file__).with_name('browser.live.js')


def run_js(body):
    completed = retry.run(['node', '-e', "const {Session} = require(process.argv[1]);\n" + body,
                           str(LIVE)], check=True, capture_output=True, text=True, timeout=15)
    return json.loads(completed.stdout)


class StandbyPreemptionTests(unittest.TestCase):
    def run_session(self, standbyUrl, proof=True):
        now = [1000]
        body = r'''
let now = __NOW__;
Object.defineProperty(globalThis, 'performance', {value: {now: () => now}, configurable: true});
const created = [], revoked = [], retiredProgress = [], events = [];
globalThis.URL.createObjectURL = () => { const u = 'blob:test-' + created.length; created.push(u); return u; };
globalThis.URL.revokeObjectURL = u => revoked.push(u);
const progress = {
  assign(url, w) { this.url = url; },
  retire(w) { retiredProgress.push({url: this.url, wall: w}); },
  setForeground() {},
  snapshot() { return {lifetimeMaxGapMs: 0, sourceChanges: 0}; }
};
const media = (ready, src) => {
  let current = src;
  const timers = [];
  return {dataset: {loopId: 'one'}, style: {}, paused: true, muted: false, readyState: ready,
    currentSrc: src, error: null,
    pause() { this.paused = true; }, removeAttribute() {}, addEventListener() {}, removeEventListener() {},
    play() { return Promise.resolve(); },
    requestVideoFrameCallback(cb) {
      timers.push(setTimeout(() => cb(1234, {mediaTime: 0.1, presentedFrames: 1}), 0));
      timers.push(setTimeout(() => cb(1235, {mediaTime: 0.2, presentedFrames: 2}), 0));
      return timers.length;
    },
    cancelVideoFrameCallback(id) { while (timers.length) clearTimeout(timers.pop()); },
    load() { this.readyState = 0; this.currentSrc = ''; },
    set src(v) { current = v; this.currentSrc = v; }};
};
const session = Object.create(Session.prototype);
Object.assign(session, {
  proof: __PROOF__, proofRetired: [], proofRetiredCount: 0, proofMaxGapMs: 0,
  sources: new Map(), events, clock: {simTime: 0}, running: true, effectsEnabled: false,
  record: (type, id, detail) => events.push({type, id, ...detail}),
  recordNativeRescue() {}, applyDeckEffects() {}, applyLayout() {}, updateAudio() {},
  bind() {}, notifyDeckAudio() {}, notifyAudio() {}, interruptLoopSeek() {}, options: {},
  gate: {acquire: async () => () => {}},
  prime: async () => {},
  watchHandoff: () => ({ready: Promise.resolve(), assert() {}, stop() {}, timeout() {}}),
  watchStarvedProgress: () => () => {},
  playPromoted: async function() { return true; },
  withPreparation: async (task) => task(),
});
const held = __STANDBY__;
const standby = {media: media(4, held), url: held, item: {sha256: 'held'}, sourceEpoch: 7, loopSeek: null,
  residentIdentity: null, residentSource: null, progress, proofDeck: 1, weight: 0, callbacks: 0,
  presence: 1, spectralPriority: 1, enteredAt: null};
const outgoing = {media: media(0, ''), url: null, item: {sha256: 'current'}, sourceEpoch: 9, loopSeek: null,
  residentIdentity: null, residentSource: null, progress, proofDeck: 0, weight: 0, callbacks: 0,
  presence: 1, spectralPriority: 1, enteredAt: null};
const node = {id: 'one', decks: [standby, outgoing], active: outgoing, media: outgoing.media,
  box: {style: {}}, resting: false};
session.nodes = new Map([['one', node]]); session.disposed = false;
const item = {sha256: 'next', file: {}};
const signal = {aborted: false, addEventListener() {}, removeEventListener() {}};
(async () => {
  await session.replacePrepared(node, item, 'source-1', signal, 0, false, null, {});
  console.log(JSON.stringify({events, standbyUrl: standby.url, standbyReady: standby.media.readyState,
    standbyCurrentSrc: standby.media.currentSrc, retiredProgress, revoked,
    nodeActiveIsStandby: node.active === standby}));
  process.exit(0);
})();
'''
        body = body.replace('__NOW__', str(now[0])).replace('__PROOF__', 'true' if proof else 'false')
        body = body.replace('__STANDBY__', 'null' if standbyUrl is None else f"'{standbyUrl}'")
        return run_js(body)

    def test_loaded_standby_is_retired_before_its_read_is_cancelled(self):
        result = self.run_session('blob:test-held')
        # The held source is retired first, owned by an engine event.
        owned = [e for e in result['events'] if e.get('type') == 'resource-retired']
        self.assertEqual(len(owned), 1)
        event = owned[0]
        self.assertEqual(event['id'], 'one')
        self.assertEqual(event['role'], 'deck')
        self.assertEqual(event['url'], 'blob:test-held')
        self.assertEqual(event['currentSrc'], '')
        self.assertEqual(event['readyState'], 0)
        self.assertEqual(event['paused'], True)
        # The cancel therefore follows an owned record: readyState flipped to 0.
        self.assertEqual(result['standbyReady'], 0)
        # The held blob is released and the deck takes the new source.
        self.assertIn('blob:test-held', result['revoked'])
        self.assertTrue(result['standbyUrl'].startswith('blob:test-') and result['standbyUrl'] != 'blob:test-held')
        self.assertTrue(result['nodeActiveIsStandby'])
        # The held source's progress was sealed before the reload.
        self.assertEqual(len(result['retiredProgress']), 1)
        self.assertEqual(result['retiredProgress'][0]['wall'], 1000)

    def test_fresh_standby_with_no_held_source_is_not_retired(self):
        result = self.run_session(None)
        self.assertFalse(any(e.get('type') == 'resource-retired' for e in result['events']))
        self.assertTrue(result['standbyUrl'].startswith('blob:test-'))
        self.assertEqual(result['retiredProgress'], [])
        self.assertEqual(result['revoked'], [])
        self.assertTrue(result['nodeActiveIsStandby'])

    def test_without_proof_the_media_ops_still_happen_no_event_is_recorded(self):
        result = self.run_session('blob:test-held', proof=False)
        self.assertFalse(any(e.get('type') == 'resource-retired' for e in result['events']))
        self.assertEqual(result['standbyReady'], 0)
        self.assertIn('blob:test-held', result['revoked'])


if __name__ == '__main__':
    unittest.main()
