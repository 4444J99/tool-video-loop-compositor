#!/usr/bin/env python3
"""Run one balanced shard of the full ``unittest`` suite.

Discovery is exactly ``python3 -m unittest discover -s tests``, so the shards
together hold every test the unsharded command would run. Whole modules are
assigned to shards, which keeps module and class fixtures intact.
"""

from __future__ import annotations

import argparse
import sys
import unittest
from collections.abc import Iterator

from tools.paths import REPO_ROOT

# Seconds per module, measured on the green main run 48491246520 (bb15bfa).
# Only the ranking and rough size matter; refresh when a shard drifts long.
MODULE_SECONDS = {
    "tools.verification.test_verify_studio_accessibility": 1078,
    "simvltanea.browser.test_browser_studio": 452,
    "simvltanea.lab.test_lab_e2e": 439,
    "simvltanea.browser.test_browser_runtime": 403,
    "tools.verification.test_build_studio_site": 288,
    "simvltanea.browser.test_browser_audio": 250,
    "tools.media.test_studio_benchmark": 234,
    "simvltanea.browser.test_browser_export": 211,
    "simvltanea.browser.test_browser_continuity": 183,
    "tools.verification.test_verify_live_studio": 173,
    "simvltanea.browser.test_browser_studio_compositions": 153,
    "simvltanea.browser.test_browser_studio_deferred_recovery": 147,
    "tools.media.test_play_benchmark": 144,
    "tools.publishing.test_launch_captures": 137,
    "simvltanea.browser.test_browser_boundaries": 129,
    "simvltanea.browser.test_browser_studio_own_library": 111,
    "simvltanea.browser.test_browser_raster": 107,
    "simvltanea.browser.test_browser_compiler": 87,
    "simvltanea.rendering.test_composition_render": 86,
    "tools.verification.test_device_check": 80,
    "simvltanea.browser.test_browser_safety": 69,
    "simvltanea.browser.test_browser_studio_failures": 62,
    "tools.media.test_play_docs": 60,
    "test_studio_offline": 56,
    "simvltanea.browser.test_browser_live": 52,
    "simvltanea.browser.test_browser_clocking": 48,
    "simvltanea.browser.test_browser_native_rescue": 48,
    "simvltanea.browser.test_browser_studio_settlement": 48,
    "simvltanea.browser.test_browser_export_safety": 44,
    "simvltanea.browser.test_browser_boomerang": 43,
    "simvltanea.browser.test_browser_studio_touch": 43,
    "tools.media.test_measure_gravity": 38,
    "simvltanea.browser.test_browser_generated_filters": 37,
    "tools.verification.test_verify_rendered_budget": 37,
    "simvltanea.browser.test_browser_export_parity": 35,
    "tools.media.test_play_state": 32,
    "simvltanea.browser.test_browser_play": 30,
    "test_studio_e2e": 29,
    "simvltanea.authoring.test_play_mode_edges": 27,
    "simvltanea.browser.test_browser_native_rescue_ownership": 27,
    "tools.verification.test_verify_library_playback": 25,
}
SECONDS_PER_UNLISTED_TEST = 0.4


def flatten(suite: unittest.TestSuite) -> Iterator[unittest.TestCase]:
    for item in suite:
        if isinstance(item, unittest.TestSuite):
            yield from flatten(item)
        else:
            yield item


def discover() -> list[unittest.TestCase]:
    return list(flatten(unittest.TestLoader().discover(str(REPO_ROOT / "tests"))))


def module_of(test: unittest.TestCase) -> str:
    return type(test).__module__


def partition(tests: list[unittest.TestCase], total: int) -> list[list[unittest.TestCase]]:
    """Split ``tests`` into ``total`` lists, heaviest modules placed first.

    Each module goes to the currently lightest shard. Tests keep their
    discovery order inside a shard.
    """
    counts: dict[str, int] = {}
    for test in tests:
        counts[module_of(test)] = counts.get(module_of(test), 0) + 1
    weight = {name: MODULE_SECONDS.get(name, count * SECONDS_PER_UNLISTED_TEST)
              for name, count in counts.items()}
    loads = [0.0] * total
    owner: dict[str, int] = {}
    for name in sorted(weight, key=lambda module: (-weight[module], module)):
        owner[name] = loads.index(min(loads))
        loads[owner[name]] += weight[name]
    shards: list[list[unittest.TestCase]] = [[] for _ in range(total)]
    for test in tests:
        shards[owner[module_of(test)]].append(test)
    return shards


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--shard", type=int, required=True, help="1-based shard number")
    parser.add_argument("--total", type=int, required=True, help="number of shards")
    parser.add_argument("--list", action="store_true", help="print the shard's test ids and stop")
    args = parser.parse_args(argv)
    if not 1 <= args.shard <= args.total:
        parser.error("--shard must be between 1 and --total")

    tests = discover()
    selected = partition(tests, args.total)[args.shard - 1]
    if args.list:
        for test in selected:
            print(test.id())
        return 0
    print(f"shard {args.shard}/{args.total}: {len(selected)} of {len(tests)} discovered tests",
          flush=True)
    if not selected:
        print("shard selected no tests", file=sys.stderr)
        return 1
    runner = unittest.TextTestRunner(verbosity=2, warnings=None if sys.warnoptions else "default")
    return 0 if runner.run(unittest.TestSuite(selected)).wasSuccessful() else 1


if __name__ == "__main__":
    sys.exit(main())
