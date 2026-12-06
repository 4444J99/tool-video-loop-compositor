"""Pin the verification dependencies: ``constraints/verification.txt`` against ``pyproject.toml``.

CI installs the ``verification`` extra. Unpinned, a new release of any package it pulls in can turn main
red with no change in this repository. ``constraints/verification.txt`` lists the exact version of every
package the extra installs, and ``pip install -c constraints/verification.txt -e ".[verification]"`` then
installs the same set on every run.

The file has two blocks. ``# direct`` lists every requirement named by ``[project.optional-dependencies]
verification`` in ``pyproject.toml``; ``# transitive`` lists everything those pull in.

Commands::

    python3 -m tools.verification.sync_constraints --check   # the gate; exit 1 on any disagreement
    python3 -m tools.verification.sync_constraints --write   # regenerate from the installed environment

``--check`` fails when pyproject adds a requirement the file lacks, when the file still carries one
pyproject dropped, when a pinned version does not satisfy the pyproject range, or when the file is not a
list of exact ``name==version`` pins. ``--write`` reads the environment where the extra is installed, so
run it in a clean virtual environment after ``pip install -e ".[verification]"``.
"""
from __future__ import annotations

import argparse
import sys
import tomllib
from importlib import metadata
from pathlib import Path

from packaging.requirements import InvalidRequirement, Requirement
from packaging.utils import canonicalize_name
from packaging.version import InvalidVersion, Version

from tools.paths import REPO_ROOT

PYPROJECT = Path("pyproject.toml")
CONSTRAINTS = Path("constraints/verification.txt")
EXTRA = "verification"
DIRECT_HEADER = "# direct"
TRANSITIVE_HEADER = "# transitive"
HEADER = (
    "# Exact versions of the `verification` extra and everything it installs.\n"
    "# Install with: pip install -c constraints/verification.txt -e \".[verification]\"\n"
    "# Refresh with: python3 -m tools.verification.sync_constraints --write\n"
    "# Gate: python3 -m tools.verification.sync_constraints --check\n"
)


def direct_requirements(root: Path = REPO_ROOT) -> dict[str, Requirement]:
    """The requirements the ``verification`` extra names, keyed by canonical name."""
    data = tomllib.loads((root / PYPROJECT).read_text(encoding="utf-8"))
    names = data["project"]["optional-dependencies"][EXTRA]
    return {canonicalize_name(r.name): r for r in map(Requirement, names)}


def parse(text: str) -> tuple[dict[str, str], dict[str, str], list[str]]:
    """Read a constraints file: (direct pins, transitive pins, problems)."""
    direct: dict[str, str] = {}
    transitive: dict[str, str] = {}
    problems: list[str] = []
    block = None
    for number, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        if line == DIRECT_HEADER:
            block = direct
        elif line == TRANSITIVE_HEADER:
            block = transitive
        elif not line or line.startswith("#"):
            continue
        elif block is None:
            problems.append(f"line {number}: pin {line!r} sits before a '{DIRECT_HEADER}' or '{TRANSITIVE_HEADER}' header")
        else:
            try:
                req = Requirement(line)
            except InvalidRequirement:
                problems.append(f"line {number}: {line!r} is not a requirement")
                continue
            specs = list(req.specifier)
            if len(specs) != 1 or specs[0].operator != "==" or "*" in specs[0].version or req.extras or req.marker:
                problems.append(f"line {number}: {line!r} must be an exact name==version pin")
                continue
            name = canonicalize_name(req.name)
            if name in direct or name in transitive:
                problems.append(f"line {number}: {req.name} is pinned twice")
            block[name] = specs[0].version
    return direct, transitive, problems


def problems(root: Path = REPO_ROOT) -> list[str]:
    """Every way the constraints file disagrees with pyproject.toml; empty when they agree."""
    path = root / CONSTRAINTS
    if not path.is_file():
        return [f"{CONSTRAINTS} is missing; run: python3 -m tools.verification.sync_constraints --write"]
    wanted = direct_requirements(root)
    direct, transitive, found = parse(path.read_text(encoding="utf-8"))
    for name, req in sorted(wanted.items()):
        pinned = direct.get(name)
        if pinned is None:
            where = " (it is listed under transitive)" if name in transitive else ""
            found.append(f"{CONSTRAINTS} lacks {req.name}, which pyproject.toml requires{where}")
            continue
        try:
            ok = req.specifier.contains(Version(pinned), prereleases=True)
        except InvalidVersion:
            found.append(f"{req.name}=={pinned} is not a valid version")
            continue
        if not ok:
            found.append(f"{req.name}=={pinned} does not satisfy pyproject.toml's {req.name}{req.specifier}")
    for name in sorted(set(direct) - set(wanted)):
        found.append(f"{CONSTRAINTS} still pins {name}, which pyproject.toml no longer requires")
    return found


def _closure(wanted: dict[str, Requirement]) -> dict[str, str]:
    """Installed versions of everything the extra pulls in, direct requirements included."""
    seen: dict[str, str] = {}
    queue = list(wanted.values())
    while queue:
        req = queue.pop()
        if req.marker is not None and not req.marker.evaluate({"extra": ""}):
            continue
        name = canonicalize_name(req.name)
        if name in seen:
            continue
        try:
            dist = metadata.distribution(req.name)
        except metadata.PackageNotFoundError:
            raise SystemExit(f"{req.name} is not installed; run: pip install -e \".[{EXTRA}]\" in a clean environment first")
        seen[name] = dist.version
        queue.extend(Requirement(text) for text in dist.requires or [])
    return seen


def render(root: Path = REPO_ROOT) -> str:
    """The constraints file for the environment this interpreter runs in."""
    wanted = direct_requirements(root)
    installed = _closure(wanted)
    names = {name: canonicalize_name(r.name) for name, r in wanted.items()}
    lines = [HEADER.rstrip("\n"), "", DIRECT_HEADER]
    lines += [f"{wanted[n].name}=={installed[n]}" for n in sorted(names)]
    lines += ["", TRANSITIVE_HEADER]
    lines += [f"{metadata.distribution(n).metadata['Name']}=={v}" for n, v in sorted(installed.items()) if n not in wanted]
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None, root: Path = REPO_ROOT) -> int:
    parser = argparse.ArgumentParser(prog="sync_constraints", description=__doc__.split("\n")[0])
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check", action="store_true", help="fail if the file and pyproject.toml disagree")
    mode.add_argument("--write", action="store_true", help="regenerate the file from the installed environment")
    args = parser.parse_args(argv)
    if args.write:
        text = render(root)
        target = root / CONSTRAINTS
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8", newline="\n")
        found = problems(root)
        if found:
            print("\n".join(found), file=sys.stderr)
            return 1
        print(f"wrote {CONSTRAINTS}")
        return 0
    found = problems(root)
    if found:
        print("constraints out of date:\n" + "\n".join(f"- {p}" for p in found), file=sys.stderr)
        return 1
    print("constraints ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
