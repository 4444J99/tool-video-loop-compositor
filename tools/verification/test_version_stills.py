"""Contract tests for generated stills and their publication on replay cards."""
from __future__ import annotations
import hashlib
import io
import tempfile
import unittest
from pathlib import Path
from PIL import Image

from tools.publishing import version_stills as vs
from simvltanea.browser import browser_shell


class VersionStillTests(unittest.TestCase):
    def test_every_replay_has_one_small_distinct_webp_and_truthful_alt(self):
        records = vs.records()
        alt = vs.alt_text()
        self.assertEqual(len(records), 12)
        self.assertEqual(set(alt), {item['slug'] for item in records})
        self.assertEqual(len(set(alt.values())), len(alt))
        digests = set()
        for item in records:
            text = alt[item['slug']]
            self.assertRegex(text, r'^Three .+\.$')
            self.assertIn(vs.DESCRIPTION_PHRASE[item['slug']], item['description'])
            self.assertIn(vs.DESCRIPTION_PHRASE[item['slug']], text)
            path = vs.OUTPUT / f"{item['slug']}.webp"
            data = path.read_bytes()
            self.assertTrue(data.startswith(b'RIFF') and data[8:12] == b'WEBP')
            self.assertLessEqual(len(data), vs.MAX_BYTES)
            digests.add(hashlib.sha256(data).digest())
        self.assertEqual(len(digests), len(records), 'every replay must have a distinct capture')

    def test_cards_use_the_packaged_json_as_the_only_alt_source(self):
        page = browser_shell.ITERATIONS_HTML
        for slug, alt in vs.alt_text().items():
            self.assertIn(f'src="visual-proof/versions/{slug}.webp"', page)
            self.assertIn('width="104" height="59" loading="lazy"', page)
            self.assertIn(f'alt="{alt}"', page)
        self.assertFalse(hasattr(vs, 'ALT_TEXT'))

    def test_publish_step_really_copies_every_card_still(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source, release = root / 'source', root / 'release'
            source.mkdir(); release.mkdir()
            for slug in vs.alt_text():
                (source / f'{slug}.webp').write_bytes(slug.encode())
            # Exercise the same public helper used by the release assembly rather than
            # grepping its source text.
            from tools.publishing.build_studio_site import copy_version_stills
            copy_version_stills(release, source)
            for slug in vs.alt_text():
                self.assertEqual((release / 'visual-proof/versions' / f'{slug}.webp').read_bytes(), slug.encode())

    def test_webp_encoding_is_byte_reproducible(self):
        # The browser capture is fixed before encoding; this catches nondeterminism in
        # the downscale/codec stage without rebuilding all twelve replays twice per unit run.
        stream = io.BytesIO()
        Image.new('RGB', (480, 270), (20, 80, 140)).save(stream, format='PNG')
        png = stream.getvalue()
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            self.assertEqual(vs._webp(png, root / 'one'), vs._webp(png, root / 'two'))

    def test_rerun_comparison_tolerates_only_documented_original_ui_pixels(self):
        with tempfile.TemporaryDirectory() as folder:
            first, second = Path(folder) / 'first', Path(folder) / 'second'
            first.mkdir(); second.mkdir()
            for item in vs.records():
                slug = item['slug']
                (first / f'{slug}.webp').write_bytes(b'same')
                changed = slug in vs.VARIABLE_CAPTURE_SLUGS
                (second / f'{slug}.webp').write_bytes(b'changed' if changed else b'same')
            vs.verify_reproduction(first, second)
            stable = next(item['slug'] for item in vs.records()
                          if item['slug'] not in vs.VARIABLE_CAPTURE_SLUGS)
            (second / f'{stable}.webp').write_bytes(b'unexpected')
            with self.assertRaisesRegex(vs.CaptureError, stable):
                vs.verify_reproduction(first, second)

    def test_archived_studios_are_started_before_visibility_is_accepted(self):
        source = Path(vs.__file__).read_text()
        self.assertIn("slug in {'studio-authored', 'studio-strips'}", source)
        self.assertLess(source.index('start.click()'), source.index("v.offsetWidth && v.offsetHeight"))


if __name__ == '__main__':
    unittest.main()
