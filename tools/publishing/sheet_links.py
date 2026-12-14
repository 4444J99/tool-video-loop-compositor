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
        self.base: tuple[int, str] | None = None

    def handle_starttag(self, tag, attrs):
        if tag == 'base':
            href = dict(attrs).get('href')
            if self.base is None and href is not None and href.strip():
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
    folder = sheet.parent
    if base is not None:
        line, value = base
        kind = classify(value)
        if kind != 'relative':
            findings.append(f'{sheet}:{line}: <base href="{value}"> is not a relative path; '
                            'relative links cannot be checked against it')
            found = [item for item in found if classify(item[2]) != 'relative']
        else:
            folder = folder / unquote(urlsplit(value).path)
    for line, attribute, value in found:
        kind = classify(value)
        if kind == 'skip':
            continue
        if kind == 'absolute':
            findings.append(f'{sheet}:{line}: {attribute}="{value}" is an absolute path; use a relative one')
            continue
        target = unquote(urlsplit(value).path)
        if not target:
            continue
        if not (folder / target).exists():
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
