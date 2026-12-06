"""Tests for the offline candidate-wheel CLI smoke gate."""
from __future__ import annotations

import base64
import hashlib
import io
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import threading
import zipfile

import pytest

from tools.paths import REPO_ROOT
from tools.verification import offline_release_candidate
from tools.verification import release_sbom
from tools.verification import verify_candidate_wheel as vcw
from tools.verification.test_release_candidate import (
    CONSTRAINTS,
    LICENSE,
    METADATA_HEAD,
    PYPROJECT,
    README,
    build_sdist,
    build_site,
)


def _record_line(name: str, body: bytes) -> str:
    digest = base64.urlsafe_b64encode(hashlib.sha256(body).digest()).rstrip(b"=").decode("ascii")
    return f"{name},sha256={digest},{len(body)}"


def _package_files() -> dict[str, bytes]:
    files: dict[str, bytes] = {}
    src_root = REPO_ROOT / "src"
    for package in ("independent_loop_compositor", "simvltanea"):
        for path in sorted((src_root / package).rglob("*")):
            if not path.is_file():
                continue
            if "__pycache__" in path.parts or path.name.startswith("test_"):
                continue
            files[path.relative_to(src_root).as_posix()] = path.read_bytes()
    return files


def build_installable_wheel(
    destination_dir: Path,
    *,
    version: str = "0.1.0",
    include_entry_point: bool = True,
    editable_direct_url: bool = False,
    mutate_files: dict[str, bytes] | None = None,
) -> Path:
    """Assemble a valid, installable wheel from the real source packages using stdlib only."""
    destination_dir.mkdir(parents=True, exist_ok=True)
    wheel_path = destination_dir / f"simvltanea-{version}-py3-none-any.whl"
    info = f"simvltanea-{version}.dist-info"
    files = _package_files()
    if mutate_files:
        files.update(mutate_files)
    files[f"{info}/METADATA"] = METADATA_HEAD.format(name="simvltanea", version=version).encode("utf-8") + README
    files[f"{info}/WHEEL"] = (
        b"Wheel-Version: 1.0\n"
        b"Generator: test-wheel-builder\n"
        b"Root-Is-Purelib: true\n"
        b"Tag: py3-none-any\n"
    )
    files[f"{info}/licenses/LICENSE"] = LICENSE
    if include_entry_point:
        files[f"{info}/entry_points.txt"] = (
            "[console_scripts]\n"
            "independent-loop-compositor = independent_loop_compositor.cli:main\n"
        ).encode("utf-8")
    if editable_direct_url:
        files[f"{info}/direct_url.json"] = json.dumps(
            {"url": (REPO_ROOT).as_uri(), "dir_info": {"editable": True}}
        ).encode("utf-8")

    record_rows = [_record_line(name, body) for name, body in sorted(files.items())]
    record_rows.append(f"{info}/RECORD,,")
    files[f"{info}/RECORD"] = ("\n".join(record_rows) + "\n").encode("utf-8")

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name, body in sorted(files.items()):
            archive.writestr(zipfile.ZipInfo(name, (1980, 1, 1, 0, 0, 0)), body)
    wheel_path.write_bytes(buffer.getvalue())
    return wheel_path


def _write_candidate_dir(directory: Path, wheel_path: Path, *, version: str = "0.1.0", commit: str = "c" * 40) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    site_bytes = build_site(commit=commit)
    sdist_bytes = build_sdist(version=version)
    with zipfile.ZipFile(io.BytesIO(site_bytes)) as archive:
        site_manifest_text = archive.read("manifest.json").decode("utf-8")
    site_manifest_sha = hashlib.sha256(site_manifest_text.encode("utf-8")).hexdigest()
    with zipfile.ZipFile(wheel_path) as archive:
        wheel_packages = release_sbom.wheel_packages(archive.namelist())
    sbom_bytes = release_sbom.build_sbom(
        version=version,
        commit=commit,
        packages=wheel_packages,
        assets=release_sbom.site_assets(site_manifest_text, site_manifest_sha),
        pyproject_text=PYPROJECT,
        constraints_text=CONSTRAINTS,
    )
    deliverable_bodies = {
        ("wheel", wheel_path.name): wheel_path.read_bytes(),
        ("sdist", f"simvltanea-{version}.tar.gz"): sdist_bytes,
        ("public-site", f"simvltanea-site-{version}-{commit[:12]}.zip"): site_bytes,
        ("sbom", f"simvltanea-sbom-{version}-{commit[:12]}.cdx.json"): sbom_bytes,
        ("verifier", "verify.py"): Path(offline_release_candidate.__file__).read_bytes(),
        ("instructions", "VERIFY.md"): b"# Verify\n",
    }
    rows = []
    for (kind, name), body in deliverable_bodies.items():
        (directory / name).write_bytes(body)
        rows.append(
            {
                "name": name,
                "kind": kind,
                "sha256": hashlib.sha256(body).hexdigest(),
                "bytes": len(body),
                "version": version,
                "source_commit": commit,
            }
        )
    document = {
        "schema": offline_release_candidate.SCHEMA,
        "version": version,
        "source_commit": commit,
        "source_date_epoch": 0,
        "deliverables": rows,
        "gates": [{"name": "build-wheel", "command": ["python3"], "status": "pass"}],
        "limitations": ["nothing is released"],
        "determinism": "fixed inputs",
    }
    (directory / offline_release_candidate.MANIFEST_NAME).write_text(
        json.dumps(document, indent=2) + "\n", encoding="utf-8"
    )
    return directory


def test_offline_smoke_runs_real_wheel_outside_checkout_without_src_or_editable(tmp_path, monkeypatch):
    wheel = build_installable_wheel(tmp_path / "dist", version="0.1.0")
    failure_log = tmp_path / "stale-failure.log"
    failure_log.write_text("stale failure\n", encoding="utf-8")

    # Even if the caller sets checkout overrides, the gate must ignore them completely.
    monkeypatch.setenv("PYTHONPATH", str(REPO_ROOT / "src"))
    monkeypatch.setenv("SIMVLTANEA_ROOT", str(REPO_ROOT))
    monkeypatch.setenv("SIMVLTANEA_LAYOUT", str(REPO_ROOT / "src/simvltanea/layout.toml"))

    result = vcw.smoke_test_wheel(
        wheel,
        expected_version="0.1.0",
        failure_log=failure_log,
    )
    assert result["offline"] is True
    assert result["expected_version"] == "0.1.0"
    assert result["steps"] == ["install", "entry-point", "version", "doctor", "composition-check", "imports"]
    imports = result["imports"]
    assert imports["editable"] is False
    assert imports["version"] == "0.1.0"
    assert not Path(imports["independent_loop_compositor"]).resolve().is_relative_to(REPO_ROOT.resolve())
    assert not Path(imports["simvltanea"]).resolve().is_relative_to(REPO_ROOT.resolve())
    assert not Path(imports["workspace"]).resolve().is_relative_to(REPO_ROOT.resolve())
    assert not failure_log.exists()


def test_cli_works_from_directory_outside_repository(tmp_path):
    wheel = build_installable_wheel(tmp_path / "dist", version="0.1.0")
    fixture = REPO_ROOT / "fixtures/compositions/studio-186-minimal.simvltanea.json"
    outside_cwd = tmp_path / "outside"
    outside_cwd.mkdir()

    env = dict(os.environ)
    env.pop("PYTHONPATH", None)
    completed = subprocess.run(
        [
            sys.executable,
            str(REPO_ROOT / "tools/verification/verify_candidate_wheel.py"),
            "--wheel",
            str(wheel),
            "--expected-version",
            "0.1.0",
            "--fixture",
            str(fixture),
            "--json",
        ],
        cwd=outside_cwd,
        env=env,
        text=True,
        encoding="utf-8",
        errors="replace",
        capture_output=True,
        timeout=180,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr
    payload = json.loads(completed.stdout)
    assert payload["expected_version"] == "0.1.0"
    assert payload["imports"]["editable"] is False


def test_version_mismatch_is_refused_with_concise_failure_log(tmp_path):
    wheel = build_installable_wheel(tmp_path / "dist", version="9.9.9")
    failure_log = tmp_path / "logs/mismatch.log"

    with pytest.raises(vcw.WheelSmokeError) as exc_info:
        vcw.smoke_test_wheel(wheel, expected_version="0.1.0", failure_log=failure_log)
    assert exc_info.value.step == "version"
    assert "version mismatch" in exc_info.value.report
    assert failure_log.is_file()
    retained = failure_log.read_text(encoding="utf-8")
    assert "wheel-cli-smoke failed at version" in retained
    assert "9.9.9" in retained


def test_missing_entry_point_is_refused(tmp_path):
    wheel = build_installable_wheel(tmp_path / "dist", version="0.1.0", include_entry_point=False)
    failure_log = tmp_path / "logs/missing-entry.log"

    with pytest.raises(vcw.WheelSmokeError) as exc_info:
        vcw.smoke_test_wheel(wheel, expected_version="0.1.0", failure_log=failure_log)
    assert exc_info.value.step == "entry-point"
    assert "missing installed entry point" in exc_info.value.report
    assert failure_log.is_file()


def test_editable_install_is_refused(tmp_path):
    wheel = build_installable_wheel(tmp_path / "dist", version="0.1.0")
    failure_log = tmp_path / "logs/editable.log"

    def inject_editable_metadata(command, cwd, env, timeout):
        completed = vcw._default_runner(command, cwd, env, timeout)
        if completed.returncode == 0 and "pip" in command:
            venv_root = Path(command[0]).resolve().parent.parent
            dist_infos = list(venv_root.glob("lib/python*/site-packages/simvltanea-*.dist-info")) + list(
                venv_root.glob("Lib/site-packages/simvltanea-*.dist-info")
            )
            assert dist_infos
            (dist_infos[0] / "direct_url.json").write_text(
                json.dumps({"url": REPO_ROOT.as_uri(), "dir_info": {"editable": True}}),
                encoding="utf-8",
            )
        return completed

    with pytest.raises(vcw.WheelSmokeError) as exc_info:
        vcw.smoke_test_wheel(
            wheel,
            expected_version="0.1.0",
            failure_log=failure_log,
            runner=inject_editable_metadata,
        )
    assert exc_info.value.step == "imports"
    assert "editable" in exc_info.value.report.lower()
    assert failure_log.is_file()


def test_checkout_src_import_is_refused(tmp_path):
    wheel = build_installable_wheel(tmp_path / "dist", version="0.1.0")
    failure_log = tmp_path / "logs/checkout-src.log"

    def replace_with_checkout_pth(command, cwd, env, timeout):
        completed = vcw._default_runner(command, cwd, env, timeout)
        if completed.returncode == 0 and "pip" in command:
            import shutil as _shutil

            venv_root = Path(command[0]).resolve().parent.parent
            site_packages = next(
                iter(list(venv_root.glob("lib/python*/site-packages")) + list(venv_root.glob("Lib/site-packages")))
            )
            for pkg in ("independent_loop_compositor", "simvltanea"):
                _shutil.rmtree(site_packages / pkg)
            (site_packages / "leak.pth").write_text(str(REPO_ROOT / "src") + "\n", encoding="utf-8")
        return completed

    with pytest.raises(vcw.WheelSmokeError) as exc_info:
        vcw.smoke_test_wheel(
            wheel,
            expected_version="0.1.0",
            failure_log=failure_log,
            runner=replace_with_checkout_pth,
        )
    assert exc_info.value.step == "imports"
    assert "outside virtual environment" in exc_info.value.report
    assert failure_log.is_file()


def _instant_env_builder(env_dir, timeout, env):
    (env_dir / ("Scripts" if os.name == "nt" else "bin")).mkdir(parents=True)


def test_offline_environment_strips_pip_destination_overrides(monkeypatch):
    for name in ("PIP_TARGET", "PIP_PREFIX", "PIP_USER", "PIP_ROOT"):
        monkeypatch.setenv(name, "/somewhere/else")
    env = vcw.offline_environment()
    for name in ("PIP_TARGET", "PIP_PREFIX", "PIP_USER", "PIP_ROOT"):
        assert name not in env


def test_timeout_output_bytes_are_decoded_into_the_failure_report(tmp_path):
    wheel = build_installable_wheel(tmp_path / "dist", version="0.1.0")

    def hang_with_bytes(command, cwd, env, timeout):
        raise subprocess.TimeoutExpired(command, timeout, output=b"flushed diagnostic \xff", stderr=b"stderr bytes")

    with pytest.raises(vcw.WheelSmokeError) as exc_info:
        vcw.smoke_test_wheel(
            wheel, expected_version="0.1.0", timeout=5, runner=hang_with_bytes, env_builder=_instant_env_builder
        )
    assert exc_info.value.step == "install"
    assert "flushed diagnostic" in exc_info.value.report
    assert "stderr bytes" in exc_info.value.report


def test_environment_creation_is_bounded_by_the_total_timeout(tmp_path):
    wheel = build_installable_wheel(tmp_path / "dist", version="0.1.0")
    seen: list[float] = []

    def stalled_builder(env_dir, timeout, env):
        seen.append(timeout)
        raise subprocess.TimeoutExpired(["venv"], timeout, output=b"ensurepip stalled")

    failure_log = tmp_path / "env-timeout.log"
    with pytest.raises(vcw.WheelSmokeError) as exc_info:
        vcw.smoke_test_wheel(
            wheel, expected_version="0.1.0", timeout=3, failure_log=failure_log, env_builder=stalled_builder
        )
    assert exc_info.value.step == "environment"
    assert seen and 0 < seen[0] <= 3
    assert "timed out" in exc_info.value.report
    assert "ensurepip stalled" in exc_info.value.report
    assert failure_log.is_file()


def test_default_env_builder_runs_a_bounded_subprocess(tmp_path, monkeypatch):
    calls = []

    def fake_run(command, **kwargs):
        calls.append((command, kwargs))
        raise subprocess.TimeoutExpired(command, kwargs["timeout"])

    monkeypatch.setattr(vcw.subprocess, "run", fake_run)
    with pytest.raises(subprocess.TimeoutExpired):
        vcw._default_env_builder(tmp_path / "v", 1.25, {})
    assert calls[0][1]["timeout"] == 1.25
    assert calls[0][0][-4:-2] == ["-m", "venv"]


def test_bounded_timeout_refuses_hanging_command_and_invalid_values(tmp_path):
    wheel = build_installable_wheel(tmp_path / "dist", version="0.1.0")
    failure_log = tmp_path / "logs/timeout.log"

    with pytest.raises(vcw.WheelSmokeError, match="positive finite"):
        vcw.smoke_test_wheel(wheel, expected_version="0.1.0", timeout=0)
    with pytest.raises(vcw.WheelSmokeError, match="positive finite"):
        vcw.smoke_test_wheel(wheel, expected_version="0.1.0", timeout=float("nan"))

    seen_timeouts: list[float] = []

    def slow_runner(command, cwd, env, timeout):
        seen_timeouts.append(timeout)
        if "pip" in command:
            return subprocess.CompletedProcess(command, 0, stdout="ok\n", stderr="")
        raise subprocess.TimeoutExpired(command, timeout, output="partial out", stderr="still hanging")

    with pytest.raises(vcw.WheelSmokeError) as exc_info:
        vcw.smoke_test_wheel(
            wheel,
            expected_version="0.1.0",
            timeout=2.5,
            failure_log=failure_log,
            runner=slow_runner,
            env_builder=_instant_env_builder,
        )
    assert seen_timeouts and all(0 < t <= 2.5 for t in seen_timeouts)
    assert exc_info.value.step == "entry-point" or exc_info.value.step == "install"
    assert failure_log.is_file()


def test_bounded_timeout_in_real_runner_during_step(tmp_path):
    wheel = build_installable_wheel(tmp_path / "dist", version="0.1.0")
    failure_log = tmp_path / "logs/real-timeout.log"

    def timeout_on_version(command, cwd, env, timeout):
        if "--version" in command:
            raise subprocess.TimeoutExpired(command, timeout, output="slow", stderr="timeout")
        # Create fake entry point during install so --version step is reached.
        if "pip" in command:
            venv_bin = Path(command[0]).parent
            console = venv_bin / ("independent-loop-compositor.exe" if os.name == "nt" else "independent-loop-compositor")
            console.write_text("#!/bin/sh\n", encoding="utf-8")
            if os.name != "nt":
                console.chmod(0o755)
        return subprocess.CompletedProcess(command, 0, stdout="", stderr="")

    with pytest.raises(vcw.WheelSmokeError) as exc_info:
        vcw.smoke_test_wheel(
            wheel,
            expected_version="0.1.0",
            timeout=1.5,
            failure_log=failure_log,
            runner=timeout_on_version,
            env_builder=_instant_env_builder,
        )
    assert exc_info.value.step == "version"
    assert "timed out" in exc_info.value.report
    assert "still" not in exc_info.value.report or "slow" in exc_info.value.report
    assert failure_log.is_file()


def test_gate_makes_no_network_request_even_when_index_and_proxies_are_configured(tmp_path, monkeypatch):
    wheel = build_installable_wheel(tmp_path / "dist", version="0.1.0")
    connections: list[tuple[str, int]] = []
    ready = threading.Event()
    stop = threading.Event()

    server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    server.bind(("127.0.0.1", 0))
    server.listen(4)
    server.settimeout(0.1)
    host, port = server.getsockname()

    def serve() -> None:
        ready.set()
        while not stop.is_set():
            try:
                conn, addr = server.accept()
            except socket.timeout:
                continue
            connections.append(addr)
            conn.close()

    thread = threading.Thread(target=serve, daemon=True)
    thread.start()
    ready.wait(timeout=5)
    try:
        local_url = f"http://{host}:{port}/simple"
        for var in (
            "PIP_INDEX_URL",
            "PIP_EXTRA_INDEX_URL",
            "HTTP_PROXY",
            "HTTPS_PROXY",
            "ALL_PROXY",
            "http_proxy",
            "https_proxy",
            "all_proxy",
        ):
            monkeypatch.setenv(var, local_url)

        env = vcw.offline_environment()
        assert env["PIP_NO_INDEX"] == "1"
        assert env["PIP_NO_DEPENDENCIES"] == "1"
        assert "PIP_INDEX_URL" not in env
        assert "HTTP_PROXY" not in env
        assert "HTTPS_PROXY" not in env

        result = vcw.smoke_test_wheel(wheel, expected_version="0.1.0")
        assert result["offline"] is True
        assert connections == []
    finally:
        stop.set()
        thread.join(timeout=5)
        server.close()


def test_candidate_mode_verifies_envelope_and_exercises_candidate_wheel(tmp_path):
    wheel = build_installable_wheel(tmp_path / "dist", version="0.1.0")
    candidate = _write_candidate_dir(tmp_path / "candidate", wheel, version="0.1.0")

    assert vcw.main(["--candidate", str(candidate)]) == 0

    # Tampering with the wheel inside the candidate must be refused before installation runs.
    (candidate / wheel.name).write_bytes(b"corrupted wheel bytes")
    failure_log = tmp_path / "tampered.log"
    assert vcw.main(["--candidate", str(candidate), "--failure-log", str(failure_log)]) == 1
    assert "bytes differ" in failure_log.read_text(encoding="utf-8")


def test_format_failure_bounds_long_output():
    noisy = "\n".join(f"line-{index:03d} " + ("x" * 120) for index in range(100))
    summary = vcw.format_failure("install", "exited with status 1", noisy)
    assert summary.startswith("wheel-cli-smoke failed at install: exited with status 1")
    assert len(summary) <= vcw.MAX_FAILURE_CHARS
    assert "line-000" not in summary
    assert "line-099" in summary
