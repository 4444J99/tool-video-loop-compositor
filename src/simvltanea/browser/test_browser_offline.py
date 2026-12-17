"""Home-screen install and offline files: manifest validity, icons, and a worker bound to its build."""
from __future__ import annotations

import hashlib
import json
import re
import shutil
import tempfile
import unittest
import zlib
from pathlib import Path
from unittest import mock

from simvltanea import subprocess_retry as retry
from simvltanea.browser.browser_offline import (
    APPLE_ICON, CACHE_PREFIX, CLIP_CACHE, CLIP_CACHE_MAX_BYTES, CLIP_CACHE_MAX_CLIPS, ICONS, MANIFEST_FILE,
    OFFLINE_FILES, REGISTER_FILE, THEME_COLOR, WORKER_FILE, WORKER_SOURCE, build_cache_name, cache_name, check_offline_site,
    check_web_manifest, icon_png, offline_files, png_size, precache_digests, read_worker_build,
)
from simvltanea.browser.browser_studio import STUDIO_FILES, STYLE, stage_studio, studio_files

HERE = Path(__file__).resolve().parent


def png_chunks(data: bytes) -> list[bytes]:
    chunks, offset = [], 8
    while offset < len(data):
        length = int.from_bytes(data[offset:offset + 4], 'big')
        kind, body = data[offset + 4:offset + 8], data[offset + 8:offset + 8 + length]
        crc = int.from_bytes(data[offset + 8 + length:offset + 12 + length], 'big')
        assert zlib.crc32(kind + body) == crc, kind
        chunks.append(kind)
        offset += 12 + length
    return chunks


class OfflineFilesTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='studio-offline-files-')
        self.addCleanup(self.temp.cleanup)
        self.site = Path(self.temp.name) / 'site'
        stage_studio(self.site)

    def test_staged_studio_carries_every_offline_file_and_passes_its_own_check(self):
        self.assertTrue(set(OFFLINE_FILES) <= set(STUDIO_FILES))
        self.assertEqual(check_offline_site(self.site), [])

    def test_manifest_has_required_fields_and_icons_of_their_stated_size(self):
        document = json.loads((self.site / MANIFEST_FILE).read_text(encoding='utf-8'))
        for key in ('name', 'short_name', 'start_url', 'scope', 'display', 'background_color', 'theme_color', 'icons'):
            self.assertIn(key, document)
        self.assertEqual(document['display'], 'standalone')
        self.assertEqual((document['start_url'], document['scope']), ('./', './'))
        self.assertEqual(document['theme_color'], THEME_COLOR)
        for icon in document['icons']:
            width, height = map(int, icon['sizes'].split('x'))
            self.assertEqual(png_size((self.site / icon['src']).read_bytes()), (width, height))
            self.assertEqual(icon['type'], 'image/png')
        self.assertEqual({icon['sizes'] for icon in document['icons']}, {'192x192', '512x512'})
        self.assertIn('maskable', {icon['purpose'] for icon in document['icons']})
        self.assertEqual(check_web_manifest(self.site), [])

    def test_manifest_check_refuses_missing_fields_and_wrong_icon_sizes(self):
        path = self.site / MANIFEST_FILE
        document = json.loads(path.read_text(encoding='utf-8'))
        path.write_text(json.dumps({**document, 'display': 'browser', 'name': ''}), encoding='utf-8')
        problems = check_web_manifest(self.site)
        self.assertIn(f'{MANIFEST_FILE} needs name', problems)
        self.assertIn(f'{MANIFEST_FILE} display must be standalone', problems)
        icons = [{**icon, 'sizes': '256x256'} if icon['src'] == 'icon-192.png' else icon for icon in document['icons']]
        path.write_text(json.dumps({**document, 'icons': icons}), encoding='utf-8')
        problems = check_web_manifest(self.site)
        self.assertIn(f'{MANIFEST_FILE} icon icon-192.png is 192x192, not 256x256', problems)
        self.assertIn(f'{MANIFEST_FILE} needs a 192x192 icon', problems)
        (self.site / 'icon-512.png').unlink()
        self.assertIn(f'{MANIFEST_FILE} icon icon-512.png is missing or not a PNG', check_web_manifest(self.site))

    def test_icons_are_plain_pngs_of_the_studio_background_drawn_here(self):
        for name, size in ICONS.items():
            data = (self.site / name).read_bytes()
            self.assertEqual(data, icon_png(size))
            self.assertEqual(png_size(data), (size, size))
            # No text, EXIF or time chunks: only the image itself.
            self.assertEqual(png_chunks(data), [b'IHDR', b'IDAT', b'IEND'])
            pixels = zlib.decompress(data[png_chunks_offset(data):])
            self.assertEqual(pixels[1:4], bytes.fromhex(THEME_COLOR[1:]))
        self.assertEqual(ICONS[APPLE_ICON], 180)
        with self.assertRaises(ValueError):
            icon_png(8)

    def test_theme_colour_is_the_studio_background(self):
        self.assertIn(f'--bg:{THEME_COLOR}', STYLE)

    def test_staging_is_deterministic(self):
        self.assertEqual(studio_files(), studio_files())

    def test_worker_names_a_cache_derived_from_every_other_studio_file(self):
        files = studio_files()
        build = read_worker_build(files[WORKER_FILE].decode())
        self.assertEqual(set(build['files']), set(STUDIO_FILES) - {WORKER_FILE})
        self.assertEqual(build['files'], precache_digests(files))
        # The name is the precached files' digests and the worker's own source (the worker is not precached).
        self.assertEqual(build['cache'], build_cache_name(build['files']))
        self.assertEqual(build['cache'], cache_name({**build['files'],
                                                     '\0worker': hashlib.sha256(WORKER_SOURCE.read_bytes()).hexdigest()}))
        self.assertRegex(build['cache'], '^' + re.escape(CACHE_PREFIX) + '[0-9a-f]{16}$')
        self.assertEqual((build['clipCache'], build['maxClips'], build['maxBytes']),
                         (CLIP_CACHE, CLIP_CACHE_MAX_CLIPS, CLIP_CACHE_MAX_BYTES))
        # Any changed Studio file names a different cache.
        base = {name: body for name, body in files.items() if name not in OFFLINE_FILES}
        changed = {**base, 'layouts.json': base['layouts.json'] + b' '}
        rebuilt = read_worker_build(offline_files(changed)[WORKER_FILE].decode())
        self.assertNotEqual(rebuilt['cache'], build['cache'])
        self.assertEqual(offline_files(base)[WORKER_FILE], files[WORKER_FILE])

    def test_a_change_to_the_worker_alone_names_a_different_cache(self):
        """A worker-only deploy must install into a cache of its own: a failed install then deletes only its
        own cache, never the one the active worker serves (#272)."""
        files = studio_files()
        base = {name: body for name, body in files.items() if name not in OFFLINE_FILES}
        before = read_worker_build(offline_files(base)[WORKER_FILE].decode())
        edited = Path(self.temp.name) / 'browser.offline.js'
        edited.write_bytes(WORKER_SOURCE.read_bytes() + b'\n// a worker-only change\n')
        with mock.patch('simvltanea.browser.browser_offline.WORKER_SOURCE', edited):
            after = read_worker_build(offline_files(base)[WORKER_FILE].decode())
        self.assertEqual(after['files'], before['files'], 'no precached file changed')
        self.assertNotEqual(after['cache'], before['cache'])
        self.assertRegex(after['cache'], '^' + re.escape(CACHE_PREFIX) + '[0-9a-f]{16}$')

    def test_check_refuses_a_worker_whose_cache_name_or_digest_does_not_match(self):
        worker = self.site / WORKER_FILE
        source = worker.read_text(encoding='utf-8')
        name = read_worker_build(source)['cache']
        worker.write_text(source.replace(name, CACHE_PREFIX + '0' * 16), encoding='utf-8')
        problems = check_offline_site(self.site)
        self.assertEqual(len(problems), 1)
        self.assertIn('does not match the build content', problems[0])
        worker.write_text(source, encoding='utf-8')
        (self.site / 'studio.js').write_bytes((self.site / 'studio.js').read_bytes() + b'\n')
        self.assertIn(f'{WORKER_FILE} lists a digest for studio.js that does not match its content',
                      check_offline_site(self.site))
        (self.site / 'studio.js').unlink()
        self.assertIn(f'{WORKER_FILE} precaches studio.js, which is not a file of this build',
                      check_offline_site(self.site))
        worker.unlink()
        self.assertEqual(check_offline_site(self.site), [f'{WORKER_FILE} is missing'])

    def test_installable_pages_link_the_manifest_ios_tags_and_registration(self):
        for page in ('index.html', 'iterations.html', 'process.html', 'watch.html'):
            html = (self.site / page).read_text(encoding='utf-8')
            self.assertIn(f'<link rel="manifest" href="{MANIFEST_FILE}">', html, page)
            self.assertIn(f'<link rel="apple-touch-icon" href="{APPLE_ICON}">', html, page)
            self.assertIn('<meta name="apple-mobile-web-app-capable" content="yes">', html, page)
            self.assertIn('<meta name="apple-mobile-web-app-title" content="SIMVLTANEA">', html, page)
            self.assertIn(f'<meta name="theme-color" content="{THEME_COLOR}">', html, page)
            self.assertIn(f'<script src="{REGISTER_FILE}" defer></script>', html, page)
            self.assertIn("manifest-src 'self'", html, page)
        register = (self.site / REGISTER_FILE).read_text(encoding='utf-8')
        self.assertIn("register('sw.js', {scope: './', updateViaCache: 'none'})", register)

    def test_worker_template_and_studio_agree_on_the_clip_cache(self):
        source = WORKER_SOURCE.read_text(encoding='utf-8')
        self.assertEqual(source.count('__SIMVLTANEA_BUILD__'), 1)
        studio = (HERE / 'browser.studio.js').read_text(encoding='utf-8')
        self.assertIn(f"const OFFLINE_CLIP_CACHE = '{CLIP_CACHE}';", studio)
        # Clips are only kept on the page's note that one played; the worker never lists the library.
        self.assertIn("'simvltanea:clip-played'", source)
        self.assertIn("'simvltanea:clip-played'", studio)
        self.assertNotIn('manifest.json\').then', source)


    def test_worker_serves_a_redirected_page_offline_under_its_final_address(self):
        """A host that redirects watch.html to /watch: the worker keeps both, so reloading /watch offline works."""
        if shutil.which('node') is None:
            self.skipTest('node is not installed')
        script = r"""
const fs = require('fs'), assert = require('assert'), crypto = require('crypto');
const source = fs.readFileSync(process.argv[1], 'utf8');
const BASE = 'https://studio.example/app/';
const site = process.argv[2];
const stores = new Map(), listeners = {};
const key = request => (typeof request === 'string' ? request : request.url);
const openCache = name => {
  if (!stores.has(name)) stores.set(name, new Map());
  const store = stores.get(name);
  return {put: async (request, response) => { store.set(key(request), response); },
    match: async request => store.get(key(request)), keys: async () => [...store.keys()].map(url => ({url})),
    delete: async request => store.delete(key(request))};
};
const caches = {open: async name => openCache(name), keys: async () => [...stores.keys()],
  delete: async name => stores.delete(name),
  match: async (request, options) => (stores.get(options.cacheName) || new Map()).get(key(request))};
let online = true;
const fetch = async request => {
  if (!online) throw new TypeError('offline');
  const url = new URL(key(request));
  const name = url.pathname.slice('/app/'.length) || 'index.html';
  // This host serves watch.html from /watch.
  const served = name === 'watch.html' ? 'watch' : name;
  const bytes = fs.readFileSync(require('path').join(site, name === 'watch' ? 'watch.html' : name));
  const response = new Response(bytes, {headers: {'content-type': 'text/html'}});
  Object.defineProperty(response, 'url', {value: BASE + served});
  return response;
};
const self = {location: {href: BASE + 'sw.js'}, skipWaiting: () => {},
  addEventListener: (type, fn) => { listeners[type] = fn; }};
Function('self', 'caches', 'fetch', 'crypto', source)(self, caches, fetch, crypto.webcrypto);
(async () => {
  let installed;
  listeners.install({waitUntil: promise => { installed = promise; }});
  await installed;
  online = false;
  for (const path of ['watch', 'watch.html']) {
    let answer;
    listeners.fetch({request: {method: 'GET', url: BASE + path, headers: new Map()}, respondWith: promise => { answer = promise; }});
    assert.ok(answer, path + ' is answered by the worker');
    const body = Buffer.from(await (await answer).arrayBuffer());
    assert.ok(body.equals(fs.readFileSync(require('path').join(site, 'watch.html'))), path + ' is the cached page');
  }
  console.log('ok');
})().catch(error => { console.error(error); process.exit(1); });
"""
        completed = retry.run(['node', '-e', script, str(self.site / WORKER_FILE), str(self.site)],
                                   capture_output=True, text=True, timeout=120)
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertEqual(completed.stdout.strip(), 'ok')

    def test_an_old_worker_answers_offline_while_the_next_build_installs_and_the_old_cache_goes_on_activation(self):
        """The handoff between two builds (#827): while the second worker is still installing, the first one
        answers an offline fetch from its own cache; once the second activates, the first build's cache is gone
        and an offline fetch is answered by the second build. browser.offline.js deletes old caches on activate only."""
        if shutil.which('node') is None:
            self.skipTest('node is not installed')
        second_files = {name: body for name, body in studio_files().items() if name not in OFFLINE_FILES}
        second_files['watch.html'] = second_files['watch.html'].replace(b'</body>', b'<!-- second build -->\n</body>')
        second = Path(self.temp.name) / 'second'
        second.mkdir()
        for name, body in {**second_files, **offline_files(second_files)}.items():
            target = second / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(body)
        script = r"""
const fs = require('fs'), assert = require('assert'), crypto = require('crypto'), path = require('path');
const [oldSite, newSite] = process.argv.slice(1);
const BASE = 'https://studio.example/app/';
const stores = new Map();
const key = request => (typeof request === 'string' ? request : request.url);
const openCache = name => {
  if (!stores.has(name)) stores.set(name, new Map());
  const store = stores.get(name);
  return {put: async (request, response) => { store.set(key(request), response); },
    match: async request => store.get(key(request)), keys: async () => [...store.keys()].map(url => ({url})),
    delete: async request => store.delete(key(request))};
};
const caches = {open: async name => openCache(name), keys: async () => [...stores.keys()],
  delete: async name => stores.delete(name),
  match: async (request, options) => (stores.get(options.cacheName) || new Map()).get(key(request))};
// One worker: its own listeners and its own network, sharing the browser's cache storage.
function worker(site, network) {
  const listeners = {};
  const self = {location: {href: BASE + 'sw.js'}, skipWaiting: () => {}, addEventListener: (type, fn) => { listeners[type] = fn; }};
  const fetch = async request => {
    await network.ready();
    const name = new URL(key(request)).pathname.slice('/app/'.length) || 'index.html';
    const response = new Response(fs.readFileSync(path.join(site, name)), {headers: {'content-type': 'text/html'}});
    Object.defineProperty(response, 'url', {value: BASE + name});
    return response;
  };
  Function('self', 'caches', 'fetch', 'crypto', fs.readFileSync(path.join(site, 'sw.js'), 'utf8'))(self, caches, fetch, crypto.webcrypto);
  const run = async type => { let done; listeners[type]({waitUntil: promise => { done = promise; }}); await done; };
  const answer = url => {
    let reply;
    listeners.fetch({request: {method: 'GET', url: BASE + url, headers: new Map()}, respondWith: promise => { reply = promise; }});
    assert.ok(reply, url + ' is answered by the worker');
    return reply.then(async response => Buffer.from(await response.arrayBuffer()).toString('utf8'));
  };
  return {install: () => run('install'), activate: () => run('activate'), answer};
}
const network = {ready: async () => {}};
let release;
const gate = new Promise(resolve => { release = resolve; });
const held = {ready: () => gate};
const offline = {ready: async () => { throw new TypeError('offline'); }};
const names = () => [...stores.keys()].sort();
(async () => {
  const first = worker(oldSite, network);
  await first.install();
  await first.activate();
  const firstCache = names();
  assert.strictEqual(firstCache.length, 1);
  const firstPage = fs.readFileSync(path.join(oldSite, 'watch.html'), 'utf8');
  const secondPage = fs.readFileSync(path.join(newSite, 'watch.html'), 'utf8');
  assert.notStrictEqual(firstPage, secondPage);

  // The second worker is installing: its files are still on the way. The first worker is the one that answers,
  // and the network it would fall back to is down.
  const next = worker(newSite, held);
  const installing = next.install();
  await new Promise(resolve => setTimeout(resolve, 50));
  network.ready = offline.ready;
  assert.strictEqual(await first.answer('watch.html'), firstPage, 'offline during the install: the old build answers');
  assert.ok(names().includes(firstCache[0]), 'the old cache survives the install');
  release();
  await installing;
  assert.strictEqual(names().length, 2, 'both builds are cached once the second has installed');
  assert.ok(names().includes(firstCache[0]), 'the old cache is still there before activation');

  await next.activate();
  held.ready = offline.ready;
  assert.deepStrictEqual(names().filter(name => firstCache.includes(name)), [], 'the old cache is deleted on activation');
  assert.strictEqual(names().length, 1);
  assert.strictEqual(await next.answer('watch.html'), secondPage, 'offline after activation: the new build answers');
  console.log('ok');
})().catch(error => { console.error(error); process.exit(1); });
"""
        completed = retry.run(['node', '-e', script, str(self.site), str(second)],
                              capture_output=True, text=True, timeout=120)
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertEqual(completed.stdout.strip(), 'ok')

def png_chunks_offset(data: bytes) -> int:
    """Byte offset of the first IDAT chunk's payload."""
    return data.index(b'IDAT') + 4


if __name__ == '__main__':
    unittest.main()
