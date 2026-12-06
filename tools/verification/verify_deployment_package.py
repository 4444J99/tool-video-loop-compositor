#!/usr/bin/env python3
"""Verify a deployment archive against its rollback manifest, byte for byte.

``python3 -m tools.verification.verify_deployment_package ARCHIVE ROLLBACK_JSON [--restore DIR]``

Checks the archive checksum, rejects unsafe entries (absolute or ``..`` paths,
backslashes, duplicates, links, directories, extra files), extracts the site
into a scratch directory, and requires the extracted tree to satisfy its own
site manifest and the rollback manifest's digest, commit and file count.
``--restore DIR`` also leaves the verified tree in a new, empty ``DIR``.
It never touches the network.
"""

from __future__ import annotations

import argparse
import json
import shutil
import stat
import sys
import tempfile
import zipfile
from pathlib import Path, PurePosixPath

from tools.publishing.package_deployment import SCHEMA, forbidden_name, sha256_file
from tools.verification.verify_site_manifest import MANIFEST_FILE, verify_site_manifest

MAX_ENTRY_BYTES = 25 * 1024 * 1024
KEYS = ('schema', 'source_commit', 'version', 'site_manifest_sha256', 'file_count', 'archive',
        'archive_bytes', 'archive_sha256')


def unsafe_entry(info: zipfile.ZipInfo) -> str | None:
    name = info.filename
    path = PurePosixPath(name)
    if (not name or '\\' in name or '\0' in name or ':' in name or path.is_absolute()
            or '..' in path.parts or '.' in path.parts):
        return f'{name!r} is not a safe relative path'
    if path.as_posix() != name or name.endswith('/'):
        return f'{name!r} is not a plain file path'
    mode = info.external_attr >> 16
    kind = stat.S_IFMT(mode)
    if kind == stat.S_IFLNK or kind not in (0, stat.S_IFREG):
        return f'{name} is a link or special file'
    if info.flag_bits & 0x1:
        return f'{name} is encrypted'
    if info.file_size > MAX_ENTRY_BYTES:
        return f'{name} exceeds the Pages 25 MiB file limit'
    return forbidden_name(name)


def verify_deployment_package(archive: Path, rollback: Path, *, expected_archive_name: str | None = None,
                              restore: Path | None = None, candidate: Path | None = None) -> list[str]:
    """Return one error per problem with ``archive`` against ``rollback``, or []."""
    archive, rollback = Path(archive), Path(rollback)
    try:
        record = json.loads(rollback.read_text(encoding='utf-8'))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
        return [f'{rollback}: cannot read rollback manifest: {error}']
    if not isinstance(record, dict) or record.get('schema') != SCHEMA:
        return [f'{rollback}: not a {SCHEMA} rollback manifest']
    missing = [key for key in KEYS if key not in record]
    if missing:
        return [f'{rollback}: missing {", ".join(missing)}']
    candidate_keys = ('candidate_manifest_sha256', 'candidate_source_commit', 'candidate_public_site_sha256')
    bound = [key for key in candidate_keys if key in record]
    if bound and len(bound) != len(candidate_keys):
        return [f'{rollback}: incomplete release-candidate binding']
    if candidate is not None and not bound:
        return [f'{rollback}: is not bound to a release candidate, so the supplied candidate cannot be checked']
    if bound:
        if record['candidate_source_commit'] != record['source_commit']:
            return [f'{rollback}: candidate source commit differs from deployment source commit']
        if record['candidate_public_site_sha256'] != record['archive_sha256']:
            return [f'{rollback}: candidate public-site digest differs from deployment archive digest']
        if candidate is None:
            return [f'{rollback}: is candidate-bound; supply the release candidate']
        from tools.verification.release_candidate import MANIFEST_NAME, verify_candidate
        candidate = Path(candidate)
        problems = verify_candidate(candidate)
        if problems:
            return [f'{candidate}: release candidate is not verified: {problems[0]}']
        manifest_path = candidate / MANIFEST_NAME
        manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
        site = next(row for row in manifest['deliverables'] if row['kind'] == 'public-site')
        if sha256_file(manifest_path) != record['candidate_manifest_sha256']:
            return [f'{rollback}: candidate manifest digest does not match']
        if manifest['source_commit'] != record['candidate_source_commit']:
            return [f'{rollback}: candidate source commit does not match']
        if site['sha256'] != record['candidate_public_site_sha256']:
            return [f'{rollback}: candidate public-site digest does not match']
    if expected_archive_name is not None and record['archive'] != expected_archive_name:
        return [f'{rollback}: names archive {record["archive"]}, not {expected_archive_name}']
    if archive.is_symlink() or not archive.is_file():
        return [f'{archive}: archive is missing']
    errors: list[str] = []
    if archive.stat().st_size != record['archive_bytes']:
        errors.append(f'{archive}: size {archive.stat().st_size} does not match {record["archive_bytes"]}')
    if sha256_file(archive) != record['archive_sha256']:
        return errors + [f'{archive}: sha256 does not match the rollback manifest']
    if restore is not None and (Path(restore).is_symlink() or (Path(restore).exists() and (
            not Path(restore).is_dir() or any(Path(restore).iterdir())))):
        return errors + [f'{restore}: restore directory must be absent or empty']
    try:
        zipped = zipfile.ZipFile(archive)
    except (OSError, zipfile.BadZipFile) as error:
        return errors + [f'{archive}: not a readable zip: {error}']
    with zipped, tempfile.TemporaryDirectory(prefix='deployment-verify-') as scratch:
        infos = zipped.infolist()
        names = [info.filename for info in infos]
        if len(set(names)) != len(names):
            errors.append(f'{archive}: duplicate entries')
        if names != sorted(names):
            errors.append(f'{archive}: entries are not in sorted order')
        for info in infos:
            reason = unsafe_entry(info)
            if reason:
                errors.append(f'{archive}: {reason}')
        if MANIFEST_FILE not in names:
            errors.append(f'{archive}: has no {MANIFEST_FILE}')
        if errors:
            return errors
        if len(names) != record['file_count']:
            errors.append(f'{archive}: holds {len(names)} files, rollback manifest says {record["file_count"]}')
        tree = Path(scratch) / 'site'
        for info in infos:
            target = tree / info.filename
            if not target.resolve().is_relative_to(tree.resolve()):
                return errors + [f'{archive}: {info.filename!r} would extract outside the restore tree']
            target.parent.mkdir(parents=True, exist_ok=True)
            with zipped.open(info) as source, target.open('wb') as out:
                shutil.copyfileobj(source, out)
        # Extra, missing or changed files all fail against the manifest carried in the archive itself.
        errors.extend(verify_site_manifest(tree))
        manifest_file = tree / MANIFEST_FILE
        if sha256_file(manifest_file) != record['site_manifest_sha256']:
            errors.append(f'{archive}: site manifest digest does not match the rollback manifest')
        try:
            commit = json.loads(manifest_file.read_text(encoding='utf-8')).get('commit')
        except (OSError, json.JSONDecodeError):
            commit = None
        if commit != record['source_commit']:
            errors.append(f'{archive}: site manifest commit does not match the rollback manifest')
        if not errors and restore is not None:
            shutil.copytree(tree, Path(restore), dirs_exist_ok=True)
    return errors


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('archive', type=Path)
    parser.add_argument('rollback', type=Path)
    parser.add_argument('--restore', type=Path, help='Also extract the verified tree into this empty directory.')
    parser.add_argument('--candidate', type=Path, help='Release candidate named by a candidate-bound receipt.')
    args = parser.parse_args(argv)
    errors = verify_deployment_package(args.archive, args.rollback, restore=args.restore, candidate=args.candidate)
    if errors:
        print(f'deployment package verification failed: {args.archive}', file=sys.stderr)
        for error in errors:
            print(f'- {error}', file=sys.stderr)
        return 1
    print(f'deployment package ok: {args.archive}')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
