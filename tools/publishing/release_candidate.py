#!/usr/bin/env python3
"""Build one release candidate: wheel, sdist, staged public site and a machine-readable manifest.

``python3 -m tools.publishing.release_candidate [--library DIR] [--output-dir DIR]``

The command exports the committed tree, builds the wheel and sdist from it (fixed ``SOURCE_DATE_EPOCH``),
stages the public site, runs the existing version, changelog, privacy, site-manifest, static-budget and
rendered-budget checks, zips the site, writes a deterministic CycloneDX SBOM (see ``tools.verification.release_sbom``), and writes ``release-candidate.json`` with the SHA-256, byte size,
version and source commit of every deliverable. Everything is assembled in a hidden sibling directory and
renamed into place only when every child step passed and the result verifies, so a failed step leaves no
candidate (its output goes to ``failures/``). It refuses a dirty tree, a commit that moved during the
run, an existing candidate for this version and commit, and a leftover partial directory.

It never uploads, tags, signs or deploys, and it decides nothing for the owner. The manifest carries no
clock, host or absolute path: the same tree and library give the same wheel and sdist (see
``tools.verification.reproducible_release``) and the same site bytes, hence the same manifest.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path
from typing import Callable, Sequence

from tools.paths import PACKAGES_DIR, REPO_ROOT, require_in_var  # first: it puts src/ on sys.path
from tools.publishing.deterministic_sdist import BUILD_EPOCH, stamp_sdist
from tools.publishing.package_deployment import (DeploymentPackageError, build_archive, forbidden_name,
                                                 git_state, project_version, sha256_file)
from tools.verification import release_sbom
from tools.verification import offline_release_candidate
from tools.verification.release_candidate import MANIFEST_NAME, SCHEMA, verify_candidate
from tools.verification.reproducible_release import _export
from tools.verification.verify_site_manifest import MANIFEST_FILE

DEFAULT_OUTPUT_DIR = PACKAGES_DIR / "release-candidates"
STEP_TIMEOUT = 1800
# What the receipt says it does not prove. Recorded verbatim in every manifest.
LIMITATIONS = (
    "Nothing is uploaded, tagged, signed or deployed; the owner decides whether to release.",
    "Owner-only device and physical-Mac checks (WebKit playback, the Mac app) are not run here.",
    "Live-site checks need a deployed URL and are not part of a candidate.",
    "The SBOM is an inventory only: no vulnerability or license claim, no network lookup, and the "
    "interpreter, build tools and operating system are not listed.",
    "The site is staged from the library given with --library, or the pinned public library URL; "
    "a different library gives different site bytes.",
)
DETERMINISM = (
    "No clock, host or absolute path enters this manifest. The same commit, version, build tools and "
    "library give the same bytes; a different build-tool version, Python or library can change them."
)


def verification_guide(version: str, commit: str) -> str:
    return f"""# Verify this release candidate

This directory is release candidate **{version}** from commit `{commit}`.

From any working directory, using Python 3.12 or newer, run:

```text
python3 -I /path/to/this/candidate/verify.py /path/to/this/candidate
```

The `-I` flag matters: without it Python imports modules from the script's own directory first, so a file such as `json.py` added to the candidate would run before any check. With no argument, `verify.py` checks the directory containing itself. It uses only
the Python standard library, performs no network access, and neither executes nor
extracts any deliverable. It validates the manifest schema, exact directory file
set, byte sizes, and SHA-256 digests, then prints the version, commit, limitations,
and result.

## Trust boundary

The manifest records `verify.py` and this file, so an intact verifier detects an
edited, missing, extra, or substituted file, including substitution of the verifier
itself. But you *run* `verify.py`, so a substituted script can print "release
candidate ok" whatever the manifest says, and a party who can replace both
`verify.py` and `release-candidate.json` can make them agree about altered bytes.
Before running anything, authenticate `verify.py` (or the whole directory) through
a trusted channel, for example by comparing its SHA-256 with a digest you received
separately. Then compare `release-candidate.json` against an authenticated copy;
authenticating only the manifest does not protect you from a substituted verifier,
and authenticating only the verifier does not protect you from a rewritten manifest.
This check provides integrity, not identity
or signing, and makes no upload, signing, deployment, vulnerability, or release
decision.
"""


class CandidateError(Exception):
    """No release candidate was written."""


Runner = Callable[[Sequence[str], Path, dict], "subprocess.CompletedProcess[str]"]


def run_child(command: Sequence[str], cwd: Path, env: dict) -> "subprocess.CompletedProcess[str]":
    return subprocess.run(list(command), cwd=cwd, env=env, text=True, stdout=subprocess.PIPE,
                          stderr=subprocess.STDOUT, timeout=STEP_TIMEOUT)


def child_env(source: Path, commit: str) -> dict:
    env = os.environ.copy()
    env.update(SOURCE_DATE_EPOCH=str(BUILD_EPOCH), PYTHONHASHSEED="0", GITHUB_SHA=commit,
               PYTHONPATH=os.pathsep.join((str(source), str(source / "src"))))
    return env


def steps(library: Path | None) -> list[dict]:
    """The ordered child steps. ``{site}``, ``{dist}`` and ``{library}`` are filled in at run time.

    ``where`` is ``source`` (the exported tree: builds) or ``checkout`` (the repository: gates that read
    its history or documents). The receipt records these templates, never a path from this machine.
    """
    py = "python3"
    site_build = [py, "-m", "tools.publishing.build_studio_site", "--output", "{site}", "--commit", "{commit}"]
    if library is not None:
        site_build += ["--library", "{library}"]
    return [
        {"name": "version", "where": "checkout", "command": [py, "-m", "tools.verification.verify_version"]},
        {"name": "changelog", "where": "checkout", "command": [py, "-m", "tools.verification.verify_changelog"]},
        {"name": "build-sdist", "where": "source", "build": True,
         "command": [py, "-m", "build", "--no-isolation", "--sdist", "--outdir", "{dist}"]},
        {"name": "build-wheel", "where": "source", "build": True,
         "command": [py, "-m", "build", "--no-isolation", "--wheel", "--outdir", "{dist}"]},
        {"name": "wheel-cli-smoke", "where": "checkout",
         "command": [py, "-m", "tools.verification.verify_candidate_wheel",
                     "--dist-dir", "{dist}", "--expected-version", "{version}",
                     "--fixture", "fixtures/compositions/studio-186-minimal.simvltanea.json"]},
        {"name": "site-build", "where": "source", "command": site_build},
        {"name": "privacy", "where": "checkout",
         "command": [py, "-m", "tools.verification.verify_privacy", "--site", "{site}"]},
        {"name": "site-manifest", "where": "checkout",
         "command": [py, "-m", "tools.verification.verify_site_manifest", "{site}"]},
        {"name": "site-budget", "where": "checkout",
         "command": [py, "-m", "tools.verification.verify_site_budget", "--site-dir", "{site}"]},
        {"name": "rendered-budget", "where": "checkout",
         "command": [py, "-m", "tools.verification.verify_rendered_budget", "--site-dir", "{site}"]},
    ]


def _fill(command: Sequence[str], values: dict[str, str]) -> list[str]:
    result = []
    for token in command:
        for key, value in values.items():
            token = token.replace("{" + key + "}", value)
        result.append("python3" == token and sys.executable or token)
    return result


def candidate_name(version: str, commit: str) -> str:
    return f"release-{version}-{commit[:12]}"


def _one(directory: Path, pattern: str, label: str) -> Path:
    found = sorted(directory.glob(pattern))
    if len(found) != 1:
        raise CandidateError(f"the build must produce exactly one {label}, found {len(found)}")
    return found[0]


def _site_zip(site: Path, destination: Path) -> None:
    try:
        manifest = json.loads((site / MANIFEST_FILE).read_text(encoding="utf-8"))
        names = sorted(manifest["files"]) + [MANIFEST_FILE]
    except (OSError, ValueError, KeyError, TypeError) as error:
        raise CandidateError(f"the staged site has no readable {MANIFEST_FILE} ({type(error).__name__})") from error
    for name in names:
        reason = forbidden_name(name)
        if reason:
            raise CandidateError(reason)
        if not (site / name).is_file() or (site / name).is_symlink():
            raise CandidateError(f"{name} is listed by the site manifest but is not a regular file")
    build_archive(site, names, destination)


def sbom_name(version: str, commit: str) -> str:
    return f"simvltanea-sbom-{version}-{commit[:12]}.cdx.json"


def _write_sbom(destination: Path, source: Path, wheel: Path, site: Path, version: str, commit: str) -> None:
    """Write the CycloneDX SBOM from the exported tree's pins, the built wheel and the staged site."""
    try:
        with zipfile.ZipFile(wheel) as archive:
            packages = release_sbom.wheel_packages(archive.namelist())
        manifest = site / MANIFEST_FILE
        assets = release_sbom.site_assets(manifest.read_text(encoding="utf-8"), sha256_file(manifest))
        data = release_sbom.build_sbom(
            version=version, commit=commit, packages=packages, assets=assets,
            pyproject_text=(source / "pyproject.toml").read_text(encoding="utf-8"),
            constraints_text=(source / "constraints" / "verification.txt").read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, zipfile.BadZipFile, release_sbom.SbomError) as error:
        raise CandidateError(f"the software bill of materials cannot be made: {error}") from error
    destination.write_bytes(data)


def build_candidate(output_dir: Path = DEFAULT_OUTPUT_DIR, *, library: Path | None = None,
                    runner: Runner = run_child, state=git_state, export=_export,
                    version: str | None = None, root: Path = REPO_ROOT) -> Path:
    """Build and return the candidate directory, or raise ``CandidateError`` leaving none."""
    output_dir = require_in_var(Path(output_dir), "output")
    head, dirty = state()
    if dirty:
        raise CandidateError("the working tree is dirty: " + ", ".join(dirty[:5]))
    try:
        version = version or project_version(root)
    except DeploymentPackageError as error:
        raise CandidateError(str(error)) from error
    name = candidate_name(version, head)
    final, partial = output_dir / name, output_dir / f".{name}.partial"
    if final.exists() or final.is_symlink():
        raise CandidateError(f"{final.name} already exists; refusing to overwrite a candidate "
                             "(move it aside, or bump the version or commit)")
    if partial.exists() or partial.is_symlink():
        raise CandidateError(f"{partial.name} is left over from an interrupted run; remove it and run again")
    if library is not None:
        library = Path(library).resolve()  # children run in other directories
    if library is not None and not library.is_dir():
        raise CandidateError(f"{library}: the library directory is missing")
    output_dir.mkdir(parents=True, exist_ok=True)
    failures = output_dir / "failures"
    partial.mkdir()
    try:
        with tempfile.TemporaryDirectory(prefix="release-candidate-") as scratch_name:
            scratch = Path(scratch_name)
            source, dist, site = scratch / "source", scratch / "dist", scratch / "site"
            source.mkdir(); dist.mkdir()
            if export(root, source) != head:
                raise CandidateError("the exported tree is not the checked-out commit")
            values = {"site": str(site), "dist": str(dist), "commit": head,
                      "version": version, "library": str(library) if library else ""}
            recorded = []
            for step in steps(Path(library) if library else None):
                cwd = source if step["where"] == "source" else root
                try:
                    done = runner(_fill(step["command"], values), cwd, child_env(source, head))
                except (OSError, subprocess.SubprocessError) as error:
                    failures.mkdir(exist_ok=True)
                    (failures / f"{name}-{step['name']}.log").write_text(f"could not run: {error!r}\n", encoding="utf-8")
                    raise CandidateError(f"step {step['name']} could not run ({type(error).__name__})") from error
                if done.returncode != 0:
                    failures.mkdir(exist_ok=True)
                    log = failures / f"{name}-{step['name']}.log"
                    log.write_text(done.stdout if isinstance(done.stdout, str) else "", encoding="utf-8")
                    raise CandidateError(f"step {step['name']} exited with status {done.returncode}; "
                                         f"output in {log.relative_to(output_dir).as_posix()}")
                recorded.append({"name": step["name"], "command": step["command"], "status": "pass"})
            sdist = _one(dist, "*.tar.gz", "sdist")
            stamp_sdist(sdist, BUILD_EPOCH)
            wheel = _one(dist, "*.whl", "wheel")
            site_zip = partial / f"simvltanea-site-{version}-{head[:12]}.zip"
            _site_zip(site, site_zip)
            sbom = partial / sbom_name(version, head)
            _write_sbom(sbom, source, wheel, site, version, head)
            shutil.copyfile(wheel, partial / wheel.name)
            shutil.copyfile(sdist, partial / sdist.name)
            shutil.copyfile(Path(offline_release_candidate.__file__), partial / "verify.py")
            (partial / "VERIFY.md").write_text(verification_guide(version, head), encoding="utf-8")
        deliverables = []
        for kind, path in (("wheel", partial / wheel.name), ("sdist", partial / sdist.name),
                           ("public-site", site_zip), ("sbom", sbom),
                           ("verifier", partial / "verify.py"),
                           ("instructions", partial / "VERIFY.md")):
            deliverables.append({"name": path.name, "kind": kind, "sha256": sha256_file(path),
                                 "bytes": path.stat().st_size, "version": version, "source_commit": head})
        document = {"schema": SCHEMA, "version": version, "source_commit": head,
                    "source_date_epoch": BUILD_EPOCH, "deliverables": deliverables, "gates": recorded,
                    "limitations": list(LIMITATIONS), "determinism": DETERMINISM}
        (partial / MANIFEST_NAME).write_text(json.dumps(document, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        problems = verify_candidate(partial)
        if problems:
            raise CandidateError("the candidate did not verify: " + "; ".join(problems[:5]))
        if state() != (head, []):
            raise CandidateError("the checkout changed while the candidate was built; no candidate was kept")
        if final.exists():
            raise CandidateError(f"{final.name} appeared while building; refusing to overwrite it")
        partial.replace(final)  # Path.replace: the same move, and it never fails on Windows for an existing name
        return final
    except BaseException:
        shutil.rmtree(partial, ignore_errors=True)
        raise


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR, help="Directory under var/.")
    parser.add_argument("--library", type=Path, help="Admitted public library to stage (default: the pinned public URL).")
    args = parser.parse_args(argv)
    try:
        final = build_candidate(args.output_dir, library=args.library)
    except (CandidateError, ValueError, OSError, subprocess.SubprocessError) as error:
        print(f"release candidate refused: {error}", file=sys.stderr)
        return 1
    print(f"release candidate ok: {final}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
