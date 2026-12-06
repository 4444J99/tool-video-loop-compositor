/* Viewer safety for the Studio: measure flashing in the composed picture and hold it under the
 * general flash threshold (no more than three flashes in any one second over a large area).
 *
 * Measurement (pure, deterministic): the composed frame is reduced to a COLS x ROWS grid of equal-area
 * cells, each the mean relative luminance (WCAG 2 / sRGB) of its pixels. A cell makes a transition when
 * its luminance moves at least TRANSITION_DELTA (10% of the maximum) away from its last extreme in the
 * opposite direction, and the darker of the two states is below DARK_LIMIT (0.8). Every block of a third
 * of the frame by a third of the frame (roughly a 10 degree field at ordinary viewing distance) is a
 * region; a region makes a transition when at least AREA_FRACTION (25%) of its area has made a transition
 * the same way within COINCIDENCE_MS, counting only cell transitions newer than the region's own last
 * transition, and its previous transition went the other way. A flash is a pair of opposing
 * transitions, so three flashes are six transitions.
 *
 * Red flashes are measured on the same grid, regions and timing, as WCAG 2.2 defines them (the "general
 * flash and red flash thresholds" and the note in Understanding SC 2.3.1): a red transition is a change
 * to or from a saturated red state, R / (R + G + B) >= RED_RATIO (0.8) on linear sRGB, between states more
 * than RED_DISTANCE (0.2) apart in the CIE 1976 UCS (u', v') chromaticity diagram. Each cell's state is
 * the mean linear R, G, B of its pixels; a state with no light has no chromaticity and is taken as the
 * white point. Red transitions are counted apart from luminance ones, and a red flash is a pair of
 * opposing red transitions (towards the red state, then away, or the reverse).
 *
 * Limiting: the limiter measures the frame as it reaches the screen, modelling the CSS contrast() it
 * applies to the stage (per sRGB channel, about mid grey). When any region reaches clampAt transitions of
 * either kind (luminance or red) in the trailing second, the next frame is drawn at CLAMP_CONTRAST (0: an even grey). Every cell is then
 * constant (and an even grey is not red), so all cell transitions after the clamp happen on that one
 * frame and can make at most one more region transition of each kind: no region ever exceeds clampAt + 1
 * transitions of either kind in any second (6, three flashes, in standard mode; 3, one flash, in calm
 * mode). Contrast returns gradually once a full second
 * has passed without a transition, and only to a ceiling below the level that flashed last, which
 * itself recovers slowly.
 * Cuts between clips are softened into longer crossfades while flashing is near or in calm mode.
 *
 * The same measurement and limiter hold the Studio's export (browser.export.js): it samples each frame
 * it writes into a SAMPLE_WIDTH x SAMPLE_HEIGHT picture like the screen does, in the export's own time,
 * and writes the frame at the limiter's contrast with applyContrast, the same per-channel model.
 */
(function (root) {
  'use strict';
  const COLS = 24, ROWS = 18, REGION_COLS = 8, REGION_ROWS = 6;
  const TRANSITION_DELTA = .1, DARK_LIMIT = .8, AREA_FRACTION = .25, COINCIDENCE_MS = 250, WINDOW_MS = 1000;
  const CLAMP_CONTRAST = 0, MIN_CEILING = .1, MAX_FLASHES = 3;
  const RED_RATIO = .8, RED_DISTANCE = .2;
  // The small picture the composed frame is sampled into before it is measured.
  const SAMPLE_WIDTH = 72, SAMPLE_HEIGHT = 54;
  /* How a <video> reaches the measuring picture. Reading a playing video back out of its element (drawing
   * it into a canvas that is then read) is a synchronous copy out of the media pipeline on macOS WebKit:
   * reading several different videos that way starved playback (run 46785097792; still with two a sample,
   * run 46797667568, and with one, run 46799931202). Where the browser has requestVideoFrameCallback and
   * WebCodecs VideoFrame, the guard never reads the element: when a video presents a new frame, it takes
   * that frame as a VideoFrame (no pixels are copied) and measures from the latest one, closing the one
   * before. A presented frame only marks its video; the frame is taken when the next sample is drawn, so
   * each sample measures the frame the video shows at that moment, as an element read would, and a video
   * is taken at most once a sample however fast it plays. (Taking frames as they are presented, at most one
   * per fixed gap, locks onto one phase of a video whose frame rate is a multiple of the gap: a 50 fps video
   * on a 100 Hz display gave only every other frame, and a picture alternating every frame never flashed.)
   * A video seen before it has presented a frame to the guard, or a paused one whose time has moved, is
   * taken on the spot. If VideoFrame refuses a video that has a frame to show, at any time, the guard drops
   * the frame it held for it and reads elements from then on, so a refused video is never measured frozen.
   * Elsewhere the older path holds: each sample reads back every video whose picture may have changed (its
   * time, size or source moved) and draws the others from the small picture read for them last; a paused
   * video whose time has not moved is never read again. Reading only some of the moving videos a sample
   * (a budget of reads, #280) is not safe: each video is then seen at a fraction of the sample rate, and a
   * flash at that rate (15 Hz for four videos and two reads at 60 Hz) is seen in the same phase every time,
   * so the guard measures a still picture while the screen flashes. A finite `videoBudget` stays available
   * for measurements of the cost of reads, never as the default. */
  const VIDEO_BUDGET = Infinity;
  const MODES = Object.freeze({
    standard: Object.freeze({clampAt: 5, rampPerSecond: .5, ceilingRecoveryPerSecond: .05, cutSeconds: 1}),
    calm: Object.freeze({clampAt: 2, rampPerSecond: .25, ceilingRecoveryPerSecond: .025, cutSeconds: 2}),
  });

  // sRGB channel (0..1) to linear light, and WCAG 2 relative luminance.
  const linear = value => (value <= .04045 ? value / 12.92 : Math.pow((value + .055) / 1.055, 2.4));
  const LINEAR = new Float64Array(256);
  for (let i = 0; i < 256; i++) LINEAR[i] = linear(i / 255);
  function relativeLuminance(r, g, b) {
    return .2126 * linear(r) + .7152 * linear(g) + .0722 * linear(b);
  }
  // Linear sRGB to CIE XYZ, with the coefficients Understanding SC 2.3.1 gives, then 1976 UCS (u', v').
  function chromaticity(r, g, b) {
    const x = .4124564 * r + .3575761 * g + .1804375 * b;
    const y = .2126729 * r + .7151522 * g + .0721750 * b;
    const z = .0193339 * r + .1191920 * g + .9503041 * b;
    const d = x + 15 * y + 3 * z;
    return d > 0 ? [4 * x / d, 9 * y / d] : null;
  }
  // The white point (R = G = B), the chromaticity given to a state with no light.
  const WHITE = chromaticity(1, 1, 1);
  // R / (R + G + B) on linear sRGB; 0 for no light.
  const redRatio = (r, g, b) => (r + g + b > 0 ? r / (r + g + b) : 0);
  /* Saturated red (WCAG 2.2): a pair of states makes a red transition when one of them has
   * R / (R + G + B) >= 0.8 and they are more than 0.2 apart in (u', v'). States are linear [r, g, b]. */
  function redTransition(a, b) {
    if (!(redRatio(...a) >= RED_RATIO || redRatio(...b) >= RED_RATIO)) return false;
    const [u1, v1] = chromaticity(...a) || WHITE, [u2, v2] = chromaticity(...b) || WHITE;
    return Math.sqrt((u1 - u2) ** 2 + (v1 - v2) ** 2) > RED_DISTANCE;
  }
  // CSS contrast(c) on one 0..255 channel, clamped like the browser does.
  const contrasted = (byte, contrast) => Math.max(0, Math.min(1, (byte / 255 - .5) * contrast + .5));

  /* Write CSS contrast(c) into RGBA pixels in place (alpha untouched), each channel rounded to the
   * nearest byte: the picture the limiter's model measures, as a file stores it. */
  function applyContrast(rgba, contrast) {
    if (contrast === 1) return rgba;
    const table = new Uint8Array(256);
    for (let i = 0; i < 256; i++) table[i] = Math.round(contrasted(i, contrast) * 255);
    for (let at = 0; at < rgba.length; at += 4) {
      rgba[at] = table[rgba[at]]; rgba[at + 1] = table[rgba[at + 1]]; rgba[at + 2] = table[rgba[at + 2]];
    }
    return rgba;
  }

  /* Mean relative luminance per cell of an RGBA image (width x height), as drawn at `contrast`.
   * Cells are equal-area: cell (col, row) holds the pixels whose centres fall in it. Alpha is ignored
   * (the stage is opaque black underneath, so callers draw onto black). */
  function cellLuminance(rgba, width, height, cols = COLS, rows = ROWS, contrast = 1) {
    return cellColour(rgba, width, height, cols, rows, contrast).luminance;
  }

  /* As cellLuminance, with each cell's mean linear red, green and blue too (light adds linearly, so the
   * mean of a cell is the light it gives off as a whole): {luminance, red, green, blue}. */
  function cellColour(rgba, width, height, cols = COLS, rows = ROWS, contrast = 1) {
    if (!(width > 0 && height > 0) || rgba.length < width * height * 4) throw new Error('Invalid frame');
    const cells = cols * rows, counts = new Uint32Array(cells);
    const luminance = new Float64Array(cells), red = new Float64Array(cells);
    const green = new Float64Array(cells), blue = new Float64Array(cells);
    const exact = contrast === 1;
    const lut = exact ? LINEAR : new Float64Array(256);
    if (!exact) for (let i = 0; i < 256; i++) lut[i] = linear(contrasted(i, contrast));
    for (let y = 0; y < height; y++) {
      const row = Math.min(rows - 1, Math.floor((y + .5) * rows / height));
      for (let x = 0; x < width; x++) {
        const col = Math.min(cols - 1, Math.floor((x + .5) * cols / width)), at = (y * width + x) * 4;
        const cell = row * cols + col, r = lut[rgba[at]], g = lut[rgba[at + 1]], b = lut[rgba[at + 2]];
        luminance[cell] += .2126 * r + .7152 * g + .0722 * b;
        red[cell] += r; green[cell] += g; blue[cell] += b;
        counts[cell]++;
      }
    }
    for (let i = 0; i < cells; i++) {
      const n = counts[i];
      luminance[i] = n ? luminance[i] / n : 0; red[i] = n ? red[i] / n : 0;
      green[i] = n ? green[i] / n : 0; blue[i] = n ? blue[i] / n : 0;
    }
    return {luminance, red, green, blue};
  }

  /* Region bookkeeping for one kind of cell transition (luminance or red): which cells turned, which
   * way and when, and each region's transitions in the trailing second. */
  class TransitionTrack {
    constructor(cols, rows, regionCols, regionRows) {
      Object.assign(this, {cols, rows, regionCols, regionRows});
      const cells = cols * rows;
      this.eventSign = new Int8Array(cells); this.eventTime = new Float64Array(cells).fill(-Infinity);
      this.regions = [];
      for (let y = 0; y + regionRows <= rows; y++) for (let x = 0; x + regionCols <= cols; x++)
        this.regions.push({x, y, last: 0, lastTime: -Infinity, times: []});
    }
    cellEvent(i, sign, t) { this.eventSign[i] = sign; this.eventTime[i] = t; }
    // A region turns when enough of its area turned the same way recently, counting only cell turns
    // newer than the region's own previous transition, so no cell turn is counted twice.
    step(t) {
      const area = this.regionCols * this.regionRows, needed = AREA_FRACTION * area;
      let made = 0;
      for (const region of this.regions) {
        const since = region.times.length ? region.times[region.times.length - 1] : region.lastTime;
        let up = 0, down = 0;
        for (let y = region.y; y < region.y + this.regionRows; y++) for (let x = region.x; x < region.x + this.regionCols; x++) {
          const i = y * this.cols + x, at = this.eventTime[i];
          if (at > since && t - at < COINCIDENCE_MS) { if (this.eventSign[i] === 1) up++; else down++; }
        }
        // At most one transition per region per frame; the larger area wins, rising on a tie.
        const canRise = up >= needed && region.last !== 1, canFall = down >= needed && region.last !== -1;
        const sign = canRise && (!canFall || up >= down) ? 1 : canFall ? -1 : 0;
        if (sign) { region.last = sign; region.lastTime = t; region.times.push(t); made++; }
      }
      return made;
    }
    expire(t) {
      for (const region of this.regions) while (region.times.length && t - region.times[0] >= WINDOW_MS) region.times.shift();
    }
    transitions() { let most = 0; for (const region of this.regions) most = Math.max(most, region.times.length); return most; }
    lastTransition() {
      let last = -Infinity;
      for (const region of this.regions) if (region.times.length) last = Math.max(last, region.times[region.times.length - 1]);
      return last;
    }
  }

  /* Per cell, a set of states (u', v' and red ratio) held as its extremes in RED_DIRECTIONS directions: for each
   * direction, the state that reaches farthest along it. The farthest state from any point is an extreme of the
   * set's convex hull, and the extreme in the direction nearest to it reaches at least cos(pi / RED_DIRECTIONS)
   * (99.5% at 32) of its distance, so a red transition is missed only when its states are within half a percent
   * of RED_DISTANCE; every transition counted is between two states that were really seen. */
  const RED_DIRECTIONS = 32;
  const RED_AXES = Array.from({length: RED_DIRECTIONS}, (_, k) =>
    [Math.cos(2 * Math.PI * k / RED_DIRECTIONS), Math.sin(2 * Math.PI * k / RED_DIRECTIONS)]);
  class RedExtremes {
    constructor(cells) {
      this.reach = new Float64Array(cells * RED_DIRECTIONS);
      this.states = new Float64Array(cells * RED_DIRECTIONS * 3);
      this.used = new Uint8Array(cells);
    }
    clear(i) { this.used[i] = 0; }
    add(i, u, v, level) {
      const base = i * RED_DIRECTIONS, fresh = !this.used[i];
      this.used[i] = 1;
      for (let k = 0; k < RED_DIRECTIONS; k++) {
        const reach = u * RED_AXES[k][0] + v * RED_AXES[k][1];
        if (fresh || reach > this.reach[base + k]) {
          this.reach[base + k] = reach;
          const at = (base + k) * 3;
          this.states[at] = u; this.states[at + 1] = v; this.states[at + 2] = level;
        }
      }
    }
    // Whether a kept state of cell i whose red ratio passes `accept` lies more than `distance` from (u, v).
    farther(i, u, v, distance, accept) {
      if (!this.used[i]) return false;
      const limit = distance * distance;
      for (let k = 0; k < RED_DIRECTIONS; k++) {
        const at = (i * RED_DIRECTIONS + k) * 3, du = this.states[at] - u, dv = this.states[at + 1] - v;
        if (du * du + dv * dv > limit && accept(this.states[at + 2])) return true;
      }
      return false;
    }
  }

  class FlashMeter {
    constructor({cols = COLS, rows = ROWS, regionCols = REGION_COLS, regionRows = REGION_ROWS} = {}) {
      Object.assign(this, {cols, rows, regionCols: Math.min(regionCols, cols), regionRows: Math.min(regionRows, rows)});
      const cells = cols * rows;
      this.reference = null; this.initialLow = null; this.initialHigh = null; this.direction = new Int8Array(cells);
      this.luminanceTrack = new TransitionTrack(cols, rows, this.regionCols, this.regionRows);
      this.redTrack = new TransitionTrack(cols, rows, this.regionCols, this.regionRows);
      // Red: for each cell, the states seen since its last red transition, kept as their extremes in (u', v')
      // (see pushRed), and the direction of that transition (1 towards red, -1 away).
      this.redAll = null; this.redSaturated = null; this.redDirection = new Int8Array(cells);
      this.time = -Infinity;
    }
    get regions() { return this.luminanceTrack.regions; }
    /* Add one frame at time `t` (ms, increasing): either per-cell luminance, or the {luminance, red,
     * green, blue} of cellColour, which measures red flashes as well. Returns the number of region
     * transitions (of either kind) made on this frame. */
    push(t, frame) {
      if (!(t >= this.time)) throw new Error('Frames must arrive in time order');
      const colour = frame && !ArrayBuffer.isView(frame) && !Array.isArray(frame) ? frame : null;
      const luminance = colour ? colour.luminance : frame;
      const cells = this.cols * this.rows;
      if (!luminance || luminance.length !== cells) throw new Error('Frame grid does not match the meter');
      if (colour && ![colour.red, colour.green, colour.blue].every(channel => channel && channel.length === cells))
        throw new Error('Frame grid does not match the meter');
      this.time = t;
      if (!this.reference) {
        this.reference = Float64Array.from(luminance);
        this.initialLow = Float64Array.from(luminance); this.initialHigh = Float64Array.from(luminance);
        if (colour) this.startRed(colour);
        this.expire(t); return 0;
      }
      const ref = this.reference, dir = this.direction, track = this.luminanceTrack;
      const turn = (i, sign, v) => { dir[i] = sign; ref[i] = v; track.cellEvent(i, sign, t); };
      for (let i = 0; i < luminance.length; i++) {
        const v = luminance[i], r = ref[i];
        if (dir[i] === 1) { // rising: extend, or fall far enough to turn
          if (v > r) ref[i] = v;
          else if (r - v >= TRANSITION_DELTA && v < DARK_LIMIT) turn(i, -1, v);
        } else if (dir[i] === -1) { // falling: extend, or rise far enough to turn
          if (v < r) ref[i] = v;
          else if (v - r >= TRANSITION_DELTA && r < DARK_LIMIT) turn(i, 1, v);
        } else {
          this.initialLow[i] = Math.min(this.initialLow[i], v);
          this.initialHigh[i] = Math.max(this.initialHigh[i], v);
          if (this.initialHigh[i] - this.initialLow[i] >= TRANSITION_DELTA && this.initialLow[i] < DARK_LIMIT)
            turn(i, v === this.initialHigh[i] ? 1 : -1, v);
        }
      }
      let made = track.step(t);
      if (colour) {
        if (!this.redAll) this.startRed(colour);
        else { this.pushRed(t, colour); made += this.redTrack.step(t); }
      }
      this.expire(t);
      return made;
    }
    startRed(colour) {
      const cells = this.cols * this.rows;
      this.redAll = new RedExtremes(cells); this.redSaturated = new RedExtremes(cells);
      for (let i = 0; i < cells; i++) this.resetRed(i, colour.red[i], colour.green[i], colour.blue[i]);
    }
    // The states since the last red transition of cell i become this one state (at the start, and on each turn).
    resetRed(i, r, g, b) {
      this.redAll.clear(i); this.redSaturated.clear(i);
      this.noteRed(i, r, g, b, redRatio(r, g, b));
    }
    noteRed(i, r, g, b, level) {
      const [u, v] = chromaticity(r, g, b) || WHITE;
      this.redAll.add(i, u, v, level);
      if (level >= RED_RATIO) this.redSaturated.add(i, u, v, level);
    }
    /* Red cell transitions, measured like luminance ones from the last extreme, by chromaticity distance: a cell
     * turns away from red when some saturated red state since its last transition is more than RED_DISTANCE
     * from the current state in (u', v') and redder than it; it turns towards red when the current state is
     * saturated red and more than RED_DISTANCE from some less red state since then. Turns alternate. The states
     * since a turn are kept as their extremes in RED_DIRECTIONS directions of the (u', v') plane (the saturated
     * ones apart), and the farthest of them from the current state is the one tested: no earlier state, however
     * red or close to red (a pink, an orange), can hide a later flash between red and something else. */
    pushRed(t, colour) {
      const dir = this.redDirection, track = this.redTrack, all = this.redAll, saturated = this.redSaturated;
      for (let i = 0; i < this.cols * this.rows; i++) {
        const r = colour.red[i], g = colour.green[i], b = colour.blue[i], level = redRatio(r, g, b);
        const [u, v] = chromaticity(r, g, b) || WHITE;
        let sign = 0;
        if (dir[i] !== -1 && saturated.farther(i, u, v, RED_DISTANCE, stored => stored > level)) sign = -1;
        else if (dir[i] !== 1 && level >= RED_RATIO && all.farther(i, u, v, RED_DISTANCE, stored => stored < level)) sign = 1;
        if (sign) { dir[i] = sign; this.resetRed(i, r, g, b); track.cellEvent(i, sign, t); continue; }
        this.noteRed(i, r, g, b, level);
      }
    }
    expire(t) { this.luminanceTrack.expire(t); this.redTrack.expire(t); }
    // The most luminance transitions any region has made in the trailing second.
    transitions() { return this.luminanceTrack.transitions(); }
    // The most red transitions any region has made in the trailing second.
    redTransitions() { return this.redTrack.transitions(); }
    // The most transitions of either kind: what the threshold limits.
    worstTransitions() { return Math.max(this.transitions(), this.redTransitions()); }
    lastTransition() { return Math.max(this.luminanceTrack.lastTransition(), this.redTrack.lastTransition()); }
  }

  class FlashLimiter {
    constructor({calm = false, cols = COLS, rows = ROWS} = {}) {
      this.cols = cols; this.rows = rows;
      this.meter = new FlashMeter({cols, rows});
      this.contrast = 1; this.ceiling = 1; this.time = null;
      this.clamps = 0; this.lastQuiet = -Infinity; this.peakTransitions = 0; this.peakRedTransitions = 0;
      this.setCalm(calm);
    }
    setCalm(calm) { this.calm = Boolean(calm); this.mode = this.calm ? MODES.calm : MODES.standard; }
    /* Observe one composed frame drawn at full contrast (raw RGBA, width x height) at time t (ms).
     * Returns the contrast to apply from the next frame on. */
    observe(t, rgba, width, height) {
      return this.observeCells(t, cellColour(rgba, width, height, this.cols, this.rows, this.contrast));
    }
    /* As observe(), for a grid already measured at the contrast currently applied: per-cell luminance
     * (luminance flashes only) or the {luminance, red, green, blue} of cellColour (both kinds). */
    observeCells(t, cells) {
      const dt = this.time === null ? 0 : Math.min(100, Math.max(0, t - this.time)) / 1000;
      this.time = t;
      this.meter.push(t, cells);
      const count = this.meter.worstTransitions();
      this.peakTransitions = Math.max(this.peakTransitions, this.meter.transitions());
      this.peakRedTransitions = Math.max(this.peakRedTransitions, this.meter.redTransitions());
      if (count >= this.mode.clampAt && this.contrast > CLAMP_CONTRAST) {
        this.ceiling = Math.max(MIN_CEILING, Math.min(this.ceiling, this.contrast * .8));
        this.contrast = CLAMP_CONTRAST; this.clamps++;
        return this.contrast;
      }
      if (t - this.meter.lastTransition() >= WINDOW_MS) {
        this.ceiling = Math.min(1, this.ceiling + this.mode.ceilingRecoveryPerSecond * dt);
        // Kept to the thousandth the stage's CSS is written with, so the model is what is drawn.
        this.contrast = Math.round(Math.min(this.ceiling, this.contrast + this.mode.rampPerSecond * dt) * 1000) / 1000;
      }
      return this.contrast;
    }
    // As observe(), for a grid of luminance only (no red measurement).
    observeLuminance(t, luminance) { return this.observeCells(t, luminance); }
    // How long a cut between clips should take: requested, lengthened in calm mode or near flashing.
    cutSeconds(requested) {
      const wanted = Math.max(0, Number(requested) || 0);
      if (this.calm) return Math.max(wanted, this.mode.cutSeconds);
      if (this.contrast < 1 || this.meter.worstTransitions() >= 2) return Math.max(wanted, this.mode.cutSeconds);
      return wanted;
    }
    state() {
      return {calm: this.calm, contrast: Math.round(this.contrast * 1000) / 1000,
        ceiling: Math.round(this.ceiling * 1000) / 1000, transitions: this.meter.transitions(),
        flashes: Math.floor(this.meter.transitions() / 2), redTransitions: this.meter.redTransitions(),
        redFlashes: Math.floor(this.meter.redTransitions() / 2), clamps: this.clamps,
        peakTransitions: this.peakTransitions, peakRedTransitions: this.peakRedTransitions};
    }
  }

  /* Flash traces (tools/media/flash_traces.py): every frame of a library clip, resampled to its fps and
   * area-averaged to a picture whose long side is 72 pixels - the flash meter's own 72 x 54 grid - as
   * 8-bit sRGB, keyed by the clip's SHA-256.
   * The guard draws the trace frame a video is showing in place of the video, so no <video> is read back:
   * on macOS WebKit reading videos back starved playback whichever way it was done (2D canvas, VideoFrame,
   * WebGL; runs 46785097792, 47003260567, 46994284269). A file is a 16-byte little-endian header
   * ('SVFT', version 1, 0, width u16, height u16, fps u16, frames u32) and frames x height x width x 3 bytes. */
  const TRACE_VERSION = 1, TRACE_HEADER = 16;
  function parseTrace(buffer) {
    const bytes = buffer instanceof Uint8Array ? buffer : new Uint8Array(buffer);
    if (bytes.length < TRACE_HEADER) return null;
    const view = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);
    if (String.fromCharCode(bytes[0], bytes[1], bytes[2], bytes[3]) !== 'SVFT' || bytes[4] !== TRACE_VERSION) return null;
    const width = view.getUint16(6, true), height = view.getUint16(8, true), fps = view.getUint16(10, true);
    const frames = view.getUint32(12, true);
    if (!(width && height && fps && frames) || bytes.length !== TRACE_HEADER + frames * width * height * 3) return null;
    return {width, height, fps, frames, pixels: bytes.subarray(TRACE_HEADER)};
  }
  // The frame on show at media time `seconds`: a video holds each frame until the next, so the lookup holds
  // too (floor), clamped to the trace; tools/media/flash_traces.py frame_index is the same.
  function traceFrameIndex(trace, seconds) {
    if (!(seconds > 0)) return 0;
    return Math.min(trace.frames - 1, Math.floor(seconds * trace.fps + 1e-6));
  }
  // One trace frame as RGBA, ready for putImageData.
  function traceFrameRGBA(trace, index, into = new Uint8ClampedArray(trace.width * trace.height * 4)) {
    const pixels = trace.width * trace.height, start = index * pixels * 3;
    for (let i = 0; i < pixels; i++) {
      into[i * 4] = trace.pixels[start + i * 3]; into[i * 4 + 1] = trace.pixels[start + i * 3 + 1];
      into[i * 4 + 2] = trace.pixels[start + i * 3 + 2]; into[i * 4 + 3] = 255;
    }
    return into;
  }
  // WebKit (Safari, and every iOS browser): a video read back there starves playback, so never read one.
  // Every iOS browser is WebKit whatever vendor string it reports; an iPad asking for the desktop site says Macintosh.
  const isWebKit = () => Boolean(root.navigator && (navigator.vendor === 'Apple Computer, Inc.'
    || /\b(iPhone|iPad|iPod)\b/.test(navigator.userAgent || '')
    || (/\bMacintosh\b/.test(navigator.userAgent || '') && navigator.maxTouchPoints > 1)));

  /* Browser side: sample what the layers show into a small canvas each animation frame, feed the
   * limiter and apply its contrast to `target` (the element holding every layer). Media are drawn where
   * they sit on screen, cropped to their panel, at their own opacity and CSS filter, onto black.
   * `videoFrames: false` keeps to reading elements back even where VideoFrame exists (for tests).
   * `traceFor(video)` returns the flash trace of the clip a video plays (or null): a traced video is drawn
   * from its trace and never read. An untraced one is read live where `liveReads` allows it (by default
   * everywhere but WebKit, where reading a playing video back starves playback by any path); where it does not,
   * it is left out of the picture, non-video layers (`<canvas>`, `<img>`) are still measured, and every cut is
   * softened while it is on show, as when the picture cannot be read. */
  // What a <video> plays: its resolved URL, or its stream or object.
  const videoSource = media => media.currentSrc || media.srcObject || media.src || null;

  class StageGuard {
    constructor(target, {layers = [target], calm = false, onChange = null, width = SAMPLE_WIDTH, height = SAMPLE_HEIGHT, intervalMs = 0, videoBudget = VIDEO_BUDGET, videoFrames = true, traceFor = null, liveReads = !isWebKit()} = {}) {
      this.target = target; this.layers = layers; this.limiter = new FlashLimiter({calm}); this.onChange = onChange;
      this.canvas = document.createElement('canvas'); this.canvas.width = width; this.canvas.height = height;
      this.context = this.canvas.getContext('2d', {willReadFrequently: true});
      this.intervalMs = intervalMs; this.lastSample = -Infinity; this.samples = 0;
      this.videoBudget = videoBudget === Infinity ? Infinity : Math.max(1, Math.floor(videoBudget) || 1);
      // One small picture per <video> on the element path: the frame as last read, its media time, source, when read.
      this.tiles = new WeakMap();
      // The frame path: per <video>, the latest VideoFrame taken, its media time, when, and its callback.
      const Video = root.HTMLVideoElement;
      this.videoFrames = Boolean(videoFrames) && typeof root.VideoFrame === 'function' && Boolean(Video)
        && typeof Video.prototype.requestVideoFrameCallback === 'function';
      this.frames = new Map(); this.framesTaken = 0; this.unreadable = false;
      this.measurable = Boolean(this.context); this.running = false; this.frame = null; this.applied = 1;
      this.framesPending = false;
      this.traceFor = typeof traceFor === 'function' ? traceFor : null; this.liveReads = Boolean(liveReads);
      // Per <video>: the trace drawn for it, the frame index on its small canvas, and that canvas.
      this.traceTiles = new WeakMap(); this.tracedShown = 0; this.untracedShown = 0; this.traceFramesDrawn = 0;
      // Before the first sample nothing has counted the untraced videos: assume every <video> in the layers is
      // on show and untraced, so cuts are softened from the start and not only once a tick has run.
      if (!this.liveReads) this.untracedShown = this.countVideos();
    }
    countVideos() {
      let count = 0;
      for (const layer of this.layers) {
        for (const box of layer.querySelectorAll('.loop')) {
          for (const media of box.querySelectorAll('video')) if (media.tagName === 'VIDEO') count++;
        }
      }
      return count;
    }
    start() {
      if (this.running || !this.measurable) return;
      this.running = true;
      const step = now => { if (!this.running) return; this.tick(now); this.frame = requestAnimationFrame(step); };
      this.frame = requestAnimationFrame(step);
    }
    /* One rendering update. Video frame callbacks run before animation frame callbacks in the same update,
     * so by now every video that presented a frame in it has had that frame taken: the composed picture is
     * measured once, whole, never with one deck's new frame beside another's old one. New frames are always
     * measured (the interval cannot alias a 60 fps flash away); otherwise the interval applies. */
    tick(now) {
      const fresh = this.framesPending;
      this.framesPending = false;
      this.sample(now, fresh);
    }
    stop() {
      this.running = false; if (this.frame !== null) cancelAnimationFrame(this.frame); this.frame = null;
      this.unreadVideosShown = 0;
      for (const media of [...this.frames.keys()]) this.forget(media);
    }
    setCalm(calm) { this.limiter.setCalm(calm); this.onChange?.(this.state()); }
    draw(now = performance.now()) {
      const {context, canvas} = this, bounds = this.target.getBoundingClientRect();
      context.globalAlpha = 1; context.filter = 'none'; context.fillStyle = '#000';
      context.fillRect(0, 0, canvas.width, canvas.height);
      if (!(bounds.width > 0 && bounds.height > 0)) {
        // With no stage geometry we cannot tell which videos are actually painted. WebKit still cannot
        // read them, so retain the conservative pre-sample assumption until a visible draw can count them.
        this.unreadVideosShown = this.liveReads ? 0 : this.countVideos();
        this.keepFrames(new Set());
        return false;
      }
      const sx = canvas.width / bounds.width, sy = canvas.height / bounds.height;
      const parts = []; let unready = 0;  // visible videos not yet decoded far enough to draw
      for (const layer of this.layers) {
        const layerAlpha = Number(getComputedStyle(layer).opacity);
        if (!(layerAlpha > 0)) continue;
        for (const box of layer.querySelectorAll('.loop')) {
          const boxStyle = getComputedStyle(box);
          if (boxStyle.display === 'none' || boxStyle.visibility === 'hidden') continue;
          const clip = box.getBoundingClientRect(), boxAlpha = layerAlpha * Number(boxStyle.opacity);
          for (const media of box.querySelectorAll('video, canvas, img')) {
            const style = getComputedStyle(media), alpha = boxAlpha * Number(style.opacity);
            const natural = media.videoWidth ? [media.videoWidth, media.videoHeight]
              : media.naturalWidth ? [media.naturalWidth, media.naturalHeight] : [media.width, media.height];
            if (!(alpha > 0) || style.display === 'none' || !(natural[0] > 0 && natural[1] > 0)) continue;
            if (media.tagName === 'VIDEO' && media.readyState < 2) { unready++; continue; }
            const rect = media.getBoundingClientRect();
            if (!(rect.width > 0 && rect.height > 0)) continue;
            parts.push({media, style, boxStyle, alpha, clip, rect, natural});
          }
        }
      }
      // Traced videos are drawn from their traces; only untraced ones may be read live.
      const traced = new Map(), live = [];
      this.tracedShown = 0; this.untracedShown = unready;  // an unready video's picture is unmeasured while it shows
      for (const part of parts) {
        if (part.media.tagName !== 'VIDEO') { live.push(part); continue; }
        const trace = this.traceFor?.(part.media) || null;
        if (trace) { traced.set(part.media, this.traceTile(part.media, trace)); this.tracedShown++; }
        else { this.untracedShown++; if (this.liveReads) live.push(part); }
      }
      if (this.videoFrames && !this.takeFrames(live, now)) {
        // A video on show gave no frame: never leave it unmeasured, read elements from now on.
        this.videoFrames = false; for (const media of [...this.frames.keys()]) this.forget(media);
      }
      if (!this.videoFrames) this.readTiles(live, sx, sy, now);
      if (this.unreadable) throw new Error('A video frame cannot be read');
      // CSS z-index, then document order, is the order in which overlapping decks are painted.
      parts.sort((a, b) => (Number(a.boxStyle.zIndex) || 0) - (Number(b.boxStyle.zIndex) || 0) ||
        (a.media.compareDocumentPosition(b.media) & Node.DOCUMENT_POSITION_FOLLOWING ? -1 : 1));
      for (const part of parts) {
        const {media, style, alpha, clip, rect} = part;
        let source = media, natural = part.natural, crop = null;
        const tile = traced.get(media);
        if (tile) {
          // object-fit: cover on the video's own size, taken as fractions of the trace picture.
          const scale = Math.max(rect.width / natural[0], rect.height / natural[1]);
          const fw = rect.width / scale / natural[0], fh = rect.height / scale / natural[1];
          const {width: tw, height: th} = tile.trace;
          source = tile.canvas; crop = [(1 - fw) / 2 * tw, (1 - fh) / 2 * th, fw * tw, fh * th];
        } else if (media.tagName === 'VIDEO' && !this.liveReads) {
          continue;
        } else if (media.tagName === 'VIDEO' && this.videoFrames) {
          source = this.frames.get(media)?.frame;
          if (!source) continue;
          natural = [source.displayWidth, source.displayHeight];
        } else if (media.tagName === 'VIDEO') {
          const read = this.tiles.get(media);
          if (!read) continue;
          source = read.canvas; crop = [0, 0, read.w, read.h];
        }
        if (!crop) {
          // object-fit: cover crops the source to the element's aspect.
          const scale = Math.max(rect.width / natural[0], rect.height / natural[1]), cw = rect.width / scale, ch = rect.height / scale;
          crop = [(natural[0] - cw) / 2, (natural[1] - ch) / 2, cw, ch];
        }
        context.save();
        context.beginPath();
        context.rect((clip.left - bounds.left) * sx, (clip.top - bounds.top) * sy, clip.width * sx, clip.height * sy);
        context.clip();
        context.globalAlpha = Math.min(1, alpha);
        context.filter = style.filter && style.filter !== 'none' ? style.filter : 'none';
        context.drawImage(source, ...crop,
          (rect.left - bounds.left) * sx, (rect.top - bounds.top) * sy, rect.width * sx, rect.height * sy);
        context.restore();
      }
      return true;
    }
    // The trace frame a video shows now, on that video's small canvas (redrawn only when the frame changes).
    traceTile(media, trace) {
      let tile = this.traceTiles.get(media);
      if (!tile || tile.source.deref() !== trace) {
        const canvas = document.createElement('canvas'); canvas.width = trace.width; canvas.height = trace.height;
        // Only the dimensions and a weak reference are kept: the decoded pixels belong to the trace cache, which can release them.
        tile = {trace: {width: trace.width, height: trace.height}, source: new WeakRef(trace), index: -1, canvas, context: canvas.getContext('2d', {willReadFrequently: true}),
          image: new ImageData(trace.width, trace.height)};
        this.traceTiles.set(media, tile);
      }
      const index = traceFrameIndex(trace, media.currentTime);
      if (index !== tile.index) {
        traceFrameRGBA(trace, index, tile.image.data);
        tile.context.putImageData(tile.image, 0, 0); tile.index = index; this.traceFramesDrawn++;
      }
      return tile;
    }
    /* The frame path: every video on show is watched for presented frames; one that has presented a frame
     * since it was last taken, has none yet, or is paused at a time other than its frame's, is taken now.
     * Videos no longer on show are let go. False when a video on show (it has a current frame) has no frame
     * to draw: VideoFrame refused it. */
    takeFrames(parts, now) {
      const shown = new Set();
      let complete = true;
      for (const {media} of parts) {
        if (media.tagName !== 'VIDEO') continue;
        shown.add(media);
        let record = this.frames.get(media);
        if (!record) {
          record = {frame: null, time: NaN, at: -Infinity, handle: null, presented: false,
            presentedFrames: null, presentationSource: null};
          this.frames.set(media, record);
        }
        if (!record.frame || record.presented || (media.paused && record.time !== media.currentTime)) this.take(media, record, now);
        if (!record.frame) complete = false;
        if (record.handle === null && this.running) this.watch(media, record);
      }
      this.keepFrames(shown);
      return complete || this.unreadable;
    }
    watch(media, record) {
      const presented = (_now, metadata = {}) => {
        record.handle = null;
        if (!this.running || this.frames.get(media) !== record) return;
        // WebKit can deliver another callback for the same presented frame around seeks and visibility
        // changes. Do not take (and temporarily pin) a second decoder surface for that same picture.
        // `presentedFrames` is monotonic when supplied; older implementations and test doubles that omit
        // it retain the normal one-callback/one-frame behaviour.
        const count = Number.isFinite(metadata.presentedFrames) ? metadata.presentedFrames : null;
        const source = videoSource(media);
        if (count !== null && count === record.presentedFrames && source === record.presentationSource) {
          record.handle = media.requestVideoFrameCallback(presented);
          return;
        }
        if (count !== null) { record.presentedFrames = count; record.presentationSource = source; }
        record.presented = true;
        // Do not let the sampling interval hide a newly presented frame. The
        // next animation update takes every pending video frame as one cohort.
        this.framesPending = true;
        record.handle = media.requestVideoFrameCallback(presented);
      };
      record.handle = media.requestVideoFrameCallback(presented);
    }
    /* Take the frame a video shows as a VideoFrame, closing the one taken before. A refusal drops the frame
     * held, so the video is not measured from an older picture than the one it shows. */
    take(media, record, now) {
      let frame;
      record.presented = false;
      try { frame = new root.VideoFrame(media); } catch (error) {
        // A frame from another origin cannot be measured at all.
        if (error && error.name === 'SecurityError') this.unreadable = true;
        record.frame?.close(); record.frame = null;
        return false;
      }
      record.frame?.close(); record.frame = frame; record.time = media.currentTime; record.at = now;
      this.framesTaken++;
      return true;
    }
    keepFrames(shown) { for (const media of [...this.frames.keys()]) if (!shown.has(media)) this.forget(media); }
    forget(media) {
      const record = this.frames.get(media);
      if (!record) return;
      if (record.handle !== null) media.cancelVideoFrameCallback?.(record.handle);
      record.frame?.close(); this.frames.delete(media);
    }
    /* The element path: which videos are read back now (never read, resized, or showing a different time or
     * source), stalest first, at most videoBudget of them (every one, by default). */
    readTiles(parts, sx, sy, now) {
      const wanted = [];
      for (const part of parts) {
        if (part.media.tagName !== 'VIDEO') continue;
        part.w = Math.max(1, Math.round(part.rect.width * sx)); part.h = Math.max(1, Math.round(part.rect.height * sy));
        const tile = this.tiles.get(part.media);
        // A new source of the same size, held at the same time (a held span's paused video), is a new picture.
        const fresh = tile && tile.w === part.w && tile.h === part.h && tile.time === part.media.currentTime
          && tile.natural === part.natural[0] + 'x' + part.natural[1] && tile.source === videoSource(part.media);
        if (!fresh) wanted.push({part, tile, age: tile ? tile.at : -Infinity});
      }
      wanted.sort((a, b) => a.age - b.age);
      for (const {part, tile} of wanted.slice(0, this.videoBudget)) this.readTile(part, tile, now);
    }
    // Read one video's current frame, cropped as object-fit: cover shows it, into its own small picture.
    readTile(part, tile, now) {
      const {media, natural, rect, w, h} = part;
      const scale = Math.max(rect.width / natural[0], rect.height / natural[1]), cw = rect.width / scale, ch = rect.height / scale;
      if (!tile) { tile = {canvas: document.createElement('canvas'), w, h, time: NaN, at: -Infinity, natural: '', source: null}; this.tiles.set(media, tile); }
      if (tile.canvas.width !== w) tile.canvas.width = w;
      if (tile.canvas.height !== h) tile.canvas.height = h;
      tile.w = w; tile.h = h;
      const tileContext = tile.tileContext || (tile.tileContext = tile.canvas.getContext('2d', {willReadFrequently: true}));
      tileContext.drawImage(media, (natural[0] - cw) / 2, (natural[1] - ch) / 2, cw, ch, 0, 0, w, h);
      tile.time = media.currentTime; tile.at = now; tile.natural = natural[0] + 'x' + natural[1]; tile.source = videoSource(media);
    }
    sample(now, force = false) {
      if (!force && now - this.lastSample < this.intervalMs) return;
      this.lastSample = now;
      let pixels;
      try {
        if (!this.draw(now)) return;
        pixels = this.context.getImageData(0, 0, this.canvas.width, this.canvas.height).data;
      } catch (error) {
        // A picture that cannot be read cannot be measured: stop, and keep every cut soft instead.
        this.measurable = false; this.stop(); this.onChange?.(this.state()); return;
      }
      this.samples++;
      const contrast = this.limiter.observe(now, pixels, this.canvas.width, this.canvas.height);
      if (contrast !== this.applied) {
        this.applied = contrast;
        if (contrast >= 1) this.target.style.removeProperty('filter');
        else this.target.style.setProperty('filter', `contrast(${contrast.toFixed(3)})`);
        this.onChange?.(this.state());
      }
    }
    // An untraced video that may not be read leaves the picture unmeasured: soften every cut while it shows.
    get fullyMeasured() { return this.measurable && !(this.untracedShown > 0 && !this.liveReads); }
    cutSeconds(requested) {
      return this.fullyMeasured ? this.limiter.cutSeconds(requested)
        : Math.max(Number(requested) || 0, this.limiter.calm ? MODES.calm.cutSeconds : MODES.standard.cutSeconds);
    }
    state() {
      return {...this.limiter.state(), measurable: this.measurable, samples: this.samples, running: this.running,
        videoSource: this.videoFrames ? 'frames' : 'elements', liveReads: this.liveReads,
        traces: {shown: this.tracedShown, untraced: this.untracedShown, framesDrawn: this.traceFramesDrawn},
        fullyMeasured: this.fullyMeasured};
    }
  }

  const api = {COLS, ROWS, REGION_COLS, REGION_ROWS, TRANSITION_DELTA, DARK_LIMIT, AREA_FRACTION, COINCIDENCE_MS,
    WINDOW_MS, CLAMP_CONTRAST, MIN_CEILING, MAX_FLASHES, RED_RATIO, RED_DISTANCE, SAMPLE_WIDTH, SAMPLE_HEIGHT, MODES,
    relativeLuminance, chromaticity, redRatio, redTransition, cellLuminance, cellColour, applyContrast, FlashMeter,
    FlashLimiter, StageGuard, TRACE_VERSION, parseTrace, traceFrameIndex, traceFrameRGBA};
  root.SimvltaneaSafety = api;
  if (typeof module === 'object' && module.exports) module.exports = api;
})(typeof globalThis === 'object' ? globalThis : this);
