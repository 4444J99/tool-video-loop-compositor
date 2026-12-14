"""The CI shards must together run every discovered test exactly once."""

from __future__ import annotations

import re
import unittest
from collections import Counter

from tools.paths import REPO_ROOT
from tools.verification import run_test_shard


def case(module: str, name: str) -> unittest.TestCase:
    kind = type("Case", (unittest.TestCase,), {name: lambda self: None, "__module__": module})
    return kind(name)


class PartitionTests(unittest.TestCase):
    def test_every_test_lands_in_exactly_one_shard(self):
        tests = [case(f"module_{number % 7}", f"test_{number}") for number in range(50)]
        shards = run_test_shard.partition(tests, 4)
        self.assertEqual(Counter(map(id, tests)), Counter(id(test) for shard in shards for test in shard))

    def test_a_module_is_never_split_and_order_is_kept(self):
        tests = [case(f"module_{number % 3}", f"test_{number:02}") for number in range(30)]
        shards = run_test_shard.partition(tests, 3)
        for shard in shards:
            self.assertEqual([tests.index(test) for test in shard],
                             sorted(tests.index(test) for test in shard))
        owners = [{run_test_shard.module_of(test) for test in shard} for shard in shards]
        self.assertEqual(3, sum(map(len, owners)))

    def test_the_heaviest_measured_module_gets_a_shard_to_itself(self):
        heavy = "tools.verification.test_verify_studio_accessibility"
        tests = [case(heavy, "test_audit")] + [case(f"module_{n}", "test_quick") for n in range(20)]
        shards = run_test_shard.partition(tests, 2)
        self.assertEqual([heavy], [run_test_shard.module_of(test) for test in shards[0]])
        self.assertEqual(20, len(shards[1]))

    def test_measured_modules_still_exist(self):
        """A renamed module would silently fall back to the default weight."""
        for name in run_test_shard.MODULE_SECONDS:
            relative = name.replace(".", "/") + ".py"
            base = "src" if name.startswith("simvltanea.") else "." if name.startswith("tools.") else "tests"
            self.assertTrue((REPO_ROOT / base / relative).is_file(), name)


class WorkflowTests(unittest.TestCase):
    def test_the_matrix_and_the_total_agree_and_the_gate_stays_named_test(self):
        workflow = (REPO_ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
        matrix = [int(n) for n in re.search(r"shard: \[([\d, ]+)\]", workflow).group(1).split(",")]
        total = int(re.search(r"--total (\d+)", workflow).group(1))
        self.assertEqual(list(range(1, total + 1)), matrix)
        self.assertRegex(workflow, r"\n  test:\n    needs: shard\n    if: always\(\)\n")


if __name__ == "__main__":
    unittest.main()
