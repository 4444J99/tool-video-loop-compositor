"""One version everywhere: pyproject.toml, the command line, the Mac app, the Studio, and CHANGELOG.md."""
from __future__ import annotations

import io
import re
import shutil
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

from tools.verification import verify_version as vv

ROOT = vv.REPO_ROOT
CHANGELOG_OK = "# Changelog\n\n## [Unreleased]\n\n- a change\n\n## [9.8.7] - 2026-12-01\n\n- released\n\n## 0.1.0\n"


class RepositoryVersionTests(unittest.TestCase):
    def test_every_place_agrees_with_pyproject_now(self):
        self.assertEqual(vv.problems(), [])

    def test_main_prints_the_version(self):
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(vv.main([]), 0)
        self.assertEqual(out.getvalue(), f"version ok: {vv.source_version()}\n")

    def test_each_place_reads_the_same_version(self):
        version = vv.source_version()
        self.assertRegex(version, vv.VERSION_SHAPE)
        self.assertEqual(vv.cli_version(), version)
        self.assertEqual(vv.mac_app_version(), version)
        self.assertEqual(vv.studio_version(), version)

    def test_the_changelog_has_an_unreleased_section_above_the_current_version(self):
        text = (ROOT / vv.CHANGELOG).read_text(encoding="utf-8")
        headings = [line for line in text.splitlines() if line.startswith("## ")]
        self.assertEqual(headings[0], "## [Unreleased]")
        self.assertIn(vv.source_version(), headings[1])


class DisagreementTests(unittest.TestCase):
    """Copy the files the check reads into a scratch root at version 9.8.7, then break one place at a time."""

    VERSION = "9.8.7"

    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="verify-version-"))
        self.addCleanup(shutil.rmtree, self.root, True)
        (self.root / vv.PLIST).parent.mkdir(parents=True)
        pyproject = (ROOT / vv.PYPROJECT).read_text(encoding="utf-8")
        (self.root / vv.PYPROJECT).write_text(
            re.sub(r'(?m)^version = "[^"]*"$', f'version = "{self.VERSION}"', pyproject, count=1), encoding="utf-8")
        plist = (ROOT / vv.PLIST).read_text(encoding="utf-8")
        (self.root / vv.PLIST).write_text(re.sub(
            r"(<key>CFBundleShortVersionString</key><string>)[^<]*(</string>)", rf"\g<1>{self.VERSION}\g<2>", plist),
            encoding="utf-8")
        (self.root / vv.CHANGELOG).write_text(CHANGELOG_OK, encoding="utf-8")

    def studio(self, version: str | None = None) -> str:
        return f'<p>Press ? <span id="studio-version">Version {version or self.VERSION}</span></p>'

    def check(self, **overrides) -> list[str]:
        kwargs = {"cli": self.VERSION, "studio_page": self.studio()}
        kwargs.update(overrides)
        return vv.problems(self.root, **kwargs)

    def test_a_consistent_root_passes(self):
        self.assertEqual(vv.source_version(self.root), self.VERSION)
        self.assertEqual(vv.mac_app_version(self.root), self.VERSION)
        self.assertEqual(self.check(), [])

    def test_the_command_line_disagreeing_fails(self):
        found = self.check(cli="9.8.6")
        self.assertEqual(len(found), 1, found)
        self.assertIn("independent-loop-compositor --version", found[0])

    def test_the_mac_app_disagreeing_fails(self):
        path = self.root / vv.PLIST
        path.write_text(path.read_text(encoding="utf-8").replace(self.VERSION, "9.9.0"), encoding="utf-8")
        found = self.check()
        self.assertEqual(len(found), 1, found)
        self.assertIn("CFBundleShortVersionString", found[0])

    def test_the_studio_disagreeing_or_missing_fails(self):
        for page in (self.studio("1.0.0"), "<p>no version</p>", self.studio() + self.studio()):
            with self.subTest(page=page):
                found = self.check(studio_page=page)
                self.assertEqual(len(found), 1, found)
                self.assertIn("Studio help overlay", found[0])

    def test_the_studio_version_is_unescaped(self):
        self.assertEqual(vv.studio_version('<span id="studio-version">Version 1.0.0+a&amp;b</span>'), "1.0.0+a&b")

    def test_pyproject_alone_changing_fails_everywhere_else(self):
        path = self.root / vv.PYPROJECT
        path.write_text(path.read_text(encoding="utf-8").replace(f'"{self.VERSION}"', '"9.8.8"', 1), encoding="utf-8")
        found = self.check()
        self.assertEqual(len(found), 4, found)
        self.assertTrue(any("no section for version 9.8.8" in line for line in found), found)

    def test_a_malformed_version_fails(self):
        path = self.root / vv.PYPROJECT
        path.write_text(path.read_text(encoding="utf-8").replace(f'"{self.VERSION}"', '"next"', 1), encoding="utf-8")
        found = vv.problems(self.root, cli="next", studio_page=self.studio("next"))
        self.assertTrue(any("not MAJOR.MINOR.PATCH" in line for line in found), found)

    def test_the_changelog_must_record_the_version_as_its_newest_release(self):
        cases = {
            "missing section": ("# Changelog\n\n## [Unreleased]\n\n## 0.1.0\n", "no section for version 9.8.7"),
            "newer section above": ("# Changelog\n\n## [10.0.0]\n\n## [9.8.7]\n", "section 10.0.0 sits above 9.8.7"),
            "duplicate section": ("# Changelog\n\n## [9.8.7]\n\n## 9.8.7\n", "more than one section for 9.8.7"),
            "two unreleased": ("# Changelog\n\n## [Unreleased]\n\n## Unreleased\n\n## [9.8.7]\n",
                               "more than one Unreleased section"),
        }
        for name, (text, message) in cases.items():
            with self.subTest(name):
                (self.root / vv.CHANGELOG).write_text(text, encoding="utf-8")
                found = self.check()
                self.assertEqual(len(found), 1, found)
                self.assertIn(message, found[0])
        (self.root / vv.CHANGELOG).write_text("# Changelog\n\n## [9.8.7]\n", encoding="utf-8")
        self.assertEqual(self.check(), [])
        (self.root / vv.CHANGELOG).unlink()
        self.assertEqual(self.check(), ["CHANGELOG.md: missing"])

    def test_main_reports_problems_and_exits_one(self):
        err = io.StringIO()
        with mock.patch.object(vv, "problems", return_value=["a: differs"]), redirect_stderr(err):
            self.assertEqual(vv.main([]), 1)
        self.assertEqual(err.getvalue(), "a: differs\n")


if __name__ == "__main__":
    unittest.main()
