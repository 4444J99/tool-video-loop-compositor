"""Hold the built public site to a first-load weight budget and to its own host.

For every HTML page of the built site (``SITE_DIR`` or ``--site-dir``) this computes the first-load weight: the page
plus everything it references that loads before interaction, followed transitively through stylesheets and scripts.
Each page falls in one kind (``studio``, ``replay``, ``catalog`` and so on, matched by the path globs in
``config/site-budget.json``) and fails above that kind's byte budget. Any reference to a host other than the site's
own (fonts, CDNs, analytics, embeds) fails too, unless the config names the host with a reason.

What counts as loaded before interaction:

* from HTML: ``script src``, ``link`` stylesheets, icons, manifest and preloads, ``img``/``source``/``srcset``/
  ``poster``/``iframe``/``embed``/``object`` sources, and ``video``/``audio`` sources unless ``preload="none"``.
  An ``img`` with both ``hidden`` and ``loading="lazy"`` is not rendered on screen and is not counted (print loads it);
* from CSS: ``@import`` and ``url()``;
* from inline SVG in a page: ``image``, ``use``, ``feImage`` and ``script`` ``href``/``xlink:href``;
* from an embedded SVG: its ``href``/``xlink:href``/``src`` references and CSS ``url()``;
* from a page whose kind lists ``also_loads``: those documents with everything they load (the front page mounts
  Watch in an iframe as soon as it opens, which the HTML scan cannot see);
* from scripts: quoted strings that name a file of the site with a loadable extension (scripts, styles, data, images,
  fonts). Clip media (``.mp4``, ``.webm``, ``.mp3``) named only by a script is streamed after the visitor acts
  and is not counted; the offline worker (``sw.js``) is counted but its cache list is not followed; ``<a href>`` links are not loaded and are not counted.

Run ``python3 -m tools.verification.verify_site_budget`` after the site build. ``--measure`` prints the measured
weights with the budget that gives each kind 25% headroom, for changing a budget on purpose (see
``docs/authoring/STUDIO_DEPLOYMENT.md``). The exit status is non-zero on any finding.
"""
from __future__ import annotations

import argparse
import fnmatch
import html
import json
import posixpath
import re
import sys
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote, urljoin, urlsplit

SCHEMA = "simvltanea.site-budget/1"
CONFIG_NAME = "site-budget.json"
HEADROOM = 0.25
# This product limit is deliberately independent of the configurable per-kind
# budgets.  Keeping it here means a future catalog feature cannot make the gate
# green merely by relaxing config/site-budget.json.
ITERATIONS_FIRST_LOAD_MAX_BYTES = 150 * 1024
TEXT_SUFFIXES = {".html", ".css", ".js", ".mjs", ".json", ".webmanifest", ".xml", ".txt", ".svg"}
# Files a script can fetch or inject that a page loads before interaction. Clip media is deliberately absent.
SCRIPT_LOADABLE = {".js", ".mjs", ".css", ".json", ".png", ".jpg", ".jpeg", ".gif", ".webp", ".avif", ".svg", ".ico",
                   ".woff", ".woff2", ".ttf", ".otf", ".webmanifest"}
# Clip media a script names is streamed after the visitor acts, even when a script fetches it.
CLIP_MEDIA = {".mp4", ".webm", ".mp3", ".ogg", ".m4a", ".wav"}
# The offline worker caches the whole site in the background after the page has loaded; it is counted itself but its
# file list is not followed. A script is the worker only when another script registers it by name.
REGISTER_RE = re.compile(r"""serviceWorker\s*\.\s*register\s*\(\s*(["'`])([^"'`\n]{1,200})\1""")
# Explicit loading operations: the argument is a request whatever its extension.
WORKER_RE = re.compile(
    r"""\bnew\s+(?:Shared)?Worker\s*\(\s*(?:(["'`])([^"'`\n]{1,200})\1|new\s+URL\s*\(\s*(["'`])([^"'`\n]{1,200})\3\s*,\s*import\s*\.\s*meta\s*\.\s*url\s*\))""")
LOADING_CALL_RE = re.compile(
    r"""(?:\bfetch\s*\(|\bimportScripts\s*\(|\bnew\s+(?:Shared)?Worker\s*\(|\bimport\s*\(|\.src\s*=(?!=))\s*(["'`])([^"'`\n]{1,200})\1""")
LOADING_RELS = {"stylesheet", "icon", "shortcut", "apple-touch-icon", "manifest", "modulepreload", "preload", "mask-icon"}
URL_RE = re.compile(r"""(?<![A-Za-z0-9_])https?://[^\s"'<>`)\\,;]+""", re.IGNORECASE)
PROTOCOL_RELATIVE_RE = re.compile(r"""(?:url\(\s*|@import\s+|["'`=])\s*["']?(//[^\s/"'<>`)\\?#,;]+)""")
STATIC_IMPORT_RE = re.compile(r"""(?:^|[;}\s])(?:import|export)\b[^;"'`]*?\bfrom\s*(["'`])([^"'`\n]{1,200})\1|(?:^|[;}\s])import\s*(["'`])([^"'`\n]{1,200})\3""")
IMPORT_BEFORE_RE = re.compile(r"""(?:\bfrom|\bimport|\bimport\s*\()\s*\(?\s*$""")
CSS_REF_RE = re.compile(r"""url\(\s*(?:"([^"]*)"|'([^']*)'|([^)"'\s]*))\s*\)|@import\s+(?:"([^"]*)"|'([^']*)')""", re.IGNORECASE)
JS_STRING_RE = re.compile(r"""(["'`])((?:(?!\1)[^\n\\]){1,200})\1""")
SVG_LOADING = {"image", "use", "feimage", "script", "mpath"}  # elements whose href loads; <a href> only navigates


class _Refs(HTMLParser):
    """The URLs an HTML page loads before interaction, and its inline style and script text."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.loads: list[str] = []
        self.inline_css: list[str] = []
        self.inline_js: list[str] = []
        self._text_into: list[str] | None = None
        self.base: str | None = None  # the first <base href>, which every other relative reference resolves against
        self._deferred_media = False  # inside a <video>/<audio> that says preload="none"
        self._templates: list[bool] = []  # open <template>s, True for an inert one (a declarative shadow root is live)
        self.groups: list[list[str]] = []  # <picture> alternatives: the browser loads one candidate per group
        self.images: list[str] = []  # URLs loaded as images (<img>, srcset, poster): an SVG there runs in image mode
        self._picture: list[str] | None = None
        self._media_src = False  # the open <video>/<audio> names its own src
        self._media: list[str] | None = None  # <source> alternatives of the open <video>/<audio>: the browser plays one
        self.candidates: list[str] = []  # every srcset candidate: a display density may download any of them (host checks)

    def handle_starttag(self, tag, attrs):
        a = {k: (v or "") for k, v in attrs}
        if tag == "template":
            self._templates.append(not ({"shadowrootmode", "shadowroot"} & set(a)))
            return
        if any(self._templates):  # an inert template's content loads nothing until it is instantiated
            return
        if tag == "picture":
            self._picture = []
        if tag == "iframe" and a.get("srcdoc"):  # the framed document is inline: its loads are this page's loads
            inner = _Refs()
            inner.feed(a["srcdoc"])
            def rebased(url: str, inner=inner) -> str:  # the framed document's own <base href> applies to its references
                return urljoin(inner.base, url.strip()) if inner.base else url
            self.loads += [rebased(u) for u in inner.loads]
            self.inline_css += inner.inline_css
            self.inline_js += inner.inline_js
            self.groups += [[rebased(u) for u in group] for group in inner.groups]
            self.images += [rebased(u) for u in inner.images]
            self.candidates += [rebased(u) for u in inner.candidates]
        if tag == "base" and self.base is None and a.get("href", "").strip():
            self.base = a["href"].strip()
        svg_ref = a.get("href") or a.get("xlink:href")
        if tag in ("image", "use", "feimage") and svg_ref:  # inline SVG loads these like an <img>
            self.loads.append(svg_ref)
            if tag in ("image", "feimage"):  # an SVG used as an image loads no external resources
                self.images.append(svg_ref)
        script_type = a.get("type", "").lower().split(";")[0].strip()
        if tag == "script":
            executable = script_type in ("", "text/javascript", "application/javascript", "module", "text/ecmascript",
                                         "application/ecmascript")
            if (a.get("src") or svg_ref) and executable:  # a data block (JSON, importmap, template) never fetches its src
                self.loads.append(a.get("src") or svg_ref)
            elif executable:
                self._text_into = self.inline_js
        elif tag == "style":
            self._text_into = self.inline_css
        elif tag == "link":
            rels = set(a.get("rel", "").lower().split())
            if a.get("href") and rels & LOADING_RELS:
                self.loads.append(a["href"])
        elif tag in ("img", "source", "iframe", "embed", "track", "input"):
            # hidden + loading=lazy is not rendered on screen, so the browser does not fetch it until print.
            print_only = tag == "img" and "hidden" in a and a.get("loading", "").lower() == "lazy"
            if not print_only and (tag != "input" or a.get("type", "").lower() == "image"):
                width_set = tag in ("img", "source") and re.search(r"(?:\d\s*w|(?<![\d.])1(?:\.0+)?\s*x)\s*(?:,|$)", a.get("srcset", ""))
                if a.get("src") and not width_set and not (tag in ("source", "track") and self._deferred_media) \
                        and not (tag == "iframe" and "srcdoc" in a):  # srcdoc wins: the fallback src is never requested
                    self._load(a["src"], tag)  # a width descriptor or an explicit 1x candidate replaces src, so src is not downloaded
        elif tag in ("video", "audio"):
            self._deferred_media = a.get("preload", "").lower() == "none" and "autoplay" not in a  # autoplay overrides the hint
            self._media = [] if not a.get("src") else None
            self._media_src = bool(a.get("src"))
            if a.get("src") and not self._deferred_media:
                self.loads.append(a["src"])
            if a.get("poster"):
                self.loads.append(a["poster"])
                self.images.append(a["poster"])
        elif tag == "object" and a.get("data"):
            self.loads.append(a["data"])
        print_only = tag == "img" and "hidden" in a and a.get("loading", "").lower() == "lazy"
        if not print_only:
            for name in ("srcset", "imagesrcset"):
                self.candidates += [c.split()[0] for c in a.get(name, "").split(",") if c.split()]
                best = _largest_candidate(a.get(name, ""))
                if best:
                    self._load(best, tag)
        if a.get("style"):
            self.inline_css.append(a["style"])

    def _load(self, url: str, tag: str) -> None:
        """An image candidate inside a ``<picture>`` is one alternative of its group; anything else is a load."""
        if tag == "source" and self._media_src:  # the parent's src wins: nested sources are never requested
            return
        if tag == "source" and self._media is not None:
            self._media.append(url)
            return
        if tag in ("img", "source", "input", "link"):
            self.images.append(url)
        (self._picture if self._picture is not None and tag in ("img", "source") else self.loads).append(url)

    def handle_endtag(self, tag):
        if tag == "template":
            if self._templates:
                self._templates.pop()
        elif tag in ("script", "style"):
            self._text_into = None
        elif tag in ("video", "audio"):
            self._deferred_media = False
            self._media_src = False
            if self._media:
                self.groups.append(self._media)
            self._media = None
        elif tag == "picture" and self._picture is not None:
            self.groups.append(self._picture)
            self._picture = None

    def handle_data(self, data):
        if self._text_into is not None and not any(self._templates):
            self._text_into.append(data)


class _SvgRefs(HTMLParser):
    """The references an SVG document loads: images, uses, scripts and ``src`` attributes, not ``<a href>`` links."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.loads: list[str] = []
        self.css: list[str] = []
        self.js: list[str] = []
        self._in_style = False
        self._in_script = False

    def handle_starttag(self, tag, attrs):
        a = {k.lower(): (v or "") for k, v in attrs}
        if tag in SVG_LOADING:
            ref = a.get("href") or a.get("xlink:href")
            if ref:
                self.loads.append(ref)
        if a.get("src"):
            self.loads.append(a["src"])
        if a.get("style"):
            self.css.append(a["style"])
        self._in_style = tag == "style"
        self._in_script = tag == "script" and not a.get("href") and not a.get("xlink:href")

    def handle_endtag(self, tag):
        if tag == "style":
            self._in_style = False
        elif tag == "script":
            self._in_script = False

    def handle_data(self, data):
        if self._in_style:
            self.css.append(data)
        elif self._in_script:
            self.js.append(data)


def _regex_allowed(text: str, i: int) -> bool:
    """A ``/`` after an operator, an opening bracket or the start of the text begins a regex literal, not a division."""
    before = text[:i].rstrip()
    return not before or before[-1] in "=(,:;!&|?{}[+-*%<>~^" or before.endswith(("return", "typeof"))


def _strip_js_comments(text: str) -> str:
    """The script with ``//`` and ``/* */`` comments blanked, so an apostrophe in a comment cannot pair with a quote
    in code. Strings and template literals are copied through untouched."""
    out: list[str] = []
    i, n = 0, len(text)
    while i < n:
        c = text[i]
        if c in "\"'`":
            j = i + 1
            while j < n and text[j] != c and not (c != "`" and text[j] == "\n"):
                j += 2 if text[j] == "\\" else 1
            out.append(text[i:j + 1])
            i = j + 1
        elif c == "/" and not text.startswith(("//", "/*"), i) and _regex_allowed(text, i):
            j, in_class = i + 1, False  # a regex literal: copy it through so its slashes are not read as a comment
            while j < n and text[j] != "\n" and (in_class or text[j] != "/"):
                if text[j] == "\\":
                    j += 1
                elif text[j] == "[":
                    in_class = True
                elif text[j] == "]":
                    in_class = False
                j += 1
            out.append(text[i:j + 1])
            i = j + 1
        elif text.startswith("//", i) and (i == 0 or text[i - 1] != ":"):
            j = text.find("\n", i)
            j = n if j < 0 else j
            out.append(" ")
            i = j
        elif text.startswith("/*", i):
            j = text.find("*/", i + 2)
            j = n if j < 0 else j + 2
            out.append(" ")
            i = j
        else:
            out.append(c)
            i += 1
    return "".join(out)


def _largest_candidate(srcset: str) -> str | None:
    """The one ``srcset`` candidate a browser downloads: the largest ``w`` or ``x`` descriptor (a bare URL is 1x).

    The candidates are alternatives, so summing them would count downloads that never happen together.
    """
    best: tuple[float, str] | None = None
    for candidate in srcset.split(","):
        pieces = candidate.split()
        if not pieces:
            continue
        weight = 1.0
        if len(pieces) > 1:
            try:
                weight = float(pieces[1][:-1])
            except ValueError:
                weight = 1.0
        if best is None or weight > best[0]:
            best = (weight, pieces[0])
    return best[1] if best else None


def _is_own(host: str, own: tuple[str, ...]) -> bool:
    """The one own-host policy: the host itself or any of its deployment subdomains (also used by ``host_allowed``)."""
    host = host.rstrip(".")
    return any(host == name or host.endswith("." + name) for name in own)


def _local(ref: str, base: str, own: tuple[str, ...] = ()) -> str | None:
    """The site-relative path a reference resolves to, or ``None`` for data:, fragments and other hosts' URLs.

    An absolute URL on one of the ``own`` hosts names a staged file just as a relative one does, so it resolves to
    that file; otherwise changing ``href="x.png"`` to the absolute form would hide its weight.
    """
    ref = ref.strip()
    parts = urlsplit(ref)
    if parts.scheme in ("http", "https", "") and parts.netloc and _is_own((parts.hostname or "").lower(), own):
        return _local(parts.path or "/", base)
    if not ref or ref.startswith(("#", "data:", "blob:", "javascript:", "mailto:")) or re.match(r"^(?:[a-z][a-z0-9+.-]*:)?//", ref, re.I):
        return None
    if re.match(r"^[a-z][a-z0-9+.-]*:", ref, re.I):
        return None
    path = unquote(urlsplit(ref).path)
    if not path:
        return None
    joined = path.lstrip("/") if path.startswith("/") else posixpath.join(posixpath.dirname(base), path)
    resolved = posixpath.normpath(joined)
    if resolved == ".":  # the site root is its index page
        return "index.html"
    return None if resolved.startswith("..") else resolved


def _html_refs(urls: list[str], page: str, base: str | None, own: tuple[str, ...]) -> list[str]:
    """Site paths an HTML page's references resolve to, honoring its ``<base href>``.

    A relative reference joins the base URL first. A base on a foreign host sends relative references off the site,
    so they load nothing of ours; an own-host or relative base moves the directory they resolve from.
    """
    if not base:
        return [r for r in (_local(u, page, own) for u in urls) if r]
    parts = urlsplit(base)
    anchor = page
    if parts.netloc and not _is_own((parts.hostname or "").lower(), own):
        anchor = None
    elif not parts.scheme.startswith("data") and not base.startswith(("#", "javascript:")):
        path = unquote(parts.path)
        local = _local(parts.path or "/", page, ()) if not parts.netloc else posixpath.normpath(path.lstrip("/") or ".")
        if local is not None:
            local = "" if local == "." else local
            anchor = posixpath.join(local, "_") if path.endswith("/") or not posixpath.splitext(local)[1] else local
    refs = []
    for url in urls:
        absolute = bool(re.match(r"^(?:[a-z][a-z0-9+.-]*:)?//", url.strip(), re.I)) or bool(urlsplit(url.strip()).scheme)
        if absolute or anchor is not None:
            resolved = _local(url, anchor or page, own)
            if resolved:
                refs.append(resolved)
    return refs


def _resolve(site: Path, rel: str) -> str | None:
    """A directory reference loads its ``index.html``; a missing file loads nothing."""
    target = site / rel
    if target.is_dir():
        rel = posixpath.join(rel, "index.html")
        target = site / rel
    return rel if target.is_file() else None


def _css_refs(text: str) -> list[str]:
    refs = []
    text = re.sub(r"/\*.*?(?:\*/|$)", " ", text, flags=re.S)  # a commented-out declaration loads nothing
    for match in CSS_REF_RE.finditer(text):
        refs.append(next(group for group in match.groups() if group is not None))
    return refs


FONT_FACE_RE = re.compile(r"@font-face\s*\{[^}]*\}", re.I)
FONT_SRC_RE = re.compile(r"(?:^|[;{\s])src\s*:([^;}]*)", re.I)
META_URL_RE = re.compile(r"""\bnew\s+URL\s*\(\s*(["'`])([^"'`\n]{1,200})\1\s*,\s*import\s*\.\s*meta\s*\.\s*url\s*\)""")


def _css_split(text: str) -> tuple[list[str], list[list[str]]]:
    """``(plain references, font source groups)``: the ``src`` list of an ``@font-face`` is a set of alternatives of
    which the browser downloads one, so each list is a group (the heaviest stands in for it, as for ``<picture>``)."""
    text = re.sub(r"/\*.*?(?:\*/|$)", " ", text, flags=re.S)
    groups: list[list[str]] = []
    for face in FONT_FACE_RE.findall(text):
        for src in FONT_SRC_RE.findall(face):
            urls = _css_refs(src)
            if urls:
                groups.append(urls)
    plain = FONT_FACE_RE.sub(" ", text)
    return _css_refs(plain), groups


def _heaviest(site: Path, group: list[str], base: str, own: tuple[str, ...]) -> tuple[str, bool] | None:
    options = [r for r in (_local(u, base, own) for u in group) if r and _resolve(site, r)]
    if not options:
        return None
    return max(options, key=lambda r: (site / _resolve(site, r)).stat().st_size), True


def _js_refs(text: str, site: Path, base: str, own: tuple[str, ...] = (), script: str | None = None) -> list[str]:
    """Site files a script names. A module ``import`` specifier resolves against the importing script first; every
    other string (``fetch``, ``src`` assignments) resolves against the owning document ``base`` first, then the
    script's directory, then the root."""
    found = []
    text = _strip_js_comments(text)
    explicit = {m.start(2) for m in LOADING_CALL_RE.finditer(text)}
    threads = {m.start(g) for m in WORKER_RE.finditer(text) for g in (2, 4) if m.group(g)}  # queued as their own context by first_load
    meta = {m.start(2) for m in META_URL_RE.finditer(text)}  # new URL('x', import.meta.url): relative to this script
    for match in JS_STRING_RE.finditer(text):
        if match.start(2) in threads:
            continue
        value = match.group(2)
        if "${" in value or " " in value:
            continue
        suffix = posixpath.splitext(urlsplit(value).path)[1].lower()
        if suffix in CLIP_MEDIA or (suffix not in SCRIPT_LOADABLE and match.start(2) not in explicit | meta):
            continue
        is_import = match.start(2) in meta or bool(IMPORT_BEFORE_RE.search(text[max(0, match.start() - 40):match.start()]))
        order = (script, base, "index.html") if is_import else (base, script, "index.html")
        for anchor in dict.fromkeys(a for a in order if a):
            rel = _local(value, anchor, own)
            if rel and (site / rel).is_file():
                found.append(rel)
                break
    return found


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8", errors="replace")


def _discover(code: str, site: Path, owner: str, rel: str, own: tuple[str, ...], workers: set[str]) -> list[str]:
    """Record the scripts ``code`` registers as the offline worker; return those it starts with ``new Worker``."""
    threads: list[str] = []
    for pattern, found in ((REGISTER_RE, workers), (WORKER_RE, threads)):
        for match in pattern.finditer(code):
            url_form = pattern is WORKER_RE and match.group(4) is not None  # relative to the script itself
            for anchor in ((rel, owner) if url_form else (owner, rel)):
                path = _local(match.group(4) if url_form else match.group(2), anchor, own)
                if path and (site / path).is_file():
                    found.add(path) if isinstance(found, set) else found.append(path)
                    break
    return threads


def first_load(site: Path, page: str, own: tuple[str, ...] = (), _workers: frozenset[str] = frozenset()) -> dict[str, int]:
    """Map each file the page loads before interaction (the page included) to its size in bytes.

    ``own`` lists the hosts whose absolute URLs name staged files. Strings in a script resolve against the document
    that loads it (the page, or the framed page inside a replay wrapper), so each queued file carries its owner.
    """
    files: dict[str, int] = {}
    queue = [(page, page, False)]
    visited: set[tuple[str, str, bool]] = set()  # a shared script is traversed once per owning document or worker
    workers: set[str] = set(_workers)  # scripts another script registers as the offline worker
    while queue:
        rel, owner, image_mode = queue.pop()
        key = (rel, owner, image_mode)  # a worker is queued as its own owner, so it is a separate context from the document's copy
        if key in visited:
            continue
        visited.add(key)
        files[rel] = (site / rel).stat().st_size
        suffix = posixpath.splitext(rel)[1].lower()
        refs: list[tuple[str, bool]] = []  # (reference, loaded as an image)
        started: list[str] = []  # scripts this file starts with ``new Worker(...)``: they resolve requests against themselves
        if suffix in (".html", ".css", ".js", ".mjs", ".svg"):
            text = _read(site / rel)
            if suffix == ".html":
                owner = rel
                parser = _Refs()
                parser.feed(text)
                for u in dict.fromkeys(parser.loads):  # one URL can load both ways: as an image and as a document
                    as_images = parser.images.count(u)
                    for r in _html_refs([u], rel, parser.base, own):
                        if as_images:
                            refs.append((r, True))
                        if parser.loads.count(u) > as_images:
                            refs.append((r, False))
                for group in parser.groups:  # the heaviest alternative stands in for the one the browser picks
                    options = [r for u in group for r in _html_refs([u], rel, parser.base, own) if _resolve(site, r)]
                    if options:
                        refs.append((max(options, key=lambda r: (site / _resolve(site, r)).stat().st_size), True))
                for css in parser.inline_css:
                    plain, faces = _css_split(css)
                    refs += [(r, True) for r in _html_refs(plain, rel, parser.base, own)]
                    for face in faces:
                        options = [r for u in face for r in _html_refs([u], rel, parser.base, own) if _resolve(site, r)]
                        if options:
                            refs.append((max(options, key=lambda r: (site / _resolve(site, r)).stat().st_size), True))
                for js in parser.inline_js:
                    started += _discover(_strip_js_comments(js), site, rel, rel, own, workers)
                    refs += [(r, False) for r in _js_refs(js, site, rel, own)]
            elif suffix == ".svg" and not image_mode:
                # An SVG embedded as a document (<object>, <iframe>, <embed>) loads its own images, stylesheets and
                # scripts. Through <img> or a CSS background it runs in image mode and loads nothing external.
                owner = rel  # the SVG is the document its scripts' requests resolve against
                svg = _SvgRefs()
                svg.feed(text)
                split = [_css_split(css) for css in svg.css]
                svg_urls = svg.loads + [u for plain, _ in split for u in plain]
                refs = [(r, True) for r in (_local(u, rel, own) for u in svg_urls) if r]
                refs += [h for h in (_heaviest(site, g, rel, own) for _, faces in split for g in faces) if h]
                for js in svg.js:  # an inline SVG script runs when the SVG is embedded as a document
                    started += _discover(_strip_js_comments(js), site, rel, rel, own, workers)
                    refs += [(r, False) for r in _js_refs(js, site, rel, own)]
            elif suffix == ".svg":
                pass  # image mode: no scripts run and no external resource loads
            elif suffix == ".css":
                plain, faces = _css_split(text)
                refs = [(r, True) for r in (_local(u, rel, own) for u in plain) if r]
                refs += [h for h in (_heaviest(site, g, rel, own) for g in faces) if h]
            elif rel not in workers:
                started += _discover(_strip_js_comments(text), site, owner, rel, own, workers)
                refs = [(r, False) for r in _js_refs(text, site, owner, own, rel)]
        for ref, as_image in refs:
            resolved = _resolve(site, ref)
            if resolved:
                queue.append((resolved, owner, as_image))
        queue += [(path, path, False) for path in started]
    if workers - set(_workers):
        # A worker file queued before the script that registers it was expanded: walk again knowing the workers.
        return first_load(site, page, own, frozenset(workers))
    return files


def kind_of(page: str, kinds: list[dict]) -> dict:
    for kind in kinds:
        if any(fnmatch.fnmatchcase(page, pattern) for pattern in kind["match"]):
            return kind
    raise KeyError(page)


def host_allowed(host: str, config: dict) -> bool:
    host = host.lower().rstrip(".")
    return _is_own(host, tuple(config["hosts"]["own"])) or host in config["hosts"]["allowed"]


def _host_of(url: str) -> str:
    url = url.strip()
    if url.startswith("//"):
        url = "https:" + url
    return (urlsplit(url).hostname or "").lower() if re.match(r"^(?:https?:)?//", url, re.I) else ""


def external_references(site: Path, config: dict) -> list[tuple[str, int, str]]:
    """``(file, line, host)`` for every reference in the site's text files to a host that is not allowed.

    Each line is read as written and again with HTML character references decoded, so ``https&#58;//host`` is seen.
    The host is the parsed hostname of the whole authority, so ``//own.host@evil.org`` is evil.org.
    """
    found: list[tuple[str, int, str]] = []
    for path in sorted(site.rglob("*")):
        if not path.is_file() or path.suffix.lower() not in TEXT_SUFFIXES and path.name != "_headers":
            continue
        name = path.relative_to(site).as_posix()
        for number, raw in enumerate(_read(path).splitlines(), 1):
            hosts = []
            for line in dict.fromkeys((raw, html.unescape(raw))):
                hosts += [urlsplit(m.group(0)).hostname or "" for m in URL_RE.finditer(line)]
                for match in PROTOCOL_RELATIVE_RE.finditer(line):
                    host = _host_of(match.group(1))
                    if "." in host:
                        hosts.append(host)
            for host in dict.fromkeys(host.lower() for host in hosts):
                if not host_allowed(host, config):
                    found.append((name, number, host))
    return found


def _js_loads(text: str) -> list[str]:
    """Literals a script hands to a loading call, plus its static ``import``/``export ... from`` specifiers."""
    code = _strip_js_comments(text)
    urls = [m.group(2) for m in LOADING_CALL_RE.finditer(code)]
    urls += [m.group(2) or m.group(4) for m in STATIC_IMPORT_RE.finditer(code)]
    return urls


def _image_only_svgs(site: Path, own: tuple[str, ...]) -> set[str]:
    """SVG files that are referenced as images (``<img>``, srcset, CSS) and never embedded as a document."""
    as_image: set[str] = set()
    as_document: set[str] = set()
    for path in sorted(site.rglob("*")):
        suffix = path.suffix.lower()
        if not path.is_file() or suffix not in (".html", ".css", ".svg", ".js", ".mjs"):
            continue
        rel = path.relative_to(site).as_posix()
        text = _read(path)
        images: list[str] = []
        documents: list[str] = []
        if suffix == ".html":
            parser = _Refs()
            parser.feed(text)
            images = parser.images + [u for g in parser.groups for u in g] + parser.candidates
            images += [u for css in parser.inline_css for u in _css_refs(css)]
            documents = [u for u in parser.loads if u not in parser.images]
            documents += [u for js in parser.inline_js for u in _js_loads(js)]
        elif suffix == ".css":
            images = _css_refs(text)
        elif suffix in (".js", ".mjs"):
            documents = _js_loads(text)
        else:
            svg = _SvgRefs()
            svg.feed(text)
            documents = svg.loads
            images = [u for css in svg.css for u in _css_refs(css)]
        for urls, bucket in ((images, as_image), (documents, as_document)):
            for url in urls:
                target = _local(url, rel, own)
                if target and target.lower().endswith(".svg"):
                    bucket.add(target)
    return as_image - as_document


def loading_references(site: Path, config: dict) -> list[tuple[str, str]]:
    """``(file, host)`` for every reference that loads at first load from a host other than the site's own.

    ``hosts.allowed`` is for links the visitor may follow; a script, stylesheet, image, frame or media element on an
    allowed host is a load whose bytes the gate cannot weigh, so it fails like any other foreign load.
    """
    own = tuple(config["hosts"]["own"])
    found = []
    image_only = _image_only_svgs(site, own)
    for path in sorted(site.rglob("*")):
        suffix = path.suffix.lower()
        if not path.is_file() or suffix not in (".html", ".css", ".svg", ".js", ".mjs"):
            continue
        if path.relative_to(site).as_posix() in image_only:  # image mode: an SVG used only as an image loads nothing
            continue
        text = _read(path)
        if suffix in (".js", ".mjs"):  # a literal handed straight to fetch/import/Worker/.src is a request
            urls = _js_loads(text)
        elif suffix == ".html":
            parser = _Refs()
            parser.feed(text)
            urls = parser.loads + [u for group in parser.groups for u in group] + parser.candidates
            urls += [u for css in parser.inline_css for u in _css_refs(css)]
            urls += [u for js in parser.inline_js for u in _js_loads(js)]
        elif suffix == ".svg":
            svg = _SvgRefs()
            svg.feed(text)
            urls = svg.loads + [u for css in svg.css for u in _css_refs(css)]
            urls += [u for js in svg.js for u in _js_loads(js)]
        else:
            urls = _css_refs(text)
        base_host = _host_of(parser.base) if suffix == ".html" and parser.base else ""
        for url in urls:
            host = _host_of(url)
            relative = not re.match(r"^(?:[a-z][a-z0-9+.-]*:|//)", url.strip(), re.I) and url.strip() and not url.strip().startswith("#")
            if relative and base_host:  # a relative load under a foreign <base> is fetched from that host
                host = base_host
            if host and not _is_own(host, own) and host_allowed(host, config):  # other hosts are reported as references
                found.append((path.relative_to(site).as_posix(), host))
    return found


def load_config(path: Path) -> dict:
    config = json.loads(path.read_text(encoding="utf-8"))
    if config.get("schema") != SCHEMA:
        raise ValueError(f"{path}: schema must be {SCHEMA}")
    for kind in config["kinds"]:
        if not kind.get("reason") or not isinstance(kind.get("max_bytes"), int) or not kind.get("match"):
            raise ValueError(f"{path}: kind {kind.get('name')!r} needs match, an integer max_bytes and a reason")
        if "rendered_max_bytes" in kind and (type(kind["rendered_max_bytes"]) is not int or kind["rendered_max_bytes"] <= 0
                                             or not kind.get("rendered_reason")):
            raise ValueError(f"{path}: kind {kind.get('name')!r}: rendered_max_bytes needs an integer and a rendered_reason")
        also = kind.get("also_loads", [])
        if not isinstance(also, list) or not all(isinstance(item, str) and item for item in also):
            raise ValueError(f"{path}: kind {kind.get('name')!r}: also_loads must be a list of site paths")
    iterations = kind_of("iterations.html", config["kinds"])
    if iterations["max_bytes"] > ITERATIONS_FIRST_LOAD_MAX_BYTES:
        raise ValueError(
            f"{path}: iterations.html budget must not exceed the 150 KiB product limit "
            f"({ITERATIONS_FIRST_LOAD_MAX_BYTES} bytes)"
        )
    for host, reason in config["hosts"]["allowed"].items():
        if not reason:
            raise ValueError(f"{path}: allowed host {host} needs a reason")
    return config


def measure(site: Path, config: dict) -> list[dict]:
    pages = sorted(p.relative_to(site).as_posix() for p in site.rglob("*.html"))
    rows = []
    for page in pages:
        kind = kind_of(page, config["kinds"])
        own = tuple(config["hosts"]["own"])
        files = first_load(site, page, own)
        # A page that mounts another document on load (the front page frames Watch) names it in its kind's
        # ``also_loads``, because a script-built iframe is not visible to the HTML scan.
        for mounted in kind.get("also_loads", []):
            if (site / mounted).is_file():
                files.update(first_load(site, mounted, own))
        rows.append({"page": page, "kind": kind["name"], "bytes": sum(files.values()), "files": len(files),
                     "budget": kind["max_bytes"]})
    return sorted(rows, key=lambda row: -row["bytes"])


def check(site: Path, config: dict) -> tuple[list[dict], list[str]]:
    rows = measure(site, config)
    failures = [f"{row['page']}: first load {row['bytes']} bytes exceeds the {row['kind']} budget of {row['budget']}"
                for row in rows if row["bytes"] > row["budget"]]
    if not rows:
        failures.append(f"{site}: no HTML pages to measure")
    failures += [f"{name}: loads from host {host} at first load; hosts.allowed covers links, not loads, so only the "
                 f"site's own hosts may be loaded" for name, host in dict.fromkeys(loading_references(site, config))]
    failures += [f"{name}:{number}: reference to host {host}, which is not the site's own and not allowed in the budget config"
                 for name, number, host in external_references(site, config)]
    return rows, failures


def table(rows: list[dict]) -> str:
    lines = [f"{'bytes':>10}  {'budget':>10}  {'files':>5}  {'kind':<9} page"]
    lines += [f"{r['bytes']:>10}  {r['budget']:>10}  {r['files']:>5}  {r['kind']:<9} {r['page']}" for r in rows]
    return "\n".join(lines)


def suggested(rows: list[dict]) -> dict[str, int]:
    heaviest: dict[str, int] = {}
    for row in rows:
        heaviest[row["kind"]] = max(heaviest.get(row["kind"], 0), row["bytes"])
    return {kind: -(-int(weight * (1 + HEADROOM)) // 1024) * 1024 for kind, weight in heaviest.items()}


def config_path(layout=None) -> Path:
    from tools.paths import LAYOUT, REPO_ROOT
    layout = layout or LAYOUT
    return REPO_ROOT / layout.relative("config").rstrip("/") / CONFIG_NAME


def main(argv: list[str] | None = None) -> int:
    from tools.paths import SITE_DIR
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--site-dir", type=Path, default=Path(SITE_DIR), help="the built site (default: SITE_DIR)")
    parser.add_argument("--config", type=Path, default=None, help="budget file (default: config/site-budget.json)")
    parser.add_argument("--measure", action="store_true", help="also print the budget each kind would get with 25%% headroom")
    args = parser.parse_args(argv)
    if not args.site_dir.is_dir():
        print(f"no built site at {args.site_dir}; run python3 -m tools.publishing.build_studio_site first")
        return 1
    config = load_config(args.config or config_path())
    rows, failures = check(args.site_dir, config)
    print(table(rows))
    if args.measure:
        print("\nbudget with 25% headroom (rounded up to 1 KiB):")
        for kind, budget in sorted(suggested(rows).items()):
            print(f"  {kind}: {budget}")
    for failure in failures:
        print(failure)
    if failures:
        print(f"{len(failures)} site budget finding(s)")
        return 1
    print("site budget ok")
    return 0


if __name__ == "__main__":
    sys.exit(main())
