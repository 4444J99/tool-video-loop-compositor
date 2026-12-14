"""Report how far each pane of a composition is enlarged from its source clip.

Season reviews hold posts whose pictures are too soft: a pane that shows a
small part of a source at a large scale reads as enlarged. This check reads a
v1.1 composition state (the ``layouts``/``cells`` schema used by the season
builders and ``iteration_replays``), measures every source clip's pixel size
with FFprobe, and prints one line per pane per clip in the pane's loop bank:

    portrait cell 1 loop-1 clip-abc (source 720x1280): pane 360x675 px -> 2.81x

The enlargement factor is output pane pixels over the cropped source pixels,
i.e. the scale the source is drawn at: ``max(pane_w / src_w, pane_h / src_h)``
for ``fit: cover`` and ``min(...)`` for ``fit: contain``. ``focal`` moves the
crop but not the scale, and ``presentation.overlap_px`` bleed is ignored. When the
state enables ``slice`` the source is measured after the slice crop (its
``width``/``height`` fractions, default 1/2 each), and every ``move`` event is
checked too: a pane is reported again at the frame where its rect changes.

Output size is not in the state file, so it is given per orientation:
``--size portrait=1080x1350 --size landscape=1080x864``.

    python3 -m tools.publishing.enlargement_check state.json \\
        --media-root /path/to/season --size portrait=1080x1350 \\
        --size landscape=1080x864 [--orientation portrait|landscape|both] [--limit 4.0]

Exit 0 when every pane is within ``--limit`` (default 4.0), 1 on any finding,
2 on unusable input. Requires FFprobe on PATH.
"""
from __future__ import annotations

import argparse
from fractions import Fraction
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys

ENLARGEMENT_LIMIT = 4.0
ORIENTATIONS = ("portrait", "landscape")
FIT_SCALE = {"cover": max, "contain": min}


def number(value) -> float:
    """A schema number: a JSON number or a ``"a/b"`` fraction string."""
    if isinstance(value, bool):
        raise ValueError(f"not a number: {value!r}")
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        return float(Fraction(value))
    raise ValueError(f"not a number: {value!r}")


def pair(text: str) -> tuple[int, int]:
    """``WxH`` pixels as a pair of positive integers."""
    parts = text.lower().split('x')
    if len(parts) != 2:
        raise argparse.ArgumentTypeError(f"expected WxH, got {text!r}")
    try:
        width, height = int(parts[0]), int(parts[1])
    except ValueError:
        raise argparse.ArgumentTypeError(f"expected integers, got {text!r}") from None
    if width <= 0 or height <= 0:
        raise argparse.ArgumentTypeError("dimensions must be positive")
    return width, height


def size_arg(text: str) -> tuple[str, tuple[int, int]]:
    """``orientation=WxH`` for ``--size``."""
    orientation, sep, dims = text.partition('=')
    if not sep or orientation not in ORIENTATIONS:
        raise argparse.ArgumentTypeError(
            f"expected portrait=WxH or landscape=WxH, got {text!r}")
    return orientation, pair(dims)


def probe_size(path: Path, ffprobe: str | None = None) -> tuple[int, int]:
    """The first video stream's ``(width, height)`` of ``path``."""
    ffprobe = ffprobe or shutil.which('ffprobe')
    if not ffprobe:
        raise RuntimeError('ffprobe must be on PATH to measure source clips')
    done = subprocess.run(
        [ffprobe, '-v', 'error', '-select_streams', 'v:0',
         '-show_entries', 'stream=width,height', '-of', 'csv=p=0', str(path)],
        capture_output=True, text=True, timeout=60)
    if done.returncode != 0:
        tail = '\n'.join(done.stderr.strip().splitlines()[-4:])
        raise RuntimeError(f'ffprobe failed on {path.name} (exit {done.returncode}):\n{tail}')
    match = re.match(r'\s*(\d+),(\d+)', done.stdout)
    if not match:
        raise RuntimeError(f'ffprobe reported no video size for {path.name}')
    return int(match.group(1)), int(match.group(2))


def load_state(path: Path) -> dict:
    """The composition JSON, or ValueError when it is not the v1.1 cells schema."""
    try:
        state = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, json.JSONDecodeError) as error:
        raise ValueError(f'cannot read composition {path}: {error}') from error
    for key in ('sources', 'loops', 'layouts'):
        if key not in state:
            raise ValueError(f'composition has no {key!r}; expected the v1.1 cells schema')
    return state


def enlargement(pane: tuple[float, float], source: tuple[int, int], fit: str) -> float:
    """The scale factor drawing ``source`` pixels into ``pane`` pixels under ``fit``."""
    scale = FIT_SCALE.get(fit)
    if scale is None:
        raise ValueError(f'unknown fit {fit!r}; expected one of {sorted(FIT_SCALE)}')
    pw, ph = pane
    sw, sh = source
    if min(pw, ph) <= 0 or min(sw, sh) <= 0:
        raise ValueError('pane and source sizes must be positive')
    return scale(pw / sw, ph / sh)


DEFAULT_SLICE_FRACTION = '1/2'


def slice_fractions(state: dict) -> tuple[float, float] | None:
    """The ``(width, height)`` fractions of the source kept by an enabled slice, else None."""
    cfg = state.get('slice')
    if not isinstance(cfg, dict) or not cfg.get('enabled'):
        return None
    width = number(cfg.get('width', DEFAULT_SLICE_FRACTION))
    height = number(cfg.get('height', DEFAULT_SLICE_FRACTION))
    if not (0 < width <= 1 and 0 < height <= 1):
        raise ValueError('slice width and height must be within (0, 1]')
    return width, height


def rect_timeline(state: dict, orientation: str, cell: dict) -> list[tuple[int | None, list]]:
    """``(frame, rect)`` for a cell: its initial rect, then each ``move`` event's rect."""
    timeline = [(None, cell.get('rect'))]
    events = [e for e in state.get('events', [])
              if isinstance(e, dict) and e.get('op') == 'move'
              and e.get('orientation') == orientation and e.get('loop') == cell.get('loop')]
    for event in sorted(events, key=lambda e: e.get('frame', 0)):
        timeline.append((event.get('frame'), event.get('rect')))
    return timeline


def panes(state: dict, orientation: str, canvas: tuple[int, int],
          media_root: Path, probe=probe_size) -> list[dict]:
    """One result per cell per bank clip for ``orientation``.

    ``media_root`` resolves the source ``path`` values, which are relative to
    the composition file's folder by convention; callers pass the composition's
    own directory when the paths are already relative to it.
    """
    layout = state['layouts'].get(orientation)
    if not isinstance(layout, dict) or not isinstance(layout.get('cells'), list):
        raise ValueError(f'composition has no {orientation} layout with cells')
    sources = {item.get('id'): item for item in state['sources']}
    loops = {item.get('id'): item for item in state['loops']}
    cw, ch = canvas
    results = []
    for index, cell in enumerate(layout['cells'], start=1):
        loop = loops.get(cell.get('loop'))
        if loop is None:
            raise ValueError(f'{orientation} cell {index} names unknown loop {cell.get("loop")!r}')
        bank = loop.get('bank')
        if not isinstance(bank, list) or not bank:
            raise ValueError(f'loop {loop.get("id")} has no bank; every loop needs a nonempty bank')
        fit = cell.get('fit', 'cover')
        crop = slice_fractions(state)
        for frame, rect in rect_timeline(state, orientation, cell):
            if not isinstance(rect, list) or len(rect) != 4:
                raise ValueError(f'{orientation} cell {index} has no rect of four numbers')
            x, y, w, h = (number(v) for v in rect)
            pane = (cw * w, ch * h)
            for clip_id in bank:
                source = sources.get(clip_id)
                if source is None:
                    raise ValueError(f'loop {loop.get("id")} banks unknown source {clip_id!r}')
                media = Path(source['path'])
                if not media.is_absolute():
                    media = media_root / media
                size = probe(media)
                shown = size if crop is None else (size[0] * crop[0], size[1] * crop[1])
                factor = enlargement(pane, shown, fit)
                results.append({
                    'orientation': orientation, 'cell': index, 'loop': loop.get('id'),
                    'clip': clip_id, 'source': media.name, 'source_size': size,
                    'pane': pane, 'fit': fit, 'factor': factor, 'frame': frame,
                })
    return results


def format_line(result: dict, limit: float) -> str:
    """One report line; FAIL suffix when the factor is above ``limit``."""
    sw, sh = result['source_size']
    pw, ph = result['pane']
    when = '' if result.get('frame') is None else f" @frame {result['frame']}"
    status = 'FAIL' if result['factor'] > limit else 'OK'
    return (f"{result['orientation']} cell {result['cell']} {result['loop']} "
            f"{result['clip']}{when} ({result['source']} {sw}x{sh}): "
            f"pane {pw:.0f}x{ph:.0f} px -> {result['factor']:.2f}x  {status}")


def check(state_path: Path, orientations: list[str], sizes: dict,
          limit: float, media_root: Path | None = None,
          probe=probe_size) -> tuple[list[str], bool]:
    """Measure every pane, print one line each, return ``(lines, failed)``."""
    state = load_state(state_path)
    root = media_root if media_root is not None else state_path.parent
    lines, failed = [], False
    for orientation in orientations:
        canvas = sizes.get(orientation)
        if canvas is None:
            raise ValueError(f'no --size for {orientation}; give --size {orientation}=WxH')
        for result in panes(state, orientation, canvas, root, probe):
            lines.append(format_line(result, limit))
            failed = failed or result['factor'] > limit
    return lines, failed


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog='python3 -m tools.publishing.enlargement_check',
        description='Report each composition pane\'s enlargement from its source clip.')
    parser.add_argument('state', type=Path, help='composition JSON (v1.1 cells schema)')
    parser.add_argument('--size', action='append', type=size_arg, default=[],
                        metavar='ORIENTATION=WxH',
                        help='output canvas size per orientation, e.g. portrait=1080x1350')
    parser.add_argument('--orientation', choices=(*ORIENTATIONS, 'both'), default='both',
                        help='which layout to check (default: both)')
    parser.add_argument('--media-root', type=Path, default=None,
                        help='folder source paths resolve against '
                             '(default: the composition file\'s folder)')
    parser.add_argument('--limit', type=float, default=ENLARGEMENT_LIMIT, metavar='X',
                        help=f'enlargement factor that fails (default {ENLARGEMENT_LIMIT:g})')
    args = parser.parse_args(argv)
    if not args.state.is_file():
        print(f'enlargement_check: file not found: {args.state}', file=sys.stderr)
        return 2
    if args.limit <= 0:
        print('enlargement_check: --limit must be positive', file=sys.stderr)
        return 2
    sizes = dict(args.size)
    orientations = list(ORIENTATIONS) if args.orientation == 'both' else [args.orientation]
    try:
        lines, failed = check(args.state, orientations, sizes, args.limit, args.media_root)
    except (ValueError, RuntimeError, OSError) as error:
        print(f'enlargement_check: {error}', file=sys.stderr)
        return 2
    for line in lines:
        print(line)
    print(f'enlargement_check: {len(lines)} panes, limit {args.limit:g}x -> '
          f'{"FAIL" if failed else "clean"}')
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main())
