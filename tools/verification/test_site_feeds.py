"""#369: the site build writes a valid Atom feed and sitemap, read from the versions and process data."""
from __future__ import annotations

from pathlib import Path
import tempfile
import unittest
from xml.etree import ElementTree

from simvltanea.browser import ENGINEERED_ITERATIONS, PUBLIC_SITE_URL, stage_studio
from tools.publishing import site_feeds as sf
from tools.verification.verify_public_site import validate_feed_files

ATOM = '{http://www.w3.org/2005/Atom}'
PROCESS = """# Process

Intro that is not an entry.

## 2026-09-05 — The [incubator](x.md) becomes an engine

First paragraph with a [link](https://example.org/a) and `code`.

## 2026-12-02 — The deployed Studio is checked

Second entry text.
"""


class FeedTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.process = self.root / 'PROCESS.md'
        self.process.write_text(PROCESS, encoding='utf-8')
        self.site = self.root / 'site'
        stage_studio(self.site)

    def write(self):
        sf.write_feed_files(self.site, self.process)
        return (self.site / 'feed.xml').read_bytes(), (self.site / 'sitemap.xml').read_bytes()

    def test_feed_is_valid_atom_with_every_version_and_process_entry_newest_first(self):
        feed, _ = self.write()
        root = ElementTree.fromstring(feed)
        self.assertEqual(root.tag, ATOM + 'feed')
        # RFC 4287 4.1.1: a feed-level author unless every entry carries one.
        self.assertEqual(root.findtext(f'{ATOM}author/{ATOM}name'), sf.FEED_AUTHOR)
        self.assertTrue(root.findtext(ATOM + 'id') and root.findtext(ATOM + 'title') and root.findtext(ATOM + 'updated'))
        entries = root.findall(ATOM + 'entry')
        self.assertEqual(len(entries), len(ENGINEERED_ITERATIONS) + 2)
        ids = [entry.findtext(ATOM + 'id') for entry in entries]
        self.assertEqual(len(set(ids)), len(ids))
        for item in ENGINEERED_ITERATIONS:
            self.assertIn(f'tag:{sf.TAG_AUTHORITY},{item["date"]}:version/{item["slug"]}', ids)
            entry = next(entry for entry in entries
                         if entry.findtext(ATOM + 'id').endswith('/' + item['slug']))
            expected = (PUBLIC_SITE_URL + f'versions/{item["slug"]}/' if item.get('url') else
                        PUBLIC_SITE_URL + f'iterations.html#v-{item["slug"]}')
            self.assertEqual(entry.find(ATOM + 'link').get('href'), expected)
        stamps = [entry.findtext(ATOM + 'updated') for entry in entries]
        self.assertEqual(stamps, sorted(stamps, reverse=True))
        self.assertEqual(root.findtext(ATOM + 'updated'), stamps[0])
        for entry in entries:
            for tag in ('title', 'summary'):
                self.assertTrue((entry.findtext(ATOM + tag) or '').strip())
            self.assertTrue(entry.find(ATOM + 'link').get('href').startswith('https://'))

    def test_process_entries_carry_their_prose_without_link_markup(self):
        entries = {e['title']: e for e in sf.process_entries(self.process)}
        self.assertEqual(set(entries), {'The incubator becomes an engine', 'The deployed Studio is checked'})
        self.assertEqual(entries['The incubator becomes an engine']['summary'],
                         'First paragraph with a link and code.')
        self.assertEqual(entries['The incubator becomes an engine']['link'], PUBLIC_SITE_URL + 'process.html')

    def test_a_missing_process_file_leaves_only_the_versions(self):
        self.assertEqual(sf.process_entries(self.root / 'absent.md'), [])
        self.assertEqual(len(sf.feed_entries(self.root / 'absent.md')), len(ENGINEERED_ITERATIONS))

    def test_a_process_section_without_text_is_refused(self):
        self.process.write_text('## 2026-01-01 — Empty\n\n## 2026-01-02 — Next\n\ntext\n', encoding='utf-8')
        with self.assertRaises(sf.SiteFeedError):
            sf.process_entries(self.process)

    def test_the_test_fails_when_a_version_or_process_entry_is_missing_from_the_feed(self):
        feed, _ = self.write()
        ids = set(sf.feed_ids(feed))
        expected = {e['id'] for e in sf.feed_entries(self.process)}
        self.assertEqual(ids, expected)
        # a feed built from fewer entries is detectably different
        entries = sf.feed_entries(self.process)
        for dropped in (next(e for e in entries if e['kind'] == 'version'),
                        next(e for e in entries if e['kind'] == 'process')):
            short = sf.atom_feed([e for e in entries if e is not dropped])
            self.assertNotEqual(set(sf.feed_ids(short)), expected)
            self.assertNotIn(dropped['id'], sf.feed_ids(short))

    def test_the_same_inputs_give_the_same_bytes(self):
        first = self.write()
        for name in ('feed.xml', 'sitemap.xml'):
            (self.site / name).unlink()
        self.assertEqual(self.write(), first)

    def test_the_sitemap_lists_every_indexable_page_and_not_the_rest(self):
        (self.site / '404.html').write_text('<html><head></head></html>', encoding='utf-8')
        (self.site / 'hidden.html').write_text('<html><head><meta name="robots" content="noindex"></head></html>',
                                               encoding='utf-8')
        (self.site / 'iterations' / 'one').mkdir(parents=True)
        (self.site / 'iterations' / 'one' / 'index.html').write_text('<html></html>', encoding='utf-8')
        _, sitemap = self.write()
        urls = [loc.text for loc in ElementTree.fromstring(sitemap).iter('{http://www.sitemaps.org/schemas/sitemap/0.9}loc')]
        self.assertIn(PUBLIC_SITE_URL, urls)
        self.assertIn(PUBLIC_SITE_URL + 'iterations/one/', urls)
        self.assertIn(PUBLIC_SITE_URL + 'watch.html', urls)
        self.assertNotIn(PUBLIC_SITE_URL + '404.html', urls)
        self.assertNotIn(PUBLIC_SITE_URL + 'hidden.html', urls)
        self.assertNotIn(PUBLIC_SITE_URL + 'index.html', urls)
        self.assertEqual(len(set(urls)), len(urls))

    def test_the_sitemap_lists_every_version_page(self):
        from simvltanea.browser import version_page_files
        for name, data in version_page_files().items():
            (self.site / name).parent.mkdir(parents=True, exist_ok=True)
            (self.site / name).write_bytes(data)
        _, sitemap = self.write()
        urls = {loc.text for loc in ElementTree.fromstring(sitemap).iter('{http://www.sitemaps.org/schemas/sitemap/0.9}loc')}
        playable = [item for item in ENGINEERED_ITERATIONS if item.get('url')]
        self.assertTrue(playable)
        for item in playable:
            self.assertIn(PUBLIC_SITE_URL + f'versions/{item["slug"]}/', urls)

    def test_an_existing_feed_is_not_replaced(self):
        (self.site / 'feed.xml').write_text('mine')
        with self.assertRaises(sf.SiteFeedError):
            sf.write_feed_files(self.site, self.process)
        self.assertEqual((self.site / 'feed.xml').read_text(), 'mine')

    def test_every_page_head_links_the_feed_and_the_sitemap(self):
        for name in ('index.html', 'watch.html', 'iterations.html', 'workspace.html', 'lab.html'):
            html = (self.site / name).read_text(encoding='utf-8')
            head = html[:html.index('</head>')]
            self.assertIn('rel="alternate" type="application/atom+xml"', head, name)
            self.assertIn('href="feed.xml"', head, name)
            self.assertIn('rel="sitemap"', head, name)
            self.assertIn('href="sitemap.xml"', head, name)


class PublicSiteVerifierTests(unittest.TestCase):
    setUp = FeedTests.setUp
    write = FeedTests.write

    def check(self):
        errors: list[str] = []
        validate_feed_files(self.site, errors)
        return errors

    def test_the_verifier_accepts_a_built_site_and_ignores_one_without_a_sitemap(self):
        self.assertEqual(self.check(), [])
        self.write()
        self.assertEqual(self.check(), [])

    def test_the_verifier_fails_for_a_sitemap_url_with_no_built_file(self):
        self.write()
        (self.site / 'lab.html').unlink()
        errors = self.check()
        self.assertEqual(len(errors), 1)
        self.assertIn('lab.html maps to no built file', errors[0])

    def test_the_verifier_fails_for_a_missing_or_broken_feed(self):
        self.write()
        (self.site / 'feed.xml').write_text('<feed>', encoding='utf-8')
        self.assertIn('not well-formed', self.check()[0])
        (self.site / 'feed.xml').unlink()
        self.assertIn('no feed', self.check()[0])



if __name__ == '__main__':
    unittest.main()
