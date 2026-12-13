/* Controlled native seek comparison only; never loaded by Studio or deployed. */
'use strict';
const crypto = require('node:crypto');
const {libraryClips} = require('./browser.studio.js');
const {observeSources} = require('./verify_webkit_held_sources.js');
const TARGETS = Object.freeze([
  {id: '2f949d8676d1', role: 'peer-1', slot: 'loop-1',
    sha256: 'be02c454b4943a7a33e8bfee57676e2974993a9ee1eba0d2318e195f97f11ae5',
    forwardSha256: '2f949d8676d16e63c5ccfdefd8b14ac5a5d64ccf87b4bfd5c3d963d8790850e3'},
  {id: 'efe8ffd8c723', role: 'peer-2', slot: 'loop-2',
    sha256: 'c370593f8071e82e45ce0028f84145b6a2c3d9dcca6fda0fac2e92511da42524',
    forwardSha256: 'efe8ffd8c723d3d017277a4aa7f4e9276094923c303eb60568046ef8e7f78398'},
  {id: '3ffa0d345ed1', role: 'sibling-resident', slot: 'loop-3',
    sha256: 'bd3b97fa7cf2a862045351d10ea62f1ac57041a3667487193c820f72e707a7bf',
    forwardSha256: '3ffa0d345ed119ffeded791c3d56c0925eae9de78b21f81d747bbfdd7ac0d838'},
  {id: '8356ed30a9fe', role: 'target', slot: 'loop-4',
    sha256: 'ec1f432fed9b3edcd83645f1269f7ea017579eed023e25a57ff841f017be4f0e',
    forwardSha256: '8356ed30a9fef07ef798b2d441cfccc4bf1615f92eb86caa39ccb943b3f0c5fb'},
  {id: '443fbc2c885a', role: 'predecessor', slot: 'loop-4',
    sha256: '714ec3a120ab952fd1625d83a0d52ec135e662178a3c71014475c10a5e1adce0',
    forwardSha256: '443fbc2c885a4a1ea24190ff7e73c56fee41b7a45ded92ef541c1de82ff9949a'},
  {id: '99835e485b6e', role: 'sibling-incoming', slot: 'loop-3',
    sha256: 'b120224722b97fa2686fd00c70dae0d75350a777fee4e94d0644505ba14da0f6',
    forwardSha256: '99835e485b6ec37131ca24ae8d29532f555123fb70480da03873b5ccf2333700'},
]);
const ORIGIN = Object.freeze({run: '42444130199', artifact: '13602957458',
  artifactSha256: '3eae6b8870706e0f5719f829af7108512e639aa10a83c7bb3baa73d3543ae522',
  head: '373e3870a82421ff99a1a3add283ddbece785697', sample: 'fresh.json',
  lastDecodedWall: 95119, attemptWall: 95754, nextDecodedWall: 98340, recoveredWall: 99080,
  cohortObservationWall: 95733, maxCriticalSampleGapMs: 335,
  sourceManifestSha256: '030d6446b3a57ea003ec056fdb7ed3e553c10f184b477346822eec5b4f9ca401',
  libraryUrl: 'https://75cafe28.loop-compositor-studio.pages.dev/library/'});
const ROLES = ['peer-1', 'peer-2', 'sibling-resident', 'target', 'predecessor', 'sibling-incoming'];
const SLOTS = ['loop-1', 'loop-2', 'loop-3', 'loop-4', 'loop-4', 'loop-3'];
const RAW_CHECKS = ['completed', 'noFailure', 'fullDuration', 'enoughSamples', 'observationCoverage',
  'jointProgress', 'decodedProgress', 'restingProgress', 'decodeBudget', 'validMedia',
  'noUnexpectedPause', 'succession', 'nativeWraps', 'noErrors'];
const COVERAGE_CHECKS = ['initialSet', 'targetSet', 'targetIsolation', 'siblingSet', 'siblingIsolation',
  'siblingIncomingOverlap', 'preludeResources', 'preludeNativeProgress', 'allSourcesDecodedAndWrapped',
  'finalSourcesSustained', 'heldComposition', 'strategiesMatch'];
const MIN_OVERLAP_SPAN_MS = 2 * 137;
const RESCUE_POLICY = Object.freeze({enabled: true, graceSimSec: .2, maximumFadeSec: .2, fadeSec: .2});
// A rescue still in flight when capture ends has no terminal receipt. Its lifetime is bounded by the product's own stage
// deadlines (browser.live.js replacePrepared; options.primeTimeoutMs/progressTimeoutMs are never overridden by the
// studio): priming 10,000 ms (primeTimeoutMs), freshness watch 800 ms (watchHandoff budget, min(800, progressTimeoutMs
// 2,000)), fade at most maximumFadeSec, promoted frames min(primeTimeoutMs, progressTimeoutMs) = 2,000 ms. A rescue queued
// longer than this before the final observation must have ended, so a missing terminal is a lost or duplicated lifecycle.
const RESCUE_INFLIGHT_MAX_MS = 10000 + 800 + RESCUE_POLICY.maximumFadeSec * 1000 + 2000;
const assert = (condition, message) => { if (!condition) throw new Error(message); };
const digest = bytes => crypto.createHash('sha256').update(bytes).digest('hex');

function buildManifest(original, readAsset, targets = TARGETS) {
  assert(libraryClips(original), 'Original library manifest failed the Studio schema gate');
  assert(targets.length === 6 && new Set(targets.map(target => target.id)).size === 6 &&
    ROLES.every((role, index) => targets.filter(target => target.role === role && target.slot === SLOTS[index]).length === 1),
  'Controlled seek cohort requires six distinct sources with fixed roles and slots');
  const clips = targets.map(target => {
    const clip = original.clips.find(entry => entry.id === target.id);
    assert(clip?.variants?.boomerang, 'Controlled seek source missing: ' + target.id);
    for (const [asset, expected] of [[clip, target.forwardSha256], [clip.variants.boomerang, target.sha256]]) {
      const bytes = readAsset(asset.file);
      assert(bytes.length === asset.bytes && digest(bytes) === expected, 'Controlled seek asset hash/size mismatch: ' + asset.file);
    }
    return clip;
  });
  const manifest = {...original, clips}, normalized = libraryClips(manifest);
  assert(normalized?.length === 6, 'Controlled seek subset failed the Studio schema gate');
  const initial = ['peer-1', 'peer-2', 'sibling-resident', 'predecessor'];
  const mix = initial.map(role => normalized.findIndex(clip => clip.id === targets.find(target => target.role === role).id));
  return {manifest, targets: targets.map(target => {
    const clip = clips.find(entry => entry.id === target.id);
    return {...target, file: clip.variants.boomerang.file, publishedUrl: ORIGIN.libraryUrl + clip.variants.boomerang.file};
  }), query: `?seed=528316659&mix=s${mix.join('.')}&evolve=0&loop=boomerang&proof=1`};
}

function controlledVerdict(raw, sourceCoverage) {
  const checks = Object.fromEntries(Object.entries(raw?.checks || {}).filter(([key]) => key !== 'succession'));
  const validRaw = RAW_CHECKS.every(key => typeof raw?.checks?.[key] === 'boolean');
  if (!validRaw) checks.rawCheckSchema = false;
  checks.sourceCoverage = sourceCoverage?.pass === true &&
    COVERAGE_CHECKS.every(key => sourceCoverage.checks?.[key] === true) &&
    Object.values(sourceCoverage.checks).every(value => value === true);
  const pass = Object.values(checks).every(value => value === true);
  return {pass, verdict: pass ? 'PASS' : 'FAIL', checks, sourceCoverage,
    rawVerdict: raw?.verdict, notApplicable: {
      succession: 'Fixed controlled cohort; natural succession is required by the original phases.'}};
}

function cohortIdentity(node) {
  const progress = node?.progress;
  if (typeof node?.id !== 'string' || typeof node.item !== 'string' ||
      !/^[a-f0-9]{64}$/.test(node.sha || '') || ![0, 1].includes(node.deck) ||
      !Number.isFinite(node.birth) || node.birth < 0 ||
      typeof progress?.url !== 'string' || !progress.url.startsWith('blob:') ||
      !Number.isSafeInteger(progress.epoch) || progress.epoch < 1) return null;
  return JSON.stringify([node.id, node.item, node.sha, node.deck, node.birth, progress.url, progress.epoch]);
}

function cohortSet(row, selected) {
  return Boolean(Array.isArray(row?.nodes) && row.nodes.length === 4 &&
    new Set(row.nodes.map(node => node.id)).size === 4 && selected.every(target => {
      const node = row.nodes.find(candidate => candidate.id === target.slot);
      return node?.item === target.id && node.sha === target.sha256 && cohortIdentity(node) !== null;
    }));
}

// Version 1 observes the production recovery chain in both arms. A physical
// identity change requires source-owned receipts AND independent native frames;
// neither a logical item match nor a reported commit can authorize it alone.
function rescueAudit(result, targets) {
  const report = {pass: false, contract: result?.cohortOptions?.recoveryChain ?? null,
    complete: false, receipts: [], bridges: [], inFlight: [], issues: []};
  const rows = [...(result?.prelude?.samples || []), ...(result?.samples || [])];
  if (report.contract === null) {
    const partial = [result?.cohortOptions, result?.prelude?.strategyStart, result?.strategyFinal]
      .some(value => value && ['recoveryChain', 'standbyRescue', 'rescuePolicy'].some(key => Object.hasOwn(value, key))) ||
      rows.some(row => Object.hasOwn(row.progressSummary || {}, 'nativeLoopRescue'));
    report.pass = report.complete = !partial;
    if (partial) report.issues.push('partial recovery chain protocol cannot use legacy checks');
    return report; // Archived protocols retain exact physical isolation.
  }
  const fail = reason => { if (!report.issues.includes(reason)) report.issues.push(reason); };
  const timestamp = value => Number.isFinite(value) && value >= 0;
  const counts = {queued: 'native-loop-rescue-queued', started: 'native-loop-rescue-started',
    committed: 'native-loop-rescue-committed', cancelled: 'native-loop-rescue-cancelled',
    deferred: 'native-loop-rescue-deferred'};
  const events = new Map(), guards = new Map();
  const attemptKey = event => JSON.stringify([event.id, event.url, event.sourceEpoch, event.attemptedAt]);
  const sourceKey = (id, deck, url, epoch) => JSON.stringify([id, deck, url, epoch]);
  const assignedAt = result?.prelude?.strategyStart?.assignedAt;
  const strategy = result?.cohortOptions?.pauseBeforeSeek === false ? 'seek-play' : 'pause-seek-play';
  if (report.contract !== 1 || result.cohortOptions.standbyRescue !== true ||
      result.prelude?.strategyStart?.standbyRescue !== true || result.strategyFinal?.standbyRescue !== true ||
      !timestamp(assignedAt)) fail('recovery chain strategy missing or disabled');
  if (![result.cohortOptions.rescuePolicy, result.prelude?.strategyStart?.rescuePolicy, result.strategyFinal?.rescuePolicy]
      .every(policy => policy && Object.entries(RESCUE_POLICY).every(([key, value]) => policy[key] === value)))
    fail('recovery chain policy missing or changed');
  let previous;
  for (const row of rows) {
    const summary = row.progressSummary?.nativeLoopRescue;
    if (!summary || !Array.isArray(summary.receipts) || summary.receipts.length > 16 ||
        ![...Object.keys(counts), 'dropped'].every(key => Number.isSafeInteger(summary[key]) && summary[key] >= 0 &&
          (!previous || summary[key] >= previous[key]))) { fail('missing or regressed rescue counters'); continue; }
    previous = summary;
    for (const event of summary.receipts) {
      if (!event) { fail('invalid rescue receipt'); continue; }
      const key = JSON.stringify([event.type, event.id, event.url, event.sourceEpoch, event.wall]);
      if (!Object.values(counts).includes(event.type) || ![event.wall, event.time, event.attemptedAt].every(timestamp) ||
          event.time < event.attemptedAt ||
          event.wall < assignedAt || event.wall > row.wall ||
          (events.has(key) && JSON.stringify(events.get(key)) !== JSON.stringify(event))) fail('invalid rescue receipt');
      events.set(key, event);
    }
    for (const event of row.progressSummary?.nativeLoopSeek?.receipts || []) {
      if (!event) { fail('invalid seek receipt'); continue; }
      const key = JSON.stringify([event.type, event.id, event.url, event.sourceEpoch, event.wall]);
      if (![event.wall, event.time].every(timestamp) || event.wall > row.wall ||
          (['native-loop-seek-recovered', 'native-loop-seek-interrupted'].includes(event.type) &&
            (!timestamp(event.attemptedAt) || event.time < event.attemptedAt)) ||
          (guards.has(key) && JSON.stringify(guards.get(key)) !== JSON.stringify(event))) fail('invalid seek receipt');
      guards.set(key, event);
    }
  }
  report.receipts = [...events.values()].sort((a, b) => a.wall - b.wall);
  report.complete = Boolean(previous && Object.entries(counts).every(([counter, type]) =>
    previous[counter] === report.receipts.filter(event => event.type === type).length));
  if (!report.complete) fail('rescue receipt history incomplete');
  const groups = new Map();
  for (const event of report.receipts) {
    const key = attemptKey(event), group = groups.get(key) || [];
    group.push(event); groups.set(key, group);
  }
  const ownedNode = (event, node, successor = false) => node.id === event.id && node.item === event.item &&
    node.sha === event.sha256 && node.birth === event.birth && node.deck === (successor ? event.successorDeck : event.deck) &&
    node.progress?.url === (successor ? event.successorUrl : event.url) &&
    node.progress?.epoch === (successor ? event.successorEpoch : event.sourceEpoch) && cohortIdentity(node) !== null;
  for (const group of groups.values()) {
    const queued = group.filter(event => event.type === counts.queued), started = group.filter(event => event.type === counts.started);
    const terminal = group.filter(event => [counts.committed, counts.cancelled, counts.deferred].includes(event.type));
    const first = queued[0], last = rows.at(-1);
    // No terminal is acceptable only for a rescue queued shortly before the final observation (see RESCUE_INFLIGHT_MAX_MS).
    const inFlight = Boolean(!terminal.length && first && timestamp(last?.wall) && last.wall >= first.wall &&
      last.wall - first.wall <= RESCUE_INFLIGHT_MAX_MS);
    const end = inFlight ? {wall: last.wall} : terminal[0];
    if (queued.length !== 1 || started.length > 1 || (terminal.length !== 1 && !inFlight) || !first || !end ||
        end.wall < first.wall || group.some((event, index) => index > 0 && event.time < group[index - 1].time) ||
        (started.length && (started[0].wall < first.wall || started[0].wall > end.wall))) {
      fail('rescue lifecycle incomplete or duplicated'); continue;
    }
    const target = targets.find(target => target.id === first.item && target.slot === first.id && target.sha256 === first.sha256);
    // The guard may share the queue's millisecond: overlapped preparation
    // starts the rescue with the seek attempt itself (issue 698).
    const guard = [...guards.values()].find(event => event.type === 'native-loop-seek-recovery' &&
      event.id === first.id && event.url === first.url && event.sourceEpoch === first.sourceEpoch &&
      timestamp(event.time) && timestamp(first.attemptedAt) && event.time === first.attemptedAt &&
      event.strategy === strategy && event.wall >= assignedAt && event.wall <= first.wall);
    const owner = rows.filter(row => row.wall <= first.wall).at(-1)?.nodes?.find(node => ownedNode(first, node));
    if (!target || !guard || !owner || group.some(event => event.strategy !== strategy ||
        !['id', 'url', 'sourceEpoch', 'deck', 'attemptedAt', 'item', 'sha256', 'birth']
          .every(key => event[key] === first[key]))) { fail('rescue lacks exact predecessor guard ownership'); continue; }
    const seekTerminals = [...guards.values()].filter(event =>
      ['native-loop-seek-recovered', 'native-loop-seek-interrupted'].includes(event.type) &&
      attemptKey(event) === attemptKey(first) && event.wall <= end.wall);
    if (seekTerminals.some(event => event.wall < first.wall)) {
      fail('rescue guard ended before queue'); continue;
    }
    if (inFlight) {
      // Any seek terminal of this attempt would have cancelled the rescue with its own receipt.
      if (seekTerminals.length) { fail('rescue guard ended before verified promotion'); continue; }
      report.inFlight.push({id: first.id, url: first.url, queuedAt: first.wall, startedAt: started[0]?.wall ?? null,
        observedUntil: last.wall, ageMs: last.wall - first.wall});
      continue;
    }
    if (end.type !== counts.committed) continue;
    const positive = value => Number.isSafeInteger(value) && value >= 2;
    if (started.length !== 1 || ![0, 1].includes(end.successorDeck) || end.successorDeck === first.deck ||
        typeof end.successorUrl !== 'string' || !end.successorUrl.startsWith('blob:') || end.successorUrl === first.url ||
        !Number.isSafeInteger(end.successorEpoch) || end.successorEpoch < 1 ||
        ![end.freshAfterWall, end.admissionLastWall, end.promotionAfterWall, end.promotionLastWall].every(Number.isFinite) ||
        end.freshAfterWall < started[0].wall || end.admissionLastWall <= end.freshAfterWall ||
        end.promotionAfterWall < end.admissionLastWall || end.promotionLastWall <= end.promotionAfterWall || end.promotionLastWall > end.wall ||
        ![end.freshAfterChanges, end.promotionAfterChanges].every(value => Number.isSafeInteger(value) && value >= 0) ||
        !positive(end.admissionChanges) || !positive(end.promotionChanges) ||
        end.admissionSeeking !== false || end.promotionSeeking !== false ||
        ![end.admissionDecoded, end.promotionDecoded].every(value => Number.isFinite(value) && value >= 0)) {
      fail('rescue admission or promotion receipt invalid'); continue;
    }
    const successor = rows.filter(row => row.wall >= end.wall).flatMap(row => row.nodes || []).find(node => ownedNode(end, node, true));
    const ownRetirement = event => event.type === 'native-loop-seek-interrupted' && event.strategy === strategy &&
      event.reason === 'retired' && event.wall >= end.promotionLastWall && event.wall <= end.wall;
    const interrupted = seekTerminals.some(ownRetirement);
    if (seekTerminals.some(event => !ownRetirement(event))) {
      fail('rescue guard ended before verified promotion'); continue;
    }
    if (!successor || !interrupted || rows.some(row => row.wall < end.wall && (row.nodes || []).some(node =>
      node.progress?.url === end.successorUrl))) { fail('rescue promotion lacks observed ownership or retirement'); continue; }
    const expected = sourceKey(end.id, end.successorDeck, end.successorUrl, end.successorEpoch);
    const points = new Map(); let invalid = false;
    const frozenFields = ['schema', 'supported', 'url', 'epoch', 'live', 'changes', 'sourceChanges',
      'lastChangeWall', 'mediaTime', 'foreground', 'running', 'foregroundSince', 'lastForegroundChangeWall',
      'maxGapMs', 'currentGapMs', 'lifetimeMaxGapMs'];
    const retirements = [];
    for (const row of rows) for (const retired of row.progressSummary?.retired || []) {
      if (retired?.url !== end.successorUrl) continue;
      const last = Array.isArray(retired.trace) ? retired.trace.at(-1) : null;
      if (sourceKey(retired.id, retired.deck, retired.url, retired.epoch) !== expected ||
          retired.schema !== 1 || retired.supported !== true || retired.live !== false || retired.nativeError !== null ||
          retired.foreground !== false || retired.running !== false || retired.currentGapMs !== 0 ||
          ![retired.retiredAt, retired.lastChangeWall, retired.foregroundSince, retired.lastForegroundChangeWall].every(timestamp) ||
          retired.retiredAt < end.wall || retired.retiredAt > row.wall || retired.lastChangeWall > retired.retiredAt ||
          retired.foregroundSince > retired.lastForegroundChangeWall || retired.lastForegroundChangeWall > retired.retiredAt ||
          !Number.isSafeInteger(retired.sourceChanges) || retired.sourceChanges < 1 ||
          !Number.isSafeInteger(retired.changes) || retired.changes < retired.sourceChanges ||
          !Number.isFinite(retired.mediaTime) || retired.mediaTime < 0 ||
          ![retired.maxGapMs, retired.lifetimeMaxGapMs].every(timestamp) || retired.lifetimeMaxGapMs < retired.maxGapMs ||
          !Array.isArray(retired.trace) || !last || last.wall !== retired.lastChangeWall ||
          last.changes !== retired.changes || last.mediaTime !== retired.mediaTime ||
          (retirements.length && (retired.retiredAt !== retirements[0].retiredAt ||
            frozenFields.some(key => retired[key] !== retirements[0][key]) ||
            JSON.stringify(retired.trace) !== JSON.stringify(retirements[0].trace)))) invalid = true;
      else if (!retirements.length) retirements.push(retired);
    }
    const inspect = (progress, id, deck, capturedAt, nativeError) => {
      if (progress?.url !== end.successorUrl) return;
      if (sourceKey(id, deck, progress.url, progress.epoch) !== expected || nativeError ||
          progress.schema !== 1 || progress.supported !== true ||
          !Number.isSafeInteger(progress.changes) || !Number.isSafeInteger(progress.sourceChanges) ||
          progress.sourceChanges < 0 || progress.changes < progress.sourceChanges ||
          (progress.foregroundSince != null && (!timestamp(progress.foregroundSince) ||
            progress.foregroundSince < end.admissionLastWall))) { invalid = true; return; }
      if (!Array.isArray(progress.trace)) return;
      if (progress.trace.length > 128 || progress.trace.length > progress.sourceChanges) { invalid = true; return; }
      let prior;
      for (const point of progress.trace) {
        const local = point.changes - (progress.changes - progress.sourceChanges);
        const old = points.get(point.changes);
        if (!Number.isFinite(point.wall) || point.wall > capturedAt || !Number.isFinite(point.mediaTime) || point.mediaTime < 0 ||
            !Number.isSafeInteger(local) || local < 1 || local > progress.sourceChanges ||
            (prior && (point.wall <= prior.wall || point.changes <= prior.changes || point.mediaTime === prior.mediaTime)) ||
            (old && (old.wall !== point.wall || old.mediaTime !== point.mediaTime || old.local !== local))) invalid = true;
        points.set(point.changes, {...point, local}); prior = point;
      }
    };
    for (const row of rows) {
      for (const deck of row.decks || []) if (deck.progress?.url === end.successorUrl) {
        // Trace summaries may deliver this proof after the first empty-deck
        // poll. The actual retirement must already precede that poll. Validate
        // the frozen source again, retaining its native frames and gap maxima.
        const retired = retirements.find(proof => proof.retiredAt <= row.wall);
        if (retired) {
          if (deck.id !== retired.id || deck.deck !== retired.deck || deck.active !== false || deck.populated !== false ||
              deck.src !== '' || (deck.currentSrc !== '' && deck.currentSrc !== retired.url) || deck.paused !== true ||
              deck.seeking !== false || deck.ready !== 0 || deck.weight !== 0 || deck.nativeError !== null ||
              frozenFields.some(key => deck.progress[key] !== retired[key]) ||
              (deck.progress.trace !== undefined && JSON.stringify(deck.progress.trace) !== JSON.stringify(retired.trace))) invalid = true;
          continue;
        }
        if (deck.src !== end.successorUrl || (deck.currentSrc !== '' && deck.currentSrc !== end.successorUrl)) invalid = true;
        // Polling need not catch a short hidden phase. Any observed successor
        // before its independently checked admission must still be invisible.
        if (row.wall < end.admissionLastWall && (deck.active !== false || deck.weight !== 0 ||
            deck.progress.foreground !== false || deck.progress.running !== false ||
            deck.progress.foregroundSince !== null || deck.progress.lastForegroundChangeWall !== null ||
            deck.progress.currentGapMs !== 0 || deck.progress.maxGapMs !== 0)) invalid = true;
        inspect(deck.progress, deck.id, deck.deck, row.wall, deck.nativeError);
      }
    }
    for (const retired of retirements)
      inspect(retired, retired.id, retired.deck, retired.retiredAt, retired.nativeError);
    const frames = [...points.values()].sort((a, b) => a.wall - b.wall);
    const witness = (wall, changes, lastWall, decoded) => {
      const fresh = frames.filter(point => point.wall > wall && point.wall <= lastWall && point.local > changes);
      return fresh.length >= 2 && fresh.some((point, index) => index > 0 && point.wall > fresh[index - 1].wall &&
        point.mediaTime !== fresh[index - 1].mediaTime) && fresh.at(-1).mediaTime === decoded ? fresh : null;
    };
    const admission = witness(end.freshAfterWall, end.freshAfterChanges, end.admissionLastWall, end.admissionDecoded);
    const promotion = witness(end.promotionAfterWall, end.promotionAfterChanges, end.promotionLastWall, end.promotionDecoded);
    if (invalid || !admission || !promotion) { fail('rescue lacks independent fresh native frame witnesses'); continue; }
    report.bridges.push({id: end.id, wall: end.wall, from: cohortIdentity(owner), to: cohortIdentity(successor),
      receipt: end, admission, promotion});
  }
  report.pass = report.issues.length === 0;
  if (!report.pass) report.bridges = [];
  return report;
}

function cohortPeersStable(before, after, slots, bridges = []) {
  return Boolean(Array.isArray(before?.nodes) && Array.isArray(after?.nodes) && slots.every(slot => {
    let a = cohortIdentity(before.nodes.find(node => node.id === slot));
    const b = cohortIdentity(after.nodes.find(node => node.id === slot));
    for (const bridge of bridges) if (bridge.id === slot && bridge.wall > before.wall && bridge.wall <= after.wall) {
      if (bridge.from !== a) return false;
      a = bridge.to;
    }
    return a !== null && a === b;
  }));
}

function claimedIsolation(observation, before, after, slots, bridges) {
  return observation?.peersStable === true || (observation?.logicalPeersStable === true &&
    bridges.some(bridge => slots.includes(bridge.id) && bridge.wall > before?.wall && bridge.wall <= after?.wall));
}

function cohortResources(row) {
  const bounded = (value, max) => Number.isSafeInteger(value) && value >= 0 && value <= max;
  return row?.foregroundLimit === 4 && Array.isArray(row.nodes) && row.nodes.length === 4 &&
    new Set(row.nodes.map(node => node.id)).size === 4 &&
    bounded(row.populated, 5) && bounded(row.playing, row.populated) &&
    bounded(row.standbys, 1) && bounded(row.maxStandbys, 1) && row.standbys <= row.maxStandbys;
}

function cohortNativeProgress(row) {
  const summary = row?.progressSummary;
  return Number.isFinite(row?.wall) && row.wall >= 0 && row.running === true &&
    row.hidden === false && row.audioState === 'running' &&
    summary?.schema === 1 && summary.supported === true &&
    Number.isFinite(summary.maxGapMs) && summary.maxGapMs >= 0 && summary.maxGapMs < 2000 &&
    summary.suspensionCount === 0;
}

// Keep the strict boolean gates small, but retain the values that made an
// intermittent hosted-WebKit sample fail.  The sustained verifier only prints
// the coverage result (not the multi-megabyte raw capture), so without this a
// preludeNativeProgress failure merely says `false` and cannot distinguish a
// decoder gap from a suspended/hidden document or malformed instrumentation.
function failedPreludeSamples(samples, predicate, fields) {
  const failures = [];
  for (const [index, row] of samples.entries()) if (!predicate(row)) {
    const failure = {index, wall: row?.wall};
    for (const [name, read] of Object.entries(fields)) failure[name] = read(row);
    failures.push(failure);
  }
  return failures;
}

const cohortOverlapKey = row => {
  const incoming = row?.incoming, p = incoming?.progress;
  return JSON.stringify([row?.wall, incoming?.id, incoming?.deck, incoming?.item, incoming?.sha,
    incoming?.src, incoming?.currentSrc, incoming?.ready, incoming?.paused, incoming?.decoded, incoming?.callbacks,
    p?.url, p?.epoch, p?.sourceChanges, p?.changes, p?.mediaTime]);
};

// Production yields a hidden standby to an urgent native-loop rescue and then
// retries the same reconciliation intent on the same deck: the first blob is
// retired and a later epoch of the same item is primed. Raw priming rows from
// that abandoned source remain evidence, but only when the yield is source-owned
// (preparation-yielded + audited rescue receipt) and the source was retired
// before the promoted successor. Anything else must still be the promoted source.
function abandonedStandbySources(events, audit, slot, promoted) {
  const abandoned = new Map();
  if (!audit?.pass || !Array.isArray(events) || !Array.isArray(audit.receipts)) return abandoned;
  const timestamp = value => Number.isFinite(value) && value >= 0;
  for (const yielded of events) {
    if (yielded?.type !== 'preparation-yielded' || yielded.id !== slot || yielded.reason !== 'native-loop-rescue' ||
        !timestamp(yielded.wall) ||
        !audit.receipts.some(receipt => receipt.type === 'native-loop-rescue-queued' && receipt.id !== slot &&
          receipt.wall <= yielded.wall)) continue;
    const retired = events.find(event => event?.type === 'resource-retired' && event.id === slot && event.role === 'deck' &&
      timestamp(event.wall) && event.wall >= yielded.wall && typeof event.url === 'string' && event.url.startsWith('blob:') &&
      event.url !== yielded.url && event.url !== promoted.progress.url);
    if (retired && !abandoned.has(retired.url)) abandoned.set(retired.url, retired.wall);
  }
  return abandoned;
}

// Preserve normal priming observations without treating metadata or a single
// decoded frame as overlap proof. Errors and resource excess cannot be filtered
// out of the positive-evidence subset.
function cohortIncomingObservations(rows, qualified, afterTarget, afterSibling, targetCohort, incomingTarget, bridges = [],
  events = [], audit = null) {
  const report = {pass: false, observations: Array.isArray(rows) ? rows.length : 0};
  const promoted = afterSibling?.nodes?.find(node => node.id === incomingTarget.slot);
  if (!Array.isArray(rows) || !rows.length || !Array.isArray(qualified) || !cohortIdentity(promoted)) return report;
  const abandoned = abandonedStandbySources(events, audit, incomingTarget.slot, promoted);
  // A just-assigned src can still report the retired blob as currentSrc while
  // the element has not loaded (ready 0): the retirement event is the proof.
  const retiredDecks = new Map();
  for (const event of Array.isArray(events) ? events : []) if (event?.type === 'resource-retired' &&
      event.id === incomingTarget.slot && event.role === 'deck' && Number.isFinite(event.wall) &&
      typeof event.url === 'string' && event.url !== promoted.progress.url && !retiredDecks.has(event.url))
    retiredDecks.set(event.url, event.wall);
  let previousWall, previousEpoch = 0;
  for (const row of rows) {
    const incoming = row?.incoming, p = incoming?.progress;
    if (!Number.isFinite(row?.wall) || row.wall < afterTarget?.wall || row.wall > afterSibling.wall ||
        (previousWall !== undefined && row.wall <= previousWall) || !cohortResources(row) ||
        row.running !== true || row.hidden !== false || row.audioState !== 'running' ||
        row.slotsStable !== true || !claimedIsolation(row, afterTarget, row, ['loop-1', 'loop-2', 'loop-4'], bridges) || !cohortSet(row, targetCohort) ||
        !cohortPeersStable(afterTarget, row, ['loop-1', 'loop-2', 'loop-3', 'loop-4'], bridges) ||
        row.nodes.some(node => node.nativeError || node.progress?.schema !== 1 || node.progress.supported !== true ||
          node.progress.live !== true || ![node.progress.currentGapMs, node.progress.maxGapMs]
            .every(gap => Number.isFinite(gap) && gap >= 0 && gap < 2000)) ||
        incoming?.id !== incomingTarget.slot || incoming.item !== incomingTarget.id || incoming.sha !== incomingTarget.sha256 ||
        incoming.deck !== promoted.deck || !(abandoned.has(incoming.src) ? row.wall < abandoned.get(incoming.src) &&
          p?.epoch < promoted.progress.epoch : incoming.src === promoted.progress.url) ||
        (incoming.currentSrc !== '' && incoming.currentSrc !== incoming.src &&
          !(incoming.ready === 0 && retiredDecks.get(incoming.currentSrc) <= row.wall)) || incoming.nativeError ||
        !Number.isInteger(incoming.ready) || incoming.ready < 0 || incoming.ready > 4 || typeof incoming.paused !== 'boolean' ||
        !Number.isSafeInteger(incoming.callbacks) || incoming.callbacks < 0 ||
        p?.schema !== 1 || p.supported !== true || p.live !== true || p.url !== incoming.src ||
        !(abandoned.has(incoming.src) ? Number.isSafeInteger(p.epoch) && p.epoch >= 1 : p.epoch === promoted.progress.epoch) ||
        p.epoch < previousEpoch ||
        !Number.isSafeInteger(p.sourceChanges) || p.sourceChanges < 0 ||
        !Number.isSafeInteger(p.changes) || p.changes < p.sourceChanges ||
        ![p.currentGapMs, p.maxGapMs].every(gap => Number.isFinite(gap) && gap >= 0 && gap < 2000) ||
        p.maxGapMs < p.currentGapMs || (p.sourceChanges > 0 &&
          (!Number.isFinite(incoming.decoded) || incoming.decoded < 0 || p.mediaTime !== incoming.decoded ||
           !Number.isFinite(p.lastChangeWall) || p.lastChangeWall > row.wall || p.lastChangeWall < 0))) return {...report, invalid: true};
    previousWall = row.wall; previousEpoch = p.epoch;
  }
  const recorded = new Set(rows.map(cohortOverlapKey));
  report.pass = qualified.every(row => recorded.has(cohortOverlapKey(row)));
  return report;
}

// The incoming standby is not foreground yet. Bind its own decoded evidence
// to the eventual active source without borrowing the outgoing media clock.
// FrameProgress.running gates foreground-gap accounting; an unpaused standby
// can decode while both progress.foreground and progress.running are false.
function overlapEvidence(rows, afterTarget, afterSibling, targetCohort, incomingTarget, bridges = []) {
  const result = {pass: false, observations: 0, advances: 0, evidence: []};
  const promoted = afterSibling?.nodes?.find(node => node.id === incomingTarget.slot);
  if (!Array.isArray(rows) || !cohortIdentity(promoted)) return result;
  const promotedIdentity = JSON.stringify([promoted.id, promoted.deck, promoted.progress.url, promoted.progress.epoch]);
  let previous;
  for (const row of rows) {
    const incoming = row.incoming, p = incoming?.progress;
    if (!Number.isFinite(row.wall) || row.wall < afterTarget?.wall || row.wall > afterSibling.wall ||
        !cohortResources(row) || row.populated !== 5 || row.playing !== 5 || row.standbys !== 1 ||
        row.running !== true || row.hidden !== false || row.audioState !== 'running' ||
        row.slotsStable !== true || !claimedIsolation(row, afterTarget, row, ['loop-1', 'loop-2', 'loop-4'], bridges) ||
        !cohortSet(row, targetCohort) || !cohortPeersStable(afterTarget, row, ['loop-1', 'loop-2', 'loop-3', 'loop-4'], bridges) ||
        incoming?.id !== incomingTarget.slot || incoming.item !== incomingTarget.id || incoming.sha !== incomingTarget.sha256 ||
        ![0, 1].includes(incoming.deck) || incoming.paused !== false ||
        !Number.isInteger(incoming.ready) || incoming.ready < 1 || incoming.ready > 4 || incoming.nativeError ||
        typeof incoming.src !== 'string' || !incoming.src.startsWith('blob:') || incoming.src !== incoming.currentSrc ||
        !Number.isFinite(incoming.decoded) || incoming.decoded < 0 ||
        !Number.isSafeInteger(incoming.callbacks) || incoming.callbacks < 1 ||
        p?.schema !== 1 || p.supported !== true || p.live !== true || p.url !== incoming.src ||
        typeof p.foreground !== 'boolean' || typeof p.running !== 'boolean' || (p.foreground && !p.running) ||
        !Number.isSafeInteger(p.epoch) || p.epoch < 1 || !Number.isSafeInteger(p.sourceChanges) || p.sourceChanges < 2 ||
        !Number.isSafeInteger(p.changes) || p.changes < p.sourceChanges || p.mediaTime !== incoming.decoded ||
        !Number.isFinite(p.lastChangeWall) || p.lastChangeWall < 0 || p.lastChangeWall > row.wall ||
        ![p.currentGapMs, p.maxGapMs].every(gap => Number.isFinite(gap) && gap >= 0 && gap < 2000) ||
        p.maxGapMs < p.currentGapMs) return {...result, invalid: true};
    const identity = JSON.stringify([incoming.id, incoming.deck, p.url, p.epoch]);
    if (identity !== promotedIdentity) return {...result, invalid: true};
    if (previous) {
      const gap = row.wall - previous.wall;
      if (gap <= 0 || gap >= 2000 || identity !== previous.identity ||
          p.sourceChanges < previous.sourceChanges || incoming.callbacks < previous.callbacks) return {...result, invalid: true};
      if (p.sourceChanges > previous.sourceChanges && incoming.callbacks > previous.callbacks && incoming.decoded !== previous.decoded) {
        result.advances++;
        result.evidence.push({fromWall: previous.wall, wall: row.wall, id: incoming.id, deck: incoming.deck,
          url: p.url, epoch: p.epoch, fromDecoded: previous.decoded, decoded: incoming.decoded,
          sourceChanges: p.sourceChanges, callbacks: incoming.callbacks});
      }
    }
    result.observations++;
    previous = {wall: row.wall, identity, sourceChanges: p.sourceChanges,
      callbacks: incoming.callbacks, decoded: incoming.decoded};
  }
  // Three observations at the 137 ms host cadence implied at least two sample intervals of concurrent decoding. A
  // denser recorder must not make a momentary overlap enough, so the span is required explicitly.
  result.spanMs = result.observations ? rows.at(-1).wall - rows[0].wall : 0;
  result.pass = result.observations >= 3 && result.advances >= 2 && result.spanMs >= MIN_OVERLAP_SPAN_MS;
  return result;
}

function coverage(result, targets = TARGETS) {
  const checks = Object.fromEntries(COVERAGE_CHECKS.map(key => [key, false]));
  if (!Array.isArray(targets) || targets.length !== 6 || new Set(targets.map(target => target.id)).size !== 6 ||
      !ROLES.every((role, index) => targets.filter(target => target.role === role && target.slot === SLOTS[index]).length === 1))
    return {pass: false, checks, sources: [], sustained: []};
  const prelude = result?.prelude || {}, samples = Array.isArray(prelude.samples) ? prelude.samples : [];
  const baseline = Array.isArray(result?.samples) ? result.samples : [];
  const selected = roles => roles.map(role => targets.find(target => target.role === role));
  const initial = selected(['peer-1', 'peer-2', 'sibling-resident', 'predecessor']);
  const targetCohort = selected(['peer-1', 'peer-2', 'sibling-resident', 'target']);
  const finalCohort = selected(['peer-1', 'peer-2', 'sibling-incoming', 'target']);
  const audit = rescueAudit(result, targets), bridges = audit.bridges;
  const sources = observeSources(samples, targets), sustained = observeSources(baseline, finalCohort);
  const overlap = overlapEvidence(prelude.siblingOverlap, prelude.afterTarget, prelude.afterSibling,
    targetCohort, targets.find(target => target.role === 'sibling-incoming'), bridges);
  const incomingObservations = cohortIncomingObservations(prelude.incomingObservations, prelude.siblingOverlap,
    prelude.afterTarget, prelude.afterSibling, targetCohort, targets.find(target => target.role === 'sibling-incoming'), bridges,
    result?.events, audit);
  const strategy = result?.cohortOptions?.pauseBeforeSeek, assignedAt = prelude.strategyStart?.assignedAt;
  Object.assign(checks, {
    initialSet: cohortSet(prelude.before, initial),
    targetSet: cohortSet(prelude.afterTarget, targetCohort),
    targetIsolation: prelude.targetIsolation?.slotsStable === true &&
      claimedIsolation(prelude.targetIsolation, prelude.before, prelude.afterTarget, ['loop-1', 'loop-2', 'loop-3'], bridges) &&
      cohortPeersStable(prelude.before, prelude.afterTarget, ['loop-1', 'loop-2', 'loop-3'], bridges),
    siblingSet: cohortSet(prelude.afterSibling, finalCohort),
    siblingIsolation: prelude.siblingIsolation?.slotsStable === true &&
      claimedIsolation(prelude.siblingIsolation, prelude.afterTarget, prelude.afterSibling, ['loop-1', 'loop-2', 'loop-4'], bridges) &&
      cohortPeersStable(prelude.afterTarget, prelude.afterSibling, ['loop-1', 'loop-2', 'loop-4'], bridges),
    siblingIncomingOverlap: overlap.pass && incomingObservations.pass,
    preludeResources: samples.length > 0 && samples.every(cohortResources),
    preludeNativeProgress: samples.length > 0 && samples.every(cohortNativeProgress),
    allSourcesDecodedAndWrapped: sources.length === 6 && sources.every(source => source.pass),
    finalSourcesSustained: sustained.length === 4 && sustained.every(source => source.pass),
    heldComposition: audit.pass && result?.initialStudio?.evolving === false && result?.initialStudio?.loopMode === 'boomerang' &&
      baseline.length > 0 && baseline.every(row => cohortSet(row, finalCohort) &&
        cohortPeersStable(prelude.afterSibling, row, ['loop-1', 'loop-2', 'loop-3', 'loop-4'], bridges)),
    strategiesMatch: typeof strategy === 'boolean' && prelude.strategyStart?.pauseBeforeSeek === strategy &&
      result?.strategyFinal?.pauseBeforeSeek === strategy && Number.isFinite(assignedAt) && assignedAt >= 0 &&
      samples.length > 0 && Number.isFinite(samples[0].wall) && assignedAt <= samples[0].wall && audit.pass,
  });
  const physicalStability = {
    targetIsolation: cohortPeersStable(prelude.before, prelude.afterTarget, ['loop-1', 'loop-2', 'loop-3']),
    siblingIsolation: cohortPeersStable(prelude.afterTarget, prelude.afterSibling, ['loop-1', 'loop-2', 'loop-4']),
    siblingIncomingOverlap: overlapEvidence(prelude.siblingOverlap, prelude.afterTarget, prelude.afterSibling,
      targetCohort, targets.find(target => target.role === 'sibling-incoming')).pass &&
      cohortIncomingObservations(prelude.incomingObservations, prelude.siblingOverlap, prelude.afterTarget, prelude.afterSibling,
        targetCohort, targets.find(target => target.role === 'sibling-incoming')).pass,
    heldComposition: baseline.length > 0 && baseline.every(row =>
      cohortPeersStable(prelude.afterSibling, row, ['loop-1', 'loop-2', 'loop-3', 'loop-4'])),
  };
  const failedSamples = {
    resources: failedPreludeSamples(samples, cohortResources, {
      foregroundLimit: row => row?.foregroundLimit, populated: row => row?.populated,
      playing: row => row?.playing, standbys: row => row?.standbys,
      maxStandbys: row => row?.maxStandbys, nodeCount: row => row?.nodes?.length,
    }),
    nativeProgress: failedPreludeSamples(samples, cohortNativeProgress, {
      running: row => row?.running, hidden: row => row?.hidden, audioState: row => row?.audioState,
      schema: row => row?.progressSummary?.schema, supported: row => row?.progressSummary?.supported,
      maxGapMs: row => row?.progressSummary?.maxGapMs,
      suspensionCount: row => row?.progressSummary?.suspensionCount,
    }),
  };
  // Same idea for the three other recurring failure shapes: report which baseline rows broke the held composition,
  // which overlap measurements fell short, and which strategy fields disagreed, instead of a bare `false`.
  const heldRows = [];
  for (const [index, row] of baseline.entries()) {
    const setOk = cohortSet(row, finalCohort);
    const peersStable = cohortPeersStable(prelude.afterSibling, row, ['loop-1', 'loop-2', 'loop-3', 'loop-4'], bridges);
    if (!setOk || !peersStable) heldRows.push({index, wall: row?.wall, setOk, peersStable});
  }
  failedSamples.heldComposition = {
    rescueAuditPass: audit.pass, evolving: result?.initialStudio?.evolving, loopMode: result?.initialStudio?.loopMode,
    baselineRows: baseline.length, failedRows: heldRows,
  };
  failedSamples.siblingIncomingOverlap = {
    overlap: {pass: overlap.pass, observations: overlap.observations, advances: overlap.advances, spanMs: overlap.spanMs,
      invalid: overlap.invalid === true},
    incomingObservations: {pass: incomingObservations.pass, observations: incomingObservations.observations,
      advances: incomingObservations.advances, spanMs: incomingObservations.spanMs,
      invalid: incomingObservations.invalid === true},
    qualifiedRows: Array.isArray(prelude.siblingOverlap) ? prelude.siblingOverlap.length : null,
  };
  failedSamples.strategiesMatch = {
    expected: strategy, startedWith: prelude.strategyStart?.pauseBeforeSeek, finalWith: result?.strategyFinal?.pauseBeforeSeek,
    assignedAt, firstSampleWall: samples[0]?.wall, rescueAuditPass: audit.pass,
  };
  return {pass: Object.values(checks).every(value => value === true), checks, sources, sustained, overlap, incomingObservations,
    rescueAudit: audit, physicalStability, failedSamples};
}

module.exports = {TARGETS, ORIGIN, RESCUE_POLICY, buildManifest, controlledVerdict, coverage, rescueAudit,
  RESCUE_INFLIGHT_MAX_MS};
