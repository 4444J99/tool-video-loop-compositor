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

# Where the dividers between video panels sit in each committed picture, measured on the pictures themselves
# (most stills use equal columns; the Studio stills inset their stage by 14 px).  Each divider is a column at which
# the colour steps across (almost) the whole height of the panels.  `rows` is the band measured.
EQUAL_THREE = (160, 320)
EQUAL_FOUR = (119, 239, 359)
PANEL_DIVIDERS = {
    'authored-loops': EQUAL_THREE, 'seamed-slices': (163, 318), 'spatial-audio': (163, 318),
    'viewport-composition': (158, 318), 'studio-strips': EQUAL_THREE,
    'studio-authored': (250, 365), 'studio-instant': (235, 365),
    'modular-lab': EQUAL_FOUR, 'modular-continuous': EQUAL_FOUR, 'modular-preload': EQUAL_FOUR,
    'modular-integrated': EQUAL_FOUR,
}
PANEL_ROWS = {'studio-authored': (0, 150), 'studio-instant': (0, 150)}
# The library Studio is a staggered four-cell grid: one vertical gutter and one horizontal gutter in each half.
LIBRARY_STILL = 'studio-library'
TOLERANCE = 4          # layout rounding moves a colour edge a few pixels
MIN_STEP = 40          # summed RGB difference between neighbouring pixels that counts as a step
MIN_COVERAGE = 0.45    # share of the measured rows (or columns) that step at a divider
EDGE_MARGIN = 24       # steps this close to the picture or stage edge are the frame, not a divider


def step_coverage(picture, axis, position, lower, upper):
    """Share of pixels along the divider (rows lower..upper for a column) whose colour steps across `position`."""
    pixels = picture.load()
    count = 0
    for offset in range(lower, upper):
        before, after = ((pixels[position - 1, offset], pixels[position, offset]) if axis == 'x'
                         else (pixels[offset, position - 1], pixels[offset, position]))
        count += sum(abs(before[channel] - after[channel]) for channel in range(3)) > MIN_STEP
    return count / (upper - lower)


def column_dividers(picture, count, rows):
    """The `count` columns that step most consistently, ignoring the frame, at least 30 px apart."""
    width = picture.size[0]
    profile = sorted(((step_coverage(picture, 'x', x, *rows), x)
                      for x in range(EDGE_MARGIN, width - EDGE_MARGIN)), reverse=True)
    found = []
    for _, x in profile:
        if all(abs(x - other) > 30 for other in found):
            found.append(x)
        if len(found) == count:
            break
    return sorted(found)


def panel_dividers_are_visible(picture, expected, rows=(0, 270)):
    """True when the picture steps at every expected divider and nowhere else is a stronger candidate."""
    for position in expected:
        best = max(step_coverage(picture, 'x', x, *rows)
                   for x in range(position - TOLERANCE, position + TOLERANCE + 1))
        if best < MIN_COVERAGE:
            return False
    found = column_dividers(picture, len(expected), rows)
    return all(abs(a - b) <= TOLERANCE + 1 for a, b in zip(found, sorted(expected)))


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

    def test_no_two_stills_are_the_same_file(self):
        by_hash = {}
        for path in sorted(vs.OUTPUT.glob('*.png')):
            by_hash.setdefault(hashlib.sha256(path.read_bytes()).hexdigest(), []).append(path.name)
        self.assertEqual([names for names in by_hash.values() if len(names) > 1], [])
        self.assertEqual({path.stem for path in vs.OUTPUT.glob('*.png')}, {item['slug'] for item in vs.records()})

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
        """The count word is backed by dividers found in the PNG itself, not by a table agreeing with prose."""
        from PIL import Image
        alt = json.loads(vs.ALT_FILE.read_text(encoding='utf-8'))
        self.assertEqual(set(PANEL_DIVIDERS) | {LIBRARY_STILL}, set(alt))
        for slug, dividers in PANEL_DIVIDERS.items():
            self.assertEqual(len(dividers) + 1, COUNT_WORDS[alt[slug].split()[0]], slug)
            picture = Image.open(vs.OUTPUT / f'{slug}.png').convert('RGB')
            self.assertTrue(panel_dividers_are_visible(picture, dividers, PANEL_ROWS.get(slug, (0, 270))),
                            f'{slug}: the picture does not show dividers at {dividers}')

    def test_the_library_still_shows_its_four_cell_grid(self):
        from PIL import Image
        alt = json.loads(vs.ALT_FILE.read_text(encoding='utf-8'))
        self.assertEqual(COUNT_WORDS[alt[LIBRARY_STILL].split()[0]], 4)
        picture = Image.open(vs.OUTPUT / f'{LIBRARY_STILL}.png').convert('RGB')
        self.assertGreater(step_coverage(picture, 'x', 230, 20, 160), 0.8)  # gutter between the halves, above the player controls
        for position in (165, 176):                                           # gutter splitting the left half
            self.assertGreater(step_coverage(picture, 'y', position, 20, 225), 0.9)
        for position in (95, 105):                                            # gutter splitting the right half
            self.assertGreater(step_coverage(picture, 'y', position, 236, 460), 0.8)

    def test_the_divider_check_rejects_a_picture_with_a_different_layout(self):
        """Four strips under a three-panel alt text, and ordinary video content, must not pass."""
        from PIL import Image
        four = Image.open(vs.OUTPUT / 'modular-integrated.png').convert('RGB')
        self.assertFalse(panel_dividers_are_visible(four, EQUAL_THREE))
        three = Image.open(vs.OUTPUT / 'studio-strips.png').convert('RGB')
        self.assertFalse(panel_dividers_are_visible(three, EQUAL_FOUR))
        # a studio picture is not equal columns: the old equal-thirds positions find no divider there
        instant = Image.open(vs.OUTPUT / 'studio-instant.png').convert('RGB')
        self.assertFalse(panel_dividers_are_visible(instant, (160, 320), (0, 150)))
        self.assertTrue(panel_dividers_are_visible(instant, PANEL_DIVIDERS['studio-instant'], (0, 150)))

    def test_the_two_versions_that_share_a_layout_say_so(self):
        alt = json.loads(vs.ALT_FILE.read_text(encoding='utf-8'))
        self.assertIn('same layout', alt['seamed-slices'])
        self.assertIn('same layout', alt['spatial-audio'])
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
            # Catalog cards defer still bytes with data-src so first load stays under 150 KB (#641).
            self.assertIn(f'data-src="visual-proof/versions/{slug}.png" width="480" height="270" loading="lazy" '
                          f'alt="{text.replace(chr(34), "&quot;")}"', page)
            self.assertNotIn(f'iteration-still" src="visual-proof/versions/{slug}.png"', page)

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
                self.assertIn(f'data-src="visual-proof/versions/{item["slug"]}.png"', page)
                self.assertEqual((built / f"{item['slug']}.png").read_bytes(),
                                 (vs.OUTPUT / f"{item['slug']}.png").read_bytes())


if __name__ == '__main__':
    unittest.main()
