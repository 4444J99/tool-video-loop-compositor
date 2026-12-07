"""Render the public History map: process events and playable versions in one browsable archive.

The page is generated wholly from the two canonical datasets, ``config/process-timeline.json`` (through
``process_timeline.catalog_links``) and ``ENGINEERED_ITERATIONS``. It makes no chronology claim of its own: an
event lists exactly the versions the timeline already assigns to it, an event that cites no version and a
version that no event carries each get their own labelled section, and every event and playable version
appears exactly once. Dates are the datasets' oldest-first UTC dates.
"""
from __future__ import annotations

import base64
from html import escape
import hashlib

from simvltanea.browser import ENGINEERED_ITERATIONS
from tools.publishing.about_page import PUBLIC_ORIGIN, STYLE as BASE_STYLE
from tools.publishing.process_timeline import catalog_links, load_timeline

HISTORY_PATH = "history/index.html"
HISTORY_URL = PUBLIC_ORIGIN + "/history/"
HISTORY_TITLE = "History"
SECTION_LABELS = (("cited", "Events and the versions they cite"),
                  ("uncited-events", "Events that cite no version"),
                  ("uncited-versions", "Versions no event cites"))
STYLE = BASE_STYLE + """
.counts{color:var(--dim)}.jump{display:flex;flex-wrap:wrap;gap:8px 18px;padding:0;list-style:none}.jump li{margin:0}
.jump ul{display:inline;padding:0;list-style:none}.jump ul li{display:inline;margin:0 8px 0 0}
.archive{list-style:none;padding:0}.archive>li{padding:14px 0;border-bottom:1px solid #34363c}
.archive time{color:var(--link);font-variant-numeric:tabular-nums}.archive>li>strong{margin-left:.6em}
.archive .versions{margin:.4em 0 0;padding-left:1.3em}.empty{color:var(--dim)}
""".strip()
STYLE_HASH = base64.b64encode(hashlib.sha256(STYLE.encode()).digest()).decode()


def _event(entry: dict, versions: list[dict]) -> str:
    slug = entry["slug"]
    title = escape(entry["title"])
    nested = "".join(_version(item, "li") for item in versions)
    return (f'<li id="e-{escape(slug, quote=True)}"><time datetime="{entry["date"]}">{entry["date"]}</time>'
            f'<strong>{title}</strong> <a href="/process.html#{escape(slug, quote=True)}" aria-label="Process entry: {title}">Process entry</a>'
            + (f'<ul class="versions">{nested}</ul>' if nested else "") + "</li>")


def _version(item: dict, tag: str) -> str:
    slug = escape(item["slug"], quote=True)
    return (f'<{tag} id="v-{slug}"><time datetime="{item["date"]}">{item["date"]}</time> '
            f'<strong>{escape(item["title"])}</strong> '
            f'<a href="/versions/{slug}/" aria-label="Version page: {escape(item["title"], quote=True)}">Version page</a> · '
            f'<a href="/iterations.html#v-{slug}" aria-label="Catalog card: {escape(item["title"], quote=True)}">Catalog card</a></{tag}>')


def _grouped(rows: list[tuple[str, str]], prefix: str) -> tuple[str, list[tuple[str, str]]]:
    """Month-grouped list items (``(date, html)`` pairs, oldest first) and the (anchor, label) of each month."""
    html, months, current = [], [], None
    for date, item in rows:
        month = date[:7]
        if month != current:
            if current is not None:
                html.append("</ol>")
            current = month
            months.append((f"{prefix}-{month}", month))
            html.append(f'<h3 id="{prefix}-{month}">{month}</h3><ol class="archive">')
        html.append(item)
    if current is not None:
        html.append("</ol>")
    return "".join(html), months


def build_sections(entries: list[dict] | None = None, catalog: list[dict] | None = None) -> dict:
    """Partition every event and playable version, raising unless each lands exactly once."""
    entries = load_timeline() if entries is None else entries
    catalog = ENGINEERED_ITERATIONS if catalog is None else catalog
    carried = catalog_links(entries, catalog)
    playable = {item["slug"]: item for item in catalog if item.get("url")}
    seen: list[str] = []
    cited, uncited_events = [], []
    for entry, versions in zip(entries, carried):
        seen.extend(item["slug"] for item in versions)
        (cited if versions else uncited_events).append((entry, versions))
    if len(seen) != len(set(seen)):
        raise ValueError("a version is cited by more than one event")
    uncited_versions = [item for slug, item in playable.items() if slug not in set(seen)]
    if len({entry["slug"] for entry in entries}) != len(entries):
        raise ValueError("process event slugs must be unique")
    return {"cited": cited, "uncited-events": uncited_events, "uncited-versions": uncited_versions,
            "playable": len(playable), "events": len(entries)}


def render_history(entries: list[dict] | None = None, catalog: list[dict] | None = None) -> bytes:
    data = build_sections(entries, catalog)
    cited, uncited_events, uncited_versions = data["cited"], data["uncited-events"], data["uncited-versions"]
    cited_html, months = _grouped([(e["date"], _event(e, v)) for e, v in cited], "m")
    by_year: dict[str, list[tuple[str, str]]] = {}
    for anchor, month in months:
        by_year.setdefault(month[:4], []).append((anchor, month))
    jump = "".join(
        f'<li>{year}: <ul>' + "".join(f'<li><a href="#{anchor}">{label[5:]}</a></li>' for anchor, label in items)
        + "</ul></li>" for year, items in by_year.items())
    cited_versions = sum(len(v) for _, v in cited)
    counts = {"cited": f"{len(cited)} events, {cited_versions} versions",
              "uncited-events": f"{len(uncited_events)} events",
              "uncited-versions": f"{len(uncited_versions)} versions"}
    toc = "".join(f'<li><a href="#{key}">{label}</a> <span class="counts">({counts[key]})</span></li>'
                  for key, label in SECTION_LABELS)
    uncited_event_html = "".join(_event(e, []) for e, _ in uncited_events)
    uncited_version_html = "".join(_version(item, "li") for item in uncited_versions)
    empty = '<p class="empty">None: every item in this group is placed in the first section.</p>'
    sections = (
        f'<section aria-labelledby="cited"><h2 id="cited">{SECTION_LABELS[0][1]} '
        f'<span class="counts">({counts["cited"]})</span></h2>{cited_html or empty}</section>'
        f'<section aria-labelledby="uncited-events"><h2 id="uncited-events">{SECTION_LABELS[1][1]} '
        f'<span class="counts">({counts["uncited-events"]})</span></h2>'
        + (f'<ol class="archive">{uncited_event_html}</ol>' if uncited_event_html else empty) + '</section>'
        f'<section aria-labelledby="uncited-versions"><h2 id="uncited-versions">{SECTION_LABELS[2][1]} '
        f'<span class="counts">({counts["uncited-versions"]})</span></h2>'
        + (f'<ol class="archive">{uncited_version_html}</ol>' if uncited_version_html else empty) + '</section>')
    nav = "".join(
        f'<a href="{href}"' + (' aria-current="page"' if name == "history" else "") + f'>{label}</a>'
        for name, label, href in (("about", "About", "/about/"), ("studio", "Studio", "/#watch"),
                                  ("versions", "Versions", "/iterations.html"),
                                  ("process", "Process", "/process.html"), ("history", "History", "/history/"),
                                  ("terms", "Terms", "/terms/"),
                                  ("not-recovered", "Not recovered", "/not-recovered/")))
    csp = f"default-src 'none'; img-src 'self'; style-src 'sha256-{STYLE_HASH}'; base-uri 'none'; form-action 'none'"
    intro = (f'This map lists {data["events"]} process events and {data["playable"]} playable versions from the '
             'Process timeline and the Iterations catalog, oldest first by UTC date. Each event shows the versions '
             'the timeline already assigns to it; nothing is dated or grouped here that those two records do not say.')
    return (f'<!doctype html>\n<html lang="en"><head><meta charset="utf-8">\n'
            f'<meta name="viewport" content="width=device-width,initial-scale=1">\n'
            f'<meta http-equiv="Content-Security-Policy" content="{csp}">\n'
            f'<link rel="canonical" href="{HISTORY_URL}">\n'
            '<link rel="alternate" type="application/atom+xml" title="SIMVLTANEA versions and process" href="/feed.xml">'
            '<link rel="sitemap" type="application/xml" href="/sitemap.xml">\n'
            f'<title>{HISTORY_TITLE} · SIMVLTANEA</title><style>{STYLE}</style></head>\n'
            f'<body><header><strong class="brand">SIMVLTANEA</strong><nav aria-label="Main navigation">{nav}</nav></header>\n'
            f'<main><h1>{HISTORY_TITLE}</h1><p>{intro}</p>'
            f'<nav aria-label="Sections"><ul class="jump">{toc}</ul></nav>'
            f'<nav aria-label="Jump to a year and month"><ul class="jump">{jump}</ul></nav>'
            f'{sections}</main><footer>SIMVLTANEA</footer></body></html>\n').encode()
