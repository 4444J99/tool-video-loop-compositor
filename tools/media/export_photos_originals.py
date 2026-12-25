#!/usr/bin/env python3
"""Export a few chosen Live Photo originals with PhotoKit (macOS), refusing by default (issue #887).

At most 5 assets, named by ``--id`` or chosen newest-first by ``--count``, go to an explicit ``--dest`` on an
external volume, in the layout the screening tools read: ``originals/<uuid>/`` holding ``<uuid>.mov``, the
still and a ``.done`` receipt. ``--dest`` must be new, or a folder an earlier run of this command made.
``--have ROOT`` (repeatable, read only) names export roots whose receipted assets are not requested again.

The PhotoKit work is done by the ``simv-originals`` helper (tools/mac-app), which writes nothing unless
Photos access is already granted. This command never asks for access. Only identifiers are logged.

Run:  python3 -m tools.media.export_photos_originals --helper <path to simv-originals> --dest <folder> --count 2
"""

from __future__ import annotations

import argparse
import json
import os
import pathlib
import plistlib
import shutil
import subprocess
import sys
from typing import Callable, NamedTuple

from tools.media.export_photos_album import (ID_RE, IMAGE_EXT, RECEIPT_SCHEMA, probe, sha256, uuid_of)
from tools.media.private_root import _real, inside_photos_library

MAX_ASSETS = 5
MARKER = ".photos-originals-export"  # the helper writes it when it creates --dest
# Files that mark a folder as some export's root.
ROOT_SIGNS = (MARKER, "originals", "album-ids.json", "export-manifest.jsonl", ".export.lock")


class Volume(NamedTuple):
    mount: str
    internal: bool
    disk_image: bool
    system_device: bool  # same device as / or /System/Volumes/Data


def volume_of(directory: pathlib.Path) -> Volume | None:
    """Facts about the volume holding ``directory``, or ``None`` when any of them cannot be established."""
    try:
        mount = directory
        while not os.path.ismount(mount):
            mount = mount.parent
        result = subprocess.run(["/usr/sbin/diskutil", "info", "-plist", str(mount)], capture_output=True,
                                timeout=30)
        info = plistlib.loads(result.stdout) if result.returncode == 0 else {}
        internal, protocol = info.get("Internal"), info.get("BusProtocol")
        if not isinstance(internal, bool) or not isinstance(protocol, str):
            return None
        system = {os.stat(path).st_dev for path in ("/", "/System/Volumes/Data")}
        return Volume(str(mount), internal, protocol == "Disk Image", os.stat(directory).st_dev in system)
    except (OSError, subprocess.SubprocessError, plistlib.InvalidFileException, ValueError):
        return None


def refuse(reason: str) -> None:
    raise SystemExit(f"Refusing --dest: {reason}.")


def checked_destination(value: str, volume: Callable[[pathlib.Path], Volume | None] = volume_of) -> pathlib.Path:
    """The resolved destination, or exit saying why it is refused. Creates nothing."""
    given = pathlib.Path(value).expanduser()
    if not value or not given.is_absolute() or ".." in given.parts:
        refuse("give an absolute path without '..'")
    resolved = _real(given)
    if str(resolved) != os.path.normpath(given):
        refuse("the path goes through a symlink")
    if inside_photos_library(resolved):
        refuse("it is inside a Photos library")
    for folder in (resolved, *resolved.parents):
        if os.path.lexists(folder / ".git"):
            refuse("it is inside a git checkout")
    for folder in resolved.parents:
        if any(os.path.lexists(folder / sign) for sign in ROOT_SIGNS):
            refuse("it is inside an export root")
    if os.path.lexists(resolved):
        if not (resolved / MARKER).is_file():
            refuse("it already exists and was not made by this command")
        originals = resolved / "originals"
        if originals.is_symlink() or (originals.is_dir() and any(p.is_symlink() for p in originals.iterdir())):
            refuse("the path goes through a symlink")
        existing = resolved
    else:
        existing = resolved.parent
        if not existing.is_dir():
            refuse("its parent folder does not exist")
    facts = volume(existing)
    if facts is None:
        refuse("the volume could not be identified")
    if facts.internal or facts.system_device:
        refuse("it is on the internal disk")
    if facts.disk_image:
        refuse("it is on a disk image, whose file may be on the internal disk")
    if pathlib.Path(facts.mount).parent != pathlib.Path("/Volumes"):
        refuse("it is not on an external volume under /Volumes")
    return resolved


def receipted(root: pathlib.Path) -> set[str]:
    return {done.parent.name for done in root.glob("originals/*/.done")}


def write_receipt(dest: pathlib.Path, photos_id: str, probe_video: Callable[[pathlib.Path], dict]) -> bool:
    """Write ``originals/<uuid>/.done`` for a pair the helper reported; False when the pair is not usable."""
    uuid = uuid_of(photos_id)
    folder = dest / "originals" / uuid
    movie = folder / f"{uuid}.mov"
    files = sorted(p for p in folder.glob(f"{uuid}.*") if p.is_file() and not p.is_symlink())
    if movie not in files or not any(p.suffix in IMAGE_EXT for p in files):
        return False
    facts = probe_video(movie)
    if not facts.get("duration"):
        return False
    receipt = {
        "schema": RECEIPT_SCHEMA, "uuid": uuid, "photos_id": photos_id, "original_file_count": len(files),
        "files": [{"name": p.name, "bytes": p.stat().st_size, "sha256": sha256(p)} for p in files],
        "video": {"name": movie.name, **facts},
    }
    temporary = folder / ".done.tmp"
    temporary.write_text(json.dumps(receipt, indent=1), encoding="utf-8")
    temporary.replace(folder / ".done")
    return True


def run_helper(command: list[str]) -> tuple[int, str]:
    """(exit code, stdout). The helper's stderr goes straight to ours."""
    result = subprocess.run(command, stdout=subprocess.PIPE, text=True)
    return result.returncode, result.stdout


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--helper", required=True, help="the built simv-originals binary")
    parser.add_argument("--dest", required=True, help="new folder on an external volume (no default)")
    chosen = parser.add_mutually_exclusive_group(required=True)
    chosen.add_argument("--id", action="append", dest="ids", metavar="ID",
                        help=f"Photos asset identifier (<uuid>/L0/<n>); repeat, at most {MAX_ASSETS}")
    chosen.add_argument("--count", type=int, help=f"the newest N Live Photos, 1..{MAX_ASSETS}")
    parser.add_argument("--have", action="append", default=[], type=pathlib.Path, metavar="ROOT",
                        help="export root whose receipted assets are skipped (read only; repeatable)")
    return parser


def main(argv: list[str] | None = None, *, volume: Callable[[pathlib.Path], Volume | None] = volume_of,
         helper: Callable[[list[str]], tuple[int, str]] = run_helper,
         probe_video: Callable[[pathlib.Path], dict] = probe) -> int:
    try:
        return export(argv, volume, helper, probe_video)
    except OSError as exc:  # the message and filename can hold private paths: print the type only
        print(f"local file error: {type(exc).__name__}", file=sys.stderr, flush=True)
        return 5


def export(argv: list[str] | None, volume: Callable[[pathlib.Path], Volume | None],
           helper: Callable[[list[str]], tuple[int, str]], probe_video: Callable[[pathlib.Path], dict]) -> int:
    args = build_parser().parse_args(argv)
    ids = list(dict.fromkeys(args.ids or []))
    if args.count is not None and not 1 <= args.count <= MAX_ASSETS:
        raise SystemExit(f"--count must be 1..{MAX_ASSETS}.")
    if len(ids) > MAX_ASSETS:
        raise SystemExit(f"At most {MAX_ASSETS} --id values are accepted.")
    if not all(ID_RE.fullmatch(photos_id) for photos_id in ids):
        raise SystemExit("--id must be a Photos asset identifier (<uuid>/L0/<n>).")
    dest = checked_destination(args.dest, volume)
    missing = [root for root in args.have if not (root / "originals").is_dir()]
    if missing:
        raise SystemExit("Each --have must be an export root holding originals/.")
    here = receipted(dest)
    skip = here.union(*(receipted(root) for root in args.have))

    command = [args.helper, "--dest", str(dest)]
    if ids:
        ids = [photos_id for photos_id in ids if uuid_of(photos_id) not in skip]
        wanted = len(ids)
        for photos_id in ids:
            command += ["--id", photos_id]
    else:
        wanted = max(args.count - len(here), 0)  # receipts already in --dest count toward N
        command += ["--count", str(wanted)]
    if not wanted:
        print("nothing to request: already receipted.", flush=True)
        return 0
    for uuid in sorted(skip):
        command += ["--skip", uuid]
    if probe_video is probe and shutil.which("ffprobe") is None:
        raise SystemExit("ffprobe is required to write receipts.")

    code, output = helper(command)
    done = 0
    for line in output.splitlines():
        status, _, photos_id = line.partition(" ")
        if status != "ok" or not ID_RE.fullmatch(photos_id):
            continue
        if write_receipt(dest, photos_id, probe_video):
            done += 1
            print(f"ok {uuid_of(photos_id)}", flush=True)
        else:
            print(f"fail {uuid_of(photos_id)}: pair is incomplete or unreadable", flush=True)
    print(f"exported {done} of {wanted}", flush=True)
    return code or (0 if done == wanted else 1)


if __name__ == "__main__":
    sys.exit(main())
