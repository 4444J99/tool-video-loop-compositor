#!/usr/bin/env python3
"""Verify a built site against its root ``manifest.json``.

``python3 -m tools.verification.verify_site_manifest [DIR]``

Recomputes the byte size and SHA-256 of every published file and fails on a
missing, extra or changed file. ``DIR`` defaults to ``var/site/deploy``, the
directory ``tools.publishing.build_studio_site`` publishes into.
"""

from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

from tools.paths import SITE_DIR

MANIFEST_FILE = 'manifest.json'
DEFAULT_SITE_DIR = SITE_DIR / 'deploy'


def verify_site_manifest(site_dir: Path) -> list[str]:
    """Return one error per problem with ``site_dir`` against its manifest, or []."""
    site_dir = Path(site_dir)
    manifest_path = site_dir / MANIFEST_FILE
    errors: list[str] = []
    if not manifest_path.is_file():
        return [f'{manifest_path}: missing site manifest']
    try:
        document = json.loads(manifest_path.read_text(encoding='utf-8'))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
        return [f'{manifest_path}: cannot read site manifest: {error}']
    if not isinstance(document, dict):
        return [f'{manifest_path}: site manifest root must be an object']
    commit = document.get('commit')
    if not isinstance(commit, str) or not commit:
        errors.append(f'{manifest_path}: commit must name the build')
    files = document.get('files')
    if not isinstance(files, dict):
        errors.append(f'{manifest_path}: files must be an object')
        return errors

    actual: dict[str, Path] = {}
    for path in sorted(site_dir.rglob('*')):
        name = path.relative_to(site_dir).as_posix()
        if path.is_symlink():
            errors.append(f'{manifest_path}: the site contains symlink {name}, which a published site must not')
            continue
        if not path.is_file():
            continue
        if name == MANIFEST_FILE:
            continue
        actual[name] = path

    listed = set(files)
    present = set(actual)
    for name in sorted(listed - present):
        errors.append(f'{manifest_path}: manifest lists {name}, which the site does not publish')
    for name in sorted(present - listed):
        errors.append(f'{manifest_path}: the site publishes {name}, which the manifest does not list')

    for name in sorted(listed & present):
        entry = files[name]
        if not isinstance(entry, dict) or not isinstance(entry.get('size'), int) or isinstance(entry.get('size'), bool):
            errors.append(f'{manifest_path}: {name} must list size and sha256')
            continue
        if not isinstance(entry.get('sha256'), str):
            errors.append(f'{manifest_path}: {name} must list size and sha256')
            continue
        data = actual[name].read_bytes()
        if len(data) != entry['size']:
            errors.append(f'{manifest_path}: {name} size {len(data)} does not match manifest {entry["size"]}')
        if hashlib.sha256(data).hexdigest() != entry['sha256']:
            errors.append(f'{manifest_path}: {name} sha256 does not match the manifest')
    return errors


def main(argv: list[str] | None = None) -> int:
    if argv is None:
        argv = sys.argv[1:]
    site_dir = Path(argv[0]) if argv else DEFAULT_SITE_DIR
    errors = verify_site_manifest(site_dir)
    if errors:
        print(f'site manifest verification failed: {site_dir}', file=sys.stderr)
        for error in errors:
            print(f'- {error}', file=sys.stderr)
        return 1
    counted = 0
    manifest_path = site_dir / MANIFEST_FILE
    if manifest_path.is_file():
        try:
            counted = len(json.loads(manifest_path.read_text(encoding='utf-8')).get('files') or {})
        except (OSError, json.JSONDecodeError):
            counted = 0
    print(f'site manifest ok: {site_dir} ({counted} published files)')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
