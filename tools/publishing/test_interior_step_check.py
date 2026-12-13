"""The interior-step check: smooth motion passes, a spliced displaced frame fails, declared restarts and boxes are excused.

Requires FFmpeg and numpy; a missing tool fails, nothing skips.
"""
from __future__ import annotations

import contextlib
import io
import shutil
import unittest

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


if __name__ == '__main__':
    unittest.main()
