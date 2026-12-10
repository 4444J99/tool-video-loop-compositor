"""Flash traces: the small pictures the Studio's viewer-safety guard measures instead of reading video back.

A trace holds every frame of one clip at the clip's own frame cadence (its source rate rounded up, never
below TRACE_FPS and never above MAX_TRACE_FPS, so a 60 fps clip keeps every frame) reduced by area averaging
to a picture whose long side is TRACE_LONG_SIDE pixels (the size the flash meter itself measures), as
8-bit sRGB. In the browser the guard draws, for each video on
show, the trace frame at that video's current time where the video sits (its object-fit crop, panel clip,
opacity and CSS filter) and measures the composed picture with the unchanged FlashMeter and FlashLimiter
(browser.safety.js). No <video> is read back, which on macOS WebKit starved playback (runs 46785097792,
46994284269, 47003260567).

Traces are keyed by the SHA-256 of the clip's bytes and listed, versioned, in ``flash-traces.json`` beside
the library manifest:

    {"schema": "simvltanea.flash-traces/1", "version": 1, "min_fps": 30, "long_side": 72,
     "clips": {"<clip sha256>": {"file": "flash-traces/<clip sha256>.v1.svft", "sha256": "<trace sha256>",
                                  "width": 54, "height": 72, "fps": 30, "frames": 97}}}

A trace file is a 16-byte little-endian header (b'SVFT', version, 0, width u16, height u16, fps u16,
frames u32) followed by frames x height x width x 3 bytes of RGB.

The pinned public library's manifest is digest-pinned and its folder admits only the manifest, clips and
thumbnails, so traces are written beside it when a site is staged (build_studio_site) or by this module's
command line for any admitted library folder copy.
"""

from __future__ import annotations

import argparse
import concurrent.futures
import hashlib
import json
import math
import os
import re
import shutil
import struct
import subprocess
import sys
import threading
import time
from pathlib import Path

TRACE_VERSION = 1
TRACE_FPS = 30  # the lowest trace rate; a faster clip is traced at its own rate
MAX_TRACE_FPS = 120
TRACE_LONG_SIDE = 72  # the flash meter's own measuring picture is 72 x 54
MAGIC = b'SVFT'
HEADER = struct.Struct('<4sBBHHHI')
INDEX_NAME = 'flash-traces.json'
FOLDER = 'flash-traces'
SCHEMA = 'simvltanea.flash-traces/1'
MAX_FRAMES = MAX_TRACE_FPS * 600
MAX_TRACE_BYTES = 24 * 1024 * 1024  # under the Pages 25 MiB file limit  # the library's longest admitted clip is 600 s


class TraceError(ValueError):
    """A clip could not be traced, or a trace or index is not valid."""


def trace_size(width: int, height: int) -> tuple[int, int]:
    """The trace picture for a ``width`` x ``height`` clip: long side TRACE_LONG_SIDE, aspect kept."""
    if not (isinstance(width, int) and isinstance(height, int) and width > 0 and height > 0):
        raise TraceError('clip size must be positive whole pixels')
    if width >= height:
        return TRACE_LONG_SIDE, max(1, round(TRACE_LONG_SIDE * height / width))
    return max(1, round(TRACE_LONG_SIDE * width / height)), TRACE_LONG_SIDE


def ffmpeg_executable(explicit: str | None = None) -> str:
    """``explicit``, else $SIMVLTANEA_FFMPEG, else ``ffmpeg`` on PATH."""
    return explicit or os.environ.get('SIMVLTANEA_FFMPEG') or 'ffmpeg'


def ffprobe_executable(ffmpeg: str | None = None) -> str | None:
    """ffprobe beside an explicit ffmpeg binary, else ``ffprobe`` on PATH when using PATH ffmpeg.

    Bundles such as imageio-ffmpeg ship only ``ffmpeg``. For an explicit binary path, only a real
    sibling counts: falling back to a different PATH ``ffprobe`` would mix toolchains, and treating
    a missing sibling as runnable raised FileNotFoundError and blocked required site builds.
    """
    explicit = ffmpeg or os.environ.get('SIMVLTANEA_FFMPEG')
    if explicit and explicit != 'ffmpeg':
        sibling = Path(explicit).with_name('ffprobe')
        if sibling.is_file() and os.access(sibling, os.X_OK):
            return str(sibling)
        return None
    return shutil.which('ffprobe')


def trace_rate(source_fps: float | None) -> int:
    """The trace rate for a clip of ``source_fps`` (unknown: TRACE_FPS): the rate rounded up, within bounds."""
    if not source_fps or source_fps != source_fps or source_fps <= 0:
        return TRACE_FPS
    return max(TRACE_FPS, min(MAX_TRACE_FPS, math.ceil(source_fps - 0.02)))


def probe_fps(path: Path, ffmpeg: str | None = None) -> float | None:
    """The video stream's frame rate as ffmpeg reports it, or None when it does not say."""
    try:
        # Same local-file-only whitelist as generate_trace: probing must not open remote URLs.
        completed = subprocess.run(
            [ffmpeg_executable(ffmpeg), '-nostdin', '-protocol_whitelist', 'file', '-i', str(path)],
            capture_output=True, check=False, timeout=60)
    except (OSError, subprocess.TimeoutExpired):
        return None
    found = re.search(r'Video:.*?,\s*([0-9.]+)\s*fps', completed.stderr.decode(errors='replace'))
    return float(found.group(1)) if found else None


def _parse_rational(text: str) -> float | None:
    """``num/den`` as a positive float, or None when the ratio is missing or zero."""
    if not text or '/' not in text:
        return None
    try:
        num, den = text.split('/', 1)
        value = float(num) / float(den)
    except (TypeError, ValueError, ZeroDivisionError):
        return None
    return value if value > 0 and value == value else None


def _frame_rates_via_ffprobe(path: Path, ffprobe: str) -> tuple[float, float]:
    """avg_frame_rate and r_frame_rate from ffprobe, or raise TraceError."""
    name = path.name
    try:
        completed = subprocess.run(
            [ffprobe, '-v', 'error', '-protocol_whitelist', 'file', '-select_streams', 'v:0',
             '-show_entries', 'stream=avg_frame_rate,r_frame_rate', '-of', 'csv=p=0', str(path)],
            capture_output=True, check=False, timeout=60)
    except OSError as error:
        raise TraceError(f'{name}: could not run ffprobe ({type(error).__name__})') from None
    except subprocess.TimeoutExpired:
        raise TraceError(f'{name}: ffprobe did not finish in time') from None
    if completed.returncode != 0:
        raise TraceError(f'{name}: ffprobe failed to report frame rates')
    line = completed.stdout.decode(errors='replace').strip().splitlines()[:1]
    if not line:
        raise TraceError(f'{name}: ffprobe reported no frame rates')
    parts = [part.strip() for part in line[0].split(',')]
    if len(parts) < 2:
        raise TraceError(f'{name}: ffprobe frame-rate line is incomplete')
    avg, rate = _parse_rational(parts[0]), _parse_rational(parts[1])
    if not avg or not rate:
        raise TraceError(f'{name}: ffprobe frame rates are unusable')
    return avg, rate


def _frame_rates_via_ffmpeg(path: Path, ffmpeg: str) -> tuple[float, float]:
    """Approximate avg (fps) and r (tbr) from ``ffmpeg -i`` when ffprobe is unavailable."""
    name = path.name
    try:
        completed = subprocess.run(
            [ffmpeg, '-nostdin', '-protocol_whitelist', 'file', '-i', str(path)],
            capture_output=True, check=False, timeout=60)
    except OSError as error:
        raise TraceError(f'{name}: could not run ffmpeg for frame rates ({type(error).__name__})') from None
    except subprocess.TimeoutExpired:
        raise TraceError(f'{name}: ffmpeg frame-rate probe did not finish in time') from None
    text = completed.stderr.decode(errors='replace')
    found = re.search(r'Video:.*?,\s*([0-9.]+)\s*fps(?:,\s*([0-9.]+)\s*tbr)?', text)
    if not found or not found.group(1):
        raise TraceError(f'{name}: ffmpeg reported no frame rates')
    try:
        fps = float(found.group(1))
        tbr = float(found.group(2)) if found.group(2) else None
    except ValueError:
        raise TraceError(f'{name}: ffmpeg frame rates are unusable') from None
    if tbr is None:
        raise TraceError(f'{name}: ffmpeg reported no tbr for frame-rate check')
    if not (fps > 0 and tbr > 0 and fps == fps and tbr == tbr):
        raise TraceError(f'{name}: ffmpeg frame rates are unusable')
    return fps, tbr


def is_variable_frame_rate(path: Path, ffmpeg: str | None = None) -> bool:
    """True when avg and r frame rates disagree (VFR), else False.

    A constant-rate ``fps`` filter would drop brief VFR frames between samples, so those clips
    must not get a trusted trace. Prefer ffprobe when a real binary exists (beside an explicit
    ffmpeg, or on PATH). Otherwise read fps/tbr from ``ffmpeg -i`` (imageio-ffmpeg ships ffmpeg
    only). Probe failure still raises ``TraceError`` so generation cannot publish a trusted
    incomplete trace.
    """
    probe = ffprobe_executable(ffmpeg)
    if probe:
        avg, rate = _frame_rates_via_ffprobe(path, probe)
    else:
        avg, rate = _frame_rates_via_ffmpeg(path, ffmpeg_executable(ffmpeg))
    return abs(avg - rate) / max(avg, rate) > 0.02


def generate_trace(path: Path, width: int, height: int, ffmpeg: str | None = None) -> bytes:
    """Decode ``path`` into a trace (header and RGB frames) at the clip's own cadence.

    Phone-library clips often report disagreeing avg and r rates; refusing them left most of the
    public library untraced and blocked the WebKit gate. A constant-rate ``fps`` filter can still
    miss brief VFR frames — that limitation stays in the notice — but the fixed SVFT format has no
    per-frame timestamps, so measurement for those clips is best-effort rather than absent.
    """
    w, h = trace_size(width, height)
    try:
        if is_variable_frame_rate(path, ffmpeg):
            print(
                f'notice: {path.name} reports disagreeing frame rates; '
                'tracing at a constant rate may miss brief frames',
                file=sys.stderr,
            )
    except TraceError:
        # Probe failure still refuses: a trusted trace needs a usable rate source.
        raise
    rate = trace_rate(probe_fps(path, ffmpeg))
    # Local files only: a playlist disguised as an .mp4 must not make the build runner open other URLs.
    command = [ffmpeg_executable(ffmpeg), '-v', 'error', '-nostdin', '-protocol_whitelist', 'file', '-i', str(path),
               '-an', '-sn', '-vf', f'fps={rate},scale={w}:{h}:flags=area,format=rgb24', '-f', 'rawvideo', '-']
    return pack_trace(w, h, rate, _bounded_output(command, path.name))


def _bounded_output(command: list[str], name: str, timeout: float = 300) -> bytes:
    """ffmpeg's stdout, read in chunks: past the largest publishable trace it is stopped, not buffered."""
    limit = MAX_TRACE_BYTES - HEADER.size
    try:
        process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE)  # nosemgrep
    except OSError as error:
        raise TraceError(f'{name}: ffmpeg could not run ({type(error).__name__})') from None
    chunks: list[bytes] = []
    size = 0
    started = time.monotonic()
    # stderr is drained on a thread so a chatty ffmpeg cannot block on a full pipe while stdout is read.
    errors: list[bytes] = []
    def drain() -> None:
        errors.append(process.stderr.read(4096))
        process.stderr.read()  # discard the rest

    reader = threading.Thread(target=drain, daemon=True)
    reader.start()
    timer = threading.Timer(timeout, process.kill)
    timer.start()
    try:
        while True:
            chunk = process.stdout.read(1 << 20)
            if not chunk:
                break
            size += len(chunk)
            if size > limit:
                process.kill()
                raise TraceError(f'{name}: trace is larger than a published file may be')
            chunks.append(chunk)
        # Normal end of output: ffmpeg may still be tearing down, so wait for it within the time left
        # instead of killing a decoder that has already produced a complete trace.
        try:
            process.wait(timeout=max(1.0, timeout - (time.monotonic() - started)))
        except subprocess.TimeoutExpired:
            raise TraceError(f'{name}: ffmpeg did not exit in time') from None
    finally:
        timer.cancel()
        process.stdout.close()
        if process.poll() is None:
            process.kill()
        process.wait()
        reader.join(5)
        process.stderr.close()

    if process.returncode != 0:
        raise TraceError(f'{name}: ffmpeg failed: {b"".join(errors).decode(errors="replace").strip()[:200]}')
    return b''.join(chunks)


def pack_trace(width: int, height: int, fps: int, pixels: bytes) -> bytes:
    frame = width * height * 3
    if not pixels or len(pixels) % frame:
        raise TraceError('trace pixels are not whole frames')
    frames = len(pixels) // frame
    if HEADER.size + len(pixels) > MAX_TRACE_BYTES:
        raise TraceError('trace is larger than a published file may be')
    if frames > MAX_FRAMES:
        raise TraceError('trace is longer than any admitted clip')
    return HEADER.pack(MAGIC, TRACE_VERSION, 0, width, height, fps, frames) + bytes(pixels)


def parse_trace(data: bytes) -> dict:
    """The header fields and pixels of a trace; raises TraceError when it is not one."""
    if len(data) < HEADER.size:
        raise TraceError('trace is shorter than its header')
    magic, version, _, width, height, fps, frames = HEADER.unpack_from(data)
    if magic != MAGIC or version != TRACE_VERSION:
        raise TraceError('not a version 1 flash trace')
    if not (width and height and fps and frames) or len(data) != HEADER.size + frames * width * height * 3:
        raise TraceError('trace size does not match its header')
    return {'width': width, 'height': height, 'fps': fps, 'frames': frames, 'pixels': memoryview(data)[HEADER.size:]}


def frame_index(trace: dict, seconds: float) -> int:
    """The trace frame on show at media time ``seconds``: a video holds each frame until the next one, so
    the lookup holds too (floor), clamped to the trace. browser.safety.js traceFrameIndex is the same."""
    if not seconds or seconds != seconds or seconds < 0:
        return 0
    return min(trace['frames'] - 1, int(seconds * trace['fps'] + 1e-6))


def frame_pixels(trace: dict, index: int) -> bytes:
    size = trace['width'] * trace['height'] * 3
    return bytes(trace['pixels'][index * size:(index + 1) * size])


def _assets(clips: list[dict]) -> list[dict]:
    out = []
    for clip in clips:
        out.append(clip)
        out.extend(variant for variant in (clip.get('variants') or {}).values() if isinstance(variant, dict))
    return out


def _inside(library: Path, name: object) -> Path:
    """``name`` resolved under ``library``; a path that leaves the folder is refused."""
    if not isinstance(name, str) or not name:
        raise TraceError('manifest asset has no file name')
    root = Path(library).resolve()
    path = (root / name).resolve()
    if root not in path.parents:
        raise TraceError(f'{name}: asset path leaves the library folder')
    return path


def build_traces(library: Path, clips: list[dict] | None = None, ffmpeg: str | None = None, jobs: int | None = None) -> dict:
    """Trace every safely-traceable clip and variant in ``library``; write the traces and the index.

    Clips the constant-rate format cannot represent (variable frame rate, probe failure, decode
    errors) are left untraced so the Studio softens their cuts instead of publishing a trusted
    incomplete picture. A path that leaves the library folder still refuses the whole run.
    ``library`` is a staged library folder (``manifest.json`` and ``clips/``). Returns the index."""
    library = Path(library)
    if clips is None:
        clips = json.loads((library / 'manifest.json').read_text(encoding='utf-8'))['clips']
    assets = _assets(clips)
    (library / FOLDER).mkdir(exist_ok=True)

    def one(asset: dict) -> tuple[str, dict] | None:
        path = _inside(library, asset['file'])
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        try:
            trace = generate_trace(path, asset['width'], asset['height'], ffmpeg)
        except TraceError as error:
            print(f'notice: skipping flash trace for {path.name}: {error}', file=sys.stderr)
            return None
        parsed = parse_trace(trace)
        name = f'{FOLDER}/{digest}.v{TRACE_VERSION}.svft'
        (library / name).write_bytes(trace)
        return digest, {'file': name, 'sha256': hashlib.sha256(trace).hexdigest(), 'width': parsed['width'],
                        'height': parsed['height'], 'fps': parsed['fps'], 'frames': parsed['frames']}

    with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, jobs or os.cpu_count() or 4)) as pool:
        entries = dict(item for item in pool.map(one, assets) if item is not None)
    return write_index(library, entries)


def write_index(library: Path, entries: dict | None = None) -> dict:
    """Write the index for ``entries`` (none: an empty index, so a library without traces still answers
    the Studio's request for it, and every clip is measured as untraced). Returns the index."""
    index = {'schema': SCHEMA, 'version': TRACE_VERSION, 'min_fps': TRACE_FPS, 'long_side': TRACE_LONG_SIDE,
             'clips': dict(sorted((entries or {}).items()))}
    (Path(library) / INDEX_NAME).write_text(json.dumps(index, indent=1, sort_keys=True) + '\n', encoding='utf-8')
    return index


def read_index(library: Path) -> dict:
    """The index in ``library``, with every listed trace checked against its digest and header."""
    library = Path(library)
    index = json.loads((library / INDEX_NAME).read_text(encoding='utf-8'))
    if index.get('schema') != SCHEMA or index.get('version') != TRACE_VERSION or index.get('min_fps') != TRACE_FPS:
        raise TraceError('flash-trace index is not version 1')
    for digest, entry in index['clips'].items():
        data = (library / entry['file']).read_bytes()
        if hashlib.sha256(data).hexdigest() != entry['sha256']:
            raise TraceError(f'{entry["file"]}: digest does not match the index')
        parsed = parse_trace(data)
        if (parsed['width'], parsed['height'], parsed['fps'], parsed['frames']) != (
                entry['width'], entry['height'], entry['fps'], entry['frames']):
            raise TraceError(f'{entry["file"]}: header does not match the index')
        if entry['file'] != f'{FOLDER}/{digest}.v{TRACE_VERSION}.svft':
            raise TraceError(f'{entry["file"]}: not named for its clip')
    return index


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('library', type=Path, help='staged library folder (manifest.json and clips/)')
    parser.add_argument('--ffmpeg', help='ffmpeg executable (default: $SIMVLTANEA_FFMPEG or ffmpeg)')
    parser.add_argument("--jobs", type=int, default=None)
    args = parser.parse_args(argv)
    try:
        index = build_traces(args.library, ffmpeg=args.ffmpeg, jobs=args.jobs)
    except (TraceError, OSError, KeyError, ValueError) as error:
        print(f'refused: {error}', file=sys.stderr)
        return 2
    print(f'traced {len(index["clips"])} clips into {args.library / FOLDER}')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
