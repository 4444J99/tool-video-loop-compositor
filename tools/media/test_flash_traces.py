"""Flash traces: generation from real clips, the file format, the frame lookup and the index round trip.

Fixture clips are made by FFmpeg from lavfi sources: a picture that flashes black and white at 10 Hz and a
steady grey. Their traces must reproduce what plays (full white and black frames on the 10 Hz grid, one
grey throughout), round-trip through the index with every digest checked, and refuse damaged files.
The browser side (the same parse and lookup in browser.safety.js, and the guard deciding from traces as
it does from live reads) is tested in simvltanea.browser.test_browser_safety.
"""
from __future__ import annotations

import hashlib
import json
import shutil
import tempfile
import unittest
from pathlib import Path

from simvltanea import subprocess_retry as retry
from tools.media import flash_traces as ft

FFMPEG = unittest.skipUnless(shutil.which('ffmpeg'), 'FFmpeg prerequisite')


def make_clip(path: Path, source: str, seconds: float = 2, size: str = '64x48', codec: str = 'libx264') -> Path:
    extra = ['-pix_fmt', 'yuv420p'] if codec == 'libx264' else ['-b:v', '1M']
    retry.run(['ffmpeg', '-v', 'error', '-y', '-f', 'lavfi', '-i', f'{source}:s={size}:r=30:d={seconds}'
                    if source.startswith('color') else source, '-t', str(seconds), '-r', '30', '-c:v', codec, *extra,
                    str(path)], check=True, timeout=120)
    return path


# White for 3 frames, black for 3 (10 Hz flashing) at 30 fps.
FLASHING = "nullsrc=s=64x48:r=30:d=2,geq=lum='if(lt(mod(N\\,6)\\,3)\\,255\\,0)':cb=128:cr=128"
STEADY = 'color=c=0x808080'


def mean(pixels: bytes) -> float:
    return sum(pixels) / len(pixels)


class FormatTests(unittest.TestCase):
    def test_sizes_keep_the_aspect_with_the_meters_long_side(self):
        self.assertEqual(ft.trace_size(1920, 1080), (72, 40))
        self.assertEqual(ft.trace_size(1080, 1920), (40, 72))
        self.assertEqual(ft.trace_size(64, 48), (72, 54))
        self.assertEqual(ft.trace_size(4000, 10), (72, 1))
        with self.assertRaises(ft.TraceError):
            ft.trace_size(0, 10)

    def test_a_trace_too_large_to_publish_is_refused(self):
        frame = 72 * 54 * 3
        with self.assertRaises(ft.TraceError):
            ft.pack_trace(72, 54, 30, bytes(frame * (ft.MAX_TRACE_BYTES // frame + 1)))

    def test_the_trace_rate_follows_the_source_cadence(self):
        self.assertEqual([ft.trace_rate(r) for r in (None, 0, 24, 29.97, 30, 59.94, 60, 120, 240)],
                         [30, 30, 30, 30, 30, 60, 60, 120, 120])

    def test_pack_and_parse_round_trip_and_refuse_damage(self):
        pixels = bytes(range(256)) * 9  # 2304 bytes: 4 frames of 16 x 12 x 3
        data = ft.pack_trace(16, 12, 30, pixels)
        self.assertEqual(data[:4], b'SVFT')
        self.assertEqual(len(data), 16 + len(pixels))
        parsed = ft.parse_trace(data)
        self.assertEqual((parsed['width'], parsed['height'], parsed['fps'], parsed['frames']), (16, 12, 30, 4))

        self.assertEqual(ft.frame_pixels(parsed, 3), pixels[3 * 576:])
        for damaged in (data[:-1], data + b'\0', b'XVFT' + data[4:], data[:4] + b'\2' + data[5:], data[:10]):
            with self.assertRaises(ft.TraceError):
                ft.parse_trace(damaged)
        with self.assertRaises(ft.TraceError):
            ft.pack_trace(16, 12, 30, pixels[:-1])

    def test_lookup_holds_each_frame_until_the_next_and_clamps(self):
        trace = {'frames': 60, 'fps': 30}
        self.assertEqual(ft.frame_index(trace, 0), 0)
        self.assertEqual(ft.frame_index(trace, -1), 0)
        self.assertEqual(ft.frame_index(trace, float('nan')), 0)
        self.assertEqual(ft.frame_index(trace, 1 / 30 - 1e-4), 0)
        self.assertEqual(ft.frame_index(trace, 1 / 30), 1)          # exact frame times land on that frame
        self.assertEqual(ft.frame_index(trace, 10 / 30), 10)
        self.assertEqual(ft.frame_index(trace, 1.999), 59)
        self.assertEqual(ft.frame_index(trace, 99), 59)


@FFMPEG
class GenerationTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.folder = Path(self.temporary.name)

    def tearDown(self):
        self.temporary.cleanup()

    def test_a_flashing_clip_traces_to_whole_white_and_black_frames_on_its_grid(self):
        clip = make_clip(self.folder / 'flash.mp4', FLASHING)
        trace = ft.parse_trace(ft.generate_trace(clip, 64, 48))
        self.assertEqual((trace['width'], trace['height'], trace['fps']), (72, 54, 30))
        self.assertEqual(trace['frames'], 60)
        levels = [mean(ft.frame_pixels(trace, index)) for index in range(trace['frames'])]
        for index, level in enumerate(levels):
            expected = 255 if index % 6 < 3 else 0
            self.assertLess(abs(level - expected), 12, (index, level))
        # The lookup at a playback time gives the frame the video shows then.
        self.assertGreater(mean(ft.frame_pixels(trace, ft.frame_index(trace, 0.05))), 240)   # frame 1: white
        self.assertLess(mean(ft.frame_pixels(trace, ft.frame_index(trace, 0.11))), 15)       # frame 3: black

    def test_a_steady_clip_traces_to_one_grey_and_portrait_keeps_its_aspect(self):
        clip = make_clip(self.folder / 'steady.mp4', STEADY, size='48x64')
        trace = ft.parse_trace(ft.generate_trace(clip, 48, 64))
        self.assertEqual((trace['width'], trace['height']), (54, 72))
        levels = {round(mean(ft.frame_pixels(trace, index))) for index in range(trace['frames'])}
        self.assertTrue(all(abs(level - 128) <= 3 for level in levels), levels)

    def test_a_sixty_fps_flashing_clip_keeps_every_frame(self):
        # White for 2 frames, black for 2 (15 Hz at 60 fps): a 30 fps trace would alias it away.
        source = "nullsrc=s=64x48:r=60:d=1,geq=lum='if(lt(mod(N\\,4)\\,2)\\,255\\,0)':cb=128:cr=128"
        clip = self.folder / 'fast.mp4'
        retry.run(['ffmpeg', '-v', 'error', '-y', '-f', 'lavfi', '-i', source, '-r', '60', '-c:v', 'libx264',
                   '-pix_fmt', 'yuv420p', str(clip)], check=True, timeout=120)
        trace = ft.parse_trace(ft.generate_trace(clip, 64, 48))
        self.assertEqual((trace['fps'], trace['frames']), (60, 60))
        levels = [mean(ft.frame_pixels(trace, index)) for index in range(trace['frames'])]
        for index, level in enumerate(levels):
            self.assertLess(abs(level - (255 if index % 4 < 2 else 0)), 20, (index, level))

    def test_fine_detail_survives_the_reduction(self):
        # One-pixel-wide vertical stripes flicker as a pattern: the trace keeps them as a contrasting picture.
        source = "nullsrc=s=72x54:r=30:d=1,geq=lum='if(mod(X\\,2)\\,255\\,0)':cb=128:cr=128"
        clip = self.folder / 'fine.mp4'
        retry.run(['ffmpeg', '-v', 'error', '-y', '-f', 'lavfi', '-i', source, '-c:v', 'libx264', '-crf', '10',
                   '-pix_fmt', 'yuv420p', str(clip)], check=True, timeout=120)
        trace = ft.parse_trace(ft.generate_trace(clip, 72, 54))
        self.assertEqual((trace['width'], trace['height']), (72, 54))
        row = ft.frame_pixels(trace, 0)[:72 * 3:3]
        self.assertGreater(max(row) - min(row), 100)

    def test_a_clip_ffmpeg_cannot_read_is_refused(self):
        broken = self.folder / 'broken.mp4'
        broken.write_bytes(b'not a video')
        with self.assertRaises(ft.TraceError):
            ft.generate_trace(broken, 64, 48)
        with self.assertRaises(ft.TraceError):
            ft.generate_trace(broken, 64, 48, ffmpeg=str(self.folder / 'no-such-ffmpeg'))

    def test_a_manifest_path_that_leaves_the_library_is_refused(self):
        library = self.folder / 'lib'
        library.mkdir()
        (self.folder / 'outside.mp4').write_bytes(b'x')
        for name in ('../outside.mp4', '/etc/hostname', '', None):
            with self.assertRaises(ft.TraceError):
                ft.build_traces(library, clips=[{'file': name, 'width': 64, 'height': 48}])

    def test_ffmpeg_is_limited_to_local_files(self):
        bin_dir = self.folder / 'ffmpeg-bin'
        bin_dir.mkdir()
        fake = bin_dir / 'ffmpeg'
        ffprobe = bin_dir / 'ffprobe'
        record = self.folder / 'args.txt'
        # CFR rates so generate_trace reaches ffmpeg after the fail-closed probe.
        ffprobe.write_text('#!/bin/sh\necho "30/1,30/1"\n')
        ffprobe.chmod(0o755)
        fake.write_text(f"#!/bin/sh\necho \"$@\" > {record}\nexit 1\n")
        fake.chmod(0o755)
        with self.assertRaises(ft.TraceError):
            ft.generate_trace(self.folder / 'a.mp4', 64, 48, ffmpeg=str(fake))
        self.assertIn('-protocol_whitelist file', record.read_text())

    def test_probe_fps_is_limited_to_local_files(self):
        fake = self.folder / 'fake-probe'
        report = self.folder / 'probe-args.txt'
        fake.write_text(f"#!/bin/sh\necho \"$@\" > {report}\nexit 1\n")
        fake.chmod(0o755)
        self.assertIsNone(ft.probe_fps(self.folder / 'a.mp4', ffmpeg=str(fake)))
        self.assertIn('-protocol_whitelist file', report.read_text())

    def test_variable_frame_rate_clips_are_refused(self):
        self.assertEqual(ft._parse_rational('30/1'), 30.0)
        self.assertIsNone(ft._parse_rational('0/0'))
        bin_dir = self.folder / 'bin'
        bin_dir.mkdir()
        ffmpeg = bin_dir / 'ffmpeg'
        ffprobe = bin_dir / 'ffprobe'
        ffmpeg.write_text('#!/bin/sh\nexit 0\n')
        ffmpeg.chmod(0o755)
        # avg 24/1 vs r 60/1 → VFR
        ffprobe.write_text('#!/bin/sh\necho "24/1,60/1"\n')
        ffprobe.chmod(0o755)
        clip = self.folder / 'vfr.mp4'
        clip.write_bytes(b'not-a-real-clip')
        self.assertTrue(ft.is_variable_frame_rate(clip, ffmpeg=str(ffmpeg)))
        with self.assertRaises(ft.TraceError) as raised:
            ft.generate_trace(clip, 64, 48, ffmpeg=str(ffmpeg))
        self.assertIn('variable-frame-rate', str(raised.exception))
        # Matching rates are treated as constant.
        ffprobe.write_text('#!/bin/sh\necho "30/1,30/1"\n')
        self.assertFalse(ft.is_variable_frame_rate(clip, ffmpeg=str(ffmpeg)))

    def test_frame_rate_probe_failure_refuses_a_trusted_trace(self):
        """A silent ffmpeg, a bad ffprobe exit, or unusable rates must not mean constant-rate."""
        bin_dir = self.folder / 'probe-fail'
        bin_dir.mkdir()
        ffmpeg = bin_dir / 'ffmpeg'
        # No sibling ffprobe (imageio-ffmpeg layout): fall back to ffmpeg -i, which says nothing.
        ffmpeg.write_text('#!/bin/sh\nexit 0\n')
        ffmpeg.chmod(0o755)
        clip = self.folder / 'opaque.mp4'
        clip.write_bytes(b'not-a-real-clip')
        with self.assertRaises(ft.TraceError) as missing:
            ft.is_variable_frame_rate(clip, ffmpeg=str(ffmpeg))
        self.assertIn('ffmpeg reported no frame rates', str(missing.exception))
        ffprobe = bin_dir / 'ffprobe'
        ffprobe.write_text('#!/bin/sh\nexit 1\n')
        ffprobe.chmod(0o755)
        with self.assertRaises(ft.TraceError) as failed:
            ft.generate_trace(clip, 64, 48, ffmpeg=str(ffmpeg))
        self.assertIn('ffprobe failed', str(failed.exception))
        ffprobe.write_text('#!/bin/sh\necho "0/0,30/1"\n')
        with self.assertRaises(ft.TraceError) as unusable:
            ft.is_variable_frame_rate(clip, ffmpeg=str(ffmpeg))
        self.assertIn('unusable', str(unusable.exception))

    def test_ffmpeg_only_bundles_use_fps_and_tbr_without_sibling_ffprobe(self):
        """imageio-ffmpeg ships ffmpeg alone; matching fps/tbr still counts as constant-rate."""
        bin_dir = self.folder / 'ffmpeg-only'
        bin_dir.mkdir()
        ffmpeg = bin_dir / 'ffmpeg'
        ffmpeg.write_text(
            '#!/bin/sh\n'
            'echo "Stream #0:0: Video: h264, yuv420p, 64x48, 30 fps, 30 tbr, 90k tbn" >&2\n'
            'exit 1\n'
        )
        ffmpeg.chmod(0o755)
        clip = self.folder / 'cfr.mp4'
        clip.write_bytes(b'not-a-real-clip')
        self.assertIsNone(ft.ffprobe_executable(str(ffmpeg)))
        self.assertFalse(ft.is_variable_frame_rate(clip, ffmpeg=str(ffmpeg)))
        ffmpeg.write_text(
            '#!/bin/sh\n'
            'echo "Stream #0:0: Video: h264, yuv420p, 64x48, 24 fps, 60 tbr, 90k tbn" >&2\n'
            'exit 1\n'
        )
        self.assertTrue(ft.is_variable_frame_rate(clip, ffmpeg=str(ffmpeg)))

    def test_build_traces_skips_variable_frame_rate_clips(self):
        """A VFR neighbour must not abort the batch; only safely-traced clips enter the index."""
        library = self.folder / 'mixed-lib'
        (library / 'clips').mkdir(parents=True)
        cfr = make_clip(library / 'clips' / 'steady.mp4', STEADY, seconds=1)
        vfr = library / 'clips' / 'vfr.mp4'
        vfr.write_bytes(b'not-a-real-clip')
        clips = [
            {'id': 'steady000001', 'file': 'clips/steady.mp4', 'width': 64, 'height': 48},
            {'id': 'vfr0000000001', 'file': 'clips/vfr.mp4', 'width': 64, 'height': 48},
        ]
        (library / 'manifest.json').write_text(json.dumps({'clips': clips}))
        bin_dir = self.folder / 'mixed-bin'
        bin_dir.mkdir()
        ffmpeg = bin_dir / 'ffmpeg'
        ffprobe = bin_dir / 'ffprobe'
        # ffprobe: VFR for the broken file name, CFR otherwise. ffmpeg decodes only real clips.
        ffprobe.write_text(
            '#!/bin/sh\n'
            'case "$*" in *vfr.mp4*) echo "24/1,60/1";; *) echo "30/1,30/1";; esac\n'
        )
        ffprobe.chmod(0o755)
        real = shutil.which('ffmpeg')
        self.assertIsNotNone(real)
        ffmpeg.write_text(
            '#!/bin/sh\n'
            f'exec "{real}" "$@"\n'
        )
        ffmpeg.chmod(0o755)
        index = ft.build_traces(library, clips=clips, ffmpeg=str(ffmpeg), jobs=1)
        steady_digest = hashlib.sha256(cfr.read_bytes()).hexdigest()
        self.assertEqual(set(index['clips']), {steady_digest})
        self.assertNotIn(hashlib.sha256(vfr.read_bytes()).hexdigest(), index['clips'])

    def test_output_past_the_trace_limit_is_stopped_not_buffered(self):
        fake = self.folder / 'endless'
        fake.write_text('#!/bin/sh\nexec yes\n')
        fake.chmod(0o755)
        with self.assertRaises(ft.TraceError) as raised:
            ft._bounded_output([str(fake)], 'endless.mp4')
        self.assertIn('larger than a published file', str(raised.exception))

    def test_a_decoder_that_closes_stdout_then_exits_normally_is_not_killed(self):
        fake = self.folder / 'slow-exit'
        fake.write_text('#!/bin/sh\nhead -c 100 /dev/zero\nexec >&-\nsleep 1\nexit 0\n')
        fake.chmod(0o755)
        self.assertEqual(len(ft._bounded_output([str(fake)], 'slow.mp4')), 100)

    def library(self) -> tuple[Path, list[dict]]:
        library = self.folder / 'library'
        (library / 'clips').mkdir(parents=True)
        clips = []
        for name, source in (('flash', FLASHING), ('steady', STEADY)):
            path = make_clip(library / 'clips' / f'{name}.mp4', source)
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
            clips.append({'id': digest[:12], 'file': f'clips/{name}.mp4', 'width': 64, 'height': 48})
        variant = make_clip(library / 'clips' / 'steady.b.mp4', STEADY, seconds=1)
        clips[1]['variants'] = {'boomerang': {'file': 'clips/steady.b.mp4', 'width': 64, 'height': 48,
                                              'id': hashlib.sha256(variant.read_bytes()).hexdigest()[:12]}}
        (library / 'manifest.json').write_text(json.dumps({'clips': clips}))
        return library, clips

    def test_the_index_round_trips_keyed_by_clip_digest_with_every_trace_checked(self):
        library, clips = self.library()
        index = ft.build_traces(library, jobs=2)
        digests = {hashlib.sha256((library / path).read_bytes()).hexdigest()
                   for path in ('clips/flash.mp4', 'clips/steady.mp4', 'clips/steady.b.mp4')}
        self.assertEqual(set(index['clips']), digests)
        self.assertEqual(index['schema'], 'simvltanea.flash-traces/1')
        self.assertEqual(ft.read_index(library), index)
        ids = {clip['id'] for clip in clips} | {clips[1]['variants']['boomerang']['id']}
        self.assertEqual({digest[:12] for digest in index['clips']}, ids)   # keyed by the clips' own digests
        for digest, entry in index['clips'].items():
            self.assertEqual(entry['file'], f'flash-traces/{digest}.v1.svft')
        # Building again gives the same bytes.
        before = (library / ft.INDEX_NAME).read_bytes()
        self.assertEqual(ft.build_traces(library), index)
        self.assertEqual((library / ft.INDEX_NAME).read_bytes(), before)

    def test_a_damaged_or_misnamed_trace_fails_the_index_check(self):
        library, _ = self.library()
        index = ft.build_traces(library)
        digest, entry = next(iter(index['clips'].items()))
        trace = library / entry['file']
        original = trace.read_bytes()
        trace.write_bytes(original[:-1] + bytes([original[-1] ^ 1]))
        with self.assertRaises(ft.TraceError):
            ft.read_index(library)
        trace.write_bytes(original)
        other = dict(index, clips={('0' * 64): entry})
        (library / ft.INDEX_NAME).write_text(json.dumps(other))
        with self.assertRaises(ft.TraceError):
            ft.read_index(library)

    def test_the_command_line_traces_a_library_folder(self):
        library, _ = self.library()
        self.assertEqual(ft.main([str(library), '--jobs', '1']), 0)
        self.assertEqual(len(ft.read_index(library)['clips']), 3)
        self.assertEqual(ft.main([str(self.folder / 'missing')]), 2)


if __name__ == '__main__':
    unittest.main()
