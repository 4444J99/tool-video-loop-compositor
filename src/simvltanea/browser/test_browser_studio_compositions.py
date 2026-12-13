"""Compositions in the Studio: save under a name, reopen, share by link or by a small file.

The pure record helpers in browser.studio.js are run in Node: links and files round-trip to the same
record and the same bytes, links written by older Studios read as the field they always played, and
malformed or newer files are refused with a reason. The staged Studio is then driven in headless
Chrome (through the same harness as test_browser_studio): a composition saved by name, its link, its
downloaded file and its saved entry each reopen the same panels, play mode and levels on a fresh page.
Videos dropped or picked one by one (#288) save the same way, named only by the SHA-256 of their bytes, and
reopen when the same videos are dropped again under any names and in any order.
"""
from __future__ import annotations

import hashlib
import json
import shutil
import sys
import unittest
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import simvltanea.browser.test_browser_studio as harness
from simvltanea import subprocess_retry as retry

STUDIO = Path(__file__).with_name('browser.studio.js')
FORMAT = 'simvltanea.composition/2'
DEFAULT_SETTINGS = {'attackSeconds': 1.2, 'curve': 'linear', 'tail': 0.12, 'gainDepth': 1, 'lowpassDepth': 1,
                    'brightnessDepth': 1, 'saturationDepth': 1, 'blurPx': 2}


def run_node(body: str, payload=None):
    script = "const S = require(process.argv[1]); let input = '';\n" \
             "process.stdin.on('data', chunk => { input += chunk; }).on('end', () => {\n" \
             "  const data = JSON.parse(input);\n" + body + "\n});"
    completed = retry.run(['node', '-e', script, str(STUDIO)], input=json.dumps(payload),
                          capture_output=True, text=True, timeout=120)
    if completed.returncode:
        raise AssertionError(completed.stderr)
    return json.loads(completed.stdout)


def attempt(expression: str) -> str:
    """JS that evaluates `expression` and yields {ok, value} or {ok: false, message}."""
    return f'(() => {{ try {{ return {{ok: true, value: {expression}}}; }} ' \
           f'catch (error) {{ return {{ok: false, message: error.message}}; }} }})()'


class CompositionRecordTests(unittest.TestCase):
    """The record, its link and its file, without a browser."""

    def test_links_from_older_versions_read_as_what_they_always_played(self):
        links = ['', '?seed=123', '?seed=123&rv=2', '?seed=5&mix=s3.7.1',
                 '?seed=5&rv=2&mix=a1.2.3&fx=1&loop=boomerang', '?seed=9&fx=0&loop=forward&evolve=0',
                 '?seed=9&seconds=9999', '?seed=9&seconds=abc&gen=1', '?seed=4294967296&mix=q1.2',
                 '?seed=8&mix=s1.1', '?seed=8&fx_attack=2.5&fx_curve=smooth&fx_blur=9']
        out = run_node(r'''
process.stdout.write(JSON.stringify(data.map(link => {
  const record = S.compositionFromSearch(link);
  return {record, search: S.compositionSearch(record), again: S.compositionSearch(S.compositionFromSearch(S.compositionSearch(record)))};
})));''', links)
        records = [item['record'] for item in out]
        # A seed without ?rv is a version 1 roll, and its canonical link keeps it one (no rv written).
        self.assertEqual([(r['seed'], r['roll']) for r in records[:4]], [(None, 2), (123, 1), (123, 2), (5, 1)])
        self.assertEqual([item['search'] for item in out[:4]], ['', 'seed=123', 'seed=123&rv=2', 'seed=5&mix=s3.7.1'])
        # Defaults the page always meant are left out of the canonical link.
        self.assertEqual(out[4]['search'], 'seed=5&rv=2&mix=a1.2.3')
        self.assertEqual(out[5]['search'], 'seed=9&loop=forward&evolve=0&fx=0')
        self.assertEqual((records[6]['seconds'], out[6]['search']), (600, 'seed=9&seconds=600'))
        self.assertEqual((records[7]['seconds'], records[7]['builtin'], out[7]['search']), (120, True, 'seed=9&gen=1'))
        # Values the page ignores are read as it plays them: no seed, no mix.
        self.assertEqual((records[8]['seed'], records[8]['mix']), (None, None))
        self.assertIsNone(records[9]['mix'])
        self.assertEqual(records[10]['filter_settings'], {**DEFAULT_SETTINGS, 'attackSeconds': 2.5, 'curve': 'smooth',
                                                          'blurPx': 2})
        self.assertEqual(out[10]['search'], 'seed=8&fx_attack=2.5&fx_curve=smooth')
        for item in records:
            # Read into the current version (5); none of these links names own clips or a play mode.
            self.assertEqual((item['format'], item['name'], item['volume'], item['muted_panels'], item['own_clips'],
                              item['mode']), ('simvltanea.composition/5', '', 70, [], None, None))
        # The canonical link is a fixed point.
        self.assertEqual([item['search'] for item in out], [item['again'] for item in out])

    def test_levels_and_name_round_trip_through_the_link(self):
        out = run_node(r'''
const link = '?name=Dusk%20%E2%80%94%20window%0Aone&mute=3.1.3&vol=40&seed=77&rv=2&mix=s4.0.9.2&evolve=0';
const record = S.compositionFromSearch(link), search = S.compositionSearch(record);
process.stdout.write(JSON.stringify({record, search, back: S.compositionFromSearch('?' + search),
  bad: ['?seed=1&vol=101', '?seed=1&vol=-1', '?seed=1&mute=0.2', '?seed=1&mute=13', '?seed=1&mute=2.2', '?seed=1&mute=a',
        '?seed=1&mix=s1.2&mute=1.3'].map(q => S.compositionFromSearch(q)).map(r => [r.volume, r.muted_panels])}));''')
        record = out['record']
        # Mutes in a duplicated or unsorted list are malformed and therefore none; a single run is sorted.
        self.assertEqual(record['muted_panels'], [])
        self.assertEqual(record['name'], 'Dusk — window one')
        self.assertEqual((record['seed'], record['roll'], record['mix'], record['volume'], record['evolve']),
                         (77, 2, 's4.0.9.2', 40, False))
        self.assertEqual(out['search'], 'seed=77&rv=2&mix=s4.0.9.2&evolve=0&vol=40&name=Dusk+%E2%80%94+window+one')
        self.assertEqual(out['back'], record)
        self.assertEqual(out['bad'], [[70, []], [70, []], [70, []], [70, []], [70, []], [70, []], [70, [1]]])
        sorted_out = run_node(r'''
const r = S.compositionFromSearch('?seed=3&mute=4.1&mix=a0.1.2.3.4');
process.stdout.write(JSON.stringify([r.muted_panels, S.compositionSearch(r)]));''')
        self.assertEqual(sorted_out, [[1, 4], 'seed=3&mix=a0.1.2.3.4&mute=1.4'])

    def test_a_mix_family_initial_is_lowercase_for_every_record(self):
        """An uppercase initial is not a mix, with or without own clips, in the page and in Python alike."""
        own = '.'.join(['a' * 64, 'b' * 64])
        out = run_node(r'''
const own = data;
const read = q => { const r = S.compositionFromSearch(q); return [r.mix, r.own_clips]; };
const file = mix => JSON.stringify({format: 'simvltanea.composition/1', seed: 1, mix});
process.stdout.write(JSON.stringify({
  links: [read('?seed=17&rv=2&mix=s0.1&own=' + own), read('?seed=17&rv=2&mix=S0.1&own=' + own),
          read('?seed=5&mix=S3.7.1'), read('?seed=5&mix=A3.7.1')],
  files: ['s3.7.1', 'S3.7.1', 'A3.7.1'].map(mix => { try { return S.parseCompositionFile(file(mix)).mix; }
    catch (error) { return 'refused'; } })}));''', own)
        self.assertEqual(out['links'][0], ['s0.1', ['a' * 64, 'b' * 64]])
        self.assertEqual(out['links'][1:], [[None, None], [None, None], [None, None]])
        self.assertEqual(out['files'], ['s3.7.1', 'refused', 'refused'])
        from simvltanea.authoring import composition_file as reader
        self.assertIsNotNone(reader.normalize_composition({'format': 'simvltanea.composition/1', 'seed': 1, 'mix': 's3.7.1'}))
        for mix in ('S3.7.1', 'A3.7.1'):
            with self.assertRaises(Exception):
                reader.normalize_composition({'format': 'simvltanea.composition/1', 'seed': 1, 'mix': mix})

    def test_own_clip_framing_is_the_framing_the_library_roll_draws_for_the_seed(self):
        """A folder composition saved by any earlier Studio reopens with its framing: seedStyle is rollLibrary's."""
        out = run_node(r'''
const clips = Array.from({length: 9}, (_, index) => ({id: `clip-${index}`, look: null, mood: [], orientation: 'landscape'}));
const families = {strips: [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12], authored: [2, 3, 4, 5, 6, 7]};
const seeds = Array.from({length: 60}, (_, index) => index * 7919 + 17);
process.stdout.write(JSON.stringify(seeds.map(seed => {
  const rolled = S.rollLibrary(seed, families, clips, [], 2);
  return [rolled ? rolled.style : null, S.seedStyle(seed)];
})));''')
        self.assertTrue(all(rolled is not None for rolled, _ in out))
        for rolled, seeded in out:
            self.assertEqual(rolled, seeded)

    def test_file_is_canonical_and_round_trips_byte_for_byte(self):
        record = {'format': FORMAT, 'name': 'Night window', 'seed': 4242, 'roll': 2, 'mix': 's5.3.11',
                  'builtin': True, 'seconds': 90, 'loop': 'forward', 'evolve': False, 'filters': True,
                  'filter_settings': {**DEFAULT_SETTINGS, 'attackSeconds': 2.5, 'curve': 'smooth', 'tail': 0.3},
                  'volume': 35, 'muted_panels': [1, 3]}
        shuffled = dict(reversed(list(record.items())))
        shuffled['filter_settings'] = dict(reversed(list(record['filter_settings'].items())))
        out = run_node(r'''
const [a, b] = data, file = S.compositionFile(a);
const parsed = S.parseCompositionFile(file);
process.stdout.write(JSON.stringify({file, other: S.compositionFile(b), again: S.compositionFile(parsed), parsed,
  link: S.compositionSearch(parsed), viaLink: S.compositionFile(S.compositionFromSearch('?' + S.compositionSearch(parsed))),
  minimal: S.compositionFile(S.parseCompositionFile('{"format": "simvltanea.composition/1", "seed": 7}')),
  names: ['Night window', '  Ünïcode / Dämmerung!  ', '', '***', 'x'.repeat(200)].map(S.compositionFileName)}));''',
                       [record, shuffled])
        expected = json.dumps(record, indent=2, ensure_ascii=False) + '\n'
        self.assertEqual(out['file'], expected)
        self.assertEqual(out['other'], expected, 'key order in the input must not change the bytes')
        self.assertEqual(out['again'], expected)
        # In memory a record always carries the interaction (0, off, here); the file leaves it out at 0.
        # Read into the current version (5); without own clips, a play mode or seeded clocking the file is still
        # written as version 2.
        self.assertEqual(out['parsed'], {**record, 'format': 'simvltanea.composition/5', 'interaction': 0,
                                         'clocking': None, 'own_clips': None, 'mode': None})
        self.assertEqual(out['link'], 'seed=4242&rv=2&mix=s5.3.11&gen=1&seconds=90&loop=forward&evolve=0&'
                                      'fx_attack=2.5&fx_curve=smooth&fx_tail=0.3&vol=35&mute=1.3&name=Night+window')
        self.assertEqual(out['viaLink'], expected, 'the link and the file carry the same record')
        minimal = json.loads(out['minimal'])
        self.assertEqual(minimal, {'format': FORMAT, 'name': '', 'seed': 7, 'roll': 2, 'mix': None, 'builtin': False,
                                   'seconds': 120, 'loop': 'boomerang', 'evolve': True, 'filters': True,
                                   'filter_settings': DEFAULT_SETTINGS, 'volume': 70, 'muted_panels': []})
        self.assertEqual(out['names'][:4], ['night-window.simvltanea.json', 'unicode-dammerung.simvltanea.json',
                                            'composition.simvltanea.json', 'composition.simvltanea.json'])
        self.assertEqual(out['names'][4], 'x' * 60 + '.simvltanea.json')

    def test_malformed_and_newer_files_are_refused_with_a_reason(self):
        base = {'format': FORMAT, 'seed': 1}
        cases = [
            ('not json', 'it is not valid JSON'),
            ('[]', 'it is not a composition record'),
            (json.dumps({'format': 'simvltanea.layout-preset/1'}), 'it is not a SIMVLTANEA composition'),
            (json.dumps({'format': 'simvltanea.composition/6', 'seed': 1}), 'it was made by a newer Studio (simvltanea.composition/6)'),
            (json.dumps({'format': 'simvltanea.composition/one', 'seed': 1}), 'unknown format'),
            (json.dumps({'format': FORMAT}), 'the seed must be a whole number'),
            (json.dumps({**base, 'seed': -1}), 'the seed must be a whole number'),
            (json.dumps({**base, 'seed': 4294967296}), 'the seed must be a whole number'),
            (json.dumps({**base, 'seed': 1.5}), 'the seed must be a whole number'),
            (json.dumps({**base, 'clips': ['a']}), 'unknown field "clips"'),
            (json.dumps({**base, 'name': 7}), 'the name must be text'),
            (json.dumps({**base, 'name': 'two\nlines'}), 'the name must be one line'),
            (json.dumps({**base, 'name': 'x' * 81}), 'the name must be one line'),
            (json.dumps({**base, 'roll': 3}), 'the roll version must be 1 or 2'),
            (json.dumps({**base, 'mix': 's1.1'}), 'the panels must be'),
            (json.dumps({**base, 'mix': 'z1.2'}), 'the panels must be'),
            (json.dumps({**base, 'evolve': 'yes'}), 'evolve must be true or false'),
            (json.dumps({**base, 'seconds': 601}), 'the length must be a whole number of seconds from 1 to 600'),
            (json.dumps({**base, 'seconds': 0}), 'the length must be'),
            (json.dumps({**base, 'loop': 'reverse'}), 'the loop direction must be boomerang or forward'),
            (json.dumps({**base, 'filter_settings': {'warp': 1}}), 'unknown filter setting "warp"'),
            (json.dumps({**base, 'filter_settings': {'blurPx': 3}}), 'the filter setting blurPx is out of range'),
            (json.dumps({**base, 'filter_settings': {'curve': 'cubic'}}), 'the filter setting curve is out of range'),
            (json.dumps({**base, 'volume': 101}), 'the volume must be a whole number from 0 to 100'),
            (json.dumps({**base, 'volume': 0.5}), 'the volume must be'),
            (json.dumps({**base, 'muted_panels': [3, 1]}), 'the muted panels must be distinct'),
            (json.dumps({**base, 'muted_panels': [1, 1]}), 'the muted panels must be distinct'),
            (json.dumps({**base, 'muted_panels': [13]}), 'the muted panels must be distinct'),
            (json.dumps({**base, 'mix': 's1.2', 'muted_panels': [3]}), 'a muted panel is beyond the panel count'),
            (' ' * (64 * 1024 + 1), 'the file is too large'),
        ]
        out = run_node(f'''process.stdout.write(JSON.stringify(data.map(text => {attempt('S.parseCompositionFile(text)')})));''',
                       [text for text, _ in cases])
        for (text, reason), result in zip(cases, out):
            with self.subTest(text=text[:60]):
                self.assertFalse(result['ok'], result)
                self.assertTrue(result['message'].startswith('This composition cannot be opened: '), result['message'])
                self.assertIn(reason, result['message'])
        detected = run_node(r'''process.stdout.write(JSON.stringify(data.map(S.isCompositionText)));''',
                            ['{"format": "simvltanea.composition/9"}', '{"format": "simvltanea.layout-preset/1"}', 'x', '7'])
        self.assertEqual(detected, [True, False, False, False])

    def test_saved_shelf_keeps_names_and_survives_refusing_storage(self):
        out = run_node(r'''
const store = new Map();
const storage = {getItem: key => (store.has(key) ? store.get(key) : null), setItem: (key, value) => store.set(key, value)};
const shelf = S.createCompositionShelf(storage), record = name => ({format: S.COMPOSITION_FORMAT, name, seed: name.length});
const kept = [shelf.save(record('b night')), shelf.save(record('a dawn')), shelf.save({...record('b night'), volume: 10})];
const listed = shelf.list().map(r => [r.name, r.volume]);
// Another visit reads the same entries; a corrupt entry is left out, never repaired.
const raw = JSON.parse(store.get('simvltanea.compositions/1'));
raw.push({format: 'simvltanea.composition/1', name: 'broken'}, {format: 'simvltanea.composition/1', seed: 1});
store.set('simvltanea.compositions/1', JSON.stringify(raw));
const reread = S.createCompositionShelf(storage).list().map(r => r.name);
shelf.remove('a dawn');
const afterRemove = shelf.list().map(r => r.name);
let unnamed; try { shelf.save(record('')); } catch (error) { unnamed = error.message; }
const refusing = {getItem() { throw new Error('denied'); }, setItem() { throw new Error('denied'); }};
const memory = S.createCompositionShelf(refusing);
const memoryKept = memory.save(record('only now'));
const quota = {getItem() { return JSON.stringify([{...record('old'), format: 'simvltanea.composition/1'}]); },
  setItem() { throw new Error('quota'); }};
const quotaShelf = S.createCompositionShelf(quota), quotaKept = quotaShelf.save(record('new'));
store.set('simvltanea.compositions/1', 'not json');
process.stdout.write(JSON.stringify({kept, listed, reread, afterRemove, unnamed, memoryKept,
  memoryList: memory.list().map(r => r.name), quotaKept, quotaList: quotaShelf.list().map(r => r.name),
  corrupt: S.createCompositionShelf(storage).list(),
  stored: raw.slice(0, 2).map(entry => Object.keys(entry))}));''')
        self.assertEqual(out['kept'], [True, True, True])
        self.assertEqual(out['listed'], [['a dawn', 70], ['b night', 10]])
        self.assertEqual(out['reread'], ['a dawn', 'b night'])
        self.assertEqual(out['afterRemove'], ['b night'])
        self.assertEqual(out['unnamed'], 'A composition needs a name to be saved.')
        self.assertEqual((out['memoryKept'], out['memoryList']), (False, ['only now']))
        self.assertEqual((out['quotaKept'], out['quotaList']), (False, ['new', 'old']))
        self.assertEqual(out['corrupt'], [])
        self.assertEqual(out['stored'][0], ['format', 'name', 'seed', 'roll', 'mix', 'builtin', 'seconds', 'loop',
                                            'evolve', 'filters', 'filter_settings', 'volume', 'muted_panels'])


    def test_a_read_that_fails_later_keeps_the_last_list_read(self):
        out = run_node(r'''
const record = name => ({format: S.COMPOSITION_FORMAT, name, seed: name.length});
let fail = false;
const saved = JSON.stringify([record('dawn'), record('night')].map(r => JSON.parse(S.compositionFile(r))));
const flaky = {getItem() { if (fail) throw new Error('denied'); return saved; }, setItem() {}};
const shelf = S.createCompositionShelf(flaky);
const before = shelf.list().map(r => r.name);
fail = true;
const after = shelf.list().map(r => r.name), got = shelf.get('night') && shelf.get('night').name;
process.stdout.write(JSON.stringify({before, after, got}));''')
        self.assertEqual(out, {'before': ['dawn', 'night'], 'after': ['dawn', 'night'], 'got': 'night'})

SHARED = ('seed', 'family', 'panels', 'selection', 'style', 'volume', 'mutedPanels', 'evolving', 'filters',
          'effectSettings', 'loopMode', 'compositionName', 'source')


class CompositionBrowserTests(unittest.TestCase):
    """Save, reopen and share in the staged Studio, on fresh pages in headless Chrome."""

    setUpClass = harness.StudioBrowserTests.__dict__['setUpClass']
    tearDownClass = harness.StudioBrowserTests.__dict__['tearDownClass']
    open = harness.StudioBrowserTests.open
    snapshot = harness.StudioBrowserTests.snapshot
    settled = harness.StudioBrowserTests.settled
    add = harness.StudioBrowserTests.add

    def field(self, page):
        state = self.settled(page)
        return {key: state[key] for key in SHARED}

    def open_dialog(self, page):
        page.keyboard.press('s')
        page.wait_for_function("() => document.querySelector('#compositions').open")

    def reopen(self, page, action):
        """Run an action that opens a composition and wait for the fresh page it loads."""
        with page.expect_navigation():
            action()
        page.wait_for_function('() => window.SimvltaneaStudio && SimvltaneaStudio.snapshot && '
                               'window.compositionRuntime && SimvltaneaStudio.snapshot().seed !== null')
        return self.field(page)

    def compose(self, page):
        """Make an arrangement by hand: hold, one more panel, panel two muted, a quieter mix, a filter setting."""
        self.settled(page)
        page.keyboard.press('h')
        before = self.snapshot(page)['panels']
        page.keyboard.press('ArrowRight')
        page.wait_for_function('n => SimvltaneaStudio.snapshot().panels === n + 1', arg=before)
        self.settled(page)
        page.keyboard.press('2')
        page.keyboard.press('x')
        page.evaluate('''() => { const v = document.querySelector('#volume'); v.value = '35';
          v.dispatchEvent(new Event('input', {bubbles: true})); v.dispatchEvent(new Event('change', {bubbles: true})); }''')
        page.keyboard.press('e')
        page.wait_for_function("() => new URLSearchParams(location.search).get('mix') !== null")
        return self.field(page)

    def test_save_by_name_then_reopen_from_link_file_and_saved_list(self):
        page = self.open('?seed=4242&rv=2&gen=1')
        made = self.compose(page)
        self.assertEqual((made['evolving'], made['volume'], made['mutedPanels'], made['filters']), (False, 0.35, [1], False))
        self.open_dialog(page)
        page.fill('#cmp-name', 'Night window')
        page.click('#cmp-save')
        self.assertEqual(page.text_content('#cmp-status'), 'Saved “Night window” in this browser.')
        self.assertEqual(page.eval_on_selector_all('#cmp-saved .cmp-open', 'items => items.map(i => i.textContent)'),
                         ['Night window'])
        link = page.input_value('#cmp-link')
        made = {**made, 'compositionName': 'Night window'}
        expected_search = page.evaluate('''() => SimvltaneaStudio.compositionSearch(
          SimvltaneaStudio.compositionFromSearch(location.search))''')
        self.assertEqual(link, f'{self.url}?{expected_search}')
        self.assertRegex(expected_search, r'^seed=4242&rv=2&mix=s[\d.]+&gen=1&evolve=0&fx=0&vol=35&mute=2&name=Night\+window$')
        with page.expect_download() as download_info:
            page.click('#cmp-download')
        download = download_info.value
        self.assertEqual(download.suggested_filename, 'night-window.simvltanea.json')
        # Kept under the name the browser suggested, as a person's download folder would.
        saved_file = harness.ROOT / download.suggested_filename
        saved_file.parent.mkdir(parents=True, exist_ok=True)
        download.save_as(saved_file)
        text = saved_file.read_text(encoding='utf-8')
        record = json.loads(text)
        self.assertEqual((record['format'], record['name'], record['seed'], record['roll'], record['volume'],
                          record['muted_panels'], record['evolve'], record['filters'], record['builtin']),
                         (FORMAT, 'Night window', 4242, 2, 35, [2], False, False, True))
        self.assertEqual(text, json.dumps(record, indent=2, ensure_ascii=False) + '\n')

        # The link, on a fresh page in another browser profile, plays the same arrangement.
        other = self.open(link[len(self.url):])
        self.assertEqual(self.field(other), made)
        self.assertEqual(other.evaluate('location.search'), f'?{expected_search}')

        # The downloaded file, opened through the dialog on a fresh page, does the same.
        fresh = self.open('?gen=1')
        self.open_dialog(fresh)
        self.assertEqual(self.reopen(fresh, lambda: fresh.set_input_files('#cmp-file', str(saved_file))), made)
        # And through the add-yours picker or a drop: a composition file is not a layout file.
        dropped = self.open('?gen=1')
        self.assertEqual(self.reopen(dropped, lambda: dropped.set_input_files('#files', str(saved_file))), made)

        # The saved entry, in the same browser, reopens it after a shuffle moved on.
        page.keyboard.press('Escape')
        page.keyboard.press('r')
        page.wait_for_function('s => SimvltaneaStudio.snapshot().seed !== s', arg=4242)
        self.open_dialog(page)
        self.assertEqual(self.reopen(page, lambda: page.click('#cmp-saved .cmp-open')), made)
        self.open_dialog(page)
        page.click('#cmp-saved button[aria-label="Delete Night window"]')
        self.assertEqual(self.snapshot(page)['compositionsSaved'], [])

    def test_a_link_from_an_older_studio_plays_and_saves_as_its_original_roll(self):
        page = self.open('?seed=777&gen=1')
        original = self.field(page)
        self.open_dialog(page)
        link = page.input_value('#cmp-link')
        self.assertEqual(link, f'{self.url}?seed=777&gen=1', 'a version 1 roll must not gain ?rv=2')
        with page.expect_download() as download_info:
            page.click('#cmp-download')
        record = json.loads(Path(download_info.value.path()).read_text(encoding='utf-8'))
        self.assertEqual((record['seed'], record['roll'], record['mix']), (777, 1, None))
        again = self.open('?gen=1')
        self.open_dialog(again)
        self.assertEqual(self.reopen(again, lambda: again.set_input_files('#cmp-file', str(download_info.value.path()))),
                         original)
        # An older hand-edited link keeps its panels and gains nothing it did not ask for.
        edited = self.open('?seed=777&mix=s3.7.1&fx=1&loop=boomerang&gen=1')
        state = self.field(edited)
        self.assertEqual((state['family'], state['panels'], state['volume'], state['mutedPanels']), ('strips', 3, 0.7, []))
        self.open_dialog(edited)
        self.assertEqual(edited.input_value('#cmp-link'), f'{self.url}?seed=777&mix=s3.7.1&gen=1')

    def test_inside_the_application_shell_the_link_is_the_shells_watch_view(self):
        context = self.browser.new_context(viewport={'width': 1280, 'height': 720})
        self.addCleanup(context.close)
        page = context.new_page()
        errors = []
        page.on('pageerror', lambda error: errors.append(str(error)))
        shell = f'{self.origin}/{harness.SUBPATH}/'
        page.goto(f'{shell}?seed=99&rv=2&gen=1#watch')
        page.wait_for_function('() => document.querySelector("iframe[title=\'Watch composition\']")')
        watch = next(f for f in page.frames if f.url.split('?')[0].endswith('/watch.html'))
        watch.wait_for_function('() => window.SimvltaneaStudio && SimvltaneaStudio.snapshot && '
                                'SimvltaneaStudio.snapshot().seed !== null && !SimvltaneaStudio.snapshot().busy')
        watch.evaluate("() => document.querySelector('#compositions-open').click()")
        watch.wait_for_function("() => document.querySelector('#compositions').open")
        watch.fill('#cmp-name', 'Shell')
        watch.click('#cmp-save')
        link = watch.input_value('#cmp-link')
        self.assertEqual(link, f'{shell}?seed=99&rv=2&gen=1&name=Shell#watch')
        page.wait_for_function('() => location.search.includes("name=Shell")')
        # Opening the saved entry loads the shell at the composition's address, in its watch view.
        watch.evaluate("() => document.querySelector('#cmp-saved .cmp-open').click()")
        page.wait_for_url(link)
        watch = next(f for f in page.frames if f.url.split('?')[0].endswith('/watch.html'))
        watch.wait_for_function('() => window.SimvltaneaStudio && SimvltaneaStudio.snapshot && '
                                'SimvltaneaStudio.snapshot().seed !== null')
        self.assertEqual((watch.evaluate('SimvltaneaStudio.snapshot().seed'),
                          watch.evaluate('SimvltaneaStudio.snapshot().compositionName')), (99, 'Shell'))
        self.assertEqual(errors, [])

    def test_refusals_keep_the_page_and_dropped_videos_are_shareable(self):
        page = self.open('?seed=31&rv=2&gen=1')
        before = self.field(page)
        bad = harness.ROOT / 'newer.simvltanea.json'
        bad.parent.mkdir(parents=True, exist_ok=True)
        bad.write_text(json.dumps({'format': 'simvltanea.composition/6', 'seed': 1}), encoding='utf-8')
        self.open_dialog(page)
        page.set_input_files('#cmp-file', str(bad))
        page.wait_for_function("() => document.querySelector('#cmp-status').textContent !== ''")
        self.assertEqual(page.text_content('#cmp-status'),
                         'This composition cannot be opened: it was made by a newer Studio (simvltanea.composition/6).')
        self.assertEqual(self.field(page), before)
        # The twelve built-in loops are indices 0..11: a built-in file naming loop 12 is refused here,
        # before navigating, rather than reopening as the seed's unrelated roll.
        beyond = harness.ROOT / 'builtin-beyond.simvltanea.json'
        beyond.write_text(json.dumps({'format': 'simvltanea.composition/1', 'seed': 1, 'builtin': True,
                                      'mix': 's3.0.1.12'}), encoding='utf-8')
        address = page.url
        page.evaluate("() => { document.querySelector('#cmp-status').textContent = ''; }")
        page.set_input_files('#cmp-file', str(beyond))
        page.wait_for_function("() => document.querySelector('#cmp-status').textContent !== ''")
        self.assertEqual(page.text_content('#cmp-status'), 'The composition names a loop that is not in this library.')
        self.assertEqual((page.url, self.field(page)), (address, before))
        page.click('#cmp-save')
        self.assertEqual(page.text_content('#cmp-status'), 'Give the composition a name first.')
        page.keyboard.press('Escape')
        self.add(page, self.loops[:3])
        self.settled(page)
        self.open_dialog(page)
        # Dropped videos are named by fingerprint (#288): the composition saves and shares; only layout files cannot.
        self.assertTrue(page.is_hidden('#cmp-unavailable'))
        self.assertTrue(page.is_visible('#cmp-own'))
        self.assertEqual(page.eval_on_selector_all('#cmp-save, #cmp-copy, #cmp-download', 'items => items.map(i => i.disabled)'),
                         [False, False, False])
        self.assertIn('own=', page.input_value('#cmp-link'))

    # ---- videos dropped one by one (#288) -------------------------------------------------------------------

    def fingerprints(self, paths) -> dict[str, str]:
        return {Path(path).name: hashlib.sha256(Path(path).read_bytes()).hexdigest() for path in paths}

    def panel_fingerprints(self, page, by_name: dict[str, str]) -> list[str]:
        return [by_name[name] for name in self.settled(page)['selection']]

    def renamed(self, folder: str, paths) -> list[Path]:
        """Copies of ``paths`` under other names, in reverse order."""
        target = harness.ROOT / folder
        if target.exists():
            shutil.rmtree(target)
        target.mkdir(parents=True)
        out = []
        for index, path in enumerate(reversed(list(paths))):
            copy = target / f'other-name-{index}{Path(path).suffix}'
            shutil.copyfile(path, copy)
            out.append(copy)
        return out

    def test_dropped_videos_save_by_fingerprint_and_reopen_from_the_same_videos_in_any_order(self):
        videos = self.loops[:4]
        page = self.open('?gen=1&seed=31&rv=2')
        self.add(page, videos)
        made = self.settled(page)
        self.assertEqual((made['source'], made['panels']), ('own', 4))
        original = self.fingerprints(videos)
        expected = self.panel_fingerprints(page, original)
        # Save under a name, then read the link, the downloaded file and the saved list.
        self.open_dialog(page)
        page.fill('#cmp-name', 'Kitchen table')
        page.click('#cmp-save')
        link = page.input_value('#cmp-link')
        with page.expect_download() as download_info:
            page.click('#cmp-download')
        file_text = Path(download_info.value.path()).read_text(encoding='utf-8')
        stored = page.evaluate("localStorage.getItem('simvltanea.compositions/1')")
        record = json.loads(file_text)
        self.assertEqual((record['format'], record['name'], record['own_clips'], record['builtin']),
                         ('simvltanea.composition/3', 'Kitchen table', expected, False))
        self.assertEqual(json.loads(stored), [record])
        query = parse_qs(urlsplit(link).query)
        self.assertEqual(query['own'], ['.'.join(expected)])
        # No file name, path or size reaches the address, the file or the saved list.
        sizes = {Path(path).stat().st_size for path in videos}
        for text in (link, file_text, stored, page.evaluate('location.href')):
            for path in videos:
                self.assertNotIn(Path(path).name, text)
                self.assertNotIn(Path(path).stem, text)
                self.assertNotIn(str(Path(path).parent), text)
        numbers = [value for value in (*query.values(), *record.values()) if isinstance(value, (int, list))]
        flat = [item for value in numbers for item in (value if isinstance(value, list) else [value])]
        self.assertEqual({str(item) for item in flat} & {str(size) for size in sizes}, set())
        self.assertNotIn('size', file_text)
        # The file passes the command-line check.
        saved = harness.ROOT / 'kitchen-table.simvltanea.json'
        saved.write_text(file_text, encoding='utf-8')
        checked = retry.run([sys.executable, '-m', 'independent_loop_compositor', 'composition', 'check', str(saved)],
                            capture_output=True, text=True, timeout=120, cwd=harness.REPOSITORY)
        self.assertEqual((checked.returncode, checked.stdout.strip()), (0, f'ok {saved}'))

        # A fresh page from the link has none of the videos: it says what it needs and offers the picker.
        fresh = self.open('?' + urlsplit(link).query)
        waiting = self.snapshot(fresh)
        self.assertEqual(waiting['ownComposition'], {'pending': True, 'clips': 4})
        # The snapshot reports the pending composition before the panel is drawn: wait for the panel itself.
        fresh.wait_for_selector('#own-wait', state='visible', timeout=10000)
        self.assertIn('4 videos of your own', fresh.text_content('#own-wait-text'))
        self.assertEqual(fresh.text_content('#own-wait-pick'), 'Choose the videos')
        # The same videos, under other names and in another order, open the same clips in the same panels.
        again = self.renamed('dropped-again', videos)
        self.add(fresh, again)
        opened = self.settled(fresh)
        self.assertEqual(self.panel_fingerprints(fresh, self.fingerprints(again)), expected)
        self.assertEqual((opened['compositionName'], opened['ownComposition']),
                         ('Kitchen table', {'pending': False, 'clips': 4, 'found': 4, 'missing': 0, 'read': 4}))
        self.assertTrue(fresh.is_hidden('#own-wait'))
        self.assertIn('opened with its 4 clips', self.snapshot(fresh)['toast'])

    def test_a_video_with_other_bytes_is_never_taken_for_a_missing_clip(self):
        videos = self.loops[:4]
        page = self.open('?gen=1&seed=7&rv=2')
        self.add(page, videos)
        expected = self.panel_fingerprints(page, self.fingerprints(videos))
        self.open_dialog(page)
        link = page.input_value('#cmp-link')
        # Clocked, one ratio per panel: the panels left keep their own clocks, not their new places' (#267).
        fresh = self.open('?' + urlsplit(link).query + '&clock=sync&ratios=1,2,3,4')
        # Three of the four, and a fifth video named like the missing one: the missing panel is left out.
        missing = next(path for path in videos if self.fingerprints([path])[Path(path).name] == expected[1])
        kept = [path for path in videos if path != missing]
        impostor_dir = harness.ROOT / 'dropped-impostor'
        if impostor_dir.exists():
            shutil.rmtree(impostor_dir)
        impostor_dir.mkdir(parents=True)
        impostor = impostor_dir / Path(missing).name
        shutil.copyfile(self.loops[5], impostor)
        dropped = self.renamed('dropped-three', kept) + [impostor]
        self.add(fresh, dropped)
        opened = self.settled(fresh)
        by_name = self.fingerprints(dropped)
        self.assertEqual(self.panel_fingerprints(fresh, by_name), [expected[0], expected[2], expected[3]])
        self.assertEqual(opened['ownComposition'], {'pending': False, 'clips': 4, 'found': 3, 'missing': 1, 'read': 4})
        self.assertNotIn(by_name[impostor.name], self.panel_fingerprints(fresh, by_name))
        self.assertIn('1 of 4 clips are missing from the videos you added', self.snapshot(fresh)['toast'])
        clocking = self.snapshot(fresh)['clocking']
        self.assertEqual(clocking['record']['ratios'], ['1', '3', '4'])
        self.assertEqual([clock['rate'] for clock in clocking['clocks']], ['1', '3', '4'])
        self.assertEqual(parse_qs(urlsplit(fresh.url).query)['ratios'], ['1,3,4'])


    def test_a_composition_reopens_from_its_videos_dropped_in_separate_batches(self):
        """The first batch holds only some of its clips; the composition is kept until the rest arrive."""
        videos = self.loops[:4]
        page = self.open('?gen=1&seed=11&rv=2')
        self.add(page, videos)
        self.settled(page)
        page.keyboard.press('2')
        page.keyboard.press('x')
        page.wait_for_function('() => SimvltaneaStudio.snapshot().mutedPanels.length === 1')
        made = self.settled(page)
        expected = self.panel_fingerprints(page, self.fingerprints(videos))
        self.open_dialog(page)
        link = page.input_value('#cmp-link')
        fresh = self.open('?' + urlsplit(link).query)
        again = self.renamed('dropped-batches', videos)
        by_name = self.fingerprints(again)
        self.add(fresh, again[:2])
        partial = self.settled(fresh)
        self.assertEqual(partial['ownComposition'], {'pending': False, 'clips': 4, 'found': 2, 'missing': 2, 'read': 2})
        self.add(fresh, again[2:])
        opened = self.settled(fresh)
        self.assertEqual(opened['ownComposition'], {'pending': False, 'clips': 4, 'found': 4, 'missing': 0, 'read': 4})
        self.assertEqual(self.panel_fingerprints(fresh, by_name), expected)
        self.assertEqual((opened['family'], opened['seed'], opened['style'], opened['mutedPanels']),
                         (made['family'], made['seed'], made['style'], made['mutedPanels']))
        self.assertIn('opened with its 4 clips', opened['toast'])
        # Once it is whole, another video dropped plays as dropped videos always do.
        self.add(fresh, [self.loops[6]])
        self.assertEqual(self.settled(fresh)['ownComposition']['read'], 4)

    def test_a_mute_made_before_the_rest_of_a_composition_arrives_is_kept(self):
        """Muting a panel of a half-opened composition, then dropping the rest of its videos: the visitor's mute
        stays with its clip, and the clips that arrive take the composition's own mutes."""
        videos = self.loops[:4]
        page = self.open('?gen=1&seed=11&rv=2')
        self.add(page, videos)
        self.settled(page)
        page.keyboard.press('2')
        page.keyboard.press('x')
        page.wait_for_function('() => SimvltaneaStudio.snapshot().mutedPanels.length === 1')
        self.settled(page)
        expected = self.panel_fingerprints(page, self.fingerprints(videos))
        self.open_dialog(page)
        link = page.input_value('#cmp-link')
        fresh = self.open('?' + urlsplit(link).query)
        again = self.renamed('dropped-mute-edit', videos)
        by_name = self.fingerprints(again)
        self.add(fresh, again[:2])
        partial = self.settled(fresh)
        self.assertEqual(self.panel_fingerprints(fresh, by_name), expected[2:])
        self.assertEqual(partial['mutedPanels'], [])
        # The visitor mutes the half-opened field's first panel (the composition's third clip).
        fresh.keyboard.press('1')
        fresh.keyboard.press('x')
        fresh.wait_for_function('() => SimvltaneaStudio.snapshot().mutedPanels.length === 1')
        self.add(fresh, again[2:])
        opened = self.settled(fresh)
        self.assertEqual(opened['ownComposition'], {'pending': False, 'clips': 4, 'found': 4, 'missing': 0, 'read': 4})
        self.assertEqual(self.panel_fingerprints(fresh, by_name), expected)
        # Panel 2 is the composition's own mute; panel 3 holds the clip the visitor muted.
        self.assertEqual(opened['mutedPanels'], [1, 2])

    def test_a_retired_duplicate_slot_is_reused_without_its_resting_dim_or_held_gain(self):
        videos = self.loops[:2]
        page = self.open('?gen=1&seed=11&rv=2')
        self.add(page, videos)
        self.settled(page)
        result = page.evaluate("""() => { const live = compositionRuntime, [a, b] = [...live.nodes.values()];
          // b rests, dimmed and silent, then is found to show a's clip and is retired as a duplicate.
          b.resting = true; b.targetGain = 0; b.box.style.opacity = '.35'; b.box.style.transition = 'opacity 400ms linear';
          b.item = a.item;
          const retired = live.retireDuplicateNodes([b.id]), slot = live.slots.get(b.id);
          return {retired, kept: live.nodes.has(b.id), resting: slot.resting, targetGain: slot.targetGain,
                  opacity: slot.box.style.opacity, transition: slot.box.style.transition}; }""")
        self.assertEqual(result, {'retired': True, 'kept': False, 'resting': False, 'targetGain': None,
                                  'opacity': '1', 'transition': ''})

    def test_a_failed_handoff_while_a_composition_is_completed_never_leaves_a_clip_twice(self):
        """Completing a composition moves clips already playing to their saved panels; if one panel's handoff
        fails it keeps its outgoing clip, and the field is settled again with one panel per clip."""
        videos = self.loops[:4]
        page = self.open('?gen=1&seed=11&rv=2')
        self.add(page, videos)
        expected = self.panel_fingerprints(page, self.fingerprints(videos))
        self.open_dialog(page)
        link = page.input_value('#cmp-link')
        fresh = self.open('?' + urlsplit(link).query)
        again = self.renamed('dropped-handoff', videos)
        by_name = self.fingerprints(again)
        self.add(fresh, again[:2])
        # The partial field settles first, so the failure below meets the completion and not the opening.
        self.settled(fresh)
        partial = self.panel_fingerprints(fresh, by_name)
        self.assertEqual(partial, expected[2:])
        # The next handoff in panel 2 (whose clip moves to panel 4) fails once.
        fresh.evaluate("""() => { const live = compositionRuntime, native = live.replace;
          let failed = false;
          live.replace = function (node, ...rest) {
            if (!failed && node.id === 'loop-2') { failed = true; return Promise.reject(new Error('handoff refused')); }
            return native.call(this, node, ...rest);
          }; }""")
        fresh.on('pageerror', lambda error: None)
        self.add(fresh, again[2:])
        fresh.wait_for_function('() => compositionRuntime.nodes.size === 4 && !SimvltaneaStudio.snapshot().busy')
        settled = self.settled(fresh)
        shown = self.panel_fingerprints(fresh, by_name)
        live = fresh.evaluate("() => [...compositionRuntime.nodes.values()].map(node => node.item && node.item.sha256)")
        self.assertEqual(len(set(live)), 4, live)
        self.assertEqual(sorted(live), sorted(expected))
        self.assertEqual(shown, live)
        self.assertEqual(len(settled['selection']), 4)

    def test_persistent_completion_failures_do_not_publish_duplicates_or_retry_forever(self):
        videos = self.loops[:4]
        page = self.open('?gen=1&seed=11&rv=2')
        self.add(page, videos)
        self.open_dialog(page)
        link = page.input_value('#cmp-link')
        fresh = self.open('?' + urlsplit(link).query)
        again = self.renamed('dropped-persistent-handoff', videos)
        self.add(fresh, again[:2])
        self.settled(fresh)
        fresh.evaluate("""() => { const live = compositionRuntime, native = live.replace;
          live.replace = function (node, ...rest) {
            // Report occupied-panel handoffs as complete without changing the
            // resident. This deterministically produces [A, B, A, B] when the
            // two missing saved clips are admitted in their own new panels.
            if (node.item) return Promise.resolve(true);
            return native.call(this, node, ...rest);
          };
        }""")
        fresh.on('pageerror', lambda error: None)
        self.add(fresh, again[2:])
        snapshot = self.settled(fresh)
        fresh.wait_for_function('() => compositionRuntime.nodes.size === 2 && '
                                'SimvltaneaStudio.snapshot().selection.length === 2', timeout=15000)
        live = fresh.evaluate("() => [...compositionRuntime.nodes.values()].map(node => node.item.sha256)")
        self.assertEqual(len(live), 2, live)
        self.assertEqual(len(set(live)), 2, live)
        self.assertEqual(len(snapshot['selection']), 2, snapshot)
        self.assertEqual(self.panel_fingerprints(fresh, self.fingerprints(again)), live)
        # The exact attempt, resident-aware repair and duplicate-panel cleanup
        # are bounded; no further launch is left spinning after they settle.
        if snapshot['evolving']:
            fresh.keyboard.press('h')
        launches = fresh.evaluate('() => compositionRuntime.revision')
        fresh.wait_for_timeout(250)
        self.assertEqual(fresh.evaluate('() => compositionRuntime.revision'), launches)

    def test_dropped_videos_reopen_with_the_framing_they_were_saved_with(self):
        """The framing of a field of dropped videos follows its seed, so the saved seed reopens the same framing,
        whatever framing played before the drop and however many other videos are dropped beside it."""
        videos = self.loops[:3]
        for shuffle in (False, True):
            with self.subTest(shuffle=shuffle):
                page = self.open('?seed=31&rv=2')
                self.add(page, videos)
                made = self.settled(page)
                if shuffle:
                    page.keyboard.press('r')
                    page.wait_for_function('seed => SimvltaneaStudio.snapshot().seed !== seed', arg=made['seed'])
                    made = self.settled(page)
                expected = self.panel_fingerprints(page, self.fingerprints(videos))
                self.open_dialog(page)
                link = page.input_value('#cmp-link')
                fresh = self.open('?' + urlsplit(link).query)
                dropped = self.renamed(f'dropped-framing-{shuffle}', videos) + [self.loops[7], self.loops[8]]
                self.add(fresh, dropped)
                opened = self.settled(fresh)
                self.assertEqual(self.panel_fingerprints(fresh, self.fingerprints(dropped)), expected)
                self.assertEqual((opened['seed'], opened['style']), (made['seed'], made['style']))


if __name__ == '__main__':
    unittest.main()
