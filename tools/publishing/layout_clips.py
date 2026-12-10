#!/usr/bin/env python3
"""Record the eight loop layouts as moving clips for the post kit.

A still cannot show simultaneous independent loops, so this command renders each layout the Studio
authors for 3, 4, 5 and 6 loops, in portrait and in landscape, as an 8 s MP4. The loops are generated
with FFmpeg's own sources (nothing personal, nothing downloaded) and run on the clocks that
``build_strips`` gives them, so every panel moves on its own period. Rendering is headless and uses the
same FFmpeg export as ``simvltanea.rendering.render_triptych``.

    python3 -m tools.publishing.layout_clips
    python3 -m tools.publishing.layout_clips --output var/work/layout-clips/check

Every file is H.264 yuv420p, 1080x1350, 24 fps, 8 s, without sound. A portrait layout fills the frame. A
landscape layout is rendered on a true landscape canvas (1350x1080) and fitted to the width of the 1080x1350
frame with black bars above and below, so it shows the layout as a landscape window shows it.
Output goes to the ignored ``var/work/layout-clips`` by default.
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path

from tools.paths import REPO_ROOT, WORK_DIR  # (tools.paths puts src on the path)
import simvltanea.authoring.composition as composition
from simvltanea.authoring import build_strips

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
                            sha256=composition.sha256_file(target), kind='video', duration=str(SECONDS)))
    return sources


def render_layout(sources: list[dict], folder: Path, count: int, orientation: str, target: Path) -> None:
    """Render ``count`` loops in ``orientation`` to ``target`` at 1080x1350."""
    state = build_strips(count, 'strips', sources=sources[:count], frames=FPS * SECONDS, fps=FPS)
    state_path = folder / f'state-{count}.json'
    composition.save_state(state, state_path)
    width, height = NATIVE[orientation]
    native = folder / f'native-{count}-{orientation}.mp4'
    run([sys.executable, '-m', 'simvltanea.rendering.render_triptych', '--state', str(state_path),
         '--orientation', orientation, '--width', str(width), '--height', str(height),
         '--preset', 'veryfast', '--crf', '20', '--output', str(native)])
    fit = ('' if orientation == 'portrait' else
           f'scale={WIDTH}:{HEIGHT * WIDTH // width}:flags=lanczos,pad={WIDTH}:{HEIGHT}:0:(oh-ih)/2:black,')
    run([tool('ffmpeg'), '-v', 'error', '-y', '-i', str(native), '-vf', fit + 'setsar=1,format=yuv420p',
         '-t', str(SECONDS), '-r', str(FPS), '-an', '-c:v', 'libx264', '-preset', 'veryfast', '-crf', '20',
         '-threads', '1', '-pix_fmt', 'yuv420p', '-movflags', '+faststart', str(target)])


def make_clips(output: Path, work: Path | None = None) -> list[Path]:
    """Render all eight layouts into ``output``; build files go in ``work``."""
    work = work or output / '.work'
    if work.exists():
        shutil.rmtree(work)
    work.mkdir(parents=True)
    output.mkdir(parents=True, exist_ok=True)
    sources = make_sources(work)
    written = []
    for count in COUNTS:
        for orientation in ORIENTATIONS:
            target = output / layout_name(count, orientation)
            render_layout(sources, work, count, orientation, target)
            written.append(target)
            print(f'wrote {target}', flush=True)
    shutil.rmtree(work)
    return written


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--output', type=Path, default=OUTPUT_DIR,
                        help='Directory for the eight MP4s (default: var/work/layout-clips, ignored by git).')
    args = parser.parse_args(argv)
    try:
        make_clips(args.output)
    except (LayoutClipError, composition.StateError) as error:
        print(f'layout_clips: error: {error}', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
