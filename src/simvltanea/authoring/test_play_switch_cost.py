"""Clip switches cost what the loops need, not what the library holds (issue #180).

The engine used to copy every eligible clip into a fresh candidate list at each change (and, for a round of
tags, every clip sharing the tag at each event). It now returns a view that skips only the clips on screen
or cooling down. These tests prove the view is the same sequence as the copied list, that every play mode
gives byte-identical states with either, and that the duration fast path in ``media_problem`` accepts and
refuses exactly what the exact test does.
"""
from __future__ import annotations

import hashlib
import math
import random
import struct
import unittest
from decimal import Decimal, InvalidOperation
from fractions import Fraction
from unittest import mock

from simvltanea.authoring import play_engine as pe
from simvltanea.authoring import play_order, play_pool
from simvltanea.authoring.composition import canonical_json
from simvltanea.authoring.gravity_affinity import build_affinity_model
from simvltanea.authoring.play_config import validate_config
from simvltanea.authoring.play_presets import PRESETS
from simvltanea.authoring.test_gravity_pool import make_pool


def _copied_available(self, items, frame):
    """The engine's earlier candidate rule, written out as list copies (the reference)."""
    busy = set(self.current.values())
    free = [c for c in items if c not in busy]
    cool = [c for c in free if self._cooled(c, frame)]
    return cool or free


def _digest(out) -> str:
    return hashlib.sha256(canonical_json(out["state"]).encode()).hexdigest()


def _engine(size: int, cooldown: float, max_candidates: int = 400) -> pe.Engine:
    pool = make_pool(size)
    eligible, _ = play_pool.eligible_pool(pool, validate_config({})["exclusion"])
    ids = sorted(str(r["id"]) for r in eligible)
    cfg = validate_config({"timing": {"cooldown": cooldown}, "limits": {"max_candidates": max_candidates}})
    loops = [f"L{i}" for i in range(4)]
    adjacency = {(a, b): 500 for a in loops for b in loops if a != b}
    return pe.Engine(build_affinity_model(eligible), ids, ids, loops, adjacency, cfg, 24 * 60, 24, 1)


class WithoutViewTests(unittest.TestCase):
    def test_large_library_with_few_skips_does_not_build_a_positions_copy(self):
        view = pe._Without([f"c{i}" for i in range(100_000)], [2, 10, 99])
        self.assertIsNone(view.positions)

    def test_each_lookup_costs_at_most_the_square_root_of_the_library(self):
        """Many cooling clips cannot make every candidate pick rescan them (Codex on #202)."""
        class Counted(list):
            scanned = 0

            def __iter__(self):
                for value in super().__iter__():
                    Counted.scanned += 1
                    yield value

        # The finding's case: 3,000 eligible clips with 1,000 cooling. The view translates once instead.
        heavy = pe._Without([f"c{i}" for i in range(3000)], list(range(0, 3000, 3)))
        self.assertIsNotNone(heavy.positions)
        rng = random.Random(202)
        for _ in range(200):
            size = rng.randint(1, 5000)
            skip = Counted(sorted(rng.sample(range(size), rng.randint(0, min(size, 200)))))
            view = pe._Without([f"c{i}" for i in range(size)], skip)
            bound = math.isqrt(size) + 1
            for k in rng.sample(range(len(view)), min(len(view), 20)):
                Counted.scanned = 0
                view[k]
                self.assertLessEqual(Counted.scanned, bound, (size, len(skip), k))

    def test_the_view_is_the_list_without_the_skipped_positions(self):
        rng = random.Random(180)
        for _ in range(300):
            items = [f"c{i}" for i in range(rng.randint(0, 60))]
            skip = sorted(rng.sample(range(len(items)), rng.randint(0, len(items))))
            view = pe._Without(items, skip)
            expected = [c for i, c in enumerate(items) if i not in set(skip)]
            self.assertEqual(len(view), len(expected))
            self.assertEqual(list(view), expected)
            self.assertEqual([view[k] for k in range(len(view))], expected)
            for bad in (-1, len(expected)):
                with self.assertRaises(IndexError):
                    view[bad]


class AvailableTests(unittest.TestCase):
    def test_available_equals_the_copied_lists_through_a_run_of_changes(self):
        for cooldown, limit in ((0.0, 400), (3.0, 400), (3.0, 10), (40.0, 10), (40.0, 400)):
            with self.subTest(cooldown=cooldown, max_candidates=limit):
                engine = _engine(160, cooldown, limit)
                rng = random.Random(int(cooldown) * 1000 + limit)
                for loop in engine.loop_ids:
                    engine.show(loop, engine.eligible[rng.randrange(len(engine.eligible))], 0)
                frame = 0
                for _ in range(300):
                    frame += rng.randint(0, 30)
                    got = engine.free(frame)
                    want = _copied_available(engine, engine.eligible, frame)
                    self.assertEqual(list(got), want)
                    self.assertEqual(len(got), len(want))
                    if len(want) > limit:
                        self.assertIsInstance(got, pe._Without)   # no copy of the library
                    else:
                        self.assertIsInstance(got, list)
                    loop = engine.loop_ids[rng.randrange(len(engine.loop_ids))]
                    engine.show(loop, want[rng.randrange(len(want))], frame)

    def test_departures_out_of_frame_order_fall_back_to_the_full_scan(self):
        engine = _engine(80, 5.0)
        a, b, c, d = engine.loop_ids
        for loop, clip in zip(engine.loop_ids, engine.eligible):
            engine.show(loop, clip, 0)
        engine.show(a, engine.eligible[10], 200)
        engine.show(b, engine.eligible[11], 100)       # earlier than the previous departure
        self.assertFalse(engine.departures_ordered)
        for frame in (200, 203, 210, 400):
            self.assertEqual(list(engine.free(frame)), _copied_available(engine, engine.eligible, frame))

    def test_the_cost_of_a_change_does_not_follow_the_library_size(self):
        engine = _engine(3000, 3.0)
        for loop, clip in zip(engine.loop_ids, engine.eligible):
            engine.show(loop, clip, 0)
        view = engine.free(10)
        self.assertIsInstance(view, pe._Without)
        self.assertIs(view.items, engine.eligible)       # the eligible list itself, not a copy
        self.assertLessEqual(len(view.skip), len(engine.loop_ids) * 2)


class EveryModeIsUnchangedTests(unittest.TestCase):
    """Every preset (and the shapes no preset uses) gives the same bytes with the view as with the copied lists."""

    VARIANTS = ({}, {"timing": {"cooldown": 12.0, "hold_min": 1.0, "hold_max": 3.0}},
                {"limits": {"max_candidates": 40}}, {"path": {"shape": "playlist"}}, {"path": {"shape": "follow"}})

    def test_states_are_byte_identical_to_the_reference(self):
        pool = make_pool(700)
        for name, preset in sorted(PRESETS.items()):
            for variant in self.VARIANTS:
                config = {**preset, **{k: {**preset[k], **v} for k, v in variant.items()}}
                with self.subTest(mode=name, variant=variant):
                    try:
                        new = _digest(pe.schedule_play(pool, 4, config, 30, 24, 3))
                    except pe.PlayError as exc:
                        new = f"refused: {exc}"
                    with mock.patch.object(pe.Engine, "available", _copied_available):
                        try:
                            old = _digest(pe.schedule_play(pool, 4, config, 30, 24, 3))
                        except pe.PlayError as exc:
                            old = f"refused: {exc}"
                    self.assertEqual(new, old)


def _exact_duration_problem(duration) -> bool:
    """The exact duration test of ``media_problem`` alone: True when the duration is refused."""
    try:
        if isinstance(duration, bool) or not isinstance(duration, (int, float, str)):
            return True
        text = str(duration)
        rough = Decimal(text)
        if not rough.is_finite() or not Decimal("0.04") <= rough <= play_pool.MAX_DURATION:
            return True
        seconds = Fraction(text)
        return not (play_pool.MIN_CLIP_SECONDS * (1 - play_pool.MIN_CLIP_TOLERANCE) <= seconds
                    <= play_pool.MAX_DURATION)
    except (ValueError, ZeroDivisionError, OverflowError, InvalidOperation):
        return True


class OrderSortKeyTests(unittest.TestCase):
    def test_sorting_on_the_fast_key_gives_the_order_the_fractions_give(self):
        rng = random.Random(2180)
        values = [Fraction(rng.random()) for _ in range(2000)] + [Fraction(rng.randrange(-5, 5)) for _ in range(200)]
        values += [Fraction(rng.randrange(1, 999), rng.randrange(1, 999)) for _ in range(400)]
        values += [Fraction("1e400"), Fraction(-10) ** 400, Fraction(0), Fraction(1, 3), 7, None]
        values += values[:300]                           # ties, broken by id
        for sign in (1, -1):
            exact = [(v if v is not None else 0, f"c{i:05d}") for i, v in enumerate(values)]
            fast = [(play_order._fast_key(v) if v is not None else 0, f"c{i:05d}") for i, v in enumerate(values)]
            self.assertEqual([c for _, c in sorted(exact, key=lambda kv: (sign * kv[0], kv[1]))],
                             [c for _, c in sorted(fast, key=lambda kv: (sign * kv[0], kv[1]))])
        self.assertEqual(play_order._fast_key(Fraction(1, 3)), Fraction(1, 3))   # kept when no float holds it
        self.assertIsInstance(play_order._fast_key(Fraction(0.25)), float)


class DurationFastPathTests(unittest.TestCase):
    def test_the_fast_path_agrees_with_the_exact_test(self):
        rng = random.Random(1180)
        edge = [0.05, math.nextafter(0.05, 0), 0.04, 0.0416, 1 / 24, 1e6, math.nextafter(1e6, 2e6), 1e6 - 1e-9,
                math.nan, math.inf, -math.inf, -0.0, 0.0, 0, 1, -1, 10 ** 6, 10 ** 6 + 1, True, False, "2.5", "nan",
                "1e999999999", None, [], 2 ** 70]
        values = edge + [rng.uniform(0, 2e6) for _ in range(4000)] + [rng.uniform(0.03, 0.07) for _ in range(4000)]
        values += [rng.randrange(-5, 2 * 10 ** 6) for _ in range(2000)]
        values += [struct.unpack("<d", rng.getrandbits(64).to_bytes(8, "little"))[0] for _ in range(4000)]
        sha = "0" * 64
        for value in values:
            got = play_pool.media_problem({"sha256": sha, "duration": value}) == "media_duration"
            self.assertEqual(got, _exact_duration_problem(value), repr(value))

    def test_a_missing_duration_is_still_refused(self):
        self.assertEqual(play_pool.media_problem({"sha256": "0" * 64}), "media_duration")


if __name__ == "__main__":
    unittest.main()
