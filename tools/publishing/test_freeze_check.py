"""The frozen-picture check on recorded clips: one moving and one still fixture, plus the report parser.

Requires FFmpeg; a missing tool fails, nothing skips.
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
from tools.paths import WORK_DIR
from tools.publishing import freeze_check as fc
from tools.publishing import layout_clips, version_clips

FOLDER = WORK_DIR / 'freeze-check-test'


def make(name, source, seconds=4, extra=()):
    target = FOLDER / name
    retry.run(['ffmpeg', '-v', 'error', '-y', '-f', 'lavfi', '-i', source, '-t', str(seconds), *extra,
                    '-c:v', 'libx264', '-pix_fmt', 'yuv420p', str(target)], check=True, capture_output=True)
    return target


class FreezeReportTests(unittest.TestCase):
    def test_sums_finished_freezes(self):
        report = ('lavfi.freezedetect.freeze_start: 1\nlavfi.freezedetect.freeze_duration: 2.5\n'
                  'lavfi.freezedetect.freeze_end: 3.5\nlavfi.freezedetect.freeze_start: 5\n'
                  'lavfi.freezedetect.freeze_duration: 1.5\n')
        self.assertAlmostEqual(fc.frozen_seconds(report), 4.0)

    def test_a_freeze_with_no_duration_runs_to_the_end(self):
        report = 'Duration: 00:00:08.00, start\nlavfi.freezedetect.freeze_start: 2.5\n'
        self.assertAlmostEqual(fc.frozen_seconds(report), 5.5)

    def test_a_scripted_pause_is_not_counted(self):
        report = 'lavfi.freezedetect.freeze_start: 4.1\nlavfi.freezedetect.freeze_duration: 1.9\n'
        self.assertAlmostEqual(fc.frozen_seconds(report), 1.9)
        self.assertAlmostEqual(fc.frozen_seconds(report, ((3.5, 6.5),)), 0.0)
        self.assertAlmostEqual(fc.frozen_seconds(report, ((3.5, 5.0),)), 1.0)

    def test_no_freeze_is_zero(self):
        self.assertEqual(fc.frozen_seconds('Duration: 00:00:08.00\n'), 0.0)


class FreezeCommandTests(unittest.TestCase):
    """The command and its ``--json`` mode, with the ffmpeg report stubbed so nothing is encoded."""

    REPORTS = {
        'moving.mp4': 'lavfi.freezedetect.freeze_start: 1\nlavfi.freezedetect.freeze_duration: 0.5\n',
        'still.mp4': 'lavfi.freezedetect.freeze_start: 1\nlavfi.freezedetect.freeze_duration: 2.5\n',
        'broken.mp4': RuntimeError('ffmpeg freezedetect failed on broken.mp4 with exit status 1:\nboom'),
    }

    def setUp(self):
        folder = Path(tempfile.mkdtemp(prefix='freeze-cli-'))
        self.addCleanup(shutil.rmtree, folder, ignore_errors=True)
        for name in self.REPORTS:
            (folder / name).write_bytes(b'x')
        self.folder = folder

    def run_cli(self, *names, json_mode=False, raw=()):
        def fake(path, ffmpeg=None):
            value = self.REPORTS[Path(path).name]
            if isinstance(value, Exception):
                raise value
            return value
        args = (['--json'] if json_mode else []) + [str(self.folder / n) for n in names] + list(raw)
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = fc.main(args, measure=fake)
        return code, out.getvalue(), err.getvalue()

    def test_clean_json(self):
        code, out, err = self.run_cli('moving.mp4', json_mode=True)
        self.assertEqual((code, err), (0, ''))
        self.assertEqual(len(out.splitlines()), 1)
        doc = json.loads(out)
        self.assertEqual((doc['schema'], doc['checked_files'], doc['pass']), ('simvltanea.freeze-check/1', 1, True))
        entry = doc['files'][0]
        self.assertEqual((entry['file'], entry['pass'], entry['frozen_seconds']), (str(self.folder / 'moving.mp4'), True, 0.5))
        self.assertEqual(entry['spans'], [dict(start=1.0, end=1.5, duration=0.5)])

    def test_frozen_clip_json_matches_text_exit_code(self):
        code, out, _ = self.run_cli('moving.mp4', 'still.mp4', json_mode=True)
        text_code, text_out, _ = self.run_cli('moving.mp4', 'still.mp4')
        doc = json.loads(out)
        self.assertEqual((code, text_code), (1, 1))
        self.assertIs(doc['pass'], False)
        self.assertEqual([f['pass'] for f in doc['files']], [True, False])
        self.assertEqual([f['file'] for f in doc['files']], sorted(f['file'] for f in doc['files']))
        self.assertEqual(doc['files'][1]['spans'], [dict(start=1.0, end=3.5, duration=2.5)])
        self.assertIn('still.mp4: FAIL holds a still picture for 2.5 s', text_out)

    def test_clean_text_run_exits_zero(self):
        code, out, _ = self.run_cli('moving.mp4')
        self.assertEqual(code, 0)
        self.assertTrue(out.rstrip().endswith('All clear: every clip moves'))

    def test_ffmpeg_failure_is_reported_per_file(self):
        code, out, _ = self.run_cli('broken.mp4', json_mode=True)
        doc = json.loads(out)
        self.assertEqual(code, 1)
        self.assertIn('freezedetect failed on broken.mp4', doc['files'][0]['error'])
        self.assertIsNone(doc['files'][0]['frozen_seconds'])

    def test_missing_input_exits_two_with_nothing_on_stdout(self):
        for json_mode in (False, True):
            code, out, err = self.run_cli('moving.mp4', raw=[str(self.folder / 'nope.mp4')], json_mode=json_mode)
            self.assertEqual((code, out), (2, ''))
            self.assertIn('nope.mp4: not a file', err)

    def test_ffmpeg_that_cannot_launch_is_a_per_file_failure_and_json_still_prints(self):
        def fake(path, ffmpeg=None):
            if Path(path).name == 'broken.mp4':
                raise OSError(8, 'Exec format error')
            return self.REPORTS[Path(path).name]
        out, err = io.StringIO(), io.StringIO()
        names = [str(self.folder / n) for n in ('broken.mp4', 'moving.mp4')]
        with redirect_stdout(out), redirect_stderr(err):
            code = fc.main(['--json', *names], measure=fake)
        doc = json.loads(out.getvalue())
        self.assertEqual(code, 1)
        self.assertEqual({Path(f['file']).name: f['pass'] for f in doc['files']},
                         {'broken.mp4': False, 'moving.mp4': True})
        self.assertIn('Exec format error', doc['files'][0]['error'])

    def test_a_directory_is_invalid_input(self):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            self.assertEqual(fc.main(['--json', str(self.folder)], measure=lambda p: ''), 2)
        self.assertEqual(out.getvalue(), '')


class FreezeCheckTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        shutil.rmtree(FOLDER, ignore_errors=True)
        FOLDER.mkdir(parents=True)
        cls.addClassCleanup(shutil.rmtree, FOLDER, True)
        cls.moving = make('moving.mp4', 'testsrc2=size=160x120:rate=25')
        cls.still = make('still.mp4', 'color=c=blue:size=160x120:rate=25')
        # moves for one second, then holds the last picture to the end
        cls.tail = make('tail.mp4', 'testsrc2=size=160x120:rate=25', 8, ['-vf', 'trim=end=1,tpad=stop_mode=clone:stop=175'])

    def test_a_moving_clip_passes(self):
        fc.check_moving(self.moving, RuntimeError)

    def test_a_still_clip_is_refused(self):
        with self.assertRaisesRegex(RuntimeError, r'still\.mp4 holds a still picture for [34]\.\d s'):
            fc.check_moving(self.still, RuntimeError)

    def test_a_pause_inside_an_allowed_interval_passes_but_a_longer_stall_does_not(self):
        held = make('held.mp4', 'testsrc2=size=160x120:rate=25', 6,
                    ['-vf', "loop=loop=75:size=1:start=75"])
        for path in (held,):
            with self.assertRaises(RuntimeError):
                fc.check_moving(path, RuntimeError)
            fc.check_moving(path, RuntimeError, allowed=((2.5, 5.5),))
        with self.assertRaises(RuntimeError):
            fc.check_moving(self.still, RuntimeError, allowed=((0.0, 1.0),))

    def test_a_freeze_that_runs_to_the_end_is_refused(self):
        with self.assertRaisesRegex(RuntimeError, r'tail\.mp4 holds a still picture'):
            fc.check_moving(self.tail, RuntimeError)

    def test_each_recorder_raises_its_own_error(self):
        with self.assertRaises(layout_clips.LayoutClipError):
            fc.check_moving(self.still, layout_clips.LayoutClipError)
        with self.assertRaises(version_clips.CaptureError):
            fc.check_moving(self.still, version_clips.CaptureError)

    def test_render_layout_checks_the_written_clip_and_propagates_the_refusal(self):
        seen = []

        def fake_run(command):
            if command[0] == 'ffmpeg-bin':
                pathlib_target = layout_clips.Path(command[-1])
                pathlib_target.write_bytes(b'clip')
                seen.append('written')

        def refuse(path, error, **kwargs):
            seen.append(('checked', path.read_bytes(), error))
            raise error('frozen')

        with mock.patch.object(layout_clips, 'tool', return_value='ffmpeg-bin'), \
                mock.patch.object(layout_clips, 'run', side_effect=fake_run), \
                mock.patch.object(layout_clips, 'build_strips'), mock.patch.object(layout_clips, 'save_state'), \
                mock.patch.object(layout_clips.freeze_check, 'check_moving', side_effect=refuse):
            target = FOLDER / 'layout.mp4'
            with self.assertRaisesRegex(layout_clips.LayoutClipError, 'frozen'):
                layout_clips.render_layout([], FOLDER, 3, 'portrait', target)
        self.assertEqual(seen[-1], ('checked', b'clip', layout_clips.LayoutClipError))
