"""Build the public, text-only history map from the two canonical histories."""
from __future__ import annotations

from collections import defaultdict
from html import escape

from simvltanea.browser import ENGINEERED_ITERATIONS, PUBLIC_SITE_URL
from tools.publishing.process_timeline import catalog_links, load_timeline, validate


def history_html(entries=None, records=ENGINEERED_ITERATIONS) -> bytes:
    """Return one oldest-first archive in which every event and playable version occurs once."""
    entries = load_timeline() if entries is None else list(entries)
    playable = [item for item in records if item.get("url")]
    validate(entries, playable)
    linked = catalog_links(entries, playable)
    used = {item["slug"] for group in linked for item in group}
    unmatched_versions = [item for item in playable if item["slug"] not in used]

    months: dict[str, list[tuple[dict, list[dict]]]] = defaultdict(list)
    for event, versions in zip(entries, linked):
        months[event["date"][:7]].append((event, versions))
    jumps = []
    jump_years: set[str] = set()
    for month in months:
        year, number = month.split("-")
        if year not in jump_years:
            jumps.append(f'<a href="#y-{year}">{year}</a>')
            jump_years.add(year)
        jumps.append(f'<a href="#m-{month}">{year}-{number}</a>')

    rows = []
    row_years: set[str] = set()
    for month, items in months.items():
        year = month[:4]
        year_anchor = '' if year in row_years else f'<span id="y-{year}" class="anchor" aria-hidden="true"></span>'
        row_years.add(year)
        rows.append(f'{year_anchor}<section aria-labelledby="m-{month}"><h2 id="m-{month}">{month}</h2><ol class="events">')
        for event, versions in items:
            evidence = " · ".join(
                f'<a href="{escape(link["url"] if "://" in link["url"] else "https://github.com/4444J99/tool-video-loop-compositor/blob/main/" + link["url"], quote=True)}">{escape(link["label"])}</a>'
                for link in event["evidence"])
            version_list = "".join(_version(item) for item in versions)
            rows.append(f'<li class="event" id="{escape(event["slug"], quote=True)}"><article>'
                        f'<p class="kind">Process event · <time datetime="{event["date"]}">{event["date"]}</time></p>'
                        f'<h3>{escape(event["title"])}</h3><p>{escape(event["body"])}</p>'
                        f'<p class="links">Evidence: {evidence}</p>'
                        f'<h4>Playable versions cited here ({len(versions)})</h4><ol class="versions">{version_list}</ol>'
                        f'<a class="permalink" href="#{escape(event["slug"], quote=True)}">Permanent link to this event</a>'
                        '</article></li>')
        rows.append('</ol></section>')

    unmatched_events = []  # Events are the archive spine, so none can be omitted from the dated map.
    unmatched_event_html = ''.join(f'<li><a href="#{e["slug"]}">{escape(e["title"])}</a></li>' for e in unmatched_events)
    unmatched_version_html = ''.join(_version(item) for item in unmatched_versions)
    canonical = PUBLIC_SITE_URL + 'history/'
    css = (':root{color-scheme:dark}*{box-sizing:border-box}body{margin:0;background:#101114;color:#eee;font:16px/1.6 system-ui,sans-serif}'
           'header,main,footer{max-width:920px;margin:auto;padding:20px 24px}header{display:flex;gap:18px;justify-content:space-between;align-items:center}'
           'nav{display:flex;gap:14px;flex-wrap:wrap}a{color:#b3e2be}h1{font-size:clamp(2.5rem,8vw,5rem);line-height:1}.summary,.kind{color:#b9bcc5}'
           '.jumps{padding:16px 0;border-block:1px solid #34363c}.jumps a{margin-right:14px}.events,.versions{padding-left:1.4rem}'
           '.event{margin:2rem 0}.event article{border-left:3px solid #52685a;padding-left:18px}.version{margin:1rem 0}.links{overflow-wrap:anywhere}'
           '.permalink{display:inline-block;min-height:44px;padding-top:9px}footer{border-top:1px solid #34363c}@media(max-width:650px){header{align-items:flex-start;flex-direction:column}}')
    return (f'<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
            f'<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; style-src \'unsafe-inline\'; base-uri \'none\'; form-action \'none\'">'
            f'<title>History map · SIMVLTANEA</title><link rel="canonical" href="{canonical}">'
            f'<link rel="alternate" type="application/atom+xml" title="SIMVLTANEA: versions and process" href="/feed.xml">'
            f'<link rel="sitemap" type="application/xml" href="/sitemap.xml"><style>{css}</style></head><body>'
            '<header><strong>SIMVLTANEA</strong><nav aria-label="Main navigation"><a href="/about/">About</a><a href="/#watch">Studio</a>'
            '<a href="/iterations.html">Versions</a><a href="/process.html">Process</a><a href="/history/" aria-current="page">History</a></nav></header>'
            f'<main><p class="kind">Public archive</p><h1>History map</h1><p class="summary">{len(entries)} process events and {len(playable)} playable versions, oldest first in UTC. '
            'Each item appears once; versions are placed beneath the process event that cites them.</p>'
            f'<nav class="jumps" aria-label="Jump to month">{"".join(jumps)}</nav>{"".join(rows)}'
            f'<section id="unmatched-versions"><h2>Versions not cited by a process event ({len(unmatched_versions)})</h2><ol class="versions">{unmatched_version_html}</ol>'
            + ('<p>Every playable version is cited by a process event.</p>' if not unmatched_versions else '') + '</section>'
            f'<section id="unmatched-events"><h2>Events outside the dated map ({len(unmatched_events)})</h2><ol>{unmatched_event_html}</ol>'
            + ('<p>Every process event is included in the dated map.</p>' if not unmatched_events else '') + '</section></main>'
            '<footer>Generated from the public process timeline and engineered iterations catalog.</footer></body></html>\n').encode()


def _version(item: dict) -> str:
    url = item["url"] if "://" in item["url"] else "/" + item["url"]
    slug = escape(item["slug"], quote=True)
    return (f'<li class="version" id="v-{slug}"><article><p class="kind">Playable version · '
            f'<time datetime="{item["date"]}">{item["date"]}</time></p><h5>{escape(item["title"])}</h5>'
            f'<p>{escape(item["description"])}</p><p><a href="{escape(url, quote=True)}">Play this version</a> · '
            f'<a href="/versions/{slug}/">Version record</a> · <a href="#v-{slug}">Permanent link</a></p></article></li>')
