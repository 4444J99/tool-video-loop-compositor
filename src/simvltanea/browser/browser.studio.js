// Keep the application address in sync with the embedded Watch session.
if (typeof window !== 'undefined' && typeof history !== 'undefined') {
  const originalReplace = history.replaceState.bind(history);
  history.replaceState = function(...args) {
    const result = originalReplace(...args);
    if (window.parent !== window) window.parent.postMessage({type:'simvltanea:watch-url',search:location.search},location.origin);
    return result;
  };
}
/* SIMVLTANEA studio: loops on their own clocks, colliding by accident.
 *
 * A classic script without dependencies, staged as studio.js beside compiler.js,
 * runtime.js and layouts.json by browser_studio.stage_studio. It loads after
 * compiler.js and the persistent Studio runtime modules. Compiled plans retain
 * layout/export metadata; native-loop residents own continuous playback.
 *
 * The page plays at once. Twelve generative pictures (canvas drawings with
 * integer-cycle motion, so the last frame meets the first) are drawn live while
 * MediaRecorder records each one, once, into a blob; then the recordings play
 * through the compiler and runtime like any video loop. Without MediaRecorder the
 * live canvases remain the panels. Each built-in loop has its own Web Audio voice,
 * scheduled on that loop's clock and fed into the runtime's per-loop gain and pan.
 *
 * Each roll (rollComposition) picks a family, a panel count it offers, distinct
 * loops in some order and, for strips, a zoom and lateral jitter within the preset
 * ranges. ?seed=<uint32> reproduces a roll; ?rv=2 marks the current roll version (a link without it
 * replays its original draw, see ROLL_VERSION); ?mix= records hand edits on top of it.
 *
 * Sound is gated by the browser until the first gesture. Before it the plan is the
 * silent v1 field (muted video autoplays); after it persistent audio bindings
 * provide each loop's own sound without recreating or restarting the videos.
 *
 * Library mode: when library/manifest.json (simvltanea.public-demo/1) sits beside the page and
 * validates, its clips replace the generated loops (?gen=1 forces the generated ones). A roll
 * picks clips by their tags (no palette+shot twice when avoidable, a portrait/landscape mix), and
 * only those clips are fetched, on demand as the panels need them, checked against their manifest
 * and kept in a small LRU. A clip a panel waits for always goes first; the next shuffle's clips are
 * prefetched when idle and only while no panel clip is loading. Real decoding is verified at standby admission.
 * The clips' own audio plays in the spatial mix.
 *
 * Your library: a folder or files the visitor chooses (or a dropped folder) become a local library
 * (simvltanea.local-library/1) read only in this browser: listed, named by a digest of path, size and
 * modification time, probed once for a thumbnail and duration, then rolled and played like library clips,
 * each read and hashed only when a panel needs it. IndexedDB remembers the choice as far as the browser
 * allows (folder handles where it keeps them) and each clip's thumbnail and duration.
 *
 * A visitor's own files are optional. Each one is gated before it becomes a loop:
 * a total-size cap, a container/codec sniff checked with video.canPlayType(), a
 * real metadata load that must yield a decoded frame, a duration quantized down to
 * whole composition frames, and one crypto.subtle SHA-256 digest that the
 * runtime's integrity check reuses. Files never leave the device.
 *
 * The pure helpers are exported for Node tests through module.exports and
 * published as globalThis.SimvltaneaStudio in the browser.
 */
(function (root) {
  'use strict';
  const FPS = 24, DEFAULT_SECONDS = 120, MAX_FRAMES = 14400, DEFAULT_PANELS = 5, OWN_FAMILY = 'file';
  const MIB = 1024 * 1024, MAX_TOTAL_BYTES = 512 * MIB;
  const MIN_FRAMES = 6; // a quarter second at 24 fps; spanVerdict checks the span guard for the piece length
  const MAX_SPANS_PER_TRACK = 1024; // browser.compiler.js MAX_SEGMENTS: at most this many spans per track on average
  const METADATA_TIMEOUT_MS = 15000;
  // Tolerates float spellings such as 0.7 * 30 = 20.999999999999996 (about 40 ns at 24 fps).
  const FRAME_EPSILON = 1e-6;
  const EXTENSION_TYPES = {mp4: 'video/mp4', m4v: 'video/mp4', mov: 'video/quicktime', qt: 'video/quicktime',
    webm: 'video/webm', mkv: 'video/x-matroska'};
  const CONTAINER_TYPES = {quicktime: 'video/quicktime', isobmff: 'video/mp4', matroska: 'video/webm'};
  const CONTAINER_SUFFIXES = {quicktime: 'mov', isobmff: 'mp4', matroska: 'webm'};

  // ---- Pure helpers ------------------------------------------------------

  const gcd = (a, b) => { while (b) [a, b] = [b, a % b]; return a; };

  /* Floor a float duration in seconds to whole frames of the composition and
   * return the exact rational frames/fps (reduced). Flooring means a loop's
   * declared period never exceeds the media, so no seek lands past its end. */
  function quantizeDuration(seconds, fps = FPS) {
    if (!Number.isSafeInteger(fps) || fps < 1 || fps > 60) throw new RangeError('fps must be an integer in 1..60');
    if (typeof seconds !== 'number' || !Number.isFinite(seconds) || seconds <= 0) {
      throw new RangeError('duration must be a positive finite number of seconds');
    }
    const frames = Math.floor(seconds * fps + FRAME_EPSILON);
    if (!Number.isSafeInteger(frames)) throw new RangeError('duration is too long');
    if (frames < 1) throw new RangeError('duration is shorter than one frame');
    const g = gcd(frames, fps) || 1;
    const [n, d] = [frames / g, fps / g];
    return {frames, fps, duration: d === 1 ? String(n) : `${n}/${d}`, seconds: frames / fps};
  }

  const formatMiB = bytes => `${(bytes / MIB).toFixed(bytes < 10 * MIB ? 1 : 0)} MiB`;

  /* Returns null when a file of `size` bytes fits beside `total` bytes already
   * accepted, otherwise the visitor-facing reason. */
  function admitSize(name, size, total, cap = MAX_TOTAL_BYTES) {
    if (!Number.isSafeInteger(size) || size <= 0) return `${name} is empty, so it cannot be a loop.`;
    if (total + size <= cap) return null;
    return `${name} was not added: the chosen videos would total ${formatMiB(total + size)}, over the ` +
      `${formatMiB(cap)} limit for this page (the browser holds about twice that in memory).`;
  }

  const plural = (count, noun) => `${count} ${noun}${count === 1 ? '' : 's'}`;

  /* Live validation of the loop count against the chosen panel count: one independent
   * loop per panel, no filler, no duplication. `available` lists the counts the chosen
   * layout offers, so the message only suggests a panel count that exists. */
  function countVerdict(count, panels, available = []) {
    const rule = 'Every panel plays one of your loops; nothing is padded, repeated or duplicated.';
    if (!Number.isSafeInteger(panels) || panels < 1) {
      return {ok: false, message: `Choose a layout and a panel count first. ${rule}`};
    }
    if (count === 0) return {ok: false, message: `No loops chosen yet. Choose ${plural(panels, 'video')} for ${plural(panels, 'panel')}. ${rule}`};
    if (count === panels) return {ok: true, message: `${plural(count, 'loop')} chosen. Ready to play.`};
    const other = available.includes(count) ? `, or set Panels to ${count}` : '';
    const chosen = `${plural(count, 'loop')} chosen for ${plural(panels, 'panel')}.`;
    if (count < panels) return {ok: false, message: `${chosen} Add ${panels - count} more${other}. ${rule}`};
    return {ok: false, message: `${chosen} Remove ${plural(count - panels, 'loop')}${other}. ${rule}`};
  }

  /* The offered count closest to `wanted` (the smaller one on a tie); null when none is offered. */
  function nearestCount(counts, wanted) {
    let best = null;
    for (const count of counts) {
      if (best === null || Math.abs(count - wanted) < Math.abs(best - wanted) ||
        (Math.abs(count - wanted) === Math.abs(best - wanted) && count < best)) best = count;
    }
    return best;
  }

  const FAMILY_LABELS = {strips: 'Strips', authored: 'Authored'};
  function familyLabel(name, file = null) {
    if (name === OWN_FAMILY && file) return `My file: ${file}`;
    return FAMILY_LABELS[name] || name.charAt(0).toUpperCase() + name.slice(1);
  }

  // A visitor-facing error on one line, naming the file it is about.
  function oneLine(message, file = null) {
    const text = String(message).replace(/\s*[\r\n]+\s*/g, ' ').trim();
    return file && !text.startsWith(file) ? `${file}: ${text}` : text;
  }

  const fourcc = (bytes, at) => String.fromCharCode(bytes[at], bytes[at + 1], bytes[at + 2], bytes[at + 3]);
  const u32 = (bytes, at) => ((bytes[at] << 24) | (bytes[at + 1] << 16) | (bytes[at + 2] << 8) | bytes[at + 3]) >>> 0;
  const hex2 = value => value.toString(16).padStart(2, '0').toUpperCase();

  // ISO/IEC 14496-12 boxes in [start, end): [{type, start (payload), end}].
  function boxes(bytes, start, end) {
    const found = [];
    let at = start;
    while (at + 8 <= end) {
      let size = u32(bytes, at), header = 8;
      const type = fourcc(bytes, at + 4);
      if (size === 1) {
        if (at + 16 > end) break;
        size = u32(bytes, at + 8) * 2 ** 32 + u32(bytes, at + 12); header = 16;
      } else if (size === 0) size = end - at;
      if (size < header || at + size > end) break;
      found.push({type, start: at + header, end: at + size});
      at += size;
    }
    return found;
  }
  const child = (bytes, box, type) => box && boxes(bytes, box.start, box.end).find(item => item.type === type);

  // RFC 6381 codec parameter from the avcC/hvcC configuration record, when present.
  function codecString(bytes, entry, sampleType) {
    const VISUAL_SAMPLE_ENTRY = 78;
    const config = boxes(bytes, entry.start + VISUAL_SAMPLE_ENTRY, entry.end);
    const avcC = config.find(box => box.type === 'avcC');
    if ((sampleType === 'avc1' || sampleType === 'avc3') && avcC && avcC.end - avcC.start >= 4) {
      const at = avcC.start;
      return `${sampleType}.${hex2(bytes[at + 1])}${hex2(bytes[at + 2])}${hex2(bytes[at + 3])}`;
    }
    const hvcC = config.find(box => box.type === 'hvcC');
    if ((sampleType === 'hvc1' || sampleType === 'hev1') && hvcC && hvcC.end - hvcC.start >= 13) {
      const at = hvcC.start, first = bytes[at + 1];
      const space = ['', 'A', 'B', 'C'][first >> 6], tier = first & 0x20 ? 'H' : 'L', profile = first & 0x1f;
      let compat = u32(bytes, at + 2), reversed = 0;
      for (let bit = 0; bit < 32; bit++) { reversed = (reversed << 1) | (compat & 1); compat >>>= 1; }
      const constraints = Array.from(bytes.subarray(at + 6, at + 12));
      while (constraints.length && constraints[constraints.length - 1] === 0) constraints.pop();
      return [`${sampleType}`, `${space}${profile}`, (reversed >>> 0).toString(16).toUpperCase(),
        `${tier}${bytes[at + 12]}`, ...constraints.map(hex2)].join('.');
    }
    return null;
  }
  const CODEC_LABELS = {avc1: 'H.264', avc3: 'H.264', hvc1: 'HEVC', hev1: 'HEVC', av01: 'AV1', vp09: 'VP9',
    vp08: 'VP8', mp4v: 'MPEG-4 Part 2', apcn: 'ProRes 422', apch: 'ProRes 422 HQ', apcs: 'ProRes 422 LT',
    apco: 'ProRes 422 Proxy', ap4h: 'ProRes 4444', jpeg: 'Motion JPEG'};
  // Sample entries whose RFC 6381 string needs details this sniff does not parse.
  const OPEN_CODECS = new Set(['av01', 'vp09', 'vp08', 'mp4v']);

  /* Identify the container and the first video track's codec from the file bytes.
   * QuickTime and MP4 share the ISO base media box structure, which browsers
   * demux with the same parser, so both report RFC 6381 codec strings. */
  function sniffContainer(input) {
    const bytes = input instanceof Uint8Array ? input : new Uint8Array(input);
    if (bytes.length >= 4 && u32(bytes, 0) === 0x1a45dfa3) return {container: 'matroska', brand: null, codec: null};
    const top = boxes(bytes, 0, bytes.length);
    const known = ['ftyp', 'moov', 'mdat', 'wide', 'free', 'skip', 'pnot', 'uuid'];
    if (!top.length || !known.includes(top[0].type)) return {container: 'unknown', brand: null, codec: null};
    const ftyp = top.find(box => box.type === 'ftyp');
    const brand = ftyp && ftyp.end - ftyp.start >= 4 ? fourcc(bytes, ftyp.start) : null;
    const container = brand === null || brand === 'qt  ' ? 'quicktime' : 'isobmff';
    const moov = top.find(box => box.type === 'moov');
    const tracks = moov ? boxes(bytes, moov.start, moov.end).filter(box => box.type === 'trak') : [];
    let codec = null;
    for (const trak of tracks) {
      const mdia = child(bytes, trak, 'mdia'), hdlr = child(bytes, mdia, 'hdlr');
      if (!hdlr || hdlr.end - hdlr.start < 12 || fourcc(bytes, hdlr.start + 8) !== 'vide') continue;
      const stsd = child(bytes, child(bytes, child(bytes, mdia, 'minf'), 'stbl'), 'stsd');
      if (!stsd) continue;
      const entry = boxes(bytes, stsd.start + 8, stsd.end)[0];
      if (!entry) continue;
      const sampleType = fourcc(bytes, entry.start - 4);
      const exact = codecString(bytes, entry, sampleType);
      codec = {fourcc: sampleType, string: exact ?? (OPEN_CODECS.has(sampleType) ? null : sampleType.trim()),
        label: CODEC_LABELS[sampleType] || sampleType.trim()};
      break;
    }
    return {container, brand, codec};
  }

  /* MIME strings worth asking video.canPlayType() about, most specific first.
   * A codec-qualified answer is decisive; otherwise any non-empty answer passes
   * and the real metadata load decides. Chrome answers '' for video/quicktime
   * yet plays QuickTime through its MP4 demuxer, hence the MP4 spelling. */
  function playbackQueries(type, sniff) {
    const iso = sniff.container === 'quicktime' || sniff.container === 'isobmff';
    if (iso && sniff.codec && sniff.codec.string) {
      return {decisive: true, queries: [`video/mp4; codecs="${sniff.codec.string}"`]};
    }
    const queries = [type];
    if (iso && type !== 'video/mp4') queries.push('video/mp4');
    if (sniff.container === 'matroska' && type !== 'video/webm') queries.push('video/webm');
    return {decisive: false, queries};
  }

  const extensionOf = name => {
    const dot = name.lastIndexOf('.');
    return dot > 0 ? name.slice(dot + 1).toLowerCase() : '';
  };

  /* The Blob type for a chosen file: what the browser reported, else the name's
   * extension, else the sniffed container, else MP4. */
  function blobType(name, declared, sniff) {
    if (typeof declared === 'string' && /^video\/[a-z0-9.+-]+$/i.test(declared)) return declared.toLowerCase();
    return EXTENSION_TYPES[extensionOf(name)] || CONTAINER_TYPES[sniff && sniff.container] || 'video/mp4';
  }

  // Suffix of the runtime's media/<sha256>.<suffix> path; the runtime only uses it as a Blob-type fallback.
  function mediaSuffix(name, sniff) {
    const extension = extensionOf(name);
    if (/^[a-z0-9]{1,8}$/.test(extension)) return extension;
    return CONTAINER_SUFFIXES[sniff && sniff.container] || 'mp4';
  }

  function compositionFrames(search, fps = FPS) {
    const value = new URLSearchParams(search || '').get('seconds');
    const requested = value !== null && /^\d{1,5}$/.test(value) ? Number(value) : 0;
    const seconds = requested >= 1 ? requested : DEFAULT_SECONDS;
    return Math.min(MAX_FRAMES, seconds * fps);
  }

  /* The compiler's span guard for the chosen loops: a loop of L frames at rate 1
   * from offset 0 opens ceil(frames / L) spans, and the total must not exceed
   * MAX_SPANS_PER_TRACK per loop. When it would, name the longest piece that fits. */
  function spanVerdict(frames, loopFrames, fps = FPS) {
    const spans = length => loopFrames.reduce((sum, each) => sum + Math.ceil(length / each), 0);
    const budget = MAX_SPANS_PER_TRACK * loopFrames.length;
    if (spans(frames) <= budget) return {ok: true, message: ''};
    let seconds = Math.floor(frames / fps);
    while (seconds > 1 && spans(seconds * fps) > budget) seconds -= 1;
    return {ok: false, message: `These loops are too short for a ${frames / fps}-second piece: the player ` +
      `can start them at most ${budget} times in all. Choose longer loops, or open the page with ` +
      `?seconds=${seconds} or less.`};
  }

  // ---- Accidents: seeded rolls, reproducible from ?seed and ?mix ---------------

  /* mulberry32: a small, fast, well-spread 32-bit generator; the same seed yields the same roll everywhere. */
  function seededRandom(seed) {
    let state = seed >>> 0;
    return () => {
      state = (state + 0x6d2b79f5) >>> 0;
      let t = state;
      t = Math.imul(t ^ (t >>> 15), t | 1);
      t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
      return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
    };
  }
  const pick = (list, random) => list[Math.floor(random() * list.length)];
  function shuffled(list, random) {
    const out = list.slice();
    for (let index = out.length - 1; index > 0; index--) {
      const other = Math.floor(random() * (index + 1));
      [out[index], out[other]] = [out[other], out[index]];
    }
    return out;
  }

  /* The play modes (browser.play.js, #285): a port of Python's play engine that chooses the public library's
   * clips with a named mode instead of the roll. */
  const playApi = () => root.SimvltaneaPlay ||
    (typeof module === 'object' && module.exports ? require('./browser.play.js') : null);
  // ?mode=<name>: one of the play modes, else null (an unknown name is ignored, like every value the page ignores).
  function parseMode(search) {
    const value = new URLSearchParams(search || '').get('mode');
    return value !== null && playApi().MODES.includes(value) ? value : null;
  }

  // A seed is a decimal uint32; anything else is ignored (a fresh roll).
  function parseSeed(search) {
    const value = new URLSearchParams(search || '').get('seed');
    return value !== null && /^\d{1,10}$/.test(value) && Number(value) <= 0xffffffff ? Number(value) : null;
  }

  // Strips zoom (z1 of the power curve) and lateral jitter: tasteful subsets of the preset's allowed ranges.
  const ROLL_Z1 = ['5/4', '3/2', '2', '5/2', '3'];
  const ROLL_JITTER = ['0', '0', '1/100', '1/50', '1/40', '1/20'];
  const drawStyle = random => ({z1: pick(ROLL_Z1, random), jitter: pick(ROLL_JITTER, random), reverse: random() < 0.5});
  /* The strips framing of a field of your own clips, from its seed alone: the framing rollLibrary draws for that
   * seed (after its family and count), whatever the pool. A composition of own clips saves only its seed, and
   * reopens from a folder or from dropped videos whose number may differ, so the framing must not depend on it. */
  function seedStyle(seed) {
    const random = seededRandom(seed);
    random(); random();
    return drawStyle(random);
  }

  /* Roll versions. A seed alone must keep producing the roll it produced when it was shared, so the
   * counts a roll may pick from are part of its identity. Version 1 (every link without ?rv) draws the
   * authored family from 2..7 only, exactly as before authored mosaics for 8..12 existed; version 2
   * (?rv=2, written for every fresh roll) draws from every count the family offers. Strips and
   * visitor layouts are unchanged by the version. Hand edits (panel count, family) are not rolls and
   * may use any offered count under either version. */
  const ROLL_VERSION = 2;
  const LEGACY_ROLL_MAX = {authored: 7};
  function rollCounts(family, counts, version = 1) {
    const limit = version >= 2 ? Infinity : LEGACY_ROLL_MAX[family] ?? Infinity;
    return counts.filter(count => count <= limit);
  }
  // ?rv=2 is the current roll; a seed without it is a version 1 link; no seed at all is a fresh roll.
  function parseRollVersion(search) {
    if (new URLSearchParams(search || '').get('rv') === '2') return ROLL_VERSION;
    return parseSeed(search) === null ? ROLL_VERSION : 1;
  }

  /* One accident: a family, a panel count it supports (at most `pool` loops), which loops in
   * which order, and the strips framing. `families` maps a family name to its counts. */
  function rollComposition(seed, families, pool, version = 1) {
    const random = seededRandom(seed);
    const counts = name => rollCounts(name, families[name], version).filter(count => count <= pool);
    const names = Object.keys(families).sort().filter(name => counts(name).length);
    if (!names.length) return null;
    const family = pick(names, random);
    const panels = pick(counts(family), random);
    const loops = shuffled(Array.from({length: pool}, (_, index) => index), random).slice(0, panels);
    const style = drawStyle(random);
    return {seed: seed >>> 0, family, panels, loops, style};
  }

  // ?mix=s3.7.1: the family's initial and the built-in loops by index, after hand edits to a roll.
  const FAMILY_CODES = {s: 'strips', a: 'authored'};
  function formatMix(family, loops) {
    const code = Object.keys(FAMILY_CODES).find(key => FAMILY_CODES[key] === family);
    return code ? `${code}${loops.join('.')}` : null;
  }
  function parseMix(text, families, pool) {
    // Up to four digits per index, so a library of thousands of clips is still addressable.
    const match = /^([a-z])(\d{1,4}(?:\.\d{1,4}){0,11})$/.exec(text || '');
    if (!match || !FAMILY_CODES[match[1]]) return null;
    const family = FAMILY_CODES[match[1]], loops = match[2].split('.').map(Number);
    if (!families[family] || !families[family].includes(loops.length)) return null;
    if (new Set(loops).size !== loops.length || loops.some(index => index >= pool)) return null;
    return {family, loops};
  }

  // Strips preset for a roll's framing; every value lies within the preset format's ranges.
  function stripsPreset(style, format = 'simvltanea.layout-preset/1') {
    const order = style.reverse ? 'reverse' : 'forward';
    return {format, name: 'roll', family: 'strips', counts: {min: 1, max: 12},
      orientations: {portrait: {direction: 'rows', order}, landscape: {direction: 'columns', order}},
      weights: {default: 'equal', by_count: {}}, fit: 'cover', focal: {default: ['1/2', '1/2'], by_index: {}},
      full_bleed: true, overlap_px: 2,
      zoom: {curve: 'power', z1: style.z1, gamma: '3/5', min_zoom: '10/9', quantum: 1000, table: {}},
      style: {corner_radius: '0', lateral_jitter: style.jitter}};
  }

  // Each loop's level in the mix: about 1/sqrt(N), so twelve loops are no louder than one.
  function loopGain(count) {
    return `${Math.max(1, Math.round(1000 / Math.sqrt(Math.max(1, count))))}/1000`;
  }

  /* The first audio track of an ISO/QuickTime file, as the runtime's audio_stream declaration:
   * {codec: 'aac', channels} for AAC, otherwise null (no declared stream). */
  function audioStream(input) {
    const bytes = input instanceof Uint8Array ? input : new Uint8Array(input);
    const top = boxes(bytes, 0, bytes.length), moov = top.find(box => box.type === 'moov');
    if (!moov) return null;
    for (const trak of boxes(bytes, moov.start, moov.end).filter(box => box.type === 'trak')) {
      const mdia = child(bytes, trak, 'mdia'), hdlr = child(bytes, mdia, 'hdlr');
      if (!hdlr || hdlr.end - hdlr.start < 12 || fourcc(bytes, hdlr.start + 8) !== 'soun') continue;
      const stsd = child(bytes, child(bytes, child(bytes, mdia, 'minf'), 'stbl'), 'stsd');
      const entry = stsd && boxes(bytes, stsd.start + 8, stsd.end)[0];
      if (!entry || fourcc(bytes, entry.start - 4) !== 'mp4a' || entry.end - entry.start < 20) return null;
      const channels = (bytes[entry.start + 16] << 8) | bytes[entry.start + 17];
      return {codec: 'aac', channels: channels === 1 ? 1 : 2};
    }
    return null;
  }

  // ---- Library: the published demo clips, chosen by their tags -----------------------

  const LIBRARY_SCHEMA = 'simvltanea.public-demo/1';
  const LIBRARY_FILE = /^clips\/[0-9a-f]{12}\.mp4$/;
  // The same bounds tools/publishing/stage_library_site.py applies before deploying a library.
  const LIBRARY_MAX_CLIPS = 5000, LIBRARY_MAX_BYTES = 64 * MIB, LIBRARY_MAX_SIDE = 4096, LIBRARY_MAX_SECONDS = 600;
  const LIBRARY_CACHE = 24;
  // The offline worker's cache of library clips that have played here (browser_offline.CLIP_CACHE).
  const OFFLINE_CLIP_CACHE = 'simvltanea-clips';

  const words = value => (Array.isArray(value) ? value.filter(item => typeof item === 'string') : []);
  /* A clip's look for variety: its palette and shot together (null when neither is known). Only
   * these comparison keys are kept from the tags; nothing from them is ever shown. */
  function lookKey(tags) {
    const palette = words(tags.palette).slice().sort().join(','), shot = typeof tags.shot === 'string' ? tags.shot : '';
    return palette || shot ? `${palette}|${shot}` : null;
  }

  /* The clips of a simvltanea.public-demo/1 manifest, sorted by id, or null when anything is off:
   * a wrong schema, no clips, a file outside clips/<id>.mp4, a duplicate id, or a size, orientation
   * or duration out of bounds. A null manifest means the generated loops play instead. */
  function libraryAsset(clip, variant = false) {
    if (!clip || typeof clip !== 'object' || Array.isArray(clip)) return null;
    const size = (value, max) => Number.isSafeInteger(value) && value >= 1 && value <= max;
    const {id, file, width, height, orientation, bytes} = clip, seconds = clip.duration_seconds;
    if (typeof id !== 'string' || !/^[0-9a-f]{12}$/.test(id)) return null;
    if (typeof file !== 'string' || !LIBRARY_FILE.test(file) || file !== `clips/${id}.mp4`) return null;
    if (!size(width, LIBRARY_MAX_SIDE) || !size(height, LIBRARY_MAX_SIDE) || !size(bytes, LIBRARY_MAX_BYTES)) return null;
    if (orientation !== (height > width ? 'portrait' : 'landscape')) return null;
    if (!Number.isFinite(seconds) || seconds < MIN_FRAMES / FPS || seconds > LIBRARY_MAX_SECONDS) return null;
    const asset = {id, file, bytes, orientation, width, height, duration_seconds: seconds};
    if (clip.thumbnail !== undefined) {
      if (clip.thumbnail !== `thumbs/${id}.jpg`) return null;
      asset.thumbnail = clip.thumbnail;
    }
    if (variant) {
      if (clip.fps !== 30 || !size(clip.frame_count, 18000) ||
          Math.abs(clip.frame_count / 30 - seconds) >= 0.001 ||
          !Number.isFinite(clip.seam_offset_seconds) || clip.seam_offset_seconds < 0 ||
          clip.seam_offset_seconds > seconds) return null;
      for (const key of ['fps', 'frame_count', 'seam_offset_seconds']) asset[key] = clip[key];
    }
    const audioFields = ['has_audio', 'envelope_hz', 'rms_envelope', 'lufs_integrated', 'peak_dbfs'];
    if (variant || audioFields.some(key => clip[key] !== undefined)) {
      if (typeof clip.has_audio !== 'boolean' || clip.envelope_hz !== 10 ||
          !Array.isArray(clip.rms_envelope) || clip.rms_envelope.length !== Math.ceil(seconds * 10) ||
          clip.rms_envelope.some(value => !Number.isFinite(value) || value < 0 || value > 1)) return null;
      if (clip.lufs_integrated !== null && (!Number.isFinite(clip.lufs_integrated) ||
          clip.lufs_integrated < -160 || clip.lufs_integrated > 12)) return null;
      if (clip.has_audio ? (!Number.isFinite(clip.peak_dbfs) || clip.peak_dbfs < -160 || clip.peak_dbfs > 24) :
          (clip.peak_dbfs !== null || clip.lufs_integrated !== null)) return null;
      for (const key of audioFields) asset[key] = clip[key];
    }
    return asset;
  }
  // A library clip's published tags, by clip id: what a play mode reads (libraryClips fills it).
  const PLAY_TAGS = new Map();
  function libraryClips(data) {
    if (!data || typeof data !== 'object' || Array.isArray(data) || data.schema !== LIBRARY_SCHEMA) return null;
    if (!Array.isArray(data.clips) || !data.clips.length || data.clips.length > LIBRARY_MAX_CLIPS) return null;
    const seen = new Set(), assets = new Map(), clips = [];
    const rememberAsset = asset => {
      const facts = JSON.stringify(asset), previous = assets.get(asset.id);
      if (previous !== undefined && previous !== facts) return false;
      assets.set(asset.id, facts); return true;
    };
    for (const clip of data.clips) {
      const asset = libraryAsset(clip);
      if (!asset || seen.has(asset.id) || !rememberAsset(asset)) return null;
      const tags = clip.tags === undefined ? {} : clip.tags;
      if (!tags || typeof tags !== 'object' || Array.isArray(tags)) return null;
      seen.add(asset.id);
      if (clip.variants !== undefined) {
        if (!clip.variants || typeof clip.variants !== 'object' || Array.isArray(clip.variants) ||
            Object.keys(clip.variants).some(mode => mode !== 'boomerang')) return null;
        if (clip.variants.boomerang !== undefined) {
          const boomerang = libraryAsset(clip.variants.boomerang, true);
          if (!boomerang || boomerang.id === asset.id || !rememberAsset(boomerang)) return null;
          asset.variants = {boomerang};
        }
      }
      // The manifest's public tag fields as published (a key only where it is a list, shot only as text), read
      // by a play mode (#285, browser.play.js libraryRecord) and never shown, logged or written. They stay in
      // PLAY_TAGS, by clip id, rather than on the clip, so only the comparison keys travel with a clip.
      const published = {};
      for (const key of ['keywords', 'mood', 'palette']) if (Array.isArray(tags[key])) published[key] = words(tags[key]);
      if (typeof tags.shot === 'string') published.shot = tags.shot;
      PLAY_TAGS.set(asset.id, published);
      clips.push({...asset, look: lookKey(tags), mood: words(tags.mood)});
    }
    return clips.sort((a, b) => (a.id < b.id ? -1 : a.id > b.id ? 1 : 0));
  }

  /* How many of `count` panels should be portrait: a mix whenever the library has both shapes.
   * Authored layouts mix tall and wide cells, so they aim for half; strips follow the library's
   * own share. Never depends on the viewport, so a seed picks the same clips everywhere. */
  function portraitTarget(clips, count, family, exclude = []) {
    const usable = clips.filter((_, index) => !exclude.includes(index));
    const portraits = usable.filter(clip => clip.orientation === 'portrait').length;
    const landscapes = usable.length - portraits;
    const share = family === 'strips' && usable.length ? portraits / usable.length : 0.5;
    let target = Math.round(count * share);
    if (count >= 2 && portraits && landscapes) target = Math.min(count - 1, Math.max(1, target));
    return Math.max(0, Math.min(portraits, Math.max(count - landscapes, target)));
  }

  /* Pick `count` more clips (indexes) beside `keep`, never one in `exclude`. Candidates are taken
   * in a seeded random order and scored: a palette+shot not yet on screen (4) outweighs the
   * wanted orientation (2), which outweighs a mood not yet on screen (1); the first best wins. */
  function chooseClips(clips, count, family, random, keep = [], exclude = []) {
    const picked = keep.slice(), total = keep.length + count;
    const want = portraitTarget(clips, total, family, exclude);
    const order = shuffled(clips.map((_, index) => index).filter(index => !picked.includes(index) &&
      !exclude.includes(index)), random);
    for (let step = 0; step < count && order.length; step++) {
      // A kept panel can hold a resident from outside this pool (a retained outgoing clip after a library switch,
      // with no index here): it occupies its panel but says nothing about looks, moods or orientation.
      const shown = picked.filter(index => Number.isInteger(index) && clips[index]);
      const looks = new Set(shown.map(index => clips[index].look).filter(look => look !== null));
      const moods = new Set(shown.flatMap(index => clips[index].mood));
      const portraits = shown.filter(index => clips[index].orientation === 'portrait').length;
      const needs = {portrait: portraits < want, landscape: shown.length - portraits < total - want};
      let best = 0, bestScore = -1;
      order.forEach((index, at) => {
        const clip = clips[index];
        const score = (clip.look === null || !looks.has(clip.look) ? 4 : 0) + (needs[clip.orientation] ? 2 : 0) +
          (clip.mood.some(mood => moods.has(mood)) ? 0 : 1);
        if (score > bestScore) { best = at; bestScore = score; }
      });
      picked.push(order.splice(best, 1)[0]);
    }
    return picked.slice(keep.length);
  }

  /* One accident from the library: a family and a count it offers, the strips framing, then clips
   * chosen by their tags and placed in a seeded order. Same seed and same manifest, same clips. */
  function rollLibrary(seed, families, clips, exclude = [], version = 1) {
    const random = seededRandom(seed), available = clips.length - new Set(exclude).size;
    const counts = name => rollCounts(name, families[name], version).filter(count => count <= available);
    const names = Object.keys(families).sort().filter(name => counts(name).length);
    if (!names.length) return null;
    const family = pick(names, random);
    const panels = pick(counts(family), random);
    const style = drawStyle(random);
    const loops = shuffled(chooseClips(clips, panels, family, random, [], exclude), random);
    return {seed: seed >>> 0, family, panels, loops, style};
  }

  /* Play modes over the library (#285). A play mode plays the authored family at 2 to 7 panels and strips at 2 to
   * 12 (Python's schedule_play: the authored layouts, or the strips preset); a field of one loop has no relation. */
  const PLAY_FAMILY_COUNTS = Object.freeze({authored: Object.freeze([2, 7]), strips: Object.freeze([2, 12])});
  /* The clips a play mode opens with on a field of `count` panels of `family`, as indexes into `clips`, panel by
   * panel: the initial clips of the schedule browser.play.js builds over the library (the very schedule Python's
   * play_library.library_schedule builds), for this seed and piece length. `layoutsFor(family, count)` gives the
   * family's {portrait, landscape} pair from layouts.json, whose adjacency the mode reads. Throws the port's
   * PlayError when the mode cannot play this library (an order the manifest has no data for, too few clips). */
  function modeLoops(mode, seed, family, count, clips, layoutsFor, exclude = [], seconds = DEFAULT_SECONDS) {
    const P = playApi(), skip = new Set(exclude);
    const playable = clips.filter((_, index) => !skip.has(index))
      .map(clip => ({...clip, tags: PLAY_TAGS.get(clip.id) || {}}));
    const result = P.schedulePlay(P.libraryPool(playable), count, P.libraryConfig(mode),
      {seed, durationSeconds: seconds, fps: FPS, family, layouts: layoutsFor(family, count)});
    const index = new Map(clips.map((clip, at) => [clip.id, at]));
    return result.loop_ids.map(loop => index.get(result.schedule.initial[loop]));
  }
  /* One accident from the library under a play mode: the family, the panel count and the strips framing drawn as
   * rollLibrary draws them, from the counts a play mode plays, then the clips the mode chooses (modeLoops) in
   * place of the tag-guided ones. A mode this library cannot play keeps the roll's clips and says why in
   * `modeRefusal`; nothing else is substituted. A library with no field a mode plays (one clip that can play)
   * keeps the ordinary roll over every family, with the refusal, so something still plays. */
  function playableFamilies(families) {
    const playable = {};
    for (const [name, [low, high]] of Object.entries(PLAY_FAMILY_COUNTS)) {
      if (families[name]) playable[name] = families[name].filter(count => count >= low && count <= high);
    }
    return playable;
  }
  function rollLibraryMode(mode, seed, families, clips, layoutsFor, exclude = [], version = 1, seconds = DEFAULT_SECONDS) {
    const rolled = rollLibrary(seed, playableFamilies(families), clips, exclude, version);
    if (!rolled) {
      const plain = rollLibrary(seed, families, clips, exclude, version);
      return plain && {...plain, mode, modeRefusal: `it plays a field of ${PLAY_FAMILY_COUNTS.strips[0]} or more panels, ` +
        `and ${clips.length - new Set(exclude).size} clip${clips.length - new Set(exclude).size === 1 ? '' : 's'} can play here`};
    }
    try {
      return {...rolled, mode, loops: modeLoops(mode, rolled.seed, rolled.family, rolled.panels, clips, layoutsFor, exclude, seconds)};
    } catch (error) {
      if (!(error instanceof playApi().PlayError)) throw error;
      return {...rolled, mode, modeRefusal: error.message};
    }
  }

  // ---- When things go wrong: plain notices, loading progress and an early start ----------

  /* What to do about a video this browser cannot play, by its sniffed codec label (null when the
   * file was not recognised as video at all). */
  const HEVC_ADVICE = 'HEVC needs a browser with HEVC decoding (for example Safari, or Chrome on a Mac); ' +
    'an H.264 ("Most Compatible") export plays almost everywhere.';
  function codecAdvice(label) {
    if (label === 'HEVC') return HEVC_ADVICE;
    if (!label) return 'It may be damaged or not a video; an H.264 MP4 plays in every browser.';
    return 'Convert it to an 8-bit H.264 MP4 (for example with HandBrake, or ffmpeg -c:v libx264 -pix_fmt yuv420p), ' +
      'which plays in every browser.';
  }

  /* A library clip that failed, as a plain category: it never arrived ('network'), it arrived but
   * differs from the manifest ('damaged'), or this browser cannot decode its codec ('codec'). */
  function clipFailure(error) {
    // Offline, a clip this device has not kept (sw.js) is missing, not broken.
    if (root.navigator && navigator.onLine === false && (!error || !error.kind || error.kind === 'network'))
      return {kind: 'offline', detail: null, codec: null};
    if (error && error.kind) return {kind: error.kind, detail: error.detail || null, codec: error.codec || null};
    if (error && error.name === 'TypeError') return {kind: 'network', detail: 'the network failed', codec: null};
    return {kind: 'network', detail: String((error && error.message) || error || 'unknown error'), codec: null};
  }

  // One short notice for library clips that were skipped. `replaced` says whether others took their panels.
  function clipFailureNotice(failures, replaced = true) {
    const list = (failures || []).filter(Boolean);
    if (!list.length) return '';
    const n = list.length, first = list[0], one = n === 1;
    const subject = one ? 'A clip' : `${n} clips`, was = one ? 'was' : 'were';
    const tail = replaced ? (one ? ' Another plays in its place.' : ' Others play in their place.') :
      ' Fewer panels play.';
    if (first.kind === 'codec') {
      const label = first.codec || 'its';
      const advice = first.codec === 'HEVC' ? ' Safari, or Chrome on a Mac, plays HEVC.' :
        ' An H.264 copy would play everywhere.';
      return `${subject} ${was} skipped: this browser cannot play ${label} video.${advice}${tail}`;
    }
    if (first.kind === 'offline') return `Offline: ${one ? 'a clip' : `${n} clips`} not saved on this device ${was} left out.`;
    if (first.kind === 'damaged') return `${subject} arrived damaged (${first.detail}) and ${was} skipped.${tail}`;
    return `${subject} could not be loaded (${first.detail}) and ${was} skipped.${tail}`;
  }

  // The notice when no library clip can play at all, so the built-in loops take over.
  function libraryFailureNotice(failure) {
    if (failure && failure.kind === 'codec') {
      const what = failure.codec ? `${failure.codec} video` : 'video';
      const advice = failure.codec === 'HEVC' ? ' Safari, or Chrome on a Mac, plays them.' : '';
      return `This browser cannot play the clip library's ${what}, so the built-in loops play instead.${advice}`;
    }
    if (failure && failure.kind === 'offline') return 'Offline: no clip saved on this device can play, so the built-in loops play instead.';
    const why = failure && failure.detail ? ` (${failure.detail})` : '';
    return `The clip library could not be loaded${why}, so the built-in loops play instead.`;
  }

  const megabytes = bytes => (Math.max(0, bytes) / 1e6).toFixed(1);
  /* The loading line for panel clips: how many are ready, and the bytes received when known. */
  function loadingText({ready, total, received = 0, bytes = 0}) {
    const clips = `${ready} of ${total} clip${total === 1 ? '' : 's'} ready`;
    return bytes > 0 ? `Loading: ${clips} · ${megabytes(Math.min(received, bytes))} of ${megabytes(bytes)} MB` :
      `Loading: ${clips}`;
  }

  /* On a slow network the first composition starts with the clips that have arrived: the largest
   * count the requested family offers within them, else strips. The rest join when they arrive. */
  function earlySelection(requested, readyLoops, families) {
    if (!requested || !readyLoops.length || readyLoops.length >= requested.loops.length) return null;
    for (const family of [requested.family, 'strips']) {
      const fit = (families[family] || []).filter(count => count <= readyLoops.length);
      if (!fit.length) continue;
      const count = Math.max(...fit);
      return {...requested, family, panels: count, loops: readyLoops.slice(0, count), retained: new Map()};
    }
    return null;
  }

  // ---- Built-in loops: twelve generative pictures, each with its own voice --------------

  const TAU = Math.PI * 2;
  const wave = (theta, cycles = 1, offset = 0) => Math.sin(TAU * (theta * cycles + offset));
  // Integer cycles of theta only, so frame 0 follows the last frame of every loop seamlessly.
  const VISUALS = {
    drift(g, s, t) {
      g.fillStyle = '#0b1026'; g.fillRect(0, 0, s, s);
      g.globalCompositeOperation = 'lighter';
      [[32, 90, 58], [322, 70, 52], [184, 60, 42]].forEach(([hue, sat, light], index) => {
        const x = s * (0.5 + 0.3 * Math.cos(TAU * (t + index / 3))), y = s * (0.5 + 0.26 * wave(t, 2, index / 3));
        const glow = g.createRadialGradient(x, y, 0, x, y, s * 0.6);
        glow.addColorStop(0, `hsla(${hue},${sat}%,${light}%,0.85)`); glow.addColorStop(1, `hsla(${hue},${sat}%,${light}%,0)`);
        g.fillStyle = glow; g.fillRect(0, 0, s, s);
      });
      g.globalCompositeOperation = 'source-over';
    },
    bands(g, s, t) {
      const count = 16, height = s / count;
      for (let index = 0; index < count; index++) {
        const light = 16 + 22 * (0.5 + 0.5 * wave(t, 1, index * 0.137)) + 8 * wave(t, 2, index * 0.31);
        g.fillStyle = `hsl(${172 + index * 2},42%,${light}%)`;
        g.fillRect(0, index * height, s, height + 1);
      }
      g.fillStyle = 'rgba(255,255,255,0.05)';
      for (let index = 0; index < count; index++) g.fillRect(0, index * height + height * (0.5 + 0.4 * wave(t, 1, index / count)), s, 1);
    },
    sweep(g, s, t) {
      g.fillStyle = '#120d09'; g.fillRect(0, 0, s, s);
      g.save(); g.translate(s / 2, s / 2); g.rotate(TAU * t / 6);
      for (let index = 0; index < 24; index++) {
        g.fillStyle = `hsl(${28 + (index % 4) * 6},${55 + (index % 4) * 8}%,${12 + (index % 4) * 9}%)`;
        g.beginPath(); g.moveTo(0, 0); g.arc(0, 0, s, index * TAU / 24, (index + 1) * TAU / 24 + 0.004); g.fill();
      }
      g.restore();
      const shade = g.createRadialGradient(s / 2, s / 2, s * 0.05, s / 2, s / 2, s * 0.75);
      shade.addColorStop(0, 'rgba(0,0,0,0.65)'); shade.addColorStop(0.4, 'rgba(0,0,0,0)'); shade.addColorStop(1, 'rgba(0,0,0,0.55)');
      g.fillStyle = shade; g.fillRect(0, 0, s, s);
    },
    grain(g, s, t, period) {
      const base = g.createLinearGradient(0, 0, 0, s), lift = 0.5 + 0.5 * wave(t);
      base.addColorStop(0, `hsl(28,14%,${18 + 14 * lift}%)`); base.addColorStop(1, `hsl(220,10%,${10 + 6 * (1 - lift)}%)`);
      g.fillStyle = base; g.fillRect(0, 0, s, s);
      const frame = Math.floor(t * period * FPS), tile = noiseTile();
      const x = (frame * 97) % tile.width, y = (frame * 61) % tile.height;
      g.globalAlpha = 0.28; g.globalCompositeOperation = 'overlay';
      for (let dx = -x; dx < s; dx += tile.width) for (let dy = -y; dy < s; dy += tile.height) g.drawImage(tile, dx, dy);
      g.globalAlpha = 1; g.globalCompositeOperation = 'source-over';
    },
    tide(g, s, t) {
      g.fillStyle = '#04121d'; g.fillRect(0, 0, s, s);
      for (let layer = 0; layer < 5; layer++) {
        g.fillStyle = `hsla(${198 + layer * 7},${50 + layer * 4}%,${20 + layer * 9}%,0.82)`;
        g.beginPath(); g.moveTo(0, s);
        for (let x = 0; x <= s; x += s / 48) {
          const y = s * (0.3 + 0.13 * layer) + s * 0.05 * wave(x / s, layer % 2 ? 2 : 1, -t * (layer % 3 + 1));
          g.lineTo(x, y);
        }
        g.lineTo(s, s); g.closePath(); g.fill();
      }
    },
    lattice(g, s, t) {
      g.fillStyle = '#131313'; g.fillRect(0, 0, s, s);
      const n = 9, step = s / n;
      for (let i = 0; i < n; i++) for (let j = 0; j < n; j++) {
        const dx = (i - (n - 1) / 2) / n, dy = (j - (n - 1) / 2) / n, distance = Math.hypot(dx, dy);
        const swell = 0.5 + 0.5 * wave(t, 1, -distance * 1.6);
        g.fillStyle = `hsl(${22 + 14 * swell},${70 + 15 * swell}%,${30 + 32 * swell}%)`;
        g.beginPath(); g.arc((i + 0.5) * step, (j + 0.5) * step, step * (0.08 + 0.3 * swell), 0, TAU); g.fill();
      }
    },
    orbit(g, s, t) {
      g.fillStyle = '#07070c'; g.fillRect(0, 0, s, s);
      for (let body = 0; body < 5; body++) {
        const speed = (body % 3 + 1) * (body % 2 ? -1 : 1), radius = s * (0.14 + body * 0.065);
        for (let trail = 11; trail >= 0; trail--) {
          const angle = TAU * (speed * (t - trail * 0.006) + body / 5);
          g.fillStyle = `hsla(${190 + body * 12},70%,${70 + body * 4}%,${(1 - trail / 12) * 0.7})`;
          g.beginPath(); g.arc(s / 2 + radius * Math.cos(angle), s / 2 + radius * Math.sin(angle), s * 0.012 * (1 - trail / 14), 0, TAU); g.fill();
        }
      }
    },
    bloom(g, s, t) {
      g.fillStyle = '#1a0e1c'; g.fillRect(0, 0, s, s);
      g.lineWidth = s * 0.03;
      for (let ring = 0; ring < 9; ring++) {
        const r = ((ring + t) / 9) * s * 0.75;
        g.strokeStyle = `hsla(${300 + ring * 6},55%,${68 - ring * 3}%,${0.9 * (1 - r / (s * 0.75))})`;
        g.beginPath(); g.arc(s / 2, s / 2, r, 0, TAU); g.stroke();
      }
    },
    moire(g, s, t) {
      g.fillStyle = '#0c0c0c'; g.fillRect(0, 0, s, s);
      g.strokeStyle = 'rgba(232,228,220,0.5)'; g.lineWidth = Math.max(1, s / 320);
      for (const angle of [0.16 * wave(t), -0.16 * wave(t) + 0.05]) {
        g.save(); g.translate(s / 2, s / 2); g.rotate(angle);
        g.beginPath();
        for (let line = -36; line <= 36; line++) { g.moveTo(line * s / 40, -s); g.lineTo(line * s / 40, s); }
        g.stroke(); g.restore();
      }
    },
    aurora(g, s, t) {
      g.fillStyle = '#050a12'; g.fillRect(0, 0, s, s);
      const width = s / 72;
      for (let x = 0; x < s; x += width) {
        const height = s * (0.35 + 0.18 * wave(x / s, 2, t) + 0.08 * wave(x / s, 5, -2 * t));
        const curtain = g.createLinearGradient(0, s - height - s * 0.1, 0, s);
        curtain.addColorStop(0, 'hsla(160,70%,55%,0)');
        curtain.addColorStop(0.5, `hsla(${150 + 70 * x / s},70%,55%,0.55)`);
        curtain.addColorStop(1, 'hsla(260,60%,30%,0.2)');
        g.fillStyle = curtain; g.fillRect(x, s - height - s * 0.1, width + 0.5, height + s * 0.1);
      }
    },
    weave(g, s, t) {
      g.fillStyle = '#0f1418'; g.fillRect(0, 0, s, s);
      const span = s / 8;
      [[Math.PI / 4, 'hsla(205,30%,62%,0.32)'], [-Math.PI / 4, 'hsla(15,45%,58%,0.28)']].forEach(([angle, color], set) => {
        g.save(); g.translate(s / 2, s / 2); g.rotate(angle); g.fillStyle = color;
        const shift = (set ? -1 : 1) * t * span * 2;
        for (let k = -12; k <= 12; k++) g.fillRect(k * span * 2 + shift, -s, span, 2 * s);
        g.restore();
      });
    },
    pulse(g, s, t) {
      g.fillStyle = '#0e0e11'; g.fillRect(0, 0, s, s);
      const size = s * (0.42 + 0.12 * wave(t)), hue = 210 + 36 * wave(t, 1, 0.25);
      g.save(); g.shadowColor = `hsla(${hue},70%,60%,0.9)`; g.shadowBlur = s * 0.12;
      g.fillStyle = `hsl(${hue},45%,${46 + 10 * wave(t)}%)`;
      g.beginPath();
      if (g.roundRect) g.roundRect((s - size) / 2, (s - size) / 2, size, size, size * 0.18);
      else g.rect((s - size) / 2, (s - size) / 2, size, size);
      g.fill(); g.restore();
      g.strokeStyle = `hsla(${hue},40%,70%,0.25)`; g.lineWidth = s / 200;
      g.beginPath(); g.arc(s / 2, s / 2, size * 0.95, 0, TAU); g.stroke();
    },
  };
  let grainTile = null;
  function noiseTile() {
    if (grainTile) return grainTile;
    grainTile = document.createElement('canvas'); grainTile.width = grainTile.height = 192;
    const g = grainTile.getContext('2d'), image = g.createImageData(192, 192), random = seededRandom(7);
    for (let index = 0; index < image.data.length; index += 4) {
      const value = Math.floor(random() * 256);
      image.data[index] = image.data[index + 1] = image.data[index + 2] = value; image.data[index + 3] = 255;
    }
    g.putImageData(image, 0, 0);
    return grainTile;
  }

  /* Voices: D major pentatonic, each loop in its own register, quiet, soft attacks.
   * Event times are fractions of the loop's period, so the sound loops with the picture. */
  const VOICES = {
    drift: [{at: 0, type: 'pad', notes: [50, 57], cutoff: 900, level: 0.05}],
    bands: [{at: 0, type: 'swell', freq: 520, q: 1.4, level: 0.05}],
    sweep: [62, 66, 69].map((note, index) => ({at: index / 3, type: 'pluck', note, level: 0.05, decay: 1.4, cutoff: 2200})),
    grain: Array.from({length: 8}, (_, index) => ({at: index / 8 + 0.03 * (index % 3), type: 'tick', freq: 3800 + 400 * (index % 4), level: 0.02})),
    tide: [{at: 0, type: 'pad', notes: [45], cutoff: 420, level: 0.06}, {at: 0.5, type: 'swell', freq: 260, q: 0.9, level: 0.03}],
    lattice: [{at: 0, type: 'pluck', note: 74, level: 0.04, decay: 0.9, cutoff: 3000}, {at: 0.5, type: 'pluck', note: 81, level: 0.03, decay: 0.8, cutoff: 3000}],
    orbit: [{at: 0, type: 'bell', note: 78, level: 0.025, decay: 2.2}, {at: 0.62, type: 'bell', note: 76, level: 0.02, decay: 2}],
    bloom: [{at: 0, type: 'pad', notes: [69, 74], cutoff: 1800, level: 0.025}],
    moire: [{at: 0.25, type: 'swell', freq: 2400, q: 7, level: 0.025}],
    aurora: [{at: 0, type: 'pad', notes: [57, 62, 66], cutoff: 1300, level: 0.03}],
    weave: [62, 64, 62, 69].map((note, index) => ({at: index / 4, type: 'pluck', note, level: 0.03, decay: 0.6, cutoff: 1500})),
    pulse: [{at: 0, type: 'breath', note: 38, level: 0.09}],
  };
  // Twelve distinct periods (frames at 24 fps): 2.5 s to 5.25 s.
  const BUILTINS = ['drift', 'bands', 'sweep', 'grain', 'tide', 'lattice', 'orbit', 'bloom', 'moire', 'aurora', 'weave', 'pulse']
    .map((name, index) => ({name, frames: [96, 66, 108, 60, 126, 72, 114, 84, 120, 102, 78, 90][index]}));

  // Separate seeded successor selection from pacing, with logical-clip cooldown.
  function createSuccession(seed) {
    const departed = new Map();
    return {random: seededRandom(seed),
      depart: (id, time) => departed.set(id, time),
      eligible: (id, time) => !departed.has(id) || time - departed.get(id) >= 10};
  }

  const EFFECT_PARAMS = Object.freeze({attackSeconds: 'fx_attack', curve: 'fx_curve', tail: 'fx_tail',
    gainDepth: 'fx_gain', lowpassDepth: 'fx_lowpass', brightnessDepth: 'fx_brightness',
    saturationDepth: 'fx_saturation', blurPx: 'fx_blur'});
  const presenceApi = () => root.SimvltaneaPresence ||
    (typeof module === 'object' && module.exports ? require('./browser.presence.js') : null);
  function effectSettingsFromSearch(search) {
    const params = new URLSearchParams(search), values = {};
    for (const [key, name] of Object.entries(EFFECT_PARAMS)) {
      const value = params.get(name);
      if (value !== null && value.trim() !== '') values[key] = key === 'curve' ? value : Number(value);
    }
    return presenceApi().normalizeSettings(values);
  }
  function effectSettingsSearch(search, settings) {
    const params = new URLSearchParams(search), P = presenceApi(), values = P.normalizeSettings(settings);
    for (const [key, name] of Object.entries(EFFECT_PARAMS)) {
      if (values[key] === P.DEFAULT_SETTINGS[key]) params.delete(name);
      else params.set(name, String(values[key]));
    }
    return params.toString();
  }

  // Re-attempt delay for a deferred loop-mode handoff: one outgoing loop, 1 to 8 s.
  // `quantized.duration` is a rational string ("13/2"); only `seconds` is a number.
  function repairDelayMs(items) {
    const seconds = Math.max(0, ...items.map(item => Number(item?.quantized?.seconds) || 0));
    return Math.min(8000, Math.max(1000, seconds * 1000));
  }
  // The same user intent: an edit changes the seed, family, style or loops; a
  // playback-only publish rebuilds the selection object from the same values.
  function sameIntent(a, b) {
    return Boolean(a && b) && a.seed === b.seed && a.family === b.family && a.style === b.style &&
      a.loops.length === b.loops.length && a.loops.every((value, index) => value === b.loops[index]);
  }

  /* Library fetches, bounded to `limit` at once and ordered by need (issue 166). A clip a panel
   * needs now ("panel") always starts before a spare one fetched for the next shuffle ("spare"),
   * panel jobs keep the order their panels asked in, and a spare starts only while no panel clip
   * is waiting or downloading, so a prefetch never delays a clip a panel is waiting for. A spare
   * still queued is promoted when a panel comes to need the same clip. */
  function createFetchQueue(limit = 2) {
    const queue = [], activeJobs = new Set();
    let active = 0, activePanels = 0, order = 0;
    const rank = job => (job.priority === 'panel' ? 0 : 1);
    function pump() {
      queue.sort((a, b) => rank(a) - rank(b) || a.order - b.order);
      while (active < limit && queue.length) {
        const job = queue[0];
        if (job.priority === 'spare' && activePanels > 0) return;
        queue.shift();
        active++;
        activeJobs.add(job);
        if (job.priority === 'panel') activePanels++;
        job.started = true;
        Promise.resolve().then(job.task).then(job.resolve, job.reject).finally(() => {
          active--;
          activeJobs.delete(job);
          if (job.priority === 'panel') activePanels--;
          pump();
        });
      }
    }
    return {
      run(key, task, priority = 'panel') {
        if (priority !== 'panel' && priority !== 'spare') throw new Error(`unknown fetch priority ${priority}`);
        return new Promise((resolve, reject) => {
          queue.push({key, task, priority, order: order++, resolve, reject, started: false});
          pump();
        });
      },
      // A queued spare becomes a panel job; returns whether one was waiting.
      promote(key) {
        const job = [...queue, ...activeJobs].find(item => item.key === key && item.priority === 'spare');
        if (!job) return false;
        job.priority = 'panel';
        if (job.started) activePanels++;
        job.order = order++;
        pump();
        return true;
      },
      state: () => ({active, activePanels, queued: queue.map(job => ({key: job.key, priority: job.priority}))}),
    };
  }

  // ---- Compositions: a named record of what is playing, carried by a link or a small file ----

  /* A composition is everything needed to bring the same field back on another device: the roll
   * (seed and roll version), hand edits (?mix: family and loops by number), the piece length, the
   * play mode (loop direction, evolve or hold, filters and their settings), the levels (master volume
   * and the muted panels) and a name. No media, paths or tags: the loops are the built-in ones or the
   * public library's, which the opening page already has, or (version 3) clips from the visitor's own
   * folder named only by the SHA-256 of their bytes (own_clips). The link is the canonical query
   * string; the file is the same record as canonical JSON. Both are deterministic: the same record
   * always gives the same bytes. Older links (no ?rv, no levels, no name) read as records with the
   * defaults they always meant. */
  // The written format is docs/COMPOSITION_FORMAT.md. The version is the integer after the slash.
  const COMPOSITION_VERSION = 5;
  const COMPOSITION_FORMAT = `simvltanea.composition/${COMPOSITION_VERSION}`;
  const COMPOSITION_FORMAT_PREFIX = 'simvltanea.composition/';
  /* Every reader returns a current (version 3) record, but a file is written as version 3 only when it
   * names own clips (#239). Every other composition is written as version 2, byte for byte as the #238
   * Studio wrote it, so it still opens in a Studio that predates version 3. */
  const COMPOSITION_V2_FORMAT = `${COMPOSITION_FORMAT_PREFIX}2`;
  const COMPOSITION_V3_FORMAT = `${COMPOSITION_FORMAT_PREFIX}3`;
  const COMPOSITION_V4_FORMAT = `${COMPOSITION_FORMAT_PREFIX}4`;
  /* Version 5 (#287) only when the clocking is seeded, version 4 (#285) only when the record names a play mode,
   * version 3 only for own clips, else version 2. */
  const recordFormat = record => (clockingApi().isSeeded(record.clocking) ? COMPOSITION_FORMAT :
    record.mode ? COMPOSITION_V4_FORMAT : record.own_clips ? COMPOSITION_V3_FORMAT : COMPOSITION_V2_FORMAT);
  // An own clip's fingerprint: the full SHA-256 of its bytes, as 64 lowercase hex digits.
  const FINGERPRINT_PATTERN = /^[0-9a-f]{64}$/;
  const OWN_PATTERN = /^[0-9a-f]{64}(?:\.[0-9a-f]{64}){0,11}$/;
  /* What an omitted field means in a version 1 file, fixed when that version shipped (#186). These are
   * deliberately not the live constants: a later Studio with a new roll version, piece length or filter
   * default must not change what an existing file plays. */
  const COMPOSITION_V1_DEFAULTS = Object.freeze({name: '', roll: 2, mix: null, builtin: false, seconds: 120,
    loop: 'boomerang', evolve: true, filters: true, volume: 70, muted_panels: Object.freeze([]), interaction: 0,
    filter_settings: Object.freeze({attackSeconds: 1.2, curve: 'linear', tail: .12, gainDepth: 1, lowpassDepth: 1,
      brightnessDepth: 1, saturationDepth: 1, blurPx: 2})});
  // The version 1 limits, fixed likewise: the longest piece and each filter setting's range.
  const COMPOSITION_V1_LIMITS = Object.freeze({seconds: 600, interaction: 100, filter_settings: Object.freeze({attackSeconds: [.1, 5],
    tail: [.05, .5], gainDepth: [0, 1], lowpassDepth: [0, 1], brightnessDepth: [0, 1], saturationDepth: [0, 1], blurPx: [0, 2]})});
  const COMPOSITION_NAME_MAX = 80, DEFAULT_VOLUME = 70, MAX_PANELS = 12;
  const COMPOSITION_FILE_MAX_BYTES = 64 * 1024;
  // Version 2 (#238) adds `clocking`; every other field means what it meant in version 1.
  // Version 3 (#239) adds `own_clips`, written last and only when the composition plays own clips.
  // Version 4 (#285) adds `mode`, the play mode that chooses the library's clips, written only when one is named.
  const COMPOSITION_KEYS = ['format', 'name', 'seed', 'roll', 'mix', 'builtin', 'seconds', 'loop', 'evolve',
    'filters', 'filter_settings', 'volume', 'muted_panels', 'interaction', 'clocking', 'own_clips', 'mode'];
  const COMPOSITION_V3_KEYS = COMPOSITION_KEYS.filter(key => key !== 'mode');
  const COMPOSITION_V2_KEYS = COMPOSITION_V3_KEYS.filter(key => key !== 'own_clips');
  const COMPOSITION_V1_KEYS = COMPOSITION_V2_KEYS.filter(key => key !== 'clocking');
  /* How strongly the panels listen to each other (browser.mix.js): 0, off, by default. The file
   * leaves the field out at 0, so every record made before it existed keeps its exact bytes and a
   * composition without interaction still opens in a Studio that predates it. */
  const mixApi = () => root.SimvltaneaMix ||
    (typeof module === 'object' && module.exports ? require('./browser.mix.js') : null);
  /* Clocking (browser.clocking.js): the panels' rates and phases as ratios of a master clock. null, off,
   * by default; the file leaves the field out then, so an unclocked composition reads as it always did. */
  const clockingApi = () => root.SimvltaneaClocking ||
    (typeof module === 'object' && module.exports ? require('./browser.clocking.js') : null);
  const MIX_PATTERN = /^([sa])(\d{1,4}(?:\.\d{1,4}){0,11})$/;

  // A name is one line of at most 80 characters; control characters and runs of spaces become one space.
  function compositionName(value) {
    if (typeof value !== 'string') return '';
    const text = value.normalize('NFC').replace(/[\u0000-\u001f\u007f-\u009f\u2028\u2029]/g, ' ')
      .replace(/\s+/g, ' ').trim();
    return Array.from(text).slice(0, COMPOSITION_NAME_MAX).join('').trim();
  }
  // A ?mix value naming distinct loops, or null.
  function cleanMix(value) {
    const match = MIX_PATTERN.exec(typeof value === 'string' ? value : '');
    if (!match) return null;
    const loops = match[2].split('.').map(Number);
    return new Set(loops).size === loops.length ? `${match[1]}${loops.join('.')}` : null;
  }
  // ?mute=1.3: panel numbers from one, ascending and distinct; anything malformed means none.
  function parseMuted(value) {
    if (typeof value !== 'string' || !/^\d{1,2}(?:\.\d{1,2}){0,11}$/.test(value)) return [];
    const panels = value.split('.').map(Number);
    if (panels.some(panel => panel < 1 || panel > MAX_PANELS) || new Set(panels).size !== panels.length) return [];
    return panels.sort((a, b) => a - b);
  }
  function parseVolume(value) {
    return typeof value === 'string' && /^\d{1,3}$/.test(value) && Number(value) <= 100 ? Number(value) : DEFAULT_VOLUME;
  }
  /* The ?mix a composition of own clips writes: the family's initial and the panels numbered from 0,
   * one per clip. It carries the family and the panel count; the clips are named by own_clips. */
  function ownMix(familyInitial, count) {
    return `${familyInitial}${Array.from({length: count}, (_, index) => index).join('.')}`;
  }
  // ?own: one fingerprint per panel, distinct, matching a ?mix that numbers them from 0; else null.
  function parseOwnClips(value, mix) {
    if (typeof value !== 'string' || !OWN_PATTERN.test(value) || !mix) return null;
    const clips = value.split('.');
    if (new Set(clips).size !== clips.length || mix !== ownMix(mix[0], clips.length)) return null;
    return clips;
  }
  function defaultComposition() {
    return {format: COMPOSITION_FORMAT, name: '', seed: null, roll: ROLL_VERSION, mix: null, builtin: false,
      seconds: DEFAULT_SECONDS, loop: 'boomerang', evolve: true, filters: true,
      filter_settings: {...presenceApi().DEFAULT_SETTINGS}, volume: DEFAULT_VOLUME, muted_panels: [],
      interaction: mixApi().INTERACTION_DEFAULT, clocking: null, own_clips: null, mode: null};
  }
  // The filter settings in their fixed key order, normalized into the presence bounds.
  function orderedSettings(settings) {
    const values = presenceApi().normalizeSettings(settings);
    return Object.fromEntries(Object.keys(EFFECT_PARAMS).map(key => [key, values[key]]));
  }

  /* Read a page address (any version) as a composition record. It never throws: every value the
   * page itself would ignore is read as its default, exactly as the page plays that link. */
  function compositionFromSearch(search) {
    const params = new URLSearchParams(search || ''), record = defaultComposition();
    record.name = compositionName(params.get('name') || '');
    record.seed = parseSeed(search);
    record.roll = parseRollVersion(search);
    record.mix = cleanMix(params.get('mix'));
    record.builtin = params.get('gen') === '1';
    record.seconds = compositionFrames(search) / FPS;
    record.loop = params.get('loop') === 'forward' ? 'forward' : 'boomerang';
    record.evolve = params.get('evolve') !== '0';
    record.filters = params.get('fx') !== '0';
    record.filter_settings = orderedSettings(effectSettingsFromSearch(search));
    record.volume = parseVolume(params.get('vol'));
    // The page drops mutes beyond the panel count; a link with hand edits names that count.
    const panels = record.mix ? record.mix.split('.').length : MAX_PANELS;
    record.muted_panels = parseMuted(params.get('mute')).filter(panel => panel <= panels);
    record.interaction = mixApi().parseInteraction(params.get('listen'));
    record.clocking = clockingApi().clockingFromSearch(search, record.mix ? panels : MAX_PANELS);
    // ?own (#239): own clips by fingerprint. The page ignores it beside ?gen=1, so the record does too.
    record.own_clips = record.builtin ? null : parseOwnClips(params.get('own'), record.mix);
    // ?mode (#285): a play mode for the public library. The page ignores it beside ?gen=1 or own clips.
    record.mode = record.builtin || record.own_clips ? null : parseMode(search);
    return record;
  }

  /* The canonical link query for a record: a fixed parameter order and defaults left out, so equal
   * records give equal links. ?rv=2 follows ?seed (a link without it replays a version 1 roll). */
  function compositionSearch(input) {
    const record = normalizeComposition(input, {seedOptional: true}), params = new URLSearchParams();
    if (record.seed !== null) {
      params.set('seed', String(record.seed));
      if (record.roll >= 2) params.set('rv', String(record.roll));
    }
    if (record.mix) params.set('mix', record.mix);
    if (record.own_clips) params.set('own', record.own_clips.join('.'));
    if (record.builtin) params.set('gen', '1');
    if (record.mode) params.set('mode', record.mode);
    if (record.seconds !== DEFAULT_SECONDS) params.set('seconds', String(record.seconds));
    if (record.loop !== 'boomerang') params.set('loop', record.loop);
    if (!record.evolve) params.set('evolve', '0');
    if (!record.filters) params.set('fx', '0');
    for (const [key, value] of new URLSearchParams(effectSettingsSearch('', record.filter_settings))) params.set(key, value);
    if (record.volume !== DEFAULT_VOLUME) params.set('vol', String(record.volume));
    if (record.muted_panels.length) params.set('mute', record.muted_panels.join('.'));
    if (record.interaction !== mixApi().INTERACTION_DEFAULT) params.set('listen', String(record.interaction));
    for (const [key, value] of clockingApi().clockingSearchEntries(record.clocking)) params.set(key, value);
    if (record.name) params.set('name', record.name);
    return params.toString();
  }

  const compositionFailure = message => { throw new Error(`This composition cannot be opened: ${message}.`); };
  /* The format version a record declares: the integer after simvltanea.composition/. Anything else is
   * refused here, with a reason, before any field is read. */
  function compositionVersion(input) {
    const fail = compositionFailure;
    if (!input || typeof input !== 'object' || Array.isArray(input)) fail('it is not a composition record');
    const format = input.format;
    if (typeof format !== 'string' || !format.startsWith(COMPOSITION_FORMAT_PREFIX)) fail('it is not a SIMVLTANEA composition');
    const match = /^simvltanea\.composition\/([1-9]\d{0,5})$/.exec(format);
    if (!match) fail(`unknown format ${JSON.stringify(format).slice(0, 60)}`);
    const version = Number(match[1]);
    if (version > COMPOSITION_VERSION) fail(`it was made by a newer Studio (${format})`);
    return version;
  }
  /* Strict validation of a record (from a file, the saved list or a starting point), whatever version
   * wrote it: each version has its own reader, which validates that version's fields and brings the
   * record up to the current version. A version 2 would add a reader for 2 and keep this one for 1,
   * changed only to return the version 2 shape. The result is always a current record. */
  function normalizeComposition(input, options = {}) {
    return COMPOSITION_READERS[compositionVersion(input)](input, options);
  }
  /* The fields versions 1 and 2 share, read the version 1 way: missing optional fields take
   * COMPOSITION_V1_DEFAULTS; anything present must be exactly right, and fields outside `keys` are refused.
   * The result is a current (version 2) record, unclocked. */
  function readCompositionFields(input, keys, {seedOptional = false} = {}) {
    const fail = compositionFailure;
    const unknown = Object.keys(input).filter(key => !keys.includes(key)).sort();
    if (unknown.length) fail(`unknown field ${unknown.map(key => JSON.stringify(key).slice(0, 40)).join(', ')}`);
    const V1 = COMPOSITION_V1_DEFAULTS;
    const record = {format: COMPOSITION_FORMAT, name: V1.name, seed: null, roll: V1.roll, mix: V1.mix,
      builtin: V1.builtin, seconds: V1.seconds, loop: V1.loop, evolve: V1.evolve, filters: V1.filters,
      filter_settings: {...V1.filter_settings}, volume: V1.volume, muted_panels: [], interaction: V1.interaction,
      clocking: null, own_clips: null, mode: null};
    const has = key => Object.prototype.hasOwnProperty.call(input, key);
    if (has('name')) {
      if (typeof input.name !== 'string') fail('the name must be text');
      record.name = compositionName(input.name);
      if (record.name !== input.name) fail('the name must be one line of at most 80 characters');
    }
    // Only a link may lack a seed (it then plays a fresh roll); a saved composition always names one.
    if (!(seedOptional && (!has('seed') || input.seed === null)) &&
        (!has('seed') || !Number.isInteger(input.seed) || input.seed < 0 || input.seed > 0xffffffff)) {
      fail('the seed must be a whole number from 0 to 4294967295');
    }
    record.seed = has('seed') ? input.seed : null;
    if (has('roll')) {
      if (input.roll !== 1 && input.roll !== 2) fail('the roll version must be 1 or 2');
      record.roll = input.roll;
    }
    if (has('mix') && input.mix !== null) {
      if (cleanMix(input.mix) !== input.mix) fail('the panels must be a family letter and distinct loop numbers, like s3.7.1');
      record.mix = input.mix;
    }
    const flag = (key, label) => {
      if (!has(key)) return;
      if (typeof input[key] !== 'boolean') fail(`${label} must be true or false`);
      record[key] = input[key];
    };
    flag('builtin', 'builtin');
    flag('evolve', 'evolve');
    flag('filters', 'filters');
    if (has('seconds')) {
      if (!Number.isInteger(input.seconds) || input.seconds < 1 || input.seconds > COMPOSITION_V1_LIMITS.seconds) {
        fail(`the length must be a whole number of seconds from 1 to ${COMPOSITION_V1_LIMITS.seconds}`);
      }
      record.seconds = input.seconds;
    }
    if (has('loop')) {
      if (input.loop !== 'boomerang' && input.loop !== 'forward') fail('the loop direction must be boomerang or forward');
      record.loop = input.loop;
    }
    if (has('filter_settings')) {
      const settings = input.filter_settings;
      if (!settings || typeof settings !== 'object' || Array.isArray(settings)) fail('the filter settings must be a record');
      // Own keys only: a name such as "toString" or "__proto__" is not a filter setting.
      for (const key of Object.keys(settings)) if (!Object.prototype.hasOwnProperty.call(EFFECT_PARAMS, key)) fail(`unknown filter setting ${JSON.stringify(key).slice(0, 40)}`);
      for (const key of Object.keys(EFFECT_PARAMS)) {
        if (!(key in settings)) continue;
        const value = settings[key];
        const [low, high] = COMPOSITION_V1_LIMITS.filter_settings[key] || [];
        if (key === 'curve' ? value !== 'linear' && value !== 'smooth' :
          !Number.isFinite(value) || value < low || value > high) {
          fail(`the filter setting ${key} is out of range`);
        }
      }
      record.filter_settings = orderedSettings({...V1.filter_settings, ...settings});
    }
    if (has('volume')) {
      if (!Number.isInteger(input.volume) || input.volume < 0 || input.volume > 100) fail('the volume must be a whole number from 0 to 100');
      record.volume = input.volume;
    }
    if (has('muted_panels')) {
      const panels = input.muted_panels;
      if (!Array.isArray(panels) || panels.length > MAX_PANELS || panels.some(panel => !Number.isInteger(panel)) ||
          parseMuted(panels.join('.')).join('.') !== panels.join('.')) {
        fail('the muted panels must be distinct panel numbers from 1 to 12, in ascending order');
      }
      if (record.mix && panels.some(panel => panel > record.mix.split('.').length)) fail('a muted panel is beyond the panel count');
      record.muted_panels = panels.slice();
    }
    if (has('interaction')) {
      if (!Number.isInteger(input.interaction) || input.interaction < 0 || input.interaction > COMPOSITION_V1_LIMITS.interaction) {
        fail(`the interaction must be a whole number from 0 to ${COMPOSITION_V1_LIMITS.interaction}`);
      }
      record.interaction = input.interaction;
    }
    return record;
  }
  // Version 1 (#186): the first file version. It has no clocking, so it reads as unclocked.
  function readCompositionV1(input, options = {}) {
    return readCompositionFields(input, COMPOSITION_V1_KEYS, options);
  }
  /* Version 2 (#238): version 1 and `clocking`. An omitted clocking, or one whose mode is off, is null.
   * Clocking is checked against the composition's panel count when `mix` names it, else every count to 12. */
  function readCompositionV2(input, options = {}, keys = COMPOSITION_V2_KEYS) {
    const record = readCompositionFields(input, keys, options);
    // null, like an omitted clocking, is no clocking: an in-memory record carries it so.
    if (Object.prototype.hasOwnProperty.call(input, 'clocking') && input.clocking !== null) {
      try {
        // Seeded phases and drift (and drift_max) exist from version 5 (#287); earlier versions refuse them.
        record.clocking = clockingApi().normalizeClocking(input.clocking,
          record.mix ? record.mix.split('.').length : MAX_PANELS, {seeded: Boolean(options.seededClocking)});
      } catch (error) {
        if (error instanceof clockingApi().ClockingError) compositionFailure(error.message);
        throw error;
      }
    }
    return record;
  }

  /* Version 3 (#239): every version 2 field with the same meaning and defaults, plus own_clips. Omitted
   * or null, the composition plays the built-in or public loops, exactly as version 2. Present, it names
   * the clips of the visitor's own folder, panel by panel, by the SHA-256 of their bytes; ?mix then
   * carries only the family and the panel count, numbering the panels from 0. */
  function readCompositionV3(input, options = {}, keys = COMPOSITION_V3_KEYS) {
    const fail = compositionFailure;
    const record = readCompositionV2(input, options, keys);
    const clips = Object.prototype.hasOwnProperty.call(input, 'own_clips') ? input.own_clips : null;
    if (clips === null) return record;
    if (!Array.isArray(clips) || !clips.length || clips.length > MAX_PANELS ||
        clips.some(clip => typeof clip !== 'string' || !FINGERPRINT_PATTERN.test(clip)) || new Set(clips).size !== clips.length) {
      fail('the own clips must be 1 to 12 distinct fingerprints of 64 hex digits');
    }
    if (!record.mix || record.mix !== ownMix(record.mix[0], clips.length)) {
      fail('the panels of own clips must be numbered from 0, one per clip, like s0.1.2');
    }
    if (record.builtin) fail('a composition of own clips cannot play the built-in loops');
    record.own_clips = clips.slice();
    return record;
  }

  /* Version 4 (#285): every version 3 field with the same meaning and defaults, plus mode. Omitted or null, the
   * clips are rolled as before; present, the name of a play mode (browser.play.js MODES), which chooses the public
   * library's clips. The built-in loops and own clips have no play mode. */
  function readCompositionV4(input, options = {}) {
    const fail = compositionFailure;
    const record = readCompositionV3(input, options, COMPOSITION_KEYS);
    const mode = Object.prototype.hasOwnProperty.call(input, 'mode') ? input.mode : null;
    if (mode === null) return record;
    if (typeof mode !== 'string') fail('the play mode must be text');
    if (!playApi().MODES.includes(mode)) fail(`unknown play mode ${JSON.stringify(mode).slice(0, 40)}`);
    if (record.builtin) fail('the built-in loops have no play mode');
    if (record.own_clips) fail('a composition of own clips has no play mode');
    record.mode = mode;
    return record;
  }

  /* Version 5 (#287): every version 4 field with the same meaning and defaults; its clocking may be seeded:
   * `seeded` phases, `seeded` drift and drift_max, drawn from the composition's seed when the clocks are set. */
  function readCompositionV5(input, options = {}) {
    return readCompositionV4(input, {...options, seededClocking: true});
  }

  const COMPOSITION_READERS = Object.freeze({1: readCompositionV1, 2: readCompositionV2, 3: readCompositionV3,
    4: readCompositionV4, 5: readCompositionV5});

  /* The canonical file bytes: fixed key order, two-space indentation and a final newline. interaction at
   * 0, clocking when off, own_clips and mode when null are left out, so a record that does not use them keeps
   * the bytes an earlier Studio gave it; the format is the version that holds the record (recordFormat). */
  function compositionFile(input) {
    const record = normalizeComposition(input);
    const keys = COMPOSITION_KEYS.filter(key => (key !== 'interaction' || record.interaction !== COMPOSITION_V1_DEFAULTS.interaction) &&
      (key !== 'clocking' || record.clocking !== null) && (key !== 'own_clips' || record.own_clips) &&
      (key !== 'mode' || record.mode));
    return `${JSON.stringify(Object.fromEntries(keys.map(key => [key, key === 'format' ? recordFormat(record) : record[key]])), null, 2)}\n`;
  }
  function parseCompositionFile(text) {
    if (typeof text !== 'string') throw new Error('This composition cannot be opened: it is not text.');
    if (text.length > COMPOSITION_FILE_MAX_BYTES) throw new Error('This composition cannot be opened: the file is too large.');
    let data;
    try { data = JSON.parse(text); } catch (error) { throw new Error('This composition cannot be opened: it is not valid JSON.'); }
    return normalizeComposition(data);
  }
  // Whether a JSON text claims to be a composition (any version), so a dropped file goes to the right reader.
  function isCompositionText(text) {
    try {
      const data = JSON.parse(text);
      return Boolean(data) && typeof data === 'object' && typeof data.format === 'string' &&
        data.format.startsWith(COMPOSITION_FORMAT_PREFIX);
    } catch (error) { return false; }
  }
  // A download name from the composition's name: lowercase ASCII words joined by hyphens.
  function compositionFileName(name) {
    const slug = compositionName(name).normalize('NFKD').replace(/[\u0300-\u036f]/g, '').toLowerCase().replace(/[^a-z0-9]+/g, '-')
      .replace(/^-+|-+$/g, '').slice(0, 60).replace(/-+$/g, '');
    return `${slug || 'composition'}.simvltanea.json`;
  }

  /* Compositions saved in this browser, by name. Storage may be missing or refuse (private windows,
   * blocked site data): the shelf then keeps them for this visit only. Entries that do not validate
   * are left out, never repaired. A name saved again replaces the earlier entry. */
  const SHELF_KEY = 'simvltanea.compositions/1', SHELF_MAX = 200;
  function createCompositionShelf(storage) {
    let memory = [], memoryOnly = !storage;
    const read = () => {
      let raw = null;
      if (memoryOnly) return memory.slice();
      try { raw = storage.getItem(SHELF_KEY); } catch (error) { memoryOnly = true; return memory.slice(); }
      if (raw === null) return memory.slice();
      let list;
      try { list = JSON.parse(raw); } catch (error) { return memory.slice(); }
      if (!Array.isArray(list)) return memory.slice();
      const out = [];
      for (const entry of list) {
        try {
          const record = normalizeComposition(entry);
          if (record.name && !out.some(item => item.name === record.name)) out.push(record);
        } catch (error) { /* left out */ }
      }
      memory = out.slice();                     // the last good read stays if storage later refuses
      return out;
    };
    const write = list => {
      memory = list.slice();
      const text = JSON.stringify(list.map(record => JSON.parse(compositionFile(record))));
      if (memoryOnly) return false;
      try { storage.setItem(SHELF_KEY, text); return true; } catch (error) { memoryOnly = true; return false; }
    };
    const sorted = list => list.slice().sort((a, b) => (a.name < b.name ? -1 : a.name > b.name ? 1 : 0));
    return {
      list: () => sorted(read()),
      get: name => read().find(record => record.name === name) || null,
      // Returns whether the browser kept it (false: kept for this visit only).
      save(input) {
        const record = normalizeComposition(input);
        if (!record.name) throw new Error('A composition needs a name to be saved.');
        const list = read().filter(item => item.name !== record.name);
        list.push(record);
        if (list.length > SHELF_MAX) throw new Error(`At most ${SHELF_MAX} compositions can be saved in this browser.`);
        return write(sorted(list));
      },
      remove(name) { return write(read().filter(item => item.name !== name)); },
    };
  }

  // ---- Own library: a folder or files read in this browser, never uploaded ---------------

  /* A person's own clips become a library like the published one, but every byte stays on the
   * device. Choosing a folder or files lists the candidates (localCandidates), names each by a
   * digest of its relative path, size and modification time (localClipId), probes its picture
   * once for a thumbnail and a duration, and builds a manifest (localManifest) whose clips then
   * roll, load on demand and play exactly as library clips do. The same files always give the
   * same manifest bytes (localManifestText), whatever order the browser lists them in. */
  const LOCAL_SCHEMA = 'simvltanea.local-library/1';
  const LOCAL_MAX_CLIPS = 5000, LOCAL_MAX_BYTES = 1024 * MIB, LOCAL_MAX_SIDE = 8192, LOCAL_MAX_SECONDS = 6 * 3600;
  const LOCAL_NAME_MAX = 120;
  const LOCAL_SKIP_KEYS = ['hidden', 'other', 'empty', 'large', 'repeated', 'extra', 'deep', 'unread'];
  // How far a chosen folder is read: folders nested at most LOCAL_WALK_DEPTH deep are taken, and at most
  // LOCAL_WALK_ENTRIES files are listed. Files past either cap are still counted (by name, never opened),
  // up to LOCAL_WALK_NAMES names in all; a folder larger than that is said to be read only in part.
  const LOCAL_WALK_DEPTH = 16, LOCAL_WALK_ENTRIES = LOCAL_MAX_CLIPS * 4, LOCAL_WALK_NAMES = LOCAL_MAX_CLIPS * 40;
  const LOCAL_WALK_HARD_DEPTH = 64;
  const byCodePoint = (a, b) => (a < b ? -1 : a > b ? 1 : 0);

  // Forward slashes, no leading ./ or /, no empty segments: the same file has one spelling on every system.
  function localPath(value) {
    return String(value || '').replace(/\\/g, '/').split('/').filter(part => part && part !== '.').join('/');
  }
  function localName(value) {
    const text = String(value || '').replace(/[\u0000-\u001f\u007f]+/g, ' ').replace(/\s+/g, ' ').trim();
    return Array.from(text).slice(0, LOCAL_NAME_MAX).join('') || 'Your clips';
  }
  const localExtension = path => {
    const match = /\.([^./]+)$/.exec(path);
    return match ? match[1].toLowerCase() : '';
  };
  // Hidden files and folders (.DS_Store, ._clip.mov, .Trash) and macOS archive debris are never clips.
  const hiddenPath = path => path.split('/').some(part => part.startsWith('.') || part === '__MACOSX');

  /* The video files among `entries` ({path, size, lastModified, type?}), sorted by path in code-point
   * order (never the locale's), each path once, at most LOCAL_MAX_CLIPS. `skipped` counts what was
   * left out and why. `strip` drops the chosen folder's own name from the front of every path, so a
   * folder read through an <input> and the same folder read through a directory handle agree. `cut`
   * (from localWalk) adds the files a folder walk counted past its caps, and whether it stopped early. */
  function localCandidates(entries, {strip = false, cut = null} = {}) {
    const skipped = Object.fromEntries(LOCAL_SKIP_KEYS.map(key => [key, 0]));
    if (cut) {
      skipped.deep = cut.deep; skipped.unread = cut.unread;
      if (cut.unfinished) skipped.unfinished = true;
    }
    const rows = [];
    for (const entry of Array.from(entries || [])) {
      let path = localPath(entry && entry.path);
      if (strip && path.includes('/')) path = path.slice(path.indexOf('/') + 1);
      const size = entry ? entry.size : undefined;
      const lastModified = entry && Number.isSafeInteger(entry.lastModified) ? entry.lastModified : 0;
      if (!path || hiddenPath(path)) { skipped.hidden += 1; continue; }
      if (!Object.prototype.hasOwnProperty.call(EXTENSION_TYPES, localExtension(path))) { skipped.other += 1; continue; }
      if (!Number.isSafeInteger(size) || size < 1) { skipped.empty += 1; continue; }
      if (size > LOCAL_MAX_BYTES) { skipped.large += 1; continue; }
      rows.push({path, size, lastModified, type: typeof entry.type === 'string' ? entry.type : '', source: entry});
    }
    rows.sort((a, b) => byCodePoint(a.path, b.path) || a.size - b.size || a.lastModified - b.lastModified);
    const files = [];
    for (const row of rows) {
      if (files.length && files[files.length - 1].path === row.path) { skipped.repeated += 1; continue; }
      files.push(row);
    }
    if (files.length > LOCAL_MAX_CLIPS) { skipped.extra = files.length - LOCAL_MAX_CLIPS; files.length = LOCAL_MAX_CLIPS; }
    return {files, skipped};
  }

  // What the visitor is told about files that were not taken, or '' when every file was a clip.
  function localSkippedText(skipped) {
    const parts = [];
    const add = (count, text) => { if (count) parts.push(`${count} ${text}`); };
    add(skipped.other, skipped.other === 1 ? 'file is not a video' : 'files are not videos');
    add(skipped.hidden, skipped.hidden === 1 ? 'hidden file was skipped' : 'hidden files were skipped');
    add(skipped.empty, skipped.empty === 1 ? 'file is empty' : 'files are empty');
    add(skipped.large, `${skipped.large === 1 ? 'file is' : 'files are'} over ${formatMiB(LOCAL_MAX_BYTES)}`);
    add(skipped.repeated, skipped.repeated === 1 ? 'file was listed twice' : 'files were listed twice');
    add(skipped.extra, `${skipped.extra === 1 ? 'file is' : 'files are'} beyond the first ${LOCAL_MAX_CLIPS}`);
    add(skipped.deep, `${skipped.deep === 1 ? 'file is' : 'files are'} in folders nested more than ${LOCAL_WALK_DEPTH} deep`);
    add(skipped.unread, `${skipped.unread === 1 ? 'file is' : 'files are'} beyond the first ${LOCAL_WALK_ENTRIES} in the folder`);
    if (skipped.unfinished) parts.push(`the folder holds more than ${LOCAL_WALK_NAMES} entries and was read only in part`);
    return parts.length ? `${parts.join('; ')}.` : '';
  }
  // How many files were left out, for the one-line summary (the in-part flag is not a file).
  const localSkippedCount = skipped => LOCAL_SKIP_KEYS.reduce((sum, key) => sum + (skipped[key] || 0), 0);

  /* What a folder walk counts past its caps: files in folders nested too deep (`deep`), files past
   * the listing cap (`unread`), and whether it stopped before the end (`unfinished`). */
  function localWalk({depth = LOCAL_WALK_DEPTH, entries = LOCAL_WALK_ENTRIES, names = LOCAL_WALK_NAMES,
    hardDepth = LOCAL_WALK_HARD_DEPTH} = {}) {
    return {limits: {depth, entries, names, hardDepth}, seen: 0, deep: 0, unread: 0, unfinished: false};
  }
  // One name met by a walk: false once the walk must stop. Hidden names are listed only while files are.
  function walkName(cut) {
    cut.seen += 1;
    if (cut.seen > cut.limits.names) cut.unfinished = true;
    return !cut.unfinished;
  }
  // Where a file at `depth` goes: listed ('take'), or counted past a cap ('deep' or 'unread').
  function walkPlace(cut, out, depth) {
    if (depth > cut.limits.depth) return 'deep';
    return out.length >= cut.limits.entries ? 'unread' : 'take';
  }
  const hiddenName = name => name.startsWith('.') || name === '__MACOSX';

  /* The files of a directory handle, recursively, with paths relative to it, in code-point order.
   * Hidden entries are listed by name only (to be counted and skipped); only video files are opened.
   * Files past the depth or listing caps are counted in `cut`, never silently dropped. */
  async function walkDirectory(handle, prefix = '', out = [], depth = 0, cut = localWalk()) {
    if (cut.unfinished) return out;
    if (depth > cut.limits.hardDepth) { cut.unfinished = true; return out; }
    const children = [];
    for await (const [name, child] of handle.entries()) children.push([name, child]);
    children.sort(([a], [b]) => byCodePoint(a, b));
    for (const [name, child] of children) {
      if (!walkName(cut)) return out;
      const path = `${prefix}${name}`;
      if (child.kind === 'directory') {
        if (!hiddenName(name)) await walkDirectory(child, `${path}/`, out, depth + 1, cut);
        else if (walkPlace(cut, out, depth) === 'take') out.push({path});
        continue;
      }
      const place = walkPlace(cut, out, depth);
      if (place !== 'take') { if (!hiddenName(name)) cut[place] += 1; continue; }
      if (hiddenName(name)) { out.push({path}); continue; }
      if (!Object.prototype.hasOwnProperty.call(EXTENSION_TYPES, extensionOf(name))) { out.push({path, size: 1}); continue; }
      try {
        const file = await child.getFile();
        out.push({path, size: file.size, lastModified: file.lastModified, type: file.type, file});
      } catch (error) { out.push({path, size: 0}); }
    }
    return out;
  }
  // The entries of a dropped folder (DataTransfer webkitGetAsEntry, in every current browser), counted
  // past the caps the same way.
  async function walkEntry(entry, prefix = '', out = [], depth = 0, cut = localWalk()) {
    if (!entry || cut.unfinished) return out;
    if (depth > cut.limits.hardDepth) { cut.unfinished = true; return out; }
    if (!walkName(cut)) return out;
    const path = `${prefix}${entry.name}`;
    // The top entry is the dropped folder itself, at depth 0; its files are at depth 1.
    const place = walkPlace(cut, out, Math.max(0, depth - 1));
    if (hiddenName(entry.name)) { if (place === 'take') out.push({path}); return out; }
    if (entry.isFile) {
      if (place !== 'take') { cut[place] += 1; return out; }
      const file = await new Promise(resolve => entry.file(resolve, () => resolve(null)));
      out.push(file ? {path, size: file.size, lastModified: file.lastModified, type: file.type, file} : {path, size: 0});
      return out;
    }
    const reader = entry.createReader(), children = [];
    for (;;) {
      const batch = await new Promise(resolve => reader.readEntries(resolve, () => resolve([])));
      if (!batch.length) break;
      children.push(...batch);
    }
    children.sort((a, b) => byCodePoint(a.name, b.name));
    for (const child of children) await walkEntry(child, `${path}/`, out, depth + 1, cut);
    return out;
  }

  /* A clip's id: the first 12 hex digits of SHA-256 over its relative path, size and modification
   * time. It needs no read of the media, so a large folder lists at once, and it stays the same
   * from visit to visit, which lets remembered thumbnails and durations be found again. */
  async function localClipId(file, subtle = (typeof crypto === 'object' && crypto ? crypto.subtle : null)) {
    if (!subtle) throw new Error('This page needs HTTPS or localhost to read your clips.');
    const text = `${LOCAL_SCHEMA}\n${localPath(file.path)}\n${file.size}\n${file.lastModified || 0}`;
    const digest = await subtle.digest('SHA-256', new TextEncoder().encode(text));
    return Array.from(new Uint8Array(digest), value => value.toString(16).padStart(2, '0')).join('').slice(0, 12);
  }

  /* The manifest of a chosen library from its probed files. Each entry of `probed` is either
   * {id, path, size, width, height, duration} for a clip whose picture decoded, or {path, refusal}.
   * Clips and refusals are sorted by path; durations are floored to whole frames at 24 fps, so the
   * manifest is the same bytes for the same files. A clip shorter than a quarter second, too large
   * or with a repeated id is refused with the reason, never padded or duplicated. */
  function localManifest(name, probed) {
    const clips = [], refused = [], ids = new Set();
    const rows = Array.from(probed || []).map(row => ({...row, path: localPath(row && row.path)}))
      .sort((a, b) => byCodePoint(a.path, b.path));
    for (const row of rows) {
      const refuse = reason => refused.push({path: row.path, reason});
      if (typeof row.refusal === 'string') { refuse(row.refusal); continue; }
      const {id, size, width, height, duration} = row;
      if (typeof id !== 'string' || !/^[0-9a-f]{12}$/.test(id) || ids.has(id)) { refuse('its name repeats another clip'); continue; }
      const whole = (value, max) => Number.isSafeInteger(value) && value >= 1 && value <= max;
      if (!whole(width, LOCAL_MAX_SIDE) || !whole(height, LOCAL_MAX_SIDE)) { refuse('its picture size is out of range'); continue; }
      if (!whole(size, LOCAL_MAX_BYTES)) { refuse(`it is over ${formatMiB(LOCAL_MAX_BYTES)}`); continue; }
      let quantized = null;
      try { quantized = quantizeDuration(duration, FPS); } catch (_) { /* refused below */ }
      if (!quantized || quantized.frames < MIN_FRAMES) {
        refuse(`it lasts under ${(MIN_FRAMES / FPS).toFixed(2)} s`); continue;
      }
      if (quantized.seconds > LOCAL_MAX_SECONDS) { refuse('it lasts over six hours'); continue; }
      ids.add(id);
      clips.push({id, path: row.path, bytes: size, width, height,
        orientation: height > width ? 'portrait' : 'landscape', frames: quantized.frames,
        duration: quantized.duration, duration_seconds: quantized.seconds});
    }
    return {schema: LOCAL_SCHEMA, name: localName(name), fps: FPS, clips, refused};
  }
  const localManifestText = manifest => `${JSON.stringify(manifest, null, 2)}\n`;

  /* The clips of a local manifest in the shape the library roll uses, or null when it is not one.
   * Local clips carry no tags, so the roll varies them by orientation alone. */
  function localLibraryClips(manifest) {
    if (!manifest || typeof manifest !== 'object' || manifest.schema !== LOCAL_SCHEMA || manifest.fps !== FPS) return null;
    if (!Array.isArray(manifest.clips) || !manifest.clips.length || manifest.clips.length > LOCAL_MAX_CLIPS) return null;
    const ids = new Set();
    const clips = [];
    for (const clip of manifest.clips) {
      if (!clip || typeof clip !== 'object' || typeof clip.id !== 'string' || !/^[0-9a-f]{12}$/.test(clip.id) ||
          ids.has(clip.id) || typeof clip.path !== 'string' || !clip.path) return null;
      const whole = (value, max) => Number.isSafeInteger(value) && value >= 1 && value <= max;
      if (!whole(clip.width, LOCAL_MAX_SIDE) || !whole(clip.height, LOCAL_MAX_SIDE) || !whole(clip.bytes, LOCAL_MAX_BYTES) ||
          clip.orientation !== (clip.height > clip.width ? 'portrait' : 'landscape') ||
          !whole(clip.frames, LOCAL_MAX_SECONDS * FPS) || clip.frames < MIN_FRAMES ||
          clip.duration_seconds !== clip.frames / FPS) return null;
      ids.add(clip.id);
      clips.push({id: clip.id, path: clip.path, bytes: clip.bytes, width: clip.width, height: clip.height,
        orientation: clip.orientation, duration_seconds: clip.duration_seconds, look: null, mood: [], local: true});
    }
    return clips;
  }

  // A duration as a person reads it: 0:07, 1:05, 1:02:03 (whole seconds, rounded down).
  function formatClock(seconds) {
    const whole = Math.max(0, Math.floor(Number.isFinite(seconds) ? seconds : 0));
    const h = Math.floor(whole / 3600), m = Math.floor((whole % 3600) / 60), s = whole % 60;
    const two = value => String(value).padStart(2, '0');
    return h ? `${h}:${two(m)}:${two(s)}` : `${m}:${two(s)}`;
  }

  /* How this browser can remember a chosen library, and the plain words that say so. `handles`:
   * the page can keep the folder or files themselves (Chrome and Edge) and reopen them, after the
   * browser's own permission question. `list`: only what was chosen and its thumbnails and
   * durations can be kept (Safari and Firefox), so the folder is chosen again next time. `none`:
   * this browser keeps no site data at all. */
  function localMemory({handles = false, storage = true} = {}) {
    if (!storage) {
      return {mode: 'none', text: 'This browser keeps no site data here (for example in a private window), so ' +
        'next time choose your folder again. It is still read only on this device.'};
    }
    if (handles) {
      return {mode: 'handles', text: 'This browser can reopen your choice next time. It may ask once for permission to ' +
        'read it again; choose to allow on every visit to skip that question.'};
    }
    return {mode: 'list', text: 'This browser does not let a web page reopen a folder or files on its own (Safari and ' +
      'Firefox work this way). Next time, choose the same folder again: its thumbnails and durations are remembered, so ' +
      'it opens quickly.'};
  }

  /* The starting points (simvltanea.starting-points/1, staged as starting-points.json) that resolve
   * against the library on this page: each one's panels must name, by pool number, exactly the public
   * clips it records, so a changed library hides a point instead of playing other clips. Every point
   * must also be a valid composition of the library (not the built-in loops). Malformed input gives []. */
  const STARTING_POINTS_FORMAT = 'simvltanea.starting-points/1';
  const SLUG_PATTERN = /^[a-z0-9]+(?:-[a-z0-9]+)*$/;
  function startingPoints(data, clips) {
    if (!data || typeof data !== 'object' || data.format !== STARTING_POINTS_FORMAT || !Array.isArray(data.points) ||
        !Array.isArray(clips)) return [];
    const text = value => typeof value === 'string' && value.length > 0 && value.length <= 300 && value.trim() === value &&
      !/[\u0000-\u001f\u007f-\u009f\u2028\u2029]/.test(value);
    const out = [], slugs = new Set();
    for (const point of data.points) {
      if (!point || typeof point !== 'object' || typeof point.slug !== 'string' || !SLUG_PATTERN.test(point.slug) ||
          slugs.has(point.slug) || !text(point.relationship) || !text(point.description) || !Array.isArray(point.clips)) continue;
      let record;
      try { record = normalizeComposition(point.composition); } catch (error) { continue; }
      if (!record.name || !record.mix || record.builtin || record.own_clips) continue;
      const loops = record.mix.slice(1).split('.').map(Number);
      if (loops.length !== point.clips.length ||
          loops.some((index, at) => !clips[index] || clips[index].id !== point.clips[at])) continue;
      slugs.add(point.slug);
      out.push({slug: point.slug, name: record.name, relationship: point.relationship,
        description: point.description, record});
    }
    return out;
  }

  const api = {
    LOCAL_SCHEMA, LOCAL_MAX_CLIPS, LOCAL_MAX_BYTES, localPath, localName, localCandidates, localSkippedText, localClipId,
    LOCAL_WALK_DEPTH, LOCAL_WALK_ENTRIES, LOCAL_WALK_NAMES, localWalk, walkDirectory, walkEntry, localSkippedCount,
    localManifest, localManifestText, localLibraryClips, formatClock, localMemory,
    COMPOSITION_FORMAT, COMPOSITION_VERSION, COMPOSITION_V2_FORMAT, COMPOSITION_V3_FORMAT, COMPOSITION_V4_FORMAT, COMPOSITION_V1_DEFAULTS, COMPOSITION_V1_LIMITS,
    COMPOSITION_KEYS, compositionVersion, ownMix,
    compositionName, compositionFromSearch, compositionSearch, normalizeComposition,
    compositionFile, parseCompositionFile, isCompositionText, compositionFileName, createCompositionShelf,
    STARTING_POINTS_FORMAT, startingPoints,
    repairDelayMs, sameIntent,
    FPS, DEFAULT_SECONDS, DEFAULT_PANELS, MAX_TOTAL_BYTES, MIN_FRAMES, MAX_SPANS_PER_TRACK, OWN_FAMILY,
    quantizeDuration, admitSize, countVerdict, spanVerdict, nearestCount, familyLabel, oneLine, sniffContainer,
    playbackQueries, blobType, mediaSuffix, compositionFrames, formatMiB, seededRandom, parseSeed, createSuccession,
    rollComposition, seedStyle, formatMix, parseMix, stripsPreset, loopGain, audioStream,
    ROLL_VERSION, rollCounts, parseRollVersion, parseMode, modeLoops, rollLibraryMode, playableFamilies, PLAY_FAMILY_COUNTS,
    libraryClips, chooseClips, rollLibrary, LIBRARY_CACHE, createFetchQueue,
    effectSettingsFromSearch, effectSettingsSearch,
    codecAdvice, clipFailure, clipFailureNotice, libraryFailureNotice, loadingText, earlySelection,
    BUILTINS: BUILTINS.map(item => ({name: item.name, frames: item.frames})),
  };
  if (typeof module === 'object' && module.exports) module.exports = api;
  root.SimvltaneaStudio = api;
  if (typeof document === 'undefined' || !document.querySelector('#studio')) return;
  // support.js has already explained a browser that lacks what the page needs; start nothing behind it.
  if (root.SimvltaneaSupport && root.SimvltaneaSupport.ok === false) return;

  // ---- Page controller -----------------------------------------------------


  const svg = body => `<svg viewBox="0 0 24 24" aria-hidden="true" focusable="false">${body}</svg>`;
  const ICONS = {
    strips: svg('<rect x="3.5" y="4" width="4.2" height="16" rx="1"/><rect x="9.9" y="4" width="4.2" height="16" rx="1"/><rect x="16.3" y="4" width="4.2" height="16" rx="1"/>'),
    authored: svg('<rect x="3.5" y="4" width="9" height="16" rx="1"/><rect x="14.5" y="4" width="6" height="7" rx="1"/><rect x="14.5" y="13" width="6" height="7" rx="1"/>'),
    file: svg('<path d="M7 3.5h7l4 4V20a.5.5 0 0 1-.5.5h-10A.5.5 0 0 1 7 20z"/><path d="M14 3.5V8h4"/><path d="M10 13h5M10 16h5"/>'),
  };
  const $ = selector => document.querySelector(selector);
  const studio = $('#studio'), stage = $('#stage');
  const ui = {
    frame: $('#frame'), preview: $('#preview'), ghost: $('#ghost'), bar: $('#bar'), play: $('#play'), start: $('#start'),
    corner: $('#corner'), activity: $('#activity'), effects: $('#effects'), loopMode: $('#loop-mode'),
    filterTune: $('#filter-tune'), filterDialog: $('#filter-settings'),
    shuffle: $('#shuffle'), fewer: $('#fewer'), more: $('#more'), panels: $('#panel-count'),
    families: $('#families'), speaker: $('#speaker'), volume: $('#volume'), panelVolume: $('#panel-volume'), add: $('#add'), files: $('#files'),
    fullscreen: $('#fullscreen'), help: $('#help'), about: $('#about'), toast: $('#toast'), announcer: $('#announcer'), exportButton: $('#export'),
    welcome: $('#welcome'), welcomePlay: $('#welcome-play'), welcomeOwn: $('#welcome-own'), welcomeClose: $('#welcome-close'),
    compositions: $('#compositions-open'), compositionDialog: $('#compositions'),
    library: $('#library-open'), libraryDialog: $('#library'),
    clockingOpen: $('#clocking-open'), clockingDialog: $('#clocking-settings'), cycles: $('#cycles'),
    safety: $('#safety'), calm: $('#calm'), safetyOk: $('#safety-ok'), aboutCalm: $('#about-calm'),
    loading: $('#loading'), loadingText: $('#loading-text'), loadingFill: $('#loading-fill'),
    trouble: $('#trouble'), troubleText: $('#trouble-text'), troubleRetry: $('#trouble-retry'),
    ownWait: $('#own-wait'), ownWaitText: $('#own-wait-text'), ownWaitPick: $('#own-wait-pick'),
  };
  const search = root.location ? root.location.search : '';
  const frames = compositionFrames(search);
  let loopMode = new URLSearchParams(search).get('loop') === 'forward' ? 'forward' : 'boomerang';
  let evolving = new URLSearchParams(search).get('evolve') !== '0';
  /* A composition of own clips (?own, #239) waits for the folder that holds them. Until a folder is
   * chosen the address keeps naming it and the page plays as it would without it; choosing a folder
   * then finds its clips by fingerprint (findOwnClips) and plays them in their panels. */
  const linkedComposition = compositionFromSearch(search);
  let pendingOwn = linkedComposition.own_clips ? linkedComposition : null;
  // What the last opening of own clips found: {clips, found, missing}, or null.
  let ownOpened = null;
  let manualPopulation = new URLSearchParams(search).has('mix') && !pendingOwn;
  /* A play mode (?mode, #285) chooses the public library's clips in place of the roll's tag-guided choice: the
   * clips its schedule opens with for the seed, family, panel count and piece length (browser.play.js, held to
   * Python's play engine). It applies to the public library only; the built-in loops and your own clips roll as
   * before. Without ?mode nothing here runs and every roll is what it always was. */
  const playMode = linkedComposition.mode;
  const modeParam = new URLSearchParams(search).get('mode');
  let modeNoticeShown = false;
  /* Panels that listen to each other (browser.mix.js): 0, the default, leaves every panel on its own;
   * above 0 a panel yields when another peaks, by up to 12 dB at 100. ?listen carries it on the link. */
  let interaction = mixApi().parseInteraction(new URLSearchParams(search).get('listen'));
  const ducker = mixApi().createDucker();
  let lastDucking = [];
  /* Clocking (browser.clocking.js): null, off, plays every loop at rate 1 from where its clip starts, as the
   * Studio always has. With a clocking, each panel plays at its rate, and its clock starts `offset` seconds
   * in when the clocks are set (the first frame every panel shows, and every change of the clocking). A clip
   * that comes into a panel later joins that panel's clock where it stands. The link carries it. */
  // Read against the link's own panel count, as the composition reader does: a list entry past the last panel
  // is not refused here when the file reader accepts it.
  let clocking = linkedComposition.clocking;
  let clockEpoch = null, clockToken = 0, cyclesShown = false, cyclesDrawnAt = -1;
  // The seed the running clock was drawn from: seeded clocking starts a new clock when the seed changes (#287).
  let clockSeed = null;
  const clockAligned = new WeakMap();
  /* Calm mode: the calmer default for a visitor whose system asks for reduced motion. It starts held,
   * makes no automatic changes or moving territory, bypasses the filters, softens every cut into a long
   * crossfade and holds flashing to one flash a second (browser.safety.js). ?calm=1 or ?calm=0, then the
   * visitor's own choice in this browser, override the system setting. */
  const reducedQuery = root.matchMedia ? matchMedia('(prefers-reduced-motion: reduce)') : null;
  const CALM_KEY = 'simvltanea.calm', SAFETY_NOTICE_KEY = 'simvltanea.safety-notice';
  const storedChoice = key => { try { return root.localStorage ? localStorage.getItem(key) : null; } catch (error) { return null; } };
  const storeChoice = (key, value) => { try { if (root.localStorage) localStorage.setItem(key, value); } catch (error) { /* private mode */ } };
  const calmParam = new URLSearchParams(search).get('calm');
  const calmChoice = () => (calmParam === '1' || calmParam === '0' ? calmParam : storedChoice(CALM_KEY));
  let calm = calmChoice() === '1' || (calmChoice() !== '0' && Boolean(reducedQuery?.matches));
  let filtersEnabled = !calm && new URLSearchParams(search).get('fx') !== '0';
  let filtersBeforeCalm = new URLSearchParams(search).get('fx') !== '0';
  let effectSettings = effectSettingsFromSearch(search);
  const IDLE_MS = 3000, TOAST_MS = 4200, ANNOUNCE_MS = 120;
  const fadeMs = () => (calm ? 0 : 220);
  const compiler = () => root.SimvltaneaCompiler;
  const runtime = () => root.compositionRuntime;
  const hex = buffer => Array.from(new Uint8Array(buffer), value => value.toString(16).padStart(2, '0')).join('');
  const delay = ms => new Promise(resolve => setTimeout(resolve, ms));
  const until = (test, limit = 20000) => new Promise((resolve, reject) => {
    const began = performance.now();
    (function poll() {
      if (test()) resolve();
      else if (performance.now() - began > limit) reject(new Error('The player did not settle'));
      else setTimeout(poll, 30);
    })();
  });

  const layout = {bundle: null, families: {}, own: null, loading: true, failure: null};
  // The loops on offer: the twelve built-ins until the visitor adds their own.
  const builtins = BUILTINS.map((item, index) => ({...item, index, ready: null, quantized: quantizeDuration(item.frames / FPS)}));
  const own = [];
  /* Library mode: library/manifest.json beside the page lists published clips, which replace the
   * built-ins. Only the clips a roll uses are fetched; a small LRU keeps recent ones for rerolls. */
  const library = {active: false, clips: [], items: [], broken: new Set(), stalled: new Set(), failedAssets: new Set(), cache: new Map(), inflight: new Map(),
    requested: 0, next: null, prefetch: [], probe: null, local: null,
    // The public manifest's clips and count as loaded at start (null until then): a folder of your own replaces
    // `clips`, not these, and offline pruning leaves `publicClips` filtered while `publicCount` stays published.
    publicClips: null, publicCount: null,
    // Why each skipped clip failed (by id), and the bytes expected and received for each fetch in flight.
    failures: new Map(), expected: new Map(), received: new Map()};
  const digests = new WeakMap();
  const sound = {unlocked: false, muted: false, volume: parseVolume(new URLSearchParams(search).get('vol')) / 100, mixer: null};
  // The composition's name, carried in ?name so a shared link keeps it.
  let compositionTitle = compositionName(new URLSearchParams(search).get('name') || '');
  let selection = null, session = null, exportFailure = null, waiting = [], launches = 0, hold = calm, paused = false;
  let lastRefusals = [], busy = 0, recordMode = 'pending', builtinRecording = null, previewClock = null;
  const liveVoices = new Map();
  let liveVoiceClock = null;
  // Which counts a seed's roll draws from: a link without ?rv keeps its original roll (see ROLL_VERSION).
  let rollVersion = parseRollVersion(search);
  // The version of a roll that has been drawn but not yet accepted: rollVersion (what the URL names) only
  // changes once that roll is on screen, so a refused shuffle leaves the previous composition's link intact.
  let pendingRollVersion = null;
  let ecosystem = new root.SimvltaneaEcosystem.Engine({seed: parseSeed(search) ?? 1});
  let succession = createSuccession(parseSeed(search) ?? 1), pendingSelection = false;
  const residentModels = new WeakMap(), residents = [];
  let ecologicalRequest = null, lastSpaceTime = -1;
  let previousLogicalIds = new Set(), currentLogicalIds = new Set();
  // Viewer safety: measures the composed picture, holds flashing under the threshold, softens cuts.
  const guard = root.SimvltaneaSafety ? new root.SimvltaneaSafety.StageGuard(ui.frame,
    {layers: [stage, ui.preview], calm, onChange: () => renderSafety()}) : null;
  const live = root.compositionRuntime = new root.SimvltaneaLive.Session(stage, {
    crossfadeSec: 1.2, cutSeconds: requested => (guard ? guard.cutSeconds(requested) : requested),
    effects: filtersEnabled, reducedMotion: calm, effectSettings,
    onAudioNode: attachLiveVoice,
    onDeckAudio: attachDeckVoice,
    onDeckUnload: detachLiveVoice,
    onError: () => toast('That loop could not start. The current picture keeps playing.'),
  });

  live.clock.subscribe(ecologyTick);

  const usingLibrary = () => library.active && !own.length;
  const filtersAvailable = () => !calm && (recordMode !== 'canvas' || own.length > 0 || library.active);
  const pool = () => (own.length ? own : library.active ? library.items : builtins);
  // How many loops a roll may use: the library's clips minus any that failed to load.
  const available = () => (usingLibrary() ? library.items.length - library.broken.size : pool().length);
  const familyCounts = () => Object.fromEntries(Object.entries(layout.families).map(([name, family]) => [name, family.counts]));
  const allowedCounts = counts => counts.filter(count => count <= live.maxForeground);
  function boundedSelection(value) {
    if (!value) return value;
    const fits = family => (layout.families[family]?.counts || []).filter(count =>
      count <= value.loops.length && count <= available());
    const family = fits(value.family).length ? value.family : 'strips';
    const count = nearestCount(fits(family), Math.min(value.loops.length, live.maxForeground));
    if (count === null) return null;
    return family === value.family && count === value.loops.length ? value :
      {...value, family, panels: count, loops: value.loops.slice(0, count),
        retained: new Map([...(value.retained || [])].filter(([slot]) => slot < count))};
  }

  // ---- Toast, idle chrome, about ------------------------------------------------

  let toastTimer = null;
  function toast(text) {
    clearTimeout(toastTimer);
    // The toast is itself a polite status: a change it reports is not spoken a second time.
    clearTimeout(announceTimer); announceTimer = null;
    if (ui.announcer) ui.announcer.textContent = '';
    ui.toast.textContent = text;
    ui.toast.classList.add('on');
    toastTimer = setTimeout(() => ui.toast.classList.remove('on'), TOAST_MS);
  }

  /* Loading line: while a launch waits for library clips, a small line above the controls counts the
   * panel clips that are ready and the bytes received. It appears only once a wait outlasts
   * LOADING_DELAY_MS, so a fast network never sees it. */
  const LOADING_DELAY_MS = 400, LOADING_TICK_MS = 200;
  const loading = {items: null, since: 0, timer: null};
  function loadingState(items) {
    let received = 0, bytes = 0;
    for (const item of items) {
      if (item.sha256) { received += item.size; bytes += item.size; continue; }
      const expected = library.expected.get(item.name) ?? (item.clip.bytes || 0);
      bytes += expected;
      received += Math.min(library.received.get(item.name) || 0, expected);
    }
    return {ready: items.filter(item => item.sha256).length, total: items.length, received, bytes};
  }
  function renderLoading() {
    const items = loading.items;
    const show = Boolean(items) && performance.now() - loading.since >= LOADING_DELAY_MS;
    if (show) {
      const state = loadingState(items);
      ui.loadingText.textContent = loadingText(state);
      ui.loadingFill.style.width = `${state.bytes ? Math.round(100 * Math.min(state.received, state.bytes) / state.bytes) : 0}%`;
    }
    if (ui.loading.hidden === show) ui.loading.hidden = !show;
    studio.classList.toggle('loading-shown', show);
  }
  function startLoading(items) {
    loading.items = items;
    loading.since = performance.now();
    clearInterval(loading.timer);
    loading.timer = setInterval(renderLoading, LOADING_TICK_MS);
    renderLoading();
  }
  // Stops the line for these items (or for any, without an argument); a newer wait keeps its own.
  function stopLoading(items = null) {
    if (items && loading.items !== items) return;
    loading.items = null;
    clearInterval(loading.timer); loading.timer = null;
    renderLoading();
  }

  /* A failure that leaves nothing to play: one plain explanation with a way to try again. Every control
   * around it would act on nothing, so they are set aside (inert): Tab and a screen reader find only the
   * panel, whichever way the page is laid out. The live regions stay, so the panel is still announced. */
  function showTrouble(text, retry = true) {
    ui.troubleText.textContent = text;
    ui.troubleRetry.hidden = !retry;
    if (!ui.about.hidden) setAbout(false);       // About would otherwise cover the explanation and its retry
    for (const node of studio.children) {
      if (node !== ui.trouble && !node.matches('[aria-live]')) node.inert = true;
    }
    ui.trouble.hidden = false;
    if (retry) ui.troubleRetry.focus();
  }
  ui.troubleRetry.addEventListener('click', () => root.location.reload());

  /* A change the visitor makes that shows no toast (play, pause, shuffle, panels, layout, hold, filters, sound,
   * loop direction, a panel's clip) is said politely through a visually hidden status. The region is emptied
   * first, so the same words said twice are heard twice; a toast in the same moment speaks instead. */
  let announceTimer = null;
  function announce(text) {
    if (!ui.announcer) return;
    clearTimeout(announceTimer);
    ui.announcer.textContent = '';
    announceTimer = setTimeout(() => { announceTimer = null; ui.announcer.textContent = text; }, ANNOUNCE_MS);
  }

  let idleTimer = null;
  function wake() {
    studio.classList.remove('idle');
    clearTimeout(idleTimer);
    idleTimer = setTimeout(() => {
      const active = document.activeElement;
      const focused = active && active !== document.body && (ui.bar.contains(active) || ui.corner.contains(active));
      const exporting = document.querySelector('#export-settings')?.open;
      if (!focused && ui.about.hidden && !ui.filterDialog.open && !ui.compositionDialog.open && !ui.clockingDialog.open &&
        !exporting && !hold && ui.welcome.hidden) studio.classList.add('idle');
    }, IDLE_MS);
  }
  for (const type of ['pointermove', 'pointerdown', 'keydown', 'focusin']) document.addEventListener(type, wake, true);

  /* Opened from the keyboard, closing returns focus to whatever had it before (the ? button when that was
   * pressed). Opened by a pointer, focus is released as before, so the controls still fade for mouse users. */
  let aboutOpener = null, aboutByKey = false;
  function setAbout(open, byKey = false) {
    const inside = ui.about.contains(document.activeElement);
    if (open && ui.about.hidden) {
      aboutByKey = byKey;
      aboutOpener = document.activeElement !== document.body ? document.activeElement : null;
    }
    ui.about.hidden = !open;
    ui.help.setAttribute('aria-expanded', String(open));
    if (open) ui.about.focus();
    else if (inside && aboutByKey) {
      const back = aboutOpener && aboutOpener.isConnected && !aboutOpener.closest('[hidden]') ? aboutOpener : ui.help;
      back.focus();
    }
    if (!open) aboutOpener = null;
    wake();
  }
  // A click with no pointer (detail 0) is Enter or Space on the focused button.
  ui.help.addEventListener('click', event => setAbout(ui.about.hidden, event.detail === 0));
  ui.about.addEventListener('click', () => setAbout(false));

  /* First visit: one line saying what this is, the controls that matter, and a way to the visitor's own
   * videos. It sits over the already-playing field and keeps the controls from fading until the visitor
   * acts: its buttons, Esc, a press anywhere else, a control key or adding files dismiss it, and a
   * dismissal is remembered on this device (?welcome=1 shows it again). Storage that is unavailable
   * only means the card shows on every visit. */
  const WELCOME_KEY = 'simvltanea.welcome';
  const welcomeSeen = () => { try { return root.localStorage.getItem(WELCOME_KEY) === 'seen'; } catch (error) { return false; } };
  ui.welcome.hidden = welcomeSeen() && new URLSearchParams(search).get('welcome') !== '1';
  // .welcoming hides the central play button the card would cover; .noticed means the flashing notice shares
  // the first-screen column, so short screens drop the card's key list to keep both clear of the control bar.
  // .snug and .cramped are the measured backstop, in two steps. Whenever the column overflows the room the
  // docked controls leave (a wrapped bar, a wider system font), both cards first tighten (.snug: smaller
  // type and spacing, as on a short landscape screen) and keep everything they say; only if the column
  // still overflows does the card drop its key list, gesture list and note (.cramped) so they fit whole.
  // It is judged from the full card every time, so the same room always gives the same layout.
  function fitFirstScreen() {
    const column = $('#first-screen');
    studio.classList.remove('snug', 'cramped');
    if (!column || ui.welcome.hidden) return;
    const overflows = () => column.scrollHeight > column.clientHeight;
    if (!overflows()) return;
    studio.classList.add('snug');
    if (overflows()) studio.classList.add('cramped');
  }
  function renderFirstScreen() {
    studio.classList.toggle('welcoming', !ui.welcome.hidden);
    studio.classList.toggle('noticed', Boolean(ui.safety && !ui.safety.hidden));
    fitFirstScreen();
  }
  renderFirstScreen();
  function dismissWelcome(focusTarget = ui.play) {
    if (ui.welcome.hidden) return;
    const inside = ui.welcome.contains(document.activeElement);
    ui.welcome.hidden = true;
    renderFirstScreen();
    try { root.localStorage.setItem(WELCOME_KEY, 'seen'); } catch (error) { /* remembered for this page only */ }
    if (inside) focusTarget.focus();
    wake();
  }
  ui.welcomeClose.addEventListener('click', () => dismissWelcome());
  ui.welcomeOwn.addEventListener('click', () => { dismissWelcome(ui.add); ui.files.click(); });
  // Registered before the first-gesture handler, which may stop a first Space from reaching later listeners.
  window.addEventListener('pointerdown', event => {
    if (!ui.welcome.contains(event.target)) dismissWelcome();
  }, true);
  const WELCOME_KEEPS = new Set(['Tab', 'Shift', 'Control', 'Alt', 'Meta', 'CapsLock', 'Escape', '?']);
  window.addEventListener('keydown', event => {
    if (ui.welcome.hidden || WELCOME_KEEPS.has(event.key) || event.ctrlKey || event.metaKey || event.altKey) return;
    if (event.target.closest && event.target.closest('#welcome, #about, #filter-settings')) return;
    dismissWelcome();
  }, true);

  // ---- Sound: gated until the first gesture, then each loop's own audio -----------

  const soundState = () => (!sound.unlocked ? 'locked' : sound.muted ? 'off' : 'on');
  const wantSound = () => soundState() === 'on';
  const SPEAKER_LABELS = {locked: 'Tap for sound', on: 'Mute', off: 'Unmute'};
  function renderSound() {
    const state = soundState();
    studio.dataset.sound = state;
    ui.speaker.setAttribute('aria-label', SPEAKER_LABELS[state]);
    ui.speaker.setAttribute('aria-pressed', String(state === 'off'));
    ui.volume.value = String(Math.round(sound.volume * 100));
  }

  // The canvas fallback shares the same persistent, protected master bus.
  function mixer(context) {
    if (sound.mixer && sound.mixer.context === context) return sound.mixer;
    const bus = root.SimvltaneaLiveAudio.createMasterBus(context, {enabled: wantSound(), volume: sound.volume});
    sound.mixer = {context, input: bus.input, volume: bus.volume};
    return sound.mixer;
  }
  function applyVolume() {
    const mix = sound.mixer;
    if (mix && mix.context.state !== 'closed') {
      const now = mix.context.currentTime, param = mix.volume.gain;
      param.cancelScheduledValues(now); param.setValueAtTime(param.value, now);
      param.linearRampToValueAtTime(wantSound() ? sound.volume : 0, now + 0.18);
    }
    const r = runtime();
    if (r) r.setSound({enabled: wantSound(), volume: sound.volume});
  }
  // A video element is unmuted only after the gesture and only while the speaker is on.
  function guardMute(media) {
    if (!media || media.tagName !== 'VIDEO') return;
    if (!media.dataset.guarded) {
      media.dataset.guarded = '1';
      media.addEventListener('volumechange', () => { if (!media.muted && !wantSound()) media.muted = true; });
    }
    if (!wantSound()) media.muted = true;
  }

  function promoteAudioPlan(current = session) {
    if (!current || !sound.unlocked) return;
    const {plan, bySha} = current;
    Object.assign(plan, {plan_version: 2, engine_version: '1.1.0', audio: {
      mode: 'spatial_loops', master_volume: '1', spatial_panning: true,
      per_loop: Object.fromEntries(plan.tracks.map(track => [track.id,
        {gain: loopGain(plan.tracks.length), mute_on_hold: true}]))}});
    plan.sources.forEach(source => {
      source.audio_stream = bySha.get(source.sha256)?.audioStream || null;
    });
    current.sound = true;
  }
  function unlock() {
    if (sound.unlocked) {
      const r = runtime();
      if (r.audio.context && r.audio.context.state !== 'running') {
        r.unlock().then(applyVolume).catch(() => toast('Tap the speaker to resume sound.'));
        return true;
      }
      return false;
    }
    sound.unlocked = true;
    renderSound();
    applyVolume();
    // Create/resume on the gesture stack; media nodes and simulation keep running.
    runtime().unlock().then(() => { promoteAudioPlan(); applyVolume(); }).catch(() => {
      sound.unlocked = false; renderSound(); applyVolume();
      toast('Tap the speaker to enable sound.');
    });
    if (recordMode === 'canvas') fallbackAudio();
    return true;
  }
  function toggleSound() {
    if (unlock()) { announce('Sound on.'); return; }
    sound.muted = !sound.muted;
    renderSound();
    applyVolume();
    if (recordMode === 'canvas') fallbackAudio();
    announce(sound.muted ? 'Sound off.' : 'Sound on.');
  }
  ui.speaker.addEventListener('click', toggleSound);
  ui.volume.addEventListener('input', () => {
    sound.volume = Number(ui.volume.value) / 100;
    if (sound.unlocked && sound.muted && sound.volume > 0) { sound.muted = false; renderSound(); }
    applyVolume();
  });
  ui.volume.addEventListener('change', () => writeLevels());

  const voiceNoise = new WeakMap();
  function noiseBuffer(context) {
    if (!voiceNoise.has(context)) {
      const buffer = context.createBuffer(1, context.sampleRate * 2, context.sampleRate), data = buffer.getChannelData(0);
      const random = seededRandom(11);
      for (let index = 0; index < data.length; index++) data[index] = random() * 2 - 1;
      voiceNoise.set(context, buffer);
    }
    return voiceNoise.get(context);
  }
  const hz = note => 440 * 2 ** ((note - 69) / 12);

  // Schedule one voice event at context time `when`; every envelope starts and ends at zero.
  function sing(context, out, event, when, period) {
    const env = context.createGain(), param = env.gain;
    param.setValueAtTime(0, when);
    env.connect(out);
    const stop = [];
    const osc = (type, frequency, detune = 0) => {
      const node = context.createOscillator(); node.type = type; node.frequency.value = frequency; node.detune.value = detune;
      stop.push(node); return node;
    };
    const filter = (type, frequency, q = 0.7) => {
      const node = context.createBiquadFilter(); node.type = type; node.frequency.value = frequency; node.Q.value = q;
      return node;
    };
    let end;
    if (event.type === 'pad') {
      const length = period * 1.3, low = filter('lowpass', event.cutoff);
      low.connect(env);
      // Each oscillator joins through its own node of a ladder, so no node sums more than two inputs: the
      // export renders voices offline, where only two-input sums are the same to the last bit every time.
      let open = low;
      for (const note of event.notes) for (const cents of [-5, 5]) {
        const rung = context.createGain(); rung.connect(open); open = rung;
        osc(cents < 0 ? 'triangle' : 'sine', hz(note), cents).connect(rung);
      }
      param.linearRampToValueAtTime(event.level, when + length * 0.35);
      param.setValueAtTime(event.level, when + length * 0.6);
      param.linearRampToValueAtTime(0, when + length);
      end = when + length;
    } else if (event.type === 'breath') {
      const length = period, low = filter('lowpass', 220);
      low.connect(env); osc('sine', hz(event.note)).connect(low); osc('sine', hz(event.note + 12), 3).connect(low);
      param.linearRampToValueAtTime(event.level, when + length * 0.5);
      param.linearRampToValueAtTime(0, when + length);
      end = when + length;
    } else if (event.type === 'swell') {
      const length = period * 0.9, source = context.createBufferSource(), band = filter('bandpass', event.freq, event.q);
      source.buffer = noiseBuffer(context); source.loop = true; source.connect(band); band.connect(env); stop.push(source);
      param.linearRampToValueAtTime(event.level, when + length * 0.55);
      param.linearRampToValueAtTime(0, when + length);
      end = when + length;
    } else if (event.type === 'tick') {
      const source = context.createBufferSource(), band = filter('bandpass', event.freq, 3);
      source.buffer = noiseBuffer(context); source.connect(band); band.connect(env); stop.push(source);
      param.linearRampToValueAtTime(event.level, when + 0.006);
      param.exponentialRampToValueAtTime(0.0001, when + 0.07); param.linearRampToValueAtTime(0, when + 0.08);
      end = when + 0.09;
    } else {
      const low = filter('lowpass', event.cutoff || 2600);
      low.connect(env);
      osc(event.type === 'bell' ? 'sine' : 'triangle', hz(event.note)).connect(low);
      if (event.type === 'bell') { const partial = osc('sine', hz(event.note) * 2.76); const quiet = context.createGain(); quiet.gain.value = 0.25; partial.connect(quiet); quiet.connect(low); }
      param.linearRampToValueAtTime(event.level, when + 0.012);
      param.exponentialRampToValueAtTime(0.0001, when + event.decay); param.linearRampToValueAtTime(0, when + event.decay + 0.02);
      end = when + event.decay + 0.05;
    }
    for (const node of stop) { node.start(when); node.stop(end); }
    // An offline render (the export) runs ahead of this thread, so a disconnect there would land at an arbitrary
    // point of the render; its graph is discarded whole when the render ends.
    if (!(root.OfflineAudioContext && context instanceof root.OfflineAudioContext)) stop[stop.length - 1].onended = () => env.disconnect();
  }

  /* The built-in loops' voices, aligned to each loop's own clock: a loop at rate 1 from offset 0
   * sits at (composition time mod period), so events repeat with the picture. */
  function pumpVoices(clock) {
    if (!clock || !clock.running() || !wantSound()) return;
    const context = clock.context, now = context.currentTime, horizon = now + 0.45;
    const clockOrigin = clock.origin();
    if (clock.generation !== clock.epoch()) {
      clock.generation = clock.epoch();
      for (const voice of clock.voices) voice.until = now - 0.15;
    }
    for (const voice of clock.voices) {
      const period = voice.period, origin = clockOrigin + (voice.offset || 0);
      for (let cycle = Math.floor((voice.until - origin) / period); origin + cycle * period < horizon; cycle++) {
        for (const event of voice.events) {
          const when = origin + (cycle + event.at) * period;
          if (when >= voice.until && when < horizon) sing(context, voice.input, event, Math.max(when, now), period);
        }
      }
      voice.until = horizon;
    }
  }
  setInterval(() => {
    try {
      if (liveVoiceClock && !live.disposed) pumpVoices(liveVoiceClock);
      if (previewClock && previewClock.audio) pumpVoices(previewClock.audio);
    } catch (_) { /* a closed context; the next launch rebuilds the voices */ }
  }, 120);

  // Native analysis remains attached to the resident source. Generated voices
  // instead follow each persistent deck, including both sides of a handoff.
  function attachLiveVoice(node, context) {
    if (!node.audio.analyser) {
      node.audio.analyser = context.createAnalyser(); node.audio.analyser.fftSize = 256;
      node.audio.samples = new Float32Array(256);
      node.audio.source.connect(node.audio.analyser);
    }
    attachDeckVoice(node.active, context);
  }
  function attachDeckVoice(deck, context) {
    if (!deck || !deck.binding || deck.enteredAt === null || !context) return;
    const item = deck.item, old = liveVoices.get(deck);
    if (old && old.item === item && old.binding === deck.binding) {
      refreshVoiceClock(); return;
    }
    if (old) { old.input.disconnect(); liveVoices.delete(deck); }
    if (builtins.includes(item)) {
      const input = context.createGain(); input.connect(deck.binding.filter || deck.binding.pan);
      // A voice made after the panel joined its clock (sound unlocked later) starts on that clock: its
      // period shrinks with the picture's rate, as tickClocks sets it for a voice that already existed.
      const rate = deck.media.playbackRate > 0 ? deck.media.playbackRate : 1;
      liveVoices.set(deck, {item, binding: deck.binding, period: item.quantized.seconds / rate,
        events: VOICES[item.name], input, until: context.currentTime - 0.15,
        offset: live.clock.simTime - deck.media.currentTime / rate});
    }
    refreshVoiceClock();
  }
  function detachLiveVoice(deck) {
    const voice = liveVoices.get(deck);
    if (!voice) return;
    liveVoices.delete(deck); voice.input.disconnect();
    refreshVoiceClock();
  }
  function refreshVoiceClock() {
    if (!live.audio.context) return;
    const decks = new Set([...live.nodes.values()].flatMap(node => node.decks));
    for (const [deck, voice] of liveVoices) if (!decks.has(deck) || deck.item !== voice.item) {
      voice.input.disconnect(); liveVoices.delete(deck);
    }
    // Adding a voice must not replay the lookahead window of its siblings. Only
    // an actual live clock epoch change resets their scheduling horizons.
    if (!liveVoiceClock || liveVoiceClock.context !== live.audio.context) {
      liveVoiceClock = {context: live.audio.context, voices: [], generation: live.generation,
        running: () => live.running, origin: () => live.origin, epoch: () => live.generation};
    }
    liveVoiceClock.voices = [...liveVoices.values()];
    if (session) session.clock = liveVoiceClock;
  }

  // ---- The runtime hook ------------------------------------------------------

  root.__sharedEngineUnavailable =
    'The studio plays every loop with its authored framing; the panel framing sweep is not included.';
  // Export consumers keep the plan's source objects through their asynchronous
  // reads. Their files must survive a later selection without a strong cache.
  const exportedMedia = new WeakMap();
  function exportPlan(current) {
    const plan = structuredClone(current.plan);
    for (const source of plan.sources) {
      const item = current.bySha.get(source.sha256);
      exportedMedia.set(source, {file: item.file, type: item.type, sha256: item.sha256});
    }
    return plan;
  }
  root.compositionIO = {
    maxMediaBytes: MAX_TOTAL_BYTES,
    plan() {
      if (pendingSelection || (!session && !exportFailure))
        return new Promise((resolve, reject) => { waiting.push({resolve, reject}); });
      return exportFailure ? Promise.reject(exportFailure) : Promise.resolve(exportPlan(session));
    },
    async bytes(source) {
      const item = exportedMedia.get(source);
      if (!item) throw new Error(`Missing media: ${source.id}`);
      const buffer = await item.file.arrayBuffer();
      digests.set(buffer, item.sha256);
      return buffer;
    },
    async digest(buffer) {
      return digests.get(buffer) ?? hex(await crypto.subtle.digest('SHA-256', buffer));
    },
    type(source) {
      const item = exportedMedia.get(source);
      return item ? item.type : null;
    },
  };

  // ---- Composition: selection -> plan ----------------------------------------------

  /* {layouts, slice} for the selection. A roll frames strips with its own preset values;
   * the authored family and a visitor's layout file come from their sources unchanged. */
  function arrangement(sel) {
    const C = compiler(), count = sel.loops.length;
    if (sel.family === OWN_FAMILY) return C.layoutFromFile(layout.own.data, count, layout.own.name);
    if (sel.family === 'strips' && sel.style) {
      const preset = stripsPreset(sel.style, C.PRESET_FORMAT);
      return {layouts: C.stripsLayouts(count, preset), slice: C.stripsSlice(count, preset)};
    }
    return C.layoutEntry(layout.bundle, sel.family, count);
  }

  let pendingCompilation = null;
  function compileInput(input) {
    // Keep controls and the currently playing field responsive while resolving the full timeline.
    if (typeof root.Worker !== 'function') return Promise.resolve(compiler().compile(input));
    let worker;
    try { worker = new Worker('compiler.js'); }
    catch (_) { return Promise.resolve(compiler().compile(input)); }
    return new Promise((resolve, reject) => {
      const job = {cancel: () => {
        finish(); reject(new DOMException('Compilation superseded', 'AbortError'));
      }};
      const finish = () => {
        worker.terminate();
        if (pendingCompilation === job) pendingCompilation = null;
      };
      pendingCompilation = job;
      worker.onmessage = ({data}) => {
        finish();
        if (data.error) reject(new Error(data.error)); else resolve(data.plan);
      };
      worker.onerror = event => {
        event.preventDefault(); finish();
        // A browser or host may forbid workers; retain the existing local compiler in that case.
        try { resolve(compiler().compile(input)); } catch (error) { reject(error); }
      };
      worker.postMessage(input);
    });
  }

  // Loop k (k-th panel) plays in cell loop-k; with sound, the plan carries the spatial mix.
  async function compile(sel, items, withSound) {
    const C = compiler();
    const ids = items.map((_, index) => `loop-${index + 1}`);
    const sources = items.map((item, index) => ({id: `source-${index + 1}`,
      path: `media/${item.sha256}.${item.suffix}`, sha256: item.sha256, kind: 'video',
      duration: item.quantized.duration}));
    const entry = arrangement(sel);
    const named = new Set(entry.layouts.portrait.cells.map(cell => cell.loop));
    const layouts = named.size === ids.length && ids.every(id => named.has(id)) ? entry.layouts :
      C.bindLayouts(entry.layouts, ids);
    const input = {sources, frames, fps: FPS, layouts,
      loops: sources.map((source, index) => ({id: ids[index], source: source.id}))};
    if (entry.slice) input.slice = entry.slice;
    const plan = await compileInput(input);
    for (const [index, source] of plan.sources.entries()) {
      source.bytes = items[index].size;
      if (withSound) source.audio_stream = items[index].audioStream || null;
    }
    if (withSound) {
      Object.assign(plan, {plan_version: 2, engine_version: '1.1.0', audio: {mode: 'spatial_loops',
        master_volume: '1', spatial_panning: true,
        per_loop: Object.fromEntries(plan.tracks.map(track => [track.id, {gain: loopGain(items.length), mute_on_hold: true}]))}});
    }
    return plan;
  }

  const selectedItems = (sel = selection, sourcePool = pool()) => (sel ?
    sel.loops.map((index, slot) => sel.retained?.get(slot) || sourcePool[index]).filter(Boolean) : []);
  const itemsReady = items => items.length > 0 && items.every(item => item.sha256);

  function replaceSelectionItem(sel, slot, index) {
    const retained = new Map(sel.retained);
    retained.delete(slot);
    return {...sel, loops: sel.loops.map((old, at) => at === slot ? index : old), retained};
  }

  function residentSelection(requested, items, sourcePool) {
    const retained = new Map();
    const loops = items.map((item, slot) => {
      let index = sourcePool.indexOf(item);
      if (index < 0) index = sourcePool.findIndex(candidate =>
        item.clip && candidate.clip ? item.clip.id === candidate.clip.id :
          Boolean(item.sha256) && item.sha256 === candidate.sha256);
      // A deferred old variant or a resident from the previous source pool
      // remains exact. Never put its bytes into the newly requested pool item.
      if (sourcePool[index] !== item) retained.set(slot, item);
      return index < 0 ? null : index;
    });
    return {...requested, loops, retained};
  }

  /* `exact`: every clip in the panel the selection names, even one on screen in another panel (a composition opened
   * in full after it played in part); a clip that fails to arrive in its new panel is repaired as any other is. */
  function residentAdmission(items, r, exact = false) {
    if (exact) return items.slice();
    const current = items.map((_, index) => r.nodes.get(`loop-${index + 1}`)?.item);
    const residentHashes = new Set([...r.nodes.values()].map(node => node.item?.sha256));
    const wanted = new Set(items.map(item => item.sha256));
    // One panel per clip: a clip found in two panels (an exact placement whose handoff failed) keeps the first.
    const used = new Set();
    const aligned = current.map(item => {
      if (!item || !wanted.has(item.sha256) || used.has(item.sha256)) return null;
      used.add(item.sha256); return item;
    });
    const fresh = items.filter(item => !residentHashes.has(item.sha256));
    // Keep existing ownership even for a permutation or a shrinking shuffle.
    // Moving an occupied source can otherwise leave duplicate residents when
    // its old slot's replacement fails or a later intent cancels retirement.
    items.forEach((item, index) => {
      if (!aligned[index] && fresh.includes(item) && !used.has(item.sha256)) {
        aligned[index] = item; used.add(item.sha256);
      }
    });
    aligned.forEach((item, index) => {
      if (item) return;
      const next = fresh.find(candidate => !used.has(candidate.sha256)) || current[index];
      if (next && !used.has(next.sha256)) { aligned[index] = next; used.add(next.sha256); }
    });
    return aligned.every(Boolean) ? aligned : null;
  }

  /* Compile layout/export metadata, then reconcile residents in place. The live
   * session owns native loops; editing metadata never restarts its global clock. */
  // How long the first composition waits for every panel clip before starting with those that arrived.
  const EARLY_START_MS = 2500;
  const EARLY = Symbol('early');
  async function launch({atLoopBoundary = false, shareMix, repair = null, provisional = false, exact = false,
    duplicateRepair = false, panelRepair = null} = {}) {
    // A playback-only relaunch (resume, an evolve replacement) that lands while an
    // earlier launch still owns the retry budget inherits it; edits clear it.
    if (repair) loopRepair = repair; else repair = loopRepair;
    if (panelRepair) panelRepairBudget = panelRepair; else panelRepair = panelRepairBudget;
    const bounded = boundedSelection(selection);
    if (bounded !== selection) { selection = bounded; renderControls(); }
    const token = ++launches, r = runtime(), requested = selection, sourcePool = pool();
    const items = selectedItems(requested, sourcePool);
    // A roll whose clips are all here needs no loading line; a provisional start keeps the full roll's.
    // An automatic relaunch during a provisional start (evolve) leaves the full roll's line up.
    if (itemsReady(items) && !provisional && !(earlyWait && earlyWait.edits === userEdits)) stopLoading();
    const ownsIntent = () => token === launches && selection === requested && pool() === sourcePool;
    let published = false, attempted = false, settledCohort = null;
    const ownsCohort = value => value && r.revision === value.revision && r.plan === value.plan &&
      r.nodes.size === value.cohort.length && value.cohort.every(({id, node, deck, item, source, url, epoch, residentIdentity}) =>
        r.nodes.get(id) === node && node.item === item && node.source === source &&
        ((node.active === deck && deck.url === url && deck.sourceEpoch === epoch) ||
          // A verified decoder rescue transfers this opaque identity without
          // changing the resident or its bytes. A new admission cannot inherit
          // it, and still has to satisfy the revision and intent fences above.
          (residentIdentity && node.residentIdentity === residentIdentity &&
            node.active?.residentIdentity === residentIdentity)));
    const finish = () => {
      if (token !== launches) return;
      // No newer launch can inherit the budget, so it is spent with this one.
      loopRepair = null; panelRepairBudget = null;
      if (!published && !ownsIntent()) return;
      const previousCurrent = session && r.plan === session.plan && r.nodes.size === session.byTrack.size &&
        [...session.byTrack].every(([id, item]) => r.nodes.get(id)?.active && r.nodes.get(id).item === item);
      // A compiler/admission refusal may leave the previous accepted cohort
      // entirely intact. Restore its metadata, never a superseding user intent.
      if (!published && previousCurrent) {
        pendingRollVersion = null;
        selection = residentSelection(session.selection, [...session.byTrack.values()], sourcePool);
        writeUrl(session.mix);
        renderControls();
      } else if (!published && ownsCohort(settledCohort)) {
        // Even if export compilation fails, describe the actual mixed field.
        if (pendingRollVersion) { rollVersion = pendingRollVersion; pendingRollVersion = null; }
        selection = residentSelection(requested, settledCohort.cohort.map(({item}) => item), sourcePool);
        writeUrl(formatSelectionMix(selection.family, selection.loops));
        renderControls();
      }
      pendingSelection = false;
      if (published || previousCurrent) {
        exportFailure = null;
        waiting.splice(0).forEach(({resolve}) => resolve(exportPlan(session)));
      } else if (attempted) {
        // A prior export remains readable, but it cannot represent a field
        // changed by partial admission whose new metadata did not compile.
        exportFailure = new Error('The current composition is not ready to export. Try another edit.');
        waiting.splice(0).forEach(({reject}) => reject(exportFailure));
      }
      renderPreview(); sync();
      // An open composition dialog was showing "still settling"; its controls follow the settled field.
      if (ui.compositionDialog && ui.compositionDialog.open) renderCompositions();
    };
    pendingSelection = true;
    if (pendingCompilation) pendingCompilation.cancel();
    renderPreview();
    if ((!layout.bundle && !layout.own) || !selection) { finish(); return false; }
    if (!itemsReady(items)) {
      if (sourcePool === builtins && builtinRecording) {
        // Recording is preparation, not a refused edit. Keep this intent and
        // its export waiters pending, just as for a library fetch below.
        await builtinRecording;
        if (!ownsIntent()) return false;
        if (itemsReady(items)) return launch({atLoopBoundary, shareMix, repair, exact});
      } else if (usingLibrary() && items.length) {
        const pending = loadClips(items);
        startLoading(items);
        pending.then(() => stopLoading(items));
        let ok = !session && items.length > 1 ?
          await Promise.race([pending, new Promise(resolve => setTimeout(resolve, EARLY_START_MS, EARLY))]) :
          await pending;
        if (ok === EARLY) {
          if (token !== launches) return false;
          if (pool() !== sourcePool) { finish(); return false; }
          let early = earlySelection(requested, requested.loops.filter(index => sourcePool[index]?.sha256), familyCounts());
          // The deadline is a start checking point, not a second all-or-nothing gate. Keep admitting
          // each completed download while a slow sibling remains outstanding.
          // When the whole batch settles first, its own result decides: a failed batch goes to repairSelection.
          while (!early) {
            const settled = await Promise.race([pending.then(result => ({result})), new Promise(resolve => setTimeout(resolve, 100, null))]);
            if (settled) { ok = settled.result; break; }
            if (token !== launches || pool() !== sourcePool) { finish(); return false; }
            early = earlySelection(requested, requested.loops.filter(index => sourcePool[index]?.sha256), familyCounts());
          }
          if (early) return startEarly(requested, early, pending, sourcePool);
        }
        if (token !== launches) return false;
        // A local import can change pools while this library fetch is pending.
        // Its completed batch owns the next launch, never the partial pool.
        if (pool() !== sourcePool) { finish(); return false; }
        if (ok) return launch({atLoopBoundary, shareMix, repair, exact});
        repairSelection();
      }
      finish();
      return false;
    }
    attempted = true;
    let failureToasted = false;
    try {
      let admission = residentAdmission(items, r, exact), plan;
      while (ownsIntent()) {
        if (!admission) return false;
        plan = await compile(requested, admission, sound.unlocked);
        if (!ownsIntent()) return false;
        // An older handoff can finish while the compiler is working. Recheck
        // ownership before submitting this intent to the serialized runtime.
        const latest = residentAdmission(items, r, exact);
        if (latest && latest.every((item, index) => item === admission[index])) break;
        admission = latest;
      }
      if (!ownsIntent()) return false;
      const reordered = admission.some((item, index) => item !== items[index]);
      r.setSound({enabled: wantSound(), volume: sound.volume});
      const submitted = r.reconcile({plan, items: admission, playing: !hold && !paused, atLoopBoundary});
      const submittedRevision = r.revision;
      const completed = await submitted;
      // Only this request's own deferrals: an earlier request can still record
      // one late, and a failure of this request must not inherit it.
      const deferredSlots = new Set(r.lastDeferral?.revision === submittedRevision ? r.lastDeferral.slots : []);
      if (!ownsIntent()) return false;
      // A deferred panel that never had a resident keeps nothing on screen: the
      // loop-mode repair below only revisits slots holding an old variant, so an
      // empty panel (a slow first load's full roll can leave its last one empty)
      // would stay empty forever. Re-attempt its admission a bounded number of
      // times; this runs before the cohort check, which refuses to publish it.
      if (!completed && deferredSlots.size) {
        const attempts = panelRepair?.attempts ?? EMPTY_PANEL_REPAIR_ATTEMPTS;
        if (attempts > 0) schedulePanelRepair(attempts, admission, deferredSlots);
      }
      const revision = r.revision;
      const cohort = plan.tracks.map(track => {
        const node = r.nodes.get(track.id), deck = node?.active;
        return {id: track.id, node, deck, item: node?.item, source: node?.source,
          url: deck?.url, epoch: deck?.sourceEpoch, residentIdentity: node?.residentIdentity};
      });
      // Initial admission may have no outgoing resident to keep. Do not export
      // a requested source which never became a real resident.
      if (cohort.some(({node, deck, item}) => !node || !deck || !item)) return false;
      settledCohort = {plan, revision, cohort};
      const actualItems = cohort.map(({item}) => item);
      /* An exact placement moves clips between panels; when a handoff fails or is deferred, the panel keeps its
       * outgoing clip while that clip also arrives in its new panel. Never publish a clip twice: settle the same
       * selection again as residents allow, which keeps one panel per clip and fills the others. */
      if (new Set(actualItems.map(item => item.sha256)).size !== actualItems.length) {
        // An exact move gets one resident-aware fallback. Validate that
        // fallback too: persistent handoff failures must neither publish its
        // duplicate residents nor recursively relaunch forever.
        if (exact && !duplicateRepair)
          return launch({atLoopBoundary, shareMix, repair, duplicateRepair: true});
        if (duplicateRepair) {
          // The resident-aware retry can still retain an outgoing clip when a
          // handoff persistently refuses to move.  Degrade to the distinct
          // residents which really reached the stage: reconciling the smaller
          // plan retires the duplicate panels, and the nested launch publishes
          // metadata for exactly the field that remains visible.
          const hashes = new Set(), duplicateIds = [];
          for (const {id, item} of cohort) {
            if (hashes.has(item.sha256)) duplicateIds.push(id); else hashes.add(item.sha256);
          }
          hashes.clear();
          const distinct = actualItems.filter(item => !hashes.has(item.sha256) && hashes.add(item.sha256));
          if (!r.retireDuplicateNodes(duplicateIds)) { settledCohort = null; return false; }
          selection = residentSelection(requested, distinct, sourcePool);
          return launch({atLoopBoundary, shareMix, repair, exact: true, duplicateRepair: 'cleanup'});
        }
        settledCohort = null;
        return false;
      }
      const changed = actualItems.some((item, index) => item !== admission[index]);
      const acceptedSelection = residentSelection(requested, actualItems, sourcePool);
      const acceptedPlan = changed ? await compile(acceptedSelection, actualItems, sound.unlocked) : plan;
      if (!ownsIntent() || !ownsCohort(settledCohort)) return false;
      // Reconciliation can retain one outgoing clip and admit its siblings.
      // Repair only metadata, including compiled loop spans, from that cohort.
      r.plan = acceptedPlan;
      acceptedPlan.tracks.forEach((track, index) => { cohort[index].node.span = track.spans?.[0] ?? null; });
      session = {plan: acceptedPlan, selection: acceptedSelection, sound: sound.unlocked, token, clock: null,
        bySha: new Map(actualItems.map(item => [item.sha256, item])),
        byTrack: new Map(cohort.map(({id, item}) => [id, item]))};
      selection = acceptedSelection;
      if (pendingRollVersion) { rollVersion = pendingRollVersion; pendingRollVersion = null; }
      promoteAudioPlan(); refreshVoiceClock();
      if (!provisional && (shareMix !== undefined || changed || reordered))
        writeUrl(shareMix || changed || reordered ? formatSelectionMix(selection.family, selection.loops) : null);
      session.mix = new URLSearchParams(root.location.search).get('mix');
      published = true;
      keepPlayedOffline(actualItems);
      renderControls();
      if (r.ready) studio.dataset.phase = 'playing';
      if (usingLibrary() && !provisional) prefetchNext();
      if (!provisional) settleTapPick(requested, acceptedSelection, actualItems, deferredSlots);
      // Remember which retained entries are readiness deferrals (transient), as
      // opposed to a decode or playback failure (not retried): the next edit
      // replaces the former in its own launch. A resident from another source
      // pool (loops entry null) has nothing in this pool to be replaced by.
      for (const id of deferredSlots) {
        const slot = Number(id.slice('loop-'.length)) - 1, item = selection.retained?.get(slot);
        if (item && selection.loops[slot] !== null) deferredHeld.set(slot, item);
      }
      for (const [slot, item] of deferredHeld) if (selection.retained?.get(slot) !== item) deferredHeld.delete(slot);
      // A deferral keeps the exact old variant, and nothing else would revisit
      // it. A loop-mode toggle re-attempts the handoff a bounded number of times.
      if (repair?.attempts > 0 && !completed && changed && deferredSlots.size)
        scheduleLoopModeRepair(repair.attempts, actualItems, deferredSlots);
      return completed;
    } catch (error) {
      if (token === launches && error.name !== 'AbortError') { // allow-secret: a launch counter
        failureToasted = true;
        toast(oneLine(error.message || error));
      }
      return false;
    } finally {
      finish();
      // Nothing was published and no retry waits: say the panel kept its clip, if it did.
      // A toast is itself spoken, so after one the pick just ends.
      if (!published && token === launches && tapPick && !tapTimer && // allow-secret: a launch counter
          requested.loops[tapPick.slot] === tapPick.clip && selection?.loops[tapPick.slot] !== tapPick.clip) {
        const {slot} = tapPick;
        cancelTapPick();
        if (!failureToasted) announce(`Panel ${slot + 1}: kept its clip.`);
      }
    }
  }
  /* Slow network, first composition: play the clips that have arrived now, provisionally (the address
   * keeps naming the whole roll), and bring in the full roll once the rest arrive. Anything the visitor
   * does meanwhile (shuffle, panel count, family, their own files) owns the field instead. */
  let earlyWait = null;
  async function startEarly(requested, early, pending, sourcePool) {
    const editsBefore = userEdits, wait = earlyWait = {edits: editsBefore};
    selection = early;
    renderControls();
    await launch({provisional: true});
    const ok = await pending;
    if (earlyWait === wait) earlyWait = null;
    const current = selection;
    const untouched = current && pool() === sourcePool && usingLibrary() && current.seed === requested.seed &&
      current.family === early.family && current.loops.length === early.loops.length;
    if (!untouched || userEdits !== editsBefore) return false;
    selection = {...requested, retained: new Map()};
    renderControls();
    if (ok) return launch();
    repairSelection();
    return false;
  }

  // The toggle's own handoff can be deferred when the incoming clip never
  // presented fresh frames in time (a starved page). The studio then describes
  // the exact mixed field, which is correct, but nothing would revisit it.
  // Re-attempt after one outgoing loop of the deferred panel itself (frames that
  // were not ready then usually are now), at most LOOP_MODE_REPAIR_ATTEMPTS
  // times, and only after a genuine readiness deferral (a decode or playback
  // error is not transient and is not retried). The attempt is keyed to the
  // deferred panels' retained entries, not to the whole selection: a sibling
  // panel replaced meanwhile (evolve) or a playback-only relaunch leaves it
  // alone, while anything that replaces or drops the entry ends it. A user edit
  // cancels it outright and replaces every deferred panel in its own launch
  // (dropDeferredRetention); a deferral past the bound keeps today's mixed
  // outcome until that next edit.
  const LOOP_MODE_REPAIR_ATTEMPTS = 2;
  let repairTimer = null;
  // The toggle's remaining attempts, carried across a playback-only relaunch.
  let loopRepair = null;
  /* A readiness deferral on a panel that never had a resident leaves it empty:
   * deferredHeld only revisits slots that kept an old variant, so nothing else
   * would retry this admission. Re-attempt the launch a bounded number of times,
   * only while the panel is still empty and the selection still names its clip.
   * The clip is matched by identity, not by position: admission keeps residents
   * in their panels, so an empty panel can owe a clip the selection lists
   * elsewhere. A user edit cancels it like the loop-mode repair. */
  const EMPTY_PANEL_REPAIR_ATTEMPTS = 3;
  let panelRepairTimer = null;
  // The empty-panel repair's remaining attempts, carried like loopRepair.
  let panelRepairBudget = null;
  function schedulePanelRepair(attempts, incoming, deferredSlots) {
    clearTimeout(panelRepairTimer);
    const r = runtime(), wanted = new Map();
    for (const id of deferredSlots) {
      const slot = Number(id.slice('loop-'.length)) - 1, item = incoming[slot];
      if (item && selection?.loops[slot] != null && !r?.nodes.get(id)?.item)
        wanted.set(slot, item.sha256);
    }
    if (!wanted.size) return;
    const delayMs = repairDelayMs([...wanted.keys()].map(slot => incoming[slot]));
    const attempt = () => {
      panelRepairTimer = null;
      const live = runtime();
      const named = new Set(selection ? selection.loops.map((index, slot) =>
        (selection.retained?.get(slot) || pool()[index])?.sha256) : []);
      const stillEmpty = [...wanted].some(([slot, digest]) =>
        named.has(digest) && !live?.nodes.get(`loop-${slot + 1}`)?.item);
      if (!stillEmpty) return;
      // Paused, held or hidden pages cannot present fresh frames: wait, without
      // spending an attempt, until the studio is running again.
      if (document.hidden || hold || paused) { panelRepairTimer = setTimeout(attempt, delayMs); return; }
      live?.record('handoff-reattempt', null,
        {slots: [...wanted.keys()], empty: true, remaining: attempts - 1});
      launch({shareMix: true, panelRepair: {attempts: attempts - 1}});
    };
    panelRepairTimer = setTimeout(attempt, delayMs);
  }
  /* A tapped panel whose handoff is deferred keeps its old clip and the field describes that. Ask for the
   * very clip the tap picked again, for that panel only, at most TAP_RETRY_ATTEMPTS times: deferrals are the
   * only failures retried (a decode or playback error is not transient). "New clip" is announced only once
   * that clip is the panel's resident. Any newer edit ends it, like the repairs above; it is not an edit
   * itself, so it adds nothing to the panel's history. */
  const TAP_RETRY_ATTEMPTS = 2;
  let tapPick = null, tapTimer = null;
  function cancelTapPick() { clearTimeout(tapTimer); tapTimer = null; tapPick = null; }
  function settleTapPick(requested, accepted, items, deferredSlots) {
    if (!tapPick) return;
    const {slot, clip} = tapPick, id = `loop-${slot + 1}`;
    if (tapPick.pool !== pool()) { cancelTapPick(); return; }
    if (accepted.loops[slot] === clip && !accepted.retained?.has(slot)) {
      cancelTapPick(); announce(`Panel ${slot + 1}: new clip.`); return;
    }
    // A relaunch of the old field while the retry waits leaves it waiting.
    if (requested.loops[slot] !== clip) { if (!tapTimer) cancelTapPick(); return; }
    if (!deferredSlots.has(id) || !tapPick.attempts || !items[slot]) {
      cancelTapPick(); announce(`Panel ${slot + 1}: kept its clip.`); return;
    }
    clearTimeout(tapTimer);
    tapPick.resident = items[slot];
    tapPick.left = accepted.loops[slot];
    const pick = tapPick, delayMs = repairDelayMs([pick.resident]);
    const attempt = () => {
      tapTimer = null;
      if (tapPick !== pick) return;
      // The panel must still hold what the deferral left, and the clip must still be free to show.
      if (pick.pool !== pool() || slot >= selection.loops.length || selection.loops[slot] !== pick.left ||
          !showable(clip, slot) ||
          runtime()?.nodes.get(id)?.item !== pick.resident) { cancelTapPick(); return; }
      // Paused, held or hidden pages cannot present fresh frames: wait, without spending an attempt.
      if (document.hidden || hold || paused) { tapTimer = setTimeout(attempt, delayMs); return; }
      pick.attempts -= 1;
      selection = replaceSelectionItem(selection, slot, clip);
      runtime()?.record('handoff-reattempt', null, {slots: [slot], tap: true, remaining: pick.attempts});
      renderControls();
      launch({shareMix: true});
    };
    tapTimer = setTimeout(attempt, delayMs);
  }
  // Slot -> retained old item, for readiness deferrals only.
  const deferredHeld = new Map();
  function dropDeferredRetention() {
    if (!selection || !deferredHeld.size) return;
    const retained = new Map(selection.retained || []);
    for (const [slot, item] of deferredHeld) if (retained.get(slot) === item) retained.delete(slot);
    deferredHeld.clear();
    selection = {...selection, retained};
  }
  function scheduleLoopModeRepair(attempts, resident, deferredSlots) {
    clearTimeout(repairTimer);
    // The deferred panels' own outgoing loops, not the longest resident's.
    const delayMs = repairDelayMs(resident.filter((_, index) => deferredSlots.has(`loop-${index + 1}`)));
    const owned = new Map([...(selection.retained || [])].filter(([slot]) =>
      deferredSlots.has(`loop-${slot + 1}`) && selection.loops[slot] !== null));
    const attempt = () => {
      repairTimer = null;
      // Only slots whose own handoff was deferred and which still hold that very
      // entry: a sibling that failed to decode or play is not transient and is
      // left alone, and a slot replaced since has nothing left to repair.
      const stale = [...owned].filter(([slot, item]) => selection?.retained?.get(slot) === item && playsOtherAsset(item));
      if (!stale.length) return;
      // Paused, held or hidden pages cannot present fresh frames: wait, without
      // spending an attempt, until the studio is running again.
      if (document.hidden || hold || paused) { repairTimer = setTimeout(attempt, delayMs); return; }
      const retained = new Map(selection.retained);
      for (const [slot] of stale) { retained.delete(slot); deferredHeld.delete(slot); }
      selection = {...selection, retained};
      runtime()?.record('handoff-reattempt', null, {slots: stale.map(([slot]) => slot), remaining: attempts - 1});
      launch({shareMix: true, repair: {attempts: attempts - 1}});
    };
    repairTimer = setTimeout(attempt, delayMs);
  }
  function guardAll() { const r = runtime(); if (r) for (const node of r.nodes.values()) guardMute(node.media); }

  // ---- Rolls and edits ------------------------------------------------------------

  function writeUrl(mix) {
    // The address keeps naming a composition of own clips until its folder is chosen.
    if (!root.history || !history.replaceState || !selection || pendingOwn) return;
    const params = new URLSearchParams(root.location.search);
    params.set('seed', String(selection.seed));
    params.delete('rv');
    // Own clips are named in the address only by an opened link; what plays now is described by the field.
    params.delete('own');
    if (mix && !own.length && !library.local && selection.loops.every(Number.isInteger) &&
        new Set(selection.loops).size === selection.loops.length) params.set('mix', mix);
    else params.delete('mix');
    // ?rv sits right after ?seed: the two together name a roll.
    const ordered = new URLSearchParams();
    for (const [key, value] of params) {
      ordered.append(key, value);
      if (key === 'seed' && rollVersion >= 2) ordered.append('rv', String(rollVersion));
    }
    history.replaceState(null, '', `${root.location.pathname}?${ordered}`);
  }
  function freshSeed() {
    const value = new Uint32Array(1);
    if (root.crypto && crypto.getRandomValues) crypto.getRandomValues(value); else value[0] = Math.random() * 2 ** 32;
    return value[0];
  }

  // Whether the play mode chooses the clips of the field: a mode is named and the public library plays.
  const modeApplies = () => Boolean(playMode) && usingLibrary() && !library.local;
  const modeLayouts = (family, count) => compiler().layoutEntry(layout.bundle, family, count).layouts;
  const rollFor = (seed, version = rollVersion) => (modeApplies() ?
    rollLibraryMode(playMode, seed, familyCounts(), library.clips, modeLayouts, [...library.broken], version, frames / FPS) :
    usingLibrary() ? rollLibrary(seed, familyCounts(), library.clips, [...library.broken], version) :
      ownFraming(rollComposition(seed, familyCounts(), pool().length, version)));
  // Your own dropped videos are framed by their seed alone (seedStyle), so a saved composition of them reopens alike.
  const ownFraming = rolled => (rolled && own.length ? {...rolled, style: seedStyle(rolled.seed)} : rolled);
  /* Says once, in a toast, why ?mode does not choose the clips: an unknown name, a field the mode cannot play
   * (the roll then chose them) or loops that are not the public library's. */
  function noteMode(rolled) {
    if (modeNoticeShown || modeParam === null) return;
    let text = null;
    if (!playMode) text = `There is no play mode named “${modeParam.slice(0, 40)}”, so the roll chooses the clips.`;
    else if (!modeApplies()) text = 'A play mode chooses clips from the public library, which is not playing here, so the roll chooses them.';
    else if (rolled && rolled.modeRefusal) {
      text = `The play mode ${playMode} cannot choose clips from this library (${rolled.modeRefusal}), so the roll chose them.`;
    }
    if (text) { modeNoticeShown = true; toast(text); }
  }
  // A shuffle takes the seed whose clips were prefetched, when there is one. A fresh seed is a current roll.
  function nextSeed() {
    const seed = library.next ?? freshSeed();
    library.next = null;
    return seed;
  }

  // `count` loops not in `loops`: chosen by their tags from the library, else at random.
  function moreLoops(loops, count, family, exclude = [], random = seededRandom(freshSeed())) {
    if (usingLibrary()) {
      return chooseClips(library.clips, count, family, random, loops, [...library.broken, ...exclude]);
    }
    return shuffled(pool().map((_, index) => index).filter(index => !loops.includes(index) && !exclude.includes(index)),
      random).slice(0, count);
  }

  // A shuffle (no seed given) is a fresh draw and therefore a current roll; an explicit seed replays
  // under the version its link named.
  // Counts the visitor's edits (shuffles, panel and family changes), so a provisional start knows it was overtaken.
  let userEdits = 0;
  function roll(seed) {
    userEdits += 1;
    const fresh = seed === undefined, version = fresh ? ROLL_VERSION : rollVersion;
    if (fresh) seed = nextSeed();
    let rolled = rollFor(seed, version);
    if (!rolled) { toast('Add one more video to play.'); return; }
    pendingRollVersion = version;
    if (manualPopulation && selection) {
      const count = selection.loops.length;
      const family = layout.families[rolled.family].counts.includes(count) ? rolled.family : selection.family;
      let loops = null;
      // Under a play mode the kept panel count still takes the mode's clips, when the mode plays that field.
      if (modeApplies() && PLAY_FAMILY_COUNTS[family] && count >= PLAY_FAMILY_COUNTS[family][0] &&
          count <= PLAY_FAMILY_COUNTS[family][1]) {
        try { loops = modeLoops(playMode, rolled.seed, family, count, library.clips, modeLayouts, [...library.broken], frames / FPS); }
        catch (error) { if (!(error instanceof playApi().PlayError)) throw error; }
      }
      rolled = {...rolled, family, loops: loops || moreLoops([], count, family)};
    }
    noteMode(rolled);
    selection = rolled;
    // A user edit owns the field: a pending repair must not outlive it, even if
    // the edit is refused or reverted and the intent happens to match again.
    clearTimeout(repairTimer); repairTimer = null; loopRepair = null; panelRepairBudget = null;
    clearTimeout(panelRepairTimer); panelRepairTimer = null; deferredHeld.clear();
    cancelTapPick();
    renderControls();
    launch({shareMix: manualPopulation});
  }
  function edited() {
    userEdits += 1;
    clearTimeout(repairTimer); repairTimer = null; loopRepair = null;
    clearTimeout(panelRepairTimer); panelRepairTimer = null; panelRepairBudget = null;
    cancelTapPick();
    // The edit's own launch replaces a readiness-deferred panel that keeps its slot.
    dropDeferredRetention();
    renderControls();
    launch({shareMix: true});
  }

  function setCount(target) {
    if (!selection) return;
    manualPopulation = true;
    for (const node of live.nodes.values()) live.setResting(node.id, false);
    const counts = layout.families[selection.family].counts;
    const offered = counts.filter(count => count <= available());
    if (!offered.length) return;
    const wanted = Math.max(offered[0], Math.min(offered[offered.length - 1], target));
    if (wanted !== target) {
      if (target > live.maxForeground && live.maxForeground === 4) toast('Up to four panels on this device.');
      else if (target > available() && counts.includes(target)) toast(own.length ? 'Add more videos for more panels.' : 'That is every loop.');
      else toast(`${familyLabel(selection.family, layout.own && layout.own.name)}: ${offered[0]} to ${offered[offered.length - 1]} panels.`);
      return;
    }
    const step = target > selection.loops.length ? 1 : -1;
    let count = selection.loops.length;
    while (count !== target) { count += step; if (offered.includes(count)) break; }
    if (count === selection.loops.length) return;
    // A clocking whose list goes on past today's panels was checked for these panels only: a panel more
    // must still play at a rate the browser can play, or the edit is refused with the reason.
    if (clocking && count > selection.loops.length) {
      try { clockingApi().resolveClocks(clocking, count, selection.seed); }
      catch (error) { toast(`Not ${plural(count, 'panel')}: ${String(error && error.message || error)}.`); return; }
    }
    selection = {...selection, loops: count > selection.loops.length ?
      selection.loops.concat(moreLoops(selection.loops, count - selection.loops.length, selection.family)) :
      selection.loops.slice(0, count), retained: new Map([...(selection.retained || [])].filter(([slot]) => slot < count))};
    edited();
    announce(`${plural(count, 'panel')}.`);
  }

  function setFamily(family) {
    if (!selection || !layout.families[family]) return;
    const counts = layout.families[family].counts.filter(count => count <= available());
    if (!counts.length) { toast(`${familyLabel(family)} needs ${layout.families[family].counts[0]} loops.`); return; }
    const count = nearestCount(counts, selection.loops.length);
    const label = familyLabel(family, layout.own && layout.own.name);
    if (count !== selection.loops.length) toast(`${label}: ${count} panels.`);
    else announce(`Layout: ${label}.`);
    selection = {...selection, family, loops: count <= selection.loops.length ? selection.loops.slice(0, count) :
      selection.loops.concat(moreLoops(selection.loops, count - selection.loops.length, family)),
      retained: new Map([...(selection.retained || [])].filter(([slot]) => slot < count))};
    edited();
  }

  // Tapping replaces only this resident when a spare logical clip is available.
  function rerollPanel(index) {
    if (!selection || index < 0 || index >= selection.loops.length) return;
    const others = selection.loops.filter((_, at) => at !== index);
    const [fresh] = moreLoops(others, 1, selection.family, [selection.loops[index]]);
    if (fresh === undefined) { toast('Every available clip is already on screen.'); return; }
    rememberPanelClip(index, selection.loops[index]);
    selection = replaceSelectionItem(selection, index, fresh);
    edited();
    // Set after edited(), which ends any earlier pick; its launch has not settled yet.
    tapPick = {slot: index, clip: fresh, pool: pool(), attempts: TAP_RETRY_ATTEMPTS, resident: null};
    // The press is answered at once; "new clip" waits until the clip is on screen.
    announce(`Panel ${index + 1}: changing clip.`);
  }

  /* Per-panel clip history: each slot remembers the clips it showed, so the keyboard can step a panel
   * back and forward. A clip that is now on screen elsewhere or failed to load is skipped (no duplication). */
  const panelHistory = new Map();
  let panelHistoryPool = null;
  function historyFor(index) {
    const current = pool();
    if (panelHistoryPool !== current || panelHistoryPool.length !== current.length) {
      panelHistory.clear(); panelHistoryPool = current;
    }
    if (!panelHistory.has(index)) panelHistory.set(index, {back: [], forward: []});
    return panelHistory.get(index);
  }
  function rememberPanelClip(index, clip) {
    if (!Number.isInteger(clip)) return;
    const entry = historyFor(index);
    if (entry.back[entry.back.length - 1] !== clip) entry.back.push(clip);
    if (entry.back.length > 32) entry.back.shift();
    entry.forward.length = 0;
  }
  const showable = (clip, index) => Number.isInteger(clip) && clip < pool().length &&
    !(usingLibrary() && library.broken.has(clip)) && !selection.loops.some((other, at) => at !== index && other === clip);
  function stepPanelClip(index, direction) {
    if (!selection || index < 0 || index >= selection.loops.length) return;
    const entry = historyFor(index), current = selection.loops[index];
    const stack = direction < 0 ? entry.back : entry.forward;
    while (stack.length && (!showable(stack[stack.length - 1], index) || stack[stack.length - 1] === current)) stack.pop();
    if (!stack.length) {
      if (direction > 0) { rerollPanel(index); return; }
      toast(`Panel ${index + 1} has no earlier clip.`); return;
    }
    const clip = stack.pop();
    (direction < 0 ? entry.forward : entry.back).push(current);
    selection = replaceSelectionItem(selection, index, clip);
    edited();
    announce(`Panel ${index + 1}: ${direction < 0 ? 'earlier' : 'next'} clip.`);
  }

  // ---- Preview: the built-in pictures drawn live until their recordings are ready ----

  const PREVIEW_SIZE = 384;
  const orientationNow = () => (ui.frame.clientWidth >= ui.frame.clientHeight ? 'landscape' : 'portrait');
  const fraction = value => { const [n, d = 1] = String(value).split('/').map(Number); return n / d; };
  let posterImages = new Map();

  function renderPreview() {
    // A library still sits beneath the safety guard while the first resident is admitted.
    // Existing residents remain visible during subsequent edits.
    if (usingLibrary() && !library.local && selection) {
      let entry;
      try { entry = arrangement(selection); } catch (_) { return; }
      const orientation = orientationNow(), items = selectedItems();
      // Same binding as compile(): custom cell names map onto the runtime loop-N ids the frame loop looks up.
      const previewIds = items.map((_, index) => `loop-${index + 1}`);
      const previewNamed = new Set(entry.layouts.portrait.cells.map(cell => cell.loop));
      let previewLayouts = entry.layouts;
      if (!(previewNamed.size === previewIds.length && previewIds.every(id => previewNamed.has(id)))) {
        try { previewLayouts = compiler().bindLayouts(entry.layouts, previewIds); } catch (_) { return; }
      }
      const cells = previewLayouts[orientation].cells;
      const key = `library|${orientation}|${selection.family}|${items.map(item => item.clip.id).join('.')}`;
      if (ui.preview.dataset.key !== key) {
        ui.preview.dataset.key = key;
        const currentImages = new Map();
        ui.preview.replaceChildren(...cells.map((cell, index) => {
          const loopNumber = Number(String(cell.loop).replace('loop-', '')) || index + 1;
          const box = document.createElement('div'), item = items[loopNumber - 1];
          const [x, y, w, h] = cell.rect.map(fraction);
          box.className = 'loop'; box.dataset.posterId = cell.loop;
          Object.assign(box.style, {left: `${x * 100}%`, top: `${y * 100}%`, width: `${w * 100}%`, height: `${h * 100}%`});
          if (item?.clip.thumbnail) {
            const image = posterImages.get(item.clip.id) || document.createElement('img');
            if (!image.src) {
              image.dataset.clipId = item.clip.id; image.alt = ''; image.style.objectFit = 'cover';
              image.onerror = () => {
                image.dataset.failed = '1';
                if (image.parentElement) image.parentElement.style.display = 'none';
              };
              image.src = `library/${item.clip.thumbnail}`;
            }
            currentImages.set(item.clip.id, image);
            if (image.dataset.failed) box.style.display = 'none';
            box.append(image);
          } else box.style.display = 'none';
          return box;
        }));
        posterImages = currentImages;
      }
      ui.preview.style.transition = 'none';
      ui.preview.classList.add('on');
      return;
    }
    posterImages.clear();
    ui.preview.style.transition = '';
    // The generated pictures stand in only for the built-ins.
    const showing = !own.length && !library.active && selection && (recordMode === 'canvas' || !itemsReady(selectedItems()) ||
      studio.dataset.phase !== 'playing');
    if (!showing) {
      if (ui.preview.childElementCount) {
        ui.preview.classList.remove('on');
        setTimeout(() => { if (!ui.preview.classList.contains('on')) { ui.preview.replaceChildren(); ui.preview.dataset.key = ''; } }, fadeMs() + 60);
      }
      previewClock = null;
      return;
    }
    let entry;
    try { entry = arrangement(selection); } catch (_) { return; }
    const orientation = orientationNow(), cells = entry.layouts[orientation].cells;
    const key = `${orientation}|${selection.family}|${selection.loops.join('.')}|${JSON.stringify(selection.style)}`;
    if (ui.preview.dataset.key !== key) {
      ui.preview.dataset.key = key;
      ui.preview.replaceChildren(...cells.map((cell, index) => {
        const box = document.createElement('div'), canvas = document.createElement('canvas');
        const [x, y, w, h] = cell.rect.map(fraction);
        box.className = 'loop'; box.dataset.loopId = `loop-${index + 1}`;
        Object.assign(box.style, {left: `${x * 100}%`, top: `${y * 100}%`, width: `${w * 100}%`, height: `${h * 100}%`});
        canvas.width = canvas.height = PREVIEW_SIZE;
        canvas.dataset.loop = builtins[selection.loops[index]].name;
        box.append(canvas);
        return box;
      }));
      if (!previewClock) previewClock = {start: performance.now(), audio: null};
      if (recordMode === 'canvas') fallbackAudio();
      renderPanelMarks();
    }
    ui.preview.classList.add('on');
  }

  // Without MediaRecorder the preview is the composition; its voices play through a studio context.
  function fallbackAudio() {
    if (recordMode !== 'canvas' || !previewClock || !wantSound() || !root.AudioContext) return;
    if (!previewClock.context) previewClock.context = live.audio.context;
    const context = previewClock.context;
    if (!context) return;
    if (!hold && !paused && !live.running) live.start().catch(() => {});
    context.resume().catch(() => {});
    const mix = mixer(context), origin = context.currentTime - (performance.now() - previewClock.start) / 1000;
    if (previewClock.audio) previewClock.audio.voices.forEach(voice => voice.input.disconnect());
    const landscape = orientationNow() === 'landscape';
    const voices = Array.from(ui.preview.querySelectorAll('canvas'), (canvas, index) => {
      const item = builtins.find(entry => entry.name === canvas.dataset.loop);
      const box = canvas.parentElement, pan = context.createStereoPanner(), gain = context.createGain();
      pan.pan.value = landscape ? 2 * (box.offsetLeft + box.offsetWidth / 2) / ui.preview.clientWidth - 1 : 0;
      gain.gain.value = mutedPanels.has(index) ? 0 : fraction(loopGain(selection.loops.length)) * panelLevel(index);
      pan.connect(gain); gain.connect(mix.input);
      return {period: item.quantized.seconds, events: VOICES[item.name], input: pan, until: 0, index};
    });
    previewClock.audio = {context, voices, generation: -1, running: () => !hold && !paused,
      origin: () => origin, epoch: () => 0};
  }

  // ---- Built-in recordings: each picture recorded once, at load, into a media blob ---

  const RECORD_SIZE = 512;
  const recordable = () => typeof MediaRecorder === 'function' && typeof HTMLCanvasElement !== 'undefined' &&
    typeof HTMLCanvasElement.prototype.captureStream === 'function' && root.isSecureContext &&
    root.crypto && crypto.subtle;
  function recorderType() {
    const types = ['video/webm;codecs=vp8', 'video/webm;codecs=vp9', 'video/webm', 'video/mp4;codecs=avc1', 'video/mp4'];
    return types.find(type => MediaRecorder.isTypeSupported(type)) || null;
  }

  // Position within a period as a fraction in [0, 1), also for times just before the start.
  const phase = (seconds, period) => (((seconds / period) % 1) + 1) % 1;
  const drawing = new Set();  // {canvas, name, period, start}
  function frameLoop(now) {
    for (const job of drawing) {
      VISUALS[job.name](job.context, job.canvas.width, phase((now - job.start) / 1000, job.period), job.period);
    }
    const still = hold || paused || calm;
    if (ui.preview.dataset.key?.startsWith('library|')) {
      for (const box of ui.preview.children) {
        const node = live.nodes.get(box.dataset.posterId);
        const image = box.querySelector('img');
        const display = image && !image.dataset.failed && !node?.active ? '' : 'none';
        if (box.style.display !== display) box.style.display = display;
      }
    }
    for (const canvas of ui.preview.querySelectorAll('canvas')) {
      const item = builtins.find(entry => entry.name === canvas.dataset.loop);
      const elapsed = still ? 0 : (now - (previewClock ? previewClock.start : 0)) / 1000;
      if (still && canvas.dataset.drawn) continue;
      canvas.dataset.drawn = '1';
      VISUALS[item.name](canvas.getContext('2d'), canvas.width, phase(elapsed, item.quantized.seconds), item.quantized.seconds);
    }
    requestAnimationFrame(frameLoop);
  }
  requestAnimationFrame(frameLoop);

  async function recordOne(item, type) {
    const canvas = document.createElement('canvas');
    canvas.width = canvas.height = RECORD_SIZE;
    const context = canvas.getContext('2d'), period = item.quantized.seconds;
    VISUALS[item.name](context, RECORD_SIZE, 0, period);
    const recorder = new MediaRecorder(canvas.captureStream(30), {mimeType: type, videoBitsPerSecond: 2500000});
    const chunks = [];
    let hidden = document.hidden;
    const onHide = () => { if (document.hidden) hidden = true; };
    document.addEventListener('visibilitychange', onHide);
    recorder.ondataavailable = event => { if (event.data && event.data.size) chunks.push(event.data); };
    const stopped = new Promise(resolve => { recorder.onstop = resolve; });
    const job = {canvas, context, name: item.name, period, start: performance.now()};
    drawing.add(job);
    recorder.start();
    job.start = performance.now();
    await delay(period * 1000 + 350);
    recorder.stop();
    await stopped;
    drawing.delete(job);
    recorder.stream.getTracks().forEach(track => track.stop());
    document.removeEventListener('visibilitychange', onHide);
    if (hidden) return false;  // a hidden tab stalls drawing; record again when visible
    const blob = new Blob(chunks, {type: recorder.mimeType || type});
    const buffer = await blob.arrayBuffer();
    Object.assign(item, {file: blob, type: blob.type.split(';')[0], suffix: blob.type.includes('mp4') ? 'mp4' : 'webm',
      size: blob.size, sha256: hex(await crypto.subtle.digest('SHA-256', buffer)), audioStream: null});
    return true;
  }

  async function recordBuiltins() {
    const type = recordable() && recorderType();
    if (!type) { recordMode = 'canvas'; renderActivity(); renderPreview(); return; }
    recordMode = 'recording';
    let todo = builtins.slice();
    while (todo.length) {
      if (document.hidden) await new Promise(resolve => document.addEventListener('visibilitychange', resolve, {once: true}));
      const results = await Promise.all(todo.map(item => recordOne(item, type).catch(() => false)));
      todo = todo.filter((_, index) => !results[index]);
      if (todo.length && results.every(ok => !ok) && !document.hidden) {
        if (!library.active) { recordMode = 'canvas'; renderActivity(); renderPreview(); }
        return;
      }
    }
    // A library chosen while the built-ins were recording keeps its own mode.
    if (!library.active) recordMode = 'recorded';
  }

  // ---- The visitor's own files ----------------------------------------------------

  function metadata(file, type) {
    return live.withPreparation(() => new Promise(resolve => {
      const video = document.createElement('video');
      const url = URL.createObjectURL(file.slice(0, file.size, type));
      let timer = null;
      const finish = result => {
        clearTimeout(timer);
        video.onloadeddata = video.onerror = null;
        // Stamp before load() begins the native cancellation (see Session.unload).
        const retiringAt = performance.now();
        video.pause();
        video.removeAttribute('src');
        video.load();
        if (live.proof) live.record('resource-retired', null, {role: 'metadata', url,
          currentSrc: video.currentSrc, readyState: video.readyState, paused: video.paused, wall: retiringAt});
        URL.revokeObjectURL(url);
        resolve(result);
      };
      video.muted = true; video.defaultMuted = true; video.playsInline = true; video.preload = 'auto';
      video.onloadeddata = () => finish(video.videoWidth > 0 && video.videoHeight > 0 &&
        Number.isFinite(video.duration) && video.duration > 0 ?
        {width: video.videoWidth, height: video.videoHeight, duration: video.duration} : null);
      video.onerror = () => finish(null);
      timer = setTimeout(() => finish(null), METADATA_TIMEOUT_MS);
      video.src = url;
      // Some mobile preload policies defer loadeddata until a muted play request.
      video.play().catch(() => {});
    }));
  }

  /* Container, codec and duration checks for both sources. Personal files decode
   * their metadata here; byte-checked library assets supply validated manifest
   * facts and wait for their real standby admission to allocate a decoder. */
  async function inspect(file, buffer, name, declared, probe, publishedFacts = null) {
    const sniff = sniffContainer(buffer);
    const type = blobType(name, declared, sniff);
    const described = sniff.codec ? `${type}, ${sniff.codec.label}${sniff.codec.string &&
      sniff.codec.string !== sniff.codec.label ? ` ${sniff.codec.string}` : ''}` : type;
    const cannot = `This browser cannot play ${name} (${described}). ${codecAdvice(sniff.codec ? sniff.codec.label : null)}`;
    const codec = sniff.codec ? sniff.codec.label : null;
    const {decisive, queries} = playbackQueries(type, sniff);
    const answers = queries.map(query => probe.canPlayType(query));
    if (decisive ? answers[0] === '' : answers.every(answer => answer === '')) return {refusal: cannot, codec};
    const facts = publishedFacts || await metadata(file, type);
    if (!facts) return {refusal: cannot, codec};
    let quantized = null;
    try { quantized = quantizeDuration(facts.duration, FPS); } catch (_) { /* shorter than one frame */ }
    if (!quantized || quantized.frames < MIN_FRAMES) {
      return {refusal: `${name} was not added: it lasts ${facts.duration.toFixed(2)} s, and a loop must last at ` +
        `least ${(MIN_FRAMES / FPS).toFixed(2)} s.`};
    }
    return {sniff, type, facts, quantized};
  }

  async function admit(file, probe, refuse) {
    const name = file.name || 'unnamed video';
    const total = own.reduce((sum, loop) => sum + loop.size, 0);
    const oversized = admitSize(name, file.size, total);
    if (oversized) return refuse(oversized);
    let buffer;
    try { buffer = await file.arrayBuffer(); } catch (error) {
      return refuse(`${name} could not be read (${error.name || error}).`);
    }
    const checked = await inspect(file, buffer, name, file.type, probe);
    if (checked.refusal) return refuse(checked.refusal);
    const {sniff, type, facts, quantized} = checked;
    if (!root.crypto || !crypto.subtle) return refuse(`${name} could not be checked: this page needs HTTPS or localhost.`);
    const sha256 = hex(await crypto.subtle.digest('SHA-256', buffer));
    const twin = own.find(loop => loop.sha256 === sha256);
    if (twin) {
      return refuse(`${name} was not added: it is the same video as ${twin.name}. Each loop needs its own ` +
        'video; nothing is duplicated.');
    }
    own.push({file, name, type, suffix: mediaSuffix(name, sniff), size: file.size, sha256,
      codec: sniff.codec ? sniff.codec.label : null, container: sniff.container, audioStream: audioStream(buffer),
      ...facts, quantized});
    return null;
  }

  async function useLayoutFile(file) {
    const name = file.name || 'layout file';
    try {
      const C = compiler(), data = C.loadLayoutBytes(await file.arrayBuffer(), name);
      const info = C.describeLayoutFile(data, name);
      const counts = allowedCounts(info.counts);
      if (!counts.length) throw new Error(`This layout needs more than ${live.maxForeground} panels. Choose a smaller layout on this device.`);
      layout.own = {name, data, info};
      layout.families[OWN_FAMILY] = {counts, sourceCounts: info.counts, label: familyLabel(OWN_FAMILY, name)};
      renderControls();
      setFamily(OWN_FAMILY);
      toast(`Layout ${name} in use.`);
    } catch (error) {
      toast(oneLine(error.message || error, name));
    }
  }

  // Batches are checked one at a time, so the size cap counts every loop accepted before them.
  let admissions = Promise.resolve();
  async function addFiles(list) {
    const files = Array.from(list || []);
    if (files.length) dismissWelcome(ui.add);
    const layouts = files.filter(file => /\.json$/i.test(file.name || '') || file.type === 'application/json');
    const videos = files.filter(file => !layouts.includes(file));
    for (const file of layouts) {
      // A composition file opens that composition; any other JSON is a layout file.
      const text = file.size <= COMPOSITION_FILE_MAX_BYTES ? await file.text().catch(() => '') : '';
      if (isCompositionText(text)) { openCompositionText(text); return; }
      await useLayoutFile(file);
    }
    if (!videos.length) return;
    busy += 1; renderControls();
    const previous = admissions;
    let release;
    admissions = new Promise(resolve => { release = resolve; });
    try {
      await previous;
      const refusals = [], before = own.length;
      const probe = document.createElement('video');
      for (const file of videos) {
        try { await admit(file, probe, message => { refusals.push(message); }); } catch (error) {
          refusals.push(`${file.name} could not be checked (${error.message || error}).`);
        }
      }
      lastRefusals = refusals;
      const added = own.length - before;
      if (refusals.length) toast(refusals[0] + (refusals.length > 1 ? ` (+${refusals.length - 1} more not added)` : ''));
      else if (added) toast(`${plural(added, 'loop')} added. Nothing was uploaded.`);
      const opening = pendingOwn || (droppedOpening && droppedOpening.edits === userEdits ? droppedOpening.record : null);
      if (added && opening) {
        // A composition waiting for its own clips finds them among the videos added, by fingerprint (#288); while
        // some are still missing, later drops keep looking for them among every video added since.
        openDropped(opening, added);
      } else if (added) {
        // Dropped videos replace whatever was playing.
        pendingOwn = null; droppedOpening = null; renderOwnWait();
        // Retain the entire local pool; the live device limit bounds its residents.
        const family = selection && layout.families[selection.family] &&
          layout.families[selection.family].counts.includes(Math.min(own.length, live.maxForeground)) ? selection.family : 'strips';
        const count = nearestCount(layout.families[family].counts.filter(value => value <= own.length), own.length);
        if (count !== null) {
          const seed = freshSeed();
          selection = {seed, family, loops: own.map((_, index) => index).slice(-count), style: seedStyle(seed)};
          pendingRollVersion = ROLL_VERSION;
          writeUrl(null);
          cancelTapPick();
          launch();
        }
      }
    } finally {
      release();
      busy -= 1; renderControls();
    }
  }

  /* A composition of own clips opened by dropping or picking its videos (#288): each panel's clip is found among
   * the videos added by the SHA-256 of its bytes (computed when each was admitted), whatever its name and in any
   * order. A missing clip's panel is left out, as when a folder lacks it; no other video takes its place. While
   * some of its clips are missing, the composition is kept (droppedOpening): videos dropped next, before any other
   * change to the field, are looked through again with every one added before them. */
  let droppedOpening = null;
  function openDropped(record, added) {
    const resumed = droppedOpening && droppedOpening.record === record ? droppedOpening : null;
    const read = (resumed ? resumed.read : 0) + added;
    // Mutes the visitor changed on the part already playing follow their clips, by fingerprint; the clips that
    // arrive now take the composition's own mutes.
    const mutesEdited = Boolean(resumed && resumed.mutesEdited);
    const visitorMutes = mutesEdited && selection ?
      new Map(selection.loops.map((loop, slot) => [own[loop] && own[loop].sha256, mutedPanels.has(slot)])) : null;
    pendingOwn = null; droppedOpening = null; renderOwnWait();
    const at = new Map(own.map((item, index) => [item.sha256, index]));
    const opening = {record, found: record.own_clips.map(sha256 => (at.has(sha256) ? at.get(sha256) : null)), hashed: new Map()};
    const opened = ownSelection(opening);
    const total = opening.found.length, missing = opening.found.filter(index => index === null).length;
    ownOpened = {clips: total, found: opened ? opened.selection.loops.length : 0, missing, read};
    const title = record.name ? `“${record.name}”` : 'The composition';
    if (opened) {
      selection = opened.selection;
      pendingRollVersion = record.roll;
      manualPopulation = true;
      installClocking(opened.clocking);
      mutedPanels.clear();
      for (const slot of opened.muted) mutedPanels.add(slot);
      if (visitorMutes) opened.selection.loops.forEach((loop, slot) => {
        const sha256 = own[loop] && own[loop].sha256;
        if (!visitorMutes.has(sha256)) return;
        if (visitorMutes.get(sha256)) mutedPanels.add(slot); else mutedPanels.delete(slot);
      });
      writeLevels();
    } else {
      // None of its clips is here: the videos added play as dropped videos always do.
      const family = layout.families.strips ? 'strips' : Object.keys(layout.families)[0];
      const count = nearestCount(layout.families[family].counts.filter(value => value <= own.length), own.length);
      const seed = freshSeed();
      selection = count === null ? selection : {seed, family, loops: own.map((_, index) => index).slice(-count), style: seedStyle(seed)};
      pendingRollVersion = ROLL_VERSION;
    }
    if (opened && missing) droppedOpening = {record, read, edits: userEdits, mutesEdited};
    writeUrl(null);
    cancelTapPick();
    renderControls();
    // Its clips go to the panels it names, even those already playing elsewhere from an earlier drop.
    launch({exact: Boolean(opened)});
    toast(!opened ? `${missing} of ${total} clips are missing from the videos you added, so ${title} cannot play here. ` +
      'Your videos play instead; no clip was put in their place.' :
      missing ? `${missing} of ${total} clips are missing from the videos you added: ` +
        `${missing === 1 ? 'its panel is' : 'their panels are'} left out, and no other clip takes ${missing === 1 ? 'its' : 'their'} place.` :
      `${title} opened with its ${plural(total, 'clip')}. Nothing was uploaded.`);
  }
  /* While a composition of own clips waits for them, a panel says so and offers the picker: the same videos,
   * dropped or picked in any order and under any names, or the folder that holds them. */
  function renderOwnWait() {
    if (!ui.ownWait) return;
    ui.ownWait.hidden = !pendingOwn;
    if (!pendingOwn) return;
    const count = pendingOwn.own_clips.length;
    ui.ownWaitText.textContent = `This composition plays ${plural(count, 'video')} of your own, found by the content of ` +
      `${count === 1 ? 'its file' : 'their files'}, never by name. Choose the same ${count === 1 ? 'video' : 'videos'} ` +
      '(or drop them here), or press O to choose the folder that holds them. Nothing is uploaded.';
  }
  if (ui.ownWaitPick) ui.ownWaitPick.addEventListener('click', () => ui.files.click());

  ui.add.addEventListener('click', () => ui.files.click());
  ui.files.addEventListener('change', () => {
    const chosen = Array.from(ui.files.files);
    ui.files.value = '';
    addFiles(chosen);
  });
  let dragDepth = 0;
  document.addEventListener('dragenter', event => { event.preventDefault(); dragDepth += 1; studio.classList.add('dragging'); });
  document.addEventListener('dragover', event => event.preventDefault());
  document.addEventListener('dragleave', () => { dragDepth = Math.max(0, dragDepth - 1); if (!dragDepth) studio.classList.remove('dragging'); });
  document.addEventListener('drop', event => {
    event.preventDefault();
    dragDepth = 0; studio.classList.remove('dragging');
    // A dropped folder becomes your library; dropped files are added as loops.
    const entries = Array.from((event.dataTransfer && event.dataTransfer.items) || [], item =>
      (item.kind === 'file' && item.webkitGetAsEntry ? item.webkitGetAsEntry() : null));
    const folders = entries.filter(entry => entry && entry.isDirectory);
    if (folders.length) {
      // The drop is the newest choice from now: a choice made while these folders are read supersedes it.
      const token = ++localOpening;
      // One walk over all of them, so the caps (and what they leave out) count the whole drop.
      const cut = localWalk();
      (async () => {
        const out = [];
        for (const folder of folders) await walkEntry(folder, '', out, 0, cut);
        return openLocal(out, {kind: 'folder', name: folders.length === 1 ? folders[0].name : 'Dropped folders',
          strip: folders.length === 1}, token, cut);
      })();
      return;
    }
    addFiles(event.dataTransfer && event.dataTransfer.files);
  });

  // ---- Library clips: fetched per roll, checked like the visitor's files, kept in a small LRU ----

  /* The asset a library item plays: its boomerang variant in boomerang mode (a published one, or for
   * your own clips one built on this device where WebCodecs exists), unless that variant failed. */
  const assetFor = item => {
    if (loopMode !== 'boomerang') return item.clip;
    const variant = item.clip.variants ? item.clip.variants.boomerang : localBoomerangAsset(item.clip);
    return variant && !library.failedAssets.has(variant.id) ? variant : item.clip;
  };
  /* Whether a resident plays something other than the asset its loop direction asks for. A forward clip of your
   * own is held with no asset (#266): it plays its clip itself, which a boomerang direction has replaced. */
  const playsOtherAsset = item => Boolean(item.clip) && (item.asset ? item.asset.id : item.clip.id) !== assetFor(item).id;
  // A boomerang of your own clip is built only when a panel needs it; the clip itself is prepared like any other.
  const builtOnDemand = (item, asset) => Boolean(asset.local) && asset !== item.clip;

  function useLibrary(clips) {
    library.active = true;
    library.clips = clips;
    library.items = clips.map((clip, index) => ({name: clip.id, index, clip, file: null, sha256: null}));
    recordMode = 'library';
  }
  const formatSelectionMix = (family, loops) => formatMix(family, loops.map(index =>
    usingLibrary() && library.items[index]?.clip.sourceIndex !== undefined ? library.items[index].clip.sourceIndex : index));

  // Clips the page must keep: on screen, in the playing plan, or prefetched for the next shuffle.
  function keptIds() {
    const ids = new Set(library.prefetch);
    if (selection && usingLibrary()) for (const item of selectedItems()) ids.add(item.name);
    if (session) for (const item of session.bySha.values()) ids.add(item.name);
    for (const node of live.nodes.values()) for (const deck of node.decks) if (deck.item) ids.add(deck.item.name);
    return ids;
  }

  function remember(item) {
    library.cache.delete(item.name);
    library.cache.set(item.name, item);
    if (library.cache.size <= LIBRARY_CACHE) return;
    const kept = keptIds();
    for (const [id, old] of library.cache) {
      if (library.cache.size <= LIBRARY_CACHE) break;
      if (kept.has(id)) continue;
      library.cache.delete(id);
      Object.assign(old, {file: null, sha256: null});
    }
  }

  // A newer roll no longer wants these in-flight fetches.
  function abortStale(wanted) {
    for (const [id, job] of library.inflight) if (!wanted.has(id)) job.controller.abort();
  }

  /* Prefetch verifies the published asset's bytes, SHA-256 prefix and browser
   * codec support, using its already validated manifest dimensions and duration.
   * Actual decoding is checked by the persistent standby's admission gates, so
   * caching a spare clip does not allocate another temporary video decoder. */
  // Panel clips first, in panel order; spares for the next shuffle only when no panel waits.
  const fetchQueue = createFetchQueue(2);
  // A download is given up after this long without a new byte (#891); a slow one that keeps arriving is not.
  const STALL_MS = 20000;
  async function fetchAsset(item, asset, controller) {
    if (controller.signal.aborted) return false;
    if (item.clip.local) return readLocal(item, controller, asset);
    library.requested += 1;
    const requestUrl = new URL(`library/${asset.file}`, document.baseURI).href;
    const recordAbort = () => live.record('asset-request-aborted', null, {url: requestUrl});
    if (live.proof) controller.signal.addEventListener('abort', recordAbort, {once: true});
    const failure = (kind, detail, codec = null) => Object.assign(new Error(detail), {kind, detail, codec});
    let buffer;
    library.expected.set(item.name, asset.bytes);
    library.received.set(item.name, 0);
    // The attempt has its own controller: giving up on a silent download is a failure, not a newer roll's abort.
    const attempt = new AbortController(), cancel = () => attempt.abort();
    controller.signal.addEventListener('abort', cancel, {once: true});
    let stalled = false, timer = 0;
    const waitForBytes = (more = true) => {
      clearTimeout(timer);
      if (more) timer = setTimeout(() => { stalled = true; attempt.abort(); }, STALL_MS);
    };
    try {
      let response;
      waitForBytes();
      // Clip URLs are content-addressed and their bytes are checked below. Reuse a cached copy even
      // if the browser would otherwise revalidate it when the iframe is revealed.
      try {
        response = await fetch(requestUrl, {signal: attempt.signal, redirect: 'error', cache: 'force-cache'});
      } catch (error) {
        if (error && error.name === 'AbortError') throw error;
        throw failure('network', 'the network failed');
      }
      if (!response.ok) throw failure('network', `HTTP ${response.status}`);
      buffer = await readCounted(response, item.name, waitForBytes);
    } catch (error) {
      if (!stalled || controller.signal.aborted) throw error;
      throw Object.assign(failure('network', 'the download stopped'), {stalled: true});
    } finally {
      clearTimeout(timer);
      controller.signal.removeEventListener('abort', cancel);
      if (live.proof) controller.signal.removeEventListener('abort', recordAbort);
      library.expected.delete(item.name);
      library.received.delete(item.name);
    }
    if (buffer.byteLength !== asset.bytes) throw failure('damaged', 'its size differs from the library\'s list');
    const sha256 = hex(await crypto.subtle.digest('SHA-256', buffer));
    if (!sha256.startsWith(asset.id)) throw failure('damaged', 'its contents differ from the library\'s list');
    const file = new Blob([buffer], {type: 'video/mp4'});
    if (!library.probe) library.probe = document.createElement('video');
    const checked = await inspect(file, buffer, `${item.name}.mp4`, 'video/mp4', library.probe,
      {width: asset.width, height: asset.height, duration: asset.duration_seconds});
    if (checked.refusal) throw failure('codec', 'not playable here', checked.codec);
    if (controller.signal.aborted) return false;
    Object.assign(item, {file, type: checked.type, suffix: 'mp4', size: buffer.byteLength, sha256,
      audioStream: audioStream(buffer), asset, ...checked.facts, quantized: checked.quantized});
    remember(item);
    return true;
  }
  /* The response body, read in chunks so the loading line can count bytes as they arrive. */
  async function readCounted(response, name, arrived) {
    if (!response.body || typeof response.body.getReader !== 'function') {
      arrived(false); // no byte progress to watch here, and a limit on the total would cut off a slow download
      return response.arrayBuffer();
    }
    const reader = response.body.getReader(), chunks = [];
    let received = 0;
    for (;;) {
      let step;
      try { step = await reader.read(); } catch (error) {
        if (error && error.name === 'AbortError') throw error;
        throw Object.assign(new Error('the network failed'), {kind: 'network', detail: 'the network failed'});
      }
      if (step.done) break;
      arrived();
      chunks.push(step.value);
      received += step.value.byteLength;
      if (library.received.has(name)) library.received.set(name, received);
    }
    const bytes = new Uint8Array(received);
    let at = 0;
    for (const chunk of chunks) { bytes.set(chunk, at); at += chunk.byteLength; }
    return bytes.buffer;
  }
  function loadClip(item, priority = 'panel') {
    if (item.sha256) { remember(item); return Promise.resolve(true); }
    // A clip that already failed is not fetched again: repairSelection leaves it out instead.
    if (library.broken.has(item.index)) return Promise.resolve(false);
    const running = library.inflight.get(item.name);
    if (running) {
      // A panel now needs a clip queued as a spare: it moves ahead of the other spares.
      if (priority === 'panel') fetchQueue.promote(item.name);
      return running.promise;
    }
    const controller = new AbortController(), asset = assetFor(item);
    // A boomerang of your own clip is built only when a panel needs it, never for a spare (#266).
    if (priority !== 'panel' && builtOnDemand(item, asset)) return Promise.resolve(false);
    const job = {controller, promise: null};
    job.promise = fetchQueue.run(item.name, async () => {
      try { return await fetchAsset(item, asset, controller); }
      catch (error) {
        if (controller.signal.aborted || error.stalled || asset === item.clip) throw error;
        // A failed derivative does not exclude its admitted forward source.
        library.failedAssets.add(asset.id);
        return fetchAsset(item, item.clip, controller);
      }
    }, priority).catch(error => {
      // Silent across a reconnection: the old request is dead, not the clip, so it may be asked for again.
      if (!controller.signal.aborted && !(error.stalled && job.reconnected)) {
        library.broken.add(item.index);
        library.failures.set(item.name, clipFailure(error));
        if (error.stalled) library.stalled.add(item.index);
      }
      return false;
    }).finally(() => { if (library.inflight.get(item.name) === job) library.inflight.delete(item.name); });
    library.inflight.set(item.name, job);
    return job.promise;
  }

  /* Offline (sw.js): a library clip is kept on this device only once it has played here. The worker
   * fetches and stores it after this note, within its own bounded, least-recently-used cache. Clips that
   * play before the worker is active (a first visit) are noted once it is, at most LIBRARY_CACHE of them. */
  const offlineNotes = {registration: null, waiting: new Set()};
  if (root.isSecureContext && root.navigator && navigator.serviceWorker) {
    navigator.serviceWorker.ready.then(registration => {
      offlineNotes.registration = registration;
      for (const url of offlineNotes.waiting) registration.active?.postMessage({type: 'simvltanea:clip-played', url});
      offlineNotes.waiting.clear();
    }).catch(() => {});
  }
  function keepPlayedOffline(items) {
    if (!root.isSecureContext || !root.navigator || !navigator.serviceWorker) return;
    for (const item of items) {
      if (!item || !item.asset || !item.clip || item.clip.local) continue;
      const url = new URL(`library/${item.asset.file}`, document.baseURI).href;
      const worker = offlineNotes.registration && offlineNotes.registration.active;
      if (worker) worker.postMessage({type: 'simvltanea:clip-played', url});
      else if (offlineNotes.waiting.size < LIBRARY_CACHE) offlineNotes.waiting.add(url);
    }
  }
  // Offline at start, the library offers only the clips this device has kept; with none, the built-ins play.
  async function offlineClips(clips) {
    if (!clips || !root.navigator || navigator.onLine !== false || !root.caches) return clips;
    const cache = await caches.open(OFFLINE_CLIP_CACHE);
    const kept = new Set((await cache.keys()).map(request => request.url));
    const url = asset => new URL(`library/${asset.file}`, document.baseURI).href;
    const saved = clips.map((clip, sourceIndex) => ({...clip, sourceIndex})).filter(clip => kept.has(url(clip)) ||
      (clip.variants && clip.variants.boomerang && kept.has(url(clip.variants.boomerang))));
    return saved.length ? saved : null;
  }

  // Back online, a clip given up for silence may be fetched again.
  root.addEventListener('online', () => {
    for (const job of library.inflight.values()) job.reconnected = true;
    for (const index of library.stalled) {
      library.broken.delete(index);
      library.failures.delete(library.items[index]?.name);
    }
    library.stalled.clear();
  });

  async function loadClips(items) {
    abortStale(new Set([...items.map(item => item.name), ...library.prefetch]));
    const results = await Promise.all(items.map(item => loadClip(item, 'panel')));
    return results.every(Boolean);
  }

  // A clip that failed is left out from now on: its panels get other clips, or the built-ins return.
  // Either way one short notice says what was skipped and why.
  function repairSelection() {
    if (!selection || !usingLibrary()) return;
    const bad = selection.loops.filter(index => library.broken.has(index));
    if (!bad.length) { launch({fade: false}); return; }
    const failures = bad.map(index => library.failures.get(library.items[index].name)).filter(Boolean);
    const counts = familyCounts()[selection.family].filter(count => count <= available());
    if (!counts.length || available() < 1) { fallbackToGenerated(failures[0]); return; }
    let kept = selection.loops.map((index, slot) => ({index, retained: selection.retained?.get(slot)}))
      .filter(({index}) => !library.broken.has(index));
    const count = counts.includes(selection.loops.length) ? selection.loops.length : nearestCount(counts, selection.loops.length);
    if (kept.length > count) kept = kept.slice(0, count);
    const loops = kept.map(({index}) => index);
    const wanted = selection.loops.length;
    selection = {...selection, loops: loops.concat(moreLoops(loops, count - loops.length, selection.family)),
      retained: new Map(kept.flatMap(({retained}, slot) => retained ? [[slot, retained]] : []))};
    if (failures.length) toast(clipFailureNotice(failures, selection.loops.length >= wanted));
    edited();
  }

  function fallbackToGenerated(failure = null) {
    stopLoading();
    // A folder of your own clips says why in Your library; the published library says why here.
    if (!library.local) toast(libraryFailureNotice(failure));
    for (const job of library.inflight.values()) job.controller.abort();
    library.active = false;
    if (library.local) {
      // Not one of your clips could play: the built-ins return, and Your library says why.
      for (const url of library.local.thumbs.values()) URL.revokeObjectURL(url);
      localStatus(`None of the clips in “${library.local.name}” could play here.`);
      library.local = null;
    }
    library.prefetch = [];
    library.next = null;
    recordMode = 'pending';
    // A link keeps the roll version it names; only a page that had no roll yet draws a current one.
    pendingRollVersion = null;
    if (!selection) rollVersion = ROLL_VERSION;
    selection = rollFor(selection ? selection.seed : freshSeed());
    writeUrl(null);
    renderControls();
    renderPreview();
    sync();
    builtinRecording = recordBuiltins();
    cancelTapPick();
    launch();
  }

  /* After a roll plays, the next shuffle's seed is chosen and its clips fetched while the page is
   * idle, so the shuffle crossfades at once. Skipped when the visitor asked to save data. */
  const PREFETCH_BYTES = 8 * MIB;
  function prefetchNext() {
    if (!usingLibrary() || (root.navigator && navigator.connection && navigator.connection.saveData)) return;
    if (library.next === null) library.next = freshSeed();
    const rolled = rollFor(library.next, ROLL_VERSION);
    if (!rolled) return;
    const items = rolled.loops.map(index => library.items[index]);
    if (items.reduce((sum, item) => sum + (item.sha256 ? 0 : item.clip.bytes), 0) > PREFETCH_BYTES) return;
    library.prefetch = items.map(item => item.name);
    const idle = root.requestIdleCallback ? callback => requestIdleCallback(callback, {timeout: 2000}) :
      callback => setTimeout(callback, 300);
    idle(() => {
      if (!usingLibrary() || library.prefetch.join() !== items.map(item => item.name).join()) return;
      items.forEach(item => { loadClip(item, 'spare'); });
    });
  }

  // ---- Your own library: a folder or files, read in this browser, never uploaded ----------

  /* The chosen clips become library.local and roll, load and play exactly as published library clips
   * do: shuffle, the panel keys, the counts and layouts, hold and evolve, and the filters all apply.
   * Nothing is fetched: each clip is read from its File when a panel first needs it, hashed once,
   * and checked like a dropped video. What the browser allows is remembered in IndexedDB: the
   * folder or file handles where the browser can keep them, and each clip's thumbnail and duration. */
  const LOCAL_DB = 'simvltanea-local-library', THUMB_SIDE = 192;
  const lib = {close: $('#lib-close'), folder: $('#lib-folder'), files: $('#lib-files'),
    folderInput: $('#lib-folder-input'), filesInput: $('#lib-files-input'), remembered: $('#lib-remembered'),
    rememberedText: $('#lib-remembered-text'), reopen: $('#lib-reopen'), forget: $('#lib-forget'),
    memory: $('#lib-memory'), status: $('#lib-status'), clips: $('#lib-clips')};
  const handlesAllowed = () => typeof root.showDirectoryPicker === 'function' && root.isSecureContext;
  let localOpening = 0, rememberedChoice = null, storageWorks = Boolean(root.indexedDB);
  // Forget bumps this: an import that began before it writes nothing to IndexedDB afterwards.
  let memoryEpoch = 0;
  let localProgress = {phase: 'idle', done: 0, total: 0};

  let databasePromise = null;
  function database() {
    if (databasePromise) return databasePromise;
    databasePromise = new Promise(resolve => {
      let request;
      try { request = root.indexedDB.open(LOCAL_DB, 1); } catch (error) { resolve(null); return; }
      request.onupgradeneeded = () => {
        request.result.createObjectStore('choice');
        request.result.createObjectStore('facts');
      };
      request.onsuccess = () => resolve(request.result);
      request.onerror = request.onblocked = () => resolve(null);
    }).then(result => { storageWorks = Boolean(result); return result; }, () => { storageWorks = false; return null; });
    if (!root.indexedDB) { storageWorks = false; databasePromise = Promise.resolve(null); }
    return databasePromise;
  }
  // One request in its own transaction; any refusal (private mode, quota, an uncloneable handle) is null.
  async function stored(store, mode, action) {
    const db = await database();
    if (!db) return null;
    return new Promise(resolve => {
      try {
        const transaction = db.transaction(store, mode), request = action(transaction.objectStore(store));
        transaction.oncomplete = () => resolve(request.result === undefined ? null : request.result);
        transaction.onerror = transaction.onabort = () => resolve(null);
      } catch (error) { resolve(null); }
    });
  }
  const readStored = (store, key) => stored(store, 'readonly', objects => objects.get(key));
  const writeStored = (store, key, value) => stored(store, 'readwrite', objects => objects.put(value, key));
  const validFacts = facts => facts && typeof facts === 'object' && Number.isSafeInteger(facts.width) &&
    Number.isSafeInteger(facts.height) && Number.isFinite(facts.duration) && facts.duration > 0;

  /* Loads a chosen file into a muted video once: its picture size, its duration and a small JPEG
   * thumbnail from early in the clip (past a black first frame). Null when this browser cannot
   * decode it. The file is played from a blob: URL; nothing leaves the device. */
  function probeLocal(file, type) {
    return live.withPreparation(() => new Promise(resolve => {
      const video = document.createElement('video');
      const url = URL.createObjectURL(type ? file.slice(0, file.size, type) : file);
      let timer = null, facts = null, done = false;
      const finish = thumb => {
        if (done) return;
        done = true; clearTimeout(timer);
        video.onloadeddata = video.onseeked = video.onerror = null;
        video.pause(); video.removeAttribute('src'); video.load();
        URL.revokeObjectURL(url);
        resolve(facts ? {...facts, thumb: thumb || null} : null);
      };
      const draw = () => {
        try {
          const scale = THUMB_SIDE / Math.max(facts.width, facts.height);
          const canvas = document.createElement('canvas');
          canvas.width = Math.max(1, Math.round(facts.width * scale));
          canvas.height = Math.max(1, Math.round(facts.height * scale));
          canvas.getContext('2d').drawImage(video, 0, 0, canvas.width, canvas.height);
          canvas.toBlob(blob => finish(blob), 'image/jpeg', 0.72);
        } catch (error) { finish(null); }
      };
      video.muted = true; video.defaultMuted = true; video.playsInline = true; video.preload = 'auto';
      video.onloadeddata = () => {
        if (!(video.videoWidth > 0 && video.videoHeight > 0 && Number.isFinite(video.duration) && video.duration > 0)) {
          finish(null); return;
        }
        facts = {width: video.videoWidth, height: video.videoHeight, duration: video.duration};
        video.onloadeddata = null;
        video.pause();
        const at = Math.min(video.duration / 4, 1);
        if (at < 0.05) { draw(); return; }
        video.onseeked = draw;
        try { video.currentTime = at; } catch (error) { draw(); }
      };
      video.onerror = () => finish(null);
      timer = setTimeout(() => finish(null), METADATA_TIMEOUT_MS);
      video.src = url;
      // Some mobile preload policies defer loadeddata until a muted play request.
      video.play().catch(() => {});
    }));
  }

  /* A panel needs a local clip: it is read from its File, hashed once and checked like a dropped
   * video. Two files with the same bytes are never both played: the second is left out. With `asset`
   * a local boomerang (see localBoomerangAsset), the panel gets that clip's boomerang variant. */
  async function readLocal(item, controller, asset = item.clip) {
    const local = library.local, clip = item.clip, source = local && local.files.get(clip.id);
    if (!source) throw new Error('not in the chosen library');
    let known = local.checked.get(clip.id);
    if (!known) {
      if (source.file.size !== clip.bytes) throw new Error('the file changed since it was chosen');
      const buffer = await source.file.arrayBuffer();
      if (controller.signal.aborted || library.local !== local) return false;
      const sha256 = hex(await crypto.subtle.digest('SHA-256', buffer));
      const twin = local.owners.get(sha256);
      if (twin !== undefined && twin !== clip.id) throw new Error('the same video as another clip');
      // Reserved before the next await: a second clip with these bytes, read at the same time, now
      // finds this one as its twin instead of also passing the check. The reservation stays even if
      // this clip proves unplayable, since the same bytes could not play under another name either.
      local.owners.set(sha256, clip.id);
      if (!library.probe) library.probe = document.createElement('video');
      const checked = await inspect(source.file, buffer, clip.path, source.type, library.probe,
        {width: clip.width, height: clip.height, duration: clip.duration_seconds});
      if (checked.refusal) throw new Error('not playable');
      known = {sha256, type: checked.type, suffix: mediaSuffix(clip.path, checked.sniff), audioStream: audioStream(buffer),
        codec: checked.sniff.codec ? checked.sniff.codec.label : null, facts: checked.facts, quantized: checked.quantized};
      local.checked.set(clip.id, known);
      rememberDigest(clip.id, sha256);
    }
    if (controller.signal.aborted || library.local !== local) return false;
    if (asset !== clip) return readLocalBoomerang(item, controller, asset, local, source, known);
    Object.assign(item, {file: source.file.slice(0, source.file.size, known.type), type: known.type, suffix: known.suffix,
      size: clip.bytes, sha256: known.sha256, audioStream: known.audioStream, codec: known.codec, asset: null,
      ...known.facts, quantized: known.quantized});
    remember(item);
    return true;
  }

  // ---- Boomerang loops of your own clips, built on this device ----

  /* browser.boomerang.js builds a clip's forward-and-back variant from its File with WebCodecs, only
   * when a panel needs it, one clip at a time, with the progress on that panel. Built variants are kept
   * for the visit (local.boomerangs), up to Boomerang.CACHE_BYTES; past that, the variants of clips not
   * on screen are let go first and built again if a panel needs them. A clip over a cap, or a build
   * that fails, is said in one line and the clip keeps playing forward (library.failedAssets). */
  const Boomerang = root.SimvltaneaBoomerang;
  // A declaration, so the controls can ask before this part of the controller has run.
  function boomerangsAvailable() {
    return Boolean(root.SimvltaneaBoomerang && root.SimvltaneaBoomerang.supported());
  }
  let boomerangQueue = Promise.resolve(), boomerangBuild = null;
  function localBoomerangAsset(clip) {
    const local = library.local;
    if (!clip.local || !local || !boomerangsAvailable()) return null;
    let asset = local.boomerangAssets.get(clip.id);
    if (!asset) { asset = Object.freeze({id: `boomerang-${clip.id}`, local: true}); local.boomerangAssets.set(clip.id, asset); }
    return asset;
  }
  // One build at a time: each waits for the one before it, whatever its outcome.
  function oneBoomerangAtATime(task) {
    const run = boomerangQueue.then(task, task);
    boomerangQueue = run.catch(() => {});
    return run;
  }
  // The build's progress on every panel that shows the clip (only one does, since nothing is duplicated).
  function renderBoomerangProgress() {
    for (const box of stage.querySelectorAll('.loop[data-loop-id]')) {
      const slot = Number(String(box.dataset.loopId).replace('loop-', '')) - 1;
      const item = selection && usingLibrary() ? pool()[selection.loops[slot]] : null;
      const showing = boomerangBuild && item && item.clip && item.clip.id === boomerangBuild.id;
      let badge = box.querySelector(':scope > .loop-build');
      if (!showing) { if (badge) badge.remove(); continue; }
      if (!badge) {
        badge = document.createElement('span'); badge.className = 'loop-build'; badge.setAttribute('role', 'progressbar');
        badge.setAttribute('aria-label', `Panel ${slot + 1}: building its boomerang loop`);
        box.append(badge);
      }
      const percent = boomerangBuild.total ? Math.floor(100 * boomerangBuild.done / boomerangBuild.total) : 0;
      badge.setAttribute('aria-valuenow', String(percent));
      badge.textContent = `Boomerang ${percent}%`;
    }
  }
  // Keep the visit's variants under the cap: the least recently used clips not on screen go first.
  function trimBoomerangs(local) {
    const onScreen = new Set(selectedItems().map(item => item.clip && item.clip.id));
    const kept = keptIds();
    let total = [...local.boomerangs.values()].reduce((sum, built) => sum + built.size, 0);
    for (const [id, built] of local.boomerangs) {
      if (total <= Boomerang.CACHE_BYTES) break;
      if (onScreen.has(id)) continue;
      local.boomerangs.delete(id); total -= built.size;
      // The item/cache also held the same Blob after readLocalBoomerang; keep it while the session or live decks use it.
      const item = library.items.find(entry => entry.clip && entry.clip.id === id);
      if (item && item.asset && item.asset.id === `boomerang-${id}` && !kept.has(item.name)) {
        library.cache.delete(item.name);
        Object.assign(item, {file: null, sha256: null, asset: null});
      }
    }
    return total <= Boomerang.CACHE_BYTES;
  }
  async function readLocalBoomerang(item, controller, asset, local, source, known) {
    const clip = item.clip;
    let built = local.boomerangs.get(clip.id);
    if (!built) {
      const refusal = Boomerang.boomerangRefusal({name: clip.path, frames: known.quantized.frames, bytes: clip.bytes});
      if (refusal) { toast(refusal); throw new Error(refusal); }
      built = await oneBoomerangAtATime(async () => {
        if (controller.signal.aborted || library.local !== local) return null;
        if (local.boomerangs.has(clip.id)) return local.boomerangs.get(clip.id);
        boomerangBuild = {id: clip.id, path: clip.path, done: 0, total: 0};
        renderBoomerangProgress();
        try {
          const result = await Boomerang.buildBoomerang({blob: source.file.slice(0, source.file.size, known.type),
            frames: known.quantized.frames, width: known.facts.width, height: known.facts.height, signal: controller.signal,
            onProgress: ({done, total}) => { Object.assign(boomerangBuild, {done, total}); renderBoomerangProgress(); }});
          const buffer = await result.blob.arrayBuffer();
          const variant = {blob: result.blob, size: buffer.byteLength, sha256: hex(await crypto.subtle.digest('SHA-256', buffer)),
            frames: result.frames, seconds: result.seconds, width: result.width, height: result.height, hasAudio: result.hasAudio};
          if (library.local !== local) return null;
          local.boomerangs.delete(clip.id); local.boomerangs.set(clip.id, variant);
          if (!trimBoomerangs(local)) {
            local.boomerangs.delete(clip.id);
            throw new Error(`${clip.path} keeps playing forward: the boomerang loops on screen already use the ` +
              `${Boomerang.CACHE_BYTES / MIB} MiB kept for them.`);
          }
          return variant;
        } catch (error) {
          if (error.name !== 'AbortError' && !controller.signal.aborted) toast(oneLine(error.message || error));
          throw error;
        } finally {
          boomerangBuild = null;
          renderBoomerangProgress();
        }
      });
      if (!built || controller.signal.aborted || library.local !== local) return false;
    } else {
      // Most recently used last, so the cap lets go of the oldest first.
      local.boomerangs.delete(clip.id); local.boomerangs.set(clip.id, built);
    }
    Object.assign(item, {file: built.blob, type: 'video/webm', suffix: 'webm', size: built.size, sha256: built.sha256,
      audioStream: null, codec: null, width: built.width, height: built.height, duration: built.seconds,
      quantized: quantizeDuration(built.seconds, FPS),
      asset: {...asset, fps: FPS, frame_count: built.frames, duration_seconds: built.seconds, has_audio: built.hasAudio}});
    remember(item);
    return true;
  }

  // ---- Choosing ----

  const inputEntries = list => Array.from(list || [], file => ({path: file.webkitRelativePath || file.name,
    size: file.size, lastModified: file.lastModified, type: file.type, file}));
  const folderOf = list => {
    const first = Array.from(list || []).find(file => file.webkitRelativePath);
    return first ? first.webkitRelativePath.split('/')[0] : 'Your folder';
  };

  async function chooseFolder() {
    if (!handlesAllowed()) { lib.folderInput.click(); return; }
    let handle;
    try { handle = await root.showDirectoryPicker({id: 'simvltanea-library', mode: 'read'}); } catch (error) {
      if (error && error.name === 'AbortError') return;
      // A picker refused by policy: the ordinary folder input works everywhere.
      lib.folderInput.click(); return;
    }
    await openHandles({kind: 'folder', name: handle.name, handle});
  }
  async function chooseFiles() {
    if (!handlesAllowed() || typeof root.showOpenFilePicker !== 'function') { lib.filesInput.click(); return; }
    let handles;
    try {
      handles = await root.showOpenFilePicker({id: 'simvltanea-library', multiple: true, types: [{description: 'Videos',
        accept: {'video/*': ['.mp4', '.m4v', '.mov', '.qt', '.webm', '.mkv']}}]});
    } catch (error) {
      if (error && error.name === 'AbortError') return;
      lib.filesInput.click(); return;
    }
    await openHandles({kind: 'files', name: 'Chosen files', handles});
  }
  async function openHandles(choice) {
    // Ordered by when the choice was made, not by when its (possibly slow) traversal finishes.
    const token = ++localOpening;
    localStatus(`Reading “${choice.name}”…`);
    let entries;
    const cut = localWalk();
    try {
      if (choice.kind === 'folder') entries = await walkDirectory(choice.handle, '', [], 0, cut);
      else {
        entries = [];
        for (const handle of choice.handles) {
          const file = await handle.getFile();
          entries.push({path: file.name, size: file.size, lastModified: file.lastModified, type: file.type, file});
        }
      }
    } catch (error) {
      if (token === localOpening) {
        localStatus(oneLine(`“${choice.name}” could not be read (${error.message || error.name || error}). Choose it again.`));
      }
      return false;
    }
    return token === localOpening ? openLocal(entries, choice, token, cut) : false;
  }

  /* Lists, names and probes the chosen files, builds the manifest and, when any clip can play,
   * puts it on screen. A later choice supersedes an earlier one still being read; `token` is taken
   * when the choice was made, before any folder traversal. */
  async function openLocal(entries, choice, token = ++localOpening, cut = null) {
    if (token !== localOpening) return false;
    const epoch = memoryEpoch;
    if (!root.isSecureContext || !(root.crypto && crypto.subtle)) {
      localStatus('This page needs HTTPS or localhost to read your clips.'); return false;
    }
    const name = localName(choice.name);
    const {files, skipped} = localCandidates(entries, {strip: Boolean(choice.strip), cut});
    const skippedText = localSkippedText(skipped);
    if (!files.length) {
      const message = `No videos found in “${name}”.${skippedText ? ` ${skippedText}` : ''}`;
      localStatus(message); toast(oneLine(message)); return false;
    }
    busy += 1; renderControls();
    try {
      const probed = [], sources = new Map(), fresh = new Map(), digests = new Map();
      let reused = 0, read = 0;
      localProgress = {phase: 'reading', done: 0, total: files.length};
      for (const row of files) {
        if (token !== localOpening) return false;
        localStatus(`Reading ${localProgress.done + 1} of ${files.length}: ${row.path}`);
        const id = await localClipId(row), file = row.source.file;
        const type = blobType(row.path, row.type, null);
        let facts = await readStored('facts', id);
        if (validFacts(facts)) {
          reused += 1;
          // The fingerprint of a clip read on an earlier visit, so a composition of it is found without reading it.
          if (typeof facts.sha256 === 'string' && FINGERPRINT_PATTERN.test(facts.sha256)) digests.set(id, facts.sha256);
        }
        else {
          facts = file ? await probeLocal(file, type) : null;
          read += 1;
          // Kept only once the library is accepted, so a refused choice leaves nothing behind.
          if (facts) fresh.set(id, facts);
        }
        localProgress.done += 1;
        if (!facts) { probed.push({path: row.path, refusal: 'this browser cannot play it'}); continue; }
        probed.push({id, path: row.path, size: row.size, width: facts.width, height: facts.height, duration: facts.duration});
        sources.set(id, {file, type, thumb: facts.thumb instanceof Blob ? facts.thumb : null});
      }
      if (token !== localOpening) return false;
      localProgress.phase = 'idle';
      const manifest = localManifest(name, probed), clips = localLibraryClips(manifest);
      if (!clips) {
        const first = manifest.refused[0];
        const message = `None of the ${plural(files.length, 'video')} in “${name}” can play in this browser` +
          (first ? ` (${first.path}: ${first.reason}).` : '.');
        localStatus(message); toast(oneLine(message)); return false;
      }
      // The page's own start (layouts, and a public library that would replace the field) finishes first.
      await startup.catch(() => {});
      if (token !== localOpening) return false;
      if (!Object.values(familyCounts()).some(counts => counts.length)) { localStatus('The layouts could not be loaded.'); return false; }
      // A composition waiting for its own clips looks for them here, before anything plays.
      const waiting = pendingOwn;
      const opening = waiting ? await findOwnClips(waiting, clips, sources, digests, token) : null;
      if (token !== localOpening) return false;
      useLocalLibrary(manifest, clips, sources, choice, {skipped, reused, read}, opening);
      const local = library.local;
      if (epoch === memoryEpoch && token === localOpening) {
        for (const [id, facts] of fresh) if (epoch === memoryEpoch && token === localOpening) await writeStored('facts', id, facts);
        if (epoch === memoryEpoch && token === localOpening) await rememberChoice(choice, manifest, epoch, token);
        // Fingerprints learned while opening, or by panels that read their clips meanwhile.
        const learned = new Map(opening ? opening.hashed : []);
        if (library.local === local) for (const [id, known] of local.checked) learned.set(id, known.sha256);
        for (const [id, sha256] of learned) if (epoch === memoryEpoch && token === localOpening) await rememberDigest(id, sha256);
      }
      return true;
    } finally {
      if (token === localOpening) localProgress.phase = 'idle';
      busy -= 1; renderControls();
    }
  }

  /* Finds the clips a composition names by fingerprint among the chosen clips: first by the fingerprints
   * remembered from earlier visits, then by reading and hashing the others in path order until every
   * clip is found or the folder is exhausted. Returns each panel's clip index (null when it is missing)
   * and the fingerprints it computed; null when a newer choice superseded this one. */
  async function findOwnClips(record, clips, sources, digests, token) {
    const wanted = new Set(record.own_clips), at = new Map(), hashed = new Map();
    const claim = (index, sha256) => { if (wanted.has(sha256) && !at.has(sha256)) at.set(sha256, index); };
    /* A remembered fingerprint is a hint, never a match (#267): a clip's id is its path, size and modification
     * time, which another folder's different video can share. The clips whose remembered fingerprint is wanted
     * are read first, so the composition's own clips are usually all that is read; each is admitted only by the
     * fingerprint of the bytes read now. Then every other clip is read until all are found. */
    const hinted = clips.map((clip, index) => index).filter(index => wanted.has(digests.get(clips[index].id)));
    const hintedSet = new Set(hinted);
    const order = [...hinted, ...clips.map((clip, index) => index).filter(index => !hintedSet.has(index))];
    for (let step = 0; step < order.length && at.size < wanted.size; step++) {
      const index = order[step], clip = clips[index], source = sources.get(clip.id);
      if (!source || !source.file) continue;
      if (token !== localOpening) return null;
      localProgress = {phase: 'finding', done: step, total: clips.length};
      localStatus(`Looking for this composition’s clips: ${step + 1} of ${clips.length}.`);
      let sha256;
      try { sha256 = hex(await crypto.subtle.digest('SHA-256', await source.file.arrayBuffer())); } catch (error) { continue; }
      hashed.set(clip.id, sha256);
      claim(index, sha256);
    }
    localProgress = {phase: 'idle', done: 0, total: 0};
    return {record, found: record.own_clips.map(sha256 => (at.has(sha256) ? at.get(sha256) : null)), hashed};
  }
  // The fingerprint of a clip, kept beside its remembered thumbnail and duration (only once those are kept).
  async function rememberDigest(id, sha256) {
    const epoch = memoryEpoch, facts = await readStored('facts', id);
    if (epoch === memoryEpoch && validFacts(facts) && facts.sha256 !== sha256) await writeStored('facts', id, {...facts, sha256});
  }
  /* The field of an opened composition of own clips: its roll, family and clips, panel by panel. A
   * missing clip's panel is left out and the others keep their order; no other clip takes its place.
   * Null when none of its clips is here. */
  function ownSelection(opening) {
    const {record, found} = opening;
    const kept = found.map((index, slot) => ({index, slot})).filter(({index}) => index !== null);
    if (!kept.length) return null;
    const loops = kept.map(({index}) => index), family = FAMILY_CODES[record.mix[0]];
    /* The framing comes from the seed alone (seedStyle). It is the framing rollLibrary draws for that seed, so a
     * folder composition saved by any earlier Studio reopens exactly as it was saved; a field of dropped videos
     * is framed by seedStyle when it is made, so it reopens alike too. */
    const chosen = boundedSelection({seed: record.seed >>> 0, style: seedStyle(record.seed), family, panels: loops.length, loops});
    if (!chosen) return null;
    // Muted panels follow their clips when panels are left out.
    const muted = new Set(record.muted_panels.map(panel => panel - 1));
    const slots = kept.slice(0, chosen.loops.length).map(({slot}, at) => (muted.has(slot) ? at : null)).filter(at => at !== null);
    // Each kept panel keeps its own clock, not the clock of the place it moves to (#267), as a record that
    // can still be saved and shared.
    const clocking = clockingApi().keepPanels(record.clocking, kept.slice(0, chosen.loops.length).map(({slot}) => slot),
      found.length, record.seed);
    return {selection: chosen, muted: slots, clocking};
  }

  function useLocalLibrary(manifest, clips, sources, choice, counts, opening = null) {
    for (const job of library.inflight.values()) job.controller.abort();
    if (library.local) for (const url of library.local.thumbs.values()) URL.revokeObjectURL(url);
    const thumbs = new Map();
    for (const [id, source] of sources) if (source.thumb) thumbs.set(id, URL.createObjectURL(source.thumb));
    own.length = 0;
    Object.assign(library, {broken: new Set(), stalled: new Set(), failedAssets: new Set(), cache: new Map(), inflight: new Map(),
      next: null, prefetch: [], local: {name: manifest.name, kind: choice.kind, manifest, files: sources, thumbs,
        checked: new Map(), owners: new Map(), boomerangs: new Map(), boomerangAssets: new Map(), ...counts}});
    // Any choice of a folder settles a composition that was waiting for one.
    pendingOwn = null; droppedOpening = null; renderOwnWait();
    // rollFor must see the chosen library: library rolls consume randomness
    // differently from the built-in composition roll.
    useLibrary(clips);
    const opened = opening ? ownSelection(opening) : null;
    /* Your own clips start as forward loops: their boomerang variants are built only once ↔ is chosen.
     * An opened composition of them keeps the loop direction it was saved with. */
    const direction = opened ? opening.record.loop : 'forward';
    if (loopMode !== direction) {
      loopMode = direction;
      if (root.history && history.replaceState) {
        const params = new URLSearchParams(root.location.search); params.set('loop', loopMode);
        history.replaceState(null, '', `${root.location.pathname}?${params}`);
      }
    }
    manualPopulation = false;
    if (opened) {
      // The opened composition: its seed, roll version, family and clips, as hand edits.
      selection = opened.selection;
      pendingRollVersion = opening.record.roll;
      manualPopulation = true;
      installClocking(opened.clocking);
      mutedPanels.clear();
      for (const slot of opened.muted) mutedPanels.add(slot);
      writeLevels();
    } else {
      // A modest first field, as on load: four strips when the library has them.
      let seed = freshSeed(), rolled = rollFor(seed, ROLL_VERSION);
      const wanted = Math.min(4, available());
      for (let attempt = 0; attempt < 256 && rolled && (rolled.loops.length !== wanted || rolled.family !== 'strips'); attempt++) {
        seed = (seed + 1) >>> 0; rolled = rollFor(seed, ROLL_VERSION);
      }
      selection = rolled;
      pendingRollVersion = ROLL_VERSION;
    }
    writeUrl(null);
    cancelTapPick();
    renderControls(); renderPreview(); renderLocal();
    launch();
    const left = manifest.refused.length + localSkippedCount(counts.skipped);
    let message = `${plural(clips.length, 'clip')} from “${manifest.name}”. Nothing was uploaded.` +
      (left ? ` ${plural(left, 'file')} left out; see Your library.` : '');
    if (opening) {
      const total = opening.found.length, missing = opening.found.filter(index => index === null).length;
      ownOpened = {clips: total, found: opened ? opened.selection.loops.length : 0, missing, read: opening.hashed.size};
      const title = opening.record.name ? `“${opening.record.name}”` : 'The composition';
      message = !opened ? `${missing} of ${total} clips are missing from “${manifest.name}”, so ${title} cannot play here. ` +
        'The folder plays instead; no clip was put in their place.' :
        missing ? `${missing} of ${total} clips are missing from “${manifest.name}”: ` +
          `${missing === 1 ? 'its panel is' : 'their panels are'} left out, and no other clip takes ${missing === 1 ? 'its' : 'their'} place.` :
        `${title} opened with its ${plural(total, 'clip')} from “${manifest.name}”. Nothing was uploaded.`;
    }
    toast(message);
    localStatus(message + (localSkippedText(counts.skipped) ? ` ${localSkippedText(counts.skipped)}` : ''));
  }

  // ---- Remembering ----

  async function rememberChoice(choice, manifest, epoch, token = localOpening) {
    const record = {kind: choice.kind, name: manifest.name, count: manifest.clips.length};
    if (handlesAllowed() && choice.handle) record.handle = choice.handle;
    if (handlesAllowed() && choice.handles) record.handles = choice.handles;
    let kept = await writeStored('choice', 'last', record);
    // A browser that cannot store handles still keeps the name, so it can say what to choose again.
    if (kept === null && (record.handle || record.handles) && epoch === memoryEpoch && token === localOpening) {
      kept = await writeStored('choice', 'last', {kind: record.kind, name: record.name, count: record.count});
    }
    if (epoch !== memoryEpoch) {
      // Forget ran while this was being written: it must not survive.
      await stored('choice', 'readwrite', objects => objects.delete('last'));
      return;
    }
    // A newer opening started meanwhile: its own record (queued after this one) is the one that stays, so
    // this stale opening neither deletes the stored choice nor shows itself as the remembered one.
    if (token !== localOpening) return;
    rememberedChoice = kept === null ? null : record;
    renderLocal();
  }
  async function permitted(record, ask) {
    const handles = record.handle ? [record.handle] : record.handles || [];
    if (!handles.length) return false;
    for (const handle of handles) {
      try {
        let state = handle.queryPermission ? await handle.queryPermission({mode: 'read'}) : 'granted';
        if (state === 'prompt' && ask && handle.requestPermission) state = await handle.requestPermission({mode: 'read'});
        if (state !== 'granted') return false;
      } catch (error) { return false; }
    }
    return true;
  }
  /* On load: a remembered choice the browser still lets the page read opens by itself, unless the
   * address names a composition or the built-ins; otherwise Your library offers to reopen it. */
  async function restoreLocal() {
    const record = await readStored('choice', 'last');
    rememberedChoice = record && typeof record === 'object' && typeof record.name === 'string' ? record : null;
    renderLocal();
    if (library.local || own.length || localOpening) return;
    if (pendingOwn) {
      // A composition of own clips: a folder the browser still lets the page read opens by itself.
      if (rememberedChoice && handlesAllowed() && await permitted(rememberedChoice, false)) {
        if (!library.local && !own.length && !localOpening) await openHandles(rememberedChoice);
        return;
      }
      const message = `This composition plays ${plural(pendingOwn.own_clips.length, 'clip')} of your own. ` +
        `Choose or drop the same ${pendingOwn.own_clips.length === 1 ? 'video' : 'videos'}, or press O and ` +
        `${rememberedChoice && handlesAllowed() && (rememberedChoice.handle || rememberedChoice.handles) ?
          'reopen' : 'choose'} the folder that holds ${pendingOwn.own_clips.length === 1 ? 'it' : 'them'}.`;
      toast(message); localStatus(message); renderOwnWait();
      return;
    }
    if (!rememberedChoice) return;
    const params = new URLSearchParams(search);
    const named = params.has('seed') || params.has('mix') || params.get('gen') === '1';
    if (!named && handlesAllowed() && await permitted(rememberedChoice, false)) {
      if (!library.local && !own.length && !localOpening) await openHandles(rememberedChoice);
      return;
    }
    toast(`Your library “${rememberedChoice.name}” is remembered: press O to ${
      handlesAllowed() && (rememberedChoice.handle || rememberedChoice.handles) ? 'reopen' : 'choose'} it again.`);
  }

  // ---- The dialog ----

  function localStatus(text) { lib.status.textContent = text; }
  function renderLocal() {
    const handles = handlesAllowed() && Boolean(rememberedChoice && (rememberedChoice.handle || rememberedChoice.handles));
    lib.memory.textContent = localMemory({handles: handlesAllowed(), storage: storageWorks}).text;
    lib.remembered.hidden = !rememberedChoice;
    lib.reopen.hidden = !handles;
    if (rememberedChoice) {
      const what = `“${rememberedChoice.name}” (${plural(rememberedChoice.count || 0, 'clip')})`;
      const open = library.local && library.local.name === rememberedChoice.name;
      lib.rememberedText.textContent = open ? `Remembered: ${what}.` : handles ?
        `Remembered: ${what}. Reopen it, or choose another folder.` :
        `Last time: ${what}. Choose it again to play it; its thumbnails and durations are remembered.`;
    }
    const local = library.local;
    if (!local) { lib.clips.replaceChildren(); return; }
    const playing = new Set(usingLibrary() && selection ? selection.loops.map(index => library.clips[index] && library.clips[index].id) : []);
    lib.clips.replaceChildren(...library.clips.map((clip, index) => {
      const item = document.createElement('li'), label = document.createElement('span');
      const url = local.thumbs.get(clip.id);
      let picture;
      if (url) {
        picture = document.createElement('img');
        picture.src = url; picture.alt = ''; picture.loading = 'lazy'; picture.decoding = 'async';
      } else {
        picture = document.createElement('span'); picture.className = 'lib-blank';
      }
      label.className = 'lib-name'; label.textContent = clip.path;
      item.title = clip.path;
      item.append(picture, label, document.createTextNode(formatClock(clip.duration_seconds) +
        (library.broken.has(index) ? ' · left out' : '')));
      if (playing.has(clip.id)) item.dataset.playing = 'true';
      return item;
    }));
  }
  // Outlines the clips on screen in an open list, without rebuilding it.
  function markLocal() {
    const playing = new Set(usingLibrary() && selection ? selection.loops : []);
    Array.from(lib.clips.children).forEach((item, index) => {
      if (playing.has(index)) item.dataset.playing = 'true'; else delete item.dataset.playing;
    });
  }
  function localSnapshot() {
    const local = library.local;
    return {name: local.name, kind: local.kind, clips: library.clips.length, refused: local.manifest.refused.slice(),
      skipped: {...local.skipped}, reused: local.reused, read: local.read, thumbnails: local.thumbs.size,
      checked: local.checked.size, manifest: localManifestText(local.manifest),
      paths: library.clips.map(clip => clip.path), durations: library.clips.map(clip => clip.duration_seconds),
      remembered: rememberedChoice ? {kind: rememberedChoice.kind, name: rememberedChoice.name, count: rememberedChoice.count,
        handles: Boolean(rememberedChoice.handle || rememberedChoice.handles)} : null,
      memory: localMemory({handles: handlesAllowed(), storage: storageWorks}).mode, progress: {...localProgress}};
  }

  lib.folder.addEventListener('click', () => { chooseFolder(); });
  lib.files.addEventListener('click', () => { chooseFiles(); });
  lib.folderInput.addEventListener('change', () => {
    const chosen = Array.from(lib.folderInput.files);
    lib.folderInput.value = '';
    if (chosen.length) openLocal(inputEntries(chosen), {kind: 'folder', name: folderOf(chosen), strip: true});
  });
  lib.filesInput.addEventListener('change', () => {
    const chosen = Array.from(lib.filesInput.files);
    lib.filesInput.value = '';
    if (chosen.length) openLocal(inputEntries(chosen), {kind: 'files', name: 'Chosen files'});
  });
  lib.reopen.addEventListener('click', async () => {
    const record = rememberedChoice;
    if (!record) return;
    if (!await permitted(record, true)) {
      localStatus(`This browser did not allow reading “${record.name}” again. Choose it again instead.`); return;
    }
    await openHandles(record);
  });
  lib.forget.addEventListener('click', async () => {
    memoryEpoch += 1;
    localOpening += 1;
    await stored('choice', 'readwrite', objects => objects.delete('last'));
    await stored('facts', 'readwrite', objects => objects.clear());
    rememberedChoice = null;
    renderLocal();
    localStatus('Forgotten. Nothing about your clips is kept in this browser now.');
    lib.folder.focus();
  });
  lib.close.addEventListener('click', () => ui.libraryDialog.close());
  ui.library.addEventListener('click', () => {
    setAbout(false);
    database().then(renderLocal);
    renderLocal();
    if (!localOpening || localProgress.phase === 'idle') localStatus(library.local ? `Playing “${library.local.name}”.` : '');
    ui.libraryDialog.showModal();
    ui.library.setAttribute('aria-expanded', 'true'); wake();
  });
  ui.libraryDialog.addEventListener('close', () => {
    ui.library.setAttribute('aria-expanded', 'false'); ui.library.focus(); wake();
  });

  // ---- Finite lives and ecological competition ------------------------------------

  function deckEnergy(node, deck) {
    const asset = deck.item.asset;
    if (!node.energyMeter) node.energyMeter = mixApi().createEnergyMeter();
    if (asset && Array.isArray(asset.rms_envelope) && asset.rms_envelope.length) {
      return node.energyMeter.envelope(asset, deck.media.currentTime);
    }
    const audio = node.audio;
    if (audio && audio.analyser && sound.unlocked) {
      audio.analyser.getFloatTimeDomainData(audio.samples);
      let power = 0;
      for (const value of audio.samples) power += value * value;
      const rms = Math.sqrt(power / audio.samples.length);
      return node.energyMeter.analyser(rms);
    }
    return .4;
  }
  function sourceEnergy(node) {
    const audible = node.decks.filter(deck => deck.item && deck.media && deck.weight > 0);
    return audible.length ? Math.max(...audible.map(deck => deckEnergy(node, deck) * deck.weight)) : .4;
  }

  function ecologyTick(time, dt) {
    renderPanelMarks();
    tickClocks(time);
    if (!live.ready || !selection) return;
    const published = usingLibrary(), automaticSources = published || own.length > 0;
    residents.length = 0; currentLogicalIds.clear();
    for (const node of live.nodes.values()) {
      if (!node.item || !node.media) continue;
      let model = residentModels.get(node);
      if (!model) { model = {}; residentModels.set(node, model); }
      // Equal uploaded bytes may reuse a library resident and its metadata.
      // Personal cooldowns still follow the admitted content digest.
      const logicalId = published ? node.item.clip?.id || node.item.sha256 : node.item.sha256;
      currentLogicalIds.add(logicalId); model.logicalId = logicalId;
      model.id = node.id; model.index = node.ordinal - 1; model.clipKey = node.item.sha256;
      model.duration = node.media.duration || node.item.duration || node.item.quantized.seconds;
      model.age = node.birthTime === undefined ? node.media.currentTime : time - node.birthTime;
      model.energy = sourceEnergy(node);
      model.hasAudio = builtins.includes(node.item) || (node.item.asset?.has_audio ?? Boolean(node.item.audioStream));
      model.resting = node.resting; model.pending = node.busy || live.draining || pendingSelection;
      if (node.cell) {
        const rect = node.cell.rect.map(fraction);
        model.x = rect[0] + rect[2] / 2; model.y = rect[1] + rect[3] / 2;
      }
      residents.push(model);
    }
    for (const id of previousLogicalIds) if (!currentLogicalIds.has(id)) succession.depart(id, time);
    const spareIds = previousLogicalIds; previousLogicalIds = currentLogicalIds; currentLogicalIds = spareIds;
    const eligible = automaticSources && pool().some((item, index) => !selection.loops.includes(index) &&
      (!published || !library.broken.has(index)) && succession.eligible(item.clip?.id || item.sha256, time));
    const out = ecosystem.step(time, dt, residents, {
      enabled: evolving && !hold && !calm && automaticSources, manualCount: manualPopulation,
      effects: filtersEnabled && !calm, effectSettings,
      // Admission grows the local pool before its final selection is ready.
      canReplace: eligible && !ecologicalRequest && !pendingSelection && busy === 0,
      canRest: !ecologicalRequest && busy === 0,
    });
    let leadingProminence = 0;
    for (let i = 0; i < residents.length; i++) {
      if (residents[i].hasAudio && !residents[i].resting)
        leadingProminence = Math.max(leadingProminence, out.prominence[i]);
    }
    // Each panel's loudness now, from its clip's envelope; a muted or resting panel takes no part.
    const Mix = mixApi(), levels = residents.map(model => {
      const node = live.nodes.get(model.id);
      if (model.resting || mutedPanels.has(model.index) || !node?.media) return null;
      // Through a clip change the incoming deck sounds too: the panel's level is its loudest deck at its weight.
      return Mix.panelLevelDb(node.decks.filter(deck => deck.item && deck.media)
        .map(deck => ({asset: deck.item.asset, seconds: deck.media.currentTime, weight: deck.weight})));
    });
    const ducking = ducker.step(residents.map(model => model.index), levels, interaction, dt);
    lastDucking = new Array(residents.length).fill(1);
    residents.forEach((model, i) => { if (model.index >= 0 && model.index < lastDucking.length) lastDucking[model.index] = ducking[i]; });
    for (let i = 0; i < residents.length; i++) {
      const node = live.nodes.get(residents[i].id);
      // Solo/tied leaders stay open; quieter rivals yield spectral space.
      const spectralPriority = !residents[i].hasAudio || residents[i].resting ? 0
        : leadingProminence > 0 ? out.prominence[i] / leadingProminence : 1;
      live.setTargetGain(node.id, out.gains[i] * ducking[i]);
      live.setPresence(node.id, out.presence[i], spectralPriority);
    }
    if (selection.family === 'strips' && !calm && time - lastSpaceTime >= .05 &&
        residents.length === selection.loops.length && !live.draining) {
      live.applyTerritory?.(out.space.subarray(0, residents.length));
      lastSpaceTime = time;
    }
    if (out.requests.length && !ecologicalRequest) {
      const request = out.requests[0];
      ecologicalRequest = request;
      if (request.type === 'replace') {
        const index = request.index, previous = selection;
        const others = previous.loops.filter((_, at) => at !== index);
        const cooling = [];
        pool().forEach((item, index) => {
          if (!succession.eligible(item.clip?.id || item.sha256, time)) cooling.push(index);
        });
        const [fresh] = moreLoops(others, 1, previous.family, [previous.loops[index], ...cooling], succession.random);
        if (fresh === undefined) {
          ecosystem.settle(request, false, time); ecologicalRequest = null; return;
        }
        const next = replaceSelectionItem(previous, index, fresh);
        rememberPanelClip(index, previous.loops[index]);
        selection = next; renderControls();
        launch({atLoopBoundary: true, shareMix: true}).then(ok => {
          ecosystem.settle(request, ok, live.clock.simTime);
        }).finally(() => { if (ecologicalRequest === request) ecologicalRequest = null; });
      } else {
        live.setResting(request.id, request.type === 'rest');
        ecosystem.settle(request, true, time); ecologicalRequest = null;
      }
    }
  }

  function renderActivity() {
    ui.effects.setAttribute('aria-pressed', String(filtersEnabled && filtersAvailable()));
    ui.effects.disabled = !filtersAvailable();
    ui.filterTune.disabled = !filtersAvailable();
    ui.effects.title = calm ? 'Filters paused in calm mode' : !filtersAvailable() ?
      'Filters unavailable for this preview' : filtersEnabled ? 'Filters on' : 'Filters off';
    ui.activity.setAttribute('aria-label', evolving ? 'Hold changes' : 'Let it evolve');
    ui.activity.setAttribute('aria-pressed', String(!evolving));
    ui.activity.title = evolving ? 'Hold changes' : 'Let it evolve';
    ui.activity.textContent = evolving ? '∞' : 'Ⅱ';
    ui.loopMode.hidden = !usingLibrary() ||
      !(library.local ? boomerangsAvailable() : library.clips.some(clip => clip.variants));
    ui.loopMode.setAttribute('aria-label', loopMode === 'boomerang' ? 'Play forward loops' : 'Play boomerang loops');
    ui.loopMode.title = loopMode === 'boomerang' ? 'Boomerang loops' : 'Forward loops';
    ui.loopMode.textContent = loopMode === 'boomerang' ? '↔' : '→';
  }
  ui.activity.addEventListener('click', () => {
    evolving = !evolving;
    const params = new URLSearchParams(root.location.search);
    if (evolving) params.delete('evolve'); else params.set('evolve', '0');
    const query = params.toString();
    history.replaceState(null, '', `${root.location.pathname}${query ? `?${query}` : ''}`);
    renderActivity();
    announce(evolving ? 'Changes allowed: the field evolves.' : 'Changes held.');
  });
  ui.effects.addEventListener('click', () => {
    if (!filtersAvailable()) return;
    filtersEnabled = !filtersEnabled;
    live.setEffects(filtersEnabled);
    const params = new URLSearchParams(root.location.search); params.set('fx', filtersEnabled ? '1' : '0');
    history.replaceState(null, '', `${root.location.pathname}?${params}`);
    renderActivity();
    announce(filtersEnabled ? 'Filters on.' : 'Filters off.');
  });
  const filterControls = [
    ['attackSeconds', 'fx-attack', 1, ' s'], ['tail', 'fx-tail', 100, '%'],
    ['gainDepth', 'fx-gain', 100, '%'], ['lowpassDepth', 'fx-lowpass', 100, '%'],
    ['brightnessDepth', 'fx-brightness', 100, '%'], ['saturationDepth', 'fx-saturation', 100, '%'],
    ['blurPx', 'fx-blur', 1, ' px'],
  ];
  function renderFilterSettings() {
    for (const [key, id, scale, unit] of filterControls) {
      const value = Number((effectSettings[key] * scale).toFixed(2));
      $(`#${id}`).value = String(value); $(`#${id}-value`).textContent = `${value}${unit}`;
    }
    $('#fx-curve').value = effectSettings.curve;
  }
  function applyFilterSettings(patch) {
    effectSettings = live.setEffectSettings(patch);
    const query = effectSettingsSearch(root.location.search, effectSettings);
    history.replaceState(null, '', `${root.location.pathname}${query ? `?${query}` : ''}`);
    renderFilterSettings();
  }
  for (const [key, id, scale] of filterControls) {
    $(`#${id}`).addEventListener('input', event => applyFilterSettings({[key]: Number(event.target.value) / scale}));
  }
  $('#fx-curve').addEventListener('change', event => applyFilterSettings({curve: event.target.value}));
  // How strongly the panels listen to each other: the slider, its readout and ?listen follow one value.
  function renderInteraction() {
    const slider = $('#mix-listen'), readout = $('#mix-listen-value');
    if (!slider || !readout) return;
    if (document.activeElement !== slider) slider.value = String(interaction);
    readout.textContent = interaction === mixApi().INTERACTION_DEFAULT ? 'Off' : `${interaction}%`;
  }
  function setInteraction(value) {
    const next = mixApi().normalizeInteraction(value);
    if (next === null || next === interaction) { renderInteraction(); return; }
    interaction = next;
    if (root.history && history.replaceState) {
      const params = new URLSearchParams(root.location.search);
      if (interaction === mixApi().INTERACTION_DEFAULT) params.delete('listen'); else params.set('listen', String(interaction));
      const query = params.toString();
      history.replaceState(null, '', `${root.location.pathname}${query ? `?${query}` : ''}`);
    }
    renderInteraction();
  }
  if ($('#mix-listen')) {
    $('#mix-listen').addEventListener('input', event => setInteraction(Number(event.target.value)));
    renderInteraction();
  }
  $('#fx-reset').addEventListener('click', () => applyFilterSettings(root.SimvltaneaPresence.DEFAULT_SETTINGS));

  // ---- Clocking: each panel's rate as a ratio of a master, its phase, and a display of the cycles ----

  const CLOCK_PARAMS = ['clock', 'cr', 'cycle', 'ratios', 'phases', 'drift', 'dmax'];
  // The clocks of the panels now on screen, in panel order, or null when clocking is off.
  function currentClocks() {
    // Seeded phases and drift are drawn from the composition's seed: the roll's seed, which the address carries.
    if (!clocking || !selection) return null;
    // Any other change of population (a new roll, a family) that the clocking cannot play turns the clocking
    // off, says why, and takes it out of the address, so every panel is back at rate 1, the ticks that call
    // this keep running, and a shared link still reproduces what is on screen.
    try { return clockingApi().resolveClocks(clocking, selection.loops.length, selection.seed); }
    catch (error) { clockingUnplayable(error); return null; }
  }
  function clockingUnplayable(error) {
    const reason = String(error && error.message || error);
    clocking = null; clockEpoch = null; clockToken++;
    writeClockingUrl(); renderClockingSettings();
    toast(`Clocking off for ${plural(selection.loops.length, 'panel')}: ${reason}.`);
  }
  const rationalNumber = value => { const [num, den = '1'] = String(value).split('/'); return Number(num) / Number(den); };
  const clockSeconds = () => (clockEpoch === null ? 0 : Math.max(0, live.clock.simTime - clockEpoch));
  /* Bring every panel onto its clock. A deck is set once per clock (its rate, and its position on the
   * panel's clock: offset + elapsed * rate, wrapped at the clip's end); a new clocking starts a new clock
   * for every panel at once, so their phases stand exactly as written. Off returns every deck to rate 1. */
  function tickClocks(time) {
    const clocks = currentClocks();
    if (!clocks) {
      if (clockEpoch !== null) { clockEpoch = null; clockToken++; }
      for (const node of live.nodes.values()) for (const deck of node.decks) {
        if (deck.media.playbackRate !== 1 || deck.media.defaultPlaybackRate !== 1) {
          deck.media.defaultPlaybackRate = 1; deck.media.playbackRate = 1;
          const voice = liveVoices.get(deck);
          if (voice && voice.item) Object.assign(voice, {period: voice.item.quantized.seconds,
            offset: live.clock.simTime - deck.media.currentTime});
        }
      }
      renderCycles(time);
      return;
    }
    // Seeded phases and drift follow the seed: a shuffle (a new seed) draws new clocks, so every panel starts
    // again on them, including one that kept its clip.
    if (clockEpoch !== null && clockingApi().isSeeded(clocking) && clockSeed !== selection.seed) {
      clockEpoch = null; clockToken++;
    }
    if (clockEpoch === null) {
      // The clock starts once every panel shows a frame, so panels that loaded at different moments still
      // start together.
      if (!live.ready || !live.nodes.size || [...live.nodes.values()].some(node => !node.active || node.active.media.readyState < 1)) {
        renderCycles(time); return;
      }
      clockEpoch = live.clock.simTime; clockToken++; clockSeed = selection.seed;
    }
    const elapsed = clockSeconds();
    for (const node of live.nodes.values()) {
      const index = Number(String(node.id).replace('loop-', '')) - 1, clock = clocks[index];
      for (const deck of node.decks) {
      if (!clock || !deck || !deck.media || !deck.url || deck.enteredAt === null) continue;
      const mark = clockAligned.get(deck);
      if (mark && mark.token === clockToken && mark.url === deck.url && mark.offset === clock.offset) continue;
      const media = deck.media, duration = media.duration;
      if (media.readyState < 1 || !Number.isFinite(duration) || duration <= 0) continue;
      const rate = rationalNumber(clock.rate), local = rationalNumber(clock.offset) + elapsed * rate;
      media.defaultPlaybackRate = rate; media.playbackRate = rate;
      media.currentTime = ((local % duration) + duration) % duration;
      clockAligned.set(deck, {token: clockToken, url: deck.url, offset: clock.offset});
      // A built-in loop's voice follows its picture: its period shrinks with the rate.
      const voice = liveVoices.get(deck);
      if (voice && voice.item) Object.assign(voice, {period: voice.item.quantized.seconds / rate,
        offset: live.clock.simTime - media.currentTime / rate});
      }
    }
    renderCycles(time);
  }
  function clockingSnapshot() {
    const clocks = currentClocks();
    return {record: clocking, shown: cyclesShown, epoch: clockEpoch, seconds: clocks ? clockSeconds() : null,
      clocks, rates: [...live.nodes.values()].map(node => (node.active ? node.active.media.playbackRate : null)),
      // A built-in loop's generated voice: its period and its loop's length at rate 1 (null without one).
      voices: [...live.nodes.values()].map(node => {
        const voice = node.active ? liveVoices.get(node.active) : null;
        return voice && voice.item ? {period: voice.period, seconds: voice.item.quantized.seconds} : null;
      })};
  }
  // The address follows the clocking, so a link always reproduces it.
  function writeClockingUrl() {
    if (!root.history || !history.replaceState) return;
    const params = new URLSearchParams(root.location.search);
    for (const key of CLOCK_PARAMS) params.delete(key);
    for (const [key, value] of clockingApi().clockingSearchEntries(clocking)) params.set(key, value);
    const query = params.toString();
    history.replaceState(null, '', `${root.location.pathname}${query ? `?${query}` : ''}`);
  }
  // Clocking from an opened composition, or chosen: the address and the dialog follow it.
  function installClocking(record) {
    clocking = record;
    // A new clocking starts a new clock for every panel; off returns every deck to rate 1 at once.
    if (clocking) { clockEpoch = null; clockToken++; } else { clockEpoch = null; clockToken++; tickClocks(live.clock.simTime); }
    writeClockingUrl(); renderClockingSettings();
  }
  function setClocking(record) {
    installClocking(record);
    toast(clocking ? `Clocking ${clocking.mode}.` : 'Clocking off.');
  }

  /* The cycle display: one row per panel with a bar of where its clock is in its cycle, the cycles it has
   * completed and its ratio; in sync mode, how long until every loop is back at its starting phase. */
  const cyclesList = $('#cycles-list'), cyclesHead = $('#cycles-head');
  function setCyclesShown(on) {
    cyclesShown = Boolean(on);
    ui.cycles.hidden = !cyclesShown;
    const box = $('#clk-show');
    if (box) box.checked = cyclesShown;
    cyclesDrawnAt = -1;
    renderCycles(live.clock.simTime);
    toast(cyclesShown ? 'Cycle display on.' : 'Cycle display off.');
  }
  function renderCycles(time) {
    if (!cyclesShown) return;
    if (cyclesDrawnAt >= 0 && Math.abs(time - cyclesDrawnAt) < 0.1) return;
    cyclesDrawnAt = time;
    const clocks = currentClocks();
    if (!clocks) {
      cyclesHead.textContent = 'Clocking off: each loop plays at its own length. Press G to set the clocks.';
      cyclesList.replaceChildren();
      return;
    }
    const API = clockingApi(), length = API.cycleLocal(clocking);
    const realign = clocking.mode === 'sync' ? API.realignmentSeconds(clocks.map(clock => clock.rate), length) : null;
    const seconds = rationalNumber;
    cyclesHead.textContent = `${clocking.mode === 'sync' ? 'Sync' : 'Free'}: master cycle ${seconds(clocking.cycle_seconds)} s` +
      (realign ? `; every loop is back at its start every ${Number(seconds(realign).toFixed(3))} s` : '; free clocks need not meet again') +
      (clockEpoch === null ? '; waiting for every panel' : '');
    const positions = API.displayPositions(clocks, length, clockSeconds());
    const rows = cyclesList.children;
    while (rows.length > positions.length) rows[rows.length - 1].remove();
    positions.forEach((position, index) => {
      let row = rows[index];
      if (!row) {
        row = document.createElement('li');
        row.innerHTML = '<span class="cyc-name"></span><span class="cyc-bar"><span class="cyc-fill"></span></span><span class="cyc-text"></span>';
        cyclesList.append(row);
      }
      row.querySelector('.cyc-name').textContent = `${index + 1}`;
      row.querySelector('.cyc-fill').style.width = `${(position.phase * 100).toFixed(1)}%`;
      row.querySelector('.cyc-text').textContent = `×${clocks[index].ratio}` +
        (clocks[index].drift !== '0' ? ` (${clocks[index].drift} drift)` : '') + ` · cycle ${position.cycle}`;
      row.setAttribute('aria-label', `Panel ${index + 1}: ${Math.floor(position.phase * 100)}% through cycle ${position.cycle}, ratio ${clocks[index].ratio}`);
    });
  }

  // The settings dialog: what a person types is checked exactly as a composition file's clocking is.
  const clk = {mode: $('#clk-mode'), master: $('#clk-master'), cycle: $('#clk-cycle'), ratios: $('#clk-ratios'),
    phases: $('#clk-phases'), drift: $('#clk-drift'), driftRow: $('#clk-drift-row'), status: $('#clk-status'),
    phasesSeeded: $('#clk-phases-seeded'), driftSeeded: $('#clk-drift-seeded'), driftSeededRow: $('#clk-drift-seeded-row'),
    driftMax: $('#clk-dmax'), driftMaxRow: $('#clk-dmax-row'),
    apply: $('#clk-apply'), off: $('#clk-off'), show: $('#clk-show'), close: $('#clk-close')};
  // Seeded phases or drift take the place of the typed list: its field is then read-only, and drift_max shows.
  function renderSeededChoices() {
    const free = clk.mode.value === 'free';
    clk.driftRow.hidden = !free; clk.driftSeededRow.hidden = !free;
    clk.phases.disabled = clk.phasesSeeded.checked;
    clk.drift.disabled = clk.driftSeeded.checked;
    clk.driftMaxRow.hidden = !(free && clk.driftSeeded.checked);
  }
  function renderClockingSettings() {
    const API = clockingApi(), value = clocking || {...API.DEFAULTS, mode: 'sync'};
    clk.mode.value = clocking ? clocking.mode : 'off';
    clk.master.value = value.master_rate; clk.cycle.value = value.cycle_seconds;
    clk.ratios.value = value.ratios.join(', ');
    clk.phasesSeeded.checked = value.phases === API.SEEDED;
    clk.phases.value = value.phases === API.SEEDED ? API.DEFAULTS.phases.join(', ') :
      value.phases === 'even' ? 'even' : value.phases.join(', ');
    clk.driftSeeded.checked = value.drift === API.SEEDED;
    clk.drift.value = value.drift === API.SEEDED ? API.DEFAULTS.drift.join(', ') : value.drift.join(', ');
    clk.driftMax.value = value.drift_max || API.DEFAULTS.drift_max;
    renderSeededChoices();
    clk.show.checked = cyclesShown;
  }
  function readClockingSettings() {
    const API = clockingApi(), mode = clk.mode.value;
    if (mode === 'off') return null;
    const list = (input, key) => {
      const value = API.parseListText(input.value, key);
      if (value === null) throw new API.ClockingError(`the clocking setting ${key} is out of range`);
      return value;
    };
    const input = {mode, master_rate: clk.master.value.trim(), cycle_seconds: clk.cycle.value.trim(),
      ratios: list(clk.ratios, 'ratios'), phases: clk.phasesSeeded.checked ? API.SEEDED : list(clk.phases, 'phases')};
    if (mode === 'free') {
      input.drift = clk.driftSeeded.checked ? API.SEEDED : list(clk.drift, 'drift');
      if (input.drift === API.SEEDED) input.drift_max = clk.driftMax.value.trim();
    }
    return API.normalizeClocking(input);
  }
  clk.mode.addEventListener('change', () => { renderSeededChoices(); clk.status.textContent = ''; });
  clk.phasesSeeded.addEventListener('change', () => { renderSeededChoices(); clk.status.textContent = ''; });
  clk.driftSeeded.addEventListener('change', () => { renderSeededChoices(); clk.status.textContent = ''; });
  clk.apply.addEventListener('click', () => {
    let record;
    try { record = readClockingSettings(); } catch (error) {
      clk.status.textContent = `Not applied: ${error.message}.`; return;
    }
    setClocking(record);
    clk.status.textContent = record ? 'Applied. Every panel starts its clock now.' : 'Clocking is off.';
  });
  clk.off.addEventListener('click', () => { setClocking(null); clk.status.textContent = 'Clocking is off.'; });
  clk.show.addEventListener('change', () => setCyclesShown(clk.show.checked));
  clk.close.addEventListener('click', () => ui.clockingDialog.close());
  ui.clockingOpen.addEventListener('click', () => {
    setAbout(false); renderClockingSettings(); clk.status.textContent = '';
    ui.clockingDialog.showModal(); ui.clockingOpen.setAttribute('aria-expanded', 'true'); wake();
  });
  ui.clockingDialog.addEventListener('close', () => {
    ui.clockingOpen.setAttribute('aria-expanded', 'false'); ui.clockingOpen.focus(); wake();
  });
  $('#fx-close').addEventListener('click', () => ui.filterDialog.close());
  ui.filterTune.addEventListener('click', () => {
    if (!filtersAvailable()) return;
    setAbout(false); renderFilterSettings(); renderInteraction(); ui.filterDialog.showModal();
    ui.filterTune.setAttribute('aria-expanded', 'true'); wake();
  });
  ui.filterDialog.addEventListener('close', () => {
    ui.filterTune.setAttribute('aria-expanded', 'false'); ui.filterTune.focus(); wake();
  });
  ui.loopMode.addEventListener('click', () => {
    clearTimeout(repairTimer); clearTimeout(panelRepairTimer); panelRepairBudget = null; deferredHeld.clear(); cancelTapPick();
    loopMode = loopMode === 'boomerang' ? 'forward' : 'boomerang';
    for (const job of library.inflight.values()) job.controller.abort();
    library.inflight.clear(); library.cache.clear(); library.broken.clear(); library.stalled.clear(); library.prefetch = []; library.next = null;
    library.items = library.clips.map((clip, index) => ({name: clip.id, index, clip, file: null, sha256: null}));
    if (selection) selection = {...selection, retained: new Map()};
    const params = new URLSearchParams(root.location.search); params.set('loop', loopMode);
    history.replaceState(null, '', `${root.location.pathname}?${params}`);
    renderActivity(); launch({shareMix: true, repair: {attempts: LOOP_MODE_REPAIR_ATTEMPTS}});
    announce(loopMode === 'boomerang' ? 'Boomerang loops.' : 'Forward loops.');
  });

  // ---- Controls -------------------------------------------------------------------

  function renderControls() {
    renderActivity();
    const families = Object.keys(layout.families);
    const current = Array.from(ui.families.children, button => button.dataset.family).join(' ');
    if (current !== families.join(' ')) {
      ui.families.replaceChildren(...families.map(name => {
        const button = document.createElement('button');
        button.type = 'button'; button.dataset.family = name; button.setAttribute('role', 'radio');
        button.setAttribute('aria-label', layout.families[name].label);
        button.innerHTML = ICONS[name] || ICONS.file;
        return button;
      }));
    }
    for (const button of ui.families.children) {
      const on = Boolean(selection) && button.dataset.family === selection.family;
      button.setAttribute('aria-checked', String(on)); button.tabIndex = on || !selection ? 0 : -1;
    }
    const count = selection ? selection.loops.length : 0;
    const counts = selection ? layout.families[selection.family].counts.filter(value => value <= available()) : [];
    ui.panels.textContent = String(count || '');
    ui.panels.setAttribute('aria-label', `${plural(count, 'panel')}`);
    ui.fewer.disabled = !counts.some(value => value < count);
    ui.more.disabled = !counts.some(value => value > count) && !(own.length && selection &&
      layout.families[selection.family].counts.some(value => value > count));
    studio.dataset.family = selection ? selection.family : '';
    studio.dataset.panels = String(count);
    studio.dataset.busy = busy > 0 ? 'true' : 'false';
    if (library.local && ui.libraryDialog.open) markLocal();
  }
  ui.families.addEventListener('click', event => {
    const button = event.target.closest('button[data-family]');
    if (!button || !selection) return;
    // The checked family cycles to the next, so one visible icon suffices on a narrow phone.
    const names = Object.keys(layout.families);
    setFamily(button.dataset.family !== selection.family ? button.dataset.family :
      names[(names.indexOf(selection.family) + 1) % names.length]);
  });
  ui.families.addEventListener('keydown', event => {
    if (!['ArrowLeft', 'ArrowRight', 'ArrowUp', 'ArrowDown'].includes(event.key)) return;
    event.preventDefault(); event.stopPropagation();
    const buttons = Array.from(ui.families.children), at = buttons.indexOf(document.activeElement);
    const next = buttons[(at + (event.key === 'ArrowLeft' || event.key === 'ArrowUp' ? -1 : 1) + buttons.length) % buttons.length];
    setFamily(next.dataset.family); next.focus();
  });
  // A shuffle the visitor asks for says what it rolled; a refused one has already said why in a toast.
  function shuffle() {
    const before = selection;
    roll();
    if (selection && selection !== before) {
      announce(`Shuffled: ${plural(selection.loops.length, 'panel')}, ${familyLabel(selection.family, layout.own && layout.own.name)} layout.`);
    }
  }
  ui.shuffle.addEventListener('click', shuffle);
  ui.fewer.addEventListener('click', () => selection && setCount(selection.loops.length - 1));
  ui.more.addEventListener('click', () => selection && setCount(selection.loops.length + 1));
  ui.fullscreen.hidden = !document.fullscreenEnabled;
  function toggleFullscreen() {
    if (!document.fullscreenEnabled) return;
    if (document.fullscreenElement) document.exitFullscreen().catch(() => {});
    else document.documentElement.requestFullscreen().catch(() => {});
  }
  ui.fullscreen.addEventListener('click', toggleFullscreen);
  document.addEventListener('fullscreenchange', () => {
    ui.fullscreen.setAttribute('aria-label', document.fullscreenElement ? 'Exit full screen' : 'Full screen');
  });

  function togglePlay() {
    togglePlayState();
    announce(!paused && !hold ? 'Playing.' : 'Paused.');
  }
  function togglePlayState() {
    const r = runtime();
    if (hold) { hold = false; paused = false; studio.classList.remove('held'); unlock(); launch({fade: false}); sync(); return; }
    if (!r || !r.ready) {
      paused = !paused;
      if (r) { if (paused) r.pause(); else r.play().catch(() => {}); }
      sync(); return;
    }
    if (r.running) { paused = true; r.pause(); }
    else { paused = false; r.play().catch(() => {}); }
    sync();
  }
  window.addEventListener('message', event => {
    if (event.source !== window.parent || event.origin !== location.origin || event.data?.type !== 'simvltanea:pause') return;
    paused = true; const r = runtime(); if (r) r.pause(); sync();
  });
  ui.play.addEventListener('click', togglePlay);
  ui.start.addEventListener('click', togglePlay);
  // The welcome's main button: whatever state the field is in, it ends up playing with sound.
  ui.welcomePlay.addEventListener('click', () => {
    if (hold || paused) togglePlay();
    unlock();
    if (sound.muted) { sound.muted = false; renderSound(); applyVolume(); }
    dismissWelcome();
  });

  /* Every first gesture turns the sound on; the page itself never needs one to play. A mouse button or a
   * key grants the page its user activation as it goes down, a finger or a pen only as it lifts, so a
   * touch unlocks on pointerup: an AudioContext resumed on a touch pointerdown stays suspended. */
  const firstGesture = event => {
    if (sound.unlocked && (!live.audio.context || live.audio.context.state === 'running')) return;
    if (event.type === 'pointerdown' && event.pointerType && event.pointerType !== 'mouse') return;
    if (event.type === 'pointerup' && (!event.pointerType || event.pointerType === 'mouse')) return;
    if (event.target.closest && event.target.closest('#speaker, #about, #help, #filter-settings, #filter-tune, ' +
      '#compositions, #compositions-open, #library, #library-open, #clocking-settings, #clocking-open, #cycles')) return;
    if (event.type === 'keydown' && (event.ctrlKey || event.metaKey || event.altKey || event.key === 'Tab' ||
      event.key === 'Shift' || event.key === 'Escape')) return;
    if (event.type === 'keydown' && (event.key === 'm' || event.key === 'M')) return;  // M itself turns sound on
    if (event.type === 'keydown' && (event.key === '?' || event.key === 'x' || event.key === 'X' ||
      event.key === 's' || event.key === 'S' || event.key === 'o' || event.key === 'O' || event.key === 'g' || event.key === 'G' ||
      event.key === 'd' || event.key === 'D')) return;  // help, panel mute, compositions, your library and clocking stay silent
    if (unlock()) announce('Sound on.');
    if ((event.type === 'pointerdown' || event.type === 'pointerup') && ui.frame.contains(event.target)) consumeClick = true;
    // The first Space only turns the sound on; it does not also pause.
    if (event.type === 'keydown' && event.code === 'Space' && !hold &&
      !(event.target.closest && event.target.closest(INTERACTIVE))) { event.preventDefault(); event.stopImmediatePropagation(); }
  };
  let consumeClick = false, touchTapTaken = false;
  /* The first touch only turns the sound on: the press that began while sound was locked (the first finger
   * down; the gesture tracker follows only that one) makes no gesture either, a swipe or a hold included.
   * Only that finger's own lift or cancel ends it: lifting a second finger leaves it pending. */
  let lockedPress = null;
  const touchesDown = new Set();
  window.addEventListener('pointerdown', firstGesture, true);
  window.addEventListener('pointerdown', event => {
    if (!event.pointerType || event.pointerType === 'mouse') return;
    if (!touchesDown.size) lockedPress = sound.unlocked ? null : event.pointerId;
    touchesDown.add(event.pointerId);
  }, true);
  window.addEventListener('pointerup', firstGesture, true);
  const touchLifted = event => {
    if (!event.pointerType || event.pointerType === 'mouse') return;
    touchesDown.delete(event.pointerId);
    // Cleared after this lift's own handlers, so the gesture its lift completes is still consumed.
    if (event.pointerId === lockedPress) setTimeout(() => { if (lockedPress === event.pointerId) lockedPress = null; }, 0);
  };
  window.addEventListener('pointerup', touchLifted, true);
  window.addEventListener('pointercancel', touchLifted, true);
  window.addEventListener('keydown', firstGesture, true);

  // A tap on a panel rerolls that panel; the runtime's own stage click (play/pause) never fires.
  ui.frame.addEventListener('click', event => {
    event.stopPropagation();
    // A finger's swipe, hold or waking tap has already been handled; its trailing click does nothing more.
    if (touchTapTaken) { touchTapTaken = false; consumeClick = false; return; }
    if (hold) { consumeClick = false; togglePlay(); return; }
    if (consumeClick) { consumeClick = false; return; }
    // The preview layer ignores the pointer, so its panels are found by position.
    const box = event.target.closest('.loop') || Array.from(ui.preview.children).find(item => {
      const rect = item.getBoundingClientRect();
      return event.clientX >= rect.left && event.clientX < rect.right && event.clientY >= rect.top && event.clientY < rect.bottom;
    });
    const index = box ? Number(String(box.dataset.loopId || '').replace('loop-', '')) - 1 : -1;
    // The tapped panel becomes the one the panel keys act on.
    if (index >= 0) { chosenPanel = index; rerollPanel(index); }
  }, true);

  // ---- Export: the composition on screen, as one video file with its sound --------------------

  /* Built-in loops export as their drawings and generated voices (never the in-page recordings, which
   * differ from load to load); a library clip or your own video exports from its admitted bytes. The plan
   * is compiled for the export's length from the composition and its seed: the seed sets each loop's
   * phase and the strips' slice windows, so the same composition and seed give the same cut. */
  const Export = root.SimvltaneaExport;
  const exportState = {running: false, phase: 'idle', done: 0, total: 0, message: '', format: '', container: null, file: null, controller: null, url: null,
    safety: null};
  async function builtinDigest(item) {
    if (!item.exportSha) item.exportSha = hex(await crypto.subtle.digest('SHA-256', new TextEncoder().encode(`simvltanea-builtin:${item.name}`)));
    return item.exportSha;
  }
  // The longest any of a built-in loop's voice events sounds, as sing() shapes them (a pad lasts 1.3 periods).
  function voiceLength(item) {
    const period = item.quantized.seconds;
    return Math.max(0, ...(VOICES[item.name] || []).map(event => (event.type === 'pad' ? period * 1.3 :
      event.type === 'breath' ? period : event.type === 'swell' ? period * 0.9 : event.type === 'tick' ? 0.09 :
        (event.decay || 0) + 0.05)));
  }
  function builtinVoice(item) {
    const period = item.quantized.seconds, events = VOICES[item.name] || [];
    /* Events whose onset falls in the segment, and, for a loop's first segment, those in the `lead` seconds
     * before it: a voice that began before the export's starting phase is still sounding when it starts. */
    return (context, out, segment) => {
      const from = segment.offset, until = from + (segment.end - segment.start) * segment.rate;
      const earliest = from - (segment.lead || 0) * segment.rate;
      for (let cycle = Math.floor(earliest / period); cycle * period < until; cycle++) {
        for (const event of events) {
          const at = (cycle + event.at) * period;
          if (at >= earliest && at < until) sing(context, out(), event, segment.start + (at - from) / segment.rate, period);
        }
      }
    };
  }
  /* The file is held to the same flash limit as the screen, calm mode's when calm mode is on
   * (browser.safety.js). `limitFlashes: false` is a switch for tests only: it shows that the same
   * composition flashes in a file written without the limit. */
  async function exportComposition({seconds, width, height, onProgress = () => {}, signal = null, limitFlashes = true} = {}) {
    const request = Export.exportRequest({seconds, width, height});
    // The composition as it is now: an evolving field may move on while the export renders.
    const sel = selection;
    if (!sel) throw new Export.ExportError('There is no composition to export yet.');
    const items = selectedItems(sel);
    if (!items.length || items.some(item => !builtins.includes(item) && !(item.file && item.sha256)))
      throw new Export.ExportError('Wait until every panel is playing, then export.');
    const C = compiler(), seed = sel.seed >>> 0;
    const digests = await Promise.all(items.map(item => (builtins.includes(item) ? builtinDigest(item) : item.sha256)));
    const sourcesIn = items.map((item, index) => ({id: `source-${index + 1}`,
      path: `media/${digests[index]}.${builtins.includes(item) ? 'webm' : item.suffix}`, sha256: digests[index], kind: 'video',
      duration: item.quantized.duration}));
    const ids = items.map((_, index) => `loop-${index + 1}`);
    const entry = arrangement(sel);
    const named = new Set(entry.layouts.portrait.cells.map(cell => cell.loop));
    const layouts = named.size === ids.length && ids.every(id => named.has(id)) ? entry.layouts : C.bindLayouts(entry.layouts, ids);
    // Clocked, every panel starts its clock at its phase and runs at its rate, as on screen; unclocked, the
    // export's own seeded offsets spread the loops.
    const clocks = clocking ? clockingApi().resolveClocks(clocking, items.length, sel.seed) : null;
    const offsets = clocks ? clocks.map(clock => clock.offset) : Export.exportOffsets(seed, items.map(item => item.quantized.frames));
    const input = {sources: sourcesIn, frames: request.frames, fps: FPS, seed, layouts,
      loops: sourcesIn.map((source, index) => ({id: ids[index], source: source.id, offset: offsets[index],
        ...(clocks ? {rate: clocks[index].rate} : {})}))};
    if (entry.slice) input.slice = entry.slice;
    let plan;
    try { plan = C.compile(input); }
    catch (error) {
      throw new Export.ExportError(/span resource guard/.test(error.message || '') ?
        `These loops are too short to export ${seconds} seconds at once; choose a shorter length.` :
        oneLine(`This composition could not be prepared for export (${error.message || error}).`));
    }
    const sources = new Map(items.map((item, index) => [`source-${index + 1}`, builtins.includes(item) ?
      {draw: VISUALS[item.name], period: item.quantized.seconds, voice: builtinVoice(item),
        preroll: voiceLength(item)} : {blob: item.file}]));
    // Each panel as live: about 1/sqrt(N), its own level (J K), its clip's loudness match; a muted panel is silent.
    const match = root.SimvltaneaLiveAudio && root.SimvltaneaLiveAudio.loudnessGain;
    const mix = {volume: sound.volume, gains: items.map((item, index) => (mutedPanels.has(index) ? 0 :
      fraction(loopGain(items.length)) * panelLevel(index) * (match && item.asset ? match(item.asset) : 1)))};
    // Panels that listen to each other yield in the file exactly as computed from their envelopes over
    // the export's own timeline (its seed sets where each loop starts), so the same composition and
    // seed give the same ducking.
    if (interaction !== mixApi().INTERACTION_DEFAULT) {
      mix.automation = mixApi().duckingTrack(plan.tracks.map((track, index) => ({asset: items[index].asset || null,
        segments: Export.trackSegments(plan, track), muted: mutedPanels.has(index)})), interaction, request.seconds);
      mix.automationHz = mixApi().ENVELOPE_HZ;
    }
    const result = await Export.renderExport({plan, sources, request, mix, seed, onProgress, signal, calm, limitFlashes});
    const sha256 = hex(await crypto.subtle.digest('SHA-256', await result.blob.arrayBuffer()));
    return {...result, sha256, seed, plan: {state_sha256: plan.state_sha256, frames: plan.frames}};
  }

  const exportUi = {dialog: $('#export-settings'), seconds: $('#export-seconds'), shape: $('#export-shape'), size: $('#export-size'),
    seed: $('#export-seed'), format: $('#export-format'), progress: $('#export-progress'), status: $('#export-status'),
    flashes: $('#export-flashes'), start: $('#export-start'),
    cancel: $('#export-cancel'), save: $('#export-save'), close: $('#export-close')};
  const exportRequestFromDialog = () => ({seconds: Number(exportUi.seconds.value),
    ...Export.sizeFor(exportUi.shape.value, Number(exportUi.size.value))});
  function renderExport() {
    const running = exportState.running;
    for (const control of [exportUi.seconds, exportUi.shape, exportUi.size, exportUi.start]) control.disabled = running;
    exportUi.cancel.hidden = !running;
    exportUi.progress.hidden = !running && exportState.phase !== 'done';
    exportUi.progress.value = exportState.total ? exportState.done / exportState.total : 0;
    exportUi.status.textContent = exportState.message;
    if (exportUi.flashes) {
      exportUi.flashes.textContent = exportState.safety ? Export.flashSummaryLine(exportState.safety) : '';
      exportUi.flashes.hidden = !exportState.safety;
    }
    if (exportUi.format) exportUi.format.textContent = exportState.format;
    exportUi.save.hidden = !exportState.file;
    if (exportState.file) { exportUi.save.href = exportState.url; exportUi.save.download = exportState.file.name;
      exportUi.save.textContent = `Save ${exportState.file.name} (${formatMiB(exportState.file.blob.size)})`; }
    exportUi.seed.textContent = selection ? `Seed ${selection.seed >>> 0}: the same composition and seed give the same file.` : '';
  }
  function renderSizes() {
    const shape = exportUi.shape.value, chosen = exportUi.size.value || '720';
    exportUi.size.replaceChildren(...Export.sizeChoices(shape).map(choice => {
      const option = document.createElement('option'); option.value = String(choice.short); option.textContent = choice.label;
      return option;
    }));
    exportUi.size.value = chosen;
  }
  function clearExportFile() {
    if (exportState.url) URL.revokeObjectURL(exportState.url);
    exportState.url = null; exportState.file = null;
  }
  async function checkExportSupport() {
    let request;
    try { request = Export.exportRequest(exportRequestFromDialog()); }
    catch (error) { Object.assign(exportState, {message: error.message, format: '', container: null}); exportUi.start.disabled = true; renderExport(); return false; }
    const support = await Export.exportSupport(request.width, request.height);
    if (exportState.running) return support.ok;
    // Which file this browser writes at this size, and why, stays in view next to the Export button.
    Object.assign(exportState, {message: support.ok ? '' : support.message, format: support.ok ? support.note : '',
      container: support.ok ? support.container : null});
    renderExport();
    exportUi.start.disabled = !support.ok;
    return support.ok;
  }
  async function startExport() {
    if (exportState.running) return;
    clearExportFile();
    const controller = new AbortController();
    Object.assign(exportState, {running: true, phase: 'sound', done: 0, total: 0, message: 'Rendering the sound…', controller,
      safety: null});
    renderExport();
    try {
      const request = exportRequestFromDialog();
      const result = await exportComposition({...request, signal: controller.signal, onProgress: ({phase, done, total}) => {
        Object.assign(exportState, {phase, done, total, message: phase === 'sound' ? 'Rendering the sound…' :
          phase === 'file' ? 'Writing the file…' : `Frame ${done} of ${total} (${Math.floor(100 * done / total)}%)`});
        renderExport();
      }});
      exportState.file = result; exportState.url = URL.createObjectURL(result.blob); exportState.safety = result.safety;
      Object.assign(exportState, {phase: 'done', message: `Done: ${request.seconds} seconds at ${request.width} × ${request.height}.`});
    } catch (error) {
      const cancelled = error && error.name === 'AbortError';
      Object.assign(exportState, {phase: cancelled ? 'cancelled' : 'failed', done: 0,
        message: cancelled ? 'Export cancelled.' : oneLine(error && error.message || String(error))});
      if (!cancelled) toast(exportState.message);
    } finally {
      exportState.running = false; exportState.controller = null;
      renderExport();
      if (exportState.file) exportUi.save.focus();
    }
  }
  function openExport() {
    if (!exportUi.dialog || exportUi.dialog.open) return;
    setAbout(false);
    if (!exportState.running && !exportState.file) exportUi.shape.value = orientationNow();
    renderSizes(); renderExport();
    exportUi.dialog.showModal();
    ui.exportButton.setAttribute('aria-expanded', 'true'); wake();
    if (!exportState.running) checkExportSupport();
  }
  if (exportUi.dialog) {
    ui.exportButton.addEventListener('click', openExport);
    exportUi.close.addEventListener('click', () => exportUi.dialog.close());
    exportUi.shape.addEventListener('change', () => { renderSizes(); checkExportSupport(); });
    exportUi.size.addEventListener('change', checkExportSupport);
    exportUi.seconds.addEventListener('input', checkExportSupport);
    exportUi.start.addEventListener('click', startExport);
    exportUi.cancel.addEventListener('click', () => exportState.controller && exportState.controller.abort());
    // The export keeps running behind a closed dialog; reopening shows its progress.
    exportUi.dialog.addEventListener('close', () => {
      ui.exportButton.setAttribute('aria-expanded', 'false'); ui.exportButton.focus(); wake();
    });
  }

  const INTERACTIVE = 'button,input,select,textarea,a[href],[role="radio"],[role="slider"]';

  // ---- Keyboard: every control has a key; the panel keys act on one chosen panel ----

  /* The chosen panel is marked only once the keyboard has been used for a panel key, and the mark
   * disappears at the next pointer press, so nothing changes for mouse and touch visitors. */
  // Panels muted from a link (?mute=1.3, numbered from one); renderPanelMarks drops any beyond the count.
  const mutedPanels = new Set(compositionFromSearch(search).muted_panels.map(panel => panel - 1));
  /* Each panel's own volume, 0 to 1 in steps of PANEL_LEVEL_STEP; a panel not listed plays at 1.
   * Like mute, a level belongs to the slot and outlives the clips that pass through it. */
  const panelLevels = new Map(), PANEL_LEVEL_STEP = 0.1;
  const panelLevel = slot => panelLevels.has(slot) ? panelLevels.get(slot) : 1;
  let chosenPanel = 0;
  function panelBoxes() { return ui.frame.querySelectorAll('.loop[data-loop-id]'); }
  function renderPanelMarks() {
    const count = selection ? selection.loops.length : 0;
    let dropped = false;
    for (const slot of [...mutedPanels]) if (slot >= count && count) { mutedPanels.delete(slot); dropped = true; }
    if (dropped) writeLevels();
    for (const slot of [...panelLevels.keys()]) if (slot >= count && count) panelLevels.delete(slot);
    if (chosenPanel >= count) chosenPanel = Math.max(0, count - 1);
    for (const node of live.slots.values()) {
      live.setMuted(node.id, mutedPanels.has(node.ordinal - 1));
      live.setLevel(node.id, panelLevel(node.ordinal - 1));
    }
    renderPanelVolume();
    const keyboard = studio.dataset.keyboard === 'true';
    for (const box of panelBoxes()) {
      const slot = Number(String(box.dataset.loopId).replace('loop-', '')) - 1;
      const chosen = keyboard && slot === chosenPanel ? 'true' : null, muted = mutedPanels.has(slot) ? 'true' : null;
      if ((box.dataset.chosen || null) !== chosen) { if (chosen) box.dataset.chosen = chosen; else delete box.dataset.chosen; }
      if ((box.dataset.muted || null) !== muted) { if (muted) box.dataset.muted = muted; else delete box.dataset.muted; }
    }
  }
  function choosePanel(index) {
    if (!selection) return false;
    const count = selection.loops.length;
    if (index < 0 || index >= count) { toast(`There ${count === 1 ? 'is' : 'are'} ${plural(count, 'panel')}.`); return false; }
    chosenPanel = index; studio.dataset.keyboard = 'true';
    renderPanelMarks();
    toast(`Panel ${index + 1} of ${count}${mutedPanels.has(index) ? ', muted' : ''}.`);
    return true;
  }
  function movePanel(step) {
    if (!selection) return;
    const count = selection.loops.length;
    choosePanel(studio.dataset.keyboard === 'true' ? (chosenPanel + step + count) % count : chosenPanel);
  }
  function toggleMutePanel(index = chosenPanel, byKey = true) {
    if (!selection || index < 0 || index >= selection.loops.length) return;
    if (byKey) studio.dataset.keyboard = 'true';
    // A mute made while a composition waits for the rest of its videos is kept when they arrive (openDropped).
    if (droppedOpening) droppedOpening.mutesEdited = true;
    if (mutedPanels.has(index)) mutedPanels.delete(index); else mutedPanels.add(index);
    renderPanelMarks();
    writeLevels();
    if (recordMode === 'canvas') fallbackAudio();
    toast(`Panel ${index + 1} ${mutedPanels.has(index) ? 'muted' : 'unmuted'}.`);
  }
  function renderPanelVolume() {
    if (!ui.panelVolume) return;
    const label = `Panel ${chosenPanel + 1} volume`, value = String(Math.round(panelLevel(chosenPanel) * 100));
    if (ui.panelVolume.getAttribute('aria-label') !== label) ui.panelVolume.setAttribute('aria-label', label);
    if (ui.panelVolume.title !== label) ui.panelVolume.title = label;
    if (ui.panelVolume.value !== value) ui.panelVolume.value = value;
  }
  // Levels are kept on the 0.1 grid, so repeated steps never drift and the same keys give the same mix.
  function setPanelLevel(index, level, announce = true) {
    if (!selection || index < 0 || index >= selection.loops.length) return;
    const value = Math.round(Math.max(0, Math.min(1, level)) * 100) / 100;
    if (value === 1) panelLevels.delete(index); else panelLevels.set(index, value);
    renderPanelMarks();
    if (recordMode === 'canvas') fallbackAudio();
    if (announce) toast(`Panel ${index + 1} volume ${Math.round(value * 100)}%${mutedPanels.has(index) ? ' (muted)' : ''}.`);
  }
  function stepPanelLevel(direction) {
    if (!selection) return;
    studio.dataset.keyboard = 'true';
    const steps = Math.round(panelLevel(chosenPanel) / PANEL_LEVEL_STEP) + direction;
    setPanelLevel(chosenPanel, steps * PANEL_LEVEL_STEP);
  }
  if (ui.panelVolume) {
    ui.panelVolume.addEventListener('input', () => setPanelLevel(chosenPanel, Number(ui.panelVolume.value) / 100, false));
    ui.panelVolume.addEventListener('change', () => setPanelLevel(chosenPanel, Number(ui.panelVolume.value) / 100));
  }
  function panelClip(direction) {
    if (!selection) return;
    studio.dataset.keyboard = 'true'; renderPanelMarks();
    stepPanelClip(chosenPanel, direction);
  }
  function cycleFamily(step = 1) {
    if (!selection) return;
    const names = Object.keys(layout.families);
    if (names.length < 2) { toast(`Layout: ${familyLabel(selection.family, layout.own && layout.own.name)} is the only one.`); return; }
    const next = names[(names.indexOf(selection.family) + step + names.length) % names.length];
    setFamily(next);
    toast(`Layout: ${familyLabel(next, layout.own && layout.own.name)}.`);
  }
  // A key that stands for a button presses that button, so both paths share one behaviour; never a set-aside one.
  const press = button => () => { if (!button.hidden && !button.disabled && !button.closest('[inert]')) button.click(); };
  window.addEventListener('pointerdown', () => {
    if (studio.dataset.keyboard) { delete studio.dataset.keyboard; renderPanelMarks(); }
  }, true);

  // The help overlay lists these, in this order; each entry is [keys shown, what they do, keys handled, action].
  const KEYS = [
    ['Space', 'Play or pause'],
    ['R', 'Shuffle', ['r'], shuffle],
    ['↑ ↓ ← → or + −', 'More or fewer panels'],
    ['L', 'Next layout (strips, authored)', ['l'], () => cycleFamily()],
    ['B', 'Boomerang or forward loops, when offered', ['b'], press(ui.loopMode)],
    ['H', 'Hold changes or let it evolve', ['h'], press(ui.activity)],
    ['E', 'Filters on or off', ['e'], press(ui.effects)],
    ['T', 'Filter settings', ['t'], press(ui.filterTune)],
    ['G', 'Clocking: rates and phases of the panels', ['g'], press(ui.clockingOpen)],
    ['D', 'Show or hide where each loop is in its cycle', ['d'], () => setCyclesShown(!cyclesShown)],
    ['1–9, 0', 'Choose panel 1 to 10', ['1', '2', '3', '4', '5', '6', '7', '8', '9', '0'],
      key => choosePanel(key === '0' ? 9 : Number(key) - 1)],
    ['[ ]', 'Previous or next panel', ['[', ']'], key => movePanel(key === '[' ? -1 : 1)],
    ['N or .', 'Next clip in the chosen panel', ['n', '.'], () => panelClip(1)],
    ['P or ,', 'Previous clip in the chosen panel', ['p', ','], () => panelClip(-1)],
    ['X', 'Mute or unmute the chosen panel', ['x'], () => toggleMutePanel()],
    ['J K', 'Chosen panel quieter or louder', ['j', 'k'], key => stepPanelLevel(key === 'j' ? -1 : 1)],
    ['M', 'All sound on or off', ['m'], toggleSound],
    ['O', 'Your library: play a folder of your own clips', ['o'], press(ui.library)],
    ['S', 'Save, open or share this composition', ['s'], press(ui.compositions)],
    ['V', 'Export this composition as a video with sound', ['v'], press(ui.exportButton)],
    ['F', 'Full screen', ['f'], toggleFullscreen],
    ['C', 'Calm mode on or off', ['c'], () => setCalm(!calm)],
    ['?', 'Show or hide these keys', ['?'], () => setAbout(ui.about.hidden, true)],
    ['Esc', 'Close this list'],
  ];
  const keyActions = {
    ArrowRight: () => selection && setCount(selection.loops.length + 1),
    ArrowUp: () => selection && setCount(selection.loops.length + 1),
    ArrowLeft: () => selection && setCount(selection.loops.length - 1),
    ArrowDown: () => selection && setCount(selection.loops.length - 1),
    '+': () => selection && setCount(selection.loops.length + 1),
    '=': () => selection && setCount(selection.loops.length + 1),
    '-': () => selection && setCount(selection.loops.length - 1),
  };
  for (const [, , keys, action] of KEYS) for (const key of keys || []) keyActions[key] = () => action(key);
  const REPEATABLE = new Set(['ArrowLeft', 'ArrowRight', '[', ']', 'j', 'k']);
  // The help overlay lists the play modes, each with what it does (#285).
  const modeList = $('#mode-list');
  if (modeList) {
    modeList.replaceChildren(...Object.entries(playApi().descriptions()).flatMap(([name, text]) => {
      const term = document.createElement('dt'), detail = document.createElement('dd');
      term.textContent = name; detail.textContent = text;
      if (name === playMode) term.dataset.playing = 'true';
      return [term, detail];
    }));
  }
  const keyList = $('#key-list');
  if (keyList) {
    keyList.replaceChildren(...KEYS.flatMap(([keys, label]) => {
      const term = document.createElement('dt'), detail = document.createElement('dd');
      term.textContent = keys; detail.textContent = label;
      return [term, detail];
    }));
  }

  document.addEventListener('keydown', event => {
    // The trouble panel sets every control aside (inert); no key may reach them past it.
    if (!ui.trouble.hidden) return;
    if (ui.filterDialog.open || ui.compositionDialog.open || ui.libraryDialog.open || ui.clockingDialog.open ||
      (exportUi.dialog && exportUi.dialog.open)) return;
    if (event.ctrlKey || event.metaKey || event.altKey || event.isComposing) return;
    const inControl = event.target.closest && event.target.closest(INTERACTIVE);
    const key = event.key.length === 1 ? event.key.toLowerCase() : event.key;
    if (key === 'Escape' && !ui.about.hidden) { setAbout(false); return; }
    if (key === 'Escape' && !ui.welcome.hidden) { dismissWelcome(); return; }
    if (event.code === 'Space') {
      if (inControl) return;
      event.preventDefault();
      if (!event.repeat) togglePlay();
      return;
    }
    if (event.repeat && !REPEATABLE.has(key)) return;
    if (!keyActions[key] || (key.startsWith('Arrow') && event.target.closest && event.target.closest('input'))) return;
    // Arrow keys inside the layout radio group move between its radios instead.
    if (key.startsWith('Arrow') && ui.families.contains(event.target)) return;
    event.preventDefault();
    keyActions[key]();
  }, true);

  // ---- Touch: a finger on a panel taps, holds or swipes (browser.touch.js reads the gesture) ----

  /* Only fingers and pens go through the tracker; a mouse keeps its click. A tap still reaches the panel's
   * click (a new clip), except the tap that wakes faded controls, which only shows them, as a mouse
   * movement would. A swipe sideways swaps the panel's clip (next, or back to the previous one), a hold
   * mutes or unmutes the panel and a swipe up or down changes the layout mode. */
  const touchGestures = root.SimvltaneaTouch;
  let idleAtTouch = false, lastGesture = null, touchPointer = false;
  function panelIndexAt(x, y) {
    const boxes = [...ui.frame.querySelectorAll('#stage .loop[data-loop-id]'), ...ui.preview.children];
    const box = boxes.find(item => {
      const rect = item.getBoundingClientRect();
      return x >= rect.left && x < rect.right && y >= rect.top && y < rect.bottom;
    });
    return box ? Number(String(box.dataset.loopId || box.dataset.posterId || '').replace('loop-', '')) - 1 : -1;
  }
  function onGesture(gesture) {
    const action = touchGestures.actionFor(gesture), index = panelIndexAt(gesture.x, gesture.y);
    lastGesture = action;
    if (lockedPress !== null) { touchTapTaken = true; return; }
    if (action === 'reroll') { if (idleAtTouch) touchTapTaken = true; return; }
    touchTapTaken = true;
    if (!selection || action === null) return;
    if (action === 'next-layout' || action === 'previous-layout') { cycleFamily(action === 'next-layout' ? 1 : -1); return; }
    if (index < 0 || index >= selection.loops.length) return;
    chosenPanel = index;
    if (action === 'mute') { toggleMutePanel(index, false); return; }
    const direction = action === 'next-clip' ? 1 : -1;
    renderPanelMarks();
    stepPanelClip(index, direction);
    toast(`Panel ${index + 1}: ${direction > 0 ? 'next' : 'previous'} clip.`);
  }
  const gestureTracker = touchGestures ? touchGestures.createTracker({onGesture}) : null;
  const fingered = event => event.pointerType && event.pointerType !== 'mouse';
  // Window capture runs before the document's wake(), so the idle state is read as it was before the touch.
  window.addEventListener('pointerdown', event => {
    touchPointer = fingered(event);
    if (!touchPointer) return;
    touchTapTaken = false;
    idleAtTouch = studio.classList.contains('idle');
  }, true);
  if (gestureTracker) {
    ui.frame.addEventListener('pointerdown', event => {
      if (fingered(event)) gestureTracker.down(event.pointerId, event.clientX, event.clientY, event.timeStamp);
    });
    ui.frame.addEventListener('pointermove', event => {
      if (fingered(event)) gestureTracker.move(event.pointerId, event.clientX, event.clientY);
    });
    ui.frame.addEventListener('pointerup', event => {
      if (fingered(event)) gestureTracker.up(event.pointerId, event.clientX, event.clientY, event.timeStamp);
    });
    ui.frame.addEventListener('pointercancel', event => { if (fingered(event)) gestureTracker.cancel(event.pointerId); });
  }
  // A long press would otherwise open the browser's menu for the video under the finger.
  ui.frame.addEventListener('contextmenu', event => { if (touchPointer) event.preventDefault(); });

  /* Turning the device: the runtime picks the other authored layout by itself and keeps every loop. Here
   * a press in progress is dropped (its coordinates no longer mean the same panel), the controls are
   * shown, and the space the bottom controls take is measured again for the first-screen cards. */
  function measureDock() {
    const bar = `${Math.ceil(ui.bar.getBoundingClientRect().height)}px`;
    if (studio.style.getPropertyValue('--bar') !== bar) studio.style.setProperty('--bar', bar);
    const tops = [ui.bar, ui.corner].filter(node => node && !node.hidden)
      .map(node => node.getBoundingClientRect().top).filter(top => top > root.innerHeight / 2);
    const dock = tops.length ? Math.max(0, Math.ceil(root.innerHeight - Math.min(...tops))) : 0;
    const value = `${dock}px`;
    if (studio.style.getPropertyValue('--dock') !== value) studio.style.setProperty('--dock', value);
    fitFirstScreen();
  }
  function turned() {
    // The press is dropped, and so is the click its lift would bring.
    if (gestureTracker && gestureTracker.active()) { gestureTracker.cancel(); touchTapTaken = true; }
    studio.dataset.orientation = orientationNow();
    measureDock();
    wake();
  }
  studio.dataset.orientation = orientationNow();
  if (root.ResizeObserver) {
    const dockWatch = new ResizeObserver(measureDock);
    dockWatch.observe(ui.bar); dockWatch.observe(ui.corner);
  }
  root.addEventListener('resize', measureDock);
  root.addEventListener('orientationchange', turned);
  const portraitQuery = root.matchMedia ? matchMedia('(orientation: portrait)') : null;
  portraitQuery?.addEventListener?.('change', turned);
  measureDock();

  const gestureList = $('#gesture-list'), welcomeTouch = $('#welcome-touch');
  for (const list of [gestureList, welcomeTouch]) {
    if (!list || !touchGestures) continue;
    const rows = list === welcomeTouch ? touchGestures.GESTURES.slice(0, 4) : touchGestures.GESTURES;
    list.replaceChildren(...rows.flatMap(([gesture, label]) => {
      const term = document.createElement('dt'), detail = document.createElement('dd');
      term.textContent = gesture; detail.textContent = label;
      return [term, detail];
    }));
  }

  // ---- Compositions: save under a name, reopen, share as a link or a small file -----

  // ?vol, ?mute and ?name follow the levels and the name, so the address always reproduces the field.
  function writeLevels() {
    if (!root.history || !history.replaceState) return;
    const params = new URLSearchParams(root.location.search), volume = Math.round(sound.volume * 100);
    if (volume === DEFAULT_VOLUME) params.delete('vol'); else params.set('vol', String(volume));
    const muted = [...mutedPanels].sort((a, b) => a - b).map(slot => slot + 1);
    if (muted.length) params.set('mute', muted.join('.')); else params.delete('mute');
    if (compositionTitle) params.set('name', compositionTitle); else params.delete('name');
    const query = params.toString();
    if (query !== root.location.search.replace(/^\?/, '')) {
      history.replaceState(null, '', `${root.location.pathname}${query ? `?${query}` : ''}`);
    }
  }
  let storage = null;
  try { storage = root.localStorage || null; } catch (error) { storage = null; }
  const shelf = createCompositionShelf(storage);

  /* Why the field on screen cannot be a composition, or null when it can. Clips from your library
   * (a chosen folder or files) can: they are named by fingerprint. Dropped videos and layout files cannot. */
  function unshareable() {
    // Dropped or picked videos are named by fingerprint (#288); a layout file is not a clip and stays out.
    if (selection && selection.family === OWN_FAMILY) {
      return 'Layout files stay on this device, so a composition that uses one cannot be saved or shared.';
    }
    if (pendingOwn) return 'This composition is waiting for its clips: choose the folder that holds them first.';
    if (!selection || layout.loading) return 'The composition is still starting. Try again in a moment.';
    if (exportFailure || pendingSelection) return 'The composition is still settling. Try another edit first.';
    if (own.length && !selectedItems().every(item => FINGERPRINT_PATTERN.test(item.sha256 || ''))) {
      return 'The composition is still starting. Try again in a moment.';
    }
    // Videos dropped after a folder was chosen play instead of it: they are named by their own fingerprints.
    if (library.local && !own.length && !(itemsReady(selectedItems()) &&
        selectedItems().every(item => library.local.checked.has(item.clip.id)))) return 'The composition is still starting. Try again in a moment.';
    return null;
  }
  /* The field on screen as a record. The roll and the hand edits come from the address, which the
   * page writes only once a composition is on screen, so they always agree with each other. */
  function currentComposition() {
    const base = compositionFromSearch(root.location.search);
    const count = selection.loops.length;
    /* Clips from your library are named only by the SHA-256 of their bytes, panel by panel; ?mix then
     * carries the family and the panel count. Never a name, path, size or date. */
    // Videos dropped or picked one by one (#288) are named the same way, by the SHA-256 computed when each was added;
    // they play instead of a folder chosen before them, so they are what is named.
    const dropped = own.length > 0, local = dropped ? null : library.local;
    // A clip's own fingerprint, not that of a boomerang variant built from it on the device.
    // A dropped video has no clip id; only a clip of a folder (a boomerang variant's source) is looked up by one.
    const originalFingerprint = item => {
      const id = item.clip?.id;
      if (id === undefined || id === null) return item.sha256;
      return library.local?.checked.get(id)?.sha256 ?? own.find(candidate => candidate.clip?.id === id)?.sha256 ?? item.sha256;
    };
    const fingerprints = local ? selectedItems().map(item => local.checked.get(item.clip.id)?.sha256 ?? null) :
      dropped ? selectedItems().map(originalFingerprint) : null;
    const ownClips = fingerprints ? {mix: ownMix(formatMix(selection.family, [0])[0], count), builtin: false,
      own_clips: fingerprints, mode: null} : {own_clips: null};
    // The field of own clips is not in the address (it carries no ?mix), so its roll comes from the field itself.
    const roll = fingerprints ? pendingRollVersion || rollVersion : base.seed === null ? rollVersion : base.roll;
    return normalizeComposition({...base, ...ownClips, format: COMPOSITION_FORMAT, name: compositionTitle,
      seed: fingerprints ? selection.seed : base.seed ?? selection.seed, roll,
      evolve: evolving, filters: calm ? base.filters : filtersEnabled, loop: loopMode,
      filter_settings: orderedSettings(effectSettings), volume: Math.round(sound.volume * 100),
      muted_panels: [...mutedPanels].filter(slot => slot < count).sort((a, b) => a - b).map(slot => slot + 1),
      interaction, clocking});
  }
  // The page that owns the address: the application shell when the Studio is embedded in it.
  function addressOwner() {
    try {
      if (root.parent && root.parent !== root && root.parent.location.origin === root.location.origin) return root.parent;
    } catch (error) { /* another origin: the Studio's own address */ }
    return root;
  }
  // In the shell, #watch names this view, whatever view the shell would otherwise open first.
  const ownerHash = owner => (owner === root ? owner.location.hash : '#watch');
  function compositionLink(record) {
    const owner = addressOwner(), place = owner.location;
    return `${place.origin}${place.pathname}?${compositionSearch(record)}${ownerHash(owner)}`;
  }
  // Opening is a fresh load of the composition's address: the same path a shared link takes.
  function openComposition(record) {
    const owner = addressOwner();
    owner.location.assign(`${owner.location.pathname}?${compositionSearch(record)}${ownerHash(owner)}`);
  }
  function openCompositionText(text) {
    try {
      const record = parseCompositionFile(text);
      if (record.mix && !record.own_clips) {
        /* Opening reloads the page on the public library (a folder of your own is not restored under a
         * composition's address), so a public composition is checked against the public manifest, not
         * against a folder that happens to be playing. Unknown (it never loaded): the opened page decides. */
        const limit = record.builtin ? builtins.length :
          library.publicCount !== null ? library.publicCount :
          library.publicClips ? library.publicClips.length : Infinity;
        if (record.mix.slice(1).split('.').map(Number).some(index => index >= limit))
          throw new Error('The composition names a loop that is not in this library.');
      }
      openComposition(record);
    } catch (error) {
      const message = oneLine(error.message || error);
      toast(message); compositionStatus(message);
    }
  }

  const cmp = {name: $('#cmp-name'), save: $('#cmp-save'), link: $('#cmp-link'), copy: $('#cmp-copy'),
    download: $('#cmp-download'), openFile: $('#cmp-open-file'), file: $('#cmp-file'), status: $('#cmp-status'),
    saved: $('#cmp-saved'), empty: $('#cmp-empty'), unavailable: $('#cmp-unavailable'), close: $('#cmp-close'),
    start: $('#cmp-start'), startNote: $('#cmp-start-note'), own: $('#cmp-own')};
  function compositionStatus(text) { cmp.status.textContent = text; }
  /* Starting points: eleven saved compositions of the public library, fetched the first time the dialog
   * opens. Each opens with one click, exactly as a shared link does; its link is the address itself. */
  let startingState = 'idle', startingData = null;
  function loadStartingPoints() {
    if (startingState !== 'idle') return Promise.resolve();
    startingState = 'loading';
    return fetch('starting-points.json', {redirect: 'error'})
      .then(response => (response.ok ? response.json() : Promise.reject(new Error(`HTTP ${response.status}`))))
      .then(data => { startingData = data; startingState = 'ready'; },
        () => { startingState = 'failed'; });
  }
  function renderStartingPoints() {
    const points = startingState === 'ready' && usingLibrary() ? startingPoints(startingData, library.clips) : [];
    const note = startingState === 'idle' || startingState === 'loading' ? 'Loading the starting points…' :
      startingState === 'failed' ? 'The starting points could not be loaded.' :
      !usingLibrary() ? 'The starting points play the public library, which is not playing on this page.' :
      points.length ? '' : 'No starting point matches the library on this page.';
    cmp.startNote.textContent = note;
    cmp.startNote.hidden = !note;
    cmp.start.replaceChildren(...points.map(point => {
      const item = document.createElement('li'), open = document.createElement('a');
      const name = document.createElement('span'), about = document.createElement('span');
      open.className = 'cmp-start-open'; open.dataset.slug = point.slug;
      open.href = compositionLink(point.record); open.target = '_top';
      name.className = 'cmp-start-name'; name.textContent = point.name;
      about.className = 'cmp-start-about'; about.textContent = `${point.relationship}. ${point.description}`;
      open.append(name, about);
      open.addEventListener('click', event => {
        if (event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
        event.preventDefault();
        openComposition(point.record);
      });
      item.append(open);
      return item;
    }));
  }

  function renderCompositions() {
    renderStartingPoints();
    const refusal = unshareable();
    cmp.unavailable.hidden = !(selection && selection.family === OWN_FAMILY);
    cmp.own.hidden = !((library.local || own.length) && cmp.unavailable.hidden);
    for (const control of [cmp.save, cmp.copy, cmp.download]) control.disabled = Boolean(refusal);
    cmp.name.disabled = Boolean(refusal);
    cmp.link.value = refusal ? '' : compositionLink(currentComposition());
    const saved = shelf.list();
    cmp.empty.hidden = saved.length > 0;
    cmp.saved.replaceChildren(...saved.map(record => {
      const item = document.createElement('li'), open = document.createElement('button'), remove = document.createElement('button');
      open.type = remove.type = 'button';
      open.className = 'cmp-open'; open.textContent = record.name; open.setAttribute('aria-label', `Open ${record.name}`);
      open.addEventListener('click', () => openComposition(record));
      remove.textContent = '×'; remove.setAttribute('aria-label', `Delete ${record.name}`);
      remove.addEventListener('click', () => {
        shelf.remove(record.name);
        compositionStatus(`Deleted “${record.name}” from this browser.`);
        renderCompositions();
        (cmp.saved.querySelector('.cmp-open') || cmp.name).focus();
      });
      item.append(open, remove);
      return item;
    }));
  }
  function setCompositionTitle(value) {
    compositionTitle = compositionName(value);
    writeLevels();
    if (!unshareable()) cmp.link.value = compositionLink(currentComposition());
  }
  cmp.name.addEventListener('input', () => setCompositionTitle(cmp.name.value));
  cmp.name.addEventListener('keydown', event => { if (event.key === 'Enter') { event.preventDefault(); cmp.save.click(); } });
  cmp.save.addEventListener('click', () => {
    const refusal = unshareable();
    if (refusal) { compositionStatus(refusal); return; }
    setCompositionTitle(cmp.name.value);
    cmp.name.value = compositionTitle;
    if (!compositionTitle) { compositionStatus('Give the composition a name first.'); cmp.name.focus(); return; }
    try {
      const kept = shelf.save(currentComposition());
      compositionStatus(kept ? `Saved “${compositionTitle}” in this browser.` :
        `Saved “${compositionTitle}” for this visit only: this browser does not keep site data. The link and the file still carry it.`);
    } catch (error) { compositionStatus(oneLine(error.message || error)); }
    renderCompositions();
  });
  cmp.copy.addEventListener('click', () => {
    if (unshareable()) return;
    const record = currentComposition(), link = compositionLink(record);
    cmp.link.value = link;
    const selected = () => { cmp.link.focus(); cmp.link.select(); };
    const copied = root.navigator && navigator.clipboard && navigator.clipboard.writeText ?
      navigator.clipboard.writeText(link) : Promise.reject(new Error('no clipboard'));
    copied.then(() => compositionStatus(record.own_clips ?
      'Link copied. It opens only where the same clips are present: whoever opens it chooses the same videos, or the folder that holds them.' :
      'Link copied. Anyone who opens it hears and sees this composition.'))
      .catch(() => { selected(); compositionStatus('The link is selected: copy it with your keyboard or menu.'); });
  });
  cmp.download.addEventListener('click', () => {
    if (unshareable()) return;
    const record = currentComposition();
    const url = URL.createObjectURL(new Blob([compositionFile(record)], {type: 'application/json'}));
    const anchor = document.createElement('a');
    anchor.href = url; anchor.download = compositionFileName(record.name); anchor.hidden = true;
    document.body.append(anchor); anchor.click(); anchor.remove();
    setTimeout(() => URL.revokeObjectURL(url), 10000);
    compositionStatus(record.own_clips ?
      `Downloaded ${anchor.download}. It opens only where the same clips are present.` :
      `Downloaded ${anchor.download}. Drop it on any SIMVLTANEA Studio to open it.`);
  });
  cmp.openFile.addEventListener('click', () => cmp.file.click());
  cmp.file.addEventListener('change', () => {
    const [file] = Array.from(cmp.file.files);
    cmp.file.value = '';
    if (!file) return;
    if (file.size > COMPOSITION_FILE_MAX_BYTES) { compositionStatus('This composition cannot be opened: the file is too large.'); return; }
    file.text().then(openCompositionText, () => compositionStatus(`${file.name} could not be read.`));
  });
  cmp.close.addEventListener('click', () => ui.compositionDialog.close());
  ui.compositions.addEventListener('click', () => {
    setAbout(false);
    cmp.name.value = compositionTitle; compositionStatus('');
    renderCompositions();
    loadStartingPoints().then(() => { if (ui.compositionDialog.open) renderStartingPoints(); });
    ui.compositionDialog.showModal();
    ui.compositions.setAttribute('aria-expanded', 'true'); wake();
  });
  ui.compositionDialog.addEventListener('close', () => {
    ui.compositions.setAttribute('aria-expanded', 'false'); ui.compositions.focus(); wake();
  });

  // ---- Status --------------------------------------------------------------------

  function sync() {
    const r = runtime(), status = stage.dataset.status || '';
    const playing = Boolean(r && r.running) || (recordMode !== 'recorded' && !own.length && !hold && !paused);
    ui.play.setAttribute('aria-label', playing ? 'Pause' : 'Play');
    ui.play.dataset.state = playing ? 'playing' : 'paused';
    studio.dataset.status = status;
    studio.classList.toggle('held', hold);
    if (status === 'finished' && !paused && !hold) {
      until(() => { const x = runtime(); return x && !x.starting && !x.restarting && ![...x.nodes.values()].some(node => node.busy); })
        .then(() => { const x = runtime(); if (x.finished && !paused) return x.play(); }).catch(() => {});
    }
    if (status === 'audio-blocked' && session && session.sound) {
      sound.unlocked = false; renderSound(); applyVolume();
    }
    if (status === 'playing') guardAll();
  }
  new MutationObserver(sync).observe(stage, {attributes: true, attributeFilter: ['data-status']});
  new ResizeObserver(() => {
    if (!ui.preview.childElementCount) return;
    if (!ui.preview.dataset.key?.startsWith('library|')) ui.preview.dataset.key = '';
    renderPreview();
  }).observe(ui.frame);

  // ---- Start ----------------------------------------------------------------------

  const layoutsLoaded = fetch('layouts.json').catch(() => {
    throw new Error('the network failed');
  }).then(response => {
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    return response.json();
  }).then(bundle => {
    const described = compiler().layoutFamilies(bundle);
    layout.bundle = bundle;
    for (const [name, family] of Object.entries(described.families)) {
      const counts = allowedCounts(family.counts);
      if (counts.length) layout.families[name] = {counts, sourceCounts: family.counts, label: familyLabel(name)};
    }
  }).catch(error => {
    layout.failure = String(error.message || error);
  });
  /* The library is optional: absent (404) it is silent and the generated loops play. Present but
   * unreachable, unreadable or invalid, the generated loops play and one notice says why. ?gen=1 skips
   * it without a request; clips are checked with crypto.subtle, so it needs a secure context. */
  const forceGenerated = new URLSearchParams(search).get('gen') === '1';
  const secure = Boolean(root.isSecureContext && root.crypto && crypto.subtle);
  let libraryNotice = null;
  const manifestLoaded = forceGenerated || !secure ? Promise.resolve(null) :
    fetch('library/manifest.json', {redirect: 'error'}).then(response => {
      if (response.status === 404) return null;
      if (!response.ok) throw Object.assign(new Error(`HTTP ${response.status}`), {kind: 'network', detail: `HTTP ${response.status}`});
      return response.json().catch(() => null).then(data => {
        const clips = libraryClips(data);
        if (!clips) throw Object.assign(new Error('invalid'), {kind: 'damaged', detail: 'its list of clips is not valid'});
        library.publicCount = clips.length;
        return clips;
      });
    }).then(offlineClips).catch(error => {
      // Offline with no library kept on this device, the built-in loops play as expected: nothing to explain.
      if (root.navigator && navigator.onLine === false) return null;
      libraryNotice = libraryFailureNotice(clipFailure(error)); return null;
    });

  // The shell may mount Watch while Compose is still open. Prepare only stills
  // there, and wait for the first visible Watch frame before admitting videos.
  const preparedFrame = root.frameElement?.dataset.preparePosters !== undefined ? root.frameElement : null;
  function waitForWatch(frame) {
    if (!frame.hidden) return Promise.resolve();
    return new Promise(resolve => {
      const observer = new MutationObserver(() => {
        if (!frame.hidden) { observer.disconnect(); resolve(); }
      });
      observer.observe(frame, {attributes: true, attributeFilter: ['hidden']});
    });
  }

  function paintPosters(decoded) {
    return new Promise(resolve => {
      let frame, finished = false;
      const finish = () => {
        finished = true;
        clearTimeout(timer);
        if (frame !== undefined) cancelAnimationFrame(frame);
        resolve();
      };
      // Missing or slow posters must not hold up video admission on a cold visit.
      const timer = setTimeout(finish, 100);
      decoded.then(() => {
        if (!finished) frame = requestAnimationFrame(() => { frame = requestAnimationFrame(finish); });
      });
    });
  }

  const startup = Promise.all([layoutsLoaded, manifestLoaded]).then(async ([, clips]) => {
    layout.loading = false;
    if (!Object.keys(layout.families).length) {
      showTrouble(layout.failure ?
        `The page could not load its layouts (${layout.failure}), so nothing can play. Check the connection and try again.` :
        `This device cannot show any of the page's layouts, so nothing can play.`, Boolean(layout.failure));
      return;
    }
    if (libraryNotice) toast(libraryNotice);
    else if (!secure && !forceGenerated) {
      toast('This address is not secure, so the clip library and your own videos are off; the built-in loops play. ' +
        'Open it over HTTPS, or on localhost, for both.');
    }
    if (clips) library.publicClips = clips;
    if (clips && Object.values(familyCounts()).some(counts => counts.some(count => count <= clips.length))) useLibrary(clips);
    let seed = parseSeed(search) ?? freshSeed();
    // While looking for the opening seed, a play mode's field is drawn without its clips (they are chosen once, below).
    const shape = value => (modeApplies() ?
      rollLibrary(value, playableFamilies(familyCounts()), library.clips, [...library.broken], rollVersion) : rollFor(value));
    selection = shape(seed);
    // Find a reproducible modest initial roll within this device's live limit.
    if (usingLibrary() && parseSeed(search) === null && !new URLSearchParams(search).has('mix')) {
      const wanted = Math.min(4, available());
      for (let attempt = 0; attempt < 256 && selection &&
          (selection.loops.length !== wanted || selection.family !== 'strips'); attempt++) {
        seed = (seed + 1) >>> 0; selection = shape(seed);
      }
    }
    if (modeApplies()) selection = rollFor(seed);
    noteMode(selection);
    ecosystem = new root.SimvltaneaEcosystem.Engine({seed});
    succession = createSuccession(seed);
    const sourceCounts = Object.fromEntries(Object.entries(layout.families).map(([name, family]) => [name, family.sourceCounts]));
    // A composition of own clips numbers its panels from 0: they are not loops of this pool.
    let mix = pendingOwn ? null : parseMix(new URLSearchParams(search).get('mix'), sourceCounts,
      usingLibrary() && library.items.some(item => item.clip.sourceIndex !== undefined) ?
        (library.publicCount ?? 10000) : pool().length);
    if (mix && usingLibrary() && library.items.some(item => item.clip.sourceIndex !== undefined)) {
      const positions = new Map(library.items.map((item, index) => [item.clip.sourceIndex, index]));
      mix = mix.loops.every(index => positions.has(index)) ? {...mix, loops: mix.loops.map(index => positions.get(index))} : null;
    }
    if (selection && mix) selection = boundedSelection({...selection, ...mix});
    const initialMix = mix ? formatSelectionMix(selection.family, selection.loops) : null, initialSelection = selection;
    if (!preparedFrame) writeUrl(initialMix);
    renderControls();
    renderPreview();
    sync();
    if (preparedFrame) {
      const images = [...posterImages.values()];
      const decoded = Promise.allSettled(images.map(image => image.decode()));
      await waitForWatch(preparedFrame);
      if (images.length) await paintPosters(decoded);
      await waitForWatch(preparedFrame);
      delete preparedFrame.dataset.preparePosters;
      if (selection === initialSelection) writeUrl(initialMix);  // an edit during the wait already wrote its own address
    }
    if (library.active) launch();
    else { builtinRecording = recordBuiltins(); launch(); }
    restoreLocal();
  });

  // ---- Viewer safety: the flashing warning, calm mode and the guard's state -------------------

  function renderSafety() {
    for (const button of [ui.calm, ui.aboutCalm]) if (button) button.setAttribute('aria-pressed', String(calm));
    studio.classList.toggle('calm', calm);
    const state = guard ? guard.state() : null;
    studio.dataset.safety = !state ? 'off' : !state.measurable ? 'unmeasured' : state.contrast < 1 ? 'limiting' : 'clear';
  }
  function setCalm(on, store = true) {
    on = Boolean(on);
    if (store) storeChoice(CALM_KEY, on ? '1' : '0');
    if (on === calm) { renderSafety(); return; }
    calm = on;
    if (calm) { filtersBeforeCalm = filtersEnabled; filtersEnabled = false; } else filtersEnabled = filtersBeforeCalm;
    live.options.reducedMotion = calm;
    live.setEffects(filtersEnabled);
    guard?.setCalm(calm);
    renderActivity(); renderSafety();
    toast(calm ? 'Calm mode on: no automatic changes, slow crossfades, at most one flash a second.'
      : 'Calm mode off. Flashing is still held under three a second.');
  }
  ui.calm?.addEventListener('click', () => setCalm(!calm));
  ui.aboutCalm?.addEventListener('click', event => { event.stopPropagation(); setCalm(!calm); });
  ui.safetyOk?.addEventListener('click', () => {
    storeChoice(SAFETY_NOTICE_KEY, 'seen');
    const inside = ui.safety.contains(document.activeElement);
    ui.safety.hidden = true;
    renderFirstScreen();
    if (inside) ui.help.focus();
  });
  if (ui.safety) ui.safety.hidden = storedChoice(SAFETY_NOTICE_KEY) === 'seen';
  renderFirstScreen();
  // Like the welcome card, a press anywhere else puts the notice away so it never covers a panel; only OK
  // remembers that, so it shows again on the next visit until the visitor has acknowledged it.
  // It goes once the press is over, not as it begins: hiding it changes the first-screen layout (a short
  // screen shows the welcome card's key list again), and a button pressed on that card must still be under
  // the finger when it is released, or its click never comes.
  // It goes when every press that began outside it has ended: another finger lifting first must not move a
  // button still under the finger pressing it.
  const pressing = new Set();
  const away = release => {
    if (!pressing.delete(release.pointerId) || pressing.size) return;
    root.removeEventListener('pointerup', away, true); root.removeEventListener('pointercancel', away, true);
    setTimeout(() => { if (!ui.safety.hidden) { ui.safety.hidden = true; renderFirstScreen(); } }, 0);
  };
  window.addEventListener('pointerdown', event => {
    if (!ui.safety || ui.safety.hidden || ui.safety.contains(event.target)) return;
    if (!pressing.size) {
      root.addEventListener('pointerup', away, true); root.addEventListener('pointercancel', away, true);
    }
    pressing.add(event.pointerId);
  }, true);
  // With no choice made here, calm mode follows the system setting as it changes.
  reducedQuery?.addEventListener?.('change', event => { if (calmChoice() === null) setCalm(event.matches, false); });
  renderSafety();
  guard?.start();

  // On a phone too narrow for every page control, the corner scrolls sideways; it starts at its end, with help in view.
  const showCornerEnd = () => { if (ui.corner.scrollWidth > ui.corner.clientWidth) ui.corner.scrollLeft = ui.corner.scrollWidth; };
  showCornerEnd();
  new ResizeObserver(showCornerEnd).observe(ui.corner);
  renderSound();
  wake();
  if (hold) studio.classList.add('held');

  root.SimvltaneaStudio = Object.assign({}, api, {
    exportComposition,
    // A cheap live read for callers that poll every frame (the Studio benchmark's evolve loop).
    selectionPending: () => pendingSelection,
    snapshot: () => ({
      // busy also covers a selected launch still settling (pendingSelection), so `!busy` means the published metadata is final.
      busy: busy > 0 || pendingSelection, pendingSelection,
      // A slow first composition playing the clips that have arrived while the rest of its roll loads (startEarly).
      provisional: Boolean(earlyWait), frames, loading: layout.loading, seed: selection ? selection.seed : null,
      family: selection ? selection.family : null, panels: selection ? selection.loops.length : null,
      counts: selection ? layout.families[selection.family].counts.slice() : [],
      families: Object.entries(layout.families).map(([name, family]) => ({name, label: family.label, counts: family.counts.slice()})),
      source: own.length ? 'own' : library.local ? 'local' : library.active ? 'library' : 'builtin', record: recordMode, held: hold, paused,
      // The play mode choosing the library's clips (#285), and why it could not, when it could not.
      mode: modeApplies() ? playMode : null, modeRefusal: selection && selection.modeRefusal ? selection.modeRefusal : null,
      local: library.local ? localSnapshot() : null,
      // A composition of own clips: waiting for its folder, or what its opening found (counts only).
      ownComposition: pendingOwn ? {pending: true, clips: pendingOwn.own_clips.length} :
        ownOpened ? {pending: false, ...ownOpened} : null,
      // Your own clips' boomerang loops: which clip is being built and how far, and which are kept for the visit.
      boomerangs: library.local ? {available: boomerangsAvailable(), building: boomerangBuild ? {...boomerangBuild} : null,
        built: [...library.local.boomerangs.keys()], failed: [...library.local.boomerangAssets.values()]
          .filter(asset => library.failedAssets.has(asset.id)).map(asset => asset.id.slice('boomerang-'.length))} : null,
      // Clip ids and counts only; the clips' tags are never exposed.
      library: library.active ? {clips: library.items.length, broken: library.broken.size,
        cached: [...library.cache.keys()], inflight: [...library.inflight.keys()], prefetch: library.prefetch.slice(),
        next: library.next, requested: library.requested, queue: fetchQueue.state()} : null,
      builtinsReady: builtins.filter(item => item.sha256).length,
      selection: selectedItems().map(item => item.name), style: selection ? selection.style : null,
      chosenPanel: selection ? chosenPanel : null, mutedPanels: [...mutedPanels].sort((a, b) => a - b),
      panelLevels: selection ? selection.loops.map((_, slot) => panelLevel(slot)) : [],
      // How strongly the panels listen to each other, and each panel's ducking factor at the last tick.
      interaction, ducking: lastDucking.slice(),
      clocking: clockingSnapshot(),
      keyboard: studio.dataset.keyboard === 'true', gesture: lastGesture, orientation: studio.dataset.orientation || null,
      export: {running: exportState.running, phase: exportState.phase, done: exportState.done, total: exportState.total,
        message: exportState.message, format: exportState.format, container: exportState.container,
        file: exportState.file ? {name: exportState.file.name, size: exportState.file.blob.size, container: exportState.file.container,
          sha256: exportState.file.sha256} : null, safety: exportState.safety ? {...exportState.safety} : null,
        flashes: exportUi.flashes ? exportUi.flashes.textContent : ''},
      welcome: !ui.welcome.hidden,
      compositionName: compositionTitle, compositionsSaved: shelf.list().map(record => record.name),
      startingPoints: [...cmp.start.querySelectorAll('a')].map(link => link.dataset.slug), startingState,
      sound: soundState(), volume: sound.volume, evolving, filters: filtersEnabled && filtersAvailable(), effectSettings, loopMode,
      calm, safety: guard ? guard.state() : null, safetyNotice: Boolean(ui.safety && !ui.safety.hidden),
      ecosystem: ecosystem.snapshot(), refusals: lastRefusals.slice(), toast: ui.toast.textContent,
      toastShown: ui.toast.classList.contains('on'), phase: studio.dataset.phase || 'preview',
      layoutFile: layout.own ? {name: layout.own.name, kind: layout.own.info.kind, layout: layout.own.info.name} : null,
      loops: own.map(loop => ({name: loop.name, type: loop.type, suffix: loop.suffix, size: loop.size,
        sha256: loop.sha256, codec: loop.codec, container: loop.container, width: loop.width,
        height: loop.height, duration: loop.duration, declared: loop.quantized.duration,
        frames: loop.quantized.frames, audio: loop.audioStream})),
    }),
  });
})(typeof globalThis === 'object' ? globalThis : this);
