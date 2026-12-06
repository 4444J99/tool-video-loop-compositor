"""Release handoff sheet: one snapshot of a valid sheet and a refusal for every mismatch."""
from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path
import tempfile
import unittest

from tools.paths import REPO_ROOT, VAR_DIR
from tools.publishing import release_handoff as handoff
from tools.verification import preflight

COMMIT = "a" * 40
PYPROJECT = '[project]\nname = "x"\nversion = "1.2.3"\n'
CHANGELOG = """# Changelog

## [Unreleased]

### Studio

- Secret unreleased feature ([#999](https://example.test/pull/999))

## [1.2.3] - 2026-12-01

### Studio

- First ([#1](https://example.test/pull/1))
- Second ([#2](https://example.test/pull/2))

### Tools

- Third ([#3](https://example.test/pull/3))

## [1.2.2] - 2026-11-01

- Older ([#0](https://example.test/pull/0))
"""


def digest(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def stage(folder: Path) -> tuple[str, str]:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "index.html").write_text("<p>studio</p>", encoding="utf-8")
    (folder / "manifest.json").write_text("{}", encoding="utf-8")
    return preflight.site_digest(folder), hashlib.sha256(b"{}").hexdigest()


def receipt() -> dict:
    return {"schema": preflight.SCHEMA, "commit": COMMIT, "verdict": "GO", "tree_dirty": False,
            "changed_during_run": False, "finished_at": "2026-12-01T10:00:00+00:00",
            "gates": [{"name": g.name, "status": "pass" if g.required else "skipped", "required": g.required}
                      for g in preflight.gates()],
            "inputs": {"site": SITE, "build_manifest": MANIFEST,
                       "config": {"pyproject.toml": digest(PYPROJECT)}},
            "not_covered": "owner-only device and physical-Mac checks were not run by preflight"}


class HandoffTests(unittest.TestCase):
    def setUp(self):
        global SITE, MANIFEST
        self._temp = tempfile.TemporaryDirectory()
        self.addCleanup(self._temp.cleanup)
        self.root = Path(self._temp.name)
        self.site = self.root / "var/site/preflight"
        SITE, MANIFEST = stage(self.site)
        (self.root / "pyproject.toml").write_text(PYPROJECT, encoding="utf-8")
        (self.root / "CHANGELOG.md").write_text(CHANGELOG, encoding="utf-8")
        self.path = self.root / "receipt.json"
        self.write(receipt())

    def write(self, document):
        self.path.write_text(json.dumps(document), encoding="utf-8")

    def build(self, **kwargs):
        kwargs.setdefault("dirty", [])
        kwargs.setdefault("site", self.site)
        return handoff.build(self.path, root=self.root, commit=kwargs.pop("commit", COMMIT), **kwargs)

    def refused(self, fragment, **kwargs):
        with self.assertRaises(handoff.Refused) as caught:
            self.build(**kwargs)
        self.assertIn(fragment, str(caught.exception))

    def mutate(self, edit):
        document = copy.deepcopy(receipt())
        edit(document)
        self.write(document)

    def test_valid_sheet_snapshot(self):
        sheet = self.build()
        self.assertEqual(sheet, self.build())
        REQUIRED = "\n".join(f"- {g.name}: passed" for g in preflight.gates() if g.required)
        OPTIONAL = "\n".join(f"- {g.name}" for g in preflight.gates() if not g.required)
        head, _, rest = sheet.partition("## Not proved by automation")
        self.assertEqual(head, f"""# Release handoff: 1.2.3

A local handoff sheet. It does not tag, post, deploy or decide whether to release.

## Release

- Version: `1.2.3` (released 2026-12-01 in CHANGELOG.md)
- Commit: `{COMMIT}`
- Receipt verdict: GO, finished 2026-12-01T10:00:00+00:00

## Changes

CHANGELOG.md section `[1.2.3]`:
- Studio: 2 entries
- Tools: 1 entry

## Artifacts

| Name | sha256 |
| --- | --- |
| staged site (digest over file names and contents) | `{SITE}` |
| manifest.json of the staged site | `{MANIFEST}` |
| pyproject.toml | `{digest(PYPROJECT)}` |

## Automated gates completed

{REQUIRED}

Optional gates not run (they prove nothing):

{OPTIONAL}

""")
        self.assertTrue(rest.startswith(": the owner's checks\n\nNothing here has passed."))
        self.assertIn("- Receipt note: owner-only device and physical-Mac checks were not run", rest)
        self.assertIn("- Open: ", rest)
        self.assertIn("No rollback artifact is recorded in this receipt", rest)
        self.assertIn("python3 -m tools.verification.preflight --verify-receipt receipt.json\n", rest)
        self.assertTrue(sheet.endswith("\n"))

    def test_unreleased_text_and_claims_never_appear(self):
        sheet = self.build()
        self.assertNotIn("Secret", sheet)
        self.assertNotIn("#999", sheet)
        self.assertNotIn("Older", sheet)
        for claim in ("passed the owner", "owner checks passed", "approved"):
            self.assertNotIn(claim, sheet.lower())

    def test_links_resolve_from_where_the_sheet_is_written(self):
        default = handoff.build(self.path, root=self.root, commit=COMMIT, dirty=[], site=self.site, output_dir=self.root / "var/handoff")
        custom = handoff.build(self.path, root=self.root, commit=COMMIT, dirty=[], site=self.site, output_dir=self.root / "var/a/b/c")
        self.assertEqual(len(handoff.GUIDES), 3)
        for sheet, base in ((default, "../.."), (custom, "../../../..")):
            for _, target in handoff.GUIDES:
                self.assertIn(f"]({base}/{target})", sheet)
        # The same links, resolved from the real default output folder, reach real guides.
        for _, target in handoff.GUIDES:
            reached = (handoff.OUTPUT_DIR / "../.." / target.split("#")[0]).resolve()
            self.assertEqual(reached, (REPO_ROOT / target.split("#")[0]).resolve())
            self.assertTrue(reached.is_file(), target)
        self.assertNotIn("http", default)
        self.assertNotIn(str(REPO_ROOT), default)
        self.assertNotIn(str(self.root), default)

    def test_the_verify_command_names_the_receipt_that_was_used(self):
        other = self.root / "var/other.json"
        other.parent.mkdir(exist_ok=True)
        other.write_text(self.path.read_text(encoding="utf-8"), encoding="utf-8")
        self.assertIn("--verify-receipt var/other.json\n", handoff.build(other, root=self.root, commit=COMMIT, dirty=[], site=self.site))

    def test_a_receipt_path_with_spaces_is_shell_quoted(self):
        spaced = self.root / "var/receipt copy.json"
        spaced.parent.mkdir(exist_ok=True)
        spaced.write_text(self.path.read_text(encoding="utf-8"), encoding="utf-8")
        sheet = handoff.build(spaced, root=self.root, commit=COMMIT, dirty=[], site=self.site)
        self.assertIn("--verify-receipt 'var/receipt copy.json'\n", sheet)

    def test_uncommitted_changes_since_the_receipt_are_refused(self):
        self.refused("uncommitted changes", dirty=["CHANGELOG.md"])
        (self.root / "CHANGELOG.md").write_text(CHANGELOG.replace("- Third", "- Third\n- Fourth"), encoding="utf-8")
        with self.assertRaises(handoff.Refused):
            handoff.build(self.path, root=self.root, commit=COMMIT, dirty=["CHANGELOG.md"])

    def test_a_receipt_outside_the_repository_is_refused(self):
        with tempfile.TemporaryDirectory() as elsewhere:
            outside = Path(elsewhere) / "r.json"
            outside.write_text(self.path.read_text(encoding="utf-8"), encoding="utf-8")
            with self.assertRaises(handoff.Refused):
                handoff.build(outside, root=self.root, commit=COMMIT, dirty=[], site=self.site)

    def test_a_rollback_artifact_in_the_receipt_is_named(self):
        self.mutate(lambda d: d.update(rollback={"name": "site-1.2.2.zip", "sha256": "d" * 64}))
        self.assertIn(f"- Rollback artifact: `site-1.2.2.zip` (sha256 `{'d' * 64}`)", self.build())
        self.mutate(lambda d: d.update(rollback={"name": "../x", "sha256": "d" * 64}))
        self.refused("rollback record")
        self.mutate(lambda d: d.update(rollback={"name": "x.zip", "sha256": "short"}))
        self.refused("rollback record")

    def test_receipt_for_another_commit_is_refused(self):
        self.refused("not " + "b" * 12, commit="b" * 40)

    def test_receipt_for_another_version_is_refused(self):
        self.refused("pyproject.toml says 1.2.3, not 1.2.2", version="1.2.2")
        (self.root / "pyproject.toml").write_text(PYPROJECT.replace("1.2.3", "1.2.2"), encoding="utf-8")
        self.refused("different pyproject.toml")

    def test_changelog_without_the_release_section_is_refused(self):
        (self.root / "CHANGELOG.md").write_text(CHANGELOG.replace("[1.2.3]", "[1.2.4]"), encoding="utf-8")
        self.refused("no section for 1.2.3")

    def test_unreleased_section_is_never_a_release(self):
        (self.root / "CHANGELOG.md").write_text(CHANGELOG.replace("## [1.2.3] - 2026-12-01", "## [1.2.3] - Unreleased"),
                                                encoding="utf-8")
        self.refused("YYYY-MM-DD release date")
        (self.root / "CHANGELOG.md").write_text(CHANGELOG.replace("- First", "- Unreleased: First"),
                                                encoding="utf-8")
        self.refused("marked unreleased")

    def test_ordinary_mention_of_unreleased_is_allowed_and_unbracketed_headings_work(self):
        (self.root / "CHANGELOG.md").write_text(CHANGELOG.replace("- First", "- Fix the Unreleased section parser"),
                                                encoding="utf-8")
        self.assertIn("Studio: 2 entries", self.build())
        (self.root / "CHANGELOG.md").write_text(CHANGELOG.replace("## [1.2.3] - 2026-12-01", "## 1.2.3 - 2026-12-01"),
                                                encoding="utf-8")
        self.assertIn("released 2026-12-01", self.build())

    def test_the_version_is_read_from_the_project_table(self):
        self.assertEqual(handoff.pyproject_version('[tool.x]\nversion = "9.9.9"\n[project]\nversion = "1.2.3"\n'), "1.2.3")
        with self.assertRaises(handoff.Refused):
            handoff.pyproject_version('[tool.x]\nversion = "9.9.9"\n')

    def test_output_may_not_replace_the_receipt_or_enter_the_staged_site(self):
        for target in (handoff.REPO_ROOT / "var/proofs/x-receipt.json", preflight.SITE / "handoff.md"):
            with self.subTest(target=target.name):
                receipt_copy = target if target.suffix == ".json" else handoff.REPO_ROOT / "var/proofs/y.json"
                receipt_copy.parent.mkdir(parents=True, exist_ok=True)
                self.addCleanup(lambda p=receipt_copy: p.unlink(missing_ok=True))
                receipt_copy.write_text(self.path.read_text(encoding="utf-8"), encoding="utf-8")
                self.assertEqual(handoff.main(["--receipt", str(receipt_copy), "--output", str(target)]), 1)
                self.assertFalse(target.exists() and target.suffix == ".md")

    def test_empty_or_duplicate_sections_are_refused(self):
        (self.root / "CHANGELOG.md").write_text("## [1.2.3] - 2026-12-01\n\n## [1.2.2] - 2026-11-01\n- a\n",
                                                encoding="utf-8")
        self.refused("no entries")
        (self.root / "CHANGELOG.md").write_text(CHANGELOG + "\n## [1.2.3] - 2026-12-02\n- b\n", encoding="utf-8")
        self.refused("more than one section")

    def test_an_edited_or_missing_staged_site_is_refused(self):
        (self.site / "index.html").write_text("<p>edited</p>", encoding="utf-8")
        self.refused("staged site on disk")
        (self.site / "index.html").write_text("<p>studio</p>", encoding="utf-8")
        self.build()
        (self.site / "manifest.json").write_text('{"a": 1}', encoding="utf-8")
        self.refused("differs")
        (self.site / "manifest.json").unlink()
        self.refused("missing or differs")
        self.refused("missing or differs", site=self.root / "absent")

    def test_receipt_that_is_not_go_is_refused(self):
        for edit, fragment in (
            (lambda d: d.update(verdict="NO-GO"), "verdict"),
            (lambda d: d.update(verdict="PARTIAL-PASS"), "verdict"),
            (lambda d: d.update(tree_dirty=True), "clean"),
            (lambda d: d.update(changed_during_run=True), "unchanged"),
            (lambda d: d.update(schema="simvltanea.preflight/1"), "schema"),
            (lambda d: d.update(commit="abc"), "full commit"),
            (lambda d: d["gates"].append({"name": "x", "status": "fail", "required": True}), "gate x failed"),
            (lambda d: d["gates"][1].update(status="skipped"), "required gate changelog did not pass"),
            (lambda d: d.update(gates=[]), "gate results"),
            (lambda d: d.update(gates=[r for r in d["gates"] if r["name"] != "privacy"]), "required gate privacy is missing"),
            (lambda d: d["gates"][0].update(status="skipped", required=False), "required gate version did not pass"),
            (lambda d: d["gates"][0].update(status="maybe"), "unknown status"),
            (lambda d: d["inputs"].update(site=None), "site digest"),
            (lambda d: d["inputs"].update(build_manifest="zz"), "build manifest digest"),
            (lambda d: d["inputs"]["config"].update({"wrangler.toml": "e" * 64}), "does not have"),
            (lambda d: d.pop("inputs"), "input digests"),
        ):
            with self.subTest(fragment=fragment):
                self.mutate(edit)
                self.refused(fragment)

    def test_unreadable_receipt_is_refused(self):
        self.path.write_text("{", encoding="utf-8")
        self.refused("cannot read the receipt")
        self.path.write_text("[]", encoding="utf-8")
        self.refused("not a JSON object")

    def test_output_must_stay_under_var(self):
        outside = Path(self._temp.name) / "sheet.md"
        self.assertEqual(handoff.main(["--receipt", str(self.path), "--output", str(outside)]), 1)
        self.assertFalse(outside.exists())
        self.assertTrue(handoff.OUTPUT_DIR.resolve().is_relative_to(VAR_DIR))


if __name__ == "__main__":
    unittest.main()
