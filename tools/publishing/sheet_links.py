"""Check that a season ``sheet.html`` survives being moved: every local link and media source must resolve.

Reports each relative ``href``, ``src`` and ``poster`` whose target is missing on disk, and each absolute path
(``/x``), ``file:`` URL or drive-letter path, which would break once the sheet is moved. Web links (``http:``,
``https:``, ``//host``), ``mailto:``, ``data:``, ``tel:``, ``javascript:`` and in-page ``#anchors`` are left alone.

Exit 0 clean, 1 findings, 2 unusable input. Standard library only.
"""
from __future__ import annotations

import argparse
import re
import sys
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote, urlsplit

ATTRIBUTES = ('href', 'src', 'poster')
_EXTERNAL = ('http:', 'https:', 'mailto:', 'data:', 'tel:', 'javascript:', 'blob:', 'about:')
_DRIVE = re.compile(r'^[A-Za-z]:[\\/]')


class _Collector(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.found: list[tuple[int, str, str]] = []

    def handle_starttag(self, tag, attrs):
        for name, value in attrs:
            if name in ATTRIBUTES and value is not None and value.strip():
                self.found.append((self.getpos()[0], name, value.strip()))

    handle_startendtag = handle_starttag


def references(html: str) -> list[tuple[int, str, str]]:
    """The ``(line, attribute, value)`` of every href, src and poster in the page."""
    collector = _Collector()
    collector.feed(html)
    collector.close()
    return collector.found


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
    for line, attribute, value in references(html):
        kind = classify(value)
        if kind == 'skip':
            continue
        if kind == 'absolute':
            findings.append(f'{sheet}:{line}: {attribute}="{value}" is an absolute path; use a relative one')
            continue
        target = unquote(urlsplit(value).path)
        if not target:
            continue
        if not (sheet.parent / target).exists():
            findings.append(f'{sheet}:{line}: {attribute}="{value}" does not exist')
    return findings


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('sheets', nargs='+', type=Path, help='one or more sheet.html files')
    args = parser.parse_args(argv)
    findings, unusable = [], False
    for sheet in args.sheets:
        try:
            if not sheet.is_file():
                raise OSError('not a file')
            findings.extend(check_sheet(sheet))
        except (OSError, UnicodeDecodeError) as error:
            print(f'{sheet}: unusable: {error}', file=sys.stderr)
            unusable = True
    if unusable:
        return 2
    for finding in findings:
        print(finding)
    if findings:
        return 1
    print(f'{len(args.sheets)} sheet(s): every local link and source resolves')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
