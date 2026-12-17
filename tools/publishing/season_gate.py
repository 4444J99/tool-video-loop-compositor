"""The season gate: one command that decides whether a folder of rendered posts is clean.

Per post it runs the repository's own checks, reusing their modules rather than their maths:

* ``restart_shift``: the picture must not snap at the loop restart;
* ``interior_step_check``: no frame-to-frame step in the middle of the loop stands out;
* the whole-post picture wrap: the step from the last frame to the first, per panel
  (``--panels COLSxROWS``, default 1x1), must stay under ``max(3, 4 x median step)`` of that panel
  and under ``max(3, 1.5 x)`` that panel's 95th-percentile ordinary step, so handheld shake cannot
  widen the limit past a real snap;
* framing lurch: a panel whose 95th-percentile ordinary step is over ``max(3, 2 x median)`` gets a
  note about uneven movement. A note never fails a post: a finished edit with cuts or bursts of
  movement measures the same as a shaky hand;
* ``seam_sound_check``: no click or dip in the sound where the post wraps (sample jump at the wrap);
* sound dropout: no stretch of ``DROPOUT_SECONDS`` or more more than ``DROPOUT_DB`` below the post's
  median level, anywhere in the post;
* ``check_loudness``: true peak per post and the loudness spread across the folder.

One line per finding with the file and the time; exit 1 on any finding, 2 when the folder cannot be read.
Requires FFmpeg and numpy.
"""
from __future__ import annotations

import argparse
import json
import math
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

SCHEMA = 'simvltanea.season-gate/1'

import numpy as np

from tools.publishing import check_loudness, restart_shift
from tools.publishing import interior_step_check as isc
from tools.publishing import seam_sound_check as ssc

EXTENSIONS = {'.mp4', '.mov', '.m4v', '.webm', '.mkv'}
DROPOUT_WINDOW_SECONDS = 0.02   # coarse windows that find candidate stretches
DROPOUT_EDGE_SECONDS = 0.002    # peak blocks that then pin each stretch's edges
DROPOUT_SECONDS = 0.3
DROPOUT_DB = 30.0       # below the post's median window level
SILENT_DB = -70.0       # a post whose median window level is under this has no sound at all
WRAP_P95_FACTOR = 1.5   # wrap step must also stay under this times the panel's p95 ordinary step
LURCH_MEDIAN_FACTOR = 2.0  # p95 ordinary step over this times the median is uneven movement
NOTE_CHECKS = frozenset({'picture_framing_lurch'})  # reported, never a failure


def posts(folder: Path) -> list[Path]:
    """The video files directly in ``folder``, sorted by name."""
    if not folder.is_dir():
        raise RuntimeError(f'not a folder: {folder}')
    found = sorted(p for p in folder.iterdir() if p.is_file() and p.suffix.lower() in EXTENSIONS)
    if not found:
        raise RuntimeError(f'no rendered posts (video files) in {folder}')
    return found


def frame_rate(path: Path) -> float:
    """The first video stream's average frame rate, to turn a frame number into playback seconds."""
    probe = shutil.which('ffprobe')
    if not probe:
        raise RuntimeError('ffprobe must be on PATH to time picture findings')
    done = subprocess.run([probe, '-v', 'error', '-select_streams', 'v:0', '-show_entries', 'stream=avg_frame_rate',
                           '-of', 'csv=p=0', str(path)], capture_output=True, text=True, check=False)
    try:
        top, _, bottom = done.stdout.strip().partition('/')
        rate = float(top) / float(bottom or 1)
    except (ValueError, ZeroDivisionError):
        rate = 0.0
    if not math.isfinite(rate) or rate <= 0:
        raise RuntimeError(f'{path.name}: could not read the frame rate')
    return rate


def parse_panels(text: str) -> tuple[int, int]:
    try:
        cols, rows = (int(part) for part in text.lower().split('x'))
    except ValueError:
        raise ValueError(f'--panels must be COLSxROWS, got {text!r}') from None
    if cols < 1 or rows < 1:
        raise ValueError(f'--panels needs at least 1x1, got {text!r}')
    return cols, rows


def picture_wrap(path: Path, panels: tuple[int, int] = (1, 1)) -> list[dict]:
    """Per panel: wrap step against the median limit and ``WRAP_P95_FACTOR x p95``; flag shaky framing."""
    cols, rows = panels
    steps: list[list[float]] | None = None
    previous = first = None
    for frame in isc.gray_frames(path):
        height, width = frame.shape
        if steps is None:
            if cols > width or rows > height:
                raise ValueError(f'{path.name}: {cols}x{rows} panels do not fit a {width}x{height} picture')
            steps = [[] for _ in range(cols * rows)]
            first = frame
        else:
            for index, values in enumerate(steps):
                values.append(_panel_step(previous, frame, index, panels))
        previous = frame
    if steps is None or not steps[0]:
        raise RuntimeError(f'{path.name} has fewer than two frames')
    results = []
    for index, values in enumerate(steps):
        ordinary = isc.analyse(values)
        wrap = _panel_step(previous, first, index, panels)
        median = ordinary['median']
        p95 = ordinary['p95']
        over_median_limit = wrap > ordinary['limit']
        p95_limit = max(isc.FLOOR, WRAP_P95_FACTOR * p95)
        over_p95_limit = wrap > p95_limit
        lurch = p95 > max(isc.FLOOR, LURCH_MEDIAN_FACTOR * median)
        results.append({'panel': index + 1, 'wrap': wrap, 'limit': ordinary['limit'], 'median': median,
                        'p95': p95, 'p95_limit': p95_limit, 'lurch': lurch, 'over': over_median_limit or over_p95_limit,
                        'frames': len(values) + 1})
    return results


def _panel_step(a: np.ndarray, b: np.ndarray, index: int, panels: tuple[int, int]) -> float:
    cols, rows = panels
    height, width = a.shape
    col, row = index % cols, index // cols
    ys = slice(row * height // rows, (row + 1) * height // rows)
    xs = slice(col * width // cols, (col + 1) * width // cols)
    return float(np.abs(b[ys, xs] - a[ys, xs]).mean())


def dropouts(left, right) -> tuple[list[tuple[float, float]], float]:
    """Quiet stretches as ``(start, length)`` seconds, and the median window level (dBFS).

    A stretch is quiet when ``DROPOUT_DB`` under the median level and at least ``DROPOUT_SECONDS`` long. The
    post loops, so quiet at the end and quiet at the start is one stretch (it starts near the end).
    Candidates come from 20 ms windows (the last may be partial); their edges are then pinned on 2 ms peak
    blocks, so the length compared with the limit is the stretch's own and not the windows'.
    """
    stereo = np.stack([np.frombuffer(left, dtype=np.float32), np.frombuffer(right, dtype=np.float32)])
    edge = round(DROPOUT_EDGE_SECONDS * ssc.SAMPLE_RATE)
    per_window = round(DROPOUT_WINDOW_SECONDS / DROPOUT_EDGE_SECONDS)
    blocks = stereo.shape[1] // edge
    if blocks < per_window:
        raise RuntimeError('too little sound to measure dropouts')
    shaped = stereo[:, :blocks * edge].astype(np.float64).reshape(2, blocks, edge)
    energy = (shaped ** 2).mean(axis=(0, 2))           # mean square per block
    peaks = np.abs(shaped).max(axis=(0, 2))
    firsts = np.arange(0, blocks, per_window)           # first block of each window
    levels = 20.0 * np.log10(np.maximum(np.sqrt(np.add.reduceat(energy, firsts) / np.diff([*firsts, blocks])),
                                        ssc.RMS_FLOOR))
    median = float(np.median(levels))
    low = levels < median - DROPOUT_DB
    quiet = peaks < 10.0 ** ((median - DROPOUT_DB) / 20.0)  # a quiet block's peak is under the quiet level
    edges = [*firsts, blocks]
    spans: list[list[int]] = []                         # [first block, one past the last block]
    start = None
    for i, flag in enumerate([*low, False]):
        if flag and start is None:
            start = i
        elif not flag and start is not None:
            spans.append([edges[start], edges[i]])
            start = None
    if len(spans) > 1 and spans[0][0] == 0 and spans[-1][1] == blocks:
        head = spans.pop(0)
        spans[-1][1] = blocks + head[1]
    # A stretch of DROPOUT_SECONDS between window edges fills its windows less up to two partial ones.
    needed = (DROPOUT_SECONDS - 2 * DROPOUT_WINDOW_SECONDS) / DROPOUT_EDGE_SECONDS - 1e-9
    runs = []
    for lo, hi in spans:
        if hi - lo < needed:
            continue
        while hi - lo < blocks and quiet[(lo - 1) % blocks]:
            lo -= 1
        while hi - lo < blocks and quiet[hi % blocks]:
            hi += 1
        length = (hi - lo) * DROPOUT_EDGE_SECONDS
        if length >= DROPOUT_SECONDS - 1e-9:
            runs.append((lo % blocks * DROPOUT_EDGE_SECONDS, length))
    return runs, median


def _finding(file: str, check: str, message: str, time_seconds: float | None = None) -> dict[str, Any]:
    entry: dict[str, Any] = {'file': file, 'check': check, 'message': message}
    if time_seconds is not None:
        entry['time_seconds'] = round(time_seconds, 2)
    return entry


def finding_text_line(finding: dict[str, Any]) -> str:
    """One ``FAIL`` line body (file name and message), matching the text-mode command."""
    return f"{finding['file']}: {finding['message']}"


def check_post(path: Path, panels: tuple[int, int] = (1, 1)) -> list[dict[str, Any]]:
    """Every structured finding for one post."""
    name = path.name
    findings: list[dict[str, Any]] = []
    try:
        shift = restart_shift.measure(path)
        if restart_shift.snaps(shift):
            findings.append(_finding(
                name, 'picture_restart',
                f"picture snaps {shift['restart']:.2f} px at the restart "
                f"(> {restart_shift.LIMIT_PX:g} px and > largest consecutive {shift['largest']:.2f} px)"))
        step = isc.analyse(isc.steps(path))
        if step['over']:
            seconds = step['frame'] / frame_rate(path)
            findings.append(_finding(
                name, 'picture_interior_step',
                f"picture jumps at frame {step['frame']} (~{seconds:.2f} s): "
                f"{step['largest']:.2f} > {step['limit']:.2f}",
                seconds))
        for entry in step.get('periodic', []):
            frames = ', '.join(str(frame) for frame in entry['frames'])
            typical = max(entry['values'])
            findings.append(_finding(
                name, 'picture_periodic_step',
                f"picture step repeats inside the loop at frames {frames} "
                f"every {entry['period']} frames (up to {typical:.2f} gray levels)"))
        for wrap in picture_wrap(path, panels):
            label = f" panel {wrap['panel']}" if panels != (1, 1) else ''
            if wrap['lurch']:
                findings.append(_finding(
                    name, 'picture_framing_lurch',
                    f"picture framing lurches{label} (handheld shake or cuts: p95 step {wrap['p95']:.2f} "
                    f"is over twice the median {wrap['median']:.2f})"))
            if wrap['over']:
                findings.append(_finding(
                    name, 'picture_wrap',
                    f"picture wrap{label} steps {wrap['wrap']:.2f} at the restart "
                    f"(limit {min(wrap['limit'], wrap['p95_limit']):.2f}, the lower of "
                    f"{wrap['limit']:.2f} from the median {wrap['median']:.2f} and "
                    f"{wrap['p95_limit']:.2f} from the p95 {wrap['p95']:.2f})"
                    + (' on a panel with handheld shake or cuts' if wrap['lurch'] else '')))
    except (RuntimeError, ValueError) as error:
        findings.append(_finding(name, 'picture_error', f"picture check failed: {str(error).splitlines()[0]}"))
    try:
        left, right = ssc.decode_stereo_float(path)
        for result in ssc.analyze_samples(left, right):
            if result['failed']:
                findings.append(_finding(
                    name, 'sound_seam',
                    'sound at the wrap (0.000 s): ' + ssc.format_line(result).split(': ', 1)[1],
                    0.0))
        runs, median = dropouts(left, right)
        if median < SILENT_DB:
            findings.append(_finding(name, 'sound_silent', f"sound is silent (median level {median:.1f} dBFS)"))
        else:
            for start, length in runs:
                findings.append(_finding(
                    name, 'sound_dropout',
                    f"sound drops out at {start:.2f} s for {length:.2f} s "
                    f"(> {DROPOUT_DB:g} dB under the median {median:.1f} dBFS)",
                    start))
    except (RuntimeError, ValueError) as error:
        findings.append(_finding(name, 'sound_error', f"sound check failed: {str(error).splitlines()[0]}"))
    return findings


def check_folder(folder: Path, panels: tuple[int, int] = (1, 1)) -> list[dict[str, Any]]:
    """Every structured finding for every post in ``folder``, plus folder-wide loudness."""
    findings: list[dict[str, Any]] = []
    levels: dict[str, float] = {}
    for path in posts(folder):
        findings.extend(check_post(path, panels))
        try:
            loud = check_loudness.measure(path)
        except RuntimeError as error:
            if 'silent' not in str(error):
                findings.append(_finding(
                    path.name, 'loudness_error',
                    f"loudness check failed: {str(error).splitlines()[0]}"))
            continue
        levels[path.name] = loud['integrated']
        if loud['peak'] > check_loudness.MAX_TRUE_PEAK:
            findings.append(_finding(
                path.name, 'loudness_peak',
                f"true peak {loud['peak']:.1f} dBTP is above {check_loudness.MAX_TRUE_PEAK:g}"))
    summary = check_loudness.summarize(levels)
    if summary['spread'] > check_loudness.MAX_SPREAD:
        findings.append(_finding(
            'folder', 'loudness_spread',
            f"loudness spread {summary['spread']:.1f} LU is more than {check_loudness.MAX_SPREAD:g} "
            f"(lowest {summary['lowest'][0]}, highest {summary['highest'][0]})"))
    return findings


def split_notes(findings: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """(findings that fail a post, notes that do not), each in the order given."""
    return ([entry for entry in findings if entry['check'] not in NOTE_CHECKS],
            [entry for entry in findings if entry['check'] in NOTE_CHECKS])


def gate_report(checked_files: int, findings: list[dict[str, Any]]) -> dict[str, Any]:
    """One deterministic JSON object for ``--json`` output. ``notes`` never affect ``pass``."""
    ordered = sorted(findings, key=lambda item: (item['file'], item['check'], item.get('time_seconds', -1.0), item['message']))
    failing, notes = split_notes(ordered)
    return {'schema': SCHEMA, 'checked_files': checked_files, 'finding_count': len(failing),
            'pass': not failing, 'findings': failing, 'notes': notes}


def emit_json_report(report: dict[str, Any]) -> None:
    print(json.dumps(report, sort_keys=True, separators=(',', ':'), ensure_ascii=False))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog='python3 -m tools.publishing.season_gate',
        description='Check a folder of rendered posts: picture restart and interior steps, picture wrap per panel, '
                    'sound at the wrap, sound dropouts and loudness. One line per finding; exit 1 on any.')
    parser.add_argument('folder', type=Path, help='folder of rendered posts')
    parser.add_argument('--panels', default='1x1', metavar='COLSxROWS',
                        help='split the picture into this grid and check each panel\'s wrap (default 1x1)')
    parser.add_argument('--json', action='store_true',
                        help='print one deterministic JSON report on stdout instead of text lines')
    args = parser.parse_args(argv)
    try:
        panels = parse_panels(args.panels)
        count = len(posts(args.folder))
        findings = check_folder(args.folder, panels)
    except (RuntimeError, ValueError) as error:
        print(f'error: {error}', file=sys.stderr)
        return 2
    if args.json:
        emit_json_report(gate_report(count, findings))
        return 1 if split_notes(findings)[0] else 0
    findings, notes = split_notes(findings)
    for note in notes:
        print(f'NOTE {finding_text_line(note)}')
    for finding in findings:
        print(f'FAIL {finding_text_line(finding)}')
    if findings:
        print(f'FAIL: {len(findings)} finding(s) across {count} post(s)', file=sys.stderr)
        return 1
    print(f'All clear: {count} post(s) pass the season gate')
    return 0


if __name__ == '__main__':
    sys.exit(main())
