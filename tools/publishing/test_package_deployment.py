"""Deployment packaging refuses unverified or dirty sites and is byte-deterministic."""
from __future__ import annotations

import hashlib
import json
import tempfile
import unittest
import zipfile
from pathlib import Path

from tools.publishing.package_deployment import DeploymentPackageError, package_deployment
from tools.verification.verify_deployment_package import verify_deployment_package
from tools.verification.verify_site_manifest import MANIFEST_FILE
from tools.verification.test_release_candidate import make as make_candidate, replace, zipped

COMMIT = 'a' * 40


class PackageDeploymentTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='deploy-package-test-')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.site = self.root / 'site'
        self.out = self.root / 'packages'
        self.write('index.html', b'<html>ok</html>')
        self.write('library/clips/one.mp4', b'clip bytes')
        self.write_manifest()

    def write(self, name, data):
        path = self.site / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)

    def write_manifest(self, commit=COMMIT):
        files = {}
        for path in sorted(self.site.rglob('*')):
            name = path.relative_to(self.site).as_posix()
            if path.is_file() and not path.is_symlink() and name != MANIFEST_FILE:
                data = path.read_bytes()
                files[name] = {'size': len(data), 'sha256': hashlib.sha256(data).hexdigest()}
        (self.site / MANIFEST_FILE).write_text(
            json.dumps({'commit': commit, 'files': files}, sort_keys=True, indent=2) + '\n')

    def package(self, out=None, state=lambda: (COMMIT, [])):
        return package_deployment(self.site, out or self.out, state=state, version='1.2.3', roots=(self.root,))

    def test_round_trip_reproduces_the_site_manifest_exactly(self):
        record = self.package()
        self.assertEqual(record['source_commit'], COMMIT)
        self.assertEqual(record['version'], '1.2.3')
        self.assertEqual(record['file_count'], 3)
        archive = self.out / record['archive']
        restored = self.root / 'restored'
        self.assertEqual(verify_deployment_package(archive, self.out / record['archive'].replace('.zip', '.rollback.json'),
                                                   restore=restored), [])
        self.assertEqual((restored / MANIFEST_FILE).read_bytes(), (self.site / MANIFEST_FILE).read_bytes())
        self.assertEqual(hashlib.sha256((self.site / MANIFEST_FILE).read_bytes()).hexdigest(),
                         record['site_manifest_sha256'])
        for name in ('index.html', 'library/clips/one.mp4'):
            self.assertEqual((restored / name).read_bytes(), (self.site / name).read_bytes())

    def test_output_is_deterministic_across_runs_and_mtimes(self):
        first = self.package(self.out / 'a')
        for path in self.site.rglob('*'):
            path.touch()
        second = self.package(self.out / 'b')
        self.assertEqual(first['archive_sha256'], second['archive_sha256'])
        self.assertEqual((self.out / 'a' / first['archive']).read_bytes(), (self.out / 'b' / second['archive']).read_bytes())
        with zipfile.ZipFile(self.out / 'a' / first['archive']) as archive:
            names = [i.filename for i in archive.infolist()]
            self.assertEqual(names, sorted(names))
            self.assertTrue(all(i.date_time == (1980, 1, 1, 0, 0, 0) for i in archive.infolist()))

    def test_never_overwrites_a_package_of_a_different_site(self):
        first = self.package()
        archive = self.out / first['archive']
        before = archive.read_bytes()
        self.write('index.html', b'<html>another library</html>')
        self.write_manifest()
        with self.assertRaisesRegex(DeploymentPackageError, 'refusing to overwrite'):
            self.package()
        self.assertEqual(archive.read_bytes(), before)

    def test_repackaging_the_identical_site_is_allowed(self):
        first = self.package()
        self.assertEqual(self.package()['archive_sha256'], first['archive_sha256'])

    def test_refuses_a_dirty_tree(self):
        with self.assertRaisesRegex(DeploymentPackageError, 'dirty'):
            self.package(state=lambda: (COMMIT, ['src/x.py']))
        self.assertFalse(self.out.exists() and any(self.out.iterdir()))

    def test_refuses_a_site_built_from_another_commit(self):
        with self.assertRaisesRegex(DeploymentPackageError, 'built from'):
            self.package(state=lambda: ('b' * 40, []))

    def test_refuses_an_unverified_site(self):
        self.write('index.html', b'changed after the manifest')
        with self.assertRaisesRegex(DeploymentPackageError, 'not verified'):
            self.package()
        self.write('extra.html', b'unlisted')
        with self.assertRaisesRegex(DeploymentPackageError, 'not verified'):
            self.package()

    def test_refuses_a_site_without_a_manifest(self):
        (self.site / MANIFEST_FILE).unlink()
        with self.assertRaisesRegex(DeploymentPackageError, 'not verified'):
            self.package()

    def test_refuses_non_public_paths(self):
        self.write('var/work/clip.mov', b'private')
        self.write_manifest()
        with self.assertRaisesRegex(DeploymentPackageError, 'public built asset'):
            self.package()

    def test_refuses_symlinks_in_the_site(self):
        (self.site / 'link.html').symlink_to(self.site / 'index.html')
        with self.assertRaisesRegex(DeploymentPackageError, 'not verified'):
            self.package()

    def test_output_must_stay_under_the_configured_roles(self):
        with self.assertRaisesRegex(DeploymentPackageError, 'packages or proofs'):
            package_deployment(self.site, Path('/tmp/elsewhere'), state=lambda: (COMMIT, []),
                               version='1', roots=(self.out,))

    def test_candidate_round_trip_preserves_the_canonical_site_zip(self):
        candidate = self.root / 'candidate'
        document = make_candidate(candidate)
        public_site = next(row for row in document['deliverables'] if row['kind'] == 'public-site')
        original = (candidate / public_site['name']).read_bytes()
        record = package_deployment(None, self.out, candidate=candidate, roots=(self.root,))
        archive = self.out / record['archive']
        receipt = self.out / record['archive'].replace('.zip', '.rollback.json')
        self.assertEqual(archive.read_bytes(), original)
        self.assertEqual(record['candidate_source_commit'], document['source_commit'])
        self.assertEqual(record['candidate_public_site_sha256'], hashlib.sha256(original).hexdigest())
        self.assertEqual(verify_deployment_package(archive, receipt, candidate=candidate), [])
        self.assertTrue(any('supply the release candidate' in error
                            for error in verify_deployment_package(archive, receipt)))

    def test_candidate_traversal_fails_before_output_is_created(self):
        candidate = self.root / 'candidate'
        document = make_candidate(candidate)
        replace(candidate, document, 'public-site', zipped([('../escape', b'bad')]))
        with self.assertRaisesRegex(DeploymentPackageError, 'not verified'):
            package_deployment(None, self.out, candidate=candidate, roots=(self.root,))
        self.assertFalse(self.out.exists())
        self.assertFalse((self.root / 'escape').exists())

    def test_receipt_from_another_candidate_is_rejected(self):
        candidate = self.root / 'candidate'
        make_candidate(candidate)
        record = package_deployment(None, self.out, candidate=candidate, roots=(self.root,))
        archive = self.out / record['archive']
        receipt = self.out / record['archive'].replace('.zip', '.rollback.json')
        other = self.root / 'other'
        other_document = make_candidate(other)
        other_document['limitations'].append('another candidate identity')
        (other / 'release-candidate.json').write_text(json.dumps(other_document), encoding='utf-8')
        errors = verify_deployment_package(archive, receipt, candidate=other)
        self.assertTrue(any('candidate manifest digest' in error for error in errors), errors)

    def test_unbound_receipt_is_rejected_when_a_candidate_is_supplied(self):
        record = self.package()
        archive = self.out / record['archive']
        receipt = self.out / record['archive'].replace('.zip', '.rollback.json')
        self.assertEqual(verify_deployment_package(archive, receipt), [])
        candidate = self.root / 'candidate'
        make_candidate(candidate)
        errors = verify_deployment_package(archive, receipt, candidate=candidate)
        self.assertTrue(any('not bound to a release candidate' in error for error in errors), errors)


if __name__ == '__main__':
    unittest.main()
