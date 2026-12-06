#!/usr/bin/env python3
"""Package a verified staged site into a rollback-ready deployment archive.

``python3 -m tools.publishing.package_deployment [--site-dir DIR | --candidate DIR] [--output-dir DIR]``

Writes two files: a deterministic zip of the public site bytes and a rollback
manifest (``*.rollback.json``) naming the source commit, version, site-manifest
digest, file count and archive checksum. Nothing is uploaded and no deployment
is performed. The archive is verified by extracting it into a scratch directory
and re-checking every byte before the command reports success.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
import tomllib
import zipfile
from pathlib import Path, PurePosixPath

from tools.paths import PACKAGES_DIR, PROOFS_DIR, REPO_ROOT, SITE_DIR
from tools.verification.verify_site_manifest import MANIFEST_FILE, verify_site_manifest

SCHEMA = 'simvltanea.deployment-package/1'
DEFAULT_SITE_DIR = SITE_DIR / 'deploy'
ZIP_EPOCH = (1980, 1, 1, 0, 0, 0)
FILE_MODE = 0o100644
# Path segments that are never part of public built assets.
FORBIDDEN_SEGMENTS = frozenset({'.git', '.github', 'var', '__pycache__', 'node_modules'})
FORBIDDEN_PREFIXES = ('.env',)


class DeploymentPackageError(Exception):
    """The site cannot be packaged for rollback."""


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open('rb') as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b''):
            digest.update(chunk)
    return digest.hexdigest()


def forbidden_name(name: str) -> str | None:
    """Why ``name`` must not enter a public archive, or None."""
    parts = PurePosixPath(name).parts
    for part in parts:
        if part in FORBIDDEN_SEGMENTS or part.startswith(FORBIDDEN_PREFIXES):
            return f'{name} is not a public built asset ({part!r})'
    return None


def project_version(root: Path = REPO_ROOT) -> str:
    project = tomllib.loads((root / 'pyproject.toml').read_text(encoding='utf-8'))
    version = project.get('project', {}).get('version')
    if not isinstance(version, str) or not version:
        raise DeploymentPackageError('pyproject.toml does not name a project version')
    return version


def git_state(root: Path = REPO_ROOT) -> tuple[str, list[str]]:
    """``(HEAD commit, dirty paths)`` of the repository checkout."""
    try:
        head = subprocess.run(['git', 'rev-parse', 'HEAD'], cwd=root, capture_output=True, text=True,
                              timeout=60, check=True).stdout.strip()
        status = subprocess.run(['git', 'status', '--porcelain', '--untracked-files=all'], cwd=root,
                                capture_output=True, text=True, timeout=60, check=True).stdout
    except (OSError, subprocess.SubprocessError) as error:
        raise DeploymentPackageError(f'cannot read the git state: {type(error).__name__}') from error
    return head, sorted(line[3:] for line in status.splitlines() if line.strip())


def read_site_manifest(site_dir: Path) -> dict:
    document = json.loads((site_dir / MANIFEST_FILE).read_text(encoding='utf-8'))
    return document


def build_archive(site_dir: Path, names: list[str], destination: Path) -> None:
    """Write ``names`` of ``site_dir`` (manifest included) as a byte-stable zip."""
    with zipfile.ZipFile(destination, 'w', zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        for name in sorted(names):
            info = zipfile.ZipInfo(name, ZIP_EPOCH)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.create_system = 3
            info.external_attr = FILE_MODE << 16
            archive.writestr(info, (site_dir / name).read_bytes(), compresslevel=9)


def package_name(commit: str, version: str) -> str:
    return f'simvltanea-site-{version}-{commit[:12]}'


def inside(path: Path, parents: tuple[Path, ...]) -> bool:
    resolved = path.resolve()
    for parent in parents:
        try:
            resolved.relative_to(parent.resolve())
            return True
        except ValueError:
            continue
    return False


def package_deployment(site_dir: Path | None, output_dir: Path, *, candidate: Path | None = None,
                       state=git_state, version: str | None = None,
                       roots: tuple[Path, ...] | None = None, verify: bool = True) -> dict:
    """Create the archive and rollback manifest; return the rollback manifest document."""
    from tools.verification.verify_deployment_package import verify_deployment_package

    from tools.verification.release_candidate import MANIFEST_NAME, verify_candidate

    output_dir = Path(output_dir)
    roots = roots if roots is not None else (PACKAGES_DIR, PROOFS_DIR)
    if not inside(output_dir, roots):
        raise DeploymentPackageError('output must stay under the configured packages or proofs directory')
    if candidate is not None and site_dir is not None:
        raise DeploymentPackageError('choose either a candidate or a staged site, not both')
    candidate_record = None
    source_archive = None
    if candidate is not None:
        candidate = Path(candidate)
        problems = verify_candidate(candidate)
        if problems:
            raise DeploymentPackageError('the release candidate is not verified: ' + '; '.join(problems[:5]))
        candidate_manifest = candidate / MANIFEST_NAME
        candidate_record = json.loads(candidate_manifest.read_text(encoding='utf-8'))
        public_site = next(row for row in candidate_record['deliverables'] if row['kind'] == 'public-site')
        source_archive = candidate / public_site['name']
        commit = candidate_record['source_commit']
        if version is not None and version != candidate_record['version']:
            raise DeploymentPackageError('the requested version differs from the release candidate')
        version = candidate_record['version']
        # Candidate verification has safely extracted and deep-verified this archive.  Read its
        # carried site manifest only from another scratch extraction, never into the output tree.
        with tempfile.TemporaryDirectory(prefix='deployment-candidate-') as scratch:
            with zipfile.ZipFile(source_archive) as archive:
                archive.extract(MANIFEST_FILE, scratch)
            manifest_path = Path(scratch) / MANIFEST_FILE
            manifest_digest = sha256_file(manifest_path)
            names = []
    else:
        if site_dir is None:
            raise DeploymentPackageError('a staged site or release candidate is required')
        site_dir = Path(site_dir)
        if site_dir.is_symlink() or not site_dir.is_dir():
            raise DeploymentPackageError(f'{site_dir}: the staged site is missing')
        problems = verify_site_manifest(site_dir)
        if problems:
            raise DeploymentPackageError('the staged site is not verified: ' + '; '.join(problems[:5]))
        manifest_path = site_dir / MANIFEST_FILE
        manifest = read_site_manifest(site_dir)
        commit = manifest['commit']
        head, dirty = state()
        if dirty:
            raise DeploymentPackageError('the working tree is dirty: ' + ', '.join(dirty[:5]))
        if head != commit:
            raise DeploymentPackageError(f'the site was built from {commit[:12]}, not the checked-out {head[:12]}')
        names = sorted(manifest['files']) + [MANIFEST_FILE]
        for name in names:
            reason = forbidden_name(name)
            if reason:
                raise DeploymentPackageError(reason)
        version = version or project_version()
        manifest_digest = sha256_file(manifest_path)
    base = package_name(commit, version)
    output_dir.mkdir(parents=True, exist_ok=True)
    archive_path = output_dir / f'{base}.zip'
    rollback_path = output_dir / f'{base}.rollback.json'
    if archive_path.exists() or rollback_path.exists():
        try:
            held = json.loads(rollback_path.read_text(encoding='utf-8'))['site_manifest_sha256']
        except (OSError, ValueError, KeyError):
            held = None
        if held != manifest_digest:
            raise DeploymentPackageError(
                f'{archive_path.name} already holds a different site for this commit and version; '
                'refusing to overwrite a rollback package (move it aside or bump the version)')
    with tempfile.NamedTemporaryFile(dir=output_dir, prefix='.deployment-', suffix='.zip', delete=False) as handle:
        partial = Path(handle.name)
    try:
        if source_archive is not None:
            shutil.copyfile(source_archive, partial)
        else:
            build_archive(site_dir, names, partial)
        record = {
            'schema': SCHEMA,
            'source_commit': commit,
            'version': version,
            'site_manifest_sha256': manifest_digest,
            'file_count': 0,
            'archive': archive_path.name,
            'archive_bytes': partial.stat().st_size,
            'archive_sha256': sha256_file(partial),
        }
        with zipfile.ZipFile(partial) as packaged:
            record['file_count'] = len(packaged.infolist())
        if candidate_record is not None:
            record.update(candidate_manifest_sha256=sha256_file(candidate / MANIFEST_NAME),
                          candidate_source_commit=candidate_record['source_commit'],
                          candidate_public_site_sha256=sha256_file(source_archive))
        rollback_text = json.dumps(record, sort_keys=True, indent=2) + '\n'
        rollback_partial = output_dir / f'.{rollback_path.name}.partial'
        rollback_partial.write_text(rollback_text, encoding='utf-8')
        try:
            if verify:
                errors = verify_deployment_package(partial, rollback_partial, expected_archive_name=archive_path.name,
                                                   candidate=candidate)
                if errors:
                    raise DeploymentPackageError('the archive did not verify: ' + '; '.join(errors[:5]))
            partial.replace(archive_path)
            rollback_partial.replace(rollback_path)
        finally:
            rollback_partial.unlink(missing_ok=True)
    finally:
        partial.unlink(missing_ok=True)
    return record


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    inputs = parser.add_mutually_exclusive_group()
    inputs.add_argument('--site-dir', type=Path, help='Verified staged site (default when no candidate is given).')
    inputs.add_argument('--candidate', type=Path, help='Verified release-candidate directory.')
    parser.add_argument('--output-dir', type=Path, default=PACKAGES_DIR, help='Directory under packages/ or proofs/.')
    args = parser.parse_args(argv)
    try:
        record = package_deployment(args.site_dir or (None if args.candidate else DEFAULT_SITE_DIR), args.output_dir,
                                    candidate=args.candidate)
    except DeploymentPackageError as error:
        print(f'deployment package refused: {error}', file=sys.stderr)
        return 1
    print(f"deployment package ok: {args.output_dir / record['archive']} "
          f"({record['file_count']} files, sha256 {record['archive_sha256']})")
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
