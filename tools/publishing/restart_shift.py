#!/usr/bin/env python3
"""Measure the picture shift at a loop restart against the largest shift between ordinary frames.

A brightness difference cannot tell a restart that snaps from a hand-held clip that is simply busy: in
measured examples the picture moved 39 to 53 px (of 480) at the restart while staying under
``max(3, 4 x median step)``. This estimates the global translation between two frames by phase
correlation (numpy only, on the clip's own gray pixels) and compares

* the restart: the shift from the last frame to the first, and
* the largest shift between two consecutive frames,

both in source pixels. The clip fails (exit 1) when the restart shift is over ``LIMIT_PX`` (4 px) and
also over the largest consecutive shift. Both numbers are always printed. Flames, smoke and other
textures without a rigid translation can mislead phase correlation, so read the numbers.

    python3 -m tools.publishing.restart_shift CLIP.mp4
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np

LIMIT_PX = 4.0


def dimensions(path: Path) -> tuple[int, int]:
    """Width and height of the first video stream."""
    probe = shutil.which('ffprobe')
    if not probe:
        raise RuntimeError('ffprobe must be on PATH to measure the restart shift')
    done = subprocess.run([probe, '-v', 'error', '-select_streams', 'v:0', '-show_entries',
                           'stream=width,height', '-of', 'json', str(path)], capture_output=True, text=True)
    streams = json.loads(done.stdout or '{}').get('streams') if done.returncode == 0 else None
    if not streams:
        raise RuntimeError(f'ffprobe could not read the video of {path.name}')
    return int(streams[0]['width']), int(streams[0]['height'])


def gray_frames(path: Path):
    """Yield each frame of ``path`` as a float32 gray array at source size."""
    ffmpeg = shutil.which('ffmpeg')
    if not ffmpeg:
        raise RuntimeError('ffmpeg must be on PATH to measure the restart shift')
    width, height = dimensions(path)
    size = width * height
    # -noautorotate keeps the decoded frames at the coded size that ffprobe reports, whatever the display rotation.
    # Diagnostics go to a file, so a damaged clip cannot fill a pipe and stall the frame loop.
    with tempfile.TemporaryFile() as log:
        process = subprocess.Popen([ffmpeg, '-v', 'error', '-noautorotate', '-i', str(path), '-map', '0:v:0', '-vf', 'format=gray',
                                    '-fps_mode', 'passthrough', '-f', 'rawvideo', '-pix_fmt', 'gray', '-'],
                                   stdout=subprocess.PIPE, stderr=log)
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


def _window(height: int, width: int) -> np.ndarray:
    return np.outer(np.hanning(height), np.hanning(width)).astype(np.float32)


def _subpixel(values: tuple[float, float, float]) -> float:
    left, centre, right = values
    denominator = left - 2 * centre + right
    return 0.0 if denominator == 0 else 0.5 * (left - right) / denominator


def translation(a: np.ndarray, b: np.ndarray, window: np.ndarray | None = None) -> tuple[float, float]:
    """The (dx, dy) in pixels by which the picture of ``a`` moved to give ``b`` (phase correlation)."""
    height, width = a.shape
    window = _window(height, width) if window is None else window
    fa = np.fft.fft2((a - a.mean()) * window)
    fb = np.fft.fft2((b - b.mean()) * window)
    cross = fb * np.conj(fa)
    cross /= np.maximum(np.abs(cross), 1e-9)
    surface = np.fft.ifft2(cross).real
    y, x = np.unravel_index(int(np.argmax(surface)), surface.shape)
    dy = y + _subpixel((surface[(y - 1) % height, x], surface[y, x], surface[(y + 1) % height, x]))
    dx = x + _subpixel((surface[y, (x - 1) % width], surface[y, x], surface[y, (x + 1) % width]))
    if dy > height / 2:
        dy -= height
    if dx > width / 2:
        dx -= width
    return float(dx), float(dy)


def measure(path: Path) -> dict:
    """Restart shift (last frame to first) and the largest consecutive shift, in source pixels."""
    first = previous = None
    window = None
    largest = 0.0
    count = 0
    for frame in gray_frames(path):
        if window is None:
            window = _window(*frame.shape)
        if previous is not None:
            dx, dy = translation(previous, frame, window)
            largest = max(largest, float(np.hypot(dx, dy)))
        else:
            first = frame
        previous = frame
        count += 1
    if count < 2:
        raise RuntimeError(f'{path.name} has fewer than two frames')
    dx, dy = translation(previous, first, window)
    return dict(frames=count, restart=float(np.hypot(dx, dy)), restart_dx=dx, restart_dy=dy, largest=largest)


def snaps(result: dict) -> bool:
    return result['restart'] > LIMIT_PX and result['restart'] > result['largest']


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog='python3 -m tools.publishing.restart_shift',
        description='Print the picture shift at the loop restart beside the largest consecutive-frame shift; '
                    f'exit 1 when the restart shift is over {LIMIT_PX:g} px and over the largest consecutive shift.')
    parser.add_argument('clip', help='clip to check')
    args = parser.parse_args(argv)
    try:
        result = measure(Path(args.clip))
    except RuntimeError as error:
        print(f'error: {error}', file=sys.stderr)
        return 2
    print(f"{args.clip}: restart shift {result['restart']:.2f} px (dx {result['restart_dx']:+.2f}, "
          f"dy {result['restart_dy']:+.2f}); largest consecutive shift {result['largest']:.2f} px "
          f"over {result['frames']} frames")
    if snaps(result):
        print(f"FAIL: the picture snaps {result['restart']:.2f} px at the restart "
              f"(> {LIMIT_PX:g} px and > the largest consecutive shift {result['largest']:.2f} px)", file=sys.stderr)
        return 1
    print('All clear: the restart moves the picture no more than ordinary frames do')
    return 0


if __name__ == '__main__':
    sys.exit(main())
