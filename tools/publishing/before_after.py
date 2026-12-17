"""Write a side-by-side before/after clip from two posts of equal length.

    python3 -m tools.publishing.before_after OLD.mp4 NEW.mp4 --output out.mp4

Writes one clip: the old file on the left, the new file on the right, with the
new file's audio. Output dimensions are even, the write uses faststart, and every ffmpeg
stage runs on at most 2 threads. The clip is encoded to a temporary file and moved into place only
when ffmpeg succeeds, so a failure never touches an existing output. Inputs whose frame counts differ are refused.

Requires FFmpeg and ffprobe on PATH.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import queue
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

FFMPEG_TIMEOUT = 300


def tool(name: str) -> str:
    """Return ``name`` on PATH, or explain plainly that it is missing."""
    found = shutil.which(name)
    if not found:
        raise RuntimeError(f'{name} must be on PATH to build a before/after clip')
    return found


def video_size(path: Path, ffprobe: str | None = None) -> tuple[int, int]:
    """Width and height of the first video stream."""
    ffprobe = ffprobe or tool('ffprobe')
    done = subprocess.run([ffprobe, '-v', 'error', '-select_streams', 'v:0', '-show_entries',
                           'stream=width,height', '-of', 'json', str(path)],
                          capture_output=True, text=True, timeout=FFMPEG_TIMEOUT)
    if done.returncode != 0:
        raise RuntimeError(f'ffprobe could not read the video of {path.name}')
    streams = json.loads(done.stdout or '{}').get('streams') or []
    if not streams:
        raise RuntimeError(f'ffprobe found no video stream in {path.name}')
    return int(streams[0]['width']), int(streams[0]['height'])


def frame_count(path: Path, ffmpeg: str | None = None, ffprobe: str | None = None) -> int:
    """Total frames of the first video stream, counted exactly."""
    ffmpeg = ffmpeg or tool('ffmpeg')
    ffprobe = ffprobe or tool('ffprobe')
    done = subprocess.run([ffprobe, '-v', 'error', '-count_frames', '-select_streams', 'v:0',
                           '-show_entries', 'stream=nb_read_frames', '-of', 'json', str(path)],
                          capture_output=True, text=True, timeout=FFMPEG_TIMEOUT)
    if done.returncode == 0:
        try:
            streams = json.loads(done.stdout or '{}').get('streams') or []
            value = streams[0].get('nb_read_frames') if streams else None
            if value:
                return int(value)
        except (TypeError, ValueError):
            pass
    # Fallback: count decoded frames exactly.
    width, height = video_size(path, ffprobe)
    stride = width * height * 3
    command = [ffmpeg, '-hide_banner', '-v', 'error', '-nostdin', '-threads', '2',
               '-i', str(path), '-map', '0:v:0', '-fps_mode', 'passthrough',
               '-f', 'rawvideo', '-pix_fmt', 'rgb24', '-']
    total = 0
    with tempfile.TemporaryFile() as errors:
        proc = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=errors)
        deadline = time.monotonic() + FFMPEG_TIMEOUT
        chunks: queue.Queue = queue.Queue(maxsize=8)

        def pump() -> None:
            try:
                while True:
                    chunk = proc.stdout.read(1 << 20)
                    chunks.put(chunk)
                    if not chunk:
                        return
            except (OSError, ValueError):
                chunks.put(b'')

        reader = threading.Thread(target=pump, daemon=True)
        reader.start()
        pending = 0
        try:
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise subprocess.TimeoutExpired(command, FFMPEG_TIMEOUT)
                try:
                    chunk = chunks.get(timeout=min(remaining, 1.0))
                except queue.Empty:
                    continue
                if not chunk:
                    break
                pending += len(chunk)
                total += pending // stride
                pending %= stride
            returncode = proc.wait(timeout=max(1.0, deadline - time.monotonic()))
        except BaseException:
            proc.kill()
            proc.wait()
            raise
        finally:
            reader.join(timeout=5)
            proc.stdout.close()
        if returncode != 0:
            errors.seek(0)
            tail = '\n'.join(errors.read().decode('utf-8', 'replace').strip().splitlines()[-12:])
            raise RuntimeError(f'ffmpeg failed to count frames of {path.name} (exit {returncode}):\n{tail}')
    return total


def even(n: int) -> int:
    """The greatest even number not above ``n``."""
    return n // 2 * 2


def build_command(old: Path, new: Path, output: Path, ffmpeg: str) -> list[str]:
    """The ffmpeg command that stacks old left and new right, new audio only."""
    old_w, old_h = video_size(old)
    new_w, new_h = video_size(new)
    common_h = max(even(old_h), even(new_h))
    old_w, new_w = even(old_w), even(new_w)
    old_y = (common_h - even(old_h)) // 2
    new_y = (common_h - even(new_h)) // 2
    filter_complex = (
        f'[0:v]scale={old_w}:{even(old_h)},pad={old_w}:{common_h}:0:{old_y},format=yuv420p[v0];'
        f'[1:v]scale={new_w}:{even(new_h)},pad={new_w}:{common_h}:0:{new_y},format=yuv420p[v1];'
        f'[v0][v1]hstack=inputs=2[v]'
    )
    return [ffmpeg, '-hide_banner', '-v', 'error', '-nostdin', '-y',
            '-threads', '2', '-i', str(old), '-threads', '2', '-i', str(new),
            '-filter_complex_threads', '2', '-filter_complex', filter_complex,
            '-map', '[v]', '-map', '1:a?', '-c:v', 'libx264', '-preset', 'veryfast',
            '-crf', '23', '-pix_fmt', 'yuv420p', '-c:a', 'aac', '-b:a', '128k',
            '-threads', '2', '-movflags', '+faststart', str(output)]


def run(old: Path, new: Path, output: Path) -> int:
    """Build the side-by-side clip; return a process exit code."""
    for path in (old, new):
        if not path.is_file():
            print(f'before_after: file not found: {path}', file=sys.stderr)
            return 2
    output.parent.mkdir(parents=True, exist_ok=True)
    try:
        old_count = frame_count(old)
        new_count = frame_count(new)
    except (RuntimeError, subprocess.TimeoutExpired) as error:
        print(f'before_after: {error}', file=sys.stderr)
        return 1
    if old_count != new_count:
        print(f'before_after: frame counts differ: old {old_count} vs new {new_count}',
              file=sys.stderr)
        return 1
    handle, temp_name = tempfile.mkstemp(prefix='.before-after-', suffix='.mp4',
                                         dir=output.parent)
    os.close(handle)
    temp = Path(temp_name)
    try:
        command = build_command(old, new, temp, tool('ffmpeg'))
        done = subprocess.run(command, capture_output=True, text=True,
                              timeout=FFMPEG_TIMEOUT)
        if done.returncode != 0:
            tail = '\n'.join(done.stderr.strip().splitlines()[-12:])
            print(f'before_after: ffmpeg failed (exit {done.returncode}):\n{tail}',
                  file=sys.stderr)
            return 1
        # Describe our own file: after publication ``output`` may already be another run's.
        data = temp.read_bytes()
        digest = hashlib.sha256(data).hexdigest()[:16]
        os.replace(temp, output)
    except (OSError, RuntimeError, subprocess.TimeoutExpired) as error:
        print(f'before_after: {error}', file=sys.stderr)
        return 1
    finally:
        try:
            temp.unlink(missing_ok=True)
        except OSError:
            pass
    print(f'{output}  {len(data)} bytes  sha256 {digest}')
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog='python3 -m tools.publishing.before_after',
        description=__doc__.splitlines()[0],
    )
    parser.add_argument('old', type=Path, help='the old post clip (goes on the left)')
    parser.add_argument('new', type=Path, help='the new post clip (goes on the right; its audio is used)')
    parser.add_argument('--output', type=Path, required=True, help='MP4 clip to write')
    args = parser.parse_args(argv)
    if args.old.resolve() == args.new.resolve():
        print('before_after: old and new must be different files', file=sys.stderr)
        return 2
    output_resolved = args.output.resolve()
    for path in (args.old, args.new):
        if path.resolve() == output_resolved:
            print(f'before_after: output {args.output} would overwrite input {path}',
                  file=sys.stderr)
            return 2
    return run(args.old, args.new, args.output)


if __name__ == '__main__':
    sys.exit(main())
