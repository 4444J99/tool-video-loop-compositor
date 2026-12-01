#!/usr/bin/env python3
"""Measure how fast every play mode starts and switches clips on a large synthetic library.

No media and no private data are involved: the library is a list of invented clip records (ids, digests,
durations, tags and locally computed features) generated from a counter-based SHA-256 stream, so the same
``--size`` and ``--library-seed`` give the same records, byte for byte, in any process and on any system.

For each play mode (every built-in preset, or the ``--mode`` names given) the real entry point,
``schedule_play``, runs once per repeat with an instrumented engine that only reads the clock:

  startup       from the call until the engine is ready to place the first clip: configuration, eligibility,
                order, affinity model and spatial neighbours;
  first frame   until every loop has its frame-0 clip (for a round this includes generating the voice);
  switch        the time each later clip change takes (median, 95th percentile and slowest);
  total         the whole call, including encoding and validating the composition state;
  memory        the peak of Python allocations during the call (``tracemalloc``, a separate run, so it does
                not slow the timed runs), with the library itself already built.

Timings vary from run to run and from machine to machine, so each metric is the minimum over ``--repeat``
runs and is also expressed in *calibration units*: the metric divided by the time of a fixed pure-Python
reference workload measured in the same process. Budgets (``fixtures/play-benchmark/budget.json``) are kept in those
units, which makes them portable between a laptop and a CI runner. What a run produced (the state digest,
the number of changes and events) is deterministic and is reported apart from the timings.

  python3 -m tools.media.play_benchmark                        # every mode, 30,000 clips, a table
  python3 -m tools.media.play_benchmark --size 50000 --mode sticky --mode random --repeat 5
  python3 -m tools.media.play_benchmark --json --out var/work/play-benchmark.json
  python3 -m tools.media.play_benchmark --check-budget          # exit 1 when a mode is over its budget
  python3 -m tools.media.play_benchmark --write-budget fixtures/play-benchmark/budget.json

See docs/architecture/PLAY_PERFORMANCE.md for the measured numbers and how to read them.
"""
from __future__ import annotations

import argparse
import gc
import hashlib
import json
import math
import sys
import time
import tracemalloc
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterator, Mapping, Sequence
from unittest import mock

from simvltanea.authoring import PRESETS, composition, play_engine
from tools.paths import LAYOUT

canonical_json = composition.canonical_json

SCHEMA = "simvltanea.play-benchmark/1"
BUDGET_SCHEMA = "simvltanea.play-benchmark-budget/1"
BUDGET_FILE = LAYOUT.path("fixtures") / "play-benchmark" / "budget.json"
DEFAULTS = {"size": 30_000, "library_seed": 1, "n": 5, "duration": 60.0, "fps": 24, "seed": 7}
TIME_METRICS = ("startup_ms", "first_frame_ms", "switch_median_ms", "total_ms")
REPORTED_TIMES = ("startup_ms", "first_frame_ms", "switch_median_ms", "switch_p95_ms", "switch_max_ms", "total_ms")
TIME_MARGIN = 2.0        # a budget allows twice the recorded time: "materially slower" is more than that
MEMORY_MARGIN = 1.25     # allocation peaks are nearly deterministic; a quarter more is a real change
TIME_FLOOR_UNITS = 0.05  # no time budget is tighter than this (about 2 ms): below it timer noise dominates

# ---------------------------------------------------------------------------------------------- library
# The vocabulary below is the controlled tag vocabulary the affinity model reads (gravity_affinity.py).
_THEMES = (
    # setting, environments, times, moods, palette names, subjects, keywords, hue, saturation, luma, motion, shots
    ("outdoor", ("nature",), ("day", "golden_hour"), ("calm", "serene", "joyful"), ("blue", "teal", "white"),
     ("water", "waves", "sky", "sun", "person", "clouds"), ("beach", "sea", "sand", "summer", "shore"),
     5500, 4500, 6200, 700, ("wide", "medium")),
    ("outdoor", ("nature",), ("day",), ("calm", "serene"), ("green", "brown"),
     ("tree", "plant", "grass", "sky", "shadow"), ("forest", "woods", "leaves", "path", "moss"),
     3000, 4000, 4200, 300, ("wide", "medium")),
    ("outdoor", ("urban", "transit"), ("night", "dusk"), ("energetic", "eerie"), ("purple", "orange", "black"),
     ("street", "building", "light_effect", "vehicle", "crowd"), ("city", "neon", "traffic", "night", "rain"),
     8000, 5000, 2200, 1000, ("wide", "medium")),
    ("indoor", ("domestic",), ("artificial_light", "night"), ("joyful", "intimate", "tender"),
     ("orange", "brown", "yellow"), ("person", "food", "interior", "hands", "drink"),
     ("dinner", "table", "family", "cooking", "meal"), 800, 4200, 4500, 600, ("medium", "close_up")),
    ("indoor", ("domestic",), ("day", "artificial_light"), ("playful", "tender", "joyful"), ("brown", "white", "gray"),
     ("pet", "animal", "interior", "hands", "face"), ("dog", "cat", "puppy", "fur", "sofa"),
     900, 2200, 5200, 800, ("close_up", "medium")),
    ("outdoor", ("nature",), ("day", "golden_hour"), ("serene", "calm", "melancholic"), ("white", "blue", "gray"),
     ("snow", "mountain", "sky", "clouds", "tree"), ("winter", "snow", "cold", "peak", "frost"),
     6000, 1200, 8000, 300, ("wide",)),
    ("mixed", ("event",), ("night", "artificial_light"), ("energetic", "chaotic", "joyful"), ("purple", "pink", "black"),
     ("crowd", "light_effect", "fireworks", "instrument", "person"), ("concert", "music", "stage", "festival", "dance"),
     8800, 6500, 2500, 1300, ("wide", "medium")),
    ("outdoor", ("nature", "domestic"), ("day", "golden_hour"), ("tender", "calm", "joyful"), ("pink", "yellow", "green"),
     ("flower", "plant", "insect", "grass", "sun"), ("flowers", "garden", "bloom", "petals", "spring"),
     9500, 5500, 5500, 400, ("close_up",)),
)
_LEVELS = ("still", "subtle", "moderate", "intense")
_EPOCH = datetime(2020, 1, 1, tzinfo=timezone.utc)


class _Stream:
    """Seeded bytes: SHAKE-256 over (library seed, clip index). Integer draws only, so no float formatting varies."""

    def __init__(self, seed: int, index: int) -> None:
        self.data = hashlib.shake_256(f"play-benchmark/{seed}/{index}".encode()).digest(96)
        self.at = 0

    def below(self, bound: int) -> int:
        value = int.from_bytes(self.data[self.at:self.at + 2], "big")
        self.at += 2
        return value * bound >> 16

    def pick(self, items: Sequence[Any]) -> Any:
        return items[self.below(len(items))]

    def jitter(self, centre: int, spread: int, low: int = 0, high: int = 10_000) -> int:
        return min(high, max(low, centre + self.below(2 * spread + 1) - spread))


def _decimal(units: int) -> float:
    """A value in 1/10,000 steps as a float (exact text: units / 10,000 has a short repr)."""
    return float(f"{units // 10_000}.{units % 10_000:04d}")


def _hex(hue: int, sat: int, luma: int) -> str:
    """A deterministic sRGB colour from integer hue/saturation/luma (no colorsys, no float rounding)."""
    sector, frac = divmod(hue * 6, 10_000)
    hi = luma * 255 // 10_000
    lo = hi * (10_000 - sat) // 10_000
    mid = lo + (hi - lo) * (frac if sector % 2 == 0 else 10_000 - frac) // 10_000
    r, g, b = ((hi, mid, lo), (mid, hi, lo), (lo, hi, mid), (lo, mid, hi), (mid, lo, hi), (hi, lo, mid))[sector % 6]
    return f"#{r:02x}{g:02x}{b:02x}"


def synthetic_record(index: int, seed: int = DEFAULTS["library_seed"]) -> dict[str, Any]:
    """One invented clip record in the shape ``schedule_play`` reads (see gravity_affinity.py)."""
    s = _Stream(seed, index)
    theme = _THEMES[s.below(len(_THEMES))]
    (setting, envs, times, moods, pal, subjects, keywords, hue, sat, luma, motion, shots) = theme
    cid = f"clip-{index:06d}"
    sha = hashlib.sha256(f"play-benchmark:{seed}:{cid}".encode()).hexdigest()
    roll = s.below(1000)
    if s.below(1000) < 5:                                # the same media imported twice: duplicate bytes
        sha = hashlib.sha256(f"play-benchmark:{seed}:clip-{max(0, index - 1):06d}".encode()).hexdigest()
    clip_hue = (hue + s.below(701) - 350) % 10_000
    clip_sat, clip_luma = s.jitter(sat, 700), s.jitter(luma, 800)
    shares = [4000, 2500, 1700, 1100, 700]
    palette = [{"hex": _hex((clip_hue + s.below(801) - 400) % 10_000, s.jitter(clip_sat, 1200),
                            s.jitter(clip_luma, 1200, 500, 9500)), "share": _decimal(share)} for share in shares]
    orientation = "portrait" if s.below(10) < 8 else "landscape"
    duration = _decimal(16_000 + s.below(16_001))        # 1.6 to 3.2 seconds
    first = s.below(len(subjects))
    record: dict[str, Any] = {
        "id": cid,
        "sha256": sha,
        "duration": duration,
        "captured_at": (_EPOCH + timedelta(seconds=s.below(65_536) * 1_440 + s.below(1_440))).isoformat(),
        "features": {
            "luma": _decimal(clip_luma), "luma_spread": _decimal(s.below(400)), "saturation": _decimal(clip_sat),
            "hue": _decimal(clip_hue), "motion": _decimal(s.jitter(motion, 250, 20, 3000)), "palette": palette,
            "duration": duration, "orientation": orientation,
            "width": 1080 if orientation == "portrait" else 1920, "height": 1920 if orientation == "portrait" else 1080,
        },
        "needs_review": False,
        "error": None,
    }
    if roll < 60:                                        # about 5.5% untagged: features only
        record["analysis"] = None
        record["error"] = "not_tagged"
        return record
    record["analysis"] = {
        "subjects": [subjects[(first + k) % len(subjects)] for k in range(2 + s.below(3))],
        "keywords": [keywords[(first + k) % len(keywords)] for k in range(2 + s.below(3))],
        "setting": setting, "environment": s.pick(envs), "time_of_day": s.pick(times),
        "motion_level": _LEVELS[min(3, motion * 4 // 1400 + s.below(2))], "shot": s.pick(shots),
        "palette": [pal[(first + k) % len(pal)] for k in range(1 + s.below(len(pal)))],
        "mood": [moods[(first + k) % len(moods)] for k in range(1 + s.below(2))],
        "people": {"minors_apparent": False},
        "privacy": {"readable_text": False, "license_plate": False, "document_or_screen": False,
                    "location_identifiable": False, "sharing_sensitivity": "low" if s.below(3) else "moderate"},
        "safety": {"verdict": "clear"},
    }
    if roll < 90:                                        # about 3% refused at review: excluded for safety
        record["analysis"]["safety"]["verdict"] = "review"
        record["needs_review"] = True
    return record


def synthetic_library(size: int, seed: int = DEFAULTS["library_seed"]) -> list[dict[str, Any]]:
    """``size`` invented clip records; the same arguments give the same records in any process."""
    if isinstance(size, bool) or not isinstance(size, int) or size < 1:
        raise ValueError("the library size must be a positive integer")
    return [synthetic_record(i, seed) for i in range(1, size + 1)]


def library_digest(records: list[dict[str, Any]]) -> str:
    return hashlib.sha256(canonical_json(records).encode("utf-8")).hexdigest()


# ---------------------------------------------------------------------------------------------- calibration

def _reference_work() -> int:
    """A fixed pure-Python workload (dicts, sorting, integer and float arithmetic, hashing) of about 40 ms.

    It touches no repository code, so a slower play engine cannot hide behind a slower calibration.
    """
    table: dict[str, int] = {}
    acc = 0
    for i in range(30_000):
        key = f"k{i * 7919 % 30_011:05d}"
        table[key] = i
        acc = (acc * 31 + i) & 0xFFFFFFFF
    ordered = sorted(table.items(), key=lambda kv: (kv[1] % 97, kv[0]))
    total = 0.0
    for key, value in ordered:
        x = value / 30_000.0
        total += math.sqrt(x * x + 0.25) * (1.0 + x)
    digest = hashlib.sha256()
    for key, _ in ordered[:5_000]:
        digest.update(key.encode())
    return acc ^ int(total) ^ digest.digest()[0]


def calibrate(rounds: int = 7) -> float:
    """Milliseconds of the reference workload on this machine now (the minimum of ``rounds`` runs)."""
    best = math.inf
    for _ in range(rounds):
        start = time.perf_counter()
        _reference_work()
        best = min(best, time.perf_counter() - start)
    return best * 1000.0


# ---------------------------------------------------------------------------------------------- measurement

@contextmanager
def _instrumented(marks: dict[str, Any]) -> Iterator[None]:
    """Replace the engine with a subclass that records when it is ready and when each clip is shown."""
    clock = time.perf_counter

    class TimedEngine(play_engine.Engine):
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            super().__init__(*args, **kwargs)
            marks["ready"] = clock()
            marks["loops"] = len(self.loop_ids)

        def show(self, loop: str, clip: str, frame: int) -> None:
            super().show(loop, clip, frame)
            marks["shows"].append(clock())

    with mock.patch.object(play_engine, "Engine", TimedEngine):
        yield


def _percentile(values: list[float], fraction: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, max(0, math.ceil(fraction * len(ordered)) - 1))]


def _timed_run(pool: list[dict[str, Any]], config: Mapping[str, Any], n: int, duration: float, fps: int,
               seed: Any) -> tuple[dict[str, float], dict[str, Any]]:
    marks: dict[str, Any] = {"shows": []}
    gc.collect()
    with _instrumented(marks):
        start = time.perf_counter()
        out = play_engine.schedule_play(pool, n, config, duration, fps, seed)
        end = time.perf_counter()
    loops, shows = marks["loops"], marks["shows"]
    switches = [(b - a) * 1000.0 for a, b in zip(shows[loops - 1:], shows[loops:])]
    times = {
        "startup_ms": (marks["ready"] - start) * 1000.0,
        "first_frame_ms": (shows[loops - 1] - start) * 1000.0,
        "switch_median_ms": _percentile(switches, 0.5),
        "switch_p95_ms": _percentile(switches, 0.95),
        "switch_max_ms": max(switches, default=0.0),
        "total_ms": (end - start) * 1000.0,
    }
    work = {
        "changes": len(out["schedule"].changes),
        "events": len(out["state"]["events"]),
        "eligible": out["report"]["eligible"],
        "state_sha256": hashlib.sha256(canonical_json(out["state"]).encode("utf-8")).hexdigest(),
    }
    return times, work


def _memory_run(pool: list[dict[str, Any]], config: Mapping[str, Any], n: int, duration: float, fps: int,
                seed: Any) -> int:
    gc.collect()
    tracemalloc.start()
    try:
        play_engine.schedule_play(pool, n, config, duration, fps, seed)
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    return -(-peak // 1024)


def measure_mode(pool: list[dict[str, Any]], config: Mapping[str, Any], *, n: int, duration: float, fps: int,
                 seed: Any, repeat: int = 3, memory: bool = True, calibration_ms: float | None = None) -> dict[str, Any]:
    """Timings (minimum of ``repeat`` runs), the allocation peak and what the run produced, for one mode."""
    if repeat < 1:
        raise ValueError("repeat must be at least 1")
    best: dict[str, float] = {}
    work: dict[str, Any] | None = None
    for _ in range(repeat):
        times, produced = _timed_run(pool, config, n, duration, fps, seed)
        if work is not None and produced != work:
            raise AssertionError("the same mode, library and seed produced two different states")
        work = produced
        for key, value in times.items():
            best[key] = min(best.get(key, math.inf), value)
    result: dict[str, Any] = {key: round(best[key], 3) for key in REPORTED_TIMES}
    if calibration_ms:
        result["units"] = {key: round(best[key] / calibration_ms, 4) for key in TIME_METRICS}
    if memory:
        result["peak_kib"] = _memory_run(pool, config, n, duration, fps, seed)
    result["work"] = work
    return result


def run_benchmark(*, size: int = DEFAULTS["size"], library_seed: int = DEFAULTS["library_seed"],
                  modes: Sequence[str] | None = None, n: int = DEFAULTS["n"], duration: float = DEFAULTS["duration"],
                  fps: int = DEFAULTS["fps"], seed: Any = DEFAULTS["seed"], repeat: int = 3, memory: bool = True,
                  progress: Any = None) -> dict[str, Any]:
    """The full report: parameters, library digest, calibration and one entry per mode (sorted by name)."""
    names = sorted(PRESETS) if not modes else list(dict.fromkeys(modes))
    unknown = [name for name in names if name not in PRESETS]
    if unknown:
        raise ValueError(f"unknown play mode(s): {', '.join(unknown)}; known: {', '.join(sorted(PRESETS))}")
    start = time.perf_counter()
    pool = synthetic_library(size, library_seed)
    build_ms = (time.perf_counter() - start) * 1000.0
    calibration_ms = calibrate()
    results: dict[str, Any] = {}
    for name in names:
        if progress:
            progress(name)
        results[name] = measure_mode(pool, PRESETS[name], n=n, duration=duration, fps=fps, seed=seed, repeat=repeat,
                                     memory=memory, calibration_ms=calibration_ms)
    return {
        "schema": SCHEMA,
        "parameters": {"size": size, "library_seed": library_seed, "n": n, "duration_seconds": duration, "fps": fps,
                       "seed": seed, "repeat": repeat},
        "library": {"records": size, "sha256": library_digest(pool), "build_ms": round(build_ms, 1)},
        "environment": {"python": ".".join(map(str, sys.version_info[:3])), "implementation": sys.implementation.name},
        "calibration_ms": round(calibration_ms, 3),
        "modes": results,
    }


# ---------------------------------------------------------------------------------------------- budget

def load_budget(path: Path = BUDGET_FILE) -> dict[str, Any]:
    budget = json.loads(Path(path).read_text(encoding="utf-8"))
    if budget.get("schema") != BUDGET_SCHEMA:
        raise ValueError(f"{path} is not a {BUDGET_SCHEMA} file")
    for name, entry in budget["modes"].items():
        missing = [key for key in TIME_METRICS if key not in entry.get("time_units", {})]
        missing += [] if "peak_kib" in entry else ["peak_kib"]
        if missing:
            raise ValueError(f"budget for {name} lacks {', '.join(missing)}")
    return budget


def budget_from_report(report: Mapping[str, Any]) -> dict[str, Any]:
    """A budget allowing TIME_MARGIN times each recorded time (in calibration units) and MEMORY_MARGIN times the peak."""
    modes = {}
    for name, result in sorted(report["modes"].items()):
        modes[name] = {
            "time_units": {key: round(max(TIME_FLOOR_UNITS, result["units"][key] * TIME_MARGIN), 3) for key in TIME_METRICS},
            "peak_kib": int(math.ceil(result["peak_kib"] * MEMORY_MARGIN / 64.0) * 64),
        }
    params = report["parameters"]
    return {"schema": BUDGET_SCHEMA,
            "about": "Times are in calibration units (milliseconds divided by the reference workload's milliseconds "
                     "on the same machine); peak_kib is the tracemalloc peak. Regenerate with "
                     "python3 -m tools.media.play_benchmark --size 20000 --duration 20 --write-budget fixtures/play-benchmark/budget.json; "
                     "see docs/architecture/PLAY_PERFORMANCE.md.",
            "parameters": {key: params[key] for key in ("size", "library_seed", "n", "duration_seconds", "fps", "seed")},
            "recorded_with": {"python": report["environment"]["python"], "calibration_ms": report["calibration_ms"]},
            "margins": {"time": TIME_MARGIN, "memory": MEMORY_MARGIN, "time_floor_units": TIME_FLOOR_UNITS},
            "modes": modes}


def over_budget(report: Mapping[str, Any], budget: Mapping[str, Any]) -> list[str]:
    """One line per metric of a mode that is over its budget (empty when every mode is within budget)."""
    problems = []
    for name, result in sorted(report["modes"].items()):
        limits = budget["modes"].get(name)
        if limits is None:
            problems.append(f"{name}: no budget recorded for this mode")
            continue
        calibration = result.get("calibration_ms", report["calibration_ms"])
        for key in TIME_METRICS:
            allowed = limits["time_units"][key]
            if result["units"][key] > allowed:
                problems.append(f"{name}: {key} {result[key]:.1f} ms = {result['units'][key]:.3f} units, "
                                f"budget {allowed:.3f} units ({allowed * calibration:.1f} ms here)")
        if "peak_kib" in result and result["peak_kib"] > limits["peak_kib"]:
            problems.append(f"{name}: peak memory {result['peak_kib']} KiB, budget {limits['peak_kib']} KiB")
    return problems


def check_budget(budget: Mapping[str, Any], *, repeat: int = 1, confirm_repeat: int = 3,
                 progress: Any = None) -> tuple[dict[str, Any], list[str]]:
    """Measure every budgeted mode with the budget's parameters; re-measure any mode over budget before failing.

    A first pass uses ``repeat`` runs per mode; a mode over budget is measured again with ``confirm_repeat``
    runs (and a fresh calibration), so one noisy run does not fail the check but a real slowdown does.
    """
    params = budget["parameters"]
    common = dict(size=params["size"], library_seed=params["library_seed"], n=params["n"],
                  duration=params["duration_seconds"], fps=params["fps"], seed=params["seed"])
    report = run_benchmark(modes=sorted(budget["modes"]), repeat=repeat, progress=progress, **common)
    suspects = sorted({line.split(":", 1)[0] for line in over_budget(report, budget)})
    if suspects:
        again = run_benchmark(modes=suspects, repeat=confirm_repeat, progress=progress, **common)
        for name in suspects:                    # units stay relative to the calibration they were measured with
            report["modes"][name] = {**again["modes"][name], "calibration_ms": again["calibration_ms"]}
    return report, over_budget(report, budget)


# ---------------------------------------------------------------------------------------------- command

def format_table(report: Mapping[str, Any]) -> str:
    p = report["parameters"]
    lines = [f"library {p['size']} clips (sha256 {report['library']['sha256'][:12]}), N={p['n']}, "
             f"{p['duration_seconds']:g} s at {p['fps']} fps, seed {p['seed']}, minimum of {p['repeat']} run(s); "
             f"Python {report['environment']['python']}; calibration {report['calibration_ms']:.1f} ms",
             f"{'mode':24s} {'startup':>9s} {'1st frame':>10s} {'switch p50':>11s} {'p95':>8s} {'max':>8s} "
             f"{'total':>9s} {'peak MiB':>9s} {'changes':>8s}"]
    for name, r in sorted(report["modes"].items()):
        peak = f"{r['peak_kib'] / 1024:9.1f}" if "peak_kib" in r else f"{'-':>9s}"
        lines.append(f"{name:24s} {r['startup_ms']:7.0f}ms {r['first_frame_ms']:8.0f}ms {r['switch_median_ms']:9.2f}ms "
                     f"{r['switch_p95_ms']:6.1f}ms {r['switch_max_ms']:6.1f}ms {r['total_ms']:7.0f}ms {peak} "
                     f"{r['work']['changes']:8d}")
    return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python3 -m tools.media.play_benchmark", description=__doc__.split("\n\n")[0],
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--size", type=int, default=DEFAULTS["size"], help="clip records in the synthetic library")
    parser.add_argument("--library-seed", type=int, default=DEFAULTS["library_seed"], help="seed of the synthetic library")
    parser.add_argument("--mode", action="append", default=[], help="a play mode to measure (repeatable; default: all)")
    parser.add_argument("--n", type=int, default=DEFAULTS["n"], help="loops (panels)")
    parser.add_argument("--duration", type=float, default=DEFAULTS["duration"], help="seconds of composition")
    parser.add_argument("--fps", type=int, default=DEFAULTS["fps"])
    parser.add_argument("--seed", default=DEFAULTS["seed"], help="play seed (an integer or text)")
    parser.add_argument("--repeat", type=int, default=3, help="timed runs per mode; the minimum is reported")
    parser.add_argument("--no-memory", action="store_true", help="skip the tracemalloc run")
    parser.add_argument("--json", action="store_true", help="print the report as JSON instead of a table")
    parser.add_argument("--out", help="also write the JSON report to this file")
    parser.add_argument("--check-budget", nargs="?", const=str(BUDGET_FILE), metavar="FILE",
                        help="measure with the budget's parameters and exit 1 when a mode is over budget")
    parser.add_argument("--write-budget", metavar="FILE", help="write a budget from this run (margins in the file)")
    return parser


def _seed(text: Any) -> Any:
    return int(text) if isinstance(text, str) and text.lstrip("-").isdigit() else text


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    progress = (lambda name: print(f"  measuring {name}", file=sys.stderr, flush=True))  # noqa: E731
    try:
        if args.check_budget:
            report, problems = check_budget(load_budget(Path(args.check_budget)), progress=progress)
        else:
            if args.size < 1 or args.repeat < 1:
                raise ValueError("--size and --repeat must be at least 1")
            report = run_benchmark(size=args.size, library_seed=args.library_seed, modes=args.mode, n=args.n,
                                   duration=args.duration, fps=args.fps, seed=_seed(args.seed), repeat=args.repeat,
                                   memory=not args.no_memory, progress=progress)
            problems = []
    except (ValueError, play_engine.PlayError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    text = json.dumps(report, indent=2, sort_keys=True) + "\n"
    if args.out:
        Path(args.out).write_text(text, encoding="utf-8")
    print(text if args.json else format_table(report), end="" if args.json else "\n")
    if args.write_budget:
        if args.no_memory:
            print("error: --write-budget needs the memory run", file=sys.stderr)
            return 2
        Path(args.write_budget).write_text(json.dumps(budget_from_report(report), indent=2, sort_keys=True) + "\n",
                                           encoding="utf-8")
    if args.check_budget:
        if problems:
            print("over budget:\n  " + "\n  ".join(problems), file=sys.stderr)
            return 1
        print("play benchmark within budget")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
