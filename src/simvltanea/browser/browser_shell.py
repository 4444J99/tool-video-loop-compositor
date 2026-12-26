"""Persistent application frame and the named historical iteration catalog."""
import base64
from datetime import date
import hashlib
from html import escape
import json
from pathlib import Path

from .browser_iterations import (CAPABILITY_LABELS, CAPABILITY_TITLES, ENGINEERED_ITERATIONS,
                                 catalog_counts, catalog_groups)
from .terms import link_terms
from .playback_notice import NOTICE_CSS, playback_notice
from .edition_diagrams import diagram_alt, diagram_path
from .browser_offline import HEAD_TAGS as OFFLINE_HEAD_TAGS, THEME_COLOR
from .browser_process_generated import PROCESS_TIMELINE
from .process_graphic import render_svg as render_process_graphic
from .browser_share_meta import PUBLIC_SITE_URL, feed_links, page_meta, share_meta


COPY_SCRIPT = (
    'async function copyField(box,status,ok,fail){try{await navigator.clipboard.writeText(box.value||box.textContent);'
    'status.textContent=ok;}catch(error){box.focus();if(box.select)box.select();else{const r=document.createRange();r.selectNodeContents(box);const g=getSelection();g.removeAllRanges();g.addRange(r);}status.textContent=fail;}}'
    'document.querySelector(".copy-embed")?.addEventListener("click",()=>copyField('
    'document.querySelector(".embed-code"),document.querySelector(".embed .copy-status"),'
    '"Copied.","Select the snippet and copy it."));'
    'document.querySelector(".copy-caption")?.addEventListener("click",()=>copyField('
    'document.querySelector(".caption-text"),document.querySelector(".caption .copy-status"),'
    '"Caption copied.","Select the caption and copy it."));'
    'addEventListener("beforeprint",()=>document.querySelectorAll("img[data-src]").forEach(i=>{i.loading="eager";i.src=i.dataset.src;i.removeAttribute("data-src");}));')
COPY_SCRIPT_HASH = base64.b64encode(hashlib.sha256(COPY_SCRIPT.encode()).digest()).decode()
ENGINEERED_ITERATIONS_JSON = json.dumps(ENGINEERED_ITERATIONS, indent=2, ensure_ascii=False) + '\n'
_controls_data = json.loads(
    (Path(__file__).resolve().parent / 'version_controls.json').read_text(encoding='utf-8'))
VERSION_CONTROLS = {entry['slug']: entry for entry in _controls_data['versions']}
VERSION_STILL_ALT = json.loads(
    (Path(__file__).resolve().parent / 'version_still_alt.json').read_text(encoding='utf-8'))

STYLE = """
*{box-sizing:border-box}html,body{height:100%;margin:0;background:#101114;color:#eee;font:14px system-ui}
body{display:grid;grid-template-rows:auto minmax(0,1fr) auto}
header{display:flex;align-items:center;justify-content:space-between;gap:16px;padding:10px 18px;
padding-top:max(10px,env(safe-area-inset-top));border-bottom:1px solid #34363c;background:#191b20}
.brand{letter-spacing:.12em;font-size:12px}nav{display:flex;flex-wrap:wrap;gap:4px}
nav a{padding:10px 14px;border-radius:6px;text-decoration:none;color:#b9bcc5}
nav a[aria-current]{background:#343a40;color:#d6f7dc}
a:focus-visible,button:focus-visible,input:focus-visible,select:focus-visible,summary:focus-visible{outline:2px solid #b3e2be;outline-offset:3px}
main{position:relative;min-height:0}iframe{position:absolute;inset:0;width:100%;height:100%;border:0}
section{height:100%;overflow:auto;padding:32px 24px 48px;max-width:1120px;margin:auto}
section a{color:#b3e2be}h1{font-size:clamp(28px,5vw,42px);letter-spacing:-.035em;margin:4px 0 12px}
h2{font-size:19px;line-height:1.3;letter-spacing:-.02em;margin:10px 0}
p{line-height:1.6;color:#b9bcc5}.intro{max-width:760px;margin:0 0 14px}.eyebrow{margin:0;color:#b3e2be;font-size:12px;letter-spacing:.08em;text-transform:uppercase}
.versions{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:14px;padding:0;margin:18px 0 30px;list-style:none}
.iteration{display:flex;flex-direction:column;padding:22px;border:1px solid #343840;border-radius:10px;background:#191b20;min-width:0}
.iteration-still,.edition-diagram{display:block;width:480px;max-width:100%;margin:0 0 16px;border-radius:6px;background:#08090b}
.iteration-still{height:270px;object-fit:cover}.edition-diagram{height:auto;object-fit:contain}
.iteration:target,.iteration.permalink-focus,.process-event:target,.process-event.permalink-focus{border-color:#b3e2be;box-shadow:0 0 0 3px #4f7358;background:#202c25}
.capability-badges{display:flex;flex-wrap:wrap;gap:6px;margin:8px 0;padding:0;list-style:none}.capability-badges li{padding:3px 9px;border:1px solid #78987f;border-radius:999px;background:#151a17;color:#d6f7dc;font-size:12px;font-weight:700}.capability-badges li:focus-visible{outline:2px solid #b3e2be;outline-offset:2px}.capability-none{margin:8px 0;color:#a5a8b1;font-size:13px}
.catalog-filters{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));
gap:12px;align-items:end;margin:22px 0;padding:16px;border:1px solid #343840;border-radius:10px;background:#191b20}
.catalog-filters label{display:grid;gap:6px;color:#d7d9df;font-weight:600}.catalog-filters input,.catalog-filters select{
width:100%;min-height:44px;padding:9px 10px;border:1px solid #686c75;border-radius:6px;background:#101114;color:#eee;font:inherit}
.catalog-filters button{min-height:44px;padding:9px 14px;border:1px solid #78987f;border-radius:6px;background:#202c25;color:#eee;font:inherit;font-weight:600;cursor:pointer}
.catalog-results{grid-column:1/-1;margin:0;color:#d6f7dc}.catalog-empty{padding:24px;border:1px dashed #686c75;border-radius:10px;text-align:center;color:#d7d9df}
.iteration p{margin:0 0 18px}.version-meta{display:flex;justify-content:space-between;gap:10px;flex-wrap:wrap;color:#a5a8b1;font-size:12px}
.iteration-still-link{display:block;max-width:100%}
.availability{margin:-6px 0 14px!important;padding:9px 11px;border-left:3px solid #78987f;background:#202c25;font-size:13px}.availability strong{color:#d6f7dc}
.iteration-open{display:flex;align-items:center;justify-content:space-between;gap:12px;min-height:44px;margin-top:auto;
padding:10px 12px;border:1px solid #46594b;border-radius:6px;background:#202c25;text-decoration:none;font-weight:600}
.iteration-open:hover{background:#293b2f;border-color:#78987f}.source{font-size:11px;color:#a5a8b1;margin-top:12px}
.permalink-tools{display:flex;align-items:center;gap:9px;margin-top:12px}.copy-link{min-height:40px;padding:8px 11px;
border:1px solid #5d6068;border-radius:6px;background:#25282e;color:#eee;font:inherit;font-weight:600;cursor:pointer}
.copy-link:hover{background:#30343b}.copy-status{margin:0!important;color:#d6f7dc;font-size:12px}.permalink-fallback{width:100%;margin-top:8px;
padding:8px;border:1px solid #78987f;border-radius:4px;background:#101114;color:#eee;font:12px ui-monospace,monospace}
.not-playable{display:inline-block;align-self:flex-start;margin-top:auto;padding:6px 9px;border:1px solid #5d6068;border-radius:999px;color:#eee;font-weight:600}.not-playable-reason{margin:9px 0 0!important;font-size:13px}
code{font:inherit;font-family:ui-monospace,monospace;overflow-wrap:anywhere}
.timeline{list-style:none;margin:28px 0;padding:0;max-width:860px}.timeline li{position:relative;padding:0 0 28px 126px}
.timeline li::before{content:"";position:absolute;left:102px;top:7px;bottom:-7px;border-left:1px solid #46594b}
.timeline li:last-child::before{display:none}.timeline time{position:absolute;left:0;top:2px;width:88px;color:#b3e2be;font-size:12px}
.process-graphic{margin:24px 0;max-width:960px}.process-graphic svg{display:block;height:auto}.process-graphic figcaption{margin-top:8px;font-size:13px}
.timeline h2{margin:0 0 6px}.timeline p{margin:0}.timeline .links{margin-top:7px;font-size:13px}
.timeline .permalink-tools{margin-top:9px}.permanent-link{font-weight:600}
#deployment-history{border-top:1px solid #343840;padding:20px 0;margin-top:28px}
summary{cursor:pointer;line-height:1.5;padding:6px 0}#deployment-history summary{font-size:18px}
#builds{padding-left:22px}#builds li{padding:12px 0;border-bottom:1px solid #30333b}
small{display:block;color:#a5a8b1;margin-top:4px}#catalog-about{max-width:800px;color:#a5a8b1;font-size:13px}
#catalog-about p{margin:6px 0}.catalog-count{color:#d6f7dc}.noscript{padding:10px 18px;background:#191b20}
[hidden]{display:none!important}#notice{font-size:11px;margin:0;padding:4px 18px;background:#191b20;pointer-events:none}
@media(prefers-reduced-motion:no-preference){.iteration{transition:border-color .2s,box-shadow .2s,background .2s}html{scroll-behavior:smooth}}
@media(max-width:640px){header{flex-wrap:wrap;padding:8px;gap:4px}.brand{font-size:10px;letter-spacing:.06em}
nav a{padding:12px 8px;font-size:12px}section{padding:22px 16px 36px}.versions{grid-template-columns:1fr}.iteration{padding:18px}
.catalog-filters{grid-template-columns:1fr}.catalog-results{grid-column:1}
.timeline li{padding-left:0}.timeline li::before{display:none}.timeline time{position:static;display:block;width:auto;margin-bottom:5px}}
@media print{body>header,#notice,.noscript,.catalog-filters,#deployment-history,.permalink-tools button,.copy-status,.iteration-open,.process-graphic{display:none!important}
html,body{height:auto}body,.versions{display:block}main,section{height:auto;overflow:visible;max-width:none}
.iteration,.timeline li{page-break-inside:avoid}.iteration-still,.edition-diagram{width:240pt;height:auto;max-height:150pt}
html,body,body *{color:#000!important;background:#fff!important}
.iteration button{all:unset;display:inline!important;font-size:0}
.iteration button::after{content:"https://loop-compositor-studio.pages.dev/iterations.html" attr(data-permalink);font-size:9pt}
a[href^=http]:not([href*="://loop-compositor-studio.pages.dev"])::after,.permanent-link::after{content:" (" attr(href) ")"}
.iteration-open[href*="://"]{display:block!important}}
"""

REPOSITORY = 'https://github.com/4444J99/tool-video-loop-compositor'


def _process_html(hidden: str) -> str:
    """Return the public, curated history; links deliberately point to reviewable records."""
    rows = []
    for entry in PROCESS_TIMELINE:
        links = ((link['label'], link['url'] if '://' in link['url'] else
                  f"{REPOSITORY}/blob/main/{link['url']}") for link in entry['evidence'])
        linked = ' · '.join(f'<a href="{escape(url, quote=True)}">{escape(label)}</a>'
                            for label, url in links)
        fragment = entry['slug']
        permalink = 'https://loop-compositor-studio.pages.dev/process.html#' + fragment
        title = escape(entry['title'])
        rows.append(f'<li class="process-event" id="{escape(fragment, quote=True)}">'
                    f'<time datetime="{entry["date"]}">{entry["date"]}</time>'
                    f'<h2>{title}</h2>'
                    f'<p>{escape(entry["body"].replace("`", ""))}</p>'
                    f'<div class="permalink-tools"><a class="permanent-link" href="{escape(permalink, quote=True)}" '
                    f'aria-label="Permanent link to {title}">Permanent link</a>'
                    f'<button class="copy-link process-copy-link" type="button" data-permalink="{escape(permalink, quote=True)}" '
                    f'aria-label="Copy permanent link to {title}">Copy link</button>'
                    '<button class="copy-link copy-process-caption" type="button">Copy caption</button>'
                    '<span class="copy-status process-copy-status" role="status" aria-live="polite"></span></div>'
                    f'<p class="links">{linked}</p></li>')
    return (f'<section id="process" aria-labelledby="process-title"{hidden}>'
            '<p class="eyebrow">Making SIMVLTANEA</p><h1 id="process-title">Process</h1>'
            '<p class="intro">A selected chronology of decisions, handoffs, evidence and releases. '
            'It links to the records that explain the work; archived conversations are summarized, not reproduced. '
            'Browse the <a href="/process/pictures/">process pictures</a>, read the three-minute <a href="/story/">Story</a>, or see what could not be recovered on '
            '<a href="not-recovered/">Not recovered</a>.</p>'
            '<figure class="process-graphic">' + render_process_graphic(PROCESS_TIMELINE, ENGINEERED_ITERATIONS) +
            '<figcaption><a href="process-timeline.png">Download the timeline as a PNG</a></figcaption></figure>'
            f'<ol class="timeline">{"".join(rows)}</ol></section>')

def _capability_badges(item) -> str:
    """Text-labelled capability badges; each is focusable so its tooltip reaches keyboard users."""
    if not item.get('url'):
        return ''
    found = [name for name in CAPABILITY_LABELS if name in item.get('capabilities', {})]
    if not found:
        return ('<p class="capability-none">Capabilities: none claimed '
                '(no source is retained for this version).</p>')
    return ('<ul class="capability-badges" aria-label="Capabilities">' + ''.join(
        f'<li tabindex="0" data-capability="{name}" '
        f'title="{escape(CAPABILITY_TITLES[name], quote=True)}">{CAPABILITY_LABELS[name]}</li>'
        for name in found) + '</ul>')


def _card_blurb(description: str) -> str:
    """First sentence for the catalog card; the version page keeps the full prose."""
    end = description.find('. ')
    return description if end < 0 else description[:end + 1]


def _iteration_cards(items, *, load_diagrams: bool = False) -> str:
    """Catalog cards stay light: title, date, one-line blurb, deferred still, permanent link.

    Captions, how-to lists, embeds and change notes live on each version page so the
    first load of iterations.html stays under the catalog budget. Stills and edition
    diagrams use ``data-src`` and load only when they enter the viewport.
    """
    del load_diagrams  # kept for call-site compatibility; first load never embeds media
    labels = {'replay': 'Early engine', 'studio': 'Studio',
              'lab': 'Modular Lab', 'deployment': 'Preserved website',
              'tag': 'Git tag', 'edition': 'Edition'}
    cards = []
    for item in items:
        title = escape(item['title'])
        stamp = date.fromisoformat(item['date'])
        display_date = f"{stamp.day} {stamp.strftime('%b %Y')}"
        revision = escape(item['revision'])
        open_link = (f'<a class="iteration-open" href="{escape(item["url"], quote=True)}" '
            f'target="_blank" rel="noopener" aria-label="Open {title} in a new tab">'
            'Open version <span aria-hidden="true">↗</span></a>') if item.get('url') else (
                '<strong class="not-playable">Not playable here</strong>'
                f'<p class="not-playable-reason">{("Edition configuration only; no replay was built." if item["kind"] == "edition" else "Repository record only; no replay was built.")}</p>')
        fragment = 'v-' + item['slug']
        # The card is already on iterations.html, so a fragment is enough to open and copy it;
        # keeping it relative removes a repeated absolute URL from every catalog card.
        permalink = '#' + fragment
        availability = item.get('availability')
        availability_html = (
            f'<p class="availability"><strong>{escape(availability["status"])}</strong> · automated check '
            f'<time datetime="{escape(availability["last_verified"], quote=True)}">'
            f'{escape(availability["last_verified"])}</time></p>'
        ) if availability else ''
        still_alt = VERSION_STILL_ALT.get(item['slug'])
        diagram = ''
        if item['kind'] == 'edition' and item.get('configuration'):
            diagram_src = diagram_path(item['slug'])
            diagram_text = diagram_alt(item['configuration'])
            diagram = (f'<a class="iteration-still-link" href="{escape(diagram_src, quote=True)}">'
                       f'<img class="edition-diagram" data-src="{escape(diagram_src, quote=True)}" width="480" height="270" '
                       f'loading="lazy" alt="{escape(diagram_text, quote=True)}"></a>')
        still_href = f'visual-proof/versions/{escape(item["slug"], quote=True)}.png'
        still = (f'<a class="iteration-still-link" href="{still_href}">'
                 f'<img class="iteration-still" data-src="{still_href}" '
                 f'width="480" height="270" loading="lazy" alt="{escape(still_alt, quote=True)}"></a>') if still_alt else ''
        group = ('playable' if item.get('url') else
                 'edition' if item['kind'] == 'edition' else 'milestone')
        heading = (f'<h2><a class="version-title" href="versions/{escape(item["slug"], quote=True)}/">{title}</a></h2>'
                   if item.get('url') else
                   f'<h2><a class="edition-title" href="editions/{escape(item["source_id"], quote=True)}/">{title}</a></h2>'
                   if item.get('configuration') else f'<h2>{title}</h2>')
        detail = (f'<p><a class="version-detail" href="versions/{escape(item["slug"], quote=True)}/" '
                  f'aria-label="Caption, how to use it, and embed: {escape(item["title"], quote=True)}">'
                  'Caption, how to use it, and embed →</a></p>') if item.get('url') else ''
        # Cards with no detail page keep the full description; others show a one-line blurb.
        has_detail_page = bool(item.get('url') or item.get('configuration'))
        card_description = _card_blurb(item['description']) if has_detail_page else item['description']
        # Keep moved caption and how-to text searchable from the catalog (#641).
        search_parts = [item['description']]
        if item.get('caption'):
            search_parts.append(item['caption'])
        for control in (VERSION_CONTROLS.get(item['slug'], {}).get('controls') or ()):
            search_parts.append(control['text'])
        search_text = ' '.join(part for part in search_parts if part)
        capability_attr = (' data-capabilities="' + ' '.join(item.get("capabilities", {})) + '"'
                           if item.get("capabilities") else '')
        cards.append(
            f'<li class="iteration" id="{escape(fragment, quote=True)}" '
            f'data-kind="{group}" data-year="{stamp.year}"{capability_attr}'
            f' data-search="{escape(search_text, quote=True)}"'
            + (' itemscope' if item['kind'] == 'edition' else '') + '>'
            '<div class="version-meta">'
            f'<time datetime="{stamp.isoformat()}">{display_date}</time>'
            f'<span>{labels[item["kind"]]}</span></div>'
            f'{heading}{still}{diagram}<p>{link_terms(card_description, "terms/")}</p>{_capability_badges(item)}'
            + (f'<p><a class="change-link" href="versions/{escape(item["slug"], quote=True)}/#change-title" '
               f'aria-label="What changed: {escape(item["title"], quote=True)}">What changed →</a></p>' if item.get('url') else '')
            + f'{availability_html}{detail}{open_link}'
            + (f'<small class="source">'
               f'{("Tag " + escape(item["source_id"]) + " · revision ") if item["kind"] == "tag" else "Source "}'
               f'<code title="{revision}">{revision[:7]}</code></small>'
               if item.get('source_id') else '') +
            f'<div class="permalink-tools"><button class="copy-link" type="button" data-permalink="{escape(permalink, quote=True)}">Copy link</button>'
            '<span class="copy-status" role="status" aria-live="polite"></span></div>'
            '</li>')
    return '\n'.join(cards)


def iteration_cards(items) -> str:
    """The catalog's own cards for ``items``, for pages outside the catalog (the era pages)."""
    return _iteration_cards(items)


# Rule separators are source-only whitespace; the shared sheet is part of Iterations' first-load budget.
STYLE = STYLE.replace('}\n', '}').replace(';\n', ';').replace(',\n', ',').replace('{\n', '{')

VERSION_STYLE = """
.capability-badges{display:flex;flex-wrap:wrap;gap:6px;margin:8px 0;padding:0;list-style:none}.capability-badges li{padding:3px 9px;border:1px solid #78987f;border-radius:999px;background:#151a17;color:#d6f7dc;font-size:12px;font-weight:700}.capability-badges li:focus-visible{outline:2px solid #b3e2be;outline-offset:2px}.capability-none{margin:8px 0;color:#a5a8b1;font-size:13px}
*{box-sizing:border-box}html,body{margin:0;min-height:100%;background:#101114;color:#eee;font:16px system-ui}
body>header{display:flex;align-items:center;justify-content:space-between;gap:16px;padding:14px 22px;border-bottom:1px solid #34363c;background:#191b20}
.brand{letter-spacing:.12em;font-size:12px}nav{display:flex;gap:12px}a{color:#b3e2be}nav a{text-decoration:none;color:#b9bcc5}
a:focus-visible{outline:2px solid #b3e2be;outline-offset:3px}main{max-width:800px;margin:auto;padding:56px 24px 72px}
.eyebrow{color:#b3e2be;font-size:12px;letter-spacing:.08em;text-transform:uppercase}h1{font-size:clamp(32px,7vw,56px);line-height:1.05;letter-spacing:-.04em;margin:10px 0 18px}
.description{font-size:19px;line-height:1.65;color:#c8cad0}.still-link{margin:0 0 18px;line-height:1.5}.open-version{display:inline-block;margin:14px 0 28px;padding:14px 18px;border:1px solid #78987f;border-radius:7px;background:#202c25;font-weight:700;text-decoration:none}
.availability{padding:12px;border-left:3px solid #78987f;background:#202c25;color:#c8cad0}.availability strong{color:#d6f7dc}
.change{margin:28px 0;padding:18px;border-left:3px solid #78987f;background:#151a17;line-height:1.6}.change h2{margin:0 0 8px;font-size:19px;color:#d6f7dc}.change p{margin:0;color:#c8cad0}
.iteration-help{margin:28px 0;padding:18px;border:1px solid #343840;border-radius:7px;background:#15171b}.iteration-help h2{margin:0 0 8px;font-size:19px;color:#d6f7dc}
.iteration-help ul{margin:0;padding-left:20px}.iteration-help li{line-height:1.45;margin:7px 0;overflow-wrap:anywhere;color:#c8cad0}
.caption{margin:28px 0;padding-top:24px;border-top:1px solid #343840}.caption h2{margin:0 0 8px;font-size:22px}
.caption-text{white-space:pre-wrap;user-select:text;padding:12px;border:1px solid #343840;border-radius:4px;background:#101114;color:#eee;font:12px/1.5 ui-monospace,monospace;overflow-wrap:anywhere}
.caption-tools{margin-top:8px}.copy-caption{margin-top:10px;padding:10px 14px;border:1px solid #78987f;border-radius:6px;background:#202c25;color:#eee;font:inherit;font-weight:700;cursor:pointer}
.embed{margin:30px 0;padding-top:24px;border-top:1px solid #343840}.embed h2{margin:0 0 8px;font-size:22px}.embed p{color:#c8cad0;line-height:1.55}
.embed-code{display:block;width:100%;min-height:132px;resize:vertical;padding:12px;border:1px solid #4a4d55;border-radius:6px;background:#090a0c;color:#e8e9ec;font:12px/1.5 ui-monospace,SFMono-Regular,Consolas,monospace}
.copy-embed{margin-top:10px;padding:10px 14px;border:1px solid #78987f;border-radius:6px;background:#202c25;color:#eee;font:inherit;font-weight:700;cursor:pointer}.copy-embed:focus-visible,.copy-caption:focus-visible,.caption-text:focus-visible,.embed-code:focus-visible{outline:2px solid #b3e2be;outline-offset:3px}.copy-status{margin-left:10px;color:#b3e2be}
.qr{margin:30px 0;padding-top:24px;border-top:1px solid #343840}.qr h2{margin:0 0 8px;font-size:22px}.qr p{color:#c8cad0;line-height:1.55}.qr svg{display:block;width:216px;height:216px;max-width:100%;margin:12px 0;border-radius:4px}
.source{color:#a5a8b1;line-height:1.6}.source a{overflow-wrap:anywhere}.neighbours{display:grid;grid-template-columns:1fr 1fr;gap:14px;margin:42px 0 24px;padding-top:24px;border-top:1px solid #343840}
.neighbours a{padding:14px;border:1px solid #343840;border-radius:7px;text-decoration:none}.next{text-align:right}.back{display:inline-block;margin-top:12px}
.version-still{max-width:100%;height:auto}
@media(max-width:560px){body>header{align-items:flex-start;flex-direction:column}main{padding:38px 18px}.neighbours{grid-template-columns:1fr}.next{text-align:left}}
@media print{
html,body{background:#fff;color:#000;font-size:11pt}body>header,.open-version,.caption,.embed,.qr,.neighbours,.back,
.copy-caption,.copy-embed,.copy-status,#notice{display:none!important}main{max-width:none;margin:0;padding:0}
.eyebrow,.description,.source,.iteration-help li,.change p,.change h2,.iteration-help h2,.availability,.availability strong,.capability-none,main a{color:#000}.availability{background:#fff}.description{font-size:13pt}.change,.iteration-help{
background:#fff;border-color:#777;break-inside:avoid;page-break-inside:avoid}.version-still{display:block!important;width:360pt;max-width:100%;height:auto;margin:12pt 0}
.playback-notice,main .playback-notice{background:#fff;border-color:#777;break-inside:avoid;page-break-inside:avoid}main .playback-notice h2,main .playback-notice p{color:#000}
.print-permalink{display:block!important;color:#000;overflow-wrap:anywhere}.capability-badges li{background:#fff;color:#000;border-color:#777}
a[href^="http://"]:not([href^="http://loop-compositor-studio.pages.dev/"])::after,
a[href^="https://"]:not([href^="https://loop-compositor-studio.pages.dev/"])::after{content:" (" attr(href) ")";overflow-wrap:anywhere}
.open-version[href*="://"]{display:block!important}
}
"""


def version_page_files(records=ENGINEERED_ITERATIONS) -> dict[str, bytes]:
    """Standalone pages for every playable catalog record, with chronological neighbours."""
    playable = [item for item in records if item.get('url')]
    result = {}
    labels = {'replay': 'Early engine', 'studio': 'Studio', 'lab': 'Modular Lab',
              'deployment': 'Preserved website'}
    for index, item in enumerate(playable):
        title, slug = escape(item['title']), escape(item['slug'], quote=True)
        previous = playable[index - 1] if index else None
        following = playable[index + 1] if index + 1 < len(playable) else None
        neighbour = lambda record, relation: ('' if record is None else
            f'<a class="{relation}" rel="{relation}" href="../{escape(record["slug"], quote=True)}/">'
            f'{"← Previous" if relation == "prev" else "Next →"}<br><strong>{escape(record["title"])}</strong></a>')
        source = f'{REPOSITORY}/tree/{item["revision"]}'
        open_url = item['url'] if '://' in item['url'] else '../../' + item['url']
        availability = item.get('availability')
        availability_html = (
            f'<p class="availability"><strong>{escape(availability["status"])}</strong><br>'
            f'Last checked by automated page load <time datetime="{escape(availability["last_verified"], quote=True)}">'
            f'{escape(availability["last_verified"])}</time>. '
            'This dated review does not guarantee playback.</p>'
        ) if availability else ''
        back_text = ('If the external preview is unavailable, return to its permanent catalog card'
                     if availability else '← Back to all versions')
        replay_url = item['url'] if '://' in item['url'] else PUBLIC_SITE_URL + item['url']
        frame_title = f'{item["title"]} replay · SIMVLTANEA'
        iframe = (f'<iframe src="{escape(replay_url, quote=True)}" title="{escape(frame_title, quote=True)}" '
                  'sandbox="allow-scripts allow-same-origin" allow="autoplay; fullscreen" '
                  'style="width:100%;aspect-ratio:16/9;border:0" loading="lazy"></iframe>\n'
                  f'<p><a href="{escape(replay_url, quote=True)}">Open the {escape(item["title"])} replay</a></p>')
        controls = VERSION_CONTROLS.get(item['slug'], {}).get('controls') or ()
        how_to = (f'<section class="iteration-help" aria-labelledby="howto-title"><h2 id="howto-title">How to use it</h2><ul>'
                  + ''.join(f'<li>{escape(control["text"])}</li>' for control in controls)
                  + '</ul></section>') if controls else ''
        caption = item.get('caption') or ''
        caption_html = (f'<section class="caption" aria-labelledby="caption-title"><h2 id="caption-title">Caption</h2>'
                        f'<pre class="caption-text" tabindex="0" role="region" aria-labelledby="caption-title">{escape(caption)}</pre>'
                        '<div class="caption-tools"><button class="copy-caption" type="button">Copy caption</button>'
                        '<span class="copy-status" role="status" aria-live="polite"></span></div></section>') if caption else ''
        still_alt = VERSION_STILL_ALT.get(item['slug'])
        still = (f'<p class="still-link"><a href="../../visual-proof/versions/{slug}.png">'
                 f'{escape(still_alt)}</a></p>'
                 # Real src so print can wait for the file. hidden + loading=lazy keeps it out of the screen load.
                 f'<img class="version-still" src="../../visual-proof/versions/{slug}.png" width="480" height="270" '
                 f'loading="lazy" alt="{escape(still_alt, quote=True)}" hidden>') if still_alt else ''
        permalink = f'{PUBLIC_SITE_URL}versions/{slug}/'
        body = (
            '<!doctype html><html lang="en"><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width,initial-scale=1">'
            f'<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; script-src \'sha256-{COPY_SCRIPT_HASH}\'; style-src \'unsafe-inline\'; img-src \'self\'; base-uri \'none\'">'
            f'<title>{title} · SIMVLTANEA version</title><style>{VERSION_STYLE}{NOTICE_CSS}</style></head><body>'
            '<header><strong class="brand">SIMVLTANEA</strong><nav aria-label="Main navigation">'
            '<a href="../../about/">About</a><a href="../../watch.html">Watch</a><a href="../../iterations.html">Iterations</a><a href="../../history/">History</a></nav></header>'
            f'<main><p class="eyebrow">{escape(labels[item["kind"]])} · <time datetime="{item["date"]}">{item["date"]}</time></p>'
            f'<h1>{title}</h1>{still}<p class="description">{link_terms(item["description"], "../../terms/")}</p>{_capability_badges(item)}{availability_html}'
            f'<p class="print-permalink" hidden>Permanent link: {permalink}</p>'
            f'{playback_notice(item, "../../safety/")}'
            f'<section class="change" aria-labelledby="change-title"><h2 id="change-title">What changed</h2><p>{escape(item.get("changed_from_previous") or "First playable version in this chronology.")}</p></section>'
            f'{how_to}'
            f'<a class="open-version" href="{escape(open_url, quote=True)}">Open this version <span aria-hidden="true">↗</span></a>'
            f'{caption_html}'
            '<section class="embed" aria-labelledby="embed-title"><h2 id="embed-title">Embed this replay</h2>'
            '<p>Paste this responsive frame into a blog or portfolio. The sandbox grants only scripts and same-origin access; the replay may autoplay or enter fullscreen.</p>'
            f'<textarea class="embed-code" readonly aria-label="Copyable iframe snippet">{escape(iframe)}</textarea>'
            '<button class="copy-embed" type="button">Copy iframe</button><span class="copy-status" role="status" aria-live="polite"></span></section>'
            f'<p class="source">Pinned source: <a href="{source}"><code>{item["revision"]}</code></a></p>'
            '<!-- version-qr -->'
            f'<nav class="neighbours" aria-label="Versions in date order">{neighbour(previous, "prev")}{neighbour(following, "next")}</nav>'
            f'<a class="back" href="../../iterations.html#v-{slug}">{back_text}</a></main>'
            f'<script>{COPY_SCRIPT}</script>'
            '</body></html>')
        result[f'versions/{item["slug"]}/index.html'] = body.encode()
    return result


def edition_page_files(records=ENGINEERED_ITERATIONS) -> dict[str, bytes]:
    """Standalone, shareable pages whose head uses each edition's diagram preview."""
    result = {}
    for item in records:
        if item['kind'] != 'edition' or not item.get('configuration'):
            continue
        title = escape(item['title'])
        slug = escape(item['source_id'], quote=True)
        svg = diagram_path(item['slug'])
        png = diagram_path(item['slug'], 'png')
        alt = diagram_alt(item['configuration'])
        path = f'editions/{item["source_id"]}/'
        meta = page_meta(path, f'{item["title"]} · SIMVLTANEA edition', item['description'], png, alt)
        body = (
            '<!doctype html><html lang="en"><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width,initial-scale=1">'
            '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; style-src \'unsafe-inline\'; img-src \'self\'; base-uri \'none\'">'
            f'{meta}<title>{title} · SIMVLTANEA edition</title><style>{VERSION_STYLE}'
            '.edition-diagram{display:block;width:480px;max-width:100%;height:auto;margin:24px 0;border-radius:6px;background:#08090b}</style></head><body>'
            '<header><strong class="brand">SIMVLTANEA</strong><nav aria-label="Main navigation">'
            '<a href="../../about/">About</a><a href="../../watch.html">Watch</a><a href="../../iterations.html">Iterations</a></nav></header>'
            f'<main><p class="eyebrow">Edition · <time datetime="{item["date"]}">{item["date"]}</time></p>'
            f'<h1>{title}</h1><img class="edition-diagram" src="../../{escape(svg, quote=True)}" width="480" height="270" alt="{escape(alt, quote=True)}">'
            f'<p class="description">{escape(item["description"])}</p>'
            f'<a class="back" href="../../iterations.html#v-{escape(item["slug"], quote=True)}">← Back to all versions</a>'
            '</main></body></html>')
        result[f'{path}index.html'] = body.encode()
    return result


# The catalog's own description for link previews: what the page lists, in the words of its introduction.
PLAYABLE_COUNT, EDITION_COUNT, MILESTONE_COUNT = catalog_counts()
ITERATIONS_DESCRIPTION = (f'{PLAYABLE_COUNT} playable versions, {EDITION_COUNT} editions, '
                          f'{MILESTONE_COUNT} milestones in the SIMVLTANEA iterations catalog.')
PROCESS_DESCRIPTION = ('How SIMVLTANEA was made: a curated timeline from the 2017 TripTicks lineage to the '
                       'governed repository, covering selected decisions, handoffs, evidence and releases, with links '
                       'to the records behind each step; archived conversations are summarized, not reproduced.')


def _shell_html(default_view: str) -> str:
    direct = default_view == 'iterations'
    title = ('SIMVLTANEA · Process' if default_view == 'process' else
             'SIMVLTANEA · Iterations' if direct else 'SIMVLTANEA')
    hidden = '' if direct else ' hidden'
    navigation = ''.join(
        f'<a href="#{name}" data-view="{name}"' +
        (' aria-current="page"' if name == default_view else '') + f'>{label}</a>'
        for name, label in (('about', 'About'), ('watch', 'Watch'), ('compose', 'Compose'),
                            ('iterations', 'Iterations'), ('process', 'Process')))
    navigation = navigation.replace('href="#about" data-view="about"', 'href="/about/"')
    return (
        '<!doctype html><html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; '
        'connect-src \'self\'; script-src \'self\'; style-src \'unsafe-inline\'; '
        'frame-src \'self\'; img-src \'self\'; manifest-src \'self\'; object-src \'none\'; base-uri \'none\'">'
        f'<meta name="theme-color" content="{THEME_COLOR}">{OFFLINE_HEAD_TAGS}'
        + feed_links() + (page_meta(
            'iterations.html', title, ITERATIONS_DESCRIPTION, 'previews/iterations.png', 'SIMVLTANEA: Iterations.')
            if direct else page_meta(
                'process.html', title, PROCESS_DESCRIPTION, 'previews/process.png', 'SIMVLTANEA: Process.')
            if default_view == 'process' else share_meta('')) +
        f'<title>{title}</title><style>{STYLE}</style>'
        '<script src="shell.js" defer></script></head>'
        f'<body data-default-view="{default_view}"><header><strong class="brand">SIMVLTANEA</strong>'
        f'<nav aria-label="Main navigation">{navigation}</nav></header><main id="views">'
        f'<section id="iterations" aria-labelledby="iterations-title"{hidden}>'
        '<p class="eyebrow">The project through its versions</p><h1 id="iterations-title">Iterations</h1>'
        f'<p class="intro"><span class="catalog-count">{escape(ITERATIONS_DESCRIPTION)}</span> '
        'Playable versions link to their replay or original deployment; the other entries are records. '
        'Each version has a permanent link. Read the three-minute <a href="/story/">Story</a>, or '
        '<a href="/compare/">compare any two versions</a> to see what changed between them, '
        'or <a href="/iterations-poster/">print the complete playable history as a poster</a>. '
        'Browse one era at a time: <a href="/iterations/era/tripticks/">TripTicks</a>, '
        '<a href="/iterations/era/portvs/">Portvs</a> or <a href="/iterations/era/simvltanea/">SIMVLTANEA</a>.</p>'
        '<details id="catalog-about"><summary>About the versions and their media</summary>'
        '<p>The restored early engines, Studios and modular Labs use the current public clip library. '
        'Their pages explain the source version and any media adaptation. '
        'They do not recreate an unavailable historical media collection.</p>'
        '<p>Dates are source-commit dates in UTC. Versions are ordered from oldest to newest. '
        'Preserved website links open their original published builds.</p></details>'
        '<form class="catalog-filters" id="catalog-filters" role="search">'
        '<label for="catalog-search">Search iterations<input id="catalog-search" name="search" type="search" '
        'autocomplete="off" placeholder="Name, description, date, or revision"></label>'
        '<label for="catalog-kind">Group<select id="catalog-kind" name="kind">'
        '<option value="all">All groups</option><option value="playable">Playable versions</option>'
        '<option value="edition">Editions</option><option value="milestone">Repository milestones</option>'
        '</select></label><label for="catalog-year">Date<select id="catalog-year" name="year">'
        '<option value="all">All dates</option>'
        + ''.join(f'<option value="{year}">{year}</option>' for year in sorted(
            {item['date'][:4] for item in ENGINEERED_ITERATIONS})) +
        '</select></label><label for="catalog-capability">Capability<select id="catalog-capability" name="capability">'
        '<option value="all">Any capability</option>'
        + ''.join(f'<option value="{name}">{label}</option>' for name, label in CAPABILITY_LABELS.items()) +
        '</select></label><button type="reset">Clear results</button>'
        f'<p class="catalog-results" id="catalog-results" role="status" aria-live="polite">Showing all {len(ENGINEERED_ITERATIONS)} iterations.</p>'
        '</form><p class="catalog-empty" id="catalog-empty" hidden>No iterations match these filters. Clear results to see the complete catalog.</p>'
        '<div id="versions">'
        + ''.join((f'<details id="milestones" class="catalog-section">'
                   f'<summary><h2>{heading} ({len(items)})</h2></summary>'
                   f'<ol class="versions" aria-label="{heading}, oldest first">{_iteration_cards(items)}</ol></details>'
                   if heading == "Repository milestones" else
                   f'<div class="catalog-section"><h2>{heading} ({len(items)})</h2>'
                   f'<ol class="versions" aria-label="{heading}, oldest first">{_iteration_cards(items)}</ol></div>')
                  for heading, items in catalog_groups()) +
        '</div>'
        '<details id="deployment-history" data-history="iterations.json"><summary>All recorded website deployments '
        f'({len(json.loads(ITERATIONS_JSON))})</summary>'
        '<p>The complete recorded deployment history, newest first. Several builds refine the same '
        'version. A successful deployment alone does not certify playback.</p>'
        '<ol id="builds"><li>Open this section to load the deployment history.</li></ol></details>'
        '</section>' + _process_html('' if default_view == 'process' else ' hidden') +
        '</main><p id="notice" role="status">Views keep their own sessions. '
        'Switching pauses the view you leave.</p><noscript><div class="noscript">'
        'Playback requires JavaScript. <a href="watch.html">Open Watch</a>, '
        '<a href="workspace.html">open Compose</a>, <a href="iterations.html">browse all iterations</a>, or '
        '<a href="process.html">read the process</a>.</div></noscript></body></html>')


SHELL_JS = """'use strict';
const frames=new Map(); let active=null;
function pause(name){
 frames.get(name)?.contentWindow.postMessage({type:'simvltanea:pause'},location.origin);
}
function mount(name,prepare=false){
 if(frames.has(name))return;
 const frame=document.createElement('iframe');frame.title=name==='watch'?'Watch composition':'Composition workspace';frame.hidden=true;frame.allow='autoplay; fullscreen';
 if(prepare)frame.dataset.preparePosters='';
 frame.addEventListener('load',()=>{
  const doc=frame.contentDocument;if(!doc)return;
  // Watch's own policy admits only its hashed stylesheet, so its Compose link is hidden by attribute (its CSS
  // keeps [hidden] at display:none); the workspace's policy allows inline style.
  if(name==='watch')doc.querySelectorAll('.lab-link').forEach(link=>{link.hidden=true;});
  else{const style=doc.createElement('style');style.textContent='.system-nav{display:none!important}';doc.head.append(style);}
  if(active!==name && frame.dataset.preparePosters===undefined)pause(name);
 });
 frame.src=(name==='watch'?'watch.html'+location.search:'workspace.html');frames.set(name,frame);document.getElementById('views').append(frame);
}
function navigate(){
 const requested=location.hash.slice(1);
 const fallback=['iterations','process'].includes(document.body?.dataset.defaultView)?document.body.dataset.defaultView:'watch';
 const target=document.getElementById(requested);
 const name=target?.classList?.contains('process-event')?'process':(['watch','compose','iterations','process'].includes(requested)?requested:fallback);
 if(active && active!==name)pause(active);
 active=name;
 if(name==='watch'||name==='compose')mount(name);
 if(name==='compose')mount('watch',true);
 if(name==='iterations')observeCatalogMedia();
 frames.forEach((frame,key)=>{frame.hidden=key!==name;});
 document.getElementById('iterations').hidden=name!=='iterations';document.getElementById('process').hidden=name!=='process';
 document.querySelectorAll('[data-view]').forEach(link=>{if(link.dataset.view===name)link.setAttribute('aria-current','page');else link.removeAttribute('aria-current');});
 document.title='SIMVLTANEA · '+({watch:'Watch',compose:'Compose',iterations:'Iterations',process:'Process'}[name]);
}
let permalinkCard=null;
let catalogMediaObserver=null;
function observeCatalogMedia(){
 const pending=[...document.querySelectorAll('.iteration-still[data-src],.edition-diagram[data-src]')];
 if(!pending.length)return;
 const reveal=image=>{if(!image.dataset.src)return;image.loading='eager';image.src=image.dataset.src;};
 if(!('IntersectionObserver' in globalThis)){pending.forEach(reveal);return;}
 if(!catalogMediaObserver){
  catalogMediaObserver=new IntersectionObserver(entries=>{
   for(const entry of entries){
    if(!entry.isIntersecting)continue;
    reveal(entry.target);catalogMediaObserver.unobserve(entry.target);
   }
  },{rootMargin:'120px 0px'});
 }
 pending.forEach(image=>catalogMediaObserver.observe(image));
}
let mOpen;addEventListener('beforeprint',()=>{document.querySelectorAll('[data-src]').forEach(i=>{i.loading='eager';i.src=i.dataset.src;delete i.dataset.src});const d=document.getElementById('milestones');if(d){mOpen=d.open;d.open=1}});addEventListener('afterprint',()=>{const d=document.getElementById('milestones');if(d&&mOpen!=null)d.open=mOpen});
const filterForm=document.getElementById('catalog-filters');
const filterStorageKey='simvltanea:iteration-filters';
let catalogCards=[];
function filterValues(){return {search:document.getElementById('catalog-search').value.trim().toLocaleLowerCase(),
 kind:document.getElementById('catalog-kind').value,year:document.getElementById('catalog-year').value,capability:document.getElementById('catalog-capability').value};}
function catalogText(card){
 if(card.searchText===undefined){
  const metadata=[...(card.querySelectorAll?.('time[datetime],code[title]')||[])].flatMap(node=>[node.getAttribute('datetime'),node.getAttribute('title')]);
  card.searchText=((card.textContent||'')+' '+(card.dataset.search||'')+' '+metadata.filter(Boolean).join(' ')).replace(/\\s+/g,' ').toLocaleLowerCase();
 }
 return card.searchText;
}
function catalogMatches(card,filters,fragment=''){
 return ((!filters.search||catalogText(card).includes(filters.search))&&
  (filters.kind==='all'||card.dataset.kind===filters.kind)&&
  (filters.year==='all'||card.dataset.year===filters.year)&&
  (!filters.capability||filters.capability==='all'||(card.dataset.capabilities||'').split(' ').includes(filters.capability)))||card.id===fragment;
}
function applyCatalogFilters(save=true,reveal=false){
 if(!filterForm)return;
 const filters=filterValues();const fragment=reveal?location.hash.slice(1):'';let shown=0;
 for(const card of catalogCards){
  const visible=catalogMatches(card,filters,fragment);
  card.hidden=!visible;if(visible)shown++;
 }
 const filtering=filters.search||filters.kind!=='all'||filters.year!=='all'||filters.capability!=='all';
 for(const section of document.querySelectorAll('.catalog-section')){
  const hasMatch=!!section.querySelector('.iteration:not([hidden])');section.hidden=!hasMatch;
  if(filtering&&hasMatch&&section.matches('details'))section.open=true;
 }
 const total=catalogCards.length;document.getElementById('catalog-empty').hidden=shown!==0;
 document.getElementById('catalog-results').textContent=shown===total?`Showing all ${total} iterations.`:`Showing ${shown} of ${total} iterations.`;
 if(save){try{globalThis.localStorage?.setItem(filterStorageKey,JSON.stringify(filters));}catch(error){/* Storage may be disabled; filtering remains available. */}}
}
if(filterForm){
 catalogCards=[...document.querySelectorAll('.iteration')];
 try{
  const saved=JSON.parse(globalThis.localStorage?.getItem(filterStorageKey)||'null');
  if(saved&&typeof saved.search==='string')document.getElementById('catalog-search').value=saved.search;
  if(['all','playable','edition','milestone'].includes(saved?.kind))document.getElementById('catalog-kind').value=saved.kind;
  if([...document.getElementById('catalog-year').options].some(option=>option.value===saved?.year))document.getElementById('catalog-year').value=saved.year;
  if([...document.getElementById('catalog-capability').options].some(option=>option.value===saved?.capability))document.getElementById('catalog-capability').value=saved.capability;
 }catch(error){/* Ignore unavailable storage and malformed old preferences. */}
 const linkedSearch=new URLSearchParams(location.search).get('search');
 if(linkedSearch!==null){
  document.getElementById('catalog-search').value=linkedSearch.slice(0,200);
  document.getElementById('catalog-kind').value='all';document.getElementById('catalog-year').value='all';
 }
 filterForm.addEventListener('input',()=>applyCatalogFilters());
 filterForm.addEventListener('submit',event=>event.preventDefault());
 filterForm.addEventListener('reset',()=>setTimeout(()=>applyCatalogFilters(),0));
 applyCatalogFilters(false,true);
}
function revealPermalink(){
 permalinkCard?.classList.remove('permalink-focus');permalinkCard=null;
 const card=document.getElementById(location.hash.slice(1));
 if(!card?.classList?.contains('iteration')&&!card?.classList?.contains('process-event'))return;
 const section=card.closest('details');if(section)section.open=true;
 card.classList.add('permalink-focus');permalinkCard=card;
 card.tabIndex=-1;card.focus({preventScroll:true});
 card.scrollIntoView({block:'center',behavior:matchMedia('(prefers-reduced-motion: reduce)').matches?'auto':'smooth'});
}
function processCaption(row){
 const head=row.querySelector('h2').textContent+' ('+row.querySelector('time').textContent+')\\n\\n',link='\\n\\n'+row.querySelector('.process-copy-link').dataset.permalink;
 for(const match of row.querySelector('p').textContent.matchAll(/.+?(?:[.!?](?=\\s|$)|$)/g)){
  const sentence=match[0].trim();if(sentence&&(head+sentence+link).length<=280)return head+sentence+link;
 }
 return head.trim()+link;
}
document.addEventListener('click',async event=>{
 const processButton=event.target.closest('.copy-process-caption');
 if(processButton){
  const eventRow=processButton.closest('li');const status=eventRow.querySelector('.process-copy-status');
  const caption=processCaption(eventRow);let fallback=eventRow.querySelector('.caption-fallback');
  try{
   if(!navigator.clipboard?.writeText)throw Error('Clipboard API unavailable');
   await navigator.clipboard.writeText(caption);
   if(fallback)fallback.hidden=true;status.textContent='Caption copied.';
  }catch(error){
   if(!fallback){fallback=document.createElement('textarea');fallback.className='permalink-fallback caption-fallback';
    fallback.readOnly=true;fallback.value=caption;fallback.setAttribute('aria-label','Caption for '+eventRow.querySelector('h2').textContent);processButton.parentNode.after(fallback);}
   fallback.hidden=false;fallback.focus();fallback.select();status.textContent='Copy unavailable. The caption is selected; copy it manually.';
  }
  return;
 }
 const button=event.target.closest('.copy-link');if(!button)return;
 const permalink=button.dataset.permalink.startsWith('#')?new URL('iterations.html',location.origin+location.pathname).href+button.dataset.permalink:button.dataset.permalink;
 const card=button.closest('.iteration, .process-event');const status=card.querySelector('.permalink-tools .copy-status');
 let fallback=card.querySelector('.permalink-fallback:not(.caption-fallback)');
 try{
  await navigator.clipboard.writeText(permalink);
  if(fallback)fallback.hidden=true;status.textContent='Link copied.';
 }catch(error){
  if(!fallback){
   fallback=document.createElement('input');fallback.className='permalink-fallback';fallback.readOnly=true;
   fallback.value=permalink;fallback.setAttribute('aria-label','Permanent link to '+card.querySelector('h2').textContent);
   button.parentNode.after(fallback);
  }
  fallback.hidden=false;fallback.focus();fallback.select();status.textContent='Copy unavailable. The link is selected; copy it manually.';
 }
});
addEventListener('message', event => {
 if(event.origin!==location.origin || event.source!==frames.get('watch')?.contentWindow || event.data?.type!=='simvltanea:watch-url' || typeof event.data.search!=='string')return;
 if(active!=='watch' && frames.get('watch').dataset.preparePosters!==undefined)return;
 const url=new URL(location.href);url.search=event.data.search;history.replaceState(null,'',url);
});
addEventListener('hashchange',()=>{navigate();applyCatalogFilters(false,true);revealPermalink();});
document.addEventListener('visibilitychange',()=>{if(document.hidden&&active)pause(active);});
const deploymentHistory=document.getElementById('deployment-history');
let deploymentHistoryLoaded=false;
let deploymentHistoryLoading=false;
function loadDeploymentHistory(){
 if(deploymentHistoryLoaded||deploymentHistoryLoading||!deploymentHistory?.dataset.history)return;
 deploymentHistoryLoading=true;
 document.getElementById('builds').textContent='Loading the deployment history…';
 fetch(deploymentHistory.dataset.history).then(r=>{if(!r.ok)throw Error();return r.json();}).then(items=>{
  if(!Array.isArray(items))throw Error();
  const list=document.getElementById('builds');list.textContent='';
  for(const item of items){
   const row=document.createElement('li');const link=document.createElement('a');
   link.href=item.url;link.target='_blank';link.rel='noopener';link.textContent=item.title;
   // Several builds share a title ("Recorded upload"); the build's own address word tells their links apart.
   link.setAttribute('aria-label',item.title+' (build '+new URL(item.url).hostname.split('.')[0]+')');
   const detail=document.createElement('small');detail.textContent=item.date+' · '+(item.revision||'revision unrecorded');
   row.append(link,detail);list.append(row);
  }
  deploymentHistoryLoaded=true;
 }).catch(()=>{document.getElementById('builds').textContent='The deployment history could not load. The versions above remain available.';
 }).finally(()=>{deploymentHistoryLoading=false;});
}
deploymentHistory?.addEventListener('toggle',()=>{if(deploymentHistory.open)loadDeploymentHistory();});
navigate();
revealPermalink();
"""
def _compact_script(source: str) -> str:
    """Drop source-only comments and whitespace so shell.js stays inside the catalog ceiling.

    Indentation, whole-line // comments, block comments, and whitespace that is not
    required between identifier characters never reach the page. String and template
    contents are kept. The script has no multi-line template literals.
    """
    lines = [line.strip() for line in source.split('\n')
             if line.strip() and not line.strip().startswith('//')]
    text = '\n'.join(lines)
    out: list[str] = []
    index = 0
    quote = None
    ident = set('abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_$')
    while index < len(text):
        char = text[index]
        if quote:
            out.append(char)
            if char == '\\' and quote != '`':
                if index + 1 < len(text):
                    out.append(text[index + 1])
                    index += 2
                    continue
            if char == quote:
                quote = None
            index += 1
            continue
        if char in "'\"`":
            quote = char
            out.append(char)
            index += 1
            continue
        if text.startswith('/*', index):
            end = text.find('*/', index + 2)
            if end < 0:
                raise ValueError('unclosed block comment in shell.js')
            index = end + 2
            while index < len(text) and text[index] in ' \n\t':
                index += 1
            prev = out[-1] if out else ''
            nxt = text[index] if index < len(text) else ''
            if prev in ident and nxt in ident:
                out.append(' ')
            continue
        if char in ' \n\t':
            nxt_index = index + 1
            while nxt_index < len(text) and text[nxt_index] in ' \n\t':
                nxt_index += 1
            prev = out[-1] if out else ''
            nxt = text[nxt_index] if nxt_index < len(text) else ''
            if prev in ident and nxt in ident:
                out.append(' ')
            index = nxt_index
            continue
        out.append(char)
        index += 1
    compacted = ''.join(out)
    if not compacted.endswith('\n'):
        compacted += '\n'
    return compacted


# Comments and optional whitespace are source-only so shell.js (loaded by Iterations at first paint)
# stays inside the non-raisable catalog budget.
SHELL_JS = _compact_script(SHELL_JS)


ITERATIONS_JSON = '[{"url":"https://2056b2b0.loop-compositor-studio.pages.dev","status":"success","date":"2026-11-08T21:25:14.517203Z","revision":"d6b61b72fc197455837c0fd824a9bfd0dcfafb55","title":"Merge local main (f835939) into GitHub main (e563073) for reconciliation"},{"url":"https://6874f745.loop-compositor-studio.pages.dev","status":"success","date":"2026-11-08T20:59:38.211031Z","revision":"d6b61b72fc197455837c0fd824a9bfd0dcfafb55","title":"Merge local main (f835939) into GitHub main (e563073) for reconciliation"},{"url":"https://bf6d702a.loop-compositor-studio.pages.dev","status":"success","date":"2026-11-08T18:00:39.541369Z","revision":"e563073312b7a085d88af5f15acb0d332c5391ed","title":"Merge pull request #97 from 4444J99/feat/parallel-composition-workspace"},{"url":"https://5af076c9.loop-compositor-studio.pages.dev","status":"success","date":"2026-11-08T17:58:42.829547Z","revision":"ce6c2435f38a17141e777f71b19f440e4c0ef0e5","title":"Give Composition Workspace its own route alongside Studio"},{"url":"https://2ed9367c.loop-compositor-studio.pages.dev","status":"success","date":"2026-11-08T12:56:25.859939Z","revision":"54ba9512f3f500b52e3542d79f6a7a12a08428ec","title":"fix: retain source-owned recovery across native loop stalls"},{"url":"https://ad500a11.loop-compositor-studio.pages.dev","status":"success","date":"2026-11-08T11:55:57.967869Z","revision":"f3c724ecd7d4483e11e8d0b623a8e283cf0501a3","title":"Preserve overdue clip priority through loop-boundary deferrals"},{"url":"https://c58f18b7.loop-compositor-studio.pages.dev","status":"success","date":"2026-11-08T11:23:20.386103Z","revision":"8cc2cf8d55413e80e89c2ea54b999897670721a3","title":"Merge pull request #95 from 4444J99/feat/integrate-adjustable-filters"},{"url":"https://77791df4.loop-compositor-studio.pages.dev","status":"success","date":"2026-11-08T10:31:24.615525Z","revision":"df3ac1d3c2727f4a3c5ac19e9914b830b7e0e992","title":"Recover stalled loop seams when WebKit omits the seeking flag"},{"url":"https://9b3510be.loop-compositor-studio.pages.dev","status":"success","date":"2026-11-08T09:45:35.113255Z","revision":"d2b0393f3f068a248061ef213ca857b58de37534","title":"Wait for each clip entrance before checking ecological image stability"},{"url":"https://504efa8c.loop-compositor-studio.pages.dev","status":"success","date":"2026-11-08T09:05:44.89117Z","revision":"7f4702a63ffe8d35e3ef757779753d2ddd5e8d36","title":"Prioritize native recovery and avoid redundant library decoders"},{"url":"https://77eb8fcc.loop-compositor-studio.pages.dev","status":"success","date":"2026-11-08T08:16:27.299952Z","revision":"540d7cdfbb4b3681e07dd3b2beab211ace525ed4","title":"Recover frozen native loops without replacing logical residents"},{"url":"https://fd14a75e.loop-compositor-studio.pages.dev","status":"success","date":"2026-11-08T07:05:23.353053Z","revision":"50c40f3b0c92743ea43d58e36b7d2d41fa12d97a","title":"Preserve pending Studio edits through media preparation"},{"url":"https://24390369.loop-compositor-studio.pages.dev","status":"success","date":"2026-11-08T05:58:37.720634Z","revision":"207b87f87881b6fce26710b3a7291fc39aa0d7be","title":"Integrate spatial panel workspace with persistent playback repairs"},{"url":"https://1b1f00b6.loop-compositor-studio.pages.dev","status":"success","date":"2026-11-08T04:39:35.353515Z","revision":"5333bb72baa4e47f85e29e5be700ede724c49c4f","title":"Guard handoff readiness and test native seek recovery"},{"url":"https://fafae868.loop-compositor-studio.pages.dev","status":"success","date":"2026-11-08T04:10:39.942605Z","revision":"4998d7389418f555e2d75de0a9e1d3b930fc8335","title":"Restore spatial panels in the audiovisual editing workspace"},{"url":"https://677dcc96.loop-compositor-studio.pages.dev","status":"success","date":"2026-11-08T03:46:51.910662Z","revision":"373e3870a82421ff99a1a3add283ddbece785697","title":"Keep outgoing Lab videos fitted during viewport changes"},{"url":"https://32ac6d2d.loop-compositor-studio.pages.dev","status":"success","date":"2026-11-08T02:53:04.918887Z","revision":"574249bf48d68b68165875a9471e7df9c0768791","title":"fix: evolve personal clips without crossing pending source pools"},{"url":"https://6888f4c6.loop-compositor-studio.pages.dev","status":"success","date":"2026-11-08T02:09:40.036148Z","revision":"d071ef373e2b4e7dc3da3fe6c0fa75d4d8deda59","title":"fix: attempt source-isolated recovery of stalled native loop seeks"},{"url":"https://6061fab7.loop-compositor-studio.pages.dev","status":"success","date":"2026-11-08T01:54:03.513174Z","revision":"1a2742519fc7829431deb58d459e61345d423d5e","title":"feat: integrate editor with adjustable clip filters and native replay coverage"},{"url":"https://2b8d8b66.loop-compositor-studio.pages.dev","status":"success","date":"2026-11-08T01:31:38.676985Z","revision":"0e885ef584291ef3f9754e722fbc4968c81a3da0","title":"feat: integrate editing workspace with reliable source restoration"},{"url":"https://23fc1c10.loop-compositor-studio.pages.dev","status":"success","date":"2026-11-08T01:22:51.748017Z","revision":"97e6e3e75fe5b8310603f91e533cbc7c6dfda089","title":"Merge pull request #90 from 4444J99/fix/webkit-continuity"},{"url":"https://9eb72122.loop-compositor-studio.pages.dev","status":"success","date":"2026-11-08T00:50:01.88666Z","revision":"5dc225a87684012a529bad97770e10a8883d3585","title":"Revert \\"test: evaluate WebKit native-wrap playback reassertion\\""},{"url":"https://97464aea.loop-compositor-studio.pages.dev","status":"success","date":"2026-11-08T00:38:11.408873Z","revision":"ae4e0dc89932ef66753f3a6cfb3e59358e064f16","title":"test: record source progress across playback sampling gaps"},{"url":"https://7a4ec3e2.loop-compositor-studio.pages.dev","status":"success","date":"2026-11-08T00:36:41.465422Z","revision":"083110b76c8b343c4217bbd6e8f03ce1477e5d56","title":"test: evaluate WebKit native-wrap playback reassertion"},{"url":"https://b5586918.loop-compositor-studio.pages.dev","status":"success","date":"2026-11-08T00:16:53.064416Z","revision":"4a9af5d8e539e0af0a9800c9afabbd932f68ece9","title":"Add optional public-domain footage and found-sound sources"},{"url":"https://06279a78.loop-compositor-studio.pages.dev","status":"success","date":"2026-11-08T00:05:59.989079Z","revision":"f43c62eca4426f949ef7b0efcc81d930111a1b4d","title":"test: reuse correlated WebKit resource verification"},{"url":"https://16d63a9f.loop-compositor-studio.pages.dev","status":"success","date":"2026-11-08T00:05:20.741893Z","revision":"191d400fc1ce6347421c6bceeb186bf06c9834f5","title":"Replace slider lab with direct audiovisual arrangement workspace"},{"url":"https://be6a4dbd.loop-compositor-studio.pages.dev","status":"success","date":"2026-11-07T23:59:31.356204Z","revision":"d32a3415a1a61ff179de2e43821a0d6627359620","title":"test: classify delayed media disposal by source identity"},{"url":"https://14238b8f.loop-compositor-studio.pages.dev","status":"success","date":"2026-11-07T23:51:07.574622Z","revision":"8fa80cd058dad34c3ebc002742452abf5d922499","title":"test: preserve every decoded frame with FFmpeg 7"},{"url":"https://0620cdd3.loop-compositor-studio.pages.dev","status":"success","date":"2026-11-07T23:44:13.439951Z","revision":"0e4f0ba4b1d271f0abdbd12715c6adb71df7adca","title":"Merge clip presence filters into the playback repair"},{"url":"https://3d678bfa.loop-compositor-studio.pages.dev","status":"success","date":"2026-11-07T23:34:52.273083Z","revision":"d81eec6dbebb95975f0120427f085989d5803c20","title":"feat: add playable effects lab with independent audiovisual layers"},{"url":"https://e5d9b9de.loop-compositor-studio.pages.dev","status":"success","date":"2026-11-07T23:25:30.391672Z","revision":"f8d31201f4c2506a872db97ac472f8136d16cc76","title":"test: expose WebKit failure diagnostics in CI logs"},{"url":"https://22267eb7.loop-compositor-studio.pages.dev","status":"success","date":"2026-11-07T23:23:45.423044Z","revision":"e4f4eb467bff9ec69f89e0f9b80009bf41f39ec5","title":"test: use spatial colour fixture for neighbour framing"},{"url":"https://4fd3d646.loop-compositor-studio.pages.dev","status":"success","date":"2026-11-07T23:23:39.493987Z","revision":"d25f1c558a5e844e8484887683faf9f354e23130","title":"test: correlate Apple media failures with native playback state"},{"url":"https://0fe8f773.loop-compositor-studio.pages.dev","status":"success","date":"2026-11-07T23:17:57.061637Z","revision":"d0ed94586192b398be5bdc458e89620b57e19016","title":"feat: synchronize adjustable clip audio and image filters"},{"url":"https://7365f793.loop-compositor-studio.pages.dev","status":"success","date":"2026-11-07T22:56:00.4179Z","revision":"e523532d14a3be232349de2ee67204f355d80bab","title":"fix: resolve Apple browser cache path on the runner"},{"url":"https://3236dd5f.loop-compositor-studio.pages.dev","status":"success","date":"2026-11-07T22:53:19.827615Z","revision":"38810e5a794316ccb86cfc7d334f68c7d3f906c3","title":"test: verify sustained Studio playback on Apple WebKit"},{"url":"https://33af4610.loop-compositor-studio.pages.dev","status":"success","date":"2026-11-07T22:48:17.72819Z","revision":"8e3369fe77de4f50fae671a6f77f97f0b1aa7afd","title":"feat: add per-clip audio and visual presence filters"},{"url":"https://278340dc.loop-compositor-studio.pages.dev","status":"success","date":"2026-11-07T22:03:58.87307Z","revision":"0f3743769e75011097d781e7d9c14b8fd66681a3","title":"fix: keep resting loops running and verify handoff frames"},{"url":"https://c1054351.loop-compositor-studio.pages.dev","status":"success","date":"2026-11-07T21:22:23.890564Z","revision":"63612a9a7394d8b4e1ec1d375baaa17eaf265eb9","title":"Merge pull request #88 from 4444J99/docs/studio-ecosystem"},{"url":"https://1ce073eb.loop-compositor-studio.pages.dev","status":"success","date":"2026-11-07T20:42:26.653193Z","revision":"489c3c39b879f92668d31a868c329af0cb0e6faa","title":"fix: publish boomerang libraries with portable no-clobber writes"},{"url":"https://b459ec4b.loop-compositor-studio.pages.dev","status":"success","date":"2026-11-07T20:01:55.205037Z","revision":"a41da9ff9d41fa2799b97819e65e67157ce425fb","title":"test: preserve VFR fixtures and verify committed decoded playback"},{"url":"https://5f07482e.loop-compositor-studio.pages.dev","status":"success","date":"2026-11-07T19:50:59.128801Z","revision":"d7ebe5b1afa82b15b7183fcc1993da3b87f76d28","title":"fix: enforce the four-panel playback budget on touch devices"},{"url":"https://cf2925a6.loop-compositor-studio.pages.dev","status":"success","date":"2026-11-07T19:10:39.616388Z","revision":"a47578a2b29622ddd389b2a6410ecd6505d815ab","title":"fix: pin Pages builds to the verified boomerang library"},{"url":"https://75cafe28.loop-compositor-studio.pages.dev","status":"success","date":"2026-11-07T19:08:32.517014Z","revision":"50aba299662fc4ba75aa79835349d9551f3bec7d","title":"Studio ecosystem preview for PR #88"},{"url":"https://c30d12fb.loop-compositor-studio.pages.dev","status":"success","date":"2026-11-07T19:02:58.003624Z","revision":"50aba299662fc4ba75aa79835349d9551f3bec7d","title":"feat: keep Studio playback continuous and evolve its audiovisual ecosystem"},{"url":"https://be188707.loop-compositor-studio.pages.dev","status":"success","date":"2026-11-07T17:06:28.235501Z","revision":"b1a35037a01376bfd95bd5b81eb23f3e1471ec0a","title":"docs: propose continuous Studio playback and evolving clip ecology"},{"url":"https://3eb09914.loop-compositor-studio.pages.dev","status":"success","date":"2026-11-07T16:41:17.261763Z","revision":"8579c13c91018174c0619cab400df82c902174b2","title":"Merge pull request #87 from 4444J99/fix/pages-staged-library"},{"url":"https://559936a6.loop-compositor-studio.pages.dev","status":"success","date":"2026-11-07T16:37:38.881959Z","revision":"0bee5505d53ab6f1dd8bcda6af251c48536f1cc8","title":"fix(publishing): build Pages from staged Studio and pinned clips"},{"url":"https://7fec0066.loop-compositor-studio.pages.dev","status":"success","date":"2026-11-07T02:20:41.925379Z","revision":"b81c2170e2d7346a4fcfc2cb6d2fe3775bffee8b","title":"Restore generated fallback audio"},{"url":"https://5fef4067.loop-compositor-studio.pages.dev","status":"success","date":"2026-11-07T02:19:19.02436Z","revision":"b81c2170e2d7346a4fcfc2cb6d2fe3775bffee8b","title":"Restore generated fallback audio"},{"url":"https://439faded.loop-compositor-studio.pages.dev","status":"success","date":"2026-11-06T19:17:56.762274Z","revision":null,"title":"Recorded upload"},{"url":"https://ed33655f.loop-compositor-studio.pages.dev","status":"success","date":"2026-11-06T19:17:05.397855Z","revision":null,"title":"Recorded upload"},{"url":"https://b7ef6276.loop-compositor-studio.pages.dev","status":"success","date":"2026-11-06T18:15:46.418978Z","revision":null,"title":"Recorded upload"},{"url":"https://eae78fa4.loop-compositor-studio.pages.dev","status":"success","date":"2026-11-06T17:45:53.487749Z","revision":null,"title":"Recorded upload"},{"url":"https://d8c2a026.loop-compositor-studio.pages.dev","status":"success","date":"2026-11-06T17:23:16.378185Z","revision":null,"title":"Recorded upload"},{"url":"https://fd79c985.loop-compositor-studio.pages.dev","status":"success","date":"2026-11-06T16:26:59.19257Z","revision":null,"title":"Recorded upload"}]'

SHELL_HTML = _shell_html("watch")
ITERATIONS_HTML = _shell_html("iterations")
PROCESS_HTML = _shell_html("process")
