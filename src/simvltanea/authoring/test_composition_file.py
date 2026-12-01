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
from pathlib import Path

from simvltanea.authoring import composition_file as reader
from simvltanea.browser import browser_starting_points as starting_points

ROOT = Path(__file__).resolve().parents[3]
DOC = ROOT / 'docs' / 'COMPOSITION_FORMAT.md'
FIXTURES = ROOT / 'fixtures' / 'compositions'
STARTING_POINTS = ROOT / 'examples' / 'starting-points'
V1 = 'simvltanea.composition/1'
TYPES = {'text': str, 'whole number': int, '`true` or `false`': bool, 'object': dict, 'list of whole numbers': list,
         'number': (int, float)}


def field_rows(doc: str) -> tuple[list[list[str]], list[list[str]]]:
    """The rows of the version's field table and of the filter settings table, cell by cell."""
    fields, settings = doc.split(f'## Fields (version {reader.COMPOSITION_VERSION})')[1].split('`filter_settings`:\n')
    settings = settings.split('\n## ')[0]

    def rows(table: str) -> list[list[str]]:
        return [[cell.strip() for cell in line.strip().strip('|').split('|')] for line in table.splitlines()
                if line.startswith('| `')]
    return rows(fields), rows(settings)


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
        sparse = reader.normalize_composition({'format': V1, 'seed': 1})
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
                self.assertEqual(json.loads(json.dumps(defaults[key], default=dict)), json.loads(json.dumps(value)))
                # The documented default, written out, reads as the same record.
                self.assertEqual(reader.normalize_composition({'format': V1, 'seed': 1, key: value}), sparse)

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
    '{"format": "simvltanea.composition/2", "seed": 1}',
    *(json.dumps({'format': V1, 'seed': 1, **fields}) for fields in (
        {'extra': 1}, {'name': 5}, {'name': 'a\nb'}, {'seed': None}, {'roll': 3}, {'mix': 's1.1'}, {'builtin': 1},
        {'evolve': 'no'}, {'filters': None}, {'seconds': 601}, {'loop': 'back'}, {'filter_settings': []},
        {'filter_settings': {'x': 1}}, {'filter_settings': {'tail': 0.51}}, {'volume': 101},
        {'muted_panels': [3, 1]}, {'mix': 's1.2', 'muted_panels': [3]}, {'interaction': 101})),
]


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
        for version in ('2', '10', '999999'):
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
        self.assertEqual(list(json.loads(text)), [key for key in reader.COMPOSITION_KEYS if key != 'interaction'])
        listening = reader.composition_file({**sparse, 'interaction': 40})
        self.assertEqual(list(json.loads(listening))[-1], 'interaction')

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
                    self.assertEqual(again, text)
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
                                     {'interaction': 0, **item['record']})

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


class StartingPointTests(unittest.TestCase):
    def test_every_starting_point_is_checked_by_the_reader_and_written_in_its_canonical_form(self):
        files = starting_points.composition_files()
        self.assertEqual(len(files), 10)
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
