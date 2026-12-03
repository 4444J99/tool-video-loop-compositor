"""Your own library in the Studio: a folder or files read in the browser, never uploaded.

The reading and manifest-building helpers in browser.studio.js run in Node first: which files of a
chosen folder become clips and why the others do not, the id each clip is known by (checked against
Python's own SHA-256), and a manifest that is the same bytes whatever order the browser lists the
files in. The staged Studio is then driven in headless Chrome through the same harness as
test_browser_studio:

- a folder chosen through the ordinary folder input (the path Safari and Firefox take) lists its clips
  with thumbnails and durations, plays them in the panels, and answers every play-mode control;
- nothing is requested beyond the staged files;
- a composition of them is saved, named and reopened by fingerprint only (#239): the saved entry, the link
  and the file hold the SHA-256 of each clip and no file name, path, size or date; reopening with the same
  folder plays the same clips in the same panels, a missing clip is counted and its panel left out, and a
  remembered folder reopens such a composition by itself;
- the choice is remembered as far as the browser allows: without folder handles the page says to
  choose the folder again and reuses each clip's remembered thumbnail and duration; with them (a
  directory handle from the origin-private file system stands in for the native picker) the library
  reopens by itself on the next visit, or on request when the address names a composition;
- a folder dropped on the page becomes the library, and Forget removes everything remembered.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import shutil
import unittest
from pathlib import Path
from urllib.parse import parse_qs, quote, urlparse

import simvltanea.browser.test_browser_studio as harness
from simvltanea import subprocess_retry as retry

STUDIO = Path(__file__).with_name('browser.studio.js')
SCHEMA = 'simvltanea.local-library/1'
MIB = 1024 * 1024
FOLDER = harness.ROOT / 'own-library'
NO_HANDLES = 'delete window.showDirectoryPicker; delete window.showOpenFilePicker;'


def run_node(body: str, payload=None):
    script = "const S = require(process.argv[1]); let input = '';\n" \
             "process.stdin.on('data', chunk => { input += chunk; }).on('end', async () => {\n" \
             "  const data = JSON.parse(input);\n" + body + "\n});"
    completed = retry.run(['node', '-e', script, str(STUDIO)], input=json.dumps(payload),
                          capture_output=True, text=True, timeout=120)
    if completed.returncode:
        raise AssertionError(completed.stderr)
    return json.loads(completed.stdout)


def clip_id(path: str, size: int, modified: int) -> str:
    return hashlib.sha256(f'{SCHEMA}\n{path}\n{size}\n{modified}'.encode()).hexdigest()[:12]


class LocalManifestTests(unittest.TestCase):
    """Reading a chosen folder and building its manifest, without a browser."""

    def test_candidates_keep_videos_in_code_point_order_and_count_the_rest(self):
        entries = [
            {'path': 'Clips/b/zeta.mp4', 'size': 10, 'lastModified': 3},
            {'path': 'Clips/Älg.mov', 'size': 7, 'lastModified': 1},
            {'path': 'Clips/a.MOV', 'size': 5, 'lastModified': 2},
            {'path': 'Clips\\b\\Beta.webm', 'size': 4, 'lastModified': 5},
            {'path': 'Clips/.DS_Store', 'size': 6},
            {'path': 'Clips/._a.MOV', 'size': 4},
            {'path': 'Clips/__MACOSX/c.mp4', 'size': 4},
            {'path': 'Clips/.hidden/d.mp4', 'size': 4},
            {'path': 'Clips/notes.txt', 'size': 3},
            {'path': 'Clips/layout.json', 'size': 3},
            {'path': 'Clips/empty.mp4', 'size': 0},
            {'path': 'Clips/huge.m4v', 'size': 1024 * MIB + 1},
            {'path': 'Clips/a.MOV', 'size': 5, 'lastModified': 2},
            {'path': 'Clips/clip.mkv', 'size': 9, 'type': 'video/x-matroska'},
        ]
        out = run_node(r'''
const strip = S.localCandidates(data, {strip: true}), keep = S.localCandidates(data);
const reversed = S.localCandidates(data.slice().reverse(), {strip: true});
const row = r => [r.path, r.size, r.lastModified, r.type];
process.stdout.write(JSON.stringify({files: strip.files.map(row), skipped: strip.skipped,
  text: S.localSkippedText(strip.skipped), kept: keep.files.map(r => r.path),
  reversed: reversed.files.map(row), none: S.localSkippedText(S.localCandidates([]).skipped)}));''', entries)
        self.assertEqual(out['files'], [['a.MOV', 5, 2, ''], ['b/Beta.webm', 4, 5, ''], ['b/zeta.mp4', 10, 3, ''],
                                        ['clip.mkv', 9, 0, 'video/x-matroska'], ['Älg.mov', 7, 1, '']])
        self.assertEqual(out['reversed'], out['files'])
        self.assertEqual(out['kept'][0], 'Clips/a.MOV')
        self.assertEqual(out['skipped'], {'hidden': 4, 'other': 2, 'empty': 1, 'large': 1, 'repeated': 1, 'extra': 0,
                                          'deep': 0, 'unread': 0})
        self.assertEqual(out['text'], '2 files are not videos; 4 hidden files were skipped; 1 file is empty; '
                                      '1 file is over 1024 MiB; 1 file was listed twice.')
        self.assertEqual(out['none'], '')

    def test_a_library_holds_at_most_five_thousand_clips(self):
        out = run_node(r'''
const rows = Array.from({length: 5003}, (_, i) => ({path: `c/${String(i).padStart(5, '0')}.mp4`, size: 1}));
const {files, skipped} = S.localCandidates(rows);
process.stdout.write(JSON.stringify({count: files.length, last: files[files.length - 1].path, skipped,
  text: S.localSkippedText(skipped)}));''')
        self.assertEqual((out['count'], out['last'], out['skipped']['extra']), (5000, 'c/04999.mp4', 3))
        self.assertEqual(out['text'], '3 files are beyond the first 5000.')

    # Fake folders for the walks: a directory handle (showDirectoryPicker) and a dropped entry
    # (webkitGetAsEntry), both built from {name: size | {children}}.
    FAKE_FOLDERS = r'''
const handle = (name, node) => ({kind: 'directory', name, async *entries() {
  for (const [key, value] of Object.entries(node)) yield [key, typeof value === 'number'
    ? {kind: 'file', name: key, async getFile() { return {size: value, lastModified: 1, type: ''}; }}
    : handle(key, value)];
}});
const entry = (name, node) => typeof node === 'number'
  ? {name, isFile: true, isDirectory: false, file(ok) { ok({size: node, lastModified: 1, type: ''}); }}
  : {name, isFile: false, isDirectory: true, createReader() {
      let done = false;
      return {readEntries(ok) { ok(done ? [] : Object.entries(node).map(([key, value]) => entry(key, value))); done = true; }};
    }};
const nest = (levels, leaf) => { let node = leaf; for (let i = levels; i > 0; i--) node = {[`d${i}`]: node}; return node; };
'''

    def test_folder_walks_count_what_their_caps_leave_out(self):
        out = run_node(self.FAKE_FOLDERS + r'''
// Files at depth 16 are read; files in folders deeper than that are counted, never silently dropped.
const tree = {'top.mp4': 3, ...nest(16, {'kept.mp4': 4, 'deeper': {'lost.mp4': 5, 'lost.mov': 6, '.hidden.mp4': 1}})};
const report = async walk => {
  const cut = S.localWalk(), entries = await walk(cut);
  const {files, skipped} = S.localCandidates(entries, {cut, strip: walk.strip});
  return {paths: files.map(row => row.path), skipped, text: S.localSkippedText(skipped)};
};
const byHandle = cut => S.walkDirectory(handle('Clips', tree), '', [], 0, cut);
const byDrop = cut => S.walkEntry(entry('Clips', tree), '', [], 0, cut);
byDrop.strip = true;
// A listing cap of 3: the fourth and later files are counted as unread.
const many = Object.fromEntries(Array.from({length: 6}, (_, i) => [`c${i}.mp4`, 1]));
const small = S.localWalk({entries: 3});
const listed = await S.walkDirectory(handle('Many', many), '', [], 0, small);
const tiny = S.localWalk({names: 4});
const partial = await S.walkEntry(entry('Many', many), '', [], 0, tiny);
const partialSkipped = S.localCandidates(partial, {cut: tiny, strip: true}).skipped;
process.stdout.write(JSON.stringify({handle: await report(byHandle), drop: await report(byDrop),
  listed: listed.map(row => row.path), small: {deep: small.deep, unread: small.unread, unfinished: small.unfinished},
  partial: partial.length, partialSkipped, partialText: S.localSkippedText(partialSkipped),
  partialCount: S.localSkippedCount(partialSkipped), caps: [S.LOCAL_WALK_DEPTH, S.LOCAL_WALK_ENTRIES]}));''')
        self.assertEqual(out['caps'], [16, 20000])
        deep_path = '/'.join(f'd{i}' for i in range(1, 17)) + '/kept.mp4'
        for walk in ('handle', 'drop'):
            self.assertEqual(out[walk]['paths'], [deep_path, 'top.mp4'], walk)
            self.assertEqual((out[walk]['skipped']['deep'], out[walk]['skipped']['unread']), (2, 0), walk)
            self.assertEqual(out[walk]['text'], '2 files are in folders nested more than 16 deep.', walk)
        self.assertEqual(out['listed'], ['c0.mp4', 'c1.mp4', 'c2.mp4'])
        self.assertEqual(out['small'], {'deep': 0, 'unread': 3, 'unfinished': False})
        # A walk that meets more names than it may read stops, and says it read the folder only in part.
        self.assertEqual(out['partial'], 3)
        self.assertTrue(out['partialSkipped']['unfinished'])
        self.assertEqual(out['partialCount'], 0)
        self.assertEqual(out['partialText'], 'the folder holds more than 200000 entries and was read only in part.')

    def test_a_folder_walk_lists_at_most_twenty_thousand_files_and_counts_the_rest(self):
        out = run_node(self.FAKE_FOLDERS + r'''
const many = Object.fromEntries(Array.from({length: 20004}, (_, i) => [`c${String(i).padStart(5, '0')}.txt`, 1]));
const cut = S.localWalk(), entries = await S.walkDirectory(handle('Many', many), '', [], 0, cut);
const {skipped} = S.localCandidates(entries, {cut});
process.stdout.write(JSON.stringify({listed: entries.length, skipped, text: S.localSkippedText(skipped)}));''')
        self.assertEqual(out['listed'], 20000)
        self.assertEqual((out['skipped']['other'], out['skipped']['unread']), (20000, 4))
        self.assertEqual(out['text'], '20000 files are not videos; 4 files are beyond the first 20000 in the folder.')

    def test_clip_ids_are_the_digest_of_path_size_and_modification_time(self):
        rows = [{'path': 'a.mov', 'size': 5, 'lastModified': 2}, {'path': 'a.mov', 'size': 6, 'lastModified': 2},
                {'path': 'a.mov', 'size': 5, 'lastModified': 3}, {'path': './sub\\Ünï.mp4', 'size': 5},
                {'path': 'sub/Ünï.mp4', 'size': 5, 'lastModified': 0}]
        out = run_node(r'''
Promise.all(data.map(row => S.localClipId(row))).then(ids => process.stdout.write(JSON.stringify(ids)));''', rows)
        expected = [clip_id('a.mov', 5, 2), clip_id('a.mov', 6, 2), clip_id('a.mov', 5, 3),
                    clip_id('sub/Ünï.mp4', 5, 0), clip_id('sub/Ünï.mp4', 5, 0)]
        self.assertEqual(out, expected)
        self.assertEqual(len(set(out[:4])), 4)
        refused = run_node(r'''
S.localClipId({path: 'a.mp4', size: 1}, null).then(() => process.stdout.write('null'),
  error => process.stdout.write(JSON.stringify(error.message)));''')
        self.assertEqual(refused, 'This page needs HTTPS or localhost to read your clips.')

    def test_the_manifest_is_the_same_bytes_whatever_order_the_files_arrive_in(self):
        probed = [
            {'id': clip_id('b.mp4', 900, 1), 'path': 'b.mp4', 'size': 900, 'width': 1920, 'height': 1080,
             'duration': 2.0999999},
            {'id': clip_id('a.mov', 800, 1), 'path': 'a.mov', 'size': 800, 'width': 1080, 'height': 1920,
             'duration': 3.7},
            {'path': 'c.mov', 'refusal': 'this browser cannot play it'},
            {'id': clip_id('d.mp4', 10, 1), 'path': 'd.mp4', 'size': 10, 'width': 64, 'height': 64, 'duration': 0.2},
            {'id': clip_id('a.mov', 800, 1), 'path': 'e.mp4', 'size': 800, 'width': 64, 'height': 48, 'duration': 1},
            {'id': clip_id('f.mp4', 10, 1), 'path': 'f.mp4', 'size': 10, 'width': 0, 'height': 48, 'duration': 1},
            {'id': clip_id('g.mp4', 10, 1), 'path': 'g.mp4', 'size': 10, 'width': 64, 'height': 48,
             'duration': 7 * 3600},
        ]
        out = run_node(r'''
const a = S.localManifest('  My\tclips  ', data), b = S.localManifest('My clips', data.slice().reverse());
process.stdout.write(JSON.stringify({a: S.localManifestText(a), b: S.localManifestText(b), clips: S.localLibraryClips(a)}));''',
                       probed)
        self.assertEqual(out['a'], out['b'])
        manifest = json.loads(out['a'])
        self.assertEqual(out['a'], json.dumps(manifest, indent=2, ensure_ascii=False) + '\n')
        self.assertEqual((manifest['schema'], manifest['name'], manifest['fps']), (SCHEMA, 'My clips', 24))
        self.assertEqual(manifest['clips'], [
            {'id': clip_id('a.mov', 800, 1), 'path': 'a.mov', 'bytes': 800, 'width': 1080, 'height': 1920,
             'orientation': 'portrait', 'frames': 88, 'duration': '11/3', 'duration_seconds': 88 / 24},
            {'id': clip_id('b.mp4', 900, 1), 'path': 'b.mp4', 'bytes': 900, 'width': 1920, 'height': 1080,
             'orientation': 'landscape', 'frames': 50, 'duration': '25/12', 'duration_seconds': 50 / 24}])
        self.assertEqual(manifest['refused'], [
            {'path': 'c.mov', 'reason': 'this browser cannot play it'},
            {'path': 'd.mp4', 'reason': 'it lasts under 0.25 s'},
            {'path': 'e.mp4', 'reason': 'its name repeats another clip'},
            {'path': 'f.mp4', 'reason': 'its picture size is out of range'},
            {'path': 'g.mp4', 'reason': 'it lasts over six hours'}])
        self.assertEqual([(clip['path'], clip['orientation'], clip['look'], clip['mood'], clip['local'])
                          for clip in out['clips']],
                         [('a.mov', 'portrait', None, [], True), ('b.mp4', 'landscape', None, [], True)])

    def test_only_a_valid_local_manifest_becomes_a_library(self):
        out = run_node(r'''
const good = S.localManifest('x', [{id: 'abcdefabcdef', path: 'a.mp4', size: 5, width: 4, height: 3, duration: 1}]);
const bad = [null, {...good, schema: 'simvltanea.public-demo/1'}, {...good, fps: 30}, {...good, clips: []},
  {...good, clips: [good.clips[0], good.clips[0]]}, {...good, clips: [{...good.clips[0], orientation: 'portrait'}]},
  {...good, clips: [{...good.clips[0], duration_seconds: 1.5}]}, {...good, clips: [{...good.clips[0], path: ''}]},
  {...good, clips: [{...good.clips[0], frames: 2, duration_seconds: 2 / 24}]}];
process.stdout.write(JSON.stringify({good: S.localLibraryClips(good).length, bad: bad.map(S.localLibraryClips),
  names: ['', '\u0007', 'x'.repeat(200)].map(S.localName).map(n => n.length === 120 ? 120 : n)}));''')
        self.assertEqual(out['good'], 1)
        self.assertEqual(out['bad'], [None] * 9)
        self.assertEqual(out['names'], ['Your clips', 'Your clips', 120])

    def test_a_retained_panel_from_outside_the_library_does_not_break_the_next_choice(self):
        out = run_node(r'''
const m = S.localManifest('x', [0, 1, 2, 3, 4].map(i => ({id: String(i).repeat(12), path: `c${i}.mp4`, size: 5,
  width: i % 2 ? 4 : 3, height: i % 2 ? 3 : 4, duration: 1})));
const clips = S.localLibraryClips(m);
const picked = S.chooseClips(clips, 2, 'strips', S.seededRandom(7), [null, 1]);
const plain = [S.chooseClips(clips, 2, 'strips', S.seededRandom(7), [1]), S.chooseClips(clips, 2, 'strips', S.seededRandom(7), [1])];
process.stdout.write(JSON.stringify({picked, plain}));''')
        self.assertEqual(len(out['picked']), 2)
        self.assertTrue(all(isinstance(index, int) and 0 <= index < 5 and index != 1 for index in out['picked']))
        self.assertEqual(len(set(out['picked'])), 2)
        self.assertEqual(out['plain'][0], out['plain'][1])

    def test_durations_and_what_each_browser_can_remember_are_said_plainly(self):
        out = run_node(r'''
process.stdout.write(JSON.stringify({clock: [0, 7.9, 65, 3723, -1, NaN].map(S.formatClock),
  modes: [{handles: true}, {handles: false}, {handles: true, storage: false}].map(S.localMemory)}));''')
        self.assertEqual(out['clock'], ['0:00', '0:07', '1:05', '1:02:03', '0:00', '0:00'])
        handles, listed, none = out['modes']
        self.assertEqual([handles['mode'], listed['mode'], none['mode']], ['handles', 'list', 'none'])
        self.assertIn('reopen your choice next time', handles['text'])
        self.assertIn('Safari and Firefox', listed['text'])
        self.assertIn('choose the same folder again', listed['text'])
        self.assertIn('private window', none['text'])


class LocalLibraryBrowserTests(unittest.TestCase):
    """A folder of clips in the staged Studio, in headless Chrome."""

    open = harness.StudioBrowserTests.open
    snapshot = harness.StudioBrowserTests.snapshot
    settled = harness.StudioBrowserTests.settled
    playing = harness.StudioBrowserTests.playing
    unlock = harness.StudioBrowserTests.unlock
    allowed = harness.StudioBrowserTests.allowed

    @classmethod
    def setUpClass(cls):
        """The harness's staged Studio and fixtures, then a folder of clips beside them."""
        harness.StudioBrowserTests.__dict__['setUpClass'].__func__(cls)
        if FOLDER.exists():
            shutil.rmtree(FOLDER)
        clips = FOLDER / 'Clips'
        (clips / 'night').mkdir(parents=True)
        (clips / '.cache').mkdir()
        cls.videos = []
        for index, (name, _, _) in enumerate(harness.LOOPS[:6]):
            target = (clips / 'night' if index % 2 else clips) / name
            shutil.copyfile(cls.fixtures[name], target)
            cls.videos.append(target)
        shutil.copyfile(cls.fixtures['prores.mov'], clips / 'master.mov')
        shutil.copyfile(cls.fixtures['garbage.mp4'], clips / 'broken.mp4')
        (clips / '.DS_Store').write_bytes(b'\0' * 64)
        (clips / '.cache' / 'loop-9.mp4').write_bytes(cls.fixtures['loop-9.mp4'].read_bytes())
        (clips / 'notes.txt').write_text('not a clip\n')
        # A folder whose only video decodes but is too short to be a loop: the manifest refuses it.
        (FOLDER / 'Short').mkdir()
        harness.ffmpeg('-f', 'lavfi', '-i', 'testsrc2=size=192x144:rate=30', '-t', '0.1', '-c:v', 'libx264',
                       '-preset', 'ultrafast', '-pix_fmt', 'yuv420p', str(FOLDER / 'Short' / 'blink.mp4'))
        cls.expected = sorted(path.relative_to(clips).as_posix() for path in cls.videos)

    tearDownClass = harness.StudioBrowserTests.__dict__['tearDownClass']

    def choose_folder(self, page):
        page.set_input_files('#lib-folder-input', str(FOLDER / 'Clips'))
        page.wait_for_function("() => SimvltaneaStudio.snapshot().source === 'local' && !SimvltaneaStudio.snapshot().busy",
                               timeout=90000)
        return self.snapshot(page)

    def open_library(self, page):
        page.keyboard.press('o')
        page.wait_for_function("() => document.querySelector('#library').open")

    def test_a_folder_plays_with_thumbnails_durations_and_every_play_mode(self):
        page = self.open('?seconds=30&evolve=0', init_script=NO_HANDLES)
        self.assertEqual(page.get_attribute('#library-open', 'aria-label'), 'Your library')
        self.open_library(page)
        self.assertIn('never uploaded', page.inner_text('#library'))
        self.assertIn('Safari and Firefox', page.inner_text('#lib-memory'))
        page.keyboard.press('Escape')
        page.wait_for_function("() => !document.querySelector('#library').open")
        snap = self.choose_folder(page)
        local = snap['local']
        self.assertEqual((local['name'], local['kind'], local['clips'], local['paths']), ('Clips', 'folder', 6, self.expected))
        self.assertEqual(local['refused'], [{'path': 'broken.mp4', 'reason': 'this browser cannot play it'},
                                            {'path': 'master.mov', 'reason': 'this browser cannot play it'}])
        self.assertEqual(local['skipped'], {'hidden': 2, 'other': 1, 'empty': 0, 'large': 0, 'repeated': 0, 'extra': 0,
                                            'deep': 0, 'unread': 0})
        self.assertEqual((local['thumbnails'], local['memory'], local['reused'], local['read']), (6, 'list', 0, 8))
        seconds = {name: value for name, value, _ in harness.LOOPS}
        for path, duration in zip(local['paths'], local['durations']):
            self.assertLessEqual(duration, seconds[Path(path).name])
            self.assertGreater(duration, seconds[Path(path).name] - 0.1)
        manifest = json.loads(local['manifest'])
        modified = {path.relative_to(FOLDER / 'Clips').as_posix(): path for path in self.videos}
        for clip in manifest['clips']:
            self.assertEqual(clip['bytes'], modified[clip['path']].stat().st_size)
            self.assertEqual(len(clip['id']), 12)
        self.assertIn('6 clips from “Clips”. Nothing was uploaded.', snap['toast'])

        state = self.playing(page, snap['panels'])
        self.assertTrue(set(self.snapshot(page)['selection']) <= {clip['id'] for clip in manifest['clips']})
        self.assertEqual(len(set(state['sha'])), len(state['sha']))
        expected_sha = {hashlib.sha256(path.read_bytes()).hexdigest() for path in self.videos}
        self.assertTrue(set(state['sha']) <= expected_sha)

        # The list shows every clip with its thumbnail, name and duration, and outlines those on screen.
        self.open_library(page)
        items = page.evaluate('''() => [...document.querySelectorAll('#lib-clips li')].map(li => ({
          src: li.querySelector('img') && li.querySelector('img').src, name: li.querySelector('.lib-name').textContent,
          text: li.textContent, playing: li.dataset.playing === 'true',
          loaded: Boolean(li.querySelector('img') && li.querySelector('img').complete &&
            li.querySelector('img').naturalWidth > 0)}))''')
        self.assertEqual([item['name'] for item in items], self.expected)
        self.assertTrue(all(item['src'].startswith('blob:') for item in items))
        page.wait_for_function('''() => [...document.querySelectorAll('#lib-clips img')].every(img =>
          img.complete && img.naturalWidth === 192)''')
        self.assertTrue(all(item['text'].endswith('0:01') or item['text'].endswith('0:02') for item in items), items)
        self.assertEqual(sum(item['playing'] for item in items), snap['panels'])
        page.keyboard.press('Escape')

        # Every play mode applies: sound, shuffle, the panel keys, counts, layout, hold and filters.
        self.unlock(page)
        self.assertEqual(page.evaluate('compositionRuntime.plan.sources.map(s => s.audio_stream.codec)'),
                         ['aac'] * snap['panels'])
        before = self.settled(page)['selection']
        page.keyboard.press('r')
        page.wait_for_function('b => SimvltaneaStudio.snapshot().selection.join() !== b.join()', arg=before)
        self.settled(page)
        count = self.snapshot(page)['panels']
        page.keyboard.press('+' if count < 6 else '-')
        page.wait_for_function('n => SimvltaneaStudio.snapshot().panels !== n', arg=count)
        self.settled(page)
        before = self.snapshot(page)['selection']
        if len(before) < 6:
            page.keyboard.press('1')
            page.keyboard.press('n')
            page.wait_for_function('b => SimvltaneaStudio.snapshot().selection[0] !== b[0]', arg=before)
            self.settled(page)
        family = self.snapshot(page)['family']
        page.keyboard.press('l')
        page.wait_for_function('f => SimvltaneaStudio.snapshot().family !== f', arg=family)
        self.settled(page)
        evolving = self.snapshot(page)['evolving']
        page.keyboard.press('h')
        self.assertEqual(self.snapshot(page)['evolving'], not evolving)
        filters = self.snapshot(page)['filters']
        page.keyboard.press('e')
        self.assertEqual(self.snapshot(page)['filters'], not filters)
        # Loop direction is offered (this browser has WebCodecs), and your own clips start forward;
        # test_browser_boomerang builds their boomerang loops.
        self.assertTrue(page.is_visible('#loop-mode'))
        self.assertEqual(self.snapshot(page)['loopMode'], 'forward')
        final = self.playing(page)
        self.assertTrue(set(final['sha']) <= expected_sha)
        self.assertEqual(self.snapshot(page)['source'], 'local')
        self.assertNotIn('mix=', page.evaluate('location.search'))
        # A composition of them can be saved and shared by fingerprint; the dialog says where it opens.
        page.keyboard.press('s')
        page.wait_for_function("() => document.querySelector('#compositions').open")
        self.assertTrue(page.is_hidden('#cmp-unavailable'))
        self.assertTrue(page.is_visible('#cmp-own'))
        self.assertFalse(page.is_disabled('#cmp-copy'))
        page.keyboard.press('Escape')
        self.assertEqual(self.allowed(page), [])

        # Next visit (a browser without folder handles): the choice and the clips' facts are remembered.
        page.reload()
        page.wait_for_function('() => window.SimvltaneaStudio && SimvltaneaStudio.snapshot().seed !== null')
        page.wait_for_function("() => /press O to choose it again/.test(SimvltaneaStudio.snapshot().toast)")
        self.assertNotEqual(self.snapshot(page)['source'], 'local')
        self.open_library(page)
        self.assertIn('Last time: “Clips” (6 clips). Choose it again', page.inner_text('#lib-remembered'))
        self.assertTrue(page.is_hidden('#lib-reopen'))
        page.keyboard.press('Escape')
        again = self.choose_folder(page)['local']
        self.assertEqual((again['reused'], again['read'], again['thumbnails']), (6, 2, 6))
        self.assertEqual(again['manifest'], local['manifest'])
        self.playing(page)

        # Forget removes the choice and every remembered thumbnail and duration.
        self.open_library(page)
        page.click('#lib-forget')
        page.wait_for_function("() => /^Forgotten/.test(document.querySelector('#lib-status').textContent)")
        self.assertTrue(page.is_hidden('#lib-remembered'))
        self.assertEqual(self.counts(page), [0, 0])

    def compositions(self, page):
        page.keyboard.press('s')
        page.wait_for_function("() => document.querySelector('#compositions').open")

    def assert_private(self, *texts):
        """No file name, folder name, path, size or modification time of the folder's files in any text."""
        clips = FOLDER / 'Clips'
        for text in texts:
            tokens = set(re.findall(r'[0-9A-Za-z]+', text))
            self.assertNotIn(str(FOLDER), text)
            self.assertNotIn('Clips', text)
            for path in clips.rglob('*'):
                relative = path.relative_to(clips).as_posix()
                for needle in {path.name, path.stem, relative, str(path), quote(relative, safe='')}:
                    self.assertNotIn(needle, text)
                if path.is_file():
                    stat = path.stat()
                    for number in (stat.st_size, int(stat.st_mtime), int(stat.st_mtime * 1000)):
                        self.assertNotIn(str(number), tokens, f'{relative}: {number}')

    def wait_pending(self, page):
        page.wait_for_function('() => window.SimvltaneaStudio && SimvltaneaStudio.snapshot().seed !== null && '
                               'SimvltaneaStudio.snapshot().ownComposition && SimvltaneaStudio.snapshot().ownComposition.pending')

    def test_a_composition_of_own_clips_is_saved_named_and_reopened_by_fingerprint(self):
        page = self.open('?seconds=30&evolve=0', init_script=NO_HANDLES)
        snap = self.choose_folder(page)
        shown = self.playing(page, snap['panels'])['sha']
        by_sha = {hashlib.sha256(path.read_bytes()).hexdigest(): path for path in self.videos}
        self.assertTrue(set(shown) <= set(by_sha))
        family, style = self.snapshot(page)['family'], self.snapshot(page)['style']

        # Saved under a name; the link and the file carry fingerprints only.
        self.compositions(page)
        self.assertTrue(page.is_visible('#cmp-own'))
        self.assertTrue(page.is_hidden('#cmp-unavailable'))
        self.assertIn('opens only where the same clips are present', page.inner_text('#cmp-own'))
        self.assertEqual(page.eval_on_selector_all('#cmp-save, #cmp-copy, #cmp-download', 'items => items.map(i => i.disabled)'),
                         [False, False, False])
        page.fill('#cmp-name', 'Evening study')
        page.click('#cmp-save')
        page.wait_for_function("() => /^Saved/.test(document.querySelector('#cmp-status').textContent)")
        self.assertEqual(page.text_content('#cmp-status'), 'Saved “Evening study” in this browser.')
        link = page.input_value('#cmp-link')
        with page.expect_download() as download_info:
            page.click('#cmp-download')
        text = Path(download_info.value.path()).read_text(encoding='utf-8')
        self.assertEqual(download_info.value.suggested_filename, 'evening-study.simvltanea.json')
        self.assertIn('opens only where the same clips are present', page.text_content('#cmp-status'))
        stored = page.evaluate("localStorage.getItem('simvltanea.compositions/1')")
        record = json.loads(text)
        letter = {'strips': 's', 'authored': 'a'}[family]
        self.assertEqual((record['format'], record['name'], record['seed'], record['mix'], record['builtin']),
                         ('simvltanea.composition/3', 'Evening study', snap['seed'],
                          letter + '.'.join(str(i) for i in range(len(shown))), False))
        self.assertEqual(record['own_clips'], shown)
        self.assertEqual(json.loads(stored), [record])
        self.assertEqual(parse_qs(urlparse(link).query)['own'], ['.'.join(shown)])
        self.assert_private(link, stored, text)
        page.keyboard.press('Escape')
        self.assertEqual(self.allowed(page), [])

        # Next visit: open the saved composition; it waits for its folder, which is chosen again.
        page.reload()
        page.wait_for_function('() => window.SimvltaneaStudio && SimvltaneaStudio.snapshot().seed !== null')
        self.compositions(page)
        self.assertEqual(page.eval_on_selector_all('#cmp-saved .cmp-open', 'items => items.map(i => i.textContent)'),
                         ['Evening study'])
        with page.expect_navigation():
            page.click('#cmp-saved .cmp-open')
        self.wait_pending(page)
        # The waiting composition offers the same videos (#288) or the folder that holds them.
        page.wait_for_function("() => /Choose or drop the same videos, or press O and choose the folder/"
                               ".test(SimvltaneaStudio.snapshot().toast)")
        waiting = self.snapshot(page)
        self.assertEqual(waiting['ownComposition'], {'pending': True, 'clips': len(shown)})
        self.assertNotEqual(waiting['source'], 'local')
        self.assertIn(f"own={'.'.join(shown)}", page.evaluate('location.search'))
        self.compositions(page)
        self.assertTrue(page.is_disabled('#cmp-copy'))
        page.keyboard.press('Escape')
        again = self.choose_folder(page)
        # Every clip was found by the fingerprint remembered when it played, and confirmed by reading only it (a
        # remembered fingerprint is a hint, never a match: #267): no other clip was read to find it.
        self.assertEqual(again['ownComposition'], {'pending': False, 'clips': len(shown), 'found': len(shown),
                                                   'missing': 0, 'read': len(shown)})
        self.assertIn('“Evening study” opened with its', again['toast'])
        # The same roll as when it was saved: the folder is in place before the framing is drawn again (#267), so a
        # Studio that was playing built-in loops draws it as a library roll, as the saving Studio did.
        self.assertEqual((again['seed'], again['family'], again['style']), (record['seed'], family, style))
        self.assertEqual(self.playing(page, len(shown))['sha'], shown)
        self.assertNotIn('own=', page.evaluate('location.search'))

        # A clip removed from the folder: counted as missing, its panel left out, nothing in its place.
        partial = FOLDER / 'Partial'
        if partial.exists():
            shutil.rmtree(partial)
        shutil.copytree(FOLDER / 'Clips', partial)
        gone = by_sha[shown[1]].relative_to(FOLDER / 'Clips')
        (partial / gone).unlink()
        # Clocked, one ratio per panel: the panels left keep their own clocks (#267), not the clocks of the places
        # they move to.
        ratios = [str(k + 1) for k in range(len(shown))]
        page.goto(f"{link}&clock=sync&ratios={','.join(ratios)}")
        self.wait_pending(page)
        page.set_input_files('#lib-folder-input', str(partial))
        page.wait_for_function("() => SimvltaneaStudio.snapshot().source === 'local' && !SimvltaneaStudio.snapshot().busy",
                               timeout=90000)
        missing = self.snapshot(page)
        self.assertEqual({key: missing['ownComposition'][key] for key in ('pending', 'clips', 'found', 'missing')},
                         {'pending': False, 'clips': len(shown), 'found': len(shown) - 1, 'missing': 1})
        self.assertIn(f'1 of {len(shown)} clips are missing from “Partial”: its panel is left out, and no other clip '
                      'takes its place.', missing['toast'])
        kept = [sha for sha in shown if sha != shown[1]]
        self.assertEqual(self.playing(page, len(kept))['sha'], kept)
        kept_ratios = [ratio for at, ratio in enumerate(ratios) if at != 1]
        clocking = missing['clocking']
        self.assertEqual(clocking['record']['ratios'], kept_ratios)
        self.assertEqual([clock['rate'] for clock in clocking['clocks']], kept_ratios)
        self.assertEqual(parse_qs(urlparse(page.url).query)['ratios'], [','.join(kept_ratios)])
        # The partial composition can be saved and shared again, with the clocks it plays.
        self.compositions(page)
        shared = page.input_value('#cmp-link')
        self.assertEqual(parse_qs(urlparse(shared).query)['ratios'], [','.join(kept_ratios)])
        page.keyboard.press('Escape')
        self.assertEqual(self.allowed(page), [])

        # Another folder whose video at the same place has the same size and modification time but other bytes
        # shares that clip's id: its remembered fingerprint is not taken for it, so it is missing, not played.
        impostor = FOLDER / 'Impostor'
        if impostor.exists():
            shutil.rmtree(impostor)
        shutil.copytree(FOLDER / 'Clips', impostor)
        original = by_sha[shown[0]]
        twin = impostor / original.relative_to(FOLDER / 'Clips')
        data = bytearray(original.read_bytes())
        data[len(data) // 2] ^= 0xFF
        twin.write_bytes(bytes(data))
        stat = original.stat()
        os.utime(twin, ns=(stat.st_atime_ns, stat.st_mtime_ns))
        self.assertEqual(twin.stat().st_size, stat.st_size)
        page.goto(link)
        self.wait_pending(page)
        page.set_input_files('#lib-folder-input', str(impostor))
        page.wait_for_function("() => SimvltaneaStudio.snapshot().source === 'local' && !SimvltaneaStudio.snapshot().busy",
                               timeout=90000)
        fooled = self.snapshot(page)
        self.assertEqual({key: fooled['ownComposition'][key] for key in ('found', 'missing')},
                         {'found': len(shown) - 1, 'missing': 1})
        self.assertEqual(self.playing(page, len(shown) - 1)['sha'], shown[1:])

    def test_videos_dropped_after_a_folder_are_named_by_their_own_fingerprints(self):
        """The dropped videos play instead of the folder, so the composition names them, not the folder's clips."""
        page = self.open('?seconds=30&evolve=0')
        self.choose_folder(page)
        drops = [self.fixtures['loop-10.mp4'], self.fixtures['loop-11.mp4']]
        page.set_input_files('#files', [str(path) for path in drops])
        page.wait_for_function("() => SimvltaneaStudio.snapshot().source === 'own' && !SimvltaneaStudio.snapshot().busy",
                               timeout=60000)
        snap = self.settled(page)
        self.assertIsNotNone(snap['local'])
        self.compositions(page)
        self.assertEqual(page.text_content('#cmp-status'), '')
        self.assertEqual(page.eval_on_selector_all('#cmp-save, #cmp-copy, #cmp-download', 'items => items.map(i => i.disabled)'),
                         [False, False, False])
        digests = {path.name: hashlib.sha256(path.read_bytes()).hexdigest() for path in drops}
        own = parse_qs(urlparse(page.input_value('#cmp-link')).query)['own'][0].split('.')
        self.assertEqual(own, [digests[name] for name in snap['selection']])
        self.assertEqual(page.errors, [])

    def test_a_remembered_folder_reopens_a_composition_of_own_clips_by_itself(self):
        picker = ('window.showDirectoryPicker = async () => (await navigator.storage.getDirectory())'
                  ".getDirectoryHandle('Clips');")
        page = self.open('?seconds=30&evolve=0', init_script=picker)
        self.write_private_folder(page)
        self.open_library(page)
        page.click('#lib-folder')
        page.wait_for_function("() => SimvltaneaStudio.snapshot().source === 'local' && !SimvltaneaStudio.snapshot().busy",
                               timeout=90000)
        page.keyboard.press('Escape')
        shown = self.playing(page, self.snapshot(page)['panels'])['sha']
        self.compositions(page)
        link = page.input_value('#cmp-link')
        page.keyboard.press('Escape')
        self.assertEqual(parse_qs(urlparse(link).query)['own'], ['.'.join(shown)])
        page.goto(link)
        page.wait_for_function("() => window.SimvltaneaStudio && SimvltaneaStudio.snapshot().source === 'local' && "
                               "!SimvltaneaStudio.snapshot().busy && SimvltaneaStudio.snapshot().ownComposition && "
                               "!SimvltaneaStudio.snapshot().ownComposition.pending", timeout=90000)
        opened = self.snapshot(page)['ownComposition']
        self.assertEqual((opened['found'], opened['missing']), (len(shown), 0))
        self.assertEqual(self.playing(page, len(shown))['sha'], shown)

    def counts(self, page):
        """How many records the library's IndexedDB holds: [choice, facts]."""
        return page.evaluate('''() => new Promise(resolve => { const open = indexedDB.open('simvltanea-local-library');
          open.onsuccess = () => { const tx = open.result.transaction(['choice', 'facts']);
            const a = tx.objectStore('choice').count(), b = tx.objectStore('facts').count();
            tx.oncomplete = () => resolve([a.result, b.result]); }; })''')

    def write_private_folder(self, page):
        """Copy the clips into the origin-private file system and hand out its folder as the picker would."""
        files = [dict(path=path.relative_to(FOLDER / 'Clips').as_posix(), data=base64.b64encode(path.read_bytes()).decode())
                 for path in self.videos[:4]]
        page.evaluate('''async files => {
          const root = await navigator.storage.getDirectory();
          await root.removeEntry('Clips', {recursive: true}).catch(() => {});
          const folder = await root.getDirectoryHandle('Clips', {create: true});
          for (const f of files) {
            let dir = folder; const parts = f.path.split('/');
            for (const part of parts.slice(0, -1)) dir = await dir.getDirectoryHandle(part, {create: true});
            const writable = await (await dir.getFileHandle(parts.at(-1), {create: true})).createWritable();
            await writable.write(Uint8Array.from(atob(f.data), c => c.charCodeAt(0))); await writable.close();
          }
          await folder.getFileHandle('.DS_Store', {create: true});
        }''', files)

    def test_where_the_browser_keeps_folder_handles_the_library_reopens_next_visit(self):
        picker = ('window.showDirectoryPicker = async () => (await navigator.storage.getDirectory())'
                  ".getDirectoryHandle('Clips');")
        page = self.open('?seconds=30', init_script=picker)
        self.write_private_folder(page)
        self.open_library(page)
        self.assertIn('can reopen your choice next time', page.inner_text('#lib-memory'))
        page.click('#lib-folder')
        page.wait_for_function("() => SimvltaneaStudio.snapshot().source === 'local' && !SimvltaneaStudio.snapshot().busy",
                               timeout=90000)
        local = self.snapshot(page)['local']
        self.assertEqual((local['clips'], local['skipped']['hidden'], local['memory']), (4, 1, 'handles'))
        self.assertEqual(local['remembered'], {'kind': 'folder', 'name': 'Clips', 'count': 4, 'handles': True})
        page.keyboard.press('Escape')
        self.playing(page)

        # A plain visit reopens it by itself; nothing is read again to list it.
        page.goto(self.url)
        page.wait_for_function("() => window.SimvltaneaStudio && SimvltaneaStudio.snapshot().source === 'local' && "
                               "!SimvltaneaStudio.snapshot().busy", timeout=90000)
        local = self.snapshot(page)['local']
        self.assertEqual((local['clips'], local['reused'], local['read']), (4, 4, 0))
        self.playing(page)

        # An address that names a composition keeps it; Your library offers to reopen.
        page.goto(self.url + '?seed=5')
        page.wait_for_function("() => /press O to reopen it/.test(SimvltaneaStudio.snapshot().toast)")
        self.assertNotEqual(self.snapshot(page)['source'], 'local')
        self.open_library(page)
        self.assertIn('Remembered: “Clips” (4 clips). Reopen it', page.inner_text('#lib-remembered'))
        page.click('#lib-reopen')
        page.wait_for_function("() => SimvltaneaStudio.snapshot().source === 'local' && !SimvltaneaStudio.snapshot().busy",
                               timeout=90000)
        self.playing(page)

    def test_a_dropped_folder_becomes_the_library(self):
        page = self.open('?seconds=30', init_script=NO_HANDLES)
        files = [dict(path=path.relative_to(FOLDER).as_posix(), data=base64.b64encode(path.read_bytes()).decode())
                 for path in self.videos[:3]]
        page.evaluate('''files => {
          // A folder entry as DataTransfer.webkitGetAsEntry gives it, built from real files.
          const dir = (name, children) => ({name, isFile: false, isDirectory: true,
            createReader() { let done = false; return {readEntries(ok) { ok(done ? [] : children); done = true; }}; }});
          const file = (name, blob) => ({name, isFile: true, isDirectory: false, file(ok) { ok(blob); }});
          const tree = {};
          for (const f of files) {
            const parts = f.path.split('/'); let node = tree;
            for (const part of parts.slice(0, -1)) node = node[part] = node[part] || {};
            node[parts.at(-1)] = new File([Uint8Array.from(atob(f.data), c => c.charCodeAt(0))], parts.at(-1),
              {type: 'video/mp4', lastModified: 1700000000000});
          }
          const build = (name, node) => dir(name, Object.entries(node).map(([key, value]) =>
            value instanceof File ? file(key, value) : build(key, value)));
          const root = build('Clips', tree.Clips);
          const event = new DragEvent('drop', {bubbles: true, cancelable: true});
          Object.defineProperty(event, 'dataTransfer', {value: {items: [{kind: 'file', webkitGetAsEntry: () => root}], files: []}});
          document.querySelector('#stage').dispatchEvent(event);
        }''', files)
        page.wait_for_function("() => SimvltaneaStudio.snapshot().source === 'local' && !SimvltaneaStudio.snapshot().busy",
                               timeout=90000)
        local = self.snapshot(page)['local']
        self.assertEqual((local['name'], local['clips']), ('Clips', 3))
        self.assertEqual(local['paths'], sorted(path.relative_to(FOLDER / 'Clips').as_posix() for path in self.videos[:3]))
        self.playing(page)

    def test_chosen_files_play_and_a_folder_without_videos_is_explained(self):
        page = self.open('?seconds=30', init_script=NO_HANDLES)
        page.set_input_files('#lib-files-input', [str(path) for path in self.videos[:2]])
        page.wait_for_function("() => SimvltaneaStudio.snapshot().source === 'local' && !SimvltaneaStudio.snapshot().busy",
                               timeout=90000)
        local = self.snapshot(page)['local']
        self.assertEqual((local['name'], local['kind'], local['clips']), ('Chosen files', 'files', 2))
        self.assertEqual(local['paths'], sorted(path.name for path in self.videos[:2]))
        self.playing(page)
        page.set_input_files('#lib-files-input', [str(FOLDER / 'Clips' / 'notes.txt')])
        page.wait_for_function("() => /No videos found/.test(SimvltaneaStudio.snapshot().toast)")
        self.assertEqual(self.snapshot(page)['toast'], 'No videos found in “Chosen files”. 1 file is not a video.')
        self.assertEqual(self.snapshot(page)['local']['clips'], 2)

    def test_two_clips_with_the_same_bytes_read_at_once_never_both_play(self):
        twins = FOLDER / 'Twins'
        twins.mkdir(exist_ok=True)
        first, second = twins / 'first.mp4', twins / 'second.mp4'
        shutil.copyfile(self.videos[0], first)
        shutil.copyfile(self.videos[0], second)
        page = self.open('?seconds=30', init_script=NO_HANDLES)
        # Two panels, both read at the same time (the fetch queue runs two at once): the second to
        # finish must find the first as its twin, not pass the duplicate check alongside it.
        page.set_input_files('#lib-files-input', [str(first), str(second)])
        page.wait_for_function("() => SimvltaneaStudio.snapshot().source === 'local' && !SimvltaneaStudio.snapshot().busy",
                               timeout=90000)
        page.wait_for_function('() => SimvltaneaStudio.snapshot().library.broken === 1', timeout=45000)
        snap = self.playing(page)
        self.assertEqual(len(snap['sha']), len(set(snap['sha'])))
        self.assertEqual((self.snapshot(page)['local']['clips'], self.snapshot(page)['library']['broken']), (2, 1))

    def test_a_refused_folder_leaves_nothing_in_the_browser(self):
        page = self.open('?seconds=30', init_script=NO_HANDLES)
        self.open_library(page)
        page.set_input_files('#lib-folder-input', str(FOLDER / 'Short'))
        page.wait_for_function("() => /None of the 1 video/.test(SimvltaneaStudio.snapshot().toast)", timeout=90000)
        self.assertIn('blink.mp4: it lasts under 0.25 s', self.snapshot(page)['toast'])
        page.wait_for_function('() => !SimvltaneaStudio.snapshot().busy')
        self.assertEqual(self.counts(page), [0, 0])
        self.assertIsNone(self.snapshot(page)['local'])

    def test_forget_during_an_import_keeps_nothing_from_it(self):
        page = self.open('?seconds=30', init_script=NO_HANDLES)
        self.open_library(page)
        # A remembered choice first, so Forget is offered.
        page.set_input_files('#lib-files-input', [str(path) for path in self.videos[:2]])
        page.wait_for_function("() => SimvltaneaStudio.snapshot().local && !SimvltaneaStudio.snapshot().busy && "
                               "SimvltaneaStudio.snapshot().local.remembered", timeout=90000)
        self.assertEqual(self.counts(page)[0], 1)
        # A new folder is being read when Forget is pressed.
        page.set_input_files('#lib-folder-input', str(FOLDER / 'Clips'))
        page.wait_for_function('() => SimvltaneaStudio.snapshot().busy')
        page.click('#lib-forget')
        page.wait_for_function("() => SimvltaneaStudio.snapshot().source === 'local' && !SimvltaneaStudio.snapshot().busy",
                               timeout=90000)
        # The library plays, but nothing about it outlives the Forget.
        page.wait_for_timeout(500)
        self.assertEqual(self.counts(page), [0, 0])
        self.assertIsNone(self.snapshot(page)['local']['remembered'])
        self.playing(page)

    def test_a_public_composition_is_checked_against_the_public_library_while_a_folder_plays(self):
        public = 12
        served = NO_HANDLES + '''
          const original = window.fetch;
          window.fetch = (input, init) => String(input).endsWith('library/manifest.json') ?
            Promise.resolve(new Response(MANIFEST, {headers: {'content-type': 'application/json'}})) : original(input, init);
        '''.replace('MANIFEST', json.dumps(json.dumps(harness.fake_manifest(public))))
        page = self.open('?seconds=30', init_script=served)
        local = self.choose_folder(page)['local']['clips']
        self.assertGreater(public, local + 1)
        base = {'format': 'simvltanea.composition/1', 'name': 'Public', 'seed': 5, 'roll': 2}
        beyond = harness.ROOT / 'beyond-public.simvltanea.json'
        beyond.parent.mkdir(parents=True, exist_ok=True)
        beyond.write_text(json.dumps({**base, 'mix': f's3.0.1.{public}'}), encoding='utf-8')
        page.set_input_files('#cmp-file', str(beyond))
        page.wait_for_function("() => document.querySelector('#cmp-status').textContent !== ''")
        self.assertEqual(page.text_content('#cmp-status'), 'The composition names a loop that is not in this library.')
        valid = harness.ROOT / 'public-past-the-folder.simvltanea.json'
        valid.write_text(json.dumps({**base, 'mix': f's3.0.1.{local}'}), encoding='utf-8')
        # Opening navigates to the composition's address (the fake public clips may then fail there: not this test).
        wanted = f'mix=s3.0.1.{local}'
        with page.expect_navigation(url=lambda url: wanted in url, wait_until='commit', timeout=30000):
            page.set_input_files('#cmp-file', str(valid))

    def test_a_superseded_opening_does_not_delete_the_newer_remembered_choice(self):
        # The first choice's write to storage completes, but its opening hears of it only after a newer
        # choice has opened and been remembered: the stale opening must leave the newer record alone.
        hold = NO_HANDLES + '''
          window.releaseFirst = null; window.firstHeld = false;
          const gate = new Promise(resolve => { window.releaseFirst = resolve; });
          const put = IDBObjectStore.prototype.put;
          IDBObjectStore.prototype.put = function (value, key) {
            const request = put.call(this, value, key);
            if (this.name === 'choice' && value && value.name === 'Chosen files' && !window.firstHeld) {
              window.firstHeld = true;
              const tx = this.transaction;
              Object.defineProperty(tx, 'oncomplete', {configurable: true, set(handler) {
                tx.addEventListener('complete', event => gate.then(() => handler.call(tx, event)));
              }});
            }
            return request;
          };'''
        page = self.open('?seconds=30', init_script=hold)
        self.open_library(page)
        page.set_input_files('#lib-files-input', [str(path) for path in self.videos[:2]])
        page.wait_for_function('() => window.firstHeld', timeout=90000)
        page.set_input_files('#lib-folder-input', str(FOLDER / 'Clips'))
        page.wait_for_function("() => SimvltaneaStudio.snapshot().local && SimvltaneaStudio.snapshot().local.name === 'Clips' "
                               "&& SimvltaneaStudio.snapshot().local.remembered && "
                               "SimvltaneaStudio.snapshot().local.remembered.name === 'Clips'", timeout=90000)
        page.evaluate('releaseFirst()')
        page.wait_for_timeout(1000)
        stored = page.evaluate('''() => new Promise(resolve => { const open = indexedDB.open('simvltanea-local-library');
          open.onsuccess = () => { const tx = open.result.transaction('choice'), got = tx.objectStore('choice').get('last');
            tx.oncomplete = () => resolve(got.result ? got.result.name : null); }; })''')
        self.assertEqual(stored, 'Clips')
        self.assertEqual(self.snapshot(page)['local']['remembered']['name'], 'Clips')

    def test_the_newest_choice_wins_even_when_an_earlier_folder_is_slower_to_read(self):
        # Two private folders; the first one's listing is held until the second has opened.
        picker = '''
          window.releaseSlow = null;
          const held = new Promise(resolve => { window.releaseSlow = resolve; });
          let calls = 0;
          window.showDirectoryPicker = async () => {
            const root = await navigator.storage.getDirectory();
            const folder = await root.getDirectoryHandle(calls++ === 0 ? 'Slow' : 'Clips');
            if (folder.name !== 'Slow') return folder;
            return {kind: 'directory', name: 'Slow', async *entries() { await held; yield* folder.entries(); }};
          };'''
        page = self.open('?seconds=30', init_script=picker)
        self.write_private_folder(page)
        page.evaluate('''async () => { const root = await navigator.storage.getDirectory();
          const clips = await root.getDirectoryHandle('Clips'), slow = await root.getDirectoryHandle('Slow', {create: true});
          for await (const [name, handle] of clips.entries()) {
            if (handle.kind !== 'file' || name.startsWith('.')) continue;
            const writable = await (await slow.getFileHandle('slow-' + name, {create: true})).createWritable();
            await writable.write(await (await handle.getFile()).arrayBuffer()); await writable.close();
          } }''')
        self.open_library(page)
        page.click('#lib-folder')
        page.wait_for_function("() => /Reading “Slow”/.test(document.querySelector('#lib-status').textContent)")
        page.click('#lib-folder')
        page.wait_for_function("() => SimvltaneaStudio.snapshot().source === 'local' && !SimvltaneaStudio.snapshot().busy",
                               timeout=90000)
        self.assertEqual(self.snapshot(page)['local']['name'], 'Clips')
        # The slow listing completes last and is discarded.
        page.evaluate('releaseSlow()')
        page.wait_for_timeout(1500)
        snap = self.snapshot(page)
        self.assertEqual((snap['local']['name'], snap['busy']), ('Clips', False))
        self.assertFalse(any(path.startswith('slow-') for path in snap['local']['paths']))

    def test_a_folder_chosen_while_the_page_starts_is_not_replaced_by_the_public_library(self):
        # The public manifest is held back until the folder has been read: the page's own start finishes first.
        hold = NO_HANDLES + '''
          window.releaseManifest = null;
          const gate = new Promise(resolve => { window.releaseManifest = resolve; });
          const original = window.fetch;
          window.fetch = (input, init) => String(input).endsWith('library/manifest.json') ?
            gate.then(() => new Response(MANIFEST, {headers: {'content-type': 'application/json'}})) : original(input, init);
        '''.replace('MANIFEST', json.dumps(json.dumps(harness.fake_manifest(12))))
        context = self.browser.new_context(viewport={'width': 1280, 'height': 720})
        self.addCleanup(context.close)
        page = context.new_page()
        page.add_init_script(harness.silent_init_script() + '\n' + hold)
        page.goto(self.url + '?seconds=30')
        page.wait_for_function('() => window.SimvltaneaStudio && window.releaseManifest')
        self.assertIsNone(page.evaluate('SimvltaneaStudio.snapshot().seed'))
        page.evaluate("document.querySelector('#library').showModal()")
        page.set_input_files('#lib-folder-input', str(FOLDER / 'Clips'))
        page.wait_for_function("() => SimvltaneaStudio.snapshot().busy")
        page.wait_for_timeout(3000)
        self.assertIsNone(page.evaluate('SimvltaneaStudio.snapshot().local'))
        page.evaluate('releaseManifest()')
        page.wait_for_function("() => SimvltaneaStudio.snapshot().source === 'local' && !SimvltaneaStudio.snapshot().busy",
                               timeout=90000)
        page.wait_for_timeout(1000)
        snap = page.evaluate('SimvltaneaStudio.snapshot()')
        self.assertEqual((snap['source'], snap['local']['clips']), ('local', 6))
        ids = {clip['id'] for clip in json.loads(snap['local']['manifest'])['clips']}
        self.assertTrue(set(snap['selection']) <= ids, snap['selection'])


if __name__ == '__main__':
    unittest.main()
