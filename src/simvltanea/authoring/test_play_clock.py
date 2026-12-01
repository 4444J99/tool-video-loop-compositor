"""Clocking: validation, exact rate and phase arithmetic, seeded determinism, off-mode identity, the cycle
positions and their display, and the clocks surviving a record or a session playlist."""
from __future__ import annotations

import copy
import json
import os
import re
import subprocess
import sys
import unittest
from fractions import Fraction

from simvltanea.authoring import composition as c
from simvltanea.authoring import play_clock as pk
from simvltanea.authoring import play_config as pc
from simvltanea.authoring import play_presets as pp
from simvltanea.authoring.play_encode import base_state_for
from simvltanea.authoring.play_session import parse_session, reopen_session, session_from_schedule, session_to_json
from simvltanea.authoring.test_play_support import cfg, digest, play, pool_of

SYNC = {"mode": "sync", "cycle_seconds": "4", "ratios": ["1", "3/2", "2"], "phases": ["0", "1/4", "1/2"]}
FREE = {"mode": "free", "drift": "seeded", "phases": "seeded", "drift_max": "1/100"}


def clocking(**values):
    return pc.validate_config({"clocking": values})["clocking"]


def example(values, seed=7, n=3, seconds=60):
    """The authored ``n``-loop layout (3 s placeholder clips), clocked, ``seconds`` long."""
    clock = clocking(**values)
    state = pk.apply_clocking(base_state_for(n), clock, seed)
    state["frames"] = seconds * 24
    c.validate_state(state)
    return state, clock


class ValidationTests(unittest.TestCase):
    def test_the_starting_values_are_off_and_alike_for_every_loop(self):
        self.assertEqual(pc.validate_config({})["clocking"],
                         {"mode": "off", "master_rate": "1", "cycle_seconds": "4", "ratios": ["1"], "phases": ["0"],
                          "drift": ["0"], "drift_max": "1/200"})
        self.assertEqual(pc.default_clocking(), pc.validate_config({})["clocking"])

    def test_rationals_are_read_from_integers_text_and_json_numbers_and_kept_canonical(self):
        for given, kept in ((2, "2"), ("3/2", "3/2"), ("6/4", "3/2"), ("0.25", "1/4"), (0.5, "1/2"), (4.0, "4"),
                            ("8", "8"), ("1/16", "1/16")):
            with self.subTest(given=given):
                self.assertEqual(clocking(master_rate=given)["master_rate"], kept)
        self.assertEqual(clocking(ratios=[1, "3/2", 2.5])["ratios"], ["1", "3/2", "5/2"])
        self.assertEqual(clocking(phases=["0", "999/1000"])["phases"], ["0", "999/1000"])
        self.assertEqual(clocking(drift=["-1/50", "1/50", "0"])["drift"], ["-1/50", "1/50", "0"])

    def test_values_outside_the_declared_ranges_or_forms_are_refused(self):
        bad = {
            "master_rate": ["1/17", "81/10", 0, -1, "1/1001", "abc", "1/0", "1.5/2", " 1", "1e3", True, None,
                            float("nan"), float("inf"), [1]],
            "cycle_seconds": ["1/5", "3601", 0, "2/2001"],
            "drift_max": ["0", "1/1001", "1/49", "-1/100"],
            "ratios": ["seeded", "even", [], ["1"] * 13, ["0"], ["9"], ["1/1001"], "1", [None]],
            "phases": ["random", ["1"], ["-1/10"], ["3/2"], [], ["1/2"] * 13],
            "drift": ["even", ["1/49"], ["-21/1000"], ["0.03"]],
            "mode": ["on", "locked", None, True],
        }
        for name, values in bad.items():
            for value in values:
                with self.subTest(setting=name, value=value), self.assertRaises(pc.PlayError):
                    clocking(**{name: value})

    def test_the_declared_bounds_are_accepted_exactly(self):
        for p in pc.describe_parameters():
            if p["type"] == "rational":
                clocking(**{p["name"]: p["min"]})
                clocking(**{p["name"]: p["max"]})
            elif p["type"] == "rational_list":
                clocking(**{p["name"]: [p["item_min"]]})
                if p.get("item_max_open"):
                    with self.assertRaises(pc.PlayError):
                        clocking(**{p["name"]: [p["item_max"]]})
                else:
                    clocking(**{p["name"]: [p["item_max"]]})
                for word in p.get("keywords", []):
                    clocking(**{p["name"]: word})

    def test_sync_refuses_any_drift_and_free_accepts_it(self):
        for drift in (["1/100"], ["0", "-1/1000"], "seeded"):
            with self.subTest(drift=drift):
                with self.assertRaisesRegex(pc.PlayError, "sync locks every loop"):
                    clocking(mode="sync", drift=drift)
                self.assertEqual(clocking(mode="free", drift=drift)["drift"], drift)
        self.assertEqual(clocking(mode="sync", drift=["0", "0/7"])["drift"], ["0", "0"])
        self.assertEqual(clocking(mode="off", drift=["1/100"])["drift"], ["1/100"])     # off reads nothing

    def test_unknown_clocking_keys_are_refused(self):
        with self.assertRaisesRegex(pc.PlayError, "unknown keys"):
            pc.validate_config({"clocking": {"tempo": 120}})

    def test_the_set_option_writes_lists_keywords_and_fractions(self):
        raw = {}
        for assignment in ('clocking.ratios=["1","3/2","2"]', "clocking.phases=even", "clocking.master_rate=3/4",
                           "clocking.cycle_seconds=6", "clocking.mode=sync"):
            raw = pc.apply_set(raw, assignment)
        clock = pc.validate_config(raw)["clocking"]
        self.assertEqual((clock["ratios"], clock["phases"], clock["master_rate"], clock["cycle_seconds"], clock["mode"]),
                         (["1", "3/2", "2"], "even", "3/4", "6", "sync"))

    def test_a_default_clocking_section_is_left_out_of_the_digest(self):
        config = pc.validate_config({})
        # The starting configuration's digest from before the clocking section existed, pinned.
        self.assertEqual(pc.config_digest(config), "2815572c9554689243d72468b178cbd4ca95f35570393adf28c3f691d58b770c")
        without = {k: v for k, v in config.items() if k != "clocking"}
        self.assertEqual(pc.config_digest(config), pc.config_digest(without))
        self.assertEqual(pc.validate_config(without), config)                    # an old record is completed as off
        for change in ({"mode": "free"}, {"ratios": ["2"]}, {"drift_max": "1/50"}):
            with self.subTest(change=change):
                self.assertNotEqual(pc.config_digest(pc.validate_config({"clocking": change})), pc.config_digest(config))


class ClockArithmeticTests(unittest.TestCase):
    def test_sync_rates_and_offsets_are_the_exact_products(self):
        clocks = pk.resolve_clocks(clocking(**SYNC, master_rate="3/4"), ["a", "b", "c", "d"], 1)
        length = Fraction(4) * Fraction(3, 4)                                     # cycle_seconds * master_rate
        expected = [(1, 0), (Fraction(3, 2), Fraction(1, 4)), (2, Fraction(1, 2)), (1, 0)]   # the lists repeat
        for clock, (ratio, phase) in zip(clocks, expected):
            self.assertEqual((clock["ratio"], clock["phase"], clock["drift"]), (ratio, phase, 0))
            self.assertEqual(clock["rate"], Fraction(3, 4) * ratio)
            self.assertEqual(clock["offset"], phase * length)

    def test_free_rates_apply_the_drift(self):
        clocks = pk.resolve_clocks(clocking(mode="free", ratios=["1", "3/2"], drift=["1/100", "-1/50"]),
                                   ["a", "b", "c"], 1)
        self.assertEqual([x["rate"] for x in clocks],
                         [Fraction(101, 100), Fraction(3, 2) * Fraction(49, 50), Fraction(101, 100)])

    def test_even_phases_are_k_over_n_and_seeded_values_lie_on_their_grids(self):
        ids = [f"loop-{k}" for k in range(1, 8)]
        even = pk.resolve_clocks(clocking(mode="sync", phases="even"), ids, 1)
        self.assertEqual([x["phase"] for x in even], [Fraction(k, 7) for k in range(7)])
        for seed in (1, 2, "x", 99):
            for x in pk.resolve_clocks(clocking(**FREE), ids, seed):
                self.assertTrue(0 <= x["phase"] < 1 and 1000 % x["phase"].denominator == 0)
                self.assertTrue(abs(x["drift"]) <= Fraction(1, 100))
                self.assertEqual((x["drift"] / Fraction(1, 100) * 1000).denominator, 1)
                self.assertEqual(x["offset"], x["phase"] * 4)

    def test_a_rate_outside_the_renderers_range_is_refused_naming_the_loop(self):
        with self.assertRaisesRegex(pc.PlayError, r"loop-2 would play at rate 12 .*at most 8"):
            pk.resolve_clocks(clocking(mode="sync", master_rate="6", ratios=["1", "2"]), ["loop-1", "loop-2"], 1)
        with self.assertRaisesRegex(pc.PlayError, "clocking: loop-2"):
            play(cfg("sticky", clocking={"mode": "sync", "master_rate": "6", "ratios": ["1", "2"]}), 3, 10, 1)
        top = pk.resolve_clocks(clocking(mode="sync", master_rate="4", ratios=["2"]), ["a"], 1)
        self.assertEqual(top[0]["rate"], 8)                                       # the bound itself is allowed

    def test_only_a_rate_finer_than_a_millionth_is_rounded_half_up(self):
        clocks = pk.resolve_clocks(clocking(mode="free", master_rate="997/999", ratios=["991/993"], drift=["7/1000"]),
                                   ["a"], 1)
        exact = Fraction(997, 999) * Fraction(991, 993) * Fraction(1007, 1000)
        self.assertGreater(exact.denominator, 10 ** 6)
        self.assertEqual(10 ** 6 % clocks[0]["rate"].denominator, 0)
        self.assertLessEqual(abs(clocks[0]["rate"] - exact), Fraction(1, 2 * 10 ** 6))
        self.assertEqual(clocks[0]["rate"], Fraction(int(exact * 10 ** 6 + Fraction(1, 2)), 10 ** 6))
        sync = pk.resolve_clocks(clocking(mode="sync", master_rate="997/999", ratios=["991/993"]), ["a"], 1)
        self.assertEqual(sync[0]["rate"], Fraction(997, 999) * Fraction(991, 993))      # exact, never rounded

    def test_off_returns_the_base_itself_and_on_returns_a_valid_copy(self):
        base = base_state_for(3)
        before = json.dumps(base, sort_keys=True)
        self.assertIs(pk.apply_clocking(base, clocking(), 1), base)
        clocked = pk.apply_clocking(base, clocking(**SYNC), 1)
        self.assertEqual(json.dumps(base, sort_keys=True), before)
        c.validate_state(clocked)
        self.assertEqual([(x["rate"], x["offset"]) for x in clocked["loops"]], [("1", "0"), ("3/2", "1"), ("2", "2")])
        strip = lambda s: {**s, "loops": [{k: v for k, v in x.items() if k not in ("rate", "offset")} for x in s["loops"]]}  # noqa: E731
        self.assertEqual(strip(clocked), strip(base))

    def test_the_realignment_interval_is_the_first_moment_every_loop_is_back_at_its_phase(self):
        self.assertEqual(pk.realignment_seconds([Fraction(1), Fraction(3, 2), Fraction(2)], Fraction(4)), 8)
        self.assertEqual(pk.realignment_seconds([Fraction(2, 3), Fraction(5, 4)], Fraction(3)), 36)
        for rates, length in (([Fraction(2, 3), Fraction(5, 4)], Fraction(3)), ([Fraction(7, 5), Fraction(1)], Fraction(2)),
                              ([Fraction(3), Fraction(9, 2), Fraction(6)], Fraction(1, 2))):
            interval = pk.realignment_seconds(rates, length)
            self.assertTrue(all((interval * r / length).denominator == 1 for r in rates))
            for k in range(1, 400):                                               # nothing earlier on a fine grid
                t = interval * k / 400
                self.assertFalse(all((t * r / length).denominator == 1 for r in rates), (rates, t))


class PlayStateTests(unittest.TestCase):
    PINNED = {   # state digests of the code before the clocking section existed (pool 60, 40 s); off must keep them
        ("sticky", 3, 1): "7365d29175fbb8cca06655f26c9fce6a5d4d2874d7c5f4b06165dec459553c8e",
        ("sticky", 5, "x"): "4ed165237bc1683e6692beaedd132da078b9b8621b83ea61ba96404df11e817b",
        ("random", 3, 1): "100ab69589dced824c6552035be53285141336a946c46fe26c36fa7b49b3ae52",
        ("round_clips", 5, "x"): "eb879a4148fb485958181e2e9e540fce40b1c38aa6f1870a660a8b9140ca99e4",
    }

    def test_off_leaves_every_state_byte_identical_to_the_pinned_digests(self):
        for (name, n, seed), expected in self.PINNED.items():
            with self.subTest(preset=name, n=n, seed=seed):
                self.assertEqual(digest(play(pp.PRESETS[name], n, 40, seed, pool=60)["state"]), expected)
                inert = pc.validate_config({"clocking": {"mode": "off", "ratios": ["2"], "phases": "seeded"}},
                                           pp.PRESETS[name])
                self.assertEqual(digest(play(inert, n, 40, seed, pool=60)["state"]), expected)

    def test_clocking_changes_only_the_loops_rates_and_offsets(self):
        plain = play(cfg("sticky"), 4, 60, 3)["state"]
        for values in (SYNC, FREE, {"mode": "free", "ratios": ["1/2", "5/4"], "master_rate": "3/2"}):
            with self.subTest(values=values):
                out = play(cfg("sticky", clocking=values), 4, 60, 3)
                state = out["state"]
                clocks = pk.resolve_clocks(out["config"]["clocking"], [x["id"] for x in state["loops"]], 3)
                self.assertEqual([(x["rate"], x["offset"]) for x in state["loops"]],
                                 [(str(k["rate"]), str(k["offset"])) for k in clocks])
                for loop, before in zip(state["loops"], plain["loops"]):
                    self.assertEqual({k: v for k, v in loop.items() if k not in ("rate", "offset")},
                                     {k: v for k, v in before.items() if k not in ("rate", "offset")})
                self.assertEqual({k: v for k, v in state.items() if k != "loops"},
                                 {k: v for k, v in plain.items() if k != "loops"})
                c.validate_state(state)

    def test_the_same_seed_gives_the_same_bytes_and_another_seed_other_clocks(self):
        a = play(cfg("sticky", clocking=FREE), 3, 30, 5)["state"]
        b = play(cfg("sticky", clocking=FREE), 3, 30, 5)["state"]
        other = play(cfg("sticky", clocking=FREE), 3, 30, 6)["state"]
        self.assertEqual(c.canonical_json(a), c.canonical_json(b))
        self.assertNotEqual([(x["rate"], x["offset"]) for x in a["loops"]],
                            [(x["rate"], x["offset"]) for x in other["loops"]])

    def test_seeded_clocks_do_not_depend_on_the_hash_seed_of_the_process(self):
        code = ("from simvltanea.authoring import play_clock as pk, play_config as pc; "
                "c = pc.validate_config({'clocking': %r})['clocking']; "
                "print([(str(x['rate']), str(x['offset'])) for x in pk.resolve_clocks(c, ['loop-1', 'loop-2', 'loop-3'], 'seed')])"
                % FREE)
        outputs = set()
        for hash_seed in ("0", "1", "12345"):
            env = {**os.environ, "PYTHONHASHSEED": hash_seed}
            done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, env=env, timeout=120,
                                  check=True)
            outputs.add(done.stdout)
        self.assertEqual(len(outputs), 1)
        clock = clocking(**FREE)
        here = [(str(x["rate"]), str(x["offset"])) for x in pk.resolve_clocks(clock, ["loop-1", "loop-2", "loop-3"], "seed")]
        self.assertEqual(outputs, {f"{here}\n"})

    def test_the_two_presets_do_what_their_descriptions_say(self):
        for n in range(2, 8):
            with self.subTest(n=n):
                state = play(pp.PRESETS["polyrhythm"], n, 20, 1)["state"]
                rates = [Fraction(x["rate"]) for x in state["loops"]]
                self.assertEqual(rates, [[Fraction(1), Fraction(3, 2), Fraction(2)][k % 3] for k in range(n)])
                self.assertEqual(pk.realignment_seconds(rates, Fraction(4)), 8)
                self.assertEqual([Fraction(x["offset"]) for x in state["loops"]], [Fraction(4 * k, n) for k in range(n)])
                phasing = play(pp.PRESETS["phasing"], n, 20, 1)["state"]
                self.assertTrue(all(x["offset"] == "0" for x in phasing["loops"]))
                self.assertTrue(all(abs(Fraction(x["rate"]) - 1) <= Fraction(1, 100) for x in phasing["loops"]))
        rates = {seed: [x["rate"] for x in play(pp.PRESETS["phasing"], 3, 20, seed)["state"]["loops"]] for seed in (1, 2)}
        self.assertNotEqual(rates[1], rates[2])


class SessionTests(unittest.TestCase):
    def test_a_clocked_session_reopens_with_the_same_clocks(self):
        for values in (SYNC, FREE):
            with self.subTest(mode=values["mode"]):
                out = play(cfg("sticky", clocking=values), 3, 30, 4)
                session = session_from_schedule(out["schedule"], out["config"], mode=None, duration_seconds=30)
                text = session_to_json(session)
                self.assertEqual(json.loads(text)["config"]["clocking"], out["config"]["clocking"])
                reopened = reopen_session(text, list(pool_of(120)))
                self.assertEqual(c.canonical_json(reopened.state), c.canonical_json(out["state"]))

    def test_a_session_written_before_clocking_existed_still_opens(self):
        out = play(cfg("sticky"), 3, 30, 4)
        session = json.loads(session_to_json(session_from_schedule(out["schedule"], out["config"], mode="sticky",
                                                                   duration_seconds=30)))
        del session["config"]["clocking"]
        self.assertEqual(parse_session(session)["config"]["clocking"]["mode"], "off")
        reopened = reopen_session(session, list(pool_of(120)))
        self.assertEqual(c.canonical_json(reopened.state), c.canonical_json(out["state"]))


class CyclePositionTests(unittest.TestCase):
    def test_positions_agree_with_the_loops_own_clocks_at_every_frame(self):
        for values in (SYNC, FREE, {"mode": "sync", "ratios": ["5/4", "2/3"], "master_rate": "3/2", "phases": "even",
                                    "cycle_seconds": "5/2"}):
            state, clock = example(values, seconds=20)
            length = pk.cycle_local(clock)
            loops = {x["id"]: x for x in state["loops"]}
            for frame in range(0, state["frames"] + 1, 7):
                for p in pk.cycle_positions(state, frame, clock):
                    local = c.local_time(loops[p["loop"]], frame, state["fps"])
                    self.assertEqual(p["local"], local)
                    self.assertEqual(p["cycle"], local // length)
                    self.assertEqual(p["phase"], (local % length) / length)
                    self.assertTrue(0 <= p["phase"] < 1)
                    self.assertEqual(p["seconds_to_boundary"] * p["rate"] + local % length, length)
                    self.assertEqual(p["ratio"], p["rate"] / Fraction(clock["master_rate"]))
                    self.assertEqual(p["clip_position"], (local % 3) / 3)            # 3 s placeholder clips
                    self.assertEqual(p["clip_seconds_left"] * p["rate"] + local % 3, 3)

    def test_a_play_state_with_events_is_described_as_it_plays(self):
        out = play(cfg("sticky", clocking=SYNC, timing={"swap_interval": 2.0}), 3, 30, 2)
        state, clock = out["state"], out["config"]["clocking"]
        for frame in (0, 100, 359, 720):
            resolved = {x["id"]: x for x in c.resolve_at(state, frame)["loops"]}
            durations = {s["id"]: Fraction(s["duration"]) for s in state["sources"]}
            for p in pk.cycle_positions(state, frame, clock):
                entry = resolved[p["loop"]]
                self.assertEqual(p["clip_position"], Fraction(entry["source_offset"]) / durations[entry["source"]])
                self.assertNotIn("source", p)                                     # no clip id is ever returned

    def test_a_held_loop_stops_its_cycle_and_has_no_next_boundary(self):
        state, clock = example(SYNC, seconds=10)
        state["events"] = [{"op": "hold", "frame": 24, "loop": "loop-2", "value": True}]
        c.validate_state(state)
        at = {p["loop"]: p for p in pk.cycle_positions(state, 120, clock)}
        self.assertTrue(at["loop-2"]["held"])
        self.assertIsNone(at["loop-2"]["seconds_to_boundary"])
        self.assertIsNone(at["loop-2"]["clip_seconds_left"])
        self.assertEqual(at["loop-2"]["local"], 1 + Fraction(3, 2))              # frozen one second in
        self.assertIn("held", pk.clock_display(state, 120, clock))

    def test_without_clocking_only_the_clip_is_described(self):
        state, _ = example(SYNC, seconds=10)
        for p in pk.cycle_positions(state, 30):
            self.assertNotIn("phase", p)
            self.assertIn("clip_position", p)
        self.assertIn("clocking off", pk.clock_display(state, 30, clocking()))


class DisplayTests(unittest.TestCase):
    def test_the_display_is_exactly_this_text(self):
        state, clock = example(SYNC, seconds=10)
        self.assertEqual(pk.clock_display(state, 60, clock, 8), "\n".join([
            "t = 2.5 s (frame 60 of 240 at 24 fps); clocking sync: master cycle 4 s, master rate 1, all loops back at "
            "their starting phases every 8 s",
            "loop    rate  ratio  cycle  position in cycle  phase  next cycle in  position in clip  clip wraps in",
            "loop-1  1     1      0      [#####...]         5/8    1.5 s          [######..] 0.83   0.5 s",
            "loop-2  3/2   3/2    1      [#.......]         3/16   2.167 s        [####....] 0.58   0.833 s",
            "loop-3  2     2      1      [######..]         3/4    0.5 s          [##......] 0.33   1 s",
        ]))

    def test_the_same_inputs_give_the_same_text_and_the_width_is_bounded(self):
        state, clock = example(FREE, seed=3, seconds=30)
        self.assertEqual(pk.clock_display(state, 500, clock), pk.clock_display(copy.deepcopy(state), 500, dict(clock)))
        for width in (3, 81, "8", 8.0):
            with self.subTest(width=width), self.assertRaises(pc.PlayError):
                pk.clock_display(state, 0, clock, width)
        for line in pk.clock_display(state, 500, clock, 40).splitlines()[2:]:
            self.assertEqual(len(re.findall(r"\[[#.]{40}\]", line)), 2, line)

    def test_decimals_bars_and_long_intervals_are_written_exactly(self):
        self.assertEqual([pk.decimal(Fraction(x)) for x in ("0", "1/2", "2/3", "1/3", "-1/3", "1/2000", "-1/3000", "7")],
                         ["0", "0.5", "0.667", "0.333", "-0.333", "0.001", "0", "7"])
        self.assertEqual(pk.bar(Fraction(0), 4), "[....]")
        self.assertEqual(pk.bar(Fraction(999, 1000), 4), "[###.]")
        self.assertEqual(pk.bar(None, 3), "[   ]")
        self.assertEqual(pk.duration_text(Fraction(400000)), "400000 s, about 4.6 days")
        self.assertEqual(pk.duration_text(Fraction(7200)), "7200 s, about 2 h")
        self.assertEqual(pk.duration_text(Fraction(5, 2)), "2.5 s")


if __name__ == "__main__":
    unittest.main()
