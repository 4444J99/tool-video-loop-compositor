"""Every play mode under a seed at the edges of a library: empty, one clip, the smallest library that plays,
untagged clips and a very large library.

Each test runs over every built-in preset, so a preset added later is covered without editing this file. The
promise under test is the one in docs/architecture/PLAY_MODES.md ("Seeds and repeatability"): the same library,
mode and seed give the same state, byte for byte, whatever order the library is listed in; and a library that
cannot play is refused with the same message in every mode, never padded with filler.
"""
from __future__ import annotations

import unittest

from simvltanea.authoring import play_engine as pe
from simvltanea.authoring import play_presets as pp
from simvltanea.authoring.play_config import PlayError, validate_config
from simvltanea.authoring.test_gravity_pool import make_pool, strip_tags
from simvltanea.authoring.test_play_support import FPS, digest, pool_of, sequences, time_limit

# Modes that draw nothing at random: every seed shows the same clips (see test_play_modes).
SEED_INDEPENDENT = {"round_clips"}
# The two rounds refuse a library that is too small for their canon, explicitly and in every seed.
ROUND_REFUSALS = {"round_clips": "too few clips for this canon without repeating a clip on two loops",
                  "round_tags": r"needs a shot value shared by at least \d+ clips"}
LARGE = 12_000          # 30 times the default limits.max_candidates, so the seeded candidate sample is exercised


def run(records, config, n=2, seconds=30, seed=1, **extra):
    return pe.schedule_play(list(records), n, config, seconds, FPS, seed, **extra)


def tagged_eligible(count: int) -> list[dict]:
    """``count`` eligible clips of the synthetic pool, each with a capture time and every measured feature."""
    eligible = pe.eligible_pool(list(pool_of(120)), pp.PRESETS["sticky"]["exclusion"])[0]
    return [r for r in eligible if "captured_at" in r][:count]


def untagged_allowed(config: dict) -> dict:
    """``config`` with never-tagged clips admitted (safety not required, unknowns allowed)."""
    return validate_config({"exclusion": {"require_safety_clear": False, "untagged_policy": "allow"}}, config)


class EmptyLibraryTests(unittest.TestCase):
    def test_every_mode_refuses_an_empty_library_with_the_same_message(self):
        for name, config in sorted(pp.PRESETS.items()):
            for seed in (0, 1, "text"):
                with self.subTest(preset=name, seed=seed), self.assertRaises(PlayError) as caught:
                    run([], config, seed=seed)
                self.assertEqual(str(caught.exception), "need 2 eligible distinct clips, have 0; no filler is created")

    def test_an_empty_library_is_refused_at_every_loop_count_and_on_strips(self):
        for name, config in sorted(pp.PRESETS.items()):
            for n in range(2, 8):
                with self.subTest(preset=name, n=n), self.assertRaisesRegex(PlayError, f"need {n} eligible .* have 0"):
                    run([], config, n=n)
            with self.subTest(preset=name, layout="strips"), \
                    self.assertRaisesRegex(PlayError, "need 12 eligible .* have 0"):
                run([], config, n=12, layout_preset="strips")

    def test_a_library_whose_every_clip_is_excluded_is_refused_with_counted_reasons(self):
        flagged = [r for r in pool_of(120) if r["needs_review"] or r["error"] is not None]
        self.assertGreater(len(flagged), 2)
        for name, config in sorted(pp.PRESETS.items()):
            with self.subTest(preset=name), self.assertRaises(PlayError) as caught:
                run(flagged, config)
            message = str(caught.exception)
            self.assertIn(f"have 0; no filler is created ({len(flagged)} excluded: safety {len(flagged)})", message)
            for record in flagged:                      # counts only: no clip id reaches the message
                self.assertNotIn(record["id"], message)


class OneClipTests(unittest.TestCase):
    def test_every_mode_refuses_a_single_clip_and_never_shows_it_twice(self):
        one = tagged_eligible(1)
        for name, config in sorted(pp.PRESETS.items()):
            for n in (2, 3, 7):
                with self.subTest(preset=name, n=n), self.assertRaises(PlayError) as caught:
                    run(one, config, n=n)
                self.assertEqual(str(caught.exception),
                                 f"need {n} eligible distinct clips, have 1; no filler is created")

    def test_a_single_clip_cannot_be_played_as_one_loop_either(self):
        for name, config in sorted(pp.PRESETS.items()):
            with self.subTest(preset=name), self.assertRaisesRegex(PlayError, "at least N = 2"):
                run(tagged_eligible(1), config, n=1, layout_preset="strips")

    def test_a_single_eligible_clip_among_excluded_ones_is_refused_with_counted_reasons(self):
        flagged = [r for r in pool_of(120) if r["needs_review"] or r["error"] is not None]
        records = flagged + tagged_eligible(1)
        for name, config in sorted(pp.PRESETS.items()):
            with self.subTest(preset=name), self.assertRaisesRegex(
                    PlayError, rf"have 1; no filler is created \({len(flagged)} excluded: safety {len(flagged)}\)"):
                run(records, config)


class SmallestLibraryTests(unittest.TestCase):
    def test_a_library_of_exactly_n_clips_plays_both_clips_in_every_mode_that_can(self):
        """Two clips, two loops: both are on screen the whole time, nothing is invented, and the seed repeats it.

        The two rounds refuse it explicitly instead: ``round_clips`` needs more clips than loops so that no
        clip is on two loops at once while the canon is delayed, and ``round_tags`` needs a shot value shared by
        more clips than there are loops. Every other mode plays it.
        """
        two = tagged_eligible(2)
        ids = {r["id"] for r in two}
        for name, config in sorted(pp.PRESETS.items()):
            with self.subTest(preset=name):
                if name in ROUND_REFUSALS:
                    with self.assertRaisesRegex(PlayError, ROUND_REFUSALS[name]):
                        run(two, config)
                    continue
                first = run(two, config, seed=4)
                again = run(list(reversed(two)), config, seed=4)
                self.assertEqual(digest(first["state"]), digest(again["state"]))
                self.assertEqual({s["id"] for s in first["state"]["sources"]}, ids)
                for frame, snapshot in first["schedule"].timeline():
                    self.assertEqual(set(snapshot.values()), ids, f"frame {frame}")


class UntaggedClipTests(unittest.TestCase):
    def test_a_library_of_only_untagged_clips_is_refused_by_default_in_every_mode(self):
        untagged = strip_tags(list(pool_of(60)))
        for name, config in sorted(pp.PRESETS.items()):
            with self.subTest(preset=name), self.assertRaises(PlayError) as caught:
                run(untagged, config)
            message = str(caught.exception)
            self.assertIn("have 0; no filler is created (60 excluded: untagged 60)", message)
            self.assertIn("tag it first", message)

    def test_adding_untagged_clips_to_a_library_changes_nothing_in_any_mode(self):
        """Untagged records are excluded by default, so they cannot move a seeded selection by a single byte."""
        extra = strip_tags(make_pool(150)[120:])        # 30 new ids, none of them tagged
        tagged = list(pool_of(120))
        mixed = tagged[:40] + extra[:15] + tagged[40:] + extra[15:]
        for name, config in sorted(pp.PRESETS.items()):
            with self.subTest(preset=name):
                plain = run(tagged, config, n=3, seed=9)
                with_untagged = run(mixed, config, n=3, seed=9)
                self.assertEqual(digest(plain["state"]), digest(with_untagged["state"]))
                self.assertEqual(with_untagged["report"]["excluded_counts"].get("untagged"), len(extra))
                shown = {clip for seq in sequences(with_untagged).values() for clip in seq}
                self.assertFalse(shown & {r["id"] for r in extra})

    def test_untagged_clips_play_repeatably_under_a_seed_when_admitted(self):
        """With safety not required, untagged clips play on their measured features alone, still seeded."""
        untagged = strip_tags(list(pool_of(60)))
        for name, preset in sorted(pp.PRESETS.items()):
            config = untagged_allowed(preset)
            with self.subTest(preset=name):
                if name == "round_tags":            # a round of tags has no tags to follow
                    with self.assertRaisesRegex(PlayError, ROUND_REFUSALS["round_tags"]):
                        run(untagged, config, n=3)
                    continue
                first = run(untagged, config, n=3, seed=5)
                self.assertEqual(first["report"]["eligible"], 60)
                again = run(list(reversed(untagged)), config, n=3, seed=5)
                self.assertEqual(digest(first["state"]), digest(again["state"]))
                other = run(untagged, config, n=3, seed=6)
                self.assertNotEqual(digest(first["state"]), digest(other["state"]))
                if name not in SEED_INDEPENDENT:
                    self.assertNotEqual(sequences(first), sequences(other))

    def test_untagged_clips_stay_out_under_the_exclude_policy_even_without_the_safety_requirement(self):
        records = list(pool_of(60)) + strip_tags(make_pool(80)[60:])
        untagged = {r["id"] for r in records if r["analysis"] is None}      # the synthetic pool has its own too
        self.assertGreater(len(untagged), 20)
        for name, preset in sorted(pp.PRESETS.items()):
            config = validate_config({"exclusion": {"require_safety_clear": False, "untagged_policy": "exclude"}},
                                     preset)
            with self.subTest(preset=name):
                out = run(records, config, n=3, seed=2)
                self.assertEqual(out["report"]["excluded_counts"].get("untagged"), len(untagged))
                shown = {clip for seq in sequences(out).values() for clip in seq}
                self.assertFalse(shown & untagged)


class LargeLibraryTests(unittest.TestCase):
    """A library 30 times larger than the candidate limit: still seeded, still bounded, order never matters."""

    @classmethod
    def setUpClass(cls):
        cls.library = make_pool(LARGE)
        cls.reversed_library = list(reversed(cls.library))

    def test_every_mode_repeats_byte_for_byte_on_a_very_large_library_listed_in_any_order(self):
        with time_limit(240):
            for name, config in sorted(pp.PRESETS.items()):
                with self.subTest(preset=name):
                    first = run(self.library, config, n=3, seconds=20, seed="large")
                    self.assertGreater(first["report"]["eligible"], 9_000)
                    again = run(self.reversed_library, config, n=3, seconds=20, seed="large")
                    self.assertEqual(digest(first["state"]), digest(again["state"]))
                    ids = [s["id"] for s in first["state"]["sources"]]
                    self.assertEqual(len(ids), len(set(ids)))          # no clip invented or duplicated

    def test_the_seed_still_chooses_on_a_very_large_library(self):
        with time_limit(240):
            for name in ("random", "sticky", "opposites", "chronological", "rainbow"):
                config = pp.PRESETS[name]
                with self.subTest(preset=name):
                    a = sequences(run(self.library, config, n=3, seconds=20, seed=1))
                    b = sequences(run(self.library, config, n=3, seconds=20, seed=2))
                    self.assertNotEqual(a, b)


if __name__ == "__main__":
    unittest.main()
