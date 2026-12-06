"""The release-candidate verifier rejects every inconsistent candidate directory."""
from __future__ import annotations

import base64
import gzip
import hashlib
import io
import json
from pathlib import Path
import tarfile
import tempfile
import zipfile

import pytest

from tools.verification.release_candidate import MANIFEST_NAME, SCHEMA, main, verify_candidate

COMMIT = "c" * 40


README = b"# Independent Loop Compositor\n\nBody.\n"
LICENSE = b"MIT License\n\nText.\n"
METADATA_HEAD = (
    "Metadata-Version: 2.4\nName: {name}\nVersion: {version}\n"
    "Summary: Independent Loop Compositor: simultaneous audiovisual composition and rendering\n"
    "Keywords: audiovisual,compositor,video,video-loops\n"
    "Author: Anthony James Padavano\nLicense-Expression: MIT\n"
    "Classifier: Programming Language :: Python :: 3\nClassifier: Programming Language :: Python :: 3.12\n"
    "Classifier: Operating System :: OS Independent\nClassifier: Topic :: Multimedia :: Video\n"
    "Project-URL: Repository, https://github.com/4444J99/simvltanea\n"
    "Project-URL: Documentation, https://github.com/4444J99/simvltanea/blob/main/README.md\n"
    "Project-URL: Live Site, https://loop-compositor-studio.pages.dev/\n"
    "Requires-Python: >=3.12\nDescription-Content-Type: text/markdown\nLicense-File: LICENSE\n\n"
)


def metadata(name: str = "simvltanea", version: str = "0.1.0") -> bytes:
    return METADATA_HEAD.format(name=name, version=version).encode() + README


def record_row(name: str, body: bytes) -> str:
    digest = base64.urlsafe_b64encode(hashlib.sha256(body).digest()).rstrip(b"=").decode()
    return f"{name},sha256={digest},{len(body)}"


def build_wheel(files: dict[str, bytes] | None = None, version: str = "0.1.0", name: str = "simvltanea",
                record: bool = True) -> bytes:
    info = f"simvltanea-{version}.dist-info"
    files = {"simvltanea/__init__.py": b"", f"{info}/METADATA": metadata(name, version),
             f"{info}/WHEEL": b"Wheel-Version: 1.0\n", f"{info}/licenses/LICENSE": LICENSE} if files is None else dict(files)
    if record:
        files[f"{info}/RECORD"] = ("\n".join([record_row(n, b) for n, b in files.items()] + [f"{info}/RECORD,,"]) + "\n").encode()
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for member, body in files.items():
            archive.writestr(zipfile.ZipInfo(member, (1980, 1, 1, 0, 0, 0)), body)
    return buffer.getvalue()


def build_sdist(version: str = "0.1.0", extra: dict[str, bytes] | None = None, skip: tuple[str, ...] = ()) -> bytes:
    members = {"PKG-INFO": metadata(version=version), "README.md": README, "LICENSE": LICENSE,
               "pyproject.toml": b"[tool.setuptools.packages.find]\nwhere=['src']\n[tool.setuptools.package-data]\n",
               "src/simvltanea/__init__.py": b"", **(extra or {})}
    sdist = io.BytesIO()
    with tarfile.open(fileobj=sdist, mode="w") as archive:
        for name, body in members.items():
            if name in skip:
                continue
            info = tarfile.TarInfo(f"simvltanea-{version}/" + name); info.size = len(body); info.mtime = 0
            archive.addfile(info, io.BytesIO(body))
    return gzip.compress(sdist.getvalue(), mtime=0)


def build_site(commit: str = COMMIT, files: dict[str, bytes] | None = None, manifest: dict | None = None) -> bytes:
    site_files = {"index.html": b"<html></html>"} if files is None else dict(files)
    site_files["manifest.json"] = json.dumps(manifest if manifest is not None else {"commit": commit, "files": {
        name: {"size": len(body), "sha256": hashlib.sha256(body).hexdigest()} for name, body in site_files.items()}}).encode()
    site = io.BytesIO()
    with zipfile.ZipFile(site, "w") as archive:
        for name, body in site_files.items():
            archive.writestr(zipfile.ZipInfo(name, (1980, 1, 1, 0, 0, 0)), body)  # fixed time: same input, same bytes
    return site.getvalue()


def make(directory: Path) -> dict:
    directory.mkdir()
    rows = []
    artifacts = {("wheel", "p-0.1.0-py3-none-any.whl"): build_wheel(), ("sdist", "p-0.1.0.tar.gz"): build_sdist(),
                 ("public-site", "site-0.1.0.zip"): build_site()}
    for (kind, name), body in artifacts.items():
        (directory / name).write_bytes(body)
        rows.append({"name": name, "kind": kind, "sha256": hashlib.sha256(body).hexdigest(), "bytes": len(body),
                     "version": "0.1.0", "source_commit": COMMIT})
    document = {"schema": SCHEMA, "version": "0.1.0", "source_commit": COMMIT, "deliverables": rows,
                "gates": [{"name": "version", "command": ["python3"], "status": "pass"}],
                "limitations": ["nothing is released"]}
    write(directory, document)
    return document


def write(directory: Path, document: dict) -> None:
    (directory / MANIFEST_NAME).write_text(json.dumps(document), encoding="utf-8")


def replace(directory: Path, document: dict, kind: str, body: bytes) -> None:
    row = next(item for item in document["deliverables"] if item["kind"] == kind)
    (directory / row["name"]).write_bytes(body)
    row.update(bytes=len(body), sha256=hashlib.sha256(body).hexdigest())
    write(directory, document)


def test_a_consistent_candidate_verifies(tmp_path, capsys):
    make(tmp_path / "c")
    assert verify_candidate(tmp_path / "c") == []
    assert main([str(tmp_path / "c")]) == 0 and "ok" in capsys.readouterr().out


@pytest.mark.parametrize("mutate, message", [
    (lambda d, doc: (d / "p-0.1.0.tar.gz").write_bytes(b"tampered!"), "size|bytes differ"),
    (lambda d, doc: (d / "p-0.1.0.tar.gz").unlink(), "recorded but missing"),
    (lambda d, doc: (d / "extra.txt").write_text("x"), "unrecorded files"),
    (lambda d, doc: doc.update(version="1.0") or write(d, doc), "version is not X.Y.Z"),
    (lambda d, doc: doc.update(source_commit="abc") or write(d, doc), "40-character"),
    (lambda d, doc: doc["deliverables"][0].update(version="2.0.0") or write(d, doc), "differs from the candidate"),
    (lambda d, doc: doc["gates"][0].update(status="fail") or write(d, doc), "did not pass"),
    (lambda d, doc: doc.update(limitations=[]) or write(d, doc), "no limitations"),
    (lambda d, doc: (doc["deliverables"].pop(), write(d, doc)), "exactly one public-site|unrecorded"),
    (lambda d, doc: doc["deliverables"][0].update(name="../p.whl") or write(d, doc), "plain file name"),
    (lambda d, doc: doc["deliverables"][0].update(name=str(d / "p-0.1.0.tar.gz")) or write(d, doc), "plain file name"),
    (lambda d, doc: doc["deliverables"][0].update(name="sub\\x.whl") or write(d, doc), "plain file name"),
    (lambda d, doc: doc["deliverables"][0].update(name="var/x.whl") or write(d, doc), "plain file name"),
    (lambda d, doc: doc.update(schema="other") or write(d, doc), "schema"),
])
def test_each_inconsistency_is_named(tmp_path, mutate, message, capsys):
    directory = tmp_path / "c"
    document = make(directory)
    mutate(directory, document)
    problems = verify_candidate(directory)
    assert problems and any(__import__("re").search(message, problem) for problem in problems), problems
    assert main([str(directory)]) == 1


def test_a_link_inside_a_candidate_is_refused(tmp_path):
    directory = tmp_path / "c"
    make(directory)
    (directory / "link").symlink_to(directory / "p-0.1.0.tar.gz")
    assert any("is a link" in problem for problem in verify_candidate(directory))


def test_a_missing_or_unreadable_manifest_is_refused(tmp_path):
    assert verify_candidate(tmp_path / "absent")
    (tmp_path / "c").mkdir()
    assert any("cannot read" in p for p in verify_candidate(tmp_path / "c"))
    (tmp_path / "c" / MANIFEST_NAME).write_text("not json")
    assert any("cannot read" in p for p in verify_candidate(tmp_path / "c"))


def replaced(tmp_path, kind, body):
    tmp_path.mkdir(parents=True, exist_ok=True)
    directory = tmp_path / "c"
    document = make(directory)
    replace(directory, document, kind, body)
    return directory, verify_candidate(directory)


def zipped(members: list[tuple[str, bytes]]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, body in members:
            archive.writestr(name, body)
    return buffer.getvalue()


def tarred(add) -> bytes:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as archive:
        add(archive)
    return buffer.getvalue()


@pytest.mark.parametrize("kind,member,message", [
    ("wheel", "../escaped", "traversal"),
    ("public-site", "/absolute", "absolute"),
])
def test_zip_members_cannot_escape_extraction(tmp_path, monkeypatch, kind, member, message):
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(scratch))
    _, problems = replaced(tmp_path, kind, zipped([(member, b"bad")]))
    assert any(message in problem for problem in problems)
    assert not list(tmp_path.rglob("escaped")) and not (tmp_path / "absolute").exists()
    assert list(scratch.iterdir()) == []  # the scratch directory is cleaned up


def test_duplicate_members_and_cross_version_metadata_are_named(tmp_path):
    _, problems = replaced(tmp_path, "wheel", zipped([("same", b"one"), ("same", b"two")]))
    assert any("duplicate member" in problem for problem in problems)
    _, problems = replaced(tmp_path / "v", "wheel", build_wheel(version="2.0.0"))
    assert any("differs from candidate version" in problem for problem in problems)
    _, problems = replaced(tmp_path / "s", "sdist", build_sdist(version="2.0.0"))
    assert any("sdist: package version '2.0.0' differs" in problem for problem in problems)


def test_a_wheel_without_package_files_is_refused(tmp_path):
    info = "simvltanea-0.1.0.dist-info"
    body = build_wheel({f"{info}/METADATA": metadata(), f"{info}/WHEEL": b"Wheel-Version: 1.0\n",
                        f"{info}/licenses/LICENSE": LICENSE})
    _, problems = replaced(tmp_path, "wheel", body)
    assert any("no installed package files" in problem for problem in problems), problems


def test_a_tampered_wheel_file_no_longer_matches_record(tmp_path):
    info = "simvltanea-0.1.0.dist-info"
    good = build_wheel()
    with zipfile.ZipFile(io.BytesIO(good)) as archive:
        members = [(n, archive.read(n)) for n in archive.namelist()]
    tampered = [(n, b"print('x')" if n == "simvltanea/__init__.py" else b) for n, b in members]
    _, problems = replaced(tmp_path, "wheel", zipped(tampered))
    assert any("does not match its RECORD" in problem for problem in problems), problems
    extra = zipped(members + [("simvltanea/extra.py", b"")])
    _, problems = replaced(tmp_path / "e", "wheel", extra)
    assert any("extra.py is not listed" in problem for problem in problems), problems
    assert info


def test_a_wheel_with_another_name_is_refused(tmp_path):
    _, problems = replaced(tmp_path, "wheel", build_wheel(name="other"))
    assert any("distribution metadata" in problem and "Name" in problem for problem in problems), problems


def test_a_wheel_missing_record_or_dist_info_is_refused(tmp_path):
    _, problems = replaced(tmp_path, "wheel", build_wheel(record=False))
    assert any("missing" in problem and "RECORD" in problem for problem in problems), problems
    _, problems = replaced(tmp_path / "d", "wheel", zipped([("simvltanea/__init__.py", b"")]))
    assert any("expected exactly one *.dist-info" in problem for problem in problems), problems


def test_an_sdist_without_pkg_info_is_refused(tmp_path):
    _, problems = replaced(tmp_path, "sdist", build_sdist(skip=("PKG-INFO",)))
    assert any("PKG-INFO" in problem for problem in problems), problems


def test_sdist_links_traversal_and_corruption_are_refused(tmp_path):
    def link(archive):
        info = tarfile.TarInfo("p-0.1.0/link"); info.type = tarfile.SYMTYPE; info.linkname = "/etc/passwd"
        archive.addfile(info)

    def traversal(archive):
        body = b"bad"; info = tarfile.TarInfo("../escaped"); info.size = len(body)
        archive.addfile(info, io.BytesIO(body))

    for index, (body, message) in enumerate([(tarred(link), "link or non-regular"), (tarred(traversal), "traversal"),
                                             (build_sdist()[:40], "not a readable .tar.gz")]):
        _, problems = replaced(tmp_path / str(index), "sdist", body)
        assert any(message in problem for problem in problems), problems


def test_zip_links_and_truncated_archives_are_refused(tmp_path):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        info = zipfile.ZipInfo("link"); info.external_attr = (0o120777) << 16
        archive.writestr(info, "/etc/passwd")
    _, problems = replaced(tmp_path / "l", "public-site", buffer.getvalue())
    assert any("is a link" in problem for problem in problems), problems
    _, problems = replaced(tmp_path / "t", "wheel", build_wheel()[:30])
    assert any("not a readable zip archive" in problem for problem in problems), problems


def test_a_file_and_directory_clash_is_named_precisely(tmp_path):
    _, problems = replaced(tmp_path, "public-site", zipped([("index.html", b"a"), ("index.html/x", b"b")]))
    assert any("conflicts with another member" in problem for problem in problems), problems
    assert not any("not a readable zip" in problem for problem in problems)


def test_site_manifest_commit_privacy_and_budget_failures_are_named(tmp_path):
    _, problems = replaced(tmp_path / "m", "public-site", build_site(files={"index.html": b"<html></html>", "extra.html": b"x"},
                           manifest={"commit": COMMIT, "files": {"index.html": {"size": 1, "sha256": "0" * 64}}}))
    assert any(problem.startswith("public-site:") for problem in problems), problems
    _, problems = replaced(tmp_path / "c", "public-site", build_site(commit="d" * 40))
    assert any("manifest commit" in problem for problem in problems), problems
    _, problems = replaced(tmp_path / "p", "public-site", build_site(files={"index.html": b"<html>mail someone.private@gmail.com</html>"}))
    assert any(problem.startswith("public-site privacy:") for problem in problems), problems
    _, problems = replaced(tmp_path / "b", "public-site", build_site(
        files={"index.html": b'<html><script src="https://evil.example.org/x.js"></script></html>'}))
    assert any(problem.startswith("public-site budget:") for problem in problems), problems
