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
   * for measurements of the cost of reads, never as the default.
   * Taking a VideoFrame from a <video> costs the same copy on macOS WebKit (run 46811485000), so a WebKit
   * browser (navigator.vendor 'Apple Computer, Inc.') with WebGL 2 takes a third path: each sample uploads
   * every video on show whose time has moved into a WebGL texture (texImage2D, a copy that stays on the
   * GPU), reduces it there to its small picture (mipmapped, so each pixel is the mean of the area it
   * covers) and reads back only those small pictures, all in one readPixels into a pixel buffer that the
   * page does not wait for: the sample is measured once the GPU has finished (GPU_WAIT_MS at most). No
   * <video> is drawn into a 2D canvas and no VideoFrame is taken. If WebGL is lost, the guard falls back to
   * the paths above. */
  const VIDEO_BUDGET = Infinity;
  // The longest the GPU path lets a begun read run before it waits for the GPU to finish it.
  const GPU_WAIT_MS = 100;
  const APPLE_VENDOR = 'Apple Computer, Inc.';
  // Which way a guard samples videos, from what the browser offers: 'gl', 'frames' or 'elements'.
  function videoSourceFor({vendor = '', gl = false, frames = false, requested = 'auto'} = {}) {
    if (requested === 'elements') return 'elements';
    if (gl && (requested === 'gl' || (requested === 'auto' && vendor === APPLE_VENDOR))) return 'gl';
    return frames ? 'frames' : 'elements';
  }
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
  /* The share of its picture a video shows and where the crop sits, from its computed object-fit and
 * object-position (object-fit: cover is the only framing the trace crop reproduces). Returns null for any
 * other framing, so that video is treated as unmeasured and never measured against a different crop. */
function coverFraming(style, natural, rect) {
  const fit = style && style.objectFit;
  if (fit && fit !== 'cover') return null;
  const scale = Math.max(rect.width / natural[0], rect.height / natural[1]);
  const free = [rect.width - natural[0] * scale, rect.height - natural[1] * scale];  // <= 0 along the cropped axis
  const tokens = String((style && style.objectPosition) || '50% 50%').trim().split(/\s+/);
  if (tokens.length !== 2) return null;
  const at = [];
  for (let axis = 0; axis < 2; axis++) {
    const token = tokens[axis], value = parseFloat(token);
    if (!Number.isFinite(value)) return null;
    if (token.endsWith('%')) at.push(Math.min(1, Math.max(0, value / 100)));
    else if (token.endsWith('px')) at.push(free[axis] < -1e-6 ? Math.min(1, Math.max(0, value / free[axis])) : 0.5);
    else return null;
  }
  return {fw: rect.width / scale / natural[0], fh: rect.height / scale / natural[1], px: at[0], py: at[1]};
}
/* Whether a flash trace still resolves the picture the viewer sees. Cover framing already selects
 * framing.fw × framing.fh of the source; a zoomed or sliced element can show only a small share of
 * that media box. When the remaining patch maps to fewer than two trace pixels on either axis, the
 * 72 px trace has already area-averaged away flashes that fill the panel, so the clip stays untraced. */
function traceResolvesDisplay(framing, trace, rect, clip) {
  if (!framing || !trace || !rect || !clip) return false;
  const right = (box) => (Number.isFinite(box.right) ? box.right : box.left + box.width);
  const bottom = (box) => (Number.isFinite(box.bottom) ? box.bottom : box.top + box.height);
  if (!(rect.width > 0 && rect.height > 0)) return false;
  const visW = Math.max(0, Math.min(right(rect), right(clip)) - Math.max(rect.left, clip.left));
  const visH = Math.max(0, Math.min(bottom(rect), bottom(clip)) - Math.max(rect.top, clip.top));
  const shown = Math.min(visW / rect.width, visH / rect.height);
  return framing.fw * shown * trace.width >= 2 && framing.fh * shown * trace.height >= 2;
}
/* Whether an incoming cut may treat a loaded cover-fit trace as measurable. Fail closed when fit is
 * not cover, the media has no dimensions yet, or the visible crop maps to under two trace pixels. */
function incomingTraceMeasurable(detail, trace, clip) {
  if (!trace || !detail) return false;
  if ((detail.incomingFit ?? 'cover') !== 'cover') return false;
  const media = detail.incomingMedia;
  if (!media) return false;
  const width = Number(media.videoWidth), height = Number(media.videoHeight);
  if (!(width > 0 && height > 0)) return false;
  const rect = typeof media.getBoundingClientRect === 'function'
    ? media.getBoundingClientRect()
    : {left: 0, top: 0, width: 0, height: 0, right: 0, bottom: 0};
  const view = media.ownerDocument && media.ownerDocument.defaultView;
  const style = view && typeof view.getComputedStyle === 'function'
    ? view.getComputedStyle(media)
    : {objectFit: 'cover', objectPosition: '50% 50%'};
  const framing = coverFraming(style, [width, height], rect);
  return traceResolvesDisplay(framing, trace, rect, clip || rect);
}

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
  /* The WebGL path: reduces videos to small pictures on the GPU and reads back only those. One texture
   * takes each video in turn (texImage2D, then generateMipmap); a quad draws the part object-fit: cover
   * shows into that video's rows of an atlas (one tile under another, top row first), and one readPixels
   * returns every tile. Throws when WebGL 2 is unavailable; read() throws SecurityError for a video from
   * another origin and returns null once the context is lost. */
  const VERTEX = `#version 300 es
in vec2 corner; uniform vec4 crop; out vec2 uv;
void main() { uv = crop.xy + (corner + 1.0) * 0.5 * crop.zw; gl_Position = vec4(corner, 0.0, 1.0); }`;
  const FRAGMENT = `#version 300 es
precision highp float; in vec2 uv; uniform sampler2D picture; out vec4 colour;
// The texture is premultiplied, so mipmaps average light, not colour; alpha is kept, as the 2D canvas keeps it.
void main() { vec4 c = texture(picture, uv); colour = c.a > 0.0 ? vec4(c.rgb / c.a, c.a) : vec4(0.0); }`;
  class VideoTileReader {
    constructor(doc = root.document) {
      const canvas = doc.createElement('canvas'); canvas.width = 1; canvas.height = 1;
      const gl = canvas.getContext('webgl2', {alpha: false, antialias: false, depth: false, stencil: false,
        premultipliedAlpha: false, preserveDrawingBuffer: false, powerPreference: 'low-power'});
      if (!gl) throw new Error('WebGL 2 is not available');
      this.canvas = canvas; this.gl = gl; this.lost = false; this.uploads = 0; this.readbacks = 0; this.waited = 0;
      this.packed = null; this.packedBytes = 0;
      canvas.addEventListener('webglcontextlost', event => { event.preventDefault(); this.lost = true; });
      const shader = (type, source) => {
        const made = gl.createShader(type); gl.shaderSource(made, source); gl.compileShader(made);
        if (!gl.getShaderParameter(made, gl.COMPILE_STATUS)) throw new Error(gl.getShaderInfoLog(made) || 'shader');
        return made;
      };
      const program = gl.createProgram();
      gl.attachShader(program, shader(gl.VERTEX_SHADER, VERTEX)); gl.attachShader(program, shader(gl.FRAGMENT_SHADER, FRAGMENT));
      gl.linkProgram(program);
      if (!gl.getProgramParameter(program, gl.LINK_STATUS)) throw new Error(gl.getProgramInfoLog(program) || 'program');
      gl.useProgram(program);
      this.cropAt = gl.getUniformLocation(program, 'crop');
      gl.uniform1i(gl.getUniformLocation(program, 'picture'), 0);
      const corners = gl.createBuffer(); gl.bindBuffer(gl.ARRAY_BUFFER, corners);
      gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 1, -1, -1, 1, 1, 1]), gl.STATIC_DRAW);
      const corner = gl.getAttribLocation(program, 'corner');
      gl.enableVertexAttribArray(corner); gl.vertexAttribPointer(corner, 2, gl.FLOAT, false, 0, 0);
      gl.pixelStorei(gl.UNPACK_FLIP_Y_WEBGL, false); gl.pixelStorei(gl.UNPACK_PREMULTIPLY_ALPHA_WEBGL, true);
      gl.pixelStorei(gl.PACK_ALIGNMENT, 1);
      gl.activeTexture(gl.TEXTURE0);
      this.picture = gl.createTexture(); gl.bindTexture(gl.TEXTURE_2D, this.picture);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR_MIPMAP_LINEAR);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.LINEAR);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
      this.atlas = gl.createTexture(); this.atlasSize = [0, 0];
      this.target = gl.createFramebuffer();
      gl.disable(gl.BLEND); gl.disable(gl.DEPTH_TEST); gl.disable(gl.DITHER);
    }
    // items: [{media, crop: [x, y, w, h] in the video's own pixels, natural: [w, h], w, h}].
    // Returns one Uint8ClampedArray of w * h RGBA pixels (top row first) per item, or null if lost.
    read(items) {
      if (!items.length) return [];
      const pending = this.begin(items);
      return pending && this.finish(pending);
    }
    /* Upload and reduce now, and start reading the atlas back into a pixel buffer without waiting for
     * the GPU: ready() says when it has arrived, finish() takes it. Null once the context is lost. */
    begin(items) {
      const {gl} = this;
      if (this.lost || gl.isContextLost()) { this.lost = true; return null; }
      const width = Math.max(...items.map(item => item.w)), height = items.reduce((sum, item) => sum + item.h, 0);
      if (this.atlasSize[0] !== width || this.atlasSize[1] !== height) {
        gl.bindTexture(gl.TEXTURE_2D, this.atlas);
        gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA8, width, height, 0, gl.RGBA, gl.UNSIGNED_BYTE, null);
        gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.NEAREST);
        gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.NEAREST);
        gl.bindFramebuffer(gl.FRAMEBUFFER, this.target);
        gl.framebufferTexture2D(gl.FRAMEBUFFER, gl.COLOR_ATTACHMENT0, gl.TEXTURE_2D, this.atlas, 0);
        this.atlasSize = [width, height];
      }
      gl.bindFramebuffer(gl.FRAMEBUFFER, this.target);
      gl.bindTexture(gl.TEXTURE_2D, this.picture);
      let top = 0;
      for (const item of items) {
        // A video from another origin throws SecurityError here, as drawing it into a 2D canvas would.
        gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.RGBA, gl.UNSIGNED_BYTE, item.media);
        gl.generateMipmap(gl.TEXTURE_2D);
        this.uploads++;
        const [x, y, w, h] = item.crop, [nw, nh] = item.natural;
        gl.uniform4f(this.cropAt, x / nw, y / nh, w / nw, h / nh);
        // Clip-space y = -1 is the atlas's first row, so each tile is stored top row first.
        gl.viewport(0, top, item.w, item.h);
        gl.drawArrays(gl.TRIANGLE_STRIP, 0, 4);
        top += item.h;
      }
      const bytes = width * height * 4;
      this.packed ||= gl.createBuffer();
      gl.bindBuffer(gl.PIXEL_PACK_BUFFER, this.packed);
      if (this.packedBytes !== bytes) { gl.bufferData(gl.PIXEL_PACK_BUFFER, bytes, gl.STREAM_READ); this.packedBytes = bytes; }
      gl.readPixels(0, 0, width, height, gl.RGBA, gl.UNSIGNED_BYTE, 0);
      gl.bindBuffer(gl.PIXEL_PACK_BUFFER, null);
      const fence = gl.fenceSync(gl.SYNC_GPU_COMMANDS_COMPLETE, 0);
      gl.flush();
      return {items, width, height, fence};
    }
    // Whether the GPU has finished a begun read (never blocks).
    ready(pending) {
      const {gl} = this;
      if (this.lost || gl.isContextLost()) return true;
      return gl.getSyncParameter(pending.fence, gl.SYNC_STATUS) === gl.SIGNALED;
    }
    // The small pictures of a begun read (waits for the GPU only if it has not finished), or null if lost.
    finish(pending) {
      const {gl} = this, {items, width, height, fence} = pending;
      if (this.lost || gl.isContextLost()) { this.lost = true; return null; }
      if (gl.getSyncParameter(fence, gl.SYNC_STATUS) !== gl.SIGNALED) this.waited++;
      gl.deleteSync(fence);
      const pixels = new Uint8Array(width * height * 4);
      gl.bindBuffer(gl.PIXEL_PACK_BUFFER, this.packed);
      gl.getBufferSubData(gl.PIXEL_PACK_BUFFER, 0, pixels);
      gl.bindBuffer(gl.PIXEL_PACK_BUFFER, null);
      this.readbacks++;
      if (gl.isContextLost()) { this.lost = true; return null; }
      const tiles = [];
      let top = 0;
      for (const item of items) {
        const tile = new Uint8ClampedArray(item.w * item.h * 4);
        for (let row = 0; row < item.h; row++) {
          const from = ((top + row) * width) * 4;
          tile.set(pixels.subarray(from, from + item.w * 4), row * item.w * 4);
        }
        tiles.push(tile); top += item.h;
      }
      return tiles;
    }
    release() {
      const lose = this.gl.getExtension('WEBGL_lose_context');
      this.lost = true; lose?.loseContext();
    }
  }

  /* Browser side: sample what the layers show into a small canvas each animation frame, feed the
   * limiter and apply its contrast to `target` (the element holding every layer). Media are drawn where
   * they sit on screen, cropped to their panel, at their own opacity and CSS filter, onto black.
   * `videoFrames: false` keeps to reading elements back even where VideoFrame exists (for tests);
   * `videoSource` ('auto', 'gl', 'frames' or 'elements') asks for a path, as videoSourceFor() decides.
   * `traceFor(video)` returns the flash trace of the clip a video plays (or null): a traced video is drawn
   * from its trace and never read. An untraced one is read live where `liveReads` allows it (by default
   * everywhere but WebKit, where reading a playing video back starves playback by any path; with it on, the
   * path `videoSource` names is used, including the GPU path on WebKit); where it does not, it is left out
   * of the picture, non-video layers (`<canvas>`, `<img>`) are still measured, and every cut is softened
   * while it is on show, as when the picture cannot be read. */
  // What a <video> plays: its resolved URL, or its stream or object.
  const videoSource = media => media.currentSrc || media.srcObject || media.src || null;

  class StageGuard {
    constructor(target, {layers = [target], calm = false, onChange = null, width = SAMPLE_WIDTH, height = SAMPLE_HEIGHT, intervalMs = 0, videoBudget = VIDEO_BUDGET, videoFrames = true, traceFor = null, videoSource = 'auto', liveReads = !isWebKit()} = {}) {
      this.target = target; this.layers = layers; this.limiter = new FlashLimiter({calm}); this.onChange = onChange;
      this.canvas = document.createElement('canvas'); this.canvas.width = width; this.canvas.height = height;
      this.context = this.canvas.getContext('2d', {willReadFrequently: true});
      this.intervalMs = intervalMs; this.lastSample = -Infinity; this.samples = 0;
      this.videoBudget = videoBudget === Infinity ? Infinity : Math.max(1, Math.floor(videoBudget) || 1);
      // One small picture per <video> on the element path: the frame as last read, its media time, source, when read.
      this.tiles = new WeakMap();
      // The frame path: per <video>, the latest VideoFrame taken, its media time, when, and its callback.
      const Video = root.HTMLVideoElement;
      this.framesCapable = typeof root.VideoFrame === 'function' && Boolean(Video)
        && typeof Video.prototype.requestVideoFrameCallback === 'function';
      this.liveReads = Boolean(liveReads);
      this.source = videoSourceFor({vendor: root.navigator?.vendor || '', gl: typeof root.WebGL2RenderingContext === 'function',
        frames: this.framesCapable, requested: videoFrames === false ? 'elements' : videoSource});
      // The GPU path's reader, made when first needed and let go when the guard stops.
      this.gpu = null; this.tilesUploaded = 0; this.pending = null;
      if (this.source === 'gl' && this.liveReads && !this.openGpu()) this.leaveGpu();
      this.videoFrames = this.source === 'frames';
      this.frames = new Map(); this.framesTaken = 0; this.unreadable = false;
      this.measurable = Boolean(this.context); this.running = false; this.frame = null; this.applied = 1;
      this.framesPending = false;
      this.traceFor = typeof traceFor === 'function' ? traceFor : null;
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
      for (const media of [...this.frames.keys()]) this.forget(media);
      this.gpu?.release(); this.gpu = null; this.pending = null;
    }
    openGpu() {
      try { this.gpu = new VideoTileReader(); return true; } catch (error) { this.gpu = null; return false; }
    }
    // WebGL is unavailable or lost: sample from presented frames where possible, else from elements.
    leaveGpu() {
      this.gpu?.release(); this.gpu = null; this.pending = null;
      this.source = this.framesCapable ? 'frames' : 'elements'; this.videoFrames = this.source === 'frames';
    }
    setCalm(calm) { this.limiter.setCalm(calm); this.onChange?.(this.state()); }
    // Draw the composed picture into the measuring canvas now (the GPU path reads back synchronously).
    draw(now = performance.now()) {
      const scene = this.collect();
      if (!scene) { this.keepFrames(new Set()); return false; }
      const {live, sx, sy} = scene;
      if (this.source === 'gl' && !this.uploadTiles(live, sx, sy, now)) this.leaveGpu();
      return this.compose(scene, now);
    }
    // What the layers show: every medium on show with its place, clip, opacity and filter; null if no area.
    // Videos are left out (and counted in untracedShown) when live reads are off.
    collect() {
      const {canvas} = this, bounds = this.target.getBoundingClientRect();
      if (!(bounds.width > 0 && bounds.height > 0)) {
        // With no stage geometry we cannot tell which videos are actually painted. WebKit still cannot
        // read them, so retain the conservative pre-sample assumption until a visible draw can count them.
        this.untracedShown = this.liveReads ? 0 : this.countVideos();
        return null;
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
            if (!(alpha > 0) || style.display === 'none') continue;
            // Count unready videos before rejecting missing intrinsic size: readyState 0 often
            // reports 0×0, and that picture must stay unmeasured (soft cuts) on WebKit.
            if (media.tagName === 'VIDEO' && media.readyState < 2) { unready++; continue; }
            const natural = media.videoWidth ? [media.videoWidth, media.videoHeight]
              : media.naturalWidth ? [media.naturalWidth, media.naturalHeight] : [media.width, media.height];
            if (!(natural[0] > 0 && natural[1] > 0)) continue;
            const rect = media.getBoundingClientRect();
            if (!(rect.width > 0 && rect.height > 0)) continue;
            parts.push({media, style, boxStyle, filter: style.filter, zIndex: Number(boxStyle.zIndex) || 0, alpha, clip, rect, natural});
          }
        }
      }
      // Traced videos are drawn from their traces; only untraced ones may be read live.
      const traced = new Map(), live = [];
      this.tracedShown = 0; this.untracedShown = unready;  // an unready video's picture is unmeasured while it shows
      for (const part of parts) {
        if (part.media.tagName !== 'VIDEO') { live.push(part); continue; }
        part.framing = coverFraming(part.style, part.natural, part.rect);
        const trace = part.framing ? this.traceFor?.(part.media) || null : null;
        if (trace && traceResolvesDisplay(part.framing, trace, part.rect, part.clip)) {
          traced.set(part.media, this.traceTile(part.media, trace)); this.tracedShown++;
        }
        else { this.untracedShown++; if (this.liveReads) live.push(part); }
      }
      return {bounds, sx, sy, parts, live, traced};
    }
    /* Keep a collected scene as it is now, for the GPU path to measure when its read arrives: every canvas
     * and image on show is drawn now into a small still of its own (cropped as object-fit: cover shows it),
     * so the picture measured is the one shown when the videos were uploaded, never newer canvases beside
     * older video pixels. Every place, clip, opacity, filter and stacking order is already a value. */
    freeze(scene) {
      // A traced video's small canvas is redrawn as the video plays: keep the frame it shows now.
      const kept = new Map();
      for (const [media, tile] of scene.traced) {
        const canvas = document.createElement('canvas'); canvas.width = tile.canvas.width; canvas.height = tile.canvas.height;
        canvas.getContext('2d').drawImage(tile.canvas, 0, 0); kept.set(media, {trace: tile.trace, canvas});
      }
      scene.traced = kept;
      for (const part of scene.parts) {
        if (part.media.tagName === 'VIDEO') continue;
        const {media, natural, rect} = part;
        const w = Math.max(1, Math.round(rect.width * scene.sx)), h = Math.max(1, Math.round(rect.height * scene.sy));
        const scale = Math.max(rect.width / natural[0], rect.height / natural[1]), cw = rect.width / scale, ch = rect.height / scale;
        const canvas = document.createElement('canvas'); canvas.width = w; canvas.height = h;
        canvas.getContext('2d').drawImage(media, (natural[0] - cw) / 2, (natural[1] - ch) / 2, cw, ch, 0, 0, w, h);
        part.still = {canvas, w, h};
      }
      return scene;
    }
    // Draw a collected scene; videos come from frames, or from the small pictures the paths keep.
    compose({bounds, sx, sy, parts, live, traced}, now) {
      const {context, canvas} = this;
      context.globalAlpha = 1; context.filter = 'none'; context.fillStyle = '#000';
      context.fillRect(0, 0, canvas.width, canvas.height);
      if (this.videoFrames && !this.takeFrames(live, now)) {
        // A video on show gave no frame: never leave it unmeasured, read elements from now on.
        this.videoFrames = false; this.source = 'elements'; for (const media of [...this.frames.keys()]) this.forget(media);
      }
      if (this.source === 'elements') this.readTiles(live, sx, sy, now);
      if (this.unreadable) throw new Error('A video frame cannot be read');
      // CSS z-index, then document order, is the order in which overlapping decks are painted.
      parts.sort((a, b) => a.zIndex - b.zIndex ||
        (a.media.compareDocumentPosition(b.media) & Node.DOCUMENT_POSITION_FOLLOWING ? -1 : 1));
      for (const part of parts) {
        const {media, filter, alpha, clip, rect} = part;
        let source = media, natural = part.natural, crop = null;
        const tile = traced.get(media);
        if (tile) {
          // object-fit: cover at the video's own object-position, taken as fractions of the trace picture.
          const {fw, fh, px, py} = part.framing;
          const {width: tw, height: th} = tile.trace;
          source = tile.canvas; crop = [(1 - fw) * px * tw, (1 - fh) * py * th, fw * tw, fh * th];
        } else if (part.still) {
          source = part.still.canvas; crop = [0, 0, part.still.w, part.still.h];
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
        context.filter = filter && filter !== 'none' ? filter : 'none';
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
      for (const {part, tile} of this.staleTiles(parts, sx, sy).slice(0, this.videoBudget)) this.readTile(part, tile, now);
    }
    // Every video on show whose small picture is missing, resized or of another time, stalest first.
    staleTiles(parts, sx, sy) {
      const wanted = [];
      for (const part of parts) {
        if (part.media.tagName !== 'VIDEO') continue;
        part.w = Math.max(1, Math.round(part.rect.width * sx)); part.h = Math.max(1, Math.round(part.rect.height * sy));
        const tile = this.tiles.get(part.media);
        // A new source of the same size, held at the same time (a held span's paused video), is a new picture.
        const fresh = tile && tile.w === part.w && tile.h === part.h && tile.time === part.media.currentTime
          && tile.natural === part.natural[0] + 'x' + part.natural[1] && tile.source === videoSource(part.media);
        if (!fresh) wanted.push({part, tile, age: tile ? tile.at : -Infinity, time: part.media.currentTime,
          source: videoSource(part.media)});
      }
      wanted.sort((a, b) => a.age - b.age);
      return wanted;
    }
    /* The GPU path: every stale video is reduced to its small picture on the GPU and the pictures are
     * read back together. False when WebGL cannot be used (the guard then leaves this path). */
    uploadTiles(parts, sx, sy, now) {
      if (!this.gpu && !this.openGpu()) return false;
      const wanted = this.staleTiles(parts, sx, sy);
      if (!wanted.length) return true;
      let pictures;
      try { pictures = this.gpu.read(this.tileItems(wanted)); } catch (error) {
        // A video from another origin cannot be measured; any other failure leaves the GPU path.
        if (error && error.name === 'SecurityError') { this.unreadable = true; return true; }
        return false;
      }
      if (!pictures) return false;
      this.keepTiles(wanted, pictures, now);
      return true;
    }
    // What the GPU reader needs for each stale video: the part object-fit: cover shows, and the tile size.
    tileItems(wanted) {
      return wanted.map(({part}) => {
        const {media, natural, rect, w, h} = part;
        const scale = Math.max(rect.width / natural[0], rect.height / natural[1]), cw = rect.width / scale, ch = rect.height / scale;
        return {media, natural, w, h, crop: [(natural[0] - cw) / 2, (natural[1] - ch) / 2, cw, ch]};
      });
    }
    // Keep the small pictures the GPU returned, each as of the media time it was uploaded at.
    keepTiles(wanted, pictures, now) {
      wanted.forEach(({part, tile, time, source}, index) => {
        const {media, natural, w, h} = part;
        tile = this.tileFor(media, this.tiles.get(media) || tile, w, h);
        tile.tileContext.putImageData(new ImageData(pictures[index], w, h), 0, 0);
        tile.time = time ?? media.currentTime; tile.at = now; tile.natural = natural[0] + 'x' + natural[1];
        // What the video played when it was uploaded, not now: a source changed meanwhile is a new picture.
        tile.source = source === undefined ? videoSource(media) : source;
        this.tilesUploaded++;
      });
    }
    // A video's small picture, made or resized to w x h.
    tileFor(media, tile, w, h) {
      if (!tile) { tile = {canvas: document.createElement('canvas'), w, h, time: NaN, at: -Infinity, natural: '', source: null}; this.tiles.set(media, tile); }
      if (tile.canvas.width !== w) tile.canvas.width = w;
      if (tile.canvas.height !== h) tile.canvas.height = h;
      tile.w = w; tile.h = h;
      tile.tileContext ||= tile.canvas.getContext('2d', {willReadFrequently: true});
      return tile;
    }
    // Read one video's current frame, cropped as object-fit: cover shows it, into its own small picture.
    readTile(part, tile, now) {
      const {media, natural, rect, w, h} = part;
      const scale = Math.max(rect.width / natural[0], rect.height / natural[1]), cw = rect.width / scale, ch = rect.height / scale;
      tile = this.tileFor(media, tile, w, h);
      tile.tileContext.drawImage(media, (natural[0] - cw) / 2, (natural[1] - ch) / 2, cw, ch, 0, 0, w, h);
      tile.time = media.currentTime; tile.at = now; tile.natural = natural[0] + 'x' + natural[1]; tile.source = videoSource(media);
    }
    sample(now, force = false) {
      // A read that has arrived is measured, and the next one may begin on the same frame.
      if (this.pending) { this.settle(now); if (this.pending) return; }
      if (!force && now - this.lastSample < this.intervalMs) return;
      this.lastSample = now;
      if (this.source === 'gl') {
        // Start the GPU read and measure when it arrives, so the page never waits on the GPU.
        const scene = this.collect();
        if (!scene) { this.keepFrames(new Set()); return; }
        const wanted = this.staleTiles(scene.live, scene.sx, scene.sy);
        if (wanted.length) {
          if (!this.gpu && !this.openGpu()) { this.leaveGpu(); this.lastSample = -Infinity; return; }
          let begun;
          try { begun = this.gpu.begin(this.tileItems(wanted)); } catch (error) {
            if (error && error.name === 'SecurityError') { this.unreadable = true; this.measure(now, null); return; }
            this.leaveGpu(); this.lastSample = -Infinity; return;
          }
          if (!begun) { this.leaveGpu(); this.lastSample = -Infinity; return; }
          this.pending = {begun, wanted, at: now, scene: this.freeze(scene)};
          return;
        }
        this.measure(now, scene);
        return;
      }
      this.measure(now);
    }
    /* A GPU read begun at a sample: once the GPU has finished (or GPU_WAIT_MS has passed, when the
     * reader waits for it), its small pictures are kept and the picture is composed and measured. */
    settle(now) {
      const {begun, wanted, at, scene} = this.pending;
      if (!this.gpu.ready(begun) && now - at < GPU_WAIT_MS) return;
      this.pending = null;
      const pictures = this.gpu.finish(begun);
      if (!pictures) { this.leaveGpu(); this.lastSample = -Infinity; return; }
      this.keepTiles(wanted, pictures, at);
      // The scene as it was when the read began, so its videos and everything else are of the same moment,
      // observed at that moment.
      this.measure(now, scene, at);
    }
    /* Compose (or draw) the picture, read it and feed the limiter, which is told the picture was shown at
     * `shownAt` (by default now): a GPU read's frozen scene is observed at the time it was captured, so a
     * newer picture measured on the same frame is never given the same time and both edges of a flash count. */
    measure(now, scene, shownAt = now) {
      let pixels;
      try {
        if (this.unreadable) throw new Error('A video frame cannot be read');
        if (scene ? !this.compose(scene, now) : !this.draw(now)) return;
        pixels = this.context.getImageData(0, 0, this.canvas.width, this.canvas.height).data;
      } catch (error) {
        // A picture that cannot be read cannot be measured: stop, and keep every cut soft instead.
        this.measurable = false; this.stop(); this.onChange?.(this.state()); return;
      }
      this.samples++;
      const contrast = this.limiter.observe(shownAt, pixels, this.canvas.width, this.canvas.height);
      if (contrast !== this.applied) {
        this.applied = contrast;
        if (contrast >= 1) this.target.style.removeProperty('filter');
        else this.target.style.setProperty('filter', `contrast(${contrast.toFixed(3)})`);
        this.onChange?.(this.state());
      }
    }
    // An untraced video that may not be read leaves the picture unmeasured: soften every cut while it shows.
    get fullyMeasured() { return this.measurable && !(this.untracedShown > 0 && !this.liveReads); }
    // `detail.incomingTraced === false` covers a cut whose incoming WebKit clip is not yet visible: the
    // outgoing picture may still look fully measured, but the short crossfade would reveal an unreadable clip.
    cutSeconds(requested, detail = null) {
      const floor = this.limiter.calm ? MODES.calm.cutSeconds : MODES.standard.cutSeconds;
      if (!this.liveReads && detail && detail.incomingTraced === false)
        return Math.max(Number(requested) || 0, floor);
      return this.fullyMeasured ? this.limiter.cutSeconds(requested)
        : Math.max(Number(requested) || 0, floor);
    }
    state() {
      return {...this.limiter.state(), measurable: this.measurable, samples: this.samples, running: this.running,
        videoSource: this.source, liveReads: this.liveReads,
        traces: {shown: this.tracedShown, untraced: this.untracedShown, framesDrawn: this.traceFramesDrawn},
        fullyMeasured: this.fullyMeasured};
    }
  }

  const api = {COLS, ROWS, REGION_COLS, REGION_ROWS, TRANSITION_DELTA, DARK_LIMIT, AREA_FRACTION, COINCIDENCE_MS,
    WINDOW_MS, CLAMP_CONTRAST, MIN_CEILING, MAX_FLASHES, RED_RATIO, RED_DISTANCE, SAMPLE_WIDTH, SAMPLE_HEIGHT, GPU_WAIT_MS, MODES,
    videoSourceFor, VideoTileReader, relativeLuminance, chromaticity, redRatio, redTransition, cellLuminance, cellColour, applyContrast, FlashMeter,
    FlashLimiter, StageGuard, TRACE_VERSION, parseTrace, traceFrameIndex, traceFrameRGBA, coverFraming,
    traceResolvesDisplay, incomingTraceMeasurable};
  root.SimvltaneaSafety = api;
  if (typeof module === 'object' && module.exports) module.exports = api;
})(typeof globalThis === 'object' ? globalThis : this);
