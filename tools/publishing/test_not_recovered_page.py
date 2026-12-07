from html.parser import HTMLParser
import copy
from pathlib import Path
import tempfile
import unittest

from simvltanea.browser import ENGINEERED_ITERATIONS
from tools.publishing.about_page import public_pages
from tools.publishing.launch_files import write_launch_files
from tools.publishing.not_recovered_page import (
    NOT_RECOVERED_PATH, NOT_RECOVERED_URL, not_recovered, recovery_status, render_not_recovered)
from tools.publishing.process_timeline import load_timeline
from tools.publishing.site_feeds import page_urls, sitemap_paths


class Collect(HTMLParser):
    def __init__(self):
        super().__init__()
        self.ids, self.hrefs, self.scripts = [], [], 0

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        self.ids.extend([a['id']] if 'id' in a else [])
        self.hrefs.extend([a['href']] if 'href' in a else [])
        self.scripts += tag == 'script'


def parsed(html: bytes) -> Collect:
    p = Collect()
    p.feed(html.decode())
    return p


def listed(html: bytes) -> set[str]:
    return {i[2:] for i in parsed(html).ids if i.startswith('n-')}


class NotRecoveredPageTests(unittest.TestCase):
    def test_every_substituted_or_withheld_entry_is_listed_and_nothing_else_is(self):
        # Expected sets come from the raw catalog fields, not from the module's classifier.
        withheld = {i['slug'] for i in ENGINEERED_ITERATIONS
                    if i['kind'] == 'edition' and 'withheld' in i['description'].lower()}
        substituted = {i['slug'] for i in ENGINEERED_ITERATIONS if i['kind'] in ('replay', 'studio', 'lab')}
        unavailable = {i['slug'] for i in ENGINEERED_ITERATIONS
                       if not i.get('url')} - withheld
        self.assertTrue(withheld and substituted and unavailable)
        ids = parsed(render_not_recovered()).ids
        self.assertEqual(len(ids), len(set(ids)))
        self.assertEqual(listed(render_not_recovered()), withheld | substituted | unavailable)
        groups = not_recovered()
        self.assertEqual({i['slug'] for i in groups['withheld']}, withheld)
        self.assertEqual({i['slug'] for i in groups['substituted']}, substituted)
        self.assertEqual({i['slug'] for i in groups['unavailable']}, unavailable)

    def test_preserved_websites_are_not_listed(self):
        deployed = {i['slug'] for i in ENGINEERED_ITERATIONS if i['kind'] == 'deployment'}
        self.assertTrue(deployed)
        self.assertFalse(deployed & listed(render_not_recovered()))
        self.assertTrue(all(recovery_status(i) is None for i in ENGINEERED_ITERATIONS if i['kind'] == 'deployment'))

    def test_an_added_entry_is_listed_and_a_removed_one_is_not(self):
        catalog = list(copy.deepcopy(ENGINEERED_ITERATIONS))
        extra = dict(next(i for i in catalog if i['kind'] == 'edition' and 'withheld' in i['description']),
                     slug='withheld-edition-9', date='2026-10-09')
        self.assertNotIn('withheld-edition-9', listed(render_not_recovered()))
        self.assertIn('withheld-edition-9', listed(render_not_recovered(catalog + [extra])))
        gone = next(i for i in catalog if i['kind'] == 'studio')
        remaining = [i for i in catalog if i is not gone]
        self.assertNotIn(gone['slug'], listed(render_not_recovered(remaining)))

    def test_the_2017_media_section_comes_from_the_process_timeline(self):
        entry = next(e for e in load_timeline() if e['slug'] == 'p-tripticks-lineage')
        html = render_not_recovered().decode()
        self.assertIn('id="tripticks"', html)
        self.assertIn('unavailable original media', html)
        self.assertIn('href="/process.html#p-tripticks-lineage"', html)
        for link in entry['evidence']:
            self.assertIn(link['url'], html)
        with self.assertRaises(ValueError):
            render_not_recovered(entries=[e for e in load_timeline() if e['slug'] != 'p-tripticks-lineage'])

    def test_links_land_on_existing_records(self):
        html = render_not_recovered()
        playable = {i['slug'] for i in ENGINEERED_ITERATIONS if i.get('url')}
        catalog = {i['slug'] for i in ENGINEERED_ITERATIONS}
        process = {e['slug'] for e in load_timeline()}
        for href in parsed(html).hrefs:
            if href.startswith('/versions/'):
                self.assertIn(href.split('/')[2], playable)
            if href.startswith('/iterations.html#v-'):
                self.assertIn(href.split('#v-')[1], catalog)
            if href.startswith('/process.html#'):
                self.assertIn(href.split('#')[1], process)
        anchors = {h[1:] for h in parsed(html).hrefs if h.startswith('#')}
        self.assertTrue(anchors <= set(parsed(html).ids))

    def test_generated_text_only_deterministic_and_accessible(self):
        html = render_not_recovered()
        self.assertEqual(html, render_not_recovered())
        self.assertEqual(public_pages()[NOT_RECOVERED_PATH], html)
        text = html.decode()
        self.assertIn('<html lang="en">', text)
        self.assertEqual(text.count('<h1>'), 1)
        self.assertEqual(parsed(html).scripts, 0)
        self.assertIn('<a href="/not-recovered/" aria-current="page">Not recovered</a>', text)
        self.assertIn(f'<link rel="canonical" href="{NOT_RECOVERED_URL}">', text)
        self.assertNotRegex(text, r'<(img|iframe|script|form|video|audio)\b')
        self.assertNotRegex(text, r'(?i)https?://(?!loop-compositor-studio\.pages\.dev|github\.com|www\.youtube\.com/watch)')
        self.assertNotRegex(text, r'(/Users/|/home/|\.mov\b|\.mp4\b)')

    def test_sitemap_lists_it_and_about_and_process_link_to_it(self):
        with tempfile.TemporaryDirectory() as temp:
            site = Path(temp)
            write_launch_files(site, [])
            self.assertIn(NOT_RECOVERED_URL, page_urls(site))
            self.assertIn('not-recovered/', sitemap_paths((site / 'sitemap.xml').read_bytes()))
            self.assertIn('href="/not-recovered/"', (site / 'about/index.html').read_text())
        root = Path(__file__).resolve().parents[2]
        self.assertIn('/not-recovered/', (root / 'docs/ABOUT.md').read_text())
        from simvltanea.browser.browser_shell import _process_html
        self.assertIn('href="not-recovered/"', _process_html(''))


if __name__ == '__main__':
    unittest.main()
