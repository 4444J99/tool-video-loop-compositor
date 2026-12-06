"""Contract tests for generated stills and their publication on replay cards."""
from __future__ import annotations
import json
import unittest

from tools.paths import REPO_ROOT
from tools.publishing import version_stills as vs
from simvltanea.browser import browser_shell


class VersionStillTests(unittest.TestCase):
    def test_every_local_replay_has_one_valid_bounded_png_and_unique_alt(self):
        records = vs.records()
        self.assertEqual(len(records), 12)
        alt = json.loads((vs.OUTPUT / 'alt.json').read_text(encoding='utf-8'))
        self.assertEqual(set(alt), {item['slug'] for item in records})
        self.assertEqual(len(set(alt.values())), len(alt))
        for item in records:
            text = alt[item['slug']]
            self.assertRegex(text, r'^[A-Z].+\.$')
            self.assertNotIn('screenshot', text.lower())
            # The reviewed sentence records both population and arrangement rather than
            # making a historical claim not supported by the catalog description.
            self.assertIn('Three', text)
            self.assertRegex(text.lower(), r'(side[- ]by[- ]side|layout|strips|lab|studio|panels)')
            data = (vs.OUTPUT / f"{item['slug']}.png").read_bytes()
            self.assertEqual(vs.png_size(data), (vs.WIDTH, vs.HEIGHT))
            self.assertLessEqual(len(data), vs.MAX_BYTES)

    def test_cards_publish_fixed_lazy_images_with_exact_alt_text(self):
        page = browser_shell.ITERATIONS_HTML
        for slug, alt in vs.ALT_TEXT.items():
            self.assertIn(f'src="visual-proof/versions/{slug}.png"', page)
            self.assertIn('width="480" height="270" loading="lazy"', page)
            self.assertIn(f'alt="{alt}"', page)

    def test_publish_step_copies_only_png_stills(self):
        source = (REPO_ROOT / 'tools/publishing/build_studio_site.py').read_text()
        self.assertIn("still_source.glob('*.png')", source)


if __name__ == '__main__':
    unittest.main()
