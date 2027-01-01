"""The space mode: every session starts at once, sound follows position, and culling a picture keeps its sound."""
from __future__ import annotations

import base64
import json
import tempfile
import unittest
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread

from simvltanea import subprocess_retry as retry
from simvltanea.browser.browser_studio import stage_studio
from simvltanea.browser.silent_browser import silent_launch
from simvltanea.browser.test_browser_runtime import browser_executable

try:
    from playwright.sync_api import sync_playwright
except ImportError:  # the verification extra is not installed
    sync_playwright = None

# Offline render of two tones, one on the first place and one on the second, heard from a listener at (x, z).
RENDER = """async ([x, z]) => {
  const api = SimvltaneaSpace;
  const context = new OfflineAudioContext(2, 24000, 48000);
  const places = [{x: 0, y: 1.7, z: -3}, {x: 0, y: 1.7, z: -30}];
  const buffers = [330, 1200].map(hertz => {
    const buffer = context.createBuffer(1, 48000, 48000);
    const data = buffer.getChannelData(0);
    for (let i = 0; i < data.length; i += 1) data[i] = 0.2 * Math.sin(2 * Math.PI * hertz * i / 48000);
    return buffer;
  });
  const graph = api.buildAudio(context, buffers, places);
  api.setListener(context, x, z, 0);
  graph.voices.forEach(voice => voice.source.start());
  const out = (await context.startRendering()).getChannelData(0).slice(4800);
  return [330, 1200].map(hertz => {
    let real = 0, imaginary = 0;
    out.forEach((v, i) => {
      real += v * Math.cos(2 * Math.PI * hertz * i / 48000);
      imaginary += v * Math.sin(2 * Math.PI * hertz * i / 48000);
    });
    return 2 * Math.hypot(real, imaginary) / out.length;
  });
}"""


# The loudest sample one session's own source sends on, over a second and a half: a demonstration tone is silent
# for one second in every two, so a shorter look can land wholly in the gap.
PEAK = """async i => {
  const tap = SimvltaneaSpace.context.createAnalyser();
  tap.fftSize = 2048;
  SimvltaneaSpace.audio.voices[i].panner.connect(tap);
  const data = new Float32Array(tap.fftSize);
  let peak = 0;
  for (let n = 0; n < 30; n += 1) {
    await new Promise(done => setTimeout(done, 50));
    tap.getFloatTimeDomainData(data);
    peak = data.reduce((most, v) => Math.max(most, Math.abs(v)), peak);
  }
  SimvltaneaSpace.audio.voices[i].panner.disconnect(tap);
  return peak;
}"""

# Floor and ceiling swung between black and one colour every 90 ms, far faster than three flashes a second.
# ``limit`` False leaves the limiter measuring nothing, as a control. A separate meter reads what was shown.
STROBE = """async ([limit, colour]) => {
  const api = SimvltaneaSpace;
  const meter = new SimvltaneaSafety.FlashMeter();
  const limiter = api.limiter;
  const observe = limiter.observeCells;
  let worst = 0, brightest = 0, lowest = 1, blacked = false, earlyReturn = false;
  limiter.observeCells = (t, cells) => {
    const lastBefore = limiter.meter.lastTransition();
    if (api.state.level === 0) blacked = true;
    else if (blacked) {
      if (limiter.contrast === 0 || t - lastBefore < 1000) earlyReturn = true;
      blacked = false;
    }
    meter.push(t, cells);
    worst = Math.max(worst, meter.worstTransitions());
    brightest = Math.max(brightest, ...cells.luminance);
    lowest = Math.min(lowest, api.state.level);
    return limit ? observe.call(limiter, t, cells) : 1;
  };
  const surfaces = api.PAIRINGS[api.state.pairing].slice(1);
  const tints = surfaces.map(look => look[3]);
  const started = performance.now();
  let frames = 0, seenEdge = false, stimulusTransitions = 0, firstSecondTransitions = 0;
  const edgeTimes = [];
  // Drop missed edges after a stall, then resume at the intended frequency.
  let nextEdge = started, lit = false;
  while (performance.now() - started < 2500) {
    frames += 1;
    const now = performance.now();
    if (now >= nextEdge) {
      lit = !lit;
      nextEdge = now + 90;
      surfaces.forEach(look => { look[3] = lit ? colour : [0, 0, 0]; });
      if (seenEdge) {
        if (now - started < 1000) firstSecondTransitions += 1;
        edgeTimes.push(now);
        while (edgeTimes.length && now - edgeTimes[0] >= 1000) edgeTimes.shift();
        stimulusTransitions = Math.max(stimulusTransitions, edgeTimes.length);
      } else {
        seenEdge = true;
      }
    }
    await new Promise(requestAnimationFrame);
  }
  surfaces.forEach((look, i) => { look[3] = tints[i]; });
  delete limiter.observeCells;
  return {
    worst, brightest, lowest, earlyReturn, frames,
    stimulusTransitions, firstSecondTransitions,
    elapsed: performance.now() - started,
  };
}"""


# Hold every sound decode until the test releases it.
# Where the looping sound is now, in seconds from the top of the first session's clip.
SOUND_PLACE = ('(Math.max(0, SimvltaneaSpace.context.currentTime - SimvltaneaSpace.began) '
               '% SimvltaneaSpace.videos[0].duration)')

SLOW_SOUND = """(() => {
  const decode = BaseAudioContext.prototype.decodeAudioData;
  const gate = new Promise(done => { globalThis.releaseSound = done; });
  globalThis.waiting = 0;
  BaseAudioContext.prototype.decodeAudioData = async function (bytes) {
    globalThis.waiting += 1;
    await gate;
    return decode.call(this, bytes);
  };
})()"""

FRAMES = """async count => {
  for (let i = 0; i < count; i += 1) await new Promise(requestAnimationFrame);
}"""

# Hold the turn key for some frames: how far the view turned, and how far the standard rate allows in that time.
TURN = """async count => {
  const api = SimvltaneaSpace;
  const next = () => new Promise(requestAnimationFrame);
  let last = await next();
  const yaw = api.state.yaw;
  let seconds = 0;
  dispatchEvent(new KeyboardEvent('keydown', {code: 'ArrowRight'}));
  for (let i = 0; i < count; i += 1) {
    const now = await next();
    seconds += Math.min(0.1, (now - last) / 1000);
    last = now;
  }
  dispatchEvent(new KeyboardEvent('keyup', {code: 'ArrowRight'}));
  return {yaw: api.state.yaw - yaw, full: api.TURN_RATE * seconds};
}"""


LOSE_DRAWING = """document.getElementById('space').getContext('webgl2')
  .getExtension('WEBGL_lose_context').loseContext()"""

# Hold the forward key for some frames: distance walked per second of the page's own step time.
WALK = """async count => {
  const api = SimvltaneaSpace;
  const next = () => new Promise(requestAnimationFrame);
  let last = await next();
  const from = [api.state.x, api.state.z];
  let seconds = 0;
  dispatchEvent(new KeyboardEvent('keydown', {code: 'KeyW'}));
  for (let i = 0; i < count; i += 1) {
    const now = await next();
    seconds += Math.min(0.1, (now - last) / 1000);
    last = now;
  }
  dispatchEvent(new KeyboardEvent('keyup', {code: 'KeyW'}));
  return Math.hypot(api.state.x - from[0], api.state.z - from[1]) / seconds;
}"""


# Every place the script writes a picture's currentTime (native loop wraps do not come through here).
WRITES = """(() => {
  const d = Object.getOwnPropertyDescriptor(HTMLMediaElement.prototype, 'currentTime');
  globalThis.writes = [];
  Object.defineProperty(HTMLMediaElement.prototype, 'currentTime', {
    configurable: true, get: d.get,
    set(v) { writes.push([d.get.call(this), v, this.duration]); d.set.call(this, v); },
  });
})()"""

# The sound clock: 'zero' holds it at 0, 'frozen' stops it where it is, 'live' lets it run on from there, and
# 'slow' holds it at 0 for 900 ms from its first read and then lets it run from 0: a long frame across that
# moment must not count as sound already heard. The first time it reaches the scheduled start (began) it is
# held exactly there for the rest of that task, however far the real clock stepped past it.
CLOCK = """(() => {
  const d = Object.getOwnPropertyDescriptor(BaseAudioContext.prototype, 'currentTime');
  let offset = 0, shown = 0, until = null, pin = 'MODE' === 'slow' ? 'armed' : null;
  globalThis.clockMode = 'MODE';
  globalThis.advanceClock = delta => { offset -= delta; shown += delta; globalThis.clockMode = 'live'; };
  Object.defineProperty(BaseAudioContext.prototype, 'currentTime', {
    configurable: true,
    get() {
      const raw = d.get.call(this);
      if (clockMode === 'slow') {
        until ??= performance.now() + 900;
        if (performance.now() >= until) { globalThis.clockMode = 'live'; offset = raw - shown; }
      }
      if (clockMode === 'live') shown = raw - offset;
      else offset = raw - shown;
      const began = globalThis.SimvltaneaSpace?.began;
      if (pin && began && shown >= began) {
        // Held for this task only, so that every read in the page's cycle agrees and no real time passes:
        // a hold across long frames would look like a stopped sound clock.
        if (pin === 'armed') { pin = 'held'; queueMicrotask(() => { pin = null; }); }
        shown = began;
        offset = raw - began;
      }
      return shown;
    },
  });
})()"""

NEVER_RESUMES = 'AudioContext.prototype.resume = () => new Promise(() => {});'
REFUSES_RESUME = "AudioContext.prototype.resume = () => Promise.reject(new DOMException('no', 'NotAllowedError'));"

# Every play() is counted, and refused with ``refusal`` while that is set.
REFUSES_PLAY = """(() => {
  const play = HTMLMediaElement.prototype.play;
  globalThis.refusal = 'MODE';
  globalThis.plays = 0;
  HTMLMediaElement.prototype.play = function () {
    plays += 1;
    return refusal ? Promise.reject(new DOMException('refused by the test', refusal)) : play.call(this);
  };
})()"""
STUCK = 'document.getElementById("stuck")?.textContent || ""'

# How far the first picture is from the sound's place in its loop, either way round.
APART = """() => {
  const api = SimvltaneaSpace, v = api.videos[0];
  const delta = v.currentTime - (api.context.currentTime - api.began) % v.duration;
  return Math.abs(delta - Math.round(delta / v.duration) * v.duration);
}"""


class QuietHandler(SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


@unittest.skipIf(sync_playwright is None, 'playwright is not installed')
class SpaceModeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        directory = tempfile.TemporaryDirectory()
        cls.addClassCleanup(directory.cleanup)
        stage_studio(Path(directory.name))
        server = ThreadingHTTPServer(('127.0.0.1', 0), partial(QuietHandler, directory=directory.name))
        cls.addClassCleanup(server.server_close)
        Thread(target=server.serve_forever, daemon=True).start()
        cls.addClassCleanup(server.shutdown)
        playwright = sync_playwright().start()
        cls.addClassCleanup(playwright.stop)
        browser = silent_launch(playwright.chromium, executable_path=browser_executable(), headless=True,
                                args=['--use-angle=swiftshader', '--enable-unsafe-swiftshader'])
        cls.addClassCleanup(browser.close)
        cls.browser = browser
        cls.url = f'http://127.0.0.1:{server.server_port}/space.html'
        # The page's policy refuses the string predicates ``wait_for_function`` evaluates; one test runs under it.
        cls.page = browser.new_page(bypass_csp=True)
        cls.page.goto(f'http://127.0.0.1:{server.server_port}/space.html')
        cls.page.wait_for_function('globalThis.SimvltaneaSpace && SimvltaneaSpace.state.draws > 0')

    def open(self, *, data=None, init=None, **options):
        """A separate page, with its own session data or start-up script."""
        context = self.browser.new_context(bypass_csp=True, **options)
        self.addCleanup(context.close)
        page = context.new_page()
        if data:
            page.route('**/space-data.js', lambda route: route.fulfill(
                body=f'globalThis.SPACE_DATA={json.dumps(data)};', content_type='application/javascript'))
        if init:
            page.add_init_script(init)
        page.goto(self.url)
        page.wait_for_function('globalThis.SimvltaneaSpace && SimvltaneaSpace.state.draws > 0')
        return page

    def test_session_videos_are_in_the_document_and_start_with_the_sound(self):
        with tempfile.TemporaryDirectory() as folder:
            clip = Path(folder, 'clip.webm')
            retry.run(['ffmpeg', '-v', 'error', '-y', '-f', 'lavfi', '-i', 'testsrc=size=120x160:rate=24:duration=3',
                       '-f', 'lavfi', '-i', 'sine=duration=3', '-c:v', 'libvpx', '-c:a', 'libopus', str(clip)],
                      check=True, timeout=120)
            session = {'media': base64.b64encode(clip.read_bytes()).decode('ascii'), 'type': 'video/webm'}
        page = self.open(data={'note': 'synthetic', 'sessions': [session, session]}, init=SLOW_SOUND)
        self.assertEqual(page.evaluate('document.querySelectorAll("video").length'), 2)
        page.click('#enter')
        page.wait_for_function('globalThis.waiting === 2')
        page.evaluate(FRAMES, 10)
        self.assertEqual(page.evaluate('SimvltaneaSpace.videos.map(v => v.paused)'), [True, True])
        page.evaluate('releaseSound()')
        # Only the first session is in front of the visitor; the other picture stays culled.
        page.wait_for_function('!SimvltaneaSpace.videos[0].paused && SimvltaneaSpace.videos[0].currentTime > 0.3')
        self.assertEqual(page.evaluate('SimvltaneaSpace.silent'), 0)
        # A picture that restarts takes its place from the sound clock, not from where it stopped.
        page.wait_for_function(f'(t => t > 1 && t < 2)({SOUND_PLACE})')
        page.evaluate('(v => { v.pause(); v.currentTime = 0; })(SimvltaneaSpace.videos[0])')
        page.wait_for_function('!SimvltaneaSpace.videos[0].paused && !SimvltaneaSpace.videos[0].seeking')
        lag = page.evaluate(f'{SOUND_PLACE} - SimvltaneaSpace.videos[0].currentTime')
        duration = page.evaluate('SimvltaneaSpace.videos[0].duration')
        self.assertLess(min(lag % duration, -lag % duration), 0.5)

    def enter_with_a_clip(self, *scripts):
        """Press Enter on a page with one synthetic clip in view, with the given start-up scripts."""
        with tempfile.TemporaryDirectory() as folder:
            clip = Path(folder, 'clip.webm')
            retry.run(['ffmpeg', '-v', 'error', '-y', '-f', 'lavfi', '-i', 'testsrc=size=120x160:rate=24:duration=3',
                       '-f', 'lavfi', '-i', 'sine=duration=3', '-c:v', 'libvpx', '-c:a', 'libopus', str(clip)],
                      check=True, timeout=120)
            session = {'media': base64.b64encode(clip.read_bytes()).decode('ascii'), 'type': 'video/webm'}
        page = self.open(data={'note': 'synthetic', 'sessions': [session, session]},
                         init=';'.join((WRITES, *scripts)))
        page.errors = []
        page.on('pageerror', lambda error: page.errors.append(str(error)))
        page.click('#enter')
        return page

    def assert_picture_plays(self, page):
        before = page.evaluate('SimvltaneaSpace.videos[0].currentTime')
        page.wait_for_timeout(300)
        self.assertFalse(page.evaluate('SimvltaneaSpace.videos[0].paused'))
        self.assertNotEqual(page.evaluate('SimvltaneaSpace.videos[0].currentTime'), before)

    def test_sound_that_never_starts_leaves_the_pictures_playing(self):
        for name, scripts in (('resume never settles', (NEVER_RESUMES,)), ('resume refused', (REFUSES_RESUME,)),
                              ('clock stays at zero', ())):
            with self.subTest(name):
                page = self.enter_with_a_clip(*scripts, CLOCK.replace('MODE', 'zero'))
                page.wait_for_timeout(1200)
                self.assertTrue(page.evaluate('SimvltaneaSpace.videos[0].paused'))  # still waiting for the sound
                page.wait_for_function('!SimvltaneaSpace.videos[0].paused', timeout=5000)
                self.assert_picture_plays(page)
                self.assertIn('without it', page.locator('#note').text_content())
                self.assertFalse(page.locator('#enter').is_visible())
                self.assertEqual(page.errors, [])

    def test_a_refused_picture_is_said_in_words_and_tried_again(self):
        page = self.enter_with_a_clip(REFUSES_PLAY.replace('MODE', 'NotAllowedError'))
        page.wait_for_timeout(1500)
        self.assertIn('could not play', page.evaluate(STUCK))
        before = page.evaluate('plays')
        page.wait_for_timeout(2000)
        self.assertLessEqual(page.evaluate('plays') - before, 3)  # paced, not once per frame
        # A key press is a gesture: the refused picture is tried inside it, without waiting.
        tried = page.evaluate("""() => { refusal = ''; const n = plays;
            dispatchEvent(new KeyboardEvent('keydown', {code: 'Enter', repeat: true}));
            if (plays !== n) return -1;
            dispatchEvent(new KeyboardEvent('keydown', {code: 'Enter'})); return plays - n; }""")
        self.assertEqual(tried, 1)
        self.assertLess(page.evaluate(APART), 0.4)  # started at its place, not where it was refused
        page.wait_for_function(f'!({STUCK})')
        self.assert_picture_plays(page)
        self.assertEqual(page.errors, [])

    def test_the_refusal_stays_below_the_header_on_a_phone(self):
        page = self.enter_with_a_clip(REFUSES_PLAY.replace('MODE', 'NotAllowedError'))
        page.set_viewport_size({'width': 320, 'height': 640})
        # Wider fonts wrap the header onto more rows; force that here rather than depend on the machine's fonts.
        page.evaluate("document.querySelector('header').style.fontSize = '28px'")
        page.wait_for_function(f'({STUCK}).includes("could not play")')
        self.assertTrue(page.evaluate("""document.getElementById('stuck').getBoundingClientRect().top
            >= document.querySelector('header').getBoundingClientRect().bottom"""))

    def test_a_refused_picture_recovers_without_a_gesture(self):
        page = self.enter_with_a_clip(REFUSES_PLAY.replace('MODE', 'NotAllowedError'))
        page.wait_for_function(f'({STUCK}).includes("could not play")')
        page.evaluate("refusal = ''")
        page.wait_for_function(f'!({STUCK}) && !SimvltaneaSpace.videos[0].paused', timeout=5000)

    def test_an_interrupted_play_is_not_reported(self):
        page = self.enter_with_a_clip(REFUSES_PLAY.replace('MODE', 'AbortError'))
        page.wait_for_timeout(2000)
        self.assertGreater(page.evaluate('plays'), 0)
        self.assertEqual(page.evaluate(STUCK), '')

    def test_a_sound_clock_that_starts_late_joins_the_pictures_where_they_are(self):
        page = self.enter_with_a_clip(CLOCK.replace('MODE', 'zero'))
        page.wait_for_timeout(3500)
        self.assert_picture_plays(page)
        page.evaluate("writes.length = 0; globalThis.clockMode = 'live'")
        page.wait_for_timeout(2000)
        self.assertEqual(page.evaluate('writes'), [])  # the sound moves to the pictures, not they to it
        self.assertGreater(page.evaluate('SimvltaneaSpace.context.currentTime - SimvltaneaSpace.began'), 3)
        self.assertLess(page.evaluate(APART), 0.4)
        self.assertNotIn('without it', page.locator('#note').text_content())

    def test_a_sound_clock_that_stops_does_not_pull_the_pictures_back(self):
        page = self.enter_with_a_clip(CLOCK.replace('MODE', 'live'))
        page.wait_for_function('SimvltaneaSpace.audio')
        page.wait_for_timeout(1500)
        page.evaluate("writes.length = 0; globalThis.clockMode = 'frozen'")
        page.wait_for_timeout(3000)
        backward = [w for w in page.evaluate('writes') if -w[2] / 2 < w[1] - w[0] < -0.05]
        self.assertEqual(backward, [])
        self.assert_picture_plays(page)
        page.evaluate("writes.length = 0; globalThis.clockMode = 'live'")
        page.wait_for_timeout(2000)
        self.assertLessEqual(len(page.evaluate('writes')), 1)
        self.assertLess(page.evaluate(APART), 0.4)

    def test_sound_that_loads_late_joins_the_pictures_where_they_are(self):
        page = self.enter_with_a_clip(SLOW_SOUND)
        page.wait_for_timeout(3500)
        self.assert_picture_plays(page)
        page.evaluate('writes.length = 0; releaseSound()')
        page.wait_for_function('SimvltaneaSpace.audio')
        page.wait_for_timeout(1500)
        self.assertEqual(page.evaluate('writes'), [])
        self.assertLess(page.evaluate(APART), 0.4)
        self.assertNotIn('without it', page.locator('#note').text_content())

    def test_a_slow_sound_start_does_not_seek_the_pictures(self):
        # A sound clock may move in steps far longer than the lead began is scheduled by (0.1016 s was seen).
        coarse = ('const raw = d.get.call(this);', 'const raw = Math.floor(d.get.call(this) * 88200 / 8960) * 8960 / 88200;')
        for name, edit in (('fine steps', ('', '')), ('coarse steps', coarse)):
            with self.subTest(name):
                page = self.enter_with_a_clip(CLOCK.replace(*edit).replace('MODE', 'slow'))
                page.wait_for_function('SimvltaneaSpace.videos[0].currentTime > 0.5')
                self.assertEqual(page.evaluate('writes'), [])
                self.assertNotIn('without it', page.locator('#note').text_content())

    def test_a_long_frame_after_sound_advances_seeks_a_paused_picture_once(self):
        page = self.enter_with_a_clip(CLOCK.replace('MODE', 'zero'))
        page.wait_for_function('Boolean(SimvltaneaSpace.audio)')
        page.evaluate(FRAMES, 2)
        self.assertTrue(page.evaluate('SimvltaneaSpace.videos[0].paused'))
        self.assertEqual(page.evaluate('writes'), [])
        # Sound actually advances across a long frame while the picture is still paused at 0.
        page.evaluate('advanceClock(0.6)')
        page.wait_for_function(
            '!SimvltaneaSpace.videos[0].paused && !SimvltaneaSpace.videos[0].seeking '
            '&& SimvltaneaSpace.videos[0].currentTime > 0.8',
            timeout=10000,
        )
        page.wait_for_timeout(1000)
        writes = page.evaluate('writes')
        self.assertEqual(len(writes), 1, writes)  # one forward catch-up, no repeated seeks
        before, target, _ = writes[0]
        self.assertEqual(before, 0, writes)
        self.assertGreater(target, 0.4, writes)
        self.assertLess(target, 1.2, writes)
        backward = [w for w in writes if -w[2] / 2 < w[1] - w[0] < -0.05]
        self.assertEqual(backward, [], writes)
        self.assertLess(page.evaluate(APART), 0.4)
        self.assert_picture_plays(page)
        self.assertEqual(page.errors, [])

    def test_a_lost_drawing_context_is_said_in_words(self):
        page = self.open()
        page.evaluate(LOSE_DRAWING)
        page.wait_for_function('document.getElementById("note").textContent.includes("stopped drawing")')
        self.assertTrue(page.locator('#enter').is_disabled())

    def test_the_page_runs_under_its_own_content_security_policy(self):
        context = self.browser.new_context()
        self.addCleanup(context.close)
        page = context.new_page()
        page.add_init_script("""globalThis.refused = [];
          addEventListener('securitypolicyviolation', e => refused.push(e.violatedDirective))""")
        page.goto(self.url)
        page.click('#enter')
        for _ in range(100):
            if page.evaluate('Boolean(globalThis.SimvltaneaSpace?.audio)'):
                break
            page.wait_for_timeout(100)
        self.assertTrue(page.evaluate('Boolean(SimvltaneaSpace.audio) && SimvltaneaSpace.state.draws > 0'))
        self.assertEqual(page.evaluate('refused.filter(d => !d.startsWith("img"))'), [])
        self.assertEqual(page.evaluate("fetch('space.js').then(() => 'fetched', () => 'refused')"), 'refused')

    def test_a_lost_drawing_context_stops_the_sound(self):
        page = self.open()
        page.click('#enter')
        page.wait_for_function('SimvltaneaSpace.audio')
        page.evaluate(LOSE_DRAWING)
        page.wait_for_function('SimvltaneaSpace.context.state === "closed"')

    def test_sound_still_loading_when_drawing_is_lost_never_starts(self):
        with tempfile.TemporaryDirectory() as folder:
            clip = Path(folder, 'clip.webm')
            retry.run(['ffmpeg', '-v', 'error', '-y', '-f', 'lavfi', '-i', 'sine=duration=1', '-c:a', 'libopus',
                       str(clip)], check=True, timeout=120)
            media = base64.b64encode(clip.read_bytes()).decode('ascii')
        page = self.open(data={'note': 'synthetic', 'sessions': [{'media': media, 'type': 'video/webm'}]},
                         init=SLOW_SOUND)
        page.click('#enter')
        page.wait_for_function('globalThis.waiting === 1')
        page.evaluate(LOSE_DRAWING)
        page.wait_for_function('document.getElementById("note").textContent.includes("stopped drawing")')
        page.evaluate('releaseSound()')
        page.evaluate(FRAMES, 20)
        page.wait_for_timeout(500)
        self.assertTrue(page.evaluate('SimvltaneaSpace.audio === undefined || SimvltaneaSpace.audio === null'))

    def test_reduced_motion_walks_at_half_pace(self):
        paces = []
        for preference in ('no-preference', 'reduce'):
            page = self.open(reduced_motion=preference)
            paces.append(page.evaluate(WALK, 30))
        self.assertGreater(paces[1], 0, paces)
        self.assertLessEqual(paces[1], paces[0] * 0.6, paces)

    def test_reduced_motion_turns_at_half_pace_with_dimmer_pictures(self):
        page = self.open(reduced_motion='reduce')
        self.assertTrue(page.evaluate('SimvltaneaSpace.limiter.calm'))
        self.assertAlmostEqual(page.evaluate('SimvltaneaSpace.strength()'), 0.55 * 0.6)
        self.assertAlmostEqual(self.page.evaluate('SimvltaneaSpace.strength()'), 0.55)
        turned = page.evaluate(TURN, 30)
        self.assertGreater(turned['yaw'], 0, turned)
        self.assertLessEqual(turned['yaw'], turned['full'] * 0.6, turned)

    def test_a_canvas_with_no_size_does_not_keep_the_pictures_off(self):
        page = self.open()
        note = page.locator('#note').text_content()
        for side in ('width', 'height'):
            page.evaluate(f'document.getElementById("space").style.{side} = "0px"')
            page.wait_for_function(f'document.getElementById("space").{side} === 0')
            page.evaluate(FRAMES, 4)
            page.evaluate(f'document.getElementById("space").style.{side} = ""')
            page.wait_for_function(f'document.getElementById("space").{side} > 0')
            page.evaluate(FRAMES, 4)
        self.assertEqual(page.locator('#note').text_content(), note)
        self.assertGreater(page.evaluate('SimvltaneaSpace.state.level'), 0)

    def test_the_sides_drawn_follow_the_turn_of_the_cube(self):
        sides = self.page.evaluate("""() => {
          const place = {x: 0, z: 0, yaw: Math.PI / 4};
          return [SimvltaneaSpace.facing(place, 0, 1.5), SimvltaneaSpace.facing(place, 1, 1)];
        }""")
        self.assertEqual(sides[0], [0, 1, 2, 3])  # inside the turned cube, beyond its unturned footprint
        self.assertEqual(sides[1], [0])  # inside the unturned footprint, outside the turned cube

    def test_a_first_frame_stamped_before_the_script_does_not_move_the_view(self):
        # The page takes its first time from performance.now(); a frame's own stamp can be earlier than that.
        page = self.open(init='(() => { const now = performance.now.bind(performance); '
                              'performance.now = () => now() + 10000; })()')
        page.evaluate(FRAMES, 4)
        self.assertEqual(page.evaluate('[SimvltaneaSpace.state.yaw, SimvltaneaSpace.state.pitch]'), [0, 0])

    def test_nearest_is_loudest_and_levels_cross_over(self):
        near_first = self.page.evaluate(RENDER, [0, 0])
        near_second = self.page.evaluate(RENDER, [0, -28])
        self.assertGreater(near_first[0], 3 * near_first[1])
        self.assertGreater(near_second[1], 3 * near_second[0])

    def test_enter_starts_every_session_and_turning_culls_pictures_not_sound(self):
        page = self.page
        page.click('#enter')
        page.wait_for_function('SimvltaneaSpace.audio')
        voices = 'SimvltaneaSpace.audio.voices.filter(v => v.started).length'
        self.assertEqual(page.evaluate(voices), 12)
        first = set(page.evaluate('SimvltaneaSpace.state.decoding'))
        start = page.evaluate('SimvltaneaSpace.state.yaw')
        page.keyboard.down('ArrowRight')
        page.wait_for_function(f'SimvltaneaSpace.state.yaw > {start + 3.14}', timeout=20000)
        behind = set(page.evaluate('SimvltaneaSpace.state.decoding'))
        page.wait_for_function(f'SimvltaneaSpace.state.yaw > {start + 6.29}', timeout=20000)
        page.keyboard.up('ArrowRight')
        self.assertNotEqual(first, behind)
        hidden = next(i for i in range(12) if i not in behind)
        self.assertGreater(page.evaluate(PEAK, hidden), 0)
        self.assertEqual(page.evaluate(voices), 12)

    def assert_adequate_strobe_stimulus(self, sample, label):
        self.assertGreater(
            sample['stimulusTransitions'], 6,
            f'{label}: inadequate strobe stimulus (slow frames, not a limiter failure): {sample}',
        )

    def test_flash_cadence_on_slow_frames(self):
        # Replay fixed frame steps without waiting for a slow machine: 100 ms stays above 6 edges/s,
        # 150 ms yields only 6 first-second edges after initial light, and 170 ms cannot exceed 6 in any second.
        def replay(step_ms):
            return self.page.evaluate("""async stepMs => {
              let now = 0;
              const performance = {now: () => now};
              const requestAnimationFrame = resolve => { now += stepMs; resolve(now); };
              return await (""" + STROBE + """)([false, [1, 1, 1]]);
            }""", step_ms)

        slow_100 = replay(100)
        self.assertGreater(slow_100['firstSecondTransitions'], 6, slow_100)
        self.assert_adequate_strobe_stimulus(slow_100, '100 ms replay')

        slow_150 = replay(150)
        self.assertEqual(slow_150['firstSecondTransitions'], 6, slow_150)
        self.assertEqual(slow_150['stimulusTransitions'], 7, slow_150)

        slow_170 = replay(170)
        self.assertLessEqual(slow_170['stimulusTransitions'], 6, slow_170)
        with self.assertRaisesRegex(AssertionError, 'inadequate strobe stimulus'):
            self.assert_adequate_strobe_stimulus(slow_170, '170 ms replay')

    def test_flashing_is_dimmed_below_the_threshold(self):
        self.page.reload()  # a fresh limiter, not one an earlier test has already dimmed
        self.page.wait_for_function('globalThis.SimvltaneaSpace && SimvltaneaSpace.state.draws > 0')
        unheld = self.page.evaluate(STROBE, [False, [1, 1, 1]])
        self.assert_adequate_strobe_stimulus(unheld, 'control')
        self.assertGreater(unheld['worst'], 6, unheld)  # the control really does flash
        self.page.reload()
        self.page.wait_for_function('globalThis.SimvltaneaSpace && SimvltaneaSpace.state.draws > 0')
        held = self.page.evaluate(STROBE, [True, [1, 1, 1]])
        self.assert_adequate_strobe_stimulus(held, 'white')
        self.assertLessEqual(held['worst'], 6, held)
        self.assertGreater(held['brightest'], 0.3, held)  # the meter saw a lit picture, not a blank buffer
        self.assertAlmostEqual(held['lowest'], 0.34, msg=held)  # white is dimmed, not blacked out
        self.page.reload()
        self.page.wait_for_function('globalThis.SimvltaneaSpace && SimvltaneaSpace.state.draws > 0')
        red = self.page.evaluate(STROBE, [True, [1, 0, 0]])
        self.assert_adequate_strobe_stimulus(red, 'red')
        self.assertLessEqual(red['worst'], 6, red)
        self.assertEqual(red['lowest'], 0, red)  # red flashes at any brightness, so it goes to black
        self.assertFalse(red['earlyReturn'], red)  # red blackout stays latched for a full quiet second
        self.page.wait_for_function('SimvltaneaSpace.state.level > 0', timeout=5000)
        self.page.reload()
        self.page.wait_for_function('globalThis.SimvltaneaSpace && SimvltaneaSpace.state.draws > 0')

    def test_a_fast_drag_turns_no_faster_than_the_turn_rate(self):
        turned = self.page.evaluate("""async () => {
          const api = SimvltaneaSpace, stage = document.getElementById('space');
          const fire = (type, x) => stage.dispatchEvent(new PointerEvent(type, {pointerId: 1, clientX: x, clientY: 100}));
          stage.setPointerCapture = () => {};
          const yaw = api.state.yaw, started = performance.now();
          fire('pointerdown', 0);
          for (let i = 1; i <= 10; i += 1) {
            fire('pointermove', i * 1000);  // five radians every frame
            await new Promise(requestAnimationFrame);
          }
          fire('pointerup', 10000);
          await new Promise(requestAnimationFrame);
          delete stage.setPointerCapture;
          return {yaw: Math.abs(api.state.yaw - yaw), allowed: api.TURN_RATE * (performance.now() - started + 100) / 1000};
        }""")
        self.assertGreater(turned['yaw'], 0, turned)
        self.assertLessEqual(turned['yaw'], turned['allowed'], turned)

    def test_walking_stops_just_past_the_outermost_session(self):
        page = self.page
        page.evaluate('Object.assign(SimvltaneaSpace.state, {x: 0, z: -1000, yaw: 0})')
        outermost = page.evaluate('Math.max(...SimvltaneaSpace.places.map(p => Math.hypot(p.x, p.z)))')
        limit = outermost + page.evaluate('SimvltaneaSpace.MARGIN')
        page.wait_for_function(f'Math.hypot(SimvltaneaSpace.state.x, SimvltaneaSpace.state.z) <= {limit + 1e-6}')
        self.assertAlmostEqual(page.evaluate('Math.hypot(SimvltaneaSpace.state.x, SimvltaneaSpace.state.z)'), limit)
        page.evaluate('Object.assign(SimvltaneaSpace.state, {x: 0, z: 0})')

    def test_note_stays_above_the_move_buttons_on_a_phone(self):
        wide = self.page.viewport_size
        self.addCleanup(self.page.set_viewport_size, wide)
        self.page.set_viewport_size({'width': 390, 'height': 664})
        note = self.page.locator('#note').bounding_box()
        buttons = self.page.locator('nav').bounding_box()
        self.assertGreater(note['height'], 0)
        self.assertLessEqual(note['y'] + note['height'], buttons['y'])

    def test_no_reflection_is_drawn_stronger_than_the_picture_itself(self):
        # The highlight ceiling is worked out for the direct pass (0.95); a stronger mirror would exceed it.
        strongest = self.page.evaluate('Math.max(...SimvltaneaSpace.PAIRINGS.flatMap(p => [p[1][0], p[2][0]]))')
        self.assertLessEqual(strongest, 0.95)

    def test_surfaces_switch_and_reflections_are_two_extra_passes(self):
        self.assertEqual(self.page.locator('#pairing option').count(), 4)
        self.page.select_option('#pairing', '2')
        self.page.wait_for_function('SimvltaneaSpace.state.pairing === 2')
        draws = self.page.evaluate('SimvltaneaSpace.state.draws')
        self.assertTrue(2 + 3 * 12 <= draws <= 2 + 3 * 12 * 2, draws)  # one or two sides face the eye
        self.page.evaluate('SimvltaneaSpace.state.reflections = false')
        self.page.wait_for_function(f'SimvltaneaSpace.state.draws === {2 + (draws - 2) // 3}')
        self.page.evaluate('SimvltaneaSpace.state.reflections = true')

    def test_turning_past_a_highlight_capped_striped_session_does_not_clamp(self):
        from tools.media import build_space

        def striped_session(capped: bool) -> dict:
            # High-contrast vertical white/black stripes (reproduces the bright sky + dark trunk turn trigger).
            # Four 60 px cycles across 240 px (~0.09 rad per half-stripe at 3.1 units), wide enough that even
            # a slow 10 fps software-rendered CI frame (dt <= 0.1 s at 0.65 rad/s -> 0.065 rad) cannot skip one.
            stripe = ("format=rgb24,geq=r='255*gte(mod(X,60),30)':"
                      "g='255*gte(mod(X,60),30)':b='255*gte(mod(X,60),30)'")
            with tempfile.TemporaryDirectory() as folder:
                source, clip = Path(folder, 'stripe.mov'), Path(folder, 'preview.mp4')
                retry.run(['ffmpeg', '-v', 'error', '-y', '-f', 'lavfi', '-i', 'color=c=black:s=240x320:r=24:d=2',
                           '-f', 'lavfi', '-i', 'sine=duration=2', '-vf', f'{stripe},format=yuv420p',
                           '-c:v', 'libx264', '-crf', '10', '-c:a', 'aac', str(source)], check=True, timeout=120)
                if capped:  # through the builder itself, so dropping the shoulder there fails this test
                    build_space.encode_session([source], clip)
                    source = clip
                playable = Path(folder, 'stripe.webm')  # the test browser does not decode H.264
                retry.run(['ffmpeg', '-v', 'error', '-y', '-i', str(source), '-c:v', 'libvpx', '-b:v', '400k',
                           '-c:a', 'libopus', str(playable)], check=True, timeout=120)
                return {'media': base64.b64encode(playable.read_bytes()).decode('ascii'), 'type': 'video/webm'}

        def sweep_place_2(session: dict) -> dict:
            # Six sessions (layout(6)); stand at (-7.0, 1.2), 3.1 units from place 2 (bearing 5.42), and sweep
            # across it at 0.65 rad/s (within TURN_RATE) so slow software runners still sample every stripe.
            sessions = [{'tone': 150 + i * 37, 'hue': (i * 47) % 360} for i in range(6)]
            sessions[2] = session
            page = self.open(data={'note': 'synthetic', 'sessions': sessions}, viewport={'width': 640, 'height': 360})
            page.click('#enter')
            page.wait_for_function('SimvltaneaSpace.audio', timeout=30000)
            page.select_option('#pairing', '2')
            page.evaluate('Object.assign(SimvltaneaSpace.state, {x: -7.0, z: 1.2, yaw: 5.4})')
            page.wait_for_function('SimvltaneaSpace.videos[2] && SimvltaneaSpace.videos[2].readyState >= 2 '
                                   '&& !SimvltaneaSpace.videos[2].paused', timeout=20000)
            page.evaluate(FRAMES, 6)
            # Freeze the video so only camera rotation can move brightness across the grid.
            page.evaluate('() => { HTMLMediaElement.prototype.play = () => Promise.resolve(); '
                          'SimvltaneaSpace.videos.forEach(v => v && v.pause()); }')
            page.evaluate('Object.assign(SimvltaneaSpace.state, {yaw: 4.2})')
            page.wait_for_timeout(1200)
            before = page.evaluate('SimvltaneaSpace.limiter.state().clamps')
            return page.evaluate("""async before => {
              const api = SimvltaneaSpace;
              const rate = Math.min(api.TURN_RATE, 0.65);
              let minLevel = 1, yaw = 4.2, last = performance.now();
              while (yaw < 6.3) {
                const now = await new Promise(requestAnimationFrame);
                const dt = Math.min(0.1, Math.max(0, (now - last) / 1000));
                last = now;
                yaw += rate * dt;
                api.state.yaw = yaw;
                minLevel = Math.min(minLevel, api.state.level);
              }
              const state = api.limiter.state();
              return {clamps: state.clamps - before, peak: state.peakTransitions, minLevel};
            }""", before)

        stripes = striped_session(capped=False)
        for _ in range(3):  # the sweep runs in real time, so a stalled runner can miss a crossing
            raw = sweep_place_2(stripes)
            if raw['clamps']:
                break
        self.assertGreaterEqual(raw['clamps'], 1, raw)  # control: raw high-contrast stripes really do clamp
        capped = sweep_place_2(striped_session(capped=True))
        self.assertEqual(capped['clamps'], 0, capped)
        self.assertEqual(capped['minLevel'], 1, capped)


if __name__ == '__main__':
    unittest.main()
