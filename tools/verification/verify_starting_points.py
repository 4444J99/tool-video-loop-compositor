#!/usr/bin/env python3
"""Check that every Studio starting point resolves against the public library and keeps its relationship.

A starting point names clips by their number in the Studio's pool (the public manifest's clips in id
order) and records the public id expected at each number. This check reads a public manifest, or the
pinned view of it in ``fixtures/public-library-pin.json``, and reports a point whose numbers no longer
name its clips, or whose clips no longer stand in the relationship its name describes (for example
two lengths in the ratio 2 : 3). Loop lengths are the boomerang clips' durations floored to whole
frames at 24 fps, the clock the Studio runs them on.

    python3 -m tools.verification.verify_starting_points                 # against the pin
    python3 -m tools.verification.verify_starting_points --manifest FILE # against a manifest file
    python3 -m tools.verification.verify_starting_points --live         # against the live public manifest
    python3 -m tools.verification.verify_starting_points --manifest FILE --write-pin

It downloads only the manifest, never a clip. Output names public clip ids only. Exit codes: 0 every
point resolves, 1 a point does not, 2 the manifest or pin cannot be read.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import sys
from fractions import Fraction
from itertools import combinations
from pathlib import Path
from typing import Any, Callable
from urllib.request import Request, urlopen

from simvltanea.browser import STARTING_POINTS, composition_record
from tools.paths import LAYOUT

PIN_FORMAT = 'simvltanea.public-library-pin/1'
LIBRARY_SCHEMA = 'simvltanea.public-demo/1'
PIN_PATH = LAYOUT.path('fixtures') / 'public-library-pin.json'
LIVE_MANIFEST = 'https://loop-compositor-studio.pages.dev/library/manifest.json'
USER_AGENT = 'simvltanea-pages-build/1'  # the public library rejects Python-urllib (Cloudflare 1010)
MAX_MANIFEST_BYTES = 16 * 1024 * 1024
FPS = 24
FRAME_EPSILON = 1e-6


class PinError(ValueError):
    """The manifest or pin cannot be read as a public library."""


def frames(seconds: float) -> int:
    """A duration floored to whole frames at 24 fps, as the Studio's quantizeDuration does."""
    return math.floor(seconds * FPS + FRAME_EPSILON)


def _tags(clip: dict) -> dict:
    tags = clip.get('tags') or {}
    words = lambda value: sorted(item for item in value if isinstance(item, str)) if isinstance(value, list) else []
    return {'shot': tags.get('shot') if isinstance(tags.get('shot'), str) else None,
            'palette': words(tags.get('palette')), 'mood': words(tags.get('mood'))}


def library_view(manifest: Any) -> dict:
    """What the starting points depend on in a public manifest: ids in pool order, loop lengths, tags."""
    if not isinstance(manifest, dict) or manifest.get('schema') != LIBRARY_SCHEMA:
        raise PinError(f'not a {LIBRARY_SCHEMA} manifest')
    clips = manifest.get('clips')
    if not isinstance(clips, list) or not clips:
        raise PinError('the manifest lists no clips')
    by_id = {}
    for clip in clips:
        if not isinstance(clip, dict) or not isinstance(clip.get('id'), str) or clip['id'] in by_id:
            raise PinError('a clip has no id or a repeated one')
        boomerang = (clip.get('variants') or {}).get('boomerang')
        if not isinstance(boomerang, dict) or not isinstance(boomerang.get('duration_seconds'), (int, float)):
            raise PinError(f"clip {clip['id']} has no boomerang variant")
        by_id[clip['id']] = clip
    ids = sorted(by_id)
    return {'ids': ids, 'frames': [frames(by_id[id_]['variants']['boomerang']['duration_seconds']) for id_ in ids],
            'tags': {id_: _tags(by_id[id_]) for id_ in ids}}


def pin_from_manifest(data: bytes) -> dict:
    """The pin: every id and loop length in pool order, and the tags of the clips the points use."""
    try:
        view = library_view(json.loads(data))
    except json.JSONDecodeError as error:
        raise PinError('the manifest is not JSON') from error
    used = sorted({clip for point in STARTING_POINTS for clip in point['clips']} & set(view['ids']))
    return {'format': PIN_FORMAT, 'library': LIBRARY_SCHEMA, 'source': LIVE_MANIFEST,
            'manifest_sha256': hashlib.sha256(data).hexdigest(), 'clips': len(view['ids']),
            'ids': view['ids'], 'frames': view['frames'], 'tags': {id_: view['tags'][id_] for id_ in used}}


def pin_bytes(pin: dict) -> bytes:
    return (json.dumps(pin, indent=1, ensure_ascii=False) + '\n').encode()


def view_from_pin(pin: Any) -> dict:
    if not isinstance(pin, dict) or pin.get('format') != PIN_FORMAT:
        raise PinError(f'not a {PIN_FORMAT} file')
    ids, lengths, tags = pin.get('ids'), pin.get('frames'), pin.get('tags')
    if (not isinstance(ids, list) or not isinstance(lengths, list) or len(ids) != len(lengths) or
            len(ids) != pin.get('clips') or ids != sorted(set(ids)) or not isinstance(tags, dict)):
        raise PinError('the pin is malformed')
    return {'ids': ids, 'frames': lengths, 'tags': tags}


def _lcm(values) -> int:
    out = 1
    for value in values:
        out = out * value // math.gcd(out, value)
    return out


def check_point(point: dict, view: dict) -> list[str]:
    """Problems with one point against a library view; empty when it resolves and holds."""
    label = point['slug']
    record = composition_record(point)
    loops, clips = list(point['loops']), list(point['clips'])
    problems = []
    if record['mix'] != 's' + '.'.join(map(str, loops)) or len(loops) != len(clips) or len(set(loops)) != len(loops):
        return [f'{label}: the panels and clips do not match']
    for index, clip in zip(loops, clips):
        if index >= len(view['ids']):
            problems.append(f'{label}: pool number {index} is beyond the library ({len(view["ids"])} clips)')
        elif view['ids'][index] != clip:
            problems.append(f'{label}: pool number {index} is {view["ids"][index]}, not {clip}')
    if problems:
        return problems
    lengths = [view['frames'][index] for index in loops]
    tags = [view['tags'].get(clip) for clip in clips]
    rule, kind = point['rule'], point['rule']['kind']
    piece = point['seconds'] * FPS
    if kind in {'opposites', 'alternating_shots', 'shared'} and any(tag is None for tag in tags):
        return [f'{label}: the tags of its clips are not known']
    if kind == 'ratio':
        ratio = list(rule['ratio'])
        unit = lengths[0] // ratio[0] if lengths[0] % ratio[0] == 0 else 0
        if not unit or lengths != [unit * part for part in ratio]:
            problems.append(f'{label}: lengths {lengths} are not in the ratio {":".join(map(str, ratio))}')
        elif piece % _lcm(lengths):
            problems.append(f'{label}: the piece ({piece} frames) is not a whole number of shared cycles')
    elif kind == 'drift':
        if len(lengths) != 2 or abs(lengths[0] - lengths[1]) != 1:
            problems.append(f'{label}: lengths {lengths} are not one frame apart')
        elif piece != _lcm(lengths):
            problems.append(f'{label}: the piece ({piece} frames) is not the drift cycle ({_lcm(lengths)} frames)')
    elif kind == 'extremes':
        if sorted(lengths) != [min(view['frames']), max(view['frames'])]:
            problems.append(f'{label}: lengths {lengths} are not the shortest and longest in the library')
    elif kind == 'unrelated':
        for a, b in combinations(lengths, 2):
            if math.gcd(a, b) != 1 or _lcm((a, b)) <= piece:
                problems.append(f'{label}: lengths {a} and {b} meet again within the piece')
    elif kind == 'opposites':
        shots = [tag['shot'] for tag in tags]
        if None in shots or len(set(shots)) != len(shots):
            problems.append(f'{label}: the shot sizes are not all different')
        for a, b in combinations(tags, 2):
            if set(a['palette']) & set(b['palette']) or set(a['mood']) & set(b['mood']):
                problems.append(f'{label}: two clips share a palette colour or a mood')
                break
    elif kind == 'alternating_shots':
        shots = list(rule['shots'])
        expected = [shots[at % len(shots)] for at in range(len(tags))]
        if [tag['shot'] for tag in tags] != expected:
            problems.append(f'{label}: shots {[tag["shot"] for tag in tags]} do not alternate {shots}')
    elif kind == 'shared':
        if not all(rule['palette'] in tag['palette'] and rule['mood'] in tag['mood'] for tag in tags):
            problems.append(f"{label}: not every clip is {rule['palette']} and {rule['mood']}")
    elif kind == 'canon':
        clocking = record.get('clocking') or {}
        cycle = Fraction(clocking.get('cycle_seconds', '0')) * FPS
        if len(set(lengths)) != 1 or len(lengths) < 2:
            problems.append(f'{label}: lengths {lengths} are not all the same')
        elif (clocking.get('mode'), clocking.get('master_rate'), clocking.get('ratios'), clocking.get('phases')) != \
                ('sync', '1', ['1'], 'even') or cycle != lengths[0]:
            problems.append(f'{label}: the clocking is not a sync canon over one {lengths[0]}-frame cycle')
        elif piece % lengths[0]:
            problems.append(f'{label}: the piece ({piece} frames) is not a whole number of cycles')
    else:
        problems.append(f'{label}: unknown rule {kind}')
    return problems


def check(view: dict) -> list[str]:
    return [problem for point in STARTING_POINTS for problem in check_point(point, view)]


def fetch_live(url: str = LIVE_MANIFEST, opener: Callable = urlopen) -> bytes:
    with opener(Request(url, headers={'User-Agent': USER_AGENT}), timeout=60) as response:
        data = response.read(MAX_MANIFEST_BYTES + 1)
    if len(data) > MAX_MANIFEST_BYTES:
        raise PinError('the manifest is too large')
    return data


def main(argv: list[str] | None = None, opener: Callable = urlopen) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    source = parser.add_mutually_exclusive_group()
    source.add_argument('--manifest', type=Path, help='a simvltanea.public-demo/1 manifest file')
    source.add_argument('--live', action='store_true', help='download the live public manifest')
    parser.add_argument('--pin', type=Path, default=PIN_PATH, help='the pinned view (default: %(default)s)')
    parser.add_argument('--write-pin', action='store_true', help='write the pin from --manifest or --live')
    args = parser.parse_args(argv)
    try:
        if args.manifest or args.live:
            data = args.manifest.read_bytes() if args.manifest else fetch_live(opener=opener)
            pin = pin_from_manifest(data)
            view = view_from_pin(pin)
        else:
            if args.write_pin:
                parser.error('--write-pin needs --manifest or --live')
            view = view_from_pin(json.loads(args.pin.read_bytes()))
    except (OSError, PinError, json.JSONDecodeError) as error:
        print(f'cannot read the library: {error}', file=sys.stderr)
        return 2
    problems = check(view)
    for problem in problems:
        print(problem)
    if problems:
        return 1
    if args.write_pin:
        args.pin.write_bytes(pin_bytes(pin))
        print(f'pin written: {args.pin}')
    print(f'{len(STARTING_POINTS)} starting points resolve against {len(view["ids"])} public clips')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
