"""The Pages build publishes a pinned library and staged code, never repository files."""
from __future__ import annotations

import base64
import functools
import hashlib
from html import escape
import http.server
from html.parser import HTMLParser
import json
import os
import re
import shutil
from simvltanea import subprocess_retry as retry
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from simvltanea.browser import ENGINEERED_ITERATIONS, STUDIO_FILES, link_terms
from tools.publishing.launch_files import LAUNCH_FILES, pattern_matches


ROOT = Path(__file__).resolve().parents[2]


class QuietHandler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        # The public Pages source refuses urllib's default User-Agent (Cloudflare 1010).
        if self.headers.get('User-Agent', '').startswith('Python-urllib/'):
            self.send_error(403, 'Default Python User-Agent refused')
            return
        super().do_GET()


class BuildStudioSiteTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='studio-build-test-')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.library = self.root / 'source' / 'library'
        (self.library / 'clips').mkdir(parents=True)
        self.data = b'\x00\x00\x00\x18ftypisom' + b'public clip bytes'
        clip_id = hashlib.sha256(self.data).hexdigest()[:12]
        self.clip = {'id': clip_id, 'file': f'clips/{clip_id}.mp4', 'width': 480,
                     'height': 270, 'orientation': 'landscape', 'duration_seconds': 2,
                     'bytes': len(self.data), 'tags': {}}
        (self.library / self.clip['file']).write_bytes(self.data)
        self.clips = [self.clip]
        for index in (2, 3):
            body = self.data + str(index).encode()
            identity = hashlib.sha256(body).hexdigest()[:12]
            clip = dict(self.clip, id=identity, file=f'clips/{identity}.mp4', bytes=len(body))
            (self.library / clip['file']).write_bytes(body)
            self.clips.append(clip)
        self.document = {'schema': 'simvltanea.public-demo/1', 'clips': self.clips}
        self.write_manifest()
        # Neither unrelated source files nor repository archives belong in the output.
        (self.library / 'repository.zip').write_bytes(b'not public site content')
        handler = functools.partial(QuietHandler, directory=str(self.root / 'source'))
        self.server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.stop_server)
        self.url = f'http://127.0.0.1:{self.server.server_port}/library/'
        self.output = self.root / 'site'

    def stop_server(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)

    def write_manifest(self):
        self.manifest = json.dumps(self.document).encode()
        (self.library / 'manifest.json').write_bytes(self.manifest)
        self.pin = hashlib.sha256(self.manifest).hexdigest()

    def run_build(self, pin=None, extra=(), timeout=30, output=None):
        env = {**os.environ, 'PYTHONPATH': str(ROOT / 'src')}
        destination = output if output is not None else self.output
        return retry.run(
            [sys.executable, '-m', 'tools.publishing.build_studio_site',
             '--library-url', self.url, '--manifest-sha256', pin or self.pin,
             '--output', str(destination), *extra], cwd=ROOT, env=env,
            capture_output=True, text=True, timeout=max(timeout, 180),
        )

    @staticmethod
    def published_bytes(output: Path) -> dict[str, bytes]:
        return {path.relative_to(output).as_posix(): path.read_bytes()
                for path in output.rglob('*') if path.is_file()}

    def assert_refused(self, result, message):
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn(message, result.stderr)
        self.assertFalse(self.output.exists())

    def test_build_copies_only_staged_site_and_pinned_library(self):
        result = self.run_build()
        self.assertEqual(result.returncode, 0, result.stderr)
        files = {path.relative_to(self.output).as_posix()
                 for path in self.output.rglob('*') if path.is_file()}
        self.assertEqual({name for name in files if '/' not in name},
                         {*STUDIO_FILES, *LAUNCH_FILES, 'build.json', 'manifest.json'})
        self.assertEqual({name for name in files if name.startswith('library/')},
                         {'library/manifest.json', 'library/flash-traces.json'}   # these clips cannot be traced: empty index
                         | {'library/' + clip['file'] for clip in self.clips})
        unexpected = {name for name in files
                      if '/' in name and not name.startswith(('about/', 'story/', 'terms/', 'history/', 'not-recovered/', 'compare/', 'safety/', 'iterations-poster/', 'library/', 'iterations/', 'versions/', 'editions/', 'previews/', 'visual-proof/versions/', 'visual-proof/frames/', 'process/pictures/'))}
        self.assertEqual(unexpected, set())
        self.assertFalse(any(name.endswith(('.py', '.toml', '.zip')) for name in files))
        catalog = json.loads((self.output / 'engineered-iterations.json').read_text())
        self.assertEqual(len(catalog), len(ENGINEERED_ITERATIONS))
        for item in catalog:
            if item.get('url', '').startswith('iterations/'):
                self.assertIn(item['url'] + 'index.html', files)
            if item.get('url'):
                page_name = f'versions/{item["slug"]}/index.html'
                self.assertIn(page_name, files)
                page = (self.output / page_name).read_text(encoding='utf-8')
                self.assertIn(f'<p class="description">{link_terms(item["description"], "../../terms/")}</p>', page)
                self.assertIn(f'/tree/{item["revision"]}', page)
                self.assertIn(f'../../iterations.html#v-{item["slug"]}', page)
                expected_open = item['url'] if '://' in item['url'] else '../../' + item['url']
                self.assertIn(f'class="open-version" href="{expected_open}"', page)
        self.assert_version_page_links_resolve()
        self.assertEqual((self.output / 'library/manifest.json').read_bytes(), self.manifest)
        self.assertEqual((self.output / 'library' / self.clip['file']).read_bytes(), self.data)
        self.assertIn('3 library clips', result.stdout)

    def test_required_flash_traces_refuse_clips_that_cannot_be_traced(self):
        result = self.run_build(extra=('--flash-traces', 'required', '--ffmpeg', str(self.root / 'no-ffmpeg')))
        self.assert_refused(result, 'flash traces')

    def test_auto_flash_traces_without_ffmpeg_build_with_an_empty_index(self):
        from tools.media import flash_traces
        result = self.run_build(extra=('--flash-traces', 'auto', '--ffmpeg', str(self.root / 'no-ffmpeg')))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('built without flash traces', result.stderr)
        self.assertEqual(flash_traces.read_index(self.output / 'library')['clips'], {})
        self.assertFalse((self.output / 'library' / flash_traces.FOLDER).exists())

    @unittest.skipUnless(shutil.which('ffmpeg'), 'FFmpeg prerequisite')
    def test_flash_traces_are_written_beside_the_pinned_manifest_keyed_by_clip_digest(self):
        from tools.media import flash_traces
        for shade, clip in zip(('404040', '808080', 'c0c0c0'), self.clips):
            path = self.library / clip['file']
            retry.run(['ffmpeg', '-v', 'error', '-y', '-f', 'lavfi', '-i', f'color=c=0x{shade}:s=48x28:r=30:d=1',
                       '-c:v', 'libx264', '-pix_fmt', 'yuv420p', '-f', 'mp4', str(path)], check=True, timeout=60)
            body = path.read_bytes()
            clip.update(id=hashlib.sha256(body).hexdigest()[:12], bytes=len(body))
            clip['file'] = f"clips/{clip['id']}.mp4"
            path.rename(self.library / clip['file'])
        self.write_manifest()
        result = self.run_build(extra=('--flash-traces', 'required'), timeout=120)
        self.assertEqual(result.returncode, 0, result.stderr)
        library = self.output / 'library'
        self.assertEqual((library / 'manifest.json').read_bytes(), self.manifest)   # the pinned manifest is untouched
        index = flash_traces.read_index(library)
        self.assertEqual(set(index['clips']),
                         {hashlib.sha256((library / clip['file']).read_bytes()).hexdigest() for clip in self.clips})
        off = self.root / 'off'
        self.output = off
        result = self.run_build(extra=('--flash-traces', 'off'))
        self.assertEqual(result.returncode, 0, result.stderr)
        # Without traces the Studio still finds an index, empty, so every clip is measured as untraced.
        self.assertEqual(flash_traces.read_index(off / 'library')['clips'], {})
        self.assertFalse((off / 'library' / flash_traces.FOLDER).exists())

    def test_version_embed_snippets_resolve_and_only_replays_may_be_framed(self):
        """Every version supplies the constrained frame, while staged non-replay pages stay denied."""
        from tools.publishing.launch_files import headers_for, parse_headers

        result = self.run_build()
        self.assertEqual(result.returncode, 0, result.stderr)
        rules = parse_headers((self.output / '_headers').read_text(encoding='utf-8'))

        class EmbedCollector(HTMLParser):
            def __init__(self):
                super().__init__()
                self.in_snippet = False
                self.snippet = ''

            def handle_starttag(self, tag, attrs):
                attrs = dict(attrs)
                if tag == 'textarea' and attrs.get('class') == 'embed-code':
                    self.in_snippet = True

            def handle_endtag(self, tag):
                if tag == 'textarea':
                    self.in_snippet = False

            def handle_data(self, data):
                if self.in_snippet:
                    self.snippet += data

        for item in (entry for entry in ENGINEERED_ITERATIONS if entry.get('url')):
            page = self.output / 'versions' / item['slug'] / 'index.html'
            collector = EmbedCollector()
            collector.feed(page.read_text(encoding='utf-8'))
            snippet = collector.snippet
            self.assertIn('<iframe ', snippet, item['slug'])
            self.assertIn('sandbox="allow-scripts allow-same-origin"', snippet)
            self.assertIn('allow="autoplay; fullscreen"', snippet)
            self.assertIn('aspect-ratio:16/9', snippet)
            self.assertIn('<a href=', snippet)  # fallback content, not a second hand-kept URL
            self.assertIn(item['title'], snippet)
            self.assertIn(item['date'], snippet)
            self.assertIn(f'iterations.html#v-{item["slug"]}', snippet)
            self.assertIn('permanent catalog entry', snippet)
            self.assertNotIn(f'Open the {item["title"]} replay', snippet)
            match = re.search(r'<iframe src="([^"]+)"', snippet)
            self.assertIsNotNone(match, item['slug'])
            if not item['url'].startswith('http'):
                expected = 'https://loop-compositor-studio.pages.dev/' + item['url']
                self.assertEqual(match.group(1), expected)
                staged = self.output / item['url'] / 'index.html'
                self.assertTrue(staged.is_file(), item['url'])
                policy = headers_for(rules, '/' + item['url']).get('content-security-policy', '')
                self.assertIn('frame-ancestors *', policy)
                # A nested original must also be frameable, or the replay (and so the embed) is blank.
                originals = sorted((self.output / item['url'] / 'original').glob('*.html'))
                for original in originals:
                    request = '/' + original.relative_to(self.output).as_posix()
                    self.assertEqual(headers_for(rules, request).get('content-security-policy'),
                                     'frame-ancestors *', request)
        page_text = (self.output / 'versions' / next(entry for entry in ENGINEERED_ITERATIONS if entry.get('url'))['slug'] / 'index.html').read_text(encoding='utf-8')
        script = re.search(r'<script>(.*?)</script>', page_text, re.S).group(1)
        digest = base64.b64encode(hashlib.sha256(script.encode()).digest()).decode()
        self.assertIn(f"script-src 'sha256-{digest}'", page_text)
        self.assertNotIn("script-src 'unsafe-inline'", page_text)
        self.assertTrue(pattern_matches('/iterations/:slug/original/*', '/iterations/a/original/index.html'))
        self.assertFalse(pattern_matches('/iterations/:slug/original/*', '/iterations/a/index.html'))

        for request in ('/', '/watch.html', '/iterations.html', '/versions/authored-loops/'):
            policy = headers_for(rules, request).get('content-security-policy', '')
            self.assertIn("frame-ancestors 'self'", policy, request)

    def assert_version_page_links_resolve(self):
        """Every relative link on every built version page reaches a file in the built tree (and its fragment)."""
        class Collector(HTMLParser):
            def __init__(self):
                super().__init__()
                self.hrefs, self.ids = [], set()

            def handle_starttag(self, tag, attrs):
                attrs = dict(attrs)
                if attrs.get('href'):
                    self.hrefs.append(attrs['href'])
                if attrs.get('id'):
                    self.ids.add(attrs['id'])

        def parse(path):
            collector = Collector()
            collector.feed(path.read_text(encoding='utf-8'))
            return collector

        pages = sorted((self.output / 'versions').glob('*/index.html'))
        self.assertTrue(pages)
        for page in pages:
            self.assertNotIn('aria-current', page.read_text(encoding='utf-8'), page.name)  # no nav link is this page
            for href in parse(page).hrefs:
                if '://' in href:
                    continue
                target, _, fragment = href.partition('#')
                resolved = (page.parent / target).resolve() if target else page
                if resolved.is_dir():
                    resolved = resolved / 'index.html'
                self.assertTrue(resolved.is_file(), f'{page.relative_to(self.output)}: broken link {href}')
                self.assertTrue(resolved.is_relative_to(self.output.resolve()), href)
                if fragment and resolved.suffix == '.html':
                    self.assertIn(fragment, parse(resolved).ids,
                                  f'{page.relative_to(self.output)}: no anchor {href}')

    def test_a_broken_version_page_link_is_caught(self):
        result = self.run_build()
        self.assertEqual(result.returncode, 0, result.stderr)
        page = next((self.output / 'versions').glob('*/index.html'))
        page.write_text(page.read_text(encoding='utf-8').replace('../../watch.html', '../../gone.html'), encoding='utf-8')
        with self.assertRaises(AssertionError):
            self.assert_version_page_links_resolve()

    def test_a_missing_version_catalog_anchor_is_caught(self):
        result = self.run_build()
        self.assertEqual(result.returncode, 0, result.stderr)
        page = next((self.output / 'versions').glob('*/index.html'))
        anchor = f'id="v-{page.parent.name}"'
        catalog = self.output / 'iterations.html'
        catalog_text = catalog.read_text(encoding='utf-8')
        self.assertIn(anchor, catalog_text)
        catalog.write_text(catalog_text.replace(anchor, '', 1), encoding='utf-8')
        with self.assertRaises(AssertionError):
            self.assert_version_page_links_resolve()

    def test_build_record_names_the_source_commit(self):
        # check.html reads build.json and puts the commit in its receipt (issue 231).
        result = self.run_build()
        self.assertEqual(result.returncode, 0, result.stderr)
        head = retry.run(['git', 'rev-parse', 'HEAD'], cwd=ROOT, capture_output=True, text=True,
                         check=True, timeout=30).stdout.strip()
        self.assertEqual((self.output / 'build.json').read_bytes(), (json.dumps({'commit': head}) + '\n').encode())

    def test_two_builds_of_the_same_commit_are_byte_identical(self):
        first = self.root / 'site-one'
        second = self.root / 'site-two'
        for output in (first, second):
            result = self.run_build(output=output)
            self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.published_bytes(first), self.published_bytes(second))

    def test_built_site_manifest_matches_its_files(self):
        from tools.verification.verify_site_manifest import verify_site_manifest
        result = self.run_build()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(verify_site_manifest(self.output), [])
        manifest = json.loads((self.output / 'manifest.json').read_text(encoding='utf-8'))
        head = retry.run(['git', 'rev-parse', 'HEAD'], cwd=ROOT, capture_output=True, text=True,
                         check=True, timeout=30).stdout.strip()
        self.assertEqual(manifest['commit'], head)
        self.assertEqual(set(manifest['files']),
                         {name for name in self.published_bytes(self.output) if name != 'manifest.json'})

    def test_build_record_refuses_anything_but_a_full_commit(self):
        from tools.publishing.build_studio_site import build_record, LibrarySiteError
        self.assertEqual(build_record('a' * 40), b'{"commit": "' + b'a' * 40 + b'"}\n')
        for bad in ('HEAD', 'A' * 40, 'a' * 39, '', None):
            with self.assertRaises(LibrarySiteError):
                build_record(bad)
        env = {**os.environ, 'PYTHONPATH': str(ROOT / 'src')}
        refused = retry.run([sys.executable, '-m', 'tools.publishing.build_studio_site', '--library-url', self.url,
                             '--manifest-sha256', self.pin, '--output', str(self.output), '--commit', 'main'],
                            cwd=ROOT, env=env, capture_output=True, text=True, timeout=180)
        self.assert_refused(refused, 'full 40-character')

    def test_hosted_build_without_git_names_its_commit_from_the_environment(self):
        from subprocess import CompletedProcess
        from tools.publishing import build_studio_site as build
        no_git = CompletedProcess(['git'], 128, stdout='', stderr='fatal: not a git repository')
        with patch.object(build.retry, 'run', return_value=no_git):
            with patch.dict(os.environ, {'CF_PAGES_COMMIT_SHA': 'B' * 40, 'GITHUB_SHA': ''}):
                self.assertEqual(build.source_commit(), 'b' * 40)
            with patch.dict(os.environ, {'CF_PAGES_COMMIT_SHA': '', 'GITHUB_SHA': ''}):
                with self.assertRaisesRegex(build.LibrarySiteError, 'source commit could not be read'):
                    build.source_commit()

    def add_boomerang(self):
        data = b'public boomerang bytes'
        clip_id = hashlib.sha256(data).hexdigest()[:12]
        variant = {'id': clip_id, 'file': f'clips/{clip_id}.mp4',
                   'width': 480, 'height': 270, 'orientation': 'landscape',
                   'bytes': len(data), 'duration_seconds': 3.8, 'fps': 30,
                   'frame_count': 114, 'seam_offset_seconds': 1.9,
                   'has_audio': False, 'lufs_integrated': None, 'peak_dbfs': None,
                   'envelope_hz': 10, 'rms_envelope': [0] * 38}
        self.clip['variants'] = {'boomerang': variant}
        (self.library / variant['file']).write_bytes(data)
        self.write_manifest()
        return variant, data

    def test_remote_library_copies_validated_manifest_thumbnails(self):
        from tools.verification.test_stage_library_site import tiny_jpeg
        (self.library / 'thumbs').mkdir()
        self.clip['thumbnail'] = f"thumbs/{self.clip['id']}.jpg"
        still = tiny_jpeg()
        self.clip['thumbnail_sha256'] = hashlib.sha256(still).hexdigest()
        (self.library / self.clip['thumbnail']).write_bytes(still)
        self.write_manifest()
        result = self.run_build()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((self.output / 'library' / self.clip['thumbnail']).read_bytes(), still)

    def test_remote_library_rejects_a_damaged_thumbnail(self):
        (self.library / 'thumbs').mkdir()
        self.clip['thumbnail'] = f"thumbs/{self.clip['id']}.jpg"
        self.clip['thumbnail_sha256'] = hashlib.sha256(b'not a jpeg').hexdigest()
        (self.library / self.clip['thumbnail']).write_bytes(b'not a jpeg')
        self.write_manifest()
        self.assert_refused(self.run_build(), 'thumbnail')

    def test_remote_library_rejects_a_valid_thumbnail_that_is_not_the_pinned_one(self):
        from tools.verification.test_stage_library_site import tiny_jpeg, segment
        (self.library / 'thumbs').mkdir()
        self.clip['thumbnail'] = f"thumbs/{self.clip['id']}.jpg"
        self.clip['thumbnail_sha256'] = hashlib.sha256(tiny_jpeg()).hexdigest()
        (self.library / self.clip['thumbnail']).write_bytes(tiny_jpeg(extra=segment(0xFE, b'swapped still')))
        self.write_manifest()
        self.assert_refused(self.run_build(), 'thumbnail SHA-256')

    def test_remote_library_refuses_a_thumbnail_the_manifest_does_not_pin(self):
        from tools.verification.test_stage_library_site import tiny_jpeg
        (self.library / 'thumbs').mkdir()
        self.clip['thumbnail'] = f"thumbs/{self.clip['id']}.jpg"
        (self.library / self.clip['thumbnail']).write_bytes(tiny_jpeg())
        self.write_manifest()
        self.assert_refused(self.run_build(), 'thumbnail_sha256')

    def test_downloads_manifest_listed_variants_and_checks_their_hashes(self):
        variant, data = self.add_boomerang()
        result = self.run_build()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((self.output / 'library' / variant['file']).read_bytes(), data)
        self.assertFalse((self.output / 'library/repository.zip').exists())

    def test_variant_file_size_limit_is_enforced_before_publication(self):
        variant, _data = self.add_boomerang()
        variant['bytes'] = 25 * 1024 * 1024 + 1
        self.write_manifest()
        self.assert_refused(self.run_build(), '25 MiB')

    def test_variant_corruption_refuses_publication(self):
        variant, data = self.add_boomerang()
        (self.library / variant['file']).write_bytes(data[:-1] + b'x')
        self.assert_refused(self.run_build(), 'does not match its manifest id')

    def test_builds_an_admitted_local_library_without_remote_downloads(self):
        variant, data = self.add_boomerang()
        (self.library / 'repository.zip').unlink()
        result = retry.run(
            [sys.executable, '-m', 'tools.publishing.build_studio_site',
             '--library', str(self.library), '--output', str(self.output)],
            cwd=ROOT, capture_output=True, text=True, timeout=180)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((self.output / 'library' / variant['file']).read_bytes(), data)

    def test_manifest_change_refuses_publication(self):
        self.assert_refused(self.run_build(pin='0' * 64), 'manifest SHA-256')

    def test_clip_change_refuses_publication(self):
        (self.library / self.clip['file']).write_bytes(self.data[:-1] + b'x')
        self.assert_refused(self.run_build(), 'does not match its manifest id')

    def test_missing_clip_refuses_publication(self):
        (self.library / self.clip['file']).unlink()
        self.assert_refused(self.run_build(), '404')

    def test_truncated_clip_refuses_publication(self):
        (self.library / self.clip['file']).write_bytes(self.data[:-1])
        self.assert_refused(self.run_build(), 'size')

    def test_pages_file_size_limit_is_enforced_before_publication(self):
        self.clip['bytes'] = 25 * 1024 * 1024 + 1
        self.write_manifest()
        self.assert_refused(self.run_build(), '25 MiB')

    def test_invalid_manifest_cannot_fetch_outside_the_library(self):
        self.clip['file'] = '../repository.zip'
        self.write_manifest()
        self.assert_refused(self.run_build(), 'clips/<id>.mp4')

    def test_existing_content_is_preserved(self):
        self.output.mkdir()
        (self.output / 'keep.txt').write_text('preserve me')
        result = self.run_build()
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertEqual((self.output / 'keep.txt').read_text(), 'preserve me')
        self.assertEqual(list(self.output.iterdir()), [self.output / 'keep.txt'])

    def test_failed_historical_build_does_not_publish_a_partial_site(self):
        from tools.publishing.build_studio_site import build_studio_site
        (self.library / 'repository.zip').unlink()
        with patch('tools.publishing.build_studio_site.historical_replay_files',
                   side_effect=ValueError('historical source verification failed')):
            with self.assertRaisesRegex(ValueError, 'historical source'):
                build_studio_site(self.output, library=self.library)
        self.assertFalse(self.output.exists())

    def test_failed_final_staging_preserves_an_empty_output_directory(self):
        from tools.publishing.build_studio_site import build_studio_site
        (self.library / 'repository.zip').unlink()
        self.output.mkdir()
        def fail_after_partial_copy(studio, library, release):
            release.mkdir()
            (release / 'index.html').write_text('incomplete')
            raise OSError('simulated disk failure')
        with patch('tools.publishing.build_studio_site.stage_library_site', side_effect=fail_after_partial_copy):
            with self.assertRaisesRegex(OSError, 'disk failure'):
                build_studio_site(self.output, library=self.library)
        self.assertTrue(self.output.is_dir())
        self.assertEqual(list(self.output.iterdir()), [])

    def test_built_site_carries_an_offline_worker_bound_to_its_content(self):
        from simvltanea.browser import check_offline_site
        from tools.publishing.build_studio_site import build_studio_site
        (self.library / 'repository.zip').unlink()
        build_studio_site(self.output, library=self.library)
        self.assertEqual(check_offline_site(self.output), [])
        from tools.publishing.launch_files import REVALIDATE_CACHE, headers_for, parse_headers
        rules = parse_headers((self.output / '_headers').read_text(encoding='utf-8'))
        for path in ('/sw.js', '/offline.js', '/manifest.webmanifest', '/watch.html'):
            self.assertEqual(headers_for(rules, path).get('cache-control'), REVALIDATE_CACHE, path)
        for name in ('manifest.webmanifest', 'sw.js', 'offline.js', 'apple-touch-icon.png',
                     'icon-192.png', 'icon-512.png'):
            self.assertTrue((self.output / name).is_file(), name)

    def test_worker_whose_cache_name_does_not_match_the_build_refuses_publication(self):
        from simvltanea.browser import stage_studio
        from tools.publishing.build_studio_site import build_studio_site
        (self.library / 'repository.zip').unlink()

        def stale_worker(output):
            stage_studio(output)
            worker = output / 'sw.js'
            source = worker.read_text(encoding='utf-8')
            worker.write_text(re.sub(r'simvltanea-studio-[0-9a-f]{16}', 'simvltanea-studio-' + '0' * 16, source),
                              encoding='utf-8')
        with patch('tools.publishing.build_studio_site.stage_studio', side_effect=stale_worker):
            with self.assertRaisesRegex(ValueError, 'offline worker does not match this build'):
                build_studio_site(self.output, library=self.library)
        self.assertFalse(self.output.exists())


if __name__ == '__main__':
    unittest.main()
