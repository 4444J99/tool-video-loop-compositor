/* SIMVLTANEA clocking in the Studio: tempo relationships between the panels' loops (#190, #238).
 *
 * The same model as src/simvltanea/authoring/play_clock.py, for the panels on screen:
 *
 *   mode           off   every loop plays at rate 1 from the start of its clip (the Studio as it always was)
 *                  free  rate = master_rate * ratio * (1 + drift): independent clocks that may drift apart
 *                  sync  rate = master_rate * ratio exactly (drift must be 0): locked clocks
 *   master_rate    the rate of a loop whose ratio is 1
 *   cycle_seconds  the master cycle C, in seconds of wall time
 *   ratios         per panel, cycles completed per master cycle (read in panel order, repeated)
 *   phases         per panel, where in its cycle it starts (0 <= phase < 1), or `even` (panel k of n at k/n)
 *   drift          per panel, free only, a small signed rate deviation (|drift| <= 1/50)
 *
 * A loop's cycle is C * master_rate seconds of its own clock; its phase starts it phase * cycle seconds into
 * that clock (the compiled loop's `offset`). Everything is exact: settings are rationals with denominators of
 * at most 1000, held here as BigInt pairs and written as play_clock writes them (str(Fraction): "3/2", "2",
 * "-1/100"). A drifting rate that needs a denominator above one million is rounded to the nearest millionth,
 * half up, as play_clock does. The Studio does not offer play_clock's `seeded` phases and drift (they need a
 * synchronous SHA-256 the page does not carry); every value is written out.
 *
 * The browser plays a video between 1/16 and 8 times real time, so a panel whose rate would leave that range
 * is refused, naming the panel. Nothing here reads a clock or draws randomness.
 */
(function (root) {
  'use strict';

  const MODES = Object.freeze(['off', 'free', 'sync']);
  const KEYS = Object.freeze(['mode', 'master_rate', 'cycle_seconds', 'ratios', 'phases', 'drift']);
  // What an omitted setting means, fixed with composition format version 2 (play_config's starting values).
  const DEFAULTS = Object.freeze({mode: 'off', master_rate: '1', cycle_seconds: '4', ratios: Object.freeze(['1']),
    phases: Object.freeze(['0']), drift: Object.freeze(['0'])});
  // Each setting's range, as play_config declares it; `open` excludes the upper bound.
  const LIMITS = Object.freeze({master_rate: ['1/16', '8'], cycle_seconds: ['1/4', '3600'],
    ratios: ['1/16', '8'], phases: ['0', '1', 'open'], drift: ['-1/50', '1/50']});
  const DENOMINATOR = 1000n, RATE_GRID = 1000000n, LIST_MAX = 12, PANELS_MAX = 12;
  const RATE_LOW = '1/16', RATE_HIGH = '8';
  const RATIONAL_TEXT = /^-?[0-9]{1,12}(?:\.[0-9]{1,12})?(?:\/[0-9]{1,12})?$/;

  class ClockingError extends Error {}

  // ---- Exact rationals: [numerator, denominator] BigInt pairs in lowest terms, denominator positive ----
  const abs = value => (value < 0n ? -value : value);
  function gcd(a, b) { a = abs(a); b = abs(b); while (b) [a, b] = [b, a % b]; return a; }
  function make(num, den) {
    if (den === 0n) throw new ClockingError('division by zero');
    if (den < 0n) { num = -num; den = -den; }
    const g = gcd(num, den) || 1n;
    return [num / g, den / g];
  }
  const add = (a, b) => make(a[0] * b[1] + b[0] * a[1], a[1] * b[1]);
  const sub = (a, b) => make(a[0] * b[1] - b[0] * a[1], a[1] * b[1]);
  const mul = (a, b) => make(a[0] * b[0], a[1] * b[1]);
  const div = (a, b) => make(a[0] * b[1], a[1] * b[0]);
  const cmp = (a, b) => { const d = a[0] * b[1] - b[0] * a[1]; return d < 0n ? -1 : d > 0n ? 1 : 0; };
  const ONE = [1n, 1n], ZERO = [0n, 1n];
  // Python's str(Fraction): "n" for a whole number, else "n/d".
  const text = value => (value[1] === 1n ? String(value[0]) : `${value[0]}/${value[1]}`);
  function parseText(value) {
    // Text already known to match RATIONAL_TEXT (or a canonical "n/d"), read exactly like Fraction(text).
    let [whole, den] = value.split('/');
    let num;
    if (whole.includes('.')) {
      const negative = whole.startsWith('-'), [int, frac] = whole.replace('-', '').split('.');
      num = BigInt(int + frac) * (negative ? -1n : 1n);
      return make(num, 10n ** BigInt(frac.length));
    }
    num = BigInt(whole);
    return make(num, den === undefined ? 1n : BigInt(den));
  }
  const rational = value => parseText(String(value));
  // Floor of a / b for a rational a and positive rational b, and the remainder a - floor * b.
  function divmod(a, b) {
    const q = a[0] * b[1], d = a[1] * b[0];
    let floor = q / d;
    if ((q % d !== 0n) && ((q < 0n) !== (d < 0n))) floor -= 1n;
    return [floor, sub(a, mul([floor, 1n], b))];
  }
  // play_clock._grid: the value itself when its denominator is at most `steps`, else rounded half up.
  function grid(value, steps) {
    if (value[1] <= steps) return value;
    const scaled = value[0] * steps * 2n + value[1], twice = value[1] * 2n;
    let floor = scaled / twice;
    if (scaled % twice !== 0n && scaled < 0n) floor -= 1n;
    return make(floor, steps);
  }
  const toNumber = value => Number(value[0]) / Number(value[1]);

  /* play_config._rational: an integer, a JSON number or text ("3/2", "0.25", "-1/100") within [low, high]
   * (high excluded when open), denominator at most 1000; returns the canonical text, or null when it is not. */
  function canonicalRational(value, low, high, open = false) {
    if (typeof value === 'boolean' || (typeof value !== 'number' && typeof value !== 'string')) return null;
    if (typeof value === 'number' && !Number.isFinite(value)) return null;
    const written = typeof value === 'string' ? value : String(value);
    if (!RATIONAL_TEXT.test(written) || (written.includes('.') && written.includes('/'))) return null;
    let number;
    try { number = parseText(written); } catch (error) { return null; }
    if (number[1] > DENOMINATOR || cmp(number, rational(low)) < 0 || cmp(number, rational(high)) > 0 ||
      (open && cmp(number, rational(high)) === 0)) return null;
    return text(number);
  }
  function canonicalList(value, key) {
    const [low, high, open] = LIMITS[key];
    if (key === 'phases' && value === 'even') return 'even';
    if (!Array.isArray(value) || value.length < 1 || value.length > LIST_MAX) return null;
    const out = value.map(item => canonicalRational(item, low, high, open === 'open'));
    return out.includes(null) ? null : out;
  }

  /* A clocking record from a composition file: an object of the six keys above, each optional except that
   * something must be there. Returns null for mode off (the composition plays unclocked, and its file leaves
   * the field out), else the full canonical record. Throws ClockingError with the reason, worded for
   * "This composition cannot be opened: ...". `panels`, when known, is the composition's panel count;
   * otherwise every panel count up to twelve must stay in the browser's rate range. */
  function normalizeClocking(input, panels = PANELS_MAX) {
    const fail = message => { throw new ClockingError(message); };
    if (!input || typeof input !== 'object' || Array.isArray(input)) fail('the clocking must be a record');
    const unknown = Object.keys(input).filter(key => !KEYS.includes(key)).sort();
    if (unknown.length) fail(`unknown clocking setting ${unknown.map(key => JSON.stringify(key).slice(0, 40)).join(', ')}`);
    const has = key => Object.prototype.hasOwnProperty.call(input, key);
    const mode = has('mode') ? input.mode : DEFAULTS.mode;
    if (!MODES.includes(mode)) fail('the clocking mode must be off, free or sync');
    const record = {mode};
    for (const key of KEYS.slice(1)) {
      if (!has(key)) { record[key] = Array.isArray(DEFAULTS[key]) ? DEFAULTS[key].slice() : DEFAULTS[key]; continue; }
      const value = Array.isArray(DEFAULTS[key]) ? canonicalList(input[key], key) :
        canonicalRational(input[key], LIMITS[key][0], LIMITS[key][1]);
      if (value === null) fail(`the clocking setting ${key} is out of range`);
      record[key] = value;
    }
    if (mode === 'sync' && record.drift.some(value => value !== '0')) fail('sync clocking cannot drift');
    if (mode === 'off') return null;
    resolveClocks(record, panels);
    return record;
  }

  /* Per panel, in panel order: {ratio, phase, drift, rate, offset} as canonical rational text. Throws
   * ClockingError naming the first panel (from 1) whose rate leaves the browser's range. */
  function resolveClocks(clocking, panels) {
    const master = rational(clocking.master_rate);
    const length = mul(rational(clocking.cycle_seconds), master);
    const pick = (list, k) => rational(list[k % list.length]);
    const out = [];
    for (let k = 0; k < panels; k++) {
      const ratio = pick(clocking.ratios, k);
      const phase = clocking.phases === 'even' ? make(BigInt(k), BigInt(panels)) : pick(clocking.phases, k);
      const drift = clocking.mode === 'free' ? pick(clocking.drift, k) : ZERO;
      const rate = grid(mul(mul(master, ratio), add(ONE, drift)), RATE_GRID);
      if (cmp(rate, rational(RATE_LOW)) < 0 || cmp(rate, rational(RATE_HIGH)) > 0) {
        throw new ClockingError(`panel ${k + 1} would play at rate ${text(rate)}, outside ${RATE_LOW} to ${RATE_HIGH}`);
      }
      out.push({ratio: text(ratio), phase: text(phase), drift: text(drift), rate: text(rate), offset: text(mul(phase, length))});
    }
    return out;
  }

  // play_clock.cycle_local: one cycle on a loop's own clock, the master cycle times the master rate.
  const cycleLocal = clocking => text(mul(rational(clocking.cycle_seconds), rational(clocking.master_rate)));

  /* play_clock.realignment_seconds: wall seconds after which every loop is back at its starting phase at
   * once (lcm of the denominators over gcd of the numerators of rate / cycle). */
  function realignmentSeconds(rates, length) {
    const qs = rates.map(rate => div(rational(rate), rational(length)));
    let den = 1n, num = 0n;
    for (const q of qs) { den = den / gcd(den, q[1]) * q[1]; num = gcd(num, q[0]); }
    return text(make(den, num));
  }

  /* Where each panel is in its cycle `seconds` (a rational text) after the piece starts: its own clock
   * (offset + seconds * rate), whole cycles completed, phase within the current cycle (0 <= phase < 1) and
   * wall seconds to the next cycle. Exact, as play_clock.cycle_positions gives them for a loop that is
   * not held. */
  function cyclePositions(clocking, panels, seconds) {
    const length = rational(cycleLocal(clocking)), at = rational(seconds);
    return resolveClocks(clocking, panels).map(clock => {
      const rate = rational(clock.rate), local = add(rational(clock.offset), mul(at, rate));
      const [cycle, into] = divmod(local, length);
      return {rate: clock.rate, ratio: text(div(rate, rational(clocking.master_rate))), local: text(local),
        cycle: Number(cycle), phase: text(div(into, length)), seconds_to_boundary: text(div(sub(length, into), rate))};
    });
  }

  /* The same positions for the on-screen display, in floating point from a wall-clock time in seconds:
   * cheap enough to run every frame. */
  function displayPositions(clocks, length, seconds) {
    const cycle = toNumber(rational(length));
    return clocks.map(clock => {
      const rate = toNumber(rational(clock.rate)), local = toNumber(rational(clock.offset)) + seconds * rate;
      const turns = Math.floor(local / cycle), into = local - turns * cycle;
      return {cycle: turns, phase: into / cycle, next: (cycle - into) / rate};
    });
  }

  /* The link carries clocking in six parameters, each left out at its default: clock (free or sync; absent
   * means off), cr (master rate), cycle, ratios and drift (comma lists) and phases (a list or `even`). Read
   * leniently like every Studio parameter: a link the page would not play as clocked reads as off (null). */
  const SEARCH = Object.freeze({master_rate: 'cr', cycle_seconds: 'cycle', ratios: 'ratios', phases: 'phases', drift: 'drift'});
  function clockingFromSearch(search, panels = PANELS_MAX) {
    const params = new URLSearchParams(search || ''), mode = params.get('clock');
    if (mode !== 'free' && mode !== 'sync') return null;
    const input = {mode};
    for (const [key, name] of Object.entries(SEARCH)) {
      const value = params.get(name);
      if (value === null) continue;
      input[key] = Array.isArray(DEFAULTS[key]) && !(key === 'phases' && value === 'even') ? value.split(',') : value;
    }
    try { return normalizeClocking(input, panels); } catch (error) { return null; }
  }
  // The parameters for a clocking record (null: none), in a fixed order with defaults left out.
  function clockingSearchEntries(clocking) {
    if (!clocking) return [];
    const entries = [['clock', clocking.mode]];
    for (const [key, name] of Object.entries(SEARCH)) {
      const value = clocking[key], fallback = DEFAULTS[key];
      const same = Array.isArray(fallback) ? Array.isArray(value) && value.join(',') === fallback.join(',') : value === fallback;
      if (!same) entries.push([name, Array.isArray(value) ? value.join(',') : value]);
    }
    return entries;
  }

  /* Text a person typed in the Studio's clocking controls: a list of rationals separated by commas or
   * spaces (or `even` for phases). Returns the array (or 'even'), or null when it is not one. */
  function parseListText(value, key) {
    const trimmed = String(value || '').trim();
    if (key === 'phases' && trimmed.toLowerCase() === 'even') return 'even';
    const items = trimmed.split(/[\s,]+/).filter(Boolean);
    return canonicalList(items, key);
  }

  const api = {MODES, KEYS, DEFAULTS, LIMITS, RATE_LOW, RATE_HIGH, LIST_MAX, ClockingError, canonicalRational,
    normalizeClocking, resolveClocks, cycleLocal, realignmentSeconds, cyclePositions, displayPositions,
    clockingFromSearch, clockingSearchEntries, parseListText};
  root.SimvltaneaClocking = api;
  if (typeof module === 'object' && module.exports) module.exports = api;
})(typeof globalThis !== 'undefined' ? globalThis : this);
