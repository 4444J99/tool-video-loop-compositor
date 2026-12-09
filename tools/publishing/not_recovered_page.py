"""Render the public Not recovered page: versions and media whose replay or originals are not available.

The page is generated wholly from ``ENGINEERED_ITERATIONS`` and ``config/process-timeline.json``; it keeps
no list of its own. Each catalog entry is classified by :func:`recovery_status` from its own record:

* ``withheld``: an edition the catalog itself says is withheld (no public replay was built);
* ``substituted``: a replay, Studio or Lab version, which runs the archived code with today's public clips
  (``archive/engineered-iterations/README.md``: "Replays demonstrate historical software with available
  public media");
* ``unavailable``: any other entry with no playable version (an edition configuration or a repository tag).

Preserved websites (``deployment``) are the originals and are not listed. The 2017 TripTicks media comes
from the process timeline entry that already says it is unavailable. Nothing here claims more than those records.
"""
from __future__ import annotations

import base64
import hashlib
from html import escape

from simvltanea.browser import ENGINEERED_ITERATIONS
from tools.publishing.about_page import PUBLIC_ORIGIN, STYLE as BASE_STYLE
from tools.publishing.process_timeline import REPOSITORY, load_timeline

NOT_RECOVERED_PATH = "not-recovered/index.html"
NOT_RECOVERED_URL = PUBLIC_ORIGIN + "/not-recovered/"
TITLE = "Not recovered"
TRIPTICKS_SLUG = "p-tripticks-lineage"
SUBSTITUTED_KINDS = frozenset({"replay", "studio", "lab"})
SECTIONS = (
    ("withheld", "Withheld",
     "The catalog records these editions as withheld from the public catalog. No public replay was built."),
    ("substituted", "Replayed with today's public clips",
     "These replays run the archived code of the version, but with the public clips of the current library, "
     "not the clips that version first used. They show how the software worked; they do not recover "
     "the original arrangement or media."),
    ("unavailable", "No replay",
     "These records have no playable version here: an edition is recorded as its configuration only, "
     "and a repository milestone as its tag. No replay was built for them."),
)
STYLE = BASE_STYLE + """
.counts{color:var(--dim)}.jump{display:flex;flex-wrap:wrap;gap:8px 18px;padding:0;list-style:none}
.archive{list-style:none;padding:0}.archive>li{padding:14px 0;border-bottom:1px solid #34363c}
.archive time{color:var(--link);font-variant-numeric:tabular-nums}.archive>li>strong{margin-left:.6em}
.archive p{margin:.4em 0 0}
""".strip()
STYLE_HASH = base64.b64encode(hashlib.sha256(STYLE.encode()).digest()).decode()


def recovery_status(item: dict) -> str | None:
    """The record's own status, or ``None`` for an entry that is not substituted, withheld or unavailable."""
    if item.get("kind") == "deployment":
        return None
    if item.get("kind") == "edition" and "withheld" in item["description"].lower():
        return "withheld"
    if item.get("url"):
        return "substituted" if item["kind"] in SUBSTITUTED_KINDS else None
    return "unavailable"


def not_recovered(catalog=None) -> dict[str, list[dict]]:
    """Every listed catalog entry, grouped by status, in the catalog's own (oldest first) order."""
    catalog = ENGINEERED_ITERATIONS if catalog is None else catalog
    groups: dict[str, list[dict]] = {key: [] for key, _, _ in SECTIONS}
    for item in catalog:
        status = recovery_status(item)
        if status:
            groups[status].append(item)
    return groups


def _record_links(item: dict) -> str:
    slug = escape(item["slug"], quote=True)
    # Two withheld editions share a title, so each link names its record's date as well.
    title = escape(f'{item["title"]}, {item["date"]}', quote=True)
    links = []
    if item.get("url"):
        links.append(f'<a href="/versions/{slug}/" aria-label="Version page: {title}">Version page</a>')
    links.append(f'<a href="/iterations.html#v-{slug}" aria-label="Catalog card: {title}">Catalog card</a>')
    links.append(f'<a href="{REPOSITORY}/tree/{escape(item["revision"], quote=True)}" '
                 f'aria-label="Pinned source: {title}">Pinned source</a>')
    return " · ".join(links)


def _reason(item: dict, status: str) -> str:
    if status == "substituted":
        return ("Runs this version's archived code with the current public library's clips; "
                "its own first clips are not part of the replay.")
    if status == "withheld":
        return "The catalog says this edition is withheld from the public catalog; no public replay was built."
    if item["kind"] == "edition":
        return "Recorded as an edition configuration only; no replay was built."
    return "Recorded as a repository tag only; no replay was built."


def _row(item: dict, status: str) -> str:
    slug = escape(item["slug"], quote=True)
    return (f'<li id="n-{slug}"><time datetime="{item["date"]}">{item["date"]}</time>'
            f'<strong>{escape(item["title"])}</strong>'
            f'<p>{escape(_reason(item, status))}</p><p>{_record_links(item)}</p></li>')


def _tripticks(entries: list[dict]) -> str:
    entry = next((e for e in entries if e["slug"] == TRIPTICKS_SLUG), None)
    if entry is None:
        raise ValueError("the process timeline has no TripTicks entry")
    links = " · ".join(
        f'<a href="{escape(link["url"] if "://" in link["url"] else REPOSITORY + "/blob/main/" + link["url"], quote=True)}">'
        f'{escape(link["label"])}</a>' for link in entry["evidence"])
    return ('<section aria-labelledby="tripticks"><h2 id="tripticks">The 2017 artwork</h2>'
            f'<p>{escape(entry["body"].replace(chr(96), ""))}</p>'
            f'<p>Records: {links} · <a href="/process.html#{escape(entry["slug"], quote=True)}">Process entry</a></p></section>')


def render_not_recovered(catalog=None, entries: list[dict] | None = None) -> bytes:
    groups = not_recovered(catalog)
    entries = load_timeline() if entries is None else entries
    total = sum(len(items) for items in groups.values())
    toc = "".join(f'<li><a href="#{key}">{label}</a> <span class="counts">({len(groups[key])})</span></li>'
                  for key, label, _ in SECTIONS)
    sections = "".join(
        f'<section aria-labelledby="{key}"><h2 id="{key}">{label} <span class="counts">({len(groups[key])})</span></h2>'
        f'<p>{intro}</p>'
        + (f'<ol class="archive">{"".join(_row(item, key) for item in groups[key])}</ol>' if groups[key]
           else '<p class="empty">None.</p>') + '</section>'
        for key, label, intro in SECTIONS)
    nav = "".join(
        f'<a href="{href}"' + (' aria-current="page"' if name == "not-recovered" else "") + f'>{label}</a>'
        for name, label, href in (("about", "About", "/about/"), ("studio", "Studio", "/#watch"),
                                  ("versions", "Versions", "/iterations.html"),
                                  ("process", "Process", "/process.html"), ("history", "History", "/history/"),
                                  ("terms", "Terms", "/terms/"),
                                  ("not-recovered", TITLE, "/not-recovered/")))
    csp = f"default-src 'none'; img-src 'self'; style-src 'sha256-{STYLE_HASH}'; base-uri 'none'; form-action 'none'"
    intro = (f'{total} catalog entries have media or a replay that is withheld, substituted or unavailable. '
             'Each is listed with the reason its own record gives; nothing here claims more than those records. '
             'Preserved websites are the originals and are not listed.')
    return (f'<!doctype html>\n<html lang="en"><head><meta charset="utf-8">\n'
            f'<meta name="viewport" content="width=device-width,initial-scale=1">\n'
            f'<meta http-equiv="Content-Security-Policy" content="{csp}">\n'
            f'<link rel="canonical" href="{NOT_RECOVERED_URL}">\n'
            '<link rel="alternate" type="application/atom+xml" title="SIMVLTANEA versions and process" href="/feed.xml">'
            '<link rel="sitemap" type="application/xml" href="/sitemap.xml">\n'
            f'<title>{TITLE} · SIMVLTANEA</title><style>{STYLE}</style></head>\n'
            f'<body><header><strong class="brand">SIMVLTANEA</strong><nav aria-label="Main navigation">{nav}</nav></header>\n'
            f'<main><h1>{TITLE}</h1><p>{intro}</p>'
            f'<nav aria-label="Sections"><ul class="jump"><li><a href="#tripticks">The 2017 artwork</a></li>{toc}</ul></nav>'
            f'{_tripticks(entries)}{sections}</main><footer>SIMVLTANEA</footer></body></html>\n').encode()
