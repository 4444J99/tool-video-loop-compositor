"""Refuse a loop clip that jumps from its last frame back to its first.

Decodes an MP4 to small gray frames with FFmpeg and compares the step from the
last frame back to the first (the loop point) with the steps between
consecutive frames. A step is the mean absolute per-pixel gray difference. The loop point fails when its step is over ``MAX_WRAP``
gray levels, over ``WRAP_VS_P95`` times the 95th percentile step and over
``WRAP_VS_MAX`` times the largest step: it jumps more than the clip's own
motion. Prints the numbers and exits 1 on a jump.

``--box x,y,w,h`` (whole source pixels, same format and validation as ``interior_step_check``) measures only
that rectangle, so a wrap that is invisible over the whole picture but obvious in one part of it (a car or a
wiper appearing on a road) is still caught. A box outside the picture exits 2.

Not wired into any existing command; call it directly on a rendered clip.
"""
from __future__ import annotations

import math
import shutil
import subprocess
import sys
from pathlib import Path

from tools.publishing.interior_step_check import parse_box, periodic_steps

FRAME_SIZE = (32, 32)
MAX_WRAP = 12.0       # gray levels: an outright jump at the loop point
WRAP_VS_P95 = 1.35    # versus the 95th percentile step
WRAP_VS_MAX = 1.25    # versus the largest step


def percentile(sorted_values: list[float], fraction: float) -> float:
    """Nearest-rank percentile of an already sorted non-empty list."""
    count = len(sorted_values)
    rank = math.ceil(fraction * count)  # 1-based
    return sorted_values[max(0, min(count - 1, rank - 1))]


def picture_size(path: Path) -> tuple[int, int]:
    """Width and height in pixels of the first video stream, from ffprobe."""
    ffprobe = shutil.which('ffprobe')
    if not ffprobe:
        raise RuntimeError('ffprobe must be on PATH to check a --box against the picture')
    done = subprocess.run(
        [ffprobe, '-v', 'error', '-select_streams', 'v:0', '-show_entries', 'stream=width,height',
         '-of', 'default=noprint_wrappers=1', str(path)],
        capture_output=True, text=True)
    try:
        fields = dict(line.split('=', 1) for line in done.stdout.split() if '=' in line)
        width, height = int(fields['width']), int(fields['height'])
    except (KeyError, ValueError):
        raise RuntimeError(f'ffprobe could not read the picture size of {path.name}') from None
    return width, height


def gray_frames(path: Path, ffmpeg: str | None = None,
                box: tuple[int, int, int, int] | None = None) -> list[bytes]:
    """Decode ``path`` with FFmpeg and return each frame's gray pixels.

    Frames (or, with ``box`` = x,y,w,h in source pixels, only that rectangle) are scaled to ``FRAME_SIZE``
    and converted to gray, so every frame is ``FRAME_SIZE[0] * FRAME_SIZE[1]`` bytes in the range 0-255.
    """
    ffmpeg = ffmpeg or shutil.which('ffmpeg')
    if not ffmpeg:
        raise RuntimeError('ffmpeg must be on PATH to check a clip loop point')
    width, height = FRAME_SIZE
    crop = ''
    if box is not None:
        x, y, w, h = box
        full_w, full_h = picture_size(path)
        if x + w > full_w or y + h > full_h:
            raise ValueError(f'--box {x},{y},{w},{h} is outside the {full_w}x{full_h} picture')
        crop = f'crop={w}:{h}:{x}:{y}:exact=1,'
    done = subprocess.run(
        [ffmpeg, '-hide_banner', '-v', 'error', '-noautorotate', '-i', str(path), '-map', '0:v:0',
         '-vf', f'{crop}scale={width}:{height},format=gray',
         '-f', 'rawvideo', '-pix_fmt', 'gray', '-'],
        capture_output=True)
    if done.returncode != 0:
        tail = '\n'.join(done.stderr.decode('utf-8', 'replace').strip().splitlines()[-12:])
        raise RuntimeError(f'ffmpeg failed to decode {path.name} with exit status {done.returncode}:\n{tail}')
    chunk = width * height
    raw = done.stdout
    return [raw[offset:offset + chunk]
            for offset in range(0, len(raw) - chunk + 1, chunk)]


def frame_step(first: bytes, second: bytes) -> float:
    """Mean absolute per-pixel gray difference between two frames.

    Compared pixel by pixel, so motion or a picture swap that leaves the frame's
    mean brightness unchanged still counts as a step.
    """
    return sum(abs(a - b) for a, b in zip(first, second)) / len(first)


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


def check(path: Path, ffmpeg: str | None = None,
          box: tuple[int, int, int, int] | None = None) -> bool:
    """Return True when ``path`` (or its ``box`` rectangle) jumps from its last frame back to its first.

    Prints the wrap step, the 95th percentile step and the largest step.
    """
    frames = gray_frames(path, ffmpeg, box)
    if len(frames) < 2:
        print(f'wrap_check: {path.name} has {len(frames)} decodable frame; need at least two to check the loop point')
        return True
    width, height = FRAME_SIZE
    steps = [frame_step(frames[i - 1], frames[i]) for i in range(1, len(frames))]
    wrap_step = frame_step(frames[-1], frames[0])
    # Steps that recur at a fixed period (one repeating defect each turn) are a
    # finding of their own, not the ceiling that a restart pop is measured
    # against: leave them out of the percentile and the maximum.
    recurring = {index for entry in periodic_steps(steps) for index in entry['indices']}
    ordinary = [value for index, value in enumerate(steps) if index not in recurring]
    ordered = sorted(ordinary)
    p95 = percentile(ordered, 0.95) if ordered else 0.0
    largest = ordered[-1] if ordered else 0.0
    jumped = assess(wrap_step, ordinary)
    where = f', box {",".join(str(v) for v in box)}' if box else ''
    print(f'wrap_check: {path.name} ({len(frames)} frames, {width}x{height} gray{where})')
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
    usage = 'usage: python3 -m tools.publishing.wrap_check CLIP.mp4 [--box x,y,w,h]'
    box_text = None
    if '--box' in argv:
        at = argv.index('--box')
        if at + 1 >= len(argv):
            print(usage, file=sys.stderr)
            return 2
        box_text = argv[at + 1]
        del argv[at:at + 2]
    path = Path(argv[0]) if len(argv) == 1 else None
    if not path or not path.is_file():
        print(usage, file=sys.stderr)
        return 2
    try:
        box = parse_box(box_text) if box_text is not None else None
        return 1 if check(path, box=box) else 0
    except ValueError as error:
        print(f'wrap_check: {error}', file=sys.stderr)
        return 2
    except RuntimeError as error:
        print(f'wrap_check: {error}', file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
