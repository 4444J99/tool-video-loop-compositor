"""Persistent navigation and a directly reachable historical catalog."""
import json
from html import escape
from html.parser import HTMLParser
from pathlib import Path
import re
import shutil
from simvltanea import subprocess_retry as retry
import unittest

from .browser_iterations import ENGINEERED_ITERATIONS
from .process_print import with_process_print
from .browser_shell import (ITERATIONS_HTML, ITERATIONS_JSON, PROCESS_HTML, SHELL_HTML, SHELL_JS,
                            VERSION_CONTROLS, version_page_files)
from .browser_studio import studio_files
from tools.publishing.process_timeline import load_timeline

REPOSITORY_ROOT = Path(__file__).resolve().parents[3]
PROCESS_DOCUMENT = REPOSITORY_ROOT / 'docs' / 'PROCESS.md'


class PageElements(HTMLParser):
    def __init__(self, markup):
        super().__init__()
        self.elements = []
        self.feed(markup)

    def handle_starttag(self, tag, attrs):
        self.elements.append((tag, dict(attrs)))


class ProcessTimeline(HTMLParser):
    """Collect the dated entries and links visitors can read in the timeline."""

    def __init__(self):
        super().__init__()
        self.entries = []
        self._entry = None
        self._field = None
        self._in_process = False

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == 'section' and attrs.get('id') == 'process':
            self._in_process = True
        elif tag == 'li' and self._in_process:
            self._entry = {'date': '', 'title': '', 'account': '', 'links': []}
        elif self._entry is not None and tag == 'time':
            self._entry['date'] = attrs['datetime']
        elif self._entry is not None and tag == 'h2':
            self._field = 'title'
        elif self._entry is not None and tag == 'p' and attrs.get('class') != 'links':
            self._field = 'account'
        elif self._entry is not None and tag == 'a' and attrs.get('class') != 'permanent-link':
            self._entry['links'].append([attrs['href'], ''])
            self._field = 'link'

    def handle_data(self, data):
        if self._entry is None or self._field is None:
            return
        if self._field == 'link':
            self._entry['links'][-1][1] += data
        else:
            self._entry[self._field] += data

    def handle_endtag(self, tag):
        if tag in ('h2', 'p', 'a'):
            self._field = None
        elif tag == 'li' and self._entry is not None:
            self.entries.append(self._entry)
            self._entry = None
        elif tag == 'section' and self._in_process:
            self._in_process = False


def markdown_process_entries():
    """Read the published Markdown chronology in the same logical shape as HTML."""
    document = PROCESS_DOCUMENT.read_text()
    sections = re.findall(r'^## (\d{4}-\d{2}-\d{2}) — (.+)\n\n(.+)\n\nEvidence: (.+)$',
                          document, flags=re.MULTILINE)
    entries = []
    for stamp, title, paragraph, evidence in sections:
        links = []
        for label, target in re.findall(r'\[([^]]+)]\(([^)]+)\)', evidence):
            if not target.startswith('http'):
                target = str((PROCESS_DOCUMENT.parent / target).resolve().relative_to(
                    REPOSITORY_ROOT))
            links.append([target, label])
        account = re.sub(r'\[([^]]+)]\([^)]+\)', r'\1', paragraph).replace('`', '')
        entries.append({'date': stamp, 'title': title, 'account': account, 'links': links})
    return entries


NODE_HARNESS = r"""
const vm=require('node:vm'), assert=require('node:assert/strict');
function makeShell(defaultView='watch') {
 const events={}, nodes={}, messages=[], mounted=[];
 let fetchImpl=()=>Promise.resolve({ok:true,json:()=>Promise.resolve([])});
 function element(){return {hidden:false,dataset:{},children:[],
  setAttribute(k,v){this[k]=v;},getAttribute(k){return this[k];},
  removeAttribute(k){delete this[k];},
  append(...nodes){this.children.push(...nodes);},addEventListener(){}};}
 const links=['watch','compose','iterations','process'].map(name=>
  Object.assign(element(),{dataset:{view:name}}));
 const catalogImages=[];
 nodes.views={append(frame){mounted.push(frame)}};
 nodes.iterations=element();nodes.process=element();
 nodes.milestones=Object.assign(element(),{open:false});
 nodes.builds={_text:'',children:[],
  get textContent(){return this._text;},
  set textContent(value){this._text=value;this.children=[];},
  append(node){this.children.push(node);}};
 nodes['deployment-history']=Object.assign(element(),{
  open:false,dataset:{history:'iterations.json'},
  addEventListener(name,handler){if(name==='toggle')this.onToggle=handler;}});
 const document={hidden:false,title:'',body:{dataset:{defaultView}},
  getElementById:id=>nodes[id],querySelectorAll:selector=>String(selector).includes('data-src')?catalogImages:links,
  addEventListener:(n,f)=>events[n]=f,createElement:tag=>{
   const e=element();
   if(tag==='iframe'){
    e.contentWindow={postMessage(message,origin){
     assert.equal(message.type,'simvltanea:pause');
     assert.equal(origin,'https://example.test');messages.push(e);
    }};
    e.contentDocument={createElement:element,head:{append(){}}};
   }
   return e;
  }};
 const context=vm.createContext({document,URL,
  location:{hash:'',search:'?seed=7',origin:'https://example.test',pathname:'/iterations.html'},
  addEventListener:(n,f)=>events[n]=f,
  // shell.js assigns window.onbeforeprint. The browser already has that binding; the vm does not,
  // and strict mode throws on an assignment to a name that was never declared.
  onbeforeprint:null,
  fetch:(...args)=>fetchImpl(...args)});
 vm.runInContext(SOURCE,context);
 return {context,document,events,nodes,links,catalogImages,messages,mounted,
  setFetch(fn){fetchImpl=fn;},
  openHistory(){nodes['deployment-history'].open=true;nodes['deployment-history'].onToggle();},
  value:source=>vm.runInContext(source,context),
  go(hash){context.location.hash=hash;events.hashchange();}};
}
"""


class ShellTests(unittest.TestCase):
    def run_node(self, assertions):
        if not shutil.which('node'):
            self.skipTest('Node required')
        script = 'const SOURCE=' + json.dumps(SHELL_JS) + ';\n' + NODE_HARNESS + assertions
        result = retry.run(['node', '-e', script], capture_output=True,
                                text=True, timeout=20)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_navigation_preserves_views_and_pauses_departing_transport(self):
        self.run_node(r"""
const s=makeShell();
assert.equal(s.value('frames.size'),1);
const original=s.value("frames.get('watch')");
assert.equal(original.src,'watch.html?seed=7');
s.go('#compose');assert.deepEqual(s.messages,[original]);
assert.equal(original.hidden,true);
const compose=s.value("frames.get('compose')");
assert.equal(compose.src,'workspace.html');
s.go('#watch');
assert.equal(s.value("frames.get('watch')"),original);
assert.equal(s.value('frames.size'),2);
assert.deepEqual(s.messages,[original,compose]);
s.go('#iterations');assert.equal(s.nodes.iterations.hidden,false);
assert.equal(s.value('frames.size'),2);
assert.equal(original.hidden,true);assert.equal(compose.hidden,true);
s.go('#nonsense');assert.equal(original.hidden,false);
s.document.hidden=true;s.events.visibilitychange();
assert.equal(s.messages.at(-1),original);
assert.equal(s.links[0]['aria-current'],'page');
""")

    def test_beforeprint_loads_deferred_images_and_restores_milestones(self):
        self.run_node(r"""
const s=makeShell();
const image={loading:'lazy',dataset:{src:'visual-proof/versions/still.png'}};
let assigned='';
Object.defineProperty(image,'src',{
 set(value){assert.equal(image.loading,'eager');assigned=value;},
 get(){return assigned;}
});
s.catalogImages.push(image);
assert.equal(s.nodes.milestones.open,false);
s.events.beforeprint();
assert.equal(assigned,'visual-proof/versions/still.png');
assert.equal(image.loading,'eager');
assert.equal(s.nodes.milestones.open,1);
s.events.afterprint();
assert.equal(s.nodes.milestones.open,false);
s.nodes.milestones.open=true;
s.events.beforeprint();
s.events.afterprint();
assert.equal(s.nodes.milestones.open,true);
""")

    def test_direct_catalog_route_does_not_start_a_watch_session(self):
        self.run_node(r"""
const s=makeShell('iterations');
assert.equal(s.value('frames.size'),0);
assert.equal(s.mounted.length,0);
assert.equal(s.nodes.iterations.hidden,false);
assert.equal(s.links[2]['aria-current'],'page');
assert.equal(s.document.title,'SIMVLTANEA · Iterations');
s.go('#compose');
// Compose also mounts Watch, hidden and marked to prepare its posters only.
assert.equal(s.value('frames.size'),2);
const compose=s.value("frames.get('compose')");
const prepared=s.value("frames.get('watch')");
assert.equal(prepared.hidden,true);
assert.equal(prepared.dataset.preparePosters,'');
s.go('#iterations');assert.deepEqual(s.messages,[compose]);
assert.equal(s.value('frames.size'),2);
""")

    def test_catalog_filter_matches_text_kind_and_date_and_keeps_fragment_visible(self):
        self.run_node(r"""
const s=makeShell('iterations');
const playable={id:'v-authored-loops',textContent:'Authored  loops 2026-09-05 replay',dataset:{kind:'playable',year:'2026'}};
const edition={id:'v-first-edition',textContent:'First edition 2025-03-04',dataset:{kind:'edition',year:'2025'}};
const filters={search:'authored',kind:'playable',year:'2026'};
assert.equal(s.value('catalogMatches')(playable,filters),true);
assert.equal(s.value('catalogMatches')(edition,filters),false);
const none={search:'missing name',kind:'all',year:'all'};
assert.equal([playable,edition].filter(card=>s.value('catalogMatches')(card,none)).length,0);
assert.equal(s.value('catalogMatches')(edition,none,'v-first-edition'),true);
const metadata={id:'v-edition-accidents',textContent:'Accidents 10 Sep 2026 65510a9',
 dataset:{kind:'edition',year:'2026'},querySelectorAll(){return [
  {getAttribute:name=>name==='datetime'?'2026-09-10':null},
  {getAttribute:name=>name==='title'?'65510a93c3b9842b6a6b428964681d5a0aacead4':null}
 ];}};
assert.equal(s.value('catalogMatches')(metadata,{search:'2026-09-10',kind:'all',year:'all'}),true);
assert.equal(s.value('catalogMatches')(metadata,{search:'65510a93c3b9842b6a6b428964681d5a0aacead4',kind:'all',year:'all'}),true);
const sound={id:'v-a',textContent:'A',dataset:{kind:'playable',year:'2026',capabilities:'sound keyboard'}};
const silent={id:'v-b',textContent:'B',dataset:{kind:'playable',year:'2026',capabilities:'keyboard'}};
const bare={id:'v-c',textContent:'C',dataset:{kind:'playable',year:'2026',capabilities:''}};
const loud={search:'',kind:'all',year:'all',capability:'sound'};
assert.deepEqual([sound,silent,bare].map(card=>s.value('catalogMatches')(card,loud)),[true,false,false]);
assert.equal([sound,silent,bare].filter(card=>s.value('catalogMatches')(card,{search:'',kind:'all',year:'all',capability:'keyboard'})).length,2);
""")

    def test_process_is_a_direct_route_and_navigation_view(self):
        self.run_node(r"""
const s=makeShell('process');
assert.equal(s.value('frames.size'),0);assert.equal(s.nodes.process.hidden,false);
assert.equal(s.links[3]['aria-current'],'page');assert.equal(s.document.title,'SIMVLTANEA · Process');
s.go('#watch');assert.equal(s.value('frames.size'),1);assert.equal(s.nodes.process.hidden,true);
s.go('#process');assert.equal(s.nodes.process.hidden,false);assert.equal(s.value('frames.size'),1);
""")

    def test_process_page_is_curated_linked_and_visible_without_javascript(self):
        page = PageElements(PROCESS_HTML)
        process = next(attrs for tag, attrs in page.elements
                       if tag == 'section' and attrs.get('id') == 'process')
        self.assertNotIn('hidden', process)
        self.assertEqual(PROCESS_HTML.count('<li class="process-event"'),
                         len(load_timeline()))
        for identifier in ('THRD-001', 'THRD-002', 'THRD-007', 'HNDF-001',
                           'HNDF-002', 'RCPT-001'):
            self.assertIn(identifier, PROCESS_HTML)
        self.assertNotIn('issue/71', PROCESS_HTML)
        self.assertEqual(studio_files()['process.html'].decode(), with_process_print(PROCESS_HTML))

    def test_version_caption_is_keyboard_focusable_and_selectable_without_select(self):
        from .browser_shell import COPY_SCRIPT
        pages = [v.decode() if isinstance(v, bytes) else v for k, v in version_page_files().items() if k.endswith('.html')]
        captioned = [p for p in pages if 'class="caption-text"' in p]
        self.assertTrue(captioned)
        for page in captioned:
            self.assertIn('<pre class="caption-text" tabindex="0" role="region" aria-labelledby="caption-title">', page)
        self.assertIn('createRange', COPY_SCRIPT)

    def test_process_caption_copy_success_and_clipboard_fallback(self):
        self.assertEqual(PROCESS_HTML.count('class="copy-link copy-process-caption"'),
                         len(load_timeline()))
        self.assertEqual(PROCESS_HTML.count('id="p-'), len(load_timeline()))
        self.run_node(r"""
(async()=>{
 const s=makeShell('process'), made=[];
 s.context.navigator={clipboard:{writeText:async text=>{s.context.copied=text}}};
 s.document.createElement=tag=>{const node={hidden:true,focus(){this.focused=true},select(){this.selected=true},setAttribute(){}};made.push(node);return node};
 const status={textContent:''}, caption={textContent:'Title (2026-01-01)\n\nSentence.\n\nhttps://example.test/process#p-event'};
 const parent={after(node){this.fallback=node}}, row={querySelector(selector){
  if(selector==='.process-copy-status')return status;
  if(selector==='.caption-fallback')return parent.fallback||null;if(selector==='h2')return {textContent:'Title'};
  if(selector==='time')return {textContent:'2026-01-01'};if(selector==='p')return {textContent:'Sentence. Second.'};
  if(selector==='.process-copy-link')return {dataset:{permalink:'https://example.test/process#p-event'}};
 }};
 const button={parentNode:parent,closest(selector){return selector==='.copy-process-caption'?this:selector==='li'?row:null}};
 await s.events.click({target:button});assert.equal(s.context.copied,caption.textContent);assert.equal(status.textContent,'Caption copied.');
 s.context.navigator.clipboard.writeText=async()=>{throw Error('denied')};
 await s.events.click({target:button});assert.equal(parent.fallback.value,caption.textContent);
 assert.equal(parent.fallback.focused,true);assert.equal(parent.fallback.selected,true);
 assert.equal(status.textContent,'Copy unavailable. The caption is selected; copy it manually.');
})().catch(error=>{console.error(error);process.exitCode=1});
""")

    def test_printed_catalog_permalink_keeps_the_catalog_url_prefix(self):
        self.assertIn('content:"https://loop-compositor-studio.pages.dev/iterations.html" attr(data-permalink)', ITERATIONS_HTML)

    def test_catalog_copy_link_resolves_fragment_to_full_url(self):
        self.run_node(r"""
(async()=>{
 const s=makeShell('iterations');
 s.context.navigator={clipboard:{writeText:async text=>{s.context.copied=text}}};
 const status={textContent:''}, card={querySelector(selector){
  if(selector==='.permalink-tools .copy-status')return status;if(selector==='h2')return {textContent:'Card'};return null}};
 const button={dataset:{permalink:'#v-demo'},closest(selector){return selector==='.copy-link'?this:selector==='.iteration, .process-event'?card:null},parentNode:{after(){}}};
 await s.events.click({target:button});
 assert.equal(s.context.copied,'https://example.test/iterations.html#v-demo');
 assert.equal(status.textContent,'Link copied.');
 for(const path of ['/','/process.html','/iterations.html']){
  s.context.location.pathname=path;await s.events.click({target:button});
  assert.equal(s.context.copied,'https://example.test/iterations.html#v-demo');
 }
})().catch(error=>{console.error(error);process.exitCode=1});
""")

    def test_browser_caption_matches_the_generated_caption_for_every_event(self):
        import json
        from tools.publishing.process_captions import process_caption
        cases = [{"title": entry["title"], "date": entry["date"], "body": entry["body"].replace("`", ""),
                  "permalink": "https://loop-compositor-studio.pages.dev/process.html#" + entry["slug"],
                  "expected": process_caption(entry)} for entry in load_timeline()]
        self.run_node("const cases=" + json.dumps(cases) + r""";
const s=makeShell('process');
for(const c of cases){
 const row={querySelector(selector){
  if(selector==='h2')return {textContent:c.title};if(selector==='time')return {textContent:c.date};
  if(selector==='p')return {textContent:c.body};if(selector==='.process-copy-link')return {dataset:{permalink:c.permalink}};
 }};
 assert.equal(s.context.processCaption(row),c.expected);
}
""")

    def test_process_page_matches_documented_timeline_and_local_links_exist(self):
        timeline = ProcessTimeline()
        timeline.feed(PROCESS_HTML)
        site_entries = timeline.entries
        for entry in site_entries:
            for link in entry['links']:
                prefix = 'https://github.com/4444J99/tool-video-loop-compositor/blob/main/'
                if link[0].startswith(prefix):
                    link[0] = link[0][len(prefix):]
                    self.assertTrue((REPOSITORY_ROOT / link[0]).is_file(), link[0])

        documented = markdown_process_entries()
        self.assertEqual(site_entries, documented)

    def test_catalog_links_exist_before_javascript_runs(self):
        expected_urls = {item['url'] for item in ENGINEERED_ITERATIONS if item.get('url')}
        for markup in (SHELL_HTML, ITERATIONS_HTML):
            with self.subTest(page='direct' if markup == ITERATIONS_HTML else 'shell'):
                page = PageElements(markup)
                entries = [attrs for tag, attrs in page.elements
                           if tag == 'a' and attrs.get('class') == 'iteration-open']
                self.assertEqual({entry['href'] for entry in entries}, expected_urls)
                self.assertEqual(len(entries), len(expected_urls))
                self.assertTrue(all(entry.get('target') == '_blank' and
                                    entry.get('rel') == 'noopener' for entry in entries))
                self.assertIn('current public clip library', markup)
                self.assertIn('UTC', markup)
                self.assertNotIn('still await playable reconstruction', markup)
                history = [attrs for tag, attrs in page.elements
                           if tag == 'details' and attrs.get('id') == 'deployment-history']
                self.assertEqual(len(history), 1)
                self.assertNotIn('open', history[0])

    def test_playable_catalog_titles_link_to_their_version_pages(self):
        page = PageElements(ITERATIONS_HTML)
        links = [attrs['href'] for tag, attrs in page.elements
                 if tag == 'a' and attrs.get('class') == 'version-title']
        self.assertEqual(set(links), {f'versions/{item["slug"]}/'
                                     for item in ENGINEERED_ITERATIONS if item.get('url')})

    def test_playable_cards_link_to_transition_without_inlining_its_detail(self):
        playable = [item for item in ENGINEERED_ITERATIONS if item.get('url')]
        self.assertEqual(ITERATIONS_HTML.count('class="change-link"'), len(playable))
        for item in playable:
            self.assertIn(f'href="versions/{item["slug"]}/#change-title"', ITERATIONS_HTML)
        for item in playable[1:]:
            self.assertNotIn(escape(item['changed_from_previous']), ITERATIONS_HTML)

    def test_version_pages_show_transitions_and_nonwrapping_chronological_neighbours(self):
        playable = [item for item in ENGINEERED_ITERATIONS if item.get('url')]
        pages = version_page_files()
        for index, item in enumerate(playable):
            markup = pages[f'versions/{item["slug"]}/index.html'].decode()
            self.assertIn('<h2 id="change-title">What changed</h2>', markup)
            self.assertIn(escape(item.get('changed_from_previous') or
                                 'First playable version in this chronology.'), markup)
            previous = re.findall(r'class="prev" rel="prev" href="\.\./([^/]+)/"', markup)
            following = re.findall(r'class="next" rel="next" href="\.\./([^/]+)/"', markup)
            self.assertEqual(previous, [] if index == 0 else [playable[index - 1]['slug']])
            self.assertEqual(following, [] if index + 1 == len(playable)
                             else [playable[index + 1]['slug']])

    def test_catalog_groups_playable_editions_and_collapsed_milestones(self):
        for markup in (SHELL_HTML, ITERATIONS_HTML):
            page = PageElements(markup)
            headings = [attrs for tag, attrs in page.elements
                        if tag == 'div' and attrs.get('class') == 'catalog-section']
            milestones = [attrs for tag, attrs in page.elements
                          if tag == 'details' and attrs.get('class') == 'catalog-section']
            self.assertEqual(len(headings), 2)
            self.assertEqual(len(milestones), 1)
            self.assertEqual(milestones[0].get('id'), 'milestones')
            self.assertNotIn('open', milestones[0])
            unavailable = [attrs for tag, attrs in page.elements
                           if tag == 'strong' and attrs.get('class') == 'not-playable']
            self.assertEqual(len(unavailable),
                             sum(not item.get('url') for item in ENGINEERED_ITERATIONS))
            self.assertNotIn('simvl-live', markup)
            self.assertNotIn('edition-porn', markup)

    def test_catalog_defers_per_version_detail_to_version_pages(self):
        for markup in (SHELL_HTML, ITERATIONS_HTML):
            self.assertNotIn('iteration-help', markup)
            self.assertNotIn('caption-details', markup)
            self.assertNotIn('<summary>How to use it</summary>', markup)
            self.assertIn('Caption, how to use it, and embed →', markup)
            self.assertIn('data-src="visual-proof/versions/', markup)
            self.assertNotIn('iteration-still" src="', markup)
            self.assertNotIn('edition-diagram" src="', markup)
        pages = version_page_files()
        with_guides = 0
        for item in ENGINEERED_ITERATIONS:
            if not item.get('url'):
                continue
            markup = pages[f'versions/{item["slug"]}/index.html'].decode()
            controls = VERSION_CONTROLS.get(item['slug'], {}).get('controls') or ()
            if controls:
                self.assertIn('How to use it', markup)
                with_guides += 1
            else:
                self.assertNotIn('How to use it', markup)
            if item.get('caption'):
                self.assertIn('<section class="caption"', markup)
                self.assertIn(escape(item['caption']), markup)
        self.assertEqual(with_guides, 12)
        self.assertIn('Click the replay field or focus it and press Space',
                      pages['versions/authored-loops/index.html'].decode())
        self.assertIn('SOURCE controls choose which clips are allowed',
                      pages['versions/modular-lab/index.html'].decode())

    def test_every_catalog_card_has_a_stable_permalink_and_accessible_copy_control(self):
        page = PageElements(ITERATIONS_HTML)
        cards = [attrs for tag, attrs in page.elements
                 if tag == 'li' and attrs.get('class') == 'iteration']
        buttons = [attrs for tag, attrs in page.elements
                   if tag == 'button' and attrs.get('class') == 'copy-link' and
                   attrs.get('data-permalink', '').startswith('#v-')]
        statuses = [attrs for tag, attrs in page.elements
                    if tag == 'span' and attrs.get('class') == 'copy-status']
        expected_ids = {f"v-{item['slug']}" for item in ENGINEERED_ITERATIONS}
        self.assertEqual({card['id'] for card in cards}, expected_ids)
        self.assertEqual(len(cards), len(expected_ids), 'card fragment ids must be unique')
        # A card is not a Tab stop (an unnamed focusable list item fails the audit); the permalink script makes the
        # opened card focusable just before it moves focus there.
        self.assertTrue(all('tabindex' not in card for card in cards))
        self.assertIn('card.tabIndex=-1;card.focus(', SHELL_JS)
        self.assertEqual({button['data-permalink'] for button in buttons}, {
            f'#{identifier}' for identifier in expected_ids})
        self.assertEqual(len(statuses), len(cards))
        self.assertTrue(all(status.get('role') == 'status' and
                            status.get('aria-live') == 'polite' for status in statuses))
        self.assertIn('prefers-reduced-motion', ITERATIONS_HTML)
        self.assertIn('The link is selected; copy it manually.', SHELL_JS)
        self.assertIn("card.querySelector('.permalink-tools .copy-status')", SHELL_JS)
        self.assertIn("card.querySelector('.permalink-fallback:not(.caption-fallback)')", SHELL_JS)
        self.assertIn('observeCatalogMedia', SHELL_JS)
        self.assertIn('IntersectionObserver', SHELL_JS)
        self.assertIn('data-history', ITERATIONS_HTML)
        self.assertNotIn("fetch('iterations.json')", SHELL_JS)

    def test_every_process_event_has_matching_ids_and_accessible_share_controls(self):
        entries = load_timeline()
        for markup in (SHELL_HTML, PROCESS_HTML):
            page = PageElements(markup)
            events = [attrs for tag, attrs in page.elements
                      if tag == 'li' and attrs.get('class') == 'process-event']
            buttons = [attrs for tag, attrs in page.elements
                       if tag == 'button' and attrs.get('data-permalink', '').find('/process.html#') != -1]
            self.assertEqual([event['id'] for event in events], [entry['slug'] for entry in entries])
            self.assertTrue(all('tabindex' not in event for event in events))
            self.assertEqual([button['data-permalink'] for button in buttons], [
                f"https://loop-compositor-studio.pages.dev/process.html#{entry['slug']}"
                for entry in entries])
            self.assertTrue(all(button.get('aria-label', '').startswith('Copy permanent link to ')
                                for button in buttons))
        self.assertIn("contains('process-event')", SHELL_JS)
        self.assertIn("prefers-reduced-motion: reduce", SHELL_JS)

    def test_direct_catalog_is_visible_without_javascript(self):
        page = PageElements(ITERATIONS_HTML)
        body = next(attrs for tag, attrs in page.elements if tag == 'body')
        catalog = next(attrs for tag, attrs in page.elements
                       if tag == 'section' and attrs.get('id') == 'iterations')
        self.assertEqual(body['data-default-view'], 'iterations')
        self.assertNotIn('hidden', catalog)
        self.assertEqual(ITERATIONS_HTML.count('class="iteration"'),
                         len(ENGINEERED_ITERATIONS))

    def test_catalog_filter_controls_and_derived_card_metadata_are_published(self):
        page = PageElements(ITERATIONS_HTML)
        controls = {attrs.get('id'): (tag, attrs) for tag, attrs in page.elements
                    if attrs.get('id', '').startswith('catalog-')}
        self.assertEqual(controls['catalog-filters'][0], 'form')
        self.assertEqual(controls['catalog-filters'][1]['role'], 'search')
        self.assertEqual(controls['catalog-search'][1]['type'], 'search')
        self.assertEqual(controls['catalog-results'][1]['aria-live'], 'polite')
        self.assertIn('catalog-empty', controls)
        cards = [attrs for tag, attrs in page.elements
                 if tag == 'li' and 'iteration' in attrs.get('class', '').split()]
        by_id = {card['id']: card for card in cards}
        for item in ENGINEERED_ITERATIONS:
            card = by_id['v-' + item['slug']]
            expected_kind = ('playable' if item.get('url') else
                             'edition' if item['kind'] == 'edition' else 'milestone')
            self.assertEqual(card['data-kind'], expected_kind)
            self.assertEqual(card['data-year'], item['date'][:4])
            search = card.get('data-search') or ''
            self.assertIn(item['description'], search)
            if item.get('caption'):
                self.assertIn(item['caption'], search)
            for control in (VERSION_CONTROLS.get(item['slug'], {}).get('controls') or ()):
                self.assertIn(control['text'], search)
            if not item.get('url') and not item.get('configuration'):
                # No detail page: the visible card keeps the full description.
                self.assertIn(item['description'], ITERATIONS_HTML)

    def test_catalog_and_original_build_history_are_both_published(self):
        files = studio_files()
        self.assertEqual(files['iterations.html'].decode(), ITERATIONS_HTML)
        self.assertEqual(json.loads(files['engineered-iterations.json']),
                         list(ENGINEERED_ITERATIONS))
        history = json.loads(files['iterations.json'])
        self.assertEqual(history, json.loads(ITERATIONS_JSON))
        self.assertEqual(len(history), 57)
        self.assertEqual(history[0]['revision'],
                         'd6b61b72fc197455837c0fd824a9bfd0dcfafb55')

    def test_deployment_history_retries_after_a_failed_fetch(self):
        """A failed history fetch must not stick the disclosure closed forever (#642)."""
        self.assertIn('deploymentHistoryLoading=false', SHELL_JS)
        self.assertIn('.finally(()=>{deploymentHistoryLoading=false;})', SHELL_JS)
        self.run_node(r"""
(async()=>{
 const s=makeShell('iterations');
 let calls=0;
 const item={url:'https://abcd1234.loop-compositor-studio.pages.dev',
  title:'Recorded upload',date:'2026-11-08T00:00:00Z',revision:'deadbeef'};
 s.setFetch(url=>{
  assert.equal(url,'iterations.json');
  calls+=1;
  if(calls===1)return Promise.resolve({ok:false,json:()=>Promise.resolve([])});
  return Promise.resolve({ok:true,json:()=>Promise.resolve([item])});
 });
 s.openHistory();
 await new Promise(resolve=>setImmediate(resolve));
 assert.equal(calls,1);
 assert.equal(s.value('deploymentHistoryLoaded'),false);
 assert.equal(s.nodes.builds.textContent,
  'The deployment history could not load. The versions above remain available.');
 s.openHistory();
 await new Promise(resolve=>setImmediate(resolve));
 assert.equal(calls,2);
 assert.equal(s.value('deploymentHistoryLoaded'),true);
 assert.equal(s.nodes.builds.children.length,1);
 assert.equal(s.nodes.builds.children[0].children[0].textContent,'Recorded upload');
 assert.equal(s.nodes.builds.children[0].children[0].getAttribute('aria-label'),
  'Recorded upload (build abcd1234)');
 s.openHistory();
 await new Promise(resolve=>setImmediate(resolve));
 assert.equal(calls,2,'successful load must not refetch');
})().catch(error=>{console.error(error);process.exitCode=1});
""")

    def test_deployment_history_retries_after_a_reply_that_is_not_a_list(self):
        """A 200 reply that is not a list is a failed load, not a finished one."""
        self.run_node(r"""
(async()=>{
 const s=makeShell('iterations');
 const replies=[{},'',null,[]];
 let calls=0;
 s.setFetch(()=>{const body=replies[calls++];return Promise.resolve({ok:true,json:()=>Promise.resolve(body)});});
 for(const attempt of [1,2,3]){
  s.openHistory();
  await new Promise(resolve=>setImmediate(resolve));
  assert.equal(calls,attempt);
  assert.equal(s.value('deploymentHistoryLoaded'),false);
  assert.equal(s.nodes.builds.textContent,
   'The deployment history could not load. The versions above remain available.');
 }
 s.openHistory();
 await new Promise(resolve=>setImmediate(resolve));
 assert.equal(calls,4);
 assert.equal(s.value('deploymentHistoryLoaded'),true);
})().catch(error=>{console.error(error);process.exitCode=1});
""")


class CatalogFilterBrowserTests(unittest.TestCase):
    """The real catalog page in Chromium: matching, no results, Clear, Enter, fragments."""

    @classmethod
    def setUpClass(cls):
        # Playwright is a verification dependency, not an optional enhancement to
        # this suite.  Let a missing installation fail CI instead of hiding all of
        # the browser assertions behind a skip.
        from playwright.sync_api import sync_playwright
        from simvltanea.browser.silent_browser import silent_launch
        from simvltanea.browser.test_browser_runtime import browser_executable
        cls.pw = sync_playwright().start()
        cls.browser = silent_launch(cls.pw.chromium, executable_path=browser_executable(),
                                    headless=True, args=['--no-sandbox'])

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.pw.stop()

    def open_catalog(self, fragment='', stored=None):
        files = studio_files()
        origin = 'http://localhost'
        context = self.browser.new_context()
        self.addCleanup(context.close)
        if stored is not None:
            context.add_init_script('localStorage.setItem("simvltanea:iteration-filters",%s)'
                                    % json.dumps(json.dumps(stored)))
        page = context.new_page()
        errors = []
        page.on('pageerror', lambda error: errors.append(str(error)))

        def serve(route):
            name = route.request.url.split('?')[0].rsplit('/', 1)[-1] or 'index.html'
            body = files.get(name)
            if body is None:
                route.fulfill(status=404, body=b'')
                return
            kind = ('text/html' if name.endswith('.html') else
                    'application/javascript' if name.endswith('.js') else 'application/octet-stream')
            route.fulfill(status=200, body=body, content_type=kind)
        page.route(origin + '/**', serve)
        page.goto(origin + '/iterations.html' + fragment)
        page.wait_for_selector('#catalog-results')
        self.addCleanup(lambda: self.assertEqual(errors, []))
        return page

    def wait_shown(self, page, count):
        for _ in range(100):
            if self.shown(page) == count:
                return
            page.wait_for_timeout(25)
        self.assertEqual(self.shown(page), count)

    def shown(self, page):
        return page.evaluate('document.querySelectorAll(".iteration:not([hidden])").length')

    def test_search_no_results_and_clear_restore_the_full_catalog(self):
        total = len(ENGINEERED_ITERATIONS)
        page = self.open_catalog()
        self.assertEqual(self.shown(page), total)
        page.fill('#catalog-search', ENGINEERED_ITERATIONS[0]['title'][:12])
        self.assertGreaterEqual(self.shown(page), 1)
        self.assertLess(self.shown(page), total)
        page.fill('#catalog-search', 'zzzznomatch')
        self.assertEqual(self.shown(page), 0)
        self.assertFalse(page.is_hidden('#catalog-empty'))
        page.click('#catalog-filters button[type=reset]')
        self.wait_shown(page, total)
        self.assertEqual(page.input_value('#catalog-search'), '')
        self.assertTrue(page.is_hidden('#catalog-empty'))
        self.assertEqual(page.text_content('#catalog-results'), f'Showing all {total} iterations.')

    def test_searching_for_a_milestone_opens_its_disclosure_and_shows_the_card(self):
        item = next(item for item in ENGINEERED_ITERATIONS
                    if item['title'] == 'Installed Package Check')
        page = self.open_catalog()
        card = page.locator('#v-' + item['slug'])
        self.assertFalse(card.is_visible())
        page.fill('#catalog-search', item['title'])
        self.assertEqual(self.shown(page), 1)
        self.assertTrue(card.is_visible())
        self.assertTrue(card.locator('xpath=ancestor::details').get_attribute('open') is not None)

    def test_group_filter_clears_and_enter_does_not_navigate(self):
        page = self.open_catalog()
        page.select_option('#catalog-kind', 'edition')
        self.assertLess(self.shown(page), len(ENGINEERED_ITERATIONS))
        page.click('#catalog-filters button[type=reset]')
        self.wait_shown(page, len(ENGINEERED_ITERATIONS))
        self.assertEqual(page.input_value('#catalog-kind'), 'all')
        page.evaluate('window.marker = 1')
        page.focus('#catalog-search')
        page.keyboard.type('zzzz')
        page.keyboard.press('Enter')
        page.wait_for_timeout(200)
        self.assertEqual(page.evaluate('window.marker'), 1)
        self.assertNotIn('?', page.url)

    def test_fragment_beats_a_stale_filter_once_then_filters_apply_normally(self):
        slug = ENGINEERED_ITERATIONS[0]['slug']
        page = self.open_catalog('#v-' + slug, stored={'search': 'zzzznomatch', 'kind': 'all', 'year': 'all'})
        self.assertEqual(self.shown(page), 1)
        self.assertFalse(page.is_hidden('#v-' + slug))
        page.fill('#catalog-search', 'zzzznomatch')
        self.assertEqual(self.shown(page), 0)
        self.assertFalse(page.is_hidden('#catalog-empty'))

    def test_stored_filter_is_restored_without_a_fragment(self):
        page = self.open_catalog(stored={'search': 'zzzznomatch', 'kind': 'all', 'year': 'all'})
        self.assertEqual(self.shown(page), 0)
        page.click('#catalog-filters button[type=reset]')
        self.wait_shown(page, len(ENGINEERED_ITERATIONS))

    def test_search_query_from_the_not_found_page_fills_the_search_box(self):
        item = next(item for item in ENGINEERED_ITERATIONS if item['slug'] == 'edition-accidents')
        page = self.open_catalog('?search=' + item['revision'])
        self.assertEqual(page.input_value('#catalog-search'), item['revision'])
        self.assertFalse(page.is_hidden('#v-' + item['slug']))
        self.assertLess(self.shown(page), len(ENGINEERED_ITERATIONS))

    def test_linked_search_ignores_saved_group_and_date_filters(self):
        item = next(item for item in ENGINEERED_ITERATIONS if item['slug'] == 'edition-accidents')
        page = self.open_catalog('?search=' + item['revision'],
                                 stored={'search': '', 'kind': 'milestone', 'year': '2099'})
        self.assertEqual(page.input_value('#catalog-kind'), 'all')
        self.assertEqual(page.input_value('#catalog-year'), 'all')
        self.assertFalse(page.is_hidden('#v-' + item['slug']))

    def test_search_includes_full_revisions_and_canonical_dates(self):
        item = next(item for item in ENGINEERED_ITERATIONS
                    if item['slug'] == 'edition-accidents')
        page = self.open_catalog()
        page.fill('#catalog-search', item['revision'])
        same_revision = [other for other in ENGINEERED_ITERATIONS
                         if item['revision'] in other['revision']]
        # Several cards are built from one revision; every match must come from that set.
        self.assertGreaterEqual(self.shown(page), 1)
        self.assertLessEqual(self.shown(page), len(same_revision))
        self.assertFalse(page.is_hidden('#v-' + item['slug']))
        page.fill('#catalog-search', item['date'])
        self.assertGreaterEqual(self.shown(page), 1)
        self.assertFalse(page.is_hidden('#v-' + item['slug']))

    def test_catalog_remains_accessible_with_javascript_disabled(self):
        files = studio_files()
        context = self.browser.new_context(java_script_enabled=False)
        self.addCleanup(context.close)
        page = context.new_page()

        def serve(route):
            name = route.request.url.rsplit('/', 1)[-1] or 'index.html'
            body = files.get(name)
            route.fulfill(status=200 if body is not None else 404, body=body or b'',
                          content_type='text/html')

        page.route('http://localhost/**', serve)
        page.goto('http://localhost/iterations.html')
        self.assertEqual(page.locator('.iteration').count(), len(ENGINEERED_ITERATIONS))
        # Closed disclosures hide their cards until opened; the native <summary> works without JavaScript.
        for summary in page.locator('details.catalog-section > summary').all():
            self.assertTrue(summary.is_visible())
            summary.click()
        self.assertEqual(page.locator('.iteration:visible').count(), len(ENGINEERED_ITERATIONS))
        first_link = page.locator('.iteration-open').first
        self.assertTrue(first_link.is_visible())
        self.assertTrue(first_link.get_attribute('href'))


if __name__ == '__main__':
    unittest.main()
