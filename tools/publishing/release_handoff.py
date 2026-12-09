"""Turn a verified preflight receipt and its CHANGELOG section into a Markdown release handoff sheet.

    python3 -m tools.publishing.release_handoff [--version X.Y.Z] [--receipt PATH] [--output PATH]

The sheet is a local handoff artifact for the person cutting the release. It states what the receipt
proves, what it does not, and the commands to check it again. It never posts, tags, deploys or decides
to release, never says an owner-only check passed, and is written under ``var/``. The same receipt,
changelog and commit always give the same bytes (no clock, no host, no absolute path).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shlex
import sys
from datetime import date
from pathlib import Path
from typing import Sequence

from tools.paths import REPO_ROOT, require_in_var  # first: it puts src/ on sys.path
from tools.verification import launch_checklist, preflight

SCHEMA = preflight.SCHEMA
DEFAULT_RECEIPT = preflight.RECEIPT
OUTPUT_DIR = REPO_ROOT / "var/handoff"
VERSION = re.compile(r"\d+\.\d+\.\d+")
SECTION = re.compile(r"^## \[(?P<name>[^\]]+)\](?: - (?P<date>\S+))?\s*$")
HEX = re.compile(r"[0-9a-f]{64}")
COMMIT = re.compile(r"[0-9a-f]{40}")
# Repository-relative guides the sheet links; each must exist (the tests check).
GUIDES = (
    ("Cutting a release", "README.md#cutting-a-release"),
    ("Launch readiness and the owner's runbook", "docs/LAUNCH.md#owners-runbook"),
    ("Current status and what CI does not prove", "docs/governance/STATUS.md"),
)


class Refused(ValueError):
    """The inputs are not a verified, matching release candidate; no sheet is written."""


def pyproject_version(text: str) -> str:
    match = re.search(r'^version\s*=\s*"([^"]+)"', text, re.MULTILINE)
    if not match or not VERSION.fullmatch(match.group(1)):
        raise Refused("pyproject.toml has no X.Y.Z version")
    return match.group(1)


def changelog_section(text: str, version: str) -> tuple[str, list[str]]:
    """The release date and body lines of ``## [version]``. Never reads the Unreleased section."""
    lines = text.splitlines()
    start = None
    for number, line in enumerate(lines):
        match = SECTION.match(line)
        if match and match["name"] == version:
            if start is not None:
                raise Refused(f"CHANGELOG.md has more than one section for {version}")
            start = number
            released = match["date"]
    if start is None:
        raise Refused(f"CHANGELOG.md has no section for {version}")
    try:
        date.fromisoformat(released or "")
    except ValueError:
        raise Refused(f"the CHANGELOG.md section for {version} has no YYYY-MM-DD release date") from None
    body: list[str] = []
    for line in lines[start + 1:]:
        if line.startswith("## "):
            break
        body.append(line)
    if "unreleased" in " ".join(body).lower():
        raise Refused(f"the CHANGELOG.md section for {version} contains text marked unreleased")
    if not any(line.startswith("- ") for line in body):
        raise Refused(f"the CHANGELOG.md section for {version} has no entries")
    return released, body


def changelog_summary(body: Sequence[str]) -> list[str]:
    """Entry counts per ``###`` heading, in file order; the entries' text is left in CHANGELOG.md."""
    counts: list[list[object]] = []
    for line in body:
        if line.startswith("### "):
            counts.append([line[4:].strip(), 0])
        elif line.startswith("- "):
            if not counts:
                counts.append(["Entries", 0])
            counts[-1][1] += 1
    return [f"- {name}: {n} {'entry' if n == 1 else 'entries'}" for name, n in counts if n]


def check_receipt(document: object, *, version: str, commit: str, config_digests: dict[str, str]) -> list[str]:
    """Reasons the receipt is not a GO for this version and commit, or []. Reads no file and no network."""
    if not isinstance(document, dict):
        return ["the receipt is not a JSON object"]
    if document.get("schema") not in preflight.SCHEMAS:
        return [f"the receipt schema is {document.get('schema')!r}, not {SCHEMA} or {preflight.SCHEMA_CANDIDATE}"]
    problems: list[str] = []
    receipt_commit = document.get("commit")
    if not isinstance(receipt_commit, str) or not COMMIT.fullmatch(receipt_commit):
        problems.append("the receipt names no full commit")
    elif receipt_commit != commit:
        problems.append(f"the receipt tests commit {receipt_commit[:12]}, not {commit[:12]}")
    if document.get("verdict") != "GO":
        problems.append(f"the receipt verdict is {document.get('verdict')!r}, not 'GO'")
    if document.get("tree_dirty") is not False:
        problems.append("the receipt does not say the tested tree was clean")
    if document.get("changed_during_run") is not False:
        problems.append("the receipt does not say the checkout stayed unchanged during the run")
    gates = document.get("gates")
    if not isinstance(gates, list) or not gates or not all(
            isinstance(row, dict) and isinstance(row.get("name"), str) and isinstance(row.get("status"), str)
            for row in gates):
        return problems + ["the receipt has no list of named gate results"]
    for row in gates:
        if row["status"] not in ("pass", "skipped", "fail"):
            problems.append(f"gate {row['name']} has the unknown status {row['status']!r}")
        elif row["status"] == "fail":
            problems.append(f"gate {row['name']} failed")
    by_name = {row["name"]: row for row in gates}
    # Requiredness comes from the configured gates, never from what the receipt says about itself.
    for gate in preflight.gates():
        if not gate.required:
            continue
        row = by_name.get(gate.name)
        if row is None:
            problems.append(f"required gate {gate.name} is missing from the receipt")
        elif row["status"] != "pass":
            problems.append(f"required gate {gate.name} did not pass (status {row['status']!r})")
    inputs = document.get("inputs")
    recorded = inputs.get("config") if isinstance(inputs, dict) else None
    if not isinstance(inputs, dict) or not isinstance(recorded, dict):
        return problems + ["the receipt records no input digests"]
    for name in ("site", "build_manifest"):
        if not isinstance(inputs.get(name), str) or not HEX.fullmatch(inputs[name]):
            problems.append(f"the receipt records no {name.replace('_', ' ')} digest")
    for name, digest in sorted(config_digests.items()):
        if recorded.get(name) != digest:
            # pyproject.toml carries the version, so this is also the check for another version.
            problems.append(f"the receipt tested a different {name} than this checkout has "
                            f"(the version in it must be {version})")
    if set(recorded) - set(config_digests):
        problems.append("the receipt records a configuration file this checkout does not have")
    rollback = document.get("rollback")
    if rollback is not None and not (isinstance(rollback, dict) and isinstance(rollback.get("name"), str)
                                     and isinstance(rollback.get("sha256"), str)
                                     and HEX.fullmatch(rollback["sha256"])
                                     and re.fullmatch(r"[\w.\-]+", rollback["name"])):
        problems.append("the receipt's rollback record is not a file name and a sha256")
    return problems


def render(document: dict, *, version: str, released: str, body: Sequence[str],
           receipt_ref: str, guide_base: str) -> str:
    inputs = document["inputs"]
    by_status: dict[str, list[str]] = {"pass": [], "skipped": []}
    for row in document["gates"]:
        by_status.setdefault(row["status"], []).append(row["name"])
    out = [f"# Release handoff: {version}", "",
           "A local handoff sheet. It does not tag, post, deploy or decide whether to release.", "",
           "## Release", "",
           f"- Version: `{version}` (released {released} in CHANGELOG.md)",
           f"- Commit: `{document['commit']}`",
           f"- Receipt verdict: {document['verdict']}, finished {document.get('finished_at', 'unrecorded')}", "",
           "## Changes", "", f"CHANGELOG.md section `[{version}]`:"]
    out += changelog_summary(body)
    out += ["", "## Artifacts", "", "| Name | sha256 |", "| --- | --- |",
            f"| staged site (digest over file names and contents) | `{inputs['site']}` |",
            f"| manifest.json of the staged site | `{inputs['build_manifest']}` |"]
    out += [f"| {name} | `{digest}` |" for name, digest in sorted(inputs["config"].items())]
    bound = document.get("candidate")
    if bound:
        out += ["", "## Release candidate bound to the receipt", "",
                f"- Candidate manifest `release-candidate.json`: sha256 `{bound['manifest_sha256']}`",
                f"- Candidate version `{bound['version']}`, source commit `{bound['source_commit']}`", "",
                "| Deliverable | Name | sha256 |", "| --- | --- | --- |"]
        out += [f"| {row['kind']} | {row['name']} | `{row['sha256']}` |" for row in bound["deliverables"]]
    else:
        out += ["", "No release candidate is bound to this receipt (it predates candidate binding); "
                "re-run `python3 -m tools.verification.preflight --candidate DIR` to bind one."]
    out += ["", "## Automated gates completed", ""]
    out += [f"- {name}: passed" for name in by_status["pass"]] or ["- none"]
    if by_status["skipped"]:
        out += ["", "Optional gates not run (they prove nothing):", ""]
        out += [f"- {name}" for name in by_status["skipped"]]
    out += ["", "## Not proved by automation: the owner's checks", "",
            "Nothing here has passed. A passing receipt is not target-device, listening or artistic acceptance.",
            ""]
    if document.get("not_covered"):
        out += [f"- Receipt note: {document['not_covered']}"]
    for number, step in launch_checklist.runbook_steps():
        out.append(f"- Open: {step.title} (runbook step {number}, {step.place})")
    out += ["", "## Rollback", ""]
    rollback = document.get("rollback")
    if rollback:
        out.append(f"- Rollback artifact: `{rollback['name']}` (sha256 `{rollback['sha256']}`)")
    else:
        out.append("- No rollback artifact is recorded in this receipt. Name the previous release's archive "
                   "before deploying anything.")
    verify = f"python3 -m tools.verification.preflight --verify-receipt {shlex.quote(receipt_ref)}"
    if bound:
        verify += " --candidate DIR"
    out += ["", "## Verify again", "", "```", verify,
            "python3 -m tools.verification.verify_version",
            "python3 -m tools.verification.verify_changelog",
            "python3 -m tools.verification.launch_checklist --owner", "```", "", "## Guides", ""]
    out += [f"- [{title}]({guide_base}/{path})" for title, path in GUIDES]
    return "\n".join(out) + "\n"


def build(receipt_path: Path, *, version: str | None = None, root: Path = REPO_ROOT,
          commit: str | None = None, output_dir: Path = OUTPUT_DIR,
          dirty: Sequence[str] | None = None, site: Path = preflight.SITE,
          candidate: Path | None = None) -> str:
    """The sheet for this receipt, or raise Refused naming every way the inputs do not match."""
    try:
        document = json.loads(Path(receipt_path).read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
        raise Refused(f"cannot read the receipt ({type(error).__name__})") from None
    try:
        actual = pyproject_version((root / "pyproject.toml").read_text(encoding="utf-8"))
        changelog = (root / "CHANGELOG.md").read_text(encoding="utf-8")
    except OSError as error:
        raise Refused(f"cannot read {Path(error.filename or 'a release file').name}") from None
    version = version or actual
    if version != actual:
        raise Refused(f"pyproject.toml says {actual}, not {version}")
    released, body = changelog_section(changelog, version)
    if commit is None:
        try:
            commit = preflight.commit_sha()
        except RuntimeError as error:
            raise Refused(str(error)) from None
    if dirty is None:
        try:
            dirty = preflight.tree_dirty()
        except RuntimeError as error:
            raise Refused(str(error)) from None
    if dirty:
        # An edit after the run (the changelog, say) was never checked by the receipt's gates.
        raise Refused(f"the working tree has uncommitted changes since the receipt ({len(dirty)} paths, "
                      f"first: {dirty[0]}); commit or discard them and re-run preflight")
    digests = {name: hashlib.sha256((root / name).read_bytes()).hexdigest()
               for name in preflight.CONFIG_INPUTS if (root / name).is_file()}
    problems = check_receipt(document, version=version, commit=commit, config_digests=digests)
    if problems:
        raise Refused("; ".join(problems))
    if document["schema"] == preflight.SCHEMA_CANDIDATE:
        if candidate is None:
            raise Refused("the receipt is bound to a release candidate; pass --candidate DIR so it is checked "
                          "byte for byte")
        found = preflight.candidate_problems(document.get("candidate"), candidate, document["commit"])
        if found:
            raise Refused("; ".join(found))
        if document["candidate"]["version"] != version:
            raise Refused(f"the bound candidate is version {document['candidate']['version']}, not {version}")
    elif "candidate" in document:
        raise Refused(f"the receipt ({document['schema']}) carries a candidate record, which only a "
                      f"{preflight.SCHEMA_CANDIDATE} receipt may; its binding was never checked")
    elif candidate is not None:
        raise Refused(f"the receipt ({document['schema']}) is not bound to a release candidate, so it cannot "
                      "vouch for one; re-run preflight with --candidate DIR")
    manifest = Path(site) / "manifest.json"
    staged = {"site": preflight.site_digest(Path(site)),
              "build_manifest": hashlib.sha256(manifest.read_bytes()).hexdigest() if manifest.is_file() else None}
    for name, current in staged.items():
        if current is None or current != document.get("inputs", {}).get(name):
            # The staged site is git-ignored, so only its digest shows an edit or rebuild after the run.
            raise Refused(f"the staged {name.replace('_', ' ')} on disk is missing or differs from the one "
                          "the receipt tested; re-run preflight")
    try:
        receipt_ref = Path(receipt_path).resolve().relative_to(root.resolve()).as_posix()
    except ValueError:
        raise Refused("the receipt must live inside the repository, so the sheet carries no personal path") from None
    # Links are relative to where the sheet is written, so they resolve when it is opened there.
    guide_base = os.path.relpath(root.resolve(), Path(output_dir).resolve()).replace(os.sep, "/")
    return render(document, version=version, released=released, body=body,
                  receipt_ref=receipt_ref, guide_base=guide_base)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--version", help="release version; default: the one in pyproject.toml")
    parser.add_argument("--receipt", type=Path, default=DEFAULT_RECEIPT)
    parser.add_argument("--output", type=Path, help="default: var/handoff/release-<version>.md")
    parser.add_argument("--candidate", type=Path, help="the release-candidate directory the receipt is bound to "
                        "(required for a preflight/3 receipt)")
    args = parser.parse_args(argv)
    try:
        version = args.version or pyproject_version((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
        output = require_in_var(args.output or OUTPUT_DIR / f"release-{version}.md", "handoff sheet")
        sheet = build(args.receipt, version=args.version, output_dir=output.parent, candidate=args.candidate)
    except (Refused, ValueError, OSError) as error:
        print(f"REFUSED: {error}", file=sys.stderr)
        return 1
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(sheet, encoding="utf-8")
    print(f"handoff sheet: {output.relative_to(REPO_ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
