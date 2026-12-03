"""Completeness checks for the generated Versions/Iterations catalog."""
import json
import unittest

from simvltanea.browser.browser_iterations import ENGINEERED_ITERATIONS
from tools.paths import REPO_ROOT
from tools.publishing.version_catalog import generate, iteration_slugs


class VersionCatalogTest(unittest.TestCase):
    def test_every_source_appears_exactly_once(self):
        by_kind = {}
        for item in ENGINEERED_ITERATIONS:
            by_kind.setdefault(item["kind"], []).append(item["source_id"])

        engineered = by_kind.get("replay", []) + by_kind.get("studio", []) + by_kind.get("lab", [])
        tags = [item["name"] for item in json.loads(
            (REPO_ROOT / "config/version-tags.json").read_text())["tags"]]
        editions = [item["slug"] for item in json.loads(
            (REPO_ROOT / "editions/registry.json").read_text())["editions"]]
        self.assertCountEqual(engineered, iteration_slugs())
        self.assertCountEqual(by_kind.get("tag", []), tags)
        self.assertCountEqual(by_kind.get("edition", []), editions)
        self.assertEqual(len({(item["kind"], item["source_id"]) for item in ENGINEERED_ITERATIONS}),
                         len(ENGINEERED_ITERATIONS))

    def test_generated_files_are_current(self):
        generate(check=True)

    def test_entries_are_chronological_and_factual(self):
        stamps = [item["committed_at"] for item in ENGINEERED_ITERATIONS]
        self.assertEqual(stamps, sorted(stamps))
        for item in ENGINEERED_ITERATIONS:
            self.assertGreaterEqual(item["description"].count("."), 2, item["title"])
            self.assertLessEqual(item["description"].count("."), 4, item["title"])


if __name__ == "__main__":
    unittest.main()
