"""The eight loop-layout clips: one command makes them and each one moves.

``LayoutClipRenderTests`` renders all eight layouts once, then checks each file is an 8 s H.264 yuv420p
1080x1350 MP4 and that its decoded frames are not all the same picture. Requires FFmpeg and ffprobe; missing
tools fail, nothing skips.
"""
from __future__ import annotations

import hashlib
import json
import shutil
from fractions import Fraction
from simvltanea import subprocess_retry as retry
import unittest
from unittest import mock

from tools.paths import WORK_DIR
from tools.publishing import clip_sound
from tools.publishing import layout_clips as lc
from tools.publishing.launch_captures import make_library

OUTPUT = WORK_DIR / 'layout-clips-test'
SAMPLES = 8


def probe(path):
    done = retry.run(['ffprobe', '-v', 'error', '-select_streams', 'v:0', '-show_entries',
                           'stream=codec_name,pix_fmt,width,height:format=duration',
                           '-of', 'json', str(path)], check=True, capture_output=True, text=True)
    data = json.loads(done.stdout)
    return data['streams'][0], float(data['format']['duration'])


def frame_digests(path):
    """Digests of ``SAMPLES`` frames spread across the clip, decoded to raw RGB."""
    step = lc.FPS * lc.SECONDS // SAMPLES
    done = retry.run(['ffmpeg', '-v', 'error', '-i', str(path), '-vf',
                           f'select=not(mod(n\\,{step})),scale=108:135',
                           '-fps_mode', 'passthrough', '-f', 'rawvideo', '-pix_fmt', 'rgb24', '-'],
                          check=True, capture_output=True)
    size = 108 * 135 * 3
    frames = [done.stdout[i:i + size] for i in range(0, len(done.stdout), size)]
    return [hashlib.sha256(frame).hexdigest() for frame in frames]


class LayoutClipDefinitionTests(unittest.TestCase):
    def test_eight_layouts_named_by_count_and_orientation(self):
        names = lc.all_names()
        self.assertEqual(len(names), 8)
        self.assertEqual(len(set(names)), 8)
        self.assertEqual(set(lc.COUNTS), {3, 4, 5, 6})
        self.assertIn('layout-3-portrait.mp4', names)
        self.assertIn('layout-6-landscape.mp4', names)

    def test_every_loop_has_its_own_generator(self):
        self.assertGreaterEqual(len(set(lc.GENERATORS)), max(lc.COUNTS))

    def test_default_output_is_the_ignored_work_directory(self):
        self.assertEqual(lc.OUTPUT_DIR, WORK_DIR / 'layout-clips')


class LayoutClipRenderTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        shutil.rmtree(OUTPUT, ignore_errors=True)
        cls.addClassCleanup(shutil.rmtree, OUTPUT, True)
        cls.written = lc.make_clips(OUTPUT)

    def test_one_command_produces_the_eight_files(self):
        self.assertEqual(sorted(path.name for path in OUTPUT.iterdir()), sorted(lc.all_names()))
        self.assertEqual([path.name for path in self.written], list(lc.all_names()))

    def test_each_file_is_8s_h264_yuv420p_1080x1350(self):
        for path in self.written:
            with self.subTest(path.name):
                stream, duration = probe(path)
                self.assertEqual((stream['codec_name'], stream['pix_fmt']), ('h264', 'yuv420p'))
                self.assertEqual((stream['width'], stream['height']), (1080, 1350))
                self.assertAlmostEqual(duration, 8.0, delta=0.1)

    def test_each_file_has_more_than_one_distinct_decoded_frame(self):
        for path in self.written:
            with self.subTest(path.name):
                digests = frame_digests(path)
                self.assertEqual(len(digests), SAMPLES)
                self.assertGreater(len(set(digests)), 1)


def audio_info(path):
    done = retry.run(['ffprobe', '-v', 'error', '-select_streams', 'a', '-show_entries',
                      'stream=codec_name,sample_rate:format=duration', '-of', 'json', str(path)],
                     check=True, capture_output=True, text=True)
    data = json.loads(done.stdout)
    return data['streams'], float(data['format']['duration'])


def mean_volume(path):
    import re
    done = retry.run(['ffmpeg', '-hide_banner', '-i', str(path), '-vn', '-af', 'volumedetect', '-f', 'null', '-'],
                     check=True, capture_output=True, text=True)
    return float(re.search(r'mean_volume: (-?[\d.]+) dB', done.stderr).group(1))


class LayoutClipLibraryTests(unittest.TestCase):
    """``--library``: the loops are the library's clips and each layout carries the sound of the loops on screen."""

    @classmethod
    def setUpClass(cls):
        cls.root = WORK_DIR / 'layout-clips-library-test'
        shutil.rmtree(cls.root, ignore_errors=True)
        cls.addClassCleanup(shutil.rmtree, cls.root, True)
        make_library(cls.root / 'stand-in')  # generated stand-in: no personal media
        cls.library = cls.root / 'stand-in' / 'library'
        cls.mixed = []
        real = lc.add_sound

        cls.clocks = {}

        def spy(silent, loops, target, clocks=None, periods=None):
            cls.mixed.append((target.name, [path.name for path in loops]))
            cls.clocks[target.name] = clocks
            cls.periods = periods
            return real(silent, loops, target, clocks, periods)

        with mock.patch.object(lc, 'add_sound', spy):
            cls.written = lc.make_clips(cls.root / 'out', library=cls.library)

    def test_every_layout_has_one_aac_track_of_8s(self):
        for path in self.written:
            with self.subTest(path.name):
                streams, duration = audio_info(path)
                self.assertEqual([s['codec_name'] for s in streams], ['aac'])
                self.assertAlmostEqual(duration, 8.0, delta=0.2)
                self.assertGreater(mean_volume(path), -60.0)

    def test_picture_is_still_1080x1350_and_moves(self):
        for path in self.written:
            with self.subTest(path.name):
                stream, _ = probe(path)
                self.assertEqual((stream['width'], stream['height']), (1080, 1350))
                self.assertGreater(len(set(frame_digests(path))), 1)

    def test_each_layout_mixes_exactly_the_loops_on_screen(self):
        self.assertEqual(len(self.mixed), 8)
        for name, loops in self.mixed:
            count = int(name.split('-')[1])
            with self.subTest(name):
                self.assertEqual(loops, [f'loop-{n}.mp4' for n in range(1, count + 1)])

    def test_sound_is_fitted_to_each_source_period(self):
        self.assertTrue(all(period > 0 for period in self.periods))

    def test_sound_follows_each_loops_own_clock(self):
        clocks = self.clocks['layout-3-portrait.mp4']
        self.assertEqual([round(rate, 2) for _, rate in clocks], [1.0, 1.07, 1.14])
        self.assertEqual([round(start, 2) for start, _ in clocks], [0.0, 0.31, 0.62])

    def test_mix_filter_fits_each_track_to_its_picture_period(self):
        text = clip_sound.mix_filter(1, 2, 8, None, [3.0, 2.5])
        self.assertIn('apad=whole_dur=3.000000,atrim=0:3.000000', text)
        self.assertIn('apad=whole_dur=2.500000,atrim=0:2.500000', text)
        self.assertLess(text.index('apad=whole_dur=3.0'), text.index('aloop'))

    def test_a_short_audio_stream_is_padded_to_the_picture_period(self):
        video, tone = self.root / 'v3.mp4', self.root / 'tone.mp4'
        retry.run(['ffmpeg', '-v', 'error', '-y', '-f', 'lavfi', '-i', 'color=c=gray:s=64x64:d=3:r=24', '-f', 'lavfi',
                   '-i', 'sine=frequency=440:sample_rate=48000:duration=1', '-c:v', 'libx264', '-c:a', 'aac',
                   '-pix_fmt', 'yuv420p', str(tone)], check=True, capture_output=True)
        retry.run(['ffmpeg', '-v', 'error', '-y', '-f', 'lavfi', '-i', 'color=c=gray:s=64x64:d=8:r=24', '-an',
                   '-pix_fmt', 'yuv420p', str(video)], check=True, capture_output=True)
        target = self.root / 'padded.mp4'
        lc.add_sound(video, [tone], target, None, [3.0])
        streams, duration = audio_info(target)
        self.assertEqual([s['codec_name'] for s in streams], ['aac'])
        self.assertAlmostEqual(duration, 8.0, delta=0.3)

    def test_source_period_is_the_video_streams_not_the_longer_audio(self):
        long_audio = self.root / 'long-audio.mp4'
        retry.run(['ffmpeg', '-v', 'error', '-y', '-f', 'lavfi', '-i', 'color=c=gray:s=64x64:d=2:r=24', '-f', 'lavfi',
                   '-i', 'sine=frequency=440:sample_rate=48000:duration=4', '-c:v', 'libx264', '-c:a', 'aac',
                   '-pix_fmt', 'yuv420p', str(long_audio)], check=True, capture_output=True)
        self.assertAlmostEqual(clip_sound.picture_period(long_audio), 2.0, delta=0.1)

    def test_mix_filter_chains_tempo_below_the_atempo_minimum(self):
        text = clip_sound.mix_filter(1, 1, 8, [(0.0, 23 / 96)])
        self.assertIn('atempo=0.500000,atempo=0.500000,atempo=0.958333', text)
        self.assertNotIn('atempo=0.239583', text)
        self.assertEqual(clip_sound.tempo_chain(1.07), 'atempo=1.070000')

    def test_mix_filter_applies_start_and_rate(self):
        text = clip_sound.mix_filter(1, 2, 8, [(0.0, 1.0), (0.31, 1.07)])
        self.assertIn('atrim=start=0.310000', text)
        self.assertIn('atempo=1.070000', text)

    def test_default_behaviour_is_unchanged_and_silent(self):
        silent = lc.make_clips(self.root / 'default')
        for path in silent:
            with self.subTest(path.name):
                self.assertEqual(audio_info(path)[0], [])

    def test_library_with_too_few_clips_is_refused(self):
        small = self.root / 'small'
        shutil.copytree(self.library, small)
        document = json.loads((small / 'manifest.json').read_text())
        for clip in document['clips'][3:]:
            (small / clip['file']).unlink()
        document['clips'] = document['clips'][:3]
        (small / 'manifest.json').write_text(json.dumps(document))
        with self.assertRaises(lc.LayoutClipError):
            lc.make_clips(self.root / 'small-out', library=small)

    def test_a_folder_that_is_not_a_library_is_refused_by_the_command(self):
        (self.root / 'empty').mkdir(exist_ok=True)
        self.assertEqual(lc.main(['--output', str(self.root / 'x'), '--library', str(self.root / 'empty')]), 1)

    def test_loops_without_sound_give_no_track(self):
        loops = [self.root / 'quiet-source.mp4']
        retry.run(['ffmpeg', '-v', 'error', '-y', '-f', 'lavfi', '-i', 'color=c=gray:s=64x64:d=1:r=24', '-an',
                   '-pix_fmt', 'yuv420p', str(loops[0])], check=True, capture_output=True)
        target = self.root / 'silent-copy.mp4'
        lc.add_sound(loops[0], loops, target)
        self.assertEqual(audio_info(target)[0], [])
        self.assertEqual(clip_sound.with_audio(loops), [])


PANELS = 3
BAND = lc.HEIGHT // PANELS
TOLERANCE = 1.1  # codec noise: the closing step is an ordinary step, so it may exceed the largest by a hair


def panel_steps(path, count=PANELS):
    """Per panel, the mean absolute change from each frame to the next, and from the last frame to the first.

    The central part of each portrait strip is cropped, so rounded corners and seams do not count."""
    steps = []
    for band in range(count):
        top = band * (lc.HEIGHT // count) + lc.HEIGHT // count // 4
        done = retry.run(['ffmpeg', '-v', 'error', '-i', str(path), '-vf',
                          f'crop=540:{lc.HEIGHT // count // 2}:270:{top},scale=54:24', '-fps_mode', 'passthrough',
                          '-f', 'rawvideo', '-pix_fmt', 'gray', '-'], check=True, capture_output=True)
        size = 54 * 24
        frames = [done.stdout[i:i + size] for i in range(0, len(done.stdout), size)]
        self_steps = [sum(abs(a - b) for a, b in zip(frames[n], frames[(n + 1) % len(frames)])) / size
                      for n in range(len(frames))]
        steps.append(self_steps)  # the last entry is the step from the last frame to frame 0
    return steps


def restart_frames(state, index):
    """The frames at which loop ``index`` restarts its source, from its offset, rate and period."""
    loop = state['loops'][index]
    offset, rate, period = (Fraction(loop[key]) for key in ('offset', 'rate', 'period'))
    position = [offset + rate * Fraction(n, lc.FPS) for n in range(lc.FPS * lc.SECONDS)]
    return [n for n in range(1, len(position)) if position[n] // period > position[n - 1] // period]


class SeamlessLayoutTests(unittest.TestCase):
    """``--seamless``: loops close on themselves and turn whole times, so nothing jumps inside or across repeats."""

    @classmethod
    def setUpClass(cls):
        cls.root = WORK_DIR / 'layout-clips-seamless-test'
        shutil.rmtree(cls.root, ignore_errors=True)
        cls.addClassCleanup(shutil.rmtree, cls.root, True)
        cls.root.mkdir(parents=True)
        cls.results = {}
        for name in ('plain', 'seamless'):
            folder = cls.root / name
            sources = lc.make_sources(folder)
            if name == 'seamless':
                sources = lc.close_sources(sources, folder)
            target = folder / 'layout.mp4'
            lc.render_layout(sources, folder, PANELS, 'portrait', target, seamless=name == 'seamless')
            cls.results[name] = (target, json.loads((folder / f'state-{PANELS}.json').read_text()))

    def test_state_turns_each_loop_a_whole_number_of_times_with_the_slice_off(self):
        state = self.results['seamless'][1]
        self.assertEqual(state['slice'], {'enabled': False})
        for loop in state['loops']:
            with self.subTest(loop['id']):
                turns = Fraction(loop['rate']) * lc.SECONDS / Fraction(loop['period'])
                self.assertEqual(turns.denominator, 1)
                self.assertGreaterEqual(turns, 1)

    def test_default_state_is_unchanged(self):
        state = self.results['plain'][1]
        self.assertTrue(state['slice']['enabled'])
        self.assertEqual([loop['rate'] for loop in state['loops']], ['1', '107/100', '57/50'])

    def test_no_panel_jumps_at_a_restart_or_from_the_last_frame_to_the_first(self):
        path, state = self.results['seamless']
        for panel, steps in enumerate(panel_steps(path)):
            with self.subTest(panel=panel):
                restarts = restart_frames(state, panel)
                special = {len(steps) - 1, *(n - 1 for n in restarts)}
                largest = max(step for n, step in enumerate(steps) if n not in special)
                self.assertGreater(largest, 0)
                self.assertLessEqual(steps[-1], largest * TOLERANCE)
                for n in restarts:
                    self.assertLessEqual(steps[n - 1], largest * TOLERANCE, f'restart at frame {n}')

    def test_without_seamless_the_same_check_sees_a_jump(self):
        path, state = self.results['plain']
        found = False
        for panel, steps in enumerate(panel_steps(path)):
            special = {len(steps) - 1, *(n - 1 for n in restart_frames(state, panel))}
            largest = max(step for n, step in enumerate(steps) if n not in special)
            found = found or steps[-1] > largest * TOLERANCE
        self.assertTrue(found)

    def test_a_long_source_gets_fewer_turns_to_stay_within_the_rate_limit(self):
        state = lc.build_strips(3, 'strips', sources=[dict(id=f'loop-source-{n}', path=f'media/{n}.mp4', sha256=str(n) * 64,
                                                           kind='video', duration=str(Fraction(2 * 12 * lc.FPS - 2, lc.FPS)))
                                                      for n in range(1, 4)], frames=lc.FPS * lc.SECONDS, fps=lc.FPS)
        rates = [Fraction(loop['rate']) for loop in lc.seamless_state(state)['loops']]
        self.assertEqual([round(float(rate), 3) for rate in rates], [2.99, 5.979, 5.979])
        self.assertTrue(all(0 < rate <= lc.MAX_RATE for rate in rates))

    def test_a_source_too_long_to_turn_once_is_refused(self):
        state = lc.build_strips(3, 'strips', sources=[dict(id=f'loop-source-{n}', path=f'media/{n}.mp4', sha256=str(n) * 64,
                                                           kind='video', duration='70') for n in range(1, 4)],
                                frames=lc.FPS * lc.SECONDS, fps=lc.FPS)
        with self.assertRaises(lc.LayoutClipError):
            lc.seamless_state(state)

    def test_closed_sound_turns_with_the_picture_even_when_audio_is_shorter(self):
        source = self.root / 'short-audio.mp4'
        retry.run(['ffmpeg', '-v', 'error', '-y', '-f', 'lavfi', '-i', 'testsrc=size=64x64:duration=3:rate=24', '-f', 'lavfi',
                   '-i', 'sine=frequency=440:sample_rate=48000:duration=1', '-c:v', 'libx264', '-c:a', 'aac',
                   '-pix_fmt', 'yuv420p', str(source)], check=True, capture_output=True)
        period = lc.close_on_itself(source)
        self.assertEqual(period, Fraction(2 * 72 - 2, lc.FPS))
        streams, duration = audio_info(source)
        self.assertEqual([s['codec_name'] for s in streams], ['aac'])
        self.assertAlmostEqual(duration, float(period), delta=0.15)

    def test_closed_sound_of_a_30_fps_source_turns_with_the_24_fps_picture(self):
        source = self.root / 'thirty.mp4'
        retry.run(['ffmpeg', '-v', 'error', '-y', '-f', 'lavfi', '-i', 'testsrc=size=64x64:duration=3:rate=30', '-f', 'lavfi',
                   '-i', 'sine=frequency=440:sample_rate=48000:duration=3', '-c:v', 'libx264', '-c:a', 'aac',
                   '-pix_fmt', 'yuv420p', str(source)], check=True, capture_output=True)
        period = lc.close_on_itself(source)
        self.assertEqual(period, Fraction(2 * 72 - 2, lc.FPS))
        self.assertAlmostEqual(audio_info(source)[1], float(period), delta=0.15)

    def test_a_short_library_clip_with_sound_renders_seamless(self):
        short = self.root / 'short-clip.mp4'
        retry.run(['ffmpeg', '-v', 'error', '-y', '-f', 'lavfi', '-i', 'testsrc=size=64x64:duration=1:rate=24', '-f', 'lavfi',
                   '-i', 'sine=frequency=440:sample_rate=48000:duration=1', '-c:v', 'libx264', '-c:a', 'aac',
                   '-pix_fmt', 'yuv420p', str(short)], check=True, capture_output=True)
        folder = self.root / 'short-work'
        folder.mkdir()
        sources = lc.make_sources(folder)
        shutil.copyfile(short, folder / sources[0]['path'])
        sources = lc.close_sources(sources, folder)
        target = folder / 'out.mp4'
        lc.render_layout(sources, folder, PANELS, 'portrait', target,
                         [folder / item['path'] for item in sources[:PANELS]], seamless=True)
        self.assertEqual([s['codec_name'] for s in audio_info(target)[0]], ['aac'])

    def test_option_is_off_by_default(self):
        with mock.patch.object(lc, 'make_clips') as make:
            self.assertEqual(lc.main(['--output', str(self.root / 'o')]), 0)
            self.assertFalse(make.call_args.kwargs['seamless'])
            lc.main(['--output', str(self.root / 'o'), '--seamless'])
            self.assertTrue(make.call_args.kwargs['seamless'])


def synthetic_source(path, frames=lc.FPS * lc.SECONDS, period=48, seed=7, drift=0):
    """Encode ``frames`` 64x64 gray frames at 24 fps.

    With ``period`` the frame depends only on ``n % period`` and the last phase repeats the first, so a
    ``period``-frame span closes almost exactly. With ``drift`` each frame is a fixed-range pattern shifted by
    ``drift`` gray levels per frame, so no span closes within the motion limit."""
    import random
    size = 64 * 64
    phases = [random.Random(seed + phase).randbytes(size) for phase in range(period)]
    phases[-1] = phases[0]
    base = bytes(range(256)) * (size // 256)
    raw = bytearray()
    for n in range(frames):
        if drift:
            shift = (n * drift) % 256
            raw += base[shift:] + base[:shift]
        else:
            raw += phases[n % period]
    retry.run(['ffmpeg', '-v', 'error', '-y', '-f', 'rawvideo', '-pix_fmt', 'gray', '-s', '64x64',
               '-r', str(lc.FPS), '-i', '-', '-c:v', 'libx264', '-preset', 'veryfast', '-crf', '18',
               '-pix_fmt', 'yuv420p', str(path)], check=True, capture_output=True, input=bytes(raw))
    return path


def source_entry(path, folder, index=1):
    return dict(id=f'loop-source-{index}', path=str(path.relative_to(folder)),
                sha256=lc.sha256_file(path), kind='video', duration='8')


class MatchedSpanTests(unittest.TestCase):
    """``--matched-span``: each source is cut to its best-matching span and played forward at rate 1."""

    @classmethod
    def setUpClass(cls):
        cls.root = WORK_DIR / 'layout-clips-matched-test'
        shutil.rmtree(cls.root, ignore_errors=True)
        cls.addClassCleanup(shutil.rmtree, cls.root, True)
        cls.root.mkdir(parents=True)
        media = cls.root / 'media'
        media.mkdir()
        cls.passing = synthetic_source(media / 'loop-ok.mp4', period=48, seed=11)
        cls.refused = synthetic_source(media / 'loop-drift.mp4', period=48, seed=5, drift=7)

    def test_a_source_with_a_matching_span_passes_and_is_cut_to_it(self):
        item = source_entry(self.passing, self.root)
        matched = lc.match_source(item, self.root)
        self.assertEqual(matched['duration'], str(Fraction(48, lc.FPS)))
        self.assertTrue(matched['path'].endswith('-span.mp4'))
        self.assertEqual(lc.sha256_file(self.root / matched['path']), matched['sha256'])
        self.assertEqual(lc.frame_count(self.root / matched['path']), 48)

    def test_a_source_with_no_matching_span_is_refused_and_named(self):
        item = source_entry(self.refused, self.root, index=9)
        with self.assertRaises(lc.LayoutClipError) as caught:
            lc.match_source(item, self.root)
        self.assertIn('loop-source-9', str(caught.exception))
        self.assertIn('loop-drift.mp4', str(caught.exception))

    def test_best_span_picks_the_closest_ending_window(self):
        blank, marked = bytes(16), bytes([200]) * 16
        frames = [marked] * 60
        frames[0], frames[47] = blank, blank  # only a 48-frame window starting at 0 ends on its own first frame
        start, length, step = lc.best_span(frames)
        self.assertEqual((start, length, step), (0, 48, 0.0))

    def test_modes_cannot_be_combined(self):
        with self.assertRaises(lc.LayoutClipError):
            lc.make_clips(self.root / 'both', seamless=True, matched_span=True)


class MatchedLayoutTests(unittest.TestCase):
    """A rendered ``--matched-span`` layout restarts each panel within the motion limit, forward only."""

    @classmethod
    def setUpClass(cls):
        cls.root = WORK_DIR / 'layout-clips-matched-render-test'
        shutil.rmtree(cls.root, ignore_errors=True)
        cls.addClassCleanup(shutil.rmtree, cls.root, True)
        cls.root.mkdir(parents=True)
        media = cls.root / 'media'
        media.mkdir()
        sources = []
        for index in range(PANELS):
            path = synthetic_source(media / f'loop-{index + 1}.mp4', period=48, seed=30 + index)
            sources.append(source_entry(path, cls.root, index + 1))
        cls.sources = lc.match_sources(sources, cls.root)
        cls.target = cls.root / 'layout.mp4'
        lc.render_layout(cls.sources, cls.root, PANELS, 'portrait', cls.target, matched=True)
        cls.state = json.loads((cls.root / f'state-{PANELS}.json').read_text())

    def test_state_plays_each_span_forward_at_rate_1_with_the_slice_off(self):
        self.assertEqual(self.state['slice'], {'enabled': False})
        for loop in self.state['loops']:
            with self.subTest(loop['id']):
                self.assertEqual(loop['rate'], '1')
                self.assertEqual(loop['offset'], '0')
                self.assertEqual(Fraction(loop['period']), Fraction(48, lc.FPS))

    def test_no_panel_jumps_at_a_restart_or_from_the_last_frame_to_the_first(self):
        for panel, steps in enumerate(panel_steps(self.target)):
            with self.subTest(panel=panel):
                restarts = restart_frames(self.state, panel)
                special = {len(steps) - 1, *(n - 1 for n in restarts)}
                ordinary = sorted(step for n, step in enumerate(steps) if n not in special)
                self.assertGreater(ordinary[-1], 0)
                limit = max(3, 4 * ordinary[len(ordinary) // 2]) * TOLERANCE
                self.assertLessEqual(steps[-1], limit)
                for n in restarts:
                    self.assertLessEqual(steps[n - 1], limit, f'restart at frame {n}')

    def test_matched_span_option_is_off_by_default(self):
        with mock.patch.object(lc, 'make_clips') as make:
            self.assertEqual(lc.main(['--output', str(self.root / 'o')]), 0)
            self.assertFalse(make.call_args.kwargs['matched_span'])
            lc.main(['--output', str(self.root / 'o'), '--matched-span'])
            self.assertTrue(make.call_args.kwargs['matched_span'])


if __name__ == '__main__':
    unittest.main()
