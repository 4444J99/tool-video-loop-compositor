"""Replace the embed-snippet fallback with a factual catalog link (no invented playback).

Version pages ship a copyable iframe snippet. The sibling paragraph under that iframe is
what a host shows when the frame cannot load (network error, blocked third party, or a
missing preview). Keep it short: version name, date, and the permanent catalog entry.
"""
from __future__ import annotations

from html import escape

from simvltanea.browser import ENGINEERED_ITERATIONS, PUBLIC_SITE_URL


def catalog_permalink(slug: str) -> str:
    """Absolute permanent catalog card for one version."""
    return f'{PUBLIC_SITE_URL}iterations.html#v-{slug}'


def legacy_fallback_markup(item: dict) -> str:
    """The original sibling paragraph under the iframe (replay deep-link)."""
    replay_url = item['url'] if '://' in item['url'] else PUBLIC_SITE_URL + item['url']
    return (f'<p><a href="{escape(replay_url, quote=True)}">'
            f'Open the {escape(item["title"])} replay</a></p>')


def embed_fallback_markup(item: dict) -> str:
    """Short factual fallback: name, date, permanent catalog link — no invented playback."""
    return (f'<p>{escape(item["title"])} · {escape(item["date"])}. '
            f'If this frame cannot load, see the '
            f'<a href="{escape(catalog_permalink(item["slug"]), quote=True)}">'
            f'permanent catalog entry</a>.</p>')


def apply_embed_fallback(pages: dict[str, bytes],
                         records=ENGINEERED_ITERATIONS) -> dict[str, bytes]:
    """Rewrite each version page's escaped embed-snippet fallback in place."""
    result = dict(pages)
    for item in records:
        if not item.get('url'):
            continue
        name = f'versions/{item["slug"]}/index.html'
        if name not in pages:
            continue
        html = pages[name].decode()
        old = escape(legacy_fallback_markup(item))
        new = escape(embed_fallback_markup(item))
        count = html.count(old)
        if count != 1:
            raise ValueError(f'{name} must contain exactly one legacy embed fallback '
                             f'(found {count})')
        result[name] = html.replace(old, new, 1).encode()
    return result
