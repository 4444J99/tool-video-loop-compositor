"""Embed snippets fall back to the permanent catalog card, not invented playback."""
from html import unescape
from html.parser import HTMLParser
import unittest

from simvltanea.browser import ENGINEERED_ITERATIONS, PUBLIC_SITE_URL, version_page_files
from tools.publishing.version_embed_fallback import (
    apply_embed_fallback, catalog_permalink, embed_fallback_markup, legacy_fallback_markup)
from tools.publishing.version_qr import add_version_qr


class SnippetCollector(HTMLParser):
    def __init__(self):
        super().__init__()
        self.in_snippet = False
        self.snippet = ''

    def handle_starttag(self, tag, attrs):
        if tag == 'textarea' and dict(attrs).get('class') == 'embed-code':
            self.in_snippet = True

    def handle_endtag(self, tag):
        if tag == 'textarea':
            self.in_snippet = False

    def handle_data(self, data):
        if self.in_snippet:
            self.snippet += data


class VersionEmbedFallbackTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.playable = [item for item in ENGINEERED_ITERATIONS if item.get('url')]
        cls.pages = apply_embed_fallback(version_page_files())

    def snippet_for(self, item):
        collector = SnippetCollector()
        collector.feed(self.pages[f'versions/{item["slug"]}/index.html'].decode())
        return collector.snippet

    def test_every_playable_snippet_keeps_the_iframe_and_names_the_catalog(self):
        self.assertTrue(self.playable)
        for item in self.playable:
            with self.subTest(slug=item['slug']):
                snippet = self.snippet_for(item)
                self.assertIn('<iframe ', snippet)
                self.assertIn('sandbox="allow-scripts allow-same-origin"', snippet)
                self.assertIn(item['title'], snippet)
                self.assertIn(item['date'], snippet)
                self.assertIn(catalog_permalink(item['slug']), snippet)
                self.assertIn('permanent catalog entry', snippet)
                self.assertIn('If this frame cannot load', snippet)
                self.assertNotIn('Open the ', snippet)
                self.assertNotIn(' replay</a>', snippet)
                fallback = snippet[snippet.rfind('<p>'):]
                # No invented player chrome in the fallback paragraph.
                self.assertNotRegex(fallback, r'(?i)<(video|audio|canvas|button)\b')
                self.assertNotRegex(fallback.lower(), r'\b(pause|watch now|press play)\b')

    def test_fallback_markup_is_factual_and_absolute(self):
        item = self.playable[0]
        markup = embed_fallback_markup(item)
        self.assertTrue(markup.startswith('<p>'))
        self.assertIn(f'{item["title"]} · {item["date"]}.', markup)
        self.assertTrue(catalog_permalink(item['slug']).startswith(PUBLIC_SITE_URL))
        self.assertIn(f'iterations.html#v-{item["slug"]}', catalog_permalink(item['slug']))
        self.assertNotIn('Open the', markup)

    def test_build_pipeline_with_qr_still_carries_the_fallback(self):
        pages = add_version_qr(apply_embed_fallback(version_page_files()))
        item = next(entry for entry in self.playable if entry['url'].startswith('iterations/'))
        html = pages[f'versions/{item["slug"]}/index.html'].decode()
        collector = SnippetCollector()
        collector.feed(html)
        self.assertIn(catalog_permalink(item['slug']), collector.snippet)
        self.assertLess(len(pages[f'versions/{item["slug"]}/index.html']), 32768)

    def test_missing_legacy_fallback_is_refused(self):
        name = f'versions/{self.playable[0]["slug"]}/index.html'
        broken = dict(version_page_files())
        legacy = legacy_fallback_markup(self.playable[0])
        from html import escape
        broken[name] = broken[name].decode().replace(escape(legacy), '').encode()
        with self.assertRaisesRegex(ValueError, 'exactly one legacy embed fallback'):
            apply_embed_fallback(broken)

    def test_raw_version_pages_still_use_the_legacy_link_before_rewrite(self):
        """The shell keeps its original snippet; the build applies the rewrite."""
        raw = version_page_files()
        item = self.playable[0]
        collector = SnippetCollector()
        collector.feed(raw[f'versions/{item["slug"]}/index.html'].decode())
        self.assertIn(f'Open the {item["title"]} replay', collector.snippet)
        self.assertEqual(unescape(collector.snippet).count(legacy_fallback_markup(item)), 1)


if __name__ == '__main__':
    unittest.main()
