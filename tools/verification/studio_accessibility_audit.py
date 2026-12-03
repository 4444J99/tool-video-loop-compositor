"""In-page half of ``tools/verification/verify_studio_accessibility.py``: the script the audit injects.

Kept as a string because ``tools/`` holds Python and Markdown only. It installs
``window.StudioAccessibilityAudit``; see the script's own comments.
"""

SCRIPT = r'''/* Installs window.StudioAccessibilityAudit. Every function returns plain data (no DOM nodes), so the Python
 * side can compare and report it; nothing here changes what the page shows, except mark()/unmark(), which put
 * and remove a data-a11y-audit attribute so the Chromium accessibility tree can be matched to elements.
 */
(() => {
  'use strict';
  // An iframe is one stop here: Tab enters the page inside it, which is audited on its own (the device check
  // page frames the Studio).
  const INTERACTIVE = 'a[href],button,input:not([type=hidden]),select,textarea,summary,iframe,[tabindex],[contenteditable=true],' +
    '[role=button],[role=link],[role=radio],[role=checkbox],[role=switch],[role=slider],[role=spinbutton],[role=tab],' +
    '[role=menuitem],[role=textbox],[role=combobox],[role=option]';
  // A section that is given a name is a region (the cycle display, the trouble panel), so its name is checked.
  const CONTAINERS = 'dialog,[role=dialog],[role=alertdialog],[role=toolbar],[role=group],[role=radiogroup],[role=region],' +
    'section[aria-label],section[aria-labelledby],output,progress,[role=status]';
  const REFERENCES = ['aria-labelledby', 'aria-describedby', 'aria-controls', 'aria-owns', 'aria-activedescendant', 'for'];

  // A short, stable name for an element: its id, or its tag with a distinguishing attribute and a parent id.
  function describe(el) {
    if (!el || el === document.body) return 'body';
    if (el.id) return `#${el.id}`;
    const parent = el.parentElement && el.parentElement.closest('[id]');
    const extra = el.dataset && el.dataset.family ? `[data-family=${el.dataset.family}]` :
      el.classList.length ? `.${[...el.classList].join('.')}` : '';
    const siblings = el.parentElement ? [...el.parentElement.children].filter(other => other.tagName === el.tagName) : [];
    const index = siblings.length > 1 ? `:nth-of-type(${siblings.indexOf(el) + 1})` : '';
    return `${parent ? `#${parent.id} ` : ''}${el.tagName.toLowerCase()}${extra}${index}`;
  }

  function rendered(el) {
    if (!el.isConnected || el.closest('[hidden],[inert]')) return false;
    const dialog = el.closest('dialog');
    if (dialog && !dialog.open) return false;
    for (let node = el; node && node.nodeType === 1; node = node.parentElement) {
      const style = getComputedStyle(node);
      if (style.display === 'none') return false;
      if (node === el && (style.visibility === 'hidden' || style.visibility === 'collapse')) return false;
    }
    return el.getClientRects().length > 0;
  }
  // Clipped to a pixel, as .visually-hidden does: present for a screen reader, not seen.
  function visuallyHidden(el) {
    for (let node = el; node && node.nodeType === 1; node = node.parentElement) {
      const style = getComputedStyle(node);
      if (style.clipPath === 'inset(50%)' || style.clip === 'rect(0px, 0px, 0px, 0px)') return true;
    }
    return false;
  }
  const ariaHidden = el => Boolean(el.closest('[aria-hidden=true]'));
  const disabled = el => Boolean(el.disabled || el.closest('fieldset:disabled') || el.getAttribute('aria-disabled') === 'true');

  /* The tab stops the page offers now: rendered, enabled, tabIndex >= 0, outside an inert or closed part, and,
   * while a modal dialog is open, inside it. */
  const openModal = () => [...document.querySelectorAll('dialog')].find(dialog => dialog.open && dialog.matches(':modal'));
  function tabbable() {
    const modal = openModal();
    return [...document.querySelectorAll(INTERACTIVE)].filter(el => el.tabIndex >= 0 && rendered(el) && !disabled(el) &&
      (!modal || modal.contains(el))).map(describe);
  }

  // While a modal dialog is open the rest of the page is inert, so only the dialog is audited.
  function mark() {
    const modal = openModal();
    const nodes = [...document.querySelectorAll(`${INTERACTIVE},${CONTAINERS}`)]
      .filter(el => rendered(el) && (!modal || modal.contains(el)));
    nodes.forEach((el, index) => el.setAttribute('data-a11y-audit', String(index)));
    return nodes.map(el => ({
      key: describe(el), tag: el.tagName.toLowerCase(), role: el.getAttribute('role'),
      focusable: el.tabIndex >= 0 && !disabled(el), hidden: ariaHidden(el), disabled: disabled(el),
      interactive: el.matches(INTERACTIVE) && !el.matches(CONTAINERS),
      pressed: el.getAttribute('aria-pressed'), checked: el.getAttribute('aria-checked'),
      haspopup: el.getAttribute('aria-haspopup'), expanded: el.getAttribute('aria-expanded'),
      controls: el.getAttribute('aria-controls'),
    }));
  }
  function unmark() {
    for (const el of document.querySelectorAll('[data-a11y-audit]')) el.removeAttribute('data-a11y-audit');
  }

  // Every id an ARIA or label reference names must exist, and ids must be unique.
  function references() {
    const problems = [], seen = new Map();
    for (const el of document.querySelectorAll('[id]')) seen.set(el.id, (seen.get(el.id) || 0) + 1);
    for (const [id, count] of seen) if (count > 1) problems.push(`id "${id}" is used ${count} times`);
    for (const attribute of REFERENCES) {
      for (const el of document.querySelectorAll(`[${attribute}]`)) {
        if (attribute === 'for' && !['LABEL', 'OUTPUT'].includes(el.tagName)) continue;
        for (const id of el.getAttribute(attribute).split(/\s+/).filter(Boolean)) {
          if (!document.getElementById(id)) problems.push(`${describe(el)} ${attribute} names a missing id "${id}"`);
        }
      }
    }
    const lang = document.documentElement.getAttribute('lang');
    if (!lang) problems.push('the page declares no language');
    if (!document.title.trim()) problems.push('the page has no title');
    if (document.querySelectorAll('h1').length !== 1) problems.push('the page needs exactly one h1');
    if (!document.querySelector('main,[role=main]')) problems.push('the page has no main landmark');
    for (const el of document.querySelectorAll('[aria-live=assertive],[role=alert]')) {
      problems.push(`${describe(el)} interrupts (assertive); changes must be announced politely`);
    }
    for (const el of document.querySelectorAll('[tabindex]')) {
      if (el.tabIndex > 0) problems.push(`${describe(el)} has a positive tabindex, which reorders focus`);
    }
    for (const el of document.querySelectorAll('[aria-hidden=true] *, [aria-hidden=true]')) {
      if (el.matches(INTERACTIVE) && el.tabIndex >= 0 && rendered(el) && !disabled(el)) {
        problems.push(`${describe(el)} is focusable inside aria-hidden content`);
      }
    }
    return problems.sort();
  }

  // ---- Colour -----------------------------------------------------------------------------------------------

  const parse = text => {
    const values = (text.match(/[\d.]+/g) || []).map(Number);
    return values.length >= 3 ? [values[0], values[1], values[2], values.length > 3 ? values[3] : 1] : [0, 0, 0, 0];
  };
  const over = (top, under) => [0, 1, 2].map(i => top[i] * top[3] + under[i] * (1 - top[3])).concat(1);
  const luminance = color => {
    const [r, g, b] = color.slice(0, 3).map(v => { v /= 255; return v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4; });
    return 0.2126 * r + 0.7152 * g + 0.0722 * b;
  };
  const ratio = (a, b) => { const [hi, lo] = [luminance(a), luminance(b)].sort((x, y) => y - x); return (hi + 0.05) / (lo + 0.05); };

  /* The colour behind an element, composed from its own and its ancestors' backgrounds up to the fixed layer
   * (or modal dialog) that holds it. Where nothing opaque is reached, the moving picture shows through; it is
   * taken to be white and then black, and both must pass. */
  function grounds(el) {
    const layers = [];
    for (let node = el; node && node.nodeType === 1; node = node.parentElement) {
      const style = getComputedStyle(node);
      if (style.backgroundImage && style.backgroundImage !== 'none') return {unknown: describe(node)};
      const color = parse(style.backgroundColor);
      if (color[3] > 0) layers.push(color);
      if (color[3] >= 1) break;
      // Fixed chrome floats over the moving picture, whatever its DOM ancestors paint: the picture is behind it.
      if (style.position === 'fixed' && !(node.tagName === 'DIALOG' && node.open && node.matches(':modal'))) break;
      if (node.tagName === 'DIALOG' && node.open && node.matches(':modal')) {
        // A modal dialog sits in the top layer: only its backdrop, then the picture, lie behind it.
        const backdrop = parse(getComputedStyle(node, '::backdrop').backgroundColor);
        if (backdrop[3] > 0) layers.push(backdrop);
        break;
      }
    }
    const compose = backdrop => layers.reduceRight((under, layer) => over(layer, under), backdrop.concat(1));
    return layers.length && layers[layers.length - 1][3] >= 1 ? {solid: [compose([0, 0, 0])]} :
      {solid: [compose([255, 255, 255]), compose([0, 0, 0])]};
  }
  const opacity = el => { let value = 1; for (let node = el; node && node.nodeType === 1; node = node.parentElement) value *= Number(getComputedStyle(node).opacity); return value; };

  /* Every rendered text run (4.5:1, or 3:1 when large) and every icon-only control (3:1, non-text contrast).
   * Disabled controls are exempt, as WCAG allows. Opacity is not applied: chrome that fades out and a toast
   * between messages are measured as they look when shown. */
  function contrast() {
    const results = [], seen = new Set();
    const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
    const subjects = [];
    for (let text = walker.nextNode(); text; text = walker.nextNode()) {
      const el = text.parentElement;
      if (!text.textContent.trim() || !el || ['SCRIPT', 'STYLE', 'OPTION', 'TITLE'].includes(el.tagName)) continue;
      subjects.push([el, 'text']);
    }
    for (const el of document.querySelectorAll('input:not([type=range]):not([type=file]):not([type=hidden]),select')) subjects.push([el, 'text']);
    for (const el of document.querySelectorAll('button,[role=radio],[role=button]')) {
      if (!el.textContent.trim() && el.querySelector('svg')) subjects.push([el, 'icon']);
    }
    for (const [el, kind] of subjects) {
      const key = `${describe(el)}|${kind}`;
      if (seen.has(key) || !rendered(el) || visuallyHidden(el) || disabled(el.closest('button,input,select,textarea') || el)) continue;
      seen.add(key);
      const style = getComputedStyle(el), size = parseFloat(style.fontSize), weight = Number(style.fontWeight) || 400;
      const large = size >= 24 || (size >= 18.66 && weight >= 700);
      const needed = kind === 'icon' || large ? 3 : 4.5;
      const ground = grounds(el);
      if (ground.unknown) { results.push({key: describe(el), kind, unmeasured: `background image on ${ground.unknown}`}); continue; }
      const fg = parse(style.color);
      const worst = Math.min(...ground.solid.map(bg => ratio(over(fg, bg), bg)));
      results.push({key: describe(el), kind, needed, ratio: Math.floor(worst * 100) / 100});
    }
    return results.sort((a, b) => (a.key + a.kind < b.key + b.kind ? -1 : 1));
  }

  // ---- Focus ------------------------------------------------------------------------------------------------

  /* The focused element as the audit sees it: whether a ring shows, how strongly it stands out from what is
   * around it, and whether the element (and the ring) can be seen at all. */
  function focused() {
    const el = document.activeElement;
    if (!el || el === document.body || el === document.documentElement) return {key: 'body'};
    // Focus is somewhere in the framed page: its own stops and rings belong to that page's audit.
    if (el.tagName === 'IFRAME') return {key: describe(el), frame: true, opacity: Math.round(opacity(el) * 100) / 100};
    const style = getComputedStyle(el), rect = el.getBoundingClientRect();
    const outlineWidth = parseFloat(style.outlineWidth) || 0;
    // A permanent decorative shadow is not evidence of a focus indicator. Shadow-only rings would
    // require before/after computed-style comparison, which this single focused sample cannot prove.
    const ring = style.outlineStyle !== 'none' && outlineWidth >= 2;
    let ringRatio = null;
    if (style.outlineStyle !== 'none' && outlineWidth >= 2 && el.parentElement) {
      const ground = grounds(Number(style.outlineOffset.replace('px', '')) >= 0 ? el.parentElement : el);
      if (!ground.unknown) ringRatio = Math.floor(Math.min(...ground.solid.map(bg => ratio(over(parse(style.outlineColor), bg), bg))) * 100) / 100;
    }
    const inView = rect.right > 0 && rect.bottom > 0 && rect.left < innerWidth && rect.top < innerHeight;
    return {key: describe(el), ring: Boolean(ring), focusVisible: el.matches(':focus-visible'), ringRatio, inView,
      opacity: Math.round(opacity(el) * 100) / 100};
  }

  // Where each tab stop sits, and the region (toolbar, card, dialog) that holds it, for the reading-order check.
  function geometry(keys) {
    const out = {};
    const elements = [...document.querySelectorAll(INTERACTIVE)];
    for (const key of keys) {
      const el = elements.find(candidate => describe(candidate) === key);
      if (!el) continue;
      const region = el.closest('[role=toolbar],[role=dialog],dialog,section,aside,nav') ||
        [...document.querySelectorAll('main > *')].find(child => child.contains(el)) || document.body;
      const box = rect => ({left: Math.round(rect.left), top: Math.round(rect.top), right: Math.round(rect.right),
        bottom: Math.round(rect.bottom)});
      // A toolbar region of its own reads left to right; the outermost layer decides where the region sits.
      const layer = [...document.querySelectorAll('main > *')].find(child => child.contains(el)) || region;
      out[key] = {box: box(el.getBoundingClientRect()), region: describe(region),
        toolbar: region.getAttribute('role') === 'toolbar', layer: describe(layer), layerBox: box(layer.getBoundingClientRect())};
    }
    return out;
  }

  // ---- Announcements ----------------------------------------------------------------------------------------

  /* Records, in order, every new non-empty text a polite live region is given (text that only repeats what the
   * region already holds is not heard again). A region is any aria-live=polite, role=status or <output> element
   * (outputs are polite live regions by default) not switched off with aria-live=off. */
  function listen() {
    const said = [], last = new Map();
    const regions = () => [...document.querySelectorAll('[aria-live=polite],[role=status],output')]
      .filter(el => el.getAttribute('aria-live') !== 'off');
    const observer = new MutationObserver(records => {
      const touched = new Set();
      for (const record of records) {
        const target = record.target.nodeType === 1 ? record.target : record.target.parentElement;
        for (const region of regions()) if (region.contains(target)) touched.add(region);
      }
      for (const region of touched) {
        const text = region.textContent.trim();
        if (text && text !== last.get(region) && !ariaHidden(region)) said.push({region: describe(region), text});
        last.set(region, text);
      }
    });
    for (const region of regions()) last.set(region, region.textContent.trim());
    observer.observe(document.body, {subtree: true, childList: true, characterData: true});
    window.StudioAccessibilityAudit.said = said;
    return regions().map(describe).sort();
  }

  window.StudioAccessibilityAudit = {describe, tabbable, mark, unmark, references, contrast, focused, geometry, listen, said: []};
})();
'''
