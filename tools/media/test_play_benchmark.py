"""The play benchmark: a deterministic synthetic library, a sound report, and the speed budget (issue #180).

``PlayBudgetTests`` is the gate: it measures every play mode on the budget's synthetic library and fails when
start-up, time to first frame, the median clip switch, the whole run or the allocation peak of any mode is
over ``fixtures/play-benchmark/budget.json`` (times in calibration units, so the budget holds on slower and faster
machines alike). A mode over budget is measured again before the test fails, so one noisy run does not.
"""
from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

from simvltanea.authoring import play_engine
from simvltanea.authoring.play_presets import PRESETS
from tools.media import play_benchmark as pb

ROOT = Path(__file__).resolve().parents[2]
# The first 40 records of library seed 1, pinned: a change to the generator changes every recorded number.
LIBRARY_40_SHA256 = "80dee6687dd614ff4a918f866aa204eb8b4a056a87136f1374228fb25423c124"


class SyntheticLibraryTests(unittest.TestCase):
    def test_the_same_arguments_give_the_same_bytes(self):
        a, b = pb.synthetic_library(500), pb.synthetic_library(500)
        self.assertEqual(pb.library_digest(a), pb.library_digest(b))
        self.assertNotEqual(pb.library_digest(a), pb.library_digest(pb.synthetic_library(500, seed=2)))
        self.assertEqual(pb.synthetic_library(600)[:500], a)            # growing the library keeps the first records

    def test_the_library_is_pinned(self):
        self.assertEqual(pb.library_digest(pb.synthetic_library(40)), LIBRARY_40_SHA256)

    def test_another_process_with_another_hash_seed_gives_the_same_bytes(self):
        code = "from tools.media import play_benchmark as pb; print(pb.library_digest(pb.synthetic_library(300)))"
        digests = set()
        for hash_seed in ("0", "12345"):
            env = {**os.environ, "PYTHONHASHSEED": hash_seed}
            env["PYTHONPATH"] = os.pathsep.join([str(ROOT), str(ROOT / "src"), env.get("PYTHONPATH", "")])
            out = subprocess.run([sys.executable, "-c", code], cwd=ROOT, env=env, capture_output=True, text=True,
                                 check=True)
            digests.add(out.stdout.strip())
        self.assertEqual(digests, {pb.library_digest(pb.synthetic_library(300))})

    def test_records_have_the_shape_the_scheduler_reads_and_some_are_excluded(self):
        pool = pb.synthetic_library(2000)
        self.assertEqual(len({r["id"] for r in pool}), 2000)
        out = play_engine.schedule_play(pool, 5, PRESETS["sticky"], 20, 24, 7)
        excluded = out["report"]["excluded_counts"]
        self.assertGreater(out["report"]["eligible"], 1700)
        for reason in ("safety", "duplicate_bytes"):
            self.assertIn(reason, excluded)
        untagged = sum(1 for r in pool if r["analysis"] is None)
        self.assertTrue(50 < untagged < 200, untagged)
        self.assertTrue(all(r["captured_at"] and r["features"]["palette"] for r in pool))

    def test_every_mode_runs_on_it(self):
        pool = pb.synthetic_library(1500)
        for name, config in sorted(PRESETS.items()):
            with self.subTest(mode=name):
                out = play_engine.schedule_play(pool, 5, config, 20, 24, 7)
                self.assertGreater(len(out["schedule"].changes), 0)

    def test_bad_sizes_are_refused(self):
        for size in (0, -3, True, 2.5, "10"):
            with self.assertRaises(ValueError):
                pb.synthetic_library(size)


class ReportTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.report = pb.run_benchmark(size=600, modes=["random", "sticky", "round_tags"], duration=12, repeat=2)

    def test_every_metric_is_reported_for_every_mode(self):
        self.assertEqual(self.report["schema"], pb.SCHEMA)
        self.assertEqual(sorted(self.report["modes"]), ["random", "round_tags", "sticky"])
        self.assertGreater(self.report["calibration_ms"], 0)
        for name, result in self.report["modes"].items():
            with self.subTest(mode=name):
                for key in pb.REPORTED_TIMES:
                    self.assertGreaterEqual(result[key], 0)
                self.assertLessEqual(result["startup_ms"], result["first_frame_ms"])
                self.assertLessEqual(result["first_frame_ms"], result["total_ms"])
                self.assertLessEqual(result["switch_median_ms"], result["switch_p95_ms"])
                self.assertLessEqual(result["switch_p95_ms"], result["switch_max_ms"])
                self.assertEqual(sorted(result["units"]), sorted(pb.TIME_METRICS))
                self.assertGreater(result["peak_kib"], 0)
                self.assertGreater(result["work"]["changes"], 0)

    def test_what_a_run_produced_is_deterministic(self):
        again = pb.run_benchmark(size=600, modes=["sticky", "random", "round_tags"], duration=12, repeat=1, memory=False)
        self.assertEqual({k: v["work"] for k, v in again["modes"].items()},
                         {k: v["work"] for k, v in self.report["modes"].items()})
        self.assertEqual(again["library"]["sha256"], self.report["library"]["sha256"])
        direct = play_engine.schedule_play(pb.synthetic_library(600), 5, PRESETS["sticky"], 12, 24, 7)
        self.assertEqual(len(direct["schedule"].changes), self.report["modes"]["sticky"]["work"]["changes"])

    def test_the_instrumented_engine_is_removed_afterwards(self):
        self.assertEqual(play_engine.Engine.__name__, "Engine")

    def test_unknown_modes_are_refused(self):
        with self.assertRaises(ValueError):
            pb.run_benchmark(size=50, modes=["no_such_mode"], repeat=1)

    def test_a_budget_from_the_report_passes_and_a_tighter_one_fails(self):
        budget = pb.budget_from_report(self.report)
        self.assertEqual(budget["schema"], pb.BUDGET_SCHEMA)
        self.assertEqual(pb.over_budget(self.report, budget), [])
        tight = json.loads(json.dumps(budget))
        tight["modes"]["sticky"]["time_units"]["total_ms"] = self.report["modes"]["sticky"]["units"]["total_ms"] / 2
        tight["modes"]["random"]["peak_kib"] = 1
        problems = pb.over_budget(self.report, tight)
        self.assertEqual(len(problems), 2)
        self.assertTrue(problems[0].startswith("random: peak memory"))
        self.assertTrue(problems[1].startswith("sticky: total_ms"))
        del tight["modes"]["round_tags"]
        self.assertIn("round_tags: no budget recorded for this mode", pb.over_budget(self.report, tight))

    def test_the_command_writes_a_report_and_a_budget(self):
        with tempfile.TemporaryDirectory() as tmp:
            out, budget = Path(tmp, "report.json"), Path(tmp, "budget.json")
            stdout, stderr = io.StringIO(), io.StringIO()
            with redirect_stdout(stdout), redirect_stderr(stderr):
                code = pb.main(["--size", "300", "--mode", "random", "--duration", "10", "--repeat", "1",
                                "--out", str(out), "--write-budget", str(budget)])
            self.assertEqual(code, 0)
            self.assertIn("random", stdout.getvalue())
            report = json.loads(out.read_text())
            self.assertEqual(report["parameters"]["size"], 300)
            self.assertEqual(pb.load_budget(budget)["parameters"]["size"], 300)
            with redirect_stdout(io.StringIO()), redirect_stderr(stderr):
                self.assertEqual(pb.main(["--size", "0"]), 2)
                self.assertEqual(pb.main(["--size", "50", "--mode", "nope"]), 2)


class PlayBudgetTests(unittest.TestCase):
    """The gate: no play mode is materially slower, or larger, than the recorded budget."""

    def test_the_budget_covers_every_play_mode(self):
        budget = pb.load_budget()
        self.assertEqual(sorted(budget["modes"]), sorted(PRESETS))
        self.assertGreaterEqual(budget["parameters"]["size"], 10_000)

    def test_every_mode_is_within_its_budget(self):
        report, problems = pb.check_budget(pb.load_budget())
        self.assertEqual(problems, [], "\n" + pb.format_table(report) + "\nover budget:\n" + "\n".join(problems))


if __name__ == "__main__":
    unittest.main()
