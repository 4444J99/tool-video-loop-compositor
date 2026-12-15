"""Check that a season's ``plan.md``, ``sheet.html`` and ``posts/<id>/caption.txt`` agree.

Run it before a season goes to independent review or Muse packaging:

    python3 -m tools.publishing.check_season_plan SEASON [SEASON ...]

``plan.md`` holds a pipe table. The header row names the columns (case does not matter):

    | Post | Date | Slug | Video | Cover | Caption |

``post``/``seq``/``#`` is the sequence number; ``date``/``proposed date`` an ISO ``YYYY-MM-DD`` date;
``slug``/``id`` the post id; ``video``/``file`` and ``cover``/``poster`` relative paths; ``caption`` the
verbatim caption. Only the sequence number is required. When the slug column is missing the post id is
the video file's stem (``post-01.mp4`` -> ``post-01``). A column that is absent is not compared.

``sheet.html`` holds one ``<figure id="slug">`` card per post: a ``<video src poster>`` (or an ``<img src>``),
a ``<time datetime="YYYY-MM-DD">`` and a ``<figcaption>`` whose text, apart from the ``<time>``, is the
caption (HTML entities unescaped, ``<br>`` read as a line break).
Media paths lose any ``?query``/``#fragment`` and are URL-decoded (``%20`` -> space) before they are looked up on disk, but compared as written.

For each season the check reports, one plain line per mismatch:

* the plan and the sheet list a different number of posts, or the same posts in a different order;
* a post whose slug, date, video path, cover path or caption differs between plan and sheet;
* a missing ``posts/<slug>/caption.txt``, or one that differs character for character from the sheet's caption
  (one trailing newline in the file is allowed);
* a video or cover path that does not exist inside the season directory.

Exit 0 when every season is clean, 1 when any mismatch is found, 2 when an input is missing or unreadable.
Standard library only.
"""
from __future__ import annotations

import argparse
import html
import re
import sys
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote, urlsplit

SEQ_HEADERS = ('post', 'seq', '#', 'no', 'number')
DATE_HEADERS = ('date', 'proposed date')
SLUG_HEADERS = ('slug', 'id')
VIDEO_HEADERS = ('video', 'file')
COVER_HEADERS = ('cover', 'poster')
CAPTION_HEADERS = ('caption',)
ISO_DATE = re.compile(r'\d{4}-\d{2}-\d{2}')


class SeasonInputError(Exception):
    """A season input is missing or unreadable (exit 2)."""


def read_text(path: Path) -> str:
    try:
        return path.read_text(encoding='utf-8')
    except (OSError, UnicodeDecodeError) as error:
        raise SeasonInputError(f'{path}: cannot read: {error}') from error


def _cells(line: str) -> list[str]:
    body = line.strip()
    if body.startswith('|'):
        body = body[1:]
    if body.endswith('|') and not body.endswith('\\|'):
        body = body[:-1]
    parts = re.split(r'(?<!\\)\|', body)
    return [part.replace('\\|', '|').strip() for part in parts]


def _unquote(value: str) -> str:
    value = value.strip()
    if len(value) >= 2 and value[0] == value[-1] == '`':
        return value[1:-1].strip()
    return value


def _column(headers: list[str], names: tuple[str, ...]) -> int | None:
    for index, header in enumerate(headers):
        if header.lower() in names:
            return index
    return None


def read_plan(path: Path) -> list[dict]:
    """The posts of ``plan.md`` in table order; SeasonInputError when there is no usable table."""
    lines = read_text(path).splitlines()
    for number, line in enumerate(lines):
        if '|' not in line:
            continue
        headers = _cells(line)
        seq_col = _column(headers, SEQ_HEADERS)
        if seq_col is None:
            continue
        columns = {
            'date': _column(headers, DATE_HEADERS),
            'slug': _column(headers, SLUG_HEADERS),
            'video': _column(headers, VIDEO_HEADERS),
            'cover': _column(headers, COVER_HEADERS),
            'caption': _column(headers, CAPTION_HEADERS),
        }
        posts = []
        for offset, row in enumerate(lines[number + 1:], start=number + 2):
            if '|' not in row:
                if posts:
                    break
                continue
            cells = _cells(row)
            if all(re.fullmatch(r':?-{2,}:?', cell) for cell in cells if cell) and not posts:
                continue
            if all(re.fullmatch(r':?-{2,}:?', cell) for cell in cells if cell):
                continue
            if seq_col >= len(cells) or not re.fullmatch(r'[0-9]+', cells[seq_col]):
                raise SeasonInputError(
                    f'{path}:{offset}: table row has no valid sequence number in the '
                    f'{headers[seq_col]!r} column: {row.strip()!r}')
            post = {'seq': int(cells[seq_col]), 'line': offset}
            for key, column in columns.items():
                if column is not None:
                    value = cells[column] if column < len(cells) else ''
                    post[key] = value if key == 'caption' else _unquote(value)
            if not post.get('slug') and post.get('video'):
                try:
                    post['slug'] = Path(unquote(urlsplit(post['video']).path)).stem
                except ValueError as error:
                    raise SeasonInputError(
                        f'{path}:{offset}: unreadable video reference {post["video"]!r}: {error}') from error
            posts.append(post)
        if posts:
            return posts
    raise SeasonInputError(f'{path}: no post table found (expected a header row naming a Post/seq column)')


class _Sheet(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.figures: list[dict] = []
        self.current: dict | None = None
        self.in_caption = False
        self.in_time = False

    def handle_starttag(self, tag, attrs):
        attrs = {name: value for name, value in attrs}
        if tag == 'figure':
            self.current = {'slug': attrs.get('id', ''), 'caption': '', 'line': self.getpos()[0]}
            self.figures.append(self.current)
        elif self.current is None:
            return
        elif tag in ('video', 'img', 'source') and attrs.get('src') and 'video' not in self.current:
            self.current['video'] = attrs['src'].strip()
            if attrs.get('poster'):
                self.current['cover'] = attrs['poster'].strip()
        elif tag == 'time':
            self.in_time = True
            if attrs.get('datetime') and 'date' not in self.current:
                self.current['date'] = attrs['datetime'].strip()[:10]
        elif tag == 'figcaption':
            self.in_caption = True
        elif tag == 'br' and self.in_caption:
            self.current['caption'] += '\n'
        if tag == 'video' and self.current is not None and attrs.get('poster'):
            self.current['cover'] = attrs['poster'].strip()

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag != 'figure':
            self.handle_endtag(tag)

    def handle_endtag(self, tag):
        if tag == 'figure':
            self.current = None
            self.in_caption = False
            self.in_time = False
        elif tag == 'figcaption':
            self.in_caption = False
        elif tag == 'time':
            self.in_time = False

    def handle_data(self, data):
        if self.current is not None and self.in_caption and not self.in_time:
            self.current['caption'] += data


def read_sheet(path: Path) -> list[dict]:
    """The ``<figure>`` cards of ``sheet.html`` in document order."""
    parser = _Sheet()
    parser.feed(read_text(path))
    parser.close()
    if not parser.figures:
        raise SeasonInputError(f'{path}: no <figure> cards found')
    for figure in parser.figures:
        figure['caption'] = figure['caption'].strip()
    return parser.figures


def _inside(season: Path, relative: str) -> Path | None:
    try:
        parts = urlsplit(relative)
    except ValueError:
        return None
    decoded = unquote(parts.path)
    if ('\0' in decoded or parts.scheme or parts.netloc or decoded.startswith(('/', '\\'))
            or re.match(r'[A-Za-z]:', decoded)):
        return None
    target = (season / decoded).resolve()
    root = season.resolve()
    return target if root in target.parents else None


def check_season(season: Path) -> list[str]:
    """Every mismatch in ``season`` as a plain line; SeasonInputError when an input is unusable."""
    if not season.is_dir():
        raise SeasonInputError(f'{season}: not a directory')
    plan = read_plan(season / 'plan.md')
    sheet = read_sheet(season / 'sheet.html')
    problems: list[str] = []

    def report(message: str) -> None:
        problems.append(f'{season}: {message}')

    if len(plan) != len(sheet):
        report(f'plan.md lists {len(plan)} posts but sheet.html has {len(sheet)} figures')
    plan_slugs = [post.get('slug') for post in plan]
    sheet_slugs = [figure['slug'] for figure in sheet]
    seqs = [post['seq'] for post in plan]
    if seqs != sorted(seqs) or len(set(seqs)) != len(seqs):
        report(f'plan.md sequence numbers {seqs} are not strictly increasing')
    if (set(plan_slugs) == set(sheet_slugs) and len(plan_slugs) == len(sheet_slugs)
            and plan_slugs != sheet_slugs):
        report(f'sheet.html figures are in a different order than plan.md '
               f'(plan {plan_slugs}, sheet {sheet_slugs})')
    for what, slugs in (('plan.md', plan_slugs), ('sheet.html', sheet_slugs)):
        for slug in sorted({s for s in slugs if s is not None and slugs.count(s) > 1}):
            report(f'{what} lists slug {slug!r} more than once')
    by_slug = {figure['slug']: figure for figure in sheet}
    for post in plan:
        slug = post.get('slug')
        label = f'post {post["seq"]} ({slug})' if slug else f'post {post["seq"]}'
        figure = by_slug.get(slug) if slug else None
        if figure is None:
            if slug:
                report(f'{label}: no figure with that slug in sheet.html')
            else:
                report(f'{label}: plan.md row at line {post["line"]} has no slug or video to match on')
            continue
        for key, what in (('date', 'date'), ('video', 'video path'), ('cover', 'cover path'),
                          ('caption', 'caption')):
            if key not in post:
                continue
            theirs = figure.get(key) or ''
            mine = post[key]
            if key == 'caption':
                mine = html.unescape(mine).strip()
            if theirs != mine:
                report(f'{label}: {what} differs: plan.md {mine!r}, sheet.html {theirs!r}')
        if 'date' in post and not ISO_DATE.fullmatch(post['date']):
            report(f'{label}: plan.md date {post["date"]!r} is not YYYY-MM-DD')
        caption_path = season / 'posts' / slug / 'caption.txt'
        posts_root = (season / 'posts').resolve()
        if ('\0' in slug or slug in ('.', '..') or '/' in slug or '\\' in slug
                or posts_root not in caption_path.resolve().parents):
            report(f'{label}: slug {slug!r} is not a single folder name inside posts/')
        elif not caption_path.is_file():
            report(f'{label}: missing posts/{slug}/caption.txt')
        else:
            try:
                written = caption_path.read_text(encoding='utf-8')
            except (OSError, UnicodeDecodeError) as error:
                raise SeasonInputError(f'{caption_path}: cannot read: {error}') from error
            if written.endswith('\n'):
                written = written[:-1]
            if written.endswith('\r'):
                written = written[:-1]
            if written != figure['caption']:
                report(f'{label}: posts/{slug}/caption.txt differs from the sheet.html caption: '
                       f'{written!r} vs {figure["caption"]!r}')
        for key, what in (('video', 'video'), ('cover', 'cover')):
            relative = figure.get(key)
            if not relative:
                if key == 'video':
                    report(f'{label}: sheet.html figure has no video or image source')
                continue
            target = _inside(season, relative)
            if target is None:
                report(f'{label}: {what} {relative!r} is not a relative path inside the season directory')
            elif not target.is_file():
                report(f'{label}: {what} {relative!r} does not exist')
    for figure in sheet:
        if figure['slug'] not in plan_slugs:
            report(f'figure {figure["slug"]!r} (sheet.html line {figure["line"]}) is not in plan.md')
    return problems


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog='python3 -m tools.publishing.check_season_plan',
        description='Check that plan.md, sheet.html and posts/<id>/caption.txt agree for each season.')
    parser.add_argument('seasons', nargs='+', type=Path, metavar='SEASON',
                        help='season directory holding plan.md, sheet.html and posts/')
    args = parser.parse_args(argv)
    found = unusable = False
    for season in args.seasons:
        try:
            problems = check_season(season)
        except SeasonInputError as error:
            print(f'check_season_plan: {error}', file=sys.stderr)
            unusable = True
            continue
        for problem in problems:
            print(problem)
        found = found or bool(problems)
        if not problems:
            print(f'{season}: plan.md, sheet.html and captions agree')
    if unusable:
        return 2
    return 1 if found else 0


if __name__ == '__main__':
    sys.exit(main())
