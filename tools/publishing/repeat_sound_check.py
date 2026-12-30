"""Flag clips whose sound accent repeats on a fixed beat.

A loop with a short sound can be heard as a timed pattern when the same accent
lands four or more times in a clip. Looped steady rain or running water
correlates with itself just as strongly, so correlation alone cannot convict:
the clip fails only when the audio also has an accent that stands out (the
loudest 20 ms RMS window at least 10 dB above the median window) and lands at
least four times in the clip at that lag. A landing counts only where the sound
is really there: a 20 ms window at the expected time must itself stand out, with 2 dB of room below the limit for repeats that are a little quieter.
One accent over a looped bed is one landing, however many would fit.

Accent is measured twice: on the first-differenced 48 kHz mono audio, and on
the undifferenced audio limited to a low band (below ``LOW_BAND_HZ``). The
difference suppresses slow sound, so a recurring low swell can read below the
limit on the differenced signal while standing out in the low band of the
undifferenced signal. A lag fails when its correlation is 0.9 or more and
either accent measure reaches the limit. One line per lag with lag,
correlation and both peak heights; exits 1 on any failure.

    python3 -m tools.publishing.repeat_sound_check clip.mp4
    python3 -m tools.publishing.repeat_sound_check --json clip.mp4

Requires FFmpeg on PATH.
"""
from __future__ import annotations

from array import array
import argparse
import json
import math
from pathlib import Path
import shutil
import statistics
import subprocess
import sys
from typing import Any

SCHEMA = 'simvltanea.repeat-sound/1'

SAMPLE_RATE = 48000
LAGS_SECONDS = (1.0, 4.0 / 3.0, 2.0)
CORRELATION_LIMIT = 0.9
WINDOW_SECONDS = 0.02
WINDOW_SAMPLES = round(WINDOW_SECONDS * SAMPLE_RATE)
WINDOW_HOP = WINDOW_SAMPLES // 2
EDGE_SAMPLES = SAMPLE_RATE // 1000
LOW_SEAM_QUIET = WINDOW_HOP // 2
PEAK_LIMIT_DB = 10.0
LOW_BAND_HZ = 500.0
MIN_OVERLAP_SECONDS = 1.0
MIN_WINDOWS = 8
MIN_ACCENTS = 4
# A repeat may be this much quieter than the limit an accent has to reach.
REPEAT_MARGIN_DB = 2.0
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


def lowpass(samples: array, cutoff_hz: float = LOW_BAND_HZ) -> array:
    """One-pole IIR lowpass of ``samples``.

    Keeps content below ``cutoff_hz`` and attenuates everything above it, one
    sample at a time, carrying its state between samples so a recurring swell
    keeps its shape from period to period.
    """
    a = math.exp(-2.0 * math.pi * cutoff_hz / SAMPLE_RATE)
    out = array('f')
    previous = 0.0
    for value in samples:
        previous = (1.0 - a) * value + a * previous
        out.append(previous)
    return out


def low_band_peak_db(samples: array, low_hz: float = LOW_BAND_HZ) -> float:
    """Accent peak of the undifferenced signal limited to the low band.

    The first difference suppresses slow sound, so a held post's recurring low
    swell can read below the accent limit on the differenced signal while
    standing out clearly in the low band of the undifferenced audio. This
    measures that swell directly.
    """
    return accent_peak_db(lowpass(samples, low_hz))


def accent_anchors(levels: list[float]) -> list[int]:
    """The first sample of every window that reaches the accent limit."""
    if not levels:
        return []
    limit = statistics.median(levels) * 10.0 ** (PEAK_LIMIT_DB / 20.0)
    return [index * WINDOW_HOP for index, level in enumerate(levels) if level >= limit]


def _edge_quiet(part: array, floor: float, unit: int) -> int:
    """Leading samples in ``part`` before the first ``unit``-sample window reaches ``floor``."""
    if len(part) < unit:
        return len(part)
    target = floor * floor * unit
    energy = sum(value * value for value in part[:unit])
    if energy >= target:
        return 0
    for end in range(unit + 1, len(part) + 1):
        new = part[end - 1]
        old = part[end - 1 - unit]
        energy += new * new - old * old
        if energy >= target:
            return end - 1
    return len(part)


def accent_count(anchors: list[int], lag: int, signal: array, levels: list[float],
                 max_seam_quiet: int = 0) -> int:
    """The most landings any accent really makes when looked for every ``lag`` samples.

    Every accent window is tried, not only the loudest one, so a one-off sound
    cannot hide a quieter beat. A landing is counted when the window at the same
    place one or more lags away, or one hop to either side of it, stands out from
    the median window, so a qualifying window always counts itself. The windows
    are read from ``signal``, so an accent in the clip's last few milliseconds,
    past the final ``levels`` window, still counts. ``max_seam_quiet`` is the
    longest quiet run allowed across the loop seam (0 requires both the first
    and last millisecond to stand above the repeat floor; positive values sum
    the quiet runs touching both ends before treating the seam as one sound).
    """
    if not anchors:
        return 0
    floor = statistics.median(levels) * 10.0 ** ((PEAK_LIMIT_DB - REPEAT_MARGIN_DB) / 20.0)
    energy_floor = floor * floor * WINDOW_SAMPLES
    last = len(signal) - WINDOW_SAMPLES

    def lands(at: int) -> bool:
        for start in (at, at - WINDOW_HOP, at + WINDOW_HOP):
            start = min(max(start, 0), last)
            if sum(value * value for value in signal[start:start + WINDOW_SAMPLES]) >= energy_floor:
                return True
        return False

    # Sound across the loop seam is one landing only when there is no real quiet
    # run separating the end of the clip from the start.
    if max_seam_quiet <= 0:
        wraps = all(sum(value * value for value in part) >= floor * floor * EDGE_SAMPLES
                    for part in (signal[:EDGE_SAMPLES], signal[-EDGE_SAMPLES:]))
    else:
        unit = min(max(EDGE_SAMPLES // 2, 1), max_seam_quiet)
        span = min(max_seam_quiet + unit, len(signal))
        lead = _edge_quiet(signal[:span], floor, unit)
        trail = _edge_quiet(signal[-span:][::-1], floor, unit)
        wraps = lead + trail < max_seam_quiet

    def count_from(start: int) -> int:
        stop = min(len(signal), start + len(signal))
        hits = [at for at in range(start, stop, lag) if lands(at)]
        # When such a sound is a run's first and last landing, less than one
        # window apart around the seam, it is one landing heard at both ends.
        seam = (wraps and len(hits) > 1 and hits[0] == start
                and start + len(signal) - hits[-1] < WINDOW_SAMPLES)
        return len(hits) - seam

    # A window one lag before the phase that still overlaps the clip start holds
    # an accent cut by that edge; ``lands`` clips it to the clip's first window.
    phases = {anchor % lag for anchor in anchors}
    starts = phases | {phase - lag for phase in phases if phase - lag > -WINDOW_SAMPLES}
    return max(count_from(start) for start in starts)


def analyze(diff: array, peak_db: float | None = None,
            low_peak_db: float | None = None,
            low: array | None = None) -> list[dict]:
    """One result per lag: correlation, accent peaks, accent counts and whether they convict.

    A lag fails when the differenced signal correlates at least
    ``CORRELATION_LIMIT`` and its accent reaches ``PEAK_LIMIT_DB`` and lands at
    least ``MIN_ACCENTS`` times at that lag, or when the undifferenced low-band
    accent does the same and the low band itself (``low``, the lowpassed
    signal) correlates at least ``CORRELATION_LIMIT`` at that lag. Each branch
    rests on its own correlation, so a single bass swell is not convicted on
    unrelated looped noise and a repeating bass swell over fresh noise is.
    """
    levels = window_levels(diff)
    if peak_db is None:
        peak_db = accent_peak_db(diff, levels)
    accent = peak_db >= PEAK_LIMIT_DB
    anchors = accent_anchors(levels) if accent else []
    low_accent = low_peak_db is not None and low_peak_db >= PEAK_LIMIT_DB
    low_signal = diff if low is None else low
    low_levels = levels if low is None else window_levels(low)
    low_anchors = accent_anchors(low_levels) if low_accent else []
    results = []
    for lag_seconds in LAGS_SECONDS:
        lag = round(lag_seconds * SAMPLE_RATE)
        correlation = pearson_overlap(diff, lag)
        low_correlation = pearson_overlap(low, lag) if low is not None else None
        low_repeats = low_accent and (low is None or (
            low_correlation is not None and low_correlation >= CORRELATION_LIMIT))
        count = accent_count(anchors, lag, diff, levels)
        # A slow low-band swell can dip below the repeat floor for a couple of
        # milliseconds while crossing zero at the seam, but a 5 ms quiet run
        # across the seam separates two distinct landings.
        low_seam_quiet = 0 if low is None else LOW_SEAM_QUIET
        low_count = (accent_count(low_anchors, lag, low_signal, low_levels, low_seam_quiet)
                     if low_repeats else 0)
        results.append({
            'lag': lag_seconds,
            'lag_samples': lag,
            'correlation': correlation,
            'peak_db': peak_db,
            'low_peak_db': low_peak_db,
            'accent': accent,
            'low_accent': low_accent,
            'low_correlation': low_correlation,
            'count': count,
            'low_count': low_count,
            'failed': (correlation is not None and correlation >= CORRELATION_LIMIT
                       and count >= MIN_ACCENTS) or low_count >= MIN_ACCENTS,
        })
    return results


def format_line(result: dict) -> str:
    """One human-readable report line for a lag's correlation and accent peaks."""
    corr = 'n/a' if result['correlation'] is None else f"{result['correlation']:.4f}"
    low = 'n/a' if result['low_peak_db'] is None else f"{result['low_peak_db']:.1f}"
    status = 'FAIL' if result['failed'] else 'OK'
    return (f"lag {result['lag']:.3f} s: correlation {corr}, "
            f"accent peak +{result['peak_db']:.1f} dB, low band +{low} dB, "
            f"{max(result['count'], result['low_count'])} accents  {status}")


def inspect(path: Path, ffmpeg: str | None = None) -> tuple[list[dict], bool]:
    """Decode ``path``, check every lag, return ``(results, failed)`` without printing."""
    samples = decode_mono_float(path, ffmpeg)
    diff = first_difference(samples)
    low = lowpass(samples)
    results = analyze(diff, accent_peak_db(diff), accent_peak_db(low), low)
    return results, any(result['failed'] for result in results)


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
        'low_peak_db': None if result['low_peak_db'] is None else round(result['low_peak_db'], 1),
        'low_accent': result['low_accent'],
        'low_correlation': (None if result['low_correlation'] is None
                            else round(result['low_correlation'], 4)),
        'low_accent_count': result['low_count'],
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
                    f'>= {PEAK_LIMIT_DB:g} dB over the median window that lands '
                    f'{MIN_ACCENTS} or more times, measured on the first-differenced '
                    f'signal and on the undifferenced low band below {LOW_BAND_HZ:g} Hz).',
    )
    parser.add_argument('clip', type=Path, help='video or audio clip to check')
    parser.add_argument('--json', action='store_true',
                        help='print one deterministic JSON report on stdout instead of text lines')
    args = parser.parse_args(argv)
    if not args.clip.is_file():
        print(f'repeat_sound_check: file not found: {args.clip}', file=sys.stderr)
        return 2
    try:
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
