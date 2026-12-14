"""Tests for the steady-tone check on generated audio/video clips.

Requires FFmpeg and numpy; a missing tool fails, nothing skips. Clips are
encoded with lossless ALAC in MP4 inside a temporary directory so sample
content is preserved accurately.
"""
from __future__ import annotations

from contextlib import redirect_stderr, redirect_stdout
import io
import math
from pathlib import Path
import re
import shutil
import sys
import tempfile
import unittest

import numpy as np

import tools.paths  # noqa: F401 - puts src/ on sys.path for a checkout without an install
from simvltanea import subprocess_retry as retry
from tools.publishing import steady_tone_check as stc

SAMPLE_RATE = stc.SAMPLE_RATE
CLIP_SECONDS = 4
FRAMES = SAMPLE_RATE * CLIP_SECONDS
NOISE_LEVEL = 0.08
TONE_LEVEL = 0.015
LINE_PATTERN = re.compile(r'^(\d+(?:\.\d+)?)\s+Hz:\s+\+\d+(?:\.\d+)\s+dB\s+over\s+neighbours\s+(FAIL|OK)$')


def make_noise(frames: int = FRAMES, seed: int = 17, level: float = NOISE_LEVEL) -> np.ndarray:
    """Deterministic uniform broadband noise."""
    rng = np.random.default_rng(seed)
    return rng.uniform(-level, level, frames).astype(np.float32)


def add_sine(samples: np.ndarray, freq_hz: float, amplitude: float = TONE_LEVEL) -> np.ndarray:
    """Return a copy of ``samples`` with a continuous sine wave added."""
    t = np.arange(samples.size, dtype=np.float64) / SAMPLE_RATE
    out = samples.astype(np.float64, copy=True)
    out += amplitude * np.sin(2.0 * math.pi * freq_hz * t)
    return out.astype(np.float32)


def encode_mp4(folder: Path, name: str, samples: np.ndarray) -> Path:
    """Mux mono float32 samples into an MP4 with lossless ALAC audio and minimal video."""
    target = folder / name
    duration = samples.size / SAMPLE_RATE
    retry.run(
        [
            'ffmpeg', '-v', 'error', '-y', '-threads', '2',
            '-f', 'lavfi', '-t', f'{duration:.6f}', '-i', 'color=c=gray:s=64x64:r=10',
            '-f', 'f32le', '-ar', str(SAMPLE_RATE), '-ac', '1', '-i', 'pipe:0',
            '-map', '0:v:0', '-map', '1:a:0',
            '-c:v', 'libx264', '-pix_fmt', 'yuv420p',
            '-c:a', 'alac',
            '-shortest',
            str(target.resolve()),
        ],
        input=np.asarray(samples, dtype='<f4').tobytes(),
        check=True,
        capture_output=True,
    )
    return target


def run_cli(*args: object) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = stc.main([str(a) for a in args])
    return code, out.getvalue(), err.getvalue()


def parse_reported_tones(stdout: str) -> list[tuple[float, str]]:
    parsed = []
    for line in stdout.strip().splitlines():
        match = LINE_PATTERN.match(line.strip())
        if match:
            parsed.append((float(match.group(1)), match.group(2)))
    return parsed


class UnitTests(unittest.TestCase):
    def test_white_noise_passes(self):
        result = stc.analyze(make_noise())
        self.assertFalse(result['failed'])
        self.assertFalse(result['silent'])
        self.assertEqual(result['tones'], [])

    def test_sloped_and_filtered_noise_pass(self):
        rng = np.random.default_rng(29)
        brown = np.cumsum(rng.normal(0.0, 1.0, FRAMES))
        brown = (brown / np.max(np.abs(brown)) * 0.2).astype(np.float32)
        self.assertFalse(stc.analyze(brown)['failed'])

        white = make_noise(seed=31)
        spectrum = np.fft.rfft(white)
        freqs = np.fft.rfftfreq(white.size, 1.0 / SAMPLE_RATE)
        spectrum[freqs < 120.0] *= 0.01
        high_passed = np.fft.irfft(spectrum).astype(np.float32)
        self.assertFalse(stc.analyze(high_passed)['failed'])

    def test_silent_clip_passes(self):
        result = stc.analyze(np.zeros(FRAMES, dtype=np.float32))
        self.assertTrue(result['silent'])
        self.assertFalse(result['failed'])
        self.assertEqual(result['tones'], [])

    def test_noise_plus_steady_tone_fails_and_names_frequency(self):
        base = make_noise(seed=41)
        for target_hz in (211.0, 4900.0):
            with self.subTest(target_hz=target_hz):
                result = stc.analyze(add_sine(base, target_hz))
                self.assertTrue(result['failed'])
                self.assertGreaterEqual(len(result['tones']), 1)
                top = result['tones'][0]
                self.assertTrue(top['failed'])
                self.assertGreaterEqual(top['prominence_db'], stc.LIMIT_DB)
                self.assertAlmostEqual(top['frequency_hz'], target_hz, delta=2.0)

    def test_multiple_steady_tones_all_reported(self):
        clip = add_sine(add_sine(make_noise(seed=53), 211.0), 4900.0)
        result = stc.analyze(clip)
        self.assertTrue(result['failed'])
        failed_freqs = [tone['frequency_hz'] for tone in result['tones'] if tone['failed']]
        self.assertTrue(any(abs(freq - 211.0) <= 2.0 for freq in failed_freqs), failed_freqs)
        self.assertTrue(any(abs(freq - 4900.0) <= 2.5 for freq in failed_freqs), failed_freqs)

    def test_pure_sine_wave_fails_and_names_frequency(self):
        t = np.arange(FRAMES, dtype=np.float64) / SAMPLE_RATE
        sine = (0.1 * np.sin(2.0 * math.pi * 440.0 * t)).astype(np.float32)
        result = stc.analyze(sine)
        self.assertTrue(result['failed'])
        self.assertAlmostEqual(result['tones'][0]['frequency_hz'], 440.0, delta=2.0)

    def test_brief_tone_burst_passes(self):
        samples = make_noise(seed=67)
        burst_len = SAMPLE_RATE // 5
        t_burst = np.arange(burst_len, dtype=np.float64) / SAMPLE_RATE
        start = SAMPLE_RATE
        samples[start:start + burst_len] += (0.2 * np.sin(2.0 * math.pi * 1000.0 * t_burst)).astype(np.float32)
        result = stc.analyze(samples)
        self.assertFalse(result['failed'])
        self.assertEqual(result['tones'], [])

    def test_report_threshold_above_limit_cannot_pass_a_failing_tone(self):
        samples = add_sine(make_noise(), 1000.0)
        plain = stc.analyze(samples)
        prominence = plain['strongest']['prominence_db']
        self.assertGreater(prominence, stc.LIMIT_DB)
        raised = stc.analyze(samples, report_db=prominence + 10.0)
        self.assertTrue(raised['failed'])
        self.assertTrue(any(tone['failed'] for tone in raised['tones']))

    def test_validation_errors(self):
        with self.assertRaises(ValueError):
            stc.analyze(np.zeros(stc.MIN_SAMPLES - 1, dtype=np.float32))
        bad = make_noise()
        bad[100] = np.nan
        with self.assertRaises(ValueError):
            stc.analyze(bad)
        for bad_limit in (0.0, -3.0, math.nan, math.inf):
            with self.assertRaises(ValueError):
                stc.analyze(make_noise(), limit_db=bad_limit)


class SteadyToneClipTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.folder = Path(tempfile.mkdtemp(prefix='steady-tone-check-'))
        cls.addClassCleanup(shutil.rmtree, cls.folder, ignore_errors=True)

        noise = make_noise(seed=71)
        cls.noise_clip = encode_mp4(cls.folder, 'noise.mp4', noise)
        cls.dash_noise_clip = encode_mp4(cls.folder, '-noise.mp4', noise)
        cls.tone_440_clip = encode_mp4(cls.folder, 'noise-440.mp4', add_sine(noise, 440.0))
        cls.two_tones_clip = encode_mp4(
            cls.folder,
            'noise-211-4900.mp4',
            add_sine(add_sine(noise, 211.0), 4900.0),
        )

    def test_noise_clip_passes(self):
        code, out, err = run_cli(self.noise_clip)
        self.assertEqual(code, 0, out + err)
        self.assertIn('All clear', out)
        self.assertNotIn('FAIL', out)

    def test_noise_plus_steady_tone_clip_fails_and_names_frequency(self):
        code, out, err = run_cli(self.tone_440_clip)
        self.assertEqual(code, 1, out + err)
        self.assertIn('dB over neighbours', out)
        self.assertIn('FAIL', out)
        parsed = parse_reported_tones(out)
        self.assertTrue(
            any(status == 'FAIL' and abs(freq - 440.0) <= 2.0 for freq, status in parsed),
            out,
        )

    def test_two_steady_tones_clip_fails_and_names_both(self):
        code, out, err = run_cli(self.two_tones_clip)
        self.assertEqual(code, 1, out + err)
        parsed = parse_reported_tones(out)
        failed_freqs = [freq for freq, status in parsed if status == 'FAIL']
        self.assertTrue(any(abs(freq - 211.0) <= 2.0 for freq in failed_freqs), out)
        self.assertTrue(any(abs(freq - 4900.0) <= 2.5 for freq in failed_freqs), out)

    def test_dash_prefixed_filename_decodes(self):
        code, out, err = run_cli(self.dash_noise_clip)
        self.assertEqual(code, 0, out + err)
        self.assertIn('All clear', out)

    def test_cli_missing_file_and_invalid_limit(self):
        code, _, err = run_cli(self.folder / 'missing.mp4')
        self.assertEqual(code, 2)
        self.assertIn('file not found', err)

        for flag_val in ('0', 'nan'):
            code, _, err = run_cli(self.noise_clip, '--limit', flag_val)
            self.assertEqual(code, 2)
            self.assertIn('--limit', err)

    def test_module_cli_invocation(self):
        repo_root = Path(__file__).resolve().parents[2]
        done = retry.run(
            [sys.executable, '-m', 'tools.publishing.steady_tone_check', str(self.noise_clip)],
            cwd=repo_root,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn('All clear', done.stdout)


if __name__ == '__main__':
    unittest.main()
