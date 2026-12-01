"""docs/LAUNCH.md is rendered from the launch checklist, and every proof it names exists."""
from __future__ import annotations

import ast
import io
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from dataclasses import replace
from pathlib import Path
from unittest import mock

from tools.verification import launch_checklist as lc


class LaunchPageTests(unittest.TestCase):
    def test_the_committed_page_equals_the_rendering_and_every_reference_resolves(self):
        self.assertEqual(lc.problems(), [])

    def test_rendering_is_deterministic(self):
        self.assertEqual(lc.render().encode("utf-8"), lc.render().encode("utf-8"))
        self.assertTrue(lc.render().endswith("\n"))
        self.assertNotIn("\r", lc.render())

    def test_the_four_launch_asks_are_on_the_page_with_proofs(self):
        page = lc.render()
        for key in ("own-library", "four-panels-sound", "windows-and-mac", "tag-and-screen-album"):
            ask = next(a for a in lc.all_asks() if a.key == key)
            self.assertIn(f'<a id="{key}"></a>', page)
            self.assertIn(f"[{ask.title}](#{key})", page)
            self.assertTrue(ask.proofs)
            for proof in ask.proofs:
                self.assertIn(f"`{proof}`", page)

    def test_every_ask_that_is_not_fully_proven_says_what_the_owner_must_do(self):
        for ask in lc.all_asks():
            with self.subTest(ask=ask.key):
                self.assertEqual(ask.status != "proven", bool(ask.owner))
                if ask.owner:
                    self.assertIn(ask.owner, lc.render())

    def test_links_are_relative_to_docs_and_point_at_files(self):
        for ask in lc.all_asks():
            for guide in ask.guides:
                link = lc._page_link(guide)
                target = link[link.index("(") + 1:-1]
                self.assertTrue((lc.REPO_ROOT / "docs" / target).resolve().is_file(), target)
        self.assertEqual(lc._issue_link("README"), "[README](../README.md)")
        self.assertTrue((lc.REPO_ROOT / "docs" / "../README.md").resolve().is_file())

    def test_the_page_is_linked_from_the_docs_index(self):
        index = (lc.REPO_ROOT / "docs" / "README.md").read_text(encoding="utf-8")
        self.assertIn("(LAUNCH.md)", index)


class ProofReferenceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "t").mkdir()
        (self.root / "t" / "test_x.py").write_text(
            "class A:\n    class Inner:\n        def test_deep(self): pass\n    def test_a(self): pass\n"
            "def test_free(): pass\n", encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def test_existing_files_classes_and_tests_resolve(self):
        for proof in ("t/test_x.py", "t/test_x.py::A", "t/test_x.py::A::test_a", "t/test_x.py::test_free",
                      "t/test_x.py::A::Inner::test_deep"):
            self.assertEqual(lc.proof_problems(proof, self.root), [], proof)

    def test_a_missing_file_class_or_test_is_named(self):
        self.assertIn("does not exist", lc.proof_problems("t/test_y.py", self.root)[0])
        self.assertIn("A::test_b is not defined", lc.proof_problems("t/test_x.py::A::test_b", self.root)[0])
        self.assertIn("B is not defined", lc.proof_problems("t/test_x.py::B", self.root)[0])
        self.assertIn("not defined", lc.proof_problems("t/test_x.py::test_free::x", self.root)[0])

    def test_a_proof_that_is_not_a_test_file_is_refused(self):
        self.assertIn("not a test file", lc.proof_problems("t/x.py", self.root)[0])
        self.assertIn("not a test file", lc.proof_problems("docs/README.md", self.root)[0])

    def test_every_proof_in_the_checklist_parses_as_python(self):
        for ask in lc.all_asks():
            for proof in ask.proofs:
                ast.parse((lc.REPO_ROOT / proof.split("::")[0]).read_text(encoding="utf-8"))


class ChecklistIntegrityTests(unittest.TestCase):
    def _with(self, asks):
        return mock.patch.object(lc, "GROUPS", (lc.Group("g", tuple(asks)),))

    def test_a_broken_proof_a_missing_guide_and_a_stale_page_each_fail(self):
        base = lc.all_asks()[0]
        broken = replace(base, key="broken", proofs=("tools/verification/test_launch_checklist.py::Nope",),
                         guides=("docs/NOPE.md",))
        with self._with([base, broken]):
            found = lc.problems()
        self.assertTrue(any("broken: tools/verification/test_launch_checklist.py::Nope" in p for p in found))
        self.assertTrue(any("guide docs/NOPE.md does not exist" in p for p in found))
        self.assertTrue(any("is stale" in p for p in found))

    def test_duplicate_keys_unknown_status_and_missing_owner_text_fail(self):
        base = lc.all_asks()[0]
        with self._with([base, base, replace(base, key="odd", status="maybe"),
                         replace(base, key="silent", status="proven-owner-check", owner=""),
                         replace(base, key="noisy", status="proven", owner="x"),
                         replace(base, key="bare", status="proven", owner="", proofs=())]):
            found = lc.problems()
        self.assertIn(f"duplicate ask key {base.key}", found)
        self.assertIn("odd: unknown status maybe", found)
        self.assertIn("silent: status proven-owner-check names nothing for the owner", found)
        self.assertIn("noisy: proven, yet names something for the owner", found)
        self.assertIn("bare: no proof", found)

    def test_the_command_checks_without_writing_and_rejects_unknown_asks(self):
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(lc.main([]), 0)
        self.assertEqual(out.getvalue(), "launch checklist ok\n")
        err = io.StringIO()
        with redirect_stderr(err):
            self.assertEqual(lc.main(["--run", "--only", "nope"]), 2)
        self.assertIn("unknown ask: nope", err.getvalue())

    def test_an_issue_is_either_proven_or_in_flight_never_both(self):
        self.assertEqual(lc.in_flight_problems(), [])
        cited = lc.all_asks()[0].sources[0]
        with mock.patch.object(lc, "IN_FLIGHT", ((cited, "finished"), ("#99999", "open"), ("#99999", "again"))):
            found = lc.in_flight_problems()
            self.assertIn(f"in flight: {cited} is cited as the source of a proven ask; remove it from IN_FLIGHT",
                          found)
            self.assertIn("in flight: duplicate #99999", found)
            self.assertFalse(any("#99999 is cited" in p for p in found))
            self.assertTrue(any(f"{cited} is cited" in p for p in lc.problems()))

    def test_every_merged_ask_since_the_first_checklist_is_proven_not_in_flight(self):
        cited = {ref for ask in lc.all_asks() for ref in ask.sources}
        in_flight = {ref for ref, _ in lc.IN_FLIGHT}
        for ref in ("#180", "#187", "#188", "#190", "#193", "#194", "#196", "#197", "#214", "#218"):
            with self.subTest(issue=ref):
                self.assertIn(ref, cited)
                self.assertNotIn(ref, in_flight)

    def test_run_reports_pass_skip_and_fail_from_pytest(self):
        def fake(cmd, **kwargs):
            name = Path(next(a for a in cmd if a.startswith("--junitxml=")).split("=", 1)[1]).stem
            lines = {"a": (0, "3 passed in 1s"), "b": (0, "2 skipped in 1s"), "c": (1, "1 failed, 1 passed")}
            code, summary = lines[name]
            return mock.Mock(returncode=code, stdout=f"..\n{summary}\n")
        base = lc.all_asks()[0]
        asks = tuple(replace(base, key=k) for k in ("a", "b", "c"))
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(lc.subprocess, "run", side_effect=fake):
            results = lc.run_proofs(asks, Path(tmp))
        self.assertEqual([(r["ask"], r["verdict"]) for r in results], [("a", "PASS"), ("b", "SKIP"), ("c", "FAIL")])


if __name__ == "__main__":
    unittest.main()
