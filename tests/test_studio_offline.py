"""The Studio installed for offline use, driven in headless Chromium against a locally served build.

1. **Built-ins offline.** A staged Studio (no library) is opened once online, so its worker installs and
   keeps every Studio file under the cache its content names. Offline, a reload opens the Studio and the
   built-in loops play; the home-screen start page (``./``) opens too.
2. **A new deploy.** The served build changes (``watch.html`` and so the worker's cache name). Online, one
   reload serves the new page, and the old cache is deleted once the new worker activates.
3. **Library clips.** With a published library, the clips that played online are kept (and only those).
   Offline, a shuffle that needs a clip not kept on this device leaves it out with one plain line, and a
   reload plays only the kept clips.

The server answers with ``Cache-Control: no-cache``, as Pages does for every asset (``max-age=0,
must-revalidate``). Browsers launch through the silent helper; FFmpeg runs through ``subprocess_retry``
(inside ``make_library``). Missing tools fail; nothing skips.
"""
from __future__ import annotations

import functools
import http.server
import json
import os
import shutil
import tempfile
import threading
import time
import unittest
import urllib.request
from unittest.mock import patch
from pathlib import Path

from simvltanea.browser.browser_offline import CACHE_PREFIX, CLIP_CACHE, OFFLINE_FILES, offline_files, read_worker_build
from simvltanea.browser.browser_studio import stage_studio, studio_files
from simvltanea.browser.silent_browser import silent_launch
from simvltanea.browser.test_browser_runtime import browser_executable
from tests.test_studio_e2e import make_library
from tools.publishing.stage_library_site import stage_library_site
from playwright.sync_api import TimeoutError as PlaywrightTimeout

SETTLE_MS = 60000
# (seconds, hue, tone) as in test_studio_e2e: pairwise different lengths.
LIBRARY_CLIPS = tuple((round(1.0 + index * 0.15, 2), index * 15, 220 + index * 20) for index in range(24))
MARKER = '<!-- offline test: second build -->'


class NoCacheHandler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def send_head(self):
        # SimpleHTTPRequestHandler checks If-Modified-Since at 1-second mtime resolution with no ETag, so
        # overwriting sw.js in the same wall-clock second returns a false 304 Not Modified and hides the deploy.
        if 'If-Modified-Since' in self.headers:
            del self.headers['If-Modified-Since']
        return super().send_head()

    def end_headers(self):
        self.send_header('Cache-Control', 'no-cache')
        super().end_headers()


class PagesHandler(NoCacheHandler):
    """Cloudflare Pages' HTML handling: /name.html redirects (308) to /name, /index.html to /, and /name serves
    name.html."""
    redirected = 0

    def send_head(self):
        path = self.path.split('?', 1)[0]
        if path.endswith('.html'):
            type(self).redirected += 1
            target = path[:-len('index.html')] if path.endswith('/index.html') else path[:-len('.html')]
            self.send_response(308)
            self.send_header('Location', target or '/')
            self.send_header('Content-Length', '0')
            self.end_headers()
            return None
        if path != '/' and not path.endswith('/') and '.' not in path.rsplit('/', 1)[-1]:
            self.path = path + '.html'
        return super().send_head()


class HoldingHandler(NoCacheHandler):
    """Once armed, a worker's install fetch (it asks for a fresh copy, so carries Pragma: no-cache) waits until
    released, and any other request fails as the network would offline. The worker script itself is served."""
    armed = False
    release = threading.Event()
    held = 0

    def send_head(self):
        cls = type(self)
        if cls.armed and not self.headers.get('Service-Worker'):
            if 'no-cache' not in (self.headers.get('Pragma') or ''):
                self.close_connection = True
                return None
            cls.held += 1
            cls.release.wait(60)
        return super().send_head()


class LateWorkerHandler(NoCacheHandler):
    """The new worker script reaches the browser ``delay`` seconds late, so its install starts late."""
    delay = 0.0

    def send_head(self):
        if self.headers.get('Service-Worker'):
            time.sleep(type(self).delay)
        return super().send_head()


class StallingHandler(NoCacheHandler):
    """Clip requests can be left open: ``mode`` 'silent' sends the headers and a first byte, then nothing until
    released; 'slow' sends the whole clip in six pieces 0.8 s apart."""
    mode = None
    release = threading.Event()

    def do_GET(self):
        cls = type(self)
        path = Path(self.translate_path(self.path))
        if cls.mode is None or path.suffix != '.mp4' or not path.is_file():
            return super().do_GET()
        body = path.read_bytes()
        self.close_connection = True
        self.send_response(200)
        self.send_header('Content-Type', 'video/mp4')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        try:
            if cls.mode == 'silent':
                self.wfile.write(body[:1])
                self.wfile.flush()
                cls.release.wait(90)
                return
            step = len(body) // 6 + 1
            for at in range(0, len(body), step):
                self.wfile.write(body[at:at + step])
                self.wfile.flush()
                time.sleep(0.8)
        except OSError:
            pass  # the page gave the request up


def serve(directory: Path, handler=NoCacheHandler):
    server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), functools.partial(handler, directory=str(directory)))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, thread, f'http://127.0.0.1:{server.server_port}'


def second_build() -> dict[str, bytes]:
    """The staged Studio with one changed file, and its offline files derived again from that content."""
    files = {name: body for name, body in studio_files().items() if name not in OFFLINE_FILES}
    files['watch.html'] = files['watch.html'].replace(b'</body>', MARKER.encode() + b'\n</body>')
    return {**files, **offline_files(files)}


STUDIO_READY = ('() => window.SimvltaneaStudio && window.SimvltaneaStudio.snapshot && window.compositionRuntime && '
                'SimvltaneaStudio.snapshot().seed !== null')
PLAYING = '''() => { const r = compositionRuntime;
  return !r.error && r.running && r.snapshot().compositionTime > 0.3 && r.nodes.size > 0 &&
    [...r.nodes.values()].every(n => !n.busy && n.media && n.media.readyState >= 2 && !n.media.paused); }'''
WORKER_ACTIVE = 'async () => { const r = await navigator.serviceWorker.ready; return Boolean(r.active); }'
STUDIO_CACHES = f'''async () => (await caches.keys()).filter(name => name.startsWith({json.dumps(CACHE_PREFIX)}))'''
# Which step a deploy stopped at. The new cache is named as soon as an install starts, so two caches can mean an
# install still running, a worker that waits for the old one, or an activation that did not delete.
WORKER_STEP = '''async name => { const r = await navigator.serviceWorker.getRegistration();
  const cache = await caches.has(name) ? await caches.open(name) : null;
  return {installing: r?.installing?.state ?? null, waiting: r?.waiting?.state ?? null,
    active: r?.active?.state ?? null, controlled: Boolean(navigator.serviceWorker.controller),
    filesKept: cache ? (await cache.keys()).length : null}; }'''
# The three worker slots alone: cheap enough to read on every poll, so WORKER_STEP (which lists the new cache's
# keys) runs only when a slot changes and does not add cache traffic to the wait it is describing.
WORKER_STATES = '''async () => { const r = await navigator.serviceWorker.getRegistration();
  return [r?.installing?.state ?? null, r?.waiting?.state ?? null, r?.active?.state ?? null]; }'''
KEPT_CLIPS = f'''async () => (await (await caches.open({json.dumps(CLIP_CACHE)})).keys())
  .map(request => new URL(request.url).pathname.split('/').pop().replace('.mp4', '')).sort()'''
# The idle prefetch for the next shuffle has finished into the page (not into the device's clip cache).
PREFETCHED = '''() => { const l = SimvltaneaStudio.snapshot().library;
  return l.prefetch.length && !l.inflight.length && l.prefetch.every(id => l.cached.includes(id)); }'''


class StudioOfflineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from playwright.sync_api import sync_playwright
        cls.temp = tempfile.TemporaryDirectory(prefix='studio-offline-')
        cls.root = Path(cls.temp.name)
        cls.pw = sync_playwright().start()
        cls.browser = silent_launch(cls.pw.chromium, executable_path=browser_executable(), headless=True,
                                    args=['--no-sandbox', '--disable-dev-shm-usage'])

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.pw.stop()
        cls.temp.cleanup()

    def start(self, directory: Path, handler=NoCacheHandler) -> str:
        server, thread, origin = serve(directory, handler)

        def stop():
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)
        self.addCleanup(stop)
        return origin

    def context(self):
        context = self.browser.new_context(viewport={'width': 1280, 'height': 720}, accept_downloads=True)
        self.addCleanup(context.close)
        page = context.new_page()
        problems = []
        page.on('pageerror', lambda error: problems.append(f'page error: {error}'))
        return context, page, problems

    def studio_caches(self, page) -> list[str]:
        return page.evaluate(STUDIO_CACHES)

    @staticmethod
    def worker_history(page, cache: str, began: float, steps: list):
        """Return a probe that appends to ``steps`` each time a worker slot changes: seconds since ``began``, the
        slots, and how many files the new ``cache`` holds by then. A state shorter than the poll can be missed."""
        last = None

        def record():
            nonlocal last
            states = page.evaluate(WORKER_STATES)
            if states != last:
                last = states
                steps.append({'seconds': round(time.monotonic() - began, 1), **page.evaluate(WORKER_STEP, cache)})
        return record

    @staticmethod
    def until(page, script: str, want, arg=None, each=None, timeout_ms=SETTLE_MS):
        """Poll an async page function until it returns ``want`` (wait_for_function takes a promise as truthy).
        ``each`` is called before every poll."""
        deadline = time.monotonic() + timeout_ms / 1000
        while True:
            if each:
                each()
            got = page.evaluate(script, arg)
            if got == want or time.monotonic() > deadline:
                return got
            page.wait_for_timeout(100)

    def caches_after_deploy(self, page, second: str, each=None, start_ms=3 * SETTLE_MS, settle_ms=SETTLE_MS):
        """The Studio caches once the ``second`` build has replaced the first, or as they stand at the deadline.
        When the browser looks for a new worker is its own choice (once 60 s after the visit, #893), so that
        wait has its own budget; the time to replace the old cache starts when the new install does."""
        self.until(page, 'async name => caches.has(name)', True, arg=second, each=each, timeout_ms=start_ms)
        return self.until(page, STUDIO_CACHES, [second], each=each, timeout_ms=settle_ms)

    def deploy_over_first_build(self, folder: str, handler=NoCacheHandler):
        """A page under the first build's worker, then the second build written over it."""
        site = self.root / folder
        stage_studio(site)
        first = read_worker_build((site / 'sw.js').read_text(encoding='utf-8'))['cache']
        origin = self.start(site, handler)
        context, page, problems = self.context()
        page.goto(origin + '/watch.html')
        page.wait_for_function(STUDIO_READY, timeout=SETTLE_MS)
        self.assertTrue(page.evaluate(WORKER_ACTIVE))
        for name, body in second_build().items():
            (site / name).write_bytes(body)
        second = read_worker_build((site / 'sw.js').read_text(encoding='utf-8'))['cache']
        self.assertNotEqual(second, first)
        return site, origin, page, first, second

    def test_a_new_worker_the_browser_fetches_late_still_gets_the_full_time_to_replace_the_cache(self):
        LateWorkerHandler.delay = 0.0
        self.addCleanup(setattr, LateWorkerHandler, 'delay', 0.0)
        _, origin, page, _, second = self.deploy_over_first_build('late', LateWorkerHandler)
        LateWorkerHandler.delay = 12.0  # longer than the time allowed for the replacement below
        page.goto(origin + '/watch.html')
        page.wait_for_function(STUDIO_READY, timeout=SETTLE_MS)
        self.assertEqual(self.caches_after_deploy(page, second, settle_ms=10000), [second])

    def test_an_activation_that_keeps_the_old_cache_is_still_reported(self):
        site, origin, page, first, second = self.deploy_over_first_build('kept')
        worker = (site / 'sw.js').read_text(encoding='utf-8')
        deletion = '.map(name => caches.delete(name))'
        self.assertEqual(worker.count(deletion), 1)
        (site / 'sw.js').write_text(worker.replace(deletion, ''), encoding='utf-8')
        page.goto(origin + '/watch.html')
        page.wait_for_function(STUDIO_READY, timeout=SETTLE_MS)
        self.assertEqual(sorted(self.caches_after_deploy(page, second, settle_ms=5000)), sorted([first, second]))

    def test_built_in_loops_play_offline_and_a_new_deploy_replaces_the_cache(self):
        site = self.root / 'builtins'
        stage_studio(site)
        first = read_worker_build((site / 'sw.js').read_text(encoding='utf-8'))['cache']
        origin = self.start(site)
        context, page, problems = self.context()

        page.goto(origin + '/watch.html')
        page.wait_for_function(STUDIO_READY, timeout=SETTLE_MS)
        self.assertTrue(page.evaluate(WORKER_ACTIVE))
        self.assertEqual(self.studio_caches(page), [first])
        self.assertEqual(page.evaluate('SimvltaneaStudio.snapshot().source'), 'builtin')

        # Offline: the Studio opens from the cache and the built-in loops play.
        context.set_offline(True)
        page.reload()
        page.wait_for_function(STUDIO_READY, timeout=SETTLE_MS)
        page.wait_for_function(PLAYING, timeout=SETTLE_MS)
        self.assertEqual(page.evaluate('SimvltaneaStudio.snapshot().source'), 'builtin')
        self.assertFalse(page.evaluate('navigator.onLine'))
        # The home-screen start page opens offline too, with the Watch view inside it.
        page.goto(origin + '/')
        page.wait_for_selector('iframe[title="Watch composition"]', state='attached', timeout=SETTLE_MS)
        watch = page.frame_locator('iframe[title="Watch composition"]')
        self.assertEqual(watch.locator('h1').first.text_content(), 'SIMVLTANEA studio')

        # A new deploy: one file changes, so the worker names a new cache.
        for name, body in second_build().items():
            (site / name).write_bytes(body)
        second = read_worker_build((site / 'sw.js').read_text(encoding='utf-8'))['cache']
        self.assertNotEqual(second, first)

        context.set_offline(False)
        began, steps = time.monotonic(), []
        page.goto(origin + '/watch.html')
        page.wait_for_function(STUDIO_READY, timeout=SETTLE_MS)
        self.assertIn(MARKER, page.content(), 'the new build is served on the first online visit')
        kept = self.caches_after_deploy(page, second, each=self.worker_history(page, second, began, steps))
        if kept != [second]:
            self.fail(f'the old cache is deleted: {kept}; worker {page.evaluate(WORKER_STEP, second)}, '
                      f'{len(OFFLINE_FILES)} offline files and {len(studio_files())} Studio files in a build; '
                      f'worker changes, in seconds after the new deploy was opened: {steps}')

        # Offline again, the new build is the one kept.
        context.set_offline(True)
        page.reload()
        page.wait_for_function(STUDIO_READY, timeout=SETTLE_MS)
        self.assertIn(MARKER, page.content())
        page.wait_for_function(PLAYING, timeout=SETTLE_MS)
        self.assertEqual(problems, [])

    def test_the_old_build_answers_offline_while_the_next_installs_and_its_cache_goes_on_activation(self):
        """Two builds, one after the other (#827): while the second worker is installing, the first, still in
        control, answers an offline fetch from its own cache; only once the second has activated is the first
        build's cache deleted, and the new build then answers offline."""
        site = self.root / 'handoff'
        stage_studio(site)
        first = read_worker_build((site / 'sw.js').read_text(encoding='utf-8'))['cache']
        HoldingHandler.armed, HoldingHandler.held = False, 0
        HoldingHandler.release = threading.Event()
        self.addCleanup(HoldingHandler.release.set)
        origin = self.start(site, HoldingHandler)
        context, page, problems = self.context()

        page.goto(origin + '/watch.html')
        page.wait_for_function(STUDIO_READY, timeout=SETTLE_MS)
        self.assertTrue(page.evaluate(WORKER_ACTIVE))
        self.assertEqual(self.studio_caches(page), [first])
        page.reload()  # a controlled page, so the worker sees its fetches
        page.wait_for_function(STUDIO_READY, timeout=SETTLE_MS)
        self.assertTrue(page.evaluate('Boolean(navigator.serviceWorker.controller)'))

        for name, body in second_build().items():
            (site / name).write_bytes(body)
        second = read_worker_build((site / 'sw.js').read_text(encoding='utf-8'))['cache']
        self.assertNotEqual(second, first)

        # The second worker starts to install, and its files are held on the way.
        HoldingHandler.armed = True
        page.evaluate('async () => { (await navigator.serviceWorker.ready).update(); }')
        self.assertEqual(self.until(page, 'async () => { const r = await navigator.serviceWorker.ready;'
                                    " return Boolean(r.installing && r.installing.state === 'installing'); }", True),
                         True, 'the second worker is installing')
        deadline = time.monotonic() + SETTLE_MS / 1000
        while HoldingHandler.held == 0 and time.monotonic() < deadline:
            time.sleep(0.05)
        self.assertGreater(HoldingHandler.held, 0, 'the install is waiting for its files')

        # With the network down, the old worker answers from the cache of the build it holds.
        text = page.evaluate("async () => (await fetch('watch.html')).text()")
        self.assertNotIn(MARKER, text)
        self.assertIn('SIMVLTANEA studio', text)
        self.assertIn(first, self.studio_caches(page), 'the old cache is kept while the new build installs')

        # The new build arrives and takes over; the old cache goes only then.
        HoldingHandler.armed = False
        HoldingHandler.release.set()
        settled = ('async () => { const r = await navigator.serviceWorker.ready;'
                   ' const c = navigator.serviceWorker.controller;'
                   " return Boolean(c && c.state === 'activated' && !r.installing && !r.waiting && r.active === c); }")
        self.assertTrue(self.until(page, settled, True), 'the new worker took control and nothing is waiting')
        self.assertEqual(self.until(page, STUDIO_CACHES, [second]), [second], 'the old cache is deleted')
        context.set_offline(True)
        text = page.evaluate("async () => (await fetch('watch.html')).text()")
        self.assertIn(MARKER, text, 'offline, the new build answers')
        self.assertEqual(problems, [])

    def test_only_played_library_clips_are_kept_and_others_are_left_out_offline(self):
        folder = self.root / 'library-build'
        # More clips than a roll and its prefetched spares, so an offline shuffle soon needs one never fetched.
        with patch('tests.test_studio_e2e.CLIPS', LIBRARY_CLIPS):
            manifest = make_library(folder)
        stage_studio(folder / 'studio')
        site = folder / 'site'
        stage_library_site(folder / 'studio', folder / 'forward', site)
        origin = self.start(site)
        context, page, problems = self.context()

        page.goto(origin + '/watch.html')
        page.wait_for_function(STUDIO_READY, timeout=SETTLE_MS)
        page.wait_for_function(PLAYING, timeout=SETTLE_MS)
        self.assertEqual(page.evaluate('SimvltaneaStudio.snapshot().source'), 'library')
        self.assertTrue(page.evaluate(WORKER_ACTIVE))
        playing = sorted(page.evaluate('[...compositionRuntime.nodes.values()].map(n => n.item.name)'))
        # Let the idle prefetch for the next shuffle settle before the network goes away. A fetch cut off
        # mid-flight can stay pending rather than fail, and every shuffle that needs a clip would queue behind
        # it; the spares, once in the page, are the first offline shuffle's clips.
        page.wait_for_function(PREFETCHED, timeout=SETTLE_MS)
        # Only the clips that played: the spares prefetched for the next shuffle are not kept.
        kept = self.until(page, KEPT_CLIPS, playing)
        self.assertEqual(kept, playing)
        self.assertLess(len(kept), len(manifest['clips']))

        # Offline mid-session, shuffles soon need clips this device has not kept (the first may still play the
        # spares already fetched into the page): each is left out, said in one line.
        context.set_offline(True)
        page.wait_for_function('() => navigator.onLine === false', timeout=SETTLE_MS)
        notice = ("() => /^Offline: (a clip|[0-9]+ clips) not saved on this device (was|were) left out\\.$/"
                  ".test(document.querySelector('#toast').textContent)")
        for _ in range(len(manifest['clips'])):
            page.click('#shuffle')
            try:
                page.wait_for_function(notice, timeout=5000, polling=100)
                break
            except PlaywrightTimeout:
                continue
        self.assertTrue(page.evaluate(notice), 'an unkept clip is left out with the offline line; '
                        f'toast={page.locator("#toast").text_content()!r}, '
                        f'library={page.evaluate("SimvltaneaStudio.snapshot().library")}')

        # An offline reload offers only the kept clips.
        page.reload()
        page.wait_for_function(STUDIO_READY, timeout=SETTLE_MS)
        page.wait_for_function(PLAYING, timeout=SETTLE_MS)
        self.assertEqual(page.evaluate('SimvltaneaStudio.snapshot().source'), 'library')
        names = page.evaluate('[...compositionRuntime.nodes.values()].map(n => n.item.name)')
        self.assertTrue(set(names) <= set(kept), (names, kept))

        # ?mix names clips by their place in the published library, offline too (#272): a link made online
        # plays the same clips offline, and the address written offline names them the same way online.
        # (The Studio numbers a library's clips in the order of their ids.)
        published = sorted(clip['id'] for clip in json.loads((site / 'library' / 'manifest.json').read_text())['clips'])
        # (Spares already in the page may have played offline and been kept since: ask the device again.)
        kept_now = page.evaluate(KEPT_CLIPS)
        wanted = sorted(kept_now, key=published.index, reverse=True)[:2]
        mix = 's' + '.'.join(str(published.index(name)) for name in wanted)
        self.assertNotEqual(mix, 's0.1', 'the kept clips are not the first two published')
        page.goto(f'{origin}/watch.html?seed=5&evolve=0&mix={mix}')
        page.wait_for_function(STUDIO_READY, timeout=SETTLE_MS)
        page.wait_for_function(PLAYING, timeout=SETTLE_MS)
        self.assertEqual(page.evaluate('SimvltaneaStudio.snapshot().source'), 'library')
        shown = page.evaluate('(({panels, selection}) => ({panels, selection}))(SimvltaneaStudio.snapshot())')
        # The panels may be placed in another order; they are the two clips the link names.
        self.assertEqual((shown['panels'], sorted(shown['selection'])), (2, sorted(wanted)), page.url)
        self.assertEqual(page.evaluate("new URLSearchParams(location.search).get('mix')"), mix)

        # A composition file saved with those published clip indices reopens offline without being rejected
        # against the smaller cached subset (#334).
        page.wait_for_function('() => !SimvltaneaStudio.snapshot().busy', timeout=SETTLE_MS)
        page.keyboard.press('s')
        page.wait_for_function("() => document.querySelector('#compositions').open")
        with page.expect_download() as download_info:
            page.click('#cmp-download')
        saved_file = self.root / 'offline.simvltanea.json'
        saved_file.write_bytes(Path(download_info.value.path()).read_bytes())
        saved_record = json.loads(saved_file.read_text(encoding='utf-8'))
        self.assertEqual(saved_record['mix'], mix)
        page.goto(f'{origin}/watch.html?seed=1&evolve=0')
        page.wait_for_function(STUDIO_READY, timeout=SETTLE_MS)
        page.keyboard.press('s')
        page.wait_for_function("() => document.querySelector('#compositions').open")
        with page.expect_navigation():
            page.set_input_files('#cmp-file', str(saved_file))
        page.wait_for_function(STUDIO_READY, timeout=SETTLE_MS)
        page.wait_for_function(PLAYING, timeout=SETTLE_MS)
        reopened = page.evaluate('(({panels, selection}) => ({panels, selection}))(SimvltaneaStudio.snapshot())')
        self.assertEqual((reopened['panels'], sorted(reopened['selection'])), (2, sorted(wanted)), page.url)
        self.assertEqual(problems, [])

    def stalling_studio(self, stall_ms: int):
        """A published library on a server that can leave clips open, with the page's stall limit shortened."""
        folder = self.root / f'stall-{stall_ms}'
        with patch('tests.test_studio_e2e.CLIPS', LIBRARY_CLIPS):
            make_library(folder)
        stage_studio(folder / 'studio')
        site = folder / 'site'
        stage_library_site(folder / 'studio', folder / 'forward', site)
        limit = 'const STALL_MS = 20000;'
        holders = [p for p in site.rglob('*') if p.suffix in ('.js', '.html') and limit in p.read_text('utf-8')]
        self.assertTrue(holders, 'the staged Studio states its stall limit')
        for path in holders:
            path.write_text(path.read_text('utf-8').replace(limit, f'const STALL_MS = {stall_ms};'), 'utf-8')
        StallingHandler.mode = None
        StallingHandler.release = threading.Event()
        origin = self.start(site, StallingHandler)
        self.addCleanup(StallingHandler.release.set)
        context, page, problems = self.context()
        page.goto(origin + '/watch.html')
        page.wait_for_function(STUDIO_READY, timeout=SETTLE_MS)
        page.wait_for_function(PLAYING, timeout=SETTLE_MS)
        page.wait_for_function(PREFETCHED, timeout=SETTLE_MS)
        return context, page, problems

    def test_a_clip_left_open_when_the_network_drops_is_given_up(self):
        context, page, problems = self.stalling_studio(3000)
        # The next shuffle plays the spares already in the page; the one after is prefetched and left open.
        StallingHandler.mode = 'silent'
        page.click('#shuffle')
        page.wait_for_function('() => SimvltaneaStudio.snapshot().library.inflight.length > 0', timeout=SETTLE_MS)
        held = page.evaluate('SimvltaneaStudio.snapshot().library.inflight')
        context.set_offline(True)
        page.wait_for_function('() => navigator.onLine === false', timeout=SETTLE_MS)
        page.click('#shuffle')
        # Within the stall limit and a margin: the open requests are given up and the offline line appears.
        page.wait_for_function("() => /^Offline: (a clip|[0-9]+ clips) not saved on this device (was|were) left out"
                               "\\.$/.test(document.querySelector('#toast').textContent)", timeout=12000, polling=100)
        self.assertEqual(problems, [])

        # Back online, a clip given up this way is fetched again.
        StallingHandler.mode = None
        context.set_offline(False)
        page.wait_for_function('() => navigator.onLine === true', timeout=SETTLE_MS)
        for _ in range(40):
            page.click('#shuffle')
            page.wait_for_timeout(500)
            if set(held) & set(page.evaluate('SimvltaneaStudio.snapshot().library.cached')):
                break
        self.assertTrue(set(held) & set(page.evaluate('SimvltaneaStudio.snapshot().library.cached')), held)

    def test_a_clip_left_open_across_a_reconnection_is_not_dropped(self):
        context, page, problems = self.stalling_studio(4000)
        StallingHandler.mode = 'silent'
        page.click('#shuffle')
        page.wait_for_function('() => SimvltaneaStudio.snapshot().library.inflight.length > 0', timeout=SETTLE_MS)
        held = set(page.evaluate('SimvltaneaStudio.snapshot().library.inflight'))
        # The network drops and returns before the stall limit; the requests stay open.
        context.set_offline(True)
        page.wait_for_function('() => navigator.onLine === false', timeout=SETTLE_MS)
        context.set_offline(False)
        page.wait_for_function('() => navigator.onLine === true', timeout=SETTLE_MS)
        StallingHandler.mode = None
        page.wait_for_function('() => !SimvltaneaStudio.snapshot().library.inflight.length', timeout=SETTLE_MS)
        self.assertEqual(page.evaluate('SimvltaneaStudio.snapshot().library.broken'), 0, held)
        for _ in range(40):
            if held & set(page.evaluate('SimvltaneaStudio.snapshot().library.cached')):
                break
            page.click('#shuffle')
            page.wait_for_timeout(500)
        self.assertTrue(held & set(page.evaluate('SimvltaneaStudio.snapshot().library.cached')), held)
        self.assertEqual(problems, [])

    def test_a_slow_clip_that_keeps_arriving_is_not_cut_off(self):
        _, page, problems = self.stalling_studio(2000)
        StallingHandler.mode = 'slow'  # about 4.8 s a clip, never 2 s without bytes
        before = set(page.evaluate('SimvltaneaStudio.snapshot().library.cached'))
        page.click('#shuffle')
        page.wait_for_function('() => SimvltaneaStudio.snapshot().library.inflight.length > 0', timeout=SETTLE_MS)
        slow = page.evaluate('SimvltaneaStudio.snapshot().library.inflight')
        page.wait_for_function('() => !SimvltaneaStudio.snapshot().library.inflight.length', timeout=SETTLE_MS)
        cached = set(page.evaluate('SimvltaneaStudio.snapshot().library.cached'))
        self.assertTrue(set(slow) <= cached - before, (slow, sorted(cached - before)))
        self.assertNotIn('skipped', page.locator('#toast').text_content() or '')
        self.assertEqual(problems, [])

    def test_pages_style_html_redirects_still_install_the_worker(self):
        """Cloudflare Pages answers /watch.html with a redirect to /watch: the worker follows a same-site
        redirect, still checks every file's digest, and installs, and serves /watch offline (#272, #334)."""
        site = self.root / 'pages'
        stage_studio(site)
        build = read_worker_build((site / 'sw.js').read_text(encoding='utf-8'))
        origin = self.start(site, PagesHandler)
        context, page, problems = self.context()

        page.goto(origin + '/watch')
        page.wait_for_function(STUDIO_READY, timeout=SETTLE_MS)
        self.assertTrue(page.evaluate(WORKER_ACTIVE))
        self.assertEqual(self.studio_caches(page), [build['cache']])
        cached = page.evaluate(f'''async () => (await (await caches.open({json.dumps(build['cache'])})).keys())
          .map(request => new URL(request.url).pathname.slice(1)).sort()''')
        self.assertTrue(set(build['files']) <= set(cached), (build['files'], cached))
        self.assertIn('watch', cached)
        self.assertGreater(PagesHandler.redirected, 0, 'the server redirected .html requests')

        context.set_offline(True)
        page.reload()
        page.wait_for_function(STUDIO_READY, timeout=SETTLE_MS)
        page.wait_for_function(PLAYING, timeout=SETTLE_MS)
        self.assertEqual(problems, [])

    def test_no_cache_handler_serves_a_same_second_overwrite_instead_of_304(self):
        """A file rewritten within the same wall-clock second must return 200 with the new bytes even when
        the client revalidates with If-Modified-Since."""
        site = self.root / 'same-second'
        site.mkdir()
        target = site / 'sw.js'
        target.write_bytes(b'first-build')
        stamp = int(target.stat().st_mtime)
        os.utime(target, (stamp, stamp))
        origin = self.start(site)

        with urllib.request.urlopen(origin + '/sw.js') as first_resp:
            self.assertEqual(first_resp.status, 200)
            self.assertEqual(first_resp.read(), b'first-build')
            last_modified = first_resp.headers['Last-Modified']
        self.assertTrue(last_modified)

        # Overwrite with different bytes at the exact same integer-second mtime.
        target.write_bytes(b'second-build')
        os.utime(target, (stamp, stamp))
        req = urllib.request.Request(origin + '/sw.js', headers={'If-Modified-Since': last_modified})
        with urllib.request.urlopen(req) as second_resp:
            self.assertEqual(second_resp.status, 200)
            self.assertEqual(second_resp.read(), b'second-build')


if __name__ == '__main__':
    unittest.main()
