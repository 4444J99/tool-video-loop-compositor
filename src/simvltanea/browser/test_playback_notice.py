"""The sound and motion notice on every playable version page."""
from html.parser import HTMLParser
import re
import unittest

from simvltanea.browser import ENGINEERED_ITERATIONS, version_page_files
from simvltanea.browser.playback_notice import MOTION_STATEMENT, NOTICE_CSS, SOUND_STATEMENTS
from tools.publishing.about_page import public_pages

PLAYABLE = [item for item in ENGINEERED_ITERATIONS if item.get('url')]


class Notice(HTMLParser):
    def __init__(self):
        super().__init__()
        self.depth, self.text, self.links, self.order = 0, [], [], []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == 'section' and 'playback-notice' in (attrs.get('class') or ''):
            self.depth = 1
            self.order.append('notice')
        elif self.depth:
            self.depth += 1
            if tag == 'a':
                self.links.append(attrs.get('href'))
        if attrs.get('class') == 'description':
            self.order.append('description')
        if attrs.get('class') == 'open-version':
            self.order.append('open')
        if tag == 'iframe':
            self.order.append('iframe')

    def handle_endtag(self, tag):
        if self.depth:
            self.depth -= 1

    def handle_data(self, data):
        if self.depth:
            self.text.append(data)


class PlaybackNoticeTests(unittest.TestCase):
    def test_every_playable_record_has_a_known_sound_value(self):
        for item in PLAYABLE:
            self.assertIn(item['sound'], SOUND_STATEMENTS, item['slug'])

    def test_every_page_has_one_notice_above_the_replay_link_with_matching_sound_text(self):
        pages = version_page_files()
        self.assertEqual(len(pages), len(PLAYABLE))
        for item in PLAYABLE:
            parser = Notice()
            parser.feed(pages[f'versions/{item["slug"]}/index.html'].decode())
            text = ' '.join(''.join(parser.text).split())
            self.assertEqual(parser.order, ['description', 'notice', 'open'], item['slug'])
            self.assertIn(SOUND_STATEMENTS[item['sound']], text, item['slug'])
            self.assertIn(MOTION_STATEMENT, text)
            self.assertEqual(parser.links, ['../../safety/'])
            others = [v for k, v in SOUND_STATEMENTS.items() if k != item['sound']]
            self.assertFalse(any(other in text for other in others), item['slug'])

    def test_sound_statements_match_the_pinned_sources(self):
        by_slug = {item['slug']: item['sound'] for item in PLAYABLE}
        self.assertEqual(by_slug['authored-loops'], 'silent')
        self.assertEqual(by_slug['studio-authored'], 'silent')
        self.assertEqual(by_slug['studio-strips'], 'silent')
        self.assertEqual(by_slug['spatial-audio'], 'gesture')
        self.assertEqual(by_slug['studio-instant'], 'gesture')
        self.assertEqual({item['sound'] for item in PLAYABLE if item['kind'] == 'deployment'}, {'unrecorded'})

    def test_pages_carry_reduced_motion_css_and_no_autostarting_media(self):
        self.assertIn('prefers-reduced-motion:reduce', NOTICE_CSS)
        for body in version_page_files().values():
            html = body.decode()
            self.assertIn('prefers-reduced-motion:reduce', html)
            self.assertNotRegex(html, r'<(video|audio)\b')
            self.assertNotRegex(html, r'<iframe\b')  # the replay frame is only offered as copyable text

    def test_notice_is_short_and_wraps_instead_of_overflowing(self):
        self.assertIn('overflow-wrap:anywhere', NOTICE_CSS)
        for item in PLAYABLE:
            parser = Notice()
            parser.feed(version_page_files()[f'versions/{item["slug"]}/index.html'].decode())
            self.assertLess(len(''.join(parser.text)), 450, item['slug'])

    def test_the_safety_page_exists_and_is_published(self):
        page = public_pages()['safety/index.html'].decode()
        self.assertIn('<h1>Flash safety</h1>', page)
        self.assertRegex(page, r'three flashes')
        self.assertNotRegex(page, r'<script')
        self.assertIn('Apple WebKit', page)
        self.assertNotIn('press play', page.lower())

    def test_gesture_notice_warns_that_interaction_can_start_sound(self):
        self.assertIn('interact with the replay', SOUND_STATEMENTS['gesture'])


class ZoomTests(unittest.TestCase):
    """At 200% zoom a 640 px window is 320 CSS px wide: the longest notice must stay whole and unclipped."""

    @classmethod
    def setUpClass(cls):
        from playwright.sync_api import sync_playwright
        from simvltanea.browser.silent_browser import silent_launch
        from simvltanea.browser.test_browser_runtime import browser_executable
        cls.pw = sync_playwright().start()
        cls.browser = silent_launch(cls.pw.chromium, executable_path=browser_executable(),
                                    headless=True, args=['--no-sandbox'])

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.pw.stop()

    def test_longest_notice_is_fully_visible_without_horizontal_scroll_at_200_percent(self):
        pages = version_page_files()
        longest = max(PLAYABLE, key=lambda item: len(SOUND_STATEMENTS[item['sound']]))['slug']
        context = self.browser.new_context(viewport={'width': 320, 'height': 640})
        self.addCleanup(context.close)
        page = context.new_page()
        page.set_content(pages[f'versions/{longest}/index.html'].decode())
        box = page.evaluate("""() => {
            const n = document.querySelector('.playback-notice'), r = n.getBoundingClientRect();
            const link = n.querySelector('a').getBoundingClientRect();
            return {left: r.left, right: r.right, linkRight: link.right, linkWidth: link.width,
                    clipped: n.scrollWidth > n.clientWidth,
                    pageOverflow: document.documentElement.scrollWidth > document.documentElement.clientWidth};
        }""")
        self.assertGreaterEqual(box['left'], 0)
        self.assertLessEqual(box['right'], 320)
        self.assertGreater(box['linkWidth'], 0)
        self.assertLessEqual(box['linkRight'], 320)
        self.assertFalse(box['clipped'])
        self.assertFalse(box['pageOverflow'])


if __name__ == '__main__':
    unittest.main()
