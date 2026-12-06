"""The release-candidate verifier rejects every inconsistent candidate directory."""
from __future__ import annotations

import hashlib
import io
import json
from pathlib import Path
import tarfile
import zipfile

import pytest

from tools.verification.release_candidate import MANIFEST_NAME, SCHEMA, main, verify_candidate

COMMIT = "c" * 40


def make(directory: Path) -> dict:
    directory.mkdir()
    rows = []
    artifacts = {}
    wheel = io.BytesIO()
    with zipfile.ZipFile(wheel, "w") as archive:
        archive.writestr("p/__init__.py", "")
        archive.writestr("p-1.0.0.dist-info/METADATA", "Name: p\nVersion: 1.0.0\n")
        archive.writestr("p-1.0.0.dist-info/WHEEL", "Wheel-Version: 1.0\n")
        archive.writestr("p-1.0.0.dist-info/RECORD", "")
    artifacts["wheel", "p-1.0.0-py3-none-any.whl"] = wheel.getvalue()
    sdist = io.BytesIO()
    with tarfile.open(fileobj=sdist, mode="w:gz") as archive:
        for name, body in {"PKG-INFO": b"Name: p\nVersion: 1.0.0\n", "pyproject.toml":
                           b"[tool.setuptools.packages.find]\nwhere=['src']\n[tool.setuptools.package-data]\n",
                           "src/simvltanea/__init__.py": b""}.items():
            info = tarfile.TarInfo("p-1.0.0/" + name); info.size = len(body)
            archive.addfile(info, io.BytesIO(body))
    artifacts["sdist", "p-1.0.0.tar.gz"] = sdist.getvalue()
    site_files = {"index.html": b"<html></html>"}
    site_files["manifest.json"] = json.dumps({"commit": COMMIT, "files": {"index.html": {
        "size": len(site_files["index.html"]), "sha256": hashlib.sha256(site_files["index.html"]).hexdigest()}}}).encode()
    site = io.BytesIO()
    with zipfile.ZipFile(site, "w") as archive:
        for name, body in site_files.items(): archive.writestr(name, body)
    artifacts["public-site", "site-1.0.0.zip"] = site.getvalue()
    for (kind, name), body in artifacts.items():
        (directory / name).write_bytes(body)
        rows.append({"name": name, "kind": kind, "sha256": hashlib.sha256(body).hexdigest(), "bytes": len(body),
                     "version": "1.0.0", "source_commit": COMMIT})
    document = {"schema": SCHEMA, "version": "1.0.0", "source_commit": COMMIT, "deliverables": rows,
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
    (lambda d, doc: (d / "p-1.0.0.tar.gz").write_bytes(b"tampered!"), "size|bytes differ"),
    (lambda d, doc: (d / "p-1.0.0.tar.gz").unlink(), "recorded but missing"),
    (lambda d, doc: (d / "extra.txt").write_text("x"), "unrecorded files"),
    (lambda d, doc: doc.update(version="1.0") or write(d, doc), "version is not X.Y.Z"),
    (lambda d, doc: doc.update(source_commit="abc") or write(d, doc), "40-character"),
    (lambda d, doc: doc["deliverables"][0].update(version="2.0.0") or write(d, doc), "differs from the candidate"),
    (lambda d, doc: doc["gates"][0].update(status="fail") or write(d, doc), "did not pass"),
    (lambda d, doc: doc.update(limitations=[]) or write(d, doc), "no limitations"),
    (lambda d, doc: (doc["deliverables"].pop(), write(d, doc)), "exactly one public-site|unrecorded"),
    (lambda d, doc: doc["deliverables"][0].update(name="../p.whl") or write(d, doc), "plain file name"),
    (lambda d, doc: doc["deliverables"][0].update(name=str(d / "p-1.0.0.tar.gz")) or write(d, doc), "plain file name"),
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
    (directory / "link").symlink_to(directory / "p-1.0.0.tar.gz")
    assert any("is a link" in problem for problem in verify_candidate(directory))


def test_a_missing_or_unreadable_manifest_is_refused(tmp_path):
    assert verify_candidate(tmp_path / "absent")
    (tmp_path / "c").mkdir()
    assert any("cannot read" in p for p in verify_candidate(tmp_path / "c"))
    (tmp_path / "c" / MANIFEST_NAME).write_text("not json")
    assert any("cannot read" in p for p in verify_candidate(tmp_path / "c"))


@pytest.mark.parametrize("kind,member,message", [
    ("wheel", "../escaped", "traversal"),
    ("public-site", "/absolute", "absolute"),
])
def test_zip_members_cannot_escape_extraction(tmp_path, kind, member, message):
    directory = tmp_path / "c"
    document = make(directory)
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr(member, "bad")
    replace(directory, document, kind, buffer.getvalue())
    assert any(message in problem for problem in verify_candidate(directory))
    assert not (tmp_path / "escaped").exists()


def test_duplicate_members_and_cross_version_metadata_are_named(tmp_path):
    directory = tmp_path / "c"
    document = make(directory)
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("p-2.0.0.dist-info/METADATA", "Name: p\nVersion: 2.0.0\n")
        archive.writestr("p-2.0.0.dist-info/WHEEL", "Wheel-Version: 1.0\n")
        archive.writestr("p-2.0.0.dist-info/RECORD", "")
        archive.writestr("same", "one")
        archive.writestr("same", "two")
    replace(directory, document, "wheel", buffer.getvalue())
    problems = verify_candidate(directory)
    assert any("duplicate member" in problem for problem in problems)

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("p-2.0.0.dist-info/METADATA", "Name: p\nVersion: 2.0.0\n")
        archive.writestr("p-2.0.0.dist-info/WHEEL", "Wheel-Version: 1.0\n")
        archive.writestr("p-2.0.0.dist-info/RECORD", "")
    replace(directory, document, "wheel", buffer.getvalue())
    assert any("differs from candidate version" in problem for problem in verify_candidate(directory))
