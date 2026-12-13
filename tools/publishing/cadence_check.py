#!/usr/bin/env python3
"""Find a held picture followed by a skip (stutter) in a source clip.

Some source takes hold the same picture for a frame and then skip ahead. Looped, the stutter returns on
every turn. The clip is decoded at its own frame rate (no fps filter) and the mean absolute gray
difference between consecutive frames is measured.

* A **repeat** is a frame whose step from the frame before it is under ``REPEAT_LIMIT`` (0.5) while the
  clip's median step is over ``MOVING_MEDIAN`` (2.0), so a picture that is still throughout has none.
* The step that follows a repeat is the next frame-to-frame step. A repeat is a **stutter** when that
  step is over ``SKIP_FACTOR`` (1.5) x the median step.

Prints each repeat frame number and the step after it. Exit 1 when two or more stutters are found, 0
otherwise, 2 when the clip is unreadable.

    python3 -m tools.publishing.cadence_check CLIP.mp4
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import numpy as np

from tools.publishing.interior_step_check import steps

REPEAT_LIMIT = 0.5
MOVING_MEDIAN = 2.0
SKIP_FACTOR = 1.5
MIN_STUTTERS = 2


def analyse(values: list[float]) -> dict:
    """Repeats (frame, following step or None) and stutters among them for the step list ``values``.

    ``values[i]`` is the step from frame ``i`` to ``i + 1``, so a repeat at step ``i`` is frame ``i + 1``
    and the step after it is ``values[i + 1]``.
    """
    median = float(np.median(values))
    repeats: list[tuple[int, float | None]] = []
    if median > MOVING_MEDIAN:
        for i, value in enumerate(values):
            if value < REPEAT_LIMIT:
                repeats.append((i + 1, values[i + 1] if i + 1 < len(values) else None))
    stutters = [(frame, after) for frame, after in repeats if after is not None and after > SKIP_FACTOR * median]
    return dict(frames=len(values) + 1, median=median, repeats=repeats, stutters=stutters,
                failed=len(stutters) >= MIN_STUTTERS)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog='python3 -m tools.publishing.cadence_check',
        description='Report repeated frames followed by a jump; exit 1 when two or more such stutters are found.')
    parser.add_argument('clip', help='clip to check')
    args = parser.parse_args(argv)
    try:
        result = analyse(steps(Path(args.clip)))
    except RuntimeError as error:
        print(f'error: {error}', file=sys.stderr)
        return 2
    print(f"{args.clip}: median step {result['median']:.2f} over {result['frames']} frames; "
          f"{len(result['repeats'])} repeat(s), {len(result['stutters'])} followed by a skip "
          f"(step > {SKIP_FACTOR:g} x median)")
    for frame, after in result['repeats']:
        text = 'no later frame' if after is None else f'{after:.2f}'
        mark = ' STUTTER' if (frame, after) in result['stutters'] else ''
        print(f'  repeat at frame {frame}: next step {text}{mark}')
    if result['failed']:
        print(f"FAIL: {len(result['stutters'])} held frames are each followed by a skip", file=sys.stderr)
        return 1
    print('All clear: no repeated frames followed by a jump')
    return 0


if __name__ == '__main__':
    sys.exit(main())
