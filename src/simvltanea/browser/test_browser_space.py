"""The space mode: every session starts at once, sound follows position, and culling a picture keeps its sound."""
from __future__ import annotations

import tempfile
import unittest
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread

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


# The loudest sample one session's own source sends on, over half a second.
PEAK = """async i => {
  const tap = SimvltaneaSpace.context.createAnalyser();
  tap.fftSize = 2048;
  SimvltaneaSpace.audio.voices[i].panner.connect(tap);
  const data = new Float32Array(tap.fftSize);
  let peak = 0;
  for (let n = 0; n < 10; n += 1) {
    await new Promise(done => setTimeout(done, 50));
    tap.getFloatTimeDomainData(data);
    peak = data.reduce((most, v) => Math.max(most, Math.abs(v)), peak);
  }
  SimvltaneaSpace.audio.voices[i].panner.disconnect(tap);
  return peak;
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
        cls.page = browser.new_page()
        cls.page.goto(f'http://127.0.0.1:{server.server_port}/space.html')
        cls.page.wait_for_function('globalThis.SimvltaneaSpace && SimvltaneaSpace.state.draws > 0')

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

    def test_surfaces_switch_and_reflections_are_two_extra_passes(self):
        self.assertEqual(self.page.locator('#pairing option').count(), 4)
        self.page.select_option('#pairing', '2')
        self.page.wait_for_function('SimvltaneaSpace.state.pairing === 2')
        draws = self.page.evaluate('SimvltaneaSpace.state.draws')
        self.assertTrue(2 + 3 * 12 <= draws <= 2 + 3 * 12 * 2, draws)  # one or two sides face the eye
        self.page.evaluate('SimvltaneaSpace.state.reflections = false')
        self.page.wait_for_function(f'SimvltaneaSpace.state.draws === {2 + (draws - 2) // 3}')
        self.page.evaluate('SimvltaneaSpace.state.reflections = true')


if __name__ == '__main__':
    unittest.main()
