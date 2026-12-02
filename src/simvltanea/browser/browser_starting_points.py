#!/usr/bin/env python3
"""Eleven starting compositions for the Studio, each showing one relationship between its loops.

Each starting point is an ordinary saved composition (``simvltanea.composition/2``) over the public
library. Its panels name clips by their number in the Studio's pool (the library's clips in id
order), so every point also records the public id of each clip it plays. The Studio offers a point
only when those numbers still name those clips in the library it has loaded; a changed library hides
the point instead of playing different clips. The pinned public manifest
(``fixtures/public-library-pin.json``) and ``tools.verification.verify_starting_points`` check that
every point resolves and that its loops really stand in the relationship its name describes.

All points use the default boomerang loops, hold their loops (``evolve`` false, so the relationship
stays on screen) and use at most four panels, the most a phone plays, so a point plays the same
everywhere. The canon is the one point with clocking (#238): its loops share one length, and their
phases start each a quarter of that length behind the one before. A loop's length is its boomerang clip's duration floored to whole frames at 24 fps, which
is the clock the Studio runs it on. Where the lengths share a common cycle short enough, the piece
length is a whole number of those cycles, so each pass ends on a shared downbeat.

Outputs are deterministic: the same table always gives the same bytes::

    python -m simvltanea.browser.browser_starting_points --write examples/starting-points
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from simvltanea.authoring import COMPOSITION_FORMAT as CURRENT_FORMAT, composition_file_text, normalize_composition

COMPOSITION_FORMAT = 'simvltanea.composition/2'
GALLERY_FORMAT = 'simvltanea.starting-points/1'
GALLERY_FILE = 'starting-points.json'
LIBRARY_SCHEMA = 'simvltanea.public-demo/1'
FILE_SUFFIX = '.simvltanea.json'
FPS = 24
MAX_PANELS = 4
NAME_MAX = 80
# The Studio's filter defaults (browser.presence.js DEFAULT_SETTINGS), in the record's key order.
DEFAULT_FILTER_SETTINGS = {'attackSeconds': 1.2, 'curve': 'linear', 'tail': 0.12, 'gainDepth': 1, 'lowpassDepth': 1,
                           'brightnessDepth': 1, 'saturationDepth': 1, 'blurPx': 2}

# Each point: a file slug, a plain name, the relationship, one sentence on what to watch for, the
# seed (it sets the strips framing), the piece length in seconds, the panels as pool numbers, the
# public clip id at each of those numbers, and the rule the checker applies to the clips' facts.
STARTING_POINTS: tuple[dict, ...] = (
    {'slug': 'unison', 'name': 'Four loops of the same length, in unison', 'relationship': 'Unison',
     'description': 'Every loop lasts 134 frames, so all four turn around together, every pass.',
     'seed': 1, 'seconds': 134, 'loops': (59, 92, 105, 139),
     'clips': ('1627372b0d1f', '291bdf95f583', '2ecdef51cd66', '3c933e7db4e8'),
     'rule': {'kind': 'ratio', 'ratio': (1, 1, 1, 1)}},
    {'slug': 'two-against-three', 'name': 'Two loops, two against three', 'relationship': 'Two against three',
     'description': 'One loop lasts 3 s, the other 4.5 s: three turns against two, meeting every 9 s.',
     'seed': 2, 'seconds': 117, 'loops': (148, 70),
     'clips': ('3fbce81356aa', '1c6dd107d76f'),
     'rule': {'kind': 'ratio', 'ratio': (2, 3)}},
    {'slug': 'three-against-four', 'name': 'Two loops, three against four', 'relationship': 'Three against four',
     'description': 'One loop lasts 3 s, the other 4 s: four turns against three, meeting every 12 s.',
     'seed': 3, 'seconds': 120, 'loops': (239, 10),
     'clips': ('6fab38f948c0', '0356964df76c'),
     'rule': {'kind': 'ratio', 'ratio': (3, 4)}},
    {'slug': 'double-length', 'name': 'One loop twice as long as the other', 'relationship': 'One against two',
     'description': 'The short loop turns twice for every turn of the long one.',
     'seed': 4, 'seconds': 105, 'loops': (1, 16),
     'clips': ('0154c0986802', '04c50960be09'),
     'rule': {'kind': 'ratio', 'ratio': (1, 2)}},
    {'slug': 'slow-drift', 'name': 'Two loops one frame apart, drifting out of step and back',
     'relationship': 'Slow drift',
     'description': 'Loops of 72 and 73 frames slip one frame further apart each turn and meet again '
                    'after 219 s, the length of the piece.',
     'seed': 5, 'seconds': 219, 'loops': (309, 102),
     'clips': ('8d03b2414715', '2e0e64d35a29'),
     'rule': {'kind': 'drift'}},
    {'slug': 'shortest-and-longest', 'name': 'The shortest loop in the library beside the longest',
     'relationship': 'Shortest meets longest',
     'description': 'Under a second against seven: the short loop turns more than eight times for each long turn.',
     'seed': 6, 'seconds': 120, 'loops': (287, 268),
     'clips': ('8356ed30a9fe', '7b48c6de7b1d'),
     'rule': {'kind': 'extremes'}},
    {'slug': 'unrelated-lengths', 'name': 'Four loops of unrelated lengths', 'relationship': 'No common beat',
     'description': 'Lengths of 89, 97, 113 and 131 frames share no factor, so no two loops turn around '
                    'together again within the piece.',
     'seed': 7, 'seconds': 120, 'loops': (19, 39, 111, 37),
     'clips': ('057c9e2ba6e7', '0d674dcda512', '2fe38165e7e8', '0d418d83d874'),
     'rule': {'kind': 'unrelated'}},
    {'slug': 'opposites', 'name': 'Three loops with no mood, colour or shot size in common',
     'relationship': 'Opposites',
     'description': 'A close-up, a medium shot and a wide shot, sharing no palette colour and no mood.',
     'seed': 8, 'seconds': 120, 'loops': (24, 80, 384),
     'clips': ('0866a7f8952c', '2127855ad718', 'b1d546100c67'),
     'rule': {'kind': 'opposites'}},
    {'slug': 'close-ups-and-wide-shots', 'name': 'Close-ups beside wide shots', 'relationship': 'Near against far',
     'description': 'Panels alternate a close-up with a wide shot.',
     'seed': 9, 'seconds': 120, 'loops': (4, 3, 8, 10),
     'clips': ('0178f1a517d1', '0168d25af9b6', '0279e0c2bdfc', '0356964df76c'),
     'rule': {'kind': 'alternating_shots', 'shots': ('close_up', 'wide')}},
    {'slug': 'green-and-serene', 'name': 'Four green, serene loops together', 'relationship': 'Kindred',
     'description': 'Every loop has green in its palette and a serene mood: like beside like.',
     'seed': 10, 'seconds': 120, 'loops': (20, 50, 65, 94),
     'clips': ('05cb9ee25dd4', '106483cab904', '1ae92f217b36', '29b6842a2552'),
     'rule': {'kind': 'shared', 'palette': 'green', 'mood': 'serene'}},
    {'slug': 'canon', 'name': 'Four loops of one length in canon, each a quarter turn behind',
     'relationship': 'Canon',
     'description': 'The unison loops again, but each starts a quarter of its 134 frames after the one before, '
                    'so one turn passes from panel to panel.',
     'seed': 11, 'seconds': 134, 'loops': (59, 92, 105, 139),
     'clips': ('1627372b0d1f', '291bdf95f583', '2ecdef51cd66', '3c933e7db4e8'),
     'clocking': {'mode': 'sync', 'master_rate': '1', 'cycle_seconds': '67/12', 'ratios': ['1'], 'phases': 'even',
                  'drift': ['0']},
     'rule': {'kind': 'canon'}},
)


def composition_record(point: dict) -> dict:
    """The point as a full composition record, in the Studio's canonical key order.

    The record is checked by the composition reader (``simvltanea.authoring.composition_file``) before it is
    returned: a point the Studio would refuse, or would read as anything other than this record, raises
    instead of being written.
    """
    record = _record(point)
    current = normalize_composition(record)
    # Read as a current record (version 4, #285): the same fields, no own clips and no play mode. A starting point
    # plays the public library with its own clips, so it names neither and is written as version 2.
    if current != {'interaction': 0, 'clocking': None, **record, 'format': CURRENT_FORMAT, 'own_clips': None,
                   'mode': None}:
        raise ValueError(f"starting point {point['slug']!r} reads back as a different composition")
    return record


def _record(point: dict) -> dict:
    record = {'format': COMPOSITION_FORMAT, 'name': point['name'], 'seed': point['seed'], 'roll': 2,
              'mix': 's' + '.'.join(str(index) for index in point['loops']), 'builtin': False,
              'seconds': point['seconds'], 'loop': 'boomerang', 'evolve': False, 'filters': True,
              'filter_settings': dict(DEFAULT_FILTER_SETTINGS), 'volume': 70, 'muted_panels': []}
    if point.get('clocking'):
        record['clocking'] = dict(point['clocking'])
    return record


def file_name(point: dict) -> str:
    return f"{point['slug']}{FILE_SUFFIX}"


def _json(value) -> bytes:
    """The Studio's canonical bytes: JSON.stringify(value, null, 2) plus a final newline."""
    return (json.dumps(value, indent=2, ensure_ascii=False) + '\n').encode()


def composition_files() -> dict[str, bytes]:
    """Each point's composition file, keyed by its file name, in gallery order: the reader's canonical bytes."""
    files = {}
    for point in STARTING_POINTS:
        record = composition_record(point)
        data = _json(record)
        if data != composition_file_text(record).encode():
            raise ValueError(f"starting point {point['slug']!r} is not in the canonical file form")
        files[file_name(point)] = data
    return files


def gallery() -> dict:
    """The gallery the Studio stages as starting-points.json."""
    return {'format': GALLERY_FORMAT, 'library': LIBRARY_SCHEMA, 'points': [
        {'slug': point['slug'], 'relationship': point['relationship'], 'description': point['description'],
         'file': file_name(point), 'clips': list(point['clips']), 'composition': composition_record(point)}
        for point in STARTING_POINTS]}


def gallery_bytes() -> bytes:
    return _json(gallery())


def write_files(directory: Path) -> list[Path]:
    """Write every composition file into ``directory``; files already equal are left untouched."""
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    written = []
    for name, data in composition_files().items():
        target = directory / name
        if not target.is_file() or target.read_bytes() != data:
            target.write_bytes(data)
        written.append(target)
    return written


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--write', type=Path, required=True, help='directory to receive the composition files')
    args = parser.parse_args(argv)
    for path in write_files(args.write):
        print(path.name)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
