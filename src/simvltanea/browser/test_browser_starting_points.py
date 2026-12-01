"""Starting points: eleven named compositions of the public library that ship with the Studio.

Every point is loaded the way the Studio loads it. Its file is read by the Studio's own strict reader
(Node, browser.studio.js) and written back byte for byte; its link reads as the same record; and the
staged gallery is resolved by the Studio's startingPoints() against the pinned public manifest
(fixtures/public-library-pin.json), which must give all eleven, in order. The checker then confirms each
point's clips stand in the relationship its name describes. In headless Chrome the Compositions dialog
lists the points that match the library on the page, and one click plays exactly the recorded clips.
"""
from __future__ import annotations

import json
import unittest
import unicodedata

import simvltanea.browser.test_browser_studio as harness
from simvltanea.browser import STARTING_POINTS, browser_starting_points as sp
from simvltanea.browser.browser_studio import studio_files
from simvltanea.browser.test_browser_studio_compositions import run_node
from simvltanea.paths import EXAMPLES_DIR, FIXTURES_DIR, LAYOUT
from tools.verification import verify_starting_points as checker

EXAMPLES = EXAMPLES_DIR / 'starting-points'
PIN = json.loads((FIXTURES_DIR / 'public-library-pin.json').read_text(encoding='utf-8'))

LOAD = r'''
const out = data.files.map(([name, text]) => {
  const record = S.parseCompositionFile(text);
  const search = S.compositionSearch(record);
  return {name, record, again: S.compositionFile(record), search,
          viaLink: S.compositionFile(S.compositionFromSearch('?' + search))};
});
const points = S.startingPoints(data.gallery, data.ids.map(id => ({id})));
process.stdout.write(JSON.stringify({out, points}));'''


class StartingPointTableTests(unittest.TestCase):
    """The eleven points as data: names, panels and the files that ship."""

    def test_eleven_points_with_plain_distinct_names(self):
        self.assertEqual(len(STARTING_POINTS), 11)
        slugs = [point['slug'] for point in STARTING_POINTS]
        names = [point['name'] for point in STARTING_POINTS]
        relationships = [point['relationship'] for point in STARTING_POINTS]
        for values in (slugs, names, relationships, [point['seed'] for point in STARTING_POINTS]):
            self.assertEqual(len(set(values)), len(values))
        for point in STARTING_POINTS:
            name = point['name']
            self.assertLessEqual(len(name), sp.NAME_MAX)
            self.assertEqual(name, unicodedata.normalize('NFC', ' '.join(name.split())))
            self.assertRegex(point['slug'], r'^[a-z0-9]+(-[a-z0-9]+)*$')
            # At most four panels, the most a phone plays, so a point plays the same everywhere.
            self.assertLessEqual(len(point['loops']), sp.MAX_PANELS)
            self.assertEqual(len(point['loops']), len(point['clips']))
            record = sp.composition_record(point)
            self.assertEqual((record['evolve'], record['builtin'], record['loop'], record['roll']),
                             (False, False, 'boomerang', 2))
            self.assertTrue(1 <= record['seconds'] <= 600)
        # Only the canon is clocked: its loops share one length, each phase a quarter turn behind the last.
        clocked = {point['slug']: sp.composition_record(point).get('clocking') for point in STARTING_POINTS}
        self.assertEqual([slug for slug, value in clocked.items() if value], ['canon'])
        self.assertEqual((clocked['canon']['mode'], clocked['canon']['phases'], clocked['canon']['cycle_seconds']),
                         ('sync', 'even', '67/12'))

    def test_outputs_are_deterministic_and_the_shipped_files_match(self):
        first, second = sp.composition_files(), sp.composition_files()
        self.assertEqual(first, second)
        self.assertEqual(sp.gallery_bytes(), sp.gallery_bytes())
        self.assertEqual(list(first), [f"{point['slug']}.simvltanea.json" for point in STARTING_POINTS])
        shipped = {path.name: path.read_bytes() for path in EXAMPLES.iterdir()}
        self.assertEqual(shipped, first, 'run python -m simvltanea.browser.browser_starting_points '
                                         '--write examples/starting-points')
        self.assertEqual(studio_files()['starting-points.json'], sp.gallery_bytes())
        gallery = json.loads(sp.gallery_bytes())
        self.assertEqual([point['file'] for point in gallery['points']], list(first))
        for point in gallery['points']:
            self.assertEqual(json.dumps(point['composition'], indent=2) + '\n', first[point['file']].decode())


class StartingPointsResolveTests(unittest.TestCase):
    """Every point, loaded by the Studio's own code, resolves against the public manifest."""

    def test_every_file_loads_in_the_studio_and_resolves_against_the_public_manifest(self):
        files = [[name, data.decode()] for name, data in sp.composition_files().items()]
        result = run_node(LOAD, {'files': files, 'gallery': json.loads(sp.gallery_bytes()), 'ids': PIN['ids']})
        for item, (name, text) in zip(result['out'], files):
            self.assertEqual(item['again'], text, f'{name} is not in canonical form')
            self.assertEqual(item['viaLink'], text, f'the link of {name} does not carry the same record')
            self.assertTrue(item['search'].startswith(f"seed={item['record']['seed']}&rv=2&mix=s"))
        self.assertEqual([point['slug'] for point in result['points']], [point['slug'] for point in STARTING_POINTS])
        for point, item in zip(result['points'], result['out']):
            self.assertEqual(point['record'], item['record'])
        # Each point names, by pool number, exactly the public clips it records.
        for point in STARTING_POINTS:
            self.assertEqual([PIN['ids'][index] for index in point['loops']], list(point['clips']))
        self.assertEqual(checker.check(checker.view_from_pin(PIN)), [])

    def test_the_guide_links_every_point_by_its_canonical_address_and_file(self):
        guide = (LAYOUT.path('docs') / 'authoring' / 'STARTING_POINTS.md').read_text(encoding='utf-8')
        searches = run_node('process.stdout.write(JSON.stringify(data.map(S.compositionSearch)));',
                            [sp.composition_record(point) for point in STARTING_POINTS])
        for point, search in zip(STARTING_POINTS, searches):
            file = f"{point['slug']}.simvltanea.json"
            row = (f"| {point['name']} | {point['relationship']} | "
                   f"[open](https://loop-compositor-studio.pages.dev/?{search}#watch) | "
                   f"[{file}](../../examples/starting-points/{file}) |")
            self.assertIn(row, guide)

    def test_a_changed_library_hides_the_points_it_no_longer_matches(self):
        gallery = json.loads(sp.gallery_bytes())
        shifted = PIN['ids'][1:]  # one clip withdrawn: every later pool number names another clip
        moved = list(PIN['ids'])
        moved[59], moved[60] = moved[60], moved[59]  # only the unison point and the canon use number 59
        bad = json.loads(json.dumps(gallery))
        bad['points'][1]['clips'][0] = '000000000000'
        bad['points'][2]['composition']['builtin'] = True
        bad['points'][3]['composition']['mix'] = 's1.1'
        bad['points'][4]['slug'] = bad['points'][0]['slug']
        bad['points'][5]['description'] = 'two\nlines'
        bad['points'][6]['composition']['name'] = ''
        result = run_node(r'''
const look = ids => ids.map(id => ({id}));
const slugs = list => list.map(point => point.slug);
process.stdout.write(JSON.stringify({
  shifted: slugs(S.startingPoints(data.gallery, look(data.shifted))),
  moved: slugs(S.startingPoints(data.gallery, look(data.moved))),
  bad: slugs(S.startingPoints(data.bad, look(data.ids))),
  malformed: [null, [], {}, {format: 'simvltanea.starting-points/2', points: data.gallery.points},
              {format: data.gallery.format, points: 'x'}].map(input => S.startingPoints(input, look(data.ids))),
  noLibrary: S.startingPoints(data.gallery, null)}));''',
                          {'gallery': gallery, 'bad': bad, 'shifted': shifted, 'moved': moved, 'ids': PIN['ids']})
        all_slugs = [point['slug'] for point in STARTING_POINTS]
        self.assertEqual(result['shifted'], [])
        self.assertEqual(result['moved'], [slug for slug in all_slugs if slug not in ('unison', 'canon')])
        self.assertEqual(result['bad'], [all_slugs[0], *all_slugs[7:]])
        self.assertEqual(result['malformed'], [[], [], [], [], []])
        self.assertEqual(result['noLibrary'], [])


class StartingPointsBrowserTests(unittest.TestCase):
    """The gallery in the Compositions dialog of the staged Studio, beside a synthetic library."""

    setUpClass = harness.StudioLibraryTests.__dict__['setUpClass']
    tearDownClass = harness.StudioLibraryTests.__dict__['tearDownClass']
    open = harness.StudioLibraryTests.open
    showing = harness.StudioLibraryTests.showing
    snapshot = harness.StudioBrowserTests.snapshot
    settled = harness.StudioBrowserTests.settled
    playing = harness.StudioBrowserTests.playing

    def open_dialog(self, page):
        page.keyboard.press('s')
        page.wait_for_function("() => document.querySelector('#compositions').open && "
                               "['ready', 'failed'].includes(SimvltaneaStudio.snapshot().startingState)")

    def synthetic_gallery(self):
        """The shipped gallery with two points re-pointed at the synthetic library and one left stale."""
        gallery = json.loads(sp.gallery_bytes())
        first, second, stale = gallery['points'][1], gallery['points'][7], gallery['points'][0]
        first.update(clips=[self.ids[3], self.ids[5]])
        first['composition']['mix'] = 's3.5'
        second.update(clips=[self.ids[8], self.ids[2], self.ids[11]])
        second['composition']['mix'] = 's8.2.11'
        gallery['points'] = [stale, first, second]
        return gallery

    def test_the_shipped_gallery_is_fetched_on_first_open_and_hidden_for_another_library(self):
        page = self.open(query='?seed=99&mix=s0.1')
        self.settled(page)
        self.assertFalse(any(url.endswith('/starting-points.json') for url in page.requests),
                         'the gallery is fetched only when the dialog opens')
        self.open_dialog(page)
        self.assertEqual(sum(url.endswith('/good/starting-points.json') for url in page.requests), 1)
        self.assertEqual(self.snapshot(page)['startingPoints'], [])
        self.assertEqual(page.text_content('#cmp-start-note'), 'No starting point matches the library on this page.')
        page.keyboard.press('Escape')
        self.open_dialog(page)
        self.assertEqual(sum(url.endswith('/starting-points.json') for url in page.requests), 1)

    def test_one_click_plays_exactly_the_recorded_clips_and_the_link_is_its_address(self):
        gallery = self.synthetic_gallery()
        page = self.open(query='?seed=99&mix=s0.1')
        page.route('**/starting-points.json', lambda route: route.fulfill(json=gallery))
        self.settled(page)
        self.open_dialog(page)
        self.assertEqual(self.snapshot(page)['startingPoints'], ['two-against-three', 'opposites'])
        self.assertTrue(page.is_hidden('#cmp-start-note'))
        names = page.eval_on_selector_all('#cmp-start .cmp-start-name', 'items => items.map(i => i.textContent)')
        self.assertEqual(names, ['Two loops, two against three', 'Three loops with no mood, colour or shot size in common'])
        record = gallery['points'][1]['composition']
        search = page.evaluate('record => SimvltaneaStudio.compositionSearch(record)', record)
        link = page.get_attribute('#cmp-start a[data-slug="two-against-three"]', 'href')
        self.assertEqual(link, f'{self.origin}/good/watch.html?{search}')
        with page.expect_navigation():
            page.click('#cmp-start a[data-slug="two-against-three"]')
        page.wait_for_function('() => window.SimvltaneaStudio && SimvltaneaStudio.snapshot && '
                               'window.compositionRuntime && SimvltaneaStudio.snapshot().seed !== null')
        self.assertEqual(page.evaluate('location.search'), f'?{search}')
        state = self.settled(page)
        self.assertEqual((state['selection'], state['evolving'], state['compositionName'], state['seed']),
                         ([self.ids[3], self.ids[5]], False, record['name'], record['seed']))
        self.showing(page, [self.ids[3], self.ids[5]])
        # The same link, opened on a fresh page, plays the same clips.
        other = self.open(query=f'?{search}')
        self.assertEqual(self.settled(other)['selection'], [self.ids[3], self.ids[5]])

    def test_without_the_public_library_the_dialog_says_why(self):
        page = self.open(query='?seed=99&gen=1')
        self.settled(page)
        self.open_dialog(page)
        self.assertEqual(self.snapshot(page)['startingPoints'], [])
        self.assertEqual(page.text_content('#cmp-start-note'),
                         'The starting points play the public library, which is not playing on this page.')


if __name__ == '__main__':
    unittest.main()
