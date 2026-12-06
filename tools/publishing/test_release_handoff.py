"""Release handoff sheet: one snapshot of a valid sheet and a refusal for every mismatch."""
from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest import mock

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

No release candidate is bound to this receipt (it predates candidate binding); re-run `python3 -m tools.verification.preflight --candidate DIR` to bind one.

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

class BoundCandidateTests(unittest.TestCase):
    """A preflight/3 receipt makes the handoff use, and re-check, the candidate it is bound to."""

    write, refused = HandoffTests.write, HandoffTests.refused

    def setUp(self):
        HandoffTests.setUp(self)
        # The deep check compares the archives' metadata with this repository's own version; these tests
        # use their own 1.2.3 project, so that comparison is out of scope here (release_candidate tests cover it).
        patcher = mock.patch("tools.verification.release_candidate.verify_metadata")
        patcher.start()
        self.addCleanup(patcher.stop)
        self.candidate = self.root / "cand"
        self.make_candidate()
        record, problems = preflight.candidate_record(self.candidate)
        assert not problems
        self.record = record
        document = receipt()
        document["schema"] = preflight.SCHEMA_CANDIDATE
        document["candidate"] = record
        self.write(document)

    def make_candidate(self, version="1.2.3"):
        import shutil
        shutil.rmtree(self.candidate, ignore_errors=True)
        self.candidate.mkdir()
        from tools.verification import test_release_candidate as rc
        rows = []
        bodies = {"p.whl": rc.build_wheel(version=version), "p.tar.gz": rc.build_sdist(version=version),
                  "s.zip": rc.build_site(commit=COMMIT), "p.cdx.json": rc.build_sbom(version=version, commit=COMMIT)}
        from tools.verification import offline_release_candidate
        bodies["verify.py"] = Path(offline_release_candidate.__file__).read_bytes()
        bodies["VERIFY.md"] = b"# Verify\n"
        for kind, name in (("wheel", "p.whl"), ("sdist", "p.tar.gz"), ("public-site", "s.zip"), ("sbom", "p.cdx.json"),
                           ("verifier", "verify.py"), ("instructions", "VERIFY.md")):
            body = bodies[name]
            (self.candidate / name).write_bytes(body)
            rows.append({"name": name, "kind": kind, "sha256": hashlib.sha256(body).hexdigest(),
                         "bytes": len(body), "version": version, "source_commit": COMMIT})
        (self.candidate / "release-candidate.json").write_text(json.dumps(
            {"schema": "simvltanea.release-candidate/2", "version": version, "source_commit": COMMIT,
             "source_date_epoch": 0, "determinism": "fixed inputs",
             "deliverables": rows, "gates": [{"name": "v", "command": ["x"], "status": "pass"}],
             "limitations": ["none"]}), encoding="utf-8")

    def build(self, **kwargs):
        kwargs.setdefault("candidate", self.candidate)
        return HandoffTests.build(self, **kwargs)

    def test_the_sheet_lists_the_bound_deliverables_and_the_candidate_check(self):
        sheet = self.build(candidate=self.candidate)
        for row in self.record["deliverables"]:
            self.assertIn(f"| {row['kind']} | {row['name']} | `{row['sha256']}` |", sheet)
        self.assertIn(self.record["manifest_sha256"], sheet)
        self.assertIn("--candidate DIR", sheet)
        self.assertNotIn(str(self.candidate), sheet)
        self.assertNotIn(str(self.candidate), json.dumps(self.record))

    def test_a_bound_receipt_without_its_candidate_is_refused(self):
        self.refused("pass --candidate DIR", candidate=None)

    def test_an_edited_or_different_candidate_is_refused(self):
        (self.candidate / "p.whl").write_bytes(b"edited")
        self.refused("not a valid release candidate", candidate=self.candidate)
        self.make_candidate(version="9.9.9")
        self.refused("differ", candidate=self.candidate)

    def test_a_candidate_record_on_a_schema_2_receipt_is_refused_not_rendered(self):
        document = receipt()
        document["candidate"] = self.record
        self.write(document)
        self.refused("carries a candidate record", candidate=None)
        self.refused("carries a candidate record", candidate=self.candidate)

    def test_an_unbound_receipt_cannot_vouch_for_a_candidate_and_says_so_otherwise(self):
        self.write(receipt())
        self.refused("not bound to a release candidate", candidate=self.candidate)
        self.assertIn("No release candidate is bound", self.build(candidate=None))



if __name__ == "__main__":
    unittest.main()
