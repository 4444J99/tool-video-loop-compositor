"""Install the Studio to a home screen and keep it working offline.

``offline_files(files)`` returns the extra staged files, given the bytes of every other
Studio file:

    manifest.webmanifest  apple-touch-icon.png  icon-192.png  icon-512.png
    offline.js            sw.js

The icons are drawn here (three upright bars of different heights and greys, three loops
side by side on the Studio's own background), so the source of every pixel is this file.
``offline.js`` registers ``sw.js`` for the Studio's folder. ``sw.js`` is
``browser.offline.js`` with the build facts written in: every precached file's SHA-256
and a cache name derived from them (``CACHE_PREFIX`` + 16 hex digits). A deploy that
changes any Studio file changes the cache name, so the next visit installs the new
build and deletes the old cache. ``check_offline_site`` refuses a site whose worker
names a cache, or lists a digest, that its files do not match.

Library clips are cached only after they have played, least recently used first out,
at most ``CLIP_CACHE_MAX_CLIPS`` clips and ``CLIP_CACHE_MAX_BYTES`` bytes. Everything
here is deterministic: the same sources always give the same bytes.
"""
from __future__ import annotations

import functools
import hashlib
import json
import re
import struct
import zlib
from pathlib import Path

HERE = Path(__file__).resolve().parent
WORKER_SOURCE = HERE / 'browser.offline.js'
WORKER_PLACEHOLDER = '__SIMVLTANEA_BUILD__'
WORKER_FILE = 'sw.js'
MANIFEST_FILE = 'manifest.webmanifest'
REGISTER_FILE = 'offline.js'
APPLE_ICON = 'apple-touch-icon.png'
ICONS = {APPLE_ICON: 180, 'icon-192.png': 192, 'icon-512.png': 512}
OFFLINE_FILES = (MANIFEST_FILE, APPLE_ICON, 'icon-192.png', 'icon-512.png', REGISTER_FILE, WORKER_FILE)

CACHE_PREFIX = 'simvltanea-studio-'
CLIP_CACHE = 'simvltanea-clips'
LIBRARY_CACHE = 'simvltanea-library'
CLIP_CACHE_MAX_CLIPS = 400
CLIP_CACHE_MAX_BYTES = 150 * 1024 * 1024

APP_NAME = 'SIMVLTANEA studio'
SHORT_NAME = 'SIMVLTANEA'
DESCRIPTION = ('Loops on their own clocks, colliding by accident. '
               'Add your own videos; they never leave this device.')
# The Studio's --bg in browser_studio.STYLE (a test holds them equal).
THEME_COLOR = '#0a0a0b'

# Tags every installable page carries in its <head>: the manifest, the iOS home-screen
# tags Safari reads, and the registration script.
HEAD_TAGS = (
    f'<link rel="manifest" href="{MANIFEST_FILE}">'
    f'<link rel="apple-touch-icon" href="{APPLE_ICON}">'
    # A named icon: the browser then never asks for a /favicon.ico the site does not have.
    '<link rel="icon" type="image/png" sizes="192x192" href="icon-192.png">'
    '<meta name="mobile-web-app-capable" content="yes">'
    '<meta name="apple-mobile-web-app-capable" content="yes">'
    f'<meta name="apple-mobile-web-app-title" content="{SHORT_NAME}">'
    '<meta name="apple-mobile-web-app-status-bar-style" content="black-translucent">'
    f'<script src="{REGISTER_FILE}" defer></script>'
)

REGISTER_JS = """'use strict';
/* Register the offline worker (sw.js) for this folder once the page has loaded. A page opened
 * from a file, or a browser without service workers, simply plays online. */
(() => {
  if (!('serviceWorker' in navigator) || !window.isSecureContext || !/^https?:$/.test(location.protocol)) return;
  addEventListener('load', () => {
    // Checking for a new worker on every load means a new deployment replaces the cache on the next visit.
    navigator.serviceWorker.register('sw.js', {scope: './', updateViaCache: 'none'})
      .then(registration => registration.update()).catch(() => {});
  }, {once: true});
})();
"""

# Mark geometry on a 32-unit square: (left, top, right, bottom, grey). Every bar lies inside
# the maskable safe zone (a circle of radius 12.8 units about the centre).
BACKGROUND = (0x0a, 0x0a, 0x0b)
BARS = ((9.5, 8.5, 12.5, 23.5, 226), (14.5, 11.5, 17.5, 20.5, 145), (19.5, 9.5, 22.5, 22.5, 186))


def _chunk(kind: bytes, data: bytes) -> bytes:
    return struct.pack('>I', len(data)) + kind + data + struct.pack('>I', zlib.crc32(kind + data))


@functools.lru_cache(maxsize=None)
def icon_png(size: int) -> bytes:
    """A square RGB PNG of the Studio mark, with no text or metadata chunks."""
    if not 16 <= size <= 1024:
        raise ValueError('icon size must lie in 16..1024 pixels')
    unit = size / 32
    bars = [(round(left * unit), round(top * unit), round(right * unit), round(bottom * unit), grey)
            for left, top, right, bottom, grey in BARS]
    rows = []
    for y in range(size):
        row = bytearray(bytes(BACKGROUND) * size)
        for left, top, right, bottom, grey in bars:
            if top <= y < bottom:
                row[left * 3:right * 3] = bytes((grey, grey, grey)) * (right - left)
        rows.append(b'\x00' + bytes(row))
    header = struct.pack('>IIBBBBB', size, size, 8, 2, 0, 0, 0)
    return (b'\x89PNG\r\n\x1a\n' + _chunk(b'IHDR', header)
            + _chunk(b'IDAT', zlib.compress(b''.join(rows), 9)) + _chunk(b'IEND', b''))


def png_size(data: bytes) -> tuple[int, int]:
    """Width and height from a PNG's IHDR chunk."""
    if not data.startswith(b'\x89PNG\r\n\x1a\n') or data[12:16] != b'IHDR':
        raise ValueError('not a PNG')
    return struct.unpack('>II', data[16:24])


def web_manifest() -> dict:
    icons = [{'src': name, 'sizes': f'{size}x{size}', 'type': 'image/png', 'purpose': 'any'}
             for name, size in ICONS.items() if name != APPLE_ICON]
    icons.append({'src': 'icon-512.png', 'sizes': '512x512', 'type': 'image/png', 'purpose': 'maskable'})
    return {
        'id': './',
        'name': APP_NAME,
        'short_name': SHORT_NAME,
        'description': DESCRIPTION,
        'start_url': './',
        'scope': './',
        'display': 'standalone',
        'background_color': THEME_COLOR,
        'theme_color': THEME_COLOR,
        'icons': icons,
    }


def precache_digests(files: dict[str, bytes]) -> dict[str, str]:
    """SHA-256 of every file the worker keeps for offline use: every Studio file but itself."""
    return {name: hashlib.sha256(files[name]).hexdigest() for name in sorted(files) if name != WORKER_FILE}


def cache_name(digests: dict[str, str]) -> str:
    """The Studio cache name: a digest of the sorted file list and each file's digest."""
    listing = ''.join(f'{name}\0{digests[name]}\n' for name in sorted(digests))
    return CACHE_PREFIX + hashlib.sha256(listing.encode()).hexdigest()[:16]


def build_cache_name(digests: dict[str, str]) -> str:
    return cache_name({**digests, '\0worker': hashlib.sha256(WORKER_SOURCE.read_bytes()).hexdigest()})


def worker_build(files: dict[str, bytes]) -> dict:
    digests = precache_digests(files)
    # The worker is not precached, but its implementation must still distinguish
    # an installing cache from the active worker's cache.
    return {'cache': build_cache_name(digests), 'prefix': CACHE_PREFIX, 'files': digests,
            'clipCache': CLIP_CACHE, 'libraryCache': LIBRARY_CACHE,
            'maxClips': CLIP_CACHE_MAX_CLIPS, 'maxBytes': CLIP_CACHE_MAX_BYTES}


def service_worker(files: dict[str, bytes]) -> bytes:
    source = WORKER_SOURCE.read_text(encoding='utf-8')
    if source.count(WORKER_PLACEHOLDER) != 1:
        raise ValueError('browser.offline.js must name the build placeholder exactly once')
    build = json.dumps(worker_build(files), indent=2, sort_keys=True)
    return source.replace(WORKER_PLACEHOLDER, build).encode()


def offline_files(files: dict[str, bytes]) -> dict[str, bytes]:
    """The manifest, icons, registration and worker for ``files`` (every other Studio file)."""
    extra = {MANIFEST_FILE: (json.dumps(web_manifest(), indent=2, ensure_ascii=False) + '\n').encode(),
             REGISTER_FILE: REGISTER_JS.encode(),
             **{name: icon_png(size) for name, size in ICONS.items()}}
    return {**extra, WORKER_FILE: service_worker({**files, **extra})}


BUILD_PATTERN = re.compile(r'^const BUILD = (\{.*?\n\});$', re.MULTILINE | re.DOTALL)


def read_worker_build(source: str) -> dict:
    """The build facts written into a staged ``sw.js``."""
    match = BUILD_PATTERN.search(source)
    if not match:
        raise ValueError('sw.js carries no build facts')
    return json.loads(match.group(1))


def check_offline_site(site: Path) -> list[str]:
    """Problems with a staged site's offline files; empty when the worker matches the build."""
    site = Path(site)
    worker = site / WORKER_FILE
    if not worker.is_file():
        return [f'{WORKER_FILE} is missing']
    try:
        build = read_worker_build(worker.read_text(encoding='utf-8'))
    except (UnicodeDecodeError, ValueError) as error:
        return [f'{WORKER_FILE}: {error}']
    errors = []
    files = build.get('files')
    if not isinstance(files, dict) or not files:
        return [f'{WORKER_FILE} lists no precached files']
    actual = {}
    for name in sorted(files):
        path = site / name
        if ('/' in name or name.startswith('.') or name == WORKER_FILE
                or path.is_symlink() or not path.is_file()):
            errors.append(f'{WORKER_FILE} precaches {name}, which is not a file of this build')
            continue
        actual[name] = hashlib.sha256(path.read_bytes()).hexdigest()
        if actual[name] != files[name]:
            errors.append(f'{WORKER_FILE} lists a digest for {name} that does not match its content')
    for name in OFFLINE_FILES:
        if name != WORKER_FILE and name not in files:
            errors.append(f'{WORKER_FILE} does not precache {name}')
    if not errors and build.get('cache') != build_cache_name(actual):
        errors.append(f'{WORKER_FILE} cache name {build.get("cache")!r} does not match the build content '
                      f'({build_cache_name(actual)})')
    expected = {'prefix': CACHE_PREFIX, 'clipCache': CLIP_CACHE, 'libraryCache': LIBRARY_CACHE,
                'maxClips': CLIP_CACHE_MAX_CLIPS, 'maxBytes': CLIP_CACHE_MAX_BYTES}
    for key, value in expected.items():
        if build.get(key) != value:
            errors.append(f'{WORKER_FILE} {key} must be {value!r}')
    errors.extend(check_web_manifest(site))
    return errors


def check_web_manifest(site: Path) -> list[str]:
    """Required manifest fields, and every icon present as a PNG of its stated size."""
    path = Path(site) / MANIFEST_FILE
    try:
        document = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
        return [f'{MANIFEST_FILE} is not readable JSON ({error.__class__.__name__})']
    if not isinstance(document, dict):
        return [f'{MANIFEST_FILE} is not an object']
    errors = []
    for key in ('name', 'short_name', 'start_url', 'scope', 'display', 'background_color', 'theme_color'):
        if not isinstance(document.get(key), str) or not document[key]:
            errors.append(f'{MANIFEST_FILE} needs {key}')
    if document.get('display') != 'standalone':
        errors.append(f'{MANIFEST_FILE} display must be standalone')
    icons = document.get('icons')
    if not isinstance(icons, list) or not icons:
        return errors + [f'{MANIFEST_FILE} lists no icons']
    sizes = set()
    for icon in icons:
        src, stated = (icon.get('src'), icon.get('sizes')) if isinstance(icon, dict) else (None, None)
        match = re.fullmatch(r'(\d+)x(\d+)', stated) if isinstance(stated, str) else None
        if not isinstance(src, str) or '/' in src or not match or icon.get('type') != 'image/png':
            errors.append(f'{MANIFEST_FILE} icon {src!r} needs a local src, sizes WxH and type image/png')
            continue
        try:
            actual = png_size((Path(site) / src).read_bytes())
        except (OSError, ValueError):
            errors.append(f'{MANIFEST_FILE} icon {src} is missing or not a PNG')
            continue
        if actual != (int(match.group(1)), int(match.group(2))):
            errors.append(f'{MANIFEST_FILE} icon {src} is {actual[0]}x{actual[1]}, not {stated}')
            continue
        sizes.add(actual)
    for needed in ((192, 192), (512, 512)):
        if needed not in sizes:
            errors.append(f'{MANIFEST_FILE} needs a {needed[0]}x{needed[1]} icon')
    return errors
