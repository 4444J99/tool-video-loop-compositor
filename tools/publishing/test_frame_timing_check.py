"""The frame timing check: constant rate passes, a dropped run fails, a shorter span passes.

Requires FFmpeg and ffprobe; a missing tool fails, nothing skips.
"""
from __future__ import annotations

import contextlib
import io
import shutil
import unittest

from simvltanea import subprocess_retry as retry
from tools.paths import WORK_DIR
from tools.publishing import frame_timing_check as ftc

FOLDER = WORK_DIR / 'frame-timing-test'
FPS = 24
GAP_AT_FRAME = 40
GAP_EXTRA = 0.125
GAP_START = (GAP_AT_FRAME - 1) / FPS


def encode(name, seconds, extra=()):
    target = FOLDER / name
    retry.run(['ffmpeg', '-v', 'error', '-y', '-f', 'lavfi',
               '-i', f'testsrc2=size=160x120:rate={FPS}', '-t', str(seconds), *extra,
               '-c:v', 'libx264', '-pix_fmt', 'yuv420p', str(target)],
              check=True, capture_output=True)
    return target


def encode_gap(name, frames):
    shift = f"setpts='PTS+if(gte(N\\,{GAP_AT_FRAME})\\,{GAP_EXTRA}\\,0)/TB'"
    target = FOLDER / name
    retry.run(['ffmpeg', '-v', 'error', '-y', '-f', 'lavfi',
               '-i', f'testsrc2=size=160x120:rate={FPS}', '-frames:v', str(frames),
               '-vf', shift, '-fps_mode', 'passthrough', '-c:v', 'libx264', '-pix_fmt', 'yuv420p', str(target)],
              check=True, capture_output=True)
    return target


def run(*args):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = ftc.main([str(a) for a in args])
    return code, out.getvalue(), err.getvalue()


class FrameTimingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        shutil.rmtree(FOLDER, ignore_errors=True)
        cls.addClassCleanup(shutil.rmtree, FOLDER, True)
        FOLDER.mkdir(parents=True)
        cls.steady = encode('steady.mp4', 2)
        cls.uneven = encode_gap('uneven.mp4', 72)

    def test_constant_rate_passes(self):
        code, out, err = run(self.steady)
        self.assertEqual(code, 0, err)
        self.assertIn('All clear', out)

    def test_dropped_frames_fail_at_the_gap(self):
        code, out, err = run(self.uneven)
        self.assertEqual(code, 1)
        self.assertIn('FAIL', err)
        expected_start = GAP_START
        self.assertIn(f'at {expected_start:.3f} s', out)
        result = ftc.analyse(ftc.frame_times(self.uneven))
        self.assertTrue(result['failed'])
        self.assertGreater(result['violations'][0][1], 1.5 * result['median'])

    def test_span_ending_before_the_gap_passes(self):
        end_before = GAP_START - (1 / FPS)
        code, out, err = run(self.uneven, '--start', 0.0, '--seconds', end_before)
        self.assertEqual(code, 0, out + err)
        self.assertIn('All clear', out)

    def test_analyse_rules(self):
        even = [i * 0.04 for i in range(10)]
        self.assertFalse(ftc.analyse(even)['failed'])
        hitch = [0.0, 0.04, 0.08, 0.20, 0.24, 0.28]
        self.assertTrue(ftc.analyse(hitch)['failed'])
        self.assertFalse(ftc.analyse(hitch, seconds=0.07)['failed'])

    def test_gap_starting_inside_span_but_ending_outside_is_reported(self):
        hitch = [0.0, 0.04, 0.08, 0.20, 0.24, 0.28]
        for seconds in (0.10, 0.18):
            result = ftc.analyse(hitch, seconds=seconds)
            self.assertTrue(result['failed'], seconds)
            self.assertAlmostEqual(result['violations'][0][0], 0.08)

    def test_zero_median_does_not_hide_a_long_gap(self):
        stacked = [0.0, 0.0, 0.0, 0.0, 5.0, 5.0, 5.0]
        result = ftc.analyse(stacked)
        self.assertEqual(result['median'], 0.0)
        self.assertEqual(result['violations'], [(0.0, 5.0)])
        self.assertTrue(result['failed'])
        # The same jump starting inside the span and ending past it.
        self.assertEqual(ftc.analyse(stacked, seconds=1.0)['violations'], [(0.0, 5.0)])

    def test_unreadable_exits_2(self):
        self.assertEqual(run(FOLDER / 'missing.mp4')[0], 2)
        bad = FOLDER / 'bad.mp4'
        bad.write_bytes(b'not a video')
        self.assertEqual(run(bad)[0], 2)


if __name__ == '__main__':
    unittest.main()