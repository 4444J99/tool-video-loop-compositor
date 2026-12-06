#!/usr/bin/env python3
"""Explain how two verified release candidates differ.

``python3 -m tools.verification.compare_release_candidates OLD NEW``

Both directories must pass ``tools.verification.release_candidate`` first; a candidate that does not is
refused with the canonical verifier's reasons (exit 2). Identical candidates (same version, source commit,
gates and deliverable bytes) print one success line (exit 0). Otherwise the command prints the first
actionable differences (exit 1), sorted and stable, for each deliverable whose bytes differ:

* wheel and public site (zip): members added, removed or reordered; content digest and size; mode, date,
  compression and platform fields; the archive comment;
* sdist (tar.gz): the same for tar members (mode, owner, mtime, type) plus the gzip header;
* SBOM (CycloneDX JSON): components added, removed or changed, and the document's top-level fields.

This is diagnostic only. It never extracts a file, never writes, never normalises, repairs or blesses a
mismatch. Archives are streamed, never unpacked: a member name is only ever printed, never opened as a
path, and printed names escape control characters. Reading is bounded (``MAX_MEMBERS``, ``MAX_MEMBER_BYTES``
and ``MAX_TOTAL_BYTES``); an archive over a bound is refused, not truncated. Output carries digests,
sizes and member names, never file content, and candidates are named OLD and NEW rather than by path.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
import tarfile
import zipfile
from pathlib import Path

from tools.verification.release_candidate import MANIFEST_NAME, verify_candidate

MAX_MEMBERS = 20_000
MAX_MEMBER_BYTES = 512 * 1024 * 1024
MAX_TOTAL_BYTES = 4 * 1024 * 1024 * 1024
MAX_REPORTED = 25
CHUNK = 1024 * 1024
SHORT = 12


class CompareError(Exception):
    """A candidate cannot be compared (not verified, or an archive is over a bound or unreadable)."""


def _safe(name: object) -> str:
    """A member name made printable: control characters and non-ASCII are escaped."""
    return ascii(str(name))[1:-1]


def _digest(stream, budget: list[int]) -> tuple[str, int]:
    digest, size = hashlib.sha256(), 0
    while chunk := stream.read(CHUNK):
        size += len(chunk)
        budget[0] -= len(chunk)
        if size > MAX_MEMBER_BYTES or budget[0] < 0:
            raise CompareError("an archive member or archive is larger than the comparison bound")
        digest.update(chunk)
    return digest.hexdigest(), size


def zip_members(path: Path) -> tuple[list[str], dict[str, dict], dict]:
    """(member order, name -> facts, archive facts) for a zip, streamed and bounded."""
    budget = [MAX_TOTAL_BYTES]
    try:
        with zipfile.ZipFile(path) as archive:
            infos = archive.infolist()
            if len(infos) > MAX_MEMBERS:
                raise CompareError(f"a zip has more than {MAX_MEMBERS} members")
            members: dict[str, dict] = {}
            for info in infos:
                if info.filename in members:
                    raise CompareError(f"a zip repeats member {_safe(info.filename)}")
                facts = {"mode": info.external_attr >> 16, "date": list(info.date_time), "compression": info.compress_type,
                         "system": info.create_system, "dir": info.is_dir()}
                if info.is_dir():
                    facts.update(sha256="", size=0)
                else:
                    with archive.open(info) as stream:
                        facts["sha256"], facts["size"] = _digest(stream, budget)
                members[info.filename] = facts
            return [info.filename for info in infos], members, {"comment": archive.comment.hex()}
    except (OSError, EOFError, zipfile.BadZipFile, RuntimeError) as error:
        raise CompareError(f"not a readable zip archive ({type(error).__name__})") from error


def tar_members(path: Path) -> tuple[list[str], dict[str, dict], dict]:
    """(member order, name -> facts, archive facts) for a tar.gz, streamed and bounded."""
    budget = [MAX_TOTAL_BYTES]
    try:
        header = path.open("rb").read(10)
        members: dict[str, dict] = {}
        order: list[str] = []
        with tarfile.open(path, "r|gz") as archive:
            for info in archive:
                if len(order) >= MAX_MEMBERS:
                    raise CompareError(f"a tar has more than {MAX_MEMBERS} members")
                if info.name in members:
                    raise CompareError(f"a tar repeats member {_safe(info.name)}")
                facts = {"mode": info.mode, "uid": info.uid, "gid": info.gid, "uname": info.uname, "gname": info.gname,
                         "mtime": int(info.mtime), "type": chr(info.type[0]) if info.type else "?"}
                if info.isfile():
                    stream = archive.extractfile(info)
                    facts["sha256"], facts["size"] = _digest(stream, budget) if stream else ("", 0)
                else:
                    facts["sha256"] = hashlib.sha256((info.linkname or "").encode("utf-8", "replace")).hexdigest() if info.linkname else ""
                    facts["size"] = 0
                members[info.name] = facts
                order.append(info.name)
        return order, members, {"gzip-header": header.hex()}
    except (OSError, EOFError, tarfile.TarError) as error:
        raise CompareError(f"not a readable tar.gz archive ({type(error).__name__})") from error


def compare_members(label: str, old: tuple, new: tuple) -> list[str]:
    """Differences between two archives' member listings, one sorted line each."""
    old_order, old_members, old_archive = old
    new_order, new_members, new_archive = new
    lines: list[str] = []
    for name in sorted(set(old_members) - set(new_members)):
        lines.append(f"{label}: member removed: {_safe(name)}")
    for name in sorted(set(new_members) - set(old_members)):
        lines.append(f"{label}: member added: {_safe(name)}")
    for name in sorted(set(old_members) & set(new_members)):
        before, after = old_members[name], new_members[name]
        if before["sha256"] != after["sha256"] or before["size"] != after["size"]:
            lines.append(f"{label}: content differs: {_safe(name)} "
                         f"(sha256 {before['sha256'][:SHORT] or '-'} -> {after['sha256'][:SHORT] or '-'}, "
                         f"size {before['size']} -> {after['size']})")
        changed = sorted(key for key in before if key not in ("sha256", "size") and before[key] != after[key])
        if changed:
            lines.append(f"{label}: metadata differs: {_safe(name)} (" + ", ".join(
                f"{key} {before[key]!r} -> {after[key]!r}" for key in changed) + ")")
    common_old = [name for name in old_order if name in new_members]
    common_new = [name for name in new_order if name in old_members]
    if common_old != common_new:
        lines.append(f"{label}: member order differs")
    for key in sorted(set(old_archive) | set(new_archive)):
        if old_archive.get(key) != new_archive.get(key):
            lines.append(f"{label}: archive {key} differs ({old_archive.get(key)!r} -> {new_archive.get(key)!r})")
    return lines


def _components(document: dict) -> dict[str, tuple]:
    found = {}
    for component in document.get("components", []):
        hashes = tuple(sorted((h.get("alg", ""), h.get("content", "")[:SHORT]) for h in component.get("hashes", [])))
        found[str(component.get("bom-ref"))] = (component.get("version"), hashes, component.get("purl"))
    return found


def compare_sbom(old: bytes, new: bytes) -> list[str]:
    try:
        before, after = json.loads(old), json.loads(new)
    except ValueError as error:
        raise CompareError("an SBOM is not readable JSON") from error
    lines = []
    old_components, new_components = _components(before), _components(after)
    for ref in sorted(set(old_components) - set(new_components)):
        lines.append(f"sbom: component removed: {_safe(ref)}")
    for ref in sorted(set(new_components) - set(old_components)):
        lines.append(f"sbom: component added: {_safe(ref)}")
    for ref in sorted(set(old_components) & set(new_components)):
        if old_components[ref] != new_components[ref]:
            lines.append(f"sbom: component differs: {_safe(ref)} ({old_components[ref][0]} -> {new_components[ref][0]})")
    for key in sorted((set(before) | set(after)) - {"components"}):
        if before.get(key) != after.get(key):
            lines.append(f"sbom: field differs: {_safe(key)}")
    return lines


def _read_manifest(directory: Path) -> dict:
    return json.loads((directory / MANIFEST_NAME).read_text(encoding="utf-8"))


def _by_kind(document: dict) -> dict[str, dict]:
    return {row["kind"]: row for row in document["deliverables"]}


def compare(old_dir: Path, new_dir: Path) -> list[str]:
    """Differences between two verified candidates; ``[]`` when they are identical. Raises ``CompareError``."""
    for label, directory in (("OLD", old_dir), ("NEW", new_dir)):
        problems = verify_candidate(directory)
        if problems:
            raise CompareError(f"{label} is not a verified candidate: " + "; ".join(_safe(p) for p in problems[:5]))
    old_doc, new_doc = _read_manifest(old_dir), _read_manifest(new_dir)
    lines: list[str] = []
    for key in ("version", "source_commit"):
        if old_doc[key] != new_doc[key]:
            lines.append(f"manifest: {key} differs: {old_doc[key]} -> {new_doc[key]}")
    if old_doc.get("gates") != new_doc.get("gates"):
        lines.append("manifest: gates differ")
    old_rows, new_rows = _by_kind(old_doc), _by_kind(new_doc)
    readers = {"wheel": zip_members, "public-site": zip_members, "sdist": tar_members}
    for kind in sorted(old_rows):
        before, after = old_rows[kind], new_rows[kind]
        if before["sha256"] == after["sha256"] and before["bytes"] == after["bytes"]:
            if before["name"] != after["name"]:
                lines.append(f"{kind}: file name differs ({_safe(before['name'])} -> {_safe(after['name'])}) with identical bytes")
            continue
        lines.append(f"{kind}: bytes differ (sha256 {before['sha256'][:SHORT]} -> {after['sha256'][:SHORT]}, "
                     f"size {before['bytes']} -> {after['bytes']})")
        old_path, new_path = old_dir / before["name"], new_dir / after["name"]
        if kind == "sbom":
            found = compare_sbom(old_path.read_bytes(), new_path.read_bytes())
        else:
            found = compare_members(kind, readers[kind](old_path), readers[kind](new_path))
            if not found:
                found = [f"{kind}: members and metadata are identical; only the archive encoding (compression or layout) differs"]
        lines.extend(found)
    return lines


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("old", type=Path)
    parser.add_argument("new", type=Path)
    args = parser.parse_args(argv)
    try:
        lines = compare(args.old, args.new)
    except (CompareError, OSError, ValueError, KeyError) as error:
        print(f"release candidates not compared: {_safe(error)}", file=sys.stderr)
        return 2
    if not lines:
        print("release candidates identical")
        return 0
    shown = lines[:MAX_REPORTED]
    print(f"release candidates differ ({len(lines)} difference{'s' if len(lines) != 1 else ''}):")
    for line in shown:
        print(f"- {line}")
    if len(lines) > len(shown):
        print(f"- ... and {len(lines) - len(shown)} more")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
