import test from 'node:test';
import assert from 'node:assert/strict';
import {
  ACTIONS, GROUPS, KEY_ACTIONS, RATIOS, RATIO_ONE, RATE_MAX, RATE_MIN, DIRECT_PANELS, ENTER_KEY, LEARN_OFF, MidiMap,
  actionById, actionForKey, bindingAllowed, choosePanel, controlId, controlLabel, defaultBindings, keyLabel, keyName,
  keymapHtml, learnStep, nextMode, panelRate, parseBindings, parseMidi, ratioFromValue, ratioLabel, ratioValue,
  serializeBindings, stepRatio, validControl,
} from '../../app/perform.js';
import { PRESETS, presetById } from '../../app/presets.js';
import { defaults } from '../../app/params.js';
import { Scheduler } from '../../app/engine.js';
import { makeRecords } from './helpers.mjs';

const REQUIRED = ['panel.prev', 'panel.next', 'panel.mute', 'panel.swap', 'mode.prev', 'mode.next', 'clock.slower', 'clock.faster',
  'clock.reset', 'clock.set', 'freeze', 'blackout', 'midi.learn', 'perform.exit'];

// ---- the action table ----

test('the table holds every action the issue asks for, with unique ids', () => {
  const ids = ACTIONS.map((a) => a.id);
  assert.equal(new Set(ids).size, ids.length);
  for (const id of REQUIRED) assert.ok(actionById[id], id);
  for (let n = 1; n <= DIRECT_PANELS; n++) assert.equal(actionById[`panel.select.${n}`].panel, n);
});

test('every action is in a known group, labelled, and frozen', () => {
  const groups = new Set(GROUPS.map(([g]) => g));
  for (const a of ACTIONS) {
    assert.ok(groups.has(a.group), a.id);
    assert.ok(a.label.length > 3, a.id);
    assert.ok(Object.isFrozen(a) && Object.isFrozen(a.keys) && Object.isFrozen(a.midi), a.id);
  }
  assert.ok(Object.isFrozen(ACTIONS));
});

test('every action except a continuous one has a key, and no key is bound twice', () => {
  const seen = new Map();
  for (const a of ACTIONS) {
    if (!a.continuous) assert.ok(a.keys.length >= 1, `${a.id} has no key`);
    for (const k of a.keys) { assert.ok(!seen.has(k), `${k} twice`); seen.set(k, a.id); }
  }
  assert.equal(KEY_ACTIONS.size, seen.size);
  for (const [k, id] of seen) assert.equal(actionForKey(k), id);
  assert.equal(actionForKey('q'), null);
});

test('the keys the performer needs', () => {
  assert.equal(actionForKey('1'), 'panel.select.1');
  assert.equal(actionForKey('9'), 'panel.select.9');
  assert.equal(actionForKey('0'), 'panel.select.10');
  assert.equal(actionForKey('m'), 'panel.mute');
  assert.equal(actionForKey('n'), 'panel.swap');
  assert.equal(actionForKey('.'), 'mode.next');
  assert.equal(actionForKey(','), 'mode.prev');
  assert.equal(actionForKey('-'), 'clock.slower');
  assert.equal(actionForKey('='), 'clock.faster');
  assert.equal(actionForKey('+'), 'clock.faster');
  assert.equal(actionForKey('Space'), 'freeze');
  assert.equal(actionForKey('b'), 'blackout');
  assert.equal(actionForKey('Escape'), 'perform.exit');
  assert.equal(actionForKey(ENTER_KEY), 'perform.exit', 'the key that enters also leaves');
});

test('keyName normalizes browser key events', () => {
  assert.equal(keyName({ key: ' ', code: 'Space' }), 'Space');
  assert.equal(keyName({ key: 'Spacebar' }), 'Space');
  assert.equal(keyName({ key: 'M', code: 'KeyM' }), 'm');
  assert.equal(keyName({ key: 'Escape', code: 'Escape' }), 'Escape');
  assert.equal(keyName({ key: 'ArrowLeft' }), 'ArrowLeft');
  assert.equal(keyName({ key: '+', code: 'Equal' }), '+');
  assert.equal(keyName(null), '');
  assert.equal(keyName({}), '');
});

test('key labels', () => {
  assert.equal(keyLabel('Space'), 'Space');
  assert.equal(keyLabel('Escape'), 'Esc');
  assert.equal(keyLabel('ArrowLeft'), '←');
  assert.equal(keyLabel('m'), 'M');
  assert.equal(keyLabel('['), '[');
});

// ---- MIDI ----

test('parseMidi reads note-on and control change on any channel and ignores the rest', () => {
  assert.deepEqual(parseMidi([0x90, 36, 100]), { kind: 'note', channel: 1, number: 36, value: 100 });
  assert.deepEqual(parseMidi([0x9f, 60, 1]), { kind: 'note', channel: 16, number: 60, value: 1 });
  assert.deepEqual(parseMidi([0xb2, 1, 64]), { kind: 'cc', channel: 3, number: 1, value: 64 });
  assert.equal(parseMidi([0x90, 36, 0]), null, 'note-on at velocity 0 is a note-off');
  assert.equal(parseMidi([0x80, 36, 64]), null, 'note-off');
  assert.equal(parseMidi([0xe0, 0, 64]), null, 'pitch bend');
  assert.equal(parseMidi([0xf8]), null, 'clock');
  assert.equal(parseMidi(Uint8Array.from([0x90, 0xff, 0xff])).number, 127, 'data bytes are masked to 7 bits');
  assert.equal(parseMidi(null), null);
});

test('controls: ids, validity and labels', () => {
  assert.equal(controlId({ kind: 'note', number: 36 }), 'note:36');
  assert.equal(controlId({ kind: 'cc', number: 7 }), 'cc:7');
  for (const ok of ['note:0', 'note:127', 'cc:1']) assert.ok(validControl(ok), ok);
  for (const bad of ['note:128', 'cc:-1', 'pb:1', 'note:', 'note:1x', '']) assert.ok(!validControl(bad), bad);
  assert.equal(controlLabel('note:60'), 'note 60 (C4)');
  assert.equal(controlLabel('note:36'), 'note 36 (C2)');
  assert.equal(controlLabel('note:49'), 'note 49 (C#3)');
  assert.equal(controlLabel('cc:1'), 'CC 1');
});

test('default bindings come from the table, one control per action at most, all allowed', () => {
  const b = defaultBindings();
  for (const [c, id] of Object.entries(b)) { assert.ok(bindingAllowed(c, id), c); assert.ok(actionById[id].midi.includes(c)); }
  for (const a of ACTIONS) for (const c of a.midi) assert.equal(b[c], a.id);
  assert.equal(b['note:36'], 'panel.select.1');
  assert.equal(b['note:45'], 'panel.select.10');
  assert.equal(b['cc:1'], 'clock.set');
  // every trigger an audience sees has a default control: panels, mute, swap, modes, clock, freeze, blackout
  for (const id of REQUIRED.filter((x) => x !== 'midi.learn' && x !== 'perform.exit')) assert.ok(actionById[id].midi.length, id);
});

test('bindingAllowed: continuous actions need a control change', () => {
  assert.ok(bindingAllowed('cc:5', 'clock.set'));
  assert.ok(!bindingAllowed('note:5', 'clock.set'));
  assert.ok(bindingAllowed('cc:5', 'freeze'));
  assert.ok(bindingAllowed('note:5', 'freeze'));
  assert.ok(!bindingAllowed('note:5', 'nothing'));
  assert.ok(!bindingAllowed('note:500', 'freeze'));
});

test('MidiMap: notes trigger, CC triggers fire once per rise through 64, continuous CCs report a value', () => {
  const m = new MidiMap();
  assert.deepEqual(m.resolve(parseMidi([0x90, 48, 90])), { action: 'panel.mute' });
  assert.deepEqual(m.resolve(parseMidi([0x99, 48, 1])), { action: 'panel.mute' }, 'any channel');
  assert.equal(m.resolve(parseMidi([0x90, 99, 90])), null, 'unbound note');
  assert.equal(m.resolve(parseMidi([0x90, 48, 0])), null, 'note-off');
  assert.deepEqual(m.resolve(parseMidi([0xb0, 1, 0])), { action: 'clock.set', value: 0 });
  assert.deepEqual(m.resolve(parseMidi([0xb0, 1, 127])), { action: 'clock.set', value: 1 });
  assert.ok(m.bind('cc:20', 'blackout'));
  const cc = (v) => m.resolve(parseMidi([0xb0, 20, v]));
  assert.deepEqual(cc(127), { action: 'blackout' }, 'first press');
  assert.equal(cc(100), null, 'still held');
  assert.equal(cc(0), null, 'release');
  assert.deepEqual(cc(64), { action: 'blackout' }, 'pressed again');
  assert.equal(m.resolve(null), null);
});

test('MidiMap.bind replaces what a control did and refuses bad pairs', () => {
  const m = new MidiMap();
  assert.ok(m.bind('note:36', 'blackout'));
  assert.deepEqual(m.resolve(parseMidi([0x90, 36, 100])), { action: 'blackout' });
  assert.deepEqual(m.controlsFor('blackout'), ['note:36', 'note:56']);
  assert.ok(!m.bind('note:1', 'clock.set'));
  assert.ok(!m.bind('note:1', 'nope'));
  assert.equal(m.bindings['note:1'], undefined);
});

test('bindings serialize canonically: same bindings, same bytes, whatever the insertion order', () => {
  const a = serializeBindings({ 'note:40': 'freeze', 'cc:2': 'blackout', 'note:3': 'panel.mute', 'cc:10': 'clock.set' });
  const b = serializeBindings({ 'cc:10': 'clock.set', 'note:3': 'panel.mute', 'cc:2': 'blackout', 'note:40': 'freeze' });
  assert.equal(a, b);
  assert.equal(a, '{"v":1,"bindings":{"cc:2":"blackout","cc:10":"clock.set","note:3":"panel.mute","note:40":"freeze"}}');
  assert.equal(new MidiMap().serialize(), serializeBindings(defaultBindings()));
  assert.equal(serializeBindings({ 'note:1': 'clock.set', 'bad': 'freeze' }), '{"v":1,"bindings":{}}', 'unusable pairs are dropped');
});

test('parseBindings round-trips and falls back to the defaults with a reason', () => {
  const m = new MidiMap();
  m.bind('cc:30', 'mode.next');
  const back = parseBindings(m.serialize());
  assert.equal(back.error, null);
  assert.deepEqual(back.bindings, m.bindings);
  assert.deepEqual(parseBindings(null), { bindings: defaultBindings(), error: null });
  assert.deepEqual(parseBindings(''), { bindings: defaultBindings(), error: null });
  assert.equal(parseBindings('{').error, 'saved MIDI bindings are not JSON');
  assert.deepEqual(parseBindings('{').bindings, defaultBindings());
  assert.equal(parseBindings('{"v":2,"bindings":{}}').error, 'saved MIDI bindings have an unknown format');
  assert.equal(parseBindings('{"v":1,"bindings":[]}').error, 'saved MIDI bindings have an unknown format');
  const partial = parseBindings('{"v":1,"bindings":{"note:1":"freeze","note:2":"gone","note:3":"clock.set"}}');
  assert.deepEqual(partial.bindings, { 'note:1': 'freeze' });
  assert.equal(partial.error, 'ignored 2 unusable MIDI bindings');
});

// ---- MIDI learn ----

const key = (name) => ({ type: 'key', name });
const midi = (bytes) => ({ type: 'midi', msg: parseMidi(bytes) });

test('learn: L, an action key, then a control binds that control', () => {
  let r = learnStep(LEARN_OFF, key('l'));
  assert.equal(r.state.phase, 'action');
  r = learnStep(r.state, key('b'));
  assert.deepEqual(r.state, { phase: 'control', action: 'blackout' });
  r = learnStep(r.state, midi([0x90, 70, 100]));
  assert.deepEqual(r.bind, ['note:70', 'blackout']);
  assert.equal(r.state, LEARN_OFF);
  assert.equal(r.message, 'note 70 (A#4) now does "Blackout (black picture, silence) or back"');
});

test('learn: off ignores everything but L; Escape or L cancels; non-action keys are refused', () => {
  assert.equal(learnStep(LEARN_OFF, key('b')).state, LEARN_OFF);
  assert.equal(learnStep(LEARN_OFF, midi([0x90, 1, 1])).state, LEARN_OFF);
  assert.equal(learnStep(undefined, key('m')).state, LEARN_OFF);
  const waiting = learnStep(LEARN_OFF, key('l')).state;
  assert.equal(learnStep(waiting, key('Escape')).state, LEARN_OFF);
  assert.equal(learnStep(waiting, key('l')).state, LEARN_OFF);
  assert.equal(learnStep(waiting, key('q')).state, waiting);
  assert.equal(learnStep(waiting, key('p')).state, waiting, 'leaving cannot be learned');
  assert.equal(learnStep(waiting, midi([0x90, 1, 1])).state, waiting, 'a control before an action does nothing');
  const control = learnStep(waiting, key('m')).state;
  assert.equal(learnStep(control, key('Escape')).state, LEARN_OFF);
  assert.deepEqual(learnStep(control, key('n')).state, { phase: 'control', action: 'panel.swap' }, 'another action key retargets');
  assert.equal(learnStep(control, { type: 'midi', msg: null }).state, control);
});

test('learn: a knob moved while learning a clock step learns the clock knob', () => {
  const s = learnStep(learnStep(LEARN_OFF, key('l')).state, key('=')).state;
  assert.deepEqual(learnStep(s, midi([0xb0, 21, 10])).bind, ['cc:21', 'clock.set']);
  assert.deepEqual(learnStep(s, midi([0x90, 21, 10])).bind, ['note:21', 'clock.faster'], 'a pad still learns the step');
  const reset = learnStep(learnStep(LEARN_OFF, key('l')).state, key('c')).state;
  assert.deepEqual(learnStep(reset, midi([0xb0, 22, 127])).bind, ['cc:22', 'clock.reset']);
});

test('every learn result is a binding MidiMap accepts', () => {
  for (const a of ACTIONS) for (const k of a.keys) {
    const s = learnStep(learnStep(LEARN_OFF, key('l')).state, key(k)).state;
    if (s.phase !== 'control') continue;
    for (const bytes of [[0x90, 10, 1], [0xb0, 10, 1]]) {
      const r = learnStep(s, midi(bytes));
      assert.ok(new MidiMap({}).bind(...r.bind), `${k} ${bytes}`);
    }
  }
});

// ---- clock ratios ----

test('the ratio ladder is sorted, exact, and centred on 1:1', () => {
  const values = RATIOS.map(([n, d]) => n / d);
  for (let i = 1; i < values.length; i++) assert.ok(values[i] > values[i - 1]);
  assert.equal(ratioLabel(RATIO_ONE), '1:1');
  assert.equal(ratioValue(RATIO_ONE), 1);
  assert.equal(RATIO_ONE, (RATIOS.length - 1) / 2);
  assert.equal(ratioLabel(0), '1:4');
  assert.equal(ratioLabel(RATIOS.length - 1), '4:1');
  assert.equal(ratioLabel(undefined), '1:1');
  assert.equal(ratioLabel(99), '4:1');
});

test('stepRatio moves one rung and stops at the ends', () => {
  assert.equal(stepRatio(RATIO_ONE, 1), RATIO_ONE + 1);
  assert.equal(stepRatio(RATIO_ONE, -1), RATIO_ONE - 1);
  assert.equal(stepRatio(0, -1), 0);
  assert.equal(stepRatio(RATIOS.length - 1, 1), RATIOS.length - 1);
  assert.equal(stepRatio(undefined, 1), RATIO_ONE + 1);
  assert.equal(ratioLabel(stepRatio(RATIO_ONE, 1)), '4:3');
  assert.equal(ratioLabel(stepRatio(RATIO_ONE, -1)), '3:4');
});

test('ratioFromValue maps a knob across the ladder', () => {
  assert.equal(ratioFromValue(0), 0);
  assert.equal(ratioFromValue(1), RATIOS.length - 1);
  assert.equal(ratioFromValue(0.5), RATIO_ONE);
  assert.equal(ratioFromValue(64 / 127), RATIO_ONE, 'a centred knob is 1:1');
  assert.equal(ratioFromValue(-3), 0);
  assert.equal(ratioFromValue(NaN), RATIO_ONE);
});

test('panelRate multiplies the speed by the ratio inside browser limits', () => {
  assert.equal(panelRate(1, RATIO_ONE), 1);
  assert.equal(panelRate(0.5, RATIOS.length - 1), 2);
  assert.equal(panelRate(1, RATIOS.findIndex(([n, d]) => n === 2 && d === 3)), 0.666667);
  assert.equal(panelRate(0.25, 0), RATE_MIN);
  assert.equal(panelRate(8, RATIOS.length - 1), RATE_MAX);
});

// ---- panels and modes ----

test('choosePanel selects, wraps and refuses panels that do not exist', () => {
  assert.equal(choosePanel(0, 'panel.select.3', 4), 2);
  assert.equal(choosePanel(0, 'panel.select.5', 4), null);
  assert.equal(choosePanel(0, 'panel.next', 4), 1);
  assert.equal(choosePanel(3, 'panel.next', 4), 0);
  assert.equal(choosePanel(0, 'panel.prev', 4), 3);
  assert.equal(choosePanel(9, 'panel.prev', 4), 2, 'a chosen panel past the end is clamped first');
  assert.equal(choosePanel(2, 'freeze', 4), 2);
  assert.equal(choosePanel(2, 'panel.next', 0), 0);
});

test('nextMode steps through the play modes and wraps', () => {
  const modes = PRESETS.filter((p) => p.kind === 'preset').map((p) => p.id);
  assert.ok(modes.length >= 16);
  assert.equal(nextMode(modes, null, 1), modes[0]);
  assert.equal(nextMode(modes, null, -1), modes[modes.length - 1]);
  assert.equal(nextMode(modes, 'scene_one_big', 1), modes[0], 'a scene counts as custom');
  assert.equal(nextMode(modes, modes[0], 1), modes[1]);
  assert.equal(nextMode(modes, modes[0], -1), modes[modes.length - 1]);
  assert.equal(nextMode(modes, modes[modes.length - 1], 1), modes[0]);
  assert.equal(nextMode([], 'x', 1), null);
  for (const id of modes) assert.equal(presetById[id].kind, 'preset');
});

test('Scheduler.swap makes one panel pick its next clip at the next tick', () => {
  const recs = makeRecords(60, 3);
  const p = { ...defaults(), 'timing.hold_min': 30, 'timing.hold_max': 30 };
  const s = new Scheduler(recs, p, 4, 11);
  s.tick(0);
  const before = s.onScreen();
  assert.deepEqual(s.tick(1), [], 'nothing is due before the hold ends');
  assert.ok(s.swap(2, 1));
  const changes = s.tick(1);
  assert.equal(changes.length, 1);
  assert.equal(changes[0].panel, 2);
  assert.equal(changes[0].prev, before[2]);
  assert.notEqual(changes[0].clip, before[2]);
  const after = s.onScreen();
  assert.deepEqual([after[0], after[1], after[3]], [before[0], before[1], before[3]], 'the other panels keep their clips');
  assert.equal(new Set(after).size, 4, 'no duplicates');
  assert.ok(!s.swap(9, 1));
});

test('Scheduler.swap is deterministic for a seed', () => {
  const run = () => {
    const s = new Scheduler(makeRecords(60, 3), { ...defaults() }, 3, 5);
    s.tick(0);
    const seen = [];
    for (let i = 1; i <= 5; i++) { s.swap(i % 3, i * 0.1); seen.push(s.tick(i * 0.1).map((c) => c.clip)); }
    return JSON.stringify(seen);
  };
  assert.equal(run(), run());
});

// ---- the printable key map ----

test('the key map lists every action with its keys and default MIDI controls', () => {
  const html = keymapHtml();
  assert.ok(html.startsWith('<!doctype html>\n'));
  assert.ok(html.endsWith('</html>\n'));
  for (const a of ACTIONS) {
    assert.ok(html.includes(a.label.replace(/'/g, '\'').replace(/"/g, '&quot;')), a.id);
    for (const c of a.midi) assert.ok(html.includes(controlLabel(c)), c);
  }
  for (const [, title] of GROUPS) assert.ok(html.includes(`>${title}<`), title);
  assert.ok(html.includes('<kbd>Space</kbd>'));
  assert.ok(html.includes('<kbd>Esc</kbd>'));
  assert.ok(html.includes('@page'));
  assert.equal((html.match(/<tr>/g) || []).length, ACTIONS.length + 1, 'one row per action plus the header');
});

test('the key map is deterministic', () => {
  assert.equal(keymapHtml(), keymapHtml());
});
