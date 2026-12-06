from __future__ import annotations

from pathlib import Path
import tempfile
import tomllib
import unittest
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

from simvltanea import subprocess_retry as retry
from tools.verification import test_durations


class TestDurationReport(unittest.TestCase):
    def test_recorded_log_reports_slowest_total_and_policy_failure(self):
        log = """============================= slowest durations =============================
271.00s call tests/test_plain.py::test_slow
269.00s call tests/test_plain.py::test_near_limit
500.00s call src/simvltanea/browser/test_browser_live.py::test_start
1.00s setup tests/test_plain.py::test_slow
============================== 3 passed in 42.50s ==============================
"""
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "durations.log"
            path.write_text(log, encoding="utf-8")
            result = retry.run(
                [sys.executable, "-m", "tools.verification.test_durations", "--durations", str(path)],
                cwd=ROOT, capture_output=True, text=True, timeout=30,
            )
        self.assertEqual(result.returncode, 1)
        self.assertIn("Total: 42.50s", result.stdout)
        self.assertIn("[browser] src/simvltanea/browser/test_browser_live.py::test_start", result.stdout)
        self.assertIn("test_slow", result.stderr)
        self.assertNotIn("test_near_limit", result.stderr)

    def test_project_config_sets_the_default_budget_with_the_signal_method(self):
        config = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["tool"]["pytest"]["ini_options"]
        self.assertEqual(config["timeout"], 300)
        self.assertIn(config.get("timeout_method", "signal"), {"signal"})
        self.assertIn("tools.verification.timeout_policy", config["addopts"])

    def test_configured_timeout_fails_one_test_and_the_rest_still_run(self):
        """Run the project's own pytest settings (budget shortened) over a hanging test."""
        config = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["tool"]["pytest"]["ini_options"]
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "pytest.ini").write_text(
                "[pytest]\n"
                f"addopts = {config['addopts'].replace('--import-mode=importlib', '')} --durations=0\n"
                f"pythonpath = {ROOT}\n"
                "timeout = 1\n"
                + (f"timeout_method = {config['timeout_method']}\n" if "timeout_method" in config else ""),
                encoding="utf-8",
            )
            (root / "test_hang.py").write_text(
                "import time\n\ndef test_a_hang():\n    time.sleep(5)\n\ndef test_b_after():\n    pass\n",
                encoding="utf-8",
            )
            result = retry.run(
                [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider"],
                cwd=root, capture_output=True, text=True, timeout=60,
            )
            output = result.stdout + result.stderr
            self.assertEqual(result.returncode, 1, output)
            self.assertIn("1 failed, 1 passed", output)
            self.assertIn("Timeout", output)
            self.assertIn("slowest durations", output)
            (root / "pytest.log").write_text(output, encoding="utf-8")
            report = retry.run(
                [sys.executable, "-m", "tools.verification.test_durations", "--durations", str(root / "pytest.log")],
                cwd=ROOT, capture_output=True, text=True, timeout=30,
            )
        self.assertEqual(report.returncode, 1, report.stderr)
        self.assertIn("TIMEOUT test_hang.py::test_a_hang", report.stderr)
        self.assertIn("test_a_hang", report.stdout)

    def test_a_thread_method_log_is_reported_not_called_a_flag_error(self):
        log = "+++++ Timeout +++++\nstack dump\n"
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "thread.log"
            path.write_text(log, encoding="utf-8")
            result = retry.run(
                [sys.executable, "-m", "tools.verification.test_durations", "--durations", str(path)],
                cwd=ROOT, capture_output=True, text=True, timeout=30,
            )
        self.assertEqual(result.returncode, 1)
        self.assertIn("thread-method timeout", result.stderr)
        self.assertNotIn("produce the log with --durations=0", result.stderr)

    def test_long_classes_come_from_explicit_module_lists_not_name_words(self):
        from tools.verification.timeout_policy import duration_class

        self.assertEqual(duration_class("src/simvltanea/browser/test_browser_live.py::T::test_x"), "browser")
        self.assertEqual(duration_class("tools/media/test_play_benchmark.py::T::test_x"), "benchmark")
        self.assertEqual(duration_class("src/simvltanea/rendering/test_audio_render.py::T::test_x"), "render")
        self.assertIsNone(duration_class("src/simvltanea/browser/test_webkit_verifier.py::T::test_x"))
        self.assertIsNone(duration_class("authoring/test_play_clock.py::T::test_a_rate_outside_the_renderers_range"))


if __name__ == "__main__":
    unittest.main()
