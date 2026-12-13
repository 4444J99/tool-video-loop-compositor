"""Tests for loop seam sound spike and dip checks on generated audio/video clips.

Requires FFmpeg; a missing tool fails, nothing skips. Clips are generated in a
temporary directory with lossless ALAC in MP4 so sample boundaries stay exact.
"""
from __future__ import annotations

from array import array
import io
import math
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout

import tools.paths  # noqa: F401 - puts src/ on sys.path for a checkout without an install
from simvltanea import subprocess_retry as retry
from tools.publishing import seam_sound_check as ssc

SAMPLE_RATE = ssc.SAMPLE_RATE
DURATION_SECONDS = 2
FRAMES = SAMPLE_RATE * DURATION_SECONDS
TONE_HZ = 400.0
AMPLITUDE = 0.5
FOLDER = Path(tempfile.gettempdir())


def make_sine(hz: float = TONE_HZ, amplitude: float = AMPLITUDE, frames: int = FRAMES) -> tuple[array, array]:
    """Generate stereo float32 sine wave arrays of ``frames`` samples."""
    step = 2.0 * math.pi * hz / SAMPLE_RATE
    left = array('f', (amplitude * math.sin(step * i) for i in range(frames)))
    right = array('f', left)
    return left, right


def encode_mp4(name: str, left: array, right: array) -> Path:
    """Mux stereo float32 samples into an MP4 with lossless ALAC audio and minimal video."""
    target = FOLDER / name
    interleaved = array('f')
    for l_val, r_val in zip(left, right):
        interleaved.append(l_val)
        interleaved.append(r_val)
    if sys.byteorder != 'little':
        interleaved.byteswap()
    duration = len(left) / SAMPLE_RATE
    retry.run(
        [
            'ffmpeg', '-v', 'error', '-y', '-threads', '2',
            '-f', 'lavfi', '-t', f'{duration:.6f}', '-i', 'color=c=gray:s=64x64:r=10',
            '-f', 'f32le', '-ar', str(SAMPLE_RATE), '-ac', '2', '-i', 'pipe:0',
            '-map', '0:v:0', '-map', '1:a:0',
            '-c:v', 'libx264', '-pix_fmt', 'yuv420p',
            '-c:a', 'alac',
            '-shortest',
            str(target),
        ],
        input=interleaved.tobytes(),
        check=True,
        capture_output=True,
    )
    return target


def encode_no_audio_mp4(name: str, seconds: float = 2.0) -> Path:
    """Create a silent video-only MP4 with no audio stream."""
    target = FOLDER / name
    retry.run(
        [
            'ffmpeg', '-v', 'error', '-y', '-threads', '2',
            '-f', 'lavfi', '-t', f'{seconds:.6f}', '-i', 'color=c=gray:s=64x64:r=10',
            '-c:v', 'libx264', '-pix_fmt', 'yuv420p', '-an',
            str(target),
        ],
        check=True,
        capture_output=True,
    )
    return target


def run_cli(*args: object) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = ssc.main([str(a) for a in args])
    return code, out.getvalue(), err.getvalue()


class UnitTests(unittest.TestCase):
    def test_quantile_matches_linear_interpolation(self):
        self.assertAlmostEqual(ssc.quantile([10.0, 20.0, 30.0, 40.0], 0.5), 25.0)
        self.assertAlmostEqual(ssc.quantile([10.0, 20.0, 30.0, 40.0], 0.0), 10.0)
        self.assertAlmostEqual(ssc.quantile([10.0, 20.0, 30.0, 40.0], 1.0), 40.0)
        self.assertAlmostEqual(ssc.quantile([7.0], 0.999), 7.0)

    def test_digital_silence_does_not_divide_by_zero(self):
        left = array('f', [0.0] * SAMPLE_RATE)
        right = array('f', [0.0] * SAMPLE_RATE)
        results = ssc.analyze_samples(left, right, [0.5])
        self.assertEqual(len(results), 2)
        for row in results:
            self.assertEqual(row['spike'], 0.0)
            self.assertEqual(row['dip_db'], 0.0)
            self.assertFalse(row['failed'])

    def test_times_deduplicate_wrap_and_reject_out_of_range(self):
        left, right = make_sine()
        results = ssc.analyze_samples(left, right, [0.0, float(DURATION_SECONDS), 1.0, 1.0])
        self.assertEqual([r['sample'] for r in results], [0, SAMPLE_RATE])
        with self.assertRaises(ValueError):
            ssc.analyze_samples(left, right, [-0.1])
        with self.assertRaises(ValueError):
            ssc.analyze_samples(left, right, [DURATION_SECONDS + 0.5])


class SeamSoundClipTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        global FOLDER
        FOLDER = Path(tempfile.mkdtemp(prefix='seam-sound-check-'))
        cls.addClassCleanup(shutil.rmtree, FOLDER, ignore_errors=True)

        # 1. Steady 400 Hz tone: 800 exact cycles in 2.0 s -> seamless wrap.
        l_steady, r_steady = make_sine()
        cls.steady = encode_mp4('steady.mp4', l_steady, r_steady)

        # 2. 10 ms notch 20 dB down (0.1x) at t = 1.000 s (4 exact cycles).
        l_notch, r_notch = make_sine()
        mid = SAMPLE_RATE
        notch_len = SAMPLE_RATE // 100  # 10 ms = 480 samples
        for i in range(mid, mid + notch_len):
            l_notch[i] *= 0.1
            r_notch[i] *= 0.1
        cls.notch = encode_mp4('notch.mp4', l_notch, r_notch)

        # 3. Single-sample step at t = 1.000 s.
        l_spike, r_spike = make_sine()
        l_spike[mid] += 0.35
        r_spike[mid] += 0.35
        cls.spike = encode_mp4('spike.mp4', l_spike, r_spike)

        # 4. 10 ms notch 20 dB down across the wrap (last 5 ms + first 5 ms).
        l_wrap_dip, r_wrap_dip = make_sine()
        half_notch = notch_len // 2
        for i in range(FRAMES - half_notch, FRAMES):
            l_wrap_dip[i] *= 0.1
            r_wrap_dip[i] *= 0.1
        for i in range(0, half_notch):
            l_wrap_dip[i] *= 0.1
            r_wrap_dip[i] *= 0.1
        cls.wrap_dip = encode_mp4('wrap-dip.mp4', l_wrap_dip, r_wrap_dip)

        # 5. Phase discontinuity at the wrap (400.375 Hz: 800.75 cycles -> -0.5 -> 0.0 jump).
        l_wrap_spike, r_wrap_spike = make_sine(hz=400.375)
        cls.wrap_spike = encode_mp4('wrap-spike.mp4', l_wrap_spike, r_wrap_spike)

        # 6. Video-only clip with no audio stream.
        cls.no_audio = encode_no_audio_mp4('no-audio.mp4')

    def test_steady_tone_passes_with_and_without_at(self):
        code, out, err = run_cli(self.steady)
        self.assertEqual(code, 0, err)
        lines = out.strip().splitlines()
        self.assertEqual(len(lines), 1)
        self.assertIn('0.000 s (wrap)', lines[0])
        self.assertIn('spike', lines[0])
        self.assertIn('dip', lines[0])

        code, out, err = run_cli(self.steady, '--at', '0.500', '--at', '1.000')
        self.assertEqual(code, 0, err)
        lines = out.strip().splitlines()
        self.assertEqual(len(lines), 3)
        self.assertIn('0.000 s (wrap)', lines[0])
        self.assertIn('0.500 s', lines[1])
        self.assertIn('1.000 s', lines[2])
        for line in lines:
            self.assertIn('spike', line)
            self.assertIn('dip', line)
            self.assertIn('OK', line)

    def test_audio_ending_before_picture_fails_wrap_dip(self):
        left, right = make_sine(frames=FRAMES - SAMPLE_RATE // 50)  # 1.98 s of tone
        path = FOLDER / 'short-audio.mp4'
        retry.run(
            ['ffmpeg', '-v', 'error', '-y', '-threads', '2',
             '-f', 'lavfi', '-t', '2', '-i', 'color=c=gray:s=64x64:r=10',
             '-f', 'f32le', '-ar', str(SAMPLE_RATE), '-ac', '2', '-i', 'pipe:0',
             '-map', '0:v:0', '-map', '1:a:0', '-c:v', 'libx264', '-pix_fmt', 'yuv420p',
             '-c:a', 'alac', str(path)],
            input=b''.join(array('f', [a, b]).tobytes() for a, b in zip(left, right)),
            check=True, capture_output=True,
        )
        code, out, err = run_cli(path, '--at', '1.990')
        self.assertEqual(code, 1, out + err)
        self.assertIn('1.990 s', out)
        self.assertIn('dip <=', out)

    def test_fit_to_playback_pads_and_trims(self):
        left, right = make_sine(frames=100)
        padded_l, padded_r = ssc.fit_to_playback(left, right, 150 / SAMPLE_RATE)
        self.assertEqual((len(padded_l), len(padded_r)), (150, 150))
        self.assertEqual(list(padded_l[100:]), [0.0] * 50)
        trimmed_l, _ = ssc.fit_to_playback(left, right, 60 / SAMPLE_RATE)
        self.assertEqual(len(trimmed_l), 60)
        self.assertEqual(len(ssc.fit_to_playback(left, right, None)[0]), 100)

    def test_notch_at_given_time_fails_on_dip(self):
        out = io.StringIO()
        with redirect_stdout(out):
            results, failed = ssc.check(self.notch, [1.0])
        self.assertTrue(failed)
        self.assertEqual(len(results), 2)
        wrap_row, seam_row = results
        self.assertFalse(wrap_row['failed'])
        self.assertTrue(seam_row['dip_failed'])
        self.assertFalse(seam_row['spike_failed'])
        self.assertLessEqual(seam_row['dip_db'], -18.0)

        code, cli_out, _ = run_cli(self.notch, '--at', '1.000')
        self.assertEqual(code, 1)
        self.assertIn('FAIL', cli_out)
        self.assertIn('dip <= -12 dB', cli_out)

    def test_single_sample_step_at_given_time_fails_on_spike(self):
        out = io.StringIO()
        with redirect_stdout(out):
            results, failed = ssc.check(self.spike, [1.0])
        self.assertTrue(failed)
        self.assertEqual(len(results), 2)
        wrap_row, seam_row = results
        self.assertFalse(wrap_row['failed'])
        self.assertTrue(seam_row['spike_failed'])
        self.assertFalse(seam_row['dip_failed'])
        self.assertGreaterEqual(seam_row['spike'], 5.0)

        code, cli_out, _ = run_cli(self.spike, '--at', '1.000')
        self.assertEqual(code, 1)
        self.assertIn('FAIL', cli_out)
        self.assertIn('spike >= 1.5x', cli_out)

    def test_wrap_dip_fails_without_at(self):
        out = io.StringIO()
        with redirect_stdout(out):
            results, failed = ssc.check(self.wrap_dip)
        self.assertTrue(failed)
        self.assertEqual(len(results), 1)
        self.assertTrue(results[0]['is_wrap'])
        self.assertTrue(results[0]['dip_failed'])
        self.assertFalse(results[0]['spike_failed'])
        self.assertLessEqual(results[0]['dip_db'], -18.0)

        code, cli_out, _ = run_cli(self.wrap_dip)
        self.assertEqual(code, 1)
        self.assertIn('0.000 s (wrap)', cli_out)
        self.assertIn('dip <= -12 dB', cli_out)

    def test_wrap_spike_fails_without_at(self):
        out = io.StringIO()
        with redirect_stdout(out):
            results, failed = ssc.check(self.wrap_spike)
        self.assertTrue(failed)
        self.assertEqual(len(results), 1)
        self.assertTrue(results[0]['is_wrap'])
        self.assertTrue(results[0]['spike_failed'])
        self.assertFalse(results[0]['dip_failed'])
        self.assertGreaterEqual(results[0]['spike'], 5.0)

        code, cli_out, _ = run_cli(self.wrap_spike)
        self.assertEqual(code, 1)
        self.assertIn('0.000 s (wrap)', cli_out)
        self.assertIn('spike >= 1.5x', cli_out)

    def test_cli_validation_and_missing_audio(self):
        code, _, err = run_cli(FOLDER / 'missing.mp4')
        self.assertEqual(code, 2)
        self.assertIn('file not found', err)

        code, _, err = run_cli(self.steady, '--at', '-0.5')
        self.assertEqual(code, 2)
        self.assertIn('--at', err)

        code, _, err = run_cli(self.steady, '--at', '9.0')
        self.assertEqual(code, 2)
        self.assertIn('outside clip duration', err)

        code, _, err = run_cli(self.no_audio)
        self.assertEqual(code, 1)
        self.assertIn('ffmpeg failed', err)

    def test_module_cli_invocation_prints_one_line_per_time(self):
        repo_root = Path(__file__).resolve().parents[2]
        done = subprocess.run(
            [
                sys.executable, '-m', 'tools.publishing.seam_sound_check',
                str(self.steady), '--at', '0.500', '--at', '1.000',
            ],
            cwd=repo_root,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(done.returncode, 0, done.stderr)
        lines = done.stdout.strip().splitlines()
        self.assertEqual(len(lines), 3)
        for line in lines:
            self.assertIn('spike', line)
            self.assertIn('dip', line)


if __name__ == '__main__':
    unittest.main()
