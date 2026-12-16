"""Tests for tools.publishing.swap_clip."""
from __future__ import annotations

import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

from tools.publishing import swap_clip as sc

DOC = {'groups': [
    {'name': 'a', 'clips': ['aaa', 'bbb', 'aaa'], 'sound_clips': ['aaa'], 'other': ['aaa']},
    {'name': 'b', 'clips': ['ccc'], 'sound_clips': []},
]}


def cli(*args):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = sc.main([str(a) for a in args])
    return code, out.getvalue(), err.getvalue()


class SwapClipTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / 'groups.json'
        self.path.write_text(json.dumps(DOC, indent=2) + '\n', encoding='utf-8')

    def test_replaces_in_clips_and_sound_clips_only(self):
        code, out, _ = cli('aaa', 'zzz', self.path)
        self.assertEqual(code, 0)
        self.assertIn('3 replacements', out)
        data = json.loads(self.path.read_text())
        self.assertEqual(data['groups'][0]['clips'], ['zzz', 'bbb', 'zzz'])
        self.assertEqual(data['groups'][0]['sound_clips'], ['zzz'])
        self.assertEqual(data['groups'][0]['other'], ['aaa'])
        self.assertTrue(self.path.read_text().endswith('\n'))

    def test_no_match_exits_nonzero_and_writes_nothing(self):
        before = self.path.read_bytes()
        mtime = self.path.stat().st_mtime_ns
        code, out, err = cli('nope', 'zzz', self.path)
        self.assertEqual(code, 1)
        self.assertEqual(out, '')
        self.assertIn('matches no entry', err)
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(self.path.stat().st_mtime_ns, mtime)

    def test_match_only_outside_clip_lists_counts_as_none(self):
        code, _, _ = cli('ccc2', 'zzz', self.path)
        self.assertEqual(code, 1)

    def test_missing_file_and_bad_json_and_same_ids(self):
        self.assertEqual(cli('a', 'b', self.path.with_name('missing.json'))[0], 2)
        bad = self.path.with_name('bad.json')
        bad.write_text('{nope')
        self.assertEqual(cli('a', 'b', bad)[0], 2)
        self.assertEqual(cli('a', 'a', self.path)[0], 2)

    def test_top_level_clip_lists(self):
        self.path.write_text(json.dumps({'clips': ['x'], 'sound_clips': ['x', 'y']}))
        code, out, _ = cli('x', 'w', self.path)
        self.assertEqual(code, 0)
        self.assertIn('2 replacements', out)
        self.assertEqual(json.loads(self.path.read_text()), {'clips': ['w'], 'sound_clips': ['w', 'y']})


if __name__ == '__main__':
    unittest.main()
