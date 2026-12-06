"""Verify that every first-parent pull request is represented in CHANGELOG.md."""
from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

from tools.paths import REPO_ROOT  # first: it puts src/ on sys.path for a checkout without an install
from simvltanea import subprocess_retry as retry

CHANGELOG = "CHANGELOG.md"
MERGED_PR = re.compile(r"(?:\(#(\d+)\)\s*$|^Merge pull request #(\d+)\b)")
CHANGELOG_PR = re.compile(r"https://github\.com/[^\s)]+/pull/(\d+)")


def _git(root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return retry.run(
        ["git", "-c", "i18n.logOutputEncoding=UTF-8", *args],
        cwd=root,
        text=True,
        encoding="utf-8",
        errors="replace",
        capture_output=True,
        check=False,
    )


def check(root: Path = REPO_ROOT) -> tuple[str, list[int]]:
    """Return a status (``ok`` or a reason to skip) and unrecorded PR numbers."""
    shallow = _git(root, "rev-parse", "--is-shallow-repository")
    if shallow.returncode != 0:
        return "skipped: git history is unavailable", []
    if shallow.stdout.strip() == "true":
        return "skipped: shallow clone does not contain complete first-parent history", []

    history = _git(root, "log", "--first-parent", "--pretty=%s")
    if history.returncode != 0 or not history.stdout.strip():
        return "skipped: git first-parent history is unavailable", []

    path = root / CHANGELOG
    if not path.is_file():
        return "ok", sorted({
            int(match.group(1) or match.group(2))
            for subject in history.stdout.splitlines()
            if (match := MERGED_PR.search(subject))
        })
    recorded = {int(number) for number in CHANGELOG_PR.findall(path.read_text(encoding="utf-8"))}
    merged = {
        int(match.group(1) or match.group(2))
        for subject in history.stdout.splitlines()
        if (match := MERGED_PR.search(subject))
    }
    return "ok", sorted(merged - recorded)


def main(root: Path = REPO_ROOT) -> int:
    status, missing = check(root)
    if status != "ok":
        print(f"changelog check {status}")
        return 0
    if missing:
        print(
            "CHANGELOG.md: missing merged pull request(s): "
            + ", ".join(f"#{number}" for number in missing),
            file=sys.stderr,
        )
        return 1
    print("changelog ok: every first-parent pull request is recorded")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
