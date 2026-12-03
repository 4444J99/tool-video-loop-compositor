"""Touch and small screens: the Studio composed with a finger on a phone or a tablet.

browser.touch.js reads a finger as a tap, a hold or a swipe; its classifier and its one-finger tracker are
pure and run in Node with injected timers, so the same samples always give the same gesture. The staged
Studio is then driven in headless Chromium as a touch device (``has_touch``, ``is_mobile``) at three sizes,
a phone held upright, the same phone turned on its side and a tablet: the controls reflow into a dock at
the bottom within reach of a thumb, every control is at least 44 px square and on screen, nothing needs a
hover, the first touch starts the sound, the gestures swap, mute and change the layout mode, and turning
the device keeps every loop while the controls reflow again.
"""
from __future__ import annotations

import hashlib
import json
import mimetypes
import re
import unittest
from pathlib import Path
from urllib.parse import urlparse

from simvltanea import subprocess_retry as retry
from simvltanea.browser.browser_studio import INDEX_HTML, STYLE, studio_files
from simvltanea.browser.silent_browser import silent_launch
from simvltanea.browser.test_browser_filter_controls import wait_for

TOUCH = Path(__file__).with_name('browser.touch.js')
PHONE, PHONE_TURNED, TABLET = (390, 844), (844, 390), (820, 1180)
SIZES = {'phone': PHONE, 'phone turned': PHONE_TURNED, 'tablet': TABLET}
MIN_TARGET = 44


def run_node(body: str) -> object:
    script = 'const T = require(process.argv[1]);\n' + body
    completed = retry.run(['node', '-e', script, str(TOUCH)], capture_output=True, text=True, timeout=30, check=True)
    return json.loads(completed.stdout)


class GestureClassifierTests(unittest.TestCase):
    """The pure reading of one finger's travel and time."""

    def test_each_press_reads_as_one_gesture(self):
        cases = [
            # dx, dy, ms -> gesture
            ([0, 0, 120], {'kind': 'tap'}),
            ([6, -6, 300], {'kind': 'tap'}),
            ([0, 0, 549], {'kind': 'tap'}),
            ([0, 0, 550], {'kind': 'hold'}),
            ([3, 4, 900], {'kind': 'hold'}),
            ([-80, 6, 200], {'kind': 'swipe', 'direction': 'left'}),
            ([80, -10, 200], {'kind': 'swipe', 'direction': 'right'}),
            ([5, -90, 250], {'kind': 'swipe', 'direction': 'up'}),
            ([-4, 70, 250], {'kind': 'swipe', 'direction': 'down'}),
            ([60, 60, 200], {'kind': 'none'}),       # diagonal: neither axis dominates
            ([120, 0, 1200], {'kind': 'none'}),      # a slow drag is not a swipe
            ([25, 0, 100], {'kind': 'none'}),        # past a tap's slop, short of a swipe
            ([40, 0, 800], {'kind': 'swipe', 'direction': 'right'}),
        ]
        out = run_node('console.log(JSON.stringify(%s.map(([dx, dy, ms]) => T.classify(dx, dy, ms))));'
                       % json.dumps([case for case, _ in cases]))
        self.assertEqual(out, [expected for _, expected in cases])

    def test_gestures_stand_for_reroll_swap_mute_and_mode(self):
        out = run_node('''console.log(JSON.stringify([{kind: 'tap'}, {kind: 'hold'}, {kind: 'none'},
          ...['left', 'right', 'up', 'down'].map(direction => ({kind: 'swipe', direction}))].map(T.actionFor)));''')
        self.assertEqual(out, ['reroll', 'mute', None, 'next-clip', 'previous-clip', 'next-layout', 'previous-layout'])
        names = run_node('console.log(JSON.stringify(T.GESTURES.map(([gesture]) => gesture)));')
        self.assertEqual(names, ['Tap a panel', 'Swipe a panel left or right', 'Hold a panel', 'Swipe up or down',
                                 'Tap the speaker'])

    TRACKER = r'''
let clock = 0, timers = [], seq = 0;
const out = [];
const tracker = T.createTracker({onGesture: g => out.push(Object.assign({at: clock}, g)),
  setTimer: (fn, ms) => { const id = ++seq; timers.push({id, fn, due: clock + ms}); return id; },
  clearTimer: id => { timers = timers.filter(t => t.id !== id); }});
const advance = ms => { clock += ms; for (const t of timers.filter(t => t.due <= clock)) {
  timers = timers.filter(x => x !== t); t.fn(); } };
function play(steps) {
  for (const [what, ...args] of steps) {
    if (what === 'wait') advance(args[0]);
    else if (what === 'down') tracker.down(args[0], args[1], args[2], clock);
    else if (what === 'move') tracker.move(args[0], args[1], args[2]);
    else if (what === 'up') tracker.up(args[0], args[1], args[2], clock);
    else if (what === 'cancel') tracker.cancel(...args);  // ['cancel', id]: pointercancel; ['cancel']: a turn
  }
}
'''

    def track(self, steps):
        return run_node(self.TRACKER + f'play({json.dumps(steps)}); console.log(JSON.stringify(out));')

    def test_tracker_follows_one_finger_through_taps_holds_and_swipes(self):
        self.assertEqual(self.track([['down', 1, 100, 200], ['wait', 90], ['up', 1, 102, 201]]),
                         [{'at': 90, 'kind': 'tap', 'x': 100, 'y': 200}])
        # A hold fires while the finger is still down, once, and the lift adds nothing.
        self.assertEqual(self.track([['down', 1, 50, 60], ['wait', 549], ['move', 1, 54, 63], ['wait', 1],
                                     ['wait', 400], ['up', 1, 54, 63]]),
                         [{'at': 550, 'kind': 'hold', 'x': 50, 'y': 60}])
        self.assertEqual(self.track([['down', 1, 300, 400], ['move', 1, 260, 402], ['move', 1, 200, 404],
                                     ['wait', 150], ['up', 1, 200, 404]]),
                         [{'at': 150, 'kind': 'swipe', 'direction': 'left', 'x': 300, 'y': 400}])
        # A finger that leaves the slop before the hold time never holds, even if it comes back.
        self.assertEqual(self.track([['down', 1, 10, 10], ['move', 1, 40, 10], ['move', 1, 10, 10], ['wait', 900],
                                     ['up', 1, 10, 10]]),
                         [{'at': 900, 'kind': 'none', 'x': 10, 'y': 10}])

    def test_a_second_finger_or_a_cancel_ends_the_gesture(self):
        self.assertEqual(self.track([['down', 1, 10, 10], ['down', 2, 200, 10], ['wait', 900], ['up', 2, 200, 10],
                                     ['up', 1, 10, 10]]), [])
        self.assertEqual(self.track([['down', 1, 10, 10], ['wait', 100], ['cancel'], ['wait', 900], ['up', 1, 10, 10]]),
                         [])
        # The next press after the browser takes the finger (pointercancel) is read afresh.
        self.assertEqual(self.track([['down', 1, 10, 10], ['cancel', 1], ['down', 3, 10, 10], ['wait', 50],
                                     ['up', 3, 10, 10]]), [{'at': 50, 'kind': 'tap', 'x': 10, 'y': 10}])

    def test_multitouch_stays_cancelled_until_every_contact_lifts(self):
        self.assertEqual(self.track([['down', 1, 10, 10], ['down', 2, 20, 20], ['up', 1, 10, 10],
                                     ['down', 3, 30, 30], ['wait', 600], ['up', 3, 30, 30],
                                     ['up', 2, 20, 20]]), [])

    def test_a_cancelled_finger_does_not_release_the_fingers_still_down(self):
        # Claude review of #310: the browser takes finger 2 (pointercancel) while finger 1 stays down; a new
        # finger is still part of the same multitouch interaction and makes no gesture.
        self.assertEqual(self.track([['down', 1, 10, 10], ['down', 2, 20, 20], ['cancel', 2], ['down', 3, 30, 30],
                                     ['wait', 600], ['up', 3, 30, 30], ['up', 1, 10, 10]]), [])
        # A turn of the screen (cancel without a finger) drops the press but not the finger: a second finger
        # pressed while it is down holds nothing, and once both lift a tap is read again.
        self.assertEqual(self.track([['down', 1, 10, 10], ['cancel'], ['down', 2, 20, 20], ['wait', 600],
                                     ['up', 2, 20, 20], ['up', 1, 10, 10], ['down', 4, 40, 40], ['wait', 50],
                                     ['up', 4, 40, 40]]), [{'at': 650, 'kind': 'tap', 'x': 40, 'y': 40}])

    def test_a_second_finger_after_a_hold_does_not_hold_again(self):
        # CodeRabbit review of 2b52d7b on #310: finger 1's hold has fired and it stays down, so finger 2 makes
        # no second hold (it would mute another panel); a fresh single press afterwards is read as usual.
        self.assertEqual(self.track([['down', 1, 10, 10], ['wait', 600], ['down', 2, 200, 10], ['wait', 600],
                                     ['up', 2, 200, 10], ['up', 1, 10, 10], ['down', 3, 30, 30], ['wait', 50],
                                     ['up', 3, 30, 30]]),
                         [{'at': 600, 'kind': 'hold', 'x': 10, 'y': 10}, {'at': 1250, 'kind': 'tap', 'x': 30, 'y': 30}])

    def test_the_same_samples_give_the_same_gestures(self):
        steps = [['down', 1, 100, 100], ['move', 1, 100, 30], ['wait', 120], ['up', 1, 100, 20],
                 ['down', 2, 5, 5], ['wait', 700], ['up', 2, 5, 5], ['down', 3, 9, 9], ['wait', 20], ['up', 3, 9, 9]]
        first, second = self.track(steps), self.track(steps)
        self.assertEqual(first, second)
        self.assertEqual([gesture['kind'] for gesture in first], ['swipe', 'hold', 'tap'])


class TouchStagingTests(unittest.TestCase):
    """The staged bytes: the gesture module ships in runtime.js and no affordance waits for a hover."""

    def test_runtime_carries_the_gesture_module_and_staging_is_repeatable(self):
        files = studio_files()
        self.assertIn(TOUCH.read_bytes(), files['runtime.js'])
        self.assertLess(files['runtime.js'].index(TOUCH.read_bytes()), files['runtime.js'].index(b'class Session'))
        self.assertEqual(hashlib.sha256(files['runtime.js']).digest(), hashlib.sha256(studio_files()['runtime.js']).digest())
        self.assertEqual(studio_files(), files)

    def test_hover_styles_live_only_where_a_pointer_can_hover(self):
        # Drop every @media (hover:hover){...} block; no :hover may remain outside one.
        outside, depth, buffer, at = [], 0, '', 0
        while at < len(STYLE):
            if STYLE.startswith('@media (hover:hover){', at):
                depth, at = 1, at + len('@media (hover:hover){')
                while depth:
                    depth += {'{': 1, '}': -1}.get(STYLE[at], 0)
                    at += 1
                continue
            buffer += STYLE[at]
            at += 1
        outside = re.findall(r'[^{}]*:hover[^{}]*\{', buffer)
        self.assertEqual(outside, [])
        self.assertIn('@media (hover:hover){', STYLE)
        # No rule shrinks a button below the 44 px target.
        self.assertNotRegex(STYLE, r'button\{[^}]*width:(?:[0-3]?\d|4[0-3])px')
        self.assertIn('touch-action:none', STYLE)

    def test_help_and_welcome_list_the_gestures(self):
        self.assertIn('<dl id="gesture-list" aria-labelledby="touch-title"></dl>', INDEX_HTML)
        self.assertIn('<dl id="welcome-touch" aria-label="Touch"></dl>', INDEX_HTML)


# Geometry of every visible control (and of the first-screen cards), read in one evaluation.
GEOMETRY = '''() => {
  const shown = node => node.offsetParent !== null && getComputedStyle(node).visibility !== 'hidden' &&
    Number(getComputedStyle(node).opacity) > 0;
  const box = node => { const r = node.getBoundingClientRect(); return [r.left, r.top, r.right, r.bottom]; };
  const controls = [...document.querySelectorAll(
    '#bar button, #bar input:not([type=file]), #corner button, #corner a, #welcome button, #safety button')].filter(shown);
  return {
    viewport: [innerWidth, innerHeight],
    scroll: [document.documentElement.scrollWidth, document.documentElement.scrollHeight],
    controls: controls.map(node => ({id: node.id || node.className, dock: Boolean(node.closest('#bar, #corner')),
      label: node.getAttribute('aria-label') || node.textContent.trim(), box: box(node)})),
    bar: box(document.querySelector('#bar')), corner: box(document.querySelector('#corner')),
    welcome: document.querySelector('#welcome').hidden ? null : box(document.querySelector('#welcome')),
    safety: document.querySelector('#safety').hidden ? null : box(document.querySelector('#safety')),
    column: [document.querySelector('#first-screen').scrollHeight, document.querySelector('#first-screen').clientHeight],
    volume: [document.querySelector('#volume').getBoundingClientRect().width, getComputedStyle(document.querySelector('#volume')).opacity],
    welcomeTouch: [...document.querySelectorAll('#welcome-touch dt')].map(term => term.textContent),
    welcomeTouchShown: document.querySelector('#welcome-touch').offsetParent !== null,
    welcomeKeysShown: document.querySelector('#welcome-keys').offsetParent !== null,
  }; }'''


def apart(a, b):
    return a[2] <= b[0] or b[2] <= a[0] or a[3] <= b[1] or b[3] <= a[1]


class TouchStudioTests(unittest.TestCase):
    """The staged Studio on a touch screen, routed in-process at three sizes."""

    @classmethod
    def setUpClass(cls):
        from playwright.sync_api import sync_playwright
        from simvltanea.browser.test_browser_runtime import browser_executable
        from simvltanea.browser.test_browser_studio import prepare_fixtures, probe
        cls.files = studio_files()
        clips = []
        fixtures = prepare_fixtures()
        for index in range(1, 5):
            source = fixtures[f'loop-{index}.mp4']
            data = source.read_bytes()
            clip_id = hashlib.sha256(data).hexdigest()[:12]
            facts = probe(source)
            video = next(stream for stream in facts['streams'] if stream['codec_type'] == 'video')
            cls.files[f'library/clips/{clip_id}.mp4'] = data
            clips.append(dict(id=clip_id, file=f'clips/{clip_id}.mp4', bytes=len(data),
                              width=video['width'], height=video['height'],
                              orientation='portrait' if video['height'] > video['width'] else 'landscape',
                              duration_seconds=float(facts['format']['duration']), tags={}))
        cls.files['library/manifest.json'] = json.dumps({'schema': 'simvltanea.public-demo/1', 'clips': clips}).encode()
        cls.pw = sync_playwright().start()
        cls.browser = silent_launch(cls.pw.chromium, executable_path=browser_executable(), headless=True,
                                    args=['--no-sandbox', '--disable-dev-shm-usage'])

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.pw.stop()

    def open(self, size, query='?seed=99&mix=s0.1&evolve=0', count=2, welcome=True):
        width, height = size
        context = self.browser.new_context(viewport={'width': width, 'height': height}, has_touch=True, is_mobile=True,
                                           service_workers='block')
        self.addCleanup(context.close)
        errors = []

        def route(request):
            parsed = urlparse(request.request.url)
            path = parsed.path.lstrip('/') or 'index.html'
            if parsed.netloc != 'studio.test':
                request.abort()
            elif path in self.files:
                request.fulfill(status=200, body=self.files[path],
                                content_type=mimetypes.guess_type(path)[0] or 'application/octet-stream')
            else:
                request.fulfill(status=404, body='Missing fixture')
        context.route('**/*', route)
        if not welcome:
            context.add_init_script("try { localStorage.setItem('simvltanea.welcome', 'seen'); "
                                    "localStorage.setItem('simvltanea.safety-notice', 'seen'); } catch (error) {}")
        page = context.new_page()
        page.on('pageerror', lambda error: errors.append(str(error)))
        page.goto('https://studio.test/watch.html' + query)
        wait_for(page, f'window.compositionRuntime?.ready && compositionRuntime.nodes.size==={count} && '
                       '!compositionRuntime.draining && window.SimvltaneaStudio?.snapshot().seed !== null', timeout=30000)
        page.cdp = context.new_cdp_session(page)
        self.addCleanup(lambda: self.assertEqual(errors, []))
        return page

    @staticmethod
    def snapshot(page):
        return page.evaluate('SimvltaneaStudio.snapshot()')

    @staticmethod
    def touch(page, points, hold_ms=0):
        """One finger: down at the first point, through the others, up at the last (real touch input)."""
        (x, y), rest = points[0], points[1:]
        page.cdp.send('Input.dispatchTouchEvent', {'type': 'touchStart', 'touchPoints': [{'x': x, 'y': y}]})
        if hold_ms:
            page.wait_for_timeout(hold_ms)
        for x, y in rest:
            page.cdp.send('Input.dispatchTouchEvent', {'type': 'touchMove', 'touchPoints': [{'x': x, 'y': y}]})
        page.cdp.send('Input.dispatchTouchEvent', {'type': 'touchEnd', 'touchPoints': []})

    @staticmethod
    def panel_centre(page, slot):
        return page.evaluate('''slot => { const r = document.querySelector(`#stage .loop[data-loop-id="loop-${slot + 1}"]`)
          .getBoundingClientRect(); return [r.left + r.width / 2, r.top + r.height / 2]; }''', slot)

    def awake(self, page):
        page.evaluate("document.querySelector('#studio').classList.remove('idle')")

    def check_reach(self, page, label):
        width, height = page.viewport_size['width'], page.viewport_size['height']
        geometry = page.evaluate(GEOMETRY)
        self.assertEqual(geometry['viewport'], [width, height])
        self.assertLessEqual(geometry['scroll'], [width, height], (label, geometry['scroll']))
        dock = [control for control in geometry['controls'] if control['dock']]
        self.assertGreaterEqual(len(dock), 12, (label, dock))
        for control in geometry['controls']:
            left, top, right, bottom = control['box']
            self.assertGreaterEqual(right - left, MIN_TARGET, (label, control))
            self.assertGreaterEqual(bottom - top, MIN_TARGET, (label, control))
            self.assertGreaterEqual(left, 0, (label, control))
            self.assertGreaterEqual(top, 0, (label, control))
            self.assertLessEqual(right, width, (label, control))
            self.assertLessEqual(bottom, height, (label, control))
            self.assertTrue(control['label'], (label, control))
        # Thumb reach: the whole dock sits in the lower half of the screen, at every size and orientation.
        for control in dock:
            self.assertGreaterEqual((control['box'][1] + control['box'][3]) / 2, height / 2, (label, control))
        boxes = [control['box'] for control in dock]
        for first in range(len(boxes)):
            for second in range(first + 1, len(boxes)):
                self.assertTrue(apart(boxes[first], boxes[second]), (label, dock[first], dock[second]))
        self.assertTrue(apart(geometry['bar'], geometry['corner']), (label, geometry['bar'], geometry['corner']))
        # The master volume is a visible slider without any hover.
        self.assertGreaterEqual(geometry['volume'][0], 60, (label, geometry['volume']))
        self.assertEqual(geometry['volume'][1], '1', label)
        for card in ('welcome', 'safety'):
            if geometry[card]:
                for other in ('bar', 'corner'):
                    self.assertTrue(apart(geometry[card], geometry[other]), (label, card, other, geometry))
        self.assertEqual(geometry['column'][0], geometry['column'][1], (label, geometry['column']))
        return geometry

    def test_controls_reflow_into_a_thumb_dock_at_three_sizes(self):
        for name, size in SIZES.items():
            with self.subTest(size=name):
                page = self.open(size)
                geometry = self.check_reach(page, name)
                # On a touch screen the welcome card names gestures, not keys.
                self.assertFalse(geometry['welcomeKeysShown'], name)
                self.assertEqual(geometry['welcomeTouch'], ['Tap a panel', 'Swipe a panel left or right',
                                                            'Hold a panel', 'Swipe up or down'])
                # Upright, the gestures fit beside the flashing notice; a phone on its side keeps only the essentials.
                self.assertEqual(geometry['welcomeTouchShown'], size != PHONE_TURNED, name)
                # Closing the card is a press outside the flashing notice, which puts both away for this visit.
                page.tap('#welcome-close')
                self.assertFalse(self.snapshot(page)['welcome'])
                wait_for(page, "document.querySelector('#safety').hidden")
                self.check_reach(page, name + ' without the cards')

    def test_a_tight_first_screen_tightens_before_it_drops_the_gestures(self):
        # An upright phone from short to tall. At every height the page takes the least step that makes the cards
        # fit: none when they fit as they are, .snug (tighter type and spacing, nothing dropped) when that is
        # enough, .cramped (the lists dropped) only when even the tightened cards overflow. The heights the
        # cards need are read from the page, so the check holds for any system font, which is what moves them.
        fit = '''() => {
          const studio = document.querySelector('#studio'), column = document.querySelector('#first-screen');
          const kept = ['snug', 'cramped'].filter(name => studio.classList.contains(name));
          const fits = () => column.scrollHeight <= column.clientHeight;
          studio.classList.remove('snug', 'cramped');
          const natural = fits();
          studio.classList.add('snug');
          const snug = fits();
          studio.classList.remove('snug');
          kept.forEach(name => studio.classList.add(name));
          return {kept, natural, snug, fits: fits(),
                  touch: document.querySelector('#welcome-touch').offsetParent !== null};
        }'''
        seen = set()
        for height in range(530, 901, 20):
            page = self.open((PHONE[0], height))
            state = page.evaluate(fit)
            label = (height, state)
            if state['natural'] or state['snug']:
                self.assertTrue(state['fits'], label)  # .cramped is the last step; below it the column scrolls.
            if state['natural']:
                self.assertEqual(state['kept'], [], label)
            elif state['snug']:
                self.assertEqual(state['kept'], ['snug'], label)
            else:
                self.assertEqual(state['kept'], ['snug', 'cramped'], label)
            if height > 800:  # Below that a short-screen rule leaves the gestures out beside the flashing notice.
                self.assertEqual(state['touch'], 'cramped' not in state['kept'], label)
            seen.add(tuple(state['kept']))
            page.context.close()
        self.assertEqual(seen, {(), ('snug',), ('snug', 'cramped')})

    def test_dialogs_fit_and_every_control_in_them_is_a_finger_target(self):
        for name, size in SIZES.items():
            with self.subTest(size=name):
                page = self.open(size, welcome=False)
                width, height = size
                for opener, dialog in (('#filter-tune', '#filter-settings'), ('#compositions-open', '#compositions'),
                                       ('#help', '#about')):
                    self.awake(page)
                    page.tap(opener)
                    wait_for(page, "(d => d.open === true || (d.tagName !== 'DIALOG' && !d.hidden))"
                                   f"(document.querySelector('{dialog}'))")
                    geometry = page.evaluate('''dialog => { const d = document.querySelector(dialog), r = d.getBoundingClientRect();
                      const shown = node => node.offsetParent !== null || node.closest('dialog[open]');
                      const controls = [...d.querySelectorAll('button, input:not([type=file]), select, a[href]')]
                        .filter(node => shown(node) && !node.classList.contains('visually-hidden') && node.getClientRects().length)
                        .map(node => { const b = node.getBoundingClientRect();
                          return [node.id || node.className || node.textContent.trim(), b.width, b.height, b.left, b.right]; });
                      return {box: [r.left, r.top, r.right, r.bottom], controls}; }''', dialog)
                    left, top, right, bottom = geometry['box']
                    self.assertGreaterEqual(left, 0, (name, dialog, geometry['box']))
                    self.assertGreaterEqual(top, 0, (name, dialog, geometry['box']))
                    self.assertLessEqual(right, width, (name, dialog, geometry['box']))
                    self.assertLessEqual(bottom, height, (name, dialog, geometry['box']))
                    self.assertTrue(geometry['controls'], (name, dialog))
                    for control in geometry['controls']:
                        self.assertGreaterEqual(control[2], MIN_TARGET, (name, dialog, control))
                        self.assertGreaterEqual(control[1], MIN_TARGET, (name, dialog, control))
                        self.assertGreaterEqual(control[3], 0, (name, dialog, control))
                        self.assertLessEqual(control[4], width, (name, dialog, control))
                    if dialog == '#about':
                        terms = page.evaluate("[...document.querySelectorAll('#gesture-list dt')].map(t => t.textContent)")
                        self.assertEqual(terms[:4], ['Tap a panel', 'Swipe a panel left or right', 'Hold a panel',
                                                     'Swipe up or down'])
                        page.tap('#about', position={'x': 6, 'y': 6})
                        wait_for(page, "document.querySelector('#about').hidden")
                    else:
                        page.evaluate(f"document.querySelector('{dialog}').close()")

    def test_the_first_touch_starts_the_sound_and_changes_nothing_else(self):
        for name, size in SIZES.items():
            with self.subTest(size=name):
                page = self.open(size, welcome=False)
                before = self.snapshot(page)
                self.assertEqual(before['sound'], 'locked')
                self.assertNotEqual(page.evaluate('compositionRuntime.audio.context?.state'), 'running')
                x, y = self.panel_centre(page, 0)
                # A finger grants the page its user activation as it lifts (a mouse as it presses), so the
                # sound waits for the lift: a context resumed on a touch's pointerdown stays suspended on phones.
                page.cdp.send('Input.dispatchTouchEvent', {'type': 'touchStart', 'touchPoints': [{'x': x, 'y': y}]})
                page.wait_for_timeout(150)
                self.assertEqual(self.snapshot(page)['sound'], 'locked')
                page.cdp.send('Input.dispatchTouchEvent', {'type': 'touchEnd', 'touchPoints': []})
                wait_for(page, "SimvltaneaStudio.snapshot().sound === 'on' && compositionRuntime.audio.enabled && "
                               "compositionRuntime.audio.context?.state === 'running'", timeout=20000)
                after = self.snapshot(page)
                self.assertEqual(after['selection'], before['selection'])
                self.assertEqual(after['mutedPanels'], [])

    def test_a_first_touch_that_holds_or_swipes_only_starts_the_sound(self):
        # Codex review of #235: the press that began while sound was locked makes no gesture, not even a hold
        # (which fires before the lift) or a swipe.
        for name, gesture in (('hold', lambda x, y: [(x, y)]), ('swipe', lambda x, y: [(x, y), (x - 60, y), (x - 120, y)])):
            with self.subTest(gesture=name):
                page = self.open(PHONE, welcome=False)
                before = self.snapshot(page)
                x, y = self.panel_centre(page, 0)
                self.touch(page, gesture(x, y), hold_ms=800 if name == 'hold' else 0)
                wait_for(page, "SimvltaneaStudio.snapshot().sound === 'on'", timeout=20000)
                page.wait_for_timeout(300)
                after = self.snapshot(page)
                self.assertEqual((after['selection'], after['mutedPanels'], after['family']),
                                 (before['selection'], [], before['family']))

    def test_lifting_another_finger_keeps_the_first_touch_from_acting(self):
        # Claude review of #310: a second finger outside the panels (the tracker never sees it) lifts first;
        # the first finger's hold, begun while sound was locked, still mutes nothing.
        page = self.open(PHONE, welcome=False)
        before = self.snapshot(page)
        x, y = self.panel_centre(page, 0)
        outside = page.evaluate('''() => { const frame = document.querySelector('#frame');
          for (let y = innerHeight - 2; y > 0; y -= 4) for (let x = 2; x < innerWidth; x += 4) {
            const el = document.elementFromPoint(x, y); if (el && !frame.contains(el)) return [x, y]; }
          return null; }''')
        if outside is None:
            self.skipTest('the frame covers the whole phone screen')
        a, b = {'x': x, 'y': y, 'id': 1}, {'x': outside[0], 'y': outside[1], 'id': 2}
        page.cdp.send('Input.dispatchTouchEvent', {'type': 'touchStart', 'touchPoints': [a]})
        page.cdp.send('Input.dispatchTouchEvent', {'type': 'touchStart', 'touchPoints': [a, b]})
        page.cdp.send('Input.dispatchTouchEvent', {'type': 'touchEnd', 'touchPoints': [b]})  # finger 2 lifts
        page.wait_for_timeout(800)
        page.cdp.send('Input.dispatchTouchEvent', {'type': 'touchEnd', 'touchPoints': []})
        page.wait_for_timeout(300)
        after = self.snapshot(page)
        self.assertEqual(after['gesture'], 'mute', 'the first finger was held')
        self.assertEqual((after['selection'], after['mutedPanels']), (before['selection'], []))

    def test_gestures_swap_mute_and_change_mode(self):
        page = self.open(PHONE, welcome=False)
        x, y = self.panel_centre(page, 0)
        self.touch(page, [(x, y)])  # the first touch only turns the sound on
        wait_for(page, "SimvltaneaStudio.snapshot().sound === 'on'", timeout=20000)
        start = self.snapshot(page)
        self.assertEqual(start['panels'], 2)

        # Swipe left: panel 1 swaps to a clip not on screen; swipe right: back to the clip it had.
        self.awake(page)
        self.touch(page, [(x + 60, y), (x + 20, y + 2), (x - 40, y + 3), (x - 60, y + 3)])
        wait_for(page, f"SimvltaneaStudio.snapshot().selection[0] !== {json.dumps(start['selection'][0])}")
        swapped = self.snapshot(page)
        self.assertEqual(swapped['gesture'], 'next-clip')
        self.assertEqual(swapped['selection'][1], start['selection'][1])
        self.assertNotIn(swapped['selection'][0], start['selection'])
        self.assertEqual(swapped['toast'], 'Panel 1: next clip.')
        self.awake(page)
        self.touch(page, [(x - 60, y), (x - 20, y), (x + 40, y - 2), (x + 60, y - 2)])
        wait_for(page, f"SimvltaneaStudio.snapshot().selection[0] === {json.dumps(start['selection'][0])}")
        self.assertEqual(self.snapshot(page)['gesture'], 'previous-clip')

        # Hold panel 2: muted, and marked; hold again: unmuted. The selection is untouched.
        x2, y2 = self.panel_centre(page, 1)
        self.awake(page)
        self.touch(page, [(x2, y2)], hold_ms=800)
        wait_for(page, 'SimvltaneaStudio.snapshot().mutedPanels.join() === "1"')
        held = self.snapshot(page)
        self.assertEqual((held['gesture'], held['selection']), ('mute', start['selection']))
        self.assertFalse(held['keyboard'])
        self.assertEqual(page.get_attribute('#stage .loop[data-loop-id="loop-2"]', 'data-muted'), 'true')
        self.assertIn('mute=2', page.evaluate('location.search'))
        self.awake(page)
        self.touch(page, [(x2, y2)], hold_ms=800)
        wait_for(page, 'SimvltaneaStudio.snapshot().mutedPanels.length === 0')

        # Swipe up: the next layout mode; swipe down: back.
        family = start['family']
        self.awake(page)
        self.touch(page, [(x, y + 60), (x + 2, y + 10), (x + 3, y - 50), (x + 3, y - 60)])
        wait_for(page, f"SimvltaneaStudio.snapshot().family !== {json.dumps(family)}")
        self.assertEqual(self.snapshot(page)['gesture'], 'next-layout')
        wait_for(page, 'compositionRuntime.ready && !compositionRuntime.draining', timeout=20000)
        x, y = self.panel_centre(page, 0)
        self.awake(page)
        self.touch(page, [(x, y - 60), (x, y - 10), (x - 2, y + 50), (x - 2, y + 60)])
        wait_for(page, f"SimvltaneaStudio.snapshot().family === {json.dumps(family)}")
        self.assertEqual(self.snapshot(page)['gesture'], 'previous-layout')

    def test_a_tap_wakes_faded_controls_first_and_then_changes_a_clip(self):
        page = self.open(PHONE, welcome=False)
        x, y = self.panel_centre(page, 0)
        self.touch(page, [(x, y)])
        wait_for(page, "SimvltaneaStudio.snapshot().sound === 'on'", timeout=20000)
        wait_for(page, "document.querySelector('#studio').classList.contains('idle')", timeout=10000)
        before = self.snapshot(page)['selection']
        self.touch(page, [(x, y)])
        wait_for(page, "!document.querySelector('#studio').classList.contains('idle')")
        page.wait_for_timeout(300)
        self.assertEqual(self.snapshot(page)['selection'], before)
        self.touch(page, [(x, y)])
        wait_for(page, f"SimvltaneaStudio.snapshot().selection[0] !== {json.dumps(before[0])}")
        after = self.snapshot(page)
        self.assertEqual((after['gesture'], after['selection'][1]), ('reroll', before[1]))

    def test_turning_the_device_keeps_every_loop_and_reflows_the_controls(self):
        for name, size in SIZES.items():
            with self.subTest(size=name):
                page = self.open(size, welcome=False)
                x, y = self.panel_centre(page, 0)
                self.touch(page, [(x, y)])
                wait_for(page, "SimvltaneaStudio.snapshot().sound === 'on'", timeout=20000)
                before = page.evaluate('''() => ({orientation: compositionRuntime.snapshot().orientation,
                  shas: compositionRuntime.plan.sources.map(s => s.sha256), nodes: [...compositionRuntime.nodes.keys()],
                  selection: SimvltaneaStudio.snapshot().selection, studio: SimvltaneaStudio.snapshot().orientation})''')
                self.assertEqual(before['orientation'], before['studio'])
                # A press is in progress as the device turns: it must not land as a gesture afterwards.
                page.cdp.send('Input.dispatchTouchEvent', {'type': 'touchStart', 'touchPoints': [{'x': x, 'y': y}]})
                page.set_viewport_size({'width': size[1], 'height': size[0]})
                turned = 'landscape' if size[1] > size[0] else 'portrait'
                wait_for(page, f"compositionRuntime.snapshot().orientation === '{turned}' && "
                               f"SimvltaneaStudio.snapshot().orientation === '{turned}'")
                page.wait_for_timeout(700)
                page.cdp.send('Input.dispatchTouchEvent', {'type': 'touchEnd', 'touchPoints': []})
                page.wait_for_timeout(200)
                after = page.evaluate('''() => ({shas: compositionRuntime.plan.sources.map(s => s.sha256),
                  nodes: [...compositionRuntime.nodes.keys()], selection: SimvltaneaStudio.snapshot().selection,
                  muted: SimvltaneaStudio.snapshot().mutedPanels, running: compositionRuntime.running,
                  audio: compositionRuntime.audio.context?.state})''')
                self.assertEqual((after['shas'], after['nodes'], after['selection']),
                                 (before['shas'], before['nodes'], before['selection']))
                self.assertEqual(after['muted'], [])
                self.assertTrue(after['running'])
                self.assertEqual(after['audio'], 'running')
                self.check_reach(page, f'{name} turned')


if __name__ == '__main__':
    unittest.main()
