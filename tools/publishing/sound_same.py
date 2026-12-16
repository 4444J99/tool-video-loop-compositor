"""Say whether each changed post kept its sound between two season revisions.

    python3 -m tools.publishing.sound_same OLD NEW

Each folder holds ``posts/<slug>/post.mp4``. Every post found on both sides whose bytes differ has both
audio streams decoded to PCM (48 kHz stereo float through FFmpeg, fitted to the picture's playback length)
and compared sample for sample: any difference, however small, is reported ``different``. A post whose
bytes are identical is reported ``same`` without decoding, and posts found on only one side are listed as
``added`` or ``removed`` and not compared.

Exit 0 when every compared post's sound is the same, 1 when any differs, 2 on a missing folder or an
unreadable or undecodable file. ``--json`` prints one JSON object (schema ``simvltanea.sound-same/1``)
instead of the text report. Requires FFmpeg and ffprobe on PATH.
"""
from __future__ import annotations

import argparse
from array import array
import json
import shutil
import subprocess
import sys
from pathlib import Path

from tools.publishing import seam_sound_check
from tools.publishing.season_diff import sha256_file

SCHEMA = 'simvltanea.sound-same/1'
POST = 'post.mp4'


def post_paths(folder: Path) -> dict[str, Path]:
    """Map each ``posts/<slug>/post.mp4`` under ``folder`` to its slug."""
    posts = folder / 'posts'
    if not posts.is_dir():
        return {}
    return {path.parent.name: path for path in sorted(posts.glob(f'*/{POST}'))}


def has_audio(path: Path, ffprobe: str | None = None) -> bool:
    """True when ``path`` carries at least one audio stream."""
    ffprobe = ffprobe or shutil.which('ffprobe')
    if not ffprobe:
        raise RuntimeError('ffprobe must be on PATH to check post sound')
    done = subprocess.run(
        [ffprobe, '-v', 'error', '-select_streams', 'a:0', '-show_entries', 'stream=codec_type',
         '-of', 'csv=p=0', str(path)],
        capture_output=True, text=True, timeout=60,
    )
    if done.returncode != 0:
        tail = '\n'.join(done.stderr.strip().splitlines()[-12:])
        raise RuntimeError(f'ffprobe failed on {path.name} (exit {done.returncode}):\n{tail}')
    return done.stdout.strip() == 'audio'


def stream_start(path: Path, select: str, ffprobe: str | None = None) -> float:
    """Start time in seconds of stream ``select`` (``a:0`` or ``v:0``); 0 when it is not reported."""
    ffprobe = ffprobe or shutil.which('ffprobe')
    if not ffprobe:
        raise RuntimeError('ffprobe must be on PATH to check post sound')
    done = subprocess.run(
        [ffprobe, '-v', 'error', '-select_streams', select, '-show_entries', 'stream=start_time',
         '-of', 'csv=p=0', str(path)],
        capture_output=True, text=True, timeout=60,
    )
    if done.returncode != 0:
        tail = '\n'.join(done.stderr.strip().splitlines()[-12:])
        raise RuntimeError(f'ffprobe failed on {path.name} (exit {done.returncode}):\n{tail}')
    text = done.stdout.strip()
    try:
        return float(text) if text and text != 'N/A' else 0.0
    except ValueError:
        return 0.0


def audio_offset(path: Path, ffprobe: str | None = None) -> float:
    """Seconds the sound starts after the picture does (negative when it starts before).

    Measured against the file's own playback origin, so shifting every timestamp equally changes nothing.
    """
    return stream_start(path, 'a:0', ffprobe) - stream_start(path, 'v:0', ffprobe)


def decode_raw(path: Path, ffmpeg: str | None = None) -> tuple[array, array]:
    """The first audio stream as 48 kHz stereo float, not yet fitted to the picture."""
    ffmpeg = ffmpeg or shutil.which('ffmpeg')
    if not ffmpeg:
        raise RuntimeError('ffmpeg must be on PATH to check post sound')
    rate, channels = seam_sound_check.SAMPLE_RATE, seam_sound_check.CHANNELS
    done = subprocess.run(
        [ffmpeg, '-hide_banner', '-v', 'error', '-nostdin', '-threads', '2', '-i', str(path),
         '-map', '0:a:0', '-ac', str(channels), '-ar', str(rate), '-f', 'f32le', '-'],
        capture_output=True, timeout=120)
    if done.returncode != 0:
        tail = '\n'.join(done.stderr.decode('utf-8', 'replace').strip().splitlines()[-12:])
        raise RuntimeError(f'ffmpeg failed to decode {path.name} (exit {done.returncode}):\n{tail}')
    usable = len(done.stdout) - (len(done.stdout) % (4 * channels))
    samples = array('f')
    samples.frombytes(memoryview(done.stdout)[:usable])
    if sys.byteorder != 'little':
        samples.byteswap()
    return samples[0::2], samples[1::2]


def playback_pcm(path: Path, ffmpeg: str | None = None, ffprobe: str | None = None) -> tuple[array, array]:
    """The sound that plays inside the picture's span: leading silence for a late onset, pre-picture samples
    dropped for an early one, then padded or trimmed to the picture's length."""
    left, right = decode_raw(path, ffmpeg)
    shift = round(audio_offset(path, ffprobe) * seam_sound_check.SAMPLE_RATE)
    if shift > 0:
        pad = array('f', bytes(4 * shift))
        left, right = pad + left, pad + right
    elif shift < 0:
        left, right = left[-shift:], right[-shift:]
    length = seam_sound_check.video_length(path)
    if length and length > 0:
        left, right = seam_sound_check.fit_to_playback(left, right, length)
    return left, right


def sound_verdict(old: Path, new: Path, ffmpeg: str | None = None,
                  ffprobe: str | None = None) -> str:
    """``same`` or ``different`` for the decoded audio of two post files."""
    old_audio = has_audio(old, ffprobe)
    new_audio = has_audio(new, ffprobe)
    if old_audio != new_audio:
        return 'different'
    if not old_audio:
        return 'same'
    old_left, old_right = playback_pcm(old, ffmpeg, ffprobe)
    new_left, new_right = playback_pcm(new, ffmpeg, ffprobe)
    if len(old_left) != len(new_left) or old_left != new_left or old_right != new_right:
        return 'different'
    return 'same'


def compare(old_dir: Path, new_dir: Path, ffmpeg: str | None = None,
            ffprobe: str | None = None) -> tuple[list[dict], list[str]]:
    """Return ``(rows, errors)``: one row per slug in either revision, plus decode failures."""
    if not old_dir.is_dir():
        return [], [f'{old_dir}: folder is missing']
    if not new_dir.is_dir():
        return [], [f'{new_dir}: folder is missing']
    old_posts, new_posts = post_paths(old_dir), post_paths(new_dir)
    rows: list[dict] = []
    errors: list[str] = []
    for slug in sorted(old_posts.keys() | new_posts.keys()):
        if slug not in new_posts:
            rows.append({'slug': slug, 'status': 'removed'})
            continue
        if slug not in old_posts:
            rows.append({'slug': slug, 'status': 'added'})
            continue
        old_path, new_path = old_posts[slug], new_posts[slug]
        try:
            if sha256_file(old_path) == sha256_file(new_path):
                rows.append({'slug': slug, 'status': 'same', 'bytes': 'identical'})
                continue
            verdict = sound_verdict(old_path, new_path, ffmpeg, ffprobe)
        except (RuntimeError, ValueError, subprocess.SubprocessError, OSError) as error:
            errors.append(f'{slug}: {error}')
            rows.append({'slug': slug, 'status': 'error'})
            continue
        rows.append({'slug': slug, 'status': verdict, 'bytes': 'differ'})
    return rows, errors


def json_report(old_dir: Path, new_dir: Path, rows: list[dict], errors: list[str]) -> str:
    """The ``--json`` document: deterministic, rows sorted by slug."""
    compared = [row for row in rows if row['status'] in ('same', 'different')]
    return json.dumps(dict(
        schema=SCHEMA,
        old=str(old_dir),
        new=str(new_dir),
        posts=rows,
        compared=len(compared),
        different=sum(1 for row in compared if row['status'] == 'different'),
        errors=errors,
        **{'pass': not errors and all(row['status'] != 'different' for row in compared)},
    ), indent=2)


def format_row(row: dict) -> str:
    status = row['status']
    if status in ('same', 'different'):
        detail = 'sound same' if status == 'same' else 'SOUND DIFFERENT'
        if row.get('bytes') == 'identical':
            detail += ' (bytes identical)'
        return f"{row['slug']}: {detail}"
    if status == 'added':
        return f"{row['slug']}: only in new (added)"
    if status == 'removed':
        return f"{row['slug']}: only in old (removed)"
    return f"{row['slug']}: ERROR"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog='python3 -m tools.publishing.sound_same',
        description='Say whether each changed post kept its sound between two season revisions.')
    parser.add_argument('old', type=Path, help='season folder holding posts/<slug>/post.mp4')
    parser.add_argument('new', type=Path, help='second season folder to compare against')
    parser.add_argument('--json', action='store_true', help='print one JSON object instead of the text report')
    args = parser.parse_args(argv)
    rows, errors = compare(args.old, args.new)
    for error in errors:
        print(f'sound_same: {error}', file=sys.stderr)
    if not rows and errors:
        if args.json:
            print(json_report(args.old, args.new, rows, errors))
        return 2
    if args.json:
        print(json_report(args.old, args.new, rows, errors))
    else:
        for row in rows:
            print(format_row(row))
        compared = [row for row in rows if row['status'] in ('same', 'different')]
        different = sum(1 for row in compared if row['status'] == 'different')
        print(f'{len(compared)} posts compared, {different} with different sound')
    if errors:
        return 2
    return 1 if any(row['status'] == 'different' for row in rows) else 0


if __name__ == '__main__':
    sys.exit(main())
