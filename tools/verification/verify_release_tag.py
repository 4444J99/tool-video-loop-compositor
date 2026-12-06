#!/usr/bin/env python3
"""Prove that a local release tag names exactly one release candidate's source.

``python3 -m tools.verification.verify_release_tag CANDIDATE_DIR TAG``

This is deliberately a read-only, local check.  It reads the candidate receipt and
Git object database; it never creates, moves, signs, fetches, pushes, or publishes a
tag.  Both lightweight tags and annotated tags are accepted, and annotated tags are
peeled to their commit before comparison.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tomllib
from pathlib import Path

from tools.paths import REPO_ROOT
from tools.verification.release_candidate import COMMIT, MANIFEST_NAME, SCHEMA, VERSION
from tools.verification.verify_version import changelog_problems


class TagVerificationError(Exception):
    """A release tag cannot be proved safe to publish."""


def _git(root: Path, *args: str) -> str:
    done = subprocess.run(["git", *args], cwd=root, text=True, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL, check=False)
    if done.returncode:
        raise TagVerificationError("not a readable Git checkout; run this command from the release checkout")
    return done.stdout


def _candidate_identity(candidate: Path) -> tuple[str, str]:
    manifest = candidate / MANIFEST_NAME
    try:
        document = json.loads(manifest.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
        raise TagVerificationError(f"candidate receipt is unreadable; verify {candidate} and rebuild it") from error
    version, commit = document.get("version"), document.get("source_commit")
    if document.get("schema") != SCHEMA or not isinstance(version, str) or not VERSION.fullmatch(version):
        raise TagVerificationError("candidate receipt has no valid release version; rebuild the candidate")
    if not isinstance(commit, str) or not COMMIT.fullmatch(commit):
        raise TagVerificationError("candidate receipt has no full source commit; rebuild the candidate")
    return version, commit


def _tag_file(root: Path, tag: str, path: str) -> str:
    done = subprocess.run(["git", "show", f"refs/tags/{tag}:{path}"], cwd=root, text=True,
                          stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, check=False)
    if done.returncode:
        raise TagVerificationError(f"tag {tag} has no readable {path}; recreate {tag} from the candidate commit")
    return done.stdout


def verify(candidate: Path, tag: str, *, root: Path = REPO_ROOT) -> tuple[str, str, str]:
    """Return ``(version, commit, tag_kind)`` when every local proof passes."""
    version, candidate_commit = _candidate_identity(Path(candidate))
    expected = f"v{version}"
    if tag != expected:
        raise TagVerificationError(f"tag must be {expected}, not {tag}; create {expected} at {candidate_commit}")

    reference = f"refs/tags/{tag}"
    try:
        kind = _git(root, "cat-file", "-t", reference).strip()
    except TagVerificationError as error:
        raise TagVerificationError(f"tag {tag} is missing; create it at {candidate_commit}") from error
    if kind not in ("commit", "tag"):
        raise TagVerificationError(f"tag {tag} is missing or does not name a commit; create it at {candidate_commit}")
    try:
        resolved = _git(root, "rev-parse", "--verify", f"{reference}^{{commit}}").strip()
    except TagVerificationError as error:
        raise TagVerificationError(f"tag {tag} does not resolve to a commit; recreate it at {candidate_commit}") from error
    if resolved != candidate_commit:
        raise TagVerificationError(
            f"tag {tag} resolves to {resolved}, not candidate {candidate_commit}; recreate {tag} at {candidate_commit}")

    try:
        tagged_version = str(tomllib.loads(_tag_file(root, tag, "pyproject.toml"))["project"]["version"])
    except (tomllib.TOMLDecodeError, KeyError, TypeError) as error:
        raise TagVerificationError(f"tag {tag} has no readable project version; recreate it from the candidate commit") from error
    if tagged_version != version:
        raise TagVerificationError(
            f"tag {tag} contains version {tagged_version}, not {version}; recreate it from the candidate commit")

    changelog = _tag_file(root, tag, "CHANGELOG.md")
    problems = changelog_problems(changelog, version)
    if problems:
        raise TagVerificationError(f"tag {tag} changelog is not release-clean ({problems[0]}); fix it and rebuild the candidate")
    lines = changelog.splitlines()
    headings = [index for index, line in enumerate(lines) if line.startswith("## ")]
    if headings and "unreleased" in lines[headings[0]].lower():
        end = headings[1] if len(headings) > 1 else len(lines)
        if any(line.strip() for line in lines[headings[0] + 1:end]):
            raise TagVerificationError(
                f"tag {tag} has unreleased changelog entries above {version}; move them into the release section")
    return version, candidate_commit, "annotated" if kind == "tag" else "lightweight"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("candidate", type=Path)
    parser.add_argument("tag")
    args = parser.parse_args(argv)
    try:
        version, commit, kind = verify(args.candidate, args.tag)
    except TagVerificationError as error:
        print(f"release tag refused: {error}", file=sys.stderr)
        return 1
    print(f"release tag ok: v{version} ({kind}, {commit})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
