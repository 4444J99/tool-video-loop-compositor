"""Archive-inspection and receipt tests for the installed wheel/sdist verifier.

Only synthetic archives are used. The full isolated install runs in CI
(package.yml); here the sdist is built offline with the declared backend and its
contents are checked, and malformed or incomplete archives must fail clearly.
"""
from __future__ import annotations

import io
import os
from pathlib import Path
import tarfile
import tomllib

import pytest

from tools.verification import verify_installed_wheel as v

REPO = Path(__file__).resolve().parents[2]
PYPROJECT = (REPO / "pyproject.toml").read_text(encoding="utf-8")


def write_sdist(path: Path, files: dict[str, bytes], root: str = "simvltanea-0.1.0") -> Path:
    with tarfile.open(path, "w:gz") as archive:
        for name, data in files.items():
            info = tarfile.TarInfo(f"{root}/{name}" if root else name)
            info.size = len(data)
            archive.addfile(info, io.BytesIO(data))
    return path


def complete_files() -> dict[str, bytes]:
    declared = tomllib.loads(PYPROJECT)["tool"]["setuptools"]["package-data"]
    files = {"PKG-INFO": b"Name: simvltanea\n", "pyproject.toml": PYPROJECT.encode(),
             "src/simvltanea/__init__.py": b""}
    for package, patterns in declared.items():
        for pattern in patterns:
            files[f"src/{package.replace('.', '/')}/{pattern.replace('*', 'x')}"] = b"x"
    return files


def test_complete_sdist_is_accepted(tmp_path):
    result = v.inspect_sdist(write_sdist(tmp_path / "ok.tar.gz", complete_files()))
    assert result["files"] >= 4
    assert all(count >= 1 for count in result["package_data_matches"].values())


def test_real_built_sdist_contains_documented_package_data(tmp_path):
    from setuptools import build_meta
    previous = Path.cwd()
    os.chdir(REPO)
    try:
        name = build_meta.build_sdist(str(tmp_path))
    finally:
        os.chdir(previous)
    result = v.inspect_sdist(tmp_path / name)
    assert result["package_data_matches"]["simvltanea:layout.toml"] == 1


def test_missing_package_data_is_named(tmp_path):
    files = complete_files()
    del files["src/simvltanea/layout.toml"]
    with pytest.raises(ValueError, match=r"incomplete sdist.*simvltanea:layout\.toml"):
        v.inspect_sdist(write_sdist(tmp_path / "bad.tar.gz", files))


def test_missing_metadata_is_named(tmp_path):
    files = complete_files()
    del files["PKG-INFO"]
    with pytest.raises(ValueError, match="missing PKG-INFO"):
        v.inspect_sdist(write_sdist(tmp_path / "bad.tar.gz", files))


def test_not_an_archive_fails_with_a_message(tmp_path):
    bogus = tmp_path / "x.tar.gz"
    bogus.write_bytes(b"this is not gzip")
    with pytest.raises(ValueError, match="not a readable .tar.gz"):
        v.inspect_sdist(bogus)


def test_truncated_archive_fails(tmp_path):
    good = write_sdist(tmp_path / "ok.tar.gz", complete_files())
    cut = tmp_path / "cut.tar.gz"
    cut.write_bytes(good.read_bytes()[:-40])
    with pytest.raises(ValueError, match="not a readable .tar.gz"):
        v.inspect_sdist(cut)


def test_multiple_roots_and_escaping_members_are_refused(tmp_path):
    with pytest.raises(ValueError, match="exactly one top-level"):
        v.inspect_sdist(write_sdist(tmp_path / "a.tar.gz", {"a/PKG-INFO": b"", "b/x": b""}, root=""))
    with pytest.raises(ValueError, match="escapes"):
        v.inspect_sdist(write_sdist(tmp_path / "b.tar.gz", {"../evil": b""}))


def test_unknown_archive_type_is_refused_before_anything_runs(tmp_path):
    other = tmp_path / "x.zip"
    other.write_bytes(b"")
    with pytest.raises(ValueError, match="wheel .*or source distribution"):
        v.verify(other, REPO)


def test_environment_drops_source_roots(monkeypatch):
    monkeypatch.setenv("PYTHONPATH", "/checkout/src")
    environment = v.sanitized_environment()
    assert "PYTHONPATH" not in environment and environment["PYTHONNOUSERSITE"] == "1"
