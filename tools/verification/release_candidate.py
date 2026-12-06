#!/usr/bin/env python3
"""Verify a release-candidate directory against its own machine-readable manifest.

``python3 -m tools.verification.release_candidate CANDIDATE_DIR``

The directory must hold exactly the deliverables named in ``release-candidate.json`` (wheel, sdist,
public site and the CycloneDX SBOM) and the manifest itself: no extra, missing, linked or private files. Every deliverable's bytes must match its recorded
SHA-256 and size, and every record must carry the same version and 40-character source commit. Every
recorded gate must have passed, and the SBOM must list exactly the wheel's packages, the site's files and the
sdist's declared verification dependencies, pinned (see ``tools.verification.release_sbom``). The check reads files only; it never networks, builds or publishes.
"""
from __future__ import annotations

import argparse
import base64
import csv
import hashlib
import json
import re
import stat
import sys
import tarfile
import tempfile
import zipfile
from email.parser import BytesParser
from pathlib import Path, PurePosixPath

from tools.paths import REPO_ROOT  # first project import: it makes src/ available
from tools.verification import release_sbom
from tools.verification.verify_distribution_metadata import MetadataError, read_sdist, read_wheel, verify as verify_metadata
from tools.verification.verify_installed_wheel import inspect_sdist
from tools.verification.verify_privacy import check as check_privacy
from tools.verification.verify_site_budget import check as check_site_budget, config_path, load_config
from tools.verification.verify_site_manifest import verify_site_manifest

SCHEMA = "simvltanea.release-candidate/1"
MANIFEST_NAME = "release-candidate.json"
KINDS = ("wheel", "sdist", "public-site", "sbom")
HEX = re.compile(r"[0-9a-f]{64}")
COMMIT = re.compile(r"[0-9a-f]{40}")
VERSION = re.compile(r"\d+\.\d+\.\d+")
# Path segments and name prefixes that are never part of a public deliverable.
FORBIDDEN_SEGMENTS = frozenset({".git", ".github", "var", "__pycache__", "node_modules"})
FORBIDDEN_PREFIXES = (".env",)
# The wheel specification allows sha256 or stronger in RECORD; md5 and sha1 are forbidden, and the
# variable-length shake digests cannot be compared without a length.
RECORD_ALGORITHMS = ("sha256", "sha384", "sha512")


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def forbidden_name(name: str) -> str | None:
    for part in PurePosixPath(name).parts:
        if part in FORBIDDEN_SEGMENTS or part.startswith(FORBIDDEN_PREFIXES):
            return f"{name} is not a public deliverable ({part!r})"
    return None


def _files(root: Path) -> tuple[set[str], list[str]]:
    names: set[str] = set()
    problems: list[str] = []
    for path in sorted(root.rglob("*")):
        relative = path.relative_to(root).as_posix()
        if path.is_symlink():
            problems.append(f"{relative} is a link")
        elif path.is_file():
            names.add(relative)
    return names, problems


def _archive_name(name: str) -> str | None:
    """Return why an archive member name is unsafe, or ``None``."""
    if not name or "\0" in name or "\\" in name:
        return "has an empty, NUL-containing or backslash-separated name"
    path = PurePosixPath(name)
    if path.is_absolute() or any(part in ("", ".", "..") for part in path.parts):
        return "is absolute or contains traversal"
    return None


def _extract_zip(archive_path: Path, destination: Path, label: str) -> list[str]:
    problems: list[str] = []
    seen: set[str] = set()
    try:
        with zipfile.ZipFile(archive_path) as archive:
            for member in archive.infolist():
                name = member.filename.rstrip("/")
                reason = _archive_name(name)
                if reason:
                    problems.append(f"{label}: member {member.filename!r} {reason}")
                    continue
                if name in seen:
                    problems.append(f"{label}: duplicate member name {name!r}")
                    continue
                seen.add(name)
                mode = member.external_attr >> 16
                kind = stat.S_IFMT(mode)
                is_directory = member.is_dir()
                if kind == stat.S_IFLNK:
                    problems.append(f"{label}: member {name!r} is a link")
                    continue
                if kind not in (0, stat.S_IFREG, stat.S_IFDIR) or (is_directory and kind == stat.S_IFREG):
                    problems.append(f"{label}: member {name!r} is not a regular file or directory")
                    continue
                target = destination.joinpath(*PurePosixPath(name).parts)
                if is_directory:
                    target.mkdir(parents=True, exist_ok=True)
                else:
                    target.parent.mkdir(parents=True, exist_ok=True)
                    with archive.open(member) as source, target.open("xb") as output:
                        while chunk := source.read(1024 * 1024):
                            output.write(chunk)
    except FileExistsError:
        problems.append(f"{label}: a member conflicts with another member's path (file versus directory)")
    except (OSError, EOFError, zipfile.BadZipFile, RuntimeError) as error:
        problems.append(f"{label}: not a readable zip archive ({type(error).__name__})")
    return problems


def _extract_sdist(archive_path: Path, destination: Path) -> list[str]:
    problems: list[str] = []
    seen: set[str] = set()
    try:
        with tarfile.open(archive_path, "r:gz") as archive:
            for member in archive.getmembers():
                name = member.name.rstrip("/")
                reason = _archive_name(name)
                if reason:
                    problems.append(f"sdist: member {member.name!r} {reason}")
                    continue
                if name in seen:
                    problems.append(f"sdist: duplicate member name {name!r}")
                    continue
                seen.add(name)
                if not (member.isfile() or member.isdir()):
                    problems.append(f"sdist: member {name!r} is a link or non-regular entry")
                    continue
                target = destination.joinpath(*PurePosixPath(name).parts)
                if member.isdir():
                    target.mkdir(parents=True, exist_ok=True)
                else:
                    target.parent.mkdir(parents=True, exist_ok=True)
                    source = archive.extractfile(member)
                    if source is None:
                        problems.append(f"sdist: cannot read member {name!r}")
                        continue
                    with source, target.open("xb") as output:
                        while chunk := source.read(1024 * 1024):
                            output.write(chunk)
    except FileExistsError:
        problems.append("sdist: a member conflicts with another member's path (file versus directory)")
    except (OSError, EOFError, tarfile.TarError) as error:
        problems.append(f"sdist: not a readable .tar.gz archive ({type(error).__name__})")
    return problems


def _metadata_version(root: Path, pattern: str | None, filename: str, label: str) -> tuple[str | None, list[str]]:
    matches = [root] if pattern is None else list(root.glob(pattern))
    if len(matches) != 1:
        return None, [f"{label}: expected exactly one {pattern or 'package root'}, found {len(matches)}"]
    path = matches[0] / filename
    if not path.is_file():
        return None, [f"{label}: missing {path.relative_to(root).as_posix()}"]
    try:
        version = BytesParser().parsebytes(path.read_bytes()).get("Version")
    except OSError as error:
        return None, [f"{label}: cannot read package metadata ({type(error).__name__})"]
    return version, ([] if version else [f"{label}: package metadata has no Version"])


def _wheel_contents(root: Path, dist_info: Path) -> list[str]:
    """Every installed file must be listed in RECORD with its recorded digest and size."""
    problems: list[str] = []
    record = dist_info / "RECORD"
    try:
        rows = list(csv.reader(record.read_text(encoding="utf-8").splitlines())) if record.is_file() else []
    except (OSError, UnicodeDecodeError, csv.Error):
        return ["wheel: RECORD is not readable"]
    listed = {row[0]: row for row in rows if row}
    files = {path.relative_to(root).as_posix() for path in root.rglob("*") if path.is_file()}
    package_files = [name for name in files if not name.startswith(dist_info.name + "/")]
    if not package_files:
        problems.append("wheel: contains no installed package files, only dist-info")
    for name in sorted(files):
        if name == f"{dist_info.name}/RECORD":
            continue
        row = listed.get(name)
        if row is None or len(row) < 3 or not row[1]:
            problems.append(f"wheel: {name} is not listed with a digest in RECORD")
            continue
        algorithm, _, expected = row[1].partition("=")
        if algorithm not in RECORD_ALGORITHMS:
            problems.append(f"wheel: {name} uses RECORD digest {algorithm!r}; only {', '.join(RECORD_ALGORITHMS)} are allowed")
            continue
        if not row[2].isascii() or not row[2].isdigit():
            problems.append(f"wheel: {name} has no size in RECORD")
            continue
        data = (root / name).read_bytes()
        actual = base64.urlsafe_b64encode(hashlib.new(algorithm, data).digest()).rstrip(b"=").decode()
        if actual != expected or row[2] != str(len(data)):
            problems.append(f"wheel: {name} does not match its RECORD entry")
    for name in sorted(set(listed) - files - {f"{dist_info.name}/RECORD"}):
        problems.append(f"wheel: RECORD lists {name} but the wheel does not contain it")
    return problems


def _verify_sbom(path: Path, version: str, commit: str, wheel_root: Path, site_manifest: Path,
                 sdist_root: Path | None) -> list[str]:
    try:
        names = [p.relative_to(wheel_root).as_posix() for p in wheel_root.rglob("*") if p.is_file()]
        text = site_manifest.read_text(encoding="utf-8")
        assets = release_sbom.site_assets(text, sha256_file(site_manifest))
        def sdist_text(name: str) -> str | None:
            found = sdist_root / name if sdist_root else None
            return found.read_text(encoding="utf-8") if found and found.is_file() else None
        return release_sbom.verify_sbom(path.read_bytes(), version=version, commit=commit,
                                        packages=release_sbom.wheel_packages(names), assets=assets,
                                        sdist_pyproject_text=sdist_text("pyproject.toml"),
                                        sdist_constraints_text=sdist_text("constraints/verification.txt"))
    except (OSError, UnicodeDecodeError, release_sbom.SbomError) as error:
        return [f"sbom: cannot be checked against the candidate ({error})"]


def _deep_verify(paths: dict[str, Path], version: str, commit: str) -> list[str]:
    problems: list[str] = []
    with tempfile.TemporaryDirectory(prefix="release-candidate-inspect-") as temporary:
        scratch = Path(temporary)
        wheel_root, sdist_root, site_root = scratch / "wheel", scratch / "sdist", scratch / "site"
        wheel_root.mkdir(); sdist_root.mkdir(); site_root.mkdir()
        problems += _extract_zip(paths["wheel"], wheel_root, "wheel")
        problems += _extract_sdist(paths["sdist"], sdist_root)
        problems += _extract_zip(paths["public-site"], site_root, "public-site")
        if problems:
            return problems
        wheel_version, errors = _metadata_version(wheel_root, "*.dist-info", "METADATA", "wheel")
        problems += errors
        dist_info = list(wheel_root.glob("*.dist-info"))
        if len(dist_info) == 1:
            for required in ("WHEEL", "RECORD"):
                if not (dist_info[0] / required).is_file():
                    problems.append(f"wheel: missing {dist_info[0].name}/{required}")
            problems += _wheel_contents(wheel_root, dist_info[0])
        try:
            verify_metadata(read_wheel(paths["wheel"]), read_sdist(paths["sdist"]))
        except (MetadataError, OSError, KeyError, EOFError, zipfile.BadZipFile, tarfile.TarError) as error:
            problems.append(f"distribution metadata: {error}")
        roots = [path for path in sdist_root.iterdir() if path.is_dir()]
        if len(roots) != 1:
            problems.append(f"sdist: expected exactly one top-level directory, found {len(roots)}")
            sdist_version = None
        else:
            sdist_version, errors = _metadata_version(roots[0], None, "PKG-INFO", "sdist")
            problems += errors
        try:
            inspect_sdist(paths["sdist"])
        except ValueError as error:
            problems.append(f"sdist consumer check: {error}")
        for label, found in (("wheel", wheel_version), ("sdist", sdist_version)):
            if found and found != version:
                problems.append(f"{label}: package version {found!r} differs from candidate version {version!r}")
        problems += [f"public-site: {error}" for error in verify_site_manifest(site_root)]
        try:
            site_commit = json.loads((site_root / "manifest.json").read_text(encoding="utf-8")).get("commit")
            if site_commit != commit:
                problems.append(f"public-site: manifest commit {site_commit!r} differs from candidate commit {commit!r}")
        except (OSError, ValueError, AttributeError):
            pass  # verify_site_manifest already supplies the specific readability error
        site_manifest = site_root / "manifest.json"
        if site_manifest.is_file() and not any(p.startswith("public-site:") for p in problems):
            problems += _verify_sbom(paths["sbom"], version, commit, wheel_root, site_manifest,
                                     roots[0] if len(roots) == 1 else None)
        problems += [f"public-site privacy: {error}" for error in check_privacy(REPO_ROOT, [], (site_root,))]
        try:
            _, budget = check_site_budget(site_root, load_config(config_path()))
            problems += [f"public-site budget: {error}" for error in budget]
        except (OSError, ValueError, KeyError) as error:
            problems.append(f"public-site budget: cannot run check ({error})")
    return problems


def verify_candidate(directory: Path) -> list[str]:
    """One reason per way ``directory`` is not a consistent release candidate, or ``[]``."""
    directory = Path(directory)
    if directory.is_symlink() or not directory.is_dir():
        return [f"{directory}: not a candidate directory"]
    try:
        document = json.loads((directory / MANIFEST_NAME).read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        return [f"{MANIFEST_NAME}: cannot read the manifest ({type(error).__name__})"]
    if not isinstance(document, dict) or document.get("schema") != SCHEMA:
        return [f"{MANIFEST_NAME}: schema is not {SCHEMA}"]
    problems: list[str] = []
    version, commit = document.get("version"), document.get("source_commit")
    if not isinstance(version, str) or not VERSION.fullmatch(version):
        problems.append("version is not X.Y.Z")
    if not isinstance(commit, str) or not COMMIT.fullmatch(commit):
        problems.append("source_commit is not a 40-character commit")
    deliverables = document.get("deliverables")
    if not isinstance(deliverables, list) or not deliverables:
        return problems + ["no deliverables are recorded"]
    seen: set[str] = set()
    kinds: list[str] = []
    paths: dict[str, Path] = {}
    for row in deliverables:
        if not isinstance(row, dict):
            problems.append("a deliverable record is not an object")
            continue
        name = row.get("name")
        if not isinstance(name, str) or not name or name in seen or name == MANIFEST_NAME:
            problems.append(f"deliverable name {name!r} is missing, repeated or reserved")
            continue
        seen.add(name)
        kinds.append(str(row.get("kind")))
        if "/" in name or "\\" in name or name in (".", "..") or "\0" in name:
            problems.append(f"deliverable name {name!r} is not a plain file name inside the candidate")
            continue
        reason = forbidden_name(name)
        if reason:
            problems.append(reason)
        if row.get("kind") not in KINDS:
            problems.append(f"{name}: unknown kind {row.get('kind')!r}")
        if row.get("version") != version or row.get("source_commit") != commit:
            problems.append(f"{name}: version or source commit differs from the candidate's")
        if not isinstance(row.get("sha256"), str) or not HEX.fullmatch(row["sha256"]):
            problems.append(f"{name}: sha256 is not a 64-character digest")
        path = directory / name
        if path.is_symlink() or not path.is_file():
            problems.append(f"{name}: recorded but missing")
            continue
        if row.get("kind") in KINDS:
            paths[row["kind"]] = path
        if path.stat().st_size != row.get("bytes"):
            problems.append(f"{name}: size {path.stat().st_size} differs from the recorded {row.get('bytes')}")
        if sha256_file(path) != row.get("sha256"):
            problems.append(f"{name}: bytes differ from the recorded sha256")
    for kind in KINDS:
        if kinds.count(kind) != 1:
            problems.append(f"expected exactly one {kind} deliverable, found {kinds.count(kind)}")
    present, link_problems = _files(directory)
    problems.extend(link_problems)
    extra = sorted(present - seen - {MANIFEST_NAME})
    if extra:
        problems.append("unrecorded files: " + ", ".join(extra[:5]))
    gates = document.get("gates")
    if not isinstance(gates, list) or not gates:
        problems.append("no gates are recorded")
    else:
        for gate in gates:
            if not isinstance(gate, dict) or gate.get("status") != "pass" or not gate.get("command"):
                problems.append(f"gate {gate.get('name') if isinstance(gate, dict) else gate!r} did not pass")
    if not document.get("limitations"):
        problems.append("the receipt records no limitations")
    if not problems and isinstance(version, str):
        problems.extend(_deep_verify(paths, version, commit))
    return problems


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("candidate", type=Path)
    args = parser.parse_args(argv)
    problems = verify_candidate(args.candidate)
    for problem in problems:
        print(f"release candidate: {problem}", file=sys.stderr)
    if not problems:
        print(f"release candidate ok: {args.candidate}")
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
