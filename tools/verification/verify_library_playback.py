#!/usr/bin/env python3
"""Headless four-panel playback-and-sound check of a library Studio (issue 166).

The Studio is opened in a silent headless Chromium over a staged site whose ``library/`` holds a
``simvltanea.public-demo/1`` manifest, with a four-panel strips mix (``?mix=s0.1.2.3``). The check
passes only when:

* playback: exactly four panels play, each with decoded frames, and every panel presents new
  frames and advances its media time while it is watched;
* sound: after one real click (the gesture that turns sound on) the audio context runs, every
  panel's own clip is routed into the mix with a gain above zero, and an analyser tapped after each
  panel's gain hears a signal (RMS above ``MIN_RMS``) from every one of the four;
* on demand: the first clip requests are the four visible clips and nothing else, every clip
  requested is a visible clip or one prefetched for the next shuffle, and fewer clips are
  requested than the library holds, so a library is never fetched all up front.

The browser is muted at the source (``silent_launch`` and ``silent_init.js``): the analysers
read the Web Audio graph, nothing is played on the host.

With no ``--site`` the check builds its own fixture site under ``var/proofs/library-playback``:
sixteen synthetic ``ffmpeg -f lavfi`` clips, each a test pattern with its own sine tone, staged
with ``stage_studio`` and ``stage_library_site``. No personal media is read. With ``--site`` it
checks an already staged site, for example a person's own library staged locally; the site is
only read and served on 127.0.0.1.

Run:   python3 -m tools.verification.verify_library_playback [--site DIR] [--json]
Exit:  0 passed, 1 a check failed, 2 the site or browser could not be prepared.
"""
from __future__ import annotations

import argparse
import functools
import hashlib
import http.server
import json
import os
import shutil
import subprocess
import sys
import threading
from pathlib import Path

from simvltanea import subprocess_retry as retry
from simvltanea.browser import silent_launch, stage_studio
from tools.paths import PROOFS_DIR, require_in_var
from tools.publishing.stage_library_site import stage_library_site

FIXTURE_ROOT = PROOFS_DIR / 'library-playback'
PANELS = 4
FIXTURE_CLIPS = 16
MIN_RMS = 0.001
QUERY = '?seed=1&mix=s0.1.2.3&evolve=0'
SCHEMA = 'simvltanea.public-demo/1'
TIMEOUT_MS = 60000
EXIT_FAILED, EXIT_UNPREPARED = 1, 2


class Unprepared(Exception):
    """The site or the browser could not be prepared; nothing was checked."""


class _Quiet(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


def browser_executable() -> str:
    """A caller-pinned or preinstalled Chrome/Chromium; nothing is downloaded."""
    configured = os.environ.get('PORTVS_BROWSER_EXECUTABLE')
    if configured:
        pinned = Path(configured).expanduser()
        if not (pinned.is_absolute() and pinned.is_file() and os.access(pinned, os.X_OK)):
            raise Unprepared('PORTVS_BROWSER_EXECUTABLE is not an absolute executable file')
        return str(pinned)
    for name in ('chromium', 'chromium-browser', 'google-chrome', 'google-chrome-stable'):
        found = shutil.which(name)
        if found:
            return found
    from playwright.sync_api import sync_playwright
    with sync_playwright() as playwright:
        bundled = playwright.chromium.executable_path
    if bundled and Path(bundled).is_file():
        return bundled
    raise Unprepared('an installed Chrome or Chromium is required (set PORTVS_BROWSER_EXECUTABLE)')


# ---- fixture site -------------------------------------------------------------------------------

def _ffmpeg(*arguments: str) -> None:
    if shutil.which('ffmpeg') is None or shutil.which('ffprobe') is None:
        raise Unprepared('ffmpeg and ffprobe are required to build the fixture clips')
    retry.run(['ffmpeg', '-hide_banner', '-loglevel', 'error', '-y', *arguments], check=True, timeout=120)


def _duration(path: Path) -> float:
    proc = retry.run(['ffprobe', '-v', 'error', '-show_entries', 'format=duration', '-of', 'json', str(path)],
                          capture_output=True, text=True, check=True, timeout=60)
    return float(json.loads(proc.stdout)['format']['duration'])


def fixture_clip(number: int) -> tuple[int, int]:
    """Alternating portrait and landscape shapes, so a roll can mix both."""
    return (144, 192) if number % 2 == 0 else (192, 144)


def build_fixture_library(library: Path, count: int = FIXTURE_CLIPS, audio: bool = True) -> dict:
    """Synthetic public-demo clips: a hue-shifted test pattern with its own mono AAC sine tone.

    ``audio=False`` writes the same pictures with no audio stream, a negative control for the sound check."""
    raw = library.parent / 'raw'
    raw.mkdir(parents=True, exist_ok=True)
    (library / 'clips').mkdir(parents=True)
    clips = []
    for number in range(count):
        width, height = fixture_clip(number)
        source = raw / f"clip-{number:02d}{'' if audio else '-silent'}.mp4"
        if not source.exists():
            sound = (['-f', 'lavfi', '-i', f'sine=frequency={240 + number * 30}:sample_rate=48000']
                     if audio else [])
            encode_sound = ['-c:a', 'aac', '-ac', '1', '-b:a', '64k', '-shortest'] if audio else ['-an']
            _ffmpeg('-f', 'lavfi', '-i', f'testsrc2=size={width}x{height}:rate=24,hue=h={number * 20}', *sound,
                    '-t', f'{2 + (number % 3) * 0.5:.1f}', '-c:v', 'libx264', '-preset', 'ultrafast',
                    '-pix_fmt', 'yuv420p', *encode_sound,
                    '-map_metadata', '-1', '-map_chapters', '-1', '-fflags', '+bitexact',
                    '-flags:v', '+bitexact', '-flags:a', '+bitexact', '-movflags', '+faststart', str(source))
        data = source.read_bytes()
        clip_id = hashlib.sha256(data).hexdigest()[:12]
        (library / 'clips' / f'{clip_id}.mp4').write_bytes(data)
        clips.append({'id': clip_id, 'file': f'clips/{clip_id}.mp4', 'width': width, 'height': height,
                      'orientation': 'portrait' if height > width else 'landscape',
                      'duration_seconds': round(_duration(source), 3), 'bytes': len(data),
                      'tags': {'keywords': [f'tone{number}'], 'mood': ['calm'], 'shot': ('wide', 'close')[number % 2],
                               'palette': [('blue', 'red', 'green', 'yellow')[(number // 2) % 4]]}})
    manifest = {'schema': SCHEMA, 'clips': clips}
    (library / 'manifest.json').write_text(json.dumps(manifest, indent=1) + '\n', encoding='utf-8')
    return manifest


def build_fixture_site(root: Path = FIXTURE_ROOT, count: int = FIXTURE_CLIPS, audio: bool = True) -> Path:
    """A fresh staged Studio with a fixture library beside it; returns the site directory."""
    root = require_in_var(root, 'fixture root')
    for name in ('library', 'studio', 'site'):
        shutil.rmtree(root / name, ignore_errors=True)
    build_fixture_library(root / 'library', count, audio)
    stage_studio(root / 'studio')
    stage_library_site(root / 'studio', root / 'library', root / 'site')
    return root / 'site'


# ---- the check ----------------------------------------------------------------------------------

PLAYING = '''count => { const r = compositionRuntime;
  return r.error || (r.running && r.nodes.size === count && r.snapshot().compositionTime > 0.3 &&
    [...r.nodes.values()].every(n => !n.busy && n.media && n.media.readyState >= 2)); }'''

# Presented frames are counted with requestVideoFrameCallback on each panel's playing video.
COUNT_FRAMES = '''() => {
  for (const n of compositionRuntime.nodes.values()) {
    const media = n.media;
    if (media.presentedFrames !== undefined) continue;
    media.presentedFrames = 0;
    const tick = () => { media.presentedFrames++; media.requestVideoFrameCallback(tick); };
    media.requestVideoFrameCallback(tick);
  }
}'''

PROGRESS = '''() => [...compositionRuntime.nodes.values()].map(n => ({
  frames: n.media.presentedFrames || 0, time: n.media.currentTime, paused: n.media.paused,
  clip: n.item && n.item.name}))'''

# An analyser tapped after each panel's own gain: the panel's clip, after its gain, before the mix.
LEVELS = '''async () => {
  const r = compositionRuntime, context = r.audio.context;
  const taps = [...r.nodes.values()].map(n => {
    const analyser = context.createAnalyser(); analyser.fftSize = 2048;
    n.audio.gain.connect(analyser);
    return {n, analyser, peak: 0};
  });
  const buffer = new Float32Array(2048);
  for (let i = 0; i < 20; i++) {
    await new Promise(resolve => setTimeout(resolve, 50));
    for (const tap of taps) {
      tap.analyser.getFloatTimeDomainData(buffer);
      let sum = 0; for (const value of buffer) sum += value * value;
      tap.peak = Math.max(tap.peak, Math.sqrt(sum / buffer.length));
    }
  }
  for (const tap of taps) tap.n.audio.gain.disconnect(tap.analyser);
  return taps.map(tap => ({clip: tap.n.item && tap.n.item.name, gain: tap.n.audio.gain.gain.value,
    muted: tap.n.media.muted, rms: tap.peak}));
}'''


def library_size(site: Path) -> int:
    try:
        manifest = json.loads((site / 'library' / 'manifest.json').read_text(encoding='utf-8'))
    except (OSError, ValueError):
        raise Unprepared('the site has no readable library/manifest.json') from None
    if not isinstance(manifest, dict) or manifest.get('schema') != SCHEMA or not isinstance(manifest.get('clips'), list):
        raise Unprepared(f'library/manifest.json is not a {SCHEMA} manifest')
    if len(manifest['clips']) < PANELS:
        raise Unprepared(f'the library needs at least {PANELS} clips for a four-panel check')
    return len(manifest['clips'])


def asset_owners(manifest: dict) -> dict[str, str]:
    """Map every original and variant asset basename to its logical clip id.

    Raises Unprepared when a clip entry or one of its variants lacks a string ``id`` or ``file``, so a
    malformed manifest is reported as not checked instead of ending the command with a traceback.
    """
    owners = {}
    for index, clip in enumerate(manifest['clips']):
        if not (isinstance(clip, dict) and isinstance(clip.get('id'), str) and isinstance(clip.get('file'), str)):
            raise Unprepared(f'library/manifest.json clip {index} has no id or file')
        owners[Path(clip['file']).stem] = clip['id']
        variants = clip.get('variants') or {}
        if not isinstance(variants, dict):
            raise Unprepared(f'library/manifest.json clip {clip["id"]!r} has malformed variants')
        for name, variant in variants.items():
            if not (isinstance(variant, dict) and isinstance(variant.get('file'), str)):
                raise Unprepared(f'library/manifest.json clip {clip["id"]!r} variant {name!r} has no file')
            owners[Path(variant['file']).stem] = clip['id']
    return owners


def fetched_clips(requests: list[str], asset_owner: dict[str, str]) -> list[str]:
    """The logical clip id of each library clip request, in request order.

    The Studio fetches a clip's boomerang variant in boomerang mode, whose file is not the clip's own, so
    every requested asset (original or variant) is attributed to the clip that owns it.
    """
    assets = [Path(url.rsplit('/', 1)[1]).stem for url in requests if '/library/clips/' in url]
    return [asset_owner.get(asset, asset) for asset in assets]


def fetch_failures(fetched: list[str], visible: list[str], prefetch: list[str], clips_in_library: int) -> list[str]:
    """On demand: the visible clips are fetched first, and nothing beyond them and the prefetch, once each."""
    failures = []
    if sorted(fetched[:PANELS]) != sorted(visible):
        failures.append('the first clips fetched were not the visible panels\' clips')
    if not set(fetched) <= set(visible) | set(prefetch):
        failures.append('a clip that no panel needed was fetched')
    if len(set(fetched)) >= clips_in_library and clips_in_library > PANELS + len(prefetch):
        failures.append('the whole library was fetched up front')
    if len(fetched) != len(set(fetched)):
        failures.append('a clip was fetched twice')
    return failures


def check_site(site: Path, executable: str | None = None, timeout_ms: int = TIMEOUT_MS) -> dict:
    """Play the site's library in four panels and listen to each; returns a report with ``passed``."""
    site = Path(site).resolve()
    if not (site / 'watch.html').is_file():
        raise Unprepared('the site has no watch.html (stage it with stage_library_site)')
    clips_in_library = library_size(site)
    manifest = json.loads((site / 'library' / 'manifest.json').read_text(encoding='utf-8'))
    asset_owner = asset_owners(manifest)
    from playwright.sync_api import TimeoutError as PlaywrightTimeout, sync_playwright
    server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), functools.partial(_Quiet, directory=str(site)))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    failures: list[str] = []
    report: dict = {'panels': PANELS, 'library_clips': clips_in_library}
    try:
        with sync_playwright() as playwright:
            browser = silent_launch(playwright.chromium, executable_path=executable or browser_executable(),
                                    headless=True, args=['--no-sandbox', '--disable-dev-shm-usage'])
            try:
                context = browser.new_context(viewport={'width': 1280, 'height': 720})
                stage = ['opening the Studio']
                try:
                    page = context.new_page()
                    requests: list[str] = []
                    errors: list[str] = []
                    page.on('request', lambda request: requests.append(request.url))
                    page.on('pageerror', lambda error: errors.append(str(error)))
                    page.goto(f'http://127.0.0.1:{server.server_port}/watch.html{QUERY}')
                    page.wait_for_function('() => window.SimvltaneaStudio && SimvltaneaStudio.snapshot && '
                                           'window.compositionRuntime && SimvltaneaStudio.snapshot().seed !== null',
                                           timeout=timeout_ms)
                    if page.evaluate('SimvltaneaStudio.snapshot().source') != 'library':
                        raise Unprepared('the Studio did not accept the library (it played its generated loops)')
                    stage[0] = f'waiting for {PANELS} panels to play'
                    page.wait_for_function(PLAYING, arg=PANELS, timeout=timeout_ms)
                    runtime_error = page.evaluate('compositionRuntime.error && String(compositionRuntime.error)')
                    if runtime_error:
                        failures.append(f'runtime error: {runtime_error}')
                    visible = page.evaluate('[...compositionRuntime.nodes.values()].map(n => n.item.name)')
                    report['visible'] = visible
                    # Playback: every panel presents new frames and advances its media time.
                    stage[0] = 'waiting for every panel to present new frames'
                    page.evaluate(COUNT_FRAMES)
                    before = page.evaluate(PROGRESS)
                    page.wait_for_function('before => [...compositionRuntime.nodes.values()].every((n, i) => '
                                           '(n.media.presentedFrames || 0) > before[i].frames + 2)',
                                           arg=before, timeout=timeout_ms)
                    after = page.evaluate(PROGRESS)
                    report['playback'] = [{'clip': b['clip'], 'frames_presented': a['frames'] - b['frames'],
                                           'time_advanced': a['time'] != b['time'], 'playing': not a['paused']}
                                          for b, a in zip(before, after)]
                    if len(after) != PANELS or any(row['frames_presented'] <= 2 or not row['playing']
                                                   or not row['time_advanced'] for row in report['playback']):
                        failures.append('not every panel kept presenting frames')
                    # Sound: one real click turns it on; each panel's own clip must be heard in the graph.
                    stage[0] = 'waiting for every panel to be routed into the mix with sound on'
                    box = page.locator('#frame').bounding_box()
                    page.mouse.click(box['x'] + box['width'] / 2, box['y'] + box['height'] / 2)
                    page.wait_for_function('''() => { const r = compositionRuntime;
                      return r.error || (r.running && r.audio.enabled && r.audio.context &&
                        r.audio.context.state === 'running' &&
                        [...r.nodes.values()].every(n => n.audio && n.audio.gain.gain.value > 0)); }''',
                                           timeout=timeout_ms)
                    report['audio_mode'] = page.evaluate('compositionRuntime.audio.mode')
                    report['sound'] = page.evaluate(LEVELS)
                    if report['audio_mode'] != 'spatial_loops':
                        failures.append(f"audio mode is {report['audio_mode']}, not spatial_loops")
                    if len(report['sound']) != PANELS:
                        failures.append('not every panel has its own sound path')
                    for row in report['sound']:
                        if row['gain'] <= 0 or row['muted'] or row['rms'] < MIN_RMS:
                            failures.append(f"panel playing {row['clip']} is silent in the mix")
                    if page.evaluate('[...compositionRuntime.nodes.values()].map(n => n.item.name)') != visible:
                        failures.append('turning sound on replaced a panel')
                    # On demand: the visible clips are fetched first; nothing beyond them and the prefetch.
                    stage[0] = 'waiting for the library fetches to finish'
                    page.wait_for_function('() => { const l = SimvltaneaStudio.snapshot().library; '
                                           'return l && !l.inflight.length; }', timeout=timeout_ms)
                    library = page.evaluate('SimvltaneaStudio.snapshot().library')
                    fetched = fetched_clips(requests, asset_owner)
                    report['requests'] = {'clips': len(fetched), 'distinct': len(set(fetched)),
                                          'first': fetched[:PANELS], 'prefetch': library['prefetch']}
                    failures.extend(fetch_failures(fetched, visible, library['prefetch'], clips_in_library))
                    if errors:
                        failures.append(f'page errors: {errors[:3]}')
                except PlaywrightTimeout:
                    failures.append(f'timed out while {stage[0]}')
                context.close()
            finally:
                browser.close()
    finally:
        server.shutdown()
        server.server_close()
        thread.join()
    report['failures'] = failures
    report['passed'] = not failures
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--site', type=Path, help='a staged Studio site with library/ beside it (default: fixtures)')
    parser.add_argument('--json', action='store_true', help='print the full report as JSON')
    args = parser.parse_args(argv)
    try:
        site = args.site if args.site else build_fixture_site()
        report = check_site(site)
    except Unprepared as error:
        print(f'not checked: {error}.', file=sys.stderr)
        return EXIT_UNPREPARED
    except subprocess.SubprocessError as error:
        print(f'not checked: {type(error).__name__} while building the fixture clips.', file=sys.stderr)
        return EXIT_UNPREPARED
    if args.json:
        print(json.dumps(report, indent=1, sort_keys=True))
    else:
        rms = ', '.join(f"{row['rms']:.3f}" for row in report.get('sound', [])) or 'not measured'
        fetched = report.get('requests', {}).get('distinct', '?')
        print(f"{'PASS' if report['passed'] else 'FAIL'}: {report['panels']} panels, "
              f"{fetched} of {report['library_clips']} clips fetched, RMS {rms}")
        for failure in report['failures']:
            print(f'  - {failure}')
    return 0 if report['passed'] else EXIT_FAILED


if __name__ == '__main__':
    sys.exit(main())
