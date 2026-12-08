#!/usr/bin/env python3
"""Write the files a public launch needs into a staged Studio site.

``build_studio_site`` calls ``write_launch_files(site, clips)`` after the Studio, the library and the
historical iterations are in place, so every file below is generated from what is actually staged and
never goes stale:

``_headers``
    Cloudflare Pages response headers. Every path gets ``X-Content-Type-Options: nosniff``,
    ``Referrer-Policy: no-referrer`` and a ``Permissions-Policy`` that denies device features no page
    uses. Every page that declares a Content-Security-Policy in a meta tag is sent the same policy as a
    header (a header and a meta policy are both enforced, so this is never looser). Content-addressed
    clips (``library/clips/<sha256 prefix>.mp4``) are cached for a year as immutable; HTML and the
    library manifest are revalidated on every load.
``404.html``
    A noindex page in the Studio's colours: a search box for the Iterations catalog, links to the Studio,
    Iterations, Process and Not recovered, and every version page from the catalog. A hashed inline script
    shows the five versions nearest the mistyped address by edit distance; without it the whole list stays
    visible. Pages serves it for any path that does not exist. It is not a Studio file, so the offline worker
    never precaches it.
``robots.txt``
    Allows every crawler; link-preview fetchers need the pages and ``share-preview.png``. Names the sitemap.
``feed.xml`` and ``sitemap.xml``
    An Atom feed of every version and process entry, newest first, and the list of every public page
    (``tools.publishing.site_feeds``). Every page's ``<head>`` links both.
``share-preview.png``
    The image link previews show (``og:image``, ``twitter:image``). The Pages build uses Python's
    standard library only (no FFmpeg), so the still is drawn from the library's manifest rather than
    decoded from video: four panels side by side, each a vertical blend of one clip's palette tags.
    Clips are taken in id order, so the same library always gives the same bytes. The PNG holds only
    image data (IHDR, IDAT, IEND): no text, time, EXIF or location chunk.

Headers are combined by Pages when several rules match one path (values of the same header are joined
with a comma), so the rules are written so that no header is set twice for any staged file.
Standard library only.
"""
from __future__ import annotations

import base64
import hashlib
from html import escape
from html.parser import HTMLParser
from pathlib import Path, PurePosixPath
import struct
import zlib

from simvltanea.browser import (ENGINEERED_ITERATIONS, PUBLIC_SITE_URL, SHARE_PREVIEW_FILE,
                                SHARE_PREVIEW_SIZE, WELCOME_LINE)
from tools.paths import LAYOUT, REPO_ROOT
from tools.publishing.site_feeds import FEED_FILE, SITEMAP_FILE, robots_lines, write_feed_files
from tools.publishing.about_page import public_pages
from tools.publishing.versions_json import VERSIONS_FILE, write_versions_file

HEADERS_FILE = '_headers'
NOT_FOUND_FILE = '404.html'
ROBOTS_FILE = 'robots.txt'
LAUNCH_FILES = (HEADERS_FILE, NOT_FOUND_FILE, ROBOTS_FILE, SHARE_PREVIEW_FILE, FEED_FILE, SITEMAP_FILE, VERSIONS_FILE)
# Cloudflare Pages reads at most 100 header rules; more is a build error, not a silent truncation.
MAX_HEADER_RULES = 100
# Cloudflare Pages rejects a _headers line longer than 2,000 characters.
MAX_HEADER_LINE = 2000
# The same ceiling a public library thumbnail has (stage_library_site.MAX_THUMB_BYTES).
MAX_PREVIEW_BYTES = 1024 * 1024

NOSNIFF = 'nosniff'
REFERRER_POLICY = 'no-referrer'
# Device features no staged page asks for. Fullscreen (the Studio's fullscreen button) and the clipboard
# (copying a share link) are used, so they are left at the browser default.
DENIED_FEATURES = ('accelerometer', 'camera', 'geolocation', 'gyroscope', 'magnetometer', 'microphone',
                   'payment', 'usb')
PERMISSIONS_POLICY = ', '.join(f'{feature}=()' for feature in DENIED_FEATURES)
IMMUTABLE_CACHE = 'public, max-age=31536000, immutable'
REVALIDATE_CACHE = 'public, max-age=0, must-revalidate'
OFFLINE_REVALIDATED = ('sw.js', 'offline.js', 'manifest.webmanifest')

# Named palette tags (tools.media.tag_clips) as sRGB. Unknown names are ignored.
PALETTE = {
    'black': (22, 22, 25), 'gray': (120, 122, 128), 'white': (232, 232, 226), 'brown': (116, 82, 58),
    'red': (190, 56, 52), 'orange': (222, 124, 46), 'gold': (206, 164, 58), 'yellow': (230, 206, 74),
    'green': (70, 136, 88), 'teal': (44, 146, 146), 'blue': (58, 104, 186), 'purple': (124, 82, 166),
    'pink': (222, 138, 168),
}
NEUTRAL = ((64, 66, 72), (26, 26, 30))
BACKGROUND = (10, 10, 11)  # the Studio's --bg
PREVIEW_PANELS = 4
PREVIEW_GAP = 8

NOT_FOUND_STYLE = (':root{color-scheme:dark}html,body{margin:0;background:#0a0a0b;'
                   'color:rgba(255,255,255,.88);font:15px/1.5 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif}'
                   'main{box-sizing:border-box;max-width:40rem;margin:0 auto;padding:24px}'
                   'header{padding:14px 24px;border-bottom:1px solid rgba(255,255,255,.09)}'
                   'header a{color:#fff;font-weight:600;letter-spacing:.04em;text-decoration:none}'
                   'h1{margin:24px 0 6px;font-size:22px;font-weight:600;letter-spacing:-.01em}'
                   'h2{margin:28px 0 6px;font-size:16px}'
                   'p{margin:0 0 8px;color:rgba(255,255,255,.55)}'
                   'a{color:#cfe3ff}ul{padding-left:1.2em}li{margin:2px 0}'
                   'nav a,.go{display:inline-flex;align-items:center;min-height:44px;margin:6px 8px 0 0;padding:0 18px;'
                   'border-radius:999px;color:#fff;text-decoration:none;background:rgba(20,20,23,.74);'
                   'border:1px solid rgba(255,255,255,.09)}nav a:hover,.go:hover{background:rgba(255,255,255,.1)}'
                   'form{display:flex;flex-wrap:wrap;gap:8px;align-items:center}'
                   'input[type=search]{flex:1 1 14rem;min-height:44px;box-sizing:border-box;padding:0 14px;'
                   'border-radius:8px;border:1px solid rgba(255,255,255,.25);background:#141417;color:#fff;font:inherit}'
                   'button.go{font:inherit;cursor:pointer}'
                   'a:focus-visible,input:focus-visible,button:focus-visible{outline:2px solid #fff;outline-offset:2px}')
NOT_FOUND_STYLE_HASH = base64.b64encode(hashlib.sha256(NOT_FOUND_STYLE.encode()).digest()).decode()
# Ranks the precomputed version list by edit distance to the mistyped address. Without it the whole list stays visible.
NOT_FOUND_SCRIPT = (
    "(function(){var all=document.getElementById('all-versions'),box=document.getElementById('near'),"
    "list=document.getElementById('near-list');if(!all||!box||!list)return;"
    "var raw=decodeURIComponent(location.pathname).toLowerCase().replace(/^\\/+|\\/+$/g,'')"
    ".replace(/^versions\\//,'').replace(/\\.html$/,'').split('/')[0].slice(0,80);"
    "if(!raw)return;"
    "function dist(a,b){var p=[],i,j,c,t;for(j=0;j<=b.length;j++)p[j]=j;"
    "for(i=1;i<=a.length;i++){t=p[0];p[0]=i;for(j=1;j<=b.length;j++){c=p[j];"
    "p[j]=Math.min(p[j]+1,p[j-1]+1,t+(a.charAt(i-1)===b.charAt(j-1)?0:1));t=c;}}return p[b.length];}"
    "var items=[].slice.call(all.querySelectorAll('li')).map(function(li,n){"
    "return{li:li,n:n,d:dist(raw,li.getAttribute('data-slug'))};});"
    "items.sort(function(x,y){return x.d-y.d||x.n-y.n;});"
    "items.slice(0,5).forEach(function(x){list.appendChild(x.li.cloneNode(true));});"
    "box.hidden=false;})();")
NOT_FOUND_SCRIPT_HASH = base64.b64encode(hashlib.sha256(NOT_FOUND_SCRIPT.encode()).digest()).decode()
NOT_FOUND_CSP = (f"default-src 'none'; style-src 'sha256-{NOT_FOUND_STYLE_HASH}'; "
                 f"script-src 'sha256-{NOT_FOUND_SCRIPT_HASH}'; base-uri 'none'; form-action 'self'")
NEAREST_VERSIONS = 5


def nearest_slugs(address: str, slugs: list[str], count: int = NEAREST_VERSIONS) -> list[str]:
    """The ``count`` slugs nearest to the mistyped ``address`` by edit distance (the page script's reference)."""
    raw = address.lower().strip('/')
    raw = raw.removeprefix('versions/').removesuffix('.html').split('/')[0][:80]

    def distance(a: str, b: str) -> int:
        row = list(range(len(b) + 1))
        for i, x in enumerate(a, 1):
            diagonal, row[0] = row[0], i
            for j, y in enumerate(b, 1):
                diagonal, row[j] = row[j], min(row[j] + 1, row[j - 1] + 1, diagonal + (x != y))
        return row[-1]
    return [slug for _, _, slug in sorted((distance(raw, slug), n, slug) for n, slug in enumerate(slugs))][:count]


class LaunchFilesError(ValueError):
    """The staged site cannot receive its launch files safely."""


# ---- share-preview.png --------------------------------------------------------------------------------

def _colours(clip: dict) -> list[tuple[int, int, int]]:
    tags = clip.get('tags') if isinstance(clip.get('tags'), dict) else {}
    names = tags.get('palette') if isinstance(tags.get('palette'), list) else []
    return [PALETTE[name] for name in names if isinstance(name, str) and name in PALETTE]


def preview_panels(clips: list[dict]) -> list[tuple[tuple[int, int, int], tuple[int, int, int]]]:
    """Top and bottom colour of each preview panel: the first clips (in id order) that carry palette tags."""
    chosen = []
    for clip in sorted(clips, key=lambda item: item['id']):
        colours = _colours(clip)
        if colours:
            top = colours[0]
            bottom = colours[1] if len(colours) > 1 else tuple(channel // 3 for channel in top)
            chosen.append((top, bottom))
        if len(chosen) == PREVIEW_PANELS:
            break
    while len(chosen) < PREVIEW_PANELS:
        chosen.append(NEUTRAL)
    return chosen


def _png_chunk(kind: bytes, data: bytes) -> bytes:
    return struct.pack('>I', len(data)) + kind + data + struct.pack('>I', zlib.crc32(kind + data) & 0xffffffff)


def share_preview_png(clips: list[dict]) -> bytes:
    """Draw the 1200x630 preview: four panels of the library's colours, separated by the Studio's black."""
    width, height = SHARE_PREVIEW_SIZE
    panels = preview_panels(clips)
    span = (width - PREVIEW_GAP * (PREVIEW_PANELS - 1)) / PREVIEW_PANELS
    bounds = [(round(index * (span + PREVIEW_GAP)), round(index * (span + PREVIEW_GAP) + span))
              for index in range(PREVIEW_PANELS)]
    background = bytes(BACKGROUND)
    rows = []
    for y in range(height):
        share = y / (height - 1)
        row = bytearray(b'\x00')  # filter type: none
        cursor = 0
        for (left, right), (top, bottom) in zip(bounds, panels):
            row += background * (left - cursor)
            pixel = bytes(round(a + (b - a) * share) for a, b in zip(top, bottom))
            row += pixel * (right - left)
            cursor = right
        row += background * (width - cursor)
        rows.append(bytes(row))
    header = struct.pack('>IIBBBBB', width, height, 8, 2, 0, 0, 0)  # 8-bit RGB, no interlace
    return (b'\x89PNG\r\n\x1a\n' + _png_chunk(b'IHDR', header)
            + _png_chunk(b'IDAT', zlib.compress(b''.join(rows), 9)) + _png_chunk(b'IEND', b''))


def png_chunk_types(data: bytes) -> list[str]:
    """The chunk types of a PNG in order; raises when the file is not a well-formed PNG."""
    if not data.startswith(b'\x89PNG\r\n\x1a\n'):
        raise LaunchFilesError('not a PNG')
    kinds, offset = [], 8
    while offset < len(data):
        if offset + 12 > len(data):
            raise LaunchFilesError('truncated PNG chunk')
        (length,) = struct.unpack('>I', data[offset:offset + 4])
        kind = data[offset + 4:offset + 8]
        body = data[offset + 8:offset + 8 + length]
        (crc,) = struct.unpack('>I', data[offset + 8 + length:offset + 12 + length])
        if len(body) != length or zlib.crc32(kind + body) & 0xffffffff != crc:
            raise LaunchFilesError('corrupt PNG chunk')
        kinds.append(kind.decode('ascii'))
        offset += 12 + length
    if not kinds or kinds[0] != 'IHDR' or kinds[-1] != 'IEND':
        raise LaunchFilesError('PNG must start with IHDR and end with IEND')
    return kinds


# ---- 404.html and robots.txt --------------------------------------------------------------------------

def not_found_html() -> bytes:
    versions = [item for item in ENGINEERED_ITERATIONS if item.get('url')]
    rows = ''.join(f'<li data-slug="{escape(item["slug"].lower(), quote=True)}">'
                   f'<a href="/versions/{escape(item["slug"], quote=True)}/">{escape(item["title"])}</a></li>'
                   for item in versions)
    return ('<!doctype html>\n<html lang="en">\n<head>\n<meta charset="utf-8">\n'
            '<meta name="viewport" content="width=device-width,initial-scale=1">\n'
            f'<meta http-equiv="Content-Security-Policy" content="{NOT_FOUND_CSP}">\n'
            '<meta name="referrer" content="no-referrer">\n'
            '<meta name="robots" content="noindex">\n'
            '<meta name="theme-color" content="#0a0a0b">\n'
            '<title>Page not found · SIMVLTANEA</title>\n'
            f'<style>{NOT_FOUND_STYLE}</style>\n</head>\n<body>\n'
            '<header><a href="/">SIMVLTANEA</a></header>\n<main>\n'
            '<h1>Page not found</h1>\n'
            '<p>There is nothing at this address. The link may be mistyped or out of date.</p>\n'
            f'<p>{escape(WELCOME_LINE)}</p>\n'
            '<form action="/iterations.html" method="get" role="search">'
            '<label for="q">Search the versions</label>'
            '<input id="q" name="search" type="search" autocomplete="off" placeholder="Name, description, date, or revision">'
            '<button class="go" type="submit">Search</button></form>\n'
            '<nav aria-label="Where to go"><a href="/">Open the Studio</a><a href="/iterations.html">Iterations</a>'
            '<a href="/process.html">Process</a><a href="/not-recovered/">Not recovered</a></nav>\n'
            '<section id="near" hidden><h2>Closest versions to that address</h2><ul id="near-list"></ul></section>\n'
            '<section><h2>All versions</h2>'
            f'<ul id="all-versions">{rows}</ul></section>\n'
            f'</main>\n<script>{NOT_FOUND_SCRIPT}</script>\n</body>\n</html>\n').encode()


def robots_txt() -> bytes:
    return ('User-agent: *\nAllow: /\n\n' + robots_lines()).encode()


# ---- _headers ----------------------------------------------------------------------------------------

class _MetaPolicy(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.policies: list[str] = []

    def handle_starttag(self, tag, attrs):
        values = dict(attrs)
        if tag == 'meta' and (values.get('http-equiv') or '').lower() == 'content-security-policy':
            self.policies.append(values.get('content') or '')


def meta_policies(html: str) -> list[str]:
    """Every Content-Security-Policy a page declares in a meta tag, in document order."""
    parser = _MetaPolicy()
    parser.feed(html)
    parser.close()
    return parser.policies


def request_paths(name: str) -> list[str]:
    """The URL paths Pages answers with the staged file ``name`` (with and without its pretty-URL form)."""
    path = PurePosixPath(name)
    if path.name == 'index.html':
        folder = '' if str(path.parent) == '.' else f'{path.parent.as_posix()}/'
        return [f'/{folder}', f'/{name}']
    if path.suffix == '.html':
        return [f'/{name[:-len(".html")]}', f'/{name}']
    return [f'/{name}']


def header_rules(site: Path) -> list[tuple[str, list[tuple[str, str]]]]:
    """The ``_headers`` rules for the staged ``site``: (path pattern, [(header, value), ...])."""
    site = Path(site)
    rules: list[tuple[str, list[tuple[str, str]]]] = [
        ('/*', [('X-Content-Type-Options', NOSNIFF), ('Referrer-Policy', REFERRER_POLICY),
                ('Permissions-Policy', PERMISSIONS_POLICY)]),
        ('/library/clips/*', [('Cache-Control', IMMUTABLE_CACHE)]),
        ('/library/manifest.json', [('Cache-Control', REVALIDATE_CACHE)]),
        # Historical iterations are pages and their own scripts, none content-addressed.
        ('/iterations/*', [('Cache-Control', REVALIDATE_CACHE)]),
    ]
    # The offline worker (#244), its registration and the web app manifest: revalidated on every load, so the
    # next visit after a deploy sees the new worker and its new cache name at once.
    rules.extend((f'/{name}', [('Cache-Control', REVALIDATE_CACHE)]) for name in OFFLINE_REVALIDATED
                 if (site / name).is_file())
    pages = sorted(path.relative_to(site).as_posix() for path in site.rglob('*.html') if path.is_file())
    embeddable = {item['url'] + 'index.html' for item in ENGINEERED_ITERATIONS
                  if item.get('url', '').startswith('iterations/')}
    # Preserved originals are implementation details nested by a replay. Compact route-shape rules keep
    # them from becoming independently frameable without spending Pages' 100-rule allowance on every file.
    rules.extend([
        ('/iterations/:slug/', [('Content-Security-Policy', 'frame-ancestors *')]),
        ('/iterations/:slug/index.html', [('Content-Security-Policy', 'frame-ancestors *')]),
        # An external embed nests the replay, which nests its original, so every ancestor must be allowed.
        ('/iterations/:slug/original/*', [('Content-Security-Policy', 'frame-ancestors *')]),
    ])
    for name in pages:
        policies = meta_policies((site / name).read_text(encoding='utf-8'))
        if len(policies) > 1:
            raise LaunchFilesError(f'{name} declares more than one Content-Security-Policy')
        # Same-origin framing stays open (the shell mounts Watch and Compose); external framing is denied.
        framing = "frame-ancestors 'self'"
        # The wildcard above supplies framing for nested originals; their own meta policy remains enforced.
        if '/original/' in name or name in embeddable:
            headers = []
        else:
            policy = (policies[0].rstrip().rstrip(';') + '; ' + framing) if policies else framing
            headers = [('Content-Security-Policy', policy)]
        if not name.startswith('iterations/'):
            headers.append(('Cache-Control', REVALIDATE_CACHE))
        if headers:
            rules.extend((path, headers) for path in request_paths(name))
    if len(rules) > MAX_HEADER_RULES:
        rules = _compact_directory_rules(rules, pages)
    return rules


def _compact_directory_rules(rules, pages):
    """Fold the ``/dir/`` and ``/dir/index.html`` rules of a directory whose only page is its index into ``/dir/*``.

    Used only when the per-page rules would exceed Pages' limit. The two rules of such a directory carry the
    same headers, so one splat gives the page the same policy and the directory's few static assets (such as
    preview images) a revalidating cache, which is the same policy the rest of the site already gets.
    """
    by_dir: dict[str, list[str]] = {}
    for name in pages:
        by_dir.setdefault(PurePosixPath(name).parent.as_posix(), []).append(name)
    foldable = {folder for folder, names in by_dir.items()
                if folder != '.' and not folder.startswith('iterations') and not folder.startswith('versions')
                and names == [f'{folder}/index.html']
                and not any(other != folder and other.startswith(folder + '/') for other in by_dir)}
    folded: dict[str, tuple[str, list]] = {}
    out = []
    for pattern, headers in rules:
        folder = next((f for f in foldable if pattern in (f'/{f}/', f'/{f}/index.html')), None)
        if folder is None:
            out.append((pattern, headers))
        elif folder not in folded:
            folded[folder] = (f'/{folder}/*', headers)
            out.append(folded[folder])
    return out


def headers_text(rules: list[tuple[str, list[tuple[str, str]]]]) -> bytes:
    if len(rules) > MAX_HEADER_RULES:
        raise LaunchFilesError(f'_headers needs {len(rules)} rules; Pages reads at most {MAX_HEADER_RULES}')
    lines = []
    for pattern, headers in rules:
        lines.append(pattern)
        lines.extend(f'  {name}: {value}' for name, value in headers)
        lines.append('')
    if any(len(line) > MAX_HEADER_LINE or '\n' in line or '\r' in line for line in lines):
        raise LaunchFilesError('_headers line is too long or holds a line break')
    return '\n'.join(lines).encode()


def parse_headers(text: str) -> list[tuple[str, list[tuple[str, str]]]]:
    """Read a ``_headers`` file the way Pages does: a path line, then indented ``Name: value`` lines."""
    rules: list[tuple[str, list[tuple[str, str]]]] = []
    for number, line in enumerate(text.splitlines(), 1):
        if not line.strip() or line.lstrip().startswith('#'):
            continue
        if not line[0].isspace():
            if not line.startswith('/'):
                raise LaunchFilesError(f'_headers line {number}: a rule must start with a path')
            rules.append((line.strip(), []))
            continue
        if not rules or ':' not in line:
            raise LaunchFilesError(f'_headers line {number}: header outside a rule or without a colon')
        name, value = line.strip().split(':', 1)
        if not name or not all(char.isalnum() or char == '-' for char in name):
            raise LaunchFilesError(f'_headers line {number}: invalid header name')
        rules[-1][1].append((name, value.strip()))
    return rules


def pattern_matches(pattern: str, path: str) -> bool:
    """Pages path matching: literal segments, ``*`` splat (any characters) and ``:name`` placeholders."""
    if '*' in pattern:
        head, _, tail = pattern.partition('*')
        head_parts = head.split('/')
        # The head may hold ``:name`` placeholders; they match one non-empty segment each, as without a splat.
        if len(path.split('/')) < len(head_parts) or not all(
                part == actual or (part.startswith(':') and actual)
                for part, actual in zip(head_parts[:-1], path.split('/'))):
            return False
        last = path.split('/', len(head_parts) - 1)[len(head_parts) - 1]
        rest = path[len(path) - len(last):]
        return rest.startswith(head_parts[-1]) and path.endswith(tail) and len(rest) >= len(head_parts[-1]) + len(tail)
    pattern_parts, path_parts = pattern.split('/'), path.split('/')
    return len(pattern_parts) == len(path_parts) and all(
        part == actual or (part.startswith(':') and actual) for part, actual in zip(pattern_parts, path_parts))


def headers_for(rules: list[tuple[str, list[tuple[str, str]]]], path: str) -> dict[str, str]:
    """The headers Pages sends for ``path``: every matching rule, repeated headers joined with ', '."""
    combined: dict[str, list[str]] = {}
    for pattern, headers in rules:
        if pattern_matches(pattern, path):
            for name, value in headers:
                combined.setdefault(name.lower(), []).append(value)
    return {name: ', '.join(values) for name, values in combined.items()}


def check_single_sources(site: Path, rules: list[tuple[str, list[tuple[str, str]]]]) -> None:
    """Refuse a rule set where any staged file would receive the same header from two rules."""
    for path in sorted(site.rglob('*')):
        if not path.is_file():
            continue
        for request in request_paths(path.relative_to(site).as_posix()):
            seen: dict[str, str] = {}
            for pattern, headers in rules:
                if not pattern_matches(pattern, request):
                    continue
                for name, _ in headers:
                    if name.lower() in seen:
                        raise LaunchFilesError(f'{request} receives {name} from both {seen[name.lower()]} '
                                               f'and {pattern}')
                    seen[name.lower()] = pattern


# ---- assembly ----------------------------------------------------------------------------------------

def write_launch_files(site: Path, clips: list[dict]) -> None:
    """Write the launch files into the staged ``site``, refusing to replace anything already there."""
    site = Path(site)
    if site.is_symlink() or not site.is_dir():
        raise LaunchFilesError('site must be a staged directory')
    pages = public_pages()
    present = [name for name in (*LAUNCH_FILES, *pages) if (site / name).exists() or (site / name).is_symlink()]
    if present:
        raise LaunchFilesError(f'site already holds {", ".join(present)}')
    preview = share_preview_png(clips)
    if len(preview) > MAX_PREVIEW_BYTES:
        raise LaunchFilesError('share preview exceeds 1 MiB')
    (site / SHARE_PREVIEW_FILE).write_bytes(preview)
    (site / NOT_FOUND_FILE).write_bytes(not_found_html())
    (site / ROBOTS_FILE).write_bytes(robots_txt())
    for name, body in pages.items():
        destination = site / name
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(body)
    # The Atom feed and the sitemap read the staged pages and the version and process data; ``process_md`` is the
    # curated timeline (absent until it exists).
    write_feed_files(site, REPO_ROOT / LAYOUT.relative('docs') / 'PROCESS.md')
    write_versions_file(site)
    # The header rules are derived from the pages, the 404 page included, so _headers is written last.
    rules = header_rules(site)
    check_single_sources(site, rules)
    (site / HEADERS_FILE).write_bytes(headers_text(rules))


__all__ = ['LAUNCH_FILES', 'LaunchFilesError', 'PUBLIC_SITE_URL', 'header_rules', 'headers_for', 'headers_text',
           'meta_policies', 'not_found_html', 'parse_headers', 'pattern_matches', 'png_chunk_types',
           'preview_panels', 'request_paths', 'robots_txt', 'share_preview_png', 'write_launch_files']
