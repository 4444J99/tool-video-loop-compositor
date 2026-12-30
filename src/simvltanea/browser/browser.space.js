/* SIMVLTANEA space: every session is a projection on an implied cube, all playing at once.
 * No dependencies. Pictures are muted <video> textures (paused when far or out of view); sound is a separate
 * looping buffer per session, so culling a picture never stops its sound. Flashing is held by the Studio's
 * limiter (browser.safety.js, staged in front of this file): it dims the whole picture until it cannot flash.
 */
(() => {
  'use strict';

  const EYE = 1.7;
  const CEILING = 7;
  const HALF = 1.15;
  const MAX_DECODING = 24;
  const FAR = 34;
  // The brightest level at which even white stays under 0.1 relative luminance, the smallest step a flash is
  // made of: the space stays visible while held. Red flashes do not depend on brightness, so those still go to black.
  const DIM = 0.34;
  // Flashing is kept low at its source, so the limiter rarely has to act: pictures are drawn below full
  // strength, and the view turns no faster than this (radians a second), by key, button or drag.
  const PICTURE_GAIN = 0.55;
  const TURN_RATE = 1.2;
  // Reduced motion trips the limiter sooner, so it also moves at half speed and draws the pictures dimmer.
  const CALM_MOTION = 0.5;
  const CALM_GAIN = 0.6;
  // How far past the outermost session a visitor can walk.
  const MARGIN = 2;

  // name, then per surface: [reflection strength, blur, brush stretch, tint rgb]
  const PAIRINGS = [
    ['Gloss floor, satin ceiling', [0.55, 0.0015, 1, [0.010, 0.012, 0.018]], [0.24, 0.012, 1, [0.016, 0.014, 0.012]]],
    ['Black mirror, both', [0.60, 0.0, 1, [0.004, 0.004, 0.005]], [0.45, 0.0, 1, [0.004, 0.004, 0.005]]],
    ['Brushed floor, gloss ceiling', [0.45, 0.006, 7, [0.022, 0.022, 0.024]], [0.34, 0.001, 1, [0.008, 0.009, 0.012]]],
    ['Satin floor, brushed ceiling', [0.34, 0.012, 1, [0.018, 0.014, 0.011]], [0.26, 0.006, 7, [0.020, 0.020, 0.022]]],
  ];

  /** Chronological golden-angle spiral around the entry point, at two heights. */
  function layout(count) {
    return Array.from({length: count}, (_, i) => {
      const angle = i * 2.399963229728653;
      const radius = 5 + 3.1 * Math.sqrt(i);
      return {
        x: Math.sin(angle) * radius,
        y: i % 2 ? 3.9 : 2.0,
        z: -Math.cos(angle) * radius,
        yaw: -angle,
      };
    });
  }

  /** The audio graph, on a realtime or an offline context. Sources are not started here. */
  function buildAudio(context, buffers, places) {
    const master = context.createGain();
    master.gain.value = 6 / Math.sqrt(Math.max(1, buffers.length));
    const limiter = context.createDynamicsCompressor();
    limiter.threshold.value = -8;
    limiter.ratio.value = 12;
    master.connect(limiter).connect(context.destination);
    const voices = buffers.map((buffer, i) => {
      const panner = new PannerNode(context, {
        panningModel: 'equalpower', distanceModel: 'inverse', refDistance: 2, rolloffFactor: 2,
        positionX: places[i].x, positionY: places[i].y, positionZ: places[i].z,
      });
      const source = context.createBufferSource();
      source.buffer = buffer;
      source.loop = true;
      source.connect(panner).connect(master);
      return {source, panner, started: false};
    });
    return {master, limiter, voices};
  }

  function setListener(context, x, z, yaw) {
    const l = context.listener;
    const fx = Math.sin(yaw);
    const fz = -Math.cos(yaw);
    if (l.positionX) {
      l.positionX.value = x; l.positionY.value = EYE; l.positionZ.value = z;
      l.forwardX.value = fx; l.forwardY.value = 0; l.forwardZ.value = fz;
      l.upX.value = 0; l.upY.value = 1; l.upZ.value = 0;
    } else {
      l.setPosition(x, EYE, z);
      l.setOrientation(fx, 0, fz, 0, 1, 0);
    }
  }

  /** Which pictures should decode: in the horizontal field of view (or very close), nearest first. */
  function visibleSet(places, x, z, yaw, halfFov) {
    const fx = Math.sin(yaw);
    const fz = -Math.cos(yaw);
    return places
      .map((p, i) => {
        const dx = p.x - x;
        const dz = p.z - z;
        const distance = Math.hypot(dx, dz);
        const facing = distance ? (dx * fx + dz * fz) / distance : 1;
        const margin = Math.atan2(HALF * 1.5, Math.max(distance, 0.1));
        const seen = distance < 4 || Math.acos(Math.max(-1, Math.min(1, facing))) < halfFov + margin;
        return {i, distance, seen};
      })
      .filter(entry => entry.seen && entry.distance < FAR)
      .sort((a, b) => a.distance - b.distance)
      .slice(0, MAX_DECODING)
      .map(entry => entry.i);
  }

  /** The cube sides turned towards the eye; all four from inside the cube. */
  function facing(place, x, z) {
    const turned = [0, 1, 2, 3].filter(side => {
      const a = place.yaw + side * Math.PI / 2;
      return Math.sin(a) * (x - place.x) + Math.cos(a) * (z - place.z) > HALF;
    });
    // No side turned towards the eye means it stands inside the cube, however the cube is turned.
    return turned.length ? turned : [0, 1, 2, 3];
  }

  const api = {PAIRINGS, layout, buildAudio, setListener, visibleSet, facing, MAX_DECODING, TURN_RATE, MARGIN};
  globalThis.SimvltaneaSpace = api;

  const stage = document.getElementById('space');
  if (!stage) return;
  const $ = id => document.getElementById(id);
  const gl = stage.getContext('webgl2', {antialias: true, alpha: false});
  if (!gl) {
    $('note').textContent = 'This browser cannot draw the space (WebGL2 is unavailable).';
    $('enter').disabled = true;
    return;
  }

  const data = globalThis.SPACE_DATA || demoData();
  const sessions = data.sessions;
  const places = layout(sessions.length);
  const state = {x: 0, z: 0, yaw: 0, pitch: 0, level: 1, reflections: true, pairing: 0, entered: false, draws: 0, frameMs: 0, decoding: []};
  api.state = state;
  api.places = places;
  const reach = Math.max(0, ...places.map(place => Math.hypot(place.x, place.z))) + MARGIN;
  $('count').textContent = `${sessions.length} sessions`;
  $('note').textContent = data.note || '';
  PAIRINGS.forEach((pair, i) => $('pairing').add(new Option(pair[0], String(i))));
  $('pairing').addEventListener('change', event => { state.pairing = Number(event.target.value); });

  // Viewer safety: the picture as shown is measured every frame and the next one is drawn no brighter than
  // the limiter allows. Without the limiter, or if the picture cannot be read, the pictures stay black.
  const safety = globalThis.SimvltaneaSafety;
  const calm = globalThis.matchMedia?.('(prefers-reduced-motion: reduce)');
  const limiter = safety ? new safety.FlashLimiter({calm: calm?.matches}) : null;
  calm?.addEventListener('change', event => limiter?.setCalm(event.matches));
  api.limiter = limiter;
  const sample = document.createElement('canvas');
  sample.width = safety?.SAMPLE_WIDTH || 1;
  sample.height = safety?.SAMPLE_HEIGHT || 1;
  const strength = () => PICTURE_GAIN * (limiter?.calm ? CALM_GAIN : 1);
  api.strength = strength;
  const sampling = sample.getContext('2d');
  let unchecked = !limiter || !sampling;
  let redHold = false;

  function cannotCheck() {
    unchecked = true;
    $('note').textContent = 'Pictures are off: this page could not check them for flashing.';
  }
  if (unchecked) cannotCheck();
  else $('note').textContent = `${data.note || ''} Pictures are drawn darker than full strength so that moving dims them less. The picture still dims itself to hold flashing down.`.trim();

  /** The limiter's 0..1 answer as a brightness for the next frame. */
  function allowed() {
    if (unchecked) return 0;
    const floor = redHold ? 0 : DIM;
    return floor + (1 - floor) * limiter.contrast;
  }

  // Call in the same task as draw(): the drawing buffer is not preserved.
  function watch(now) {
    // A canvas with no size shows nothing and cannot be read; measuring picks up when it has one again.
    if (unchecked || !stage.width || !stage.height) return;
    try {
      sampling.globalCompositeOperation = 'copy';
      sampling.imageSmoothingQuality = 'high';
      sampling.drawImage(stage, 0, 0, sample.width, sample.height);
      const {data: pixels} = sampling.getImageData(0, 0, sample.width, sample.height);
      limiter.observeCells(now, safety.cellColour(pixels, sample.width, sample.height));
      if (limiter.contrast === 0 && limiter.meter.redTransitions() >= Math.max(1, limiter.mode.clampAt - 1)) {
        redHold = true;
      } else if (limiter.contrast > 0 && now - limiter.meter.lastTransition() >= 1000) {
        redHold = false;
      }
    } catch (error) {
      cannotCheck();
    }
  }

  /** Without private data the page still works: coloured, pulsing tones stand in for sessions. */
  function demoData() {
    return {
      note: 'Demonstration tones. No session library is loaded.',
      sessions: Array.from({length: 12}, (_, i) => ({tone: 150 + i * 37, hue: (i * 47) % 360})),
    };
  }

  function bytes(base64) {
    const binary = atob(base64);
    const out = new Uint8Array(binary.length);
    for (let i = 0; i < binary.length; i += 1) out[i] = binary.charCodeAt(i);
    return out;
  }

  function toneBuffer(context, hertz) {
    const buffer = context.createBuffer(1, context.sampleRate * 2, context.sampleRate);
    const samples = buffer.getChannelData(0);
    for (let i = 0; i < samples.length; i += 1) {
      const t = i / context.sampleRate;
      samples[i] = 0.25 * Math.sin(2 * Math.PI * hertz * t) * Math.max(0, Math.sin(Math.PI * t));
    }
    return buffer;
  }

  function program(vertex, fragment) {
    const p = gl.createProgram();
    for (const [type, body] of [[gl.VERTEX_SHADER, vertex], [gl.FRAGMENT_SHADER, fragment]]) {
      const shader = gl.createShader(type);
      gl.shaderSource(shader, `#version 300 es\nprecision highp float;\n${body}`);
      gl.compileShader(shader);
      if (!gl.getShaderParameter(shader, gl.COMPILE_STATUS)) throw new Error(gl.getShaderInfoLog(shader));
      gl.attachShader(p, shader);
    }
    gl.linkProgram(p);
    if (!gl.getProgramParameter(p, gl.LINK_STATUS)) throw new Error(gl.getProgramInfoLog(p));
    const uniforms = {};
    for (let i = 0; i < gl.getProgramParameter(p, gl.ACTIVE_UNIFORMS); i += 1) {
      const name = gl.getActiveUniform(p, i).name;
      uniforms[name] = gl.getUniformLocation(p, name);
    }
    return {p, u: uniforms};
  }

  // One cube side per instance; "mirror" reflects the whole cube about the floor or ceiling plane.
  const projection = program(`
    uniform mat4 view; uniform vec3 centre; uniform float turn; uniform int side; uniform vec3 mirror;
    out vec2 uv; out vec2 face; out float height;
    void main() {
      vec2 corner = vec2(gl_VertexID & 1, (gl_VertexID >> 1) & 1);
      vec3 local = vec3((corner * 2.0 - 1.0) * ${HALF}, ${HALF});
      float a = turn + float(side) * 1.5707963;
      vec3 world = centre + vec3(cos(a) * local.x + sin(a) * local.z, local.y, -sin(a) * local.x + cos(a) * local.z);
      if (mirror.x > 0.5) world.y = 2.0 * mirror.y - world.y;
      height = world.y;
      face = vec2(corner.x, 1.0 - corner.y);
      uv = vec2(face.x, 0.125 + face.y * 0.75); // square face, 3:4 preview: crop, never stretch
      gl_Position = view * vec4(world, 1.0);
    }`, `
    uniform sampler2D picture; uniform float gain; uniform float level; uniform float blur; uniform float stretch;
    uniform vec3 mirror;
    in vec2 uv; in vec2 face; in float height; out vec4 colour;
    void main() {
      vec3 sum = vec3(0.0);
      if (blur > 0.0) {
        for (int i = -2; i <= 2; i++) for (int j = -2; j <= 2; j++)
          sum += texture(picture, uv + vec2(float(i), float(j) * stretch) * blur).rgb;
        sum /= 25.0;
      } else sum = texture(picture, uv).rgb;
      vec2 edge = smoothstep(vec2(0.0), vec2(0.12), face) * smoothstep(vec2(0.0), vec2(0.12), 1.0 - face);
      float fade = mirror.x > 0.5 ? exp(-abs(height - mirror.y) * 0.16) : 1.0;
      float cover = edge.x * edge.y * fade;
      colour = vec4(sum * gain * cover * level, cover); // premultiplied: a nearer face hides what is behind it
    }`);

  const surface = program(`
    uniform mat4 view; uniform float level; out vec3 world;
    void main() {
      vec2 corner = vec2(gl_VertexID & 1, (gl_VertexID >> 1) & 1);
      world = vec3((corner.x * 2.0 - 1.0) * 90.0, level, (corner.y * 2.0 - 1.0) * 90.0);
      gl_Position = view * vec4(world, 1.0);
    }`, `
    uniform vec3 tint; uniform float shade; uniform float stretch; uniform vec2 eye; in vec3 world; out vec4 colour;
    float noise(vec2 p) { return fract(sin(dot(floor(p), vec2(12.9898, 78.233))) * 43758.5453); }
    void main() {
      float grain = stretch > 1.0 ? 0.55 + 0.9 * noise(vec2(world.x * 18.0, world.z * 0.4)) : 1.0;
      colour = vec4(tint * grain * shade * exp(-distance(world.xz, eye) * 0.06), 1.0);
    }`);

  const textures = sessions.map((session, i) => {
    const texture = gl.createTexture();
    gl.bindTexture(gl.TEXTURE_2D, texture);
    for (const [key, value] of [[gl.TEXTURE_MIN_FILTER, gl.LINEAR], [gl.TEXTURE_MAG_FILTER, gl.LINEAR],
      [gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE], [gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE]]) {
      gl.texParameteri(gl.TEXTURE_2D, key, value);
    }
    const flat = document.createElement('canvas');
    flat.width = flat.height = 64;
    const paint = flat.getContext('2d');
    paint.fillStyle = `hsl(${session.hue ?? (i * 47) % 360} 45% ${session.media ? 8 : 40}%)`;
    paint.fillRect(0, 0, 64, 64);
    gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.RGBA, gl.UNSIGNED_BYTE, flat);
    return texture;
  });

  const videos = sessions.map(session => {
    if (!session.media) return null;
    const video = document.createElement('video');
    video.muted = true;
    video.loop = true;
    video.playsInline = true;
    video.preload = 'auto';
    video.src = URL.createObjectURL(new Blob([bytes(session.media)], {type: session.type || 'video/mp4'}));
    // In the document but unseen: a browser need not decode a detached or display:none video.
    video.setAttribute('aria-hidden', 'true');
    video.style.cssText = 'position:fixed;left:0;top:0;width:1px;height:1px;opacity:0;pointer-events:none';
    document.body.append(video);
    return video;
  });
  api.videos = videos;

  let audio = null;
  let sound = null;
  let began = 0;
  let lost = false;
  // Pictures wait this long from the click for the sound clock, then run without it; it must outlast a slow start.
  const START_WAIT_MS = 2000;
  // A sound clock that has not moved for STALL_MS is not followed; it leads again after STEADY_MS of movement.
  const STALL_MS = 200;
  const STEADY_MS = 250;
  const NO_SOUND = 'Sound has not started. Pictures are playing without it.';
  // A picture the browser refuses to play is said on the page and tried again after RETRY_MS, or at once on a gesture.
  const RETRY_MS = 1000;
  const refused = new Map(); // session index -> when to try again
  let entered = Infinity;
  const clock = {value: null, movedAt: 0, steadyAt: Infinity, leads: false, hasLed: false, elapsed: 0, free: null, note: ''};
  stage.addEventListener('webglcontextlost', () => {
    lost = true;
    $('enter').disabled = true;
    for (const video of videos) video?.pause();
    sayRefused([]);
    sound?.close();
    $('note').textContent = 'The browser stopped drawing the space. Reload the page to see it again.';
  });

  async function enter() {
    if (state.entered) return;
    state.entered = true;
    $('enter').disabled = true;
    $('enter').textContent = 'Loading sound';
    if (lost) return;
    entered = performance.now();
    const context = new AudioContext();
    sound = context;
    // Not awaited: a resume that never settles or is refused must not hold up loading. The pictures watch the clock.
    context.resume().catch(() => {});
    let silent = 0;
    const buffers = await Promise.all(sessions.map(async session => {
      if (!session.media) return toneBuffer(context, session.tone || 220);
      try {
        return await context.decodeAudioData(bytes(session.media).buffer);
      } catch (error) {
        silent += 1;
        return context.createBuffer(1, context.sampleRate, context.sampleRate);
      }
    }));
    if (lost) return; // drawing was lost while the sound loaded; its context is already closed
    audio = buildAudio(context, buffers, places);
    // Sound that arrives after the pictures set off without it joins them where they are.
    const at = context.currentTime + 0.05;
    const into = clock.free ? clock.free.from + (performance.now() - clock.free.at) / 1000 + 0.05 : 0;
    began = at - into;
    for (const voice of audio.voices) {
      voice.source.start(at, into % voice.source.buffer.duration);
      voice.started = true;
    }
    api.context = context;
    api.began = began;
    api.audio = audio;
    api.silent = silent;
    $('enter').hidden = true;
    if (silent && !lost) $('note').textContent = `${silent} sessions could not decode sound.`;
  }
  $('enter').addEventListener('click', enter);

  const held = new Set();
  const KEYS = {KeyW: 'forward', ArrowUp: 'forward', KeyS: 'back', ArrowDown: 'back', KeyA: 'left', KeyD: 'right',
    ArrowLeft: 'turnLeft', ArrowRight: 'turnRight', KeyQ: 'turnLeft', KeyE: 'turnRight'};
  addEventListener('keydown', event => {
    if (!KEYS[event.code] || event.target.tagName === 'SELECT') return;
    held.add(KEYS[event.code]);
    event.preventDefault();
  });
  addEventListener('keyup', event => held.delete(KEYS[event.code]));
  addEventListener('blur', () => held.clear());
  for (const button of document.querySelectorAll('[data-move]')) {
    const move = button.dataset.move;
    button.addEventListener('pointerdown', event => { button.setPointerCapture(event.pointerId); held.add(move); });
    for (const type of ['pointerup', 'pointercancel', 'lostpointercapture']) {
      button.addEventListener(type, () => held.delete(move));
    }
  }
  let drag = null;
  // Drag movement waiting for the next frame. What exceeds the turn rate is dropped, not saved up.
  const swipe = {yaw: 0, pitch: 0};
  stage.addEventListener('pointerdown', event => {
    drag = {id: event.pointerId, x: event.clientX, y: event.clientY};
    stage.setPointerCapture(event.pointerId);
  });
  stage.addEventListener('pointermove', event => {
    if (!drag || drag.id !== event.pointerId) return;
    swipe.yaw -= (event.clientX - drag.x) * 0.005;
    swipe.pitch += (event.clientY - drag.y) * 0.004;
    drag.x = event.clientX;
    drag.y = event.clientY;
  });
  for (const type of ['pointerup', 'pointercancel']) stage.addEventListener(type, () => { drag = null; });

  function step(seconds) {
    const turn = (held.has('turnRight') ? 1 : 0) - (held.has('turnLeft') ? 1 : 0);
    const pace = limiter?.calm ? CALM_MOTION : 1;
    const most = TURN_RATE * pace * seconds;
    const limited = value => Math.max(-most, Math.min(most, value));
    state.yaw += limited(turn * most + swipe.yaw);
    state.pitch = Math.max(-1.25, Math.min(1.25, state.pitch + limited(swipe.pitch)));
    swipe.yaw = swipe.pitch = 0;
    const ahead = (held.has('forward') ? 1 : 0) - (held.has('back') ? 1 : 0);
    const across = (held.has('right') ? 1 : 0) - (held.has('left') ? 1 : 0);
    const speed = 5 * pace * seconds;
    state.x += (Math.sin(state.yaw) * ahead + Math.cos(state.yaw) * across) * speed;
    state.z += (-Math.cos(state.yaw) * ahead + Math.sin(state.yaw) * across) * speed;
    const out = Math.hypot(state.x, state.z);
    if (out > reach) { state.x *= reach / out; state.z *= reach / out; }
  }

  function viewMatrix(aspect) {
    const f = 1 / Math.tan(0.62);
    const near = 0.1;
    const far = 220;
    const cy = Math.cos(state.yaw);
    const sy = Math.sin(state.yaw);
    const cp = Math.cos(state.pitch);
    const sp = Math.sin(state.pitch);
    const right = [cy, 0, sy];
    const up = [-sy * sp, cp, cy * sp];
    const back = [-sy * cp, -sp, cy * cp];
    const eye = [state.x, EYE, state.z];
    const dot = a => -(a[0] * eye[0] + a[1] * eye[1] + a[2] * eye[2]);
    const rows = [
      [...right, dot(right)].map(v => v * f / aspect),
      [...up, dot(up)].map(v => v * f),
      [...back, dot(back)].map((v, i) => v * -(far + near) / (far - near) - (i === 3 ? 2 * far * near / (far - near) : 0)),
      [...back, dot(back)].map(v => -v),
    ];
    return new Float32Array([0, 1, 2, 3].flatMap(column => rows.map(row => row[column])));
  }

  /** Restart the sources ``into`` seconds into their loops, unless they are already there. */
  function placeSound(into) {
    const context = api.context;
    if (Math.abs(context.currentTime - began - into) <= 0.1) return;
    const at = context.currentTime + 0.05;
    began = at - (into + 0.05);
    api.began = began;
    for (const voice of audio.voices) {
      const source = context.createBufferSource();
      source.buffer = voice.source.buffer;
      source.loop = true;
      source.connect(voice.panner);
      voice.source.stop();
      source.start(at, (into + 0.05) % source.buffer.duration);
      voice.source = source;
    }
  }

  /** Seconds the pictures should be into their loops, or -1 while they still wait for the sound. */
  function pictureTime() {
    const now = performance.now();
    let running = false;
    if (audio) {
      const value = api.context.currentTime;
      if (value !== clock.value) {
        if (clock.steadyAt === Infinity) clock.steadyAt = now;
        clock.value = value;
        clock.movedAt = now;
      } else if (now - clock.movedAt > STALL_MS) {
        clock.steadyAt = Infinity;
      }
      running = value >= began && now - clock.movedAt <= STALL_MS;
    }
    if (clock.leads && !running) { // the sound stopped: carry on from where it did
      clock.leads = false;
      clock.free = {at: clock.movedAt, from: clock.elapsed};
    } else if (!clock.leads && running && (!clock.free || now - clock.steadyAt >= STEADY_MS)) {
      // Sound that never led was placed before the pictures set off: it joins them, not they it.
      if (clock.free && !clock.hasLed) placeSound(clock.free.from + (now - clock.free.at) / 1000);
      clock.hasLed = true;
      clock.leads = true;
      clock.free = null;
      if ($('note').textContent === NO_SOUND) $('note').textContent = clock.note;
    } else if (!clock.leads && !clock.free && now - entered >= START_WAIT_MS) {
      clock.free = {at: now, from: 0};
      clock.note = $('note').textContent;
      $('note').textContent = NO_SOUND;
      $('enter').hidden = true;
    }
    if (clock.leads) {
      clock.elapsed = api.context.currentTime - began;
      return clock.elapsed;
    }
    return clock.free ? clock.free.from + (now - clock.free.at) / 1000 : -1;
  }

  function play(i) {
    videos[i].play().then(() => refused.delete(i), error => {
      // AbortError is our own pause (a picture turned out of view) cutting a start short, not a refusal.
      if (error.name === 'AbortError') refused.delete(i);
      else refused.set(i, performance.now() + RETRY_MS);
    });
  }

  /** Start a paused picture at its place in the loop. */
  function start(i, elapsed) {
    const video = videos[i];
    if (video.playbackRate !== 1) video.playbackRate = 1;
    if (video.duration) {
      const startAt = elapsed % video.duration;
      if (Math.abs(video.currentTime - startAt) > 0.05) video.currentTime = startAt;
    }
    play(i);
  }

  function sayRefused(wanted) {
    const count = wanted.filter(i => refused.has(i)).length;
    const words = !count ? '' : `${count === 1 ? 'A picture' : `${count} pictures`} could not play. Tap or press a key to try again.`;
    if ($('stuck').textContent !== words) $('stuck').textContent = words;
  }

  // Some browsers allow play() only inside a gesture, so the refused pictures are tried in the handler itself.
  function retryRefused(event) {
    if (lost || event.repeat) return; // a held key is one gesture, not thirty tries a second
    const elapsed = pictureTime();
    if (elapsed < 0) return;
    for (const i of state.decoding) if (refused.has(i) && videos[i].paused) start(i, elapsed);
  }
  addEventListener('pointerup', retryRefused);
  addEventListener('keydown', retryRefused);

  function syncPictures(wanted) {
    const on = new Set(wanted);
    const elapsed = pictureTime();
    videos.forEach((video, i) => {
      if (!video) return;
      // Pictures wait for the sound clock, so that both start on one clock, but never for good.
      if (elapsed < 0 || !on.has(i)) {
        if (video.playbackRate !== 1) video.playbackRate = 1;
        if (!video.paused) video.pause();
        return;
      }
      if (!video.paused) {
        if (!video.duration || video.seeking) {
          if (video.playbackRate !== 1) video.playbackRate = 1;
          return;
        }
        const target = elapsed % video.duration;
        const error = target - video.currentTime;
        // Correct only the shortest signed distance across the circular timeline.
        const phase = error - Math.round(error / video.duration) * video.duration;
        const seam = Math.min(0.20, video.duration * 0.15);
        const awayFromSeam = target > seam && target < video.duration - seam
          && video.currentTime > seam && video.currentTime < video.duration - seam;
        if (!awayFromSeam) return;
        if (Math.abs(phase) > 0.35) {
          if (video.playbackRate !== 1) video.playbackRate = 1;
          video.currentTime = target;
          return;
        }
        // Hysteresis rate nudge; the wrap seam is left to native looping.
        const rate = video.playbackRate;
        if (rate === 1) {
          if (phase > 0.055) video.playbackRate = 1.06;
          else if (phase < -0.055) video.playbackRate = 0.94;
        } else if (rate > 1 && phase <= 0.015) {
          video.playbackRate = 1;
        } else if (rate < 1 && phase >= -0.015) {
          video.playbackRate = 1;
        }
        return;
      }
      if (refused.has(i) && performance.now() < refused.get(i)) return;
      start(i, elapsed);
    });
    sayRefused(wanted);
  }

  function draw() {
    const scale = Math.min(devicePixelRatio || 1, 1.5);
    const width = Math.round(stage.clientWidth * scale);
    const height = Math.round(stage.clientHeight * scale);
    if (stage.width !== width || stage.height !== height) { stage.width = width; stage.height = height; }
    const aspect = width / Math.max(1, height);
    const view = viewMatrix(aspect);
    const wanted = visibleSet(places, state.x, state.z, state.yaw, Math.atan(Math.tan(0.62) * aspect));
    state.decoding = wanted;
    syncPictures(wanted);
    for (const i of wanted) {
      const video = videos[i];
      if (video && video.readyState >= 2 && !video.paused) {
        gl.bindTexture(gl.TEXTURE_2D, textures[i]);
        gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.RGBA, gl.UNSIGNED_BYTE, video);
      }
    }
    gl.viewport(0, 0, width, height);
    gl.clearColor(0, 0, 0, 1);
    gl.clear(gl.COLOR_BUFFER_BIT);
    gl.enable(gl.BLEND);
    gl.blendFunc(gl.ONE, gl.ONE); // the surface glow is additive
    state.draws = 0;
    const [, floor, ceiling] = PAIRINGS[state.pairing];
    gl.useProgram(surface.p);
    gl.uniformMatrix4fv(surface.u.view, false, view);
    gl.uniform2f(surface.u.eye, state.x, state.z);
    gl.uniform1f(surface.u.shade, state.level);
    for (const [level, look] of [[0, floor], [CEILING, ceiling]]) {
      gl.uniform1f(surface.u.level, level);
      gl.uniform1f(surface.u.stretch, look[2]);
      gl.uniform3fv(surface.u.tint, look[3]);
      gl.drawArrays(gl.TRIANGLE_STRIP, 0, 4);
      state.draws += 1;
    }
    gl.useProgram(projection.p);
    gl.uniformMatrix4fv(projection.u.view, false, view);
    gl.uniform1f(projection.u.level, state.level);
    gl.blendFunc(gl.ONE, gl.ONE_MINUS_SRC_ALPHA);
    const reflections = state.reflections ? [
      [[1, 0, 0], floor[0], floor[1], floor[2]],
      [[1, CEILING, 0], ceiling[0], ceiling[1], ceiling[2]],
    ] : [];
    const passes = [...reflections, [[0, 0, 0], 0.95, 0, 1]];
    const farFirst = places.map((place, i) => i).sort((a, b) =>
      Math.hypot(places[b].x - state.x, places[b].z - state.z) - Math.hypot(places[a].x - state.x, places[a].z - state.z));
    for (const [mirror, gain, blur, stretch] of passes) {
      gl.uniform3fv(projection.u.mirror, mirror);
      gl.uniform1f(projection.u.gain, gain * strength());
      gl.uniform1f(projection.u.blur, blur);
      gl.uniform1f(projection.u.stretch, stretch);
      for (const i of farFirst) {
        const place = places[i];
        gl.bindTexture(gl.TEXTURE_2D, textures[i]);
        gl.uniform3f(projection.u.centre, place.x, place.y, place.z);
        gl.uniform1f(projection.u.turn, place.yaw);
        for (const side of facing(place, state.x, state.z)) {
          gl.uniform1i(projection.u.side, side);
          gl.drawArrays(gl.TRIANGLE_STRIP, 0, 4);
          state.draws += 1;
        }
      }
    }
  }

  let last = performance.now();
  function frame(now) {
    if (lost) return;
    step(Math.max(0, Math.min(0.1, (now - last) / 1000)));
    last = now;
    if (audio) setListener(api.context, state.x, state.z, state.yaw);
    const started = performance.now();
    state.level = allowed();
    draw();
    watch(now);
    state.frameMs = state.frameMs * 0.95 + (performance.now() - started) * 0.05;
    requestAnimationFrame(frame);
  }

  /** Milliseconds per frame including GPU completion, for the cost note. */
  api.measure = (frames = 30) => {
    const pixel = new Uint8Array(4);
    const started = performance.now();
    for (let i = 0; i < frames; i += 1) {
      draw();
      gl.readPixels(0, 0, 1, 1, gl.RGBA, gl.UNSIGNED_BYTE, pixel);
    }
    return (performance.now() - started) / frames;
  };

  requestAnimationFrame(frame);
})();
