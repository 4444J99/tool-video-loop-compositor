"""Tests for the frame sheet command on generated, numbered clips.

Requires FFmpeg; a missing tool fails, nothing skips. Clips are encoded
losslessly so every frame decodes exactly as generated, which lets the tests
check that the command chooses exactly the frames around each restart.
"""
from __future__ import annotations

import io
import shutil
import sys
import tempfile
import time
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

import tools.paths  # noqa: F401 - puts src/ on sys.path for a checkout without an install
from PIL import Image, ImageColor, ImageDraw, ImageFont
from simvltanea import subprocess_retry as retry
from tools.publishing import frame_sheet as fs

WIDTH, HEIGHT = 64, 64
FPS = 10
TOTAL_FRAMES = 96
FONT = ImageFont.load_default()
FOLDER = Path(tempfile.gettempdir())


def numbered_frame(index: int) -> Image.Image:
    """One 64x64 frame showing its own number in the centre."""
    img = Image.new('RGB', (WIDTH, HEIGHT), 'white')
    draw = ImageDraw.Draw(img)
    text = str(index)
    width = draw.textlength(text, font=FONT)
    ascent, descent = FONT.getmetrics()
    draw.text(((WIDTH - width) / 2, (HEIGHT - ascent - descent) / 2), text, font=FONT, fill='black')
    return img


def all_frames() -> list[Image.Image]:
    return [numbered_frame(i) for i in range(TOTAL_FRAMES)]


def encode_clip(name: str, frames: list[Image.Image]) -> Path:
    """Mux RGB frames into a lossless FFV1 MKV so they decode exactly."""
    target = FOLDER / name
    raw = b''.join(frame.tobytes() for frame in frames)
    retry.run(
        ['ffmpeg', '-v', 'error', '-y', '-threads', '2',
         '-f', 'rawvideo', '-pix_fmt', 'rgb24', '-s', f'{WIDTH}x{HEIGHT}', '-r', str(FPS),
         '-i', 'pipe:0',
         '-c:v', 'ffv1', '-level', '3',
         str(target)],
        input=raw, check=True, capture_output=True,
    )
    return target


def decode_mp4(path: Path) -> list[Image.Image]:
    done = retry.run(
        ['ffmpeg', '-v', 'error', '-nostdin', '-i', str(path), '-fps_mode', 'passthrough',
         '-f', 'rawvideo', '-pix_fmt', 'rgb24', '-'],
        check=True, capture_output=True,
    )
    stride = WIDTH * HEIGHT * 3
    return [Image.frombytes('RGB', (WIDTH, HEIGHT), done.stdout[offset:offset + stride])
            for offset in range(0, len(done.stdout) - stride + 1, stride)]


def run_cli(*args: object) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = fs.main([str(a) for a in args])
    return code, out.getvalue(), err.getvalue()


class UnitTests(unittest.TestCase):
    def test_frames_around_picks_three_on_each_side(self):
        self.assertEqual(fs.frames_around(30, TOTAL_FRAMES), [27, 28, 29, 31, 32, 33])

    def test_frames_around_drops_missing_frames_at_the_edges(self):
        self.assertEqual(fs.frames_around(0, TOTAL_FRAMES), [1, 2, 3])
        self.assertEqual(fs.frames_around(1, TOTAL_FRAMES), [0, 2, 3, 4])
        self.assertEqual(fs.frames_around(TOTAL_FRAMES - 1, TOTAL_FRAMES),
                         [TOTAL_FRAMES - 4, TOTAL_FRAMES - 3, TOTAL_FRAMES - 2])
        self.assertEqual(fs.frames_around(TOTAL_FRAMES - 2, TOTAL_FRAMES),
                         [TOTAL_FRAMES - 5, TOTAL_FRAMES - 4, TOTAL_FRAMES - 3, TOTAL_FRAMES - 1])

    def test_parse_restarts(self):
        self.assertEqual(fs.parse_restarts('30,60'), [30, 60])
        self.assertEqual(fs.parse_restarts('30 60'), [30, 60])
        self.assertEqual(fs.parse_restarts(' 30 , 60 '), [30, 60])
        with self.assertRaises(ValueError):
            fs.parse_restarts('30,abc')

    def test_parse_crop(self):
        self.assertEqual(fs.parse_crop('0,0,64,64'), (0, 0, 64, 64))
        self.assertEqual(fs.parse_crop(' 2 , 4 , 10 , 20 '), (2, 4, 10, 20))
        for bad in ('0,0,64', '0,0,0,64', '0,0,64,-1', '-1,0,64,64', 'a,b,c,d'):
            with self.assertRaises(ValueError):
                fs.parse_crop(bad)


class NumberedFrameClipTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        global FOLDER
        FOLDER = Path(tempfile.mkdtemp(prefix='frame-sheet-'))
        cls.addClassCleanup(shutil.rmtree, FOLDER, ignore_errors=True)
        frames = all_frames()
        frames_new = [numbered_frame(index + 100) for index in range(TOTAL_FRAMES)]
        cls.clip = encode_clip('numbered.mkv', frames)
        cls.clip_new = encode_clip('numbered-new.mkv', frames_new)
        decoded = decode_mp4(cls.clip)
        assert len(decoded) == TOTAL_FRAMES, (len(decoded), TOTAL_FRAMES)
        for index, frame in enumerate(decoded):
            assert frame.tobytes() == numbered_frame(index).tobytes(), index

    def run_command(self, *args: object) -> tuple[int, str, str]:
        return run_cli(*args)

    def expected_sheet(self, restarts: list[int], videos: int = 1) -> tuple[int, int]:
        """The exact sheet size the command must produce for this layout."""
        rows = len(restarts)
        row_total = HEIGHT + fs.LABEL_HEIGHT + fs.ROW_GAP
        height = videos * rows * row_total
        if videos == 2:
            height += 2 * fs.BANNER_HEIGHT
        widest = max(len(fs.frames_around(r, TOTAL_FRAMES)) for r in restarts)
        width = (fs.PAD + fs.ROW_HEADER_WIDTH + fs.PAD
                 + widest * WIDTH + max(widest - 1, 0) * fs.PAD)
        return width, height

    def block_offset(self, block: int, n_rows: int, videos: int) -> int:
        """Vertical offset of video block ``block`` (0-based) within the sheet."""
        if videos == 1:
            return 0
        row_total = HEIGHT + fs.LABEL_HEIGHT + fs.ROW_GAP
        return block * (fs.BANNER_HEIGHT + n_rows * row_total) + fs.BANNER_HEIGHT

    def cell_rect(self, row: int, cell: int, y_offset: int = 0) -> tuple[int, int, int, int]:
        """The thumbnail rectangle of one cell (row, cell index within the row)."""
        row_total = HEIGHT + fs.LABEL_HEIGHT + fs.ROW_GAP
        x = fs.PAD + fs.ROW_HEADER_WIDTH + fs.PAD + cell * (WIDTH + fs.PAD)
        y = y_offset + row * row_total
        return x, y, x + WIDTH, y + HEIGHT

    def test_one_video_writes_the_frames_around_each_restart(self):
        output = FOLDER / 'sheet.png'
        code, out, err = self.run_command(self.clip, '--restarts', '30,60',
                                          '--crop', f'0,0,{WIDTH},{HEIGHT}', '--output', output)
        self.assertEqual(code, 0, out + err)
        self.assertTrue(output.is_file())
        self.assertEqual(Image.open(output).size, self.expected_sheet([30, 60]))
        sheet = Image.open(output)
        # Row 0 is restart 30: frames 27, 28, 29, 31, 32, 33.
        for cell, index in enumerate([27, 28, 29, 31, 32, 33]):
            self.assertEqual(sheet.crop(self.cell_rect(0, cell)).tobytes(),
                             numbered_frame(index).tobytes())
        # Row 1 is restart 60: frames 57, 58, 59, 61, 62, 63.
        for cell, index in enumerate([57, 58, 59, 61, 62, 63]):
            self.assertEqual(sheet.crop(self.cell_rect(1, cell)).tobytes(),
                             numbered_frame(index).tobytes())

    def test_edge_restart_shows_only_the_frames_that_exist(self):
        output = FOLDER / 'edge.png'
        code, _, err = self.run_command(self.clip, '--restarts', '0', '--crop',
                                        f'0,0,{WIDTH},{HEIGHT}', '--output', output)
        self.assertEqual(code, 0, err)
        sheet = Image.open(output)
        self.assertEqual(sheet.size, self.expected_sheet([0]))
        for cell, index in enumerate([1, 2, 3]):
            self.assertEqual(sheet.crop(self.cell_rect(0, cell)).tobytes(),
                             numbered_frame(index).tobytes())

    def test_two_videos_stack_old_above_new(self):
        output = FOLDER / 'two.png'
        code, _, err = self.run_command(self.clip, self.clip_new, '--restarts', '30',
                                        '--crop', f'0,0,{WIDTH},{HEIGHT}', '--output', output)
        self.assertEqual(code, 0, err)
        sheet = Image.open(output)
        self.assertEqual(sheet.size, self.expected_sheet([30], videos=2))
        n_rows = 1
        row_total = HEIGHT + fs.LABEL_HEIGHT + fs.ROW_GAP
        top_offset = self.block_offset(0, n_rows, videos=2)
        bottom_offset = self.block_offset(1, n_rows, videos=2)
        for cell, index in enumerate([27, 28, 29, 31, 32, 33]):
            top = sheet.crop(self.cell_rect(0, cell, top_offset)).tobytes()
            below = sheet.crop(self.cell_rect(0, cell, bottom_offset)).tobytes()
            self.assertEqual(top, numbered_frame(index).tobytes(),
                             f'old block cell {cell} must show the old clip')
            self.assertEqual(below, numbered_frame(index + 100).tobytes(),
                             f'new block cell {cell} must show the new clip')

    def test_rerun_reproduces_the_same_cells(self):
        first = FOLDER / 'first.png'
        second = FOLDER / 'second.png'
        for path in (first, second):
            code, _, err = self.run_command(self.clip, '--restarts', '30,60,90',
                                            '--crop', f'0,0,{WIDTH},{HEIGHT}', '--output', path)
            self.assertEqual(code, 0, err)
        sheet_a, sheet_b = Image.open(first), Image.open(second)
        self.assertEqual(sheet_a.size, sheet_b.size)
        restarts = [30, 60, 90]
        for row, restart in enumerate(restarts):
            for cell, index in enumerate(fs.frames_around(restart, TOTAL_FRAMES)):
                self.assertEqual(
                    sheet_a.crop(self.cell_rect(row, cell)).tobytes(),
                    sheet_b.crop(self.cell_rect(row, cell)).tobytes(),
                    f'restart {restart} cell {cell}',
                )

    def test_crop_takes_the_given_region(self):
        output = FOLDER / 'cropped.png'
        code, _, err = self.run_command(self.clip, '--restarts', '5', '--crop', '8,8,16,16',
                                        '--output', output)
        self.assertEqual(code, 0, err)
        sheet = Image.open(output)
        # Restart 5 shows six frames: 2, 3, 4, 6, 7, 8, each cropped to 16x16.
        self.assertEqual(sheet.size,
                         (fs.PAD + fs.ROW_HEADER_WIDTH + fs.PAD + 6 * 16 + 5 * fs.PAD,
                          16 + fs.LABEL_HEIGHT + fs.ROW_GAP))
        base = self.cell_rect(0, 0)
        self.assertEqual(sheet.crop((base[0], base[1], base[0] + 16, base[1] + 16)).size, (16, 16))
        uncropped = FOLDER / 'uncropped.png'
        code, _, err = self.run_command(self.clip, '--restarts', '5', '--crop',
                                        f'0,0,{WIDTH},{HEIGHT}', '--output', uncropped)
        self.assertEqual(code, 0, err)
        self.assertGreater(Image.open(uncropped).size[0], sheet.size[0])

    def test_missing_file(self):
        code, _, err = self.run_command(FOLDER / 'missing.mp4', '--restarts', '5', '--crop', '0,0,1,1',
                                        '--output', FOLDER / 'out.png')
        self.assertEqual(code, 2)
        self.assertIn('file not found', err)

    def test_restart_outside_the_clip_fails(self):
        code, _, err = self.run_command(self.clip, '--restarts', str(TOTAL_FRAMES), '--crop',
                                        f'0,0,{WIDTH},{HEIGHT}', '--output', FOLDER / 'out.png')
        self.assertEqual(code, 1)
        self.assertIn('outside', err)

    def test_bad_arguments_fail(self):
        code, _, err = self.run_command(self.clip, '--restarts', 'abc', '--crop', '0,0,1,1',
                                        '--output', FOLDER / 'out.png')
        self.assertEqual(code, 2, err)
        code, _, err = self.run_command(self.clip, self.clip, self.clip, '--restarts', '5', '--crop',
                                        f'0,0,{WIDTH},{HEIGHT}', '--output', FOLDER / 'out.png')
        self.assertEqual(code, 2)
        code, _, err = self.run_command(self.clip, '--restarts', '5', '--crop', 'not-a-crop',
                                        '--output', FOLDER / 'out.png')
        self.assertEqual(code, 2, err)

    def test_decoder_keeps_only_the_frames_around_the_restarts(self):
        total, kept = fs.decode_frames(self.clip, None, [30, 60])
        self.assertEqual(total, TOTAL_FRAMES)
        self.assertEqual(sorted(kept), [27, 28, 29, 31, 32, 33, 57, 58, 59, 61, 62, 63])

    def test_odd_crop_keeps_the_requested_geometry(self):
        total, kept = fs.decode_frames(self.clip, (1, 1, 31, 31), [30])
        self.assertEqual(total, TOTAL_FRAMES)
        self.assertEqual(kept[29].size, (31, 31))
        self.assertEqual(kept[29].tobytes(), numbered_frame(29).crop((1, 1, 32, 32)).tobytes())

    def test_labels_show_frame_numbers_not_object_reprs(self):
        output = FOLDER / 'labels.png'
        code, _, err = self.run_command(self.clip, '--restarts', '30', '--crop',
                                        f'0,0,{WIDTH},{HEIGHT}', '--output', output)
        self.assertEqual(code, 0, err)
        sheet = Image.open(output)
        label = sheet.crop((fs.PAD + fs.ROW_HEADER_WIDTH + fs.PAD, HEIGHT,
                            fs.PAD + fs.ROW_HEADER_WIDTH + fs.PAD + WIDTH, HEIGHT + fs.LABEL_HEIGHT))
        expected = Image.new('RGB', (WIDTH, fs.LABEL_HEIGHT), fs.BACKGROUND)
        draw = ImageDraw.Draw(expected)
        fs._draw_text(draw, (0, 0, WIDTH, fs.LABEL_HEIGHT), 'frame 27', FONT)
        inner = (3, 3, WIDTH - 3, fs.LABEL_HEIGHT - 3)
        self.assertEqual(label.crop(inner).tobytes(), expected.crop(inner).tobytes())

    def test_output_that_is_a_directory_returns_exit_code_one(self):
        parent = Path(tempfile.mkdtemp(dir=FOLDER))
        target = parent / 'output_is_a_directory'
        target.mkdir()
        code, _, err = self.run_command(self.clip, '--restarts', '5', '--crop',
                                        f'0,0,{WIDTH},{HEIGHT}', '--output', target)
        self.assertEqual(code, 1, err)
        self.assertIn('cannot write', err)
        self.assertEqual([p.name for p in parent.iterdir()], ['output_is_a_directory'])
        self.assertEqual(list(target.iterdir()), [])

    def fake_ffmpeg(self, body: str) -> str:
        script = Path(tempfile.mkdtemp(dir=FOLDER)) / 'fake_ffmpeg.py'
        script.write_text(f'#!{sys.executable}\nimport sys, time\n{body}\n')
        script.chmod(0o755)
        return str(script)

    def test_ffmpeg_stalling_mid_frame_times_out(self):
        fake = self.fake_ffmpeg('sys.stdout.buffer.write(b"x"); sys.stdout.buffer.flush(); time.sleep(60)')
        original = fs.FFMPEG_TIMEOUT
        fs.FFMPEG_TIMEOUT = 1
        try:
            started = time.monotonic()
            with self.assertRaisesRegex(RuntimeError, 'timed out'):
                fs.decode_frames(self.clip, (0, 0, WIDTH, HEIGHT), [5], ffmpeg=fake)
            self.assertLess(time.monotonic() - started, 10)
        finally:
            fs.FFMPEG_TIMEOUT = original

    def test_ffmpeg_that_stops_after_its_frames_without_exiting_times_out(self):
        frame = WIDTH * HEIGHT * 3
        fake = self.fake_ffmpeg(f'sys.stdout.buffer.write(b"\\0" * {frame} * 3); sys.stdout.buffer.flush(); time.sleep(60)')
        original = fs.FFMPEG_TIMEOUT
        fs.FFMPEG_TIMEOUT = 1
        try:
            started = time.monotonic()
            with self.assertRaisesRegex(RuntimeError, 'timed out'):
                fs.decode_frames(self.clip, (0, 0, WIDTH, HEIGHT), [1], ffmpeg=fake)
            self.assertLess(time.monotonic() - started, 10)
        finally:
            fs.FFMPEG_TIMEOUT = original

    def test_failed_png_save_removes_the_partial_temporary_file(self):
        folder = Path(tempfile.mkdtemp(dir=FOLDER))
        sheet = Image.new('RGB', (4, 4))

        def failing_save(handle, *_args, **_kwargs):
            handle.write(b'partial')
            raise OSError('disk full')

        sheet.save = failing_save  # type: ignore[method-assign]
        with self.assertRaises(OSError):
            fs.write_png(sheet, folder / 'out.png')
        self.assertEqual(list(folder.iterdir()), [])

    def test_wide_label_in_a_short_slot_keeps_all_its_glyph_rows(self):
        draw = ImageDraw.Draw(Image.new('RGB', (4, 4)))
        ascent, descent = FONT.getmetrics()
        width = int(draw.textlength('frame 27', font=FONT))
        canvas = Image.new('RGB', (width + 20, ascent + descent + 10), fs.BACKGROUND)
        slot = (10, 5, 10 + width // 2, 5 + ascent + descent)
        fs._draw_text(ImageDraw.Draw(canvas), slot, 'frame 27', FONT, image=canvas)
        background = ImageColor.getrgb(fs.BACKGROUND) if isinstance(fs.BACKGROUND, str) else fs.BACKGROUND

        def strong(pixel):
            return max(abs(pixel[i] - background[i]) for i in range(3)) > 60

        rows = {y for y in range(canvas.height) for x in range(canvas.width)
                if strong(canvas.getpixel((x, y)))}
        # The full label spans about nine glyph rows; halved it still needs more than the
        # two descender-free rows left when the text was drawn at the wrong anchor.
        self.assertGreaterEqual(len(rows), 4)

    def every_cell_rect(self, position: int, cols: int,
                        cell_w: int = WIDTH, cell_h: int = HEIGHT) -> tuple[int, int, int, int]:
        """The thumbnail rectangle of grid cell ``position`` in an --every sheet."""
        cell_total = cell_h + fs.LABEL_HEIGHT
        row, col = divmod(position, cols)
        x = fs.PAD + col * (cell_w + fs.PAD)
        y = fs.PAD + row * (cell_total + fs.PAD)
        return x, y, x + cell_w, y + cell_h

    def test_every_tiles_every_nth_frame_of_the_whole_clip(self):
        output = FOLDER / 'every.png'
        code, out, err = self.run_command(self.clip, '--every', '10', '--output', output)
        self.assertEqual(code, 0, out + err)
        sheet = Image.open(output)
        indexes = list(range(0, TOTAL_FRAMES, 10))
        self.assertEqual(len(indexes), 10)
        cols = 4  # ceil(sqrt(10))
        self.assertEqual(sheet.size,
                         (2 * fs.PAD + cols * WIDTH + (cols - 1) * fs.PAD,
                          2 * fs.PAD + 3 * (HEIGHT + fs.LABEL_HEIGHT) + 2 * fs.PAD))
        for position, index in enumerate(indexes):
            self.assertEqual(sheet.crop(self.every_cell_rect(position, cols)).tobytes(),
                             numbered_frame(index).tobytes(), f'cell {position} must be frame {index}')

    def test_every_honours_crop_and_is_optional(self):
        output = FOLDER / 'every-crop.png'
        code, _, err = self.run_command(self.clip, '--every', '30', '--crop', '8,8,16,16',
                                        '--output', output)
        self.assertEqual(code, 0, err)
        sheet = Image.open(output)
        indexes = list(range(0, TOTAL_FRAMES, 30))
        cols = 2  # ceil(sqrt(3))
        self.assertEqual(sheet.size,
                         (2 * fs.PAD + cols * 16 + (cols - 1) * fs.PAD,
                          2 * fs.PAD + 2 * (16 + fs.LABEL_HEIGHT) + fs.PAD))
        for position, index in enumerate(indexes):
            box = self.every_cell_rect(position, cols, 16, 16)
            self.assertEqual(sheet.crop(box).tobytes(),
                             numbered_frame(index).crop((8, 8, 24, 24)).tobytes())

    def test_every_rejects_restarts_two_videos_and_bad_steps(self):
        for extra in (('--every', '10', '--restarts', '5'),
                      ('--every', '0'),
                      ('--every', '-4')):
            code, _, err = self.run_command(self.clip, *extra, '--crop', '0,0,1,1',
                                            '--output', FOLDER / 'bad.png')
            self.assertEqual(code, 2, (extra, err))
        code, _, err = self.run_command(self.clip, self.clip_new, '--every', '10',
                                        '--output', FOLDER / 'bad.png')
        self.assertEqual(code, 2, err)
        self.assertIn('one video', err)
        code, _, err = self.run_command(self.clip, '--output', FOLDER / 'bad.png')
        self.assertEqual(code, 2, err)
        code, _, err = self.run_command(self.clip, '--restarts', '5', '--output', FOLDER / 'bad.png')
        self.assertEqual(code, 2, err)
        self.assertIn('--crop', err)

    def test_decoder_keeps_every_nth_frame(self):
        total, kept = fs.decode_frames(self.clip, None, [], every=25)
        self.assertEqual(total, TOTAL_FRAMES)
        self.assertEqual(sorted(kept), list(range(0, TOTAL_FRAMES, 25)))

    def test_module_cli_invocation_writes_a_sheet(self):
        output = FOLDER / 'module.png'
        repo_root = Path(__file__).resolve().parents[2]
        done = retry.run(
            [sys.executable, '-m', 'tools.publishing.frame_sheet', str(self.clip), '--restarts', '10',
             '--crop', f'0,0,{WIDTH},{HEIGHT}', '--output', str(output)],
            cwd=repo_root, capture_output=True, text=True, check=False,
        )
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertTrue(output.is_file())
        self.assertIn('sha256', done.stdout)


if __name__ == '__main__':
    unittest.main()
