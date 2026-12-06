#!/usr/bin/env python3
"""Run every launch gate and leave one machine-readable go-live receipt."""

from __future__ import annotations

import argparse
from dataclasses import dataclass
from datetime import datetime, timezone
import json
from pathlib import Path
import shutil
import subprocess
import sys
import time
from typing import Callable, Sequence

from tools.paths import REPO_ROOT  # first: it puts src/ on sys.path for a checkout without an install
from simvltanea import subprocess_retry as retry

RECEIPT = REPO_ROOT / "var/proofs/preflight/receipt.json"
PARTIAL_RECEIPT = REPO_ROOT / "var/proofs/preflight/partial-receipt.json"
LOG_DIR = REPO_ROOT / "var/proofs/preflight/logs"
SITE = REPO_ROOT / "var/site/preflight"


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


def write_receipt(results: Sequence[dict[str, object]], path: Path = RECEIPT,
                  *, partial: bool = False) -> dict[str, object]:
    verdict = "GO" if is_go(results) else "NO-GO"
    if partial:
        # A subset of the gates can never be a go-live verdict.
        verdict = "PARTIAL-PASS" if verdict == "GO" else "NO-GO"
    document = {"schema": "simvltanea.preflight/1", "commit": commit_sha(),
                "checked_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "verdict": verdict, "gates": list(results)}
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(document, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return document


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--list", action="store_true", help="list gate names without running them")
    parser.add_argument("--only", metavar="NAME", help="run one named gate (never a go-live verdict; writes partial-receipt.json)")
    parser.add_argument("--live", metavar="URL", help="also check this deployed site and Studio")
    args = parser.parse_args(argv)
    configured = gates(args.live)
    if args.list:
        for gate in configured:
            print(gate.name)
        return 0
    if args.only and args.only not in {gate.name for gate in configured}:
        parser.error(f"unknown gate: {args.only}")
    selected = tuple(gate for gate in configured if not args.only or gate.name == args.only)
    results = run(selected)
    print(f"{'GATE':<20} {'RESULT':<8} REASON")
    for row in results:
        print(f"{row['name']:<20} {str(row['status']).upper():<8} {row['reason']}")
    partial = bool(args.only)
    target = PARTIAL_RECEIPT if partial else RECEIPT
    document = write_receipt(results, target, partial=partial)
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
