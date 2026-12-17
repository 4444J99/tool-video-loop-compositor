"""Report how loud each clip of a season is, so no post jumps in volume next to its neighbours.

Each clip is measured with FFmpeg ``loudnorm`` in print-only mode (``I=-16:TP=-1.5:LRA=11``, JSON output),
which gives its integrated loudness (LUFS) and true peak (dBTP). One line per clip, then a summary: the
quietest, the loudest and the spread in LU. Exits 1 when any clip's true peak is above -1.0 dBTP or the
spread is more than 6 LU, unless ``--report-only``. Clips are only read, never changed.

    python3 -m tools.publishing.check_loudness season/*.mp4
    python3 -m tools.publishing.check_loudness --report-only season/*.mp4
    python3 -m tools.publishing.check_loudness --json season/*.mp4

``--json`` prints one JSON object on stdout instead of the text report (schema ``simvltanea.loudness/1``:
``checked_files``, ``spread_lu``, ``max_spread_lu``, ``max_true_peak_dbtp``, ``pass`` and ``files`` sorted by
name, each with ``file``, ``integrated_lufs``, ``true_peak_dbtp``, ``peak_over`` and, when a clip could not be
measured, ``error``). Thresholds and exit codes are the same as the text report.

Requires FFmpeg on PATH.
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
from pathlib import Path

from simvltanea import subprocess_retry as retry

MAX_TRUE_PEAK = -1.0
MAX_SPREAD = 6.0
SCHEMA = 'simvltanea.loudness/1'
LOUDNORM = 'loudnorm=I=-16:TP=-1.5:LRA=11:print_format=json'


def parse_loudnorm(report: str) -> dict:
    """``integrated`` (LUFS) and ``peak`` (dBTP) from the JSON block ``loudnorm`` prints on stderr."""
    start, end = report.rfind('{'), report.rfind('}')
    if start < 0 or end < start:
        raise RuntimeError('no loudnorm report in the ffmpeg output')
    try:
        data = json.loads(report[start:end + 1])
        return dict(integrated=float(data['input_i']), peak=float(data['input_tp']))
    except (ValueError, KeyError) as error:
        raise RuntimeError(f'unreadable loudnorm report: {error}') from None


def measure(path: Path, ffmpeg: str | None = None) -> dict:
    """Measure ``path``: ``integrated`` loudness in LUFS and ``peak`` true peak in dBTP."""
    ffmpeg = ffmpeg or shutil.which('ffmpeg')
    if not ffmpeg:
        raise RuntimeError('ffmpeg must be on PATH to measure loudness')
    done = retry.run([ffmpeg, '-hide_banner', '-nostats', '-i', str(path), '-map', '0:a:0', '-af', LOUDNORM,
                      '-f', 'null', '-'], capture_output=True, text=True)
    if done.returncode != 0:
        tail = '\n'.join(done.stderr.strip().splitlines()[-6:])
        raise RuntimeError(f'ffmpeg loudness check failed on {path.name} (exit {done.returncode}): {tail}')
    result = parse_loudnorm(done.stderr)
    if result['integrated'] == float('-inf') or result['integrated'] < -70.0 and result['peak'] == float('-inf'):
        raise RuntimeError(f'{path.name} is silent; no loudness to measure')
    return result


def summarize(levels: dict[str, float]) -> dict:
    """Lowest, highest and spread (LU) of ``{clip: integrated LUFS}``; ``None`` for an empty set."""
    if not levels:
        return dict(lowest=None, highest=None, spread=0.0)
    low = min(levels, key=levels.get)
    high = max(levels, key=levels.get)
    return dict(lowest=(low, levels[low]), highest=(high, levels[high]), spread=levels[high] - levels[low])


def json_report(entries: list[dict], spread: float, passed: bool) -> str:
    """The ``--json`` document: one deterministic object, files sorted by name."""
    return json.dumps(dict(
        schema=SCHEMA, checked_files=len(entries), spread_lu=spread, max_spread_lu=MAX_SPREAD,
        max_true_peak_dbtp=MAX_TRUE_PEAK, **{'pass': passed},
        files=sorted(entries, key=lambda entry: entry['file'])), sort_keys=True)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog='python3 -m tools.publishing.check_loudness',
        description='Report integrated loudness and true peak per clip and the spread across clips.')
    parser.add_argument('--report-only', action='store_true', help='print the report but always exit 0 on a measured set')
    parser.add_argument('--json', action='store_true', help='print one JSON object instead of the text report')
    parser.add_argument('clips', nargs='+', help='clips to measure')
    args = parser.parse_args(argv)
    levels: dict[str, float] = {}
    problems: list[str] = []
    errors = 0
    entries: list[dict] = []
    say = (lambda *a, **k: None) if args.json else print
    for clip in args.clips:
        try:
            result = measure(Path(clip))
        except RuntimeError as error:
            errors += 1
            say(f'{clip}: FAIL {str(error).splitlines()[0]}')
            entries.append(dict(file=clip, integrated_lufs=None, true_peak_dbtp=None, peak_over=None,
                                error=str(error).splitlines()[0]))
            continue
        levels[clip] = result['integrated']
        note = ''
        over = result['peak'] > MAX_TRUE_PEAK
        entries.append(dict(file=clip, integrated_lufs=result['integrated'], true_peak_dbtp=result['peak'],
                            peak_over=over))
        if over:
            note = f' FAIL true peak above {MAX_TRUE_PEAK:g} dBTP'
            problems.append(f'{clip}: true peak {result["peak"]:.1f} dBTP')
        say(f"{clip}: {result['integrated']:.1f} LUFS, true peak {result['peak']:.1f} dBTP{note}")
    summary = summarize(levels)
    if summary['lowest']:
        say(f"lowest {summary['lowest'][1]:.1f} LUFS ({summary['lowest'][0]}), "
            f"highest {summary['highest'][1]:.1f} LUFS ({summary['highest'][0]}), "
            f"spread {summary['spread']:.1f} LU")
    if summary['spread'] > MAX_SPREAD:
        problems.append(f"spread {summary['spread']:.1f} LU is more than {MAX_SPREAD:g} LU")
    if args.json:
        print(json_report(entries, summary['spread'], not errors and not problems))
    if errors:
        print(f'FAIL: {errors} of {len(args.clips)} clips could not be measured', file=sys.stderr)
        return 1
    if problems and not args.report_only:
        print('FAIL: ' + '; '.join(problems), file=sys.stderr)
        return 1
    if not args.json:
        print('Report only' if args.report_only and problems else 'All clear: loudness is even and peaks are safe')
    return 0


if __name__ == '__main__':
    sys.exit(main())
