"""The eight loop-layout clips: one command makes them and each one moves.

``LayoutClipRenderTests`` renders all eight layouts once, then checks each file is an 8 s H.264 yuv420p
1080x1350 MP4 and that its decoded frames are not all the same picture. Requires FFmpeg and ffprobe; missing
tools fail, nothing skips.
"""
from __future__ import annotations

import hashlib
import json
import shutil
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
                           '-vsync', '0', '-f', 'rawvideo', '-pix_fmt', 'rgb24', '-'],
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


if __name__ == '__main__':
    unittest.main()
