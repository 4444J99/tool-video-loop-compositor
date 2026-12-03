"""Completeness checks for the generated Versions/Iterations catalog."""
import json
import unittest
from unittest import mock


from simvltanea.browser.browser_iterations import ENGINEERED_ITERATIONS
from tools.paths import REPO_ROOT
from tools.publishing.version_catalog import (generate, iteration_slugs, render_markdown,
                                              verify_inputs)


class VersionCatalogTest(unittest.TestCase):
    def test_every_source_appears_exactly_once(self):
        by_kind = {}
        for item in ENGINEERED_ITERATIONS:
            by_kind.setdefault(item["kind"], []).append(item["source_id"])

        engineered = by_kind.get("replay", []) + by_kind.get("studio", []) + by_kind.get("lab", [])
        tags = [item["name"] for item in json.loads(
            (REPO_ROOT / "config/version-tags.json").read_text())["tags"]]
        registry = json.loads((REPO_ROOT / "editions/registry.json").read_text())["editions"]
        editions = [item["slug"] for item in registry if item["public_catalog"]["public"]]
        self.assertCountEqual(engineered, iteration_slugs())
        self.assertCountEqual(by_kind.get("tag", []), tags)
        self.assertCountEqual(by_kind.get("edition", []), editions)
        self.assertEqual(len({(item["kind"], item["source_id"]) for item in ENGINEERED_ITERATIONS}),
                         len(ENGINEERED_ITERATIONS))

    def test_tag_snapshot_is_required_even_when_checkout_has_no_tags(self):
        with mock.patch("tools.publishing.version_catalog.local_tags", return_value=set()):
            problems = verify_inputs()
        self.assertEqual(len(problems), 1)
        self.assertIn("stale", problems[0])

    def test_private_editions_and_registry_notes_are_not_published(self):
        registry = json.loads((REPO_ROOT / "editions/registry.json").read_text())["editions"]
        private = {item["slug"] for item in registry if not item["public_catalog"]["public"]}
        published = {item["source_id"] for item in ENGINEERED_ITERATIONS if item["kind"] == "edition"}
        self.assertTrue(private)
        self.assertTrue(private.isdisjoint(published))
        rendered = render_markdown(ENGINEERED_ITERATIONS)
        for item in registry:
            self.assertNotIn(item["note"], rendered)

    def test_editions_use_explicit_public_provenance_and_summaries(self):
        registry = {item["slug"]: item for item in json.loads(
            (REPO_ROOT / "editions/registry.json").read_text())["editions"]}
        for item in (x for x in ENGINEERED_ITERATIONS if x["kind"] == "edition"):
            source = registry[item["source_id"]]["public_catalog"]
            self.assertEqual(item["committed_at"], source["committed_at"])
            self.assertEqual(item["revision"], source["revision"])
            sentences = [part for part in item["description"].split(". ") if part]
            self.assertGreaterEqual(len(sentences), 2)
            self.assertLessEqual(len(sentences), 4)
            self.assertNotIn("Compared with the preceding catalog entry", item["description"])

    def test_markdown_is_rendered_from_the_browser_catalog(self):
        expected = render_markdown(list(ENGINEERED_ITERATIONS))
        self.assertEqual((REPO_ROOT / "VERSIONS.md").read_text(), expected)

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
