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
from .browser_shell import (ITERATIONS_HTML, ITERATIONS_JSON, PROCESS_HTML, SHELL_HTML, SHELL_JS,
                            version_page_files)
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
 function element(){return {hidden:false,dataset:{},setAttribute(k,v){this[k]=v},
  removeAttribute(k){delete this[k]},append(){},addEventListener(){}};}
 const links=['watch','compose','iterations','process'].map(name=>
  Object.assign(element(),{dataset:{view:name}}));
 nodes.views={append(frame){mounted.push(frame)}};
 nodes.iterations=element();nodes.process=element();nodes.builds={append(){}};
 const document={hidden:false,title:'',body:{dataset:{defaultView}},
  getElementById:id=>nodes[id],querySelectorAll:()=>links,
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
 const context=vm.createContext({document,
  location:{hash:'',search:'?seed=7',origin:'https://example.test'},
  addEventListener:(n,f)=>events[n]=f,
  fetch:()=>Promise.resolve({ok:true,json:()=>Promise.resolve([])})});
 vm.runInContext(SOURCE,context);
 return {context,document,events,nodes,links,messages,mounted,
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

    def test_direct_catalog_route_does_not_start_a_watch_session(self):
        self.run_node(r"""
const s=makeShell('iterations');
assert.equal(s.value('frames.size'),0);
assert.equal(s.mounted.length,0);
assert.equal(s.nodes.iterations.hidden,false);
assert.equal(s.links[2]['aria-current'],'page');
assert.equal(s.document.title,'SIMVLTANEA · Iterations');
s.go('#compose');
assert.equal(s.value('frames.size'),1);
const compose=s.value("frames.get('compose')");
s.go('#iterations');assert.deepEqual(s.messages,[compose]);
assert.equal(s.value('frames.size'),1);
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
        self.assertEqual(studio_files()['process.html'].decode(), PROCESS_HTML)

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
            self.assertNotIn('open', milestones[0])
            unavailable = [attrs for tag, attrs in page.elements
                           if tag == 'strong' and attrs.get('class') == 'not-playable']
            self.assertEqual(len(unavailable),
                             sum(not item.get('url') for item in ENGINEERED_ITERATIONS))
            self.assertNotIn('simvl-live', markup)
            self.assertNotIn('edition-porn', markup)

    def test_archived_replays_have_collapsed_how_to_guides(self):
        for markup in (SHELL_HTML, ITERATIONS_HTML):
            page = PageElements(markup)
            guides = [attrs for tag, attrs in page.elements
                      if tag == 'details' and attrs.get('class') == 'iteration-help']
            self.assertEqual(len(guides), 12)
            self.assertTrue(all('open' not in guide for guide in guides))
            self.assertEqual(markup.count('<summary>How to use it</summary>'), 12)
            self.assertIn('Click the replay field or focus it and press Space', markup)
            self.assertIn('SOURCE controls choose which clips are allowed', markup)

    def test_every_catalog_card_has_a_stable_permalink_and_accessible_copy_control(self):
        page = PageElements(ITERATIONS_HTML)
        cards = [attrs for tag, attrs in page.elements
                 if tag == 'li' and attrs.get('class') == 'iteration']
        buttons = [attrs for tag, attrs in page.elements
                   if tag == 'button' and attrs.get('class') == 'copy-link' and
                   attrs.get('data-permalink', '').find('/iterations.html#') != -1]
        statuses = [attrs for tag, attrs in page.elements
                    if tag == 'span' and attrs.get('class') == 'copy-status']
        expected_ids = {f"v-{item['slug']}" for item in ENGINEERED_ITERATIONS}
        self.assertEqual({card['id'] for card in cards}, expected_ids)
        self.assertEqual(len(cards), len(expected_ids), 'card fragment ids must be unique')
        self.assertTrue(all(card.get('tabindex') == '-1' for card in cards))
        self.assertEqual({button['data-permalink'] for button in buttons}, {
            f'https://loop-compositor-studio.pages.dev/iterations.html#{identifier}'
            for identifier in expected_ids})
        self.assertEqual(len(statuses), len(cards))
        self.assertTrue(all(status.get('role') == 'status' and
                            status.get('aria-live') == 'polite' for status in statuses))
        self.assertIn('prefers-reduced-motion', ITERATIONS_HTML)
        self.assertIn('The link is selected; copy it manually.', SHELL_JS)
        # The link handler must not pick up the caption's status or fallback textarea.
        self.assertIn("card.querySelector('.permalink-tools .copy-status')", SHELL_JS)
        self.assertIn("card.querySelector('.permalink-fallback:not(.caption-fallback)')", SHELL_JS)

    def test_every_process_event_has_matching_ids_and_accessible_share_controls(self):
        entries = load_timeline()
        for markup in (SHELL_HTML, PROCESS_HTML):
            page = PageElements(markup)
            events = [attrs for tag, attrs in page.elements
                      if tag == 'li' and attrs.get('class') == 'process-event']
            buttons = [attrs for tag, attrs in page.elements
                       if tag == 'button' and attrs.get('data-permalink', '').find('/process.html#') != -1]
            self.assertEqual([event['id'] for event in events], [entry['slug'] for entry in entries])
            self.assertTrue(all(event.get('tabindex') == '-1' for event in events))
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


if __name__ == '__main__':
    unittest.main()
