"""Tests for import_photos_visuals metadata stripping and motion clip generation (#154)."""
from __future__ import annotations

import argparse
import importlib.util
import json
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from simvltanea import subprocess_retry as retry
from tools.media import import_photos_visuals

HAS_PIL = importlib.util.find_spec("PIL") is not None
NEEDS_FFMPEG = unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg prerequisite")
NEEDS_SIPS = unittest.skipUnless(shutil.which("sips") and HAS_PIL, "sips and PIL prerequisite (macOS only)")


class BuildMotionCommandTests(unittest.TestCase):
    def test_command_contains_metadata_and_chapter_stripping_flags(self):
        args = argparse.Namespace(width=720, height=1280, fps=12, preset="veryfast", crf=38)
        cmd = import_photos_visuals.build_motion_command(
            Path("source.jpg"), Path("dest.mp4"), duration=3.2, mode="alternate", args=args
        )
        self.assertIn("-map_metadata", cmd)
        self.assertEqual(cmd[cmd.index("-map_metadata") + 1], "-1")
        self.assertIn("-map_chapters", cmd)
        self.assertEqual(cmd[cmd.index("-map_chapters") + 1], "-1")
        self.assertIn("-sn", cmd)
        self.assertIn("-dn", cmd)


class ConvertWithSipsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def test_missing_sips_returns_false(self):
        with mock.patch("shutil.which", return_value=None):
            self.assertFalse(
                import_photos_visuals.convert_with_sips(
                    self.tmp / "in.jpg", self.tmp / "out.jpg", dry_run=False
                )
            )

    def test_dry_run_returns_true_without_running(self):
        with mock.patch("shutil.which", return_value="/usr/bin/sips"), \
             mock.patch("builtins.print") as mock_print:
            result = import_photos_visuals.convert_with_sips(
                self.tmp / "in.jpg", self.tmp / "out.jpg", dry_run=True
            )
            self.assertTrue(result)
            self.assertFalse((self.tmp / "out.jpg").exists())
            printed = " ".join(call[0][0] for call in mock_print.call_args_list)
            self.assertIn("sips", printed)
            self.assertIn("-map_metadata -1", printed)

    @NEEDS_SIPS
    @NEEDS_FFMPEG
    def test_convert_with_sips_strips_exif_and_gps_from_output(self):
        from PIL import Image

        exif = Image.Exif()
        exif[270] = "GPS test description"
        exif[271] = "Apple"
        exif[272] = "iPhone"
        src = self.tmp / "input_tagged.jpg"
        dst = self.tmp / "output_stripped.jpg"
        img = Image.new("RGB", (320, 240), (50, 100, 150))
        img.save(src, exif=exif)

        with mock.patch("builtins.print"):
            ok = import_photos_visuals.convert_with_sips(src, dst, dry_run=False)
        self.assertTrue(ok)
        self.assertTrue(dst.exists())

        # Verify EXIF is completely stripped in the converted output
        with Image.open(dst) as converted_img:
            self.assertFalse(converted_img.getexif())

        # Clean up check: verify no temporary .part or .stripped files remain
        self.assertFalse(dst.with_name(dst.name + ".part.jpg").exists())
        self.assertFalse(dst.with_name(dst.name + ".stripped.jpg").exists())

    @NEEDS_FFMPEG
    def test_failure_cleans_up_temporary_files(self):
        nonexistent = self.tmp / "does_not_exist.jpg"
        dst = self.tmp / "out.jpg"
        with mock.patch("builtins.print"):
            ok = import_photos_visuals.convert_with_sips(nonexistent, dst, dry_run=False)
        self.assertFalse(ok)
        self.assertFalse(dst.exists())
        self.assertFalse(dst.with_name(dst.name + ".part.jpg").exists())
        self.assertFalse(dst.with_name(dst.name + ".stripped.jpg").exists())


class RenderMotionClipTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)

    @NEEDS_FFMPEG
    def test_render_motion_clip_generates_stripped_mp4(self):
        from PIL import Image

        src = self.tmp / "still.jpg"
        dst = self.tmp / "motion.mp4"
        Image.new("RGB", (64, 48), (10, 20, 30)).save(src)
        args = argparse.Namespace(width=64, height=48, fps=15, preset="ultrafast", crf=38)

        with mock.patch("builtins.print"):
            import_photos_visuals.render_motion_clip(
                src, dst, duration=0.5, mode="zoom-in", args=args, dry_run=False
            )
        self.assertTrue(dst.exists())

        probe = retry.run(
            ["ffprobe", "-v", "error", "-show_entries", "format_tags:stream_tags", "-of", "json", str(dst)],
            check=True,
            capture_output=True,
            text=True,
        )
        data = json.loads(probe.stdout)
        tags = dict(data.get("format", {}).get("tags", {}))
        for s in data.get("streams", []):
            tags.update(s.get("tags", {}))
        for leaky in ("location", "creation_time", "make", "model", "com.apple"):
            self.assertFalse(any(leaky in k.lower() for k in tags), f"Leaked {leaky} in {tags}")

    @NEEDS_SIPS
    @NEEDS_FFMPEG
    def test_render_motion_clip_fallback_to_sips_on_ffmpeg_initial_failure(self):
        from PIL import Image

        exif = Image.Exif()
        exif[271] = "Apple"
        src = self.tmp / "still_with_exif.jpg"
        dst = self.tmp / "motion_fallback.mp4"
        Image.new("RGB", (64, 48), (10, 20, 30)).save(src, exif=exif)
        args = argparse.Namespace(width=64, height=48, fps=15, preset="ultrafast", crf=38)

        call_count = 0

        def mock_run(command, *run_args, **run_kwargs):
            nonlocal call_count
            call_count += 1
            if call_count == 1:
                return import_photos_visuals.subprocess.CompletedProcess(command, returncode=1)
            return retry.run(command, *run_args, **run_kwargs)

        with mock.patch.object(import_photos_visuals.subprocess, "run", side_effect=mock_run), \
             mock.patch("builtins.print"):
            import_photos_visuals.render_motion_clip(
                src, dst, duration=0.5, mode="hold", args=args, dry_run=False
            )

        self.assertTrue(dst.exists())
        self.assertFalse(dst.with_suffix(".source.jpg").exists())


if __name__ == "__main__":
    unittest.main()
