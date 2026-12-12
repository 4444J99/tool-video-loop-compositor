"""The sound check on exported clips: audio stream, volumedetect levels, silencedetect stretches.

Requires FFmpeg; a missing tool fails, nothing skips. Clips are generated with lavfi; no media is checked in.
"""
from __future__ import annotations

import shutil
import sys
import tempfile
import unittest
from pathlib import Path

from simvltanea import subprocess_retry as retry
from tools.publishing import check_sound as cs

FOLDER = Path(tempfile.gettempdir())  # replaced per test class in setUpClass
ROOT = Path(__file__).resolve().parents[2]
VIDEO = ['-f', 'lavfi', '-i', 'color=c=gray:s=64x64:r=10']


def make_short_audio(name):
    """A 6 s video whose 1.5 s audible soundtrack ends early."""
    target = FOLDER / name
    retry.run(['ffmpeg', '-v', 'error', '-y', *VIDEO, '-f', 'lavfi', '-i', 'sine=frequency=440:duration=1.5',
               '-t', '6', '-c:v', 'libx264', '-pix_fmt', 'yuv420p', '-c:a', 'aac', str(target)],
              check=True, capture_output=True)
    return target


def make(name, audio=None, seconds=3):
    """A clip of ``seconds`` with an optional lavfi audio source or filter graph."""
    target = FOLDER / name
    cmd = ['ffmpeg', '-v', 'error', '-y', *VIDEO]
    if audio:
        cmd += ['-f', 'lavfi', '-i', audio]
    cmd += ['-t', str(seconds), '-c:v', 'libx264', '-pix_fmt', 'yuv420p']
    cmd += ['-c:a', 'aac'] if audio else ['-an']
    retry.run([*cmd, str(target)], check=True, capture_output=True)
    return target


class ParseTests(unittest.TestCase):
    def test_volumes(self):
        self.assertEqual(cs.volumes('mean_volume: -20.5 dB\nmax_volume: -3.0 dB\n'), (-20.5, -3.0))

    def test_missing_volumes_count_as_silence(self):
        self.assertEqual(cs.volumes(''), (float('-inf'), float('-inf')))

    def test_silence_with_duration(self):
        report = 'silence_start: 1.0\nsilence_end: 3.5 | silence_duration: 2.5\n'
        self.assertAlmostEqual(cs.longest_silence(report), 2.5)

    def test_silence_without_end_runs_to_the_end(self):
        report = 'Duration: 00:00:04.00, start\nsilence_start: 1.5\n'
        self.assertAlmostEqual(cs.longest_silence(report), 2.5)

    def test_no_silence_is_zero(self):
        self.assertEqual(cs.longest_silence('Duration: 00:00:04.00\n'), 0.0)


class ClipTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        global FOLDER
        FOLDER = Path(tempfile.mkdtemp(prefix='check-sound-'))
        cls.addClassCleanup(shutil.rmtree, FOLDER, ignore_errors=True)
        cls.tone = make('tone.mp4', 'sine=frequency=440:duration=3')
        cls.silent = make('silent.mp4', 'anullsrc=r=44100:cl=mono')
        cls.none = make('none.mp4')
        cls.mixed = make('mixed.mp4', 'aevalsrc=if(lt(t\\,1)\\,sin(440*2*PI*t)\\,0):s=44100:d=4', seconds=4)
        cls.truncated = make_short_audio('truncated.mp4')
        cls.quiet = make('quiet.mp4', 'sine=frequency=440:duration=3,volume=-45dB')

    def test_a_normal_clip_passes(self):
        self.assertEqual(cs.check_sound(self.tone), [])

    def test_a_silent_clip_fails_with_its_silent_stretch(self):
        found = cs.check_sound(self.silent)
        self.assertTrue(any('silent for' in text for text in found), found)

    def test_a_clip_without_audio_fails(self):
        self.assertEqual(cs.check_sound(self.none), ['no audio stream'])

    def test_a_long_silent_tail_fails(self):
        self.assertGreaterEqual(cs.measure(self.mixed)['silence'], 2.5)
        self.assertTrue(cs.check_sound(self.mixed))

    def test_audio_ending_before_the_video_fails(self):
        self.assertGreaterEqual(cs.measure(self.truncated)['silence'], 3.5)
        self.assertTrue(any('silent for' in t for t in cs.check_sound(self.truncated)))

    def test_a_quiet_mix_fails_on_level(self):
        found = cs.check_sound(self.quiet)
        self.assertTrue(any('max volume' in text for text in found), found)

    def run_cli(self, *args):
        return retry.run([sys.executable, '-m', 'tools.publishing.check_sound', *args],
                         cwd=ROOT, capture_output=True, text=True)

    def test_command_names_the_failed_clip_and_exits_one(self):
        result = self.run_cli(str(self.tone), str(self.silent))
        self.assertEqual(result.returncode, 1)
        self.assertIn(f'{self.silent}: FAIL', result.stdout)
        self.assertIn('silent for 3.0', result.stdout)
        self.assertNotIn(f'{self.tone}: FAIL', result.stdout)
        self.assertIn('FAIL', result.stderr)

    def test_command_reports_an_unreadable_clip_and_goes_on(self):
        result = self.run_cli(str(FOLDER / 'missing.mp4'), str(self.silent))
        self.assertEqual(result.returncode, 1)
        self.assertIn('missing.mp4: FAIL', result.stdout)
        self.assertIn(f'{self.silent}: FAIL', result.stdout)

    def test_builder_forwards_allow_silent_to_the_verifier(self):
        from tools.publishing import build_post_pack as bpp
        command = bpp.post_verify_command(Path('p.json'), ['a.mp4', 'b.mp4'])
        self.assertEqual(command[-4:], ['--allow-silent', 'a.mp4', '--allow-silent', 'b.mp4'])
        self.assertNotIn('--allow-silent', bpp.post_verify_command(Path('p.json')))

    def test_command_exits_zero_on_normal_clips(self):
        result = self.run_cli(str(self.tone))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('All clear', result.stdout)

    def test_allow_silent_exempts_a_named_clip(self):
        result = self.run_cli('--allow-silent', 'none.mp4', str(self.none), str(self.tone))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn('silent allowed', result.stdout)

    def _place(self, name, subdir):
        """Copy a generated clip into a subdirectory and return its path."""
        target = FOLDER / subdir / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(self.silent, target)
        return target

    def test_shared_basename_in_directories_is_refused_up_front(self):
        """--allow-silent post.mp4 must not exempt two clips named post.mp4."""
        first = self._place('post.mp4', 'one')
        second = self._place('post.mp4', 'two')
        result = self.run_cli('--allow-silent', 'post.mp4', str(first), str(second))
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn('post.mp4', result.stderr)
        self.assertIn(str(first), result.stderr)
        self.assertIn(str(second), result.stderr)

    def test_exact_path_exemption_covers_only_its_clip(self):
        """Exempting one post.mp4 by full path leaves the other to fail."""
        first = self._place('post.mp4', 'one')
        second = self._place('post.mp4', 'two')
        result = self.run_cli('--allow-silent', str(first), str(first), str(second))
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn(f'{first}: silent allowed', result.stdout)
        self.assertIn(f'{second}: FAIL', result.stdout)

    def test_unambiguous_basename_still_exempts(self):
        """A basename naming a single clip still exempts it."""
        first = self._place('post.mp4', 'one')
        result = self.run_cli('--allow-silent', 'post.mp4', str(first))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn(f'{first}: silent allowed', result.stdout)

    def test_repeated_path_with_exact_path_exemption_passes(self):
        """The same clip listed twice is not ambiguity for an exact-path exemption."""
        result = self.run_cli(str(self.silent), str(self.silent), str(self.silent),
                              str(self.tone), '--allow-silent', str(self.silent))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(result.stdout.count(f'{self.silent}: silent allowed'), 3)

    def test_repeated_path_with_basename_exemption_passes(self):
        """A basename exemption sees one distinct file behind repeated paths."""
        result = self.run_cli(str(self.silent), str(self.silent), str(self.tone),
                              '--allow-silent', 'silent.mp4')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn(f'{self.silent}: silent allowed', result.stdout)


if __name__ == '__main__':
    unittest.main()
