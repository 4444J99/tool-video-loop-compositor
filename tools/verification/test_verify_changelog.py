"""Tests for the CHANGELOG freshness check."""
from __future__ import annotations

import shutil
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path

from simvltanea import subprocess_retry as retry
from tools.verification import verify_changelog as vc


class ChangelogFreshnessTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="verify-changelog-"))
        self.addCleanup(shutil.rmtree, self.root, True)
        self.git("init", "-q")
        self.git("config", "user.email", "tests@example.invalid")
        self.git("config", "user.name", "Test")
        (self.root / "file").write_text("initial\n", encoding="utf-8")
        self.git("add", "file")
        self.git("commit", "-qm", "Initial import")
        (self.root / "file").write_text("changed\n", encoding="utf-8")
        self.git("commit", "-qam", "Add a feature (#430)")

    def git(self, *args: str):
        return retry.run(["git", *args], cwd=self.root, check=True, capture_output=True, text=True)

    def test_missing_number_fails(self):
        (self.root / vc.CHANGELOG).write_text("# Changelog\n", encoding="utf-8")
        stderr = StringIO()
        with redirect_stderr(stderr):
            result = vc.main(self.root)
        self.assertEqual(result, 1)
        self.assertIn("missing merged pull request(s): #430", stderr.getvalue())

    def test_skipped_number_passes(self):
        (self.root / vc.CHANGELOG).write_text(
            "# Changelog\n\nDocumentation-only pull requests are not listed: "
            "[#430](https://github.com/example/project/pull/430).\n",
            encoding="utf-8",
        )
        stdout = StringIO()
        with redirect_stdout(stdout):
            result = vc.main(self.root)
        self.assertEqual(result, 0)
        self.assertIn("changelog ok", stdout.getvalue())

    def test_merge_commit_number_is_checked(self):
        self.git("commit", "--allow-empty", "-qm", "Merge pull request #431 from example/topic")
        (self.root / vc.CHANGELOG).write_text(
            "# Changelog\n\n[#430](https://github.com/example/project/pull/430)\n",
            encoding="utf-8",
        )
        self.assertEqual(vc.check(self.root), ("ok", [431]))

    def test_shallow_clone_skips_with_a_clear_message(self):
        clone = self.root.parent / f"{self.root.name}-shallow"
        self.addCleanup(shutil.rmtree, clone, True)
        retry.run(
            ["git", "clone", "-q", "--depth=1", self.root.as_uri(), str(clone)],
            check=True,
            capture_output=True,
            text=True,
        )
        status, missing = vc.check(clone)
        self.assertEqual(missing, [])
        self.assertIn("skipped: shallow clone", status)


if __name__ == "__main__":
    unittest.main()
