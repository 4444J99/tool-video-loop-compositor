"""#373: every public page outside the Studio carries link-preview tags and a title card, and the checks that
read them back fail a page that lacks them.

The site is built by the real Pages build path (``build_studio_site`` with a small local library); the tests
then read it the way a link-preview crawler does, plant faults in copies of it, and check that each one is named.
"""
from __future__ import annotations

import shutil
import tempfile
import unittest
from pathlib import Path

from simvltanea.browser import ENGINEERED_ITERATIONS, PUBLIC_SITE_URL, SHARE_PREVIEW_SIZE
from simvltanea.browser.edition_diagrams import configuration_png, configuration_svg, diagram_alt, diagram_path
from simvltanea.browser.browser_iterations import catalog_counts
from tools.publishing import page_previews as pp
from tools.publishing.build_studio_site import build_studio_site
from tools.publishing.site_feeds import page_url
from tools.verification import verify_public_site
from tools.verification.verify_studio_accessibility import write_fixture_library

PAGE = ('<!doctype html><html lang="en"><head><meta charset="utf-8"><title>About SIMVLTANEA</title></head>'
        '<body><main><h1>About</h1><p>SIMVLTANEA is software for independently clocked simultaneous loops of '
        'picture and sound.</p></main></body></html>')


class BuiltSiteTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = Path(tempfile.mkdtemp(prefix='page-previews-test-'))
        write_fixture_library(cls.temp / 'library')
        build_studio_site(cls.temp / 'site', library=cls.temp / 'library')
        cls.site = cls.temp / 'site'

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.temp, ignore_errors=True)

    def copy(self) -> Path:
        target = Path(tempfile.mkdtemp(prefix='page-previews-copy-'))
        self.addCleanup(shutil.rmtree, target, ignore_errors=True)
        shutil.copytree(self.site, target / 'site')
        return target / 'site'

    def test_the_site_walk_finds_the_catalog_and_every_replay_but_no_studio_or_frozen_page(self):
        pages = pp.public_pages(self.site)
        self.assertIn('iterations.html', pages)
        self.assertEqual(len([name for name in pages
                              if name.startswith('iterations/') and not name.startswith('iterations/era/')]), 12)
        self.assertEqual([name for name in pages if name.startswith('iterations/era/')],
                         [f'iterations/era/{era}/index.html' for era in ('portvs', 'simvltanea', 'tripticks')])
        self.assertEqual(len([name for name in pages if name.startswith('versions/')]),
                         sum(bool(item.get('url')) for item in ENGINEERED_ITERATIONS))
        self.assertFalse(set(pages) & {*pp.STUDIO_PAGES, '404.html'})
        self.assertFalse([name for name in pages if '/original/' in name])

    def test_every_public_page_has_its_tags_and_card(self):
        self.assertEqual(pp.preview_problems(self.site), [])
        for name in pp.public_pages(self.site):
            with self.subTest(page=name):
                page = pp.read_page(self.site / name)
                url = page_url(name)
                self.assertEqual(page.canonical, [url])
                self.assertEqual(page.meta['og:url'], [url])
                self.assertEqual(page.meta['og:title'], [page.title])
                self.assertTrue(page.meta['description'][0].strip())
                self.assertEqual(page.meta['twitter:card'], ['summary_large_image'])
                image = page.meta['og:image'][0]
                self.assertTrue(image.startswith(PUBLIC_SITE_URL), image)
                data = (self.site / image[len(PUBLIC_SITE_URL):]).read_bytes()
                self.assertEqual(pp.png_size(data), SHARE_PREVIEW_SIZE)

    def test_public_editions_have_shareable_pages_whose_head_uses_the_diagram(self):
        html = (self.site / "iterations.html").read_text(encoding="utf-8")
        self.assertIn('.edition-diagram{height:auto;object-fit:contain}', html)
        manifest = __import__("json").loads((self.site / "manifest.json").read_text())["files"]
        public = [item for item in ENGINEERED_ITERATIONS if item.get("configuration")]
        self.assertTrue(public)
        for item in public:
            path = diagram_path(item["slug"])
            self.assertEqual((self.site / path).read_bytes(), configuration_svg(item["configuration"]))
            self.assertIn(path, manifest)
            self.assertIn(f'alt="{diagram_alt(item["configuration"])}"', html)
            page = pp.read_page(self.site / f'editions/{item["source_id"]}/index.html')
            preview = diagram_path(item["slug"], "png")
            self.assertEqual((self.site / preview).read_bytes(), configuration_png(item["configuration"]))
            self.assertEqual(page.meta["og:image"], [PUBLIC_SITE_URL + preview])
            self.assertEqual(page.meta["twitter:image"], [PUBLIC_SITE_URL + preview])
            self.assertEqual(page.meta["og:image:alt"], [diagram_alt(item["configuration"])])
            self.assertIn(preview, manifest)
        withheld = [item for item in ENGINEERED_ITERATIONS
                    if item["kind"] == "edition" and not item.get("configuration")]
        self.assertTrue(withheld)
        for item in withheld:
            self.assertNotIn(f'edition-configuration-{item["slug"]}', html)

    def test_the_catalog_keeps_the_tags_written_in_its_own_source(self):
        page = pp.read_page(self.site / 'iterations.html')
        for key in ('description', 'og:title', 'og:image', 'twitter:image'):
            self.assertEqual(len(page.meta[key]), 1, key)  # the build added nothing twice
        self.assertEqual(len(page.canonical), 1)
        playable, editions, milestones = catalog_counts()
        counts = f'{playable} playable versions, {editions} editions, {milestones} milestones'
        self.assertIn(counts, page.meta['description'][0])
        self.assertEqual(page.meta['description'], page.meta['og:description'])
        self.assertNotIn('All 40 engineered versions', page.meta['description'][0])

    def test_a_replay_describes_itself_in_its_own_words(self):
        page = pp.read_page(self.site / 'iterations/authored-loops/index.html')
        self.assertTrue(page.meta['description'][0].startswith('The initial silent native-media renderer'))

    def test_each_card_is_drawn_from_its_own_page_and_the_same_page_gives_the_same_bytes(self):
        names = [name for name in pp.public_pages(self.site)
                 if not name.startswith(('editions/', 'versions/'))]
        cards = {name: (self.site / pp.preview_file(name)).read_bytes() for name in names}
        self.assertTrue(all(cards.values()))
        for name, card in cards.items():
            expected = pp.title_card_png(pp.card_title(pp.read_page(self.site / name)))
            self.assertEqual(card, expected, name)
        again = pp.title_card_png(pp.card_title(pp.read_page(self.site / 'iterations.html')))
        self.assertEqual(again, cards['iterations.html'])

    def test_each_playable_version_uses_its_capture_or_an_honest_title_card(self):
        playable = [item for item in ENGINEERED_ITERATIONS if item.get('url')]
        images, cards = [], []
        for item in playable:
            page = pp.read_page(self.site / f'versions/{item["slug"]}/index.html')
            image = page.meta['og:image'][0]
            self.assertEqual(image, page.meta['twitter:image'][0])
            still = self.site / f'visual-proof/versions/{item["slug"]}.png'
            expected_alt = (f'SIMVLTANEA version {item["title"]}, {item["date"]}, over its captured still.'
                            if still.is_file() else f'SIMVLTANEA: {pp.card_title(page)}.')
            self.assertEqual(page.meta['og:image:alt'], [expected_alt])
            relative = image[len(PUBLIC_SITE_URL):]
            self.assertEqual(relative, f'previews/version-{item["slug"]}.png')
            card = (self.site / relative).read_bytes()
            self.assertEqual(pp.png_size(card), SHARE_PREVIEW_SIZE)
            self.assertLessEqual(len(card), pp.MAX_PREVIEW_BYTES)
            expected = (pp.version_card_png(still.read_bytes(), item['title'], item['date'])
                        if still.is_file() else pp.title_card_png(pp.card_title(page)))
            self.assertEqual(card, expected)
            images.append(image); cards.append(card)
        self.assertEqual(len(images), len(playable))
        self.assertEqual(len(set(images)), len(playable))
        self.assertEqual(len(set(cards)), len(playable))

    def test_version_card_fits_the_entire_still_above_the_text_band(self):
        still = self.site / 'visual-proof/versions/authored-loops.png'
        source_width, source_height, source = pp._rgb_png(still.read_bytes())
        _, _, card = pp._rgb_png(pp.version_card_png(still.read_bytes(), 'A', '2000-01-01'))
        scale = min(1200 / source_width, 380 / source_height)
        drawn_width, drawn_height = int(source_width * scale), int(source_height * scale)
        left, top = (1200 - drawn_width) // 2, (380 - drawn_height) // 2
        # Both the first and final source rows survive; the old fixed crop never sampled the lower rows.
        self.assertEqual(card[top][left], source[0][0])
        self.assertEqual(card[top + drawn_height - 1][left], source[int((drawn_height - 1) / scale)][0])
        # Interior and right-edge columns too: a card that placed the still but sampled the wrong columns fails.
        for x in (drawn_width // 4, drawn_width // 2, drawn_width - 1):
            for y in (0, drawn_height // 2, drawn_height - 1):
                self.assertEqual(card[top + y][left + x], source[min(int(y / scale), source_height - 1)][min(int(x / scale), source_width - 1)],
                                 (x, y))

    def test_a_page_added_later_is_covered_by_the_walk(self):
        site = self.copy()
        (site / 'about.html').write_text(PAGE, encoding='utf-8')
        self.assertTrue(any('about.html: missing og:image' in problem for problem in pp.preview_problems(site)))
        # write_page_previews refuses to replace the cards already there; the new page is written on a fresh tree.
        fresh = Path(tempfile.mkdtemp(prefix='page-previews-fresh-'))
        self.addCleanup(shutil.rmtree, fresh, ignore_errors=True)
        (fresh / 'about.html').write_text(PAGE, encoding='utf-8')
        self.assertEqual(pp.write_page_previews(fresh), ['about.html'])
        self.assertEqual(pp.preview_problems(fresh), [])
        page = pp.read_page(fresh / 'about.html')
        self.assertEqual(page.canonical, [PUBLIC_SITE_URL + 'about.html'])
        self.assertEqual(page.meta['og:image'], [PUBLIC_SITE_URL + 'previews/about.png'])
        self.assertTrue(page.meta['description'][0].startswith('SIMVLTANEA is software'))

    def test_a_missing_og_image_fails(self):
        site = self.copy()
        path = site / 'iterations.html'
        text = path.read_text(encoding='utf-8')
        path.write_text(text.replace('property="og:image"', 'property="og:imag"'), encoding='utf-8')
        self.assertTrue(any('iterations.html: missing og:image' in problem for problem in pp.preview_problems(site)))
        errors: list[str] = []
        verify_public_site.validate_page_previews(site, errors)
        self.assertTrue(any('missing og:image' in error for error in errors), errors)

    def test_a_missing_description_title_or_canonical_fails(self):
        for needle, expected in (('<meta name="description"', 'missing description'),
                                 ('<meta property="og:title"', 'missing og:title'),
                                 ('<link rel="canonical"', 'exactly one canonical link')):
            with self.subTest(removed=needle):
                site = self.copy()
                path = site / 'iterations.html'
                path.write_text(path.read_text(encoding='utf-8').replace(needle, '<!--' + needle[1:]), encoding='utf-8')
                self.assertTrue(any(expected in problem for problem in pp.preview_problems(site)), expected)

    def test_a_relative_or_mismatched_url_fails(self):
        site = self.copy()
        path = site / 'iterations.html'
        text = path.read_text(encoding='utf-8')
        text = text.replace(f'content="{PUBLIC_SITE_URL}previews/iterations.png"', 'content="previews/iterations.png"')
        text = text.replace(f'<link rel="canonical" href="{PUBLIC_SITE_URL}iterations.html">',
                            '<link rel="canonical" href="/iterations.html">')
        path.write_text(text, encoding='utf-8')
        problems = pp.preview_problems(site)
        self.assertTrue(any('og:image must be an absolute URL' in problem for problem in problems), problems)
        self.assertTrue(any('exactly one canonical link' in problem for problem in problems), problems)

    def test_two_pages_declaring_the_same_card_fail(self):
        site = self.copy()
        pages = [site / f'versions/{item["slug"]}/index.html'
                 for item in ENGINEERED_ITERATIONS if item.get('url')][:2]
        first, second = (pp.read_page(path) for path in pages)
        text = pages[1].read_text(encoding='utf-8')
        text = text.replace(second.meta['og:image'][0], first.meta['og:image'][0])
        pages[1].write_text(text, encoding='utf-8')
        self.assertTrue(any('og:image duplicates the card' in problem for problem in pp.preview_problems(site)))

    def test_an_image_that_is_missing_or_not_a_card_fails(self):
        site = self.copy()
        (site / 'previews/iterations.png').unlink()
        (site / 'previews/iterations-spatial-audio.png').write_bytes(b'not a png')
        problems = pp.preview_problems(site)
        self.assertTrue(any('iterations.html: og:image' in problem and 'maps to no built file' in problem
                            for problem in problems), problems)
        self.assertTrue(any('spatial-audio/index.html' in problem and 'not a plain 1200x630 PNG' in problem
                            for problem in problems), problems)

    def test_an_image_with_a_text_chunk_fails(self):
        site = self.copy()
        card = site / 'previews/iterations.png'
        data = card.read_bytes()
        import struct, zlib
        text = b'Comment\x00private'
        chunk = struct.pack('>I', len(text)) + b'tEXt' + text + struct.pack('>I', zlib.crc32(b'tEXt' + text))
        end = data.rindex(b'\x00\x00\x00\x00IEND')
        card.write_bytes(data[:end] + chunk + data[end:])
        self.assertTrue(any('iterations.html' in problem and 'not a plain' in problem
                            for problem in pp.preview_problems(site)))

    def test_the_command_checks_a_pages_build_and_leaves_other_sites_alone(self):
        errors: list[str] = []
        verify_public_site.validate_page_previews(self.site, errors)
        self.assertEqual(errors, [])
        bare = Path(tempfile.mkdtemp(prefix='page-previews-bare-'))
        self.addCleanup(shutil.rmtree, bare, ignore_errors=True)
        (bare / 'index.html').write_text(PAGE, encoding='utf-8')
        verify_public_site.validate_page_previews(bare, errors)  # no sitemap: not a Pages build
        self.assertEqual(errors, [])


class TitleCardTests(unittest.TestCase):
    def test_diagrams_without_recorded_geometry_are_glyphs_and_previews_carry_the_label(self):
        from simvltanea.browser.edition_diagrams import derive_configuration
        config = {"unit": "panels", "counts": [3, 4, 5, 6],
                  "layouts": [{"label": "PORTRAIT RELATIONAL GRID", "cells": []},
                              {"label": "LANDSCAPE RELATIONAL GRID", "cells": []}]}
        svg = configuration_svg(config).decode()
        self.assertEqual(svg.count('class="glyph"'), 2)
        self.assertNotIn('class="cell"', svg)
        self.assertIn("3–6", svg)
        blank = {"unit": "panels", "counts": [3, 4, 5, 6], "layouts": [{"label": "X", "cells": []}]}
        labelled = configuration_png(config)
        self.assertEqual(labelled, configuration_png(config))
        # the notice occupies the top band of the card; a card with no label would leave it empty
        import struct, zlib
        width, height = struct.unpack(">II", labelled[16:24])
        idat = labelled[labelled.index(b"IDAT") + 4:labelled.index(b"IEND") - 8]
        raw = zlib.decompress(idat)
        stride = 1 + 3 * width
        band = [raw[row * stride + 1:(row + 1) * stride] for row in range(40, 90)]
        self.assertTrue(any(set(line[i:i + 3] for i in range(0, len(line), 3)) != {b"\x10\x11\x14"} for line in band))
        self.assertNotEqual(configuration_png(blank), labelled)

    def test_a_card_is_a_plain_png_of_the_advertised_size(self):
        data = pp.title_card_png('Iterations')
        self.assertEqual(pp.png_size(data), SHARE_PREVIEW_SIZE)
        self.assertLess(len(data), pp.MAX_PREVIEW_BYTES)

    def test_a_long_title_wraps_and_an_endless_one_is_cut(self):
        self.assertEqual(pp.png_size(pp.title_card_png('Modular Lab — continuous playback and prepared successors')), SHARE_PREVIEW_SIZE)
        endless = pp.title_card_png('word ' * 400)
        self.assertEqual(pp.png_size(endless), SHARE_PREVIEW_SIZE)
        self.assertNotEqual(endless, pp.title_card_png('word'))

    def test_the_font_draws_only_what_it_has(self):
        self.assertEqual(pp.drawable('Modular Lab — v1.1 ✦'), 'MODULAR LAB - V1.1 ?')
        self.assertTrue(all(char in pp.GLYPH_ROWS for char in pp.drawable('Any title: “quoted”, (and) more!')))

    def test_different_titles_give_different_cards(self):
        self.assertNotEqual(pp.title_card_png('Process'), pp.title_card_png('About'))

    def test_a_wide_word_is_broken_rather_than_dropped(self):
        self.assertEqual(pp.wrap('A' * 40, 17, 4), ['A' * 17, 'A' * 17, 'A' * 6])
        self.assertIsNone(pp.wrap('A ' * 40, 17, 1))


class WriteGuardsTests(unittest.TestCase):
    def stage(self, **pages: str) -> Path:
        site = Path(tempfile.mkdtemp(prefix='page-previews-stage-'))
        self.addCleanup(shutil.rmtree, site, ignore_errors=True)
        for name, text in pages.items():
            path = site / name.replace('__', '/')
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding='utf-8')
        return site

    def test_noindex_404_studio_and_frozen_pages_are_left_alone(self):
        noindex = PAGE.replace('<title>', '<meta name="robots" content="noindex"><title>')
        site = self.stage()
        for name, text in (('about.html', PAGE), ('hidden.html', noindex), ('404.html', PAGE), ('watch.html', PAGE),
                           ('iterations/x/original/index.html', PAGE)):
            path = site / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding='utf-8')
        self.assertEqual(pp.write_page_previews(site), ['about.html'])
        for name in ('hidden.html', '404.html', 'watch.html', 'iterations/x/original/index.html'):
            self.assertEqual((site / name).read_text(encoding='utf-8'), PAGE if 'hidden' not in name else noindex)

    def test_a_page_without_a_title_is_refused(self):
        site = self.stage()
        (site / 'about.html').write_text('<html><head></head><body><main><h1>x</h1></main></body></html>')
        with self.assertRaises(pp.PagePreviewError):
            pp.write_page_previews(site)

    def test_a_card_already_there_is_never_replaced(self):
        site = self.stage()
        (site / 'about.html').write_text(PAGE, encoding='utf-8')
        (site / 'previews').mkdir()
        (site / 'previews/about.png').write_bytes(b'mine')
        with self.assertRaises(pp.PagePreviewError):
            pp.write_page_previews(site)
        self.assertEqual((site / 'previews/about.png').read_bytes(), b'mine')

    def test_two_pages_cannot_share_a_card(self):
        site = self.stage()
        (site / 'a').mkdir()
        (site / 'a.html').write_text(PAGE, encoding='utf-8')
        (site / 'a/index.html').write_text(PAGE, encoding='utf-8')
        with self.assertRaises(pp.PagePreviewError):
            pp.write_page_previews(site)

    def test_a_page_keeps_its_own_description(self):
        own = PAGE.replace('</title>', '</title><meta name="description" content="My own words.">')
        site = self.stage()
        (site / 'about.html').write_text(own, encoding='utf-8')
        pp.write_page_previews(site)
        page = pp.read_page(site / 'about.html')
        self.assertEqual(page.meta['description'], ['My own words.'])
        self.assertEqual(page.meta['og:description'], ['My own words.'])


if __name__ == '__main__':
    unittest.main()
