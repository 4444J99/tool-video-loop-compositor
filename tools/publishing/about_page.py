"""Render the public About, Story, and Process pages from repository Markdown sources."""
from __future__ import annotations

import hashlib
from html import escape
from pathlib import Path
import re

from tools.paths import REPO_ROOT


ABOUT_SOURCE = REPO_ROOT / "docs" / "ABOUT.md"
PROCESS_SOURCE = REPO_ROOT / "docs" / "PROCESS.md"
STORY_SOURCE = REPO_ROOT / "docs" / "STORY.md"
CAPTURES = (
    "launch-first-visit.png",
    "launch-twelve-strips.png",
    "launch-authored-portrait.png",
)

STYLE = """
:root{color-scheme:dark;--bg:#101114;--panel:#191b20;--text:#eee;--dim:#b9bcc5;--link:#b3e2be}
*{box-sizing:border-box}html,body{margin:0;background:var(--bg);color:var(--text);font:16px/1.65 system-ui,sans-serif}
header{display:flex;align-items:center;justify-content:space-between;gap:16px;padding:10px 18px;border-bottom:1px solid #34363c}
.brand{letter-spacing:.12em;font-size:12px}nav{display:flex;flex-wrap:wrap;gap:4px}nav a{color:var(--dim);padding:10px;text-decoration:none}
nav a[aria-current]{color:var(--link);background:#343a40;border-radius:6px}main{max-width:960px;margin:auto;padding:48px 24px 72px}
h1{font-size:clamp(2.3rem,7vw,4.8rem);line-height:1;margin:.2em 0 .35em;letter-spacing:-.045em}h2{margin-top:2.4em}
h2 .share{font-size:.65em;text-decoration:none;margin-left:.35em;opacity:.7}h2 .share:focus-visible{opacity:1}
p{max-width:760px;color:var(--dim)}a{color:var(--link)}a:focus-visible{outline:2px solid var(--link);outline-offset:3px}
.button{display:inline-flex;min-height:48px;align-items:center;padding:0 22px;border-radius:999px;background:var(--link);color:#101114;text-decoration:none;font-weight:700}
main>img{display:block;width:100%;max-height:420px;object-fit:cover;border-radius:8px;margin:24px 0}.captures{display:grid;grid-template-columns:repeat(3,1fr);gap:12px;margin:30px 0}.captures img{width:100%;height:100%;max-height:420px;object-fit:cover;border-radius:8px}
ul{padding-left:1.3em}li{margin:.6em 0;color:var(--dim)}footer{border-top:1px solid #34363c;padding:20px 24px;color:var(--dim);text-align:center}
.process-pictures{list-style:none;padding:0;display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,250px),1fr));gap:12px}
.process-pictures li,.process-pictures figure{margin:0}.process-pictures figure{height:100%;padding:16px;background:var(--panel);border-radius:8px}
.process-pictures figure:target{outline:2px solid var(--link)}.process-pictures img{display:block;margin:0 auto 12px}
@media(max-width:700px){header{align-items:flex-start;flex-direction:column}.captures{grid-template-columns:1fr}main{padding-top:30px}}
""".strip()
STYLE_HASH = __import__("base64").b64encode(hashlib.sha256(STYLE.encode()).digest()).decode()
PUBLIC_ORIGIN = "https://loop-compositor-studio.pages.dev"
REPO_BLOB_URL = "https://github.com/4444J99/tool-video-loop-compositor/blob/main"


def _href(value: str) -> str:
    """Keep repository Markdown useful on GitHub while making same-site links local in the build."""
    if value.startswith(PUBLIC_ORIGIN):
        return value[len(PUBLIC_ORIGIN):] or "/"
    if re.match(r"[a-z][a-z0-9+.-]*:|[#/]", value, re.IGNORECASE):
        return value
    # A repository-relative document is not published on the site, so point at its GitHub location.
    return f"{REPO_BLOB_URL}/docs/{value}"


def _inline(text: str) -> str:
    """Render the deliberately small inline Markdown vocabulary used by the two sources."""
    parts: list[str] = []
    cursor = 0
    pattern = re.compile(r"\[([^]]+)\]\(([^)]+)\)|`([^`]+)`")
    for match in pattern.finditer(text):
        parts.append(escape(text[cursor:match.start()]))
        if match.group(3) is not None:
            parts.append(f"<code>{escape(match.group(3))}</code>")
        else:
            parts.append(f'<a href="{escape(_href(match.group(2)), quote=True)}">{escape(match.group(1))}</a>')
        cursor = match.end()
    parts.append(escape(text[cursor:]))
    return "".join(parts)


def markdown_body(source: str, *, share_anchors: bool = False) -> tuple[str, str]:
    """Return title and semantic HTML; reject unsupported Markdown instead of silently changing copy."""
    lines = source.splitlines()
    if not lines or not lines[0].startswith("# "):
        raise ValueError("page source must begin with one level-one heading")
    title = lines[0][2:].strip()
    out: list[str] = []
    paragraph: list[str] = []
    in_list = False

    def flush() -> None:
        nonlocal paragraph
        if paragraph:
            out.append(f"<p>{_inline(' '.join(paragraph))}</p>")
            paragraph = []

    for line in lines[1:]:
        if not line.strip():
            flush()
            if in_list:
                out.append("</ul>")
                in_list = False
        elif line.startswith("## "):
            flush()
            if in_list:
                out.append("</ul>")
                in_list = False
            heading = line[3:].strip()
            slug = re.sub(r"[^a-z0-9]+", "-", heading.lower()).strip("-")
            share = (f'<a class="share" href="#{escape(slug, quote=True)}" '
                     f'aria-label="Share the section {escape(heading, quote=True)}">#</a>' if share_anchors else '')
            out.append(f'<h2 id="{escape(slug, quote=True)}">{escape(heading)}{share}</h2>')
        elif line.startswith("- "):
            flush()
            if not in_list:
                out.append("<ul>")
                in_list = True
            out.append(f"<li>{_inline(line[2:])}</li>")
        elif line.startswith("[") and "](" in line and line.endswith("){: .button}"):
            flush()
            label, href = re.fullmatch(r"\[([^]]+)\]\(([^)]+)\)\{: \.button\}", line).groups()
            out.append(f'<p><a class="button" href="{escape(_href(href), quote=True)}">{escape(label)}</a></p>')
        elif line.startswith("!["):
            flush()
            match = re.fullmatch(r"!\[([^]]+)\]\(([^)]+)\)", line)
            if not match:
                raise ValueError(f"unsupported image syntax: {line}")
            image_source = match.group(2)
            if image_source.startswith("../evidence/visual-proof/frames/"):
                image_source = "captures/" + Path(image_source).name
            out.append(f'<img src="{escape(image_source, quote=True)}" alt="{escape(match.group(1), quote=True)}">')
        elif line.startswith(("#", ">", "```")):
            raise ValueError(f"unsupported Markdown: {line}")
        else:
            paragraph.append(line.strip())
    flush()
    if in_list:
        out.append("</ul>")
    body = "\n".join(out)
    # Only images that sit next to each other form a responsive gallery; a lone image between paragraphs stays inline.
    body = re.sub(r'<img src="captures/[^>]*>(?:\n<img src="captures/[^>]*>)+',
                  lambda run: f'<div class="captures">{run.group(0)}</div>', body)
    return title, body


def render_page(source: Path, current: str) -> bytes:
    title, body = markdown_body(Path(source).read_text(encoding="utf-8"), share_anchors=current == "story")
    return page_shell(title, body, current)


def page_shell(title: str, body: str, current: str) -> bytes:
    nav = "".join(
        f'<a href="{href}"' + (' aria-current="page"' if name == current else '') + f'>{label}</a>'
        for name, label, href in (("about", "About", "/about/"), ("studio", "Studio", "/#watch"),
                                  ("story", "Story", "/story/"),
                                  ("versions", "Versions", "/iterations.html"),
                                  ("process", "Process", "/process.html"),
                                  ("pictures", "Pictures", "/process/pictures/"),
                                  ("history", "History", "/history/"),
                                  ("terms", "Terms", "/terms/"),
                                  ("not-recovered", "Not recovered", "/not-recovered/")))
    csp = f"default-src 'none'; img-src 'self'; style-src 'sha256-{STYLE_HASH}'; base-uri 'none'; form-action 'none'"
    return (f'<!doctype html>\n<html lang="en"><head><meta charset="utf-8">\n'
            f'<meta name="viewport" content="width=device-width,initial-scale=1">\n'
            f'<meta http-equiv="Content-Security-Policy" content="{csp}">\n'
            f'<title>{escape(title)} · SIMVLTANEA</title><style>{STYLE}</style></head>\n'
            f'<body><header><strong class="brand">SIMVLTANEA</strong><nav aria-label="Main navigation">{nav}</nav></header>\n'
            f'<main><h1>{escape(title)}</h1>\n{body}</main><footer>SIMVLTANEA</footer></body></html>\n').encode()


def public_pages() -> dict[str, bytes]:
    pages = {"about/index.html": render_page(ABOUT_SOURCE, "about"),
             "story/index.html": render_page(STORY_SOURCE, "story")}
    from tools.publishing.iterations_poster import POSTER_PATH, render_poster
    pages[POSTER_PATH] = render_poster()
    from tools.publishing.terms_page import TERMS_PATH, render_terms
    pages[TERMS_PATH] = render_terms()
    from tools.publishing.safety_page import SAFETY_PATH, render_safety
    pages[SAFETY_PATH] = render_safety()
    from tools.publishing.history_page import HISTORY_PATH, render_history
    pages[HISTORY_PATH] = render_history()
    from tools.publishing.era_pages import era_pages
    pages.update(era_pages())
    from tools.publishing.not_recovered_page import NOT_RECOVERED_PATH, render_not_recovered
    pages[NOT_RECOVERED_PATH] = render_not_recovered()
    from tools.publishing.compare_page import COMPARE_PATH, render_compare
    pages[COMPARE_PATH] = render_compare()
    from tools.publishing.process_pictures import picture_page_files
    pages.update(picture_page_files())
    capture_root = REPO_ROOT / "evidence" / "visual-proof" / "frames"
    pages.update({f"{page}/captures/{name}": (capture_root / name).read_bytes()
                  for page in ("about", "story") for name in CAPTURES})
    return pages
