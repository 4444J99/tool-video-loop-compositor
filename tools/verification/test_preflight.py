"""Go-live preflight verdict and privacy-safe receipt tests."""
from __future__ import annotations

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
        results = preflight.run((gate,), runner=lambda *a, **k: subprocess.CompletedProcess(a[0], 7),
                                clock=lambda: 1.0)
        self.assertFalse(preflight.is_go(results))
        self.assertEqual(results[0]["reason"], "exited with status 7")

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


if __name__ == "__main__":
    unittest.main()
