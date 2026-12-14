#!/usr/bin/env python3
"""Report uneven spacing between encoded frame timestamps in a clip.

Variable frame rate sources can encode as clips whose packets bunch and then
jump. Looped, the hitch returns every turn. This reads presentation times with
``ffprobe`` and fails when any gap inside the chosen span is longer than
``GAP_FACTOR`` (1.5) times the median gap in that span.

    python3 -m tools.publishing.frame_timing_check clip.mp4 [--start S --seconds N]

Exit 0 when all gaps are within the limit, 1 when one or more are not, 2 when
the clip is unreadable.
"""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
from pathlib import Path

import numpy as np

GAP_FACTOR = 1.5


def frame_times(path: Path, ffprobe: str | None = None) -> list[float]:
    """Sorted presentation timestamps of video packets in ``path``."""
    ffprobe = ffprobe or shutil.which('ffprobe')
    if not ffprobe:
        raise RuntimeError('ffprobe must be on PATH to check frame timing')
    done = subprocess.run(
        [ffprobe, '-v', 'error', '-select_streams', 'v:0', '-show_entries', 'packet=pts_time',
         '-of', 'csv=p=0', str(path)],
        capture_output=True, text=True)
    if done.returncode != 0:
        raise RuntimeError(f'ffprobe could not read the video of {path.name}')
    times: list[float] = []
    for line in done.stdout.splitlines():
        value = line.strip().rstrip(',')
        if value and value != 'N/A':
            times.append(float(value))
    times.sort()
    if not times:
        raise RuntimeError(f'ffprobe found no video frames in {path.name}')
    return times


def analyse(times: list[float], *, start: float = 0.0, seconds: float | None = None,
            factor: float = GAP_FACTOR) -> dict:
    """Gap statistics and violations for timestamp list ``times`` within the span.

    A gap is measured from one frame time to the next. Only gaps whose start
    timestamp lies inside the span are reported as violations. The median gap uses
    every consecutive pair among frames with ``start <= t < start + seconds`` when
    ``seconds`` is set, otherwise frames with ``t >= start``.
    """
    if seconds is not None:
        end = start + seconds
        span_times = [t for t in times if start <= t < end]
    else:
        span_times = [t for t in times if t >= start]
    if len(span_times) < 2:
        return dict(frames=len(span_times), median=0.0, violations=[], failed=False)
    gaps = [(span_times[i - 1], span_times[i] - span_times[i - 1]) for i in range(1, len(span_times))]
    median = float(np.median([gap for _, gap in gaps]))
    if median <= 0.0:
        return dict(frames=len(span_times), median=median, violations=[], failed=False)
    # The frame after the last in-span one may lie past the span end; keep it so a gap
    # that starts inside the span but ends outside it is still measured.
    following = [t for t in times if seconds is not None and t >= start + seconds]
    edge = [(span_times[-1], following[0] - span_times[-1])] if following else []
    violations = [(at, gap) for at, gap in gaps + edge if gap > factor * median]
    return dict(frames=len(span_times), median=median, violations=violations, failed=bool(violations))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog='python3 -m tools.publishing.frame_timing_check',
        description='Fail when frame timestamps in a span have a gap longer than 1.5 x the median gap.',
    )
    parser.add_argument('clip', type=Path, help='clip to check')
    parser.add_argument('--start', type=float, default=0.0, metavar='S',
                        help='only consider frames at or after this time (seconds)')
    parser.add_argument('--seconds', type=float, default=None, metavar='N',
                        help='span length from --start (seconds)')
    args = parser.parse_args(argv)
    try:
        times = frame_times(args.clip)
        result = analyse(times, start=args.start, seconds=args.seconds)
    except RuntimeError as error:
        print(f'error: {error}', file=sys.stderr)
        return 2
    span = f'from {args.start:g} s' if args.seconds is None else f'{args.start:g}–{args.start + args.seconds:g} s'
    print(f"{args.clip.name}: {result['frames']} frame(s) {span}; median gap {result['median']:.4f} s "
          f'(limit {GAP_FACTOR:g} x median)')
    for at, gap in result['violations']:
        print(f'  at {at:.3f} s length {gap:.3f} s')
    if result['failed']:
        print(f"FAIL: {len(result['violations'])} uneven gap(s)", file=sys.stderr)
        return 1
    print('All clear: frame spacing is even inside the span')
    return 0


if __name__ == '__main__':
    sys.exit(main())