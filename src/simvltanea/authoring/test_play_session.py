"""Session playlists: save a play run as ids-only data, reopen it exactly, skip and name what a library lacks."""
from __future__ import annotations

import copy
import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path

from simvltanea.authoring import (PRESETS, SESSION_SCHEMA, PlayError, composition, parse_session, reopen_session,
                                  schedule_play, session_from_schedule, session_to_json)
from simvltanea.authoring.play_pool import eligible_pool
from simvltanea.authoring.test_gravity_pool import make_pool

POOL = make_pool(60)


def run(mode: str = "random", n: int = 4, duration: float = 30, seed=5, layout_preset=None):
    result = schedule_play(POOL, n, PRESETS[mode], duration, 24, seed=seed, layout_preset=layout_preset)
    session = session_from_schedule(result["schedule"], result["config"], mode=mode, duration_seconds=duration,
                                    layout_preset=layout_preset)
    return result, session


def canonical(state) -> str:
    return composition.canonical_json(state)


class RoundTripTests(unittest.TestCase):
    def test_every_built_in_mode_reopens_to_a_byte_identical_state(self):
        for mode in sorted(PRESETS):
            with self.subTest(mode=mode):
                result, session = run(mode)
                text = session_to_json(session)
                reopened = reopen_session(text, POOL)
                self.assertEqual(canonical(reopened.state), canonical(result["state"]))
                self.assertEqual((reopened.missing, reopened.excluded, reopened.dropped_shows, reopened.collisions,
                                  reopened.restarted_loops), ([], [], 0, 0, []))

    def test_strips_layouts_round_trip_and_the_preset_is_recorded(self):
        result, session = run("drift", n=9, layout_preset="strips")
        self.assertEqual((session["n"], session["layout_preset"]), (9, "strips"))
        reopened = reopen_session(session_to_json(session), POOL)
        self.assertEqual(canonical(reopened.state), canonical(result["state"]))

    def test_a_saved_layout_file_path_reopens_without_a_cli_override(self):
        preset = Path('fixtures/layouts/valid/strips-custom-preset.json').resolve()
        result = schedule_play(POOL, 4, PRESETS['drift'], 10, 24, seed=5, layout_preset=preset)
        session = session_from_schedule(result['schedule'], result['config'], mode='drift',
                                        duration_seconds=10, layout_preset=str(preset))
        reopened = reopen_session(session_to_json(session), POOL)
        self.assertEqual(canonical(reopened.state), canonical(result['state']))

    def test_a_saved_layout_basename_reopens_when_the_file_exists(self):
        source = Path('fixtures/layouts/valid/strips-custom-preset.json').resolve()
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder, 'my-preset.json')
            shutil.copyfile(source, target)
            previous = Path.cwd()
            try:
                os.chdir(folder)
                result = schedule_play(POOL, 4, PRESETS['drift'], 10, 24, seed=5, layout_preset=target)
                session = session_from_schedule(result['schedule'], result['config'], mode='drift',
                                                duration_seconds=10, layout_preset=target.name)
                reopened = reopen_session(session_to_json(session), POOL)
            finally:
                os.chdir(previous)
        self.assertEqual(canonical(reopened.state), canonical(result['state']))

    def test_a_built_in_preset_name_is_not_shadowed_by_a_same_named_file(self):
        result = schedule_play(POOL, 4, PRESETS['drift'], 10, 24, seed=5, layout_preset='strips')
        session = session_from_schedule(result['schedule'], result['config'], mode='drift',
                                        duration_seconds=10, layout_preset='strips')
        with tempfile.TemporaryDirectory() as folder:
            Path(folder, 'strips').write_text('not a preset', encoding='utf-8')
            previous = Path.cwd()
            try:
                os.chdir(folder)
                reopened = reopen_session(session_to_json(session), POOL)
            finally:
                os.chdir(previous)
        self.assertEqual(canonical(reopened.state), canonical(result['state']))

    def test_a_missing_saved_layout_file_path_reports_unreadable_file_not_unknown_preset(self):
        _result, session = run("drift", n=4, duration=10, seed=5)
        with tempfile.TemporaryDirectory() as folder:
            previous = Path.cwd()
            try:
                os.chdir(folder)
                for missing_path in ("missing/custom-preset.json", "missing\\custom-preset.json"):
                    with self.subTest(layout_preset=missing_path):
                        saved = copy.deepcopy(session)
                        saved["layout_preset"] = missing_path
                        with self.assertRaisesRegex(PlayError, "cannot read layout file"):
                            reopen_session(session_to_json(saved), POOL)
                unknown = copy.deepcopy(session)
                unknown["layout_preset"] = "no-such-preset"
                with self.assertRaisesRegex(PlayError, "unknown preset"):
                    reopen_session(session_to_json(unknown), POOL)
            finally:
                os.chdir(previous)

    def test_reopening_enforces_the_saved_render_segment_limit(self):
        config = copy.deepcopy(PRESETS['random'])
        config['limits'] = {'max_render_segments': 45, 'refuse_unrenderable': True}
        result = schedule_play(POOL, 3, config, 30, 24, seed=0)
        session = session_from_schedule(result['schedule'], result['config'], mode='random', duration_seconds=30)
        library = [record for record in POOL if record['id'] != 'clip-029']
        with self.assertRaisesRegex(PlayError, '46 render segments'):
            reopen_session(session_to_json(session), library)

    def test_saving_a_reopened_session_gives_the_same_bytes(self):
        _result, session = run("chronological")
        text = session_to_json(session)
        reopened = reopen_session(text, POOL)
        again = session_from_schedule(reopened.schedule, session["config"], mode=session["mode"],
                                      duration_seconds=session["duration_seconds"])
        self.assertEqual(session_to_json(again), text)

    def test_serialisation_is_deterministic_and_canonical(self):
        _a, first = run("magnetic", seed="night")
        _b, second = run("magnetic", seed="night")
        self.assertEqual(session_to_json(first), session_to_json(second))
        text = session_to_json(first)
        self.assertTrue(text.endswith("}\n") and not text.endswith("\n\n"))
        self.assertEqual(session_to_json(parse_session(text)), text)
        self.assertEqual(json.dumps(json.loads(text), sort_keys=True, indent=2, ensure_ascii=False) + "\n", text)
        _c, other = run("magnetic", seed="day")
        self.assertNotEqual(session_to_json(other), text)

    def test_the_file_names_clips_in_play_order_by_id_and_holds_no_media(self):
        result, session = run("random")
        self.assertEqual(session["schema"], SESSION_SCHEMA)
        self.assertEqual((session["mode"], session["seed"], session["n"], session["fps"]), ("random", 5, 4, 24))
        self.assertEqual(session["config"], result["config"])
        schedule = result["schedule"]
        order = [schedule.initial[loop] for loop in schedule.loop_ids]
        order += [c["clip"] for c in schedule.changes if c["op"] == "show"]
        self.assertEqual(session["clips"], list(dict.fromkeys(order)))
        self.assertEqual(set(session["clips"]), {s["id"] for s in result["state"]["sources"]})
        text = session_to_json(session)
        for source in result["state"]["sources"]:
            self.assertNotIn(source["sha256"], text)
            self.assertNotIn(source["path"], text)
        for forbidden in (".mp4", ".mov", "media/", "caption", "analysis"):
            self.assertNotIn(forbidden, text)
        outside_config = {k: v for k, v in json.loads(text).items() if k != "config"}
        keys = set()

        def walk(value):
            if isinstance(value, dict):
                keys.update(value)
                for item in value.values():
                    walk(item)
            elif isinstance(value, list):
                for item in value:
                    walk(item)
        walk(outside_config)
        self.assertFalse(keys & {"path", "sha256", "duration", "source", "sources", "media"}, keys)


class MissingClipTests(unittest.TestCase):
    def setUp(self):
        self.result, self.session = run("random", n=4, duration=40)
        self.text = session_to_json(self.session)

    def test_missing_clips_are_skipped_named_and_never_shown(self):
        clips = self.session["clips"]
        gone = [clips[-1], clips[-3]]                       # clips that only enter through later changes
        library = [r for r in POOL if r["id"] not in gone]
        reopened = reopen_session(self.text, library)
        self.assertEqual(reopened.missing, [c for c in clips if c in gone])
        self.assertEqual(reopened.excluded, [])
        used = {s["id"] for s in reopened.state["sources"]}
        self.assertFalse(used & set(gone))
        self.assertEqual(used, set(clips) - set(gone))
        self.assertGreaterEqual(reopened.dropped_shows, 2)
        composition.validate_state(reopened.state)
        # every other change survives, at its own frame
        kept = [c for c in self.session["changes"] if c["op"] == "swap" or c["clip"] not in gone]
        self.assertEqual(reopened.schedule.changes, kept)

    def test_a_skipped_change_leaves_the_loop_on_its_clip(self):
        initial = {clip for _loop, clip in self.session["initial"]}
        shows = [c for c in self.session["changes"] if c["op"] == "show"]
        change = next(c for c in shows if c["clip"] not in initial
                      and sum(1 for o in shows if o["clip"] == c["clip"]) == 1)
        reopened = reopen_session(self.text, [r for r in POOL if r["id"] != change["clip"]])
        self.assertEqual(reopened.missing, [change["clip"]])
        self.assertEqual(reopened.dropped_shows, 1)

        def at(frame):
            snap = {}
            for when, value in reopened.schedule.timeline():
                if when <= frame:
                    snap = value
            return snap
        self.assertEqual(at(change["frame"])[change["loop"]], at(change["frame"] - 1)[change["loop"]])

    def test_a_loop_whose_first_clip_is_missing_starts_on_its_own_next_clip(self):
        loop, first = self.session["initial"][1]
        own = [c["clip"] for c in self.session["changes"] if c["op"] == "show" and c["loop"] == loop]
        reopened = reopen_session(self.text, [r for r in POOL if r["id"] != first])
        self.assertEqual(reopened.missing, [first])
        self.assertEqual(reopened.restarted_loops, [loop])
        self.assertEqual(reopened.schedule.initial[loop], own[0])
        self.assertEqual(len(set(reopened.schedule.initial.values())), self.session["n"])

    def test_no_clip_ever_plays_on_two_loops_and_nothing_is_brought_in(self):
        clips = self.session["clips"]
        for drop in range(0, len(clips) - self.session["n"], 2):
            gone = set(clips[drop:drop + 3])
            reopened = reopen_session(self.text, [r for r in POOL if r["id"] not in gone])
            for _frame, snap in reopened.schedule.timeline():
                self.assertEqual(len(set(snap.values())), self.session["n"])
                self.assertTrue(set(snap.values()) <= set(clips) - gone)

    def test_too_few_playable_clips_is_refused_not_filled(self):
        keep = set(self.session["clips"][: self.session["n"] - 1])
        with self.assertRaisesRegex(PlayError, "fewer than its 4 loops"):
            reopen_session(self.text, [r for r in POOL if r["id"] in keep])

    def test_clips_the_sessions_rules_now_exclude_are_skipped_and_named_apart(self):
        clip = self.session["clips"][-1]
        library = copy.deepcopy(POOL)
        record = next(r for r in library if r["id"] == clip)
        record["needs_review"] = True
        _eligible, excluded = eligible_pool(library, self.session["config"]["exclusion"])
        self.assertIn(clip, excluded)
        reopened = reopen_session(self.text, library)
        self.assertEqual((reopened.missing, reopened.excluded), ([], [clip]))
        self.assertNotIn(clip, {s["id"] for s in reopened.state["sources"]})

    def test_an_empty_library_says_so(self):
        with self.assertRaises(PlayError):
            reopen_session(self.text, [])


class ValidationTests(unittest.TestCase):
    def setUp(self):
        _result, self.session = run("random", n=3, duration=20)

    def broken(self, change) -> dict:
        data = json.loads(session_to_json(self.session))
        change(data)
        return data

    def test_malformed_sessions_are_refused(self):
        cases = {
            "schema": lambda d: d.update(schema="other/1"),
            "unknown key": lambda d: d.update(media="x"),
            "missing key": lambda d: d.pop("clips"),
            "seed": lambda d: d.update(seed=99),
            "digest": lambda d: d.update(config_sha256="0" * 64),
            "n": lambda d: d.update(n=13),
            "fps": lambda d: d.update(fps=0),
            "duration": lambda d: d.update(duration_seconds=-1),
            "loops": lambda d: d.update(loops=d["loops"][:-1]),
            "clip id": lambda d: d["initial"][0].__setitem__(1, "../etc/passwd"),
            "duplicate start": lambda d: d["initial"][1].__setitem__(1, d["initial"][0][1]),
            "frame order": lambda d: d["changes"].__setitem__(1, {**d["changes"][1], "frame": 0}),
            "frame range": lambda d: d["changes"].append({**d["changes"][-1], "frame": 10 ** 9}),
            "op": lambda d: d["changes"][0].update(op="hold"),
            "extra change key": lambda d: d["changes"][0].update(path="media/x.mp4"),
            "clips order": lambda d: d.update(clips=list(reversed(d["clips"]))),
            "two loops": lambda d: d["changes"][0].update(clip=d["initial"][-1][1]) if d["changes"][0]["loop"]
            != d["initial"][-1][0] else d["changes"][0].update(clip=d["initial"][0][1]),
        }
        for name, change in cases.items():
            with self.subTest(case=name):
                with self.assertRaises(PlayError):
                    parse_session(self.broken(change))
        for text in ("", "[]", "{", "null"):
            with self.subTest(text=text), self.assertRaises(PlayError):
                parse_session(text)

    def test_a_valid_session_parses_unchanged(self):
        self.assertEqual(parse_session(session_to_json(self.session)), self.session)


if __name__ == "__main__":
    unittest.main()
