/* Touch gestures for the Studio: one finger on a panel, read as a tap, a hold or a swipe.
 *
 * Classification (pure, deterministic): a press that stays within TAP_SLOP pixels of where it began is a
 * tap when it lifts before HOLD_MS and a hold once HOLD_MS has passed (the hold fires while the finger is
 * still down, so the visitor feels it happen). A press that travels at least SWIPE_MIN pixels within
 * SWIPE_MS is a swipe when one axis dominates the other by AXIS_RATIO; anything else (a slow drag, a
 * diagonal) is ignored. Only the first finger counts: a second finger cancels the gesture, so a pinch or
 * a two-finger rest never acts. The same samples always give the same gesture.
 *
 * What each gesture does on the Studio (GESTURES lists them for the help overlay and the welcome card):
 *   tap a panel                  a new clip in that panel (reroll)
 *   swipe a panel left or right  swap that panel's clip: the next one, or back to the previous one
 *   hold a panel                 mute or unmute that panel
 *   swipe up or down             change mode: the next or previous layout
 */
(function (root) {
  'use strict';
  const TAP_SLOP = 10, HOLD_MS = 550, SWIPE_MIN = 40, SWIPE_MS = 800, AXIS_RATIO = 1.5;

  // A gesture from the travel (dx, dy in CSS pixels) and duration (ms) of a lifted press.
  function classify(dx, dy, ms) {
    const ax = Math.abs(dx), ay = Math.abs(dy);
    if (Math.hypot(dx, dy) <= TAP_SLOP) return ms < HOLD_MS ? {kind: 'tap'} : {kind: 'hold'};
    if (ms > SWIPE_MS || Math.max(ax, ay) < SWIPE_MIN) return {kind: 'none'};
    if (ax >= ay * AXIS_RATIO) return {kind: 'swipe', direction: dx < 0 ? 'left' : 'right'};
    if (ay >= ax * AXIS_RATIO) return {kind: 'swipe', direction: dy < 0 ? 'up' : 'down'};
    return {kind: 'none'};
  }

  // The Studio action a gesture stands for; null when it does nothing.
  function actionFor(gesture) {
    if (gesture.kind === 'tap') return 'reroll';
    if (gesture.kind === 'hold') return 'mute';
    if (gesture.kind !== 'swipe') return null;
    return {left: 'next-clip', right: 'previous-clip', up: 'next-layout', down: 'previous-layout'}[gesture.direction];
  }

  const GESTURES = Object.freeze([
    Object.freeze(['Tap a panel', 'A new clip in that panel']),
    Object.freeze(['Swipe a panel left or right', 'Swap its clip: next or previous']),
    Object.freeze(['Hold a panel', 'Mute or unmute that panel']),
    Object.freeze(['Swipe up or down', 'Change mode: next or previous layout']),
    Object.freeze(['Tap the speaker', 'All sound on or off']),
  ]);

  /* Follows one finger at a time. down/move/up/cancel take a pointer id, a position and a time (ms);
   * onGesture receives {kind, direction?, x, y} with the position where the press began. Timers are
   * injected so the tracker runs the same in a page and in a test. */
  function createTracker({onGesture, setTimer = (fn, ms) => setTimeout(fn, ms), clearTimer = id => clearTimeout(id)}) {
    let press = null, cancelled = false;
    const contacts = new Set();
    const stop = () => { if (press && press.timer !== null) clearTimer(press.timer); press = null; };
    const emit = (gesture, at) => onGesture(Object.assign({x: at.x, y: at.y}, gesture));
    return {
      down(id, x, y, t) {
        contacts.add(id);
        if (cancelled) return;
        // A second finger, including one that lands after the first finger's hold already fired, starts a
        // multitouch interaction: no gesture until every finger lifts.
        if (press || contacts.size > 1) { stop(); cancelled = true; return; }
        press = {id, x, y, t, far: false, timer: null};
        const mine = press;
        press.timer = setTimer(() => {
          if (press !== mine || mine.far) return;
          mine.timer = null; press = null;
          emit({kind: 'hold'}, mine);
        }, HOLD_MS);
      },
      move(id, x, y) {
        if (!press || press.id !== id || press.far) return;
        if (Math.hypot(x - press.x, y - press.y) > TAP_SLOP) {
          press.far = true;
          if (press.timer !== null) { clearTimer(press.timer); press.timer = null; }
        }
      },
      up(id, x, y, t) {
        contacts.delete(id);
        if (cancelled) { if (!contacts.size) cancelled = false; return null; }
        if (!press || press.id !== id) return null;
        const begun = press;
        stop();
        const gesture = classify(x - begun.x, y - begun.y, t - begun.t);
        // A hold is only ever delivered by its timer; a late lift without one is no gesture.
        const result = gesture.kind === 'hold' ? {kind: 'none'} : gesture;
        emit(result, begun);
        return result;
      },
      /* cancel(id): that finger was taken by the browser (pointercancel). cancel(): the press is dropped (the
       * screen turned) but every finger still down stays down. Either way a press in progress ends, and while
       * other fingers remain no new press begins until each has lifted. */
      cancel(id = null) {
        if (id !== null) contacts.delete(id);
        stop(); cancelled = contacts.size > 0;
      },
      active: () => press !== null,
    };
  }

  const api = {TAP_SLOP, HOLD_MS, SWIPE_MIN, SWIPE_MS, AXIS_RATIO, GESTURES, classify, actionFor, createTracker};
  root.SimvltaneaTouch = api;
  if (typeof module === 'object' && module.exports) module.exports = api;
})(typeof globalThis === 'object' ? globalThis : this);
