"""The headless four-panel playback-and-sound check on fixture clips (issue 166)."""
from __future__ import annotations

import contextlib
import io
import json
import shutil
import unittest

from tools.paths import PROOFS_DIR
from tools.verification import verify_library_playback as check

needs_ffmpeg = unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'),
                                   'ffmpeg/ffprobe not installed (system prerequisite)')
ROOT = PROOFS_DIR / 'library-playback-tests'


@needs_ffmpeg
class LibraryPlaybackCheckTests(unittest.TestCase):
    def test_variant_requests_are_attributed_to_the_logical_clip(self):
        manifest = {'clips': [{'id': 'logical', 'file': 'clips/original.mp4',
                               'variants': {'boomerang': {'file': 'clips/reversed.mp4'}}}]}
        self.assertEqual(check.asset_owners(manifest), {'original': 'logical', 'reversed': 'logical'})

    def test_boomerang_variant_fetches_count_as_the_visible_clips(self):
        manifest = {'clips': [{'id': f'clip-{i}', 'file': f'clips/clip-{i}.mp4',
                               'variants': {'boomerang': {'file': f'clips/clip-{i}-boomerang.mp4'}}}
                              for i in range(8)]}
        owners = check.asset_owners(manifest)
        visible, prefetch = ['clip-0', 'clip-1', 'clip-2', 'clip-3'], ['clip-4']
        # Boomerang mode fetches each clip's variant file: its asset id is not the logical clip id.
        requests = [f'http://127.0.0.1/library/clips/clip-{i}-boomerang.mp4' for i in (2, 0, 3, 1, 4)]
        requests.insert(1, 'http://127.0.0.1/library/manifest.json')
        fetched = check.fetched_clips(requests, owners)
        self.assertEqual(fetched, ['clip-2', 'clip-0', 'clip-3', 'clip-1', 'clip-4'])
        self.assertEqual(check.fetch_failures(fetched, visible, prefetch, 8), [])
        # Read by file name alone, the same requests would look like unneeded clips fetched before the visible ones.
        unmapped = check.fetched_clips(requests, {})
        self.assertEqual(check.fetch_failures(unmapped, visible, prefetch, 8),
                         ["the first clips fetched were not the visible panels' clips",
                          'a clip that no panel needed was fetched'])
        # A genuinely unneeded clip is still caught after mapping.
        extra = check.fetched_clips(requests + ['http://127.0.0.1/library/clips/clip-7.mp4'], owners)
        self.assertEqual(check.fetch_failures(extra, visible, prefetch, 8), ['a clip that no panel needed was fetched'])

    def test_four_fixture_panels_play_and_each_is_heard(self):
        site = check.build_fixture_site(ROOT / 'sound', count=check.FIXTURE_CLIPS)
        report = check.check_site(site)
        self.assertTrue(report['passed'], report['failures'])
        self.assertEqual(len(report['visible']), 4)
        self.assertEqual(len(set(report['visible'])), 4, 'a clip was shown twice')
        self.assertEqual(report['audio_mode'], 'spatial_loops')
        self.assertEqual([row['clip'] for row in report['sound']], report['visible'])
        self.assertTrue(all(row['rms'] >= check.MIN_RMS and row['gain'] > 0 for row in report['sound']), report)
        self.assertTrue(all(row['frames_presented'] > 2 and row['time_advanced'] for row in report['playback']))
        # On demand: the visible clips are fetched first, and the library is never fetched whole.
        self.assertEqual(sorted(report['requests']['first']), sorted(report['visible']))
        self.assertLess(report['requests']['distinct'], check.FIXTURE_CLIPS)
        self.assertEqual(report['requests']['clips'], report['requests']['distinct'])

    def test_silent_clips_fail_the_sound_check(self):
        site = check.build_fixture_site(ROOT / 'silent', count=check.PANELS, audio=False)
        report = check.check_site(site, timeout_ms=15000)
        self.assertFalse(report['passed'])
        self.assertTrue(any('sound' in failure or 'silent' in failure or 'mix' in failure
                            for failure in report['failures']), report['failures'])
        # Playback itself was fine: the failure is the sound, not the pictures.
        self.assertTrue(all(row['frames_presented'] > 2 for row in report['playback']), report)

    def test_a_site_without_a_library_is_not_checked(self):
        site = ROOT / 'empty'
        shutil.rmtree(site, ignore_errors=True)
        site.mkdir(parents=True)
        (site / 'watch.html').write_text('<!doctype html>')
        with self.assertRaises(check.Unprepared):
            check.check_site(site)
        err = io.StringIO()
        with contextlib.redirect_stderr(err), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(check.main(['--site', str(site)]), check.EXIT_UNPREPARED)
        self.assertIn('not checked', err.getvalue())
        (site / 'library').mkdir()
        (site / 'library' / 'manifest.json').write_text(json.dumps({'schema': check.SCHEMA, 'clips': []}))
        with self.assertRaises(check.Unprepared):
            check.check_site(site)

    def test_clip_entries_without_id_or_file_are_not_checked(self):
        site = ROOT / 'malformed'
        shutil.rmtree(site, ignore_errors=True)
        (site / 'library').mkdir(parents=True)
        (site / 'watch.html').write_text('<!doctype html>')
        for clips in ([{}, {}, {}, {}],
                      [{'id': f'c{i}', 'file': f'c{i}.mp4'} for i in range(3)] + [{'id': 'c3'}],
                      [{'id': f'c{i}', 'file': f'c{i}.mp4', 'variants': {'boomerang': {}}} for i in range(4)],
                      [{'id': f'c{i}', 'file': f'c{i}.mp4', 'variants': ['x']} for i in range(4)]):
            (site / 'library' / 'manifest.json').write_text(json.dumps({'schema': check.SCHEMA, 'clips': clips}))
            with self.assertRaises(check.Unprepared):
                check.check_site(site)
            err = io.StringIO()
            with contextlib.redirect_stderr(err), contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(check.main(['--site', str(site)]), check.EXIT_UNPREPARED)
            self.assertIn('not checked', err.getvalue())

    def test_fixture_clips_carry_no_capture_metadata(self):
        library = ROOT / 'metadata' / 'library'
        shutil.rmtree(library.parent, ignore_errors=True)
        manifest = check.build_fixture_library(library, count=2)
        from tools.media.build_public_demo import FORBIDDEN_BYTES
        for clip in manifest['clips']:
            data = (library / clip['file']).read_bytes()
            for marker in FORBIDDEN_BYTES:
                self.assertNotIn(marker, data)


if __name__ == '__main__':
    unittest.main()
