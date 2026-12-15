"""Tests for the SoundAnalysis speech/music gate on recorded classifier output.

No Swift or FFmpeg is needed: the classifier's real output lines, recorded beside
the season folders, are fed through the parser and the stated limits. The skip
paths are exercised with mocks.
"""
from __future__ import annotations

import io
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest import mock

import tools.paths  # noqa: F401 - puts src/ on sys.path for a checkout without an install
from tools.publishing import sound_classify as sc

# Recorded lines from scout/source-sound.txt and season verify.txt output.
SPEECHY = '20947a913f84.wav windows=4 speechTop=2 maxSpeech=0.534 | speech:2 car_horn:1 music:1'
MUSIC_LED = '7dd7e0eef837.wav windows=3 speechTop=0 maxSpeech=0.094 | music:2 air_horn:1'
AMBIENT = '05cb9ee25dd4.wav windows=0 speechTop=0 maxSpeech=0.000 | '
BED = 'post-01.wav windows=11 speechTop=0 maxSpeech=0.084 | waterfall:3 water:3 music:3 rain:2'
ERROR = '/tmp/x.wav ERROR Error Domain=NSOSStatusErrorDomain Code=1954115647'


def entry(line):
    parsed = sc.parse_line(line)
    assert parsed is not None, line
    return parsed


class ParseTests(unittest.TestCase):
    def test_parses_counts_and_top_labels(self):
        got = entry(SPEECHY)
        self.assertEqual(got['name'], '20947a913f84.wav')
        self.assertEqual(got['windows'], 4)
        self.assertEqual(got['speech_top'], 2)
        self.assertEqual(got['max_speech'], 0.534)
        self.assertEqual(got['tops'], {'speech': 2, 'car_horn': 1, 'music': 1})

    def test_empty_tops_after_bar(self):
        got = entry(AMBIENT)
        self.assertEqual(got['windows'], 0)
        self.assertEqual(got['tops'], {})

    def test_error_and_foreign_lines_do_not_parse(self):
        self.assertIsNone(sc.parse_line(ERROR))
        self.assertIsNone(sc.parse_line('not classifier output'))
        self.assertIsNone(sc.parse_line(''))


class JudgeTests(unittest.TestCase):
    def test_speech_top_windows_fail(self):
        reasons = sc.judge(entry(SPEECHY), sc.SPEECH_CONFIDENCE_LIMIT,
                           sc.SPEECH_TOP_LIMIT, sc.MUSIC_SHARE_LIMIT, sc.MIN_WINDOWS)
        self.assertTrue(any('speech top' in r for r in reasons))

    def test_speech_confidence_alone_fails(self):
        # speechTop=0 but a high maxSpeech still convicts: the limit is stated, not implied.
        line = 'a.wav windows=9 speechTop=0 maxSpeech=0.900 | water:5 rain:4'
        reasons = sc.judge(entry(line), sc.SPEECH_CONFIDENCE_LIMIT,
                           sc.SPEECH_TOP_LIMIT, sc.MUSIC_SHARE_LIMIT, sc.MIN_WINDOWS)
        self.assertEqual(len(reasons), 1)
        self.assertIn('maxSpeech', reasons[0])

    def test_relaxed_speech_limit_passes_recorded_clip(self):
        reasons = sc.judge(entry(SPEECHY), 0.6, 2, sc.MUSIC_SHARE_LIMIT, sc.MIN_WINDOWS)
        self.assertEqual(reasons, [])

    def test_music_led_clip_fails_on_share(self):
        reasons = sc.judge(entry(MUSIC_LED), sc.SPEECH_CONFIDENCE_LIMIT,
                           sc.SPEECH_TOP_LIMIT, sc.MUSIC_SHARE_LIMIT, sc.MIN_WINDOWS)
        self.assertTrue(any('music top' in r for r in reasons))

    def test_music_minority_in_ambient_bed_passes(self):
        reasons = sc.judge(entry(BED), sc.SPEECH_CONFIDENCE_LIMIT,
                           sc.SPEECH_TOP_LIMIT, sc.MUSIC_SHARE_LIMIT, sc.MIN_WINDOWS)
        self.assertEqual(reasons, [])

    def test_zero_windows_is_unscreened(self):
        reasons = sc.judge(entry(AMBIENT), sc.SPEECH_CONFIDENCE_LIMIT,
                           sc.SPEECH_TOP_LIMIT, sc.MUSIC_SHARE_LIMIT, sc.MIN_WINDOWS)
        self.assertTrue(any('windows' in r for r in reasons))

    def test_clean_line_passes(self):
        line = 'b.wav windows=15 speechTop=0 maxSpeech=0.045 | water:12 rain:3'
        self.assertEqual(sc.judge(entry(line), sc.SPEECH_CONFIDENCE_LIMIT,
                                  sc.SPEECH_TOP_LIMIT, sc.MUSIC_SHARE_LIMIT,
                                  sc.MIN_WINDOWS), [])

    def test_format_line_shows_status_and_labels(self):
        text = sc.format_line(entry(MUSIC_LED), ['music top in 2/3 windows (share limit 0.5)'])
        self.assertIn('music=2/3', text)
        self.assertIn('air_horn:1', text)
        self.assertTrue(text.endswith('FAIL (music top in 2/3 windows (share limit 0.5))'))
        ok = sc.format_line(entry(BED), [])
        self.assertTrue(ok.endswith('OK'))


class SkipTests(unittest.TestCase):
    def test_no_swiftc_skips_cleanly(self):
        with tempfile.TemporaryDirectory() as temp:
            clip = Path(temp) / 'a.wav'
            clip.write_bytes(b'')
            with mock.patch.object(sc, 'find_swiftc', return_value=None):
                lines, failed = sc.run([clip], workdir=Path(temp) / 'w')
        self.assertEqual(lines, [])
        self.assertFalse(failed)

    def test_missing_soundanalysis_module_skips_cleanly(self):
        done = subprocess.CompletedProcess(
            args=[], returncode=1,
            stdout='', stderr='classify.swift:3:8: error: no such module \'SoundAnalysis\'')
        with tempfile.TemporaryDirectory() as temp, \
                mock.patch.object(sc, 'find_swiftc', return_value='/usr/bin/swiftc'), \
                mock.patch.object(sc.subprocess, 'run', return_value=done), \
                redirect_stderr(io.StringIO()) as err:
            lines, failed = sc.run([Path(temp) / 'a.wav'], workdir=Path(temp) / 'w')
        self.assertEqual(lines, [])
        self.assertFalse(failed)
        self.assertIn('skipped', err.getvalue())

    def test_other_compile_error_raises(self):
        done = subprocess.CompletedProcess(args=[], returncode=1, stdout='',
                                           stderr='classify.swift:1:1: error: unexpected')
        with tempfile.TemporaryDirectory() as temp, \
                mock.patch.object(sc, 'find_swiftc', return_value='/usr/bin/swiftc'), \
                mock.patch.object(sc.subprocess, 'run', return_value=done):
            with self.assertRaises(RuntimeError):
                sc.run([Path(temp) / 'a.wav'], workdir=Path(temp) / 'w')


class ReviewFixTests(unittest.TestCase):
    def test_undefined_symbol_is_not_a_skip(self):
        done = subprocess.CompletedProcess(args=[], returncode=1, stdout='',
                                           stderr="classify.swift:9:7: error: cannot find 'x' in scope")
        with tempfile.TemporaryDirectory() as temp, \
                mock.patch.object(sc.subprocess, 'run', return_value=done):
            with self.assertRaises(RuntimeError):
                sc.compile_classifier(Path(temp), swiftc='/usr/bin/swiftc')

    def test_ffmpeg_selects_first_audio_stream(self):
        done = subprocess.CompletedProcess(args=[], returncode=0, stdout=b'', stderr=b'')
        with mock.patch.object(sc.subprocess, 'run', return_value=done) as run:
            sc.extract_wav(Path('a.mp4'), Path('o.wav'), ffmpeg='ffmpeg')
        cmd = run.call_args[0][0]
        self.assertEqual(cmd[cmd.index('-map') + 1], '0:a:0')

    def test_full_histogram_gates_music_beyond_four_labels(self):
        line = 'a.wav windows=9 speechTop=0 maxSpeech=0.100000 | water:2 rain:2 waterfall:2 wind:2 music:1'
        entry = sc.parse_line(line)
        self.assertEqual(entry['tops']['music'], 1)
        self.assertTrue(sc.judge(entry, 0.27, 0, 0.1, 1))

    def test_precision_kept_for_speech_limit(self):
        entry = sc.parse_line('a.wav windows=3 speechTop=0 maxSpeech=0.270400 | water:3')
        self.assertTrue(sc.judge(entry, 0.27, 0, 0.5, 1))

    def test_error_line_names_original_clip_and_long_names_are_safe(self):
        with tempfile.TemporaryDirectory() as temp:
            work = Path(temp) / 'w'
            clip = Path(temp) / ('x' * 248 + '.mp4')
            clip.write_bytes(b'')
            done = subprocess.CompletedProcess(args=[], returncode=0, stdout='', stderr='')

            def fake_run(cmd, **kw):
                if str(cmd[0]) == 'ffmpeg':
                    Path(cmd[-1]).write_bytes(b'')
                    self.assertLessEqual(len(Path(cmd[-1]).name), 255)
                    return subprocess.CompletedProcess(cmd, 0, b'', b'')
                return subprocess.CompletedProcess(cmd, 0, f'{cmd[1]} ERROR boom\n', '')
            with mock.patch.object(sc, 'compile_classifier', return_value=work / 'classify'), \
                    mock.patch.object(sc.subprocess, 'run', side_effect=fake_run):
                lines, failed = sc.run([clip], workdir=work, ffmpeg='ffmpeg')
        self.assertTrue(failed)
        self.assertIn(clip.name + ' ERROR boom', lines[0])


class MainTests(unittest.TestCase):
    def test_missing_file_is_usage_error(self):
        self.assertEqual(sc.main(['does-not-exist.mp4']), 2)

    def test_bad_limits_are_usage_error(self):
        with tempfile.NamedTemporaryFile(suffix='.wav') as tmp:
            self.assertEqual(sc.main([tmp.name, '--max-music-share', '1.5']), 2)


if __name__ == '__main__':
    unittest.main()
