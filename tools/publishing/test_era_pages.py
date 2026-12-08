from html import escape
from html.parser import HTMLParser
import copy
import tempfile
import unittest
from pathlib import Path

from simvltanea.browser import ENGINEERED_ITERATIONS
from simvltanea.browser.browser_shell import _iteration_cards
from tools.publishing.about_page import public_pages
from tools.publishing.era_pages import build_eras, era_pages, era_path, era_url
from tools.publishing.process_timeline import load_timeline, validate
from tools.publishing.site_feeds import page_urls


class Collect(HTMLParser):
    def __init__(self):
        super().__init__()
        self.ids, self.hrefs, self.srcs, self.scripts, self.cards = [], [], [], 0, []

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        self.ids.extend([a['id']] if 'id' in a else [])
        self.hrefs.extend([a['href']] if 'href' in a else [])
        self.srcs.extend([a['src']] if 'src' in a else [])
        self.scripts += tag == 'script'
        if tag == 'li' and 'iteration' in (a.get('class') or '').split():
            self.cards.append(a['id'])


def parsed(html: bytes) -> Collect:
    p = Collect()
    p.feed(html.decode())
    return p


class EraPageTests(unittest.TestCase):
    def test_every_catalog_entry_belongs_to_exactly_one_era(self):
        eras = build_eras()
        placed = [r['slug'] for era in eras for r in era['records']]
        self.assertEqual(sorted(placed), sorted(r['slug'] for r in ENGINEERED_ITERATIONS))
        self.assertEqual(len(placed), len(set(placed)))

    def test_counts_sum_to_catalog_and_timeline_totals(self):
        eras = build_eras()
        self.assertEqual(sum(len(e['records']) for e in eras), len(ENGINEERED_ITERATIONS))
        self.assertEqual(sum(len(e['events']) for e in eras), len(load_timeline()))
        self.assertEqual(sum(sum(1 for r in e['records'] if r['kind'] == 'tag') for e in eras),
                         sum(1 for r in ENGINEERED_ITERATIONS if r['kind'] == 'tag'))

    def test_three_eras_in_date_order_with_data_driven_names(self):
        eras = build_eras()
        self.assertEqual([e['slug'] for e in eras], ['tripticks', 'portvs', 'simvltanea'])
        self.assertEqual([e['start'] for e in eras], sorted(e['start'] for e in eras))
        self.assertEqual(set(era_pages()), {era_path(e['slug']) for e in eras})

    def test_each_page_shows_its_dated_intro_and_cards_match_the_catalog(self):
        eras, pages = build_eras(), era_pages()
        for era in eras:
            html = pages[era_path(era['slug'])].decode()
            self.assertIn(f'<time datetime="{era["start"]}">', html)
            self.assertIn(escape(era['opening']['body']), html)
            self.assertEqual(parsed(html.encode()).cards, ['v-' + r['slug'] for r in era['records']])
            self.assertEqual(sorted(r['date'] for r in era['records']), [r['date'] for r in era['records']])
        catalog_cards = parsed(_iteration_cards(ENGINEERED_ITERATIONS).encode()).cards
        on_pages = [c for e in eras for c in parsed(pages[era_path(e['slug'])]).cards]
        self.assertEqual(sorted(on_pages), sorted(catalog_cards))

    def test_links_resolve_ids_are_unique_and_pages_are_static(self):
        site_pages = public_pages()
        known = set(site_pages)
        for era in build_eras():
            page = parsed(site_pages[era_path(era['slug'])])
            self.assertEqual(len(page.ids), len(set(page.ids)))
            self.assertEqual(page.scripts, 0)
            for href in page.hrefs:
                if '://' in href or href.startswith('#'):
                    continue
                self.assertTrue(href.startswith('/'), href)
                target = href.split('#')[0]
                if target.startswith('/iterations/era/') or target in ('/about/', '/history/', '/terms/', '/not-recovered/'):
                    self.assertIn(target.lstrip('/') + 'index.html', known, href)
            for src in page.srcs:
                self.assertTrue(src.startswith(('/visual-proof/', '/editions/')) or src.endswith('.svg'), src)

    def test_previous_and_next_era_links(self):
        eras, pages = build_eras(), era_pages()
        first, middle, last = (pages[era_path(e['slug'])].decode() for e in eras)
        self.assertNotIn('rel="prev"', first)
        self.assertIn('rel="next" href="/iterations/era/portvs/"', first)
        self.assertIn('rel="prev" href="/iterations/era/tripticks/"', middle)
        self.assertIn('rel="next" href="/iterations/era/simvltanea/"', middle)
        self.assertIn('rel="prev" href="/iterations/era/portvs/"', last)
        self.assertNotIn('rel="next"', last)

    def test_iterations_page_links_the_three_eras(self):
        from simvltanea.browser.browser_shell import _shell_html
        html = _shell_html('iterations')
        for era in build_eras():
            self.assertIn(f'href="/iterations/era/{era["slug"]}/"', html)

    def test_pages_are_in_the_sitemap_source(self):
        with tempfile.TemporaryDirectory() as tmp:
            site = Path(tmp)
            for name, data in era_pages().items():
                (site / name).parent.mkdir(parents=True, exist_ok=True)
                (site / name).write_bytes(data)
            urls = page_urls(site)
        for era in build_eras():
            self.assertIn(era_url(era['slug']), urls)

    def test_a_catalog_entry_before_the_first_era_is_rejected(self):
        early = [dict(ENGINEERED_ITERATIONS[0], slug='too-early', date='2000-01-01')]
        # Eras start at the first timeline entry, so an older record falls in no era.
        with self.assertRaises(ValueError):
            build_eras(catalog=list(ENGINEERED_ITERATIONS) + early)

    def test_era_field_validation(self):
        entries = copy.deepcopy(load_timeline())
        validate(entries)
        broken = copy.deepcopy(entries)
        del broken[0]['era']
        with self.assertRaises(ValueError):
            validate(broken)
        broken = copy.deepcopy(entries)
        broken[1]['era']['slug'] = broken[0]['era']['slug']
        with self.assertRaises(ValueError):
            validate(broken)
        broken = copy.deepcopy(entries)
        broken[1]['era'] = {'slug': 'Bad Slug', 'name': 'x'}
        with self.assertRaises(ValueError):
            validate(broken)


if __name__ == '__main__':
    unittest.main()


class _Links(HTMLParser):
    def __init__(self):
        super().__init__()
        self.links, self._cur = [], None

    def handle_starttag(self, tag, attrs):
        if tag == 'a':
            a = dict(attrs)
            self._cur = [a.get('href'), a.get('aria-label'), '']
        elif tag == 'img' and self._cur is not None:
            self._cur[2] += dict(attrs).get('alt') or ''

    def handle_data(self, data):
        if self._cur is not None:
            self._cur[2] += data

    def handle_endtag(self, tag):
        if tag == 'a' and self._cur is not None:
            href, label, text = self._cur
            self.links.append((href, (label or text).strip()))
            self._cur = None


class EraLinkNameTests(unittest.TestCase):
    def test_no_two_links_share_an_accessible_name_but_differ_in_target(self):
        for path, html in era_pages().items():
            parser = _Links()
            parser.feed(html.decode())
            targets = {}
            for href, name in parser.links:
                targets.setdefault(name, set()).add(href)
            clashes = {name: hrefs for name, hrefs in targets.items() if len(hrefs) > 1}
            self.assertEqual(clashes, {}, path)
