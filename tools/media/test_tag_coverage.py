"""Every clip of the album is accounted for: tagged, screened out by a named rule, or untagged (issue 171)."""
from __future__ import annotations

import contextlib
import io
import json
import pathlib
import tempfile
import unittest

from tools.media import build_public_demo as demo
from tools.media import tag_coverage as cov

PRIVATE_MARKERS = ("originals", ".mov", ".done", "GPS", "latitude", "IMG_", "caption")


def uid(n: int) -> str:
    return f"{n:08X}-0000-4000-8000-00000000ABCD"  # hex letters, so upper and lower case differ


def pid(n: int) -> str:
    return f"{uid(n)}/L0/001"


def analysis(**privacy):
    return {"keywords": ["sea"], "mood": ["calm"], "shot": "wide", "palette": ["blue"], "caption": "A caption.",
            "privacy": {"readable_text": False, "license_plate": False, "document_or_screen": False,
                        "location_identifiable": False, **privacy},
            "safety": {"verdict": "clear", "categories": [], "reason": ""}}


def record(**overrides):
    value = {"analysis": analysis(), "needs_review": False, "error": None}
    value.update(overrides)
    return value


class Root:
    """A private root holding every inventory the report reads."""

    def __init__(self, folder: pathlib.Path):
        self.root = folder / "private"
        for name in ("originals", "analysis/tags", "analysis/failed", "analysis/batches"):
            (self.root / name).mkdir(parents=True)
        self.album: list[str] = []

    def in_album(self, *numbers: int):
        self.album.extend(pid(n) for n in numbers)
        (self.root / "album-ids.json").write_text(json.dumps(self.album))

    def export(self, n: int, video=True):
        folder = self.root / "originals" / uid(n)
        folder.mkdir()
        receipt = {"uuid": uid(n), "photos_id": pid(n), "files": [{"name": "IMG_0001.HEIC"}],
                   "video": {"name": f"{uid(n)}.mov", "GPS": "latitude 1.0"}}
        (folder / ".done").write_text(json.dumps(receipt))
        if video:
            (folder / f"{uid(n)}.mov").write_bytes(b"stub")
        with (self.root / "export-manifest.jsonl").open("a") as handle:
            handle.write(json.dumps(receipt) + "\n")

    def tag(self, n: int, rec=None, raw: str | None = None):
        path = self.root / "analysis" / "tags" / f"{uid(n)}.json"
        path.write_text(raw if raw is not None else json.dumps(rec if rec is not None else record()))

    def fail(self, n: int):
        (self.root / "analysis" / "failed" / f"{uid(n)}.json").write_text(json.dumps({"uuid": uid(n)}))

    def batch(self, name: str, *numbers: int, collected=False):
        (self.root / "analysis" / "batches" / f"{name}.json").write_text(
            json.dumps({"model": "m", "uuids": [uid(n) for n in numbers]}))
        if collected:
            with (self.root / "analysis" / "ledger.jsonl").open("a") as handle:
                handle.write(json.dumps({"batch": name}) + "\n")

    def run(self, *extra):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cov.main(["--root", str(self.root), *extra])
        return code, out.getvalue(), err.getvalue()


def manifest(folder: pathlib.Path, *clips) -> pathlib.Path:
    library = folder / "public"
    library.mkdir(exist_ok=True)
    entries = [{"id": f"{n:012x}", "file": f"clips/{n:012x}.mp4", **({"tags": tags} if tags is not ... else {})}
               for n, tags in clips]
    (library / "manifest.json").write_text(json.dumps({"schema": demo.SCHEMA, "clips": entries}))
    return library


TAGS = {"keywords": ["sea"], "mood": [], "shot": None, "palette": []}


class CoverageTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.folder = pathlib.Path(self.tmp.name)
        self.r = Root(self.folder)

    def tearDown(self):
        self.tmp.cleanup()

    def album_of_every_kind(self):
        """Album 1..12 plus one exported clip (13) the album no longer lists."""
        self.r.in_album(*range(1, 13))
        for n in (1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 13):
            self.r.export(n, video=n != 8)
        self.r.tag(1)                                                   # tagged
        self.r.tag(13)                                                  # tagged, outside the album
        self.r.tag(2, record(needs_review=True))                        # needs_review
        self.r.tag(3, record(analysis={**analysis(), "safety": {"verdict": "review", "categories": [],
                                                                 "reason": ""}}))  # unsafe
        self.r.tag(4, record(analysis=analysis(readable_text=True, license_plate=True)))  # two rules hit
        self.r.tag(5, record(analysis=None, error="refusal", needs_review=True))  # no_analysis
        self.r.tag(6, raw="{not json")                                  # unreadable_tags
        self.r.tag(8)                                                   # missing_original
        self.r.fail(9)                                                  # frame_extraction_failed
        self.r.batch("b1", 10)                                          # awaiting_batch
        self.r.batch("b0", 7, collected=True)                           # collected, but 7 has no record
        # 7 and 11: exported, never tagged; 12: in the album, never exported

    def test_every_source_clip_lands_in_exactly_one_bucket(self):
        self.album_of_every_kind()
        report = cov.coverage(self.r.root)
        self.assertEqual(report["source_clips"], 13)
        self.assertEqual(report["tagged"] + report["screened_out"] + report["untagged"], report["source_clips"])
        self.assertEqual(report["tagged"], 2)
        self.assertEqual(report["screened_out"], 6)
        self.assertEqual(report["untagged"], 5)
        self.assertEqual(report["inventories"], {"album_items": 12, "exported": 12, "tag_records": 8,
                                                 "not_in_album": 1})

    def test_screened_out_clips_are_counted_under_the_rule_that_excluded_them(self):
        self.album_of_every_kind()
        report = cov.coverage(self.r.root)
        by_rule = report["screened_out_by_rule"]
        self.assertEqual(set(by_rule), set(demo.REASONS))
        for rule in ("needs_review", "unsafe", "license_plate", "no_analysis", "unreadable_tags",
                     "missing_original"):
            self.assertEqual(by_rule[rule], 1, rule)
        self.assertEqual(by_rule["readable_text"], 0)  # the first rule that applies takes the clip
        self.assertEqual(report["flag_hits_not_exclusive"]["readable_text"], 1)
        self.assertEqual(sum(by_rule.values()), report["screened_out"])

    def test_untagged_clips_are_listed_by_id_with_a_cause(self):
        self.album_of_every_kind()
        report = cov.coverage(self.r.root)
        self.assertEqual(report["untagged_by_cause"], {"not_exported": 1, "frame_extraction_failed": 1,
                                                       "awaiting_batch": 1, "not_yet_submitted": 2})
        self.assertEqual(report["untagged_ids"], sorted(uid(n) for n in (7, 9, 10, 11, 12)))

    def test_rules_relax_with_the_same_options_as_the_public_demo(self):
        self.r.export(1)
        self.r.tag(1, record(needs_review=True))
        self.assertEqual(json.loads(self.r.run()[1])["screened_out_by_rule"]["needs_review"], 1)
        report = json.loads(self.r.run("--no-exclude-needs-review")[1])
        self.assertEqual((report["tagged"], report["screened_out"]), (1, 0))

    def test_agrees_with_what_build_public_demo_would_select(self):
        self.album_of_every_kind()
        _selected, counts = demo.select(self.r.root, demo.build_parser().parse_args(["--root", "x", "--out", "y"]))
        report = cov.coverage(self.r.root)
        self.assertEqual(report["tagged"], counts["selected"])
        self.assertEqual(report["screened_out_by_rule"], counts["excluded_by_reason"])

    def test_uuid_case_differences_do_not_double_count(self):
        self.r.in_album(1, 2)
        for n in (1, 2):
            folder = self.r.root / "originals" / uid(n).lower()
            folder.mkdir()
            (folder / ".done").write_text("{}")
            (folder / f"{uid(n).lower()}.mov").write_bytes(b"stub")
        self.r.tag(1)  # upper-case tag record beside a lower-case export folder
        (self.r.root / "analysis" / "tags" / f"{uid(2).lower()}.json").write_text(json.dumps(record()))
        report = cov.coverage(self.r.root)
        self.assertEqual(report["source_clips"], 2)
        _selected, counts = demo.select(self.r.root, demo.build_parser().parse_args(["--root", "x", "--out", "y"]))
        self.assertEqual(report["tagged"], counts["selected"])
        self.assertEqual(report["screened_out_by_rule"], counts["excluded_by_reason"])

    def test_output_holds_ids_and_counts_only(self):
        self.album_of_every_kind()
        code, out, err = self.r.run()
        self.assertEqual(code, 0, err)
        for marker in (*PRIVATE_MARKERS, str(self.folder)):
            self.assertNotIn(marker, out + err)
        code, out, _ = self.r.run("--counts-only")
        self.assertNotIn("untagged_ids", out)
        self.assertNotIn(uid(12), out)

    def test_malformed_inventories_are_counted_not_fatal(self):
        (self.r.root / "album-ids.json").write_text(json.dumps([pid(1), "nonsense", 3]))
        (self.r.root / "export-manifest.jsonl").write_text("not json\n" + json.dumps({"uuid": "x"}) + "\n")
        (self.r.root / "analysis" / "batches" / "b9.json").write_text("[]")
        report = cov.coverage(self.r.root)
        self.assertEqual(report["malformed_inputs"], {"album": 2, "export_manifest": 2, "batches": 1})
        self.assertEqual(report["untagged_by_cause"]["not_exported"], 1)

    def test_exports_outside_a_known_empty_album_are_counted(self):
        self.r.export(1)
        self.assertEqual(cov.coverage(self.r.root)["inventories"]["not_in_album"], 0)  # no inventory: unknown
        (self.r.root / "album-ids.json").write_text("[]")
        self.assertEqual(cov.coverage(self.r.root)["inventories"]["not_in_album"], 1)

    def test_an_undecodable_inventory_is_a_local_file_error_without_a_path(self):
        (self.r.root / "export-manifest.jsonl").write_bytes(b"\xff\xfe not utf-8\n")
        code, out, err = self.r.run()
        self.assertEqual((code, out), (cov.EXIT_IO_ERROR, ""))
        self.assertIn("local file error", err)
        self.assertNotIn(str(self.folder), err)

    def test_a_refused_root_is_a_bad_input_not_an_untagged_clip(self):
        library = self.folder / "Photos Library.photoslibrary" / "private"
        library.mkdir(parents=True)
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cov.main(["--root", str(library)])
        self.assertEqual((code, out.getvalue()), (cov.EXIT_BAD_INPUT, ""))
        self.assertIn("Photos library", err.getvalue())

    def test_an_empty_root_reports_zero(self):
        report = cov.coverage(self.r.root)
        self.assertEqual((report["source_clips"], report["tagged"], report["untagged"]), (0, 0, 0))


class ManifestCheckTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.folder = pathlib.Path(self.tmp.name)
        self.r = Root(self.folder)
        self.r.export(1)
        self.r.tag(1)

    def tearDown(self):
        self.tmp.cleanup()

    def test_a_fully_tagged_manifest_passes(self):
        library = manifest(self.folder, (1, TAGS), (2, {"keywords": [], "mood": [], "shot": "wide", "palette": []}))
        code, out, err = self.r.run("--library", str(library))
        self.assertEqual(code, 0, err)
        self.assertEqual(json.loads(out)["public_manifest"],
                         {"clips": 2, "tagged": 2, "untagged": 0, "untagged_ids": [], "malformed": 0})

    def test_a_clip_in_the_manifest_without_tags_fails(self):
        empty = {"keywords": [], "mood": [], "shot": None, "palette": []}
        library = manifest(self.folder, (1, TAGS), (2, empty), (3, ...), (4, "sea"))
        code, out, err = self.r.run("--library", str(library))
        self.assertEqual(code, cov.EXIT_UNTAGGED_IN_MANIFEST)
        self.assertIn("3 clip(s) without tags", err)
        self.assertEqual(json.loads(out)["public_manifest"]["untagged_ids"],
                         [f"{n:012x}" for n in (2, 3, 4)])
        code, out, _ = self.r.run("--manifest", str(library / "manifest.json"), "--counts-only")
        self.assertEqual(code, cov.EXIT_UNTAGGED_IN_MANIFEST)
        self.assertNotIn("untagged_ids", out)

    def test_an_entry_without_a_valid_id_fails_without_echoing_it(self):
        library = manifest(self.folder, (1, TAGS))
        document = json.loads((library / "manifest.json").read_text())
        document["clips"] += [{"id": "broken-id", "tags": {}}, "not an object"]
        (library / "manifest.json").write_text(json.dumps(document))
        code, out, err = self.r.run("--library", str(library))
        self.assertEqual(code, cov.EXIT_UNTAGGED_IN_MANIFEST)
        self.assertEqual(json.loads(out)["public_manifest"],
                         {"clips": 1, "tagged": 1, "untagged": 0, "untagged_ids": [], "malformed": 2})
        self.assertIn("without a valid id", err)
        self.assertNotIn("broken-id", out + err)

    def test_an_unreadable_manifest_is_a_bad_input(self):
        (self.folder / "bad.json").write_text(json.dumps({"schema": "other", "clips": []}))
        code, out, err = self.r.run("--manifest", str(self.folder / "bad.json"))
        self.assertEqual((code, out), (cov.EXIT_BAD_INPUT, ""))
        self.assertNotIn(str(self.folder), err)


if __name__ == "__main__":
    unittest.main()
