#!/usr/bin/env python3
"""Mirror the live public demo and refuse it if any served file carries capture metadata.

The pre-deploy gates (stage_library_site, verify_public_site) check what a build is about
to publish. This checks what Pages is actually serving, including the older immutable
deployments the live pages still link to, which no later build rewrites (#154).

It downloads, it never uploads or deploys. Files already mirrored with the right content
are kept, so an interrupted run resumes.
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import re
import struct
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from html.parser import HTMLParser
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
from typing import Any, Callable
from urllib.error import HTTPError, URLError
from urllib.parse import unquote, urldefrag, urljoin, urlparse
from urllib.request import Request, urlopen

from tools.publishing import launch_files
from tools.publishing.stage_library_site import (FORBIDDEN_METADATA, MOOV_ONLY_METADATA, LibrarySiteError,
                                                 _moov_payload, check_library, manifest_assets, validate_manifest)
from tools.verification.verify_public_site import FORBIDDEN_TEXT, PRIVATE_PATH_PATTERNS, private_media_tags

LIVE_URL = 'https://loop-compositor-studio.pages.dev/'
USER_AGENT = 'simvltanea-pages-build/1'  # the public library rejects Python-urllib (Cloudflare 1010)
MAX_DOWNLOAD_BYTES = 25 * 1024 * 1024  # Pages serves nothing larger
MAX_HEADER_BODY_BYTES = 2 * 1024 * 1024
HEADER_TIMEOUT = 30.0
TEXT_SUFFIXES = {'', '.html', '.htm', '.js', '.mjs', '.json', '.css', '.txt', '.md', '.webmanifest', '.svg'}
JPEG_SUFFIXES = {'.jpg', '.jpeg'}
PNG_SUFFIXES = {'.png'}
VIDEO_SUFFIXES = {'.mp4', '.m4v', '.mov', '.m4a', '.webm'}
OTHER_MEDIA_SUFFIXES = {'.webp', '.gif', '.avif', '.heic', '.heif', '.ico'}
REFERENCE_PATTERNS = (
    re.compile(r'''(?:src|href|poster|data-src)\s*=\s*["']([^"'#<>]+)'''),
    re.compile(r'''["'`]([^"'`\s<>(){}]+?\.(?:html|js|mjs|json|css|jpe?g|png|webp|gif|avif|heic|mp4|m4v|mov|m4a|webm|svg))["'`]'''),
    re.compile(r'''url\(\s*["']?([^"')\s]+)'''),
    # iterations.json exposes immutable deployment roots as JSON values.  They have no
    # extension and are turned into links by browser_shell.py at run time.
    re.compile(r'''["']url["']\s*:\s*["'](https?://[0-9a-f]{8}\.[^/"']+/?)["']'''),
)


def html_fallback(data: bytes) -> bool:
    """Pages answers a missing path with 200 and the root page, so a media URL can return HTML."""
    head = data[:64].lstrip().lower()
    return head.startswith((b'<!doctype html', b'<html'))


class LiveSiteError(RuntimeError):
    """The live site could not be mirrored."""


class PageDocument(HTMLParser):
    """The navigation facts needed by the public-pages check."""

    def __init__(self) -> None:
        super().__init__()
        self.links: list[str] = []
        self.assets: list[str] = []
        self.fragments: set[str] = set()
        self.view_routes: set[str] = set()
        self.title_parts: list[str] = []
        self.in_title = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = dict(attrs)
        if tag == 'a' and values.get('href'):
            self.links.append(values['href'] or '')
            if values.get('data-view'):
                self.view_routes.add(values['data-view'] or '')
        if tag == 'script' and values.get('src'):
            self.assets.append(values['src'] or '')
        if tag == 'link' and values.get('href'):
            self.assets.append(values['href'] or '')
        if values.get('id'):
            self.fragments.add(values['id'] or '')
        if tag == 'a' and values.get('name'):
            self.fragments.add(values['name'] or '')
        if tag == 'title':
            self.in_title = True

    def handle_endtag(self, tag: str) -> None:
        if tag == 'title':
            self.in_title = False

    def handle_data(self, data: str) -> None:
        if self.in_title:
            self.title_parts.append(data)

    @property
    def title(self) -> str:
        return ''.join(self.title_parts).strip()


def allowed_host(root: str) -> Callable[[str], bool]:
    """The live host and its immutable `<8 hex>.` deployment hosts, nothing else."""
    host = urlparse(root).netloc
    deployment = re.compile(r'[0-9a-f]{8}\.' + re.escape(host))
    return lambda netloc: netloc == host or bool(deployment.fullmatch(netloc))


def fetch(url: str, *, attempts: int = 6, timeout: float = 120.0, pause: float = 2.0) -> bytes | None:
    """Read one public URL; None for a missing file, LiveSiteError after repeated network failure."""
    error: Exception | None = None
    for attempt in range(attempts):
        try:
            with urlopen(Request(url, headers={'User-Agent': USER_AGENT}), timeout=timeout) as response:
                data = response.read(MAX_DOWNLOAD_BYTES + 1)
            if len(data) > MAX_DOWNLOAD_BYTES:
                raise LiveSiteError(f'{url}: larger than the Pages 25 MiB file limit')
            return data
        except HTTPError as failure:
            if failure.code in (403, 404, 410):
                return None
            error = failure
        except (URLError, TimeoutError, ConnectionError, OSError) as failure:
            error = failure
        if attempt + 1 < attempts:
            time.sleep(min(30.0, pause * 2 ** attempt))
    raise LiveSiteError(f'{url}: {error}')


def mirror_path(mirror: Path, url: str) -> Path:
    """Where a URL is kept in the mirror; refuses anything that would leave it."""
    parsed = urlparse(url)
    path = unquote(parsed.path) or '/'
    if path.endswith('/'):
        path += 'index.html'
    parts = PurePosixPath(path).parts[1:]
    if not parts or any(part in ('', '.', '..') for part in parts):
        raise LiveSiteError(f'{url}: path cannot be mirrored')
    return mirror.joinpath('pages', parsed.netloc, *parts)


def jpeg_metadata(data: bytes) -> list[str]:
    """Segments in a JPEG header that carry capture metadata."""
    found: list[str] = []
    if not data.startswith(b'\xff\xd8'):
        return ['not a JPEG']
    offset = 2
    while offset + 4 <= len(data) and data[offset] == 0xFF:
        marker = data[offset + 1]
        if marker == 0xFF:  # fill byte
            offset += 1
            continue
        if marker in (0xD9, 0xDA):  # end of image, start of scan: no more header segments
            break
        if 0xD0 <= marker <= 0xD7 or marker == 0x01:
            offset += 2
            continue
        size = struct.unpack('>H', data[offset + 2:offset + 4])[0]
        segment = data[offset + 4:offset + 2 + size]
        if marker == 0xE1 and segment.startswith(b'Exif\x00\x00'):
            found.append('EXIF')
            if exif_has_gps(segment[6:]):
                found.append('GPS')
        elif marker == 0xE1 and segment.startswith(b'http://ns.adobe.com/xap/'):
            found.append('XMP')
        elif marker == 0xED:
            found.append('IPTC')
        offset += 2 + size
    return found


def exif_has_gps(tiff: bytes) -> bool:
    """True when IFD0 of an EXIF TIFF block points at a GPS IFD (tag 0x8825)."""
    if tiff[:2] not in (b'II', b'MM') or len(tiff) < 8:
        return False
    order = '<' if tiff[:2] == b'II' else '>'
    ifd = struct.unpack(order + 'I', tiff[4:8])[0]
    if ifd + 2 > len(tiff):
        return False
    count = struct.unpack(order + 'H', tiff[ifd:ifd + 2])[0]
    for index in range(count):
        entry = ifd + 2 + 12 * index
        if entry + 2 > len(tiff):
            break
        if struct.unpack(order + 'H', tiff[entry:entry + 2])[0] == 0x8825:
            return True
    return False


def png_metadata(data: bytes) -> list[str]:
    """PNG chunks that can carry EXIF or free text (eXIf, tEXt, iTXt, zTXt)."""
    if not data.startswith(b'\x89PNG\r\n\x1a\n'):
        return ['not a PNG']
    found: list[str] = []
    offset = 8
    while offset + 8 <= len(data):
        length, kind = struct.unpack('>I4s', data[offset:offset + 8])
        if kind in (b'eXIf', b'tEXt', b'iTXt', b'zTXt'):
            name = kind.decode('ascii')
            if name not in found:
                found.append(name)
        if kind == b'IEND':
            break
        offset += 12 + length
    return found


def video_metadata(path: Path, data: bytes) -> tuple[list[str], list[str]]:
    """(private problems, every tag seen) for one MP4/MOV, via ffprobe and the library byte markers."""
    result = subprocess.run(['ffprobe', '-v', 'error', '-show_entries', 'format_tags:stream_tags',
                             '-of', 'json', str(path)], capture_output=True, text=True, check=False)
    if result.returncode != 0:
        return [f'ffprobe failed: {result.stderr.strip()[:200]}'], []
    probe = json.loads(result.stdout or '{}')
    problems = [f'tag {name}' for name in private_media_tags(probe)]
    moov = _moov_payload(data)
    problems += [f'bytes {marker!r}' for marker in FORBIDDEN_METADATA if marker in data]
    problems += [f'moov {marker!r}' for marker in MOOV_ONLY_METADATA if marker in moov]
    tags = sorted({f'{key}={value}' for section in [probe.get('format')] + list(probe.get('streams') or [])
                   for key, value in ((section or {}).get('tags') or {}).items()})
    return problems, tags


def text_problems(text: str) -> list[str]:
    """Private paths or source identifiers in a served text file (verify_public_site's lists)."""
    found = [f'text {token!r}' for token in FORBIDDEN_TEXT if token in text]
    for pattern in PRIVATE_PATH_PATTERNS:
        match = pattern.search(text)
        if match:
            found.append(f'path {text[max(0, match.start() - 20):match.end() + 20]!r}')
    return found


def decoded_strings(value: Any) -> list[str]:
    """Every key and string value in a decoded JSON document, depth first."""
    found: list[str] = []
    stack = [value]
    while stack:
        item = stack.pop()
        if isinstance(item, str):
            found.append(item)
        elif isinstance(item, dict):
            for key, inner in item.items():
                found.append(str(key))
                stack.append(inner)
        elif isinstance(item, list):
            stack.extend(item)
    return found


def references(text: str, base: str) -> list[str]:
    found = []
    for pattern in REFERENCE_PATTERNS:
        for reference in pattern.findall(text):
            if reference.startswith(('data:', 'javascript:', 'mailto:', 'blob:', 'about:', '${')):
                continue
            resolved = urldefrag(urljoin(base, reference))[0].split('?', 1)[0]
            parsed = urlparse(resolved)
            if parsed.scheme in ('http', 'https') and not parsed.path:
                resolved += '/'
            found.append(resolved)
    return found


def check_live_library(root: str, mirror: Path, *, jobs: int = 8,
                       get: Callable[[str], bytes | None] = fetch) -> dict[str, Any]:
    """Download the live library into mirror/library and run the publishing gate plus ffprobe."""
    library = mirror / 'library'
    (library / 'clips').mkdir(parents=True, exist_ok=True)
    manifest = get(urljoin(root, 'library/manifest.json'))
    if manifest is None:
        return {'present': False}
    (library / 'manifest.json').write_bytes(manifest)
    manifest_text = manifest.decode('utf-8', errors='replace')
    try:
        document = json.loads(manifest)
    except json.JSONDecodeError as error:
        return {'present': True, 'problems': [f'manifest: {error}']}
    # JSON escapes ("source_\u0075uid") hide a forbidden word from the raw text, so the decoded keys
    # and string values are scanned too.
    private = list(dict.fromkeys([*text_problems(manifest_text), *text_problems('\n'.join(decoded_strings(document)))]))
    try:
        clips = validate_manifest(document)
    except LibrarySiteError as error:
        return {'present': True, 'problems': [f'manifest: {error}', *private]}
    # Every served library asset: clips, variants, and the listed thumbnails.
    # Thumbnails are mirrored too, so the library gate finds them instead of
    # reporting missing thumbs/ for a library the manifest lists them for.
    assets = list(manifest_assets(clips))
    for clip in clips:
        thumbnail = clip.get('thumbnail')
        if thumbnail:
            entry: dict[str, Any] = {'file': thumbnail, 'still': True}
            digest = clip.get('thumbnail_sha256')
            if digest:
                entry['digest'] = digest
            assets.append(entry)
    if any('thumbnail' in clip for clip in clips):
        (library / 'thumbs').mkdir(parents=True, exist_ok=True)

    def download(asset: dict) -> str | None:
        destination = library / asset['file']
        if destination.is_file():
            cached = destination.read_bytes()
            pinned = asset.get('digest')
            if pinned is not None:
                if cached and hashlib.sha256(cached).hexdigest() == pinned:
                    return None
            elif asset.get('still'):
                if cached:
                    return None
            elif cached and hashlib.sha256(cached).hexdigest()[:len(asset['id'])] == asset['id']:
                return None
        data = get(urljoin(root, 'library/' + asset['file']))
        if data is None:
            return f"{asset['file']}: listed in the manifest but not served"
        destination.write_bytes(data)
        return None

    with ThreadPoolExecutor(max_workers=max(1, jobs)) as executor:
        missing = [problem for problem in executor.map(download, assets) if problem]
    report: dict[str, Any] = {'present': True, 'manifest_sha256': hashlib.sha256(manifest).hexdigest(),
                              'files': len(assets), 'problems': [*private, *missing], 'tags': {}}
    if missing:
        return report
    try:
        report['clips'] = len(check_library(library))  # refuses location, time and device markers
    except LibrarySiteError as error:
        report['problems'].append(f'stage_library_site gate: {error}')
    for asset in assets:
        if asset.get('still'):
            continue  # JPEG stills: check_library already checks their digest and EXIF
        path = library / asset['file']
        problems, tags = video_metadata(path, path.read_bytes())
        report['problems'] += [f"{asset['file']}: {problem}" for problem in problems]
        for tag in tags:
            report['tags'][tag] = report['tags'].get(tag, 0) + 1
    return report


def crawl(root: str, mirror: Path, *, max_files: int = 5000,
          get: Callable[[str], bytes | None] = fetch) -> dict[str, Any]:
    """Fetch every page, script, manifest and media file reachable from the root on the project's hosts."""
    allowed = allowed_host(root)
    library_prefix = urljoin(root, 'library/')
    queue, seen = [root], set()
    report: dict[str, Any] = {'fetched': 0, 'root_served': False, 'hosts': set(), 'media': 0, 'unscanned_media': [],
                              'problems': [], 'not_served': 0, 'dropped': []}
    while queue:
        url = queue.pop(0)
        if url in seen:
            continue
        seen.add(url)
        parsed = urlparse(url)
        if parsed.scheme not in ('http', 'https') or not allowed(parsed.netloc) or url.startswith(library_prefix):
            continue
        if report['fetched'] >= max_files:
            report['dropped'].append(url)
            continue
        try:
            destination = mirror_path(mirror, url)
        except LiveSiteError as error:
            report['problems'].append(str(error))
            continue
        # Reachable content is mutable (including the root that discovers links), so a
        # previous mirror is only a resumable copy, never authority for a later run.
        data = get(url)
        if data is None:
            report['not_served'] += 1
            continue
        if url == root:
            report['root_served'] = True
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(data)
        report['fetched'] += 1
        report['hosts'].add(parsed.netloc)
        suffix = PurePosixPath(unquote(parsed.path)).suffix.lower()
        if suffix in JPEG_SUFFIXES | PNG_SUFFIXES | VIDEO_SUFFIXES | OTHER_MEDIA_SUFFIXES:
            if html_fallback(data):  # not a file Pages serves, only its fallback page
                report['not_served'] += 1
                continue
            report['media'] += 1
            if suffix in JPEG_SUFFIXES:
                problems = jpeg_metadata(data)
            elif suffix in PNG_SUFFIXES:
                problems = png_metadata(data)
            elif suffix in VIDEO_SUFFIXES:
                problems = video_metadata(destination, data)[0]
            else:
                report['unscanned_media'].append(url)
                continue
            report['problems'] += [f'{url}: {problem}' for problem in problems]
            continue
        try:
            text = data.decode('utf-8')
        except UnicodeDecodeError:
            continue
        report['problems'] += [f'{url}: {problem}' for problem in text_problems(text)]
        queue += [reference for reference in references(text, url) if reference not in seen]
    report['hosts'] = sorted(report['hosts'])
    return report


def verify_live_site(root: str, mirror: Path, *, jobs: int = 8, max_files: int = 5000,
                     get: Callable[[str], bytes | None] = fetch) -> dict[str, Any]:
    root = root if root.endswith('/') else root + '/'
    mirror.mkdir(parents=True, exist_ok=True)
    library = check_live_library(root, mirror, jobs=jobs, get=get)
    pages = crawl(root, mirror, max_files=max_files, get=get)
    problems = list(library.get('problems', [])) + pages['problems']
    if not pages['root_served']:
        problems.append('root page was not served; the deployment was not verified')
    if pages['dropped']:
        problems.append(f"{len(pages['dropped'])} reachable files left unchecked past --max-files {max_files}")
    if pages['unscanned_media']:
        problems.append(f"{len(pages['unscanned_media'])} media files of a type this check cannot read "
                        f"(first: {pages['unscanned_media'][0]})")
    return {'url': root, 'checked_at': datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ'),
            'library': library, 'pages': pages, 'problems': problems, 'clean': not problems}


def _page_fetch(url: str) -> tuple[int, str, bytes]:
    """Return status, declared media type, and bytes without accepting error pages."""
    try:
        with urlopen(Request(url, headers={'User-Agent': USER_AGENT}), timeout=120) as response:
            data = response.read(MAX_DOWNLOAD_BYTES + 1)
            if len(data) > MAX_DOWNLOAD_BYTES:
                raise LiveSiteError(f'{url}: larger than the Pages 25 MiB file limit')
            return response.status, response.headers.get_content_type(), data
    except HTTPError as error:
        return error.code, error.headers.get_content_type(), error.read(MAX_DOWNLOAD_BYTES + 1)
    except (URLError, TimeoutError, ConnectionError, OSError) as error:
        raise LiveSiteError(f'{url}: {error}') from error


def _header_fetch(url: str, *, read_body: bool = True) -> tuple[int, Any, bytes, str]:
    """Bounded, read-only GET used to prove what the hosting platform serves."""
    try:
        with urlopen(Request(url, headers={'User-Agent': USER_AGENT}, method='GET'),
                     timeout=HEADER_TIMEOUT) as response:
            data = response.read(MAX_HEADER_BODY_BYTES + 1) if read_body else b''
            if len(data) > MAX_HEADER_BODY_BYTES:
                raise LiveSiteError(f'{url}: header-check response exceeds 2 MiB')
            return response.status, response.headers, data, response.geturl()
    except HTTPError as error:
        data = error.read(MAX_HEADER_BODY_BYTES + 1) if read_body else b''
        return error.code, error.headers, data, error.geturl()
    except (URLError, TimeoutError, ConnectionError, OSError) as error:
        raise LiveSiteError(f'{url}: {error}') from error


def _header_values(headers: Any, name: str) -> list[str]:
    """Return separate wire values where the response implementation exposes them."""
    if hasattr(headers, 'get_all'):
        return list(headers.get_all(name) or [])
    value = headers.get(name) if hasattr(headers, 'get') else None
    return [value] if value is not None else []


def verify_production_headers(root: str, page_urls: list[str], *,
                              get: Callable[..., tuple[int, Any, bytes, str]] = _header_fetch) -> dict[str, Any]:
    """Prove security/cache policy on live, same-origin representative responses.

    Diagnostics deliberately name the URL and header but not the received value: a
    proxy must not make this verifier echo unrelated response policy or metadata.
    """
    root = root if root.endswith('/') else root + '/'
    origin = urlparse(root)
    if origin.scheme not in ('http', 'https') or not origin.netloc:
        raise LiveSiteError(f'{root}: live header root must be an HTTP(S) origin')
    rows: list[dict[str, Any]] = []
    problems: list[str] = []
    seen: set[str] = set()

    def same_origin(url: str) -> bool:
        parsed = urlparse(url)
        return parsed.scheme == origin.scheme and parsed.netloc == origin.netloc

    def fetch(url: str, *, read_body: bool = True) -> tuple[int, Any, bytes]:
        status, headers, body, final_url = get(url, read_body=read_body)
        if not same_origin(final_url):
            raise LiveSiteError(f'{url}: header probe redirected outside the configured origin')
        return status, headers, body

    def probe(url: str, expected: dict[str, str], *, result=None,
              read_body: bool = True) -> bytes:
        if not same_origin(url):
            raise LiveSiteError(f'{url}: header probe left the configured origin')
        status, headers, received_body = result or fetch(url, read_body=read_body)
        failures: list[str] = []
        if status != 200:
            problems.append(f'{url}: HTTP {status} during header check')
        for name, wanted in expected.items():
            values = _header_values(headers, name)
            # Exact comparison rejects missing, repeated, comma-combined and weaker policies.
            if values != [wanted]:
                failures.append(name.lower())
                problems.append(f'{url}: {name} does not match the required policy')
        rows.append({'url': url, 'status': status, 'headers': sorted(expected),
                     'mismatches': failures})
        seen.add(url)
        return received_body

    security = {'X-Content-Type-Options': launch_files.NOSNIFF,
                'Referrer-Policy': launch_files.REFERRER_POLICY,
                'Permissions-Policy': launch_files.PERMISSIONS_POLICY}
    # Every crawled current-origin HTML response is representative. Historical
    # deployment origins are intentionally excluded and retain their documented CSP exemption.
    for url in sorted(set(page_urls)):
        if not same_origin(url) or url in seen:
            continue
        status, headers, body = fetch(url)
        expected = dict(security)
        if status == 200 and (urlparse(url).path.endswith(('.html', '.htm', '/')) or
                              not PurePosixPath(urlparse(url).path).suffix):
            try:
                policies = launch_files.meta_policies(body.decode('utf-8'))
            except (UnicodeDecodeError, launch_files.LaunchFilesError):
                policies = []
            if len(policies) == 1:
                expected['Content-Security-Policy'] = policies[0]
            elif len(policies) > 1:
                problems.append(f'{url}: multiple Content-Security-Policy meta declarations')
            expected['Cache-Control'] = launch_files.REVALIDATE_CACHE
        probe(url, expected, result=(status, headers, body))

    for path in (*launch_files.OFFLINE_REVALIDATED, 'library/manifest.json'):
        url = urljoin(root, path)
        if url not in seen:
            probe(url, {**security, 'Cache-Control': launch_files.REVALIDATE_CACHE}, read_body=False)

    manifest_url = urljoin(root, 'library/manifest.json')
    _status, _headers, manifest_body = fetch(manifest_url)
    try:
        manifest = json.loads(manifest_body)
        clip_path = manifest['clips'][0]['file']
    except (json.JSONDecodeError, KeyError, IndexError, TypeError) as error:
        problems.append(f'{manifest_url}: cannot select a content-addressed clip for header check')
    else:
        clip_url = urljoin(root, 'library/' + clip_path)
        clip_name = PurePosixPath(urlparse(clip_url).path).name
        if (not same_origin(clip_url) or not re.fullmatch(r'[0-9a-f]{12,64}\.[A-Za-z0-9]+', clip_name)
                or not urlparse(clip_url).path.startswith('/library/clips/')):
            problems.append(f'{manifest_url}: first clip is not a same-origin content-addressed library clip')
        else:
            probe(clip_url, {**security, 'Cache-Control': launch_files.IMMUTABLE_CACHE}, read_body=False)

    return {'responses': rows, 'problems': problems, 'clean': not problems}


def _expected_content_type(url: str) -> str | None:
    suffix = PurePosixPath(urlparse(url).path).suffix.lower()
    return {'.html': 'text/html', '.htm': 'text/html', '.css': 'text/css', '.js': 'text/javascript',
            '.json': 'application/json', '.xml': 'application/xml', '.txt': 'text/plain',
            '.png': 'image/png', '.jpg': 'image/jpeg', '.jpeg': 'image/jpeg', '.svg': 'image/svg+xml',
            '.mp4': 'video/mp4', '.webm': 'video/webm'}.get(suffix)


def _browser_replays(root: str, replay_urls: dict[str, bool]) -> list[str]:
    """Load each replay in Chromium and return console and cross-origin diagnostics."""
    if not replay_urls:
        return []
    try:
        from playwright.sync_api import sync_playwright
        from simvltanea.browser import browser_executable, silent_launch
    except ImportError as error:
        raise LiveSiteError(f'--pages requires Playwright: {error}') from error
    root_host = allowed_host(root)
    catalog_host = allowed_host(LIVE_URL)
    allowed = lambda netloc: not netloc or root_host(netloc) or catalog_host(netloc)
    problems: list[str] = []
    try:
        executable = browser_executable()
    except RuntimeError as error:
        raise LiveSiteError(f'--pages requires Chromium: {error}') from error
    with sync_playwright() as playwright:
        kwargs = {'headless': True}
        if executable:
            kwargs['executable_path'] = executable
        browser = silent_launch(playwright.chromium, **kwargs)
        try:
            for url, requires_runtime in replay_urls.items():
                context = browser.new_context()
                page = context.new_page()
                page.on('console', lambda message, u=url: message.type == 'error' and
                        problems.append(f'{u}: console error: {message.text}'))
                page.on('pageerror', lambda error, u=url: problems.append(f'{u}: page error: {error}'))
                page.on('request', lambda request, u=url: not allowed(urlparse(request.url).netloc) and
                        problems.append(f'{u}: third-party request: {request.url}'))
                try:
                    page.route('**/favicon.ico', lambda route: route.fulfill(status=204, body=''))
                    page.goto(url, wait_until='domcontentloaded', timeout=60000)
                    if requires_runtime:
                        page.wait_for_function(
                            'window.compositionRuntime?.ready || window.compositionRuntime?.error', timeout=60000)
                        runtime_error = page.evaluate('window.compositionRuntime?.error || null')
                        if runtime_error:
                            problems.append(f'{url}: replay initialization failed: {runtime_error}')
                    else:
                        page.wait_for_timeout(1000)
                except Exception as error:
                    problems.append(f'{url}: browser load failed: {error}')
                finally:
                    context.close()
        finally:
            browser.close()
    return problems


def verify_pages(root: str, *, check_headers: bool = False) -> dict[str, Any]:
    """Follow local and catalog navigation and drive every Iterations replay."""
    root = root if root.endswith('/') else root + '/'
    root_host = allowed_host(root)
    catalog_host = allowed_host(LIVE_URL)
    allowed = lambda netloc: root_host(netloc) or catalog_host(netloc)
    queue: list[tuple[str, str | None]] = [(root, None)]
    fetched: dict[str, tuple[int, str, bytes, PageDocument | None]] = {}
    problems: list[str] = []
    replay_urls: set[str] = set()
    while queue:
        raw_url, fragment = queue.pop(0)
        url = urldefrag(raw_url)[0]
        if url in fetched:
            document = fetched[url][3]
            if fragment and (document is None or
                             fragment not in document.fragments | document.view_routes):
                problems.append(f'{raw_url}: unresolved fragment #{fragment}')
            continue
        status, content_type, data = _page_fetch(url)
        document = None
        if status != 200:
            problems.append(f'{url}: HTTP {status}')
        expected = _expected_content_type(url)
        path = urlparse(url).path
        is_html = content_type == 'text/html' or (not PurePosixPath(path).suffix and status == 200)
        if expected and content_type != expected and not (expected == 'text/javascript' and
                                                            content_type in ('application/javascript', 'text/javascript')):
            problems.append(f'{url}: content type {content_type!r}, expected {expected!r}')
        if is_html:
            if content_type != 'text/html':
                problems.append(f'{url}: content type {content_type!r}, expected \'text/html\'')
            document = PageDocument()
            try:
                document.feed(data.decode('utf-8'))
            except UnicodeDecodeError:
                problems.append(f'{url}: HTML is not UTF-8')
            if not document.title:
                problems.append(f'{url}: missing <title>')
            for reference in [*document.links, *document.assets]:
                if reference.startswith(('mailto:', 'javascript:', 'data:', 'blob:')):
                    continue
                target, target_fragment = urldefrag(urljoin(url, reference))
                if urlparse(target).scheme not in ('http', 'https') or not allowed(urlparse(target).netloc):
                    continue
                queue.append((target, target_fragment or None))
                target_path = urlparse(target).path
                suffix = PurePosixPath(target_path).suffix.lower()
                is_iteration = (target_path.startswith('/iterations/') and
                                target_path.rstrip('/') != '/iterations')
                is_deployment = urlparse(target).netloc != urlparse(root).netloc
                if reference in document.links and (is_iteration or is_deployment) and suffix in ('', '.html', '.htm'):
                    replay_urls.add(target)
        fetched[url] = (status, content_type, data, document)
        if fragment and (document is None or fragment not in document.fragments | document.view_routes):
            problems.append(f'{raw_url}: unresolved fragment #{fragment}')
    runnable_replays = {
        url: b'browser_runtime.js' in fetched[url][2]
        for url in sorted(replay_urls) if url in fetched and fetched[url][0] == 200
    }
    problems.extend(_browser_replays(root, runnable_replays))
    rows = [{'url': url, 'status': status, 'bytes': len(data)}
            for url, (status, _content_type, data, _document) in sorted(fetched.items())]
    header_report = None
    if check_headers:
        header_report = verify_production_headers(root, [url for url, (_status, content_type, _data, _document)
                                                          in fetched.items() if content_type == 'text/html'])
        problems.extend(header_report['problems'])
    return {'url': root, 'pages': rows, 'replays': sorted(replay_urls),
            'headers': header_report, 'problems': problems, 'clean': not problems}


@contextlib.contextmanager
def serve_site(site: Path):
    """Serve a built tree for the offline form of ``--pages``."""
    if not site.is_dir():
        raise LiveSiteError(f'built site directory does not exist: {site}')
    handler = lambda *args, **kwargs: SimpleHTTPRequestHandler(*args, directory=str(site), **kwargs)
    server = ThreadingHTTPServer(('127.0.0.1', 0), handler)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f'http://127.0.0.1:{server.server_address[1]}/'
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--url', default=LIVE_URL, help=f'live site root (default {LIVE_URL})')
    parser.add_argument('--mirror', type=Path, help='directory to download into (required without --pages)')
    parser.add_argument('--receipt', type=Path, help='write the JSON result here')
    parser.add_argument('--jobs', type=int, default=8)
    parser.add_argument('--max-files', type=int, default=5000)
    parser.add_argument('--pages', action='store_true', help='check every linked page and drive every replay')
    parser.add_argument('--live', action='store_true', help=f'with --pages, check {LIVE_URL} instead of a built site')
    parser.add_argument('--site-dir', type=Path, default=Path('site'), help='built site used by offline --pages')
    args = parser.parse_args(argv)
    try:
        if args.pages:
            if args.live:
                result = verify_pages(args.url, check_headers=True)
            else:
                with serve_site(args.site_dir) as root:
                    result = verify_pages(root)
            print(f"{'URL':<72} {'STATUS':>6} {'BYTES':>10}")
            for row in result['pages']:
                print(f"{row['url']:<72} {row['status']:>6} {row['bytes']:>10}")
            if result.get('headers'):
                for row in result['headers']['responses']:
                    checked = ', '.join(row['headers'])
                    print(f"header {row['url']}: {checked}")
        else:
            if args.live:
                parser.error('--live requires --pages')
            if args.mirror is None:
                parser.error('--mirror is required without --pages')
            result = verify_live_site(args.url, args.mirror, jobs=args.jobs, max_files=args.max_files)
    except LiveSiteError as error:
        print(f'refused: {error}', file=sys.stderr)
        return 2
    if args.receipt:
        args.receipt.parent.mkdir(parents=True, exist_ok=True)
        args.receipt.write_text(json.dumps(result, indent=1, sort_keys=True) + '\n', encoding='utf-8')
    if not args.pages:
        library, pages = result['library'], result['pages']
        print(f"library: {library.get('files', 0)} files, manifest {library.get('manifest_sha256', 'absent')}")
        print(f"pages: {pages['fetched']} files on {len(pages['hosts'])} hosts, {pages['media']} media")
    for problem in result['problems'][:50]:
        print(f'problem: {problem}', file=sys.stderr)
    if len(result['problems']) > 50:
        print(f"problem: ... {len(result['problems']) - 50} more in the receipt", file=sys.stderr)
    print('clean' if result['clean'] else f"refused: {len(result['problems'])} problems")
    return 0 if result['clean'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
