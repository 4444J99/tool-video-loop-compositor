// Performance mode, the page side: full screen, no chrome, every action on the keyboard and on a
// MIDI controller (Web MIDI, where the browser offers it). What each key and control does comes from
// the table in perform.js; this file only applies it to the player and the store.
import {
  ENTER_KEY, LEARN_OFF, MidiMap, actionById, actionForKey, choosePanel, keyName, learnStep, nextMode,
  parseBindings, parseMidi, ratioFromValue, ratioLabel, stepRatio,
} from './perform.js';
import { PRESETS, applyPreset } from './presets.js';

export const MIDI_STORAGE_KEY = 'lab.perform.midi';
// The play modes performance mode steps through: the plain presets, in their table order.
export const MODES = PRESETS.filter((p) => p.kind === 'preset').map((p) => p.id);
// Held keys repeat only for these.
const REPEATABLE = new Set(['panel.prev', 'panel.next', 'clock.slower', 'clock.faster']);
const TYPING = 'input:not([type=file]), textarea, select';

const make = (tag, id, cls) => { const e = document.createElement(tag); if (id) e.id = id; if (cls) e.className = cls; return e; };

export function initPerform({ store, player, start = null, presetSelect = null }) {
  const body = document.body;
  const black = make('div', 'perform-black'); black.hidden = true; black.setAttribute('aria-hidden', 'true');
  const learnBox = make('div', 'perform-learn'); learnBox.hidden = true; learnBox.setAttribute('role', 'status');
  const live = make('div', 'perform-live', 'sr-only'); live.setAttribute('aria-live', 'polite');
  body.append(black, learnBox, live);

  let storage = null;
  try { storage = window.localStorage; } catch { storage = null; }
  let saved = null;
  try { saved = storage ? storage.getItem(MIDI_STORAGE_KEY) : null; } catch { saved = null; }
  const parsed = parseBindings(saved);
  if (parsed.error) console.warn('lab:', parsed.error);
  const map = new MidiMap(parsed.bindings);

  const state = {
    active: false, chosen: 0, mode: presetSelect && MODES.includes(presetSelect.value) ? presetSelect.value : null,
    learn: LEARN_OFF, fullscreen: false, ownFullscreen: false, midi: 'off', inputs: [],
  };
  const announce = (text) => { live.textContent = text; };
  const showLearn = (text) => {
    learnBox.hidden = state.learn.phase === 'off';
    learnBox.textContent = learnBox.hidden ? '' : text;
    announce(text);
  };

  // A short outline on the panel an action touched; the only mark performance mode ever draws.
  let flashTimer = 0;
  function flash(k) {
    for (const p of player.panels) p.root.classList.toggle('perform-chosen', p.k === k);
    clearTimeout(flashTimer);
    flashTimer = setTimeout(() => { for (const p of player.panels) p.root.classList.remove('perform-chosen'); }, 700);
  }

  function setMode(id) {
    const preset = PRESETS.find((p) => p.id === id);
    if (!preset) return;
    if (presetSelect) { presetSelect.value = id; presetSelect.dispatchEvent(new Event('change')); }
    else store.setMany(applyPreset(store.cfg.values, preset));
    state.mode = id;
    announce(`Play mode: ${preset.label}`);
  }

  function setBlackout(on) {
    player.setBlackout(on);
    black.hidden = !player.blackout;
  }

  // Runs one action from the table. `value` is the 0..1 position for a continuous action.
  function run(id, value) {
    const a = actionById[id];
    if (!a) return false;
    const count = player.panels.length;
    if (state.chosen >= count) state.chosen = Math.max(0, count - 1);
    const k = state.chosen;
    switch (a.group === 'panel' && a.panel ? 'panel.select' : id) {
      case 'panel.select': case 'panel.prev': case 'panel.next': {
        const next = choosePanel(k, id, count);
        if (next === null) { announce(`There ${count === 1 ? 'is 1 panel' : `are ${count} panels`}`); return false; }
        state.chosen = next; flash(next); announce(`Panel ${next + 1}`);
        return true;
      }
      case 'panel.mute': {
        if (!count) return false;
        player.toggleList('audio.muted_panels', k + 1);
        flash(k); announce(`Panel ${k + 1} ${store.get('audio.muted_panels').includes(k + 1) ? 'muted' : 'unmuted'}`);
        return true;
      }
      case 'panel.swap': flash(k); return player.swapPanel(k);
      case 'mode.prev': case 'mode.next': {
        const selected = presetSelect && MODES.includes(presetSelect.value) ? presetSelect.value : state.mode;
        setMode(nextMode(MODES, selected, id === 'mode.next' ? 1 : -1)); return true;
      }
      case 'clock.slower': case 'clock.faster': {
        const r = stepRatio(player.ratio(k), id === 'clock.faster' ? 1 : -1);
        player.setRatio(k, r); flash(k); announce(`Panel ${k + 1} clock ${ratioLabel(r)}`);
        return true;
      }
      case 'clock.set': {
        const r = ratioFromValue(value);
        if (r !== player.ratio(k)) { player.setRatio(k, r); flash(k); announce(`Panel ${k + 1} clock ${ratioLabel(r)}`); }
        return true;
      }
      case 'clock.reset': player.resetRatios(); announce('Every clock 1:1'); return true;
      case 'freeze': player.togglePause(); announce(player.paused ? 'Frozen' : 'Released'); return true;
      case 'blackout': setBlackout(!player.blackout); announce(player.blackout ? 'Blackout' : 'Picture back'); return true;
      case 'perform.exit': exit(); return true;
      default: return false;  // midi.learn is handled by the learn state machine
    }
  }

  function saveBindings() {
    try { storage?.setItem(MIDI_STORAGE_KEY, map.serialize()); } catch { /* storage off: bindings last this visit */ }
  }

  function learn(input) {
    const r = learnStep(state.learn, input);
    const was = state.learn.phase;
    state.learn = r.state;
    if (r.bind) { map.bind(r.bind[0], r.bind[1]); saveBindings(); }
    if (r.message) showLearn(r.message);
    else if (was !== 'off' && state.learn.phase === 'off') showLearn('');
    return was !== 'off' || state.learn.phase !== 'off';
  }

  // ---- MIDI ----
  function onMidi(data) {
    const msg = parseMidi(data);
    if (!msg) return null;
    // Keep CC edge state current while inactive; otherwise a release between performances is lost.
    if (!state.active) { map.resolve(msg); return null; }
    if (state.learn.phase === 'control') { learn({ type: 'midi', msg }); return 'learned'; }
    if (state.learn.phase !== 'off') return null;
    const hit = map.resolve(msg);
    if (!hit) return null;
    run(hit.action, hit.value);
    return hit.action;
  }
  function attachInputs(access) {
    state.inputs = [];
    for (const input of access.inputs.values()) {
      input.onmidimessage = (ev) => onMidi(ev.data);
      state.inputs.push(input.name || input.id);
    }
  }
  function requestMidi() {
    if (state.midi !== 'off') return;
    if (typeof navigator.requestMIDIAccess !== 'function') { state.midi = 'unavailable'; return; }
    state.midi = 'pending';
    navigator.requestMIDIAccess({ sysex: false }).then((access) => {
      state.midi = 'on';
      attachInputs(access);
      access.onstatechange = () => attachInputs(access);
    }, () => { state.midi = 'denied'; });
  }

  // ---- entering and leaving ----
  // `fullscreen`: performance mode is shown full screen, so leaving full screen (the browser's own
  // Escape) leaves it too. `ownFullscreen`: performance mode asked for it, so leaving performance mode
  // gives it back; a page already full screen before stays full screen.
  function goFullscreen() {
    const el = document.documentElement;
    if (document.fullscreenElement) { state.fullscreen = true; return; }
    if (!el.requestFullscreen) return;
    el.requestFullscreen().then(() => {
      if (state.active) { state.fullscreen = true; state.ownFullscreen = true; }
      else if (document.fullscreenElement) document.exitFullscreen().catch(() => {});  // left while it was asked for
    }, () => { /* no gesture yet: a click retries */ });
  }
  // Sound asked for when performance mode opened without a gesture (?perform=1) may still be waiting: a
  // trusted key or click in performance mode retries it until the context is running. `started` is not
  // enough: a resume() the browser rejected leaves a started player on a suspended context.
  const retrySound = () => {
    const audio = player.audio;
    if (start && !(audio && audio.started && audio.ctx && audio.ctx.state === 'running')) {
      Promise.resolve(start()).catch(() => {});
    }
  };
  function enter() {
    if (state.active) return;
    if (player.reveal) player.closeReveal(true);
    state.active = true; state.learn = LEARN_OFF;
    state.mode = presetSelect && MODES.includes(presetSelect.value) ? presetSelect.value : state.mode;
    body.classList.add('performing');
    goFullscreen();
    if (start) Promise.resolve(start()).catch(() => {});
    requestMidi();
    announce('Performance mode. Escape or P leaves.');
  }
  function exit() {
    if (!state.active) return;
    state.active = false; state.learn = LEARN_OFF; showLearn('');
    setBlackout(false);
    body.classList.remove('performing');
    for (const p of player.panels) p.root.classList.remove('perform-chosen');
    if (state.ownFullscreen && document.fullscreenElement) document.exitFullscreen().catch(() => {});
    state.fullscreen = false; state.ownFullscreen = false;
    announce('Performance mode off');
  }
  document.addEventListener('fullscreenchange', () => {
    // Leaving full screen with the browser's own Escape leaves performance mode too.
    if (state.fullscreen && !document.fullscreenElement) { state.fullscreen = false; state.ownFullscreen = false; exit(); }
  });

  // Captured before the lab's own keys, so in performance mode the table is the whole keyboard.
  window.addEventListener('keydown', (e) => {
    if (e.metaKey || e.ctrlKey || e.altKey || e.isComposing) return;
    const name = keyName(e);
    if (!state.active) {
      const t = e.target;
      if (name !== ENTER_KEY || (t instanceof Element && t.matches(TYPING)) || player.reveal || e.repeat) return;
      e.preventDefault(); e.stopImmediatePropagation();
      enter();
      return;
    }
    e.preventDefault(); e.stopImmediatePropagation();
    if (e.isTrusted) retrySound();
    if (learn({ type: 'key', name })) return;
    const id = actionForKey(name);
    if (!id || (e.repeat && !REPEATABLE.has(id))) return;
    run(id);
  }, true);

  // Pointers do nothing on stage in performance mode (no reveal, no panel buttons); a click only
  // asks for full screen when the browser refused it without a gesture.
  for (const type of ['click', 'pointerdown', 'dblclick']) {
    window.addEventListener(type, (e) => {
      if (!state.active) return;
      e.preventDefault(); e.stopImmediatePropagation();
      if (type === 'click') { goFullscreen(); if (e.isTrusted) retrySound(); }
    }, true);
  }

  if (new URLSearchParams(location.search).get('perform') === '1') enter();

  return {
    enter, exit, run,
    midi: (bytes) => onMidi(Uint8Array.from(bytes)),
    key: (name) => { if (!state.active) return false; retrySound(); if (learn({ type: 'key', name })) return true; const id = actionForKey(name); return id ? run(id) : false; },
    state: () => ({
      active: state.active, chosen: state.chosen, mode: state.mode, learn: state.learn.phase, fullscreen: state.fullscreen,
      learnAction: state.learn.action, blackout: player.blackout, frozen: player.paused, midi: state.midi,
      inputs: state.inputs.slice(), bindings: JSON.parse(map.serialize()).bindings,
    }),
  };
}
