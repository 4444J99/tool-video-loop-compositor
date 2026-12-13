#!/usr/bin/env python3
"""Record the eight loop layouts as moving clips for the post kit.

A still cannot show simultaneous independent loops, so this command renders each layout the Studio
authors for 3, 4, 5 and 6 loops, in portrait and in landscape, as an 8 s MP4. The loops are generated
with FFmpeg's own sources (nothing personal, nothing downloaded) and run on the clocks that
``build_strips`` gives them, so every panel moves on its own period. Rendering is headless and uses the
same FFmpeg export as ``simvltanea.rendering.render_triptych``.

    python3 -m tools.publishing.layout_clips
    python3 -m tools.publishing.layout_clips --output var/work/layout-clips/check
    python3 -m tools.publishing.layout_clips --library path/to/library

With ``--library DIR`` (a ``manifest.json`` + ``clips/`` folder, as ``check_library`` accepts) the loops are the
library's first six clips instead, and each layout carries one AAC track: exactly the sound of the loops on
screen (the first 3, 4, 5 or 6 clips), each looped over the 8 s and mixed. Without it every file is silent.

Every file is H.264 yuv420p, 1080x1350, 24 fps, 8 s, without sound unless ``--library`` is given. A portrait layout fills the frame. A
landscape layout is rendered on a true landscape canvas (1350x1080) and fitted to the width of the 1080x1350
frame with black bars above and below, so it shows the layout as a landscape window shows it.
Output goes to the ignored ``var/work/layout-clips`` by default.

With ``--seamless`` every loop is made to close on itself (played forward, then back) and each loop's rate is set so
it turns a whole number of times in the 8 s file, with the slice off. No panel then jumps mid-clip, and a player
that repeats the file does not jump from its last frame to its first. The default output is unchanged.

``--matched-span`` is the forward-only alternative: each source is cut to the 48- or 64-frame span at 24 fps whose
last frame is closest to its first (mean absolute gray difference), and the loops play that span forward at rate 1
with the slice off, so a panel with a direction does not bounce. A source whose best span still jumps more than
``max(3, 4 x its median frame step)`` is refused and named in the error. ``--seamless`` and ``--matched-span``
cannot be combined.
"""

from __future__ import annotations

import argparse
from fractions import Fraction
import os
import shutil
import statistics
import subprocess
import sys
from pathlib import Path

from tools.paths import REPO_ROOT, WORK_DIR  # (tools.paths puts src on the path)
from tools.publishing import clip_sound, freeze_check
from tools.publishing.post_kit_allowlist import AllowlistError, load_allowlist
from tools.publishing.stage_library_site import LibrarySiteError, check_library
from simvltanea.authoring import StateError, build_strips, resolve_at, save_state, sha256_file

OUTPUT_DIR = WORK_DIR / 'layout-clips'
COUNTS = (3, 4, 5, 6)
ORIENTATIONS = ('portrait', 'landscape')
WIDTH, HEIGHT = 1080, 1350
FPS = 24
SECONDS = 8
SOURCE_SIZE = (540, 540)
NATIVE = {'portrait': (WIDTH, HEIGHT), 'landscape': (HEIGHT, WIDTH)}

# Six distinct moving generators; clip k is the loop k. All run for the whole 8 s and move continuously.
GENERATORS = (
    'mandelbrot=size={w}x{h}:rate=24:start_scale=2.4:end_scale=1.6',
    'gradients=size={w}x{h}:rate=24:seed=3:speed=0.02:c0=#0b6e4f:c1=#f4d35e:c2=#ee964b',
    'life=size={w}x{h}:rate=24:seed=11:ratio=0.2:mold=0:life_color=#c8553d:death_color=#2a6f97',
    'gradients=size={w}x{h}:rate=24:seed=8:speed=0.02:c0=#3d348b:c1=#f7b801:c2=#f35b04:type=radial',
    'mandelbrot=size={w}x{h}:rate=24:start_x=-0.7435669:start_y=0.1314023:start_scale=0.02:end_scale=0.015',
    'gradients=size={w}x{h}:rate=24:seed=13:speed=0.02:c0=#e63946:c1=#a8dadc:c2=#1d3557:type=spiral',
)


class LayoutClipError(RuntimeError):
    """A layout clip could not be made."""


def layout_name(count: int, orientation: str) -> str:
    return f'layout-{count}-{orientation}.mp4'


def all_names() -> tuple[str, ...]:
    return tuple(layout_name(count, orientation) for count in COUNTS for orientation in ORIENTATIONS)


def tool(name: str) -> str:
    found = shutil.which(name)
    if not found:
        raise LayoutClipError(f'{name} must be on PATH to render the layout clips')
    return found


def run(command: list[str]) -> None:
    env = dict(os.environ, PYTHONPATH=os.pathsep.join(filter(None, [str(REPO_ROOT / 'src'), os.environ.get('PYTHONPATH')])))
    done = subprocess.run(command, capture_output=True, text=True, env=env)
    if done.returncode != 0:
        raise LayoutClipError(f'{Path(command[0]).name} failed with exit status {done.returncode}:\n'
                              + '\n'.join(done.stderr.strip().splitlines()[-12:]))


def make_sources(folder: Path) -> list[dict]:
    """Six generated 8 s loops under ``folder/media`` and their hashed state sources."""
    media = folder / 'media'
    media.mkdir(parents=True, exist_ok=True)
    width, height = SOURCE_SIZE
    sources = []
    for index, generator in enumerate(GENERATORS):
        target = media / f'loop-{index + 1}.mp4'
        run([tool('ffmpeg'), '-v', 'error', '-y', '-f', 'lavfi', '-i', generator.format(w=width, h=height),
             '-t', str(SECONDS), '-an', '-c:v', 'libx264', '-preset', 'veryfast', '-threads', '1',
             '-pix_fmt', 'yuv420p', '-map_metadata', '-1', '-fflags', '+bitexact', '-flags', '+bitexact',
             str(target)])
        sources.append(dict(id=f'loop-source-{index + 1}', path=f'media/loop-{index + 1}.mp4',
                            sha256=sha256_file(target), kind='video', duration=str(SECONDS)))
    return sources


def library_sources(library: Path, folder: Path,
                    allowlist: dict[str, str] | None = None) -> tuple[list[dict], list[Path]]:
    """The library's first six clips as hashed state sources under ``folder/media``, and their original files.

    When ``allowlist`` is given, only clips whose id is on the checked-in allowlist
    are eligible, and the selection refuses to fall back to footage that has not been
    reviewed: fewer than ``max(COUNTS)`` allowlisted clips is an error, so every loop
    of every layout clip comes from an identifier that is on the list.
    """
    try:
        listed = check_library(library)
    except LibrarySiteError as error:
        raise clip_sound.SoundError(f'--library {library}: {error}') from None
    paths = [library / clip['file'] for clip in listed]
    if allowlist is not None:
        paired = [(path, clip) for path, clip in zip(paths, listed)
                  if clip['id'] in allowlist]
        paths, listed = (list(column) for column in zip(*paired)) if paired else ([], [])
    if len(paths) < max(COUNTS):
        kind = 'allowlisted ' if allowlist is not None else ''
        raise LayoutClipError(f'--library holds {len(paths)} {kind}clips; the layouts need {max(COUNTS)}')
    media = folder / 'media'
    media.mkdir(parents=True, exist_ok=True)
    sources, originals = [], []
    for index, clip in enumerate(paths[:max(COUNTS)]):
        target = media / f'loop-{index + 1}.mp4'
        shutil.copyfile(clip, target)
        duration = repr(round(clip_sound.picture_period(target), 6))  # the video stream's length, as the state's probe check reads it
        sources.append(dict(id=f'loop-source-{index + 1}', path=f'media/loop-{index + 1}.mp4',
                            sha256=sha256_file(target), kind='video', duration=duration))
        originals.append(target)
    return sources, originals


def frame_count(path: Path) -> int:
    done = subprocess.run([tool('ffprobe'), '-v', 'error', '-count_frames', '-select_streams', 'v:0',
                           '-show_entries', 'stream=nb_read_frames', '-of', 'default=nw=1:nk=1', str(path)],
                          capture_output=True, text=True)
    try:
        return int(done.stdout.strip().splitlines()[0])
    except (IndexError, ValueError):
        raise LayoutClipError(f'ffprobe could not count the frames of {path.name}') from None


MAX_RATE = 8  # the state's own limit on a loop's rate


def close_on_itself(source: Path) -> Fraction:
    """Rewrite ``source`` in place as forward then back, so its last frame leads into its first; return its period.

    The turning frames are not shown twice, so a clip of n frames becomes 2n-2 frames at ``FPS``. Sound, if any,
    is first fitted to the picture (padded or cut to its n frames, less the first frame), then played forward
    and reversed, so its turnaround falls where the picture's does."""
    boomerang = source.with_name(source.stem + '-closed.mp4')
    graph = (f'[0:v]fps={FPS},setsar=1,split[a][b];[a]trim=start_frame=1,setpts=PTS-STARTPTS[f];'
             '[b]reverse,trim=start_frame=1,setpts=PTS-STARTPTS[r];[f][r]concat=n=2:v=1:a=0[v]')
    maps = ['-map', '[v]']
    if clip_sound.has_audio(source):
        length = round(clip_sound.picture_period(source) * FPS) / FPS  # the picture after it is set to FPS
        graph += (f';[0:a]apad=whole_dur={length:.6f},atrim=start={1 / FPS:.6f}:end={length:.6f},asetpts=PTS-STARTPTS,'
                  'asplit[x][y];[y]areverse[ry];[x][ry]concat=n=2:v=0:a=1[a]')
        maps += ['-map', '[a]', '-c:a', 'aac', '-b:a', '128k']
    run([tool('ffmpeg'), '-v', 'error', '-y', '-i', str(source), '-filter_complex', graph, *maps,
         '-c:v', 'libx264', '-preset', 'veryfast', '-crf', '14', '-threads', '1', '-pix_fmt', 'yuv420p',
         '-map_metadata', '-1', '-movflags', '+faststart', str(boomerang)])
    frames = frame_count(boomerang)
    boomerang.replace(source)
    return Fraction(frames, FPS)


def close_sources(sources: list[dict], folder: Path) -> list[dict]:
    """``sources`` with each file under ``folder`` closed on itself, and its hash and period updated."""
    closed = []
    for item in sources:
        path = folder / item['path']
        period = close_on_itself(path)
        closed.append(dict(item, sha256=sha256_file(path), duration=str(period)))
    return closed


def seamless_state(state: dict) -> dict:
    """``state`` with every loop turning a whole number of times in the clip (rate = turns * period / SECONDS)
    and the slice off. ``turns`` is 1, 2 or 3 by loop (fewer for a long source, so the rate stays within
    ``MAX_RATE``), so the panels still move on different clocks."""
    periods = {item['id']: Fraction(item['duration']) for item in state['sources']}
    for index, loop in enumerate(state['loops']):
        period = periods[loop['bank'][0]]
        room = int(MAX_RATE * SECONDS / period)
        if room < 1:
            raise LayoutClipError(f"--seamless: {loop['id']} closes on itself over {float(period):.1f} s, too long to "
                                  f'turn once in {SECONDS} s within the rate limit of {MAX_RATE}; use clips of '
                                  f'{MAX_RATE * SECONDS / 2:.0f} s or less')
        turns = min(1 + index % 3, room)
        loop['rate'] = str(turns * periods[loop['bank'][0]] / SECONDS)
        loop['period'] = str(periods[loop['bank'][0]])
    state['slice'] = {'enabled': False}
    return state


SPAN_LENGTHS = (48, 64)  # candidate span lengths in frames at FPS
SPAN_SIZE = (64, 36)  # gray decode size for span matching; small keeps the scan cheap


def gray_frames(path: Path) -> list[bytes]:
    """The source's picture conformed to ``FPS`` as small gray frames, one bytes object each."""
    width, height = SPAN_SIZE
    done = subprocess.run([tool('ffmpeg'), '-v', 'error', '-i', str(path), '-map', '0:v:0', '-vf',
                           f'fps={FPS},scale={width}:{height},format=gray',
                           '-f', 'rawvideo', '-pix_fmt', 'gray', '-'], capture_output=True)
    if done.returncode != 0:
        raise LayoutClipError(f'ffmpeg could not decode {path.name}:\n'
                              + '\n'.join(done.stderr.decode(errors="replace").strip().splitlines()[-8:]))
    size = width * height
    data = done.stdout
    if not data or len(data) % size:
        raise LayoutClipError(f'ffmpeg decoded no whole frames of {path.name}')
    return [data[i:i + size] for i in range(0, len(data), size)]


def frame_step(first: bytes, second: bytes) -> float:
    """Mean absolute gray difference between two decoded frames."""
    return sum(abs(a - b) for a, b in zip(first, second)) / len(first)


def best_span(frames: list[bytes]) -> tuple[int, int, float]:
    """``(start, length, step)`` of the 48- or 64-frame window whose last frame is closest to its first."""
    best = None
    for length in SPAN_LENGTHS:
        for start in range(len(frames) - length + 1):
            step = frame_step(frames[start], frames[start + length - 1])
            if best is None or step < best[2]:
                best = (start, length, step)
    if best is None:
        raise LayoutClipError(f'a {min(SPAN_LENGTHS)}-frame span does not fit a {len(frames)}-frame source')
    return best


def cut_span(source: Path, target: Path, start: int, length: int) -> None:
    """``target`` holds frames ``start`` .. ``start + length - 1`` of ``source`` at ``FPS``, picture and sound."""
    graph = (f'[0:v]fps={FPS},trim=start_frame={start}:end_frame={start + length},setpts=PTS-STARTPTS[v]')
    maps = ['-map', '[v]']
    if clip_sound.has_audio(source):
        graph += (f';[0:a]atrim=start={start / FPS:.6f}:end={(start + length) / FPS:.6f},'
                  'asetpts=PTS-STARTPTS[a]')
        maps += ['-map', '[a]', '-c:a', 'aac', '-b:a', '128k']
    run([tool('ffmpeg'), '-v', 'error', '-y', '-i', str(source), '-filter_complex', graph, *maps,
         '-c:v', 'libx264', '-preset', 'veryfast', '-crf', '14', '-threads', '1', '-pix_fmt', 'yuv420p',
         '-map_metadata', '-1', '-movflags', '+faststart', str(target)])


def match_source(item: dict, folder: Path) -> dict:
    """Rewrite the source ``item`` names under ``folder`` as its best-matching span; return the updated entry.

    The span is the 48- or 64-frame window at ``FPS`` whose last frame is closest to its first. The source is
    refused, named in the error, when that best step exceeds ``max(3, 4 x the median frame step)``: no span
    then closes cleanly enough to play forward-only."""
    path = folder / item['path']
    frames = gray_frames(path)
    if len(frames) < min(SPAN_LENGTHS):
        raise LayoutClipError(f"--matched-span: {item['id']} ({path.name}) has only {len(frames)} frames at "
                              f'{FPS} fps; a span needs at least {min(SPAN_LENGTHS)}')
    steps = [frame_step(frames[n], frames[n + 1]) for n in range(len(frames) - 1)]
    limit = max(3.0, 4.0 * statistics.median(steps))
    start, length, step = best_span(frames)
    if step > limit:
        raise LayoutClipError(f"--matched-span: {item['id']} ({path.name}) has no {min(SPAN_LENGTHS)}- or "
                              f'{max(SPAN_LENGTHS)}-frame span that closes: best last-to-first step '
                              f'{step:.2f} exceeds {limit:.2f} (3 or 4x its median frame step)')
    target = path.with_name(path.stem + '-span.mp4')
    cut_span(path, target, start, length)
    return dict(item, path=str(Path(item['path']).with_name(target.name)),
                sha256=sha256_file(target), duration=str(Fraction(length, FPS)))


def match_sources(sources: list[dict], folder: Path) -> list[dict]:
    """``sources`` with each file under ``folder`` cut to its best-matching span (``match_source``)."""
    return [match_source(item, folder) for item in sources]


def matched_state(state: dict) -> dict:
    """``state`` with every loop playing its span-cut source forward at rate 1 from the start, slice off."""
    for loop in state['loops']:
        loop['rate'] = '1'
        loop['offset'] = '0'
    state['slice'] = {'enabled': False}
    return state


def add_sound(silent: Path, loops: list[Path], target: Path, clocks: list[tuple[float, float]] | None = None,
              periods: list[float] | None = None) -> None:
    """Copy ``silent``'s picture to ``target`` with the mixed sound of ``loops`` (none with sound: no track).

    ``clocks`` is each loop's ``(start second, rate)`` as the picture plays it, so a sound sits with its panel's picture."""
    keep = [n for n, path in enumerate(loops) if clip_sound.has_audio(path)]
    tracks = [loops[n] for n in keep]
    if not tracks:
        shutil.copyfile(silent, target)
        return
    clocks = None if clocks is None else [clocks[n] for n in keep]
    periods = None if periods is None else [periods[n] for n in keep]
    command = [tool('ffmpeg'), '-v', 'error', '-y', '-i', str(silent)]
    for path in tracks:
        command += ['-i', str(path)]
    command += ['-filter_complex', clip_sound.mix_filter(1, len(tracks), SECONDS, clocks, periods), '-map', '0:v', '-map', '[a]',
                '-c:v', 'copy', '-c:a', 'aac', '-b:a', '128k', '-t', str(SECONDS), '-map_metadata', '-1',
                '-movflags', '+faststart', str(target)]
    run(command)


def render_layout(sources: list[dict], folder: Path, count: int, orientation: str, target: Path,
                  loops: list[Path] | None = None, seamless: bool = False,
                  matched: bool = False) -> None:
    """Render ``count`` loops in ``orientation`` to ``target`` at 1080x1350 (with their mixed sound if ``loops``).

    With ``seamless`` the ``sources`` must already close on themselves (``close_sources``); with ``matched`` they
    must already be cut to their best-matching span (``match_sources``)."""
    state = build_strips(count, 'strips', sources=sources[:count], frames=FPS * SECONDS, fps=FPS)
    if seamless:
        state = seamless_state(state)
    if matched:
        state = matched_state(state)
    state_path = folder / f'state-{count}.json'
    save_state(state, state_path)
    width, height = NATIVE[orientation]
    native = folder / f'native-{count}-{orientation}.mp4'
    run([sys.executable, '-m', 'simvltanea.rendering.render_triptych', '--state', str(state_path),
         '--orientation', orientation, '--width', str(width), '--height', str(height),
         '--preset', 'veryfast', '--crf', '20', '--output', str(native)])
    fit = ('' if orientation == 'portrait' else
           f'scale={WIDTH}:{HEIGHT * WIDTH // width}:flags=lanczos,pad={WIDTH}:{HEIGHT}:0:(oh-ih)/2:black,')
    picture = target if loops is None else folder / f'picture-{count}-{orientation}.mp4'
    run([tool('ffmpeg'), '-v', 'error', '-y', '-i', str(native), '-vf', fit + 'setsar=1,format=yuv420p',
         '-t', str(SECONDS), '-r', str(FPS), '-an', '-c:v', 'libx264', '-preset', 'veryfast', '-crf', '20',
         '-threads', '1', '-pix_fmt', 'yuv420p', '-movflags', '+faststart', str(picture)])
    if loops is not None:
        first = resolve_at(state, 0)['loops']
        clocks = [(float(Fraction(entry['source_offset'])), float(Fraction(entry['rate']))) for entry in first]
        add_sound(picture, loops[:count], target, clocks, [float(Fraction(item['duration'])) for item in sources[:count]])
    freeze_check.check_moving(target, LayoutClipError)


def make_clips(output: Path, work: Path | None = None, library: Path | None = None,
               allowlist: dict[str, str] | None = None, seamless: bool = False,
               matched_span: bool = False) -> list[Path]:
    """Render all eight layouts into ``output``; build files go in ``work``. With ``library`` the loops and their
    sound come from that folder. With ``allowlist`` only allowlisted clip ids are eligible. With ``seamless`` the
    loops close on themselves and turn a whole number of times, so no panel jumps and the file repeats cleanly.
    With ``matched_span`` each loop is cut to its best-matching 48- or 64-frame span and played forward at rate 1."""
    if seamless and matched_span:
        raise LayoutClipError('--seamless and --matched-span cannot be combined')
    work = work or output / '.work'
    if work.exists():
        shutil.rmtree(work)
    work.mkdir(parents=True)
    output.mkdir(parents=True, exist_ok=True)
    if library is None:
        sources, originals = make_sources(work), None
    else:
        sources, originals = library_sources(library, work, allowlist)
    if seamless:
        sources = close_sources(sources, work)
    if matched_span:
        sources = match_sources(sources, work)
        if originals is not None:
            originals = [work / item['path'] for item in sources]
    written = []
    for count in COUNTS:
        for orientation in ORIENTATIONS:
            target = output / layout_name(count, orientation)
            render_layout(sources, work, count, orientation, target, originals, seamless, matched_span)
            written.append(target)
            print(f'wrote {target}', flush=True)
    shutil.rmtree(work)
    return written


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--output', type=Path, default=OUTPUT_DIR,
                        help='Directory for the eight MP4s (default: var/work/layout-clips, ignored by git).')
    parser.add_argument('--library', type=Path, default=None,
                        help='manifest.json + clips/ folder to take the loops and their sound from.')
    parser.add_argument('--allowlist', type=Path, default=None,
                        help='checked-in id-to-description allowlist (default: config/post-kit-allowlist.json).')
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--seamless', action='store_true',
                      help='close each loop on itself (forward and back) and turn it a whole number of times in the 8 s, slice off.')
    mode.add_argument('--matched-span', action='store_true',
                      help='cut each loop to its best-matching 48- or 64-frame span and play it forward at rate 1, slice off.')
    args = parser.parse_args(argv)
    try:
        allowlist = None
        if args.library is not None:
            allowlist_path = args.allowlist or Path(__file__).resolve().parents[2] / 'config' / 'post-kit-allowlist.json'
            allowlist = load_allowlist(allowlist_path)
        make_clips(args.output, library=args.library, allowlist=allowlist, seamless=args.seamless,
                   matched_span=args.matched_span)
    except (LayoutClipError, StateError, clip_sound.SoundError, AllowlistError) as error:
        print(f'layout_clips: error: {error}', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
