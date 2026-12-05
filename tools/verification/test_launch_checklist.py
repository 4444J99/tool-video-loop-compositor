"""docs/LAUNCH.md is rendered from the launch checklist, and every proof it names exists."""
from __future__ import annotations

import ast
import io
import os
import sys
import tempfile
import unittest
import json
from datetime import datetime, timedelta, timezone
from contextlib import redirect_stderr, redirect_stdout
from dataclasses import replace
from pathlib import Path
from unittest import mock

from simvltanea import subprocess_retry as retry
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
        cited = next(ref for ask in lc.all_asks() if ask.status == "proven"
                     for ref in ask.sources if ref.startswith("#"))
        with mock.patch.object(lc, "IN_FLIGHT", ((cited, "finished"), ("#99999", "open"), ("#99999", "again"))):
            found = lc.in_flight_problems()
            self.assertIn(f"in flight: {cited} is cited as the source of a proven ask; remove it from IN_FLIGHT",
                          found)
            self.assertIn("in flight: duplicate #99999", found)
            self.assertFalse(any("#99999 is cited" in p for p in found))
            self.assertTrue(any(f"{cited} is cited" in p for p in lc.problems()))

    def test_refresh_uses_recorded_rest_fixture_and_writes_only_public_issue_state(self):
        fixture = json.loads((lc.REPO_ROOT / "fixtures/github/issue-states-rest.json").read_text(encoding="utf-8"))

        class FixtureReader:
            def issue(self, number):
                return next(row for row in fixture["responses"] if row["number"] == number)

        with tempfile.TemporaryDirectory() as tmp:
            lc.write_issue_snapshot(FixtureReader(), Path(tmp), datetime(2026, 12, 5, tzinfo=timezone.utc))
            saved = json.loads((Path(tmp) / lc.ISSUE_SNAPSHOT).read_text(encoding="utf-8"))
        self.assertEqual([row["number"] for row in saved["issues"]], [89, 71, 375])
        self.assertTrue(all(row["state"] == "open" for row in saved["issues"]))
        self.assertEqual(set(saved), {"schema", "repository", "observed_at", "issues"})
        self.assertNotIn("token", json.dumps(saved).lower())

    def _reader_with(self, payload):
        """An IssueReader whose opener returns ``payload`` (bytes) with no network."""
        reader = lc.IssueReader("secret-token")
        response = mock.MagicMock()
        response.__enter__.return_value = response
        response.read.side_effect = lambda size=-1: payload[:size] if size >= 0 else payload
        opener = mock.Mock()
        opener.open.return_value = response
        reader.opener = opener
        return reader, opener

    def test_issue_reader_accepts_a_recorded_rest_issue_and_sends_only_a_get(self):
        fixture = json.loads((lc.REPO_ROOT / "fixtures/github/issue-states-rest.json").read_text(encoding="utf-8"))
        row = dict(fixture["responses"][0], id=1, html_url="https://github.com/x/y/issues/89",
                   labels=[], user={"login": "someone"})
        reader, opener = self._reader_with(json.dumps(row).encode())
        value = reader.issue(89)
        self.assertEqual((value["number"], value["state"]), (89, "open"))
        request = opener.open.call_args.args[0]
        self.assertEqual(request.get_method(), "GET")
        self.assertTrue(request.full_url.startswith("https://api.github.com/repos/"))
        self.assertTrue(request.full_url.endswith("/issues/89"))
        self.assertEqual(request.get_header("Authorization"), "Bearer secret-token")

    def test_issue_reader_rejects_pull_requests_mismatches_and_bad_shapes(self):
        base = {"number": 88, "state": "open", "title": "A pull request"}
        cases = {
            "pull request": (dict(base, pull_request={"url": "u"}), 88),
            "number mismatch": (dict(base, number=7), 88),
            "bad state": (dict(base, state="merged"), 88),
            "title not text": (dict(base, title=None), 88),
            "not an object": ([base], 88),
        }
        for name, (value, number) in cases.items():
            with self.subTest(name):
                reader, _ = self._reader_with(json.dumps(value).encode())
                with self.assertRaises(lc.IssueReadError) as caught:
                    reader.issue(number)
                self.assertIn("invalid-issue-object", str(caught.exception))

    def test_issue_reader_rejects_oversized_unparseable_and_invalid_numbers(self):
        reader, _ = self._reader_with(b"x" * (1024 * 1024 + 1))
        with self.assertRaises(lc.IssueReadError) as caught:
            reader.issue(89)
        self.assertIn("response-too-large", str(caught.exception))
        reader, _ = self._reader_with(b"not json")
        with self.assertRaises(lc.IssueReadError):
            reader.issue(89)
        with self.assertRaises(ValueError):
            lc.IssueReader().issue(0)

    def test_issue_reader_refuses_redirects(self):
        handler = lc._NoRedirect()
        with self.assertRaises(lc.IssueReadError) as caught:
            handler.redirect_request(mock.Mock(), None, 302, "Found", {}, "https://evil.example/")
        self.assertIn("redirect-refused:302", str(caught.exception))

    def test_closed_in_flight_issue_fails_and_old_snapshot_only_warns(self):
        fixture = json.loads((lc.REPO_ROOT / "config/issue-states.json").read_text(encoding="utf-8"))
        fixture["issues"][0]["state"] = "closed"
        fixture["observed_at"] = (datetime.now(timezone.utc) - timedelta(days=31)).isoformat()
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / lc.ISSUE_SNAPSHOT
            path.parent.mkdir(parents=True)
            path.write_text(json.dumps(fixture), encoding="utf-8")
            problems = lc.in_flight_problems(Path(tmp))
            _, errors, warnings = lc.load_issue_snapshot(Path(tmp))
        self.assertTrue(any("#89 is closed" in problem for problem in problems))
        self.assertEqual(errors, [])
        self.assertTrue(any("older than 30 days" in warning for warning in warnings))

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


class OwnerRunbookTests(unittest.TestCase):
    """The owner's runbook (#289): every remaining owner check once, grouped by place, from the checklist's data."""

    def test_every_ask_with_a_remaining_check_appears_in_the_runbook_exactly_once(self):
        runbook = lc.render_runbook()
        owner = {ask.key for ask in lc.owner_asks()}
        self.assertEqual(owner, {ask.key for ask in lc.all_asks()
                                 if ask.status in ("proven-owner-check", "owner")})
        self.assertTrue(owner)
        closed = [key for step in lc.OWNER_STEPS for key in step.closes]
        for ask in lc.all_asks():
            with self.subTest(ask=ask.key):
                expected = 1 if ask.key in owner else 0
                self.assertEqual(closed.count(ask.key), expected)
                self.assertEqual(runbook.count(f"](#{ask.key})"), expected)
        self.assertEqual(lc.runbook_problems(), [])

    def test_every_module_the_runbook_names_is_real_and_answers_help(self):
        modules = lc.runbook_modules()
        for module in ("tools.verification.windows_check", "tools.verification.verify_device_receipt",
                       "tools.media.tag_coverage", "tools.media.tag_clips", "tools.media.export_photos_album"):
            self.assertIn(module, modules)
        env = dict(os.environ, PYTHONPATH=os.pathsep.join(
            [str(lc.REPO_ROOT), str(lc.REPO_ROOT / "src"), os.environ.get("PYTHONPATH", "")]).rstrip(os.pathsep))
        for module in modules:
            with self.subTest(module=module):
                proc = retry.run([sys.executable, "-m", module, "--help"], cwd=lc.REPO_ROOT, env=env,
                                 capture_output=True, text=True, timeout=120)
                self.assertEqual(proc.returncode, 0, proc.stderr)
                self.assertIn("usage:", proc.stdout)

    def test_the_runbook_is_one_list_grouped_by_place_with_receipts_records_and_asks(self):
        runbook = lc.render_runbook()
        headings = [line[4:] for line in runbook.splitlines() if line.startswith("### ")]
        self.assertEqual(headings, [title for _, title in lc.PLACES])
        steps = [line[5:] for line in runbook.splitlines() if line.startswith("#### ")]
        self.assertEqual(steps, [f"{n}. {step.title}" for n, step in lc.runbook_steps()])
        self.assertEqual(len(steps), len(lc.OWNER_STEPS))
        self.assertEqual({step.place for step in lc.OWNER_STEPS}, {place for place, _ in lc.PLACES})
        for n, step in lc.runbook_steps():
            with self.subTest(step=step.key):
                item = runbook.split(f'<a id="{step.key}"></a>\n\n#### {n}. {step.title}\n', 1)[1]
                item = item.split("<a id=", 1)[0].split("\n### ", 1)[0]
                for command in step.commands:
                    self.assertIn(f"- **Run:** `{command}`", item)
                if step.receipt:
                    self.assertIn(f"- **Receipt:** {step.receipt}; check it with `{step.verify}`", item)
                else:
                    self.assertIn("- **Receipt:** no receipt", item)
                self.assertIn("- **Recorded in:** ", item)
                self.assertIn("- **Closes:** ", item)
        self.assertIn("windows_check --verify-receipt", runbook)
        self.assertIn("verify_device_receipt PATH --platform iPhone", runbook)

    def test_the_page_carries_the_runbook_and_owner_prints_it_alone(self):
        self.assertIn(lc.render_runbook(), lc.render())
        self.assertIn(lc.render_runbook(), (lc.REPO_ROOT / lc.PAGE).read_text(encoding="utf-8"))
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(lc.main(["--owner"]), 0)
        self.assertEqual(out.getvalue(), lc.render_runbook())
        self.assertTrue(out.getvalue().startswith("## Owner's runbook\n"))
        err = io.StringIO()
        with redirect_stderr(err):
            self.assertEqual(lc.main(["--owner", "--write"]), 2)
        self.assertIn("--owner prints the runbook alone", err.getvalue())

    def test_a_stale_runbook_fails_the_check(self):
        first = lc.OWNER_STEPS[0]
        with mock.patch.object(lc, "OWNER_STEPS", (replace(first, title="Something else"), *lc.OWNER_STEPS[1:])):
            found = lc.problems()
        self.assertIn(f"{lc.PAGE.as_posix()} is stale; run with --write", found)

    def test_a_missing_doubled_or_invented_step_is_named(self):
        steps = {step.key: step for step in lc.OWNER_STEPS}
        touch, listen = steps["owner-touch"], steps["owner-listen"]
        broken = (
            replace(touch, closes=("touch", "four-panels-sound", "keyboard", "nope"), place="garden"),
            replace(listen, key="owner-listen", closes=("panels-listen", "export-video"), recorded=("#9999",
                                                                                                    "docs/NOPE.md")),
            replace(listen, key="owner-lonely", closes=(), receipt="a file",
                    commands=("python3 -m tools.verification.no_such_module",)),
            replace(listen, key="owner-alt", closes=(), instead_of="owner-lonely"),
            replace(listen, key="owner-touch", closes=()),
        )
        others = tuple(s for s in lc.OWNER_STEPS if s.key not in ("owner-touch", "owner-listen",
                                                                  "owner-device-check"))
        with mock.patch.object(lc, "OWNER_STEPS", others + broken):
            found = lc.runbook_problems()
        self.assertIn("runbook: duplicate step owner-touch", found)
        self.assertIn("runbook: continuous-playback is closed by 0 steps, not one", found)
        self.assertIn("runbook: owner-touch: unknown place garden", found)
        self.assertIn("runbook: owner-touch: closes unknown ask nope", found)
        self.assertIn("runbook: owner-touch: closes keyboard, which is proven and leaves the owner nothing", found)
        self.assertIn("runbook: owner-listen: records in #9999, which the asks it closes do not name", found)
        self.assertIn("runbook: owner-listen: docs/NOPE.md does not exist", found)
        self.assertIn("runbook: owner-lonely: must either close asks or stand in place of another step", found)
        self.assertIn("runbook: owner-lonely: a receipt needs the command that verifies it, and a command a "
                      "receipt", found)
        self.assertIn("runbook: owner-alt: stands in place of owner-lonely, which is not a step that closes asks",
                      found)
        self.assertIn("runbook: python module tools.verification.no_such_module does not exist", found)

    def test_four_panels_sound_closed_twice_is_named(self):
        steps = tuple(replace(s, closes=(*s.closes, "four-panels-sound")) if s.key == "owner-touch" else s
                      for s in lc.OWNER_STEPS)
        with mock.patch.object(lc, "OWNER_STEPS", steps):
            found = lc.runbook_problems()
        self.assertIn("runbook: four-panels-sound is closed by 2 steps, not one", found)


if __name__ == "__main__":
    unittest.main()
