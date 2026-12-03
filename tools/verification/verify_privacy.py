"""Keep personal data out of everything this public repository publishes.

Scans the text files under ``archive/``, ``docs/``, ``editions/`` and ``examples/`` (tracked files) and the
generated site output (``SITE_DIR`` when it exists, plus any directory passed with ``--site``) and fails on:

* email addresses, except the plainly public ones in ``PUBLIC_EMAIL``;
* phone numbers;
* street addresses;
* API tokens and keys (``sk-``, ``ghp_``, ``github_pat_``, ``AKIA``, ``xox*-``, ``op://`` and similar);
* any entry of the owner's deny list, ``config/privacy-denylist.txt`` (case-insensitive, literal).

Run ``python3 -m tools.verification.verify_privacy``. Each failure prints as ``path:line: kind`` and never
repeats the matched text, so a failing run does not itself spread the data. The exit status is non-zero when
anything is found.
"""
from __future__ import annotations

import argparse
import re
import subprocess
import sys
from pathlib import Path

SCANNED_ROOTS = ("archive/", "docs/", "editions/", "examples/")
DENYLIST = "config/privacy-denylist.txt"
MAX_BYTES = 8 * 1024 * 1024

EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}")
# Allow-list: only what is plainly public. GitHub's noreply addresses, the SSH remote user, the
# reserved example domains and the project's own noreply attribution address.
PUBLIC_EMAIL = re.compile(
    r"^(?:[^@]+@users\.noreply\.github\.com|git@github\.com|noreply@github\.com|noreply@anthropic\.com"
    r"|[^@]+@(?:[A-Za-z0-9-]+\.)*(?:example\.(?:com|org|net)|example|invalid|localhost|test))$",
    re.IGNORECASE)
PHONE = re.compile(r"(?<![\w.])(?:\+\d{1,3}[ .-]?)?(?:\(\d{3}\)[ .-]?|\d{3}[ .-])\d{3}[ .-]\d{4}(?![\w])")
STREET = re.compile(
    r"\b\d{1,5}\s+(?:[A-Z][a-z]+\.?\s+){1,3}"
    r"(?:Street|St|Avenue|Ave|Road|Rd|Boulevard|Blvd|Lane|Ln|Drive|Dr|Court|Ct|Way|Place|Pl)\b")
TOKEN = re.compile(
    r"\b(?:sk-[A-Za-z0-9_-]{16,}|gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}"
    r"|AKIA[0-9A-Z]{16}|xox[baprs]-[A-Za-z0-9-]{10,}|AIza[0-9A-Za-z_-]{35}"
    r"|-----BEGIN [A-Z ]*PRIVATE KEY-----)|op://[^\s\"'<>)]+")


def tracked_files(root: Path) -> list[str]:
    output = subprocess.run(["git", "ls-files", "-z"], cwd=root, check=True,
                            stdout=subprocess.PIPE).stdout.decode("utf-8")
    return sorted(path for path in output.split("\0") if path)


def load_denylist(root: Path) -> list[str]:
    path = root / DENYLIST
    if not path.is_file():
        return []
    entries = (line.strip() for line in path.read_text(encoding="utf-8").splitlines())
    return [entry.lower() for entry in entries if entry and not entry.startswith("#")]


def read_text(path: Path) -> str | None:
    """The file's text, or ``None`` for a binary or oversize file (media, archives)."""
    try:
        if path.stat().st_size > MAX_BYTES:
            return None
        data = path.read_bytes()
    except OSError:
        return None
    if b"\0" in data:
        return None
    return data.decode("utf-8", errors="replace")


def scan_text(text: str, deny: list[str]) -> list[tuple[int, str]]:
    """Return ``(line, kind)`` for every personal-data match in ``text``."""
    found: list[tuple[int, str]] = []
    for number, line in enumerate(text.splitlines(), 1):
        for match in EMAIL.finditer(line):
            if not PUBLIC_EMAIL.match(match.group(0)):
                found.append((number, "email address"))
        if PHONE.search(line):
            found.append((number, "phone number"))
        if STREET.search(line):
            found.append((number, "street address"))
        if TOKEN.search(line):
            found.append((number, "API token or key"))
        lowered = line.lower()
        for index, entry in enumerate(deny, 1):
            if entry in lowered:
                found.append((number, f"deny-list entry {index}"))
    return found


def site_files(site: Path) -> list[Path]:
    return sorted(path for path in site.rglob("*") if path.is_file()) if site.is_dir() else []


def check(root: Path, files: list[str], sites: list[Path] = ()) -> list[str]:
    """Failures for the tracked ``files`` under the scanned roots and every file of the ``sites``."""
    deny = load_denylist(root)
    targets = [(name, root / name) for name in files if name.startswith(SCANNED_ROOTS)]
    for site in sites:
        targets.extend((str(path.relative_to(site.parent)), path) for path in site_files(site))
    failures = []
    for name, path in targets:
        text = read_text(path)
        if text is None:
            continue
        for number, kind in scan_text(text, deny):
            failures.append(f"{name}:{number}: {kind}")
    return failures


def main(argv: list[str] | None = None) -> int:
    from tools.paths import REPO_ROOT, SITE_DIR
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--site", action="append", type=Path, default=[],
                        help="a generated site directory to scan as well (repeatable)")
    args = parser.parse_args(argv)
    sites = [Path(SITE_DIR), *args.site]
    failures = check(REPO_ROOT, tracked_files(REPO_ROOT), sites)
    for failure in failures:
        print(failure)
    if failures:
        print(f"{len(failures)} personal-data finding(s)")
        return 1
    print("privacy check ok")
    return 0


if __name__ == "__main__":
    sys.exit(main())
