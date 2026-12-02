"""verify_live_studio drives a real, locally staged Studio site end to end.

It is run against a site built the same way the live site is (stage_studio plus a
validated public-demo library), so the check exercises the same code path it runs
against https://loop-compositor-studio.pages.dev/ without touching the network.
"""
from __future__ import annotations

import hashlib
import http.server
import json
import shutil
import tempfile
import threading
import unittest
from functools import partial
from pathlib import Path

from simvltanea import subprocess_retry as retry
from simvltanea.browser import stage_studio
from simvltanea.browser.silent_browser import silent_launch  # noqa: F401  (keeps the silent-browser contract importable)
from simvltanea.browser.test_browser_runtime import browser_executable  # noqa: F401
from tools.publishing.stage_library_site import stage_library_site
from tools.verification import verify_live_studio as live

FFMPEG = unittest.skipUnless(shutil.which('ffmpeg'), 'ffmpeg prerequisite')

# Four tiny clips with sound per panel; the unison starting point names pool indexes
# up to 139, so the library needs at least 140 clips for it to resolve.
CLIPS = tuple((round(0.4 + index * 0.02, 2), index * 37, 200 + index * 41) for index in range(140))
ROOT = Path(tempfile.mkdtemp(prefix='verify-live-studio-test-'))


class QuietHandler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


def make_library(folder: Path) -> Path:
    """Forward H.264/AAC clips with a manifest (simvltanea.public-demo/1), no capture metadata."""
    raw = folder / 'raw'
    library = folder / 'library'
    (library / 'clips').mkdir(parents=True)
    raw.mkdir()
    clips = []
    for number, (seconds, hue, tone) in enumerate(CLIPS):
        width, height = (128, 96) if number % 2 == 0 else (96, 128)
        source = raw / f'clip-{number}.mp4'
        retry.run([tool('ffmpeg'), '-v', 'error', '-y',
                   '-f', 'lavfi', '-i', f'testsrc2=size={width}x{height}:rate=30,hue=h={hue}',
                   '-f', 'lavfi', '-i', f'sine=frequency={tone}:sample_rate=44100', '-t', f'{seconds:.2f}',
                   '-c:v', 'libx264', '-preset', 'ultrafast', '-threads', '1', '-pix_fmt', 'yuv420p',
                   '-c:a', 'aac', '-ac', '1', '-b:a', '64k', '-shortest', '-map_metadata', '-1',
                   '-fflags', '+bitexact', '-flags', '+bitexact', '-movflags', '+faststart', str(source)],
                  check=True, timeout=60)
        data = source.read_bytes()
        clip_id = hashlib.sha256(data).hexdigest()[:12]
        (library / 'clips' / f'{clip_id}.mp4').write_bytes(data)
        clips.append({'id': clip_id, 'file': f'clips/{clip_id}.mp4', 'width': width, 'height': height,
                      'orientation': 'portrait' if height > width else 'landscape',
                      'duration_seconds': seconds, 'bytes': len(data),
                      'tags': {'keywords': ['test'], 'mood': ['calm'], 'shot': 'wide', 'palette': ['grey']},
                      'variants': {}})
    manifest = {'schema': 'simvltanea.public-demo/1', 'clips': clips}
    (library / 'manifest.json').write_text(json.dumps(manifest, indent=1) + '\n', encoding='utf-8')
    return library


def build_site(folder: Path) -> Path:
    studio = folder / 'studio'
    library = make_library(folder / 'library-src')
    stage_studio(studio)
    site = folder / 'site'
    stage_library_site(studio, library, site)
    return site


def tool(name: str) -> str:
    found = shutil.which(name)
    if not found:
        raise RuntimeError(f'{name} must be on PATH (no skip substituted)')
    return found


class StagedSite:
    def __init__(self):
        self.build = ROOT / 'build'
        if self.build.exists():
            shutil.rmtree(self.build)
        self.build.mkdir(parents=True)
        self.site = build_site(self.build)
        self.server = http.server.ThreadingHTTPServer(('127.0.0.1', 0),
                                                       partial(QuietHandler, directory=str(self.site)))
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.origin = f'http://127.0.0.1:{self.server.server_port}'

    def close(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=30)


class BrokenSite:
    """A page that never becomes a Studio: the check must fail."""
    def __init__(self):
        self.root = Path(tempfile.mkdtemp(prefix='broken-studio-'))
        (self.root / 'watch.html').write_text(
            '<!doctype html><title>broken</title><script>console.error("boom");</script>',
            encoding='utf-8')
        self.server = http.server.ThreadingHTTPServer(('127.0.0.1', 0),
                                                       partial(QuietHandler, directory=str(self.root)))
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.origin = f'http://127.0.0.1:{self.server.server_port}'

    def close(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=30)
        shutil.rmtree(self.root, ignore_errors=True)


class LiveStudioCheckTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.staged = StagedSite()
        cls.broken = BrokenSite()

    @classmethod
    def tearDownClass(cls):
        cls.staged.close()
        cls.broken.close()
        shutil.rmtree(ROOT, ignore_errors=True)

    def run_check(self, origin: str) -> int:
        return live.main(['--url', origin])

    @FFMPEG
    def test_live_studio_check_passes_against_staged_site(self):
        code = self.run_check(self.staged.origin)
        self.assertEqual(code, 0, 'the staged Studio should pass the live check')

    @FFMPEG
    def test_live_studio_check_fails_on_a_site_that_is_not_a_studio(self):
        code = self.run_check(self.broken.origin)
        self.assertNotEqual(code, 0, 'a non-Studio page should fail the live check')


if __name__ == '__main__':
    unittest.main()
