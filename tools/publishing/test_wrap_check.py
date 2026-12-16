"""The last-frame-to-first-frame loop jump check on rendered clips.

One generated clip wraps (its last frame differs sharply from its first) and
one does not (every frame is the same gray level). Requires FFmpeg; a missing
tool fails, nothing skips.
"""
from __future__ import annotations

import shutil
import sys
import unittest
from io import StringIO
from unittest import mock

from simvltanea import subprocess_retry as retry
from tools.paths import WORK_DIR
from tools.publishing import wrap_check

FOLDER = WORK_DIR / 'wrap-check-test'
WIDTH = HEIGHT = 32
CHUNK = WIDTH * HEIGHT


def make(name, levels, rate=25):
    """Encode one gray frame per level (0-255) as an MP4."""
    return make_frames(name, [bytes([int(level)]) * CHUNK for level in levels], rate)


def bar_frame(left, width=8):
    """A white bar ``width`` pixels wide starting at column ``left`` on black."""
    row = bytes(255 if left <= x < left + width else 0 for x in range(WIDTH))
    return row * HEIGHT


def make_frames(name, pictures, rate=25):
    """Encode explicit gray frames (CHUNK bytes each) as an MP4."""
    target = FOLDER / name
    frames = bytearray()
    for picture in pictures:
        frames.extend(picture)
    retry.run(['ffmpeg', '-v', 'error', '-y', '-f', 'rawvideo', '-pix_fmt', 'gray',
               '-s', f'{WIDTH}x{HEIGHT}', '-r', str(rate), '-i', '-',
               '-c:v', 'libx264', '-pix_fmt', 'yuv420p', '-g', '1', str(target)],
              input=bytes(frames), check=True, capture_output=True)
    return target


class WrapAssessTests(unittest.TestCase):
    def test_wrap_larger_than_all_three_limits_is_a_jump(self):
        self.assertTrue(wrap_check.assess(20.0, [2.0] * 20))

    def test_wrap_under_the_absolute_limit_is_not_a_jump(self):
        self.assertFalse(wrap_check.assess(10.0, [10.0] * 20))

    def test_wrap_only_over_the_percentile_limit_is_not_a_jump(self):
        self.assertFalse(wrap_check.assess(13.0, [10.0] * 20))

    def test_wrap_only_over_the_max_limit_is_not_a_jump(self):
        self.assertFalse(wrap_check.assess(100.0, [1.0] * 5 + [100.0]))

    def test_equal_wrap_and_steps_is_not_a_jump(self):
        self.assertFalse(wrap_check.assess(7.0, [7.0] * 10))

    def test_empty_steps_is_not_a_jump(self):
        self.assertFalse(wrap_check.assess(100.0, []))


class WrapCheckTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        shutil.rmtree(FOLDER, ignore_errors=True)
        FOLDER.mkdir(parents=True)
        cls.addClassCleanup(shutil.rmtree, FOLDER, True)
        # Ramps up by 10 gray levels per frame, so the last frame back to the
        # first is a 250-level jump while every consecutive step is 10.
        cls.wraps = make('wraps.mp4', [i * 10 for i in range(26)])
        # Every frame is the same gray level: no steps at all, no loop jump.
        cls.smooth = make('smooth.mp4', [120] * 26)
        # A single mid-clip cut whose size equals the wrap step: not a loop
        # point jump, so it must not fail this check (freeze_check owns cuts).
        cls.cut = make('cut.mp4', [40] * 12 + [200] * 14)
        # White left half cross-fades into white right half over 25 frames: the
        # mean gray level stays constant, but the wrap swaps the whole picture.
        half = WIDTH // 2
        left = bytes([255] * half + [0] * half) * HEIGHT
        right = bytes([0] * half + [255] * half) * HEIGHT
        cls.mirrored = make_frames('mirrored.mp4', [
            bytes(round(a + (b - a) * i / 24) for a, b in zip(left, right))
            for i in range(25)])
        # A bar sliding one pixel per frame across the frame and back to the
        # start: constant mean brightness, motion continuous, wrap included.
        cls.bar_loops = make_frames(
            'bar-loops.mp4', [bar_frame(i % (WIDTH - 8 + 1)) for i in range(48)])
        # The same bar sliding one way only: last frame is far from the first.
        cls.bar_jumps = make_frames(
            'bar-jumps.mp4', [bar_frame(i) for i in range(WIDTH - 8 + 1)])

    def test_a_wrap_in_one_rectangle_is_refused_only_with_the_box(self):
        # A quarter of the picture (columns 24-31) drifts up one gray level per frame: the last frame
        # is 30 levels above the first inside the box, 7.5 over the whole frame (under the 12 limit).
        pictures = []
        for i in range(31):
            row = bytes([100] * 24 + [100 + i] * 8)
            pictures.append(row * HEIGHT)
        clip = make_frames('box-wrap.mp4', pictures)
        self.assertFalse(wrap_check.check(clip))
        self.assertTrue(wrap_check.check(clip, box=(24, 0, 8, 32)))
        self.assertFalse(wrap_check.check(clip, box=(0, 0, 16, 32)))
        self.assertEqual(run_cli_module(clip), 0)
        self.assertEqual(run_cli_module(clip, '--box', '24,0,8,32'), 1)
        # odd coordinates and a one-pixel-wide box are cropped exactly, not rounded down to even values
        self.assertTrue(wrap_check.check(clip, box=(25, 1, 7, 31)))
        self.assertFalse(wrap_check.check(clip, box=(23, 0, 1, 32)))
        self.assertTrue(wrap_check.check(clip, box=(31, 0, 1, 32)))

    def test_box_follows_the_coded_picture_of_a_rotation_tagged_clip(self):
        pictures = [bytes([100] * 24 + [100 + i] * 8) * HEIGHT for i in range(31)]
        clip = make_frames('box-plain.mp4', pictures)
        rotated = FOLDER / 'box-rotated.mp4'
        retry.run(['ffmpeg', '-v', 'error', '-y', '-display_rotation', '90', '-i', str(clip),
                   '-c', 'copy', str(rotated)], check=True, capture_output=True)
        self.assertTrue(wrap_check.check(rotated, box=(24, 0, 8, 32)))
        self.assertFalse(wrap_check.check(rotated, box=(0, 0, 16, 32)))

    def test_box_is_validated_like_interior_step_check(self):
        for bad in ('nonsense', '-1,0,8,8', '0,0,0,8', '30,0,8,32', '0,0,999,999'):
            with self.subTest(box=bad):
                self.assertEqual(run_cli_module(self.smooth, '--box', bad), 2)
        self.assertEqual(run_cli_module(self.smooth, '--box'), 2)

    def test_a_wrapping_clip_is_refused(self):
        self.assertTrue(wrap_check.check(self.wraps))

    def test_a_smooth_clip_passes(self):
        self.assertFalse(wrap_check.check(self.smooth))

    def test_a_mid_clip_cut_does_not_trip_the_loop_point_check(self):
        self.assertFalse(wrap_check.check(self.cut))

    def test_swapped_picture_with_equal_mean_brightness_is_refused(self):
        self.assertTrue(wrap_check.check(self.mirrored))

    def test_a_sliding_bar_that_jumps_back_is_refused(self):
        self.assertTrue(wrap_check.check(self.bar_jumps))

    def test_frame_step_sees_motion_that_keeps_the_mean(self):
        self.assertEqual(wrap_check.frame_step(bar_frame(0), bar_frame(0)), 0)
        self.assertGreater(wrap_check.frame_step(bar_frame(0), bar_frame(24)), 100)

    def test_periodic_interior_jump_does_not_raise_the_wrap_ceiling(self):
        # Four turns of 16 frames: a one-frame +45 jump recurs at the same offset
        # of every turn, and the last frame is 38 levels above the first (the
        # restart pop). The repeating jump must not become the ceiling that hides it.
        levels = [100 + i for i in range(64)]
        for index in (8, 24, 40, 56):
            levels[index] += 45
        levels[63] = 138  # first frame is 100, so the wrap step is 38
        clip = make_frames('wrap-pop.mp4', [bytes([level]) * CHUNK for level in levels])
        self.assertTrue(wrap_check.check(clip))

    def test_cli_exits_one_on_a_jump_and_zero_without(self):
        for target, expected in ((self.wraps, 1), (self.smooth, 0), (self.cut, 0)):
            with self.subTest(target=target.name):
                code = run_cli_module(target)
                self.assertEqual(code, expected)

    def test_cli_prints_the_numbers(self):
        buffer = StringIO()
        with mock.patch('sys.stdout', buffer), \
                mock.patch('sys.argv', ['wrap_check.py', str(self.wraps)]):
            code = wrap_check.main()
        self.assertEqual(code, 1)
        output = buffer.getvalue()
        for token in ('last-to-first step', '95th percentile step', 'largest step',
                      '250', 'jump'):
            self.assertIn(token, output)


def run_cli_module(target, *extra):
    buffer = StringIO()
    with mock.patch('sys.stdout', buffer), mock.patch('sys.stderr', StringIO()), \
            mock.patch('sys.argv', ['wrap_check.py', str(target), *extra]):
        return wrap_check.main()


if __name__ == '__main__':
    unittest.main()
