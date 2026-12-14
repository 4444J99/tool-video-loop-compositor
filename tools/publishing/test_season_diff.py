"""Tests for the season revision diff, using small generated folders."""
from __future__ import annotations

import hashlib
import io
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
import tempfile
import unittest

from tools.publishing import season_diff


def make_season(root: Path, posts: dict[str, bytes], listed: dict[str, bytes] | None = None) -> Path:
    root.mkdir(parents=True)
    for name, data in posts.items():
        (root / name).write_bytes(data)
    rows = posts if listed is None else listed
    (root / 'manifest.sha256').write_text(
        ''.join(f'{hashlib.sha256(d).hexdigest()}  {n}\n' for n, d in rows.items()), encoding='utf-8')
    return root


def run(old: Path, new: Path) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = season_diff.main([str(old), str(new)])
    return code, out.getvalue(), err.getvalue()


class SeasonDiffTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.addCleanup(self.tmp.cleanup)

    def test_groups_and_manifest_digests(self):
        old = make_season(self.root / 'old', {'a.mp4': b'a', 'b.mp4': b'b', 'c.mp4': b'c'})
        new = make_season(self.root / 'new', {'a.mp4': b'a', 'b.mp4': b'B', 'd.mp4': b'd'})
        code, out, _ = run(old, new)
        self.assertEqual(code, 0)
        self.assertIn('changed (1):\n  b.mp4', out)
        self.assertIn('added (1):\n  d.mp4', out)
        self.assertIn('removed (1):\n  c.mp4', out)
        self.assertIn('unchanged (1):\n  a.mp4', out)
        for folder, label in ((old, 'old'), (new, 'new')):
            digest = hashlib.sha256((folder / 'manifest.sha256').read_bytes()).hexdigest()
            self.assertIn(f'{label} manifest.sha256 sha256: {digest}', out)

    def test_identical_folders_have_nothing_changed(self):
        old = make_season(self.root / 'old', {'a.mp4': b'a'})
        new = make_season(self.root / 'new', {'a.mp4': b'a'})
        code, out, _ = run(old, new)
        self.assertEqual(code, 0)
        self.assertIn('changed (0):', out)
        self.assertIn('unchanged (1):\n  a.mp4', out)

    def test_hash_mismatch_fails(self):
        old = make_season(self.root / 'old', {'a.mp4': b'a'})
        new = make_season(self.root / 'new', {'a.mp4': b'tampered'}, listed={'a.mp4': b'a'})
        code, _, err = run(old, new)
        self.assertEqual(code, 1)
        self.assertIn('a.mp4 does not match its manifest hash', err)

    def test_missing_file_fails(self):
        old = make_season(self.root / 'old', {'a.mp4': b'a'})
        new = make_season(self.root / 'new', {}, listed={'a.mp4': b'a'})
        code, _, err = run(old, new)
        self.assertEqual(code, 1)
        self.assertIn('a.mp4 is missing', err)

    def test_missing_or_malformed_manifest_fails(self):
        old = make_season(self.root / 'old', {'a.mp4': b'a'})
        (self.root / 'new').mkdir()
        code, _, err = run(old, self.root / 'new')
        self.assertEqual(code, 1)
        self.assertIn('manifest is missing', err)
        (self.root / 'new' / 'manifest.sha256').write_text('garbage\n', encoding='utf-8')
        code, _, err = run(old, self.root / 'new')
        self.assertEqual(code, 1)
        self.assertIn('not a sha256sum line', err)

    def test_path_escaping_the_folder_fails(self):
        old = make_season(self.root / 'old', {'a.mp4': b'a'})
        new = make_season(self.root / 'new', {'a.mp4': b'a'})
        (self.root / 'outside.mp4').write_bytes(b'x')
        with (new / 'manifest.sha256').open('a', encoding='utf-8') as handle:
            handle.write(f"{hashlib.sha256(b'x').hexdigest()}  ../outside.mp4\n")
        code, _, err = run(old, new)
        self.assertEqual(code, 1)
        self.assertIn('points outside the folder', err)


if __name__ == '__main__':
    unittest.main()
