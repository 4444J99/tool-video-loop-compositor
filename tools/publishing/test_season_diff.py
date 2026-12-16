"""Tests for the season revision diff, using small generated folders."""
from __future__ import annotations

import hashlib
import io
import json
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
import tempfile
import unittest

from tools.publishing import season_diff


def make_season(root: Path, posts: dict[str, bytes], listed: dict[str, bytes] | None = None) -> Path:
    root.mkdir(parents=True)
    for name, data in posts.items():
        file = root / name
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_bytes(data)
    rows = posts if listed is None else listed
    (root / 'manifest.sha256').write_text(
        ''.join(f'{hashlib.sha256(d).hexdigest()}  {n}\n' for n, d in rows.items()), encoding='utf-8')
    return root


def run(old: Path, new: Path, *flags: str) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = season_diff.main([str(old), str(new), *flags])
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

    def test_json_mode(self):
        old = make_season(self.root / 'old', {'a.mp4': b'a', 'b.mp4': b'b', 'c.mp4': b'c'})
        new = make_season(self.root / 'new', {'a.mp4': b'a', 'b.mp4': b'B', 'd.mp4': b'd'})
        code, out, err = run(old, new, '--json')
        self.assertEqual(code, 0)
        self.assertEqual(err, '')
        payload = json.loads(out)
        self.assertEqual(payload['changed'], ['b.mp4'])
        self.assertEqual(payload['added'], ['d.mp4'])
        self.assertEqual(payload['removed'], ['c.mp4'])
        self.assertEqual(payload['unchanged'], ['a.mp4'])
        self.assertEqual(payload['counts'], {'changed': 1, 'added': 1, 'removed': 1, 'unchanged': 1})
        self.assertEqual(payload['old_manifest_sha256'],
                         hashlib.sha256((old / 'manifest.sha256').read_bytes()).hexdigest())
        self.assertEqual(payload['new_manifest_sha256'],
                         hashlib.sha256((new / 'manifest.sha256').read_bytes()).hexdigest())

    def test_only_posts_filters_reported_lists(self):
        old = make_season(self.root / 'old', {
            'posts/p1/post.mp4': b'same',
            'posts/p1/thumb.jpg': b'thumb',
            'notes.txt': b'notes',
        })
        new = make_season(self.root / 'new', {
            'posts/p1/post.mp4': b'same',
            'posts/p1/thumb.jpg': b'thumb-edited',
            'notes.txt': b'notes-edited',
            'posts/p2/post.mp4': b'new-post',
        })
        code, out, err = run(old, new, '--only-posts')
        self.assertEqual(code, 0)
        self.assertEqual(err, '')
        self.assertIn('changed (0):', out)
        self.assertIn('added (1):\n  posts/p2/post.mp4', out)
        self.assertIn('removed (0):', out)
        self.assertIn('unchanged (1):\n  posts/p1/post.mp4', out)
        # Non-post entries are not reported even though they changed.
        self.assertNotIn('thumb.jpg', out)
        self.assertNotIn('notes.txt', out)

    def test_only_posts_matches_dot_slash_manifest_paths(self):
        # Real season manifests list every file as ./posts/<name>/post.mp4.
        old = make_season(self.root / 'old', {'./posts/p1/post.mp4': b'one', './notes.txt': b'n'})
        new = make_season(self.root / 'new', {'./posts/p1/post.mp4': b'ONE', './notes.txt': b'N'})
        code, out, err = run(old, new, '--json', '--only-posts')
        self.assertEqual((code, err), (0, ''))
        payload = json.loads(out)
        self.assertEqual(payload['changed'], ['posts/p1/post.mp4'])
        self.assertEqual(payload['counts'], {'changed': 1, 'added': 0, 'removed': 0, 'unchanged': 0})

    def test_dot_slash_and_bare_names_are_the_same_post(self):
        old = make_season(self.root / 'old', {'./posts/demo/post.mp4': b'same'})
        new = make_season(self.root / 'new', {'posts/demo/post.mp4': b'same'})
        code, out, err = run(old, new, '--json', '--only-posts')
        self.assertEqual(code, 0, err)
        payload = json.loads(out)
        self.assertEqual(payload['unchanged'], ['posts/demo/post.mp4'])
        self.assertEqual(payload['added'] + payload['removed'] + payload['changed'], [])

    def test_one_post_listed_under_both_spellings_fails(self):
        old = make_season(self.root / 'old', {'posts/demo/post.mp4': b'a'})
        digest = hashlib.sha256(b'a').hexdigest()
        with (old / 'manifest.sha256').open('a') as handle:
            handle.write(f'{digest}  ./posts/demo/post.mp4\n')
        new = make_season(self.root / 'new', {'posts/demo/post.mp4': b'a'})
        code, out, err = run(old, new, '--json')
        self.assertEqual(code, 1)
        self.assertEqual(out, '')
        self.assertIn('posts/demo/post.mp4 is listed twice', err)

    def test_only_posts_still_verifies_every_entry(self):
        old = make_season(self.root / 'old', {
            'posts/p1/post.mp4': b'one',
            'notes.txt': b'notes',
        })
        new = make_season(self.root / 'new', {
            'posts/p1/post.mp4': b'one',
            'notes.txt': b'tampered',
        }, listed={'notes.txt': b'other', 'posts/p1/post.mp4': b'one'})
        code, _, err = run(old, new, '--only-posts')
        self.assertEqual(code, 1)
        self.assertIn('notes.txt does not match its manifest hash', err)

    def test_json_and_only_posts_together(self):
        old = make_season(self.root / 'old', {
            'posts/p1/post.mp4': b'one',
            'notes.txt': b'notes',
        })
        new = make_season(self.root / 'new', {
            'posts/p1/post.mp4': b'ONE',
            'notes.txt': b'notes',
            'posts/p2/post.mp4': b'two',
        })
        code, out, err = run(old, new, '--json', '--only-posts')
        self.assertEqual(code, 0)
        payload = json.loads(out)
        self.assertEqual(payload['changed'], ['posts/p1/post.mp4'])
        self.assertEqual(payload['added'], ['posts/p2/post.mp4'])
        self.assertEqual(payload['removed'], [])
        self.assertEqual(payload['unchanged'], [])
        self.assertEqual(payload['counts'], {'changed': 1, 'added': 1, 'removed': 0, 'unchanged': 0})

    def test_json_hash_mismatch_fails_exit_1(self):
        old = make_season(self.root / 'old', {'a.mp4': b'a'})
        new = make_season(self.root / 'new', {'a.mp4': b'tampered'}, listed={'a.mp4': b'a'})
        code, out, err = run(old, new, '--json')
        self.assertEqual(code, 1)
        self.assertEqual(out, '')
        self.assertIn('a.mp4 does not match its manifest hash', err)


if __name__ == '__main__':
    unittest.main()
