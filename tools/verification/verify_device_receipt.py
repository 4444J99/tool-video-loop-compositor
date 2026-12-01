#!/usr/bin/env python3
"""Check a receipt from the device check page (``check.html``, issue 231).

The page plays four panels of the Studio's library on a phone or tablet and ends with a receipt: one line
of canonical JSON (sorted keys, no spaces, integers only) whose ``digest`` is ``sha256:`` and the SHA-256
of the receipt without its ``digest``. A receipt is accepted only when:

* it is a ``simvltanea.device-check/1`` receipt of the fixed one-minute, four-panel run;
* its digest matches its content, so an edited copy is refused;
* its commit is a full SHA-1 that exists in this repository (the site's ``build.json`` names it);
* every item (panels, frames, sound, stalls, orientation, errors, foreground) passed.

The digest guards against edits and copying mistakes; it is not a signature. Nothing is fetched.

Run:   python3 -m tools.verification.verify_device_receipt PATH [--platform iPhone]
Exit:  0 accepted, 1 refused, 2 the file could not be read as a receipt.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import sys
from pathlib import Path

from tools.paths import REPO_ROOT
from simvltanea import subprocess_retry as retry

SCHEMA = 'simvltanea.device-check/1'
RUN_SECONDS = 60
PANELS = 4
ITEMS = ('panels', 'frames', 'sound', 'stalls', 'orientation', 'errors', 'foreground')
KEYS = {'schema', 'commit', 'device', 'viewport', 'seconds', 'settle_ms', 'panels', 'orientation_changes', 'errors',
        'results', 'passed', 'digest'}
COMMIT = re.compile(r'^[0-9a-f]{40}$')
DIGEST = re.compile(r'^sha256:[0-9a-f]{64}$')
EXIT_REFUSED, EXIT_UNREADABLE = 1, 2


class Unreadable(Exception):
    """The file is not a receipt at all."""


def _check_integers(value, where: str = 'receipt') -> None:
    """Receipts carry integers only, so the page and this verifier write the same canonical bytes."""
    if isinstance(value, float):
        raise Unreadable(f'{where} holds a fractional number; receipts carry integers only')
    if isinstance(value, dict):
        for key, item in value.items():
            _check_integers(item, f'{where}.{key}')
    elif isinstance(value, list):
        for index, item in enumerate(value):
            _check_integers(item, f'{where}[{index}]')


def canonical(value) -> str:
    """The page's canonical JSON: sorted keys, no spaces, non-ASCII kept as is."""
    return json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=False)


def digest(receipt: dict) -> str:
    body = {key: value for key, value in receipt.items() if key != 'digest'}
    return 'sha256:' + hashlib.sha256(canonical(body).encode('utf-8')).hexdigest()


def load(path: Path) -> dict:
    try:
        text = Path(path).read_text(encoding='utf-8')
    except (OSError, UnicodeDecodeError) as error:
        raise Unreadable(f'cannot read {path}: {error}') from None
    try:
        receipt = json.loads(text)
    except ValueError:
        raise Unreadable(f'{path} is not JSON; paste the receipt exactly as the page shows it') from None
    if not isinstance(receipt, dict):
        raise Unreadable(f'{path} is not a receipt object')
    _check_integers(receipt)
    return receipt


def commit_exists(commit: str, root: Path = REPO_ROOT) -> bool:
    try:
        done = retry.run(['git', 'cat-file', '-e', f'{commit}^{{commit}}'], cwd=root, capture_output=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return False
    return done.returncode == 0


def check(receipt: dict, *, platform: str | None = None, root: Path = REPO_ROOT) -> list[str]:
    """Every reason to refuse the receipt, in plain words; an empty list accepts it."""
    problems: list[str] = []
    if receipt.get('schema') != SCHEMA:
        return [f'not a {SCHEMA} receipt']
    missing, extra = KEYS - receipt.keys(), receipt.keys() - KEYS
    if missing:
        problems.append(f"missing fields: {', '.join(sorted(missing))}")
    if extra:
        problems.append(f"unexpected fields: {', '.join(sorted(extra))}")
    stated = receipt.get('digest')
    if not isinstance(stated, str) or not DIGEST.match(stated):
        problems.append('the digest is missing or malformed')
    elif stated != digest(receipt):
        problems.append('the digest does not match the receipt: it was edited or copied incompletely')
    commit = receipt.get('commit')
    if not isinstance(commit, str) or not COMMIT.match(commit):
        problems.append('the receipt names no build commit (open check.html on a site built by build_studio_site)')
    elif not commit_exists(commit, root):
        problems.append(f'commit {commit} does not exist in this repository')
    if receipt.get('seconds') != RUN_SECONDS:
        problems.append(f'the run lasted {receipt.get("seconds")!r} s, not the fixed {RUN_SECONDS} s')
    panels = receipt.get('panels')
    if not isinstance(panels, list) or len(panels) != PANELS:
        problems.append(f'the receipt does not describe {PANELS} panels')
    results = receipt.get('results')
    if not isinstance(results, list) or not all(isinstance(row, dict) for row in results):
        problems.append('the receipt has no results')
        results = []
    named = [row.get('item') for row in results]
    if named != list(ITEMS):
        problems.append(f"the results must be exactly {', '.join(ITEMS)} in that order")
    for row in results:
        if row.get('passed') is not True:
            problems.append(f"{row.get('item')} failed: {row.get('words')}")
    if receipt.get('passed') is not True:
        problems.append('the receipt says the check did not pass')
    elif not all(row.get('passed') is True for row in results):
        problems.append('the receipt says it passed, but an item failed')
    device = receipt.get('device')
    if not isinstance(device, dict) or not isinstance(device.get('user_agent'), str):
        problems.append('the receipt has no device descriptor')
    elif platform is not None and device.get('platform') != platform:
        problems.append(f"the receipt was made on {device.get('platform')}, not {platform}")
    return problems


def summary(receipt: dict) -> str:
    device = receipt.get('device') if isinstance(receipt.get('device'), dict) else {}
    viewport = receipt.get('viewport') if isinstance(receipt.get('viewport'), dict) else {}
    commit = receipt.get('commit') if isinstance(receipt.get('commit'), str) else 'no commit'
    return (f"{device.get('platform', '?')}, {device.get('os', '?')}, {device.get('browser', '?')} "
            f"({device.get('engine', '?')}), viewport {viewport.get('width', '?')}x{viewport.get('height', '?')}, "
            f"commit {commit[:12]}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('path', type=Path, help='the receipt, saved as a file exactly as the page shows it')
    parser.add_argument('--platform', help='also require this device platform, for example iPhone')
    args = parser.parse_args(argv)
    try:
        receipt = load(args.path)
    except Unreadable as error:
        print(f'not checked: {error}.', file=sys.stderr)
        return EXIT_UNREADABLE
    problems = check(receipt, platform=args.platform)
    if problems:
        print(f'REFUSED: {summary(receipt)}')
        for problem in problems:
            print(f'  - {problem}')
        return EXIT_REFUSED
    print(f"ACCEPTED: {summary(receipt)}, digest {receipt['digest']}")
    return 0


if __name__ == '__main__':
    sys.exit(main())
