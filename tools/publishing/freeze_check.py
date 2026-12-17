"""Refuse a recorded clip that holds a still picture: ffmpeg ``freezedetect`` over the encoded file.

A freeze is a run of at least ``MIN_FREEZE`` seconds with no change above ``NOISE``. The check sums the frozen
seconds, counting a freeze that runs to the end of the clip (a ``freeze_start`` with no duration), and refuses a
clip with more than ``MAX_FROZEN`` of them.

As a command it checks each clip named, one line per clip, and exits 0 when every clip moves, 1 when a clip
holds a still picture or ffmpeg cannot read it, 2 when a path is missing or not a file:

    python3 -m tools.publishing.freeze_check clips/*.mp4
    python3 -m tools.publishing.freeze_check --json clips/*.mp4

``--json`` prints one JSON object instead (schema ``simvltanea.freeze-check/1``: ``checked_files``, ``pass`` and
``files`` sorted by name, each with ``file``, ``pass``, ``frozen_seconds``, ``max_frozen_seconds``, ``spans``
(``start``, ``end``, ``duration`` of every freeze) and, when ffmpeg failed, ``error``). Thresholds and exit
codes are the same as the text output.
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
MIN_FREEZE = 1.0
MAX_FROZEN = 1.0
SCHEMA = 'simvltanea.freeze-check/1'

_START = re.compile(r'freeze_start:\s*(-?[0-9.]+)')
_DURATION = re.compile(r'freeze_duration:\s*([0-9.]+)')
_LENGTH = re.compile(r'Duration:\s*(\d+):(\d+):([0-9.]+)')


def freezes(report: str) -> list[tuple[float, float]]:
    """The ``(start, end)`` of each freeze in an ffmpeg ``freezedetect`` report (its stderr at info level).

    A freeze with no duration runs to the end of the clip."""
    length = None
    found = _LENGTH.search(report)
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


def frozen_seconds(report: str, allowed: tuple[tuple[float, float], ...] = ()) -> float:
    """Total frozen seconds in the report, leaving out time inside the ``allowed`` ``(start, end)`` intervals."""
    total = 0.0
    for start, end in freezes(report):
        total += end - start
        for low, high in allowed:
            total -= max(0.0, min(end, high) - max(start, low))
    return total


def check_moving(path: Path, error, ffmpeg: str | None = None, allowed: tuple[tuple[float, float], ...] = ()) -> None:
    """Raise ``error`` (an exception class) when more than ``MAX_FROZEN`` seconds of ``path`` are frozen.

    ``allowed`` lists intervals where the clip is meant to stand still (a scripted pause)."""
    try:
        report = measure(path, ffmpeg)
    except RuntimeError as problem:
        raise error(str(problem)) from None
    frozen = frozen_seconds(report, allowed)
    if frozen > MAX_FROZEN:
        raise error(f'{path.name} holds a still picture for {frozen:.1f} s (more than {MAX_FROZEN:g} s); '
                    'the page did not move')


def measure(path: Path, ffmpeg: str | None = None) -> str:
    """The ffmpeg ``freezedetect`` report for ``path``; ``RuntimeError`` when ffmpeg is missing or fails."""
    ffmpeg = ffmpeg or shutil.which('ffmpeg')
    if not ffmpeg:
        raise RuntimeError('ffmpeg must be on PATH to check that the clips move')
    done = subprocess.run([ffmpeg, '-hide_banner', '-v', 'info', '-i', str(path), '-map', '0:v:0',
                           '-vf', f'freezedetect=n={NOISE}:d={MIN_FREEZE:g}', '-f', 'null', '-'],
                          capture_output=True, text=True)
    if done.returncode != 0:
        raise RuntimeError(f'ffmpeg freezedetect failed on {path.name} with exit status {done.returncode}:\n'
                           + '\n'.join(done.stderr.strip().splitlines()[-12:]))
    return done.stderr


def inspect(path: Path, measure=measure) -> dict:
    """One clip's result: ``file``, ``pass``, ``frozen_seconds``, ``max_frozen_seconds``, ``spans`` (+ ``error``)."""
    entry = dict(file=str(path), max_frozen_seconds=MAX_FROZEN)
    try:
        report = measure(path)
    except (RuntimeError, OSError) as error:
        entry.update({'pass': False, 'frozen_seconds': None, 'spans': [], 'error': str(error).splitlines()[0]})
        return entry
    spans = [dict(start=start, end=end, duration=end - start) for start, end in freezes(report)]
    frozen = frozen_seconds(report)
    entry.update({'pass': frozen <= MAX_FROZEN, 'frozen_seconds': frozen, 'spans': spans})
    return entry


def main(argv: list[str] | None = None, measure=measure) -> int:
    parser = argparse.ArgumentParser(
        prog='python3 -m tools.publishing.freeze_check',
        description='Refuse recorded clips that hold a still picture.')
    parser.add_argument('--json', action='store_true', help='print one JSON object instead of the text report')
    parser.add_argument('clips', nargs='+', help='clips to check')
    args = parser.parse_args(argv)
    missing = [clip for clip in args.clips if not Path(clip).is_file()]
    if missing:
        for clip in missing:
            print(f'{clip}: not a file', file=sys.stderr)
        return 2
    entries = sorted((inspect(Path(clip), measure) for clip in args.clips), key=lambda entry: entry['file'])
    passed = all(entry['pass'] for entry in entries)
    if args.json:
        print(json.dumps(dict(schema=SCHEMA, checked_files=len(entries), files=entries, **{'pass': passed}),
                         sort_keys=True))
        return 0 if passed else 1
    for entry in entries:
        if entry.get('error'):
            print(f"{entry['file']}: FAIL {entry['error']}")
        elif entry['pass']:
            print(f"{entry['file']}: moves ({entry['frozen_seconds']:.1f} s frozen)")
        else:
            print(f"{entry['file']}: FAIL holds a still picture for {entry['frozen_seconds']:.1f} s "
                  f'(more than {MAX_FROZEN:g} s)')
    if not passed:
        print(f"FAIL: {sum(not entry['pass'] for entry in entries)} of {len(entries)} clips did not pass", file=sys.stderr)
        return 1
    print('All clear: every clip moves')
    return 0


if __name__ == '__main__':
    sys.exit(main())
