"""#227: the staged site, served with its own ``_headers``, still loads and plays with no CSP violation.

The Pages build (``build_studio_site``) stages a library of synthetic FFmpeg clips. A small local server
answers every request the way Cloudflare Pages does with that ``_headers`` file: each matching rule's
headers are sent, and a missing path gets ``404.html`` with status 404. Headless Chromium (launched
silent) then opens the Studio and the front door, waits for four panels to play, and fails on any
Content-Security-Policy violation, console error or page error.

Requires Python Playwright with a Chromium (``PORTVS_BROWSER_EXECUTABLE`` or one on PATH), FFmpeg and
ffprobe. Missing tools fail; nothing skips.
"""
from __future__ import annotations

import functools
import io
import hashlib
import http.server
import json
import shutil
import tempfile
import threading
import unittest
from pathlib import Path
from urllib.parse import unquote, urlsplit

from simvltanea import subprocess_retry as retry
from simvltanea.browser.silent_browser import silent_launch
from simvltanea.browser.test_browser_runtime import browser_executable
from tools.publishing import launch_files
from tools.publishing.build_studio_site import build_studio_site

PANELS = 4
SETTLE_MS = 60000
# (seconds, hue, palette): pairwise different lengths, so every loop runs on its own period.
CLIPS = tuple((round(1.0 + index * 0.35, 2), index * 45, palette)
              for index, palette in enumerate((['blue', 'gold'], ['red'], ['green', 'white'], ['teal'],
                                               ['pink', 'gray'], ['orange'], ['purple', 'black'], ['brown'])))
VIOLATIONS = '''
window.__cspViolations = [];
document.addEventListener('securitypolicyviolation', event => window.__cspViolations.push(
  `${event.violatedDirective} blocked ${event.blockedURI || 'inline'}`));
'''


def tool(name: str) -> str:
    found = shutil.which(name)
    if not found:
        raise RuntimeError(f'{name} must be on PATH for the launch-site browser suite (no skip substituted)')
    return found


def make_library(folder: Path) -> None:
    """Forward clips with a tone, named by digest, with palette tags for the share preview."""
    (folder / 'clips').mkdir(parents=True)
    raw = folder.parent / 'raw'
    raw.mkdir()
    clips = []
    for number, (seconds, hue, palette) in enumerate(CLIPS):
        width, height = (192, 144) if number % 2 == 0 else (144, 192)
        source = raw / f'clip-{number}.mp4'
        retry.run([tool('ffmpeg'), '-v', 'error', '-y',
                   '-f', 'lavfi', '-i', f'testsrc2=size={width}x{height}:rate=30,hue=h={hue}',
                   '-f', 'lavfi', '-i', f'sine=frequency={220 + number * 45}:sample_rate=48000',
                   '-t', f'{seconds:.2f}', '-c:v', 'libx264', '-preset', 'ultrafast', '-threads', '1',
                   '-pix_fmt', 'yuv420p', '-c:a', 'aac', '-ac', '1', '-b:a', '64k', '-shortest',
                   '-map_metadata', '-1', '-fflags', '+bitexact', '-flags', '+bitexact',
                   '-movflags', '+faststart', str(source)], check=True, timeout=120)
        data = source.read_bytes()
        clip_id = hashlib.sha256(data).hexdigest()[:12]
        (folder / 'clips' / f'{clip_id}.mp4').write_bytes(data)
        clips.append({'id': clip_id, 'file': f'clips/{clip_id}.mp4', 'width': width, 'height': height,
                      'orientation': 'portrait' if height > width else 'landscape',
                      'duration_seconds': seconds, 'bytes': len(data), 'tags': {'palette': palette}})
    manifest = {'schema': 'simvltanea.public-demo/1', 'clips': clips}
    (folder / 'manifest.json').write_text(json.dumps(manifest, indent=1) + '\n', encoding='utf-8')


class PagesHandler(http.server.SimpleHTTPRequestHandler):
    """Serve a staged site the way Pages does: ``_headers`` rules applied, ``404.html`` for missing paths."""

    rules: list = []

    def log_message(self, *args):
        pass

    def end_headers(self):
        path = unquote(urlsplit(self.path).path)
        for name, value in launch_files.headers_for(self.rules, path).items():
            self.send_header(name, value)
        super().end_headers()

    def send_head(self):
        path = Path(self.translate_path(self.path))
        if path.is_dir():
            path = path / 'index.html'
        if path.is_file() and path.name != launch_files.HEADERS_FILE:
            return super().send_head()
        body = (Path(self.directory) / launch_files.NOT_FOUND_FILE).read_bytes()
        self.send_response(404)
        self.send_header('Content-Type', 'text/html; charset=utf-8')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        return io.BytesIO(body)


class LaunchSiteBrowserTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from playwright.sync_api import sync_playwright
        cls.temp = Path(tempfile.mkdtemp(prefix='launch-site-browser-'))
        make_library(cls.temp / 'library')
        cls.site = cls.temp / 'site'
        build_studio_site(cls.site, library=cls.temp / 'library')
        rules = launch_files.parse_headers((cls.site / launch_files.HEADERS_FILE).read_text(encoding='utf-8'))
        handler = type('StagedPagesHandler', (PagesHandler,), {'rules': rules})
        cls.server = http.server.ThreadingHTTPServer(('127.0.0.1', 0),
                                                     functools.partial(handler, directory=str(cls.site)))
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.origin = f'http://127.0.0.1:{cls.server.server_port}'
        cls.pw = sync_playwright().start()
        cls.browser = silent_launch(cls.pw.chromium, executable_path=browser_executable(), headless=True,
                                    args=['--no-sandbox', '--disable-dev-shm-usage'])

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.pw.stop()
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join()
        shutil.rmtree(cls.temp, ignore_errors=True)

    def open(self, path: str):
        context = self.browser.new_context(viewport={'width': 1280, 'height': 720})
        self.addCleanup(context.close)
        context.add_init_script(VIOLATIONS)
        page = context.new_page()
        problems: list[str] = []
        page.on('console', lambda message: (message.type == 'error' or 'Content Security Policy' in message.text
                                            or 'Permissions-Policy' in message.text)
                and problems.append(f'console {message.type}: {message.text}'))
        page.on('pageerror', lambda error: problems.append(f'page error: {error}'))
        response = page.goto(self.origin + path)
        return page, response, problems

    def violations(self, page) -> list[str]:
        found = list(page.evaluate('window.__cspViolations'))
        for frame in page.frames[1:]:
            found += frame.evaluate('window.__cspViolations || []')
        return found

    def wait_playing(self, frame) -> None:
        frame.wait_for_function(
            '''count => { const r = window.compositionRuntime;
              return r && (r.error || (r.running && r.snapshot().compositionTime > 0.3 && r.nodes.size === count &&
                [...r.nodes.values()].every(n => !n.busy && n.media && n.media.readyState >= 2 && !n.media.paused))); }''',
            arg=PANELS, timeout=SETTLE_MS)
        self.assertIsNone(frame.evaluate('compositionRuntime.error ? String(compositionRuntime.error) : null'))
        frame.wait_for_function(
            '''() => [...compositionRuntime.nodes.values()].every(n => n.media.currentTime > 0.2)''',
            timeout=SETTLE_MS)

    def test_studio_plays_four_panels_under_the_header_policy(self):
        page, response, problems = self.open('/watch.html')
        headers = response.headers
        # The header is the page's own meta policy plus same-origin framing (#616), which a meta tag cannot carry.
        meta = launch_files.meta_policies((self.site / 'watch.html').read_text(encoding='utf-8'))[0]
        self.assertEqual(headers['content-security-policy'], meta.rstrip().rstrip(';') + "; frame-ancestors 'self'")
        self.assertEqual(headers['x-content-type-options'], 'nosniff')
        self.assertEqual(headers['referrer-policy'], 'no-referrer')
        self.assertIn('camera=()', headers['permissions-policy'])
        self.assertEqual(headers['cache-control'], launch_files.REVALIDATE_CACHE)
        self.wait_playing(page)
        panels = page.evaluate('[...compositionRuntime.nodes.values()].map(n => n.item.asset && n.item.asset.id)')
        self.assertEqual(len(panels), PANELS)
        self.assertEqual(len(set(panels)), PANELS)
        self.assertEqual(self.violations(page), [])
        self.assertEqual(problems, [])

    def test_front_door_frames_the_studio_without_violations(self):
        page, response, problems = self.open('/')
        self.assertIn("frame-src 'self'", response.headers['content-security-policy'])
        page.wait_for_function('() => document.querySelector("iframe")', timeout=SETTLE_MS)
        frame = next(frame for frame in page.frames if 'watch.html' in frame.url)
        frame.wait_for_load_state()
        frame.wait_for_function('() => window.compositionRuntime', timeout=SETTLE_MS)
        self.wait_playing(frame)
        # The front door hides Watch's own navigation links (.lab-link) without inline style.
        frame.wait_for_function(
            '() => { const links = [...document.querySelectorAll(".lab-link")];'
            ' return links.length > 0 && links.every(link => link.hidden); }',
            timeout=SETTLE_MS,
        )
        links = frame.locator('.lab-link')
        self.assertGreater(links.count(), 0)
        for index in range(links.count()):
            self.assertFalse(links.nth(index).is_visible())
        self.assertEqual(self.violations(page), [])
        self.assertEqual(problems, [])

    def test_clips_are_served_immutable(self):
        page, _, _ = self.open('/watch.html')
        clip = json.loads((self.site / 'library/manifest.json').read_text())['clips'][0]['file']
        response = page.request.get(f'{self.origin}/library/{clip}')
        self.assertEqual(response.status, 200)
        self.assertEqual(response.headers['cache-control'], launch_files.IMMUTABLE_CACHE)
        manifest = page.request.get(f'{self.origin}/library/manifest.json')
        self.assertEqual(manifest.headers['cache-control'], launch_files.REVALIDATE_CACHE)

    def test_a_wrong_path_gets_the_studio_404_page(self):
        page, response, problems = self.open('/no/such/composition')
        self.assertEqual(response.status, 404)
        self.assertEqual(page.title(), 'Page not found · SIMVLTANEA')
        page.get_by_role('link', name='Open the Studio').click()
        page.wait_for_url(self.origin + '/')
        self.assertEqual(self.violations(page), [])
        self.assertEqual([problem for problem in problems if 'status of 404' not in problem], [])

    def test_share_preview_is_served_as_an_image(self):
        page, _, _ = self.open('/watch.html')
        response = page.request.get(f'{self.origin}/share-preview.png')
        self.assertEqual(response.status, 200)
        self.assertEqual(response.headers['content-type'], 'image/png')
        self.assertEqual(response.body(), (self.site / 'share-preview.png').read_bytes())


if __name__ == '__main__':
    unittest.main()
