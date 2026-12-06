"""The release-candidate comparison explains mismatches and never blesses one."""
from __future__ import annotations

import gzip
import hashlib
import io
import json
import tarfile
import zipfile
from pathlib import Path

import pytest

from tools.verification import compare_release_candidates as cmp
from tools.verification import offline_release_candidate, release_sbom
from tools.verification.release_candidate import MANIFEST_NAME, SCHEMA, verify_candidate
from tools.verification.test_release_candidate import (COMMIT, CONSTRAINTS, PYPROJECT, build_sdist, build_site,
                                                       build_wheel)

INFO = "simvltanea-0.1.0.dist-info"


def candidate(directory: Path, *, wheel: bytes | None = None, sdist: bytes | None = None, site_files: dict | None = None,
              version: str = "0.1.0", commit: str = COMMIT, site: bytes | None = None, gates: list | None = None,
              pyproject: str = PYPROJECT, instructions: bytes = b"# Verify\n") -> Path:
    directory.mkdir(parents=True)
    wheel = wheel if wheel is not None else build_wheel(version=version)
    sdist = sdist if sdist is not None else build_sdist(version=version, extra={"pyproject.toml": pyproject.encode()})
    site = site if site is not None else build_site(commit=commit, files=site_files)
    with zipfile.ZipFile(io.BytesIO(wheel)) as archive:
        packages = release_sbom.wheel_packages(archive.namelist())
    with zipfile.ZipFile(io.BytesIO(site)) as archive:
        manifest = archive.read("manifest.json")
    assets = release_sbom.site_assets(manifest.decode(), hashlib.sha256(manifest).hexdigest())
    sbom = release_sbom.build_sbom(version=version, commit=commit, pyproject_text=pyproject, constraints_text=CONSTRAINTS,
                                   packages=packages, assets=assets)
    rows = []
    for kind, name, body in (("wheel", f"p-{version}-py3-none-any.whl", wheel), ("sdist", f"p-{version}.tar.gz", sdist),
                             ("public-site", f"site-{version}.zip", site), ("sbom", f"p-{version}.cdx.json", sbom),
                             ("verifier", "verify.py", Path(offline_release_candidate.__file__).read_bytes()),
                             ("instructions", "VERIFY.md", instructions)):
        (directory / name).write_bytes(body)
        rows.append({"name": name, "kind": kind, "sha256": hashlib.sha256(body).hexdigest(), "bytes": len(body),
                     "version": version, "source_commit": commit})
    document = {"schema": SCHEMA, "version": version, "source_commit": commit, "source_date_epoch": 0,
                "determinism": "fixed inputs", "deliverables": rows,
                "gates": gates or [{"name": "version", "command": ["python3"], "status": "pass"}],
                "limitations": ["nothing is released"]}
    (directory / MANIFEST_NAME).write_text(json.dumps(document), encoding="utf-8")
    assert verify_candidate(directory) == []
    return directory


def wheel_files(**changes) -> dict[str, bytes]:
    from tools.verification.test_release_candidate import LICENSE, metadata
    files = {"simvltanea/__init__.py": b"", f"{INFO}/METADATA": metadata(), f"{INFO}/WHEEL": b"Wheel-Version: 1.0\n",
             f"{INFO}/licenses/LICENSE": LICENSE}
    files.update(changes)
    return {name: body for name, body in files.items() if body is not None}


def run(old: Path, new: Path, capsys) -> tuple[int, str, str]:
    code = cmp.main([str(old), str(new)])
    out = capsys.readouterr()
    return code, out.out, out.err


def test_identical_candidates_print_one_success_line(tmp_path, capsys):
    old, new = candidate(tmp_path / "a"), candidate(tmp_path / "b")
    code, out, err = run(old, new, capsys)
    assert (code, out, err) == (0, "release candidates identical\n", "")
    assert cmp.compare(old, new) == []


def test_a_content_only_change_names_the_member_and_digests(tmp_path, capsys):
    old = candidate(tmp_path / "a")
    new = candidate(tmp_path / "b", wheel=build_wheel(wheel_files(**{"simvltanea/__init__.py": b"x = 1\n"})))
    code, out, err = run(old, new, capsys)
    assert code == 1 and err == ""
    assert "- wheel: bytes differ" in out
    assert "wheel: content differs: simvltanea/__init__.py (sha256 e3b0c44298fc -> " in out
    assert "size 0 -> 6" in out
    assert "x = 1" not in out  # never file content
    assert "metadata differs" not in out and "member added" not in out


def zip_with(files: dict[str, bytes], date=(1980, 1, 1, 0, 0, 0), mode=0o100644, compression=zipfile.ZIP_STORED,
             order=None, comment=b"") -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name in order or list(files):
            info = zipfile.ZipInfo(name, date)
            info.external_attr = mode << 16
            info.compress_type = compression
            archive.writestr(info, files[name])
        archive.comment = comment
    return buffer.getvalue()


def site_zip(commit=COMMIT, **kwargs) -> bytes:
    with zipfile.ZipFile(io.BytesIO(build_site(commit=commit))) as archive:
        files = {name: archive.read(name) for name in archive.namelist()}
    return zip_with(files, **kwargs)


def test_a_metadata_only_change_reports_mode_date_and_compression(tmp_path, capsys):
    old = candidate(tmp_path / "a", site=site_zip())
    new = candidate(tmp_path / "b", site=site_zip(date=(2020, 2, 2, 2, 2, 2), mode=0o100755, compression=zipfile.ZIP_DEFLATED))
    code, out, _ = run(old, new, capsys)
    assert code == 1
    assert "public-site: metadata differs: index.html (" in out
    for field in ("compression", "date", "mode"):
        assert field in out
    assert "content differs" not in out


def test_member_order_and_archive_comment_are_reported(tmp_path, capsys):
    with zipfile.ZipFile(io.BytesIO(build_site())) as archive:
        files = {name: archive.read(name) for name in archive.namelist()}
    old = candidate(tmp_path / "a", site=zip_with(files, order=["index.html", "manifest.json"]))
    new = candidate(tmp_path / "b", site=zip_with(files, order=["manifest.json", "index.html"], comment=b"hi"))
    code, out, _ = run(old, new, capsys)
    assert code == 1 and "public-site: member order differs" in out and "public-site: archive comment differs" in out


def test_identical_members_with_a_different_encoding_say_so(tmp_path, capsys):
    with zipfile.ZipFile(io.BytesIO(build_site())) as archive:
        files = {name: archive.read(name) for name in archive.namelist()}
    old = candidate(tmp_path / "a", site=zip_with(files))
    new = candidate(tmp_path / "b", site=zip_with(files, compression=zipfile.ZIP_DEFLATED))
    _, out, _ = run(old, new, capsys)
    assert "public-site: metadata differs" in out  # compression is recorded per member


def test_added_and_removed_members_are_sorted(tmp_path, capsys):
    old = candidate(tmp_path / "a", site_files={"index.html": b"<html></html>", "b.html": b"b", "a.html": b"a"})
    new = candidate(tmp_path / "b", site_files={"index.html": b"<html></html>", "z.html": b"z", "y.html": b"y"})
    code, out, _ = run(old, new, capsys)
    lines = [line for line in out.splitlines() if "member" in line]
    assert code == 1
    assert lines == ["- public-site: member removed: a.html", "- public-site: member removed: b.html",
                     "- public-site: member added: y.html", "- public-site: member added: z.html"]


def test_sdist_member_changes_and_the_gzip_header_are_reported(tmp_path, capsys):
    old = candidate(tmp_path / "a")
    new = candidate(tmp_path / "b", sdist=build_sdist(extra={"src/simvltanea/new.py": b"print(1)\n", "src/simvltanea/__init__.py": b"# changed\n"}))
    code, out, _ = run(old, new, capsys)
    assert code == 1
    assert "sdist: member added: simvltanea-0.1.0/src/simvltanea/new.py" in out
    assert "sdist: content differs: simvltanea-0.1.0/src/simvltanea/__init__.py" in out
    assert "print(1)" not in out and "# changed" not in out
    stamped = gzip.compress(gzip.decompress(build_sdist()), mtime=12345)
    third = candidate(tmp_path / "c", sdist=stamped)
    _, out, _ = run(old, third, capsys)
    assert "sdist: archive gzip-header differs" in out


def test_sdist_tar_metadata_is_reported(tmp_path, capsys):
    raw = gzip.decompress(build_sdist())
    out_buffer = io.BytesIO()
    with tarfile.open(fileobj=io.BytesIO(raw)) as source, tarfile.open(fileobj=out_buffer, mode="w") as target:
        for member in source.getmembers():
            member.mtime, member.mode, member.uname = 99, 0o600, "someone"
            target.addfile(member, source.extractfile(member) if member.isfile() else None)
    old = candidate(tmp_path / "a")
    new = candidate(tmp_path / "b", sdist=gzip.compress(out_buffer.getvalue(), mtime=0))
    _, out, _ = run(old, new, capsys)
    assert "sdist: metadata differs: simvltanea-0.1.0/src/simvltanea/__init__.py (" in out
    for field in ("mode", "mtime", "uname"):
        assert field in out


def test_a_cross_version_change_leads_with_the_manifest_lines(tmp_path, capsys, monkeypatch):
    old = candidate(tmp_path / "a")
    new = candidate(tmp_path / "b", version="0.2.0", commit="d" * 40)
    code, out, _ = run(old, new, capsys)
    lines = out.splitlines()
    assert code == 1
    assert lines[1] == "- manifest: version differs: 0.1.0 -> 0.2.0"
    assert lines[2] == f"- manifest: source_commit differs: {COMMIT} -> {'d' * 40}"
    assert any(line.startswith("- sbom: ") for line in lines)
    assert any("metadata differs" in line or "content differs" in line for line in lines)


def test_gate_changes_and_the_sbom_diff_are_reported(tmp_path, capsys):
    old = candidate(tmp_path / "a")
    new = candidate(tmp_path / "b", gates=[{"name": "version", "command": ["python3", "-m", "x"], "status": "pass"}],
                    site_files={"index.html": b"<html></html>", "extra.html": b"e"})
    _, out, _ = run(old, new, capsys)
    assert "manifest: gates differ" in out
    assert "sbom: component added: site-asset:extra.html" in out
    assert "sbom: field differs: serialNumber" not in out  # same version and commit give the same serial


def test_output_is_stable_and_names_no_path(tmp_path, capsys):
    old = candidate(tmp_path / "a")
    new = candidate(tmp_path / "b", wheel=build_wheel(wheel_files(**{"simvltanea/__init__.py": b"x\n"})))
    first = run(old, new, capsys)
    second = run(old, new, capsys)
    assert first == second
    assert str(tmp_path) not in first[1] + first[2]


def test_a_candidate_that_does_not_verify_is_refused_with_the_canonical_reasons(tmp_path, capsys):
    old = candidate(tmp_path / "a")
    new = candidate(tmp_path / "b")
    next(new.glob("*.tar.gz")).write_bytes(b"tampered")
    code, out, err = run(old, new, capsys)
    assert code == 2 and out == "" and "NEW is not a verified candidate" in err and "bytes differ" in err
    (old / MANIFEST_NAME).unlink()
    code, _, err = run(old, tmp_path / "b", capsys)
    assert code == 2 and "OLD is not a verified candidate" in err


def test_many_differences_are_bounded(tmp_path, capsys):
    many = {f"f{i:03}.html": b"x" for i in range(60)}
    old = candidate(tmp_path / "a")
    new = candidate(tmp_path / "b", site_files={"index.html": b"<html></html>", **many})
    _, out, _ = run(old, new, capsys)
    assert out.count("\n- ") <= cmp.MAX_REPORTED + 1 and "more" in out.splitlines()[-1]


def test_archive_reading_is_bounded(tmp_path, monkeypatch):
    path = tmp_path / "z.zip"
    path.write_bytes(zip_with({"a": b"1234", "b": b"5678"}))
    monkeypatch.setattr(cmp, "MAX_MEMBERS", 1)
    with pytest.raises(cmp.CompareError, match="more than"):
        cmp.zip_members(path)
    monkeypatch.setattr(cmp, "MAX_MEMBERS", 10)
    monkeypatch.setattr(cmp, "MAX_MEMBER_BYTES", 3)
    with pytest.raises(cmp.CompareError, match="larger than"):
        cmp.zip_members(path)
    tar = tmp_path / "t.tar.gz"
    tar.write_bytes(build_sdist())
    with pytest.raises(cmp.CompareError, match="larger than"):
        cmp.tar_members(tar)
    monkeypatch.setattr(cmp, "MAX_MEMBER_BYTES", 10_000)
    monkeypatch.setattr(cmp, "MAX_TOTAL_BYTES", 5)
    with pytest.raises(cmp.CompareError, match="larger than"):
        cmp.zip_members(path)


def test_unreadable_archives_and_hostile_names_never_touch_the_filesystem(tmp_path):
    bad = tmp_path / "bad.zip"
    bad.write_bytes(b"not a zip")
    with pytest.raises(cmp.CompareError, match="not a readable zip"):
        cmp.zip_members(bad)
    bad.write_bytes(b"not a tar")
    with pytest.raises(cmp.CompareError, match="not a readable tar"):
        cmp.tar_members(bad)
    hostile = tmp_path / "h.zip"
    hostile.write_bytes(zip_with({"../escape": b"x", "/abs": b"y", "tab\tname\x1b[31m": b"z"}))
    order, members, _ = cmp.zip_members(hostile)
    assert sorted(order) == sorted(members) and not (tmp_path.parent / "escape").exists()
    lines = cmp.compare_members("z", cmp.zip_members(hostile), (["a"], {"a": dict(members["/abs"])}, {"comment": ""}))
    assert all("\x1b" not in line and "\t" not in line for line in lines)
    repeated = tmp_path / "r.zip"
    with zipfile.ZipFile(repeated, "w") as archive:
        archive.writestr("same", b"1")
        with pytest.warns(UserWarning):
            archive.writestr("same", b"2")
    with pytest.raises(cmp.CompareError, match="repeats member"):
        cmp.zip_members(repeated)


def test_the_diagnostic_never_writes_or_changes_a_candidate(tmp_path, capsys):
    old = candidate(tmp_path / "a")
    new = candidate(tmp_path / "b", wheel=build_wheel(wheel_files(**{"simvltanea/__init__.py": b"x\n"})))
    before = {(d.name, p.name): p.read_bytes() for d in (old, new) for p in d.iterdir()}, sorted(p.name for p in tmp_path.iterdir())
    run(old, new, capsys)
    after = {(d.name, p.name): p.read_bytes() for d in (old, new) for p in d.iterdir()}, sorted(p.name for p in tmp_path.iterdir())
    assert before == after


def test_over_bound_archives_are_refused_before_the_verifier_unpacks_anything(tmp_path, monkeypatch, capsys):
    old, new = candidate(tmp_path / "a"), candidate(tmp_path / "b")  # byte-identical deliverables
    called = []
    from tools.verification import release_candidate
    monkeypatch.setattr(cmp, "verify_candidate", lambda directory: called.append(directory) or [])
    monkeypatch.setattr(cmp, "MAX_MEMBER_BYTES", 3)
    code, out, err = run(old, new, capsys)
    assert code == 2 and "larger than the comparison bound" in err and called == []
    monkeypatch.setattr(cmp, "MAX_MEMBER_BYTES", 10_000)
    monkeypatch.setattr(cmp, "MAX_MEMBERS", 1)
    assert run(old, new, capsys)[0] == 2 and called == []
    monkeypatch.setattr(cmp, "MAX_MEMBERS", 100)
    monkeypatch.setattr(cmp, "MAX_TOTAL_BYTES", 1)
    assert run(old, new, capsys)[0] == 2 and called == []
    assert release_candidate  # the real verifier is untouched elsewhere


def test_an_sbom_range_change_with_the_same_pins_is_explained(tmp_path, capsys):
    old = candidate(tmp_path / "a")
    new = candidate(tmp_path / "b", pyproject=PYPROJECT.replace("pytest>=8,<10", "pytest>=8,<11"))
    _, out, _ = run(old, new, capsys)
    assert "sbom: component differs: verification-direct:pytest (property:simvltanea:declared-range; version 9.2.0 -> 9.2.0)" in out


def test_paths_are_redacted_from_every_refusal(tmp_path, capsys):
    old = candidate(tmp_path / "a")
    code, _, err = run(old, tmp_path / "private-place" / "missing", capsys)
    assert code == 2 and str(tmp_path) not in err and "NEW" in err
    code, _, err = run(tmp_path / "private-place" / "gone", old, capsys)
    assert code == 2 and str(tmp_path) not in err and "OLD" in err


def test_fractional_tar_times_are_kept(tmp_path, capsys):
    def stamped(mtime: float) -> bytes:
        raw = gzip.decompress(build_sdist())
        out_buffer = io.BytesIO()
        with tarfile.open(fileobj=io.BytesIO(raw)) as source, tarfile.open(fileobj=out_buffer, mode="w", format=tarfile.PAX_FORMAT) as target:
            for member in source.getmembers():
                member.mtime = mtime
                target.addfile(member, source.extractfile(member) if member.isfile() else None)
        return gzip.compress(out_buffer.getvalue(), mtime=0)
    old = candidate(tmp_path / "a", sdist=stamped(1700000000.1))
    new = candidate(tmp_path / "b", sdist=stamped(1700000000.9))
    _, out, _ = run(old, new, capsys)
    assert "mtime 1700000000.1 -> 1700000000.9" in out and "only the archive encoding" not in out


@pytest.mark.parametrize("bad_name", [None, 7, ["x"]])
def test_a_non_string_deliverable_name_is_refused_not_a_traceback(tmp_path, capsys, bad_name):
    old, new = candidate(tmp_path / "a"), candidate(tmp_path / "b")
    path = old / MANIFEST_NAME
    document = json.loads(path.read_text(encoding="utf-8"))
    document["deliverables"][0]["name"] = bad_name
    path.write_text(json.dumps(document), encoding="utf-8")
    code, out, err = run(old, new, capsys)
    assert code == 2 and "Traceback" not in err and err.strip()


def _named_sdist(name: str) -> bytes:
    import io as _io
    raw = gzip.decompress(build_sdist())
    buffer = _io.BytesIO()
    with gzip.GzipFile(filename=name, mode="wb", fileobj=buffer, mtime=0) as handle:
        handle.write(raw)
    return buffer.getvalue()


def test_gzip_original_filename_difference_is_reported(tmp_path, capsys):
    old = candidate(tmp_path / "a", sdist=_named_sdist("old.tar"))
    new = candidate(tmp_path / "b", sdist=_named_sdist("new.tar"))
    code, out, _ = run(old, new, capsys)
    assert code == 1
    assert "sdist: archive gzip-header differs" in out


def test_oversized_tar_extension_records_are_refused_before_parsing(tmp_path, monkeypatch):
    import io as _io
    import tarfile as _tarfile
    from tools.verification import compare_release_candidates as cmp
    buffer = _io.BytesIO()
    with _tarfile.open(fileobj=buffer, mode="w", format=_tarfile.PAX_FORMAT) as archive:
        info = _tarfile.TarInfo("x/a.txt")
        info.pax_headers = {"comment": "c" * 10_000}
        archive.addfile(info, _io.BytesIO(b""))
    path = tmp_path / "s.tar.gz"
    path.write_bytes(gzip.compress(buffer.getvalue(), mtime=0))
    monkeypatch.setattr(cmp, "MAX_TOTAL_BYTES", 100)
    monkeypatch.setattr(cmp, "MAX_MEMBERS", 1)
    monkeypatch.setattr(cmp, "TAR_OVERHEAD_PER_MEMBER", 1024)
    directory = tmp_path / "c"
    directory.mkdir()
    (directory / "s.tar.gz").write_bytes(path.read_bytes())
    (directory / cmp.MANIFEST_NAME).write_text(json.dumps(
        {"deliverables": [{"kind": "sdist", "name": "s.tar.gz"}]}), encoding="utf-8")
    with pytest.raises(cmp.CompareError, match="larger than the comparison bound"):
        cmp.precheck(directory)


def test_short_relative_directory_names_do_not_corrupt_the_diagnostic(tmp_path, capsys, monkeypatch):
    monkeypatch.chdir(tmp_path)
    code, _, err = run(Path("a"), Path("b"), capsys)
    assert code == 2
    assert "cOLDndidOLDte" not in err and "NEW verified" not in err
    assert "candidate" in err


def test_a_relative_directory_prefix_is_still_redacted():
    text = cmp._redact("a/release-candidate.json is missing; a is odd", Path("a"), "OLD")
    assert text == "OLD/release-candidate.json is missing; a is odd"


def test_a_zip_extra_field_difference_is_metadata_not_encoding(tmp_path, capsys):
    def site(extra: bytes) -> bytes:
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as archive:
            info = zipfile.ZipInfo("index.html", date_time=(2020, 1, 1, 0, 0, 0))
            info.extra = extra
            archive.writestr(info, b"<html></html>")
        return buffer.getvalue()
    old = zip_members_from(site(b"UT\x05\x00\x01\x00\x00\x00\x01"))
    new = zip_members_from(site(b"UT\x05\x00\x01\x00\x00\x00\x02"))
    lines = cmp.compare_members("public-site", old, new)
    assert any("metadata differs: index.html" in line and "extra" in line for line in lines)


def zip_members_from(body: bytes):
    import tempfile
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "x.zip"
        path.write_bytes(body)
        return cmp.zip_members(path)


def test_corrupt_deflate_data_while_skipping_is_left_to_the_verifier(tmp_path):
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w") as archive:
        info = tarfile.TarInfo("x/big.bin")
        info.size = 1 << 20
        archive.addfile(info, io.BytesIO(bytes(1 << 20)))
    first = gzip.compress(buffer.getvalue()[:1024], mtime=0)
    corrupt = first + b"\x1f\x8b\x08\x00\x00\x00\x00\x00\x00\x03" + b"\xff" * 200
    directory = tmp_path / "c"
    directory.mkdir()
    (directory / "s.tar.gz").write_bytes(corrupt)
    (directory / cmp.MANIFEST_NAME).write_text(json.dumps(
        {"deliverables": [{"kind": "sdist", "name": "s.tar.gz"}]}), encoding="utf-8")
    cmp.precheck(directory)  # no zlib.error traceback


def test_changed_verifier_instructions_are_reported_without_content(tmp_path, capsys):
    old = candidate(tmp_path / "a")
    new = candidate(tmp_path / "b", instructions=b"# Verify differently\n")
    code, out, err = run(old, new, capsys)
    assert code == 1 and err == ""
    assert "- instructions: bytes differ" in out
    assert "differently" not in out


def test_zip_entry_count_is_bounded_before_the_directory_is_parsed(tmp_path, monkeypatch):
    path = tmp_path / "many.zip"
    with zipfile.ZipFile(path, "w") as archive:
        for index in range(5):
            archive.writestr(f"m{index}", b"")
    assert cmp._zip_entry_count(path) == 5
    monkeypatch.setattr(cmp, "MAX_MEMBERS", 1)
    old = candidate(tmp_path / "a")
    site = next(old.glob("site-*.zip"))
    site.write_bytes(path.read_bytes())
    monkeypatch.setattr(cmp, "verify_candidate", lambda d: pytest.fail("verifier must not run"))
    with pytest.raises(cmp.CompareError):
        cmp.precheck(old)


def test_an_unterminated_gzip_header_field_is_refused_not_truncated(tmp_path):
    path = tmp_path / "x.tar.gz"
    path.write_bytes(b"\x1f\x8b\x08\x08" + b"\0" * 6 + b"n" * (cmp.MAX_HEADER_FIELD + 5))
    with pytest.raises(cmp.CompareError, match="gzip header field"):
        cmp._gzip_header(path)


def test_long_metadata_values_are_reported_by_length_and_digest():
    shown = cmp._show("u" * 5000)
    assert len(shown) < 100 and "5002 characters" in shown and "u" * 20 not in shown
    assert cmp._show("root") == "'root'"


def test_distinct_non_string_sbom_references_are_not_merged():
    old = json.dumps({"components": [{"bom-ref": None, "description": "a"}, {"bom-ref": "None", "description": "b"}]}).encode()
    new = json.dumps({"components": [{"bom-ref": None, "description": "changed"}, {"bom-ref": "None", "description": "b"}]}).encode()
    assert any("component differs" in line for line in cmp.compare_sbom(old, new))


def test_a_path_like_deliverable_name_is_never_opened_by_the_precheck(tmp_path, monkeypatch):
    directory = tmp_path / "c"
    directory.mkdir()
    (tmp_path / "outside.zip").write_bytes(b"not a zip")
    (directory / cmp.MANIFEST_NAME).write_text(json.dumps({"deliverables": [
        {"kind": "wheel", "name": "../outside.zip"}, {"kind": "sdist", "name": "/etc/passwd"}]}))
    opened = []
    monkeypatch.setattr(cmp, "_zip_entry_count", lambda path: opened.append(path))
    cmp.precheck(directory)
    assert opened == []


def test_a_non_ascii_private_path_is_redacted_before_escaping(tmp_path, capsys):
    missing = tmp_path / "José" / "missing"
    code, _, err = run(missing, missing, capsys)
    assert code == 2 and "José" not in err and "Jos\\xe9" not in err
