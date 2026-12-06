"""Go-live preflight verdict and privacy-safe receipt tests."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest import mock

from simvltanea import subprocess_retry as retry
from tools.verification import preflight


class PreflightTests(unittest.TestCase):
    def test_a_failing_gate_is_no_go(self):
        gate = preflight.Gate("broken", ("false",))
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(preflight, "LOG_DIR", Path(folder)):
            results = preflight.run((gate,), runner=lambda *a, **k: subprocess.CompletedProcess(a[0], 7),
                                    clock=lambda: 1.0)
        self.assertFalse(preflight.is_go(results))
        self.assertTrue(results[0]["reason"].startswith("exited with status 7"))

    def test_a_required_skip_is_no_go_but_an_optional_skip_is_go(self):
        absent = lambda: False
        required = preflight.Gate("required", ("unused",), available=absent)
        optional = preflight.Gate("optional", ("unused",), required=False, available=absent)
        self.assertFalse(preflight.is_go(preflight.run((required,), clock=lambda: 2.0)))
        self.assertTrue(preflight.is_go(preflight.run((optional,), clock=lambda: 2.0)))

    def test_receipt_is_stable_apart_from_times_and_contains_no_child_output_or_paths(self):
        results = [{"name": "privacy", "status": "pass", "reason": "passed", "required": True,
                    "duration_seconds": 0.125}]
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(preflight, "commit_sha", return_value="a" * 40):
            first = Path(folder) / "first.json"
            second = Path(folder) / "second.json"
            a = preflight.write_receipt(results, first)
            b = preflight.write_receipt(results, second)
            for key in ("started_at", "finished_at"):
                a.pop(key); b.pop(key)
            self.assertEqual(a, b)
            text = first.read_text(encoding="utf-8")
            self.assertNotIn(str(Path.home()), text)
            self.assertNotIn("stdout", text)
            self.assertEqual(json.loads(text)["verdict"], "GO")

    def test_tests_that_spawn_a_child_use_the_retry_helper(self):
        environment = dict(os.environ)
        environment["PYTHONPATH"] = str(preflight.REPO_ROOT / "src") + os.pathsep + environment.get("PYTHONPATH", "")
        done = retry.run(["python3", "-m", "tools.verification.preflight", "--list"],
                         capture_output=True, text=True, check=True, env=environment)
        self.assertIn("site-build", done.stdout)

    def test_gate_table_order_and_clis_match_the_real_commands(self):
        names = [gate.name for gate in preflight.gates()]
        self.assertLess(names.index("site-build"), names.index("privacy"))
        self.assertLess(names.index("site-build"), names.index("site-manifest"))
        table = {gate.name: gate.command for gate in preflight.gates()}
        self.assertIn("tools.verification.verify_studio_feeds", table["feeds-sitemap"])
        self.assertIn("--site-dir", table["site-budget"])
        self.assertNotIn("tools.verification.verify_public_site", table["feeds-sitemap"])

    def test_partial_run_is_never_go_and_keeps_the_full_receipt(self):
        results = [{"name": "privacy", "status": "pass", "reason": "passed", "required": True,
                    "duration_seconds": 0.1}]
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(preflight, "commit_sha", return_value="a" * 40):
            document = preflight.write_receipt(results, Path(folder) / "p.json", partial=True)
            self.assertEqual(document["verdict"], "PARTIAL-PASS")
            full = Path(folder) / "full.json"
            with mock.patch.object(preflight, "RECEIPT", full), \
                    mock.patch.object(preflight, "PARTIAL_RECEIPT", Path(folder) / "partial.json"), \
                    mock.patch.object(preflight, "run", return_value=results):
                full.write_text("keep", encoding="utf-8")
                self.assertEqual(preflight.main(["--only", "privacy"]), 0)
                self.assertEqual(full.read_text(encoding="utf-8"), "keep")
                self.assertTrue((Path(folder) / "partial.json").is_file())

    def test_failing_gate_output_is_kept_in_a_log_not_the_receipt(self):
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(preflight, "LOG_DIR", Path(folder)):
            gate = preflight.Gate("broken", ("false",))
            fake = lambda *a, **k: subprocess.CompletedProcess(a[0], 3, stdout="boom: reason\n")
            results = preflight.run((gate,), runner=fake, clock=lambda: 1.0)
            self.assertEqual((Path(folder) / "broken.log").read_text(encoding="utf-8"), "boom: reason\n")
            self.assertIn("exited with status 3", results[0]["reason"])
            self.assertNotIn("boom", results[0]["reason"])

    def test_gate_that_cannot_start_removes_a_stale_log(self):
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(preflight, "LOG_DIR", Path(folder)):
            stale = Path(folder) / "broken.log"
            stale.write_text("output from an earlier run\n", encoding="utf-8")

            def cannot_start(*args, **kwargs):
                raise OSError("executable is unavailable")

            results = preflight.run((preflight.Gate("broken", ("missing",)),),
                                    runner=cannot_start, clock=lambda: 1.0)
            self.assertFalse(stale.exists())
            self.assertEqual(results[0]["reason"], "could not run (OSError)")

    def test_list_works_from_a_checkout_without_pythonpath(self):
        environment = {key: value for key, value in os.environ.items() if key != "PYTHONPATH"}
        done = retry.run(["python3", "-S", "-c", "import sys; sys.path.insert(0, '.'); "
                          "from tools.verification import preflight; preflight.main(['--list'])"],
                         capture_output=True, text=True, env=environment, cwd=preflight.REPO_ROOT)
        self.assertNotIn("ModuleNotFoundError", done.stderr)

    def test_changelog_gate_imports_from_a_checkout_without_pythonpath_or_install(self):
        environment = {key: value for key, value in os.environ.items() if key != "PYTHONPATH"}
        done = retry.run(["python3", "-S", "-c", "import sys; sys.path.insert(0, '.'); "
                          "from tools.verification import verify_changelog"],
                         capture_output=True, text=True, env=environment, cwd=preflight.REPO_ROOT)
        self.assertNotIn("ModuleNotFoundError", done.stderr)
        self.assertEqual(done.returncode, 0, done.stderr)


class ReceiptVerificationTests(unittest.TestCase):
    SHA = "a" * 40

    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.root = Path(self.folder.name)
        self.site = self.root / "site"
        self.site.mkdir()
        (self.site / "index.html").write_text("<p>hi</p>", encoding="utf-8")
        (self.site / "manifest.json").write_text('{"files": {}}', encoding="utf-8")
        self.gates = (preflight.Gate("one", ("x",)), preflight.Gate("two", ("x",)),
                      preflight.Gate("opt", ("x",), required=False))
        self.path = self.root / "receipt.json"
        self.state = {"head": self.SHA, "dirty": []}
        for name, value in (("commit_sha", lambda: self.state["head"]), ("tree_dirty", lambda: self.state["dirty"])):
            patcher = mock.patch.object(preflight, name, side_effect=value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def rows(self, **status):
        return [{"name": g.name, "status": status.get(g.name, "pass"), "reason": "r", "required": g.required,
                 "duration_seconds": 0.1} for g in self.gates]

    def write(self, rows=None, **kwargs):
        return preflight.write_receipt(rows or self.rows(), self.path, site=self.site, **kwargs)

    def check(self, **kwargs):
        return preflight.verify_receipt(self.path, site=self.site, configured=self.gates, **kwargs)

    def edit(self, **changes):
        document = json.loads(self.path.read_text(encoding="utf-8"))
        document.update(changes)
        self.path.write_text(json.dumps(document), encoding="utf-8")

    def test_a_fresh_complete_receipt_is_accepted_and_records_the_evidence(self):
        started = datetime(2026, 12, 1, 10, 0, tzinfo=timezone.utc)
        document = self.write(started_at=started, finished_at=started + timedelta(minutes=3))
        self.assertEqual(document["schema"], "simvltanea.preflight/2")
        self.assertEqual((document["commit"], document["tree_dirty"]), (self.SHA, False))
        self.assertEqual((document["started_at"], document["finished_at"]),
                         ("2026-12-01T10:00:00+00:00", "2026-12-01T10:03:00+00:00"))
        self.assertEqual(document["selected_gates"], ["one", "two", "opt"])
        self.assertEqual(document["inputs"]["build_manifest"],
                         hashlib.sha256(b'{"files": {}}').hexdigest())
        self.assertIn("not run", document["not_covered"])
        self.assertEqual(self.check(), [])

    def test_a_different_head_is_refused(self):
        self.write()
        self.state["head"] = "b" * 40
        self.assertTrue(any("HEAD is bbbbbbbbbbbb" in problem for problem in self.check()))

    def test_a_missing_required_gate_is_refused(self):
        self.write(rows=self.rows()[:1], partial=False)
        problems = self.check()
        self.assertTrue(any("required gate two is missing" in problem for problem in problems))

    def test_a_dirty_tree_at_test_time_or_now_is_refused(self):
        self.state["dirty"] = ["src/x.py"]
        document = self.write()
        self.assertTrue(document["tree_dirty"])
        self.assertTrue(any("was dirty" in problem for problem in self.check()))
        self.state["dirty"] = []
        self.write()
        self.state["dirty"] = ["src/x.py"]
        self.assertTrue(any("uncommitted changes" in problem for problem in self.check()))

    def test_an_edited_site_manifest_or_config_input_is_refused(self):
        with mock.patch.object(preflight, "REPO_ROOT", self.root), mock.patch.object(preflight, "CONFIG_INPUTS", ("pyproject.toml",)):
            (self.root / "pyproject.toml").write_text("a", encoding="utf-8")
            self.write()
            self.assertEqual(self.check(), [])
            (self.root / "pyproject.toml").write_text("b", encoding="utf-8")
            self.assertTrue(any("configuration input differs" in problem for problem in self.check()))
            (self.root / "pyproject.toml").write_text("a", encoding="utf-8")
            (self.site / "index.html").write_text("<p>edited</p>", encoding="utf-8")
            self.assertTrue(any("staged site differs" in problem for problem in self.check()))
            (self.site / "index.html").write_text("<p>hi</p>", encoding="utf-8")
            (self.site / "manifest.json").write_text('{"files": {"x": 1}}', encoding="utf-8")
            self.assertTrue(any("build manifest differs" in problem for problem in self.check()))

    def test_a_failed_skipped_or_partial_result_is_refused(self):
        self.write(rows=self.rows(one="fail"))
        self.assertTrue(any("gate one failed" in problem for problem in self.check()))
        self.write(rows=self.rows(two="skipped"))
        self.assertTrue(any("required gate two did not pass" in problem for problem in self.check()))
        self.write(partial=True)
        self.assertTrue(any("PARTIAL-PASS" in problem for problem in self.check()))

    def test_the_old_schema_is_refused_with_an_upgrade_message(self):
        self.path.write_text(json.dumps({"schema": "simvltanea.preflight/1", "commit": self.SHA,
                                         "verdict": "GO", "gates": []}), encoding="utf-8")
        problems = self.check()
        self.assertEqual(len(problems), 1)
        self.assertIn("re-run", problems[0])
        self.assertIn("preflight/1", problems[0])

    def test_malformed_receipts_are_refused_without_crashing(self):
        self.path.write_text("{not json", encoding="utf-8")
        self.assertTrue(self.check())
        self.path.write_text("[]", encoding="utf-8")
        self.assertTrue(any("malformed" in problem for problem in self.check()))
        self.assertTrue(preflight.verify_receipt(self.root / "absent.json", site=self.site))
        self.write()
        for change in ({"gates": "nope"}, {"commit": 5}, {"tree_dirty": "no"}, {"inputs": []},
                       {"finished_at": "yesterday"}, {"started_at": "2026-12-01T10:00:00"},
                       {"started_at": "2026-12-01T10:00:00+02:00"},
                       {"started_at": "2026-12-02T10:00:00+00:00", "finished_at": "2026-12-01T10:00:00+00:00"}):
            self.write()
            self.edit(**change)
            self.assertTrue(any("malformed" in problem for problem in self.check()), change)

    def test_a_checkout_that_changed_during_the_run_is_never_go(self):
        before = {"commit": "b" * 40, "dirty": [], "config": {}}
        document = self.write(before=before)
        self.assertEqual(document["verdict"], "NO-GO")
        self.assertTrue(document["changed_during_run"])
        self.assertEqual(document["commit"], "b" * 40)
        self.assertTrue(any("changed while preflight ran" in problem for problem in self.check()))
        before = {"commit": self.SHA, "dirty": ["src/x.py"], "config": {}}
        self.write(before=before)
        self.assertTrue(any("was dirty" in problem for problem in self.check()))

    def test_requiredness_comes_from_the_configured_gates_not_the_receipt(self):
        rows = self.rows()
        rows[0].update(status="skipped", required=False)
        self.write(rows=rows)
        self.edit(verdict="GO")
        self.assertTrue(any("required gate one did not pass" in problem for problem in self.check()))
        rows = self.rows()
        del rows[1]["required"]
        rows[1]["status"] = "weird"
        self.write(rows=rows)
        self.edit(verdict="GO")
        self.assertTrue(any("required gate two did not pass" in problem for problem in self.check()))

    def test_adding_a_symlink_to_the_site_invalidates_the_receipt(self):
        self.write()
        (self.site / "link.html").symlink_to("index.html")
        problems = self.check()
        self.assertTrue(any("staged site differs" in problem for problem in problems))
        self.assertTrue(any("contains symlink link.html" in problem for problem in problems))

    def test_a_receipt_without_a_staged_site_or_manifest_is_refused(self):
        self.write()
        self.edit(inputs={"site": None, "build_manifest": None, "config": {}})
        self.assertTrue(any("staged site is missing" in problem for problem in self.check()))
        self.write()
        for child in self.site.iterdir():
            child.unlink()
        self.site.rmdir()
        problems = self.check()
        self.assertTrue(any("staged build manifest is missing" in problem for problem in problems))
        self.write()
        self.assertTrue(any("staged site is missing" in problem for problem in self.check()))

    def test_a_future_dated_receipt_is_refused_under_an_age_policy(self):
        self.write(finished_at=datetime(2099, 1, 1, tzinfo=timezone.utc), started_at=datetime(2099, 1, 1, tzinfo=timezone.utc))
        self.assertTrue(any("future" in problem for problem in self.check(max_age=timedelta(hours=24))))

    def test_age_is_enforced_only_when_a_policy_is_given(self):
        finished = datetime(2026, 12, 1, 10, 0, tzinfo=timezone.utc)
        self.write(finished_at=finished)
        later = finished + timedelta(hours=30)
        self.assertEqual(self.check(now=later), [])
        self.assertEqual(self.check(max_age=timedelta(hours=48), now=later), [])
        self.assertTrue(any("old, over the allowed" in problem for problem in self.check(max_age=timedelta(hours=24), now=later)))

    def test_the_command_verifies_a_receipt_and_never_runs_gates_or_the_network(self):
        self.write()
        with mock.patch.object(preflight, "run", side_effect=AssertionError("gates must not run")), \
                mock.patch.object(preflight, "SITE", self.site), mock.patch.object(preflight, "gates", return_value=self.gates), \
                mock.patch("sys.stdout", io.StringIO()) as out:
            self.assertEqual(preflight.main(["--verify-receipt", str(self.path)]), 0)
            self.state["head"] = "c" * 40
            self.assertEqual(preflight.main(["--verify-receipt", str(self.path), "--max-age-hours", "1"]), 1)
        self.assertIn("REFUSED", out.getvalue())

    def test_age_policy_without_verify_is_a_usage_error(self):
        with self.assertRaises(SystemExit), mock.patch("sys.stderr", io.StringIO()):
            preflight.main(["--max-age-hours", "2"])


class CandidateBindingTests(ReceiptVerificationTests):
    """A receipt written with a candidate proves that exact candidate, byte for byte."""

    def setUp(self):
        super().setUp()
        self.candidate = self.root / "cand"
        self.make_candidate()

    def make_candidate(self, commit=None, version="0.1.0"):
        import shutil
        shutil.rmtree(self.candidate, ignore_errors=True)
        self.candidate.mkdir()
        commit = commit or self.SHA
        from tools.verification import test_release_candidate as rc
        rows = []
        bodies = {"p.whl": rc.build_wheel(version=version), "p.tar.gz": rc.build_sdist(version=version),
                  "s.zip": rc.build_site(commit=commit), "p.cdx.json": rc.build_sbom(version=version, commit=commit)}
        from tools.verification import offline_release_candidate
        bodies["verify.py"] = Path(offline_release_candidate.__file__).read_bytes()
        bodies["VERIFY.md"] = b"# Verify\n"
        for kind, name in (("wheel", "p.whl"), ("sdist", "p.tar.gz"), ("public-site", "s.zip"), ("sbom", "p.cdx.json"),
                           ("verifier", "verify.py"), ("instructions", "VERIFY.md")):
            body = bodies[name]
            (self.candidate / name).write_bytes(body)
            rows.append({"name": name, "kind": kind, "sha256": hashlib.sha256(body).hexdigest(), "bytes": len(body),
                         "version": version, "source_commit": commit})
        manifest = {"schema": preflight.release_candidate.SCHEMA, "version": version, "source_commit": commit,
                    "source_date_epoch": 0, "determinism": "fixed inputs", "deliverables": rows, "gates": [{"name": "v", "command": ["x"], "status": "pass"}],
                    "limitations": ["none"]}
        self.write_manifest(manifest)

    def write_manifest(self, manifest):
        (self.candidate / "release-candidate.json").write_text(json.dumps(manifest), encoding="utf-8")

    def bound(self, **kwargs):
        record, problems = preflight.candidate_record(self.candidate)
        self.assertEqual(problems, [])
        return self.write(candidate=record, candidate_after=record, **kwargs)

    def verify(self):
        return self.check(candidate=self.candidate)

    def test_a_bound_receipt_records_the_candidate_and_verifies(self):
        document = self.bound()
        self.assertEqual(document["schema"], preflight.SCHEMA_CANDIDATE)
        record = document["candidate"]
        self.assertEqual((record["version"], record["source_commit"]), ("0.1.0", self.SHA))
        self.assertEqual([row["kind"] for row in record["deliverables"]], ["instructions", "public-site", "sbom", "sdist", "verifier", "wheel"])
        self.assertNotIn(str(self.root), json.dumps(document))
        self.assertEqual(self.verify(), [])

    def test_rebuilding_the_fixture_gives_the_same_bytes_whatever_the_clock(self):
        before = (self.candidate / "s.zip").read_bytes()
        with mock.patch("time.localtime", side_effect=AssertionError("fixtures must not read the clock")):
            self.make_candidate()
        self.assertEqual((self.candidate / "s.zip").read_bytes(), before)

    def test_a_bound_receipt_needs_its_candidate(self):
        self.bound()
        self.assertTrue(any("--candidate DIR" in p for p in self.check()))

    def test_an_unbound_receipt_cannot_vouch_for_a_candidate(self):
        self.write()
        problems = self.verify()
        self.assertEqual(len(problems), 1)
        self.assertIn("not bound", problems[0])
        self.assertEqual(self.check(), [])

    def test_each_way_the_candidate_can_differ_is_refused(self):
        self.bound()
        (self.candidate / "p.whl").write_bytes(b"edited")
        self.assertTrue(self.verify())
        self.make_candidate()
        self.assertEqual(self.verify(), [])
        (self.candidate / "s.zip").unlink()
        self.assertTrue(any("not a valid release candidate" in p for p in self.verify()))
        import shutil
        shutil.rmtree(self.candidate)
        self.assertTrue(any("not a valid release candidate" in p for p in self.verify()))
        self.make_candidate(version="0.2.0")
        self.assertTrue(self.verify())
        self.make_candidate(commit="b" * 40)
        self.assertTrue(any("built from commit" in p for p in self.verify()))

    def test_a_rebuilt_candidate_with_the_same_content_but_another_manifest_is_refused(self):
        self.bound()
        manifest = json.loads((self.candidate / "release-candidate.json").read_text(encoding="utf-8"))
        manifest["limitations"] = ["changed"]
        self.write_manifest(manifest)
        self.assertTrue(any("manifest differs" in p for p in self.verify()))

    def test_a_candidate_that_changed_during_the_run_is_never_go(self):
        record, _ = preflight.candidate_record(self.candidate)
        document = self.write(candidate=record, candidate_after=dict(record, version="9.9.9"))
        self.assertEqual(document["verdict"], "NO-GO")

    def test_a_malformed_candidate_record_is_refused(self):
        self.bound()
        self.edit(candidate={"version": "0.1.0"})
        self.assertTrue(any("malformed receipt: the candidate record" in p for p in self.verify()))

    def test_deliverable_rows_with_a_missing_or_odd_kind_are_refused_not_crashed(self):
        self.bound()
        document = json.loads(self.path.read_text(encoding="utf-8"))
        for bad in ({"name": "x", "sha256": "a" * 64, "bytes": 1}, {"kind": 5}, "text", None):
            document["candidate"]["deliverables"][0] = bad
            self.path.write_text(json.dumps(document), encoding="utf-8")
            self.assertTrue(any("malformed receipt: the candidate record" in p for p in self.verify()))

    def test_candidate_cannot_be_combined_with_only(self):
        with self.assertRaises(SystemExit), mock.patch("sys.stderr", io.StringIO()):
            preflight.main(["--only", "version", "--candidate", str(self.candidate)])

    def test_main_refuses_an_inconsistent_candidate_and_writes_no_receipt(self):
        (self.candidate / "p.whl").write_bytes(b"edited")
        with mock.patch.object(preflight, "run", side_effect=AssertionError("no gates")), \
                mock.patch.object(preflight, "RECEIPT", self.path), mock.patch("sys.stdout", io.StringIO()) as out:
            self.assertEqual(preflight.main(["--candidate", str(self.candidate)]), 1)
        self.assertIn("REFUSED: candidate", out.getvalue())
        self.assertFalse(self.path.exists())

    def test_main_refuses_a_candidate_from_another_commit(self):
        self.make_candidate(commit="d" * 40)
        with mock.patch.object(preflight, "run", side_effect=AssertionError("no gates")), \
                mock.patch("sys.stdout", io.StringIO()) as out:
            self.assertEqual(preflight.main(["--candidate", str(self.candidate)]), 1)
        self.assertIn("different commit", out.getvalue())

    def test_the_command_verifies_the_pair(self):
        self.bound()
        with mock.patch.object(preflight, "SITE", self.site), mock.patch.object(preflight, "gates", return_value=self.gates), \
                mock.patch("sys.stdout", io.StringIO()):
            self.assertEqual(preflight.main(["--verify-receipt", str(self.path), "--candidate", str(self.candidate)]), 0)
            (self.candidate / "p.whl").write_bytes(b"edited")
            self.assertEqual(preflight.main(["--verify-receipt", str(self.path), "--candidate", str(self.candidate)]), 1)


class StudioFeedsTests(unittest.TestCase):
    def test_a_site_without_a_sitemap_fails_and_a_missing_folder_fails(self):
        from tools.verification import verify_studio_feeds
        with tempfile.TemporaryDirectory() as folder:
            self.assertTrue(verify_studio_feeds.problems(Path(folder)))
            self.assertEqual(verify_studio_feeds.main(["--site-dir", str(Path(folder) / "absent")]), 1)

    def test_real_studio_build_has_valid_feeds_sitemap_and_previews(self):
        from tools.publishing.build_studio_site import build_studio_site
        from tools.verification import verify_studio_feeds
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            library = root / "library"
            (library / "clips").mkdir(parents=True)
            clips = []
            for index in range(3):
                data = b"\x00\x00\x00\x18ftypisom" + f"fixture clip {index}".encode()
                clip_id = hashlib.sha256(data).hexdigest()[:12]
                relative = f"clips/{clip_id}.mp4"
                (library / relative).write_bytes(data)
                clips.append({"id": clip_id, "file": relative, "width": 480, "height": 270,
                              "orientation": "landscape", "duration_seconds": 2,
                              "bytes": len(data), "tags": {}})
            (library / "manifest.json").write_text(
                json.dumps({"schema": "simvltanea.public-demo/1", "clips": clips}), encoding="utf-8")
            site = root / "site"
            build_studio_site(site, library=library, commit="a" * 40)
            output = io.StringIO()
            with mock.patch("sys.stdout", output):
                self.assertEqual(verify_studio_feeds.main(["--site-dir", str(site)]), 0)
            self.assertIn("studio feeds ok", output.getvalue())


if __name__ == "__main__":
    unittest.main()
