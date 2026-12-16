"""restart_frames on a small generated season folder, checked against hand calculations."""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from fractions import Fraction
from pathlib import Path

import tools.paths  # noqa: F401 - puts src/ on sys.path for a checkout without an install
from simvltanea import subprocess_retry as retry
from tools.publishing import restart_frames as rf


def write(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data), encoding='utf-8')


class RestartFramesTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='restart-frames-')
        self.addCleanup(self.tmp.cleanup)
        self.season = Path(self.tmp.name)
        post = self.season / 'posts' / '03-night'
        write(post / 'composition-03.json', dict(output_frames=30, panes=[
            dict(),                                   # offset 0, rate 1
            dict(offset=3),                           # offset 3, rate 1
            dict(offset=3, rate='3/2'),               # offset and rate
        ]))
        write(self.season / 'loops.json', {'03': {'panes': [
            dict(frames=10), dict(frames=10), dict(frames=10, picture_frames=10)]}})

    def test_matches_hand_calculation_for_a_nonzero_offset(self):
        # Span 10, offset 3: the loop wraps when 3 + t reaches 10, 20, 30, so t = 7, 17, 27.
        result = rf.report(self.season, '03')
        by_pane = {pane['pane']: pane['restarts'] for pane in result['panes']}
        self.assertEqual(by_pane[1], [10, 20])        # offset 0: wraps at 10 and 20; frame 0 is the start
        self.assertEqual(by_pane[2], [7, 17, 27])
        # Rate 3/2: 3 + 1.5t >= 10, 20, 30, 40 gives t >= 4.67, 11.33, 18, 24.67 -> 5, 12, 18, 25.
        self.assertEqual(by_pane[3], [5, 12, 18, 25])

    def test_picture_frames_override_frames(self):
        write(self.season / 'loops.json', {'03': {'panes': [
            dict(frames=10, picture_frames=8), dict(frames=10), dict(frames=10)]}})
        result = rf.report(self.season, '03')
        self.assertEqual(result['panes'][0]['span'], 8)
        self.assertEqual(result['panes'][0]['restarts'], [8, 16, 24])

    def test_fast_pane_wrapping_twice_in_one_frame_restarts_once(self):
        self.assertEqual(rf.restart_frames(2, Fraction(0), Fraction(5), 4), [1, 2, 3])

    def test_huge_rate_is_not_walked_threshold_by_threshold(self):
        self.assertEqual(rf.restart_frames(1, Fraction(0), Fraction(1000000000), 2), [1])

    def test_decimal_numbers_keep_full_precision(self):
        pane = '{"offset": 0.99999999999999999, "rate": 0.00000000000000001}'
        (self.season / 'posts' / '03-night' / 'composition-03.json').write_text(
            '{"output_frames": 3, "panes": [%s, %s, %s]}' % (pane, pane, pane), encoding='utf-8')
        write(self.season / 'loops.json', {'03': {'panes': [dict(frames=1)] * 3}})
        self.assertEqual(rf.report(self.season, '03')['panes'][0]['restarts'], [1])

    def test_exact_boundary_counts(self):
        self.assertEqual(rf.restart_frames(10, Fraction(0), Fraction(1), 11), [10])
        self.assertEqual(rf.restart_frames(10, Fraction(0), Fraction(1), 10), [])

    def test_json_output_and_exit_codes(self):
        run = lambda *a: retry.run([sys.executable, '-m', 'tools.publishing.restart_frames', *a],
                                        capture_output=True, text=True,
                                        cwd=Path(__file__).resolve().parents[2])
        done = run(str(self.season), '03', '--json')
        self.assertEqual(done.returncode, 0, done.stderr)
        document = json.loads(done.stdout)
        self.assertEqual(document['schema'], rf.SCHEMA)
        self.assertEqual(document['panes'][1]['restarts'], [7, 17, 27])
        text = run(str(self.season), '03')
        self.assertEqual(text.stdout.splitlines()[1], 'pane 2: 7,17,27')
        self.assertEqual(run(str(self.season), '99').returncode, 2)
        self.assertEqual(run(str(self.season / 'absent'), '03').returncode, 2)

    def test_mismatched_pane_counts_and_bad_values_are_refused(self):
        write(self.season / 'loops.json', {'03': {'panes': [dict(frames=10)]}})
        with self.assertRaises(ValueError):
            rf.report(self.season, '03')
        write(self.season / 'loops.json', {'03': {'panes': [dict(frames=0), dict(frames=1), dict(frames=1)]}})
        with self.assertRaises(ValueError):
            rf.report(self.season, '03')
        with self.assertRaises(ValueError):
            rf.restart_frames(10, Fraction(0), Fraction(0), 30)


if __name__ == '__main__':
    unittest.main()
