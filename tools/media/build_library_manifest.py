#!/usr/bin/env python3
"""Turn any folder of video clips into a library the Studio can play.

Scans a folder and writes the library directory the Studio reads from ``library/manifest.json``::

  <out>/manifest.json            schema "simvltanea.public-demo/1", sorted by id, same input -> same bytes
  <out>/clips/<id>.mp4           the small proxy the public-demo pipeline defines (H.264, long side <= 480,
                                 AAC 64k mono or no audio, metadata stripped, +faststart)
  <out>/thumbs/<id>.jpg          a still from the middle of the proxy, long side <= 160, no metadata

Each manifest entry holds the proxy's duration, dimensions and orientation, whether it has sound, its
integrated loudness (ITU-R BS.1770 / EBU R128, LUFS) and sample peak, a 10 Hz RMS loudness envelope,
and its thumbnail. The id is the first 12 hex digits of the proxy's SHA-256, which the Studio re-checks
before it trusts a clip, so it depends on content only: renaming or moving a source keeps its id.

Incremental. A cache (``<out>.cache.json`` beside the output, or ``--cache``) remembers each source's
size, modification time and SHA-256, and what each source content produced. A second run hashes only
files whose size or time changed and encodes only content it has not seen: a renamed file is
recognised by its hash and costs no encode. Clips whose source disappeared leave the manifest and
their files are removed. Two files with the same content are one clip (no implicit duplication).

Run:  python3 -m tools.media.build_library_manifest /path/to/clips --out /path/to/library
Then: python3 -m tools.publishing.stage_library_site --studio-out var/site/studio \\
          --library /path/to/library --site var/site/deploy
Exit codes: 0 ok (some clips may have been refused, see the report), 2 bad arguments, missing FFmpeg or
an output that is not a library, 3 the finished library failed verification, 5 local file error.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from tools import paths as _paths  # noqa: F401  (bootstraps src/ for the standalone module CLI)
from independent_loop_compositor.diagnostics import message
from tools.media import build_public_demo as demo
from tools.media.build_boomerangs import BuildError, audio_facts
from tools.publishing.stage_library_site import (
    MAX_CLIP_BYTES, MAX_SECONDS, MIN_SECONDS, SCHEMA, THUMBS, LibrarySiteError, check_library, thumbnail_problem,
)

CACHE_SCHEMA = "simvltanea.library-cache/1"
# Bump when the proxy, thumbnail or analysis recipe changes: cached results of another recipe are redone.
PIPELINE_VERSION = 1
VIDEO_SUFFIXES = (".mov", ".mp4", ".m4v", ".mkv", ".webm", ".avi", ".3gp", ".mpg", ".mpeg")
THUMB_LONG_SIDE = 160
THUMB_QUALITY = 4  # mjpeg qscale, 2 (best) .. 31
TIMEOUT = 600
EXIT_USAGE, EXIT_VERIFY_FAILED, EXIT_IO_ERROR = 2, 3, 5
EMPTY_TAGS = {"keywords": [], "mood": [], "shot": None, "palette": []}


class UsageError(Exception):
    """Arguments or an output directory this command must not touch."""


class ClipFailure(Exception):
    """One source that cannot become a library clip; the others still do."""


# -- scanning ------------------------------------------------------------------------

def is_video(path: Path) -> bool:
    return path.suffix.lower() in VIDEO_SUFFIXES and not path.name.startswith(".")


def scan(source: Path, recursive: bool, skip: tuple[Path, ...] = ()) -> list[Path]:
    """Video files under ``source`` (hidden entries and ``skip`` trees ignored), sorted by relative path."""
    found = []
    if recursive:
        def unreadable(error: OSError) -> None:
            raise error  # a subfolder that cannot be read must not look like deleted clips

        for folder, directories, files in os.walk(source, onerror=unreadable):
            here = Path(folder)
            directories[:] = sorted(name for name in directories if not name.startswith(".")
                                    and not any(_same(here / name, other) for other in skip))
            found += [here / name for name in files if is_video(here / name) and (here / name).is_file()]
    else:
        found = [entry for entry in source.iterdir() if entry.is_file() and is_video(entry)]
    return sorted(found, key=lambda path: path.relative_to(source).as_posix())


def _same(first: Path, second: Path) -> bool:
    try:
        return first.resolve() == second.resolve()
    except OSError:
        return False


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


# -- cache ---------------------------------------------------------------------------

def tool_fingerprint() -> str:
    """What decides the output bytes besides the source: the recipe version and the FFmpeg build.

    The whole ``ffmpeg -version`` output counts, not only its first line: two builds that share a
    version number can differ in configure flags and codec libraries (libx264, libmp3lame, ...), and
    those change the encoded bytes. The first line stays readable; the rest enters as a digest."""
    try:
        output = subprocess.run(["ffmpeg", "-hide_banner", "-version"], capture_output=True, text=True,
                                timeout=60, check=False).stdout
    except (OSError, subprocess.SubprocessError):
        output = ""
    lines = output.strip().splitlines()
    if not lines:
        return f"pipeline {PIPELINE_VERSION}; ffmpeg unknown"
    build = hashlib.sha256("\n".join(line.rstrip() for line in lines).encode("utf-8")).hexdigest()[:16]
    return f"pipeline {PIPELINE_VERSION}; {lines[0].strip()}; build {build}"


def root_key(source: Path) -> str:
    """Which folder the stat records describe, without writing its path into the cache."""
    return hashlib.sha256(str(source.resolve()).encode("utf-8")).hexdigest()


def load_cache(path: Path, settings: dict, root: str) -> dict:
    """The previous run's cache, or an empty one when absent, unreadable or made with other settings.

    Stat records (size, time, hash) belong to one source folder and are dropped for another, since a
    different file there can share a name, size and time. They stay valid under new settings; produced
    results (keyed by content) stay valid for any folder but not under new settings."""
    empty = {"schema": CACHE_SCHEMA, "settings": settings, "root": root, "files": {}, "sources": {}}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return empty
    if not isinstance(data, dict) or data.get("schema") != CACHE_SCHEMA:
        return empty
    files = data.get("files") if isinstance(data.get("files"), dict) else {}
    sources = data.get("sources") if isinstance(data.get("sources"), dict) else {}
    return {**empty, "files": files if data.get("root") == root else {},
            "sources": sources if data.get("settings") == settings else {}}


def write_atomic(path: Path, data: bytes) -> None:
    handle, name = tempfile.mkstemp(dir=path.parent, prefix=".", suffix=".partial")
    try:
        with os.fdopen(handle, "wb") as out:
            out.write(data)
        os.replace(name, path)
    finally:
        Path(name).unlink(missing_ok=True)


def dump(document: dict) -> bytes:
    return (json.dumps(document, indent=1, sort_keys=True, allow_nan=False) + "\n").encode("utf-8")


def source_hash(path: Path, relative: str, cache: dict, counts: dict) -> str:
    """SHA-256 of a source, reusing the cached hash while its size and modification time are unchanged."""
    stat = path.stat()
    record = cache["files"].get(relative)
    if (isinstance(record, dict) and record.get("size") == stat.st_size
            and record.get("mtime_ns") == stat.st_mtime_ns and isinstance(record.get("sha256"), str)):
        return record["sha256"]
    counts["hashed"] += 1
    digest = sha256_file(path)
    cache["files"][relative] = {"size": stat.st_size, "mtime_ns": stat.st_mtime_ns, "sha256": digest}
    return digest


# -- one clip --------------------------------------------------------------------------

def ffmpeg(arguments: list[str]) -> None:
    try:
        result = subprocess.run(["ffmpeg", "-hide_banner", "-nostdin", "-loglevel", "error", "-y", *arguments],
                                capture_output=True, timeout=TIMEOUT, check=False)
    except subprocess.SubprocessError:
        raise ClipFailure("ffmpeg_timeout") from None
    if result.returncode:
        raise ClipFailure("thumbnail_failed")


def make_thumbnail(proxy: Path, destination: Path, duration: float, width: int, height: int) -> None:
    """A JPEG of the frame in the middle of the proxy, long side at most THUMB_LONG_SIDE, no metadata."""
    scale = min(1.0, THUMB_LONG_SIDE / max(width, height))
    size = (max(2, int(width * scale) // 2 * 2), max(2, int(height * scale) // 2 * 2))
    ffmpeg(["-ss", f"{duration / 2:.3f}", "-i", str(proxy), "-map", "0:v:0", "-frames:v", "1",
            "-an", "-sn", "-dn", *demo.STRIP_METADATA_ARGS,
            "-vf", f"scale={size[0]}:{size[1]}:flags=lanczos,format=yuvj420p",
            "-c:v", "mjpeg", "-q:v", str(THUMB_QUALITY), "-threads", "1",
            "-fflags", "+bitexact", "-flags:v", "+bitexact", "-f", "image2", str(destination)])
    data = destination.read_bytes() if destination.is_file() else b""
    if not thumbnail_ok(data):
        raise ClipFailure("thumbnail_failed")


def build_clip(source: Path, work: Path, audio: str) -> tuple[dict, Path, Path]:
    """Encode, verify and measure one source. Returns (manifest entry, proxy file, thumbnail file) in ``work``."""
    proxy, thumb = work / "proxy.mp4", work / "thumb.jpg"
    for leftover in (proxy, thumb):
        leftover.unlink(missing_ok=True)
    try:
        size, _ = demo.plan_source(source)
        demo.encode(source, proxy, size, audio)
        facts = demo.verify_output(proxy, audio)
    except demo.Failure as failure:
        raise ClipFailure(str(failure)) from None
    except demo.VerificationError:
        raise ClipFailure("proxy_failed_verification") from None
    if facts["duration_seconds"] < MIN_SECONDS:
        raise ClipFailure("too_short")
    if facts["duration_seconds"] > MAX_SECONDS:
        raise ClipFailure("too_long")
    if facts["bytes"] > MAX_CLIP_BYTES:
        raise ClipFailure("too_large")
    streams = demo.run_ffprobe(proxy).get("streams") or []
    try:
        sound = audio_facts(proxy, facts["duration_seconds"],
                            any(stream.get("codec_type") == "audio" for stream in streams))
    except BuildError:
        raise ClipFailure("audio_unmeasurable") from None
    clip_id = sha256_file(proxy)[:demo.ID_LENGTH]
    make_thumbnail(proxy, thumb, facts["duration_seconds"], facts["width"], facts["height"])
    entry = {"id": clip_id, "file": f"clips/{clip_id}.mp4", **facts, **sound,
             "thumbnail": f"{THUMBS}/{clip_id}.jpg", "thumbnail_sha256": sha256_file(thumb), "tags": dict(EMPTY_TAGS)}
    return entry, proxy, thumb


def thumbnail_ok(data: bytes) -> bool:
    """A whole, small, plain JPEG: the check ``stage_library_site`` applies before it publishes one."""
    return thumbnail_problem(data) is None


def outputs_intact(out: Path, record: dict) -> bool:
    """A cached result is reused only while its proxy and thumbnail are still on disk, unchanged.

    The proxy must still hash to its id. The thumbnail must still hash to the digest recorded when it
    was written (a record without one predates the check and is redone) and still pass the JPEG check."""
    entry, thumb_digest = record.get("clip"), record.get("thumbnail_sha256")
    if not isinstance(entry, dict) or not isinstance(thumb_digest, str):
        return False
    clip, thumb = out / str(entry.get("file", "-")), out / str(entry.get("thumbnail", "-"))
    try:
        if not (clip.is_file() and not clip.is_symlink() and clip.stat().st_size == entry.get("bytes")
                and sha256_file(clip)[:demo.ID_LENGTH] == entry.get("id")
                and thumb.is_file() and not thumb.is_symlink()):
            return False
        data = thumb.read_bytes()
    except OSError:
        return False
    return hashlib.sha256(data).hexdigest() == thumb_digest and thumbnail_ok(data)


# -- driver ----------------------------------------------------------------------------

def check_paths(source: Path, out: Path, cache_path: Path) -> None:
    if not source.is_dir():
        raise UsageError("the source must be a folder of video clips")
    resolved_source, resolved_out = source.resolve(), out.resolve()
    # --out may sit inside the source folder (the scan skips it), never be it or contain it.
    if resolved_out == resolved_source or resolved_out in resolved_source.parents:
        raise UsageError("--out must not be the source folder or contain it")
    if out.is_symlink() or (out.exists() and not out.is_dir()):
        raise UsageError("--out must be a directory")
    if out.is_dir():
        names = {entry.name for entry in out.iterdir()}
        foreign = sorted(names - {"manifest.json", "clips", THUMBS})
        if foreign:
            raise UsageError(f"--out holds {len(foreign)} entries other than manifest.json, clips/ and {THUMBS}/")
        for name, suffix in (("clips", ".mp4"), (THUMBS, ".jpg")):
            folder = out / name
            if folder.is_symlink() or (folder.exists() and not folder.is_dir()):
                raise UsageError(f"--out {name}/ must be a real directory, not a link or a file")
            # Only files this command names may be there, with or without a manifest.
            if folder.is_dir() and any(
                    not builder_named(entry, suffix) for entry in folder.iterdir()):
                raise UsageError(f"--out {name}/ holds files this command did not write")
        if "manifest.json" in names:
            try:
                schema = json.loads((out / "manifest.json").read_text(encoding="utf-8")).get("schema")
            except (OSError, ValueError, AttributeError):
                schema = None
            if (out / "manifest.json").is_symlink() or schema != SCHEMA:
                raise UsageError(f"--out manifest.json is not a {SCHEMA} library manifest")
    if cache_path.resolve().parent == resolved_out or resolved_out in cache_path.resolve().parents:
        raise UsageError("--cache must lie outside --out (the library holds only what the Studio reads)")
    if is_video(cache_path) or cache_path.is_symlink() or (cache_path.exists() and not is_cache(cache_path)):
        raise UsageError("--cache must be a new file or a cache this command wrote; it is never a clip")


def is_cache(path: Path) -> bool:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return isinstance(data, dict) and data.get("schema") == CACHE_SCHEMA


def builder_named(entry: Path, suffix: str) -> bool:
    """A plain file named ``<12 lowercase hex><suffix>``, as this command names its outputs."""
    stem = entry.name[:-len(suffix)] if entry.name.endswith(suffix) else ""
    return (len(stem) == demo.ID_LENGTH and all(c in "0123456789abcdef" for c in stem)
            and entry.is_file() and not entry.is_symlink())


def prune(folder: Path, keep: set[str], suffix: str) -> int:
    """Remove builder-named files in ``folder`` that the manifest no longer lists."""
    removed = 0
    for entry in sorted(folder.iterdir()):
        if entry.name not in keep and builder_named(entry, suffix):
            entry.unlink()
            removed += 1
    return removed


def build(source: Path, out: Path, *, cache_path: Path | None = None, recursive: bool = False,
          audio: str = "keep", dry_run: bool = False) -> tuple[int, dict]:
    """Build or update the library in ``out`` from ``source``. Returns (exit code, report)."""
    cache_path = cache_path or out.parent / f"{out.name}.cache.json"
    check_paths(source, out, cache_path)
    if shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None:
        raise UsageError("ffmpeg and ffprobe are required; run `independent-loop-compositor doctor`")
    settings = {"audio": audio, "tools": tool_fingerprint()}
    cache = load_cache(cache_path, settings, root_key(source))
    files = scan(source, recursive, skip=(out,))
    counts = {"scanned": len(files), "hashed": 0, "encoded": 0, "reused": 0, "duplicates": 0, "failed": 0,
              "removed": 0, "failed_by_reason": {}}
    failed_files: list[str] = []
    seen_files, by_source, entries = set(), {}, {}
    for path in files:
        relative = path.relative_to(source).as_posix()
        seen_files.add(relative)
        by_source.setdefault(source_hash(path, relative, cache, counts), []).append((relative, path))
    todo = []
    for digest, named in sorted(by_source.items()):
        counts["duplicates"] += len(named) - 1
        known = cache["sources"].get(digest)
        if isinstance(known, dict) and isinstance(known.get("failed"), str):
            counts["failed"] += 1
            counts["failed_by_reason"][known["failed"]] = counts["failed_by_reason"].get(known["failed"], 0) + 1
            failed_files += [relative for relative, _ in named]
        elif isinstance(known, dict) and outputs_intact(out, known):
            counts["reused"] += 1
            entries.setdefault(known["clip"]["id"], {**known["clip"], "thumbnail_sha256": known["thumbnail_sha256"]})
        else:
            todo.append((digest, named[0][1]))
    report = {"dry_run": dry_run, "audio": audio, **counts, "to_encode": len(todo)}
    if dry_run:
        return 0, report
    out.mkdir(parents=True, exist_ok=True)
    (out / "clips").mkdir(exist_ok=True)
    (out / THUMBS).mkdir(exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix=f".{out.name}-work-", dir=out.parent))
    try:
        for digest, path in todo:
            try:
                entry, proxy, thumb = build_clip(path, work, audio)
            except ClipFailure as failure:
                reason = str(failure)
                cache["sources"][digest] = {"failed": reason}
                counts["failed"] += 1
                counts["failed_by_reason"][reason] = counts["failed_by_reason"].get(reason, 0) + 1
                failed_files += [relative for relative, _ in by_source[digest]]
                continue
            final = out / entry["file"]
            # A file whose bytes still hash to the id but differ is a real collision; one that no longer
            # hashes to its id is a damaged earlier output, and the fresh proxy replaces it.
            if final.exists():
                existing = sha256_file(final)
                if existing[:demo.ID_LENGTH] == entry["id"] and existing != sha256_file(proxy):
                    raise LibrarySiteError("content id collision with different bytes")
            thumb_digest = sha256_file(thumb)
            os.replace(proxy, final)
            os.replace(thumb, out / entry["thumbnail"])
            cache["sources"][digest] = {"clip": entry, "thumbnail_sha256": thumb_digest}
            counts["encoded"] += 1
            entries.setdefault(entry["id"], entry)
    finally:
        shutil.rmtree(work, ignore_errors=True)
    # Forget what no longer exists; keep failures and results only for content still in the folder.
    cache["files"] = {name: record for name, record in cache["files"].items() if name in seen_files}
    cache["sources"] = {digest: record for digest, record in cache["sources"].items() if digest in by_source}
    clips = [entries[key] for key in sorted(entries)]
    counts["removed"] = (prune(out / "clips", {f"{key}.mp4" for key in entries}, ".mp4")
                         + prune(out / THUMBS, {f"{key}.jpg" for key in entries}, ".jpg"))
    report.update(counts, in_manifest=len(clips), failed_files=sorted(failed_files))
    write_atomic(cache_path, dump(cache))
    manifest = out / "manifest.json"
    if not clips:
        manifest.unlink(missing_ok=True)
        for name in ("clips", THUMBS):  # now empty: leave an empty output the next run accepts
            if not any((out / name).iterdir()):
                (out / name).rmdir()
        report["note"] = "no playable clips: no manifest written"
        return 0, report
    write_atomic(manifest, dump({"schema": SCHEMA, "clips": clips}))
    try:
        check_library(out)
    except LibrarySiteError as error:
        report["verification"] = str(error)
        return EXIT_VERIFY_FAILED, report
    return 0, report


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("source", type=Path, help="folder of video clips (read only)")
    parser.add_argument("--out", type=Path, required=True,
                        help="library directory to create or update (manifest.json, clips/, thumbs/)")
    parser.add_argument("--cache", type=Path, default=None,
                        help="incremental cache file (default: <out>.cache.json beside the library)")
    parser.add_argument("--recursive", action="store_true", help="also scan subfolders")
    parser.add_argument("--audio", choices=("keep", "mute"), default="keep",
                        help="keep (default): AAC 64k mono proxies; mute: proxies with no audio stream")
    parser.add_argument("--dry-run", action="store_true",
                        help="hash and compare with the cache only; encode and write nothing")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        code, report = build(args.source, args.out, cache_path=args.cache, recursive=args.recursive,
                             audio=args.audio, dry_run=args.dry_run)
    except UsageError as error:
        print(message("manifest-refused", detail=error), file=sys.stderr)
        return EXIT_USAGE
    except LibrarySiteError as error:
        print(message("manifest-verify", detail=error), file=sys.stderr)
        return EXIT_VERIFY_FAILED
    except OSError as error:
        print(message("manifest-io", error=type(error).__name__), file=sys.stderr)
        return EXIT_IO_ERROR
    print(json.dumps(report, indent=1, sort_keys=True))
    if code == EXIT_VERIFY_FAILED:
        print(message("manifest-contract"), file=sys.stderr)
    return code


if __name__ == "__main__":
    sys.exit(main())
