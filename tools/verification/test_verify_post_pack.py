"""Post-pack verification: a shared --allow-silent basename is refused.

Synthetic inputs only: tiny ffmpeg-generated clips in a temporary tree inside
the repository; nothing is checked in or published.
"""
from __future__ import annotations

import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'src'))

from simvltanea import subprocess_retry as retry  # noqa: E402

VIDEO = ['-f', 'lavfi', '-i', 'color=c=gray:s=180x320:r=10', '-t', '2',
         '-c:v', 'libx264', '-pix_fmt', 'yuv420p', '-an']


def make_clip(target: Path) -> None:
    """A silent 180x320 (9:16) clip: valid media, no audio stream."""
    retry.run(['ffmpeg', '-v', 'error', '-y', *VIDEO, str(target)],
                   check=True, capture_output=True)


def write_json(path: Path, payload) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2) + '\n', encoding='utf-8')


def run_verifier(project: Path, site: Path, *allow_silent: str):
    return retry.run(
        [sys.executable, '-m', 'tools.verification.verify_post_pack',
         str(project), '--site-dir', str(site),
         *(sum((['--allow-silent', name] for name in allow_silent), []))],
        cwd=ROOT, capture_output=True, text=True)


class VerifyPostPackTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.root = Path(tempfile.mkdtemp(prefix='verify-post-pack-', dir=str(ROOT)))
        cls.addClassCleanup(shutil.rmtree, cls.root, ignore_errors=True)
        cls.project = cls.root / 'project.json'
        cls.site = cls.root / 'site'
        cls.receipt = cls.site / 'editions' / cls.project.parent.name / 'flash-copy.json'
        cls.edition_dir = cls.receipt.parent
        cls.exports_dir = cls.edition_dir / 'exports'
        cls.exports_dir.mkdir(parents=True)
        make_clip(cls.exports_dir / 'post.mp4')

    def _write(self, names):
        write_json(self.project, {
            'post_pack': {'exports': names, 'profile': 'story', 'pack': 'qa'},
            'exports': [{'name': name, 'width': 180, 'height': 320,
                         'output_file': f'renders/{name}.mp4'} for name in names],
        })
        write_json(self.receipt, {
            'public': True,
            'exports': [{'name': name, 'src': 'exports/post.mp4',
                         'exists': True, 'published': True, 'layout': 'strips'}
                        for name in names],
        })

    def test_shared_basename_is_refused_at_pack_level(self):
        """--allow-silent post.mp4 matching several exports fails up front."""
        self._write(['first', 'second'])
        result = run_verifier(self.project, self.site, 'post.mp4')
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn('post.mp4', result.stderr)
        self.assertIn('first', result.stderr)
        self.assertIn('second', result.stderr)

    def test_unambiguous_basename_exempts_the_single_export(self):
        self._write(['first'])
        result = run_verifier(self.project, self.site, 'post.mp4')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn('post pack ok', result.stdout)

    def test_repeated_export_name_is_not_ambiguity(self):
        """The same export listed twice is not refused as an ambiguous selector."""
        self._write(['first', 'first'])
        result = run_verifier(self.project, self.site, 'first')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn('post pack ok', result.stdout)

    def test_malformed_export_entry_is_reported_not_raised(self):
        """A non-string entry in post_pack.exports is listed as a missing export."""
        self._write(['first'])
        payload = json.loads(self.project.read_text(encoding='utf-8'))
        payload['post_pack']['exports'] = ['first', {}]
        write_json(self.project, payload)
        result = run_verifier(self.project, self.site, 'first')
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn('{}: missing project export', result.stderr)
        self.assertNotIn('Traceback', result.stderr)

    def test_export_name_exemption_covers_only_its_export(self):
        """Exempting 'first' by name leaves 'second' to fail the sound check."""
        self._write(['first', 'second'])
        result = run_verifier(self.project, self.site, 'first')
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn('second: sound check: no audio stream', result.stderr)
        self.assertNotIn('first', result.stderr)


if __name__ == '__main__':
    unittest.main()
