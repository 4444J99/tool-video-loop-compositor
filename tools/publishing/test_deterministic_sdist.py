"""stamp_sdist rewrites timestamps only."""
from __future__ import annotations

import gzip
import io
import tarfile

from tools.publishing.deterministic_sdist import BUILD_EPOCH, stamp_sdist


def make(path, mtime):
    with tarfile.open(path, "w:gz", format=tarfile.PAX_FORMAT) as archive:
        for name, kind, body, mode, uid, uname in (
            ("pkg-1", tarfile.DIRTYPE, b"", 0o755, 1000, "alice"),
            ("pkg-1/b.py", tarfile.REGTYPE, b"bbb", 0o755, 0, "root"),
            ("pkg-1/a.py", tarfile.REGTYPE, b"a", 0o644, 7, "bob"),
        ):
            info = tarfile.TarInfo(name)
            info.type, info.size, info.mode, info.uid, info.uname, info.gname = kind, len(body), mode, uid, uname, "grp"
            info.mtime = mtime
            info.pax_headers = {"mtime": str(mtime)}
            archive.addfile(info, io.BytesIO(body) if body else None)


def snapshot(path):
    with tarfile.open(path, "r:gz") as archive:
        return [(i.name, i.type, i.mode, i.uid, i.gid, i.uname, i.gname, i.size,
                 archive.extractfile(i).read() if i.isfile() else None) for i in archive.getmembers()]


def test_only_timestamps_change(tmp_path):
    path = tmp_path / "x.tar.gz"
    make(path, 1796550314.248065)
    before = snapshot(path)
    stamp_sdist(path)
    assert snapshot(path) == before  # names, order, modes, ownership and bytes untouched
    with tarfile.open(path, "r:gz") as archive:
        assert {i.mtime for i in archive.getmembers()} == {BUILD_EPOCH}
        assert all("mtime" not in i.pax_headers for i in archive.getmembers())
    assert gzip.open(path).name  # readable gzip stream


def test_two_builds_with_different_mtimes_become_identical(tmp_path):
    one, two = tmp_path / "1.tar.gz", tmp_path / "2.tar.gz"
    make(one, 1796550314.2); make(two, 1796550320.9)
    assert one.read_bytes() != two.read_bytes()
    stamp_sdist(one); stamp_sdist(two)
    assert one.read_bytes() == two.read_bytes()
