#!/usr/bin/env python3
"""Compare each pane's restart step between two season revisions, in absolute and relative terms.

    python3 -m tools.publishing.restart_season_report OLD NEW [--pane x,y,w,h ...] [--tolerance LEVELS] [--json]

OLD and NEW are season folders with a ``manifest.sha256`` (see :mod:`tools.publishing.season_diff`); each is
verified first. For every video clip that is listed in both manifests with a different hash, every pane's
restart step (mean absolute luma difference from the last frame to the first, 0-255) is measured at half scale
and at 432 px wide in both revisions. A pane is flagged ``grew`` when its restart step rose by more than
``--tolerance`` levels (default 0.01), even when it is still below the largest ordinary step.

``--pane x,y,w,h`` (source pixels, repeatable) names a pane; with none the whole picture is one pane.
Added, removed and unchanged clips are listed by name only. Non-video files are ignored.

Exit 0 once the report is printed (flags are information, not failure); 1 when a manifest is missing,
malformed or does not match its files; 2 when a clip or an option is unusable.
``--json`` prints one JSON object instead of text.
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path

from tools.publishing import season_diff
from tools.publishing.interior_step_check import parse_box
from tools.publishing.restart_step_scales import measure

VIDEO_SUFFIXES = ('.mp4', '.mov', '.m4v', '.webm', '.mkv')
DEFAULT_TOLERANCE = 0.01


def is_clip(name: str) -> bool:
    return name.lower().endswith(VIDEO_SUFFIXES)


def compare_rows(old_rows: list[dict], new_rows: list[dict], tolerance: float) -> list[dict]:
    """Pair rows by pane and scale; give absolute and relative change of the restart step and a ``grew`` flag."""
    old_by_key = {(row['pane'], row['scale']): row for row in old_rows}
    out = []
    for row in new_rows:
        before = old_by_key[(row['pane'], row['scale'])]['restart']
        after = row['restart']
        change = after - before
        out.append(dict(pane=row['pane'], box=list(row['box']), scale=row['scale'],
                        old_restart=before, new_restart=after, change=change,
                        change_percent=(change / before * 100 if before > 0 else None),
                        new_largest_ordinary=row['largest'], new_hardest=row['hardest'],
                        grew=change > tolerance))
    return out


def build_report(old: Path, new: Path, panes: list[tuple[int, int, int, int]], tolerance: float) -> dict:
    """Verify both folders and measure every changed clip; raises :class:`season_diff`-style problems as ``OSError``."""
    loaded = {}
    problems: list[str] = []
    for label, folder in (('old', old), ('new', new)):
        try:
            entries, digest, found = season_diff.read_manifest(folder)
        except UnicodeDecodeError:
            raise OSError(f'{folder / season_diff.MANIFEST}: manifest is not valid UTF-8') from None
        problems.extend(found)
        problems.extend(season_diff.verify(folder, entries))
        loaded[label] = (entries, digest)
    if problems:
        raise OSError('\n'.join(problems))
    groups = season_diff.compare(loaded['old'][0], loaded['new'][0])
    clips = []
    for name in groups['changed']:
        if not is_clip(name):
            continue
        rows = compare_rows(measure(old / name, panes or None), measure(new / name, panes or None), tolerance)
        clips.append(dict(name=name, panes=rows, grew=any(row['grew'] for row in rows)))
    return dict(old_manifest_sha256=loaded['old'][1], new_manifest_sha256=loaded['new'][1], tolerance=tolerance,
                clips=clips,
                added=[n for n in groups['added'] if is_clip(n)],
                removed=[n for n in groups['removed'] if is_clip(n)],
                unchanged=[n for n in groups['unchanged'] if is_clip(n)],
                grew=sum(clip['grew'] for clip in clips))


def format_text(report: dict) -> str:
    lines = []
    for clip in report['clips']:
        lines.append(f"{clip['name']}: {'restart step GREW' if clip['grew'] else 'restart step did not grow'}")
        for row in clip['panes']:
            x, y, w, h = row['box']
            pct = 'n/a' if row['change_percent'] is None else f"{row['change_percent']:+.1f}%"
            lines.append(f"  pane {row['pane']} ({x},{y},{w},{h}) {row['scale']}: restart {row['old_restart']:.2f} -> "
                         f"{row['new_restart']:.2f} levels ({row['change']:+.2f}, {pct}); largest ordinary step now "
                         f"{row['new_largest_ordinary']:.2f}{'; GREW' if row['grew'] else ''}")
    for title in ('added', 'removed', 'unchanged'):
        lines.append(f"{title} ({len(report[title])}):")
        lines.extend(f'  {name}' for name in report[title])
    lines.append(f"{report['grew']} of {len(report['clips'])} changed clips have a restart step that grew")
    lines.append(f"old {season_diff.MANIFEST} sha256: {report['old_manifest_sha256']}")
    lines.append(f"new {season_diff.MANIFEST} sha256: {report['new_manifest_sha256']}")
    return '\n'.join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog='python3 -m tools.publishing.restart_season_report',
        description='Compare each pane\'s restart step between two season folders and flag any that grew.')
    parser.add_argument('old', type=Path)
    parser.add_argument('new', type=Path)
    parser.add_argument('--pane', action='append', default=[], metavar='x,y,w,h',
                        help='a pane in source pixels (repeatable); default: the whole picture')
    parser.add_argument('--tolerance', type=float, default=DEFAULT_TOLERANCE, metavar='LEVELS',
                        help=f'luma levels a restart step may rise before it is flagged (default {DEFAULT_TOLERANCE})')
    parser.add_argument('--json', action='store_true', help='print one JSON object instead of text')
    args = parser.parse_args(argv)
    if not math.isfinite(args.tolerance) or args.tolerance < 0:
        print('error: --tolerance must be a finite number, zero or more', file=sys.stderr)
        return 2
    try:
        panes = []
        for text in args.pane:
            try:
                panes.append(parse_box(text))
            except ValueError as error:
                raise ValueError(str(error).replace('--box', '--pane')) from None
        report = build_report(args.old, args.new, panes, args.tolerance)
    except OSError as error:
        for problem in str(error).splitlines():
            print(f'restart_season_report: {problem}', file=sys.stderr)
        return 1
    except (RuntimeError, ValueError) as error:
        print(f'error: {error}', file=sys.stderr)
        return 2
    print(json.dumps(report, indent=2) if args.json else format_text(report))
    return 0


if __name__ == '__main__':
    sys.exit(main())
