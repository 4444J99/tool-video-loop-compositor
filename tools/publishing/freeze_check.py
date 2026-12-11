"""Refuse a recorded clip that holds a still picture: ffmpeg ``freezedetect`` over the encoded file.

A freeze is a run of at least ``MIN_FREEZE`` seconds with no change above ``NOISE``. The check sums the frozen
seconds, counting a freeze that runs to the end of the clip (a ``freeze_start`` with no duration), and refuses a
clip with more than ``MAX_FROZEN`` of them.
"""
from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

NOISE = '-50dB'
MIN_FREEZE = 1.0
MAX_FROZEN = 1.0

_START = re.compile(r'freeze_start:\s*(-?[0-9.]+)')
_DURATION = re.compile(r'freeze_duration:\s*([0-9.]+)')
_LENGTH = re.compile(r'Duration:\s*(\d+):(\d+):([0-9.]+)')


def frozen_seconds(report: str) -> float:
    """Total frozen seconds in an ffmpeg ``freezedetect`` report (its stderr at info level)."""
    length = None
    found = _LENGTH.search(report)
    if found:
        length = int(found[1]) * 3600 + int(found[2]) * 60 + float(found[3])
    total, open_at = 0.0, None
    for line in report.splitlines():
        start, duration = _START.search(line), _DURATION.search(line)
        if start:
            open_at = float(start[1])
        elif duration:
            total += float(duration[1])
            open_at = None
    if open_at is not None and length is not None:
        total += max(0.0, length - open_at)
    return total


def check_moving(path: Path, error, ffmpeg: str | None = None) -> None:
    """Raise ``error`` (an exception class) when more than ``MAX_FROZEN`` seconds of ``path`` are frozen."""
    ffmpeg = ffmpeg or shutil.which('ffmpeg')
    if not ffmpeg:
        raise error('ffmpeg must be on PATH to check that the clips move')
    done = subprocess.run([ffmpeg, '-hide_banner', '-v', 'info', '-i', str(path), '-map', '0:v:0',
                           '-vf', f'freezedetect=n={NOISE}:d={MIN_FREEZE:g}', '-f', 'null', '-'],
                          capture_output=True, text=True)
    if done.returncode != 0:
        raise error(f'ffmpeg freezedetect failed on {path.name} with exit status {done.returncode}:\n'
                    + '\n'.join(done.stderr.strip().splitlines()[-12:]))
    frozen = frozen_seconds(done.stderr)
    if frozen > MAX_FROZEN:
        raise error(f'{path.name} holds a still picture for {frozen:.1f} s (more than {MAX_FROZEN:g} s); '
                    'the page did not move')
