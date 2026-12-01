/* SIMVLTANEA studio: can this browser run the page at all?
 *
 * Loaded before every other script and written in plain ES5, so even a browser
 * too old to parse the rest of the page still runs it. It checks the features
 * the Studio cannot work without. When one is missing it shows one plain
 * explanation in #trouble, marks the page, and sets
 * SimvltaneaSupport.ok = false so studio.js starts nothing (no silent black
 * panels). Features the Studio can live without (sound, recording, a secure
 * context) are not checked here; studio.js explains those where they matter.
 *
 * missingFeatures(scope) is pure and exported for Node tests.
 */
(function (root) {
  'use strict';

  // [label a visitor can understand, test]
  var REQUIRED = [
    ['a current JavaScript engine', function (w) {
      // structuredClone is the newest built-in the page relies on, and arrived after every syntax it uses.
      return typeof w.structuredClone === 'function' && typeof w.Promise === 'function' &&
        typeof w.Map === 'function' && typeof w.Set === 'function' && typeof w.WeakMap === 'function' &&
        typeof w.URLSearchParams === 'function' && typeof Object.fromEntries === 'function';
    }],
    ['fetch', function (w) { return typeof w.fetch === 'function' && typeof w.AbortController === 'function'; }],
    ['video playback', function (w) {
      if (typeof w.HTMLVideoElement !== 'function' || !w.document || !w.document.createElement) return false;
      var video = w.document.createElement('video');
      return Boolean(video && typeof video.canPlayType === 'function');
    }],
    ['layout observers', function (w) {
      return typeof w.ResizeObserver === 'function' && typeof w.MutationObserver === 'function';
    }],
  ];

  function missingFeatures(scope) {
    var missing = [];
    for (var i = 0; i < REQUIRED.length; i++) {
      var ok = false;
      try { ok = Boolean(REQUIRED[i][1](scope)); } catch (error) { ok = false; }
      if (!ok) missing.push(REQUIRED[i][0]);
    }
    return missing;
  }

  function explanation(missing) {
    var list = missing.length === 1 ? missing[0] :
      missing.slice(0, -1).join(', ') + ' and ' + missing[missing.length - 1];
    return 'This browser cannot run the studio: it lacks ' + list + '. ' +
      'Open this page in a current Chrome, Edge, Firefox or Safari (2022 or later).';
  }

  var api = {REQUIRED_LABELS: REQUIRED.map(function (entry) { return entry[0]; }),
    missingFeatures: missingFeatures, explanation: explanation, ok: true, missing: []};
  if (typeof module === 'object' && module.exports) { module.exports = api; return; }

  api.missing = missingFeatures(root);
  api.ok = api.missing.length === 0;
  root.SimvltaneaSupport = api;
  if (api.ok || !root.document) return;

  function show() {
    var note = root.document.getElementById('trouble');
    if (!note) return;
    var text = root.document.getElementById('trouble-text');
    (text || note).textContent = explanation(api.missing);
    note.hidden = false;
    var studio = root.document.getElementById('studio');
    if (studio) studio.setAttribute('data-unsupported', 'true');
  }
  if (root.document.readyState === 'loading') root.document.addEventListener('DOMContentLoaded', show);
  else show();
})(typeof globalThis === 'object' ? globalThis : typeof window === 'object' ? window : this);
