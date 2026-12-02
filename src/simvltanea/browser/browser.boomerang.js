/* SIMVLTANEA studio boomerang loops for your own clips, built in this browser.
 *
 * A classic script without dependencies. browser_studio.stage_studio places it in studio.js after
 * browser.export.js (whose WebCodecs encoders and WebM writer it reuses) and before the studio
 * controller, so the page gets globalThis.SimvltaneaBoomerang; Node tests require() it for the pure
 * helpers (the frame order, the sound, the caps and their one-line refusals).
 *
 * The published library's variants come from tools/media/build_boomerangs.py. A variant built here
 * follows the same rules, at the studio's 24 frames a second:
 *   - picture: the source's M whole frames forward, then frames M-2 down to 1. Neither turnaround frame
 *     is repeated: the last frame is shown once at the far end, and the first frame once when the
 *     variant wraps, so the loop never freezes. 2M-2 frames, (2M-2)/24 seconds (build_boomerangs.py
 *     with --fade-frames 0; the published variants also crossfade two frames at the far end).
 *   - sound: build_boomerangs.py's default `forward` audio mode. The source's sound plays forward for
 *     the forward pass, then forward again from one frame in for the M-2 frames of the return, with
 *     no reversed sound; silence pads a short track, a clip without sound gets a silent track, the
 *     whole is scaled by min(1, 0.85 / source peak) and has 64-sample linear fades at both ends.
 *   - file: each frame is read by seeking a muted video of the source (the browser's own decoder),
 *     converted to limited-range BT.601 I420 and encoded with WebCodecs (VP8, else VP9); the sound is encoded as 48 kHz stereo Opus; both are
 *     written into a WebM file by browser.export.js. Nothing reads the clock or a random source, so
 *     the same clip gives the same bytes in the same browser.
 * Nothing is uploaded: the source is a File on this device and the variant a Blob in this page.
 */
(function (root) {
  'use strict';
  const FPS = 24, SAMPLE_RATE = 48000, CHANNELS = 2;
  const SAMPLES_PER_FRAME = SAMPLE_RATE / FPS;  // 2000, a whole number at 24 fps
  const HEADROOM = 0.85, EDGE_FADE_SAMPLES = 64, SILENT_PEAK = 1e-8;
  const KEYFRAME_SECONDS = 2;
  // Caps: a clip longer than this, or a file larger than this, keeps playing forward.
  const MAX_SECONDS = 20, MAX_FRAMES = MAX_SECONDS * FPS, MIN_FRAMES = 3;
  const MAX_SOURCE_BYTES = 256 * 1024 * 1024;
  // The picture is encoded at the source size, scaled down to this longest side (and to even sides).
  const MAX_SIDE = 1920;
  // Built variants kept for the visit; past this, variants of clips not on screen are let go first.
  const CACHE_BYTES = 512 * 1024 * 1024;

  /* The source frame shown at each frame of the variant: 0..M-1 forward, then M-2..1. */
  function boomerangFrames(frames) {
    if (!Number.isSafeInteger(frames) || frames < MIN_FRAMES) throw new RangeError('a boomerang needs at least three frames');
    const order = [];
    for (let k = 0; k < frames; k++) order.push(k);
    for (let k = frames - 2; k >= 1; k--) order.push(k);
    return order;
  }

  /* Frame count and duration of the variant of an M-frame clip. */
  function boomerangLength(frames) {
    const count = 2 * frames - 2;
    return {frames: count, seconds: count / FPS, samples: count * SAMPLES_PER_FRAME};
  }

  /* The picture size the variant is encoded at: the source's, scaled to MAX_SIDE, with even sides. */
  function encodeSize(width, height) {
    const scale = Math.min(1, MAX_SIDE / Math.max(width, height));
    const even = value => Math.max(2, 2 * Math.round(value * scale / 2));
    return {width: even(width), height: even(height)};
  }

  /* One plain line when a clip is over a cap, else null. */
  function boomerangRefusal({name, frames, bytes}) {
    if (!Number.isSafeInteger(frames) || frames < MIN_FRAMES)
      return `${name} is too short for a boomerang loop, so it keeps playing forward.`;
    if (frames > MAX_FRAMES)
      return `${name} lasts ${Math.floor(frames / FPS)} s; boomerang loops are built for clips up to ${MAX_SECONDS} s, so it keeps playing forward.`;
    if (bytes > MAX_SOURCE_BYTES)
      return `${name} is ${Math.ceil(bytes / (1024 * 1024))} MiB; boomerang loops are built from files up to ${MAX_SOURCE_BYTES / (1024 * 1024)} MiB, so it keeps playing forward.`;
    return null;
  }

  /* The variant's sound from the source's stereo sound (two Float32Arrays at 48 kHz, any length; a
   * missing tail is silence), for an M-frame clip: forward 0..M frames, then forward again from frame 1
   * to frame M-1, scaled by min(1, 0.85 / peak) and faded in and out over 64 samples. Returns
   * {channels: [left, right], peak (of the source span), gain, hasAudio}. */
  function boomerangSound(source, frames) {
    const spf = SAMPLES_PER_FRAME, span = frames * spf, total = boomerangLength(frames).samples;
    let peak = 0;
    for (const channel of source) {
      const end = Math.min(span, channel.length);
      for (let i = 0; i < end; i++) { const v = Math.abs(channel[i]); if (v > peak) peak = v; }
    }
    const gain = peak > SILENT_PEAK ? Math.min(1, HEADROOM / peak) : 1;
    const channels = source.map(channel => {
      const out = new Float32Array(total), at = i => (i < channel.length ? channel[i] : 0);
      for (let i = 0; i < span; i++) out[i] = at(i) * gain;
      for (let i = 0, from = spf; i < total - span; i++, from++) out[span + i] = at(from) * gain;
      for (let i = 0; i < EDGE_FADE_SAMPLES && i < total; i++) {
        out[i] *= i / EDGE_FADE_SAMPLES;
        out[total - 1 - i] *= i / EDGE_FADE_SAMPLES;
      }
      return out;
    });
    let after = 0;
    for (const channel of channels) for (const v of channel) if (Math.abs(v) > after) after = Math.abs(v);
    return {channels, peak, gain, hasAudio: after > SILENT_PEAK};
  }

  /* RGBA pixels (a canvas's ImageData) as limited-range BT.601 I420, the range and matrix a browser
   * assumes when it plays VP8 back. Handing the canvas itself to the encoder lets the browser pick
   * the conversion, and some encode full range, which then plays with crushed blacks and clipped
   * whites; converting here keeps the variant at the forward clip's levels. Width and height are even.
   * Integer arithmetic only, so the same pixels give the same bytes everywhere. */
  function rgbaToI420(rgba, width, height) {
    const lumaSize = width * height, chromaWidth = width / 2, chromaSize = lumaSize / 4;
    const out = new Uint8Array(lumaSize + 2 * chromaSize);
    // Coefficients scaled by 2^16: Y = 16 + 0.256788 R + 0.504129 G + 0.097906 B, and so on.
    for (let i = 0, p = 0; i < lumaSize; i++, p += 4) {
      out[i] = (16 * 65536 + 16829 * rgba[p] + 33039 * rgba[p + 1] + 6416 * rgba[p + 2] + 32768) >> 16;
    }
    for (let y = 0; y < height; y += 2) {
      for (let x = 0; x < width; x += 2) {
        const a = (y * width + x) * 4, b = a + 4, c = a + width * 4, d = c + 4;
        const r = rgba[a] + rgba[b] + rgba[c] + rgba[d];
        const g = rgba[a + 1] + rgba[b + 1] + rgba[c + 1] + rgba[d + 1];
        const bl = rgba[a + 2] + rgba[b + 2] + rgba[c + 2] + rgba[d + 2];
        // The 2 x 2 sums are four times the mean, so these coefficients are scaled by 2^18.
        const at = (y / 2) * chromaWidth + x / 2;
        out[lumaSize + at] = Math.min(255, Math.max(0, (128 * 262144 - 9719 * r - 19081 * g + 28800 * bl + 131072) >> 18));
        out[lumaSize + chromaSize + at] = Math.min(255, Math.max(0, (128 * 262144 + 28800 * r - 24116 * g - 4684 * bl + 131072) >> 18));
      }
    }
    return out;
  }

  // ---- Browser: the build --------------------------------------------------------------------

  const MISSING = ['VideoEncoder', 'VideoFrame', 'AudioEncoder', 'AudioData', 'OfflineAudioContext'];
  /* Whether this browser has the pieces at all (the codecs are checked when a build starts). */
  const supported = (scope = root) => MISSING.every(name => typeof scope[name] === 'function');

  class BoomerangError extends Error {}
  // Always WebM: VP8 (else VP9) and Opus, which every browser with WebCodecs plays back.
  const VIDEO_CODECS = [{config: 'vp8', matroska: 'V_VP8'}, {config: 'vp09.00.10.08', matroska: 'V_VP9'}];
  const OPUS = {codec: 'opus', sampleRate: SAMPLE_RATE, numberOfChannels: CHANNELS, bitrate: 128000};
  async function accepts(encoder, config) {
    try { return Boolean((await encoder.isConfigSupported(config)).supported); }
    catch (_) { return false; }  // an unknown codec string is a "no"
  }
  /* {ok: true, codec} when this browser encodes VP8 or VP9 at width x height and Opus, else {ok: false, message}. */
  async function encoderSupport(Export, width, height) {
    let codec = null;
    for (const candidate of VIDEO_CODECS) {
      if (await accepts(VideoEncoder, Export.videoConfig(candidate.config, width, height))) { codec = candidate; break; }
    }
    if (!codec) return {ok: false, message: `This browser cannot encode VP8 or VP9 video at ${width} × ${height}, so your clips keep playing forward.`};
    if (!(await accepts(AudioEncoder, OPUS))) return {ok: false, message: 'This browser cannot encode Opus sound, so your clips keep playing forward.'};
    return {ok: true, codec};
  }
  const LIMITED_BT601 = {primaries: 'smpte170m', transfer: 'smpte170m', matrix: 'smpte170m', fullRange: false};
  const aborted = signal => {
    if (signal && signal.aborted) throw new DOMException('Boomerang cancelled', 'AbortError');
  };

  /* The source's sound as two channels at 48 kHz, frames * 2000 samples long (silence when it has
   * none or this browser cannot decode it). Mono plays on both sides; more channels are mixed down by
   * the Web Audio rules. */
  async function sourceSound(blob, frames, signal) {
    const length = frames * SAMPLES_PER_FRAME;
    const context = new OfflineAudioContext({numberOfChannels: CHANNELS, length, sampleRate: SAMPLE_RATE});
    let decoded = null;
    try { decoded = await context.decodeAudioData(await blob.arrayBuffer()); } catch (_) { decoded = null; }
    aborted(signal);
    if (decoded) {
      const node = context.createBufferSource();
      node.buffer = decoded; node.connect(context.destination); node.start(0);
    }
    const rendered = await context.startRendering();
    return [rendered.getChannelData(0), rendered.getChannelData(1)];
  }

  /* Build the boomerang variant of `blob`, a clip of `frames` whole frames at 24 fps and
   * width x height pixels. onProgress receives {done, total} in output frames. Resolves
   * {blob, frames, seconds, width, height, hasAudio}; rejects BoomerangError, or an AbortError. */
  async function buildBoomerang({blob, frames, width, height, onProgress = () => {}, signal = null}) {
    const Export = root.SimvltaneaExport;
    if (!supported() || !Export) throw new BoomerangError('This browser cannot build boomerang loops (it has no WebCodecs).');
    const order = boomerangFrames(frames), length = boomerangLength(frames);
    const size = encodeSize(width, height);
    const support = await encoderSupport(Export, size.width, size.height);
    if (!support.ok) throw new BoomerangError(support.message);
    aborted(signal);
    onProgress({done: 0, total: order.length});
    const sound = boomerangSound(await sourceSound(blob, frames, signal), frames);
    aborted(signal);
    const encodedSound = await Export.encodeSound({length: length.samples, getChannelData: c => sound.channels[c]}, signal, 'opus');
    const head = encodedSound.description && encodedSound.description.length >= 19 ? encodedSound.description : Export.opusHead();
    const preSkip = head[10] | (head[11] << 8);
    const reader = Export.videoSource(blob);
    const video = [];
    let failure = null;
    const encoder = new VideoEncoder({
      output: chunk => {
        const data = new Uint8Array(chunk.byteLength); chunk.copyTo(data);
        video.push({timestamp: chunk.timestamp, duration: chunk.duration, key: chunk.type === 'key', data});
      },
      error: error => { failure = error; },
    });
    try {
      await reader.prepare();
      encoder.configure(Export.videoConfig(support.codec.config, size.width, size.height));
      const canvas = document.createElement('canvas');
      canvas.width = size.width; canvas.height = size.height;
      const g = canvas.getContext('2d', {alpha: false, willReadFrequently: true});
      g.imageSmoothingEnabled = true; g.imageSmoothingQuality = 'high';
      for (let frame = 0; frame < order.length; frame++) {
        aborted(signal);
        if (failure) throw failure;
        // The middle of source frame k, so a seek lands on that frame whatever the source's own rate.
        const picture = await reader.at((order[frame] + 0.5) / FPS);
        g.drawImage(picture, 0, 0, size.width, size.height);
        const pixels = rgbaToI420(g.getImageData(0, 0, size.width, size.height).data, size.width, size.height);
        const encoded = new VideoFrame(pixels, {format: 'I420', codedWidth: size.width, codedHeight: size.height,
          timestamp: Math.round(frame * 1e6 / FPS), duration: Math.round(1e6 / FPS), colorSpace: LIMITED_BT601});
        encoder.encode(encoded, {keyFrame: frame % (KEYFRAME_SECONDS * FPS) === 0});
        encoded.close();
        while (encoder.encodeQueueSize > 4) await new Promise(resolve => setTimeout(resolve, 0));
        onProgress({done: frame + 1, total: order.length});
      }
      await encoder.flush();
      if (failure) throw failure;
    } catch (error) {
      if (error && error.name === 'AbortError') throw error;
      throw error instanceof BoomerangError ? error :
        new BoomerangError(`The boomerang loop could not be built (${error && error.message || error}).`);
    } finally {
      if (encoder.state !== 'closed') encoder.close();
      reader.dispose();
    }
    const bytes = Export.writeWebM({width: size.width, height: size.height, videoCodec: support.codec.matroska, video,
      audio: encodedSound.chunks, audioCodecPrivate: head, audioCodecDelayUs: Math.round(preSkip * 1e6 / SAMPLE_RATE),
      durationUs: length.frames * 1e6 / FPS});
    return {blob: new Blob([bytes], {type: 'video/webm'}), frames: length.frames, seconds: length.seconds,
      width: size.width, height: size.height, hasAudio: sound.hasAudio};
  }

  const api = {FPS, SAMPLE_RATE, SAMPLES_PER_FRAME, HEADROOM, EDGE_FADE_SAMPLES, MAX_SECONDS, MAX_FRAMES, MIN_FRAMES,
    MAX_SOURCE_BYTES, MAX_SIDE, CACHE_BYTES, BoomerangError,
    boomerangFrames, boomerangLength, encodeSize, boomerangRefusal, boomerangSound, rgbaToI420, supported, buildBoomerang};
  root.SimvltaneaBoomerang = api;
  if (typeof module === 'object' && module.exports) module.exports = api;
})(typeof globalThis === 'object' ? globalThis : this);
