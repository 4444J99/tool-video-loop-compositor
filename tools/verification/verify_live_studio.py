#!/usr/bin/env python3
"""Post-deploy check: drive the LIVE public Studio in headless Chromium, end to end.

Loads ``watch.html``, fetches the manifest, starts panels, confirms video frames
advance and audio graphs are connected, switches each play mode, opens one preset
composition by link, and reports any console error or failed request. Exits
non-zero on failure.

Documented in docs/LAUNCH.md as the post-deploy check. Run against the live site::

    python3 -m tools.verification.verify_live_studio

or against a locally staged site for testing::

    python3 -m tools.verification.verify_live_studio --url http://127.0.0.1:PORT/

Requires Python Playwright with a Chromium (``PORTVS_BROWSER_EXECUTABLE`` or one on
PATH). Nothing is uploaded or deployed; the check is read-only.

The Studio page is served with ``script-src 'self'``, so string predicates are
polled through ``page.evaluate`` (which the CSP allows) rather than through
Playwright's ``wait_for_function`` (which it blocks as unsafe-eval).
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from simvltanea.browser import PUBLIC_SITE_URL
from simvltanea.browser.silent_browser import silent_launch
from simvltanea.browser.test_browser_runtime import browser_executable

LIVE_URL = PUBLIC_SITE_URL  # https://loop-compositor-studio.pages.dev/
WATCH = 'watch.html'
SETTLE_MS = 60000
# One preset composition, opened by its canonical link. The "unison" starting point:
# four loops of the same length playing in unison (browser_starting_points).
STARTING_POINT_SEARCH = 'seed=1&rv=2&mix=s59.92.105.139&seconds=134&evolve=0'

# The play modes (browser.play.js PRESET_TABLE). Kept in step with the port;
# the check also reads them from the page when it can.
PLAY_MODES = (
    'random', 'chronological', 'reverse_chronological', 'oldest_meets_newest',
    'newest_meets_oldest', 'round_clips', 'round_tags', 'opposites',
    'city_vs_nature', 'near_vs_far', 'drift', 'sticky', 'magnetic',
    'calm_to_intense', 'dark_to_light', 'rainbow', 'polyrhythm', 'phasing',
)


class LiveStudioError(RuntimeError):
    """The live Studio check could not be completed."""


class Visit:
    """One browser context on the Studio, recording every error and request it makes."""

    def __init__(self, browser, origin: str, path: str):
        self.context = browser.new_context(viewport={'width': 1280, 'height': 720})
        self.page = self.context.new_page()
        self.requests: list[str] = []
        self.problems: list[str] = []
        page = self.page
        page.on('request', lambda request: self.requests.append(request.url))
        page.on('pageerror', lambda error: self.problems.append(f'page error: {error}'))
        page.on('console', lambda message: message.type == 'error' and
                self.problems.append(f'console error: {message.text}'))
        page.on('requestfailed', lambda request: self.failed(request))
        page.on('response', lambda response: response.status >= 400 and
                self.problems.append(f'HTTP {response.status}: {response.url}'))
        page.goto(origin + path)
        self.wait_for('() => window.SimvltaneaStudio && window.compositionRuntime && '
                      'window.compositionRuntime.ready')

    def failed(self, request) -> None:
        if request.failure == 'net::ERR_ABORTED' and '/library/clips/' in request.url:
            return  # the Studio cancels clip fetches it no longer needs
        self.problems.append(f'request failed ({request.failure}): {request.url}')

    def snapshot(self) -> dict:
        return self.page.evaluate('SimvltaneaStudio.snapshot()')

    def wait_for(self, js: str, timeout_ms: int = SETTLE_MS) -> Any:
        """Poll ``page.evaluate(js)`` until it returns truthy, then return it.

        Uses ``page.evaluate`` (allowed by the page's ``script-src 'self'`` CSP)
        instead of Playwright's ``wait_for_function`` (blocked as unsafe-eval).
        """
        deadline = time.monotonic() + timeout_ms / 1000.0
        last: Exception | None = None
        while True:
            try:
                result = self.page.evaluate(js)
            except Exception as exc:  # the page expression is not yet defined
                last = exc
                result = None
            if result:
                return result
            if time.monotonic() > deadline:
                raise LiveStudioError(
                    f'timed out waiting for page condition (last error: {last!r}): {js[:90]!r}')
            time.sleep(0.25)

    def wait_for_library(self) -> None:
        """The manifest has been fetched and the public library is playing."""
        self.wait_for(
            '() => { const s = SimvltaneaStudio.snapshot(); '
            'return s.source === "library" && s.library && s.library.clips > 0; }')

    def runtime(self) -> dict:
        return self.page.evaluate('''() => {
          const r = compositionRuntime;
          return {running: r.running,
            audio: Boolean(r.audio && r.audio.enabled && r.audio.context && r.audio.context.state === 'running'),
            panels: [...r.nodes.values()].map(n => ({id: n.id, asset: n.item.asset ? n.item.asset.id : null,
              logical: n.item.name, time: n.media.currentTime, duration: n.media.duration,
              muted: n.media.muted, ready: n.media.readyState, audioBytes:
              n.media.webkitAudioDecodedByteCount || 0, paused: n.media.paused}))
          } }''')

    def playing(self, count: int) -> dict:
        """Wait until exactly ``count`` panels are playing with decoded frames, all advancing."""
        self.wait_for(
            f'(() => {{ const r = compositionRuntime; return r.error || (r.running && '
            f'r.nodes.size === {count} && [...r.nodes.values()].every(n => !n.busy && n.media && '
            f'n.media.readyState >= 2 && !n.media.paused && n.media.currentTime > 0)); }})()')
        error = self.page.evaluate('compositionRuntime.error && String(compositionRuntime.error)')
        if error:
            raise LiveStudioError(f'runtime error: {error}')
        return self.runtime()

    def advancing(self) -> None:
        """Every panel's own media clock moves forward (allowing for wrap)."""
        before = {panel['id']: panel['time'] for panel in self.runtime()['panels']}
        before_json = json.dumps(before)
        self.wait_for(
            f'(() => {{ const before = {before_json}; return '
            f'[...compositionRuntime.nodes.values()].every(n => '
            f'Math.abs(n.media.currentTime - before[n.id]) > 0.1); }})()')

    def press(self, key: str, until: str) -> None:
        self.page.keyboard.press(key)
        self.wait_for(until)

    def close(self) -> None:
        self.context.close()


def modes_from_page(page) -> list[str]:
    """The play modes the page knows, or the built-in list when the port is not exposed."""
    try:
        modes = page.evaluate('window.SimvltaneaPlay && window.SimvltaneaPlay.MODES')
        if isinstance(modes, list) and modes:
            return [str(m) for m in modes]
    except Exception:
        pass
    return list(PLAY_MODES)


def check_load(visit: Visit, origin: str) -> None:
    """Confirm the Studio loads, fetches its manifest and plays its panels with sound."""
    visit.wait_for_library()
    snapshot = visit.snapshot()
    library = snapshot.get('library') or {}
    if not library.get('clips'):
        raise LiveStudioError(f'manifest fetched but no library clips (library={library!r})')
    if not any(url.endswith('/library/manifest.json') for url in visit.requests):
        raise LiveStudioError('watch.html never fetched library/manifest.json')

    visit.press(' ', '() => SimvltaneaStudio.snapshot().sound === "on" && '
                     'compositionRuntime.audio.enabled && compositionRuntime.audio.context.state === "running"')
    runtime = visit.playing(len(snapshot.get('selection') or []))
    panels = runtime['panels']
    if not panels:
        raise LiveStudioError('no panels are playing')
    if not runtime['audio']:
        raise LiveStudioError('audio graph is not connected (context not running)')
    if not all(panel['audioBytes'] > 0 for panel in panels):
        raise LiveStudioError(f'not every panel decoded audio: {[p["audioBytes"] for p in panels]}')
    visit.advancing()


def switch_modes(visit: Visit, origin: str, modes: list[str]) -> None:
    """Open each play mode in turn and confirm the Studio adopts it without error."""
    before_errors = len(visit.problems)
    for mode in modes:
        visit.page.goto(origin + WATCH + f'?mode={mode}&loop=forward&evolve=0')
        visit.wait_for('window.SimvltaneaStudio && window.compositionRuntime.ready')
        snapshot = visit.snapshot()
        if snapshot.get('mode') != mode:
            refusal = snapshot.get('modeRefusal')
            raise LiveStudioError(f'play mode {mode} not active (mode={snapshot.get("mode")!r}, '
                                  f'refusal={refusal!r})')
        runtime = visit.runtime()
        if not runtime['running']:
            raise LiveStudioError(f'play mode {mode} is not running')
    if len(visit.problems) != before_errors:
        raise LiveStudioError(f'errors appeared while switching play modes: {visit.problems[before_errors:]}')


def open_starting_point(visit: Visit, origin: str) -> None:
    """Open one preset composition by its canonical link and confirm it plays."""
    visit.page.goto(origin + WATCH + '?' + STARTING_POINT_SEARCH + '#watch')
    visit.wait_for('window.SimvltaneaStudio && window.compositionRuntime.ready')
    snapshot = visit.snapshot()
    if snapshot.get('panels') != 4:
        raise LiveStudioError(f'starting point did not open four panels (panels={snapshot.get("panels")!r})')
    if not snapshot.get('selection') or len(snapshot['selection']) != 4:
        raise LiveStudioError(f'starting point did not select four clips ({snapshot.get("selection")!r})')
    runtime = visit.playing(4)
    if not runtime['running']:
        raise LiveStudioError('starting point composition is not running')
    visit.advancing()


def verify_live_studio(url: str = LIVE_URL) -> dict[str, Any]:
    """Run the full live Studio journey; return a report dict. Raises LiveStudioError on failure."""
    root = url if url.endswith('/') else url + '/'
    parts = urlsplit(root)
    origin = f"{parts.scheme}://{parts.netloc}/"
    problems: list[str] = []
    modes = list(PLAY_MODES)
    executable = browser_executable()
    from playwright.sync_api import sync_playwright
    pw = sync_playwright().start()
    try:
        browser = silent_launch(pw.chromium, executable_path=executable, headless=True,
                                args=['--no-sandbox', '--disable-dev-shm-usage'])
        try:
            visit = Visit(browser, origin, WATCH)
            try:
                check_load(visit, origin)
                modes = modes_from_page(visit.page)
                switch_modes(visit, origin, modes)
                open_starting_point(visit, origin)
            finally:
                visit.close()
                problems = list(visit.problems)
        finally:
            browser.close()
    finally:
        pw.stop()
    clean = not problems
    return {'url': root, 'checked_at': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()),
            'modes': modes, 'problems': problems, 'clean': clean}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--url', default=LIVE_URL, help=f'live site root (default {LIVE_URL})')
    parser.add_argument('--receipt', type=None, help='write the JSON report here')
    args = parser.parse_args(argv)
    try:
        result = verify_live_studio(args.url)
    except LiveStudioError as error:
        print(f'refused: {error}', file=sys.stderr)
        return 2
    except Exception as error:  # browser / network failure is a failed check
        print(f'refused: {type(error).__name__}: {error}', file=sys.stderr)
        return 2
    if args.receipt:
        receipt = Path(args.receipt)
        receipt.parent.mkdir(parents=True, exist_ok=True)
        receipt.write_text(json.dumps(result, indent=1, sort_keys=True) + '\n', encoding='utf-8')
    print(f"live Studio: {result['url']}")
    print(f"modes: {', '.join(result['modes'])}")
    for problem in result['problems'][:50]:
        print(f'problem: {problem}', file=sys.stderr)
    if len(result['problems']) > 50:
        print(f"problem: ... {len(result['problems']) - 50} more", file=sys.stderr)
    print('clean' if result['clean'] else f"refused: {len(result['problems'])} problems")
    return 0 if result['clean'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
