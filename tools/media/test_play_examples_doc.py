"""PLAY_MODES.md worked examples: each example is a faithful trace of the engine and says what the code does."""
import io
import json
import unittest
from contextlib import redirect_stdout
from fractions import Fraction
from itertools import combinations

from simvltanea.authoring import play_engine
from simvltanea.authoring.play_config import CURSOR_SHAPES
from simvltanea.authoring.play_presets import PRESETS
from simvltanea.authoring.play_rng import weighted_pick
from simvltanea.authoring.test_play_support import digest
from tools.media import play_docs, play_examples as ex

FPS = ex.FPS


def exact_odds(n16):
    """The chance of each position under ``weighted_pick``, found from the function itself (no shared arithmetic).

    The pick is a step function of the 64-bit draw ``u``: positions own consecutive intervals of ``u``. A binary
    search finds where each interval ends, so the chance of a position is its interval's length over 2**64.
    """
    labels = [str(i) for i in range(len(n16))]
    top = 1 << 64

    def owner(u):
        return int(weighted_pick(labels, n16, u))

    bounds, start = [], 0
    for i in range(len(labels)):
        if start >= top or owner(start) > i:
            bounds.append(start)
            continue
        lo, hi = start, top                       # first u whose owner is past i
        while lo < hi:
            mid = (lo + hi) // 2
            if owner(mid) > i:
                hi = mid
            else:
                lo = mid + 1
        bounds.append(lo)
        start = lo
    out, previous = [], 0
    for end in bounds:
        out.append(Fraction(end - previous, top))
        previous = end
    return out


class TraceFidelityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.runs = {name: ex.run(name) for name in ex.example_names()}

    def test_there_is_an_example_for_every_preset_and_every_path_shape(self):
        self.assertEqual(set(PRESETS) | set(ex.SHAPE_EXAMPLES), set(self.runs))
        shapes = {out["config"]["path"]["shape"] for out in self.runs.values()}
        self.assertEqual(shapes, {"random", "round", "playlist", "follow", *CURSOR_SHAPES})

    def test_tracing_changes_nothing(self):
        for name, out in self.runs.items():
            with self.subTest(name):
                self.assertIs(play_engine.Engine.__name__, "Engine")
                plain = ex.run(name, trace=False)
                self.assertEqual(digest(out["state"]), digest(plain["state"]))
                self.assertNotIn("steps", plain)

    def test_the_steps_are_exactly_the_schedule(self):
        for name, out in self.runs.items():
            with self.subTest(name):
                sched = out["schedule"]
                expected = [(0, loop, clip) for loop, clip in sched.initial.items()]
                expected += [(c["frame"], c["loop"], c["clip"]) for c in sched.changes if c["op"] == "show"]
                got = [(s.frame, s.loop, s.clip) for s in out["steps"]]
                self.assertEqual(sorted(got), sorted(expected))
                self.assertFalse([c for c in sched.changes if c["op"] != "show"], "an example swapped clips")

    def test_every_odds_figure_is_the_chance_weighted_pick_gives(self):
        checked = 0
        for name, out in self.runs.items():
            for step in out["steps"]:
                with self.subTest(name=name, frame=step.frame, loop=step.loop):
                    self.assertEqual(len(step.n16), len(step.candidates))
                    exact = exact_odds(step.n16)
                    for odds, chance in zip(step.odds, exact):
                        self.assertLessEqual(abs(Fraction(odds, 1000) - chance), Fraction(1, 2000))
                    self.assertEqual(step.scored, len(set(step.n16)) > 1)
                    checked += len(step.candidates) > 1
        self.assertGreater(checked, 50)

    def test_every_shown_clip_was_offered_and_free(self):
        for name, out in self.runs.items():
            for step in out["steps"]:
                with self.subTest(name=name, frame=step.frame, loop=step.loop):
                    self.assertIn(step.clip, step.candidates)
                    self.assertNotIn(step.clip, step.note["screen"].values())
                    for clip in step.candidates:
                        self.assertNotIn(clip, step.note["screen"].values(), "a busy clip was offered")

    def test_unscored_modes_give_every_candidate_the_same_odds(self):
        for name in ("random", "chronological", "rainbow", "playlist", "pingpong", "diverge", "round_clips"):
            for step in self.runs[name]["steps"]:
                self.assertFalse(step.scored, name)
                self.assertEqual(len(set(step.n16)), 1, name)

    def test_relation_modes_are_scored_once_something_is_on_screen(self):
        for name in ("opposites", "city_vs_nature", "near_vs_far", "drift", "sticky", "magnetic", "follow"):
            later = [s for s in self.runs[name]["steps"] if s.frame > 0]
            self.assertTrue(later and all(s.scored for s in later), name)


class ExampleClaimsTests(unittest.TestCase):
    """What each example's rows say is what the scheduler did."""

    @classmethod
    def setUpClass(cls):
        cls.runs = {name: ex.run(name) for name in ex.example_names()}
        cls.pool = {r["id"]: r for r in ex.fixture()}

    def ranks(self, name):
        out = self.runs[name]
        rank = {clip: i for i, clip in enumerate(out["order"])}
        return {loop: [rank[c] for c in seq] for loop, seq in ex.sequences(out).items()}

    def test_cursor_rows_name_the_place_the_cursor_reached(self):
        for name, out in self.runs.items():
            if out["config"]["path"]["shape"] not in CURSOR_SHAPES:
                continue
            for step in out["steps"]:
                with self.subTest(name=name, frame=step.frame):
                    walk = step.note["walk"]
                    self.assertEqual(out["order"][walk["to"]], step.clip)
                    if not walk["initial"]:
                        landings, _ = ex.walk_landings(walk, out["config"]["path"]["step"], len(out["order"]))
                        self.assertEqual(landings[-1], walk["to"])
                        by_rank = dict(enumerate(out["order"]))
                        for pos in landings[:-1]:     # a place passed over was busy, cooling or merely not chosen
                            clip = by_rank[pos]
                            self.assertTrue(clip in walk["busy"] or clip in walk["cooling"] or clip in step.candidates)

    def test_chronological_runs_forward_in_time_and_reverse_runs_backward(self):
        for name, sign in (("chronological", 1), ("reverse_chronological", -1)):
            for loop, ranks in self.ranks(name).items():
                self.assertEqual(ranks, sorted(ranks), (name, loop))
                stamps = [self.pool[c]["captured_at"] for c in ex.sequences(self.runs[name])[loop]]
                self.assertEqual(stamps, sorted(stamps, reverse=sign < 0), (name, loop))

    def test_the_two_ends_close_in_on_the_middle(self):
        for name, first in (("oldest_meets_newest", "low"), ("newest_meets_oldest", "high")):
            out = self.runs[name]
            middle = -(-len(out["order"]) // 2)
            for index, (loop, ranks) in enumerate(self.ranks(name).items()):
                end = first if index % 2 == 0 else ("high" if first == "low" else "low")
                if end == "low":
                    self.assertEqual(ranks, sorted(ranks))
                    self.assertTrue(all(r < middle for r in ranks), (name, loop, ranks))
                else:
                    self.assertEqual(ranks, sorted(ranks, reverse=True))
                    self.assertTrue(all(r >= middle for r in ranks), (name, loop, ranks))

    def test_diverge_moves_out_from_the_middle_and_pingpong_turns_at_an_end(self):
        ranks = self.ranks("diverge")
        starts = sorted(seq[0] for seq in ranks.values())
        self.assertLessEqual(starts[-1] - starts[0], 2)
        size = len(self.runs["pingpong"]["order"])
        turned = [s for s in self.runs["pingpong"]["steps"] if s.frame and s.note["walk"]["to_dir"] != s.note["walk"]["dir"]]
        self.assertTrue(turned, "the pingpong example never reaches an end; lengthen its stride")
        rank = {clip: i for i, clip in enumerate(self.runs["pingpong"]["order"])}
        self.assertIn("turns round", ex.why(turned[0], self.runs["pingpong"]["config"], rank, size, {}))

    def test_the_feature_orders_offer_only_places_ahead_of_the_cursor(self):
        for name in ("calm_to_intense", "dark_to_light", "rainbow"):
            out = self.runs[name]
            window = out["config"]["path"]["window"]
            axis = out["config"]["order"]["axis"]
            values = [self.pool[c]["features"][axis] for c in out["order"]]
            self.assertEqual(values, sorted(values), name)
            for step in out["steps"]:
                self.assertLessEqual(len(step.candidates), window + 1, name)

    def test_a_round_of_clips_repeats_loop_1_one_delay_later(self):
        out = self.runs["round_clips"]
        path = out["config"]["path"]
        delay = path["delay_beats"] * int(path["beat_seconds"] * FPS)
        timeline = out["schedule"].timeline()

        def at(loop, frame):
            shown = None
            for start, snap in timeline:
                if start > frame:
                    break
                shown = snap[loop]
            return shown

        compared = 0
        for k, loop in enumerate(out["schedule"].loop_ids):
            for frame in range(k * delay, out["schedule"].frames):
                self.assertEqual(at(loop, frame), at("loop-1", frame - k * delay))
                compared += 1
        self.assertGreater(compared, FPS * ex.SECONDS)

    def test_a_round_of_tags_repeats_the_shot_sequence_on_different_clips(self):
        out = self.runs["round_tags"]
        path = out["config"]["path"]
        delay = path["delay_beats"] * int(path["beat_seconds"] * FPS)
        shot = {cid: (r["analysis"] or {}).get("shot") for cid, r in self.pool.items()}
        loops = out["schedule"].loop_ids
        timeline = out["schedule"].timeline()
        for frame, snap in timeline:
            self.assertEqual(len(set(snap.values())), len(loops), "a clip was on two loops at once")

        def at(loop, frame):
            shown = None
            for start, snap in timeline:
                if start > frame:
                    break
                shown = snap[loop]
            return shown

        for k, loop in enumerate(loops):
            for frame in range(k * delay, out["schedule"].frames, FPS // 2):
                self.assertEqual(shot[at(loop, frame)], shot[at("loop-1", frame - k * delay)])
        usable, other = ex.usable_tag_values(out, path["tag"])
        self.assertGreaterEqual(len(usable), 2, "the fixture must give the round of tags more than one shot size")
        self.assertEqual(len({shot[s.clip] for s in out["steps"]}), len(usable))

    def test_a_playlist_shows_no_clip_twice_before_its_deck_is_spent(self):
        steps = self.runs["playlist"]["steps"]
        eligible = self.runs["playlist"]["report"]["eligible"]
        self.assertLess(len(steps), eligible)
        self.assertEqual(len({s.clip for s in steps}), len(steps))
        self.assertEqual(steps[-1].note["deal"]["left"], eligible - len(steps))

    def test_follow_relates_each_pick_to_its_own_loop_only(self):
        # With the novelty and recency pressures off, a follow pick's odds rank the candidates exactly by their
        # affinity to the clip this loop is leaving (ties aside), whatever the other loops show.
        config = ex.example_config("follow")
        config["timing"].update(novelty=0.0, recency=0.0)
        with ex._tracing() as made:
            out = play_engine.schedule_play(ex.fixture(), ex.LOOPS, config, ex.SECONDS, FPS, ex.SEED)
        model, own, checked = out["model"], {}, 0
        for step in made[0].steps:
            if step.loop in own:
                affinity = [model.affinity(c, own[step.loop]) for c in step.candidates]
                for (a, x), (b, y) in combinations(zip(affinity, step.n16), 2):
                    # logits are rounded to 1/16 bit, which keeps the order but may merge close affinities
                    if a == b:
                        self.assertEqual(x, y)
                    elif a < b:
                        self.assertLessEqual(x, y)
                    else:
                        self.assertGreaterEqual(x, y)
                checked += 1
            own[step.loop] = step.clip
        self.assertGreater(checked, 3)


class PageTests(unittest.TestCase):
    def setUp(self):
        self.text = play_docs.DOC.read_text(encoding="utf-8")

    def test_the_page_carries_the_generated_examples_unchanged(self):
        self.assertIn(ex.examples_block(), self.text)
        for name in ex.example_names():
            self.assertRegex(self.text, rf"#### (Preset|Shape) `{name}`")

    def test_the_command_prints_each_example_as_it_appears_on_the_page(self):
        for name in ex.example_names():
            out = io.StringIO()
            with redirect_stdout(out):
                self.assertEqual(ex.main(["--mode", name]), 0)
            self.assertIn(out.getvalue().rstrip("\n"), self.text, name)
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(ex.main(["--list"]), 0)
        self.assertEqual(out.getvalue().split(), ex.example_names())
        with redirect_stdout(io.StringIO()), self.assertRaises(SystemExit):
            ex.main(["--bogus"])

    def test_an_unknown_example_is_refused(self):
        err = io.StringIO()
        from contextlib import redirect_stderr
        with redirect_stderr(err):
            self.assertEqual(ex.main(["--mode", "no_such_mode"]), 2)
        self.assertIn("unknown example", err.getvalue())

    def test_the_examples_are_reproducible_and_depend_on_the_seed(self):
        self.assertEqual(ex.examples_block(), ex.examples_block())
        original = ex.SEED
        try:
            ex.SEED = original + 1
            other = ex.example_block("random")
        finally:
            ex.SEED = original
        self.assertNotEqual(other, ex.example_block("random"))

    def test_a_changed_step_is_caught_by_the_drift_check(self):
        block = ex.examples_block()
        row = next(line for line in block.splitlines() if line.startswith("| 6.21 |"))
        drifted = self.text.replace(row, row.replace("| 6.21 |", "| 6.25 |"), 1)
        self.assertNotEqual(drifted, self.text)
        self.assertEqual(play_docs.render(drifted), self.text)

    def test_the_fixture_is_invented_and_carries_no_location_or_capture_metadata(self):
        records = ex.fixture()
        self.assertEqual(len(records), ex.POOL_SIZE)
        for record in records:
            self.assertEqual(set(record) - {"captured_at"}, {"id", "sha256", "duration", "analysis", "features",
                                                             "needs_review", "error", "_truth"})
            if record["analysis"]:
                self.assertFalse(record["analysis"]["privacy"]["location_identifiable"])
        dumped = json.dumps(records).lower()
        for word in ("gps", "exif", "latitude", "longitude", "location\":"):
            self.assertNotIn(word, dumped)
        block = ex.examples_block().lower()
        for word in ("gps", "exif", "latitude", "longitude", "sentinel", "_truth"):
            self.assertNotIn(word, block)


if __name__ == "__main__":
    unittest.main()
