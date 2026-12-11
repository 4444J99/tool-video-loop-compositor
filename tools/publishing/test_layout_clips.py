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

from tools.paths import WORK_DIR
from tools.publishing import layout_clips as lc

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


if __name__ == '__main__':
    unittest.main()
