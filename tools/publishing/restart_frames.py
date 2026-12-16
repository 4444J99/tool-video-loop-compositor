#!/usr/bin/env python3
"""List the output frames where each pane of a season post restarts its loop.

Season reviews work these frames out by hand and then pass them to ``frame_sheet --restarts`` and
``interior_step_check --restart``. This reads them from the post's own files instead.

A season folder holds, per post ``NN``:

* ``posts/NN-*/composition-NN.json``: ``{"output_frames": N, "panes": [{"offset": o, "rate": r}, ...]}``.
  ``offset`` is how many source-loop frames into the loop a pane stands at output frame 0 (default 0) and
  ``rate`` is how many loop frames it advances per output frame (a number or text such as ``"3/2"``,
  default 1). ``output_frames`` is the post's length; when it is left out the frames of ``post.mp4`` are
  counted with ffprobe;
* ``loops.json`` (in the season folder): ``{"NN": {"panes": [{"frames": F, "picture_frames": P}, ...]}}``.
  A pane's loop spans ``picture_frames`` loop frames when present, else ``frames``.

A pane stands at loop position ``(offset + rate * t) mod span`` at output frame ``t``. It restarts at every
output frame ``t >= 1`` where that position has wrapped past a whole span since frame ``t - 1``: the
smallest whole ``t`` with ``offset + rate * t >= k * span`` for k = 1, 2, ... below ``output_frames``.
Frame 0 is where the post begins, not a restart. The arithmetic is exact (fractions, not floats).

    python3 -m tools.publishing.restart_frames SEASON POST [--json]

Prints one line per pane with its restart frames, comma separated, ready for ``--restarts``. Exit 0 on
success, 2 when the folder, a file in it or the post number is unusable.
"""
from __future__ import annotations

import argparse
import json
import math
import shutil
import subprocess
import sys
from fractions import Fraction
from pathlib import Path

SCHEMA = 'simvltanea.restart-frames/1'


def read_json(path: Path):
    try:
        return json.loads(path.read_text(encoding='utf-8'), parse_float=str)
    except OSError as error:
        raise ValueError(f'{path}: {error.strerror or error}') from None
    except ValueError as error:
        raise ValueError(f'{path}: not valid JSON ({error})') from None


def to_fraction(value, name: str, default: Fraction) -> Fraction:
    """A whole number, decimal, or ``"a/b"`` text as an exact fraction."""
    if value is None:
        return default
    if isinstance(value, bool) or not isinstance(value, (int, str)):
        raise ValueError(f'{name} must be a number or text like "3/2", not {value!r}')
    try:
        return Fraction(str(value))
    except (ValueError, ZeroDivisionError):
        raise ValueError(f'{name} must be a number or text like "3/2", not {value!r}') from None


def span_of(pane: dict, name: str) -> int:
    """A pane's loop length in loop frames: ``picture_frames`` when present, else ``frames``."""
    for key in ('picture_frames', 'frames'):
        value = pane.get(key)
        if value is None:
            continue
        if isinstance(value, bool) or not isinstance(value, int) or value < 1:
            raise ValueError(f'{name}: {key} must be a whole number of at least 1, not {value!r}')
        return value
    raise ValueError(f'{name}: needs frames or picture_frames')


def restart_frames(span: int, offset: Fraction, rate: Fraction, output_frames: int) -> list[int]:
    """Output frames ``1..output_frames-1`` where a loop of ``span`` frames wraps back to its start."""
    if rate <= 0:
        raise ValueError(f'rate must be above 0, not {rate}')
    if offset < 0:
        raise ValueError(f'offset must not be negative, not {offset}')
    frames: list[int] = []
    wrap = (int(offset // span) + 1) * span  # first multiple of span above the starting position
    while True:
        t = math.ceil((wrap - offset) / rate)
        if t >= output_frames:
            return frames
        if t >= 1:
            frames.append(t)
        # Next threshold above where the pane stands at frame t: a fast pane that wraps several
        # times inside one output frame restarts once, and the work does not grow with the rate.
        position = offset + rate * t
        wrap = (int(position // span) + 1) * span


def count_frames(video: Path) -> int:
    ffprobe = shutil.which('ffprobe')
    if not ffprobe:
        raise ValueError('output_frames is not in the composition and ffprobe is not on PATH to count them')
    done = subprocess.run([ffprobe, '-v', 'error', '-count_frames', '-select_streams', 'v:0',
                           '-show_entries', 'stream=nb_read_frames', '-of', 'csv=p=0', str(video)],
                          capture_output=True, text=True, timeout=300)
    try:
        return int(done.stdout.strip().splitlines()[0])
    except (IndexError, ValueError):
        raise ValueError(f'{video}: could not count the frames') from None


def find_post(season: Path, number: str) -> Path:
    matches = sorted(path for path in (season / 'posts').glob(f'{number}-*') if path.is_dir())
    if not matches:
        raise ValueError(f'{season}: no posts/{number}-* folder')
    if len(matches) > 1:
        raise ValueError(f'{season}: more than one posts/{number}-* folder')
    return matches[0]


def report(season: Path, number: str) -> dict:
    """The restart frames of every pane of post ``number`` in ``season``."""
    if not season.is_dir():
        raise ValueError(f'{season}: folder is missing')
    post = find_post(season, number)
    composition = read_json(post / f'composition-{number}.json')
    loops = read_json(season / 'loops.json')
    if not isinstance(composition, dict) or not isinstance(loops, dict):
        raise ValueError('composition and loops.json must each be a JSON object')
    entry = loops.get(number)
    panes = entry.get('panes') if isinstance(entry, dict) else None
    if not isinstance(panes, list) or not panes:
        raise ValueError(f'loops.json: no panes listed for post {number}')
    settings = composition.get('panes')
    if settings is None:
        settings = [{}] * len(panes)
    if not isinstance(settings, list) or len(settings) != len(panes):
        raise ValueError(f'composition-{number}.json lists {len(settings) if isinstance(settings, list) else "no"} '
                         f'panes but loops.json lists {len(panes)}')
    total = composition.get('output_frames')
    if total is None:
        total = count_frames(post / 'post.mp4')
    if isinstance(total, bool) or not isinstance(total, int) or total < 1:
        raise ValueError(f'output_frames must be a whole number of at least 1, not {total!r}')
    out = []
    for index, (loop, setting) in enumerate(zip(panes, settings), start=1):
        name = f'pane {index}'
        if not isinstance(loop, dict) or not isinstance(setting, dict):
            raise ValueError(f'{name}: loops.json and the composition must list one object per pane')
        span = span_of(loop, name)
        offset = to_fraction(setting.get('offset'), f'{name} offset', Fraction(0))
        rate = to_fraction(setting.get('rate'), f'{name} rate', Fraction(1))
        try:
            frames = restart_frames(span, offset, rate, total)
        except ValueError as error:
            raise ValueError(f'{name}: {error}') from None
        out.append(dict(pane=index, span=span, offset=str(offset), rate=str(rate), restarts=frames))
    return dict(schema=SCHEMA, season=str(season), post=number, output_frames=total, panes=out)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog='python3 -m tools.publishing.restart_frames',
        description='List the output frames where each pane of a season post restarts its loop.')
    parser.add_argument('season', type=Path, help='season folder with posts/NN-*/ and loops.json')
    parser.add_argument('post', help='post number, such as 03')
    parser.add_argument('--json', action='store_true', help='print one JSON object instead of text')
    args = parser.parse_args(argv)
    try:
        result = report(args.season, args.post)
    except (ValueError, OSError, subprocess.SubprocessError) as error:
        print(f'restart_frames: {error}', file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(result, indent=2))
    else:
        for pane in result['panes']:
            listed = ','.join(str(f) for f in pane['restarts']) or '(none)'
            print(f"pane {pane['pane']}: {listed}")
    return 0


if __name__ == '__main__':
    sys.exit(main())
