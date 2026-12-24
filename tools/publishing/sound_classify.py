"""Label clip sound with Apple's SoundAnalysis classifier and gate on speech and music.

Season reviews keep a small Swift script (``classify.swift``, shipped beside this
module) that runs ``SNClassifySoundRequest`` version 1 over 1 s windows with 0.5
overlap and prints one line per file::

    name.wav windows=15 speechTop=0 maxSpeech=0.084 | water:12 rain:3

This wrapper compiles that script with ``swiftc``, extracts each clip's audio to
48 kHz mono WAV with FFmpeg, runs the classifier once over all of them, parses
the recorded output and applies stated limits:

- **Speech**: fails when ``speechTop`` (windows where speech was the top label)
  is above ``--max-speech-top-windows`` (default 0) or ``maxSpeech`` (the highest
  speech confidence seen) is above ``--max-speech-confidence`` (default 0.27,
  the limit the season builders already use).
- **Music**: fails when ``music`` is the top label in more than
  ``--max-music-share`` of the classified windows (default 0.5, so a stray music
  window in an ambient bed passes but a music-led recording fails).
- A file the classifier could not read, or one that produced fewer than
  ``--min-windows`` windows, fails as unscreened.

The classifier also reports the top labels per file, so horn and other classes
(``air_horn``, ``car_horn``, ``trombone`` ...) stay visible in the report for a
human pass; they are not gated here.

Where ``swiftc`` is absent, or the compile fails because SoundAnalysis is not
available (non-macOS Swift), the check prints a skip notice and exits 0 — the
gate is macOS-only by nature. Requires FFmpeg on PATH for the audio extraction.

    python3 -m tools.publishing.sound_classify clip.mp4 [more.mp4 ...]
"""
from __future__ import annotations

import argparse
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

SAMPLE_RATE = 48000
SPEECH_CONFIDENCE_LIMIT = 0.27
SPEECH_TOP_LIMIT = 0
MUSIC_SHARE_LIMIT = 0.5
MIN_WINDOWS = 1

SWIFT_SOURCE = Path(__file__).resolve().with_name('classify.swift')

LINE = re.compile(
    r'^(?P<name>.*?) windows=(?P<windows>\d+) speechTop=(?P<speech_top>\d+) '
    r'maxSpeech=(?P<max_speech>[\d.]+) (?:peaks=(?P<peaks>\S*) )?\|(?P<tops>.*)$')
TOP_LABEL = re.compile(r'(?P<label>[A-Za-z_]+):(?P<count>\d+)')


def parse_line(line: str) -> dict | None:
    """Parse one classifier output line into counts and top labels, or None."""
    match = LINE.match(line.strip())
    if not match:
        return None
    tops = {m.group('label'): int(m.group('count'))
            for m in TOP_LABEL.finditer(match.group('tops'))}
    return {
        'name': match.group('name'),
        'windows': int(match.group('windows')),
        'speech_top': int(match.group('speech_top')),
        'max_speech': float(match.group('max_speech')),
        'tops': tops,
        'peaks': {label: float(value) for label, value in
                  (pair.split(':') for pair in (match.group('peaks') or '').split(',') if pair)},
    }


def judge(entry: dict, max_speech_confidence: float, max_speech_top: int,
          max_music_share: float, min_windows: int) -> list[str]:
    """The stated-limit findings for one parsed file; empty means it passes."""
    reasons = []
    windows = entry['windows']
    if windows < min_windows:
        reasons.append(f'only {windows} classification windows (need {min_windows})')
    if entry['speech_top'] > max_speech_top:
        reasons.append(f'speech top in {entry["speech_top"]}/{windows} windows '
                       f'(limit {max_speech_top})')
    if entry['max_speech'] > max_speech_confidence:
        reasons.append(f'maxSpeech {entry["max_speech"]:.3f} '
                       f'(limit {max_speech_confidence:g})')
    music = entry['tops'].get('music', 0)
    if windows and music / windows > max_music_share:
        reasons.append(f'music top in {music}/{windows} windows '
                       f'(share limit {max_music_share:g})')
    return reasons


def format_line(entry: dict, reasons: list[str]) -> str:
    """One human-readable report line per classified file."""
    tops = ' '.join(f'{label}:{count}' for label, count in
                    sorted(entry['tops'].items(), key=lambda kv: -kv[1])[:4])
    status = f'FAIL ({"; ".join(reasons)})' if reasons else 'OK'
    return (f"{entry['name']}: windows={entry['windows']} "
            f"speechTop={entry['speech_top']} maxSpeech={entry['max_speech']:.3f} "
            f"music={entry['tops'].get('music', 0)}/{entry['windows']} | {tops}  {status}")


def find_swiftc() -> str | None:
    """The ``swiftc`` on PATH, or None where Swift is absent."""
    return shutil.which('swiftc')


def compile_classifier(workdir: Path, swiftc: str | None = None) -> Path | None:
    """Compile ``classify.swift`` into ``workdir``; None when SoundAnalysis is absent.

    Returns None only when the failure names a missing Apple framework or module;
    any other compile error raises so a broken tool cannot pass as a skip.
    """
    swiftc = swiftc or find_swiftc()
    if not swiftc:
        return None
    machine = workdir / 'classify'
    done = subprocess.run([swiftc, '-O', '-o', str(machine), str(SWIFT_SOURCE)],
                          capture_output=True, text=True, timeout=300)
    if done.returncode == 0:
        return machine
    tail = '\n'.join(done.stderr.strip().splitlines()[-8:])
    if re.search(r"no such module '(?:SoundAnalysis|AVFoundation)'|(?:SoundAnalysis|AVFoundation)[^\n]*(?:not available|unavailable)", tail):
        print(f'sound_classify: skipped — {tail.splitlines()[-1] if tail else "Swift found but SoundAnalysis is unavailable"}',
              file=sys.stderr)
        return None
    raise RuntimeError(f'swiftc failed to compile {SWIFT_SOURCE.name}:\n{tail}')


def extract_wav(path: Path, out: Path, ffmpeg: str | None = None) -> Path:
    """Extract ``path``'s first audio stream to 48 kHz mono WAV at ``out``."""
    ffmpeg = ffmpeg or shutil.which('ffmpeg')
    if not ffmpeg:
        raise RuntimeError('ffmpeg must be on PATH to label clip sound')
    done = subprocess.run(
        [ffmpeg, '-hide_banner', '-v', 'error', '-nostdin', '-threads', '2',
         '-y', '-i', str(path), '-map', '0:a:0', '-vn', '-ac', '1', '-ar', str(SAMPLE_RATE), str(out)],
        capture_output=True, timeout=300)
    if done.returncode != 0:
        tail = '\n'.join(done.stderr.decode('utf-8', 'replace').strip().splitlines()[-8:])
        raise RuntimeError(f'ffmpeg failed to decode {path.name} (exit {done.returncode}):\n{tail}')
    return out


def run(paths: list[Path], workdir: Path | None = None,
        swiftc: str | None = None, ffmpeg: str | None = None,
        max_speech_confidence: float = SPEECH_CONFIDENCE_LIMIT,
        max_speech_top: int = SPEECH_TOP_LIMIT,
        max_music_share: float = MUSIC_SHARE_LIMIT,
        min_windows: int = MIN_WINDOWS) -> tuple[list[str], bool]:
    """Classify ``paths``, print one line per file, return ``(lines, failed)``.

    Returns ``([], False)`` with a skip notice when swiftc or SoundAnalysis is
    absent, so callers on non-macOS hosts pass cleanly.
    """
    if workdir is None:
        workdir = Path(tempfile.mkdtemp(prefix='sound-classify-'))
        own = True
    else:
        own = False
        workdir.mkdir(parents=True, exist_ok=True)
    try:
        machine = compile_classifier(workdir, swiftc)
        if machine is None:
            return [], False
        wavs = []
        names = {}
        for index, path in enumerate(paths):
            wav = workdir / f'{index:03d}.wav'
            extract_wav(path, wav, ffmpeg)
            wavs.append(wav)
            names[wav.name] = path.name
        done = subprocess.run([str(machine), *map(str, wavs)],
                              capture_output=True, text=True, timeout=1800)
        if done.returncode != 0:
            tail = '\n'.join(done.stderr.strip().splitlines()[-8:])
            raise RuntimeError(f'classify exited {done.returncode}:\n{tail}')
        lines, failed = [], False
        entries = [parse_line(line) for line in done.stdout.splitlines()]
        for raw, entry in zip(done.stdout.splitlines(), entries):
            if entry is None:
                if raw.strip():
                    shown = raw.strip()
                    for wav_name, clip_name in names.items():
                        shown = shown.replace(str(workdir / wav_name), clip_name)
                    lines.append(f'{shown}  FAIL (unparsed classifier output)')
                    failed = True
                continue
            entry['name'] = names.get(entry['name'], entry['name'])
            reasons = judge(entry, max_speech_confidence, max_speech_top,
                            max_music_share, min_windows)
            lines.append(format_line(entry, reasons))
            failed = failed or bool(reasons)
        return lines, failed
    finally:
        if own:
            shutil.rmtree(workdir, ignore_errors=True)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog='python3 -m tools.publishing.sound_classify',
        description='Label clip sound with Apple SoundAnalysis and fail on speech '
                    'or music above the stated limits.',
    )
    parser.add_argument('clips', type=Path, nargs='+',
                        help='video or audio clips to classify')
    parser.add_argument('--max-speech-confidence', type=float,
                        default=SPEECH_CONFIDENCE_LIMIT, metavar='X',
                        help=f'highest speech confidence allowed (default {SPEECH_CONFIDENCE_LIMIT:g})')
    parser.add_argument('--max-speech-top-windows', type=int,
                        default=SPEECH_TOP_LIMIT, metavar='N',
                        help=f'speech top-label windows allowed per file (default {SPEECH_TOP_LIMIT})')
    parser.add_argument('--max-music-share', type=float,
                        default=MUSIC_SHARE_LIMIT, metavar='SHARE',
                        help=f'music top-label share of windows allowed (default {MUSIC_SHARE_LIMIT:g})')
    parser.add_argument('--min-windows', type=int, default=MIN_WINDOWS, metavar='N',
                        help=f'minimum classification windows per file (default {MIN_WINDOWS})')
    args = parser.parse_args(argv)
    for clip in args.clips:
        if not clip.is_file():
            print(f'sound_classify: file not found: {clip}', file=sys.stderr)
            return 2
    if not 0.0 <= args.max_speech_confidence <= 1.0 \
            or not 0.0 <= args.max_music_share <= 1.0 \
            or args.max_speech_top_windows < 0 or args.min_windows < 0:
        print('sound_classify: limits must be non-negative and shares within [0, 1]',
              file=sys.stderr)
        return 2
    try:
        lines, failed = run(args.clips,
                            max_speech_confidence=args.max_speech_confidence,
                            max_speech_top=args.max_speech_top_windows,
                            max_music_share=args.max_music_share,
                            min_windows=args.min_windows)
    except RuntimeError as error:
        print(f'sound_classify: {error}', file=sys.stderr)
        return 1
    for line in lines:
        print(line)
    if not lines:
        print('sound_classify: skipped — no files classified '
              '(swiftc or SoundAnalysis unavailable)', file=sys.stderr)
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main())
