"""Render one public page per project era: /iterations/era/<name>/.

Everything comes from the two canonical datasets. An era is opened by the Process timeline entry that carries an
``era`` field (``config/process-timeline.json``); it runs up to the date of the next such entry. A catalog record
(``ENGINEERED_ITERATIONS``) or timeline event belongs to the one era whose window holds its UTC date, so every
record lands in exactly one era and the counts add up to the catalog totals. The cards are the catalog's own
(``browser_shell._iteration_cards``) with their links made site-absolute and the script-only copy button dropped.
"""
from __future__ import annotations

import base64
import hashlib
from html import escape
import re

from simvltanea.browser import ENGINEERED_ITERATIONS, iteration_cards
from tools.publishing.about_page import PUBLIC_ORIGIN, STYLE as BASE_STYLE
from tools.publishing.process_timeline import load_timeline

ERA_ROOT = "iterations/era/"
CARD_STYLE = """
.eras{display:flex;flex-wrap:wrap;gap:8px 18px;padding:0;list-style:none}.eras li{margin:0}.counts{color:var(--dim)}
.intro-card{padding:14px 18px;border-left:3px solid #78987f;background:#151a17}.intro-card time{color:var(--link);font-variant-numeric:tabular-nums}
.events{list-style:none;padding:0}.events li{padding:10px 0;border-bottom:1px solid #34363c}.events time{color:var(--link);font-variant-numeric:tabular-nums;margin-right:.6em}
.cards{display:grid;grid-template-columns:repeat(auto-fill,minmax(280px,1fr));gap:16px;padding:0;list-style:none}
.iteration{display:flex;flex-direction:column;padding:22px;border:1px solid #343840;border-radius:10px;background:#191b20;min-width:0;margin:0}
.iteration h2{margin:0 0 10px;font-size:1.25rem}.iteration p{margin:0 0 14px}
.iteration-still,.edition-diagram{display:block;width:480px;max-width:100%;margin:0 0 16px;border-radius:6px;background:#08090b}
.iteration-still{height:auto;aspect-ratio:16/9;object-fit:cover}.edition-diagram{height:auto;object-fit:contain}
.version-meta{display:flex;justify-content:space-between;gap:10px;flex-wrap:wrap;color:#a5a8b1;font-size:12px}
.capability-badges{display:flex;flex-wrap:wrap;gap:6px;margin:8px 0;padding:0;list-style:none}.capability-badges li{margin:0;padding:3px 9px;border:1px solid #78987f;border-radius:999px;background:#151a17;color:#d6f7dc;font-size:12px;font-weight:700}
.capability-none,.source{color:#a5a8b1;font-size:13px}.not-playable{color:#d6f7dc}
.availability{margin:-6px 0 14px!important;padding:9px 11px;border-left:3px solid #78987f;background:#202c25;font-size:13px}.availability strong{color:#d6f7dc}
.iteration-open{display:flex;align-items:center;justify-content:space-between;min-height:44px;margin-top:auto;padding:0 14px;border:1px solid #78987f;border-radius:6px;background:#202c25;text-decoration:none}
.neighbours{display:grid;grid-template-columns:1fr 1fr;gap:14px;margin:42px 0 24px;padding-top:24px;border-top:1px solid #343840}
.neighbours a{padding:14px;border:1px solid #343840;border-radius:7px;text-decoration:none}.neighbours .next{text-align:right}
@media(max-width:560px){.neighbours{grid-template-columns:1fr}.neighbours .next{text-align:left}}
""".strip()
STYLE = BASE_STYLE + "\n" + CARD_STYLE
STYLE_HASH = base64.b64encode(hashlib.sha256(STYLE.encode()).digest()).decode()
_RELATIVE = re.compile(r'(?P<attr>href|data-src)="(?![a-z][a-z0-9+.-]*:|[#/])')
_COPY_TOOL = re.compile(r'<div class="permalink-tools">.*?</div>', re.S)


def era_path(slug: str) -> str:
    return f"{ERA_ROOT}{slug}/index.html"


def era_url(slug: str) -> str:
    return f"{PUBLIC_ORIGIN}/{ERA_ROOT}{slug}/"


def build_eras(entries: list[dict] | None = None, catalog: list[dict] | None = None) -> list[dict]:
    """Return the eras oldest first, each with its opening entry, events and catalog records."""
    entries = load_timeline() if entries is None else entries
    catalog = ENGINEERED_ITERATIONS if catalog is None else catalog
    openers = [entry for entry in entries if "era" in entry]
    if not openers or openers[0] is not entries[0]:
        raise ValueError("the first timeline entry must open an era")
    eras = []
    for index, opener in enumerate(openers):
        end = openers[index + 1]["date"] if index + 1 < len(openers) else "9999-12-31"
        eras.append({"slug": opener["era"]["slug"], "name": opener["era"]["name"], "start": opener["date"],
                     "end": end, "opening": opener,
                     "events": [e for e in entries if opener["date"] <= e["date"] < end],
                     "records": sorted((r for r in catalog if opener["date"] <= r["date"] < end),
                                       key=lambda r: r["date"])})
    placed = [r["slug"] for era in eras for r in era["records"]]
    if sorted(placed) != sorted(r["slug"] for r in catalog) or len(set(placed)) != len(placed):
        raise ValueError("every catalog entry must belong to exactly one era")
    if sum(len(era["events"]) for era in eras) != len(entries):
        raise ValueError("every timeline event must belong to exactly one era")
    return eras


def _named(card: str) -> str:
    """Give a card's repeated link texts the card's title, so no two links share a name but not a target."""
    title = re.search(r'<h2>.*?>([^<]*)</a></h2>|<h2>([^<]*)</h2>', card)
    name = (title.group(1) or title.group(2)) if title else ""
    label = f' aria-label="{{}}: {name}"'
    card = re.sub(r'(<a class="change-link")', lambda m: m.group(1) + label.format("What changed"), card)
    card = re.sub(r'(<a class="version-detail")', lambda m: m.group(1) + label.format("Caption, how to use it, and embed"), card)
    return card


def _cards(records: list[dict]) -> str:
    html = "\n".join(_named(card) for card in iteration_cards(records).split("\n"))
    html = _COPY_TOOL.sub("", html)
    html = _RELATIVE.sub(lambda m: f'{m["attr"]}="/', html)
    html = re.sub(r' data-src="', ' src="', html)
    html = re.sub(r' data-search="[^"]*"', "", html)
    return html


def _count_text(era: dict) -> str:
    records = era["records"]
    playable = sum(1 for r in records if r.get("url"))
    editions = sum(1 for r in records if r["kind"] == "edition")
    milestones = sum(1 for r in records if r["kind"] == "tag")
    return (f'{len(era["events"])} process events, {playable} playable versions, '
            f'{editions} editions, {milestones} repository milestones')


def render_era(eras: list[dict], index: int) -> bytes:
    era = eras[index]
    opening = era["opening"]
    name = escape(era["name"])
    title = f"{era['name']} era"
    nav = "".join(
        f'<a href="{href}"' + (' aria-label="Studio: watch the loops"' if label == "Studio" else "") + f'>{label}</a>'
        for label, href in (("About", "/about/"), ("Studio", "/#watch"), ("Versions", "/iterations.html"),
                            ("Process", "/process.html"), ("History", "/history/"), ("Terms", "/terms/"),
                            ("Not recovered", "/not-recovered/")))
    jump = "".join(f'<li><a href="/{ERA_ROOT}{e["slug"]}/"' + (' aria-current="page"' if e is era else "")
                   + f'>{escape(e["name"])}</a></li>' for e in eras)
    events = "".join(
        f'<li><time datetime="{e["date"]}">{e["date"]}</time><strong>{escape(e["title"])}</strong> '
        f'<a href="/process.html#{escape(e["slug"], quote=True)}" '
        f'aria-label="Process entry: {escape(e["title"], quote=True)}">Process entry</a></li>' for e in era["events"])
    cards = (f'<ul class="cards">{_cards(era["records"])}</ul>' if era["records"] else
             '<p class="empty">The Iterations catalog holds no version or milestone from this era. '
             'The process events above are its record.</p>')
    prev_link = (f'<a class="prev" rel="prev" href="/{ERA_ROOT}{eras[index - 1]["slug"]}/">'
                 f'← Previous era: {escape(eras[index - 1]["name"])}</a>' if index else '<span></span>')
    next_link = (f'<a class="next" rel="next" href="/{ERA_ROOT}{eras[index + 1]["slug"]}/">'
                 f'Next era: {escape(eras[index + 1]["name"])} →</a>' if index + 1 < len(eras) else '<span></span>')
    csp = f"default-src 'none'; img-src 'self'; style-src 'sha256-{STYLE_HASH}'; base-uri 'none'; form-action 'none'"
    end = "" if era["end"] == "9999-12-31" else f' It runs until {era["end"]}.'
    return (f'<!doctype html>\n<html lang="en"><head><meta charset="utf-8">\n'
            f'<meta name="viewport" content="width=device-width,initial-scale=1">\n'
            f'<meta http-equiv="Content-Security-Policy" content="{csp}">\n'
            f'<link rel="canonical" href="{era_url(era["slug"])}">\n'
            f'<title>{escape(title)} · SIMVLTANEA</title><style>{STYLE}</style></head>\n'
            f'<body><header><strong class="brand">SIMVLTANEA</strong><nav aria-label="Main navigation">{nav}</nav></header>\n'
            f'<main><h1>{name}</h1>'
            f'<nav aria-label="Eras"><ul class="eras">{jump}</ul></nav>'
            f'<div class="intro-card"><p><time datetime="{opening["date"]}">{opening["date"]}</time> '
            f'<strong>{escape(opening["title"])}</strong></p><p>{escape(opening["body"])}</p>'
            f'<p><a href="/process.html#{escape(opening["slug"], quote=True)}" '
            f'aria-label="Process entry: {escape(opening["title"], quote=True)} (era opening)">Process entry</a>.{end}</p></div>'
            f'<p class="counts">{_count_text(era)}.</p>'
            f'<h2>Process events</h2><ol class="events">{events}</ol>'
            f'<h2>Versions and milestones</h2>{cards}'
            f'<div class="neighbours">{prev_link}{next_link}</div></main><footer>SIMVLTANEA</footer></body></html>\n').encode()


def era_pages(entries: list[dict] | None = None, catalog: list[dict] | None = None) -> dict[str, bytes]:
    eras = build_eras(entries, catalog)
    return {era_path(era["slug"]): render_era(eras, i) for i, era in enumerate(eras)}
