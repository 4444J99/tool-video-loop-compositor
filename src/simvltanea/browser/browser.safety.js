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
 * Limiting: the limiter measures the frame as it reaches the screen, modelling the CSS contrast() it
 * applies to the stage (per sRGB channel, about mid grey). When any region reaches clampAt transitions in
 * the trailing second, the next frame is drawn at CLAMP_CONTRAST (0: an even grey). Every cell is then
 * constant, so all cell transitions after the clamp happen on that one frame and can make at most one
 * more region transition: no region ever exceeds clampAt + 1 transitions in any second (6, three
 * flashes, in standard mode; 3, one flash, in calm mode). Contrast returns gradually once a full second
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
  // The small picture the composed frame is sampled into before it is measured.
  const SAMPLE_WIDTH = 72, SAMPLE_HEIGHT = 54;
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
    if (!(width > 0 && height > 0) || rgba.length < width * height * 4) throw new Error('Invalid frame');
    const sums = new Float64Array(cols * rows), counts = new Uint32Array(cols * rows);
    const exact = contrast === 1;
    const lut = exact ? LINEAR : new Float64Array(256);
    if (!exact) for (let i = 0; i < 256; i++) lut[i] = linear(contrasted(i, contrast));
    for (let y = 0; y < height; y++) {
      const row = Math.min(rows - 1, Math.floor((y + .5) * rows / height));
      for (let x = 0; x < width; x++) {
        const col = Math.min(cols - 1, Math.floor((x + .5) * cols / width)), at = (y * width + x) * 4;
        const cell = row * cols + col;
        sums[cell] += .2126 * lut[rgba[at]] + .7152 * lut[rgba[at + 1]] + .0722 * lut[rgba[at + 2]];
        counts[cell]++;
      }
    }
    for (let i = 0; i < sums.length; i++) sums[i] = counts[i] ? sums[i] / counts[i] : 0;
    return sums;
  }

  class FlashMeter {
    constructor({cols = COLS, rows = ROWS, regionCols = REGION_COLS, regionRows = REGION_ROWS} = {}) {
      Object.assign(this, {cols, rows, regionCols: Math.min(regionCols, cols), regionRows: Math.min(regionRows, rows)});
      const cells = cols * rows;
      this.reference = null; this.direction = new Int8Array(cells);
      this.eventSign = new Int8Array(cells); this.eventTime = new Float64Array(cells).fill(-Infinity);
      this.regions = [];
      for (let y = 0; y + this.regionRows <= rows; y++) for (let x = 0; x + this.regionCols <= cols; x++)
        this.regions.push({x, y, last: 0, lastTime: -Infinity, times: []});
      this.time = -Infinity;
    }
    /* Add one frame at time `t` (ms, increasing) of per-cell luminance; returns the number of regions
     * that made a transition on this frame. */
    push(t, luminance) {
      if (!(t >= this.time)) throw new Error('Frames must arrive in time order');
      if (luminance.length !== this.cols * this.rows) throw new Error('Frame grid does not match the meter');
      this.time = t;
      if (!this.reference) { this.reference = Float64Array.from(luminance); this.expire(t); return 0; }
      const ref = this.reference, dir = this.direction;
      for (let i = 0; i < luminance.length; i++) {
        const v = luminance[i], r = ref[i];
        if (dir[i] === 1) { // rising: extend, or fall far enough to turn
          if (v > r) ref[i] = v;
          else if (r - v >= TRANSITION_DELTA && v < DARK_LIMIT) this.cellEvent(i, -1, v, t);
        } else if (dir[i] === -1) { // falling: extend, or rise far enough to turn
          if (v < r) ref[i] = v;
          else if (v - r >= TRANSITION_DELTA && r < DARK_LIMIT) this.cellEvent(i, 1, v, t);
        } else if (v - r >= TRANSITION_DELTA && r < DARK_LIMIT) this.cellEvent(i, 1, v, t);
        else if (r - v >= TRANSITION_DELTA && v < DARK_LIMIT) this.cellEvent(i, -1, v, t);
      }
      // A region turns when enough of its area turned the same way recently, counting only cell turns
      // newer than the region's own previous transition, so no cell turn is counted twice.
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
      this.expire(t);
      return made;
    }
    cellEvent(i, sign, value, t) {
      this.direction[i] = sign; this.reference[i] = value; this.eventSign[i] = sign; this.eventTime[i] = t;
    }
    expire(t) {
      for (const region of this.regions) while (region.times.length && t - region.times[0] >= WINDOW_MS) region.times.shift();
    }
    // The most transitions any region has made in the trailing second.
    transitions() { let most = 0; for (const region of this.regions) most = Math.max(most, region.times.length); return most; }
    lastTransition() {
      let last = -Infinity;
      for (const region of this.regions) if (region.times.length) last = Math.max(last, region.times[region.times.length - 1]);
      return last;
    }
  }

  class FlashLimiter {
    constructor({calm = false, cols = COLS, rows = ROWS} = {}) {
      this.cols = cols; this.rows = rows;
      this.meter = new FlashMeter({cols, rows});
      this.contrast = 1; this.ceiling = 1; this.time = null;
      this.clamps = 0; this.lastQuiet = -Infinity; this.peakTransitions = 0;
      this.setCalm(calm);
    }
    setCalm(calm) { this.calm = Boolean(calm); this.mode = this.calm ? MODES.calm : MODES.standard; }
    /* Observe one composed frame drawn at full contrast (raw RGBA, width x height) at time t (ms).
     * Returns the contrast to apply from the next frame on. */
    observe(t, rgba, width, height) {
      return this.observeLuminance(t, cellLuminance(rgba, width, height, this.cols, this.rows, this.contrast));
    }
    // As observe(), for a grid already measured at the contrast currently applied.
    observeLuminance(t, luminance) {
      const dt = this.time === null ? 0 : Math.min(100, Math.max(0, t - this.time)) / 1000;
      this.time = t;
      this.meter.push(t, luminance);
      const count = this.meter.transitions();
      this.peakTransitions = Math.max(this.peakTransitions, count);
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
    // How long a cut between clips should take: requested, lengthened in calm mode or near flashing.
    cutSeconds(requested) {
      const wanted = Math.max(0, Number(requested) || 0);
      if (this.calm) return Math.max(wanted, this.mode.cutSeconds);
      if (this.contrast < 1 || this.meter.transitions() >= 2) return Math.max(wanted, this.mode.cutSeconds);
      return wanted;
    }
    state() {
      return {calm: this.calm, contrast: Math.round(this.contrast * 1000) / 1000,
        ceiling: Math.round(this.ceiling * 1000) / 1000, transitions: this.meter.transitions(),
        flashes: Math.floor(this.meter.transitions() / 2), clamps: this.clamps, peakTransitions: this.peakTransitions};
    }
  }

  /* Browser side: sample what the layers show into a small canvas each animation frame, feed the
   * limiter and apply its contrast to `target` (the element holding every layer). Media are drawn where
   * they sit on screen, cropped to their panel, at their own opacity and CSS filter, onto black. */
  class StageGuard {
    constructor(target, {layers = [target], calm = false, onChange = null, width = SAMPLE_WIDTH, height = SAMPLE_HEIGHT, intervalMs = 30} = {}) {
      this.target = target; this.layers = layers; this.limiter = new FlashLimiter({calm}); this.onChange = onChange;
      this.canvas = document.createElement('canvas'); this.canvas.width = width; this.canvas.height = height;
      this.context = this.canvas.getContext('2d', {willReadFrequently: true});
      this.intervalMs = intervalMs; this.lastSample = -Infinity; this.samples = 0;
      this.measurable = Boolean(this.context); this.running = false; this.frame = null; this.applied = 1;
    }
    start() {
      if (this.running || !this.measurable) return;
      this.running = true;
      const step = now => { if (!this.running) return; this.sample(now); this.frame = requestAnimationFrame(step); };
      this.frame = requestAnimationFrame(step);
    }
    stop() { this.running = false; if (this.frame !== null) cancelAnimationFrame(this.frame); this.frame = null; }
    setCalm(calm) { this.limiter.setCalm(calm); this.onChange?.(this.state()); }
    draw() {
      const {context, canvas} = this, bounds = this.target.getBoundingClientRect();
      context.globalAlpha = 1; context.filter = 'none'; context.fillStyle = '#000';
      context.fillRect(0, 0, canvas.width, canvas.height);
      if (!(bounds.width > 0 && bounds.height > 0)) return false;
      const sx = canvas.width / bounds.width, sy = canvas.height / bounds.height;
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
            if (media.tagName === 'VIDEO' && media.readyState < 2) continue;
            const rect = media.getBoundingClientRect();
            if (!(rect.width > 0 && rect.height > 0)) continue;
            // object-fit: cover crops the source to the element's aspect.
            const scale = Math.max(rect.width / natural[0], rect.height / natural[1]);
            const cw = rect.width / scale, ch = rect.height / scale;
            context.save();
            context.beginPath();
            context.rect((clip.left - bounds.left) * sx, (clip.top - bounds.top) * sy, clip.width * sx, clip.height * sy);
            context.clip();
            context.globalAlpha = Math.min(1, alpha);
            context.filter = style.filter && style.filter !== 'none' ? style.filter : 'none';
            context.drawImage(media, (natural[0] - cw) / 2, (natural[1] - ch) / 2, cw, ch,
              (rect.left - bounds.left) * sx, (rect.top - bounds.top) * sy, rect.width * sx, rect.height * sy);
            context.restore();
          }
        }
      }
      return true;
    }
    sample(now) {
      if (now - this.lastSample < this.intervalMs) return;
      this.lastSample = now;
      let pixels;
      try {
        if (!this.draw()) return;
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
    cutSeconds(requested) {
      return this.measurable ? this.limiter.cutSeconds(requested)
        : Math.max(Number(requested) || 0, this.limiter.calm ? MODES.calm.cutSeconds : MODES.standard.cutSeconds);
    }
    state() { return {...this.limiter.state(), measurable: this.measurable, samples: this.samples, running: this.running}; }
  }

  const api = {COLS, ROWS, REGION_COLS, REGION_ROWS, TRANSITION_DELTA, DARK_LIMIT, AREA_FRACTION, COINCIDENCE_MS,
    WINDOW_MS, CLAMP_CONTRAST, MIN_CEILING, MAX_FLASHES, SAMPLE_WIDTH, SAMPLE_HEIGHT, MODES, relativeLuminance, cellLuminance,
    applyContrast, FlashMeter, FlashLimiter, StageGuard};
  root.SimvltaneaSafety = api;
  if (typeof module === 'object' && module.exports) module.exports = api;
})(typeof globalThis === 'object' ? globalThis : this);
