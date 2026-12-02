/* SIMVLTANEA play modes in the browser: a port of the Python play engine, held to parity with it (#285).
 *
 * For a pool of clip records, a play mode (a preset name or a full play configuration), a seed and a loop
 * count, `schedulePlay` returns exactly the clip schedule Python's `simvltanea.authoring.schedule_play`
 * builds: the same clips, in the same order, at the same frames. It is a line-by-line port of
 *
 *   play_rng.py          the SHA-256 counter draws, the integer softmax, splitmix64 and the seeded shuffle
 *   play_config.py       validation of a configuration, with Python's refusal messages
 *   play_presets.py      the named modes (PRESET_TABLE), every one of them, clocking included
 *   play_pool.py         eligibility: exclusion rules, media checks, duplicate bytes
 *   play_order.py        the order the cursor shapes walk (capture time, features, tag ordinals)
 *   gravity_affinity.py  the milli-affinity between two clips (the fast path, which equals the reference)
 *   play_paths.py        walkers and the single voice of a round
 *   play_engine.py       the scheduler itself, the adjacency of the layouts and the work budget
 *   play_clock.py        resolve_clocks: each loop's ratio, phase, drift, rate and offset
 *
 * Everything that decides a clip is integer arithmetic (BigInt where a value can pass 2**53), the IEEE
 * operations Python performs in the same order (+ - * / sqrt, floor), or a SHA-256 draw, so the same input
 * gives the same bytes in Node, Chromium, Firefox and WebKit. Strings that decide anything are compared by
 * code point, as Python compares them.
 *
 * The port stops at the schedule. Python goes on to encode a composition state for the offline renderer and
 * can refuse that state for the renderer's span and segment limits; the browser writes no state, so those
 * refusals do not apply here. Anything outside what is ported throws `PlayUnportedError`, naming it; nothing
 * is approximated:
 *   - text whose meaning depends on the Python interpreter's Unicode tables or version: a keyword with
 *     non-ASCII letters (str.lower) while the keywords component is weighted, a duration or rational with
 *     '_' digit separators, non-ASCII digits or spaces around '/' (Fraction and Decimal accept these in some
 *     Python versions only);
 *   - a capture time outside the ISO 8601 forms ported here: YYYY-MM-DD, optionally followed by 'T' or a
 *     space and HH:MM, HH:MM:SS or HH:MM:SS.ffffff (1 to 6 digits, '.' or ','), optionally followed by 'Z'
 *     or an offset ±HH:MM (the form tools.media.index_clips writes);
 *   - a layout family other than the authored layouts and the strips preset.
 * JSON numbers are read as JavaScript reads them, so 7 and 7.0 are the same value here.
 *
 * A classic script: no modules and no dependencies. It defines globalThis.SimvltaneaPlay and, under Node,
 * module.exports. Nothing here reads a clock, the environment or Math.random.
 */
(function (root) {
  'use strict';

  class PlayError extends Error {
    constructor(message) { super(message); this.name = 'PlayError'; }
  }
  class PlayUnportedError extends PlayError {
    constructor(message) { super(`not ported to the browser: ${message}`); this.name = 'PlayUnportedError'; }
  }
  const unported = message => { throw new PlayUnportedError(message); };

  // ---------------------------------------------------------------- SHA-256 (synchronous)
  const SHA_K = new Uint32Array([
    0x428a2f98, 0x71374491, 0xb5c0fbcf, 0xe9b5dba5, 0x3956c25b, 0x59f111f1, 0x923f82a4, 0xab1c5ed5,
    0xd807aa98, 0x12835b01, 0x243185be, 0x550c7dc3, 0x72be5d74, 0x80deb1fe, 0x9bdc06a7, 0xc19bf174,
    0xe49b69c1, 0xefbe4786, 0x0fc19dc6, 0x240ca1cc, 0x2de92c6f, 0x4a7484aa, 0x5cb0a9dc, 0x76f988da,
    0x983e5152, 0xa831c66d, 0xb00327c8, 0xbf597fc7, 0xc6e00bf3, 0xd5a79147, 0x06ca6351, 0x14292967,
    0x27b70a85, 0x2e1b2138, 0x4d2c6dfc, 0x53380d13, 0x650a7354, 0x766a0abb, 0x81c2c92e, 0x92722c85,
    0xa2bfe8a1, 0xa81a664b, 0xc24b8b70, 0xc76c51a3, 0xd192e819, 0xd6990624, 0xf40e3585, 0x106aa070,
    0x19a4c116, 0x1e376c08, 0x2748774c, 0x34b0bcb5, 0x391c0cb3, 0x4ed8aa4a, 0x5b9cca4f, 0x682e6ff3,
    0x748f82ee, 0x78a5636f, 0x84c87814, 0x8cc70208, 0x90befffa, 0xa4506ceb, 0xbef9a3f7, 0xc67178f2]);
  const SHA_W = new Uint32Array(64);

  function sha256(bytes) {
    const length = bytes.length, total = ((length + 9 + 63) >> 6) << 6;
    const data = new Uint8Array(total);
    data.set(bytes);
    data[length] = 0x80;
    const bits = length * 8;
    const view = new DataView(data.buffer);
    view.setUint32(total - 8, Math.floor(bits / 0x100000000));
    view.setUint32(total - 4, bits >>> 0);
    let h0 = 0x6a09e667, h1 = 0xbb67ae85, h2 = 0x3c6ef372, h3 = 0xa54ff53a;
    let h4 = 0x510e527f, h5 = 0x9b05688c, h6 = 0x1f83d9ab, h7 = 0x5be0cd19;
    const w = SHA_W;
    for (let offset = 0; offset < total; offset += 64) {
      for (let i = 0; i < 16; i++) w[i] = view.getUint32(offset + i * 4);
      for (let i = 16; i < 64; i++) {
        const a = w[i - 15], b = w[i - 2];
        const s0 = ((a >>> 7) | (a << 25)) ^ ((a >>> 18) | (a << 14)) ^ (a >>> 3);
        const s1 = ((b >>> 17) | (b << 15)) ^ ((b >>> 19) | (b << 13)) ^ (b >>> 10);
        w[i] = (w[i - 16] + s0 + w[i - 7] + s1) | 0;
      }
      let a = h0, b = h1, c = h2, d = h3, e = h4, f = h5, g = h6, h = h7;
      for (let i = 0; i < 64; i++) {
        const S1 = ((e >>> 6) | (e << 26)) ^ ((e >>> 11) | (e << 21)) ^ ((e >>> 25) | (e << 7));
        const ch = (e & f) ^ (~e & g);
        const t1 = (h + S1 + ch + SHA_K[i] + w[i]) | 0;
        const S0 = ((a >>> 2) | (a << 30)) ^ ((a >>> 13) | (a << 19)) ^ ((a >>> 22) | (a << 10));
        const maj = (a & b) ^ (a & c) ^ (b & c);
        const t2 = (S0 + maj) | 0;
        h = g; g = f; f = e; e = (d + t1) | 0; d = c; c = b; b = a; a = (t1 + t2) | 0;
      }
      h0 = (h0 + a) | 0; h1 = (h1 + b) | 0; h2 = (h2 + c) | 0; h3 = (h3 + d) | 0;
      h4 = (h4 + e) | 0; h5 = (h5 + f) | 0; h6 = (h6 + g) | 0; h7 = (h7 + h) | 0;
    }
    const out = new Uint8Array(32), outView = new DataView(out.buffer);
    [h0, h1, h2, h3, h4, h5, h6, h7].forEach((value, i) => outView.setUint32(i * 4, value >>> 0));
    return out;
  }
  const hex = bytes => Array.from(bytes, byte => byte.toString(16).padStart(2, '0')).join('');
  const sha256Hex = text => hex(sha256(utf8(text)));

  const ENCODER = new TextEncoder();
  // A lone surrogate cannot be written as UTF-8: Python's .encode('utf-8') refuses it, so this does too.
  const LONE_SURROGATE = /[\ud800-\udbff](?![\udc00-\udfff])|(?<![\ud800-\udbff])[\udc00-\udfff]/;
  function utf8(text) {
    if (LONE_SURROGATE.test(text)) throw new PlayError('text holds a lone surrogate');
    return ENCODER.encode(text);
  }

  // ---------------------------------------------------------------- Python's semantics, where they decide
  const isDict = value => value !== null && typeof value === 'object' && !Array.isArray(value);
  const isNumber = value => typeof value === 'number';
  const has = (object, key) => Object.prototype.hasOwnProperty.call(object, key);
  const get = (object, key, fallback = null) => (isDict(object) && has(object, key) ? object[key] : fallback);
  // bool(value) in Python: None, False, 0, 0.0, '', [] and {} are false; NaN is true.
  function truthy(value) {
    if (value === null || value === undefined || value === false || value === 0 || value === '') return false;
    if (Array.isArray(value)) return value.length > 0;
    if (isDict(value)) return Object.keys(value).length > 0;
    return true;
  }
  // str.strip(): Python's whitespace (str.isspace), which is not String.prototype.trim's.
  const PY_SPACE = '\t\n\v\f\r\x1c\x1d\x1e\x1f \x85\xa0         ' +
    '       　';
  function pyStrip(text) {
    let start = 0, end = text.length;
    while (start < end && PY_SPACE.includes(text[start])) start += 1;
    while (end > start && PY_SPACE.includes(text[end - 1])) end -= 1;
    return text.slice(start, end);
  }
  const codePoints = text => Array.from(text).length;
  // Python orders strings by code point; JavaScript's < orders UTF-16 code units. They differ only above U+FFFF.
  function cpCompare(a, b) {
    if (a === b) return 0;
    const n = Math.min(a.length, b.length);
    for (let i = 0; i < n; i++) {
      const x = a.codePointAt(i), y = b.codePointAt(i);
      if (x !== y) return x < y ? -1 : 1;
      if (x > 0xffff) i += 1;
    }
    return a.length < b.length ? -1 : a.length > b.length ? 1 : 0;
  }
  const bigCompare = (a, b) => (a < b ? -1 : a > b ? 1 : 0);
  // Python's floor division and modulo for integers held as Numbers (exact below 2**53).
  function floorDiv(a, b) {
    let q = Math.floor(a / b);
    while (q * b > a) q -= 1;
    while ((q + 1) * b <= a) q += 1;
    return q;
  }
  // gravity_affinity.round_half_up_div: floor(num/den + 1/2), den > 0, exact.
  function roundHalfUpDiv(num, den) {
    const top = 2 * num + den, bottom = 2 * den;
    if (Math.abs(top) < 2 ** 52 && bottom < 2 ** 52) return floorDiv(top, bottom);
    const q = BigInt(top) / BigInt(bottom), r = BigInt(top) % BigInt(bottom);
    return Number(r < 0n ? q - 1n : q);
  }
  const quantizeHalfUp = value => Math.floor(value + 0.5);      // int((x + 0.5) // 1)
  // Python's round() of a float: half to even.
  function pyRound(value) {
    const floor = Math.floor(value), diff = value - floor;
    if (diff > 0.5) return floor + 1;
    if (diff < 0.5) return floor;
    return floor % 2 === 0 ? floor : floor + 1;
  }
  // str(float) for the bounds in messages: Python writes a whole float with '.0'.
  const pyFloat = value => (Number.isInteger(value) && Math.abs(value) < 1e16 ? value.toFixed(1) : String(value));
  // repr() of a str, as Python writes it in a message.
  function pyStrRepr(text) {
    const quote = text.includes("'") && !text.includes('"') ? '"' : "'";
    let out = '';
    for (const ch of text) {
      const code = ch.codePointAt(0);
      if (ch === quote || ch === '\\') out += `\\${ch}`;
      else if (ch === '\n') out += '\\n';
      else if (ch === '\r') out += '\\r';
      else if (ch === '\t') out += '\\t';
      else if (code < 0x20 || (code >= 0x7f && code <= 0xa0) || code === 0xad) out += `\\x${code.toString(16).padStart(2, '0')}`;
      else out += ch;
    }
    return quote + out + quote;
  }
  function pyRepr(value) {
    if (typeof value === 'string') return pyStrRepr(value);
    if (Array.isArray(value)) return `[${value.map(pyRepr).join(', ')}]`;
    if (value === null || value === undefined) return 'None';
    if (value === true) return 'True';
    if (value === false) return 'False';
    return String(value);
  }
  const pyTypeName = value => (value === null ? 'NoneType' : typeof value === 'string' ? 'str' :
    typeof value === 'boolean' ? 'bool' : typeof value === 'number' ? (Number.isInteger(value) ? 'int' : 'float') :
      Array.isArray(value) ? 'list' : 'dict');
  // str() of a JSON value used as an id (only a matching id survives the check that follows).
  const pyStr = value => (typeof value === 'string' ? value : value === null ? 'None' : value === true ? 'True' :
    value === false ? 'False' : typeof value === 'number' ? String(value) : pyRepr(value));
  const sortedStrings = values => values.slice().sort(cpCompare);
  const clone = value => (value === undefined ? undefined : JSON.parse(JSON.stringify(value)));

  // ---------------------------------------------------------------- exact rationals (Fraction)
  const babs = value => (value < 0n ? -value : value);
  function bgcd(a, b) { a = babs(a); b = babs(b); while (b) [a, b] = [b, a % b]; return a; }
  function frac(num, den = 1n) {
    if (den === 0n) throw new PlayError('division by zero');
    if (den < 0n) { num = -num; den = -den; }
    const g = bgcd(num, den) || 1n;
    return [num / g, den / g];
  }
  const fadd = (a, b) => frac(a[0] * b[1] + b[0] * a[1], a[1] * b[1]);
  const fsub = (a, b) => frac(a[0] * b[1] - b[0] * a[1], a[1] * b[1]);
  const fmul = (a, b) => frac(a[0] * b[0], a[1] * b[1]);
  const fneg = a => [-a[0], a[1]];
  const fcmp = (a, b) => bigCompare(a[0] * b[1], b[0] * a[1]);
  const fstr = a => (a[1] === 1n ? String(a[0]) : `${a[0]}/${a[1]}`);      // str(Fraction)
  const ffloor = a => (a[0] >= 0n ? a[0] / a[1] : -((-a[0] + a[1] - 1n) / a[1]));
  // The exact value of a finite double.
  function fromDouble(value) {
    if (!Number.isFinite(value)) throw new PlayError('not a finite number');
    if (Number.isInteger(value)) return [BigInt(value), 1n];
    let den = 1n, x = value;
    while (!Number.isInteger(x)) { x *= 2; den *= 2n; }
    return frac(BigInt(x), den);
  }
  // Decimal text (digits, optional '.', optional exponent) as an exact rational; the caller bounds the exponent.
  function fromDecimalText(sign, whole, fraction, exponent) {
    let num = BigInt((whole || '') + (fraction || '') || '0');
    let den = 10n ** BigInt((fraction || '').length);
    const e = BigInt(exponent || 0);
    if (e >= 0n) num *= 10n ** e; else den *= 10n ** -e;
    return frac(sign === '-' ? -num : num, den);
  }
  /* Fraction(text) for the text Python's Fraction reads the same way in every supported version; anything
   * that only some versions read ('_' separators, spaces around '/', non-ASCII digits) is not ported. Returns
   * null where Python raises ValueError or ZeroDivisionError. */
  const FRACTION_TEXT = /^([-+]?)(?=\d|\.\d)(\d*)(?:\/(\d+)|(?:\.(\d*))?(?:[eE]([-+]?\d+))?)$/;
  function parseFraction(text) {
    const body = pyStrip(text);
    if (/[^\x00-\x7f]/.test(body) || body.includes('_') || /\s\/|\/\s/.test(body)) {
      unported('a number written with "_" separators, non-ASCII characters or spaces around "/"');
    }
    const match = FRACTION_TEXT.exec(body);
    if (!match) return null;
    const [, sign, whole, denom, fraction, exponent] = match;
    if (denom !== undefined) {
      if (BigInt(denom) === 0n) return null;
      return frac(BigInt((sign === '-' ? '-' : '') + (whole || '0')), BigInt(denom));
    }
    if (exponent !== undefined && Math.abs(Number(exponent)) > 400) unported('a number with an exponent beyond 400');
    return fromDecimalText(sign, whole, fraction, exponent);
  }

  // ---------------------------------------------------------------- play_rng
  const GRAVITY_RNG = 'gravity-sha256-v1';
  const BITS_PER_UNIT = 8;
  const MANTISSA = [1073741824, 1121280436, 1170923762, 1222764986, 1276901417, 1333434672, 1392470869,
    1454120821, 1518500250, 1585730000, 1655936265, 1729250827, 1805811301, 1885761398, 1969251188, 2056437387]
    .map(BigInt);
  const MASK = (1n << 64n) - 1n;
  // json.dumps(sort_keys=True, separators=(',', ':'), ensure_ascii=False) of the values a draw names.
  function canonical(value) {
    if (Array.isArray(value)) return `[${value.map(canonical).join(',')}]`;
    if (isDict(value)) {
      return `{${Object.keys(value).sort(cpCompare).map(key => `${JSON.stringify(key)}:${canonical(value[key])}`).join(',')}}`;
    }
    if (typeof value === 'number' && !Number.isInteger(value)) throw new PlayError('a draw names only integers');
    return JSON.stringify(value);
  }
  function draw64(seed, ...domain) {
    const digest = sha256(utf8(canonical([GRAVITY_RNG, seed, ...domain])));
    let value = 0n;
    for (let i = 0; i < 8; i++) value = (value << 8n) | BigInt(digest[i]);
    return value;
  }
  const drawMod = (value, size) => Number(value % BigInt(size));
  function weightedPick(items, n16, u) {
    const top = Math.max(...n16);
    const weights = n16.map(n => {
      const q = floorDiv(n - top, 16), r = n - top - 16 * q;
      return -q <= 62 ? MANTISSA[r] >> BigInt(-q) : 0n;
    });
    const total = weights.reduce((sum, w) => sum + w, 0n);
    let target = (u * total) >> 64n;
    for (let i = 0; i < items.length; i++) {
      if (target < weights[i]) return items[i];
      target -= weights[i];
    }
    throw new Error('unreachable');
  }
  function splitmix64(state) {
    state = (state + 0x9E3779B97F4A7C15n) & MASK;
    let z = state;
    z = ((z ^ (z >> 30n)) * 0xBF58476D1CE4E5B9n) & MASK;
    z = ((z ^ (z >> 27n)) * 0x94D049BB133111EBn) & MASK;
    return [state, z ^ (z >> 31n)];
  }
  function sampleIndices(seed64, size, count) {
    if (count >= size) return Array.from({length: size}, (_, i) => i);
    const chosen = new Set();
    let state = seed64 & MASK, out;
    while (chosen.size < count) {
      [state, out] = splitmix64(state);
      chosen.add(Number(out % BigInt(size)));
    }
    return [...chosen].sort((a, b) => a - b);
  }
  function shuffled(items, seed, ...domain) {
    const keyed = items.map(item => [draw64(seed, ...domain, item), item]);
    keyed.sort((a, b) => bigCompare(a[0], b[0]) || cpCompare(a[1], b[1]));
    return keyed.map(pair => pair[1]);
  }

  // ---------------------------------------------------------------- gravity_affinity: constants
  const AFFINITY_SCALE = 1000;
  const DEFAULT_WEIGHTS = {subjects: 0.22, keywords: 0.10, context: 0.14, mood: 0.10, color: 0.16, tone: 0.10,
    motion: 0.10, framing: 0.08};
  const EXTRA_COMPONENTS = ['environment', 'shot', 'orientation'];
  const ALL_COMPONENTS = [...Object.keys(DEFAULT_WEIGHTS), ...EXTRA_COMPONENTS];
  const PRIOR_WEIGHT = 0.05;
  const PROMINENCE_RANK = 4.0;
  const COMPONENT_SCALE = 10 ** 12;
  const WEIGHT_SCALE = 1000;
  const WEIGHT_RANGE = [-1.0, 1.0];
  const DEN_UNIT = COMPONENT_SCALE / AFFINITY_SCALE;
  const MOTION_LEVEL = {still: 0, subtle: 1, moderate: 2, intense: 3};
  const SHOT = {close_up: 0, medium: 1, wide: 2};
  const TIME = {day: 0, golden_hour: 1, dusk: 2, night: 3};
  const SETTING = {'indoor|mixed': 0.5, 'mixed|outdoor': 0.5};
  const ENVIRONMENT = {'domestic|workplace': 0.3, 'studio|workplace': 0.3, 'transit|urban': 0.5, 'event|urban': 0.3,
    'domestic|studio': 0.2};
  const MOOD_VA = {calm: [0.5, -0.6], serene: [0.6, -0.7], tender: [0.7, -0.3], intimate: [0.6, -0.2],
    joyful: [0.9, 0.6], playful: [0.7, 0.5], energetic: [0.5, 0.9], chaotic: [-0.3, 0.9], eerie: [-0.5, 0.2],
    melancholic: [-0.6, -0.4]};
  const MOOD_RADIUS = 1.6;
  const COLOR_RGB = {red: [200, 40, 40], orange: [230, 130, 40], yellow: [235, 210, 60], green: [60, 150, 70],
    teal: [40, 150, 150], blue: [50, 90, 200], purple: [120, 60, 170], pink: [230, 130, 170], brown: [120, 80, 50],
    black: [15, 15, 15], white: [240, 240, 240], gray: [128, 128, 128], gold: [210, 170, 60]};
  const PALETTE_RANGE = 220.0, LUMA_SIGMA = 0.15, SAT_SIGMA = 0.12, MOTION_FULL = 0.12, HUE_SAT_REF = 0.30;
  const table = (object, key) => (typeof key === 'string' && has(object, key) ? object[key] : null);

  function quantizeComponent(value) {
    const q = quantizeHalfUp(value * COMPONENT_SCALE);
    return q < 0 ? 0 : q > COMPONENT_SCALE ? COMPONENT_SCALE : q;
  }
  function weightMilli(weight) {
    const magnitude = quantizeHalfUp(Math.abs(weight) * WEIGHT_SCALE);
    return weight < 0 ? -magnitude : magnitude;
  }

  // ---------------------------------------------------------------- gravity_affinity: profiles
  const HEX_COLOUR = /^#?([0-9a-fA-F]{6})$/;
  function hexRgb(value) {
    if (typeof value !== 'string') return null;
    const match = HEX_COLOUR.exec(value);
    if (!match) return null;
    const s = match[1];
    return [parseInt(s.slice(0, 2), 16), parseInt(s.slice(2, 4), 16), parseInt(s.slice(4, 6), 16)];
  }
  const seq = value => (Array.isArray(value) ? value : []);
  const known = value => (typeof value === 'string' && value && value !== 'unclear' ? value : null);
  const finite01 = value => (isNumber(value) && Number.isFinite(value) && value >= 0 ? value : null);
  const compareTuples = (a, b) => {
    for (let i = 0; i < a.length; i++) {
      const d = Array.isArray(a[i]) ? compareTuples(a[i], b[i]) : (a[i] < b[i] ? -1 : a[i] > b[i] ? 1 : 0);
      if (d) return d;
    }
    return 0;
  };

  function clipProfile(record) {
    let analysis = get(record, 'analysis'), feats = get(record, 'features');
    analysis = isDict(analysis) && Object.keys(analysis).length ? analysis : null;
    feats = isDict(feats) && Object.keys(feats).length ? feats : null;
    const p = {id: pyStr(record.id), tagged: Boolean(analysis), subjects: [], keywords: [], keywordsAscii: true,
      setting: null, environment: null, time_of_day: null, moods: [], palette_names: [], motion_level: null,
      shot: null, hue: null, saturation: null, luma: null, motion: null, palette: [], orientation: null};
    if (analysis) {
      const seen = new Map();
      seq(analysis.subjects).forEach((term, i) => {
        if (typeof term === 'string' && term && !seen.has(term)) seen.set(term, PROMINENCE_RANK / (PROMINENCE_RANK + i));
      });
      p.subjects = [...seen.entries()].sort((a, b) => cpCompare(a[0], b[0]));
      const words = new Set();
      for (const w of seq(analysis.keywords)) {
        if (typeof w !== 'string') continue;
        const stripped = pyStrip(w);
        if (!stripped) continue;
        if (/[^\x00-\x7f]/.test(stripped)) p.keywordsAscii = false;
        words.add(stripped.replace(/[A-Z]/g, ch => ch.toLowerCase()));
      }
      p.keywords = sortedStrings([...words]);
      p.setting = known(analysis.setting);
      p.environment = known(analysis.environment);
      p.time_of_day = known(analysis.time_of_day);
      p.moods = sortedStrings([...new Set(seq(analysis.mood).filter(m => typeof m === 'string' && has(MOOD_VA, m)))]);
      p.palette_names = sortedStrings([...new Set(seq(analysis.palette).filter(c => typeof c === 'string' && has(COLOR_RGB, c)))]);
      p.motion_level = table(MOTION_LEVEL, known(analysis.motion_level));
      p.shot = table(SHOT, known(analysis.shot));
    }
    if (feats) {
      const hue = finite01(get(feats, 'hue'));
      p.hue = hue === null ? null : hue % 1.0;
      p.saturation = finite01(get(feats, 'saturation'));
      p.luma = finite01(get(feats, 'luma'));
      p.motion = finite01(get(feats, 'motion'));
      const pal = [];
      for (const entry of seq(feats.palette)) {
        const rgb = isDict(entry) ? hexRgb(has(entry, 'hex') ? entry.hex : '') : null;
        const share = isDict(entry) ? finite01(get(entry, 'share')) : null;
        if (rgb !== null && truthy(share) && share <= 1.0) pal.push([rgb, share]);
      }
      p.palette = pal.sort(compareTuples);
      const o = get(feats, 'orientation');
      p.orientation = o === 'portrait' || o === 'landscape' ? o : null;
    }
    return p;
  }

  // ---------------------------------------------------------------- gravity_affinity: similarities
  function ruzickaWeighted(a, b) {
    let num = 0.0, den = 0.0, i = 0, j = 0;
    const la = a.length, lb = b.length;
    while (i < la && j < lb) {
      const [ta, wa] = a[i], [tb, wb] = b[j];
      const order = cpCompare(ta, tb);
      if (order === 0) {
        if (wa < wb) { num += wa; den += wb; } else { num += wb; den += wa; }
        i += 1; j += 1;
      } else if (order < 0) { den += wa; i += 1; } else { den += wb; j += 1; }
    }
    while (i < la) { den += a[i][1]; i += 1; }
    while (j < lb) { den += b[j][1]; j += 1; }
    return den > 0 ? num / den : 0.0;
  }
  // _palette_similarity: the reference form (sqrt in every cell), used for the palette names.
  function paletteSimilarity(pa, pb) {
    const rows = pa.map(([[p0, p1, p2]]) => pb.map(([[q0, q1, q2]]) => {
      const rbar = (p0 + q0) / 2.0, dr = p0 - q0, dg = p1 - q1, db = p2 - q2;
      return Math.sqrt((2.0 + rbar / 256.0) * dr * dr + 4.0 * dg * dg + (2.0 + (255.0 - rbar) / 256.0) * db * db);
    }));
    let totalA = 0.0, accA = 0.0;
    pa.forEach(([, share], i) => { totalA += share; accA += share * Math.min(...rows[i]); });
    let totalB = 0.0, accB = 0.0;
    pb.forEach(([, share], j) => { totalB += share; accB += share * Math.min(...rows.map(row => row[j])); });
    const d = (accA / totalA + accB / totalB) / 2.0;
    return Math.max(0.0, 1.0 - d / PALETTE_RANGE);
  }
  const REDMEAN_RED = Array.from({length: 511}, (_, s) => 2.0 + (s / 2.0) / 256.0);
  const REDMEAN_BLUE = Array.from({length: 511}, (_, s) => 2.0 + (255.0 - s / 2.0) / 256.0);
  function paletteWeighted(pa, totalA, pb, totalB) {
    const columnMin = new Array(pb.length).fill(Infinity);
    let accA = 0.0;
    for (const [p0, p1, p2, share] of pa) {
      let rowMin = Infinity;
      for (let j = 0; j < pb.length; j++) {
        const [q0, q1, q2] = pb[j];
        const s = p0 + q0, dr = p0 - q0, dg = p1 - q1, db = p2 - q2;
        const x = REDMEAN_RED[s] * dr * dr + 4.0 * dg * dg + REDMEAN_BLUE[s] * db * db;
        if (x < rowMin) rowMin = x;
        if (x < columnMin[j]) columnMin[j] = x;
      }
      accA += share * Math.sqrt(rowMin);
    }
    let accB = 0.0;
    pb.forEach((entry, j) => { accB += entry[3] * Math.sqrt(columnMin[j]); });
    const d = (accA / totalA + accB / totalB) / 2.0;
    return Math.max(0.0, 1.0 - d / PALETTE_RANGE);
  }
  function mean(values) {
    let total = 0.0, count = 0;
    for (const v of values) if (v !== null) { total += v; count += 1; }
    return count ? total / count : null;
  }
  const pairKey = (a, b) => (cpCompare(a, b) <= 0 ? `${a}|${b}` : `${b}|${a}`);
  function simContext(a, b) {
    const parts = [];
    if (a.setting && b.setting) parts.push(a.setting === b.setting ? 1.0 : get(SETTING, pairKey(a.setting, b.setting), 0.0));
    if (a.environment && b.environment) {
      parts.push(a.environment === b.environment ? 1.0 : get(ENVIRONMENT, pairKey(a.environment, b.environment), 0.0));
    }
    if (a.time_of_day && b.time_of_day) {
      const ta = table(TIME, a.time_of_day), tb = table(TIME, b.time_of_day);
      if (a.time_of_day === b.time_of_day) parts.push(1.0);
      else if (ta !== null && tb !== null) parts.push(1.0 - Math.abs(ta - tb) / 3.0);
      else parts.push((ta === null ? tb : ta) === TIME.night ? 0.5 : 0.25);
    }
    return mean(parts);
  }
  function simMood(a, b) {
    if (!(a.moods.length && b.moods.length)) return null;
    const directed = (x, y) => {
      let acc = 0.0;
      for (const m of x) {
        const va = MOOD_VA[m];
        let best = 0.0;
        for (const n of y) {
          const vb = MOOD_VA[n], dx = va[0] - vb[0], dy = va[1] - vb[1];
          best = Math.max(best, Math.max(0.0, 1.0 - Math.sqrt(dx * dx + dy * dy) / MOOD_RADIUS));
        }
        acc += best;
      }
      return acc / x.length;
    };
    return (directed(a.moods, b.moods) + directed(b.moods, a.moods)) / 2.0;
  }
  function simFraming(a, b) {
    const parts = [];
    if (a.orientation && b.orientation) parts.push(a.orientation === b.orientation ? 1.0 : 0.4);
    if (a.shot !== null && b.shot !== null) parts.push(1.0 - Math.abs(a.shot - b.shot) / 2.0);
    return mean(parts);
  }
  function simEnvironment(a, b) {
    if (!(a.environment && b.environment)) return null;
    return a.environment === b.environment ? 1.0 : get(ENVIRONMENT, pairKey(a.environment, b.environment), 0.0);
  }
  const simShot = (a, b) => (a.shot === null || b.shot === null ? null : 1.0 - Math.abs(a.shot - b.shot) / 2.0);
  const simOrientation = (a, b) => (!(a.orientation && b.orientation) ? null : a.orientation === b.orientation ? 1.0 : 0.0);

  // ---------------------------------------------------------------- gravity_affinity: the model
  function idf(documents) {
    const m = documents.length, df = new Map();
    for (const doc of documents) for (const term of new Set(doc)) df.set(term, (df.get(term) || 0) + 1);
    const out = new Map();
    for (const [term, n] of df) out.set(term, Math.sqrt((1.0 + m) / (1.0 + n)));
    return out;
  }
  const quantized = value => (value === null ? -1 : quantizeComponent(value));

  function buildAffinityModel(records, weights) {
    const profiles = new Map();
    for (const record of records) {
      const prof = clipProfile(record);
      if (profiles.has(prof.id)) throw new PlayError(`duplicate clip id: ${prof.id}`);
      profiles.set(prof.id, prof);
    }
    const tagged = [...profiles.values()].filter(p => p.tagged);
    const subjectIdf = idf(tagged.map(p => p.subjects.map(([t]) => t)));
    const keywordIdf = idf(tagged.map(p => p.keywords));
    const weightsMilli = {};
    for (const name of Object.keys(weights).sort()) weightsMilli[name] = weightMilli(weights[name]);
    const active = Object.keys(weightsMilli).filter(name => weightsMilli[name] !== 0);
    if (active.includes('keywords') && [...profiles.values()].some(p => !p.keywordsAscii)) {
      unported('a keyword with non-ASCII letters while relation.weights.keywords is not 0 (its lower case is ' +
        "Python's str.lower)");
    }
    const prep = new Map();
    for (const [id, p] of profiles) {
      const palette = p.palette.map(([[r, g, b], share]) => [r, g, b, share]);
      let total = 0.0;
      for (const entry of palette) total += entry[3];
      prep.set(id, {profile: p, subjects: p.subjects.map(([t, w]) => [t, w * (subjectIdf.has(t) ? subjectIdf.get(t) : 1.0)]),
        keywords: p.keywords.map(t => [t, 1.0 * (keywordIdf.has(t) ? keywordIdf.get(t) : 1.0)]),
        hasHue: p.hue !== null && p.saturation !== null, palette, paletteTotal: total,
        motionScaled: p.motion === null ? null : Math.min(1.0, p.motion / MOTION_FULL)});
    }
    const finish = (total, count) => (count ? quantizeComponent(total / count) : -1);
    /* The categorical components depend only on a clip's tag combination, so (as Python memoises them by interned
     * combination) each is computed once per pair of combinations and read back after that. */
    const internFields = {
      ctx: p => JSON.stringify([p.setting, p.environment, p.time_of_day]), mood: p => JSON.stringify(p.moods),
      framing: p => JSON.stringify([p.orientation, p.shot]), env: p => JSON.stringify(p.environment),
      shotId: p => JSON.stringify(p.shot), orient: p => JSON.stringify(p.orientation), names: p => JSON.stringify(p.palette_names)};
    for (const [field, keyOf] of Object.entries(internFields)) {
      const table = new Map();
      for (const item of prep.values()) {
        const key = keyOf(item.profile);
        if (!table.has(key)) table.set(key, table.size);
        item[field] = table.get(key);
      }
    }
    const memoised = (field, similarity) => {
      const memo = new Map();
      return (x, y) => {
        const key = x[field] * 1048576 + y[field];
        let hit = memo.get(key);
        if (hit === undefined) { hit = quantized(similarity(x.profile, y.profile)); memo.set(key, hit); }
        return hit;
      };
    };
    const namesMemo = new Map();
    const namesSimilarity = (x, y) => {
      const key = x.names * 1048576 + y.names;
      let hit = namesMemo.get(key);
      if (hit === undefined) {
        hit = x.profile.palette_names.length && y.profile.palette_names.length ?
          paletteSimilarity(x.profile.palette_names.map(n => [COLOR_RGB[n], 1.0]), y.profile.palette_names.map(n => [COLOR_RGB[n], 1.0])) :
          null;
        namesMemo.set(key, hit);
      }
      return hit;
    };
    const builders = {
      subjects: (x, y) => (x.subjects.length && y.subjects.length ? quantizeComponent(ruzickaWeighted(x.subjects, y.subjects)) : -1),
      keywords: (x, y) => (x.keywords.length && y.keywords.length ? quantizeComponent(ruzickaWeighted(x.keywords, y.keywords)) : -1),
      color: (x, y) => {
        let total = 0.0, count = 0;
        if (x.hasHue && y.hasHue) {
          let d = Math.abs(x.profile.hue - y.profile.hue);
          d = Math.min(d, 1.0 - d) * 2.0;
          const trust = Math.min(1.0, Math.sqrt(x.profile.saturation * y.profile.saturation) / HUE_SAT_REF);
          total += 1.0 - trust * d; count += 1;
        }
        if (x.palette.length && y.palette.length) {
          total += paletteWeighted(x.palette, x.paletteTotal, y.palette, y.paletteTotal); count += 1;
        }
        const names = namesSimilarity(x, y);
        if (names !== null) { total += names; count += 1; }
        return finish(total, count);
      },
      tone: (x, y) => {
        let total = 0.0, count = 0;
        const a = x.profile, b = y.profile;
        if (a.luma !== null && b.luma !== null) { const z = (a.luma - b.luma) / LUMA_SIGMA; total += 1.0 / (1.0 + z * z); count += 1; }
        if (a.saturation !== null && b.saturation !== null) {
          const z = (a.saturation - b.saturation) / SAT_SIGMA; total += 1.0 / (1.0 + z * z); count += 1;
        }
        return finish(total, count);
      },
      motion: (x, y) => {
        let total = 0.0, count = 0;
        const a = x.profile, b = y.profile;
        if (a.motion_level !== null && b.motion_level !== null) { total += 1.0 - Math.abs(a.motion_level - b.motion_level) / 3.0; count += 1; }
        if (x.motionScaled !== null && y.motionScaled !== null) { total += 1.0 - Math.abs(x.motionScaled - y.motionScaled); count += 1; }
        return finish(total, count);
      },
      context: memoised('ctx', simContext), mood: memoised('mood', simMood), framing: memoised('framing', simFraming),
      environment: memoised('env', simEnvironment), shot: memoised('shotId', simShot),
      orientation: memoised('orient', simOrientation),
    };
    const plan = active.map(name => [builders[name], weightsMilli[name]]);
    const prior = weightMilli(PRIOR_WEIGHT);
    const SPLIT = 1048576;               // a component value q is q_high * SPLIT + q_low, so every partial sum is exact
    /* combine_milli in integers: (2 num + den U) // (2 den U) with num = prior * SCALE/2 + sum |w| c. The numerator can
     * pass 2**53, so it is held as high * SPLIT + low (both exact); the quotient (0..1000) is read from doubles and
     * taken as it is only when it lies clearly inside an integer interval, else computed again in BigInt. */
    function combine(high, low, den) {
      const numerator = 2 * (high * SPLIT + low) + den * DEN_UNIT, denominator = 2 * den * DEN_UNIT;
      const approx = numerator / denominator, floor = Math.floor(approx);
      let value;
      if (approx - floor > 1e-6 && approx - floor < 1 - 1e-6) value = floor;
      else {
        const exact = 2n * (BigInt(high) * BigInt(SPLIT) + BigInt(low)) + BigInt(den) * BigInt(DEN_UNIT);
        value = Number(exact / (2n * BigInt(den) * BigInt(DEN_UNIT)));
      }
      return value < 0 ? 0 : value > AFFINITY_SCALE ? AFFINITY_SCALE : value;
    }
    const priorHalf = COMPONENT_SCALE / 2;
    function affinityFast(pa, pb) {
      let high = prior * Math.floor(priorHalf / SPLIT), low = prior * (priorHalf % SPLIT), den = prior;
      for (const [component, weight] of plan) {
        const q = component(pa, pb);
        if (q >= 0) {
          const c = weight > 0 ? q : COMPONENT_SCALE - q, w = weight > 0 ? weight : -weight;
          high += w * Math.floor(c / SPLIT);
          low += w * (c % SPLIT);
          den += w;
        }
      }
      return combine(high, low, den);
    }
    // The pair is computed in the order Python's cache key gives it (the smaller id first); ids are indexed in that order.
    const ids = sortedStrings([...profiles.keys()]);
    const position = new Map(ids.map((id, at) => [id, at]));
    const prepared = ids.map(id => prep.get(id));
    const cache = new Map(), size = ids.length;
    function affinity(a, b) {
      let i = position.get(a), j = position.get(b);
      if (i > j) [i, j] = [j, i];
      const key = i * size + j;
      let hit = cache.get(key);
      if (hit === undefined) { hit = affinityFast(prepared[i], prepared[j]); cache.set(key, hit); }
      return hit;
    }
    return {profiles, affinity};
  }

  // ---------------------------------------------------------------- play_config
  const CLIP_ID = /^[A-Za-z0-9_-]{1,80}$/;
  const PRIVACY_FLAGS = ['readable_text', 'license_plate', 'document_or_screen', 'location_identifiable'];
  const SHARING_LEVELS = ['low', 'moderate', 'high'];
  const ORDER_AXES = ['none', 'captured_at', 'luma', 'luma_spread', 'saturation', 'hue', 'motion', 'duration',
    'motion_level', 'shot', 'time_of_day'];
  const SHAPES = ['random', 'sequential', 'converge', 'diverge', 'pingpong', 'round', 'playlist', 'follow'];
  const VOICE_SHAPES = SHAPES.filter(s => s !== 'round');
  const CURSOR_SHAPES = ['sequential', 'converge', 'diverge', 'pingpong'];
  const TAGS = ['shot', 'time_of_day', 'motion_level', 'environment', 'setting'];
  const MIN_HOLD = 0.25, MAX_SECONDS = 1000000.0, MAX_ID_LIST = 10000;
  const CLOCK_DENOMINATOR = 1000n, CLOCK_LIST_MAX = 12;
  const SECTIONS = ['order', 'path', 'relation', 'timing', 'exclusion', 'encoding', 'clocking', 'limits'];
  const MAX_SEGMENTS = 1024, MAX_FRAMES = 14400;
  const MAX_SAFE_SEED = 2 ** 53 - 1;

  const P = (section, name, type, def, extra = {}) => ({section, name, type, default: def, ...extra});
  const enumP = (section, name, def, choices) => P(section, name, 'enum', def, {choices});
  const numberP = (section, name, def, min, max, extra = {}) => P(section, name, 'number', def, {min, max, ...extra});
  const integerP = (section, name, def, min, max) => P(section, name, 'integer', def, {min, max});
  const PARAMETERS = [
    enumP('order', 'axis', 'none', ORDER_AXES),
    enumP('order', 'direction', 'ascending', ['ascending', 'descending']),
    enumP('order', 'missing', 'exclude', ['exclude', 'end', 'random']),
    enumP('path', 'shape', 'random', SHAPES),
    enumP('path', 'direction', 'forward', ['forward', 'backward']),
    integerP('path', 'step', 1, 1, 50),
    enumP('path', 'wrap', 'wrap', ['wrap', 'bounce', 'stop']),
    enumP('path', 'spread', 'even', ['even', 'together']),
    enumP('path', 'on_meet', 'bounce', ['bounce', 'restart', 'hold', 'stop']),
    enumP('path', 'groups', 'alternate', ['alternate', 'halves']),
    enumP('path', 'first_end', 'low', ['low', 'high']),
    integerP('path', 'window', 0, 0, 100),
    enumP('path', 'base', 'sequential', VOICE_SHAPES),
    enumP('path', 'voice', 'clips', ['clips', 'tags']),
    enumP('path', 'tag', 'shot', TAGS),
    integerP('path', 'delay_beats', 2, 1, 64),
    numberP('path', 'beat_seconds', 2.0, MIN_HOLD, 3600.0),
    P('path', 'pins', 'pin_list', []),
    numberP('relation', 'strength', 2.5, -4.0, 4.0),
    numberP('relation', 'temperature', 1.0, 0.1, 4.0),
    numberP('relation', 'independence', 0.25, 0.0, 1.0),
    numberP('relation', 'adjacency', 0.5, 0.0, 1.0),
    P('relation', 'anchors', 'id_list', []),
    numberP('relation', 'anchor_pull', 0.0, 0.0, 2.0),
    numberP('timing', 'hold_min', 4.0, MIN_HOLD, 3600.0),
    numberP('timing', 'hold_max', 12.0, MIN_HOLD, 3600.0),
    numberP('timing', 'stagger', 0.5, 0.0, 3600.0),
    P('timing', 'synchronized', 'boolean', false),
    numberP('timing', 'cooldown', 30.0, 0.0, MAX_SECONDS),
    numberP('timing', 'recency', 0.6, 0.0, 2.0),
    numberP('timing', 'recency_window', 120.0, MIN_HOLD, MAX_SECONDS),
    numberP('timing', 'novelty', 0.6, 0.0, 2.0),
    numberP('timing', 'swap_interval', 0.0, 0.0, MAX_SECONDS, {zero_or_min: MIN_HOLD}),
    P('exclusion', 'require_safety_clear', 'boolean', true),
    P('exclusion', 'exclude_privacy_flags', 'flag_list', sortedStrings(PRIVACY_FLAGS), {choices: PRIVACY_FLAGS}),
    P('exclusion', 'exclude_minors', 'boolean', true),
    enumP('exclusion', 'max_sharing_sensitivity', 'moderate', SHARING_LEVELS),
    enumP('exclusion', 'untagged_policy', 'allow', ['allow', 'exclude']),
    P('exclusion', 'exclude_ids', 'id_list', []),
    enumP('encoding', 'events', 'reroll', ['reroll', 'cue']),
    enumP('clocking', 'mode', 'off', ['off', 'free', 'sync']),
    P('clocking', 'master_rate', 'rational', '1', {min: '1/16', max: '8'}),
    P('clocking', 'cycle_seconds', 'rational', '4', {min: '1/4', max: '3600'}),
    P('clocking', 'ratios', 'rational_list', ['1'], {item_min: '1/16', item_max: '8'}),
    P('clocking', 'phases', 'rational_list', ['0'], {item_min: '0', item_max: '1', item_max_open: true,
      keywords: ['even', 'seeded']}),
    P('clocking', 'drift', 'rational_list', ['0'], {item_min: '-1/50', item_max: '1/50', keywords: ['seeded']}),
    P('clocking', 'drift_max', 'rational', '1/200', {min: '1/1000', max: '1/50'}),
    integerP('limits', 'max_events', 150000, 100, 1000000),
    integerP('limits', 'max_candidates', 400, 8, 5000),
    integerP('limits', 'max_score_ops', 30000000, 10000, 10000000000),
    integerP('limits', 'max_render_segments', MAX_SEGMENTS, 1, MAX_SEGMENTS),
    P('limits', 'refuse_unrenderable', 'boolean', false),
  ];
  const SECTION_KEYS = Object.fromEntries(SECTIONS.map(s => [s, PARAMETERS.filter(p => p.section === s).map(p => p.name)]));
  SECTION_KEYS.relation.push('weights');
  SECTION_KEYS.relation.sort();

  const defaultWeights = () => Object.fromEntries(ALL_COMPONENTS.map(name => [name, has(DEFAULT_WEIGHTS, name) ? DEFAULT_WEIGHTS[name] : 0.0]));
  function defaultConfig() {
    const cfg = Object.fromEntries(SECTIONS.map(s => [s, Object.fromEntries(PARAMETERS.filter(p => p.section === s)
      .map(p => [p.name, clone(p.default)]))]));
    cfg.relation.weights = defaultWeights();
    cfg.seed = 0;
    return cfg;
  }
  const defaultClocking = () => defaultConfig().clocking;

  function checkNumber(value, where, low, high) {
    const message = `${where} must be a number in ${pyFloat(low)}..${pyFloat(high)}`;
    if (!isNumber(value) || !Number.isFinite(value) || !(low <= value && value <= high)) throw new PlayError(message);
    return value;
  }
  function checkInteger(value, where, low, high) {
    const message = `${where} must be an integer in ${low}..${high}`;
    if (!isNumber(value) || !Number.isFinite(value) || !Number.isInteger(value) || !(low <= value && value <= high)) {
      throw new PlayError(message);
    }
    return value;
  }
  function checkList(value, where) {
    if (!Array.isArray(value)) throw new PlayError(`${where} must be a list, not ${pyTypeName(value)}`);
    return value.slice();
  }
  function checkIdent(value, where) {
    if (typeof value !== 'string' || !CLIP_ID.test(value)) throw new PlayError(`${where} must be an id matching [A-Za-z0-9_-]{1,80}`);
    return value;
  }
  const RATIONAL_TEXT = /^-?[0-9]{1,12}(?:\.[0-9]{1,12})?(?:\/[0-9]{1,12})?$/;
  // repr() of a JSON number, as far as the rational spelling can tell (an exponent form never matches).
  function numberText(value) {
    if (value !== 0 && (Math.abs(value) < 1e-4 || Math.abs(value) >= 1e16)) return 'e';
    return String(value);
  }
  function parseRational(text) {
    const negative = text.startsWith('-'), body = negative ? text.slice(1) : text;
    let value;
    if (body.includes('/')) {
      const [n, d] = body.split('/');
      if (BigInt(d) === 0n) return null;
      value = frac(BigInt(n), BigInt(d));
    } else {
      const [whole, fraction = ''] = body.split('.');
      value = fromDecimalText('', whole, fraction, 0);
    }
    return negative ? fneg(value) : value;
  }
  function checkRational(value, where, low, high, highOpen = false) {
    const shape = `${where} must be a rational from ${low} to ${high}${highOpen ? ' (not included)' : ''} with a ` +
      `denominator of at most ${CLOCK_DENOMINATOR}, written like 3/2 or 0.25`;
    if (typeof value !== 'string' && !isNumber(value)) throw new PlayError(shape);
    if (isNumber(value) && !Number.isFinite(value)) throw new PlayError(shape);
    const text = typeof value === 'string' ? value : numberText(value);
    if (!RATIONAL_TEXT.test(text) || (text.includes('.') && text.includes('/'))) throw new PlayError(shape);
    const number = parseRational(text);
    if (number === null) throw new PlayError(shape);
    const lo = parseRational(low), hi = parseRational(high);
    if (number[1] > CLOCK_DENOMINATOR || fcmp(number, lo) < 0 || fcmp(number, hi) > 0 ||
        (highOpen && fcmp(number, hi) === 0)) throw new PlayError(shape);
    return fstr(number);
  }
  function validateValue(spec, value) {
    const where = `${spec.section}.${spec.name}`;
    switch (spec.type) {
      case 'rational': return checkRational(value, where, spec.min, spec.max);
      case 'rational_list': {
        const keywords = spec.keywords || [];
        if (typeof value === 'string') {
          if (keywords.includes(value)) return value;
          throw new PlayError(`${where} must be a list of rationals` + (keywords.length ? ` or one of ${pyRepr(keywords)}` : ''));
        }
        const items = checkList(value, where);
        if (!(items.length >= 1 && items.length <= CLOCK_LIST_MAX)) {
          throw new PlayError(`${where} must list 1 to ${CLOCK_LIST_MAX} values (the list repeats over the loops)`);
        }
        return items.map(v => checkRational(v, `${where} item`, spec.item_min, spec.item_max, Boolean(spec.item_max_open)));
      }
      case 'number': {
        const number = checkNumber(value, where, spec.min, spec.max);
        if (spec.zero_or_min !== undefined && number > 0 && number < spec.zero_or_min) {
          throw new PlayError(`${where} must be 0 or at least ${spec.zero_or_min}`);
        }
        return number;
      }
      case 'integer': return checkInteger(value, where, spec.min, spec.max);
      case 'boolean':
        if (typeof value !== 'boolean') throw new PlayError(`${where} must be true or false`);
        return value;
      case 'enum':
        if (typeof value !== 'string' || !spec.choices.includes(value)) throw new PlayError(`${where} must be one of ${pyRepr(spec.choices)}`);
        return value;
      case 'id_list': {
        const items = checkList(value, where);
        if (items.length > MAX_ID_LIST) throw new PlayError(`${where} may list at most ${MAX_ID_LIST} ids, not ${items.length}`);
        return sortedStrings([...new Set(items.map(v => checkIdent(v, `${where} item`)))]);
      }
      case 'flag_list': {
        const items = checkList(value, where);
        if (!items.every(v => typeof v === 'string' && spec.choices.includes(v))) {
          throw new PlayError(`${where} items must be among ${pyRepr(spec.choices)}`);
        }
        return sortedStrings([...new Set(items)]);
      }
      case 'pin_list': {
        const pins = [];
        for (const item of checkList(value, where)) {
          const pair = checkList(item, `${where} item`);
          if (pair.length !== 2) throw new PlayError(`${where} items must be [loop id, clip id]`);
          pins.push([checkIdent(pair[0], `${where} loop`), checkIdent(pair[1], `${where} clip`)]);
        }
        if (new Set(pins.map(p => p[0])).size !== pins.length) throw new PlayError(`${where}: two pins for one loop`);
        if (new Set(pins.map(p => p[1])).size !== pins.length) throw new PlayError(`${where}: one clip pinned to two loops`);
        return pins.sort((a, b) => cpCompare(a[0], b[0]) || cpCompare(a[1], b[1]));
      }
      default: throw new Error(spec.type);
    }
  }
  function merge(base, raw) {
    const out = clone(base);
    if (!isDict(raw)) throw new PlayError('config must be an object');
    for (const [key, value] of Object.entries(raw)) {
      if (key === 'seed') out.seed = value;
      else if (SECTIONS.includes(key)) {
        if (!isDict(value)) throw new PlayError(`${key} must be an object`);
        const allowed = SECTION_KEYS[key];
        const unknown = sortedStrings(Object.keys(value).filter(name => !allowed.includes(name)));
        if (unknown.length) throw new PlayError(`${key}: unknown keys ${pyRepr(unknown)}; allowed ${pyRepr(allowed)}`);
        for (const [name, item] of Object.entries(value)) {
          if (key === 'relation' && name === 'weights') {
            if (!isDict(item)) throw new PlayError('relation.weights must be an object');
            const bad = sortedStrings(Object.keys(item).filter(component => !ALL_COMPONENTS.includes(component)));
            if (bad.length) throw new PlayError(`relation.weights: unknown components ${pyRepr(bad)}; allowed ${pyRepr(ALL_COMPONENTS)}`);
            Object.assign(out[key][name], clone(item));
          } else out[key][name] = clone(item);
        }
      } else throw new PlayError(`unknown config key ${pyRepr(key)}; allowed ${pyRepr([...SECTIONS, 'seed'])}`);
    }
    return out;
  }
  function checkSeed(seed) {
    if (!((typeof seed === 'string' && codePoints(seed) <= 200) || (isNumber(seed) && Number.isInteger(seed)))) {
      throw new PlayError('seed must be an integer or a string of at most 200 characters');
    }
    if (isNumber(seed) && Math.abs(seed) > MAX_SAFE_SEED) {
      throw new PlayError(`an integer seed must be within +/-${MAX_SAFE_SEED} (2**53 - 1) so it survives JSON ` +
        'unchanged; pass larger values as a string');
    }
    if (typeof seed === 'string' && LONE_SURROGATE.test(seed)) {
      throw new PlayError('seed text cannot be encoded as UTF-8 (it holds a lone surrogate or an invalid byte); use valid text');
    }
    return seed === 0 ? 0 : seed;     // -0 is the integer 0
  }
  const HALTING_BASES = {sequential: ['wrap', ['stop'], 'wrap or bounce'], converge: ['on_meet', ['stop', 'hold'], 'bounce or restart'],
    diverge: ['wrap', ['stop'], 'wrap or bounce']};
  function isMultiple(value, unit) {
    const ratio = value / unit;
    return Math.abs(ratio - pyRound(ratio)) < 1e-9 && pyRound(ratio) >= 1;
  }
  function checkConsistency(cfg) {
    const t = cfg.timing, path = cfg.path, order = cfg.order, clocking = cfg.clocking;
    if (clocking.mode === 'sync' && (clocking.drift === 'seeded' || clocking.drift.some(d => parseRational(d)[0] !== 0n))) {
      throw new PlayError('clocking.mode sync locks every loop to an exact ratio of the master, so clocking.drift must ' +
        'be 0; use clocking.mode free for drifting clocks');
    }
    if (t.hold_max < t.hold_min) throw new PlayError('timing.hold_max must be at least timing.hold_min');
    const shape = path.shape;
    if (['converge', 'diverge', 'pingpong'].includes(shape) && order.axis === 'none') {
      throw new PlayError(`path.shape ${shape} needs an order: set order.axis`);
    }
    if (['converge', 'diverge', 'pingpong'].includes(path.base) && shape === 'round' && order.axis === 'none') {
      throw new PlayError(`path.base ${path.base} needs an order: set order.axis`);
    }
    if (t.swap_interval > 0 && (CURSOR_SHAPES.includes(shape) || shape === 'round')) {
      throw new PlayError('timing.swap_interval would break an ordered path; set it to 0 for this shape');
    }
    if (shape === 'round') {
      if (!t.synchronized) throw new PlayError('path.shape round requires timing.synchronized = true');
      if (t.hold_min !== t.hold_max) throw new PlayError('path.shape round requires timing.hold_min == timing.hold_max (the voice step)');
      if (path.pins.length) throw new PlayError('path.shape round does not allow pins');
      const beat = path.beat_seconds, hold = t.hold_min;
      if (!isMultiple(hold, beat)) throw new PlayError('round: timing.hold_min must be a whole number of path.beat_seconds');
      if (has(HALTING_BASES, path.base)) {
        const [setting, halting, advice] = HALTING_BASES[path.base];
        if (halting.includes(path[setting])) {
          throw new PlayError(`round: path.${setting}=${path[setting]} lets the base voice (${path.base}) halt, and a ` +
            'round whose voice has halted cannot continue (it would depend on the duration); ' +
            `use path.${setting} = ${advice}`);
        }
      }
      if (path.voice === 'clips' && path.delay_beats * beat < hold) {
        throw new PlayError('round with voice=clips needs delay_beats * beat_seconds >= hold, otherwise the same ' +
          'clip would be on two loops at once');
      }
    }
  }
  function validateConfig(raw = null, base = null) {
    const merged = merge(base !== null ? clone(base) : defaultConfig(), raw === null ? {} : raw);
    const out = {};
    for (const section of SECTIONS) {
      out[section] = {};
      for (const p of PARAMETERS) if (p.section === section) out[section][p.name] = validateValue(p, merged[section][p.name]);
    }
    const weights = {};
    for (const name of ALL_COMPONENTS) weights[name] = checkNumber(merged.relation.weights[name], `relation.weights.${name}`, ...WEIGHT_RANGE);
    out.relation.weights = weights;
    out.relation = Object.fromEntries(Object.entries(out.relation).sort((a, b) => cpCompare(a[0], b[0])));
    out.seed = checkSeed(merged.seed);
    checkConsistency(out);
    return out;
  }

  // ---------------------------------------------------------------- play_presets
  const NEUTRAL = {strength: 0.0};
  const PLAIN = {novelty: 0.0, recency: 0.0, cooldown: 0.0};
  const CHRONO = {order: {axis: 'captured_at'}, relation: NEUTRAL, timing: PLAIN};
  const PRESET_TABLE = {
    random: {description: 'Totally random: uniform over free clips, no immediate repeat, cooldown honoured.',
      config: {relation: NEUTRAL, timing: {novelty: 0.0, recency: 0.0}}},
    chronological: {description: 'Oldest to newest by capture time; loops start evenly spaced along the timeline and wrap.',
      config: {...CHRONO, path: {shape: 'sequential'}}},
    reverse_chronological: {description: 'Newest to oldest by capture time.',
      config: {...CHRONO, order: {axis: 'captured_at', direction: 'descending'}, path: {shape: 'sequential'}}},
    oldest_meets_newest: {description: 'Loops alternate between the oldest and newest ends and move toward each other, meet at the ' +
      'middle of the order (for any loop count), then bounce back out.',
    config: {...CHRONO, path: {shape: 'converge', first_end: 'low', on_meet: 'bounce'}}},
    newest_meets_oldest: {description: 'The same, with loop 0 starting at the newest end (an odd loop count gives that end the ' +
      'extra loop).',
    config: {...CHRONO, path: {shape: 'converge', first_end: 'high', on_meet: 'bounce'}}},
    round_clips: {description: 'A round (canon) in time: loop 0 walks the timeline and each later loop plays the same clips ' +
      '3 beats (6 s) after the one before. Nothing in it is random, so every seed shows the same clips.',
    config: {...CHRONO, path: {shape: 'round', base: 'sequential', voice: 'clips', delay_beats: 3, beat_seconds: 2.0},
      timing: {...PLAIN, synchronized: true, hold_min: 4.0, hold_max: 4.0}}},
    round_tags: {description: 'A round of tags: every loop plays the same sequence of shot sizes, each loop on different ' +
      'clips of that size.',
    config: {path: {shape: 'round', base: 'random', voice: 'tags', tag: 'shot', delay_beats: 3, beat_seconds: 2.0},
      relation: {strength: 1.0}, timing: {...PLAIN, synchronized: true, hold_min: 4.0, hold_max: 4.0}}},
    opposites: {description: 'Repel: clips unlike what is already on screen are favoured (negative strength). It tilts the ' +
      'odds toward unlike clips; it does not choose the least related one (see GRAVITY.md).',
    config: {relation: {strength: -2.5}}},
    city_vs_nature: {description: 'Match colour and tone but contrast environment: urban beside nature.',
      config: {relation: {strength: 4.0, temperature: 0.5, weights: {subjects: 0.0, keywords: 0.0, context: 0.0, mood: 0.0,
        color: 0.5, tone: 0.3, motion: 0.0, framing: 0.0, environment: -1.0}}}},
    near_vs_far: {description: 'Contrast shot size: close-ups beside wide shots, everything else neutral.',
      config: {relation: {strength: 4.0, temperature: 0.5, weights: {subjects: 0.0, keywords: 0.0, context: 0.0, mood: 0.0,
        color: 0.0, tone: 0.0, motion: 0.0, framing: 0.0, shot: -1.0}}}},
    drift: {description: 'Mild gravity: related clips are slightly favoured (about 1.3 times uniform at N=5).',
      config: {relation: {strength: 1.0}}},
    sticky: {description: 'Gravity: related clips tend to appear together (about 2.5 times uniform at N=5). The ' +
      'starting values of every setting.', config: {}},
    magnetic: {description: 'Strong gravity: tight clusters of related clips (about 4.8 times uniform at N=5).',
      config: {relation: {strength: 4.0, temperature: 0.5}}},
    calm_to_intense: {description: 'Ordered by measured motion, calm to intense and back (bounce), gravity-flavoured over a ' +
      'window of 5 clips.',
    config: {order: {axis: 'motion'}, relation: {strength: 1.0}, timing: PLAIN,
      path: {shape: 'sequential', wrap: 'bounce', spread: 'together', window: 4}}},
    dark_to_light: {description: 'Ordered by luma, dark to light, loops side by side, gravity-flavoured over 5 clips.',
      config: {order: {axis: 'luma'}, relation: {strength: 1.0}, timing: PLAIN,
        path: {shape: 'sequential', spread: 'together', window: 4}}},
    rainbow: {description: 'Ordered by hue around the colour wheel, loops side by side, wrapping.',
      config: {order: {axis: 'hue'}, relation: NEUTRAL, timing: PLAIN, path: {shape: 'sequential', spread: 'together', window: 2}}},
    polyrhythm: {description: 'Locked clocks (clocking sync): the loops play at 1, 3/2 and 2 times the master in turn and ' +
      'start evenly spaced through a 4 s cycle, so the whole field comes back to its starting phases ' +
      'every 8 s. The clips are chosen as in sticky.',
    config: {clocking: {mode: 'sync', cycle_seconds: '4', ratios: ['1', '3/2', '2'], phases: 'even'}}},
    phasing: {description: 'Drifting clocks (clocking free): every loop plays at the master rate and starts in unison, ' +
      'but each is detuned by a seeded drift of at most 1/100, so the loops slide slowly out of ' +
      'phase with one another. The clips are chosen as in sticky.',
    config: {clocking: {mode: 'free', ratios: ['1'], phases: ['0'], drift: 'seeded', drift_max: '1/100'}}},
  };
  const MODES = Object.freeze(Object.keys(PRESET_TABLE));
  const DEFAULT_PRESET = 'sticky';
  const descriptions = () => Object.fromEntries(MODES.map(name => [name, PRESET_TABLE[name].description]));
  function getPreset(name) {
    if (typeof name !== 'string' || !has(PRESET_TABLE, name)) {
      throw new PlayError(`unknown mode ${pyRepr(name)}; choose from ${pyRepr(sortedStrings(MODES))}`);
    }
    try { return validateConfig(PRESET_TABLE[name].config); }
    catch (error) {
      if (error instanceof PlayError) throw new PlayError(`preset ${pyRepr(name)}: ${error.message}`);
      throw error;
    }
  }

  // ---------------------------------------------------------------- play_pool
  const SHA256 = /^[0-9a-f]{64}$/;
  const MAX_DURATION = 1000000, MAX_FLAG_TEXT = 40;
  const MIN_CLIP = frac(10n ** 6n - 1n, 24n * 10n ** 6n);          // MIN_CLIP_SECONDS * (1 - MIN_CLIP_TOLERANCE)
  function normSha(value) {
    if (typeof value !== 'string') return null;
    const text = pyStrip(value).replace(/[A-F]/g, ch => ch.toLowerCase());
    return SHA256.test(text) ? text : null;
  }
  const DECIMAL_TEXT = /^([-+]?)(?:(\d+)(?:\.(\d*))?|\.(\d+))(?:[eE]([-+]?\d+))?$/;
  const DECIMAL_SPECIAL = /^[-+]?(?:inf(?:inity)?|s?nan\d*)$/i;
  // Whether a duration given as decimal text lies in [0.04, MAX_DURATION] and, exactly, at least MIN_CLIP.
  function decimalDurationOk(text) {
    const match = DECIMAL_TEXT.exec(text);
    if (!match) return false;
    const [, sign, whole = '', fractionA, fractionB, exponent = '0'] = match;
    const fraction = fractionA !== undefined ? fractionA : fractionB || '';
    const digits = (whole + fraction).replace(/^0+/, '');
    if (!digits) return false;                                        // zero
    if (sign === '-') return false;
    const e = Number(exponent);
    if (!Number.isFinite(e)) return false;
    // The decimal exponent of the leading digit: outside [-3, 7] the value is far outside [0.04, 1e6].
    const lead = whole.replace(/^0+/, '').length ? whole.replace(/^0+/, '').length - 1 + e :
      -(fraction.length - fraction.replace(/^0+/, '').length) - 1 + e;
    if (lead < -3 || lead > 7) return false;
    const value = fromDecimalText('', whole, fraction, e);
    return fcmp(value, frac(4n, 100n)) >= 0 && fcmp(value, frac(BigInt(MAX_DURATION))) <= 0 && fcmp(value, MIN_CLIP) >= 0;
  }
  function mediaProblem(record) {
    const sha = get(record, 'sha256');
    if (typeof sha !== 'string' || !SHA256.test(sha)) return 'media_sha256';
    if (!has(record, 'duration')) return 'media_duration';
    const duration = record.duration;
    if (!(isNumber(duration) && ((0.05 <= duration && duration <= MAX_DURATION) ||
        (Number.isInteger(duration) && 1 <= duration && duration <= MAX_DURATION)))) {
      if (isNumber(duration)) {
        if (!Number.isFinite(duration) || !decimalDurationOk(numberText(duration) === 'e' ? duration.toExponential() : String(duration))) {
          return 'media_duration';
        }
      } else if (typeof duration === 'string') {
        const text = pyStrip(duration);
        if (DECIMAL_SPECIAL.test(text)) return 'media_duration';
        if (/[^\x00-\x7f]/.test(text) || text.includes('_')) unported('a duration written with "_" separators or non-ASCII characters');
        if (!decimalDurationOk(text)) return 'media_duration';
      } else return 'media_duration';
    }
    const path = get(record, 'path');
    if (path !== null && typeof path !== 'string') return 'media_path';
    return null;
  }
  const sectionInvalid = (analysis, key) => has(analysis, key) && !isDict(analysis[key]);
  function flagState(section, key) {
    if (!isDict(section) || !has(section, key)) return 'absent';
    const value = section[key];
    if (!(typeof value === 'boolean' || isNumber(value) || typeof value === 'string')) return 'invalid';
    if (typeof value === 'string' && codePoints(value) > MAX_FLAG_TEXT) return 'invalid';
    return truthy(value) ? 'set' : 'clear';
  }
  function exclusionReason(record, exclusion) {
    const policy = exclusion.untagged_policy, strict = exclusion.require_safety_clear;
    if (strict && (truthy(get(record, 'needs_review')) || get(record, 'error') !== null)) return 'safety';
    const analysis = get(record, 'analysis');
    if (analysis === null) return strict || policy === 'exclude' ? 'untagged' : null;
    if (!isDict(analysis) || !Object.keys(analysis).length) {
      if (strict) return 'safety';
      return policy === 'exclude' ? 'untagged' : null;
    }
    const section = key => (isDict(analysis[key]) ? analysis[key] : {});
    if (strict && get(section('safety'), 'verdict') !== 'clear') return 'safety';
    if (sectionInvalid(analysis, 'privacy')) return 'privacy_invalid';
    const privacy = section('privacy');
    const states = exclusion.exclude_privacy_flags.map(flag => flagState(privacy, flag));
    if (states.includes('invalid')) return 'privacy_invalid';
    if (states.includes('set')) return 'privacy';
    if (exclusion.exclude_minors && sectionInvalid(analysis, 'people')) return 'minors_invalid';
    const minors = exclusion.exclude_minors ? flagState(get(analysis, 'people'), 'minors_apparent') : 'clear';
    if (minors === 'invalid') return 'minors_invalid';
    if (minors === 'set') return 'minors';
    if (policy === 'exclude') {
      if (states.includes('absent')) return 'privacy_unknown';
      if (minors === 'absent') return 'minors_unknown';
    }
    let level = get(privacy, 'sharing_sensitivity');
    if (level === null || level === '') return policy === 'exclude' ? 'sharing_unknown' : null;
    level = typeof level === 'string' ? pyStrip(level).replace(/[A-Z]/g, ch => ch.toLowerCase()) : null;
    if (!SHARING_LEVELS.includes(level)) return 'sharing_invalid';
    if (SHARING_LEVELS.indexOf(level) > SHARING_LEVELS.indexOf(exclusion.max_sharing_sensitivity)) return 'sharing_sensitivity';
    return null;
  }
  function eligiblePool(pool, exclusion) {
    if (!Array.isArray(pool)) throw new PlayError('the pool must be a list of records');
    const ids = pool.map(record => {
      if (!isDict(record) || !has(record, 'id')) throw new PlayError('every pool record must be an object with an id');
      return pyStr(record.id);
    });
    if (ids.some(id => !CLIP_ID.test(id))) throw new PlayError('clip ids must match [A-Za-z0-9_-]{1,80}');
    if (new Set(ids).size !== ids.length) throw new PlayError('duplicate clip id in pool');
    const skip = new Set(exclusion.exclude_ids.map(id => id.toLowerCase()));
    const excluded = new Map(), candidates = [], excludedShas = new Set();
    const sortedPool = pool.map((record, i) => [ids[i], record]).sort((a, b) => cpCompare(a[0], b[0]));
    for (const [cid, record] of sortedPool) {
      let reason;
      try {
        reason = skip.has(cid.toLowerCase()) ? 'exclude_ids' : (exclusionReason(record, exclusion) || mediaProblem(record));
      } catch (error) {
        if (error instanceof PlayUnportedError) throw error;
        reason = 'malformed_record';
      }
      if (reason) {
        excluded.set(cid, reason);
        const sha = normSha(get(record, 'sha256'));
        if (sha) excludedShas.add(sha);
      } else candidates.push([cid, record]);
    }
    const keep = [], seen = new Set();
    for (const [cid, record] of candidates) {
      if (excludedShas.has(record.sha256)) excluded.set(cid, 'excluded_media');
      else if (seen.has(record.sha256)) excluded.set(cid, 'duplicate_bytes');
      else { seen.add(record.sha256); keep.push(record); }
    }
    return {eligible: keep, excluded: Object.fromEntries(excluded)};
  }

  // ---------------------------------------------------------------- play_order
  const ORDINALS = {motion_level: MOTION_LEVEL, shot: SHOT, time_of_day: TIME};
  const FEATURES = ['luma', 'luma_spread', 'saturation', 'hue', 'motion'];
  const DAYS_IN_MONTH = [31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31];
  const isLeap = year => year % 4 === 0 && (year % 100 !== 0 || year % 400 === 0);
  // Days from 1970-01-01 to the given proleptic Gregorian date.
  function daysFromCivil(y, m, d) {
    y -= m <= 2 ? 1 : 0;
    const era = Math.floor(y / 400), yoe = y - era * 400;
    const doy = Math.floor((153 * (m + (m > 2 ? -3 : 9)) + 2) / 5) + d - 1;
    const doe = yoe * 365 + Math.floor(yoe / 4) - Math.floor(yoe / 100) + doy;
    return era * 146097 + doe - 719468;
  }
  // The double nearest to num/den (den > 0), rounding half to even, as Python's int / int does.
  function ratioToDouble(num, den) {
    if (num === 0n) return 0;
    const negative = num < 0n, a = negative ? -num : num;
    let k = 53 - (a.toString(2).length - den.toString(2).length);
    for (;;) {
      const top = k >= 0 ? a << BigInt(k) : a, bottom = k >= 0 ? den : den << BigInt(-k);
      let q = top / bottom;
      const r = top % bottom;
      if (q < (1n << 52n)) { k += 1; continue; }
      if (q >= (1n << 53n)) { k -= 1; continue; }
      if (2n * r > bottom || (2n * r === bottom && (q & 1n))) q += 1n;
      return (negative ? -1 : 1) * Number(q) * 2 ** -k;
    }
  }
  const ISO_TEXT = /^(\d{4})-(\d{2})-(\d{2})(?:[T ](\d{2}):(\d{2})(?::(\d{2})(?:[.,](\d{1,6}))?)?(?:([+-])(\d{2}):(\d{2}))?)?$/;
  // play_order.parse_captured_at: whole epoch seconds (UTC; no offset reads as UTC) or null.
  function parseCapturedAt(value) {
    if (typeof value !== 'string' || !pyStrip(value) || codePoints(value) > 64) return null;
    let text = pyStrip(value);
    if (text.endsWith('Z')) text = text.split('Z').join('+00:00');
    const match = ISO_TEXT.exec(text);
    if (!match) unported('a capture time outside YYYY-MM-DD[THH:MM[:SS[.ffffff]][±HH:MM]] (Python\'s fromisoformat ' +
      'reads more forms, and they differ between versions)');
    const [, Y, M, D, h = '0', mi = '0', s = '0', f = '', sign, oh = '0', om = '0'] = match;
    const year = Number(Y), month = Number(M), day = Number(D), hour = Number(h), minute = Number(mi), second = Number(s);
    if (hour === 24) unported('a capture time at hour 24');
    if (year < 1 || month < 1 || month > 12 || day < 1) return null;
    if (day > (month === 2 && isLeap(year) ? 29 : DAYS_IN_MONTH[month - 1])) return null;
    if (hour > 23 || minute > 59 || second > 59) return null;
    const micro = f ? Number(f.padEnd(6, '0')) : 0;
    let offset = 0;
    if (sign) {
      const minutes = Number(oh) * 60 + Number(om);
      if (Number(om) > 59 || minutes >= 24 * 60) return null;
      offset = (sign === '-' ? -1 : 1) * minutes * 60;
    }
    const seconds = BigInt(daysFromCivil(year, month, day)) * 86400n + BigInt(hour * 3600 + minute * 60 + second - offset);
    return Math.trunc(ratioToDouble(seconds * 1000000n + BigInt(micro), 1000000n));
  }
  const numberValue = value => (isNumber(value) && Number.isFinite(value) ? fromDouble(value) : null);
  function axisValue(record, axis) {
    if (axis === 'captured_at') {
      const seconds = parseCapturedAt(get(record, 'captured_at'));
      return seconds === null ? null : frac(BigInt(seconds));
    }
    if (has(ORDINALS, axis)) {
      const analysis = get(record, 'analysis');
      const tag = isDict(analysis) ? get(analysis, axis) : null;
      const rank = typeof tag === 'string' ? table(ORDINALS[axis], tag) : null;
      return rank === null ? null : frac(BigInt(rank));
    }
    if (axis === 'duration') {
      const features = get(record, 'features');
      let value = isDict(features) ? numberValue(get(features, 'duration')) : null;
      if (value === null) {
        const raw = get(record, 'duration');
        value = typeof raw === 'string' ? parseFraction(raw) : numberValue(raw);
      }
      return value;
    }
    if (FEATURES.includes(axis)) {
      const features = get(record, 'features');
      return isDict(features) ? numberValue(get(features, axis)) : null;
    }
    throw new PlayError(`unknown order axis ${pyRepr(axis)}`);
  }
  function buildOrder(records, order, seed) {
    const ids = sortedStrings(records.map(r => pyStr(r.id)));
    const axis = order.axis;
    if (axis === 'none') return {seq: shuffled(ids, seed, 'order-none'), dropped: 0};
    const knownValues = [], missing = [];
    for (const record of records) {
      const value = axisValue(record, axis);
      (value !== null ? knownValues : missing).push([value, pyStr(record.id)]);
    }
    const sign = order.direction === 'ascending' ? 1 : -1;
    const ordered = knownValues.map(([value, id]) => [sign > 0 ? value : fneg(value), id])
      .sort((a, b) => fcmp(a[0], b[0]) || cpCompare(a[1], b[1])).map(pair => pair[1]);
    const missingIds = sortedStrings(missing.map(pair => pair[1]));
    if (order.missing === 'end') ordered.push(...missingIds);
    else if (order.missing === 'random') {
      for (const cid of missingIds) ordered.splice(drawMod(draw64(seed, 'missing', cid), ordered.length + 1), 0, cid);
    }
    return {seq: ordered, dropped: order.missing === 'exclude' ? missingIds.length : 0};
  }

  // ---------------------------------------------------------------- play_paths
  function advance(w, steps) {
    for (let i = 0; i < steps; i++) {
      if (w.halted) return w;
      const q = w.pos + w.dir;
      if (w.lo <= q && q <= w.hi) w = {...w, pos: q};
      else if (w.lo === w.hi) return {...w, halted: true, frozen: w.edge === 'freeze'};
      else if (w.edge === 'wrap') w = {...w, pos: w.dir > 0 ? w.lo : w.hi};
      else if (w.edge === 'bounce') w = {...w, dir: -w.dir, pos: w.pos - w.dir};
      else if (w.edge === 'restart') w = {...w, pos: w.start, dir: w.start_dir};
      else return {...w, halted: true, frozen: w.edge === 'freeze'};
    }
    return w;
  }
  const walker = (pos, dir, lo, hi, edge) => ({pos, dir, lo, hi, start: pos, start_dir: dir, edge, halted: false, frozen: false});
  function ends(path, loops) {
    const first = path.first_end, other = first === 'low' ? 'high' : 'low';
    if (path.groups === 'alternate') return Array.from({length: loops}, (_, i) => (i % 2 === 0 ? first : other));
    const head = floorDiv(loops + 1, 2);
    return Array.from({length: loops}, (_, i) => (i < head ? first : other));
  }
  function makeWalkers(shape, path, size, loops) {
    if (size < loops) throw new PlayError('the order holds fewer clips than loops');
    const stepDir = path.direction === 'forward' ? 1 : -1;
    if (shape === 'sequential' || shape === 'pingpong') {
      let edge = shape === 'pingpong' ? 'bounce' : path.wrap;
      if (edge === 'stop') edge = 'halt';
      return Array.from({length: loops}, (_, i) => {
        const base = path.spread === 'even' ? floorDiv(i * size, loops) : i;
        const pos = stepDir > 0 ? base : size - 1 - base;
        return walker(pos, stepDir, 0, size - 1, edge);
      });
    }
    const sides = ends(path, loops), lowCount = sides.filter(end => end === 'low').length;
    let mid = shape === 'converge' ? -floorDiv(-size, 2) : -floorDiv(-size * lowCount, loops);
    mid = Math.min(Math.max(mid, lowCount), size - (loops - lowCount));
    const seen = {low: 0, high: 0};
    return sides.map(end => {
      const j = seen[end];
      seen[end] += 1;
      let edge, pos, d;
      if (shape === 'converge') {
        edge = {bounce: 'bounce', restart: 'restart', hold: 'halt', stop: 'freeze'}[path.on_meet];
        [pos, d] = end === 'low' ? [j, 1] : [size - 1 - j, -1];
      } else {
        edge = {wrap: 'restart', bounce: 'bounce', stop: 'halt'}[path.wrap];
        [pos, d] = end === 'low' ? [mid - 1 - j, -1] : [mid + j, 1];
      }
      const [lo, hi] = end === 'low' ? [0, mid - 1] : [mid, size - 1];
      return walker(pos, d, lo, hi, edge);
    });
  }
  function voiceWalkers(shape, path, size) {
    if (shape === 'converge' || shape === 'diverge') return makeWalkers(shape, {...path, groups: 'alternate'}, size, 2);
    return makeWalkers(shape, {...path, spread: 'together'}, size, 1);
  }
  const recentSet = (out, recent) => new Set(recent ? out.slice(-recent) : []);
  function generateVoice(shape, order, path, seed, length, recent, pick) {
    const size = order.length, window = path.window, out = [];
    if (shape === 'random') {
      for (let i = 0; i < length; i++) {
        const avoid = recentSet(out, recent);
        let cand = null;
        for (let attempt = 0; attempt < 64; attempt++) {
          const c = order[drawMod(draw64(seed, 'voice', i, attempt), size)];
          if (!avoid.has(c)) { cand = c; break; }
        }
        if (cand === null) {
          const free = order.filter(c => !avoid.has(c));
          if (!free.length) throw new PlayError('the voice needs more distinct clips than the order holds');
          cand = free[drawMod(draw64(seed, 'voice', i, 'scan'), free.length)];
        }
        out.push(cand);
      }
      return out;
    }
    if (shape === 'follow') {
      for (let i = 0; i < length; i++) {
        const avoid = recentSet(out, recent);
        const cands = order.filter(c => !avoid.has(c));
        if (!cands.length) throw new PlayError('the voice needs more distinct clips than the order holds');
        out.push(pick(cands, out.length ? out[out.length - 1] : null, i));
      }
      return out;
    }
    if (shape === 'playlist') {
      let deck = [], deals = 0;
      while (out.length < length) {
        if (!deck.length) {
          const avoid = recent ? recentSet(out, recent) : new Set(out.slice(-1));
          const shuf = shuffled(order, seed, 'voice-deck', deals);
          deck = [...shuf.filter(c => !avoid.has(c)), ...shuf.filter(c => avoid.has(c))];
          deals += 1;
        }
        out.push(deck.shift());
      }
      return out;
    }
    const walkers = voiceWalkers(shape, path, size), started = new Set();
    for (let i = 0; i < length; i++) {
      const idx = i % walkers.length, w = walkers[idx];
      const avoid = recentSet(out, recent);
      const found = [];
      if (!started.has(idx) && !avoid.has(order[w.pos])) found.push([order[w.pos], w]);
      started.add(idx);
      let probe = w, guard = 0;
      while (found.length < window + 1 && guard < 2 * size + 2) {
        probe = advance(probe, path.step);
        guard += 1;
        if (probe.halted) break;
        if (!avoid.has(order[probe.pos])) found.push([order[probe.pos], probe]);
      }
      if (!found.length) {
        out.push(out.length ? out[out.length - 1] : order[w.pos]);
        walkers[idx] = probe;
        continue;
      }
      const clip = found.length === 1 ? found[0][0] : pick(found.map(pair => pair[0]), out.length ? out[out.length - 1] : null, i);
      walkers[idx] = found.find(pair => pair[0] === clip)[1];
      out.push(clip);
    }
    return out;
  }

  // ---------------------------------------------------------------- play_engine
  function adjacencyMilli(layouts, loopIds, gap = frac(6n, 100n)) {
    const out = new Map();
    for (const a of loopIds) for (const b of loopIds) if (a !== b) out.set(`${a}|${b}`, 0);
    const ZERO = frac(0n);
    const within = value => fcmp(value, ZERO) >= 0 && fcmp(value, gap) <= 0;
    for (const orientation of ['portrait', 'landscape']) {
      const rects = new Map(layouts[orientation].cells.map(cell => [cell.loop, cell.rect.map(v => parseFraction(String(v)))]));
      for (const a of loopIds) {
        const [ax, ay, aw, ah] = rects.get(a);
        for (const b of loopIds) {
          if (a === b) continue;
          const [bx, by, bw, bh] = rects.get(b);
          const minF = (x, y) => (fcmp(x, y) <= 0 ? x : y), maxF = (x, y) => (fcmp(x, y) >= 0 ? x : y);
          const overlapY = fsub(minF(fadd(ay, ah), fadd(by, bh)), maxF(ay, by));
          const overlapX = fsub(minF(fadd(ax, aw), fadd(bx, bw)), maxF(ax, bx));
          const horiz = fcmp(overlapY, ZERO) > 0 && (within(fsub(bx, fadd(ax, aw))) || within(fsub(ax, fadd(bx, bw))));
          const vert = fcmp(overlapX, ZERO) > 0 && (within(fsub(by, fadd(ay, ah))) || within(fsub(ay, fadd(by, bh))));
          if (horiz || vert) out.set(`${a}|${b}`, out.get(`${a}|${b}`) + 500);
        }
      }
    }
    return out;
  }
  const milli = value => { const magnitude = quantizeHalfUp(Math.abs(value) * 1000); return value < 0 ? -magnitude : magnitude; };
  const RELATION_KEYS = ['strength', 'temperature', 'independence', 'adjacency', 'recency', 'novelty', 'anchor_pull'];

  class Engine {
    constructor(model, eligible, order, loopIds, adjacency, cfg, frames, fps, seed) {
      Object.assign(this, {model, eligible, seq: order, loopIds, cfg, frames, fps, seed, adjacency});
      const rel = cfg.relation, timing = cfg.timing, path = cfg.path;
      this.q = Object.fromEntries(RELATION_KEYS.map(k => [k, milli(has(rel, k) ? rel[k] : timing[k])]));
      this.shape = path.shape;
      this.maxCands = cfg.limits.max_candidates;
      this.pins = new Map(path.pins.map(([loop, clip]) => [loop, clip]));
      if ([...this.pins.keys()].some(loop => !loopIds.includes(loop))) throw new PlayError('pin references an absent loop');
      const eligibleSet = new Set(eligible);
      if ([...this.pins.values()].some(clip => !eligibleSet.has(clip))) throw new PlayError('pinned clips must be eligible');
      this.anchors = rel.anchors.filter(a => model.profiles.has(a));
      this.sec = s => Math.max(0, quantizeHalfUp(s * fps));
      this.holdLo = Math.max(1, this.sec(timing.hold_min));
      this.holdHi = Math.max(1, this.sec(timing.hold_max));
      this.stagger = this.sec(timing.stagger);
      this.cooldown = this.sec(timing.cooldown);
      this.windowFrames = Math.max(1, this.sec(timing.recency_window));
      this.swapEvery = this.sec(timing.swap_interval);
      if (timing.swap_interval > 0 && this.swapEvery === 0) throw new PlayError('timing.swap_interval is shorter than one frame at this fps');
      // kappa[loop] lists [other loop, weight]: the neighbour weights field_milli reads, in the loops' order.
      this.kappa = new Map(loopIds.map(a => [a, new Map(loopIds.filter(b => b !== a).map(b =>
        [b, 1000 + floorDiv(3 * this.q.adjacency * adjacency.get(`${a}|${b}`), 1000)]))]));
      this.relationActive = this.q.strength !== 0 || (this.q.anchor_pull !== 0 && this.anchors.length > 0) ||
        this.q.novelty !== 0 || this.q.recency !== 0;
      this.current = new Map();
      this.shows = new Map(eligible.map(c => [c, 0]));
      this.lastLeft = new Map();
      this.totalShows = 0;
      this.schedule = {frames, fps, loop_ids: loopIds.slice(), initial: {}, changes: []};
      this.walkers = new Map();
      this.halted = new Set();
      this.frozen = false;
      this.deck = [];
      this.decksDealt = 0;
      this.window = path.window;
      this.step = path.step;
    }

    // The other loops' clips and their neighbour weights, read once per choice: nothing moves while one is scored.
    field(loop) {
      const others = [], weights = this.kappa.get(loop);
      for (const [j, clip] of this.current) if (j !== loop) others.push([clip, weights.get(j)]);
      return others;
    }
    fieldMilli(cand, others) {
      let num = 0, den = 0;
      for (const [clip, weight] of others) {
        num += weight * this.model.affinity(cand, clip);
        den += weight;
      }
      return den ? roundHalfUpDiv(num, den) : 0;
    }
    scoreN16(loop, cand, frame, others = this.field(loop)) {
      const q = this.q, aff = this.model.affinity;
      let logit = 0;
      if (q.strength !== 0) {
        let grav;
        if (this.shape === 'follow') grav = this.current.has(loop) ? aff(cand, this.current.get(loop)) : 0;
        else {
          const fld = this.fieldMilli(cand, others);
          const thread = this.current.has(loop) ? aff(cand, this.current.get(loop)) : fld;
          grav = roundHalfUpDiv((1000 - q.independence) * fld + q.independence * thread, 1000);
        }
        logit += q.strength * grav;
      }
      if (q.anchor_pull !== 0 && this.anchors.length) {
        const values = this.anchors.filter(a => a !== cand).map(a => aff(cand, a));
        logit += q.anchor_pull * (values.length ? Math.max(...values) : 0);
      }
      if (q.novelty !== 0 && this.totalShows) {
        const cov = Math.min(1000, roundHalfUpDiv(500 * this.shows.get(cand) * this.eligible.length, Math.max(1, this.totalShows)));
        logit -= q.novelty * cov;
      }
      if (q.recency !== 0 && this.lastLeft.has(cand) && frame - this.lastLeft.get(cand) < this.windowFrames) {
        const rec = roundHalfUpDiv(1000 * (this.windowFrames - (frame - this.lastLeft.get(cand))), this.windowFrames);
        logit -= q.recency * rec;
      }
      return roundHalfUpDiv(16 * BITS_PER_UNIT * logit, 1000 * q.temperature);
    }
    pickAmong(loop, frame, step, cands) {
      if (cands.length > this.maxCands) {
        cands = sampleIndices(draw64(this.seed, 'cand', loop, step), cands.length, this.maxCands).map(i => cands[i]);
      }
      if (cands.length === 1) return cands[0];
      const others = this.relationActive ? this.field(loop) : null;
      const n16 = this.relationActive ? cands.map(c => this.scoreN16(loop, c, frame, others)) : cands.map(() => 0);
      return weightedPick(cands, n16, draw64(this.seed, 'pick', loop, step));
    }
    threadPick(cands, previous, i) {
      if (cands.length > this.maxCands) {
        cands = sampleIndices(draw64(this.seed, 'vcand', i), cands.length, this.maxCands).map(j => cands[j]);
      }
      const n16 = this.q.strength === 0 || previous === null ? cands.map(() => 0) :
        cands.map(c => roundHalfUpDiv(16 * BITS_PER_UNIT * this.q.strength * this.model.affinity(c, previous), 1000 * this.q.temperature));
      return weightedPick(cands, n16, draw64(this.seed, 'vpick', i));
    }
    show(loop, clip, frame) {
      if (this.current.has(loop)) this.lastLeft.set(this.current.get(loop), frame);
      this.current.set(loop, clip);
      this.shows.set(clip, this.shows.get(clip) + 1);
      this.totalShows += 1;
    }
    cooled(clip, frame) { return !this.lastLeft.has(clip) || frame - this.lastLeft.get(clip) >= this.cooldown; }
    available(items, frame) {
      const busy = new Set(this.current.values());
      const cool = items.filter(c => !busy.has(c) && (this.cooldown <= 0 || this.cooled(c, frame)));
      return cool.length ? cool : items.filter(c => !busy.has(c));
    }
    free(frame) { return this.available(this.eligible, frame); }
    choose(loop, frame, step) {
      if (this.shape === 'random' || this.shape === 'follow') {
        const cands = this.free(frame);
        return cands.length ? this.pickAmong(loop, frame, step, cands) : null;
      }
      if (this.shape === 'playlist') return this.deal(loop, frame, step);
      return this.walk(loop, frame, step);
    }
    deal(loop, frame, step) {
      const busy = new Set(this.current.values());
      if (!this.deck.length) {
        const shuf = shuffled(this.eligible, this.seed, 'deck', this.decksDealt);
        this.decksDealt += 1;
        this.deck = [...shuf.filter(c => !busy.has(c)), ...shuf.filter(c => busy.has(c))];
      }
      const free = [];
      for (const c of this.deck) {
        if (free.length >= this.window + 1) break;
        if (!busy.has(c)) free.push(c);
      }
      if (!free.length) return null;
      const clip = free.length === 1 ? free[0] : this.pickAmong(loop, frame, step, free);
      this.deck.splice(this.deck.indexOf(clip), 1);
      return clip;
    }
    walk(loop, frame, step, initial = false) {
      const w0 = this.walkers.get(loop), busy = new Set(this.current.values()), size = this.seq.length;
      let found = [], last = w0;
      for (const relaxed of [false, true]) {
        found = [];
        let probe = w0, guard = 0;
        while (found.length < (initial ? 1 : this.window + 1) && guard < 2 * size + 2) {
          probe = advance(probe, initial && guard === 0 ? 0 : this.step);
          guard += 1;
          if (probe.halted) break;
          const clip = this.seq[probe.pos];
          if (!busy.has(clip) && (relaxed || this.cooled(clip, frame))) found.push([clip, probe]);
        }
        last = probe;
        if (found.length) break;
      }
      if (!found.length) {
        if (last.halted) {
          this.halted.add(loop);
          this.frozen = this.frozen || last.frozen;
        }
        return null;
      }
      const chosen = found.length === 1 ? found[0][0] : this.pickAmong(loop, frame, step, found.map(pair => pair[0]));
      this.walkers.set(loop, found.find(pair => pair[0] === chosen)[1]);
      return chosen;
    }
    placeInitial() {
      for (const [loop, clip] of [...this.pins].sort((a, b) => cpCompare(a[0], b[0]))) this.show(loop, clip, 0);
      const movable = this.loopIds.filter(l => !this.pins.has(l));
      if (CURSOR_SHAPES.includes(this.shape)) {
        const walkers = makeWalkers(this.shape, this.cfg.path, this.seq.length, this.loopIds.length);
        this.walkers = new Map(this.loopIds.map((l, i) => [l, walkers[i]]));
        for (const loop of movable) {
          const clip = this.walk(loop, 0, ['init'], true);
          if (clip === null) throw new PlayError("the order leaves no free clip for a loop's starting position");
          this.show(loop, clip, 0);
        }
      } else {
        const keyed = movable.map(l => [draw64(this.seed, 'order', l), l]).sort((a, b) => bigCompare(a[0], b[0]));
        for (const [, loop] of keyed) this.show(loop, this.choose(loop, 0, ['init']), 0);
      }
      this.schedule.initial = Object.fromEntries(this.current);
    }
    run() {
      this.placeInitial();
      const sched = this.schedule, frames = this.frames, seed = this.seed;
      const sync = this.cfg.timing.synchronized, span = this.holdHi - this.holdLo + 1;
      const taken = [];
      const gap = Math.max(1, this.stagger);
      const reserve = frame => {
        if (sync) return frame;
        let moved = true;
        while (moved) {
          moved = false;
          for (const t of taken) {
            if (Math.abs(frame - t) < gap) { frame = t + gap; moved = true; }
          }
        }
        taken.push(frame);
        return frame;
      };
      const dwell = (loop, n) => (sync ? this.holdLo + drawMod(draw64(seed, 'shold', n), span) :
        this.holdLo + drawMod(draw64(seed, 'hold', loop, n), span));
      const movable = this.loopIds.filter(l => !this.pins.has(l));
      const upcoming = new Map();
      for (const loop of movable) {
        upcoming.set(loop, sync ? dwell(loop, 0) : reserve(1 + drawMod(draw64(seed, 'phase', loop), this.holdHi)));
      }
      let swapStep = 0;
      const every = this.swapEvery;
      let nextSwap = every ? reserve(every + drawMod(draw64(seed, 'swap-phase'), Math.max(1, every))) : null;
      const counters = new Map(this.loopIds.map(l => [l, 0]));
      for (;;) {
        let loop = null;
        if (upcoming.size && !this.frozen) {
          for (const [l, f] of upcoming) {
            if (loop === null || f < upcoming.get(loop) || (f === upcoming.get(loop) && cpCompare(l, loop) < 0)) loop = l;
          }
        }
        const frame = loop !== null ? upcoming.get(loop) : null;
        if (nextSwap !== null && (frame === null || nextSwap < frame) && nextSwap < frames) {
          this.swap(nextSwap, swapStep, movable);
          swapStep += 1;
          nextSwap = reserve(nextSwap + every);
          continue;
        }
        if (frame === null || frame >= frames) break;
        counters.set(loop, counters.get(loop) + 1);
        const clip = this.choose(loop, frame, [counters.get(loop)]);
        if (clip !== null) {
          this.show(loop, clip, frame);
          sched.changes.push({frame, op: 'show', loop, clip});
        }
        if (this.halted.has(loop)) { upcoming.delete(loop); continue; }
        upcoming.set(loop, reserve(frame + dwell(loop, counters.get(loop))));
      }
      return sched;
    }
    swap(frame, step, movable) {
      const aff = this.model.affinity, q = this.q, adj = this.adjacency, cur = this.current;
      const options = [null], gains = [0];
      movable.forEach((a, i) => {
        for (const b of movable.slice(i + 1)) {
          let delta = 0;
          for (const j of this.loopIds) {
            if (j === a || j === b) continue;
            delta += adj.get(`${a}|${j}`) * (aff(cur.get(b), cur.get(j)) - aff(cur.get(a), cur.get(j)));
            delta += adj.get(`${b}|${j}`) * (aff(cur.get(a), cur.get(j)) - aff(cur.get(b), cur.get(j)));
          }
          options.push([a, b]);
          gains.push(roundHalfUpDiv(16 * BITS_PER_UNIT * q.strength * delta, 1000 * 1000 * q.temperature));
        }
      });
      const labels = ['none', ...options.slice(1).map(([a, b]) => `${a}|${b}`)];
      const pick = weightedPick(labels, gains, draw64(this.seed, 'swap', step));
      if (pick !== 'none') {
        const [a, b] = pick.split('|');
        const clipA = cur.get(a);
        cur.set(a, cur.get(b));
        cur.set(b, clipA);
        this.schedule.changes.push({frame, op: 'swap', a, b});
      }
    }
    runRound() {
      const path = this.cfg.path, loops = this.loopIds, n = loops.length, frames = this.frames;
      const hold = this.holdLo, beat = Math.max(1, this.sec(path.beat_seconds));
      if (hold % beat) throw new PlayError('round: the hold is not a whole number of beats at this fps; adjust beat_seconds or fps');
      const delay = path.delay_beats * beat;
      if (path.voice === 'clips' && delay < hold) {
        throw new PlayError('round with voice=clips needs delay_beats * beat_seconds >= hold, otherwise the same ' +
          'clip would be on two loops at once');
      }
      const pre = -floorDiv(-(n - 1) * delay, hold);
      const steps = pre + floorDiv(frames, hold) + 2;
      const tag = path.tag, pick = (cands, previous, i) => this.threadPick(cands, previous, i);
      let values;
      const byValue = new Map();
      if (path.voice === 'clips') {
        if (this.seq.length < pre + 2) throw new PlayError('the order holds too few clips for this canon without repeating a clip on two loops');
        values = generateVoice(path.base, this.seq, path, this.seed, steps, pre + 1, pick);
      } else {
        for (const clip of this.seq) {
          const value = this.model.profiles.get(clip)[tag];
          if (value !== null) {
            if (!byValue.has(value)) byValue.set(value, []);
            byValue.get(value).push(clip);
          }
        }
        const usable = new Set([...byValue].filter(([, clips]) => clips.length >= n + 1).map(([value]) => value));
        const vseq = this.seq.filter(c => usable.has(this.model.profiles.get(c)[tag]));
        if (vseq.length < 2) throw new PlayError(`round with voice=tags needs a ${tag} value shared by at least ${n + 1} clips`);
        const voice = generateVoice(path.base, vseq, path, this.seed, steps, 0, pick);
        values = voice.map(c => this.model.profiles.get(c)[tag]);
      }
      const clipFor = (k, t) => {
        const i = floorDiv(t - k * delay, hold) + pre;
        if (path.voice === 'clips') return values[i];
        return this.pickAmong(loops[k], t, ['round', t], this.available(byValue.get(values[i]), t));
      };
      loops.forEach((loop, k) => this.show(loop, clipFor(k, 0), 0));
      this.schedule.initial = Object.fromEntries(this.current);
      const events = [];
      for (let k = 0; k < n; k++) {
        const first = (k * delay) % hold || hold;
        for (let t = first; t < frames; t += hold) events.push([t, k]);
      }
      events.sort((a, b) => a[0] - b[0] || a[1] - b[1]);
      for (const [t, k] of events) {
        const clip = clipFor(k, t);
        this.show(loops[k], clip, t);
        this.schedule.changes.push({frame: t, op: 'show', loop: loops[k], clip});
      }
      if (path.voice === 'clips') {
        for (const [, snap] of timeline(this.schedule)) {
          if (new Set(Object.values(snap)).size !== n) {
            throw new PlayError('the voice repeats a clip while another loop still shows it; use a longer ' +
              'order, a larger delay or another base shape');
          }
        }
      }
      return this.schedule;
    }
  }

  // Schedule.timeline: [frame, {loop: clip}] snapshots at every change, starting at 0.
  function timeline(schedule) {
    const cur = {...schedule.initial}, out = [[0, {...cur}]];
    for (const ch of schedule.changes) {
      if (ch.op === 'show') cur[ch.loop] = ch.clip;
      else [cur[ch.a], cur[ch.b]] = [cur[ch.b], cur[ch.a]];
      if (out[out.length - 1][0] === ch.frame) out[out.length - 1] = [ch.frame, {...cur}];
      else out.push([ch.frame, {...cur}]);
    }
    return out;
  }

  function estimateEvents(n, frames, holdMean, pool) {
    const perLoop = Math.max(1, Math.trunc(frames / Math.max(1.0, holdMean)) + 1);
    const bank = Math.max(1, Math.min(pool, perLoop + 1));
    return n * perLoop * bank;
  }
  function budget(cfg, n, frames, fps, pool) {
    const timing = cfg.timing, limits = cfg.limits;
    let meanHold;
    if (cfg.path.shape === 'round') meanHold = Math.max(1, quantizeHalfUp(timing.hold_min * fps));
    else meanHold = (Math.max(1, quantizeHalfUp(timing.hold_min * fps)) + Math.max(1, quantizeHalfUp(timing.hold_max * fps))) / 2;
    const estimate = cfg.encoding.events === 'cue' ? n * (Math.trunc(frames / meanHold) + 1) : estimateEvents(n, frames, meanHold, pool);
    if (estimate > limits.max_events) {
      throw new PlayError(`estimated ${estimate} events exceeds limits.max_events=${limits.max_events}; ` +
        'shorten the duration, lengthen the holds or lower the loop count');
    }
    const changes = n * (Math.trunc(frames / meanHold) + 1);
    const ops = changes * Math.min(pool, limits.max_candidates) * n;
    if (ops > limits.max_score_ops) throw new PlayError(`estimated scheduling work ${ops} exceeds limits.max_score_ops=${limits.max_score_ops}`);
  }
  function tooFewRefusal(n, count, excluded) {
    let message = `need ${n} eligible distinct clips, have ${count}; no filler is created`;
    const values = Object.values(excluded);
    if (values.length) {
      const reasons = new Map();
      for (const reason of values) reasons.set(reason, (reasons.get(reason) || 0) + 1);
      const listed = [...reasons].sort((a, b) => cpCompare(a[0], b[0])).map(([reason, total]) => `${reason} ${total}`).join(', ');
      message += ` (${values.length} excluded: ${listed})`;
      if (reasons.has('untagged')) message += '; a clip with no safety verdict is never shown: tag it first (tools.media.tag_clips)';
    }
    return message;
  }

  // ---------------------------------------------------------------- play_clock.resolve_clocks
  const MAX_RATE = frac(8n), RATE_GRID = 1000000n, PHASE_STEPS = 1000n, DRIFT_STEPS = 1000n;
  function grid(value, steps) {
    if (value[1] <= steps) return value;
    // Fraction((value * steps * 2 + 1) // 2, steps): floor((num * steps * 2 + den) / (2 * den)).
    return frac(ffloor(frac(value[0] * steps * 2n + value[1], 2n * value[1])), steps);
  }
  function resolveClocks(clocking, loopIds, seed) {
    const master = parseRational(clocking.master_rate), length = fmul(parseRational(clocking.cycle_seconds), master);
    const n = loopIds.length, perLoop = (values, k) => parseRational(values[k % values.length]);
    return loopIds.map((loop, k) => {
      const ratio = perLoop(clocking.ratios, k), phases = clocking.phases;
      let phase;
      if (phases === 'seeded') phase = frac(draw64(seed, 'clock-phase', loop) % PHASE_STEPS, PHASE_STEPS);
      else if (phases === 'even') phase = frac(BigInt(k), BigInt(n));
      else phase = perLoop(phases, k);
      let drift = frac(0n);
      if (clocking.mode === 'free') {
        if (clocking.drift === 'seeded') {
          const step = draw64(seed, 'clock-drift', loop) % (2n * DRIFT_STEPS + 1n) - DRIFT_STEPS;
          drift = fmul(parseRational(clocking.drift_max), frac(step, DRIFT_STEPS));
        } else drift = perLoop(clocking.drift, k);
      }
      const rate = grid(fmul(fmul(master, ratio), fadd(frac(1n), drift)), RATE_GRID);
      if (!(fcmp(rate, frac(0n)) > 0 && fcmp(rate, MAX_RATE) <= 0)) {
        throw new PlayError(`clocking: ${loop} would play at rate ${fstr(rate)} (master_rate ${fstr(master)} * ratio ${fstr(ratio)}` +
          (drift[0] !== 0n ? ` * (1 + drift ${fstr(drift)})` : '') + '), outside the renderer\'s range: above ' +
          `0 and at most ${fstr(MAX_RATE)}; lower clocking.master_rate or that loop's ratio`);
      }
      return {loop, ratio: fstr(ratio), phase: fstr(phase), drift: fstr(drift), rate: fstr(rate), offset: fstr(fmul(phase, length))};
    });
  }

  // ---------------------------------------------------------------- the entry point
  const FAMILIES = ['authored', 'strips'];
  /* The loop ids of a layout pair, in panel order: the portrait cells' loops, which the landscape cells must
   * name too (orientation is presentation-only). */
  function layoutLoops(layouts, n) {
    if (!isDict(layouts) || !isDict(layouts.portrait) || !isDict(layouts.landscape) ||
        !Array.isArray(layouts.portrait.cells) || !Array.isArray(layouts.landscape.cells)) {
      throw new PlayError('layouts must hold portrait and landscape cells');
    }
    const ids = layouts.portrait.cells.map(cell => cell.loop);
    const other = layouts.landscape.cells.map(cell => cell.loop);
    if (new Set(ids).size !== ids.length || other.length !== ids.length || other.some(id => !ids.includes(id))) {
      throw new PlayError('the portrait and landscape layouts must place the same loops once each');
    }
    if (ids.length !== n) throw new PlayError('base_state loop count differs from n');
    return ids;
  }

  /* (pool, n, mode or configuration, options) -> {schedule, order, loop_ids, clocks, config, eligible, excluded_counts,
   * order_dropped}.
   *
   * `mode` is a preset name (MODES) or a play configuration (partial, completed and validated as Python does).
   * options: seed (overrides config.seed), durationSeconds (60), fps (24), family ('authored', the Python default,
   * or 'strips', Python's layout_preset='strips') and layouts, that family's {portrait, landscape} pair for `n`
   * loops (from layouts.json, which layout_bundle writes from the very layouts Python builds). The schedule is
   * Python's Schedule: {frames, fps, loop_ids, initial: {loop: clip}, changes: [{frame, op, ...}]}. clocks is
   * null with clocking off, else resolve_clocks per loop as rational strings. */
  function schedulePlay(pool, n, mode = null, options = {}) {
    const {seed = null, durationSeconds = 60, fps = 24, family = 'authored', layouts = null} = options;
    const cfg = typeof mode === 'string' ? getPreset(mode) : validateConfig(mode === null ? {} : mode);
    if (seed !== null) {
      if (!(typeof seed === 'string' || (isNumber(seed) && Number.isInteger(seed)))) throw new PlayError('seed must be an integer or a string');
      cfg.seed = checkSeed(seed);
    }
    const playSeed = cfg.seed;
    if (!FAMILIES.includes(family)) unported(`the layout family ${pyRepr(family)} (only ${pyRepr(FAMILIES)})`);
    const authored = family === 'authored';
    if (!Number.isInteger(n)) throw new PlayError(authored ? 'authored layouts exist for N = 2..7' : 'n must be an integer');
    if (authored && !(n >= 2 && n <= 7)) throw new PlayError('authored layouts exist for N = 2..7');
    if (n < 2) throw new PlayError('play modes need at least N = 2 loops: relations are between loops (a strips preset alone allows N = 1)');
    if (!Number.isInteger(fps) || !(fps >= 1 && fps <= 60)) throw new PlayError('fps must be an integer in 1..60');
    if (!isNumber(durationSeconds)) throw new PlayError('duration_seconds must be a finite number');
    if (!(durationSeconds >= -MAX_FRAMES && durationSeconds <= MAX_FRAMES)) {
      throw new PlayError(`duration_seconds must be a finite number of seconds, at most ${MAX_FRAMES}`);
    }
    const frames = quantizeHalfUp(durationSeconds * fps);
    if (!(frames >= 1 && frames <= MAX_FRAMES)) throw new PlayError(`duration must give 1..${MAX_FRAMES} frames at ${fps} fps`);
    const knownIds = new Set((Array.isArray(pool) ? pool : []).filter(r => isDict(r) && has(r, 'id')).map(r => pyStr(r.id)));
    if (cfg.relation.anchors.some(a => !knownIds.has(a))) throw new PlayError('anchor is not in the pool');
    const {eligible, excluded} = eligiblePool(pool, cfg.exclusion);
    const records = new Map(eligible.map(r => [pyStr(r.id), r]));
    if (records.size < n) throw new PlayError(tooFewRefusal(n, records.size, excluded));
    const shape = cfg.path.shape, ordered = CURSOR_SHAPES.includes(shape) || shape === 'round';
    let order, dropped;
    if (ordered) {
      ({seq: order, dropped} = buildOrder(eligible, cfg.order, playSeed));
      if (order.length < n) {
        throw new PlayError(`need ${n} clips with a value on order.axis=${cfg.order.axis}, have ${order.length}; ` +
          'add the data (captured_at comes from tools.media.index_clips) or set order.missing');
      }
    } else { order = sortedStrings([...records.keys()]); dropped = 0; }
    if (!authored && n > 12) {
      throw new PlayError(`layout_preset refused N=${n}: strips preset 'strips' supports N=1..12; count ${n} is refused ` +
        '(no filler, no duplication, never moved to another family)');
    }
    const loopIds = layoutLoops(layouts, n);
    const clocks = cfg.clocking.mode === 'off' ? null : resolveClocks(cfg.clocking, loopIds, playSeed);
    budget(cfg, n, frames, fps, eligible.length);
    const model = buildAffinityModel(eligible, cfg.relation.weights);
    const adjacency = adjacencyMilli(layouts, loopIds);
    const ids = sortedStrings([...records.keys()]);
    if (ids.length < loopIds.length) throw new PlayError(`need ${loopIds.length} eligible distinct clips, have ${ids.length}; no filler is created`);
    const engine = new Engine(model, ids, ordered ? order : ids, loopIds, adjacency, cfg, frames, fps, playSeed);
    const schedule = shape === 'round' ? engine.runRound() : engine.run();
    const counts = {};
    for (const reason of Object.values(excluded).sort(cpCompare)) counts[reason] = (counts[reason] || 0) + 1;
    return {schedule, order, loop_ids: loopIds, clocks, config: cfg, eligible: eligible.length, excluded_counts: counts,
      order_dropped: dropped};
  }

  // ---------------------------------------------------------------- the public library as a play pool
  /* A simvltanea.public-demo/1 clip (as the Studio's libraryClips keeps it, or as the manifest lists it) as a
   * play record. The manifest is published already screened (tools.media.build_public_demo excludes unsafe and
   * private clips before anything is public) and carries no safety section, so library play runs every mode with
   * exclusion.require_safety_clear off (LIBRARY_EXCLUSION). It carries no full digest either: the record's
   * sha256, which the engine uses only to tell distinct media apart, is the SHA-256 of the clip's content id
   * (the first 12 hex digits of its bytes' digest), so distinct clips stay distinct. Only the tag fields the
   * manifest publishes are read: keywords, mood, shot and palette, and the clip's orientation. The duration is
   * decimal text, as an export receipt writes it (play_library.duration_text). */
  const LIBRARY_EXCLUSION = Object.freeze({require_safety_clear: false});
  function libraryRecord(clip) {
    const tags = isDict(clip.tags) ? clip.tags : {};
    const strings = value => (Array.isArray(value) ? value.filter(item => typeof item === 'string') : []);
    const analysis = {};
    for (const key of ['keywords', 'mood', 'palette']) if (Array.isArray(tags[key])) analysis[key] = strings(tags[key]);
    if (typeof tags.shot === 'string') analysis.shot = tags.shot;
    return {id: clip.id, duration: String(clip.duration_seconds), sha256: sha256Hex(clip.id), analysis,
      features: {orientation: clip.orientation}};
  }
  const libraryPool = clips => clips.map(libraryRecord);
  // A preset as library play runs it: the preset with LIBRARY_EXCLUSION over its exclusion section.
  function libraryConfig(mode) {
    const cfg = getPreset(mode);
    return validateConfig({exclusion: LIBRARY_EXCLUSION}, cfg);
  }

  const api = {
    PlayError, PlayUnportedError, MODES, DEFAULT_PRESET, PRESET_TABLE, PARAMETERS, SECTIONS, ALL_COMPONENTS,
    LIBRARY_EXCLUSION, descriptions, getPreset, validateConfig, defaultConfig, defaultClocking, schedulePlay,
    timeline, resolveClocks, eligiblePool, buildOrder, parseCapturedAt, buildAffinityModel, adjacencyMilli,
    draw64: (seed, ...domain) => draw64(seed, ...domain).toString(), shuffled, sampleIndices: (seed, size, count) =>
      sampleIndices(BigInt(seed), size, count), weightedPick: (items, n16, u) => weightedPick(items, n16, BigInt(u)),
    sha256Hex, libraryRecord, libraryPool, libraryConfig,
  };
  root.SimvltaneaPlay = api;
  if (typeof module === 'object' && module.exports) module.exports = api;
})(typeof globalThis !== 'undefined' ? globalThis : this);
