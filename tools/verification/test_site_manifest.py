"""The site manifest check fails on missing, extra and changed published files."""
from __future__ import annotations

import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from tools.verification.verify_site_manifest import MANIFEST_FILE, verify_site_manifest


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class SiteManifestTests(unittest.TestCase):
    def setUp(self):
        import tempfile
        self.temp = tempfile.TemporaryDirectory(prefix='site-manifest-test-')
        self.addCleanup(self.temp.cleanup)
        self.site = Path(self.temp.name) / 'site'
        self.site.mkdir()

    def write(self, relative: str, data: bytes) -> None:
        path = self.site / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)

    def manifest(self) -> dict:
        entries: dict[str, dict[str, object]] = {}
        for path in sorted(self.site.rglob('*')):
            if path.is_symlink() or not path.is_file():
                continue
            name = path.relative_to(self.site).as_posix()
            if name == MANIFEST_FILE:
                continue
            entries[name] = {'size': len(path.read_bytes()), 'sha256': sha256(path.read_bytes())}
        document = {'commit': 'a' * 40, 'files': entries}
        self.write(MANIFEST_FILE, (json.dumps(document, sort_keys=True, indent=2) + '\n').encode())
        return document

    def test_clean_site_passes(self):
        self.write('index.html', b'<html>ok</html>')
        self.write('library/clips/abcd1234abcd.mp4', b'clip bytes')
        self.manifest()
        self.assertEqual(verify_site_manifest(self.site), [])

    def test_changed_byte_fails(self):
        self.write('index.html', b'<html>ok</html>')
        document = self.manifest()
        (self.site / 'index.html').write_bytes(b'<html>tampered</html>')
        errors = verify_site_manifest(self.site)
        self.assertTrue(any("sha256 does not match" in error for error in errors), errors)

    def test_extra_file_fails(self):
        self.write('index.html', b'<html>ok</html>')
        self.manifest()
        self.write('surprise.txt', b'should not be here')
        errors = verify_site_manifest(self.site)
        self.assertTrue(any("does not list" in error for error in errors), errors)

    def test_symlink_fails(self):
        self.write('index.html', b'<html>ok</html>')
        self.manifest()
        outside = Path(self.temp.name) / 'outside.txt'
        outside.write_bytes(b'external')
        (self.site / 'extra.txt').symlink_to(outside)
        errors = verify_site_manifest(self.site)
        self.assertTrue(any('symlink extra.txt' in error for error in errors), errors)

    def test_missing_listed_file_fails(self):
        self.write('index.html', b'<html>ok</html>')
        self.write('gone.txt', b'bye')
        self.manifest()
        (self.site / 'gone.txt').unlink()
        errors = verify_site_manifest(self.site)
        self.assertTrue(any("does not publish" in error for error in errors), errors)

    def test_missing_manifest_fails(self):
        self.write('index.html', b'<html>ok</html>')
        self.assertEqual(verify_site_manifest(self.site),
                         [f'{self.site / MANIFEST_FILE}: missing site manifest'])

    def test_bad_manifest_json_fails(self):
        self.write('index.html', b'<html>ok</html>')
        self.write(MANIFEST_FILE, b'{not json')
        self.assertEqual(len(verify_site_manifest(self.site)), 1)

    def test_size_mismatch_fails(self):
        self.write('index.html', b'<html>ok</html>')
        document = self.manifest()
        document['files']['index.html']['size'] = 999
        self.write(MANIFEST_FILE, (json.dumps(document, sort_keys=True, indent=2) + '\n').encode())
        self.assertTrue(any("size" in error for error in verify_site_manifest(self.site)))


if __name__ == '__main__':
    unittest.main()
