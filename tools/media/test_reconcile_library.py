"""Tagged proxy ids are reconciled against the album inventory; every unmatched input is reported (issue 166)."""
from __future__ import annotations

import contextlib
import io
import json
import pathlib
import tempfile
import unittest

from tools.media import reconcile_library as rec


def pid(n: int) -> str:
    return f"{n:08X}-0000-4000-8000-000000000000/L0/001"


def cid(n: int) -> str:
    return f"{n:012x}"


TAGS = {"keywords": ["sea"], "mood": ["calm"], "shot": "wide", "palette": ["blue"]}


def clip(n: int, tags=TAGS, variant: int | None = None) -> dict:
    entry = {"id": cid(n), "file": f"clips/{cid(n)}.mp4", "tags": tags}
    if variant is not None:
        entry["variants"] = {"boomerang": {"id": cid(variant), "file": f"clips/{cid(variant)}.mp4"}}
    return entry


class Fixture:
    def __init__(self, folder: pathlib.Path):
        self.folder = folder
        self.album = folder / "album-ids.json"
        self.index = folder / "photos_index.json"
        self.library = folder / "library"
        self.tags = folder / "analysis" / "tags"
        self.library.mkdir()
        self.tags.mkdir(parents=True)

    def write(self, album, imported=None, skipped=None, clips=None, tag_uuids=()):
        self.album.write_text(json.dumps(album))
        self.index.write_text(json.dumps({"imported": imported or {}, "skipped": skipped or {}}))
        (self.library / "manifest.json").write_text(json.dumps({"schema": rec.MANIFEST_SCHEMA, "clips": clips or []}))
        for uuid in tag_uuids:
            (self.tags / f"{uuid}.json").write_text("{}")

    def run(self, *extra):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = rec.main(["--album", str(self.album), *extra])
        return code, out.getvalue(), err.getvalue()

    def full(self, *extra):
        return self.run("--index", str(self.index), "--library", str(self.library), "--tags", str(self.tags), *extra)


class ReconcileTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.fx = Fixture(pathlib.Path(self._tmp.name))

    def test_a_consistent_library_matches_and_unimported_album_items_are_only_pending(self):
        album = [pid(n) for n in range(1, 9)]
        self.fx.write(album, imported={pid(n): cid(n) for n in range(1, 5)},
                      clips=[clip(n, variant=100 + n) for n in range(1, 5)],
                      tag_uuids=[rec.uuid_of(pid(n)) for n in range(1, 5)])
        code, stdout, _ = self.fx.full()
        report = json.loads(stdout)
        self.assertEqual(code, 0, report)
        self.assertEqual((report["album_items"], report["matched"], report["unmatched_total"]), (8, 4, 0))
        self.assertEqual(report["pending"], {"album_items_not_imported": 4, "album_items_skipped": 0})
        self.assertTrue(all(values == [] for values in report["unmatched"].values()), report)

    def test_every_kind_of_unmatched_input_is_reported_by_name(self):
        album = [pid(n) for n in range(1, 5)]
        imported = {pid(1): cid(1), pid(2): cid(2), pid(9): cid(9)}   # 9 is not in the album
        clips = [clip(1), clip(2, tags={}), clip(7)]                    # 2 untagged, 7 unaccounted, 9 missing
        self.fx.write(album, imported=imported, skipped={pid(3): "too large", pid(8): "unreadable"},
                      clips=clips, tag_uuids=[rec.uuid_of(pid(1)), rec.uuid_of(pid(6))])
        (self.fx.tags / "notes.json").write_text("{}")
        code, stdout, _ = self.fx.full()
        report = json.loads(stdout)
        self.assertEqual(code, rec.EXIT_UNMATCHED)
        self.assertEqual(report["unmatched"], {
            "index_clips_not_in_manifest": [cid(9)],
            "index_items_not_in_album": [pid(9)],
            "manifest_clips_not_in_index": [cid(7)],
            "skipped_items_not_in_album": [pid(8)],
            "tag_records_not_in_album": [rec.uuid_of(pid(6))],
            "untagged_manifest_clips": [cid(2)],
        })
        self.assertEqual(report["malformed_inputs"]["tags"], 1)
        self.assertEqual(report["matched"], 2)
        self.assertEqual(report["pending"], {"album_items_not_imported": 1, "album_items_skipped": 1})
        self.assertEqual(report["unmatched_total"], 7)

    def test_require_complete_counts_unimported_album_items(self):
        album = [pid(n) for n in range(1, 4)]
        self.fx.write(album, imported={pid(1): cid(1)}, clips=[clip(1)])
        code, stdout, _ = self.fx.run("--index", str(self.fx.index), "--library", str(self.fx.library),
                                      "--require-complete")
        report = json.loads(stdout)
        self.assertEqual(code, rec.EXIT_UNMATCHED)
        self.assertEqual(report["unmatched"]["album_items_not_imported"], [pid(2), pid(3)])

    def test_counts_only_prints_no_id(self):
        album = [pid(1)]
        self.fx.write(album, imported={pid(2): cid(2)}, clips=[clip(5)], tag_uuids=[rec.uuid_of(pid(4))])
        code, stdout, _ = self.fx.full("--counts-only")
        self.assertEqual(code, rec.EXIT_UNMATCHED)
        for secret in (pid(1), pid(2), cid(2), cid(5), rec.uuid_of(pid(4)), rec.uuid_of(pid(1))):
            self.assertNotIn(secret, stdout)
        self.assertEqual(json.loads(stdout)["unmatched"]["index_items_not_in_album"], 1)

    def test_tags_alone_reconcile_the_python_pipeline(self):
        album = [pid(n) for n in range(1, 4)]
        self.fx.write(album, tag_uuids=[rec.uuid_of(pid(1)), rec.uuid_of(pid(2)).lower()])
        code, stdout, _ = self.fx.run("--tags", str(self.fx.tags))
        report = json.loads(stdout)
        self.assertEqual(code, 0, report)
        self.assertEqual((report["matched"], report["pending"]["album_items_not_imported"]), (2, 1))
        self.assertNotIn("manifest_clips_not_in_index", report["unmatched"])

    def test_malformed_album_entries_are_counted_and_fail_the_run(self):
        self.fx.write([pid(1), "IMG_0001.MOV", 7], imported={pid(1): cid(1), "nope": "zz"}, clips=[clip(1), {"id": "X"}])
        code, stdout, _ = self.fx.run("--index", str(self.fx.index), "--library", str(self.fx.library))
        report = json.loads(stdout)
        self.assertEqual(code, rec.EXIT_UNMATCHED)
        self.assertEqual(report["malformed_inputs"], {"album": 2, "index": 1, "manifest": 1})
        self.assertNotIn("IMG_0001", stdout)

    def test_unreadable_inputs_and_missing_sources_exit_two_without_paths(self):
        self.fx.write([pid(1)])
        code, _, err = self.fx.run()
        self.assertEqual(code, rec.EXIT_BAD_INPUT)
        (self.fx.library / "manifest.json").write_text(json.dumps({"schema": "other", "clips": []}))
        code, _, err = self.fx.run("--index", str(self.fx.index), "--library", str(self.fx.library))
        self.assertEqual(code, rec.EXIT_BAD_INPUT)
        self.assertIn("library manifest is not a simvltanea.public-demo/1 manifest", err)
        self.assertNotIn(str(self.fx.folder), err)

    def test_a_library_without_an_import_index_is_refused(self):
        self.fx.write([pid(1)], clips=[clip(1)])
        code, stdout, err = self.fx.run("--library", str(self.fx.library))
        self.assertEqual((code, stdout), (rec.EXIT_BAD_INPUT, ""))
        self.assertIn("--library requires --index", err)
        self.fx.album.write_text("{not json")
        code, _, err = self.fx.run("--tags", str(self.fx.tags))
        self.assertEqual(code, rec.EXIT_BAD_INPUT)
        self.assertNotIn(str(self.fx.folder), err)

    def test_a_library_without_an_import_index_is_refused(self):
        self.fx.write([pid(1)], clips=[clip(1)])
        code, stdout, err = self.fx.run("--library", str(self.fx.library))
        self.assertEqual((code, stdout), (rec.EXIT_BAD_INPUT, ""))
        self.assertIn("--library requires --index", err)

    def test_reconcile_never_writes(self):
        album = [pid(1)]
        self.fx.write(album, imported={pid(1): cid(1)}, clips=[clip(1)], tag_uuids=[rec.uuid_of(pid(1))])
        before = {p: p.read_bytes() for p in self.fx.folder.rglob("*") if p.is_file()}
        self.fx.full()
        after = {p: p.read_bytes() for p in self.fx.folder.rglob("*") if p.is_file()}
        self.assertEqual(before, after)


if __name__ == "__main__":
    unittest.main()
