"""Check exported clips for missing or silent sound: ffprobe, ``volumedetect`` and ``silencedetect``.

Each given clip must carry an audio stream, measure a mean volume above -50 dB and a max volume above
-30 dB, and hold no silent stretch (``silencedetect`` n=-50dB:d=1) of 1 s or more; a silence that runs
to the end of the file counts. ``--allow-silent NAME`` (repeatable; matches the clip's path or file
name) exempts versions that truly have no audio. One line per clip; exits 1 on any failure.

    python3 -m tools.publishing.check_sound clip.mp4 other.mp4
    python3 -m tools.publishing.check_sound --allow-silent quiet.mp4 quiet.mp4 clip.mp4

Requires FFmpeg and ffprobe on PATH.
"""
from __future__ import annotations

import argparse
import re
import shutil
import subprocess
import sys
from pathlib import Path

NOISE = '-50dB'
MIN_SILENCE = 1.0
MIN_MEAN_DB = -50.0
MIN_MAX_DB = -30.0
TOLERANCE = 1e-6

_MEAN = re.compile(r'mean_volume:\s*(-?[0-9.]+|-?inf) dB')
_MAX = re.compile(r'max_volume:\s*(-?[0-9.]+|-?inf) dB')
_START = re.compile(r'silence_start:\s*(-?[0-9.]+)')
_DURATION = re.compile(r'silence_duration:\s*([0-9.]+)')
_LENGTH = re.compile(r'Duration:\s*(\d+):(\d+):([0-9.]+)')


def _db(match: re.Match | None) -> float:
    """A volumedetect figure in dB; a missing line (no samples) counts as silence."""
    return float(match[1]) if match else float('-inf')


def volumes(report: str) -> tuple[float, float]:
    """``(mean_volume, max_volume)`` in dB from an ffmpeg ``volumedetect`` report."""
    return _db(_MEAN.search(report)), _db(_MAX.search(report))


def longest_silence(report: str, length: float | None = None) -> float:
    """The longest silent stretch in a ``silencedetect`` report, in seconds.

    A silence with no end runs to ``length``; when not given, the report's ``Duration`` is used.
    """
    found = _LENGTH.search(report) if length is None else None
    if found:
        length = int(found[1]) * 3600 + int(found[2]) * 60 + float(found[3])
    longest, open_at = 0.0, None
    for line in report.splitlines():
        start, duration = _START.search(line), _DURATION.search(line)
        if start:
            open_at = float(start[1])
        elif duration:
            longest = max(longest, float(duration[1]))
            open_at = None
    if open_at is not None and length is not None:
        longest = max(longest, length - open_at)
    return longest


def has_audio(path: Path) -> bool:
    """Whether ffprobe finds an audio stream in ``path``."""
    probe = shutil.which('ffprobe')
    if not probe:
        raise RuntimeError('ffprobe must be on PATH to check that clips carry sound')
    done = subprocess.run([probe, '-v', 'error', '-select_streams', 'a', '-show_entries',
                           'stream=codec_type', '-of', 'csv=p=0', str(path)],
                          capture_output=True, text=True)
    if done.returncode != 0:
        raise RuntimeError(f'ffprobe could not read {path.name}')
    return 'audio' in done.stdout


def video_length(path: Path) -> float | None:
    """The first video stream's duration (else the container's) in seconds, or None when unknown."""
    probe = shutil.which('ffprobe')
    if not probe:
        raise RuntimeError('ffprobe must be on PATH to check that clips carry sound')
    for select, entry in (('v:0', 'stream=duration'), (None, 'format=duration')):
        cmd = [probe, '-v', 'error', *(['-select_streams', select] if select else []),
               '-show_entries', entry, '-of', 'csv=p=0', str(path)]
        done = subprocess.run(cmd, capture_output=True, text=True)
        try:
            return float(done.stdout.split()[0])
        except (IndexError, ValueError):
            continue
    return None


def measure(path: Path, ffmpeg: str | None = None) -> dict:
    """Measure ``path``: ``audio`` (bool), ``mean`` and ``max`` dB, ``silence`` (longest stretch, s)."""
    ffmpeg = ffmpeg or shutil.which('ffmpeg')
    if not ffmpeg:
        raise RuntimeError('ffmpeg must be on PATH to check that clips carry sound')
    if not has_audio(path):
        return dict(audio=False, mean=float('-inf'), max=float('-inf'), silence=0.0)
    # Pad the soundtrack with silence to the video's end so audio that stops early counts as silent.
    length = video_length(path)
    pad = f',apad=whole_dur={length:.3f}' if length else ''
    done = subprocess.run([ffmpeg, '-hide_banner', '-v', 'info', '-i', str(path), '-map', '0:a:0',
                           '-af', f'volumedetect{pad},silencedetect=n={NOISE}:d={MIN_SILENCE:g}',
                           '-f', 'null', '-'], capture_output=True, text=True)
    if done.returncode != 0:
        raise RuntimeError(f'ffmpeg sound check failed on {path.name} with exit status {done.returncode}:\n'
                           + '\n'.join(done.stderr.strip().splitlines()[-12:]))
    mean, peak = volumes(done.stderr)
    return dict(audio=True, mean=mean, max=peak, silence=longest_silence(done.stderr))


def problems(result: dict) -> list[str]:
    """The reasons a measurement fails, empty when the clip passes."""
    if not result['audio']:
        return ['no audio stream']
    found = []
    if not result['mean'] > MIN_MEAN_DB:
        found.append(f"mean volume {result['mean']:.1f} dB is not above {MIN_MEAN_DB:g} dB")
    if not result['max'] > MIN_MAX_DB:
        found.append(f"max volume {result['max']:.1f} dB is not above {MIN_MAX_DB:g} dB")
    if result['silence'] >= MIN_SILENCE - TOLERANCE:
        found.append(f"silent for {result['silence']:.2f} s (>= {MIN_SILENCE:g} s)")
    return found


def check_sound(path: Path, ffmpeg: str | None = None) -> list[str]:
    """The reasons ``path`` fails the sound check (empty when it passes)."""
    return problems(measure(path, ffmpeg))


def resolve_silent_exemptions(inputs: list[str], selectors: list[str],
                              matchable_of) -> dict[str, str] | None:
    """Map each input to the selector that exempts it from the sound check.

    A selector matches an input by exact path or by file name. When a basename
    selector matches more than one distinct input it is refused up front: the
    diagnostic names the selector and lists the inputs it matched, and None is
    returned so the caller fails before checking anything. Path-based exemptions
    and an unambiguous basename convenience are kept.
    """
    exempted: dict[str, str] = {}
    # A repeated input path counts once: the same clip listed twice is not ambiguity.
    inputs = list(dict.fromkeys(inputs))
    for selector in selectors:
        matched = [item for item in inputs if selector in matchable_of(item)]
        if len(matched) > 1:
            print(f'--allow-silent {selector} matches more than one input: '
                  + ', '.join(str(item) for item in matched), file=sys.stderr)
            print('exempt a basename only when it names a single clip; '
                  'name each clip by its full path instead', file=sys.stderr)
            return None
        for item in matched:
            exempted[item] = selector
    return exempted


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog='python3 -m tools.publishing.check_sound',
        description='Refuse clips with no audio stream, a near-silent mix, or a silent stretch '
                    f'of {MIN_SILENCE:g} s or more.')
    parser.add_argument('--allow-silent', metavar='NAME', action='append', default=[],
                        help='a clip (path or file name) that truly has no audio; '
                             'a basename that names more than one clip is refused; repeatable')
    parser.add_argument('clips', nargs='+', help='clips to check')
    args = parser.parse_args(argv)
    exempt = resolve_silent_exemptions(args.clips, args.allow_silent,
                                       lambda clip: [clip, Path(clip).name])
    if exempt is None:
        return 1
    failed = 0
    for clip in args.clips:
        if clip in exempt:
            print(f'{clip}: silent allowed')
            continue
        try:
            result = measure(Path(clip))
        except RuntimeError as error:
            failed += 1
            print(f'{clip}: FAIL {error}'.splitlines()[0])
            continue
        found = problems(result)
        if found:
            failed += 1
            print(f'{clip}: FAIL ' + '; '.join(found))
        else:
            print(f"{clip}: mean {result['mean']:.1f} dB, max {result['max']:.1f} dB, "
                  f"longest silence {result['silence']:.2f} s")
    if failed:
        print(f'FAIL: {failed} of {len(args.clips)} clips have missing or silent sound', file=sys.stderr)
        return 1
    print('All clear: every clip carries sound')
    return 0


if __name__ == '__main__':
    sys.exit(main())
