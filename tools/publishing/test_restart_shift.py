"""The restart-shift check: a panning clip snaps at its restart, a static clip with changing texture does not.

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
from tools.publishing import restart_shift as rs

FOLDER = WORK_DIR / 'restart-shift-test'
SIZE = 128


def encode(name, frames):
    target = FOLDER / name
    raw = b''.join(frame.astype(np.uint8).tobytes() for frame in frames)
    retry.run(['ffmpeg', '-v', 'error', '-y', '-f', 'rawvideo', '-pix_fmt', 'gray', '-s', f'{SIZE}x{SIZE}',
               '-r', '24', '-i', '-', '-c:v', 'libx264', '-preset', 'veryfast', '-crf', '12',
               '-pix_fmt', 'yuv420p', str(target)], check=True, capture_output=True, input=raw)
    return target


def texture(seed, size):
    """Smooth random texture, so a translation has something to lock onto."""
    noise = np.random.default_rng(seed).random((size, size))
    spectrum = np.fft.fft2(noise)
    fy = np.fft.fftfreq(size)[:, None]
    fx = np.fft.fftfreq(size)[None, :]
    smooth = np.fft.ifft2(spectrum * np.exp(-(fx ** 2 + fy ** 2) * 80)).real
    smooth = (smooth - smooth.min()) / (smooth.max() - smooth.min())
    return smooth * 200 + 20


class RestartShiftTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        shutil.rmtree(FOLDER, ignore_errors=True)
        cls.addClassCleanup(shutil.rmtree, FOLDER, True)
        FOLDER.mkdir(parents=True)
        wide = texture(5, SIZE * 3)
        cls.pan = encode('pan.mp4', [wide[40:40 + SIZE, n * 2:n * 2 + SIZE] for n in range(24)])
        base = texture(9, SIZE)
        rng = np.random.default_rng(3)
        cls.still = encode('still.mp4', [np.clip(base * (0.85 + 0.15 * np.sin(n / 3)) + rng.normal(0, 4, base.shape),
                                                 0, 255) for n in range(48)])

    def test_translation_recovers_a_known_shift(self):
        wide = texture(5, SIZE * 3)
        dx, dy = rs.translation(wide[40:40 + SIZE, 10:10 + SIZE], wide[43:43 + SIZE, 6:6 + SIZE])
        self.assertAlmostEqual(dx, 4, delta=0.5)
        self.assertAlmostEqual(dy, -3, delta=0.5)

    def test_panning_clip_fails(self):
        result = rs.measure(self.pan)
        self.assertAlmostEqual(result['largest'], 2, delta=1)
        self.assertGreater(result['restart'], 20)
        self.assertTrue(rs.snaps(result))
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(rs.main([str(self.pan)]), 1)

    def test_static_clip_with_changing_texture_passes(self):
        result = rs.measure(self.still)
        self.assertLess(result['restart'], rs.LIMIT_PX)
        self.assertFalse(rs.snaps(result))
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(rs.main([str(self.still)]), 0)

    def test_numbers_are_printed(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            rs.main([str(self.pan)])
        self.assertIn('restart shift', out.getvalue())
        self.assertIn('largest consecutive shift', out.getvalue())

    def test_rotated_non_square_clip_is_measured_at_its_coded_size(self):
        wide = texture(5, SIZE * 3)[:SIZE // 2]
        raw = b''.join(wide[:, n * 2:n * 2 + SIZE].astype(np.uint8).tobytes() for n in range(24))
        target = FOLDER / 'rotated.mp4'
        retry.run(['ffmpeg', '-v', 'error', '-y', '-display_rotation', '90', '-f', 'rawvideo', '-pix_fmt', 'gray',
                   '-s', f'{SIZE}x{SIZE // 2}', '-r', '24', '-i', '-', '-c:v', 'libx264', '-preset', 'veryfast',
                   '-crf', '12', '-pix_fmt', 'yuv420p', str(target)], check=True, capture_output=True, input=raw)
        result = rs.measure(target)
        self.assertEqual(result['frames'], 24)
        self.assertAlmostEqual(result['largest'], 2, delta=1)
        self.assertTrue(rs.snaps(result))

    def test_unreadable_clip_exits_2(self):
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(rs.main([str(FOLDER / 'missing.mp4')]), 2)


if __name__ == '__main__':
    unittest.main()
