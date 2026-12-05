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
  // A page of repeated parts (a list of links) needs keys that differ: with paths on, an element with no id of its
  // own is named by its whole path below the nearest id.
  let pathKeys = false;
  const usePaths = () => { pathKeys = true; };
  function describe(el) {
    if (!el || el === document.body) return 'body';
    if (el.id) return `#${el.id}`;
    if (pathKeys) {
      const steps = [];
      let node = el;
      while (node && node !== document.body && !node.id) {
        const siblings = node.parentElement ? [...node.parentElement.children].filter(other => other.tagName === node.tagName) : [];
        steps.unshift(node.tagName.toLowerCase() + (siblings.length > 1 ? `:nth-of-type(${siblings.indexOf(node) + 1})` : ''));
        node = node.parentElement;
      }
      return `${node && node.id ? `#${node.id} ` : ''}${steps.join(' > ')}`;
    }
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
    // The body of a closed <details> is not shown (only its first <summary> is).
    for (let node = el.closest('details'); node; node = node.parentElement && node.parentElement.closest('details')) {
      const summary = node.querySelector(':scope > summary');
      if (!node.open && !(summary && summary.contains(el))) return false;
    }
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
    // A view the page marks `hidden` (the shell's other section) is not a heading a visitor or screen reader meets.
    const h1s = [...document.querySelectorAll('h1')].filter(h => !h.closest('[hidden]') && !ariaHidden(h));
    if (h1s.length !== 1) problems.push('the page needs exactly one h1');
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

  // ---- Page structure (the public pages outside the Studio) -------------------------------------------------

  const LANDMARKS = 'header,nav,main,footer,aside,form[aria-label],form[aria-labelledby],section[aria-label],section[aria-labelledby],' +
    '[role=banner],[role=navigation],[role=main],[role=contentinfo],[role=complementary],[role=region],[role=search]';
  const GENERIC_LINKS = /^(click here|here|read more|more|link|this|this link|learn more)$/i;
  const accessibleText = el => (el.getAttribute('aria-label') ||
    (el.getAttribute('aria-labelledby') || '').split(/\s+/).map(id => (document.getElementById(id) || {}).textContent || '').join(' ') ||
    el.textContent || [...el.querySelectorAll('img[alt]')].map(img => img.alt).join(' ')).replace(/\s+/g, ' ').trim();

  /* What a screen-reader user relies on beyond named controls: every image has alt text (empty only when it is
   * decoration), headings start at h1 and never skip a level, landmarks hold the content and are told apart,
   * and a link's words say where it goes (and two links with the same words go to the same place). */
  function structure() {
    const problems = [];
    for (const img of document.querySelectorAll('img,input[type=image],area')) {
      if (ariaHidden(img) || (img.tagName !== 'AREA' && !rendered(img))) continue;
      if (!img.hasAttribute('alt') && !img.getAttribute('aria-label') && !img.getAttribute('aria-labelledby')) {
        problems.push(`${describe(img)} is an image with no alt attribute`);
      }
    }
    for (const el of document.querySelectorAll('[role=img],svg')) {
      if (!rendered(el) || ariaHidden(el) || (el.tagName === 'svg' && !el.hasAttribute('role') && !el.querySelector('title') && !el.closest('a,button'))) continue;
      if (el.matches('[role=img]') && !accessibleText(el)) problems.push(`${describe(el)} has role img and no name`);
    }
    let previous = 0;
    for (const heading of document.querySelectorAll('h1,h2,h3,h4,h5,h6,[role=heading]')) {
      if (!rendered(heading) || ariaHidden(heading)) continue;
      const level = heading.matches('[role=heading]') ? Number(heading.getAttribute('aria-level')) || 2 : Number(heading.tagName[1]);
      if (previous === 0 && level !== 1) problems.push(`${describe(heading)} is the first heading but is level ${level}, not 1`);
      else if (level > previous + 1) problems.push(`${describe(heading)} is level ${level} after level ${previous} (a level is skipped)`);
      if (!heading.textContent.trim() && !heading.getAttribute('aria-label')) problems.push(`${describe(heading)} is an empty heading`);
      previous = level;
    }
    const mains = [...document.querySelectorAll('main,[role=main]')].filter(rendered);
    if (mains.length !== 1) problems.push(`the page needs exactly one main landmark, not ${mains.length}`);
    for (const [label, selector] of [['banner', 'body > header,[role=banner]'], ['contentinfo', 'body > footer,[role=contentinfo]']]) {
      if ([...document.querySelectorAll(selector)].filter(rendered).length > 1) problems.push(`the page has more than one ${label} landmark`);
    }
    const navs = [...document.querySelectorAll('nav,[role=navigation]')].filter(rendered);
    if (navs.length > 1) {
      const names = navs.map(nav => accessibleText(nav.matches('[aria-label],[aria-labelledby]') ? nav : document.createElement('i')));
      names.forEach((name, index) => { if (!name || names.indexOf(name) !== index) problems.push(`${describe(navs[index])} is one of ${navs.length} navigation landmarks and is not told apart by a unique name`); });
    }
    const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT), outside = new Set();
    for (let text = walker.nextNode(); text; text = walker.nextNode()) {
      const el = text.parentElement;
      if (!text.textContent.trim() || !el || ['SCRIPT', 'STYLE', 'NOSCRIPT', 'TEMPLATE'].includes(el.tagName) || !rendered(el) ||
          ariaHidden(el) || el.closest(LANDMARKS) || el.closest('[aria-live],[role=status],[role=alert],[role=log]')) continue;
      outside.add(describe(el));
    }
    for (const key of outside) problems.push(`${key} holds text outside every landmark`);
    const names = new Map();
    for (const link of document.querySelectorAll('a[href]')) {
      if (!rendered(link) || ariaHidden(link)) continue;
      const name = accessibleText(link);
      if (GENERIC_LINKS.test(name)) problems.push(`${describe(link)} is a link whose words ("${name}") do not say where it goes`);
      const href = link.getAttribute('href');
      if (names.has(name) && names.get(name) !== href && name) problems.push(`two links are both named "${name}" but go to different places`);
      names.set(name, href);
    }
    return [...new Set(problems)].sort();
  }

  /* Under prefers-reduced-motion: reduce nothing may be moving: no running CSS animation or transition, no
   * autoplaying media, no smooth scrolling. */
  function motion() {
    const problems = [];
    if (!matchMedia('(prefers-reduced-motion: reduce)').matches) problems.push('the browser did not apply prefers-reduced-motion');
    for (const animation of document.getAnimations()) {
      const target = animation.effect && animation.effect.target;
      if (animation.playState !== 'running' || !target || !rendered(target)) continue;
      const timing = animation.effect.getComputedTiming();
      if (timing.duration > 0) problems.push(`${describe(target)} runs ${animation.animationName || animation.transitionProperty || 'an animation'} under prefers-reduced-motion`);
    }
    for (const media of document.querySelectorAll('video[autoplay],audio[autoplay]')) problems.push(`${describe(media)} autoplays under prefers-reduced-motion`);
    if (getComputedStyle(document.documentElement).scrollBehavior === 'smooth') problems.push('the page scrolls smoothly under prefers-reduced-motion');
    return [...new Set(problems)].sort();
  }

  window.StudioAccessibilityAudit = {describe, tabbable, mark, unmark, references, contrast, focused, geometry, listen, structure, motion, usePaths, said: []};
})();
'''
