#!/usr/bin/env python3
"""Worked examples of every play mode on the fixture clips: which clips are chosen, and why, step by step.

Each example runs the real scheduler (``schedule_play``) on the synthetic fixture pool of the play-mode tests
(``test_gravity_pool.make_pool``: invented records, no media, no capture metadata beyond an invented
``captured_at``), with a fixed loop count, duration and seed. While it runs, a tracing subclass of the engine
records, at every placement, the candidates the path offered, the odds the engine gave each one (the same
integer softmax ``play_rng.weighted_pick`` draws from) and the clip it showed. Tracing only observes: the traced
run produces a state byte-identical to an untraced one, and ``test_play_examples_doc.py`` checks that.

The examples appear in docs/architecture/PLAY_MODES.md between the ``worked-examples`` markers; ``play_docs``
regenerates and checks that block, so the page cannot drift from the code.

Run:  python3 -m tools.media.play_examples                 (every example, as on the page)
      python3 -m tools.media.play_examples --mode rainbow  (one example)
      python3 -m tools.media.play_examples --list          (the example names)
"""

from __future__ import annotations

import argparse
import contextlib
import sys
from dataclasses import dataclass, field
from typing import Any, Iterator

from simvltanea.authoring import (gravity_affinity, play_config, play_engine, play_paths, play_pool, play_presets,
                                  play_rng, test_gravity_pool)

# Imported through the authoring package (feature boundary rule), then named as the engine names them.
CURSOR_SHAPES, validate_config = play_config.CURSOR_SHAPES, play_config.validate_config
PRESET_TABLE, PRESETS = play_presets.PRESET_TABLE, play_presets.PRESETS
MANTISSA, draw64, sample_indices = play_rng.MANTISSA, play_rng.draw64, play_rng.sample_indices
advance, round_half_up_div = play_paths.advance, gravity_affinity.round_half_up_div
make_pool, eligible_pool = test_gravity_pool.make_pool, play_pool.eligible_pool

POOL_SIZE = 20      # the first twenty records of the synthetic fixture pool
LOOPS = 3
SECONDS = 20
SEED = 7
FPS = 24
SHOWN_CANDIDATES = 5    # candidates listed by name in a step; the rest are summarised

_PLAIN = {"novelty": 0.0, "recency": 0.0, "cooldown": 0.0}
_CHRONO = {"order": {"axis": "captured_at"}, "relation": {"strength": 0.0}, "timing": _PLAIN}

# Path shapes that no preset uses, shown with the smallest configuration that selects them. Each entry is
# (description, the overrides of the starting values, the same overrides as play_state --set flags).
SHAPE_EXAMPLES: dict[str, tuple[str, dict[str, Any], tuple[str, ...]]] = {
    "playlist": ("A shuffled deck dealt to the loops: every clip is shown once before any clip repeats.",
                 {"path": {"shape": "playlist"}, "relation": {"strength": 0.0}},
                 ("path.shape=playlist", "relation.strength=0")),
    "follow": ("Each loop walks from its own current clip to a related one (gravity to its own thread only).",
               {"path": {"shape": "follow"}},
               ("path.shape=follow",)),
    "pingpong": ("Sweep the capture-time order end to end and back (four places per change, so the example reaches an end).",
                 {**_CHRONO, "path": {"shape": "pingpong", "step": 4}},
                 ("order.axis=captured_at", "path.shape=pingpong", "path.step=4", "relation.strength=0", "timing.novelty=0",
                  "timing.recency=0", "timing.cooldown=0")),
    "diverge": ("Start in the middle of the capture-time order and move out toward both ends.",
                {**_CHRONO, "path": {"shape": "diverge"}},
                ("order.axis=captured_at", "path.shape=diverge", "relation.strength=0", "timing.novelty=0",
                 "timing.recency=0", "timing.cooldown=0")),
}


def fixture() -> list[dict[str, Any]]:
    """The fixture clips: the first ``POOL_SIZE`` synthetic records (invented data, nothing private)."""
    return make_pool(POOL_SIZE)


def example_names() -> list[str]:
    return [*PRESETS, *SHAPE_EXAMPLES]


def example_config(name: str) -> dict[str, Any]:
    if name in PRESETS:
        return validate_config({}, PRESETS[name])
    if name in SHAPE_EXAMPLES:
        return validate_config(SHAPE_EXAMPLES[name][1])
    raise KeyError(f"unknown example {name!r}; choose from {example_names()}")


def odds_per_mille(n16: list[int]) -> list[int]:
    """The chance, in thousandths, that ``weighted_pick`` returns each item: the same integer weights it uses."""
    top = max(n16)
    weights = []
    for n in n16:
        q, r = divmod(n - top, 16)
        weights.append(MANTISSA[r] >> (-q) if -q <= 62 else 0)
    total = sum(weights)
    return [round_half_up_div(1000 * w, total) for w in weights]


@dataclass
class Step:
    """One placement of a clip on a loop, as the engine made it."""
    frame: int
    loop: str
    clip: str
    candidates: list[str]                  # what the path offered, in the order the engine scored them
    odds: list[int]                        # per mille, same order (a single candidate is 1000)
    scored: bool                           # False: every candidate had the same odds (no relation pull)
    n16: list[int]                         # the integer logits the engine drew with (1/16 bit), same order
    note: dict[str, Any] = field(default_factory=dict)


class TracingEngine(play_engine.Engine):
    """The engine, unchanged, plus a record of every placement. It overrides only to observe."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.steps: list[Step] = []
        self._pick: dict[str, Any] | None = None
        self._walk_from: dict[str, Any] | None = None
        self._free_info: dict[str, Any] | None = None
        self._deal_info: dict[str, Any] | None = None

    def pick_among(self, loop: str, frame: int, step: Any, cands: list[str]) -> str:
        offered = list(cands)
        if len(offered) > self.max_cands:
            idx = sample_indices(draw64(self.seed, "cand", loop, step), len(offered), self.max_cands)
            offered = [offered[i] for i in idx]
        chosen = super().pick_among(loop, frame, step, cands)
        if len(offered) == 1:
            n16, odds, scored = [0], [1000], False
        else:
            n16 = [self.score_n16(loop, c, frame) for c in offered] if self.relation_active else [0] * len(offered)
            odds, scored = odds_per_mille(n16), len(set(n16)) > 1
        self._pick = {"loop": loop, "frame": frame, "cands": offered, "odds": odds, "scored": scored,
                      "n16": n16, "chosen": chosen}
        return chosen

    def free(self, frame: int) -> list[str]:
        out = super().free(frame)
        busy = set(self.current.values())
        not_busy = [c for c in self.eligible if c not in busy]
        cooling = [c for c in not_busy if not self._cooled(c, frame)]
        self._free_info = {"on_screen": len(busy), "cooling": len(cooling), "relaxed": bool(cooling) and len(out) == len(not_busy)}
        return out

    def _walk(self, loop: str, frame: int, step: Any, initial: bool = False) -> str | None:
        before = self.walkers[loop]
        busy = set(self.current.values())
        cooling = {c for c in self.seq if c not in busy and not self._cooled(c, frame)}
        clip = super()._walk(loop, frame, step, initial)
        after = self.walkers[loop]
        own = self.current.get(loop)
        self._walk_from = {"loop": loop, "walker": before, "own": own, "from": None if initial else before.pos,
                           "dir": before.dir, "to": after.pos, "to_dir": after.dir, "lo": after.lo, "hi": after.hi,
                           "edge": after.edge, "busy": busy, "cooling": cooling, "initial": initial}
        return clip

    def _deal(self, loop: str, frame: int, step: Any) -> str | None:
        dealt = self.decks_dealt
        clip = super()._deal(loop, frame, step)
        self._deal_info = {"deck": self.decks_dealt, "new_deck": self.decks_dealt != dealt, "left": len(self.deck)}
        return clip

    def show(self, loop: str, clip: str, frame: int) -> None:
        pick = self._pick
        if pick and pick["loop"] == loop and pick["frame"] == frame and pick["chosen"] == clip:
            cands, odds, scored, n16 = pick["cands"], pick["odds"], pick["scored"], pick["n16"]
        else:
            cands, odds, scored, n16 = [clip], [1000], False, [0]
        note: dict[str, Any] = {}
        if self._walk_from and self._walk_from["loop"] == loop:
            note["walk"] = self._walk_from
        if self._free_info is not None:
            note["free"] = self._free_info
        if self._deal_info is not None:
            note["deal"] = self._deal_info
        note["screen"] = {other: shown for other, shown in self.current.items() if other != loop}
        super().show(loop, clip, frame)
        self.steps.append(Step(frame, loop, clip, cands, odds, scored, n16, note))
        self._pick = self._walk_from = self._free_info = self._deal_info = None


@contextlib.contextmanager
def _tracing() -> Iterator[list[TracingEngine]]:
    made: list[TracingEngine] = []

    class Recorder(TracingEngine):
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            super().__init__(*args, **kwargs)
            made.append(self)

    original = play_engine.Engine
    play_engine.Engine = Recorder            # build_schedule looks the class up at call time
    try:
        yield made
    finally:
        play_engine.Engine = original


def run(name: str, trace: bool = True) -> dict[str, Any]:
    """The scheduler's result for one example; with ``trace`` it also carries ``steps`` (a list of ``Step``)."""
    config = example_config(name)
    if not trace:
        return play_engine.schedule_play(fixture(), LOOPS, config, SECONDS, FPS, SEED)
    with _tracing() as made:
        out = play_engine.schedule_play(fixture(), LOOPS, config, SECONDS, FPS, SEED)
    out["steps"] = made[0].steps
    return out


# ------------------------------------------------------------------------------------------- rendering

def _seconds(frame: int) -> str:
    return f"{frame / FPS:.2f}".rstrip("0").rstrip(".")


def _pct(per_mille: int) -> str:
    if per_mille >= 995:                  # only ever beside other candidates, whose chances are not zero
        return ">99%"
    if per_mille < 5:
        return "<1%"
    return f"{round_half_up_div(per_mille, 10)}%"


def _value(record: dict[str, Any], axis: str) -> str:
    if axis == "captured_at":
        return str(record.get("captured_at") or "none")[:10]
    if axis in ("shot", "environment", "motion_level", "time_of_day"):
        return str((record.get("analysis") or {}).get(axis) or "none")
    value = (record.get("features") or {}).get(axis)
    return "none" if value is None else f"{value:.3f}"


def _short(clip: str) -> str:
    return clip.removeprefix("clip-").lstrip("0").rjust(2, "0")


def _loop_number(loop: str) -> int:
    return int(loop.rsplit("-", 1)[1])


def fixture_block() -> str:
    """The fixture clips as a table: the values the example orders and relations read."""
    pool = fixture()
    _, excluded = eligible_pool(pool, PRESETS["sticky"]["exclusion"])
    lines = ["| Clip | Captured | Luma | Motion | Hue | Shot | Environment | Eligible |",
             "| --- | --- | --- | --- | --- | --- | --- | --- |"]
    for record in pool:
        cid = record["id"]
        status = (f"no ({excluded[cid]})" if cid in excluded
                  else "yes, untagged" if record["analysis"] is None else "yes")
        lines.append(f"| {_short(cid)} | {_value(record, 'captured_at')} | {_value(record, 'luma')} | "
                     f"{_value(record, 'motion')} | {_value(record, 'hue')} | {_value(record, 'shot')} | "
                     f"{_value(record, 'environment')} | {status} |")
    return "\n".join(lines)


def merged_candidates(step: Step) -> list[tuple[str, int, int]]:
    """(clip, odds per mille, times offered), one entry per distinct clip, in the order first offered.

    A window that runs into an edge of the order can offer the same clip twice (once on the way out, once on the way
    back); the engine draws over the list as offered, so such a clip's chances add up.
    """
    merged: dict[str, list[int]] = {}
    for clip, odds in zip(step.candidates, step.odds):
        entry = merged.setdefault(clip, [0, 0])
        entry[0] += odds
        entry[1] += 1
    return [(clip, odds, times) for clip, (odds, times) in merged.items()]


def _candidates(step: Step, rank: dict[str, int] | None) -> str:
    def label(clip: str, times: int = 1) -> str:
        text = f"{_short(clip)} (r{rank[clip]})" if rank is not None and clip in rank else _short(clip)
        return text + (" offered twice" if times == 2 else f" offered {times} times" if times > 2 else "")
    entries = merged_candidates(step)
    if len(entries) == 1:
        clip, _, times = entries[0]
        return f"{label(clip, times)}, the only candidate"
    if not step.scored and len(entries) == len(step.candidates):
        return f"{len(entries)} clips, {_pct(entries[0][1])} each"
    ranked = sorted(entries, key=lambda e: (-e[1], e[0]))
    shown = ", ".join(f"{label(c, t)} {_pct(o)}" for c, o, t in ranked[:SHOWN_CANDIDATES])
    rest = ranked[SHOWN_CANDIDATES:]
    if rest:
        word = "other" if len(rest) == 1 else "others"
        shown += f", {len(rest)} {word} {_pct(sum(o for _, o, _ in rest))} together"
    return shown


def _start_reason(cfg: dict[str, Any], walk: dict[str, Any], loop: str, size: int) -> str:
    path = cfg["path"]
    shape, k = path["shape"], _loop_number(loop) - 1
    if shape in ("sequential", "pingpong"):
        if path["spread"] == "even":
            how = f"loop {k + 1} starts {k} × {size} ÷ {LOOPS} places in, rounded down (`path.spread` = `even`)"
        else:
            how = f"loop {k + 1} starts {k} place{'' if k == 1 else 's'} in (`path.spread` = `together`)"
        if path["direction"] == "backward":
            how += ", counted from the top end"
        return how
    end = "low" if walk["lo"] == 0 else "high"
    if shape == "converge":
        return f"loop {k + 1} takes the {end} end (zone r{walk['lo']} to r{walk['hi']}; `path.groups` = `{path['groups']}`)"
    return f"loop {k + 1} starts beside the middle and heads for the {end} end (zone r{walk['lo']} to r{walk['hi']})"


def walk_landings(walk: dict[str, Any], stride: int, size: int) -> tuple[list[int], bool]:
    """The places the cursor landed on, in order, from its previous place to the one it showed, and whether it met
    an edge of its zone on the way. The same ``advance`` the engine uses; the last landing is the shown place."""
    probe, landings, turned = walk["walker"], [], False
    for _ in range(2 * size + 2):
        moved = advance(probe, stride)
        turned = turned or moved.dir != probe.dir or abs(moved.pos - probe.pos) != stride
        probe = moved
        if probe.halted:
            break
        landings.append(probe.pos)
        if probe.pos == walk["to"] and probe.dir == walk["to_dir"]:
            break
    return landings, turned


def _skipped(walk: dict[str, Any], rank: dict[str, int], landings: list[int], offered: set[str]) -> list[str]:
    """Landings passed over because a loop showed the clip there or it was cooling down."""
    by_rank = {r: c for c, r in rank.items()}
    out = []
    for pos in landings[:-1]:
        clip = by_rank[pos]
        if clip in offered:
            continue
        if clip == walk["own"]:
            out.append(f"r{pos} ({_short(clip)}, already on this loop)")
        elif clip in walk["busy"]:
            out.append(f"r{pos} ({_short(clip)}, on screen)")
        elif clip in walk["cooling"]:
            out.append(f"r{pos} ({_short(clip)}, cooling down)")
    return out


_EDGE_WORDS = {"wrap": "wraps round to the other end", "bounce": "turns round at the end",
               "restart": "jumps back to its start", "halt": "stops", "freeze": "stops every loop"}


def _walk_why(step: Step, cfg: dict[str, Any], rank: dict[str, int], size: int) -> str:
    path, walk = cfg["path"], step.note["walk"]
    if walk["initial"]:
        return f"Start at r{walk['to']}: {_start_reason(cfg, walk, step.loop, size)}."
    landings, turned = walk_landings(walk, path["step"], size)
    text = f"From r{walk['from']} to r{walk['to']}"
    if path["step"] > 1:
        text += f", {path['step']} places at a time (`path.step` = {path['step']})"
    if turned:
        text += f"; the cursor {_EDGE_WORDS[walk['edge']]} of its zone (r{walk['lo']} to r{walk['hi']})"
    passed = _skipped(walk, rank, landings, set(step.candidates))
    if passed:
        text += "; passed " + ", ".join(passed) + ", which it may not show"
    if path["window"] and len(step.candidates) > 1:
        text += (f"; `path.window` = {path['window']}, so the next {len(step.candidates)} free places are offered"
                 + (" and weighed by relation to the clips on screen" if step.scored else ", evenly"))
    return text + "."


def _round_why(step: Step, cfg: dict[str, Any], tags: dict[str, Any]) -> str:
    path, timing = cfg["path"], cfg["timing"]
    hold = max(1, int((timing["hold_min"] * FPS + 0.5) // 1))
    delay = path["delay_beats"] * max(1, int((path["beat_seconds"] * FPS + 0.5) // 1))
    pre = -(-(LOOPS - 1) * delay // hold)
    k = _loop_number(step.loop) - 1
    index = (step.frame - k * delay) // hold + pre
    if k == 0:
        lead = "Loop 1 sings the voice"
    elif step.frame >= k * delay:
        lead = f"{k * delay / FPS:g} s behind loop 1, which reached this step at {_seconds(step.frame - k * delay)} s"
    else:
        lead = f"{k * delay / FPS:g} s behind loop 1 (the canon is already under way at 0 s)"
    if path["voice"] == "clips":
        return f"{lead}: voice step {index} is this very clip."
    tag = path["tag"]
    value = tags.get(step.clip, {}).get(tag, "none")
    pool = "the only free clip" if len(merged_candidates(step)) == 1 else "drawn among the free clips"
    return (f"{lead}: voice step {index} is {tag} `{value}`; {pool} of that {tag}"
            + (", weighed by relation to the clips on screen." if step.scored else "."))


def _free_why(step: Step, cfg: dict[str, Any]) -> str:
    rel, shape = cfg["relation"], cfg["path"]["shape"]
    free = step.note.get("free") or {}
    left_out = []
    if free.get("on_screen"):
        left_out.append(f"{free['on_screen']} on screen")
    if free.get("cooling") and not free.get("relaxed"):
        left_out.append(f"{free['cooling']} cooling down")
    pool = "the free clips" + (" (" + " and ".join(left_out) + " left out)" if left_out else "")
    if free.get("relaxed"):
        pool += "; every clip off screen is cooling down, so the cooldown is relaxed rather than inventing filler"
    if not step.scored:
        if step.frame == 0 and not step.note["screen"] and rel["strength"] != 0:
            return f"First loop placed (the placement order is seeded): nothing is on screen to relate to, so a uniform draw over {pool}."
        return f"Uniform draw over {pool}."
    if shape == "follow":
        return f"Draw over {pool}, weighed by relation to this loop's own clip (`relation.strength` = {rel['strength']:g})."
    pull = "attracted to" if rel["strength"] > 0 else "repelled by"
    contrast = [name for name, weight in rel["weights"].items() if weight < 0]
    against = (f", contrasting {' and '.join(f'`{name}`' for name in contrast)} (a negative weight)"
               if contrast else "")
    return f"Draw over {pool}, {pull} the clips on screen (`relation.strength` = {rel['strength']:g}){against}."


def _deal_why(step: Step) -> str:
    deal = step.note.get("deal") or {}
    entries = merged_candidates(step)
    text = "The next card of the deck" if len(entries) == 1 else f"One of the next {len(entries)} cards"
    if deal.get("new_deck"):
        text += f" (deck {deal['deck']} is shuffled now, from the seed)"
    left = deal.get("left", 0)
    return text + f"; {left} card{'s' if left != 1 else ''} left before the next shuffle."


def why(step: Step, cfg: dict[str, Any], rank: dict[str, int] | None, size: int, tags: dict[str, Any]) -> str:
    """The reason for one placement, in words, from what the engine recorded."""
    shape = cfg["path"]["shape"]
    if shape == "round":
        return _round_why(step, cfg, tags)
    if shape in CURSOR_SHAPES:
        return _walk_why(step, cfg, rank or {}, size)
    if shape == "playlist":
        return _deal_why(step)
    return _free_why(step, cfg)


def usable_tag_values(out: dict[str, Any], tag: str) -> tuple[list[str], list[str]]:
    """For a round of tags: (values shared by at least N + 1 eligible clips, the other values); the engine's rule."""
    counts: dict[str, int] = {}
    for record in fixture():
        if record["id"] in out["order"]:
            value = (record.get("analysis") or {}).get(tag)
            if value:
                counts[value] = counts.get(value, 0) + 1
    usable = [f"`{v}` ({n} clips)" for v, n in sorted(counts.items()) if n >= LOOPS + 1]
    other = [f"`{v}` ({n})" for v, n in sorted(counts.items()) if n < LOOPS + 1]
    return usable, other


def sequences(out: dict[str, Any]) -> dict[str, list[str]]:
    """Per loop, the clips shown in order: the initial clip, then every change."""
    sched = out["schedule"]
    seqs = {loop: [sched.initial[loop]] for loop in sched.loop_ids}
    for change in sched.changes:
        if change["op"] == "show":
            seqs[change["loop"]].append(change["clip"])
    return seqs


def example_block(name: str) -> str:
    out = run(name)
    cfg = out["config"]
    path = cfg["path"]
    shape = path["shape"]
    pool = {r["id"]: r for r in fixture()}
    tags = {cid: (r["analysis"] or {}) for cid, r in pool.items()}
    walks = shape in CURSOR_SHAPES or (shape == "round" and path["voice"] == "clips")
    rank = {clip: i for i, clip in enumerate(out["order"])} if walks else None
    if name in PRESETS:
        heading, description, flags = f"### Preset `{name}`", PRESET_TABLE[name]["description"], f"--mode {name}"
    else:
        description, _, sets = SHAPE_EXAMPLES[name]
        heading = f"### Shape `{name}` (no preset uses it)"
        flags = "--mode sticky " + " ".join(f"--set {s}" for s in sets)
    lines = [heading, "", description, "",
             f"Reproduce: `python3 -m tools.media.play_examples --mode {name}`. The same configuration on your own "
             f"clips: `python3 -m tools.media.play_state --root ROOT {flags} --n {LOOPS} --duration {SECONDS} "
             f"--seed {SEED}`.", ""]
    if walks:
        axis = cfg["order"]["axis"]
        order = ", ".join(f"r{i} {_short(c)} ({_value(pool[c], axis)})" for i, c in enumerate(out["order"]))
        text = f"Order by `{axis}`, {cfg['order']['direction']}: {order}."
        dropped = [_short(r["id"]) for r in fixture() if r["id"] not in out["order"] and r["id"] not in out["excluded"]]
        if dropped:
            text += (f" {', '.join(dropped)} {'has' if len(dropped) == 1 else 'have'} no value on the axis and "
                     f"{'is' if len(dropped) == 1 else 'are'} left out (`order.missing` = `{cfg['order']['missing']}`).")
        lines += [text, ""]
    if shape == "round" and path["voice"] == "tags":
        usable, other = usable_tag_values(out, path["tag"])
        lines += [f"A {path['tag']} value can carry the voice only when at least {LOOPS + 1} eligible clips share it "
                  f"(one per loop and one to change to): {', '.join(usable)}"
                  + (f"; too few: {', '.join(other)}" if other else "") + ".", ""]
    lines += ["| t (s) | Loop | Candidates and odds | Shown | Why |", "| --- | --- | --- | --- | --- |"]
    for step in out["steps"]:
        shown = f"**{_short(step.clip)}**" + (f" (r{rank[step.clip]})" if rank is not None else "")
        lines.append(f"| {_seconds(step.frame)} | {_loop_number(step.loop)} | {_candidates(step, rank)} | {shown} | "
                     f"{why(step, cfg, rank, len(out['order']), tags)} |")
    seqs = sequences(out)
    lines += ["", "Each loop in turn: " + "; ".join(
        f"loop {_loop_number(loop)} " + " → ".join(_short(c) for c in seq) for loop, seq in seqs.items()) + "."]
    return "\n".join(lines)


def examples_block() -> str:
    intro = (f"Fixture: the first {POOL_SIZE} records of the synthetic pool, {LOOPS} loops, {SECONDS} s at {FPS} fps, "
             f"seed {SEED}. Clips are named by number (07 is `clip-007`); rN is a clip's rank, counted from 0, in "
             "the order the path walks. The odds are the engine's own: the chance its integer softmax gave each "
             "candidate at that moment, rounded.")
    parts = [intro, "", fixture_block()]
    for name in example_names():
        parts += ["", example_block(name)]
    return "\n".join(parts)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--mode", help="print one example (a preset name or a shape example)")
    parser.add_argument("--list", action="store_true", help="list the example names")
    args = parser.parse_args(argv)
    if args.list:
        print("\n".join(example_names()))
        return 0
    if args.mode:
        if args.mode not in example_names():
            print(f"unknown example {args.mode!r}; choose from {', '.join(example_names())}", file=sys.stderr)
            return 2
        print(example_block(args.mode))
        return 0
    print(examples_block())
    return 0


if __name__ == "__main__":
    sys.exit(main())
