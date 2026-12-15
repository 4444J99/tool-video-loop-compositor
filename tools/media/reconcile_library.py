#!/usr/bin/env python3
"""Reconcile tagged proxy ids against the album inventory and report every unmatched input.

A person's own library reaches the Studio in pieces that are written at different times and can
drift apart: the album inventory (the Photos media item ids of an album, ``album-ids.json`` as
``export_photos_album`` writes it), the import index (``photos_index.json`` beside a Mac app
library: Photos id -> clip id, plus the ids it refused), the proxy library itself
(``library/manifest.json``, schema ``simvltanea.public-demo/1``, whose clips carry their tags) and
the private tag records (``analysis/tags/<uuid>.json`` from ``tag_clips``). This tool reads them,
never writes, and reports what does not line up:

  manifest_clips_not_in_index   a proxy in the library that no imported album item accounts for
  index_clips_not_in_manifest   an import the index records whose proxy is missing from the library
  index_items_not_in_album      an import whose Photos item is not in the album inventory
  skipped_items_not_in_album    a refusal recorded for a Photos item that is not in the album
  tag_records_not_in_album      a tag record whose clip is not in the album inventory
  untagged_manifest_clips       a proxy with no usable tag (no keyword, mood, shot or palette)
  export_items_not_in_album     an export-manifest.jsonl item whose Photos id is not in the album inventory
  export_failed_items           an album item with a line in export-failures.jsonl and no completed export
  exported_items_untagged       an exported album item with no tag record (needs --tags)
  malformed_inputs              ids or entries that are not in the expected shape

Album items that are simply not imported yet are counted under ``pending``, not as unmatched: with
``--visible`` imports only the clips a demo shows are requested, so most of an album is expected
to be absent. ``--require-complete`` makes them count as well.

A private export root (``export_photos_album`` and ``tag_clips``) holds no ``photos_index.json``: give
``--export-manifest ROOT/export-manifest.jsonl`` and/or ``--export-failures ROOT/export-failures.jsonl``
(with ``--tags``) instead of ``--index`` and ``--library``. Give each log only when the file exists: the
exporter writes ``export-failures.jsonl`` after the first failed attempt, so a clean root has none (and a
root where every attempt failed has no manifest). A log named but missing is an unreadable input (exit 2).
The report then carries an ``export`` block of
exact counts (album, exported, failed, tagged, exported but untagged, tagged but not in the album,
unattempted) and the unattempted album items count as unmatched only with ``--require-complete``.

Only ids are reported (Photos ids, tag-record UUIDs and public 12-hex clip ids), never names,
captions, tags or paths. ``--counts-only`` leaves the ids out too.

Run:   python3 -m tools.media.reconcile_library --album ROOT/album-ids.json --index LIB/photos_index.json \\
           --library LIB/library [--tags ROOT/analysis/tags]
       python3 -m tools.media.reconcile_library --album ROOT/album-ids.json --export-manifest ROOT/export-manifest.jsonl \\
           --export-failures ROOT/export-failures.jsonl --tags ROOT/analysis/tags
Exit:  0 everything matched, 1 unmatched inputs reported, 2 bad arguments or an unreadable input.
"""
from __future__ import annotations

import argparse
import json
import pathlib
import re
import sys

SCHEMA = "simvltanea.library-reconcile/1"
MANIFEST_SCHEMA = "simvltanea.public-demo/1"
PHOTOS_ID_RE = re.compile(r"[0-9A-Fa-f]{8}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{12}/L0/\d+")
UUID_RE = re.compile(r"[0-9A-Fa-f]{8}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{12}")
CLIP_ID_RE = re.compile(r"[0-9a-f]{12}")
TAG_FIELDS = ("keywords", "mood", "shot", "palette")
EXIT_UNMATCHED, EXIT_BAD_INPUT = 1, 2


class InputError(Exception):
    """An input that cannot be read at all. The message names the kind of input, never its path."""


def uuid_of(photos_id: str) -> str:
    return photos_id.split("/", 1)[0].upper()


def read_json(path: pathlib.Path, what: str):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise InputError(f"{what} is missing or is not JSON") from None


def load_album(path: pathlib.Path) -> tuple[list[str], int]:
    """(album Photos ids in order, without repeats; count of malformed entries)."""
    data = read_json(path, "album inventory")
    if not isinstance(data, list):
        raise InputError("album inventory must be a JSON list of Photos media item ids")
    ids = [item for item in data if isinstance(item, str) and PHOTOS_ID_RE.fullmatch(item)]
    return list(dict.fromkeys(ids)), len(data) - len(ids)


def load_index(path: pathlib.Path) -> tuple[dict[str, str], dict[str, str], int]:
    """(imported Photos id -> clip id, skipped Photos id -> reason, malformed entries)."""
    data = read_json(path, "import index")
    if not isinstance(data, dict):
        raise InputError("import index must be a JSON object with 'imported' and 'skipped'")
    imported_raw, skipped_raw = data.get("imported") or {}, data.get("skipped") or {}
    if not isinstance(imported_raw, dict) or not isinstance(skipped_raw, dict):
        raise InputError("import index 'imported' and 'skipped' must be JSON objects")
    imported = {key: value for key, value in imported_raw.items()
                if PHOTOS_ID_RE.fullmatch(key) and isinstance(value, str) and CLIP_ID_RE.fullmatch(value)}
    skipped = {key: value for key, value in skipped_raw.items() if PHOTOS_ID_RE.fullmatch(key)}
    return imported, skipped, (len(imported_raw) - len(imported)) + (len(skipped_raw) - len(skipped))


def tagged(tags) -> bool:
    """Whether a manifest clip's tags give the Studio anything to choose by."""
    return isinstance(tags, dict) and any(tags.get(field) for field in TAG_FIELDS)


def load_manifest(library: pathlib.Path) -> tuple[dict[str, bool], set[str], int]:
    """(forward clip id -> tagged, variant clip ids, malformed clip entries) of ``library/manifest.json``."""
    data = read_json(library / "manifest.json", "library manifest")
    if not isinstance(data, dict) or data.get("schema") != MANIFEST_SCHEMA or not isinstance(data.get("clips"), list):
        raise InputError(f"library manifest is not a {MANIFEST_SCHEMA} manifest")
    clips, variants, malformed = {}, set(), 0
    for clip in data["clips"]:
        clip_id = clip.get("id") if isinstance(clip, dict) else None
        if not (isinstance(clip_id, str) and CLIP_ID_RE.fullmatch(clip_id)):
            malformed += 1
            continue
        clips[clip_id] = tagged(clip.get("tags"))
        for variant in (clip.get("variants") or {}).values() if isinstance(clip.get("variants"), dict) else ():
            if isinstance(variant, dict) and isinstance(variant.get("id"), str):
                variants.add(variant["id"])
    return clips, variants, malformed


def load_tag_records(tags_dir: pathlib.Path) -> tuple[set[str], int]:
    """(tag-record UUIDs, files whose name is not a UUID) under ``analysis/tags``."""
    if not tags_dir.is_dir():
        raise InputError("tag records directory is missing")
    uuids, malformed = set(), 0
    for path in tags_dir.glob("*.json"):
        if UUID_RE.fullmatch(path.stem):
            uuids.add(path.stem.upper())
        else:
            malformed += 1
    return uuids, malformed


def load_export_log(path: pathlib.Path, what: str) -> tuple[set[str], int]:
    """(Photos ids on the lines of a JSONL export log, lines that name no Photos id). Blank lines are ignored."""
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, ValueError):
        raise InputError(f"{what} is missing or unreadable") from None
    ids, malformed = set(), 0
    for line in text.splitlines():
        if not line.strip():
            continue
        try:
            record = json.loads(line)
        except (ValueError, RecursionError):
            record = None
        photos_id = record.get("photos_id") if isinstance(record, dict) else None
        if isinstance(photos_id, str) and PHOTOS_ID_RE.fullmatch(photos_id):
            ids.add(photos_id)
        else:
            malformed += 1
    return ids, malformed


def reconcile(album: list[str], *, imported: dict[str, str] | None = None, skipped: dict[str, str] | None = None,
              manifest: dict[str, bool] | None = None, variants: set[str] | frozenset = frozenset(),
              tag_records: set[str] | None = None, exported: set[str] | None = None,
              failed: set[str] | None = None, require_complete: bool = False) -> dict:
    """Match every input against the album inventory. Inputs left as None were not given and are not checked."""
    album_set, album_uuids = set(album), {uuid_of(item) for item in album}
    unmatched: dict[str, list[str]] = {}
    matched = 0
    if imported is not None:
        unmatched["index_items_not_in_album"] = sorted(key for key in imported if key not in album_set)
        unmatched["skipped_items_not_in_album"] = sorted(key for key in (skipped or {}) if key not in album_set)
    if imported is not None and manifest is not None:
        accounted = set(imported.values())
        unmatched["index_clips_not_in_manifest"] = sorted({clip for clip in imported.values() if clip not in manifest})
        unmatched["manifest_clips_not_in_index"] = sorted(clip for clip in manifest
                                                          if clip not in accounted and clip not in variants)
        matched = sum(1 for item in album if imported.get(item) in manifest)
    if manifest is not None:
        unmatched["untagged_manifest_clips"] = sorted(clip for clip, has_tags in manifest.items() if not has_tags)
    if tag_records is not None:
        unmatched["tag_records_not_in_album"] = sorted(uuid for uuid in tag_records if uuid not in album_uuids)
        if imported is None and manifest is None:
            matched = sum(1 for item in album if uuid_of(item) in tag_records)
    export_mode = exported is not None or failed is not None
    exported_set, failed_set = set(exported or ()), set(failed or ())
    export: dict[str, int] = {}
    if export_mode:
        exported_in_album = [item for item in album if item in exported_set]
        failed_open = [item for item in album if item in failed_set and item not in exported_set]
        attempted = exported_set | failed_set
        unattempted = [item for item in album if item not in attempted]
        if exported is not None:
            unmatched["export_items_not_in_album"] = sorted(item for item in exported_set if item not in album_set)
        if failed is not None:
            unmatched["export_failed_items"] = failed_open
        export = {"album_total": len(album), "exported_total": len(exported_in_album),
                  "failed_total": len(failed_open), "unattempted_total": len(unattempted)}
        if tag_records is not None:
            export["tagged_total"] = sum(1 for item in album if uuid_of(item) in tag_records)
            export["tag_records_not_in_album_total"] = len(unmatched["tag_records_not_in_album"])
            if exported is not None:
                untagged = [item for item in exported_in_album if uuid_of(item) not in tag_records]
                unmatched["exported_items_untagged"] = untagged
                export["exported_untagged_total"] = len(untagged)
        if imported is None and manifest is None and exported is not None and tag_records is not None:
            matched = sum(1 for item in exported_in_album if uuid_of(item) in tag_records)
        elif imported is None and manifest is None:
            matched = len(exported_in_album)
    if export_mode and imported is None:
        not_imported = unattempted   # no import index: export completion is the only completeness there is
    else:
        done = set(imported or {}) | set(skipped or {})
        if imported is None and tag_records is not None:
            done = {item for item in album if uuid_of(item) in tag_records}
        not_imported = [item for item in album if item not in done]
    pending = {"album_items_not_imported": len(not_imported),
               "album_items_skipped": sum(1 for item in album if item in (skipped or {}))}
    if require_complete:
        if export_mode:
            unmatched["album_items_unattempted"] = unattempted
        if not export_mode or imported is not None:
            unmatched["album_items_not_imported"] = not_imported
    total = sum(len(values) for values in unmatched.values())
    report = {"schema": SCHEMA, "album_items": len(album), "matched": matched, "pending": pending,
              "unmatched_total": total, "unmatched": {key: unmatched[key] for key in sorted(unmatched)}}
    if export_mode:
        report["export"] = export
    return report


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--album", type=pathlib.Path, required=True,
                        help="album inventory: a JSON list of Photos media item ids (album-ids.json)")
    parser.add_argument("--index", type=pathlib.Path, help="import index (photos_index.json beside the library)")
    parser.add_argument("--library", type=pathlib.Path, help="library directory holding manifest.json")
    parser.add_argument("--tags", type=pathlib.Path, help="tag records directory (analysis/tags)")
    parser.add_argument("--export-manifest", type=pathlib.Path,
                        help="export-manifest.jsonl written by export_photos_album (one line per completed item)")
    parser.add_argument("--export-failures", type=pathlib.Path,
                        help="export-failures.jsonl written by export_photos_album (one line per failed attempt)")
    parser.add_argument("--require-complete", action="store_true",
                        help="also count album items that are not imported yet as unmatched")
    parser.add_argument("--counts-only", action="store_true", help="report counts, without any id")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if not (args.index or args.library or args.tags or args.export_manifest or args.export_failures):
        print("give at least one of --index, --library, --tags, --export-manifest or --export-failures "
              "to reconcile against the album.", file=sys.stderr)
        return EXIT_BAD_INPUT
    if args.library and not args.index:
        print("--library requires --index so manifest clips can be matched to album items.", file=sys.stderr)
        return EXIT_BAD_INPUT
    try:
        album, malformed_album = load_album(args.album)
        imported = skipped = manifest = tag_records = exported = failed = None
        variants: set[str] = set()
        malformed = {"album": malformed_album}
        if args.index:
            imported, skipped, malformed["index"] = load_index(args.index)
        if args.library:
            manifest, variants, malformed["manifest"] = load_manifest(args.library)
        if args.tags:
            tag_records, malformed["tags"] = load_tag_records(args.tags)
        if args.export_manifest:
            exported, malformed["export_manifest"] = load_export_log(args.export_manifest, "export manifest")
        if args.export_failures:
            failed, malformed["export_failures"] = load_export_log(args.export_failures, "export failures log")
    except InputError as error:
        print(f"cannot reconcile: {error}.", file=sys.stderr)
        return EXIT_BAD_INPUT
    report = reconcile(album, imported=imported, skipped=skipped, manifest=manifest, variants=variants,
                       tag_records=tag_records, exported=exported, failed=failed,
                       require_complete=args.require_complete)
    report["malformed_inputs"] = malformed
    report["unmatched_total"] += sum(malformed.values())
    if args.counts_only:
        report["unmatched"] = {key: len(values) for key, values in report["unmatched"].items()}
    print(json.dumps(report, indent=1, sort_keys=True))
    return EXIT_UNMATCHED if report["unmatched_total"] else 0


if __name__ == "__main__":
    sys.exit(main())
