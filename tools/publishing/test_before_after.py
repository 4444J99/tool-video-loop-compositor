"""Tests for the before/after clip command on generated clips.

Requires FFmpeg; a missing tool fails, nothing skips. Clips are encoded
losslessly so every frame decodes exactly as generated.
"""
from __future__ import annotations

import hashlib
import io
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

import tools.paths  # noqa: F401 - puts src/ on sys.path for a checkout without an install
from PIL import Image, ImageDraw, ImageFont, ImageStat
from simvltanea import subprocess_retry as retry
from tools.publishing import before_after as ba

WIDTH, HEIGHT = 64, 64
FPS = 10
SECONDS = 6
TOTAL_FRAMES = FPS * SECONDS
FONT = ImageFont.load_default()
AUDIO_SECONDS = SECONDS


def colored_frame(index: int, background: tuple[int, int, int]) -> Image.Image:
    """One 64x64 frame of a solid background colour showing its own number."""
    img = Image.new('RGB', (WIDTH, HEIGHT), background)
    draw = ImageDraw.Draw(img)
    text = str(index)
    width = draw.textlength(text, font=FONT)
    ascent, descent = FONT.getmetrics()
    draw.text(((WIDTH - width) / 2, (HEIGHT - ascent - descent) / 2), text, font=FONT,
              fill='black')
    return img


def old_frames() -> list[Image.Image]:
    return [colored_frame(index, (200, 40, 40)) for index in range(TOTAL_FRAMES)]


def new_frames() -> list[Image.Image]:
    return [colored_frame(index, (40, 40, 200)) for index in range(TOTAL_FRAMES)]


def encode_clip(name: str, frames: list[Image.Image], audio: bool = False,
                size: tuple[int, int] = (WIDTH, HEIGHT),
                duration: float = AUDIO_SECONDS, directory: Path | None = None) -> Path:
    """Mux RGB frames into a lossless MP4, with one sine tone when ``audio``.

    ``duration`` seconds of tone is muxed; it should match the clip length so
    ffmpeg's "shortest stream ends" rule does not cut the video short.
    """
    target = (directory or Path(tempfile.gettempdir())) / name
    width, height = size
    raw = b''.join(frame.tobytes() for frame in frames)
    command = ['ffmpeg', '-v', 'error', '-y', '-threads', '2',
               '-f', 'rawvideo', '-pix_fmt', 'rgb24', '-s', f'{width}x{height}',
               '-r', str(FPS), '-i', 'pipe:0']
    if audio:
        command += ['-f', 'lavfi', '-i', f'aevalsrc=sin(440*2*PI*t):d={duration}']
    command += ['-c:v', 'libx264', '-preset', 'veryslow', '-crf', '0', '-pix_fmt', 'yuv444p']
    if audio:
        command += ['-c:a', 'aac', '-b:a', '128k', '-shortest']
    command.append(str(target))
    retry.run(command, input=raw, check=True, capture_output=True)
    return target


def probe_output(path: Path) -> dict:
    """ffprobe stream summary of an output clip."""
    done = retry.run(
        ['ffprobe', '-v', 'error', '-count_frames', '-show_entries',
         'stream=codec_type,width,height,nb_read_frames', '-of', 'json', str(path)],
        check=True, capture_output=True, text=True,
    )
    return json.loads(done.stdout)['streams']


def decode_frames(path: Path, size: tuple[int, int] = (WIDTH, HEIGHT)) -> list[Image.Image]:
    """Decode every frame of an MP4 to RGB images."""
    done = retry.run(
        ['ffmpeg', '-v', 'error', '-nostdin', '-i', str(path), '-fps_mode', 'passthrough',
         '-f', 'rawvideo', '-pix_fmt', 'rgb24', '-'],
        check=True, capture_output=True,
    )
    width, height = size
    stride = width * height * 3
    return [Image.frombytes('RGB', (width, height), done.stdout[offset:offset + stride])
            for offset in range(0, len(done.stdout) - stride + 1, stride)]


def run_cli(*args: object) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = ba.main([str(a) for a in args])
    return code, out.getvalue(), err.getvalue()


class FakeFFmpegTests(unittest.TestCase):
    """The command line handed to ffmpeg: two threads, faststart, old left, new right."""

    def setUp(self):
        self.folder = Path(tempfile.mkdtemp(prefix='before-after-fake-'))
        self.addCleanup(shutil.rmtree, self.folder, True)
        self.old = self.folder / 'old.mp4'
        self.new = self.folder / 'new.mp4'
        self.output = self.folder / 'out.mp4'
        self.args_file = self.folder / 'ffmpeg-args.txt'
        real_ffprobe = shutil.which('ffprobe')
        script = ('#!/usr/bin/env python3\n'
                  'import os, pathlib, subprocess, sys\n'
                  'name = os.path.basename(sys.argv[0])\n'
                  f'REAL_FFPROBE = {str(real_ffprobe)!r}\n'
                  'if name == "ffprobe":\n'
                  '    done = subprocess.run([REAL_FFPROBE] + sys.argv[1:], capture_output=True, text=True)\n'
                  '    sys.stdout.write(done.stdout)\n'
                  '    sys.stderr.write(done.stderr)\n'
                  '    sys.exit(done.returncode)\n'
                  f'pathlib.Path({str(self.args_file)!r}).write_text("\\n".join(sys.argv[1:]))\n'
                  'pathlib.Path(sys.argv[-1]).touch()\n'
                  'sys.exit(0)\n')
        for name in ('ffmpeg', 'ffprobe'):
            fake = self.folder / name
            fake.write_text(script)
            fake.chmod(0o755)
        self.fake = str(fake)
        self.old_path = str(self.old)
        self.new_path = str(self.new)
        self.old = encode_clip(self.old.name, [colored_frame(0, (200, 40, 40))] * TOTAL_FRAMES,
                               audio=False, directory=self.folder)
        self.new = encode_clip(self.new.name, [colored_frame(0, (40, 40, 200))] * TOTAL_FRAMES,
                               audio=False, directory=self.folder)
        self.old_path = str(self.old)
        self.new_path = str(self.new)

    def run_with_fake(self) -> tuple[int, str, str]:
        old_path = os.environ.get('PATH', '')
        os.environ['PATH'] = str(self.folder) + os.pathsep + old_path
        try:
            return run_cli(self.old_path, self.new_path, '--output', str(self.output))
        finally:
            os.environ['PATH'] = old_path

    def captured_args(self) -> list[str]:
        return self.args_file.read_text(encoding='utf-8').splitlines()

    def test_ffmpeg_command(self):
        code, out, err = self.run_with_fake()
        self.assertEqual(code, 0, out + err)
        self.assertTrue(self.output.is_file())
        args = self.captured_args()
        threads = [i for i, a in enumerate(args) if a == '-threads']
        self.assertEqual(len(threads), 3, 'both inputs and the output encoder are limited')
        self.assertTrue(all(args[i + 1] == '2' for i in threads))
        inputs = [i for i, a in enumerate(args) if a == '-i']
        self.assertEqual(threads[0] + 2, inputs[0])
        self.assertEqual(threads[1] + 2, inputs[1])
        self.assertGreater(threads[2], inputs[1])
        self.assertEqual(args[args.index('-filter_complex_threads') + 1], '2')
        self.assertIn('-movflags', args)
        self.assertEqual(args[args.index('-movflags') + 1], '+faststart')
        first_i = args.index('-i')
        second_i = args.index('-i', first_i + 1)
        self.assertEqual(args[first_i + 1], self.old_path)
        self.assertEqual(args[second_i + 1], self.new_path)
        filter_arg = next(a for a in args if a.startswith('[0:v]'))
        self.assertIn('hstack=inputs=2', filter_arg)


class SideBySideTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.folder = Path(tempfile.mkdtemp(prefix='before-after-'))
        cls.addClassCleanup(lambda: __import__('shutil').rmtree(cls.folder, ignore_errors=True))
        cls.old = encode_clip('old.mp4', old_frames(), audio=False, directory=cls.folder)
        cls.new = encode_clip('new.mp4', new_frames(), audio=True, directory=cls.folder)
        cls.decoded_old = decode_frames(cls.old)
        cls.decoded_new = decode_frames(cls.new)
        assert len(cls.decoded_old) == TOTAL_FRAMES
        assert len(cls.decoded_new) == TOTAL_FRAMES

    def run_command(self, *args: object) -> tuple[int, str, str]:
        return run_cli(*args)

    def test_side_by_side_puts_old_left_new_right_with_new_audio(self):
        output = self.folder / 'side-by-side.mp4'
        code, out, err = self.run_command(self.old, self.new, '--output', output)
        self.assertEqual(code, 0, out + err)
        self.assertTrue(output.is_file())
        streams = probe_output(output)
        videos = [stream for stream in streams if stream['codec_type'] == 'video']
        audios = [stream for stream in streams if stream['codec_type'] == 'audio']
        self.assertEqual(len(videos), 1)
        self.assertEqual(len(audios), 1, 'the new file\'s audio is carried across')
        video = videos[0]
        self.assertEqual(int(video['width']) % 2, 0)
        self.assertEqual(int(video['height']) % 2, 0)
        self.assertEqual(int(video['nb_read_frames']), TOTAL_FRAMES)
        # Old (red) on the left half, new (blue) on the right half, frame for frame.
        decoded = decode_frames(output, size=(int(video['width']), int(video['height'])))
        self.assertEqual(len(decoded), TOTAL_FRAMES)
        half = WIDTH
        for index, frame in enumerate(decoded):
            left = ImageStat.Stat(frame.crop((0, 0, half, HEIGHT))).mean
            right = ImageStat.Stat(frame.crop((half, 0, 2 * half, HEIGHT))).mean
            self.assertGreater(left[0] - left[2], 60, f'frame {index} left half is not the old clip')
            self.assertGreater(right[2] - right[0], 60, f'frame {index} right half is not the new clip')

    def test_inputs_with_different_frame_counts_are_refused(self):
        long_new = encode_clip('long-new.mp4', new_frames() + [new_frames()[-1]] * 30, audio=True,
                               duration=9, directory=self.folder)
        output = self.folder / 'refused.mp4'
        code, _, err = self.run_command(self.old, long_new, '--output', output)
        self.assertEqual(code, 1)
        self.assertIn('frame counts differ', err)
        self.assertFalse(output.is_file())

    def test_odd_inputs_give_even_output_dimensions(self):
        odd_old = encode_clip('odd-old.mp4', [colored_frame(0, (200, 40, 40))] * TOTAL_FRAMES,
                              size=(65, 65), directory=self.folder)
        odd_new = encode_clip('odd-new.mp4', [colored_frame(0, (40, 40, 200))] * TOTAL_FRAMES,
                              size=(65, 65), audio=True, directory=self.folder)
        output = self.folder / 'odd.mp4'
        code, out, err = self.run_command(odd_old, odd_new, '--output', output)
        self.assertEqual(code, 0, out + err)
        streams = probe_output(output)
        video = [stream for stream in streams if stream['codec_type'] == 'video'][0]
        self.assertEqual(int(video['width']) % 2, 0)
        self.assertEqual(int(video['height']) % 2, 0)

    def test_missing_input_fails(self):
        code, _, err = self.run_command(self.folder / 'missing-old.mp4', self.new,
                                        '--output', self.folder / 'out.mp4')
        self.assertEqual(code, 2)
        self.assertIn('file not found', err)

    def test_output_matching_an_input_fails(self):
        code, _, err = self.run_command(self.old, self.new, '--output', self.old)
        self.assertEqual(code, 2)
        code, _, err = self.run_command(self.old, self.old, '--output', self.folder / 'out.mp4')
        self.assertEqual(code, 2)

    def test_module_cli_invocation_writes_a_clip(self):
        output = self.folder / 'module.mp4'
        repo_root = Path(__file__).resolve().parents[2]
        done = retry.run(
            [sys.executable, '-m', 'tools.publishing.before_after', str(self.old), str(self.new),
             '--output', str(output)],
            cwd=repo_root, capture_output=True, text=True, check=False,
        )
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertTrue(output.is_file())
        self.assertIn('sha256', done.stdout)


class FallbackCountTests(unittest.TestCase):
    """The decoded-frame fallback streams its count and reports every failure plainly."""

    def setUp(self):
        self.folder = Path(tempfile.mkdtemp(prefix='before-after-fallback-'))
        self.addCleanup(shutil.rmtree, self.folder, True)
        self.clip = self.folder / 'clip.mp4'
        self.clip.write_bytes(b'x')
        self.ffprobe = self.folder / 'ffprobe'
        # ffprobe: size query works, exact frame counting yields nothing.
        self.ffprobe.write_text(
            '#!/bin/sh\n'
            'case "$*" in *nb_read_frames*) echo \'{"streams": [{}]}\';; '
            '*) echo \'{"streams": [{"width": 4, "height": 2}]}\';; esac\n')
        self.ffprobe.chmod(0o755)

    def fake_ffmpeg(self, body: str) -> str:
        path = self.folder / 'ffmpeg'
        path.write_text('#!/bin/sh\n' + body)
        path.chmod(0o755)
        return str(path)

    def test_fallback_counts_frames_from_the_stream(self):
        ffmpeg = self.fake_ffmpeg('head -c 72 /dev/zero\n')  # 3 frames of 4x2 rgb24
        self.assertEqual(ba.frame_count(self.clip, ffmpeg, str(self.ffprobe)), 3)

    def test_fallback_failure_keeps_the_decoder_message(self):
        ffmpeg = self.fake_ffmpeg('echo decoder exploded >&2\nexit 3\n')
        with self.assertRaises(RuntimeError) as caught:
            ba.frame_count(self.clip, ffmpeg, str(self.ffprobe))
        self.assertIn('decoder exploded', str(caught.exception))
        self.assertIn('exit 3', str(caught.exception))

    def test_fallback_deadline_is_enforced_during_a_stalled_read(self):
        ffmpeg = self.fake_ffmpeg('sleep 5\n')
        with mock.patch.object(ba, 'FFMPEG_TIMEOUT', 0.3):
            with self.assertRaises(subprocess.TimeoutExpired):
                ba.frame_count(self.clip, ffmpeg, str(self.ffprobe))

    def test_encoding_timeout_is_reported_and_keeps_an_existing_output(self):
        self.old = self.folder / 'old.mp4'
        self.new = self.folder / 'new.mp4'
        self.old.write_bytes(b'x')
        self.new.write_bytes(b'x')
        output = self.folder / 'out.mp4'
        output.write_bytes(b'partial')
        with mock.patch.object(ba, 'frame_count', return_value=1), \
                mock.patch.object(ba, 'build_command', return_value=['ffmpeg']), \
                mock.patch.object(ba, 'tool', return_value='ffmpeg'), \
                mock.patch.object(ba.subprocess, 'run',
                                  side_effect=subprocess.TimeoutExpired(['ffmpeg'], 300)):
            err = io.StringIO()
            with redirect_stderr(err):
                code = ba.run(self.old, self.new, output)
        self.assertEqual(code, 1)
        self.assertIn('timed out', err.getvalue())
        self.assertEqual(output.read_bytes(), b'partial')
        self.assertEqual(sorted(p.name for p in self.folder.glob('.before-after-*')), [])

    def test_report_describes_own_clip_when_another_run_publishes_after_us(self):
        old = self.folder / 'old.mp4'
        new = self.folder / 'new.mp4'
        old.write_bytes(b'x')
        new.write_bytes(b'x')
        output = self.folder / 'out.mp4'
        real_replace = os.replace

        def encode(command, **kwargs):
            Path(command[-1]).write_bytes(b'our clip')
            return subprocess.CompletedProcess(command, 0, '', '')

        def replace_then_lose_the_race(source, target):
            real_replace(source, target)
            Path(target).write_bytes(b'the other run published this')

        with mock.patch.object(ba, 'frame_count', return_value=1), \
                mock.patch.object(ba, 'build_command',
                                  side_effect=lambda o, n, temp, ffmpeg: [ffmpeg, str(temp)]), \
                mock.patch.object(ba, 'tool', return_value='ffmpeg'), \
                mock.patch.object(ba.subprocess, 'run', side_effect=encode), \
                mock.patch.object(ba.os, 'replace', side_effect=replace_then_lose_the_race):
            out = io.StringIO()
            with redirect_stdout(out):
                code = ba.run(old, new, output)
        self.assertEqual(code, 0)
        digest = hashlib.sha256(b'our clip').hexdigest()[:16]
        self.assertEqual(out.getvalue(), f'{output}  8 bytes  sha256 {digest}\n')


if __name__ == '__main__':
    unittest.main()
