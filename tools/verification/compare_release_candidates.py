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

This is diagnostic only. It never writes, normalises, repairs or blesses a mismatch. Archive headers are
checked against the bounds before the canonical verifier (which unpacks into a scratch directory) runs,
and the comparison itself streams archives and never unpacks them: a member name is only ever printed, never opened as a
path, and printed names escape control characters. Reading is bounded (``MAX_MEMBERS``, ``MAX_MEMBER_BYTES``
and ``MAX_TOTAL_BYTES``); an archive over a bound is refused, not truncated. Output carries digests,
sizes and member names, never file content, and candidates are named OLD and NEW rather than by path.
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import re
import sys
import tarfile
import zipfile
import zlib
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


MAX_VALUE_CHARS = 120


def _show(value: object) -> str:
    """A metadata value for a diagnostic: short values as written, long ones as length and digest."""
    text = repr(value)
    if len(text) <= MAX_VALUE_CHARS:
        return _safe(text)
    return f"<{len(text)} characters, sha256 {hashlib.sha256(text.encode('utf-8', 'replace')).hexdigest()[:SHORT]}>"


def _digest(stream, budget: list[int]) -> tuple[str, int]:
    digest, size = hashlib.sha256(), 0
    while chunk := stream.read(CHUNK):
        size += len(chunk)
        budget[0] -= len(chunk)
        if size > MAX_MEMBER_BYTES or budget[0] < 0:
            raise CompareError("an archive member or archive is larger than the comparison bound")
        digest.update(chunk)
    return digest.hexdigest(), size


MAX_HEADER_FIELD = 4096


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
                         "system": info.create_system, "dir": info.is_dir(), "extra": info.extra.hex()}
                if info.is_dir():
                    facts.update(sha256="", size=0)
                else:
                    with archive.open(info) as stream:
                        facts["sha256"], facts["size"] = _digest(stream, budget)
                members[info.filename] = facts
            return [info.filename for info in infos], members, {"comment": archive.comment.hex()}
    except (OSError, EOFError, zipfile.BadZipFile, RuntimeError) as error:
        raise CompareError(f"not a readable zip archive ({type(error).__name__})") from error


def _gzip_header(path: Path) -> bytes:
    """The gzip header including its optional extra, name and comment fields (bounded)."""
    with path.open("rb") as handle:
        fixed = handle.read(10)
        if len(fixed) < 10 or fixed[:2] != b"\x1f\x8b":
            return fixed
        flags, header = fixed[3], bytearray(fixed)
        if flags & 4:  # FEXTRA
            length = handle.read(2)
            header += length
            header += handle.read(int.from_bytes(length, "little")) if len(length) == 2 else b""
        for flag in (8, 16):  # FNAME, FCOMMENT: zero-terminated, bounded
            if flags & flag:
                for _ in range(MAX_HEADER_FIELD):
                    byte = handle.read(1)
                    header += byte
                    if byte in (b"", b"\0"):
                        break
                else:
                    raise CompareError(f"a gzip header field is longer than {MAX_HEADER_FIELD} bytes")
        if flags & 2:  # FHCRC
            header += handle.read(2)
    return bytes(header)


def tar_members(path: Path) -> tuple[list[str], dict[str, dict], dict]:
    """(member order, name -> facts, archive facts) for a tar.gz, streamed and bounded."""
    budget = [MAX_TOTAL_BYTES]
    try:
        header = _gzip_header(path)
        members: dict[str, dict] = {}
        order: list[str] = []
        with tarfile.open(path, "r|gz") as archive:
            for info in archive:
                if len(order) >= MAX_MEMBERS:
                    raise CompareError(f"a tar has more than {MAX_MEMBERS} members")
                if info.name in members:
                    raise CompareError(f"a tar repeats member {_safe(info.name)}")
                facts = {"mode": info.mode, "uid": info.uid, "gid": info.gid, "uname": info.uname, "gname": info.gname,
                         "mtime": info.mtime, "type": chr(info.type[0]) if info.type else "?"}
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
                f"{key} {_show(before[key])} -> {_show(after[key])}" for key in changed) + ")")
    common_old = [name for name in old_order if name in new_members]
    common_new = [name for name in new_order if name in old_members]
    if common_old != common_new:
        lines.append(f"{label}: member order differs")
    for key in sorted(set(old_archive) | set(new_archive)):
        if old_archive.get(key) != new_archive.get(key):
            lines.append(f"{label}: archive {key} differs ({_show(old_archive.get(key))} -> {_show(new_archive.get(key))})")
    return lines


def _components(document: dict) -> dict[str, dict]:
    found = {}
    for component in document.get("components", []):
        ref = component.get("bom-ref")
        # A non-string reference keeps its type, so null and the text "None" stay distinct components.
        found[ref if isinstance(ref, str) else f"<{type(ref).__name__}:{ref!r}>"] = component
    return found


def _changed_fields(before: dict, after: dict) -> list[str]:
    """Field names (and ``property:NAME`` for each changed property) that differ between two components."""
    changed = []
    for key in sorted((set(before) | set(after)) - {"properties"}):
        if before.get(key) != after.get(key):
            changed.append(key)
    old_props = {p.get("name"): p.get("value") for p in before.get("properties", []) if isinstance(p, dict)}
    new_props = {p.get("name"): p.get("value") for p in after.get("properties", []) if isinstance(p, dict)}
    changed += [f"property:{name}" for name in sorted(set(old_props) | set(new_props), key=str) if old_props.get(name) != new_props.get(name)]
    return changed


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
            fields = ", ".join(_safe(f) for f in _changed_fields(old_components[ref], new_components[ref])) or "order"
            lines.append(f"sbom: component differs: {_safe(ref)} ({fields}; version "
                         f"{_safe(old_components[ref].get('version'))} -> {_safe(new_components[ref].get('version'))})")
    for key in sorted((set(before) | set(after)) - {"components"}):
        if before.get(key) != after.get(key):
            lines.append(f"sbom: field differs: {_safe(key)}")
    return lines


def _read_manifest(directory: Path) -> dict:
    return json.loads((directory / MANIFEST_NAME).read_text(encoding="utf-8"))


def _by_kind(document: dict) -> dict[str, dict]:
    return {row["kind"]: row for row in document["deliverables"]}


def _redact(text: str, directory: Path, label: str) -> str:
    """Replace the directory where it appears as a path, never inside ordinary words or file names."""
    for form in sorted({str(directory), str(Path(directory).absolute()), str(Path(directory).resolve())}, key=len, reverse=True):
        pattern = rf"(?<![\w.\-/]){re.escape(form)}(?=/)" if not Path(form).is_absolute() else rf"(?<![\w.\-]){re.escape(form)}(?![\w.\-])"
        text = re.sub(pattern, lambda _m: label, text)
    return text


TAR_OVERHEAD_PER_MEMBER = 4096  # header, padding and an allowance for extension records


class _BoundedStream:
    """A decompressed byte stream that refuses to yield more than the archive bound allows.

    ``tarfile`` allocates PAX and GNU long-name records internally, before a member is seen, so the
    member-size checks alone cannot bound them; this caps the decompressed total instead.
    """

    def __init__(self, raw) -> None:
        self.raw, self.left = raw, MAX_TOTAL_BYTES + MAX_MEMBERS * TAR_OVERHEAD_PER_MEMBER

    def read(self, size: int = -1) -> bytes:
        data = self.raw.read(size if size and size > 0 else 1 << 20)
        self.left -= len(data)
        if self.left < 0:
            raise CompareError("sdist is larger than the comparison bound")
        return data


NON_ARCHIVE_KINDS = ("verifier", "instructions")


def _zip_entry_count(path: Path) -> int | None:
    """Entries the ZIP end-of-central-directory record declares, read before ``ZipFile`` builds them all."""
    size = path.stat().st_size
    with path.open("rb") as handle:
        handle.seek(max(0, size - 65557))
        tail = handle.read()
    at = tail.rfind(b"PK\x05\x06")
    if at < 0 or len(tail) < at + 22:
        return None
    return int.from_bytes(tail[at + 10:at + 12], "little")


def precheck(directory: Path) -> None:
    """Refuse an archive over the bounds from its headers alone, before anything unpacks it.

    The canonical verifier unpacks archives into a scratch directory, so the bounds are enforced first.
    A candidate whose manifest or files are unreadable is left for the verifier to name.
    """
    try:
        rows = json.loads((directory / MANIFEST_NAME).read_text(encoding="utf-8"))["deliverables"]
        names = [(row["kind"], row["name"]) for row in rows]
    except (OSError, ValueError, KeyError, TypeError):
        return
    total = 0
    for kind, name in names:
        if kind not in ("wheel", "public-site", "sdist") or not isinstance(name, str):
            continue
        if not name or name in (".", "..") or "/" in name or "\\" in name or "\0" in name or Path(name).is_absolute():
            continue  # not a plain filename: the canonical verifier reports it, nothing is opened here
        path = directory / name
        if path.is_symlink() or not path.is_file():
            continue
        count = 0
        try:
            if kind == "sdist":
                with gzip.open(path, "rb") as raw, tarfile.open(fileobj=_BoundedStream(raw), mode="r|") as archive:
                    sizes = (member.size for member in archive)
                    for size in sizes:
                        count, total = count + 1, total + size
                        if count > MAX_MEMBERS or size > MAX_MEMBER_BYTES or total > MAX_TOTAL_BYTES:
                            raise CompareError(f"{kind} is larger than the comparison bound")
            else:
                declared = _zip_entry_count(path)
                if declared is not None and declared > MAX_MEMBERS:
                    raise CompareError(f"{kind} is larger than the comparison bound")
                with zipfile.ZipFile(path) as archive:
                    for info in archive.infolist():
                        count, total = count + 1, total + info.file_size
                        if count > MAX_MEMBERS or info.file_size > MAX_MEMBER_BYTES or total > MAX_TOTAL_BYTES:
                            raise CompareError(f"{kind} is larger than the comparison bound")
        except (OSError, EOFError, zlib.error, tarfile.TarError, zipfile.BadZipFile, RuntimeError):
            continue  # unreadable: the canonical verifier names it


def compare(old_dir: Path, new_dir: Path) -> list[str]:
    """Differences between two verified candidates; ``[]`` when they are identical. Raises ``CompareError``."""
    for directory in (old_dir, new_dir):
        precheck(directory)
    for label, directory in (("OLD", old_dir), ("NEW", new_dir)):
        problems = verify_candidate(directory)
        if problems:
            raise CompareError(f"{label} is not a verified candidate: "
                               + "; ".join(_safe(_redact(str(p), directory, label)) for p in problems[:5]))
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
        if kind in NON_ARCHIVE_KINDS:
            continue  # the byte-difference line above is the whole report; contents are never printed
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
        text = _safe(_redact(_redact(str(error), args.old, "OLD"), args.new, "NEW"))
        print(f"release candidates not compared: {text}", file=sys.stderr)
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
