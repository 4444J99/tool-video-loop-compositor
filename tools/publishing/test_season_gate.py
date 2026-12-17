"""The season gate: one passing folder, and one failing post for each measure.

Clips are generated here with FFmpeg (no network, no real media). Requires FFmpeg and numpy; a missing tool
fails, nothing skips.
"""
from __future__ import annotations

import contextlib
import io
import json
import math
import shutil
import unittest
from array import array
from unittest import mock

import numpy as np

import tools.paths  # noqa: F401 - puts src/ on sys.path for a checkout without an install
from simvltanea import subprocess_retry as retry
from tools.paths import WORK_DIR
from tools.publishing import season_gate

ROOT = WORK_DIR / 'season-gate-test'
SIZE = 64
FRAMES = 48
FPS = 24
RATE = 48000
SECONDS = FRAMES // FPS


def breathing(n, amount=20.0, count=FRAMES):
    """A gradient whose brightness rises and falls once per loop: smooth, and joined at the wrap."""
    return np.tile(np.linspace(60, 120, SIZE), (SIZE, 1)) + amount * math.sin(2 * math.pi * n / count)


def panning(n, total=SIZE):
    """A noise texture panning ``total`` pixels over the loop (a whole width is a perfect join)."""
    texture = np.random.default_rng(7).integers(30, 220, (SIZE, SIZE)).astype(np.float64)
    return np.roll(texture, round(n * total / FRAMES), axis=1)


# Irregular handheld kicks (not a repeating period) so they stay in the ordinary baseline.
# A 3 px pan with four 7 px kicks keeps p95 just over twice the median; the 12 px wrap
# then clears 1.5 x p95 while staying inside the older 4 x median limit.
_SHAKE_LARGE = {2, 7, 16, 33}
_SHAKE_WAVE = np.tile(128 + 120 * np.sin(np.linspace(0, 2 * np.pi, SIZE, endpoint=False)), (SIZE, 1))


def _shake_positions():
    positions = [0]
    for index in range(FRAMES - 2):
        positions.append(positions[-1] + (7 if index in _SHAKE_LARGE else 3))
    positions.append(12)
    return positions


def shaky_pan_wrap_snap(n):
    """Handheld pan, with a snap at the loop restart that the median limit alone would allow."""
    return np.roll(_SHAKE_WAVE, _shake_positions()[n] % SIZE, axis=1)


def shaky_pan_clean_wrap(n):
    """The same uneven pan, closing on an ordinary step: nothing to fail, only something to mention."""
    return np.roll(_SHAKE_WAVE, (_shake_positions()[:-1] + [-3])[n] % SIZE, axis=1)


def tone(hz=400.0, amplitude=0.5, silence=None, also=None, seconds=SECONDS):
    values = amplitude * np.sin(2 * math.pi * hz * np.arange(round(RATE * seconds)) / RATE)
    if silence:
        values[round(silence[0] * RATE):round(silence[1] * RATE)] = 0.0
    if also:
        values[round(also[0] * RATE):round(also[1] * RATE)] = 0.0
    return array('f', values.astype(np.float32).tolist())


def make(name, frames, hz=400.0, silence=None, amplitude=0.5, fps=FPS, also=None, seconds=SECONDS):
    left = tone(hz, amplitude, silence, also, seconds)
    pcm = np.repeat(np.frombuffer(left, dtype=np.float32), 2).tobytes()
    raw = ROOT / (name + '.f32')
    raw.write_bytes(pcm)
    target = ROOT / 'build' / name
    target.parent.mkdir(parents=True, exist_ok=True)
    video = b''.join(np.clip(f, 0, 255).astype(np.uint8).tobytes() for f in frames)
    retry.run(['ffmpeg', '-v', 'error', '-y', '-f', 'rawvideo', '-pix_fmt', 'gray', '-s', f'{SIZE}x{SIZE}',
               '-r', str(fps), '-i', '-', '-f', 'f32le', '-ar', str(RATE), '-ac', '2', '-i', str(raw),
               '-c:v', 'libx264', '-preset', 'veryfast', '-crf', '8', '-pix_fmt', 'yuv420p', '-c:a', 'alac',
               '-shortest', str(target)], check=True, capture_output=True, input=video)
    return target


def run(folder, *args):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = season_gate.main([str(folder), *args])
    return code, out.getvalue(), err.getvalue()


class SeasonGateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        shutil.rmtree(ROOT, ignore_errors=True)
        cls.addClassCleanup(shutil.rmtree, ROOT, True)
        ROOT.mkdir(parents=True)
        cls.good = [make('good-breathing.mp4', [breathing(n) for n in range(FRAMES)]),
                    make('good-panning.mp4', [panning(n) for n in range(FRAMES)])]
        cls.bad = {
            'wrap': make('bad-wrap.mp4', [breathing(n) * 0 + 90 + n for n in range(FRAMES)]),
            'step': make('bad-step.mp4', [breathing(n) + (40 if n == 24 else 0) for n in range(FRAMES)]),
            'restart': make('bad-restart.mp4', [panning(n, total=SIZE // 2 - 8) for n in range(FRAMES)]),
            'jump': make('bad-jump.mp4', [breathing(n) for n in range(FRAMES)], hz=400.125),
            'dropout': make('bad-dropout.mp4', [breathing(n) for n in range(FRAMES)], silence=(0.8, 1.4)),
            'late': make('bad-late.mp4', [breathing(n, count=30) + (40 if n == 15 else 0) for n in range(30)], fps=15),
            'offbeat': make('bad-offbeat.mp4', [breathing(n) for n in range(FRAMES)], silence=(0.85, 1.16)),
            'straddle': make('bad-straddle.mp4', [breathing(n) for n in range(FRAMES)], silence=(0, 0.2), also=(1.8, 2.0)),
            'pause': make('bad-pause.mp4', [breathing(n) for n in range(FRAMES)], silence=(0.8, 1.08)),
            'quiet': make('bad-quiet.mp4', [breathing(n) for n in range(FRAMES)], amplitude=0.02),
            'panel': make('bad-panel.mp4', [np.concatenate(
                [breathing(n)[:, :SIZE // 2] * 0 + 90 + n, breathing(n)[:, SIZE // 2:]], axis=1) for n in range(FRAMES)]),
            'static-halves': make('quiet-static-halves.mp4', [np.full((SIZE, SIZE), 90.0 if n < FRAMES // 2 else 91.0)
                                                              for n in range(FRAMES)]),
            'static-flicker': make('quiet-static-flicker.mp4', [np.full((SIZE, SIZE), 90.0 + (n // 6) % 2)
                                                                for n in range(FRAMES)]),
            'shaky-clean': make('uneven-clean-wrap.mp4', [shaky_pan_clean_wrap(n) for n in range(FRAMES)]),
            'shaky-wrap': make('bad-shaky-wrap.mp4', [shaky_pan_wrap_snap(n) for n in range(FRAMES)]),
        }

    def folder(self, name, *posts):
        target = ROOT / name
        shutil.rmtree(target, ignore_errors=True)
        target.mkdir(parents=True)
        for post in posts:
            shutil.copy(post, target / post.name)
        return target

    def failing(self, key, *args):
        folder = self.folder(f'fail-{key}', *self.good, self.bad[key])
        code, out, err = run(folder, *args)
        lines = [line for line in out.splitlines() if line.startswith('FAIL')]
        self.assertEqual(code, 1, out + err)
        self.assertTrue(lines, out)
        for line in lines:  # only the bad post is blamed, never a good one
            self.assertIn(self.bad[key].name, line + ' folder:')
            self.assertNotIn('good-', line.replace('lowest good-', '').replace('highest good-', ''))
        return lines

    def test_a_clean_folder_passes(self):
        code, out, err = run(self.folder('clean', *self.good))
        self.assertEqual((code, err), (0, ''), out)
        self.assertIn('All clear: 2 post(s)', out)

    def test_picture_wrap_names_file(self):
        lines = self.failing('wrap')
        self.assertTrue(any('picture wrap' in line for line in lines), lines)

    def test_shaky_pan_with_wrap_snap_fails_and_names_shake(self):
        measured = season_gate.picture_wrap(self.bad['shaky-wrap'])
        self.assertEqual(len(measured), 1)
        panel = measured[0]
        self.assertGreater(panel['wrap'], season_gate.WRAP_P95_FACTOR * panel['p95'], panel)
        self.assertLessEqual(panel['wrap'], panel['limit'], panel)
        self.assertTrue(panel['lurch'], panel)
        lines = self.failing('shaky-wrap')
        self.assertTrue(any('handheld shake' in line for line in lines), lines)
        self.assertTrue(any('picture wrap' in line for line in lines), lines)
        # Only the p95 rule fails here, so the printed limit must be that one, not the looser median limit.
        self.assertLess(panel['p95_limit'], panel['limit'], panel)
        self.assertTrue(any(f"(limit {panel['p95_limit']:.2f}, the lower of" in line for line in lines), lines)

    def test_uneven_movement_alone_is_a_note_and_never_fails_a_post(self):
        panel = season_gate.picture_wrap(self.bad['shaky-clean'])[0]
        self.assertTrue(panel['lurch'], panel)
        self.assertFalse(panel['over'], panel)
        path = self.bad['shaky-clean']
        findings = season_gate.check_post(path)
        failing, notes = season_gate.split_notes(findings)
        self.assertEqual([entry['check'] for entry in notes], ['picture_framing_lurch'], findings)
        self.assertNotIn('picture_framing_lurch', [entry['check'] for entry in failing])
        report = season_gate.gate_report(1, notes)
        self.assertEqual((report['pass'], report['finding_count'], report['findings']), (True, 0, []))
        self.assertEqual(report['notes'], notes)
        with mock.patch.object(season_gate, 'check_folder', return_value=notes):
            for args in ((), ('--json',)):
                code, out, err = run(self.folder('note-only', path), *args)
                self.assertEqual((code, err), (0, ''), out)
                self.assertIn('picture framing lurches', out)
                self.assertNotIn('FAIL', out)

    def test_one_gray_level_of_drift_is_under_the_noise_floor(self):
        for key in ('static-halves', 'static-flicker'):
            panel = season_gate.picture_wrap(self.bad[key])[0]
            self.assertFalse(panel['lurch'], (key, panel))
            self.assertFalse(panel['over'], (key, panel))

    def test_steady_pan_with_matching_wrap_still_passes(self):
        code, out, err = run(self.folder('steady-pan', self.good[1]))
        self.assertEqual((code, err), (0, ''), out)
        self.assertNotIn('shake', out)

    def test_interior_step_names_file_and_time(self):
        lines = self.failing('step')
        self.assertTrue(any('picture jumps at frame 25' in line and '1.04 s' in line for line in lines), lines)

    def test_picture_findings_are_timed_by_the_clips_own_frame_rate(self):
        lines = self.failing('late')
        self.assertTrue(any('picture jumps at frame 16' in line and '(~1.07 s)' in line for line in lines), lines)

    def test_a_dropout_between_window_edges_is_still_found(self):
        lines = self.failing('offbeat')
        self.assertTrue(any('sound drops out at 0.85 s for 0.31 s' in line for line in lines), lines)

    def test_a_dropout_across_the_loop_boundary_is_one_stretch(self):
        lines = self.failing('straddle')
        self.assertTrue(any('sound drops out at 1.80 s for 0.40 s' in line for line in lines), lines)

    def test_a_pause_shorter_than_the_limit_is_fine(self):
        code, out, err = run(self.folder('pause', *self.good, self.bad['pause']))
        self.assertEqual((code, err), (0, ''), out)

    def test_a_wrapping_dropout_is_found_when_the_length_is_not_a_whole_number_of_windows(self):
        left = tone(seconds=2.018, silence=(0, 0.153), also=(1.861, 2.018))
        runs, _ = season_gate.dropouts(left, left)
        self.assertEqual(len(runs), 1)
        self.assertAlmostEqual(runs[0][0], 1.861, delta=0.003)
        self.assertAlmostEqual(runs[0][1], 0.310, delta=0.004)
        # the same two ends with a gap of a few milliseconds' loss still count as one stretch only when joined
        shorter = tone(seconds=2.018, silence=(0, 0.1), also=(1.9, 2.018))
        self.assertEqual(season_gate.dropouts(shorter, shorter)[0], [])

    def test_restart_snap(self):
        lines = self.failing('restart')
        self.assertTrue(any('snaps' in line and 'at the restart' in line for line in lines), lines)

    def test_sample_jump_at_the_wrap(self):
        lines = self.failing('jump')
        self.assertTrue(any('sound at the wrap (0.000 s)' in line for line in lines), lines)

    def test_sound_dropout_anywhere(self):
        lines = self.failing('dropout')
        self.assertTrue(any('sound drops out at 0.80 s for 0.60 s' in line for line in lines), lines)

    def test_loudness_spread_is_a_folder_finding(self):
        folder = self.folder('spread', *self.good, self.bad['quiet'])
        code, out, _ = run(folder)
        self.assertEqual(code, 1, out)
        self.assertIn('FAIL folder: loudness spread', out)

    def test_panel_wrap_is_checked_per_panel(self):
        folder = self.folder('panels', *self.good, self.bad['panel'])
        code, out, _ = run(folder, '--panels', '2x1')
        self.assertEqual(code, 1, out)
        self.assertIn('bad-panel.mp4: picture wrap panel 1', out)
        self.assertNotIn('panel 2', out)

    def test_an_empty_or_missing_folder_is_an_error_not_a_pass(self):
        self.assertEqual(run(ROOT / 'nowhere')[0], 2)
        empty = ROOT / 'empty'
        empty.mkdir()
        self.assertEqual(run(empty)[0], 2)
        self.assertEqual(run(self.folder('badpanels', *self.good), '--panels', '0x1')[0], 2)

    def test_json_mode_on_a_clean_folder(self):
        folder = self.folder('json-clean', *self.good)
        text_code, text_out, text_err = run(folder)
        json_code, json_out, json_err = run(folder, '--json')
        self.assertEqual((text_code, json_code), (0, 0))
        self.assertEqual(json_err, '')
        self.assertNotIn('All clear', json_out)
        self.assertNotIn('FAIL', json_out)
        report = json.loads(json_out)
        self.assertEqual(report['schema'], season_gate.SCHEMA)
        self.assertEqual(report['checked_files'], 2)
        self.assertEqual(report['finding_count'], 0)
        self.assertTrue(report['pass'])
        self.assertEqual(report['findings'], [])

    def test_json_mode_on_a_failing_folder_matches_text_exit_code(self):
        folder = self.folder('json-fail-wrap', *self.good, self.bad['wrap'])
        text_code, text_out, text_err = run(folder)
        json_code, json_out, json_err = run(folder, '--json')
        self.assertEqual(text_code, json_code)
        self.assertEqual(text_code, 1)
        self.assertEqual(json_err, '')
        self.assertNotIn('FAIL ', json_out)
        report = json.loads(json_out)
        self.assertFalse(report['pass'])
        self.assertGreater(report['finding_count'], 0)
        text_lines = [line.removeprefix('FAIL ') for line in text_out.splitlines() if line.startswith('FAIL ')]
        json_lines = [season_gate.finding_text_line(entry) for entry in report['findings']]
        self.assertEqual(json_lines, text_lines)

    def test_json_error_exit_matches_text_mode(self):
        for target in (ROOT / 'json-nowhere',):
            self.assertEqual(run(target)[0], 2)
            self.assertEqual(run(target, '--json')[0], 2)
        empty = ROOT / 'json-empty'
        empty.mkdir(exist_ok=True)
        self.assertEqual(run(empty)[0], 2)
        self.assertEqual(run(empty, '--json')[0], 2)


if __name__ == '__main__':
    unittest.main()
