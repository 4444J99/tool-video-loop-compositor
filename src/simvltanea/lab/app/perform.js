// Performance mode: the one table of actions that the keyboard, MIDI controllers and the printable
// key map all read. Pure: no DOM, no clocks, no Web MIDI objects. perform_view.js drives the page
// with it, scripts/gen_keymap.mjs prints app/keymap.html from it, and tests/unit/perform.test.mjs
// checks it.

// Clock ratios a panel can run at relative to the shared speed, slowest first. Exact rationals
// [numerator, denominator]; 1:1 is the default for every panel.
export const RATIOS = Object.freeze([[1, 4], [1, 3], [1, 2], [2, 3], [3, 4], [1, 1], [4, 3], [3, 2], [2, 1], [3, 1], [4, 1]]
  .map((r) => Object.freeze(r)));
export const RATIO_ONE = RATIOS.findIndex(([n, d]) => n === d);
// Browsers accept playback rates from 1/16 to 16; a ratio times the speed is clamped to that range.
export const RATE_MIN = 0.0625;
export const RATE_MAX = 16;
// Panels 1 to 10 have their own key (1 to 9, then 0); the others are reached with [ and ].
export const DIRECT_PANELS = 10;

const A = (id, group, label, keys, midi, extra = {}) =>
  Object.freeze({ id, group, label, keys: Object.freeze(keys), midi: Object.freeze(midi), continuous: false, ...extra });

// Every action, in the order the key map prints them. `keys` are normalized key names (see keyName),
// `midi` the default controls (see controlId). A continuous action takes a 0..1 value from a knob
// or fader; every other action is a trigger.
export const ACTIONS = Object.freeze([
  ...Array.from({ length: DIRECT_PANELS }, (_, i) => A(`panel.select.${i + 1}`, 'panel', `Choose panel ${i + 1}`,
    [i === 9 ? '0' : String(i + 1)], [`note:${36 + i}`], { panel: i + 1 })),
  A('panel.prev', 'panel', 'Choose the previous panel', ['[', 'ArrowLeft'], ['note:46']),
  A('panel.next', 'panel', 'Choose the next panel', [']', 'ArrowRight'], ['note:47']),
  A('panel.mute', 'panel', 'Mute or unmute the chosen panel', ['m'], ['note:48']),
  A('panel.swap', 'panel', 'Swap the chosen panel to the next clip its play mode picks', ['n'], ['note:49']),
  A('mode.prev', 'mode', 'Previous play mode', [','], ['note:50']),
  A('mode.next', 'mode', 'Next play mode', ['.'], ['note:51']),
  A('clock.slower', 'clock', 'Chosen panel: one clock ratio slower', ['-'], ['note:52']),
  A('clock.faster', 'clock', 'Chosen panel: one clock ratio faster', ['=', '+'], ['note:53']),
  A('clock.reset', 'clock', 'Every panel back to the 1:1 clock ratio', ['c'], ['note:54']),
  A('clock.set', 'clock', 'Chosen panel: clock ratio from a knob or fader, slowest to fastest', [], ['cc:1'], { continuous: true }),
  A('freeze', 'show', 'Freeze or release picture and sound', ['Space', 'f'], ['note:55']),
  A('blackout', 'show', 'Blackout (black picture, silence) or back', ['b'], ['note:56']),
  A('midi.learn', 'setup', 'MIDI learn: press L, then an action\'s key, then move a control', ['l'], []),
  A('perform.exit', 'setup', 'Leave performance mode', ['Escape', 'p'], []),
]);

export const GROUPS = Object.freeze([
  ['panel', 'Panels'], ['mode', 'Play mode'], ['clock', 'Clock ratio'], ['show', 'Show'], ['setup', 'Setup'],
]);

export const actionById = Object.freeze(Object.fromEntries(ACTIONS.map((a) => [a.id, a])));

// The key that enters performance mode from the lab.
export const ENTER_KEY = 'p';

// A keyboard event's key as the table spells it: single characters in lower case, the space bar as
// "Space", named keys (Escape, ArrowLeft) as the browser names them.
export function keyName(event) {
  if (!event) return '';
  if (event.code === 'Space' || event.key === ' ' || event.key === 'Spacebar') return 'Space';
  const key = typeof event.key === 'string' ? event.key : '';
  return key.length === 1 ? key.toLowerCase() : key;
}

function indexKeys() {
  const out = new Map();
  for (const a of ACTIONS) for (const k of a.keys) {
    if (out.has(k)) throw new Error(`key ${k} is bound to both ${out.get(k)} and ${a.id}`);
    out.set(k, a.id);
  }
  return out;
}
export const KEY_ACTIONS = indexKeys();

export function actionForKey(name) { return KEY_ACTIONS.get(name) ?? null; }

// ---- MIDI ----

const CONTROL = /^(note|cc):(\d{1,3})$/;

// One MIDI message (an array of bytes) as {kind, channel, number, value}, or null when it is not a
// note-on or a control change. A note-on with velocity 0 is a note-off and is ignored, like every
// other message (note-off, clock, aftertouch, sysex).
export function parseMidi(data) {
  if (!data || data.length < 3) return null;
  const status = data[0] & 0xf0, channel = (data[0] & 0x0f) + 1;
  const number = data[1] & 0x7f, value = data[2] & 0x7f;
  if (status === 0x90 && value > 0) return { kind: 'note', channel, number, value };
  if (status === 0xb0) return { kind: 'cc', channel, number, value };
  return null;
}

// A control's binding name: "note:36" or "cc:1". Bindings listen on every channel.
export function controlId(msg) { return `${msg.kind}:${msg.number}`; }

export function validControl(id) {
  const m = CONTROL.exec(id);
  return !!m && Number(m[2]) <= 127;
}

const NOTE_NAMES = ['C', 'C#', 'D', 'D#', 'E', 'F', 'F#', 'G', 'G#', 'A', 'A#', 'B'];
// "note 36 (C2)" with middle C (60) as C4, or "CC 1".
export function controlLabel(id) {
  const m = CONTROL.exec(id);
  if (!m) return id;
  const n = Number(m[2]);
  return m[1] === 'cc' ? `CC ${n}` : `note ${n} (${NOTE_NAMES[n % 12]}${Math.floor(n / 12) - 1})`;
}

// The default bindings: control -> action, from the table.
export function defaultBindings() {
  const out = {};
  for (const a of ACTIONS) for (const c of a.midi) out[c] = a.id;
  return out;
}

// A binding is usable when the control is valid and its kind suits the action: a continuous action
// needs a control change (a key has no position); a trigger takes a note or a control change.
export function bindingAllowed(control, actionId) {
  const a = actionById[actionId];
  if (!a || !validControl(control)) return false;
  return !a.continuous || control.startsWith('cc:');
}

// Bindings in canonical form: sorted by kind then number, as text. Same bindings, same bytes.
export function serializeBindings(bindings) {
  const ids = Object.keys(bindings).filter((c) => bindingAllowed(c, bindings[c]));
  ids.sort((a, b) => {
    const [ka, na] = a.split(':'), [kb, nb] = b.split(':');
    return ka === kb ? Number(na) - Number(nb) : (ka < kb ? -1 : 1);
  });
  return JSON.stringify({ v: 1, bindings: Object.fromEntries(ids.map((c) => [c, bindings[c]])) });
}

// Reads saved bindings. Anything unreadable falls back to the defaults, with the reason.
export function parseBindings(text) {
  if (text === null || text === undefined || text === '') return { bindings: defaultBindings(), error: null };
  let json;
  try { json = JSON.parse(text); } catch { return { bindings: defaultBindings(), error: 'saved MIDI bindings are not JSON' }; }
  if (!json || json.v !== 1 || !json.bindings || typeof json.bindings !== 'object' || Array.isArray(json.bindings)) {
    return { bindings: defaultBindings(), error: 'saved MIDI bindings have an unknown format' };
  }
  const out = {}, bad = [];
  for (const [c, id] of Object.entries(json.bindings)) {
    if (typeof id === 'string' && bindingAllowed(c, id)) out[c] = id; else bad.push(c);
  }
  return { bindings: out, error: bad.length ? `ignored ${bad.length} unusable MIDI binding${bad.length === 1 ? '' : 's'}` : null };
}

// Turns MIDI messages into actions. Notes trigger on note-on. A control change bound to a trigger
// fires once each time it rises through the middle (64), so a button that sends 127 then 0 fires
// once; bound to a continuous action it reports value / 127.
export class MidiMap {
  constructor(bindings = defaultBindings()) {
    this.bindings = { ...bindings };
    this.last = new Map();
  }

  resolve(msg) {
    if (!msg) return null;
    const control = controlId(msg);
    const id = this.bindings[control];
    const prev = this.last.get(control);
    if (msg.kind === 'cc') this.last.set(control, msg.value);
    if (!id) return null;
    const a = actionById[id];
    if (a.continuous) return msg.kind === 'cc' ? { action: id, value: msg.value / 127 } : null;
    if (msg.kind === 'note') return { action: id };
    return msg.value >= 64 && (prev === undefined || prev < 64) ? { action: id } : null;
  }

  // Binds a control to an action, replacing what that control did before. Returns false when the
  // pair is not allowed (see bindingAllowed).
  bind(control, actionId) {
    if (!bindingAllowed(control, actionId)) return false;
    this.bindings[control] = actionId;
    this.last.delete(control);
    return true;
  }

  controlsFor(actionId) {
    return Object.keys(this.bindings).filter((c) => this.bindings[c] === actionId).sort();
  }

  serialize() { return serializeBindings(this.bindings); }
}

// MIDI learn as a small state machine: off -> waiting for an action key -> waiting for a control.
// learnStep(state, input) returns {state, bind?: [control, action], message}. Input is
// {type: 'key', name} or {type: 'midi', msg}. Escape or L again cancels.
export const LEARN_OFF = Object.freeze({ phase: 'off', action: null });

export function learnStep(state, input) {
  const s = state || LEARN_OFF;
  if (s.phase === 'off') {
    if (input.type === 'key' && actionForKey(input.name) === 'midi.learn') {
      return { state: { phase: 'action', action: null }, message: 'MIDI learn: press the key of the action to map' };
    }
    return { state: s, message: null };
  }
  if (input.type === 'key' && (input.name === 'Escape' || actionForKey(input.name) === 'midi.learn')) {
    return { state: LEARN_OFF, message: 'MIDI learn cancelled' };
  }
  if (s.phase === 'action') {
    if (input.type !== 'key') return { state: s, message: null };
    const id = actionForKey(input.name);
    if (!id || id === 'perform.exit') return { state: s, message: `MIDI learn: ${input.name} is not an action key` };
    return { state: { phase: 'control', action: id }, message: `MIDI learn: move a control for "${actionById[id].label}"` };
  }
  // phase === 'control'
  if (input.type === 'key') {
    // Another action key retargets the control about to be learned.
    const id = actionForKey(input.name);
    if (id && id !== 'perform.exit') return { state: { phase: 'control', action: id }, message: `MIDI learn: move a control for "${actionById[id].label}"` };
    return { state: s, message: null };
  }
  if (!input.msg) return { state: s, message: null };
  const control = controlId(input.msg);
  // A knob or fader (a control change) moved while learning a clock step learns the clock knob instead:
  // clock.set has no key of its own, so this is how it is learned.
  const step = s.action === 'clock.slower' || s.action === 'clock.faster';
  const action = input.msg.kind === 'cc' && step ? 'clock.set' : s.action;
  return { state: LEARN_OFF, bind: [control, action], message: `${controlLabel(control)} now does "${actionById[action].label}"` };
}

// ---- clock ratios ----

export function ratioLabel(index) {
  const [n, d] = RATIOS[clampIndex(index)];
  return `${n}:${d}`;
}
export function ratioValue(index) {
  const [n, d] = RATIOS[clampIndex(index)];
  return n / d;
}
function clampIndex(index) {
  return Number.isInteger(index) ? Math.min(RATIOS.length - 1, Math.max(0, index)) : RATIO_ONE;
}
export function stepRatio(index, direction) { return clampIndex(clampIndex(index) + Math.sign(direction)); }
// A 0..1 knob position on the ladder: 0 is the slowest ratio, 1 the fastest, the middle 1:1.
export function ratioFromValue(value) {
  const v = Number.isFinite(value) ? Math.min(1, Math.max(0, value)) : 0.5;
  return Math.round(v * (RATIOS.length - 1));
}
// The playback rate of a panel: shared speed times its ratio, inside what browsers accept.
export function panelRate(speed, index) {
  const r = speed * ratioValue(index);
  return Math.min(RATE_MAX, Math.max(RATE_MIN, Math.round(r * 1e6) / 1e6));
}

// ---- panels and modes ----

// The chosen panel after a select / prev / next, for N panels (0-based, wraps around).
export function choosePanel(current, actionId, count) {
  if (count < 1) return 0;
  const a = actionById[actionId];
  if (a && a.panel) return a.panel <= count ? a.panel - 1 : null;
  const cur = Math.min(count - 1, Math.max(0, current | 0));
  if (actionId === 'panel.prev') return (cur - 1 + count) % count;
  if (actionId === 'panel.next') return (cur + 1) % count;
  return cur;
}

// The next play mode in `modes` (ids) after `current`, wrapping; from an unknown or custom mode
// forward starts at the first and backward at the last.
export function nextMode(modes, current, direction) {
  if (!modes.length) return null;
  const at = modes.indexOf(current);
  if (at < 0) return direction > 0 ? modes[0] : modes[modes.length - 1];
  return modes[(at + (direction > 0 ? 1 : -1) + modes.length) % modes.length];
}

// ---- the printable key map ----

const KEY_LABELS = { Space: 'Space', Escape: 'Esc', ArrowLeft: '←', ArrowRight: '→' };
export function keyLabel(name) { return KEY_LABELS[name] || (name.length === 1 ? name.toUpperCase() : name); }

const esc = (s) => String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');

// The one-page key map as a complete HTML document. Same table, same bytes.
export function keymapHtml() {
  const rows = [];
  for (const [group, title] of GROUPS) {
    rows.push(`<tr class="group"><th colspan="3" scope="colgroup">${esc(title)}</th></tr>`);
    for (const a of ACTIONS.filter((x) => x.group === group)) {
      const keys = a.keys.length ? a.keys.map((k) => `<kbd>${esc(keyLabel(k))}</kbd>`).join(' ') : '—';
      const midi = a.midi.length ? a.midi.map((c) => esc(controlLabel(c))).join(', ') : '—';
      rows.push(`<tr><td class="keys">${keys}</td><td>${esc(a.label)}</td><td class="midi">${midi}</td></tr>`);
    }
  }
  const ladder = RATIOS.map((_, i) => (i === RATIO_ONE ? `<b>${ratioLabel(i)}</b>` : ratioLabel(i))).join(' · ');
  return `<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Performance key map</title>
<!-- Generated by src/simvltanea/lab/scripts/gen_keymap.mjs from app/perform.js; do not edit. -->
<style>
@page { size: auto; margin: 12mm; }
* { box-sizing: border-box; }
body { margin: 0 auto; max-width: 190mm; padding: 16px; font: 10.5pt/1.3 system-ui, -apple-system, "Segoe UI", Roboto, sans-serif; color: #111; background: #fff; }
h1 { font-size: 15pt; margin: 0 0 2px; }
p { margin: 4px 0; }
table { width: 100%; border-collapse: collapse; margin: 8px 0; }
td, th { padding: 2.5px 6px; border-bottom: 1px solid #ccc; text-align: left; vertical-align: top; }
tr.group th { padding-top: 8px; border-bottom: 2px solid #111; font-size: 9pt; letter-spacing: .12em; text-transform: uppercase; }
td.keys { white-space: nowrap; width: 22%; }
td.midi { white-space: nowrap; width: 26%; color: #333; }
kbd { display: inline-block; min-width: 1.6em; padding: 0 4px; border: 1px solid #555; border-radius: 3px; font: 600 9.5pt ui-monospace, monospace; text-align: center; }
.small { font-size: 9pt; color: #333; }
@media print { body { padding: 0; } tr { break-inside: avoid; } }
</style>
</head>
<body>
<h1>Performance key map</h1>
<p>The lab in performance mode: full screen, nothing on screen but the panels. Press <kbd>P</kbd> in the lab (or open it with <code>?perform=1</code>) to enter.</p>
<table>
<thead><tr><th scope="col">Keys</th><th scope="col">Action</th><th scope="col">MIDI (default)</th></tr></thead>
<tbody>
${rows.join('\n')}
</tbody>
</table>
<p class="small">Clock ratios, slowest to fastest: ${ladder}. A panel plays at the shared speed times its ratio.</p>
<p class="small">MIDI bindings listen on every channel. A control change bound to a trigger fires each time it rises through 64. Learned bindings replace the defaults for that control and are kept in this browser.</p>
</body>
</html>
`;
}
