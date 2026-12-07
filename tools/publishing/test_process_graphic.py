"""The process timeline graphic: complete, deterministic, accessible, linked and free of external loads (#604)."""
from html.parser import HTMLParser
import copy
import re
import unittest

from simvltanea.browser import ENGINEERED_ITERATIONS
from simvltanea.browser.browser_process_generated import PROCESS_TIMELINE
from simvltanea.browser.browser_shell import _process_html
from simvltanea.browser.browser_studio import studio_files
from simvltanea.browser.process_graphic import PNG_PATH, PNG_WIDTH, layout, render_png, render_svg
from tools.publishing.page_previews import png_size
from tools.publishing.process_timeline import load_timeline


class Marks(HTMLParser):
    def __init__(self):
        super().__init__()
        self.ids, self.links, self.titles, self.scripts, self.attrs = [], [], [], 0, []

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        self.attrs += list(a)
        self.scripts += tag in ('script', 'image', 'use', 'foreignobject')
        if tag == 'a':
            self.ids.append(a.get('id'))
            self.links.append(a.get('href'))
        if tag == 'title':
            self.titles.append(a.get('id'))


def parsed(svg: str) -> Marks:
    marks = Marks()
    marks.feed(svg)
    return marks


class ProcessGraphicTests(unittest.TestCase):
    def test_every_event_and_playable_version_appears_exactly_once(self):
        ids = parsed(render_svg(PROCESS_TIMELINE, ENGINEERED_ITERATIONS)).ids
        self.assertEqual(len(ids), len(set(ids)))
        for entry in load_timeline():
            self.assertEqual(ids.count('tl-e-' + entry['slug']), 1, entry['slug'])
        playable = [item for item in ENGINEERED_ITERATIONS if item.get('url')]
        for item in ENGINEERED_ITERATIONS:
            self.assertEqual(ids.count('tl-v-' + item['slug']), 1 if item.get('url') else 0, item['slug'])
        self.assertEqual(len(ids), len(load_timeline()) + len(playable))

    def test_the_same_data_gives_the_same_bytes(self):
        self.assertEqual(render_svg(PROCESS_TIMELINE, ENGINEERED_ITERATIONS), render_svg(PROCESS_TIMELINE, ENGINEERED_ITERATIONS))
        self.assertEqual(render_png(), render_png())
        self.assertEqual(studio_files()[PNG_PATH], render_png())

    def test_the_generated_browser_data_matches_the_source(self):
        self.assertEqual([e['slug'] for e in PROCESS_TIMELINE], [e['slug'] for e in load_timeline()])

    def test_the_axis_is_true_to_scale_and_the_gap_is_broken(self):
        g = layout(PROCESS_TIMELINE, ENGINEERED_ITERATIONS)
        self.assertTrue(g['broken'])
        events = {e['slug']: e for e in g['events']}
        first, later = events['p-portvs-n-loop-engine'], events['p-continuity-proof-handoff']
        a, b = events['p-library-living-field'], events['p-launch-public-path']
        per_day = (later['x'] - first['x'])  # one day apart
        self.assertAlmostEqual((b['x'] - a['x']) / per_day, 24, delta=.5)  # 2026-11-07 to 2026-12-01
        self.assertLess(events['p-tripticks-lineage']['x'], first['x'] - 100)
        self.assertIn('not to scale', render_svg(PROCESS_TIMELINE, ENGINEERED_ITERATIONS))

    def test_it_is_accessible_and_loads_nothing_external(self):
        svg = render_svg(PROCESS_TIMELINE, ENGINEERED_ITERATIONS)
        marks = parsed(svg)
        self.assertIn('process-graphic-title', marks.titles)
        self.assertRegex(svg, r'<desc id="process-graphic-desc">A timeline of 16 dated events')
        self.assertRegex(svg, r'aria-labelledby="process-graphic-title process-graphic-desc"')
        self.assertEqual(marks.scripts, 0)
        self.assertNotIn('style', marks.attrs)
        self.assertNotRegex(svg, r'(?i)https?://(?!www\.w3\.org/2000/svg)')
        self.assertEqual(svg.count('<a '), svg.count('<a ') and len(re.findall(r'<a [^>]*><title>', svg)))
        for slug_title in (e['title'] for e in load_timeline()):
            self.assertIn(slug_title.replace('&', '&amp;'), svg)

    def test_every_mark_links_to_a_real_target(self):
        slugs = {e['slug'] for e in load_timeline()}
        catalog = {i['slug'] for i in ENGINEERED_ITERATIONS if i.get('url')}
        for href in parsed(render_svg(PROCESS_TIMELINE, ENGINEERED_ITERATIONS)).links:
            if href.startswith('#'):
                self.assertIn(href[1:], slugs)
            else:
                self.assertRegex(href, r'^iterations\.html#v-')
                self.assertIn(href.split('#v-')[1], catalog)

    def test_a_changed_dataset_changes_the_graphic(self):
        entries = copy.deepcopy(PROCESS_TIMELINE)
        entries.append({**entries[-1], 'slug': 'p-new-event', 'title': 'A new event', 'date': '2026-12-20'})
        svg = render_svg(entries, ENGINEERED_ITERATIONS)
        self.assertEqual(parsed(svg).ids.count('tl-e-p-new-event'), 1)
        self.assertIn('2026-12-20', svg)

    def test_the_process_page_embeds_the_graphic_and_links_the_png(self):
        html = _process_html('')
        self.assertIn(render_svg(PROCESS_TIMELINE, ENGINEERED_ITERATIONS), html)
        self.assertIn('href="process-timeline.png"', html)

    def test_stems_sit_behind_the_markers_and_ignore_the_pointer(self):
        svg = render_svg(PROCESS_TIMELINE, ENGINEERED_ITERATIONS)
        stems = svg.index('<path d="M')
        self.assertIn('pointer-events="none"', svg[stems:svg.index('/>', stems)])
        self.assertLess(stems, svg.index('<a id="tl-e-'))
        self.assertNotRegex(svg[svg.index('<a id="tl-e-'):], r'<a id="tl-e-[^>]*>(?:(?!</a>).)*<(line|path)')

    def test_the_staged_studio_carries_the_png_the_process_page_links(self):
        self.assertIn('href="%s"' % PNG_PATH, studio_files()['process.html'].decode())
        self.assertIn(PNG_PATH, studio_files())

    def test_the_png_is_a_valid_share_sized_image(self):
        data = render_png()
        width, height = png_size(data)
        self.assertEqual(width, PNG_WIDTH)
        self.assertGreater(height, 600)
        self.assertLess(len(data), 256 * 1024)


if __name__ == '__main__':
    unittest.main()
