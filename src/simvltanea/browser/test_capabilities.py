"""Capability badges: every claim is cited, rendered with text, and filterable."""
from collections import Counter
from html.parser import HTMLParser
from pathlib import Path
import re
import unittest

from .browser_iterations import (CAPABILITY_LABELS, CAPABILITY_PATTERNS, ENGINEERED_ITERATIONS,
                                 VERSION_CAPABILITIES)
from .browser_shell import ITERATIONS_HTML, SHELL_JS, version_page_files

ROOT = Path(__file__).resolve().parents[3]
PLAYABLE = [item for item in ENGINEERED_ITERATIONS if item.get('url')]


class Collect(HTMLParser):
    def __init__(self, markup):
        super().__init__()
        self.cards, self.badges, self.text, self._badge, self.options = [], [], [], None, []
        self.feed(markup)

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == 'li' and 'iteration' in (attrs.get('class') or '').split():
            self.cards.append(attrs)
        if tag == 'li' and 'data-capability' in attrs:
            self._badge = attrs
            self.text.append('')
        if tag == 'option':
            self.options.append(attrs.get('value'))

    def handle_data(self, data):
        if self._badge is not None:
            self.text[-1] += data

    def handle_endtag(self, tag):
        if tag == 'li' and self._badge is not None:
            self.badges.append((self._badge, self.text[-1]))
            self._badge = None


class CapabilityTests(unittest.TestCase):
    def test_every_playable_record_has_an_entry_with_known_names(self):
        self.assertEqual({item['slug'] for item in PLAYABLE}, set(VERSION_CAPABILITIES))
        for item in PLAYABLE:
            self.assertLessEqual(len(item['capabilities']), 4)
            self.assertLessEqual(set(item['capabilities']), set(CAPABILITY_LABELS), item['slug'])

    def test_every_claim_is_cited_to_a_matching_source_line(self):
        for slug, claims in VERSION_CAPABILITIES.items():
            for name, citation in claims.items():
                path, line = citation.rsplit(':', 1)
                self.assertTrue(path.startswith(f'archive/engineered-iterations/'), citation)
                lines = (ROOT / path).read_text(encoding='utf-8', errors='ignore').splitlines()
                self.assertRegex(lines[int(line) - 1], CAPABILITY_PATTERNS[name], f'{slug} {name}')

    def test_no_unsupported_claims_for_versions_without_retained_source(self):
        for item in PLAYABLE:
            if item['kind'] == 'deployment':
                self.assertEqual({}, item['capabilities'], item['slug'])

    def test_cards_render_text_badges_that_are_keyboard_reachable(self):
        page = Collect(ITERATIONS_HTML)
        expected = sum(len(item['capabilities']) for item in PLAYABLE)
        self.assertEqual(expected, len(page.badges))
        for attrs, text in page.badges:
            self.assertEqual('0', attrs['tabindex'])
            self.assertTrue(attrs['title'])
            self.assertIn(text, CAPABILITY_LABELS.values())

    def test_filter_options_and_counts_match_the_data(self):
        page = Collect(ITERATIONS_HTML)
        for name in CAPABILITY_LABELS:
            self.assertIn(name, page.options)
            shown = sum(name in (card.get('data-capabilities') or '').split() for card in page.cards)
            self.assertEqual(sum(name in item['capabilities'] for item in PLAYABLE), shown, name)
        self.assertIn('catalog-capability', ITERATIONS_HTML)
        self.assertIn("card.dataset.capabilities", SHELL_JS)

    def test_version_pages_show_the_same_badges_or_an_explicit_note(self):
        pages = version_page_files()
        for item in PLAYABLE:
            html = pages[f'versions/{item["slug"]}/index.html'].decode()
            names = re.findall(r'data-capability="(\w+)"', html)
            self.assertEqual([n for n in CAPABILITY_LABELS if n in item['capabilities']], names)
            if not names:
                self.assertIn('none claimed', html)

    def test_filter_row_wraps_instead_of_overflowing_at_mid_widths(self):
        rule = re.search(r'\.catalog-filters\{display:grid;grid-template-columns:([^;]+);', ITERATIONS_HTML)
        self.assertIsNotNone(rule)
        self.assertTrue(rule.group(1).startswith('repeat(auto-fit,'), rule.group(1))


if __name__ == '__main__':
    unittest.main()
