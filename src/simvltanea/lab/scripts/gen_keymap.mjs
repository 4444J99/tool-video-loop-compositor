// Writes the printable one-page performance key map, app/keymap.html, from the action table in
// app/perform.js. --check fails (exit 1) when the committed page is stale; --out <path> targets
// another copy (used by the tests).
import { readFileSync, writeFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, join } from 'node:path';
import { ACTIONS, keymapHtml } from '../app/perform.js';

const at = process.argv.indexOf('--out');
const out = at > 0 && process.argv[at + 1] ? process.argv[at + 1] : join(dirname(fileURLToPath(import.meta.url)), '..', 'app', 'keymap.html');
const next = keymapHtml();
if (process.argv.includes('--check')) {
  let text = null;
  try { text = readFileSync(out, 'utf8'); } catch { /* missing counts as stale */ }
  if (text !== next) {
    console.error('keymap.html is stale: run node src/simvltanea/lab/scripts/gen_keymap.mjs');
    process.exit(1);
  }
  console.log('keymap.html is up to date');
} else { writeFileSync(out, next); console.log(`wrote ${ACTIONS.length} actions`); }
