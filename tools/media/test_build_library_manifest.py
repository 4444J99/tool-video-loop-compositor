"""The manifest builder turns a folder of tiny generated clips into a library the Studio can play.

Checks: every manifest fact, content ids that survive renames, byte-identical output for the same input,
incremental runs that only process new or changed clips, pruning, refusals, and staging beside the Studio.
"""
from __future__ import annotations

import contextlib
import hashlib
import io
import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from simvltanea import subprocess_retry as retry
from simvltanea.browser.browser_studio import stage_studio
from tools.media import build_boomerangs, build_library_manifest as builder
from tools.publishing.stage_library_site import LibrarySiteError, check_library, stage_library_site

FFMPEG = unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'), 'FFmpeg prerequisite')


def make_clip(path: Path, *, size='96x64', seconds='1.0', tone=None, pattern='testsrc2') -> Path:
    """A tiny synthetic clip; ``tone`` (Hz) adds a sine soundtrack."""
    args = ['ffmpeg', '-v', 'error', '-y', '-f', 'lavfi', '-i', f'{pattern}=size={size}:rate=24:duration={seconds}']
    if tone:
        args += ['-f', 'lavfi', '-i', f'sine=frequency={tone}:sample_rate=48000:duration={seconds}', '-shortest']
    args += ['-c:v', 'libx264', '-preset', 'ultrafast', '-pix_fmt', 'yuv420p']
    if tone:
        args += ['-c:a', 'aac']
    retry.run([*args, str(path)], check=True, capture_output=True, timeout=120)
    return path


def tree_bytes(root: Path) -> dict[str, bytes]:
    return {path.relative_to(root).as_posix(): path.read_bytes() for path in sorted(root.rglob('*')) if path.is_file()}


@FFMPEG
class BuildLibraryManifestTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.clips = Path(tempfile.mkdtemp(prefix='manifest-builder-clips-'))
        make_clip(cls.clips / 'sound.mp4', tone=440)
        make_clip(cls.clips / 'tall.mov', size='64x112', seconds='1.5', pattern='testsrc')
        make_clip(cls.clips / 'other.m4v', size='80x80', seconds='0.75', pattern='smptebars', tone=880)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.clips, ignore_errors=True)

    def setUp(self):
        self.temp = Path(tempfile.mkdtemp(prefix='manifest-builder-'))
        self.addCleanup(shutil.rmtree, self.temp, True)
        self.source = self.temp / 'folder'
        self.source.mkdir()
        self.out = self.temp / 'library'

    def add(self, name: str, new_name: str | None = None) -> Path:
        return Path(shutil.copy2(self.clips / name, self.source / (new_name or name)))

    def build(self, **options) -> dict:
        options.setdefault('out', self.out)
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            code = builder.main([str(self.source), '--out', str(options.pop('out')),
                                 *[str(item) for item in options.pop('extra', [])]])
        self.assertEqual(code, 0)
        return json.loads(stdout.getvalue())

    def manifest(self, out: Path | None = None) -> dict:
        return json.loads(((out or self.out) / 'manifest.json').read_text(encoding='utf-8'))

    def test_manifest_holds_every_fact_the_studio_reads(self):
        for name in ('sound.mp4', 'tall.mov', 'other.m4v'):
            self.add(name)
        (self.source / 'notes.txt').write_text('not a clip', encoding='utf-8')
        (self.source / '.hidden.mp4').write_bytes(b'')
        report = self.build()
        self.assertEqual((report['scanned'], report['encoded'], report['failed'], report['in_manifest']), (3, 3, 0, 3))
        document = self.manifest()
        self.assertEqual(document['schema'], 'simvltanea.public-demo/1')
        clips = document['clips']
        self.assertEqual([clip['id'] for clip in clips], sorted(clip['id'] for clip in clips))
        self.assertEqual(check_library(self.out), clips)
        by_shape = {(clip['width'], clip['height']): clip for clip in clips}
        self.assertEqual(set(by_shape), {(96, 64), (64, 112), (80, 80)})
        for clip in clips:
            data = (self.out / clip['file']).read_bytes()
            self.assertEqual(clip['file'], f"clips/{clip['id']}.mp4")
            self.assertEqual(hashlib.sha256(data).hexdigest()[:12], clip['id'])
            self.assertEqual(clip['bytes'], len(data))
            self.assertEqual(clip['envelope_hz'], 10)
            self.assertEqual(len(clip['rms_envelope']), -(-round(clip['duration_seconds'] * 10, 6) // 1))
            self.assertEqual(clip['thumbnail'], f"thumbs/{clip['id']}.jpg")
            thumb = (self.out / clip['thumbnail']).read_bytes()
            self.assertTrue(thumb.startswith(b'\xff\xd8\xff'))
            self.assertNotIn(b'Exif', thumb)
            self.assertEqual(clip['tags'], {'keywords': [], 'mood': [], 'shot': None, 'palette': []})
            for leak in ('sound', 'tall', 'other', str(self.source)):
                self.assertNotIn(leak, json.dumps(clip))
        loud, tall, square = by_shape[(96, 64)], by_shape[(64, 112)], by_shape[(80, 80)]
        self.assertEqual((loud['orientation'], tall['orientation'], square['orientation']),
                         ('landscape', 'portrait', 'landscape'))
        self.assertAlmostEqual(loud['duration_seconds'], 1.0, delta=0.05)
        self.assertAlmostEqual(tall['duration_seconds'], 1.5, delta=0.05)
        self.assertTrue(loud['has_audio'])
        self.assertTrue(-40 < loud['lufs_integrated'] < -5)
        self.assertTrue(-30 < loud['peak_dbfs'] <= 0)
        self.assertTrue(all(0.01 < value <= 1 for value in loud['rms_envelope'][:-1]))
        self.assertEqual((tall['has_audio'], tall['lufs_integrated'], tall['peak_dbfs']), (False, None, None))
        self.assertEqual(set(tall['rms_envelope']), {0.0})
        self.assertTrue(square['has_audio'])

    def test_same_input_gives_the_same_bytes(self):
        for name in ('sound.mp4', 'tall.mov'):
            self.add(name)
        self.build()
        second = self.temp / 'again'
        self.build(out=second, extra=['--cache', self.temp / 'other-cache.json'])
        self.assertEqual(tree_bytes(self.out), tree_bytes(second))
        self.assertEqual(len(tree_bytes(self.out)), 5)
        cache = (self.temp / 'library.cache.json').read_bytes()
        self.build()
        self.assertEqual((self.temp / 'library.cache.json').read_bytes(), cache)

    def test_second_run_processes_only_new_or_changed_clips(self):
        self.add('sound.mp4')
        self.add('tall.mov')
        self.build()
        before = tree_bytes(self.out)
        with mock.patch.object(builder, 'build_clip', side_effect=AssertionError('encoded again')):
            report = self.build()
        self.assertEqual((report['hashed'], report['encoded'], report['reused'], report['to_encode']), (0, 0, 2, 0))
        self.assertEqual(tree_bytes(self.out), before)
        self.add('other.m4v')
        calls = []
        original = builder.build_clip
        with mock.patch.object(builder, 'build_clip', side_effect=lambda *a: calls.append(a[0].name) or original(*a)):
            report = self.build()
        self.assertEqual(calls, ['other.m4v'])
        self.assertEqual((report['hashed'], report['encoded'], report['reused'], report['in_manifest']), (1, 1, 2, 3))

    def test_ids_survive_renames_and_moves_without_reencoding(self):
        self.add('sound.mp4')
        self.build()
        first = self.manifest()
        os.replace(self.source / 'sound.mp4', self.source / 'Renamed Clip.MP4')
        with mock.patch.object(builder, 'build_clip', side_effect=AssertionError('encoded again')):
            report = self.build()
        self.assertEqual((report['hashed'], report['encoded'], report['reused']), (1, 0, 1))
        self.assertEqual(self.manifest(), first)
        (self.source / 'nested').mkdir()
        os.replace(self.source / 'Renamed Clip.MP4', self.source / 'nested' / 'moved.mp4')
        with mock.patch.object(builder, 'build_clip', side_effect=AssertionError('encoded again')):
            report = self.build(extra=['--recursive'])
        self.assertEqual(report['encoded'], 0)
        self.assertEqual(self.manifest(), first)

    def test_changed_and_removed_clips_leave_the_library(self):
        self.add('sound.mp4', 'clip.mp4')
        self.add('tall.mov')
        self.build()
        old = {clip['id'] for clip in self.manifest()['clips']}
        self.add('other.m4v', 'clip.mp4')  # same name, new content
        (self.source / 'tall.mov').unlink()
        report = self.build()
        self.assertEqual((report['encoded'], report['in_manifest'], report['removed']), (1, 1, 4))
        [clip] = self.manifest()['clips']
        self.assertNotIn(clip['id'], old)
        self.assertEqual(sorted(path.name for path in (self.out / 'clips').iterdir()), [f"{clip['id']}.mp4"])
        self.assertEqual(sorted(path.name for path in (self.out / 'thumbs').iterdir()), [f"{clip['id']}.jpg"])
        cache = json.loads((self.temp / 'library.cache.json').read_text(encoding='utf-8'))
        self.assertEqual(list(cache['files']), ['clip.mp4'])
        self.assertEqual(len(cache['sources']), 1)

    def test_identical_files_are_one_clip(self):
        self.add('sound.mp4')
        self.add('sound.mp4', 'copy.mp4')
        report = self.build()
        self.assertEqual((report['duplicates'], report['encoded'], report['in_manifest']), (1, 1, 1))

    def test_a_missing_output_is_rebuilt(self):
        self.add('sound.mp4')
        self.build()
        [clip] = self.manifest()['clips']
        (self.out / clip['thumbnail']).unlink()
        report = self.build()
        self.assertEqual((report['encoded'], report['reused']), (1, 0))
        self.assertTrue((self.out / clip['thumbnail']).is_file())

    def test_unusable_files_are_reported_once_and_not_retried(self):
        self.add('sound.mp4')
        (self.source / 'broken.mp4').write_bytes(b'not a video at all')
        report = self.build()
        self.assertEqual((report['failed'], report['in_manifest'], report['failed_files']), (1, 1, ['broken.mp4']))
        self.assertEqual(report['failed_by_reason'], {'unreadable_media': 1})
        with mock.patch.object(builder, 'build_clip', side_effect=AssertionError('retried')):
            report = self.build()
        self.assertEqual((report['failed'], report['hashed'], report['failed_files']), (1, 0, ['broken.mp4']))

    def test_mute_proxies_carry_no_sound(self):
        self.add('sound.mp4')
        self.build(extra=['--audio', 'mute'])
        [clip] = self.manifest()['clips']
        self.assertEqual((clip['has_audio'], clip['lufs_integrated'], clip['peak_dbfs']), (False, None, None))

    def test_dry_run_writes_nothing(self):
        self.add('sound.mp4')
        report = self.build(extra=['--dry-run'])
        self.assertEqual((report['dry_run'], report['to_encode']), (True, 1))
        self.assertFalse(self.out.exists())
        self.assertFalse((self.temp / 'library.cache.json').exists())

    def test_refuses_outputs_it_must_not_touch(self):
        self.add('sound.mp4')
        foreign = self.temp / 'foreign'
        foreign.mkdir()
        (foreign / 'keep.txt').write_text('mine', encoding='utf-8')
        cases = [[str(self.source), '--out', str(self.source)],
                 [str(self.source), '--out', str(self.temp)],
                 [str(self.source), '--out', str(foreign)],
                 [str(self.source), '--out', str(self.out), '--cache', str(self.out / 'cache.json')],
                 [str(self.temp / 'absent'), '--out', str(self.out)]]
        for argv in cases:
            stderr = io.StringIO()
            with self.subTest(argv=argv), contextlib.redirect_stderr(stderr):
                self.assertEqual(builder.main(argv), 2)
                self.assertIn('refused', stderr.getvalue())
        self.assertEqual((foreign / 'keep.txt').read_text(encoding='utf-8'), 'mine')
        self.assertFalse(self.out.exists())

    def test_stat_records_do_not_carry_over_to_another_folder(self):
        first = self.add('sound.mp4', 'clip.mp4')
        self.build()
        other = self.temp / 'other-folder'
        other.mkdir()
        twin = Path(shutil.copy(self.clips / 'tall.mov', other / 'clip.mp4'))
        # Same name, size and time as the first folder's file, different content.
        with open(twin, 'r+b') as handle:
            handle.truncate(first.stat().st_size)
        stamp = first.stat()
        os.utime(twin, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            self.assertEqual(builder.main([str(other), '--out', str(self.out)]), 0)
        report = json.loads(stdout.getvalue())
        self.assertEqual((report['hashed'], report['reused']), (1, 0))
        self.assertNotEqual(report['encoded'] + report['failed'], 0)

    def test_linked_asset_folders_are_refused_before_anything_is_deleted(self):
        self.add('sound.mp4')
        self.build()
        outside = self.temp / 'outside'
        outside.mkdir()
        victim = outside / '0123456789ab.mp4'
        victim.write_bytes(b'keep me')
        shutil.rmtree(self.out / 'clips')
        (self.out / 'clips').symlink_to(outside, target_is_directory=True)
        (self.source / 'sound.mp4').unlink()
        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr):
            self.assertEqual(builder.main([str(self.source), '--out', str(self.out)]), 2)
        self.assertIn('real directory', stderr.getvalue())
        self.assertEqual(victim.read_bytes(), b'keep me')

    def test_an_emptied_library_can_be_built_again(self):
        self.add('sound.mp4')
        self.build()
        (self.source / 'sound.mp4').unlink()
        report = self.build()
        self.assertEqual((report['in_manifest'], report['removed']), (0, 2))
        self.assertEqual(list(self.out.iterdir()), [])
        self.add('tall.mov')
        report = self.build()
        self.assertEqual((report['encoded'], report['in_manifest']), (1, 1))
        (self.out / 'manifest.json').unlink()  # an interrupted build: only builder-named files remain
        self.assertEqual(self.build()['in_manifest'], 1)
        (self.out / 'manifest.json').unlink()
        (self.out / 'clips' / 'mine.mp4').write_bytes(b'not ours')
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(builder.main([str(self.source), '--out', str(self.out)]), 2)

    def test_a_damaged_proxy_is_rebuilt(self):
        self.add('sound.mp4')
        self.build()
        [clip] = self.manifest()['clips']
        good = (self.out / clip['file']).read_bytes()
        (self.out / clip['file']).write_bytes(good[:len(good) // 2])
        report = self.build()
        self.assertEqual((report['encoded'], report['reused']), (1, 0))
        self.assertEqual((self.out / clip['file']).read_bytes(), good)

    def test_a_damaged_thumbnail_is_rebuilt(self):
        self.add('sound.mp4')
        self.build()
        [clip] = self.manifest()['clips']
        good = (self.out / clip['thumbnail']).read_bytes()
        (self.out / clip['thumbnail']).write_bytes(good[:len(good) // 2])
        report = self.build()
        self.assertEqual((report['encoded'], report['reused']), (1, 0))
        self.assertEqual((self.out / clip['thumbnail']).read_bytes(), good)

    def test_a_changed_cached_thumbnail_is_rebuilt_even_when_it_is_still_a_jpeg(self):
        self.add('sound.mp4')
        self.build()
        [clip] = self.manifest()['clips']
        thumb = self.out / clip['thumbnail']
        good = thumb.read_bytes()
        # Still a whole, plain JPEG (a comment segment after the start marker), but not the bytes written.
        changed = good[:2] + b'\xff\xfe\x00\x08edited' + good[2:]
        self.assertTrue(builder.thumbnail_ok(changed))
        thumb.write_bytes(changed)
        report = self.build()
        self.assertEqual((report['encoded'], report['reused']), (1, 0))
        self.assertEqual(thumb.read_bytes(), good)
        self.assertEqual(self.build()['reused'], 1)  # once rewritten, the recorded digest matches again

    def test_a_reused_clip_keeps_its_thumbnail_digest_in_the_manifest(self):
        self.add('sound.mp4')
        self.build()
        [first] = self.manifest()['clips']
        cache_path = self.temp / 'library.cache.json'
        cache = json.loads(cache_path.read_text(encoding='utf-8'))
        for record in cache['sources'].values():
            del record['clip']['thumbnail_sha256']  # a cache written before the manifest carried the digest
        cache_path.write_text(json.dumps(cache), encoding='utf-8')
        report = self.build()
        self.assertEqual((report['encoded'], report['reused']), (0, 1))
        [clip] = self.manifest()['clips']
        self.assertEqual(clip['thumbnail_sha256'], first['thumbnail_sha256'])

    def test_a_cache_record_without_a_thumbnail_digest_is_redone(self):
        self.add('sound.mp4')
        self.build()
        cache_path = self.temp / 'library.cache.json'
        cache = json.loads(cache_path.read_text(encoding='utf-8'))
        for record in cache['sources'].values():
            del record['thumbnail_sha256']
        cache_path.write_text(json.dumps(cache), encoding='utf-8')
        report = self.build()
        self.assertEqual((report['encoded'], report['reused']), (1, 0))

    def test_the_tool_fingerprint_covers_the_whole_ffmpeg_build(self):
        def version(configuration: str):
            output = ('ffmpeg version 7.1 Copyright (c) 2000-2024 the FFmpeg developers\n'
                      f'configuration: {configuration}\nlibavcodec     61. 19.100 / 61. 19.100\n')
            return mock.Mock(stdout=output, returncode=0)

        with mock.patch.object(builder.subprocess, 'run', return_value=version('--enable-libx264')):
            first = builder.tool_fingerprint()
        with mock.patch.object(builder.subprocess, 'run', return_value=version('--enable-libx264 --enable-gpl')):
            second = builder.tool_fingerprint()
        with mock.patch.object(builder.subprocess, 'run', return_value=version('--enable-libx264')):
            again = builder.tool_fingerprint()
        self.assertIn('ffmpeg version 7.1', first)
        self.assertNotEqual(first, second)  # same first line, other configure flags: other outputs
        self.assertEqual(first, again)
        with mock.patch.object(builder.subprocess, 'run', side_effect=OSError):
            self.assertTrue(builder.tool_fingerprint().endswith('ffmpeg unknown'))

    def test_another_ffmpeg_build_redoes_cached_results(self):
        self.add('sound.mp4')
        self.build()
        with mock.patch.object(builder, 'tool_fingerprint', return_value='pipeline 1; another build'):
            report = self.build()
        self.assertEqual((report['encoded'], report['reused']), (1, 0))

    def test_a_foreign_manifest_or_asset_is_refused_before_anything_changes(self):
        self.add('sound.mp4')
        self.out.mkdir()
        (self.out / 'manifest.json').write_text('{"mine": true}', encoding='utf-8')
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(builder.main([str(self.source), '--out', str(self.out)]), 2)
        self.build(out=self.temp / 'real', extra=['--cache', self.temp / 'real.json'])
        shutil.rmtree(self.out)
        shutil.copytree(self.temp / 'real', self.out)
        (self.out / 'clips' / 'original.mp4').write_bytes(b'mine')
        before = tree_bytes(self.out)
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(builder.main([str(self.source), '--out', str(self.out)]), 2)
        self.assertEqual(tree_bytes(self.out), before)

    def test_a_cache_path_never_overwrites_a_clip_or_a_foreign_file(self):
        clip = self.add('sound.mp4')
        before = clip.read_bytes()
        notes = self.temp / 'notes.json'
        notes.write_text('{"mine": true}', encoding='utf-8')
        for cache in (clip, notes, self.temp / 'new.mov'):
            with self.subTest(cache=cache.name), contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(builder.main([str(self.source), '--out', str(self.out), '--cache', str(cache)]), 2)
        self.assertEqual(clip.read_bytes(), before)
        self.assertEqual(notes.read_text(encoding='utf-8'), '{"mine": true}')
        self.assertFalse(self.out.exists())

    @unittest.skipIf(os.name == 'nt' or os.geteuid() == 0, 'permission bits do not bind this user')
    def test_an_unreadable_subfolder_stops_the_run_before_anything_changes(self):
        nested = self.source / 'nested'
        nested.mkdir()
        shutil.copy2(self.clips / 'sound.mp4', nested / 'sound.mp4')
        self.build(extra=['--recursive'])
        before = tree_bytes(self.out)
        nested.chmod(0)
        self.addCleanup(nested.chmod, 0o755)
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(builder.main([str(self.source), '--out', str(self.out), '--recursive']), 5)
        self.assertEqual(tree_bytes(self.out), before)

    def test_a_walk_error_propagates(self):
        def failing_walk(top, onerror=None, **_):
            onerror(PermissionError(13, 'denied'))
            return iter(())
        self.add('sound.mp4')
        with mock.patch.object(builder.os, 'walk', failing_walk), self.assertRaises(PermissionError):
            builder.scan(self.source, recursive=True)

    def test_output_inside_the_source_folder_is_not_scanned(self):
        self.add('sound.mp4')
        inside = self.source / 'library'
        report = self.build(out=inside, extra=['--recursive', '--cache', self.temp / 'cache.json'])
        self.assertEqual(report['scanned'], 1)
        report = self.build(out=inside, extra=['--recursive', '--cache', self.temp / 'cache.json'])
        self.assertEqual((report['scanned'], report['encoded']), (1, 0))

    def test_library_stages_beside_the_studio_with_its_thumbnails(self):
        self.add('sound.mp4')
        self.add('tall.mov')
        self.build()
        studio, site = self.temp / 'studio', self.temp / 'site'
        stage_studio(studio)
        self.assertEqual(stage_library_site(studio, self.out, site), 2)
        self.assertEqual(tree_bytes(site / 'library'), tree_bytes(self.out))
        extra = self.out / 'thumbs' / 'aaaaaaaaaaaa.jpg'
        extra.write_bytes(b'\xff\xd8\xff')
        with self.assertRaisesRegex(LibrarySiteError, 'thumbs/ holds 1 files'):
            check_library(self.out)
        extra.unlink()
        [first, *_] = self.manifest()['clips']
        thumb = self.out / first['thumbnail']
        good = thumb.read_bytes()
        thumb.write_bytes(good[:len(good) // 2])  # starts like a JPEG but is cut short
        with self.assertRaisesRegex(LibrarySiteError, 'no JPEG end marker'):
            check_library(self.out)
        thumb.write_bytes(b'\xff\xd8\xff' + bytes(64) + b'\xff\xd9')  # both markers, nothing decodable
        with self.assertRaisesRegex(LibrarySiteError, 'malformed JPEG segment'):
            check_library(self.out)
        thumb.write_bytes(good)
        document = self.manifest()
        document['clips'][0]['thumbnail'] = 'thumbs/elsewhere.jpg'
        (self.out / 'manifest.json').write_text(json.dumps(document), encoding='utf-8')
        with self.assertRaisesRegex(LibrarySiteError, 'thumbnail must be thumbs/<id>.jpg'):
            check_library(self.out)
        document['clips'][0]['thumbnail'] = None  # an explicit null is refused, never a crash
        (self.out / 'manifest.json').write_text(json.dumps(document), encoding='utf-8')
        with self.assertRaisesRegex(LibrarySiteError, 'thumbnail must be thumbs/<id>.jpg'):
            check_library(self.out)

    def test_boomerang_variants_keep_the_thumbnails(self):
        self.add('sound.mp4')
        self.build()
        loops = self.temp / 'loops'
        with contextlib.redirect_stdout(io.StringIO()):
            document = build_boomerangs.build_library(self.out, loops)
        [clip] = document['clips']
        self.assertEqual(clip['thumbnail'], self.manifest()['clips'][0]['thumbnail'])
        self.assertEqual((loops / clip['thumbnail']).read_bytes(), (self.out / clip['thumbnail']).read_bytes())
        self.assertEqual(check_library(loops), document['clips'])


if __name__ == '__main__':
    unittest.main()
