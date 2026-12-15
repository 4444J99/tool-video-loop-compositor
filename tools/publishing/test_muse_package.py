"""Offline tests for the Muse season package builder.

Synthetic seasons are built with Pillow only (no FFmpeg, no network). Each
fixture is a pinned season directory: ``plan.md``, ``sheet.html`` and numbered
post media files, matching the convention in ``tools.publishing.muse_package``.
"""
from __future__ import annotations

import contextlib
import csv
import io
import itertools
import json
import shutil
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

from PIL import Image

import tools.paths  # noqa: F401 - puts src/ on sys.path for a checkout without an install
from tools.publishing import muse_package

START = date(2027, 1, 11)
POST_TIME = "12:00"
TIMEZONE = "America/New_York"


def png(path: Path, color, size=(100, 125)) -> None:
    """Write a small solid-color PNG (4:5 like a cover)."""
    Image.new("RGB", size, color).save(path, format="PNG")


def season_post_text(pid: str, label: str, caption: str, alt: str, iso: str) -> str:
    """One ``sheet.html`` figure matching the pinned-season convention."""
    return (
        f'<figure id="{pid}"><div class="art">'
        f'<img src="{pid}.png" alt="{alt}"></div>'
        f'<figcaption><time datetime="{iso}">{label}</time>{caption}</figcaption>'
        f"</figure>"
    )


def make_season(root: Path, posts: list[dict], start: date = START) -> None:
    """Write a pinned season directory and its ``manifest.sha256``."""
    root.mkdir(parents=True, exist_ok=True)
    plan_lines = ["| Post | Proposed date | File | Caption |", "| --- | --- | --- | --- |"]
    figures = []
    for index, post in enumerate(posts, 1):
        pid = f"post-{index:02d}"
        iso = (start + timedelta(days=index - 1)).isoformat()
        png(root / f"{pid}.png", post["color"])
        plan_lines.append(
            f"| {index:02d} | {post['label']} | `{pid}.png` | {post['caption']} |"
        )
        figures.append(season_post_text(pid, post["label"], post["caption"], post["alt"], iso))
    (root / "plan.md").write_text("\n".join(plan_lines) + "\n", encoding="utf-8")
    (root / "sheet.html").write_text(
        "<!doctype html><html><body>" + "\n".join(figures) + "</body></html>",
        encoding="utf-8",
    )
    files = [root / "plan.md", root / "sheet.html"] + sorted(root.glob("*.png"))
    lines = [
        f"{muse_package.sha256_file(path)}  {path.relative_to(root).as_posix()}"
        for path in files
    ]
    (root / "manifest.sha256").write_text("\n".join(sorted(lines)) + "\n", encoding="utf-8")


def run(args: list[str]) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = muse_package.run(args)
    return code, out.getvalue(), err.getvalue()


def read_package(out: Path) -> dict:
    package = {}
    for path in sorted(p for p in out.rglob("*") if p.is_file()):
        package[str(path.relative_to(out))] = path.read_bytes()
    return package


POSTS = [
    {"label": "Jan 11", "caption": "First card caption.", "alt": "First card alt text.", "color": (255, 0, 0)},
    {"label": "Jan 12", "caption": "Second card caption.", "alt": "Second card alt text.", "color": (0, 255, 0)},
    {"label": "Jan 13", "caption": "Third card caption.", "alt": "Third card alt text.", "color": (0, 0, 255)},
]


class MusePackageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.root = Path(tempfile.mkdtemp(prefix="muse-package-test-"))
        cls.addClassCleanup(shutil.rmtree, cls.root, True)

    def season_dir(self, name: str) -> Path:
        target = self.root / name
        shutil.rmtree(target, ignore_errors=True)
        return target

    def build(self, season: Path, *extra: str) -> tuple[int, str, str]:
        return run([str(season), "--post-time", POST_TIME, "--timezone", TIMEZONE, *extra])

    def test_build_creates_complete_package(self):
        season = self.season_dir("season-build")
        make_season(season, POSTS)
        # Capture the pinned digest before writing the manifest (write-sha256 creates it).
        code, out, err = self.build(season, "--write-sha256")
        self.assertEqual(code, 0, out + err)
        self.assertTrue((season / "manifest.sha256").is_file())
        code, out, err = self.build(season)
        self.assertEqual(code, 0, out + err)
        out_dir = season / "for_muse"
        self.assertTrue(out_dir.is_dir())
        package = read_package(out_dir)
        for name in [
            "manifest.csv",
            "manifest.json",
            "held.csv",
            "START_HERE.md",
            "contact_sheet.jpg",
            "sheet.html",
        ]:
            self.assertIn(name, package, f"missing {name}")
        for index in (1, 2, 3):
            self.assertIn(f"posts/post-{index:02d}/post-{index:02d}.png", package)
            self.assertIn(f"posts/post-{index:02d}/caption.txt", package)
            self.assertIn(f"posts/post-{index:02d}/alt_text.txt", package)

        with (out_dir / "manifest.csv").open(newline="", encoding="utf-8") as f:
            rows = list(csv.DictReader(f))
        self.assertEqual(
            list(rows[0].keys()),
            [
                "seq",
                "id",
                "post_at",
                "timezone",
                "video",
                "cover",
                "caption_file",
                "alt_text",
                "caption",
            ],
        )
        self.assertEqual(len(rows), 3)
        for index, row in enumerate(rows, 1):
            expected = POSTS[index - 1]
            pid = f"post-{index:02d}"
            iso = (START + timedelta(days=index - 1)).isoformat()
            self.assertEqual(int(row["seq"]), index)
            self.assertEqual(row["id"], pid)
            self.assertEqual(row["post_at"], f"{iso}T{POST_TIME}")
            self.assertEqual(row["timezone"], TIMEZONE)
            self.assertEqual(row["video"], f"posts/{pid}/{pid}.png")
            self.assertEqual(row["cover"], f"posts/{pid}/{pid}.png")
            self.assertEqual(row["caption_file"], f"posts/{pid}/caption.txt")
            self.assertEqual(row["alt_text"], expected["alt"])
            self.assertEqual(row["caption"], expected["caption"])
        self.assertEqual((out_dir / "held.csv").read_text(encoding="utf-8"), "id,reason\n")
        # Media copies are byte-for-byte identical to the pinned files.
        for index in (1, 2, 3):
            pid = f"post-{index:02d}"
            self.assertEqual(
                (out_dir / f"posts/{pid}/{pid}.png").read_bytes(),
                (season / f"{pid}.png").read_bytes(),
            )

    def test_date_shift_moves_every_post_at(self):
        season = self.season_dir("season-shift")
        make_season(season, POSTS, start=date(2027, 2, 1))
        code, out, err = self.build(season, "--write-sha256")
        self.assertEqual(code, 0, out + err)
        code, out, err = self.build(season)
        self.assertEqual(code, 0, out + err)
        out_dir = season / "for_muse"
        with (out_dir / "manifest.csv").open(newline="", encoding="utf-8") as f:
            rows = list(csv.DictReader(f))
        self.assertEqual(rows[0]["post_at"], "2027-02-01T12:00")
        self.assertEqual(rows[2]["post_at"], "2027-02-03T12:00")
        with (out_dir / "sheet.html").open(encoding="utf-8") as f:
            sheet = f.read()
        self.assertIn('datetime="2027-02-01T12:00"', sheet)
        self.assertIn('datetime="2027-02-03T12:00"', sheet)
        # START_HERE checkpoint covers the first three posts.
        start_here = (out_dir / "START_HERE.md").read_text(encoding="utf-8")
        self.assertIn("seq` 1 (`post-01`)", start_here)
        self.assertIn("seq` 2 (`post-02`)", start_here)
        self.assertIn("seq` 3 (`post-03`)", start_here)

    def test_start_here_uses_configured_time_and_packaged_sheet(self):
        season = self.season_dir("season-time")
        make_season(season, POSTS)
        self.assertEqual(self.build(season, "--write-sha256")[0], 0)
        code, out, err = run([str(season), "--post-time", "09:30", "--timezone", TIMEZONE])
        self.assertEqual(code, 0, out + err)
        text = (season / "for_muse" / "START_HERE.md").read_text(encoding="utf-8")
        self.assertIn("one post daily at 09:30", text)
        self.assertNotIn("../sheet.html", text)
        self.assertIn("`sheet.html` in this folder", text)

    def test_post_time_must_be_zero_padded(self):
        for bad in ("9:30", "9:5", "09:5", "24:00"):
            with self.assertRaises(muse_package.MusePackageError, msg=bad):
                muse_package.parse_post_time(bad)
        self.assertEqual(muse_package.parse_post_time("09:05"), "09:05")

    def test_build_refuses_out_that_contains_the_season(self):
        season = self.season_dir("season-out-guard")
        make_season(season, POSTS)
        self.assertEqual(self.build(season, "--write-sha256")[0], 0)
        for out in (season, season.parent):
            code, stdout, stderr = self.build(season, "--out", str(out))
            self.assertNotEqual(code, 0, stdout + stderr)
            self.assertTrue((season / "plan.md").is_file())
            self.assertTrue((season / "sheet.html").is_file())

    def test_verify_only_passes_on_matching_package(self):
        season = self.season_dir("season-verify")
        make_season(season, POSTS)
        self.assertEqual(self.build(season, "--write-sha256")[0], 0)
        self.assertEqual(self.build(season)[0], 0)
        code, out, err = self.build(season, "--verify-only")
        self.assertEqual(code, 0, out + err)
        self.assertIn("package matches pinned season", out)

    def test_verify_only_with_write_sha256_is_refused_and_writes_nothing(self):
        season = self.season_dir("season-verify-write")
        make_season(season, POSTS)
        self.assertEqual(self.build(season, "--write-sha256")[0], 0)
        manifest = season / "manifest.sha256"
        before = manifest.read_bytes()
        code, out, err = self.build(season, "--verify-only", "--write-sha256")
        self.assertNotEqual(code, 0, out + err)
        self.assertEqual(manifest.read_bytes(), before)

    def test_approval_sheet_day_is_portable_and_unpadded(self):
        rec = {"id": "p1", "video": "v.mp4", "alt_text": "a", "caption": "c", "post_at": "2027-01-05T12:00", "timezone": "UTC"}
        page = muse_package.render_sheet_html([rec], "s")
        self.assertIn("Jan 5, 2027 12:00 UTC", page)

    def test_verify_only_rejects_caption_drift(self):
        season = self.season_dir("season-caption-drift")
        make_season(season, POSTS)
        self.assertEqual(self.build(season, "--write-sha256")[0], 0)
        self.assertEqual(self.build(season)[0], 0)
        plan = season / "plan.md"
        plan.write_text(plan.read_text(encoding="utf-8").replace("First card caption.", "tampered caption."), encoding="utf-8")
        code, out, err = self.build(season, "--verify-only")
        combined = (out + err).lower()
        self.assertNotEqual(code, 0, combined)
        self.assertTrue("drift" in combined or "mismatch" in combined, combined)

    def test_verify_only_rejects_missing_media(self):
        season = self.season_dir("season-missing")
        make_season(season, POSTS)
        self.assertEqual(self.build(season, "--write-sha256")[0], 0)
        self.assertEqual(self.build(season)[0], 0)
        (season / "post-02.png").unlink()
        code, out, err = self.build(season, "--verify-only")
        self.assertNotEqual(code, 0, out)

    def test_verify_only_rejects_modified_media(self):
        season = self.season_dir("season-media-drift")
        make_season(season, POSTS)
        self.assertEqual(self.build(season, "--write-sha256")[0], 0)
        self.assertEqual(self.build(season)[0], 0)
        png(season / "post-03.png", (99, 99, 99))
        code, out, err = self.build(season, "--verify-only")
        self.assertNotEqual(code, 0, out)

    def test_build_refuses_drifted_season_without_write_sha256(self):
        season = self.season_dir("season-refuse")
        make_season(season, POSTS)
        # Write a deliberately wrong manifest, then build must refuse.
        (season / "manifest.sha256").write_text("0000000000000000000000000000000000000000000000000000000000000000  plan.md\n", encoding="utf-8")
        code, out, err = self.build(season)
        combined = (out + err).lower()
        self.assertNotEqual(code, 0, combined)
        self.assertTrue("manifest.sha256" in combined or "drift" in combined or "cover" in combined, combined)


if __name__ == "__main__":
    unittest.main()
