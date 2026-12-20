"""Say which posts changed between two season revisions.

    python3 -m tools.publishing.season_diff OLD NEW

Each folder holds a ``manifest.sha256`` in ``sha256sum`` format (``HASH  name``, one post per
line). Every listed file's hash is verified against its manifest first. ``./name`` and ``name``
are the same entry: it is reported without the prefix, and listing both is an error. Then the posts are
listed as changed, added, removed and unchanged, followed by each manifest's own sha256.

Exit 0 when both folders verify, 1 on a hash mismatch, a missing file or an unreadable or
malformed manifest.

Options:

* ``--json``: emit one structured JSON object on stdout with
  ``old_manifest_sha256``, ``new_manifest_sha256``, ``changed``, ``added``, ``removed``,
  ``unchanged`` and ``counts`` instead of the text report. On a verification failure the
  problems are still printed to stderr and the command exits 1 without writing JSON.
* ``--only-posts``: filter the reported diff lists to rendered post videos matching
  ``posts/*/post.mp4``. Every entry in both manifests is still verified first.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path, PurePosixPath

POST_VIDEO = re.compile(r'^posts/[^/]+/post\.mp4$')

MANIFEST = 'manifest.sha256'
LINE = re.compile(r'^([0-9a-fA-F]{64}) [ *](.+)$')


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open('rb') as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b''):
            digest.update(chunk)
    return digest.hexdigest()


def read_manifest(folder: Path) -> tuple[dict[str, str], str, list[str]]:
    """Return ``(name -> hash, manifest sha256, problems)`` for ``folder``."""
    path = folder / MANIFEST
    if not path.is_file():
        return {}, '', [f'{path}: manifest is missing']
    entries: dict[str, str] = {}
    problems: list[str] = []
    for number, line in enumerate(path.read_text(encoding='utf-8').splitlines(), 1):
        if not line.strip():
            continue
        match = LINE.match(line)
        if not match:
            problems.append(f'{path}:{number}: not a sha256sum line')
            continue
        # Season manifests use ``./`` prefixes and others do not; one spelling is one entry.
        name = PurePosixPath(match.group(2)).as_posix()
        if name in entries:
            problems.append(f'{path}:{number}: {name} is listed twice')
            continue
        entries[name] = match.group(1).lower()
    return entries, sha256_file(path), problems


def verify(folder: Path, entries: dict[str, str]) -> list[str]:
    problems = []
    root = folder.resolve()
    for name, expected in entries.items():
        file = (folder / name)
        if root not in file.resolve().parents:
            problems.append(f'{folder}: {name} points outside the folder')
        elif not file.is_file():
            problems.append(f'{folder}: {name} is missing')
        elif sha256_file(file) != expected:
            problems.append(f'{folder}: {name} does not match its manifest hash')
    return problems


def compare(old: dict[str, str], new: dict[str, str]) -> dict[str, list[str]]:
    return {
        'changed': sorted(n for n in old.keys() & new.keys() if old[n] != new[n]),
        'added': sorted(new.keys() - old.keys()),
        'removed': sorted(old.keys() - new.keys()),
        'unchanged': sorted(n for n in old.keys() & new.keys() if old[n] == new[n]),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog='python3 -m tools.publishing.season_diff',
        description='List changed, added, removed and unchanged posts between two season folders.')
    parser.add_argument('old', type=Path)
    parser.add_argument('new', type=Path)
    parser.add_argument('--json', action='store_true',
                        help='emit one structured JSON object on stdout instead of the text report')
    parser.add_argument('--only-posts', action='store_true',
                        help='filter the reported diff lists to rendered post videos (posts/*/post.mp4)')
    args = parser.parse_args(argv)
    loaded = {}
    problems: list[str] = []
    for label, folder in (('old', args.old), ('new', args.new)):
        entries, digest, found = read_manifest(folder)
        problems.extend(found)
        problems.extend(verify(folder, entries))
        loaded[label] = (entries, digest)
    for problem in problems:
        print(f'season_diff: {problem}', file=sys.stderr)
    if problems:
        return 1
    groups = compare(loaded['old'][0], loaded['new'][0])
    if args.only_posts:
        groups = {title: [name for name in names if POST_VIDEO.match(name)]
                  for title, names in groups.items()}
    if args.json:
        payload = {
            'old_manifest_sha256': loaded['old'][1],
            'new_manifest_sha256': loaded['new'][1],
            'changed': groups['changed'],
            'added': groups['added'],
            'removed': groups['removed'],
            'unchanged': groups['unchanged'],
            'counts': {title: len(names) for title, names in groups.items()},
        }
        print(json.dumps(payload, indent=2))
        return 0
    for title, names in groups.items():
        print(f'{title} ({len(names)}):')
        for name in names:
            print(f'  {name}')
    print(f'old {MANIFEST} sha256: {loaded["old"][1]}')
    print(f'new {MANIFEST} sha256: {loaded["new"][1]}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
