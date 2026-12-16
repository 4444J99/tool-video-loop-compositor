"""Make a frame sheet for the loop restarts of one video (or two), or for a whole clip.

Given a video and the frame numbers where it restarts, the command writes one
PNG holding the three frames before and three frames after every restart, one
restart row per restart, each thumbnail labelled by its frame number. With two
videos (old, new) the old sheet is stacked above the new so a changed post can
be compared at a glance.

``--every N`` tiles every Nth frame of one video instead, each cell labelled
with its frame number, so a whole source clip can be surveyed for where
something enters. It cannot be combined with ``--restarts`` or a second video,
and ``--crop`` is optional in this mode.

A crop ``x,y,width,height`` is applied to every frame before it is placed, so
the sheet can study just the region around the action.

    python3 -m tools.publishing.frame_sheet OLD.mp4 [NEW.mp4] \
        --restarts 120,240 --crop 0,0,480,270 --output sheet.png
    python3 -m tools.publishing.frame_sheet CLIP.mp4 --every 30 \
        --crop 0,0,480,270 --output sheet.png

Requires FFmpeg on PATH.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import queue
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

FFMPEG_TIMEOUT = 300
# Three frames on each side of a restart: the turn is visible from both sides,
# but the restart frame itself sits between the old loop and the new one.
FRAMES_EACH_SIDE = 3
PAD = 8
ROW_HEADER_WIDTH = 140
ROW_GAP = 12
BANNER_HEIGHT = 30
LABEL_HEIGHT = 22
BACKGROUND = 'white'
INK = 'black'
BANNER_FILL = (230, 230, 230)
BORDER = (200, 200, 200)


def parse_restarts(text: str) -> list[int]:
    """Parse ``120,240`` or ``120 240`` into frame numbers."""
    numbers: list[int] = []
    for chunk in text.replace(',', ' ').split():
        try:
            numbers.append(int(chunk))
        except ValueError:
            raise ValueError(f'bad restart frame number: {chunk!r}')
    if not numbers:
        raise ValueError('at least one --restarts frame number is required')
    return numbers


def parse_crop(text: str) -> tuple[int, int, int, int]:
    """Parse ``x,y,width,height``."""
    parts = [part.strip() for part in text.split(',')]
    if len(parts) != 4:
        raise ValueError(f'--crop must be x,y,width,height, got {text!r}')
    try:
        x, y, width, height = (int(part) for part in parts)
    except ValueError:
        raise ValueError(f'--crop values must be integers, got {text!r}')
    if x < 0 or y < 0:
        raise ValueError(f'--crop offset must not be negative, got {text!r}')
    if width <= 0 or height <= 0:
        raise ValueError(f'--crop width and height must be positive, got {text!r}')
    return x, y, width, height


def video_size(path: Path, ffprobe: str | None = None) -> tuple[int, int]:
    """Width and height of the first video stream."""
    ffprobe = ffprobe or shutil.which('ffprobe')
    if not ffprobe:
        raise RuntimeError('ffprobe must be on PATH to build a frame sheet')
    done = subprocess.run([ffprobe, '-v', 'error', '-select_streams', 'v:0', '-show_entries',
                           'stream=width,height', '-of', 'json', str(path)], capture_output=True, text=True)
    if done.returncode != 0:
        raise RuntimeError(f'ffprobe could not read the video of {path.name}')
    streams = json.loads(done.stdout or '{}').get('streams') or []
    if not streams:
        raise RuntimeError(f'ffprobe found no video stream in {path.name}')
    return int(streams[0]['width']), int(streams[0]['height'])


def decode_frames(path: Path, crop: tuple[int, int, int, int] | None, restarts: list[int],
                  ffmpeg: str | None = None, every: int | None = None
                  ) -> tuple[int, dict[int, Image.Image]]:
    """Stream-decode ``path`` and keep only the frames the sheet needs.

    Returns the total frame count and a map of frame index to RGB image holding
    the frames around each of ``restarts`` plus, when ``every`` is given, every
    ``every``-th frame (indexes 0, N, 2N, ...). The crop ``(x, y, w, h)`` is
    applied after conversion to RGB so odd sizes and offsets are exact.
    """
    ffmpeg = ffmpeg or shutil.which('ffmpeg')
    if not ffmpeg:
        raise RuntimeError('ffmpeg must be on PATH to build a frame sheet')
    width, height = video_size(path)
    crop_w, crop_h = width, height
    vf = None
    if crop is not None:
        x, y, crop_w, crop_h = crop
        if x + crop_w > width or y + crop_h > height:
            raise RuntimeError(f'{path.name}: crop {crop} exceeds frame {width}x{height}')
        vf = f'format=rgb24,crop={crop_w}:{crop_h}:{x}:{y}:exact=1'
    # -noautorotate keeps decoded frames at the coded size ffprobe reports,
    # whatever the display rotation; -map 0:v:0 decodes the same first video
    # stream that video_size probed, so crop validation and decoding use one stream.
    command = [ffmpeg, '-hide_banner', '-v', 'error', '-nostdin', '-threads', '2',
               '-noautorotate', '-i', str(path), '-map', '0:v:0']
    if vf is not None:
        command += ['-vf', vf]
    command += ['-fps_mode', 'passthrough', '-f', 'rawvideo', '-pix_fmt', 'rgb24', '-']
    wanted: set[int] = set()
    for restart in restarts:
        wanted.update(frames_around(restart, restart + FRAMES_EACH_SIDE + 1))
    stride = crop_w * crop_h * 3
    kept: dict[int, Image.Image] = {}
    total = 0
    deadline = time.monotonic() + FFMPEG_TIMEOUT
    with tempfile.TemporaryFile() as errors:
        process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=errors)
        assert process.stdout is not None
        chunks: queue.Queue[bytes | None] = queue.Queue(maxsize=8)

        def pump() -> None:
            # A thread works on every platform (selectors cannot poll pipes on
            # Windows) and may block mid-frame; the deadline lives in the consumer
            # and killing ffmpeg unblocks this reader.
            try:
                while True:
                    chunk = process.stdout.read(stride)
                    if len(chunk) < stride:
                        break
                    chunks.put(chunk)
            except (OSError, ValueError):
                pass
            finally:
                try:
                    chunks.put(None, timeout=FFMPEG_TIMEOUT)
                except queue.Full:
                    pass

        reader = threading.Thread(target=pump, daemon=True)
        reader.start()
        try:
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    process.kill()
                    raise RuntimeError(f'ffmpeg timed out decoding {path.name}')
                try:
                    chunk = chunks.get(timeout=remaining)
                except queue.Empty:
                    process.kill()
                    raise RuntimeError(f'ffmpeg timed out decoding {path.name}') from None
                if chunk is None:
                    break
                if total in wanted or (every is not None and total % every == 0):
                    kept[total] = Image.frombytes('RGB', (crop_w, crop_h), chunk)
                total += 1
        except BaseException:
            process.kill()
            process.wait()
            reader.join(timeout=5)
            process.stdout.close()
            raise
        try:
            code = process.wait(timeout=max(deadline - time.monotonic(), 0.001))
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()
            reader.join(timeout=5)
            process.stdout.close()
            raise RuntimeError(f'ffmpeg timed out decoding {path.name}') from None
        reader.join(timeout=5)
        process.stdout.close()
        if code != 0:
            errors.seek(0)
            tail = '\n'.join(errors.read().decode('utf-8', 'replace').strip().splitlines()[-12:])
            raise RuntimeError(f'ffmpeg failed to decode {path.name} (exit {code}):\n{tail}')
    if not total:
        raise RuntimeError(f'ffmpeg found no video frames in {path.name}')
    return total, kept


def frames_around(restart: int, total: int) -> list[int]:
    """Frame indexes shown for one restart: three before, three after, in show order.

    Frames that fall outside the clip are simply absent; the restart frame
    itself sits between the old loop and the new one and is not shown.
    """
    before = [i for i in range(max(0, restart - FRAMES_EACH_SIDE), restart)]
    after = [i for i in range(restart + 1, min(total, restart + FRAMES_EACH_SIDE + 1))]
    return before + after


def _draw_text(draw: ImageDraw.ImageDraw, box: tuple[int, int, int, int], text: str,
               font: ImageFont.ImageFont, image: Image.Image | None = None) -> None:
    left, top, right, bottom = box
    width = draw.textlength(text, font=font)
    ascent, descent = font.getmetrics()
    text_height = ascent + descent
    if width <= right - left or image is None:
        x = left + (right - left - width) / 2
        y = top + (bottom - top - text_height) / 2
        draw.text((x, y), text, font=font, fill=INK)
        return
    # The label is wider than its slot: render it once and scale it down so it
    # stays readable inside the cell instead of spilling into the neighbour or
    # off the sheet edge.
    tmp_w = max(1, int(width))
    tmp_h = max(1, text_height)
    tmp = Image.new('RGB', (tmp_w, tmp_h), BACKGROUND)
    tdraw = ImageDraw.Draw(tmp)
    tdraw.text((0, 0), text, font=font, fill=INK)
    scale = (right - left) / width
    tmp = tmp.resize((right - left, max(1, int(text_height * scale))), Image.LANCZOS)
    ty = top + (bottom - top - tmp.height) // 2
    image.paste(tmp, (left, ty))


def compose(video_frames: list[tuple[str, int, dict[int, Image.Image]]],
            restarts: list[int], banners: list[str | None]) -> Image.Image:
    """Stack the per-restart rows of every video into one sheet image.

    ``banners`` holds one entry per video: ``None`` shows no banner (a single
    video), otherwise the banner text (for example ``'old'`` and ``'new'``).
    """
    font = ImageFont.load_default()
    # Cell size from the first kept frame; a video that kept no frames (for
    # example a one-frame clip at restart 0) falls back to a later video so the
    # sheet still draws. If nothing was retained at all, report it explicitly
    # instead of raising StopIteration.
    cell_w = cell_h = None
    for _, _, frames in video_frames:
        if frames:
            cell_w, cell_h = next(iter(frames.values())).size
            break
    if cell_w is None:
        raise RuntimeError('frame_sheet: no frames were retained for the sheet')
    cell_total = cell_h + LABEL_HEIGHT
    rows_per_video: list[tuple[str | None, list[tuple[int, list[tuple[int, Image.Image]]]]]] = []
    sheet_width = 0
    sheet_height = 0
    for (label, total, frames), banner in zip(video_frames, banners):
        rows: list[tuple[int, list[tuple[int, Image.Image]]]] = []
        for restart in restarts:
            if restart < 0 or restart >= total:
                raise RuntimeError(f'restart frame {restart} is outside 0..{total - 1} for the video')
            rows.append((restart, [(i, frames[i]) for i in frames_around(restart, total)]))
        rows_per_video.append((banner, rows))
        sheet_height += BANNER_HEIGHT if banner else 0
        for _, row_images in rows:
            row_width = PAD + ROW_HEADER_WIDTH + PAD + len(row_images) * cell_w + max(len(row_images) - 1, 0) * PAD
            sheet_width = max(sheet_width, row_width)
            sheet_height += cell_total + ROW_GAP

    sheet = Image.new('RGB', (sheet_width, sheet_height), BACKGROUND)
    draw = ImageDraw.Draw(sheet)
    y = 0
    for banner, rows in rows_per_video:
        if banner:
            draw.rectangle((0, y, sheet_width, y + BANNER_HEIGHT), fill=BANNER_FILL)
            _draw_text(draw, (PAD, y, sheet_width - PAD, y + BANNER_HEIGHT), banner, font)
            y += BANNER_HEIGHT
        for restart, row_images in rows:
            x = PAD
            _draw_text(draw, (x, y, x + ROW_HEADER_WIDTH, y + cell_total), f'restart {restart}', font)
            x += ROW_HEADER_WIDTH + PAD
            for index, frame in row_images:
                # The border sits in the padding gap so the cell pixels stay pristine:
                # PIL draws a 1 px outline inset from the box edges, so the box must
                # start one pixel outside the gap.
                draw.rectangle((x - 2, y - 2, x + cell_w + 2, y + cell_h + 2), outline=BORDER)
                sheet.paste(frame, (x, y))
                label_box = (x, y + cell_h, x + cell_w, y + cell_total)
                draw.rectangle(label_box, fill=BACKGROUND, outline=BORDER)
                _draw_text(draw, label_box, f'frame {index}', font, image=sheet)
                x += cell_w + PAD
            y += cell_total + ROW_GAP
    return sheet


def compose_every(frames: dict[int, Image.Image], step: int) -> Image.Image:
    """Tile the kept frames of one video into a labelled grid, ``step`` frames apart.

    Cells run left to right in frame order, each labelled ``frame N``; the grid
    is as close to square as the frame count allows.
    """
    font = ImageFont.load_default()
    labels = sorted(frames)
    if not labels:
        raise RuntimeError(f'frame_sheet: --every {step} kept no frames')
    cell_w, cell_h = frames[labels[0]].size
    cell_total = cell_h + LABEL_HEIGHT
    cols = max(1, math.ceil(math.sqrt(len(labels))))
    rows = (len(labels) + cols - 1) // cols
    sheet_width = 2 * PAD + cols * cell_w + (cols - 1) * PAD
    sheet_height = 2 * PAD + rows * cell_total + (rows - 1) * PAD
    sheet = Image.new('RGB', (sheet_width, sheet_height), BACKGROUND)
    draw = ImageDraw.Draw(sheet)
    for position, index in enumerate(labels):
        row, col = divmod(position, cols)
        x = PAD + col * (cell_w + PAD)
        y = PAD + row * (cell_total + PAD)
        draw.rectangle((x - 2, y - 2, x + cell_w + 2, y + cell_h + 2), outline=BORDER)
        sheet.paste(frames[index], (x, y))
        label_box = (x, y + cell_h, x + cell_w, y + cell_total)
        draw.rectangle(label_box, fill=BACKGROUND, outline=BORDER)
        _draw_text(draw, label_box, f'frame {index}', font, image=sheet)
    return sheet


def write_png(sheet: Image.Image, output: Path) -> None:
    """Write ``sheet`` to ``output`` atomically, removing the temp file on any failure."""
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(dir=output.parent, suffix='.png', delete=False) as handle:
            temporary = Path(handle.name)
            sheet.save(handle, 'PNG')
        os.replace(temporary, output)
    finally:
        if temporary is not None:
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                pass


def build(videos: list[Path], restarts: list[int], crop: tuple[int, int, int, int] | None,
          ffmpeg: str | None = None, every: int | None = None) -> Image.Image:
    """Decode every video and compose its restart or every-Nth frame sheet."""
    video_frames: list[tuple[str, int, dict[int, Image.Image]]] = []
    for path in videos:
        total, frames = decode_frames(path, crop, restarts, ffmpeg, every)
        video_frames.append((path.stem, total, frames))
    if every is not None:
        return compose_every(video_frames[0][2], every)
    banners: list[str | None] = [None] if len(videos) == 1 else ['old', 'new']
    return compose(video_frames, restarts, banners)


def run(videos: list[Path], restarts: list[int], crop: tuple[int, int, int, int] | None,
        output: Path, every: int | None = None) -> int:
    """Build the sheet and write it to ``output``; return a process exit code."""
    for path in videos:
        if not path.is_file():
            print(f'frame_sheet: file not found: {path}', file=sys.stderr)
            return 2
    output_resolved = output.resolve()
    for path in videos:
        if path.resolve() == output_resolved:
            print(f'frame_sheet: output {output} would overwrite input {path}', file=sys.stderr)
            return 2
    try:
        sheet = build(videos, restarts, crop, every=every)
    except RuntimeError as error:
        print(f'frame_sheet: {error}', file=sys.stderr)
        return 1
    try:
        write_png(sheet, output)
        data = output.read_bytes()
    except OSError as error:
        print(f'frame_sheet: cannot write {output}: {error}', file=sys.stderr)
        return 1
    digest = hashlib.sha256(data).hexdigest()[:16]
    print(f'{output}  {len(data)} bytes  sha256 {digest}')
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog='python3 -m tools.publishing.frame_sheet',
        description=__doc__.splitlines()[0],
    )
    parser.add_argument('videos', type=Path, nargs='+',
                        help='one video, or the old video then the new video')
    parser.add_argument('--restarts', metavar='N[,N...]',
                        help='restart frame numbers, comma or space separated')
    parser.add_argument('--every', type=int, metavar='N',
                        help='tile every Nth frame of one video instead of restart rows')
    parser.add_argument('--crop', metavar='X,Y,W,H',
                        help='crop applied to every frame before it is placed '
                             '(required with --restarts, optional with --every)')
    parser.add_argument('--output', type=Path, required=True, help='sheet PNG to write')
    args = parser.parse_args(argv)
    if len(args.videos) > 2:
        print('frame_sheet: give one video, or an old video then a new video', file=sys.stderr)
        return 2
    if (args.restarts is None) == (args.every is None):
        print('frame_sheet: give exactly one of --restarts or --every', file=sys.stderr)
        return 2
    if args.every is not None and args.every < 1:
        print(f'frame_sheet: --every must be at least 1, got {args.every}', file=sys.stderr)
        return 2
    if args.every is not None and len(args.videos) != 1:
        print('frame_sheet: --every takes one video', file=sys.stderr)
        return 2
    if args.crop is None and args.restarts is not None:
        print('frame_sheet: --crop is required with --restarts', file=sys.stderr)
        return 2
    try:
        restarts = parse_restarts(args.restarts) if args.restarts is not None else []
        crop = parse_crop(args.crop) if args.crop is not None else None
    except ValueError as error:
        print(f'frame_sheet: {error}', file=sys.stderr)
        return 2
    return run(args.videos, restarts, crop, args.output, every=args.every)


if __name__ == '__main__':
    sys.exit(main())
