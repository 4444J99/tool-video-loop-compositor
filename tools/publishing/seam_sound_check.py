"""Check rendered clips for sound spikes (clicks) and dips at loop restarts.

Decodes the clip's audio to 48 kHz stereo float with FFmpeg, pads or trims it to the
picture's playback length, and measures every
requested ``--at`` time as well as the last-to-first wrap (``0.000 s``):

- **Spike**: largest adjacent-sample difference within +/-2 ms, divided by the
  99.9th percentile of adjacent-sample differences over the whole clip. Fails
  at ``1.5`` or more.
- **Dip**: 5 ms RMS windows over +/-100 ms; lowest window within +/-40 ms minus
  the median of the windows more than 40 ms away, in dB. Fails at ``-12 dB`` or
  lower.

Prints one line per time with both numbers and exits 1 on any failure.

    python3 -m tools.publishing.seam_sound_check clip.mp4 --at 2.047 --at 4.713

Requires FFmpeg on PATH.
"""
from __future__ import annotations

import argparse
from array import array
import math
from operator import sub
from pathlib import Path
import shutil
import statistics
import subprocess
import sys

from tools.publishing.check_sound import video_length

SAMPLE_RATE = 48000
CHANNELS = 2
SPIKE_RADIUS_SAMPLES = 96       # +/-2 ms at 48 kHz
WINDOW_SAMPLES = 240            # 5 ms at 48 kHz
CONTEXT_RADIUS_WINDOWS = 20     # +/-100 ms = 40 windows of 5 ms
INNER_RADIUS_WINDOWS = 8        # [-40, +40) ms = windows [12:28]
SPIKE_PERCENTILE = 0.999
SPIKE_LIMIT = 1.5
DIP_LIMIT_DB = -12.0
REFERENCE_FLOOR = 1e-8
RMS_FLOOR = 1e-12


def decode_stereo_float(path: Path, ffmpeg: str | None = None) -> tuple[array, array]:
    """Decode ``path``'s first audio stream to 48 kHz stereo float32 arrays."""
    ffmpeg = ffmpeg or shutil.which('ffmpeg')
    if not ffmpeg:
        raise RuntimeError('ffmpeg must be on PATH to check loop seam sound')
    done = subprocess.run(
        [ffmpeg, '-hide_banner', '-v', 'error', '-nostdin', '-threads', '2',
         '-i', str(path), '-map', '0:a:0', '-ac', str(CHANNELS),
         '-ar', str(SAMPLE_RATE), '-f', 'f32le', '-'],
        capture_output=True,
        timeout=120,
    )
    if done.returncode != 0:
        tail = '\n'.join(done.stderr.decode('utf-8', 'replace').strip().splitlines()[-12:])
        raise RuntimeError(f'ffmpeg failed to decode {path.name} (exit {done.returncode}):\n{tail}')
    raw = done.stdout
    usable = len(raw) - (len(raw) % (4 * CHANNELS))
    if usable < 2 * 4 * CHANNELS:
        raise RuntimeError(f'{path.name} has too few audio samples to check seams')
    samples = array('f')
    samples.frombytes(memoryview(raw)[:usable])
    if sys.byteorder != 'little':
        samples.byteswap()
    return fit_to_playback(samples[0::2], samples[1::2], video_length(path))


def fit_to_playback(left: array, right: array, length: float | None) -> tuple[array, array]:
    """Pad with silence or trim both channels to ``length`` seconds, the picture's playback span.

    The loop restarts when the picture does, so audio that stops early leaves a silent tail
    and audio that runs long is cut off at the restart. ``None`` (unknown length) keeps the audio as is.
    """
    if not length or length <= 0:
        return left, right
    want = round(length * SAMPLE_RATE)
    if want < 2:
        return left, right
    if len(left) >= want:
        return left[:want], right[:want]
    pad = array('f', bytes(4 * (want - len(left))))
    return left + pad, right + pad


def quantile(values: list[float], fraction: float) -> float:
    """Linear-interpolation quantile matching ``numpy.quantile``."""
    if not values:
        raise ValueError('quantile requires at least one value')
    if not 0.0 <= fraction <= 1.0:
        raise ValueError(f'quantile fraction must be in [0, 1], got {fraction}')
    ordered = sorted(values)
    if len(ordered) == 1:
        return float(ordered[0])
    pos = fraction * (len(ordered) - 1)
    low = math.floor(pos)
    high = math.ceil(pos)
    weight = pos - low
    return ordered[low] + weight * (ordered[high] - ordered[low])


def clip_step_reference(left: array, right: array) -> float:
    """99.9th percentile of adjacent-sample differences (max across channels)."""
    if len(left) < 2 or len(left) != len(right):
        raise ValueError('left and right channels must match and have at least 2 samples')
    mv_l = memoryview(left)
    mv_r = memoryview(right)
    diffs = list(map(
        max,
        map(abs, map(sub, mv_l[1:], mv_l[:-1])),
        map(abs, map(sub, mv_r[1:], mv_r[:-1])),
    ))
    return max(quantile(diffs, SPIKE_PERCENTILE), REFERENCE_FLOOR)


def rms_db(left_slice: array | memoryview, right_slice: array | memoryview) -> float:
    """Stereo RMS level in dBFS over the given left/right sample slices."""
    count = len(left_slice) + len(right_slice)
    if count == 0:
        raise ValueError('rms_db requires non-empty slices')
    energy = math.fsum(v * v for v in left_slice) + math.fsum(v * v for v in right_slice)
    return 20.0 * math.log10(max(RMS_FLOOR, math.sqrt(energy / count)))


def _wrap_slice(channel: array, start: int, length: int) -> array:
    """Return ``length`` samples from ``channel`` starting at ``start``, wrapping modulo ``len(channel)``."""
    n = len(channel)
    out = array('f')
    pos = start % n
    remaining = length
    while remaining > 0:
        take = min(remaining, n - pos)
        out.extend(channel[pos:pos + take])
        pos = 0
        remaining -= take
    return out


def measure_seam(left: array, right: array, join_sample: int, reference: float) -> dict:
    """Measure spike ratio and dip (dB) around ``join_sample``, wrapping across clip ends."""
    near_len = 2 * SPIKE_RADIUS_SAMPLES + 1
    near_l = _wrap_slice(left, join_sample - SPIKE_RADIUS_SAMPLES, near_len)
    near_r = _wrap_slice(right, join_sample - SPIKE_RADIUS_SAMPLES, near_len)
    max_near = max(
        max(abs(near_l[i + 1] - near_l[i]), abs(near_r[i + 1] - near_r[i]))
        for i in range(near_len - 1)
    )
    spike = max_near / reference

    total_windows = 2 * CONTEXT_RADIUS_WINDOWS
    base_start = join_sample - CONTEXT_RADIUS_WINDOWS * WINDOW_SAMPLES
    levels = [
        rms_db(
            _wrap_slice(left, base_start + w * WINDOW_SAMPLES, WINDOW_SAMPLES),
            _wrap_slice(right, base_start + w * WINDOW_SAMPLES, WINDOW_SAMPLES),
        )
        for w in range(total_windows)
    ]
    lo = CONTEXT_RADIUS_WINDOWS - INNER_RADIUS_WINDOWS
    hi = CONTEXT_RADIUS_WINDOWS + INNER_RADIUS_WINDOWS
    inner = levels[lo:hi]
    outer = levels[:lo] + levels[hi:]
    dip_db = min(inner) - statistics.median(outer)

    spike_failed = spike >= SPIKE_LIMIT
    dip_failed = dip_db <= DIP_LIMIT_DB
    return {
        'sample': join_sample,
        'seconds': join_sample / SAMPLE_RATE,
        'is_wrap': join_sample == 0,
        'spike': spike,
        'dip_db': dip_db,
        'spike_failed': spike_failed,
        'dip_failed': dip_failed,
        'failed': spike_failed or dip_failed,
    }


def analyze_samples(
    left: array,
    right: array,
    times: list[float] | tuple[float, ...] = (),
) -> list[dict]:
    """Check the wrap seam and every requested time in seconds against ``left``/``right``."""
    n = len(left)
    if n < 2 or n != len(right):
        raise ValueError('left and right channels must match and have at least 2 samples')
    duration = n / SAMPLE_RATE
    indices = {0}
    for t in times:
        if not math.isfinite(t) or t < 0.0 or t > duration + 1e-6:
            raise ValueError(f'--at time {t} s is outside clip duration 0..{duration:.3f} s')
        idx = round(t * SAMPLE_RATE)
        if idx >= n:
            idx = 0
        indices.add(idx)

    reference = clip_step_reference(left, right)
    return [measure_seam(left, right, idx, reference) for idx in sorted(indices)]


def format_line(result: dict) -> str:
    """Format one human-readable report line with both spike and dip numbers."""
    label = f"{result['seconds']:.3f} s (wrap)" if result['is_wrap'] else f"{result['seconds']:.3f} s"
    reasons = []
    if result['spike_failed']:
        reasons.append(f'spike >= {SPIKE_LIMIT:g}x')
    if result['dip_failed']:
        reasons.append(f'dip <= {DIP_LIMIT_DB:g} dB')
    status = f"FAIL ({', '.join(reasons)})" if reasons else 'OK'
    return f"{label}: spike {result['spike']:.2f}x, dip {result['dip_db']:+.1f} dB  {status}"


def check(
    path: Path,
    times: list[float] | tuple[float, ...] = (),
    ffmpeg: str | None = None,
) -> tuple[list[dict], bool]:
    """Decode ``path``, check wrap and ``times``, print one line per time, return ``(results, failed)``."""
    left, right = decode_stereo_float(path, ffmpeg)
    results = analyze_samples(left, right, times)
    for result in results:
        print(format_line(result))
    return results, any(result['failed'] for result in results)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog='python3 -m tools.publishing.seam_sound_check',
        description='Check sound spikes (clicks) and dips at loop restarts.',
    )
    parser.add_argument('clip', type=Path, help='video or audio clip to check')
    parser.add_argument(
        '--at',
        dest='times',
        action='append',
        type=float,
        default=[],
        metavar='SECONDS',
        help='seam time in seconds to check in addition to the wrap (repeatable)',
    )
    args = parser.parse_args(argv)
    if not args.clip.is_file():
        print(f'seam_sound_check: file not found: {args.clip}', file=sys.stderr)
        return 2
    for t in args.times:
        if not math.isfinite(t) or t < 0.0:
            print(f'seam_sound_check: --at must be finite and >= 0, got {t}', file=sys.stderr)
            return 2
    try:
        _, failed = check(args.clip, args.times)
    except ValueError as error:
        print(f'seam_sound_check: {error}', file=sys.stderr)
        return 2
    except RuntimeError as error:
        print(f'seam_sound_check: {error}', file=sys.stderr)
        return 1
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main())
