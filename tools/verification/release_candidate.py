#!/usr/bin/env python3
"""Verify a release-candidate directory against its own machine-readable manifest.

``python3 -m tools.verification.release_candidate CANDIDATE_DIR``

The directory must hold exactly the deliverables named in ``release-candidate.json`` and the manifest
itself: no extra, missing, linked or private files. Every deliverable's bytes must match its recorded
SHA-256 and size, and every record must carry the same version and 40-character source commit. Every
recorded gate must have passed. The check reads files only; it never networks, builds or publishes.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path, PurePosixPath

SCHEMA = "simvltanea.release-candidate/1"
MANIFEST_NAME = "release-candidate.json"
KINDS = ("wheel", "sdist", "public-site")
HEX = re.compile(r"[0-9a-f]{64}")
COMMIT = re.compile(r"[0-9a-f]{40}")
VERSION = re.compile(r"\d+\.\d+\.\d+")
# Path segments and name prefixes that are never part of a public deliverable.
FORBIDDEN_SEGMENTS = frozenset({".git", ".github", "var", "__pycache__", "node_modules"})
FORBIDDEN_PREFIXES = (".env",)


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def forbidden_name(name: str) -> str | None:
    for part in PurePosixPath(name).parts:
        if part in FORBIDDEN_SEGMENTS or part.startswith(FORBIDDEN_PREFIXES):
            return f"{name} is not a public deliverable ({part!r})"
    return None


def _files(root: Path) -> tuple[set[str], list[str]]:
    names: set[str] = set()
    problems: list[str] = []
    for path in sorted(root.rglob("*")):
        relative = path.relative_to(root).as_posix()
        if path.is_symlink():
            problems.append(f"{relative} is a link")
        elif path.is_file():
            names.add(relative)
    return names, problems


def verify_candidate(directory: Path) -> list[str]:
    """One reason per way ``directory`` is not a consistent release candidate, or ``[]``."""
    directory = Path(directory)
    if directory.is_symlink() or not directory.is_dir():
        return [f"{directory}: not a candidate directory"]
    try:
        document = json.loads((directory / MANIFEST_NAME).read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        return [f"{MANIFEST_NAME}: cannot read the manifest ({type(error).__name__})"]
    if not isinstance(document, dict) or document.get("schema") != SCHEMA:
        return [f"{MANIFEST_NAME}: schema is not {SCHEMA}"]
    problems: list[str] = []
    version, commit = document.get("version"), document.get("source_commit")
    if not isinstance(version, str) or not VERSION.fullmatch(version):
        problems.append("version is not X.Y.Z")
    if not isinstance(commit, str) or not COMMIT.fullmatch(commit):
        problems.append("source_commit is not a 40-character commit")
    deliverables = document.get("deliverables")
    if not isinstance(deliverables, list) or not deliverables:
        return problems + ["no deliverables are recorded"]
    seen: set[str] = set()
    kinds: list[str] = []
    for row in deliverables:
        if not isinstance(row, dict):
            problems.append("a deliverable record is not an object")
            continue
        name = row.get("name")
        if not isinstance(name, str) or not name or name in seen or name == MANIFEST_NAME:
            problems.append(f"deliverable name {name!r} is missing, repeated or reserved")
            continue
        seen.add(name)
        kinds.append(str(row.get("kind")))
        if "/" in name or "\\" in name or name in (".", "..") or "\0" in name:
            problems.append(f"deliverable name {name!r} is not a plain file name inside the candidate")
            continue
        reason = forbidden_name(name)
        if reason:
            problems.append(reason)
        if row.get("kind") not in KINDS:
            problems.append(f"{name}: unknown kind {row.get('kind')!r}")
        if row.get("version") != version or row.get("source_commit") != commit:
            problems.append(f"{name}: version or source commit differs from the candidate's")
        if not isinstance(row.get("sha256"), str) or not HEX.fullmatch(row["sha256"]):
            problems.append(f"{name}: sha256 is not a 64-character digest")
        path = directory / name
        if path.is_symlink() or not path.is_file():
            problems.append(f"{name}: recorded but missing")
            continue
        if path.stat().st_size != row.get("bytes"):
            problems.append(f"{name}: size {path.stat().st_size} differs from the recorded {row.get('bytes')}")
        if sha256_file(path) != row.get("sha256"):
            problems.append(f"{name}: bytes differ from the recorded sha256")
    for kind in KINDS:
        if kinds.count(kind) != 1:
            problems.append(f"expected exactly one {kind} deliverable, found {kinds.count(kind)}")
    present, link_problems = _files(directory)
    problems.extend(link_problems)
    extra = sorted(present - seen - {MANIFEST_NAME})
    if extra:
        problems.append("unrecorded files: " + ", ".join(extra[:5]))
    gates = document.get("gates")
    if not isinstance(gates, list) or not gates:
        problems.append("no gates are recorded")
    else:
        for gate in gates:
            if not isinstance(gate, dict) or gate.get("status") != "pass" or not gate.get("command"):
                problems.append(f"gate {gate.get('name') if isinstance(gate, dict) else gate!r} did not pass")
    if not document.get("limitations"):
        problems.append("the receipt records no limitations")
    return problems


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("candidate", type=Path)
    args = parser.parse_args(argv)
    problems = verify_candidate(args.candidate)
    for problem in problems:
        print(f"release candidate: {problem}", file=sys.stderr)
    if not problems:
        print(f"release candidate ok: {args.candidate}")
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
