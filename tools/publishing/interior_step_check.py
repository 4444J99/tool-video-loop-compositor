#!/usr/bin/env python3
"""Find a picture jump in the middle of a loop, away from its restart.

``wrap_check`` and ``restart_shift`` look only at the loop restart. A clip can pass both and still jump
in the middle of every loop (a spliced-in frame, a cut), which repeats once per turn. This measures the
mean absolute gray difference between each pair of consecutive frames and compares the largest with the
limit ``max(3, 4 x median ordinary step)`` (gray levels, 0-255).

* ``--box x,y,w,h`` measures only that rectangle (one panel of a workspace clip).
* ``--restart FRAME`` (repeatable) names a frame where the loop restarts or a declared cut falls: the step
  into it and two frames either side are left out, so a deliberate jump there is not reported.
* The last frame is always left out (its step is the wrap back to the first frame).

Prints the largest ordinary step, its frame and the limit. Exit 0 when within the limit, 1 when over, 2
when the clip is unreadable or the options are invalid.

    python3 -m tools.publishing.interior_step_check CLIP.mp4 [--box x,y,w,h] [--restart FRAME ...]
"""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np

from tools.publishing.restart_shift import dimensions

FLOOR = 3.0
FACTOR = 4.0
GUARD = 2  # frames excluded either side of a declared restart


def gray_frames(path: Path):
    """Yield each frame of ``path`` as a float32 gray array at source size."""
    ffmpeg = shutil.which('ffmpeg')
    if not ffmpeg:
        raise RuntimeError('ffmpeg must be on PATH to measure interior steps')
    width, height = dimensions(path)
    size = width * height
    with tempfile.TemporaryFile() as log:
        process = subprocess.Popen([ffmpeg, '-v', 'error', '-noautorotate', '-i', str(path), '-map', '0:v:0',
                                    '-vf', 'format=gray', '-fps_mode', 'passthrough', '-f', 'rawvideo',
                                    '-pix_fmt', 'gray', '-'], stdout=subprocess.PIPE, stderr=log)
        try:
            while True:
                data = process.stdout.read(size)
                if len(data) < size:
                    break
                yield np.frombuffer(data, dtype=np.uint8).reshape(height, width).astype(np.float32)
        finally:
            process.stdout.close()
            status = process.wait()
            log.seek(0)
            error = log.read().decode(errors='replace')
        if status != 0:
            raise RuntimeError(f'ffmpeg could not decode {path.name}: {error.strip()[-300:]}')


def parse_box(text: str) -> tuple[int, int, int, int]:
    try:
        x, y, w, h = (int(part) for part in text.split(','))
    except ValueError:
        raise ValueError(f'--box must be x,y,w,h in whole pixels, got {text!r}') from None
    if x < 0 or y < 0 or w <= 0 or h <= 0:
        raise ValueError(f'--box needs x,y >= 0 and w,h > 0, got {text!r}')
    return x, y, w, h


def steps(path: Path, box: tuple[int, int, int, int] | None = None) -> list[float]:
    """Mean absolute gray difference between each frame and the next (``frames - 1`` values)."""
    result: list[float] = []
    previous = None
    for frame in gray_frames(path):
        if box is not None:
            x, y, w, h = box
            if x + w > frame.shape[1] or y + h > frame.shape[0]:
                raise ValueError(f'--box {x},{y},{w},{h} is outside the {frame.shape[1]}x{frame.shape[0]} picture')
            frame = frame[y:y + h, x:x + w]
        if previous is not None:
            result.append(float(np.abs(frame - previous).mean()))
        previous = frame
    if len(result) < 1:
        raise RuntimeError(f'{path.name} has fewer than two frames')
    return result


def periodic_steps(values: list[float], min_turns: int = 3, excluded=()) -> list[dict]:
    """Steps that recur at a fixed period: the same frame offset in at least
    ``min_turns`` loop turns, every one of them standing out from the clip's own
    ordinary motion.

    A clip whose loop turns are ``P`` frames long has a step at index ``i`` (from
    frame ``i`` to frame ``i + 1``) once per turn at ``i, i + P, i + 2 * P, ...``.
    When all of those steps are large, they are one repeating defect, not the
    clip's ordinary motion: they are left out of the ordinary-step baseline so a
    repeated interior jump cannot raise the ceiling that should catch the restart
    pop, and vice versa.

    Returns one entry per explaining period: the period in frames, the step
    indices, the frame numbers (the later frame of each pair) and the step
    values. A step index is claimed by the first period that explains it, so
    overlapping periods are reported once. Step indices in ``excluded`` (declared
    restarts, the wrap step) are neither counted nor reported.
    """
    skip = set(excluded)
    total = len(values)
    if total < 2 * min_turns:
        return []
    # Reference level of the clip's ordinary motion. The plain median rises with
    # a repeating defect, but defects are a minority of steps in practice, so it
    # still separates a repeating defect from ordinary motion.
    reference = float(np.median(values)) if values else 0.0
    threshold = max(FLOOR, 2.0 * reference)
    large = [value > threshold for value in values]
    found: list[dict] = []
    claimed = [False] * total
    for period in range(2, (total - 1) // 2 + 1):
        for offset in range(period):
            members = [index for index in range(offset, total, period) if index not in skip]
            if len(members) < min_turns:
                continue
            if not all(large[index] for index in members):
                continue
            # Steps already explained by an earlier period stay with it; the rest
            # of an overlapping class are still excluded from the baseline.
            indices = [index for index in members if not claimed[index]]
            if not indices:
                continue
            for index in indices:
                claimed[index] = True
            found.append({'period': period, 'offset': offset, 'indices': indices,
                          'frames': [index + 1 for index in indices],
                          'values': [values[index] for index in indices]})
    return found


def analyse(values: list[float], restarts: list[int] = ()) -> dict:
    """Largest ordinary step, its frame (the later frame of the pair), the limit,
    the 95th percentile of those ordinary steps, and the periodically recurring steps.

    ``values[i]`` is the step from frame ``i`` to ``i + 1``. A step is left out when either of its frames is
    the last frame or lies within ``GUARD`` frames of a restart (frames ``f - GUARD`` to ``f + GUARD - 1``),
    or when it recurs at a fixed period in three or more loop turns
    (see :func:`periodic_steps`).
    """
    count = len(values) + 1
    skipped = {count - 2}
    for restart in restarts:
        for frame in range(restart - GUARD, restart + GUARD):
            skipped.update((frame - 1, frame))
    periodic = periodic_steps(values, excluded=skipped)
    skipped.update(index for entry in periodic for index in entry['indices'])
    ordinary = [(value, i + 1) for i, value in enumerate(values) if i not in skipped]
    if not ordinary:
        raise RuntimeError('no ordinary steps remain after excluding the restarts and the last frame')
    samples = [value for value, _ in ordinary]
    median = float(np.median(samples))
    largest, frame = max(ordinary)
    limit = max(FLOOR, FACTOR * median)
    p95 = float(np.percentile(samples, 95))
    return dict(frames=count, ordinary=len(ordinary), largest=largest, frame=frame, median=median,
                p95=p95, limit=limit, over=largest > limit, periodic=periodic)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog='python3 -m tools.publishing.interior_step_check',
        description='Print the largest ordinary frame-to-frame gray step with its frame and limit; '
                    'exit 1 when over max(3, 4 x median step).')
    parser.add_argument('clip', help='clip to check')
    parser.add_argument('--box', help='x,y,w,h: measure only this rectangle (one panel)')
    parser.add_argument('--restart', type=int, action='append', default=[], metavar='FRAME',
                        help='frame where the loop restarts; two frames either side are excluded (repeatable)')
    args = parser.parse_args(argv)
    try:
        box = parse_box(args.box) if args.box else None
        if any(frame < 0 for frame in args.restart):
            raise ValueError('--restart frames must be >= 0')
        result = analyse(steps(Path(args.clip), box), args.restart)
    except (RuntimeError, ValueError) as error:
        print(f'error: {error}', file=sys.stderr)
        return 2
    print(f"{args.clip}: largest ordinary step {result['largest']:.2f} at frame {result['frame']}; "
          f"limit {result['limit']:.2f} (median {result['median']:.2f}) over {result['ordinary']} steps")
    for entry in result['periodic']:
        frames = ', '.join(str(frame) for frame in entry['frames'])
        typical = float(np.median(entry['values']))
        print(f"{args.clip}: step repeats inside the loop at frames {frames} "
              f"every {entry['period']} frames (about {typical:.2f} gray levels)")
    if result['over']:
        print(f"FAIL: the picture jumps at frame {result['frame']} ({result['largest']:.2f} > {result['limit']:.2f})",
              file=sys.stderr)
    if result['periodic']:
        print("FAIL: a step repeats inside the loop at the reported frames", file=sys.stderr)
    if result['over'] or result['periodic']:
        return 1
    print('All clear: no step in the middle of the loop stands out')
    return 0


if __name__ == '__main__':
    sys.exit(main())
