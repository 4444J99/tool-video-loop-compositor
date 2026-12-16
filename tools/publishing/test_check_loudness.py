"""The season loudness check: ordering, spread and true-peak limits on sine clips of known level.

Requires FFmpeg; a missing tool fails, nothing skips. Clips are generated with lavfi; no media is checked in.
"""
from __future__ import annotations

import io
import json
import shutil
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

from simvltanea import subprocess_retry as retry
from tools.publishing import check_loudness as cl

FOLDER = Path(tempfile.gettempdir())  # replaced per test class in setUpClass


def make(name, volume_db):
    """A 4 s clip of a 440 Hz sine at ``volume_db`` on top of the sine source's own -18 dBFS peak."""
    target = FOLDER / name
    retry.run(['ffmpeg', '-v', 'error', '-y', '-f', 'lavfi', '-i', 'sine=frequency=440:duration=4',
               '-af', f'volume={volume_db}dB', '-c:a', 'pcm_s16le', str(target)],
              check=True, capture_output=True)
    return target


def run_cli(*args):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = cl.main([str(a) for a in args])
    return code, out.getvalue(), err.getvalue()


class ParseTests(unittest.TestCase):
    def test_parse(self):
        text = 'noise\n{\n "input_i" : "-20.50",\n "input_tp" : "-3.00"\n}\n'
        self.assertEqual(cl.parse_loudnorm(text), dict(integrated=-20.5, peak=-3.0))

    def test_parse_rejects_missing_report(self):
        with self.assertRaises(RuntimeError):
            cl.parse_loudnorm('nothing here')

    def test_summary(self):
        s = cl.summarize({'a': -30.0, 'b': -12.0, 'c': -20.0})
        self.assertEqual((s['lowest'], s['highest'], s['spread']), (('a', -30.0), ('b', -12.0), 18.0))

    def test_empty_summary(self):
        self.assertIsNone(cl.summarize({})['lowest'])


class ClipTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        global FOLDER
        FOLDER = Path(tempfile.mkdtemp(prefix='check-loudness-'))
        cls.addClassCleanup(shutil.rmtree, FOLDER, ignore_errors=True)
        cls.low = make('low.wav', -30)
        cls.mid = make('mid.wav', -20)
        cls.high = make('high.wav', -12)
        cls.near = make('near.wav', -22)

    def test_orders_three_fixtures(self):
        levels = [cl.measure(p)['integrated'] for p in (self.low, self.mid, self.high)]
        self.assertLess(levels[0], levels[1])
        self.assertLess(levels[1], levels[2])
        self.assertAlmostEqual(levels[1] - levels[0], 10, delta=0.6)
        self.assertAlmostEqual(levels[2] - levels[1], 8, delta=0.6)

    def test_wide_spread_fails_and_names_extremes(self):
        code, out, err = run_cli(self.low, self.mid, self.high)
        self.assertEqual(code, 1)
        self.assertIn('spread', err)
        self.assertIn('lowest', out)
        self.assertIn('low.wav', out.split('lowest')[1])
        self.assertIn('high.wav', out.split('highest')[1])

    def test_report_only_exits_zero(self):
        code, out, _ = run_cli('--report-only', self.low, self.high)
        self.assertEqual(code, 0)
        self.assertIn('spread', out)

    def test_even_clips_pass(self):
        code, out, _ = run_cli(self.mid, self.near)
        self.assertEqual(code, 0, out)

    def test_hot_peak_fails(self):
        hot = make('hot.wav', 17.5)
        code, out, err = run_cli(hot)
        self.assertEqual(code, 1)
        self.assertIn('true peak', err)

    def test_unreadable_clip_fails(self):
        code, out, _ = run_cli(FOLDER / 'missing.wav', self.mid)
        self.assertEqual(code, 1)
        self.assertIn('FAIL', out)

    def test_does_not_modify_clip(self):
        before = self.mid.read_bytes()
        run_cli(self.mid)
        self.assertEqual(self.mid.read_bytes(), before)


class JsonTests(unittest.TestCase):
    """``--json`` with ``measure`` stubbed, so no FFmpeg or media is needed."""

    @staticmethod
    def run_json(levels, *extra):
        def fake(path, ffmpeg=None):
            value = levels[Path(path).name]
            if isinstance(value, str):
                raise RuntimeError(value)
            return dict(integrated=value[0], peak=value[1])
        with mock.patch.object(cl, 'measure', fake):
            return run_cli('--json', *extra, *[f'/x/{name}' for name in levels])

    def test_clean_run_is_one_sorted_object(self):
        code, out, err = self.run_json({'b.wav': (-16.0, -3.0), 'a.wav': (-18.0, -2.0)})
        self.assertEqual((code, err), (0, ''))
        self.assertEqual(len(out.splitlines()), 1)
        doc = json.loads(out)
        self.assertEqual(doc['schema'], 'simvltanea.loudness/1')
        self.assertEqual((doc['checked_files'], doc['spread_lu'], doc['max_spread_lu'], doc['max_true_peak_dbtp']),
                         (2, 2.0, 6.0, -1.0))
        self.assertIs(doc['pass'], True)
        self.assertEqual([f['file'] for f in doc['files']], ['/x/a.wav', '/x/b.wav'])
        self.assertEqual(doc['files'][0], dict(file='/x/a.wav', integrated_lufs=-18.0, true_peak_dbtp=-2.0,
                                               peak_over=False))
        self.assertEqual(out, self.run_json({'a.wav': (-18.0, -2.0), 'b.wav': (-16.0, -3.0)})[1])

    def test_wide_spread_fails_with_text_exit_code(self):
        levels = {'a.wav': (-30.0, -5.0), 'b.wav': (-12.0, -5.0)}
        code, out, _ = self.run_json(levels)
        self.assertEqual(code, 1)
        doc = json.loads(out)
        self.assertIs(doc['pass'], False)
        self.assertEqual(doc['spread_lu'], 18.0)
        with mock.patch.object(cl, 'measure', lambda p, ffmpeg=None: dict(integrated=levels[Path(p).name][0], peak=-5.0)):
            self.assertEqual(run_cli('/x/a.wav', '/x/b.wav')[0], code)

    def test_hot_peak_fails_and_is_flagged(self):
        code, out, _ = self.run_json({'a.wav': (-16.0, -0.2), 'b.wav': (-16.0, -3.0)})
        doc = json.loads(out)
        self.assertEqual(code, 1)
        self.assertIs(doc['pass'], False)
        self.assertEqual([f['peak_over'] for f in doc['files']], [True, False])

    def test_report_only_exits_zero_but_pass_is_false(self):
        code, out, _ = self.run_json({'a.wav': (-16.0, -0.2)}, '--report-only')
        self.assertEqual(code, 0)
        self.assertIs(json.loads(out)['pass'], False)

    def test_unmeasurable_clip_has_error_field_and_exit_one(self):
        code, out, err = self.run_json({'a.wav': (-16.0, -3.0), 'b.wav': 'a.wav is silent\nmore'})
        doc = json.loads(out)
        self.assertEqual(code, 1)
        self.assertIs(doc['pass'], False)
        self.assertEqual(doc['files'][1]['error'], 'a.wav is silent')
        self.assertIsNone(doc['files'][1]['integrated_lufs'])
        self.assertIn('1 of 2 clips could not be measured', err)

    def test_text_output_is_unchanged_without_flag(self):
        with mock.patch.object(cl, 'measure', lambda p, ffmpeg=None: dict(integrated=-16.0, peak=-3.0)):
            code, out, _ = run_cli('/x/a.wav')
        self.assertEqual(code, 0)
        self.assertIn('/x/a.wav: -16.0 LUFS, true peak -3.0 dBTP', out)
        self.assertTrue(out.rstrip().endswith('All clear: loudness is even and peaks are safe'))


if __name__ == '__main__':
    unittest.main()
