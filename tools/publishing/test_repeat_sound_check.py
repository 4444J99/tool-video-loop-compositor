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
# A swell that returns every 4/3 s, six times across an 8 s clip.
PERIOD_SECONDS = 4.0 / 3.0
PERIOD_FRAMES = round(SAMPLE_RATE * PERIOD_SECONDS)
SWELL_FRAMES = round(PERIOD_FRAMES / 3)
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

    def test_low_band_peak_db_flags_a_recurring_low_swell(self):
        # A loud sub-500 Hz swell standing out over quiet reads well above
        # the limit on the undifferenced low band.
        tone = array('f', (0.4 * math.sin(2.0 * math.pi * 150.0 * i / SAMPLE_RATE)
                           for i in range(SAMPLE_RATE)))
        hush = array('f', (0.002 * v for v in noise(SAMPLE_RATE, 5)))
        self.assertGreaterEqual(
            rsc.low_band_peak_db(hush + tone + hush), rsc.PEAK_LIMIT_DB)

    def test_low_band_peak_db_passes_steady_noise(self):
        # Steady noise is flat in the low band: no swell, no conviction.
        self.assertLess(
            rsc.low_band_peak_db(noise(SAMPLE_RATE * 4, 6)), rsc.PEAK_LIMIT_DB)

    def test_analyze_convicts_on_low_band_accent_alone(self):
        # A low 60 Hz swell returns every 2 s: differencing suppresses the
        # slow swell so the differenced accent reads below the limit, while
        # the undifferenced low band stands out, so only the low-band measure
        # convicts at the 2 s lag.
        ramp = 2400
        swell = 40800
        quiet_end = BLOCK_FRAMES - 48000 - ramp - swell - ramp
        tone = array('f', (math.sin(2.0 * math.pi * 60.0 * i / SAMPLE_RATE)
                           for i in range(BLOCK_FRAMES)))
        noise_signal = noise(BLOCK_FRAMES, 31)
        block = array('f', (0.05 * noise_signal[i] for i in range(48000)))
        for i in range(ramp):
            t = (i + 0.5) / ramp
            g = (1.0 - math.cos(math.pi * t)) / 2.0
            block.append((0.0005 + (0.5 - 0.0005) * g) * tone[48000 + i])
        block.extend(array('f', (0.5 * tone[50400 + i] for i in range(swell))))
        for i in range(ramp - 1, -1, -1):
            t = (i + 0.5) / ramp
            g = (1.0 - math.cos(math.pi * t)) / 2.0
            block.append((0.5 * g + 0.0005 * (1.0 - g)) * tone[91200 + i])
        block.extend(array('f', (0.05 * noise_signal[91200 + i] for i in range(quiet_end))))
        self.assertEqual(len(block), BLOCK_FRAMES)
        clip = make_clip([block] * 4)
        low_peak = rsc.low_band_peak_db(clip)
        results = rsc.analyze(rsc.first_difference(clip), low_peak_db=low_peak,
                              low=rsc.lowpass(clip))
        diff_only = {r['lag']: r for r in rsc.analyze(rsc.first_difference(clip))}
        by_lag = {r['lag']: r for r in results}
        # The differenced measure alone misses the slow swell: no failure at 2 s.
        self.assertFalse(diff_only[2.0]['failed'])
        self.assertGreaterEqual(by_lag[2.0]['low_peak_db'], rsc.PEAK_LIMIT_DB)
        self.assertTrue(by_lag[2.0]['failed'])
        self.assertFalse(by_lag[1.0]['failed'])
        self.assertFalse(by_lag[4.0 / 3.0]['failed'])

    def test_single_low_swell_over_looped_noise_does_not_convict(self):
        # Looped noise correlates strongly in the differenced signal, and one
        # nonrepeating 60 Hz swell gives a large low-band accent. The low band
        # itself does not repeat at the lag, so the clip must pass.
        block = noise(BLOCK_FRAMES, 77)
        clip = make_clip([block] * 4)
        start = SAMPLE_RATE * 3
        for i in range(SAMPLE_RATE // 2):
            envelope = math.sin(math.pi * i / (SAMPLE_RATE // 2))
            clip[start + i] += 0.5 * envelope * math.sin(2.0 * math.pi * 60.0 * i / SAMPLE_RATE)
        low = rsc.lowpass(clip)
        results = rsc.analyze(rsc.first_difference(clip), low_peak_db=rsc.accent_peak_db(low),
                              low=low)
        by_lag = {r['lag']: r for r in results}
        self.assertGreaterEqual(by_lag[2.0]['low_peak_db'], rsc.PEAK_LIMIT_DB)
        self.assertGreaterEqual(by_lag[2.0]['correlation'], rsc.CORRELATION_LIMIT)
        self.assertFalse(by_lag[2.0]['failed'])


    def test_repeating_low_swell_over_fresh_noise_convicts(self):
        # Independent noise defeats the differenced correlation, but the same
        # 60 Hz swell returns every 2 s, so the low branch convicts on its own
        # low-band correlation.
        clip = array('f', (0.01 * v for v in noise(SAMPLE_RATE * 8, 91)))
        for start in range(0, SAMPLE_RATE * 8, SAMPLE_RATE * 2):
            for i in range(SAMPLE_RATE // 2):
                envelope = math.sin(math.pi * i / (SAMPLE_RATE // 2))
                clip[start + i] += 0.5 * envelope * math.sin(
                    2.0 * math.pi * 60.0 * i / SAMPLE_RATE)
        low = rsc.lowpass(clip)
        # Pair the low band with an unrelated differenced signal so the
        # differenced correlation is low, as with a quiet nonrepeating bed.
        diff = rsc.first_difference(noise(SAMPLE_RATE * 8, 92))
        results = rsc.analyze(diff, low_peak_db=rsc.accent_peak_db(low), low=low)
        by_lag = {r['lag']: r for r in results}
        self.assertLess(by_lag[2.0]['correlation'], rsc.CORRELATION_LIMIT)
        self.assertGreaterEqual(by_lag[2.0]['low_count'], rsc.MIN_ACCENTS)
        self.assertTrue(by_lag[2.0]['failed'])

    def test_low_swell_landing_fewer_than_four_times_does_not_convict(self):
        # A 60 Hz swell inside two looped blocks lands only twice at the 4 s
        # lag, below MIN_ACCENTS, so the low band must not convict on its own.
        block = array('f', [0.0]) * BLOCK_FRAMES
        for i in range(SAMPLE_RATE // 2):
            envelope = math.sin(math.pi * i / (SAMPLE_RATE // 2))
            block[SAMPLE_RATE + i] = 0.5 * envelope * math.sin(
                2.0 * math.pi * 60.0 * i / SAMPLE_RATE)
        clip = make_clip([block] * 2)
        low = rsc.lowpass(clip)
        results = rsc.analyze(rsc.first_difference(clip), low_peak_db=rsc.accent_peak_db(low),
                              low=low)
        for result in results:
            if result['low_count']:
                self.assertLess(result['low_count'], rsc.MIN_ACCENTS)
            self.assertFalse(result['failed'])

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

    def test_low_band_landing_on_the_last_sample_of_each_block_counts(self):
        # ``low`` is one sample longer than ``diff``. A swell peaking on the last
        # sample of each 2 s block lands four times, the last on the clip's edge.
        low = array('f', [0.0]) * FRAMES
        for end in range(BLOCK_FRAMES, FRAMES + 1, BLOCK_FRAMES):
            low[end - 1] = 0.8
        diff = array('f', [0.0]) * (FRAMES - 1)
        results = rsc.analyze(diff, peak_db=0.0,
                              low_peak_db=rsc.PEAK_LIMIT_DB, low=low)
        by_lag = {r['lag']: r for r in results}
        self.assertEqual(by_lag[2.0]['low_count'], 4)
        self.assertTrue(by_lag[2.0]['failed'])

    def test_one_click_over_a_looped_bed_is_one_landing(self):
        clip = make_clip([make_block(11)] * 4)
        rng = random.Random(1)
        for i in range(SAMPLE_RATE // 50):
            clip[SAMPLE_RATE * 3 + i] += rng.uniform(-0.12, 0.12)
        results = rsc.analyze(rsc.first_difference(clip))
        by_lag = {r['lag']: r for r in results}
        self.assertGreaterEqual(by_lag[2.0]['correlation'], rsc.CORRELATION_LIMIT)
        self.assertGreaterEqual(by_lag[2.0]['peak_db'], rsc.PEAK_LIMIT_DB)
        self.assertEqual(by_lag[2.0]['count'], 1)
        self.assertFalse(any(r['failed'] for r in results))

    def test_a_louder_one_off_does_not_hide_the_beat(self):
        diff = array('f', [0.001, -0.001]) * (4 * SAMPLE_RATE)
        for second in (0, 2, 4, 6):
            diff[second * SAMPLE_RATE + 1000] = 0.5
        diff[3 * SAMPLE_RATE] = 0.8
        by_lag = {r['lag']: r for r in rsc.analyze(diff)}
        self.assertEqual(by_lag[2.0]['count'], 4)

    def test_a_spread_out_accent_counts_its_own_window(self):
        # Energy at both ends of one window, with the tallest sample near its start.
        block = array('f', [0.001, -0.001]) * (BLOCK_FRAMES // 2)
        for offset in [*range(0, 60), *range(900, 960)]:
            block[9600 + offset] = 0.0088 if offset % 2 == 0 else -0.0088
        block[9600 + 240], block[9600 + 241] = 0.01, -0.01
        by_lag = {r['lag']: r for r in rsc.analyze(make_clip([block] * 4))}
        self.assertGreaterEqual(by_lag[2.0]['peak_db'], rsc.PEAK_LIMIT_DB)
        self.assertEqual(by_lag[2.0]['count'], 4)
        self.assertTrue(by_lag[2.0]['failed'])

    def test_an_accent_cut_by_the_clip_start_counts(self):
        # Each accent starts 480 samples before a 2 s boundary and ends 240 after
        # it, so only its tail opens the clip: above the repeat floor, below the
        # accent limit, and at no anchor's phase.
        diff = array('f', [0.001, -0.001]) * (3 * SAMPLE_RATE + 2400)
        for boundary in (BLOCK_FRAMES, 2 * BLOCK_FRAMES, 3 * BLOCK_FRAMES):
            for i in range(boundary - 480, boundary):
                diff[i] = 0.006 if i % 2 == 0 else -0.006
        for boundary in (0, BLOCK_FRAMES, 2 * BLOCK_FRAMES, 3 * BLOCK_FRAMES):
            for i in range(boundary, boundary + 240):
                diff[i] = 0.00481 if i % 2 == 0 else -0.00481
        # 100 ms of bed follows the last accent, so the opening tail is its own landing.
        self.assertEqual(len(diff), 3 * BLOCK_FRAMES + 4800)
        by_lag = {r['lag']: r for r in rsc.analyze(diff)}
        self.assertEqual(by_lag[2.0]['count'], 4)
        self.assertTrue(by_lag[2.0]['failed'])
        # Ending 240 samples after the last boundary, the last accent runs straight
        # into the opening tail when the clip loops: one sound, three landings.
        by_lag = {r['lag']: r for r in rsc.analyze(diff[:3 * BLOCK_FRAMES + 240])}
        self.assertEqual(by_lag[2.0]['count'], 3)
        self.assertFalse(by_lag[2.0]['failed'])
        # Three lags long, the start and end are two halves of one loop-seam accent.
        by_lag = {r['lag']: r for r in rsc.analyze(diff[:3 * BLOCK_FRAMES])}
        self.assertEqual(by_lag[2.0]['count'], 3)
        self.assertFalse(by_lag[2.0]['failed'])
        # Without the tail at the start there are three landings, not four.
        diff[:240] = array('f', [0.001, -0.001]) * 120
        by_lag = {r['lag']: r for r in rsc.analyze(diff)}
        self.assertEqual(by_lag[2.0]['count'], 3)
        self.assertFalse(by_lag[2.0]['failed'])

    def test_a_loop_seam_accent_is_one_landing_however_the_clip_ends(self):
        # Three accents in a loop, one of them across the seam. A clip a little
        # longer than three lags must not count the seam accent at both ends.
        for extra, expected in ((0, 3), (1, 3), (240, 3), (4800, 4)):
            with self.subTest(extra=extra):
                length = 3 * BLOCK_FRAMES + extra
                diff = array('f', ((0.01 if min(i % BLOCK_FRAMES, BLOCK_FRAMES - i % BLOCK_FRAMES) < 240
                                    else 0.0001) * (-1) ** i for i in range(length)))
                by_lag = {r['lag']: r for r in rsc.analyze(diff)}
                self.assertEqual(by_lag[2.0]['count'], expected)
                self.assertEqual(by_lag[2.0]['failed'], expected >= 4)

    def test_a_slow_swell_crossing_zero_at_the_seam_is_one_landing(self):
        # A 40 Hz swell is centred on every 2 s boundary and passes through zero
        # there, over a steady bed. One millisecond each side of the seam reads
        # below the repeat floor, yet it is one swell heard at both ends.
        for extra in (0, 1, 48, 240):
            with self.subTest(extra=extra):
                length = 3 * BLOCK_FRAMES + extra
                low = array('f', [0.001, -0.001]) * (length // 2) + array('f', [0.001] * (length % 2))
                for boundary in range(0, length + 1, BLOCK_FRAMES):
                    for i in range(max(boundary - 600, 0), min(boundary + 600, length)):
                        low[i] += 0.008 * math.sin(2 * math.pi * 40 * (i - boundary) / SAMPLE_RATE)
                diff = array('f', [0.0]) * (length - 1)
                results = rsc.analyze(diff, peak_db=0.0,
                                      low_peak_db=rsc.PEAK_LIMIT_DB, low=low)
                by_lag = {r['lag']: r for r in results}
                self.assertEqual(by_lag[2.0]['low_count'], 3)
                self.assertFalse(by_lag[2.0]['failed'])

    def test_separate_low_accents_with_a_quiet_seam_count_both(self):
        # Four 5 ms low-band pulses on a quiet bed: when the signal returns to
        # the bed for 5 ms across the loop seam (at the end, at the start, or
        # split across both ends), the first and fourth pulses are separate
        # landings and must count 4 and fail. Ending right on the fourth pulse
        # leaves no bed between them, so it stays 3.
        cases = (
            ('trailing-5ms-bed', 480, 0, 4, True),
            ('trailing-10ms-bed', 720, 0, 4, True),
            ('leading-5ms-bed', 480, 240, 4, True),
            ('split-5ms-bed', 480, 120, 4, True),
            ('touching-at-seam', 240, 0, 3, False),
        )
        for label, extra, shift, expected, should_fail in cases:
            with self.subTest(case=label):
                low = array('f', [0.001]) * (3 * BLOCK_FRAMES + extra)
                for boundary in (0, BLOCK_FRAMES, 2 * BLOCK_FRAMES, 3 * BLOCK_FRAMES):
                    for i in range(240):
                        low[boundary + shift + i] += 0.04 * math.sin(math.pi * i / 240) ** 2
                diff = array('f', [0.0]) * (len(low) - 1)
                low_peak = rsc.accent_peak_db(low, rsc.window_levels(low))
                results = rsc.analyze(diff, low_peak_db=low_peak, low=low)
                by_lag = {r['lag']: r for r in results}
                self.assertEqual(by_lag[2.0]['low_count'], expected)
                self.assertEqual(by_lag[2.0]['failed'], should_fail)

    def test_flat_low_pulses_with_asymmetric_quiet_splits_count_four(self):
        # Four flat 5 ms pulses with a 5 ms quiet bed split asymmetrically across
        # the loop seam (including fewer than 0.5 ms on one end next to a sharp
        # onset) must stay shift-invariant: 4 landings and failed=True for every
        # split. A shorter gap (under 5 ms) still merges across the seam.
        gap = rsc.LOW_SEAM_QUIET
        base = array('f', [0.001]) * (3 * BLOCK_FRAMES + 240 + gap)
        for i in range(4):
            base[i * BLOCK_FRAMES:i * BLOCK_FRAMES + 240] = array('f', [0.041]) * 240
        for shift in (0, 1, 12, 120, 228, 239, 240):
            with self.subTest(gap=gap, shift=shift):
                low = base[-shift:] + base[:-shift] if shift else array('f', base)
                diff = array('f', [0.0]) * (len(low) - 1)
                low_peak = rsc.accent_peak_db(low, rsc.window_levels(low))
                by_lag = {r['lag']: r for r in rsc.analyze(diff, low_peak_db=low_peak, low=low)}
                self.assertEqual(by_lag[2.0]['low_count'], 4)
                self.assertTrue(by_lag[2.0]['failed'])

        short_gap = gap - 1
        short_base = array('f', [0.001]) * (3 * BLOCK_FRAMES + 240 + short_gap)
        for i in range(4):
            short_base[i * BLOCK_FRAMES:i * BLOCK_FRAMES + 240] = array('f', [0.041]) * 240
        for shift in (0, 12, 120, short_gap - 12, short_gap):
            with self.subTest(gap=short_gap, shift=shift):
                low = short_base[-shift:] + short_base[:-shift] if shift else array('f', short_base)
                diff = array('f', [0.0]) * (len(low) - 1)
                low_peak = rsc.accent_peak_db(low, rsc.window_levels(low))
                by_lag = {r['lag']: r for r in rsc.analyze(diff, low_peak_db=low_peak, low=low)}
                self.assertEqual(by_lag[2.0]['low_count'], 3)
                self.assertFalse(by_lag[2.0]['failed'])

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

    def test_low_swell_every_four_thirds_seconds_fails(self):
        # A low-frequency swell (below 500 Hz) returning every 4/3 s across
        # 8 s: the old differenced-accent measure misses the slow swell, but
        # the undifferenced low band stands out, so the clip fails at the
        # 4/3 s lag and is clean at the 1 s and 2 s lags.
        rng = random.Random(77)
        swell = rsc.lowpass(
            array('f', (rng.uniform(-1.0, 1.0) for _ in range(SWELL_FRAMES))),
            rsc.LOW_BAND_HZ,
        )
        scale = 0.5 / max((abs(v) for v in swell), default=1.0)
        swell = array('f', (v * scale for v in swell))
        quiet = array('f', (0.003 * v for v in noise(PERIOD_FRAMES - SWELL_FRAMES, 78)))
        period = swell + quiet
        clip = make_clip([period] * 6)
        target = encode_mp4('low-swell-every-four-thirds.mp4', clip)
        code, out, err = run_cli(target)
        self.assertEqual(code, 1, out + err)
        lines = out.strip().splitlines()
        self.assertEqual(len(lines), len(rsc.LAGS_SECONDS))
        self.assertIn('lag 1.333 s', lines[1])
        self.assertIn('FAIL', lines[1])
        self.assertIn('OK', lines[0])
        self.assertIn('OK', lines[2])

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
