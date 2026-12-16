"""The season restart report: a restart step that grows between revisions is flagged even below ordinary motion.

Requires FFmpeg and numpy; a missing tool fails, nothing skips.
"""
from __future__ import annotations

import contextlib
import hashlib
import io
import json
import shutil
import unittest
from pathlib import Path

import numpy as np

from simvltanea import subprocess_retry as retry
from tools.paths import WORK_DIR
from tools.publishing import restart_season_report as rsr

FOLDER = WORK_DIR / 'restart-season-report-test'
WIDTH, HEIGHT = 128, 64
FRAMES = 21


def encode(target: Path, frames):
    raw = b''.join(np.clip(frame, 0, 255).astype(np.uint8).tobytes() for frame in frames)
    retry.run(['ffmpeg', '-v', 'error', '-y', '-f', 'rawvideo', '-pix_fmt', 'gray', '-s', f'{WIDTH}x{HEIGHT}',
               '-r', '24', '-i', '-', '-c:v', 'libx264', '-preset', 'veryfast', '-crf', '4',
               '-pix_fmt', 'yuv420p', str(target)], check=True, capture_output=True, input=raw)


def climb(step, noise=0):
    """Frames brightening ``step`` levels each; ``noise`` makes every ordinary step larger than the restart."""
    out = []
    for n in range(FRAMES):
        level = 60 + n * step + (noise if n % 2 else 0)
        out.append(np.full((HEIGHT, WIDTH), float(level)))
    return out


def season(name, files):
    folder = FOLDER / name
    folder.mkdir(parents=True)
    lines = []
    for file, content in files.items():
        path = folder / file
        if isinstance(content, list):
            encode(path, content)
        else:
            path.write_text(content)
        lines.append(f'{hashlib.sha256(path.read_bytes()).hexdigest()}  {file}')
    (folder / 'manifest.sha256').write_text('\n'.join(lines) + '\n')
    return folder


def run(*args):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = rsr.main([str(a) for a in args])
    return code, out.getvalue(), err.getvalue()


class RestartSeasonReportTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        shutil.rmtree(FOLDER, ignore_errors=True)
        cls.addClassCleanup(shutil.rmtree, FOLDER, True)
        FOLDER.mkdir(parents=True)
        # restart step = 2 * 20 = 40 levels old; the new one is 3 * 20 = 60. Noise of 90 keeps every ordinary
        # step above both, so the restart is never the hardest step, yet it still grew.
        cls.old = season('old', {'grew.mp4': climb(2, 90), 'shrank.mp4': climb(3, 90), 'same.mp4': climb(1),
                                 'gone.mp4': climb(1), 'notes.txt': 'a'})
        cls.new = season('new', {'grew.mp4': climb(3, 90), 'shrank.mp4': climb(2, 90), 'same.mp4': climb(1),
                                 'fresh.mp4': climb(1), 'notes.txt': 'b'})

    def test_growth_is_flagged_even_below_ordinary_motion(self):
        code, out, _ = run(self.old, self.new, '--json')
        self.assertEqual(code, 0)
        report = json.loads(out)
        by_name = {clip['name']: clip for clip in report['clips']}
        self.assertEqual(sorted(by_name), ['grew.mp4', 'shrank.mp4'])
        grew = by_name['grew.mp4']
        self.assertTrue(grew['grew'])
        for row in grew['panes']:
            self.assertGreater(row['new_restart'], row['old_restart'])
            self.assertAlmostEqual(row['change'], row['new_restart'] - row['old_restart'])
            self.assertAlmostEqual(row['change_percent'], row['change'] / row['old_restart'] * 100)
            self.assertFalse(row['new_hardest'])
            self.assertTrue(row['grew'])
        self.assertFalse(by_name['shrank.mp4']['grew'])
        self.assertEqual(report['grew'], 1)

    def test_added_removed_unchanged_listed_and_non_video_ignored(self):
        _, out, _ = run(self.old, self.new, '--json')
        report = json.loads(out)
        self.assertEqual(report['added'], ['fresh.mp4'])
        self.assertEqual(report['removed'], ['gone.mp4'])
        self.assertEqual(report['unchanged'], ['same.mp4'])
        self.assertNotIn('notes.txt', json.dumps(report['clips']))

    def test_text_output_and_tolerance(self):
        code, out, _ = run(self.old, self.new)
        self.assertEqual(code, 0)
        self.assertIn('grew.mp4: restart step GREW', out)
        self.assertIn('shrank.mp4: restart step did not grow', out)
        self.assertIn('1 of 2 changed clips', out)
        _, out, _ = run(self.old, self.new, '--tolerance', 100, '--json')
        self.assertEqual(json.loads(out)['grew'], 0)

    def test_panes_are_measured_separately(self):
        code, out, _ = run(self.old, self.new, '--pane', '0,0,64,64', '--pane', '64,0,64,64', '--json')
        self.assertEqual(code, 0)
        clip = json.loads(out)['clips'][0]
        self.assertEqual({row['pane'] for row in clip['panes']}, {0, 1})

    def test_bad_options_and_manifests(self):
        self.assertEqual(run(self.old, self.new, '--pane', '0,0,999,999')[0], 2)
        self.assertEqual(run(self.old, self.new, '--pane', 'nope')[0], 2)
        self.assertEqual(run(self.old, self.new, '--tolerance', -1)[0], 2)
        for bad in ('nan', 'inf'):
            self.assertEqual(run(self.old, self.new, '--tolerance', bad)[0], 2)
        broken = FOLDER / 'broken'
        broken.mkdir()
        (broken / 'manifest.sha256').write_bytes(b'\xff\xfe\x00bad')
        code, _, err = run(broken, self.new)
        self.assertEqual(code, 1)
        self.assertIn('not valid UTF-8', err)
        (self.new / 'same.mp4').write_bytes(b'tampered')
        self.addCleanup(lambda: encode(self.new / 'same.mp4', climb(1)))
        code, _, err = run(self.old, self.new)
        self.assertEqual(code, 1)
        self.assertIn('does not match its manifest hash', err)
        self.assertEqual(run(FOLDER / 'missing', self.new)[0], 1)


if __name__ == '__main__':
    unittest.main()
