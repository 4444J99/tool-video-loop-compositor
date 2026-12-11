"""The nearly-motion check on exported clips: freezedetect holds joined across short gaps.

Requires FFmpeg; a missing tool fails, nothing skips.
"""
from __future__ import annotations

import shutil
import sys
import unittest
from pathlib import Path

from simvltanea import subprocess_retry as retry
from tools.paths import WORK_DIR
from tools.publishing import check_motion as cm

FOLDER = WORK_DIR / 'check-motion-test'
ROOT = Path(__file__).resolve().parents[2]


def make(name, source, seconds=4, extra=()):
    target = FOLDER / name
    retry.run(['ffmpeg', '-v', 'error', '-y', '-f', 'lavfi', '-i', source, '-t', str(seconds), *extra,
                    '-c:v', 'libx264', '-pix_fmt', 'yuv420p', str(target)], check=True, capture_output=True)
    return target


def concat(name, segments):
    """Join ``segments`` (paths) with the concat demuxer into ``name``."""
    list_file = FOLDER / (name + '.txt')
    list_file.write_text('\n'.join(f"file '{seg}'" for seg in segments) + '\n', encoding='utf-8')
    target = FOLDER / name
    retry.run(['ffmpeg', '-v', 'error', '-y', '-f', 'concat', '-safe', '0', '-i', str(list_file),
                    '-c', 'copy', str(target)], check=True, capture_output=True)
    return target


class JoinTests(unittest.TestCase):
    def test_holds_within_the_gap_join_into_one_stretch(self):
        report = ('[lavfi.freezedetect @ 0x0] freeze_start: 1.0\n'
                  '[lavfi.freezedetect @ 0x0] freeze_duration: 0.6\n'
                  '[lavfi.freezedetect @ 0x0] freeze_end: 1.6\n'
                  '[lavfi.freezedetect @ 0x0] freeze_start: 1.64\n'
                  '[lavfi.freezedetect @ 0x0] freeze_duration: 0.6\n'
                  '[lavfi.freezedetect @ 0x0] freeze_end: 2.24\n')
        self.assertAlmostEqual(cm.longest_stretch(report), 1.24)

    def test_holds_farther_than_the_gap_stay_separate(self):
        report = ('freeze_start: 1.0\nfreeze_duration: 0.6\nfreeze_end: 1.6\n'
                  'freeze_start: 1.7\nfreeze_duration: 0.6\nfreeze_end: 2.3\n')
        self.assertAlmostEqual(cm.longest_stretch(report), 0.6)

    def test_a_hold_with_no_duration_runs_to_the_end(self):
        report = 'Duration: 00:00:04.00, start\nfreeze_start: 2.0\n'
        self.assertAlmostEqual(cm.longest_stretch(report), 2.0)

    def test_a_freeze_of_exactly_the_threshold_fails(self):
        stretch = cm.longest_stretch('freeze_start: 0.4\nfreeze_duration: 1\n')
        self.assertLess(stretch, 1.0)  # float error: 0.9999999999999999
        result = retry.run([sys.executable, '-c',
                                 'import sys\nfrom unittest import mock\nfrom tools.publishing import check_motion as cm\n'
                                 'with mock.patch.object(cm, "check_motion", return_value=%r):\n'
                                 '    sys.exit(cm.main(["x.mp4"]))' % stretch],
                                cwd=ROOT, capture_output=True, text=True)
        self.assertEqual(result.returncode, 1, result.stdout)

    def test_a_hold_ends_at_the_given_video_length_not_the_container(self):
        report = 'Duration: 00:00:04.00, start\nfreeze_start: 1.4\n'
        self.assertAlmostEqual(cm.longest_stretch(report, length=2.0), 0.6)

    def test_holds_exactly_the_gap_apart_join_despite_float_error(self):
        report = 'freeze_start: 0\nfreeze_duration: 0.6\nfreeze_start: 0.685\nfreeze_duration: 0.6\n'
        self.assertAlmostEqual(cm.longest_stretch(report), 1.285)

    def test_no_freeze_is_zero(self):
        self.assertEqual(cm.longest_stretch('Duration: 00:00:04.00\n'), 0.0)


class ClipTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        shutil.rmtree(FOLDER, ignore_errors=True)
        FOLDER.mkdir(parents=True)
        cls.addClassCleanup(shutil.rmtree, FOLDER, True)
        cls.moving = make('moving.mp4', 'testsrc2=size=160x120:rate=25')
        segments = [
            make('seg-move-1.mp4', 'testsrc2=size=160x120:rate=25', 1.0),
            make('seg-hold-1.mp4', 'color=c=blue:size=160x120:rate=25', 0.6),
            make('seg-gap.mp4', 'testsrc2=size=160x120:rate=25', 0.04),
            make('seg-hold-2.mp4', 'color=c=blue:size=160x120:rate=25', 0.6),
            make('seg-move-2.mp4', 'testsrc2=size=160x120:rate=25', 1.0),
        ]
        cls.holds = concat('holds.mp4', segments)
        # A still frame with one moving corner: the whole clip keeps moving but the
        # right half is a held picture.
        retry.run(['ffmpeg', '-v', 'error', '-y',
                    '-f', 'lavfi', '-i', 'color=c=blue:size=160x120:rate=25',
                    '-f', 'lavfi', '-i', 'testsrc2=size=80x120:rate=25',
                    '-filter_complex', '[0:v][1:v]overlay=0:0:format=auto',
                    '-t', '4', '-c:v', 'libx264', '-pix_fmt', 'yuv420p',
                    str(FOLDER / 'corner.mp4')], check=True, capture_output=True)
        cls.corner = FOLDER / 'corner.mp4'
        # Moves for one second, then holds the last picture to the end of the file.
        cls.tail = make('tail.mp4', 'testsrc2=size=160x120:rate=25', 8,
                        ['-vf', 'trim=end=1,tpad=stop_mode=clone:stop=175'])

    def test_a_moving_clip_passes(self):
        self.assertEqual(cm.check_motion(self.moving), 0.0)

    def test_two_holds_zero_point_zero_four_apart_fail_as_one_stretch(self):
        stretch = cm.check_motion(self.holds)
        self.assertAlmostEqual(stretch, 1.24, places=1)
        self.assertGreaterEqual(stretch, 1.0)

    def test_a_hold_that_runs_to_the_end_counts(self):
        self.assertGreaterEqual(cm.check_motion(self.tail), 6.0)

    def test_a_hold_stops_at_the_video_end_when_audio_is_longer(self):
        retry.run(['ffmpeg', '-v', 'error', '-y', '-f', 'lavfi', '-i', 'testsrc2=size=160x120:rate=25',
                   '-f', 'lavfi', '-i', 'sine=frequency=440', '-t', '4', '-map', '0:v', '-map', '1:a',
                   '-vf', 'trim=end=1.4,tpad=stop_mode=clone:stop=15', '-c:v', 'libx264',
                   '-pix_fmt', 'yuv420p', '-c:a', 'aac', str(FOLDER / 'audio-long.mp4')],
                  check=True, capture_output=True)
        self.assertLess(cm.check_motion(FOLDER / 'audio-long.mp4'), 1.0)

    def _audio_clip(self, name, extra_in, filters):
        target = FOLDER / name
        retry.run(['ffmpeg', '-v', 'error', '-y', *extra_in, '-f', 'lavfi', '-i', 'testsrc2=size=160x120:rate=25',
                   '-f', 'lavfi', '-i', 'sine=frequency=440', '-t', '4', '-map', '1:v', '-map', '2:a',
                   '-vf', filters, '-c:v', 'libx264', '-pix_fmt', 'yuv420p', '-c:a', 'aac', str(target)],
                  check=True, capture_output=True)
        return target

    def test_matroska_with_longer_audio_stops_at_the_video_end(self):
        target = self._audio_clip('audio-long.mkv', ['-f', 'lavfi', '-i', 'anullsrc'],
                                  'trim=end=1.4,tpad=stop_mode=clone:stop=15')
        self.assertLess(cm.check_motion(target), 1.0)

    def test_video_delayed_against_the_audio_keeps_its_terminal_hold(self):
        target = self._audio_clip('delayed.mp4', ['-f', 'lavfi', '-i', 'anullsrc'],
                                  'trim=end=1.4,tpad=stop_mode=clone:stop=15,setpts=PTS+1/TB')
        self.assertGreater(cm.check_motion(target), 0.5)

    def test_whole_clip_passes_when_only_a_corner_moves(self):
        self.assertLess(cm.check_motion(self.corner), 1.0)

    def test_a_crop_of_the_still_region_fails(self):
        self.assertGreaterEqual(cm.check_motion(self.corner, crop='80:120:80:0'), 4.0)

    def test_command_exits_one_on_a_long_stretch(self):
        result = retry.run([sys.executable, '-m', 'tools.publishing.check_motion', str(self.holds)],
                                cwd=ROOT, capture_output=True, text=True)
        self.assertEqual(result.returncode, 1)
        self.assertIn('1.24', result.stdout)
        self.assertIn('FAIL', result.stderr)

    def test_command_exits_zero_on_moving_clips(self):
        result = retry.run([sys.executable, '-m', 'tools.publishing.check_motion',
                                 str(self.moving), str(self.corner)],
                                cwd=ROOT, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('All clear', result.stdout)
