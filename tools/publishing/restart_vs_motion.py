#!/usr/bin/env python3
"""Compare each pane's loop-restart step with its ordinary motion, across a season folder.

Season reviews measure, for each pane of a post, the largest frame-to-frame change at a loop restart against
the largest change anywhere else in the pane (the restart frames and one frame either side left out). This
is that measurement as a tool, so a review need not copy a one-off script.

A season folder holds, per post ``NN``:

* ``posts/NN-*/post.mp4``: the rendered post;
* ``posts/NN-*/composition-NN.json``: the pane rectangles in source pixels, either
  ``{"panes": [[x, y, w, h], ...]}`` or ``{"panes": [{"x": 0, "y": 0, "w": 100, "h": 80}, ...]}``
  (``width``/``height`` are accepted for ``w``/``h``); with no ``panes`` the whole picture is one pane;
* ``loops.json`` (in the season folder): ``{"NN": {"restarts": [[frame, ...], ...]}}``, one list of restart
  frames per pane (a frame number is the frame the loop restarts *at*, counting from 0), or one flat list
  ``[frame, ...]`` that applies to every pane. Frame 0, the wrap from the last frame to the first, is always a
  restart, so a post missing from ``loops.json`` is measured at that wrap only.

The step *into* frame ``f`` is the mean absolute luma difference (0-255) between frame ``f - 1`` and frame
``f``; the step into frame 0 is the wrap from the last frame. For each pane this prints the largest restart
step and its frame, the largest ordinary step (restart frames and one frame either side excluded) and its
frame, the ratio, and the absolute restart step, because a passing ratio can hide a larger jump.

    python3 -m tools.publishing.restart_vs_motion SEASON [--json] [--only-posts 01,03]

Exit 0 when every pane's restart step is below its ordinary maximum, 1 when any is at or above it, 2 when
the folder or a file in it is unusable. Requires FFmpeg and numpy.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

import numpy as np

from tools.publishing.interior_step_check import gray_frames
from tools.publishing.restart_shift import dimensions

SCHEMA = 'simvltanea.restart-vs-motion/1'
GUARD = 1  # frames excluded either side of a restart


def parse_pane(value, index: int, width: int, height: int) -> tuple[int, int, int, int]:
    """One pane rectangle ``(x, y, w, h)`` from a list or an object, checked against the picture size."""
    try:
        if isinstance(value, dict):
            w = value['w'] if 'w' in value else value['width']
            h = value['h'] if 'h' in value else value['height']
            box = (value['x'], value['y'], w, h)
        else:
            box = tuple(value)
            if len(box) != 4:
                raise ValueError
        if not all(isinstance(n, int) and not isinstance(n, bool) for n in box):
            raise ValueError
    except (KeyError, TypeError, ValueError):
        raise ValueError(f'pane {index} is not x,y,w,h in whole pixels: {value!r}') from None
    x, y, w, h = box
    if x < 0 or y < 0 or w <= 0 or h <= 0 or x + w > width or y + h > height:
        raise ValueError(f'pane {index} {x},{y},{w},{h} is outside the {width}x{height} picture')
    return box


def parse_restarts(value, panes: int, name: str) -> list[list[int]]:
    """Restart frames per pane from a ``loops.json`` entry."""
    if isinstance(value, dict):
        value = value.get('restarts', [0])
    if not isinstance(value, list):
        raise ValueError(f'{name}: restarts must be a list')
    if all(isinstance(v, int) and not isinstance(v, bool) for v in value):
        value = [value] * panes
    if len(value) != panes:
        raise ValueError(f'{name}: {len(value)} restart lists for {panes} panes')
    out = []
    for frames in value:
        if not isinstance(frames, list) or not all(isinstance(v, int) and not isinstance(v, bool) and v >= 0
                                                  for v in frames):
            raise ValueError(f'{name}: restart frames must be whole numbers from 0')
        out.append(sorted(set(frames) | {0}))
    return out


def pane_steps(frames, boxes: list[tuple[int, int, int, int]]) -> list[list[float]]:
    """Per pane, the step into every frame: index 0 is the wrap from the last frame to the first."""
    firsts: list[np.ndarray] = []
    previous: list[np.ndarray] | None = None
    steps: list[list[float]] = [[0.0] for _ in boxes]
    count = 0
    for frame in frames:
        crops = [frame[y:y + h, x:x + w] for x, y, w, h in boxes]
        if previous is None:
            firsts = crops
        else:
            for i, crop in enumerate(crops):
                steps[i].append(float(np.abs(crop - previous[i]).mean()))
        previous = crops
        count += 1
    if count < 2:
        raise RuntimeError('the clip has fewer than two frames')
    for i, first in enumerate(firsts):
        steps[i][0] = float(np.abs(first - previous[i]).mean())
    return steps


def pane_report(steps: list[float], restarts: list[int]) -> dict:
    """Restart and ordinary maxima of one pane's ``steps`` (the step into each frame)."""
    total = len(steps)
    outside = [r for r in restarts if r >= total]
    if outside:
        raise ValueError(f'restart frame {outside[0]} is outside the {total} frames')
    inside = restarts
    skipped = {f % total for r in inside for f in range(r - GUARD, r + GUARD + 1)}
    ordinary = [f for f in range(total) if f not in skipped]
    if not ordinary:
        raise ValueError('every frame is a restart frame or next to one')
    restart_frame = max(inside, key=lambda f: steps[f])
    ordinary_frame = max(ordinary, key=lambda f: steps[f])
    restart, largest = steps[restart_frame], steps[ordinary_frame]
    return dict(restart_frame=restart_frame, restart_step=restart, ordinary_frame=ordinary_frame,
                ordinary_max=largest, ratio=(restart / largest if largest > 0 else None),
                over=restart >= largest)


def post_number(folder: Path) -> str:
    match = re.match(r'(\d+)-', folder.name)
    if not match:
        raise ValueError(f'{folder.name}: a post folder is named NN-name')
    return match.group(1)


def read_json(path: Path):
    try:
        return json.loads(path.read_text(encoding='utf-8'))
    except OSError as error:
        raise ValueError(f'{path}: {error.strerror or error}') from None
    except ValueError as error:
        raise ValueError(f'{path}: not valid JSON ({error})') from None


def parse_only(texts: list[str]) -> set[str]:
    return {part.strip().lstrip('0') or '0' for text in texts for part in text.split(',') if part.strip()}


def season_posts(season: Path, only: set[str] | None) -> list[tuple[str, Path]]:
    root = season / 'posts'
    if not root.is_dir():
        raise ValueError(f'{season}: no posts folder')
    found = []
    for folder in sorted(p for p in root.iterdir() if p.is_dir()):
        number = post_number(folder)
        if only is None or (number.lstrip('0') or '0') in only:
            found.append((number, folder))
    if not found:
        raise ValueError(f'{root}: no posts' + (' match --only-posts' if only else ''))
    return found


def measure_post(number: str, folder: Path, loops) -> list[dict]:
    clip = folder / 'post.mp4'
    if not clip.is_file():
        raise ValueError(f'{clip}: missing')
    width, height = dimensions(clip)
    composition = read_json(folder / f'composition-{number}.json')
    if not isinstance(composition, dict):
        raise ValueError(f'{folder.name}/composition-{number}.json: must be a JSON object')
    if 'panes' in composition:
        raw = composition['panes']
        if not isinstance(raw, list) or not raw:
            raise ValueError(f'{folder.name}/composition-{number}.json: panes must be a non-empty list')
        boxes = [parse_pane(p, i, width, height) for i, p in enumerate(raw)]
    else:
        boxes = [(0, 0, width, height)]
    entry = loops.get(number, loops.get(number.lstrip('0') or '0', [0]))
    restarts = parse_restarts(entry, len(boxes), f'loops.json post {number}')
    steps = pane_steps(gray_frames(clip), boxes)
    rows = []
    for index, (box, series, frames) in enumerate(zip(boxes, steps, restarts)):
        try:
            rows.append(dict(post=number, pane=index, box=list(box), restarts=frames, **pane_report(series, frames)))
        except ValueError as error:
            raise ValueError(f'post {number} pane {index}: {error}') from None
    return rows


def format_row(row: dict) -> str:
    ratio = 'n/a' if row['ratio'] is None else f"{row['ratio']:.2f}"
    return (f"post {row['post']} pane {row['pane']}: restart {row['restart_step']:.2f} levels at frame "
            f"{row['restart_frame']}; ordinary max {row['ordinary_max']:.2f} at frame {row['ordinary_frame']}; "
            f"ratio {ratio}; {'OVER' if row['over'] else 'ok'}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog='python3 -m tools.publishing.restart_vs_motion',
        description='Print each pane\'s loop-restart step against its largest ordinary step; exit 1 when a '
                    'restart is at or above the ordinary maximum.')
    parser.add_argument('season', type=Path, help='season folder with posts/NN-*/ and loops.json')
    parser.add_argument('--json', action='store_true', help='print one JSON document instead of text')
    parser.add_argument('--only-posts', action='append', default=[], metavar='NN[,NN...]',
                        help='measure only these post numbers (repeatable)')
    args = parser.parse_args(argv)
    try:
        only = parse_only(args.only_posts) if args.only_posts else None
        loops = read_json(args.season / 'loops.json') if (args.season / 'loops.json').exists() else {}
        if not isinstance(loops, dict):
            raise ValueError('loops.json must be an object keyed by post number')
        rows = []
        for number, folder in season_posts(args.season, only):
            rows.extend(measure_post(number, folder, loops))
    except (OSError, RuntimeError, ValueError) as error:
        print(f'error: {error}', file=sys.stderr)
        return 2
    failed = sum(row['over'] for row in rows)
    if args.json:
        print(json.dumps(dict(schema=SCHEMA, panes=rows, over=failed, ok=not failed), indent=2))
    else:
        for row in rows:
            print(format_row(row))
        print(f'{failed} of {len(rows)} panes restart at or above their ordinary motion')
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main())
