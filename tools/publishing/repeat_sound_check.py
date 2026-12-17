"""Flag clips whose sound accent repeats on a fixed beat.

A loop with a short sound can be heard as a timed pattern when the same accent
lands four or more times in a clip. Looped steady rain or running water
correlates with itself just as strongly, so correlation alone cannot convict:
the clip fails only when the first-differenced 48 kHz mono audio also has an
accent that stands out (the loudest 20 ms RMS window at least 10 dB above the
median window) and lands at least four times in the clip at that lag.

For each lag in ``LAGS_SECONDS`` (1 s, 4/3 s, 2 s) the Pearson correlation of
the differenced signal with itself shifted by that lag is measured over the
overlapping samples. A lag fails when its correlation is 0.9 or more and the
accent peak is 10 dB or more. One line per lag with lag, correlation and peak
height; exits 1 on any failure.

    python3 -m tools.publishing.repeat_sound_check clip.mp4
    python3 -m tools.publishing.repeat_sound_check --json clip.mp4
    python3 -m tools.publishing.repeat_sound_check --season season-dir
    python3 -m tools.publishing.repeat_sound_check --season season-dir --json

With ``--season DIR`` every ``posts/NN-*/post.mp4`` under ``DIR`` (post folders
named ``NN-slug``) is decoded and checked. One line is printed per post with the
strongest repeat period and correlation, and the command exits 1 when any post
exceeds the threshold.

Requires FFmpeg on PATH.
"""

from __future__ import annotations

from array import array
import argparse
import json
import math
import re
from pathlib import Path
import shutil
import statistics
import subprocess
import sys
from typing import Any

POST_GLOB = 'posts/*/post.mp4'
POST_FOLDER = re.compile(r'^\d+-')

SCHEMA = 'simvltanea.repeat-sound/1'

SAMPLE_RATE = 48000
LAGS_SECONDS = (1.0, 4.0 / 3.0, 2.0)
CORRELATION_LIMIT = 0.9
WINDOW_SECONDS = 0.02
WINDOW_SAMPLES = round(WINDOW_SECONDS * SAMPLE_RATE)
WINDOW_HOP = WINDOW_SAMPLES // 2
PEAK_LIMIT_DB = 10.0
MIN_OVERLAP_SECONDS = 1.0
MIN_WINDOWS = 8
MIN_ACCENTS = 4
RMS_FLOOR = 1e-12


def decode_mono_float(path: Path, ffmpeg: str | None = None) -> array:
    """Decode ``path``'s first audio stream to 48 kHz mono float32 samples."""
    ffmpeg = ffmpeg or shutil.which('ffmpeg')
    if not ffmpeg:
        raise RuntimeError('ffmpeg must be on PATH to check repeated sound accents')
    done = subprocess.run(
        [ffmpeg, '-hide_banner', '-v', 'error', '-nostdin', '-threads', '2',
         '-i', str(path), '-map', '0:a:0', '-ac', '1', '-ar', str(SAMPLE_RATE),
         '-f', 'f32le', '-'],
        capture_output=True,
        timeout=120,
    )
    if done.returncode != 0:
        tail = '\n'.join(done.stderr.decode('utf-8', 'replace').strip().splitlines()[-12:])
        raise RuntimeError(f'ffmpeg failed to decode {path.name} (exit {done.returncode}):\n{tail}')
    raw = done.stdout
    usable = len(raw) - (len(raw) % 4)
    if usable < 2 * 4:
        raise RuntimeError(f'{path.name} has too few audio samples to check repeated accents')
    samples = array('f')
    samples.frombytes(memoryview(raw)[:usable])
    if sys.byteorder != 'little':
        samples.byteswap()
    return samples


def first_difference(samples: array) -> array:
    """The first difference of ``samples``: ``d[i] = s[i+1] - s[i]``."""
    return array('f', (samples[i + 1] - samples[i] for i in range(len(samples) - 1)))


def pearson_overlap(diff: array, lag: int) -> float | None:
    """Pearson correlation of ``diff`` with itself shifted by ``lag`` samples.

    Measured over the ``len(diff) - lag`` overlapping samples. Returns None when
    the overlap is under ``MIN_OVERLAP_SECONDS`` or either side has zero variance
    (a flat differenced signal carries no pattern to correlate).
    """
    n = len(diff) - lag
    if n < round(MIN_OVERLAP_SECONDS * SAMPLE_RATE):
        return None
    sa = sb = saa = sbb = sab = 0.0
    for i in range(n):
        x = diff[i]
        y = diff[i + lag]
        sa += x
        sb += y
        saa += x * x
        sbb += y * y
        sab += x * y
    cov = sab - sa * sb / n
    var_a = saa - sa * sa / n
    var_b = sbb - sb * sb / n
    if var_a <= 0.0 or var_b <= 0.0:
        return None
    return cov / math.sqrt(var_a * var_b)


def window_levels(diff: array) -> list[float]:
    """RMS of each 20 ms window, floored at ``RMS_FLOOR``; empty when too short to judge.

    Windows advance by half their length so an accent on a window edge still
    lands whole inside one.
    """
    n = len(diff)
    if n < MIN_WINDOWS * WINDOW_HOP + WINDOW_SAMPLES:
        return []
    prefix = [0.0] * (n + 1)
    total = 0.0
    for i, value in enumerate(diff):
        total += value * value
        prefix[i + 1] = total
    levels = []
    for start in range(0, n - WINDOW_SAMPLES + 1, WINDOW_HOP):
        energy = prefix[start + WINDOW_SAMPLES] - prefix[start]
        levels.append(math.sqrt(max(energy / WINDOW_SAMPLES, RMS_FLOOR ** 2)))
    return levels


def accent_peak_db(diff: array, levels: list[float] | None = None) -> float:
    """How far the loudest 20 ms RMS window stands above the median window, in dB.

    Returns 0.0 when there is too little signal to judge. A silent clip also
    reads 0.0 because every window sits on the floor, while clicks separated by
    digital silence stand far above it.
    """
    levels = window_levels(diff) if levels is None else levels
    if not levels:
        return 0.0
    return 20.0 * math.log10(max(levels) / statistics.median(levels))


def accent_count(peak_at: int, lag: int, length: int) -> int:
    """How many times an accent at sample ``peak_at`` lands in the clip when it repeats every ``lag``."""
    return peak_at // lag + (length - 1 - peak_at) // lag + 1


def analyze(diff: array) -> list[dict]:
    """One result per lag: correlation, accent peak, accent count and whether they convict."""
    levels = window_levels(diff)
    peak_db = accent_peak_db(diff, levels)
    accent = peak_db >= PEAK_LIMIT_DB
    peak_at = 0
    if levels:
        # The loudest sample, not the window's centre: an accent at a clip edge must stay inside the clip.
        start = levels.index(max(levels)) * WINDOW_HOP
        peak_at = max(range(start, start + WINDOW_SAMPLES), key=lambda i: abs(diff[i]))
    results = []
    for lag_seconds in LAGS_SECONDS:
        lag = round(lag_seconds * SAMPLE_RATE)
        correlation = pearson_overlap(diff, lag)
        count = accent_count(peak_at, lag, len(diff)) if accent else 0
        results.append({
            'lag': lag_seconds,
            'lag_samples': lag,
            'correlation': correlation,
            'peak_db': peak_db,
            'accent': accent,
            'count': count,
            'failed': (count >= MIN_ACCENTS and correlation is not None
                       and correlation >= CORRELATION_LIMIT),
        })
    return results


def format_line(result: dict) -> str:
    """One human-readable report line for a lag's correlation and accent peak."""
    corr = 'n/a' if result['correlation'] is None else f"{result['correlation']:.4f}"
    status = 'FAIL' if result['failed'] else 'OK'
    return (f"lag {result['lag']:.3f} s: correlation {corr}, "
            f"accent peak +{result['peak_db']:.1f} dB, {result['count']} accents  {status}")


def inspect(path: Path, ffmpeg: str | None = None) -> tuple[list[dict], bool]:
    """Decode ``path``, check every lag, return ``(results, failed)`` without printing."""
    samples = decode_mono_float(path, ffmpeg)
    results = analyze(first_difference(samples))
    return results, any(result['failed'] for result in results)


def season_posts(season: Path) -> list[Path]:
    """Every ``posts/NN-*/post.mp4`` under ``season``, sorted by post folder."""
    if not season.is_dir():
        raise RuntimeError(f'not a season folder: {season}')
    posts = [path for path in season.glob(POST_GLOB)
             if path.is_file() and POST_FOLDER.match(path.parent.name)]
    if not posts:
        raise RuntimeError(f'no posts/NN-*/post.mp4 under {season}')
    return sorted(posts)


def strongest_lag(results: list[dict]) -> dict | None:
    """The lag with the strongest correlation: a failing lag when any fails."""
    pool = [result for result in results if result['failed']] or results
    best: dict | None = None
    for result in pool:
        correlation = result['correlation']
        if correlation is None:
            continue
        if best is None or correlation > best['correlation']:
            best = result
    return best


def post_entry(season: Path, path: Path, results: list[dict] | None,
               failed: bool | None = None, error: str | None = None) -> dict[str, Any]:
    """One post's repeat-sound measurements for text or JSON output."""
    relative = path.relative_to(season)
    if results is None:
        return {'post': str(relative), 'pass': False, 'period_seconds': None,
                'correlation': None, 'error': error, 'lags': []}
    post_failed = any(result['failed'] for result in results) if failed is None else failed
    best = strongest_lag(results)
    return {
        'post': str(relative),
        'pass': not post_failed,
        'period_seconds': None if best is None else best['lag'],
        'correlation': None if best is None else round(best['correlation'], 4),
        'failed': post_failed,
        'lags': [lag_entry(result) for result in results],
    }


def season_line(entry: dict[str, Any]) -> str:
    """One text line: the post's strongest repeat period and correlation, or why it could not be measured."""
    if entry.get('error'):
        reason = str(entry['error']).strip().splitlines()[0]
        return f"{entry['post']}: ERROR {reason}  FAIL"
    period = 'n/a' if entry['period_seconds'] is None else f"{entry['period_seconds']:.3f} s"
    correlation = 'n/a' if entry['correlation'] is None else f"{entry['correlation']:.4f}"
    return f"{entry['post']}: period {period}, correlation {correlation}  " \
        f"{'FAIL' if not entry['pass'] else 'OK'}"


def season_report(season: Path, entries: list[dict[str, Any]]) -> dict[str, Any]:
    """One deterministic JSON object for ``--season --json`` output."""
    return {
        'schema': SCHEMA,
        'season': str(season),
        'checked_posts': len(entries),
        'pass': all(entry['pass'] for entry in entries),
        'posts': entries,
    }


def run_season(season: Path, json_mode: bool) -> int:
    """Check every ``posts/NN-*/post.mp4`` under ``season``.

    Prints one line per post (text) or one season report (JSON) and returns
    1 when any post exceeds the sound-repetition threshold, 0 when all pass,
    2 when the season folder cannot be read.
    """
    try:
        posts = season_posts(season)
    except (RuntimeError, ValueError) as error:
        print(f'repeat_sound_check: {error}', file=sys.stderr)
        return 2
    entries: list[dict[str, Any]] = []
    failed = 0
    for path in posts:
        try:
            results, _ = inspect(path)
        except (RuntimeError, ValueError) as error:
            entries.append(post_entry(season, path, None, error=str(error)))
            failed += 1
            continue
        post_failed = any(result['failed'] for result in results)
        entries.append(post_entry(season, path, results, failed=post_failed))
        failed += 1 if post_failed else 0
    if json_mode:
        emit_json_report(season_report(season, entries))
        return 1 if failed else 0
    for entry in entries:
        print(season_line(entry))
    if entries:
        if failed:
            unmeasured = sum(1 for entry in entries if entry.get('error'))
            exceeded = failed - unmeasured
            parts = []
            if exceeded:
                parts.append(f'{exceeded} post(s) exceed the sound-repetition threshold')
            if unmeasured:
                parts.append(f'{unmeasured} post(s) could not be measured')
            print('FAIL: ' + '; '.join(parts), file=sys.stderr)
        else:
            print(f'All clear: {len(entries)} post(s) pass the repeat-sound check')
    return 1 if failed else 0


def lag_entry(result: dict) -> dict[str, Any]:
    """One lag's measurements for JSON output."""
    correlation = result['correlation']
    return {
        'lag_seconds': result['lag'],
        'lag_samples': result['lag_samples'],
        'correlation': None if correlation is None else round(correlation, 4),
        'accent_peak_db': round(result['peak_db'], 1),
        'accent': result['accent'],
        'accent_count': result['count'],
        'failed': result['failed'],
    }


def file_entry(path: Path, results: list[dict]) -> dict[str, Any]:
    """One file's lag measurements and repeating-bed findings for JSON output."""
    findings = [
        {'lag_seconds': result['lag'], 'message': format_line(result).split(': ', 1)[1]}
        for result in results if result['failed']
    ]
    findings.sort(key=lambda item: item['lag_seconds'])
    return {
        'file': path.name,
        'pass': not findings,
        'lags': [lag_entry(result) for result in results],
        'findings': findings,
    }


def repeat_sound_report(path: Path, results: list[dict]) -> dict[str, Any]:
    """One deterministic JSON object for ``--json`` output."""
    entry = file_entry(path, results)
    entries = sorted([entry], key=lambda item: item['file'])
    return {
        'schema': SCHEMA,
        'checked_files': len(entries),
        'pass': entry['pass'],
        'files': entries,
    }


def emit_json_report(report: dict[str, Any]) -> None:
    print(json.dumps(report, sort_keys=True, separators=(',', ':'), ensure_ascii=False))


def check(path: Path, ffmpeg: str | None = None) -> tuple[list[dict], bool]:
    """Decode ``path``, check every lag, print one line per lag, return ``(results, failed)``."""
    results, failed = inspect(path, ffmpeg)
    for result in results:
        print(format_line(result))
    return results, failed


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog='python3 -m tools.publishing.repeat_sound_check',
        description='Flag clips whose sound accent repeats on a fixed beat '
                    f'(correlation >= {CORRELATION_LIMIT:g} at a fixed lag with an accent '
                    f'>= {PEAK_LIMIT_DB:g} dB over the median window that lands {MIN_ACCENTS} or more times).',
    )
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('clip', type=Path, nargs='?',
                      help='video or audio clip to check')
    mode.add_argument('--season', type=Path, metavar='DIR',
                      help='check every posts/NN-*/post.mp4 under DIR')
    parser.add_argument('--json', action='store_true',
                        help='print one deterministic JSON report on stdout instead of text lines')
    args = parser.parse_args(argv)
    try:
        if args.season is not None:
            return run_season(args.season, args.json)
        if not args.clip.is_file():
            print(f'repeat_sound_check: file not found: {args.clip}', file=sys.stderr)
            return 2
        results, failed = inspect(args.clip) if args.json else check(args.clip)
    except ValueError as error:
        print(f'repeat_sound_check: {error}', file=sys.stderr)
        return 2
    except RuntimeError as error:
        print(f'repeat_sound_check: {error}', file=sys.stderr)
        return 1
    if args.json:
        emit_json_report(repeat_sound_report(args.clip, results))
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main())
