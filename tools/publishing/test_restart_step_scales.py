"""The restart-step report: a known jump at the restart is measured in absolute levels at both scales; busy motion is not blamed on the restart.

Requires FFmpeg and numpy; a missing tool fails, nothing skips.
"""
from __future__ import annotations

import contextlib
import io
import shutil
import unittest
from pathlib import Path

import numpy as np

from simvltanea import subprocess_retry as retry
from tools.paths import WORK_DIR
from tools.publishing import restart_step_scales as rss

FOLDER = WORK_DIR / 'restart-step-scales-test'
WIDTH, HEIGHT = 128, 64
FRAMES = 20
CLIMB = 2  # whole levels per frame, so 8-bit rounding does not blur the steps
JUMP = CLIMB * (FRAMES - 1)  # last frame against the first


def encode(name, frames):
    target = FOLDER / name
    raw = b''.join(np.clip(frame, 0, 255).astype(np.uint8).tobytes() for frame in frames)
    retry.run(['ffmpeg', '-v', 'error', '-y', '-f', 'rawvideo', '-pix_fmt', 'gray', '-s', f'{WIDTH}x{HEIGHT}',
               '-r', '24', '-i', '-', '-c:v', 'libx264', '-preset', 'veryfast', '-crf', '4',
               '-pix_fmt', 'yuv420p', str(target)], check=True, capture_output=True, input=raw)
    return target


def ramp(level):
    return np.full((HEIGHT, WIDTH), float(level))


def run(*args):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = rss.main([str(a) for a in args])
    return code, out.getvalue(), err.getvalue()


class RestartStepScalesTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        shutil.rmtree(FOLDER, ignore_errors=True)
        cls.addClassCleanup(shutil.rmtree, FOLDER, True)
        FOLDER.mkdir(parents=True)
        # Brightens CLIMB levels per frame, so the wrap back to the first frame steps JUMP levels while every
        # ordinary step is CLIMB levels.
        left = [ramp(60 + n * CLIMB) for n in range(FRAMES)]
        cls.jump = encode('jump.mp4', left)
        # Busy: levels alternate by 30 every frame, last and first frames differ by 30 or 0.
        cls.busy = encode('busy.mp4', [ramp(60 + (30 if n % 2 else 0)) for n in range(FRAMES)])
        # Two panes side by side: left climbs gently, right is still.
        two = []
        for n in range(FRAMES):
            frame = ramp(100)
            frame[:, :WIDTH // 2] = 60 + n * 2
            two.append(frame)
        cls.two = encode('two.mp4', two)

    def test_scaled_sizes(self):
        self.assertEqual(rss.scaled_size('half', 128, 64), (64, 32))
        self.assertEqual(rss.scaled_size('432px', 864, 432), (432, 216))
        self.assertEqual(rss.scaled_size('432px', 128, 64), (432, 216))

    def test_known_jump_at_restart_is_reported_in_absolute_levels_at_both_scales(self):
        rows = rss.measure(self.jump)
        self.assertEqual([row['scale'] for row in rows], ['half', '432px'])
        for row in rows:
            self.assertAlmostEqual(row['restart'], JUMP, delta=5.0)  # limited-range video stretches levels by about 16%
            self.assertAlmostEqual(row['largest'], CLIMB, delta=1.2)
            self.assertTrue(row['hardest'])
            self.assertGreater(row['ratio'], 10)

    def test_busy_motion_is_not_blamed_on_the_restart(self):
        for row in rss.measure(self.busy):
            self.assertAlmostEqual(row['largest'], 30, delta=1.5)
            self.assertFalse(row['hardest'] and row['restart'] > row['largest'] + 1.0)
            self.assertLessEqual(row['ratio'], 1.05)

    def test_each_pane_is_reported_separately(self):
        rows = rss.measure(self.two, [(0, 0, 64, 64), (64, 0, 64, 64)])
        self.assertEqual(len(rows), 4)
        left = [row for row in rows if row['pane'] == 0]
        right = [row for row in rows if row['pane'] == 1]
        for row in left:
            self.assertAlmostEqual(row['largest'], CLIMB, delta=1.2)
            self.assertAlmostEqual(row['restart'], JUMP, delta=5.0)
        for row in right:
            self.assertAlmostEqual(row['restart'], 0.0, delta=0.5)
            self.assertAlmostEqual(row['largest'], 0.0, delta=0.5)

    def test_largest_step_frame_is_the_later_frame_of_the_pair(self):
        frames = [ramp(60 + n) for n in range(FRAMES)]
        frames[7] = frames[7] + 25
        report = rss.restart_report(iter(frames))
        self.assertEqual(report['largest_frame'], 7)
        self.assertEqual(report['frames'], FRAMES)

    def test_odd_pane_coordinates_measure_exactly_the_requested_rectangle(self):
        # Column 33 is the only bright column; a pane starting at x=33 (odd, on a subsampled video)
        # must contain it, and a pane ending at x=33 must not.
        frames = []
        for n in range(FRAMES):
            frame = ramp(60)
            frame[:, 33] = 60 + n * 4
            frames.append(frame)
        clip = encode('odd.mp4', frames)
        inside = rss.measure(clip, [(33, 0, 31, 64)])
        outside = rss.measure(clip, [(0, 0, 33, 64)])
        for row in inside:
            self.assertGreater(row['largest'], 0.05)
        for row in outside:
            self.assertLess(row['largest'], 0.05)

    def test_command_prints_every_pane_and_scale_and_exits_zero(self):
        code, out, err = run(self.two, '--pane', '0,0,64,64', '--pane', '64,0,64,64')
        self.assertEqual(code, 0, err)
        self.assertEqual(out.count(' half: restart step'), 2)
        self.assertEqual(out.count(' 432px: restart step'), 2)
        self.assertIn('levels', out)
        self.assertIn('of 2 panes step hardest at the restart', out)

    def test_pane_outside_the_picture_and_missing_clip_exit_two(self):
        self.assertEqual(run(self.two, '--pane', '100,0,64,64')[0], 2)
        self.assertEqual(run(FOLDER / 'missing.mp4')[0], 2)
        code, _, err = run(self.two, '--pane', 'bad')
        self.assertEqual(code, 2)
        self.assertIn('--pane', err)
        self.assertNotIn('--box', err)
        code, _, err = run(self.two, '--pane', '0,0,0,5')
        self.assertEqual(code, 2)
        self.assertIn('--pane', err)
        self.assertNotIn('--box', err)


if __name__ == '__main__':
    unittest.main()
