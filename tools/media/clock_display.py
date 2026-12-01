#!/usr/bin/env python3
"""Show where each loop of a composition state is in its cycle, at one or more moments.

The display reads the state and, when one exists, the ``<state>.play.json`` record that ``play_state`` wrote next to
it (``--record`` names another). The record's ``clocking`` section says what a cycle is (the master cycle times the
master rate, on each loop's own clock); the positions themselves come from the state, events included. Without a
record, or with clocking off, each loop is shown in the clip it is playing only.

One line per loop: its rate, and with clocking on its ratio of the master, the whole cycles it has completed, a bar
and the exact fraction of its current cycle, and the seconds until its next cycle; then a bar of its place in the
clip it shows and the seconds until that clip wraps. Times are wall seconds. The same files and options always
print the same text. Only loop ids are printed, never a clip id or a file name.

Run:  python3 -m tools.media.clock_display var/work/play-state.json --at 0 --at 2.5 --at 8
      python3 -m tools.media.clock_display var/work/play-state.json --at 12 --width 40
      python3 -m tools.media.clock_display var/work/play-state.json --at 3/2 --json
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from fractions import Fraction
from pathlib import Path
from typing import Any

from simvltanea.authoring import PlayError, composition, play_clock, validate_config

RECORD_SCHEMA = "play-config/v1"        # the label of the record play_state writes next to every state
MAX_RECORD_BYTES = 1024 * 1024
SECONDS_TEXT = re.compile(r"[0-9]{1,9}(?:\.[0-9]{1,6})?(?:/[1-9][0-9]{0,5})?")


def record_for(state_path: Path) -> Path:
    """Where ``play_state`` writes the record of a state: ``<name>.play.json`` beside ``<name>.json``."""
    return state_path.with_name(state_path.stem + ".play.json")


def state_digest(state: dict[str, Any]) -> str:
    return hashlib.sha256(composition.canonical_json(state).encode("utf-8")).hexdigest()


def read_clocking(record_path: Path, state: dict[str, Any]) -> dict[str, Any]:
    """The validated ``clocking`` section of a record that describes ``state``, or SystemExit with a reason."""
    if record_path.is_symlink() or not record_path.is_file() or record_path.stat().st_size > MAX_RECORD_BYTES:
        raise SystemExit(f"clock: the record must be a regular JSON file under 1 MiB: {record_path}")
    try:
        record = json.loads(record_path.read_text(encoding="utf-8"))
    except (ValueError, RecursionError):
        raise SystemExit("clock: the record is not valid JSON") from None
    if not isinstance(record, dict) or record.get("schema") != RECORD_SCHEMA or not isinstance(record.get("config"), dict):
        raise SystemExit(f"clock: the record is not a {RECORD_SCHEMA} record with a config")
    if record.get("state_sha256") != state_digest(state):
        raise SystemExit("clock: the record describes another state (its state_sha256 differs); pass the record "
                         "written with this state, or --no-record")
    try:
        return validate_config(record["config"])["clocking"]
    except PlayError as exc:
        raise SystemExit(f"clock: the record's config is invalid: {exc}") from None


def frame_at(text: str, state: dict[str, Any]) -> int:
    """The frame shown at ``text`` seconds (a decimal or a fraction), rounded half up; refused outside the state."""
    if not SECONDS_TEXT.fullmatch(text):
        raise SystemExit(f"clock: --at takes seconds such as 12, 2.5 or 5/2, not {text!r}")
    seconds = Fraction(text)
    frame = int((seconds * state["fps"] * 2 + 1) // 2)
    if frame > state["frames"]:
        raise SystemExit(f"clock: --at {text} is after the end of the state "
                         f"({play_clock.decimal(Fraction(state['frames'], state['fps']))} s)")
    return frame


def as_json(positions: list[dict[str, Any]], frame: int, state: dict[str, Any]) -> dict[str, Any]:
    """Exact rationals as strings, None as null: the same positions give the same bytes."""
    loops = [{key: (str(value) if isinstance(value, Fraction) else value) for key, value in item.items()}
             for item in positions]
    return {"frame": frame, "seconds": str(Fraction(frame, state["fps"])), "loops": loops}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("state", help="a composition state file (for example one written by play_state)")
    parser.add_argument("--at", action="append", default=None, metavar="SECONDS",
                        help="a moment to show, in seconds from the start (12, 2.5 or 5/2); repeatable; default 0")
    records = parser.add_mutually_exclusive_group()
    records.add_argument("--record", default=None, metavar="PATH",
                         help="the .play.json record to read the clocking from (default: the one beside the state)")
    records.add_argument("--no-record", action="store_true", help="ignore any record: show the clips only")
    parser.add_argument("--width", type=int, default=play_clock.BAR_WIDTH, help="bar width in characters, 4 to 80")
    parser.add_argument("--json", action="store_true", help="print exact positions as JSON instead of the display")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    path = Path(args.state).expanduser()
    try:
        state = composition.load_state(path)
    except composition.StateError as exc:
        raise SystemExit(f"clock: {exc}") from None
    clocking = None
    if not args.no_record:
        record = Path(args.record).expanduser() if args.record else record_for(path)
        if args.record or record.exists() or record.is_symlink():
            clocking = read_clocking(record, state)
    frames = [frame_at(text, state) for text in (args.at or ["0"])]
    try:
        if args.json:
            out = [as_json(play_clock.cycle_positions(state, frame, clocking), frame, state) for frame in frames]
            print(json.dumps({"clocking": clocking, "at": out}, sort_keys=True, indent=2))
        else:
            print("\n\n".join(play_clock.clock_display(state, frame, clocking, args.width) for frame in frames))
    except (PlayError, composition.StateError) as exc:
        raise SystemExit(f"clock: {exc}") from None
    return 0


if __name__ == "__main__":
    sys.exit(main())
