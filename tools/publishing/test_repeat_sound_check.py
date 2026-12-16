"""Tests for the repeated sound accent check on generated audio/video clips.

Requires FFmpeg; a missing tool fails, nothing skips. Clips are generated in a
temporary directory with lossless ALAC in MP4 so sample boundaries stay exact.
"""
from __future__ import annotations

from array import array
import io
import json
import math
from pathlib import Path
import random
import shutil
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout

import tools.paths  # noqa: F401 - puts src/ on sys.path for a checkout without an install
from simvltanea import subprocess_retry as retry
from tools.publishing import repeat_sound_check as rsc

SAMPLE_RATE = rsc.SAMPLE_RATE
BLOCK_SECONDS = 2
CLIP_SECONDS = 8
FRAMES = SAMPLE_RATE * CLIP_SECONDS
BLOCK_FRAMES = SAMPLE_RATE * BLOCK_SECONDS
NOISE_LEVEL = 0.03
CLICK_LEVEL = 0.8
CLICK_FRAMES = SAMPLE_RATE // 250  # 4 ms
FOLDER = Path(tempfile.gettempdir())


def noise(frames: int, seed: int) -> array:
    """Deterministic uniform noise in ``[-NOISE_LEVEL, NOISE_LEVEL]``."""
    rng = random.Random(seed)
    return array('f', (rng.uniform(-NOISE_LEVEL, NOISE_LEVEL) for _ in range(frames)))


def add_click(samples: array, at: int) -> None:
    """Add one short loud noise burst (a click) starting at sample ``at``."""
    rng = random.Random(at)
    for i in range(CLICK_FRAMES):
        if at + i < len(samples):
            samples[at + i] += rng.uniform(-CLICK_LEVEL, CLICK_LEVEL)


def make_block(seed: int, clicks: tuple[int, ...] = ()) -> array:
    """One ``BLOCK_SECONDS`` block of noise with clicks at the given offsets."""
    block = noise(BLOCK_FRAMES, seed)
    for offset in clicks:
        add_click(block, offset)
    return block


def make_clip(blocks: list[array]) -> array:
    """Concatenate per-block sample arrays into one clip."""
    out = array('f')
    for block in blocks:
        out.extend(block)
    return out


def encode_mp4(name: str, samples: array) -> Path:
    """Mux mono float32 samples into an MP4 with lossless ALAC audio and minimal video."""
    target = FOLDER / name
    duration = len(samples) / SAMPLE_RATE
    retry.run(
        [
            'ffmpeg', '-v', 'error', '-y', '-threads', '2',
            '-f', 'lavfi', '-t', f'{duration:.6f}', '-i', 'color=c=gray:s=64x64:r=10',
            '-f', 'f32le', '-ar', str(SAMPLE_RATE), '-ac', '1', '-i', 'pipe:0',
            '-map', '0:v:0', '-map', '1:a:0',
            '-c:v', 'libx264', '-pix_fmt', 'yuv420p',
            '-c:a', 'alac',
            '-shortest',
            str(target),
        ],
        input=samples.tobytes(),
        check=True,
        capture_output=True,
    )
    return target


def run_cli(*args: object) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = rsc.main([str(a) for a in args])
    return code, out.getvalue(), err.getvalue()


class UnitTests(unittest.TestCase):
    def test_first_difference(self):
        samples = array('f', [0.0, 1.0, 1.0, 3.0])
        self.assertEqual(list(rsc.first_difference(samples)), [1.0, 0.0, 2.0])

    def test_pearson_overlap_perfect_and_uncorrelated(self):
        seg = noise(50000, 5)
        self.assertAlmostEqual(rsc.pearson_overlap(array('f', seg + seg), 50000), 1.0, places=6)
        other = noise(50000, 6)
        corr = rsc.pearson_overlap(array('f', seg + other), 50000)
        self.assertIsNotNone(corr)
        self.assertLess(abs(corr), 0.1)

    def test_pearson_overlap_rejects_short_overlap_and_flat_signal(self):
        diff = noise(1000, 1)
        self.assertIsNone(rsc.pearson_overlap(diff, rsc.SAMPLE_RATE))
        flat = array('f', [0.5] * 100000)
        self.assertIsNone(rsc.pearson_overlap(flat, 48000))
        silent = array('f', [0.0] * 100000)
        self.assertIsNone(rsc.pearson_overlap(silent, 48000))

    def test_accent_peak_db_flags_a_click_and_not_noise(self):
        plain = rsc.first_difference(noise(192000, 3))
        peak_plain = rsc.accent_peak_db(plain)
        self.assertLess(peak_plain, rsc.PEAK_LIMIT_DB)
        clicked = array('f', plain)
        add_click(clicked, 96000)
        self.assertGreaterEqual(rsc.accent_peak_db(clicked), rsc.PEAK_LIMIT_DB)

    def test_analyze_convicts_only_when_both_hold(self):
        # Repeating block: high lag-2 s correlation but no accent -> no failure.
        block = make_block(11)
        clip = make_clip([block] * 4)
        results = rsc.analyze(rsc.first_difference(clip))
        by_lag = {r['lag']: r for r in results}
        self.assertGreaterEqual(by_lag[2.0]['correlation'], rsc.CORRELATION_LIMIT)
        self.assertFalse(any(r['failed'] for r in results))
        # Same block with a click inside -> accent plus correlation -> failure at 2 s.
        clicked_block = make_block(11, clicks=(BLOCK_FRAMES // 3,))
        clip = make_clip([clicked_block] * 4)
        results = rsc.analyze(rsc.first_difference(clip))
        by_lag = {r['lag']: r for r in results}
        self.assertTrue(by_lag[2.0]['failed'])
        self.assertFalse(by_lag[1.0]['failed'])
        self.assertFalse(by_lag[4.0 / 3.0]['failed'])


    def test_clicks_in_digital_silence_fail(self):
        block = array('f', [0.0]) * BLOCK_FRAMES
        add_click(block, SAMPLE_RATE // 2)
        samples = make_clip([block] * 4)
        results = rsc.analyze(rsc.first_difference(samples))
        self.assertTrue({r['lag']: r for r in results}[2.0]['failed'])

    def test_silent_clip_passes(self):
        results = rsc.analyze(rsc.first_difference(array('f', [0.0]) * FRAMES))
        self.assertEqual(results[0]['peak_db'], 0.0)
        self.assertFalse(any(r['failed'] for r in results))

    def test_fourth_accent_at_the_clip_edge_counts(self):
        diff = array('f', [0.0]) * (6 * SAMPLE_RATE + SAMPLE_RATE // 200)
        for second in (0, 2, 4, 6):
            diff[second * SAMPLE_RATE + SAMPLE_RATE // 1000] = 0.8
        by_lag = {r['lag']: r for r in rsc.analyze(diff)}
        self.assertEqual(by_lag[2.0]['count'], 4)
        self.assertTrue(by_lag[2.0]['failed'])

    def test_fewer_than_four_accents_pass(self):
        block = make_block(11, clicks=(BLOCK_FRAMES // 3,))
        results = rsc.analyze(rsc.first_difference(make_clip([block] * 2)))
        by_lag = {r['lag']: r for r in results}
        self.assertGreaterEqual(by_lag[2.0]['correlation'], rsc.CORRELATION_LIMIT)
        self.assertEqual(by_lag[2.0]['count'], 2)
        self.assertFalse(any(r['failed'] for r in results))


class RepeatSoundClipTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        global FOLDER
        FOLDER = Path(tempfile.mkdtemp(prefix='repeat-sound-check-'))
        cls.addClassCleanup(shutil.rmtree, FOLDER, ignore_errors=True)

        # 1. The same 2 s noise block with one click, repeated four times (8 s).
        block = make_block(21, clicks=(BLOCK_FRAMES // 3,))
        cls.repeated_click = encode_mp4('repeated-click.mp4', make_clip([block] * 4))

        # 2. The same block without the click.
        plain_block = make_block(21)
        cls.repeated_plain = encode_mp4('repeated-plain.mp4', make_clip([plain_block] * 4))

        # 3. 8 s of unrepeated noise with clicks at uneven intervals.
        rng = random.Random(31)
        free = array('f', (rng.uniform(-NOISE_LEVEL, NOISE_LEVEL) for _ in range(FRAMES)))
        for at in (SAMPLE_RATE * 5 // 4, SAMPLE_RATE * 37 // 10, SAMPLE_RATE * 51 // 10,
                   SAMPLE_RATE * 79 // 10):
            add_click(free, at)
        cls.free_clicks = encode_mp4('free-clicks.mp4', free)

    def test_repeated_click_fails_at_two_seconds(self):
        code, out, err = run_cli(self.repeated_click)
        self.assertEqual(code, 1, out + err)
        lines = out.strip().splitlines()
        self.assertEqual(len(lines), len(rsc.LAGS_SECONDS))
        self.assertIn('lag 2.000 s', lines[2])
        self.assertIn('FAIL', lines[2])
        self.assertIn('OK', lines[0])
        self.assertIn('OK', lines[1])

    def test_repeated_plain_noise_passes(self):
        code, out, err = run_cli(self.repeated_plain)
        self.assertEqual(code, 0, out + err)
        self.assertIn('correlation', out)
        self.assertIn('OK', out)
        self.assertNotIn('FAIL', out)

    def test_unrepeated_noise_with_clicks_passes(self):
        code, out, err = run_cli(self.free_clicks)
        self.assertEqual(code, 0, out + err)
        self.assertNotIn('FAIL', out)

    def test_cli_validation_and_missing_file(self):
        code, _, err = run_cli(FOLDER / 'missing.mp4')
        self.assertEqual(code, 2)
        self.assertIn('file not found', err)

    def test_module_cli_invocation(self):
        repo_root = Path(__file__).resolve().parents[2]
        done = retry.run(
            [sys.executable, '-m', 'tools.publishing.repeat_sound_check', str(self.repeated_plain)],
            cwd=repo_root,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn('lag', done.stdout)

    def test_json_mode_on_a_clean_clip(self):
        text_code, text_out, text_err = run_cli(self.repeated_plain)
        json_code, json_out, json_err = run_cli('--json', self.repeated_plain)
        self.assertEqual((text_code, json_code), (0, 0))
        self.assertEqual(json_err, '')
        self.assertNotIn('lag ', json_out)
        self.assertNotIn('FAIL', json_out)
        report = json.loads(json_out)
        self.assertEqual(report['schema'], rsc.SCHEMA)
        self.assertEqual(report['checked_files'], 1)
        self.assertTrue(report['pass'])
        self.assertEqual(len(report['files']), 1)
        entry = report['files'][0]
        self.assertEqual(entry['file'], self.repeated_plain.name)
        self.assertTrue(entry['pass'])
        self.assertEqual(entry['findings'], [])
        self.assertEqual(len(entry['lags']), len(rsc.LAGS_SECONDS))

    def test_json_mode_on_a_failing_clip_matches_text_exit_code(self):
        text_code, text_out, text_err = run_cli(self.repeated_click)
        json_code, json_out, json_err = run_cli('--json', self.repeated_click)
        self.assertEqual(text_code, json_code)
        self.assertEqual(text_code, 1)
        self.assertEqual(json_err, '')
        self.assertNotIn('lag ', json_out)
        report = json.loads(json_out)
        self.assertFalse(report['pass'])
        entry = report['files'][0]
        self.assertFalse(entry['pass'])
        self.assertGreater(len(entry['findings']), 0)
        failed_lags = {lag['lag_seconds'] for lag in entry['lags'] if lag['failed']}
        self.assertIn(2.0, failed_lags)
        results, _ = rsc.inspect(self.repeated_click)
        text_lines = text_out.strip().splitlines()
        self.assertEqual([rsc.format_line(result) for result in results], text_lines)

    def test_json_missing_file_exit_matches_text_mode(self):
        missing = FOLDER / 'json-missing.mp4'
        self.assertEqual(run_cli(missing)[0], 2)
        self.assertEqual(run_cli('--json', missing)[0], 2)


if __name__ == '__main__':
    unittest.main()
