"""#154: public media paths must not carry the source's location, capture time or device tags.

Each path is run for real on a synthetic clip that carries a global location (written by
FFmpeg as a 3GPP ``loci`` box, which a plain byte scan for ``location`` or ``\\xa9xyz`` does
not see), a creation time and a maker tag, and the output is re-probed.
"""
from __future__ import annotations

import json
import shutil
from simvltanea import subprocess_retry as retry
import tempfile
import unittest
from pathlib import Path
from unittest import mock

FFMPEG = unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg prerequisite")
LEAKY_TAGS = ("location", "creation_time", "make", "model", "com.apple")


def tagged_source(path: Path, *, audio: bool = True) -> Path:
    command = ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=size=64x48:rate=15:duration=1"]
    if audio:
        command += ["-f", "lavfi", "-i", "sine=frequency=440:duration=1", "-c:a", "aac"]
    command += ["-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
                "-metadata", "location=+40.7128-074.0060/", "-metadata", "creation_time=2024-05-01T10:00:00Z",
                "-metadata", "make=Apple", "-metadata", "model=iPhone", str(path)]
    retry.run(command, check=True, capture_output=True)
    return path


def leaks(path: Path) -> list[str]:
    probe = retry.run(["ffprobe", "-v", "error", "-show_entries", "format_tags:stream_tags",
                            "-of", "json", str(path)], check=True, capture_output=True, text=True)
    data = json.loads(probe.stdout)
    tags = dict(data.get("format", {}).get("tags", {}))
    for stream in data.get("streams", []):
        tags.update(stream.get("tags", {}))
    found = [key for key in tags if any(word in key.lower() for word in LEAKY_TAGS)]
    if b"loci" in path.read_bytes():
        found.append("loci box")
    return found


@FFMPEG
class MetadataStrippingTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.source = tagged_source(self.tmp / "source.mov")
        self.assertTrue(leaks(self.source), "fixture must carry the metadata the paths have to drop")

    def test_export_project_web_proxies_drop_source_metadata(self):
        from tools.editions import export_project

        site = self.tmp / "site"
        project = {"clips": [{"path": str(self.source)}],
                   "landing_page": {"web_media": {"output_dir": str(site / "media")}}}
        with mock.patch.object(export_project, "SCRIPT_DIR", self.tmp), \
                mock.patch("builtins.print"):
            proxies = export_project.build_source_media_proxies(project, self.tmp / "project.json", site, False)
        outputs = sorted((site / "media").iterdir())
        self.assertEqual([p.suffix for p in outputs], [".m4a", ".mp4"], proxies)
        for output in outputs:
            with self.subTest(output=output.name):
                self.assertEqual(leaks(output), [])

    def test_lab_dataset_boomerang_drops_source_metadata(self):
        from tools.media import build_lab_dataset

        for has_audio in (True, False):
            with self.subTest(has_audio=has_audio):
                destination = self.tmp / f"boomerang-{has_audio}.mp4"
                self.assertTrue(build_lab_dataset.build_boomerang(self.source, destination, has_audio))
                self.assertEqual(leaks(destination), [])

    def test_visual_sketch_render_drops_inherited_metadata_but_keeps_its_comment(self):
        from tools.editions import render_visual_sketch

        output = self.tmp / "sketch.mp4"
        argv = ["render_visual_sketch.py", "--output", str(output), "--duration", "1",
                "--width", "96", "--height", "48", "--fps", "15"]
        with mock.patch("sys.argv", argv):
            args = render_visual_sketch.parse_args()
        with mock.patch.object(render_visual_sketch, "SCRIPT_DIR", self.tmp):
            command = render_visual_sketch.build_command({"clips": [{"path": str(self.source)}]}, self.tmp, args)
        retry.run(command, check=True, capture_output=True)
        self.assertEqual(leaks(output), [])
        probe = retry.run(["ffprobe", "-v", "error", "-show_entries", "format_tags=comment",
                                "-of", "default=nw=1:nk=1", str(output)], check=True, capture_output=True, text=True)
        self.assertTrue(probe.stdout.startswith("style:"), probe.stdout)

    def test_photos_visual_motion_clip_drops_source_metadata(self):
        import argparse
        from tools.media import import_photos_visuals

        output = self.tmp / "photos-visual.mp4"
        img = self.tmp / "source_tagged.png"
        command = ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=size=64x48:rate=15:duration=1",
                   "-frames:v", "1", "-metadata", "location=+40.7128-074.0060/",
                   "-metadata", "creation_time=2024-05-01T10:00:00Z",
                   "-metadata", "make=Apple", "-metadata", "model=iPhone", str(img)]
        retry.run(command, check=True, capture_output=True)
        args = argparse.Namespace(width=64, height=48, fps=15, preset="ultrafast", crf=38)
        command = import_photos_visuals.build_motion_command(img, output, 1.0, "zoom-in", args)
        retry.run(command, check=True, capture_output=True)
        self.assertEqual(leaks(output), [])


if __name__ == "__main__":
    unittest.main()
