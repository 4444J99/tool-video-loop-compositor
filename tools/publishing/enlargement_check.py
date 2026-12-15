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
crop but not the scale, and ``presentation.overlap_px`` bleed is ignored, but ``presentation.lateral_jitter``
overscan is added to the pane since the renderer fits the picture to it. When the
state enables ``slice`` the source is measured after the slice crop (its
``width``/``height`` fractions, default 1/2 each), and every ``move`` event is
checked too: a pane is reported again at the frame where its rect changes (a move at
frame 0 replaces the initial rect; moves in the same frame count once). Clips that
``swap`` and ``cue`` events pin onto a loop are checked in that loop's pane as well
as its own bank.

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
import copy
from fractions import Fraction
import json
import math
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
    try:
        if isinstance(value, (int, float)):
            result = float(value)
        elif isinstance(value, str):
            result = float(Fraction(value))
        else:
            raise ValueError(f"not a number: {value!r}")
    except (ZeroDivisionError, OverflowError) as error:
        raise ValueError(f"not a number: {value!r}") from error
    if not math.isfinite(result):
        raise ValueError(f"not a finite number: {value!r}")
    return result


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
    """The first video stream's displayed ``(width, height)`` of ``path``.

    A clip stored landscape with a 90/270 degree display rotation is measured
    as the renderer fits it: with the axes swapped.
    """
    from tools.media.video_geometry import geometry_from_stream, first_stream
    ffprobe = ffprobe or shutil.which('ffprobe')
    if not ffprobe:
        raise RuntimeError('ffprobe must be on PATH to measure source clips')
    try:
        done = subprocess.run(
            [ffprobe, '-v', 'error', '-select_streams', 'v:0',
             '-show_streams', '-of', 'json', str(path)],
            capture_output=True, text=True, timeout=60)
    except subprocess.TimeoutExpired as error:
        raise RuntimeError(f'ffprobe timed out on {path.name}') from error
    if done.returncode != 0:
        tail = '\n'.join(done.stderr.strip().splitlines()[-4:])
        raise RuntimeError(f'ffprobe failed on {path.name} (exit {done.returncode}):\n{tail}')
    try:
        data = json.loads(done.stdout or '{}')
    except ValueError:
        data = None
    geometry = geometry_from_stream(first_stream(data if isinstance(data, dict) else None))
    if not geometry:
        raise RuntimeError(f'ffprobe reported no video size for {path.name}')
    return int(geometry['display_width']), int(geometry['display_height'])


def load_state(path: Path) -> dict:
    """The composition JSON, or ValueError when it is not the v1.1 cells schema."""
    try:
        state = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, json.JSONDecodeError) as error:
        raise ValueError(f'cannot read composition {path}: {error}') from error
    if not isinstance(state, dict):
        raise ValueError('composition must be a JSON object')
    for key, kind in (('sources', list), ('loops', list), ('layouts', dict)):
        if not isinstance(state.get(key), kind):
            raise ValueError(f'composition has no {key!r} {kind.__name__}; expected the v1.1 cells schema')
    for key in ('sources', 'loops'):
        if not all(isinstance(item, dict) for item in state[key]):
            raise ValueError(f'every {key!r} entry must be an object')
    for item in state['sources']:
        if not isinstance(item.get('path'), str):
            raise ValueError(f'source {item.get("id")!r} has no path')
    events = state.get('events', [])
    if not isinstance(events, list):
        raise ValueError("'events' must be a list")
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


def _moves(state: dict, orientation: str, loop_id) -> list[dict]:
    """The ``move`` events for one loop in one orientation, in the order they replay."""
    events = [e for e in state.get('events', [])
              if isinstance(e, dict) and e.get('op') == 'move'
              and e.get('orientation') == orientation and e.get('loop') == loop_id]
    return sorted(events, key=lambda e: e.get('frame', 0))


def layout_states(state: dict, orientation: str) -> list[tuple[int | None, dict]]:
    """``(frame, layout)`` for the initial layout, then the layout after each frame with a ``move``.

    The layout of a frame has every move up to and including that frame applied,
    as ``resolve_at`` replays them, so a rect that is replaced within the same
    frame (or at frame 0) is never reported as if it were drawn.
    """
    layout = copy.deepcopy(state['layouts'][orientation])
    cells = layout['cells']
    moves = sorted((e for e in state.get('events', [])
                    if isinstance(e, dict) and e.get('op') == 'move'
                    and e.get('orientation') == orientation),
                   key=lambda e: e.get('frame', 0))
    states, current = [], None

    def apply(event):
        for cell in cells:
            if cell.get('loop') == event.get('loop'):
                cell['rect'] = list(event.get('rect'))

    for event in moves:
        frame = event.get('frame', 0)
        if frame <= 0:
            apply(event)
            continue
        if current is not None and frame != current:
            states.append((current, copy.deepcopy(layout)))
        if current is None:
            states.append((None, copy.deepcopy(layout)))
        current = frame
        apply(event)
    if current is not None:
        states.append((current, copy.deepcopy(layout)))
    if not states:
        states.append((None, layout))
    return states


def _bootstrap_src() -> None:
    """Put the checkout's ``src/`` on ``sys.path`` so ``simvltanea`` imports without an install."""
    import tools.paths  # noqa: F401


def _exact_replay(state: dict):
    """A function applying one event and returning the pinned ``(a, b)`` sources of a swap, or None.

    Returns None when the state lacks what the compositor's replay needs.
    """
    try:
        _bootstrap_src()
        from simvltanea.authoring import composition
        loops, layouts = composition._replay_start(state)
        for loop in loops.values():
            composition.rational(loop['period'], 'period')
        state['seed'], state['fps']  # noqa: B018 - presence check
    except Exception:
        return None
    broken = []

    def apply(event: dict):
        if broken:
            return None
        try:
            composition._replay_event(state, loops, layouts, event)
            if event.get('op') == 'swap':
                return loops[event['a']]['pin'], loops[event['b']]['pin']
        except Exception:
            broken.append(True)
        return None
    return apply


def source_timeline(state: dict, loops: dict) -> list[tuple[float, dict]]:
    """``(frame, reach)`` snapshots: what each loop can show once the events up to ``frame`` are replayed.

    The first snapshot is the banks, at ``-inf``. A ``cue`` pins its source on
    that loop, a ``swap`` exchanges what the two loops can currently show (each
    pins the source the other shows), and a ``reroll`` unpins the loop back to
    its own bank. Every list stays free of repeats, so repeated swaps never grow it.
    """
    reach: dict = {}
    for member, loop in loops.items():
        bank = loop.get('bank')
        if not isinstance(bank, list) or not bank:
            raise ValueError(f'loop {member} has no bank; every loop needs a nonempty bank')
        reach[member] = list(dict.fromkeys(bank))
    timeline = [(-math.inf, copy.deepcopy(reach))]
    events = [e for e in state.get('events', []) if isinstance(e, dict)]
    # A swap pins, on each loop, the one source the other loop shows at that frame, which
    # depends on the composition's seed and clocks. Replay with the compositor's own
    # functions when the state is complete enough to do so; otherwise fall back to
    # exchanging whole banks, which over-approximates what each loop can show.
    replay = _exact_replay(state)

    def when(event):
        frame = event.get('frame', 0)
        return frame if isinstance(frame, (int, float)) else 0

    for event in sorted(events, key=when):
        op = event.get('op')
        if replay is not None and op != 'swap':
            replay(event)
        if op in ('cue', 'reroll') and event.get('loop') not in reach:
            raise ValueError(f'{op} event names unknown loop {event.get("loop")!r}')
        if op == 'cue':
            reach[event['loop']] = [event.get('source')]
        elif op == 'reroll':
            reach[event['loop']] = list(dict.fromkeys(loops[event['loop']]['bank']))
        elif op == 'swap':
            a, b = event.get('a'), event.get('b')
            for member in (a, b):
                if member not in reach:
                    raise ValueError(f'swap event names unknown loop {member!r}')
            pinned = replay(event) if replay is not None else None
            if pinned is not None:
                reach[a], reach[b] = [pinned[0]], [pinned[1]]
            else:
                reach[a], reach[b] = reach[b], reach[a]
        else:
            continue
        if timeline[-1][0] == when(event):
            timeline[-1] = (when(event), copy.deepcopy(reach))
        else:
            timeline.append((when(event), copy.deepcopy(reach)))
    return timeline


def candidate_sources(state: dict, loop_id: str, loops: dict,
                      start: float = 0, end: float = math.inf) -> list[str]:
    """Every source a loop can show from frame ``start`` up to (not including) ``end``.

    That is what it shows at ``start`` plus whatever a later event within the
    interval pins onto it, so a source is only paired with the geometry that is
    on screen while the loop can actually show it.
    """
    timeline = source_timeline(state, loops)
    active = max(i for i, (frame, _) in enumerate(timeline) if frame <= start)
    found: list = []
    for index in range(active, len(timeline)):
        frame, reach = timeline[index]
        if index > active and frame >= end:
            break
        found.extend(reach[loop_id])
    return list(dict.fromkeys(found))


def jitter_overscan(layout: dict, canvas: tuple[int, int], index: int) -> tuple[int, int]:
    """Pixels the picture of cell ``index`` is overscanned by along each axis (``lateral_jitter``).

    The renderer fits the source to the pane grown by this margin on both ends
    of the strip's long axis, so it is part of the scale. Layouts without a
    ``presentation`` jitter have none.
    """
    presentation = layout.get('presentation')
    if not isinstance(presentation, dict) or number(presentation.get('lateral_jitter', 0)) <= 0:
        return 0, 0
    _bootstrap_src()
    from simvltanea.authoring import pixel_placements
    filled = copy.deepcopy(layout)
    for cell in filled['cells']:
        cell.setdefault('fit', 'cover')
        cell.setdefault('focal', ['1/2', '1/2'])
    presentation = filled['presentation']
    presentation.setdefault('overlap_px', 0)
    presentation.setdefault('corner_radius', 0)
    placements = pixel_placements(filled, *canvas)
    return placements[index].raster.overscan


def exact(value) -> Fraction:
    """A schema number as the exact fraction the compositor computes with (no float step)."""
    if isinstance(value, bool):
        raise ValueError(f"not a number: {value!r}")
    try:
        if isinstance(value, (int, str, Fraction)):
            result = Fraction(value)
        elif isinstance(value, float) and math.isfinite(value):
            result = Fraction(str(value))
        else:
            raise ValueError(f"not a number: {value!r}")
    except (ZeroDivisionError, OverflowError) as error:
        raise ValueError(f"not a number: {value!r}") from error
    return result


def snapped(start, length, dimension: int) -> int:
    """Pixels between the two shared edges, each rounded to an even pixel as the compositor does.

    ``start`` and ``length`` are exact fractions (or anything ``exact`` accepts), so a
    rect such as ``741666667/1000000000`` snaps exactly where the compositor's own
    ``pixel_placements`` does.
    """
    def edge(value: Fraction) -> int:
        return 2 * round(value * dimension / 2)
    start, length = exact(start), exact(length)
    return edge(start + length) - edge(start)


def sliced_size(size: tuple[int, int], crop: tuple[float, float] | None,
                align: int = 2) -> tuple[float, float]:
    """The pixels of ``size`` left after the renderer's slice crop.

    The renderer crops with ``in_w*fraction`` written to six decimals, which FFmpeg
    truncates, and then drops an odd width or height to the next even one
    for 4:2:0 sources (``align`` 2, video); stills have no chroma restriction
    (``align`` 1). A crop that collapses to zero pixels is unusable and raises
    ``ValueError``, as FFmpeg rejects it. Without a slice the size is unchanged.
    """
    if crop is None:
        return size
    def kept(pixels: int, fraction: float) -> int:
        result = int(pixels * float(f"{fraction:.6f}")) // align * align
        if result <= 0:
            raise ValueError(f'slice fraction {fraction:g} crops a {pixels}-pixel side to nothing')
        return result
    return kept(size[0], crop[0]), kept(size[1], crop[1])


def panes(state: dict, orientation: str, canvas: tuple[int, int],
          media_root: Path, probe=probe_size) -> list[dict]:
    """One result per cell per candidate clip for ``orientation``.

    ``media_root`` resolves the source ``path`` values, which are relative to
    the composition file's folder by convention; callers pass the composition's
    own directory when the paths are already relative to it. A cell is reported
    for its initial layout and again wherever a ``move`` changes its rect.
    """
    layout = state['layouts'].get(orientation)
    if not isinstance(layout, dict) or not isinstance(layout.get('cells'), list):
        raise ValueError(f'composition has no {orientation} layout with cells')
    sources = {item.get('id'): item for item in state['sources']}
    loops = {item.get('id'): item for item in state['loops']}
    cw, ch = canvas
    crop = slice_fractions(state)
    for index, cell in enumerate(layout['cells'], start=1):
        if loops.get(cell.get('loop')) is None:
            raise ValueError(f'{orientation} cell {index} names unknown loop {cell.get("loop")!r}')
    mapped = [cell.get('loop') for cell in layout['cells']]
    if sorted(map(str, mapped)) != sorted(map(str, loops)):
        raise ValueError(f'{orientation} layout must map every loop exactly once '
                         f'(cells give {mapped!r}, loops are {list(loops)!r})')
    sizes: dict[str, tuple[int, int]] = {}
    results = []
    seen: set = set()
    moments = layout_states(state, orientation)
    for position, (frame, moment) in enumerate(moments):
        start = 0 if frame is None else frame
        end = moments[position + 1][0] if position + 1 < len(moments) else math.inf
        for index, cell in enumerate(moment['cells'], start=1):
            rect = cell.get('rect')
            if not isinstance(rect, list) or len(rect) != 4:
                raise ValueError(f'{orientation} cell {index} has no rect of four numbers')
            loop = loops[cell.get('loop')]
            fit = cell.get('fit', 'cover')
            x, y, w, h = (exact(v) for v in rect)
            margin_x, margin_y = jitter_overscan(moment, canvas, index - 1)
            pane = (snapped(x, w, cw) + 2 * margin_x, snapped(y, h, ch) + 2 * margin_y)
            for clip_id in candidate_sources(state, loop.get('id'), loops, start, end):
                if (index, clip_id, pane, fit) in seen:
                    continue
                seen.add((index, clip_id, pane, fit))
                source = sources.get(clip_id)
                if source is None:
                    raise ValueError(f'loop {loop.get("id")} banks unknown source {clip_id!r}')
                media = Path(source['path'])
                if not media.is_absolute():
                    media = media_root / media
                if clip_id not in sizes:
                    sizes[clip_id] = probe(media)
                size = sizes[clip_id]
                shown = sliced_size(size, crop, 2 if source.get('kind', 'video') == 'video' else 1)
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
    if not math.isfinite(args.limit) or args.limit <= 0:
        print('enlargement_check: --limit must be positive', file=sys.stderr)
        return 2
    sizes = dict(args.size)
    orientations = list(ORIENTATIONS) if args.orientation == 'both' else [args.orientation]
    try:
        lines, failed = check(args.state, orientations, sizes, args.limit, args.media_root)
    except (ValueError, RuntimeError, OSError, ArithmeticError,
            TypeError, KeyError, AttributeError, subprocess.SubprocessError) as error:
        print(f'enlargement_check: {error}', file=sys.stderr)
        return 2
    for line in lines:
        print(line)
    print(f'enlargement_check: {len(lines)} panes, limit {args.limit:g}x -> '
          f'{"FAIL" if failed else "clean"}')
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main())
