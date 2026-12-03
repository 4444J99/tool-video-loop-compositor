/* SIMVLTANEA mix: panels that listen to each other.
 *
 * Every library clip carries a 10 Hz RMS loudness envelope and its integrated loudness in the
 * manifest. This module turns those into how the panels share the mix:
 *
 * - levelDb: a panel's loudness at a moment, on the common loudness-matched scale (the envelope
 *   sample in dBFS plus the clip's loudness-matching gain), so clips recorded far apart compare fairly.
 * - duckTargets: with interaction above zero, a panel yields when another panel peaks above it.
 *   The reduction grows with how far the loudest other panel stands above this one (full depth at
 *   DUCK_RANGE_DB), scaled by the interaction strength, to at most DUCK_MAX_DB at full strength.
 * - followDuck / createDucker: the reduction moves with a fast attack and a slow release, so a
 *   yielding panel steps aside at once and comes back gently; a panel that takes the lead (above every
 *   other panel) comes back at the attack speed, so a peak is never held down by its own past.
 * - duckingTrack: the same ducking computed offline over an export's timeline from each track's
 *   segments, as gain points at the envelope rate: the export carries the ducking the Studio plays.
 * - equalPowerWeights: the outgoing and incoming clip's sound at a clip change, cos and sin of the
 *   fade's progress, so their summed power stays constant instead of dipping (or cutting) mid-change.
 *
 * Interaction is a whole number from 0 (off, the default: panels never affect each other) to 100.
 * Everything here is a pure function of its inputs; nothing reads the clock or draws randomness, so
 * the same envelopes, segments and strength always give the same gains, to the bit.
 */
(function (root) {
  'use strict';

  const INTERACTION_DEFAULT = 0, INTERACTION_MAX = 100;
  const DUCK_MAX_DB = 12;       // the deepest a panel yields, at full interaction
  const DUCK_RANGE_DB = 12;     // how far another panel must stand above this one for full depth
  const DUCK_ATTACK_SECONDS = 0.08, DUCK_RELEASE_SECONDS = 0.6;
  const SILENCE_DB = -60;       // a panel quieter than this is not peaking and never makes others yield
  const ENVELOPE_HZ = 10;

  const audioApi = () => root.SimvltaneaLiveAudio ||
    (typeof module === 'object' && module.exports ? require('./browser.audio.js') : null);
  const round6 = value => Math.round(value * 1e6) / 1e6;

  // A stored interaction is a whole number from 0 to 100; anything else is not one (null).
  function normalizeInteraction(value) {
    return Number.isInteger(value) && value >= 0 && value <= INTERACTION_MAX ? value : null;
  }
  // ?listen=40 on a link: digits only, 0 to 100; anything else reads as the default.
  function parseInteraction(text) {
    return typeof text === 'string' && /^\d{1,3}$/.test(text) && Number(text) <= INTERACTION_MAX ?
      Number(text) : INTERACTION_DEFAULT;
  }

  // Whether an asset carries a usable envelope with sound.
  function hasEnvelope(asset) {
    return Boolean(asset) && typeof asset === 'object' && asset.has_audio === true &&
      asset.envelope_hz === ENVELOPE_HZ && Array.isArray(asset.rms_envelope) && asset.rms_envelope.length > 0;
  }

  /* The panel's loudness at `seconds` of source time, in dB on the loudness-matched scale, or null
   * when the clip has no envelope or no sound. Time wraps around the envelope (the clip loops). */
  function levelDb(asset, seconds) {
    if (!hasEnvelope(asset) || !Number.isFinite(seconds)) return null;
    const envelope = asset.rms_envelope, length = envelope.length;
    const index = ((Math.floor(seconds * asset.envelope_hz) % length) + length) % length;
    const rms = envelope[index];
    if (!Number.isFinite(rms) || rms <= 0) return SILENCE_DB - 40;
    const audio = audioApi(), match = audio ? audio.loudnessDb(asset) : 0;
    return Math.max(SILENCE_DB - 40, 20 * Math.log10(rms) + match);
  }

  /* The reduction in dB each panel should yield to, from every panel's level (null: the panel takes
   * no part, being silent, muted, resting or without an envelope). Only a panel above SILENCE_DB can
   * make another yield, and a panel never yields to itself. */
  function duckTargets(levels, interaction) {
    const strength = (normalizeInteraction(interaction) ?? INTERACTION_DEFAULT) / INTERACTION_MAX;
    const out = new Array(levels.length).fill(0);
    if (strength === 0) return out;
    for (let i = 0; i < levels.length; i++) {
      const own = levels[i];
      if (own === null || own === undefined || !Number.isFinite(own)) continue;
      let loudest = -Infinity;
      for (let j = 0; j < levels.length; j++) {
        const other = levels[j];
        if (j !== i && other !== null && other !== undefined && Number.isFinite(other) && other > loudest) loudest = other;
      }
      if (!(loudest > SILENCE_DB) || loudest <= own) continue;
      const depth = Math.min(1, (loudest - own) / DUCK_RANGE_DB);
      out[i] = round6(strength * DUCK_MAX_DB * depth);
    }
    return out;
  }

  /* Which panels lead: audible above the silence floor and above every other panel taking part (a tie
   * leads nobody, and a panel alone has no one to lead). */
  function leadingPanels(levels) {
    const usable = value => value !== null && value !== undefined && Number.isFinite(value);
    return levels.map((own, i) => usable(own) && own > SILENCE_DB &&
      levels.some((other, j) => j !== i && usable(other)) &&
      levels.every((other, j) => j === i || !usable(other) || other < own));
  }

  /* One step of the follower: toward a deeper reduction with the attack, toward a shallower with the
   * release, or with the attack when the panel leads. */
  function followDuck(current, target, dt, leading = false) {
    if (!(dt > 0)) return current;
    const seconds = target > current || leading ? DUCK_ATTACK_SECONDS : DUCK_RELEASE_SECONDS;
    return round6(current + (target - current) * (1 - Math.exp(-dt / seconds)));
  }
  // A reduction in dB as a gain factor.
  function duckGain(reductionDb) {
    return round6(Math.pow(10, -Math.max(0, reductionDb) / 20));
  }

  /* The live follower: step(keys, levels, interaction, dt) returns one gain factor per key. Each key
   * (a panel slot) keeps its own reduction across steps; a key not seen in a step is forgotten. */
  function createDucker() {
    let reductions = new Map();
    return {
      step(keys, levels, interaction, dt) {
        const targets = duckTargets(levels, interaction), leading = leadingPanels(levels), next = new Map();
        const gains = keys.map((key, index) => {
          const value = followDuck(reductions.get(key) ?? 0, targets[index], dt, leading[index]);
          next.set(key, value);
          return duckGain(value);
        });
        reductions = next;
        return gains;
      },
      reduction: key => reductions.get(key) ?? 0,
      reset() { reductions = new Map(); },
    };
  }

  /* Ducking over an export's timeline. `tracks` is one entry per panel: {asset, segments, muted}, where
   * segments are [start, end) of output seconds playing source time `offset + (t - start) * rate`.
   * Returns one Float64Array of gain factors per track, sampled at `hz` from t = 0 for `seconds`
   * (Math.ceil(seconds * hz) + 1 points, so the last point closes the piece). */
  function duckingTrack(tracks, interaction, seconds, hz = ENVELOPE_HZ) {
    if (!Array.isArray(tracks)) throw new TypeError('duckingTrack needs one entry per panel');
    if (!(seconds > 0) || !(hz > 0)) throw new RangeError('duckingTrack needs a positive length and rate');
    const points = Math.ceil(seconds * hz) + 1, dt = 1 / hz;
    const out = tracks.map(() => new Float64Array(points).fill(1));
    if ((normalizeInteraction(interaction) ?? 0) === 0) return out;
    const current = tracks.map(() => 0);
    for (let k = 0; k < points; k++) {
      const t = k / hz;
      const levels = tracks.map(track => {
        if (!track || track.muted) return null;
        const segment = (track.segments || []).find(item => item.start <= t && t < item.end);
        return segment ? levelDb(track.asset, segment.offset + (t - segment.start) * segment.rate) : null;
      });
      const targets = duckTargets(levels, interaction), leading = leadingPanels(levels);
      for (let i = 0; i < tracks.length; i++) {
        current[i] = followDuck(current[i], targets[i], dt, leading[i]);
        out[i][k] = duckGain(current[i]);
      }
    }
    return out;
  }

  /* One panel's level in dB from the decks it is sounding: through a clip change both the outgoing and the
   * incoming deck play, each at its crossfade weight. Each deck is {asset, seconds, weight}; a deck at weight
   * 0, or without an envelope (levelDb's null), takes no part, and a panel with none left is null, so a
   * silent or unmeasured incoming clip never stands in as a 0 dB leader. */
  function panelLevelDb(decks) {
    const levels = [];
    for (const deck of decks || []) {
      if (!deck || !(deck.weight > 0)) continue;
      const db = levelDb(deck.asset, deck.seconds);
      if (db === null) continue;
      levels.push(db + 20 * Math.log10(Math.max(0.0001, Math.min(1, deck.weight))));
    }
    return levels.length ? Math.max(...levels) : null;
  }

  /* A panel's measured energy for the ecology, 0 to about 1, kept per panel. A deck with an envelope is
   * normalized by its own asset's loudest envelope sample, which never changes; a deck without one is
   * read from the panel's analyser and normalized by an adaptive maximum that decays slowly. The two are
   * kept apart, so during a crossfade the analyser deck cannot shift the enveloped deck's scale. */
  const ENVELOPE_MAXIMA = new WeakMap();
  function envelopeMaximum(asset) {
    let maximum = ENVELOPE_MAXIMA.get(asset);
    if (maximum === undefined) {
      maximum = 0.00001;
      for (const value of asset.rms_envelope) if (value > maximum) maximum = value;
      ENVELOPE_MAXIMA.set(asset, maximum);
    }
    return maximum;
  }
  function createEnergyMeter() {
    let analyserMaximum = null;
    return {
      envelope(asset, seconds) {
        const index = Math.min(asset.rms_envelope.length - 1, Math.floor(seconds * asset.envelope_hz));
        return asset.rms_envelope[Math.max(0, index)] / envelopeMaximum(asset);
      },
      analyser(rms) {
        analyserMaximum = Math.max(0.01, rms, (analyserMaximum || .1) * .995);
        return rms / analyserMaximum;
      },
    };
  }

  // Outgoing and incoming weights at `progress` (0 to 1) through a clip change: equal power.
  function equalPowerWeights(progress) {
    const p = Number.isFinite(progress) ? Math.max(0, Math.min(1, progress)) : 0;
    if (p === 0) return {outgoing: 1, incoming: 0};
    if (p === 1) return {outgoing: 0, incoming: 1};
    return {outgoing: Math.cos(p * Math.PI / 2), incoming: Math.sin(p * Math.PI / 2)};
  }

  const api = {INTERACTION_DEFAULT, INTERACTION_MAX, DUCK_MAX_DB, DUCK_RANGE_DB, DUCK_ATTACK_SECONDS,
    DUCK_RELEASE_SECONDS, SILENCE_DB, ENVELOPE_HZ, normalizeInteraction, parseInteraction, hasEnvelope, levelDb,
    duckTargets, leadingPanels, followDuck, duckGain, createDucker, duckingTrack, equalPowerWeights, panelLevelDb,
    createEnergyMeter};
  root.SimvltaneaMix = api;
  if (typeof module === 'object' && module.exports) module.exports = api;
})(typeof globalThis === 'object' ? globalThis : this);
