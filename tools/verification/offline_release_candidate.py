#!/usr/bin/env python3
"""Standard-library-only, non-executing release-candidate envelope verifier.

This file is copied byte-for-byte into release candidates as ``verify.py``.  Keep
it free of repository imports: an offline recipient only needs Python 3.12.
"""
import os
import sys

if __name__ == "__main__":
    # Never import modules from the candidate directory (a planted json.py, say), even without -I.
    _here = os.path.dirname(os.path.abspath(__file__))
    sys.path[:] = [entry for entry in sys.path if entry and os.path.abspath(entry) != _here]

import hashlib
import json
import re
from pathlib import Path

SCHEMA = "simvltanea.release-candidate/2"
MANIFEST_NAME = "release-candidate.json"
KINDS = frozenset({"wheel", "sdist", "public-site", "sbom", "verifier", "instructions"})
REQUIRED_KINDS = KINDS
HEX = re.compile(r"[0-9a-f]{64}")
COMMIT = re.compile(r"[0-9a-f]{40}")
VERSION = re.compile(r"\d+\.\d+\.\d+")


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def verify(directory: Path) -> tuple[dict | None, list[str]]:
    """Return the parsed manifest and all envelope/schema inconsistencies."""
    directory = Path(directory)
    if directory.is_symlink() or not directory.is_dir():
        return None, [f"{directory}: not a candidate directory"]
    manifest = directory / MANIFEST_NAME
    if manifest.is_symlink():
        return None, [f"{MANIFEST_NAME}: is a link"]
    try:
        document = json.loads(manifest.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, ValueError) as error:
        return None, [f"{MANIFEST_NAME}: cannot read the manifest ({type(error).__name__})"]
    if not isinstance(document, dict):
        return None, [f"{MANIFEST_NAME}: top level is not an object"]
    problems: list[str] = []
    if document.get("schema") != SCHEMA:
        problems.append(f"{MANIFEST_NAME}: schema is not {SCHEMA}")
    version, commit = document.get("version"), document.get("source_commit")
    if not isinstance(version, str) or not VERSION.fullmatch(version):
        problems.append("version is not X.Y.Z")
    if not isinstance(commit, str) or not COMMIT.fullmatch(commit):
        problems.append("source_commit is not a 40-character lowercase hexadecimal commit")
    if not isinstance(document.get("source_date_epoch"), int) or document["source_date_epoch"] < 0:
        problems.append("source_date_epoch is not a non-negative integer")
    rows = document.get("deliverables")
    if not isinstance(rows, list) or not rows:
        return document, problems + ["no deliverables are recorded"]
    seen: set[str] = set()
    kinds: list[str] = []
    for row in rows:
        if not isinstance(row, dict):
            problems.append("a deliverable record is not an object")
            continue
        name, kind = row.get("name"), row.get("kind")
        if (not isinstance(name, str) or not name or name in seen or name == MANIFEST_NAME
                or "/" in name or "\\" in name or name in (".", "..") or "\0" in name):
            problems.append(f"deliverable name {name!r} is not a unique plain file name")
            continue
        seen.add(name)
        kinds.append(kind if isinstance(kind, str) else "")
        if kind not in KINDS:
            problems.append(f"{name}: unknown kind {kind!r}")
        if row.get("version") != version or row.get("source_commit") != commit:
            problems.append(f"{name}: version or source commit differs from the candidate's")
        size, digest = row.get("bytes"), row.get("sha256")
        if not isinstance(size, int) or isinstance(size, bool) or size < 0:
            problems.append(f"{name}: bytes is not a non-negative integer")
        if not isinstance(digest, str) or not HEX.fullmatch(digest):
            problems.append(f"{name}: sha256 is not a 64-character lowercase digest")
        path = directory / name
        if path.is_symlink() or not path.is_file():
            problems.append(f"{name}: recorded but missing or linked")
            continue
        try:
            actual_size = path.stat().st_size
            actual_digest = _sha256(path)
        except OSError as error:
            problems.append(f"{name}: cannot read ({type(error).__name__})")
            continue
        if actual_size != size:
            problems.append(f"{name}: size {actual_size} differs from the recorded {size}")
        if actual_digest != digest:
            problems.append(f"{name}: bytes differ from the recorded sha256")
    for kind in sorted(REQUIRED_KINDS):
        if kinds.count(kind) != 1:
            problems.append(f"expected exactly one {kind} deliverable, found {kinds.count(kind)}")
    actual: set[str] = set()
    try:
        for path in directory.iterdir():
            if path.is_symlink():
                problems.append(f"{path.name} is a link")
            elif path.is_file():
                actual.add(path.name)
            else:
                problems.append(f"{path.name} is an unrecorded directory or special entry")
    except OSError as error:
        problems.append(f"candidate directory cannot be listed ({type(error).__name__})")
    extras = sorted(actual - seen - {MANIFEST_NAME})
    if extras:
        problems.append("unrecorded files: " + ", ".join(extras))
    gates = document.get("gates")
    if not isinstance(gates, list) or not gates:
        problems.append("no gates are recorded")
    elif any(not isinstance(g, dict) or g.get("status") != "pass" or not isinstance(g.get("name"), str)
             or not isinstance(g.get("command"), list) or not g["command"] for g in gates):
        problems.append("a recorded gate has an invalid schema or did not pass")
    limitations = document.get("limitations")
    if not isinstance(limitations, list) or not limitations or not all(isinstance(x, str) and x for x in limitations):
        problems.append("no limitations are recorded as a non-empty list of strings")
    if not isinstance(document.get("determinism"), str) or not document["determinism"]:
        problems.append("determinism is not a non-empty string")
    return document, problems


def main(argv: list[str] | None = None) -> int:
    arguments = sys.argv[1:] if argv is None else argv
    if len(arguments) > 1:
        print("usage: python3 verify.py [CANDIDATE_DIR]", file=sys.stderr)
        return 2
    script = Path(__file__)
    if script.is_symlink():
        print("verify.py: is a link", file=sys.stderr)
        return 1
    directory = Path(arguments[0]) if arguments else script.resolve().parent
    document, problems = verify(directory)
    if document:
        print(f"version: {document.get('version', '<invalid>')}")
        print(f"commit: {document.get('source_commit', '<invalid>')}")
        print("limitations:")
        limitations = document.get("limitations")
        if isinstance(limitations, list):
            for item in limitations:
                print(f"- {item}")
    for problem in problems:
        print(f"release candidate: {problem}", file=sys.stderr)
    if not problems:
        print(f"release candidate ok: {directory}")
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
