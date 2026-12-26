#!/usr/bin/env python3
"""Build a private, local space page: one preview per photo session, from the private Live Photos root.

A session is a run of captures with no gap longer than ``--gap-minutes``. A clip is used only if the public-demo
rules pass it, its sharing sensitivity is rated low or moderate, no person is tagged, its sound was screened without
speech or flags, its ``--music`` verdict (written by ``screen_music.py``) heard no music and no speech, and it is
not listed in ``--exclude``. Both files are required. Tags and the sound classifier miss things, so look at the contact sheet and
listen before showing anyone. The output is self-contained and opens from ``file://``; it holds nothing but the page.
The list of clips used names private files, so it is written only to the new file ``--record`` names, which must
be outside ``--out``'s parent folder: serving or syncing that folder cannot carry it. It is written after the page is
in place; if it cannot be written the page is removed. Choose a folder that is not shared or synced.
``--out`` must be new or empty: a build is staged beside it and moved into place only when it is complete.
"""
from __future__ import annotations

import argparse
import base64
import json
import math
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
from tools.publishing.sound_classify import SPEECH_CONFIDENCE_LIMIT

WIDTH, HEIGHT = 240, 320
SHAREABLE = ("low", "moderate")
# Smooth hue-preserving C1 highlight shoulder for session previews: pixels whose brightest channel
# m = max(r, g, b) is at most HIGHLIGHT_KNEE pass unchanged, and brighter pixels scale all three channels
# together by f(m) / m so m rolls smoothly to HIGHLIGHT_CAP. Scaling by the brightest channel keeps hue
# and saturation intact while bounding every output channel at or below HIGHLIGHT_CAP (164). At the space
# page's direct projection strength (0.95 * 0.55 = 0.5225), sRGB 164 draws at 0.336 sRGB (relative luminance
# 0.092 < 0.10, leaving headroom under the 0.10 flash-transition threshold across H.264 rounding), so turning
# past high-contrast footage or cube-edge seams does not trip the flash limiter while dark and midtone
# sessions stay at full strength. The limiter itself is unchanged.
HIGHLIGHT_KNEE = 100
HIGHLIGHT_CAP = 164

# Names from the sound classifier's own list (version 1). Non-voice body sounds (breathing, coughing, sneezing,
# footsteps) are not listed: they carry no words and no recognisable voice.
VOICE_LABELS = frozenset("""
speech shout yell battle_cry children_shouting screaming whispering laughter baby_laughter giggling snicker belly_laugh
chuckle_chortle crying_sobbing baby_crying sigh chatter crowd babble cheering booing
""".split())
MUSIC_LABELS = frozenset("""
music singing choir_singing yodeling rapping humming whistling
plucked_string_instrument guitar electric_guitar bass_guitar acoustic_guitar steel_guitar_slide_guitar
guitar_tapping guitar_strum banjo sitar mandolin zither ukulele keyboard_musical piano electric_piano organ
electronic_organ hammond_organ synthesizer harpsichord percussion drum_kit drum snare_drum bass_drum timpani tabla
cymbal hi_hat tambourine rattle_instrument gong mallet_percussion marimba_xylophone glockenspiel vibraphone steelpan
orchestra brass_instrument french_horn trumpet trombone bowed_string_instrument violin_fiddle cello double_bass
wind_instrument flute saxophone clarinet oboe bassoon harp harmonica accordion bagpipes didgeridoo shofar theremin
singing_bowl disc_scratching bell church_bell cowbell tuning_fork chime wind_chime ringtone
""".split())
# The most confidence any one music label may reach in any window and still count as unheard.
MUSIC_CONFIDENCE_LIMIT = 0.15


def gap_length(value: str) -> float:
    """``--gap-minutes``: a finite number of minutes, zero or more."""
    minutes = float(value)
    if not math.isfinite(minutes) or minutes < 0:
        raise argparse.ArgumentTypeError("must be a finite number of minutes, zero or more")
    return minutes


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
    privacy = record["analysis"].get("privacy")
    if not isinstance(privacy, dict) or privacy.get("sharing_sensitivity") not in SHAREABLE:
        return False
    people = record["analysis"].get("people")
    if not isinstance(people, dict) or people.get("count") != "0":
        return False
    if people.get("faces_visible") is not False or people.get("minors_apparent") is not False:
        return False
    return (isinstance(transcript, dict) and transcript.get("screened") is True
            and transcript.get("has_audio") is True and transcript.get("speech") is False
            and transcript.get("flags") == [] and transcript.get("low_confidence") is False)


def read_holds(path: pathlib.Path) -> set[str]:
    """Held uuids, case-folded. A token that is not a uuid is refused: it may be a hold that would be missed."""
    tokens = path.read_text(encoding="utf-8-sig").split()
    bad = sum(not demo.tag_clips.UUID_RE.fullmatch(token) for token in tokens)
    if bad:
        raise SystemExit(f"--exclude has {bad} entries that are not clip uuids; nothing was built")
    return {token.casefold() for token in tokens}


def sound_clear(verdict) -> bool:
    """True only for a verdict that analysed at least one window and heard neither music nor a voice.

    A voice is held even when the transcript screen passed the clip: either screen hearing it is enough. Every
    label is judged again from ``tops`` and ``peaks``; a verdict file without both was written by an older screen.
    """
    if not isinstance(verdict, dict):
        return False
    tops, peaks = verdict.get("tops"), verdict.get("peaks")
    if not (isinstance(tops, dict) and tops and isinstance(peaks, dict) and peaks):
        return False
    if (VOICE_LABELS | MUSIC_LABELS) & tops.keys():
        return False
    for label, peak in peaks.items():
        if type(peak) not in (int, float) or not 0 <= peak <= 1:
            return False
        if label in VOICE_LABELS and peak > SPEECH_CONFIDENCE_LIMIT:
            return False
        if label in MUSIC_LABELS and peak > MUSIC_CONFIDENCE_LIMIT:
            return False
    return (type(verdict.get("windows")) is int and verdict["windows"] >= 1
            and type(verdict.get("music")) is int and verdict["music"] == 0
            and type(verdict.get("speech")) is int and verdict["speech"] == 0
            and type(verdict.get("max_speech")) in (int, float)
            and 0 <= verdict["max_speech"] <= SPEECH_CONFIDENCE_LIMIT)


def read_music(path: pathlib.Path) -> set[str]:
    """Case-folded uuids whose verdict heard no music or speech. Every other clip, listed or not, is held."""
    verdicts = demo.load_record(path)
    if not isinstance(verdicts, dict):
        raise SystemExit("--music must be a verdict file written by screen_music.py; nothing was built")
    clear = {name.casefold() for name, verdict in verdicts.items() if sound_clear(verdict)}
    return clear - {name.casefold() for name, verdict in verdicts.items() if not sound_clear(verdict)}


def eligible_sessions(root: pathlib.Path, held: set[str], options, gap_minutes: float):
    """(originals by name, each session's clips that pass every screen but music, dated, undated, unreadable counts)."""
    originals, timed, undated, unreadable = {}, [], 0, 0
    for tag_path in sorted((root / "analysis" / "tags").glob("*.json")):
        name = tag_path.stem
        original = demo.original_path(root, name) if demo.tag_clips.UUID_RE.fullmatch(name) else None
        if original is None:
            continue
        try:
            when = capture_time(original)
        except demo.Failure:
            unreadable += 1
            continue
        if when is None:
            undated += 1
            continue
        originals[name] = original
        timed.append((when, name))
    sessions = [[name for name in members if name.casefold() not in held and screened(
        demo.load_record(root / "analysis" / "tags" / f"{name}.json"),
        demo.load_record(root / "analysis" / "audio" / f"{name}.json"), options)]
        for members in group_sessions(timed, gap_minutes)]
    return originals, sessions, len(timed), undated, unreadable


def spread(items: list, limit: int) -> list:
    """At most ``limit`` items, evenly spaced through the session."""
    if len(items) <= limit:
        return items
    return [items[i * len(items) // limit] for i in range(limit)]


def highlight_shoulder_chain(src: str, dst: str) -> str:
    """FFmpeg filtergraph for the hue-preserving C1 highlight roll-off on [0, 255] -> [0, HIGHLIGHT_CAP].

    Computes ``m = max(r, g, b)`` per pixel and multiplies all three channels by ``f(m) / m``, keeping
    channel ratios intact while capping every channel at ``HIGHLIGHT_CAP``.
    """
    span = 255 - HIGHLIGHT_KNEE
    head = HIGHLIGHT_CAP - HIGHLIGHT_KNEE
    num = span * head
    den = span - head
    scale = (f"if(lte(val,{HIGHLIGHT_KNEE}),255,"
             f"round(255*({HIGHLIGHT_KNEE}+(val-{HIGHLIGHT_KNEE})/"
             f"(1+(val-{HIGHLIGHT_KNEE})*{den}/{num}))/val))")
    return (f"[{src}]format=gbrp,extractplanes=r+g+b[sr0][sg0][sb0];"
            f"[sr0]split=2[sr1][sr2];[sg0]split=2[sg1][sg2];[sb0]split=2[sb1][sb2];"
            f"[sr1][sg1]blend=all_mode=lighten[srg];"
            f"[srg][sb1]blend=all_mode=lighten,lut=y='{scale}',split=3[skr][skg][skb];"
            f"[sr2][skr]blend=all_mode=multiply[sro];"
            f"[sg2][skg]blend=all_mode=multiply[sgo];"
            f"[sb2][skb]blend=all_mode=multiply[sbo];"
            f"[sgo][sbo][sro]mergeplanes=0x001020:gbrp,format=yuv420p[{dst}]")


def encode_session(originals: list[pathlib.Path], destination: pathlib.Path) -> None:
    command = ["ffmpeg", "-v", "error", "-y", "-nostdin"]
    for original in originals:
        command += ["-i", str(original)]
    chains, pads = [], ""
    for i in range(len(originals)):
        chains.append(f"[{i}:v:0]scale={WIDTH}:{HEIGHT}:force_original_aspect_ratio=increase,"
                      f"crop={WIDTH}:{HEIGHT},fps=24,format=gbrp,setsar=1[v{i}]")
        chains.append(f"[{i}:a:0]aresample=48000,aformat=channel_layouts=mono[a{i}]")
        pads += f"[v{i}][a{i}]"
    chains.append(f"{pads}concat=n={len(originals)}:v=1:a=1[vraw][a]")
    chains.append(highlight_shoulder_chain("vraw", "v"))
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


def resolve_record(value: pathlib.Path, out: pathlib.Path) -> pathlib.Path:
    """``--record``: a new file that names private clips, never anywhere under the folder that holds ``--out``.

    Returns the resolved path, so a link cannot lead the write back beside the page. Ignored if inside any checkout,
    refused inside a Photos library, and never written over an earlier record.
    """
    if os.path.lexists(value.expanduser()):
        raise SystemExit("--record already exists; name a new file, earlier records are left as they are")
    try:
        record = resolve_private_root(value)
    except SystemExit as refusal:
        raise SystemExit(str(refusal).replace("--root", "--record")) from None
    if is_within(record, out.parent):
        raise SystemExit("--record must be outside the folder that holds --out")
    return record


def write_record(record: pathlib.Path, selection: dict) -> None:
    """Create ``record`` and fill it. A partial file is removed; an existing one is never touched."""
    handle = record.open("x", encoding="utf-8")
    try:
        with handle:
            handle.write(json.dumps(selection, indent=1))
    except BaseException:
        record.unlink(missing_ok=True)
        raise


def write_generation(out: pathlib.Path, root: pathlib.Path, sessions: list[list[pathlib.Path]], note: str,
                     selection: dict, record: pathlib.Path) -> None:
    """Build everything in a staging folder beside ``out`` and move it into place only when it is complete.

    ``record`` is written last, so a build that stops partway leaves no list of private clips behind.
    """
    record = resolve_record(record, out)
    record.parent.mkdir(parents=True, exist_ok=True)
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
        shutil.rmtree(staging / "previews")  # the page plays the copies inside space-data.js
        os.replace(staging, out)
        try:
            write_record(record, selection)
        except BaseException:
            shutil.rmtree(out)  # this run's own page; a page without its record is not a finished build
            raise
    finally:
        if staging.exists():
            shutil.rmtree(staging)  # only ever this run's own unfinished output


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--root", type=pathlib.Path, required=True)
    parser.add_argument("--out", type=pathlib.Path, required=True)
    parser.add_argument("--record", type=pathlib.Path, required=True,
                        help="new private file for the list of clips used, outside the folder that holds --out")
    parser.add_argument("--exclude", type=pathlib.Path, required=True,
                        help="file of private clip uuids to hold, one per line; may be empty")
    parser.add_argument("--music", type=pathlib.Path, required=True, help="verdict file written by screen_music.py")
    parser.add_argument("--gap-minutes", type=gap_length, default=60)
    parser.add_argument("--clips-per-session", type=int, default=6)
    parser.add_argument("--dry-run", action="store_true", help="print counts only")
    args = parser.parse_args(argv)
    if args.clips_per_session < 1:
        parser.error("--clips-per-session must be at least 1")
    root = resolve_private_root(args.root)
    out = resolve_out(args.out, root)
    record = resolve_record(args.record, out)
    if is_within(record, root):
        raise SystemExit("--record must be outside the private root")
    held = read_holds(args.exclude)
    clear = read_music(args.music)
    options = demo.build_parser().parse_args(["--root", str(root), "--out", str(out)])

    originals, sessions, dated, undated, unreadable = eligible_sessions(root, held, options, args.gap_minutes)
    kept = []
    for members in sessions:
        clips = [name for name in members if name.casefold() in clear]
        if clips:
            kept.append(spread(clips, args.clips_per_session))
    counts = {"gap_minutes": args.gap_minutes, "clips_dated": dated, "clips_undated": undated,
              "clips_unreadable": unreadable,
              "sessions_found": len(sessions), "sessions_shown": len(kept),
              "sessions_with_nothing_eligible": len(sessions) - len(kept),
              "clips_shown": sum(map(len, kept))}
    print(json.dumps(counts, indent=1))
    if args.dry_run:
        return 0

    note = (f"Private. {len(kept)} of {len(sessions)} sessions; the rest have no clip that passed the privacy, "
            "people, speech and music screens.")
    write_generation(out, root, [[originals[name] for name in clips] for clips in kept], note,
                     {**counts, "sessions": kept}, record)
    return 0


if __name__ == "__main__":
    sys.exit(main())
