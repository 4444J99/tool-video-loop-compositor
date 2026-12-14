"""The interior-step check: smooth motion passes, a spliced displaced frame fails, declared restarts and boxes are excused.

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
from tools.publishing import interior_step_check as isc

FOLDER = WORK_DIR / 'interior-step-test'
SIZE = 64
FRAMES = 30


def encode(name, frames):
    target = FOLDER / name
    raw = b''.join(np.clip(frame, 0, 255).astype(np.uint8).tobytes() for frame in frames)
    retry.run(['ffmpeg', '-v', 'error', '-y', '-f', 'rawvideo', '-pix_fmt', 'gray', '-s', f'{SIZE}x{SIZE}',
               '-r', '24', '-i', '-', '-c:v', 'libx264', '-preset', 'veryfast', '-crf', '8',
               '-pix_fmt', 'yuv420p', str(target)], check=True, capture_output=True, input=raw)
    return target


def drift(n):
    """A gentle horizontal gradient that brightens by about 1 gray level per frame."""
    return np.tile(np.linspace(60, 120, SIZE), (SIZE, 1)) + n


def run(*args):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = isc.main([str(a) for a in args])
    return code, out.getvalue(), err.getvalue()


class InteriorStepTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        shutil.rmtree(FOLDER, ignore_errors=True)
        cls.addClassCleanup(shutil.rmtree, FOLDER, True)
        FOLDER.mkdir(parents=True)
        cls.smooth = encode('smooth.mp4', [drift(n) for n in range(FRAMES)])
        # Frame 15 is displaced by 40 levels in the left half only (right half stays smooth).
        spliced = []
        for n in range(FRAMES):
            frame = drift(n)
            if n == 15:
                frame[:, :SIZE // 2] += 40
            spliced.append(frame)
        cls.spliced = encode('spliced.mp4', spliced)
        # A hard jump that starts at frame 20 and persists (a declared restart), smooth otherwise.
        cls.restarted = encode('restarted.mp4', [drift(n) + (50 if n >= 20 else 0) for n in range(FRAMES)])

    def test_smooth_motion_passes(self):
        code, out, err = run(self.smooth)
        self.assertEqual(code, 0, err)
        self.assertIn('largest ordinary step', out)
        self.assertIn('limit', out)

    def test_spliced_displaced_frame_fails(self):
        code, out, err = run(self.spliced)
        self.assertEqual(code, 1)
        self.assertIn('frame 15', out)
        self.assertIn('FAIL', err)
        result = isc.analyse(isc.steps(self.spliced))
        self.assertTrue(result['over'])
        self.assertEqual(result['frame'], 15)
        self.assertGreater(result['largest'], result['limit'])

    def test_jump_at_declared_restart_passes_and_undeclared_fails(self):
        self.assertEqual(run(self.restarted)[0], 1)
        code, out, err = run(self.restarted, '--restart', 20)
        self.assertEqual(code, 0, err)

    def test_box_excluding_the_jump_passes(self):
        # The displacement is in the left half; the right half is smooth.
        code, out, err = run(self.spliced, '--box', f'{SIZE // 2},0,{SIZE // 2},{SIZE}')
        self.assertEqual(code, 0, err)
        code, _, _ = run(self.spliced, '--box', f'0,0,{SIZE // 2},{SIZE}')
        self.assertEqual(code, 1)

    def test_last_frame_is_always_excluded(self):
        values = [1.0] * 10 + [90.0]  # 12 frames; the final step is the one into the last frame
        self.assertFalse(isc.analyse(values)['over'])

    def test_limit_uses_floor_and_median(self):
        self.assertEqual(isc.analyse([0.0] * 10)['limit'], 3.0)
        self.assertEqual(isc.analyse([5.0] * 10)['limit'], 20.0)

    def test_unreadable_and_bad_options_exit_2(self):
        self.assertEqual(run(FOLDER / 'missing.mp4')[0], 2)
        self.assertEqual(run(self.smooth, '--box', '0,0,999,999')[0], 2)
        self.assertEqual(run(self.smooth, '--box', 'nonsense')[0], 2)
        self.assertEqual(run(self.smooth, '--restart', -1)[0], 2)
        bad = FOLDER / 'bad.mp4'
        bad.write_bytes(b'not a video')
        self.assertEqual(run(bad)[0], 2)


def periodic_clip_frames():
    """Five 20-frame turns: a +45 interior jump with a two-frame freeze at offset
    7 of every turn, and a +12 restart pop at every turn boundary. The pop
    lifts every later frame, so each boundary is one large step only."""
    frames = []
    elevation = 0.0
    period = 20
    for turn in range(5):
        for offset in range(period):
            frame = drift(turn * period + offset) + elevation
            if offset == 7:
                frame += 45.0            # interior jump
            elif offset in (8, 9):
                frame += 45.0            # two-frame freeze at the jumped level
            frames.append(frame)
        elevation += 12.0                # restart pop: the next turn starts higher
    return frames


class PeriodicInteriorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        shutil.rmtree(FOLDER, ignore_errors=True)
        cls.addClassCleanup(shutil.rmtree, FOLDER, True)
        FOLDER.mkdir(parents=True)

    def test_periodic_jump_and_restart_pop_are_reported_and_do_not_inflate_the_baseline(self):
        clip = encode('periodic.mp4', periodic_clip_frames())
        code, out, err = run(clip)
        self.assertEqual(code, 1, err)
        self.assertIn('step repeats inside the loop', out)
        self.assertIn('every 20 frames', out)
        self.assertIn('frames 7', out)
        result = isc.analyse(isc.steps(clip))
        # The ordinary baseline excludes the repeating defects, so nothing is over the limit:
        # the repeated jump cannot raise the ceiling that should catch the restart pop.
        self.assertFalse(result['over'])
        reported = {frame for entry in result['periodic'] for frame in entry['frames']}
        self.assertIn(7, reported)   # interior jump into frame 7 of each turn
        self.assertIn(20, reported)  # restart pop between turns
        periods = {entry['period'] for entry in result['periodic']}
        self.assertIn(20, periods)   # the jump's own period
        self.assertTrue(any(20 in entry['frames'] for entry in result['periodic']),
                          result['periodic'])

    def test_random_grain_passes(self):
        rng = np.random.default_rng(11)
        frames = [100.0 + rng.standard_normal((SIZE, SIZE)) for _ in range(FRAMES)]
        clip = encode('grain.mp4', frames)
        self.assertEqual(run(clip)[0], 0)


class PeriodicStepsTests(unittest.TestCase):
    def test_same_offset_in_three_turns_is_periodic(self):
        found = isc.periodic_steps([45.0, 1.0, 1.0, 45.0, 1.0, 1.0, 45.0, 1.0, 1.0])
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0]['period'], 3)
        self.assertEqual(found[0]['frames'], [1, 4, 7])
        self.assertEqual(found[0]['values'], [45.0, 45.0, 45.0])

    def test_two_turns_only_is_not_periodic(self):
        self.assertEqual(isc.periodic_steps([45.0, 1.0, 45.0, 1.0]), [])

    def test_steady_clip_has_no_periodic_steps(self):
        self.assertEqual(isc.periodic_steps([1.0] * 12), [])

    def test_two_periodic_defects_report_every_frame_number(self):
        # Two defects at the same period, different frames of the turn, repeated
        # five turns: each offset reports its own frame numbers.
        values = [1, 45, 1, 38, 1] * 5
        found = isc.periodic_steps(values)
        self.assertEqual(len(found), 2)
        frames = {frame for entry in found for frame in entry['frames']}
        self.assertEqual(frames, {2, 4, 7, 9, 12, 14, 17, 19, 22, 24})

    def test_declared_restarts_are_not_periodic_findings(self):
        values = [1.0] * 61
        for index in (9, 29, 49):
            values[index] = 45.0
        result = isc.analyse(values, restarts=[10, 30, 50])
        self.assertEqual(result['periodic'], [])
        self.assertFalse(result['over'])
        self.assertEqual(len(isc.analyse(values)['periodic']), 1)

    def test_overlapping_periods_leave_no_large_step_in_the_baseline(self):
        values = [45.0 if index % 6 == 0 or index % 9 == 0 else 1.0 for index in range(40)]
        found = isc.periodic_steps(values)
        claimed = {index for entry in found for index in entry['indices']}
        self.assertTrue({9, 27} <= claimed, claimed)


class ScreenPeriodicTests(unittest.TestCase):
    def test_periodic_only_clip_is_not_usable(self):
        from unittest import mock
        from tools.publishing import screen_clips as sc
        step = dict(largest=1.0, over=False, periodic=[{'period': 3}])
        with mock.patch.object(sc, 'duration', return_value=1.0), \
                mock.patch.object(sc, 'has_audio', return_value=True), \
                mock.patch.object(sc.restart_shift, 'measure', return_value={'restart': 0.0}), \
                mock.patch.object(sc.restart_shift, 'snaps', return_value=False), \
                mock.patch.object(sc.interior_step_check, 'steps', return_value=[1.0]), \
                mock.patch.object(sc.interior_step_check, 'analyse', return_value=step):
            self.assertEqual(sc.screen(Path('x.mp4'))['verdict'], 'cut')


if __name__ == '__main__':
    unittest.main()
