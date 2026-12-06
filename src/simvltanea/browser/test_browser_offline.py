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

    def test_worker_keeps_a_played_clip_trace_and_drops_it_with_the_clip(self):
        source = WORKER_SOURCE.read_text(encoding='utf-8')
        for needle in ("const TRACE_INDEX = 'library/flash-traces.json';", 'async function keepTrace(sha)', 'TRACE_BYTES_HEADER',
                       "event.respondWith(libraryManifest(request, TRACE_INDEX))", 'event.respondWith(trace(request, name))',
                       'await library.delete(urlFor(`library/flash-traces/${shas[index]}.v1.svft`))'):
            self.assertIn(needle, source)

    def test_worker_serves_a_kept_trace_only_when_the_network_cannot(self):
        source = WORKER_SOURCE.read_text(encoding='utf-8')
        body = source[source.index('async function trace('):source.index('// Keeps the trace index')]
        self.assertLess(body.index('await fetch(request)'), body.index('return kept'))
        # A regenerated trace is stored in turn with eviction, only while a kept clip names it, then recounted.
        self.assertIn('serial(() => replaceTrace(library, key, sha, body))', body)
        replace = source[source.index('async function replaceTrace'):source.index('async function recountTrace')]
        self.assertIn('if (!named) return;', replace)
        self.assertLess(replace.index('if (!named) return;'), replace.index('library.put(key'))
        self.assertIn('recountTrace(sha, body.size)', replace)
        recount = source[source.index('async function recountTrace'):source.index('// Keeps the trace index')]
        for needle in ('clipSha(cache, key) !== sha', 'headers.set(TRACE_BYTES_HEADER, String(bytes))', 'await evict(cache)'):
            self.assertIn(needle, recount)
        keep = source[source.index('async function keepAccounted'):source.index('self.addEventListener(\'message\'')]
        self.assertIn('library.delete(urlFor(`library/flash-traces/${sha}.v1.svft`))', keep)

    def test_worker_keeps_a_trace_shared_by_clips_with_identical_bytes(self):
        source = WORKER_SOURCE.read_text(encoding='utf-8')
        evict = source[source.index('async function evict'):source.index('async function touchClip')]
        self.assertIn('!shas.some((other, at) => at > index && other === shas[index])', evict)

    def test_worker_backfills_a_clip_digest_and_evicts_after_adding_a_trace_to_a_kept_clip(self):
        source = WORKER_SOURCE.read_text(encoding='utf-8')
        kept = source[source.index('async function keepPlayedClip'):source.index("self.addEventListener('message'")]
        head = kept[:kept.index('const response = await fetch')]
        self.assertIn('crypto.subtle.digest', head)
        self.assertIn('headers.set(CLIP_SHA_HEADER, sha)', head)
        self.assertNotIn('kept.clone()', head)
        self.assertIn('const stored = await cache.match(key)', head)
        self.assertIn('await evict(cache)', head)

    def test_studio_keeps_traces_of_videos_on_show_when_the_decoded_budget_is_exceeded(self):
        source = (WORKER_SOURCE.parent / 'browser.studio.js').read_text(encoding='utf-8')
        self.assertIn('activeMs', source)
        self.assertIn('now - (flashTraces.used.get(oldest) ?? -Infinity) < flashTraces.activeMs) continue', source)
        self.assertIn('flashTraces.used.set(sha256, performance.now())', source)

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

def png_chunks_offset(data: bytes) -> int:
    """Byte offset of the first IDAT chunk's payload."""
    return data.index(b'IDAT') + 4


if __name__ == '__main__':
    unittest.main()
