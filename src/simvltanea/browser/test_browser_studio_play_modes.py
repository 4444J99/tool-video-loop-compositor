"""Play modes in the Studio (#285): ``watch.html?mode=<preset>`` chooses the public library's clips with that mode.

The staged Studio is served with a synthetic public library beside it (the fixture of ``StudioLibraryTests``:
thirty FFmpeg clips with tags), in headless Chromium. For each mode opened, the panels must play exactly the
clips Python's play engine opens with for the same library, seed, family, panel count and piece length
(``simvltanea.authoring.play_library.library_schedule``, which is ``schedule_play`` over the library pool), and a
shuffle must do the same for its new seed. The address and a saved composition carry the mode; an address
without it rolls exactly as before. A mode the library cannot play (an order by capture time, which a manifest
does not carry) and an unknown name say so and leave the roll's clips. The help overlay lists every mode.

The pure parts (reading ``?mode``, the roll under a mode) run under Node against Python too.
"""
from __future__ import annotations

import json
import unittest
from urllib.parse import parse_qs, urlsplit

from simvltanea.authoring import play_library as pl
from simvltanea.authoring.play_config import PlayError
from simvltanea.authoring.play_presets import PRESET_TABLE
from simvltanea.browser import test_browser_studio as studio_tests
from simvltanea.browser.layout_bundle import layout_bundle_v2

ROLL_MODE = r'''
const S = require(process.argv[1]);
let input = '';
process.stdin.on('data', chunk => { input += chunk; }).on('end', () => {
  const {manifest, families, cases, bundle} = JSON.parse(input);
  const clips = S.libraryClips(manifest);
  const layoutsFor = (family, count) => bundle.families[family].counts[String(count)];
  process.stdout.write(JSON.stringify(cases.map(([mode, seed, version]) => {
    const rolled = S.rollLibraryMode(mode, seed, families, clips, layoutsFor, [], version);
    const plain = S.rollLibrary(seed, S.playableFamilies(families), clips, [], version);
    return {family: rolled.family, panels: rolled.panels, style: rolled.style, refusal: rolled.modeRefusal || null,
      ids: rolled.loops.map(index => clips[index].id), plain: {family: plain.family, panels: plain.panels,
        style: plain.style, ids: plain.loops.map(index => clips[index].id)}};
  })));
});
'''


def python_clips(manifest: dict, mode: str, seed: int, family: str, panels: int) -> list[str]:
    result = pl.library_schedule(manifest['clips'], mode, seed, family, panels)
    return [result['schedule'].initial[loop] for loop in result['schedule'].loop_ids]


class PlayModeRollTests(unittest.TestCase):
    """The roll under a mode, as pure functions under Node, against Python."""

    @classmethod
    def setUpClass(cls):
        cls.manifest = studio_tests.fake_manifest()

    def test_the_address_names_a_mode_only_by_an_exact_preset_name(self):
        out = studio_tests.node(r'''const S = require(process.argv[1]);
          process.stdout.write(JSON.stringify(['?mode=magnetic', '?seed=1&mode=round_tags', '?mode=Magnetic', '?mode=',
            '?mode=gravity', '', '?mode=sticky&mode=random'].map(search => S.parseMode(search))));''', None)
        self.assertEqual(out, ['magnetic', 'round_tags', None, None, None, None, 'sticky'])

    def test_every_mode_chooses_pythons_clips_for_the_field_it_rolls(self):
        families = {'authored': list(range(2, 13)), 'strips': list(range(1, 13))}
        cases = [[mode, seed, version] for mode in PRESET_TABLE for seed, version in ((3, 2), (4242, 2), (77, 1))]
        out = studio_tests.node(ROLL_MODE, dict(manifest=self.manifest, families=families, cases=cases,
                                                bundle=layout_bundle_v2()))
        played = 0
        for (mode, seed, _), answer in zip(cases, out):
            with self.subTest(mode=mode, seed=seed):
                # The field is drawn as rollLibrary draws it from the counts a play mode plays.
                self.assertEqual((answer['family'], answer['panels'], answer['style']),
                                 (answer['plain']['family'], answer['plain']['panels'], answer['plain']['style']))
                low, high = (2, 7) if answer['family'] == 'authored' else (2, 12)
                self.assertTrue(low <= answer['panels'] <= high)
                try:
                    expected = python_clips(self.manifest, mode, seed, answer['family'], answer['panels'])
                except PlayError as error:
                    self.assertEqual(answer['refusal'], str(error))
                    self.assertEqual(answer['ids'], answer['plain']['ids'], 'a refused mode keeps the roll')
                    continue
                played += 1
                self.assertIsNone(answer['refusal'])
                self.assertEqual(answer['ids'], expected)
        self.assertGreater(played, len(cases) // 2)


    def test_a_library_with_no_field_a_mode_plays_keeps_the_ordinary_roll_and_says_why(self):
        """One clip that can play: no mode field fits, so the ordinary roll plays it, with a refusal (not nothing)."""
        families = {'authored': list(range(2, 13)), 'strips': list(range(1, 13))}
        one = dict(self.manifest, clips=self.manifest['clips'][:1])
        out = studio_tests.node(r'''const S = require(process.argv[1]);
          let input = ''; process.stdin.on('data', chunk => { input += chunk; }).on('end', () => {
            const {manifest, families, full} = JSON.parse(input);
            const clips = S.libraryClips(manifest), layoutsFor = () => null;
            const wide = S.libraryClips(full), broken = wide.map((_, index) => index).slice(1);
            const shape = (rolled, from) => rolled && {family: rolled.family, panels: rolled.panels, style: rolled.style,
              refusal: rolled.modeRefusal || null, ids: rolled.loops.map(index => from[index].id)};
            process.stdout.write(JSON.stringify({
              mode: shape(S.rollLibraryMode('magnetic', 9, families, clips, layoutsFor, [], 2), clips),
              plain: shape(S.rollLibrary(9, families, clips, [], 2), clips),
              cached: shape(S.rollLibraryMode('drift', 9, families, wide, layoutsFor, broken, 2), wide),
              cachedPlain: shape(S.rollLibrary(9, families, wide, broken, 2), wide),
              none: S.rollLibraryMode('magnetic', 9, families, [], layoutsFor, [], 2)}));
          });''', dict(manifest=one, families=families, full=self.manifest))
        for rolled, plain in ((out['mode'], out['plain']), (out['cached'], out['cachedPlain'])):
            self.assertEqual((rolled['family'], rolled['panels'], rolled['style'], rolled['ids']),
                             (plain['family'], plain['panels'], plain['style'], plain['ids']))
            self.assertEqual((rolled['family'], rolled['panels']), ('strips', 1))
            self.assertEqual(rolled['refusal'], 'it plays a field of 2 or more panels, and 1 clip can play here')
        self.assertIsNone(out['none'])


class StudioPlayModeTests(unittest.TestCase):
    """The staged Studio with a public library, under ?mode."""

    @classmethod
    def setUpClass(cls):
        studio_tests.StudioLibraryTests.setUpClass.__func__(cls)

    @classmethod
    def tearDownClass(cls):
        studio_tests.StudioLibraryTests.tearDownClass.__func__(cls)

    open = studio_tests.StudioLibraryTests.open
    snapshot = studio_tests.StudioLibraryTests.snapshot
    settled = studio_tests.StudioLibraryTests.settled
    playing = studio_tests.StudioLibraryTests.playing
    showing = studio_tests.StudioLibraryTests.showing
    private_tags_absent = studio_tests.StudioLibraryTests.private_tags_absent

    def expected(self, mode: str, snap: dict) -> list[str]:
        return python_clips(self.manifest, mode, snap['seed'], snap['family'], snap['panels'])

    def test_two_modes_play_pythons_clips_and_the_address_and_file_carry_the_mode(self):
        for mode, seed in (('magnetic', 31), ('round_tags', 8)):
            with self.subTest(mode=mode):
                page = self.open(query=f'?seed={seed}&rv=2&mode={mode}')
                snap = self.settled(page)
                self.assertEqual((snap['mode'], snap['modeRefusal'], snap['source']), (mode, None, 'library'))
                clips = self.expected(mode, snap)
                self.assertEqual(snap['selection'], clips)
                # The panels play exactly those clips, in panel order.
                self.showing(page, clips)
                # The address keeps the mode; the composition link and file carry it (format version 4).
                query = parse_qs(urlsplit(page.url).query)
                self.assertEqual((query['mode'], query['seed']), ([mode], [str(seed)]))
                record = page.evaluate('SimvltaneaStudio.parseCompositionFile(SimvltaneaStudio.compositionFile('
                                       'SimvltaneaStudio.compositionFromSearch(location.search)))')
                self.assertEqual((record['mode'], record['seed']), (mode, seed))
                written = json.loads(page.evaluate('SimvltaneaStudio.compositionFile('
                                                   'SimvltaneaStudio.compositionFromSearch(location.search))'))
                self.assertEqual((written['format'], written['mode']), ('simvltanea.composition/4', mode))
                self.private_tags_absent(page)

    def test_a_shuffle_under_a_mode_takes_the_modes_clips_for_its_new_seed(self):
        page = self.open(query='?seed=12&rv=2&mode=opposites')
        first = self.settled(page)
        self.assertEqual(first['selection'], self.expected('opposites', first))
        page.keyboard.press('r')
        page.wait_for_function('seed => SimvltaneaStudio.snapshot().seed !== seed', arg=first['seed'])
        requested = self.snapshot(page)
        self.assertEqual(requested['mode'], 'opposites')
        self.assertEqual(requested['selection'], self.expected('opposites', requested))
        accepted = self.settled(page)
        self.assertCountEqual(accepted['selection'], requested['selection'])
        self.assertEqual(parse_qs(urlsplit(page.url).query)['mode'], ['opposites'])

    def test_without_a_mode_the_roll_is_unchanged(self):
        page = self.open(query='?seed=31&rv=2')
        snap = self.settled(page)
        rolled = studio_tests.StudioLibraryTests.roll(self, 31, version=2)
        self.assertEqual((snap['mode'], snap['family'], snap['panels'], snap['selection']),
                         (None, rolled['family'], rolled['panels'], rolled['ids']))
        self.assertNotIn('mode', parse_qs(urlsplit(page.url).query))

    def test_a_mode_this_library_cannot_play_and_an_unknown_name_say_so_and_keep_the_roll(self):
        page = self.open(query='?seed=5&rv=2&mode=chronological')
        snap = self.settled(page)
        self.assertEqual(snap['mode'], 'chronological')
        self.assertIn('order.axis=captured_at', snap['modeRefusal'])
        self.assertIn('The play mode chronological cannot choose clips from this library', snap['toast'])
        rolled = studio_tests.node(studio_tests.ROLL_LIBRARY, dict(
            manifest=self.manifest, families={'authored': list(range(2, 8)), 'strips': list(range(2, 13))},
            seeds=[5], version=2))[0]
        self.assertEqual((snap['family'], snap['panels'], snap['selection']),
                         (rolled['family'], rolled['panels'], rolled['ids']))
        unknown = self.open(query='?seed=5&rv=2&mode=gravity')
        snap = self.settled(unknown)
        self.assertIsNone(snap['mode'])
        self.assertIn('There is no play mode named', snap['toast'])

    def test_the_help_overlay_lists_every_mode(self):
        page = self.open(query='?seed=31&rv=2&mode=drift')
        names = page.eval_on_selector_all('#mode-list dt', 'terms => terms.map(term => term.textContent)')
        details = page.eval_on_selector_all('#mode-list dd', 'items => items.map(item => item.textContent)')
        self.assertEqual(names, list(PRESET_TABLE))
        self.assertEqual(details, [entry['description'] for entry in PRESET_TABLE.values()])
        self.assertEqual(page.eval_on_selector_all('#mode-list dt[data-playing=true]', 'terms => terms.map(t => t.textContent)'),
                         ['drift'])


if __name__ == '__main__':
    unittest.main()
