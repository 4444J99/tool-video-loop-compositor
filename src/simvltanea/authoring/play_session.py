"""Session playlists: save what a play run showed as a plain file, and reopen it on a library.

A session playlist (schema ``simvltanea.play-session/1``) records one play run as data:

    mode, seed, config          the saved mode name, the seed and the fully resolved play configuration
    n, duration_seconds, fps    the run's loop count, length and frame rate
    layout_preset               the strips preset the panels were built from, or null for the authored layouts
    loops                       the loop ids, in panel order
    clips                       every clip shown, by its stable id, in the order it first appeared
    initial                     [loop, clip] for each loop at frame 0, in panel order
    changes                     every change in the order it is applied: {"frame", "op": "show", "loop", "clip"}
                                or {"frame", "op": "swap", "a", "b"}

Clips are named only by their opaque ids. No media, path, digest, duration, caption or tag is written, so the
file holds no media and says nothing about a clip beyond its id; the receiving library supplies the media.

Reopening replays the timeline exactly on a library that holds every clip, giving a byte-identical state. On a
library that lacks some clips (or whose exclusion rules now hide some), those clips are skipped and named:

  * a change that would show a skipped clip is dropped, so the loop keeps showing what it showed before;
  * a loop whose first clip is skipped starts on its own next playable clip, else on the first playable clip
    of the session that no other loop shows at frame 0;
  * a change that would then put a clip on two loops at once is dropped too (counted, never duplicated).

No clip outside the session is ever brought in, nothing is padded or repeated to fill a loop, and a session
left with fewer playable clips than loops is refused. Serialisation is canonical: the same session gives the
same bytes.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable, Mapping

from .composition import MAX_FRAMES, MAX_SEGMENTS, StateError, validate_state
from .layout_presets import BUILTIN_PRESETS, build_strips
from .play_clock import apply_clocking
from .play_config import CLIP_ID, PlayError, check_seed, config_digest, validate_config
from .play_encode import (Schedule, base_state_for, check_base_state, count_plan_spans, encode_state,
                          estimate_render_segments)
from .play_pool import eligible_pool

SESSION_SCHEMA = "simvltanea.play-session/1"
MAX_SESSION_BYTES = 16 * 1024 * 1024
MAX_CHANGES = 1_000_000
MAX_MODE = 80
MAX_LAYOUT_PRESET = 4096
_KEYS = {"schema", "mode", "seed", "config", "config_sha256", "n", "duration_seconds", "fps", "layout_preset",
         "loops", "clips", "initial", "changes"}


def _first_seen(schedule: Schedule) -> list[str]:
    seen: dict[str, None] = {}
    for loop in schedule.loop_ids:
        seen.setdefault(schedule.initial[loop], None)
    for change in schedule.changes:
        if change["op"] == "show":
            seen.setdefault(change["clip"], None)
    return list(seen)


def _changes_out(schedule: Schedule) -> list[dict[str, Any]]:
    out = []
    for change in schedule.changes:
        if change["op"] == "show":
            out.append({"frame": change["frame"], "op": "show", "loop": change["loop"], "clip": change["clip"]})
        else:
            out.append({"frame": change["frame"], "op": "swap", "a": change["a"], "b": change["b"]})
    return out


def session_from_schedule(schedule: Schedule, config: Mapping[str, Any], *, mode: str | None,
                          duration_seconds: float, layout_preset: str | None = None) -> dict[str, Any]:
    """The session playlist of one schedule (``schedule_play(...)["schedule"]``) and its resolved config."""
    cfg = validate_config(config)
    session = {"schema": SESSION_SCHEMA, "mode": mode, "seed": cfg["seed"], "config": cfg,
               "config_sha256": config_digest(cfg), "n": len(schedule.loop_ids),
               "duration_seconds": duration_seconds, "fps": schedule.fps, "layout_preset": layout_preset,
               "loops": list(schedule.loop_ids), "clips": _first_seen(schedule),
               "initial": [[loop, schedule.initial[loop]] for loop in schedule.loop_ids],
               "changes": _changes_out(schedule)}
    return parse_session(session)          # the writer obeys the reader's rules


def session_to_json(session: Mapping[str, Any]) -> str:
    """Canonical text: sorted keys, two-space indent, one final newline. Same session, same bytes."""
    return json.dumps(session, sort_keys=True, indent=2, ensure_ascii=False, allow_nan=False) + "\n"


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _ids(value: Any, what: str) -> list[str]:
    if not isinstance(value, list) or not all(isinstance(v, str) and CLIP_ID.fullmatch(v) for v in value):
        raise PlayError(f"session: {what} must be a list of ids matching [A-Za-z0-9_-]{{1,80}}")
    return list(value)


def parse_session(data: Any) -> dict[str, Any]:
    """Validate a session playlist (a dict, or its JSON text) and return a clean copy. Raises PlayError."""
    if isinstance(data, (str, bytes)):
        if len(data) > MAX_SESSION_BYTES:
            raise PlayError("session: the file is larger than 16 MiB")
        try:
            data = json.loads(data)
        except (ValueError, RecursionError):
            raise PlayError("session: not valid JSON") from None
    if not isinstance(data, dict):
        raise PlayError("session: must be a JSON object")
    if data.get("schema") != SESSION_SCHEMA:
        raise PlayError(f"session: unknown schema; this reads {SESSION_SCHEMA!r}")
    unknown = sorted(set(data) - _KEYS)
    absent = sorted(_KEYS - set(data))
    if unknown or absent:
        raise PlayError(f"session: unexpected keys {unknown}, missing keys {absent}")
    mode = data["mode"]
    if mode is not None and (not isinstance(mode, str) or not 1 <= len(mode) <= MAX_MODE):
        raise PlayError(f"session: mode must be null or a name of 1..{MAX_MODE} characters")
    if not isinstance(data["config"], dict):
        raise PlayError("session: config must be an object")
    cfg = validate_config(data["config"])
    seed = check_seed(data["seed"])
    if seed != cfg["seed"] or type(seed) is not type(cfg["seed"]):
        raise PlayError("session: seed differs from config.seed")
    if data["config_sha256"] != config_digest(cfg):
        raise PlayError("session: config_sha256 does not match the config")
    n, fps, duration = data["n"], data["fps"], data["duration_seconds"]
    if not _is_int(n) or not 1 <= n <= 12:
        raise PlayError("session: n must be an integer in 1..12")
    if not _is_int(fps) or not 1 <= fps <= 60:
        raise PlayError("session: fps must be an integer in 1..60")
    if isinstance(duration, bool) or not isinstance(duration, (int, float)) or not 0 < duration <= MAX_FRAMES:
        raise PlayError("session: duration_seconds must be a positive number")
    frames = int((duration * fps + 0.5) // 1)
    if not 1 <= frames <= MAX_FRAMES:
        raise PlayError(f"session: the duration gives {frames} frames; 1..{MAX_FRAMES} are allowed")
    preset = data["layout_preset"]
    if preset is not None and (not isinstance(preset, str) or not 1 <= len(preset) <= MAX_LAYOUT_PRESET):
        raise PlayError("session: layout_preset must be null or a preset name or path")
    loops = _ids(data["loops"], "loops")
    if len(loops) != n or len(set(loops)) != n:
        raise PlayError("session: loops must name n distinct loops")
    clips = _ids(data["clips"], "clips")
    if len(set(clips)) != len(clips):
        raise PlayError("session: clips lists a clip twice")
    initial = data["initial"]
    if (not isinstance(initial, list) or len(initial) != n
            or not all(isinstance(p, list) and len(p) == 2 for p in initial)):
        raise PlayError("session: initial must hold one [loop, clip] pair per loop")
    if [p[0] for p in initial] != loops:
        raise PlayError("session: initial must list the loops in panel order")
    first = _ids([p[1] for p in initial], "initial clips")
    if len(set(first)) != n:
        raise PlayError("session: two loops start on the same clip")
    changes_in = data["changes"]
    if not isinstance(changes_in, list) or len(changes_in) > MAX_CHANGES:
        raise PlayError(f"session: changes must be a list of at most {MAX_CHANGES}")
    known = set(loops)
    current = dict(zip(loops, first))
    seen = list(dict.fromkeys(first))
    changes, last = [], 1
    for change in changes_in:
        if not isinstance(change, dict) or not _is_int(change.get("frame")):
            raise PlayError("session: every change needs an integer frame")
        frame = change["frame"]
        if not last <= frame < frames:
            raise PlayError("session: change frames must rise and lie inside the session (frame 0 is initial)")
        last = frame
        if change.get("op") == "show" and set(change) == {"frame", "op", "loop", "clip"}:
            loop, clip = change["loop"], change["clip"]
            if loop not in known or not isinstance(clip, str) or not CLIP_ID.fullmatch(clip):
                raise PlayError("session: a show names an unknown loop or a malformed clip id")
            if clip in current.values() and current[loop] != clip:
                raise PlayError("session: a show puts one clip on two loops at once")
            current[loop] = clip
            if clip not in seen:
                seen.append(clip)
            changes.append({"frame": frame, "op": "show", "loop": loop, "clip": clip})
        elif change.get("op") == "swap" and set(change) == {"frame", "op", "a", "b"}:
            a, b = change["a"], change["b"]
            if a not in known or b not in known or a == b:
                raise PlayError("session: a swap must name two different loops")
            current[a], current[b] = current[b], current[a]
            changes.append({"frame": frame, "op": "swap", "a": a, "b": b})
        else:
            raise PlayError("session: a change must be {frame, op: show, loop, clip} or {frame, op: swap, a, b}")
    if seen != clips:
        raise PlayError("session: clips must list every shown clip once, in the order it first appeared")
    return {"schema": SESSION_SCHEMA, "mode": mode, "seed": seed, "config": cfg, "config_sha256": config_digest(cfg),
            "n": n, "duration_seconds": duration, "fps": fps, "layout_preset": preset, "loops": loops,
            "clips": clips, "initial": [[loop, clip] for loop, clip in zip(loops, first)], "changes": changes}


@dataclass
class Reopened:
    state: dict[str, Any]
    schedule: Schedule
    missing: list[str]        # session clips the library does not hold, in session order
    excluded: list[str]       # session clips the library holds but the session's exclusion rules now hide
    dropped_shows: int        # changes dropped because they showed a skipped clip
    collisions: int           # changes dropped because they would have put a clip on two loops at once
                              # (a show of the clip a loop already starts on is simply already in effect)
    restarted_loops: list[str]  # loops whose first clip was skipped and that start on another session clip


def _replay(session: Mapping[str, Any], playable: set[str]) -> tuple[Schedule, int, int, list[str]]:
    loops = session["loops"]
    current: dict[str, str] = {}
    for loop, clip in session["initial"]:
        if clip in playable:
            current[loop] = clip
    restarted = [loop for loop in loops if loop not in current]
    for loop in restarted:
        own = [c["clip"] for c in session["changes"] if c["op"] == "show" and c["loop"] == loop]
        taken = set(current.values())
        choice = next((c for c in [*own, *session["clips"]] if c in playable and c not in taken), None)
        if choice is None:
            raise PlayError(f"the library holds {len(playable)} of this session's clips, fewer than its "
                            f"{len(loops)} loops; no clip is repeated or brought in to fill a loop")
        current[loop] = choice
    schedule = Schedule(frames=int((session["duration_seconds"] * session["fps"] + 0.5) // 1), fps=session["fps"],
                        loop_ids=list(loops), initial={loop: current[loop] for loop in loops})
    dropped = collisions = 0
    for change in session["changes"]:
        if change["op"] == "swap":
            current[change["a"]], current[change["b"]] = current[change["b"]], current[change["a"]]
            schedule.changes.append(dict(change))
            continue
        loop, clip = change["loop"], change["clip"]
        if clip not in playable:
            dropped += 1
        elif current[loop] == clip:
            pass                             # the loop already shows it (it started on it): nothing changes
        elif clip in current.values():
            collisions += 1
        else:
            current[loop] = clip
            schedule.changes.append(dict(change))
    return schedule, dropped, collisions, restarted


def reopen_session(session: Any, pool: list[dict[str, Any]], extra_excluded_shas: Iterable[Any] = (),
                   layout_preset: Any = None) -> Reopened:
    """Rebuild the composition state a session played, on ``pool`` (the library's records).

    Pure apart from reading a layout preset file. The session's own exclusion rules are applied to the pool
    first, so a clip now tagged as unsafe is hidden even though the session once showed it. The panels are the
    authored layouts, or ``build_strips(n, preset)`` when the session names a ``layout_preset``; pass
    ``layout_preset`` (a name, a ``simvltanea.layout-preset/1`` object or a file path) to supply that preset in a
    resolved form, for example the path the name stands for. Raises PlayError when the session cannot play here.
    """
    session = parse_session(session)
    cfg, n = session["config"], session["n"]
    eligible, _excluded = eligible_pool(pool, cfg["exclusion"], extra_excluded_shas)
    records = {str(r["id"]): r for r in eligible}
    present = {str(r["id"]) for r in pool if isinstance(r, dict) and "id" in r}
    missing = [c for c in session["clips"] if c not in present]
    excluded = [c for c in session["clips"] if c in present and c not in records]
    playable = {c for c in session["clips"] if c in records}
    preset = layout_preset if layout_preset is not None else session["layout_preset"]
    if (layout_preset is None and isinstance(preset, str) and preset not in BUILTIN_PRESETS
            and (("/" in preset or "\\" in preset) or Path(preset).is_file())):
        # A built-in name never resolves to a same-named file. Path-like saved values remain paths even
        # when the file has gone missing, while an existing basename supports relocatable session files.
        preset = Path(preset)
    try:
        base = build_strips(n, preset) if preset is not None else base_state_for(n)
    except (StateError, ValueError, OSError) as exc:
        raise PlayError(f"the session's layout cannot be built for N={n}: {exc}") from None
    loop_ids = check_base_state(base, n)
    if loop_ids != session["loops"]:
        raise PlayError("the layout's loops differ from the session's loops")
    base = apply_clocking(base, cfg["clocking"], session["seed"])      # the session's clocks, as the run had them
    schedule, dropped, collisions, restarted = _replay(session, playable)
    state, _stats = encode_state(schedule, records, base, session["seed"], cfg["limits"]["max_events"],
                                 cfg["encoding"]["events"])
    span_limit = MAX_SEGMENTS * n
    if count_plan_spans(schedule, state, span_limit) > span_limit:
        raise PlayError(f"the reopened session needs more than {span_limit} browser spans; nothing was written")
    render_segments = estimate_render_segments(schedule, state)
    render_limit = cfg["limits"]["max_render_segments"]
    if cfg["limits"]["refuse_unrenderable"] and render_segments > render_limit:
        raise PlayError(f"the reopened session needs {render_segments} render segments; "
                        f"limits.max_render_segments allows {render_limit}; nothing was written")
    validate_state(state)
    return Reopened(state=state, schedule=schedule, missing=missing, excluded=excluded, dropped_shows=dropped,
                    collisions=collisions, restarted_loops=restarted)
