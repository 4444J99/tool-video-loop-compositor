"""Render the public Compare page: pick any two playable versions and see what changed between them.

The page is generated wholly from ``ENGINEERED_ITERATIONS`` (every ``changed_from_previous`` line) and
``config/process-timeline.json`` (through ``process_timeline.catalog_links``); it keeps no list of its own.
The default pair, the first and the latest playable version, is written into the HTML, so the page reads
without JavaScript. A small inline script (allowed by its CSP hash) reads ``?a=slug&b=slug`` and rewrites
the result for another pair, so every pair has a stable address that survives a reload. An unknown slug is
refused with a message and never rendered. The script's rules are the rules of ``compare_chain`` below.
"""
from __future__ import annotations

import base64
import hashlib
from html import escape
import json

from simvltanea.browser import ENGINEERED_ITERATIONS
from tools.publishing.about_page import PUBLIC_ORIGIN, STYLE as BASE_STYLE
from tools.publishing.process_timeline import catalog_links, load_timeline

COMPARE_PATH = "compare/index.html"
COMPARE_URL = PUBLIC_ORIGIN + "/compare/"
COMPARE_TITLE = "Compare two versions"
STYLE = BASE_STYLE + """
form.pick{display:flex;flex-wrap:wrap;gap:12px 24px;margin:24px 0}form.pick label{display:flex;flex-direction:column;gap:6px;color:var(--dim)}
select{background:var(--panel);color:var(--text);border:1px solid #34363c;border-radius:6px;padding:10px;font:inherit;max-width:100%}
select:focus-visible{outline:2px solid var(--link);outline-offset:3px}
.ends{display:grid;grid-template-columns:1fr 1fr;gap:16px}.ends>div{background:var(--panel);border-radius:8px;padding:4px 18px 14px}
.chain{list-style:none;padding:0}.chain>li{padding:12px 0;border-bottom:1px solid #34363c;color:var(--text)}
.chain time{color:var(--link);font-variant-numeric:tabular-nums;margin-right:.6em}.note{color:var(--dim)}.availability{margin:8px 0;padding:8px 10px;border-left:3px solid #78987f;background:#202c25;font-size:14px}.availability strong{color:var(--text)}.refusal{color:#ffb4a8}
@media(max-width:700px){.ends{grid-template-columns:1fr}}
""".strip()
STYLE_HASH = base64.b64encode(hashlib.sha256(STYLE.encode()).digest()).decode()

SCRIPT = """
(function(){
var d=JSON.parse(document.getElementById('compare-data').textContent),v=d.versions,idx=Object.create(null);
v.forEach(function(x,i){idx[x.slug]=i;});
var root=document.getElementById('result'),sa=document.getElementById('a'),sb=document.getElementById('b');
function t(s){return document.createTextNode(s);}
function el(n,c,x){var e=document.createElement(n);if(c)e.className=c;if(x!==undefined)e.appendChild(t(x));return e;}
function link(h,x,l){var a=el('a','',x);a.href=h;if(l)a.setAttribute('aria-label',l);return a;}
function card(x,role){var c=el('div');c.appendChild(el('h2','',role+': '+x.title));
 var p=el('p');p.appendChild(el('time','',x.date));p.appendChild(t(' '));c.appendChild(p);c.appendChild(el('p','',x.description));
 if(x.availability){var av=el('p','availability');av.appendChild(el('strong','',x.availability.status));av.appendChild(t(' \\u00b7 automated check '));
  var tm=el('time','',x.availability.last_verified);tm.setAttribute('datetime',x.availability.last_verified);av.appendChild(tm);c.appendChild(av);}
 var q=el('p');q.appendChild(link(x.replay,'Open the replay','Replay: '+x.title));q.appendChild(t(' · '));
 q.appendChild(link('/versions/'+x.slug+'/','Version page','Version page: '+x.title));c.appendChild(q);return c;}
function render(a,b){
 root.textContent='';
 if(!(a in idx)||!(b in idx)){var bad=a in idx?b:a;
  root.appendChild(el('p','refusal','There is no playable version called \\u201c'+bad+'\\u201d. Choose two versions from the lists.'));return false;}
 var i=idx[a],j=idx[b],swapped=i>j;if(swapped){var k=i;i=j;j=k;}
 var ends=el('div','ends');ends.appendChild(card(v[i],'Earlier'));ends.appendChild(card(v[j],'Later'));root.appendChild(ends);
 if(i===j){root.appendChild(el('p','note','These are the same version, so nothing differs between them.'));return true;}
 if(swapped)root.appendChild(el('p','note','Shown oldest first: the version you chose second is the earlier one.'));
 var n=j-i;root.appendChild(el('h2','','What changed ('+n+(n===1?' step':' steps')+')'));
 var ol=el('ol','chain');
 for(var m=i+1;m<=j;m++){var li=el('li'),x=v[m];li.appendChild(el('time','',x.date));li.appendChild(el('strong','',x.title));
  li.appendChild(el('p','',x.change));
  if(x.process){var s=el('p','note');s.appendChild(t('Process entry: '));s.appendChild(link('/process.html#'+x.process.slug,x.process.title));li.appendChild(s);}
  ol.appendChild(li);}
 root.appendChild(ol);return true;}
function fromAddress(){var q=new URLSearchParams(location.search);
 var a=q.get('a'),b=q.get('b');if(a===null&&b===null){a=d.first;b=d.latest;}else{a=a===null?d.first:a;b=b===null?d.latest:b;}
 if(a in idx)sa.value=a;if(b in idx)sb.value=b;render(a,b);}
function choose(){var u=new URL(location.href);u.searchParams.set('a',sa.value);u.searchParams.set('b',sb.value);
 history.replaceState(null,'',u);render(sa.value,sb.value);}
sa.addEventListener('change',choose);sb.addEventListener('change',choose);
document.getElementById('pick').addEventListener('submit',function(e){e.preventDefault();choose();});
fromAddress();
})();
""".strip()
SCRIPT_HASH = base64.b64encode(hashlib.sha256(SCRIPT.encode()).digest()).decode()


def playable(catalog: list[dict] | None = None) -> list[dict]:
    """Playable versions oldest first, in catalog order (the order the Iterations page lists them)."""
    catalog = ENGINEERED_ITERATIONS if catalog is None else catalog
    return [item for item in catalog if item.get("url")]


def _replay(item: dict) -> str:
    url = item["url"]
    return url if url.startswith(("https://", "http://")) else "/" + url.lstrip("/")


def compare_chain(a: str, b: str, catalog: list[dict] | None = None) -> dict:
    """The two versions (oldest first) and the ordered ``changed_from_previous`` steps from one to the other.

    Raises ``ValueError`` for a slug that is not a playable version. Choosing the same version twice
    gives an empty chain; choosing the pair the other way round gives the same answer.
    """
    items = playable(catalog)
    order = {item["slug"]: index for index, item in enumerate(items)}
    for slug in (a, b):
        if slug not in order:
            raise ValueError(f"unknown playable version: {slug}")
    low, high = sorted((order[a], order[b]))
    return {"earlier": items[low], "later": items[high], "swapped": order[a] > order[b],
            "steps": items[low + 1:high + 1]}


def _processes(entries: list[dict], catalog: list[dict]) -> dict[str, dict]:
    carried = catalog_links(entries, catalog)
    return {item["slug"]: {"slug": entry["slug"], "title": entry["title"]}
            for entry, versions in zip(entries, carried) for item in versions}


def build_data(entries: list[dict] | None = None, catalog: list[dict] | None = None) -> dict:
    entries = load_timeline() if entries is None else entries
    catalog = ENGINEERED_ITERATIONS if catalog is None else catalog
    items = playable(catalog)
    if len(items) < 2:
        raise ValueError("the compare page needs at least two playable versions")
    process = _processes(entries, catalog)
    versions = []
    for item in items:
        record = {"slug": item["slug"], "title": item["title"], "date": item["date"],
                  "description": item["description"], "replay": _replay(item),
                  "change": item.get("changed_from_previous", "")}
        if item.get("availability"):
            record["availability"] = {"status": item["availability"]["status"],
                                      "last_verified": item["availability"]["last_verified"]}
        if item["slug"] in process:
            record["process"] = process[item["slug"]]
        versions.append(record)
    return {"first": items[0]["slug"], "latest": items[-1]["slug"], "versions": versions}


def _availability(item: dict) -> str:
    """The dated availability line of a preserved deployment; nothing at all when the catalog has none."""
    record = item.get("availability")
    if not record:
        return ""
    when = escape(record["last_verified"], quote=True)
    return (f'<p class="availability"><strong>{escape(record["status"])}</strong> · automated check '
            f'<time datetime="{when}">{when}</time></p>')


def _card(item: dict, role: str) -> str:
    slug = escape(item["slug"], quote=True)
    title = escape(item["title"])
    return (f'<div><h2>{role}: {title}</h2><p><time datetime="{item["date"]}">{item["date"]}</time> </p>'
            f'<p>{escape(item["description"])}</p>{_availability(item)}<p><a href="{escape(_replay(item), quote=True)}" '
            f'aria-label="Replay: {escape(item["title"], quote=True)}">Open the replay</a> · '
            f'<a href="/versions/{slug}/" aria-label="Version page: {escape(item["title"], quote=True)}">Version page</a></p></div>')


def _step(item: dict, process: dict | None) -> str:
    extra = ""
    if process:
        extra = (f'<p class="note">Process entry: <a href="/process.html#{escape(process["slug"], quote=True)}">'
                 f'{escape(process["title"])}</a></p>')
    return (f'<li><time datetime="{item["date"]}">{item["date"]}</time><strong>{escape(item["title"])}</strong>'
            f'<p>{escape(item["changed_from_previous"])}</p>{extra}</li>')


def _options(items: list[dict], selected: str) -> str:
    return "".join(f'<option value="{escape(item["slug"], quote=True)}"'
                   + (" selected" if item["slug"] == selected else "") + f'>{item["date"]} · {escape(item["title"])}</option>'
                   for item in items)


def _json(data: dict) -> str:
    # Nothing in a JSON data block may close it early or open a comment.
    return json.dumps(data, ensure_ascii=False, separators=(",", ":")).replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")


def render_compare(entries: list[dict] | None = None, catalog: list[dict] | None = None) -> bytes:
    entries = load_timeline() if entries is None else entries
    catalog = ENGINEERED_ITERATIONS if catalog is None else catalog
    data = build_data(entries, catalog)
    items = playable(catalog)
    process = _processes(entries, catalog)
    chain = compare_chain(data["first"], data["latest"], catalog)
    steps = chain["steps"]
    step_html = "".join(_step(item, process.get(item["slug"])) for item in steps)
    nav = "".join(
        f'<a href="{href}"' + (' aria-current="page"' if name == "compare" else "") + f'>{label}</a>'
        for name, label, href in (("about", "About", "/about/"), ("studio", "Studio", "/#watch"),
                                  ("versions", "Versions", "/iterations.html"), ("compare", "Compare", "/compare/"),
                                  ("process", "Process", "/process.html"), ("history", "History", "/history/"),
                                  ("terms", "Terms", "/terms/"),
                                  ("not-recovered", "Not recovered", "/not-recovered/")))
    csp = (f"default-src 'none'; img-src 'self'; style-src 'sha256-{STYLE_HASH}'; script-src 'sha256-{SCRIPT_HASH}'; "
           "base-uri 'none'; form-action 'none'")
    intro = (f'Choose any two of the {len(items)} playable versions to see both, and every change recorded between '
             'them, oldest first. Each pair has its own address, so you can copy it. Every line comes from the Iterations '
             'catalog; nothing here is written by hand. It opens on the first and the latest version.')
    return (f'<!doctype html>\n<html lang="en"><head><meta charset="utf-8">\n'
            f'<meta name="viewport" content="width=device-width,initial-scale=1">\n'
            f'<meta http-equiv="Content-Security-Policy" content="{csp}">\n'
            f'<link rel="canonical" href="{COMPARE_URL}">\n'
            '<link rel="alternate" type="application/atom+xml" title="SIMVLTANEA versions and process" href="/feed.xml">'
            '<link rel="sitemap" type="application/xml" href="/sitemap.xml">\n'
            f'<title>{COMPARE_TITLE} · SIMVLTANEA</title><style>{STYLE}</style></head>\n'
            f'<body><header><strong class="brand">SIMVLTANEA</strong><nav aria-label="Main navigation">{nav}</nav></header>\n'
            f'<main><h1>{COMPARE_TITLE}</h1><p>{intro}</p>'
            '<form class="pick" id="pick">'
            f'<label for="a">First version<select id="a" name="a">{_options(items, data["first"])}</select></label>'
            f'<label for="b">Second version<select id="b" name="b">{_options(items, data["latest"])}</select></label>'
            '<noscript><p class="note">Without JavaScript this page shows only the first and the latest version. '
            'Choosing another pair needs JavaScript.</p></noscript></form>'
            '<div id="result" aria-live="polite">'
            f'<div class="ends">{_card(chain["earlier"], "Earlier")}{_card(chain["later"], "Later")}</div>'
            f'<h2>What changed ({len(steps)} {"step" if len(steps) == 1 else "steps"})</h2>'
            f'<ol class="chain">{step_html}</ol></div>'
            f'<script type="application/json" id="compare-data">{_json(data)}</script>'
            f'<script>{SCRIPT}</script>'
            '<p class="note"><a href="/iterations.html">Back to all versions</a></p>'
            '</main><footer>SIMVLTANEA</footer></body></html>\n').encode()
