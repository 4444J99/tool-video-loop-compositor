"""Flag clips whose sound accent repeats on a fixed beat.

A loop with a short sound can be heard as a timed pattern when the same accent
lands four or more times in a clip. Looped steady rain or running water
correlates with itself just as strongly, so correlation alone cannot convict:
the clip fails only when the audio also has an accent that stands out (the
loudest 20 ms RMS window at least 10 dB above the median window).

Accent is measured twice: on the first-differenced 48 kHz mono audio, and on
the undifferenced audio limited to a low band (below ``LOW_BAND_HZ``). The
difference suppresses slow sound, so a recurring low swell can read below the
limit on the differenced signal while standing out in the low band of the
undifferenced signal. A lag fails when its correlation is 0.9 or more and
either accent measure reaches the limit. One line per lag with lag,
correlation and both peak heights; exits 1 on any failure.

    python3 -m tools.publishing.repeat_sound_check clip.mp4

Requires FFmpeg on PATH.
"""
from __future__ import annotations

from array import array
import argparse
import math
from pathlib import Path
import shutil
import statistics
import subprocess
import sys

SAMPLE_RATE = 48000
LAGS_SECONDS = (1.0, 4.0 / 3.0, 2.0)
CORRELATION_LIMIT = 0.9
WINDOW_SECONDS = 0.02
WINDOW_SAMPLES = round(WINDOW_SECONDS * SAMPLE_RATE)
WINDOW_HOP = WINDOW_SAMPLES // 2
PEAK_LIMIT_DB = 10.0
LOW_BAND_HZ = 500.0
MIN_OVERLAP_SECONDS = 1.0
MIN_WINDOWS = 8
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


def accent_peak_db(diff: array) -> float:
    """How far the loudest 20 ms RMS window stands above the median window, in dB.

    Windows advance by half their length so an accent on a window edge still
    lands whole inside one. Returns 0.0 when there is too little signal to judge
    or the signal is silent (no accent can be heard in silence).
    """
    n = len(diff)
    if n < MIN_WINDOWS * WINDOW_HOP + WINDOW_SAMPLES:
        return 0.0
    prefix = [0.0] * (n + 1)
    total = 0.0
    for i, value in enumerate(diff):
        total += value * value
        prefix[i + 1] = total
    levels = []
    for start in range(0, n - WINDOW_SAMPLES + 1, WINDOW_HOP):
        energy = prefix[start + WINDOW_SAMPLES] - prefix[start]
        levels.append(math.sqrt(max(energy / WINDOW_SAMPLES, RMS_FLOOR ** 2)))
    median = statistics.median(levels)
    if median <= RMS_FLOOR:
        return 0.0
    return 20.0 * math.log10(max(levels) / median)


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


def analyze(diff: array, peak_db: float | None = None,
            low_peak_db: float | None = None,
            low: array | None = None) -> list[dict]:
    """One result per lag: correlation, both accent peaks and whether the pair convicts.

    A lag fails when its correlation is at least ``CORRELATION_LIMIT`` and
    either the differenced accent or the undifferenced low-band accent reaches
    ``PEAK_LIMIT_DB``. The low-band accent only counts when the low band itself
    repeats at that lag (``low``, the lowpassed signal, correlates at least
    ``CORRELATION_LIMIT``), so a single bass swell cannot be convicted on the
    correlation of unrelated looped noise.
    """
    if peak_db is None:
        peak_db = accent_peak_db(diff)
    accent = peak_db >= PEAK_LIMIT_DB
    low_accent = low_peak_db is not None and low_peak_db >= PEAK_LIMIT_DB
    results = []
    for lag_seconds in LAGS_SECONDS:
        lag = round(lag_seconds * SAMPLE_RATE)
        correlation = pearson_overlap(diff, lag)
        low_correlation = pearson_overlap(low, lag) if low is not None else None
        low_repeats = low_accent and (low is None or (
            low_correlation is not None and low_correlation >= CORRELATION_LIMIT))
        results.append({
            'lag': lag_seconds,
            'lag_samples': lag,
            'correlation': correlation,
            'peak_db': peak_db,
            'low_peak_db': low_peak_db,
            'accent': accent,
            'low_accent': low_accent,
            'low_correlation': low_correlation,
            'failed': correlation is not None and correlation >= CORRELATION_LIMIT
                      and (accent or low_repeats),
        })
    return results


def format_line(result: dict) -> str:
    """One human-readable report line for a lag's correlation and accent peaks."""
    corr = 'n/a' if result['correlation'] is None else f"{result['correlation']:.4f}"
    low = 'n/a' if result['low_peak_db'] is None else f"{result['low_peak_db']:.1f}"
    status = 'FAIL' if result['failed'] else 'OK'
    return (f"lag {result['lag']:.3f} s: correlation {corr}, "
            f"accent peak +{result['peak_db']:.1f} dB, low band +{low} dB  {status}")


def check(path: Path, ffmpeg: str | None = None) -> tuple[list[dict], bool]:
    """Decode ``path``, check every lag, print one line per lag, return ``(results, failed)``."""
    samples = decode_mono_float(path, ffmpeg)
    diff = first_difference(samples)
    low = lowpass(samples)
    results = analyze(diff, accent_peak_db(diff), accent_peak_db(low), low)
    for result in results:
        print(format_line(result))
    return results, any(result['failed'] for result in results)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog='python3 -m tools.publishing.repeat_sound_check',
        description='Flag clips whose sound accent repeats on a fixed beat '
                    f'(correlation >= {CORRELATION_LIMIT:g} at a fixed lag with an accent '
                    f'>= {PEAK_LIMIT_DB:g} dB over the median window, measured on the '
                    f'first-differenced signal and on the undifferenced low band below '
                    f'{LOW_BAND_HZ:g} Hz).',
    )
    parser.add_argument('clip', type=Path, help='video or audio clip to check')
    args = parser.parse_args(argv)
    if not args.clip.is_file():
        print(f'repeat_sound_check: file not found: {args.clip}', file=sys.stderr)
        return 2
    try:
        _, failed = check(args.clip)
    except ValueError as error:
        print(f'repeat_sound_check: {error}', file=sys.stderr)
        return 2
    except RuntimeError as error:
        print(f'repeat_sound_check: {error}', file=sys.stderr)
        return 1
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main())
