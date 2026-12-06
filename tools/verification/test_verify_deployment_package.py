"""Deployment archive verification rejects tampering, traversal, links and extra files."""
from __future__ import annotations

import hashlib
import json
import stat
import tempfile
import unittest
import zipfile
from pathlib import Path

from tools.publishing.package_deployment import SCHEMA, package_deployment
from tools.verification.verify_deployment_package import main, verify_deployment_package
from tools.verification.verify_site_manifest import MANIFEST_FILE

COMMIT = 'c' * 40


class VerifyDeploymentPackageTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='verify-deploy-test-')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        site = self.root / 'site'
        site.mkdir()
        (site / 'index.html').write_bytes(b'<html>ok</html>')
        files = {'index.html': {'size': 15, 'sha256': hashlib.sha256(b'<html>ok</html>').hexdigest()}}
        (site / MANIFEST_FILE).write_text(json.dumps({'commit': COMMIT, 'files': files}, sort_keys=True, indent=2) + '\n')
        self.out = self.root / 'out'
        self.record = package_deployment(site, self.out, state=lambda: (COMMIT, []), version='9.9.9',
                                         roots=(self.root,))
        self.archive = self.out / self.record['archive']
        self.rollback = self.out / self.record['archive'].replace('.zip', '.rollback.json')

    def rebuild(self, mutate):
        """Rewrite the archive with ``mutate(entries)`` and a rollback manifest matching its new bytes."""
        with zipfile.ZipFile(self.archive) as archive:
            entries = [(info, archive.read(info)) for info in archive.infolist()]
        entries = mutate(entries)
        with zipfile.ZipFile(self.archive, 'w') as archive:
            for info, data in entries:
                archive.writestr(info, data)
        record = json.loads(self.rollback.read_text())
        record['archive_sha256'] = hashlib.sha256(self.archive.read_bytes()).hexdigest()
        record['archive_bytes'] = self.archive.stat().st_size
        record['file_count'] = len(entries)
        self.rollback.write_text(json.dumps(record))

    def errors(self):
        return verify_deployment_package(self.archive, self.rollback)

    def test_a_clean_archive_verifies_and_restores(self):
        self.assertEqual(self.errors(), [])
        target = self.root / 'restore'
        self.assertEqual(verify_deployment_package(self.archive, self.rollback, restore=target), [])
        self.assertEqual((target / 'index.html').read_bytes(), b'<html>ok</html>')

    def test_restore_refuses_a_non_empty_directory(self):
        target = self.root / 'busy'
        target.mkdir()
        (target / 'keep').write_text('x')
        self.assertTrue(any('empty' in e for e in verify_deployment_package(self.archive, self.rollback, restore=target)))

    def test_a_flipped_archive_byte_fails_the_checksum(self):
        data = bytearray(self.archive.read_bytes())
        data[len(data) // 2] ^= 1
        self.archive.write_bytes(bytes(data))
        self.assertTrue(any('sha256' in e or 'zip' in e for e in self.errors()))

    def test_a_changed_site_file_fails_the_site_manifest(self):
        def mutate(entries):
            return [(i, b'<html>EVIL</html>' if i.filename == 'index.html' else d) for i, d in entries]
        self.rebuild(mutate)
        self.assertTrue(any('does not match' in e for e in self.errors()))

    def test_an_extra_file_is_rejected(self):
        def mutate(entries):
            info = zipfile.ZipInfo('zz-extra.html', (1980, 1, 1, 0, 0, 0))
            info.external_attr = 0o100644 << 16
            return entries + [(info, b'extra')]
        self.rebuild(mutate)
        self.assertTrue(any('zz-extra.html' in e for e in self.errors()))

    def test_traversal_and_absolute_names_are_rejected(self):
        for bad in ('../escape.html', '/abs.html', 'a/../../b.html', 'win\\x.html', 'C:/escape.txt', 'C:escape.txt', 'a:b.html'):
            with self.subTest(bad=bad):
                def mutate(entries, bad=bad):
                    info = zipfile.ZipInfo(bad, (1980, 1, 1, 0, 0, 0))
                    info.external_attr = 0o100644 << 16
                    return entries + [(info, b'x')]
                self.setUp()
                self.rebuild(mutate)
                self.assertTrue(any('safe relative path' in e for e in self.errors()), self.errors())
                self.assertFalse((self.root / 'escape.html').exists())

    def test_symlink_entries_are_rejected(self):
        def mutate(entries):
            info = zipfile.ZipInfo('zz-link', (1980, 1, 1, 0, 0, 0))
            info.external_attr = (stat.S_IFLNK | 0o777) << 16
            return entries + [(info, b'index.html')]
        self.rebuild(mutate)
        self.assertTrue(any('link' in e for e in self.errors()))

    def test_duplicate_entries_are_rejected(self):
        self.rebuild(lambda entries: entries + [entries[0]])
        self.assertTrue(any('duplicate' in e for e in self.errors()))

    def test_a_mismatched_rollback_manifest_fails(self):
        for key, value in (('source_commit', 'd' * 40), ('site_manifest_sha256', '0' * 64), ('file_count', 7)):
            with self.subTest(key=key):
                self.setUp()
                record = json.loads(self.rollback.read_text())
                record[key] = value
                self.rollback.write_text(json.dumps(record))
                self.assertNotEqual(self.errors(), [])

    def test_a_wrong_schema_or_missing_archive_fails(self):
        record = json.loads(self.rollback.read_text())
        record['schema'] = 'other/1'
        self.rollback.write_text(json.dumps(record))
        self.assertTrue(any(SCHEMA in e for e in self.errors()))
        self.archive.unlink()
        record['schema'] = SCHEMA
        self.rollback.write_text(json.dumps(record))
        self.assertTrue(any('missing' in e for e in self.errors()))

    def test_command_line_exit_codes(self):
        self.assertEqual(main([str(self.archive), str(self.rollback)]), 0)
        self.archive.write_bytes(b'not a zip')
        self.assertEqual(main([str(self.archive), str(self.rollback)]), 1)


if __name__ == '__main__':
    unittest.main()
