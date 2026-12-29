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
import subprocess
import sys

import pytest

from tools.verification import release_sbom
from tools.verification.release_candidate import MANIFEST_NAME, SCHEMA, main, verify_candidate
from tools.verification import offline_release_candidate

COMMIT = "c" * 40


PYPROJECT = ('[project]\nname = "simvltanea"\nversion = "0.1.0"\n[project.optional-dependencies]\n'
             'verification = ["Pillow==13.0.0", "pytest>=8,<10"]\n'
             "[tool.setuptools.packages.find]\nwhere=['src']\n[tool.setuptools.package-data]\n")
CONSTRAINTS = "# direct\nPillow==13.0.0\npytest==9.2.0\n\n# transitive\niniconfig==2.3.1\npluggy==1.7.0\n"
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
               "pyproject.toml": PYPROJECT.encode(), "constraints/verification.txt": CONSTRAINTS.encode(),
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


def build_sbom(version: str = "0.1.0", commit: str = COMMIT, **overrides) -> bytes:
    """The SBOM of the default wheel, site and sdist fixtures, unless an input is overridden."""
    inputs = dict(version=version, commit=commit, pyproject_text=PYPROJECT, constraints_text=CONSTRAINTS,
                  packages=["simvltanea"], assets=release_sbom.site_assets(
                      zipfile.ZipFile(io.BytesIO(build_site(commit))).read("manifest.json").decode(),
                      hashlib.sha256(zipfile.ZipFile(io.BytesIO(build_site(commit))).read("manifest.json")).hexdigest()))
    inputs.update(overrides)
    return release_sbom.build_sbom(**inputs)


def make(directory: Path) -> dict:
    directory.mkdir()
    rows = []
    artifacts = {("wheel", "p-0.1.0-py3-none-any.whl"): build_wheel(), ("sdist", "p-0.1.0.tar.gz"): build_sdist(),
                 ("public-site", "site-0.1.0.zip"): build_site(), ("sbom", "p-0.1.0.cdx.json"): build_sbom(),
                 ("verifier", "verify.py"): Path(offline_release_candidate.__file__).read_bytes(),
                 ("instructions", "VERIFY.md"): b"# Verify\n"}
    for (kind, name), body in artifacts.items():
        (directory / name).write_bytes(body)
        rows.append({"name": name, "kind": kind, "sha256": hashlib.sha256(body).hexdigest(), "bytes": len(body),
                     "version": "0.1.0", "source_commit": COMMIT})
    document = {"schema": SCHEMA, "version": "0.1.0", "source_commit": COMMIT, "source_date_epoch": 0,
                "deliverables": rows,
                "gates": [{"name": "version", "command": ["python3"], "status": "pass"}],
                "limitations": ["nothing is released"], "determinism": "fixed inputs"}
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


def test_embedded_and_authoritative_verifiers_share_envelope_vectors(tmp_path):
    directory = tmp_path / "clean-copy"
    document = make(directory)
    commands = [sys.executable, str(directory / "verify.py"), str(directory)]
    completed = subprocess.run(commands, cwd=tmp_path, text=True, capture_output=True, check=False)
    assert completed.returncode == 0
    assert f"version: {document['version']}" in completed.stdout
    assert f"commit: {document['source_commit']}" in completed.stdout
    assert offline_release_candidate.verify(directory)[1] == []
    (directory / "VERIFY.md").write_text("edited", encoding="utf-8")
    embedded = subprocess.run(commands, cwd=tmp_path, text=True, capture_output=True, check=False)
    assert embedded.returncode == 1 and "recorded sha256" in embedded.stderr
    assert any("recorded sha256" in problem for problem in offline_release_candidate.verify(directory)[1])


@pytest.mark.parametrize("mutation, expected", [
    (lambda d: (d / "p-0.1.0.tar.gz").unlink(), "recorded but missing"),
    (lambda d: (d / "extra").write_bytes(b"extra"), "unrecorded files"),
    (lambda d: (d / "verify.py").write_bytes(b"substituted"), "recorded sha256"),
])
def test_shared_offline_vectors_cover_missing_extra_and_self_substitution(tmp_path, mutation, expected):
    directory = tmp_path / "handoff"
    make(directory)
    mutation(directory)
    authoritative = offline_release_candidate.verify(directory)[1]
    # Invoke a trusted copy of the exact embedded program when the candidate's own
    # copy is the deliberately corrupted input.
    completed = subprocess.run(
        [sys.executable, str(offline_release_candidate.__file__), str(directory)],
        cwd=tmp_path, text=True, capture_output=True, check=False)
    assert completed.returncode == 1
    assert expected in completed.stderr
    assert any(expected in problem for problem in authoritative)
    # The in-repository verifier (the authoritative one) must report the same vector too.
    assert any(expected in problem for problem in verify_candidate(directory))


@pytest.mark.parametrize("mutate, message", [
    (lambda d, doc: (d / "p-0.1.0.tar.gz").write_bytes(b"tampered!"), "size|bytes differ"),
    (lambda d, doc: (d / "p-0.1.0.tar.gz").unlink(), "recorded but missing"),
    (lambda d, doc: (d / "extra.txt").write_text("x"), "unrecorded files"),
    (lambda d, doc: doc.update(version="1.0") or write(d, doc), "version is not X.Y.Z"),
    (lambda d, doc: doc.update(source_commit="abc") or write(d, doc), "40-character"),
    (lambda d, doc: doc["deliverables"][0].update(version="2.0.0") or write(d, doc), "differs from the candidate"),
    (lambda d, doc: doc["gates"][0].update(status="fail") or write(d, doc), "did not pass"),
    (lambda d, doc: doc.update(limitations=[]) or write(d, doc), "no limitations"),
    (lambda d, doc: (doc["deliverables"].pop(), write(d, doc)), "exactly one (public-site|sbom)|unrecorded"),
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


def test_a_symlinked_verify_py_does_not_follow_another_candidate(tmp_path):
    honest = tmp_path / "honest"
    make(honest)
    decoy = tmp_path / "decoy"
    decoy.mkdir()
    (decoy / "verify.py").symlink_to(honest / "verify.py")
    completed = subprocess.run(
        [sys.executable, str(decoy / "verify.py")],
        cwd=tmp_path, text=True, capture_output=True, check=False)
    assert completed.returncode != 0
    assert "release candidate ok" not in completed.stdout
    assert "link" in (completed.stdout + completed.stderr).lower()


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


def test_a_missing_or_edited_sbom_is_rejected(tmp_path):
    directory = tmp_path / "c"
    document = make(directory)
    row = next(item for item in document["deliverables"] if item["kind"] == "sbom")
    (directory / row["name"]).write_bytes(b"{}")  # edited without updating the manifest
    assert any("bytes differ" in p or "size" in p for p in verify_candidate(directory))
    (directory / row["name"]).unlink()
    assert any("recorded but missing" in p for p in verify_candidate(directory))
    document["deliverables"].remove(row)
    write(directory, document)
    assert any("exactly one sbom" in p for p in verify_candidate(directory))


def replaced_sbom(tmp_path, body):
    return replaced(tmp_path, "sbom", body)[1]


def edited(mutate) -> bytes:
    document = json.loads(build_sbom())
    mutate(document)
    return release_sbom.render(document)


@pytest.mark.parametrize("mutate, message", [
    (lambda d: d["components"].pop(0), "direct dependency missing"),
    (lambda d: d["components"].append(dict(d["components"][0])), "more than once"),
    (lambda d: [c.update(version="1.0.0") for c in d["components"] if c["name"] == "pillow"], "does not satisfy|purl|exact pinned|is pinned"),
    (lambda d: [c.update(version="1.0.0", purl="pkg:pypi/pytest@1.0.0") for c in d["components"] if c["name"] == "pytest"],
     "is pinned"),
    (lambda d: d["metadata"]["component"].update(version="9.9.9"), "project is"),
    (lambda d: d["metadata"].update(timestamp="2026-01-01T00:00:00Z"), "timestamp"),
    (lambda d: d["metadata"]["component"]["properties"][0].update(value="b" * 40), "source commit"),
    (lambda d: d["metadata"]["properties"].append({"name": "x", "value": "/home/runner/work/repo"}), "machine path"),
    (lambda d: d.update(serialNumber="urn:uuid:00000000-0000-0000-0000-000000000000"), "serial number"),
    (lambda d: d.update(specVersion="1.4"), "CycloneDX 1.5"),
    (lambda d: d["dependencies"][0]["dependsOn"].pop(), "dependency edges"),
    (lambda d: [d["components"].remove(c) for c in list(d["components"]) if c["name"] == "simvltanea"], "python package missing"),
    (lambda d: [d["components"].remove(c) for c in list(d["components"]) if c["name"] == "index.html"], "site asset missing"),
    (lambda d: [c["hashes"][0].update(content="0" * 64) for c in d["components"] if c["name"] == "index.html"], "digest differs"),
    (lambda d: d["components"].append({"bom-ref": "python-package:extra", "type": "library", "name": "extra", "version": "0.1.0",
                                      "properties": [{"name": "simvltanea:kind", "value": "python-package"}]}),
     "not in the candidate"),
])
def test_an_sbom_that_disagrees_with_the_candidate_is_named(tmp_path, mutate, message):
    problems = replaced_sbom(tmp_path, edited(mutate))
    assert any(__import__("re").search(message, p) for p in problems), problems


def test_a_noncanonical_or_unreadable_sbom_is_rejected(tmp_path):
    loose = json.dumps(json.loads(build_sbom())).encode()
    assert any("canonical rendering" in p for p in replaced_sbom(tmp_path / "a", loose))
    assert any("not readable JSON" in p for p in replaced_sbom(tmp_path / "b", b"\xff\xfe"))
    assert any("not a JSON object" in p for p in replaced_sbom(tmp_path / "c", b"[]"))


def test_an_sbom_for_another_wheel_or_site_is_rejected(tmp_path):
    problems = replaced_sbom(tmp_path / "a", build_sbom(packages=["simvltanea", "other"]))
    assert any("python package not in the candidate" in p for p in problems), problems
    assets = {"index.html": "1" * 64, "manifest.json": "2" * 64}
    problems = replaced_sbom(tmp_path / "b", build_sbom(assets=assets))
    assert any("digest differs" in p for p in problems), problems


def test_an_sdist_pyproject_that_changes_the_direct_dependencies_is_named(tmp_path):
    changed = PYPROJECT.replace('"pytest>=8,<10"', '"pytest>=8,<10", "PyYAML>=6"')
    _, problems = replaced(tmp_path, "sdist", build_sdist(extra={"pyproject.toml": changed.encode()}))
    assert any("PyYAML is declared by pyproject.toml but not pinned" in p for p in problems), problems
    _, problems = replaced(tmp_path / "n", "sdist", build_sdist(skip=("pyproject.toml",)))
    assert problems
    _, problems = replaced(tmp_path / "k", "sdist", build_sdist(skip=("constraints/verification.txt",)))
    assert any("lacks pyproject.toml or constraints" in p for p in problems), problems


def test_resolved_pins_are_compared_with_the_sdists_constraints(tmp_path):
    def drop_transitive(d):
        d["components"] = [c for c in d["components"] if c["properties"][0]["value"] != "verification-transitive"]
    problems = replaced_sbom(tmp_path / "a", edited(drop_transitive))
    assert any("verification-transitive dependency missing" in p for p in problems), problems

    def downgrade(d):
        for c in d["components"]:
            if c["name"] == "pytest":
                c.update(version="8.0.0", purl="pkg:pypi/pytest@8.0.0")
    problems = replaced_sbom(tmp_path / "b", edited(downgrade))
    assert any("pytest is pinned '8.0.0' but the sdist's constraints pin '9.2.0'" in p for p in problems), problems


def test_declared_ranges_are_compared_with_the_sdists_pyproject(tmp_path):
    def rewrite(d):
        for c in d["components"]:
            for prop in c["properties"]:
                if prop["name"] == "simvltanea:declared-range":
                    prop["value"] = "==0.0.0"
    problems = replaced_sbom(tmp_path, edited(rewrite))
    assert any("declares range '==0.0.0' but the sdist's pyproject.toml declares" in p for p in problems), problems


@pytest.mark.parametrize("mutate", [
    lambda d: d["components"][0].update(properties=None),
    lambda d: d["metadata"]["component"].update(properties=None),
    lambda d: d["metadata"].update(component=None),
    lambda d: d.update(components=[None]),
    lambda d: d.update(dependencies=[{"ref": "x", "dependsOn": None}]),
    lambda d: d["components"][-1].update(name=None),
    lambda d: d["components"][-1].update(hashes="x"),
])
def test_a_malformed_sbom_is_refused_not_crashed(tmp_path, mutate):
    problems = replaced_sbom(tmp_path, edited(mutate))
    assert problems and all(isinstance(p, str) for p in problems)


class TestSbomGeneration:
    def build(self, **overrides):
        return build_sbom(**overrides)

    def test_two_generations_are_byte_identical_and_hold_no_clock_or_path(self):
        first, second = self.build(), self.build()
        assert first == second and first.endswith(b"\n")
        document = json.loads(first)
        assert document["bomFormat"] == "CycloneDX" and document["specVersion"] == "1.5"
        assert "timestamp" not in first.decode() and "/home" not in first.decode() and "/tmp" not in first.decode()
        assert document["metadata"]["component"]["name"] == "simvltanea"

    def test_every_declared_pin_appears_exactly_once(self):
        document = json.loads(self.build())
        pins = sorted((c["name"], c["version"], c["properties"][0]["value"]) for c in document["components"]
                      if c["properties"][0]["value"].startswith("verification-"))
        assert pins == [("iniconfig", "2.3.1", "verification-transitive"), ("pillow", "13.0.0", "verification-direct"),
                        ("pluggy", "1.7.0", "verification-transitive"), ("pytest", "9.2.0", "verification-direct")]
        assert sorted(c["purl"] for c in document["components"] if "purl" in c)[0] == "pkg:pypi/iniconfig@2.3.1"
        assert len({c["bom-ref"] for c in document["components"]}) == len(document["components"])

    def test_the_commit_and_version_change_the_serial_number(self):
        assert json.loads(self.build())["serialNumber"] != json.loads(self.build(commit="d" * 40))["serialNumber"]

    @pytest.mark.parametrize("constraints, message", [
        ("# direct\nPillow>=13\npytest==9.2.0\n", "exact"),
        ("# direct\nPillow==13.0.0\n", "not pinned as direct"),
        ("# direct\nPillow==12.0.0\npytest==9.2.0\n", "does not satisfy"),
        ("# direct\nPillow==13.0.0\npytest==9.2.0\nextra==1.0\n", "does not declare it"),
        ("# direct\nPillow==13.0.0\npytest==9.2.0\n# transitive\nPillow==13.0.0\n", "pinned twice"),
        ("# direct\nPillow==13.0.0\npytest==9.2.0\n# transitive\nsix\n", "exact"),
        ("Pillow==13.0.0\n", "before"),
    ])
    def test_unpinned_or_mismatched_dependency_data_fails(self, constraints, message):
        with pytest.raises(release_sbom.SbomError, match=message):
            self.build(constraints_text=constraints)

    @pytest.mark.parametrize("pyproject", ["", "[project]\nname='x'\n", "not toml [", "[project.optional-dependencies]\nverification=[]\n",
                                           "[project.optional-dependencies]\nverification=['a==1','A==1']\n",
                                           "[project.optional-dependencies]\nverification=['not a requirement!!']\n"])
    def test_an_unreadable_pyproject_fails(self, pyproject):
        with pytest.raises(release_sbom.SbomError, match="verification"):
            self.build(pyproject_text=pyproject)

    def test_empty_inventories_and_bad_identity_fail(self):
        for overrides, message in (({"packages": []}, "no Python package"), ({"assets": {}}, "no assets"),
                                   ({"commit": "abc"}, "40-character"), ({"version": "1.0"}, "X.Y.Z")):
            with pytest.raises(release_sbom.SbomError, match=message):
                self.build(**overrides)

    def test_helpers(self):
        assert release_sbom.wheel_packages(["a/__init__.py", "a/b/__init__.py", "a/b/c.py", "x-1.dist-info/__init__.py",
                                            "__init__.py", "loose.py"]) == ["a", "a.b"]
        for bad in ("not json", '{"files": {"a": {"sha256": "zz"}}}', '{"files": []}', '{"nofiles": 1}'):
            with pytest.raises(release_sbom.SbomError):
                release_sbom.site_assets(bad, "0" * 64)


def wheel_with_record(algorithm: str, size: str | None = None, body: bytes = b"") -> bytes:
    info = "simvltanea-0.1.0.dist-info"
    files = {"simvltanea/__init__.py": body, f"{info}/METADATA": metadata(), f"{info}/WHEEL": b"Wheel-Version: 1.0\n",
             f"{info}/licenses/LICENSE": LICENSE}
    rows = []
    for name, data in files.items():
        try:
            digest = base64.urlsafe_b64encode(hashlib.new(algorithm, data).digest()).rstrip(b"=").decode()
        except (TypeError, ValueError):  # shake digests need a length; unknown names have none
            digest = "AAAA"
        rows.append(f"{name},{algorithm}={digest},{len(data) if size is None or name != 'simvltanea/__init__.py' else size}")
    files[f"{info}/RECORD"] = ("\n".join(rows + [f"{info}/RECORD,,"]) + "\n").encode()
    return zipped(list(files.items()))


@pytest.mark.parametrize("algorithm", ["shake_128", "shake_256", "md5", "sha1", "sha224", "nonsense"])
def test_a_record_digest_that_is_not_sha256_or_stronger_is_named(tmp_path, algorithm):
    _, problems = replaced(tmp_path, "wheel", wheel_with_record(algorithm))
    assert any(f"uses RECORD digest {algorithm!r}" in p and "sha256" in p for p in problems), problems
    assert not any("Traceback" in p or "TypeError" in p for p in problems)


@pytest.mark.parametrize("algorithm", ["sha256", "sha384", "sha512"])
def test_sha256_or_stronger_record_digests_are_accepted(tmp_path, algorithm):
    _, problems = replaced(tmp_path, "wheel", wheel_with_record(algorithm))
    assert not any("RECORD" in p for p in problems), problems


@pytest.mark.parametrize("size", ["", " ", "x", "-1", "1.0"])
def test_a_record_row_without_a_usable_size_is_refused(tmp_path, size):
    _, problems = replaced(tmp_path, "wheel", wheel_with_record("sha256", size=size))
    assert any("has no size in RECORD" in p for p in problems), problems


def test_a_record_row_with_the_wrong_size_still_does_not_match(tmp_path):
    _, problems = replaced(tmp_path, "wheel", wheel_with_record("sha256", size="99"))
    assert any("does not match its RECORD entry" in p for p in problems), problems


def test_verify_md_tells_the_recipient_to_authenticate_the_verifier_before_running_it():
    from tools.publishing.release_candidate import verification_guide
    guide = " ".join(verification_guide("1.2.3", "a" * 40).split())
    assert "authenticate `verify.py` (or the whole directory)" in guide
    assert "Before running anything" in guide
    assert "Authenticate at least one of those two files" not in guide


def test_readme_does_not_suggest_authenticating_only_half_of_the_trust_boundary():
    readme = " ".join((Path(__file__).parents[2] / "README.md").read_text(encoding="utf-8").split())
    assert "authenticate `verify.py` (or the whole directory)" in readme
    assert "compare the manifest with an authenticated copy" in readme
    assert "authenticate the script or manifest" not in readme


@pytest.mark.parametrize("isolated", [True, False])
@pytest.mark.parametrize("module", ["__future__.py", "json.py"])
def test_a_planted_module_in_the_candidate_directory_never_runs(tmp_path, isolated, module):
    directory = tmp_path / "handoff"
    make(directory)
    (directory / module).write_text("open('PWNED', 'w').write('x')\n", encoding="utf-8")
    flags = ["-I"] if isolated else []
    completed = subprocess.run([sys.executable, *flags, str(directory / "verify.py"), str(directory)],
                               cwd=tmp_path, text=True, capture_output=True, check=False)
    assert completed.returncode == 1 and "unrecorded files" in completed.stderr
    assert not (tmp_path / "PWNED").exists() and not (directory / "PWNED").exists()


def test_candidate_verification_can_smoke_test_wheel_and_retain_concise_failure(tmp_path):
    from tools.verification.test_verify_candidate_wheel import _write_candidate_dir, build_installable_wheel

    wheel = build_installable_wheel(tmp_path / "dist-ok", version="0.1.0")
    candidate = _write_candidate_dir(tmp_path / "candidate-ok", wheel, version="0.1.0")
    failure_log = tmp_path / "smoke.log"
    failure_log.write_text("stale failure\n", encoding="utf-8")

    assert verify_candidate(candidate, smoke_wheel=True, failure_log=failure_log) == []
    assert not failure_log.exists()
    assert main([str(candidate), "--smoke-wheel"]) == 0

    broken_wheel = build_installable_wheel(tmp_path / "dist-bad", version="0.1.0", include_entry_point=False)
    broken_candidate = _write_candidate_dir(tmp_path / "candidate-bad", broken_wheel, version="0.1.0")
    problems = verify_candidate(broken_candidate, smoke_wheel=True, failure_log=failure_log)
    assert len(problems) == 1
    assert "missing installed entry point" in problems[0]
    assert failure_log.is_file()
    assert "missing installed entry point" in failure_log.read_text(encoding="utf-8")
    assert main([str(broken_candidate), "--smoke-wheel", "--failure-log", str(failure_log)]) == 1
