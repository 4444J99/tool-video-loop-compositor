"""Check exported clips for long nearly-motion stretches: ffmpeg ``freezedetect`` with joins.

Each given clip is probed with ``ffmpeg -vf freezedetect=n=-50dB:d=0.24``. Holds separated by 0.085 s
or less join into one stretch, a hold that runs to the end of the file counts, and an optional
``--crop W:H:X:Y`` removes interface chrome (timers, buttons) before measuring so it cannot hide
still footage. Prints each clip's longest joined stretch and exits 1 when any stretch is 1 s or more.

    python3 -m tools.publishing.check_motion clip.mp4
    python3 -m tools.publishing.check_motion --crop 160:120:0:0 clip.mp4

Requires FFmpeg on PATH.
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

NOISE = '-50dB'
MIN_FREEZE = 0.24
JOIN_GAP = 0.085
FAIL_AT = 1.0
TOLERANCE = 1e-6  # timestamp float error: a freeze of exactly FAIL_AT must still fail

_START = re.compile(r'freeze_start:\s*(-?[0-9.]+)')
_DURATION = re.compile(r'freeze_duration:\s*([0-9.]+)')
_LENGTH = re.compile(r'Duration:\s*(\d+):(\d+):([0-9.]+)')


def freezes(report: str, length: float | None = None) -> list[tuple[float, float]]:
    """The ``(start, end)`` of each freeze in an ffmpeg ``freezedetect`` report.

    A freeze with no duration runs to ``length`` (the video stream's end); when not given, the
    report's container ``Duration`` is used.
    """
    found = _LENGTH.search(report) if length is None else None
    if found:
        length = int(found[1]) * 3600 + int(found[2]) * 60 + float(found[3])
    runs, open_at = [], None
    for line in report.splitlines():
        start, duration = _START.search(line), _DURATION.search(line)
        if start:
            open_at = float(start[1])
        elif duration and open_at is not None:
            runs.append((open_at, open_at + float(duration[1])))
            open_at = None
    if open_at is not None and length is not None:
        runs.append((open_at, max(open_at, length)))
    return runs


def joins(runs: list[tuple[float, float]], gap: float = JOIN_GAP) -> list[tuple[float, float]]:
    """Merge freeze runs whose gaps are ``gap`` seconds or less into stretches."""
    stretched: list[tuple[float, float]] = []
    for start, end in sorted(runs):
        if stretched and start - stretched[-1][1] <= gap + TOLERANCE:
            stretched[-1] = (stretched[-1][0], max(stretched[-1][1], end))
        else:
            stretched.append((start, end))
    return stretched


def longest_stretch(report: str, gap: float = JOIN_GAP, length: float | None = None) -> float:
    """The longest joined freeze stretch in a ``freezedetect`` report, in seconds."""
    return max((end - start for start, end in joins(freezes(report, length), gap)), default=0.0)


def video_end(path: Path) -> float:
    """The end of the first video stream's last frame, in the timestamp origin ``freezedetect`` reports.

    Read from the video packets themselves, so a longer audio track (or a container whose video
    stream has no ``duration``) cannot extend it; the container start time is subtracted because
    ffmpeg shifts input timestamps by it.
    """
    probe = shutil.which('ffprobe')
    if not probe:
        raise RuntimeError('ffprobe must be on PATH to check that clips keep moving')
    done = subprocess.run([probe, '-v', 'error', '-select_streams', 'v:0',
                           '-show_entries', 'packet=pts_time,duration_time:format=start_time',
                           '-of', 'json', str(path)], capture_output=True, text=True)
    if done.returncode != 0:
        raise RuntimeError(f'ffprobe could not read the video of {path.name}')
    data = json.loads(done.stdout)
    ends = []
    for packet in data.get('packets', []):
        try:
            ends.append(float(packet['pts_time']) + float(packet.get('duration_time') or 0))
        except (KeyError, ValueError):
            continue
    if not ends:
        raise RuntimeError(f'ffprobe found no video frames in {path.name}')
    try:
        begin = float(data.get('format', {}).get('start_time') or 0)
    except ValueError:
        begin = 0.0
    return max(ends) - begin


def check_motion(path: Path, crop: str | None = None, ffmpeg: str | None = None) -> float:
    """Return the longest joined nearly-motion stretch of ``path`` in seconds.

    ``crop`` is an ffmpeg ``W:H:X:Y`` crop applied before ``freezedetect`` so interface
    chrome (timers, buttons) cannot hide still footage. Raises ``RuntimeError`` when ffmpeg
    is missing or the probe fails.
    """
    ffmpeg = ffmpeg or shutil.which('ffmpeg')
    if not ffmpeg:
        raise RuntimeError('ffmpeg must be on PATH to check that clips keep moving')
    filter_graph = (f'crop={crop},freezedetect=n={NOISE}:d={MIN_FREEZE:g}'
                    if crop else f'freezedetect=n={NOISE}:d={MIN_FREEZE:g}')
    done = subprocess.run([ffmpeg, '-hide_banner', '-v', 'info', '-i', str(path), '-map', '0:v:0',
                           '-vf', filter_graph, '-f', 'null', '-'],
                          capture_output=True, text=True)
    if done.returncode != 0:
        raise RuntimeError(f'ffmpeg freezedetect failed on {path.name} with exit status {done.returncode}:\n'
                           + '\n'.join(done.stderr.strip().splitlines()[-12:]))
    return longest_stretch(done.stderr, length=video_end(path))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog='python3 -m tools.publishing.check_motion',
        description='Report each clip\'s longest nearly-motion stretch and refuse stretches '
                    f'of {FAIL_AT:g} s or more.')
    parser.add_argument('--crop', metavar='W:H:X:Y',
                        help='crop to W:H:X:Y before measuring (excludes interface chrome)')
    parser.add_argument('clips', nargs='+', help='clips to check')
    args = parser.parse_args(argv)
    worst = 0.0
    worst_name = ''
    for clip in args.clips:
        stretch = check_motion(Path(clip), args.crop)
        print(f'{clip}: longest still stretch {stretch:.2f} s')
        if stretch > worst:
            worst, worst_name = stretch, clip
    if worst >= FAIL_AT - TOLERANCE:
        print(f'FAIL: {worst_name} holds nearly motionless for {worst:.2f} s '
              f'(>= {FAIL_AT:g} s)', file=sys.stderr)
        return 1
    print(f'All clear: longest still stretch {worst:.2f} s')
    return 0


if __name__ == '__main__':
    sys.exit(main())
