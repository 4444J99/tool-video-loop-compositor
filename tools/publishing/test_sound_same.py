"""sound_same between two season revisions: generated clips with the same or different sound.

Requires FFmpeg and ffprobe; a missing tool fails, nothing skips.
"""
from __future__ import annotations

import json
import shutil
import unittest
from pathlib import Path

from simvltanea import subprocess_retry as retry
from tools.paths import WORK_DIR
from tools.publishing import sound_same

FOLDER = WORK_DIR / 'sound-same-test'


def make_clip(path: Path, video: str, audio: str, seconds=2):
    path.parent.mkdir(parents=True, exist_ok=True)
    retry.run(['ffmpeg', '-v', 'error', '-y',
               '-f', 'lavfi', '-i', video, '-f', 'lavfi', '-i', audio,
               '-t', str(seconds), '-c:v', 'libx264', '-pix_fmt', 'yuv420p',
               '-c:a', 'aac', '-shortest', str(path)], check=True, capture_output=True)
    return path


def put(root: Path, slug: str, clip: Path) -> Path:
    target = root / 'posts' / slug / 'post.mp4'
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(clip, target)
    return target


class SoundSameTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        shutil.rmtree(FOLDER, ignore_errors=True)
        FOLDER.mkdir(parents=True)
        cls.addClassCleanup(shutil.rmtree, FOLDER, True)
        tone_a = 'sine=frequency=440:sample_rate=48000'
        tone_b = 'sine=frequency=880:sample_rate=48000'
        video_one = 'testsrc2=size=160x120:rate=25'
        video_two = 'testsrc2=size=160x120:rate=25,drawbox=x=10:y=10:w=40:h=40:color=red:t=fill'
        work = FOLDER / 'clips'
        cls.clip_a = make_clip(work / 'a.mp4', video_one, tone_a)
        cls.clip_a_video_only = make_clip(work / 'a-video.mp4', video_two, tone_a)
        cls.clip_b = make_clip(work / 'b.mp4', video_one, tone_b)
        cls.clip_silent = make_clip(work / 'silent.mp4', video_one, 'anullsrc=r=48000:cl=stereo')
        # byte-identical copy
        cls.clip_a_copy = work / 'a-copy.mp4'
        shutil.copyfile(cls.clip_a, cls.clip_a_copy)

        cls.old = FOLDER / 'old'
        cls.new = FOLDER / 'new'
        put(cls.old, 'same-sound', cls.clip_a)
        put(cls.new, 'same-sound', cls.clip_a_video_only)
        put(cls.old, 'diff-sound', cls.clip_a)
        put(cls.new, 'diff-sound', cls.clip_b)
        put(cls.old, 'identical', cls.clip_a)
        put(cls.new, 'identical', cls.clip_a_copy)
        put(cls.old, 'only-old', cls.clip_a)
        put(cls.new, 'only-new', cls.clip_a)
        put(cls.old, 'silent-to-tone', cls.clip_silent)
        put(cls.new, 'silent-to-tone', cls.clip_a)

    def test_same_audio_with_different_video_reports_same(self):
        rows, errors = sound_same.compare(self.old, self.new)
        self.assertEqual(errors, [])
        by_slug = {row['slug']: row for row in rows}
        self.assertEqual(by_slug['same-sound']['status'], 'same')
        self.assertEqual(by_slug['same-sound']['bytes'], 'differ')

    def test_different_audio_reports_different(self):
        rows, errors = sound_same.compare(self.old, self.new)
        self.assertEqual(errors, [])
        by_slug = {row['slug']: row for row in rows}
        self.assertEqual(by_slug['diff-sound']['status'], 'different')

    def test_identical_bytes_report_same_without_decoding(self):
        rows, _ = sound_same.compare(self.old, self.new)
        by_slug = {row['slug']: row for row in rows}
        self.assertEqual(by_slug['identical'], {'slug': 'identical', 'status': 'same', 'bytes': 'identical'})

    def test_one_sided_posts_are_listed_not_compared(self):
        rows, errors = sound_same.compare(self.old, self.new)
        self.assertEqual(errors, [])
        by_slug = {row['slug']: row for row in rows}
        self.assertEqual(by_slug['only-old']['status'], 'removed')
        self.assertEqual(by_slug['only-new']['status'], 'added')

    def test_gaining_or_losing_audio_is_different(self):
        rows, errors = sound_same.compare(self.old, self.new)
        self.assertEqual(errors, [])
        by_slug = {row['slug']: row for row in rows}
        self.assertEqual(by_slug['silent-to-tone']['status'], 'different')

    def test_missing_folder_is_an_error(self):
        rows, errors = sound_same.compare(self.old, FOLDER / 'absent')
        self.assertEqual(rows, [])
        self.assertEqual(len(errors), 1)

    def test_missing_folder_json_still_prints_report(self):
        result = retry.run(
            ['python3', '-m', 'tools.publishing.sound_same', '--json',
             str(self.old), str(FOLDER / 'absent')],
            capture_output=True, text=True, cwd=Path(__file__).resolve().parents[2])
        self.assertEqual(result.returncode, 2)
        report = json.loads(result.stdout)
        self.assertFalse(report['pass'])
        self.assertEqual(len(report['errors']), 1)

    def test_unreadable_post_is_an_error_not_a_crash(self):
        old, new = FOLDER / 'dir-old', FOLDER / 'dir-new'
        (old / 'posts' / 'odd' / 'post.mp4').mkdir(parents=True)
        put(new, 'odd', self.clip_a)
        rows, errors = sound_same.compare(old, new)
        self.assertEqual(len(errors), 1)
        self.assertEqual(rows[0]['status'], 'error')

    def test_delayed_audio_onset_is_different(self):
        delayed = self.clip_a.parent / 'delayed.mp4'
        retry.run(['ffmpeg', '-v', 'error', '-y', '-i', str(self.clip_a), '-itsoffset', '0.5',
                   '-i', str(self.clip_a), '-map', '0:v', '-map', '1:a', '-c', 'copy', str(delayed)],
                  check=True, capture_output=True)
        old, new = FOLDER / 'delay-old', FOLDER / 'delay-new'
        put(old, 'late', self.clip_a)
        put(new, 'late', delayed)
        rows, errors = sound_same.compare(old, new)
        self.assertEqual(errors, [])
        self.assertEqual(rows[0]['status'], 'different')

    def test_offset_is_measured_from_the_pictures_own_start(self):
        from unittest import mock
        path = Path('post.mp4')
        for origin in (0.0, 10.0):
            starts = {'v:0': origin, 'a:0': origin + 0.5}
            with mock.patch.object(sound_same, 'stream_start', lambda p, select, ffprobe=None: starts[select]):
                self.assertAlmostEqual(sound_same.audio_offset(path), 0.5)
        starts = {'v:0': 1.0, 'a:0': 0.5}
        with mock.patch.object(sound_same, 'stream_start', lambda p, select, ffprobe=None: starts[select]):
            self.assertAlmostEqual(sound_same.audio_offset(path), -0.5)

    def test_pre_picture_audio_is_trimmed_not_clamped(self):
        from array import array
        from unittest import mock
        rate = sound_same.seam_sound_check.SAMPLE_RATE
        ramp = array('f', (i / (4 * rate) for i in range(4 * rate)))
        with mock.patch.object(sound_same, 'decode_raw', return_value=(ramp, ramp)), \
                mock.patch.object(sound_same, 'audio_offset', return_value=-0.5), \
                mock.patch.object(sound_same.seam_sound_check, 'video_length', return_value=2.0):
            left, _ = sound_same.playback_pcm(Path('post.mp4'))
        self.assertEqual(len(left), 2 * rate)
        self.assertEqual(left[0], ramp[rate // 2])

    def test_late_onset_is_leading_silence_inside_the_window(self):
        from array import array
        from unittest import mock
        rate = sound_same.seam_sound_check.SAMPLE_RATE
        tone = array('f', [0.5] * (2 * rate))
        with mock.patch.object(sound_same, 'decode_raw', return_value=(tone, tone)), \
                mock.patch.object(sound_same, 'audio_offset', return_value=0.5), \
                mock.patch.object(sound_same.seam_sound_check, 'video_length', return_value=2.0):
            left, _ = sound_same.playback_pcm(Path('post.mp4'))
        self.assertEqual(len(left), 2 * rate)
        self.assertEqual(left[rate // 2 - 1], 0.0)
        self.assertEqual(left[rate // 2], 0.5)

    def test_onsets_past_the_picture_both_play_silence(self):
        from array import array
        from unittest import mock
        rate = sound_same.seam_sound_check.SAMPLE_RATE
        tone = array('f', [0.5] * rate)
        results = []
        for offset in (3.0, 4.0):
            with mock.patch.object(sound_same, 'decode_raw', return_value=(tone, tone)), \
                    mock.patch.object(sound_same, 'audio_offset', return_value=offset), \
                    mock.patch.object(sound_same.seam_sound_check, 'video_length', return_value=2.0):
                results.append(sound_same.playback_pcm(Path('post.mp4')))
        self.assertEqual(results[0], results[1])

    def test_difference_after_the_picture_ends_is_same(self):
        clips = []
        for name, tail in (('tail-a', 880), ('tail-b', 1320)):
            audio = FOLDER / 'clips' / f'{name}.m4a'
            expr = f'aevalsrc=if(lt(t\\,0.7)\\,sin(2*PI*440*t)\\,sin(2*PI*{tail}*t)):s=48000:d=3'
            retry.run(['ffmpeg', '-v', 'error', '-y', '-f', 'lavfi', '-i', expr, '-c:a', 'aac', str(audio)],
                      check=True, capture_output=True)
            out = FOLDER / 'clips' / f'{name}.mp4'
            retry.run(['ffmpeg', '-v', 'error', '-y', '-i', str(self.clip_a), '-itsoffset', '1.5',
                       '-i', str(audio), '-map', '0:v', '-map', '1:a', '-c', 'copy', '-t', '2', str(out)],
                      check=True, capture_output=True)
            clips.append(out)
        old, new = FOLDER / 'tail-old', FOLDER / 'tail-new'
        put(old, 'tail', clips[0])
        put(new, 'tail', clips[1])
        rows, errors = sound_same.compare(old, new)
        self.assertEqual(errors, [])
        self.assertEqual(rows[0]['status'], 'same')

    def test_undecodable_file_is_an_error(self):
        bad = FOLDER / 'bad-old' / 'posts' / 'broken' / 'post.mp4'
        bad.parent.mkdir(parents=True)
        bad.write_bytes(b'not a video')
        good = FOLDER / 'bad-new' / 'posts' / 'broken' / 'post.mp4'
        put(FOLDER / 'bad-new', 'broken', self.clip_a)
        rows, errors = sound_same.compare(FOLDER / 'bad-old', FOLDER / 'bad-new')
        self.assertTrue(errors)
        self.assertEqual({row['slug']: row['status'] for row in rows}['broken'], 'error')

    def test_json_output(self):
        result = retry.run(
            ['python3', '-m', 'tools.publishing.sound_same', '--json',
             str(self.old), str(self.new)],
            capture_output=True, text=True, cwd=Path(__file__).resolve().parents[2])
        self.assertEqual(result.returncode, 1, result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(report['schema'], 'simvltanea.sound-same/1')
        self.assertFalse(report['pass'])
        self.assertEqual(report['different'], 2)
        self.assertEqual(report['errors'], [])
        statuses = {row['slug']: row['status'] for row in report['posts']}
        self.assertEqual(statuses['same-sound'], 'same')
        self.assertEqual(statuses['diff-sound'], 'different')
        self.assertEqual(statuses['silent-to-tone'], 'different')

    def test_exit_codes(self):
        repo = Path(__file__).resolve().parents[2]
        same_only = FOLDER / 'same-only-old'
        same_only_new = FOLDER / 'same-only-new'
        put(same_only, 'one', self.clip_a)
        put(same_only_new, 'one', self.clip_a_video_only)
        ok = retry.run(
            ['python3', '-m', 'tools.publishing.sound_same', str(same_only), str(same_only_new)],
            capture_output=True, text=True, cwd=repo)
        self.assertEqual(ok.returncode, 0, ok.stderr)
        self.assertIn('1 posts compared, 0 with different sound', ok.stdout)
        bad = retry.run(
            ['python3', '-m', 'tools.publishing.sound_same', str(FOLDER / 'absent'), str(self.new)],
            capture_output=True, text=True, cwd=repo)
        self.assertEqual(bad.returncode, 2)
        self.assertIn('sound_same:', bad.stderr)


if __name__ == '__main__':
    unittest.main()
