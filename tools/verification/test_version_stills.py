"""Contract tests for generated stills and their publication on replay cards."""
from __future__ import annotations
import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from tools.paths import REPO_ROOT
from tools.publishing import version_stills as vs
from tools.publishing.build_studio_site import assemble_release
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

    def test_the_two_versions_that_share_a_picture_say_so(self):
        alt = json.loads(vs.ALT_FILE.read_text(encoding='utf-8'))
        self.assertIn('same picture', alt['seamed-slices'])
        self.assertIn('same picture', alt['spatial-audio'])

    def test_the_encoder_is_deterministic_and_the_committed_stills_survive_it(self):
        for item in vs.records():
            data = (vs.OUTPUT / f"{item['slug']}.png").read_bytes()
            self.assertEqual(vs.palette_png(data), vs.palette_png(data))
            self.assertEqual(vs.palette_png(data), data, item['slug'])  # already in its final, palette form

    def test_cards_publish_fixed_lazy_images_with_the_alt_text_the_json_holds(self):
        alt = json.loads(vs.ALT_FILE.read_text(encoding='utf-8'))
        self.assertEqual(browser_shell.VERSION_STILL_ALT, alt)
        page = browser_shell.ITERATIONS_HTML
        for slug, text in alt.items():
            self.assertIn(f'src="visual-proof/versions/{slug}.png" width="480" height="270" loading="lazy" '
                          f'alt="{text.replace(chr(34), "&quot;")}"', page)

    def test_the_built_site_carries_every_card_image_and_nothing_else_in_that_folder(self):
        page = browser_shell.ITERATIONS_HTML
        with tempfile.TemporaryDirectory() as folder:
            library = Path(folder) / 'library'
            (library / 'clips').mkdir(parents=True)
            (library / 'manifest.json').write_text(json.dumps({'schema': 'simvltanea.public-demo/1', 'clips': []}))
            output = Path(folder) / 'site'
            try:
                assemble_release(output, library, '0' * 40)
            except Exception as error:  # a fixture library is not a real one; the copy step runs before the walk
                if not (output / 'visual-proof' / 'versions').is_dir():
                    raise AssertionError(f'the still copy did not run: {error}')
            built = {path.name for path in (output / 'visual-proof' / 'versions').iterdir()}
            self.assertEqual(built, {f"{item['slug']}.png" for item in vs.records()})
            for item in vs.records():
                self.assertIn(f'src="visual-proof/versions/{item["slug"]}.png"', page)
                self.assertEqual((output / 'visual-proof' / 'versions' / f"{item['slug']}.png").read_bytes(),
                                 (vs.OUTPUT / f"{item['slug']}.png").read_bytes())


if __name__ == '__main__':
    unittest.main()
