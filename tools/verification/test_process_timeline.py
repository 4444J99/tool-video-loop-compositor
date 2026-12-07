"""Contract tests for the single-source process chronology."""
from __future__ import annotations

import copy
import unittest

from tools.publishing import process_timeline as timeline
from tools.publishing import process_captions


class ProcessTimelineTests(unittest.TestCase):
    def setUp(self):
        self.entries = timeline.load_timeline()

    def test_source_is_valid_and_generated_markdown_is_current(self):
        timeline.validate(self.entries)
        self.assertEqual(timeline.MARKDOWN.read_text(encoding="utf-8"),
                         timeline.render_markdown(self.entries))

    def test_slugs_are_explicit_unique_and_stable(self):
        expected = [
            "p-tripticks-lineage", "p-portvs-n-loop-engine", "p-continuity-proof-handoff",
            "p-simvltanea-canonical-home", "p-shared-engine-consumer",
            "p-functional-public-apis", "p-viewport-browser-renderer",
            "p-browser-studio-published", "p-library-living-field",
            "p-modular-lab-instrument", "p-direct-arrangement-editing",
            "p-spatial-panel-workspace", "p-parallel-composition-workspace",
            "p-lab-histories-reconciled", "p-launch-public-path",
            "p-deployed-studio-check",
        ]
        self.assertEqual([entry["slug"] for entry in self.entries], expected)
        rendered = timeline.render_markdown(self.entries)
        for slug in expected:
            self.assertIn(f'<a id="{slug}"></a>', rendered)
        # MD022: every heading needs a blank line above it, including after anchors.
        lines = rendered.split("\n")
        for i, line in enumerate(lines):
            if line.startswith("## "):
                self.assertEqual(lines[i - 1], "", line)

    def test_duplicate_and_invalid_slugs_are_rejected(self):
        changed = copy.deepcopy(self.entries)
        changed[1]["slug"] = changed[0]["slug"]
        with self.assertRaisesRegex(ValueError, "duplicate slug"):
            timeline.validate(changed)
        changed[1]["slug"] = "Mutable Title"
        with self.assertRaisesRegex(ValueError, "invalid explicit slug"):
            timeline.validate(changed)

    def test_every_entry_has_evidence(self):
        changed = copy.deepcopy(self.entries)
        changed[0]["evidence"] = []
        with self.assertRaisesRegex(ValueError, "no evidence link"):
            timeline.validate(changed)

    def test_repository_evidence_must_exist(self):
        changed = copy.deepcopy(self.entries)
        changed[0]["evidence"][0]["url"] = "docs/not-a-real-process-record.md"
        with self.assertRaisesRegex(ValueError, "does not exist"):
            timeline.validate(changed)

    def test_dates_are_ascending(self):
        changed = copy.deepcopy(self.entries)
        changed[1]["date"] = "2010-01-01"
        with self.assertRaisesRegex(ValueError, "ascending"):
            timeline.validate(changed)

    def test_pull_request_links_use_the_canonical_repository_shape(self):
        changed = copy.deepcopy(self.entries)
        changed[0]["evidence"][0]["url"] = "https://github.com/another/project/pull/1"
        with self.assertRaisesRegex(ValueError, "malformed pull-request"):
            timeline.validate(changed)

    def test_playable_versions_are_computed_into_date_windows(self):
        windows = timeline.catalog_links(self.entries)
        links = [(entry["date"], item["slug"])
                 for entry, items in zip(self.entries, windows) for item in items]
        self.assertIn(("2026-10-25", "viewport-composition"), links)
        self.assertIn(("2026-11-06", "studio-authored"), links)
        rendered = timeline.render_markdown(self.entries)
        for _, slug in links:
            self.assertIn(f"iterations.html#v-{slug}", rendered)

    def test_each_version_is_cited_under_exactly_one_entry(self):
        slugs = [item["slug"] for items in timeline.catalog_links(self.entries) for item in items]
        self.assertEqual(len(slugs), len(set(slugs)))

    def test_public_history_contains_every_event_and_playable_version_once(self):
        from simvltanea.browser import ENGINEERED_ITERATIONS, PUBLIC_SITE_URL
        from tools.publishing.history_page import history_html
        rendered = history_html(self.entries, ENGINEERED_ITERATIONS).decode()
        for entry in self.entries:
            self.assertEqual(rendered.count(f'id="{entry["slug"]}"'), 1)
        playable = [item for item in ENGINEERED_ITERATIONS if item.get("url")]
        for item in playable:
            self.assertEqual(rendered.count(f'id="v-{item["slug"]}"'), 1)
        self.assertIn(f'<link rel="canonical" href="{PUBLIC_SITE_URL}history/">', rendered)
        self.assertIn('aria-label="Jump to month"', rendered)
        self.assertIn(f'{len(self.entries)} process events and {len(playable)} playable versions', rendered)
        self.assertIn('Versions not cited by a process event (0)', rendered)
        self.assertNotIn('<script', rendered)

    def test_same_day_versions_are_cited_under_the_entry_each_is_about(self):
        links = {entry["title"]: [item["slug"] for item in items]
                 for entry, items in zip(self.entries, timeline.catalog_links(self.entries))}
        self.assertEqual(links["The editor becomes a spatial panel workspace"], ["panel-workspace"])
        self.assertEqual(links["Manual composition gets a parallel workspace"], ["parallel-workspace"])
        self.assertEqual(links["The two Lab histories are reconciled"], ["modular-integrated"])
        self.assertIn("modular-lab", links["The Modular Lab exposes the playback instrument"])

    def test_cited_versions_must_exist_be_unique_and_fall_in_the_entry_window(self):
        index = next(i for i, e in enumerate(self.entries) if "versions" in e)
        for slugs, message in ((["no-such-version"], "unknown version"),
                               (["studio-authored"], "outside its date window"),
                               ([], "non-empty list")):
            changed = copy.deepcopy(self.entries)
            changed[index]["versions"] = slugs
            with self.assertRaisesRegex(ValueError, message):
                timeline.validate(changed)
        changed = copy.deepcopy(self.entries)
        other = next(i for i, e in enumerate(changed) if i != index and "versions" in e)
        changed[other]["versions"] = changed[index]["versions"][:1]
        with self.assertRaisesRegex(ValueError, "already cited"):
            timeline.validate(changed)

    def test_every_catalog_version_is_cited_exactly_once(self):
        cited = [item["slug"] for items in timeline.catalog_links(self.entries) for item in items]
        for item in timeline._catalog():
            if item["date"] >= self.entries[0]["date"]:
                self.assertEqual(cited.count(item["slug"]), 1, item["slug"])

    def test_external_portvs_milestone_link_is_kept_and_other_foreign_pulls_are_refused(self):
        urls = [link["url"] for entry in self.entries for link in entry["evidence"]]
        self.assertIn("https://github.com/organvm/portvs/pull/9", urls)
        entry = {"date": "2026-01-01", "title": "t", "body": "b",
                 "evidence": [{"label": "x", "url": "https://github.com/other/repo/pull/1"}]}
        with self.assertRaises(ValueError):
            timeline.validate([entry])

    def test_every_entry_has_one_bounded_caption_and_permanent_link(self):
        captions = process_captions.process_captions(self.entries)
        self.assertEqual(len(captions), len(self.entries))
        self.assertEqual(len({entry["slug"] for entry, _ in captions}), len(self.entries))
        for entry, caption in captions:
            self.assertLessEqual(len(caption), process_captions.CAPTION_CHARACTER_LIMIT)
            self.assertTrue(caption.endswith(process_captions.permanent_url(entry)))
            sentence = process_captions.caption_sentence(entry)
            if sentence:
                self.assertIn(sentence, entry["body"].replace("`", ""))
                self.assertRegex(sentence, r"[.!?]$")
            self.assertNotIn("`", caption)

    def test_caption_links_resolve_to_the_anchors_rendered_on_the_page(self):
        from simvltanea.browser.browser_shell import _process_html
        page = _process_html("")
        for entry, caption in process_captions.process_captions(self.entries):
            fragment = caption.rsplit("#", 1)[1]
            self.assertEqual(fragment, entry["slug"])
            self.assertIn(f'id="{fragment}"', page)

    def test_caption_omits_an_overlong_sentence_instead_of_truncating(self):
        entry = copy.deepcopy(self.entries[0])
        entry["body"] = "One " + "unbroken " * 300 + "sentence."
        caption = process_captions.process_caption(entry)
        self.assertNotIn("unbroken", caption)
        self.assertLessEqual(len(caption), process_captions.CAPTION_CHARACTER_LIMIT)

    def test_caption_document_and_check_mode_are_current(self):
        self.assertEqual(process_captions.OUTPUT.read_text(encoding="utf-8"),
                         process_captions.render(self.entries))
        process_captions.generate(check=True)


if __name__ == "__main__":
    unittest.main()
