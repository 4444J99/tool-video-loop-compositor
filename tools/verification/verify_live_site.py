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
from typing import Any, Callable
from urllib.error import HTTPError, URLError
from urllib.parse import unquote, urldefrag, urljoin, urlparse
from urllib.request import Request, urlopen

from tools.publishing.stage_library_site import (FORBIDDEN_METADATA, MOOV_ONLY_METADATA, LibrarySiteError,
                                                 _moov_payload, check_library, manifest_assets, validate_manifest)
from tools.verification.verify_public_site import FORBIDDEN_TEXT, PRIVATE_PATH_PATTERNS, private_media_tags

LIVE_URL = 'https://loop-compositor-studio.pages.dev/'
USER_AGENT = 'simvltanea-pages-build/1'  # the public library rejects Python-urllib (Cloudflare 1010)
MAX_DOWNLOAD_BYTES = 25 * 1024 * 1024  # Pages serves nothing larger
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
        assets = manifest_assets(validate_manifest(document))
    except LibrarySiteError as error:
        return {'present': True, 'problems': [f'manifest: {error}', *private]}

    def download(asset: dict) -> str | None:
        destination = library / asset['file']
        if destination.is_file() and hashlib.sha256(destination.read_bytes()).hexdigest()[:12] == asset['id']:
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


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--url', default=LIVE_URL, help=f'live site root (default {LIVE_URL})')
    parser.add_argument('--mirror', type=Path, required=True, help='directory to download into (reused on rerun)')
    parser.add_argument('--receipt', type=Path, help='write the JSON result here')
    parser.add_argument('--jobs', type=int, default=8)
    parser.add_argument('--max-files', type=int, default=5000)
    args = parser.parse_args(argv)
    try:
        result = verify_live_site(args.url, args.mirror, jobs=args.jobs, max_files=args.max_files)
    except LiveSiteError as error:
        print(f'refused: {error}', file=sys.stderr)
        return 2
    if args.receipt:
        args.receipt.parent.mkdir(parents=True, exist_ok=True)
        args.receipt.write_text(json.dumps(result, indent=1, sort_keys=True) + '\n', encoding='utf-8')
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
