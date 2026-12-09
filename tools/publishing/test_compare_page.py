from html.parser import HTMLParser
import hashlib
import base64
import json
import re
import shutil
from simvltanea import subprocess_retry as retry
import tempfile
import unittest
from pathlib import Path

from simvltanea.browser import ENGINEERED_ITERATIONS
from tools.publishing import compare_page
from tools.publishing.about_page import public_pages
from tools.publishing.compare_page import (COMPARE_PATH, SCRIPT, build_data, compare_chain, playable,
                                           render_compare)

PLAYABLE = [item["slug"] for item in ENGINEERED_ITERATIONS if item.get("url")]


class Page(HTMLParser):
    def __init__(self):
        super().__init__()
        self.options, self.hrefs, self.selects, self._select = [], [], set(), None
        self.items, self._in_chain = [], False

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "select":
            self._select = a["id"]
            self.selects.add(a["id"])
        if tag == "option":
            self.options.append((self._select, a["value"]))
        if tag == "a" and "href" in a:
            self.hrefs.append(a["href"])
        if tag == "ol" and a.get("class") == "chain":
            self._in_chain = True
        if tag == "li" and self._in_chain:
            self.items.append(1)

    def handle_endtag(self, tag):
        if tag == "select":
            self._select = None
        if tag == "ol":
            self._in_chain = False


def parsed(html: bytes) -> Page:
    page = Page()
    page.feed(html.decode())
    return page


class CompareChainTests(unittest.TestCase):
    def test_steps_run_oldest_first_and_exclude_the_start(self):
        chain = compare_chain(PLAYABLE[2], PLAYABLE[6])
        self.assertEqual([s["slug"] for s in chain["steps"]], PLAYABLE[3:7])
        self.assertEqual([s["changed_from_previous"] for s in chain["steps"]],
                         [i["changed_from_previous"] for i in ENGINEERED_ITERATIONS if i["slug"] in PLAYABLE[3:7]])
        self.assertFalse(chain["swapped"])

    def test_reversed_pair_gives_the_same_order(self):
        forward = compare_chain(PLAYABLE[1], PLAYABLE[5])
        backward = compare_chain(PLAYABLE[5], PLAYABLE[1])
        self.assertEqual(forward["steps"], backward["steps"])
        self.assertEqual(forward["earlier"], backward["earlier"])
        self.assertTrue(backward["swapped"])

    def test_same_version_has_no_steps(self):
        self.assertEqual(compare_chain(PLAYABLE[3], PLAYABLE[3])["steps"], [])

    def test_unknown_slug_is_refused(self):
        with self.assertRaises(ValueError):
            compare_chain("no-such-version", PLAYABLE[0])
        with self.assertRaises(ValueError):
            compare_chain(PLAYABLE[0], "")

    def test_a_record_that_is_not_playable_is_refused(self):
        other = [i["slug"] for i in ENGINEERED_ITERATIONS if not i.get("url")]
        self.assertTrue(other)
        with self.assertRaises(ValueError):
            compare_chain(other[0], PLAYABLE[0])


class ComparePageTests(unittest.TestCase):
    def test_every_playable_version_is_selectable_in_both_lists(self):
        page = parsed(render_compare())
        for select in ("a", "b"):
            self.assertEqual([v for s, v in page.options if s == select], PLAYABLE)
        self.assertEqual(page.selects, {"a", "b"})

    def test_default_pair_is_first_and_latest_without_script(self):
        html = render_compare()
        data = build_data()
        self.assertEqual((data["first"], data["latest"]), (PLAYABLE[0], PLAYABLE[-1]))
        page = parsed(html)
        self.assertEqual(len(page.items), len(PLAYABLE) - 1)
        text = html.decode()
        before_script = text.split('<script type="application/json"')[0]
        for item in playable():
            if item["slug"] != PLAYABLE[0]:
                self.assertIn(item["changed_from_previous"].split(".")[0][:40], before_script.replace("&#x27;", "'"))
        self.assertIn(f'<option value="{PLAYABLE[-1]}" selected>', text)

    def test_no_script_visitors_get_a_notice_not_a_dead_submit(self):
        text = render_compare().decode()
        self.assertNotIn('type="submit"', text)
        self.assertNotIn("<button", text)
        self.assertIn("Without JavaScript this page shows only the first and the latest version", text)

    def test_links_land_on_existing_versions(self):
        for href in parsed(render_compare()).hrefs:
            if href.startswith("/versions/"):
                self.assertIn(href.split("/")[2], PLAYABLE)

    def test_embedded_data_matches_the_catalog_in_order(self):
        text = render_compare().decode()
        blob = re.search(r'id="compare-data">(.*?)</script>', text, re.S).group(1)
        data = json.loads(blob)
        self.assertEqual([v["slug"] for v in data["versions"]], PLAYABLE)
        for v, item in zip(data["versions"], playable()):
            self.assertEqual(v["change"], item.get("changed_from_previous", ""))
        self.assertNotIn("</script", blob.lower())

    def test_csp_hashes_match_the_inline_style_and_script(self):
        text = render_compare().decode()
        digest = lambda s: base64.b64encode(hashlib.sha256(s.encode()).digest()).decode()
        self.assertIn(f"script-src 'sha256-{digest(SCRIPT)}'", text)
        self.assertIn(f"style-src 'sha256-{digest(compare_page.STYLE)}'", text)
        self.assertEqual(len(re.findall(r"<script>", text)), 1)

    def test_deterministic_and_published(self):
        self.assertEqual(render_compare(), render_compare())
        self.assertEqual(public_pages()[COMPARE_PATH], render_compare())

    def test_listed_in_the_sitemap_and_linked_from_iterations(self):
        with tempfile.TemporaryDirectory() as tmp:
            site = Path(tmp)
            for name, data in public_pages().items():
                if name.endswith(".html"):
                    (site / name).parent.mkdir(parents=True, exist_ok=True)
                    (site / name).write_bytes(data)
            (site / "index.html").write_text("<!doctype html><title>x</title>")
            from tools.publishing.site_feeds import page_urls
            self.assertIn("https://loop-compositor-studio.pages.dev/compare/", page_urls(site))
        from simvltanea.browser.browser_shell import ITERATIONS_HTML
        self.assertIn('href="/compare/"', ITERATIONS_HTML)

    @unittest.skipUnless(shutil.which("node"), "node is not installed")
    def test_script_applies_the_same_rules_as_the_python_chain(self):
        data = build_data()
        driver = """
const data=%s;
const out={};
let store={};
function mk(){const e={children:[],className:'',textContent:'',appendChild(c){this.children.push(c);return c;},setAttribute(){},addEventListener(){}};
 Object.defineProperty(e,'textContent',{set(v){this.children=[];this._t=v;},get(){return this._t||''}});return e;}
const els={'compare-data':{textContent:JSON.stringify(data)},result:mk(),a:mk(),b:mk(),pick:mk()};
global.document={getElementById:id=>els[id],createElement:()=>mk(),createTextNode:s=>({text:s})};
global.location={href:'https://x/compare/'+process.argv[1],search:process.argv[1]};
global.history={replaceState(){}};
function flat(n){return (n.text||'')+(n.children||[]).map(flat).join('|')}
%s
console.log(JSON.stringify({text:flat(els.result),a:els.a.value,b:els.b.value}));
""" % (json.dumps(data), SCRIPT)
        def run(query):
            return json.loads(retry.run(["node", "-e", driver, query], capture_output=True, text=True, check=True).stdout)
        a, b = PLAYABLE[2], PLAYABLE[5]
        forward, backward = run(f"?a={a}&b={b}"), run(f"?a={b}&b={a}")
        for step in compare_chain(a, b)["steps"]:
            self.assertIn(step["changed_from_previous"], forward["text"])
        self.assertIn("oldest first", backward["text"])
        self.assertIn("same version", run(f"?a={a}&b={a}")["text"])
        self.assertIn("no playable version", run(f"?a=nope&b={a}")["text"])
        self.assertNotIn("What changed", run("?a=nope&b=" + a)["text"])
        for inherited in ("constructor", "toString", "__proto__", "hasOwnProperty"):
            refused = run(f"?a={inherited}&b={a}")["text"]
            self.assertIn("no playable version", refused, inherited)
            self.assertNotIn("What changed", refused, inherited)
        default = run("")
        self.assertIn(f"{len(PLAYABLE) - 1} steps", default["text"])
        self.assertEqual((default["a"], default["b"]), (PLAYABLE[0], PLAYABLE[-1]))


class CompareAvailabilityTests(unittest.TestCase):
    """The Compare page shows a preserved deployment's dated availability when the catalog has one, and is silent otherwise."""

    def catalog(self, with_status):
        items = [dict(i) for i in ENGINEERED_ITERATIONS if i.get("url")]
        for item in items:
            item.pop("availability", None)
        if with_status:
            items[0]["availability"] = {"status": "preserved external site", "last_verified": "2026-12-09"}
            items[-1]["availability"] = {"status": "<b>gone</b>", "last_verified": "2026-12-08"}
        return items

    def test_cards_show_status_and_date_when_the_catalog_has_them(self):
        html = render_compare(catalog=self.catalog(True)).decode()
        self.assertIn('<p class="availability"><strong>preserved external site</strong> · automated check '
                      '<time datetime="2026-12-09">2026-12-09</time></p>', html)
        self.assertIn('<strong>&lt;b&gt;gone&lt;/b&gt;</strong> · automated check <time datetime="2026-12-08">', html)
        self.assertNotIn("<b>gone</b>", html.split('<script type="application/json"')[0])

    def test_without_status_nothing_is_shown(self):
        html = render_compare(catalog=self.catalog(False)).decode()
        markup = html.split("</style>")[1].split('<script type="application/json"')[0]
        self.assertNotIn('class="availability"', markup)
        self.assertNotIn("automated check", markup)
        for record in build_data(catalog=self.catalog(False))["versions"]:
            self.assertNotIn("availability", record)

    def test_embedded_data_carries_only_status_and_date(self):
        data = build_data(catalog=self.catalog(True))
        self.assertEqual(data["versions"][0]["availability"],
                         {"status": "preserved external site", "last_verified": "2026-12-09"})
        self.assertNotIn("availability", data["versions"][1])

    def test_the_real_catalog_status_reaches_the_page(self):
        deployed = [i for i in playable() if i.get("availability")]
        data = {v["slug"]: v for v in build_data()["versions"]}
        for item in deployed:
            self.assertEqual(data[item["slug"]]["availability"]["status"], item["availability"]["status"])

    @unittest.skipUnless(shutil.which("node"), "node is not installed")
    def test_script_renders_status_only_for_versions_that_have_it(self):
        data = build_data(catalog=self.catalog(True))
        a, b = data["first"], data["versions"][1]["slug"]
        driver = """
const data=%s;
function mk(){const e={children:[],className:'',attrs:{},appendChild(c){this.children.push(c);return c;},setAttribute(k,v){this.attrs[k]=v;},addEventListener(){}};
 Object.defineProperty(e,'textContent',{set(v){this.children=[];this._t=v;},get(){return this._t||''}});return e;}
const els={'compare-data':{textContent:JSON.stringify(data)},result:mk(),a:mk(),b:mk(),pick:mk()};
global.document={getElementById:id=>els[id],createElement:()=>mk(),createTextNode:s=>({text:s})};
global.location={href:'https://x/compare/'+process.argv[1],search:process.argv[1]};
global.history={replaceState(){}};
function flat(n){return (n.text||'')+(n._t||'')+(n.children||[]).map(flat).join('|')}
%s
console.log(JSON.stringify({text:flat(els.result)}));
""" % (json.dumps(data), SCRIPT)
        run = lambda q: json.loads(retry.run(["node", "-e", driver, q], capture_output=True, text=True, check=True).stdout)["text"]
        shown = run(f"?a={a}&b={b}")
        self.assertIn("preserved external site", shown)
        self.assertIn("automated check", shown)
        self.assertIn("2026-12-09", shown)
        quiet = run(f"?a={b}&b={b}")
        self.assertNotIn("automated check", quiet)


if __name__ == "__main__":
    unittest.main()
