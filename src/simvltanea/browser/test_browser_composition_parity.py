"""Two readers of one format: the Studio's (browser.studio.js) and Python's (authoring.composition_file).

One table of composition files is fed to both. It holds every example in docs/COMPOSITION_FORMAT.md and the
Studio compositions guide, every earlier shape the format page says still opens (the fixtures under
fixtures/compositions: files, the list saved in browser storage and the records read from every address an
earlier Studio wrote), each starting point, and malformed files covering every rule the page lists, plus the
places where JavaScript and Python read JSON differently (one kind of number, NaN, depth, UTF-16 lengths and
key order). For every file the two readers must agree exactly: the same refusal message, or the same
normalised record and the same canonical bytes, compared as text.

The Studio runs in Node through subprocess_retry (docs/governance/TEST_CHILD_PROCESSES.md); no browser starts.
The table is built from the fixture and example directories, so a format version added later, with its
fixtures and examples, is covered without editing this file.
"""
from __future__ import annotations

import base64
import json
import re
import unittest
from pathlib import Path

from simvltanea import subprocess_retry as retry
from simvltanea.authoring import composition_file as reader

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
STUDIO = HERE / 'browser.studio.js'
CLOCKING = HERE / 'browser.clocking.js'
FIXTURES = ROOT / 'fixtures' / 'compositions'
STARTING_POINTS = ROOT / 'examples' / 'starting-points'
DOCS = (ROOT / 'docs' / 'COMPOSITION_FORMAT.md', ROOT / 'docs' / 'authoring' / 'STUDIO_COMPOSITIONS.md')
V1 = 'simvltanea.composition/1'
V2 = 'simvltanea.composition/2'
V3 = 'simvltanea.composition/3'
V4 = 'simvltanea.composition/4'
V5 = 'simvltanea.composition/5'
FINGERPRINTS = ['3232153dd27a4287f52a7e997e457d2c3e9697c39b5477178d4045ae23892056',
                '79ad279475686bbb4e7fb11d032586970cc0c2adef94dfb679daa54c694c6d31',
                'd7565aa8e0cd03b2cc7f1beba320fd69976405cfd04897515e8313dc7c59131b']

# The Studio's side: every case through parseCompositionFile (or normalizeComposition for a record read
# from a link), the record as JSON.stringify writes it and the canonical bytes of compositionFile.
NODE_SCRIPT = r'''
const S = require(process.argv[1]), C = require(process.argv[2]);
let input = '';
process.stdin.on('data', chunk => { input += chunk; }).on('end', async () => {
  const cases = JSON.parse(input), out = [];
  const answer = read => {
    try {
      const record = read();
      return {ok: true, record: JSON.stringify(record), file: S.compositionFile(record)};
    } catch (error) { return {ok: false, message: error.message}; }
  };
  for (const item of cases) {
    if (item.kind === 'text') out.push(answer(() => S.parseCompositionFile(item.value)));
    else if (item.kind === 'link') out.push(answer(() => S.normalizeComposition(item.value, {seedOptional: true})));
    else {
      // Open file: the size first, then File.text() (UTF-8, byte order mark dropped, bad bytes replaced).
      const file = new File([Buffer.from(item.value, 'base64')], 'composition.simvltanea.json');
      if (file.size > 64 * 1024) out.push({ok: false, message: 'This composition cannot be opened: the file is too large.'});
      else { const text = await file.text(); out.push(answer(() => S.parseCompositionFile(text))); }
    }
  }
  process.stdout.write(JSON.stringify({cases: out, defaults: S.COMPOSITION_V1_DEFAULTS, limits: S.COMPOSITION_V1_LIMITS,
    version: S.COMPOSITION_VERSION, format: S.COMPOSITION_FORMAT,
    clocking: {modes: C.MODES, keys: C.KEYS, defaults: C.DEFAULTS, limits: C.LIMITS, low: C.RATE_LOW, high: C.RATE_HIGH,
      list_max: C.LIST_MAX}}));
});
'''


def python_answer(kind: str, value) -> dict:
    """Python's side of one case, in the same shape as the Studio's."""
    try:
        if kind == 'text':
            record = reader.parse_composition_file(value)
        elif kind == 'link':
            record = reader.normalize_composition(value, seed_optional=True)
        else:
            record = reader.read_composition_bytes(base64.b64decode(value))
        # A record from a link without a seed reads, but only a record with one is a file.
        return {'ok': True, 'record': reader.stringify(record), 'file': reader.composition_file(record)}
    except reader.CompositionFileError as error:
        return {'ok': False, 'message': str(error)}


def record_text(**fields) -> str:
    return json.dumps({'format': V1, 'seed': 1, **fields})


def clocked(clocking, **fields) -> str:
    return json.dumps({'format': V2, 'seed': 1, **fields, 'clocking': clocking})


def raw_text(**fields) -> str:
    """The record with every character written as itself, not escaped."""
    return json.dumps({'format': V1, 'seed': 1, **fields}, ensure_ascii=False)


def doc_examples() -> list[tuple[str, str]]:
    found = []
    for doc in DOCS:
        for index, block in enumerate(re.findall(r'^```json\n(.*?)^```$', doc.read_text(encoding='utf-8'), re.M | re.S)):
            found.append((f'{doc.name} example {index + 1}', block))
    return found


def earlier_shapes() -> list[tuple[str, str, object]]:
    """Every fixture: files, entries of the saved list, and the records every earlier address read as."""
    cases = []
    for path in sorted(FIXTURES.glob('*.simvltanea.json')):
        cases.append((path.name, 'text', path.read_text(encoding='utf-8')))
    for path in sorted(FIXTURES.glob('*shelf*.json')):
        for entry in json.loads(json.loads(path.read_text(encoding='utf-8'))['value']):
            cases.append((f"{path.name}: {entry['name']}", 'text', json.dumps(entry, ensure_ascii=False)))
    for path in sorted(FIXTURES.glob('*links*.json')):
        for item in json.loads(path.read_text(encoding='utf-8'))['links']:
            cases.append((f"{path.name}: {item['link']} as a link", 'link', item['record']))
            cases.append((f"{path.name}: {item['link']} as a file", 'text', json.dumps(item['record'])))
    return cases


def malformed() -> list[tuple[str, str, object]]:
    """Every rule on the format page, its edges, and every place JavaScript and Python read JSON differently."""
    deep = 30000
    texts = [
        # The file.
        '', ' ', 'x' * 70000, '{', '[1,]', '{"format": "simvltanea.composition/1", "seed": 1,}', '﻿' + record_text(),
        'NaN', 'Infinity', record_text().replace('"seed": 1', '"seed": NaN'),
        record_text().replace('"seed": 1', '"seed": -Infinity'), "{'format': 1}",
        '[' * deep + ']' * deep, record_text().replace('"seed": 1', '"seed": 1, "name": ' + '[' * deep + ']' * deep),
        # Exactly at and just over 64 KiB, counted in UTF-16 code units as String.length does.
        record_text() + ' ' * (65536 - len(record_text())), record_text() + ' ' * (65537 - len(record_text())),
        raw_text(name='\U0001F600' * 20) + ' ' * (65536 - len(raw_text(name='\U0001F600' * 20)) - 20),
        raw_text(name='\U0001F600' * 20) + ' ' * (65536 - len(raw_text(name='\U0001F600' * 20)) - 19),
        # Not a record, not this format, its version.
        'null', '5', '"text"', 'true', '[]', '[{"format": "simvltanea.composition/1", "seed": 1}]',
        '{}', '{"format": 1}', '{"format": null}', '{"format": "other/1"}', '{"format": "simvltanea.compositions/1"}',
        *(json.dumps({'format': f'simvltanea.composition/{version}', 'seed': 1})
          for version in ('', '0', '01', '1.0', '-1', '1 ', ' 1', '1\n', '+1', 'one', '999999', '1234567', '2', '10')),
        json.dumps({'format': 'simvltanea.composition/' + 'x' * 100}),
        json.dumps({'format': 'simvltanea.composition/' + 'é' * 30 + '\U0001F600' * 5}),
        json.dumps({'format': 'simvltanea.composition/1 '}),
        '{"format": "other/1", "format": "simvltanea.composition/1", "seed": 2}',
        '{"format": "simvltanea.composition/1", "seed": 1, "seed": "one"}',
        # Unknown fields: all named, in UTF-16 order, each cut at 40 code units.
        record_text(extra=1), record_text(Name='x'), record_text(**{'b': 1, 'a': 1, 'Z': 1, '1': 1, '10': 1, '2': 1}),
        record_text(**{'￿': 1, '\U0001F600': 1, 'é': 1}), record_text(**{'k' * 100: 1}),
        record_text(**{'k' * 38 + '\U0001F600': 1}), record_text(**{'__proto__': 1}), record_text(**{'a"b\n\\': 1}),
        record_text(**{'\ud800': 1}), record_text(**{'constructor': 1, 'toString': 1}),
        # name
        record_text(name=5), record_text(name=None), record_text(name=['a']), record_text(name=''), record_text(name='Night'),
        record_text(name=' a'), record_text(name='a '), record_text(name='a  b'), record_text(name='a\tb'),
        record_text(name='a\nb'), record_text(name='a b'), record_text(name='a b'), record_text(name='﻿a'),
        record_text(name='a\u0085b'), record_text(name='a᠎b'), record_text(name='a​b'), record_text(name='a　'),
        record_text(name='café'), record_text(name='café'), record_text(name='Å'), record_text(name='x' * 80),
        record_text(name='x' * 81), record_text(name='\U0001F600' * 80), record_text(name='\U0001F600' * 81),
        record_text(name='\ud800'), record_text(name='a\udc00b'), record_text(name='Hold — three panels'),
        raw_text(name='\ud800'), raw_text(name='a\u2028b'), raw_text(name='cafe\u0301'), raw_text(name='\U0001F600' * 80),
        raw_text(name='\U0001F600' * 81), raw_text(name='Hold — three panels'), raw_text(**{'k' * 38 + '\U0001F600': 1}),
        raw_text(**{'\ud83d': 1, '\ude00': 1}), raw_text(format='simvltanea.composition/' + '\U0001F600' * 30),
        # seed
        json.dumps({'format': V1}), record_text(seed=None), record_text(seed=0), record_text(seed=4294967295),
        record_text(seed=4294967296), record_text(seed=-1), record_text(seed=1.5), record_text(seed='1'),
        record_text(seed=True), record_text(seed=False), record_text(seed=[1]),
        record_text().replace('"seed": 1', '"seed": 1.0'), record_text().replace('"seed": 1', '"seed": -0'),
        record_text().replace('"seed": 1', '"seed": -0.0'), record_text().replace('"seed": 1', '"seed": 1e2'),
        record_text().replace('"seed": 1', '"seed": 4294967295.0000001'),
        record_text().replace('"seed": 1', '"seed": 4294967295.000001'),
        record_text().replace('"seed": 1', '"seed": 1e400'), record_text().replace('"seed": 1', '"seed": 12345678901234567890'),
        record_text().replace('"seed": 1', '"seed": ' + '9' * 5000), record_text().replace('"seed": 1', '"seed": 1E0'),
        # roll
        record_text(roll=1), record_text(roll=2), record_text(roll=3), record_text(roll=0), record_text(roll='2'),
        record_text(roll=True), record_text(roll=None), record_text(roll=1.5),
        record_text().replace('"seed": 1', '"seed": 1, "roll": 2.0'),
        # mix
        record_text(mix=None), record_text(mix='s3.7.1'), record_text(mix='a2.0.4'), record_text(mix='s0'),
        record_text(mix='s03'), record_text(mix='s1.1'), record_text(mix='s1.01'), record_text(mix='S1'),
        record_text(mix='x1'), record_text(mix='s'), record_text(mix=''), record_text(mix='s1.'), record_text(mix='s.1'),
        record_text(mix='s1\n'), record_text(mix=' s1'), record_text(mix='s12345'), record_text(mix='s9999'),
        record_text(mix='s' + '.'.join(map(str, range(1, 13)))), record_text(mix='s' + '.'.join(map(str, range(1, 14)))),
        record_text(mix='s١'), record_text(mix=5), record_text(mix=['s1']), record_text(mix=False),
        # builtin, evolve, filters
        *(record_text(**{key: value}) for key in ('builtin', 'evolve', 'filters')
          for value in (True, False, 0, 1, 'true', None, [])),
        # seconds
        *(record_text(seconds=value) for value in (1, 600, 0, 601, -1, 1.5, '60', True, None)),
        record_text().replace('"seed": 1', '"seed": 1, "seconds": 600.0'),
        # loop
        *(record_text(loop=value) for value in ('boomerang', 'forward', 'Forward', 'back', '', None, 1, ['forward'])),
        # filter_settings
        *(record_text(filter_settings=value) for value in (
            None, [], 'x', 5, True, {}, {'curve': 'smooth'}, {'curve': 'Smooth'}, {'curve': 1}, {'curve': None},
            {'tail': 0.05}, {'tail': 0.5}, {'tail': 0.049999}, {'tail': 0.51}, {'attackSeconds': 0.1},
            {'attackSeconds': 0.09}, {'attackSeconds': 5}, {'attackSeconds': 5.01}, {'attackSeconds': '1'},
            {'blurPx': True}, {'blurPx': None}, {'blurPx': 2}, {'blurPx': 0}, {'gainDepth': 1e-7},
            {'gainDepth': 0.00001}, {'gainDepth': 0.000001}, {'gainDepth': 0.1 + 0.2}, {'saturationDepth': 1 / 3},
            {'lowpassDepth': -0.0}, {'brightnessDepth': 1.0000001}, {'x': 1}, {'x': 1, '5': 1}, {'b': 1, 'a': 1},
            {'toString': 1}, {'__proto__': 1}, {'constructor': 1}, {'hasOwnProperty': 1}, {'curve': 'smooth', 'zzz': 1},
            {'tail': 9, 'zzz': 1}, {'curve': 'x', 'tail': 9}, {'blurPx': 9, 'tail': 9},
            {'attackSeconds': 2.5, 'curve': 'smooth', 'tail': 0.3, 'gainDepth': 0.5, 'lowpassDepth': 0,
             'brightnessDepth': 0.25, 'saturationDepth': 0.75, 'blurPx': 1.5},
            {'blurPx': 1, 'curve': 'smooth', 'attackSeconds': 3})),
        record_text().replace('"seed": 1', '"seed": 1, "filter_settings": {"tail": NaN}'),
        record_text().replace('"seed": 1', '"seed": 1, "filter_settings": {"tail": 1e400}'),
        record_text().replace('"seed": 1', '"seed": 1, "filter_settings": {"gainDepth": 1.0, "blurPx": 2.0}'),
        record_text().replace('"seed": 1', '"seed": 1, "filter_settings": {"gainDepth": 5e-1}'),
        # volume
        *(record_text(volume=value) for value in (0, 70, 100, 101, -1, 50.5, '70', True, None)),
        record_text().replace('"seed": 1', '"seed": 1, "volume": 100.0'),
        # muted_panels
        *(record_text(muted_panels=value) for value in (
            [], [1], [1, 3], [12], list(range(1, 13)), [3, 1], [1, 1], [0], [13], [-1], [1.5], ['1'], [True], [None],
            [[1]], '1', 1, None, {}, list(range(1, 14)), [100])),
        record_text().replace('"seed": 1', '"seed": 1, "muted_panels": [1.0, 2]'),
        record_text().replace('"seed": 1', '"seed": 1, "muted_panels": [-0]'),
        record_text().replace('"seed": 1', '"seed": 1, "muted_panels": [1e21]'),
        record_text(mix='s1.2', muted_panels=[2]), record_text(mix='s1.2', muted_panels=[3]),
        record_text(mix='a2.0.4', muted_panels=[1, 2, 3]), record_text(mix='s4', muted_panels=[1, 2]),
        record_text(mix=None, muted_panels=[12]),
        # interaction
        *(record_text(interaction=value) for value in (0, 1, 40, 100, 101, -1, 50.5, '40', True, None)),
        record_text().replace('"seed": 1', '"seed": 1, "interaction": 100.0'),
        record_text().replace('"seed": 1', '"seed": 1, "interaction": -0'),
        # Several faults at once: the reader reports the first in its own order.
        record_text(name=5, roll=3, volume=101), record_text(volume=101, seconds=0, loop='x'),
        record_text(muted_panels=[3, 1], interaction=101, filter_settings=[]),
        json.dumps({'format': V1, 'seed': None, 'extra': 1, 'name': 5}),
    ]
    # Version 2: clocking, and a version 1 file that names it.
    texts += [
        record_text(clocking=None), record_text(clocking={'mode': 'sync'}), clocked(None), clocked({}),
        *(clocked(value) for value in (
            [], 'sync', 5, True, {'mode': 'off'}, {'mode': 'sync'}, {'mode': 'free'}, {'mode': 'Sync'}, {'mode': None},
            {'mode': 1}, {'extra': 1}, {'mode': 'sync', 'b': 1, 'a': 1}, {'mode': 'sync', 'k' * 50: 1},
            {'mode': 'sync', '__proto__': 1}, {'mode': 'sync', 'toString': 1},
            {'mode': 'off', 'master_rate': 'x'}, {'mode': 'off', 'ratios': ['1', '2', '3']},
            {'mode': 'off', 'drift': ['1/100']}, {'mode': 'sync', 'drift': ['1/100']}, {'mode': 'sync', 'drift': ['0', '0/5']},
            {'mode': 'free', 'drift': ['1/100', '-1/50']}, {'mode': 'free', 'drift': ['1/49']},
            {'mode': 'free', 'drift': ['0.02']}, {'mode': 'free', 'drift': [-0.02, 0.01]},
            {'mode': 'sync', 'master_rate': '3/2'}, {'mode': 'sync', 'master_rate': 1.5}, {'mode': 'sync', 'master_rate': 2},
            {'mode': 'sync', 'master_rate': '1/16'}, {'mode': 'sync', 'master_rate': '1/17'}, {'mode': 'sync', 'master_rate': '8'},
            {'mode': 'sync', 'master_rate': '8.001'}, {'mode': 'sync', 'master_rate': '0.0625'},
            {'mode': 'sync', 'master_rate': '2/1'}, {'mode': 'sync', 'master_rate': '4/2'}, {'mode': 'sync', 'master_rate': '1/0'},
            {'mode': 'sync', 'master_rate': '1.5/2'}, {'mode': 'sync', 'master_rate': '1/1001'},
            {'mode': 'sync', 'master_rate': '1001/1001'}, {'mode': 'sync', 'master_rate': '0.0001'},
            {'mode': 'sync', 'master_rate': '+1'}, {'mode': 'sync', 'master_rate': ' 1'}, {'mode': 'sync', 'master_rate': '1\n'},
            {'mode': 'sync', 'master_rate': '1e0'}, {'mode': 'sync', 'master_rate': True}, {'mode': 'sync', 'master_rate': None},
            {'mode': 'sync', 'master_rate': ['1']}, {'mode': 'sync', 'master_rate': '1234567890123'},
            {'mode': 'sync', 'master_rate': '\u0661'}, {'mode': 'sync', 'master_rate': 1e-7},
            {'mode': 'sync', 'cycle_seconds': '67/12'}, {'mode': 'sync', 'cycle_seconds': '1/4'},
            {'mode': 'sync', 'cycle_seconds': '1/5'}, {'mode': 'sync', 'cycle_seconds': 3600}, {'mode': 'sync', 'cycle_seconds': 3601},
            {'mode': 'sync', 'cycle_seconds': '0.25'}, {'mode': 'sync', 'cycle_seconds': '-4'},
            {'mode': 'sync', 'ratios': ['3/2', '2']}, {'mode': 'sync', 'ratios': []}, {'mode': 'sync', 'ratios': '1'},
            {'mode': 'sync', 'ratios': ['1'] * 12}, {'mode': 'sync', 'ratios': ['1'] * 13}, {'mode': 'sync', 'ratios': [1, '2', 0.5]},
            {'mode': 'sync', 'ratios': ['1', None]}, {'mode': 'sync', 'ratios': ['1/32']}, {'mode': 'sync', 'ratios': ['9']},
            {'mode': 'sync', 'ratios': ['8'], 'master_rate': '2'}, {'mode': 'sync', 'ratios': ['1', '8'], 'master_rate': '2'},
            {'mode': 'sync', 'ratios': ['1/16'], 'master_rate': '1/16'},
            {'mode': 'free', 'ratios': ['8'], 'drift': ['1/50']}, {'mode': 'free', 'ratios': ['1/16'], 'drift': ['-1/50']},
            {'mode': 'free', 'ratios': ['1', '1/16'], 'drift': ['0', '-1/1000']},
            {'mode': 'free', 'master_rate': '7/3', 'ratios': ['999/1000'], 'drift': ['7/997']},
            {'mode': 'free', 'master_rate': '1/3', 'ratios': ['1/7'], 'drift': ['-1/999']},
            # Rates that need rounding to the nearest millionth: in range, and out of it (the message names it).
            {'mode': 'free', 'master_rate': '997/991', 'ratios': ['983/977'], 'drift': ['1/971']},
            {'mode': 'free', 'master_rate': '991/124', 'ratios': ['983/977'], 'drift': ['1/971']},
            {'mode': 'free', 'master_rate': '1/16', 'ratios': ['977/983'], 'drift': ['-1/971']},
            {'mode': 'sync', 'phases': 'even'}, {'mode': 'sync', 'phases': 'Even'}, {'mode': 'sync', 'phases': ['0.25', '1/2']},
            {'mode': 'sync', 'phases': ['1']}, {'mode': 'sync', 'phases': ['999/1000']}, {'mode': 'sync', 'phases': [-0.0]},
            {'mode': 'sync', 'phases': ['-1/2']}, {'mode': 'sync', 'phases': []}, {'mode': 'sync', 'phases': 0},
            {'mode': 'sync', 'master_rate': 'x', 'ratios': []}, {'mode': 'x', 'master_rate': 'x'},
            {'mode': 'sync', 'master_rate': '2', 'cycle_seconds': '3/2', 'ratios': ['3/2', '1', '1/2', '1/4'],
             'phases': 'even', 'drift': ['0']})),
        clocked({'mode': 'sync', 'ratios': ['8'], 'master_rate': '2'}, mix='s1'),
        clocked({'mode': 'sync', 'ratios': ['1', '1', '9']}, mix='s1.2'),
        clocked({'mode': 'sync', 'ratios': ['1', '1', '9']}, mix='s1.2.3'),
        clocked({'mode': 'sync', 'ratios': ['1', '1/32']}, mix='s1'),
        clocked({'mode': 'sync'}, volume=101), clocked({'mode': 'x'}, mix='s1.1'),
        json.dumps({'format': V2, 'seed': 1, 'clocking': {'mode': 'sync', 'cycle_seconds': '67/12', 'phases': 'even'},
                    'interaction': 40, 'mix': 's59.92.105.139', 'name': 'Canon'}, ensure_ascii=False),
        '{"format": "simvltanea.composition/2", "seed": 1, "clocking": {"mode": "sync", "master_rate": 1.50}}',
        '{"format": "simvltanea.composition/2", "seed": 1, "clocking": {"mode": "sync", "master_rate": 2.0}}',
        '{"format": "simvltanea.composition/2", "seed": 1, "clocking": {"mode": "sync", "master_rate": 1e0}}',
        '{"format": "simvltanea.composition/2", "seed": 1, "clocking": {"mode": "sync", "master_rate": 1E-1}}',
        '{"format": "simvltanea.composition/2", "seed": 1, "clocking": {"mode": "sync", "ratios": [1.0, 2.50]}}',
    ]
    # Every version 1 case again as a version 2 file: the fields they share are read the same way.
    texts += [text.replace(f'"{V1}"', f'"{V2}"') for text in list(texts) if f'"{V1}"' in text]
    # And every version 2 case as a version 3 file (#239): version 3 only adds own_clips.
    texts += [text.replace(f'"{V2}"', f'"{V3}"') for text in list(texts) if f'"{V2}"' in text]
    # Own clips (version 3): files that open, and every way own_clips can be wrong.
    own = [
        {'mix': 's0.1.2', 'own_clips': FINGERPRINTS}, {'mix': 'a0.1', 'own_clips': FINGERPRINTS[:2], 'volume': 40},
        {'mix': 's0', 'own_clips': FINGERPRINTS[:1], 'muted_panels': [1], 'clocking': {'mode': 'sync'}},
        {'own_clips': None}, {'mix': 's0.1', 'own_clips': FINGERPRINTS[:2], 'muted_panels': [3]},
        {'mix': 's0.1', 'own_clips': [FINGERPRINTS[0], FINGERPRINTS[0]]}, {'mix': 's0', 'own_clips': []},
        {'mix': 's0', 'own_clips': FINGERPRINTS[0]}, {'mix': 's0', 'own_clips': [FINGERPRINTS[0].upper()]},
        {'mix': 's0', 'own_clips': [FINGERPRINTS[0][:63]]}, {'mix': 's0', 'own_clips': [FINGERPRINTS[0] + '\n']},
        {'mix': 's0', 'own_clips': [7]}, {'mix': 's0', 'own_clips': {'0': FINGERPRINTS[0]}},
        {'mix': '.'.join(['s0', *map(str, range(1, 13))]), 'own_clips': [f'{index:064x}' for index in range(13)]},
        {'own_clips': FINGERPRINTS}, {'mix': 's1.2.3', 'own_clips': FINGERPRINTS}, {'mix': 's0.1', 'own_clips': FINGERPRINTS},
        {'mix': 's0.2.1', 'own_clips': FINGERPRINTS}, {'mix': 's0.1.2', 'builtin': True, 'own_clips': FINGERPRINTS},
        {'mix': 's0.1.2', 'builtin': False, 'own_clips': FINGERPRINTS, 'name': 'Mine'},
    ]
    texts += [json.dumps({'format': V3, 'seed': 1, **fields}) for fields in own]
    texts += [json.dumps({'format': version, 'seed': 1, **own[0]}) for version in (V1, V2)]
    # And every version 3 case as a version 4 file (#285): version 4 only adds mode.
    texts += [text.replace(f'"{V3}"', f'"{V4}"') for text in list(texts) if f'"{V3}"' in text]
    # A play mode (version 4): files that open, and every way mode can be wrong.
    moded = [
        {'mode': 'sticky'}, {'mode': 'round_tags', 'mix': 's3.1.2', 'volume': 30}, {'mode': None},
        {'mode': 'phasing', 'clocking': {'mode': 'sync', 'ratios': ['1', '2']}}, {'mode': 'magnetic', 'name': 'Clusters'},
        {'mode': 5}, {'mode': ['sticky']}, {'mode': True}, {'mode': {}}, {'mode': ''}, {'mode': 'Sticky'},
        {'mode': 'sticky '}, {'mode': 'x' * 60}, {'mode': 'gravity'}, {'mode': 'sticky', 'builtin': True},
        {'mode': 'sticky', 'builtin': False}, {'mode': 'sticky', 'mix': 's0', 'own_clips': FINGERPRINTS[:1]},
        {'mode': 'sticky', 'volume': 101}, {'mode': '\u2028'},
    ]
    texts += [json.dumps({'format': V4, 'seed': 1, **fields}) for fields in moded]
    texts += [json.dumps({'format': version, 'seed': 1, 'mode': 'sticky'}) for version in (V1, V2, V3)]
    # And every version 4 case as a version 5 file (#287): version 5 only lets clocking be seeded.
    texts += [text.replace(f'"{V4}"', f'"{V5}"') for text in list(texts) if f'"{V4}"' in text]
    # Seeded clocking (version 5): files that open, every way it can be wrong, and earlier versions that refuse it.
    seeded = [
        {'mode': 'free', 'phases': 'seeded', 'drift': 'seeded'}, {'mode': 'sync', 'phases': 'seeded'},
        {'mode': 'free', 'drift': 'seeded', 'drift_max': '1/50'}, {'mode': 'free', 'drift': 'seeded', 'drift_max': 0.001},
        {'mode': 'free', 'drift': 'seeded', 'drift_max': '1/2000'}, {'mode': 'free', 'drift': 'seeded', 'drift_max': '1/49'},
        {'mode': 'free', 'drift': 'seeded', 'drift_max': 'seeded'}, {'mode': 'free', 'drift_max': '1/100'},
        {'mode': 'free', 'drift': ['1/100'], 'drift_max': '1/100'}, {'mode': 'sync', 'drift': 'seeded'},
        {'mode': 'free', 'phases': 'Seeded'}, {'mode': 'free', 'drift': ['seeded']}, {'mode': 'free', 'ratios': 'seeded'},
        {'mode': 'free', 'master_rate': '8', 'drift': 'seeded'}, {'mode': 'free', 'master_rate': '8', 'drift': 'seeded',
                                                                  'drift_max': '1/1000'},
        {'mode': 'free', 'master_rate': '1/16', 'drift': 'seeded'}, {'mode': 'off', 'phases': 'seeded'},
    ]
    texts += [json.dumps({'format': V5, 'seed': 1, 'clocking': clocking}) for clocking in seeded]
    texts += [json.dumps({'format': V5, 'seed': 1, 'mix': 's1.2', 'clocking': clocking}) for clocking in seeded]
    texts += [json.dumps({'format': version, 'seed': 1, 'clocking': clocking})
              for version in (V2, V3, V4) for clocking in seeded[:3]]
    cases = [(f'malformed {index}', 'text', text) for index, text in enumerate(texts)]
    # A value that is not text at all.
    cases += [('not text: number', 'text', 5), ('not text: null', 'text', None), ('not text: list', 'text', ['{}'])]
    # Records read from a link, which may name no seed.
    cases += [(f'link {index}', 'link', value) for index, value in enumerate((
        {'format': V1}, {'format': V1, 'seed': None}, {'format': V1, 'seed': 'x'}, {'format': V1, 'seed': -1},
        {'format': V1, 'seed': None, 'volume': 101}, [], None))]
    # Bytes as Open file reads them.
    full = (FIXTURES / 'studio-186-full.simvltanea.json').read_bytes()
    for label, data in (
            ('bytes: as written', full), ('bytes: byte order mark', b'\xef\xbb\xbf' + full),
            ('bytes: two byte order marks', b'\xef\xbb\xbf\xef\xbb\xbf' + full),
            ('bytes: malformed UTF-8 in the name', full.replace(b'Night window', b'Night \xff\xfe window')),
            ('bytes: truncated UTF-8 in the name', full.replace(b'Night window', b'Night \xe2\x80 window')),
            ('bytes: a lone surrogate encoded', full.replace(b'Night window', b'Night \xed\xa0\x80 window')),
            ('bytes: UTF-16', full.decode().encode('utf-16')), ('bytes: empty', b''),
            ('bytes: 64 KiB exactly', full + b' ' * (65536 - len(full))),
            ('bytes: 64 KiB and one', full + b' ' * (65537 - len(full))),
            ('bytes: over 64 KiB but fewer characters', full.replace(b'Night window', 'é'.encode() * 40) +
             b' ' * (65537 - len(full) - 40))):
        cases.append((label, 'bytes', base64.b64encode(data).decode()))
    return cases


def table() -> list[tuple[str, str, object]]:
    cases = [(name, 'text', text) for name, text in doc_examples()]
    cases += earlier_shapes()
    cases += [(path.name, 'text', path.read_text(encoding='utf-8')) for path in sorted(STARTING_POINTS.glob('*.simvltanea.json'))]
    return cases + malformed()


def studio_answers(cases):
    payload = json.dumps([{'kind': kind, 'value': value} for _, kind, value in cases])
    completed = retry.run(['node', '-e', NODE_SCRIPT, str(STUDIO), str(CLOCKING)], input=payload, capture_output=True, text=True,
                          timeout=300)
    if completed.returncode:
        raise AssertionError(completed.stderr)
    return json.loads(completed.stdout)


class ReaderParityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cases = table()
        cls.studio = studio_answers(cls.cases)

    def test_both_readers_give_the_same_answer_for_every_file(self):
        self.assertEqual(len(self.studio['cases']), len(self.cases))
        for (name, kind, value), studio in zip(self.cases, self.studio['cases']):
            with self.subTest(case=name):
                self.assertEqual(python_answer(kind, value), studio)

    def test_the_table_covers_what_it_claims(self):
        answers = self.studio['cases']
        by_name = {name: answer for (name, _, _), answer in zip(self.cases, answers)}
        # Every documented example opens; every starting point and earlier file opens and saves to its own bytes.
        # A fragment (a single field shown on its own) is in the table too; a whole record must open.
        examples = [name for name, block in doc_examples() if block.startswith('{')]
        self.assertGreaterEqual(len(examples), 4)
        self.assertTrue(all(by_name[name]['ok'] for name in examples), examples)
        points = sorted(STARTING_POINTS.glob('*.simvltanea.json'))
        self.assertGreaterEqual(len(points), 11)
        for path in points:
            self.assertEqual(by_name[path.name]['file'], path.read_text(encoding='utf-8'))
        for path in sorted(FIXTURES.glob('*.simvltanea.json')):
            self.assertTrue(by_name[path.name]['ok'], path.name)
        # Every refusal on the format page is given by some file in the table.
        doc = DOCS[0].read_text(encoding='utf-8')
        listed = re.findall(r'^\| (.+?\.) \|', doc.split('## Checked on load')[1], re.M)
        messages = {answer['message'] for answer in answers if not answer['ok']}
        for reason in listed:
            pattern = re.compile('^' + re.escape(reader.REFUSAL_PREFIX + reason).replace(re.escape('…'), '.+') + '$')
            self.assertTrue(any(pattern.match(message) for message in messages), reason)
        self.assertGreater(sum(answer['ok'] for answer in answers), 150)
        self.assertGreater(sum(not answer['ok'] for answer in answers), 400)
        # Version 2 is in the table: clocked files that open, and version 1 files that name clocking, refused.
        self.assertTrue(any(answer['ok'] and '"clocking":{' in answer['record'] for answer in answers))
        self.assertIn(reader.REFUSAL_PREFIX + 'unknown field "clocking".', messages)
        # Version 3 is in the table: files of own clips that open, and earlier versions that name them, refused.
        self.assertTrue(any(answer['ok'] and f'"format":"{V3}"' in answer['file'].replace(' ', '').replace('\n', '')
                            and '"own_clips"' in answer['file'] for answer in answers))
        self.assertIn(reader.REFUSAL_PREFIX + 'unknown field "own_clips".', messages)
        # Version 4 is in the table: files with a play mode that open, and earlier versions that name one, refused.
        self.assertTrue(any(answer['ok'] and f'"format":"{V4}"' in answer['file'].replace(' ', '').replace('\n', '')
                            and '"mode"' in answer['file'] for answer in answers))
        self.assertIn(reader.REFUSAL_PREFIX + 'unknown field "mode".', messages)
        # Version 5 is in the table: seeded clocking that opens, and earlier versions that refuse it.
        self.assertTrue(any(answer['ok'] and f'"format":"{V5}"' in answer['file'].replace(' ', '').replace('\n', '')
                            and '"seeded"' in answer['file'] for answer in answers))
        self.assertIn(reader.REFUSAL_PREFIX + 'unknown clocking setting "drift_max".', messages)

    def test_the_constants_are_the_studios(self):
        self.assertEqual(self.studio['version'], reader.COMPOSITION_VERSION)
        self.assertEqual(self.studio['format'], reader.COMPOSITION_FORMAT)
        defaults = json.loads(json.dumps(reader.COMPOSITION_V1_DEFAULTS, default=dict))
        self.assertEqual(defaults, self.studio['defaults'])
        limits = self.studio['limits']
        self.assertEqual(limits['seconds'], reader.COMPOSITION_V1_LIMITS['seconds'])
        self.assertEqual(limits['interaction'], reader.COMPOSITION_V1_LIMITS['interaction'])
        self.assertEqual({key: list(value) for key, value in reader.COMPOSITION_V1_LIMITS['filter_settings'].items()},
                         limits['filter_settings'])
        clocking = self.studio['clocking']
        self.assertEqual(clocking['modes'], list(reader.CLOCKING_MODES))
        self.assertEqual(clocking['keys'], list(reader.CLOCKING_KEYS))
        self.assertEqual(clocking['defaults'], json.loads(json.dumps(reader.CLOCKING_DEFAULTS, default=dict)))
        self.assertEqual(clocking['limits'], {key: list(value) for key, value in reader.CLOCKING_LIMITS.items()})
        self.assertEqual((clocking['low'], clocking['high'], clocking['list_max']),
                         (reader.RATE_LOW, reader.RATE_HIGH, reader.CLOCKING_LIST_MAX))


if __name__ == '__main__':
    unittest.main()
