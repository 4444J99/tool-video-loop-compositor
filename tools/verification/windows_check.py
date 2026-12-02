"""Run the Windows checks on this computer and write a receipt anyone can verify.

The launch checklist asks the owner to "run the three checks once on a Windows PC". This is that step as one
command. It works the same from PowerShell, cmd, macOS and Linux; no POSIX shell is assumed::

    py -3 -m tools.verification.windows_check
    py -3 -m tools.verification.windows_check --verify-receipt var\\proofs\\windows-check\\receipt.json

A run first checks the prerequisites, one plain line each: Python 3.12 or newer, Git and a clean checkout, FFmpeg
and ffprobe through the existing ``doctor``, pytest, and a Chromium-family browser that Playwright can launch.
If any is missing it stops there and writes nothing. Otherwise it runs the three test files named in
docs/authoring/WINDOWS_AND_MAC.md, each in its own pytest child, and writes a JSON receipt to
``var/proofs/windows-check/receipt.json``.

The receipt has three parts:

* ``body``: the commit, the operating system, Python, FFmpeg, ffprobe, Playwright, pytest and browser versions, and
  each check's result. Keys are sorted and nothing in it depends on the clock, so the same computer and commit give
  the same bytes.
* ``digest``: ``sha256:`` of the body in canonical JSON (sorted keys, no spaces, UTF-8).
* ``timings``: how long each step took, in seconds. It is kept apart from the body so the body stays deterministic;
  the digest does not cover it.

The receipt is built only from those named fields, and is refused before it is written if it would still contain
this computer's user name, host name or home folder, or any path under a user folder.

``--verify-receipt PATH`` re-reads a receipt, recomputes its digest, confirms the commit exists in this repository,
that the checks ran on an unmodified checkout, and that every check passed. It prints one line and exits 0 only if
all of that holds.
"""
from __future__ import annotations

import argparse
import getpass
import hashlib
import json
import os
import platform
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import xml.etree.ElementTree as ElementTree
from dataclasses import dataclass
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Any, Callable

from tools.paths import PROOFS_DIR, REPO_ROOT, require_in_var

SCHEMA = "windows-check-receipt/v1"
MINIMUM_PYTHON = (3, 12)
OUTPUT_DIR = PROOFS_DIR / "windows-check"
DEFAULT_RECEIPT = OUTPUT_DIR / "receipt.json"
CHECK_TIMEOUT_SECONDS = 900
PROBE_TIMEOUT_SECONDS = 60
IS_WINDOWS = os.name == "nt"
_HEX40 = re.compile(r"^[0-9a-f]{40}$")
_DIGEST = re.compile(r"^sha256:[0-9a-f]{64}$")
# A path inside someone's user folder, in Windows, macOS or Linux form, whoever's it is.
_USER_FOLDER = re.compile(r"(?i)(?:\b[a-z]:[\\/]+(?:users|documents and settings)[\\/]+[^\\/\s\"]+"
                          r"|/(?:home|users)/[^/\s\"]+)")


@dataclass(frozen=True)
class Check:
    id: str
    title: str
    path: str


# The three checks named in docs/authoring/WINDOWS_AND_MAC.md ("Checks on every system"), in that order.
CHECKS = (
    Check("studio-playback", "Studio playback", "tests/test_cross_platform_playback.py"),
    Check("paths", "paths with spaces, accents and drive letters", "tests/test_cross_platform_paths.py"),
    Check("portability", "portable source patterns", "tests/test_platform_portability.py"),
)


class ReceiptError(Exception):
    """A receipt that cannot be written or does not verify; the message is one line."""


# ---- prerequisites ----------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class Prerequisite:
    id: str
    ok: bool
    detail: str
    remedy: str = ""

    def line(self) -> str:
        if self.ok:
            return f"ok    {self.id}: {self.detail}"
        return f"FAIL  {self.id}: {self.detail}; {self.remedy}" if self.remedy else f"FAIL  {self.id}: {self.detail}"


def python_command(windows: bool | None = None) -> str:
    return "py -3" if (IS_WINDOWS if windows is None else windows) else "python3"


def remedy(kind: str, windows: bool | None = None) -> str:
    """What to do about a missing prerequisite, in the words of this computer's system."""
    windows = IS_WINDOWS if windows is None else windows
    py = python_command(windows)
    if kind == "python":
        return ("install Python 3.12 or newer from python.org and run this with `py -3`" if windows
                else "install Python 3.12 or newer and run this with `python3`")
    if kind == "ffmpeg":
        return ("run `winget install Gyan.FFmpeg`, then close and reopen PowerShell" if windows
                else "install FFmpeg, for example `brew install ffmpeg` (macOS) or `sudo apt install ffmpeg` (Linux)")
    if kind == "git":
        return ("run `winget install Git.Git`, then close and reopen PowerShell" if windows
                else "install Git, for example `brew install git` (macOS) or `sudo apt install git` (Linux)")
    if kind == "checkout":
        return "run this from a Git clone of the repository (`git clone`), not from a downloaded zip"
    if kind == "clean":
        return "commit or undo your changes (`git status` lists them), or run this in a fresh clone"
    if kind == "pytest":
        return f'run `{py} -m pip install -e ".[verification]"` from the repository folder'
    if kind == "browser":
        return f"run `{py} -m playwright install chromium`, or set PORTVS_BROWSER_EXECUTABLE to Chrome's full path"
    return ""


def one_line(text: Any) -> str:
    lines = [line.strip() for line in str(text).strip().splitlines() if line.strip()]
    return lines[0] if lines else type(text).__name__


def check_python(version: tuple[int, ...] | None = None) -> Prerequisite:
    version = tuple(sys.version_info[:3]) if version is None else version
    found = ".".join(str(part) for part in version)
    return Prerequisite("python", tuple(version[:2]) >= MINIMUM_PYTHON, f"Python {found}", remedy("python"))


def git(*arguments: str, cwd: Path | None = None) -> subprocess.CompletedProcess:
    executable = shutil.which("git")
    if executable is None:
        raise FileNotFoundError("git")
    return subprocess.run([executable, *arguments], cwd=cwd or REPO_ROOT, capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=PROBE_TIMEOUT_SECONDS)


def check_git() -> tuple[list[Prerequisite], str]:
    """Git on PATH, a checkout at the repository root, and no tracked file changed; returns the commit too."""
    if shutil.which("git") is None:
        return [Prerequisite("git", False, "git is not found on PATH", remedy("git"))], ""
    try:
        head = git("rev-parse", "--verify", "HEAD^{commit}")
    except (OSError, subprocess.SubprocessError) as error:
        return [Prerequisite("git", False, f"git is not runnable: {one_line(error)}", remedy("git"))], ""
    commit = head.stdout.strip()
    if head.returncode != 0 or not _HEX40.match(commit):
        return [Prerequisite("checkout", False, "this folder is not a Git checkout", remedy("checkout"))], ""
    status = git("status", "--porcelain", "--untracked-files=no")
    changed = [line for line in status.stdout.splitlines() if line.strip()]
    found = [Prerequisite("git", True, f"commit {commit[:12]}")]
    if status.returncode != 0:
        found.append(Prerequisite("checkout", False, "git status failed", remedy("checkout")))
    elif changed:
        found.append(Prerequisite("checkout", False, f"{len(changed)} tracked file(s) changed since commit "
                                  f"{commit[:12]}", remedy("clean")))
    else:
        found.append(Prerequisite("checkout", True, "no tracked file changed"))
    return found, commit


def check_ffmpeg(run_doctor: Callable[[], list[dict]] | None = None) -> list[Prerequisite]:
    """Every required ``doctor`` check except Python (checked above), one line each."""
    if run_doctor is None:
        from independent_loop_compositor import doctor
        run_doctor = doctor.run_checks
    found = []
    for item in run_doctor():
        if not item["required"] or item["id"] == "python":
            continue
        if item["status"] == "ok":
            found.append(Prerequisite(item["id"], True, "found"))
            continue
        kind = "ffmpeg" if item["id"] in {"ffmpeg", "ffprobe"} or item["id"].startswith("encoder-") else ""
        found.append(Prerequisite(item["id"], False, one_line(item["detail"]), remedy(kind) or one_line(item["remedy"])))
    return found


def check_pytest() -> Prerequisite:
    try:
        from importlib.metadata import PackageNotFoundError, version
        return Prerequisite("pytest", True, f"pytest {version('pytest')}")
    except PackageNotFoundError:
        return Prerequisite("pytest", False, "pytest is not installed", remedy("pytest"))


def browser_version() -> dict[str, str]:
    """Launch the browser the checks will use, headless and muted, and read its version."""
    from playwright.sync_api import sync_playwright
    from simvltanea.browser import silent_launch
    from simvltanea.browser.test_browser_runtime import browser_executable
    executable = browser_executable()
    with sync_playwright() as playwright:
        browser = silent_launch(playwright.chromium, headless=True, executable_path=executable)
        try:
            return {"engine": browser.browser_type.name, "version": browser.version}
        finally:
            browser.close()


def check_browser(probe: Callable[[], dict[str, str]] | None = None) -> tuple[Prerequisite, dict[str, str]]:
    try:
        found = (probe or browser_version)()
    except ImportError:
        return Prerequisite("browser", False, "Playwright is not installed", remedy("pytest")), {}
    except Exception as error:  # any launch failure is one line, never a traceback
        return Prerequisite("browser", False, f"no Chromium that Playwright can launch ({one_line(error)})",
                            remedy("browser")), {}
    return Prerequisite("browser", True, f"{found['engine']} {found['version']}"), found


# ---- versions -------------------------------------------------------------------------------------------------

def tool_banner(name: str) -> str:
    """``ffmpeg version 7.1 ...`` without the path it was found at or the copyright line."""
    executable = shutil.which(name)
    if executable is None:
        return ""
    done = subprocess.run([executable, "-version"], capture_output=True, text=True, encoding="utf-8",
                          errors="replace", timeout=PROBE_TIMEOUT_SECONDS)
    lines = done.stdout.strip().splitlines()
    return lines[0].split(" Copyright")[0].strip() if lines else ""


def package_version(name: str) -> str:
    from importlib.metadata import PackageNotFoundError, version
    try:
        return version(name)
    except PackageNotFoundError:
        return ""


def system_facts() -> dict[str, str]:
    """The operating system, without the computer's name (``platform.node``) or anything about its user."""
    return {"system": platform.system(), "release": platform.release(), "version": platform.version(),
            "machine": platform.machine()}


# ---- running the checks ---------------------------------------------------------------------------------------

def junit_counts(report: Path) -> dict[str, int]:
    counts = {"tests": 0, "failures": 0, "errors": 0, "skipped": 0}
    if not report.is_file():
        return counts
    root = ElementTree.parse(report).getroot()
    suites = [root] if root.tag == "testsuite" else root.findall("testsuite")
    for suite in suites:
        for key in counts:
            counts[key] += int(suite.get(key, "0") or 0)
    return counts


def run_check(check: Check, logs: Path, root: Path = REPO_ROOT) -> tuple[dict[str, Any], float]:
    """One pytest child for one check; returns its receipt entry and its duration."""
    logs.mkdir(parents=True, exist_ok=True)
    environment = dict(os.environ, PYTHONUTF8="1")
    environment.pop("PYTEST_ADDOPTS", None)
    with tempfile.TemporaryDirectory(prefix="windows-check-") as scratch:
        report = Path(scratch) / "junit.xml"
        command = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", f"--junitxml={report}",
                   check.path]
        started = time.perf_counter()
        try:
            done = subprocess.run(command, cwd=root, env=environment, capture_output=True, text=True,
                                  encoding="utf-8", errors="replace", timeout=CHECK_TIMEOUT_SECONDS)
            status, output = done.returncode, done.stdout + done.stderr
        except subprocess.TimeoutExpired as error:
            partial = error.stdout or ""
            if isinstance(partial, bytes):
                partial = partial.decode("utf-8", "replace")
            status, output = -1, f"timed out after {CHECK_TIMEOUT_SECONDS} s\n{partial}"
        duration = time.perf_counter() - started
        counts = junit_counts(report)
    (logs / f"{check.id}.log").write_text(output, encoding="utf-8")
    passed = (status == 0 and counts["tests"] > 0 and not counts["failures"] and not counts["errors"]
              and not counts["skipped"])
    entry = {"path": check.path, "exit_status": status, "result": "passed" if passed else "failed", **counts}
    return entry, duration


# ---- the receipt ----------------------------------------------------------------------------------------------

def canonical(value: Any) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def digest(body: dict) -> str:
    return "sha256:" + hashlib.sha256(canonical(body)).hexdigest()


def render(receipt: dict) -> str:
    return json.dumps(receipt, indent=2, sort_keys=True, ensure_ascii=False) + "\n"


def make_receipt(body: dict, timings: dict[str, float]) -> dict:
    return {"body": body, "digest": digest(body),
            "timings": {key: round(value, 3) for key, value in sorted(timings.items())}}


def _path_forms(path: str) -> set[str]:
    """``path`` with either separator, and with its backslashes escaped as JSON writes them."""
    text = path.rstrip("\\/")
    if len(text) < 4:
        return set()
    forms = {text, text.replace("\\", "/"), text.replace("/", "\\")}
    return forms | {form.replace("\\", "\\\\") for form in forms}


def personal_markers(windows: bool | None = None, environ: dict[str, str] | None = None) -> dict[str, set[str]]:
    """This computer's user name, host name and home folder, in every spelling worth looking for."""
    windows = IS_WINDOWS if windows is None else windows
    environ = os.environ if environ is None else environ
    names: set[str] = set()
    for key in ("USERNAME", "USER", "LOGNAME"):
        if environ.get(key):
            names.add(environ[key])
    try:
        names.add(getpass.getuser())
    except Exception:  # no user database entry; the environment variables above still count
        pass
    hosts = {environ.get(key, "") for key in ("COMPUTERNAME", "HOSTNAME")}
    for probe in (platform.node, socket.gethostname):
        try:
            hosts.add(probe())
        except OSError:
            pass
    hosts |= {host.split(".")[0] for host in hosts}
    homes = {environ.get(key, "") for key in ("USERPROFILE", "HOME", "HOMEPATH")}
    try:
        homes.add(str(Path.home()))
    except (RuntimeError, KeyError):
        pass
    paths: set[str] = set()
    for home in filter(None, homes):
        paths |= _path_forms(home)
        pure = PureWindowsPath(home) if windows else PurePosixPath(home)
        if pure.name:
            names.add(pure.name)
    return {"user name": {name for name in names if len(name) >= 3},
            "host name": {host for host in hosts if len(host) >= 3},
            "home folder": paths}


def personal_data(text: str, markers: dict[str, set[str]] | None = None) -> list[str]:
    """What kinds of personal data ``text`` holds: this computer's markers, or any path in a user folder.

    Names match as whole words and paths in any letter case, since Windows ignores case in both."""
    markers = personal_markers() if markers is None else markers
    found = []
    lowered = text.casefold()
    for kind in ("user name", "host name"):
        if any(re.search(rf"(?<![\w-]){re.escape(value.casefold())}(?![\w-])", lowered) for value in markers[kind]):
            found.append(kind)
    if any(value.casefold() in lowered for value in markers["home folder"]):
        found.append("home folder")
    if _USER_FOLDER.search(text):
        found.append("a path in a user folder")
    return found


def write_receipt(receipt: dict, target: Path, markers: dict[str, set[str]] | None = None) -> Path:
    text = render(receipt)
    leaked = personal_data(text, markers)
    if leaked:
        raise ReceiptError(f"the receipt would contain this computer's {' and '.join(leaked)}; nothing was written")
    target = require_in_var(target, "the receipt")
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name(target.name + ".tmp")
    temporary.write_text(text, encoding="utf-8", newline="\n")
    os.replace(temporary, target)
    return target


def verify_receipt(path: Path, root: Path = REPO_ROOT) -> str:
    """One line describing a good receipt; raises ``ReceiptError`` with one line otherwise."""
    try:
        receipt = json.loads(Path(path).read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise ReceiptError(f"no receipt at {path}") from None
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
        raise ReceiptError(f"the receipt is not readable JSON: {one_line(error)}") from None
    if not isinstance(receipt, dict) or set(receipt) != {"body", "digest", "timings"}:
        raise ReceiptError("not a windows-check receipt: expected exactly body, digest and timings")
    body = receipt["body"]
    if not isinstance(body, dict) or body.get("schema") != SCHEMA:
        raise ReceiptError(f"not a windows-check receipt: the schema is not {SCHEMA}")
    if not isinstance(receipt["digest"], str) or not _DIGEST.match(receipt["digest"]):
        raise ReceiptError("the receipt's digest is malformed")
    if digest(body) != receipt["digest"]:
        raise ReceiptError("the digest does not match the receipt body; the receipt was changed after it was written")
    commit = body.get("commit")
    if not isinstance(commit, str) or not _HEX40.match(commit):
        raise ReceiptError("the receipt does not name a full commit")
    try:
        known = git("cat-file", "-e", f"{commit}^{{commit}}", cwd=root).returncode == 0
    except (OSError, subprocess.SubprocessError) as error:
        raise ReceiptError(f"cannot ask git about commit {commit[:12]}: {one_line(error)}") from None
    if not known:
        raise ReceiptError(f"commit {commit[:12]} is not in this repository; run `git fetch` and try again")
    if body.get("tree_clean") is not True:
        raise ReceiptError("the checks ran on a checkout with changed files, so they do not prove the commit")
    checks = body.get("checks")
    if not isinstance(checks, dict) or set(checks) != {check.id for check in CHECKS}:
        raise ReceiptError("the receipt does not list exactly the three Windows checks")
    failed = [check.id for check in CHECKS if not isinstance(checks[check.id], dict)
              or checks[check.id].get("result") != "passed"]
    if failed:
        raise ReceiptError(f"not every check passed: {', '.join(failed)} failed")
    system = body.get("os", {}) if isinstance(body.get("os"), dict) else {}
    return (f"receipt ok: {len(CHECKS)} of {len(CHECKS)} checks passed on {system.get('system', '?')} "
            f"{system.get('release', '')} ({system.get('version', '')}) at commit {commit[:12]}")


# ---- the command ------------------------------------------------------------------------------------------------

def gather_prerequisites(browser_probe: Callable[[], dict[str, str]] | None = None,
                         run_doctor: Callable[[], list[dict]] | None = None) -> tuple[list[Prerequisite], str, dict]:
    found = [check_python()]
    git_found, commit = check_git()
    found += git_found
    found += check_ffmpeg(run_doctor)
    found.append(check_pytest())
    browser_found, browser = check_browser(browser_probe)
    found.append(browser_found)
    return found, commit, browser


def run(output: Path = DEFAULT_RECEIPT, browser_probe: Callable[[], dict[str, str]] | None = None,
        run_doctor: Callable[[], list[dict]] | None = None,
        check_runner: Callable[[Check, Path], tuple[dict[str, Any], float]] | None = None,
        echo: Callable[[str], None] = print) -> int:
    try:
        output = require_in_var(Path(output), "the receipt")
    except ValueError as error:
        echo(f"FAIL  output: {error}")
        return 1
    timings: dict[str, float] = {}
    started = time.perf_counter()
    prerequisites, commit, browser = gather_prerequisites(browser_probe, run_doctor)
    timings["prerequisites"] = time.perf_counter() - started
    for item in prerequisites:
        echo(item.line())
    missing = [item for item in prerequisites if not item.ok]
    if missing:
        echo(f"{len(missing)} prerequisite(s) missing; no check was run and no receipt was written")
        return 1
    runner = check_runner or (lambda check, logs: run_check(check, logs))
    results: dict[str, dict[str, Any]] = {}
    for check in CHECKS:
        entry, duration = runner(check, output.parent / "logs")
        results[check.id] = entry
        timings[check.id] = duration
        word = "PASS" if entry["result"] == "passed" else "FAIL"
        detail = f"{entry['tests']} tests" if word == "PASS" else (
            f"{entry['failures']} failed, {entry['errors']} errors, {entry['skipped']} skipped of {entry['tests']}; "
            f"output in {(output.parent / 'logs' / (check.id + '.log')).relative_to(REPO_ROOT).as_posix()}")
        echo(f"{word}  {check.title} ({detail}, {duration:.1f} s)")
    body = {
        "schema": SCHEMA,
        "commit": commit,
        "tree_clean": True,
        "os": system_facts(),
        "python": {"implementation": platform.python_implementation(), "version": platform.python_version()},
        "ffmpeg": tool_banner("ffmpeg"),
        "ffprobe": tool_banner("ffprobe"),
        "browser": browser,
        "packages": {"playwright": package_version("playwright"), "pytest": package_version("pytest")},
        "checks": results,
        "passed": all(entry["result"] == "passed" for entry in results.values()),
    }
    timings["total"] = time.perf_counter() - started
    try:
        target = write_receipt(make_receipt(body, timings), output)
    except ReceiptError as error:
        echo(f"FAIL  receipt: {error}")
        return 1
    shown = target.relative_to(REPO_ROOT).as_posix() if target.is_relative_to(REPO_ROOT) else target.name
    if body["passed"]:
        echo(f"all {len(CHECKS)} checks passed; receipt written to {shown}")
        return 0
    echo(f"a check failed; the receipt records it in {shown}")
    return 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog=f"{python_command()} -m tools.verification.windows_check",
        description="Check the prerequisites, run the three Windows checks and write a verifiable receipt.")
    parser.add_argument("--output", type=Path, default=DEFAULT_RECEIPT,
                        help="where to write the receipt, inside var/ (default: var/proofs/windows-check/receipt.json)")
    parser.add_argument("--verify-receipt", type=Path, metavar="PATH",
                        help="check a receipt's digest, its commit and that every check passed; run nothing")
    args = parser.parse_args(argv)
    if args.verify_receipt is not None:
        try:
            print(verify_receipt(args.verify_receipt))
        except ReceiptError as error:
            print(f"receipt refused: {error}")
            return 1
        return 0
    return run(args.output)


if __name__ == "__main__":
    raise SystemExit(main())
