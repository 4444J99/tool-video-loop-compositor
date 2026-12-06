"""Local, read-only release-tag verification in a temporary Git repository."""
from __future__ import annotations

import json
import subprocess
import tempfile
import unittest
from pathlib import Path

from tools.verification import verify_release_tag as vrt
from tools.verification.release_candidate import MANIFEST_NAME, SCHEMA


class ReleaseTagTests(unittest.TestCase):
    VERSION = "9.8.7"

    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="verify-release-tag-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.git("init", "-q")
        self.git("config", "user.name", "Release Test")
        self.git("config", "user.email", "release@example.invalid")
        self.write_release(self.VERSION)
        self.git("add", ".")
        self.git("commit", "-qm", "release")
        self.commit = self.git("rev-parse", "HEAD").strip()
        self.candidate = self.root / "candidate"
        self.candidate.mkdir()
        (self.candidate / MANIFEST_NAME).write_text(json.dumps({
            "schema": SCHEMA, "version": self.VERSION, "source_commit": self.commit,
        }), encoding="utf-8")

    def git(self, *args: str) -> str:
        return subprocess.run(["git", *args], cwd=self.root, check=True, text=True,
                              stdout=subprocess.PIPE).stdout

    def write_release(self, version: str, *, above: str = "", unreleased: str = "") -> None:
        (self.root / "pyproject.toml").write_text(
            f'[project]\nname = "example"\nversion = "{version}"\n', encoding="utf-8")
        (self.root / "CHANGELOG.md").write_text(
            f"# Changelog\n\n## [Unreleased]\n\n{unreleased}{above}## [{version}] - 2026-12-06\n\n- release\n",
            encoding="utf-8")

    def test_lightweight_and_annotated_tags_are_deliberately_accepted(self):
        self.git("tag", f"v{self.VERSION}")
        self.assertEqual(vrt.verify(self.candidate, f"v{self.VERSION}", root=self.root),
                         (self.VERSION, self.commit, "lightweight"))
        self.git("tag", "-d", f"v{self.VERSION}")
        self.git("tag", "-am", "release", f"v{self.VERSION}")
        self.assertEqual(vrt.verify(self.candidate, f"v{self.VERSION}", root=self.root)[2], "annotated")

    def test_missing_wrong_version_and_moved_tags_fail_with_remediation(self):
        with self.assertRaisesRegex(vrt.TagVerificationError, "create it at"):
            vrt.verify(self.candidate, f"v{self.VERSION}", root=self.root)
        self.git("tag", f"v{self.VERSION}")
        with self.assertRaisesRegex(vrt.TagVerificationError, "tag must be v9.8.7"):
            vrt.verify(self.candidate, "v9.8.6", root=self.root)
        self.write_release(self.VERSION)
        self.git("add", ".")
        self.git("commit", "-qm", "later")
        self.git("tag", "-f", f"v{self.VERSION}")
        with self.assertRaisesRegex(vrt.TagVerificationError, "recreate v9.8.7 at"):
            vrt.verify(self.candidate, f"v{self.VERSION}", root=self.root)

    def test_tagged_version_and_changelog_must_be_release_clean(self):
        self.write_release("9.8.6")
        self.git("add", ".")
        self.git("commit", "-qm", "wrong version")
        bad_commit = self.git("rev-parse", "HEAD").strip()
        receipt = json.loads((self.candidate / MANIFEST_NAME).read_text())
        receipt["source_commit"] = bad_commit
        (self.candidate / MANIFEST_NAME).write_text(json.dumps(receipt), encoding="utf-8")
        self.git("tag", f"v{self.VERSION}")
        with self.assertRaisesRegex(vrt.TagVerificationError, "contains version"):
            vrt.verify(self.candidate, f"v{self.VERSION}", root=self.root)

    def test_newer_or_unreleased_changelog_content_fails(self):
        for above, unreleased, message in (
            ("## [10.0.0]\n\n- newer\n\n", "", "section 10.0.0 sits above"),
            ("", "- not released\n\n", "unreleased changelog entries"),
        ):
            with self.subTest(message=message):
                self.write_release(self.VERSION, above=above, unreleased=unreleased)
                self.git("add", ".")
                self.git("commit", "-qm", message)
                commit = self.git("rev-parse", "HEAD").strip()
                receipt = json.loads((self.candidate / MANIFEST_NAME).read_text())
                receipt["source_commit"] = commit
                (self.candidate / MANIFEST_NAME).write_text(json.dumps(receipt), encoding="utf-8")
                self.git("tag", "-f", f"v{self.VERSION}")
                with self.assertRaisesRegex(vrt.TagVerificationError, message):
                    vrt.verify(self.candidate, f"v{self.VERSION}", root=self.root)

    def test_verification_does_not_change_refs_or_worktree(self):
        self.git("tag", f"v{self.VERSION}")
        before = self.git("show-ref")
        vrt.verify(self.candidate, f"v{self.VERSION}", root=self.root)
        self.assertEqual(self.git("show-ref"), before)
        self.assertEqual(self.git("status", "--porcelain"), "?? candidate/\n")


if __name__ == "__main__":
    unittest.main()
