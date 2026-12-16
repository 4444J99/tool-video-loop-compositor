"""Tests for the restart-against-motion season check, on small synthetic clips.

Requires FFmpeg and numpy; a missing tool fails, nothing skips.
"""
from __future__ import annotations

import io
import json
import tempfile
import unittest
from unittest import mock
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

import numpy as np

from simvltanea import subprocess_retry as retry
from tools.publishing import restart_vs_motion as rvm

WIDTH, HEIGHT, FRAMES = 64, 32, 20


def write_clip(path: Path, left_levels, right_levels) -> None:
    """A 64x32 clip: the left half is one grey level per frame, the right half likewise."""
    data = bytearray()
    for left, right in zip(left_levels, right_levels):
        frame = np.zeros((HEIGHT, WIDTH), np.uint8)
        frame[:, :32] = left
        frame[:, 32:] = right
        data += frame.tobytes()
    retry.run(['ffmpeg', '-v', 'error', '-y', '-f', 'rawvideo', '-pix_fmt', 'gray', '-s', f'{WIDTH}x{HEIGHT}',
                    '-r', '25', '-i', '-', '-c:v', 'libx264', '-qp', '0', '-pix_fmt', 'yuv444p', str(path)],
                   input=bytes(data), check=True, capture_output=True)


def cycle(deltas):
    """Levels for a clip that starts at 100 and moves by ``deltas`` (frames 1-19); they sum to zero, so the wrap is flat."""
    assert len(deltas) == FRAMES - 1 and sum(deltas) == 0
    levels = [100]
    for delta in deltas:
        levels.append(levels[-1] + delta)
    return levels


def zigzag(step, restart_delta, last):
    """+step on odd frames, -step on even ones, ``restart_delta`` into frame 10 and ``last`` into frame 19."""
    deltas = [step if frame % 2 else -step for frame in range(1, FRAMES)]
    deltas[9], deltas[-1] = restart_delta, last
    return cycle(deltas)


def run(*argv):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = rvm.main([str(a) for a in argv])
    return code, out.getvalue(), err.getvalue()


class StepMathTests(unittest.TestCase):
    def test_restart_and_ordinary_maxima_leave_out_the_guard_frames(self):
        steps = [1.0, 2.0, 50.0, 40.0, 3.0, 5.0, 4.0, 30.0]  # frame 3 is the restart: 2, 3 and 4 are skipped
        report = rvm.pane_report(steps, [3])
        self.assertEqual((report['restart_frame'], report['restart_step']), (3, 40.0))
        self.assertEqual((report['ordinary_frame'], report['ordinary_max']), (7, 30.0))
        self.assertTrue(report['over'])
        self.assertAlmostEqual(report['ratio'], 40 / 30)

    def test_equal_counts_as_over(self):
        self.assertFalse(rvm.pane_report([1.0, 0.0, 9.0, 0.0, 0.0, 0.0, 10.0], [2])['over'])
        self.assertTrue(rvm.pane_report([0.0, 0.0, 9.0, 0.0, 0.0, 0.0, 9.0, 0.0], [2])['over'])

    def test_a_still_pane_has_no_ratio(self):
        report = rvm.pane_report([0.0] * 8, [3])
        self.assertIsNone(report['ratio'])
        self.assertTrue(report['over'])

    def test_the_wrap_guard_reaches_the_last_frame(self):
        report = rvm.pane_report([5.0, 1.0, 1.0, 1.0, 99.0], [0])
        self.assertEqual(report['ordinary_max'], 1.0)

    def test_bad_panes_and_restarts_are_refused(self):
        with self.assertRaises(ValueError):
            rvm.parse_pane([0, 0, 100, 10], 0, 64, 32)
        with self.assertRaises(ValueError):
            rvm.parse_pane({'x': 0}, 0, 64, 32)
        with self.assertRaises(ValueError):
            rvm.parse_restarts([[1], [2], [3]], 2, 'x')
        with self.assertRaises(ValueError):
            rvm.pane_report([1.0, 2.0], [0, 9])
        self.assertEqual(rvm.parse_restarts([[10, 4], [7]], 2, 'x'), [[0, 4, 10], [0, 7]])
        self.assertEqual(rvm.parse_pane({'x': 1, 'y': 2, 'width': 3, 'height': 4}, 0, 64, 32), (1, 2, 3, 4))


class SeasonTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.tmp.cleanup)
        cls.season = Path(cls.tmp.name)
        panes = [[0, 0, 32, 32], {'x': 32, 'y': 0, 'w': 32, 'h': 32}]
        # post 01: left pane jumps 100 levels at its restart (frame 10) while moving 2 to 14 a frame: over;
        # right pane moves 8 a frame and barely moves at the restart: fine
        cls.make('01-bad', cycle([2] * 9 + [100] + [-13] * 8 + [-14]), zigzag(8, -1, -7), panes)
        # post 02: both panes move steadily through the restart
        cls.make('02-good', zigzag(3, -1, -2), zigzag(8, -2, -6), panes)
        (cls.season / 'loops.json').write_text(json.dumps({'01': {'restarts': [[10], [10]]}, '02': [10]}))

    @classmethod
    def make(cls, name, left, right, panes):
        folder = cls.season / 'posts' / name
        folder.mkdir(parents=True)
        write_clip(folder / 'post.mp4', left, right)
        (folder / f'composition-{name[:2]}.json').write_text(json.dumps({'panes': panes}))

    def test_a_pane_that_jumps_at_its_restart_fails_the_season(self):
        code, out, _ = run(self.season)
        self.assertEqual(code, 1)
        lines = out.splitlines()
        self.assertIn('post 01 pane 0', lines[0])
        self.assertIn('restart 100.00 levels at frame 10', lines[0])
        self.assertIn('OVER', lines[0])
        self.assertTrue(lines[1].endswith('ok'))
        self.assertIn('1 of 4 panes', lines[-1])

    def test_only_posts_limits_the_check_and_a_clean_season_exits_zero(self):
        code, out, _ = run(self.season, '--only-posts', '02')
        self.assertEqual(code, 0)
        self.assertEqual(len(out.splitlines()), 3)
        self.assertNotIn('post 01', out)

    def test_json_output_has_the_absolute_restart_step(self):
        code, out, _ = run(self.season, '--json', '--only-posts', '01')
        self.assertEqual(code, 1)
        document = json.loads(out)
        self.assertEqual(document['schema'], rvm.SCHEMA)
        self.assertFalse(document['ok'])
        left, right = document['panes']
        self.assertAlmostEqual(left['restart_step'], 100.0, places=1)
        self.assertAlmostEqual(left['ordinary_max'], 14.0, places=1)
        self.assertEqual(left['box'], [0, 0, 32, 32])
        self.assertTrue(left['over'])
        self.assertFalse(right['over'])
        self.assertEqual(right['box'], [32, 0, 32, 32])

    def test_malformed_composition_and_out_of_range_restart_exit_two(self):
        folder = self.season / 'posts' / '01-bad'
        original = (folder / 'composition-01.json').read_text()
        loops = (self.season / 'loops.json').read_text()
        self.addCleanup((folder / 'composition-01.json').write_text, original)
        self.addCleanup((self.season / 'loops.json').write_text, loops)
        for text in ('{"panes": 3}', '[]', '{"panes": null}', '{"panes": []}'):
            (folder / 'composition-01.json').write_text(text)
            code, _, err = run(self.season, '--only-posts', '01')
            self.assertEqual(code, 2, text)
            self.assertIn('error:', err)
        (folder / 'composition-01.json').write_text(original)
        (self.season / 'loops.json').write_text(json.dumps({'01': [999]}))
        code, _, err = run(self.season, '--only-posts', '01')
        self.assertEqual(code, 2)
        self.assertIn('restart frame 999 is outside the 20 frames', err)

    def test_a_filesystem_error_exits_two(self):
        with mock.patch.object(rvm, 'measure_post', side_effect=PermissionError(13, 'Permission denied')):
            code, _, err = run(self.season, '--only-posts', '02')
        self.assertEqual(code, 2)
        self.assertIn('error: [Errno 13] Permission denied', err)

    def test_unusable_input_exits_two(self):
        with tempfile.TemporaryDirectory() as empty:
            code, _, err = run(empty)
            self.assertEqual(code, 2)
            self.assertIn('no posts folder', err)
        code, _, err = run(self.season, '--only-posts', '77')
        self.assertEqual(code, 2)
        self.assertIn('match --only-posts', err)


if __name__ == '__main__':
    unittest.main()
