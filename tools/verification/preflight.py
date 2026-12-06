#!/usr/bin/env python3
"""Run every launch gate and leave one machine-readable go-live receipt."""

from __future__ import annotations

import argparse
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
from typing import Callable, Sequence

from tools.paths import REPO_ROOT  # first: it puts src/ on sys.path for a checkout without an install
from simvltanea import subprocess_retry as retry
from tools.verification import offline_release_candidate, release_candidate

RECEIPT = REPO_ROOT / "var/proofs/preflight/receipt.json"
PARTIAL_RECEIPT = REPO_ROOT / "var/proofs/preflight/partial-receipt.json"
LOG_DIR = REPO_ROOT / "var/proofs/preflight/logs"
SITE = REPO_ROOT / "var/site/preflight"
SCHEMA = "simvltanea.preflight/2"
# A receipt written with --candidate: the same proof plus a record of the one release candidate it covers.
SCHEMA_CANDIDATE = "simvltanea.preflight/3"
SCHEMAS = (SCHEMA, SCHEMA_CANDIDATE)
CLOCK_SKEW = timedelta(minutes=5)
# Configuration a build or deploy reads; an edit after the run makes the receipt stale.
CONFIG_INPUTS = ("pyproject.toml", "package.json", "wrangler.toml", "wrangler.jsonc")


@dataclass(frozen=True)
class Gate:
    name: str
    command: tuple[str, ...]
    required: bool = True
    available: Callable[[], bool] = lambda: True
    unavailable_reason: str = "not configured"


def gates(live_url: str | None = None) -> tuple[Gate, ...]:
    py = sys.executable
    module = lambda name, *args: (py, "-m", name, *args)
    # The budget command is optional until it lands; the gate is skipped while the file is absent.
    budget = REPO_ROOT / "tools/verification/verify_site_budget.py"
    rendered = REPO_ROOT / "tools/verification/verify_rendered_budget.py"
    return (
        Gate("version", module("tools.verification.verify_version")),
        Gate("changelog", module("tools.verification.verify_changelog")),
        Gate("doc-links", module("tools.verification.verify_doc_links")),
        Gate("archive-citations", module("tools.verification.verify_archive_citations")),
        Gate("launch-checklist", module("tools.verification.launch_checklist")),
        Gate("site-build", module("tools.publishing.build_studio_site", "--output", str(SITE))),
        Gate("iteration-playback", module("tools.verification.verify_iteration_playback", "--site", str(SITE))),
        # After the build: it must scan the site built in this run, not a missing or stale folder.
        Gate("privacy", module("tools.verification.verify_privacy", "--site", str(SITE))),
        Gate("site-manifest", module("tools.verification.verify_site_manifest", str(SITE))),
        Gate("site-budget", module("tools.verification.verify_site_budget", "--site-dir", str(SITE)), False,
             lambda: budget.is_file(), "no standalone site-budget gate is present"),
        Gate("rendered-budget", module("tools.verification.verify_rendered_budget", "--site-dir", str(SITE)), False,
             lambda: rendered.is_file(), "no rendered-page budget gate is present"),
        Gate("feeds-sitemap", module("tools.verification.verify_studio_feeds", "--site-dir", str(SITE))),
        Gate("live-site", module("tools.verification.verify_live_site", "--pages", "--live", "--url", live_url or ""),
             False, lambda: live_url is not None, "--live URL was not supplied"),
        Gate("live-studio", module("tools.verification.verify_live_studio", "--url", live_url or ""),
             False, lambda: live_url is not None, "--live URL was not supplied"),
    )


def commit_sha() -> str:
    done = retry.run(["git", "rev-parse", "--verify", "HEAD^{commit}"], cwd=REPO_ROOT,
                     capture_output=True, text=True, timeout=30)
    if done.returncode != 0:
        raise RuntimeError("cannot determine the commit SHA")
    return done.stdout.strip()


def save_log(name: str, output: str) -> str:
    """Keep a failing gate's output out of the receipt but where the owner can read it."""
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    (LOG_DIR / f"{name}.log").write_text(output, encoding="utf-8")
    return f"var/proofs/preflight/logs/{name}.log"


def run(selected: Sequence[Gate], *, runner=retry.run, clock=time.monotonic) -> list[dict[str, object]]:
    results: list[dict[str, object]] = []
    for gate in selected:
        started = clock()
        if not gate.available():
            results.append({"name": gate.name, "status": "skipped", "reason": gate.unavailable_reason,
                            "required": gate.required, "duration_seconds": round(clock() - started, 3)})
            continue
        # A launch failure may happen before a child process can produce output. Remove
        # an earlier run's log so main() never presents that stale output as current.
        (LOG_DIR / f"{gate.name}.log").unlink(missing_ok=True)
        if gate.name == "site-build":
            shutil.rmtree(SITE, ignore_errors=True)
        try:
            done = runner(gate.command, cwd=REPO_ROOT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                          text=True, timeout=1800)
            code = done.returncode
            output = done.stdout if isinstance(getattr(done, "stdout", None), str) else ""
            if code == 0:
                status, reason = "pass", "passed"
            else:
                status, reason = "fail", f"exited with status {code}"
                reason += f"; output in {save_log(gate.name, output)}"
        except (OSError, subprocess.SubprocessError) as error:
            status, reason = "fail", f"could not run ({type(error).__name__})"
        results.append({"name": gate.name, "status": status, "reason": reason, "required": gate.required,
                        "duration_seconds": round(clock() - started, 3)})
    return results


def is_go(results: Sequence[dict[str, object]]) -> bool:
    return not any(row["status"] == "fail" or
                   (row["status"] == "skipped" and row["required"]) for row in results)


def tree_dirty() -> list[str]:
    """Repo-relative paths that differ from HEAD (tracked edits and untracked, unignored files)."""
    done = retry.run(["git", "status", "--porcelain", "--untracked-files=all"], cwd=REPO_ROOT,
                     capture_output=True, text=True, timeout=60)
    if done.returncode != 0:
        raise RuntimeError("cannot determine whether the working tree is clean")
    return sorted(line[3:] for line in done.stdout.splitlines() if line.strip())


def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def site_digest(site: Path) -> str | None:
    """One digest over every file name and content of a staged site, or None if it is absent."""
    if not site.is_dir():
        return None
    outer = hashlib.sha256()
    for path in sorted(site.rglob("*")):
        if path.is_symlink():
            # A link is an edit too (a published site must have none); bind its name and target.
            outer.update(path.relative_to(site).as_posix().encode("utf-8") + b"\0symlink:" + os.readlink(path).encode("utf-8", "surrogateescape") + b"\n")
        elif path.is_file():
            outer.update(path.relative_to(site).as_posix().encode("utf-8") + b"\0" + _digest(path).encode() + b"\n")
    return outer.hexdigest()


def input_digests(site: Path = SITE, root: Path | None = None) -> dict[str, object]:
    root = root or REPO_ROOT
    manifest = site / "manifest.json"
    return {"site": site_digest(site),
            "build_manifest": _digest(manifest) if manifest.is_file() else None,
            "config": {name: _digest(root / name) for name in CONFIG_INPUTS if (root / name).is_file()}}


def checkout_state() -> dict[str, object]:
    """Who the checkout is right now: HEAD, dirty paths and configuration digests."""
    return {"commit": commit_sha(), "dirty": tree_dirty(), "config": input_digests(SITE)["config"]}


def candidate_record(directory: Path) -> tuple[dict[str, object] | None, list[str]]:
    """Verify a release-candidate directory and return the record a receipt binds, or the reasons it cannot.

    The record holds only digests, versions, the commit and plain file names: no path, host or private data.
    """
    problems = release_candidate.verify_candidate(directory)
    if problems:
        return None, problems
    manifest = Path(directory) / release_candidate.MANIFEST_NAME
    document = json.loads(manifest.read_text(encoding="utf-8"))
    return ({"manifest_sha256": _digest(manifest), "version": document["version"],
             "source_commit": document["source_commit"],
             "deliverables": sorted(({"kind": row["kind"], "name": row["name"], "sha256": row["sha256"],
                                      "bytes": row["bytes"]} for row in document["deliverables"]),
                                     key=lambda row: row["kind"])}, [])


def _valid_candidate_record(record: object) -> bool:
    if not isinstance(record, dict):
        return False
    rows = record.get("deliverables")
    return (isinstance(record.get("manifest_sha256"), str) and bool(release_candidate.HEX.fullmatch(record["manifest_sha256"]))
            and isinstance(record.get("version"), str) and bool(release_candidate.VERSION.fullmatch(record["version"]))
            and isinstance(record.get("source_commit"), str) and bool(release_candidate.COMMIT.fullmatch(record["source_commit"]))
            and isinstance(rows, list) and all(isinstance(r, dict) and isinstance(r.get("kind"), str) for r in rows)
            and sorted(r["kind"] for r in rows) == sorted(offline_release_candidate.REQUIRED_KINDS)
            and all(isinstance(r.get("name"), str) and isinstance(r.get("bytes"), int)
                    and isinstance(r.get("sha256"), str) and release_candidate.HEX.fullmatch(r["sha256"])
                    for r in rows))


def _utc(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).isoformat(timespec="seconds")


def write_receipt(results: Sequence[dict[str, object]], path: Path = RECEIPT,
                  *, partial: bool = False, started_at: datetime | None = None,
                  finished_at: datetime | None = None, site: Path | None = None,
                  before: dict[str, object] | None = None, candidate: dict[str, object] | None = None,
                  candidate_after: dict[str, object] | None = None) -> dict[str, object]:
    verdict = "GO" if is_go(results) else "NO-GO"
    if partial:
        # A subset of the gates can never be a go-live verdict.
        verdict = "PARTIAL-PASS" if verdict == "GO" else "NO-GO"
    finished = finished_at or datetime.now(timezone.utc)
    started = started_at or finished
    after = {"commit": commit_sha(), "dirty": tree_dirty(),
             "config": input_digests(site if site is not None else SITE)["config"]}
    start = before or after
    # The checkout must be the same one at the start and the end, or no single commit was tested.
    changed = start != after or (candidate is not None and candidate_after != candidate)
    if changed and verdict != "NO-GO":
        verdict = "NO-GO"
    dirty = sorted(set(start["dirty"]) | set(after["dirty"]))
    document = {"schema": SCHEMA_CANDIDATE if candidate is not None else SCHEMA, "commit": start["commit"], "changed_during_run": changed,
                "tree_dirty": bool(dirty), "dirty_paths": dirty[:50],
                "started_at": _utc(started), "finished_at": _utc(finished),
                "selected_gates": [row["name"] for row in results],
                "inputs": input_digests(site if site is not None else SITE),
                "verdict": verdict, "gates": list(results),
                "not_covered": "owner-only device and physical-Mac checks were not run by preflight"}
    if candidate is not None:
        document["candidate"] = candidate
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(document, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return document


def candidate_problems(recorded: object, directory: Path, commit: str) -> list[str]:
    """Reasons the directory is not byte-for-byte the candidate a receipt recorded, or []."""
    if not _valid_candidate_record(recorded):
        return ["malformed receipt: the candidate record must hold the manifest digest, version, commit "
                "and the wheel, sdist and public-site digests"]
    current, problems = candidate_record(directory)
    if current is None:
        return [f"the candidate is not a valid release candidate: {problem}" for problem in problems]
    found: list[str] = []
    if current["source_commit"] != recorded["source_commit"]:
        found.append(f"the candidate was built from commit {str(current['source_commit'])[:12]}, but the receipt "
                     f"recorded {str(recorded['source_commit'])[:12]}")
    if current["version"] != recorded["version"]:
        found.append(f"the candidate is version {current['version']}, but the receipt recorded {recorded['version']}")
    if recorded["source_commit"] != commit:
        found.append("the receipt's candidate was not built from the commit the receipt tested")
    if current["manifest_sha256"] != recorded["manifest_sha256"]:
        found.append("the candidate manifest differs from the one the receipt recorded (a different or edited candidate)")
    if current["deliverables"] != sorted(recorded["deliverables"], key=lambda row: row["kind"]):
        found.append("the candidate deliverables differ from the ones the receipt recorded")
    return found


def verify_receipt(path: Path = RECEIPT, *, max_age: timedelta | None = None, now: datetime | None = None,
                   site: Path | None = None, configured: Sequence[Gate] | None = None,
                   candidate: Path | None = None) -> list[str]:
    """Return one reason per way the receipt is not proof for this checkout, or []. Never networks."""
    try:
        document = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
        return [f"{path}: cannot read the receipt ({type(error).__name__}); run preflight to write one"]
    if not isinstance(document, dict):
        return [f"{path}: malformed receipt (root must be an object)"]
    schema = document.get("schema")
    if schema not in SCHEMAS:
        return [f"{path}: receipt schema {schema!r} is not {SCHEMA} or {SCHEMA_CANDIDATE}; it predates commit, "
                "input and timing proof, so re-run `python3 -m tools.verification.preflight` to upgrade it"]
    if schema == SCHEMA and candidate is not None:
        return [f"{path}: this {SCHEMA} receipt is not bound to any release candidate, so it cannot prove "
                "one; re-run `python3 -m tools.verification.preflight --candidate DIR`"]
    if schema == SCHEMA_CANDIDATE and candidate is None:
        return [f"{path}: this receipt is bound to a release candidate; verify it with "
                "`--verify-receipt PATH --candidate DIR` so the candidate is checked too"]
    problems: list[str] = []
    gates_field = document.get("gates")
    if not isinstance(gates_field, list) or not all(isinstance(row, dict) and isinstance(row.get("name"), str)
                                                    and isinstance(row.get("status"), str) for row in gates_field):
        return [f"{path}: malformed receipt (gates must be a list of named results)"]
    for key in ("commit", "started_at", "finished_at", "verdict"):
        if not isinstance(document.get(key), str) or not document[key]:
            problems.append(f"malformed receipt: {key} must be a non-empty string")
    if not isinstance(document.get("tree_dirty"), bool):
        problems.append("malformed receipt: tree_dirty must be true or false")
    inputs = document.get("inputs")
    if not isinstance(inputs, dict) or not isinstance(inputs.get("config"), dict):
        problems.append("malformed receipt: inputs must record the site, build manifest and config digests")
    times: dict[str, datetime] = {}
    for key in ("started_at", "finished_at"):
        try:
            moment = datetime.fromisoformat(str(document.get(key)))
            if moment.tzinfo is None or moment.utcoffset() != timedelta(0):
                raise ValueError("not UTC")
            times[key] = moment
        except ValueError:
            problems.append(f"malformed receipt: {key} must be an ISO-8601 UTC timestamp")
    if len(times) == 2 and times["finished_at"] < times["started_at"]:
        problems.append("malformed receipt: finished_at is before started_at")
    if problems:
        return [f"{path}: {problem}" for problem in problems]

    if document.get("changed_during_run") is not False:
        problems.append("the checkout changed while preflight ran (or the receipt does not say it did not)")
    if document["verdict"] != "GO":
        problems.append(f"verdict is {document['verdict']}, not GO (a partial or failed run is not go-live proof)")
    by_name = {row["name"]: row for row in gates_field}
    for row in gates_field:
        if row["status"] == "fail":
            problems.append(f"gate {row['name']} failed")
    for gate in (configured if configured is not None else gates()):
        if not gate.required:
            continue
        row = by_name.get(gate.name)
        if row is None:
            problems.append(f"required gate {gate.name} is missing from the receipt")
        elif row["status"] != "pass":
            problems.append(f"required gate {gate.name} did not pass (status {row['status']!r})")
    try:
        head = commit_sha()
        if document["commit"] != head:
            problems.append(f"receipt tests commit {document['commit'][:12]}, but HEAD is {head[:12]}")
        if document["tree_dirty"]:
            problems.append("the tested tree was dirty, so no commit names what was proven")
        if tree_dirty():
            problems.append("the working tree has uncommitted changes since the receipt")
    except RuntimeError as error:
        problems.append(str(error))
    staged = site if site is not None else SITE
    current = input_digests(staged)
    for name in ("site", "build_manifest"):
        if not isinstance(inputs.get(name), str) or not isinstance(current[name], str):
            problems.append(f"the staged {name.replace('_', ' ')} is missing from the receipt or from disk, "
                            "so there is nothing to verify")
    links = sorted(p.relative_to(staged).as_posix() for p in staged.rglob("*") if p.is_symlink()) if staged.is_dir() else []
    if links:
        problems.append(f"the staged site contains symlink {links[0]}, which a published site must not")
    if current["site"] != inputs.get("site"):
        problems.append("the staged site differs from the one the receipt tested (edited or missing)")
    if current["build_manifest"] != inputs.get("build_manifest"):
        problems.append("the build manifest differs from the one the receipt tested")
    if current["config"] != inputs["config"]:
        problems.append("a configuration input differs from the one the receipt tested")
    if schema == SCHEMA_CANDIDATE:
        problems.extend(candidate_problems(document.get("candidate"), candidate, document["commit"]))
    if max_age is not None:
        age = (now or datetime.now(timezone.utc)) - times["finished_at"]
        if age < -CLOCK_SKEW:
            problems.append("the receipt is dated in the future, so its age cannot be trusted")
        elif age > max_age:
            problems.append(f"the receipt is {age} old, over the allowed {max_age}")
    return [f"{path}: {problem}" for problem in problems]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--list", action="store_true", help="list gate names without running them")
    parser.add_argument("--only", metavar="NAME", help="run one named gate (never a go-live verdict; writes partial-receipt.json)")
    parser.add_argument("--verify-receipt", nargs="?", const=str(RECEIPT), metavar="PATH",
                        help="check an existing receipt against this checkout instead of running gates (no network)")
    parser.add_argument("--max-age-hours", type=float, metavar="H",
                        help="with --verify-receipt: refuse a receipt finished longer ago than this")
    parser.add_argument("--candidate", type=Path, metavar="DIR",
                        help="bind the receipt to this verified release candidate; with --verify-receipt, "
                             "check the receipt and the candidate still match byte for byte")
    parser.add_argument("--live", metavar="URL", help="also check this deployed site and Studio")
    args = parser.parse_args(argv)
    if args.max_age_hours is not None and not args.verify_receipt:
        parser.error("--max-age-hours needs --verify-receipt")
    if args.verify_receipt:
        age = timedelta(hours=args.max_age_hours) if args.max_age_hours is not None else None
        problems = verify_receipt(Path(args.verify_receipt), max_age=age, candidate=args.candidate)
        for problem in problems:
            print(f"REFUSED: {problem}")
        print("receipt is NOT valid proof" if problems else "receipt ok: GO for this exact commit and its inputs")
        return 1 if problems else 0
    if args.candidate and (args.only or args.list):
        parser.error("--candidate needs a full run: it cannot be combined with --only or --list")
    configured = gates(args.live)
    if args.list:
        for gate in configured:
            print(gate.name)
        return 0
    if args.only and args.only not in {gate.name for gate in configured}:
        parser.error(f"unknown gate: {args.only}")
    selected = tuple(gate for gate in configured if not args.only or gate.name == args.only)
    record = None
    if args.candidate:
        # Verify the candidate first: a receipt is never written for a candidate that is not consistent.
        record, reasons = candidate_record(args.candidate)
        if record is None or record["source_commit"] != commit_sha():
            for reason in reasons or ["the candidate was built from a different commit than HEAD"]:
                print(f"REFUSED: candidate: {reason}")
            return 1
    started = datetime.now(timezone.utc)
    before = checkout_state()
    results = run(selected)
    print(f"{'GATE':<20} {'RESULT':<8} REASON")
    for row in results:
        print(f"{row['name']:<20} {str(row['status']).upper():<8} {row['reason']}")
    partial = bool(args.only)
    target = PARTIAL_RECEIPT if partial else RECEIPT
    document = write_receipt(results, target, partial=partial, started_at=started, before=before, candidate=record,
                             candidate_after=candidate_record(args.candidate)[0] if args.candidate else None)
    for row in results:
        if row["status"] == "fail":
            log = LOG_DIR / f"{row['name']}.log"
            if log.is_file():
                tail = log.read_text(encoding="utf-8", errors="replace").strip().splitlines()[-5:]
                print(f"--- {row['name']} (last lines)")
                print("\n".join(tail))
    shown = target.relative_to(REPO_ROOT) if target.is_relative_to(REPO_ROOT) else target
    print(f"receipt: {shown}")
    print(document["verdict"])
    return 0 if document["verdict"] in ("GO", "PARTIAL-PASS") else 1


if __name__ == "__main__":
    raise SystemExit(main())
