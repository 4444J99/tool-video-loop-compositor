"""Fail-closed classification of recorded WebKit playback; no browser required."""
from __future__ import annotations

import json
from pathlib import Path
from simvltanea import subprocess_retry as retry
import unittest


VERIFIER = Path(__file__).with_name('verify_webkit_sustained.js')
FIXTURE = r'''
const {analyse} = require(process.argv[1]);
const result = {
  completed: true, elapsedMs: 182000, errors: [], consoleErrors: [], httpErrors: [], events: [],
  coarse: ['SPARSE_BREATH', 'STEADY_FLOW', 'BURST_CHORUS'].map(regime => ({studio: {ecosystem: {regime}}})),
  samples: Array.from({length: 1300}, (_, index) => ({
    wall: index * 140, running: true, hidden: false, audioState: 'running', lastFailure: null,
    foregroundLimit: 4, populated: 4, playing: 4, standbys: 0, maxStandbys: 1,
    nodes: Array.from({length: 4}, (_, slot) => ({
      id: `loop-${slot + 1}`, item: `clip-${slot}`, sha: `${index < 500 ? 'first' : 'next'}-${slot}`,
      deck: index < 500 ? 0 : 1, birth: index < 500 ? 0 : 70,
      current: (index % 20) / 10, decoded: (index % 20) / 10, callbacks: index,
      paused: false, resting: false, nativeError: null, phase: 'ACTIVE', ready: 4, seeking: false,
    })),
  })),
};
'''

NATIVE_PROGRESS = r'''
result.progressSchema = 1;
for (const [index, row] of result.samples.entries()) {
  row.progressSummary = {schema: 1, supported: true, maxGapMs: 140,
    suspensionCount: 0, retiredCount: index < 500 ? 0 : 4, retired: []};
  row.decks = row.nodes.map(node => {
    const url = `blob:${node.sha}`;
    node.progress = {schema: 1, supported: true, live: true, url, epoch: 1,
      changes: index + 1, sourceChanges: index < 500 ? index + 1 : index - 499,
      lastChangeWall: row.wall, mediaTime: node.decoded, foreground: true, running: true,
      foregroundSince: index < 500 ? 0 : 70000, lastForegroundChangeWall: row.wall,
      currentGapMs: 0, maxGapMs: 140, lifetimeMaxGapMs: 140};
    return {id: node.id, deck: node.deck, active: true, populated: true, paused: false,
      src: url, currentSrc: url, nativeError: null, progress: node.progress};
  });
}
'''

TRACE_RECOVERY = r'''
const recoveredUrl = 'blob:http://127.0.0.1/recovered';
result.requestFailures = [{wall: 12100, url: recoveredUrl, failure: {errorText: 'cancelled'}}];
const callbackProof = {schema: 1, supported: true, live: true, url: recoveredUrl,
  epoch: 1, changes: 102, sourceChanges: 2, lastChangeWall: 12400, mediaTime: .7,
  trace: [{wall: 12200, mediaTime: .6, changes: 101}, {wall: 12400, mediaTime: .7, changes: 102}]};
// The host receives the trace after the original 1s recovery deadline.
result.samples[100].decks = [{id: 'loop-1', deck: 0, active: true, populated: true,
  src: recoveredUrl, currentSrc: recoveredUrl, progress: callbackProof, nativeError: null}];
'''

RETIRED_BLOB = r'''
const retiredUrl = 'blob:http://127.0.0.1/retired';
result.events.push({type: 'resource-retired', role: 'deck', id: 'loop-1',
  url: retiredUrl, wall: 12000, readyState: 0, paused: true});
result.consoleErrors.push(Object.freeze({wall: 12100, phase: 'sustained', url: retiredUrl,
  message: 'Failed to load resource: The operation couldn’t be completed. (WebKitBlobResource error 1.)'}));
result.requestFailures = [{wall: 12100, phase: 'sustained', url: retiredUrl,
  failure: {errorText: 'cancelled'}}];
Object.freeze(result.consoleErrors);
'''

RECOVERED_BLOB = r'''
const recoveredUrl = 'blob:http://127.0.0.1/recovered';
result.requestFailures = [Object.freeze({wall: 12100, phase: 'sustained', url: recoveredUrl,
  failure: {errorText: 'cancelled'}})];
for (const [index, decoded, callbacks] of [[87, .6, 101], [88, .7, 102]]) {
  result.samples[index].decks = [{id: 'loop-1', deck: 0, active: true, populated: true,
    src: recoveredUrl, currentSrc: recoveredUrl, decoded, callbacks, nativeError: null}];
}
Object.freeze(result.requestFailures);
'''

UNLOCK_CANCELLED_BLOB = r'''
// Issue 408: the speaker gesture binds the deck to the audio graph and WebKit cancels the deck's blob read. The deck
// freezes for more than the 1 s recovery window, then advances; its own source keeps playing.
const unlockUrl = 'blob:http://127.0.0.1/unlock';
result.requestFailures = [Object.freeze({wall: 12100, phase: 'sound-unlock', url: unlockUrl, method: 'GET',
  resourceType: 'other', failure: {errorText: 'cancelled'}})];
for (let index = 87; index <= 101; index++) {
  const frozen = index < 100;
  result.samples[index].decks = [{id: 'loop-1', deck: 0, active: true, populated: true, src: unlockUrl,
    currentSrc: unlockUrl, decoded: frozen ? 2 : 2 + (index - 99) / 10, callbacks: frozen ? 57 : 57 + (index - 99) * 4,
    nativeError: null}];
}
Object.freeze(result.requestFailures);
'''

DEFERRED_STANDBY_BLOB = r"""
// A hidden standby finishes loading (ready 4), its read is cancelled, and it only decodes once promoted later.
const standbyUrl = 'blob:http://127.0.0.1/standby-deferred';
result.requestFailures = [Object.freeze({wall: 12100, phase: 'controlled-diagnostic-prelude', url: standbyUrl,
  failure: {errorText: 'cancelled'}})];
for (let index = 80; index <= 110; index++) {
  const promoted = index >= 100;
  result.samples[index].decks = [{id: 'loop-1', deck: 1, active: false, populated: true, src: standbyUrl,
    currentSrc: standbyUrl, ready: 4, weight: promoted ? 0.3 : 0, nativeError: null,
    decoded: promoted ? (index - 99) / 10 : 0, callbacks: promoted ? index : 1,
    progress: {foreground: promoted, foregroundSince: promoted ? 14000 : null}}];
}
Object.freeze(result.requestFailures);
"""

# The same standby recorded the way the runner records it (progress schema 1), which the last-resort proof requires.
RECORDED_STANDBY_BLOB = DEFERRED_STANDBY_BLOB + r"""
result.progressSchema = 1;
result.requestFailures = [Object.freeze({...result.requestFailures[0], method: 'GET', resourceType: 'other'})];
for (let index = 80; index <= 110; index++) {
  const deck = result.samples[index].decks[0], changed = deck.callbacks > 1 ? deck.callbacks - 99 : 0;
  deck.progress = {schema: 1, supported: true, live: true, url: standbyUrl, epoch: 1, changes: changed,
    sourceChanges: changed, lastChangeWall: changed ? result.samples[index].wall : null,
    mediaTime: changed ? deck.decoded : null, maxGapMs: 0, currentGapMs: 0, lifetimeMaxGapMs: 0,
    foreground: deck.progress.foreground, foregroundSince: deck.progress.foregroundSince};
}
"""

LOOP_SEEK_BLOB = r"""
// Run 48410064025 attempt 2 (held-sources): the visible deck stalls at its loop seam, the player seeks it back, the read
// in flight is cancelled, and the deck presents again just over 1 s later.
const seekUrl = 'blob:http://127.0.0.1/loop-seek';
result.progressSchema = 1;
result.requestFailures = [Object.freeze({wall: 12100, phase: 'controlled-diagnostic-prelude', url: seekUrl,
  method: 'GET', resourceType: 'other', failure: {errorText: 'cancelled'}})];
for (let index = 80; index <= 110; index++) {
  const wall = index * 140, back = wall >= 13300, changes = back ? index - 90 : 4;
  const decoded = back ? (index - 94) / 10 : 5;
  result.samples[index].decks = [{id: 'loop-1', deck: 0, active: true, populated: true, src: seekUrl,
    currentSrc: seekUrl, ready: 4, weight: 1, nativeError: null, decoded, callbacks: changes,
    progress: {schema: 1, supported: true, live: true, url: seekUrl, epoch: 1, changes, sourceChanges: changes,
      lastChangeWall: back ? wall : 11000, mediaTime: decoded, maxGapMs: 3000, currentGapMs: 0,
      lifetimeMaxGapMs: 3000}}];
}
const seekReceipt = {id: 'loop-1', url: seekUrl, sourceEpoch: 1};
result.samples[100].progressSummary = {...result.samples[100].progressSummary, nativeLoopSeek: {receipts: [
  {...seekReceipt, type: 'native-loop-seek-recovery', time: 9, wall: 11840},
  {...seekReceipt, type: 'native-loop-seek-recovered', attemptedAt: 9, wall: 13340}]}};
const receipts = result.samples[100].progressSummary.nativeLoopSeek.receipts;
"""

# Run 48521816188 attempt 2 (seeded): blob 9a32bc57-a0ea-4501-8b9d-787be8564601 on live deck loop-1
# (sourceEpoch 7) in repeating wrap-seek recovery. The cancelled read at wall 164218 fell between
# native-loop-rescue-queued (163135) and native-loop-rescue-cancelled (166170) of the recovery started
# at 162929; the deck stayed active and seeking on its own url, never retired the source, and never
# completed a recovery within 3000 ms, so no resource-retired event exists for the url.
LIVE_DECK_SEEK_SELF_CANCEL_BLOB = r"""
const seekUrl = 'blob:http://127.0.0.1/self-seek';
result.progressSchema = 1;
result.requestFailures = [Object.freeze({wall: 164218, phase: 'sustained', url: seekUrl,
  method: 'GET', resourceType: 'other', failure: {errorText: 'cancelled'}})];
// The live deck stays active and seeking on its own url through the cancel.
for (let index = 115; index <= 120; index++) {
  result.samples[index].wall = 163000 + (index - 115) * 400;
  const wall = result.samples[index].wall;
  result.samples[index].decks = [{id: 'loop-1', deck: 0, active: true, populated: true, src: seekUrl,
    currentSrc: seekUrl, ready: 4, weight: 1, seeking: true, decoded: 0, nativeError: null, callbacks: index,
    progress: {schema: 1, supported: true, live: true, url: seekUrl, epoch: 7, changes: index,
      sourceChanges: index, lastChangeWall: wall, mediaTime: 0, maxGapMs: 610, currentGapMs: 610,
      lifetimeMaxGapMs: 610}}];
}
// The player's own receipts show an active, incomplete wrap-seek recovery started at 162929 with no
// completed recovery within 3000 ms (the next recovery starts at 171667).
result.samples[117].progressSummary = {schema: 1, supported: true, maxGapMs: 610, suspensionCount: 0,
  retiredCount: 0, retired: [],
  nativeLoopSeek: {receipts: [{type: 'native-loop-seek-recovery', id: 'loop-1', url: seekUrl,
    sourceEpoch: 7, time: 9.7, wall: 162929, strategy: 'pause-seek-play', stalledSimSec: 0.61}]}};
"""

# Run 48377913254 (seeded): the seek cancels the read, then the rescue retires that deck and the successor plays.
# The commit has already fallen out of the progress-summary ring; only the page event list still has it.
RESCUE_RETIRED_BLOB = r"""
const stalledUrl = 'blob:http://127.0.0.1/stalled-rescue';
const successorUrl = 'blob:http://127.0.0.1/stalled-successor';
const attempt = 2.105;
result.progressSchema = 1;
result.requestFailures = [Object.freeze({wall: 4237, phase: 'sustained', url: stalledUrl, method: 'GET',
  resourceType: 'other', failure: {errorText: 'cancelled'}})];
const rescueBase = {id: 'loop-2', url: stalledUrl, sourceEpoch: 1, attemptedAt: attempt, deck: 0};
result.events.push(
  {type: 'native-loop-seek-recovery', id: 'loop-2', url: stalledUrl, sourceEpoch: 1, time: attempt, wall: 3276,
    strategy: 'pause-seek-play'},
  {...rescueBase, type: 'native-loop-rescue-queued', wall: 3482},
  {...rescueBase, type: 'native-loop-rescue-started', wall: 3482},
  {type: 'native-loop-seek-interrupted', id: 'loop-2', url: stalledUrl, sourceEpoch: 1, attemptedAt: attempt,
    wall: 4562, reason: 'retired'},
  {type: 'resource-retired', role: 'deck', id: 'loop-2', url: stalledUrl, wall: 4563, readyState: 0, paused: true},
  {...rescueBase, type: 'native-loop-rescue-committed', wall: 4566, successorUrl, successorEpoch: 1, successorDeck: 1,
    promotionChanges: 2, promotionDecoded: 0.3333333333333333, promotionLastWall: 4562});
const stalled = (decoded, seeking, weight, active) => ({id: 'loop-2', deck: 0, active, populated: true,
  src: stalledUrl, currentSrc: stalledUrl, ready: 4, weight, paused: false, seeking, nativeError: null,
  decoded, callbacks: decoded ? 25 : 26});
result.samples[29].wall = 4092;
result.samples[29].decks = [stalled(0.8333333333333334, true, 1, true)];
result.samples[30].wall = 4248;
result.samples[30].decks = [stalled(0, true, 1, true)];
result.samples[32].wall = 4548;
result.samples[32].decks = [stalled(0, false, 0, true)];
result.samples[34].wall = 4765;
result.samples[34].decks = [{id: 'loop-2', deck: 1, active: true, populated: true, src: successorUrl,
  currentSrc: successorUrl, ready: 4, weight: 1, paused: false, seeking: false, nativeError: null,
  decoded: 0.5333333333333333, callbacks: 17}];
result.samples[40].progressSummary = {schema: 1, supported: true, maxGapMs: 1663,
  nativeLoopSeek: {dropped: 0, receipts: []},
  nativeLoopRescue: {dropped: 6, receipts: [{type: 'native-loop-rescue-cancelled', id: 'loop-4',
    url: 'blob:http://127.0.0.1/later', sourceEpoch: 2, attemptedAt: 70, wall: 173065}]}};
"""

LOADING_STANDBY_BLOB = r'''
// Issue 144: a loading hidden standby (ready < 4 at the cancelled read) reaches
// ready 4 shortly after the cancel, stays continuously owned by the same deck,
// source and native epoch, then promotes and decodes advancing frames as the
// active resident. #143's ready-4-at-the-error rule does not cover it.
const loadingUrl = 'blob:http://127.0.0.1/loading-standby';
result.progressSchema = 1;
result.requestFailures = [Object.freeze({wall: 12100, phase: 'sustained', url: loadingUrl, method: 'GET',
  resourceType: 'other', failure: {errorText: 'cancelled'}})];
for (let index = 84; index <= 95; index++) {
  const wall = index * 140;
  const active = index >= 92;
  const ready = index < 88 ? 0 : 4;
  const weight = active ? 0.3 : 0;
  const decoded = index >= 94 ? (index - 93) / 10 : 0;
  result.samples[index].decks = [{id: 'loop-1', deck: 0, active, populated: true, src: loadingUrl,
    currentSrc: loadingUrl, ready, weight, nativeError: null, decoded, callbacks: index,
    progress: {schema: 1, supported: true, live: true, url: loadingUrl, epoch: 1,
      changes: index + 1, sourceChanges: index + 1, lastChangeWall: wall, mediaTime: decoded,
      foreground: active, running: true,
      foregroundSince: active ? 12880 : null,
      lastForegroundChangeWall: active ? wall : null, currentGapMs: 0, maxGapMs: 140, lifetimeMaxGapMs: 140}}];
}
Object.freeze(result.requestFailures);
'''

# Issue 869: the loading standby above, retired by a yield to a native-loop rescue instead of being promoted.
# The cancel precedes the retirement by more than the clock-skew allowance.
YIELDED_STANDBY_BLOB = LOADING_STANDBY_BLOB + r'''
for (let index = 92; index <= 95; index++) {
  const deck = result.samples[index].decks[0];
  Object.assign(deck, {active: false, weight: 0, decoded: 0});
  Object.assign(deck.progress, {mediaTime: 0, foreground: false, foregroundSince: null, lastForegroundChangeWall: null});
}
result.events = [
  {type: 'preparation-yielded', id: 'loop-1', reason: 'native-loop-rescue', wall: 13399,
    url: 'blob:http://127.0.0.1/resident', sourceEpoch: 1},
  {type: 'resource-retired', id: 'loop-1', role: 'deck', url: loadingUrl, currentSrc: loadingUrl,
    readyState: 0, paused: true, wall: 13400},
];
'''

PRELUDE_TRACE_RECOVERY = TRACE_RECOVERY + r'''
result.progressSchema = 1;
result.prelude = {samples: [{...result.samples[100]}]};
delete result.samples[100].decks;
// The controlled prelude ends before the sustained observation window begins.
for (const row of result.samples) row.wall += 20000;
'''

PRELUDE_SAMPLED_RECOVERY = RECOVERED_BLOB + r'''
result.prelude = {samples: [87, 88].map(index => ({...result.samples[index]}))};
delete result.samples[87].decks; delete result.samples[88].decks;
for (const row of result.samples) row.wall += 20000;
'''

ABORTED_FETCH = r'''
const fetchUrl = 'http://127.0.0.1/library/clip.mp4';
result.events.push({type: 'asset-request-aborted', url: fetchUrl, wall: 12000});
result.requestFailures = [Object.freeze({wall: 12100, phase: 'controls', url: fetchUrl,
  resourceType: 'fetch', failure: {errorText: 'cancelled'}})];
Object.freeze(result.requestFailures);
'''

PARKED_BLOB = r'''
// Timings default to the original held-source cancellation. Other two native
// failures use the same observed ownership/parking/admission sequence below.
const parkedCase = globalThis.parkedCase || {id: 'loop-2', before: 38178, error: 38504,
  first: 38429, parked: 38642, lastPark: 42006, resume: 42157,
  frames: [42163, 42196], visible: 42196, promoted: 43501};
const parkedUrl = 'blob:http://127.0.0.1/parked-' + parkedCase.id;
const oldUrl = 'blob:http://127.0.0.1/outgoing-' + parkedCase.id;
const makeParkRow = (wall, phase, paused, visible, active, count, current) => {
  const points = [{wall: parkedCase.first, mediaTime: 0, changes: 1},
    {wall: parkedCase.frames[0], mediaTime: 1 / 30, changes: 2},
    {wall: parkedCase.frames[1], mediaTime: 2 / 30, changes: 3}].slice(0, count);
  const last = points.at(-1), progress = {schema: 1, supported: true, live: true,
    url: parkedUrl, epoch: 1, changes: count, sourceChanges: count,
    lastChangeWall: last?.wall ?? null, mediaTime: last?.mediaTime ?? null,
    foreground: visible, running: visible, foregroundSince: visible ? parkedCase.visible : null,
    lastForegroundChangeWall: visible ? parkedCase.visible : null,
    maxGapMs: visible ? wall - parkedCase.visible : 0,
    currentGapMs: visible ? wall - parkedCase.visible : 0,
    lifetimeMaxGapMs: visible ? wall - parkedCase.visible : 0, trace: points};
  const outgoing = {id: parkedCase.id, deck: 0, active: !active, populated: true,
    src: oldUrl, currentSrc: oldUrl, paused: false, seeking: false, ready: 4,
    current, duration: 6, decoded: current, callbacks: wall, nativeError: null,
    progress: {schema: 1, supported: true, live: true, url: oldUrl, epoch: 1,
      changes: wall, sourceChanges: wall, lastChangeWall: wall, mediaTime: current,
      foreground: true, running: true, foregroundSince: 1, lastForegroundChangeWall: wall,
      currentGapMs: 0, maxGapMs: 140, lifetimeMaxGapMs: 140}};
  const incoming = {id: parkedCase.id, deck: 1, active, populated: true, src: parkedUrl,
    currentSrc: count ? parkedUrl : '', paused, seeking: false, ready: count ? 4 : 0,
    current: last?.mediaTime ?? 0, decoded: last?.mediaTime ?? null, callbacks: count + 1,
    weight: visible ? active ? 1 : .1 : 0, muted: !visible, nativeError: null, progress};
  const node = {id: parkedCase.id, deck: active ? 1 : 0, phase, busy: !active,
    resting: false, paused: false, nativeError: null, current, decoded: current,
    callbacks: wall, progress: active ? progress : outgoing.progress};
  return {wall, running: true, hidden: false, audioState: 'running', lastFailure: null,
    standbys: active ? 0 : 1, progressSummary: {suspensionCount: 0}, nodes: [node], decks: [outgoing, incoming]};
};
const parkRows = [makeParkRow(parkedCase.before, 'PRIMING', false, false, false, 0, .2)];
for (let wall = parkedCase.parked; wall < parkedCase.lastPark; wall += 140)
  parkRows.push(makeParkRow(wall, 'READY', true, false, false, 1, .4 + (wall - parkedCase.parked) / 1000));
parkRows.push(makeParkRow(parkedCase.lastPark, 'READY', true, false, false, 1, 5.9));
const hiddenResume = parkedCase.resume
  ? makeParkRow(parkedCase.resume, 'READY', false, false, false,
    1 + parkedCase.frames.filter(wall => wall <= parkedCase.resume).length, .01) : null;
if (hiddenResume) parkRows.push(hiddenResume);
parkRows.push(makeParkRow(parkedCase.visible + 50, 'CROSSFADING', false, true, false, 3, .02));
const firstVisibleRow = parkRows.at(-1), resumeRow = hiddenResume || firstVisibleRow;
parkRows.push(makeParkRow(parkedCase.visible + 700, 'CROSSFADING', false, true, false, 3, .2));
parkRows.push(makeParkRow(parkedCase.promoted, 'ACTIVE', false, true, true, 3, .3));
result.progressSchema = 1; result.samples = []; result.prelude = {samples: parkRows};
result.requestFailures = [{wall: parkedCase.error, url: parkedUrl, method: 'GET',
  resourceType: 'other', failure: {errorText: 'cancelled'}}];
'''


TEARDOWN_BLOB = r'''
// Run 43702981423: a standby deck still loading at the final sample is cancelled when browser.close() runs.
const teardownUrl = 'blob:http://127.0.0.1/standby-at-close';
result.samples[result.samples.length - 1].decks = [{id: 'loop-1', deck: 1, active: false, populated: true,
  src: teardownUrl, currentSrc: teardownUrl, ready: 0, nativeError: null, weight: 0}];
result.requestFailures = [Object.freeze({wall: 182800, phase: 'closing', url: teardownUrl, method: 'GET',
  resourceType: 'other', failure: {errorText: 'cancelled'}})];
Object.freeze(result.requestFailures);
'''

PARKED_THEN_RETIRED_BLOB = r'''
// Native run 42457345385 held-source timings: the later ordinary retirement
// must not invalidate a separately proven earlier preparation/admission.
globalThis.parkedCase = {id: 'loop-4', before: 23522, error: 23548, first: 23507,
  parked: 23693, lastPark: 25749, frames: [25928, 25959],
  visible: 25959, promoted: 27349};
''' + PARKED_BLOB + r'''
parkRows[0] = makeParkRow(parkedCase.before, 'READY', true, false, false, 1, .2);
const retiredAt = 118092;
result.events.push({type: 'resource-retired', role: 'deck', id: parkedCase.id,
  url: parkedUrl, wall: retiredAt, readyState: 0, paused: true});
result.consoleErrors.push({wall: 118161, url: parkedUrl,
  message: 'Failed to load resource: The operation couldn’t be completed. (WebKitBlobResource error 1.)'});
parkRows.push({wall: 118200, nodes: [], decks: []});
'''

STANDBY_RETIRED_AFTER_FAILURE = r"""
// Issue 115, hosted run 43803782592: a hidden standby's cancelled read reached the runner 107 ms before the page's
// retirement stamp. Identity (never visible or active) proves the read, not clock order.
const retiredUrl = 'blob:http://127.0.0.1/standby-retired';
const standbyDeck = (extra = {}) => ({id: 'loop-1', deck: 1, active: false, populated: true, src: retiredUrl,
  currentSrc: retiredUrl, ready: 0, weight: 0, nativeError: null,
  progress: {foreground: false, foregroundSince: null}, ...extra});
for (const index of [84, 85, 86]) result.samples[index].decks = [standbyDeck()];
result.samples[87].decks = [{id: 'loop-1', deck: 1, active: false, populated: false, src: '', currentSrc: retiredUrl,
  ready: 0, weight: 0, nativeError: null}];
result.events.push({type: 'resource-retired', role: 'deck', id: 'loop-1', url: retiredUrl, wall: 12107,
  readyState: 0, paused: true});
result.requestFailures = [{wall: 12000, phase: 'sustained', url: retiredUrl, failure: {errorText: 'cancelled'}}];
"""

# The standby is still observed hidden until the late retirement, so only the window can refuse it.
LATE_RETIREMENT = "for (let index = 87; index < 93; index++) result.samples[index].decks = [standbyDeck()];"


# TVLC #85: the seek cohort pins its targets to fixed slots, so no deck can
# retire and no successor can be born; the fixture's resident change at
# sample 500 is removed, leaving four fixed residents for the whole run.
FIXED_RESIDENTS = r'''
for (const row of result.samples) for (const node of row.nodes) {
  node.sha = 'first-' + (Number(node.id.slice(5)) - 1);
  node.deck = 0; node.birth = 0;
}
'''


def classify(mutation: str = '', fixed: bool = False) -> dict:
    options = ', {fixedCohort: true}' if fixed else ''
    program = FIXTURE + mutation + f'\nprocess.stdout.write(JSON.stringify(analyse(result{options})));'
    completed = retry.run(['node', '-e', program, str(VERIFIER)], check=True,
                               capture_output=True, text=True, timeout=15)
    return json.loads(completed.stdout)


def classify_capability(observations: list[dict]) -> dict:
    program = (
        "const {classifyPlaybackCapability} = require(process.argv[1]);"
        f"process.stdout.write(JSON.stringify(classifyPlaybackCapability({json.dumps(observations)})));"
    )
    completed = retry.run(['node', '-e', program, str(VERIFIER)], check=True,
                          capture_output=True, text=True, timeout=15)
    return json.loads(completed.stdout)


class PlaybackCapabilityTests(unittest.TestCase):
    def test_advancing_standalone_video_makes_later_stalls_gating(self):
        verdict = classify_capability([
            {'current': 0, 'callbacks': 0, 'canPlayType': 'probably'},
            {'current': .25, 'callbacks': 2, 'canPlayType': 'probably'},
        ])
        self.assertEqual(verdict['status'], 'available')

    def test_unsupported_codec_is_unavailable(self):
        verdict = classify_capability([
            {'current': 0, 'callbacks': 0, 'canPlayType': '', 'error': {'code': 4}},
        ])
        self.assertEqual(verdict, {
            'status': 'unavailable',
            'reason': 'WebKit reports the staged MP4 codec as unsupported',
        })

    def test_ten_seconds_without_a_decoded_frame_is_unavailable(self):
        observations = [
            {'current': 0, 'callbacks': 0, 'canPlayType': 'probably'} for _ in range(41)
        ]
        self.assertEqual(classify_capability(observations)['status'], 'unavailable')

    def test_short_slow_start_is_not_mislabeled_unavailable(self):
        observations = [
            {'current': 0, 'callbacks': 0, 'canPlayType': 'probably'} for _ in range(10)
        ]
        self.assertEqual(classify_capability(observations)['status'], 'error')


PROBE_HARNESS = r"""
const fs = require('node:fs'), os = require('node:os'), path = require('node:path');
const verifier = require(process.argv[1]);
const [mode] = process.argv.slice(2);
const site = fs.mkdtempSync(path.join(os.tmpdir(), 'probe-site-'));
fs.mkdirSync(path.join(site, 'library', 'clips'), {recursive: true});
const mp4 = mode === 'malformed' ? Buffer.from('<html>not media</html>') : Buffer.concat([
  Buffer.from([0, 0, 0, 24]), Buffer.from('ftypisom'), Buffer.alloc(12)]);
fs.writeFileSync(path.join(site, 'library', 'clips', 'a.mp4'), mp4);
fs.writeFileSync(path.join(site, 'library', 'manifest.json'),
  JSON.stringify({clips: [{file: 'clips/a.mp4', bytes: mode === 'short' ? mp4.length + 1 : mp4.length}]}));
const log = {launched: false, routes: [], gotos: [], evaluations: 0};
const page = {
  route: async (url, handler) => log.routes.push(url),
  goto: async url => { log.gotos.push(url); },
  evaluate: async (fn, arg) => {
    log.evaluations++;
    if (arg === undefined) return {current: .25 * log.evaluations, callbacks: 3, ready: 4, network: 1, paused: false,
      canPlayType: 'probably', playError: null, error: null};
  },
};
const context = {addInitScript: async () => {}, newPage: async () => page};
const webkit = {name: () => 'webkit', launch: async () => {
  log.launched = true;
  return {newContext: async () => context, close: async () => {}};
}};
const server = verifier.staticServer(path.resolve(site));
server.listen(0, '127.0.0.1', async () => {
  const base = `http://127.0.0.1:${server.address().port}/`;
  let outcome;
  try { outcome = {result: (await verifier.playbackCapability(webkit, {}, base)).status}; }
  catch (error) { outcome = {error: String(error.message)}; }
  server.closeAllConnections(); server.close();
  process.stdout.write(JSON.stringify({outcome, log, base, probe: verifier.PROBE_PATH}));
});
"""


def run_probe(mode: str) -> dict:
    completed = retry.run(['node', '-e', PROBE_HARNESS, str(VERIFIER), mode], check=True,
                          capture_output=True, text=True, timeout=30)
    return json.loads(completed.stdout)


# A page whose controls are hidden. `lost` real moves never arrive; a `deaf` page receives real moves and
# ignores them, as a broken wake would. It still answers a synthetic event, which click() must not send.
CLICK_HARNESS = r'''
const {click} = require(process.argv[1]);
async function run({idle = true, lost = 0, deaf = false}) {
  const proof = {moves: 0, clicks: [], synthetic: 0, error: null}, listeners = [];
  globalThis.document = {
    addEventListener: (type, listener) => { if (type === 'pointermove') listeners.push(listener); },
    querySelector: () => ({classList: {contains: name => name === 'idle' && idle}}),
    documentElement: {dispatchEvent: () => { proof.synthetic++; idle = false; }},
  };
  const page = {
    evaluate: async body => body(),
    waitForFunction: async body => {
      if (!body()) throw Object.assign(new Error('timed out'), {name: 'TimeoutError'});
    },
    mouse: {move: async () => {
      if (++proof.moves <= lost) return;
      if (!deaf) idle = false;
      for (const listener of listeners) listener({isTrusted: true});
    }},
    locator: selector => ({click: async () => { proof.clicks.push({selector, idle}); }}),
  };
  const beforeClick = () => { proof.notedAfterMoves = proof.moves; proof.clicksWhenNoted = proof.clicks.length; };
  try { await click(page, '#speaker', {wakeTimeout: 1000, beforeClick}); } catch (error) { proof.error = error.message; }
  console.log(JSON.stringify(proof));
}
'''


def run_node(program: str) -> dict:
    completed = retry.run(['node', '-e', program, str(VERIFIER)], check=True,
                          capture_output=True, text=True, timeout=15)
    return json.loads(completed.stdout)


class PlaybackProbeOrchestrationTests(unittest.TestCase):
    def test_probe_plays_the_media_in_a_bare_page_not_the_studio_shell(self):
        run = run_probe('valid')
        self.assertEqual(run['outcome'], {'result': 'available'})
        probe_url = run['base'] + run['probe']
        self.assertEqual(run['log']['gotos'], [probe_url])
        self.assertEqual(run['log']['routes'], [probe_url])

    def test_malformed_media_is_an_error_before_any_browser_starts(self):
        run = run_probe('malformed')
        self.assertIn('ISO media header', run['outcome']['error'])
        self.assertFalse(run['log']['launched'])

    def test_media_that_differs_from_the_manifest_is_an_error(self):
        run = run_probe('short')
        self.assertIn('manifest records', run['outcome']['error'])
        self.assertFalse(run['log']['launched'])

    def test_media_problems_name_status_and_type(self):
        header = "Buffer.concat([Buffer.from([0,0,0,24]), Buffer.from('ftypisom'), Buffer.alloc(8)])"
        verdicts = run_node(
            "const {stagedMediaProblem: p} = require(process.argv[1]); const ok = " + header + ";"
            "process.stdout.write(JSON.stringify([p({status: 404, contentType: 'video/mp4', bytes: ok}),"
            "p({status: 200, contentType: 'text/html', bytes: ok}),"
            "p({status: 200, contentType: 'video/mp4', bytes: ok, expectedBytes: ok.length}), null]));")
        self.assertIn('HTTP 404', verdicts[0])
        self.assertIn('text/html', verdicts[1])
        self.assertIsNone(verdicts[2])

    def test_available_runs_the_checks_unavailable_stops_red_and_error_fails(self):
        gates = run_node(
            "const {capabilityGate: gate} = require(process.argv[1]); let failure = null;"
            "try { gate({status: 'error', reason: 'inconclusive'}); } catch (error) { failure = error.message; }"
            "process.stdout.write(JSON.stringify({available: gate({status: 'available'}),"
            "unavailable: gate({status: 'unavailable'}), failure}));")
        self.assertEqual(gates['available'], {'proceed': True})
        self.assertEqual(gates['unavailable'], {'proceed': False, 'outcome': 'UNAVAILABLE', 'pass': False})
        self.assertIn('inconclusive', gates['failure'])

    def test_main_runs_the_sustained_phases_only_after_the_gate_says_proceed(self):
        source = VERIFIER.read_text(encoding='utf-8')
        main = source[source.index('async function main()'):]
        gate = main.index('capabilityGate(receipt.playbackCapability)')
        self.assertIn('if (!gate.proceed)', main[gate:gate + 80])
        stop = main[gate:main.index("receipt.seeded = await sustained(")]
        self.assertIn('audioProof(', stop)
        self.assertIn('applyUnavailableInfrastructure(', stop)
        self.assertNotIn('pass: true', stop)
        self.assertLess(gate, main.index("receipt.seeded = await sustained("))
        self.assertLess(main.index("receipt.seeded = await sustained("), main.index('receipt.controls'))

    def test_a_rerun_clears_the_evidence_of_the_run_before(self):
        left = run_node(
            "const fs = require('node:fs'), os = require('node:os'), path = require('node:path');"
            "const {clearPriorEvidence} = require(process.argv[1]);"
            "const out = fs.mkdtempSync(path.join(os.tmpdir(), 'evidence-'));"
            "for (const name of ['receipt.json', 'playback-capability.json', 'seeded.json', 'fresh.json', 'controls.json',"
            " 'audio.json', 'held-sources.json', 'held-source-origin.json', 'seek-cohort-candidate.json', 'notes.txt']) "
            "fs.writeFileSync(path.join(out, name), '{}');"
            "clearPriorEvidence(out); process.stdout.write(JSON.stringify(fs.readdirSync(out)));")
        self.assertEqual(left, ['notes.txt'])

    def test_hosted_runner_summary_describes_stalls_and_timeouts(self):
        document = (VERIFIER.parents[3] / 'docs' / 'authoring' / 'WEBKIT_VERIFICATION.md').read_text(
            encoding='utf-8')
        summary = document[document.index('## Hosted-runner playback availability'):
                           document.index('The verifier now performs')]
        self.assertRegex(summary, r'failed with WebKit playback stalls\s+and readiness timeouts')
        self.assertNotIn('without producing decoded video progress', summary)


def classify_resources(mutation: str) -> dict:
    program = FIXTURE + mutation + r'''
const resourceErrors = require(process.argv[1]).classifyResourceErrors(result);
process.stdout.write(JSON.stringify({pass: resourceErrors.unexpected.length === 0, resourceErrors}));
'''
    completed = retry.run(['node', '-e', program, str(VERIFIER)], check=True,
                               capture_output=True, text=True, timeout=15)
    return json.loads(completed.stdout)


class WebKitVerifierTests(unittest.TestCase):
    def test_proof_history_preserves_early_retirement_past_the_studio_ring(self):
        summary = classify(RETIRED_BLOB + r'''
const {Session} = require(require('node:path').join(require('node:path').dirname(process.argv[1]), 'browser.live.js'));
const proof = Object.assign(Object.create(Session.prototype),
  {events: [], droppedEvents: 0, clock: {simTime: 0}, proof: true});
const studio = Object.assign(Object.create(Session.prototype),
  {events: [], droppedEvents: 0, clock: {simTime: 0}, proof: null});
for (const session of [proof, studio]) {
  session.record('resource-retired', 'loop-1', result.events[0]);
  for (let index = 0; index < 256; index++) session.record('resident');
}
require('node:assert/strict').equal(studio.events.length, 256);
require('node:assert/strict').equal(studio.droppedEvents, 1);
result.events = proof.events;
result.droppedRuntimeEvents = proof.droppedEvents;
''')
        self.assertTrue(summary['pass'])
        self.assertEqual(summary['progressCoverage']['droppedRuntimeEvents'], 0)
        self.assertEqual(len(summary['resourceErrors']['expectedRetirements']), 2)

    def test_proof_history_overflow_keeps_an_otherwise_green_receipt_inconclusive(self):
        summary = classify(r'''
const {Session} = require(require('node:path').join(require('node:path').dirname(process.argv[1]), 'browser.live.js'));
const proof = Object.assign(Object.create(Session.prototype),
  {events: [], droppedEvents: 0, clock: {simTime: 0}, proof: true});
for (let index = 0; index < 4100; index++) proof.record('resident');
require('node:assert/strict').equal(proof.events.length, 4096);
result.events = proof.events;
result.droppedRuntimeEvents = proof.droppedEvents;
''')
        self.assertEqual(summary['verdict'], 'INCONCLUSIVE')
        self.assertEqual(summary['progressCoverage']['droppedRuntimeEvents'], 4)
        self.assertFalse(summary['checks']['observationCoverage'])
        self.assertTrue(summary['checks']['noErrors'])

    def test_seek_cohort_retry_is_limited_to_the_recorded_setup_flake(self):
        result = run_node(r'''
const {seekCohortRetrySignature: classify} = require(process.argv[1]);
const lost = {overlap: {invalid: false}, incomingObservations: {invalid: false}};
const make = (failed, native = [{index: 0, supported: false}], overlapDetail = lost) => ({controlledCohort: {pass: false,
  checks: {completed: true, noFailure: true, sourceCoverage: false},
  sourceCoverage: {pass: false, interventions: {pass: true},
  failedSamples: {nativeProgress: native, siblingIncomingOverlap: overlapDetail}, checks: Object.fromEntries([
    'initialSet', 'targetSet', 'targetIsolation', 'siblingSet', 'siblingIsolation',
    'siblingIncomingOverlap', 'preludeResources', 'preludeNativeProgress',
    'allSourcesDecodedAndWrapped', 'finalSourcesSustained', 'heldComposition', 'strategiesMatch'
  ].map(key => [key, !failed.includes(key)]))}}});
const cases = {
  overlap: classify(make(['siblingIncomingOverlap'])),
  recordedCombination: classify(make(['siblingIncomingOverlap', 'preludeNativeProgress', 'strategiesMatch'])),
  sustainedRegression: classify(make(['finalSourcesSustained'])),
  stallGap: classify(make(['preludeNativeProgress'], [{index: 0, maxGapMs: 2500}])),
  stallSuspended: classify(make(['preludeNativeProgress'], [{index: 0, suspensionCount: 1}])),
  stallHidden: classify(make(['preludeNativeProgress'], [{index: 0, hidden: true}])),
  stallAudio: classify(make(['preludeNativeProgress'], [{index: 0, audioState: 'suspended'}])),
  stallMixed: classify(make(['preludeNativeProgress'], [{index: 0, supported: false}, {index: 1, maxGapMs: 2000}])),
  noDetail: classify(make(['preludeNativeProgress'], [])),
  invalidOverlapRow: classify(make(['siblingIncomingOverlap'], undefined, {overlap: {invalid: false}, incomingObservations: {invalid: true}})),
  invalidRecorderRow: classify(make(['siblingIncomingOverlap'], undefined, {overlap: {invalid: true}, incomingObservations: {invalid: false}})),
  noOverlapDetail: classify(make(['siblingIncomingOverlap'], undefined, null)),
  missingSummary: classify(make(['preludeNativeProgress'], [{index: 0, running: true, hidden: false, audioState: 'running'}])),
  interventionRegression: (() => { const value = make(['strategiesMatch']);
    value.controlledCohort.sourceCoverage.interventions.pass = false; return classify(value); })(),
  ordinaryRegression: (() => { const value = make(['siblingIncomingOverlap']);
    value.controlledCohort.checks.noFailure = false; return classify(value); })(),
};
process.stdout.write(JSON.stringify(cases));
''')
        self.assertEqual(result['overlap']['failedCoverage'], ['siblingIncomingOverlap'])
        self.assertEqual(result['recordedCombination']['failedCoverage'],
                         ['siblingIncomingOverlap', 'preludeNativeProgress', 'strategiesMatch'])
        self.assertIsNone(result['sustainedRegression'])
        for key in ('stallGap', 'stallSuspended', 'stallHidden', 'stallAudio', 'stallMixed', 'noDetail',
                    'invalidOverlapRow', 'invalidRecorderRow', 'noOverlapDetail'):
            self.assertIsNone(result[key], key)
        self.assertEqual(result['missingSummary']['failedCoverage'], ['preludeNativeProgress'])
        self.assertIsNone(result['interventionRegression'])
        self.assertIsNone(result['ordinaryRegression'])

    def test_run_48023943400_prelude_gap_stays_terminal(self):
        # macOS WebKit run 48023943400, commit 066ad6c. The candidate failed
        # only preludeNativeProgress. Prelude samples 101-105 were running,
        # visible, with audio running, and recorded maxGapMs 3929.
        result = run_node(r'''
const {seekCohortRetrySignature: classify} = require(process.argv[1]);
const gap = (index, wall) => ({index, wall, running: true, hidden: false, audioState: 'running',
  schema: 1, supported: true, maxGapMs: 3929, suspensionCount: 0});
const checks = Object.fromEntries([
  'initialSet', 'targetSet', 'targetIsolation', 'siblingSet', 'siblingIsolation',
  'siblingIncomingOverlap', 'preludeResources', 'preludeNativeProgress',
  'allSourcesDecodedAndWrapped', 'finalSourcesSustained', 'heldComposition', 'strategiesMatch'
].map(key => [key, key !== 'preludeNativeProgress']));
const receipt = {controlledCohort: {pass: false,
  checks: {completed: true, noFailure: true, fullDuration: true, enoughSamples: true,
    observationCoverage: true, jointProgress: true, decodedProgress: true, restingProgress: true,
    decodeBudget: true, validMedia: true, noUnexpectedPause: true, nativeWraps: true,
    noErrors: true, sourceCoverage: false},
  sourceCoverage: {pass: false, interventions: {pass: true}, checks,
    failedSamples: {nativeProgress: [
      gap(101, 43114), gap(102, 43245), gap(103, 43432), gap(104, 43631), gap(105, 43990)]}}}};
process.stdout.write(JSON.stringify({signature: classify(receipt)}));
''')
        self.assertIsNone(result['signature'])

    def test_seek_cohort_retry_refuses_a_finalize_failure(self):
        result = run_node(r'''
const {seekCohortRetrySignature: classify} = require(process.argv[1]);
const value = {finalizeFailure: 'Error: finalize crashed', controlledCohort: {pass: false,
  checks: {completed: true, noFailure: true, sourceCoverage: false},
  sourceCoverage: {pass: false, interventions: {pass: true}, checks: {strategiesMatch: false, heldComposition: true}}}};
process.stdout.write(JSON.stringify({signature: classify(value)}));
''')
        self.assertIsNone(result['signature'])

    def test_seek_cohort_retry_wiring_is_bounded_and_keeps_the_first_attempt(self):
        result = run_node(r'''
const {runSeekCohortArm} = require(process.argv[1]);
const flake = id => ({id, controlledCohort: {pass: false, checks: {sourceCoverage: false},
  sourceCoverage: {pass: false, interventions: {pass: true}, checks: {siblingIncomingOverlap: false},
    failedSamples: {siblingIncomingOverlap: {overlap: {invalid: false}, incomingObservations: {invalid: false}}}}}});
const regression = id => ({id, controlledCohort: {pass: false, checks: {sourceCoverage: false},
  sourceCoverage: {pass: false, interventions: {pass: true}, checks: {finalSourcesSustained: false}}}});
const green = id => ({id, controlledCohort: {pass: true, checks: {}}});
(async () => {
  const run = async (arm, outcomes) => { const calls = [];
    const record = await runSeekCohortArm(arm, {}, name => { calls.push(name); return Promise.resolve(outcomes.shift()); });
    return {calls, id: record.result.id, attempts: record.attempts.map(a => [a.path, a.result.id]), retry: record.retry}; };
  process.stdout.write(JSON.stringify({
    recovered: await run('candidate', [flake('first'), green('second')]),
    alwaysFlaky: await run('candidate', [flake('first'), flake('second'), green('third')]),
    regression: await run('candidate', [regression('first'), green('second')]),
    control: await run('control', [flake('first'), green('second')]),
  }));
})();
''')
        self.assertEqual(result['recovered']['calls'], ['seek-cohort-candidate', 'seek-cohort-candidate-retry'])
        self.assertEqual(result['recovered']['id'], 'second')
        self.assertEqual(result['recovered']['attempts'], [['seek-cohort-candidate.json', 'first'],
                                                           ['seek-cohort-candidate-retry.json', 'second']])
        self.assertEqual(len(result['alwaysFlaky']['calls']), 2)
        self.assertEqual(result['alwaysFlaky']['id'], 'second')
        self.assertEqual(result['regression']['calls'], ['seek-cohort-candidate'])
        self.assertEqual(result['regression']['id'], 'first')
        self.assertFalse(result['regression']['retry']['used'])
        self.assertEqual(result['control']['calls'], ['seek-cohort-control'])

    def test_studio_proofs_target_watch_and_preserve_seeded_controls(self):
        program = r'''
const {studioPageUrl} = require(process.argv[1]);
const urls = [
  studioPageUrl('http://127.0.0.1:8456/', '?seed=7&mix=s0.1.2.3&evolve=0&proof=1'),
  studioPageUrl('https://example.invalid/subpath/', '?proof=1'),
  studioPageUrl('https://example.invalid/subpath/index.html'),
];
process.stdout.write(JSON.stringify(urls));
'''
        completed = retry.run(['node', '-e', program, str(VERIFIER)], check=True,
                                   capture_output=True, text=True, timeout=15)
        self.assertEqual(json.loads(completed.stdout), [
            'http://127.0.0.1:8456/watch.html?seed=7&mix=s0.1.2.3&evolve=0&proof=1',
            'https://example.invalid/subpath/watch.html?proof=1',
            'https://example.invalid/subpath/watch.html',
        ])

    def assert_refused(self, mutation: str, check: str) -> dict:
        summary = classify(mutation)
        self.assertFalse(summary['pass'], summary)
        self.assertFalse(summary['checks'][check], summary)
        return summary

    def test_healthy_progression_with_native_wraps_and_successors_passes(self):
        summary = classify()
        self.assertTrue(summary['pass'], summary)
        self.assertGreater(summary['wraps'], 0)
        self.assertEqual(set(summary['changedSlots']), {'loop-1', 'loop-2', 'loop-3', 'loop-4'})
        self.assertEqual(summary['births'], 8)

    def test_fixed_cohort_is_exempt_from_natural_succession_by_design(self):
        # The recorded seek-cohort-candidate shape at main 049b6c9c: four
        # fixed residents, no slot ever changes resident. Succession stays
        # reported false, but the verdict passes: the cohort is fixed by
        # design, so succession is not applicable to it.
        summary = classify(FIXED_RESIDENTS, fixed=True)
        self.assertTrue(summary['pass'], summary)
        self.assertEqual(summary['verdict'], 'PASS')
        self.assertEqual(summary['births'], 4)
        self.assertEqual(summary['changedSlots'], [])
        self.assertFalse(summary['checks']['succession'], summary)
        self.assertEqual(summary['notApplicable'], {
            'succession': 'Fixed controlled cohort; natural succession is required by the original phases.'})

    def test_natural_succession_still_required_for_ordinary_cohorts(self):
        # The same fixed residents without the exemption: the strict check
        # still fails, so the exemption is scoped to fixed cohorts and does
        # not weaken the original phases.
        summary = classify(FIXED_RESIDENTS)
        self.assertFalse(summary['pass'], summary)
        self.assertEqual(summary['verdict'], 'FAIL')
        self.assertFalse(summary['checks']['succession'], summary)
        self.assertEqual(summary['notApplicable'], {})

    def test_proven_prior_blob_retirement_is_reported_without_discarding_raw_errors(self):
        summary = classify(RETIRED_BLOB)
        self.assertTrue(summary['pass'], summary)
        self.assertEqual(len(summary['resourceErrors']['expectedRetirements']), 2)
        self.assertEqual(summary['resourceErrors']['unexpected'], [])
        self.assertEqual(summary['resourceErrors']['expectedRetirements'][0]['lagMs'], 100)

    def test_delayed_retirement_message_is_allowed_without_source_readmission(self):
        summary = classify(RETIRED_BLOB + '''
result.events[0].wall = 3100;
result.samples[100].decks = [{active: false, populated: false, src: '', currentSrc: retiredUrl}];
''')
        self.assertTrue(summary['pass'], summary)
        self.assertEqual(summary['resourceErrors']['expectedRetirements'][0]['lagMs'], 9000)

    def test_hidden_standby_retired_after_its_failure_is_clock_skew_not_a_fault(self):
        errors = classify_resources(STANDBY_RETIRED_AFTER_FAILURE)['resourceErrors']
        self.assertEqual(errors['unexpected'], [])
        self.assertEqual(len(errors['expectedRetirements']), 1)
        self.assertEqual(errors['expectedRetirements'][0]['lagMs'], -107)
        # Bounded by the sampler's measured skew, inclusive.
        summary = classify_resources(STANDBY_RETIRED_AFTER_FAILURE + LATE_RETIREMENT + 'result.events[0].wall = 13000;')
        self.assertEqual(summary['resourceErrors']['unexpected'], [])

    def test_retirement_after_the_failure_needs_each_hidden_standby_term(self):
        for label, mutation in (
            ('window exceeded', LATE_RETIREMENT + 'result.events[0].wall = 13001;'),
            ('metadata role', "result.events[0].role = 'metadata';"),
            ('active deck', 'result.samples[85].decks[0].active = true;'),
            ('active flag absent', 'delete result.samples[85].decks[0].active;'),
            ('visible weight', 'result.samples[85].decks[0].weight = 0.1;'),
            ('weight absent', 'delete result.samples[85].decks[0].weight;'),
            ('foreground flag', 'result.samples[85].decks[0].progress.foreground = true;'),
            ('foreground flag absent', 'delete result.samples[85].decks[0].progress.foreground;'),
            ('foreground start', 'result.samples[85].decks[0].progress.foregroundSince = 11000;'),
            ('foreground start absent', 'delete result.samples[85].decks[0].progress.foregroundSince;'),
            ('progress absent', 'delete result.samples[85].decks[0].progress;'),
            ('other deck id', "result.samples[85].decks[0].id = 'loop-2';"),
            ('never observed', 'for (const index of [84, 85, 86]) delete result.samples[index].decks;'),
            ('never populated', 'for (const index of [84, 85, 86]) result.samples[index].decks[0].populated = false;'),
            ('observed only by stale native source',
             'for (const index of [84, 85, 86]) result.samples[index].decks[0].src = "";'),
            ('visible only after the failure',
             'result.samples[86].decks[0].active = true; result.samples[86].decks[0].weight = 1;'),
            ('active deck known only by its native currentSrc',
             "result.samples[85].decks.push({id: 'loop-1', deck: 0, active: true, populated: true, src: 'blob:other',"
             " currentSrc: retiredUrl, weight: 1, progress: {foreground: true, foregroundSince: 9000}});"),
            ('re-admitted after retirement', 'result.samples[88].decks = [standbyDeck()];'),
        ):
            with self.subTest(label):
                summary = classify_resources(STANDBY_RETIRED_AFTER_FAILURE + mutation)
                self.assertEqual(len(summary['resourceErrors']['unexpected']), 1, summary)
                self.assertEqual(summary['resourceErrors']['expectedRetirements'], [])

    def test_active_deck_cancelled_then_retired_later_stays_unexpected(self):
        active = "{id: 'loop-1', deck: 1, active: true, populated: true, src: retiredUrl, currentSrc: retiredUrl," \
            " ready: 4, weight: 1, nativeError: null, progress: {foreground: true, foregroundSince: 9000}}"
        for retired_at in (12001, 12100, 12107):
            with self.subTest(retired_at=retired_at):
                summary = classify_resources(STANDBY_RETIRED_AFTER_FAILURE
                    + f'for (const index of [84, 85, 86]) result.samples[index].decks = [{active}];'
                    + f'result.events[0].wall = {retired_at};')
                self.assertEqual(len(summary['resourceErrors']['unexpected']), 1, summary)

    def test_source_readmission_after_error_invalidates_retirement_proof(self):
        for deck in (
            "{active: false, populated: true, src: retiredUrl, currentSrc: ''}",
            "{active: true, populated: true, src: 'blob:new', currentSrc: retiredUrl}",
            "{active: true, populated: true, src: retiredUrl, currentSrc: retiredUrl}",
        ):
            with self.subTest(deck=deck):
                self.assert_refused(RETIRED_BLOB + 'result.samples[100].decks = [' + deck + '];', 'noErrors')

    def test_browser_cancellation_dialect_still_requires_the_same_positive_evidence(self):
        for fixture, category in (
            (RETIRED_BLOB, 'expectedRetirements'),
            (RECOVERED_BLOB, 'recoveredReads'),
            (ABORTED_FETCH, 'expectedAborts'),
        ):
            with self.subTest(category=category):
                summary = classify(fixture + '''
result.requestFailures = [{...result.requestFailures[0], failure: {errorText: 'net::ERR_ABORTED'}}];
''')
                self.assertTrue(summary['pass'], summary)
                self.assertTrue(summary['resourceErrors'][category])
        self.assert_refused('''
result.requestFailures = [{wall: 12100, url: 'blob:unexplained', failure: {errorText: 'net::ERR_ABORTED'}}];
''', 'noErrors')

    def test_verified_delayed_retirement_does_not_hide_a_native_hold_or_error(self):
        self.assert_refused(RETIRED_BLOB + '''
result.events[0].wall = 3100;
result.samples.slice(800, 840).forEach(row => {row.nodes[0].decoded = .5;});
''', 'decodedProgress')
        self.assert_refused(RETIRED_BLOB + '''
result.events[0].wall = 3100;
result.samples[900].nodes[0].nativeError = {code: 3, message: 'Decode failed'};
''', 'validMedia')

    def test_unknown_or_active_resource_failures_are_not_retirement_cancellations(self):
        for mutation in (
            "result.events[0].url = 'blob:http://127.0.0.1/different';",
            'result.events[0].wall = 12200;',
            'result.events[0].wall = null;',
            'result.events[0].paused = false;',
            'result.events[0].readyState = 4;',
            "result.events[0].type = 'resident';",
            "result.events[0].role = 'unknown';",
            "result.requestFailures[0].failure.errorText = 'network failed';",
            "result.requestFailures[0].url = 'http://127.0.0.1/library/clip.mp4';",
            "result.requestFailures[0].wall = null;",
            "result.samples[86].decks = [{active: true, populated: true, src: retiredUrl, currentSrc: retiredUrl}];",
        ):
            with self.subTest(mutation=mutation):
                self.assert_refused(RETIRED_BLOB + mutation, 'noErrors')

    def test_retirement_does_not_hide_other_console_errors(self):
        self.assert_refused(RETIRED_BLOB + r'''
result.consoleErrors = [{wall: 12100, url: retiredUrl, message: 'A real script error'}];
''', 'noErrors')

    def test_cancelled_blob_read_requires_proven_frame_recovery(self):
        summary = classify(RECOVERED_BLOB)
        self.assertTrue(summary['pass'], summary)
        self.assertEqual(summary['resourceErrors']['unexpected'], [])
        recovered = summary['resourceErrors']['recoveredReads']
        self.assertEqual(len(recovered), 1)
        self.assertEqual(recovered[0]['url'], 'blob:http://127.0.0.1/recovered')
        self.assertEqual([frame['decoded'] for frame in recovered[0]['frames']], [.6, .7])
        self.assertEqual([frame['callbacks'] for frame in recovered[0]['frames']], [101, 102])

    def test_cancelled_read_at_sound_unlock_is_cleared_by_the_same_source_playing_on(self):
        summary = classify_resources(UNLOCK_CANCELLED_BLOB)
        errors = summary['resourceErrors']
        self.assertEqual(errors['unexpected'], [], summary)
        self.assertEqual(len(errors['recoveredReads']), 1)
        self.assertEqual(errors['recoveredReads'][0]['url'], 'blob:http://127.0.0.1/unlock')
        self.assertGreater(errors['recoveredReads'][0]['frames'][0]['wall'], 13100)

    def test_cancelled_read_at_the_controls_speaker_gesture_is_cleared_like_sound_unlock(self):
        # The controls probe records the same #speaker click, then other controls. The cancel is cleared only when the
        # latest noted gesture at or before it is that speaker click, and the cancel falls inside the gesture's own window.
        noted = (
            "result.requestFailures = [{...result.requestFailures[0], phase: 'controls'}];"
            "result.controlGestures = [{selector: '#shuffle', wall: 5000}, {selector: '#speaker', wall: 12050}];"
        )
        errors = classify_resources(UNLOCK_CANCELLED_BLOB + noted)['resourceErrors']
        self.assertEqual(errors['unexpected'], [], errors)
        self.assertEqual(len(errors['recoveredReads']), 1)
        self.assertEqual(errors['recoveredReads'][0]['url'], 'blob:http://127.0.0.1/unlock')

    def test_controls_phase_cancel_without_the_speaker_gesture_stays_unexpected(self):
        phase = "result.requestFailures = [{...result.requestFailures[0], phase: 'controls'}];"
        for mutation in (
            phase,
            phase + "result.controlGestures = [{selector: '#shuffle', wall: 12050}];",
            phase + "result.controlGestures = [{selector: '#speaker', wall: 12050}, {selector: '#shuffle', wall: 12080}];",
            phase + "result.controlGestures = [{selector: '#speaker', wall: 11099}];",
            phase + "result.controlGestures = [{selector: '#speaker', wall: 12150}];",
            phase + "result.controlGestures = [{selector: '#speaker'}];",
            phase + "result.controlGestures = [{selector: '#speaker', wall: null}];",
        ):
            with self.subTest(mutation=mutation):
                errors = classify_resources(UNLOCK_CANCELLED_BLOB + mutation)['resourceErrors']
                self.assertEqual(errors['recoveredReads'], [], errors)
                self.assertEqual(len(errors['unexpected']), 1, errors)

    def test_controls_speaker_cancel_still_needs_the_same_source_to_play_cleanly(self):
        controls = UNLOCK_CANCELLED_BLOB + (
            "result.requestFailures = [{...result.requestFailures[0], phase: 'controls'}];"
            "result.controlGestures = [{selector: '#speaker', wall: 12050}];"
        )
        for mutation in (
            # never plays
            'for (let index = 100; index <= 101; index++) { result.samples[index].decks[0].decoded = 2; result.samples[index].decks[0].callbacks = 57; }',
            # retired before it played on
            "result.events.push({type: 'resource-retired', role: 'deck', id: 'loop-1', url: unlockUrl, wall: 13500, readyState: 0, paused: true});",
            # not a cancel
            "result.requestFailures = [{...result.requestFailures[0], failure: {errorText: 'network failed'}}];",
        ):
            with self.subTest(mutation=mutation):
                errors = classify_resources(controls + mutation)['resourceErrors']
                self.assertEqual(errors['recoveredReads'], [], errors)
                self.assertEqual(len(errors['unexpected']), 1, errors)

    def test_tap_keeps_other_panels_unless_their_own_rescue_replaced_the_element(self):
        program = r'''
const {otherPanelsKept} = require(process.argv[1]);
const swapped = {id: 'loop-2', item: 'clip-b', same: false}, kept = {id: 'loop-3', item: 'clip-c', same: true};
const receipt = {type: 'native-loop-rescue-committed', id: 'loop-2', item: 'clip-b', wall: 8704};
const verdict = (receipts, panels = [swapped, kept]) => otherPanelsKept(panels, receipts, 5300);
process.stdout.write(JSON.stringify({
  untouched: verdict([], [kept]), rescued: verdict([receipt]), unexplained: verdict([]),
  queuedOnly: verdict([{...receipt, type: 'native-loop-rescue-queued'}]),
  otherPanel: verdict([{...receipt, id: 'loop-4'}]), otherClip: verdict([{...receipt, item: 'clip-z'}]),
  beforeTheTap: verdict([{...receipt, wall: 5299}]),
  unnamed: verdict([{...receipt, item: undefined}], [{...swapped, item: undefined}]),
}));
'''
        self.assertEqual(run_node(program), {
            'untouched': True, 'rescued': True, 'unexplained': False, 'queuedOnly': False,
            'otherPanel': False, 'otherClip': False, 'beforeTheTap': False, 'unnamed': False})

    def test_controls_probe_notes_each_gesture_before_the_click(self):
        source = VERIFIER.read_text(encoding='utf-8')
        controls = source[source.index('async function controls('):source.index('async function main(')]
        self.assertNotIn('await click(page,', controls)
        self.assertNotIn('.click()', controls)
        self.assertEqual(controls.count("clickControl(page, result, '#speaker')"), 4)

    def test_click_retries_lost_real_moves_and_clicks_once(self):
        proof = run_node(CLICK_HARNESS + "run({lost: 4});")
        self.assertIsNone(proof['error'])
        self.assertEqual(proof['moves'], 6)
        # The gesture is noted once the controls are awake, just before the click.
        self.assertEqual((proof['notedAfterMoves'], proof['clicksWhenNoted']), (6, 0))
        self.assertEqual(proof['clicks'], [{'selector': '#speaker', 'idle': False}])
        self.assertEqual(proof['synthetic'], 0)

    def test_click_refuses_controls_that_real_movement_cannot_wake(self):
        # The page still wakes on a synthetic event here, so a verifier that sends one would pass.
        for broken in ('{deaf: true}', '{lost: Infinity}'):
            with self.subTest(broken=broken):
                proof = run_node(CLICK_HARNESS + f"run({broken});")
                self.assertEqual(proof['error'], 'Real pointer movement did not wake the controls')
                self.assertEqual(proof['clicks'], [])
                self.assertEqual(proof['synthetic'], 0)

    def test_click_does_not_trust_controls_that_are_awake_but_received_no_move(self):
        # Awake for now, with every move lost: the idle timer could still hide them under the click.
        proof = run_node(CLICK_HARNESS + "run({idle: false, lost: 2});")
        self.assertIsNone(proof['error'])
        self.assertEqual(proof['moves'], 4)
        self.assertEqual(len(proof['clicks']), 1)

    def test_sound_unlock_window_is_not_a_general_extension_of_the_recovery_deadline(self):
        # The same late recovery in any other phase is refused. A controls-phase cancel with no noted speaker gesture
        # is refused too: only the unlock phase, or that recorded gesture, gets the long window.
        for phase in ('sustained', 'controlled-diagnostic-prelude', 'closing', 'unlock', 'controls'):
            with self.subTest(phase=phase):
                errors = classify_resources(UNLOCK_CANCELLED_BLOB +
                    f"result.requestFailures = [{{...result.requestFailures[0], phase: '{phase}'}}];")['resourceErrors']
                self.assertEqual(len(errors['unexpected']), 1, errors)
                self.assertEqual(errors['recoveredReads'], [])

    def test_sound_unlock_cancel_still_needs_the_same_source_to_play_cleanly(self):
        for mutation in (
            # never plays: the deck stays frozen, or no observation of the source follows
            'for (let index = 100; index <= 101; index++) { result.samples[index].decks[0].decoded = 2; result.samples[index].decks[0].callbacks = 57; }',
            'for (let index = 87; index <= 101; index++) delete result.samples[index].decks;',
            # plays too late for the unlock window
            'for (let index = 100; index <= 101; index++) { result.samples[index].wall = 18000 + index; }',
            # a different source, deck or slot
            "for (let index = 100; index <= 101; index++) result.samples[index].decks[0].currentSrc = 'blob:wrong';",
            "for (let index = 100; index <= 101; index++) result.samples[index].decks[0].src = 'blob:wrong';",
            # the two proof frames come from different decks or slots, so neither identity advances on its own
            "result.samples[100].decks[0].id = 'loop-2'; result.samples[101].decks[0].id = 'loop-3';",
            'result.samples[100].decks[0].deck = 1; result.samples[101].decks[0].deck = 2;',
            # a native decode error on the source, before or during the proof
            "result.samples[95].decks[0].nativeError = {code: 3, message: 'decode failure'};",
            "result.samples[100].decks[0].nativeError = {code: 3, message: 'decode failure'};",
            # retired before it played on
            "result.events.push({type: 'resource-retired', role: 'deck', id: 'loop-1', url: unlockUrl, wall: 13500, readyState: 0, paused: true});",
            "result.events.push({type: 'resource-retired', role: 'deck', id: 'loop-1', url: unlockUrl, wall: null, readyState: 0, paused: true});",
            # not a cancel, or not the unlock gesture's read
            "result.requestFailures = [{...result.requestFailures[0], failure: {errorText: 'network failed'}}];",
            "result.requestFailures = [{...result.requestFailures[0], failure: {errorText: 'The operation couldn’t be completed. (WebKitBlobResource error 1.)'}}];",
            "result.requestFailures = [{...result.requestFailures[0], method: 'POST'}];",
            "result.requestFailures = [{...result.requestFailures[0], resourceType: 'fetch'}];",
            "result.requestFailures = [{...result.requestFailures[0], url: 'http://127.0.0.1/library/clip.mp4'}];",
            'result.requestFailures = [{...result.requestFailures[0], wall: null}];',
        ):
            with self.subTest(mutation=mutation):
                errors = classify_resources(UNLOCK_CANCELLED_BLOB + mutation)['resourceErrors']
                self.assertEqual(errors['recoveredReads'], [], errors)
                self.assertEqual(len(errors['unexpected']), 1, errors)

    def test_sound_unlock_recovery_does_not_hide_console_or_http_errors(self):
        for mutation in (
            "result.consoleErrors.push({wall: 12100, url: unlockUrl, message: 'Failed to load resource: The operation couldn’t be completed. (WebKitBlobResource error 1.)'});",
            "result.httpErrors.push({wall: 12100, url: unlockUrl, status: 404});",
        ):
            with self.subTest(mutation=mutation):
                errors = classify_resources(UNLOCK_CANCELLED_BLOB + mutation)['resourceErrors']
                self.assertTrue(errors['unexpected'] or mutation.startswith('result.httpErrors'), errors)

    def test_cancelled_read_of_loaded_standby_is_cleared_by_its_own_later_decode(self):
        summary = classify_resources(DEFERRED_STANDBY_BLOB)
        errors = summary['resourceErrors']
        self.assertEqual(errors['unexpected'], [], summary)
        self.assertEqual(len(errors['recoveredReads']), 1)
        self.assertGreater(errors['recoveredReads'][0]['frames'][0]['wall'], 13000)

    def test_ordinary_retirement_after_the_proof_frames_does_not_undo_a_standby_recovery(self):
        # Run 48400654099 (held-sources, main d16e0cfb): a loaded hidden standby's read was cancelled at 48439 ms, the
        # same deck parked, played 68 s and was retired by rotation at 122656 ms. The later retirement refused the proof.
        errors = classify_resources(RECORDED_STANDBY_BLOB + "result.events.push({type: 'resource-retired', role: 'deck',"
                                    " id: 'loop-1', url: standbyUrl, wall: 20000, readyState: 0, paused: true});")['resourceErrors']
        self.assertEqual(errors['unexpected'], [], errors)
        self.assertEqual(len(errors['recoveredReads']), 1)
        self.assertLess(errors['recoveredReads'][0]['frames'][1]['wall'], 20000)

    def test_cancelled_read_during_a_loop_seek_recovery_is_cleared_by_the_recovered_deck(self):
        errors = classify_resources(LOOP_SEEK_BLOB)['resourceErrors']
        self.assertEqual(errors['unexpected'], [], errors)
        self.assertEqual(len(errors['recoveredReads']), 1)
        self.assertGreaterEqual(errors['recoveredReads'][0]['frames'][0]['wall'], 13340)

    def test_cancelled_read_of_a_live_deck_during_its_own_incomplete_seek_recovery_is_self_cancellation(self):
        # Run 48521816188 attempt 2 (seeded): a cancelled read on a live deck's own url during an active,
        # incomplete wrap-seek recovery is the player's own doing, not an unattributed failure.
        errors = classify_resources(LIVE_DECK_SEEK_SELF_CANCEL_BLOB)['resourceErrors']
        self.assertEqual(errors['unexpected'], [], errors)
        self.assertEqual(len(errors['expectedSelfSeekCancels']), 1, errors)
        record = errors['expectedSelfSeekCancels'][0]
        self.assertEqual(record['url'], 'blob:http://127.0.0.1/self-seek', errors)
        self.assertEqual(record['id'], 'loop-1', errors)
        self.assertEqual(record['deck'], 0, errors)
        self.assertEqual(record['epoch'], 7, errors)
        # The read itself is not also reported as a retirement.
        self.assertEqual(errors['expectedRetirements'], [], errors)

    def test_live_deck_self_seek_cancel_is_refused_without_an_active_seek_on_the_url(self):
        for label, mutation in (
            ('deck not seeking', 'for (let i = 115; i <= 120; i++) result.samples[i].decks[0].seeking = false;'),
            ('deck not active on the url', 'for (let i = 115; i <= 120; i++) result.samples[i].decks[0].active = false;'),
            ('recovery started after the cancel',
             'result.samples[117].progressSummary.nativeLoopSeek.receipts[0].wall = 165000;'),
            ('recovery completed within the window',
             'result.samples[117].progressSummary.nativeLoopSeek.receipts.push(' +
             '{type: "native-loop-seek-recovered", id: "loop-1", url: seekUrl, sourceEpoch: 7, attemptedAt: 9.7,' +
             ' wall: 164000});'),
            ('a different deck seeking on the url', 'for (let i = 115; i <= 120; i++) result.samples[i].decks[0].id = "loop-2";'),
            ('another source', 'result.requestFailures[0] = {...result.requestFailures[0], url: "blob:other"};'),
            ('seeking observed long before the cancel',
             'for (let i = 115; i <= 120; i++) result.samples[i].wall -= 100000;'),
            ('cancel after the recovery window', 'result.requestFailures[0] = {...result.requestFailures[0], wall: 166500};'),
            ('recovery completed before the cancel after an earlier completion window',
             'result.samples[117].progressSummary.nativeLoopSeek.receipts.push(' +
             '{type: "native-loop-seek-recovered", id: "loop-1", url: seekUrl, sourceEpoch: 7, attemptedAt: 9.7,' +
             ' wall: 167000}); result.requestFailures[0] = {...result.requestFailures[0], wall: 180000};'),
        ):
            with self.subTest(label=label):
                errors = classify_resources(LIVE_DECK_SEEK_SELF_CANCEL_BLOB + mutation)['resourceErrors']
                self.assertEqual(len(errors['expectedSelfSeekCancels']), 0, label)
                self.assertEqual(len(errors['unexpected']), 1, label)

    def test_self_seek_cancel_is_cleared_by_seeking_evidence_recorded_only_in_the_prelude(self):
        move = ('result.prelude = {samples: result.samples.slice(115, 121)};'
                ' result.samples = result.samples.filter((_, i) => i < 115 || i > 120);')
        errors = classify_resources(LIVE_DECK_SEEK_SELF_CANCEL_BLOB + move)['resourceErrors']
        self.assertEqual(errors['unexpected'], [], errors)
        self.assertEqual(len(errors['expectedSelfSeekCancels']), 1, errors)

    def test_self_seek_cancel_is_cleared_by_a_recovery_receipt_recorded_only_in_the_page_events(self):
        move = ('result.events = result.events || [];'
                ' for (const row of result.samples) { const s = row.progressSummary?.nativeLoopSeek;'
                ' if (s?.receipts?.length) { result.events.push(...s.receipts); s.receipts = []; } }')
        errors = classify_resources(LIVE_DECK_SEEK_SELF_CANCEL_BLOB + move)['resourceErrors']
        self.assertEqual(errors['unexpected'], [], errors)
        self.assertEqual(len(errors['expectedSelfSeekCancels']), 1, errors)

    def test_unresolved_live_deck_self_seek_cannot_pass(self):
        # A cancelled read excused as a live deck's own self-seek must still
        # resolve: with no recovery and no decoded progress after the cancel,
        # the run must not pass even though the stall checks tolerate the freeze.
        summary = classify(LIVE_DECK_SEEK_SELF_CANCEL_BLOB)
        self.assertFalse(summary['pass'], summary)
        self.assertEqual(summary['checks']['noErrors'], False, summary)
        self.assertEqual(len(summary['resourceErrors']['expectedSelfSeekCancels']), 1)

    def test_self_seek_cancel_resolves_by_decoded_frames_that_wrap_the_loop(self):
        # Decoded time is a media position: 9.7 s before the cancel, 0.1 s and 0.2 s after a loop wrap is progress.
        # The frames land more than one second after the cancel, so no recovered-read proof applies.
        wrap = ('result.samples[118].decks[0].decoded = 9.7; result.samples[119].decks[0].decoded = 0.1;'
                ' result.samples[120].decks[0].decoded = 0.2;'
                ' result.samples[119].wall = 165600; result.samples[120].wall = 166000;')
        summary = classify(LIVE_DECK_SEEK_SELF_CANCEL_BLOB + wrap)
        self.assertEqual(len(summary['resourceErrors']['expectedSelfSeekCancels']), 1, summary)
        self.assertTrue(summary['checks']['noErrors'], summary)

    def test_self_seek_cancel_is_unresolved_when_only_a_pre_cancel_frame_differs_from_the_later_value(self):
        # A frame that arrived just before the cancel, then one frozen value after it, is not a resumed read.
        late = ('result.samples[118].decks[0].decoded = 0.1; result.samples[119].decks[0].decoded = 0.2;'
                ' result.samples[120].decks[0].decoded = 0.2;'
                ' result.samples[119].wall = 165600; result.samples[120].wall = 166000;')
        summary = classify(LIVE_DECK_SEEK_SELF_CANCEL_BLOB + late)
        self.assertEqual(len(summary['resourceErrors']['expectedSelfSeekCancels']), 1, summary)
        self.assertFalse(summary['checks']['noErrors'], summary)

    def test_self_seek_cancel_resolves_by_a_recovery_receipt_kept_in_the_prelude(self):
        move = ('result.prelude = {samples: result.samples.slice(115, 121)};'
                ' result.samples = result.samples.filter((_, i) => i < 115 || i > 120);'
                ' result.prelude.samples[2].progressSummary.nativeLoopSeek.receipts.push('
                '{type: "native-loop-seek-recovered", id: "loop-1", url: seekUrl, sourceEpoch: 7,'
                ' attemptedAt: 9.7, wall: 165500});')
        summary = classify(LIVE_DECK_SEEK_SELF_CANCEL_BLOB + move)
        self.assertEqual(len(summary['resourceErrors']['expectedSelfSeekCancels']), 1, summary)
        self.assertTrue(summary['checks']['noErrors'], summary)

    def test_completed_rescue_keeps_the_cancel_when_the_stalled_deck_reports_an_epoch(self):
        epoch = 'for (const i of [29, 30, 32]) result.samples[i].decks[0].progress = {epoch: 1};'
        summary = classify(RESCUE_RETIRED_BLOB + epoch)
        errors = summary['resourceErrors']
        self.assertEqual(errors['expectedSelfSeekCancels'], [], errors)
        self.assertEqual(len(errors['expectedRetirements']), 1, errors)
        self.assertTrue(summary['checks']['noErrors'], summary)

    def test_decoded_frame_proof_of_a_cancelled_read_wins_over_the_self_seek_attribution(self):
        # The cancel is followed within a second by frames that advance on the same deck: the existing recovered-read
        # proof stands and no self-seek resolution is demanded of it.
        advance = ('result.samples[118].decks[0].decoded = 9.7; result.samples[119].decks[0].decoded = 0.1;'
                   ' result.samples[120].decks[0].decoded = 0.2;')
        summary = classify(LIVE_DECK_SEEK_SELF_CANCEL_BLOB + advance)
        errors = summary['resourceErrors']
        self.assertEqual(errors['expectedSelfSeekCancels'], [], errors)
        self.assertEqual(len(errors['recoveredReads']), 1, errors)

    def test_controls_verdict_requires_self_seek_cancels_to_resolve(self):
        source = VERIFIER.read_text()
        controls = source[source.index('async function controls('):source.index('async function main(')]
        self.assertIn('expectedSelfSeekCancels.every(cancel => selfSeekOwnerResolved(result, cancel))', controls)

    def test_self_seek_cancel_is_refused_when_the_recovery_attempt_was_interrupted(self):
        # An attempt the player interrupted (native-loop-seek-interrupted at or
        # before the cancel) is not active at the cancel, so the read stays unexpected.
        move = ('result.samples[117].progressSummary.nativeLoopSeek.receipts.push(' +
            '{type: "native-loop-seek-interrupted", id: "loop-1", url: seekUrl, sourceEpoch: 7,' +
            ' attemptedAt: 9.7, wall: 164000});')
        errors = classify_resources(LIVE_DECK_SEEK_SELF_CANCEL_BLOB + move)['resourceErrors']
        self.assertEqual(len(errors['expectedSelfSeekCancels']), 0, errors)
        self.assertEqual(len(errors['unexpected']), 1, errors)

    def test_loop_seek_recovery_survives_a_loop_wrap_between_the_first_two_frames(self):
        wrap = ('result.samples[96].decks[0].decoded = 0.9; result.samples[97].decks[0].decoded = 0.1;'
                ' result.samples[96].decks[0].progress.mediaTime = 0.9; result.samples[97].decks[0].progress.mediaTime = 0.1;')
        errors = classify_resources(LOOP_SEEK_BLOB + wrap)['resourceErrors']
        self.assertEqual(errors['unexpected'], [], errors)
        self.assertEqual(len(errors['recoveredReads']), 1)

    def test_loop_seek_recovery_needs_its_own_receipts_and_a_deck_that_plays_on(self):
        for label, mutation in (
            ('no receipts', 'receipts.length = 0;'),
            ('never recovered', 'receipts.pop();'),
            ('another source', "receipts.forEach(r => r.url = 'blob:other');"),
            ('another deck', "receipts[1].id = 'loop-2';"),
            ('another source epoch', 'receipts[1].sourceEpoch = 2;'),
            ('another attempt', 'receipts[1].attemptedAt = 8;'),
            ('cancel before the recovery began', 'receipts[0].wall = 12200;'),
            ('recovered before the cancel, advancing only before it', 'receipts[1].wall = 11850;'
                ' for (const [i, n] of [[85, 3], [86, 4]]) Object.assign(result.samples[i].decks[0],'
                ' {decoded: 4.5 + n / 10, callbacks: n, progress: {...result.samples[i].decks[0].progress,'
                ' changes: n, sourceChanges: n, mediaTime: 4.5 + n / 10}});'),
            ('recovery too slow', 'receipts[0].wall = 10000;'),
            ('retired first', "result.events.push({type: 'resource-retired', role: 'deck', id: 'loop-1',"
                              " url: seekUrl, wall: 13000, readyState: 0, paused: true});"),
            ('never plays on', 'for (let i = 95; i <= 110; i++) result.samples[i].decks[0].decoded = 5;'),
            ('only moves backwards', 'for (let i = 96; i <= 110; i++) result.samples[i].decks[0].decoded = (200 - i) / 100;'),
            ('another epoch on the deck', 'for (let i = 80; i <= 110; i++) result.samples[i].decks[0].progress.epoch = 2;'),
            ('another error on the source', "result.consoleErrors.push({wall: 12100, url: seekUrl, message: 'x'});"),
            ('not a plain read', "result.requestFailures = [{...result.requestFailures[0], method: 'POST'}];"),
        ):
            with self.subTest(label):
                errors = classify_resources(LOOP_SEEK_BLOB + mutation)['resourceErrors']
                self.assertEqual(errors['recoveredReads'], [], errors)
                self.assertTrue(errors['unexpected'], errors)

    def test_cancelled_read_of_a_stalled_deck_is_cleared_when_its_rescue_commits(self):
        errors = classify_resources(RESCUE_RETIRED_BLOB)['resourceErrors']
        self.assertEqual(errors['unexpected'], [], errors)
        self.assertEqual(errors['recoveredReads'], [], errors)
        self.assertEqual(len(errors['expectedRetirements']), 1)
        record = errors['expectedRetirements'][0]
        self.assertEqual(record['id'], 'loop-2')
        self.assertEqual(record['lagMs'], 4237 - 4563)
        self.assertEqual(record['seekStartedAt'], 3276)
        self.assertEqual(record['rescueCommittedAt'], 4566)

    def test_rescue_receipts_kept_only_on_the_progress_summary_still_clear_the_read(self):
        moved = RESCUE_RETIRED_BLOB + r"""
const retired = result.events.filter(event => event.type === 'resource-retired');
const receipts = result.events.filter(event => event.type !== 'resource-retired');
result.events = retired;
result.samples[34].progressSummary = {schema: 1, supported: true,
  nativeLoopSeek: {receipts: receipts.filter(event => event.type.startsWith('native-loop-seek-'))},
  nativeLoopRescue: {receipts: receipts.filter(event => event.type.startsWith('native-loop-rescue-'))}};
"""
        errors = classify_resources(moved)['resourceErrors']
        self.assertEqual(errors['unexpected'], [], errors)
        self.assertEqual(len(errors['expectedRetirements']), 1)

    def test_a_visible_stall_with_no_completed_rescue_stays_unexpected(self):
        for label, mutation in (
            ('rescue never commits',
             "result.events = result.events.filter(event => event.type !== 'native-loop-rescue-committed' &&"
             " event.type !== 'resource-retired');"
             "result.samples[34].decks = [{id: 'loop-2', deck: 0, active: true, populated: true, src: stalledUrl,"
             " currentSrc: stalledUrl, ready: 4, weight: 1, paused: false, seeking: true, nativeError: null,"
             " decoded: 0.833, callbacks: 25}];"),
            ('rescue cancelled before commit',
             "result.events.splice(result.events.findIndex(event => event.type === 'native-loop-rescue-committed'), 0,"
             " {...rescueBase, type: 'native-loop-rescue-cancelled', wall: 4500, reason: 'outgoing-recovered'});"),
            ('no successor on screen', 'result.samples[34].decks = [];'),
            ('successor is a different deck', 'result.samples[34].decks[0].deck = 0;'),
            ('promotion never showed two frames',
             "result.events.find(event => event.type === 'native-loop-rescue-committed').promotionChanges = 1;"),
            ('no retirement',
             "result.events = result.events.filter(event => event.type !== 'resource-retired');"),
            ('retired before the cancel',
             "result.events.find(event => event.type === 'resource-retired').wall = 4000;"),
            ('old source still populated after retirement',
             "result.samples[34].decks.push({id: 'loop-2', deck: 0, active: true, populated: true, src: stalledUrl,"
             " currentSrc: stalledUrl, ready: 4, weight: 1, paused: false, seeking: true, nativeError: null});"),
            ('another error on the source',
             "result.consoleErrors.push({wall: 4237, url: stalledUrl, message: 'x'});"),
            ('no seek',
             "result.events = result.events.filter(event => event.type !== 'native-loop-seek-recovery');"),
            ('rescue of another source',
             "result.events.forEach(event => { if (String(event.type).startsWith('native-loop-rescue-'))"
             " event.url = 'blob:other'; });"),
            ('commit too late',
             "result.events.find(event => event.type === 'native-loop-rescue-committed').wall = 9000;"),
            ('not a cancel',
             "result.requestFailures = [{...result.requestFailures[0], failure: {errorText: 'network failed'}}];"),
        ):
            with self.subTest(label):
                errors = classify_resources(RESCUE_RETIRED_BLOB + mutation)['resourceErrors']
                self.assertEqual(errors['expectedRetirements'], [], errors)
                self.assertEqual(errors['recoveredReads'], [], errors)
                self.assertTrue(errors['unexpected'], errors)

    def test_rotated_standby_recovery_still_refuses_other_errors_on_the_source(self):
        rotated = RECORDED_STANDBY_BLOB + ("result.events.push({type: 'resource-retired', role: 'deck', id: 'loop-1',"
                                           " url: standbyUrl, wall: 20000, readyState: 0, paused: true});")
        for mutation in (
            "result.errors = ['page error'];",
            "result.httpErrors.push({wall: 12100, url: standbyUrl, status: 500});",
            "result.consoleErrors.push({wall: 12100, url: standbyUrl, message: 'A real script error'});",
            "result.requestFailures = [{...result.requestFailures[0], method: 'POST'}];",
            "result.requestFailures = [{...result.requestFailures[0], resourceType: 'fetch'}];",
            # retired before the proof frames, or at an unknown time
            "result.events.push({type: 'resource-retired', role: 'deck', id: 'loop-1', url: standbyUrl, wall: 12500});",
            "result.events.push({type: 'resource-retired', role: 'deck', id: 'loop-1', url: standbyUrl, wall: null});",
            # continuous, error-free ownership up to the proof frames is still required
            'result.samples[97].decks = [];',
            'result.samples[95].decks[0].nativeError = {code: 3};',
            'for (let i = 100; i <= 110; i++) {result.samples[i].decks[0].decoded = 0;}',
        ):
            with self.subTest(mutation=mutation):
                errors = classify_resources(rotated + mutation)['resourceErrors']
                self.assertEqual(errors['recoveredReads'], [], errors)
                self.assertTrue(errors['unexpected'], errors)

    def test_deferred_standby_recovery_needs_continuous_ownership_and_real_advance(self):
        for label, mutation in (
            ('retired before it played on', "result.events.push({type: 'resource-retired', role: 'deck', id: 'loop-1',"
                        " url: standbyUrl, wall: 12500, readyState: 0, paused: true});"),
            ('retirement without a time', "result.events.push({type: 'resource-retired', role: 'deck', id: 'loop-1',"
                        " url: standbyUrl, wall: null, readyState: 0, paused: true});"),
            ('not loaded', 'result.samples[86].decks[0].ready = 3;'),
            ('active before error', 'result.samples[86].decks[0].active = true;'),
            ('visible before error', 'result.samples[86].decks[0].weight = 0.2;'),
            ('native error', "result.samples[95].decks[0].nativeError = {code: 3};"),
            ('ownership gap', 'result.samples[97].decks = [];'),
            ('other source', "result.samples[98].decks[0].src = 'blob:other';"),
            ('never advances', 'for (let i = 100; i <= 110; i++) {result.samples[i].decks[0].decoded = 0;}'),
            ('callbacks stuck', 'for (let i = 100; i <= 110; i++) {result.samples[i].decks[0].callbacks = 1;}'),
        ):
            with self.subTest(label):
                summary = classify_resources(DEFERRED_STANDBY_BLOB + mutation)
                self.assertEqual(len(summary['resourceErrors']['unexpected']), 1, summary)

    def test_cancelled_read_of_loading_standby_cleared_by_its_own_load_and_promote(self):
        # Issue 144: a loading hidden standby (ready < 4 at the cancelled read)
        # that reaches ready 4 shortly after, stays continuously owned by the
        # same deck, source and native epoch, then promotes and decodes advancing
        # frames as the active resident is a recovered read, not a playback fault.
        summary = classify_resources(LOADING_STANDBY_BLOB)
        errors = summary['resourceErrors']
        self.assertEqual(errors['unexpected'], [], summary)
        self.assertEqual(len(errors['recoveredReads']), 1)
        recovery = errors['recoveredReads'][0]
        self.assertEqual(recovery['url'], 'blob:http://127.0.0.1/loading-standby')
        self.assertEqual(recovery['readyAt'], 88 * 140)
        self.assertEqual(recovery['promotedAt'], 92 * 140)
        self.assertEqual([frame['decoded'] for frame in recovery['frames']], [0, 0.1])
        self.assertEqual([frame['callbacks'] for frame in recovery['frames']], [93, 94])

    def test_cancelled_read_of_a_loading_standby_retired_by_a_recorded_yield_is_expected(self):
        summary = classify_resources(YIELDED_STANDBY_BLOB)
        self.assertTrue(summary['pass'], summary)
        [record] = summary['resourceErrors']['expectedRetirements']
        self.assertEqual((record['id'], record['readyAt'], record['yieldedAt'], record['retiredAt'], record['lagMs']),
                         ('loop-1', 12320, 13399, 13400, -1300))

    def test_both_one_second_limits_of_a_yielded_standby_are_inclusive(self):
        # The last row before the cancel is at 12040 and the retirement at 13400.
        ready_at_limit = ('for (let index = 86; index < 93; index++) result.samples[index].decks[0].ready = 1;'
                          'result.samples[93].wall = 13040;')
        for label, mutation in (('ready after 1000 ms', ready_at_limit),
                                ('retired 1000 ms after the yield', 'result.events[0].wall = 12400;')):
            with self.subTest(label):
                summary = classify_resources(YIELDED_STANDBY_BLOB + mutation)
                self.assertTrue(summary['pass'], summary)
        late = classify_resources(YIELDED_STANDBY_BLOB + ready_at_limit + 'result.samples[93].wall = 13041;')
        self.assertFalse(late['pass'], late)

    def test_a_yielded_standby_needs_its_own_load_and_its_own_recorded_yield(self):
        each = 'for (let index = 86; index <= 95; index++) { const deck = result.samples[index].decks[0]; %s }'
        for label, mutation in (
            ('never loads', each % 'deck.ready = Math.min(deck.ready, 1);'),
            ('loads after the window', each % 'if (index < 94) deck.ready = 1;'),
            ('drops out of ready 4', 'result.samples[93].decks[0].ready = 1;'),
            ('becomes visible', 'result.samples[93].decks[0].weight = .2;'),
            ('native error', 'result.samples[93].decks[0].nativeError = {code: 3};'),
            ('owner deck changes', 'result.samples[93].decks[0].deck = 1;'),
            ('source epoch changes', 'result.samples[93].decks[0].progress.epoch = 2;'),
            ('earlier sample shows another epoch', 'result.samples[84].decks[0].progress.epoch = 2;'),
            ('earlier sample shows another deck', 'result.samples[84].decks[0].deck = 1;'),
            ('earlier sample shows another slot', "result.samples[84].decks[0].id = 'loop-2';"),
            ('earlier sample shows a native error', 'result.samples[84].decks[0].nativeError = {code: 3};'),
            ('ownership lapses', 'result.samples[93].decks = [];'),
            ('used again after retirement', 'result.samples[96].decks = [{...result.samples[95].decks[0]}];'),
            ('page error', "result.errors = ['boom'];"),
            ('console error for the url', "result.consoleErrors = [{wall: 12150, url: loadingUrl, message: 'boom'}];"),
            ('no retirement', 'result.events.pop();'),
            ('retired while still loaded', 'result.events[1].readyState = 4;'),
            ('no yield', 'result.events.shift();'),
            ('yield for another slot', "result.events[0].id = 'loop-2';"),
            ('yield for another reason', "result.events[0].reason = 'superseded';"),
            ('yield long before the retirement', 'result.events[0].wall = 12399;'),
            ('yield spent on something else', "result.events.splice(1, 0, {type: 'resident', id: 'loop-1', wall: 13399});"),
        ):
            with self.subTest(label):
                summary = classify_resources(YIELDED_STANDBY_BLOB + mutation)
                self.assertFalse(summary['pass'], summary)
                self.assertIn('requestFailures', [row['kind'] for row in summary['resourceErrors']['unexpected']])

    def test_loading_standby_recovery_needs_continuous_ownership_and_real_advance(self):
        for label, mutation in (
            ('never loads', 'for (let i = 84; i <= 95; i++) result.samples[i].decks[0].ready = 0;'),
            ('active before the cancel', 'result.samples[86].decks[0].active = true;'),
            ('visible before the cancel', 'result.samples[86].decks[0].weight = 0.2;'),
            ('native error while loading', 'result.samples[86].decks[0].nativeError = {code: 3};'),
            ('ownership gap', 'result.samples[90].decks = [];'),
            ('other source after the cancel', "result.samples[91].decks[0].src = 'blob:other';"),
            ('never advances', 'for (let i = 92; i <= 95; i++) {result.samples[i].decks[0].decoded = 0; result.samples[i].decks[0].callbacks = 1;}'),
            ('retired before recovery', "result.events.push({type: 'resource-retired', role: 'deck', id: 'loop-1', url: 'blob:http://127.0.0.1/loading-standby', wall: 12500, readyState: 0, paused: true});"),
        ):
            with self.subTest(label):
                summary = classify_resources(LOADING_STANDBY_BLOB + mutation)
                self.assertEqual(len(summary['resourceErrors']['unexpected']), 1, summary)

    def test_loading_standby_recovery_bridges_one_live_sampler_gap_around_the_cancel(self):
        # Run 48459364919: the sampler itself paused 1.8 s around the cancel while the page ran on.
        def shift(first, extra):
            return ("for (let i = %d; i <= 95; i++) { const row = result.samples[i]; row.wall += %d;"
                    " row.simTime = row.wall / 1000; const progress = row.decks[0].progress;"
                    " progress.lastChangeWall += %d; if (progress.foreground) { progress.foregroundSince += %d;"
                    " progress.lastForegroundChangeWall += %d; } }" % (first, extra, extra, extra, extra))
        base = "for (const row of result.samples) row.simTime = row.wall / 1000;"
        gap = base + shift(87, 900)
        summary = classify_resources(LOADING_STANDBY_BLOB + gap)
        self.assertEqual(summary['resourceErrors']['unexpected'], [], summary)
        self.assertEqual(len(summary['resourceErrors']['recoveredReads']), 1)
        # The cap: a 5000 ms gap is bridged, 5001 ms is not (140 ms is the normal spacing).
        at_cap = classify_resources(LOADING_STANDBY_BLOB + base + shift(87, 5000 - 140))
        self.assertEqual(at_cap['resourceErrors']['unexpected'], [], at_cap)
        over_cap = classify_resources(LOADING_STANDBY_BLOB + base + shift(87, 5001 - 140))
        self.assertEqual(len(over_cap['resourceErrors']['unexpected']), 1, over_cap)
        for label, mutation in (
            ('page frozen across the gap', "for (let i = 87; i <= 95; i++) result.samples[i].simTime = result.samples[86].simTime + .1;"),
            ('deck callbacks stuck across the gap', "result.samples[87].decks[0].callbacks = result.samples[86].decks[0].callbacks;"),
            ('ownership changes inside the gap', "result.samples[87].decks[0].progress.epoch = 2;"),
            ('source swapped inside the gap', "result.samples[87].decks[0].src = 'blob:other'; result.samples[87].decks[0].currentSrc = 'blob:other';"),
            ('deck changed inside the gap', "result.samples[87].decks[0].deck = 1;"),
            ('a second gap after the bridge', shift(91, 1200)),
        ):
            with self.subTest(label):
                summary = classify_resources(LOADING_STANDBY_BLOB + gap + mutation)
                self.assertEqual(len(summary['resourceErrors']['unexpected']), 1, summary)

    def test_deliberately_aborted_fetch_is_reported_with_exact_prior_proof(self):
        summary = classify(ABORTED_FETCH)
        self.assertTrue(summary['pass'], summary)
        self.assertEqual(len(summary['resourceErrors']['expectedAborts']), 1)
        self.assertEqual(summary['resourceErrors']['expectedAborts'][0]['lagMs'], 100)

    def test_browser_close_cancelling_a_populated_source_is_teardown_not_a_playback_error(self):
        summary = classify(TEARDOWN_BLOB)
        self.assertTrue(summary['pass'], summary)
        errors = summary['resourceErrors']
        self.assertEqual(errors['unexpected'], [])
        self.assertEqual(len(errors['expectedTeardown']), 1)
        self.assertEqual(errors['expectedTeardown'][0]['url'], 'blob:http://127.0.0.1/standby-at-close')
        self.assertEqual(errors['expectedTeardown'][0]['finalObservedAt'], 181860)

    def test_teardown_proof_requires_closing_phase_final_ownership_and_no_retirement(self):
        for mutation in (
            "result.requestFailures = [{...result.requestFailures[0], phase: 'sustained'}];",
            "result.requestFailures = [{...result.requestFailures[0], phase: undefined}];",
            "result.requestFailures = [{...result.requestFailures[0], wall: 181000}];",
            "result.requestFailures = [{...result.requestFailures[0], method: 'POST'}];",
            "result.requestFailures = [{...result.requestFailures[0], failure: {errorText: 'network failed'}}];",
            "result.requestFailures = [{...result.requestFailures[0], url: 'blob:http://127.0.0.1/other'}];",
            "result.requestFailures = [{...result.requestFailures[0], url: 'http://127.0.0.1/library/clip.mp4'}];",
            "result.samples.at(-1).decks[0].populated = false;",
            "result.samples.at(-1).decks[0].active = true;",
            "result.samples.at(-1).decks[0].ready = 4;",
            # A visible, non-active incoming deck during crossfade (weight and foreground progress set before
            # node.active flips) is not hidden standby.
            "result.samples.at(-1).decks[0].weight = 0.4;",
            "result.samples.at(-1).decks[0].progress = {foreground: true, foregroundSince: 182000};",
            "delete result.samples.at(-1).decks[0].weight;",
            # First row showing the URL is the final one: the preceding row is the only age bound. A stalled
            # evaluate delaying the first sighting (preceding row older than TEARDOWN_YOUNG_MS) must not pass.
            "result.samples.at(-2).wall = result.samples.at(-1).wall - 6000;",
            "result.samples.at(-1).decks[0].src = teardownUrl; result.samples.splice(0, result.samples.length - 1);"
            " result.prelude = {samples: []};",
            # A standby stuck loading for over TEARDOWN_YOUNG_MS is a hung load, not a close() artefact.
            "result.samples[result.samples.length - 60].decks = [{id: 'loop-1', deck: 1, active: false, populated: true,"
            " src: teardownUrl, currentSrc: teardownUrl, ready: 0, nativeError: null}];",
            "result.requestFailures = [{...result.requestFailures[0], resourceType: 'fetch'}];",
            "result.samples.pop();",
            "result.requestFailures = [{...result.requestFailures[0], wall: 181860 + 6000}];",
            "result.samples.at(-1).decks[0].src = '';",
            "result.events.push({type: 'resource-retired', role: 'deck', id: 'loop-1', url: teardownUrl, wall: 100000,"
            " readyState: 0, paused: true});",
        ):
            with self.subTest(mutation=mutation):
                summary = classify_resources(TEARDOWN_BLOB + mutation)
                self.assertFalse(summary['pass'], summary)
                self.assertEqual(summary['resourceErrors']['expectedTeardown'], [])

    def test_hidden_standby_needs_a_null_foreground_start_and_no_foreground_flag(self):
        # foregroundSince == null is its own term of hiddenStandby: a deck whose foreground flag is already false but
        # that has a recorded foreground start (including 0) has been visible and is not a hidden standby.
        for label, progress in (
            ('foreground start recorded', '{foreground: false, foregroundSince: 182000}'),
            ('foreground start at zero', '{foreground: false, foregroundSince: 0}'),
            # foreground !== true is its own term too: a visible deck with no recorded start is not a hidden standby.
            ('foreground flag set, no start', '{foreground: true, foregroundSince: null}'),
        ):
            with self.subTest(label):
                summary = classify_resources(TEARDOWN_BLOB
                    + f"result.samples.at(-1).decks[0].progress = {progress};")
                self.assertFalse(summary['pass'], summary)
                self.assertEqual(summary['resourceErrors']['expectedTeardown'], [])
        for label, progress in (
            ('null foreground start', '{foreground: false, foregroundSince: null}'),
            ('absent foreground start', '{foreground: false}'),
        ):
            with self.subTest(label):
                summary = classify_resources(TEARDOWN_BLOB
                    + f"result.samples.at(-1).decks[0].progress = {progress};")
                self.assertTrue(summary['pass'], summary)
                self.assertEqual(len(summary['resourceErrors']['expectedTeardown']), 1)

    def test_teardown_age_bound_comes_from_the_first_sighting_of_the_same_id_and_deck(self):
        # The same URL on another id or deck, seen long before, must not stand in for this deck's first sighting.
        for label, deck in (
            ('other id', "{id: 'loop-2', deck: 1, active: false, populated: true, src: teardownUrl}"),
            ('other deck', "{id: 'loop-1', deck: 0, active: false, populated: true, src: teardownUrl}"),
        ):
            with self.subTest(label):
                summary = classify_resources(TEARDOWN_BLOB
                    + f"(result.samples[result.samples.length - 60].decks ||= []).push({deck});")
                self.assertTrue(summary['pass'], summary)
                self.assertEqual(len(summary['resourceErrors']['expectedTeardown']), 1)
        # The same id and deck seen long before is a hung load.
        summary = classify_resources(TEARDOWN_BLOB
            + "(result.samples[result.samples.length - 60].decks ||= []).push({id: 'loop-1', deck: 1, active: false,"
            " populated: true, src: teardownUrl});")
        self.assertFalse(summary['pass'], summary)
        self.assertEqual(summary['resourceErrors']['expectedTeardown'], [])

    def test_hidden_preparation_cancellation_requires_verified_same_source_admission(self):
        cases = (
            {'id': 'loop-2', 'before': 38178, 'error': 38504, 'first': 38429,
             'parked': 38642, 'lastPark': 42006, 'resume': 42157, 'frames': [42163, 42196],
             'visible': 42196, 'promoted': 43501},
            {'id': 'loop-4', 'before': 8938, 'error': 9133, 'first': 9138,
             'parked': 9143, 'lastPark': 14861, 'frames': [14939, 14973],
             'visible': 14973, 'promoted': 16352},
            {'id': 'loop-3', 'before': 19270, 'error': 19527, 'first': 19455,
             'parked': 19664, 'lastPark': 23322, 'resume': 23538, 'frames': [23506, 23541],
             'visible': 23542, 'promoted': 24960},
        )
        for case in cases:
            with self.subTest(case=case['id']):
                summary = classify_resources('globalThis.parkedCase = ' + json.dumps(case) + ';\n' + PARKED_BLOB)
                self.assertTrue(summary['pass'], summary)
                self.assertEqual(summary['resourceErrors']['recoveredReads'], [])
                proof = summary['resourceErrors']['admittedPreparations'][0]
                self.assertEqual(proof['id'], case['id'])
                self.assertEqual(proof['deck'], 1)
                self.assertEqual(proof['epoch'], 1)
                self.assertEqual([frame['wall'] for frame in proof['frames']], case['frames'])
                self.assertEqual(proof['promotedAt'], case['promoted'])

    def test_standby_parked_before_its_first_frame_is_admitted_only_by_the_frames_that_follow(self):
        # Local macOS WebKit parks a READY standby (ready 4, paused) with zero frame callbacks, then decodes normally
        # once resumed. The park itself proves nothing; the later owned frames and the promotion still do.
        zero = r'''
for (const row of parkRows) {
  const deck = row.decks[1];
  if (deck.paused && row.nodes[0].phase === 'READY') {
    Object.assign(deck.progress, {changes: 0, sourceChanges: 0, lastChangeWall: null, mediaTime: null, trace: []});
    deck.decoded = null;
  }
}
'''
        summary = classify_resources(PARKED_BLOB + zero)
        self.assertTrue(summary['pass'], summary)
        self.assertEqual(len(summary['resourceErrors']['admittedPreparations']), 1)
        for refusal in (
            "for (const row of parkRows) if (row.decks[1].progress.foreground) row.decks[1].progress.trace = [];",
            "parkRows.forEach(row => { if (row.decks[1].paused) row.decks[1].progress.sourceChanges = -1; });",
            "parkRows.forEach(row => { if (row.decks[1].paused) row.decks[1].progress.sourceChanges = 1.5; });",
        ):
            with self.subTest(refusal=refusal):
                summary = classify_resources(PARKED_BLOB + zero + refusal)
                self.assertFalse(summary['pass'], summary)
                self.assertEqual(summary['resourceErrors']['admittedPreparations'], [])

    def test_standby_parked_before_its_first_frame_may_present_exactly_that_frame_while_parked(self):
        # Run 43791870531 (loop-3, fresh phase): the standby was first observed parked READY at ready 4 with source
        # change 0; its first frame callback (media time 0) landed 1 ms later, 600 ms before it was resumed. That one
        # frame must not read as playback while parked.
        first = r'''
const parkedRows = parkRows.filter(row => row.decks[1].paused && row.nodes[0].phase === 'READY');
Object.assign(parkedRows[0].decks[1].progress, {changes: 0, sourceChanges: 0, lastChangeWall: null, mediaTime: null, trace: []});
parkedRows[0].decks[1].decoded = null;
'''
        summary = classify_resources(PARKED_BLOB + first)
        self.assertTrue(summary['pass'], summary)
        self.assertEqual(len(summary['resourceErrors']['admittedPreparations']), 1)
        for refusal in (
            # A first frame at a media time other than 0 is playback, not the parked first frame.
            "parkRows.forEach(row => {const p = row.decks[1].progress; if (p.trace.length) p.trace[0].mediaTime = .1; "
            "if (p.sourceChanges === 1) p.mediaTime = .1;});",
            # More than the one frame: the park state changed again.
            "parkedRows.slice(3).forEach(row => {const p = row.decks[1].progress; "
            "p.changes = p.sourceChanges = 2; p.mediaTime = 1 / 30; p.lastChangeWall = parkedCase.parked + 100; "
            "p.trace = [...p.trace, {wall: parkedCase.parked + 100, mediaTime: 1 / 30, changes: 2}];});",
            # Zero to two in one step is not the first frame either, whatever its media time.
            "parkedRows.slice(1).forEach(row => {const p = row.decks[1].progress; "
            "p.changes = p.sourceChanges = 2; p.mediaTime = 0; p.lastChangeWall = parkedCase.parked + 100; p.trace = [];});",
        ):
            with self.subTest(refusal=refusal):
                summary = classify_resources(PARKED_BLOB + first + refusal)
                self.assertFalse(summary['pass'], summary)
                self.assertEqual(summary['resourceErrors']['admittedPreparations'], [])

    def test_incoming_deck_may_wrap_its_own_loop_before_promotion_only_with_wrap_evidence(self):
        # Run 43801218533 (seek-cohort-candidate, prelude): the visible incoming deck of a short clip wrapped its loop
        # before promotion; one observation read seeking, media time went 0.83 to 0 and a new frame callback landed.
        wrap = r'''
const wrapped = parkRows.at(-2);
wrapped.decks[1].seeking = true;
Object.assign(wrapped.decks[1].progress, {changes: 4, sourceChanges: 4, mediaTime: 0, lastChangeWall: wrapped.wall - 10});
wrapped.decks[1].decoded = 0;
wrapped.decks[1].progress.trace.push({wall: wrapped.wall - 10, mediaTime: 0, changes: 4});
for (const row of parkRows.slice(-1)) {
  const p = row.decks[1].progress, w = wrapped.decks[1].progress;
  Object.assign(p, {changes: 4, sourceChanges: 4, mediaTime: 0, lastChangeWall: w.lastChangeWall, trace: structuredClone(w.trace)});
  row.decks[1].decoded = 0; row.nodes[0].progress = p;
}
'''
        summary = classify_resources(PARKED_BLOB + wrap)
        self.assertTrue(summary['pass'], summary)
        self.assertEqual(len(summary['resourceErrors']['admittedPreparations']), 1)
        for refusal in (
            # Seeking with no backward media time is not a wrap (rows kept self-consistent so only that rule decides).
            "for (const row of parkRows.slice(-2)) {const p = row.decks[1].progress; p.mediaTime = .1; "
            "p.trace.at(-1).mediaTime = .1; row.decks[1].decoded = .1;}",
            # A seek that persists into the next row (media time not moving back again) is not a second wrap.
            "parkRows.at(-1).decks[1].seeking = true; parkRows.at(-1).decks[1].progress.changes = "
            "parkRows.at(-1).decks[1].progress.sourceChanges = 5; parkRows.at(-1).decks[1].progress.mediaTime = 0;",
            # A seeking first row has no earlier observation to wrap from.
            "parkRows.at(-3).decks[1].seeking = true;",
        ):
            with self.subTest(refusal=refusal):
                summary = classify_resources(PARKED_BLOB + wrap + refusal)
                self.assertFalse(summary['pass'], summary)
                self.assertEqual(summary['resourceErrors']['admittedPreparations'], [])

    def test_proven_later_retirement_preserves_prior_preparation_admission(self):
        summary = classify_resources(PARKED_THEN_RETIRED_BLOB)
        self.assertTrue(summary['pass'], summary)
        errors = summary['resourceErrors']
        self.assertEqual(errors['recoveredReads'], [])
        self.assertEqual(errors['expectedRetirements'], [{
            'kind': 'consoleErrors', 'index': 0, 'url': 'blob:http://127.0.0.1/parked-loop-4',
            'wall': 118161, 'role': 'deck', 'id': 'loop-4', 'retiredAt': 118092, 'lagMs': 69,
        }])
        proof = errors['admittedPreparations'][0]
        self.assertEqual((proof['id'], proof['deck'], proof['epoch']), ('loop-4', 1, 1))
        self.assertEqual(proof['bracket'], [23522, 23693])
        self.assertEqual(proof['lastParkedAt'], 25749)
        self.assertEqual([frame['wall'] for frame in proof['frames']], [25928, 25959])
        self.assertEqual((proof['foregroundAt'], proof['promotedAt']), (25959, 27349))

    def test_unproven_retirement_console_error_still_blocks_admission(self):
        mutations = (
            'result.events.length = 0;',
            "result.events[0].url = 'blob:other';",
            'result.events[0].wall = 118162;',
            'result.events[0].wall = null;',
            'result.events[0].readyState = 4;',
            'result.events[0].paused = false;',
            "result.events[0].type = 'resident';",
            "result.events[0].role = 'unknown';",
            "result.consoleErrors[0].message = 'Fatal network failure';",
            'result.consoleErrors[0].wall = parkedCase.error;',
            "parkRows.at(-1).decks = [{populated: true, active: false, src: parkedUrl}];",
            "parkRows.at(-1).decks = [{populated: true, active: true, src: '', currentSrc: parkedUrl}];",
            "result.consoleErrors.push({...result.consoleErrors[0], wall: parkedCase.error});",
            "result.consoleErrors.push({...result.consoleErrors[0], message: 'Fatal decoder failure'});",
            "result.httpErrors.push({wall: parkedCase.error, url: parkedUrl, status: 500});",
            "parkRows[2].decks[1].nativeError = {code: 3};",
        )
        for mutation in mutations:
            with self.subTest(mutation=mutation):
                summary = classify_resources(PARKED_THEN_RETIRED_BLOB + mutation)
                self.assertFalse(summary['pass'], summary)
                self.assertEqual(summary['resourceErrors']['admittedPreparations'], [])

    def test_hidden_preparation_requires_every_ownership_parking_and_admission_fact(self):
        mutations = (
            'parkRows[1].decks[1].active = true;',
            'parkRows[1].decks[1].weight = .01;',
            'parkRows[1].decks[1].muted = false;',
            'parkRows[1].decks[1].paused = false;',
            'parkRows[1].decks[1].seeking = true;',
            'parkRows[1].decks[1].ready = 2;',
            "parkRows[1].nodes[0].phase = 'ACTIVE';",
            'parkRows[1].nodes[0].busy = false;',
            'parkRows[1].nodes[0].resting = true;',
            'parkRows[1].decks[1].progress.foregroundSince = 1;',
            'parkRows[1].decks[1].progress.maxGapMs = 100;',
            '''parkRows.unshift(structuredClone(parkRows[0]));
parkRows[0].wall -= 140; parkRows[0].decks[1].progress.foregroundSince = 1;''',
            'parkRows[2].running = false;',
            'parkRows[2].hidden = true;',
            "parkRows[2].audioState = 'suspended';",
            'parkRows[2].progressSummary.suspensionCount = 1;',
            "parkRows[2].lastFailure = 'native failure';",
            'parkRows[2].standbys = 2;',
            "parkRows[2].decks[1].src = 'blob:other';",
            'parkRows[2].decks[1].progress.epoch = 2;',
            'parkRows[2].decks[1].deck = 0;',
            'parkRows[2].decks[1].nativeError = {code: 3};',
            "parkRows[2].decks[0].progress.url = 'blob:other';",
            'parkRows[2].decks[0].progress.epoch = 2;',
            'resumeRow.decks[0].current = 6;',
            'firstVisibleRow.decks[1].progress.foregroundSince = parkedCase.frames[0];',
            'resumeRow.decks[1].paused = true;',
            'resumeRow.decks[1].seeking = true;',
            'parkRows.at(-1).decks[1].active = false;',
            'parkRows.at(-1).decks[1].progress.epoch = 2;',
            'parkRows.at(-1).decks[1].progress.foreground = false;',
            'parkRows.at(-1).decks[1].progress.running = false;',
            'parkRows.forEach(row => {row.decks[0].decoded = .1;});',
            '''parkRows.filter(row => row.decks[1].progress.foreground).forEach(row => {
  const p = row.decks[1].progress; p.trace.pop(); p.changes = p.sourceChanges = 2;
  p.lastChangeWall = parkedCase.frames[0]; p.mediaTime = 1 / 30;
});''',
            'parkRows.splice(-2);',
            'parkRows.splice(3, 12);',
            'parkRows[0].wall -= 1000;',
            'delete result.progressSchema;',
            "result.requestFailures[0].failure.errorText = 'network failed';",
            "result.requestFailures[0].resourceType = 'fetch';",
            "result.requestFailures[0].method = 'POST';",
            "result.consoleErrors.push({wall: parkedCase.error, url: parkedUrl, message: 'decode failure'});",
        )
        for mutation in mutations:
            with self.subTest(mutation=mutation):
                summary = classify_resources(PARKED_BLOB + mutation)
                self.assertFalse(summary['pass'], summary)
                self.assertEqual(summary['resourceErrors'].get('admittedPreparations', []), [])

    OBSERVER_GAP_CASE = {'id': 'loop-2', 'before': 38178, 'error': 38504, 'first': 38429,
                         'parked': 38642, 'lastPark': 42006, 'resume': 42157,
                         'frames': [42163, 42196], 'visible': 42196, 'promoted': 44896}

    def classify_observer_gap(self, mutation: str = '', case: dict | None = None) -> dict:
        # The sampler was delayed 2 s after the first visible rows (run 43732681195). The page ran throughout: its
        # simulation clock and the incoming deck's frame callbacks advance with wall time after visibility.
        return classify_resources('globalThis.parkedCase = ' + json.dumps(case or self.OBSERVER_GAP_CASE) + ';\n'
                                  + PARKED_BLOB + r'''
for (const row of parkRows) {
  row.simTime = row.wall / 1000;
  if (row.wall > parkedCase.visible) row.decks[1].callbacks = row.wall;
}
''' + mutation)

    def test_one_observer_side_gap_after_visibility_still_admits_the_standby(self):
        summary = self.classify_observer_gap()
        self.assertTrue(summary['pass'], summary)
        proof = summary['resourceErrors']['admittedPreparations'][0]
        self.assertEqual((proof['id'], proof['deck'], proof['epoch']), ('loop-2', 1, 1))
        self.assertEqual(proof['promotedAt'], 44896)

    def test_a_gap_is_not_bridged_unless_the_page_demonstrably_ran(self):
        for label, mutation in (
            ('simulation clock frozen', "for (const row of parkRows) if (row.wall > parkedCase.visible + 700) row.simTime = (parkedCase.visible + 700) / 1000;"),
            ('simulation clock lags the gap', "for (const row of parkRows) if (row.wall > parkedCase.visible + 700) row.simTime = (parkedCase.visible + 700) / 1000 + .5;"),
            ('incoming callbacks flat', "for (const row of parkRows) if (row.wall > parkedCase.visible) row.decks[1].callbacks = 99;"),
            ('incoming deck absent after the gap', "parkRows.at(-1).decks.splice(1, 1);"),
        ):
            with self.subTest(label):
                summary = self.classify_observer_gap(mutation)
                self.assertFalse(summary['pass'], summary)
                self.assertEqual(summary['resourceErrors']['admittedPreparations'], [])

    def test_a_bridged_gap_cannot_hide_a_changed_source_epoch_or_foreground_start(self):
        for label, mutation in (
            ('epoch', "parkRows.at(-1).decks[1].progress.epoch = 2;"),
            ('foreground start', "parkRows.at(-1).decks[1].progress.foregroundSince += 1;"),
            ('url', "parkRows.at(-1).decks[1].progress.url = 'blob:http://127.0.0.1/other';"),
        ):
            with self.subTest(label):
                summary = self.classify_observer_gap(mutation)
                self.assertFalse(summary['pass'], summary)
                self.assertEqual(summary['resourceErrors']['admittedPreparations'], [])

    def test_only_one_gap_and_only_a_bounded_one_is_bridged(self):
        # A second gap between the visible rows and promotion.
        two = self.classify_observer_gap(case=dict(self.OBSERVER_GAP_CASE, promoted=47000), mutation=
            "const late = makeParkRow(parkedCase.visible + 2700, 'CROSSFADING', false, true, false, 3, .25);"
            "late.simTime = late.wall / 1000; late.decks[1].callbacks = late.wall;"
            "parkRows.splice(parkRows.length - 1, 0, late);")
        self.assertFalse(two['pass'], two)
        self.assertEqual(two['resourceErrors']['admittedPreparations'], [])
        # A gap beyond the five second bound, even with a live page.
        long_gap = dict(self.OBSERVER_GAP_CASE, promoted=42196 + 700 + 5500)
        summary = self.classify_observer_gap(case=long_gap)
        self.assertFalse(summary['pass'], summary)
        self.assertEqual(summary['resourceErrors']['admittedPreparations'], [])

    def test_the_five_second_bridge_bound_is_inclusive(self):
        # The gap is the one between the row at visible + 700 and the promoted row (see PARKED_BLOB).
        edge = self.OBSERVER_GAP_CASE['visible'] + 700
        admitted = self.classify_observer_gap(case=dict(self.OBSERVER_GAP_CASE, promoted=edge + 5000))
        self.assertTrue(admitted['pass'], admitted)
        self.assertEqual(admitted['resourceErrors']['admittedPreparations'][0]['promotedAt'], edge + 5000)
        refused = self.classify_observer_gap(case=dict(self.OBSERVER_GAP_CASE, promoted=edge + 5001))
        self.assertFalse(refused['pass'], refused)
        self.assertEqual(refused['resourceErrors']['admittedPreparations'], [])

    def test_the_simulation_clock_must_advance_ninety_percent_of_the_gap(self):
        # 2000 ms gap (promoted 44896): 1800 ms of simulated time is the floor.
        def with_sim_advance(advance_ms: int) -> dict:
            return self.classify_observer_gap(
                "parkRows.at(-2).simTime = 10; parkRows.at(-1).simTime = 10 + %s / 1000;" % advance_ms)
        self.assertTrue(with_sim_advance(1820)['pass'])
        self.assertFalse(with_sim_advance(1780)['pass'])
        self.assertEqual(with_sim_advance(1780)['resourceErrors']['admittedPreparations'], [])
        # Exact floor, in binary-exact seconds: 5000 ms gap, 4.5 s of simulated time.
        edge = self.OBSERVER_GAP_CASE['visible'] + 700
        case = dict(self.OBSERVER_GAP_CASE, promoted=edge + 5000)
        exact = self.classify_observer_gap("parkRows.at(-2).simTime = 0; parkRows.at(-1).simTime = 4.5;", case)
        self.assertTrue(exact['pass'], exact)
        short = self.classify_observer_gap("parkRows.at(-2).simTime = 0; parkRows.at(-1).simTime = 4.4375;", case)
        self.assertFalse(short['pass'], short)
        self.assertEqual(short['resourceErrors']['admittedPreparations'], [])

    def test_a_gap_before_the_frames_and_visibility_are_proven_is_never_bridged(self):
        # The observer exception covers promotion only; the pre-visibility evidence stays continuous.
        case = dict(self.OBSERVER_GAP_CASE, visible=44196, frames=[44163, 44196], resume=44157, promoted=45500)
        summary = self.classify_observer_gap(case=case)
        self.assertFalse(summary['pass'], summary)
        self.assertEqual(summary['resourceErrors']['admittedPreparations'], [])

    def test_hidden_resume_cannot_delay_visibility_beyond_its_evidence_deadline(self):
        # Two early decoded frames cannot justify a later visibility boundary.
        case = {'id': 'loop-2', 'before': 38178, 'error': 38504, 'first': 38429,
                'parked': 38642, 'lastPark': 42006, 'resume': 42157,
                'frames': [42163, 42196], 'visible': 43007, 'promoted': 44312}
        summary = classify_resources('globalThis.parkedCase = ' + json.dumps(case) + ';\n' + PARKED_BLOB)
        self.assertFalse(summary['pass'], summary)
        self.assertEqual(summary['resourceErrors']['admittedPreparations'], [])

    def test_unknown_http_request_failure_cannot_use_abort_classification(self):
        for mutation in (
            'result.events.length = 0;',
            'result.events[0].wall = 12200;',
            'result.events[0].wall = 10000;',
            'result.events[0].wall = null;',
            "result.events[0].url = 'http://127.0.0.1/library/other.mp4';",
            "result.events[0].type = 'resource-retired';",
            "result.requestFailures = [{...result.requestFailures[0], resourceType: 'media'}];",
            "result.requestFailures = [{...result.requestFailures[0], failure: {errorText: 'network failed'}}];",
            'result.httpErrors.push({url: fetchUrl, status: 500});',
        ):
            with self.subTest(mutation=mutation):
                self.assert_refused(ABORTED_FETCH + mutation, 'noErrors')

    def test_cancelled_blob_without_same_resource_progress_cannot_pass(self):
        for mutation in (
            'delete result.samples[87].decks; delete result.samples[88].decks;',
            'delete result.samples[88].decks;',
            'result.samples[88].decks[0].decoded = .6;',
            'result.samples[88].decks[0].callbacks = 101;',
            'result.samples[88].decks[0].decoded = null;',
            'result.samples[88].decks[0].callbacks = null;',
            "result.samples[88].decks[0].id = 'loop-2';",
            'result.samples[88].decks[0].deck = 1;',
            "result.samples[88].decks[0].src = 'blob:wrong';",
            "result.samples[88].decks[0].currentSrc = 'blob:wrong';",
            'result.requestFailures = [{...result.requestFailures[0], wall: 11000}];',
            'result.requestFailures = [{...result.requestFailures[0], wall: 12500}];',
            'result.requestFailures = [{...result.requestFailures[0], wall: null}];',
            "result.requestFailures = [{...result.requestFailures[0], url: 'http://127.0.0.1/clip.mp4'}];",
            "result.requestFailures = [{...result.requestFailures[0], failure: {errorText: 'network failed'}}];",
            "result.samples[88].decks[0].nativeError = {code: 3, message: 'decode failure'};",
            "result.samples[89].decks = [{...result.samples[88].decks[0], nativeError: {code: 3}}];",
        ):
            with self.subTest(mutation=mutation):
                self.assert_refused(RECOVERED_BLOB + mutation, 'noErrors')

    def test_recovered_read_does_not_hide_console_http_or_continuity_failures(self):
        for mutation in (
            "result.consoleErrors.push({wall: 12100, url: recoveredUrl, message: 'Failed to load resource: The operation couldn’t be completed. (WebKitBlobResource error 1.)'});",
            'result.httpErrors.push({wall: 12100, url: recoveredUrl, status: 404});',
        ):
            with self.subTest(mutation=mutation):
                self.assert_refused(RECOVERED_BLOB + mutation, 'noErrors')
        self.assert_refused(RECOVERED_BLOB + '''
result.samples.slice(800, 840).forEach(row => {row.nodes[0].decoded = .5;});
''', 'decodedProgress')

    def test_native_callback_coverage_resolves_full_loop_phase_alias(self):
        summary = classify(NATIVE_PROGRESS + 'result.samples.splice(201, 19);')
        self.assertTrue(summary['pass'], summary)
        self.assertEqual(summary['verdict'], 'PASS')
        self.assertEqual(summary['progressCoverage']['maxSampleGapMs'], 2800)
        self.assertLess(summary['longestDecodedHoldMs'], 2000)

    def test_legacy_sparse_polling_is_inconclusive_even_with_changed_phase(self):
        for removed in (19, 20):
            with self.subTest(removed=removed):
                summary = self.assert_refused(f'result.samples.splice(201, {removed});', 'observationCoverage')
                self.assertEqual(summary['verdict'], 'INCONCLUSIVE')
                self.assertTrue(summary['checks']['decodedProgress'])

    def test_current_schema_requires_complete_consistent_native_evidence(self):
        for mutation in (
            'delete result.samples[800].progressSummary;',
            'delete result.samples[800].progressSummary.supported;',
            'delete result.samples[800].progressSummary.suspensionCount;',
            'result.samples[800].progressSummary.maxGapMs = 0;',
            'result.samples[800].progressSummary.retiredCount = 0;',
            'delete result.samples[800].decks;',
            'result.samples[800].decks[0].active = false;',
            'result.samples[800].decks[0].src = "blob:other";',
            'delete result.samples[800].nodes[0].progress;',
            'result.samples[800].nodes[0].progress.supported = false;',
            'result.samples[800].nodes[0].progress.epoch = 0;',
            'result.samples[800].nodes[0].progress.url = "blob:other";',
            'result.samples[800].nodes[0].progress.changes = 1;',
            'result.samples[800].nodes[0].progress.sourceChanges = 0;',
            'result.samples[800].nodes[0].progress.lastForegroundChangeWall -= 100;',
            'result.samples[800].nodes[0].progress.foregroundSince = -1;',
            'result.samples[800].nodes[0].progress.currentGapMs = -1;',
            'result.samples[800].nodes[0].progress.lifetimeMaxGapMs = 0;',
            'result.samples[800].nodes[0].progress.mediaTime = null;',
            'result.progressSchema = 2;',
            'delete result.progressSchema;',
        ):
            with self.subTest(mutation=mutation):
                self.assert_refused(NATIVE_PROGRESS + mutation, 'observationCoverage')

    def test_one_native_stall_between_polls_is_tolerated_and_reported(self):
        # The running maximum stays latched at the stall for the rest of the run (and after its source is
        # gone); only the rise opens an episode, so the latched value must not condemn the run.
        for mutation in (
            'result.samples.slice(800).forEach(row => {row.progressSummary.maxGapMs = 2100;});',
            'result.samples.slice(500).forEach(row => {row.progressSummary.maxGapMs = 2100;});',
        ):
            with self.subTest(mutation=mutation):
                summary = classify(NATIVE_PROGRESS + mutation)
                self.assertTrue(summary['pass'], summary)
                self.assertEqual(summary['stalls'], {'episodes': 1, 'peakMs': 2100, 'tolerated': True})
                self.assertEqual(summary['progressCoverage']['nativeMaximumGapMs'], 2100)

    def test_a_stalled_run_that_never_recovers_or_stalls_repeatedly_still_fails(self):
        three = (
            'result.samples.slice(300).forEach(row => {row.progressSummary.maxGapMs = 2100;});\n'
            'result.samples.slice(600).forEach(row => {row.progressSummary.maxGapMs = 2200;});\n'
            'result.samples.slice(900).forEach(row => {row.progressSummary.maxGapMs = 2300;});')
        for mutation, episodes in (
            # One stall longer than the cap: the decoder stayed frozen.
            ('result.samples.slice(800).forEach(row => {row.progressSummary.maxGapMs = 4500;});', 1),
            # Growing without end, as a frozen decoder reports.
            ('result.samples.slice(800).forEach((row, index) => '
             '{row.progressSummary.maxGapMs = 2100 + index * 137;});', 1),
            # Three separate stalls, each recovered, each higher than the last.
            (three, 3),
        ):
            with self.subTest(mutation=mutation):
                summary = self.assert_refused(NATIVE_PROGRESS + mutation, 'decodedProgress')
                self.assertEqual(summary['verdict'], 'FAIL')
                self.assertEqual(summary['stalls']['episodes'], episodes)
                self.assertFalse(summary['stalls']['tolerated'])

    def test_recovered_stalls_on_separate_sources_each_count_below_the_session_maximum(self):
        def retired(count):
            entries = ',\n  '.join(
                "{schema: 1, supported: true, live: false, id: 'loop-1', deck: 0, url: 'blob:gone-%d', epoch: 1, "
                "changes: 5, sourceChanges: 5, mediaTime: 1, currentGapMs: 0, maxGapMs: 2100, lifetimeMaxGapMs: 2100}" % n
                for n in range(count))
            return ('result.samples.slice(800).forEach(row => {row.progressSummary.maxGapMs = 2100; '
                    'row.progressSummary.retired = [\n  ' + entries + '];});')
        two = classify(NATIVE_PROGRESS + retired(2))
        self.assertTrue(two['pass'], two)
        self.assertEqual(two['stalls']['episodes'], 2)
        three = self.assert_refused(NATIVE_PROGRESS + retired(3), 'decodedProgress')
        self.assertEqual(three['stalls']['episodes'], 3)

    def test_each_recovered_host_hold_of_one_resident_is_its_own_episode(self):
        def freeze(count):
            return '\n'.join(
                f'result.samples.slice({start}, {start + 21}).forEach(row => {{row.nodes[0].decoded = .5;}});'
                for start in (200, 450, 700, 950)[:count])
        two = classify(freeze(2))
        self.assertTrue(two['pass'], two)
        self.assertEqual(two['stalls']['episodes'], 2)
        three = self.assert_refused(freeze(3), 'decodedProgress')
        self.assertEqual(three['stalls']['episodes'], 3)

    def test_a_host_wide_hold_of_every_resident_at_once_is_one_episode(self):
        # The runner paused every decoder together (run 43614889899: four decks held about 2 s at one
        # wall time). That is one host event, not four decoder failures.
        def freeze_all(starts):
            return '\n'.join(
                f'result.samples.slice({start}, {start + 21}).forEach(row => '
                f'{{row.nodes.forEach(node => {{node.decoded = .5;}});}});' for start in starts)
        one = classify(freeze_all((200,)))
        self.assertTrue(one['pass'], one)
        self.assertEqual(one['stalls']['episodes'], 1)
        two = classify(freeze_all((200, 450)))
        self.assertTrue(two['pass'], two)
        self.assertEqual(two['stalls']['episodes'], 2)

    def test_repeated_host_wide_holds_and_a_frozen_decoder_still_fail(self):
        def freeze_all(starts):
            return '\n'.join(
                f'result.samples.slice({start}, {start + 21}).forEach(row => '
                f'{{row.nodes.forEach(node => {{node.decoded = .5;}});}});' for start in starts)
        three = self.assert_refused(freeze_all((200, 450, 700)), 'decodedProgress')
        self.assertEqual(three['stalls']['episodes'], 3)
        self.assertFalse(three['stalls']['tolerated'])
        frozen = self.assert_refused(
            'result.samples.slice(200).forEach(row => {row.nodes[0].decoded = .5;});', 'decodedProgress')
        self.assertFalse(frozen['stalls']['tolerated'])

    def test_two_recovered_stalls_pass(self):
        two = (
            'result.samples.slice(300).forEach(row => {row.progressSummary.maxGapMs = 2100;});\n'
            'result.samples.slice(700).forEach(row => {row.progressSummary.maxGapMs = 2600;});')
        summary = classify(NATIVE_PROGRESS + two)
        self.assertTrue(summary['pass'], summary)
        self.assertEqual(summary['stalls'], {'episodes': 2, 'peakMs': 2600, 'tolerated': True})

    def test_provisional_incoming_may_await_its_first_tracked_frame(self):
        summary = classify(NATIVE_PROGRESS + '''
const row = result.samples[800];
row.decks.push({id: 'loop-1', deck: 0, active: false, populated: true, paused: false,
  src: 'blob:incoming', currentSrc: 'blob:incoming',
  progress: {...row.nodes[0].progress, url: 'blob:incoming', epoch: 2, changes: 500,
    sourceChanges: 0, lastChangeWall: null, mediaTime: null, foregroundSince: row.wall}});
''')
        self.assertTrue(summary['pass'], summary)

    def test_hidden_global_pause_does_not_pass_a_sustained_run(self):
        self.assert_refused(NATIVE_PROGRESS + '''
result.samples.slice(800).forEach(row => {row.progressSummary.suspensionCount = 1;});
''', 'noUnexpectedPause')

    def test_trace_proves_recovery_within_original_deadline_after_late_host_poll(self):
        summary = classify_resources(TRACE_RECOVERY)
        self.assertTrue(summary['pass'], summary)
        frames = summary['resourceErrors']['recoveredReads'][0]['frames']
        self.assertEqual([frame['wall'] for frame in frames], [12200, 12400])
        self.assertEqual([frame['origin'] for frame in frames], ['callback-trace'] * 2)

    def test_recorded_prelude_trace_proves_same_source_read_recovery(self):
        summary = classify_resources(PRELUDE_TRACE_RECOVERY)
        self.assertTrue(summary['pass'], summary)
        frames = summary['resourceErrors']['recoveredReads'][0]['frames']
        self.assertEqual([frame['wall'] for frame in frames], [12200, 12400])
        self.assertEqual([frame['origin'] for frame in frames], ['callback-trace'] * 2)

    def test_prelude_recovery_rejects_wrong_late_or_invalid_source_evidence(self):
        for mutation in (
            "result.prelude.samples[0].decks[0].currentSrc = 'blob:other';",
            'callbackProof.trace[1].wall = 13200; callbackProof.lastChangeWall = 13200;',
            'callbackProof.trace[1].mediaTime = .6; callbackProof.mediaTime = .6;',
            'callbackProof.epoch = 0;',
            'callbackProof.supported = false;',
            'result.prelude.samples[0].decks[0].nativeError = {code: 3};',
            '''result.samples[0].decks = [{...result.prelude.samples[0].decks[0],
              progress: {...callbackProof, epoch: 2}}];''',
        ):
            with self.subTest(mutation=mutation):
                summary = classify_resources(PRELUDE_TRACE_RECOVERY + mutation)
                self.assertFalse(summary['pass'], summary)
                self.assertEqual(summary['resourceErrors']['recoveredReads'], [])

    def test_prelude_resource_samples_do_not_mutate_or_extend_sustained_analysis(self):
        program = FIXTURE + PRELUDE_SAMPLED_RECOVERY + r'''
const assert = require('node:assert/strict');
const samples = result.samples, before = JSON.stringify(result);
const summary = analyse(result);
assert.equal(result.samples, samples);
assert.equal(JSON.stringify(result), before);
process.stdout.write(JSON.stringify(summary));
'''
        completed = retry.run(['node', '-e', program, str(VERIFIER)], check=True,
                                   capture_output=True, text=True, timeout=15)
        summary = json.loads(completed.stdout)
        self.assertTrue(summary['pass'], summary)
        self.assertEqual(summary['samples'], 1300)
        frames = summary['resourceErrors']['recoveredReads'][0]['frames']
        self.assertEqual([frame['wall'] for frame in frames], [12180, 12320])
        self.assert_refused(PRELUDE_SAMPLED_RECOVERY + '''
result.samples.slice(800, 840).forEach(row => {row.nodes[0].decoded = .5;});
''', 'decodedProgress')
        self.assert_refused(PRELUDE_SAMPLED_RECOVERY + 'result.elapsedMs = 1000;', 'fullDuration')

    def test_prelude_readmission_cannot_be_hidden_by_retirement_classification(self):
        summary = classify_resources(RETIRED_BLOB + '''
result.prelude = {samples: [{wall: 12050, decks: [{active: true, populated: true,
  src: retiredUrl, currentSrc: retiredUrl}]}]};
''')
        self.assertFalse(summary['pass'], summary)
        self.assertEqual(summary['resourceErrors']['expectedRetirements'], [])

    def test_retired_bounded_trace_can_prove_same_source_recovery(self):
        summary = classify_resources(TRACE_RECOVERY + '''
result.samples[100].decks = [];
result.samples[100].progressSummary = {retired: [{...callbackProof,
  id: 'loop-1', deck: 0, live: false, retiredAt: 13000, nativeError: null}]};
''')
        self.assertTrue(summary['pass'], summary)

    def test_malformed_or_wrong_source_trace_cannot_explain_cancellation(self):
        for mutation in (
            'delete callbackProof.schema;',
            'callbackProof.supported = false;',
            'callbackProof.live = false;',
            'callbackProof.epoch = 0;',
            'callbackProof.sourceChanges = 0;',
            'callbackProof.changes = 101;',
            'callbackProof.lastChangeWall = 12000;',
            'callbackProof.trace[1].wall = 13200; callbackProof.lastChangeWall = 13200;',
            'callbackProof.trace[1].wall = 14200; callbackProof.lastChangeWall = 14200;',
            'callbackProof.trace[0].wall = -1;',
            'callbackProof.trace[1].mediaTime = .6;',
            'callbackProof.trace[1].changes = 101;',
            'callbackProof.trace.reverse();',
            'callbackProof.trace[0] = null;',
            'result.samples[100].progressSummary = {retired: [null]};',
            'callbackProof.trace = Array(129).fill(callbackProof.trace[0]);',
            'result.samples[100].decks[0].currentSrc = "blob:other";',
            'result.samples[100].decks[0].nativeError = {code: 3};',
            'result.samples[101].decks = [{...result.samples[100].decks[0], progress: {...callbackProof, epoch: 2}}];',
            'result.samples[101].decks = [{...result.samples[100].decks[0], progress: {...callbackProof, mediaTime: .9, trace: [{wall: 12250, mediaTime: .8, changes: 101}, {wall: 12400, mediaTime: .9, changes: 102}]}}];',
            'result.samples[101].progressSummary = {retired: [{...callbackProof, id: "loop-2", deck: 0, retiredAt: 14100}]};',
            'result.samples[100].decks = []; result.samples[100].progressSummary = {retired: [{...callbackProof, id: "loop-1", deck: 0, retiredAt: 12300}]};',
            'result.samples[100].decks = []; result.samples[100].progressSummary = {retired: [{...callbackProof, id: "loop-1", deck: 0, retiredAt: 13000, nativeError: {code: 3}}]};',
        ):
            with self.subTest(mutation=mutation):
                self.assert_refused(TRACE_RECOVERY + mutation, 'noErrors')

    def test_sampled_recovery_cannot_mix_current_schema_source_epochs(self):
        self.assert_refused(RECOVERED_BLOB + '''
result.progressSchema = 1;
for (const [n, index] of [87, 88].entries()) {
  const deck = result.samples[index].decks[0];
  deck.progress = {schema: 1, supported: true, live: true, url: recoveredUrl, epoch: n + 1,
    changes: 101 + n, sourceChanges: 1, lastChangeWall: result.samples[index].wall,
    mediaTime: deck.decoded, currentGapMs: 0, maxGapMs: 10, lifetimeMaxGapMs: 10};
}
''', 'noErrors')

    def test_early_readiness_failure_preserves_runtime_event_history(self):
        program = r'''
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const {sustained} = require(process.argv[1]);
(async () => {
  const out = fs.mkdtempSync(path.join(os.tmpdir(), 'webkit-early-history-'));
  try {
    const events = [{type: 'panel-start-failed', id: 'loop-4'}];
    const initialization = {ready: false, attempts: []};
    for (const historyAvailable of [true, false]) {
      let closed = false;
      const name = historyAvailable ? 'history' : 'missing-runtime';
      const page = {
        setDefaultTimeout() {}, on() {}, async goto() {},
        async evaluate(fn) {
          assert.equal(closed, false);
          if (fn.name === 'collectInitializationSnapshot') return initialization;
          const source = fn.toString();
          if (source.includes('performance.timeOrigin')) return 0;
          if (source.includes('canPlayType')) return {canPlayMp4: 'probably'};
          if (source.includes('runtime.events')) {
            if (!historyAvailable) throw new Error('runtime history unavailable');
            return {events, dropped: 3};
          }
          assert.fail('Unexpected page evaluation');
        },
        async waitForFunction() { throw new Error('ready timed out'); },
      };
      const browser = {
        version: () => 'fixture',
        async newContext() { return {async addInitScript() {}, async newPage() { return page; }}; },
        async close() { closed = true; },
      };
      await sustained({name: 'webkit', async launch() { return browser; }}, {},
        'http://localhost/', out, name, '');
      const result = JSON.parse(fs.readFileSync(path.join(out, `${name}.json`)));
      const journal = fs.readFileSync(path.join(out, `${name}.ndjson`), 'utf8').trim().split('\n').map(JSON.parse);
      assert.equal(closed, true);
      assert.match(result.failure, /ready timed out/);
      assert.equal(result.summary.pass, false);
      assert.deepEqual(result.initialization, initialization);
      assert.ok(journal.some(row => row.type === 'initialization-failure'));
      if (historyAvailable) {
        assert.deepEqual(result.events, events);
        assert.equal(result.droppedRuntimeEvents, 3);
        assert.deepEqual(journal.filter(row => ['events', 'event-history'].includes(row.type)), [
          {type: 'events', value: events}, {type: 'event-history', value: {dropped: 3}},
        ]);
      } else {
        assert.match(result.eventHistoryFailure, /runtime history unavailable/);
        assert.equal(result.events, undefined);
        assert.ok(!journal.some(row => row.type === 'events'));
      }
    }
  } finally { fs.rmSync(out, {recursive: true, force: true}); }
})().catch(error => {console.error(error); process.exitCode = 1;});
'''
        retry.run(['node', '-e', program, str(VERIFIER)], check=True, capture_output=True, text=True, timeout=15)

    def test_journal_bounds_records_and_propagates_backpressure_and_write_failures(self):
        program = r'''
const assert = require('node:assert/strict');
const {Writable} = require('node:stream');
const {proofJournal} = require(process.argv[1]);
(async () => {
  const records = [];
  const journal = proofJournal('', '', () => new Writable({highWaterMark: 1,
    write(chunk, _, callback) {setImmediate(() => {records.push(JSON.parse(chunk)); callback();});}}));
  await journal.append('sample', {wall: 1}); await journal.close();
  assert.deepEqual(records, [{type: 'sample', value: {wall: 1}}]);
  const failed = proofJournal('', '', () => new Writable({highWaterMark: 1,
    write(_, __, callback) {setImmediate(() => callback(new Error('disk full')));}}));
  await assert.rejects(failed.append('sample', {}), /disk full/);
  await assert.rejects(failed.append('sample', {}), /disk full/);
  await assert.rejects(failed.close(), /disk full/);
  const oversized = proofJournal('', '', () => new Writable({write(_, __, callback) {callback();}}));
  await assert.rejects(oversized.append('sample', 'x'.repeat(2 * 1024 * 1024)), /exceeds 2 MiB/);
  await oversized.close();
  const closeFailure = proofJournal('', '', () => new Writable({
    write(_, __, callback) {callback();}, final(callback) {callback(new Error('flush failed'));}}));
  await assert.rejects(closeFailure.close(), /flush failed/);
})().catch(error => {console.error(error); process.exitCode = 1;});
'''
        retry.run(['node', '-e', program, str(VERIFIER)], check=True, capture_output=True, text=True, timeout=15)

    def test_dense_prelude_metadata_is_bounded_and_reconstructs_all_raw_evidence(self):
        program = r'''
const assert = require('node:assert/strict');
const {Writable} = require('node:stream');
const {proofJournal, preludeJournalMetadata} = require(process.argv[1]);
const rows = Array.from({length: 40}, (_, index) => ({wall: 1000 + index * 137,
  incoming: {id: 'loop-3', deck: 1, item: 'clip', sha: 'pinned', callbacks: index + 3,
    progress: {url: 'blob:incoming', epoch: 2, sourceChanges: index + 3}}, tracePayload: 'x'.repeat(35000)}));
const prelude = {scope: 'fixture', samples: [{wall: 1}], before: {wall: 2},
  incomingObservations: rows, siblingOverlap: rows.slice(2)};
const before = JSON.stringify(prelude), legacy = {samples: prelude.samples.length,
  incomingObservations: rows, siblingOverlap: rows.slice(2)};
assert.ok(Buffer.byteLength(JSON.stringify(legacy)) > 2 * 1024 * 1024);
(async () => {
  const records = [], journal = proofJournal('', '', () => new Writable({write(chunk, _, done) {
    records.push(JSON.parse(chunk)); done(); }}));
  for (const row of rows) await journal.append('diagnostic-sibling-incoming', row);
  await journal.append('diagnostic-prelude', preludeJournalMetadata(prelude)); await journal.close();
  const metadata = records.at(-1).value, raw = records.slice(0, -1).map(record => record.value);
  assert.equal(metadata.incomingObservations.journalType, 'diagnostic-sibling-incoming');
  assert.equal(metadata.incomingObservations.count, 40);
  assert.equal(metadata.siblingOverlap.source, 'incomingObservations');
  assert.equal(metadata.siblingOverlap.count, 38);
  assert.deepEqual(raw, rows);
  assert.deepEqual(metadata.siblingOverlap.indices.map(index => raw[index]), prelude.siblingOverlap);
  assert.equal(metadata.samples, 1);assert.deepEqual(metadata.before, {wall: 2});
  assert.ok(Buffer.byteLength(JSON.stringify(records.at(-1))) < 10000);
  assert.equal(JSON.stringify(prelude), before);
  // The reference metadata must also work with deserialized final JSON.
  assert.deepEqual(preludeJournalMetadata(JSON.parse(before)), metadata);
})().catch(error => {console.error(error); process.exitCode = 1;});
'''
        retry.run(['node', '-e', program, str(VERIFIER)], check=True, capture_output=True, text=True, timeout=15)

    def test_prelude_metadata_rejects_unwitnessed_or_changed_source_rows(self):
        program = r'''
const assert = require('node:assert/strict');
const {preludeJournalMetadata} = require(process.argv[1]);
const row = {wall: 100, incoming: {id: 'loop-3', deck: 1, item: 'clip', sha: 'hash',
  callbacks: 4, progress: {url: 'blob:one', epoch: 2, sourceChanges: 3}}};
const prelude = {samples: [], incomingObservations: [row], siblingOverlap: [row]};
for (const change of [copy => {copy.incoming.progress.epoch++;}, copy => {copy.incoming.sha = 'other';},
  copy => {copy.incoming.callbacks++;}, copy => {copy.wall++;}, copy => {copy.extra = 'not in raw';}]) {
  const changed = structuredClone(row); change(changed);
  assert.throws(() => preludeJournalMetadata({...prelude, siblingOverlap: [changed]}), /witnessed|match/);
}
assert.throws(() => preludeJournalMetadata({...prelude, siblingOverlap: [row, row]}), /order|duplicate/);
assert.throws(() => preludeJournalMetadata({...prelude, incomingObservations: []}), /witnessed/);
const ordinary = {samples: [{wall: 1}], before: {wall: 2}, after: {wall: 3}};
assert.deepEqual(preludeJournalMetadata(ordinary), {samples: 1, before: {wall: 2}, after: {wall: 3}});
'''
        retry.run(['node', '-e', program, str(VERIFIER)], check=True, capture_output=True, text=True, timeout=15)

    def test_recorded_failure_after_completed_sampling_cannot_pass(self):
        self.assert_refused("result.failure = 'Screenshot failed after the browser closed';", 'noFailure')

    def test_missing_or_disappeared_residents_cannot_pass(self):
        for mutation in (
            'result.samples.forEach(row => row.nodes.pop());',
            'result.samples.slice(800).forEach(row => {row.nodes = []; row.populated = row.playing = 0;});',
            "result.samples.slice(800).forEach(row => {row.nodes[0].id = 'unexpected-slot';});",
        ):
            with self.subTest(mutation=mutation):
                self.assert_refused(mutation, 'validMedia')

    def test_rising_callback_count_does_not_hide_frozen_media(self):
        summary = self.assert_refused('''
result.samples.slice(800, 830).forEach(row => {
  row.nodes[0].current = row.nodes[0].decoded = .5;
});
''', 'jointProgress')
        self.assertFalse(summary['checks']['decodedProgress'])
        self.assertGreaterEqual(summary['longestJointHoldMs'], 2000)

    def test_advancing_current_time_does_not_hide_frozen_decoded_time(self):
        self.assert_refused('''
result.samples.slice(800, 830).forEach(row => {row.nodes[0].decoded = .5;});
''', 'decodedProgress')

    def test_unavailable_backend_is_distinct_from_a_stalled_player(self):
        program = FIXTURE + r'''
const assert = require('node:assert/strict');
const {
  collectInitializationSnapshot,
  playbackAvailability,
  unavailableInfrastructure,
  applyUnavailableInfrastructure,
} = require(process.argv[1]);
result.samples.forEach(row => row.nodes.forEach(node => {
  node.current = node.decoded = 0; node.callbacks = 0;
  node.nativeError = {code: 4, message: 'MEDIA_ERR_SRC_NOT_SUPPORTED'};
}));
result.mediaCapability = {canPlayMp4: '', mediaCapabilitiesSupported: false};
const unavailable = playbackAvailability(result);
assert.equal(unavailable.status, 'UNAVAILABLE');
assert.match(unavailable.message, /media backend unavailable/);
result.samples.forEach(row => row.nodes.forEach(node => {node.nativeError = null;}));
result.mediaCapability = {canPlayMp4: 'probably', mediaCapabilitiesSupported: false};
const stalled = playbackAvailability(result);
assert.equal(stalled.status, 'STALLED');
assert.equal(stalled.available, true);
result.samples = [];
result.completed = false;
result.failure = 'page.waitForFunction: Timeout 60000ms exceeded at ready';
const unknown = playbackAvailability(result);
assert.equal(unknown.status, 'UNKNOWN');
assert.equal(unknown.available, null);
assert.match(unknown.message, /not established/);
const verdict = analyse(result);
assert.equal(verdict.pass, false);
assert.equal(verdict.checks.noFailure, false);

// 1. All-code-4 runtime across active nodes and proofRetired -> UNAVAILABLE + infrastructureUnavailable=true.
const allRejectedRuntime = {
  lastFailure: 'Incoming clip could not be decoded',
  ready: false,
  // Production unloads rejected incoming decks, leaving empty runtime slots;
  // proofRetired is the evidence for the actual attempts.
  nodes: new Map([
    ['loop-1', {id: 'loop-1', phase: 'IDLE', active: null, media: null}],
    ['loop-2', {id: 'loop-2', phase: 'IDLE', active: null, media: null}],
  ]),
  proofRetired: [
    {id: 'loop-1', phase: 'RETIRED', nativeError: {code: 4, message: 'MEDIA_ERR_SRC_NOT_SUPPORTED'}},
    {id: 'loop-2', phase: 'RETIRED', nativeError: {code: 4, message: 'MEDIA_ERR_SRC_NOT_SUPPORTED'}},
  ],
};
result.initialization = collectInitializationSnapshot(allRejectedRuntime);
assert.equal(result.initialization.nativeAttempts.length, 2);
assert.equal(playbackAvailability(result).status, 'UNAVAILABLE');
assert.equal(unavailableInfrastructure(result), true);
// Playwright puts the timeout message and ready() frame on separate lines.
result.failure = 'page.waitForFunction: Timeout 60000ms exceeded.\n    at ready (/tmp/verify_webkit_sustained.js:900:14)';
assert.equal(unavailableInfrastructure(result), true);
result.errors.push('an unrelated page error');
assert.equal(unavailableInfrastructure(result), false);
result.errors.pop();

// 2. Mixed runtime (1 admitted active node with error: null + 1 retired code 4) -> STALLED, NOT UNAVAILABLE.
const mixedAdmittedRuntime = {
  lastFailure: 'Incoming clip could not be decoded',
  ready: false,
  nodes: new Map([['loop-1', {id: 'loop-1', phase: 'ACTIVE', active: {}, media: {error: null}}]]),
  proofRetired: [{id: 'loop-2', phase: 'RETIRED', nativeError: {code: 4, message: 'MEDIA_ERR_SRC_NOT_SUPPORTED'}}],
};
result.initialization = collectInitializationSnapshot(mixedAdmittedRuntime);
assert.equal(result.initialization.nativeAttempts.length, 2);
assert.equal(result.initialization.nativeAttempts[0].nativeError, null);
assert.equal(unavailableInfrastructure(result), false);
assert.equal(playbackAvailability(result).status, 'STALLED');

// 3. Mixed native errors (code 2 + code 4) -> NOT UNAVAILABLE.
const mixedErrorRuntime = {
  lastFailure: 'Incoming clip could not be decoded',
  ready: false,
  nodes: new Map([['loop-1', {id: 'loop-1', phase: 'ACTIVE', active: {}, media: {error: {code: 2, message: 'MEDIA_ERR_NETWORK'}}}]].map(x => x)),
  proofRetired: [{id: 'loop-2', phase: 'RETIRED', nativeError: {code: 4, message: 'MEDIA_ERR_SRC_NOT_SUPPORTED'}}],
};
result.initialization = collectInitializationSnapshot(mixedErrorRuntime);
assert.equal(result.initialization.nativeAttempts.length, 2);
assert.equal(unavailableInfrastructure(result), false);
assert.notEqual(playbackAvailability(result).status, 'UNAVAILABLE');

// 4. Zero-argument call reads globalThis.compositionRuntime (matching page.evaluate(collectInitializationSnapshot)).
globalThis.compositionRuntime = mixedAdmittedRuntime;
try {
  const zeroArg = collectInitializationSnapshot();
  assert.equal(zeroArg.nativeAttempts.length, 2);
  assert.equal(zeroArg.nativeAttempts[0].nativeError, null);
  assert.equal(zeroArg.nativeAttempts[1].nativeError.code, 4);
} finally {
  delete globalThis.compositionRuntime;
}

// 5. applyUnavailableInfrastructure keeps receipt.pass === false even when audio passes.
const receipt = {};
applyUnavailableInfrastructure(receipt, {pass: true}, {heldDiagnostic: true, seekDiagnostic: true});
assert.equal(receipt.pass, false);
assert.equal(receipt.infrastructure.status, 'UNAVAILABLE');
assert.equal(receipt.infrastructure.pass, false);
assert.equal(receipt.infrastructure.audioPass, true);
for (const key of ['controls', 'regimeCoverage', 'heldSources', 'seekCohort']) {
  assert.equal(receipt[key].pass, null);
  assert.equal(typeof receipt[key].notApplicable, 'string');
  assert.ok(receipt[key].notApplicable.length > 0);
}
'''
        retry.run(['node', '-e', program, str(VERIFIER)], check=True,
                  capture_output=True, text=True, timeout=15)

    def test_capability_probe_precedes_media_dependent_ready_wait(self):
        source = VERIFIER.read_text()
        navigation = source.index("await page.goto(result.requestedUrl")
        probe = source.index("result.mediaCapability = await page.evaluate", navigation)
        ready = source.index("await ready(page)", navigation)
        self.assertLess(probe, ready)

    def test_promoting_resident_and_observed_stalls_stay_red(self):
        program = FIXTURE + NATIVE_PROGRESS + r'''
const assert = require('node:assert/strict');
const {
  collectInitializationSnapshot,
  playbackAvailability,
  unavailableInfrastructure,
} = require(process.argv[1]);

// 1. In-flight promoting resident (active: null, promoting: {media: {error: null}}) next to a code-4 retired deck
// must stay STALLED and must never be misclassified as UNAVAILABLE.
const promotingRuntime = {
  lastFailure: 'Incoming clip could not be decoded',
  ready: false,
  nodes: new Map([
    ['loop-1', {id: 'loop-1', phase: 'PROMOTING', active: null, promoting: {media: {error: null}}, media: null}],
    ['loop-2', {id: 'loop-2', phase: 'IDLE', active: null, promoting: null, media: null}],
  ]),
  proofRetired: [
    {id: 'loop-2', phase: 'RETIRED', nativeError: {code: 4, message: 'MEDIA_ERR_SRC_NOT_SUPPORTED'}},
  ],
};
const promotingResult = {
  completed: false, samples: [], errors: [], httpErrors: [],
  requestFailures: [{url: 'blob:http://127.0.0.1/a'}],
  consoleErrors: [{url: 'blob:http://127.0.0.1/a'}],
  failure: 'page.waitForFunction: Timeout 60000ms exceeded.\n    at ready (verify_webkit_sustained.js:100:1)',
  mediaCapability: {canPlayMp4: 'probably', mediaCapabilitiesSupported: true},
  initialization: collectInitializationSnapshot(promotingRuntime),
};
assert.equal(promotingResult.initialization.nativeAttempts.length, 2);
assert.equal(promotingResult.initialization.nativeAttempts[0].nativeError, null);
assert.equal(unavailableInfrastructure(promotingResult), false);
assert.equal(playbackAvailability(promotingResult).status, 'STALLED');

// 2. Observed #368 ready() timeout with failed blob: requests and no native attempts -> UNKNOWN, not UNAVAILABLE.
const readyTimeoutResult = {
  completed: false, samples: [], coarse: [], events: [], errors: [], httpErrors: [],
  requestFailures: [{url: 'blob:http://127.0.0.1/b'}],
  consoleErrors: [],
  failure: 'page.waitForFunction: Timeout 60000ms exceeded.\n    at ready (verify_webkit_sustained.js:100:1)',
  mediaCapability: {canPlayMp4: 'probably', mediaCapabilitiesSupported: true},
  initialization: collectInitializationSnapshot({lastFailure: null, ready: false, nodes: new Map(), proofRetired: []}),
};
assert.equal(playbackAvailability(readyTimeoutResult).status, 'UNKNOWN');
assert.equal(unavailableInfrastructure(readyTimeoutResult), false);
assert.equal(analyse(readyTimeoutResult).pass, false);

// 3. Observed #368 seeded multi-second decoded hold (>4.2s) fails decodedProgress while availability is AVAILABLE.
const frozenWall = result.samples[800].wall;
const frozenTime = result.samples[800].nodes[0].decoded;
const frozenChanges = result.samples[800].nodes[0].progress.changes;
const frozenSourceChanges = result.samples[800].nodes[0].progress.sourceChanges;
result.samples.slice(800, 835).forEach((row, offset) => {
  const node = row.nodes[0];
  const gap = offset * 140;
  node.decoded = frozenTime;
  node.progress.mediaTime = frozenTime;
  node.progress.changes = frozenChanges;
  node.progress.sourceChanges = frozenSourceChanges;
  node.progress.lastChangeWall = frozenWall;
  node.progress.lastForegroundChangeWall = frozenWall;
  node.progress.currentGapMs = gap;
  node.progress.maxGapMs = Math.max(node.progress.maxGapMs, gap);
  node.progress.lifetimeMaxGapMs = Math.max(node.progress.lifetimeMaxGapMs, gap);
  row.progressSummary.maxGapMs = Math.max(row.progressSummary.maxGapMs, gap);
});
const stalledVerdict = analyse(result);
assert.equal(stalledVerdict.pass, false);
assert.equal(stalledVerdict.verdict, 'FAIL');
assert.equal(stalledVerdict.checks.decodedProgress, false);
assert.equal(stalledVerdict.availability.status, 'AVAILABLE');
assert.equal(unavailableInfrastructure(result), false);
'''
        retry.run(['node', '-e', program, str(VERIFIER)], check=True,
                  capture_output=True, text=True, timeout=15)

    def test_rest_boundary_does_not_reset_a_continuous_frame_hold(self):
        summary = self.assert_refused('''
result.samples.slice(800, 830).forEach((row, index) => {
  const node = row.nodes[0];
  node.current = node.decoded = .5;
  node.resting = index < 15;
  node.phase = node.resting ? 'RESTING' : 'ACTIVE';
});
''', 'decodedProgress')
        self.assertGreaterEqual(summary['longestDecodedHoldMs'], 4000)
        self.assertLess(summary['longestRestingDecodedHoldMs'], 2000)

    def test_resting_residents_must_continue_presenting_frames(self):
        for mutation in (
            'node.current = node.decoded = .5;',
            'node.decoded = .5;',
            'node.paused = true;',
        ):
            with self.subTest(mutation=mutation):
                self.assert_refused('''
result.samples.slice(800, 830).forEach(row => {
  const node = row.nodes[0]; node.resting = true; node.phase = 'RESTING';
''' + mutation + '\n});', 'restingProgress')

    def test_one_recovered_resting_hold_is_a_tolerated_stall_like_an_active_one(self):
        # Run 43744264084: one 2.3 s native gap on a resting loop failed only restingProgress, although the same stall
        # on an active resident is tolerated and reported as one episode.
        rest = '''
result.samples.slice(790, 930).forEach(row => {row.nodes[0].resting = true; row.nodes[0].phase = 'RESTING';});
for (const [from, to] of %s) result.samples.slice(from, to).forEach(row => {
  row.nodes[0].current = row.nodes[0].decoded = .5;
%s});
'''
        one = classify(rest % ('[[800, 817]]', ''))
        self.assertTrue(one['pass'], one)
        self.assertTrue(one['checks']['restingProgress'])
        self.assertEqual(one['stalls'], {'episodes': 1, 'peakMs': one['longestRestingDecodedHoldMs'], 'tolerated': True})
        self.assertGreaterEqual(one['longestRestingDecodedHoldMs'], 2000)
        self.assertLess(one['longestRestingDecodedHoldMs'], 4000)
        # A resting pause is never excused, repeated holds exceed the episode bound, a hold at the cap fails.
        paused = self.assert_refused(rest % ('[[800, 817]]', 'row.nodes[0].paused = true;\n'), 'restingProgress')
        self.assertGreater(paused['restingPaused'], 0)
        three = self.assert_refused(rest % ('[[800, 817], [850, 867], [900, 917]]', ''), 'restingProgress')
        self.assertEqual(three['stalls']['episodes'], 3)
        self.assert_refused(rest % ('[[800, 830]]', ''), 'restingProgress')

    def test_healthy_moving_resting_resident_passes(self):
        summary = classify('''
result.samples.slice(800, 900).forEach(row => {
  row.nodes[0].resting = true; row.nodes[0].phase = 'RESTING';
});
''')
        self.assertTrue(summary['pass'], summary)
        self.assertEqual(summary['restingSamples'], 100)
        self.assertEqual(summary['maxResting'], 1)

    def test_runtime_failure_toast_or_event_cannot_pass(self):
        for mutation in (
            "result.samples[900].lastFailure = 'Incoming clip could not be decoded';",
            "result.events.push({type: 'media-failure', message: 'Incoming clip could not be decoded'});",
            "result.events.push({type: 'observer-failure'});",
        ):
            with self.subTest(mutation=mutation):
                self.assert_refused(mutation, 'noErrors')

    def test_structured_console_error_cannot_pass(self):
        self.assert_refused('''
result.consoleErrors.push({message: 'Native media error', phase: 'sustained',
  epochMs: 1794096000000, wall: 120000, location: {url: 'blob:failed-source', lineNumber: 0}});
''', 'noErrors')

    def test_failed_requests_cannot_pass_including_cleanup(self):
        for phase in ('navigation', 'sustained', 'closing'):
            with self.subTest(phase=phase):
                self.assert_refused('''
result.requestFailures = [{url: 'blob:failed-source', method: 'GET', resourceType: 'media',
  failure: {errorText: 'Native resource load failed'}, phase: ''' + json.dumps(phase) + '''}];
''', 'noErrors')


if __name__ == '__main__':
    unittest.main()
