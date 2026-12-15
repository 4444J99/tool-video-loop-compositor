#!/usr/bin/env python3
"""Report the loop-restart step of each pane at two scales, in absolute luma levels.

A ratio of restart step to ordinary step hides whether the restart step itself grew, and the answer can
change with the scale the picture is judged at: one review measured 0 panes stepping hardest at the restart
at 432 px wide and 4 of 14 at half scale. For every pane this prints, at half scale and at 432 px wide,

* the restart step: mean absolute luma difference (0-255) from the last frame to the first,
* the largest ordinary step between two consecutive frames inside the loop and the later frame of that pair,
* their ratio (restart / largest ordinary), and whether the restart is the hardest step.

``--pane x,y,w,h`` (source pixels, repeatable) names a pane; with none the whole picture is one pane.
This prints numbers and never fails on them (exit 0); exit 2 when the clip or an option is unusable.

    python3 -m tools.publishing.restart_step_scales CLIP.mp4 [--pane x,y,w,h ...]
"""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np

from tools.publishing.interior_step_check import parse_box
from tools.publishing.restart_shift import dimensions

TARGET_WIDTH = 432
SCALES = ('half', f'{TARGET_WIDTH}px')


def scaled_size(scale: str, width: int, height: int) -> tuple[int, int]:
    """Size a ``width`` x ``height`` pane takes at ``scale`` (even numbers, at least 2)."""
    if scale == 'half':
        out_w, out_h = width / 2, height / 2
    else:
        out_w, out_h = TARGET_WIDTH, height * TARGET_WIDTH / width
    return max(2, 2 * round(out_w / 2)), max(2, 2 * round(out_h / 2))


def pane_frames(path: Path, pane: tuple[int, int, int, int], scale: str):
    """Yield each frame of ``pane`` of ``path`` at ``scale`` as a float32 luma array."""
    ffmpeg = shutil.which('ffmpeg')
    if not ffmpeg:
        raise RuntimeError('ffmpeg must be on PATH to measure restart steps')
    x, y, w, h = pane
    out_w, out_h = scaled_size(scale, w, h)
    size = out_w * out_h
    chain = f'crop={w}:{h}:{x}:{y}:exact=1,scale={out_w}:{out_h}:flags=area,format=gray'
    with tempfile.TemporaryFile() as log:
        process = subprocess.Popen([ffmpeg, '-v', 'error', '-noautorotate', '-i', str(path), '-map', '0:v:0',
                                    '-vf', chain, '-fps_mode', 'passthrough', '-f', 'rawvideo', '-pix_fmt', 'gray', '-'],
                                   stdout=subprocess.PIPE, stderr=log)
        try:
            while True:
                data = process.stdout.read(size)
                if len(data) < size:
                    break
                yield np.frombuffer(data, dtype=np.uint8).reshape(out_h, out_w).astype(np.float32)
        finally:
            process.stdout.close()
            status = process.wait()
            log.seek(0)
            error = log.read().decode(errors='replace')
        if status != 0:
            raise RuntimeError(f'ffmpeg could not decode {path.name}: {error.strip()[-300:]}')


def restart_report(frames) -> dict:
    """Restart step and largest ordinary step of an iterable of equally sized luma frames.

    ``largest_frame`` is the later frame of the pair behind the largest ordinary step. ``ratio`` is None when
    the largest ordinary step is zero (a still clip).
    """
    first = previous = None
    steps: list[float] = []
    count = 0
    for frame in frames:
        if previous is None:
            first = frame
        else:
            steps.append(float(np.abs(frame - previous).mean()))
        previous = frame
        count += 1
    if count < 2:
        raise RuntimeError('the clip has fewer than two frames')
    restart = float(np.abs(first - previous).mean())
    largest = max(steps)
    ratio = restart / largest if largest > 0 else None
    return dict(frames=count, restart=restart, largest=largest, largest_frame=steps.index(largest) + 1,
                ratio=ratio, hardest=restart > largest)


def measure(path: Path, panes: list[tuple[int, int, int, int]] | None = None) -> list[dict]:
    """One entry per pane and scale: ``pane`` (index), ``box``, ``scale`` and the :func:`restart_report` fields."""
    width, height = dimensions(path)
    boxes = panes or [(0, 0, width, height)]
    for x, y, w, h in boxes:
        if x + w > width or y + h > height:
            raise ValueError(f'--pane {x},{y},{w},{h} is outside the {width}x{height} picture')
    rows = []
    for index, box in enumerate(boxes):
        for scale in SCALES:
            rows.append(dict(pane=index, box=box, scale=scale, **restart_report(pane_frames(path, box, scale))))
    return rows


def format_row(row: dict) -> str:
    x, y, w, h = row['box']
    ratio = 'n/a' if row['ratio'] is None else f"{row['ratio']:.2f}"
    return (f"pane {row['pane']} ({x},{y},{w},{h}) {row['scale']}: restart step {row['restart']:.2f} levels; "
            f"largest ordinary step {row['largest']:.2f} at frame {row['largest_frame']}; ratio {ratio}; "
            f"{'restart is the hardest step' if row['hardest'] else 'restart is not the hardest step'}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog='python3 -m tools.publishing.restart_step_scales',
        description='Print each pane\'s restart step and largest ordinary step in luma levels, with their ratio, '
                    f'at half scale and at {TARGET_WIDTH} px wide. Reports numbers; it does not fail on them.')
    parser.add_argument('clip', help='clip to measure')
    parser.add_argument('--pane', action='append', default=[], metavar='x,y,w,h',
                        help='a pane in source pixels (repeatable); default: the whole picture')
    args = parser.parse_args(argv)
    try:
        panes = []
        for text in args.pane:
            try:
                panes.append(parse_box(text))
            except ValueError as error:
                raise ValueError(str(error).replace('--box', '--pane')) from None
        rows = measure(Path(args.clip), panes)
    except (RuntimeError, ValueError) as error:
        print(f'error: {error}', file=sys.stderr)
        return 2
    for row in rows:
        print(format_row(row))
    for scale in SCALES:
        chosen = [row for row in rows if row['scale'] == scale]
        print(f"{scale}: {sum(row['hardest'] for row in chosen)} of {len(chosen)} panes step hardest at the restart")
    return 0


if __name__ == '__main__':
    sys.exit(main())
