#!/usr/bin/env python3
"""Account for every clip of the album: tagged, screened out (by which rule) or untagged (and why).

The public manifest lists the tagged clips but no denominator. This report supplies it from the
inventories under the private Live Photos root, read-only:

  album-ids.json            the album inventory (Photos media item ids), from export_photos_album
  originals/<uuid>/.done    export receipts; only their existence is read
  export-manifest.jsonl     one line per exported item; only its ``uuid`` is read
  analysis/tags/<uuid>.json tag records from tag_clips
  analysis/failed/<uuid>.json, analysis/batches/*.json, analysis/ledger.jsonl   tagging progress

Every source clip (the union of those inventories, compared by upper-case UUID) lands in exactly one
bucket, so ``tagged + screened_out + untagged == source_clips``:

  tagged          a tag record that passes every public-demo rule and has its original on disk
  screened_out    a tag record excluded by a rule of ``build_public_demo`` (the first that applies,
                  in its order; ``flag_hits_not_exclusive`` counts every rule that applied)
  untagged        no tag record, by cause:
                    not_exported             in the album, no export receipt yet
                    frame_extraction_failed  a marker in analysis/failed/ (never retried by itself)
                    awaiting_batch           uploaded in a batch that has not been collected
                    not_yet_submitted        exported, never sent for tagging

The exclusion rules take the same ``--no-exclude-...`` options as ``build_public_demo``.

With ``--library DIR`` (or ``--manifest FILE``) the public manifest is checked too: every clip it
lists must carry at least one keyword, mood, shot or palette value. A clip without tags FAILS the
run (exit 1) and is listed by its public 12-hex id. An entry without a valid public id cannot be
checked, so it fails the run too; it is counted, never echoed.

Only ids are reported: album UUIDs of the untagged clips and public ids of untagged manifest clips.
No file path, file name, caption, tag, GPS or EXIF value is read into the report or printed.
``--counts-only`` leaves the ids out too. The report is private: keep it beside the root, not in Git.

Run:   python3 -m tools.media.tag_coverage --root /path/to/live-photos [--library /path/to/public-demo]
Exit:  0 every clip accounted for and the manifest fully tagged, 1 the manifest lists an untagged clip
       or an entry without a valid id, 2 bad arguments, a refused --root or an unreadable manifest, 5 a local file error (type only, no path).
"""
from __future__ import annotations

import argparse
import json
import pathlib
import sys

from tools.media import build_public_demo as demo
from tools.media import reconcile_library
from tools.media import tag_clips
from tools.media.private_root import resolve_private_root

SCHEMA = "simvltanea.tag-coverage/1"
UNTAGGED_CAUSES = ("not_exported", "frame_extraction_failed", "awaiting_batch", "not_yet_submitted")
EXIT_UNTAGGED_IN_MANIFEST, EXIT_BAD_INPUT, EXIT_IO_ERROR = 1, 2, 5
DEFAULT_RULES = {f"exclude_{rule}": True for rule in
                 ("needs_review", "unsafe", "document_or_screen", "license_plate", "location_identifiable",
                  "readable_text")}


class InputError(Exception):
    """An input that cannot be read. The message names the kind of input, never its path."""


def _uuid(value) -> str | None:
    return value.upper() if isinstance(value, str) and tag_clips.UUID_RE.fullmatch(value) else None


def _json(path: pathlib.Path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def album_uuids(root: pathlib.Path) -> tuple[set[str] | None, int]:
    """(UUIDs in the album inventory, malformed entries). ``None`` when there is no readable inventory."""
    path = root / "album-ids.json"
    if not path.exists():
        return None, 0
    data = _json(path)
    if not isinstance(data, list):
        return None, 1
    uuids = {reconcile_library.uuid_of(item) for item in data
             if isinstance(item, str) and reconcile_library.PHOTOS_ID_RE.fullmatch(item)}
    return uuids, sum(1 for item in data if not (isinstance(item, str)
                                                and reconcile_library.PHOTOS_ID_RE.fullmatch(item)))


def exported_uuids(root: pathlib.Path) -> tuple[dict[str, str], int]:
    """(upper-case UUID -> UUID as named on disk, for every exported clip; malformed manifest lines)."""
    found: dict[str, str] = {}
    originals = root / "originals"
    if originals.is_dir():
        for receipt in originals.glob("*/.done"):
            key = _uuid(receipt.parent.name)
            if key:
                found.setdefault(key, receipt.parent.name)
    malformed = 0
    manifest = root / "export-manifest.jsonl"
    if manifest.exists():
        for line in manifest.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            try:
                entry = json.loads(line)
            except ValueError:
                malformed += 1
                continue
            raw = entry.get("uuid") if isinstance(entry, dict) else None
            key = _uuid(raw)
            if key:
                found.setdefault(key, raw)
            else:
                malformed += 1
    return found, malformed


def named_files(folder: pathlib.Path) -> dict[str, pathlib.Path]:
    """Upper-case UUID -> ``<uuid>.json`` under ``folder``; other names are ignored."""
    if not folder.is_dir():
        return {}
    return {key: path for path in folder.glob("*.json") if (key := _uuid(path.stem))}


def batch_uuids(root: pathlib.Path) -> tuple[set[str], int]:
    """(UUIDs uploaded in a batch that has no ledger line yet, unreadable batch records)."""
    collected = tag_clips.ledger_batches(root)
    uuids, unreadable = set(), 0
    folder = root / "analysis" / "batches"
    for path in sorted(folder.glob("*.json")) if folder.is_dir() else ():
        if not tag_clips.BATCH_ID_RE.fullmatch(path.stem) or path.stem in collected:
            continue
        meta = _json(path)
        listed = meta.get("uuids") if isinstance(meta, dict) else None
        if not isinstance(listed, list):
            unreadable += 1
            continue
        uuids.update(key for item in listed if (key := _uuid(item)))
    return uuids, unreadable


def coverage(root: pathlib.Path, options=None) -> dict:
    """Bucket every source clip under ``root``. The result holds counts and album UUIDs only."""
    options = options or argparse.Namespace(**DEFAULT_RULES)
    known_album, malformed_album = album_uuids(root)
    album = known_album or set()
    exported, malformed_export = exported_uuids(root)
    tags = named_files(root / "analysis" / "tags")
    failed = named_files(root / "analysis" / "failed")
    waiting, unreadable_batches = batch_uuids(root)
    sources = album | set(exported) | set(tags)

    tagged = 0
    screened = {reason: 0 for reason in demo.REASONS}
    flag_hits = {reason: 0 for reason in demo.REASONS}
    untagged: dict[str, list[str]] = {cause: [] for cause in UNTAGGED_CAUSES}
    for key in sorted(sources):
        if key in tags:
            reasons = demo.exclusion_reasons(demo.load_record(tags[key]), options)
            # the builder looks the original up by the tag record's own spelling; so must this report
            if not reasons and demo.original_path(root, tags[key].stem) is None:
                reasons = ["missing_original"]
            if reasons:
                screened[reasons[0]] += 1
                for reason in reasons:
                    flag_hits[reason] += 1
            else:
                tagged += 1
        elif key in failed:
            untagged["frame_extraction_failed"].append(key)
        elif key in waiting:
            untagged["awaiting_batch"].append(key)
        elif key in exported:
            untagged["not_yet_submitted"].append(key)
        else:
            untagged["not_exported"].append(key)

    screened_total = sum(screened.values())
    untagged_ids = sorted(key for ids in untagged.values() for key in ids)
    return {
        "schema": SCHEMA,
        "source_clips": len(sources),
        "inventories": {"album_items": len(album), "exported": len(exported), "tag_records": len(tags),
                        "not_in_album": len(sources - album) if known_album is not None else 0},
        "tagged": tagged,
        "screened_out": screened_total,
        "untagged": len(untagged_ids),
        "screened_out_by_rule": screened,
        "flag_hits_not_exclusive": flag_hits,
        "untagged_by_cause": {cause: len(ids) for cause, ids in untagged.items()},
        "untagged_ids": untagged_ids,
        "malformed_inputs": {"album": malformed_album, "export_manifest": malformed_export,
                             "batches": unreadable_batches},
    }


def manifest_check(path: pathlib.Path) -> dict:
    """Clip counts of a public manifest and the public ids of clips that carry no tags."""
    data = _json(path)
    if not isinstance(data, dict) or data.get("schema") != demo.SCHEMA or not isinstance(data.get("clips"), list):
        raise InputError(f"library manifest is missing or is not a {demo.SCHEMA} manifest")
    untagged, malformed, count = [], 0, 0
    for clip in data["clips"]:
        clip_id = clip.get("id") if isinstance(clip, dict) else None
        if not (isinstance(clip_id, str) and reconcile_library.CLIP_ID_RE.fullmatch(clip_id)):
            malformed += 1
            continue
        count += 1
        if not reconcile_library.tagged(clip.get("tags")):
            untagged.append(clip_id)
    return {"clips": count, "tagged": count - len(untagged), "untagged": len(untagged),
            "untagged_ids": sorted(untagged), "malformed": malformed}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--root", type=pathlib.Path, required=True, help="private Live Photos root (read-only)")
    where = parser.add_mutually_exclusive_group()
    where.add_argument("--library", type=pathlib.Path, help="public demo directory holding manifest.json")
    where.add_argument("--manifest", type=pathlib.Path, help="a public manifest.json file")
    parser.add_argument("--counts-only", action="store_true", help="report counts, without any id")
    toggle = argparse.BooleanOptionalAction
    for option in DEFAULT_RULES:
        parser.add_argument("--" + option.replace("_", "-"), action=toggle, default=True)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        try:
            root = resolve_private_root(args.root)
        except SystemExit as refused:  # a refused root is bad input, not an untagged manifest clip (exit 1)
            print(f"cannot report coverage: {refused}", file=sys.stderr)
            return EXIT_BAD_INPUT
        if not root.is_dir():
            print("cannot report coverage: --root is not a directory.", file=sys.stderr)
            return EXIT_BAD_INPUT
        report = coverage(root, args)
        manifest = args.manifest or (args.library / "manifest.json" if args.library else None)
        if manifest is not None:
            report["public_manifest"] = manifest_check(manifest)
    except InputError as error:
        print(f"cannot report coverage: {error}.", file=sys.stderr)
        return EXIT_BAD_INPUT
    except (OSError, UnicodeError) as exc:  # the message and filename can hold private paths: type only
        print(f"local file error ({type(exc).__name__}).", file=sys.stderr)
        return EXIT_IO_ERROR
    if args.counts_only:
        report.pop("untagged_ids")
        report.get("public_manifest", {}).pop("untagged_ids", None)
    print(json.dumps(report, indent=1, sort_keys=True))
    public = report.get("public_manifest", {})
    problems = []
    if public.get("untagged"):
        problems.append(f"{public['untagged']} clip(s) without tags")
    if public.get("malformed"):
        problems.append(f"{public['malformed']} entr(y/ies) without a valid id, whose tags cannot be checked")
    if problems:
        print(f"FAILED: the public manifest lists {' and '.join(problems)}.", file=sys.stderr)
        return EXIT_UNTAGGED_IN_MANIFEST
    return 0


if __name__ == "__main__":
    sys.exit(main())
