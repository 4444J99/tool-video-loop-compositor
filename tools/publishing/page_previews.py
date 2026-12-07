#!/usr/bin/env python3
"""Link-preview tags and a title card for every public page the site build emits outside the Studio (#373).

The Studio pages (``watch.html``, ``index.html``, ``lab.html``, ``workspace.html``, ``check.html``) write their own
tags (``simvltanea.browser.share_meta``) and share ``share-preview.png``. Every *other* page of the built site, the
Iterations catalog, each version's replay page, and any page added later (the versions, process and about pages), is
found by walking the built directory, never from a list, and gets:

* ``<meta name="description">``, Open Graph and Twitter card tags, and ``<link rel="canonical">``, all with
  absolute URLs on the public site (link previews need absolute URLs);
* ``previews/<page>.png``, a 1200×630 card drawn at build time from the page's own heading: the project name, then
  the heading in a built-in bitmap font on the Studio's background. No photograph, no clip, no text chunk: only
  IHDR, IDAT and IEND. The same page always gives the same bytes.

A page that already carries a tag keeps it (a page may write its own description); only the missing tags are
added. Frozen archived pages (anything under an ``original/`` folder, kept byte for byte from the revision they
preserve), the 404 page and any page marked ``noindex`` are left alone.

``preview_problems`` reads a built site back the way a link-preview crawler does and names every page whose tags
are missing, relative, inconsistent, or whose image is not a valid PNG of the advertised size.
Standard library only.
"""
from __future__ import annotations

from html import escape
from html.parser import HTMLParser
from pathlib import Path, PurePosixPath
import re
import struct
import zlib

from simvltanea.browser import (ENGINEERED_ITERATIONS, PUBLIC_SITE_URL, SHARE_PREVIEW_SIZE, WELCOME_LINE,
                                meta_html, share_tags)
from tools.publishing.site_feeds import page_url

PREVIEW_DIR = 'previews'
NOT_FOUND = '404.html'
# The Studio's own pages: they write their own tags and have their own accessibility audit.
STUDIO_PAGES = ('index.html', 'watch.html', 'lab.html', 'workspace.html', 'check.html')
FROZEN_FOLDER = 'original'
MAX_PREVIEW_BYTES = 1024 * 1024
MAX_DESCRIPTION = 200
SITE_NAME = 'SIMVLTANEA'
BACKGROUND = (10, 10, 11)  # the Studio's --bg
INK = (240, 240, 236)
MUTED = (150, 152, 158)
ACCENT = (222, 124, 46)
MARGIN = 80
EYEBROW_SCALE = 5
TITLE_SCALES = (10, 8, 6, 5)
LINE_GAP = 2  # rows of the 5x7 grid between two lines of the title
PNG_SIGNATURE = b'\x89PNG\r\n\x1a\n'


class PagePreviewError(ValueError):
    """A page cannot be given a faithful preview."""


# ---- the bitmap font: 5 columns by 7 rows, upper case only --------------------------------------------

from simvltanea.browser import GLYPHS, GLYPH_ROWS, SUBSTITUTES, drawable  # noqa: F401


def wrap(text: str, width: int, lines: int) -> list[str] | None:
    """``text`` broken into at most ``lines`` lines of at most ``width`` characters, or None when it cannot fit."""
    rows: list[str] = []
    current = ''
    for word in text.split(' '):
        while len(word) > width:  # a word wider than the card is broken
            if current:
                rows.append(current)
                current = ''
            rows.append(word[:width])
            word = word[width:]
        candidate = f'{current} {word}'.strip() if current else word
        if len(candidate) <= width:
            current = candidate
        else:
            rows.append(current)
            current = word
    if current:
        rows.append(current)
    return rows if len(rows) <= lines else None


def title_card_png(title: str) -> bytes:
    """A 1200×630 PNG: the project name above ``title``, in white on the Studio's background."""
    width, height = SHARE_PREVIEW_SIZE
    text = drawable(title) or '?'
    pixels = [[BACKGROUND] * width for _ in range(height)]

    def paint(x: int, y: int, w: int, h: int, colour: tuple[int, int, int]) -> None:
        for row in range(max(0, y), min(height, y + h)):
            pixels[row][max(0, x):min(width, x + w)] = [colour] * (min(width, x + w) - max(0, x))

    def draw(string: str, x: int, y: int, scale: int, colour: tuple[int, int, int]) -> None:
        for index, char in enumerate(string):
            for row, cells in enumerate(GLYPH_ROWS[char]):
                for column, cell in enumerate(cells):
                    if cell:
                        paint(x + (index * 6 + column) * scale, y + row * scale, scale, scale, colour)

    paint(0, 0, 16, height, ACCENT)
    draw(SITE_NAME, MARGIN, MARGIN, EYEBROW_SCALE, MUTED)
    top = MARGIN + 7 * EYEBROW_SCALE + 60
    for scale in TITLE_SCALES:
        columns = (width - 2 * MARGIN + scale) // (6 * scale)
        budget = (height - top - MARGIN) // ((7 + LINE_GAP) * scale)
        lines = wrap(text, columns, budget)
        if lines:
            break
    else:  # at the smallest size, cut the title and say so
        scale = TITLE_SCALES[-1]
        columns = (width - 2 * MARGIN + scale) // (6 * scale)
        budget = (height - top - MARGIN) // ((7 + LINE_GAP) * scale)
        words = text
        while True:
            lines = wrap(words + '...', columns, budget)
            if lines or not words:
                break
            words = words[:-1].rstrip()
        lines = lines or ['...']
    for index, line in enumerate(lines):
        draw(line, MARGIN, top + index * (7 + LINE_GAP) * scale, scale, INK)
    raw = b''.join(b'\x00' + b''.join(bytes(pixel) for pixel in row) for row in pixels)

    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack('>I', len(data)) + kind + data + struct.pack('>I', zlib.crc32(kind + data) & 0xFFFFFFFF)

    return (PNG_SIGNATURE + chunk(b'IHDR', struct.pack('>IIBBBBB', width, height, 8, 2, 0, 0, 0))
            + chunk(b'IDAT', zlib.compress(raw, 9)) + chunk(b'IEND', b''))


def _rgb_png(data: bytes) -> tuple[int, int, list[list[tuple[int, int, int]]]]:
    """Decode the non-interlaced RGB stills emitted by ``version_stills``."""
    if not data.startswith(PNG_SIGNATURE):
        raise PagePreviewError('version still is not a PNG')
    width, height, depth, colour, compression, filtering, interlace = struct.unpack('>IIBBBBB', data[16:29])
    if depth != 8 or colour not in (2, 3) or (compression, filtering, interlace) != (0, 0, 0):
        raise PagePreviewError('version still must be an 8-bit non-interlaced RGB or indexed PNG')
    offset, compressed, palette = 8, bytearray(), []
    while offset < len(data):
        length = struct.unpack('>I', data[offset:offset + 4])[0]
        kind = data[offset + 4:offset + 8]
        if kind == b'IDAT':
            compressed.extend(data[offset + 8:offset + 8 + length])
        elif kind == b'PLTE':
            payload = data[offset + 8:offset + 8 + length]
            palette = [tuple(payload[x:x + 3]) for x in range(0, len(payload), 3)]
        offset += length + 12
    channels = 3 if colour == 2 else 1
    raw, stride, rows, previous = zlib.decompress(compressed), width * channels, [], bytearray(width * channels)
    if len(raw) != height * (stride + 1):
        raise PagePreviewError('version still has an invalid scanline length')
    for y in range(height):
        method = raw[y * (stride + 1)]
        source = raw[y * (stride + 1) + 1:(y + 1) * (stride + 1)]
        row = bytearray(stride)
        for x, value in enumerate(source):
            left, up = (row[x - channels] if x >= channels else 0), previous[x]
            upper_left = previous[x - channels] if x >= channels else 0
            if method == 0:
                predictor = 0
            elif method == 1:
                predictor = left
            elif method == 2:
                predictor = up
            elif method == 3:
                predictor = (left + up) // 2
            elif method == 4:
                estimate = left + up - upper_left
                distances = abs(estimate - left), abs(estimate - up), abs(estimate - upper_left)
                predictor = (left, up, upper_left)[distances.index(min(distances))]
            else:
                raise PagePreviewError('version still uses an unknown PNG filter')
            row[x] = (value + predictor) & 255
        rows.append(([tuple(row[x:x + 3]) for x in range(0, stride, 3)] if colour == 2 else
                     [palette[index] for index in row]))
        previous = row
    return width, height, rows


def version_card_png(still: bytes, title: str, date: str) -> bytes:
    """Compose a deterministic social card from a generated still, title and catalog date."""
    source_width, source_height, source = _rgb_png(still)
    width, height = SHARE_PREVIEW_SIZE
    # Fit the complete still above the text band. Cropping at a fixed source row used to cut controls and status
    # copy in half, which made the preview misrepresent an otherwise faithful capture.
    still_height = 380
    scale = min(width / source_width, still_height / source_height)
    drawn_width, drawn_height = int(source_width * scale), int(source_height * scale)
    left, top = (width - drawn_width) // 2, (still_height - drawn_height) // 2
    pixels = [[BACKGROUND] * width for _ in range(height)]
    for y in range(drawn_height):
        source_y = min(source_height - 1, int(y / scale))
        pixels[top + y][left:left + drawn_width] = [
            source[source_y][min(source_width - 1, int(x / scale))] for x in range(drawn_width)]

    def draw(string: str, x: int, y: int, scale: int, colour: tuple[int, int, int]) -> None:
        for index, char in enumerate(drawable(string)):
            for row, cells in enumerate(GLYPH_ROWS[char]):
                for column, cell in enumerate(cells):
                    if cell:
                        for py in range(y + row * scale, y + (row + 1) * scale):
                            start = x + (index * 6 + column) * scale
                            pixels[py][start:start + scale] = [colour] * scale

    draw(date, MARGIN, 420, 5, ACCENT)
    text = drawable(title)
    scale = next((size for size in (9, 8, 7, 6) if len(text) * 6 * size <= width - 2 * MARGIN), 5)
    draw(text, MARGIN, 500, scale, INK)
    raw = b''.join(b'\x00' + b''.join(bytes(pixel) for pixel in row) for row in pixels)

    def chunk(kind: bytes, payload: bytes) -> bytes:
        return struct.pack('>I', len(payload)) + kind + payload + struct.pack('>I', zlib.crc32(kind + payload) & 0xffffffff)
    return (PNG_SIGNATURE + chunk(b'IHDR', struct.pack('>IIBBBBB', width, height, 8, 2, 0, 0, 0))
            + chunk(b'IDAT', zlib.compress(raw, 9)) + chunk(b'IEND', b''))


def png_size(data: bytes) -> tuple[int, int] | None:
    """The (width, height) of a PNG whose chunks are only IHDR, IDAT and IEND, else None."""
    if not data.startswith(PNG_SIGNATURE) or data[12:16] != b'IHDR':
        return None
    kinds, offset = [], len(PNG_SIGNATURE)
    while offset + 8 <= len(data):
        length = struct.unpack('>I', data[offset:offset + 4])[0]
        kinds.append(data[offset + 4:offset + 8])
        offset += 12 + length
    if offset != len(data) or set(kinds) != {b'IHDR', b'IDAT', b'IEND'} or kinds[0] != b'IHDR' or kinds[-1] != b'IEND':
        return None
    return struct.unpack('>II', data[16:24])


# ---- reading a page -----------------------------------------------------------------------------------

class PageHead(HTMLParser):
    """What a link-preview crawler reads: title, headings, tags, the canonical link, and the page's own prose."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.title = ''
        self.h1: list[str] = []
        self.meta: dict[str, list[str]] = {}
        self.canonical: list[str] = []
        self.paragraphs: list[str] = []
        self._in: list[str] = []
        self._main = 0
        self._text: dict[str, list[str]] = {}
        self._label = False  # the open <p> is an eyebrow: a label above a heading, not prose

    def handle_starttag(self, tag, attrs):
        values = {key: value or '' for key, value in attrs}
        if tag == 'meta':
            key = values.get('property') or values.get('name')
            if key and 'content' in values:
                self.meta.setdefault(key.lower(), []).append(values['content'])
        elif tag == 'link' and 'canonical' in values.get('rel', '').lower().split():
            self.canonical.append(values.get('href', ''))
        elif tag in ('title', 'h1', 'p'):
            self._in.append(tag)
            self._text[tag] = []
            if tag == 'p':
                self._label = 'eyebrow' in values.get('class', '').lower().split()
        if tag == 'main':
            self._main += 1

    def handle_endtag(self, tag):
        if tag == 'main':
            self._main = max(0, self._main - 1)
        if self._in and self._in[-1] == tag:
            self._in.pop()
            text = ' '.join(''.join(self._text.pop(tag, [])).split())
            if tag == 'title' and not self.title:
                self.title = text
            elif tag == 'h1' and text:
                self.h1.append(text)
            elif tag == 'p' and text and self._main and not self._label:
                self.paragraphs.append(text)

    def handle_data(self, data):
        for tag in self._in:
            self._text[tag].append(data)


def read_page(path: Path) -> PageHead:
    parser = PageHead()
    parser.feed(path.read_text(encoding='utf-8'))
    parser.close()
    return parser


def is_public_page(site: Path, name: str) -> bool:
    """Whether the built page ``name`` is a public page outside the Studio: the pages that carry these tags."""
    posix = PurePosixPath(name)
    if name in STUDIO_PAGES or name == NOT_FOUND or FROZEN_FOLDER in posix.parts[:-1]:
        return False
    if posix.parts[0] == PREVIEW_DIR:
        return False
    page = read_page(Path(site) / name)
    return not any('noindex' in value.lower() for value in page.meta.get('robots', []))


def public_pages(site: Path) -> list[str]:
    """Every public page of the built ``site`` outside the Studio, found by walking it (sorted)."""
    site = Path(site)
    return sorted(name for name in (path.relative_to(site).as_posix() for path in site.rglob('*.html') if path.is_file())
                  if is_public_page(site, name))


def preview_file(name: str) -> str:
    """``previews/<slug>.png`` for the page ``name`` (``iterations/a/index.html`` becomes ``iterations-a``)."""
    posix = PurePosixPath(name)
    parts = list(posix.parent.parts) if posix.name == 'index.html' else [*posix.parent.parts, posix.stem]
    slug = re.sub(r'[^a-z0-9]+', '-', '-'.join(part for part in parts if part != '.').lower()).strip('-') or 'index'
    return f'{PREVIEW_DIR}/{slug}.png'


def describe(page: PageHead) -> str:
    """The page's own description, else its first paragraph of prose, else the project's one-line description."""
    for value in page.meta.get('description', []):
        if value.strip():
            return value.strip()
    for paragraph in page.paragraphs:
        if len(paragraph) >= 40:
            if len(paragraph) <= MAX_DESCRIPTION:
                return paragraph
            return paragraph[:MAX_DESCRIPTION].rsplit(' ', 1)[0].rstrip(',;:') + '…'
    return WELCOME_LINE


def card_title(page: PageHead) -> str:
    return next((heading for heading in page.h1 if page.title.endswith(heading)),
                page.h1[0] if page.h1 else page.title)


# ---- writing -------------------------------------------------------------------------------------------

def write_page_previews(site: Path) -> list[str]:
    """Add the missing preview tags to every public page of the staged ``site`` and write its title cards.

    Returns the pages that were changed. Refuses to replace a card that is already there."""
    site = Path(site)
    if site.is_symlink() or not site.is_dir():
        raise PagePreviewError('site must be a staged directory')
    changed, images = [], {}
    for name in public_pages(site):
        path = site / name
        page = read_page(path)
        if not page.title:
            raise PagePreviewError(f'{name} has no title to draw a preview from')
        declared_images = page.meta.get('og:image', [])
        version = next((item for item in ENGINEERED_ITERATIONS
                        if name == f'versions/{item["slug"]}/index.html' and item.get('url')), None)
        image = (declared_images[0][len(PUBLIC_SITE_URL):]
                 if len(declared_images) == 1 and declared_images[0].startswith(PUBLIC_SITE_URL)
                 else f'previews/version-{version["slug"]}.png' if version else preview_file(name))
        if image in images:
            raise PagePreviewError(f'{name} and {images[image]} would share the preview {image}')
        images[image] = name
        title = card_title(page)
        still = (site / 'visual-proof' / 'versions' / f'{version["slug"]}.png') if version else None
        alt = (f'{SITE_NAME} version {version["title"]}, {version["date"]}, over its captured still.'
               if still and still.is_file() else f'{SITE_NAME}: {title}.')
        tags = share_tags(page_url(name)[len(PUBLIC_SITE_URL):], title=page.title, description=describe(page), image=image,
                          alt=alt)
        missing = tuple(tag for tag in tags if tag[1].lower() not in page.meta)
        html = path.read_text(encoding='utf-8')
        lines = [meta_html(missing)] if missing else []
        if not page.canonical:
            lines.append(f'<link rel="canonical" href="{escape(page_url(name), quote=True)}">')
        if lines:
            head_end = re.search(r'</head\s*>', html, re.IGNORECASE)
            if not head_end:
                raise PagePreviewError(f'{name} has no </head> to add tags to')
            path.write_text(html[:head_end.start()] + '\n'.join(lines) + '\n' + html[head_end.start():], encoding='utf-8')
            changed.append(name)
        # A page may deliberately provide a prebuilt, page-specific preview (edition
        # diagrams do). Missing metadata still gets filled above, but that image is
        # preserved rather than silently replaced by a generic title card.
        if not declared_images or not (site / image).is_file():
            if (site / image).exists() or (site / image).is_symlink():
                raise PagePreviewError(f'site already holds {image}')
            if version:
                # Only local replays have reproducible, version-specific captures. An external deployment without
                # reviewed evidence gets an honest title card rather than an unrelated replay image.
                card = (version_card_png(still.read_bytes(), version['title'], version['date'])
                        if still and still.is_file() else title_card_png(title))
            else:
                card = title_card_png(title)
            if len(card) > MAX_PREVIEW_BYTES:
                raise PagePreviewError(f'{image} exceeds 1 MiB')
            (site / image).parent.mkdir(exist_ok=True)
            (site / image).write_bytes(card)
    return changed


# ---- reading back ---------------------------------------------------------------------------------------

def preview_problems(site: Path) -> list[str]:
    """What is wrong with the preview tags of the built ``site``, one sentence each (empty when it is sound)."""
    site = Path(site)
    problems = []
    claimed_images: dict[str, str] = {}
    for name in public_pages(site):
        page = read_page(site / name)
        url = page_url(name)

        def one(key: str) -> str:
            values = page.meta.get(key, [])
            if not values or not values[0].strip():
                problems.append(f'{name}: missing {key}')
                return ''
            if len(values) > 1:
                problems.append(f'{name}: {key} appears {len(values)} times')
            return values[0].strip()

        if len(page.canonical) != 1 or page.canonical[0] != url:
            problems.append(f'{name}: needs exactly one canonical link, the absolute {url}')
        for key in ('description', 'og:title', 'og:description', 'og:site_name', 'og:image:alt', 'twitter:title',
                    'twitter:description', 'twitter:image:alt'):
            one(key)
        if one('og:type') and page.meta['og:type'][0] != 'website':
            problems.append(f'{name}: og:type must be website')
        if one('og:url') and page.meta['og:url'][0] != url:
            problems.append(f'{name}: og:url must equal the canonical {url}')
        if one('twitter:card') and page.meta['twitter:card'][0] != 'summary_large_image':
            problems.append(f'{name}: twitter:card must be summary_large_image')
        for first, second in (('og:title', 'twitter:title'), ('og:description', 'twitter:description'),
                              ('og:image', 'twitter:image'), ('og:image:alt', 'twitter:image:alt'),
                              ('og:description', 'description')):
            if page.meta.get(first) and page.meta.get(second) and page.meta[first][0] != page.meta[second][0]:
                problems.append(f'{name}: {first} and {second} differ')
        image = one('og:image')
        if not image:
            continue
        if not image.startswith(PUBLIC_SITE_URL):
            problems.append(f'{name}: og:image must be an absolute URL on {PUBLIC_SITE_URL}')
            continue
        relative = image[len(PUBLIC_SITE_URL):]
        if relative in claimed_images:
            problems.append(f'{name}: og:image duplicates the card declared by {claimed_images[relative]}')
        else:
            claimed_images[relative] = name
        file = site / relative
        if PurePosixPath(relative).is_absolute() or '..' in PurePosixPath(relative).parts or not file.is_file():
            problems.append(f'{name}: og:image {image} maps to no built file')
            continue
        data = file.read_bytes()
        if png_size(data) != SHARE_PREVIEW_SIZE:
            problems.append(f'{name}: og:image {relative} is not a plain {SHARE_PREVIEW_SIZE[0]}x{SHARE_PREVIEW_SIZE[1]} PNG')
        elif len(data) > MAX_PREVIEW_BYTES:
            problems.append(f'{name}: og:image {relative} exceeds 1 MiB')
        if page.meta.get('og:image:width', [''])[0] != str(SHARE_PREVIEW_SIZE[0]) or \
                page.meta.get('og:image:height', [''])[0] != str(SHARE_PREVIEW_SIZE[1]):
            problems.append(f'{name}: og:image:width and og:image:height must state the image size')
    return problems


__all__ = ['PREVIEW_DIR', 'PagePreviewError', 'card_title', 'describe', 'drawable', 'STUDIO_PAGES', 'is_public_page', 'png_size',
           'preview_file', 'preview_problems', 'public_pages', 'read_page', 'title_card_png', 'version_card_png',
           'write_page_previews']
