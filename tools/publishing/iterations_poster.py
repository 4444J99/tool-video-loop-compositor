"""Render the printable, script-free poster of every playable iteration.

The poster deliberately owns no version or milestone list.  Its rows come from
``ENGINEERED_ITERATIONS`` and its process count comes from
``config/process-timeline.json`` through :func:`load_timeline`.
"""
from __future__ import annotations

import base64
import hashlib
from html import escape

from simvltanea.browser import ENGINEERED_ITERATIONS, catalog_counts, verify_playable_progression
from tools.publishing.about_page import PUBLIC_ORIGIN
from tools.publishing.process_timeline import load_timeline

POSTER_PATH = "iterations-poster/index.html"
POSTER_URL = PUBLIC_ORIGIN + "/iterations-poster/"
DESCRIPTION = "A printable one-page poster of every playable SIMVLTANEA version, oldest first, each with its change and a permanent link."

# Physical type sizes and millimetre gutters make the result predictable on a
# press sheet.  A3/Tabloid has room for the complete grid; smaller paper may
# paginate the grid, while break-inside keeps a version intact.
STYLE = """
:root{color-scheme:light}*{box-sizing:border-box}html{background:#e9e9e9;color:#000;font-family:Arial,Helvetica,sans-serif}
body{max-width:1120px;margin:24px auto;padding:32px 38px;background:#fff;color:#000}
a{color:#000;text-decoration-thickness:1px;text-underline-offset:2px}a:focus-visible{outline:2px solid #000;outline-offset:2px}header{border-bottom:3px solid #000;padding-bottom:12px}
.eyebrow{margin:0 0 5px;font-size:12px;font-weight:700;letter-spacing:.16em;text-transform:uppercase}
h1{margin:0;font-size:36px;line-height:1;letter-spacing:-.035em}header p{margin:8px 0 0;font-size:14px}
ol{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:0 18px;margin:20px 0 16px;padding:0;list-style:none}
.iteration{break-inside:avoid;page-break-inside:avoid;border-top:1px solid #000;padding:7px 0 8px;min-width:0}
.iteration:first-child{border-top-width:3px}.number,.date{font-size:10px;font-weight:700;letter-spacing:.06em}
.number{float:right}.iteration h2{margin:3px 0;font-size:15px;line-height:1.08}.change{margin:0;font-size:10.5px;line-height:1.25}
.permalink{display:block;margin-top:4px;overflow-wrap:anywhere;font:9px/1.15 "Courier New",monospace}
footer{display:flex;justify-content:space-between;gap:18px;border-top:3px solid #000;padding-top:9px;font-size:10px;font-weight:700;letter-spacing:.04em}
@media(max-width:720px){body{margin:0;padding:22px}ol{grid-template-columns:1fr}footer{display:block}footer span{display:block;margin-top:4px}}
@media print{
 @page{margin:9mm}
 html,body{background:#fff}body{max-width:none;margin:0;padding:0}
 header{padding-bottom:2.5mm}h1{font-size:24pt}header p{margin-top:1.5mm;font-size:8pt}
 ol{grid-template-columns:repeat(3,minmax(0,1fr));gap:0 5mm;margin:4mm 0 3mm}
 .iteration{padding:1.5mm 0 1.7mm}.iteration h2{font-size:10pt}.change{font-size:7.2pt}.permalink{font-size:6.4pt}
 footer{padding-top:2mm;font-size:7pt}
}
""".strip()
STYLE_HASH = base64.b64encode(hashlib.sha256(STYLE.encode()).digest()).decode()


def _one_line_change(item: dict, first: bool) -> str:
    """Use the reviewed delta, or the first canonical description sentence."""
    if not first:
        return item["changed_from_previous"]
    description = item["description"].strip()
    end = description.find(". ")
    return description if end < 0 else description[:end + 1]


def render_poster(records=ENGINEERED_ITERATIONS, timeline: list[dict] | None = None) -> bytes:
    playable = list(verify_playable_progression(records))
    process = load_timeline() if timeline is None else timeline
    _, editions, repository_milestones = catalog_counts(records)
    rows = []
    for number, item in enumerate(playable, 1):
        slug = escape(item["slug"], quote=True)
        short_link = f"iterations.html#v-{item['slug']}"
        rows.append(
            f'<li class="iteration" data-version="{slug}"><article>'
            f'<span class="number">{number:02d}</span><time class="date" datetime="{item["date"]}">{item["date"]}</time>'
            f'<h2>{escape(item["title"])}</h2><p class="change">{escape(_one_line_change(item, number == 1))}</p>'
            f'<a class="permalink" href="/iterations.html#v-{slug}">{escape(short_link)}</a>'
            '</article></li>')
    csp = f"default-src 'none'; style-src 'sha256-{STYLE_HASH}'; base-uri 'none'; form-action 'none'"
    return (f'<!doctype html>\n<html lang="en"><head><meta charset="utf-8">\n'
            '<meta name="viewport" content="width=device-width,initial-scale=1">\n'
            f'<meta name="description" content="{escape(DESCRIPTION, quote=True)}">\n'
            f'<meta http-equiv="Content-Security-Policy" content="{csp}">\n'
            f'<link rel="canonical" href="{POSTER_URL}"><link rel="alternate" type="application/atom+xml" href="/feed.xml">\n'
            f'<title>Iterations poster · SIMVLTANEA</title><style>{STYLE}</style></head><body>\n'
            '<header><p class="eyebrow">SIMVLTANEA / version history</p><h1>Iterations poster</h1>'
            '<p>Every playable engineered version, oldest first. Print in portrait at actual size; black ink on white paper.</p></header>\n'
            f'<main><ol>{"".join(rows)}</ol></main>\n'
            f'<footer><span>{len(playable)} playable versions · {editions} editions · '
            f'{repository_milestones} repository milestones</span><span>{len(process)} process milestones · '
            '<a href="/iterations.html">loop-compositor-studio.pages.dev/iterations.html</a></span></footer>\n'
            '</body></html>\n').encode()


__all__ = ["POSTER_PATH", "POSTER_URL", "STYLE", "render_poster"]
