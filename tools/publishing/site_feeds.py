#!/usr/bin/env python3
"""Write ``feed.xml`` (Atom 1.0) and ``sitemap.xml`` into a staged Pages site.

``write_launch_files`` calls ``write_feed_files(site, root)`` once every page is staged. Nothing here keeps a
list of its own:

* every entry of the versions catalog (``ENGINEERED_ITERATIONS``, the data the Iterations page is built
  from) becomes one feed entry, ``version``-kind, linking to its replay or to the Iterations page;
* every ``## YYYY-MM-DD — Title`` section of ``docs/PROCESS.md`` (the curated process timeline) becomes one
  ``process``-kind entry linking to the Process page. When that file is absent the feed simply has no
  process entries; the generator needs no other change when it arrives.
* every staged ``.html`` page that is not marked ``noindex`` is listed in the sitemap.

The feed carries only text already on the site (the catalog descriptions and the process prose, with link
markup reduced to its words). Entries are newest first, with a stable id derived from the slug, so a rebuild
of the same commit gives the same bytes. Standard library only.
"""
from __future__ import annotations

from html import escape
from html.parser import HTMLParser
from pathlib import Path, PurePosixPath
import re
from xml.etree import ElementTree

from simvltanea.browser import ENGINEERED_ITERATIONS, PUBLIC_SITE_URL

FEED_FILE = 'feed.xml'
SITEMAP_FILE = 'sitemap.xml'
FEED_TITLE = 'SIMVLTANEA: versions and process'
FEED_AUTHOR = 'SIMVLTANEA'  # the project, not a person: Atom 1.0 requires an author (RFC 4287 section 4.1.1)
FEED_SUBTITLE = 'New versions of SIMVLTANEA and new entries in the account of how it was made.'
TAG_AUTHORITY = 'loop-compositor-studio.pages.dev'
ATOM_NS = 'http://www.w3.org/2005/Atom'
SITEMAP_NS = 'http://www.sitemaps.org/schemas/sitemap/0.9'
PROCESS_FILE = 'process.html'
ITERATIONS_FILE = 'iterations.html'
# Pages that are never listed: the not-found page, and anything that says it is not to be indexed.
UNLISTED = ('404.html',)
PROCESS_HEADING = re.compile(r'^## (\d{4}-\d{2}-\d{2}) [—–-] (.+?)\s*$')
MARKDOWN_LINK = re.compile(r'\[([^\]]+)\]\([^)]*\)')


class SiteFeedError(ValueError):
    """The feed or sitemap cannot be written faithfully."""


def _absolute(path: str) -> str:
    return path if '://' in path else PUBLIC_SITE_URL + path


def version_entries() -> list[dict]:
    """One feed entry per version in the catalog."""
    entries = []
    for item in ENGINEERED_ITERATIONS:
        link = (f'versions/{item["slug"]}/' if item.get('url') else
                f'{ITERATIONS_FILE}#v-{item["slug"]}')
        entries.append(dict(
            id=f'tag:{TAG_AUTHORITY},{item["date"]}:version/{item["slug"]}', kind='version', slug=item['slug'],
            title=item['title'], updated=item.get('committed_at') or item['date'] + 'T00:00:00Z',
            summary=item['description'], link=_absolute(link)))
    return entries


def process_entries(process_md: Path) -> list[dict]:
    """One feed entry per dated section of the process timeline (none when the file does not exist)."""
    process_md = Path(process_md)
    if not process_md.is_file():
        return []
    entries: list[dict] = []
    current: dict | None = None
    for line in process_md.read_text(encoding='utf-8').splitlines():
        heading = PROCESS_HEADING.match(line)
        if heading:
            stamp, title = heading.groups()
            current = dict(date=stamp, title=MARKDOWN_LINK.sub(r'\1', title).replace('`', ''), body=[])
            entries.append(current)
        elif line.startswith('#'):
            current = None
        elif current is not None and line.strip():
            current['body'].append(line.strip())
    result = []
    seen: set[str] = set()
    for entry in entries:
        summary = MARKDOWN_LINK.sub(r'\1', ' '.join(entry['body'])).replace('`', '')
        slug = re.sub(r'[^a-z0-9]+', '-', f'{entry["date"]} {entry["title"]}'.lower()).strip('-')
        if not summary or slug in seen:
            raise SiteFeedError(f'process entry {entry["title"]!r} has no text or repeats another entry')
        seen.add(slug)
        result.append(dict(id=f'tag:{TAG_AUTHORITY},{entry["date"]}:process/{slug}', kind='process', slug=slug,
                           title=entry['title'], updated=entry['date'] + 'T00:00:00Z', summary=summary,
                           link=PUBLIC_SITE_URL + PROCESS_FILE))
    return result


def feed_entries(process_md: Path) -> list[dict]:
    """Every version and process entry, newest first (ties broken by id, so the order is fixed)."""
    entries = version_entries() + process_entries(process_md)
    ids = [entry['id'] for entry in entries]
    if len(set(ids)) != len(ids):
        raise SiteFeedError('two feed entries share an id')
    return sorted(entries, key=lambda entry: (entry['updated'], entry['id']), reverse=True)


def atom_feed(entries: list[dict]) -> bytes:
    if not entries:
        raise SiteFeedError('the feed would have no entries')
    lines = ['<?xml version="1.0" encoding="utf-8"?>', f'<feed xmlns="{ATOM_NS}">',
             f'<id>tag:{TAG_AUTHORITY},2026:feed</id>', f'<title>{escape(FEED_TITLE)}</title>',
             f'<subtitle>{escape(FEED_SUBTITLE)}</subtitle>', f'<author><name>{escape(FEED_AUTHOR)}</name></author>',
             f'<updated>{entries[0]["updated"]}</updated>',
             f'<link rel="self" type="application/atom+xml" href="{PUBLIC_SITE_URL + FEED_FILE}"/>',
             f'<link rel="alternate" type="text/html" href="{PUBLIC_SITE_URL}"/>']
    for entry in entries:
        lines += ['<entry>', f'<id>{escape(entry["id"])}</id>', f'<title>{escape(entry["title"])}</title>',
                  f'<updated>{entry["updated"]}</updated>',
                  f'<link rel="alternate" type="text/html" href="{escape(entry["link"], quote=True)}"/>',
                  f'<category term="{entry["kind"]}"/>', f'<summary>{escape(entry["summary"])}</summary>', '</entry>']
    lines += ['</feed>', '']
    return '\n'.join(lines).encode('utf-8')


class _Robots(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.noindex = False

    def handle_starttag(self, tag, attrs):
        values = dict(attrs)
        if tag == 'meta' and (values.get('name') or '').lower() == 'robots' and \
                'noindex' in (values.get('content') or '').lower():
            self.noindex = True


def _indexable(path: Path) -> bool:
    parser = _Robots()
    parser.feed(path.read_text(encoding='utf-8'))
    parser.close()
    return not parser.noindex


def page_url(name: str) -> str:
    """The public URL of the staged page ``name`` (``index.html`` is its folder; the root's is the site root)."""
    posix = PurePosixPath(name)
    if posix.name == 'index.html':
        return PUBLIC_SITE_URL + ('' if str(posix.parent) == '.' else posix.parent.as_posix() + '/')
    return PUBLIC_SITE_URL + name


def page_urls(site: Path) -> list[str]:
    """The public URL of every staged page, in a fixed order (``index.html`` is the site root)."""
    site = Path(site)
    urls = []
    for path in sorted(site.rglob('*.html')):
        name = path.relative_to(site).as_posix()
        if name in UNLISTED or not path.is_file() or not _indexable(path):
            continue
        urls.append(page_url(name))
    return urls


def sitemap_xml(urls: list[str]) -> bytes:
    if not urls:
        raise SiteFeedError('the sitemap would list no pages')
    body = ''.join(f'<url><loc>{escape(url)}</loc></url>\n' for url in urls)
    return (f'<?xml version="1.0" encoding="utf-8"?>\n<urlset xmlns="{SITEMAP_NS}">\n{body}</urlset>\n').encode()


def sitemap_paths(sitemap: bytes) -> list[str]:
    """The site-relative file each ``<loc>`` of a sitemap names (``''`` for the root, which is ``index.html``)."""
    root = ElementTree.fromstring(sitemap)
    paths = []
    for loc in root.iter(f'{{{SITEMAP_NS}}}loc'):
        url = (loc.text or '').strip()
        if not url.startswith(PUBLIC_SITE_URL):
            raise SiteFeedError(f'sitemap url is outside the site: {url}')
        paths.append(url[len(PUBLIC_SITE_URL):])
    return paths


def sitemap_file_for(path: str) -> str:
    """The staged file that answers a sitemap path (a folder or the root is its ``index.html``)."""
    return path + 'index.html' if path == '' or path.endswith('/') else path


def feed_ids(feed: bytes) -> list[str]:
    return [entry.findtext(f'{{{ATOM_NS}}}id') or ''
            for entry in ElementTree.fromstring(feed).iter(f'{{{ATOM_NS}}}entry')]


def robots_lines() -> str:
    return f'Sitemap: {PUBLIC_SITE_URL + SITEMAP_FILE}\n'


def write_feed_files(site: Path, process_md: Path) -> None:
    """Write ``feed.xml`` and ``sitemap.xml`` into the staged ``site``, refusing to replace either."""
    site = Path(site)
    for name in (FEED_FILE, SITEMAP_FILE):
        if (site / name).exists() or (site / name).is_symlink():
            raise SiteFeedError(f'site already holds {name}')
    (site / FEED_FILE).write_bytes(atom_feed(feed_entries(process_md)))
    (site / SITEMAP_FILE).write_bytes(sitemap_xml(page_urls(site)))


__all__ = ['FEED_FILE', 'SITEMAP_FILE', 'SiteFeedError', 'atom_feed', 'feed_entries', 'feed_ids', 'page_url', 'page_urls',
           'process_entries', 'robots_lines', 'sitemap_file_for', 'sitemap_paths', 'sitemap_xml',
           'version_entries', 'write_feed_files']
