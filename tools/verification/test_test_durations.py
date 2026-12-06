from __future__ import annotations

from pathlib import Path
import tempfile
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
500.00s call tests/test_browser_player.py::test_start
1.00s setup tests/test_plain.py::test_slow
============================== 3 passed in 42.50s ==============================
"""
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "durations.log"
            path.write_text(log, encoding="utf-8")
            result = retry.run(
                ["python3", "-m", "tools.verification.test_durations", "--durations", str(path)],
                capture_output=True, text=True, timeout=30,
            )
        self.assertEqual(result.returncode, 1)
        self.assertIn("Total: 42.50s", result.stdout)
        self.assertIn("[browser] tests/test_browser_player.py::test_start", result.stdout)
        self.assertIn("test_slow", result.stderr)
        self.assertNotIn("test_near_limit", result.stderr)

    def test_pytest_timeout_interrupts_a_sleeping_test(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "test_hang.py").write_text(
                "import time\n\ndef test_hang():\n    time.sleep(1)\n", encoding="utf-8"
            )
            result = retry.run(
                ["python3", "-m", "pytest", "-q", "--timeout=0.05", "--timeout-method=thread"],
                cwd=root, capture_output=True, text=True, timeout=10,
            )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Timeout", result.stdout + result.stderr)


if __name__ == "__main__":
    unittest.main()
