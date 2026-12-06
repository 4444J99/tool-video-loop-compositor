"""Focused diagnostics for release archive reproducibility."""
from __future__ import annotations

import io
import json
from pathlib import Path
import tarfile
import zipfile

import pytest
import yaml

from tools.paths import REPO_ROOT
from tools.publishing.deterministic_sdist import BUILD_EPOCH, stamp_sdist
from tools.verification import reproducible_release
from tools.verification.reproducible_release import (
    ReproducibilityError,
    compare_archives,
    digest,
    main,
    verify,
    verify_shipped_sdist,
)


def write_zip(path: Path, entries, *, timestamp=(2000, 1, 1, 0, 0, 0)):
    with zipfile.ZipFile(path, "w") as archive:
        for name, body in entries:
            info = zipfile.ZipInfo(name, timestamp)
            archive.writestr(info, body)


def test_equal_archives_pass_and_content_drift_names_member(tmp_path):
    first, second = tmp_path / "a.zip", tmp_path / "b.zip"
    write_zip(first, [("one", b"same"), ("two", b"old")])
    write_zip(second, [("one", b"same"), ("two", b"old")])
    compare_archives(first, second)
    write_zip(second, [("one", b"same"), ("two", b"new")])
    with pytest.raises(ReproducibilityError, match="member 'two'.*content_sha256"):
        compare_archives(first, second)


def test_timestamp_drift_names_metadata_field(tmp_path):
    first, second = tmp_path / "a.zip", tmp_path / "b.zip"
    write_zip(first, [("one", b"same")])
    write_zip(second, [("one", b"same")], timestamp=(2001, 1, 1, 0, 0, 0))
    with pytest.raises(ReproducibilityError, match="member 'one'.*date_time"):
        compare_archives(first, second)


def test_order_drift_names_first_positions(tmp_path):
    first, second = tmp_path / "a.zip", tmp_path / "b.zip"
    write_zip(first, [("one", b"1"), ("two", b"2")])
    write_zip(second, [("two", b"2"), ("one", b"1")])
    with pytest.raises(ReproducibilityError, match="index 0: order/name 'one' != 'two'"):
        compare_archives(first, second)


def test_tar_metadata_drift_is_not_normalized_away(tmp_path):
    first, second = tmp_path / "a.tar.gz", tmp_path / "b.tar.gz"
    for path, mode in ((first, 0o644), (second, 0o755)):
        with tarfile.open(path, "w:gz") as archive:
            info = tarfile.TarInfo("one"); info.size = 4; info.mtime = 946684800; info.mode = mode
            import io
            archive.addfile(info, io.BytesIO(b"same"))
    with pytest.raises(ReproducibilityError, match="member 'one'.*mode"):
        compare_archives(first, second)


def _write_tar_gz(path: Path, mtime: float, body: bytes = b"same") -> None:
    with tarfile.open(path, "w:gz", format=tarfile.PAX_FORMAT) as archive:
        info = tarfile.TarInfo("pkg-1/module.py")
        info.type = tarfile.REGTYPE
        info.size = len(body)
        info.mode = 0o644
        info.mtime = mtime
        info.pax_headers = {"mtime": str(mtime)}
        archive.addfile(info, io.BytesIO(body))


def test_verify_shipped_sdist_accepts_byte_identical_archive(tmp_path):
    first, second = tmp_path / "repro.tar.gz", tmp_path / "shipped.tar.gz"
    _write_tar_gz(first, BUILD_EPOCH)
    _write_tar_gz(second, BUILD_EPOCH)
    stamp_sdist(first, BUILD_EPOCH)
    stamp_sdist(second, BUILD_EPOCH)
    verify_shipped_sdist(first, second)


def test_verify_shipped_sdist_rejects_unstamped_mtime_drift(tmp_path):
    first, second = tmp_path / "repro.tar.gz", tmp_path / "shipped.tar.gz"
    _write_tar_gz(first, BUILD_EPOCH)
    stamp_sdist(first, BUILD_EPOCH)
    _write_tar_gz(second, 1796550314.248065)
    with pytest.raises(ReproducibilityError, match=r"shipped\.tar\.gz.*pkg-1/module\.py.*mtime"):
        verify_shipped_sdist(first, second)
    stamp_sdist(second, BUILD_EPOCH)
    verify_shipped_sdist(first, second)


def test_verify_shipped_sdist_rejects_missing_file(tmp_path):
    first = tmp_path / "repro.tar.gz"
    _write_tar_gz(first, BUILD_EPOCH)
    with pytest.raises(ReproducibilityError, match="shipped sdist not found"):
        verify_shipped_sdist(first, tmp_path / "missing.tar.gz")


def test_verify_and_main_check_sdist_tie_to_receipt(tmp_path, monkeypatch, capsys):
    commit = "a" * 40
    build_calls = []

    def fake_export(_root: Path, _dest: Path) -> str:
        return commit

    def fake_build(_source: Path, output: Path, _head: str) -> dict[str, Path]:
        idx = len(build_calls)
        build_calls.append(idx)
        wheel = output / "pkg.whl"
        site = output / "public-site.zip"
        sdist = output / "simvltanea-0.1.0.tar.gz"
        write_zip(wheel, [("pkg/__init__.py", b"x")])
        write_zip(site, [("index.html", b"<html/>")])
        _write_tar_gz(sdist, BUILD_EPOCH)
        stamp_sdist(sdist, BUILD_EPOCH)
        return {"wheel": wheel, "sdist": sdist, "public_site": site}

    monkeypatch.setattr(reproducible_release, "_export", fake_export)
    monkeypatch.setattr(reproducible_release, "_build", fake_build)

    shipped = tmp_path / "shipped.tar.gz"
    _write_tar_gz(shipped, BUILD_EPOCH)
    stamp_sdist(shipped, BUILD_EPOCH)

    receipt_path = tmp_path / "receipt.json"
    assert main(["--receipt", str(receipt_path), "--check-sdist", str(shipped)]) == 0
    receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
    assert receipt["sha256"]["sdist"] == digest(shipped)
    assert verify(shipped_sdist=shipped)["sha256"]["sdist"] == digest(shipped)

    # Mismatched shipped sdist fails before writing receipt and names differing member/field.
    drifted = tmp_path / "drifted.tar.gz"
    _write_tar_gz(drifted, 1796550314.248065)
    bad_receipt = tmp_path / "bad-receipt.json"
    capsys.readouterr()
    assert main(["--receipt", str(bad_receipt), "--check-sdist", str(drifted)]) == 1
    assert not bad_receipt.exists()
    err = capsys.readouterr().err
    assert "drifted.tar.gz" in err
    assert "mtime" in err

    # Missing shipped sdist fails fast without running _build or writing receipt.
    build_calls.clear()
    missing_receipt = tmp_path / "missing-receipt.json"
    assert main(["--receipt", str(missing_receipt), "--check-sdist", str(tmp_path / "nope.tar.gz")]) == 1
    assert build_calls == []
    assert not missing_receipt.exists()


def test_package_workflow_ties_uploaded_sdist_to_receipt():
    workflow = yaml.safe_load((REPO_ROOT / ".github/workflows/package.yml").read_text(encoding="utf-8"))
    steps = {step["name"]: step for step in workflow["jobs"]["wheel-smoke"]["steps"] if "name" in step}
    sdist_run = steps["Build sdist and verify isolated consumer"]["run"]
    repro_run = steps["Verify reproducible release archives"]["run"]
    assert "tools.publishing.deterministic_sdist" in sdist_run
    assert "tools.verification.reproducible_release" in repro_run
    assert "--check-sdist" in repro_run
    assert '"$PACKAGE_DIR"/sdist/*.tar.gz' in repro_run
