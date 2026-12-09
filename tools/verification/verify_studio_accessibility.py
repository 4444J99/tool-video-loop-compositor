#!/usr/bin/env python3
"""Keyboard and screen-reader audit of the staged Studio in headless Chromium (issue 220).

The Studio (``watch.html``) is staged with ``stage_studio``, served on 127.0.0.1 and opened at a fixed
``?seed=`` in a silent headless Chromium. The audit reads Chromium's own accessibility tree (over the
DevTools protocol) and the page's computed styles, and fails on:

* **names and states**: an interactive control, dialog, toolbar, group or region with no accessible name (or a
  name with no letter or digit, such as a bare ``×``), one hidden from screen readers, a radio without a
  checked state, an ``aria-pressed`` toggle without a pressed state, a slider without a value, a popup button
  without ``aria-expanded`` and ``aria-controls``; any reference to a missing id; duplicate ids; no language,
  title, single ``h1`` or ``main``;
* **focus order**: Tab must visit exactly the tab stops the page offers, once each, in document order, with
  no positive ``tabindex``; the regions they sit in must come in reading order (top to bottom, then left to
  right) and a toolbar's controls left to right (a wrapping toolbar row by row); Shift+Tab must visit the same stops in reverse;
* **focus visible**: every stop shows a ``:focus-visible`` ring at least 2 px wide (or a box shadow) that
  keeps 3:1 against what is around it, on screen and not faded out;
* **contrast**: every rendered text run keeps 4.5:1 (3:1 when large) and every icon-only control 3:1. Where
  the moving picture shows through translucent chrome, the picture is taken as white and as black and both
  must pass. Disabled controls are exempt, as WCAG allows;
* **announcements**: each live change a visitor makes (play or pause, shuffle, more or fewer panels, layout,
  hold, filters, next clip in a panel, a panel tapped for a new clip, mute a panel, sound, calm mode) must
  put text into a polite live region; nothing may be ``aria-live=assertive`` or ``role=alert``;
* **traps**: Tab cycles back to where it began; each dialog (keys, filter settings, your library,
  compositions, export, clocking) opens from the keyboard with focus inside it, keeps its stops named and visible, and
  closes on Esc with focus back on the control that opened it.

States audited: the first visit (welcome card and flashing notice) and the field after the card is dismissed,
each at 1280×720 and at a 390×844 phone, and each dialog at 1280×720; the cycle display (D) of a clocked
composition, which must not sit in a live region; the trouble panel, with the layouts request failed, which must
take focus on Try again; and the device check page and the 404 page, each at both sizes. An iframe is one tab
stop (the device check frames the Studio, audited on its own). Working offline shows nothing beyond the polite
toast, which the announcements already cover. The first-visit column may lead the
focus order at every size, as ``docs/authoring/BROWSER_STUDIO.md`` promises, though on a phone it sits below
the page toolbar; every other region keeps to reading order.

**Public pages (#373).** Every page of the built site outside the Studio (the Iterations catalog, each version's
replay page, and any page added later: the site is walked, not listed) is then audited on its own, at both sizes in
a light and a dark colour scheme: the checks above, plus ``StudioAccessibilityAudit.structure()`` (every image has
alt text, headings start at h1 and never skip a level, one main landmark and every word inside a landmark, link
names that say where they go) and, under ``prefers-reduced-motion: reduce``, nothing moving. Any violation fails.
``--site DIR`` audits an already built site instead of building one.

The report is JSON with sorted keys and no timings, ports or paths, so the same Studio gives the same bytes.

Run:   python3 -m tools.verification.verify_studio_accessibility [--json]
Exit:  0 passed, 1 a check failed, 2 the Studio or browser could not be prepared.
"""
from __future__ import annotations

import argparse
import contextlib
import functools
import http.server
import json
import re
import shutil
import sys
import threading
import time
from pathlib import Path
from typing import Any, Callable, Iterator

from simvltanea.browser import silent_launch, stage_studio
from simvltanea.paths import WORK_DIR
from tools.publishing.launch_files import NOT_FOUND_FILE, not_found_html
from tools.publishing.page_previews import public_pages
from tools.verification.studio_accessibility_audit import SCRIPT as AUDIT_SCRIPT
from tools.verification.verify_library_playback import Unprepared, browser_executable

ROOT = WORK_DIR / 'studio-accessibility'
SCHEMA = 'simvltanea.studio-accessibility/1'
PUBLIC_SCHEMA = 'simvltanea.public-pages-accessibility/1'
SCHEMES = ('light', 'dark')
QUERY = '?seed=5'
DESKTOP = {'width': 1280, 'height': 720}
PHONE = {'width': 390, 'height': 844}
READY = ('() => window.SimvltaneaStudio && SimvltaneaStudio.snapshot && window.compositionRuntime && '
         'SimvltaneaStudio.snapshot().seed !== null')
# A name a person can say: at least one letter or digit (a bare "×" or "☷" is not a name).
SAYABLE = re.compile(r'[^\W_]', re.UNICODE)
NAMED_CONTAINERS = {'dialog', 'alertdialog', 'toolbar', 'group', 'radiogroup', 'region', 'progressbar'}
DIALOGS = (('#help', '#about'), ('#filter-tune', '#filter-settings'), ('#library-open', '#library'),
           ('#compositions-open', '#compositions'), ('#export', '#export-settings'), ('#clocking-open', '#clocking-settings'))
# Each live change a visitor makes, as the key that makes it (the help overlay lists these keys).
ANNOUNCED_KEYS = (('play or pause', 'Space'), ('shuffle', 'r'), ('more panels', 'ArrowRight'),
                  ('fewer panels', 'ArrowLeft'), ('layout', 'l'), ('hold changes', 'h'), ('filters', 'e'),
                  ('next clip in a panel', 'n'), ('mute a panel', 'x'), ('sound', 'm'), ('calm mode', 'c'),
                  ('cycle display', 'd'))
ANNOUNCE_TIMEOUT_MS = 3000
FIRST_VISIT_LAYER = '#first-screen'
PARTS = ('first_visit', 'field', 'dialogs', 'cycles', 'trouble', 'pages', 'announcements')
# The other pages the site serves beside the Studio: the device check (#231) and the page for a missing path (#227).
PAGES = ('check.html', '404.html')
# The request whose failure leaves nothing to play, so the Studio shows its trouble panel (#212).
LAYOUTS = '**/layouts.json'
# The most stops Tab may take inside one framed page before it leaves it.
FRAME_STOPS = 200
# A clocked composition, so the cycle display has a row (bar, ratio, cycles) for every panel to audit.
CLOCKED_QUERY = QUERY + '&clock=sync&ratios=1,3/2,2'


class AuditSetupError(RuntimeError):
    """The Studio or the browser could not be prepared."""


class QuietHandler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


@contextlib.contextmanager
def served(directory: Path) -> Iterator[str]:
    server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), functools.partial(QuietHandler, directory=str(directory)))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f'http://127.0.0.1:{server.server_port}'
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


# Whether #cycles sits in, or holds, a live region: an explicit aria-live other than "off", or a role or element
# that is one implicitly (status, log and alert; <output> is a status). An explicit aria-live="off" wins.
CYCLES_LIVE = """() => {
  const implicit = node => ['status', 'log', 'alert'].includes((node.getAttribute('role') || '').trim().split(/\\s+/)[0])
    || node.tagName === 'OUTPUT';
  const live = node => node.hasAttribute('aria-live') ? node.getAttribute('aria-live').trim() !== 'off' : implicit(node);
  const cycles = document.querySelector('#cycles');
  // The nearest explicit aria-live decides what #cycles inherits: an "off" stops the search up the tree.
  for (let node = cycles; node && node.nodeType === 1; node = node.parentElement) {
    if (node.hasAttribute('aria-live')) { if (live(node)) return true; break; }
    if (implicit(node)) return true;
  }
  return [...cycles.querySelectorAll('*')].some(live);
}"""
# Keys that open a dialog or an overlay when the Studio can play; behind the trouble panel they must do nothing.
TROUBLE_KEYS = ('g', 's', 'o', 't', 'v', '?')


class Audit:
    """One audit run: a browser, the served Studio, and the violations found so far."""

    def __init__(self, browser: Any, url: str):
        self.browser = browser
        self.url = url
        self.violations: list[str] = []
        self.states: dict[str, dict] = {}
        self.script = AUDIT_SCRIPT

    def fail(self, state: str, message: str) -> None:
        self.violations.append(f'{state}: {message}')

    # ---- pages -------------------------------------------------------------------------------------------

    def new_page(self, viewport: dict, color_scheme: str = 'no-preference', reduced_motion: str = 'no-preference') -> Any:
        context = self.browser.new_context(viewport=viewport, reduced_motion=reduced_motion, color_scheme=color_scheme)
        page = context.new_page()
        page.errors = []
        page.on('pageerror', lambda error: page.errors.append(str(error)))
        page.add_init_script(self.script)
        return page

    def open(self, viewport: dict, welcome: bool, query: str = QUERY) -> Any:
        page = self.new_page(viewport)
        if not welcome:
            page.add_init_script("try { localStorage.setItem('simvltanea.welcome', 'seen'); } catch (error) {}")
        page.goto(self.url + query)
        page.wait_for_function(READY, timeout=60000)
        # The audit is about the controls, not the pictures: wait for the chrome to be rendered.
        page.wait_for_function("() => document.querySelectorAll('#families [role=radio]').length > 0", timeout=60000)
        return page

    def close(self, page: Any, state: str) -> None:
        for error in page.errors:
            self.fail(state, f'page error: {error}')
        page.context.close()

    def wake(self, page: Any) -> None:
        """Bring the faded chrome back the way a person does, without clicking anything."""
        page.mouse.move(3, 3)
        page.mouse.move(6, 6)
        page.wait_for_function("() => !document.querySelector('#studio').classList.contains('idle')")
        page.wait_for_timeout(300)

    # ---- names and states --------------------------------------------------------------------------------

    def names(self, page: Any, state: str) -> int:
        for problem in page.evaluate('StudioAccessibilityAudit.references()'):
            self.fail(state, problem)
        entries = page.evaluate('StudioAccessibilityAudit.mark()')
        cdp = page.context.new_cdp_session(page)
        try:
            document = cdp.send('DOM.getDocument', {'depth': -1})
            node_ids = cdp.send('DOM.querySelectorAll', {'nodeId': document['root']['nodeId'],
                                                         'selector': '[data-a11y-audit]'})['nodeIds']
            tree = {}
            for node_id in node_ids:
                node = cdp.send('DOM.describeNode', {'nodeId': node_id})['node']
                attributes = dict(zip(node['attributes'][::2], node['attributes'][1::2]))
                ax = cdp.send('Accessibility.getPartialAXTree', {'backendNodeId': node['backendNodeId'],
                                                                 'fetchRelatives': False})['nodes']
                tree[int(attributes['data-a11y-audit'])] = ax[0] if ax else {'ignored': True}
        finally:
            cdp.detach()
            page.evaluate('StudioAccessibilityAudit.unmark()')
        for index, entry in enumerate(entries):
            self.check_node(state, entry, tree.get(index, {'ignored': True}))
        return len(entries)

    def check_node(self, state: str, entry: dict, ax: dict) -> None:
        key = entry['key']
        if entry['hidden'] and not entry['focusable']:
            return
        role = (ax.get('role') or {}).get('value', '')
        name = str((ax.get('name') or {}).get('value', '')).strip()
        properties = {item['name']: item.get('value', {}).get('value') for item in ax.get('properties', [])}
        if ax.get('ignored'):
            self.fail(state, f'{key} is hidden from screen readers')
            return
        needs_name = entry['interactive'] or role in NAMED_CONTAINERS
        if needs_name and not SAYABLE.search(name):
            self.fail(state, f'{key} ({role}) has no accessible name' + (f' (only "{name}")' if name else ''))
        # Chromium reports an unchecked state even when a custom radio says nothing, so its attribute is read too.
        checkable = {'radio', 'checkbox', 'switch', 'menuitemradio', 'menuitemcheckbox'}
        if role in checkable and ('checked' not in properties or (
                entry['role'] in checkable and entry['tag'] != 'input' and entry['checked'] not in {'true', 'false', 'mixed'})):
            self.fail(state, f'{key} ({role}) exposes no checked state')
        if entry['pressed'] is not None and 'pressed' not in properties:
            self.fail(state, f'{key} has aria-pressed but exposes no pressed state')
        if role == 'slider' and not str((ax.get('value') or {}).get('value', '')).strip():
            self.fail(state, f'{key} (slider) exposes no value')
        if entry['haspopup'] and (entry['expanded'] is None or not entry['controls']):
            self.fail(state, f'{key} opens a popup but has no aria-expanded and aria-controls')

    # ---- contrast ----------------------------------------------------------------------------------------

    def contrast(self, page: Any, state: str) -> int:
        results = page.evaluate('StudioAccessibilityAudit.contrast()')
        for result in results:
            if 'unmeasured' in result:
                self.fail(state, f"{result['key']} {result['kind']} contrast cannot be measured ({result['unmeasured']})")
            elif result['ratio'] < result['needed']:
                self.fail(state, f"{result['key']} {result['kind']} contrast {result['ratio']:.2f}:1 is below "
                                 f"{result['needed']}:1")
        return len(results)

    # ---- focus -------------------------------------------------------------------------------------------

    def settled_focus(self, page: Any) -> dict:
        """The focused element once a fade-in it started has finished (the chrome returns on focus)."""
        deadline = time.monotonic() + 1.0
        while True:
            info = page.evaluate('StudioAccessibilityAudit.focused()')
            if info['key'] == 'body' or info['opacity'] >= 0.9 or time.monotonic() > deadline:
                return info
            page.wait_for_timeout(50)

    def cycle(self, page: Any, key: str, expected: list[str]) -> tuple[list[str], dict[str, dict]]:
        """Press ``key`` until focus comes back to a stop it already visited; return the stops in order."""
        order: list[str] = []
        seen: dict[str, dict] = {}
        outside = 0
        # Tab walks through every stop of a framed page before it leaves the frame.
        frames = page.evaluate("() => document.querySelectorAll('iframe').length")
        for _ in range(2 * len(expected) + 6 + FRAME_STOPS * frames):
            page.keyboard.press(key)
            info = self.settled_focus(page)
            if info.get('frame') and order and order[-1] == info['key']:
                continue  # still inside the framed page
            if info['key'] == 'body':
                outside += 1
                if outside > 2:
                    break
                continue
            outside = 0
            if info['key'] in seen:
                start = order.index(info['key'])
                return order[start:] + order[:start], seen
            order.append(info['key'])
            seen[info['key']] = info
        return order, seen

    def focus_order(self, page: Any, state: str, start: str | None = None, reading_order: bool = True) -> list[str]:
        expected = page.evaluate('StudioAccessibilityAudit.tabbable()')
        if not expected:
            self.fail(state, 'nothing can be reached with Tab')
            return []
        if start:
            page.focus(start)
        else:
            page.evaluate('document.activeElement && document.activeElement.blur()')
        forward, seen = self.cycle(page, 'Tab', expected)
        # Chromium also stops on a dialog that scrolls, so its content can be scrolled from the keyboard.
        scrollers = set(page.evaluate("() => [...document.querySelectorAll('dialog[open],[role=dialog]:not([hidden])')]"
                                      ".filter(d => d.scrollHeight > d.clientHeight).map(StudioAccessibilityAudit.describe)"))
        stops = forward
        forward = [key for key in forward if key not in scrollers]
        if not forward or forward[0] not in expected:
            self.fail(state, f'Tab did not return to where it began (focus trapped or lost): {forward}')
            return forward
        rotation = expected.index(forward[0])
        expected_cycle = expected[rotation:] + expected[:rotation]
        if forward != expected_cycle:
            missing = [key for key in expected if key not in forward]
            extra = [key for key in forward if key not in expected]
            self.fail(state, f'Tab order {forward} is not the document order {expected_cycle}'
                             + (f'; never reached {missing}' if missing else '') + (f'; reached unexpected {extra}' if extra else ''))
        backward, _ = self.cycle(page, 'Shift+Tab', expected)
        backward = [key for key in backward if key not in scrollers]
        if backward and sorted(backward) == sorted(forward):
            at = forward.index(backward[0])
            reverse = list(reversed(forward[:at + 1])) + list(reversed(forward[at + 1:]))
            if backward != reverse:
                self.fail(state, f'Shift+Tab order {backward} is not the reverse of Tab {forward}')
        else:
            self.fail(state, f'Shift+Tab reached {backward}, not the Tab stops {forward}')
        for key in stops:
            info = seen[key]
            if info.get('frame'):
                continue  # the framed page shows its own rings, audited on its own
            if not (info['ring'] and info['focusVisible']):
                self.fail(state, f'{key} shows no focus ring')
            if info['ringRatio'] is not None and info['ringRatio'] < 3:
                self.fail(state, f"{key} focus ring contrast {info['ringRatio']:.2f}:1 is below 3:1")
            if not info['inView']:
                self.fail(state, f'{key} is focused off screen')
            if info['opacity'] < 0.9:
                self.fail(state, f"{key} is focused while faded out (opacity {info['opacity']})")
        if reading_order:
            self.reading_order(page, state, forward, expected)
        return forward

    def reading_order(self, page: Any, state: str, forward: list[str], expected: list[str]) -> None:
        """Regions in reading order, a toolbar's controls left to right (stops counted from the document start)."""
        geometry = page.evaluate('keys => StudioAccessibilityAudit.geometry(keys)', expected)
        layers: list[tuple[str, dict]] = []
        for key in expected:
            place = geometry.get(key)
            if place and (not layers or layers[-1][0] != place['layer']):
                layers.append((place['layer'], place['layerBox']))
        # The first-visit column may lead at every size, as BROWSER_STUDIO.md promises ("the card is the first
        # tab stop"); on a phone it sits below the page toolbar. Every other region keeps to reading order.
        if layers and layers[0][0] == FIRST_VISIT_LAYER:
            layers = layers[1:]
        for (first, a), (second, b) in zip(layers, layers[1:]):
            if before(b, a):
                self.fail(state, f'focus reaches {second} after {first}, but {second} comes first on screen')
        for one, two in zip(expected, expected[1:]):
            p, q = geometry.get(one), geometry.get(two)
            # A toolbar that wraps (the bottom dock on a phone) reads left to right, then on to the next row.
            next_row = q and p and q['box']['top'] >= p['box']['bottom']
            if p and q and p['toolbar'] and p['region'] == q['region'] and q['box']['left'] < p['box']['left'] \
                    and not next_row:
                self.fail(state, f"in {p['region']} focus moves from {one} left to {two}")

    # ---- states ------------------------------------------------------------------------------------------

    def audit_state(self, page: Any, state: str, focus: bool = True, start: str | None = None,
                    reading_order: bool = True) -> None:
        record = {'named': self.names(page, state), 'contrast_checked': self.contrast(page, state)}
        if focus:
            record['tab_order'] = self.focus_order(page, state, start=start, reading_order=reading_order)
        self.states[state] = record

    def first_visit(self) -> None:
        page = self.open(DESKTOP, welcome=True)
        state = 'first visit 1280x720'
        if not page.is_visible('#welcome'):
            self.fail(state, 'the welcome card did not show')
        self.audit_state(page, state)
        self.close(page, state)
        page = self.open(PHONE, welcome=True)
        state = 'first visit 390x844'
        self.audit_state(page, state)
        self.close(page, state)

    def field(self) -> None:
        for viewport in (DESKTOP, PHONE):
            page = self.open(viewport, welcome=False)
            state = f"field {viewport['width']}x{viewport['height']}"
            self.wake(page)
            self.audit_state(page, state)
            self.close(page, state)

    def check_dialog(self, page: Any, opener: str, target: str) -> None:
        """Open ``target`` from the keyboard on ``opener``, audit it, close it with Esc and check where focus lands."""
        state = f'dialog {target}'
        if not page.is_visible(opener) or page.is_disabled(opener):
            self.fail(state, f'{opener} cannot be used to open {target}')
            return
        page.focus(opener)
        page.keyboard.press('Enter')
        try:
            page.wait_for_function('t => { const d = document.querySelector(t); return d && '
                                   '(d.open || !d.hidden) && d.contains(document.activeElement); }',
                                   arg=target, timeout=5000)
        except Exception:  # noqa: BLE001 - reported as a violation, the audit carries on
            self.fail(state, f'opening {target} from the keyboard did not move focus into it')
            page.keyboard.press('Escape')
            return
        if page.get_attribute(opener, 'aria-expanded') != 'true':
            self.fail(state, f'{opener} does not say its dialog is expanded')
        modal = page.evaluate('t => document.querySelector(t).matches(":modal")', target)
        # A dialog that is not modal lets Tab move on through the page, which the page states cover.
        self.audit_state(page, state, focus=modal, reading_order=False)
        page.keyboard.press('Escape')
        try:
            page.wait_for_function('t => { const d = document.querySelector(t); return d.tagName === "DIALOG" ? '
                                   '!d.open : d.hidden; }', arg=target, timeout=5000)
        except Exception:  # noqa: BLE001
            self.fail(state, f'Esc does not close {target}')
            return
        back = page.evaluate('StudioAccessibilityAudit.focused().key')
        if back != opener:
            self.fail(state, f'closing {target} left focus on {back}, not {opener}')
        try:
            page.wait_for_function('o => document.querySelector(o).getAttribute("aria-expanded") === "false"',
                                   arg=opener, timeout=2000)
        except Exception:  # noqa: BLE001
            self.fail(state, f'{opener} still says its dialog is expanded')

    def dialogs(self) -> None:
        page = self.open(DESKTOP, welcome=False)
        self.wake(page)
        for opener, target in DIALOGS:
            self.check_dialog(page, opener, target)
        self.close(page, 'dialogs')

    def cycles(self) -> None:
        """The cycle display (D): a named region over the moving picture whose text keeps its contrast. It redraws
        many times a second, so it is not a live region; turning it on or off is announced (see ANNOUNCED_KEYS)."""
        for viewport in (DESKTOP, PHONE):
            page = self.open(viewport, welcome=False, query=CLOCKED_QUERY)
            state = f"cycle display {viewport['width']}x{viewport['height']}"
            self.wake(page)
            page.evaluate('document.activeElement && document.activeElement.blur()')
            page.keyboard.press('d')
            try:
                page.wait_for_function("() => { const c = document.querySelector('#cycles'); "
                                       "return !c.hidden && c.querySelectorAll('li').length > 0; }", timeout=5000)
            except Exception:  # noqa: BLE001 - reported as a violation, the audit carries on
                self.fail(state, 'D did not show the cycle display')
                self.close(page, state)
                continue
            if page.evaluate(CYCLES_LIVE):
                self.fail(state, '#cycles redraws many times a second inside a live region')
            self.wake(page)
            self.audit_state(page, state)
            self.close(page, state)

    def trouble(self) -> None:
        """The trouble panel: the layouts cannot load, so the page explains why and offers Try again, focused."""
        for viewport in (DESKTOP, PHONE):
            page = self.new_page(viewport)
            state = f"trouble {viewport['width']}x{viewport['height']}"
            page.context.route(LAYOUTS, lambda route: route.abort())
            page.goto(self.url + QUERY)
            try:
                page.wait_for_function("() => !document.querySelector('#trouble').hidden && "
                                       "!document.querySelector('#trouble-retry').hidden", timeout=60000)
            except Exception:  # noqa: BLE001
                self.fail(state, 'a failed layouts request did not show the trouble panel with Try again')
                self.close(page, state)
                continue
            focused = page.evaluate('StudioAccessibilityAudit.focused().key')
            if focused != '#trouble-retry':
                self.fail(state, f'the trouble panel left focus on {focused}, not #trouble-retry')
            # Every control behind the panel is set aside, so a shortcut key must not open anything over it.
            for key in TROUBLE_KEYS:
                page.keyboard.press(key)
            page.wait_for_timeout(300)
            opened = page.evaluate("() => [...document.querySelectorAll('dialog[open], #about:not([hidden])')]"
                                   ".map(node => '#' + node.id)")
            if opened:
                self.fail(state, f"shortcut keys behind the trouble panel opened {', '.join(opened)}")
            self.audit_state(page, state, start='#trouble-retry')
            self.close(page, state)

    def pages(self) -> None:
        """The device check page and the page for a missing path, each on its own, at both sizes."""
        site = self.url.rsplit('/', 1)[0]
        for name in PAGES:
            for viewport in (DESKTOP, PHONE):
                page = self.new_page(viewport)
                state = f"{name} {viewport['width']}x{viewport['height']}"
                page.goto(f'{site}/{name}')
                page.wait_for_load_state('load')
                page.wait_for_function('() => window.StudioAccessibilityAudit !== undefined', timeout=10000)
                if name == '404.html':
                    # The 404 page lists many links without ids (#649); key each stop by its path so Tab can tell them apart.
                    page.evaluate('StudioAccessibilityAudit.usePaths()')
                self.audit_state(page, state)
                self.close(page, state)

    # ---- public pages ------------------------------------------------------------------------------------

    def structure(self, page: Any, state: str) -> int:
        problems = page.evaluate('StudioAccessibilityAudit.structure()')
        for problem in problems:
            self.fail(state, problem)
        return len(problems)

    def motion(self, page: Any, state: str) -> None:
        for problem in page.evaluate('StudioAccessibilityAudit.motion()'):
            self.fail(state, problem)

    def load_site_page(self, page: Any, name: str) -> None:
        page.goto(f"{self.url.rsplit('/', 1)[0]}/{name}")
        page.wait_for_load_state('load')
        page.wait_for_function('() => window.StudioAccessibilityAudit !== undefined', timeout=10000)
        try:
            page.wait_for_load_state('networkidle', timeout=5000)
        except Exception:  # noqa: BLE001 - a page that keeps a request open is audited as it stands
            pass
        # A page's folded-away parts (provenance, history) are part of it: audit them open.
        page.evaluate("document.querySelectorAll('details').forEach(node => { node.open = true; })")

    def public_pages(self, names: list[str]) -> None:
        """Each named page of the built site on its own: both sizes, a light and a dark scheme, then reduced motion."""
        for name in names:
            for viewport in (DESKTOP, PHONE):
                for scheme in SCHEMES:
                    state = f"{name} {viewport['width']}x{viewport['height']} {scheme}"
                    page = self.new_page(viewport, color_scheme=scheme)
                    self.load_site_page(page, name)
                    page.evaluate('StudioAccessibilityAudit.usePaths()')
                    self.audit_state(page, state)
                    self.states[state]['structure_problems'] = self.structure(page, state)
                    self.close(page, state)
            state = f'{name} reduced motion'
            page = self.new_page(DESKTOP, reduced_motion='reduce')
            self.load_site_page(page, name)
            self.motion(page, state)
            self.states[state] = {'checked': True}
            self.close(page, state)

    def check_announced(self, page: Any, state: str, name: str, action: Callable[[], None]) -> bool:
        """Run ``action`` and report whether a polite live region was given new words within the timeout.

        ``StudioAccessibilityAudit.listen()`` must already be running on the page."""
        before = page.evaluate('StudioAccessibilityAudit.said.length')
        action()
        try:
            page.wait_for_function('n => StudioAccessibilityAudit.said.length > n', arg=before,
                                   timeout=ANNOUNCE_TIMEOUT_MS)
            return True
        except Exception:  # noqa: BLE001
            self.fail(state, f'{name} changes the Studio without a polite announcement')
            return False

    def announcements(self) -> dict[str, bool]:
        state = 'announcements'
        page = self.open(DESKTOP, welcome=False)
        page.evaluate('StudioAccessibilityAudit.listen()')
        heard: dict[str, bool] = {}

        def tap() -> None:
            box = page.locator('#frame').bounding_box()
            page.mouse.click(box['x'] + box['width'] / 4, box['y'] + box['height'] / 2)

        # The first press anywhere turns the sound on (and changes nothing else); a later tap on a panel takes a
        # new clip for that panel.
        heard['sound on at the first press'] = self.check_announced(page, state, 'sound on at the first press', tap)
        page.wait_for_timeout(150)
        heard['a panel tapped for a new clip'] = self.check_announced(page, state, 'a panel tapped for a new clip', tap)
        for name, key in ANNOUNCED_KEYS:
            page.evaluate('document.activeElement && document.activeElement.blur()')
            heard[name] = self.check_announced(page, state, name, lambda key=key: page.keyboard.press(key))
            page.wait_for_timeout(150)
        self.close(page, state)
        return heard

    def run(self, parts: tuple[str, ...] = PARTS) -> dict:
        unknown = sorted(set(parts) - set(PARTS))
        if unknown:
            raise ValueError(f'unknown audit parts: {unknown}')
        heard: dict[str, bool] = {}
        for part in parts:
            if part == 'announcements':
                heard = self.announcements()
            else:
                getattr(self, part)()
        return {'schema': SCHEMA, 'query': QUERY, 'parts': list(parts), 'states': self.states, 'announcements': heard,
                'violations': sorted(set(self.violations)), 'passed': not self.violations}


def before(b: dict, a: dict) -> bool:
    """Whether box ``b`` comes before box ``a`` in reading order: wholly above it, or beside it to the left."""
    if b['bottom'] <= a['top']:
        return True
    overlap = min(a['bottom'], b['bottom']) - max(a['top'], b['top'])
    return overlap > 0 and b['right'] <= a['left']


def audit_studio(executable: str | None = None, root: Path = ROOT, parts: tuple[str, ...] = PARTS) -> dict:
    """Stage the Studio under ``root``, serve it and audit it (all of ``PARTS`` unless fewer are named)."""
    from playwright.sync_api import sync_playwright

    site = root / 'site'
    if site.exists():
        shutil.rmtree(site)
    stage_studio(site)
    # Pages serves 404.html beside the Studio for any path that does not exist (launch_files, #227).
    (site / NOT_FOUND_FILE).write_bytes(not_found_html())
    try:
        executable = executable or browser_executable()
    except Unprepared as error:
        raise AuditSetupError(str(error)) from error
    with served(site) as origin, sync_playwright() as playwright:
        try:
            browser = silent_launch(playwright.chromium, executable_path=executable,
                                    headless=True, args=['--no-sandbox', '--disable-dev-shm-usage'])
        except Exception as error:  # noqa: BLE001 - surfaced as a setup failure
            raise AuditSetupError(f'Chromium could not start: {error}') from error
        try:
            return Audit(browser, f'{origin}/watch.html').run(parts)
        finally:
            browser.close()


FIXTURE_CLIPS = 6


def write_fixture_library(folder: Path) -> None:
    """A small public library (placeholder bytes, no real video) from which the site build can be run offline."""
    import hashlib
    (folder / 'clips').mkdir(parents=True)
    clips = []
    for index in range(FIXTURE_CLIPS):
        data = b'\x00\x00\x00\x18ftypisom' + f'public clip {index}'.encode()
        clip_id = hashlib.sha256(data).hexdigest()[:12]
        (folder / 'clips' / f'{clip_id}.mp4').write_bytes(data)
        clips.append({'id': clip_id, 'file': f'clips/{clip_id}.mp4', 'width': 480, 'height': 270,
                      'orientation': 'landscape', 'duration_seconds': 2, 'bytes': len(data),
                      'tags': {'palette': [('blue', 'gold', 'red', 'green', 'teal', 'pink')[index]]}})
    (folder / 'manifest.json').write_text(json.dumps({'schema': 'simvltanea.public-demo/1', 'clips': clips}), encoding='utf-8')


def build_public_site(root: Path) -> Path:
    """Build the real site (``build_studio_site``) from the fixture library under ``root`` and return it."""
    from tools.publishing.build_studio_site import LibrarySiteError, build_studio_site
    if root.exists():
        shutil.rmtree(root)
    write_fixture_library(root / 'library')
    try:
        build_studio_site(root / 'site', library=root / 'library')
    except (LibrarySiteError, OSError, ValueError) as error:
        raise AuditSetupError(f'the site could not be built: {error}') from error
    return root / 'site'


def audit_public_site(site: Path | None = None, executable: str | None = None, root: Path = ROOT / 'public') -> dict:
    """Audit every public page of a built site outside the Studio (built from the fixture library when none is given)."""
    from playwright.sync_api import sync_playwright

    site = Path(site) if site else build_public_site(root)
    if not site.is_dir():
        raise AuditSetupError(f'{site} is not a built site')
    try:
        executable = executable or browser_executable()
    except Unprepared as error:
        raise AuditSetupError(str(error)) from error
    names = public_pages(site)
    with served(site) as origin, sync_playwright() as playwright:
        try:
            browser = silent_launch(playwright.chromium, executable_path=executable,
                                    headless=True, args=['--no-sandbox', '--disable-dev-shm-usage'])
        except Exception as error:  # noqa: BLE001 - surfaced as a setup failure
            raise AuditSetupError(f'Chromium could not start: {error}') from error
        try:
            runner = Audit(browser, f'{origin}/watch.html')
            runner.public_pages(names)
        finally:
            browser.close()
    if not names:
        runner.fail('public pages', 'the site has no public page outside the Studio to audit')
    return {'schema': PUBLIC_SCHEMA, 'pages': names, 'states': runner.states,
            'violations': sorted(set(runner.violations)), 'passed': not runner.violations}


def report_text(report: dict) -> str:
    return json.dumps(report, indent=2, sort_keys=True, ensure_ascii=False) + '\n'


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--json', action='store_true', help='print the whole report as JSON')
    parser.add_argument('--site', type=Path, help='audit the public pages of this built site instead of building one')
    parser.add_argument('--public-only', action='store_true', help='audit only the public pages outside the Studio')
    args = parser.parse_args(argv)
    try:
        report = None if args.public_only else audit_studio()
        public = audit_public_site(args.site)
    except (AuditSetupError, RuntimeError, OSError) as error:
        print(f'studio accessibility: could not prepare the audit: {error}', file=sys.stderr)
        return 2
    if args.json:
        sys.stdout.write(report_text({'public_pages': public} if report is None else dict(report, public_pages=public)))
    else:
        for label, part in (('studio accessibility', report), ('public pages accessibility', public)):
            if part is None:
                continue
            for violation in part['violations']:
                print(f'FAIL {violation}')
            print(f"{label}: {'passed' if part['passed'] else 'failed'} "
                  f"({len(part['states'])} states, {len(part['violations'])} violations)")
    return 0 if all(part['passed'] for part in (report, public) if part is not None) else 1


if __name__ == '__main__':
    raise SystemExit(main())
