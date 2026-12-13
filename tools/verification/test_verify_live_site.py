"""verify_live_site mirrors what Pages serves and refuses capture metadata anywhere in it (#154)."""
from __future__ import annotations

import hashlib
import importlib.util
import json
import shutil
import struct
import tempfile
import threading
import unittest
from email.message import Message
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

from simvltanea import subprocess_retry as retry
from simvltanea.media_metadata import BITEXACT_ARGS, STRIP_METADATA_ARGS
from tools.verification import verify_live_site as live
from tools.verification.test_stage_library_site import tiny_jpeg

try:
    from simvltanea.browser import browser_executable
    browser_executable()
    HAS_BROWSER = True
except (ImportError, RuntimeError):
    HAS_BROWSER = False

FFMPEG = unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'), 'FFmpeg prerequisite')
ROOT = 'https://loop-compositor-studio.pages.dev/'
OLD_DEPLOYMENT = 'https://3d678bfa.loop-compositor-studio.pages.dev/'


def jpeg(*segments: bytes) -> bytes:
    body = b''.join(b'\xff' + marker + struct.pack('>H', len(payload) + 2) + payload for marker, payload in segments)
    return b'\xff\xd8' + body + b'\xff\xda\x00\x02' + b'\x00' * 16 + b'\xff\xd9'


def exif(gps: bool) -> bytes:
    """A little-endian EXIF block whose IFD0 holds one entry: a GPS IFD pointer, or an orientation."""
    tag = 0x8825 if gps else 0x0112
    ifd0 = struct.pack('<H', 1) + struct.pack('<HHII', tag, 4, 1, 26) + struct.pack('<I', 0)
    return b'Exif\x00\x00' + b'II*\x00' + struct.pack('<I', 8) + ifd0 + struct.pack('<H', 0)


def png(*chunks: tuple[bytes, bytes]) -> bytes:
    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack('>I', len(data)) + kind + data + b'\x00' * 4
    header = chunk(b'IHDR', struct.pack('>IIBBBBB', 1, 1, 8, 0, 0, 0, 0))
    return b'\x89PNG\r\n\x1a\n' + header + b''.join(chunk(k, d) for k, d in chunks) + chunk(b'IEND', b'')


class ParserTests(unittest.TestCase):
    def test_jpeg_with_gps_exif_is_named(self):
        self.assertEqual(live.jpeg_metadata(jpeg((b'\xe1', exif(gps=True)))), ['EXIF', 'GPS'])

    def test_jpeg_with_exif_but_no_gps_still_counts_as_exif(self):
        self.assertEqual(live.jpeg_metadata(jpeg((b'\xe1', exif(gps=False)))), ['EXIF'])

    def test_big_endian_gps_pointer_is_found(self):
        ifd0 = struct.pack('>H', 1) + struct.pack('>HHII', 0x8825, 4, 1, 26) + struct.pack('>I', 0)
        block = b'Exif\x00\x00MM\x00*' + struct.pack('>I', 8) + ifd0
        self.assertEqual(live.jpeg_metadata(jpeg((b'\xe1', block))), ['EXIF', 'GPS'])

    def test_xmp_and_iptc_are_named_and_a_plain_jpeg_is_clean(self):
        self.assertEqual(live.jpeg_metadata(jpeg((b'\xe1', b'http://ns.adobe.com/xap/1.0/\x00<x/>'),
                                                 (b'\xed', b'Photoshop 3.0\x00'))), ['XMP', 'IPTC'])
        self.assertEqual(live.jpeg_metadata(jpeg((b'\xe0', b'JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00'))), [])
        self.assertEqual(live.jpeg_metadata(b'GIF89a'), ['not a JPEG'])

    def test_png_text_and_exif_chunks_are_named(self):
        self.assertEqual(live.png_metadata(png((b'tEXt', b'Comment\x00hi'), (b'eXIf', b'MM'))), ['tEXt', 'eXIf'])
        self.assertEqual(live.png_metadata(png()), [])

    def test_only_the_live_host_and_its_deployments_are_followed(self):
        allowed = live.allowed_host(ROOT)
        self.assertTrue(allowed('loop-compositor-studio.pages.dev'))
        self.assertTrue(allowed('3d678bfa.loop-compositor-studio.pages.dev'))
        self.assertFalse(allowed('evil.loop-compositor-studio.pages.dev'))
        self.assertFalse(allowed('loop-compositor-studio.pages.dev.example.com'))
        self.assertFalse(allowed('github.com'))

    def test_mirror_paths_stay_inside_the_mirror(self):
        mirror = Path('/mirror')
        self.assertEqual(live.mirror_path(mirror, ROOT), mirror / 'pages' / 'loop-compositor-studio.pages.dev' / 'index.html')
        with self.assertRaises(live.LiveSiteError):
            live.mirror_path(mirror, ROOT + '%2e%2e/%2e%2e/escape')

    def test_text_scan_uses_the_public_site_lists(self):
        self.assertEqual(live.text_problems('const a = 1;'), [])
        self.assertTrue(live.text_problems('see /Users/someone/Pictures'))
        self.assertTrue(live.text_problems('{"source_uuid": "x"}'))

    def test_extensionless_deployment_urls_are_references(self):
        text = '{"url":"https://3d678bfa.loop-compositor-studio.pages.dev"}'
        self.assertIn(OLD_DEPLOYMENT, live.references(text, ROOT))


class FakeSite:
    def __init__(self):
        self.files: dict[str, bytes] = {}
        self.requests: list[str] = []

    def __call__(self, url: str) -> bytes | None:
        self.requests.append(url)
        return self.files.get(url)


class ProductionHeaderTests(unittest.TestCase):
    POLICY = "default-src 'self'"

    def setUp(self):
        self.clip = 'clips/0123456789ab.mp4'
        self.bodies = {
            ROOT: f'<!doctype html><meta http-equiv="Content-Security-Policy" content="{self.POLICY}">'.encode(),
            ROOT + 'iterations/preserved/': b'<!doctype html><title>Preserved</title>',
            ROOT + 'library/manifest.json': json.dumps({'clips': [{'file': self.clip}]}).encode(),
        }
        self.headers = {}
        security = {
            'X-Content-Type-Options': live.launch_files.NOSNIFF,
            'Referrer-Policy': live.launch_files.REFERRER_POLICY,
            'Permissions-Policy': live.launch_files.PERMISSIONS_POLICY,
        }
        for url in [ROOT, ROOT + 'iterations/preserved/',
                    *(ROOT + name for name in (*live.launch_files.OFFLINE_REVALIDATED,
                                                'library/manifest.json'))]:
            self.headers[url] = {**security, 'Cache-Control': live.launch_files.REVALIDATE_CACHE}
        self.headers[ROOT]['Content-Security-Policy'] = self.POLICY
        self.headers[ROOT + 'library/' + self.clip] = {
            **security, 'Cache-Control': live.launch_files.IMMUTABLE_CACHE}

    def get(self, url, *, read_body=True):
        message = Message()
        for name, value in self.headers[url].items():
            message[name] = value
        body = self.bodies.get(url, b'asset') if read_body else b''
        return 200, message, body, url

    def verify(self):
        return live.verify_production_headers(
            ROOT, [ROOT, ROOT + 'iterations/preserved/'], get=self.get)

    def test_valid_headers_and_a_historical_page_without_csp_pass(self):
        result = self.verify()
        self.assertTrue(result['clean'], result['problems'])
        historical = next(row for row in result['responses'] if 'preserved' in row['url'])
        self.assertNotIn('Content-Security-Policy', historical['headers'])

    def test_missing_combined_and_dangerously_weaker_headers_are_all_rejected(self):
        del self.headers[ROOT]['Referrer-Policy']
        self.headers[ROOT]['X-Content-Type-Options'] = 'nosniff, nosniff'
        self.headers[ROOT]['Permissions-Policy'] = 'camera=*'
        result = self.verify()
        root_problems = '\n'.join(problem for problem in result['problems'] if problem.startswith(ROOT + ':'))
        self.assertIn('Referrer-Policy', root_problems)
        self.assertIn('X-Content-Type-Options', root_problems)
        self.assertIn('Permissions-Policy', root_problems)
        self.assertNotIn('camera=*', root_problems)

    def test_duplicate_wire_header_is_rejected_without_echoing_its_value(self):
        original = self.get
        def duplicate(url, *, read_body=True):
            status, headers, body, final_url = original(url, read_body=read_body)
            if url == ROOT:
                headers['Referrer-Policy'] = live.launch_files.REFERRER_POLICY
            return status, headers, body, final_url
        result = live.verify_production_headers(ROOT, [ROOT], get=duplicate)
        self.assertTrue(any('Referrer-Policy' in problem for problem in result['problems']))
        self.assertFalse(any(live.launch_files.REFERRER_POLICY in problem for problem in result['problems']))

    def test_html_and_offline_files_must_revalidate_while_clip_is_immutable(self):
        self.headers[ROOT]['Cache-Control'] = live.launch_files.IMMUTABLE_CACHE
        self.headers[ROOT + live.launch_files.OFFLINE_REVALIDATED[0]]['Cache-Control'] = live.launch_files.IMMUTABLE_CACHE
        self.headers[ROOT + 'library/' + self.clip]['Cache-Control'] = live.launch_files.REVALIDATE_CACHE
        problems = '\n'.join(self.verify()['problems'])
        self.assertIn(f'{ROOT}: Cache-Control', problems)
        self.assertIn(f'{ROOT}{live.launch_files.OFFLINE_REVALIDATED[0]}: Cache-Control', problems)
        self.assertIn(f'{ROOT}library/{self.clip}: Cache-Control', problems)

    def test_response_csp_must_match_the_single_meta_policy(self):
        self.headers[ROOT]['Content-Security-Policy'] = "default-src *"
        self.assertTrue(any('Content-Security-Policy' in problem for problem in self.verify()['problems']))

    def test_multiple_meta_policies_are_rejected(self):
        self.bodies[ROOT] += (b'<meta http-equiv="Content-Security-Policy" '
                              b'content="default-src *">')
        del self.headers[ROOT]['Content-Security-Policy']
        result = self.verify()
        self.assertFalse(result['clean'])
        self.assertTrue(any('multiple Content-Security-Policy' in problem for problem in result['problems']))

    def test_manifest_must_select_a_content_addressed_clip(self):
        self.bodies[ROOT + 'library/manifest.json'] = json.dumps({'clips': []}).encode()
        result = self.verify()
        self.assertFalse(result['clean'])
        self.assertTrue(any('cannot select a content-addressed clip' in problem for problem in result['problems']))

    def test_large_clip_body_is_not_read_for_a_header_probe(self):
        large = b'x' * (live.MAX_HEADER_BODY_BYTES + 1)
        self.bodies[ROOT + 'library/' + self.clip] = large
        self.assertTrue(self.verify()['clean'])

    def test_cross_origin_redirect_destination_is_rejected(self):
        original = self.get
        def redirected(url, *, read_body=True):
            status, headers, body, final_url = original(url, read_body=read_body)
            if url == ROOT:
                final_url = 'https://example.invalid/'
            return status, headers, body, final_url
        with self.assertRaisesRegex(live.LiveSiteError, 'redirected outside'):
            live.verify_production_headers(ROOT, [ROOT], get=redirected)


@FFMPEG
class LiveSiteTests(unittest.TestCase):
    def setUp(self):
        self.temp = Path(tempfile.mkdtemp(prefix='live-site-'))
        self.addCleanup(shutil.rmtree, self.temp, True)
        self.site = FakeSite()
        clean = self.clip('clean.mp4', strip=True)
        self.clips = [self.add_clip(clean)]
        self.site.files[ROOT] = (b'<!doctype html><script src="shell.js"></script>'
                                 b'<a href="' + OLD_DEPLOYMENT.encode() + b'lab.html">old lab</a>'
                                 b'<a href="https://github.com/x">elsewhere</a>')
        self.site.files[ROOT + 'shell.js'] = b'fetch("library/manifest.json")'
        self.site.files[OLD_DEPLOYMENT + 'lab.html'] = b'<img src="stills/a.jpg"><img src="stills/b.png">'
        self.site.files[OLD_DEPLOYMENT + 'stills/a.jpg'] = jpeg((b'\xe0', b'JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00'))
        self.site.files[OLD_DEPLOYMENT + 'stills/b.png'] = png()
        self.publish_manifest()

    def clip(self, name: str, *, strip: bool) -> bytes:
        path = self.temp / name
        command = ['ffmpeg', '-v', 'error', '-y', '-f', 'lavfi', '-i', 'testsrc2=size=64x48:rate=15:duration=1',
                   '-c:v', 'libx264', '-preset', 'ultrafast', '-pix_fmt', 'yuv420p']
        if strip:
            command += [*STRIP_METADATA_ARGS, *BITEXACT_ARGS]
        else:
            command += ['-metadata', 'location=+40.7128-074.0060/', '-metadata', 'creation_time=2024-05-01T10:00:00Z']
        retry.run([*command, str(path)], check=True, capture_output=True)
        return path.read_bytes()

    def add_clip(self, data: bytes) -> dict:
        clip_id = hashlib.sha256(data).hexdigest()[:12]
        entry = {'id': clip_id, 'file': f'clips/{clip_id}.mp4', 'width': 64, 'height': 48,
                 'orientation': 'landscape', 'duration_seconds': 1.0, 'bytes': len(data),
                 'tags': {'keywords': ['test'], 'mood': ['calm'], 'shot': 'wide', 'palette': ['grey']}}
        self.site.files[ROOT + 'library/' + entry['file']] = data
        return entry

    def publish_manifest(self):
        document = {'schema': 'simvltanea.public-demo/1', 'clips': self.clips}
        self.site.files[ROOT + 'library/manifest.json'] = json.dumps(document).encode()

    def verify(self):
        return live.verify_live_site(ROOT, self.temp / 'mirror', jobs=2, get=self.site)

    def test_a_stripped_site_is_clean_and_old_deployments_are_scanned(self):
        result = self.verify()
        self.assertEqual(result['problems'], [])
        self.assertTrue(result['clean'])
        self.assertEqual(result['library']['files'], 1)
        self.assertEqual(result['library']['clips'], 1)
        self.assertEqual(result['pages']['hosts'], ['3d678bfa.loop-compositor-studio.pages.dev',
                                                    'loop-compositor-studio.pages.dev'])
        self.assertEqual(result['pages']['media'], 2)
        self.assertNotIn('https://github.com/x', self.site.requests)

    def test_gps_exif_in_an_old_deployment_still_is_refused(self):
        self.site.files[OLD_DEPLOYMENT + 'stills/a.jpg'] = jpeg((b'\xe1', exif(gps=True)))
        result = self.verify()
        self.assertFalse(result['clean'])
        self.assertIn(f'{OLD_DEPLOYMENT}stills/a.jpg: GPS', result['problems'])

    def test_a_library_clip_with_location_and_creation_time_is_refused(self):
        self.clips.append(self.add_clip(self.clip('tagged.mp4', strip=False)))
        self.publish_manifest()
        result = self.verify()
        self.assertFalse(result['clean'])
        joined = '\n'.join(result['problems'])
        self.assertIn('stage_library_site gate', joined)
        self.assertIn('tag creation_time', joined)
        self.assertIn('tag location', joined)

    def test_a_tagged_video_linked_from_a_page_is_refused(self):
        self.site.files[OLD_DEPLOYMENT + 'lab.html'] += b'<video src="motion/c.mp4"></video>'
        self.site.files[OLD_DEPLOYMENT + 'motion/c.mp4'] = self.clip('linked.mp4', strip=False)
        result = self.verify()
        self.assertIn(f'{OLD_DEPLOYMENT}motion/c.mp4: tag location', result['problems'])

    def test_the_pages_fallback_page_at_a_media_path_is_not_counted_as_media(self):
        self.site.files[OLD_DEPLOYMENT + 'lab.html'] += b'<video src="gone.webm"></video>'
        self.site.files[OLD_DEPLOYMENT + 'gone.webm'] = b'  <!DOCTYPE html><html><body>studio</body></html>'
        result = self.verify()
        self.assertTrue(result['clean'], result['problems'])
        self.assertEqual(result['pages']['media'], 2)
        self.assertEqual(result['pages']['not_served'], 1)

    def test_a_listed_clip_that_is_not_served_is_a_problem(self):
        del self.site.files[ROOT + 'library/' + self.clips[0]['file']]
        result = self.verify()
        self.assertEqual(result['library']['problems'], [f"{self.clips[0]['file']}: listed in the manifest but not served"])
        self.assertFalse(result['clean'])

    def thumbnail(self, served: bool = True) -> tuple[str, str]:
        """Serve (or omit) a thumbnail for clip 0; return (manifest path, digest)."""
        still = tiny_jpeg()
        clip_id = self.clips[0]['id']
        path = f'library/thumbs/{clip_id}.jpg'
        if served:
            self.site.files[ROOT + path] = still
        return f'thumbs/{clip_id}.jpg', hashlib.sha256(still).hexdigest()

    def test_a_listed_thumbnail_that_is_served_passes_cleanly(self):
        thumbnail, digest = self.thumbnail()
        self.clips[0]['thumbnail'] = thumbnail
        self.clips[0]['thumbnail_sha256'] = digest
        self.publish_manifest()
        result = self.verify()
        self.assertEqual(result['library']['problems'], [], result['library']['problems'])
        self.assertTrue(result['clean'], result['problems'])

    def test_a_listed_thumbnail_without_sha256_passes_cleanly(self):
        thumbnail, _digest = self.thumbnail()
        self.clips[0]['thumbnail'] = thumbnail
        self.publish_manifest()
        result = self.verify()
        self.assertEqual(result['library']['problems'], [], result['library']['problems'])
        self.assertTrue(result['clean'], result['problems'])

    def test_a_wrong_thumbnail_sha256_is_refused(self):
        thumbnail, _digest = self.thumbnail()
        self.clips[0]['thumbnail'] = thumbnail
        self.clips[0]['thumbnail_sha256'] = '0' * 64
        self.publish_manifest()
        result = self.verify()
        joined = '\n'.join(result['library']['problems'])
        self.assertIn('SHA-256 does not match its manifest entry', joined)
        self.assertFalse(result['clean'])

    def test_a_mirrored_thumbnail_without_sha256_is_not_downloaded_again(self):
        thumbnail, _digest = self.thumbnail()
        self.clips[0]['thumbnail'] = thumbnail
        self.publish_manifest()
        first = self.verify()
        self.assertEqual(first['library']['problems'], [])
        url = ROOT + 'library/' + thumbnail
        self.assertEqual(self.site.requests.count(url), 1)
        second = self.verify()
        self.assertEqual(second['library']['problems'], [])
        self.assertEqual(self.site.requests.count(url), 1, 'the mirrored thumbnail was fetched again')

    def test_a_mirrored_thumbnail_is_not_downloaded_again_and_skips_the_video_probe(self):
        thumbnail, digest = self.thumbnail()
        self.clips[0]['thumbnail'] = thumbnail
        self.clips[0]['thumbnail_sha256'] = digest
        self.publish_manifest()
        first = self.verify()
        self.assertEqual(first['library']['problems'], [])
        url = ROOT + 'library/' + thumbnail
        self.assertEqual(self.site.requests.count(url), 1)
        with mock.patch.object(live, 'video_metadata', wraps=live.video_metadata) as probe:
            second = self.verify()
        self.assertEqual(second['library']['problems'], [])
        self.assertEqual(self.site.requests.count(url), 1, 'the mirrored thumbnail was fetched again')
        probed = [call.args[0].name for call in probe.call_args_list]
        self.assertNotIn(Path(thumbnail).name, probed)
        self.assertIn(Path(self.clips[0]['file']).name, probed, 'the clip itself must still be probed')

    def test_a_listed_thumbnail_that_is_not_served_is_a_problem(self):
        thumbnail, digest = self.thumbnail(served=False)
        self.clips[0]['thumbnail'] = thumbnail
        self.clips[0]['thumbnail_sha256'] = digest
        self.publish_manifest()
        result = self.verify()
        self.assertIn(f'{thumbnail}: listed in the manifest but not served',
                      result['library']['problems'])
        self.assertFalse(result['clean'])

    def test_files_past_the_cap_are_reported_not_silently_dropped(self):
        result = live.verify_live_site(ROOT, self.temp / 'mirror', jobs=2, max_files=1, get=self.site)
        self.assertFalse(result['clean'])
        self.assertTrue(any('left unchecked past --max-files 1' in problem for problem in result['problems']))

    def test_a_rerun_revalidates_the_live_pages(self):
        self.verify()
        self.site.requests.clear()
        self.assertTrue(self.verify()['clean'])
        self.assertIn(ROOT, self.site.requests)
        self.site.files[ROOT] += b'<img src="new.jpg">'
        self.site.files[ROOT + 'new.jpg'] = jpeg((b'\xe1', exif(gps=True)))
        self.assertFalse(self.verify()['clean'])

    def test_private_text_in_the_manifest_is_refused(self):
        document = json.loads(self.site.files[ROOT + 'library/manifest.json'])
        document['clips'][0]['tags']['source_uuid'] = 'private'
        self.site.files[ROOT + 'library/manifest.json'] = json.dumps(document).encode()
        self.assertTrue(any("source_uuid" in p for p in self.verify()['problems']))

    def test_private_text_hidden_behind_json_escapes_is_refused(self):
        document = json.loads(self.site.files[ROOT + 'library/manifest.json'])
        document['clips'][0]['tags']['source_uuid'] = 'private'
        text = json.dumps(document).replace('source_uuid', 'source_\\u0075uid')
        self.assertNotIn('source_uuid', text)
        self.site.files[ROOT + 'library/manifest.json'] = text.encode()
        result = self.verify()
        self.assertFalse(result['clean'])
        self.assertTrue(any("source_uuid" in p for p in result['problems']), result['problems'])

    def test_an_unavailable_root_is_not_a_clean_verification(self):
        del self.site.files[ROOT]
        result = self.verify()
        self.assertFalse(result['clean'])
        self.assertTrue(any('root page was not served' in p for p in result['problems']))


class FetchTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix='live-fetch-'))
        self.addCleanup(shutil.rmtree, self.root, True)
        (self.root / 'page.html').write_bytes(b'hello')
        agents = self.agents = []

        class Handler(SimpleHTTPRequestHandler):
            def do_GET(self):
                agents.append(self.headers.get('User-Agent'))
                super().do_GET()

            def log_message(self, *args):
                pass

        self.server = ThreadingHTTPServer(('127.0.0.1', 0), partial(Handler, directory=str(self.root)))
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.base = f'http://127.0.0.1:{self.server.server_address[1]}/'

    def test_reads_a_file_with_the_build_user_agent_and_missing_is_none(self):
        self.assertEqual(live.fetch(self.base + 'page.html', attempts=1), b'hello')
        self.assertIsNone(live.fetch(self.base + 'absent.html', attempts=1))
        self.assertEqual(self.agents, [live.USER_AGENT, live.USER_AGENT])

    def test_an_unreachable_host_is_an_error_after_retries(self):
        self.server.shutdown()
        self.server.server_close()
        with self.assertRaises(live.LiveSiteError):
            live.fetch(self.base + 'page.html', attempts=2, timeout=1, pause=0)

    def test_main_writes_a_receipt_and_exits_by_result(self):
        (self.root / 'index.html').write_bytes(b'<img src="a.jpg">')
        (self.root / 'a.jpg').write_bytes(jpeg((b'\xe1', exif(gps=True))))
        receipt = self.root.parent / f'{self.root.name}-receipt.json'
        self.addCleanup(receipt.unlink, True)
        mirror = Path(tempfile.mkdtemp(prefix='live-mirror-'))
        self.addCleanup(shutil.rmtree, mirror, True)
        code = live.main(['--url', self.base, '--mirror', str(mirror), '--receipt', str(receipt), '--jobs', '1'])
        self.assertEqual(code, 1)
        document = json.loads(receipt.read_text())
        self.assertFalse(document['clean'])
        self.assertIn(f'{self.base}a.jpg: GPS', document['problems'])
        self.assertFalse(document['library']['present'])
        (self.root / 'a.jpg').write_bytes(jpeg())
        shutil.rmtree(mirror)
        self.assertEqual(live.main(['--url', self.base, '--mirror', str(mirror), '--jobs', '1']), 0)


class PagesTests(unittest.TestCase):
    """Public navigation and replay failures are release-blocking."""

    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix='live-pages-'))
        self.addCleanup(shutil.rmtree, self.root, True)
        (self.root / 'index.html').write_text(
            '<!doctype html><title>Home</title><a href="iterations.html">Iterations</a>', encoding='utf-8')
        (self.root / 'iterations.html').write_text(
            '<!doctype html><title>Versions</title><a href="iterations/replay/">Replay</a>', encoding='utf-8')
        replay = self.root / 'iterations' / 'replay'
        replay.mkdir(parents=True)
        (replay / 'index.html').write_text('<!doctype html><title>Replay</title>', encoding='utf-8')
        self.server = ThreadingHTTPServer(
            ('127.0.0.1', 0), partial(SimpleHTTPRequestHandler, directory=str(self.root)))
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.base = f'http://127.0.0.1:{self.server.server_address[1]}/'

    def test_a_planted_broken_link_fails(self):
        (self.root / 'index.html').write_text(
            '<!doctype html><title>Home</title><a href="missing.html">broken</a>', encoding='utf-8')
        result = live.verify_pages(self.base)
        self.assertFalse(result['clean'])
        self.assertTrue(any('missing.html: HTTP 404' in problem for problem in result['problems']))

    def test_a_planted_404_replay_fails(self):
        shutil.rmtree(self.root / 'iterations' / 'replay')
        result = live.verify_pages(self.base)
        self.assertFalse(result['clean'])
        self.assertTrue(any('iterations/replay/: HTTP 404' in problem for problem in result['problems']))

    def test_hash_view_routes_are_not_mistaken_for_missing_fragments(self):
        (self.root / 'index.html').write_text(
            '<!doctype html><title>Home</title><a href="#watch" data-view="watch">Watch</a>', encoding='utf-8')
        result = live.verify_pages(self.base)
        self.assertTrue(result['clean'], result['problems'])

    def test_page_assets_are_fetched_but_are_not_replays(self):
        (self.root / 'index.html').write_text(
            '<!doctype html><title>Home</title><script src="iterations/replay/runtime.js"></script>'
            '<link rel="stylesheet" href="iterations/replay/style.css">', encoding='utf-8')
        replay = self.root / 'iterations' / 'replay'
        (replay / 'runtime.js').write_text('window.loaded = true', encoding='utf-8')
        (replay / 'style.css').write_text('body {}', encoding='utf-8')
        result = live.verify_pages(self.base)
        urls = {row['url'] for row in result['pages']}
        self.assertIn(self.base + 'iterations/replay/runtime.js', urls)
        self.assertIn(self.base + 'iterations/replay/style.css', urls)
        self.assertEqual(result['replays'], [])
        self.assertTrue(result['clean'], result['problems'])

    def test_live_pages_uses_the_requested_url(self):
        requested = 'https://12345678.loop-compositor-studio.pages.dev/'
        clean = {'pages': [], 'problems': [], 'clean': True}
        with mock.patch.object(live, 'verify_pages', return_value=clean) as verify:
            self.assertEqual(live.main(['--pages', '--live', '--url', requested]), 0)
        verify.assert_called_once_with(requested, check_headers=True)

    def test_catalog_deployments_are_fetched_and_driven(self):
        pages = {
            self.base: (200, 'text/html',
                        f'<!doctype html><title>Home</title><a href="{OLD_DEPLOYMENT}">Old</a>'.encode()),
            OLD_DEPLOYMENT: (200, 'text/html', b'<!doctype html><title>Old</title>'),
        }
        with (mock.patch.object(live, '_page_fetch', side_effect=lambda url: pages[url]),
              mock.patch.object(live, '_browser_replays', return_value=[]) as browser):
            result = live.verify_pages(self.base)
        self.assertTrue(result['clean'], result['problems'])
        self.assertIn(OLD_DEPLOYMENT, {row['url'] for row in result['pages']})
        browser.assert_called_once_with(self.base, {OLD_DEPLOYMENT: False})

    @unittest.skipUnless(importlib.util.find_spec('playwright'), 'Playwright prerequisite')
    def test_missing_browser_is_reported_as_a_live_site_error(self):
        with mock.patch('simvltanea.browser.browser_executable', side_effect=RuntimeError('not installed')):
            with self.assertRaisesRegex(live.LiveSiteError, 'requires Chromium'):
                live._browser_replays(self.base, {self.base + 'iterations/replay/': False})

    @unittest.skipUnless(importlib.util.find_spec('playwright') and HAS_BROWSER, 'Playwright Chromium prerequisite')
    def test_a_planted_third_party_replay_request_fails(self):
        (self.root / 'iterations' / 'replay' / 'index.html').write_text(
            "<!doctype html><title>Replay</title><script>fetch('https://example.com/tracker').catch(()=>{})</script>",
            encoding='utf-8')
        result = live.verify_pages(self.base)
        self.assertFalse(result['clean'])
        self.assertTrue(any('third-party request: https://example.com/tracker' in problem
                            for problem in result['problems']), result['problems'])

    @unittest.skipUnless(importlib.util.find_spec('playwright') and HAS_BROWSER, 'Playwright Chromium prerequisite')
    def test_a_handled_replay_initialization_error_fails(self):
        (self.root / 'iterations' / 'replay' / 'index.html').write_text(
            "<!doctype html><title>Replay</title><script src='browser_runtime.js'></script>", encoding='utf-8')
        (self.root / 'iterations' / 'replay' / 'browser_runtime.js').write_text(
            "window.compositionRuntime={error:'bad media'}", encoding='utf-8')
        result = live.verify_pages(self.base)
        self.assertFalse(result['clean'])
        self.assertTrue(any('replay initialization failed: bad media' in problem
                            for problem in result['problems']), result['problems'])


if __name__ == '__main__':
    unittest.main()
