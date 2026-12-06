#!/usr/bin/env python3
"""Offline CLI smoke gate for a built candidate wheel.

Creates a clean virtual environment outside the repository checkout, installs one
built ``.whl`` with ``--no-index --no-deps`` and no network access, and runs:

1. ``independent-loop-compositor --version``
2. ``independent-loop-compositor doctor``
3. ``independent-loop-compositor composition check <tracked-fixture>``
4. ``python -I -c ...`` importing both ``independent_loop_compositor`` and ``simvltanea``
   and verifying neither resolves to the repository checkout or an editable install.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import math
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import tomllib
from typing import Callable, Sequence

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from tools.paths import REPO_ROOT  # first project import: puts src/ on sys.path when present
from tools.verification import offline_release_candidate
from tools.verification.verify_installed_wheel import sanitized_environment

PROGRAM = "independent-loop-compositor"
DEFAULT_FIXTURE_RELATIVE = Path("fixtures/compositions/studio-186-minimal.simvltanea.json")
DEFAULT_STEP_TIMEOUT = 120.0
DEFAULT_TOTAL_TIMEOUT = 300.0
MAX_FAILURE_LINES = 20
MAX_FAILURE_CHARS = 2000

_NETWORK_AND_PIP_VARS = (
    "PIP_INDEX_URL",
    "PIP_EXTRA_INDEX_URL",
    "PIP_FIND_LINKS",
    "PIP_TRUSTED_HOST",
    "PIP_CONFIG_FILE",
    "PIP_TARGET",
    "PIP_PREFIX",
    "PIP_USER",
    "PIP_ROOT",
    "PIP_REQUIRE_VIRTUALENV",
    "PIP_PYTHON",
    "PIP_NO_BUILD_ISOLATION",
    "HTTP_PROXY",
    "HTTPS_PROXY",
    "ALL_PROXY",
    "NO_PROXY",
    "http_proxy",
    "https_proxy",
    "all_proxy",
    "no_proxy",
)

IMPORT_CHECK_SCRIPT = r'''
from importlib import metadata
import json
from pathlib import Path
import sys

expected_version = sys.argv[1]

import independent_loop_compositor
from independent_loop_compositor.version import get_version
import simvltanea
from simvltanea.paths import REPO_ROOT as WORKSPACE_ROOT

assert independent_loop_compositor.Composition is simvltanea.CompositionModel, (
    "Composition alias mismatch between independent_loop_compositor and simvltanea"
)
assert get_version() == expected_version, (
    f"package version mismatch: expected {expected_version!r}, got {get_version()!r}"
)

prefix = Path(sys.prefix).resolve()
for name, module in (("independent_loop_compositor", independent_loop_compositor), ("simvltanea", simvltanea)):
    module_file = getattr(module, "__file__", None)
    assert module_file, f"{name} has no __file__"
    resolved = Path(module_file).resolve()
    assert resolved.is_relative_to(prefix), (
        f"{name} imported from outside virtual environment: {resolved}"
    )

dist = metadata.distribution("simvltanea")
assert dist.version == expected_version, (
    f"distribution metadata version {dist.version!r} != {expected_version!r}"
)
editable = False
direct_url_raw = dist.read_text("direct_url.json")
if direct_url_raw:
    direct_url = json.loads(direct_url_raw)
    editable = bool(direct_url.get("dir_info", {}).get("editable", False))
    assert not editable, "editable installation is refused for candidate wheel smoke check"

workspace = Path.cwd().resolve()
assert WORKSPACE_ROOT == workspace, (
    f"installed package resolved {WORKSPACE_ROOT} instead of caller workspace {workspace}"
)
for entry in sys.path:
    if entry and (Path(entry) / "pyproject.toml").is_file():
        raise AssertionError(f"a repository checkout is on sys.path: {entry}")

print(json.dumps({
    "version": dist.version,
    "independent_loop_compositor": str(Path(independent_loop_compositor.__file__).resolve()),
    "simvltanea": str(Path(simvltanea.__file__).resolve()),
    "prefix": str(prefix),
    "workspace": str(workspace),
    "editable": editable,
}))
'''

EnvBuilder = Callable[[Path, float, dict[str, str]], None]
Runner = Callable[[Sequence[str], Path, dict[str, str], float], "subprocess.CompletedProcess[str]"]


class WheelSmokeError(RuntimeError):
    """Concise, bounded error raised when the offline wheel CLI smoke check fails."""

    def __init__(self, step: str, detail: str, output: str = "") -> None:
        self.step = step
        self.detail = detail
        self.report = format_failure(step, detail, output)
        super().__init__(self.report)


def format_failure(
    step: str,
    detail: str,
    output: str = "",
    *,
    max_lines: int = MAX_FAILURE_LINES,
    max_chars: int = MAX_FAILURE_CHARS,
) -> str:
    """Build a concise, bounded failure summary keeping the header and tail lines."""
    header = f"wheel-cli-smoke failed at {step}: {detail}"
    lines = [line.rstrip() for line in output.splitlines() if line.strip()]
    if not lines:
        return header[:max_chars]
    tail_text = "\n".join(f"  {line}" for line in lines[-max_lines:])
    body = f"{header}\n{tail_text}"
    if len(body) <= max_chars:
        return body
    prefix = f"{header}\n  ... (truncated)\n"
    if len(prefix) >= max_chars:
        return header[:max_chars]
    return prefix + tail_text[-(max_chars - len(prefix)):]


def _record_failure(failure_log: Path | None, text: str) -> None:
    if failure_log is None:
        return
    failure_log.parent.mkdir(parents=True, exist_ok=True)
    failure_log.write_text(text.rstrip() + "\n", encoding="utf-8")


def offline_environment(venv_bin: Path | None = None) -> dict[str, str]:
    """Build a sanitized child environment that disables indexes, proxies, and checkout paths."""
    env = sanitized_environment()
    for name in _NETWORK_AND_PIP_VARS:
        env.pop(name, None)
    env["PIP_NO_INDEX"] = "1"
    env["PIP_NO_DEPENDENCIES"] = "1"
    env["PIP_DISABLE_PIP_VERSION_CHECK"] = "1"
    env["PIP_CONFIG_FILE"] = os.devnull
    env["PYTHONUTF8"] = "1"
    if venv_bin is not None:
        existing_path = env.get("PATH", "")
        env["PATH"] = f"{venv_bin}{os.pathsep}{existing_path}" if existing_path else str(venv_bin)
    return env


def default_expected_version(repo_root: Path | None = REPO_ROOT) -> str:
    """Read the project's expected version from ``pyproject.toml``."""
    if repo_root is None:
        raise WheelSmokeError("arguments", "expected version is required when running without a repository checkout")
    pyproject = repo_root / "pyproject.toml"
    try:
        data = tomllib.loads(pyproject.read_text(encoding="utf-8"))
        version = data["project"]["version"]
    except (OSError, KeyError, tomllib.TOMLDecodeError) as error:
        raise WheelSmokeError("arguments", f"cannot read project version from {pyproject}: {error}") from error
    if not isinstance(version, str) or not version:
        raise WheelSmokeError("arguments", f"invalid project version in {pyproject}: {version!r}")
    return version


def resolve_wheel(wheel: Path) -> Path:
    """Validate and resolve a wheel file path."""
    try:
        resolved = Path(wheel).resolve(strict=True)
    except OSError as error:
        raise WheelSmokeError("arguments", f"wheel not found: {wheel} ({error})") from error
    if not resolved.is_file() or resolved.suffix != ".whl":
        raise WheelSmokeError("arguments", f"not a .whl file: {resolved}")
    return resolved


def resolve_dist_wheel(dist_dir: Path) -> Path:
    """Locate the unique built wheel inside a distribution directory."""
    directory = Path(dist_dir)
    if not directory.is_dir():
        raise WheelSmokeError("arguments", f"dist directory does not exist: {directory}")
    wheels = sorted(directory.glob("*.whl"))
    if len(wheels) != 1:
        raise WheelSmokeError("arguments", f"expected exactly one wheel in {directory}, found {len(wheels)}")
    return resolve_wheel(wheels[0])


def resolve_candidate_wheel(candidate_dir: Path, *, expected_version: str | None = None) -> tuple[Path, str]:
    """Validate a candidate directory's envelope and return its wheel path and version."""
    candidate = Path(candidate_dir)
    document, problems = offline_release_candidate.verify(candidate)
    if document is None or problems:
        summary = "; ".join(problems[:5]) if problems else "invalid candidate directory"
        raise WheelSmokeError("candidate", summary)
    version = document.get("version")
    if not isinstance(version, str) or not version:
        raise WheelSmokeError("candidate", "candidate manifest has no version")
    if expected_version is not None and version != expected_version:
        raise WheelSmokeError("candidate", f"candidate version {version!r} differs from expected {expected_version!r}")
    wheels = [row for row in document.get("deliverables", []) if isinstance(row, dict) and row.get("kind") == "wheel"]
    if len(wheels) != 1:
        raise WheelSmokeError("candidate", f"expected one wheel deliverable in candidate, found {len(wheels)}")
    wheel_path = resolve_wheel(candidate / wheels[0]["name"])
    return wheel_path, version


def resolve_fixture(fixture: Path | None, *, repo_root: Path | None = REPO_ROOT) -> Path:
    """Resolve the tracked composition fixture file, supporting cwd outside the repository."""
    if fixture is None:
        if repo_root is None:
            raise WheelSmokeError("arguments", "fixture path is required when running without a repository checkout")
        candidate = repo_root / DEFAULT_FIXTURE_RELATIVE
    else:
        raw = Path(fixture)
        candidate = raw if raw.is_absolute() or raw.exists() or repo_root is None else (repo_root / raw)
    try:
        resolved = candidate.resolve(strict=True)
    except OSError as error:
        raise WheelSmokeError("arguments", f"composition fixture not found: {candidate} ({error})") from error
    if not resolved.is_file():
        raise WheelSmokeError("arguments", f"composition fixture is not a file: {resolved}")
    return resolved


def _default_runner(command: Sequence[str], cwd: Path, env: dict[str, str], timeout: float) -> "subprocess.CompletedProcess[str]":
    return subprocess.run(
        list(command),
        cwd=cwd,
        env=env,
        text=True,
        encoding="utf-8",
        errors="replace",
        capture_output=True,
        timeout=timeout,
        check=False,
    )


def _as_text(value: object) -> str:
    """Return captured subprocess output as text; ``TimeoutExpired`` carries bytes."""
    if isinstance(value, (bytes, bytearray)):
        return bytes(value).decode("utf-8", errors="replace")
    return value if isinstance(value, str) else ""


def _default_env_builder(env_dir: Path, timeout: float, env: dict[str, str]) -> None:
    """Create a pip-enabled virtual environment in a subprocess bounded by ``timeout``."""
    completed = subprocess.run(
        [sys.executable, "-I", "-m", "venv", "--copies", str(env_dir)],
        env=env,
        text=True,
        encoding="utf-8",
        errors="replace",
        capture_output=True,
        timeout=timeout,
        check=False,
    )
    if completed.returncode != 0:
        raise WheelSmokeError(
            "environment",
            f"virtual environment creation exited with status {completed.returncode}",
            _combined_output(completed),
        )


def _create_environment(env_dir: Path, deadline: float, step_limit: float, builder: EnvBuilder) -> None:
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise WheelSmokeError("environment", "timed out before starting step")
    timeout = min(step_limit, remaining)
    try:
        builder(env_dir, timeout, offline_environment())
    except subprocess.TimeoutExpired as error:
        output = "\n".join(part for part in (_as_text(error.stdout), _as_text(error.stderr)) if part.strip())
        raise WheelSmokeError("environment", f"timed out after {timeout:.2f}s", output) from error
    except OSError as error:
        raise WheelSmokeError("environment", f"could not create virtual environment: {error}") from error


def _combined_output(completed: "subprocess.CompletedProcess[str]") -> str:
    parts = [part for part in (completed.stdout, completed.stderr) if isinstance(part, str) and part.strip()]
    return "\n".join(parts)


def _run_step(
    step: str,
    command: Sequence[str],
    *,
    cwd: Path,
    env: dict[str, str],
    deadline: float,
    step_limit: float,
    runner: Runner,
) -> "subprocess.CompletedProcess[str]":
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise WheelSmokeError(step, "timed out before starting step")
    timeout = min(step_limit, remaining)
    try:
        completed = runner(command, cwd, env, timeout)
    except subprocess.TimeoutExpired as error:
        stdout = _as_text(error.stdout)
        stderr = _as_text(error.stderr)
        output = "\n".join(part for part in (stdout, stderr) if part.strip())
        raise WheelSmokeError(step, f"timed out after {timeout:.2f}s", output) from error
    except OSError as error:
        raise WheelSmokeError(step, f"could not execute command: {error}") from error
    if completed.returncode != 0:
        raise WheelSmokeError(step, f"exited with status {completed.returncode}", _combined_output(completed))
    return completed


def smoke_test_wheel(
    wheel: Path,
    *,
    expected_version: str,
    fixture: Path | None = None,
    timeout: float = DEFAULT_TOTAL_TIMEOUT,
    step_timeout: float | None = None,
    failure_log: Path | None = None,
    checkout: Path | None = REPO_ROOT,
    runner: Runner | None = None,
    env_builder: EnvBuilder | None = None,
) -> dict:
    """Install ``wheel`` offline into a clean venv outside ``checkout`` and exercise the CLI."""
    try:
        if not math.isfinite(timeout) or timeout <= 0:
            raise WheelSmokeError("arguments", f"timeout must be a positive finite number, got {timeout!r}")
        if step_timeout is not None and (not math.isfinite(step_timeout) or step_timeout <= 0):
            raise WheelSmokeError("arguments", f"step_timeout must be positive and finite, got {step_timeout!r}")
        if not isinstance(expected_version, str) or not expected_version.strip():
            raise WheelSmokeError("arguments", "expected_version must be a non-empty string")
        resolved_wheel = resolve_wheel(wheel)
        resolved_fixture = resolve_fixture(fixture, repo_root=checkout)
        effective_step_limit = min(timeout, step_timeout) if step_timeout is not None else min(timeout, DEFAULT_STEP_TIMEOUT)
        active_runner = runner or _default_runner
        deadline = time.monotonic() + timeout

        with tempfile.TemporaryDirectory(prefix="simvltanea-wheel-smoke-") as temporary:
            base = Path(temporary).resolve()
            if checkout is not None and base.is_relative_to(checkout.resolve()):
                raise WheelSmokeError("environment", f"temporary directory {base} must stay outside checkout")
            env_dir = base / "venv"
            workspace = base / "workspace"
            workspace.mkdir()
            fixture_copy = workspace / resolved_fixture.name
            shutil.copyfile(resolved_fixture, fixture_copy)

            _create_environment(env_dir, deadline, effective_step_limit, env_builder or _default_env_builder)
            scripts_dir = env_dir / ("Scripts" if os.name == "nt" else "bin")
            python = scripts_dir / ("python.exe" if os.name == "nt" else "python")
            console = scripts_dir / (f"{PROGRAM}.exe" if os.name == "nt" else PROGRAM)
            env = offline_environment(scripts_dir)

            install_cmd = [
                str(python),
                "-I",
                "-m",
                "pip",
                "install",
                "--no-index",
                "--no-deps",
                "--no-build-isolation",
                "--disable-pip-version-check",
                str(resolved_wheel),
            ]
            _run_step("install", install_cmd, cwd=workspace, env=env, deadline=deadline, step_limit=effective_step_limit, runner=active_runner)

            if not console.is_file():
                raise WheelSmokeError("entry-point", f"missing installed entry point {PROGRAM}")
            if os.name != "nt" and not os.access(console, os.X_OK):
                raise WheelSmokeError("entry-point", f"installed entry point {PROGRAM} is not executable")

            version_done = _run_step(
                "version",
                [str(console), "--version"],
                cwd=workspace,
                env=env,
                deadline=deadline,
                step_limit=effective_step_limit,
                runner=active_runner,
            )
            expected_banner = f"{PROGRAM} {expected_version}"
            actual_banner = version_done.stdout.strip()
            if actual_banner != expected_banner:
                raise WheelSmokeError(
                    "version",
                    f"version mismatch: expected {expected_banner!r}, got {actual_banner!r}",
                    _combined_output(version_done),
                )

            doctor_done = _run_step(
                "doctor",
                [str(console), "doctor"],
                cwd=workspace,
                env=env,
                deadline=deadline,
                step_limit=effective_step_limit,
                runner=active_runner,
            )
            doctor_lines = doctor_done.stdout.strip().splitlines()
            expected_doctor_head = f"{PROGRAM} {expected_version} doctor"
            if not doctor_lines or doctor_lines[0].strip() != expected_doctor_head:
                raise WheelSmokeError(
                    "doctor",
                    f"unexpected doctor header: expected {expected_doctor_head!r}",
                    _combined_output(doctor_done),
                )

            comp_done = _run_step(
                "composition-check",
                [str(console), "composition", "check", fixture_copy.name],
                cwd=workspace,
                env=env,
                deadline=deadline,
                step_limit=effective_step_limit,
                runner=active_runner,
            )
            expected_comp = f"ok {fixture_copy.name}"
            if comp_done.stdout.strip() != expected_comp:
                raise WheelSmokeError(
                    "composition-check",
                    f"unexpected output: expected {expected_comp!r}, got {comp_done.stdout.strip()!r}",
                    _combined_output(comp_done),
                )

            imports_done = _run_step(
                "imports",
                [str(python), "-I", "-c", IMPORT_CHECK_SCRIPT, expected_version],
                cwd=workspace,
                env=env,
                deadline=deadline,
                step_limit=effective_step_limit,
                runner=active_runner,
            )
            try:
                import_payload = json.loads(imports_done.stdout)
            except ValueError as error:
                raise WheelSmokeError(
                    "imports",
                    f"import verification did not emit readable JSON: {error}",
                    _combined_output(imports_done),
                ) from error
            if not isinstance(import_payload, dict):
                raise WheelSmokeError("imports", "import verification JSON must be an object", _combined_output(imports_done))
            if import_payload.get("version") != expected_version:
                raise WheelSmokeError(
                    "imports",
                    f"version mismatch in import check: expected {expected_version!r}, got {import_payload.get('version')!r}",
                )
            if import_payload.get("editable") is not False:
                raise WheelSmokeError("imports", "editable install is refused")
            if checkout is not None:
                checkout_resolved = checkout.resolve()
                checkout_src = (checkout_resolved / "src").resolve()
                for key in ("independent_loop_compositor", "simvltanea", "workspace"):
                    value = import_payload.get(key)
                    if not isinstance(value, str) or not value:
                        raise WheelSmokeError("imports", f"missing {key!r} in import check payload")
                    resolved_target = Path(value).resolve()
                    if resolved_target.is_relative_to(checkout_src) or resolved_target.is_relative_to(checkout_resolved):
                        raise WheelSmokeError("imports", f"{key} resolved inside repository checkout: {resolved_target}")

        if failure_log is not None:
            failure_log.unlink(missing_ok=True)
        return {
            "wheel": resolved_wheel.name,
            "expected_version": expected_version,
            "fixture": resolved_fixture.name,
            "observed_at": datetime.now(timezone.utc).isoformat(),
            "offline": True,
            "steps": ["install", "entry-point", "version", "doctor", "composition-check", "imports"],
            "imports": import_payload,
        }
    except WheelSmokeError as error:
        _record_failure(failure_log, error.report)
        raise


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    target = parser.add_mutually_exclusive_group(required=True)
    target.add_argument("--candidate", type=Path, help="Release-candidate directory containing release-candidate.json and a wheel.")
    target.add_argument("--wheel", type=Path, help="Built .whl file to install and smoke-test offline.")
    target.add_argument("--dist-dir", type=Path, help="Directory containing exactly one built .whl file.")
    parser.add_argument("--expected-version", help="Expected X.Y.Z distribution version (defaults to candidate manifest or pyproject.toml).")
    parser.add_argument("--fixture", type=Path, help=f"Tracked composition fixture (default: {DEFAULT_FIXTURE_RELATIVE.as_posix()}).")
    parser.add_argument("--timeout", type=float, default=DEFAULT_TOTAL_TIMEOUT, help="Total bounded timeout in seconds (default: 300).")
    parser.add_argument("--failure-log", type=Path, help="Optional file path where concise failure output is retained.")
    parser.add_argument("--json", action="store_true", help="Print the smoke-test summary as JSON.")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.candidate is not None:
            wheel, expected_version = resolve_candidate_wheel(
                args.candidate,
                expected_version=args.expected_version,
            )
        elif args.dist_dir is not None:
            wheel = resolve_dist_wheel(args.dist_dir)
            expected_version = args.expected_version or default_expected_version(REPO_ROOT)
        else:
            wheel = resolve_wheel(args.wheel)
            expected_version = args.expected_version or default_expected_version(REPO_ROOT)
        result = smoke_test_wheel(
            wheel,
            expected_version=expected_version,
            fixture=args.fixture,
            timeout=args.timeout,
            failure_log=args.failure_log,
        )
    except WheelSmokeError as error:
        _record_failure(args.failure_log, error.report)
        print(error.report, file=sys.stderr)
        return 1
    if args.json:
        print(json.dumps(result, indent=2))
    else:
        print(f"wheel-cli-smoke ok: {result['wheel']} ({result['expected_version']})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
