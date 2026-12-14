/* SIMVLTANEA studio export: the composition on screen, rendered to one video file with its mixed sound.
 *
 * A classic script without dependencies. browser_studio.stage_studio prepends it to studio.js, so the
 * page gets globalThis.SimvltaneaExport before the studio controller runs; Node tests require() it for
 * the pure helpers (request checks, plan sampling, cell framing, the MP4 and WebM writers).
 *
 * The export never records the screen. It renders a compiled plan (browser.compiler.js) frame by frame:
 *   - picture: for every output frame and every track, the plan's span gives the source and its time;
 *     each video is seeked to that time and drawn into its cell with the cell's fit, focal point,
 *     slice window and lateral overscan, on a software 2D canvas; built-in drawings are drawn directly
 *     at that time. Each canvas frame is encoded with WebCodecs: H.264 for an MP4 file, else VP8 (or
 *     VP9) for a WebM file.
 *   - sound: an OfflineAudioContext plays each track's decoded audio for exactly the plan's spans
 *     (built-in loops schedule their generated voices instead), at each panel's level and pan, through the studio's master bus (compressor, soft clip and peak guard). The rendered
 *     buffer is encoded with WebCodecs: AAC for an MP4 file, Opus for a WebM file.
 *   - file: both streams are written here, into an MP4 (ISO BMFF, the index before the media so the
 *     file streams) or a WebM (Matroska) file, with no clock, random id or library version in it.
 * MP4 is written when this browser's encoders accept both H.264 at the chosen size and AAC sound (it
 * opens in QuickTime, Photos and on iPhone); otherwise WebM, as before; otherwise exportSupport says
 * what is missing. Nothing in that chain reads the wall clock or a random source, so the same plan,
 * sources, size and length give the same bytes in the same browser. The studio compiles the plan from
 * the composition and its seed (loop phases and slice windows), so the same composition and seed give
 * the same cut.
 *
 * Viewer safety: every frame the export writes is held to the same flash limit as the screen
 * (browser.safety.js, docs/authoring/VIEWER_SAFETY.md). The composed frame is sampled into the screen's
 * small measuring picture and measured in the export's own time (frame / FPS, never the wall clock);
 * the limiter's contrast is then written into the frame itself, and a cut between clips becomes a
 * crossfade whenever the limiter would soften it on screen (always in calm mode). A frame that cannot be
 * read cannot be checked, so the export is refused rather than written unchecked. With no flashing the
 * frames are exactly those of an export without the check. renderExport reports what the limiter did in
 * a small summary (ExportFlashGuard.summary).
 *
 * Where a browser lacks a piece (VideoEncoder, AudioEncoder, VideoFrame, AudioData, OfflineAudioContext,
 * or a VP8/VP9 or Opus encoder for the chosen size), exportSupport says which, in one sentence.
 */
(function (root) {
  'use strict';
  const FPS = 24, SAMPLE_RATE = 48000, CHANNELS = 2;
  const MIN_SECONDS = 1, MAX_SECONDS = 300, DEFAULT_SECONDS = 30;
  const MIN_SIDE = 64, MAX_SIDE = 3840;
  const KEYFRAME_SECONDS = 2;
  // Short side of each offered size; the long side follows 16:9.
  const SIZES = [360, 720, 1080];
  const VIDEO_CODECS = [{config: 'vp8', matroska: 'V_VP8', label: 'VP8'}, {config: 'vp09.00.10.08', matroska: 'V_VP9', label: 'VP9'}];
  const AAC_CODEC = 'mp4a.40.2';
  /* H.264 levels as (level_idc, MaxFS in macroblocks, MaxMBPS): the smallest that holds a size at FPS. */
  const AVC_LEVELS = [[0x1e, 1620, 40500], [0x1f, 3600, 108000], [0x20, 5120, 216000], [0x28, 8192, 245760],
    [0x2a, 8704, 522240], [0x32, 22080, 589824], [0x33, 36864, 983040]];
  const FORMATS = {
    mp4: {container: 'mp4', extension: 'mp4', type: 'video/mp4'},
    webm: {container: 'webm', extension: 'webm', type: 'video/webm'},
  };
  const WRITING_APP = 'SIMVLTANEA studio export';

  class ExportError extends Error {
    constructor(message) { super(message); this.name = 'ExportError'; }
  }

  // ---- Pure helpers --------------------------------------------------------------------------

  // The shared measurement: on the page it is loaded before this script; under Node it sits beside it.
  function safetyModule(scope = root) {
    if (scope.SimvltaneaSafety) return scope.SimvltaneaSafety;
    if (typeof require === 'function') { try { return require('./browser.safety.js'); } catch (_) { return null; } }
    return null;
  }
  const UNCHECKED = 'The export could not read its own frames to check them for flashing, so no file was written.';

  /* The flash limit for an export: measures each frame at its own time (frame / FPS) and says at what
   * contrast that frame is written and how long a cut starting on it lasts. `limit: false` is a switch
   * for tests only: the frames are still measured but written as composed, which is how the proofs show
   * that an unlimited export of the same composition does flash. */
  /* The export's limiter counts a transition at this fraction of the screen's luminance step: the encoder
   * moves written colours by a few levels, so a file can show a step the frames measured here just missed. */
  const ENCODE_MARGIN = .7;
  class ExportFlashGuard {
    constructor({calm = false, limit = true, safety = safetyModule()} = {}) {
      if (!safety || typeof safety.FlashLimiter !== 'function') throw new ExportError(UNCHECKED);
      this.safety = safety; this.limit = limit !== false; this.calm = Boolean(calm);
      this.limiter = new safety.FlashLimiter({calm: this.calm, delta: safety.TRANSITION_DELTA * ENCODE_MARGIN});
      this.meter = this.limit ? null : new safety.FlashMeter();
      this.frames = 0; this.greyedFrames = 0; this.lowestContrast = 1; this.softenedCuts = 0; this.peak = 0;
      this.width = safety.SAMPLE_WIDTH; this.height = safety.SAMPLE_HEIGHT;
    }
    // Frames a cut starting on the next frame lasts: 0 is a hard cut, as composed.
    cutFrames() {
      if (!this.limit) return 0;
      return Math.round(this.limiter.cutSeconds(0) * FPS);
    }
    noteSoftenedCut() { this.softenedCuts++; }
    /* Measure output frame `frame`, given as the RGBA of its measuring picture drawn as composed; returns
     * the contrast the frame is written at (1: untouched). */
    measure(frame, rgba, width = this.width, height = this.height) {
      const t = frame * 1000 / FPS;
      this.frames++;
      if (!this.limit) {
        this.meter.push(t, this.safety.cellColour(rgba, width, height));
        this.peak = Math.max(this.peak, this.meter.worstTransitions());
        return 1;
      }
      const applied = this.limiter.contrast;
      // Measure the bytes the file will hold: the frame with the contrast written into it and rounded to
      // whole channel values, exactly as applyContrast writes it, rather than the unrounded model of
      // contrast() the screen uses. Rounding can move a colour across the red bounds, so the limiter
      // must see the same pixels an independent check of the file sees.
      const written = applied === 1 ? rgba : this.safety.applyContrast(Uint8ClampedArray.from(rgba), applied);
      this.limiter.observeCells(t, this.safety.cellColour(written, width, height));
      this.peak = Math.max(this.peak, this.limiter.peakTransitions, this.limiter.peakRedTransitions);
      if (applied < 1) this.greyedFrames++;
      this.lowestContrast = Math.min(this.lowestContrast, applied);
      return applied;
    }
    /* Deterministic: the same frames give the same summary. `limited` is whether the limiter acted, and
     * `clamps` how many times it greyed the picture. */
    summary() {
      return {checked: true, limit: this.limit, calm: this.calm, frames: this.frames,
        maxFlashes: this.calm ? 1 : this.safety.MAX_FLASHES,
        limited: this.limit && (this.limiter.clamps > 0 || this.greyedFrames > 0 || this.softenedCuts > 0),
        clamps: this.limit ? this.limiter.clamps : 0, greyedFrames: this.greyedFrames,
        lowestContrast: Math.round(this.lowestContrast * 1000) / 1000, softenedCuts: this.softenedCuts,
        peakTransitions: this.peak};
    }
  }

  // One plain line for the export dialog from a guard summary.
  function flashSummaryLine(summary) {
    if (!summary || !summary.checked) return '';
    const limit = summary.maxFlashes === 1 ? 'one flash a second' : `${summary.maxFlashes} flashes a second`;
    if (!summary.limit) return `Flashing check: measured, not limited (at most ${summary.peakTransitions} transitions in a second).`;
    const done = [];
    if (summary.clamps > 0) done.push(`the picture was greyed ${summary.clamps === 1 ? 'once' : `${summary.clamps} times`} to stay under ${limit}`);
    if (summary.softenedCuts > 0) done.push(summary.softenedCuts === 1 ? 'one cut became a crossfade' : `${summary.softenedCuts} cuts became crossfades`);
    return done.length ? `Flashing check: ${done.join('; ')}.` : `Flashing check: nothing flashed past ${limit}; the picture is as composed.`;
  }

  // The tracks whose source changes between two sampled frames (a cut between clips).
  function cutTracks(before, after) {
    if (!before || !after) return [];
    const sources = new Map(before.map(item => [item.track, item.source]));
    return after.filter(item => sources.has(item.track) && sources.get(item.track) !== item.source).map(item => item.track);
  }
  // The incoming picture's opacity on frame k (0-based) of an n-frame crossfade: never 0, reaching 1 after it.
  const fadeAlpha = (k, n) => (k + 1) / (n + 1);

  const fraction = value => {
    if (typeof value === 'number') return value;
    const [n, d = '1'] = String(value).split('/');
    const result = Number(n) / Number(d);
    if (!Number.isFinite(result)) throw new ExportError(`Not a number: ${value}`);
    return result;
  };

  /* The width and height of an offered size: `short` pixels on the short side, 16:9, even sides. */
  function sizeFor(orientation, short) {
    const long = 2 * Math.round(short * 16 / 9 / 2);
    return orientation === 'portrait' ? {width: short, height: long} : {width: long, height: short};
  }
  function sizeChoices(orientation) {
    return SIZES.map(short => ({short, ...sizeFor(orientation, short),
      label: `${short}p (${sizeFor(orientation, short).width} × ${sizeFor(orientation, short).height})`}));
  }

  /* Check an export request. Sides are even whole numbers in [64, 3840], the length whole seconds in
   * [1, 300]. Returns the normalized request (with frames and orientation) or throws ExportError. */
  function exportRequest({seconds, width, height} = {}) {
    if (!Number.isInteger(seconds) || seconds < MIN_SECONDS || seconds > MAX_SECONDS)
      throw new ExportError(`Choose a length of ${MIN_SECONDS} to ${MAX_SECONDS} whole seconds.`);
    for (const [name, side] of [['width', width], ['height', height]]) {
      if (!Number.isInteger(side) || side < MIN_SIDE || side > MAX_SIDE || side % 2)
        throw new ExportError(`The ${name} must be an even number of pixels from ${MIN_SIDE} to ${MAX_SIDE}.`);
    }
    return {seconds, width, height, fps: FPS, frames: seconds * FPS,
      orientation: height > width ? 'portrait' : 'landscape'};
  }

  /* mulberry32, as in the studio: the same seed gives the same phases everywhere. */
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

  /* Each loop's starting phase in the export, as a compiler offset "k/fps" with 0 <= k < the loop's
   * whole frames: drawn from the seed in panel order, so a seed fixes how the clocks meet. */
  function exportOffsets(seed, loopFrames, fps = FPS) {
    const random = seededRandom((seed ^ 0x5eed0e1d) >>> 0);
    return loopFrames.map(frames => {
      if (!Number.isInteger(frames) || frames < 1) throw new ExportError('Every loop needs at least one whole frame.');
      return `${Math.floor(random() * frames)}/${fps}`;
    });
  }

  /* The span of `track` that is showing at `frame` (spans are in frame order and the first starts at 0). */
  function spanAt(track, frame) {
    const spans = track.spans;
    let low = 0, high = spans.length - 1;
    while (low < high) {
      const middle = (low + high + 1) >> 1;
      if (spans[middle].frame <= frame) low = middle; else high = middle - 1;
    }
    return spans[low];
  }

  /* What every track shows at output frame `frame`: its source, the source time in seconds and the
   * slice window. A held span stays on its first source time. */
  function sampleFrame(plan, frame) {
    return plan.tracks.map(track => {
      const span = spanAt(track, frame);
      const elapsed = span.held ? 0 : (frame - span.frame) * fraction(span.rate) / plan.fps;
      return {track: track.id, source: span.source, time: fraction(span.source_offset) + elapsed,
        slice: span.slice_rect ? span.slice_rect.map(fraction) : null};
    });
  }

  /* Each track's sound as playable segments in seconds: [start, end) of output time playing the source
   * from `offset` at `rate`. Held spans are silent (the plan mutes a loop on hold). */
  function trackSegments(plan, track) {
    const segments = [];
    track.spans.forEach((span, index) => {
      const end = index + 1 < track.spans.length ? track.spans[index + 1].frame : plan.frames;
      if (span.held || end <= span.frame) return;
      segments.push({source: span.source, start: span.frame / plan.fps, end: end / plan.fps,
        offset: fraction(span.source_offset), rate: fraction(span.rate)});
    });
    return segments;
  }

  /* Whole-pixel cell boxes for `layout` on a width x height canvas: edges are rounded once, so cells
   * that share an edge in the layout share it in pixels and the canvas is covered without gaps. */
  function cellBoxes(layout, width, height) {
    return layout.cells.map(cell => {
      const [x, y, w, h] = cell.rect.map(fraction);
      const left = Math.round(x * width), top = Math.round(y * height);
      return {loop: cell.loop, x: left, y: top, w: Math.round((x + w) * width) - left, h: Math.round((y + h) * height) - top};
    });
  }

  const SIDE_CORNERS = {top: [0, 1], right: [1, 2], bottom: [2, 3], left: [3, 0]};
  /* The cells as live playback paints them, in layout order (later cells over earlier ones): each whole-pixel
   * box grown by its presentation bleed and the corner radii [top-left, top-right, bottom-right, bottom-left]
   * that `raster` (browser.live.js rasterLayout at pixel ratio 1) gives it. Without a raster, plain boxes. */
  function presentedCells(layout, width, height, raster = null) {
    const boxes = cellBoxes(layout, width, height);
    return layout.cells.map((cell, index) => {
      const box = boxes[index], decided = raster && raster.cells[index];
      if (!decided) return {cell, box, radii: [0, 0, 0, 0]};
      const {top = 0, right = 0, bottom = 0, left = 0} = decided.grow || {};
      const radii = [0, 0, 0, 0];
      for (const side of decided.rounded || []) for (const corner of SIDE_CORNERS[side] || []) radii[corner] = decided.radius;
      return {cell, radii, box: {loop: box.loop, x: box.x - left, y: box.y - top, w: box.w + left + right, h: box.h + top + bottom}};
    });
  }

  /* Where a source of sourceWidth x sourceHeight lands for one cell, as the live studio places it
   * (browser.live.js placeMedia): the slice window (default the whole frame) fitted to the cell's media
   * target with the cell's fit and focal point. The target is the cell box, stretched along one axis by
   * the presentation's lateral jitter when the cell has a lateral offset. Returns the drawImage arguments
   * for the whole source ({x, y, w, h} in canvas pixels) and the window crop; the caller clips to the box. */
  function placement(cell, box, layout, orientation, sourceWidth, sourceHeight, slice = null) {
    const [sx, sy, sw, sh] = slice || [0, 0, 1, 1];
    const fit = cell.fit === 'contain' ? 'contain' : 'cover';
    const [fx, fy] = (cell.focal || ['1/2', '1/2']).map(fraction);
    const target = {x: box.x, y: box.y, w: box.w, h: box.h};
    const jitter = layout.presentation && layout.presentation.lateral_jitter !== undefined ?
      fraction(layout.presentation.lateral_jitter) : 0;
    if (jitter > 0 && cell.lateral_offset !== undefined) {
      const [, , w, h] = cell.rect.map(fraction), offset = fraction(cell.lateral_offset);
      const fullWidth = Math.abs(w - 1) <= 1e-12, fullHeight = Math.abs(h - 1) <= 1e-12;
      const axis = fullWidth && !fullHeight ? 'x' : fullHeight && !fullWidth ? 'y' :
        fullWidth && fullHeight ? (orientation === 'portrait' ? 'x' : 'y') : box.w >= box.h ? 'x' : 'y';
      if (axis === 'x') { target.x = box.x + (offset - jitter) * box.w; target.w = (1 + 2 * jitter) * box.w; }
      else { target.y = box.y + (offset - jitter) * box.h; target.h = (1 + 2 * jitter) * box.h; }
    }
    const windowWidth = sw * sourceWidth, windowHeight = sh * sourceHeight;
    const scale = (fit === 'cover' ? Math.max : Math.min)(target.w / windowWidth, target.h / windowHeight);
    const windowLeft = target.x + (target.w - windowWidth * scale) * fx;
    const windowTop = target.y + (target.h - windowHeight * scale) * fy;
    return {fit, scale,
      draw: {x: windowLeft - sx * sourceWidth * scale, y: windowTop - sy * sourceHeight * scale,
        w: sourceWidth * scale, h: sourceHeight * scale},
      window: {x: windowLeft, y: windowTop, w: windowWidth * scale, h: windowHeight * scale}};
  }

  /* The overlap of two {x, y, w, h} rectangles, or null when they do not overlap. */
  function intersect(a, b) {
    const x = Math.max(a.x, b.x), y = Math.max(a.y, b.y);
    const w = Math.min(a.x + a.w, b.x + b.w) - x, h = Math.min(a.y + a.h, b.y + b.h) - y;
    return w > 0 && h > 0 ? {x, y, w, h} : null;
  }

  /* The stereo position of a panel: across the canvas in landscape, centred in portrait (as live). */
  function panFor(cell, orientation) {
    if (orientation !== 'landscape') return 0;
    const [x, , w] = cell.rect.map(fraction);
    return Math.max(-1, Math.min(1, 2 * (x + w / 2) - 1));
  }

  function exportFileName(seed, width, height, seconds, extension = 'webm') {
    return `simvltanea-${seed >>> 0}-${width}x${height}-${seconds}s.${extension}`;
  }

  /* The H.264 codec strings to try for width x height at FPS: Constrained Baseline, then Baseline, at the
   * smallest level that holds the size. Baseline has no B-frames, so every frame is presented in the
   * order it is decoded and the MP4 needs no composition offsets. Empty when no level holds the size. */
  function avcCodecs(width, height) {
    const across = Math.ceil(width / 16), down = Math.ceil(height / 16), frame = across * down;
    const level = AVC_LEVELS.find(([, maxFs, maxMbps]) => frame <= maxFs && frame * FPS <= maxMbps &&
      Math.max(across, down) <= Math.sqrt(8 * maxFs));
    if (!level) return [];
    const idc = level[0].toString(16).padStart(2, '0').toUpperCase();
    return [`avc1.42E0${idc}`, `avc1.4200${idc}`];
  }

  // ---- WebM (Matroska) writer ----------------------------------------------------------------

  const ID = {
    EBML: 0x1a45dfa3, EBMLVersion: 0x4286, EBMLReadVersion: 0x42f7, EBMLMaxIDLength: 0x42f2,
    EBMLMaxSizeLength: 0x42f3, DocType: 0x4282, DocTypeVersion: 0x4287, DocTypeReadVersion: 0x4285,
    Segment: 0x18538067, SeekHead: 0x114d9b74, Seek: 0x4dbb, SeekID: 0x53ab, SeekPosition: 0x53ac,
    Info: 0x1549a966, TimecodeScale: 0x2ad7b1, Duration: 0x4489, MuxingApp: 0x4d80, WritingApp: 0x5741,
    Tracks: 0x1654ae6b, TrackEntry: 0xae, TrackNumber: 0xd7, TrackUID: 0x73c5, TrackType: 0x83,
    FlagLacing: 0x9c, CodecID: 0x86, CodecPrivate: 0x63a2, CodecDelay: 0x56aa, SeekPreRoll: 0x56bb,
    DefaultDuration: 0x23e383, Video: 0xe0, PixelWidth: 0xb0, PixelHeight: 0xba, Audio: 0xe1,
    SamplingFrequency: 0xb5, Channels: 0x9f, Cluster: 0x1f43b675, Timecode: 0xe7, SimpleBlock: 0xa3,
    Cues: 0x1c53bb6b, CuePoint: 0xbb, CueTime: 0xb3, CueTrackPositions: 0xb7, CueTrack: 0xf7,
    CueClusterPosition: 0xf1,
  };
  const concat = parts => {
    const out = new Uint8Array(parts.reduce((sum, part) => sum + part.length, 0));
    let at = 0;
    for (const part of parts) { out.set(part, at); at += part.length; }
    return out;
  };
  function idBytes(id) {
    const out = [];
    for (let value = id; value > 0; value = Math.floor(value / 256)) out.unshift(value & 0xff);
    return Uint8Array.from(out);
  }
  /* An EBML size: the shortest vint that holds it (all-ones values are reserved for "unknown"). */
  function sizeBytes(size, length = 0) {
    let bytes = length || 1;
    while (!length && size >= 2 ** (7 * bytes) - 1) bytes++;
    if (bytes > 8 || size >= 2 ** (7 * bytes) - 1) throw new ExportError('Element too large for the WebM writer.');
    const out = new Uint8Array(bytes);
    let value = size;
    for (let index = bytes - 1; index >= 0; index--) { out[index] = value % 256; value = Math.floor(value / 256); }
    out[0] |= 0x80 >> (bytes - 1);
    return out;
  }
  const element = (id, body) => concat([idBytes(id), sizeBytes(body.length), body]);
  function uintBytes(value, length = 0) {
    if (!Number.isSafeInteger(value) || value < 0) throw new ExportError(`Not an unsigned integer: ${value}`);
    const out = [];
    for (let rest = value; rest > 0 || !out.length; rest = Math.floor(rest / 256)) out.unshift(rest % 256);
    while (out.length < length) out.unshift(0);
    return Uint8Array.from(out);
  }
  const uint = (id, value, length = 0) => element(id, uintBytes(value, length));
  const text = (id, value) => element(id, new TextEncoder().encode(value));
  function float64(id, value) {
    const body = new Uint8Array(8);
    new DataView(body.buffer).setFloat64(0, value);
    return element(id, body);
  }

  /* Write a WebM file. `video` and `audio` chunks are {timestamp (µs), duration (µs), key, data}; the
   * Matroska timestamps are milliseconds. Clusters start at each video key frame (and at the latest every
   * 30 s, inside the 16-bit relative block time); Cues index every cluster that starts on a key frame. */
  function writeWebM({width, height, videoCodec, video, audio, audioCodecPrivate, audioCodecDelayUs = 0,
    durationUs}) {
    const ms = us => Math.round(us / 1000);
    const blocks = [
      ...video.map((chunk, order) => ({track: 1, time: ms(chunk.timestamp), key: chunk.key, data: chunk.data, order})),
      ...audio.map((chunk, order) => ({track: 2, time: ms(chunk.timestamp), key: true, data: chunk.data, order})),
    ].sort((a, b) => a.time - b.time || a.track - b.track || a.order - b.order);
    const clusters = [];
    let current = null;
    for (const block of blocks) {
      const startsHere = block.track === 1 && block.key;
      if (!current || startsHere || block.time - current.time > 30000) {
        current = {time: block.time, cue: startsHere, blocks: []};
        clusters.push(current);
      }
      current.blocks.push(block);
    }
    const clusterBytes = clusters.map(cluster => element(ID.Cluster, concat([uint(ID.Timecode, cluster.time),
      ...cluster.blocks.map(block => {
        const header = new Uint8Array(4), relative = block.time - cluster.time;
        header[0] = 0x80 | block.track;
        header[1] = (relative >> 8) & 0xff; header[2] = relative & 0xff;
        header[3] = block.key ? 0x80 : 0;
        return element(ID.SimpleBlock, concat([header, block.data]));
      })])));
    const info = element(ID.Info, concat([uint(ID.TimecodeScale, 1000000), float64(ID.Duration, durationUs / 1000),
      text(ID.MuxingApp, WRITING_APP), text(ID.WritingApp, WRITING_APP)]));
    const tracks = element(ID.Tracks, concat([
      element(ID.TrackEntry, concat([uint(ID.TrackNumber, 1), uint(ID.TrackUID, 1), uint(ID.TrackType, 1),
        uint(ID.FlagLacing, 0), text(ID.CodecID, videoCodec), uint(ID.DefaultDuration, Math.round(1e9 / FPS)),
        element(ID.Video, concat([uint(ID.PixelWidth, width), uint(ID.PixelHeight, height)]))])),
      element(ID.TrackEntry, concat([uint(ID.TrackNumber, 2), uint(ID.TrackUID, 2), uint(ID.TrackType, 2),
        uint(ID.FlagLacing, 0), text(ID.CodecID, 'A_OPUS'), element(ID.CodecPrivate, audioCodecPrivate),
        uint(ID.CodecDelay, Math.round(audioCodecDelayUs * 1000)), uint(ID.SeekPreRoll, 80000000),
        element(ID.Audio, concat([float64(ID.SamplingFrequency, SAMPLE_RATE), uint(ID.Channels, CHANNELS)]))])),
    ]));
    // The SeekHead has a fixed size (8-byte positions), so every offset is known before it is written.
    const seekEntry = (id, position) => element(ID.Seek, concat([element(ID.SeekID, idBytes(id)),
      uint(ID.SeekPosition, position, 8)]));
    const seekHeadSize = element(ID.SeekHead, concat([seekEntry(ID.Info, 0), seekEntry(ID.Tracks, 0),
      seekEntry(ID.Cues, 0)])).length;
    const infoAt = seekHeadSize, tracksAt = infoAt + info.length, clustersAt = tracksAt + tracks.length;
    const cuePoints = [];
    let position = clustersAt;
    clusters.forEach((cluster, index) => {
      if (cluster.cue) cuePoints.push(element(ID.CuePoint, concat([uint(ID.CueTime, cluster.time),
        element(ID.CueTrackPositions, concat([uint(ID.CueTrack, 1), uint(ID.CueClusterPosition, position)]))])));
      position += clusterBytes[index].length;
    });
    const cues = element(ID.Cues, concat(cuePoints));
    const seekHead = element(ID.SeekHead, concat([seekEntry(ID.Info, infoAt), seekEntry(ID.Tracks, tracksAt),
      seekEntry(ID.Cues, position)]));
    const header = element(ID.EBML, concat([uint(ID.EBMLVersion, 1), uint(ID.EBMLReadVersion, 1),
      uint(ID.EBMLMaxIDLength, 4), uint(ID.EBMLMaxSizeLength, 8), text(ID.DocType, 'webm'),
      uint(ID.DocTypeVersion, 4), uint(ID.DocTypeReadVersion, 2)]));
    return concat([header, element(ID.Segment, concat([seekHead, info, tracks, ...clusterBytes, cues]))]);
  }

  /* An OpusHead for stereo 48 kHz when the encoder gives no description (RFC 7845, 5.1). */
  function opusHead(preSkip = 312) {
    const head = new Uint8Array(19), view = new DataView(head.buffer);
    head.set(new TextEncoder().encode('OpusHead'));
    head[8] = 1; head[9] = CHANNELS;
    view.setUint16(10, preSkip, true); view.setUint32(12, SAMPLE_RATE, true);
    return head;
  }
  const opusPreSkip = head => (head.length >= 12 ? head[10] | (head[11] << 8) : 312);

  // ---- MP4 (ISO BMFF) writer -----------------------------------------------------------------

  const MOVIE_TIMESCALE = 1000, VIDEO_TIMESCALE = 90000;
  const MATRIX = [0x10000, 0, 0, 0, 0x10000, 0, 0, 0, 0x40000000];
  const ascii = value => new TextEncoder().encode(value);
  function fixed(bytes, value, signed = false) {
    const limit = 2 ** (8 * bytes);
    if (!Number.isSafeInteger(value) || value >= (signed ? limit / 2 : limit) || value < (signed ? -limit / 2 : 0))
      throw new ExportError(`A value does not fit the MP4 writer: ${value}`);
    const out = new Uint8Array(bytes);
    let rest = value < 0 ? value + limit : value;
    for (let index = bytes - 1; index >= 0; index--) { out[index] = rest % 256; rest = Math.floor(rest / 256); }
    return out;
  }
  const u8 = value => fixed(1, value), u16 = value => fixed(2, value), u24 = value => fixed(3, value);
  const u32 = value => fixed(4, value), u64 = value => fixed(8, value), i16 = value => fixed(2, value, true);
  const zeros = length => new Uint8Array(length);
  function mp4Box(type, ...parts) {
    const body = concat(parts);
    if (body.length + 8 > 0xffffffff) throw new ExportError('A box is too large for the MP4 writer.');
    return concat([u32(body.length + 8), ascii(type), body]);
  }
  const fullBox = (type, version, flags, ...parts) => mp4Box(type, u8(version), u24(flags), ...parts);
  const matrix = () => concat(MATRIX.map(u32));

  /* An MPEG-4 descriptor (ISO/IEC 14496-1): tag, size in 7-bit groups, body. */
  function descriptor(tag, ...parts) {
    const body = concat(parts), size = [body.length & 0x7f];
    for (let rest = body.length >> 7; rest > 0; rest >>= 7) size.unshift(0x80 | (rest & 0x7f));
    return concat([u8(tag), Uint8Array.from(size), body]);
  }

  /* An AudioSpecificConfig for AAC-LC when the encoder gives none (ISO/IEC 14496-3, 1.6.2.1). */
  function aacConfig(sampleRate = SAMPLE_RATE, channels = CHANNELS) {
    const rates = [96000, 88200, 64000, 48000, 44100, 32000, 24000, 22050, 16000, 12000, 11025, 8000, 7350];
    const index = rates.indexOf(sampleRate);
    if (index < 0 || channels < 1 || channels > 7) throw new ExportError(`No AAC configuration for ${sampleRate} Hz, ${channels} channels.`);
    const bits = (2 << 11) | (index << 7) | (channels << 3);
    return Uint8Array.from([bits >> 8, bits & 0xff]);
  }

  /* One track's samples on its own timescale. Chunks are {timestamp (µs), duration (µs), key, data} in
   * presentation order (no reordering); each sample lasts until the next starts, the last for its own
   * duration. Returns the samples, the first presentation time and the total in timescale ticks. */
  function trackTiming(chunks, timescale) {
    if (!chunks.length) throw new ExportError('A stream has no encoded samples to write.');
    const ticks = us => Math.round(us * timescale / 1e6);
    const starts = chunks.map(chunk => ticks(chunk.timestamp));
    const samples = chunks.map((chunk, index) => {
      const duration = index + 1 < chunks.length ? starts[index + 1] - starts[index] :
        Math.max(1, ticks(chunk.duration || 0) || (index ? starts[index] - starts[index - 1] : 1));
      if (duration <= 0) throw new ExportError('Encoded samples arrived out of time order.');
      return {start: chunk.timestamp, size: chunk.data.length, duration, key: chunk.key !== false, data: chunk.data};
    });
    return {samples, first: starts[0], total: samples.reduce((sum, sample) => sum + sample.duration, 0)};
  }

  /* Runs of equal values as [count, value] pairs, for stts and stsc. */
  function runs(values) {
    const out = [];
    for (const value of values) {
      if (out.length && out[out.length - 1][1] === value) out[out.length - 1][0]++;
      else out.push([1, value]);
    }
    return out;
  }

  /* The edit list that shows a track from movie time 0 (or its later first sample) to the end of the
   * movie, skipping media before time 0 (encoder priming); and the track's duration in movie ticks. */
  function edits(timing, timescale, durationUs) {
    const movie = us => Math.round(us * MOVIE_TIMESCALE / 1e6), usOf = value => value * 1e6 / timescale;
    const startUs = Math.max(0, usOf(timing.first)), endUs = Math.min(durationUs, usOf(timing.first + timing.total));
    const entries = [];
    if (startUs > 0) entries.push([movie(startUs), -1]);
    entries.push([Math.max(0, movie(endUs) - movie(startUs)), Math.max(0, -timing.first)]);
    const box = mp4Box('edts', fullBox('elst', 0, 0, u32(entries.length),
      ...entries.map(([duration, mediaTime]) => concat([u32(duration), mediaTime < 0 ? u32(0xffffffff) : u32(mediaTime), u16(1), u16(0)]))));
    return {box, duration: entries.reduce((sum, [duration]) => sum + duration, 0)};
  }

  function sampleTable({entry, timing, chunks, offsets, wide, video}) {
    const stsd = fullBox('stsd', 0, 0, u32(1), entry);
    const deltas = runs(timing.samples.map(sample => sample.duration));
    const stts = fullBox('stts', 0, 0, u32(deltas.length), ...deltas.map(([count, delta]) => concat([u32(count), u32(delta)])));
    const parts = [stsd, stts];
    if (video) {
      const keys = timing.samples.flatMap((sample, index) => sample.key ? [index + 1] : []);
      parts.push(fullBox('stss', 0, 0, u32(keys.length), ...keys.map(u32)));
    }
    const perChunk = runs(chunks.map(chunk => chunk.samples.length));
    let first = 1;
    const stscEntries = perChunk.map(([count, samples]) => { const row = concat([u32(first), u32(samples), u32(1)]); first += count; return row; });
    parts.push(fullBox('stsc', 0, 0, u32(stscEntries.length), ...stscEntries));
    parts.push(fullBox('stsz', 0, 0, u32(0), u32(timing.samples.length), ...timing.samples.map(sample => u32(sample.size))));
    parts.push(wide ? fullBox('co64', 0, 0, u32(offsets.length), ...offsets.map(u64)) :
      fullBox('stco', 0, 0, u32(offsets.length), ...offsets.map(u32)));
    return mp4Box('stbl', ...parts);
  }

  function mediaHeader(timescale, duration) {
    const wide = duration > 0xffffffff;
    return fullBox('mdhd', wide ? 1 : 0, 0, ...(wide ? [u64(0), u64(0), u32(timescale), u64(duration)] :
      [u32(0), u32(0), u32(timescale), u32(duration)]), u16(0x55c4), u16(0));  // language "und"
  }

  /* Write an MP4 file: ftyp, then moov (so a player can start before the whole file arrives), then mdat.
   * `video` chunks are H.264 in AVC format (length-prefixed NAL units) with `videoDescription` the
   * AVCDecoderConfigurationRecord the encoder gave; `audio` chunks are raw AAC frames with `audioConfig`
   * the AudioSpecificConfig. Media are interleaved in one-second chunks, video before sound. Every
   * creation and modification time is zero, so the same chunks give the same bytes. */
  function writeMP4({width, height, video, videoDescription, audio, audioConfig = aacConfig(), durationUs,
    sampleRate = SAMPLE_RATE, channels = CHANNELS}) {
    if (!videoDescription || !videoDescription.length) throw new ExportError('The H.264 encoder gave no decoder configuration.');
    const tracks = [
      {id: 1, video: true, timescale: VIDEO_TIMESCALE, timing: trackTiming(video, VIDEO_TIMESCALE)},
      {id: 2, video: false, timescale: sampleRate, timing: trackTiming(audio, sampleRate)},
    ];
    // One-second chunks, in time order and video before sound within a second.
    const chunks = [];
    for (const track of tracks) {
      track.chunks = [];
      for (const sample of track.timing.samples) {
        const second = Math.floor(sample.start / 1e6);
        let chunk = track.chunks[track.chunks.length - 1];
        if (!chunk || chunk.second !== second) { chunk = {track, second, samples: []}; track.chunks.push(chunk); chunks.push(chunk); }
        chunk.samples.push(sample);
      }
    }
    chunks.sort((a, b) => a.second - b.second || a.track.id - b.track.id);
    const relative = new Map();
    let mediaLength = 0;
    for (const chunk of chunks) {
      relative.set(chunk, mediaLength);
      mediaLength += chunk.samples.reduce((sum, sample) => sum + sample.size, 0);
    }
    const avgBitrate = Math.round(tracks[1].timing.samples.reduce((sum, sample) => sum + sample.size, 0) * 8 * 1e6 / Math.max(1, durationUs));
    let maxBitrate = 0;
    {
      const samples = tracks[1].timing.samples;
      let low = 0, bytes = 0;
      for (let high = 0; high < samples.length; high++) {
        bytes += samples[high].size;
        while (samples[high].start - samples[low].start >= 1e6) bytes -= samples[low++].size;
        maxBitrate = Math.max(maxBitrate, bytes * 8);
      }
    }
    const bufferSize = Math.max(...tracks[1].timing.samples.map(sample => sample.size));
    const avc1 = mp4Box('avc1', zeros(6), u16(1), u16(0), u16(0), zeros(12), u16(width), u16(height),
      u32(0x00480000), u32(0x00480000), u32(0), u16(1), zeros(32), u16(0x0018), i16(-1),
      mp4Box('avcC', videoDescription));
    const esds = fullBox('esds', 0, 0, descriptor(3, u16(2), u8(0),
      descriptor(4, u8(0x40), u8(0x15), u24(bufferSize), u32(maxBitrate), u32(avgBitrate), descriptor(5, audioConfig)),
      descriptor(6, u8(2))));
    const mp4a = mp4Box('mp4a', zeros(6), u16(1), zeros(8), u16(channels), u16(16), u16(0), u16(0), u32(sampleRate * 65536), esds);
    const ftyp = mp4Box('ftyp', ascii('isom'), u32(0x200), ascii('isom'), ascii('iso2'), ascii('avc1'), ascii('mp41'));
    let base = 0;
    const movie = wide => {
      const traks = tracks.map(track => {
        const edit = edits(track.timing, track.timescale, durationUs);
        track.duration = edit.duration;
        const offsets = track.chunks.map(chunk => base + relative.get(chunk));
        const header = fullBox('tkhd', 0, 3, u32(0), u32(0), u32(track.id), u32(0), u32(edit.duration), zeros(8),
          i16(0), i16(track.video ? 0 : 1), u16(track.video ? 0 : 0x0100), u16(0), matrix(),
          u32(track.video ? width * 65536 : 0), u32(track.video ? height * 65536 : 0));
        const handler = fullBox('hdlr', 0, 0, u32(0), ascii(track.video ? 'vide' : 'soun'), zeros(12),
          ascii(track.video ? 'VideoHandler\0' : 'SoundHandler\0'));
        const mediaInfo = mp4Box('minf',
          track.video ? fullBox('vmhd', 0, 1, u16(0), u16(0), u16(0), u16(0)) : fullBox('smhd', 0, 0, i16(0), u16(0)),
          mp4Box('dinf', fullBox('dref', 0, 0, u32(1), fullBox('url ', 0, 1))),
          sampleTable({entry: track.video ? avc1 : mp4a, timing: track.timing, chunks: track.chunks, offsets, wide, video: track.video}));
        return mp4Box('trak', header, edit.box, mp4Box('mdia', mediaHeader(track.timescale, track.timing.total), handler, mediaInfo));
      });
      const duration = Math.max(...tracks.map(track => track.duration));
      const header = fullBox('mvhd', 0, 0, u32(0), u32(0), u32(MOVIE_TIMESCALE), u32(duration), u32(0x00010000), u16(0x0100),
        zeros(10), matrix(), zeros(24), u32(tracks.length + 1));
      return mp4Box('moov', header, ...traks);
    };
    const largeMdat = mediaLength + 8 > 0xffffffff;
    const mdatHeader = largeMdat ? concat([u32(1), ascii('mdat'), u64(mediaLength + 16)]) : concat([u32(mediaLength + 8), ascii('mdat')]);
    // The moov's size does not depend on the offset values, only on their width: measure, then write.
    let wide = false;
    base = ftyp.length + movie(wide).length + mdatHeader.length;
    if (base + mediaLength > 0xffffffff) { wide = true; base = ftyp.length + movie(wide).length + mdatHeader.length; }
    const moov = movie(wide);
    if (ftyp.length + moov.length + mdatHeader.length !== base) throw new ExportError('The MP4 index changed size while it was written.');
    const media = [];
    for (const chunk of chunks) for (const sample of chunk.samples) media.push(sample.data);
    return concat([ftyp, moov, mdatHeader, ...media]);
  }

  // ---- Browser: what can export here ---------------------------------------------------------

  const MISSING = [
    ['VideoEncoder', 'video encoding (WebCodecs VideoEncoder)'],
    ['VideoFrame', 'video frames (WebCodecs VideoFrame)'],
    ['AudioEncoder', 'sound encoding (WebCodecs AudioEncoder)'],
    ['AudioData', 'sound data (WebCodecs AudioData)'],
    ['OfflineAudioContext', 'offline sound rendering (OfflineAudioContext)'],
  ];
  const ADVICE = 'Current Chrome, Edge or Firefox can export; the composition keeps playing here.';
  const videoConfig = (codec, width, height) => ({codec, width, height, framerate: FPS,
    bitrate: Math.max(400000, Math.round(width * height * FPS * 0.12)), latencyMode: 'quality',
    ...(codec.startsWith('avc1.') ? {avc: {format: 'avc'}} : {})});
  const audioConfig = (codec = 'opus') => ({codec, sampleRate: SAMPLE_RATE, numberOfChannels: CHANNELS, bitrate: 128000,
    ...(codec === AAC_CODEC ? {aac: {format: 'aac'}} : {})});
  async function accepts(encoder, config) {
    try { return Boolean((await encoder.isConfigSupported(config)).supported); }
    catch (_) { return false; }  // an unknown codec string is a "no"
  }

  /* What this browser writes at width x height, and why, in one sentence for the export dialog. */
  function formatNote(support) {
    if (!support.ok) return '';
    if (support.container === 'mp4') return 'Writes an MP4 file (H.264 video, AAC sound), which opens in QuickTime, Photos and on iPhone.';
    const missing = !support.mp4.video && !support.mp4.audio ? 'no H.264 video or AAC sound encoder' :
      !support.mp4.video ? `no H.264 video encoder at ${support.width} × ${support.height}` : 'no AAC sound encoder';
    return `Writes a WebM file (${support.codec.label} video, Opus sound): this browser has ${missing}, so it cannot write MP4. ` +
      'WebM plays in Chrome, Edge, Firefox and VLC, but not in QuickTime or Photos.';
  }

  /* {ok: true, container, format, codec, audio, note} when this browser can export at width x height,
   * else {ok: false, message}. MP4 when it encodes both H.264 at that size and AAC, else WebM. */
  async function exportSupport(width, height, scope = root) {
    const missing = MISSING.filter(([name]) => typeof scope[name] !== 'function').map(([, label]) => label);
    if (missing.length) return {ok: false, message: `This browser cannot export video: it has no ${missing.join(', no ')}. ${ADVICE}`};
    let avc = null;
    for (const config of avcCodecs(width, height)) {
      if (await accepts(scope.VideoEncoder, videoConfig(config, width, height))) { avc = {config, label: 'H.264'}; break; }
    }
    const aac = await accepts(scope.AudioEncoder, audioConfig(AAC_CODEC));
    const mp4 = {video: Boolean(avc), audio: aac};
    let support;
    if (avc && aac) support = {ok: true, container: 'mp4', codec: avc, audio: AAC_CODEC, mp4, width, height};
    else {
      let codec = null;
      for (const candidate of VIDEO_CODECS) {
        if (await accepts(scope.VideoEncoder, videoConfig(candidate.config, width, height))) { codec = candidate; break; }
      }
      if (!codec) return {ok: false, message: `This browser cannot encode VP8 or VP9 video at ${width} × ${height}. ` +
        'Choose a smaller size, or use current Chrome, Edge or Firefox.'};
      if (!(await accepts(scope.AudioEncoder, audioConfig('opus')))) return {ok: false, message: `This browser cannot encode Opus sound. ${ADVICE}`};
      support = {ok: true, container: 'webm', codec, audio: 'opus', mp4, width, height};
    }
    return {...support, format: FORMATS[support.container], note: formatNote(support)};
  }

  // ---- Browser: the render ---------------------------------------------------------------------

  const aborted = signal => {
    if (signal && signal.aborted) throw new DOMException('Export cancelled', 'AbortError');
  };

  /* A seekable video for one source; draws are made only after its seek has completed. */
  function videoSource(blob) {
    const media = document.createElement('video');
    media.muted = true; media.playsInline = true; media.preload = 'auto';
    const url = URL.createObjectURL(blob);
    let time = null;
    const ready = new Promise((resolve, reject) => {
      media.addEventListener('loadeddata', resolve, {once: true});
      media.addEventListener('error', () => reject(new ExportError('A loop could not be read for the export.')), {once: true});
    });
    media.src = url;
    return {
      get width() { return media.videoWidth; }, get height() { return media.videoHeight; },
      async prepare() { await ready; },
      async at(seconds) {
        await ready;
        const target = Math.max(0, Math.min(seconds, media.duration - 1e-3));
        if (time === target) return media;
        /* 'seeked' can fire before the new frame reaches drawImage; the video frame callback fires when it
         * has. A seek that lands on the frame already shown presents nothing new, so that wait is bounded. */
        const presented = typeof media.requestVideoFrameCallback === 'function' ? new Promise(resolve => {
          const timer = setTimeout(resolve, 1000);
          media.requestVideoFrameCallback(() => { clearTimeout(timer); resolve(); });
        }) : Promise.resolve();
        await new Promise((resolve, reject) => {
          const done = () => { media.removeEventListener('error', fail); resolve(); };
          const fail = () => { media.removeEventListener('seeked', done); reject(new ExportError('A loop could not be seeked for the export.')); };
          media.addEventListener('seeked', done, {once: true});
          media.addEventListener('error', fail, {once: true});
          media.currentTime = target;
        });
        await presented;
        time = target;
        return media;
      },
      dispose() { media.removeAttribute('src'); media.load(); URL.revokeObjectURL(url); },
    };
  }

  /* A built-in drawing as a source: draw(context, size, phase, period) at the source time. */
  function drawingSource(draw, period, size = 512) {
    const canvas = document.createElement('canvas');
    canvas.width = canvas.height = size;
    const context = canvas.getContext('2d', {willReadFrequently: true});
    return {width: size, height: size, async prepare() {},
      async at(seconds) {
        draw(context, size, (((seconds / period) % 1) + 1) % 1, period);
        return canvas;
      },
      dispose() {}};
  }

  async function decodeSound(context, blob) {
    try { return await context.decodeAudioData(await blob.arrayBuffer()); }
    catch (_) { return null; }  // a loop without a decodable sound track is silent
  }

  /* A summing ladder into `sink`: every add() returns a fresh node to connect one branch into. Each node
   * of the ladder has at most two inputs. Web Audio sums a node's inputs in an order that can change
   * from run to run, and floating-point addition of three or more values depends on that order; with
   * two it does not, so the mix is the same to the last bit on every render. */
  function ladder(context, sink) {
    let open = sink;
    return () => {
      const rung = context.createGain();
      rung.connect(open);
      open = rung;
      return rung;
    };
  }

  /* Render the mixed sound of `plan` for request.seconds. A loop's first segment usually starts part way
   * through its cycle, where a voice that began earlier may still be sounding; so the render begins
   * `preroll` seconds early (the longest voice any source declares), each first segment's voice schedules
   * the events of that lead-in too, and the lead-in is cut off. Returns {length, getChannelData(c)}. */
  async function renderSound(plan, request, sources, mix, signal) {
    const preroll = Math.max(0, ...[...sources.values()].map(source => (source.voice && source.preroll) || 0));
    const lead = Math.ceil(preroll * SAMPLE_RATE), length = Math.round(request.seconds * SAMPLE_RATE);
    const shift = lead / SAMPLE_RATE;
    const context = new OfflineAudioContext({numberOfChannels: CHANNELS, length: lead + length, sampleRate: SAMPLE_RATE});
    const bus = root.SimvltaneaLiveAudio ? root.SimvltaneaLiveAudio.createMasterBus(context, {enabled: true, volume: mix.volume}) :
      {input: context.destination};
    const layout = plan.layout_keyframes[0].layouts[request.orientation];
    const cellOf = new Map(layout.cells.map(cell => [cell.loop, cell]));
    const buffers = new Map();
    for (const [id, source] of sources) {
      aborted(signal);
      if (source.blob) buffers.set(id, await decodeSound(context, source.blob));
    }
    const panels = ladder(context, bus.input);
    plan.tracks.forEach((track, index) => {
      if (!(mix.gains[index] > 0)) return;
      const gain = context.createGain(), pan = context.createStereoPanner();
      gain.gain.value = mix.gains[index];
      // Ducking (browser.mix.js duckingTrack): gain points at mix.automationHz from the piece's start,
      // joined by straight ramps, scaled by the panel's level. Scheduled once, so every render is the same.
      const points = mix.automation && mix.automation[index];
      if (points && points.length && mix.automationHz > 0) {
        gain.gain.setValueAtTime(mix.gains[index] * points[0], shift);
        for (let k = 1; k < points.length; k++) {
          gain.gain.linearRampToValueAtTime(mix.gains[index] * points[k], shift + k / mix.automationHz);
        }
      }
      pan.pan.value = panFor(cellOf.get(track.id), request.orientation);
      gain.connect(pan); pan.connect(panels());
      const branch = ladder(context, gain);
      for (const segment of trackSegments(plan, track)) {
        const source = sources.get(segment.source), buffer = buffers.get(segment.source);
        const shifted = {...segment, start: segment.start + shift, end: segment.end + shift,
          lead: segment.start === 0 ? shift : 0};
        if (source.voice) source.voice(context, branch, shifted);
        else if (buffer && segment.offset < buffer.duration) {
          const node = context.createBufferSource();
          node.buffer = buffer; node.playbackRate.value = segment.rate;
          node.connect(branch());
          const span = (segment.end - segment.start) * segment.rate;
          node.start(shifted.start, segment.offset, Math.min(span, buffer.duration - segment.offset));
        }
      }
    });
    const rendered = await context.startRendering();
    return {length, getChannelData: channel => rendered.getChannelData(channel).subarray(lead, lead + length)};
  }

  /* Encode the rendered sound as `codec` (Opus or AAC). Resolves {chunks, description}: the decoder
   * configuration the encoder gave (an OpusHead or an AudioSpecificConfig), or null. */
  async function encodeSound(buffer, signal, codec = 'opus') {
    const chunks = [];
    let description = null, failure = null;
    const encoder = new AudioEncoder({
      output: (chunk, metadata) => {
        const given = metadata && metadata.decoderConfig && metadata.decoderConfig.description;
        if (given && !description) description = bytesOf(given);
        const data = new Uint8Array(chunk.byteLength); chunk.copyTo(data);
        chunks.push({timestamp: chunk.timestamp, duration: chunk.duration, key: true, data});
      },
      error: error => { failure = error; },
    });
    encoder.configure(audioConfig(codec));
    const step = SAMPLE_RATE;  // one second of sound per AudioData
    for (let start = 0; start < buffer.length; start += step) {
      aborted(signal);
      const frames = Math.min(step, buffer.length - start), data = new Float32Array(frames * CHANNELS);
      for (let channel = 0; channel < CHANNELS; channel++)
        data.set(buffer.getChannelData(channel).subarray(start, start + frames), channel * frames);
      const audio = new AudioData({format: 'f32-planar', sampleRate: SAMPLE_RATE, numberOfFrames: frames,
        numberOfChannels: CHANNELS, timestamp: Math.round(start * 1e6 / SAMPLE_RATE), data});
      encoder.encode(audio); audio.close();
    }
    await encoder.flush(); encoder.close();
    if (failure) throw new ExportError(`The sound could not be encoded (${failure.message || failure}).`);
    return {chunks, description};
  }
  const bytesOf = given => given instanceof ArrayBuffer ? new Uint8Array(given.slice(0)) :
    new Uint8Array(given.buffer.slice(given.byteOffset, given.byteOffset + given.byteLength));

  /* Render `plan` at request.width x request.height for request.seconds. `sources` maps each plan
   * source id to {blob} (a video loop) or {draw, period, voice, preroll} (a built-in drawing, its voice
   * and the longest time one of its voice events sounds).
   * `mix` is {gains: one level per panel (0 for a muted panel), volume}, and, when the panels listen to each
   * other, {automation: one array of gain factors per panel, automationHz: their rate}. onProgress receives
   * {phase, done, total}. `calm` holds the picture to calm mode's flash limit; `limitFlashes: false` is
   * a switch for tests only (ExportFlashGuard).
   * Resolves {blob, name, container, safety: the guard's summary} (container "mp4" or "webm"); rejects
   * ExportError (or an AbortError when `signal` aborts). */
  async function renderExport({plan, sources, request, mix, seed, onProgress = () => {}, signal = null,
    calm = false, limitFlashes = true}) {
    const support = await exportSupport(request.width, request.height);
    if (!support.ok) throw new ExportError(support.message);
    const guard = new ExportFlashGuard({calm, limit: limitFlashes});
    const total = request.frames;
    onProgress({phase: 'sound', done: 0, total});
    const sound = await renderSound(plan, request, sources, mix, signal);
    aborted(signal);
    const encodedSound = await encodeSound(sound, signal, support.audio);
    const layout = plan.layout_keyframes[0].layouts[request.orientation];
    const live = root.SimvltaneaLive && root.SimvltaneaLive.rasterLayout;
    const cells = presentedCells(layout, request.width, request.height, live ? live(layout, request.width, request.height, 1) : null);
    const readers = new Map();
    for (const [id, source] of sources) readers.set(id, source.blob ? videoSource(source.blob) : drawingSource(source.draw, source.period));
    const video = [];
    let failure = null, videoDescription = null;
    const encoder = new VideoEncoder({
      output: (chunk, metadata) => {
        const given = metadata && metadata.decoderConfig && metadata.decoderConfig.description;
        if (given && !videoDescription) videoDescription = bytesOf(given);
        const data = new Uint8Array(chunk.byteLength); chunk.copyTo(data);
        video.push({timestamp: chunk.timestamp, duration: chunk.duration, key: chunk.type === 'key', data});
      },
      error: error => { failure = error; },
    });
    try {
      for (const reader of readers.values()) await reader.prepare();
      encoder.configure(videoConfig(support.codec.config, request.width, request.height));
      const canvas = document.createElement('canvas');
      canvas.width = request.width; canvas.height = request.height;
      const g = canvas.getContext('2d', {alpha: false, willReadFrequently: true});
      g.imageSmoothingEnabled = true; g.imageSmoothingQuality = 'high';
      // The measuring picture: the composed frame drawn small, as the screen's guard samples the stage.
      const sample = document.createElement('canvas');
      sample.width = guard.width; sample.height = guard.height;
      const m = sample.getContext('2d', {willReadFrequently: true});
      if (!m) throw new ExportError(UNCHECKED);
      m.imageSmoothingEnabled = true; m.imageSmoothingQuality = 'high';
      // A cut softened into a crossfade dissolves the last frame before it into the incoming clip.
      const copy = () => {
        const still = document.createElement('canvas');
        still.width = request.width; still.height = request.height;
        still.getContext('2d').drawImage(canvas, 0, 0);
        return still;
      };
      const fades = new Map();
      let before = null, previous = null;
      for (let frame = 0; frame < total; frame++) {
        aborted(signal);
        if (failure) throw failure;
        const shown = sampleFrame(plan, frame);
        const cuts = cutTracks(previous, shown);
        if (cuts.length) {
          const length = guard.cutFrames();
          for (const track of cuts) {
            if (length > 0 && before) { fades.set(track, {still: before, start: frame, length}); guard.noteSoftenedCut(); }
            else fades.delete(track);
          }
        }
        const pictures = await Promise.all(shown.map(item => readers.get(item.source).at(item.time)));
        g.fillStyle = '#000'; g.fillRect(0, 0, request.width, request.height);
        const byTrack = new Map(shown.map((item, index) => [item.track, {item, picture: pictures[index]}]));
        for (const {cell, box, radii} of cells) {
          const {item, picture} = byTrack.get(cell.loop), reader = readers.get(item.source);
          if (!(reader.width > 0 && reader.height > 0) || box.w <= 0 || box.h <= 0) continue;
          const place = placement(cell, box, layout, request.orientation, reader.width, reader.height, item.slice);
          const fade = fades.get(cell.loop), step = fade ? frame - fade.start : 0;
          const fading = Boolean(fade) && step < fade.length;
          // Only the slice window shows, and only inside the cell (cover: the cell; contain: letterboxed),
          // with the cell's rounded corners where the layout's presentation gives it some.
          const clip = intersect(box, place.window);
          if (!clip && !fading) continue;
          g.save();
          g.beginPath();
          if (radii.some(radius => radius > 0) && typeof g.roundRect === 'function') {
            g.roundRect(box.x, box.y, box.w, box.h, radii); g.clip(); g.beginPath();
          }
          if (fading) {
            /* A crossfade from the outgoing still to the whole incoming cell: the still stays opaque underneath,
             * and the incoming cell is laid over it at the fade's alpha, its picture inside the slice window and
             * the black it is composed on everywhere else (a differently shaped clip leaves letterbox bars that
             * must fade in too, not appear when the fade ends). Each pixel is still * (1 - a) + incoming * a. */
            const alpha = fadeAlpha(step, fade.length);
            g.save(); g.rect(box.x, box.y, box.w, box.h); g.clip();
            g.drawImage(fade.still, box.x, box.y, box.w, box.h, box.x, box.y, box.w, box.h);
            g.beginPath(); g.rect(box.x, box.y, box.w, box.h);
            if (clip) g.rect(clip.x, clip.y, clip.w, clip.h);
            g.globalAlpha = alpha; g.fillStyle = '#000'; g.fill('evenodd');
            g.restore(); g.beginPath();
            g.globalAlpha = alpha;
          }
          if (clip) {
            g.rect(clip.x, clip.y, clip.w, clip.h); g.clip();
            g.drawImage(picture, place.draw.x, place.draw.y, place.draw.w, place.draw.h);
          }
          g.restore();
        }
        for (const [track, fade] of fades) if (frame - fade.start >= fade.length - 1) fades.delete(track);
        // The next frame cuts somewhere: keep this one, as composed, to dissolve from.
        const next = frame + 1 < total ? sampleFrame(plan, frame + 1) : null;
        before = cutTracks(shown, next).length ? copy() : null;
        previous = shown;
        // Measure the frame as composed; write it at the limiter's contrast. Unreadable means unchecked.
        let contrast;
        try {
          m.globalAlpha = 1; m.fillStyle = '#000'; m.fillRect(0, 0, sample.width, sample.height);
          m.drawImage(canvas, 0, 0, sample.width, sample.height);
          contrast = guard.measure(frame, m.getImageData(0, 0, sample.width, sample.height).data, sample.width, sample.height);
          if (contrast < 1) {
            const pixels = g.getImageData(0, 0, request.width, request.height);
            guard.safety.applyContrast(pixels.data, contrast);
            g.putImageData(pixels, 0, 0);
          }
        } catch (error) {
          throw new ExportError(UNCHECKED);
        }
        const picture = new VideoFrame(canvas, {timestamp: Math.round(frame * 1e6 / FPS), duration: Math.round(1e6 / FPS)});
        encoder.encode(picture, {keyFrame: frame % (KEYFRAME_SECONDS * FPS) === 0});
        picture.close();
        while (encoder.encodeQueueSize > 4) await new Promise(resolve => setTimeout(resolve, 0));
        onProgress({phase: 'picture', done: frame + 1, total});
      }
      await encoder.flush();
      if (failure) throw failure;
    } catch (error) {
      if (error && error.name === 'AbortError') throw error;
      throw error instanceof ExportError ? error : new ExportError(`The export stopped: ${error && error.message || error}.`);
    } finally {
      if (encoder.state !== 'closed') encoder.close();
      for (const reader of readers.values()) reader.dispose();
    }
    onProgress({phase: 'file', done: total, total});
    const durationUs = request.seconds * 1e6;
    let bytes;
    if (support.container === 'mp4') {
      bytes = writeMP4({width: request.width, height: request.height, video, videoDescription, audio: encodedSound.chunks,
        audioConfig: encodedSound.description && encodedSound.description.length >= 2 ? encodedSound.description : aacConfig(),
        durationUs});
    } else {
      const head = encodedSound.description && encodedSound.description.length >= 19 ? encodedSound.description : opusHead();
      bytes = writeWebM({width: request.width, height: request.height, videoCodec: support.codec.matroska, video,
        audio: encodedSound.chunks, audioCodecPrivate: head, audioCodecDelayUs: Math.round(opusPreSkip(head) * 1e6 / SAMPLE_RATE),
        durationUs});
    }
    return {blob: new Blob([bytes], {type: support.format.type}), container: support.container,
      name: exportFileName(seed, request.width, request.height, request.seconds, support.format.extension),
      safety: guard.summary()};
  }

  const api = {FPS, SAMPLE_RATE, MIN_SECONDS, MAX_SECONDS, DEFAULT_SECONDS, MIN_SIDE, MAX_SIDE, SIZES, ExportError,
    sizeFor, sizeChoices, exportRequest, exportOffsets, spanAt, sampleFrame, trackSegments, cellBoxes, presentedCells, placement, intersect, panFor,
    exportFileName, avcCodecs, writeWebM, opusHead, writeMP4, aacConfig, exportSupport, formatNote, ladder, renderSound, renderExport,
    ExportFlashGuard, flashSummaryLine, cutTracks, fadeAlpha, safetyModule,
    // Shared with browser.boomerang.js, which builds your own clips' boomerang loops with the same encoders.
    videoConfig, videoSource, encodeSound};
  root.SimvltaneaExport = api;
  if (typeof module === 'object' && module.exports) module.exports = api;
})(typeof globalThis === 'object' ? globalThis : this);
