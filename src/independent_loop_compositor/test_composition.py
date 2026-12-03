"""``independent-loop-compositor composition check``: ok lines, refusal lines, --json and the exit status."""
from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from simvltanea import subprocess_retry as retry
from simvltanea.authoring import composition_file as reader

from independent_loop_compositor import cli, composition

ROOT = Path(__file__).resolve().parents[2]
STARTING_POINTS = ROOT / 'examples' / 'starting-points'
FIXTURES = ROOT / 'fixtures' / 'compositions'


def run(*arguments: str):
    env = dict(os.environ, PYTHONPATH=str(ROOT / 'src'), PYTHONIOENCODING='utf-8')
    return retry.run([sys.executable, '-m', 'independent_loop_compositor', 'composition', *arguments],
                     cwd=ROOT, env=env, text=True, encoding='utf-8', capture_output=True, timeout=120)


class CompositionCheckTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.tmp = Path(self.directory.name)

    def write(self, name: str, data) -> str:
        path = self.tmp / name
        path.write_bytes(data if isinstance(data, bytes) else data.encode('utf-8'))
        return str(path)

    def test_every_starting_point_prints_ok(self):
        paths = sorted(str(path.relative_to(ROOT)) for path in STARTING_POINTS.glob('*.simvltanea.json'))
        self.assertGreaterEqual(len(paths), 11)
        completed = run('check', *paths)
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertEqual(completed.stdout.splitlines(), [f'ok {path}' for path in paths])
        self.assertEqual(completed.stderr, '')

    def test_a_refused_file_prints_one_line_with_the_studios_reason_and_exits_1(self):
        good = self.write('good.simvltanea.json', '{"format": "simvltanea.composition/1", "seed": 3}')
        loud = self.write('loud.simvltanea.json', '{"format": "simvltanea.composition/1", "seed": 3, "volume": 101}')
        newer = self.write('newer.simvltanea.json', '{"format": "simvltanea.composition/6", "seed": 3}')
        fast = self.write('fast.simvltanea.json', json.dumps({
            'format': 'simvltanea.composition/2', 'seed': 3, 'mix': 's1.2',
            'clocking': {'mode': 'sync', 'ratios': ['1', '9']}}))
        broken = self.write('broken.json', '{"format": ')
        named = self.write('named.json', '{"format": "simvltanea.composition/1", "seed": 3, "name\\nfield": 1}')
        missing = str(self.tmp / 'missing.simvltanea.json')
        completed = run('check', good, loud, newer, fast, broken, named, missing)
        self.assertEqual(completed.returncode, 1)
        self.assertEqual(completed.stdout.splitlines(), [f'ok {good}'])
        prefix = reader.REFUSAL_PREFIX
        self.assertEqual(completed.stderr.splitlines(), [
            f'{loud}: {prefix}the volume must be a whole number from 0 to 100.',
            f'{newer}: {prefix}it was made by a newer Studio (simvltanea.composition/6).',
            f'{fast}: {prefix}the clocking setting ratios is out of range.',
            f'{broken}: {prefix}it is not valid JSON.',
            f'{named}: {prefix}unknown field "name\\nfield".',
            f'{missing}: {prefix}it is not text.',
        ])

    def test_files_are_read_as_open_file_reads_them(self):
        full = (FIXTURES / 'studio-186-full.simvltanea.json').read_bytes()
        bom = self.write('bom.simvltanea.json', b'\xef\xbb\xbf' + full)
        large = self.write('large.simvltanea.json', full + b' ' * (65537 - len(full)))
        completed = run('check', bom, large)
        self.assertEqual(completed.returncode, 1)
        self.assertEqual(completed.stdout.splitlines(), [f'ok {bom}'])
        self.assertEqual(completed.stderr.splitlines(), [f'{large}: {reader.REFUSAL_PREFIX}the file is too large.'])

    def test_an_oversized_file_is_refused_after_reading_at_most_the_limit_and_one_byte(self):
        # A sparse 4 GiB file: reading it whole would exhaust memory before the size refusal.
        huge = Path(self.write('huge.simvltanea.json', b'{'))
        os.truncate(huge, 4 << 30)
        reads, real_open = [], Path.open

        class Counted:
            def __init__(self, source):
                self.source = source

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                self.source.close()

            def read(self, size=-1):
                data = self.source.read(size)
                reads.append((size, len(data)))
                return data

        def counted_open(path, *args, **kwargs):
            return Counted(real_open(path, *args, **kwargs))

        with mock.patch.object(Path, 'open', counted_open), \
                mock.patch.object(Path, 'read_bytes', side_effect=AssertionError('read whole')):
            with self.assertRaises(reader.CompositionFileError) as refused:
                composition.check_file(huge)
        self.assertEqual(str(refused.exception), f'{reader.REFUSAL_PREFIX}the file is too large.')
        self.assertTrue(reads)
        self.assertLessEqual(sum(length for _, length in reads), reader.COMPOSITION_FILE_MAX_UNITS + 1)
        self.assertTrue(all(0 <= size <= reader.COMPOSITION_FILE_MAX_UNITS + 1 for size, _ in reads), reads)

    def test_an_enormous_numeric_key_is_a_normal_refusal_and_the_next_file_is_checked(self):
        bad = self.write('huge-key.json', json.dumps({'format': 'simvltanea.composition/1', 'seed': 1,
            'filter_settings': {'9' * 5000: 1}}))
        good = self.write('good.json', '{"format":"simvltanea.composition/1","seed":1}')
        completed = run('check', bad, good)
        self.assertEqual(completed.returncode, 1)
        self.assertEqual(completed.stdout.splitlines(), [f'ok {good}'])
        self.assertIn('unknown filter setting', completed.stderr)

    def test_json_prints_the_normalised_record_one_line_per_file(self):
        sparse = str(FIXTURES / 'studio-186-sparse.simvltanea.json')
        full = str(FIXTURES / 'studio-186-full.simvltanea.json')
        refused = self.write('refused.json', '[]')
        completed = run('check', '--json', sparse, refused, full)
        self.assertEqual(completed.returncode, 1)
        lines = completed.stdout.splitlines()
        self.assertEqual(len(lines), 2)
        records = [json.loads(line) for line in lines]
        self.assertEqual(records[0], reader.parse_composition_file(Path(sparse).read_text(encoding='utf-8')))
        self.assertEqual(list(records[0]), list(reader.COMPOSITION_KEYS))
        self.assertEqual((records[0]['volume'], records[0]['roll'], records[0]['interaction']), (55, 2, 0))
        self.assertEqual((records[0]['format'], records[0]['clocking']), ('simvltanea.composition/5', None))
        self.assertEqual(records[1]['name'], 'Night window')
        self.assertEqual(lines[1], reader.stringify(records[1]))
        self.assertEqual(completed.stderr, f'{refused}: {reader.REFUSAL_PREFIX}it is not a composition record.\n')
        # Same input, same bytes.
        self.assertEqual(run('check', '--json', sparse, refused, full).stdout, completed.stdout)

    def test_usage_errors_exit_2_and_help_names_the_action(self):
        for arguments in ((), ('check',), ('verify', 'x.json'), ('check', '--unknown', 'x.json')):
            with self.subTest(arguments=arguments):
                completed = run(*arguments)
                self.assertEqual(completed.returncode, 2, completed.stderr)
                self.assertIn('usage: independent-loop-compositor composition', completed.stderr)
        completed = run('--help')
        self.assertEqual(completed.returncode, 0)
        self.assertIn('check', completed.stdout)
        self.assertIn('--json', completed.stdout)
        self.assertIn('exit status: 0 every file opens, 1 a file is refused, 2 usage error.', completed.stdout)

    def test_the_command_is_listed_and_dispatched(self):
        self.assertIn('composition', cli.COMMANDS)
        epilog = cli._build_parser().epilog
        self.assertIn('  composition  check composition files', epilog)
        good = self.write('good.simvltanea.json', '{"format": "simvltanea.composition/1", "seed": 3}')
        self.assertEqual(cli.main(['composition', 'check', good]), 0)
        self.assertEqual(cli.main(['composition', 'check', good, str(self.tmp / 'missing.json')]), 1)
        self.assertEqual(composition.main(['check', good]), 0)

    def test_a_character_the_console_cannot_show_is_escaped_not_fatal(self):
        cut = self.write('cut.json', json.dumps({'format': 'simvltanea.composition/1', 'seed': 3,
                                                 'k' * 38 + '\U0001F600': 1}, ensure_ascii=False))
        env = dict(os.environ, PYTHONPATH=str(ROOT / 'src'), PYTHONIOENCODING='ascii')
        completed = retry.run([sys.executable, '-m', 'independent_loop_compositor', 'composition', 'check', cut],
                              cwd=ROOT, env=env, capture_output=True, timeout=120)
        self.assertEqual(completed.returncode, 1)
        self.assertIn(b'unknown field "' + b'k' * 38 + b'\\ud83d.', completed.stderr)

    def test_json_stays_json_on_an_ascii_console(self):
        named = self.write('named.json', json.dumps({'format': 'simvltanea.composition/1', 'seed': 3,
                                                     'name': 'café \U0001f600'}, ensure_ascii=False))
        env = dict(os.environ, PYTHONPATH=str(ROOT / 'src'), PYTHONIOENCODING='ascii')
        completed = retry.run([sys.executable, '-m', 'independent_loop_compositor', 'composition',
                               'check', '--json', named], cwd=ROOT, env=env, capture_output=True, timeout=120)
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertEqual(json.loads(completed.stdout)['name'], 'café \U0001f600')

    def test_json_on_a_utf8_stream_is_written_as_json_stringify_writes_it(self):
        # Escaping is only for a stream that cannot encode a character: on UTF-8 the line is json_stringify's own,
        # with its characters and its number forms (1e-7, never Python's 1e-07).
        named = self.write('utf8.json', json.dumps({'format': 'simvltanea.composition/1', 'seed': 3, 'name': 'café \U0001f600',
                                                    'filter_settings': {'gainDepth': 1e-7}}, ensure_ascii=False))
        env = dict(os.environ, PYTHONPATH=str(ROOT / 'src'), PYTHONIOENCODING='utf-8')
        completed = retry.run([sys.executable, '-m', 'independent_loop_compositor', 'composition',
                               'check', '--json', named], cwd=ROOT, env=env, capture_output=True, timeout=120)
        self.assertEqual(completed.returncode, 0, completed.stderr)
        line = completed.stdout.decode('utf-8').rstrip('\r\n')
        self.assertIn('"name":"café \U0001f600"', line)
        self.assertIn('"gainDepth":1e-7,', line)
        from simvltanea.authoring import json_stringify, read_composition_bytes
        self.assertEqual(line, json_stringify(read_composition_bytes(Path(named).read_bytes())))


if __name__ == '__main__':
    unittest.main()
