"""Shared sound handling for the post-kit clips that take their loops from a chosen library folder.

``library_clips`` reads a ``manifest.json`` + ``clips/`` folder the way ``check_library`` accepts it (and
refuses anything else). ``mix_filter`` builds the FFmpeg filter that loops each given track on its own period and
mixes exactly those tracks into one stereo 48 kHz stream of a fixed length, ready for AAC.
"""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

from tools.publishing.stage_library_site import LibrarySiteError, check_library


class SoundError(RuntimeError):
    """A library or its sound could not be used."""


def library_clips(library: Path) -> list[Path]:
    """The library's clip files in manifest order, after ``check_library`` has validated the folder."""
    library = Path(library)
    try:
        clips = check_library(library)
    except LibrarySiteError as error:
        raise SoundError(f'--library {library}: {error}') from None
    return [library / clip['file'] for clip in clips]


def has_audio(path: Path) -> bool:
    """True when ``path`` carries at least one audio stream."""
    probe = shutil.which('ffprobe')
    if not probe:
        raise SoundError('ffprobe must be on PATH to read the clips\' sound')
    done = subprocess.run([probe, '-v', 'error', '-select_streams', 'a', '-show_entries', 'stream=codec_type',
                           '-of', 'json', str(path)], capture_output=True, text=True)
    if done.returncode != 0:
        raise SoundError(f'ffprobe could not read {path.name}')
    return bool(json.loads(done.stdout).get('streams'))


def picture_period(path: Path) -> float:
    """The clip's picture length in seconds (its video stream, else the container): the period its sound must wrap on."""
    probe = shutil.which('ffprobe')
    if not probe:
        raise SoundError('ffprobe must be on PATH to read the clips\' length')
    for entry in ('stream=duration', 'format=duration'):
        done = subprocess.run([probe, '-v', 'error', *(['-select_streams', 'v:0'] if entry.startswith('stream') else []),
                               '-show_entries', entry, '-of', 'default=nw=1:nk=1', str(path)],
                              capture_output=True, text=True)
        text = done.stdout.strip().splitlines()[0] if done.returncode == 0 and done.stdout.strip() else ''
        try:
            value = float(text)
        except ValueError:
            continue
        if value > 0:
            return value
    raise SoundError(f'ffprobe could not read the length of {path.name}')


def with_audio(paths: list[Path]) -> list[Path]:
    """The tracks of ``paths`` that have sound (a silent loop adds nothing to the mix)."""
    return [path for path in paths if has_audio(path)]


def tempo_chain(rate: float) -> str:
    """``atempo`` filter text for ``rate``: one ``atempo`` in FFmpeg's [0.5, 100] range, else halving steps first."""
    steps = []
    while rate < 0.5:
        steps.append('atempo=0.500000')
        rate *= 2
    steps.append(f'atempo={rate:.6f}')
    return ','.join(steps)


def mix_filter(first_input: int, count: int, seconds: int,
               clocks: list[tuple[float, float]] | None = None, periods: list[float] | None = None) -> str:
    """Filter graph text producing ``[a]``: inputs ``first_input`` .. ``first_input + count - 1`` each looped
    for ``seconds`` s and summed without normalising, as stereo 48 kHz. ``clocks`` gives each track's
    ``(start second, playback rate)`` in its loop, so the sound follows the picture's own loop clock. ``periods``
    gives each loop's picture period in seconds: its sound is padded or trimmed to that before it repeats, so the
    sound wraps when the picture does even if the audio stream is shorter or longer than the video."""
    clocks = clocks or [(0.0, 1.0)] * count
    fit = [f'apad=whole_dur={periods[n]:.6f},atrim=0:{periods[n]:.6f},asetpts=PTS-STARTPTS,' if periods else ''
           for n in range(count)]
    legs = ''.join(f'[{first_input + n}:a]aresample=48000,aformat=channel_layouts=stereo,{fit[n]}'
                   f'aloop=loop=-1:size=2147483647,atrim=start={clocks[n][0]:.6f},asetpts=PTS-STARTPTS,'
                   f'{tempo_chain(clocks[n][1])},atrim=0:{seconds},asetpts=N/SR/TB[t{n}];' for n in range(count))
    joined = ''.join(f'[t{n}]' for n in range(count))
    return f'{legs}{joined}amix=inputs={count}:normalize=0:duration=longest,atrim=0:{seconds},asetpts=N/SR/TB[a]'
