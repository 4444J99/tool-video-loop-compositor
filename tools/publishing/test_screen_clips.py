"""The clip screen: still+sound is usable, silent, panning and mid-loop-cut clips get their verdicts, order and errors hold.

Requires FFmpeg and numpy; a missing tool fails, nothing skips.
"""
from __future__ import annotations

import contextlib
import io
import json
import shutil
import unittest
from pathlib import Path

import numpy as np

from simvltanea import subprocess_retry as retry
from tools.paths import WORK_DIR
from tools.publishing import screen_clips as sc

FOLDER = WORK_DIR / 'screen-clips-test'
SIZE = 128
FRAMES = 36


def texture(seed):
    noise = np.random.default_rng(seed).random((SIZE, SIZE * 3))
    spectrum = np.fft.fft2(noise)
    fy = np.fft.fftfreq(SIZE)[:, None]
    fx = np.fft.fftfreq(SIZE * 3)[None, :]
    smooth = np.fft.ifft2(spectrum * np.exp(-(fx ** 2 + fy ** 2) * 80)).real
    return (smooth - smooth.min()) / (smooth.max() - smooth.min()) * 200 + 20


def encode(name, frames, sound):
    target = FOLDER / name
    raw = b''.join(frame.astype(np.uint8).tobytes() for frame in frames)
    command = ['ffmpeg', '-v', 'error', '-y', '-f', 'rawvideo', '-pix_fmt', 'gray', '-s', f'{SIZE}x{SIZE}',
               '-r', '24', '-i', '-']
    if sound:
        command += ['-f', 'lavfi', '-i', 'sine=frequency=440:duration=1.5', '-c:a', 'aac', '-shortest']
    command += ['-c:v', 'libx264', '-preset', 'veryfast', '-crf', '12', '-pix_fmt', 'yuv420p', str(target)]
    retry.run(command, check=True, capture_output=True, input=raw)
    return target


class ScreenClipsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        shutil.rmtree(FOLDER, ignore_errors=True)
        cls.addClassCleanup(shutil.rmtree, FOLDER, True)
        FOLDER.mkdir(parents=True)
        wide = texture(5)
        rng = np.random.default_rng(3)
        still = [np.clip(wide[:, 100:100 + SIZE] + rng.normal(0, 1, (SIZE, SIZE)), 0, 255) for _ in range(FRAMES)]
        encode('d-still-sound.mp4', still, True)
        encode('c-still-silent.mp4', still, False)
        encode('b-pan.mp4', [wide[:, n * 2:n * 2 + SIZE] for n in range(FRAMES)], True)
        # A still scene that cuts to a different picture half way and cuts back at the restart: a mid-loop cut.
        other = texture(11)[:, 100:100 + SIZE]
        encode('a-cut.mp4', [still[n] if n < FRAMES // 2 else other for n in range(FRAMES)], True)
        (FOLDER / 'e-broken.mp4').write_bytes(b'not a video')
        (FOLDER / 'notes.txt').write_text('ignored')

    def rows(self):
        return {Path(row["path"]).name: row for row in sc.screen_folder(FOLDER)}

    def test_each_verdict(self):
        rows = self.rows()
        self.assertEqual({name: row['verdict'] for name, row in rows.items()},
                         {'d-still-sound.mp4': 'usable', 'c-still-silent.mp4': 'silent', 'b-pan.mp4': 'snaps',
                          'a-cut.mp4': 'cut', 'e-broken.mp4': 'error'})
        usable = rows['d-still-sound.mp4']
        self.assertTrue(usable['has_sound'])
        self.assertFalse(rows['c-still-silent.mp4']['has_sound'])
        self.assertAlmostEqual(usable['duration_s'], FRAMES / 24, delta=0.2)
        self.assertLessEqual(usable['restart_shift_px'], 4)
        self.assertGreater(rows['b-pan.mp4']['restart_shift_px'], 4)

    def test_unprobeable_clip_is_a_row_with_the_error(self):
        row = self.rows()['e-broken.mp4']
        self.assertTrue(row['error'])
        self.assertIsNone(row['restart_shift_px'])

    def test_order_is_usable_first(self):
        verdicts = [row['verdict'] for row in sc.screen_folder(FOLDER)]
        self.assertEqual(verdicts, ['usable', 'silent', 'cut', 'snaps', 'error'])

    def test_main_writes_tsv_and_json(self):
        prefix = FOLDER / 'report'
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(sc.main([str(FOLDER), '--out', str(prefix)]), 0)
        lines = (FOLDER / 'report.tsv').read_text().splitlines()
        self.assertEqual(lines[0].split('\t')[:6], list(sc.COLUMNS))
        self.assertEqual(len(lines), 6)
        self.assertTrue(lines[1].startswith(str(FOLDER / 'd-still-sound.mp4')))
        self.assertIn('yes', lines[1].split('\t'))
        data = json.loads((FOLDER / 'report.json').read_text())
        self.assertEqual([row['verdict'] for row in data], ['usable', 'silent', 'cut', 'snaps', 'error'])

    def test_filename_starting_with_a_dash_is_measured(self):
        import os
        folder = FOLDER / 'dash'
        folder.mkdir()
        shutil.copy(FOLDER / 'd-still-sound.mp4', folder / '-still.mp4')
        here = os.getcwd()
        os.chdir(folder)
        try:
            rows = sc.screen_folder(Path('.'))
        finally:
            os.chdir(here)
        self.assertEqual([row['verdict'] for row in rows], ['usable'])

    def test_missing_folder_exits_2(self):
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(sc.main([str(FOLDER / 'nope')]), 2)


if __name__ == '__main__':
    unittest.main()
