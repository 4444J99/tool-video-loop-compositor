"""Completeness checks for the generated Versions/Iterations catalog."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
from datetime import date


from simvltanea.browser import ENGINEERED_ITERATIONS
from simvltanea.browser.browser_iterations import (catalog_counts, catalog_groups,
                                                   verify_playable_progression)
from tools.paths import REPO_ROOT
from simvltanea.browser.edition_diagrams import (MAX_DIAGRAM_BYTES, configuration_svg, derive_configuration,
                                                 diagram_alt, diagram_path, validate_configuration)
from tools.publishing.version_catalog import (DESCRIPTION_PLACEHOLDER, require_tag_descriptions, generate, iteration_slugs, refresh_tag_snapshot,
                                              render_markdown, verify_inputs)
from tools.verification.verify_preserved_deployments import load as load_availability, validate as validate_availability


class VersionCatalogTest(unittest.TestCase):
    def test_preserved_deployment_record_has_one_current_entry_per_external_version(self):
        self.assertEqual(validate_availability(load_availability()), [])
        external = {item["slug"] for item in ENGINEERED_ITERATIONS if item["kind"] == "deployment"}
        recorded = {item["slug"] for item in load_availability()["deployments"]}
        self.assertEqual(recorded, external)
        self.assertTrue(all("availability" not in item for item in ENGINEERED_ITERATIONS
                            if item["kind"] != "deployment"))

    def test_preserved_deployment_checker_accepts_a_refresh_made_today(self):
        record = load_availability()
        for deployment in record["deployments"]:
            deployment["last_verified"] = date.today().isoformat()
        self.assertEqual(validate_availability(record), [])

    def test_preserved_deployment_checker_reports_non_string_fields_without_crashing(self):
        record = load_availability()
        record["deployments"][0]["slug"] = []
        record["deployments"][1]["url"] = 5
        errors = validate_availability(record)
        self.assertTrue(any("fields must be strings" in e for e in errors))

    def test_preserved_deployment_checker_does_not_construct_the_display_catalog(self):
        script = (
            "import sys; sys.modules['simvltanea.browser'] = None; "
            "import tools.verification.verify_preserved_deployments"
        )
        subprocess.run([sys.executable, "-c", script], cwd=REPO_ROOT, check=True)

    def test_preserved_deployment_checker_reports_malformed_urls_and_continues(self):
        record = load_availability()
        record["deployments"][0]["url"] = "https://["
        record["deployments"][1]["status"] = "wrong"
        errors = validate_availability(record, today=date(2026, 12, 7))
        self.assertTrue(any("URL must use HTTPS" in error for error in errors))
        self.assertTrue(any("status must be" in error for error in errors))

    def test_preserved_deployment_checker_rejects_noncanonical_iso_dates(self):
        record = load_availability()
        record["deployments"][0]["last_verified"] = "20261207"
        errors = validate_availability(record, today=date(2026, 12, 7))
        self.assertTrue(any("ISO date (YYYY-MM-DD)" in error for error in errors))

    def test_preserved_deployment_checker_rejects_unknown_hosts_missing_records_and_duplicates(self):
        record = load_availability()
        unknown = json.loads(json.dumps(record))
        unknown["deployments"][0]["url"] = "https://example.org/"
        self.assertTrue(any("allowlisted" in error for error in
                            validate_availability(unknown, today=date(2026, 12, 6))))

        missing = json.loads(json.dumps(record))
        missing["deployments"].pop()
        self.assertTrue(any("missing availability" in error for error in
                            validate_availability(missing, today=date(2026, 12, 6))))

        duplicate = json.loads(json.dumps(record))
        duplicate["deployments"].append(dict(duplicate["deployments"][0]))
        self.assertTrue(any("duplicate deployment slugs" in error for error in
                            validate_availability(duplicate, today=date(2026, 12, 6))))

    def test_preserved_deployment_checker_rejects_a_foreign_catalog_host(self):
        from tools.verification import verify_preserved_deployments as checker
        record = load_availability()
        foreign = [dict(item) for item in checker.DEPLOYED_ITERATIONS]
        foreign[0]["url"] = "https://evil.example.org/"
        record = json.loads(json.dumps(record))
        record["deployments"][0]["url"] = "https://evil.example.org/"
        with mock.patch.object(checker, "DEPLOYED_ITERATIONS", tuple(foreign)):
            errors = checker.validate(record, today=date(2026, 12, 6))
        self.assertTrue(any("allowlisted" in error for error in errors))

    def test_availability_record_ships_in_the_package_and_missing_slug_is_actionable(self):
        from simvltanea.browser import browser_iterations as bi
        self.assertTrue(bi.AVAILABILITY_RECORD.is_file())
        self.assertEqual(bi.AVAILABILITY_RECORD.parent.name, "browser")
        pyproject = (REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8")
        self.assertIn("preserved_deployments.json", pyproject)
        with self.assertRaisesRegex(ValueError, "no availability record for deployment 'nope'"):
            bi._availability_for("nope", {})

    def test_packaged_availability_rejects_non_string_slugs_without_typeerror(self):
        from simvltanea.browser import browser_iterations as bi
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "preserved_deployments.json"
            path.write_text(json.dumps({
                "schema": "simvltanea.preserved-deployments/1",
                "deployments": [{"slug": [], "url": "https://aaaaaaaa.loop-compositor-studio.pages.dev/",
                                 "status": "preserved external site", "last_verified": "2026-12-06"}],
            }), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "non-string slug"):
                bi._deployment_availability(path)

    def test_packaged_availability_rejects_missing_or_non_string_status_and_last_verified(self):
        from simvltanea.browser import browser_iterations as bi
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "preserved_deployments.json"
            base = {"slug": "aaaaaaaa.loop-compositor-studio.pages.dev",
                    "url": "https://aaaaaaaa.loop-compositor-studio.pages.dev/",
                    "status": "preserved external site", "last_verified": "2026-12-06"}
            for bad in (
                dict(base, status=None),
                dict(base, last_verified=None),
                {k: v for k, v in base.items() if k != "status"},
                {k: v for k, v in base.items() if k != "last_verified"},
                dict(base, status=7, last_verified="2026-12-06"),
                dict(base, status="preserved external site", last_verified=20261206),
            ):
                path.write_text(json.dumps({
                    "schema": "simvltanea.preserved-deployments/1",
                    "deployments": [bad],
                }), encoding="utf-8")
                with self.assertRaisesRegex(ValueError, "status and last_verified"):
                    bi._deployment_availability(path)

    def test_preserved_deployment_checker_explains_stale_manual_review(self):
        record = load_availability()
        record["deployments"][0]["last_verified"] = "2026-01-01"
        errors = validate_availability(record, today=date(2026, 12, 6))
        self.assertTrue(any("manually verify it and update last_verified" in error for error in errors))

    def test_every_source_appears_exactly_once(self):
        by_kind = {}
        for item in ENGINEERED_ITERATIONS:
            if "source_id" in item:
                by_kind.setdefault(item["kind"], []).append(item["source_id"])

        engineered = by_kind.get("replay", []) + by_kind.get("studio", []) + by_kind.get("lab", [])
        tags = [item["name"] for item in json.loads(
            (REPO_ROOT / "config/version-tags.json").read_text())["tags"]]
        registry = json.loads((REPO_ROOT / "editions/registry.json").read_text())["editions"]
        editions = [item["slug"] for item in registry if item["public_catalog"]["public"]]
        withheld = [item for item in registry if not item["public_catalog"]["public"]]
        self.assertCountEqual(engineered, iteration_slugs())
        self.assertCountEqual(by_kind.get("tag", []), tags)
        self.assertCountEqual(by_kind.get("edition", []), editions)
        self.assertEqual(sum("source_id" not in item for item in ENGINEERED_ITERATIONS
                             if item["kind"] == "edition"), len(withheld))
        self.assertEqual(len({(item["kind"], item.get("source_id", item["slug"])) for item in ENGINEERED_ITERATIONS}),
                         len(ENGINEERED_ITERATIONS))

    def test_tag_snapshot_is_required_even_when_checkout_has_no_tags(self):
        with mock.patch("tools.publishing.version_catalog.local_tags", return_value=set()):
            problems = verify_inputs()
        self.assertEqual(len(problems), 1)
        self.assertIn("stale", problems[0])

    def test_refresh_records_new_tags_with_a_placeholder_the_checks_reject(self):
        self.assertEqual(
            DESCRIPTION_PLACEHOLDER,
            "DESCRIPTION REQUIRED: replace with one or two reviewed sentences.",
        )
        candidate = {"schema": "simvltanea.git-tags/1", "repository": "example", "tags": [
            {"name": "new-tag", "revision": "a" * 40, "committed_at": "2026-12-01T00:00:00Z",
             "message": "subject", "title": None, "description": None},
        ]}
        with tempfile.TemporaryDirectory() as directory:
            snapshot = Path(directory) / "version-tags.json"
            with mock.patch("tools.publishing.version_catalog.TAG_SNAPSHOT", snapshot), \
                    mock.patch("tools.publishing.version_catalog.tag_snapshot", return_value=candidate):
                refresh_tag_snapshot()
                written = json.loads(snapshot.read_text())["tags"][0]
                self.assertEqual(written["revision"], "a" * 40)
                self.assertEqual(written["description"], DESCRIPTION_PLACEHOLDER)
                with self.assertRaisesRegex(SystemExit, "new-tag"):
                    require_tag_descriptions(json.loads(snapshot.read_text()))

    def test_tag_visitor_text_is_complete_plain_and_distinct(self):
        source = json.loads((REPO_ROOT / "config/version-tags.json").read_text())
        require_tag_descriptions(source)
        tags = source["tags"]
        self.assertTrue(all(item["title"] != item["name"] for item in tags))
        self.assertEqual(len({item["description"] for item in tags}), len(tags))

    def test_tag_visitor_text_rejects_each_unreviewed_form(self):
        base = {"name": "archive/example", "revision": "a" * 40,
                "committed_at": "2026-01-01T00:00:00Z", "message": "subject",
                "title": "Example milestone", "description": "A clear description."}
        cases = (
            ("title", ""), ("title", base["name"]), ("description", ""),
            ("title", "archive/other"),
            ("description", DESCRIPTION_PLACEHOLDER),
            ("description", "One. Two. Three."),
            ("description", "Internal housekeeping removed ambient Git settings."),
        )
        for field, value in cases:
            with self.subTest(field=field, value=value):
                item = dict(base, **{field: value})
                with self.assertRaises(SystemExit):
                    require_tag_descriptions({"tags": [item]})
        with self.assertRaisesRegex(SystemExit, "unique"):
            require_tag_descriptions({"tags": [base, dict(base, name="archive/other")]})

    def test_withheld_editions_are_redacted_but_catalogued(self):
        registry = json.loads((REPO_ROOT / "editions/registry.json").read_text())["editions"]
        withheld = {item["slug"] for item in registry if not item["public_catalog"]["public"]}
        published = {item["source_id"] for item in ENGINEERED_ITERATIONS
                     if item["kind"] == "edition" and "source_id" in item}
        self.assertTrue(withheld)
        self.assertTrue(withheld.isdisjoint(published))
        rendered = render_markdown(ENGINEERED_ITERATIONS)
        for item in registry:
            self.assertNotIn(item["note"], rendered)
            if item["slug"] in withheld:
                self.assertNotIn(item["slug"], rendered)
                self.assertNotIn(json.dumps(item["source"], sort_keys=True), rendered)
        redacted = [item for item in ENGINEERED_ITERATIONS if item["title"] == "Withheld edition"]
        self.assertEqual(len(redacted), len(withheld))
        self.assertTrue(all("source_id" not in item for item in redacted))

    def test_public_editions_have_bounded_media_free_configuration_diagrams(self):
        registry = json.loads((REPO_ROOT / "editions/registry.json").read_text())["editions"]
        public = {item["slug"]: item for item in registry if item["public_catalog"]["public"]}
        records = {item["source_id"]: item for item in ENGINEERED_ITERATIONS
                   if item["kind"] == "edition" and "source_id" in item}
        self.assertEqual(set(records), set(public))
        for slug, item in records.items():
            self.assertNotIn("configuration", public[slug]["public_catalog"])
            config = derive_configuration(public[slug])
            self.assertEqual(item["configuration"], config)
            data = configuration_svg(config)
            text = data.decode("utf-8")
            self.assertLess(len(data), MAX_DIAGRAM_BYTES)
            self.assertIn("CONFIGURATION, NOT REPLAY", text)
            self.assertNotIn("<image", text)
            self.assertNotIn("<script", text)
            self.assertNotIn("href=", text)
            self.assertNotIn("file:", text)
            self.assertEqual(diagram_path(item["slug"]), f"edition-configuration-{item['slug'].removeprefix('edition-')}.svg")
            self.assertTrue(diagram_alt(config).startswith("Configuration, not replay:"))
        for slug, key in (("accidents", "fracture_cells"), ("ballerina", "score_cells"),
                          ("glitche", "signal_cells")):
            expected = [[cell[name] for name in ("x", "y", "width", "height")]
                        for cell in public[slug]["visual_sketch"][key]]
            self.assertEqual(records[slug]["configuration"]["layouts"][0]["cells"], expected)

    def test_panel_counts_are_pinned_per_edition_and_prefer_structured_fields(self):
        registry = json.loads((REPO_ROOT / "editions/registry.json").read_text())["editions"]
        for item in registry:
            if item["public_catalog"]["public"] and item.get("family") == "simultaneous_field":
                if item["slug"] == "simvltanea-inaugural":
                    self.assertEqual(derive_configuration(item)["counts"], [3, 4, 5, 6])
        base = {"family": "simultaneous_field", "note": "shown in 2 rooms over 3 nights",
                "composition": {"panel_arrangement_role": "authored pairs", "arrangement_model_role": "x",
                                "panel_counts": [6, 4, 4]}}
        self.assertEqual(derive_configuration(base)["counts"], [4, 6])
        base["composition"]["panel_counts"] = [4, "6"]
        with self.assertRaisesRegex(ValueError, "panel_counts"):
            derive_configuration(base)
        del base["composition"]["panel_counts"]
        base["note"] = "no numbers here"
        with self.assertRaisesRegex(ValueError, "panel_counts"):
            derive_configuration(base)

    def test_withheld_editions_have_no_configuration_or_diagram_identity(self):
        withheld = [item for item in ENGINEERED_ITERATIONS
                    if item["kind"] == "edition" and "source_id" not in item]
        self.assertTrue(withheld)
        self.assertTrue(all("configuration" not in item for item in withheld))
        self.assertTrue(all(item["title"] == "Withheld edition" for item in withheld))

    def test_configuration_validation_rejects_unregistered_or_inferred_values(self):
        invalid = (
            {"unit": "panels", "counts": [3], "layouts": []},
            {"unit": "panels", "counts": [3, 3], "layouts": [{"label": "x", "cells": []}]},
            {"unit": "panels", "counts": [0], "layouts": [{"label": "x", "cells": []}]},
            {"unit": "claim", "counts": [3], "layouts": [{"label": "x", "cells": []}]},
        )
        for value in invalid:
            with self.subTest(value=value), self.assertRaises(ValueError):
                validate_configuration(value)

    def test_groups_and_counts_are_derived_and_no_section_can_be_empty(self):
        groups = catalog_groups()
        self.assertEqual([heading for heading, _ in groups],
                         ["Playable versions", "Editions", "Repository milestones"])
        self.assertEqual(catalog_counts(), tuple(len(items) for _, items in groups))
        self.assertTrue(all(items for _, items in groups))
        for heading, _ in groups:
            with self.subTest(heading=heading):
                reduced = [item for item in ENGINEERED_ITERATIONS
                           if not ((heading == "Playable versions" and item.get("url")) or
                                   (heading == "Editions" and item["kind"] == "edition") or
                                   (heading == "Repository milestones" and item["kind"] == "tag"))]
                with self.assertRaisesRegex(ValueError, "section"):
                    catalog_groups(reduced)

    def test_rendered_counts_change_with_catalog_data_instead_of_being_typed(self):
        groups = catalog_groups()
        original = render_markdown(ENGINEERED_ITERATIONS)
        playable = groups[0][1][0]
        changed = [item for item in ENGINEERED_ITERATIONS if item is not playable]
        changed.append(dict(playable, slug="count-proof", source_id="count-proof"))
        # Replacing one record keeps the count; adding another must change only the derived heading.
        changed.append(dict(playable, slug="count-proof-two", source_id="count-proof-two"))
        self.assertIn(f"## Playable versions ({catalog_counts()[0]})", original)
        self.assertIn(f"## Playable versions ({catalog_counts(changed)[0]})", render_markdown(changed))

    def test_editions_use_explicit_public_provenance_and_summaries(self):
        registry = {item["slug"]: item for item in json.loads(
            (REPO_ROOT / "editions/registry.json").read_text())["editions"]}
        for item in (x for x in ENGINEERED_ITERATIONS if x["kind"] == "edition"):
            if "source_id" not in item:
                continue
            source = registry[item["source_id"]]["public_catalog"]
            self.assertEqual(item["committed_at"], source["committed_at"])
            self.assertEqual(item["revision"], source["revision"])
            sentences = [part for part in item["description"].split(". ") if part]
            self.assertGreaterEqual(len(sentences), 2)
            self.assertLessEqual(len(sentences), 4)
            self.assertNotIn("Compared with the preceding catalog entry", item["description"])

        ballerina = registry["ballerina"]["public_catalog"]["description"]
        self.assertIn("one more still image to guide", ballerina)
        self.assertIn("still images into motion", ballerina)
        self.assertNotIn("one video", ballerina)
        self.assertNotIn("a second video", ballerina)

    def test_public_edition_provenance_matches_source_history(self):
        expected = {
            "simvltanea-inaugural": ("2026-09-10T17:00:31Z", "362d58855578546b8a97959156b6d197d0bed6de"),
            "accidents": ("2026-09-10T15:59:51Z", "65510a93c3b9842b6a6b428964681d5a0aacead4"),
            "ballerina": ("2026-09-10T15:59:51Z", "65510a93c3b9842b6a6b428964681d5a0aacead4"),
            "noonlight": ("2026-09-10T15:59:51Z", "65510a93c3b9842b6a6b428964681d5a0aacead4"),
            "glitche": ("2026-09-10T15:59:51Z", "65510a93c3b9842b6a6b428964681d5a0aacead4"),
            "porn": ("2026-09-10T15:59:51Z", "65510a93c3b9842b6a6b428964681d5a0aacead4"),
            "simvltanea-slice": ("2026-09-10T23:58:12Z", "7577a9ce36052d7f0d966206a02d06eff216f68f"),
        }
        editions = {item["source_id"]: item for item in ENGINEERED_ITERATIONS
                    if item["kind"] == "edition" and "source_id" in item}
        for slug, provenance in expected.items():
            if slug not in ("porn", "simvl-live"):
                self.assertEqual((editions[slug]["committed_at"], editions[slug]["revision"]), provenance)

    def test_tag_aliases_state_that_they_have_no_implementation_change(self):
        tags = [item for item in ENGINEERED_ITERATIONS if item["kind"] == "tag"]
        duplicate_revisions = {tag["revision"] for tag in tags
                               if sum(other["revision"] == tag["revision"] for other in tags) > 1}
        for tag in tags:
            if "/lane/" in tag["source_id"]:
                self.assertIn(tag["revision"], duplicate_revisions)
                self.assertIn("no implementation change", tag["description"])

    def test_authored_loops_does_not_claim_unlimited_track_support(self):
        authored = next(item for item in ENGINEERED_ITERATIONS if item["slug"] == "authored-loops")
        self.assertIn("multiple independent loops", authored["description"])
        self.assertNotIn("any number of loops", authored["description"])

    def test_tag_summaries_do_not_repeat_tag_metadata_or_commit_subjects(self):
        snapshot = json.loads((REPO_ROOT / "config/version-tags.json").read_text())["tags"]
        for tag in snapshot:
            self.assertNotIn("preserves the repository state after the commit", tag["description"])
            self.assertFalse(tag["description"].startswith(tag["message"]))

    def test_markdown_is_rendered_from_the_browser_catalog(self):
        expected = render_markdown(list(ENGINEERED_ITERATIONS))
        self.assertEqual((REPO_ROOT / "VERSIONS.md").read_text(), expected)

    def test_tag_names_remain_visible_beside_the_human_titles(self):
        from simvltanea.browser.browser_shell import ITERATIONS_HTML
        for tag in json.loads((REPO_ROOT / "config/version-tags.json").read_text())["tags"]:
            self.assertIn(tag["title"], ITERATIONS_HTML)
            self.assertIn(f'Tag {tag["name"]} · revision', ITERATIONS_HTML)

    def test_every_version_has_a_unique_slug_derived_permanent_link(self):
        slugs = [item["slug"] for item in ENGINEERED_ITERATIONS]
        self.assertEqual(len(slugs), len(set(slugs)))
        rendered = render_markdown(list(ENGINEERED_ITERATIONS))
        links = [f"https://loop-compositor-studio.pages.dev/iterations.html#v-{slug}"
                 for slug in slugs]
        self.assertEqual(sum(rendered.count(link) for link in links), len(slugs))
        self.assertTrue(all(rendered.count(link) == 1 for link in links))
        for slug in iteration_slugs():
            self.assertIn(f"iterations.html#v-{slug}", rendered)

    def test_generated_files_are_current(self):
        generate(check=True)

    def test_entries_are_chronological_and_factual(self):
        stamps = [item["committed_at"] for item in ENGINEERED_ITERATIONS]
        self.assertEqual(stamps, sorted(stamps))
        for item in ENGINEERED_ITERATIONS:
            self.assertGreaterEqual(item["description"].count("."), 2, item["title"])
            self.assertLessEqual(item["description"].count("."), 4, item["title"])
            self.assertNotIn("current admitted public clip library", item["description"])
            self.assertNotIn("preserved at its original deployment URL", item["description"])

    def test_playable_transitions_are_complete_distinct_and_evidenced(self):
        playable = list(verify_playable_progression(ENGINEERED_ITERATIONS))
        self.assertNotIn("changed_from_previous", playable[0])
        self.assertTrue(all(item["changed_from_previous"].strip() for item in playable[1:]))
        self.assertEqual(len({item["changed_from_previous"] for item in playable[1:]}),
                         len(playable) - 1)
        self.assertTrue(all(item["change_evidence"] for item in playable[1:]))
        self.assertEqual(
            [item["previous_playable_slug"] for item in playable[1:]],
            [item["slug"] for item in playable[:-1]],
        )

    def test_playable_transition_verifier_rejects_missing_repeated_and_out_of_order(self):
        playable = [dict(item) for item in ENGINEERED_ITERATIONS if item.get("url")]
        missing = [dict(item) for item in playable]
        missing[1]["changed_from_previous"] = ""
        with self.assertRaisesRegex(ValueError, "required"):
            verify_playable_progression(missing)
        repeated = [dict(item) for item in playable]
        repeated[2]["changed_from_previous"] = repeated[1]["changed_from_previous"]
        with self.assertRaisesRegex(ValueError, "distinct"):
            verify_playable_progression(repeated)
        stale_neighbour = [dict(item) for item in playable]
        stale_neighbour[2]["previous_playable_slug"] = playable[0]["slug"]
        with self.assertRaisesRegex(ValueError, "previous playable"):
            verify_playable_progression(stale_neighbour)
        out_of_order = [playable[1], playable[0], *playable[2:]]
        with self.assertRaisesRegex(ValueError, "chronological"):
            verify_playable_progression(out_of_order)


if __name__ == "__main__":
    unittest.main()
