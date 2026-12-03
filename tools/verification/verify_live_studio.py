#!/usr/bin/env python3
"""Post-deploy check: drive the LIVE public Studio in headless Chromium, end to end.

Loads ``watch.html`` and confirms it fetches the manifest; opens one preset composition
(four panels) by its canonical link, turns sound on and confirms every panel presents
new video frames, has its audio graph bound and puts a signal on its graph; switches
each play mode and confirms each one plays its own panels; and reports any console
error or failed request. Exits non-zero on failure, printing the browser diagnostics
gathered up to that point.

Documented in docs/LAUNCH.md as the post-deploy check. Run against the live site::

    python3 -m tools.verification.verify_live_studio

or against a locally staged site for testing (the path is kept, so a site staged
under a sub-path is checked there and not at the host root)::

    python3 -m tools.verification.verify_live_studio --url http://127.0.0.1:PORT/staging/

Requires Python Playwright with a Chromium (``PORTVS_BROWSER_EXECUTABLE`` or one on
PATH). Nothing is uploaded or deployed; the check is read-only.

The Studio page is served with ``script-src 'self'``, so string predicates are
polled through ``page.evaluate`` (which the CSP allows) rather than through
Playwright's ``wait_for_function`` (which it blocks as unsafe-eval).
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
from pathlib import Path
from typing import Any, Iterable

from simvltanea.browser import PUBLIC_SITE_URL, silent_launch
from tools.verification.verify_library_playback import browser_executable

LIVE_URL = PUBLIC_SITE_URL  # https://loop-compositor-studio.pages.dev/
WATCH = 'watch.html'
SETTLE_MS = 60000
PANELS = 4
# One preset composition, opened by its canonical link. The "unison" starting point:
# four loops of the same length playing in unison (browser_starting_points).
STARTING_POINT_SEARCH = 'seed=1&rv=2&mix=s59.92.105.139&seconds=134&evolve=0'
# A panel's graph carries a signal once its analyser has seen a sample this far from zero.
SIGNAL_FLOOR = 1e-4

# The play modes (browser.play.js PRESET_TABLE). Kept in step with the port;
# the check also reads them from the page when it can.
PLAY_MODES = (
    'random', 'chronological', 'reverse_chronological', 'oldest_meets_newest',
    'newest_meets_oldest', 'round_clips', 'round_tags', 'opposites',
    'city_vs_nature', 'near_vs_far', 'drift', 'sticky', 'magnetic',
    'calm_to_intense', 'dark_to_light', 'rainbow', 'polyrhythm', 'phasing',
)

# The order axes a simvltanea.public-demo/1 library never gives the Studio: the
# manifest carries no capture time or picture analysis, and the Studio's library
# record (browser.play.js libraryRecord) passes only tags and orientation to a play
# mode. A mode ordered on one of these refuses on every deployed library and the
# Studio plays its random roll and says so. That refusal, with its exact message,
# is the only one the check accepts; it is listed in the report as a refused mode,
# never counted as the mode playing. Any other refusal fails the check.
ABSENT_LIBRARY_AXES = frozenset({'captured_at', 'motion', 'luma', 'hue'})
ABSENT_AXIS_REFUSAL = re.compile(r'^need \d+ clips with a value on order\.axis=(\w+), have 0;')


class LiveStudioError(RuntimeError):
    """The live Studio check could not be completed.

    ``problems`` holds the browser diagnostics (console errors, page errors, failed
    requests) gathered before the failure, so they are reported with it.
    """

    def __init__(self, message: str, problems: Iterable[str] = ()):
        super().__init__(message)
        self.problems = list(problems)


def refusal_is_absent_axis(refusal: str | None) -> str | None:
    """The absent library axis a mode refusal names, or None for any other refusal."""
    if not refusal:
        return None
    match = ABSENT_AXIS_REFUSAL.match(refusal)
    if match and match.group(1) in ABSENT_LIBRARY_AXES:
        return match.group(1)
    return None


# Bound once per page: an analyser on each panel's own gain node (after its filter,
# pan and level) and one on the master input every panel feeds. An analyser has no
# output, so it listens without changing what is heard. Returns, per panel, whether
# a binding exists and the largest sample seen so far on it.
AUDIO_PROBE = '''() => {
  const r = compositionRuntime, context = r.audio && r.audio.context;
  if (!context) return null;
  const probe = window.__liveStudioAudioProbe || (window.__liveStudioAudioProbe = {nodes: new Map(), peaks: new Map()});
  const listen = (key, node) => {
    let analyser = probe.nodes.get(key);
    if (!analyser) {
      analyser = context.createAnalyser(); analyser.fftSize = 2048; node.connect(analyser);
      probe.nodes.set(key, analyser);
    }
    const samples = new Float32Array(analyser.fftSize); analyser.getFloatTimeDomainData(samples);
    let peak = probe.peaks.get(key) || 0;
    for (const value of samples) peak = Math.max(peak, Math.abs(value));
    probe.peaks.set(key, peak);
    return peak;
  };
  const panels = [...r.nodes.values()].map(n => {
    const binding = n.audio, asset = n.item && n.item.asset;
    return {id: n.id, bound: Boolean(binding && binding.gain && binding.source),
      peak: binding && binding.gain ? listen(binding.gain, binding.gain) : 0,
      hasAudio: asset && typeof asset.has_audio === 'boolean' ? asset.has_audio : null,
      muted: n.media.muted, audioBytes: n.media.webkitAudioDecodedByteCount || 0};
  });
  const master = r.audio.input ? listen(r.audio.input, r.audio.input) : 0;
  return {state: context.state, enabled: r.audio.enabled, master, panels};
}'''


class Visit:
    """One browser context on the Studio, recording every error and request it makes.

    Problems go into the caller's ``problems`` list, so nothing gathered is lost when
    the page never becomes a Studio or a later check raises.
    """

    def __init__(self, browser, root: str, path: str, problems: list[str]):
        self.context = browser.new_context(viewport={'width': 1280, 'height': 720})
        self.page = self.context.new_page()
        self.requests: list[str] = []
        self.problems = problems
        page = self.page
        page.on('request', lambda request: self.requests.append(request.url))
        page.on('pageerror', lambda error: self.problems.append(f'page error: {error}'))
        page.on('console', lambda message: message.type == 'error' and
                self.problems.append(f'console error: {message.text}'))
        page.on('requestfailed', lambda request: self.failed(request))
        page.on('response', lambda response: response.status >= 400 and
                self.problems.append(f'HTTP {response.status}: {response.url}'))
        self.open(root + path)

    def open(self, url: str) -> None:
        self.page.goto(url)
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

    def settled(self) -> dict:
        """Wait until the requested roll itself is on screen, then return the snapshot.

        On a slow connection the Studio first plays a smaller provisional selection of
        the clips that have arrived (``snapshot().provisional``) and brings in the
        requested roll once the rest load; a selection still being launched reports
        ``pendingSelection``. Neither is the composition the address asked for, so no
        panel count is read from it.
        """
        self.wait_for('() => { const s = SimvltaneaStudio.snapshot(); '
                      'return !s.provisional && !s.pendingSelection && s.panels > 0 && '
                      'compositionRuntime.nodes.size === s.panels; }')
        return self.snapshot()

    def wait_for_library(self) -> None:
        """The manifest has been fetched and the public library is playing."""
        self.wait_for(
            '() => { const s = SimvltaneaStudio.snapshot(); '
            'return s.source === "library" && s.library && s.library.clips > 0; }')

    def runtime(self) -> dict:
        return self.page.evaluate('''() => {
          const r = compositionRuntime;
          return {running: r.running,
            panels: [...r.nodes.values()].map(n => ({id: n.id, asset: n.item.asset ? n.item.asset.id : null,
              logical: n.item.name, time: n.media.currentTime, duration: n.media.duration,
              ready: n.media.readyState, paused: n.media.paused,
              frames: n.decoded ? n.decoded.presentedFrames : null}))
          } }''')

    def playing(self, count: int) -> dict:
        """Wait until exactly ``count`` panels are playing with decoded frames."""
        self.wait_for(
            f'(() => {{ const r = compositionRuntime; return r.error || (r.running && '
            f'r.nodes.size === {count} && [...r.nodes.values()].every(n => !n.busy && n.media && '
            f'n.media.readyState >= 2 && !n.media.paused && n.media.currentTime > 0)); }})()')
        error = self.page.evaluate('compositionRuntime.error && String(compositionRuntime.error)')
        if error:
            raise LiveStudioError(f'runtime error: {error}')
        return self.runtime()

    def advancing(self, timeout_ms: int = SETTLE_MS) -> None:
        """Every panel presents new video frames, not only a moving media clock.

        Reads ``presentedFrames`` from each panel's latest ``requestVideoFrameCallback``
        metadata (``node.decoded`` in browser.live.js) and waits for it to change on
        every panel. A frozen panel keeps its count however its clock moves, including
        across a loop wrap; the count is the browser's own, so a callback missed under
        load does not hide frames that were presented.
        """
        before = {panel['id']: panel['frames'] for panel in self.runtime()['panels']}
        before_json = json.dumps(before)
        self.wait_for(
            f'(() => {{ const before = {before_json}; return '
            f'[...compositionRuntime.nodes.values()].every(n => n.decoded && '
            f'Number.isFinite(n.decoded.presentedFrames) && n.decoded.presentedFrames !== before[n.id]); }})()',
            timeout_ms)

    def sound_on(self) -> None:
        """Turn sound on with the keyboard (a user gesture) and wait for a running context."""
        if self.snapshot().get('sound') != 'on':
            self.page.keyboard.press(' ')
        self.wait_for('() => SimvltaneaStudio.snapshot().sound === "on" && compositionRuntime.audio.enabled && '
                      'compositionRuntime.audio.context.state === "running"')

    def audio(self, count: int, timeout_ms: int = SETTLE_MS) -> dict:
        """Every panel's graph is bound and carries a signal; the master input does too.

        A panel whose clip the manifest marks ``has_audio: false`` must still be bound
        but is not expected to carry a signal. Every other panel must be unmuted and
        carry one.
        """
        deadline = time.monotonic() + timeout_ms / 1000.0
        while True:
            probe = self.page.evaluate(AUDIO_PROBE)
            failures = audio_failures(probe, count)
            if not failures:
                return probe
            if time.monotonic() > deadline:
                raise LiveStudioError('audio graphs are not connected and sounding: ' + '; '.join(failures))
            time.sleep(0.25)

    def close(self) -> None:
        self.context.close()


def audio_failures(probe: dict | None, count: int) -> list[str]:
    """What is wrong with the audio probe's reading, or nothing when every graph sounds."""
    if not probe:
        return ['no audio context']
    failures = []
    if probe['state'] != 'running' or not probe['enabled']:
        failures.append(f"audio context {probe['state']} (enabled={probe['enabled']})")
    panels = probe['panels']
    if len(panels) != count:
        failures.append(f'{len(panels)} panels, expected {count}')
    sounding = [panel for panel in panels if panel['hasAudio'] is not False]
    for panel in panels:
        if not panel['bound']:
            failures.append(f"panel {panel['id']} has no audio binding")
    for panel in sounding:
        # Every panel opens unmuted; only a visitor's own per-panel mute sets it, and the
        # check never mutes one, so a muted panel with sound is a broken starting point.
        if panel['muted']:
            failures.append(f"panel {panel['id']} is muted")
    for panel in sounding:
        if panel['audioBytes'] <= 0:
            failures.append(f"panel {panel['id']} decoded no audio")
        if panel['peak'] <= SIGNAL_FLOOR:
            failures.append(f"panel {panel['id']} graph is silent (peak {panel['peak']:.2g})")
    if sounding and probe['master'] <= SIGNAL_FLOOR:
        failures.append(f"master input is silent (peak {probe['master']:.2g})")
    return failures


def modes_from_page(page) -> list[str]:
    """The play modes the page knows, or the built-in list when the port is not exposed."""
    try:
        modes = page.evaluate('window.SimvltaneaPlay && window.SimvltaneaPlay.MODES')
        if isinstance(modes, list) and modes:
            return [str(m) for m in modes]
    except Exception:
        pass
    return list(PLAY_MODES)


def check_load(visit: Visit) -> None:
    """Confirm the Studio loads and fetches its manifest into a public library."""
    visit.wait_for_library()
    snapshot = visit.snapshot()
    library = snapshot.get('library') or {}
    if not library.get('clips'):
        raise LiveStudioError(f'manifest fetched but no library clips (library={library!r})')
    if not any(url.endswith('/library/manifest.json') for url in visit.requests):
        raise LiveStudioError('watch.html never fetched library/manifest.json')


def open_starting_point(visit: Visit, root: str) -> None:
    """Open one preset composition by its canonical link: four panels, playing, with sound."""
    visit.open(root + WATCH + '?' + STARTING_POINT_SEARCH + '#watch')
    snapshot = visit.settled()
    if snapshot.get('panels') != PANELS:
        raise LiveStudioError(f'starting point did not open {PANELS} panels (panels={snapshot.get("panels")!r})')
    if not snapshot.get('selection') or len(snapshot['selection']) != PANELS:
        raise LiveStudioError(f'starting point did not select {PANELS} clips ({snapshot.get("selection")!r})')
    visit.sound_on()
    runtime = visit.playing(PANELS)
    if not runtime['running']:
        raise LiveStudioError('starting point composition is not running')
    visit.audio(PANELS)
    visit.advancing()


def switch_modes(visit: Visit, root: str, modes: list[str]) -> dict[str, str]:
    """Open each play mode in turn; each must adopt the mode and play its panels.

    Returns the modes refused for an absent library axis, with the Studio's reason.
    """
    before_errors = len(visit.problems)
    refused: dict[str, str] = {}
    for mode in modes:
        visit.open(root + WATCH + f'?mode={mode}&loop=forward&evolve=0')
        snapshot = visit.settled()
        refusal = snapshot.get('modeRefusal')
        if snapshot.get('mode') != mode:
            raise LiveStudioError(f'play mode {mode} not active (mode={snapshot.get("mode")!r}, '
                                  f'refusal={refusal!r})')
        if refusal:
            if not refusal_is_absent_axis(refusal):
                raise LiveStudioError(f'play mode {mode} refused and fell back to a random roll: {refusal}')
            refused[mode] = refusal
        runtime = visit.playing(snapshot['panels'])
        if not runtime['running']:
            raise LiveStudioError(f'play mode {mode} is not running')
        visit.advancing()
    if len(visit.problems) != before_errors:
        raise LiveStudioError(f'errors appeared while switching play modes: {visit.problems[before_errors:]}')
    return refused


def site_root(url: str) -> str:
    """The site root as given, path kept, always ending in a slash."""
    return url if url.endswith('/') else url + '/'


def verify_live_studio(url: str = LIVE_URL) -> dict[str, Any]:
    """Run the full live Studio journey; return a report dict.

    Raises LiveStudioError on failure, carrying every browser problem gathered so far.
    """
    root = site_root(url)
    problems: list[str] = []
    modes = list(PLAY_MODES)
    refused: dict[str, str] = {}
    try:
        executable = browser_executable()
        from playwright.sync_api import sync_playwright
        pw = sync_playwright().start()
        try:
            browser = silent_launch(pw.chromium, executable_path=executable, headless=True,
                                    args=['--no-sandbox', '--disable-dev-shm-usage'])
            try:
                visit = Visit(browser, root, WATCH, problems)
                try:
                    check_load(visit)
                    modes = modes_from_page(visit.page)
                    open_starting_point(visit, root)
                    refused = switch_modes(visit, root, modes)
                finally:
                    visit.close()
            finally:
                browser.close()
        finally:
            pw.stop()
    except LiveStudioError as error:
        raise LiveStudioError(str(error), problems) from error
    except Exception as error:  # browser / network failure is a failed check
        raise LiveStudioError(f'{type(error).__name__}: {error}', problems) from error
    return {'url': root, 'checked_at': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()),
            'modes': modes, 'refused_modes': refused, 'problems': list(problems), 'clean': not problems}


def print_problems(problems: list[str]) -> None:
    for problem in problems[:50]:
        print(f'problem: {problem}', file=sys.stderr)
    if len(problems) > 50:
        print(f'problem: ... {len(problems) - 50} more', file=sys.stderr)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--url', default=LIVE_URL, help=f'live site root (default {LIVE_URL})')
    parser.add_argument('--receipt', help='write the JSON report here')
    args = parser.parse_args(argv)
    try:
        result = verify_live_studio(args.url)
    except LiveStudioError as error:
        print_problems(error.problems)
        print(f'refused: {error}', file=sys.stderr)
        return 2
    if args.receipt:
        receipt = Path(args.receipt)
        receipt.parent.mkdir(parents=True, exist_ok=True)
        receipt.write_text(json.dumps(result, indent=1, sort_keys=True) + '\n', encoding='utf-8')
    print(f"live Studio: {result['url']}")
    print(f"modes: {', '.join(result['modes'])}")
    for mode, reason in result['refused_modes'].items():
        print(f'mode refused for missing library data (Studio played its random roll): {mode}: {reason}')
    print_problems(result['problems'])
    print('clean' if result['clean'] else f"refused: {len(result['problems'])} problems")
    return 0 if result['clean'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
