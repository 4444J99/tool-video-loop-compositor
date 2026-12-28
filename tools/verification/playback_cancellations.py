#!/usr/bin/env python3
"""Match playback-report cancellations to their deck, visibility, last play,
retirement offset and failure phase (issue #886 evidence review).

Reads saved ``verify_webkit_sustained.js`` report JSON offline — ``fresh.json``,
``seeded.json``, ``controls.json``, ``held-sources.json`` or the
``seek-cohort-*.json`` files from a ``macos-webkit`` artifact — and prints one
row per cancelled/aborted blob request. Standard library only; no network, no
browser, no writes.

Only the exact request-failure dialects ``cancelled`` and ``net::ERR_ABORTED``
qualify as cancellations, matching the verifier's own rule
(docs/authoring/WEBKIT_VERIFICATION.md). ``WebKitBlobResource error 1`` records
are reported as related blob errors, never as cancellations.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
from typing import Any, Iterable

CANCEL_DIALECTS = ("cancelled", "net::ERR_ABORTED")
HANDOFF_TYPES = ("handoff-visible-play", "handoff-deferred")


def is_cancellation(failure: dict[str, Any]) -> bool:
    text = str((failure.get("failure") or {}).get("errorText") or failure.get("errorText") or "")
    return text == "cancelled" or "net::ERR_ABORTED" in text


def blob_tag(url: str) -> str:
    tail = url.rsplit("/", 1)[-1]
    return tail[-8:] if tail else url[-8:]


def deck_holds(deck: dict[str, Any], url: str) -> bool:
    progress = deck.get("progress") or {}
    return url in (deck.get("src"), deck.get("currentSrc"), progress.get("url"))


def deck_visible(deck: dict[str, Any]) -> bool:
    progress = deck.get("progress") or {}
    return bool(deck.get("active")) or float(deck.get("weight") or 0) > 0 or bool(progress.get("foreground"))


def deck_playing(deck: dict[str, Any]) -> bool:
    return bool(deck.get("populated")) and not deck.get("paused")


def media_time(deck: dict[str, Any]) -> float | None:
    progress = deck.get("progress") or {}
    value = progress.get("mediaTime", deck.get("decoded"))
    return float(value) if isinstance(value, (int, float)) else None


def sample_decks(report: dict[str, Any]) -> Iterable[tuple[float, dict[str, Any], dict[str, Any]]]:
    for sample in report.get("samples") or []:
        wall = sample.get("wall")
        if not isinstance(wall, (int, float)):
            continue
        for deck in sample.get("decks") or []:
            yield float(wall), sample, deck


def owning_deck(report: dict[str, Any], url: str, wall: float) -> dict[str, Any] | None:
    """Return {id, deck, stateWall, state, candidates} for the deck that held
    ``url``. Candidates are grouped by (id, deck index); the group with the
    sample closest to the failure wins, and its state is the latest sample at
    or before the failure wall (earliest after, when none precede it)."""
    groups: dict[tuple[Any, Any], list[tuple[float, dict[str, Any]]]] = {}
    for swall, _sample, deck in sample_decks(report):
        if deck_holds(deck, url):
            groups.setdefault((deck.get("id"), deck.get("deck")), []).append((swall, deck))
    if not groups:
        return None

    def closest_group() -> tuple[Any, Any]:
        return min(groups, key=lambda key: min(abs(w - wall) for w, _ in groups[key]))

    key = closest_group()
    hits = sorted(groups[key])
    before = [hit for hit in hits if hit[0] <= wall]
    state_wall, state = before[-1] if before else hits[0]
    return {"id": key[0], "deck": key[1], "stateWall": state_wall, "state": state,
            "observations": len(hits)}


def last_play(report: dict[str, Any], owner: dict[str, Any] | None, url: str, wall: float) -> dict[str, Any] | None:
    """Latest sample at or before the failure where the same deck was populated,
    unpaused and holding ``url``."""
    if owner is None:
        return None
    best = None
    for swall, _sample, deck in sample_decks(report):
        if swall > wall:
            continue
        if deck.get("id") != owner["id"] or deck.get("deck") != owner["deck"]:
            continue
        if not deck_holds(deck, url) or not deck_playing(deck):
            continue
        if best is None or swall > best[0]:
            best = (swall, deck)
    if best is None:
        return None
    return {"wall": best[0], "mediaTime": media_time(best[1]), "deltaMs": wall - best[0]}


def retirements(report: dict[str, Any], url: str, owner: dict[str, Any] | None) -> list[dict[str, Any]]:
    rows = []
    for event in report.get("events") or []:
        if event.get("type") != "resource-retired" or event.get("url") != url:
            continue
        if owner is not None and event.get("id") not in (None, owner["id"]):
            continue
        rows.append(event)
    return rows


def nearest_handoff(report: dict[str, Any], url: str, wall: float) -> dict[str, Any] | None:
    best = None
    for event in report.get("events") or []:
        if event.get("type") not in HANDOFF_TYPES or event.get("url") != url:
            continue
        delta = abs(float(event.get("wall", wall)) - wall)
        if best is None or delta < best[0]:
            best = (delta, event)
    if best is None:
        return None
    event = best[1]
    return {"type": event["type"], "wall": event.get("wall"),
            "deltaMs": None if event.get("wall") is None else float(event["wall"]) - wall,
            "phase": event.get("phase"), "visible": event.get("visible"),
            "noProgressMs": event.get("noProgressMs")}


def match_cancellation(report: dict[str, Any], failure: dict[str, Any], source: str) -> dict[str, Any]:
    url = str(failure.get("url") or "")
    wall = failure.get("wall")
    wall = float(wall) if isinstance(wall, (int, float)) else None
    owner = owning_deck(report, url, wall if wall is not None else 0.0)
    state = (owner or {}).get("state") or {}
    play = last_play(report, owner, url, wall if wall is not None else 0.0)
    retires = retirements(report, url, owner)
    retire = None
    if retires and wall is not None:
        retire = min(retires, key=lambda e: abs(float(e.get("wall", wall)) - wall))
    handoff = nearest_handoff(report, url, wall if wall is not None else 0.0)
    return {
        "source": source,
        "wall": wall,
        "blob": blob_tag(url),
        "url": url,
        "deck": f"{owner['id']}/{owner['deck']}" if owner else None,
        "visibility": ("visible" if deck_visible(state) else "hidden") if owner else "unknown",
        "weight": state.get("weight"),
        "active": state.get("active"),
        "paused": state.get("paused"),
        "populated": state.get("populated"),
        "foreground": ((state.get("progress") or {}).get("foreground")),
        "stateWall": owner.get("stateWall") if owner else None,
        "observations": owner.get("observations") if owner else 0,
        "lastPlayWall": play["wall"] if play else None,
        "lastPlayMediaTime": play["mediaTime"] if play else None,
        "lastPlayDeltaMs": play["deltaMs"] if play else None,
        "retireWall": retire.get("wall") if retire else None,
        "retireOffsetMs": (float(retire["wall"]) - wall) if retire and wall is not None else None,
        "retireReadyState": retire.get("readyState") if retire else None,
        "retirements": len(retires),
        "phase": failure.get("phase") or report.get("phase"),
        "handoff": handoff,
        "errorText": str((failure.get("failure") or {}).get("errorText") or ""),
    }


def scan_report(report: dict[str, Any], source: str = "") -> list[dict[str, Any]]:
    rows = []
    for failure in report.get("requestFailures") or []:
        if is_cancellation(failure):
            rows.append(match_cancellation(report, failure, source))
    return rows


def scan_file(path: Path) -> list[dict[str, Any]]:
    report = json.loads(path.read_text())
    if not isinstance(report, dict):
        raise ValueError(f"{path}: report is not a JSON object")
    return scan_report(report, source=str(path))


def scan_paths(paths: Iterable[Path]) -> list[dict[str, Any]]:
    files = []
    for path in paths:
        if path.is_dir():
            files.extend(sorted(path.glob("*.json")))
        else:
            files.append(path)
    rows = []
    for path in files:
        rows.extend(scan_file(path))
    rows.sort(key=lambda r: (r["source"], r["wall"] if r["wall"] is not None else 0))
    return rows


def fmt(value: Any, suffix: str = "") -> str:
    if value is None:
        return "-"
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    return f"{value}{suffix}"


def render_table(rows: list[dict[str, Any]]) -> str:
    header = ("source", "wall", "blob", "deck", "visibility", "lastPlay", "retire", "phase", "context")
    lines = []
    for row in rows:
        handoff = row.get("handoff") or {}
        context = "-"
        if handoff:
            context = f"{handoff['type']}:{handoff.get('phase') or '?'}@{fmt(handoff.get('deltaMs'), 'ms')}"
        media = fmt(row["lastPlayMediaTime"]) + "s" if row["lastPlayMediaTime"] is not None else "?"
        last_play = (f"{fmt(row['lastPlayWall'])}ms({media},+{fmt(row['lastPlayDeltaMs'])}ms)"
                     if row["lastPlayWall"] is not None else "none")
        lines.append((
            row["source"],
            fmt(row["wall"]),
            row["blob"],
            row["deck"] or "-",
            f"{row['visibility']}(w={fmt(row['weight'])})" if row["visibility"] != "unknown" else "unknown",
            last_play,
            (f"{fmt(row['retireOffsetMs'], 'ms')}" if row["retireOffsetMs"] is not None else "none"),
            str(row["phase"] or "-"),
            context,
        ))
    widths = [max(len(str(line[i])) for line in [header, *lines]) for i in range(len(header))]
    out = ["  ".join(str(h).ljust(w) for h, w in zip(header, widths))]
    out.append("  ".join("-" * w for w in widths))
    for line in lines:
        out.append("  ".join(str(c).ljust(w) for c, w in zip(line, widths)))
    return "\n".join(out)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("reports", nargs="+", type=Path, help="playback report JSON files")
    parser.add_argument("--json", action="store_true", help="emit rows as JSON instead of a table")
    args = parser.parse_args(argv)
    rows = scan_paths(args.reports)
    if args.json:
        json.dump(rows, sys.stdout, indent=2)
        sys.stdout.write("\n")
    else:
        print(render_table(rows) if rows else "no cancellations found")
        summary = {}
        for row in rows:
            summary[row["visibility"]] = summary.get(row["visibility"], 0) + 1
        if rows:
            print(f"\n{len(rows)} cancellation(s): " + ", ".join(f"{k}={v}" for k, v in sorted(summary.items())))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
