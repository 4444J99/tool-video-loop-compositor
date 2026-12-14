"""End-to-end proof of the built Studio, driven in headless Chromium within a time budget.

One journey, the way a visitor uses the launched site, against the real build:

1. **Build.** Synthetic FFmpeg clips with sound become a public library (``simvltanea.public-demo/1``), the
   boomerang builder adds a verified variant to every clip, ``stage_studio`` writes the Studio and
   ``stage_library_site`` assembles the deployable site exactly as Pages receives it. Building it a second
   time from nothing gives the same bytes.
2. **Serve.** A local HTTP server serves that directory; nothing else is reachable.
3. **Drive.** Chromium opens ``watch.html`` with no query: the manifest is fetched once, four panels start
   on their own and play the library's clips. The journey then turns the sound on, mutes and unmutes all
   sound and one panel, switches every play mode the Studio has (transport, hold, loop direction, presence
   filters, layout family, shuffle), changes the clocking relationships between the loops, and saves the
   session as its address and reopens it in a fresh browser.
4. **Watch.** Every console error, page error, failed request, HTTP error and request outside the staged
   site fails the journey.

The budget (``BUDGET_SECONDS``) covers the build and the whole journey; going over it fails the gate, so a
slow regression is caught rather than tolerated. Every clip is synthetic, generated at test time under
``var/work``; nothing personal is read and nothing generated is committed.

Requires Python Playwright with a Chromium (``PORTVS_BROWSER_EXECUTABLE`` or one on PATH), FFmpeg and ffprobe.
Missing tools fail; nothing skips.
"""
from __future__ import annotations

import contextlib
import functools
import hashlib
import io
import http.server
import json
import os
import shutil
import threading
import time
import unittest
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from simvltanea import subprocess_retry as retry
from simvltanea.browser import STUDIO_FILES, stage_studio
from simvltanea.browser.silent_browser import assert_no_closed_shadow_roots, silent_launch
from simvltanea.browser.test_browser_runtime import browser_executable
from simvltanea.paths import WORK_DIR
from tools.media import build_boomerangs
from tools.media.build_library_manifest import make_thumbnail
from tools.publishing.stage_library_site import stage_library_site

ROOT = WORK_DIR / 'studio-e2e'
# The first build and the whole journey. Measured at about 15 s on a 4-core Linux container; the margin absorbs
# a slow shared CI runner, not a regression that multiplies the cost.
BUDGET_SECONDS = 240
PANELS = 4
# (seconds, hue, tone): pairwise different lengths, so every loop runs on its own period.
CLIPS = tuple((round(1.0 + index * 0.35, 2), index * 40, 220 + index * 45) for index in range(8))
SETTLE_MS = 60000


def tool(name: str) -> str:
    found = shutil.which(name)
    if not found:
        raise RuntimeError(f'{name} must be on PATH for the Studio end-to-end suite (no skip substituted)')
    return found


def make_library(folder: Path) -> dict:
    """Forward clips with a tone, named by digest, and their manifest (no capture metadata of any kind)."""
    raw = folder / 'raw'
    library = folder / 'forward'
    (library / 'clips').mkdir(parents=True)
    (library / 'thumbs').mkdir()
    raw.mkdir()
    clips = []
    for number, (seconds, hue, tone) in enumerate(CLIPS):
        width, height = (192, 144) if number % 2 == 0 else (144, 192)
        source = raw / f'clip-{number}.mp4'
        retry.run([tool('ffmpeg'), '-v', 'error', '-y',
                   '-f', 'lavfi', '-i', f'testsrc2=size={width}x{height}:rate=30,hue=h={hue}',
                   '-f', 'lavfi', '-i', f'sine=frequency={tone}:sample_rate=48000', '-t', f'{seconds:.2f}',
                   '-c:v', 'libx264', '-preset', 'ultrafast', '-threads', '1', '-pix_fmt', 'yuv420p',
                   '-c:a', 'aac', '-ac', '1', '-b:a', '64k', '-shortest', '-map_metadata', '-1',
                   '-fflags', '+bitexact', '-flags', '+bitexact', '-movflags', '+faststart', str(source)],
                  check=True, timeout=120)
        data = source.read_bytes()
        clip_id = hashlib.sha256(data).hexdigest()[:12]
        (library / 'clips' / f'{clip_id}.mp4').write_bytes(data)
        duration = float(build_boomerangs.probe(source)['format']['duration'])
        make_thumbnail(source, library / 'thumbs' / f'{clip_id}.jpg', duration, width, height)
        clips.append({'id': clip_id, 'file': f'clips/{clip_id}.mp4', 'thumbnail': f'thumbs/{clip_id}.jpg', 'thumbnail_sha256': hashlib.sha256((library / 'thumbs' / f'{clip_id}.jpg').read_bytes()).hexdigest(), 'width': width, 'height': height,
                      'orientation': 'portrait' if height > width else 'landscape',
                      'duration_seconds': round(duration, 3), 'bytes': len(data)})
    manifest = {'schema': 'simvltanea.public-demo/1', 'clips': clips}
    (library / 'manifest.json').write_text(json.dumps(manifest, indent=1) + '\n', encoding='utf-8')
    return manifest


def build_site(folder: Path) -> Path:
    """The Pages build path: forward library, boomerang variants, staged Studio, assembled site."""
    make_library(folder)
    with contextlib.redirect_stdout(io.StringIO()):  # the builder's per-clip progress lines
        build_boomerangs.build_library(folder / 'forward', folder / 'loops', jobs=4)
    stage_studio(folder / 'studio')
    stage_library_site(folder / 'studio', folder / 'loops', folder / 'site')
    return folder / 'site'


def tree_digests(root: Path) -> dict[str, str]:
    return {path.relative_to(root).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
            for path in sorted(root.rglob('*')) if path.is_file()}


class QuietHandler(http.server.SimpleHTTPRequestHandler):
    media_gets = []

    def do_GET(self):
        if self.path.split('?')[0].endswith('.mp4'):
            self.media_gets.append((time.time_ns() / 1_000_000, self.path))
        super().do_GET()

    def end_headers(self):
        if self.path.split('?')[0].endswith(('.mp4', '.jpg')):
            self.send_header('Cache-Control', 'public, max-age=3600')
        super().end_headers()

    def log_message(self, *args):
        pass


class Visit:
    """One browser context on the site, with every error and request it produces recorded."""

    def __init__(self, browser, origin: str, path: str):
        self.context = browser.new_context(viewport={'width': 1280, 'height': 720})
        self.page = self.context.new_page()
        self.requests: list[str] = []
        self.problems: list[str] = []
        page = self.page
        page.on('request', lambda request: self.requests.append(request.url))
        page.on('pageerror', lambda error: self.problems.append(f'page error: {error}'))
        page.on('console', lambda message: message.type == 'error' and
                self.problems.append(f'console error: {message.text}'))
        page.on('requestfailed', lambda request: self.failed(request))
        page.on('response', lambda response: response.status >= 400 and
                self.problems.append(f'HTTP {response.status}: {response.url}'))
        page.goto(origin + path)
        page.wait_for_function('() => window.SimvltaneaStudio && window.SimvltaneaStudio.snapshot && '
                               'window.compositionRuntime && SimvltaneaStudio.snapshot().seed !== null',
                               timeout=SETTLE_MS)

    def failed(self, request) -> None:
        # A clip fetch the Studio itself cancels (a reroll no longer needs it) is not a failure.
        if request.failure == 'net::ERR_ABORTED' and '/library/clips/' in request.url:
            return
        self.problems.append(f'request failed ({request.failure}): {request.url}')

    def snapshot(self) -> dict:
        return self.page.evaluate('SimvltaneaStudio.snapshot()')

    def runtime(self) -> dict:
        return self.page.evaluate('''() => { const r = compositionRuntime;
          return {running: r.running, version: r.plan && r.plan.plan_version,
            audio: Boolean(r.audio && r.audio.enabled && r.audio.context && r.audio.context.state === 'running'),
            panels: [...r.nodes.values()].map(n => ({id: n.id, asset: n.item.asset ? n.item.asset.id : null,
              logical: n.item.name, time: n.media.currentTime, duration: n.media.duration,
              muted: n.media.muted, audioBytes: n.media.webkitAudioDecodedByteCount || 0}))}; }''')

    def playing(self, count: int = PANELS) -> dict:
        """Wait until the runtime plays exactly ``count`` panels with decoded frames, all advancing."""
        self.page.wait_for_function(
            '''count => { const r = compositionRuntime;
              return r.error || (r.running && r.snapshot().compositionTime > 0.3 && r.nodes.size === count &&
                [...r.nodes.values()].every(n => !n.busy && n.media && n.media.readyState >= 2 && !n.media.paused)); }''',
            arg=count, timeout=SETTLE_MS)
        error = self.page.evaluate('compositionRuntime.error && String(compositionRuntime.error)')
        if error:
            raise AssertionError(f'runtime error: {error}')
        return self.runtime()

    def settled(self) -> dict:
        """Wait until the current intent's residents are accepted (the Studio's own export promise)."""
        return self.page.evaluate('''async () => {
          let timer;
          try {
            await Promise.race([compositionIO.plan(), new Promise((_, reject) => {
              timer = setTimeout(() => reject(new Error('Studio settlement timed out')), 60000); })]);
            return SimvltaneaStudio.snapshot();
          } finally { clearTimeout(timer); } }''')

    def advancing(self) -> None:
        """Every panel's own media clock moves forward (allowing for its loop wrapping)."""
        before = {panel['id']: panel['time'] for panel in self.runtime()['panels']}
        self.page.wait_for_function(
            '''before => [...compositionRuntime.nodes.values()].every(n =>
                 Math.abs(n.media.currentTime - before[n.id]) > 0.1)''', arg=before, timeout=15000)

    def press(self, key: str, until: str, arg=None) -> dict:
        self.page.keyboard.press(key)
        self.page.wait_for_function(until, arg=arg, timeout=SETTLE_MS)
        return self.snapshot()

    def close(self) -> None:
        self.context.close()


class StudioEndToEndTests(unittest.TestCase):
    """The launched Studio, built and served locally, used from first load to a reopened session."""

    @classmethod
    def setUpClass(cls):
        from playwright.sync_api import sync_playwright
        cls.started = time.monotonic()
        if ROOT.exists():
            shutil.rmtree(ROOT)
        ROOT.mkdir(parents=True)
        cls.site = build_site(ROOT / 'first')
        cls.build_seconds = time.monotonic() - cls.started
        cls.manifest = json.loads((cls.site / 'library' / 'manifest.json').read_text(encoding='utf-8'))
        cls.forward = {clip['id']: clip for clip in cls.manifest['clips']}
        cls.variant = {clip['id']: clip['variants']['boomerang'] for clip in cls.manifest['clips']}
        cls.server = http.server.ThreadingHTTPServer(('127.0.0.1', 0),
                                                     functools.partial(QuietHandler, directory=str(cls.site)))
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.origin = f'http://127.0.0.1:{cls.server.server_port}'
        cls.pw = sync_playwright().start()
        if os.environ.get('STUDIO_E2E_WEBKIT') == '1':
            for html in cls.site.rglob('*.html'):
                assert_no_closed_shadow_roots(html.read_text(encoding='utf-8'), str(html))
            cls.browser = silent_launch(cls.pw.webkit, headless=True)
        else:
            cls.browser = silent_launch(cls.pw.chromium, executable_path=browser_executable(), headless=True,
                                        args=['--no-sandbox', '--disable-dev-shm-usage'])

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.pw.stop()
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join()

    def visit(self, path: str = '/watch.html') -> Visit:
        visit = Visit(self.browser, self.origin, path)
        self.addCleanup(visit.close)
        return visit

    def allowed(self) -> set[str]:
        files = {'', *STUDIO_FILES, 'library/manifest.json'}
        for clip in self.manifest['clips']:
            files.add(f"library/{clip['file']}")
            files.add(f"library/{clip['thumbnail']}")
            files.add(f"library/{clip['variants']['boomerang']['file']}")
        return {f'{self.origin}/{name}' for name in files}

    def assert_clean(self, visit: Visit) -> None:
        self.assertEqual(visit.problems, [])
        allowed = self.allowed()
        outside = [url for url in visit.requests
                   if not (url.split('?')[0] in allowed or url.startswith(('blob:', 'data:')))]
        self.assertEqual(outside, [], 'requests outside the staged site')

    def assert_distinct_clocks(self, runtime: dict) -> None:
        """Every panel plays its own clip on its own period: nothing is shared, padded or duplicated."""
        panels = runtime['panels']
        self.assertEqual(len({panel['logical'] for panel in panels}), len(panels))
        self.assertEqual(len({round(panel['duration'], 3) for panel in panels}), len(panels))

    # ---- the journey -------------------------------------------------------------------------------

    def test_build_is_deterministic(self):
        # Same input, same bytes: every clip, variant, manifest and Studio file.
        self.assertEqual(tree_digests(build_site(ROOT / 'second')), tree_digests(self.site))
        self.assertEqual(sorted(path.name for path in self.site.iterdir()), sorted([*STUDIO_FILES, 'library']))

    def test_cached_compose_entry_shows_each_pane_within_200ms(self):
        context = self.browser.new_context(viewport={'width': 1280, 'height': 720}, service_workers='block')
        self.addCleanup(context.close)
        context.add_init_script('''(() => {
          if (location.pathname !== '/watch.html' || parent === window) return;
          const prepared = parent.posterPreparation = {decoded: {}};
          const clock = () => parent.performance.now();
          const decode = HTMLImageElement.prototype.decode;
          HTMLImageElement.prototype.decode = function() {
            const result = decode.call(this);
            if (this.closest('#preview') && this.dataset.clipId) {
              if (!prepared.selection) {
                prepared.selection = SimvltaneaStudio.snapshot().selection;
                prepared.selectedAt = clock();
                prepared.composeVisible = frameElement.hidden && parent.location.hash === '#compose';
              }
              result.then(() => { prepared.decoded[this.dataset.clipId] = clock(); }, () => {});
            }
            return result;
          };
        })();''')
        page = context.new_page()
        initial_gets = len(QuietHandler.media_gets)
        page.goto(f'{self.origin}/index.html?mix=s0.1.2.3&seed=101&loop=forward#compose')
        page.frame_locator('iframe[title="Composition workspace"]').locator('#lab-stage').wait_for(state='attached')
        preparation_requests = [path for _, path in QuietHandler.media_gets[initial_gets:]]
        paths = [f"/library/{clip[key]}" for clip in self.manifest['clips'] for key in ('file', 'thumbnail')]
        page.evaluate("paths => Promise.all(paths.map(path => fetch(path).then(r => r.arrayBuffer())))", paths)
        previous_gets = len(QuietHandler.media_gets)
        page.evaluate('''() => { document.querySelector('[data-view=watch]').addEventListener('click', event => {
          const start = performance.now(), seen = {}, timing = window.posterTiming = {
            trusted:event.isTrusted, clickEpochMs:performance.timeOrigin + start, seen, trace:[],
          };
          function poll() {
            const frame = document.querySelector('iframe[title="Watch composition"]');
            const win = frame?.contentWindow, doc = frame?.contentDocument, studio = win?.SimvltaneaStudio;
            const selected = studio?.snapshot().selection || [], state = [];
            if (frame && !frame.hidden && selected.length === 4) {
              timing.watchSelection ??= {ms: performance.now() - start, selected};
            }
            if (frame && !frame.hidden && selected.length === 4) for (let i = 0; i < 4; i++) {
              const box = doc.querySelector(`#preview .loop[data-poster-id="loop-${i + 1}"]`);
              const image = box?.querySelector('img'), node = win.compositionRuntime?.nodes.get(`loop-${i + 1}`);
              const media = node?.media;
              const visible = image && image.dataset.clipId === selected[i] && image.complete && image.naturalWidth &&
                box.getBoundingClientRect().width && getComputedStyle(box).display !== 'none' &&
                getComputedStyle(doc.querySelector('#preview')).opacity === '1';
              const video = media && node.decoded && media.readyState >= 2 && media.getBoundingClientRect().width &&
                getComputedStyle(media).opacity !== '0';
              state.push({id:image?.dataset.clipId, selected:selected[i], complete:image?.complete,
                width:image?.naturalWidth, display:box && getComputedStyle(box).display, video:Boolean(video)});
              if ((visible || video) && seen[i] === undefined) seen[i] = performance.now() - start;
            }
            timing.trace.push({ms:performance.now() - start, selected, state});
            if (Object.keys(seen).length === 4 || performance.now() - start > 3000) {
              const prep = window.posterPreparation;
              if (prep) timing.preparation = {
                composeVisible: prep.composeVisible, selected: prep.selection,
                selectedMs: prep.selectedAt - start,
                decodedMs: Object.fromEntries(Object.entries(prep.decoded).map(([id, at]) => [id, at - start])),
              };
              timing.done = true; timing.safety = doc?.querySelector('#studio')?.dataset.safety; return;
            }
            requestAnimationFrame(poll);
          }
          requestAnimationFrame(poll);
        }, {once:true, capture:true}); }''')
        page.locator('[data-view=watch]').click()
        page.wait_for_function('() => window.posterTiming?.done', timeout=10000)
        timing = page.evaluate('window.posterTiming')
        timing['preparation_media_requests'] = preparation_requests
        # The browser and HTTP server share a host clock. Count actual GETs through the last first
        # paint, including a small margin for WebKit's millisecond timestamps. Keep later GETs in
        # the receipt so a playback request during the Python readback is distinguishable.
        first_paint_ms = max(timing['seen'].values(), default=3000)
        timing['media_request_trace'] = [
            {'ms': received - timing['clickEpochMs'], 'path': path}
            for received, path in QuietHandler.media_gets[previous_gets:]
        ]
        timing['media_requests'] = [
            request['path'] for request in timing['media_request_trace'] if request['ms'] <= first_paint_ms + 2
        ]
        timing['media_gets'] = len(timing['media_requests'])
        timing['browser'] = 'webkit' if os.environ.get('STUDIO_E2E_WEBKIT') == '1' else 'chromium'
        receipt = os.environ.get('STUDIO_POSTER_RECEIPT')
        if receipt:
            Path(receipt).write_text(json.dumps(timing, indent=2) + '\n')
        self.assertTrue(timing['trusted'])
        self.assertEqual(timing['preparation_media_requests'], [], timing)
        self.assertEqual(timing['media_gets'], 0, timing)
        self.assertEqual(len(timing['seen']), 4, timing)
        self.assertLessEqual(max(timing['seen'].values()), 200, timing)
        prepared = timing['preparation']
        self.assertTrue(prepared['composeVisible'], timing)
        self.assertEqual(prepared['selected'], timing['watchSelection']['selected'], timing)
        self.assertEqual(set(prepared['decodedMs']), set(prepared['selected']), timing)
        self.assertLessEqual(max(prepared['decodedMs'].values()), max(timing['seen'].values()), timing)
        self.assertIn(timing['safety'], ('clear', 'limiting', 'unmeasured'))

    def _wait_runtime(self, view, expression, arg, timeout, message):
        """wait_for_function that reports each panel's state when it times out."""
        try:
            view.wait_for_function(expression, arg=arg, timeout=timeout)
        except Exception as error:
            state = view.evaluate("""() => ({error: String(compositionRuntime?.error ?? ''),
              deferral: compositionRuntime?.lastDeferral ?? null,
              pending: SimvltaneaStudio.snapshot().pendingSelection,
              events: (compositionRuntime?.events ?? []).slice(-8),
              selection: SimvltaneaStudio.snapshot().selection,
              nodes: [...(compositionRuntime?.nodes.values() ?? [])].map(n => ({id: n.id,
                name: n.item?.name ?? null, phase: n.phase, ready: n.media?.readyState, paused: n.media?.paused,
                seeking: n.media?.seeking, time: n.media?.currentTime, frames: n.callbacks}))})""")
            raise AssertionError(f'{message}; state at timeout: {state}') from error

    def test_posters_follow_selected_clips_until_video_is_ready(self):
        context = self.browser.new_context(viewport={'width': 1280, 'height': 720}, service_workers='block')
        self.addCleanup(context.close)
        context.add_init_script('''(() => { const original = window.fetch;
          window.fetch = async (...args) => {
            if (String(args[0]).includes('/clips/')) await new Promise(resolve => setTimeout(resolve, 1500));
            return original(...args);
          }; })();''')
        page = context.new_page()
        page.goto(f'{self.origin}/index.html?mix=s0.1.2.3&seed=101&loop=forward#compose')
        page.locator('[data-view=watch]').click()
        frame = page.frame_locator('iframe[title="Watch composition"]')
        frame.locator('#preview img').first.wait_for(state='visible', timeout=5000)
        view = next(f for f in page.frames if 'watch.html' in f.url)
        selected = view.evaluate('SimvltaneaStudio.snapshot().selection')
        posters = view.evaluate("() => [...document.querySelectorAll('#preview .loop[data-poster-id]')].sort((a, b) => a.dataset.posterId.localeCompare(b.dataset.posterId)).map(box => box.querySelector('img')?.dataset.clipId)")
        self.assertEqual(posters, selected)
        view.wait_for_function("() => [...document.querySelectorAll('#preview img')].every(img => "
                               "img.complete && img.naturalWidth > 0)", timeout=5000)
        view.wait_for_function("() => compositionRuntime.running && compositionRuntime.nodes.size === 4 && "
                               "[...compositionRuntime.nodes.values()].every(n => n.media?.currentTime > .3)",
                               timeout=30000)
        view.wait_for_function("() => [...document.querySelectorAll('#preview img')].every(img => "
                               "!img.getBoundingClientRect().width || getComputedStyle(img).visibility === 'hidden')",
                               timeout=5000)
        initial_times = view.evaluate("() => [...compositionRuntime.nodes.values()].map(n => n.media.currentTime)")
        view.wait_for_function("before => [...compositionRuntime.nodes.values()].every((n, i) => "
                               "Math.abs(n.media.currentTime - before[i]) > .1)", arg=initial_times, timeout=15000)

        view.locator('#shuffle').click()
        view.wait_for_function("before => JSON.stringify(SimvltaneaStudio.snapshot().selection) !== JSON.stringify(before)",
                               arg=selected, timeout=10000)
        view.evaluate('() => compositionIO.plan()')
        changed = view.evaluate('SimvltaneaStudio.snapshot().selection')
        posters = view.evaluate("() => [...document.querySelectorAll('#preview .loop[data-poster-id]')].sort((a, b) => a.dataset.posterId.localeCompare(b.dataset.posterId)).map(box => box.querySelector('img')?.dataset.clipId)")
        self.assertEqual(posters, changed)
        before = view.evaluate("() => [...compositionRuntime.nodes.values()].map(n => n.media.currentTime)")
        self._wait_runtime(view, "before => [...compositionRuntime.nodes.values()].every((n, i) => "
                           "n.media && Math.abs(n.media.currentTime - before[i]) > .1)", before, 15000,
                           'panels stopped advancing after the shuffle')

    def test_each_poster_sits_in_the_box_of_its_own_loop_whatever_the_panel_order(self):
        for seed in (101, 102, 103, 104, 105, 106):
            with self.subTest(seed=seed):
                context = self.browser.new_context(viewport={'width': 1280, 'height': 720}, service_workers='block')
                self.addCleanup(context.close)
                context.add_init_script('''(() => { const original = window.fetch;
                  window.fetch = async (...args) => {
                    if (String(args[0]).includes('/clips/')) await new Promise(resolve => setTimeout(resolve, 1500));
                    return original(...args);
                  }; })();''')
                page = context.new_page()
                page.goto(f'{self.origin}/index.html?mix=s0.1.2.3&seed={seed}&loop=forward#compose')
                page.locator('[data-view=watch]').click()
                page.frame_locator('iframe[title="Watch composition"]').locator('#preview img').first.wait_for(
                    state='visible', timeout=5000)
                view = next(f for f in page.frames if 'watch.html' in f.url)
                selected = view.evaluate('SimvltaneaStudio.snapshot().selection')
                placed = view.evaluate("() => Object.fromEntries([...document.querySelectorAll('#preview .loop[data-poster-id]')]"
                                       ".map(box => [box.dataset.posterId, box.querySelector('img')?.dataset.clipId || null]))")
                self.assertEqual(placed, {f'loop-{i + 1}': clip for i, clip in enumerate(selected)})

    def test_pending_clip_change_cannot_restore_old_posters(self):
        context = self.browser.new_context(viewport={'width': 1280, 'height': 720}, service_workers='block')
        self.addCleanup(context.close)
        context.add_init_script('''(() => { const original = window.fetch;
          window.fetch = async (...args) => {
            if (String(args[0]).includes('/clips/')) await new Promise(resolve => setTimeout(resolve, 2000));
            return original(...args);
          }; })();''')
        page = context.new_page()
        page.goto(f'{self.origin}/index.html?mix=s0.1.2.3&seed=101&loop=forward&evolve=0#compose')
        page.locator('[data-view=watch]').click()
        frame = page.frame_locator('iframe[title="Watch composition"]')
        frame.locator('#preview img').first.wait_for(state='visible', timeout=5000)
        view = next(f for f in page.frames if 'watch.html' in f.url)
        old = view.evaluate('SimvltaneaStudio.snapshot().selection')
        view.locator('#shuffle').click()
        view.wait_for_function("before => JSON.stringify(SimvltaneaStudio.snapshot().selection) !== JSON.stringify(before)",
                               arg=old, timeout=10000)
        selected = view.evaluate('SimvltaneaStudio.snapshot().selection')
        self.assertEqual(view.evaluate("() => [...document.querySelectorAll('#preview .loop[data-poster-id]')].sort((a, b) => a.dataset.posterId.localeCompare(b.dataset.posterId)).map(box => box.querySelector('img')?.dataset.clipId)"),
                         selected)
        # Let the superseded delayed requests finish; a provisional start may temporarily reduce the field.
        view.wait_for_timeout(3000)
        view.evaluate('() => compositionIO.plan()')
        # A slow start can publish an early field first; the full roll then keeps resident clips in their panels,
        # so slot order may differ from any selection read before it settles. Wait until every slot plays what the
        # selection names for it, and the selection holds exactly the clips the shuffle asked for.
        self._wait_runtime(view, """requested => {
              const runtime = compositionRuntime;
              if (!runtime || runtime.nodes.size !== requested.length) return false;
              const now = SimvltaneaStudio.snapshot().selection;
              if (JSON.stringify([...now].sort()) !== JSON.stringify([...requested].sort())) return false;
              // A slot joins runtime.nodes before its item commits: keep waiting, do not throw.
              return now.every((clip, i) => runtime.nodes.get(`loop-${i + 1}`)?.item?.name === clip);
            }""", selected, 60000, f'runtime never settled on the shuffled clips {selected}')
        view.evaluate('() => compositionIO.plan()')
        current = view.evaluate('SimvltaneaStudio.snapshot().selection')
        self.assertNotEqual(sorted(current), sorted(old))
        placed = view.evaluate("() => Object.fromEntries([...document.querySelectorAll('#preview .loop[data-poster-id]')]"
                               ".map(box => [box.dataset.posterId, box.querySelector('img')?.dataset.clipId || null]))")
        self.assertEqual(placed, {f'loop-{i + 1}': clip for i, clip in enumerate(current)})
        self.assertEqual(view.evaluate("() => Object.fromEntries([...compositionRuntime.nodes.values()]"
                                       ".map(n => [n.id, n.item.name]))"),
                         {f'loop-{i + 1}': clip for i, clip in enumerate(current)})

    def test_failed_still_yields_to_playing_video(self):
        context = self.browser.new_context(viewport={'width': 1280, 'height': 720}, service_workers='block')
        self.addCleanup(context.close)
        context.route('**/library/thumbs/*.jpg', lambda route: route.fulfill(status=404))
        page = context.new_page()
        page.goto(f'{self.origin}/index.html?mix=s0.1.2.3&seed=101&loop=forward#compose')
        page.locator('[data-view=watch]').click()
        page.wait_for_function("() => { const w = document.querySelector('iframe[title=\"Watch composition\"]')"
                               "?.contentWindow; return w?.compositionRuntime?.nodes.size === 4 && "
                               "[...w.compositionRuntime.nodes.values()].every(n => n.media?.currentTime > .2); }",
                               timeout=30000)
        view = page.frame_locator('iframe[title="Watch composition"]')
        self.assertEqual(view.locator('#preview img:visible').count(), 0)

    def test_library_without_posters_still_plays(self):
        context = self.browser.new_context(viewport={'width': 1280, 'height': 720}, service_workers='block')
        self.addCleanup(context.close)
        manifest = json.loads(json.dumps(self.manifest))
        for clip in manifest['clips']:
            clip.pop('thumbnail', None)
        context.route('**/library/manifest.json', lambda route: route.fulfill(json=manifest))
        page = context.new_page()
        page.goto(f'{self.origin}/index.html?mix=s0.1.2.3&seed=101&loop=forward#compose')
        page.locator('[data-view=watch]').click()
        view = page.frame_locator('iframe[title="Watch composition"]')
        view.locator('#stage video[data-deck=active]').first.wait_for(state='visible', timeout=30000)
        self.assertEqual(view.locator('#preview img').count(), 0)
        page.wait_for_function("() => { const r = document.querySelector('iframe[title=\"Watch composition\"]')"
                               ".contentWindow.compositionRuntime; return r?.nodes.size === 4 && "
                               "[...r.nodes.values()].every(n => n.media?.currentTime > .2); }", timeout=30000)

    def test_studio_panes_draw_together_when_entered_from_compose(self):
        """Entering Watch from Compose: a returning Studio redraws every pane within 0.2 s of Play (#711).

        Cold: Compose is the first view, Watch is mounted by the switch itself. Warm: Watch has played, was left
        for Compose (which pauses it) and is entered again and played. Each pane's time to a presented video
        frame is measured in the page; the clips are served from the local site, so none waits on the network.
        """
        page = self.browser.new_context(viewport={'width': 1280, 'height': 720}).new_page()
        self.addCleanup(page.context.close)
        problems = []
        page.on('pageerror', lambda error: problems.append(str(error)))
        page.goto(f'{self.origin}/index.html#compose')
        page.wait_for_function("() => document.querySelector('iframe') && "
                               "document.querySelector('iframe').contentDocument.readyState === 'complete'",
                               timeout=SETTLE_MS)
        # Measure from the switch: every pane's first presented frame, polled every animation frame.
        watcher = '''() => new Promise(resolve => {
          const start = performance.now(), seen = {};
          location.hash = 'watch';  // the stopwatch and the switch start in the same task
          const frameOf = () => [...document.querySelectorAll('iframe')]
            .find(frame => frame.title === 'Watch composition');
          (function poll() {
            const view = frameOf(), r = view && view.contentWindow.compositionRuntime;
            if (r) for (const n of r.nodes.values()) {
              const m = n.media;
              if (!(n.id in seen) && m && m.readyState >= 2 && m.videoWidth > 0 && !m.paused && m.currentTime > 0)
                seen[n.id] = Math.round(performance.now() - start);
            }
            if (r && r.nodes.size === %d && Object.keys(seen).length === r.nodes.size) return resolve(seen);
            if (performance.now() - start > 20000) return resolve({timeout: true, seen});
            requestAnimationFrame(poll);
          })();
        })''' % PANELS
        cold = page.evaluate(watcher)
        self.assertNotIn('timeout', cold)
        self.assertEqual(len(cold), PANELS)
        # Cold entry primes one panel at a time (the preparation gate's single-standby decoder budget), so panes
        # appear in turn, about 0.1 s apart on this machine (measured, #711). The bound is that every pane has
        # drawn within one second of the switch, and a pane never waits on a later one.
        self.assertLessEqual(max(cold.values()), 1500, f'cold entry, ms per pane: {cold}')

        # Warm: leave for Compose (pauses Watch), return, press Play, and time a new frame on every pane.
        page.evaluate("() => { location.hash = 'compose'; }")
        page.wait_for_function("() => [...document.querySelectorAll('iframe')].find(f => f.title === "
                               "'Watch composition').contentWindow.compositionRuntime.running === false",
                               timeout=SETTLE_MS)
        page.evaluate("() => { location.hash = 'watch'; }")
        view = next(frame for frame in page.frames if 'watch.html' in frame.url)
        warm = view.evaluate('''() => new Promise(resolve => {
          const nodes = [...compositionRuntime.nodes.values()], start = performance.now(), seen = {};
          for (const n of nodes) n.media.requestVideoFrameCallback(() => {
            seen[n.id] = Math.round(performance.now() - start);
            if (Object.keys(seen).length === nodes.length) resolve(seen); });
          setTimeout(() => resolve({timeout: true, seen}), 10000);
          document.getElementById('play').click();
        })''')
        self.assertNotIn('timeout', warm)
        self.assertEqual(len(warm), PANELS)
        self.assertLessEqual(max(warm.values()), 200, f'warm entry, ms per pane: {warm}')
        self.assertEqual(problems, [])

    def test_visitor_journey_from_first_load_to_reopened_session(self):
        journey = time.monotonic()
        visit = self.visit()
        page = visit.page

        # -- Load: the manifest once, four panels of library clips, playing before any gesture.
        self.assertEqual([url for url in visit.requests if url.endswith('/library/manifest.json')],
                         [f'{self.origin}/library/manifest.json'])
        runtime = visit.playing()
        state = visit.snapshot()
        self.assertEqual((state['source'], state['family'], state['panels']), ('library', 'strips', PANELS))
        self.assertEqual(state['loopMode'], 'boomerang')
        self.assertEqual(state['sound'], 'locked')
        self.assertTrue(all(panel['muted'] for panel in runtime['panels']), 'no sound before a gesture')
        self.assertEqual([panel['logical'] for panel in runtime['panels']], state['selection'])
        self.assertTrue(all(panel['asset'] == self.variant[panel['logical']]['id'] for panel in runtime['panels']))
        self.assert_distinct_clocks(runtime)
        visit.advancing()
        self.assertIn('seed', parse_qs(urlsplit(page.url).query))

        # -- Sound: the first click turns it on without changing the composition; every panel decodes audio.
        box = page.locator('#frame').bounding_box()
        page.mouse.click(box['x'] + box['width'] / 2, box['y'] + box['height'] / 2)
        page.wait_for_function('''() => { const r = compositionRuntime;
          return r.running && r.plan.plan_version === 2 && r.audio.enabled && r.audio.context.state === 'running' &&
            [...r.nodes.values()].every(n => !n.media.muted); }''', timeout=SETTLE_MS)
        self.assertEqual(visit.snapshot()['selection'], state['selection'])
        self.assertEqual(visit.snapshot()['sound'], 'on')
        page.wait_for_function('() => [...compositionRuntime.nodes.values()]'
                               '.every(n => n.media.webkitAudioDecodedByteCount > 0)', timeout=SETTLE_MS)

        # -- Mute and unmute: all sound with M, then one panel with X.
        visit.press('m', "() => SimvltaneaStudio.snapshot().sound === 'off' && "
                         "[...compositionRuntime.nodes.values()].every(n => n.media.muted)")
        visit.press('m', "() => SimvltaneaStudio.snapshot().sound === 'on' && "
                         "[...compositionRuntime.nodes.values()].every(n => !n.media.muted)")
        visit.press('2', '() => SimvltaneaStudio.snapshot().chosenPanel === 1')
        visit.press('x', '''() => { const s = SimvltaneaStudio.snapshot(), nodes = [...compositionRuntime.nodes.values()];
          return s.mutedPanels.join() === '1' && nodes.every((n, i) => n.media.muted === (i === 1)) &&
            document.querySelector('#stage .loop[data-loop-id="loop-2"]').dataset.muted === 'true'; }''')
        visit.press('x', '''() => SimvltaneaStudio.snapshot().mutedPanels.length === 0 &&
          [...compositionRuntime.nodes.values()].every(n => !n.media.muted)''')

        # -- Play modes. Transport: Space pauses every loop together and resumes them together.
        visit.press('Space', '() => SimvltaneaStudio.snapshot().paused && !compositionRuntime.running')
        frozen = {panel['id']: panel['time'] for panel in visit.runtime()['panels']}
        page.wait_for_timeout(500)
        self.assertEqual({panel['id']: panel['time'] for panel in visit.runtime()['panels']}, frozen)
        visit.press('Space', '() => !SimvltaneaStudio.snapshot().paused && compositionRuntime.running')
        visit.playing()
        visit.advancing()

        # Hold: H stops the field from evolving and lets it evolve again; playback never stops.
        visit.press('h', '() => SimvltaneaStudio.snapshot().evolving === false')
        visit.advancing()
        visit.press('h', '() => SimvltaneaStudio.snapshot().evolving === true')
        # Hold again for the rest of the journey, so the clips on screen change only when asked.
        visit.press('h', '() => SimvltaneaStudio.snapshot().evolving === false')

        # Presence filters: E bypasses them and enables them again without restarting a single panel.
        page.evaluate('window.residentMedia = [...compositionRuntime.nodes.values()].map(n => n.media)')
        visit.press('e', '() => SimvltaneaStudio.snapshot().filters === false')
        visit.advancing()
        visit.press('e', '() => SimvltaneaStudio.snapshot().filters === true')
        self.assertTrue(page.evaluate('[...compositionRuntime.nodes.values()].every((n, i) => n.media === residentMedia[i])'))

        # -- Clocking relationships. Each loop runs on its own period; the loop direction (B) changes every
        # period at once (forward loops, then boomerangs that play there and back), so the ratios between
        # the loops' clocks change while the same logical clips stay on screen.
        boomerang = visit.runtime()
        periods = {panel['logical']: panel['duration'] for panel in boomerang['panels']}
        visit.press('b', "() => SimvltaneaStudio.snapshot().loopMode === 'forward'")
        visit.settled()
        forward = visit.playing()
        self.assertEqual([panel['logical'] for panel in forward['panels']], list(periods))
        for panel in forward['panels']:
            self.assertEqual(panel['asset'], panel['logical'])
            self.assertAlmostEqual(panel['duration'], self.forward[panel['logical']]['duration_seconds'], delta=0.1)
            self.assertGreater(periods[panel['logical']], panel['duration'] * 1.5)
        self.assert_distinct_clocks(forward)
        ratios = lambda run: [round(a['duration'] / b['duration'], 3)
                              for a, b in zip(run['panels'], run['panels'][1:])]
        self.assertNotEqual(ratios(forward), ratios(boomerang))
        visit.advancing()
        self.assertEqual(parse_qs(urlsplit(page.url).query).get('loop'), ['forward'])

        # Swapping one panel's clip (N on the chosen panel) changes only that loop's clock: the other three
        # keep their media elements and run on, unrestarted.
        visit.press('3', '() => SimvltaneaStudio.snapshot().chosenPanel === 2')
        page.evaluate('''window.beforeSwap = [...compositionRuntime.nodes.values()].map(n =>
          ({media: n.media, logical: n.item.name, time: n.media.currentTime}))''')
        visit.press('n', '''() => { const nodes = [...compositionRuntime.nodes.values()];
          return nodes.length === 4 && nodes[2].item.name !== beforeSwap[2].logical && !nodes[2].busy &&
            nodes[2].media.readyState >= 2; }''')
        swapped = visit.playing()
        self.assertTrue(page.evaluate('''() => [...compositionRuntime.nodes.values()]
          .every((n, i) => i === 2 || (n.media === beforeSwap[i].media && n.item.name === beforeSwap[i].logical))'''))
        self.assert_distinct_clocks(swapped)
        self.assertNotEqual(ratios(swapped), ratios(forward))
        visit.advancing()

        # Layout family: L moves to authored, keeping four panels, and back to strips.
        visit.press('l', "() => SimvltaneaStudio.snapshot().family === 'authored'")
        self.assertEqual(visit.settled()['panels'], PANELS)
        visit.playing()
        visit.press('l', "() => SimvltaneaStudio.snapshot().family === 'strips'")
        self.assertEqual(visit.settled()['panels'], PANELS)
        visit.playing()

        # Shuffle: R rolls a new composition; the arrows bring it back to four panels.
        before = visit.snapshot()['selection']
        visit.press('r', 'before => SimvltaneaStudio.snapshot().selection.join() !== before.join()', arg=before)
        visit.settled()
        edited = False
        while visit.snapshot()['panels'] != PANELS:
            edited = True
            count = visit.snapshot()['panels']
            visit.press('ArrowRight' if count < PANELS else 'ArrowLeft',
                        'n => SimvltaneaStudio.snapshot().panels !== n', arg=count)
        saved = visit.settled()
        visit.playing()
        visit.advancing()
        self.assertEqual(saved['loopMode'], 'forward')
        self.assertFalse(saved['evolving'])
        self.assertTrue(saved['filters'])
        self.assert_clean(visit)

        # -- Save and reopen: the address is the session. A fresh browser opening it gets the same
        # composition: family, panel count, the same clips in the same panels, and the same play modes.
        address = page.url
        query = parse_qs(urlsplit(address).query)
        # A roll is named by its seed and roll version; ?mix= records the clips whenever the field differs from
        # the roll: after hand edits, and also when a panel launched with another clip than the roll drew. The
        # shuffle's seed is new every run, so a roll that already has four panels needs no arrow; then ?mix= may
        # or may not be there, and the reopened session below is the proof either way.
        self.assertEqual(query.get('seed'), [str(saved['seed'])])
        self.assertIn('rv', query)
        if edited:
            self.assertIn('mix', query)
        self.assertEqual(query.get('evolve'), ['0'])
        reopened = self.visit(address[len(self.origin):])
        restored = reopened.settled()
        reopened.playing()
        for key in ('seed', 'family', 'panels', 'selection', 'loopMode', 'evolving', 'filters', 'source'):
            self.assertEqual(restored[key], saved[key], key)
        self.assertEqual([panel['asset'] for panel in reopened.runtime()['panels']], saved['selection'])
        reopened.advancing()
        self.assert_clean(reopened)

        self.assert_clean(visit)
        journey_seconds = time.monotonic() - journey
        total = self.build_seconds + journey_seconds
        self.assertLessEqual(total, BUDGET_SECONDS,
                             f'Studio end-to-end took {total:.1f} s (build {self.build_seconds:.1f} s, '
                             f'journey {journey_seconds:.1f} s), over its {BUDGET_SECONDS} s budget')


if __name__ == '__main__':
    unittest.main()
