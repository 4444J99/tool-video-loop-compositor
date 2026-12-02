"""The Python composition reader against the written format, without the Studio.

docs/COMPOSITION_FORMAT.md defines the file. These tests hold ``composition_file`` to the page itself: every
field and filter setting the page documents is one the reader handles, with the page's defaults and limits;
every refusal the page lists is given word for word; the version rule; the canonical bytes; every earlier
shape under fixtures/compositions; and the starting points. Agreement with the Studio's own reader, file by
file, is test_browser_composition_parity.py.
"""
from __future__ import annotations

import json
import re
import unittest
from fractions import Fraction
from pathlib import Path

from simvltanea.authoring import composition_file as reader
from simvltanea.browser import browser_starting_points as starting_points

ROOT = Path(__file__).resolve().parents[3]
DOC = ROOT / 'docs' / 'COMPOSITION_FORMAT.md'
FIXTURES = ROOT / 'fixtures' / 'compositions'
STARTING_POINTS = ROOT / 'examples' / 'starting-points'
V1 = 'simvltanea.composition/1'
CURRENT = reader.COMPOSITION_FORMAT
# What a record without own clips is written as: version 3 (#239) only adds own_clips.
V2 = 'simvltanea.composition/2'
V3 = 'simvltanea.composition/3'
V4 = 'simvltanea.composition/4'
FINGERPRINTS = ['3232153dd27a4287f52a7e997e457d2c3e9697c39b5477178d4045ae23892056',
                '79ad279475686bbb4e7fb11d032586970cc0c2adef94dfb679daa54c694c6d31']
TYPES = {'object or `null`': dict, 'list of text': list, 'text': str, 'whole number': int, '`true` or `false`': bool, 'object': dict, 'list of whole numbers': list,
         'number': (int, float)}


def table_rows(table: str) -> list[list[str]]:
    return [[cell.strip() for cell in line.strip().strip('|').split('|')] for line in table.splitlines()
            if line.startswith('| `')]


def field_rows(doc: str) -> tuple[list[list[str]], list[list[str]]]:
    """The rows of the current version's field table and of the filter settings table, cell by cell."""
    fields, settings = doc.split(f'## Fields (version {reader.COMPOSITION_VERSION})')[1].split('`filter_settings`:\n')
    settings = settings.split('\n#')[0]
    return table_rows(fields), table_rows(settings)


def clocking_rows(doc: str) -> list[list[str]]:
    """The rows of the clocking settings table."""
    return table_rows(doc.split('### `clocking`')[1].split('\n## ')[0])


def refuse(test: unittest.TestCase, text_or_record, reason: str, *, record: bool = False):
    with test.assertRaises(reader.CompositionFileError) as caught:
        (reader.normalize_composition if record else reader.parse_composition_file)(text_or_record)
    test.assertEqual(str(caught.exception), f'{reader.REFUSAL_PREFIX}{reason}.')
    test.assertEqual(caught.exception.reason, reason)


class DocumentedFieldTests(unittest.TestCase):
    """A field the page documents and the reader does not handle fails here."""

    def setUp(self):
        self.doc = DOC.read_text(encoding='utf-8')
        self.fields, self.settings = field_rows(self.doc)

    def test_the_page_documents_the_current_version(self):
        self.assertIn(f'The current\nversion is **{reader.COMPOSITION_VERSION}**.', self.doc)
        self.assertEqual(reader.COMPOSITION_FORMAT, f'simvltanea.composition/{reader.COMPOSITION_VERSION}')

    def test_every_documented_field_is_a_field_the_reader_handles_in_the_same_order(self):
        documented = [row[0].strip('`') for row in self.fields]
        self.assertEqual(documented, list(reader.COMPOSITION_KEYS))
        self.assertEqual([row[0].strip('`') for row in self.settings], list(reader.FILTER_SETTING_KEYS))

    def test_every_documented_field_reads_its_type_and_documented_default(self):
        defaults = reader.COMPOSITION_V1_DEFAULTS
        sparse = reader.normalize_composition({'format': CURRENT, 'seed': 1})
        for name, kind, _meaning, _limits, default in (row[:5] for row in self.fields):
            key = name.strip('`')
            with self.subTest(field=key):
                expected_type = next((value for label, value in TYPES.items() if kind.startswith(label)), None)
                self.assertIsNotNone(expected_type, kind)
                if default == 'required':
                    self.assertIn(key, ('format', 'seed'))
                    continue
                value = sparse[key]
                if value is not None:
                    self.assertIsInstance(value, expected_type)
                literal = re.match(r'`([^`]*)`|(\d+)', default)
                if key == 'filter_settings':
                    self.assertEqual(default, 'all defaults')
                elif literal is None:
                    self.fail(f'{key}: no default in {default!r}')
                elif literal[1] is not None:
                    word = literal[1]
                    self.assertEqual(json.loads(word) if word in ('""', '[]', 'null', 'true', 'false') else word, value)
                else:
                    self.assertEqual(int(literal[2]), value)
                self.assertEqual(json.loads(json.dumps(defaults.get(key), default=dict)), json.loads(json.dumps(value)))
                # The documented default, written out, reads as the same record.
                self.assertEqual(reader.normalize_composition({'format': CURRENT, 'seed': 1, key: value}), sparse)

    def test_every_documented_filter_setting_has_the_documented_limits_and_default(self):
        for name, kind, _meaning, limits, default in (row[:5] for row in self.settings):
            key = name.strip('`')
            with self.subTest(setting=key):
                expected = reader.COMPOSITION_V1_DEFAULTS['filter_settings'][key]
                if key == 'curve':
                    self.assertEqual((kind, limits, default), ('text', '`linear` or `smooth`', f'`{expected}`'))
                    continue
                low, high = reader.COMPOSITION_V1_LIMITS['filter_settings'][key]
                self.assertEqual(kind, 'number')
                self.assertEqual(limits, f'{low:g} to {high:g}')
                self.assertEqual(default, f'{expected:g}')
                for value, opens in ((low, True), (high, True), (low - 0.001, False), (high + 0.001, False)):
                    record = {'format': V1, 'seed': 1, 'filter_settings': {key: value}}
                    if opens:
                        self.assertEqual(reader.normalize_composition(record)['filter_settings'][key], value)
                    else:
                        refuse(self, record, f'the filter setting {key} is out of range', record=True)

    def test_every_documented_clocking_setting_is_one_the_reader_handles(self):
        rows = clocking_rows(self.doc)
        self.assertEqual([row[0].strip('`') for row in rows], list(reader.CLOCKING_KEYS))
        for name, _kind, _meaning, limits, default in (row[:5] for row in rows):
            key = name.strip('`')
            with self.subTest(setting=key):
                expected = reader.CLOCKING_DEFAULTS[key]
                written = json.dumps(list(expected)) if isinstance(expected, tuple) else expected
                self.assertEqual(default, f'`{written}`'.replace('", "', '","'))
                if key == 'mode':
                    self.assertEqual(limits, ', '.join(f'`{mode}`' for mode in ('off', 'sync')) + ' or `free`')
                    continue
                low, high, *open_high = reader.CLOCKING_LIMITS[key]
                self.assertTrue(limits.startswith(f'{low} to {high}'), limits)
                self.assertEqual(bool(open_high), '1 not included' in limits)
                # Each bound opens; just past it is refused.
                below, above = Fraction(low) - Fraction(1, 1000), Fraction(high) + Fraction(1, 1000)
                for value, opens in ((low, True), (high, not open_high), (str(below), False), (str(above), False)):
                    clocking = {'mode': 'free', key: [value] if isinstance(expected, tuple) else value}
                    if key == 'drift_max':                  # read only beside a seeded drift (version 5)
                        clocking['drift'] = reader.SEEDED
                    record = {'format': CURRENT, 'seed': 1, 'mix': 's1', 'clocking': clocking}
                    if opens:
                        self.assertIsNotNone(reader.normalize_composition(record)['clocking'])
                    else:
                        refuse(self, record, f'the clocking setting {key} is out of range', record=True)

    def test_the_documented_whole_number_limits_are_the_readers(self):
        limits = {row[0].strip('`'): row[3] for row in self.fields}
        self.assertEqual(limits['seconds'], f"1 to {reader.COMPOSITION_V1_LIMITS['seconds']}")
        self.assertEqual(limits['volume'], f"0 to {reader.COMPOSITION_V1_LIMITS['volume']}")
        self.assertEqual(limits['interaction'], f"0 to {reader.COMPOSITION_V1_LIMITS['interaction']}")
        self.assertEqual(limits['seed'], f'0 to {reader.SEED_MAX}')
        self.assertIn(f'at most {reader.COMPOSITION_NAME_MAX} characters', limits['name'])

    def test_the_page_names_the_python_reader_and_the_command(self):
        self.assertIn('../src/simvltanea/authoring/composition_file.py', self.doc)
        self.assertIn('independent-loop-compositor composition check', self.doc)


# One input per refusal the page lists, in the page's order.
REFUSALS = [
    5, 'x' * 70000, '{', 'null', '{"format": "other/1"}', '{"format": "simvltanea.composition/0"}',
    json.dumps({'format': f'simvltanea.composition/{reader.COMPOSITION_VERSION + 1}', 'seed': 1}),
    *(json.dumps({'format': V1, 'seed': 1, **fields}) for fields in (
        {'extra': 1}, {'name': 5}, {'name': 'a\nb'}, {'seed': None}, {'roll': 3}, {'mix': 's1.1'}, {'builtin': 1},
        {'evolve': 'no'}, {'filters': None}, {'seconds': 601}, {'loop': 'back'}, {'filter_settings': []},
        {'filter_settings': {'x': 1}}, {'filter_settings': {'tail': 0.51}}, {'volume': 101},
        {'muted_panels': [3, 1]}, {'mix': 's1.2', 'muted_panels': [3]}, {'interaction': 101})),
    *(json.dumps({'format': CURRENT, 'seed': 1, 'clocking': clocking}) for clocking in (
        [], {'mode': 'sync', 'x': 1}, {'mode': 'on'}, {'mode': 'sync', 'ratios': ['9']},
        {'mode': 'sync', 'drift': ['1/100']}, {'mode': 'sync', 'master_rate': '8', 'ratios': ['1', '2']})),
    *(json.dumps({'format': CURRENT, 'seed': 1, **fields}) for fields in (
        {'mix': 's0.1', 'own_clips': [FINGERPRINTS[0], FINGERPRINTS[0]]}, {'mix': 's1.2', 'own_clips': FINGERPRINTS},
        {'mix': 's0', 'builtin': True, 'own_clips': FINGERPRINTS[:1]})),
    *(json.dumps({'format': CURRENT, 'seed': 1, **fields}) for fields in (
        {'mode': 5}, {'mode': 'gravity'}, {'mode': 'sticky', 'builtin': True},
        {'mix': 's0', 'own_clips': FINGERPRINTS[:1], 'mode': 'sticky'})),
]
# drift_max beside a drift that is not seeded: its reason follows "out of range" on the page.
REFUSALS.insert(next(index for index, text in enumerate(REFUSALS) if isinstance(text, str) and '"sync", "drift"' in text),
                json.dumps({'format': CURRENT, 'seed': 1, 'clocking': {'mode': 'free', 'drift_max': '1/100'}}))


class RefusalTests(unittest.TestCase):
    def test_every_refusal_on_the_page_word_for_word(self):
        doc = DOC.read_text(encoding='utf-8')
        documented = re.findall(r'^\| (.+?\.) \|', doc.split('## Checked on load')[1], re.M)
        self.assertEqual(len(documented), len(REFUSALS))
        for value, listed in zip(REFUSALS, documented):
            with self.subTest(reason=listed):
                with self.assertRaises(reader.CompositionFileError) as caught:
                    reader.parse_composition_file(value)
                pattern = '^' + re.escape(listed).replace(re.escape('…'), '.+') + '$'
                self.assertRegex(caught.exception.reason + '.', pattern)
                self.assertNotIn('\n', str(caught.exception))

    def test_version_is_read_before_any_field(self):
        self.assertEqual(reader.composition_version({'format': V1, 'anything': 'unread'}), 1)
        self.assertEqual(reader.composition_version({'format': CURRENT}), reader.COMPOSITION_VERSION)
        for version in (str(reader.COMPOSITION_VERSION + 1), '10', '999999'):
            refuse(self, {'format': f'simvltanea.composition/{version}', 'x': 1},
                   f'it was made by a newer Studio (simvltanea.composition/{version})', record=True)
        for version in ('0', '01', '1.0', '', '-1', '1234567', '1 '):
            fmt = f'simvltanea.composition/{version}'
            refuse(self, {'format': fmt}, f'unknown format {json.dumps(fmt)}', record=True)
        refuse(self, {'format': 'simvltanea.compositions/1'}, 'it is not a SIMVLTANEA composition', record=True)
        refuse(self, ['simvltanea.composition/1'], 'it is not a composition record', record=True)

    def test_json_is_read_as_javascript_reads_it(self):
        base = '{"format": "simvltanea.composition/1", "seed": %s}'
        self.assertEqual(reader.parse_composition_file(base % '1.0')['seed'], 1)
        self.assertIsInstance(reader.parse_composition_file(base % '1.0')['seed'], int)
        self.assertEqual(reader.parse_composition_file(base % '-0')['seed'], 0)
        for text in ('NaN', 'Infinity', '-Infinity'):
            refuse(self, base % text, 'it is not valid JSON')
        for text in ('true', '1e400', '9' * 5000, '4294967296', '1.5', '"1"'):
            refuse(self, base % text, 'the seed must be a whole number from 0 to 4294967295')
        refuse(self, '﻿' + base % '1', 'it is not valid JSON')
        deep = '[' * 30000 + ']' * 30000
        refuse(self, deep, 'it is not a composition record')
        refuse(self, '{"format": "simvltanea.composition/1", "seed": 1, "name": %s}' % deep, 'the name must be text')
        # Booleans are not numbers and numbers are not booleans.
        refuse(self, json.dumps({'format': V1, 'seed': 1, 'roll': True}), 'the roll version must be 1 or 2')
        refuse(self, json.dumps({'format': V1, 'seed': 1, 'builtin': 1}), 'builtin must be true or false')
        refuse(self, json.dumps({'format': V1, 'seed': 1, 'muted_panels': [True]}),
               'the muted panels must be distinct panel numbers from 1 to 12, in ascending order')
        # Unknown names are sorted by UTF-16 code unit and an array-index key leads Object.keys.
        refuse(self, json.dumps({'format': V1, 'seed': 1, '￿': 1, '\U0001F600': 1}),
               'unknown field "\U0001F600", "￿"')
        refuse(self, json.dumps({'format': V1, 'seed': 1, 'filter_settings': {'x': 1, '5': 1}}),
               'unknown filter setting "5"')
        refuse(self, json.dumps({'format': V1, 'seed': 1, 'filter_settings': {'toString': 1}}),
               'unknown filter setting "toString"')

    def test_the_size_limit_counts_utf16_code_units(self):
        text = json.dumps({'format': V1, 'seed': 1, 'name': '\U0001F600' * 20}, ensure_ascii=False)
        fits = text + ' ' * (65536 - len(text) - 20)  # 20 code points, 40 code units
        self.assertEqual(reader.parse_composition_file(fits)['seed'], 1)
        refuse(self, fits + ' ', 'the file is too large')


class FileTests(unittest.TestCase):
    def test_canonical_bytes_are_stable_and_leave_interaction_out_at_zero(self):
        sparse = {'format': V1, 'seed': 9, 'volume': 55}
        text = reader.composition_file(sparse)
        self.assertEqual(text, reader.composition_file(sparse))
        self.assertEqual(reader.composition_file(reader.parse_composition_file(text)), text)
        self.assertTrue(text.endswith('}\n'))
        # Without own clips or a play mode the file is version 2, as the Studio writes it.
        self.assertEqual(json.loads(text)['format'], V2)
        self.assertEqual(list(json.loads(text)), [key for key in reader.COMPOSITION_KEYS
                                                  if key not in ('interaction', 'clocking', 'own_clips', 'mode')])
        listening = reader.composition_file({**sparse, 'interaction': 40})
        self.assertEqual(list(json.loads(listening))[-1], 'interaction')
        clocked = reader.composition_file({**sparse, 'format': CURRENT, 'mix': 's1.2.3',
                                           'clocking': {'mode': 'sync', 'ratios': [1.5, '2/1'], 'phases': 'even'}})
        self.assertEqual(json.loads(clocked)['clocking'], {'mode': 'sync', 'master_rate': '1', 'cycle_seconds': '4',
                                                           'ratios': ['3/2', '2'], 'phases': 'even', 'drift': ['0']})
        # Clocking whose mode is off is no clocking, and the file leaves it out.
        self.assertNotIn('clocking', json.loads(reader.composition_file({**sparse, 'format': CURRENT,
                                                                         'clocking': {'mode': 'off'}})))

    def test_clocking_rates_are_exact_and_checked_against_the_panel_count(self):
        # A rate needing a denominator above one million is rounded to the nearest millionth; others stay exact.
        clocking = {'mode': 'free', 'master_rate': '997/991', 'ratios': ['983/977'], 'drift': ['1/971']}
        rate = reader.clock_rates(reader.normalize_clocking(clocking, 1), 1)[0]
        exact = Fraction(997, 991) * Fraction(983, 977) * (1 + Fraction(1, 971))
        self.assertGreater(exact.denominator, 1_000_000)
        self.assertEqual(1_000_000 % rate.denominator, 0)
        self.assertLessEqual(abs(rate - exact), Fraction(1, 2_000_000))
        small = {'mode': 'free', 'master_rate': '7/3', 'ratios': ['999/1000'], 'drift': ['7/997']}
        self.assertEqual(reader.clock_rates(reader.normalize_clocking(small, 1), 1)[0],
                         Fraction(7, 3) * Fraction(999, 1000) * (1 + Fraction(7, 997)))
        high = {'mode': 'sync', 'ratios': ['1', '1', '9']}
        refuse(self, {'format': CURRENT, 'seed': 1, 'clocking': high}, 'the clocking setting ratios is out of range',
               record=True)
        fast = {'mode': 'sync', 'master_rate': '4', 'ratios': ['1', '1', '4']}
        self.assertIsNotNone(reader.normalize_composition({'format': CURRENT, 'seed': 1, 'mix': 's1.2', 'clocking': fast}))
        refuse(self, {'format': CURRENT, 'seed': 1, 'mix': 's1.2.3', 'clocking': fast},
               'panel 3 would play at rate 16, outside 1/16 to 8', record=True)
        refuse(self, {'format': CURRENT, 'seed': 1, 'clocking': fast}, 'panel 3 would play at rate 16, outside 1/16 to 8',
               record=True)
        # A version 1 file has no clocking field.
        refuse(self, {'format': V1, 'seed': 1, 'clocking': {'mode': 'sync'}}, 'unknown field "clocking"', record=True)
        self.assertIsNone(reader.normalize_composition({'format': V1, 'seed': 1})['clocking'])

    def test_files_written_by_earlier_studios_open_and_save_to_their_own_bytes(self):
        paths = sorted(FIXTURES.glob('*.simvltanea.json'))
        self.assertGreaterEqual(len(paths), 5)
        for path in paths:
            with self.subTest(fixture=path.name):
                text = path.read_text(encoding='utf-8')
                record = reader.read_composition_bytes(path.read_bytes())
                self.assertEqual(record, reader.parse_composition_file(text))
                again = reader.composition_file(record)
                self.assertEqual(reader.parse_composition_file(again), record)
                if 'sparse' not in path.name:
                    # Saved again, a version 1 file is the same bytes as a version 2 file; a version 3 file
                    # (own clips) keeps its own bytes.
                    self.assertEqual(again, text.replace(f'"{V1}"', f'"{V2}"'))
        full = reader.parse_composition_file((FIXTURES / 'studio-186-full.simvltanea.json').read_text(encoding='utf-8'))
        self.assertEqual((full['name'], full['mix'], full['muted_panels'], full['filter_settings']['attackSeconds'],
                          full['interaction']), ('Night window', 's5.3.11', [1, 3], 2.5, 0))

    def test_saved_list_entries_and_link_records_open(self):
        shelf = json.loads((FIXTURES / 'studio-186-shelf.json').read_text(encoding='utf-8'))
        names = [reader.normalize_composition(entry)['name'] for entry in json.loads(shelf['value'])]
        self.assertEqual(names, ['First roll', 'Hold — three panels', 'Night window'])
        for name in ('studio-links.json', 'studio-219-links.json'):
            for item in json.loads((FIXTURES / name).read_text(encoding='utf-8'))['links']:
                with self.subTest(link=item['link']):
                    self.assertEqual(reader.normalize_composition(item['record'], seed_optional=True),
                                     {'interaction': 0, **item['record'], 'format': CURRENT, 'clocking': None,
                                      'own_clips': None, 'mode': None})

    def test_bytes_are_read_as_open_file_reads_them(self):
        full = (FIXTURES / 'studio-186-full.simvltanea.json').read_bytes()
        record = reader.read_composition_bytes(full)
        self.assertEqual(reader.read_composition_bytes(b'\xef\xbb\xbf' + full), record)
        self.assertEqual(reader.read_composition_bytes(full.replace(b'Night window', b'Night \xff window'))['name'],
                         'Night � window')
        with self.assertRaises(reader.CompositionFileError) as caught:
            reader.read_composition_bytes(full + b' ' * (65537 - len(full)))
        self.assertEqual(caught.exception.reason, 'the file is too large')

    def test_json_is_written_as_javascript_writes_it(self):
        cases = {1.2: '1.2', 1e-7: '1e-7', 0.000001: '0.000001', 1e21: '1e+21', 1.5e300: '1.5e+300', -0.0: '0',
                 2.0: '2', 0.1 + 0.2: '0.30000000000000004', 2 ** 60: '1152921504606847000', -3.5e-9: '-3.5e-9'}
        for value, text in cases.items():
            self.assertEqual(reader.stringify(value), text)
        self.assertEqual(reader.stringify({'5': 'a \ud800\x01"\\', 'a': [], 'b': {}}),
                         '{"5":"a \\ud800\\u0001\\"\\\\","a":[],"b":{}}')


class OwnClipsTests(unittest.TestCase):
    """Version 3 (#239): own clips by fingerprint, read and written as the Studio does."""

    def test_own_clips_are_version_3_and_earlier_versions_know_none(self):
        record = {'format': CURRENT, 'seed': 7, 'mix': 'a0.1', 'own_clips': FINGERPRINTS}
        text = reader.composition_file(record)
        written = json.loads(text)
        self.assertEqual((written['format'], written['own_clips'], list(written)[-1]), (V3, FINGERPRINTS, 'own_clips'))
        self.assertEqual(reader.composition_file(reader.parse_composition_file(text)), text)
        self.assertEqual(reader.own_mix('s', 3), 's0.1.2')
        for version in (V1, V2):
            refuse(self, {**record, 'format': version}, 'unknown field "own_clips"', record=True)
            self.assertIsNone(reader.normalize_composition({'format': version, 'seed': 1})['own_clips'])
        self.assertIsNone(reader.normalize_composition({'format': CURRENT, 'seed': 1, 'own_clips': None})['own_clips'])
        for clips in ([], ['A' * 64], FINGERPRINTS[0], [FINGERPRINTS[0] + '\n'], FINGERPRINTS * 7):
            refuse(self, {**record, 'mix': 's0', 'own_clips': clips},
                   'the own clips must be 1 to 12 distinct fingerprints of 64 hex digits', record=True)
        refuse(self, {'format': CURRENT, 'seed': 1, 'own_clips': FINGERPRINTS},
               'the panels of own clips must be numbered from 0, one per clip, like s0.1.2', record=True)


class PlayModeTests(unittest.TestCase):
    """Version 4 (#285): the play mode that chooses the public library's clips."""

    def test_a_play_mode_is_version_4_and_earlier_versions_know_none(self):
        from simvltanea.authoring.play_presets import PRESET_TABLE
        self.assertEqual(reader.PLAY_MODES, tuple(PRESET_TABLE))
        record = {'format': CURRENT, 'seed': 7, 'mode': 'round_tags'}
        text = reader.composition_file(record)
        written = json.loads(text)
        self.assertEqual((written['format'], written['mode'], list(written)[-1]), (V4, 'round_tags', 'mode'))
        self.assertEqual(reader.composition_file(reader.parse_composition_file(text)), text)
        for version in (V1, V2, V3):
            refuse(self, {**record, 'format': version}, 'unknown field "mode"', record=True)
            self.assertIsNone(reader.normalize_composition({'format': version, 'seed': 1})['mode'])
        self.assertIsNone(reader.normalize_composition({**record, 'format': V4, 'mode': None})['mode'])
        self.assertIsNone(reader.normalize_composition({'format': CURRENT, 'seed': 1, 'mode': None})['mode'])
        # Without a play mode a current record keeps the bytes of version 2 (or 3 with own clips).
        self.assertEqual(json.loads(reader.composition_file({**record, 'mode': None}))['format'], V2)
        for mode in PRESET_TABLE:
            self.assertEqual(reader.normalize_composition({**record, 'mode': mode})['mode'], mode)
        for value, reason in ((['sticky'], 'the play mode must be text'), ('Sticky', 'unknown play mode "Sticky"'),
                              ('x' * 50, f'unknown play mode "{"x" * 39}')):
            refuse(self, {**record, 'mode': value}, reason, record=True)
        refuse(self, {**record, 'builtin': True}, 'the built-in loops have no play mode', record=True)
        refuse(self, {**record, 'mix': 's0', 'own_clips': FINGERPRINTS[:1]},
               'a composition of own clips has no play mode', record=True)


class SeededClockingTests(unittest.TestCase):
    """Version 5 (#287): seeded phases and drift, kept as written and checked for every seed."""

    def test_seeded_clocking_is_version_5_and_earlier_versions_refuse_it(self):
        clocking = {'mode': 'free', 'phases': 'seeded', 'drift': 'seeded'}
        record = {'format': CURRENT, 'seed': 31, 'mix': 's1.2', 'clocking': clocking}
        text = reader.composition_file(record)
        written = json.loads(text)
        self.assertEqual((written['format'], written['clocking']['drift_max']), (CURRENT, '1/200'))
        self.assertEqual(reader.composition_file(reader.parse_composition_file(text)), text)
        self.assertTrue(reader.is_seeded(written['clocking']))
        for version in (V2, V3, V4):
            refuse(self, {**record, 'format': version}, 'the clocking setting phases is out of range', record=True)
            refuse(self, {**record, 'format': version, 'clocking': {'mode': 'free', 'drift': 'seeded'}},
                   'the clocking setting drift is out of range', record=True)
            refuse(self, {**record, 'format': version, 'clocking': {'mode': 'free', 'drift_max': '1/100'}},
                   'unknown clocking setting "drift_max"', record=True)
        refuse(self, {**record, 'clocking': {'mode': 'free', 'drift_max': '1/100'}}, 'drift_max needs seeded drift', record=True)
        refuse(self, {**record, 'clocking': {'mode': 'sync', 'drift': 'seeded'}}, 'sync clocking cannot drift', record=True)
        refuse(self, {**record, 'clocking': {'mode': 'free', 'master_rate': '8', 'drift': 'seeded'}},
               'panel 1 would play at rate 201/25, outside 1/16 to 8', record=True)
        # Seeded phases alone need no drift_max; written clocking keeps version 2.
        self.assertNotIn('drift_max', reader.normalize_composition({**record, 'clocking': {'mode': 'sync', 'phases': 'seeded'}})['clocking'])
        self.assertEqual(json.loads(reader.composition_file({**record, 'clocking': {'mode': 'sync', 'phases': ['0']}}))['format'], V2)


class StartingPointTests(unittest.TestCase):
    def test_every_starting_point_is_checked_by_the_reader_and_written_in_its_canonical_form(self):
        files = starting_points.composition_files()
        self.assertEqual(len(files), len(starting_points.STARTING_POINTS))
        self.assertGreaterEqual(len(files), 11)
        for name, data in files.items():
            with self.subTest(point=name):
                self.assertEqual(data, (STARTING_POINTS / name).read_bytes())
                self.assertEqual(data.decode(), reader.composition_file(reader.read_composition_bytes(data)))

    def test_a_starting_point_the_studio_would_refuse_is_never_written(self):
        broken = dict(starting_points.STARTING_POINTS[0], loops=(59, 59, 105, 139))
        with self.assertRaisesRegex(reader.CompositionFileError, 'distinct loop numbers'):
            starting_points.composition_record(broken)
        with self.assertRaisesRegex(reader.CompositionFileError, 'one line of at most 80'):
            starting_points.composition_record(dict(starting_points.STARTING_POINTS[0], name='x' * 81))


if __name__ == '__main__':
    unittest.main()
