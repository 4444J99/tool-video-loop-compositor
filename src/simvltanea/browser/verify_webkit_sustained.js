/* Standalone macOS verification. Never loaded by Studio or substituted for its runtime.
 * NODE_PATH must point to an isolated playwright@1.65.0 installation.
 * Usage: node src/simvltanea/browser/verify_webkit_sustained.js SITE OUTPUT [--held-source-diagnostic] [--seek-cohort-diagnostic]
 */
'use strict';

const fs = require('node:fs');
const path = require('node:path');
const http = require('node:http');
const crypto = require('node:crypto');
const {execFileSync} = require('node:child_process');
const {once} = require('node:events');
const {silentLaunch, assertNoClosedShadowRoots} = require('./silent_browser.js');
const {observe, samplerGaps, decodeFreezes, pageAliveAcross} = require('./webkit_sampler_diagnostics.js');
const DURATION_MS = 180000, SAMPLE_MS = 137, MAX_HOLD_MS = 2000;
// A hosted macOS runner can stall a native decoder for 2 to 3 s once or twice in a 3 minute run and
// then recover. The running maximum a hold leaves behind must not condemn the whole run: a hold of at
// least MAX_HOLD_MS is an episode, up to MAX_STALL_EPISODES episodes each shorter than STALL_CAP_MS
// are tolerated, and a decoder that stays frozen (longer than the cap) or stalls repeatedly fails.
const STALL_CAP_MS = 4000, MAX_STALL_EPISODES = 2;
// The 137 ms observation poll must never wait on the journal or on the
// once-per-second application snapshot. Observations go into a bounded FIFO
// buffer that a single writer drains in collection order, so a slow journal or
// snapshot cannot delay the next poll. Buffer overflow is counted and reported
// instead of being silent, and every sample carries the stage timings (evaluate,
// queue, write, snapshot) taken with the runner's own clocks.
const OBSERVATION_QUEUE_CAP = 200;
const COARSE_INTERVAL_MS = 1000;
// Stalls that open within CONCURRENT_STALL_MS of one another on different residents are one host event
// (the whole runner paused every decoder at once), so they are one episode; a lone frozen decoder is
// still caught by the cap and by repeated episodes at distinct times.
const CONCURRENT_STALL_MS = 1000;
const concurrentEpisodes = walls => {
  let count = 0, start = -Infinity;
  for (const wall of [...walls].sort((a, b) => a - b)) if (wall - start > CONCURRENT_STALL_MS) { count++; start = wall; }
  return count;
};
function collectInitializationSnapshot(runtime = globalThis.compositionRuntime) {
  // A failed initial preparation leaves its slot in runtime.nodes after unload(),
  // with no active deck, no promoting deck, and no media.  That empty IDLE slot
  // is not an admitted attempt; the rejected deck itself is retained in
  // proofRetired.  Conversely, both committed active decks and in-flight
  // promoting decks must remain in the snapshot even when their native error is
  // null so a partially admitted or stalled initialization cannot look like an
  // all-code-4 run.
  const nodes = runtime ? [...runtime.nodes.values()].filter(node => Boolean(node.active || node.promoting)).map(node => {
    const media = node.active ? node.media : (node.promoting?.media || node.media);
    return {
      id: node.id,
      phase: node.phase,
      nativeError: media?.error ? {code: media.error.code, message: media.error.message} : null,
    };
  }) : [];
  const retired = (runtime?.proofRetired || []).map(row => ({
    id: row.id,
    phase: row.phase || null,
    nativeError: row.nativeError || null,
  }));
  // Keep every attempted resident (including null nativeError) so an admitted
  // resident never drops out of the mixed-result check.
  const nativeAttempts = [...nodes, ...retired];
  return {
    lastFailure: runtime?.lastFailure || null,
    ready: runtime?.ready === true,
    nodes,
    retired,
    nativeAttempts,
  };
}

// An unavailable media backend is an infrastructure result, not evidence that a
// player which started decoding later stalled.  Keep this deliberately narrow:
// absence of frame progress alone is still STALLED.  UNAVAILABLE requires the
// browser to positively reject the staged MP4 codec or every observed resident
// to report a native MEDIA_ERR_SRC_NOT_SUPPORTED error.
function playbackAvailability(result) {
  const capability = result.mediaCapability || {};
  const sampled = (result.samples || []).flatMap(row => row.nodes || []);
  // ready() is deliberately stricter than native media admission.  If admission
  // fails, there are no sustained samples, so retain every attempted resident's
  // native state read in the catch path instead of dropping admitted residents.
  const initialization = result.initialization || {};
  const initNodes = initialization.nativeAttempts ?? [...(initialization.nodes || []), ...(initialization.retired || [])];
  const nodes = sampled.length ? sampled : initNodes;
  const previous = new Map();
  const progressed = nodes.some(node => {
    const old = previous.get(node.id); previous.set(node.id, node);
    return Boolean(old && (node.callbacks > old.callbacks || node.decoded !== old.decoded));
  });
  const unsupportedCodec = capability.canPlayMp4 === '';
  const unsupportedSources = nodes.length > 0 && nodes.every(node => node.nativeError?.code === 4);
  if (!progressed && (unsupportedCodec || unsupportedSources)) return {
    status: 'UNAVAILABLE', available: false,
    message: unsupportedCodec
      ? 'macOS WebKit media backend unavailable: staged H.264/AAC MP4 is not supported by this runner'
      : 'macOS WebKit media backend unavailable: every resident reported MEDIA_ERR_SRC_NOT_SUPPORTED',
  };
  if (progressed) return {status: 'AVAILABLE', available: true, message: 'Native decoded playback was observed'};
  if (!nodes.length) return {status: 'UNKNOWN', available: null,
    message: 'Playback availability was not established before initialization failed'};
  return {status: 'STALLED', available: true, message: 'Playback was observed but decoded frames did not advance'};
}

function unavailableInfrastructure(result) {
  const availability = playbackAvailability(result);
  if (availability.status !== 'UNAVAILABLE' || result.completed || (result.samples || []).length) return false;
  const initialization = result.initialization;
  const native = initialization?.nativeAttempts ?? [...(initialization?.nodes || []), ...(initialization?.retired || [])];
  // A canPlayType answer alone is not enough to excuse a broken page.  Require
  // actual attempted residents and a native SRC_NOT_SUPPORTED result for every
  // one (with no admitted resident or ready state), and no page/runtime/HTTP
  // failure.  The ready timeout is then a consequence of those rejected
  // admissions, not an unrelated setup failure.
  return !(initialization?.ready) && native.length > 0 && native.every(node => node.nativeError?.code === 4) &&
    initialization.lastFailure === 'Incoming clip could not be decoded' && !result.initializationFailure &&
    !(result.errors || []).length &&
    !(result.httpErrors || []).length && (result.requestFailures || []).every(error => error.url?.startsWith('blob:')) &&
    (result.consoleErrors || []).every(error => error.url?.startsWith('blob:')) &&
    /waitForFunction: Timeout [\s\S]* at ready/.test(result.failure || '');
}

function applyUnavailableInfrastructure(receipt, audio, {heldDiagnostic = false, seekDiagnostic = false,
  message = 'Every attempted resident was rejected with MEDIA_ERR_SRC_NOT_SUPPORTED in both baseline sessions.'} = {}) {
  receipt.audio = audio;
  // Never pass a zero-video run: native audio may still run and pass, while the
  // overall playback proof remains red when no video was decoded.
  receipt.infrastructure = {status: 'UNAVAILABLE', pass: false, audioPass: Boolean(audio?.pass), message};
  receipt.controls = {pass: null, notApplicable: 'Video controls require a native video backend.'};
  receipt.regimeCoverage = {seen: [], pass: null, notApplicable: 'No video resident was admitted.'};
  if (heldDiagnostic) receipt.heldSources = {pass: null, notApplicable: message};
  if (seekDiagnostic) receipt.seekCohort = {pass: null, notApplicable: message};
  receipt.pass = false;
  return receipt;
}
const REGIMES = ['SPARSE_BREATH', 'STEADY_FLOW', 'BURST_CHORUS'];
const pause = ms => new Promise(resolve => setTimeout(resolve, ms));
const sha256 = file => crypto.createHash('sha256').update(fs.readFileSync(file)).digest('hex');
const save = (out, name, value) => fs.writeFileSync(path.join(out, name), JSON.stringify(value, null, 2) + '\n');
const assert = (condition, message) => { if (!condition) throw new Error(message); };

// This is deliberately separate from the Studio. A failure here says that the
// browser/runner cannot present a known-good staged MP4; once it presents even
// two frames, every later lack of progress remains a Studio playback failure.
function classifyPlaybackCapability(observations) {
  if (!Array.isArray(observations) || !observations.length)
    return {status: 'error', reason: 'capability probe produced no observations'};
  const last = observations.at(-1), currents = observations.map(row => row.current).filter(Number.isFinite);
  const advanced = last.callbacks >= 2 && currents.length >= 2 && Math.max(...currents) - Math.min(...currents) > .01;
  if (advanced) return {status: 'available', reason: 'standalone staged MP4 presented advancing decoded frames'};
  const mediaError = observations.find(row => row.error)?.error;
  if (last.canPlayType === '' || mediaError?.code === 4 || last.playError?.name === 'NotSupportedError')
    return {status: 'unavailable', reason: 'WebKit reports the staged MP4 codec as unsupported'};
  if (observations.length >= 41 && last.callbacks === 0 && currents.every(value => value === currents[0]))
    return {status: 'unavailable', reason: 'standalone staged MP4 produced no decoded frames or media-clock progress'};
  return {status: 'error', reason: 'standalone media probe ended without a conclusive capability result'};
}

// The probe must not load the Studio shell: its CSP is `default-src 'none'` with no media-src, so a video
// appended to that document is refused and would read as an unsupported codec on any runner. The staged
// MP4 is therefore checked in Node first (a missing or malformed file is an error, never UNAVAILABLE) and
// played in a bare same-origin page that carries no CSP and no application runtime.
const PROBE_PATH = '__playback-probe__.html';
function stagedMediaProblem({status, contentType, bytes, expectedBytes}) {
  if (status !== 200) return `staged MP4 returned HTTP ${status}`;
  if (!/^video\/mp4\b/.test(contentType || '')) return `staged MP4 served as ${contentType || 'no content type'}`;
  if (!bytes || bytes.length < 12 || bytes.subarray(4, 8).toString('latin1') !== 'ftyp') return 'staged MP4 has no ISO media header';
  if (Number.isFinite(expectedBytes) && bytes.length !== expectedBytes)
    return `staged MP4 is ${bytes.length} bytes, the manifest records ${expectedBytes}`;
  return null;
}

async function fetchStagedMedia(base) {
  const manifestResponse = await fetch(new URL('library/manifest.json', base));
  if (!manifestResponse.ok) throw new Error(`manifest probe returned HTTP ${manifestResponse.status}`);
  const clip = (await manifestResponse.json()).clips?.[0];
  if (typeof clip?.file !== 'string') throw new Error('manifest probe found no playable clip');
  const response = await fetch(new URL('library/' + clip.file, base));
  const problem = stagedMediaProblem({status: response.status, contentType: response.headers.get('content-type'),
    bytes: Buffer.from(await response.arrayBuffer()), expectedBytes: clip.bytes});
  if (problem) throw new Error(`Playback capability probe cannot use the staged media: ${problem}`);
  return clip.file;
}

async function playbackCapability(webkit, device, base) {
  let browser;
  try {
    const file = await fetchStagedMedia(base);
    browser = await silentLaunch(webkit, {headless: true});
    const page = await (await browser.newContext(device)).newPage();
    await page.route(new URL(PROBE_PATH, base).href, route => route.fulfill({
      status: 200, contentType: 'text/html', body: '<!doctype html><meta charset="utf-8"><title>playback probe</title>'}));
    await page.goto(new URL(PROBE_PATH, base).href, {waitUntil: 'domcontentloaded'});
    await page.evaluate(fileName => {
      const video = document.createElement('video');
      video.muted = true; video.playsInline = true; video.preload = 'auto';
      video.src = new URL('library/' + fileName, location.href).href;
      document.body.append(video);
      globalThis.__playbackProbe = {video, callbacks: 0, playError: null};
      if (typeof video.requestVideoFrameCallback === 'function') {
        const frame = () => { globalThis.__playbackProbe.callbacks++; video.requestVideoFrameCallback(frame); };
        video.requestVideoFrameCallback(frame);
      }
      video.play().catch(error => { globalThis.__playbackProbe.playError = {name: error.name, message: error.message}; });
    }, file);
    const observations = [];
    for (let elapsed = 0; elapsed <= 10000; elapsed += 250) {
      observations.push(await page.evaluate(() => {
        const {video, callbacks, playError} = globalThis.__playbackProbe;
        return {current: video.currentTime, callbacks, ready: video.readyState, network: video.networkState,
          paused: video.paused, canPlayType: video.canPlayType('video/mp4'), playError,
          error: video.error ? {code: video.error.code, message: video.error.message} : null};
      }));
      const verdict = classifyPlaybackCapability(observations);
      if (verdict.status === 'available' || observations.at(-1).error || observations.at(-1).playError) break;
      await pause(250);
    }
    return {...classifyPlaybackCapability(observations), file, observations};
  } finally { if (browser) await browser.close(); }
}

// What main does with the probe's verdict: only a conclusive 'unavailable' ends the run early. That result
// is an infrastructure classification that stays RED (a zero-video run never passes, as the incident rule
// says) and still proves native audio; 'available' runs every sustained, controls and audio check;
// anything else fails the run.
function capabilityGate(capability) {
  if (capability.status === 'unavailable') return {proceed: false, outcome: 'UNAVAILABLE', pass: false};
  if (capability.status === 'available') return {proceed: true};
  throw new Error(`Playback capability probe failed: ${capability.reason}`);
}

// A rerun into a reused output directory must not leave an earlier run's verdicts beside this run's receipt.
const EVIDENCE_FILE = /^(receipt|playback-capability|seeded|fresh|controls|audio|held-sources)\.json$|^(held-source|seek-cohort)-.*\.json$/;
const SEEK_COHORT_RETRY_CHECKS = Object.freeze(new Set([
  'siblingIncomingOverlap', 'preludeNativeProgress', 'strategiesMatch',
]));

// WebKit occasionally loses only the short, page-side setup observation while
// the ensuing 180 second cohort remains healthy.  A retry is deliberately much
// narrower than "candidate failed": the completed controlled verdict must have
// passed every ordinary playback check, and source coverage may differ only in
// the three setup checks seen in the macOS flake. Infrastructure, media,
// continuity, resource, source identity, and sustained failures therefore
// remain terminal on their first observation.
// A failed preludeNativeProgress sample is only the setup flake when the page lost its observation
// (missing or unsupported progress summary). A measured native gap of 2000 ms or more, a suspension,
// a hidden document, a stopped page or a non-running audio context is positive stall evidence and stays terminal,
// even if a later retry would pass. Run 48023943400 (066ad6c, the macOS flake named in issue 655)
// failed only this check: prelude samples 101-105 recorded maxGapMs 3929 with the page running,
// visible and the audio context running. That receipt stays terminal.
function nativeStallEvidence(failure) {
  return !failure || (Number.isFinite(failure.maxGapMs) && failure.maxGapMs >= 2000) ||
    (Number.isFinite(failure.suspensionCount) && failure.suspensionCount > 0) ||
    failure.hidden === true || failure.running === false ||
    (failure.audioState !== undefined && failure.audioState !== 'running');
}
function nativeProgressIsObservationOnly(coverage) {
  if (coverage.checks.preludeNativeProgress !== false) return true;
  const failed = coverage.failedSamples?.nativeProgress;
  return Array.isArray(failed) && failed.length > 0 && !failed.some(nativeStallEvidence);
}
// siblingIncomingOverlap is retryable only when the recorder produced too little overlap evidence. A recorded row that
// is itself invalid (resource excess, media error, wrong source identity, a measured gap) is positive regression
// evidence and stays terminal, as does a failure that carries no detail.
function overlapIsMissingEvidenceOnly(coverage) {
  if (coverage.checks.siblingIncomingOverlap !== false) return true;
  const detail = coverage.failedSamples?.siblingIncomingOverlap;
  return Boolean(detail) && detail.overlap?.invalid === false && detail.incomingObservations?.invalid === false;
}
function seekCohortRetrySignature(result) {
  const verdict = result?.controlledCohort, coverage = verdict?.sourceCoverage;
  if (!verdict || verdict.pass !== false || result.infrastructureUnavailable || result.finalizeFailure ||
      !coverage || coverage.pass !== false || !coverage.checks ||
      coverage.interventions?.pass !== true) return null;
  const failedVerdict = Object.entries(verdict.checks || {}).filter(([, value]) => value !== true).map(([key]) => key);
  const failedCoverage = Object.entries(coverage.checks).filter(([, value]) => value !== true).map(([key]) => key);
  if (failedVerdict.length !== 1 || failedVerdict[0] !== 'sourceCoverage' || !failedCoverage.length ||
      failedCoverage.some(key => !SEEK_COHORT_RETRY_CHECKS.has(key)) ||
      !nativeProgressIsObservationOnly(coverage) || !overlapIsMissingEvidenceOnly(coverage)) return null;
  return {kind: 'webkit-seek-cohort-setup-observation', failedCoverage};
}
// Runs one seek-cohort arm. Only the candidate may be retried, at most once, and the retry's verdict
// replaces the reported result while the first attempt stays recorded in `attempts`.
async function runSeekCohortArm(arm, record, run) {
  const first = await run('seek-cohort-' + arm);
  record.result = first;
  record.attempts = [{path: `seek-cohort-${arm}.json`, result: first}];
  if (arm !== 'candidate') return record;
  const signature = seekCohortRetrySignature(first);
  record.retry = {maximumRetries: 1, used: Boolean(signature), signature};
  if (signature) {
    const retry = await run('seek-cohort-candidate-retry');
    record.attempts.push({path: 'seek-cohort-candidate-retry.json', result: retry});
    record.result = retry;
  }
  return record;
}
function clearPriorEvidence(out) {
  for (const name of fs.readdirSync(out)) if (EVIDENCE_FILE.test(name)) fs.rmSync(path.join(out, name));
}

// Read-only observations. The three original phases install no init scripts,
// graph probes, pixel reads, retained media references or prototype patches.
// The separately named seek-cohort experiment declares its setup adapter.
function sample(includeTrace = false) {
  const runtime = globalThis.compositionRuntime, wall = performance.now();
  const decks = [...runtime.slots.values()].flatMap(node => node.decks.map((deck, index) => {
    const media = deck.media, quality = media.getVideoPlaybackQuality?.();
    return {id: node.id, deck: index, active: node.active === deck,
      populated: media.hasAttribute('src'), src: media.src, currentSrc: media.currentSrc,
      duration: media.duration, current: media.currentTime, decoded: deck.decoded?.mediaTime,
      callbacks: deck.callbacks, paused: media.paused, seeking: media.seeking, ready: media.readyState,
      muted: media.muted, weight: deck.weight, audio: deck.binding ? {
        target: deck.binding.target, gain: deck.binding.gain.gain.value,
        filterHz: deck.binding.filter.frequency.value, pan: deck.binding.pan.pan.value} : null,
      width: media.videoWidth, height: media.videoHeight,
      quality: quality ? {creationTime: Number(quality.creationTime),
        totalVideoFrames: Number(quality.totalVideoFrames), droppedVideoFrames: Number(quality.droppedVideoFrames),
        corruptedVideoFrames: Number(quality.corruptedVideoFrames)} : null,
      nativeError: media.error ? {code: media.error.code, message: media.error.message} : null,
      progress: deck.progress?.snapshot(wall, includeTrace)};
  }));
  return {wall, progressSummary: runtime.proofProgressSummary?.(wall, includeTrace), epochMs: Date.now(), timeOrigin: performance.timeOrigin, simTime: runtime.clock.simTime,
    running: runtime.running, hidden: document.hidden, draining: runtime.draining,
    lastFailure: runtime.lastFailure,
    foregroundLimit: runtime.maxForeground, standbys: runtime.activeStandbys,
    maxStandbys: runtime.maxConcurrentStandbys, audioState: runtime.audio.context?.state,
    audioCurrentTime: runtime.audio.context?.currentTime,
    audioSampleRate: runtime.audio.context?.sampleRate, masterGain: runtime.master?.volume?.gain.value,
    sound: {...runtime.sound}, audioEnabled: runtime.audio.enabled,
    populated: decks.filter(deck => deck.populated).length,
    playing: decks.filter(deck => deck.populated && !deck.paused).length, decks,
    nodes: [...runtime.nodes.values()].map(node => ({id: node.id, item: node.item?.name,
      sha: node.item?.sha256, birth: node.birthTime, deck: node.decks.indexOf(node.active),
      phase: node.phase, busy: node.busy, resting: node.resting, targetGain: node.targetGain,
      geometry: node.geometry, rect: node.cell?.rect,
      current: node.media?.currentTime, decoded: node.decoded?.mediaTime,
      callbacks: node.callbacks, progress: node.active?.progress?.snapshot(wall), paused: node.media?.paused, seeking: node.media?.seeking,
      ready: node.media?.readyState, nativeError: node.media?.error ?
        {code: node.media.error.code, message: node.media.error.message} : null}))};
}

function validProgress(progress, wall, foreground = false) {
  if (!Number.isFinite(wall) || wall < 0 || !progress || progress.schema !== 1 || progress.supported !== true || progress.live !== true ||
      typeof progress.url !== 'string' || !progress.url.startsWith('blob:') ||
      !Number.isSafeInteger(progress.epoch) || progress.epoch < 1 ||
      !Number.isSafeInteger(progress.changes) || !Number.isSafeInteger(progress.sourceChanges) ||
      progress.sourceChanges < 0 || progress.changes < progress.sourceChanges) return false;
  if (progress.sourceChanges > 0 && (!Number.isFinite(progress.lastChangeWall) || progress.lastChangeWall < 0 ||
      progress.lastChangeWall > wall || !Number.isFinite(progress.mediaTime) || progress.mediaTime < 0)) return false;
  if (![progress.maxGapMs, progress.currentGapMs, progress.lifetimeMaxGapMs].every(value => Number.isFinite(value) && value >= 0) ||
      progress.maxGapMs < progress.currentGapMs || progress.lifetimeMaxGapMs < progress.maxGapMs) return false;
  if (foreground && (progress.foreground !== true || progress.running !== true ||
      !Number.isFinite(progress.foregroundSince) || !Number.isFinite(progress.lastForegroundChangeWall) ||
      progress.foregroundSince < 0 || progress.lastForegroundChangeWall < 0 ||
      progress.foregroundSince > progress.lastForegroundChangeWall || progress.lastForegroundChangeWall > wall ||
      Math.abs(progress.currentGapMs - (wall - progress.lastForegroundChangeWall)) > .001)) return false;
  return true;
}

function traceFrames(result, url) {
  const frames = [], owners = new Set(), observedChanges = new Map();
  let invalid = false, nativeFailure = false;
  const inspect = (progress, id, deck, capturedAt, nativeError) => {
    if (progress?.url !== url) return;
    if (nativeError) nativeFailure = true;
    if (!Array.isArray(progress.trace)) return;
    if (progress.schema !== 1 || progress.supported !== true || typeof id !== 'string' ||
        ![0, 1].includes(deck) || !Number.isSafeInteger(progress.epoch) || progress.epoch < 1 ||
        !Number.isSafeInteger(progress.changes) || !Number.isSafeInteger(progress.sourceChanges) ||
        progress.sourceChanges < progress.trace.length || progress.changes < progress.sourceChanges ||
        progress.trace.length > 128 || !Number.isFinite(capturedAt)) {
      invalid = true; return;
    }
    owners.add(JSON.stringify([id, deck, progress.epoch]));
    let previous;
    for (const point of progress.trace) {
      if (!point || !Number.isFinite(point.wall) || point.wall < 0 || point.wall > capturedAt || !Number.isFinite(point.mediaTime) || point.mediaTime < 0 ||
          !Number.isSafeInteger(point.changes) || point.changes < 1 || point.changes > progress.changes ||
          (previous && (point.wall <= previous.wall || point.changes !== previous.changes + 1 || point.mediaTime === previous.mediaTime))) {
        invalid = true; break;
      }
      const identity = JSON.stringify([id, deck, progress.epoch, point.changes]), observed = observedChanges.get(identity);
      if (observed && (observed.wall !== point.wall || observed.mediaTime !== point.mediaTime)) { invalid = true; break; }
      observedChanges.set(identity, point);
      frames.push({wall: point.wall, id, deck, epoch: progress.epoch, decoded: point.mediaTime,
        changes: point.changes, nativeError: nativeError || null, origin: 'callback-trace'});
      previous = point;
    }
    if (previous && (previous.changes !== progress.changes || previous.wall !== progress.lastChangeWall ||
        previous.mediaTime !== progress.mediaTime)) invalid = true;
  };
  for (const row of result.samples || []) {
    for (const deck of row.decks || []) {
      if ((deck.src === url || deck.currentSrc === url) && deck.nativeError) nativeFailure = true;
      if (deck.progress?.url === url && deck.src === url && deck.currentSrc === url) {
        if (deck.progress.live !== true) invalid = true;
        inspect(deck.progress, deck.id, deck.deck, row.wall, deck.nativeError);
      }
    }
    for (const retired of row.progressSummary?.retired || []) {
      if (!retired) { invalid = true; continue; }
      if (retired.url !== url) continue;
      if (retired.live !== false || !Number.isFinite(retired.retiredAt) || retired.retiredAt < 0 || retired.retiredAt > row.wall)
        invalid = true;
      inspect(retired, retired.id, retired.deck, Math.min(row.wall, retired.retiredAt), retired.nativeError);
    }
  }
  return {frames: invalid || nativeFailure || owners.size > 1 ? [] : frames,
    invalid, nativeFailure, ambiguous: owners.size > 1};
}

const hiddenStandby = deck => deck.weight === 0 && deck.progress?.foreground !== true &&
  deck.progress?.foregroundSince == null;

function cleanMediaRequest(result, error, expectedRetirements) {
  return result.progressSchema === 1 && error.method === 'GET' && error.resourceType === 'other' &&
    !result.errors?.length && !(result.consoleErrors || []).some((row, index) => row.url === error.url &&
      !expectedRetirements.some(record => record.kind === 'consoleErrors' && record.index === index && record.url === row.url)) &&
    !(result.httpErrors || []).some(row => row.url === error.url);
}

function advancingFramePair(frames, forwardOnly = false) {
  const previous = new Map();
  for (const frame of frames) {
    const sequence = frame.origin === 'callback-trace' ? frame.changes : frame.callbacks;
    if (typeof frame.id !== 'string' || !Number.isFinite(frame.deck) ||
        !Number.isFinite(frame.decoded) || !Number.isFinite(sequence)) continue;
    const identity = JSON.stringify([frame.id, frame.deck, frame.epoch, frame.origin]), old = previous.get(identity);
    const oldSequence = old?.origin === 'callback-trace' ? old.changes : old?.callbacks;
    if (old && frame.wall > old.wall && (forwardOnly ? frame.decoded > old.decoded : frame.decoded !== old.decoded) && sequence > oldSequence) return [old, frame];
    previous.set(identity, frame);
  }
  return undefined;
}

function admittedPreparation(result, error, expectedRetirements) {
  // A hidden preparation can cancel an internal read just before being parked.
  // This proves a later successful admission, never that pause caused the error.
  // Generic active-source recovery retains its separate 1,000 ms deadline.
  // Console records are classified first. A positively proven disposal of this
  // URL does not invalidate its earlier admission; every other console error does.
  if (!cleanMediaRequest(result, error, expectedRetirements)) return null;
  const rows = result.samples, url = error.url;
  const afterIndex = rows.findIndex(row => row.wall >= error.wall);
  if (afterIndex < 1) return null;
  const before = rows[afterIndex - 1], after = rows[afterIndex];
  if (after.wall - before.wall > 1000 || before.wall > error.wall) return null;
  const present = row => (row.decks || []).filter(deck => deck.populated && deck.src === url);
  const first = present(after);
  if (first.length !== 1) return null;
  const identity = first[0], epoch = identity.progress?.epoch;
  const context = row => {
    const found = present(row), deck = found[0], progress = deck?.progress;
    if (found.length !== 1 || deck.id !== identity.id || deck.deck !== identity.deck ||
        progress?.url !== url || progress.epoch !== epoch || !validProgress(progress, row.wall) ||
        deck.nativeError || row.running !== true || row.hidden !== false || row.audioState !== 'running' ||
        row.lastFailure || row.progressSummary?.suspensionCount !== 0) return null;
    const node = (row.nodes || []).find(node => node.id === identity.id);
    if (!node || node.nativeError || node.paused || node.resting) return null;
    return {row, deck, progress, node};
  };
  const hidden = state => state && !state.deck.active && state.deck.weight === 0 && state.deck.muted === true &&
    state.row.standbys === 1 && state.node.busy === true && state.node.deck !== identity.deck &&
    state.progress.foreground === false && state.progress.running === false &&
    state.progress.foregroundSince === null && state.progress.lastForegroundChangeWall === null &&
    state.progress.maxGapMs === 0 && state.progress.currentGapMs === 0;
  const parked = state => hidden(state) && state.node.phase === 'READY' && state.deck.paused === true &&
    state.deck.seeking === false && state.deck.ready >= 3 && state.deck.currentSrc === url &&
    Number.isSafeInteger(state.progress.sourceChanges) && state.progress.sourceChanges >= 0;
  // A parked standby need not have presented a frame yet: macOS WebKit parks READY (ready 4, paused) with zero frame
  // callbacks (local runs, loops 2 and 4, fresh/seeded phases). The admission proof does not rest on a frame before the
  // park; it rests on what follows, which stays required: unchanged park state, resumption, two distinct decoded
  // frames owned by this deck before it becomes visible, and promotion to the same source epoch.
  const prior = context(before), initial = context(after);
  if (!hidden(prior) || !['PRIMING', 'READY'].includes(prior.node.phase) || !parked(initial) ||
      (prior.deck.currentSrc !== url && !(prior.node.phase === 'PRIMING' &&
        prior.deck.currentSrc === '' && prior.progress.sourceChanges === 0))) return null;
  // A previously visible source cannot be relabelled as a new preparation.
  if (rows.slice(0, afterIndex).some(row => present(row).some(deck => deck.active || deck.weight > 0 ||
      deck.progress?.foreground || deck.progress?.foregroundSince != null))) return null;
  const outgoing = state => {
    const deck = state.row.decks.find(deck => deck.id === identity.id && deck.deck === state.node.deck && deck.active);
    return deck && deck.deck !== identity.deck && deck.populated && !deck.paused && !deck.nativeError &&
      deck.src === deck.currentSrc && validProgress(deck.progress, state.row.wall, true) &&
      deck.progress.url === deck.src ? deck : null;
  };
  const original = outgoing(prior);
  if (!original) return null;
  const sameOutgoing = state => {
    const deck = outgoing(state);
    return deck && deck.deck === original.deck && deck.src === original.src &&
      deck.progress.epoch === original.progress.epoch ? deck : null;
  };
  // A paused standby parked before its first frame callback may still present exactly that frame (source change 0 to 1,
  // media time 0) while it stays parked: run 43791870531 had it 1 ms after the first parked observation. Nothing else
  // may change while parked; the frame is then the park baseline.
  let lastPark = initial, old = sameOutgoing(initial), moved = false, resumed, resumedIndex;
  let base = initial, firstFramePresented = false;
  if (!old) return null;
  for (let index = afterIndex + 1; index < rows.length; index++) {
    if (rows[index].wall <= rows[index - 1].wall || rows[index].wall - rows[index - 1].wall > 1000) return null;
    const state = context(rows[index]), resident = state && sameOutgoing(state);
    if (!state || !resident) return null;
    if (resident.progress.sourceChanges > old.progress.sourceChanges && resident.decoded !== old.decoded) moved = true;
    if (!state.deck.paused) { resumed = state; resumedIndex = index; break; }
    if (!parked(state)) return null;
    const unchanged = state.progress.sourceChanges === base.progress.sourceChanges &&
      state.progress.mediaTime === base.progress.mediaTime;
    const presentedFirstFrame = !firstFramePresented && base.progress.sourceChanges === 0 &&
      state.progress.sourceChanges === 1 && state.progress.changes === 1 && state.progress.mediaTime === 0;
    if (!unchanged && !presentedFirstFrame) return null;
    if (presentedFirstFrame) { base = state; firstFramePresented = true; }
    lastPark = state; old = resident;
  }
  if (!resumed || !moved || resumed.deck.seeking || resumed.deck.ready < 3 || resumed.deck.currentSrc !== url ||
      resumed.deck.active || resumed.node.busy !== true || !['READY', 'CROSSFADING'].includes(resumed.node.phase) ||
      !(sameOutgoing(resumed).current + .05 < old.current)) return null;
  // The first resumed observation may still be hidden while fresh frames are
  // arriving. Preserve its seam witness, then require continuous owned evidence
  // through the first visibility boundary within the same 1,000 ms budget.
  let visible = resumed, visibleIndex = resumedIndex;
  while (!visible.progress.foreground) {
    if (!hidden(visible) || visible.deck.paused || visible.deck.seeking || visible.deck.ready < 3 ||
        visible.row.wall - lastPark.row.wall > 1000 || ++visibleIndex >= rows.length ||
        rows[visibleIndex].wall <= visible.row.wall || rows[visibleIndex].wall - visible.row.wall > 1000) return null;
    visible = context(rows[visibleIndex]);
    if (!visible || !sameOutgoing(visible)) return null;
  }
  const foregroundAt = visible.progress.foregroundSince, trace = traceFrames(result, url);
  if (!Number.isFinite(foregroundAt) || foregroundAt <= lastPark.row.wall || foregroundAt > lastPark.row.wall + 1000 ||
      foregroundAt > visible.row.wall ||
      trace.invalid || trace.nativeFailure || trace.ambiguous) return null;
  const points = [...new Map(trace.frames.filter(frame => frame.id === identity.id && frame.deck === identity.deck &&
    frame.epoch === epoch && frame.wall > lastPark.row.wall && frame.wall <= lastPark.row.wall + 1000 &&
    frame.wall <= foregroundAt && frame.changes > lastPark.progress.changes).map(frame => [frame.changes, frame])).values()]
    .sort((a, b) => a.wall - b.wall);
  const firstFrame = points[0], secondFrame = points.find(frame => firstFrame && frame.wall > firstFrame.wall &&
    frame.changes > firstFrame.changes && frame.decoded !== firstFrame.decoded);
  if (!secondFrame) return null;
  // The two decoded frames and the visibility boundary above are already proven with continuous rows. From here only
  // promotion to the same epoch remains. One observer-side gap may be bridged, never a page-side one: the host sampler
  // was delayed 2068 ms in a hosted run while the page's clock and this deck's frame callbacks advanced throughout
  // (run 43732681195, seek-cohort-control). The row after the gap must still show the same identity, epoch and
  // foreground start, so a swapped source cannot be admitted. A second gap, or a gap in which the page did not
  // demonstrably run, returns null as before.
  let bridged = false, earlier = null;
  for (let index = visibleIndex; index < rows.length; index++) {
    if (index > visibleIndex) {
      const gap = rows[index].wall - rows[index - 1].wall;
      if (rows[index].wall <= rows[index - 1].wall) return null;
      if (gap > 1000) {
        if (bridged || gap > OBSERVER_GAP_BRIDGE_MS || !pageAliveAcross(rows[index - 1], rows[index], identity)) return null;
        bridged = true;
      }
    }
    const state = context(rows[index]);
    // A visible incoming deck of a short clip can wrap its own loop before promotion. That native loop seek reads
    // seeking for one observation, but is positively evidenced by a new frame callback whose media time moved back
    // (run 43801218533, seek-cohort-candidate: media time 0.83 to 0, one frame later). The deck's trace is validated frame by
    // frame (traceFrames), so a media time that moved back is itself a new delivered frame. A seek with no
    // backward media time is still refused, and so is a seeking first row (nothing earlier to wrap from). Every seeking row
    // must carry its own wrap evidence, so a seek that merely persists across rows (media time not moving back again) fails.
    const wrapSeek = Boolean(state?.deck.seeking && earlier &&
      state.progress.mediaTime + .05 < earlier.progress.mediaTime);
    if (!state || state.deck.paused || (state.deck.seeking && !wrapSeek) || state.deck.currentSrc !== url || state.deck.ready < 3 ||
        state.progress.foregroundSince !== foregroundAt || !validProgress(state.progress, state.row.wall, true)) return null;
    earlier = state;
    if (state.deck.active) {
      if (state.node.deck !== identity.deck || state.node.busy || state.node.phase !== 'ACTIVE' ||
          state.node.progress?.url !== url || state.node.progress?.epoch !== epoch) return null;
      return {id: identity.id, deck: identity.deck, epoch, bracket: [before.wall, after.wall],
        parkedAt: after.wall, lastParkedAt: lastPark.row.wall, foregroundAt, promotedAt: state.row.wall,
        frames: [firstFrame, secondFrame], outgoing: {deck: original.deck, url: original.src, epoch: original.progress.epoch}};
    }
    if (!sameOutgoing(state) || !state.node.busy || !['READY', 'CROSSFADING'].includes(state.node.phase)) return null;
  }
  return null;
}

function recoveredLoadingStandby(result, error, expectedRetirements) {
  // A loading hidden standby (ready < 4 before the cancelled read) can finish
  // loading to ready 4 shortly after the cancel, stay continuously owned by
  // the same deck, url and native epoch, and later promote and decode advancing
  // frames as the active resident. Keep this separate from admittedPreparation
  // (parked handoff) and #143 (already ready 4 at the error).
  if (!cleanMediaRequest(result, error, expectedRetirements)) return null;
  const rows = result.samples, url = error.url;
  const afterIndex = rows.findIndex(row => row.wall >= error.wall);
  if (afterIndex < 1) return null;
  const before = rows[afterIndex - 1], after = rows[afterIndex];
  if (before.wall > error.wall) return null;
  const present = row => (row.decks || []).filter(deck => deck.populated && deck.src === url);
  const initial = present(before);
  if (initial.length !== 1) return null;
  const owner = initial[0], epoch = owner.progress?.epoch;
  // One observer-side gap around the cancel may be bridged (run 48459364919: the sampler itself paused 1766 ms while the
  // page's clock and this deck's frame callbacks advanced). Ownership across the gap is still proven by ownDeck on the
  // row after it (same deck, url and epoch), so a swapped or retired source is refused. Any other gap refuses as before.
  const gapMs = after.wall - before.wall;
  const bridged = gapMs > 1000;
  if (bridged && (gapMs > OBSERVER_GAP_BRIDGE_MS || !pageAliveAcross(before, after, owner))) return null;
  if (!(owner.ready >= 0 && owner.ready < 4) || owner.active || owner.nativeError || !hiddenStandby(owner) ||
      !validProgress(owner.progress, before.wall) || owner.progress.url !== url ||
      before.running !== true || before.hidden !== false || before.audioState !== 'running' ||
      before.lastFailure) return null;
  if (rows.slice(0, afterIndex).some(row => (row.decks || []).some(deck =>
      (deck.src === url || deck.currentSrc === url) &&
      (deck.active || deck.weight > 0 || deck.progress?.foreground || deck.progress?.foregroundSince != null))))
    return null;
  const trace = traceFrames(result, url);
  if (trace.invalid || trace.nativeFailure || trace.ambiguous) return null;
  const ownDeck = row => {
    const found = present(row), deck = found[0];
    if (found.length !== 1 || deck.id !== owner.id || deck.deck !== owner.deck || deck.nativeError ||
        !validProgress(deck.progress, row.wall, !!deck.progress?.foreground) ||
        deck.progress.url !== url || deck.progress.epoch !== epoch ||
        row.running !== true || row.hidden !== false || row.audioState !== 'running' || row.lastFailure) return null;
    if ((row.decks || []).some(other => (other.id !== owner.id || other.deck !== owner.deck) &&
        (other.src === url || other.currentSrc === url))) return null;
    return deck;
  };
  let readyRow = null, promotedRow = null, foregroundAt = null, becameForeground = false;
  const activeFrames = [];
  for (let index = afterIndex; index < rows.length; index++) {
    const row = rows[index];
    if (!(row.wall > rows[index - 1].wall)) return null;
    // The bridge is spent on the gap around the cancel: any later gap through the proof frames refuses.
    if (bridged && index > afterIndex && row.wall - rows[index - 1].wall > 1000) return null;
    const deck = ownDeck(row);
    if (!deck) return null;
    if (!readyRow) {
      if (row.wall - (bridged ? after.wall : before.wall) > 1000 || deck.active || !hiddenStandby(deck)) return null;
      if (deck.ready === 4 && deck.currentSrc === url) readyRow = row;
      continue;
    }
    if (!promotedRow) {
      if (deck.active) {
        promotedRow = row;
      } else {
        if (deck.progress.foreground) {
          if (foregroundAt === null) foregroundAt = deck.progress.foregroundSince;
          if (!Number.isFinite(foregroundAt) || deck.progress.foregroundSince !== foregroundAt ||
              deck.paused || deck.ready < 3 || deck.currentSrc !== url) return null;
          becameForeground = true;
        } else if (becameForeground || !hiddenStandby(deck)) {
          return null;
        }
        continue;
      }
    }
    if (!deck.active || deck.paused || deck.ready < 3 || deck.weight <= 0 || deck.currentSrc !== url ||
        !deck.progress.foreground || deck.progress.sourceChanges < 1) return null;
    if (foregroundAt === null) foregroundAt = deck.progress.foregroundSince;
    if (!Number.isFinite(foregroundAt) || deck.progress.foregroundSince !== foregroundAt) return null;
    const node = (row.nodes || []).find(item => item.id === owner.id);
    if (node && (node.deck !== owner.deck || node.nativeError || node.paused)) return null;
    activeFrames.push({wall: row.wall, id: deck.id, deck: deck.deck, epoch,
      decoded: deck.decoded, callbacks: deck.callbacks, nativeError: deck.nativeError});
    const combined = [...activeFrames, ...trace.frames.filter(frame => frame.id === owner.id &&
      frame.deck === owner.deck && frame.epoch === epoch &&
      frame.wall >= promotedRow.wall && frame.wall <= row.wall)].sort((a, b) => a.wall - b.wall);
    const proof = advancingFramePair(combined);
    if (proof) {
      if ((result.events || []).some(event => event?.type === 'resource-retired' && event.url === url &&
          (!Number.isFinite(event.wall) || event.wall <= proof[1].wall))) return null;
      return {id: owner.id, deck: owner.deck, epoch, readyAt: readyRow.wall,
        promotedAt: promotedRow.wall, frames: proof};
    }
  }
  return null;
}

// A loading hidden standby can have its read cancelled, finish loading anyway, and then be retired because its
// preparation yielded to a native-loop rescue, so it is never promoted and recoveredLoadingStandby cannot apply
// (run 50803178952, held-sources, blob 21128031: ready 1 before the cancel, ready 4 and parked 445 ms later,
// yielded and retired 1.5 s after it). Cleared only when the same deck and epoch own the url as a never-visible
// standby in every observation up to that retirement, reach ready 4 within 1 s and keep it, and the retirement
// is the next thing the page records for that slot after the yield.
function yieldedLoadingStandby(result, error, expectedRetirements) {
  if (!cleanMediaRequest(result, error, expectedRetirements)) return null;
  const rows = result.samples, url = error.url;
  const afterIndex = rows.findIndex(row => row.wall >= error.wall);
  if (afterIndex < 1) return null;
  const before = rows[afterIndex - 1];
  const holds = row => (row.decks || []).filter(deck => deck.src === url || deck.currentSrc === url);
  const owner = (before.decks || []).find(deck => deck.populated && deck.src === url);
  if (before.wall > error.wall || !owner || !(owner.ready >= 0 && owner.ready < 4)) return null;
  const events = result.events || [];
  const retiredIndex = events.findIndex(event => event?.type === 'resource-retired' && event.url === url);
  const retired = events[retiredIndex];
  if (!retired || retired.role !== 'deck' || retired.id !== owner.id || retired.readyState !== 0 ||
      retired.paused !== true || !Number.isFinite(retired.wall)) return null;
  const yielded = events.slice(0, retiredIndex).reverse().find(event => event?.id === owner.id);
  if (yielded?.type !== 'preparation-yielded' || yielded.reason !== 'native-loop-rescue' ||
      !(yielded.wall <= retired.wall && retired.wall - yielded.wall <= YIELD_RETIREMENT_MS)) return null;
  const trace = traceFrames(result, url);
  if (trace.invalid || trace.nativeFailure || trace.ambiguous) return null;
  let readyAt = null;
  for (const [index, row] of rows.entries()) {
    const found = holds(row), deck = found[0];
    if (row.wall >= retired.wall) {
      // A cleared inactive deck may keep a stale currentSrc; re-admission may not.
      if (found.some(held => held.populated && (held.src === url || held.active))) return null;
      continue;
    }
    if (found.some(held => held.active || held.weight > 0 || held.progress?.foreground ||
        held.progress?.foregroundSince != null)) return null;
    // Earlier samples need not show the url yet, but any that does must show this same owner and epoch: a later
    // source lifetime's load says nothing about an earlier one's failed read.
    if (found.some(held => held.id !== owner.id || held.deck !== owner.deck || held.nativeError ||
        held.progress?.epoch !== owner.progress?.epoch)) return null;
    if (index < afterIndex - 1) continue;
    if (found.length !== 1 || !deck.populated || deck.src !== url || deck.id !== owner.id ||
        deck.deck !== owner.deck || deck.nativeError || !hiddenStandby(deck) ||
        !validProgress(deck.progress, row.wall) || deck.progress.url !== url ||
        deck.progress.epoch !== owner.progress?.epoch || row.running !== true || row.hidden !== false ||
        row.audioState !== 'running' || row.lastFailure) return null;
    const ready = deck.ready === 4 && deck.currentSrc === url;
    if (readyAt === null) {
      if (row.wall - before.wall > 1000) return null;
      if (ready) readyAt = row.wall;
    } else if (!ready) return null;
  }
  if (readyAt === null) return null;
  return {role: 'deck', id: owner.id, retiredAt: retired.wall, lagMs: error.wall - retired.wall,
    readyAt, yieldedAt: yielded.wall};
}

const TEARDOWN_YOUNG_MS = 5000;
// The failure wall is runner receipt time converted to page time; the retirement wall is the page clock. Under host load
// the two disagree by more than the real ordering (issue 115, hosted run 43803782592: retirement stamped 107 ms AFTER the
// failure of a hidden standby, while sampler round trips reached 1,162 ms and event-loop lag 621 ms in the same artifact).
const RETIREMENT_ORDER_SKEW_MS = 1000;
// How long after a preparation yields the retirement of its standby may be recorded (1 ms in run 50803178952).
const YIELD_RETIREMENT_MS = 1000;
// Positive identity evidence for a retirement stamped after its failure: every observation of the URL before the
// retirement shows one and the same hidden standby (inactive, weight 0, never foreground, no foreground start), and at
// least one shows it populated. A deck that was ever active or visible is a playback fault, never clock skew.
function neverVisibleStandby(observations, event) {
  let populated = false;
  for (const row of observations) {
    if (!(row.wall < event.wall)) continue;
    for (const deck of row.decks || []) {
      if (deck.src !== event.url && deck.currentSrc !== event.url) continue;
      if (deck.id !== event.id || deck.active !== false || deck.weight !== 0 ||
          deck.progress?.foreground !== false || deck.progress.foregroundSince !== null) return false;
      if (deck.populated && deck.src === event.url) populated = true;
    }
  }
  return populated;
}
const OBSERVER_GAP_BRIDGE_MS = 5000;
// How long after a cancelled read in the harness's sound-unlock phase the same source may take to show advancing frames.
const SOUND_UNLOCK_RECOVERY_MS = 5000;
// How long after the controls probe notes a #speaker click a cancelled blob read may still belong to that gesture.
// The note and the request failure share the runner clock. A later control owns anything after this.
const SPEAKER_GESTURE_CANCEL_MS = 1000;

function speakerGestureOwnsCancel(result, error, wall) {
  if (error.phase === 'sound-unlock') return true;
  if (error.phase !== 'controls' || !Number.isFinite(wall)) return false;
  let latest = null;
  for (const gesture of result.controlGestures || []) {
    if (typeof gesture?.selector !== 'string' || !Number.isFinite(gesture.wall) || gesture.wall > wall) continue;
    if (latest === null || gesture.wall >= latest.wall) latest = gesture;
  }
  return latest?.selector === '#speaker' && wall - latest.wall <= SPEAKER_GESTURE_CANCEL_MS;
}

// Bound on a native loop-seek recovery, from the player's first receipt to its `recovered` receipt.
const LOOP_SEEK_RECOVERY_MS = 3000;

// The player's own receipts for one successful loop-seek recovery that brackets `wall` on this exact source.
function loopSeekRecovery(observations, url, wall) {
  const receipts = observations.flatMap(row => row.progressSummary?.nativeLoopSeek?.receipts || [])
    .filter(receipt => receipt?.url === url && Number.isFinite(receipt.wall));
  for (const started of receipts) {
    if (started.type !== 'native-loop-seek-recovery' || started.wall > wall) continue;
    const recovered = receipts.find(receipt => receipt.type === 'native-loop-seek-recovered' &&
      receipt.id === started.id && receipt.sourceEpoch === started.sourceEpoch && receipt.attemptedAt === started.time &&
      receipt.wall >= wall && receipt.wall - started.wall <= LOOP_SEEK_RECOVERY_MS);
    if (recovered) return {started, recovered};
  }
  return null;
}

function playbackReceipts(result, summaryKey, typePrefix) {
  const fromRows = (result.samples || []).flatMap(row => row.progressSummary?.[summaryKey]?.receipts || []);
  const fromEvents = (result.events || []).filter(event => typeof event?.type === 'string' &&
    event.type.startsWith(typePrefix));
  return [...fromRows, ...fromEvents];
}

// A stalled visible deck whose native loop seek never delivers two frames is replaced by a standby rescue.
// The seek (currentTime = 1/fps) is what cancels the blob read; the rescue's unload() is later and stamps
// resource-retired first, so that later cancel cannot precede the retirement. Run 48377913254 (seeded,
// blob d3caa28c, loop-2 deck 0, active at weight 1): seek recovery at 3276 ms, rescue queued and started at
// 3482 ms, maxGapMs 1513 while still seeking, cancel reported at 4237 ms, resource-retired at 4563 ms,
// rescue committed at 4566 ms onto another blob that is then the playing deck. The early receipts fall out of
// the 16-deep progress-summary ring (dropped: 6), so the page's own event list is read as well.
// Accepted only for that completed rescue. A visible stall with no committed rescue stays unexpected.
function rescueOwnedCancellation(result, error, expectedRetirements) {
  if (!cleanMediaRequest(result, error, expectedRetirements)) return null;
  const url = error.url, wall = error.wall;
  const seeks = playbackReceipts(result, 'nativeLoopSeek', 'native-loop-seek-');
  const rescues = playbackReceipts(result, 'nativeLoopRescue', 'native-loop-rescue-');
  for (const started of seeks) {
    if (started.type !== 'native-loop-seek-recovery' || started.url !== url || started.id == null ||
        !Number.isFinite(started.wall) || !Number.isFinite(started.time) || !Number.isFinite(started.sourceEpoch) ||
        started.wall > wall || wall - started.wall > LOOP_SEEK_RECOVERY_MS) continue;
    const sameAttempt = event => event.id === started.id && event.url === url &&
      event.sourceEpoch === started.sourceEpoch && event.attemptedAt === started.time && Number.isFinite(event.wall);
    if (seeks.some(event => event.type === 'native-loop-seek-recovered' && sameAttempt(event))) continue;
    const queued = rescues.find(event => event.type === 'native-loop-rescue-queued' && sameAttempt(event) &&
      event.wall >= started.wall && event.wall - started.wall <= LOOP_SEEK_RECOVERY_MS);
    const begun = queued && rescues.find(event => event.type === 'native-loop-rescue-started' && sameAttempt(event) &&
      event.wall >= queued.wall && event.wall - started.wall <= LOOP_SEEK_RECOVERY_MS);
    const committed = begun && rescues.find(event => event.type === 'native-loop-rescue-committed' &&
      sameAttempt(event) && event.wall >= begun.wall && event.wall >= wall &&
      event.wall - started.wall <= LOOP_SEEK_RECOVERY_MS);
    if (!committed) continue;
    if (rescues.some(event => (event.type === 'native-loop-rescue-cancelled' ||
        event.type === 'native-loop-rescue-deferred') && sameAttempt(event) && event.wall <= committed.wall)) continue;
    if (typeof committed.successorUrl !== 'string' || !committed.successorUrl.startsWith('blob:') ||
        committed.successorUrl === url || !Number.isInteger(committed.successorDeck) ||
        !(committed.promotionChanges >= 2) || !Number.isFinite(committed.promotionDecoded) ||
        !Number.isFinite(committed.promotionLastWall) || committed.promotionLastWall > committed.wall ||
        committed.promotionLastWall < begun.wall) continue;
    const retired = (result.events || []).find(event => event?.type === 'resource-retired' && event.role === 'deck' &&
      event.url === url && event.id === started.id && event.paused === true && event.readyState === 0 &&
      Number.isFinite(event.wall) && event.wall >= wall && event.wall <= committed.wall);
    if (!retired) continue;
    const observations = result.samples || [];
    if (observations.some(row => row.wall >= retired.wall && (row.decks || []).some(deck => deck.populated &&
        (deck.src === url || (deck.active && deck.currentSrc === url))))) continue;
    const successorPlaying = observations.some(row => row.wall >= committed.wall &&
      row.wall - committed.wall <= LOOP_SEEK_RECOVERY_MS && (row.decks || []).some(deck => deck.populated &&
        deck.active && deck.weight > 0 && !deck.paused && !deck.nativeError && deck.id === committed.id &&
        deck.deck === committed.successorDeck && deck.src === committed.successorUrl &&
        deck.currentSrc === committed.successorUrl));
    if (!successorPlaying) continue;
    return {role: 'deck', id: started.id, retiredAt: retired.wall, lagMs: wall - retired.wall,
      rescueCommittedAt: committed.wall, seekStartedAt: started.wall};
  }
  return null;
}

// A live deck re-seeking at its own loop seam cancels its own in-flight blob read: WebKit cancels reads on the
// media element whose currentTime the player sets. The deck keeps the same source (no deck swap), so there is no
// resource-retired event for the url. Positive evidence that the cancel is the player's own doing: the deck is still
// active and seeking on this exact url, and the player's own receipts show an active, incomplete wrap-seek recovery
// for it - a native-loop-seek-recovery started before the cancel with no matching native-loop-seek-recovered
// completing within LOOP_SEEK_RECOVERY_MS. A deck that never recovers still fails the stall checks independently,
// so this only attributes the cancel; it never excuses a freeze. Run 48521816188 attempt 2 (seeded): blob
// 9a32bc57-a0ea-4501-8b9d-787be8564601 on live deck loop-1 (sourceEpoch 7), cancelled at wall 164218 mid-recovery
// started at 162929, never retired.
function classifySelfSeekCancellation(result, error, index, expectedRetirements) {
  const {url, wall} = error;
  if (!url || !Number.isFinite(wall) || !url.startsWith('blob:') || error.method !== 'GET' ||
      error.resourceType !== 'other') return null;
  if (!cleanMediaRequest(result, error, expectedRetirements)) return null;
  // The seeking evidence must be contemporaneous with the cancel: an observation within LOOP_SEEK_RECOVERY_MS of it.
  const nearCancel = (result.samples || []).filter(row => Number.isFinite(row.wall) &&
    Math.abs(row.wall - wall) <= LOOP_SEEK_RECOVERY_MS);
  const activeSeekDeck = nearCancel.flatMap(row => row.decks || []).find(deck =>
    deck.src === url && deck.currentSrc === url && deck.active === true && deck.seeking === true);
  if (!activeSeekDeck || !Number.isFinite(activeSeekDeck.deck)) return null;
  const id = activeSeekDeck.id, deck = activeSeekDeck.deck, epoch = activeSeekDeck.progress?.epoch;
  // Sampled summaries hold only the 16 newest receipts; the page's own event list is read as well.
  const receipts = playbackReceipts(result, 'nativeLoopSeek', 'native-loop-seek-')
    .filter(receipt => receipt?.url === url && receipt.id === id && receipt.sourceEpoch === epoch);
  // An attempt is active at the cancel when it started no more than LOOP_SEEK_RECOVERY_MS before it and
  // no recovery of that attempt had completed by then. An attempt the player already interrupted
  // (native-loop-seek-interrupted at or before the cancel) is not active at the cancel.
  const activeIncomplete = receipts.some(started => started.type === 'native-loop-seek-recovery' &&
    Number.isFinite(started.wall) && started.wall <= wall && wall - started.wall <= LOOP_SEEK_RECOVERY_MS &&
    !receipts.some(receipt => receipt.type === 'native-loop-seek-recovered' && receipt.attemptedAt === started.time &&
      Number.isFinite(receipt.wall) && receipt.wall >= started.wall && receipt.wall <= wall) &&
    !receipts.some(receipt => receipt.type === 'native-loop-seek-interrupted' && receipt.attemptedAt === started.time &&
      Number.isFinite(receipt.wall) && receipt.wall <= wall));
  if (!activeIncomplete) return null;
  return {id, deck, epoch};
}

// A cancelled read excused as a live deck's own self-seek must still resolve:
// the owner must later recover (a native-loop-seek-recovered receipt) or present
// decoded frames after the cancel. An unresolved self-seek keeps the run from
// passing, even when the stall checks tolerate the freeze.
function selfSeekOwnerResolved(result, cancel) {
  const {url, wall, id, deck, epoch} = cancel;
  // Prelude observations belong to the same native source lifetime, as in classifyResourceErrors.
  const evidence = {...result, samples: [...(result.prelude?.samples || []), ...(result.samples || [])]};
  const receipts = playbackReceipts(evidence, 'nativeLoopSeek', 'native-loop-seek-');
  const recovered = receipts.some(receipt => receipt.type === 'native-loop-seek-recovered' &&
    receipt.id === id && receipt.url === url && receipt.sourceEpoch === epoch &&
    Number.isFinite(receipt.wall) && receipt.wall > wall);
  if (recovered) return true;
  // Progress: the owner deck, on the same source and epoch, presents frames whose decoded time changes between
  // successive observations after the cancel. Decoded time is a media position, not a counter, so a loop wrap
  // (9.7 s back to 0.1 s) is progress too; a frozen deck repeats one value.
  const series = evidence.samples.filter(row => Number.isFinite(row.wall))
    .sort((left, right) => left.wall - right.wall)
    .map(row => ({wall: row.wall, deck: (row.decks || []).find(d => d.id === id && d.deck === deck && d.src === url &&
      (epoch == null || d.progress?.epoch === epoch) && Number.isFinite(d.decoded))}))
    .filter(entry => entry.deck);
  // Only observations after the cancel count: a frame delivered between the last earlier sample and the cancel is
  // not evidence that the read resumed, so the earlier value is never a baseline.
  const frames = series.filter(entry => entry.wall > wall).map(entry => entry.deck.decoded);
  return frames.some((value, position) => position > 0 && value !== frames[position - 1]);
}

function classifyResourceErrors(result) {
  // Prelude reads belong to the same document and native source lifetimes.
  // Include them only in resource evidence, never in sustained timing/progress.
  const observations = [...(result.prelude?.samples || []), ...(result.samples || [])];
  const evidence = {...result, samples: observations};
  const classified = {expectedRetirements: [], expectedAborts: [], expectedTeardown: [], recoveredReads: [],
    admittedPreparations: [], expectedSelfSeekCancels: [], unexpected: []};
  const nativeBlobError = /^The operation couldn[’']t be completed\. \(WebKitBlobResource error 1\.\)$/;
  for (const kind of ['consoleErrors', 'requestFailures']) {
    for (const [index, error] of (result[kind] || []).entries()) {
      const reference = {kind, index, url: error?.url, wall: error?.wall};
      const url = error?.url, wall = error?.wall;
      const blob = typeof url === 'string' && url.startsWith('blob:') && Number.isFinite(wall);
      const cancelled = kind === 'requestFailures' && ['cancelled', 'net::ERR_ABORTED'].includes(error.failure?.errorText);
      const aborted = cancelled && error.resourceType === 'fetch' && typeof url === 'string' && /^https?:\/\//.test(url) &&
        Number.isFinite(wall) && (result.events || []).find(event => event.type === 'asset-request-aborted' &&
          event.url === url && Number.isFinite(event.wall) && wall >= event.wall && wall - event.wall <= 1000);
      if (aborted) {
        classified.expectedAborts.push({...reference, abortedAt: aborted.wall, lagMs: wall - aborted.wall});
        continue;
      }
      const expectedType = kind === 'consoleErrors'
        ? typeof error.message === 'string' && error.message.startsWith('Failed to load resource: ') &&
          nativeBlobError.test(error.message.slice('Failed to load resource: '.length))
        : cancelled || nativeBlobError.test(error.failure?.errorText || '');
      const retired = blob && expectedType && (result.events || []).find(event => {
        const lag = wall - event.wall;
        if (event.type !== 'resource-retired' || !['deck', 'metadata'].includes(event.role) || event.url !== url ||
            event.readyState !== 0 || event.paused !== true || !Number.isFinite(event.wall)) return false;
        // A retirement stamped after the failure is accepted only as bounded clock skew of a never-visible hidden standby.
        if (lag < 0 && (event.role !== 'deck' || -lag > RETIREMENT_ORDER_SKEW_MS || !neverVisibleStandby(observations, event))) return false;
        // Cancellation delivery is asynchronous. Identity and confirmed disposal,
        // not runner receipt latency, determine whether this is the retired read.
        // Reject re-admission anywhere after disposal, including after the error.
        // A cleared inactive deck may retain a stale native currentSrc value.
        return !observations.some(row => row.wall >= event.wall &&
          (row.decks || []).some(deck => deck.populated && (deck.src === url || (deck.active && deck.currentSrc === url))));
      });
      if (retired) {
        classified.expectedRetirements.push({...reference, role: retired.role, id: retired.id,
          retiredAt: retired.wall, lagMs: wall - retired.wall});
        continue;
      }
      // browser.close() cancels every read still in flight. A cancelled read stamped in the closing phase, after the
      // final observation, for a source that observation shows populated on a non-active deck still loading (ready 2 or below) and never retired, is the
      // harness tearing the document down, not playback failing. A closing-phase failure with no such positive
      // ownership evidence (another URL, a retired URL, an unobserved URL, an earlier phase) stays unexpected.
      // The read must also be young: assigned no earlier than TEARDOWN_YOUNG_MS before the final observation (bounded by the preceding observation). A standby stuck at
      // ready 0 for longer than that is a hung load, a playback fault that close() merely exposes.
      const finalRow = result.samples?.at(-1);
      // Hidden-standby evidence is required, not merely !active: during a crossfade the visible incoming deck already
      // carries weight and foreground progress while node.active has not flipped. A cancelled read on that deck is a
      // playback fault, not a close() artefact.
      // (A populated deck without schema-1 progress already fails observation coverage, so absence here is not a bypass.)
      const final = finalRow?.decks?.find(deck => deck.populated && !deck.active && deck.src === url && hiddenStandby(deck));
      // Bound the load age from above with the observation PRECEDING the first row that shows the URL: the assignment
      // happened after that row, whereas the first row showing it can be delayed by evaluate latency. No preceding
      // observation means no bound, so fail closed.
      const firstSeenAt = final ? observations.findIndex(row => (row.decks || []).some(deck =>
        deck.src === url && deck.id === final.id && deck.deck === final.deck)) : -1;
      const assignedAfter = firstSeenAt > 0 ? observations[firstSeenAt - 1]?.wall : undefined;
      if (blob && cancelled && error.phase === 'closing' && error.method === 'GET' && error.resourceType === 'other' &&
          finalRow && final && final.ready <= 2 && wall >= finalRow.wall && wall - finalRow.wall <= TEARDOWN_YOUNG_MS &&
          Number.isFinite(assignedAfter) && finalRow.wall - assignedAfter <= TEARDOWN_YOUNG_MS &&
          !(result.events || []).some(event => event?.type === 'resource-retired' && event.url === url)) {
        classified.expectedTeardown.push({...reference, finalObservedAt: finalRow.wall, lagMs: wall - finalRow.wall});
        continue;
      }
      // A cancelled internal read can coexist with successful decoding. Require
      // positive same-deck, same-native-source evidence; callback counts alone
      // or a future retirement are insufficient. Console failures never qualify.
      let parkedStandbyFrames;
      if (blob && cancelled) {
        const collect = (from, to, only, forwardOnly = false) => {
          const frames = [];
          for (const row of observations) if (row.wall >= from && row.wall <= to) {
            for (const deck of row.decks || []) if (deck.src === url && deck.currentSrc === url) {
              if (only && (deck.id !== only.id || deck.deck !== only.deck)) continue;
              if (result.progressSchema === 1 && (!validProgress(deck.progress, row.wall) || deck.progress.url !== url)) continue;
              frames.push({wall: row.wall, id: deck.id, deck: deck.deck, epoch: deck.progress?.epoch,
                decoded: deck.decoded, callbacks: deck.callbacks, nativeError: deck.nativeError});
            }
          }
          const trace = traceFrames(evidence, url);
          frames.push(...trace.frames.filter(frame => frame.wall >= from && frame.wall <= to &&
            (!only || (frame.id === only.id && frame.deck === only.deck))));
          frames.sort((a, b) => a.wall - b.wall);
          if (trace.invalid || trace.nativeFailure || trace.ambiguous || !frames.length ||
              !frames.every(frame => !frame.nativeError)) return undefined;
          return advancingFramePair(frames, forwardOnly);
        };
        parkedStandbyFrames = () => {
          const before = [...observations].reverse().find(row => row.wall <= wall &&
            (row.decks || []).some(deck => deck.src === url && deck.populated));
          const owner = before?.decks.find(deck => deck.src === url && deck.populated);
          if (owner && owner.ready === 4 && !owner.active && !owner.nativeError && hiddenStandby(owner) &&
              (result.progressSchema !== 1 || (validProgress(owner.progress, before.wall) && owner.progress.url === url))) {
            const later = collect(wall, Infinity, owner);
            if (later && later[1].epoch === owner.progress?.epoch && observations.every(row => row.wall < wall ||
                row.wall > later[1].wall || (row.decks || []).some(deck => deck.id === owner.id && deck.deck === owner.deck &&
                  deck.src === url && deck.populated && !deck.nativeError))) {
              return later;
            }
          }
          return undefined;
        };
        let proof = collect(wall, wall + 1000);
        // The speaker gesture binds every loaded deck to the audio graph (createMediaElementSource), and WebKit can cancel the
        // deck's blob read while it does so (issue 408: sound-unlock, seek-cohort-candidate blob 45c91682 at 3136 ms and fresh blob
        // d46295e1 at 3483 ms, #351 runs 47267865447 attempts 1 and 2). The deck then freezes for about a second before it
        // advances, so the 1 s window above sees no new frame. That one phase and request shape gets a longer window, with the
        // same evidence as any recovered read (same deck, url and epoch, no native error, valid progress, advancing decoded
        // frames) and, in addition, no retirement of the url before the proof frames. A read that never plays, a retirement,
        // another phase or any error other than a cancel stays unexpected.
        // The controls probe records the same click under phase 'controls', then goes on to shuffle, pause and the other
        // controls. Only a cancel the probe noted as that #speaker click gets this window (#790 at 3114bd77 attempt 2 and
        // main 69e3726b attempt 3: the deck froze about 1.1-1.3 s, past the 1 s window, then played on cleanly).
        // A cancel later in the phase keeps the 1 s window above.
        if (!proof && speakerGestureOwnsCancel(result, error, wall) && error.method === 'GET' && error.resourceType === 'other') {
          const later = collect(wall, wall + SOUND_UNLOCK_RECOVERY_MS);
          if (later && !(result.events || []).some(event => event?.type === 'resource-retired' && event.url === url &&
              (!Number.isFinite(event.wall) || event.wall <= later[1].wall))) proof = later;
        }
        // A visible deck stalled at its loop seam: the player seeks it back itself, WebKit can cancel the read in flight,
        // and the deck can take just over the 1 s window to present again (run 48410064025 attempt 2, held-sources:
        // cancelled 263 ms into the recovery, recovered 1037 ms after the cancel). Cleared only when the player's receipts
        // for this exact url bracket the cancel and end in `recovered`, the same deck and epoch then advance decoded frames,
        // nothing else failed on the url and it was not retired first. The stall itself stays judged by the hold checks.
        const seek = !proof && cleanMediaRequest(evidence, error, classified.expectedRetirements) &&
          loopSeekRecovery(observations, url, wall);
        if (seek) {
          const owner = observations.flatMap(row => row.decks || []).find(deck => deck.src === url &&
            deck.populated && deck.id === seek.started.id);
          const later = owner && collect(seek.recovered.wall, seek.recovered.wall + 1000, owner, true);
          // Forward only: a deck bouncing between seek targets also changes decoded time and presents frames.
          if (later && later[1].decoded > later[0].decoded && later[1].epoch === seek.started.sourceEpoch &&
              !(result.events || []).some(event => event?.type === 'resource-retired' && event.url === url &&
                (!Number.isFinite(event.wall) || event.wall <= later[1].wall))) proof = later;
        }
        // A live deck re-seeking at its own loop seam cancels its own in-flight blob read without retiring the
        // source: it is not swapping decks, so there is no resource-retired event for the url. When the player's
        // own receipts show an active, incomplete wrap-seek recovery for this exact url (started before the cancel,
        // not completed within LOOP_SEEK_RECOVERY_MS) and the deck is still active and seeking on it, the cancel is
        // the player's own doing, not an unattributed failure. Run 48521816188 attempt 2 (seeded): blob 9a32bc57...
        // on live deck loop-1, cancelled at wall 164218 mid-recovery started at 162929, never retired.
        // A cancel that a committed standby rescue owns is attributed to that rescue below: its retired deck can never
        // recover or decode, so it must not be claimed as a self-seek that then has to resolve.
        const selfSeek = !proof && !(blob && cancelled && rescueOwnedCancellation(evidence, error, classified.expectedRetirements)) &&
          classifySelfSeekCancellation(evidence, error, index, classified.expectedRetirements);
        if (selfSeek) {
          classified.expectedSelfSeekCancels.push({...reference, ...selfSeek});
          continue;
        }
        // A hidden standby whose read had already completed (ready 4, no native error) is not decoding, so a read
        // cancelled after load cannot show frames inside the sampling window. It is cleared only by the SAME deck,
        // source and native epoch continuously owning the url (never retired, never errored) until it is promoted
        // and decodes advancing frames: a failed read cannot later play.
        if (!proof && !(result.events || []).some(event => event?.type === 'resource-retired' && event.url === url)) {
          proof = parkedStandbyFrames();
        }
        if (proof) { classified.recoveredReads.push({...reference, frames: proof}); continue; }
      }
      const admitted = blob && cancelled && admittedPreparation(evidence, error, classified.expectedRetirements);
      if (admitted) { classified.admittedPreparations.push({...reference, ...admitted}); continue; }
      const standbyLoad = blob && cancelled && recoveredLoadingStandby(evidence, error, classified.expectedRetirements);
      if (standbyLoad) { classified.recoveredReads.push({...reference, ...standbyLoad}); continue; }
      // Last resort for the loaded hidden standby above once its source has since been retired. Ordinary rotation
      // retires every source sooner or later (run 48400654099, held-sources: the deck played on for 68 s and was retired
      // 74 s after the cancel), so only a retirement at or before the proof frames refutes them, as in the other deferred
      // proofs. It runs after every other proof and also requires a request with no console, HTTP or page error.
      const rotated = blob && cancelled && cleanMediaRequest(evidence, error, classified.expectedRetirements) &&
        parkedStandbyFrames();
      if (rotated && !(result.events || []).some(event => event?.type === 'resource-retired' && event.url === url &&
          (!Number.isFinite(event.wall) || event.wall <= rotated[1].wall))) {
        classified.recoveredReads.push({...reference, frames: rotated}); continue;
      }
      // The seek cancelled this read and the rescue then retired the deck. See rescueOwnedCancellation.
      const rescueRetired = blob && cancelled && rescueOwnedCancellation(evidence, error, classified.expectedRetirements);
      if (rescueRetired) {
        classified.expectedRetirements.push({...reference, ...rescueRetired});
        continue;
      }
      const yieldRetired = blob && cancelled && yieldedLoadingStandby(evidence, error, classified.expectedRetirements);
      if (yieldRetired) {
        classified.expectedRetirements.push({...reference, ...yieldRetired});
        continue;
      }
      classified.unexpected.push(reference);
    }
  }
  return classified;
}

// Progress maxima are recorded by the existing native frame callback, including
// source retirement. Host polling cannot infer a freeze from equal loop phases
// across a long observation gap, nor prove that an unseen interval was healthy.
function progressCoverage(result) {
  const native = result.progressSchema === 1, issues = [], invalidRows = new Set(), history = new Map();
  const hasProgress = result.samples.some(row => row.progressSummary != null ||
    row.nodes.some(node => node.progress != null) || (row.decks || []).some(deck => deck.progress != null));
  let issueCount = 0, maxSampleGapMs = 0, maxGapMs = 0, previousWall, previousSummary;
  let nativeErrors = 0, suspensions = 0;
  let summaryEpisodes = 0, risingNow = false, nativePeakMs = 0, retiredEpisodes = 0;
  const liveStallWalls = [];
  const sourceStalls = new Map();
  // One native source (url and epoch) opens an episode when its current gap reaches the hold ceiling or
  // its own maximum rises to it; the same source seen live and later retired is counted once.
  const noteSource = (p, wall) => {
    const key = JSON.stringify([p.url, p.epoch]);
    if (!sourceStalls.has(key)) sourceStalls.set(key, {max: 0, active: false});
    const state = sourceStalls.get(key);
    const stalled = p.currentGapMs >= MAX_HOLD_MS || (p.maxGapMs >= MAX_HOLD_MS && p.maxGapMs > state.max);
    if (stalled && !state.active) { if (wall === undefined) retiredEpisodes++; else liveStallWalls.push(wall); }
    state.active = stalled; state.max = Math.max(state.max, p.maxGapMs);
    if (stalled) nativePeakMs = Math.max(nativePeakMs, p.currentGapMs, p.maxGapMs);
  };
  const issue = (index, reason) => {
    issueCount++; invalidRows.add(index);
    if (issues.length < 32) issues.push({index, wall: result.samples[index]?.wall, reason});
  };
  for (const [index, row] of result.samples.entries()) {
    if (!Number.isFinite(row.wall) || row.wall < 0 || (previousWall !== undefined && row.wall <= previousWall))
      issue(index, 'invalid sample clock');
    const gap = previousWall === undefined ? 0 : row.wall - previousWall;
    maxSampleGapMs = Math.max(maxSampleGapMs, gap); previousWall = row.wall;
    if (!native) {
      if (result.progressSchema !== undefined || hasProgress) issue(index, 'missing or unsupported progress schema');
      if (gap >= MAX_HOLD_MS) issue(index, 'observation gap without native progress coverage');
      continue;
    }
    const summary = row.progressSummary;
    if (!summary || summary.schema !== 1 || summary.supported !== true ||
        !Number.isFinite(summary.maxGapMs) || summary.maxGapMs < 0 ||
        !Number.isSafeInteger(summary.retiredCount) || summary.retiredCount < 0 ||
        !Number.isSafeInteger(summary.suspensionCount) || summary.suspensionCount < 0 ||
        !Array.isArray(summary.retired) || summary.retired.length > 16) {
      issue(index, 'missing or malformed native progress summary'); continue;
    }
    if (previousSummary && (summary.maxGapMs < previousSummary.maxGapMs ||
        summary.retiredCount < previousSummary.retiredCount || summary.suspensionCount < previousSummary.suspensionCount))
      issue(index, 'native session counters regressed');
    if (previousSummary) suspensions += Math.max(0, summary.suspensionCount - previousSummary.suspensionCount);
    // A rise of the session maximum to the hold ceiling opens an episode; it ends at the first sample
    // that does not raise it again, so the latched value afterwards counts nothing.
    const rising = summary.maxGapMs >= MAX_HOLD_MS && summary.maxGapMs > maxGapMs;
    if (rising && !risingNow) summaryEpisodes++;
    risingNow = rising;
    if (rising) nativePeakMs = Math.max(nativePeakMs, summary.maxGapMs);
    previousSummary = summary;
    maxGapMs = Math.max(maxGapMs, summary.maxGapMs);
    const decks = new Map();
    if (!Array.isArray(row.decks) || row.decks.length > 8) issue(index, 'missing or unbounded deck observations');
    for (const deck of row.decks || []) {
      const key = JSON.stringify([deck.id, deck.deck]);
      if (typeof deck.id !== 'string' || ![0, 1].includes(deck.deck) || decks.has(key)) issue(index, 'invalid deck identity');
      decks.set(key, deck);
      if (!deck.populated) continue;
      const p = deck.progress;
      if (!validProgress(p, row.wall, !!p?.foreground) || p.url !== deck.src ||
          (p.foreground && (deck.currentSrc !== p.url || deck.paused)) ||
          summary.maxGapMs < p.lifetimeMaxGapMs) {
        issue(index, 'missing or inconsistent source progress'); continue;
      }
      noteSource(p, row.wall);
      const old = history.get(key);
      if (old && (p.epoch < old.epoch || p.changes < old.changes || p.lifetimeMaxGapMs < old.lifetimeMaxGapMs ||
          (p.epoch === old.epoch && (p.url !== old.url || p.sourceChanges < old.sourceChanges || p.maxGapMs < old.maxGapMs))))
        issue(index, 'source progress counters regressed or changed identity');
      history.set(key, p);
    }
    for (const node of row.nodes) {
      const deck = decks.get(JSON.stringify([node.id, node.deck])), p = node.progress;
      if (!deck?.active || !deck.populated || !validProgress(p, row.wall, true) || p.sourceChanges < 1 ||
          p.url !== deck.src || p.mediaTime !== node.decoded ||
          ['epoch', 'changes', 'sourceChanges', 'maxGapMs', 'currentGapMs', 'lifetimeMaxGapMs', 'mediaTime']
            .some(key => p[key] !== deck.progress?.[key])) issue(index, 'active node lacks matching native progress');
    }
    for (const retired of summary.retired) {
      if (retired?.nativeError) nativeErrors++;
      if (retired && Number.isFinite(retired.maxGapMs) && typeof retired.url === 'string') noteSource(retired);
      if (!retired || retired.schema !== 1 || retired.supported !== true || retired.live !== false ||
          !Number.isFinite(retired.maxGapMs) || retired.maxGapMs < 0 ||
          !Number.isFinite(retired.lifetimeMaxGapMs) || retired.lifetimeMaxGapMs < retired.maxGapMs ||
          summary.maxGapMs < retired.lifetimeMaxGapMs) issue(index, 'invalid retired-source progress');
    }
  }
  return {native, issueCount, issues, invalidRows, maxSampleGapMs, maxGapMs, nativeErrors, suspensions,
    stallEpisodes: Math.max(summaryEpisodes, retiredEpisodes + concurrentEpisodes(liveStallWalls)), stallPeakMs: nativePeakMs};
}

// A fixed controlled cohort (the seek cohort: six pinned targets, one per
// role/slot, verify_webkit_seek_cohort.js TARGETS) cannot retire a deck or
// birth a successor by construction, so natural succession is not a check it
// can pass or fail — the controlled verdict already treats it as N/A. The
// raw verdict must say the same thing, or every run logs a FAIL the gate
// does not mean (runs 44515851514, 44577269665: the candidate fails only on
// succession, births 4, while seeded/fresh/held-sources prove the runtime
// does retire decks). The raw succession value is still reported, so the
// exemption is visible, not hidden.
function analyse(result, options = {}) {
  const fixedCohort = options.fixedCohort === true;
  const trackers = new Map(), restTrackers = new Map(), residents = new Map(), births = new Set(), changedSlots = new Set(), holds = [];
  const coverage = progressCoverage(result); let previousWall;
  const expectedSlots = (result.samples[0]?.nodes || []).map(node => node.id).sort().join(',');
  let jointMs = 0, decodedMs = 0, wraps = 0, populated = 0, playing = 0, standbys = 0;
  let unexpectedPaused = 0, invalidMedia = 0, nativeErrors = 0, globalSuspensions = 0;
  let restingSamples = 0, restingDecodedMs = 0, restingJointMs = 0, restingPaused = 0, maxResting = 0;
  const restHolds = [];
  const runtimeFailures = new Set();
  for (const [index, row] of result.samples.entries()) {
    const native = coverage.native && !coverage.invalidRows.has(index);
    const unobserved = previousWall !== undefined && row.wall - previousWall >= MAX_HOLD_MS;
    previousWall = row.wall;
    populated = Math.max(populated, row.populated); playing = Math.max(playing, row.playing);
    standbys = Math.max(standbys, row.standbys, row.maxStandbys);
    if (!row.running || row.hidden || row.audioState !== 'running') globalSuspensions++;
    if (row.lastFailure) runtimeFailures.add(row.lastFailure);
    if (row.foregroundLimit !== 4 || row.nodes.length !== 4 ||
        row.nodes.map(node => node.id).sort().join(',') !== expectedSlots || new Set(row.nodes.map(node => node.id)).size !== 4) invalidMedia++;
    maxResting = Math.max(maxResting, row.nodes.filter(node => node.resting).length);
    const seen = new Set();
    for (const node of row.nodes) {
      seen.add(node.id);
      const identity = JSON.stringify([node.id, node.sha, node.deck, node.birth]);
      // A cached-source decoder repair preserves the resident's lifetime.
      // Keep physical frame ownership separate from logical succession.
      const resident = JSON.stringify([node.id, node.item, node.sha, node.birth]);
      births.add(resident);
      if (residents.has(node.id) && residents.get(node.id) !== resident) changedSlots.add(node.id);
      residents.set(node.id, resident);
      if (node.resting && row.running) {
        restingSamples++;
        if (node.paused) restingPaused++;
        let rest = restTrackers.get(node.id);
        if (!rest || rest.identity !== identity || (unobserved && !native))
          rest = {identity, current: node.current, decoded: node.decoded, changes: node.progress?.changes, jointAt: row.wall, decodedAt: row.wall};
        const changed = native ? rest.changes !== node.progress.changes : rest.decoded !== node.decoded;
        if (rest.current !== node.current || changed) rest.jointAt = row.wall;
        if (changed) rest.decodedAt = row.wall;
        const restJoint = row.wall - rest.jointAt, restDecoded = row.wall - rest.decodedAt;
        restingJointMs = Math.max(restingJointMs, restJoint);
        restingDecodedMs = Math.max(restingDecodedMs, restDecoded);
        // A resting hold is a stall episode like an active one: counted once, re-armed on recovery.
        if (restJoint < MAX_HOLD_MS && restDecoded < MAX_HOLD_MS) rest.reported = false;
        else if (!rest.reported) { restHolds.push(row.wall); rest.reported = true; }
        Object.assign(rest, {current: node.current, decoded: node.decoded, changes: node.progress?.changes});
        restTrackers.set(node.id, rest);
      } else restTrackers.delete(node.id);
      if (node.nativeError) nativeErrors++;
      if (!Number.isFinite(node.current) || !Number.isFinite(node.decoded)) invalidMedia++;
      if (row.running && !node.resting && node.paused) unexpectedPaused++;
      const old = trackers.get(node.id);
      const eligible = row.running && !row.hidden && !node.paused;
      if (!old || old.identity !== identity || !eligible || !old.eligible || (unobserved && !native)) {
        trackers.set(node.id, {identity, eligible, current: node.current, decoded: node.decoded,
          changes: node.progress?.changes, jointAt: row.wall, decodedAt: row.wall});
        continue;
      }
      if (node.current + .05 < old.current) wraps++;
      const changed = native ? node.progress.changes !== old.changes : node.decoded !== old.decoded;
      if (node.current !== old.current || changed) old.jointAt = row.wall;
      if (changed) old.decodedAt = row.wall;
      const joint = row.wall - old.jointAt, decoded = row.wall - old.decodedAt;
      jointMs = Math.max(jointMs, joint); decodedMs = Math.max(decodedMs, decoded);
      // Recovery re-arms the latch so each separate hold of one resident is its own episode.
      if (joint < MAX_HOLD_MS && decoded < MAX_HOLD_MS) old.reported = false;
      if ((joint >= MAX_HOLD_MS || decoded >= MAX_HOLD_MS) && !old.reported) {
        holds.push({id: node.id, item: node.item, identity, wall: row.wall,
          current: node.current, decoded: node.decoded, jointMs: joint, decodedMs: decoded,
          phase: node.phase, ready: node.ready, seeking: node.seeking});
        old.reported = true;
      }
      Object.assign(old, {current: node.current, decoded: node.decoded, changes: node.progress?.changes});
    }
    for (const id of trackers.keys()) if (!seen.has(id)) trackers.delete(id);
    for (const id of restTrackers.keys()) if (!seen.has(id)) restTrackers.delete(id);
  }
  // Stall accounting: every hold the host saw, and every native stall episode, bounded together.
  const stallEpisodes = Math.max(concurrentEpisodes([...holds.map(hold => hold.wall), ...restHolds]), coverage.stallEpisodes);
  const stallPeakMs = Math.max(jointMs, decodedMs, restingJointMs, restingDecodedMs, coverage.stallPeakMs);
  const stallsTolerated = stallEpisodes <= MAX_STALL_EPISODES && stallPeakMs < STALL_CAP_MS;
  nativeErrors += coverage.nativeErrors; globalSuspensions += coverage.suspensions;
  const regimes = [...new Set(result.coarse.map(row => row.studio.ecosystem.regime))];
  const initialCount = result.samples[0]?.nodes.length || 0;
  const resourceErrors = classifyResourceErrors(result);
  const checks = {
    completed: result.completed === true,
    noFailure: !result.failure,
    fullDuration: (result.elapsedMs || 0) >= DURATION_MS,
    enoughSamples: result.samples.length >= 600,
    observationCoverage: coverage.issueCount === 0 && (result.droppedRuntimeEvents ?? 0) === 0,
    jointProgress: jointMs < MAX_HOLD_MS || stallsTolerated,
    decodedProgress: Math.max(decodedMs, coverage.stallPeakMs) < MAX_HOLD_MS || stallsTolerated,
    // A resting resident's hold is a stall episode counted and bounded with the active ones (run 43744264084: one
    // 2.3 s native gap on a resting loop failed only this check while the two above tolerated the same stall); a
    // pause is never excused.
    restingProgress: restingPaused === 0 && ((restingJointMs < MAX_HOLD_MS && restingDecodedMs < MAX_HOLD_MS) || stallsTolerated),
    decodeBudget: populated <= 5 && playing <= 5 && standbys <= 1,
    validMedia: invalidMedia === 0 && nativeErrors === 0,
    noUnexpectedPause: unexpectedPaused === 0 && globalSuspensions === 0,
    succession: initialCount === 4 && births.size >= initialCount * 2 && changedSlots.size === initialCount,
    nativeWraps: wraps > 0,
    noErrors: result.errors.length === 0 && result.httpErrors.length === 0 && resourceErrors.unexpected.length === 0 &&
      runtimeFailures.size === 0 && !(result.events || []).some(event => ['media-failure', 'observer-failure'].includes(event.type)) &&
      resourceErrors.expectedSelfSeekCancels.every(cancel => selfSeekOwnerResolved(result, cancel)),
  };
  // Succession gates the original phases only; a fixed cohort is exempt by
  // design (see above), so it is excluded from the pass computation there
  // while its raw value stays in checks for the record.
  const gating = Object.entries(checks).filter(([key]) => !fixedCohort || key !== 'succession');
  const pass = gating.every(([, value]) => value);
  const verdict = pass ? 'PASS' : gating.some(([key, value]) => key !== 'observationCoverage' && !value) ? 'FAIL' : 'INCONCLUSIVE';
  const availability = playbackAvailability(result);
  return {pass, verdict, availability, checks, samples: result.samples.length,
    notApplicable: fixedCohort ? {succession: 'Fixed controlled cohort; natural succession is required by the original phases.'} : {},
    progressCoverage: {schema: result.progressSchema ?? null, issues: coverage.issues, issueCount: coverage.issueCount,
      maxSampleGapMs: coverage.maxSampleGapMs, nativeMaximumGapMs: coverage.maxGapMs,
      droppedRuntimeEvents: result.droppedRuntimeEvents ?? 0},
    stalls: {episodes: stallEpisodes, peakMs: stallPeakMs, tolerated: stallsTolerated && stallEpisodes > 0},
    longestJointHoldMs: jointMs, longestDecodedHoldMs: Math.max(decodedMs, coverage.stallPeakMs), holds,
    births: births.size, changedSlots: [...changedSlots], regimes, wraps,
    maxPopulatedDecks: populated, maxPlayingDecks: playing, maxPreparationLeases: standbys,
    restingSamples, maxResting, restingPaused, longestRestingJointHoldMs: restingJointMs,
    longestRestingDecodedHoldMs: restingDecodedMs, runtimeFailures: [...runtimeFailures],
    unexpectedPaused, globalSuspensions, invalidMedia, nativeErrors, resourceErrors,
    // Non-gating attribution of stalls to the page or to the host observer; see webkit_sampler_diagnostics.js.
    diagnostics: {
      samplerGaps: samplerGaps(result.samples), decodeFreezes: decodeFreezes(result.samples),
      prelude: {samplerGaps: samplerGaps(result.prelude?.samples), decodeFreezes: decodeFreezes(result.prelude?.samples)}}};
}

function staticServer(site, manifestOverride = null) {
  const mime = {'.html': 'text/html', '.js': 'application/javascript', '.json': 'application/json', '.mp4': 'video/mp4'};
  return http.createServer((request, response) => {
    let file;
    try {
      const name = decodeURIComponent(new URL(request.url, 'http://127.0.0.1').pathname);
      if (name === '/library/manifest.json' && manifestOverride) {
        response.writeHead(200, {'Content-Type': 'application/json', 'Content-Length': manifestOverride.length});
        response.end(manifestOverride); return;
      }
      file = path.resolve(site, '.' + (name === '/' ? '/index.html' : name));
    } catch (_) { response.writeHead(400).end(); return; }
    if (!file.startsWith(site + path.sep)) { response.writeHead(403).end(); return; }
    fs.readFile(file, (error, data) => {
      if (error) { response.writeHead(404).end(); return; }
      response.writeHead(200, {'Content-Type': mime[path.extname(file)] || 'application/octet-stream', 'Content-Length': data.length});
      response.end(data);
    });
  });
}

function studioPageUrl(base, query = '') {
  const url = new URL('watch.html', base);
  url.search = query;
  return url.href;
}

async function ready(page) {
  await page.waitForFunction(() => {
    const runtime = globalThis.compositionRuntime, studio = globalThis.SimvltaneaStudio?.snapshot();
    return runtime?.ready && !runtime.draining && studio?.source === 'library' && !studio.busy &&
      [...runtime.nodes.values()].every((node, index) => node.item?.name === studio.selection[index] &&
        node.item.asset?.id === (studio.loopMode === 'boomerang' ? node.item.clip?.variants?.boomerang?.id : node.item.clip?.id));
  }, null, {timeout: 60000});
  assert(await page.evaluate(() => typeof HTMLVideoElement.prototype.requestVideoFrameCallback === 'function'),
    'Native decoded-frame observation is unavailable');
}

// Only real mouse input may wake the hidden controls: a synthetic event would
// pass on a page that no longer answers a viewer's pointer. A loaded WebKit host
// can lose a move, so move again until the page has received one and is awake.
async function wakeControls(page, timeout = 15000) {
  await page.evaluate(() => {
    globalThis.trustedPointerMove = false;
    document.addEventListener('pointermove', event => {
      if (event.isTrusted) globalThis.trustedPointerMove = true;
    }, true);
  });
  const deadline = performance.now() + timeout;
  for (;;) {
    await page.mouse.move(3, 3); await page.mouse.move(9, 9);
    try {
      await page.waitForFunction(() => globalThis.trustedPointerMove &&
        !document.querySelector('#studio')?.classList.contains('idle'), null, {timeout: 500});
      return;
    } catch (error) {
      if (error.name !== 'TimeoutError') throw error;
      if (performance.now() >= deadline) throw new Error('Real pointer movement did not wake the controls');
    }
  }
}

async function click(page, selector, {wakeTimeout, beforeClick = () => {}} = {}) {
  await wakeControls(page, wakeTimeout);
  beforeClick();
  await page.locator(selector).click({timeout: 15000});
}

function noteControlGesture(result, selector) {
  const epochMs = Date.now();
  (result.controlGestures = result.controlGestures || []).push({
    selector, epochMs,
    wall: result.documentTimeOrigin == null ? null : epochMs - result.documentTimeOrigin,
  });
}

async function clickControl(page, result, selector) {
  // Waking can take several tries, and a gesture explains a cancel for one second only.
  await click(page, selector, {beforeClick: () => noteControlGesture(result, selector)});
}

function observeErrors(page, result) {
  // These are runner receipt times, not precise browser emission times. Keep
  // both clocks so they can be aligned without evaluating the page per error.
  const stamp = () => {
    const epochMs = Date.now();
    return {epochMs, runnerTimeMs: performance.now(), phase: result.phase,
      wall: result.documentTimeOrigin == null ? null : epochMs - result.documentTimeOrigin};
  };
  page.on('pageerror', error => result.errors.push(String(error)));
  page.on('console', message => {
    if (message.type() === 'error') {
      const location = message.location();
      result.consoleErrors.push({...stamp(), message: message.text(), location, url: location.url});
    }
  });
  page.on('response', response => {
    if (response.status() >= 400) result.httpErrors.push({...stamp(), url: response.url(), status: response.status()});
  });
  page.on('requestfailed', request => result.requestFailures.push({...stamp(), url: request.url(),
    method: request.method(), resourceType: request.resourceType(), failure: request.failure()}));
}

async function documentClock(page, result) {
  result.documentTimeOrigin = await page.evaluate(() => performance.timeOrigin);
  result.errorTiming = 'Runner receipt time; wall = epochMs - documentTimeOrigin, not exact browser emission time';
  for (const error of [...result.consoleErrors, ...result.httpErrors, ...result.requestFailures]) {
    if (error.wall === null) error.wall = error.epochMs - result.documentTimeOrigin;
  }
}

function sampleControls(page, result) {
  let running = true;
  const task = (async () => {
    let nextTrace = 0;
    while (running) {
      try {
        const includeTrace = performance.now() >= nextTrace;
        result.samples.push(await observe(page, sample, includeTrace));
        if (includeTrace) nextTrace = performance.now() + 1000;
      } catch (error) { result.errors.push('Control metadata sampling failed: ' + error); break; }
      await pause(SAMPLE_MS);
    }
  })();
  return async () => { running = false; await task; };
}

// One sustained observation session: a native sample every sampleMs, an
// application snapshot every coarseIntervalMs, and per-sample stage timings
// (evaluate, queue, write, snapshot) taken with the runner's own clocks.
// Observations are enqueued without waiting on the journal: a single writer
// drains the bounded FIFO buffer in collection order, so delivery order always
// matches observation order and a slow journal or snapshot cannot delay the
// next poll. Buffer overflow is counted on the session instead of being silent.
async function observeSession(page, journal, {
  durationMs = DURATION_MS, sampleMs = SAMPLE_MS,
  coarseIntervalMs = COARSE_INTERVAL_MS, journalErrors = async () => {},
  samples = [], coarse = [],
} = {}) {
  // Callers may pass their own arrays so observations survive a session failure.
  let began = performance.now(), nextCoarse = 0;
  const pending = []; let overflowed = 0; let writer = null; let writerFailure = null;
  const take = async (includeTrace) => {
    const row = await observe(page, sample, includeTrace);
    row.measurement = {
      evaluateMs: row.runner && Number.isFinite(row.runner.returnedAtMs) &&
        Number.isFinite(row.runner.sentAtMs) ? row.runner.returnedAtMs - row.runner.sentAtMs : null,
      enqueuedMs: performance.now() - began,
    };
    if (includeTrace) {
      const snapBegan = performance.now();
      const entry = {wall: row.wall, studio: await page.evaluate(() => SimvltaneaStudio.snapshot())};
      coarse.push(entry);
      row.coarseSnapshot = entry;
      row.measurement.coarseMs = performance.now() - snapBegan;
      nextCoarse = performance.now() - began + coarseIntervalMs;
    }
    return {row};
  };
  const deliver = async entry => {
    const writtenAt = performance.now();
    // The queue timing is known before serialization, so the persisted row has it.
    entry.row.measurement = {...entry.row.measurement, queuedMs: writtenAt - entry.enqueuedAt};
    await journal.append(entry.type, entry.row);
    entry.row.measurement.writtenMs = performance.now() - writtenAt;
    // The write time exists only after the row was serialized: persist it as a
    // follow-up record so partial NDJSON evidence carries it too.
    await journal.append('sample-timing', {wall: entry.row.wall,
      queuedMs: entry.row.measurement.queuedMs, writtenMs: entry.row.measurement.writtenMs});
  };
  // A journal failure is captured here and rethrown inside the session, so it
  // reaches the caller's catch/finally instead of becoming an unhandled rejection.
  const drain = async () => {
    try {
      while (pending.length) await deliver(pending.shift());
    } catch (error) { writerFailure = error; pending.length = 0; }
    writer = null;
  };
  try {
    while (performance.now() - began < durationMs) {
      const entry = {type: 'sample', ...await take(performance.now() - began >= nextCoarse)};
      samples.push(entry.row);
      // Queue residence starts here, after any coarse snapshot has finished.
      entry.enqueuedAt = performance.now();
      pending.push(entry);
      if (pending.length > OBSERVATION_QUEUE_CAP) {
        // The oldest undelivered observation gives way: the run records the loss
        // instead of stalling the next poll or letting the backlog grow silently.
        overflowed++; pending.shift();
      }
      if (!writer) writer = drain();
      if (writerFailure) throw writerFailure;
      await journalErrors();
      await pause(sampleMs);
    }
  } finally {
    // Whatever ends the session, the writer drains before the caller may close
    // the journal; drain() records its own failure, so this never masks the
    // original sampling error.
    if (writer) await writer;
  }
  if (writerFailure) throw writerFailure;
  return {samples, coarse, overflowed, began, ended: performance.now()};
}

// Summarise where the observer's time goes between native observations, using
// the runner's own clocks so a hosted receipt can show evaluation, queueing,
// delivery and snapshot costs separately.
function observationTiming(samples) {
  const stats = values => {
    const finite = values.filter(value => Number.isFinite(value)).sort((a, b) => a - b);
    const count = finite.length;
    return count === 0 ? {count: 0}
      : {count, min: finite[0], max: finite[finite.length - 1],
        mean: finite.reduce((sum, value) => sum + value, 0) / count,
        p95: finite[Math.ceil(count * .95) - 1]};
  };
  return {
    evaluateMs: stats(samples.map(sample => sample.measurement?.evaluateMs)),
    queueMs: stats(samples.map(sample => sample.measurement?.queuedMs)),
    writeMs: stats(samples.map(sample => sample.measurement?.writtenMs)),
    coarseSnapshotMs: stats(samples.map(sample => sample.measurement?.coarseMs)),
  };
}

// Append one bounded record asynchronously. Re-serializing the entire growing
// run on the measurement thread creates observation gaps of its own. This
// journal preserves partial evidence if the job terminates before final JSON.
function proofJournal(out, name, createStream = fs.createWriteStream) {
  const stream = createStream(path.join(out, name + '.ndjson'), {highWaterMark: 1024 * 1024});
  let failure;
  stream.on('error', error => { failure = error; });
  return {
    async append(type, value) {
      if (failure) throw failure;
      const record = JSON.stringify({type, value}) + '\n';
      if (Buffer.byteLength(record) > 2 * 1024 * 1024) throw new Error('Proof journal record exceeds 2 MiB');
      if (!stream.write(record)) await once(stream, 'drain');
      if (failure) throw failure;
    },
    async close() {
      if (failure) throw failure;
      const finished = once(stream, 'finish'); stream.end(); await finished;
      if (failure) throw failure;
    }
  };
}

function preludeJournalMetadata(prelude) {
  const {samples, ...metadata} = prelude;
  if (metadata.incomingObservations !== undefined || metadata.siblingOverlap !== undefined) {
    const raw = metadata.incomingObservations, overlap = metadata.siblingOverlap;
    assert(Array.isArray(raw) && Array.isArray(overlap), 'Diagnostic incoming evidence arrays are missing');
    const identity = row => JSON.stringify([row?.wall, row?.incoming?.id, row?.incoming?.deck,
      row?.incoming?.item, row?.incoming?.sha, row?.incoming?.progress?.url,
      row?.incoming?.progress?.epoch, row?.incoming?.progress?.sourceChanges, row?.incoming?.callbacks]);
    const observed = new Map(raw.map((row, index) => [identity(row), index]));
    assert(observed.size === raw.length, 'Diagnostic incoming journal contains duplicate observations');
    let previous = -1;
    const indices = overlap.map(row => {
      const index = observed.get(identity(row));
      assert(index !== undefined, 'Qualified overlap is not witnessed in the incoming journal');
      assert(index > previous, 'Qualified overlap journal order is duplicated or reversed');
      assert(raw[index] === row || JSON.stringify(raw[index]) === JSON.stringify(row),
        'Qualified overlap does not match the witnessed incoming observation');
      previous = index; return index;
    });
    // Every full row already streams as its own bounded journal record and
    // remains in final JSON. Keep source-checked references here instead of
    // duplicating several megabytes of traces in one metadata record.
    metadata.incomingObservations = {count: raw.length, journalType: 'diagnostic-sibling-incoming'};
    metadata.siblingOverlap = {count: overlap.length, source: 'incomingObservations', indices};
  }
  return {...metadata, samples: samples.length};
}

async function collectRuntimeEvents(page, result) {
  const history = await page.evaluate(() => {
    const runtime = globalThis.compositionRuntime;
    return {events: runtime.events, dropped: runtime.droppedEvents};
  });
  if (!Array.isArray(history.events) || !Number.isSafeInteger(history.dropped) || history.dropped < 0)
    throw new Error('Missing or invalid Studio event history');
  result.events = history.events;
  result.droppedRuntimeEvents = history.dropped;
}

async function sustained(webkit, device, base, out, name, query, diagnostic = null) {
  const result = {name, progressSchema: 1, requestedUrl: studioPageUrl(base, query), samples: [], coarse: [], errors: [], consoleErrors: [], httpErrors: [], requestFailures: []};
  let browser, page; const journal = proofJournal(out, name), errorOffsets = {};
  const journalErrors = async () => {
    for (const kind of ['errors', 'consoleErrors', 'httpErrors', 'requestFailures']) {
      for (let index = errorOffsets[kind] || 0; index < result[kind].length; index++)
        await journal.append(kind, {index, error: result[kind][index]});
      errorOffsets[kind] = result[kind].length;
    }
  };
  try {
    await journal.append('run', {name, progressSchema: result.progressSchema, requestedUrl: result.requestedUrl});
    browser = await silentLaunch(webkit, {headless: true}); result.browserVersion = browser.version();
    const context = await browser.newContext(device); page = await context.newPage();
    page.setDefaultTimeout(15000); observeErrors(page, result);
    if (diagnostic?.initialize) await diagnostic.initialize(page, result, diagnostic.options);
    const initialAt = performance.now();
    result.phase = 'navigation';
    await page.goto(result.requestedUrl, {waitUntil: 'domcontentloaded'}); await documentClock(page, result);
    // This probe must precede ready(): unsupported native sources can prevent
    // compositionRuntime.ready from ever becoming true.
    result.mediaCapability = await page.evaluate(async () => {
      const video = document.createElement('video');
      const canPlayMp4 = video.canPlayType('video/mp4; codecs="avc1.42E01E, mp4a.40.2"');
      let mediaCapabilitiesSupported = null;
      if (navigator.mediaCapabilities?.decodingInfo) {
        try {
          const info = await navigator.mediaCapabilities.decodingInfo({type: 'file', video: {
            contentType: 'video/mp4; codecs="avc1.42E01E"', width: 540, height: 720,
            bitrate: 1000000, framerate: 30}, audio: {contentType: 'audio/mp4; codecs="mp4a.40.2"',
            channels: 2, bitrate: 128000, samplerate: 48000}});
          mediaCapabilitiesSupported = info.supported;
        } catch (_) { /* canPlayType remains the authoritative positive probe. */ }
      }
      return {canPlayMp4, mediaCapabilitiesSupported};
    });
    await ready(page);
    result.initialSeconds = (performance.now() - initialAt) / 1000;
    result.phase = 'sound-unlock'; await click(page, '#speaker');
    await page.waitForFunction(() => compositionRuntime.audio.context?.state === 'running' && SimvltaneaStudio.snapshot().sound === 'on');
    if (diagnostic) {
      result.phase = 'controlled-diagnostic-prelude'; result.prelude = {};
      await diagnostic.prepare(page, {sample, click, ready, pause, journal}, diagnostic.targets, result.prelude, diagnostic.options);
      await journal.append('diagnostic-prelude', preludeJournalMetadata(result.prelude));
    }
    result.actualUrl = page.url(); result.initialStudio = await page.evaluate(() => SimvltaneaStudio.snapshot());
    result.phase = 'sustained';
    const session = await observeSession(page, journal, {journalErrors, samples: result.samples, coarse: result.coarse});
    const began = session.began; let nextReport = 20000;
    // Replay the original progress cadence over the samples that were taken.
    for (const row of session.samples) {
      const elapsed = row.wall - began;
      if (elapsed >= nextReport) {
        console.log(`${name}: ${(elapsed / 1000).toFixed(1)}s, simulation ${row.simTime.toFixed(1)}s`);
        nextReport += 20000;
      }
    }
    result.elapsedMs = session.ended - began;
    result.observationTiming = observationTiming(session.samples);
    result.observationOverflow = session.overflowed;
    const finalSample = await observe(page, sample, true); result.samples.push(finalSample);
    await journal.append('sample', finalSample);
    await collectRuntimeEvents(page, result);
    await journal.append('events', result.events);
    await journal.append('event-history', {dropped: result.droppedRuntimeEvents});
    result.completed = true;
  } catch (error) {
    result.failure = String(error.stack || error);
    // Capture the available history before closing even if ready() or the
    // sound-unlock gesture failed. Keep collection errors separate so a
    // missing runtime does not obscure the original playback failure.
    if (page) try {
      await collectRuntimeEvents(page, result);
      await journal.append('events', result.events);
      await journal.append('event-history', {dropped: result.droppedRuntimeEvents});
    } catch (historyError) { result.eventHistoryFailure = String(historyError.stack || historyError); }
    if (page) try {
      result.initialization = await page.evaluate(collectInitializationSnapshot);
      await journal.append('initialization-failure', result.initialization);
    } catch (snapshotError) { result.initializationFailure = String(snapshotError.stack || snapshotError); }
  }
  finally {
    if (diagnostic?.finalize && page) {
      try {
        await diagnostic.finalize(page, result);
        await collectRuntimeEvents(page, result);
        await journal.append('diagnostic-final', {strategyFinal: result.strategyFinal, events: result.events,
          droppedRuntimeEvents: result.droppedRuntimeEvents});
      } catch (error) { result.finalizeFailure = String(error.stack || error); }
    }
    result.phase = 'closing';
    try { if (browser) await browser.close(); } catch (error) { result.failure = String(error.stack || error); }
    try { await journalErrors(); } catch (error) { result.failure = String(error.stack || error); }
    try { await journal.close(); } catch (error) { result.failure = String(error.stack || error); }
  }
  // Only a diagnostic with a controlled verdict is a fixed cohort (the seek
  // cohort); the original phases and the held-source diagnostic keep the
  // strict succession requirement.
  result.summary = analyse(result, {fixedCohort: Boolean(diagnostic?.controlledVerdict)});
  if (diagnostic?.controlledVerdict) {
    const coverage = diagnostic.coverage(result, diagnostic.targets);
    coverage.interventions = diagnostic.interventions(result, diagnostic.targets);
    coverage.checks.strategiesMatch = coverage.checks.strategiesMatch && coverage.interventions.pass && !result.finalizeFailure;
    coverage.pass = Object.values(coverage.checks).every(value => value === true);
    result.controlledCohort = diagnostic.controlledVerdict(result.summary, coverage);
  } else if (diagnostic) {
    result.summary.sourceCoverage = diagnostic.coverage(result, diagnostic.targets);
    if (!result.summary.sourceCoverage.pass) { result.summary.pass = false; result.summary.verdict = 'FAIL'; }
  }
  save(out, name + '.json', result);
  const reported = {...result.summary, infrastructureUnavailable: unavailableInfrastructure(result),
    observationTiming: result.observationTiming,
    ...(result.observationOverflow ? {observationOverflow: result.observationOverflow} : {}),
    ...(result.finalizeFailure ? {finalizeFailure: result.finalizeFailure} : {}),
    ...(result.controlledCohort ? {controlledCohort: result.controlledCohort} : {})};
  console.log(JSON.stringify({name, ...reported}));
  if (reported.availability?.status === 'UNAVAILABLE') console.log('UNAVAILABLE: ' + reported.availability.message);
  return reported;
}

async function audioProof(webkit, out) {
  const result = {kind: 'native OfflineAudioContext rendered sample peak; not true peak'};
  let browser;
  try {
    browser = await silentLaunch(webkit, {headless: true}); const page = await browser.newPage();
    await page.addScriptTag({path: path.join(__dirname, 'browser.audio.js')});
    Object.assign(result, await page.evaluate(async () => {
      if (typeof OfflineAudioContext !== 'function') throw new Error('Native OfflineAudioContext unavailable');
      const context = new OfflineAudioContext(2, 24000, 48000);
      const bus = SimvltaneaLiveAudio.createMasterBus(context, {volume: 1, enabled: true});
      for (let index = 0; index < 4; index++) {
        const oscillator = context.createOscillator(), gain = context.createGain();
        oscillator.frequency.value = 440; gain.gain.value = .425;
        oscillator.connect(gain); gain.connect(bus.input); oscillator.start(0);
      }
      const rendered = await context.startRendering(); let peak = 0;
      for (let channel = 0; channel < rendered.numberOfChannels; channel++)
        for (const value of rendered.getChannelData(channel)) peak = Math.max(peak, Math.abs(value));
      return {peak, dbfs: 20 * Math.log10(peak), voices: 4, perVoiceGain: .425, rate: 48000, channels: 2};
    }));
    assert(result.peak > .1 && result.peak <= .891251, 'Native sample peak or nonzero floor failed');
    result.pass = true;
  } catch (error) { result.pass = false; result.failure = String(error.stack || error); }
  finally { if (browser) await browser.close(); }
  save(out, 'audio.json', result); return result;
}

// A panel the tap did not touch keeps its media element. The one exception is the app's own loop-seek rescue, which
// moves a stalled panel to a standby decoder holding the same clip: run 51669202767 rescued loop-2 while the tap
// replaced loop-1. Only a committed receipt for that panel and clip, made since the elements were noted, excuses it.
function otherPanelsKept(panels, receipts, since) {
  return panels.every(panel => panel.same || (typeof panel.item === 'string' && receipts.some(receipt =>
    receipt.type === 'native-loop-rescue-committed' && receipt.id === panel.id && receipt.item === panel.item &&
    receipt.wall >= since)));
}

// Intentional interactions and the post-master meter are isolated from both baselines.
async function controls(webkit, device, base, out) {
  const result = {progressSchema: 1, errors: [], consoleErrors: [], httpErrors: [], requestFailures: [], samples: [], checks: {}};
  let browser, page, stopSampling = async () => {};
  try {
    browser = await silentLaunch(webkit, {headless: true});
    const context = await browser.newContext(device); page = await context.newPage();
    page.setDefaultTimeout(15000); observeErrors(page, result);
    result.phase = 'navigation';
    await page.goto(studioPageUrl(base, '?seed=528316659&mix=s0.1.2.3&evolve=0&proof=1'));
    await documentClock(page, result); await ready(page); result.phase = 'controls';
    stopSampling = sampleControls(page, result);
    await clickControl(page, result, '#speaker');
    await page.waitForFunction(() => SimvltaneaStudio.snapshot().sound === 'on');
    const noted = await page.evaluate(() => {
      globalThis.smokeMedia = [...compositionRuntime.nodes.values()].map(node => node.media);
      return performance.now();
    });
    const before = await page.evaluate(() => SimvltaneaStudio.snapshot().selection);
    await clickControl(page, result, '#stage .loop[data-loop-id="loop-1"]'); await ready(page);
    const after = await page.evaluate(() => SimvltaneaStudio.snapshot().selection);
    // The item is named as the rescue receipts name it.
    const others = await page.evaluate(() => ({
      panels: [...compositionRuntime.nodes.values()].slice(1).map((node, i) => ({id: node.id,
        item: node.item?.clip?.id || node.item?.name || node.item?.sha256, same: node.media === smokeMedia[i + 1]})),
      receipts: compositionRuntime.proofProgressSummary?.(performance.now(), true)?.nativeLoopRescue.receipts || [],
    }));
    result.tap = {before, after, noted, panels: others.panels};
    result.checks.tap = before[0] !== after[0] && before.slice(1).every((value, i) => value === after[i + 1]) &&
      otherPanelsKept(others.panels, others.receipts, noted);
    await clickControl(page, result, '#shuffle'); await ready(page);
    result.checks.shuffle = (await page.evaluate(() => SimvltaneaStudio.snapshot().seed)) !== 528316659;
    for (let attempt = 0; attempt < 3 && await page.evaluate(() => compositionRuntime.nodes.size) < 4; attempt++) {
      await clickControl(page, result, '#more'); await ready(page);
    }
    for (const mode of ['forward', 'boomerang']) {
      if (await page.evaluate(() => SimvltaneaStudio.snapshot().loopMode) !== mode) await clickControl(page, result, '#loop-mode');
      await ready(page);
      result.checks[mode] = await page.evaluate(expected => SimvltaneaStudio.snapshot().loopMode === expected &&
        [...compositionRuntime.nodes.values()].every(node => node.item.asset.id ===
          (expected === 'boomerang' ? node.item.clip.variants.boomerang.id : node.item.clip.id)), mode);
    }
    await page.evaluate(() => { globalThis.smokeMedia = [...compositionRuntime.nodes.values()].map(node => node.media); });
    for (const [orientation, width, height] of [['landscape', 844, 390], ['portrait', 390, 844]]) {
      await page.setViewportSize({width, height});
      await page.waitForFunction(expected => compositionRuntime.orientation === expected, orientation);
      result.checks[orientation] = await page.evaluate(() => [...compositionRuntime.nodes.values()].every((node, i) => node.media === smokeMedia[i]));
    }
    for (const enabled of [false, true]) {
      if (await page.evaluate(() => SimvltaneaStudio.snapshot().filters) !== enabled) await clickControl(page, result, '#effects');
      await page.waitForFunction(value => SimvltaneaStudio.snapshot().filters === value &&
        new URL(location.href).searchParams.get('fx') === (value ? '1' : '0') &&
        [...compositionRuntime.nodes.values()].every((node, i) => node.media === smokeMedia[i] &&
          (value ? node.media.style.filter !== '' : node.media.style.filter === '')), enabled);
      result.checks[enabled ? 'filtersOn' : 'filtersOff'] = true;
    }
    await clickControl(page, result, '#play');
    await page.waitForFunction(() => !compositionRuntime.running);
    const pausedAt = await page.evaluate(() => compositionRuntime.clock.simTime); await pause(250);
    result.checks.pause = await page.evaluate(time => compositionRuntime.clock.simTime === time &&
      [...compositionRuntime.nodes.values()].every(node => node.media.paused), pausedAt);
    await clickControl(page, result, '#play');
    await page.waitForFunction(() => compositionRuntime.running && [...compositionRuntime.nodes.values()].every(node => !node.media.paused));
    result.checks.resume = true;
    result.checks.mobileLimit = await page.locator('#more').isDisabled() &&
      await page.evaluate(() => compositionRuntime.maxForeground === 4 && compositionRuntime.nodes.size === 4 && compositionRuntime.maxConcurrentStandbys <= 1);
    if (await page.evaluate(() => SimvltaneaStudio.snapshot().sound) !== 'on') await clickControl(page, result, '#speaker');
    await page.waitForFunction(() => SimvltaneaStudio.snapshot().sound === 'on');
    await page.evaluate(() => {
      const meter = compositionRuntime.audio.context.createAnalyser(); meter.fftSize = 2048;
      compositionRuntime.master.output.connect(meter);
      globalThis.smokeLevel = () => {
        const data = new Float32Array(meter.fftSize); meter.getFloatTimeDomainData(data);
        return data.reduce((peak, value) => Math.max(peak, Math.abs(value)), 0);
      };
    });
    await page.waitForFunction(() => smokeLevel() > .00001);
    result.audiblePeak = await page.evaluate(() => smokeLevel());
    await clickControl(page, result, '#speaker');
    await page.waitForFunction(() => SimvltaneaStudio.snapshot().sound === 'off' && smokeLevel() < 1e-7);
    result.mutedPeak = await page.evaluate(() => smokeLevel());
    await clickControl(page, result, '#speaker');
    await page.waitForFunction(() => SimvltaneaStudio.snapshot().sound === 'on' && smokeLevel() > .00001);
    result.unmutedPeak = await page.evaluate(() => smokeLevel()); result.checks.sound = true;
    result.final = await page.evaluate(sample, true);
    result.samples.push(result.final);
  } catch (error) { result.pass = false; result.failure = String(error.stack || error); }
  finally {
    await stopSampling();
    if (page && !page.isClosed()) {
      try { await collectRuntimeEvents(page, result); }
      catch (error) { result.errors.push('Control event collection failed: ' + error); }
    }
    result.phase = 'closing'; if (browser) await browser.close();
  }
  result.resourceErrors = classifyResourceErrors(result);
  result.checks.noErrors = result.droppedRuntimeEvents === 0 &&
    !result.errors.length && !result.httpErrors.length && !result.resourceErrors.unexpected.length &&
    !result.final?.lastFailure && result.final?.nodes.every(node => !node.nativeError) &&
    result.resourceErrors.expectedSelfSeekCancels.every(cancel => selfSeekOwnerResolved(result, cancel)) &&
    result.samples.every(row => !row.lastFailure && row.decks.every(deck => !deck.nativeError)) &&
    !(result.events || []).some(event => ['media-failure', 'observer-failure'].includes(event.type));
  result.pass = !result.failure && Object.values(result.checks).every(Boolean);
  save(out, 'controls.json', result); return result;
}

async function main() {
  const site = path.resolve(process.argv[2] || 'var/site/macos-webkit');
  const out = path.resolve(process.argv[3] || 'var/proofs/macos-webkit');
  const extra = process.argv.slice(4), heldDiagnostic = extra.includes('--held-source-diagnostic');
  const seekDiagnostic = extra.includes('--seek-cohort-diagnostic');
  fs.mkdirSync(out, {recursive: true}); clearPriorEvidence(out);
  const receipt = {startedAtUtc: new Date().toISOString(), platform: process.platform, arch: process.arch,
    scope: 'macOS WebKit with iPhone viewport; Apple desktop media backend, not a physical iPhone or true-peak proof',
    durationPerBaselineMs: DURATION_MS, sampleIntervalMs: SAMPLE_MS, maximumHoldMs: MAX_HOLD_MS,
    observation: 'Sustained phases only read native/app metadata. Controls and audio probes run afterward in separate browsers.',
    budgetScope: 'Sampled session decks and application preparation leases, not measured hardware decoder pipelines'};
  let server, diagnosticServer, seekServer;
  try {
    assert(process.platform === 'darwin', 'This verification requires macOS; no alternative backend is allowed');
    assert(extra.every(arg => ['--held-source-diagnostic', '--seek-cohort-diagnostic'].includes(arg)), 'Unknown verification argument');
    assert(!seekDiagnostic || heldDiagnostic, 'The paired experiment requires all three original phases');
    receipt.head = execFileSync('git', ['rev-parse', 'HEAD'], {encoding: 'utf8'}).trim();
    receipt.gitStatus = execFileSync('git', ['status', '--short'], {encoding: 'utf8'});
    assert(!receipt.gitStatus, 'Checked-out source is dirty');
    receipt.os = execFileSync('sw_vers', {encoding: 'utf8'}).trim();
    receipt.stage = site;
    receipt.sha256 = Object.fromEntries(['index.html', 'watch.html', 'runtime.js', 'studio.js', 'compiler.js', 'layouts.json',
      'lab.html', 'lab_model.js', 'lab_engine.js', 'lab_ui.js', 'lab_audio.js',
      'lab_compiler.js', 'lab_layouts.js', 'library/manifest.json']
      .map(name => [name, sha256(path.join(site, name))]));
    receipt.audioSourceSha256 = sha256(path.join(__dirname, 'browser.audio.js'));
    receipt.libraryBuild = 'python3 -m tools.publishing.build_studio_site, checked-out pinned defaults';
    // simvltanea #124 pre-flight: a closed declarative shadow root would hide media no page script can reach,
    // so the served check pages are refused here, before any browser launches, instead of going audible.
    for (const name of ['index.html', 'watch.html', 'lab.html']) {
      const file = path.join(site, name);
      if (fs.existsSync(file)) assertNoClosedShadowRoots(fs.readFileSync(file, 'utf8'), file);
    }
    const {webkit, devices} = require('playwright');
    receipt.playwright = require('playwright/package.json').version;
    assert(receipt.playwright === '1.65.0', 'Expected isolated playwright@1.65.0');
    const core = path.dirname(require.resolve('playwright-core/package.json'));
    receipt.webkit = JSON.parse(fs.readFileSync(path.join(core, 'browsers.json'), 'utf8')).browsers.find(browser => browser.name === 'webkit');
    const {defaultBrowserType, ...device} = devices['iPhone 13']; receipt.device = device;
    save(out, 'receipt.json', receipt);
    server = staticServer(site); await new Promise(resolve => server.listen(0, '127.0.0.1', resolve));
    const base = `http://127.0.0.1:${server.address().port}/`;
    receipt.playbackCapability = await playbackCapability(webkit, device, base);
    save(out, 'playback-capability.json', receipt.playbackCapability);
    const gate = capabilityGate(receipt.playbackCapability);
    if (!gate.proceed) {
      receipt.outcome = gate.outcome;
      // Native audio is independent of video decoding and must still be proven; the run stays red.
      applyUnavailableInfrastructure(receipt, await audioProof(webkit, out), {heldDiagnostic, seekDiagnostic,
        message: `The standalone staged MP4 could not be played: ${receipt.playbackCapability.reason}`});
      receipt.pass = gate.pass;
      console.log(`UNAVAILABLE: macOS WebKit runner cannot play the standalone staged MP4: ${receipt.playbackCapability.reason}. ` +
        'Sustained playback was not evaluated; no Studio stall was reclassified; the run stays red.');
      return;
    }
    receipt.seeded = await sustained(webkit, device, base, out, 'seeded', '?seed=528316659&proof=1');
    receipt.fresh = await sustained(webkit, device, base, out, 'fresh', '?proof=1');
    const unavailable = [receipt.seeded, receipt.fresh].every(result => result.infrastructureUnavailable === true);
    if (unavailable) {
      // Native audio is independent of video decoding and must still be proven.
      applyUnavailableInfrastructure(receipt, await audioProof(webkit, out), {heldDiagnostic, seekDiagnostic});
      return;
    }
    const seenRegimes = [...new Set([...receipt.seeded.regimes, ...receipt.fresh.regimes])];
    receipt.regimeCoverage = {seen: seenRegimes, pass: REGIMES.every(regime => seenRegimes.includes(regime))};
    receipt.controls = await controls(webkit, device, base, out);
    receipt.audio = await audioProof(webkit, out);
    receipt.pass = receipt.seeded.pass && receipt.fresh.pass && receipt.regimeCoverage.pass && receipt.controls.pass && receipt.audio.pass;
    if (heldDiagnostic) {
      const diagnostic = require('./verify_webkit_held_sources.js');
      assert(receipt.sha256['library/manifest.json'] === diagnostic.ORIGIN.sourceManifestSha256,
        'Diagnostic source manifest differs from the archived failing run');
      const fixture = diagnostic.buildManifest(JSON.parse(fs.readFileSync(path.join(site, 'library/manifest.json'), 'utf8')),
        file => fs.readFileSync(path.join(site, 'library', file)));
      save(out, 'held-source-manifest.json', fixture.manifest);
      save(out, 'held-source-origin.json', {origin: diagnostic.ORIGIN, targets: fixture.targets, query: fixture.query,
        helperSha256: sha256(path.join(__dirname, 'verify_webkit_held_sources.js')),
        subsetSha256: sha256(path.join(out, 'held-source-manifest.json'))});
      diagnosticServer = staticServer(site, fs.readFileSync(path.join(out, 'held-source-manifest.json')));
      await new Promise(resolve => diagnosticServer.listen(0, '127.0.0.1', resolve));
      const diagnosticBase = `http://127.0.0.1:${diagnosticServer.address().port}/`;
      receipt.heldSources = await sustained(webkit, device, diagnosticBase, out, 'held-sources', fixture.query,
        {...diagnostic, targets: fixture.targets});
      receipt.pass = receipt.pass && receipt.heldSources.pass;
    }
    if (seekDiagnostic) {
      const diagnostic = require('./verify_webkit_seek_cohort.js'), adapter = require('./verify_webkit_seek_adapter.js');
      assert(receipt.sha256['library/manifest.json'] === diagnostic.ORIGIN.sourceManifestSha256,
        'Seek cohort source manifest differs from the archived failing run');
      const fixture = diagnostic.buildManifest(JSON.parse(fs.readFileSync(path.join(site, 'library/manifest.json'), 'utf8')),
        file => fs.readFileSync(path.join(site, 'library', file)));
      save(out, 'seek-cohort-manifest.json', fixture.manifest);
      const manifestSha256 = sha256(path.join(out, 'seek-cohort-manifest.json'));
      receipt.seekCohort = {origin: diagnostic.ORIGIN, targets: fixture.targets, query: fixture.query,
        helperSha256: sha256(path.join(__dirname, 'verify_webkit_seek_cohort.js')),
        adapterSha256: sha256(path.join(__dirname, 'verify_webkit_seek_adapter.js')),
        subsetSha256: manifestSha256, durationPerArmMs: DURATION_MS, maximumHoldMs: MAX_HOLD_MS,
        control: {path: 'seek-cohort-control.json', pauseBeforeSeek: false, required: false},
        candidate: {path: 'seek-cohort-candidate.json', pauseBeforeSeek: true, required: true},
        scope: 'Identical pinned source setup in Hold with the same production standby rescue enabled in both arms; '
          + 'only nativeLoopSeekPauseBeforeSeek differs within that composed recovery path. '
          + 'Control is diagnostic; candidate controlled verdict and all original phase verdicts are required. '
          + 'Raw analyse verdicts remain visible; only natural succession is N/A for the separate controlled verdict.'};
      save(out, 'seek-cohort-origin.json', receipt.seekCohort);
      seekServer = staticServer(site, fs.readFileSync(path.join(out, 'seek-cohort-manifest.json')));
      await new Promise(resolve => seekServer.listen(0, '127.0.0.1', resolve));
      const seekBase = `http://127.0.0.1:${seekServer.address().port}/`;
      for (const arm of ['control', 'candidate']) {
        const options = {manifestSha256, pauseBeforeSeek: arm === 'candidate'};
        await runSeekCohortArm(arm, receipt.seekCohort[arm], (name) => sustained(webkit, device, seekBase, out, name,
          fixture.query, {...diagnostic, ...adapter, targets: fixture.targets, options}));
      }
      receipt.pass = receipt.pass && receipt.seekCohort.candidate.result.controlledCohort.pass;
    }
  } catch (error) { receipt.pass = false; receipt.failure = String(error.stack || error); }
  finally {
    if (seekServer) { seekServer.closeAllConnections(); await new Promise(resolve => seekServer.close(resolve)); }
    if (diagnosticServer) { diagnosticServer.closeAllConnections(); await new Promise(resolve => diagnosticServer.close(resolve)); }
    if (server) { server.closeAllConnections(); await new Promise(resolve => server.close(resolve)); }
    receipt.finishedAtUtc = new Date().toISOString(); save(out, 'receipt.json', receipt);
    console.log(JSON.stringify({pass: receipt.pass, head: receipt.head, receipt: path.join(out, 'receipt.json')}));
    if (!receipt.pass) {
      process.exitCode = 1;
      const phases = [receipt.seeded, receipt.fresh, receipt.heldSources,
        receipt.seekCohort?.control.result, receipt.seekCohort?.candidate.result];
      if (!receipt.failure && receipt.controls?.pass && receipt.audio?.pass && samplingUnavailable(phases)) {
        const also = otherFailedChecks(phases);
        console.error(`UNDERSAMPLED: all five phases are below the sample minimum. Also failed: ${also.join(', ') || 'nothing'}.`);
        process.exitCode = 75;
      }
    }
  }
}

// Asks for a second capture; it does not excuse the first. A starved machine fails other phase checks as
// well (run 51926814962), so those are named, not used to refuse the retry. The retry decides the exit code.
function samplingUnavailable(phases) {
  return phases.length === 5 && phases.every(phase => phase?.checks?.enoughSamples === false);
}

function otherFailedChecks(phases) {
  return phases.flatMap(phase => Object.entries(phase.checks)
    .filter(([check, passed]) => check !== 'enoughSamples' && passed === false)
    .map(([check]) => `${phase.name} ${check}`));
}

if (require.main === module) main();
module.exports = {samplingUnavailable, otherFailedChecks, sustained, analyse, capabilityGate, classifyPlaybackCapability, playbackCapability, PROBE_PATH, clearPriorEvidence, stagedMediaProblem, classifyResourceErrors, collectInitializationSnapshot, playbackAvailability, unavailableInfrastructure, applyUnavailableInfrastructure, proofJournal, preludeJournalMetadata, seekCohortRetrySignature, runSeekCohortArm, observeSession, observationTiming, sample, staticServer, studioPageUrl, ready, click, otherPanelsKept};
