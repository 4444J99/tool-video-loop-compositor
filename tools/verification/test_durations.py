"""Run pytest (or read its durations log) and enforce the suite duration policy."""

from __future__ import annotations

import argparse
from dataclasses import dataclass
from pathlib import Path
import re
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

from simvltanea import subprocess_retry as retry

from conftest import duration_class


DEFAULT_TIMEOUT_SECONDS = 300.0
TIMEOUT_MARGIN_SECONDS = 30.0
SLOWEST_COUNT = 25
_DURATION = re.compile(r"^\s*(?P<seconds>\d+(?:\.\d+)?)s\s+(?P<phase>call|setup|teardown)\s+(?P<nodeid>.+?)\s*$")
_TOTAL = re.compile(r"\bin\s+(?P<seconds>\d+(?:\.\d+)?)s(?:\s|$)")


@dataclass(frozen=True)
class Duration:
    seconds: float
    nodeid: str


def parse_log(text: str) -> tuple[list[Duration], float]:
    """Read pytest's stable ``--durations`` lines and terminal total."""
    durations: list[Duration] = []
    totals: list[float] = []
    for line in text.splitlines():
        match = _DURATION.match(line)
        if match and match.group("phase") == "call":
            durations.append(Duration(float(match.group("seconds")), match.group("nodeid")))
        summary = _TOTAL.search(line)
        if summary:
            totals.append(float(summary.group("seconds")))
    if not durations:
        raise ValueError("no pytest call durations found; produce the log with --durations=0")
    return durations, max(totals) if totals else sum(item.seconds for item in durations)


def report(text: str) -> int:
    durations, total = parse_log(text)
    slowest = sorted(durations, key=lambda item: (-item.seconds, item.nodeid))[:SLOWEST_COUNT]
    print(f"{len(slowest)} slowest tests (of {len(durations)} recorded):")
    for item in slowest:
        category = duration_class(item.nodeid) or "default"
        print(f"{item.seconds:8.2f}s  [{category}] {item.nodeid}")
    print(f"Total: {total:.2f}s")

    limit = DEFAULT_TIMEOUT_SECONDS - TIMEOUT_MARGIN_SECONDS
    violations = [item for item in durations if duration_class(item.nodeid) is None and item.seconds > limit]
    if violations:
        print(f"ERROR: {len(violations)} unmarked test(s) exceeded the {limit:.0f}s timeout margin:", file=sys.stderr)
        for item in sorted(violations, key=lambda value: -value.seconds):
            print(f"  {item.seconds:.2f}s {item.nodeid}", file=sys.stderr)
        return 1
    return 0


def run_suite() -> tuple[str, int]:
    with tempfile.NamedTemporaryFile(prefix="pytest-durations-", suffix=".log", delete=False) as output:
        log = Path(output.name)
    try:
        result = retry.run(
            [sys.executable, "-m", "pytest", "-q", "--durations=0"],
            capture_output=True, text=True, timeout=7200,
        )
        text = result.stdout + result.stderr
        log.write_text(text, encoding="utf-8")
        return text, result.returncode
    finally:
        log.unlink(missing_ok=True)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--durations", type=Path, help="existing pytest --durations=0 log")
    args = parser.parse_args(argv)
    if args.durations:
        text, suite_status = args.durations.read_text(encoding="utf-8"), 0
    else:
        text, suite_status = run_suite()
        print(text, end="" if text.endswith("\n") else "\n")
    try:
        policy_status = report(text)
    except ValueError as error:
        parser.error(str(error))
    return suite_status or policy_status


if __name__ == "__main__":
    raise SystemExit(main())
