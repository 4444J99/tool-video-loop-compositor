"""The release-candidate builder: success, child failure, stale output and determinism."""
from __future__ import annotations

import gzip
import hashlib
import io
import json
import subprocess
import tarfile
import zipfile
from pathlib import Path

import pytest

from tools.paths import VAR_DIR
from tools.publishing import release_candidate as rc
from tools.verification.release_candidate import MANIFEST_NAME, verify_candidate
from tools.verification.test_release_candidate import CONSTRAINTS, PYPROJECT, build_sdist, build_wheel

COMMIT = "a" * 40
VERSION = "0.1.0"


class FakeRunner:
    """Stands in for every child process and records what was asked."""

    def __init__(self, fail: str | None = None, site_files: dict | None = None):
        self.fail, self.calls, self.cwds = fail, [], []
        self.site_files = site_files or {"index.html": b"<html></html>"}

    def __call__(self, command, cwd, env):
        self.calls.append(list(command))
        self.cwds.append(cwd)
        text = " ".join(command)
        if self.fail and self.fail in text:
            return subprocess.CompletedProcess(command, 3, stdout="child said no\n")
        if "--outdir" in command:
            dist = Path(command[command.index("--outdir") + 1])
            if "--sdist" in command:
                (dist / "simvltanea-0.1.0.tar.gz").write_bytes(build_sdist())
            else:
                (dist / "simvltanea-0.1.0-py3-none-any.whl").write_bytes(build_wheel())
        if "build_studio_site" in text:
            site = Path(command[command.index("--output") + 1])
            site.mkdir(parents=True)
            for name, body in self.site_files.items():
                (site / name).parent.mkdir(parents=True, exist_ok=True)
                (site / name).write_bytes(body)
            files = {name: {"size": len(body), "sha256": hashlib.sha256(body).hexdigest()}
                     for name, body in self.site_files.items()}
            (site / "manifest.json").write_text(json.dumps({"commit": COMMIT, "files": files}), encoding="utf-8")
        return subprocess.CompletedProcess(command, 0, stdout="ok\n")


def exporter(root, destination):
    (destination / "pyproject.toml").write_text(PYPROJECT, encoding="utf-8")
    (destination / "constraints").mkdir()
    (destination / "constraints" / "verification.txt").write_text(CONSTRAINTS, encoding="utf-8")
    return COMMIT


@pytest.fixture
def out(tmp_path):
    directory = VAR_DIR / "test-release-candidates" / tmp_path.name
    yield directory
    import shutil
    shutil.rmtree(directory, ignore_errors=True)
    try:
        directory.parent.rmdir()
    except OSError:
        pass


def build(out, runner=None, **kwargs):
    kwargs.setdefault("state", lambda: (COMMIT, []))
    kwargs.setdefault("export", exporter)
    return rc.build_candidate(out, runner=runner or FakeRunner(), version=VERSION, **kwargs)


def test_success_writes_one_verified_candidate_with_a_complete_manifest(out):
    final = build(out)
    assert final == out / f"release-{VERSION}-{COMMIT[:12]}"
    assert verify_candidate(final) == []
    document = json.loads((final / MANIFEST_NAME).read_text(encoding="utf-8"))
    assert document["version"] == VERSION and document["source_commit"] == COMMIT
    assert [row["kind"] for row in document["deliverables"]] == [
        "wheel", "sdist", "public-site", "sbom", "verifier", "instructions"]
    for row in document["deliverables"]:
        assert row["version"] == VERSION and row["source_commit"] == COMMIT
        assert row["bytes"] == (final / row["name"]).stat().st_size
    assert sorted(path.name for path in final.iterdir()) == sorted([MANIFEST_NAME] + [r["name"] for r in document["deliverables"]])
    assert [gate["name"] for gate in document["gates"]] == [
        "version", "changelog", "build-sdist", "build-wheel", "wheel-cli-smoke", "site-build", "privacy",
        "site-manifest", "site-budget", "rendered-budget"]
    assert document["limitations"]
    assert (final / "verify.py").read_bytes() == Path(rc.offline_release_candidate.__file__).read_bytes()
    guide = (final / "VERIFY.md").read_text(encoding="utf-8")
    assert VERSION in guide and COMMIT in guide and "Trust boundary" in guide
    assert not list(out.glob(".*.partial"))


def test_manifest_has_no_machine_specific_text_and_repeats_for_the_same_tree(out):
    first = build(out / "one")
    second = build(out / "two")
    text = (first / MANIFEST_NAME).read_text(encoding="utf-8")
    assert text == (second / MANIFEST_NAME).read_text(encoding="utf-8")
    assert str(VAR_DIR) not in text and "/tmp" not in text and "{site}" in text


def test_a_failing_child_leaves_no_candidate_and_keeps_its_log(out):
    for failing in ("verify_privacy", "verify_rendered_budget", "verify_candidate_wheel", "build", "verify_changelog"):
        with pytest.raises(rc.CandidateError, match="exited with status 3"):
            build(out, FakeRunner(fail=failing))
        assert not [path for path in out.iterdir() if path.name.startswith(("release-", "."))]
    logs = sorted((out / "failures").iterdir())
    assert logs and all(log.read_text(encoding="utf-8") == "child said no\n" for log in logs)
    assert any("wheel-cli-smoke" in log.name for log in logs)


def test_a_child_that_cannot_start_leaves_no_candidate(out):
    def broken(command, cwd, env):
        raise FileNotFoundError("python3")
    with pytest.raises(rc.CandidateError, match="could not run"):
        build(out, broken)
    assert not [path for path in out.iterdir() if path.name.startswith(("release-", "."))]


def test_an_existing_candidate_is_refused_and_left_untouched(out):
    final = build(out)
    before = (final / MANIFEST_NAME).read_bytes()
    runner = FakeRunner()
    with pytest.raises(rc.CandidateError, match="already exists"):
        build(out, runner)
    assert runner.calls == [] and (final / MANIFEST_NAME).read_bytes() == before


def test_a_leftover_partial_directory_is_refused(out):
    (out / f".release-{VERSION}-{COMMIT[:12]}.partial").mkdir(parents=True)
    runner = FakeRunner()
    with pytest.raises(rc.CandidateError, match="interrupted run"):
        build(out, runner)
    assert runner.calls == []


def test_a_dirty_tree_or_a_moving_commit_is_refused(out):
    with pytest.raises(rc.CandidateError, match="dirty"):
        build(out, state=lambda: (COMMIT, ["README.md"]))
    states = iter([(COMMIT, []), (COMMIT, ["new.txt"])])
    with pytest.raises(rc.CandidateError, match="changed while"):
        build(out, state=lambda: next(states))
    with pytest.raises(rc.CandidateError, match="not the checked-out commit"):
        build(out, export=lambda root, destination: "b" * 40)
    assert not [path for path in out.iterdir() if path.name.startswith(("release-", "."))]


def test_a_site_listing_private_paths_is_refused(out):
    runner = FakeRunner(site_files={"var/private.txt": b"secret"})
    with pytest.raises(rc.CandidateError, match="not a public built asset"):
        build(out, runner)
    assert not [path for path in out.iterdir() if path.name.startswith(("release-", "."))]


def test_the_output_must_stay_under_var(tmp_path):
    with pytest.raises(ValueError, match="inside"):
        rc.build_candidate(tmp_path / "elsewhere", runner=FakeRunner(), state=lambda: (COMMIT, []),
                           export=exporter, version=VERSION)


def test_gates_reuse_the_existing_verifiers_and_read_the_staged_site(out):
    runner = FakeRunner()
    build(out, runner)
    joined = [" ".join(call) for call in runner.calls]
    for module in ("verify_version", "verify_changelog", "verify_candidate_wheel", "verify_privacy",
                   "verify_site_manifest", "verify_site_budget", "verify_rendered_budget"):
        assert any(f"tools.verification.{module}" in call for call in joined)
    smoke_call = next(call for call in runner.calls if "tools.verification.verify_candidate_wheel" in " ".join(call))
    wheel_call = next(call for call in runner.calls if "--wheel" in call)
    assert smoke_call[smoke_call.index("--dist-dir") + 1] == wheel_call[wheel_call.index("--outdir") + 1]
    assert smoke_call[smoke_call.index("--expected-version") + 1] == VERSION
    assert "fixtures/compositions/studio-186-minimal.simvltanea.json" in smoke_call
    privacy = next(call for call in runner.calls if "tools.verification.verify_privacy" in " ".join(call))
    assert privacy[-1] == next(call for call in runner.calls if "build_studio_site" in " ".join(call))[
        next(call for call in runner.calls if "build_studio_site" in " ".join(call)).index("--output") + 1]


def test_a_library_is_passed_to_the_site_build(out, tmp_path):
    library = tmp_path / "library"
    library.mkdir()
    runner = FakeRunner()
    build(out, runner, library=library)
    site_call = next(call for call in runner.calls if "build_studio_site" in " ".join(call))
    assert site_call[site_call.index("--library") + 1] == str(library)
    with pytest.raises(rc.CandidateError, match="library directory is missing"):
        build(out / "other", library=tmp_path / "absent")


def test_a_relative_library_is_resolved_before_children_run_elsewhere(out, tmp_path, monkeypatch):
    (tmp_path / "lib").mkdir()
    monkeypatch.chdir(tmp_path)
    runner = FakeRunner()
    build(out, runner, library=Path("lib"))
    site_call = next(call for call in runner.calls if "build_studio_site" in " ".join(call))
    assert site_call[site_call.index("--library") + 1] == str((tmp_path / "lib").resolve())


def test_the_sbom_is_the_fourth_deliverable_and_repeats_byte_for_byte(out):
    first, second = build(out / "one"), build(out / "two")
    name = rc.sbom_name(VERSION, COMMIT)
    assert (first / name).read_bytes() == (second / name).read_bytes()
    document = json.loads((first / name).read_text(encoding="utf-8"))
    assert document["bomFormat"] == "CycloneDX"
    assert {c["name"] for c in document["components"]} >= {"pillow", "pytest", "iniconfig", "simvltanea", "index.html"}
    assert str(VAR_DIR) not in (first / name).read_text(encoding="utf-8")


def test_unpinned_dependency_data_leaves_no_candidate(out):
    def bad_exporter(root, destination):
        exporter(root, destination)
        (destination / "constraints" / "verification.txt").write_text("# direct\nPillow>=13\n", encoding="utf-8")
        return COMMIT
    with pytest.raises(rc.CandidateError, match="software bill of materials"):
        build(out, export=bad_exporter)
    assert not [path for path in out.iterdir() if path.name.startswith(("release-", "."))]
