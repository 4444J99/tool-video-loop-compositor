"""Refuse a loop clip that jumps from its last frame back to its first.

Decodes an MP4 to small gray frames with FFmpeg and compares the step from the
last frame back to the first (the loop point) with the steps between
consecutive frames. The loop point fails when its step is over ``MAX_WRAP``
gray levels, over ``WRAP_VS_P95`` times the 95th percentile step and over
``WRAP_VS_MAX`` times the largest step: it jumps more than the clip's own
motion. Prints the numbers and exits 1 on a jump.

Not wired into any existing command; call it directly on a rendered clip.
"""
from __future__ import annotations

import math
import shutil
import subprocess
import sys
from pathlib import Path

FRAME_SIZE = (32, 32)
MAX_WRAP = 12.0       # gray levels: an outright jump at the loop point
WRAP_VS_P95 = 1.35    # versus the 95th percentile step
WRAP_VS_MAX = 1.25    # versus the largest step


def percentile(sorted_values: list[float], fraction: float) -> float:
    """Nearest-rank percentile of an already sorted non-empty list."""
    count = len(sorted_values)
    rank = math.ceil(fraction * count)  # 1-based
    return sorted_values[max(0, min(count - 1, rank - 1))]


def gray_frame_means(path: Path, ffmpeg: str | None = None) -> list[float]:
    """Decode ``path`` with FFmpeg and return the mean gray level of each frame.

    Frames are scaled to ``FRAME_SIZE`` and converted to gray, so every frame is
    ``FRAME_SIZE[0] * FRAME_SIZE[1]`` bytes in the range 0-255.
    """
    ffmpeg = ffmpeg or shutil.which('ffmpeg')
    if not ffmpeg:
        raise RuntimeError('ffmpeg must be on PATH to check a clip loop point')
    width, height = FRAME_SIZE
    done = subprocess.run(
        [ffmpeg, '-hide_banner', '-v', 'error', '-i', str(path),
         '-vf', f'scale={width}:{height},format=gray',
         '-f', 'rawvideo', '-pix_fmt', 'gray', '-'],
        capture_output=True)
    if done.returncode != 0:
        tail = '\n'.join(done.stderr.decode('utf-8', 'replace').strip().splitlines()[-12:])
        raise RuntimeError(f'ffmpeg failed to decode {path.name} with exit status {done.returncode}:\n{tail}')
    chunk = width * height
    raw = done.stdout
    return [sum(raw[offset:offset + chunk]) / chunk
            for offset in range(0, len(raw) - chunk + 1, chunk)]


def assess(wrap_step: float, steps: list[float]) -> bool:
    """True when the wrap step is a jump relative to the consecutive steps.

    All three conditions must hold: over ``MAX_WRAP`` gray levels, over
    ``WRAP_VS_P95`` times the 95th percentile step and over ``WRAP_VS_MAX``
    times the largest step.
    """
    if not steps:
        return False
    ordered = sorted(steps)
    p95 = percentile(ordered, 0.95)
    largest = ordered[-1]
    return (wrap_step > MAX_WRAP
            and wrap_step > WRAP_VS_P95 * p95
            and wrap_step > WRAP_VS_MAX * largest)


def check(path: Path, ffmpeg: str | None = None) -> bool:
    """Return True when ``path`` jumps from its last frame back to its first.

    Prints the wrap step, the 95th percentile step and the largest step.
    """
    means = gray_frame_means(path, ffmpeg)
    if len(means) < 2:
        print(f'wrap_check: {path.name} has {len(means)} decodable frame; need at least two to check the loop point')
        return True
    width, height = FRAME_SIZE
    steps = [abs(means[i] - means[i - 1]) for i in range(1, len(means))]
    wrap_step = abs(means[0] - means[-1])
    ordered = sorted(steps)
    p95 = percentile(ordered, 0.95)
    largest = ordered[-1]
    jumped = assess(wrap_step, steps)
    print(f'wrap_check: {path.name} ({len(means)} frames, {width}x{height} gray)')
    print(f'  last-to-first step: {wrap_step:.2f} gray levels')
    print(f'  95th percentile step: {p95:.2f}; largest step: {largest:.2f}')
    print(f'  limits: >{MAX_WRAP:g} gray levels, >{WRAP_VS_P95:g}x p95, >{WRAP_VS_MAX:g}x max')
    if jumped:
        print('  jump: the last frame to first frame step exceeds all three limits')
    else:
        print('  ok: the loop point fits the clip\'s own step range')
    return jumped


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    path = Path(argv[0]) if argv else None
    if not path or not path.is_file():
        print('usage: python3 -m tools.publishing.wrap_check CLIP.mp4', file=sys.stderr)
        return 2
    try:
        return 1 if check(path) else 0
    except RuntimeError as error:
        print(f'wrap_check: {error}', file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
