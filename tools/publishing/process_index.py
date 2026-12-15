"""Write one index page over a folder of dated process entries.

Season and pool folders collect dated entries side by side: a subfolder named
``YYYY-MM-DD-slug`` holding a ``sheet.html`` page, and a loose note named
``YYYY-MM-DD-slug.md``. This command scans one folder, reads each entry's date
from its name, takes the page title from ``<title>`` (falling back to ``<h1>``)
or the note title from its first ``#`` heading, and writes a single
``index.html`` in the same folder — newest first, one relative link per entry,
no external assets.

Entries without a readable title, or without a leading ``YYYY-MM-DD`` date, are
skipped and named on stderr and in an HTML comment in the page.

    python3 -m tools.publishing.process_index /path/to/pool
    python3 -m tools.publishing.process_index /path/to/pool --out /path/to/index.html
    python3 -m tools.publishing.process_index /path/to/pool --check

This is a folder index, not the curated chronology: ``process_timeline.py``
owns the public process record and is not duplicated here.
"""
from __future__ import annotations

import argparse
from datetime import date
from html import escape, unescape
import os
import re
import sys
from pathlib import Path
from urllib.parse import quote

DATE_PREFIX = re.compile(r'^(?P<date>\d{4}-\d{2}-\d{2})(?:-|$)')
TITLE_TAG = re.compile(r'<title[^>]*>(?P<title>.*?)</title>', re.IGNORECASE | re.DOTALL)
HEADING = re.compile(r'<h1[^>]*>(?P<title>.*?)</h1>', re.IGNORECASE | re.DOTALL)
TAG = re.compile(r'<[^>]+>')
NOTE_HEADING = re.compile(r'^#\s+(?P<title>.+?)\s*$')
FENCE = re.compile(r'^ {0,3}(?P<fence>`{3,}|~{3,})(?P<rest>.*)$')


def entry_date(name: str) -> date | None:
    """The leading ``YYYY-MM-DD`` of an entry name, or None."""
    match = DATE_PREFIX.match(name)
    if not match:
        return None
    try:
        return date.fromisoformat(match.group('date'))
    except ValueError:
        return None


def _clean(fragment: str) -> str:
    """Strip tags and collapse whitespace from an HTML title fragment."""
    return ' '.join(unescape(TAG.sub(' ', fragment)).split())


def page_title(text: str) -> str | None:
    """A sheet.html title: ``<title>`` first, then ``<h1>``; None when neither reads."""
    for pattern in (TITLE_TAG, HEADING):
        match = pattern.search(text)
        if match:
            title = _clean(match.group('title'))
            if title:
                return title
    return None


def note_title(text: str) -> str | None:
    """A note's title: its first ``#`` heading; None when it has none."""
    fence = None
    for line in text.splitlines():
        marker = FENCE.match(line)
        if marker:
            token = marker.group('fence')
            if fence is None:
                fence = token
            elif token[0] == fence[0] and len(token) >= len(fence) and not marker.group('rest').strip():
                fence = None
            continue
        if fence is not None:
            continue
        match = NOTE_HEADING.match(line)
        if match:
            title = ' '.join(match.group('title').split())
            return title or None
    return None


def _read(path: Path) -> str:
    return path.read_text(encoding='utf-8', errors='replace')


def scan(folder: Path) -> tuple[list[dict], list[str]]:
    """The dated entries directly inside ``folder`` and the names skipped.

    Each entry is ``{date, title, href, kind}`` where ``href`` is relative to
    ``folder``. Subfolders count when they hold a ``sheet.html``; loose ``.md``
    files count as notes. Anything skipped is named with its reason.
    """
    entries: list[dict] = []
    skipped: list[str] = []
    for child in sorted(folder.iterdir()):
        if child.is_dir():
            sheet = child / 'sheet.html'
            if not sheet.is_file():
                continue
            stamp = entry_date(child.name)
            title = page_title(_read(sheet)) if stamp else None
            href = f'{child.name}/sheet.html'
            kind = 'page'
        elif child.is_file() and child.suffix == '.md':
            stamp = entry_date(child.stem)
            title = note_title(_read(child)) if stamp else None
            href = child.name
            kind = 'note'
        else:
            continue
        if stamp is None:
            skipped.append(f'{child.name} (no leading YYYY-MM-DD date)')
        elif title is None:
            skipped.append(f'{child.name} (no title)')
        else:
            entries.append({'date': stamp, 'title': title, 'href': href, 'kind': kind,
                            'name': child.name})
    entries.sort(key=lambda e: e['name'])
    entries.sort(key=lambda e: e['date'], reverse=True)
    return entries, skipped


def render(entries: list[dict], skipped: list[str], folder_name: str) -> str:
    """The index.html document: newest first, relative links, no external assets."""
    lines = [
        '<!doctype html>',
        '<html lang="en">',
        '<head>',
        '<meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width, initial-scale=1">',
        f'<title>Process index — {escape(folder_name)}</title>',
        '<style>',
        'body{font-family:system-ui,sans-serif;max-width:52rem;margin:2rem auto;padding:0 1rem;line-height:1.5}',
        'h1{font-size:1.4rem}ul{list-style:none;padding:0}',
        'li{padding:.4rem 0;border-bottom:1px solid #ddd}',
        'time{color:#666;font-variant-numeric:tabular-nums;margin-right:.6rem}',
        '.kind{color:#888;font-size:.85rem;margin-left:.5rem}',
        '</style>',
        '</head>',
        '<body>',
        f'<h1>Process index — {escape(folder_name)}</h1>',
        '<p>Newest first. Dated entries: process pages and notes kept beside this index.</p>',
        '<ul>',
    ]
    for entry in entries:
        lines.append(
            f'<li><time datetime="{entry["date"].isoformat()}">{entry["date"].isoformat()}</time>'
            f'<a href="{escape(quote(entry["href"], safe="/."), quote=True)}">{escape(entry["title"])}</a>'
            f'<span class="kind">{entry["kind"]}</span></li>')
    lines.append('</ul>')
    for name in skipped:
        lines.append(f'<!-- skipped: {escape(name)} -->')
    lines += ['</body>', '</html>', '']
    return '\n'.join(lines)


def render_index(folder: Path, out: Path | None = None) -> tuple[str, list[dict], list[str]]:
    """Scan ``folder`` and return the index document it would write."""
    entries, skipped = scan(folder)
    target = out if out is not None else folder / 'index.html'
    if target.parent != folder:
        # Keep links relative to wherever the page is written, in URL form.
        prefix = os.path.relpath(folder, target.parent).replace(os.sep, '/')
        for entry in entries:
            entry['href'] = f'{prefix}/{entry["href"]}' if prefix != '.' else entry['href']
    return render(entries, skipped, folder.name), entries, skipped


def build(folder: Path, out: Path | None = None) -> tuple[list[dict], list[str]]:
    """Scan ``folder`` and write its index; returns ``(entries, skipped)``."""
    page, entries, skipped = render_index(folder, out)
    target = out if out is not None else folder / 'index.html'
    target.write_text(page, encoding='utf-8')
    return entries, skipped


def check(folder: Path, out: Path | None = None) -> tuple[int, list[dict], list[str]]:
    """Render without writing; 0 when the target matches, 1 when missing or stale."""
    page, entries, skipped = render_index(folder, out)
    target = out if out is not None else folder / 'index.html'
    try:
        current = target.read_bytes()
    except FileNotFoundError:
        current = None
    except OSError as error:
        print(f'process_index: --check: cannot read {target}: {error}', file=sys.stderr)
        return 1, entries, skipped
    if current is None:
        print(f'process_index: --check: missing {target}', file=sys.stderr)
        return 1, entries, skipped
    if current != page.encode('utf-8'):
        print(f'process_index: --check: stale {target}', file=sys.stderr)
        return 1, entries, skipped
    return 0, entries, skipped


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog='python3 -m tools.publishing.process_index',
        description='Write one index.html over a folder of dated process entries.')
    parser.add_argument('folder', type=Path, help='folder holding dated entry folders and notes')
    parser.add_argument('--out', type=Path, default=None,
                        help='where to write index.html (default: <folder>/index.html)')
    parser.add_argument('--check', action='store_true',
                        help='verify the index is up to date without writing anything')
    args = parser.parse_args(argv)
    if not args.folder.is_dir():
        print(f'process_index: not a folder: {args.folder}', file=sys.stderr)
        return 2
    try:
        if args.check:
            code, entries, skipped = check(args.folder, args.out)
        else:
            entries, skipped = build(args.folder, args.out)
            code = 0
    except OSError as error:
        print(f'process_index: {error}', file=sys.stderr)
        return 2 if args.check else 1
    target = args.out if args.out is not None else args.folder / 'index.html'
    for name in skipped:
        print(f'process_index: skipped {name}', file=sys.stderr)
    if args.check:
        print(f'process_index: --check {"up to date" if code == 0 else "stale"} -> {target}')
    else:
        print(f'process_index: {len(entries)} entries, {len(skipped)} skipped -> {target}')
    return code


if __name__ == '__main__':
    sys.exit(main())
