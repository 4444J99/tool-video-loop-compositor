"""Tests for the site budget gate: planted weight and external hosts fail, a clean site and the config pass."""
from __future__ import annotations

import contextlib
import io
import json
import os
import tempfile
import unittest
from pathlib import Path

from tools.verification import verify_site_budget as budget

PAGE = '<!doctype html><link rel="stylesheet" href="style.css"><script src="app.js" defer></script><p>hello</p>'
CONFIG = {
    "schema": budget.SCHEMA,
    "kinds": [
        {"name": "front", "match": ["index.html"], "max_bytes": 20000, "reason": "test front page"},
        {"name": "page", "match": ["*"], "max_bytes": 5000, "reason": "test other pages"},
    ],
    "hosts": {"own": ["example.test"], "allowed": {"www.w3.org": "namespace identifier, never fetched"}},
}


def build(extra: dict[str, str | bytes] | None = None, index: str = PAGE) -> Path:
    root = Path(tempfile.mkdtemp())
    files = {"index.html": index, "style.css": "p{color:#222;background:url(bg.png)}", "bg.png": b"x" * 1000,
             "app.js": "fetch('data.json'); const label = 'lab.html';", "data.json": "{}" + " " * 500,
             "lab.html": "<p>lab</p>"}
    files.update(extra or {})
    for name, content in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content if isinstance(content, bytes) else content.encode("utf-8"))
    return root


class SiteBudgetTests(unittest.TestCase):
    def test_clean_site_passes_and_weighs_the_closure(self):
        site = build()
        rows, failures = budget.check(site, CONFIG)
        self.assertEqual(failures, [])
        index = next(row for row in rows if row["page"] == "index.html")
        expected = sum((site / n).stat().st_size for n in ("index.html", "style.css", "bg.png", "app.js", "data.json"))
        self.assertEqual(index["bytes"], expected)  # css url() and script literal followed; page names are not loads
        self.assertEqual(rows, sorted(rows, key=lambda row: -row["bytes"]))

    def test_hidden_lazy_image_is_not_a_screen_first_load(self):
        hidden = build({"still.png": b"\0" * 100_000},
                       PAGE + '<img src="still.png" width="480" height="270" loading="lazy" alt="" hidden>')
        self.assertNotIn("still.png", budget.first_load(hidden, "index.html"))
        shown = build({"still.png": b"\0" * 100_000},
                      PAGE + '<img src="still.png" width="480" height="270" loading="lazy" alt="">')
        self.assertIn("still.png", budget.first_load(shown, "index.html"))
        eager = build({"still.png": b"\0" * 100_000},
                      PAGE + '<img src="still.png" width="480" height="270" alt="" hidden>')
        self.assertIn("still.png", budget.first_load(eager, "index.html"))

    def test_planted_five_megabyte_image_fails(self):
        site = build({"huge.jpg": b"\0" * (5 * 1024 * 1024)}, PAGE + '<img src="huge.jpg" alt="">')
        failures = budget.check(site, CONFIG)[1]
        self.assertEqual(len(failures), 1)
        self.assertIn("index.html: first load", failures[0])
        self.assertIn("front budget", failures[0])

    def test_planted_google_fonts_link_fails(self):
        link = '<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Inter">'
        failures = budget.check(build(index=PAGE + link), CONFIG)[1]
        self.assertEqual(len(failures), 1)
        self.assertIn("fonts.googleapis.com", failures[0])

    def test_planted_external_script_fails(self):
        failures = budget.check(build(index=PAGE + '<script src="https://cdn.example.org/lib.js"></script>'), CONFIG)[1]
        self.assertTrue(any("cdn.example.org" in failure for failure in failures))

    def test_other_external_references_fail(self):
        for name, text in {"protocol-relative": '<script src="//evil.example.org/a.js"></script>',
                           "css import": "@import url(https://fonts.example.org/f.css);",
                           "script literal": "load('https://analytics.example.org/t.js')"}.items():
            suffix = ".css" if name == "css import" else ".js" if name == "script literal" else ".html"
            site = build({f"extra{suffix}": text} if suffix != ".html" else {"extra.html": text})
            self.assertTrue(budget.check(site, CONFIG)[1], name)

    def test_own_host_and_allowed_host_pass(self):
        index = PAGE + '<a href="https://example.test/x">x</a><a href="https://sub.example.test/">y</a>' \
                       '<svg xmlns="http://www.w3.org/2000/svg"></svg>'
        self.assertEqual(budget.check(build(index=index), CONFIG)[1], [])
        self.assertTrue(budget.check(build(index=PAGE + '<a href="https://example.test.evil.org/">z</a>'), CONFIG)[1])

    def test_media_named_by_a_script_and_anchors_are_not_first_load(self):
        site = build({"clip.mp4": b"\0" * 3_000_000, "app.js": "play('clip.mp4')"}, PAGE + '<a href="clip.mp4">clip</a>')
        self.assertEqual(budget.check(site, CONFIG)[1], [])

    def test_video_loads_unless_preload_none(self):
        site = build({"clip.mp4": b"\0" * 100_000})
        self.assertTrue(budget.check(site, CONFIG)[0][0]["bytes"] < 20000)
        loaded = build({"clip.mp4": b"\0" * 100_000}, PAGE + '<video src="clip.mp4" autoplay></video>')
        self.assertTrue(budget.check(loaded, CONFIG)[1])
        lazy = build({"clip.mp4": b"\0" * 100_000}, PAGE + '<video src="clip.mp4" preload="none"></video>')
        self.assertEqual(budget.check(lazy, CONFIG)[1], [])

    def test_absolute_url_on_the_own_host_counts_like_a_relative_one(self):
        site = build({"big.png": b"\0" * 100_000}, PAGE + '<img src="https://example.test/big.png" alt="">')
        failures = budget.check(site, CONFIG)[1]
        self.assertEqual(len(failures), 1)
        self.assertIn("first load", failures[0])
        self.assertTrue(budget.first_load(site, "index.html", ("example.test",))["big.png"])
        self.assertNotIn("big.png", budget.first_load(site, "index.html", ("other.test",)))

    def test_deployment_subdomain_urls_count_too(self):
        site = build({"big.png": b"\0" * 100_000}, PAGE + '<img src="https://75cafe28.example.test/big.png" alt="">')
        self.assertTrue(budget.check(site, CONFIG)[1])

    def test_module_imports_resolve_against_the_importing_script(self):
        site = build({"assets/main.js": "import './dependency.js';", "assets/dependency.js": "//" + "x" * 100_000},
                     PAGE + '<script type="module" src="assets/main.js"></script>')
        files = budget.first_load(site, "index.html")
        self.assertIn("assets/dependency.js", files)
        self.assertTrue(budget.check(site, CONFIG)[1])

    def test_protocol_relative_urls_follow_the_host_allowlist(self):
        own = build({"big.png": b"\0" * 100_000}, PAGE + '<img src="//example.test/big.png" alt="">')
        failures = budget.check(own, CONFIG)[1]
        self.assertTrue(any("exceeds" in f for f in failures))
        self.assertFalse(any("reference to host" in f for f in failures))
        sub = build({}, PAGE + '<img src="//75cafe28.example.test/x.png" alt="">')
        self.assertEqual(budget.check(sub, CONFIG)[1], [])
        allowed = build({}, PAGE + '<a href="//www.w3.org/x.png">link</a>')
        self.assertEqual(budget.check(allowed, CONFIG)[1], [])
        foreign = build({}, PAGE + '<img src="//evil.example.org/x.png" alt="">')
        self.assertTrue(any("evil.example.org" in f for f in budget.check(foreign, CONFIG)[1]))

    def test_mjs_modules_are_followed_and_scanned(self):
        site = build({"main.mjs": "import './dependency.js'; fetch('https://analytics.example.org/t');",
                      "dependency.js": "//" + "x" * 100_000}, PAGE + '<script type="module" src="main.mjs"></script>')
        self.assertIn("dependency.js", budget.first_load(site, "index.html"))
        failures = budget.check(site, CONFIG)[1]
        self.assertTrue(any("exceeds" in f for f in failures))
        self.assertTrue(any("analytics.example.org" in f for f in failures))

    def test_fetch_strings_resolve_against_the_document_before_script_siblings(self):
        site = build({"assets/app.js": "fetch('data.json');", "assets/data.json": "{}", "data.json": " " * 100_000},
                     '<!doctype html><script src="assets/app.js"></script>')
        self.assertIn("data.json", budget.first_load(site, "index.html"))
        self.assertNotIn("assets/data.json", budget.first_load(site, "index.html"))

    def test_svg_documents_are_scanned_for_foreign_hosts(self):
        site = build({"logo.svg": '<svg xmlns="http://www.w3.org/2000/svg"><image href="https://evil.example.org/t.png"/></svg>'},
                     PAGE + '<object data="logo.svg"></object>')
        self.assertTrue(any("evil.example.org" in f for f in budget.check(site, CONFIG)[1]))

    def test_an_embedded_svg_counts_what_it_loads(self):
        site = build({"diagram.svg": '<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink">'
                                     '<image xlink:href="big.png"/><style>.a{background:url(more.png)}</style></svg>',
                      "big.png": b"\0" * 100_000, "more.png": b"\0" * 50_000},
                     PAGE + '<object data="diagram.svg"></object>')
        files = budget.first_load(site, "index.html")
        self.assertIn("big.png", files)
        self.assertIn("more.png", files)
        self.assertTrue(any("exceeds" in f for f in budget.check(site, CONFIG)[1]))

    def test_a_shared_script_is_traversed_for_each_framed_document(self):
        site = build({"shared.js": "fetch('data.json');", "a/data.json": " " * 100_000, "b/data.json": "{}",
                      "a/index.html": '<script src="/shared.js"></script>', "b/index.html": '<script src="/shared.js"></script>'},
                     '<!doctype html><iframe src="a/index.html"></iframe><iframe src="b/index.html"></iframe>')
        self.assertIn("a/data.json", budget.first_load(site, "index.html"))
        self.assertIn("b/data.json", budget.first_load(site, "index.html"))

    def test_sources_inside_a_deferred_video_are_not_first_load(self):
        clip = {"big.mp4": b"\0" * 100_000}
        lazy = build(clip, PAGE + '<video preload="none"><source src="big.mp4"></video>')
        self.assertEqual(budget.check(lazy, CONFIG)[1], [])
        eager = build(clip, PAGE + '<video><source src="big.mp4"></video>')
        self.assertTrue(budget.check(eager, CONFIG)[1])
        after = build(clip, PAGE + '<video preload="none"></video><video><source src="big.mp4"></video>')
        self.assertTrue(budget.check(after, CONFIG)[1])

    def test_framed_page_scripts_resolve_against_the_framed_page(self):
        site = build({"wrap/index.html": '<iframe src="original/index.html"></iframe>',
                      "wrap/original/index.html": '<script src="ui.js"></script>',
                      "wrap/original/ui.js": "fetch('layouts.json')",
                      "wrap/original/layouts.json": "[" + "0," * 50_000 + "0]",
                      "layouts.json": "[]"})
        files = budget.first_load(site, "wrap/index.html")
        self.assertIn("wrap/original/layouts.json", files)
        self.assertNotIn("layouts.json", files)
        self.assertEqual(files["wrap/original/layouts.json"], (site / "wrap/original/layouts.json").stat().st_size)

    def test_a_document_the_page_mounts_on_load_counts_through_also_loads(self):
        site = build({"watch.html": '<script src="big.js"></script>', "big.js": "x" * 100_000},
                     PAGE + "<script>const f=document.createElement('iframe');f.src='wat'+'ch.html';</script>")
        self.assertNotIn("watch.html", budget.first_load(site, "index.html"))
        config = json.loads(json.dumps(CONFIG))
        config["kinds"][0]["also_loads"] = ["watch.html"]
        rows, failures = budget.check(site, config)
        self.assertGreater(rows[0]["bytes"], 100_000)
        self.assertTrue(any("index.html: first load" in f for f in failures))
        config["kinds"][0]["also_loads"] = "watch.html"
        path = Path(tempfile.mkdtemp()) / "c.json"
        path.write_text(json.dumps(config), encoding="utf-8")
        with self.assertRaises(ValueError):
            budget.load_config(path)

    def test_the_repository_front_page_budget_covers_watch(self):
        config = budget.load_config(budget.config_path())
        self.assertEqual(budget.kind_of("index.html", config["kinds"])["also_loads"], ["watch.html"])

    def test_inline_svg_image_references_count(self):
        for markup in ('<svg><image href="big.png"/></svg>', '<svg><image xlink:href="big.png"/></svg>',
                       '<svg><use href="big.png#a"/></svg>', '<svg><a href="big.png"><text>x</text></a></svg>'):
            site = build({"big.png": b"\0" * 100_000}, PAGE + markup)
            counted = "big.png" in budget.first_load(site, "index.html")
            self.assertEqual(counted, "<a " not in markup, markup)

    def test_offline_worker_cache_list_is_not_followed(self):
        site = build({"sw.js": "const FILES=['big.png']", "big.png": b"\0" * 1_000_000,
                      "offline.js": "navigator.serviceWorker.register('sw.js', {scope: './'});"},
                     PAGE + '<script src="offline.js"></script>')
        self.assertEqual(budget.check(site, CONFIG)[1], [])

    def test_a_script_named_sw_js_that_nothing_registers_is_followed(self):
        site = build({"assets/sw.js": "fetch('/big.json')", "big.json": " " * 100_000},
                     PAGE + '<script src="assets/sw.js"></script>')
        self.assertIn("big.json", budget.first_load(site, "index.html"))
        self.assertTrue(budget.check(site, CONFIG)[1])

    def test_an_allowed_host_may_be_linked_but_not_loaded(self):
        linked = build(index=PAGE + '<a href="https://www.w3.org/x">x</a>')
        self.assertEqual(budget.check(linked, CONFIG)[1], [])
        for markup in ('<script src="https://www.w3.org/lib.js"></script>',
                       '<link rel="stylesheet" href="https://www.w3.org/s.css">',
                       '<img src="https://www.w3.org/x.png" alt="">',
                       '<iframe src="//www.w3.org/"></iframe>',
                       '<style>p{background:url(https://www.w3.org/x.png)}</style>'):
            failures = budget.check(build(index=PAGE + markup), CONFIG)[1]
            self.assertTrue(any("loads from host www.w3.org" in f for f in failures), markup)
        svg = build({"logo.svg": '<svg><image href="https://www.w3.org/x.png"/></svg>'}, PAGE + '<object data="logo.svg"></object>')
        self.assertTrue(any("loads from host" in f for f in budget.check(svg, CONFIG)[1]))

    def test_inert_template_contents_load_nothing_but_declarative_shadow_roots_do(self):
        big = {"big.png": b"\0" * 100_000}
        self.assertEqual(budget.check(build(big, PAGE + '<template><img src="big.png"></template>'), CONFIG)[1], [])
        self.assertTrue(budget.check(build(big, PAGE + '<template shadowrootmode="open"><img src="big.png"></template>'), CONFIG)[1])
        after = PAGE + '<template><p>x</p></template><img src="big.png">'
        self.assertTrue(budget.check(build(big, after), CONFIG)[1])

    def test_inline_svg_navigation_links_and_embedded_svg_links_are_not_loads(self):
        big = {"big.png": b"\0" * 100_000}
        site = build({**big, "d.svg": '<svg xmlns:xlink="http://www.w3.org/1999/xlink"><a xlink:href="big.png"><text>x</text></a></svg>'},
                     PAGE + '<object data="d.svg"></object>')
        self.assertEqual(budget.check(site, CONFIG)[1], [])

    def test_explicit_fetches_count_whatever_the_extension(self):
        site = build({"app.js": "fetch('payload.txt'); const label = 'notes.txt';", "payload.txt": " " * 100_000,
                      "notes.txt": " " * 100_000})
        files = budget.first_load(site, "index.html")
        self.assertIn("payload.txt", files)
        self.assertNotIn("notes.txt", files)

    def test_comments_do_not_hide_imports_or_strings(self):
        site = build({"assets/main.js": "import /* dependency */ './dep.js';", "assets/dep.js": "//" + "x" * 100_000,
                      "dep.js": "", "app.js": "/* don't */ fetch('data.json');"},
                     '<!doctype html><script type="module" src="assets/main.js"></script><script src="app.js"></script>')
        files = budget.first_load(site, "index.html")
        self.assertIn("assets/dep.js", files)
        self.assertNotIn("dep.js", files)
        self.assertIn("data.json", files)

    def test_decoded_and_userinfo_hosts_are_foreign(self):
        for markup in ('<script src="https&#58;//evil.example.org/a.js"></script>',
                       '<img src="//example.test@evil.example.org/x.png" alt="">'):
            failures = budget.check(build(index=PAGE + markup), CONFIG)[1]
            self.assertTrue(any("evil.example.org" in f for f in failures), markup)

    def test_a_script_request_to_an_allowed_host_is_a_load(self):
        site = build({"app.js": "fetch('https://www.w3.org/huge.json');"})
        self.assertTrue(any("loads from host www.w3.org" in f for f in budget.check(site, CONFIG)[1]))
        named = build({"app.js": "const SOURCES = {a: 'https://www.w3.org/x.webm'};"})
        self.assertEqual(budget.check(named, CONFIG)[1], [])

    def test_worker_requests_resolve_against_the_worker(self):
        site = build({"app.js": "new Worker('assets/worker.js');", "assets/worker.js": "fetch('data.json');",
                      "assets/data.json": " " * 100_000, "data.json": "{}"})
        files = budget.first_load(site, "index.html")
        self.assertIn("assets/data.json", files)
        self.assertNotIn("data.json", files)
        self.assertTrue(budget.check(site, CONFIG)[1])

    def test_a_site_with_no_pages_fails(self):
        empty = Path(tempfile.mkdtemp())
        self.assertTrue(any("no HTML pages" in f for f in budget.check(empty, CONFIG)[1]))

    def test_measure_suggests_headroom(self):
        rows, _ = budget.check(build(), CONFIG)
        suggestion = budget.suggested(rows)
        self.assertGreaterEqual(suggestion["front"], int(rows[0]["bytes"] * 1.25))
        self.assertEqual(suggestion["front"] % 1024, 0)

    def test_config_needs_reasons_and_schema(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "c.json"
            bad = json.loads(json.dumps(CONFIG))
            bad["kinds"][0]["reason"] = ""
            path.write_text(json.dumps(bad))
            with self.assertRaises(ValueError):
                budget.load_config(path)
            bad = json.loads(json.dumps(CONFIG))
            bad["hosts"]["allowed"]["x.example.org"] = ""
            path.write_text(json.dumps(bad))
            with self.assertRaises(ValueError):
                budget.load_config(path)
            path.write_text(json.dumps({**CONFIG, "schema": "other"}))
            with self.assertRaises(ValueError):
                budget.load_config(path)

    def test_repository_config_is_valid_and_classifies_every_kind_of_page(self):
        config = budget.load_config(budget.config_path())
        self.assertEqual(config["kinds"][-1]["match"], ["*"])  # a catch-all, so no page is unbudgeted
        for page, kind in (("watch.html", "studio-watch"), ("iterations/studio-library/original/index.html", "replay-original-library"),
                           ("iterations/spatial-audio/index.html", "replay-plan"), ("iterations.html", "catalog"),
                           ("about.html", "page")):
            self.assertEqual(budget.kind_of(page, config["kinds"])["name"], kind, page)

    def test_iterations_product_limit_cannot_be_relaxed_in_config(self):
        config = budget.load_config(budget.config_path())
        catalog = budget.kind_of("iterations.html", config["kinds"])
        self.assertEqual(catalog["max_bytes"], budget.ITERATIONS_FIRST_LOAD_MAX_BYTES)

        relaxed = json.loads(json.dumps(config))
        budget.kind_of("iterations.html", relaxed["kinds"])["max_bytes"] += 1
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "site-budget.json"
            path.write_text(json.dumps(relaxed), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "150 KiB product limit"):
                budget.load_config(path)

    def test_srcset_counts_only_the_largest_candidate(self):
        site = build({"a.png": b"x" * 100, "b.png": b"x" * 900, "c.png": b"x" * 3000},
                     PAGE + '<img src="a.png" srcset="a.png 1x, b.png 2x, c.png 3x" alt=""><img srcset="a.png 100w, c.png 300w, b.png 200w" alt="">')
        files = budget.first_load(site, "index.html", ("example.test",))
        self.assertIn("c.png", files)
        self.assertNotIn("b.png", files)
        self.assertNotIn("a.png", files)  # the explicit 1x candidate replaces the src fallback

    def test_base_href_moves_the_directory_references_resolve_from(self):
        site = build({"assets/pic.png": b"x" * 700, "assets/app.css": "p{background:url(pic.png)}"},
                     '<!doctype html><base href="assets/"><link rel="stylesheet" href="app.css"><img src="pic.png" alt="">')
        files = budget.first_load(site, "index.html", ("example.test",))
        self.assertEqual(sorted(files), ["assets/app.css", "assets/pic.png", "index.html"])
        site = build({"assets/pic.png": b"x" * 700}, '<base href="https://example.test/assets/"><img src="pic.png" alt="">')
        self.assertIn("assets/pic.png", budget.first_load(site, "index.html", ("example.test",)))
        site = build({"pic.png": b"x" * 700}, '<base href="https://cdn.other.test/"><img src="pic.png" alt=""><img src="/pic.png" alt="">')
        self.assertEqual(list(budget.first_load(site, "index.html", ("example.test",))), ["index.html"])

    def test_command_line_reports_a_table_and_the_status(self):
        config = Path(tempfile.mkdtemp()) / "c.json"
        config.write_text(json.dumps(CONFIG))
        for site, status in ((build(), 0), (build(index=PAGE + '<script src="https://cdn.example.org/a.js"></script>'), 1)):
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                code = budget.main(["--site-dir", str(site), "--config", str(config)])
            self.assertEqual(code, status)
            self.assertIn("index.html", out.getvalue())
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(budget.main(["--site-dir", str(site / "missing"), "--config", str(config)]), 1)


class ReviewRoundTests(unittest.TestCase):
    """Findings from the cross-vendor review of the first-load scan."""

    def weight(self, extra, index=PAGE, config=CONFIG):
        site = build(extra, index)
        return site, budget.check(site, config)

    def test_width_srcset_ignores_the_fallback_src(self):
        page = PAGE + '<img src="big.png" srcset="small.png 100w" sizes="100px" alt="">'
        site, (rows, failures) = self.weight({"big.png": b"x" * 30000, "small.png": b"x" * 10}, page)
        self.assertEqual(failures, [])
        files = budget.first_load(site, "index.html", ("example.test",))
        self.assertIn("small.png", files)
        self.assertNotIn("big.png", files)

    def test_inline_svg_script_request_counts(self):
        svg = '<svg xmlns="http://www.w3.org/2000/svg"><script>fetch("big.json")</script></svg>'
        page = PAGE + '<object data="art.svg"></object>'
        _, (rows, failures) = self.weight({"art.svg": svg, "big.json": b"x" * 30000}, page)
        self.assertTrue(any("exceeds" in f for f in failures), failures)

    def test_worker_started_by_an_embedded_svg_script_counts(self):
        svg = '<svg xmlns="http://www.w3.org/2000/svg"><script>new Worker("worker.js")</script></svg>'
        page = PAGE + '<object data="art.svg"></object>'
        _, (rows, failures) = self.weight({"art.svg": svg, "worker.js": "x" * 30000}, page)
        self.assertTrue(any("exceeds" in f for f in failures), failures)

    def test_svg_in_image_mode_loads_nothing_external(self):
        svg = '<svg xmlns="http://www.w3.org/2000/svg"><image href="big.png"/></svg>'
        extra = {"art.svg": svg, "big.png": b"x" * 30000}
        for markup in ('<img src="art.svg">', '<picture><source srcset="art.svg"><img src="art.svg"></picture>',
                       '<div style="background:url(art.svg)"></div>'):
            files = budget.first_load(build(extra, PAGE + markup), "index.html")
            self.assertIn("art.svg", files)
            self.assertNotIn("big.png", files, markup)

    def test_svg_as_document_still_counts_when_also_used_as_an_image(self):
        svg = '<svg xmlns="http://www.w3.org/2000/svg"><image href="big.png"/></svg>'
        page = PAGE + '<img src="art.svg"><object data="art.svg"></object>'
        files = budget.first_load(build({"art.svg": svg, "big.png": b"x" * 30000}, page), "index.html")
        self.assertIn("big.png", files)

    def test_commented_out_css_declarations_load_nothing(self):
        extra = {"style.css": "/* retired hero: url(big.png) */ p{color:#222}", "big.png": b"x" * 30000}
        self.assertNotIn("big.png", budget.first_load(build(extra), "index.html"))

    def test_autoplay_media_loads_despite_preload_none(self):
        extra = {"clip.mp4": b"x" * 30000}
        for markup in ('<video autoplay muted preload="none" src="clip.mp4"></video>',
                       '<video autoplay muted preload="none"><source src="clip.mp4"></video>'):
            self.assertIn("clip.mp4", budget.first_load(build(extra, PAGE + markup), "index.html"), markup)

    def test_script_loaded_by_an_embedded_svg_resolves_against_the_svg(self):
        svg = '<svg xmlns="http://www.w3.org/2000/svg"><script href="app2.js"/></svg>'
        extra = {"assets/art.svg": svg, "assets/app2.js": "fetch('data.json')", "assets/data.json": b"x" * 30000}
        files = budget.first_load(build(extra, PAGE + '<object data="assets/art.svg"></object>'), "index.html")
        self.assertIn("assets/data.json", files)

    def test_regex_literal_does_not_hide_a_fetch(self):
        script = "const re = /\\/\\//; fetch('big.json');"
        _, (rows, failures) = self.weight({"app.js": script, "big.json": b"x" * 30000})
        self.assertTrue(any("exceeds" in f for f in failures), failures)

    def test_inline_worker_resolves_requests_against_itself(self):
        page = PAGE + "<script>new Worker('assets/worker.js')</script>"
        extra = {"assets/worker.js": "fetch('data.json')", "assets/data.json": b"x" * 30000}
        _, (rows, failures) = self.weight(extra, page)
        self.assertTrue(any("exceeds" in f for f in failures), failures)

    def test_shared_script_counts_both_contexts(self):
        page = PAGE + '<script src="assets/shared.js"></script><script>new Worker("assets/shared.js")</script>'
        extra = {"assets/shared.js": "fetch('data.json')", "assets/data.json": b"x" * 30000}
        _, (rows, failures) = self.weight(extra, page)
        self.assertTrue(any("exceeds" in f for f in failures), failures)

    def test_worker_cache_list_is_skipped_whatever_the_order(self):
        big = ["a.css", "b.css"]
        sw = "const LIST = ['big.png'];"
        for first, second in (("sw.js", "reg.js"), ("reg.js", "sw.js")):
            page = f'<script src="{first}"></script><script src="{second}"></script>'
            site, (rows, failures) = self.weight({"sw.js": sw, "reg.js": "navigator.serviceWorker.register('sw.js')",
                                                  "big.png": b"x" * 30000}, page)
            self.assertNotIn("big.png", budget.first_load(site, "index.html", ("example.test",)), first)

    def test_inline_script_load_from_allowed_host_fails(self):
        page = PAGE + "<script>fetch('https://www.w3.org/data.json')</script>"
        failures = budget.check(build(index=page), CONFIG)[1]
        self.assertTrue(any("loads from host www.w3.org" in f for f in failures), failures)

    def test_static_import_from_allowed_host_fails(self):
        failures = budget.check(build({"app.js": "import 'https://www.w3.org/lib.js'; export * from 'https://www.w3.org/b.js';"}), CONFIG)[1]
        self.assertTrue(any("loads from host www.w3.org" in f for f in failures), failures)

    def test_document_and_worker_runs_of_one_script_both_count(self):
        page = PAGE + '<script src="assets/shared.js"></script><script>new Worker("assets/shared.js")</script>'
        extra = {"assets/shared.js": "fetch('data.json')", "assets/data.json": b"x" * 100, "data.json": b"x" * 30000}
        site = build(extra, page)
        files = budget.first_load(site, "index.html", ("example.test",))
        self.assertIn("data.json", files)  # the document's run
        self.assertIn("assets/data.json", files)  # the worker's run

    def test_picture_counts_one_alternative_not_every_source(self):
        page = PAGE + ('<picture><source media="(min-width:1px)" srcset="a.png"><source media="(max-width:0)" srcset="b.png">'
                       '<img src="c.png" alt=""></picture>')
        extra = {"a.png": b"x" * 9000, "b.png": b"x" * 9000, "c.png": b"x" * 9000}
        site, (rows, failures) = self.weight(extra, page)
        self.assertEqual(failures, [])
        files = budget.first_load(site, "index.html", ("example.test",))
        self.assertEqual(sum(1 for n in files if n.endswith(".png") and n != "bg.png"), 1)

    def test_iframe_srcdoc_resources_count_and_hosts_are_checked(self):
        page = PAGE + '<iframe srcdoc="&lt;img src=&quot;big.png&quot;&gt;"></iframe>'
        _, (rows, failures) = self.weight({"big.png": b"x" * 30000}, page)
        self.assertTrue(any("exceeds" in f for f in failures), failures)
        page = PAGE + '<iframe srcdoc="&lt;img src=&quot;https://www.w3.org/big.png&quot;&gt;"></iframe>'
        failures = budget.check(build(index=page), CONFIG)[1]
        self.assertTrue(any("loads from host www.w3.org" in f for f in failures), failures)

    def test_srcdoc_base_href_applies_to_its_own_references(self):
        page = PAGE + '<iframe srcdoc="&lt;base href=&quot;assets/&quot;&gt;&lt;img src=&quot;big.png&quot;&gt;"></iframe>'
        site, (rows, failures) = self.weight({"assets/big.png": b"x" * 30000}, page)
        self.assertTrue(any("exceeds" in f for f in failures), failures)

    def test_iframe_src_is_ignored_when_srcdoc_is_present(self):
        page = PAGE + '<iframe srcdoc="" src="fallback.html"></iframe>'
        files = budget.first_load(build({"fallback.html": "x" * 30000}, page), "index.html", ("example.test",))
        self.assertNotIn("fallback.html", files)

    def test_media_source_alternatives_count_as_one_download(self):
        page = PAGE + '<audio preload="auto"><source src="a.mp3"><source src="a.ogg"></audio>'
        extra = {"a.mp3": b"x" * 9000, "a.ogg": b"y" * 9000}
        files = budget.first_load(build(extra, page), "index.html", ("example.test",))
        self.assertEqual(sum(1 for n in files if n in ("a.mp3", "a.ogg")), 1)
        foreign = PAGE + '<audio preload="auto"><source src="a.mp3"><source src="https://www.w3.org/a.ogg"></audio>'
        failures = budget.check(build(extra, foreign), CONFIG)[1]
        self.assertTrue(any("loads from host www.w3.org" in f for f in failures), failures)

    def test_every_srcset_candidate_is_checked_for_foreign_hosts(self):
        page = PAGE + '<img srcset="https://www.w3.org/image.png 1x, bg.png 2x" alt="">'
        failures = budget.check(build(index=page), CONFIG)[1]
        self.assertTrue(any("loads from host www.w3.org" in f for f in failures), failures)

    def test_import_meta_url_resolves_against_the_module_not_the_document(self):
        site = build({"assets/app.js": "fetch(new URL('data.json', import.meta.url));", "data.json": "{}",
                      "assets/data.json": "x" * 100000},
                     index='<!doctype html><script type="module" src="assets/app.js"></script>')
        self.assertGreater(budget.first_load(site, "index.html", ("example.test",)).get("assets/data.json", 0), 99999)

    def test_font_source_alternatives_count_as_one_download(self):
        css = "@font-face{font-family:a;src:url(a.woff2) format('woff2'),url(b.woff) format('woff');}"
        site = build({"style.css": css, "a.woff2": b"x" * 9000, "b.woff": b"y" * 9000, "app.js": ""})
        files = budget.first_load(site, "index.html", ("example.test",))
        self.assertEqual(sum(1 for name in files if name in ("a.woff2", "b.woff")), 1)


    def test_an_explicit_1x_srcset_candidate_replaces_the_src_fallback(self):
        page = PAGE + '<img src="fallback.png" srcset="selected.png 1x">'
        _, (rows, failures) = self.weight({"fallback.png": b"x" * 30000, "selected.png": b"y" * 100}, page)
        self.assertFalse(any("exceeds" in f for f in failures), failures)

    def test_a_loading_reference_under_a_foreign_base_is_checked(self):
        page = '<!doctype html><base href="https://www.w3.org/"><img src="big.png">'
        failures = budget.check(build({"big.png": b"x" * 10}, index=page), CONFIG)[1]
        self.assertTrue(any("www.w3.org" in f for f in failures), failures)

    def _closure(self, extra, index):
        site = build(extra, index)
        return site, budget.first_load(site, "index.html", ("example.test",))

    def test_uppercase_css_url_is_still_counted(self):
        _, files = self._closure({"big.png": b"x" * 100000}, PAGE + "<style>body{background-image:URL(big.png)}</style>")
        self.assertIn("big.png", files)
        page = PAGE + "<style>body{background:URL(https://www.w3.org/big.png)}</style>"
        self.assertTrue(any("www.w3.org" in f for f in budget.check(build(index=page), CONFIG)[1]))

    def test_data_block_script_src_is_not_a_load(self):
        page = '<!doctype html><script type="application/json" src="payload.json"></script>'
        _, files = self._closure({"payload.json": "x" * 100000}, page)
        self.assertNotIn("payload.json", files)
        page = '<!doctype html><script type="application/json" src="https://www.w3.org/p.json"></script>'
        self.assertEqual(budget.check(build(index=page), CONFIG)[1], [])

    def test_nested_media_source_is_ignored_when_the_parent_has_src(self):
        page = '<!doctype html><audio src="a.mp3" preload="auto"><source src="b.ogg"></audio>'
        _, files = self._closure({"a.mp3": "x" * 10, "b.ogg": "y" * 100000}, page)
        self.assertNotIn("b.ogg", files)

    def test_own_host_url_without_a_path_is_the_site_root(self):
        site = build({"deep/page.html": '<!doctype html><iframe src="https://example.test"></iframe>'}, PAGE)
        files = budget.first_load(site, "deep/page.html", ("example.test",))
        self.assertIn("index.html", files)
        self.assertIn("style.css", files)

    def test_worker_built_from_import_meta_url_resolves_requests_against_the_worker(self):
        extra = {"assets/app.js": "new Worker(new URL('./worker.js', import.meta.url), {type: 'module'});",
                 "assets/worker.js": "fetch('data.json');", "data.json": "{}", "assets/data.json": "x" * 100000}
        _, files = self._closure(extra, '<!doctype html><script type="module" src="assets/app.js"></script>')
        self.assertIn("assets/data.json", files)
        self.assertNotIn("data.json", files)

    def test_svg_used_only_as_an_image_is_not_a_loading_host_failure(self):
        art = '<svg xmlns="http://www.w3.org/2000/svg"><image href="https://www.w3.org/big.png"/></svg>'
        site = build({"art.svg": art}, '<!doctype html><img src="art.svg" alt="">')
        self.assertEqual(budget.loading_references(site, CONFIG), [])
        site = build({"art.svg": art}, '<!doctype html><object data="art.svg"></object>')
        self.assertTrue(budget.loading_references(site, CONFIG))

    def test_inline_svg_image_reference_is_an_image(self):
        page = '<!doctype html><svg><image href="art.svg"/></svg>'
        extra = {"art.svg": '<svg><image href="deep.png"/></svg>', "deep.png": b"x" * 100000}
        _, files = self._closure(extra, page)
        self.assertNotIn("deep.png", files)


if __name__ == "__main__":
    unittest.main()
