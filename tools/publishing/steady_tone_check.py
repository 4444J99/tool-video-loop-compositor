"""Report steady tones held through a clip's sound bed and fail above a limit.

A sound bed can hold a hum, horn, or musical note that stands out over the
surrounding spectrum. To separate a held tone from brief transients and from
broadband spectral slopes (such as pink noise or high-pass filter knees):

* The first audio stream is decoded to 48 kHz mono float32 and divided into
  overlapping 8192-sample Hann-windowed frames (50% hop, 5.86 Hz bin spacing).
* The time-median power spectrum across frames is taken per frequency bin, so a
  frequency must persist across at least half the clip to survive.
* Between ``MIN_FREQ_HZ`` (45 Hz) and ``MAX_FREQ_HZ`` (12 kHz), each local
  spectral peak is measured by two-shoulder prominence: its dB level minus the
  higher median dB of its left and right neighbour bands (excluding a narrow
  inner guard around the peak). Comparing against both shoulders keeps sloped
  noise and filter rolloffs near 0 dB while isolating narrow tonal peaks.
* Peaks within ``MERGE_MIN_HZ`` / ``MERGE_FRACTION`` are deduplicated to the
  strongest peak, and any tone standing at or above ``LIMIT_DB`` (8.0 dB) over
  its neighbours fails.

    python3 -m tools.publishing.steady_tone_check clip.mp4 [--limit DB]

Exit 0 when no steady tone reaches the limit, 1 when one or more fail, and 2 on
unusable input or an FFmpeg error. Requires FFmpeg on PATH and numpy.
"""
from __future__ import annotations

import argparse
import math
from pathlib import Path
import shutil
import subprocess
import sys

import numpy as np

SAMPLE_RATE = 48000
WINDOW_SAMPLES = 8192
HOP_SAMPLES = WINDOW_SAMPLES // 2
MIN_FRAMES = 4
MIN_SAMPLES = WINDOW_SAMPLES + (MIN_FRAMES - 1) * HOP_SAMPLES
MIN_FREQ_HZ = 45.0
MAX_FREQ_HZ = 12000.0
GUARD_MIN_BINS = 2
GUARD_FRACTION = 0.03
OUTER_MIN_BINS = 8
OUTER_FRACTION = 0.20
MIN_SHOULDER_BINS = 3
MERGE_MIN_HZ = 25.0
MERGE_FRACTION = 0.05
DYNAMIC_RANGE_DB = 50.0
POWER_FLOOR = 1e-18
PSD_FLOOR = 1e-24
REPORT_DB = 6.0
LIMIT_DB = 8.0


def decode_mono_float(path: Path, ffmpeg: str | None = None) -> np.ndarray:
    """Decode ``path``'s first audio stream to 48 kHz mono float32 samples."""
    ffmpeg = ffmpeg or shutil.which('ffmpeg')
    if not ffmpeg:
        raise RuntimeError('ffmpeg must be on PATH to check steady tones')
    done = subprocess.run(
        [
            ffmpeg,
            '-hide_banner',
            '-v',
            'error',
            '-nostdin',
            '-threads',
            '2',
            '-i',
            str(path.resolve()),
            '-map',
            '0:a:0',
            '-ac',
            '1',
            '-ar',
            str(SAMPLE_RATE),
            '-f',
            'f32le',
            '-',
        ],
        capture_output=True,
        timeout=120,
    )
    if done.returncode != 0:
        tail = '\n'.join(done.stderr.decode('utf-8', 'replace').strip().splitlines()[-12:])
        raise RuntimeError(f'ffmpeg failed to decode {path.name} (exit {done.returncode}):\n{tail}')
    raw = done.stdout
    usable = len(raw) - (len(raw) % 4)
    samples = np.frombuffer(memoryview(raw)[:usable], dtype='<f4')
    if samples.size < MIN_SAMPLES:
        raise RuntimeError(f'{path.name} has too few audio samples to check steady tones')
    return samples


def analyze(
    samples: np.ndarray,
    *,
    sample_rate: int = SAMPLE_RATE,
    limit_db: float = LIMIT_DB,
    report_db: float | None = None,
    min_freq_hz: float = MIN_FREQ_HZ,
    max_freq_hz: float = MAX_FREQ_HZ,
) -> dict:
    """Find steady tones in ``samples`` and compare their prominence to ``limit_db``."""
    if sample_rate <= 0:
        raise ValueError(f'sample_rate must be positive, got {sample_rate}')
    if not math.isfinite(limit_db) or limit_db <= 0.0:
        raise ValueError(f'limit_db must be finite and positive, got {limit_db}')
    if not (0.0 < min_freq_hz < max_freq_hz < sample_rate / 2.0):
        raise ValueError(
            f'frequency range must satisfy 0 < min < max < Nyquist, got {min_freq_hz}..{max_freq_hz}'
        )
    requested = REPORT_DB if report_db is None else report_db
    if not math.isfinite(requested) or requested < 0.0:
        raise ValueError(f'report_db must be finite and non-negative, got {requested}')
    # A peak that reaches the limit is always reported, so a high report_db cannot pass a failing clip.
    report_threshold = min(requested, limit_db)

    arr = np.asarray(samples, dtype=np.float64)
    if arr.ndim != 1 or arr.size < MIN_SAMPLES:
        raise ValueError(f'samples must be a 1-D array with at least {MIN_SAMPLES} samples')
    if not bool(np.all(np.isfinite(arr))):
        raise ValueError('samples must be finite')

    frames = np.lib.stride_tricks.sliding_window_view(arr, WINDOW_SAMPLES)[::HOP_SAMPLES]
    win = np.hanning(WINDOW_SAMPLES)
    spec = np.abs(np.fft.rfft(frames * win, axis=1)) ** 2
    med_psd = np.median(spec, axis=0)
    if float(med_psd[1:].sum()) <= POWER_FLOOR:
        return {
            'tones': [],
            'strongest': None,
            'silent': True,
            'limit_db': float(limit_db),
            'frames': int(frames.shape[0]),
            'failed': False,
        }

    db = 10.0 * np.log10(np.maximum(med_psd, PSD_FLOOR))
    freqs = np.fft.rfftfreq(WINDOW_SAMPLES, 1.0 / sample_rate)
    valid = np.where((freqs >= min_freq_hz) & (freqs <= max_freq_hz))[0]
    if valid.size == 0:
        return {
            'tones': [],
            'strongest': None,
            'silent': False,
            'limit_db': float(limit_db),
            'frames': int(frames.shape[0]),
            'failed': False,
        }

    floor_db = float(db[valid].max()) - DYNAMIC_RANGE_DB
    candidates: list[tuple[float, float]] = []
    strongest: dict | None = None

    for idx in valid:
        k = int(idx)
        if db[k] < floor_db or k <= 0 or k >= db.size - 1:
            continue
        if not (db[k] >= db[k - 1] and db[k] >= db[k + 1]):
            continue
        guard = max(GUARD_MIN_BINS, round(GUARD_FRACTION * k))
        outer = max(OUTER_MIN_BINS, round(OUTER_FRACTION * k))
        left_lo = max(1, k - outer)
        left_hi = max(left_lo, k - guard)
        right_lo = min(db.size, k + guard + 1)
        right_hi = min(db.size, k + outer + 1)
        if left_hi - left_lo < MIN_SHOULDER_BINS or right_hi - right_lo < MIN_SHOULDER_BINS:
            continue

        left_med = float(np.median(db[left_lo:left_hi]))
        right_med = float(np.median(db[right_lo:right_hi]))
        prom = float(db[k] - max(left_med, right_med))

        denom = float(db[k - 1] - 2.0 * db[k] + db[k + 1])
        delta = max(-0.5, min(0.5, 0.5 * float(db[k - 1] - db[k + 1]) / denom)) if denom < 0.0 else 0.0
        freq = (k + delta) * sample_rate / WINDOW_SAMPLES

        if strongest is None or prom > strongest['prominence_db']:
            strongest = {'frequency_hz': freq, 'prominence_db': prom}
        if prom >= report_threshold:
            candidates.append((prom, freq))

    candidates.sort(reverse=True)
    kept: list[tuple[float, float]] = []
    for prom, freq in candidates:
        if any(abs(freq - kf) <= max(MERGE_MIN_HZ, MERGE_FRACTION * max(freq, kf)) for _, kf in kept):
            continue
        kept.append((prom, freq))

    tones = [
        {
            'frequency_hz': freq,
            'prominence_db': prom,
            'failed': prom >= limit_db,
        }
        for prom, freq in kept
    ]
    return {
        'tones': tones,
        'strongest': strongest,
        'silent': False,
        'limit_db': float(limit_db),
        'frames': int(frames.shape[0]),
        'failed': any(tone['failed'] for tone in tones),
    }


def format_tone(tone: dict) -> str:
    """One human-readable report line for a steady tone."""
    status = 'FAIL' if tone['failed'] else 'OK'
    return f"{tone['frequency_hz']:.1f} Hz: +{tone['prominence_db']:.1f} dB over neighbours  {status}"


def check(
    path: Path,
    *,
    limit_db: float = LIMIT_DB,
    ffmpeg: str | None = None,
) -> tuple[dict, bool]:
    """Decode ``path``, check for steady tones, print summary lines, return ``(result, failed)``."""
    samples = decode_mono_float(path, ffmpeg)
    result = analyze(samples, limit_db=limit_db)
    for tone in result['tones']:
        print(format_tone(tone))
    if result['silent']:
        print(f'All clear: sound is silent (no steady tones; limit {limit_db:g} dB)')
    elif not result['tones']:
        strongest = result['strongest']
        if strongest is not None:
            print(
                f"All clear: no steady tones at or above {min(REPORT_DB, limit_db):g} dB "
                f"(strongest +{strongest['prominence_db']:.1f} dB at {strongest['frequency_hz']:.1f} Hz; "
                f"limit {limit_db:g} dB)"
            )
        else:
            print(f'All clear: no steady tones found (limit {limit_db:g} dB)')
    elif not result['failed']:
        print(f'All clear: no steady tones at or above {limit_db:g} dB')
    return result, result['failed']


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog='python3 -m tools.publishing.steady_tone_check',
        description='Report frequencies held through a clip\'s sound with how far they stand '
                    f'over their neighbours, failing at or above {LIMIT_DB:g} dB.',
    )
    parser.add_argument('clip', type=Path, help='video or audio clip to check')
    parser.add_argument(
        '--limit',
        type=float,
        default=LIMIT_DB,
        metavar='DB',
        help=f'fail when a steady tone stands at least DB dB over neighbours (default {LIMIT_DB:g})',
    )
    args = parser.parse_args(argv)
    if not args.clip.is_file():
        print(f'steady_tone_check: file not found: {args.clip}', file=sys.stderr)
        return 2
    if not math.isfinite(args.limit) or args.limit <= 0.0:
        print(f'steady_tone_check: --limit must be finite and positive, got {args.limit}', file=sys.stderr)
        return 2
    try:
        _, failed = check(args.clip, limit_db=args.limit)
    except (ValueError, RuntimeError) as error:
        print(f'steady_tone_check: {error}', file=sys.stderr)
        return 2
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main())
