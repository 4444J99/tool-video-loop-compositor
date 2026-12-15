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
from unittest import mock

from tools.paths import WORK_DIR
from tools.publishing import version_clips as vc
from tools.publishing.version_stills import records

PERSPECTIVE = ('authored-loops', 'seamed-slices', 'spatial-audio', 'viewport-composition')
OUTPUT = WORK_DIR / 'version-clips-test'
SILENCE_DB = -60.0
LIT, DARK = 60, 20  # side-bar brightness (0-255) of a landscape field and of a portrait player's empty sides


def streams(path):
    done = retry.run(['ffprobe', '-v', 'error', '-show_entries', 'stream=codec_name,codec_type,pix_fmt,sample_rate,channels',
                           '-show_entries', 'format=duration', '-of', 'json', str(path)],
                          check=True, capture_output=True, text=True)
    data = json.loads(done.stdout)
    return data['streams'], float(data['format']['duration'])


def mean_volume(path):
    done = retry.run(['ffmpeg', '-hide_banner', '-i', str(path), '-vn', '-af', 'volumedetect', '-f', 'null', '-'],
                          check=True, capture_output=True, text=True)
    return float(re.search(r'mean_volume: (-?[\d.]+) dB', done.stderr).group(1))


def frames_at(path, rate=2):
    """Decoded 96x54 RGB frames, ``rate`` per second, as byte strings."""
    done = retry.run(['ffmpeg', '-v', 'error', '-i', str(path), '-an', '-vf', f'fps={rate},scale=96:54',
                      '-f', 'rawvideo', '-pix_fmt', 'rgb24', '-'], check=True, capture_output=True)
    size = 96 * 54 * 3
    return [done.stdout[i:i + size] for i in range(0, len(done.stdout) - size + 1, size)]


def difference(a, b):
    """Mean absolute difference per channel value (0-255) between two frames."""
    return sum(abs(x - y) for x, y in zip(a, b)) / len(a)


def side_bars(frame, columns=12):
    """Mean brightness of the outermost ``columns`` pixel columns on each side (a portrait player leaves them dark)."""
    rows = [frame[r * 96 * 3:(r + 1) * 96 * 3] for r in range(54)]
    edge = [value for row in rows for value in (*row[:columns * 3], *row[-columns * 3:])]
    return sum(edge) / len(edge)


def sample_digests(path):
    done = retry.run(['ffmpeg', '-v', 'error', '-i', str(path), '-an', '-vf', 'fps=1,scale=96:54',
                           '-f', 'rawvideo', '-pix_fmt', 'rgb24', '-'], check=True, capture_output=True)
    size = 96 * 54 * 3
    return [hashlib.sha256(done.stdout[i:i + size]).hexdigest() for i in range(0, len(done.stdout), size)]


class VersionClipLibraryTests(unittest.TestCase):
    """``--library``: the sound comes from the chosen folder's clips (no browser needed to check the choice)."""

    @classmethod
    def setUpClass(cls):
        from tools.publishing.launch_captures import make_library
        cls.root = WORK_DIR / 'version-clips-library-test'
        shutil.rmtree(cls.root, ignore_errors=True)
        cls.addClassCleanup(shutil.rmtree, cls.root, True)
        make_library(cls.root)
        cls.library = cls.root / 'library'

    def test_sound_is_the_clips_the_replays_show_not_the_first_in_manifest_order(self):
        manifest = json.loads((self.library / 'manifest.json').read_text())
        shown = sorted(manifest['clips'], key=lambda clip: (clip['id'], clip['file']))[:3]
        self.assertEqual(sorted(vc.chosen_audio(self.library)), sorted(self.library / clip['file'] for clip in shown))

    def test_a_library_with_fewer_than_three_clips_is_refused_before_recording(self):
        small = self.root / 'two'
        shutil.copytree(self.library, small)
        document = json.loads((small / 'manifest.json').read_text())
        for clip in document['clips'][2:]:
            (small / clip['file']).unlink()
        document['clips'] = document['clips'][:2]
        (small / 'manifest.json').write_text(json.dumps(document))
        with self.assertRaises(vc.CaptureError):
            vc.chosen_audio(small)

    def test_archived_replays_take_the_first_three_clips_of_one_to_fifteen_seconds_in_manifest_order(self):
        manifest = json.loads((self.library / 'manifest.json').read_text())
        eligible = [clip for clip in manifest['clips'] if 1 <= clip['duration_seconds'] <= 15][:3]
        self.assertEqual(vc.chosen_audio(self.library, archived=True), [self.library / clip['file'] for clip in eligible])

    def test_a_library_of_clips_outside_one_to_fifteen_seconds_is_refused_for_archived_replays(self):
        lib = self.root / 'long'
        shutil.copytree(self.library, lib)
        document = json.loads((lib / 'manifest.json').read_text())
        for clip in document['clips']:
            clip['duration_seconds'] = 40
        (lib / 'manifest.json').write_text(json.dumps(document))
        with self.assertRaises(vc.CaptureError):
            vc.chosen_audio(lib, archived=True)

    def test_a_library_without_sound_is_allowed_for_silent_versions_only(self):
        quiet = self.root / 'quiet'
        shutil.copytree(self.library, quiet)
        with mock.patch.object(vc.clip_sound, 'has_audio', return_value=False):
            files = vc.chosen_audio(quiet)
            self.assertEqual(files, [])
            with self.assertRaises(vc.CaptureError):
                vc.require_sound(files, quiet)

    def test_audio_probe_failure_becomes_a_capture_error(self):
        with mock.patch.object(vc.clip_sound, 'has_audio', side_effect=vc.clip_sound.SoundError('no ffprobe')):
            with self.assertRaises(vc.CaptureError):
                vc.chosen_audio(self.library)

    def test_each_track_loops_on_its_own_period_before_mixing(self):
        text = vc.clip_sound.mix_filter(1, 3, vc.SECONDS)
        self.assertEqual(text.count('aloop'), 3)
        self.assertLess(text.rindex('aloop'), text.index('amix'))

    def test_encode_fits_each_track_to_its_picture_period(self):
        frames = self.root / 'frames'
        frames.mkdir(exist_ok=True)
        retry.run(['ffmpeg', '-v', 'error', '-y', '-f', 'lavfi', '-i', 'color=c=gray:s=96x54:d=1:r=1', '-frames:v', '1',
                   str(frames / '00000.jpg')], check=True, capture_output=True)
        tone = self.root / 'short-sound.mp4'  # 3 s of picture, 1 s of sound
        retry.run(['ffmpeg', '-v', 'error', '-y', '-f', 'lavfi', '-i', 'color=c=gray:s=64x64:d=3:r=24', '-f', 'lavfi',
                   '-i', 'sine=frequency=440:sample_rate=48000:duration=1', '-c:v', 'libx264', '-c:a', 'aac',
                   '-pix_fmt', 'yuv420p', str(tone)], check=True, capture_output=True)
        self.assertAlmostEqual(vc.clip_sound.picture_period(tone), 3.0, delta=0.1)
        target = self.root / 'encoded.mp4'
        with mock.patch.object(vc.clip_sound, 'mix_filter', wraps=vc.clip_sound.mix_filter) as mix, \
                mock.patch.object(vc.freeze_check, 'check_moving'):  # one still frame: the freeze check has its own test
            vc.encode(frames, [0.0], target, [tone])
        self.assertAlmostEqual(mix.call_args.args[4][0], 3.0, delta=0.1)
        self.assertTrue(target.is_file())

    def test_pauses_are_the_scripted_stand_still_intervals(self):
        self.assertEqual(vc.pauses(vc.CAPTURE_SCRIPTS['spatial-audio']), ((3.5, 6.5),))
        self.assertEqual(vc.pauses(((2.0, 'pause'),)), ((1.5, 8.0),))
        self.assertEqual(vc.pauses(vc.CAPTURE_SCRIPTS['authored-loops']), ())

    def test_encode_refuses_a_recording_that_never_moved(self):
        frames = self.root / 'still-frames'
        frames.mkdir(exist_ok=True)
        retry.run(['ffmpeg', '-v', 'error', '-y', '-f', 'lavfi', '-i', 'color=c=gray:s=96x54:d=1:r=1', '-frames:v', '1',
                   str(frames / '00000.jpg')], check=True, capture_output=True)
        with self.assertRaisesRegex(vc.CaptureError, r'holds a still picture'):
            vc.encode(frames, [0.0], self.root / 'still.mp4', None)

    def test_a_folder_that_is_not_a_library_is_refused(self):
        (self.root / 'empty').mkdir(exist_ok=True)
        with self.assertRaises(vc.CaptureError):
            vc.chosen_audio(self.root / 'empty')

    def test_command_reports_a_bad_library_without_a_browser_run(self):
        (self.root / 'empty').mkdir(exist_ok=True)
        self.assertEqual(vc.main(['--library', str(self.root / 'empty'), '--output', str(self.root / 'o')]), 1)

    def test_build_site_takes_the_chosen_library(self):
        with mock.patch('tools.publishing.version_stills.assemble_release') as assemble:
            from tools.publishing.version_stills import build_site
            build_site(self.root / 'site-build', self.library)
        self.assertEqual(assemble.call_args.args[1], self.library)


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


class VersionClipCaptureScriptTests(unittest.TestCase):
    def test_the_four_named_versions_have_capture_scripts_of_known_operations(self):
        self.assertEqual(set(vc.CAPTURE_SCRIPTS), set(PERSPECTIVE))
        for slug, steps in vc.CAPTURE_SCRIPTS.items():
            with self.subTest(slug):
                self.assertEqual([second for second, _ in steps], sorted(second for second, _ in steps))
                for second, operation in steps:
                    self.assertIn(operation, vc.OPERATIONS)
                    self.assertTrue(0 < second < vc.SECONDS - 1)

    def test_operations_due_run_once_in_order(self):
        ran = []

        class Page:
            def evaluate(self, script):
                ran.append(script)

        steps = ((1.0, 'portrait'), (2.0, 'landscape'))
        self.assertEqual(vc.operate(Page(), steps, vc.time.monotonic() - 1.5, 0), 1)
        self.assertEqual(vc.operate(Page(), steps, vc.time.monotonic() - 2.5, 1), 2)
        self.assertEqual(ran, [vc.OPERATIONS['portrait'], vc.OPERATIONS['landscape']])

    def test_overdue_actions_run_one_at_a_time_with_a_frame_between(self):
        ran = []

        class Page:
            def evaluate(self, script):
                ran.append(script)

        # Both operations are overdue: operate must run only the first, so a
        # captured frame separates it from the second.
        steps = ((1.0, 'portrait'), (2.0, 'landscape'))
        began = vc.time.monotonic() - 3.0
        self.assertEqual(vc.operate(Page(), steps, began, 0), 1)
        self.assertEqual(ran, [vc.OPERATIONS['portrait']])
        self.assertEqual(vc.operate(Page(), steps, began, 1), 2)
        self.assertEqual(ran, [vc.OPERATIONS['portrait'], vc.OPERATIONS['landscape']])


class VersionClipTimingTests(unittest.TestCase):
    def test_frames_keep_their_capture_times(self):
        # 6 quick frames in the first second, then 2 slow ones: a uniform-rate encode would stretch the first second.
        stamps = [0.0, 0.2, 0.4, 0.6, 0.8, 1.0, 4.0, 7.0]
        folder = WORK_DIR / 'version-clips-timing'
        shutil.rmtree(folder, ignore_errors=True)
        self.addCleanup(shutil.rmtree, folder, True)
        folder.mkdir(parents=True)
        for number in range(len(stamps)):
            shade = 255 if number == 5 else 0
            retry.run(['ffmpeg', '-v', 'error', '-y', '-f', 'lavfi', '-i', f'color=c=0x{shade:02x}{shade:02x}{shade:02x}:s=64x36',
                       '-frames:v', '1', str(folder / f'{number:05d}.jpg')], check=True)
        listing = vc.frame_list(folder, stamps).read_text(encoding='utf-8').splitlines()
        durations = [float(line.split()[1]) for line in listing if line.startswith('duration')]
        self.assertEqual(len(durations), len(stamps))
        self.assertAlmostEqual(sum(durations), float(vc.SECONDS), places=4)
        self.assertAlmostEqual(durations[5], 3.0, places=4)  # the frame at 1.0 s stays until 4.0 s
        target = folder / 'timed.mp4'
        with mock.patch.object(vc.freeze_check, 'check_moving'):  # these fixtures hold frames on purpose; freezes have their own test
            vc.encode(folder, stamps, target, None)
        white_second = sample_digests(target)
        self.assertEqual(len(white_second), 8)
        self.assertEqual(len({white_second[1], white_second[2], white_second[3]}), 1)  # 1-3.x s is the held frame
        brightness = [sum(frame) / len(frame) for frame in frames_at(target, rate=1)]
        self.assertTrue(all(value > 200 for value in brightness[1:4]), brightness)  # the held frame is the white one
        self.assertTrue(all(value < 40 for value in (brightness[0], brightness[5], brightness[7])), brightness)


    def test_a_capture_that_skips_a_scripted_operation_is_refused(self):
        class Page:
            def __init__(self, pause):
                self.pause, self.ran = pause, []

            def evaluate(self, script):
                self.ran.append(script)

            def screenshot(self, **options):
                vc.time.sleep(self.pause)
                return b'jpeg'

        folder = WORK_DIR / 'version-clips-slow'
        self.addCleanup(shutil.rmtree, folder, True)
        steps = ((0.3, 'pause'), (0.7, 'resume'))
        original = vc.SECONDS
        vc.SECONDS = 1
        self.addCleanup(setattr, vc, 'SECONDS', original)
        slow = Page(0.6)  # one frame spans 0.6-1.2 s, so the resume at 0.7 s never runs
        with self.assertRaisesRegex(vc.CaptureError, 'resume at 0.7 s'):
            vc.record(slow, folder, steps)
        fast = Page(0.05)
        stamps = vc.record(fast, folder, steps)
        self.assertEqual(fast.ran, [vc.OPERATIONS['pause'], vc.OPERATIONS['resume']])
        self.assertGreaterEqual(len(stamps), 2)

    def test_the_frame_list_names_frames_relative_to_itself(self):
        folder = WORK_DIR / "version-clips-it's apostrophe"
        self.addCleanup(shutil.rmtree, folder, True)
        folder.mkdir(parents=True, exist_ok=True)
        for number in range(2):
            retry.run(['ffmpeg', '-v', 'error', '-y', '-f', 'lavfi', '-i', 'color=c=red:s=64x36', '-frames:v', '1',
                       str(folder / f'{number:05d}.jpg')], check=True)
        stamps = [0.1, 4.0]
        listing = vc.frame_list(folder, stamps)
        self.assertNotIn("'s apostrophe", listing.read_text(encoding='utf-8'))
        target = folder / 'out.mp4'
        with mock.patch.object(vc.freeze_check, 'check_moving'):  # these fixtures hold frames on purpose; freezes have their own test
            vc.encode(folder, stamps, target, None)
        self.assertAlmostEqual(streams(target)[1], 8.0, delta=0.2)

    def test_a_slow_first_screenshot_keeps_its_offset(self):
        stamps = [1.0] + [1.0 + 0.1 * n for n in range(1, 70)]  # first frame at 1.0 s, the 4.0 s frame is index 30
        folder = WORK_DIR / 'version-clips-offset'
        shutil.rmtree(folder, ignore_errors=True)
        self.addCleanup(shutil.rmtree, folder, True)
        folder.mkdir(parents=True)
        listing = vc.frame_list(folder, stamps).read_text(encoding='utf-8').splitlines()
        durations = [float(line.split()[1]) for line in listing if line.startswith('duration')]
        self.assertAlmostEqual(sum(durations), float(vc.SECONDS), places=4)
        self.assertAlmostEqual(durations[0], 1.1, places=4)  # shown from 0 s until the second frame at 1.1 s
        self.assertAlmostEqual(sum(durations[:30]), stamps[30], places=4)  # frame 30 starts at its capture time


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



class ModularContinuousClipTests(unittest.TestCase):
    """The modular-continuous replay (an archived interface that waits for its own Start control) moves for all 8 s (#703)."""

    def test_modular_continuous_clip_has_no_frozen_stretch(self):
        build = WORK_DIR / 'version-clips-test-modular-build'
        output = WORK_DIR / 'version-clips-test-modular'
        self.addCleanup(shutil.rmtree, build, True)
        self.addCleanup(shutil.rmtree, output, True)
        written = vc.make_clips(output, ['modular-continuous'], build)
        report = retry.run(['ffmpeg', '-hide_banner', '-i', str(written[0]), '-vf', 'freezedetect=n=-50dB:d=1',
                            '-f', 'null', '-'], check=True, capture_output=True, text=True).stderr
        self.assertLessEqual(vc.freeze_check.frozen_seconds(report), vc.freeze_check.MAX_FROZEN)
        self.assertGreater(len(set(sample_digests(written[0]))), 3)

    def test_the_workspace_deployments_need_a_library(self):
        for slug in ('panel-workspace', 'parallel-workspace'):
            with self.subTest(slug), self.assertRaises(vc.CaptureError):
                vc.make_clips(OUTPUT, [slug], WORK_DIR / 'version-clips-test-unknown')

    def test_a_preserved_deployment_this_tool_does_not_drive_is_refused(self):
        with self.assertRaises(vc.CaptureError):
            vc.make_clips(OUTPUT, ['continuous-studio'], WORK_DIR / 'version-clips-test-unknown')


class PreservedWorkspaceClipTests(unittest.TestCase):
    """The preserved workspaces' fixture routing and panel-clip preparation (#703); no browser needed."""

    @classmethod
    def setUpClass(cls):
        from tools.publishing.launch_captures import make_library
        cls.root = WORK_DIR / 'version-clips-preserved-test'
        shutil.rmtree(cls.root, ignore_errors=True)
        cls.addClassCleanup(shutil.rmtree, cls.root, True)
        make_library(cls.root)
        cls.library = cls.root / 'library'

    def test_library_route_serves_range_and_aborts(self):
        calls = []

        class Request:
            def __init__(self, url, range_header=None):
                self.url = url
                self.headers = {'range': range_header} if range_header else {}

        class Route:
            def __init__(self, url, range_header=None):
                self.request = Request(url, range_header)

            def fulfill(self, status, body, content_type, headers):
                calls.append(('fulfill', status, body, content_type, headers))

            def abort(self):
                calls.append(('abort',))

        manifest = self.library / 'manifest.json'
        body = manifest.read_bytes()
        route = vc.library_route(self.library)
        route(Route(f'http://site.test/library/manifest.json'))
        self.assertEqual(calls[-1][0:3], ('fulfill', 200, body))
        route(Route('http://site.test/library/manifest.json', 'bytes=0-9'))
        self.assertEqual(calls[-1][0:3], ('fulfill', 206, body[:10]))
        self.assertEqual(calls[-1][4]['Content-Range'], f'bytes 0-9/{len(body)}')
        route(Route('http://site.test/library/missing.json'))
        self.assertEqual(calls[-1], ('abort',))
        route(Route('http://site.test/library/../secret'))
        self.assertEqual(calls[-1], ('abort',))

    def test_panel_sources_give_each_workspace_three_long_clips(self):
        work = self.root / 'panels'
        found = vc.panel_sources(self.library, work)
        self.assertEqual(sorted(found), sorted(vc.PANEL_DEPLOYMENTS))
        for slug, clips in found.items():
            with self.subTest(slug):
                self.assertEqual(len(clips), 3)
                for clip in clips:
                    self.assertTrue(clip.is_file())
                duration = streams(clips[0])[1]
                self.assertAlmostEqual(duration, vc.CLIP_SECONDS, delta=0.5)

    def test_panel_sources_respect_the_allowlist(self):
        manifest = json.loads((self.library / 'manifest.json').read_text())
        allowlist = {manifest['clips'][0]['id']: 'the only listed clip'}
        with self.assertRaises(vc.CaptureError):
            vc.panel_sources(self.library, self.root / 'panels-listed', allowlist)

    def test_panel_sound_is_the_source_clips_with_a_track_per_workspace(self):
        found = vc.panel_sound(self.library)
        self.assertEqual(sorted(found), sorted(vc.PANEL_DEPLOYMENTS))
        for slug, tracks in found.items():
            with self.subTest(slug):
                self.assertEqual(len(tracks), 3)
                for track in tracks:
                    self.assertTrue(vc.clip_sound.has_audio(track))
                    self.assertEqual(track.parent, self.library / 'clips')

    def test_panel_sound_leaves_out_silent_clips_and_is_empty_when_all_are_silent(self):
        with mock.patch.object(vc.clip_sound, 'has_audio', return_value=False):
            self.assertEqual(vc.panel_sound(self.library), {slug: [] for slug in vc.PANEL_DEPLOYMENTS})
        first = []

        def only_first(path):
            first.append(path)
            return len(first) == 1
        with mock.patch.object(vc.clip_sound, 'has_audio', side_effect=only_first):
            found = vc.panel_sound(self.library)
        self.assertEqual(len(found['panel-workspace']), 1)

    def test_panel_sound_respects_the_allowlist_and_probe_failures(self):
        manifest = json.loads((self.library / 'manifest.json').read_text())
        with self.assertRaises(vc.CaptureError):
            vc.panel_sound(self.library, {manifest['clips'][0]['id']: 'the only listed clip'})
        with mock.patch.object(vc.clip_sound, 'has_audio', side_effect=vc.clip_sound.SoundError('no ffprobe')):
            with self.assertRaises(vc.CaptureError):
                vc.panel_sound(self.library)

    def test_record_deployed_passes_the_sound_to_the_encode_and_stays_silent_without_it(self):
        class Context:
            def new_page(self):
                return mock.Mock()

            def close(self):
                pass

        class Browser:
            def new_context(self, **_kwargs):
                return Context()

        tracks = [self.library / 'clips' / 'a.mp4']
        for sound, expected in ((tracks, tracks), ([], None), (None, None)):
            with mock.patch.object(vc, 'prepare_workspace'), mock.patch.object(vc, 'workspace_playing'), \
                    mock.patch.object(vc, 'record', return_value=[0.0]), mock.patch.object(vc, 'encode') as encode:
                target = vc.record_deployed(Browser(), 'panel-workspace', 'http://x.test/', self.library, [],
                                            self.root / 'shots', self.root / 'rd', sound)
            self.assertEqual(encode.call_args.args[3], expected)
            self.assertEqual(target.name, vc.clip_name('panel-workspace'))


FIXTURE_PAGE = '''<!doctype html><meta charset="utf-8"><title>fixture workspace</title>
<style>.center-workspace{display:grid;grid-template-rows:1fr 200px;gap:4px}
.panel{position:relative;background:#111}.panel video{width:100%;height:100%;object-fit:cover}
.panel-target{position:absolute;top:4px;left:4px}</style>
<div class="center-workspace"><div class="stage">
<div class="panel" id="panel-1"><video muted playsinline></video><button class="panel-target" data-panel="1" aria-label="Select Panel 1, 1 clip">1</button></div>
<div class="panel" id="panel-2"><video muted playsinline></video><button class="panel-target" data-panel="2" aria-label="Select Panel 2, 1 clip">2</button></div>
<div class="panel" id="panel-3"><video muted playsinline></video><button class="panel-target" data-panel="3" aria-label="Select Panel 3, 1 clip">3</button></div>
</div><div class="queue"></div></div>
<div class="transport"><button id="transport-stop">stop</button>
<button id="transport-play" disabled>play</button>
<label><input id="loop-enabled" type="checkbox" checked>Loop</label></div>
<button id="toggle-inspector">inspector</button>
<input id="media-input" type="file" accept="video/*" multiple hidden>
<script>
const videos = [1, 2, 3].map(n => document.getElementById('panel-' + n).querySelector('video'));
let selected = 0, looping = true, ready = false;
document.querySelectorAll('.panel-target').forEach(b => b.addEventListener('click', () => {
  selected = Number(b.dataset.panel);
  document.querySelectorAll('.panel-target').forEach(x => x.setAttribute('aria-pressed', String(x === b)));
}));
document.getElementById('media-input').addEventListener('change', event => {
  const file = event.target.files[0];
  if (!file || !selected) return;
  const video = videos[selected - 1];
  video.src = URL.createObjectURL(file);
  video.loop = looping;
  video.load();
});
document.getElementById('loop-enabled').addEventListener('change', event => {
  looping = event.target.checked;
  videos.forEach(video => { video.loop = looping; });
});
document.getElementById('transport-stop').addEventListener('click', () => {
  videos.forEach(video => { video.pause(); video.currentTime = 0; });
});
document.getElementById('transport-play').addEventListener('click', () => {
  if (!ready) return;
  videos.forEach(video => { if (video.src) video.play().catch(() => {}); });
});
fetch('library/manifest.json').then(response => {
  if (!response.ok) throw new Error('no fixture library');
  ready = true;
  document.getElementById('transport-play').disabled = false;
}).catch(() => {});
</script>'''


class PreservedCaptureTests(unittest.TestCase):
    """``panel-workspace`` records end to end against the fixture page; the freeze check is the gate.

    The fixture answers the same hooks the real workspaces expose (``Select Panel N`` buttons,
    ``#media-input``, ``#loop-enabled``, ``#transport-play``) and gates Play on a ``/library/`` fetch, so
    the whole record path — route interception, panel uploads, transport, frames, encode, freeze check —
    runs offline against ``DEPLOYMENT_URLS`` patched to the fixture.
    """

    @classmethod
    def setUpClass(cls):
        from tools.publishing.launch_captures import make_library
        cls.root = WORK_DIR / 'version-clips-preserved-capture'
        shutil.rmtree(cls.root, ignore_errors=True)
        cls.addClassCleanup(shutil.rmtree, cls.root, True)
        make_library(cls.root)
        cls.library = cls.root / 'library'

    def test_panel_workspace_clip_moves(self):
        from tools.publishing.launch_captures import serve
        site = self.root / 'site'
        site.mkdir(parents=True, exist_ok=True)
        (site / 'workspace.html').write_text(FIXTURE_PAGE, encoding='utf-8')
        output = self.root / 'out'
        build = self.root / 'build'
        with serve(site) as origin, mock.patch.dict(
                vc.DEPLOYMENT_URLS, {'panel-workspace': f'{origin}/workspace.html'}):
            written = vc.make_clips(output, ['panel-workspace'], build, library=self.library)
        self.assertEqual([path.name for path in written], ['panel-workspace.mp4'])
        target = written[0]
        found, duration = streams(target)
        self.assertEqual([item['codec_type'] for item in found], ['video'])
        self.assertAlmostEqual(duration, 8.0, delta=0.2)
        self.assertGreater(len(set(sample_digests(target))), 3)

    def test_workspace_sound_muxes_the_mixed_source_audio(self):
        from tools.publishing.launch_captures import serve
        site = self.root / 'site-sound'
        site.mkdir(parents=True, exist_ok=True)
        (site / 'workspace.html').write_text(FIXTURE_PAGE, encoding='utf-8')
        output = self.root / 'out-sound'
        with serve(site) as origin, mock.patch.dict(
                vc.DEPLOYMENT_URLS, {'panel-workspace': f'{origin}/workspace.html'}):
            written = vc.make_clips(output, ['panel-workspace'], self.root / 'build-sound',
                                    library=self.library, workspace_sound=True)
        target = written[0]
        found, duration = streams(target)
        self.assertEqual([item['codec_type'] for item in found], ['video', 'audio'])
        audio = found[1]
        self.assertEqual(audio['codec_name'], 'aac')
        self.assertEqual(int(audio['sample_rate']), 48000)
        self.assertEqual(audio['channels'], 2)
        self.assertAlmostEqual(duration, 8.0, delta=0.2)
        self.assertGreater(mean_volume(target), SILENCE_DB)


class VersionClipDistinctTests(unittest.TestCase):
    """Record the four named versions once and compare their decoded frames."""

    @classmethod
    def setUpClass(cls):
        folder = WORK_DIR / 'version-clips-distinct'
        shutil.rmtree(folder, ignore_errors=True)
        cls.addClassCleanup(shutil.rmtree, folder, True)
        cls.addClassCleanup(shutil.rmtree, WORK_DIR / 'version-clips-distinct-build', True)
        paths = vc.make_clips(folder, list(PERSPECTIVE), WORK_DIR / 'version-clips-distinct-build')
        cls.frames = {path.stem: frames_at(path) for path in paths}

    def test_every_pair_of_versions_differs_in_most_frames(self):
        slugs = sorted(self.frames)
        for index, first in enumerate(slugs):
            for second in slugs[index + 1:]:
                with self.subTest(first=first, second=second):
                    pairs = list(zip(self.frames[first], self.frames[second]))
                    differing = sum(1 for a, b in pairs if difference(a, b) > 4.0)
                    self.assertGreaterEqual(differing, len(pairs) // 2, (first, second))

    def test_authored_loops_turn_to_portrait_and_back(self):
        frames = self.frames['authored-loops']
        self.assertGreater(side_bars(frames[1]), LIT)  # 0.5 s: landscape, the loops reach the edges
        self.assertLess(max(side_bars(frames[n]) for n in (7, 8, 9)), DARK)  # portrait, bars at both sides
        self.assertGreater(side_bars(frames[14]), LIT)  # back in landscape

    def test_spatial_audio_holds_still_while_paused_then_goes_on(self):
        frames = self.frames['spatial-audio']
        self.assertLess(side_bars(frames[4]), DARK)  # portrait from 1.5 s
        self.assertLess(difference(frames[9], frames[10]), 1.5)  # 4.5 s and 5.0 s: paused
        self.assertGreater(difference(frames[13], frames[14]), 1.0)  # 6.5 s and 7.0 s: running again

    def test_seamed_slices_stay_in_landscape(self):
        for frame in self.frames['seamed-slices'][1:]:
            self.assertGreater(side_bars(frame), LIT)

    def test_viewport_composition_turns_to_portrait_at_four_seconds(self):
        frames = self.frames['viewport-composition']
        self.assertGreater(side_bars(frames[4]), LIT)
        self.assertLess(side_bars(frames[12]), DARK)


if __name__ == '__main__':
    unittest.main()
