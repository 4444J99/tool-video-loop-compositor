/* SIMVLTANEA device check: one tap, four panels, a receipt (issue 231).
 *
 * Staged as check.js beside check.html by browser_studio.stage_studio. The page embeds the Studio itself
 * (watch.html, same origin) with four fixed panels of the site's library and measures it on this device:
 *
 *   panels       four panels play their library clips
 *   frames       every panel presents new frames (requestVideoFrameCallback; currentTime progress otherwise)
 *   sound        every panel's own Web Audio path carries a signal (analyser RMS above a floor)
 *   stalls       no panel stops advancing for two seconds or more during the measured minute
 *   orientation  the screen is turned at least once and no loop is reset or replaced
 *   errors       no media error and no runtime error
 *   foreground   the page stays on screen for the whole run
 *
 * The tap has to land inside the Studio's own document: on iOS only a gesture in the document that owns
 * the AudioContext may start it. Once every panel plays on with sound (settle_ms after the tap, at most
 * SOUND_WAIT_MS) the measured run lasts a fixed RUN_SECONDS. At the end the page shows each
 * item in plain words and a receipt: canonical JSON (sorted keys, no spaces, integers only) carrying a
 * SHA-256 digest of itself, which tools.verification.verify_device_receipt recomputes. The same results
 * always give the same bytes. Nothing is sent anywhere: the only requests are the site's own files.
 */
(function(root) {
  'use strict';

  const SCHEMA = 'simvltanea.device-check/1';
  const RUN_SECONDS = 60;
  const PANELS = 4;
  const STUDIO_URL = 'watch.html?seed=1&mix=s0.1.2.3&evolve=0';
  const SAMPLE_MS = 100;
  const MIN_RMS_MICRO = 1000;          // 0.001 full scale, the floor the library playback check uses
  const STALL_RECORD_MS = 500;         // shorter pauses are ordinary scheduling noise and are not listed
  const STALL_LIMIT_MS = 2000;         // the two-second hold the WebKit verification fails on
  const MIN_FRAMES_PER_SECOND = 5;
  const SOUND_WAIT_MS = 10000;
  const ITEMS = ['panels', 'frames', 'sound', 'stalls', 'orientation', 'errors', 'foreground'];

  // ---- canonical JSON and SHA-256 (no crypto.subtle: a plain-http LAN address is not a secure context) ----

  function canonical(value) {
    if (value === null || typeof value === 'boolean') return JSON.stringify(value);
    if (typeof value === 'number') {
      if (!Number.isSafeInteger(value)) throw new TypeError('receipts carry integers only');
      return String(value);
    }
    if (typeof value === 'string') return JSON.stringify(value);
    if (Array.isArray(value)) return '[' + value.map(canonical).join(',') + ']';
    if (typeof value === 'object') {
      return '{' + Object.keys(value).sort().map(key => JSON.stringify(key) + ':' + canonical(value[key])).join(',') + '}';
    }
    throw new TypeError('unsupported receipt value');
  }

  const K = new Uint32Array([
    0x428a2f98, 0x71374491, 0xb5c0fbcf, 0xe9b5dba5, 0x3956c25b, 0x59f111f1, 0x923f82a4, 0xab1c5ed5,
    0xd807aa98, 0x12835b01, 0x243185be, 0x550c7dc3, 0x72be5d74, 0x80deb1fe, 0x9bdc06a7, 0xc19bf174,
    0xe49b69c1, 0xefbe4786, 0x0fc19dc6, 0x240ca1cc, 0x2de92c6f, 0x4a7484aa, 0x5cb0a9dc, 0x76f988da,
    0x983e5152, 0xa831c66d, 0xb00327c8, 0xbf597fc7, 0xc6e00bf3, 0xd5a79147, 0x06ca6351, 0x14292967,
    0x27b70a85, 0x2e1b2138, 0x4d2c6dfc, 0x53380d13, 0x650a7354, 0x766a0abb, 0x81c2c92e, 0x92722c85,
    0xa2bfe8a1, 0xa81a664b, 0xc24b8b70, 0xc76c51a3, 0xd192e819, 0xd6990624, 0xf40e3585, 0x106aa070,
    0x19a4c116, 0x1e376c08, 0x2748774c, 0x34b0bcb5, 0x391c0cb3, 0x4ed8aa4a, 0x5b9cca4f, 0x682e6ff3,
    0x748f82ee, 0x78a5636f, 0x84c87814, 0x8cc70208, 0x90befffa, 0xa4506ceb, 0xbef9a3f7, 0xc67178f2]);

  function sha256Hex(text) {
    const bytes = new TextEncoder().encode(text);
    const length = ((bytes.length + 9 + 63) >> 6) << 6;
    const data = new Uint8Array(length);
    data.set(bytes);
    data[bytes.length] = 0x80;
    const view = new DataView(data.buffer);
    view.setUint32(length - 8, Math.floor(bytes.length / 0x20000000));
    view.setUint32(length - 4, (bytes.length << 3) >>> 0);
    const h = new Uint32Array([0x6a09e667, 0xbb67ae85, 0x3c6ef372, 0xa54ff53a,
      0x510e527f, 0x9b05688c, 0x1f83d9ab, 0x5be0cd19]);
    const w = new Uint32Array(64);
    const rotr = (x, n) => (x >>> n) | (x << (32 - n));
    for (let offset = 0; offset < length; offset += 64) {
      for (let i = 0; i < 16; i++) w[i] = view.getUint32(offset + i * 4);
      for (let i = 16; i < 64; i++) {
        const s0 = rotr(w[i - 15], 7) ^ rotr(w[i - 15], 18) ^ (w[i - 15] >>> 3);
        const s1 = rotr(w[i - 2], 17) ^ rotr(w[i - 2], 19) ^ (w[i - 2] >>> 10);
        w[i] = (w[i - 16] + s0 + w[i - 7] + s1) >>> 0;
      }
      let [a, b, c, d, e, f, g, k] = h;
      for (let i = 0; i < 64; i++) {
        const t1 = (k + (rotr(e, 6) ^ rotr(e, 11) ^ rotr(e, 25)) + ((e & f) ^ (~e & g)) + K[i] + w[i]) >>> 0;
        const t2 = ((rotr(a, 2) ^ rotr(a, 13) ^ rotr(a, 22)) + ((a & b) ^ (a & c) ^ (b & c))) >>> 0;
        k = g; g = f; f = e; e = (d + t1) >>> 0; d = c; c = b; b = a; a = (t1 + t2) >>> 0;
      }
      h[0] += a; h[1] += b; h[2] += c; h[3] += d; h[4] += e; h[5] += f; h[6] += g; h[7] += k;
    }
    return Array.from(h, x => x.toString(16).padStart(8, '0')).join('');
  }

  // ---- what this device is, read from its user agent ---------------------------------------------------

  function describeDevice(userAgent, touchPoints) {
    const ua = String(userAgent || '');
    const match = pattern => { const m = pattern.exec(ua); return m ? m[1].replace(/_/g, '.') : null; };
    let platform = 'unknown', os = 'unknown';
    if (/iPhone/.test(ua)) { platform = 'iPhone'; os = 'iOS ' + (match(/iPhone OS ([\d_]+)/) || '?'); }
    else if (/iPad/.test(ua) || (/Macintosh/.test(ua) && touchPoints > 1)) {
      platform = 'iPad'; os = 'iPadOS ' + (match(/CPU OS ([\d_]+)/) || match(/Version\/([\d.]+)/) || '?');
    }
    else if (/Android/.test(ua)) { platform = 'Android'; os = 'Android ' + (match(/Android ([\d.]+)/) || '?'); }
    else if (/Macintosh/.test(ua)) { platform = 'Mac'; os = 'macOS ' + (match(/Mac OS X ([\d_.]+)/) || '?'); }
    else if (/Windows/.test(ua)) { platform = 'Windows'; os = 'Windows ' + (match(/Windows NT ([\d.]+)/) || '?'); }
    else if (/Linux|X11/.test(ua)) { platform = 'Linux'; os = 'Linux'; }
    const apple = platform === 'iPhone' || platform === 'iPad';
    let browser = 'unknown';
    const version = (name, pattern) => { const v = match(pattern); return v ? `${name} ${v}` : null; };
    browser = version('Chrome', /CriOS\/([\d.]+)/) || version('Firefox', /FxiOS\/([\d.]+)/) ||
      version('Edge', /EdgiOS\/([\d.]+)/) || version('Edge', /Edg\/([\d.]+)/) ||
      version('Chrome', /(?:Chrome|HeadlessChrome)\/([\d.]+)/) || version('Firefox', /Firefox\/([\d.]+)/) ||
      (/Safari\//.test(ua) || apple ? version('Safari', /Version\/([\d.]+)/) || 'Safari' : null) || 'unknown';
    let engine = 'unknown';
    if (apple || (/AppleWebKit/.test(ua) && !/Chrome|Chromium|CriOS/.test(ua))) engine = 'WebKit';
    else if (/Chrome|Chromium/.test(ua)) engine = 'Blink';
    else if (/Gecko\//.test(ua)) engine = 'Gecko';
    return {user_agent: ua, platform, os, browser, engine, touch_points: Math.max(0, Math.round(touchPoints || 0))};
  }

  // ---- judging a finished run (pure: the same measurements always give the same results) -----------------

  const panelName = panel => `Panel ${panel.panel}` + (panel.clip ? ` (clip ${panel.clip})` : '');
  const list = names => names.length <= 1 ? names.join('') :
    names.slice(0, -1).join(', ') + ' and ' + names[names.length - 1];

  function judge(run) {
    const results = [];
    const add = (item, passed, words) => results.push({item, passed, words});
    const panels = run.panels;
    const playing = panels.filter(panel => panel.started);
    const idle = panels.filter(panel => !panel.started);
    add('panels', playing.length === PANELS,
      playing.length === PANELS ? `Four panels played: ${list(playing.map(panel => panel.clip))}.` :
        `${playing.length} of ${PANELS} panels started playing. ${list(idle.map(panelName))} never started.`);

    const slow = panels.filter(panel => panel.method === 'frame-callback'
      ? panel.frames < run.seconds * MIN_FRAMES_PER_SECOND
      : panel.advancing_samples * 2 < panel.samples || panel.samples === 0);
    add('frames', slow.length === 0 && playing.length === PANELS,
      slow.length === 0 && playing.length === PANELS
        ? 'Every panel showed new frames for the whole run.'
        : slow.length ? `${list(slow.map(panelName))} showed too few new frames.` : 'Not every panel played.');

    let soundWords;
    const quiet = panels.filter(panel => panel.rms_micro < MIN_RMS_MICRO);
    if (!run.sound_started) soundWords = 'Sound did not start after the tap.';
    else if (quiet.length) soundWords = `${list(quiet.map(panelName))} carried no sound into the mix.`;
    else soundWords = 'Every panel was heard in the Web Audio mix.';
    add('sound', run.sound_started && quiet.length === 0 && playing.length === PANELS, soundWords);

    const frozen = panels.filter(panel => panel.longest_stall_ms >= STALL_LIMIT_MS);
    add('stalls', frozen.length === 0,
      frozen.length === 0 ? 'No panel froze for two seconds or more.' :
        frozen.map(panel => `${panelName(panel)} froze for ${(panel.longest_stall_ms / 1000).toFixed(1)} s.`).join(' '));

    let turnWords;
    if (run.resets.length) turnWords = run.resets.map(reset => reset.words).join(' ');
    else if (run.orientation_changes === 0) turnWords = 'The screen was not turned during the check.';
    else turnWords = `The screen was turned ${run.orientation_changes} time${run.orientation_changes === 1 ? '' : 's'} ` +
      'and no loop was reset or replaced.';
    add('orientation', run.orientation_changes > 0 && run.resets.length === 0, turnWords);

    add('errors', run.errors.length === 0,
      run.errors.length === 0 ? 'No media or playback errors.' : run.errors.map(error => error.words).join(' '));

    add('foreground', run.hidden_ms === 0,
      run.hidden_ms === 0 ? 'The page stayed on screen for the whole run.' :
        `The page was off screen for ${(run.hidden_ms / 1000).toFixed(1)} s, so the run does not count.`);
    return results;
  }

  function receipt(run, context) {
    const body = {
      schema: SCHEMA,
      commit: context.commit,
      device: context.device,
      viewport: context.viewport,
      seconds: run.seconds,
      settle_ms: run.settle_ms,
      panels: run.panels,
      orientation_changes: run.orientation_changes,
      errors: run.errors,
      results: judge(run),
    };
    body.passed = body.results.every(result => result.passed);
    body.digest = 'sha256:' + sha256Hex(canonical(body));
    return body;
  }

  /* Time the page spends hidden, from visibilitychange transitions rather than samples: a phone can suspend
   * the page's timers, so a background interval may begin and end between two samples. An interval still
   * open when the run ends counts up to that moment. */
  function visibilityClock(visible, now) {
    let hiddenMs = 0, hiddenAt = visible ? null : now;
    return {
      change(isVisible, at) {
        if (isVisible) { if (hiddenAt !== null) hiddenMs += at - hiddenAt; hiddenAt = null; }
        else if (hiddenAt === null) hiddenAt = at;
      },
      total(at) { return hiddenMs + (hiddenAt === null ? 0 : at - hiddenAt); },
    };
  }

  /* A panel counts as advancing on a new presented frame when frame callbacks exist; only without them
   * does a moving currentTime count, so a frozen picture over a running clock is a stall. */
  function advanced(frameCallbacks, newFrames, timeMoved) {
    return frameCallbacks ? newFrames > 0 : Boolean(timeMoved);
  }

  /* The error items for failures the Studio reported (Session.report), given the errors already noted. A
   * report from a panel whose clip already failed with a native media error is left out: that error names
   * the clip and the cause. Returns [key, words, entry] triples in report order. */
  function reportedErrors(reports, errors) {
    return reports.filter(({panel}) => !(panel && errors.some(error => error.kind === 'media' && error.panel === panel)))
      .map(({message, panel}) => [`reported:${panel}:${message}`,
        `${panel ? `Panel ${panel}: the` : 'The'} Studio reported: ${message}.`, {kind: 'runtime', panel, clip: '', code: 0}]);
  }

  /* The orientation the Studio actually laid out. It follows the Studio's own stage, not the outer page:
   * the page shapes its frame to the page's own orientation (browser_check.py), but a frame the page did
   * not shape that way could keep one layout however the phone is turned. */
  function layoutOrientation(view) {
    const runtime = view.compositionRuntime;
    if (runtime && (runtime.orientation === 'portrait' || runtime.orientation === 'landscape')) return runtime.orientation;
    const stage = view.document && view.document.querySelector('#stage');
    const box = stage && stage.getBoundingClientRect();
    const width = box && box.width ? box.width : view.innerWidth, height = box && box.height ? box.height : view.innerHeight;
    return width >= height ? 'landscape' : 'portrait';
  }

  const api = {SCHEMA, RUN_SECONDS, PANELS, ITEMS, STUDIO_URL, MIN_RMS_MICRO, STALL_LIMIT_MS,
    canonical, sha256Hex, describeDevice, judge, receipt, visibilityClock, advanced, reportedErrors, layoutOrientation};
  root.SimvltaneaDeviceCheck = api;
  if (typeof document === 'undefined' || !document.querySelector('#device-check')) return;

  // ---- the page ---------------------------------------------------------------------------------------------

  const $ = selector => document.querySelector(selector);
  const frame = $('#check-frame'), status = $('#check-status'), resultList = $('#check-results');
  const receiptBox = $('#check-receipt'), copy = $('#check-copy'), copied = $('#check-copied');
  const state = api.state = {phase: 'loading', receipt: null, text: null};
  const setStatus = words => { status.textContent = words; };

  let commit = null;
  const build = fetch('build.json', {cache: 'no-store'}).then(response => response.ok ? response.json() : null)
    .then(record => {
      if (record && typeof record.commit === 'string' && /^[0-9a-f]{40}$/.test(record.commit)) commit = record.commit;
    }).catch(() => {});

  frame.src = STUDIO_URL;
  frame.addEventListener('load', () => {
    const view = frame.contentWindow;
    const ready = () => view.compositionRuntime && view.SimvltaneaStudio && view.SimvltaneaStudio.snapshot &&
      view.SimvltaneaStudio.snapshot().seed !== null;
    const wait = setInterval(() => {
      if (!ready()) return;
      clearInterval(wait);
      state.phase = 'ready';
      setStatus('Ready. Tap the playing picture once to start.');
      view.addEventListener('pointerdown', () => { if (state.phase === 'ready') begin(view); }, true);
    }, SAMPLE_MS);
  });

  function begin(view) {
    state.phase = 'running';
    const runtime = view.compositionRuntime;
    const started = performance.now();
    const viewport = {width: Math.round(root.innerWidth), height: Math.round(root.innerHeight),
      pixel_ratio_percent: Math.round((root.devicePixelRatio || 1) * 100)};
    const frameCallbacks = typeof view.HTMLVideoElement === 'function' &&
      'requestVideoFrameCallback' in view.HTMLVideoElement.prototype;
    const counted = new WeakMap();      // media element -> presented frames
    const errors = [], resets = [], seenErrors = new Set();
    let soundStarted = false, soundSince = null, orientation = layoutOrientation(view), orientationChanges = 0;
    let timeBack = false, lastCompositionTime = null;
    const hidden = visibilityClock(document.visibilityState === 'visible', started);
    const visibilityChanged = () => hidden.change(document.visibilityState === 'visible', performance.now());
    document.addEventListener('visibilitychange', visibilityChanged);
    // Failures the Studio reports (Session.report) arrive here with the panel's node, when it has one. They
    // are noted at the next sample, after any native media error of the same moment, and a report from a
    // panel whose clip already failed natively is not repeated: the native error says more.
    const reported = [];
    const priorOnError = runtime.options && runtime.options.onError;
    if (runtime.options) runtime.options.onError = (error, node = null) => {
      reported.push({message: String(error && error.message || error), panel: node && node.ordinal || 0});
      if (priorOnError) return priorOnError(error, node);
    };
    const noteReported = () => {
      for (const [key, words, entry] of reportedErrors(reported.splice(0), errors)) noteError(key, words, entry);
    };
    // The minute is measured from the moment every panel plays on with sound. Routing a panel into Web Audio
    // can briefly hold its picture (WebKit does, one panel after another); that start-up is recorded as
    // settle_ms, and a panel that never resumes starts the minute anyway after SOUND_WAIT_MS.
    let measuring = null;

    const countFrames = media => {
      if (!frameCallbacks || counted.has(media)) return;
      counted.set(media, 0);
      const tick = () => {
        counted.set(media, counted.get(media) + 1);
        if (state.phase === 'running') media.requestVideoFrameCallback(tick);
      };
      media.requestVideoFrameCallback(tick);
    };
    const slots = [];
    const nodes = () => [...runtime.nodes.values()];
    const wanted = view.SimvltaneaStudio.snapshot().selection || [];
    for (let index = 0; index < PANELS; index++) {
      slots.push({panel: index + 1, node: null, wanted: wanted[index] || null, clip: null, birth: null, media: null, count: 0, time: null,
        lastProgress: started, longest: 0, stalls: [], frames: 0, samples: 0, advancing: 0, rms: 0,
        analyser: null, tapped: null, buffer: null, routed: null, resumed: false});
    }

    const noteError = (key, words, entry) => {
      if (seenErrors.has(key)) return;
      seenErrors.add(key);
      errors.push({...entry, words});
    };
    const mediaError = event => {
      const media = event.target;
      if (!media || !media.error) return;
      // The element belongs to one deck of one panel; a deck that never started still knows its clip.
      let owner = null, deckClip = null;
      for (const node of runtime.slots.values()) {
        const deck = (node.decks || []).find(d => d.media === media);
        if (deck) { owner = node; deckClip = deck.item ? deck.item.name : null; break; }
      }
      const slot = owner ? slots.find(s => s.panel === owner.ordinal) || null : null;
      const clip = deckClip || (owner && owner.item ? owner.item.name : null) || (slot ? slot.clip || slot.wanted : null);
      const code = media.error.code | 0;
      const reason = {1: 'loading was stopped', 2: 'a network error interrupted it',
        3: 'the browser could not decode it', 4: 'the browser cannot play this format or file'}[code] || 'it failed';
      const who = slot ? `Panel ${slot.panel}${clip ? ` could not play clip ${clip}` : ' could not play its clip'}` :
        'A clip could not be played';
      noteError(`media:${code}:${clip || media.currentSrc}`, `${who}: ${reason} (media error ${code}).`,
        {kind: 'media', panel: slot ? slot.panel : 0, clip: clip || '', code});
    };
    view.document.addEventListener('error', mediaError, true);

    const finish = () => {
      clearInterval(sampler);
      const hiddenMs = hidden.total(performance.now());  // an interval still open at the end counts too
      noteReported();
      document.removeEventListener('visibilitychange', visibilityChanged);
      if (runtime.options) runtime.options.onError = priorOnError;
      view.document.removeEventListener('error', mediaError, true);
      for (const slot of slots) {
        if (slot.analyser && slot.tapped) { try { slot.tapped.disconnect(slot.analyser); } catch (error) { /* gone */ } }
      }
      const seconds = RUN_SECONDS;
      const settle = Math.round(measuring - started);
      if (timeBack) resets.push({words: 'The composition clock went backwards: the Studio restarted.'});
      const run = {
        seconds, settle_ms: settle, sound_started: soundStarted, orientation_changes: orientationChanges, hidden_ms: Math.round(hiddenMs),
        resets, errors: errors.map(error => ({kind: error.kind, panel: error.panel, clip: error.clip, code: error.code,
          words: error.words})),
        panels: slots.map(slot => {
          const open = Math.round(performance.now() - slot.lastProgress);
          const longest = Math.max(slot.longest, open);
          if (open >= STALL_RECORD_MS) slot.stalls.push(open);
          return {panel: slot.panel, clip: slot.clip || slot.wanted || '', started: slot.clip !== null, method: frameCallbacks ? 'frame-callback' : 'current-time',
            frames: frameCallbacks ? slot.frames : 0, samples: slot.samples, advancing_samples: slot.advancing,
            rms_micro: Math.round(slot.rms * 1e6), stalls_ms: slot.stalls.slice(), longest_stall_ms: longest};
        }),
      };
      build.then(() => show(receipt(run, {commit, device: describeDevice(navigator.userAgent, navigator.maxTouchPoints),
        viewport})));
    };

    const sample = () => {
      const now = performance.now();
      const elapsed = now - started;
      const turned = layoutOrientation(view);
      const current = nodes();
      if (turned !== orientation) {
        orientation = turned; orientationChanges++;
      }
      if (runtime.error) noteError('runtime:' + String(runtime.error), `The Studio stopped: ${String(runtime.error)}.`,
        {kind: 'runtime', panel: 0, clip: '', code: 0});
      const snapshot = runtime.snapshot();
      if (lastCompositionTime !== null && snapshot.compositionTime + 0.05 < lastCompositionTime) timeBack = true;
      lastCompositionTime = snapshot.compositionTime;
      const audio = runtime.audio;
      if (!soundStarted && audio.enabled && audio.context && audio.context.state === 'running') {
        soundStarted = true; soundSince = now;
      }
      for (const slot of slots) {
        const node = current.find(n => n.ordinal === slot.panel) || current[slot.panel - 1];
        const media = node && node.media;
        if (node && media && media.error) mediaError({target: media});
        if (!node || !media) continue;
        const clip = node.item ? node.item.name : null;
        if (slot.node === null && clip) {
          slot.node = node; slot.clip = clip; slot.birth = node.birthTime ?? null;
        } else if (slot.node && (slot.node !== node || clip !== slot.clip ||
            (node.birthTime ?? null) !== slot.birth)) {
          resets.push({words: `Panel ${slot.panel} was ${clip !== slot.clip ? `replaced (clip ${slot.clip} became ${clip})`
            : `restarted (clip ${slot.clip})`}.`});
          slot.node = node; slot.clip = clip; slot.birth = node.birthTime ?? null;
        }
        countFrames(media);
        const count = frameCallbacks ? counted.get(media) || 0 : 0;
        let progressed;
        if (media === slot.media) {
          const delta = count - slot.count;
          slot.frames += Math.max(0, delta);
          progressed = advanced(frameCallbacks, delta, media.currentTime !== slot.time);
        } else {
          progressed = slot.media !== null || media.currentTime > 0;
        }
        slot.media = media; slot.count = count; slot.time = media.currentTime;
        slot.samples++;
        if (soundStarted && node.audio && slot.routed === null) slot.routed = now;
        if (progressed && slot.routed !== null && now > slot.routed) slot.resumed = true;
        if (progressed) {
          slot.advancing++;
          const gap = Math.round(now - slot.lastProgress);
          if (gap >= STALL_RECORD_MS) slot.stalls.push(gap);
          slot.longest = Math.max(slot.longest, gap);
          slot.lastProgress = now;
        }
        // Sound: an analyser after this panel's own gain, re-tapped when a handoff swaps the gain node.
        if (soundStarted && node.audio && node.audio.gain && now - soundSince > 200) {
          if (slot.tapped !== node.audio.gain) {
            if (slot.analyser && slot.tapped) { try { slot.tapped.disconnect(slot.analyser); } catch (error) { /* gone */ } }
            slot.analyser = slot.analyser || audio.context.createAnalyser();
            slot.analyser.fftSize = 2048;
            slot.buffer = slot.buffer || new view.Float32Array(2048);
            node.audio.gain.connect(slot.analyser);
            slot.tapped = node.audio.gain;
          }
          slot.analyser.getFloatTimeDomainData(slot.buffer);
          let sum = 0;
          for (let i = 0; i < slot.buffer.length; i++) sum += slot.buffer[i] * slot.buffer[i];
          slot.rms = Math.max(slot.rms, Math.sqrt(sum / slot.buffer.length));
        }
      }
      noteReported();
      if (measuring === null) {
        if (!(soundStarted && slots.every(slot => slot.resumed)) && elapsed < SOUND_WAIT_MS) {
          setStatus('Starting sound…');
          return;
        }
        measuring = now;
        for (const slot of slots) {
          Object.assign(slot, {lastProgress: now, longest: 0, stalls: [], frames: 0, samples: 0, advancing: 0});
        }
      }
      const left = Math.max(0, Math.ceil(RUN_SECONDS - (now - measuring) / 1000));
      if (!soundStarted) setStatus(`Checking without sound: it did not start. ${left} s left.`);
      else setStatus(`Checking: ${left} s left. Turn the ${'ontouchstart' in root ? 'phone' : 'screen'} sideways ` +
        'and back once, then leave it on screen.');
      if (now - measuring >= RUN_SECONDS * 1000) { state.phase = 'judging'; finish(); }
    };
    const sampler = setInterval(sample, SAMPLE_MS);
    setStatus('Starting sound…');
  }

  function show(result) {
    const text = canonical(result);
    state.receipt = result; state.text = text;
    resultList.replaceChildren(...result.results.map(item => {
      const row = document.createElement('li');
      row.dataset.item = item.item;
      row.dataset.passed = String(item.passed);
      const mark = document.createElement('strong');
      mark.textContent = item.passed ? 'Pass' : 'Fail';
      row.append(mark, ' ', item.words);
      return row;
    }));
    receiptBox.textContent = text;
    $('#check-done').hidden = false;
    setStatus(result.passed ? 'Passed. Copy the receipt and record it in the WebKit verification guide.'
      : 'Failed. The failing items are named below; the receipt records them.');
    state.phase = 'done';
  }

  copy.addEventListener('click', () => {
    if (!state.text) return;
    const done = () => { copied.textContent = 'Copied.'; };
    const fallback = () => {
      const range = document.createRange();
      range.selectNodeContents(receiptBox);
      const selection = root.getSelection();
      selection.removeAllRanges(); selection.addRange(range);
      try { document.execCommand('copy'); done(); }
      catch (error) { copied.textContent = 'Selected: copy it with the system menu.'; }
    };
    if (navigator.clipboard && navigator.clipboard.writeText) navigator.clipboard.writeText(state.text).then(done, fallback);
    else fallback();
  });
})(typeof window !== 'undefined' ? window : globalThis);
