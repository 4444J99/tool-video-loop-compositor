"""Check that every place that states the version states the same one, and that CHANGELOG.md records it.

``pyproject.toml`` (``[project] version``) is the one source. This check reads every other place a person
sees or a build embeds a version and compares it with that source:

* ``independent-loop-compositor --version`` (``src/independent_loop_compositor/cli.py``), run in-process;
* the Mac app's ``tools/mac-app/app_info.plist`` (``CFBundleShortVersionString``);
* the Studio help overlay (``<span id="studio-version">`` in the staged ``watch.html``).

``CHANGELOG.md`` must have a section for that version (``## [X.Y.Z]`` or ``## X.Y.Z``), and it must be the
newest released section; an ``## [Unreleased]`` section may only sit above it.

Command::

    python3 -m tools.verification.verify_version     # prints "version ok: X.Y.Z"; exit 1 on any disagreement
"""
from __future__ import annotations

import html
import io
import plistlib
import re
import sys
import tomllib
from contextlib import redirect_stdout
from pathlib import Path

from tools.paths import REPO_ROOT

PYPROJECT = Path("pyproject.toml")
PLIST = Path("tools/mac-app/app_info.plist")
CHANGELOG = Path("CHANGELOG.md")
PROGRAM = "independent-loop-compositor"
UNRELEASED = "unreleased"
# A release section heading: "## [0.2.0]", "## 0.2.0", optionally followed by " - 2026-12-01".
SECTION = re.compile(r"^## +\[?([^\]\s]+)\]?(?:\s.*)?$")
STUDIO_SPAN = re.compile(r'<span id="studio-version">Version ([^<]*)</span>')
VERSION_SHAPE = re.compile(r"^[0-9]+\.[0-9]+\.[0-9]+(?:[-.+][0-9A-Za-z.+-]+)?$")


def source_version(root: Path = REPO_ROOT) -> str:
    """The one source: ``[project] version`` in ``pyproject.toml``."""
    data = tomllib.loads((root / PYPROJECT).read_text(encoding="utf-8"))
    return str(data["project"]["version"])


def cli_version() -> str:
    """What ``independent-loop-compositor --version`` prints, without the program name."""
    from independent_loop_compositor.cli import main

    out = io.StringIO()
    with redirect_stdout(out):
        try:
            main(["--version"])
        except SystemExit:
            pass
    text = out.getvalue().strip()
    prefix = PROGRAM + " "
    return text[len(prefix):] if text.startswith(prefix) else text


def mac_app_version(root: Path = REPO_ROOT) -> str:
    """``CFBundleShortVersionString`` in the Mac app's Info.plist."""
    with (root / PLIST).open("rb") as handle:
        return str(plistlib.load(handle).get("CFBundleShortVersionString", ""))


def studio_version(page: str | None = None) -> str:
    """The version the Studio help overlay shows, read from the staged ``watch.html``."""
    if page is None:
        from simvltanea.browser import browser_studio

        page = browser_studio.studio_files()["watch.html"].decode("utf-8")
    found = STUDIO_SPAN.findall(page)
    if len(found) != 1:
        return f"<{len(found)} version marks in the Studio help overlay>"
    return html.unescape(found[0])


def changelog_problems(text: str, version: str) -> list[str]:
    """The changelog has a section for ``version``, the newest release section, with Unreleased only above it."""
    sections = [match.group(1) for line in text.splitlines() if (match := SECTION.match(line))]
    if version not in sections:
        return [f"{CHANGELOG}: no section for version {version} (add '## [{version}]' or keep it under Unreleased)"]
    problems = []
    above = sections[: sections.index(version)]
    newer = [name for name in above if name.lower() != UNRELEASED]
    if newer:
        problems.append(f"{CHANGELOG}: section {newer[0]} sits above {version}, the version pyproject.toml declares")
    if sections.count(version) > 1:
        problems.append(f"{CHANGELOG}: more than one section for {version}")
    if sum(name.lower() == UNRELEASED for name in sections) > 1:
        problems.append(f"{CHANGELOG}: more than one Unreleased section")
    return problems


def problems(root: Path = REPO_ROOT, *, cli: str | None = None, studio_page: str | None = None) -> list[str]:
    """Every disagreement with ``pyproject.toml``; empty when all places agree."""
    version = source_version(root)
    found = []
    if not VERSION_SHAPE.match(version):
        found.append(f"{PYPROJECT}: version {version!r} is not MAJOR.MINOR.PATCH")
    places = {
        f"{PROGRAM} --version": cli if cli is not None else cli_version(),
        f"{PLIST} CFBundleShortVersionString": mac_app_version(root),
        "Studio help overlay (watch.html #studio-version)": studio_version(studio_page),
    }
    for place, stated in places.items():
        if stated != version:
            found.append(f"{place}: {stated!r} differs from {PYPROJECT} {version!r}")
    changelog = root / CHANGELOG
    if not changelog.is_file():
        found.append(f"{CHANGELOG}: missing")
    else:
        found.extend(changelog_problems(changelog.read_text(encoding="utf-8"), version))
    return found


def main(argv: list[str] | None = None) -> int:
    del argv
    found = problems()
    if found:
        print("\n".join(found), file=sys.stderr)
        return 1
    print(f"version ok: {source_version()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
