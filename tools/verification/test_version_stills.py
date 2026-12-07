"""Contract tests for generated stills and their publication on replay cards."""
from __future__ import annotations
import hashlib
import json
import tempfile
import unittest
from io import BytesIO
from pathlib import Path
from unittest import mock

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


class VersionStillTests(unittest.TestCase):
    def test_every_local_replay_has_one_valid_bounded_png(self):
        from PIL import Image, UnidentifiedImageError
        records = vs.records()
        self.assertEqual(len(records), 12)
        for item in records:
            data = (vs.OUTPUT / f"{item['slug']}.png").read_bytes()
            self.assertTrue(data.startswith(b'\x89PNG\r\n\x1a\n'), item['slug'])
            try:
                with Image.open(BytesIO(data)) as still:
                    still.load()  # validate the complete image, not only its header
                    self.assertEqual(still.format, 'PNG', item['slug'])
                    self.assertEqual(still.size, (vs.WIDTH, vs.HEIGHT), item['slug'])
            except (UnidentifiedImageError, OSError) as error:
                self.fail(f"{item['slug']}: invalid PNG: {error}")
            self.assertLessEqual(len(data), vs.MAX_BYTES, item['slug'])

    def test_reproduction_check_uses_complete_real_capture_sets(self):
        with tempfile.TemporaryDirectory() as folder:
            first, second = Path(folder) / 'first', Path(folder) / 'second'
            first.mkdir(); second.mkdir()
            for item in vs.records():
                source = vs.OUTPUT / f"{item['slug']}.png"
                (first / source.name).write_bytes(source.read_bytes())
                (second / source.name).write_bytes(source.read_bytes())
            vs.verify_reproduction(first, second)
            changed = next(item['slug'] for item in vs.records() if item['slug'] not in vs.NOT_REPRODUCIBLE)
            (second / f'{changed}.png').write_bytes(b'changed')
            with self.assertRaisesRegex(vs.CaptureError, changed):
                vs.verify_reproduction(first, second)

    def test_verify_option_captures_twice_before_publishing(self):
        with tempfile.TemporaryDirectory() as folder:
            output = Path(folder) / 'published'

            def capture(destination, work):
                destination.mkdir(parents=True)
                for item in vs.records():
                    (destination / f"{item['slug']}.png").write_bytes(item['slug'].encode())
                return list(destination.iterdir())

            with mock.patch.object(vs, 'make_stills', side_effect=capture) as make:
                self.assertEqual(vs.main(['--verify', '--output', str(output)]), 0)
            self.assertEqual(make.call_count, 2)
            self.assertEqual({path.name for path in output.iterdir()},
                             {f"{item['slug']}.png" for item in vs.records()})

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
