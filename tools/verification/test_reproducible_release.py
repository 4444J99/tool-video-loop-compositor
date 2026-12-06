"""Focused diagnostics for release archive reproducibility."""
from __future__ import annotations

import tempfile
from pathlib import Path
import tarfile
import zipfile

import pytest

from tools.verification.reproducible_release import ReproducibilityError, compare_archives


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
