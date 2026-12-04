"""Verify that public archive identifiers and paths resolve without reading record bodies.

The citation surface is ``README.md``, every Markdown file below ``docs/``, and
``archive/PROJECT_MANIFEST.md``.  ``docs/PROCESS.md`` is therefore included
automatically when it is added, while binary documentation assets are ignored.
Records are discovered solely from filenames below ``archive/chatgpt``; their
contents are never opened or printed.

Run ``python3 -m tools.verification.verify_archive_citations``.  Missing
identifiers and paths make the command fail.  Uncited records are reported for
information only.
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

from tools.paths import REPO_ROOT


IDENTIFIER = re.compile(r"(?<![A-Za-z0-9])(?:THRD|HNDF|RCPT)-\d+(?!\d)")
ARCHIVE_PATH = re.compile(r"(?<![A-Za-z0-9_./-])archive/[A-Za-z0-9._/-]*[A-Za-z0-9_/-]")
RECORD_NAME = re.compile(r"^((?:THRD|HNDF|RCPT)-\d+)(?:[^0-9].*)?$")


def citation_files(root: Path) -> list[Path]:
    """Return existing public documents whose citations form the contract."""
    candidates = [root / "README.md", root / "archive" / "PROJECT_MANIFEST.md"]
    docs = root / "docs"
    if docs.is_dir():
        candidates.extend(path for path in docs.rglob("*.md") if path.is_file())
    return sorted((path for path in candidates if path.is_file()), key=lambda path: path.as_posix())


def records(root: Path) -> dict[str, list[str]]:
    """Index archive records by identifier using names only, never record contents."""
    archive = root / "archive" / "chatgpt"
    found: dict[str, list[str]] = {}
    if not archive.is_dir():
        return found
    for path in archive.rglob("*"):
        if not path.is_file():
            continue
        match = RECORD_NAME.match(path.stem)
        if match:
            found.setdefault(match.group(1), []).append(path.relative_to(root).as_posix())
    return found


def check(root: Path) -> tuple[list[str], list[str]]:
    """Return ``(failures, uncited_records)`` for a repository-shaped tree."""
    root = root.resolve()
    known = records(root)
    cited_ids: set[str] = set()
    failures: list[str] = []
    for document in citation_files(root):
        relative = document.relative_to(root).as_posix()
        text = document.read_text(encoding="utf-8")
        for number, line in enumerate(text.splitlines(), start=1):
            for identifier in IDENTIFIER.findall(line):
                cited_ids.add(identifier)
                if identifier not in known:
                    failures.append(f"{relative}:{number}: {identifier} (no archive/chatgpt record)")
            for cited_path in ARCHIVE_PATH.findall(line):
                # POSIX citation spelling is intentional even when this runs on Windows.
                if not root.joinpath(*cited_path.split("/")).exists():
                    failures.append(f"{relative}:{number}: {cited_path} (no such path)")
    uncited = sorted(identifier for identifier in known if identifier not in cited_ids)
    return sorted(set(failures)), uncited


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=REPO_ROOT,
                        help="repository root to verify (default: this repository)")
    args = parser.parse_args(argv)
    try:
        failures, uncited = check(args.root)
    except (OSError, UnicodeError, ValueError) as error:
        print(f"archive citation check error: {error}", file=sys.stderr)
        return 2
    for identifier in uncited:
        print(f"info: uncited archive record: {identifier}")
    if failures:
        print("Archive citation check failed:")
        for failure in failures:
            print(f"- {failure}")
        return 1
    print("archive citations ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
