"""Clocking: the relationship between the loops' clocks, as an explicit and composable control.

Every loop of a composition state has its own clock, ``local = offset + (frame / fps) * rate``
(``composition.local_time``). The ``clocking`` section of a play configuration sets those clocks from a few
musical quantities instead of leaving them to the layout:

    mode           off   every loop keeps its layout's clock; nothing here runs and the state is unchanged
                   free  rate = master_rate * ratio * (1 + drift): independent clocks that may drift apart
                   sync  rate = master_rate * ratio exactly (drift must be 0): locked clocks
    master_rate    the rate of a loop whose ratio is 1
    cycle_seconds  the master cycle C, in seconds of wall time
    ratios         per loop, how many cycles it completes per master cycle (a list read in panel order, repeated)
    phases         per loop, where in its cycle it starts (0 <= phase < 1), or ``even`` (k/n) or ``seeded``
    drift          per loop, free only, a small signed rate deviation (|drift| <= 1/50), or ``seeded``
    drift_max      the bound of a seeded drift

A loop's cycle is ``C * master_rate`` seconds of its own local clock (``cycle_local``). A loop running at
``master_rate * ratio`` covers that in ``C / ratio`` seconds of wall time, so it completes ``ratio`` cycles per
master cycle, and its phase moves its clock ``phase * cycle_local`` seconds ahead (the state's loop ``offset``).
The cycle is a clock cycle, not the selection period: a play state switches clips through events, and its loops'
``period`` stays larger than the whole run.

Everything is exact: settings are rationals with denominators of at most 1000, seeded values are SHA-256
counter draws (``play_rng.draw64``), and the rates and offsets are written as rational strings. Only a drifting
free clock whose exact rate needs a denominator above one million is rounded, to the nearest millionth (half
up), so every rate stays inside the state's rational wire format. Identical (configuration, loops, seed) give
identical clocks in any process.

``cycle_positions`` and ``clock_display`` say where each loop is in its cycle at a frame of a state; the
``tools.media.clock_display`` command prints the display for a state file and its ``.play.json`` record.
"""
from __future__ import annotations

import copy
from fractions import Fraction
from math import gcd, lcm
from typing import Any, Mapping

from .composition import resolve_at
from .play_config import PlayError
from .play_rng import draw64

MAX_RATE = Fraction(8)               # composition.validate_state: 0 < rate <= 8
RATE_GRID = 10 ** 6                  # a drifting free rate is rounded to this grid when it needs a finer one
PHASE_STEPS = 1000                   # a seeded phase is k/1000
DRIFT_STEPS = 1000                   # a seeded drift is drift_max * k/1000, -1000 <= k <= 1000
BAR_WIDTH = 24


def cycle_local(clocking: Mapping[str, Any]) -> Fraction:
    """Length of one cycle on a loop's own clock: the master cycle times the master rate (local seconds)."""
    return Fraction(clocking["cycle_seconds"]) * Fraction(clocking["master_rate"])


def _per_loop(values: list[str], k: int) -> Fraction:
    return Fraction(values[k % len(values)])


def _grid(value: Fraction, steps: int) -> Fraction:
    """``value`` itself when its denominator is at most ``steps``, else rounded half up to the 1/steps grid."""
    if value.denominator <= steps:
        return value
    return Fraction((value * steps * 2 + 1) // 2, steps)


def resolve_clocks(clocking: Mapping[str, Any], loop_ids: list[str], seed: Any) -> list[dict[str, Any]]:
    """Per loop, in panel order: ``{"loop", "ratio", "phase", "drift", "rate", "offset"}`` as exact Fractions.

    Raises PlayError when a loop's rate would leave the renderer's range (above 0, at most 8). With mode off the
    result describes the configured clocks but nothing applies it (see ``apply_clocking``).
    """
    mode, master = clocking["mode"], Fraction(clocking["master_rate"])
    length = cycle_local(clocking)
    n = len(loop_ids)
    out = []
    for k, loop in enumerate(loop_ids):
        ratio = _per_loop(clocking["ratios"], k)
        phases = clocking["phases"]
        if phases == "seeded":
            phase = Fraction(draw64(seed, "clock-phase", loop) % PHASE_STEPS, PHASE_STEPS)
        elif phases == "even":
            phase = Fraction(k, n)
        else:
            phase = _per_loop(phases, k)
        drift = Fraction(0)
        if mode == "free":
            if clocking["drift"] == "seeded":
                step = draw64(seed, "clock-drift", loop) % (2 * DRIFT_STEPS + 1) - DRIFT_STEPS
                drift = Fraction(clocking["drift_max"]) * Fraction(step, DRIFT_STEPS)
            else:
                drift = _per_loop(clocking["drift"], k)
        rate = _grid(master * ratio * (1 + drift), RATE_GRID)
        if not 0 < rate <= MAX_RATE:
            raise PlayError(f"clocking: {loop} would play at rate {rate} (master_rate {master} * ratio {ratio}"
                            + (f" * (1 + drift {drift})" if drift else "") + f"), outside the renderer's range: above "
                            f"0 and at most {MAX_RATE}; lower clocking.master_rate or that loop's ratio")
        out.append({"loop": loop, "ratio": ratio, "phase": phase, "drift": drift, "rate": rate,
                    "offset": phase * length})
    return out


def apply_clocking(base_state: dict[str, Any], clocking: Mapping[str, Any], seed: Any) -> dict[str, Any]:
    """``base_state`` with every loop's ``rate`` and ``offset`` set by ``clocking``, before any clip is encoded.

    Mode off returns ``base_state`` itself, untouched, so a state made without clocking keeps its bytes. Otherwise
    a copy is returned; the layouts, banks, periods and everything else stay as they were.
    """
    if clocking["mode"] == "off":
        return base_state
    state = copy.deepcopy(base_state)
    clocks = resolve_clocks(clocking, [loop["id"] for loop in state["loops"]], seed)
    for loop, clock in zip(state["loops"], clocks):
        loop["rate"] = str(clock["rate"])
        loop["offset"] = str(clock["offset"])
    return state


def realignment_seconds(rates: list[Fraction], length: Fraction) -> Fraction:
    """Seconds of wall time after which every loop is back at the phase it started at, all at once.

    Loop i completes ``q_i = rate_i / length`` cycles per second; the field repeats at the smallest ``t > 0`` with
    every ``t * q_i`` whole, which is ``lcm(denominators) / gcd(numerators)`` of the ``q_i`` in lowest terms.
    """
    qs = [Fraction(rate) / length for rate in rates]
    return Fraction(lcm(*(q.denominator for q in qs)), gcd(*(q.numerator for q in qs)))


def cycle_positions(state: dict[str, Any], frame: int, clocking: Mapping[str, Any] | None = None) -> list[dict[str, Any]]:
    """Where each loop is at ``frame`` of ``state``, in panel order, exactly (Fractions).

    Every entry has ``loop``, ``rate``, ``local`` (the loop's clock, local seconds), ``held``, and the loop's place
    in the clip it shows: ``clip_position`` (0 <= x < 1 of the clip or its trim; None for a still) and
    ``clip_seconds_left`` (wall seconds until the clip wraps; None when held or still). With a ``clocking`` section
    whose mode is not off it also has ``ratio`` (rate / master_rate), ``cycle`` (whole cycles completed),
    ``phase`` (0 <= phase < 1 of the current cycle) and ``seconds_to_boundary`` (wall seconds until the next
    cycle starts; None when held). The positions follow the state itself, events included, so a hand-edited
    state is described as it plays. No clip id is returned.
    """
    snapshot = resolve_at(state, frame)
    sources = {src["id"]: src for src in state["sources"]}
    loops = {loop["id"]: loop for loop in state["loops"]}
    clocked = clocking is not None and clocking["mode"] != "off"
    length = cycle_local(clocking) if clocked else None
    out = []
    for entry in snapshot["loops"]:
        rate, local, held = Fraction(entry["rate"]), Fraction(entry["local"]), entry["held"]
        src = sources[entry["source"]]
        low, high = (Fraction(x) for x in loops[entry["id"]].get("trim", ["0", src["duration"]]))
        item: dict[str, Any] = {"loop": entry["id"], "rate": rate, "local": local, "held": held}
        if src["kind"] == "still":
            item["clip_position"] = item["clip_seconds_left"] = None
        else:
            into = Fraction(entry["source_offset"]) - low
            item["clip_position"] = into / (high - low)
            item["clip_seconds_left"] = None if held else (high - low - into) / rate
        if clocked:
            cycle, into_cycle = divmod(local, length)
            item["ratio"] = rate / Fraction(clocking["master_rate"])
            item["cycle"] = int(cycle)
            item["phase"] = into_cycle / length
            item["seconds_to_boundary"] = None if held else (length - into_cycle) / rate
        out.append(item)
    return out


def decimal(value: Fraction, places: int = 3) -> str:
    """``value`` rounded half up to ``places`` decimals, trailing zeros dropped (exact integer arithmetic)."""
    scale = 10 ** places
    scaled = (abs(value) * scale * 2 + 1) // 2
    whole, part = divmod(int(scaled), scale)
    text = str(whole) + (("." + str(part).rjust(places, "0")).rstrip("0") if part else "")
    return ("-" + text) if value < 0 and scaled else text


def bar(position: Fraction | None, width: int = BAR_WIDTH) -> str:
    """``[####....]``: ``floor(position * width)`` filled cells of ``width``; blank for no position."""
    if position is None:
        return "[" + " " * width + "]"
    filled = int(position * width)
    return "[" + "#" * filled + "." * (width - filled) + "]"


def duration_text(seconds: Fraction) -> str:
    """``12.5 s``; from an hour up also the size in hours or days, so a long realignment reads at a glance."""
    text = f"{decimal(seconds)} s"
    if seconds >= 86400:
        return f"{text}, about {decimal(seconds / 86400, 1)} days"
    if seconds >= 3600:
        return f"{text}, about {decimal(seconds / 3600, 1)} h"
    return text


def clock_summary(state: dict[str, Any], clocking: Mapping[str, Any] | None) -> str:
    """One line on how the state's clocks relate (mode, master cycle and rate, realignment interval)."""
    if clocking is None or clocking["mode"] == "off":
        return "clocking off: every loop keeps its layout's clock"
    rates = [Fraction(loop["rate"]) for loop in state["loops"]]
    realign = realignment_seconds(rates, cycle_local(clocking))
    return (f"clocking {clocking['mode']}: master cycle {decimal(Fraction(clocking['cycle_seconds']))} s, master rate "
            f"{clocking['master_rate']}, all loops back at their starting phases every {duration_text(realign)}")


def clock_header(state: dict[str, Any], frame: int, clocking: Mapping[str, Any] | None) -> str:
    seconds = Fraction(frame, state["fps"])
    head = f"t = {decimal(seconds)} s (frame {frame} of {state['frames']} at {state['fps']} fps)"
    if clocking is None or clocking["mode"] == "off":
        return f"{head}; clocking off: each loop is shown in its clip only"
    return f"{head}; {clock_summary(state, clocking)}"


def clock_display(state: dict[str, Any], frame: int, clocking: Mapping[str, Any] | None = None,
                  width: int = BAR_WIDTH) -> str:
    """A text display of ``cycle_positions``: one line per loop with a bar of its place in its cycle (when clocked)
    and in its clip. The same (state, frame, clocking, width) give the same text."""
    if type(width) is not int or not 4 <= width <= 80:
        raise PlayError("the display width must be an integer from 4 to 80")
    positions = cycle_positions(state, frame, clocking)
    clocked = clocking is not None and clocking["mode"] != "off"
    rows = [["loop", "rate"] + (["ratio", "cycle", "position in cycle", "phase", "next cycle in"] if clocked else [])
            + ["position in clip", "clip wraps in"]]
    for p in positions:
        row = [p["loop"], str(p["rate"])]
        if clocked:
            row += [str(p["ratio"]), str(p["cycle"]), bar(p["phase"], width), str(p["phase"]),
                    "held" if p["seconds_to_boundary"] is None else f"{decimal(p['seconds_to_boundary'])} s"]
        clip = p["clip_position"]
        row += [bar(clip, width) + ("" if clip is None else f" {decimal(clip, 2)}"),
                "still" if clip is None else ("held" if p["clip_seconds_left"] is None
                                              else f"{decimal(p['clip_seconds_left'])} s")]
        rows.append(row)
    widths = [max(len(row[i]) for row in rows) for i in range(len(rows[0]))]
    lines = [clock_header(state, frame, clocking)]
    lines += ["  ".join(cell.ljust(w) for cell, w in zip(row, widths)).rstrip() for row in rows]
    return "\n".join(lines)
