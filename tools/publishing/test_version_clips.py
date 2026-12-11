"""Version clips: the sound versions carry non-silent audio, the silent ones carry none.

``VersionClipSoundTests`` builds the staged site and records Spatial audio (which has sound) and Authored
independent loops (which is silent) once. Requires Python Playwright with a Chromium, FFmpeg and ffprobe;
missing tools fail, nothing skips.
"""
from __future__ import annotations

import hashlib
import json
import re
import shutil
from simvltanea import subprocess_retry as retry
import unittest

from tools.paths import WORK_DIR
from tools.publishing import version_clips as vc
from tools.publishing.version_stills import records

OUTPUT = WORK_DIR / 'version-clips-test'
SILENCE_DB = -60.0


def streams(path):
    done = retry.run(['ffprobe', '-v', 'error', '-show_entries', 'stream=codec_name,codec_type,pix_fmt',
                           '-show_entries', 'format=duration', '-of', 'json', str(path)],
                          check=True, capture_output=True, text=True)
    data = json.loads(done.stdout)
    return data['streams'], float(data['format']['duration'])


def mean_volume(path):
    done = retry.run(['ffmpeg', '-hide_banner', '-i', str(path), '-vn', '-af', 'volumedetect', '-f', 'null', '-'],
                          check=True, capture_output=True, text=True)
    return float(re.search(r'mean_volume: (-?[\d.]+) dB', done.stderr).group(1))


def sample_digests(path):
    done = retry.run(['ffmpeg', '-v', 'error', '-i', str(path), '-an', '-vf', 'fps=1,scale=96:54',
                           '-f', 'rawvideo', '-pix_fmt', 'rgb24', '-'], check=True, capture_output=True)
    size = 96 * 54 * 3
    return [hashlib.sha256(done.stdout[i:i + size]).hexdigest() for i in range(0, len(done.stdout), size)]


class VersionClipDefinitionTests(unittest.TestCase):
    def test_sound_follows_the_catalog_record(self):
        by_slug = {item['slug']: vc.has_sound(item) for item in records()}
        self.assertTrue(by_slug['spatial-audio'])
        self.assertTrue(by_slug['viewport-composition'])
        self.assertFalse(by_slug['authored-loops'])
        self.assertFalse(by_slug['studio-strips'])

    def test_records_that_name_no_sound_take_their_kinds_default(self):
        by_slug = {item['slug']: vc.has_sound(item) for item in records()}
        for slug in ('studio-instant', 'studio-library', 'modular-lab', 'modular-integrated'):
            self.assertTrue(by_slug[slug], slug)

    def test_unknown_version_is_refused(self):
        with self.assertRaises(vc.CaptureError):
            vc.make_clips(OUTPUT, ['no-such-version'])


class VersionClipSoundTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        shutil.rmtree(OUTPUT, ignore_errors=True)
        cls.addClassCleanup(shutil.rmtree, OUTPUT, True)
        cls.written = {path.stem: path for path in vc.make_clips(OUTPUT, ['spatial-audio', 'authored-loops'],
                                                                 WORK_DIR / 'version-clips-test-build')}
        cls.addClassCleanup(shutil.rmtree, WORK_DIR / 'version-clips-test-build', True)

    def test_spatial_audio_clip_has_an_aac_track_with_sound(self):
        found, duration = streams(self.written['spatial-audio'])
        self.assertEqual(sorted(item['codec_type'] for item in found), ['audio', 'video'])
        self.assertEqual({item['codec_name'] for item in found}, {'h264', 'aac'})
        self.assertAlmostEqual(duration, 8.0, delta=0.15)
        self.assertGreater(mean_volume(self.written['spatial-audio']), SILENCE_DB)

    def test_silent_version_clip_has_no_audio_track(self):
        found, _ = streams(self.written['authored-loops'])
        self.assertEqual([item['codec_type'] for item in found], ['video'])
        self.assertEqual(found[0]['pix_fmt'], 'yuv420p')

    def test_clips_move(self):
        for slug, path in self.written.items():
            with self.subTest(slug):
                self.assertGreater(len(set(sample_digests(path))), 1)


if __name__ == '__main__':
    unittest.main()
