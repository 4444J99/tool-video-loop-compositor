/* Controlled native diagnostic only; never loaded by Studio or deployed. */
'use strict';
const crypto = require('node:crypto');
const {libraryClips} = require('./browser.studio.js');
const {observe} = require('./webkit_sampler_diagnostics.js');
const TARGETS = Object.freeze([
  {id: '107936da1aae', role: 'held', sha256: '114d579e74bce64d59232b017a29584c5c6226d33e73f1965208bb7027ccce65',
    forwardSha256: '107936da1aae2c87657072e72487b74c3ec15e647304a3e974bc10b93d015b5d'},
  {id: '2f00e7f10d19', role: 'held', sha256: '6ce069d9b8fce7ef623021e7cb06205c5b794ea189af5ddbce7e63242e1f9062',
    forwardSha256: '2f00e7f10d194e19599f683cb2261a151c323d6eb6ff64a4ed5f59e4689875e5'},
  {id: '443fbc2c885a', role: 'held', sha256: '714ec3a120ab952fd1625d83a0d52ec135e662178a3c71014475c10a5e1adce0',
    forwardSha256: '443fbc2c885a4a1ea24190ff7e73c56fee41b7a45ded92ef541c1de82ff9949a'},
  {id: 'c1d21417eede', role: 'held', sha256: 'b8d233295b6c68c937310d7b59cdc6edef4474e1a92f1891e5f5a64db582a506',
    forwardSha256: 'c1d21417eedea36d1f50166d020eec5999f8ba384995f8594ad6c1a0d9a50b52'},
  {id: '37b398494e0d', role: 'predecessor', sha256: '83e5a36f7b84948bb702d07ecf7991c6febe930064f9df523265d885868d37d7',
    forwardSha256: '37b398494e0de645ced7593ffb3490bea3aa2ec76b7de99d1780784a6146e66c'},
]);
const ORIGIN = Object.freeze({run: '42431559354', artifact: '13597902240',
  artifactSha256: 'da5959ad179bf7bb4a942605edac0f859df70cf6fd0dfd76097d8d572a88d193',
  head: '5dc225a87684012a529bad97770e10a8883d3585', sample: 'seeded.json',
  holdStartWall: 131094, holdEndWall: 133742, observations: 17, maxSampleGapMs: 294,
  sourceManifestSha256: '1f609598f0d7e6d84fe3ee53f9cbef1e17723aa4f833240ad4135905afdf6f89',
  libraryUrl: 'https://158c6ce9.loop-compositor-studio.pages.dev/library/'});
// A native decoder stall of about two seconds is real but transient: the running
// maximum (maxGapMs) then stays latched at that value for the rest of the source's
// life. Validity is therefore judged on the *recent* signal: a sample is a stall
// sample when the current gap is at the ceiling or the maximum has just risen to it.
// A bounded number of short stall runs is tolerated; a decoder that stays frozen
// (one that reaches the native cap) or stalls repeatedly (many episodes) still fails.
// A populated deck briefly reporting HAVE_NOTHING during a host-wide media backend
// reset is treated as a stall sample, not as a broken source: it proves no frame,
// joins the same bounded episode, and a repeated or unbounded reset still fails.
// A reset with no decoded progress after it does not pass, whatever was proven before.
const OBSERVATION_LIMIT_MS = 10000;
const GAP_CEILING_MS = 2000, GAP_CAP_MS = 4000, MAX_STALL_EPISODES = 2;
function stallStep(state, current, max, unavailable = false) {
  // A completed stall is bounded too: a long one that recovered before it was sampled still fails.
  if (![current, max].every(gap => Number.isFinite(gap) && gap >= 0) || max < current || max >= GAP_CAP_MS) return 'fail';
  const stalled = unavailable === true || current >= GAP_CEILING_MS || (max >= GAP_CEILING_MS && max !== state.max);
  state.max = max;
  if (!stalled) { state.inStall = false; return 'ok'; }
  // An episode is a contiguous run of stalled samples. Its length is bounded in native time (GAP_CAP_MS, above),
  // never in sample count: the sampler polls faster while a stall is in progress, so a host-wide pause of three
  // seconds yields as many samples as the sampler happens to take, and that count says nothing about the decoder.
  if (!state.inStall) state.episodes = (state.episodes || 0) + 1;
  state.inStall = true;
  return state.episodes > MAX_STALL_EPISODES ? 'fail' : 'stall';
}
const digest = bytes => crypto.createHash('sha256').update(bytes).digest('hex');
const assert = (condition, message) => { if (!condition) throw new Error(message); };

function buildManifest(original, readAsset, targets = TARGETS) {
  assert(libraryClips(original), 'Original library manifest failed the Studio schema gate');
  assert(targets.length === 5 && new Set(targets.map(t => t.id)).size === 5 &&
    targets.filter(t => t.role === 'held').length === 4 && targets.filter(t => t.role === 'predecessor').length === 1,
  'Diagnostic requires four held sources and one predecessor');
  const clips = targets.map(target => {
    const clip = original.clips.find(entry => entry.id === target.id);
    assert(clip?.variants?.boomerang, 'Diagnostic target missing: ' + target.id);
    for (const [asset, expected] of [[clip, target.forwardSha256], [clip.variants.boomerang, target.sha256]]) {
      const bytes = readAsset(asset.file);
      assert(bytes.length === asset.bytes && digest(bytes) === expected,
        'Diagnostic asset hash/size mismatch: ' + asset.file);
    }
    return clip; // Preserve the complete original entry, including tags and envelopes.
  });
  const manifest = {...original, clips}, normalized = libraryClips(manifest);
  assert(normalized?.length === 5, 'Subset library failed the Studio schema gate');
  const held = targets.filter(t => t.role === 'held'), predecessor = targets.find(t => t.role === 'predecessor');
  const before = [predecessor, ...held.slice(1)];
  const mix = before.map(t => normalized.findIndex(clip => clip.id === t.id)).join('.');
  return {manifest, targets: targets.map(target => {
    const clip = clips.find(entry => entry.id === target.id);
    return {...target, file: clip.variants.boomerang.file,
      publishedUrl: ORIGIN.libraryUrl + clip.variants.boomerang.file};
  }), query: `?seed=528316659&mix=s${mix}&evolve=0&loop=boomerang&proof=1`};
}

// Positive decoded evidence, never a media-clock-only wrap. A source identity
// change or a missing observation cannot connect two samples into a proven wrap.
function observeSources(samples, targets = TARGETS) {
  const records = new Map(targets.map(t => [t.id, {...t, observations: 0, advances: 0, wraps: 0,
    firstWall: null, lastWall: null, wrapEvidence: [], invalid: 0, unrecovered: false}]));
  // Pending backend resets, keyed by the one owner that must decode again: a replacement deck cannot answer.
  const previous = new Map(), stalls = new Map(), resets = new Map();
  for (const row of samples) {
    const present = new Set((row.nodes || []).map(node => node.id));
    for (const [id, old] of previous) if (!present.has(id)) {
      records.get(old.item).invalid++; previous.delete(id);
    }
    for (const node of row.nodes || []) {
      const report = records.get(node.item); if (!report) continue;
      const p = node.progress;
      // Native loop seeking can briefly report HAVE_METADATA while the last
      // decoded texture remains valid. Advancing callback evidence, rather
      // than HAVE_FUTURE_DATA, establishes subsequent decoded progress.
      const valid = row.running === true && row.hidden === false && row.audioState === 'running' && node.paused === false &&
        Number.isSafeInteger(node.ready) && node.ready >= 0 &&
        !node.nativeError && node.sha === report.sha256 && Number.isFinite(row.wall) && Number.isFinite(node.decoded) &&
        p?.schema === 1 && p.supported === true && p.live === true && p.foreground === true && p.running === true &&
        typeof p.url === 'string' && p.url.startsWith('blob:') && Number.isSafeInteger(p.epoch) && p.epoch >= 1 &&
        Number.isSafeInteger(p.sourceChanges) && p.sourceChanges >= 1 && Number.isSafeInteger(p.changes) &&
        p.changes >= p.sourceChanges && p.mediaTime === node.decoded &&
        Number.isSafeInteger(node.callbacks) && node.callbacks >= 1;
      if (!valid) { report.invalid++; previous.delete(node.id); continue; }
      const identity = JSON.stringify([node.id, node.item, node.sha, node.deck, node.birth, p.url, p.epoch]);
      const stallKey = JSON.stringify([node.id, node.item, p.url, p.epoch]);
      if (!stalls.has(stallKey)) stalls.set(stallKey, {});
      const stall = stalls.get(stallKey), unavailable = node.ready < 1;
      if (unavailable) {
        // Only a host-wide reset is tolerated: one deck dropping alone while others decode is its own fault.
        if (stall.unavailableSince == null && !row.nodes.every(other => other.ready === 0)) {
          report.invalid++; previous.delete(node.id); continue;
        }
        stall.unavailableSince ??= row.wall;
        if (row.wall < stall.unavailableSince || row.wall - stall.unavailableSince >= GAP_CAP_MS) {
          report.invalid++; previous.delete(node.id); continue;
        }
      } else stall.unavailableSince = null;
      const verdict = stallStep(stall, p.currentGapMs, p.maxGapMs, unavailable);
      if (verdict === 'fail') { report.invalid++; previous.delete(node.id); continue; }
      // A backend reset is tolerated only provisionally: decoded progress has to follow it.
      if (unavailable && !resets.has(identity)) resets.set(identity, {report, since: row.wall});
      // Recovery is judged apart from the wrap chain: the sample that latches the reset's native gap is a stall
      // sample, yet this owner can still show itself decoding inside the cap. That takes two populated samples,
      // each with a frame decoded since the last HAVE_NOTHING sample, in forward decoded order: a frame still
      // frozen from before the reset is no recovery, and a drop in decoded time (a loop seam) is no continuity.
      const reset = resets.get(identity);
      if (reset) {
        const seen = {wall: row.wall, changes: p.sourceChanges, callbacks: node.callbacks, decoded: node.decoded};
        const newer = from => seen.changes > from.changes && seen.callbacks > from.callbacks && seen.decoded !== from.decoded;
        const last = reset.last;
        if (unavailable) { reset.base = seen; reset.last = null; }
        else if (!newer(reset.base)) reset.last = null;
        else if (last && seen.wall > last.wall && seen.wall - last.wall < GAP_CEILING_MS &&
            seen.wall - reset.since < GAP_CAP_MS && newer(last) && seen.decoded > last.decoded) resets.delete(identity);
        else reset.last = seen;
      }
      // A tolerated stall sample proves nothing and breaks the wrap chain, but is not a failure.
      // The resident stays present, so a later omission is still an invalid observation.
      if (verdict === 'stall') {
        const before = previous.get(node.id);
        // Wall-time continuity is judged for every observation, stall sample or not.
        if (before && (row.wall < before.wall || row.wall - before.wall >= OBSERVATION_LIMIT_MS)) report.invalid++;
        previous.set(node.id, {identity: null, item: node.item, wall: row.wall,
          changes: p.sourceChanges, callbacks: node.callbacks, decoded: node.decoded});
        continue;
      }
      report.observations++; report.firstWall ??= row.wall; report.lastWall = row.wall;
      const old = previous.get(node.id);
      // A stall sample carries no identity, so the host silence limit is applied to what follows it here.
      if (old && old.identity === null && (row.wall < old.wall || row.wall - old.wall >= OBSERVATION_LIMIT_MS)) report.invalid++;
      if (old?.identity === identity) {
        const gap = row.wall - old.wall;
        // A host sampler that stalled between two polls proves nothing about the decoder: native progress
        // (current and maximum gap, judged above) is the evidence, so the gap only breaks the wrap chain.
        // Time running backwards or a host silent for OBSERVATION_LIMIT_MS is not an observation at all.
        if (gap < 0 || gap >= OBSERVATION_LIMIT_MS) report.invalid++;
        else if (gap >= GAP_CEILING_MS) { /* chain broken, nothing invalid */ }
        else if (gap > 0 && p.sourceChanges > old.changes && node.callbacks > old.callbacks && node.decoded !== old.decoded) {
          report.advances++;
          if (node.decoded + .05 < old.decoded) {
            report.wraps++;
            if (report.wrapEvidence.length < 8) report.wrapEvidence.push({id: node.id, deck: node.deck, birth: node.birth,
              epoch: p.epoch, url: p.url, fromWall: old.wall, wall: row.wall, fromDecoded: old.decoded,
              decoded: node.decoded, sourceChanges: p.sourceChanges});
          }
        }
      }
      previous.set(node.id, {identity, item: node.item, wall: row.wall,
        changes: p.sourceChanges, callbacks: node.callbacks, decoded: node.decoded});
    }
  }
  for (const {report} of resets.values()) report.unrecovered = true;
  return [...records.values()].map(record => ({...record,
    pass: record.observations >= 3 && record.advances >= 2 && record.wraps >= 1 && record.invalid === 0 &&
    !record.unrecovered}));
}

const identity = node => [node.id, node.item, node.sha, node.deck, node.birth, node.progress?.url, node.progress?.epoch];
function transitionChecks(before, after, targets = TARGETS) {
  const held = targets.filter(t => t.role === 'held'), predecessor = targets.find(t => t.role === 'predecessor');
  const matches = (row, expected) => row?.nodes?.length === 4 && expected.every((target, index) => {
    const node = row.nodes.find(node => node.id === `loop-${index + 1}`);
    return node?.item === target.id && node.sha === target.sha256;
  });
  return {predecessorSet: matches(before, [predecessor, ...held.slice(1)]), heldSet: matches(after, held),
    siblingIdentities: Boolean(before && after && [2, 3, 4].every(index => {
      const a = before.nodes.find(node => node.id === `loop-${index}`), b = after.nodes.find(node => node.id === `loop-${index}`);
      return a && b && JSON.stringify(identity(a)) === JSON.stringify(identity(b));
    }))};
}

function transitionFailures(before, after, targets = TARGETS) {
  return Object.entries(transitionChecks(before, after, targets))
    .filter(([, passed]) => !passed).map(([name]) => name);
}

function coverage(result, targets = TARGETS) {
  const prelude = result.prelude || {}, sources = observeSources(prelude.samples || [], targets);
  const sustained = observeSources(result.samples || [], targets);
  const bounded = (value, max) => Number.isSafeInteger(value) && value >= 0 && value <= max;
  const checks = {...transitionChecks(prelude.before, prelude.after, targets),
    preludeResources: Boolean(prelude.samples?.length && prelude.samples.every(row =>
      row.foregroundLimit === 4 && row.nodes?.length === 4 && new Set(row.nodes.map(node => node.id)).size === 4 &&
      bounded(row.populated, 5) && bounded(row.playing, row.populated) &&
      bounded(row.standbys, 1) && bounded(row.maxStandbys, 1) && row.standbys <= row.maxStandbys)),
    preludeNativeProgress: Boolean(prelude.samples?.length && (() => {
      const state = {};
      return prelude.samples.every(row => {
        const summary = row.progressSummary;
        return summary?.schema === 1 && summary.supported === true && summary.suspensionCount === 0 &&
          stallStep(state, 0, summary.maxGapMs) !== 'fail';
      });
    })()),
    allSourcesDecodedAndWrapped: sources.every(source => source.pass),
    heldSourcesSustained: sustained.filter(source => source.role === 'held').every(source => source.pass),
    evolutionEnabled: result.initialStudio?.evolving === true && result.initialStudio?.loopMode === 'boomerang'};
  return {pass: Object.values(checks).every(Boolean), checks, sources, sustained};
}

async function prepare(page, {sample, click, ready, pause, journal}, targets = TARGETS, result = {}) {
  Object.assign(result, {scope: 'Controlled four-active source/transition replay; manual mix suppresses sparse resting. '
    + 'This does not reproduce original wall timing, deck ages or ecological history.', origin: ORIGIN, samples: []});
  const capture = async () => {
    const row = await observe(page, sample, true); result.samples.push(row);
    await journal.append('diagnostic-prelude-sample', row); return row;
  };
  const waitForSources = async selected => {
    const deadline = performance.now() + 30000;
    while (performance.now() < deadline) {
      await capture();
      if (observeSources(result.samples, selected).every(source => source.pass)) return;
      await pause(137);
    }
    throw new Error('Diagnostic did not positively decode and wrap its required residents');
  };
  const held = targets.filter(t => t.role === 'held'), predecessor = targets.find(t => t.role === 'predecessor');
  await waitForSources([predecessor, ...held.slice(1)]);
  result.before = await capture();
  assert(transitionChecks(result.before, null, targets).predecessorSet, 'Diagnostic initial resident set differs');
  // The only unoccupied item in this five-source manifest is the held successor.
  // This public tap supplies deterministic admission without modifying runtime state.
  let finished = false, failure;
  const transition = (async () => {
    try { await click(page, '#stage .loop[data-loop-id="loop-1"]'); await ready(page); }
    catch (error) { failure = error; }
    finally { finished = true; }
  })();
  while (!finished) { await capture(); await pause(137); }
  await transition; if (failure) throw failure;
  result.after = await capture();
  const failed = transitionFailures(result.before, result.after, targets);
  assert(failed.length === 0,
    'Diagnostic handoff changed the wrong source or a sibling identity: failed ' + failed.join(', '));
  await waitForSources(held);
  await click(page, '#activity');
  await page.waitForFunction(() => SimvltaneaStudio.snapshot().evolving === true);
  return result;
}

module.exports = {stallStep, MAX_STALL_EPISODES, TARGETS, ORIGIN, buildManifest, observeSources,
  transitionChecks, transitionFailures, coverage, prepare};
