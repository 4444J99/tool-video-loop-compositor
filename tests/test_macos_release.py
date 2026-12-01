"""The Mac release script: unsigned without an identity, signed and notarised with one (issue #232).

The script runs here in its dry-run mode, which prints every command it would run on a Mac.
"""
import os
from pathlib import Path
import plistlib
import re
import shutil
import subprocess
import tempfile
import tomllib
import unittest

from simvltanea import subprocess_retry as retry

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / 'tools' / 'mac-app'
SCRIPT = APP / 'release_app.sh'
BASH = shutil.which('bash')
IDENTITY = 'Developer ID Application: Example Person (ABCDE12345)'
PROFILE = 'example-notary-profile'
ENTITLEMENTS = {
    'com.apple.security.personal-information.photos-library',
    'com.apple.security.network.client',
    'com.apple.security.network.server',
}


def project_version(root: Path = ROOT) -> str:
    with open(root / 'pyproject.toml', 'rb') as handle:
        return tomllib.load(handle)['project']['version']


def dry_run(out: Path, script: Path = SCRIPT, **variables: str) -> subprocess.CompletedProcess:
    env = {key: value for key, value in os.environ.items() if not key.startswith('SIMV_')}
    env.update(variables, SIMV_DRY_RUN='1')
    return retry.run([BASH, str(script), str(out)], capture_output=True, text=True, env=env, timeout=60)


def commands(result: subprocess.CompletedProcess) -> list[str]:
    return [line[2:] for line in result.stdout.splitlines() if line.startswith('+ ')]


def build_steps(out: Path, version: str, root: Path = ROOT) -> list[str]:
    here = root / 'tools' / 'mac-app'
    app = out / 'Simvltanea.app'
    plist = app / 'Contents' / 'Info.plist'
    stage = ('import\\ sys\\;\\ from\\ pathlib\\ import\\ Path\\;\\ from\\ simvltanea.browser\\ import\\ '
             'stage_studio\\;\\ stage_studio\\(Path\\(sys.argv\\[1\\]\\)\\)')
    return [
        f'swift build --package-path {here} --build-system native -c release --product simvltanea-mac',
        f'rm -rf {app}',
        f'mkdir -p {app}/Contents/MacOS {app}/Contents/Resources',
        f'cp {here}/.build/release/simvltanea-mac {app}/Contents/MacOS/simvltanea-mac',
        f'cp {here}/app_info.plist {plist}',
        f'plutil -replace CFBundleShortVersionString -string {version} {plist}',
        f'plutil -replace CFBundleVersion -string {version} {plist}',
        f'env PYTHONPATH={root}/src python3 -c {stage} {app}/Contents/Resources/studio',
    ]


@unittest.skipUnless(BASH, 'needs bash')
class ReleaseScriptDryRun(unittest.TestCase):
    def setUp(self):
        self.out = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.out, ignore_errors=True)
        self.version = project_version()

    def test_without_an_identity_it_ad_hoc_signs_and_names_the_zip_unsigned(self):
        result = dry_run(self.out)
        self.assertEqual(result.returncode, 0, result.stderr)
        app = self.out / 'Simvltanea.app'
        zipped = self.out / f'Simvltanea-{self.version}-unsigned.zip'
        self.assertEqual(commands(result), build_steps(self.out, self.version) + [
            f'codesign --force --sign - {app}',
            f'codesign --verify --deep --strict {app}',
            f'ditto -c -k --keepParent {app} {zipped}',
        ])
        self.assertEqual(result.stdout.splitlines()[-1], str(zipped))
        self.assertNotIn('notarytool', result.stdout)
        self.assertNotIn('--options runtime', result.stdout)
        self.assertEqual(result.stderr, '')

    def test_with_both_variables_it_signs_notarises_staples_and_verifies(self):
        result = dry_run(self.out, SIMV_DEVELOPER_ID=IDENTITY, SIMV_NOTARY_PROFILE=PROFILE)
        self.assertEqual(result.returncode, 0, result.stderr)
        app = self.out / 'Simvltanea.app'
        submission = self.out / f'Simvltanea-{self.version}-notarisation.zip'
        zipped = self.out / f'Simvltanea-{self.version}.zip'
        self.assertEqual(commands(result), build_steps(self.out, self.version) + [
            f'codesign --force --options runtime --timestamp --entitlements {APP}/app_entitlements.plist '
            f'--sign "$SIMV_DEVELOPER_ID" {app}',
            f'codesign --verify --deep --strict --verbose=2 {app}',
            f'rm -f {submission}',
            f'ditto -c -k --keepParent {app} {submission}',
            f'xcrun notarytool submit {submission} --keychain-profile "$SIMV_NOTARY_PROFILE" --wait',
            f'xcrun stapler staple {app}',
            f'xcrun stapler validate {app}',
            f'spctl --assess --type execute --verbose=2 {app}',
            f'codesign --verify --deep --strict --verbose=2 {app}',
            f'rm -f {submission}',
            f'ditto -c -k --keepParent {app} {zipped}',
        ])
        self.assertEqual(result.stdout.splitlines()[-1], str(zipped))
        self.assertEqual(result.stderr, '')

    def test_the_identity_and_profile_are_never_printed(self):
        result = dry_run(self.out, SIMV_DEVELOPER_ID=IDENTITY, SIMV_NOTARY_PROFILE=PROFILE)
        self.assertEqual(result.returncode, 0, result.stderr)
        for secret in (IDENTITY, 'ABCDE12345', 'Example Person', PROFILE):
            self.assertNotIn(secret, result.stdout + result.stderr)

    def test_one_variable_alone_is_refused_in_one_plain_line(self):
        for variables, missing in (({'SIMV_DEVELOPER_ID': IDENTITY}, 'SIMV_NOTARY_PROFILE'),
                                   ({'SIMV_NOTARY_PROFILE': PROFILE}, 'SIMV_DEVELOPER_ID')):
            with self.subTest(missing=missing):
                result = dry_run(self.out, **variables)
                self.assertEqual(result.returncode, 2)
                self.assertEqual(result.stdout, '')
                lines = result.stderr.splitlines()
                self.assertEqual(len(lines), 1, result.stderr)
                self.assertIn(f'{missing} is not', lines[0])
                self.assertNotIn(IDENTITY, result.stderr)
                self.assertNotIn(PROFILE, result.stderr)

    def test_an_identity_that_is_not_developer_id_application_is_refused(self):
        result = dry_run(self.out, SIMV_DEVELOPER_ID='Apple Development: Example Person (ABCDE12345)',
                         SIMV_NOTARY_PROFILE=PROFILE)
        self.assertEqual(result.returncode, 2)
        self.assertEqual(result.stdout, '')
        self.assertEqual(len(result.stderr.splitlines()), 1)
        self.assertNotIn('ABCDE12345', result.stderr)

    def test_the_same_input_prints_the_same_bytes(self):
        first = dry_run(self.out, SIMV_DEVELOPER_ID=IDENTITY, SIMV_NOTARY_PROFILE=PROFILE)
        second = dry_run(self.out, SIMV_DEVELOPER_ID=IDENTITY, SIMV_NOTARY_PROFILE=PROFILE)
        self.assertEqual(first.stdout, second.stdout)
        self.assertEqual(dry_run(self.out).stdout, dry_run(self.out).stdout)

    def test_the_version_comes_from_pyproject(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            (root / 'tools' / 'mac-app').mkdir(parents=True)
            shutil.copy2(SCRIPT, root / 'tools' / 'mac-app' / 'release_app.sh')
            (root / 'pyproject.toml').write_text(
                '[build-system]\nversion = "0.0.1"\n\n[project]\nname = "x"\nversion = "9.8.7"\n', encoding='utf-8')
            result = dry_run(self.out, script=root / 'tools' / 'mac-app' / 'release_app.sh')
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(commands(result)[:8], build_steps(self.out, '9.8.7', root.resolve()))
            self.assertEqual(result.stdout.splitlines()[-1], str(self.out / 'Simvltanea-9.8.7-unsigned.zip'))

    def test_a_missing_version_is_refused(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            (root / 'tools' / 'mac-app').mkdir(parents=True)
            shutil.copy2(SCRIPT, root / 'tools' / 'mac-app' / 'release_app.sh')
            (root / 'pyproject.toml').write_text('[project]\nname = "x"\n', encoding='utf-8')
            result = dry_run(self.out, script=root / 'tools' / 'mac-app' / 'release_app.sh')
            self.assertEqual(result.returncode, 2)
            self.assertEqual(result.stdout, '')
            self.assertEqual(len(result.stderr.splitlines()), 1)


class ReleaseBundleDeclarations(unittest.TestCase):
    def test_entitlements_are_limited_to_what_the_app_uses(self):
        with open(APP / 'app_entitlements.plist', 'rb') as handle:
            entitlements = plistlib.load(handle)
        self.assertEqual(set(entitlements), ENTITLEMENTS)
        self.assertTrue(all(value is True for value in entitlements.values()))

    def test_the_app_still_does_what_each_entitlement_is_for(self):
        sources = '\n'.join(path.read_text(encoding='utf-8') for path in sorted((APP / 'sources').rglob('*.swift')))
        self.assertIn('PHPhotoLibrary.requestAuthorization', sources)
        self.assertIn('NWListener', sources)
        self.assertIn('WKWebView', sources)

    def test_photos_usage_strings_are_present(self):
        with open(APP / 'app_info.plist', 'rb') as handle:
            info = plistlib.load(handle)
        reason = info.get('NSPhotoLibraryUsageDescription', '')
        self.assertGreater(len(reason), 20)
        self.assertIn('never', reason)
        self.assertEqual(info['CFBundleShortVersionString'], project_version())

    def test_no_identity_team_or_profile_is_committed(self):
        tracked = retry.run(['git', 'ls-files', '-z', 'tools/mac-app'], cwd=ROOT, capture_output=True,
                            check=True).stdout.decode('utf-8').split('\0')
        identity = re.compile(r'Developer ID Application: [^.<\s"\']|\([A-Z0-9]{10}\)|DEVELOPMENT_TEAM|TeamIdentifier'
                              r'|--team-id [^<\s]|--keychain-profile [^<"\s]|--apple-id [^<\s]')
        for name in filter(None, tracked):
            path = ROOT / name
            if path.suffix not in {'.sh', '.plist', '.md', '.py', '.swift'}:
                continue
            with self.subTest(path=name):
                self.assertIsNone(identity.search(path.read_text(encoding='utf-8')))

    @unittest.skipUnless(shutil.which('shellcheck'), 'shellcheck is not installed')
    def test_the_script_passes_shellcheck(self):
        result = retry.run(['shellcheck', str(SCRIPT)], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stdout)


if __name__ == '__main__':
    unittest.main()
