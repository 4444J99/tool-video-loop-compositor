"""Adds a QR code of each version's stable link to its page, at build time (no network, no service)."""
from __future__ import annotations

from html import escape

from simvltanea.browser import ENGINEERED_ITERATIONS, PUBLIC_SITE_URL
from tools.publishing.qr_code import to_svg

MARKER = '<!-- version-qr -->'


def version_link(slug: str) -> str:
    """The stable absolute link of a version's own page."""
    return f'{PUBLIC_SITE_URL}versions/{slug}/'


def add_version_qr(pages: dict[str, bytes], records=ENGINEERED_ITERATIONS) -> dict[str, bytes]:
    """Return `pages` with a QR section in every version page plus its standalone `qr.svg` file."""
    result = dict(pages)
    for item in records:
        name = f'versions/{item["slug"]}/index.html'
        if name not in pages:
            continue
        html = pages[name].decode()
        if html.count(MARKER) != 1:
            raise ValueError(f'{name} must contain exactly one {MARKER} placeholder')
        link, title = version_link(item['slug']), item['title']
        alt = f'QR code for {title}: opens {link}'
        svg = to_svg(link, alt, f'Scan to open the {title} page of SIMVLTANEA.')
        section = (
            '<section class="qr" aria-labelledby="qr-heading"><h2 id="qr-heading">Scan to open this version</h2>'
            '<p>Put this code on a poster, slide or sticker and a phone opens this exact page. '
            f'It encodes <code>{escape(link)}</code>.</p>{svg}'
            f'<a href="qr.svg" download="{escape(item["slug"], quote=True)}-qr.svg">Download SVG</a></section>')
        result[name] = html.replace(MARKER, section).encode()
        result[f'versions/{item["slug"]}/qr.svg'] = svg.encode()
    return result
