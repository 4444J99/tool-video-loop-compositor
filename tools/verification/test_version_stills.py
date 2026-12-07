"""Contract tests for generated stills and their publication on replay cards."""
from __future__ import annotations
import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from tools.paths import REPO_ROOT
from tools.publishing import version_stills as vs
from simvltanea.browser import browser_shell

# For each replay, words that its own catalog description and its alt text both contain, so the alt text is
# tied to what the replay is and cannot drift into a generic sentence.
SHARED_WORDS = {
    'authored-loops': 'layout', 'seamed-slices': 'cropped', 'spatial-audio': 'sound',
    'viewport-composition': 'panels', 'studio-authored': 'authored', 'studio-strips': 'strips',
    'studio-instant': 'immediate-play', 'studio-library': 'library', 'modular-lab': 'instrument',
    'modular-continuous': 'continuous', 'modular-preload': 'prepare', 'modular-integrated': 'integrated',
}
COUNT_WORDS = {'Three': 3, 'Four': 4}

# Internal edges visible in each committed picture.  Most stills use equal
# columns; the library Studio has the three staggered edges of its four-cell
# grid.  Each tuple is (axis, coordinate, range start, range end).
THREE_COLUMN_BOUNDARIES = (('x', 160, 0, 270), ('x', 320, 0, 270))
FOUR_COLUMN_BOUNDARIES = (('x', 120, 0, 270), ('x', 240, 0, 270), ('x', 360, 0, 270))
PANEL_BOUNDARIES = {
    slug: (FOUR_COLUMN_BOUNDARIES if slug.startswith('modular-') else THREE_COLUMN_BOUNDARIES)
    for slug in SHARED_WORDS
}
PANEL_BOUNDARIES['studio-library'] = (
    ('x', 240, 0, 270), ('y', 170, 0, 240), ('y', 95, 240, 480),
)


class VersionStillTests(unittest.TestCase):
    def test_every_local_replay_has_one_valid_bounded_png(self):
        records = vs.records()
        self.assertEqual(len(records), 12)
        for item in records:
            data = (vs.OUTPUT / f"{item['slug']}.png").read_bytes()
            self.assertTrue(data.startswith(b'\x89PNG\r\n\x1a\n'), item['slug'])
            self.assertEqual(vs.png_size(data), (vs.WIDTH, vs.HEIGHT), item['slug'])
            self.assertLessEqual(len(data), vs.MAX_BYTES, item['slug'])

    def test_stills_are_distinct_except_where_the_visible_plan_is_the_same(self):
        by_hash = {}
        for item in vs.records():
            by_hash.setdefault(hashlib.sha256((vs.OUTPUT / f"{item['slug']}.png").read_bytes()).hexdigest(),
                               set()).add(item['slug'])
        for slugs in by_hash.values():
            if len(slugs) > 1:
                self.assertIn(slugs, vs.SAME_PICTURE)

    def test_alt_text_is_unique_states_a_count_and_matches_the_replay_description(self):
        alt = json.loads(vs.ALT_FILE.read_text(encoding='utf-8'))
        records = {item['slug']: item for item in vs.records()}
        self.assertEqual(set(alt), set(records))
        self.assertEqual(vs.ALT_TEXT, alt)  # one copy: the packaged JSON
        self.assertEqual(len(set(alt.values())), len(alt))
        self.assertEqual(set(SHARED_WORDS), set(records))
        for slug, text in alt.items():
            self.assertRegex(text, r'^[A-Z].+\.$')
            self.assertIn(text.split()[0], COUNT_WORDS, slug)  # how many loops are shown
            self.assertNotIn('screenshot', text.lower())
            self.assertNotIn('Several', text)
            word = SHARED_WORDS[slug]
            self.assertIn(word, records[slug]['description'].lower(), slug)
            self.assertIn(word, text.lower(), slug)

    def test_alt_count_matches_visible_panel_boundaries(self):
        """The count word is backed by edges in the PNG, not merely by prose."""
        from PIL import Image
        alt = json.loads(vs.ALT_FILE.read_text(encoding='utf-8'))
        self.assertEqual(set(PANEL_BOUNDARIES), set(alt))
        for slug, text in alt.items():
            picture = Image.open(vs.OUTPUT / f'{slug}.png').convert('RGB')
            boundaries = PANEL_BOUNDARIES[slug]
            self.assertEqual(len(boundaries) + 1, COUNT_WORDS[text.split()[0]], slug)
            for axis, position, start, end in boundaries:
                # Layout rounding and a gutter can move the actual colour edge a
                # few pixels away from the mathematical divider.
                contrasts = []
                for edge in range(position - 12, position + 13):
                    if axis == 'x':
                        pairs = ((picture.getpixel((edge - 1, offset)), picture.getpixel((edge, offset)))
                                 for offset in range(start, end))
                    else:
                        pairs = ((picture.getpixel((offset, edge - 1)), picture.getpixel((offset, edge)))
                                 for offset in range(start, end))
                    contrasts.append(sum(sum(abs(left[channel] - right[channel]) for channel in range(3))
                                         for left, right in pairs) / (end - start))
                contrast = max(contrasts)
                self.assertGreater(contrast, 5, f'{slug}: no visible boundary at {axis}={position}')

    def test_the_two_versions_that_share_a_picture_say_so(self):
        alt = json.loads(vs.ALT_FILE.read_text(encoding='utf-8'))
        self.assertIn('same picture', alt['seamed-slices'])
        self.assertIn('same picture', alt['spatial-audio'])
        self.assertEqual(alt['seamed-slices'].split(';', 1)[0],
                         alt['spatial-audio'].split(';', 1)[0])

    def test_the_encoder_is_deterministic_and_keeps_the_committed_pictures(self):
        from PIL import Image
        import io
        for item in vs.records():
            data = (vs.OUTPUT / f"{item['slug']}.png").read_bytes()
            self.assertEqual(vs.palette_png(data), vs.palette_png(data))  # same pixels, same bytes
            kept = Image.open(io.BytesIO(vs.palette_png(data))).convert('RGB')
            self.assertEqual(kept.tobytes(), Image.open(io.BytesIO(data)).convert('RGB').tobytes(),
                             item['slug'])  # a 64-colour picture loses nothing when encoded again

    def test_cards_publish_fixed_lazy_images_with_the_alt_text_the_json_holds(self):
        alt = json.loads(vs.ALT_FILE.read_text(encoding='utf-8'))
        self.assertEqual(browser_shell.VERSION_STILL_ALT, alt)
        page = browser_shell.ITERATIONS_HTML
        for slug, text in alt.items():
            self.assertIn(f'src="visual-proof/versions/{slug}.png" width="480" height="270" loading="lazy" '
                          f'alt="{text.replace(chr(34), "&quot;")}"', page)

    def test_the_built_site_carries_every_card_image_and_nothing_else_in_that_folder(self):
        from tools.publishing.build_studio_site import build_studio_site
        from tools.verification.verify_studio_accessibility import write_fixture_library
        page = browser_shell.ITERATIONS_HTML
        with tempfile.TemporaryDirectory() as folder:
            write_fixture_library(Path(folder) / 'library')
            build_studio_site(Path(folder) / 'site', library=Path(folder) / 'library')
            built = Path(folder) / 'site' / 'visual-proof' / 'versions'
            self.assertEqual({path.name for path in built.iterdir()}, {f"{item['slug']}.png" for item in vs.records()})
            for item in vs.records():
                self.assertIn(f'src="visual-proof/versions/{item["slug"]}.png"', page)
                self.assertEqual((built / f"{item['slug']}.png").read_bytes(),
                                 (vs.OUTPUT / f"{item['slug']}.png").read_bytes())


if __name__ == '__main__':
    unittest.main()
