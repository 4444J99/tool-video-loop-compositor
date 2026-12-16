"""Swap one clip id for another in a season's groups.json.

    python3 -m tools.publishing.swap_clip OLD_ID NEW_ID groups.json

Replaces every occurrence of OLD_ID in the ``clips`` and ``sound_clips`` lists of the
file (wherever those lists sit in the document), prints the number of replacements, and
rewrites the file. When nothing matches, the file is not touched and the exit code is 1,
so a swap that did nothing cannot pass for a swap that worked.

Exit 0 on success, 1 when no entry matched, 2 on a file that is missing, is not JSON, or
on identical old and new ids.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
from pathlib import Path
from typing import Any

LIST_KEYS = ('clips', 'sound_clips')


def swap(node: Any, old: str, new: str) -> int:
    """Replace ``old`` by ``new`` in place inside every clips/sound_clips list; return the count."""
    count = 0
    if isinstance(node, dict):
        for key, value in node.items():
            if key in LIST_KEYS and isinstance(value, list):
                for index, item in enumerate(value):
                    if item == old:
                        value[index] = new
                        count += 1
                    elif isinstance(item, (dict, list)):
                        count += swap(item, old, new)
            else:
                count += swap(value, old, new)
    elif isinstance(node, list):
        for item in node:
            count += swap(item, old, new)
    return count


def write_atomic(path: Path, text: str) -> None:
    handle, name = tempfile.mkstemp(dir=path.parent, prefix=path.name + '.', suffix='.tmp')
    try:
        with os.fdopen(handle, 'w', encoding='utf-8') as out:
            out.write(text)
        os.chmod(name, path.stat().st_mode & 0o777)
        os.replace(name, path)
    except BaseException:
        try:
            os.unlink(name)
        except OSError:
            pass
        raise


def run(old: str, new: str, path: Path) -> int:
    if old == new:
        print('swap_clip: old and new ids are identical', file=sys.stderr)
        return 2
    try:
        original = path.read_text(encoding='utf-8')
        document = json.loads(original)
    except OSError as error:
        print(f'swap_clip: cannot read {path}: {error}', file=sys.stderr)
        return 2
    except ValueError as error:
        print(f'swap_clip: {path} is not JSON: {error}', file=sys.stderr)
        return 2
    count = swap(document, old, new)
    if count == 0:
        print(f'swap_clip: {old} matches no entry in {path}; nothing written', file=sys.stderr)
        return 1
    indent = 2 if '\n' in original.strip() else None
    text = json.dumps(document, indent=indent, ensure_ascii=False)
    if original.endswith('\n'):
        text += '\n'
    write_atomic(path, text)
    print(f'{count} replacement{"" if count == 1 else "s"}: {old} -> {new} in {path}')
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog='python3 -m tools.publishing.swap_clip',
                                     description=__doc__.splitlines()[0])
    parser.add_argument('old', help='clip id to replace')
    parser.add_argument('new', help='clip id to put in its place')
    parser.add_argument('groups', type=Path, help='groups.json to update')
    args = parser.parse_args(argv)
    return run(args.old, args.new, args.groups)


if __name__ == '__main__':
    sys.exit(main())
