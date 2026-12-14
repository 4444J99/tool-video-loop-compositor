"""The frozen-picture check on recorded clips: one moving and one still fixture, plus the report parser.

Requires FFmpeg; a missing tool fails, nothing skips.
"""
from __future__ import annotations

import shutil
import unittest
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
