"""Check that a season ``sheet.html`` survives being moved: every local link and media source must resolve.

Reports each relative ``href``, ``src`` and ``poster`` whose target is missing on disk, and each absolute path
(``/x``), ``file:`` URL or drive-letter path, which would break once the sheet is moved. Web links (``http:``,
``https:``, ``//host``), ``mailto:``, ``data:``, ``tel:``, ``javascript:`` and in-page ``#anchors`` are left alone.

Exit 0 clean, 1 findings, 2 unusable input. Standard library only.

``--json`` prints one JSON object on stdout instead of the text report (schema ``simvltanea.sheet-links/1``:
``checked_sheets``, ``pass`` and ``sheets`` sorted by input path, each with ``sheet``, ``findings`` and
``error``); the exit codes are unchanged.
"""
from __future__ import annotations

import argparse
import json
import posixpath
import re
import sys
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import quote, unquote, urlsplit

ATTRIBUTES = ('href', 'src', 'poster')
_EXTERNAL = ('http:', 'https:', 'mailto:', 'data:', 'tel:', 'javascript:', 'blob:', 'about:')
# Browsers resolve a reference against the base URL by URL rules (a base without a trailing slash names a file,
# not a folder); resolve the same way on a stand-in address deep enough that ``../`` never reaches its root.
_ROOT_FOLDER = '/' + '_/' * 40
_ROOT_FOLDER = _ROOT_FOLDER.rstrip('/')
_DRIVE = re.compile(r'^[A-Za-z]:[\\/]')
SCHEMA = 'simvltanea.sheet-links/1'


class _Collector(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.found: list[tuple[int, str, str]] = []
        self.base: tuple[int, str] | None = None

    def handle_starttag(self, tag, attrs):
        if tag == 'base':
            href = dict(attrs).get('href')
            if self.base is None and href is not None:
                self.base = (self.getpos()[0], href.strip())
            return
        for name, value in attrs:
            if name in ATTRIBUTES and value is not None and value.strip():
                self.found.append((self.getpos()[0], name, value.strip()))

    handle_startendtag = handle_starttag


def parse(html: str) -> tuple[list[tuple[int, str, str]], tuple[int, str] | None]:
    """The ``(line, attribute, value)`` of every href, src and poster, and the first ``<base href>`` as
    ``(line, value)`` (``None`` without one). A browser resolves relative references against that base."""
    collector = _Collector()
    collector.feed(html)
    collector.close()
    return collector.found, collector.base


def references(html: str) -> list[tuple[int, str, str]]:
    """The ``(line, attribute, value)`` of every href, src and poster in the page."""
    return parse(html)[0]


def _normal(value: str) -> str:
    """``value`` as a browser reads it before resolving: a backslash is a path separator and a
    percent-encoded dot (``%2e``) is a dot, so ``%2e%2e`` is a ``..`` segment."""
    return re.sub(r'%2e', '.', value.replace('\\', '/'), flags=re.IGNORECASE)


def _resolve(base_path: str, reference: str) -> str:
    """RFC 3986 resolution of the relative path ``reference`` against the absolute ``base_path``.

    Empty segments are kept until ``.`` and ``..`` are applied (``a//../b`` is ``a/b``), as a browser does;
    ``urllib.parse.urljoin`` drops them first."""
    if not reference:
        return base_path
    segments = (base_path[:base_path.rfind('/') + 1] + reference).split('/')
    out: list[str] = []
    for index, segment in enumerate(segments):
        last = index == len(segments) - 1
        if segment in ('.', '..'):
            if segment == '..' and len(out) > 1:
                out.pop()
            if last:
                out.append('')
        else:
            out.append(segment)
    return '/'.join(out)


def classify(value: str) -> str:
    """``'skip'`` for a web link or in-page anchor, ``'absolute'`` for a path that breaks when moved,
    otherwise ``'relative'``."""
    lowered = value.lower()
    if value.startswith('#') or lowered.startswith(_EXTERNAL) or value.startswith('//'):
        return 'skip'
    if lowered.startswith('file:') or value.startswith(('/', '\\')) or _DRIVE.match(value):
        return 'absolute'
    return 'relative'


def check_sheet(sheet: Path) -> list[str]:
    """The findings for one sheet, each ``path:line: message``. Raises ``OSError`` or ``UnicodeDecodeError``
    when the sheet cannot be read."""
    html = sheet.read_text(encoding='utf-8')
    findings = []
    found, base = parse(html)
    root_path = _ROOT_FOLDER + '/' + quote(sheet.name)
    base_path = root_path
    if base is not None:
        line, value = base
        kind = classify(value)
        if kind == 'absolute' or (kind == 'skip' and not value.startswith('#')):
            findings.append(f'{sheet}:{line}: <base href="{value}"> is not a relative path; '
                            'relative links cannot be checked against it')
            found = [item for item in found if classify(item[2]) != 'relative']
        else:
            base_path = _resolve(root_path, urlsplit(_normal(value)).path)
    for line, attribute, value in found:
        kind = classify(value)
        if kind == 'skip':
            continue
        if kind == 'absolute':
            findings.append(f'{sheet}:{line}: {attribute}="{value}" is an absolute path; use a relative one')
            continue
        # A browser reads a backslash in a web or file URL as a path separator.
        resolved = _resolve(base_path, urlsplit(_normal(value)).path)
        if resolved == root_path:
            continue
        target = sheet.parent / unquote(posixpath.relpath(resolved, _ROOT_FOLDER))
        # A trailing slash asks for a folder, so a plain file of that name does not satisfy it.
        if not (target.is_dir() if resolved.endswith('/') else target.exists()):
            findings.append(f'{sheet}:{line}: {attribute}="{value}" does not exist')
    return findings


def json_report(reports: list[dict], unusable: bool) -> str:
    """The ``--json`` document: one deterministic object, sheets sorted by input path."""
    ordered = sorted(reports, key=lambda report: report['sheet'])
    passed = not unusable and all(not report['findings'] for report in ordered)
    return json.dumps(dict(schema=SCHEMA, checked_sheets=len(ordered), **{'pass': passed}, sheets=ordered),
                      sort_keys=True, separators=(',', ':'))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('--json', action='store_true', help='print one JSON object instead of the text report')
    parser.add_argument('sheets', nargs='+', type=Path, help='one or more sheet.html files')
    args = parser.parse_args(argv)
    reports, findings, unusable = [], [], False
    for sheet in args.sheets:
        try:
            if not sheet.is_file():
                raise OSError('not a file')
            sheet_findings = check_sheet(sheet)
        except (OSError, UnicodeDecodeError) as error:
            print(f'{sheet}: unusable: {error}', file=sys.stderr)
            reports.append(dict(sheet=str(sheet), findings=[], error=str(error)))
            unusable = True
            continue
        reports.append(dict(sheet=str(sheet), findings=sheet_findings, error=None))
        findings.extend(sheet_findings)
    if args.json:
        print(json_report(reports, unusable))
    if unusable:
        return 2
    if args.json:
        return 1 if findings else 0
    for finding in findings:
        print(finding)
    if findings:
        return 1
    print(f'{len(args.sheets)} sheet(s): every local link and source resolves')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
