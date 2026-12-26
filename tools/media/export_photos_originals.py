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
import stat
import subprocess
import sys
from typing import Callable, NamedTuple

from tools.media.export_photos_album import (EXIT_LOCKED, ID_RE, IMAGE_EXT, RECEIPT_SCHEMA, probe, sha256, uuid_of)
from tools.media.play_state import receipt_digests
from tools.media.private_root import _real, inside_photos_library

try:  # POSIX only.
    import fcntl
except ImportError:  # Windows
    fcntl = None

MAX_ASSETS = 5
MARKER = ".photos-originals-export"  # regular file marking a destination created by this command
STAGING_PREFIX = ".staging-"  # <dest>/.staging-<uuid>/: where the helper writes a pair (main.swift too)
# Files that mark a folder as some export's root.
ROOT_SIGNS = (MARKER, "originals", "album-ids.json", "export-manifest.jsonl", ".export.lock")
# Synced-folder names and markers (not exhaustive; documented in tools/mac-app/README.md).
SYNC_PART_NAMES = frozenset({
    "dropbox", "icloud drive", "iclouddrive", "google drive", "googledrive",
    "onedrive", "cloudstorage", "mobile documents", "com~apple~clouddocs",
})
SYNC_PART_PREFIXES = (
    "dropbox ", "dropbox-", "dropbox(",
    "icloud drive ", "iclouddrive ", "iclouddrive-",
    "google drive ", "google drive-", "google drive(",
    "googledrive ", "googledrive-", "googledrive(",
    "onedrive ", "onedrive-", "onedrive(",
)
SYNC_MARKERS = (".dropbox", ".dropbox.cache")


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


def inside_synced_folder(path: pathlib.Path) -> bool:
    for part in path.parts:
        folded = part.casefold()
        if folded in SYNC_PART_NAMES or folded.startswith(SYNC_PART_PREFIXES):
            return True
    return any(
        os.path.lexists(folder / sign)
        for folder in (path, *path.parents)
        for sign in SYNC_MARKERS
    )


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
    if inside_synced_folder(resolved):
        refuse("it is inside a synced folder")
    for folder in (resolved, *resolved.parents):
        if os.path.lexists(folder / ".git"):
            refuse("it is inside a git checkout")
    for folder in resolved.parents:
        if any(os.path.lexists(folder / sign) for sign in ROOT_SIGNS):
            refuse("it is inside an export root")
    if os.path.lexists(resolved):
        if resolved.is_symlink() or not resolved.is_dir():
            refuse("it already exists and was not made by this command")
        marker = resolved / MARKER
        if marker.is_symlink():
            refuse("the export marker is a symlink")
        if not marker.is_file():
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


def receipt_holds(done: pathlib.Path) -> bool:
    """Whether every file a ``.done`` receipt names is still a regular file beside it, at the recorded size."""
    if done.is_symlink():
        return False
    try:
        receipt = json.loads(done.read_text(encoding="utf-8"))
        if receipt.get("repairing"):  # install_pair was stopped partway: the files may be a mix
            return False
        files = receipt["files"]
        for entry in files:
            name = entry["name"]
            if name != os.path.basename(name):
                return False
            info = os.lstat(done.parent / name)
            if not stat.S_ISREG(info.st_mode) or info.st_size != entry["bytes"]:
                return False
    except (AttributeError, FileNotFoundError, KeyError, TypeError, ValueError):
        return False
    return bool(files)


def receipted(root: pathlib.Path) -> set[str]:
    return {done.parent.name for done in root.glob("originals/*/.done") if receipt_holds(done)}


def clear_staging(dest: pathlib.Path) -> None:
    """Remove the helper's staging folders (a link is removed itself, never its target). Needs the lock."""
    for staged in dest.glob(f"{STAGING_PREFIX}*"):
        if staged.is_symlink() or not staged.is_dir():
            staged.unlink(missing_ok=True)
        else:
            shutil.rmtree(staged, ignore_errors=True)


def _acquire_destination_lock(dest: pathlib.Path, *, create: bool) -> tuple[int, bool, bool]:
    """Acquire an exclusive non-blocking lock on ``dest / MARKER`` without following symlinks.

    Returns ``(fd, created_dest, created_marker)``. Raises ``BlockingIOError`` if locked.
    """
    nofollow = getattr(os, "O_NOFOLLOW", 0)
    created_dest = False
    created_marker = False
    marker = dest / MARKER
    if create:
        try:
            dest.mkdir(exist_ok=False)
            created_dest = True
        except FileExistsError:
            create = False
    if created_dest:
        try:
            fd = os.open(marker, os.O_WRONLY | os.O_CREAT | os.O_EXCL | nofollow, 0o644)
            created_marker = True
        except OSError:
            try:
                dest.rmdir()
            except OSError:
                pass
            raise
    else:
        try:
            fd = os.open(marker, os.O_RDONLY | nofollow)
        except FileNotFoundError as exc:
            raise BlockingIOError("destination is being initialized by another run") from exc
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            os.close(fd)
            refuse("the export marker is not a regular file")
    if fcntl is not None:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            os.close(fd)
            raise
    return fd, created_dest, created_marker


def _rollback_new_dest(dest: pathlib.Path, created_dest: bool, created_marker: bool) -> None:
    """Remove only an empty marker/folder created by this invocation."""
    if created_marker:
        try:
            originals = dest / "originals"
            if not originals.exists() or not any(originals.iterdir()):
                if originals.is_dir():
                    originals.rmdir()
                (dest / MARKER).unlink()
        except OSError:
            pass
    if created_dest:
        try:
            dest.rmdir()
        except OSError:
            pass


def install_pair(dest: pathlib.Path, photos_id: str, probe_video: Callable[[pathlib.Path], dict]) -> bool:
    """Move a staged pair into ``originals/<uuid>/`` and write its ``.done``; False when the pair is not usable.

    Nothing under ``originals/`` changes until both staged files are non-empty and the movie reads. ``.done`` is
    then written twice, atomically: first marked ``repairing`` (it never holds, so a stopped run is retried),
    then, after the files are in place, without the mark. Both name every digest an earlier receipt did, so a
    digest that exclusions read is never dropped, and no file is removed before its replacement is in place.
    """
    uuid = uuid_of(photos_id)
    staged = dest / f"{STAGING_PREFIX}{uuid}"
    if staged.is_symlink() or not staged.is_dir():
        return False
    movie = staged / f"{uuid}.mov"
    files = sorted(p for p in staged.glob(f"{uuid}.*") if p.is_file() and not p.is_symlink())
    stills = [p for p in files if p.suffix.lower() in IMAGE_EXT]
    if movie not in files or not stills or any(p.stat().st_size <= 0 for p in (movie, *stills)):
        return False
    facts = probe_video(movie)
    if not facts.get("duration"):
        return False
    receipt = {
        "schema": RECEIPT_SCHEMA, "uuid": uuid, "photos_id": photos_id, "original_file_count": len(files),
        "files": [{"name": p.name, "bytes": p.stat().st_size, "sha256": sha256(p)} for p in files],
        "video": {"name": movie.name, **facts},
    }
    folder = dest / "originals" / uuid
    if folder.is_symlink():
        return False
    folder.mkdir(parents=True, exist_ok=True)
    earlier = receipt_digests(folder / ".done") - {entry["sha256"] for entry in receipt["files"]}
    if earlier:
        receipt["earlier_sha256"] = sorted(earlier)

    def save(record: dict) -> None:
        pending = staged / ".done.tmp"
        pending.unlink(missing_ok=True)  # removes a leftover or a link itself, never what a link points to
        fd = os.open(pending, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o644)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(json.dumps(record, indent=1))
        os.replace(pending, folder / ".done")

    save({**receipt, "repairing": True})
    for path in files:
        os.replace(path, folder / path.name)
    names = {path.name for path in files}
    for leftover in folder.glob(f"{uuid}.*"):  # an earlier still under another extension
        if leftover.name not in names and not leftover.is_dir():
            leftover.unlink()
    save(receipt)
    return True


def run_helper(command: list[str], *, stdin_text: str | None = None,
               pass_fds: tuple[int, ...] = ()) -> tuple[int, str]:
    """(exit code, stdout). The helper's stderr goes straight to ours."""
    result = subprocess.run(command, input=stdin_text, stdout=subprocess.PIPE, text=True, pass_fds=pass_fds)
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
         helper: Callable[..., tuple[int, str]] = run_helper,
         probe_video: Callable[[pathlib.Path], dict] = probe) -> int:
    try:
        return export(argv, volume, helper, probe_video)
    except OSError as exc:  # the message and filename can hold private paths: print the type only
        print(f"local file error: {type(exc).__name__}", file=sys.stderr, flush=True)
        return 5


def export(argv: list[str] | None, volume: Callable[[pathlib.Path], Volume | None],
           helper: Callable[..., tuple[int, str]], probe_video: Callable[[pathlib.Path], dict]) -> int:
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
    existed = os.path.lexists(dest)
    if not existed:
        have_skip = set().union(*(receipted(root) for root in args.have))
        if ids and not [photos_id for photos_id in ids if uuid_of(photos_id) not in have_skip]:
            print("nothing to request: already receipted.", flush=True)
            return 0
        access_code, _ = helper([args.helper, "--check-access"])
        if access_code != 0:
            return access_code

    try:
        lock_fd, created_dest, created_marker = _acquire_destination_lock(dest, create=not existed)
    except BlockingIOError:
        print("another export is already running for this destination; not starting a second.",
              file=sys.stderr, flush=True)
        return EXIT_LOCKED

    done = 0
    code = 0
    try:
        clear_staging(dest)  # left by a killed run
        here = receipted(dest)
        skip = here.union(*(receipted(root) for root in args.have))
        command = [args.helper, "--dest", str(dest), "--lock-fd", str(lock_fd)]
        stdin_text: str | None = None
        if ids:
            ids = [photos_id for photos_id in ids if uuid_of(photos_id) not in skip]
            wanted = len(ids)
            for photos_id in ids:
                command += ["--id", photos_id]
        else:
            wanted = max(args.count - len(here), 0)  # receipts already in --dest count toward N
            command += ["--count", str(wanted)]
            if skip:
                command += ["--skip-stdin"]
                stdin_text = "\n".join(sorted(skip)) + "\n"
        if not wanted:
            print("nothing to request: already receipted.", flush=True)
            return 0

        if probe_video is probe and shutil.which("ffprobe") is None:
            raise SystemExit("ffprobe is required to write receipts.")
        code, output = helper(command, stdin_text=stdin_text, pass_fds=(lock_fd,))
        for line in output.splitlines():
            status, _, photos_id = line.partition(" ")
            if status != "ok" or not ID_RE.fullmatch(photos_id):
                continue
            if install_pair(dest, photos_id, probe_video):
                done += 1
                print(f"ok {uuid_of(photos_id)}", flush=True)
            else:
                print(f"fail {uuid_of(photos_id)}: pair is incomplete or unreadable", flush=True)
        print(f"exported {done} of {wanted}", flush=True)
        return code or (0 if done == wanted else 1)
    finally:
        try:
            clear_staging(dest)
            if done == 0 and (code == 3 or (created_dest and not (dest / "originals").exists())):
                _rollback_new_dest(dest, created_dest, created_marker)
        finally:
            os.close(lock_fd)


if __name__ == "__main__":
    sys.exit(main())
