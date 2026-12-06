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

from simvltanea import subprocess_retry as retry
from tools.paths import REPO_ROOT

RECEIPT = REPO_ROOT / "var/proofs/preflight/receipt.json"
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
    # A separate budget command may be added without changing this driver. Until then
    # verify_public_site's size limits are still part of the public-site gate.
    budget = REPO_ROOT / "tools/verification/verify_site_budget.py"
    return (
        Gate("version", module("tools.verification.verify_version")),
        Gate("changelog", module("tools.verification.verify_changelog")),
        Gate("doc-links", module("tools.verification.verify_doc_links")),
        Gate("privacy", module("tools.verification.verify_privacy", "--site", str(SITE))),
        Gate("archive-citations", module("tools.verification.verify_archive_citations")),
        Gate("launch-checklist", module("tools.verification.launch_checklist")),
        Gate("site-build", module("tools.publishing.build_studio_site", "--output", str(SITE))),
        Gate("site-manifest", module("tools.verification.verify_site_manifest", str(SITE))),
        Gate("site-budget", module("tools.verification.verify_site_budget", str(SITE)), False,
             lambda: budget.is_file(), "no standalone site-budget gate is present"),
        Gate("feeds-sitemap", module("tools.verification.verify_public_site", "--site-dir", str(SITE))),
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


def run(selected: Sequence[Gate], *, runner=retry.run, clock=time.monotonic) -> list[dict[str, object]]:
    results: list[dict[str, object]] = []
    for gate in selected:
        started = clock()
        if not gate.available():
            results.append({"name": gate.name, "status": "skipped", "reason": gate.unavailable_reason,
                            "required": gate.required, "duration_seconds": round(clock() - started, 3)})
            continue
        if gate.name == "site-build":
            shutil.rmtree(SITE, ignore_errors=True)
        try:
            done = runner(gate.command, cwd=REPO_ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                          timeout=1800)
            code = done.returncode
            status, reason = ("pass", "passed") if code == 0 else ("fail", f"exited with status {code}")
        except (OSError, subprocess.SubprocessError) as error:
            status, reason = "fail", f"could not run ({type(error).__name__})"
        results.append({"name": gate.name, "status": status, "reason": reason, "required": gate.required,
                        "duration_seconds": round(clock() - started, 3)})
    return results


def is_go(results: Sequence[dict[str, object]]) -> bool:
    return not any(row["status"] == "fail" or
                   (row["status"] == "skipped" and row["required"]) for row in results)


def write_receipt(results: Sequence[dict[str, object]], path: Path = RECEIPT) -> dict[str, object]:
    document = {"schema": "simvltanea.preflight/1", "commit": commit_sha(),
                "checked_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "verdict": "GO" if is_go(results) else "NO-GO", "gates": list(results)}
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(document, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return document


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--list", action="store_true", help="list gate names without running them")
    parser.add_argument("--only", metavar="NAME", help="run one named gate")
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
    document = write_receipt(results)
    print(f"receipt: {RECEIPT.relative_to(REPO_ROOT)}")
    print(document["verdict"])
    return 0 if document["verdict"] == "GO" else 1


if __name__ == "__main__":
    raise SystemExit(main())
