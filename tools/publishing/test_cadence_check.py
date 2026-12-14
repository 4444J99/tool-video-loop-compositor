"""The cadence check: even motion passes, duplicated-then-skipped frames fail, a still picture passes.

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
from tools.publishing import cadence_check as cc

FOLDER = WORK_DIR / 'cadence-test'
SIZE = 64
FRAMES = 40
SPEED = 5  # gray levels of brightness per frame: a step well over the 2.0 "moving" median


def encode(name, frames):
    target = FOLDER / name
    raw = b''.join(np.clip(frame, 0, 255).astype(np.uint8).tobytes() for frame in frames)
    retry.run(['ffmpeg', '-v', 'error', '-y', '-f', 'rawvideo', '-pix_fmt', 'gray', '-s', f'{SIZE}x{SIZE}',
               '-r', '24', '-i', '-', '-c:v', 'libx264', '-preset', 'veryfast', '-crf', '8',
               '-pix_fmt', 'yuv420p', str(target)], check=True, capture_output=True, input=raw)
    return target


def picture(position):
    return np.tile(np.linspace(20, 80, SIZE), (SIZE, 1)) + position * SPEED


def run(*args):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = cc.main([str(a) for a in args])
    return code, out.getvalue(), err.getvalue()


class CadenceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        shutil.rmtree(FOLDER, ignore_errors=True)
        cls.addClassCleanup(shutil.rmtree, FOLDER, True)
        FOLDER.mkdir(parents=True)
        cls.even = encode('even.mp4', [picture(n) for n in range(FRAMES)])
        # Every fifth frame is held for one frame, then the motion catches up with a double step.
        positions, position = [], 0
        for n in range(FRAMES):
            positions.append(position)
            position += 0 if n % 10 == 4 else (2 if n % 10 == 5 else 1)
        cls.stutter = encode('stutter.mp4', [picture(p) for p in positions])
        # Only one stutter in the whole clip.
        positions = list(range(FRAMES))
        positions[20] = positions[19]
        positions[21:] = [p + 1 for p in positions[21:]]
        cls.once = encode('once.mp4', [picture(p) for p in positions])
        cls.still = encode('still.mp4', [picture(0)] * FRAMES)

    def test_even_motion_passes(self):
        code, out, err = run(self.even)
        self.assertEqual(code, 0, err)
        self.assertIn('0 repeat', out)

    def test_duplicated_then_skipped_frames_fail(self):
        code, out, err = run(self.stutter)
        self.assertEqual(code, 1)
        self.assertIn('FAIL', err)
        self.assertIn('repeat at frame 5', out)
        self.assertIn('STUTTER', out)
        result = cc.analyse(cc.steps(self.stutter))
        self.assertGreaterEqual(len(result['stutters']), 2)

    def test_a_single_stutter_passes(self):
        result = cc.analyse(cc.steps(self.once))
        self.assertEqual(len(result['stutters']), 1)
        self.assertEqual(run(self.once)[0], 0)

    def test_still_picture_passes(self):
        code, out, err = run(self.still)
        self.assertEqual(code, 0, err)
        self.assertIn('0 repeat', out)

    def test_analyse_rules(self):
        moving = [5.0] * 10
        held = moving[:]
        held[2], held[3] = 0.1, 9.0      # repeat then a 9.0 step (> 1.5 x 5)
        held[6], held[7] = 0.1, 7.0      # 7.0 <= 7.5, a repeat that is not followed by a skip
        result = cc.analyse(held)
        self.assertEqual([frame for frame, _ in result['repeats']], [3, 7])
        self.assertEqual([frame for frame, _ in result['stutters']], [3])
        self.assertFalse(result['failed'])
        self.assertEqual(cc.analyse([0.1] * 10)['repeats'], [])  # still throughout: median under 2.0

    def test_unreadable_exits_2(self):
        self.assertEqual(run(FOLDER / 'missing.mp4')[0], 2)
        bad = FOLDER / 'bad.mp4'
        bad.write_bytes(b'not a video')
        self.assertEqual(run(bad)[0], 2)


if __name__ == '__main__':
    unittest.main()
