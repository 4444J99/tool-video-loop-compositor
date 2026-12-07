from html.parser import HTMLParser
import copy
from pathlib import Path
import re
import tempfile
import unittest

from simvltanea.browser import ENGINEERED_ITERATIONS
from tools.publishing.history_page import HISTORY_PATH, HISTORY_URL, build_sections, render_history
from tools.publishing.about_page import public_pages
from tools.publishing.launch_files import write_launch_files
from tools.publishing.process_timeline import load_timeline
from tools.publishing.site_feeds import page_urls, sitemap_paths


class Ids(HTMLParser):
    def __init__(self):
        super().__init__()
        self.ids, self.hrefs, self.scripts = [], [], 0

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if 'id' in a:
            self.ids.append(a['id'])
        if 'href' in a:
            self.hrefs.append(a['href'])
        self.scripts += tag == 'script'


def parsed(html: bytes) -> Ids:
    p = Ids()
    p.feed(html.decode())
    return p


class HistoryPageTests(unittest.TestCase):
    def test_every_event_and_playable_version_appears_exactly_once(self):
        ids = parsed(render_history()).ids
        self.assertEqual(len(ids), len(set(ids)))
        for entry in load_timeline():
            self.assertEqual(ids.count('e-' + entry['slug']), 1, entry['slug'])
        for item in ENGINEERED_ITERATIONS:
            self.assertEqual(ids.count('v-' + item['slug']), 1 if item.get('url') else 0, item['slug'])

    def test_the_page_is_generated_and_deterministic(self):
        self.assertEqual(render_history(), render_history())
        self.assertEqual(public_pages()[HISTORY_PATH], render_history())

    def test_cross_links_land_on_existing_fragments(self):
        html = render_history()
        process = {e['slug'] for e in load_timeline()}
        for href in parsed(html).hrefs:
            if href.startswith('/process.html#'):
                self.assertIn(href.split('#')[1], process)
            if href.startswith('/versions/'):
                self.assertTrue(any(i['slug'] == href.split('/')[2] and i.get('url') for i in ENGINEERED_ITERATIONS))
            if href.startswith('/iterations.html#v-'):
                self.assertIn(href.split('#v-')[1], {i['slug'] for i in ENGINEERED_ITERATIONS})
        anchors = {h[1:] for h in parsed(html).hrefs if h.startswith('#')}
        self.assertTrue(anchors <= set(parsed(html).ids))

    def test_unmatched_events_and_versions_are_listed_not_dropped(self):
        entries = load_timeline()
        catalog = list(copy.deepcopy(ENGINEERED_ITERATIONS))
        stray = dict(next(i for i in catalog if i.get('url')), slug='stray-version', date='2000-01-01')
        catalog.append(stray)
        sections = build_sections(entries, catalog)
        self.assertEqual([i['slug'] for i in sections['uncited-versions']], ['stray-version'])
        self.assertTrue(sections['uncited-events'])
        html = render_history(entries, catalog)
        self.assertIn(b'id="v-stray-version"', html)
        self.assertEqual(sum(len(v) for _, v in sections['cited']) + 1, sections['playable'])

    def test_duplicate_event_slugs_are_refused(self):
        entries = load_timeline()
        with self.assertRaises(ValueError):
            build_sections(entries + [entries[0]], ENGINEERED_ITERATIONS)

    def test_text_only_accessible_structure_with_counts_and_jump_links(self):
        html = render_history().decode()
        self.assertIn('<html lang="en">', html)
        self.assertEqual(html.count('<h1>'), 1)
        self.assertIn('<nav aria-label="Jump to a year and month">', html)
        self.assertIn('href="#m-2026-11"', html)
        self.assertRegex(html, r'\(\d+ events, \d+ versions\)')
        self.assertIn('<a href="/history/" aria-current="page">History</a>', html)
        self.assertIn(f'<link rel="canonical" href="{HISTORY_URL}">', html)
        self.assertIn('href="/feed.xml"', html)
        self.assertEqual(parsed(html.encode()).scripts, 0)
        self.assertNotRegex(html, r'<(img|iframe|script|form|video|audio)\b')
        self.assertNotRegex(html, r'(?i)https?://(?!loop-compositor-studio\.pages\.dev|github\.com)')

    def test_the_built_site_lists_the_page_in_the_sitemap_and_about_links_it(self):
        with tempfile.TemporaryDirectory() as temp:
            site = Path(temp)
            write_launch_files(site, [])
            self.assertIn(HISTORY_URL, page_urls(site))
            self.assertIn('history/', sitemap_paths((site / 'sitemap.xml').read_bytes()))
            self.assertIn('href="/history/"', (site / 'about/index.html').read_text())


if __name__ == '__main__':
    unittest.main()
