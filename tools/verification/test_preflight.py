"""Go-live preflight verdict and privacy-safe receipt tests."""
from __future__ import annotations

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
            a.pop("checked_at"); b.pop("checked_at")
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
