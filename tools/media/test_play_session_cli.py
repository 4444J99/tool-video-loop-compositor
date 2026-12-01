"""play_state --save-session / --open-session: save a run as a playlist file and reopen it on a library."""
from __future__ import annotations

import json
import shutil
import unittest

from simvltanea.authoring import SESSION_SCHEMA, composition, parse_session
from tools.media.test_play_state import Base, run, run_all


class SessionCommandTests(Base):
    def setUp(self):
        super().setUp()
        self.session = self.tmp / "evening.session.json"
        code, stdout, stderr = run_all(*self.common, "--mode", "drift", "--save-session", self.session)
        self.assertEqual(code, 0, stderr)
        self.assertIn(f"wrote {self.session}", stdout)
        self.original = self.out.read_bytes()
        self.data = json.loads(self.session.read_text(encoding="utf-8"))

    def reopen(self, *extra, root=None, out=None):
        target = out or self.tmp / "reopened.json"
        result = run_all("--root", root or self.root, "--out", target, "--open-session", self.session, *extra)
        return (*result, target)

    def test_the_saved_file_is_a_session_playlist_of_the_run(self):
        self.assertEqual(parse_session(self.data)["schema"], SESSION_SCHEMA)
        self.assertEqual((self.data["mode"], self.data["seed"], self.data["n"], self.data["duration_seconds"],
                          self.data["fps"], self.data["layout_preset"]), ("drift", 7, 3, 30.0, 24, None))
        self.assertEqual(self.data["config"], self.sidecar()["config"])
        state_ids = {s["id"] for s in composition.load_state(self.out)["sources"]}
        self.assertEqual(set(self.data["clips"]), state_ids)
        text = self.session.read_text(encoding="utf-8")
        for forbidden in ("CAPTION-SENTINEL", "PHOTOS-ID-SENTINEL", ".mov", "originals/"):
            self.assertNotIn(forbidden, text)

    def test_reopening_on_the_same_library_writes_the_same_state_bytes(self):
        code, stdout, stderr, target = self.reopen()
        self.assertEqual(code, 0, stderr)
        self.assertEqual(target.read_bytes(), self.original)
        self.assertEqual(stderr, "")
        self.assertIn(f"{len(self.data['clips'])} of {len(self.data['clips'])} clips playable", stdout)

    def test_saving_twice_gives_identical_bytes_and_a_reopen_saves_the_same_session(self):
        first = self.session.read_bytes()
        run(*self.common, "--mode", "drift", "--save-session", self.session, "--force")
        self.assertEqual(self.session.read_bytes(), first)
        resaved = self.tmp / "again.session.json"
        code, _stdout, stderr, _target = self.reopen("--save-session", resaved)
        self.assertEqual(code, 0, stderr)
        self.assertEqual(resaved.read_bytes(), first)

    def test_reopening_on_a_library_that_lacks_clips_skips_and_names_them(self):
        gone = self.data["clips"][-2:]
        for clip in gone:
            shutil.rmtree(self.root / "originals" / clip)
            (self.root / "analysis" / "tags" / f"{clip}.json").unlink()
        resaved = self.tmp / "what-played.session.json"
        code, stdout, stderr, target = self.reopen("--save-session", resaved)
        self.assertEqual(code, 0, stderr)
        self.assertIn(f"skipped 2 clip(s) this library does not hold: {gone[0]}, {gone[1]}", stderr)
        state = composition.load_state(target)
        self.assertFalse({s["id"] for s in state["sources"]} & set(gone))
        total = len(self.data["clips"])
        self.assertIn(f"{total - 2} of {total} clips playable", stdout)
        played = json.loads(resaved.read_text(encoding="utf-8"))
        self.assertEqual(played["clips"], [c for c in self.data["clips"] if c not in gone])

    def test_a_clip_now_excluded_is_skipped_and_named(self):
        clip = self.data["clips"][-1]
        tag = self.root / "analysis" / "tags" / f"{clip}.json"
        record = json.loads(tag.read_text(encoding="utf-8"))
        record["needs_review"] = True
        tag.write_text(json.dumps(record), encoding="utf-8")
        code, _stdout, stderr, target = self.reopen()
        self.assertEqual(code, 0, stderr)
        self.assertIn(f"exclusion rules now hide: {clip}", stderr)
        self.assertNotIn(clip, {s["id"] for s in composition.load_state(target)["sources"]})

    def test_run_flags_are_refused_with_a_session(self):
        for flags in (("--mode", "drift"), ("--seed", "3"), ("--n", "4"), ("--set", "timing.hold_min=2"),
                      ("--duration", "10"), ("--exclude-id", "clip-001")):
            with self.subTest(flags=flags):
                code, _stdout, _stderr, target = self.reopen(*flags)
                self.assertIn("--open-session replays the session's own", str(code))
                self.assertFalse(target.exists())

    def test_outputs_are_never_replaced_without_force_and_a_bad_file_is_refused(self):
        code, _stdout, _stderr, _target = self.reopen(out=self.out)
        self.assertIn("pass --force", str(code))
        self.assertEqual(self.out.read_bytes(), self.original)
        code, *_ = run_all(*self.common, "--force", "--save-session", self.out)
        self.assertIn("another file", str(code))
        bad = self.tmp / "bad.session.json"
        bad.write_text(json.dumps({**self.data, "seed": 8}), encoding="utf-8")
        code, *_ = run_all("--root", self.root, "--out", self.tmp / "x.json", "--open-session", bad)
        self.assertIn("play: session: seed differs", str(code))
        self.assertFalse((self.tmp / "x.json").exists())

    def test_too_few_clips_left_is_refused_and_nothing_is_written(self):
        for clip in self.data["clips"][1:]:
            shutil.rmtree(self.root / "originals" / clip)
        code, _stdout, _stderr, target = self.reopen()
        self.assertIn("fewer than its 3 loops", str(code))
        self.assertFalse(target.exists())


if __name__ == "__main__":
    unittest.main()
