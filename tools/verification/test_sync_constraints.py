"""The pinned verification requirements: missing, stale and out-of-range cases, and the live file on main."""
from __future__ import annotations

import io
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

from simvltanea import subprocess_retry
from tools.verification import sync_constraints as sc

PYPROJECT = """[project]
name = "demo"
version = "1.0.0"

[project.optional-dependencies]
verification = ["Alpha==2.0.0", "beta_pkg>=3,<4"]
"""
GOOD = "# direct\nAlpha==2.0.0\nbeta-pkg==3.4.1\n\n# transitive\ngamma==0.9\n"


class ConstraintsFixture(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        (self.root / "pyproject.toml").write_text(PYPROJECT, encoding="utf-8")

    def write(self, text):
        path = self.root / sc.CONSTRAINTS
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def text(self):
        return "\n".join(sc.problems(self.root))


class CheckTests(ConstraintsFixture):
    def test_a_matching_file_passes_and_names_are_compared_canonically(self):
        self.write(GOOD)
        self.assertEqual(sc.problems(self.root), [])

    def test_a_missing_file_is_named_with_the_command_that_makes_it(self):
        self.assertIn("verification.txt is missing", self.text())
        self.assertIn("--write", self.text())

    def test_a_requirement_added_to_pyproject_but_not_the_file_fails(self):
        self.write(GOOD)
        (self.root / "pyproject.toml").write_text(
            PYPROJECT.replace('"beta_pkg>=3,<4"', '"beta_pkg>=3,<4", "delta>=1"'), encoding="utf-8")
        self.assertIn("lacks delta", self.text())

    def test_a_requirement_only_listed_as_transitive_still_counts_as_missing(self):
        self.write("# direct\nAlpha==2.0.0\n\n# transitive\nbeta-pkg==3.4.1\n")
        self.assertIn("lacks beta_pkg", self.text())
        self.assertIn("listed under transitive", self.text())

    def test_a_requirement_removed_from_pyproject_but_still_pinned_fails(self):
        self.write(GOOD + "")
        (self.root / "pyproject.toml").write_text(PYPROJECT.replace('"Alpha==2.0.0", ', ""), encoding="utf-8")
        self.assertIn("still pins alpha", self.text())

    def test_a_pin_outside_the_pyproject_range_fails(self):
        self.write("# direct\nAlpha==2.0.1\nbeta-pkg==4.0.0\n")
        text = self.text()
        self.assertIn("Alpha==2.0.1 does not satisfy", text)
        self.assertIn("beta_pkg==4.0.0 does not satisfy", text)

    def test_a_range_instead_of_an_exact_pin_fails(self):
        self.write("# direct\nAlpha>=2\nbeta-pkg==3.*\n")
        self.assertEqual(self.text().count("must be an exact name==version pin"), 2)

    def test_a_pin_before_any_header_and_a_duplicate_fail(self):
        self.write("Alpha==2.0.0\n# direct\nbeta-pkg==3.0\nbeta-pkg==3.1\n")
        text = self.text()
        self.assertIn("sits before", text)
        self.assertIn("pinned twice", text)

    def test_main_check_reports_and_exits_nonzero(self):
        err, out = io.StringIO(), io.StringIO()
        self.write("# direct\nAlpha==9.0.0\n")
        with redirect_stderr(err), redirect_stdout(out):
            self.assertEqual(sc.main(["--check"], root=self.root), 1)
        self.assertIn("constraints out of date", err.getvalue())
        self.write(GOOD)
        with redirect_stderr(err), redirect_stdout(out):
            self.assertEqual(sc.main(["--check"], root=self.root), 0)
        self.assertEqual(out.getvalue(), "constraints ok\n")


class RepositoryTests(unittest.TestCase):
    def test_the_file_on_main_matches_pyproject(self):
        self.assertEqual(sc.problems(), [])

    def test_the_command_line_gate_passes_in_a_child_process(self):
        done = subprocess_retry.run(
            [sys.executable, "-m", "tools.verification.sync_constraints", "--check"],
            cwd=sc.REPO_ROOT, capture_output=True, text=True, check=False)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(done.stdout, "constraints ok\n")

    def test_the_gate_needs_exactly_one_mode(self):
        done = subprocess_retry.run(
            [sys.executable, "-m", "tools.verification.sync_constraints"],
            cwd=sc.REPO_ROOT, capture_output=True, text=True, check=False)
        self.assertNotEqual(done.returncode, 0)

    def test_render_pins_the_installed_closure_and_passes_its_own_check(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "pyproject.toml").write_text(
                '[project]\nname = "x"\nversion = "1"\n[project.optional-dependencies]\n'
                'verification = ["pytest>=8,<10"]\n', encoding="utf-8")
            self.assertEqual(sc.main(["--write"], root=root), 0)
            text = (root / sc.CONSTRAINTS).read_text(encoding="utf-8")
            direct, transitive, found = sc.parse(text)
            self.assertEqual(found, [])
            self.assertEqual(list(direct), ["pytest"])
            self.assertIn("pluggy", transitive)
            self.assertNotIn("pytest", transitive)
            self.assertEqual(sc.problems(root), [])


if __name__ == "__main__":
    unittest.main()
