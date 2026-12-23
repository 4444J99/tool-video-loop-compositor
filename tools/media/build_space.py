#!/usr/bin/env python3
"""Build a private, local space page: one preview per photo session, from the private Live Photos root.

A session is a run of captures with no gap longer than ``--gap-minutes``. A clip is used only if the public-demo
rules pass it, no person is tagged, its sound was screened without speech or flags, and it is not listed in
``--exclude``. Music is not screened; hold clips with unconfirmed music through ``--exclude``. Tags miss things,
so look at the contact sheet before showing anyone. The output is self-contained and opens from ``file://``.
``--out`` must be new or empty: a build is staged beside it and moved into place only when it is complete.
"""
from __future__ import annotations

import argparse
import base64
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime

from simvltanea.browser import space_files
from simvltanea.media_metadata import BITEXACT_ARGS, STRIP_METADATA_ARGS, metadata_problem
from tools.media import build_public_demo as demo
from tools.media.private_root import is_within, resolve_private_root

WIDTH, HEIGHT = 240, 320


def capture_time(original: pathlib.Path) -> datetime | None:
    tags = demo.run_ffprobe(original).get("format", {}).get("tags", {})
    value = tags.get("com.apple.quicktime.creationdate") or tags.get("creation_time")
    if not value:
        return None
    for pattern in ("%Y-%m-%dT%H:%M:%S%z", "%Y-%m-%dT%H:%M:%S.%f%z"):
        try:
            return datetime.strptime(value, pattern)
        except ValueError:
            pass
    return None


def group_sessions(timed: list[tuple[datetime, str]], gap_minutes: float) -> list[list[str]]:
    """Names in capture order, split wherever the gap exceeds ``gap_minutes``."""
    sessions: list[list[str]] = []
    previous = None
    for when, name in sorted(timed):
        if previous is None or (when - previous).total_seconds() > gap_minutes * 60:
            sessions.append([])
        sessions[-1].append(name)
        previous = when
    return sessions


def screened(record, transcript, options) -> bool:
    """True only when every field that could hold a person or speech says, explicitly, that there is none."""
    if demo.exclusion_reasons(record, options):
        return False
    people = record["analysis"].get("people")
    if not isinstance(people, dict) or people.get("count") != "0":
        return False
    if people.get("faces_visible") is not False or people.get("minors_apparent") is not False:
        return False
    return (isinstance(transcript, dict) and transcript.get("screened") is True
            and transcript.get("has_audio") is True and transcript.get("speech") is False
            and transcript.get("flags") == [] and transcript.get("low_confidence") is False)


def spread(items: list, limit: int) -> list:
    """At most ``limit`` items, evenly spaced through the session."""
    if len(items) <= limit:
        return items
    return [items[i * len(items) // limit] for i in range(limit)]


def encode_session(originals: list[pathlib.Path], destination: pathlib.Path) -> None:
    command = ["ffmpeg", "-v", "error", "-y", "-nostdin"]
    for original in originals:
        command += ["-i", str(original)]
    chains, pads = [], ""
    for i in range(len(originals)):
        chains.append(f"[{i}:v:0]scale={WIDTH}:{HEIGHT}:force_original_aspect_ratio=increase,"
                      f"crop={WIDTH}:{HEIGHT},fps=24,format=yuv420p,setsar=1[v{i}]")
        chains.append(f"[{i}:a:0]aresample=48000,aformat=channel_layouts=mono[a{i}]")
        pads += f"[v{i}][a{i}]"
    chains.append(f"{pads}concat=n={len(originals)}:v=1:a=1[v][a]")
    command += ["-filter_complex", ";".join(chains), "-map", "[v]", "-map", "[a]",
                *STRIP_METADATA_ARGS, "-c:v", "libx264", "-preset", "veryfast", "-crf", "31", "-threads", "2",
                "-c:a", "aac", "-b:a", "64k", *BITEXACT_ARGS, "-movflags", "+faststart", str(destination)]
    subprocess.run(command, check=True, timeout=600)
    if metadata_problem(destination, demo.run_ffprobe(destination)):
        raise SystemExit("a preview still carries metadata; nothing was published to --out")


def resolve_out(value: pathlib.Path, root: pathlib.Path) -> pathlib.Path:
    """Private output only: outside the private root and any Photos library, and ignored if inside any checkout."""
    try:
        out = resolve_private_root(value)
    except SystemExit as refusal:
        raise SystemExit(str(refusal).replace("--root", "--out")) from None
    if is_within(out, root):
        raise SystemExit("--out must be outside the private root")
    if out.exists() and (not out.is_dir() or any(out.iterdir())):
        raise SystemExit("--out must be a new or empty folder; earlier builds are left as they are")
    return out


def write_generation(out: pathlib.Path, root: pathlib.Path, sessions: list[list[pathlib.Path]], note: str,
                     selection: dict) -> None:
    """Build everything in a staging folder beside ``out`` and move it into place only when it is complete."""
    out.parent.mkdir(parents=True, exist_ok=True)
    staging = pathlib.Path(tempfile.mkdtemp(prefix=f".{out.name}.building-", dir=out.parent))
    try:
        resolve_out(staging, root)
        (staging / "previews").mkdir()
        payload = []
        for number, originals in enumerate(sessions, 1):
            preview = staging / "previews" / f"session-{number:03d}.mp4"
            encode_session(originals, preview)
            payload.append({"media": base64.b64encode(preview.read_bytes()).decode("ascii")})
        for filename, content in space_files().items():
            (staging / filename).write_bytes(content)
        (staging / "space-data.js").write_text(
            "globalThis.SPACE_DATA=" + json.dumps({"note": note, "sessions": payload}) + ";\n", encoding="utf-8")
        (staging / "selection.private.json").write_text(json.dumps(selection, indent=1), encoding="utf-8")
        os.replace(staging, out)
    finally:
        if staging.exists():
            shutil.rmtree(staging)  # only ever this run's own unfinished output


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--root", type=pathlib.Path, required=True)
    parser.add_argument("--out", type=pathlib.Path, required=True)
    parser.add_argument("--exclude", type=pathlib.Path, help="file of private clip uuids to hold, one per line")
    parser.add_argument("--gap-minutes", type=float, default=60)
    parser.add_argument("--clips-per-session", type=int, default=6)
    parser.add_argument("--dry-run", action="store_true", help="print counts only")
    args = parser.parse_args(argv)
    if args.clips_per_session < 1:
        parser.error("--clips-per-session must be at least 1")
    root = resolve_private_root(args.root)
    out = resolve_out(args.out, root)
    held = set(args.exclude.read_text(encoding="utf-8").split()) if args.exclude else set()
    options = demo.build_parser().parse_args(["--root", str(root), "--out", str(out)])

    originals, timed, undated = {}, [], 0
    for tag_path in sorted((root / "analysis" / "tags").glob("*.json")):
        name = tag_path.stem
        original = demo.original_path(root, name) if demo.tag_clips.UUID_RE.fullmatch(name) else None
        if original is None:
            continue
        when = capture_time(original)
        if when is None:
            undated += 1
            continue
        originals[name] = original
        timed.append((when, name))

    sessions = group_sessions(timed, args.gap_minutes)
    kept = []
    for members in sessions:
        clips = [name for name in members if name not in held and screened(
            demo.load_record(root / "analysis" / "tags" / f"{name}.json"),
            demo.load_record(root / "analysis" / "audio" / f"{name}.json"), options)]
        if clips:
            kept.append(spread(clips, args.clips_per_session))
    counts = {"gap_minutes": args.gap_minutes, "clips_dated": len(timed), "clips_undated": undated,
              "sessions_found": len(sessions), "sessions_shown": len(kept),
              "sessions_with_nothing_eligible": len(sessions) - len(kept),
              "clips_shown": sum(map(len, kept))}
    print(json.dumps(counts, indent=1))
    if args.dry_run:
        return 0

    note = (f"Private. {len(kept)} of {len(sessions)} sessions; the rest have no clip that passed the people and "
            "speech screen. Not screened for music.")
    write_generation(out, root, [[originals[name] for name in clips] for clips in kept], note,
                     {**counts, "sessions": kept})
    return 0


if __name__ == "__main__":
    sys.exit(main())
