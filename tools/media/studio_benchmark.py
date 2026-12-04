#!/usr/bin/env python3
"""Measure the browser Studio on a large library: start-up, clip changes, shuffles and memory after evolving.

The Python play engine has its own benchmark (``tools.media.play_benchmark``); this one drives the real Studio
(``watch.html`` staged by ``stage_studio``) in a silent headless Chromium over two synthetic libraries:

  library   a ``simvltanea.public-demo/1`` manifest of 5,000 clips served beside the page, as a deployed site
            serves its public library;
  folder    a folder of 500 clips chosen through the Studio's own folder input (your library, issue 193), read
            and probed in the browser and never uploaded.

No personal media is read. ``FIXTURE_CLIPS`` small clips (a hue-shifted test pattern with its own sine tone) are
encoded once with FFmpeg into ``var/work/studio-benchmark/raw``. Every library entry is one of them followed by
a 4-byte-sized ISO BMFF ``free`` box naming the entry, so thousands of entries share a few dozen encodes but
each has its own bytes and its own SHA-256 (the Studio checks every fetched clip against its manifest id). The
public library is served from memory by the benchmark's own HTTP handler; the folder is written to disk with a
fixed modification time. The same parameters give the same manifest and folder bytes, every time.

For each library, with five panels on screen (a ``?mix=`` of five strips for the public library, the arrow keys
for the folder; a count set by hand is kept by every shuffle), it measures, in milliseconds:

  first_frame   from the start of navigation (library) or the folder being chosen (folder) until every panel
                shows a decoded frame of its clip;
  change        from the key press (``n``, next clip in panel 1) until panel 1 reveals a decoded frame of its new
                clip (its crossfade has begun): the median and the slowest of ``--changes`` presses;
  shuffle       from the key press (``r``) until every panel of the new roll has revealed its new clip: the median
                and the slowest of ``--shuffles`` presses;
  heap          the JavaScript heap after a garbage collection, once the panels play and again after ``--evolve``
                seconds (ten minutes by default) of the field evolving on its own.

Changes and shuffles are timed with changes held (``h``), so the field does not change on its own meanwhile; it
is then let go to evolve.

Evolving does not wait in real time. The Studio runs on its own simulation clock (``MasterSimClock`` in
``browser.live.js``, which advances at most 0.1 s per animation frame); the benchmark takes over that clock's
<<<<<<< HEAD
frame source and ticks it in 0.1 s steps. Between changes it ticks as fast as the page allows. While a replacement
is in flight (``SimvltaneaStudio.selectionPending()``, true from the selection through the fetch, the decode, the
crossfade and the promotion) it waits one real animation frame every ``REPLACE_TICKS`` (3) steps, so a throttled
network keeps enough wall time to deliver the clip (issue 303). Any other busy state (a node busy or a fade with no
selection pending) waits one real frame every ``BUSY_TICKS`` (16) steps. Ten minutes evolve in roughly 70 s on the
desktop and the emulated phone; wall time depends on the emulated network and decoder. The page evolves by its own rules: the ecosystem chooses
when to replace a clip and which one, so how many clips change varies by run.
||||||| bd37161
frame source and ticks it in 0.1 s steps. Between changes it ticks as fast as the page allows; while a change is
in flight it waits one real animation frame every ``BUSY_TICKS`` steps, so fetching, decoding and the fresh
frames the runtime waits for keep their real pace while the waits the Studio counts on its own clock (the
outgoing loop's seam, the crossfade) pass quickly. Ten minutes evolve in about 5 to 15 seconds. The page evolves by its
own rules: the ecosystem chooses when to replace a clip and which one, so how many clips change varies by run.
=======
frame source and ticks it in 0.1 s steps. Between changes it ticks as fast as the page allows. While a replacement
is in flight (``SimvltaneaStudio.selectionPending()``, true from the selection through the fetch, the decode, the
crossfade and the promotion) it waits one real animation frame every ``REPLACE_TICKS`` (3) steps, so a throttled
network keeps enough wall time to deliver the clip (issue 303). Any other busy state (a node busy or a fade with no
selection pending) waits one real frame every ``BUSY_TICKS`` (16) steps. Ten minutes evolve in roughly 70 s on the
desktop and the emulated phone (measured on a 4-CPU Linux machine: 61 s and 66 s for the desktop's two libraries,
70 s for the phone; ``docs/architecture/PLAY_PERFORMANCE.md``); wall time depends on the emulated network and decoder. The page evolves by its own rules: the ecosystem chooses
when to replace a clip and which one, so how many clips change varies by run.
>>>>>>> origin/main

Times vary between runs and machines, so each one is also divided by the time of a fixed pure-JavaScript
reference workload run in the same browser (the *calibration*), as ``docs/architecture/PLAY_PERFORMANCE.md``
does for the play engine. The budget (``fixtures/studio-benchmark/budget.json``) is kept in those units. Each
library is measured in a browser of its own, calibrated on its own; ``--parallel`` measures the two at the same
time in two processes, as the gate does to keep its time under a minute. The fixture (the manifest and folder
digests) is the same bytes for the same parameters and is reported apart from the timings.

The phone profile (``--profile phone``, issue 290) measures the public library the way a visitor on a phone
meets it, emulated in the same headless Chromium: a 390x844 viewport at device scale factor 3 with touch (so the
Studio allows four panels, as it does on every touch device), the CPU slowed through the DevTools protocol
(``Emulation.setCPUThrottlingRate``) and the network held to slow 4G (``Network.emulateNetworkConditions``). It
runs the same phases at each of ``PHONE_PANEL_COUNTS``. The CPU is not slowed by a fixed factor but to a fixed
speed: the rate is chosen on each machine so the reference workload takes ``PHONE_CALIBRATION_MS`` (four times
the desktop calibration of the gate's machine), and the phone's times are divided by that throttled
calibration, as the desktop's are divided by theirs. The emulated phone is then the same speed on any machine,
so its times, network waits included, mean the same everywhere. Its budget is
``fixtures/studio-benchmark/budget-phone.json``. This is emulation on a desktop CPU, not a
phone: no phone GPU, decoder, thermal limit or memory pressure is modelled.

  python3 -m tools.media.studio_benchmark                     # both libraries, a table
  python3 -m tools.media.studio_benchmark --json --out var/work/studio-benchmark.json
  python3 -m tools.media.studio_benchmark --check-budget      # exit 1 when a metric is over budget
  python3 -m tools.media.studio_benchmark --changes 3 --shuffles 1 --parallel \
      --write-budget fixtures/studio-benchmark/budget.json   # the gate's parameters
  python3 -m tools.media.studio_benchmark --profile phone --changes 3 --shuffles 1 \
      --write-budget fixtures/studio-benchmark/budget-phone.json   # the phone gate's parameters
  python3 -m tools.media.studio_benchmark --profile phone --check-budget

Exit: 0 measured (and within budget when checked), 1 over budget, 2 the Studio or browser could not be prepared.
"""
from __future__ import annotations

import argparse
import concurrent.futures
import contextlib
import functools
import hashlib
import http.server
import json
import multiprocessing
import os
import platform
import shutil
import statistics
import struct
import subprocess
import sys
import threading
from pathlib import Path
from typing import Any, Iterator, Mapping

from simvltanea import subprocess_retry as retry
from simvltanea.browser import silent_launch, stage_studio
from tools.paths import LAYOUT, WORK_DIR, require_in_var
from tools.verification.verify_library_playback import Unprepared, browser_executable

SCHEMA = 'simvltanea.studio-benchmark/1'
BUDGET_SCHEMA = 'simvltanea.studio-benchmark-budget/1'
BUDGET_FILE = LAYOUT.path('fixtures') / 'studio-benchmark' / 'budget.json'
ROOT = WORK_DIR / 'studio-benchmark'
LIBRARY_SCHEMA = 'simvltanea.public-demo/1'
KINDS = ('library', 'folder')
DEFAULTS = {'library_size': 5000, 'folder_size': 500, 'panels': 5, 'seed': 11, 'changes': 5, 'shuffles': 5,
            'evolve_seconds': 600}
FIXTURE_CLIPS = 24
FOLDER_NAME = 'Clips'
# Every folder file carries this modification time (2026-01-01 00:00:00 UTC), so its Studio id is fixed.
FOLDER_MTIME = 1767225600
VIEWPORT = {'width': 1280, 'height': 720}
TIMEOUT_MS = 90000
TIME_METRICS = ('first_frame_ms', 'change_median_ms', 'shuffle_median_ms')
REPORTED_TIMES = ('first_frame_ms', 'change_median_ms', 'change_max_ms', 'shuffle_median_ms', 'shuffle_max_ms')
TIME_MARGIN = 2.0         # a budget allows twice the recorded time, as the play-engine budget does
HEAP_MARGIN = 1.25        # and a quarter more heap after evolving
TIME_FLOOR_UNITS = 2.0    # no time budget is tighter than this (about 40 ms): frame pacing dominates below it
HEAP_FLOOR_MIB = 8.0      # nor any heap budget tighter than this
BUDGET_PARAMETERS = ('library_size', 'folder_size', 'panels', 'seed', 'changes', 'shuffles', 'evolve_seconds', 'parallel')
EXIT_OVER, EXIT_UNPREPARED = 1, 2

# The phone profile. CPU: Lighthouse's mobile preset slows a desktop CPU four times to stand for a mid-tier phone
# (its `mobileSlow4G.cpuSlowdownMultiplier`). In the benchmark's own unit that is a phone on which the reference
# workload takes four times what it takes on the gate's machine (18.5 and 18.9 ms, budget.json `recorded_with`):
# PHONE_CALIBRATION_MS. Each run picks the throttling rate that brings the reference workload there on its machine
# (a network wait does not get faster on a faster machine, so a fixed factor would not mean the same phone
# everywhere), corrects it up to PHONE_RATE_ROUNDS times, and refuses to measure unless the throttled reference
# lands within PHONE_CPU_TOLERANCE of the target. Network: Lighthouse's slow 4G (150 ms round
# trip, 1,638.4 kbit/s down, 750 kbit/s up) as DevTools applies it, with Lighthouse's own adjustment for
# request-level throttling (round trip x 3.75, throughput x 0.9).
PROFILES = ('desktop', 'phone')
PHONE_BUDGET_FILE = LAYOUT.path('fixtures') / 'studio-benchmark' / 'budget-phone.json'
PHONE_VIEWPORT = {'width': 390, 'height': 844}
PHONE_SCALE = 3
PHONE_CALIBRATION_MS = 75.0
PHONE_CPU_TOLERANCE = (0.85, 1.15)
PHONE_RATE_ROUNDS = 4
PHONE_PANEL_COUNTS = (4,)
SLOW_4G = {'rtt_ms': 150, 'down_kbps': 1638.4, 'up_kbps': 750}
DEVTOOLS_RTT_FACTOR, DEVTOOLS_THROUGHPUT_FACTOR = 3.75, 0.9


def network_conditions(conditions: Mapping[str, float] = SLOW_4G) -> dict[str, Any]:
    """``Network.emulateNetworkConditions`` parameters for a Lighthouse network preset (bytes a second)."""
    def throughput(kbps: float) -> float:
        return round(kbps * 1024 / 8 * DEVTOOLS_THROUGHPUT_FACTOR, 2)
    return {'offline': False, 'latency': round(conditions['rtt_ms'] * DEVTOOLS_RTT_FACTOR, 2),
            'downloadThroughput': throughput(conditions['down_kbps']),
            'uploadThroughput': throughput(conditions['up_kbps']), 'connectionType': 'cellular4g'}


def throttling_rate(host_calibration_ms: float, target_ms: float = PHONE_CALIBRATION_MS) -> float:
    """The CPU throttling rate that should bring the reference workload from ``host_calibration_ms`` to the
    target; a machine already slower than the target cannot emulate the phone."""
    if not host_calibration_ms > 0:
        raise ValueError('the host calibration must be positive')
    rate = target_ms / host_calibration_ms
    if rate < 1:
        raise Unprepared(f'the reference workload takes {host_calibration_ms:.1f} ms here, slower than the emulated '
                         f'phone ({target_ms:g} ms): this machine cannot emulate it')
    return round(rate, 3)


def phone_kind(panels: int) -> str:
    """The report's name for the public library measured on the phone profile with ``panels`` panels."""
    return f'library-{panels}-panels'


# ---------------------------------------------------------------------------------------------- fixture

def _ffmpeg(*arguments: str) -> None:
    if shutil.which('ffmpeg') is None or shutil.which('ffprobe') is None:
        raise Unprepared('ffmpeg and ffprobe are required to build the fixture clips')
    retry.run(['ffmpeg', '-hide_banner', '-loglevel', 'error', '-y', *arguments], check=True, timeout=120)


def _duration(path: Path) -> float:
    proc = retry.run(['ffprobe', '-v', 'error', '-show_entries', 'format=duration', '-of', 'json', str(path)],
                     capture_output=True, text=True, check=True, timeout=60)
    return float(json.loads(proc.stdout)['format']['duration'])


def fixture_shape(number: int) -> tuple[int, int]:
    """Alternating portrait and landscape clips, so a roll mixes both."""
    return (144, 192) if number % 2 == 0 else (192, 144)


def build_base_clips(root: Path = ROOT, count: int = FIXTURE_CLIPS) -> list[dict[str, Any]]:
    """The few real encodes every entry shares: bytes, size and duration. Encoded once, then reused."""
    raw = require_in_var(root, 'benchmark root') / 'raw'
    raw.mkdir(parents=True, exist_ok=True)
    bases = []
    for number in range(count):
        width, height = fixture_shape(number)
        path = raw / f'clip-{number:02d}.mp4'
        if not path.is_file():
            partial = path.with_suffix('.part.mp4')
            _ffmpeg('-f', 'lavfi', '-i', f'testsrc2=size={width}x{height}:rate=24,hue=h={number * 15}',
                    '-f', 'lavfi', '-i', f'sine=frequency={220 + number * 20}:sample_rate=48000',
                    '-t', f'{2 + (number % 3) * 0.5:.1f}', '-c:v', 'libx264', '-preset', 'ultrafast',
                    '-pix_fmt', 'yuv420p', '-c:a', 'aac', '-ac', '1', '-b:a', '48k', '-shortest',
                    '-map_metadata', '-1', '-map_chapters', '-1', '-fflags', '+bitexact', '-flags:v', '+bitexact',
                    '-flags:a', '+bitexact', '-movflags', '+faststart', str(partial))
            partial.replace(path)
        bases.append({'data': path.read_bytes(), 'width': width, 'height': height,
                      'duration_seconds': round(_duration(path), 3)})
    return bases


def entry_bytes(base: bytes, kind: str, index: int) -> bytes:
    """A real clip followed by a ``free`` box naming the entry: a valid MP4 with bytes of its own."""
    payload = f'simvltanea studio benchmark {kind} {index:05d}'.encode('ascii')
    return base + struct.pack('>I', 8 + len(payload)) + b'free' + payload


MOODS = ('calm', 'bright', 'dark', 'busy')
SHOTS = ('wide', 'close', 'medium')
PALETTES = ('blue', 'red', 'green', 'yellow', 'white', 'black')


def build_library(bases: list[dict[str, Any]], size: int) -> tuple[dict[str, Any], dict[str, tuple[int, int]]]:
    """A ``simvltanea.public-demo/1`` manifest of ``size`` entries and, per id, (base clip, entry index)."""
    clips, served = [], {}
    for index in range(size):
        number = index % len(bases)
        base = bases[number]
        data = entry_bytes(base['data'], 'library', index)
        clip_id = hashlib.sha256(data).hexdigest()[:12]
        if clip_id in served:
            raise Unprepared(f'two benchmark entries share the id {clip_id}')
        served[clip_id] = (number, index)
        width, height = base['width'], base['height']
        clips.append({'id': clip_id, 'file': f'clips/{clip_id}.mp4', 'width': width, 'height': height,
                      'orientation': 'portrait' if height > width else 'landscape',
                      'duration_seconds': base['duration_seconds'], 'bytes': len(data),
                      'tags': {'mood': [MOODS[index % len(MOODS)]], 'shot': SHOTS[(index // 4) % len(SHOTS)],
                               'palette': [PALETTES[(index // 12) % len(PALETTES)]]}})
    return {'schema': LIBRARY_SCHEMA, 'clips': clips}, served


def manifest_text(manifest: Mapping[str, Any]) -> str:
    return json.dumps(manifest, indent=1, sort_keys=True) + '\n'


def build_folder(bases: list[dict[str, Any]], size: int, folder: Path) -> str:
    """Write ``size`` clips into ``folder`` (three levels of subfolders, a fixed modification time) and return
    the SHA-256 of a listing of their paths, sizes and contents."""
    folder = require_in_var(folder, 'benchmark folder')
    wanted = {Path(f'set-{index // 100:02d}') / f'clip-{index:04d}.mp4': index for index in range(size)}
    if folder.exists():
        # Anything not part of this folder goes; a file already holding its bytes is kept.
        for path in sorted(folder.rglob('*'), reverse=True):
            if path.is_symlink() or (path.is_file() and path.relative_to(folder) not in wanted):
                path.unlink()
            elif path.is_dir() and not any(path.iterdir()):
                path.rmdir()
    listing = hashlib.sha256()
    for relative, index in wanted.items():
        target = folder / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        data = entry_bytes(bases[index % len(bases)]['data'], 'folder', index)
        if not (target.is_file() and target.stat().st_size == len(data) and target.read_bytes() == data):
            target.write_bytes(data)
        os.utime(target, (FOLDER_MTIME, FOLDER_MTIME))
        listing.update(f'{relative.as_posix()}\n{len(data)}\n{hashlib.sha256(data).hexdigest()}\n'.encode())
    return listing.hexdigest()


def stage_site(site: Path, manifest: Mapping[str, Any] | None) -> None:
    """A staged Studio, with ``library/manifest.json`` beside it when ``manifest`` is given."""
    site = require_in_var(site, 'benchmark site')
    if site.exists():
        shutil.rmtree(site)
    stage_studio(site)
    if manifest is not None:
        (site / 'library').mkdir()
        (site / 'library' / 'manifest.json').write_text(manifest_text(manifest), encoding='utf-8')


# The public library's Studio is staged at site/public, its clips served from memory at this path.
CLIP_PATH = '/public/library/clips/'


class _Handler(http.server.SimpleHTTPRequestHandler):
    """Serves the staged site; a library clip is assembled in memory from its base clip and entry index."""

    clips: dict[str, tuple[int, int]] = {}
    bases: list[dict[str, Any]] = []

    def log_message(self, *args: Any) -> None:
        pass

    def do_GET(self) -> None:  # noqa: N802 - the http.server name
        path = self.path.split('?', 1)[0]
        if path.startswith(CLIP_PATH) and path.endswith('.mp4'):
            found = self.clips.get(path[len(CLIP_PATH):-len('.mp4')])
            if found is None:
                self.send_error(404)
                return
            number, index = found
            body = entry_bytes(self.bases[number]['data'], 'library', index)
            self.send_response(200)
            self.send_header('Content-Type', 'video/mp4')
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        super().do_GET()


@contextlib.contextmanager
def served(site: Path, bases: list[dict[str, Any]], clips: Mapping[str, tuple[int, int]]) -> Iterator[str]:
    handler = type('BenchmarkHandler', (_Handler,), {'clips': dict(clips), 'bases': bases})
    server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), functools.partial(handler, directory=str(site)))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f'http://127.0.0.1:{server.server_port}'
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


# ---------------------------------------------------------------------------------------------- in the page

# Installed before the Studio's own scripts. Marks the time of every key press and folder choice, watches for
# the first frame on every panel, and drives the simulation clock for the evolve phase.
PAGE_SCRIPT = r'''
(() => {
  try { localStorage.setItem('simvltanea.welcome', 'seen'); localStorage.setItem('simvltanea.safety-notice', 'seen'); }
  catch (error) { /* private mode */ }
  const initialMix = typeof location !== 'undefined' ? new URLSearchParams(location.search).get('mix') : null;
  const requested = initialMix ? initialMix.slice(1).split('.').length : null;
  const bench = window.StudioBenchmark = {key: null, chosen: null, first: null, requested};
  addEventListener('keydown', event => { bench.key = {key: event.key, at: performance.now()}; }, true);
  addEventListener('change', event => {
    if (event.target && event.target.id === 'lib-folder-input') bench.chosen = performance.now();
  }, true);
  const runtime = () => window.compositionRuntime;
  // Every panel shows a decoded frame of the clip it is meant to play (names, when given, in panel order).
  bench.showing = names => {
    const r = runtime();
    if (!r || r.error || !r.running || !r.nodes.size) return false;
    const nodes = [...r.nodes.values()];
    if (names && (nodes.length !== names.length || nodes.some((n, i) => !n.item || n.item.name !== names[i]))) return false;
    return nodes.every(n => !n.busy && n.media && n.media.readyState >= 2 && n.media.videoWidth > 0);
  };
  // Every panel has revealed a decoded frame of the clip named for it: the new clip is on screen, though its
  // crossfade over the clip before it may still be running.
  bench.revealed = names => {
    const r = runtime();
    if (!r || r.error || !r.running || r.nodes.size !== names.length) return false;
    return [...r.nodes.values()].every((n, i) => n.decks.some(d => d.item && d.item.name === names[i] &&
      d.enteredAt !== null && d.media.readyState >= 2 && d.media.videoWidth > 0));
  };
  bench.names = () => [...runtime().nodes.values()].map(n => n.item && n.item.name);
  // Resolves with the time (performance.now) of the first animation frame at which `test` holds.
  bench.when = (test, limit) => new Promise((resolve, reject) => {
    const began = performance.now();
    (function poll() {
      let value = false;
      try { value = test(); } catch (error) { value = false; }
      if (value) { resolve(performance.now()); return; }
      if (performance.now() - began > limit) { reject(new Error('timed out')); return; }
      requestAnimationFrame(poll);
    })();
  });
  // The first frame of the composition asked for: every panel of the selection, not a smaller provisional
  // composition the Studio may start early while slower clips load.
  (function watchFirst() {
    const studio = window.SimvltaneaStudio && SimvltaneaStudio.snapshot ? SimvltaneaStudio.snapshot() : null;
    if (studio && studio.selection.length && studio.panels === studio.selection.length &&
        (!bench.requested || studio.panels === bench.requested) &&
        bench.showing(studio.selection)) { bench.first = performance.now(); return; }
    requestAnimationFrame(watchFirst);
  })();
  // Evolve for `seconds` of composition time on the Studio's own clock, without waiting in real time.
<<<<<<< HEAD
  const BUSY_TICKS = 16, REPLACE_TICKS = 3;
||||||| bd37161
  const BUSY_TICKS = 16;
=======
  const BUSY_TICKS = 16, REPLACE_TICKS = 3;
  // Retain the broader Studio loading signal for non-selection work (for example library prefetches). The cheap
  // selectionPending accessor below supplies the tighter replacement signal without cloning snapshot state per tick.
  const loading = () => {
    const studio = window.SimvltaneaStudio && SimvltaneaStudio.snapshot ? SimvltaneaStudio.snapshot() : null;
    return Boolean(studio && (studio.busy || (studio.library && studio.library.inflight.length)));
  };
>>>>>>> origin/main
  bench.evolve = async (seconds, limitMs) => {
    const r = runtime(), clock = r.clock;
<<<<<<< HEAD
    // A replacement counts as in flight from its selection, while its clip is still fetching and no node is busy.
    // Without it the loop would silently run the clock out while a clip fetches (issue 303), so its absence fails.
    // Checked before anything on the page is hooked, so a refusal leaves playback untouched.
    const selectionPending = window.SimvltaneaStudio?.selectionPending;
    if (typeof selectionPending !== 'function')
      throw new Error('the Studio does not expose selectionPending(); evolve cannot pace a fetching replacement');
||||||| bd37161
=======
    // A replacement counts as in flight from its selection until launch()'s finish(): through the fetch (when no node
    // is busy yet), the decode, the crossfade and the promotion (when its node is busy). Without this accessor the
    // loop would silently run the clock out while a clip fetches (issue 303), so its absence fails.
    // Checked before anything on the page is hooked, so a refusal leaves playback untouched.
    const selectionPending = window.SimvltaneaStudio?.selectionPending;
    if (typeof selectionPending !== 'function')
      throw new Error('the Studio does not expose selectionPending(); evolve cannot pace a fetching replacement');
>>>>>>> origin/main
    const requestFrame = clock.requestFrame, cancelFrame = clock.cancelFrame;
    let pending = null, stamp = performance.now();
    // A failed replacement is handled by the runtime (Session.report: a toast, never r.error or a page error),
    // so every report while evolving is collected here.
    const failures = [], report = r.report;
    r.report = function (error, node) {
      if (error?.name !== 'AbortError') failures.push(String(error?.message || error));
      return report.call(this, error, node);
    };
    clock.requestFrame = fn => { pending = fn; return 1; };
    clock.cancelFrame = () => { pending = null; };
    if (clock.running) { if (clock.frameId !== null) cancelFrame(clock.frameId); pending = clock.boundTick; }
    const channel = new MessageChannel();
    const yieldNow = () => new Promise(resolve => { channel.port1.onmessage = () => resolve(); channel.port2.postMessage(0); });
    const nextFrame = () => new Promise(resolve => requestAnimationFrame(() => resolve()));
    const start = clock.simTime, began = performance.now();
    let changes = 0, accelerated = 0, real = 0, busyTicks = 0, replacementTicks = 0, previous = bench.names(), evolved = null;
    try {
<<<<<<< HEAD
      while (clock.simTime - start < seconds) {
        if (performance.now() - began > limitMs)
          throw new Error(`evolving stopped at ${(clock.simTime - start).toFixed(1)} s`);
        // While a replacement is in flight (the Studio's pendingSelection: set when launch() selects the clip and
        // cleared in its finish(), after the fetch, decode, crossfade and promotion), the clock waits a real
        // animation frame every REPLACE_TICKS steps: the network advances in wall time, and the sparser BUSY_TICKS
        // pacing can run the composition clock out before a throttled request delivers the clip (issue 303). One
        // frame per step instead costs the desktop more than a quarter of real time, since a replacement is in
        // flight most of the run. Any other busy state waits one real frame per BUSY_TICKS steps; idle time waits
        // only for the page's other tasks.
        const replacing = selectionPending();
        const busy = replacing || !!r.fade || [...r.nodes.values()].some(n => n.busy);
        if (busy) busyTicks += 1;
        if (busy ? busyTicks % (replacing ? REPLACE_TICKS : BUSY_TICKS) === 0 : !pending) { await nextFrame(); real += 1; }
        else accelerated += 1;
        stamp += 100;
        if (pending) { const tick = pending; pending = null; tick(stamp); }
        await yieldNow();
        const names = bench.names();
        for (let i = 0; i < Math.min(names.length, previous.length); i++) if (names[i] !== previous[i]) changes += 1;
        previous = names;
||||||| bd37161
      while (clock.simTime - start < seconds) {
        if (performance.now() - began > limitMs)
          throw new Error(`evolving stopped at ${(clock.simTime - start).toFixed(1)} s`);
        const busy = r.fade || [...r.nodes.values()].some(n => n.busy);
        // A change in flight waits one real animation frame per BUSY_TICKS steps, so fetching and decoding keep
        // their real pace while the waits the Studio counts on its own clock (a loop seam, a crossfade) pass
        // quickly; between changes the clock waits only for the page's other tasks.
        if (busy) busyTicks += 1;
        if (busy ? busyTicks % BUSY_TICKS === 0 : !pending) { await nextFrame(); real += 1; }
        else if (!busy) accelerated += 1;
        stamp += 100;
        if (pending) { const tick = pending; pending = null; tick(stamp); }
        await yieldNow();
        const names = bench.names();
        for (let i = 0; i < Math.min(names.length, previous.length); i++) if (names[i] !== previous[i]) changes += 1;
        previous = names;
=======
      try {
        while (clock.simTime - start < seconds) {
          if (performance.now() - began > limitMs)
            throw new Error(`evolving stopped at ${(clock.simTime - start).toFixed(1)} s`);
          // While a replacement is in flight (the Studio's pendingSelection: set when launch() selects the clip and
          // cleared in its finish(), after the fetch, decode, crossfade and promotion), the clock waits a real
          // animation frame every REPLACE_TICKS steps: the network advances in wall time, and the sparser BUSY_TICKS
          // pacing can run the composition clock out before a throttled request delivers the clip (issue 303). One
          // frame per step instead costs the desktop more than a quarter of real time, since a replacement is in
          // flight most of the run. Any other busy state waits one real frame per BUSY_TICKS steps; idle time waits
          // only for the page's other tasks.
          const replacing = selectionPending();
          if (replacing) replacementTicks += 1;
          const busy = replacing || !!r.fade || [...r.nodes.values()].some(n => n.busy) || loading();
          if (busy) busyTicks += 1;
          if (busy ? busyTicks % (replacing ? REPLACE_TICKS : BUSY_TICKS) === 0 : !pending) { await nextFrame(); real += 1; }
          else accelerated += 1;
          stamp += 100;
          if (pending) { const tick = pending; pending = null; tick(stamp); }
          await yieldNow();
          const names = bench.names();
          for (let i = 0; i < Math.min(names.length, previous.length); i++) if (names[i] !== previous[i]) changes += 1;
          previous = names;
        }
        evolved = clock.simTime - start;
      } finally {
        // The clock runs on its own again (its next tick rescheduled), so whatever is still in flight can finish:
        // a crossfade completes only as the Studio's clock advances.
        clock.requestFrame = requestFrame; clock.cancelFrame = cancelFrame;
        if (pending && clock.running) clock.frameId = requestFrame(pending);
        pending = null;
      }
      // A replacement begun inside the measured interval belongs to it: keep collecting its failures until every
      // fetch, decode and crossfade it started has settled, on the restored clock.
      while (selectionPending() || r.fade || [...r.nodes.values()].some(n => n.busy)) {
        if (performance.now() - began > limitMs) throw new Error('evolution replacement did not settle');
        await nextFrame();
>>>>>>> origin/main
      }
    } finally {
      r.report = report;
    }
    // The composition time evolved on the accelerated clock (the settling after it is not part of the interval).
    return {composition_seconds: evolved, changes, accelerated_ticks: accelerated, real_ticks: real,
      replacement_ticks: replacementTicks,
      wall_ms: performance.now() - began, error: r.error ? String(r.error) : failures.length ? failures.slice(0, 3).join('; ') : null,
      failures: failures.length};
  };
})();
'''


# The fixed reference workload (calibration), run on a blank page: integer hashing, a Map, a sort and float
# arithmetic. It touches no Studio code, so a slower Studio cannot hide behind a slower calibration.
REFERENCE_SCRIPT = r'''
// The fixed reference workload (calibration): integer hashing, a Map, a sort and float arithmetic.
(() => {
  const began = performance.now();
  const table = new Map();
  let acc = 0;
  for (let i = 0; i < 50000; i++) {
    const key = 'k' + String((i * 7919) % 50021).padStart(6, '0');
    table.set(key, i);
    acc = (Math.imul(acc, 31) + i) >>> 0;
  }
  const ordered = [...table.entries()].sort((a, b) => (a[1] % 97) - (b[1] % 97) || (a[0] < b[0] ? -1 : a[0] > b[0] ? 1 : 0));
  let total = 0;
  for (const [, value] of ordered) { const x = value / 50000; total += Math.sqrt(x * x + 0.25) * (1 + x); }
  window.studioBenchmarkSink = acc ^ Math.floor(total) ^ ordered.length;
  return performance.now() - began;
})()
'''


def _median(values: list[float]) -> float:
    return float(statistics.median(values)) if values else 0.0


def calibrate(browser: Any, rounds: int = 7, cpu_rate: float = 1) -> float:
    """Milliseconds of the reference workload in this browser now (the minimum of ``rounds`` runs), with the
    page's CPU slowed ``cpu_rate`` times."""
    page = browser.new_page()
    try:
        if cpu_rate != 1:
            session = page.context.new_cdp_session(page)
            session.send('Emulation.setCPUThrottlingRate', {'rate': cpu_rate})
        return min(page.evaluate(REFERENCE_SCRIPT) for _ in range(rounds))
    finally:
        page.context.close()


def heap_mib(page: Any) -> float:
    """The JavaScript heap in use after a full garbage collection, in MiB."""
    session = page.context.new_cdp_session(page)
    try:
        session.send('HeapProfiler.enable')
        for _ in range(2):
            session.send('HeapProfiler.collectGarbage')
        used = session.send('Runtime.getHeapUsage')['usedSize']
    finally:
        session.detach()
    return used / (1024 * 1024)


def _wait_showing(page: Any, names: list[str] | None = None) -> float:
    return page.evaluate('([names, limit]) => StudioBenchmark.when(() => StudioBenchmark.showing(names), limit)',
                         [names, TIMEOUT_MS])


def _settle(page: Any) -> None:
    """Wait until the Studio is idle: nothing loading, every panel showing, the library's fetches done."""
    page.wait_for_function('''() => { const s = SimvltaneaStudio.snapshot();
      return !s.busy && StudioBenchmark.showing(null) && !compositionRuntime.fade &&
        (!s.library || !s.library.inflight.length); }''', timeout=TIMEOUT_MS)
    page.wait_for_timeout(100)


def _timed_press(page: Any, key: str, wanted: str) -> float:
    """Press ``key``; the milliseconds from the key event until ``wanted`` holds. ``wanted`` is a JavaScript
    function of the selection before the press that is true once the change is on screen."""
    before = page.evaluate('SimvltaneaStudio.snapshot().selection')
    page.keyboard.press(key)
    shown = page.evaluate('([before, limit]) => StudioBenchmark.when(() => (' + wanted + ')(before), limit)',
                          [before, TIMEOUT_MS])
    pressed = page.evaluate('StudioBenchmark.key')
    if pressed['key'] != key:
        raise RuntimeError(f"the last key pressed was {pressed['key']!r}, not {key!r}")
    return shown - pressed['at']


def measure_change(page: Any) -> float:
    """Press ``n`` (next clip in the chosen panel, panel 1): the time until panel 1 shows its new clip."""
    return _timed_press(page, 'n', 'before => { const now = SimvltaneaStudio.snapshot().selection; '
                                   'return now[0] !== before[0] && StudioBenchmark.revealed(now); }')


def measure_shuffle(page: Any) -> float:
    """Press ``r`` (shuffle): the time until every panel of the new roll shows its new clip."""
    return _timed_press(page, 'r', 'before => { const now = SimvltaneaStudio.snapshot().selection; '
                                   'return now.join() !== before.join() && StudioBenchmark.revealed(now); }')


def set_panels(page: Any, panels: int) -> None:
    """Set the panel count with the arrow keys. A count set by hand is kept by every later shuffle."""
    for _ in range(24):
        count = page.evaluate('SimvltaneaStudio.snapshot().panels')
        if count == panels:
            return
        page.keyboard.press('ArrowRight' if count < panels else 'ArrowLeft')
        page.wait_for_function('n => SimvltaneaStudio.snapshot().panels !== n', arg=count, timeout=TIMEOUT_MS)
        _settle(page)
    raise Unprepared(f'the Studio would not show {panels} panels')


def _hold(page: Any, held: bool) -> None:
    """Hold changes (``h``) while clip changes and shuffles are timed, so the field does not change on its own."""
    if page.evaluate('SimvltaneaStudio.snapshot().evolving') == held:
        page.keyboard.press('h')
        page.wait_for_function('h => SimvltaneaStudio.snapshot().evolving === !h', arg=held)


def measure_session(page: Any, *, panels: int, changes: int, shuffles: int, evolve_seconds: float,
                    say: Any = None) -> dict[str, Any]:
    """Everything after the first frame: heap, clip changes, shuffles, then evolving and the heap again."""
    say = say or (lambda text: None)
    result: dict[str, Any] = {}
    _settle(page)
    # The first press anywhere turns the sound on and changes nothing else; do it before timing anything.
    box = page.locator('#frame').bounding_box()
    page.mouse.click(box['x'] + box['width'] / 2, box['y'] + box['height'] / 2)
    page.wait_for_function('() => SimvltaneaStudio.snapshot().sound === "on"', timeout=TIMEOUT_MS)
    _settle(page)
    _hold(page, True)
    set_panels(page, panels)
    result['panels'] = page.evaluate('SimvltaneaStudio.snapshot().panels')
    result['heap_start_mib'] = heap_mib(page)
    page.keyboard.press('1')
    say(f'timing {changes} clip changes')
    times = []
    for _ in range(changes):
        _settle(page)
        times.append(measure_change(page))
    result['change_ms'] = times
    say(f'timing {shuffles} shuffles')
    times = []
    for _ in range(shuffles):
        _settle(page)
        times.append(measure_shuffle(page))
    result['shuffle_ms'] = times
    _settle(page)
    _hold(page, False)
    say(f'evolving for {evolve_seconds:g} s of composition time')
    result['evolve'] = page.evaluate('([seconds, limit]) => StudioBenchmark.evolve(seconds, limit)',
                                     [evolve_seconds, TIMEOUT_MS * 4])
    _settle(page)
    result['heap_after_evolve_mib'] = heap_mib(page)
    return result


def _emulate_phone(page: Any, cpu_rate: float) -> Any:
    """Slow the page's CPU and network as the phone profile does; the session is kept for the page's life."""
    session = page.context.new_cdp_session(page)
    session.send('Emulation.setCPUThrottlingRate', {'rate': cpu_rate})
    session.send('Network.enable')
    session.send('Network.emulateNetworkConditions', network_conditions())
    return session


def _open(browser: Any, url: str, profile: str = 'desktop', cpu_rate: float = 1) -> Any:
    if profile == 'phone':
        context = browser.new_context(viewport=PHONE_VIEWPORT, device_scale_factor=PHONE_SCALE, is_mobile=True,
                                      has_touch=True, reduced_motion='no-preference')
    else:
        context = browser.new_context(viewport=VIEWPORT, reduced_motion='no-preference')
    page = context.new_page()
    if profile == 'phone':
        page.emulation = _emulate_phone(page, cpu_rate)
    page.errors = []
    page.on('pageerror', lambda error: page.errors.append(str(error)))
    page.add_init_script(PAGE_SCRIPT)
    page.goto(url)
    page.wait_for_function('() => window.SimvltaneaStudio && SimvltaneaStudio.snapshot && window.compositionRuntime && '
                           'SimvltaneaStudio.snapshot().seed !== null', timeout=TIMEOUT_MS)
    return page


def library_mix(params: Mapping[str, Any]) -> str:
    """A ``?mix=`` of ``panels`` strips spread across the library (indexes into its clips sorted by id)."""
    size, panels = params['library_size'], params['panels']
    return 's' + '.'.join(str(slot * size // panels + params['seed'] % (size // panels)) for slot in range(panels))


def measure_library(browser: Any, origin: str, params: Mapping[str, Any]) -> dict[str, Any]:
    page = _open(browser, f"{origin}/public/watch.html?seed={params['seed']}&mix={library_mix(params)}",
                 params.get('profile', 'desktop'), params.get('cpu_rate', 1))
    try:
        if page.evaluate('SimvltaneaStudio.snapshot().source') != 'library':
            raise Unprepared('the Studio did not accept the benchmark library')
        first = page.evaluate('limit => StudioBenchmark.when(() => StudioBenchmark.first !== null, limit)'
                              '.then(() => StudioBenchmark.first)', TIMEOUT_MS)
        result = {'clips': page.evaluate('SimvltaneaStudio.snapshot().library.clips'), 'first_frame_ms': first}
        result.update(measure_session(page, panels=params['panels'], changes=params['changes'], shuffles=params['shuffles'],
                                      evolve_seconds=params['evolve_seconds'], say=params.get('say')))
        result['page_errors'] = list(page.errors)
        return result
    finally:
        page.context.close()


def measure_folder(browser: Any, origin: str, folder: Path, params: Mapping[str, Any]) -> dict[str, Any]:
    # A deployed Studio has its public library beside it: the visitor chooses a folder from that page.
    page = _open(browser, f"{origin}/public/watch.html?seed={params['seed']}&mix={library_mix(params)}")
    try:
        _settle(page)
        params['say']('choosing the folder')
        page.evaluate('delete window.showDirectoryPicker; delete window.showOpenFilePicker;')
        page.set_input_files('#lib-folder-input', str(folder))
        page.wait_for_function("() => SimvltaneaStudio.snapshot().source === 'local' && !SimvltaneaStudio.snapshot().busy",
                               timeout=TIMEOUT_MS * 2)
        shown = _wait_showing(page, page.evaluate('SimvltaneaStudio.snapshot().selection'))
        chosen = page.evaluate('StudioBenchmark.chosen')
        local = page.evaluate('SimvltaneaStudio.snapshot().local')
        result = {'clips': local['clips'], 'refused': len(local['refused']), 'first_frame_ms': shown - chosen}
        result.update(measure_session(page, panels=params['panels'], changes=params['changes'], shuffles=params['shuffles'],
                                      evolve_seconds=params['evolve_seconds'], say=params.get('say')))
        result['page_errors'] = list(page.errors)
        return result
    finally:
        page.context.close()


def summarize(raw: Mapping[str, Any], calibration_ms: float) -> dict[str, Any]:
    changes, shuffles = raw['change_ms'], raw['shuffle_ms']
    result = {
        'clips': raw['clips'], 'panels': raw['panels'],
        'first_frame_ms': round(raw['first_frame_ms'], 1),
        'change_median_ms': round(_median(changes), 1), 'change_max_ms': round(max(changes), 1),
        'shuffle_median_ms': round(_median(shuffles), 1), 'shuffle_max_ms': round(max(shuffles), 1),
        'heap_start_mib': round(raw['heap_start_mib'], 2), 'heap_after_evolve_mib': round(raw['heap_after_evolve_mib'], 2),
        'evolve': {'composition_seconds': round(raw['evolve']['composition_seconds'], 1),
                   'clips_changed': raw['evolve']['changes'], 'wall_ms': round(raw['evolve']['wall_ms']),
<<<<<<< HEAD
                   'error': raw['evolve']['error'], 'failures': raw['evolve']['failures'],
                   'accelerated_ticks': raw['evolve']['accelerated_ticks'],
                   'real_ticks': raw['evolve']['real_ticks']},
||||||| bd37161
                   'error': raw['evolve']['error'], 'failures': raw['evolve']['failures']},
=======
                   'error': raw['evolve']['error'], 'failures': raw['evolve']['failures'],
                   'accelerated_ticks': raw['evolve']['accelerated_ticks'],
                   'real_ticks': raw['evolve']['real_ticks'],
                   'replacement_ticks': raw['evolve']['replacement_ticks']},
>>>>>>> origin/main
        'page_errors': raw['page_errors'],
    }
    if 'refused' in raw:
        result['refused'] = raw['refused']
    result['units'] = {key: round(result[key] / calibration_ms, 3) for key in REPORTED_TIMES}
    return result


def _launch(playwright: Any, executable: str) -> Any:
    try:
        return silent_launch(playwright.chromium, executable_path=executable, headless=True,
                             args=['--no-sandbox', '--disable-dev-shm-usage'])
    except Exception as error:  # noqa: BLE001 - surfaced as a preparation failure
        raise Unprepared(f'Chromium could not start: {error}') from error


def measure_kind(kind: str, root: Path, params: Mapping[str, Any], executable: str,
                 progress: Any = None) -> dict[str, Any]:
    """Serve the staged sites under ``root`` and measure one library in a browser of its own."""
    from playwright.sync_api import sync_playwright

    say = progress or (lambda text: None)
    bases = build_base_clips(root)
    _, served_clips = build_library(bases, params['library_size'])
    with served(root / 'site', bases, served_clips) as origin, sync_playwright() as playwright:
        browser = _launch(playwright, executable)
        try:
            calibration = calibrate(browser)
            say(f'measuring the {kind}')
            settings = {**params, 'say': lambda text: say(f'{kind}: {text}')}
            raw = (measure_library(browser, origin, settings) if kind == 'library'
                   else measure_folder(browser, origin, root / 'folder' / FOLDER_NAME, settings))
            result = summarize(raw, calibration)
            result['calibration_ms'] = round(calibration, 3)
            result['browser'] = browser.version
            return result
        finally:
            browser.close()


def phone_throttling(browser: Any, host_ms: float) -> tuple[float, float]:
    """The throttling rate that makes the reference workload take PHONE_CALIBRATION_MS in ``browser``, and what it
    took at that rate. Throttling is not exactly proportional, so the rate is corrected from what it gave."""
    low, high = (PHONE_CALIBRATION_MS * bound for bound in PHONE_CPU_TOLERANCE)
    rate = throttling_rate(host_ms)
    for _ in range(PHONE_RATE_ROUNDS):
        throttled = calibrate(browser, cpu_rate=rate)
        if low <= throttled <= high:
            return rate, throttled
        rate = round(max(1.0, rate * PHONE_CALIBRATION_MS / throttled), 3)
    raise Unprepared(f'CPU throttling could not bring the reference workload to {PHONE_CALIBRATION_MS:g} ms: '
                     f'{throttled:.1f} ms at {rate:g}x (from {host_ms:.1f} ms unthrottled)')


def measure_phone(panels: int, root: Path, params: Mapping[str, Any], executable: str,
                  progress: Any = None) -> dict[str, Any]:
    """The public library on the phone profile with ``panels`` panels, in a browser of its own."""
    from playwright.sync_api import sync_playwright

    say = progress or (lambda text: None)
    bases = build_base_clips(root)
    _, served_clips = build_library(bases, params['library_size'])
    kind = phone_kind(panels)
    with served(root / 'site', bases, served_clips) as origin, sync_playwright() as playwright:
        browser = _launch(playwright, executable)
        try:
            host = calibrate(browser)
            rate, throttled = phone_throttling(browser, host)
            say(f'measuring the {kind} on the phone profile (CPU {rate:g}x slower)')
            settings = {**params, 'panels': panels, 'profile': 'phone', 'cpu_rate': rate,
                        'say': lambda text: say(f'{kind}: {text}')}
            result = summarize(measure_library(browser, origin, settings), throttled)
            result['calibration_ms'] = round(throttled, 3)
            result['host_calibration_ms'] = round(host, 3)
            result['cpu_throttling_rate'] = rate
            result['browser'] = browser.version
            return result
        finally:
            browser.close()


def _measure_in_process(kind: str, root: str, params: dict[str, Any], executable: str) -> dict[str, Any]:
    return measure_kind(kind, Path(root), params, executable)


def run_benchmark(*, library_size: int = DEFAULTS['library_size'], folder_size: int = DEFAULTS['folder_size'],
                  panels: int = DEFAULTS['panels'], seed: int = DEFAULTS['seed'], changes: int = DEFAULTS['changes'],
                  shuffles: int = DEFAULTS['shuffles'], evolve_seconds: float = DEFAULTS['evolve_seconds'],
                  kinds: tuple[str, ...] = KINDS, parallel: bool = False, root: Path = ROOT,
                  executable: str | None = None, progress: Any = None, profile: str = 'desktop',
                  panel_counts: tuple[int, ...] = PHONE_PANEL_COUNTS) -> dict[str, Any]:
    """Build the fixtures, stage the Studio and measure each of ``kinds``; returns the report.

    Each library is measured in a browser of its own, with its own calibration. ``parallel`` measures them at
    the same time in separate processes (the gate does, to keep its time down); otherwise one after the other.
    The phone profile measures the public library alone, once for each of ``panel_counts`` (``kinds``,
    ``folder_size``, ``panels`` and ``parallel`` do not apply to it).
    """
    if profile not in PROFILES:
        raise ValueError(f'profile must be one of {PROFILES}, not {profile!r}')
    if profile == 'phone':
        if not panel_counts or any(count < 1 for count in panel_counts) or len(set(panel_counts)) != len(panel_counts):
            raise ValueError('panel_counts must be distinct counts of at least 1')
        kinds, parallel, panels = ('library',), False, panel_counts[0]
    unknown = sorted(set(kinds) - set(KINDS))
    if unknown or not kinds:
        raise ValueError(f'kinds must be among {KINDS}, not {list(kinds)}')
    if not 1 <= library_size <= 5000 or folder_size < 1 or panels < 1:
        raise ValueError('library_size must be 1 to 5000, folder_size and panels at least 1')
    if min(changes, shuffles) < 1 or evolve_seconds < 0:
        raise ValueError('changes and shuffles must be at least 1 and evolve_seconds not negative')
    root = require_in_var(root, 'benchmark root')
    say = progress or (lambda text: None)
    say('building the fixture clips')
    bases = build_base_clips(root)
    manifest, _ = build_library(bases, library_size)
    folder_digest = build_folder(bases, folder_size, root / 'folder' / FOLDER_NAME) if 'folder' in kinds else None
    site = root / 'site'
    if site.exists():
        shutil.rmtree(site)
    stage_site(site / 'public', manifest)
    executable = executable or browser_executable()
    params = {'seed': seed, 'panels': panels, 'library_size': library_size, 'changes': changes,
              'shuffles': shuffles, 'evolve_seconds': evolve_seconds}
    if profile == 'phone':
        results = {phone_kind(count): measure_phone(count, root, params, executable, say) for count in panel_counts}
    elif parallel and len(kinds) > 1:
        say(f"measuring the {' and the '.join(kinds)} at the same time")
        with concurrent.futures.ProcessPoolExecutor(len(kinds), mp_context=multiprocessing.get_context('spawn')) as pool:
            futures = {kind: pool.submit(_measure_in_process, kind, str(root), params, executable) for kind in kinds}
            results = {kind: future.result() for kind, future in futures.items()}
    else:
        results = {kind: measure_kind(kind, root, params, executable, say) for kind in kinds}
    browsers = sorted({result.pop('browser') for result in results.values()})
    parameters = {**params, 'folder_size': folder_size, 'parallel': bool(parallel and len(kinds) > 1),
                  'fixture_clips': len(bases), 'viewport': dict(VIEWPORT), 'profile': profile}
    if profile == 'phone':
        parameters.update(phone_parameters(panel_counts))
    return {
        'schema': SCHEMA,
        'parameters': parameters,
        'fixture': {'library_manifest_sha256': hashlib.sha256(manifest_text(manifest).encode()).hexdigest(),
                    'folder_sha256': folder_digest},
        'environment': {'browser': ', '.join(browsers), 'python': platform.python_version(),
                        'machine': platform.machine(), 'system': platform.system(), 'cpus': os.cpu_count()},
        'kinds': dict(sorted(results.items())),
    }


def phone_parameters(panel_counts: tuple[int, ...] = PHONE_PANEL_COUNTS) -> dict[str, Any]:
    """What the phone profile emulates, as the report and the budget record it."""
    return {'panel_counts': list(panel_counts), 'viewport': dict(PHONE_VIEWPORT), 'device_scale_factor': PHONE_SCALE,
            'touch': True, 'phone_calibration_ms': PHONE_CALIBRATION_MS, 'network': network_conditions()}


# ---------------------------------------------------------------------------------------------- budget

def load_budget(path: Path = BUDGET_FILE) -> dict[str, Any]:
    budget = json.loads(Path(path).read_text(encoding='utf-8'))
    if budget.get('schema') != BUDGET_SCHEMA:
        raise ValueError(f'{path} is not a {BUDGET_SCHEMA} file')
    for kind, entry in budget['kinds'].items():
        missing = [key for key in TIME_METRICS if key not in entry.get('time_units', {})]
        missing += [] if 'heap_after_evolve_mib' in entry else ['heap_after_evolve_mib']
        if missing:
            raise ValueError(f'budget for {kind} lacks {", ".join(missing)}')
    return budget


def budget_from_report(report: Mapping[str, Any]) -> dict[str, Any]:
    kinds = {}
    for kind, result in sorted(report['kinds'].items()):
        kinds[kind] = {
            'time_units': {key: round(max(TIME_FLOOR_UNITS, result['units'][key] * TIME_MARGIN), 3) for key in TIME_METRICS},
            'heap_after_evolve_mib': round(max(HEAP_FLOOR_MIB, result['heap_after_evolve_mib'] * HEAP_MARGIN), 1),
        }
    params = report['parameters']
    phone = params.get('profile', 'desktop') == 'phone'
    parameters = {key: params[key] for key in BUDGET_PARAMETERS}
    recorded = {'browser': report['environment']['browser'], 'cpus': report['environment']['cpus'],
                'calibration_ms': {kind: result['calibration_ms'] for kind, result in sorted(report['kinds'].items())}}
    if phone:
        parameters.update({'profile': 'phone', **phone_parameters(tuple(params['panel_counts']))})
        for key in ('host_calibration_ms', 'cpu_throttling_rate'):
            recorded[key] = {kind: result[key] for kind, result in sorted(report['kinds'].items())}
    regenerate = ('--profile phone --changes 3 --shuffles 1 --write-budget fixtures/studio-benchmark/budget-phone.json'
                  if phone else '--changes 3 --shuffles 1 --parallel --write-budget fixtures/studio-benchmark/budget.json')
    return {'schema': BUDGET_SCHEMA,
            'about': 'Times are in calibration units (milliseconds divided by the reference workload\'s milliseconds '
                     'in the same browser' + (', on the emulated phone' if phone else '') + '); heap_after_evolve_mib '
                     'is the JavaScript heap after a garbage collection once the field has evolved. Regenerate with '
                     f'python3 -m tools.media.studio_benchmark {regenerate}; see docs/architecture/PLAY_PERFORMANCE.md.',
            'parameters': parameters,
            'recorded_with': recorded,
            'margins': {'time': TIME_MARGIN, 'heap': HEAP_MARGIN, 'time_floor_units': TIME_FLOOR_UNITS,
                        'heap_floor_mib': HEAP_FLOOR_MIB},
            'kinds': kinds}


def over_budget(report: Mapping[str, Any], budget: Mapping[str, Any]) -> list[str]:
    """One line per metric over its budget, and per run that did not do what it measures (empty when all is well)."""
    problems = []
    for kind, result in sorted(report['kinds'].items()):
        limits = budget['kinds'].get(kind)
        if limits is None:
            problems.append(f'{kind}: no budget recorded')
            continue
        calibration = result['calibration_ms']
        for key in TIME_METRICS:
            allowed = limits['time_units'][key]
            if result['units'][key] > allowed:
                problems.append(f"{kind}: {key} {result[key]:.0f} ms = {result['units'][key]:.2f} units, "
                                f"budget {allowed:.2f} units ({allowed * calibration:.0f} ms here)")
        if result['heap_after_evolve_mib'] > limits['heap_after_evolve_mib']:
            problems.append(f"{kind}: heap after evolving {result['heap_after_evolve_mib']:.1f} MiB, "
                            f"budget {limits['heap_after_evolve_mib']:.1f} MiB")
        if result['evolve']['error']:
            problems.append(f"{kind}: the field failed while evolving: {result['evolve']['error']}")
        if result['page_errors']:
            problems.append(f"{kind}: page errors: {result['page_errors'][:3]}")
    return problems


def check_budget(budget: Mapping[str, Any], *, progress: Any = None, root: Path = ROOT) -> tuple[dict[str, Any], list[str]]:
    """Measure with the budget's parameters; a library over budget is measured once more before it fails."""
    params = budget['parameters']
    common = {key: params[key] for key in BUDGET_PARAMETERS}
    if params.get('profile', 'desktop') == 'phone':
        counts = tuple(params['panel_counts'])
        if sorted(budget['kinds']) != sorted(phone_kind(count) for count in counts):
            raise ValueError('the phone budget must have one entry for each of its panel_counts')
        measure = functools.partial(run_benchmark, profile='phone', progress=progress, root=root, **common)
        report = measure(panel_counts=counts)
        suspects = tuple(sorted({line.split(':', 1)[0] for line in over_budget(report, budget)}))
        if suspects:
            again = measure(panel_counts=tuple(count for count in counts if phone_kind(count) in suspects))
            for kind in suspects:
                report['kinds'][kind] = again['kinds'][kind]
        return report, over_budget(report, budget)
    report = run_benchmark(kinds=tuple(sorted(budget['kinds'])), progress=progress, root=root, **common)
    suspects = tuple(sorted({line.split(':', 1)[0] for line in over_budget(report, budget)}))
    if suspects:
        again = run_benchmark(kinds=suspects, progress=progress, root=root, **common)
        for kind in suspects:
            report['kinds'][kind] = again['kinds'][kind]
    return report, over_budget(report, budget)


# ---------------------------------------------------------------------------------------------- command

def format_table(report: Mapping[str, Any]) -> str:
    p = report['parameters']
    phone = p.get('profile', 'desktop') == 'phone'
    width = max(8, *(len(kind) for kind in report['kinds']))
    where = (f"emulated phone ({p['viewport']['width']}x{p['viewport']['height']} @{p['device_scale_factor']}x, touch, "
             f"CPU slowed to a {p['phone_calibration_ms']:g} ms reference, slow 4G) in headless Chromium" if phone
             else 'headless Chromium')
    panels = '/'.join(str(count) for count in p['panel_counts']) if phone else p['panels']
    lines = [f"Studio in {where} {report['environment']['browser']}; seed {p['seed']}, {panels} panels, "
             f"{p['changes']} changes, {p['shuffles']} shuffles, {p['evolve_seconds']:g} s evolving"
             f"{', both libraries at once' if p['parallel'] else ''}",
             f"{'library':{width}s} {'calib':>7s} {'clips':>6s} {'panels':>6s} {'1st frame':>10s} {'change p50':>11s} {'max':>7s} "
             f"{'shuffle p50':>12s} {'max':>7s} {'heap MiB':>9s} {'evolved':>9s} {'changed':>8s}"]
    for kind, r in sorted(report['kinds'].items(), key=lambda item: (len(item[0]), item[0])):
        lines.append(f"{kind:{width}s} {r['calibration_ms']:5.1f}ms {r['clips']:6d} {r['panels']:6d} {r['first_frame_ms']:8.0f}ms "
                     f"{r['change_median_ms']:9.0f}ms {r['change_max_ms']:5.0f}ms {r['shuffle_median_ms']:10.0f}ms "
                     f"{r['shuffle_max_ms']:5.0f}ms {r['heap_start_mib']:4.1f}>{r['heap_after_evolve_mib']:<4.1f} "
                     f"{r['evolve']['composition_seconds']:7.0f}s {r['evolve']['clips_changed']:8d}")
    return '\n'.join(lines)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog='python3 -m tools.media.studio_benchmark', description=__doc__.split('\n\n')[0],
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--profile', choices=PROFILES, default='desktop',
                        help='desktop (both libraries, 1280x720) or phone (the public library, emulated phone)')
    parser.add_argument('--library-size', type=int, default=DEFAULTS['library_size'],
                        help='entries in the public library manifest (at most 5,000, the Studio\'s limit)')
    parser.add_argument('--folder-size', type=int, default=DEFAULTS['folder_size'], help='clips in the chosen folder')
    parser.add_argument('--kind', action='append', choices=KINDS, help='measure only this library (repeatable)')
    parser.add_argument('--panels', type=int, default=DEFAULTS['panels'], help='panels on screen while timing')
    parser.add_argument('--parallel', action='store_true', help='measure both libraries at the same time (as the gate does)')
    parser.add_argument('--seed', type=int, default=DEFAULTS['seed'], help='the Studio roll (?seed=)')
    parser.add_argument('--changes', type=int, default=DEFAULTS['changes'], help='clip changes to time')
    parser.add_argument('--shuffles', type=int, default=DEFAULTS['shuffles'], help='shuffles to time')
    parser.add_argument('--evolve', type=float, default=DEFAULTS['evolve_seconds'],
                        help='seconds of composition time to evolve before the last heap reading')
    parser.add_argument('--json', action='store_true', help='print the report as JSON instead of a table')
    parser.add_argument('--out', help='also write the JSON report to this file')
    parser.add_argument('--check-budget', nargs='?', const='', metavar='FILE',
                        help="measure with the budget's parameters and exit 1 when a metric is over budget "
                             '(default: the profile\'s budget file)')
    parser.add_argument('--write-budget', metavar='FILE', help='write a budget from this run (margins in the file)')
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    progress = (lambda text: print(f'  {text}', file=sys.stderr, flush=True))  # noqa: E731
    try:
        if args.check_budget is not None:
            default = PHONE_BUDGET_FILE if args.profile == 'phone' else BUDGET_FILE
            report, problems = check_budget(load_budget(Path(args.check_budget or default)), progress=progress)
        else:
            if not 1 <= args.library_size <= 5000 or args.folder_size < 1 or args.panels < 1:
                print('--library-size must be 1 to 5000, --folder-size and --panels at least 1', file=sys.stderr)
                return 2
            report = run_benchmark(library_size=args.library_size, folder_size=args.folder_size, panels=args.panels,
                                   seed=args.seed, changes=args.changes, shuffles=args.shuffles,
                                   evolve_seconds=args.evolve, kinds=tuple(args.kind or KINDS),
                                   parallel=args.parallel, progress=progress, profile=args.profile)
            problems = []
    except (Unprepared, subprocess.SubprocessError, OSError) as error:
        print(f'studio benchmark: could not prepare the Studio: {error}', file=sys.stderr)
        return EXIT_UNPREPARED
    text = json.dumps(report, indent=2, sort_keys=True) + '\n'
    if args.out:
        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(text, encoding='utf-8')
    if args.write_budget:
        path = Path(args.write_budget)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(budget_from_report(report), indent=2, sort_keys=True) + '\n', encoding='utf-8')
    print(text if args.json else format_table(report), end='' if args.json else '\n')
    for line in problems:
        print(f'over budget: {line}', file=sys.stderr)
    return EXIT_OVER if problems else 0


if __name__ == '__main__':
    raise SystemExit(main())
