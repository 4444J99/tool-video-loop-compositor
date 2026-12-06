'use strict';
/* SIMVLTANEA offline worker (sw.js), staged by simvltanea.browser.browser_offline.
 *
 * The Studio's own files are kept under one cache whose name is derived from their
 * content: BUILD.files maps every file to its SHA-256 and BUILD.cache is a digest of
 * that list. A file whose fetched bytes differ from its listed digest fails the
 * install, so a half-deployed build is never cached. On activation every older
 * Studio cache is deleted.
 *
 * Online, Studio files come from the network first, so a new deployment is served
 * at once; the cache is the fallback only when the network fails. The library
 * manifest is network first too, with its last good copy kept for offline use.
 * Library clips are cached only after the page reports that one has played
 * ('simvltanea:clip-played'), at most BUILD.maxClips clips and BUILD.maxBytes bytes,
 * least recently used first out. Clips are never prefetched here. A kept clip keeps its flash trace
 * (library/flash-traces/<clip sha256>.v1.svft) and the trace index with it, so offline playback is measured
 * as it was online; a trace goes out of the cache with its clip.
 */
const BUILD = __SIMVLTANEA_BUILD__;
const BASE = new URL('./', self.location.href);
const CLIP_PATH = /^library\/clips\/[0-9a-f]{12}\.mp4$/;
const LIBRARY_MANIFEST = 'library/manifest.json';
const TRACE_INDEX = 'library/flash-traces.json';
const TRACE_PATH = /^library\/flash-traces\/[0-9a-f]{64}\.v1\.svft$/;
const CLIP_SHA_HEADER = 'x-simvltanea-clip-sha';
const TRACE_BYTES_HEADER = 'x-simvltanea-trace-bytes';  // a clip's trace counts toward the same byte budget
const SIZE_HEADER = 'x-simvltanea-bytes';

const urlFor = name => new URL(name, BASE).href;
const hex = buffer => [...new Uint8Array(buffer)].map(byte => byte.toString(16).padStart(2, '0')).join('');

// Cache writes run one at a time, so the clip budget is never counted twice.
let queue = Promise.resolve();
function serial(task) {
  const run = queue.then(task, task);
  queue = run.catch(() => {});
  return run;
}

async function precache() {
  const cache = await caches.open(BUILD.cache);
  await Promise.all(Object.entries(BUILD.files).map(async ([name, digest]) => {
    const response = await fetch(new Request(urlFor(name), {cache: 'reload', redirect: 'follow'}));
    const finalUrl = new URL(response.url);
    if (finalUrl.origin !== BASE.origin) throw new Error(`${name}: redirected off site`);
    if (!response.ok) throw new Error(`${name}: HTTP ${response.status}`);
    const bytes = await response.arrayBuffer();
    if (hex(await crypto.subtle.digest('SHA-256', bytes)) !== digest) throw new Error(`${name}: not this build`);
    const headers = {'content-type': response.headers.get('content-type') || 'application/octet-stream'};
    await cache.put(urlFor(name), new Response(bytes, {headers}));
    const finalName = siteName(finalUrl);
    if (finalName && finalName !== name) await cache.put(urlFor(finalName), new Response(bytes, {headers}));
  }));
}

self.addEventListener('install', event => {
  // A failed install leaves no partial cache under this build's name.
  event.waitUntil(precache().catch(async error => { await caches.delete(BUILD.cache); throw error; })
    .then(() => self.skipWaiting()));
});

self.addEventListener('activate', event => {
  event.waitUntil(caches.keys().then(names => Promise.all(names
    .filter(name => name.startsWith(BUILD.prefix) && name !== BUILD.cache)
    .map(name => caches.delete(name)))));
});

function siteName(url) {
  if (url.origin !== BASE.origin || !url.pathname.startsWith(BASE.pathname)) return null;
  const name = url.pathname.slice(BASE.pathname.length);
  return name === '' ? 'index.html' : name;
}

async function studioFile(request, name) {
  try {
    return await fetch(request);
  } catch (error) {
    const kept = await caches.match(urlFor(name), {cacheName: BUILD.cache});
    if (kept) return kept;
    throw error;
  }
}

async function libraryManifest(request, name = LIBRARY_MANIFEST) {
  const cache = await caches.open(BUILD.libraryCache);
  try {
    const response = await fetch(request);
    if (response.ok) await cache.put(urlFor(name), response.clone());
    return response;
  } catch (error) {
    const kept = await cache.match(urlFor(name));
    if (kept) return kept;
    throw error;
  }
}

async function clipBytes(cache, key) {
  const response = await cache.match(key);
  return response ? (Number(response.headers.get(SIZE_HEADER)) || 0) + (Number(response.headers.get(TRACE_BYTES_HEADER)) || 0) : 0;
}

async function clipSha(cache, key) {
  const response = await cache.match(key);
  const sha = response ? response.headers.get(CLIP_SHA_HEADER) : null;
  return sha && /^[0-9a-f]{64}$/.test(sha) ? sha : null;
}

// A trace is kept only for a kept clip. Online the network answers (and refreshes the kept copy), so a trace
// regenerated under the same name is never replaced by stale bytes the index no longer lists; offline the kept
// copy answers.
async function trace(request, name) {
  const library = await caches.open(BUILD.libraryCache), key = urlFor(name);
  const kept = await library.match(key);
  if (!kept) return fetch(request);
  try {
    const response = await fetch(request);
    if (response.ok) {
      const body = await response.clone().blob();
      const sha = (/flash-traces\/([0-9a-f]{64})\.v1\.svft$/.exec(name) || [])[1];
      // Replacing the kept trace runs in turn with eviction, and only while a kept clip still names it: a clip
      // evicted meanwhile has taken its trace with it, which must not come back uncounted.
      if (sha && body.size) serial(() => replaceTrace(library, key, sha, body)).catch(() => {});
    }
    return response;
  } catch (error) {
    return kept;
  }
}

// A trace regenerated under the same name may differ in size: every clip that names it counts the new size.
async function replaceTrace(library, key, sha, body) {
  const cache = await caches.open(BUILD.clipCache);
  let named = false;
  for (const clipKey of await cache.keys()) if (await clipSha(cache, clipKey) === sha) named = true;
  if (!named) return;
  await library.put(key, new Response(body, {headers: {'content-type': 'application/octet-stream'}}));
  await recountTrace(sha, body.size);
}

async function recountTrace(sha, bytes) {
  const cache = await caches.open(BUILD.clipCache);
  for (const key of await cache.keys()) {
    if (await clipSha(cache, key) !== sha) continue;
    const kept = await cache.match(key);
    if (Number(kept.headers.get(TRACE_BYTES_HEADER)) === bytes) continue;
    const headers = new Headers(kept.headers);
    headers.set(TRACE_BYTES_HEADER, String(bytes));
    await cache.put(key, new Response(await kept.blob(), {headers}));
  }
  await evict(cache);
}

// Keeps the trace index and the clip's trace; returns the trace's bytes (0 when there is none).
async function keepTrace(sha) {
  const library = await caches.open(BUILD.libraryCache);
  const index = await fetch(urlFor(TRACE_INDEX), {redirect: 'error'});
  if (index.ok) await library.put(urlFor(TRACE_INDEX), index);
  const name = `library/flash-traces/${sha}.v1.svft`;
  const response = await fetch(urlFor(name), {redirect: 'error'});
  if (!response.ok) return 0;
  const body = await response.blob();
  if (!body.size || body.size > BUILD.maxBytes) return 0;
  await library.put(urlFor(name), new Response(body, {headers: {'content-type': 'application/octet-stream'}}));
  return body.size;
}

// Records a kept trace's bytes on its clip's entry, so eviction counts clip and trace together.
async function noteTrace(cache, key, bytes) {
  const kept = await cache.match(key);
  if (!kept || !bytes) return;
  const headers = new Headers(kept.headers);
  headers.set(TRACE_BYTES_HEADER, String(bytes));
  await cache.put(key, new Response(await kept.blob(), {headers}));
}

// Cache keys keep insertion order and a put moves its key to the end: the first key is the least recently used.
async function evict(cache) {
  const keys = await cache.keys();
  const sizes = await Promise.all(keys.map(key => clipBytes(cache, key)));
  const shas = await Promise.all(keys.map(key => clipSha(cache, key)));
  const library = await caches.open(BUILD.libraryCache);
  let total = sizes.reduce((sum, size) => sum + size, 0), count = keys.length;
  for (let index = 0; index < keys.length && (total > BUILD.maxBytes || count > BUILD.maxClips); index++) {
    await cache.delete(keys[index]);
    // Clips with identical bytes share one trace: it goes only with the last clip that names it.
    if (shas[index] && !shas.some((other, at) => at > index && other === shas[index])) {
      await library.delete(urlFor(`library/flash-traces/${shas[index]}.v1.svft`));
    }
    total -= sizes[index];
    count -= 1;
  }
}

async function touchClip(key) {
  const cache = await caches.open(BUILD.clipCache);
  const kept = await cache.match(key);
  if (kept) await cache.put(key, kept);
}

async function clip(request, name) {
  const key = urlFor(name);
  const kept = await caches.match(key, {cacheName: BUILD.clipCache});
  if (!kept) return fetch(request);
  serial(() => touchClip(key)).catch(() => {});
  return kept;
}

// A page loaded before this worker was active fetched the manifest past it: keep a copy with the first clip.
async function keepLibraryManifest() {
  const cache = await caches.open(BUILD.libraryCache), key = urlFor(LIBRARY_MANIFEST);
  if (await cache.match(key)) return;
  const response = await fetch(key, {redirect: 'error'});
  if (response.ok) await cache.put(key, response);
}

async function keepPlayedClip(name) {
  await keepLibraryManifest();
  const key = urlFor(name), cache = await caches.open(BUILD.clipCache);
  const kept = await cache.match(key);
  if (kept) {
    await cache.put(key, kept);  // consumes `kept`; everything below reads a fresh response from the cache
    let sha = await clipSha(cache, key);
    if (!sha) {  // cached by a worker that did not record the digest: compute it from the kept body
      const stored = await cache.match(key);
      const bytes = await stored.arrayBuffer();
      sha = hex(await crypto.subtle.digest('SHA-256', bytes));
      const headers = new Headers(stored.headers);
      headers.set(CLIP_SHA_HEADER, sha);
      await cache.put(key, new Response(bytes, {headers}));
    }
    const current = await cache.match(key);
    if (!current.headers.get(TRACE_BYTES_HEADER)) await keepAccounted(cache, key, sha);
    await evict(cache);
    return;
  }
  const response = await fetch(key, {redirect: 'error'});
  if (!response.ok) return;
  const body = await response.blob();
  if (!body.size || body.size > BUILD.maxBytes) return;
  const sha = hex(await crypto.subtle.digest('SHA-256', await body.arrayBuffer()));
  await cache.put(key, new Response(body, {headers: {'content-type': 'video/mp4', [SIZE_HEADER]: String(body.size),
    [CLIP_SHA_HEADER]: sha}}));
  await keepAccounted(cache, key, sha);
  await evict(cache);
}

// Keeps the trace and records its bytes; if the record cannot be written the trace is dropped, never left uncounted.
async function keepAccounted(cache, key, sha) {
  const bytes = await keepTrace(sha).catch(() => 0);
  if (!bytes) return;
  try {
    await noteTrace(cache, key, bytes);
  } catch (error) {
    const library = await caches.open(BUILD.libraryCache);
    await library.delete(urlFor(`library/flash-traces/${sha}.v1.svft`)).catch(() => {});
  }
}

self.addEventListener('message', event => {
  const data = event.data;
  if (!data || data.type !== 'simvltanea:clip-played' || typeof data.url !== 'string') return;
  let name;
  try { name = siteName(new URL(data.url)); } catch { return; }
  if (!name || !CLIP_PATH.test(name)) return;
  event.waitUntil(serial(() => keepPlayedClip(name)).catch(() => {}));
});

self.addEventListener('fetch', event => {
  const request = event.request;
  if (request.method !== 'GET') return;
  const name = siteName(new URL(request.url));
  if (name === null) return;
  if (Object.hasOwn(BUILD.files, name)) event.respondWith(studioFile(request, name));
  else if (name === LIBRARY_MANIFEST) event.respondWith(libraryManifest(request));
  else if (name === TRACE_INDEX) event.respondWith(libraryManifest(request, TRACE_INDEX));
  else if (TRACE_PATH.test(name)) event.respondWith(trace(request, name));
  else if (CLIP_PATH.test(name)) event.respondWith(clip(request, name));
  else if (!request.headers.has('range')) event.respondWith(studioFile(request, name));
});
