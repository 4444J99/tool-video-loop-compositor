#!/usr/bin/env python3
"""Screen a folder of clips for still-camera, forward-loop sources that carry sound.

Season repairs need source clips whose picture neither snaps at the loop restart nor jumps in the middle, and
whose sound survives. For every video file directly in FOLDER this runs ``restart_shift`` and
``interior_step_check``, notes whether the clip has an audio stream, and writes one row per clip:
path, duration (s), has sound, restart shift (px), worst interior step (gray levels), verdict.

Verdicts, in the order they are decided:

* ``error``: the clip could not be probed or decoded (the row carries the message, nothing else stops);
* ``snaps``: the picture moves over ``restart_shift.LIMIT_PX`` and more than any ordinary frame at the restart;
* ``cut``: a step in the middle of the loop is over the interior-step limit;
* ``silent``: the picture is fine but there is no audio stream;
* ``usable``: still-camera, forward-loop and with sound.

Rows are ordered usable first, then silent, cut, snaps, error, each group by path. One ffmpeg child runs at a
time. Writes ``PREFIX.tsv`` and ``PREFIX.json`` (default ``screen_clips`` in the current folder) and prints
the table. Exit 0 once written, 2 when FOLDER is not a folder.

    python3 -m tools.publishing.screen_clips FOLDER [--out PREFIX]
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
from pathlib import Path

from tools.publishing import interior_step_check, restart_shift
from tools.publishing.clip_sound import SoundError, has_audio

VIDEO_SUFFIXES = frozenset({'.mp4', '.m4v', '.mov', '.mkv', '.webm', '.avi'})
ORDER = ('usable', 'silent', 'cut', 'snaps', 'error')
COLUMNS = ('path', 'duration_s', 'has_sound', 'restart_shift_px', 'worst_interior_step', 'verdict')


def duration(path: Path) -> float:
    """Container length in seconds."""
    probe = shutil.which('ffprobe')
    if not probe:
        raise RuntimeError('ffprobe must be on PATH to read the clip length')
    done = subprocess.run([probe, '-v', 'error', '-show_entries', 'format=duration', '-of', 'default=nw=1:nk=1',
                           str(path)], capture_output=True, text=True)
    try:
        return float(done.stdout.strip().splitlines()[0])
    except (IndexError, ValueError):
        raise RuntimeError(f'ffprobe could not read the length of {path.name}') from None


def screen(path: Path) -> dict:
    """One row for ``path``; a clip that cannot be probed becomes an ``error`` row."""
    row = dict(path=str(path), duration_s=None, has_sound=None, restart_shift_px=None, worst_interior_step=None,
               verdict='error', error=None)
    try:
        row['duration_s'] = round(duration(path), 3)
        row['has_sound'] = has_audio(path)
        shift = restart_shift.measure(path)
        row['restart_shift_px'] = round(shift['restart'], 2)
        step = interior_step_check.analyse(interior_step_check.steps(path))
        row['worst_interior_step'] = round(step['largest'], 2)
    except (RuntimeError, ValueError, OSError, SoundError) as error:
        row['error'] = str(error) or type(error).__name__
        return row
    if restart_shift.snaps(shift):
        row['verdict'] = 'snaps'
    elif step['over'] or step['periodic']:
        row['verdict'] = 'cut'
    elif not row['has_sound']:
        row['verdict'] = 'silent'
    else:
        row['verdict'] = 'usable'
    return row


def screen_folder(folder: Path) -> list[dict]:
    """Rows for every video file directly in ``folder``, usable clips first."""
    clips = sorted(path for path in Path(folder).resolve().iterdir()
                   if path.is_file() and path.suffix.lower() in VIDEO_SUFFIXES)
    rows = [screen(path) for path in clips]
    rows.sort(key=lambda row: (ORDER.index(row['verdict']), row['path']))
    return rows


def _cell(value) -> str:
    if value is None:
        return ''
    if isinstance(value, bool):
        return 'yes' if value else 'no'
    return str(value).replace('\t', ' ').replace('\n', ' ').replace('\r', ' ')


def to_tsv(rows: list[dict]) -> str:
    lines = ['\t'.join((*COLUMNS, 'error'))]
    lines += ['\t'.join(_cell(row[column]) for column in (*COLUMNS, 'error')) for row in rows]
    return '\n'.join(lines) + '\n'


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog='python3 -m tools.publishing.screen_clips',
        description='Screen a folder of clips for still-camera, forward-loop sources with sound; '
                    'write PREFIX.tsv and PREFIX.json with usable clips first.')
    parser.add_argument('folder', help='folder of video clips (not searched recursively)')
    parser.add_argument('--out', default='screen_clips', metavar='PREFIX',
                        help='write PREFIX.tsv and PREFIX.json (default: screen_clips)')
    args = parser.parse_args(argv)
    folder = Path(args.folder)
    if not folder.is_dir():
        print(f'error: {folder} is not a folder', file=sys.stderr)
        return 2
    rows = screen_folder(folder)
    prefix = Path(args.out)
    tsv = to_tsv(rows)
    prefix.with_name(prefix.name + '.tsv').write_text(tsv, encoding='utf-8')
    prefix.with_name(prefix.name + '.json').write_text(json.dumps(rows, indent=2) + '\n', encoding='utf-8')
    sys.stdout.write(tsv)
    return 0


if __name__ == '__main__':
    sys.exit(main())
