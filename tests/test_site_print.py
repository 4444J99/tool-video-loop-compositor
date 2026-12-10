"""Rendered and static print-style checks for the public chronology pages."""
from __future__ import annotations

import functools
import http.server
import shutil
import tempfile
import threading
import time
import unittest
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from simvltanea.browser import ENGINEERED_ITERATIONS, stage_studio, version_page_files
from simvltanea.browser.browser_executable import browser_executable
from simvltanea.browser.browser_shell import (STYLE, VERSION_CONTROLS, VERSION_STILL_ALT,
                                               VERSION_STYLE)
from simvltanea.browser.silent_browser import silent_launch


class PrintStylesStaticTest(unittest.TestCase):
    def test_shared_page_styles_define_print_rules(self):
        for css in (STYLE, VERSION_STYLE):
            self.assertIn("@media print", css)
            self.assertIn("page-break-inside:avoid", css)
        # Shared (Process/Iterations) block must keep timeline entries whole and print external URLs.
        shared_print = STYLE[STYLE.index("@media print"):]
        self.assertIn(".iteration,.timeline li{page-break-inside:avoid}", shared_print)
        apex = 'a[href^=http]:not([href*="://loop-compositor-studio.pages.dev"])::after'
        self.assertIn(apex, shared_print)
        self.assertNotIn('a[href^=http]::after', shared_print)  # no unqualified external-link rule
        self.assertNotIn('[href*="studio.pages"]', shared_print)
        self.assertIn('content:" (" attr(href) ")"', shared_print)
        self.assertIn(".print-permalink", VERSION_STYLE)
        # Pale screen text colours must be overridden for print (white paper), and iteration cards print their permalink.
        self.assertIn("attr(data-permalink)", shared_print)
        self.assertIn(apex + ',.permanent-link::after{content:" (" attr(href) ")"}', shared_print)
        self.assertIn('.iteration-open[href*="://"]{display:block!important}', shared_print)
        self.assertIn("html,body,body *{color:#000!important;background:#fff!important}", shared_print)
        version_print = VERSION_STYLE[VERSION_STYLE.index("@media print"):]
        self.assertIn(".change h2,.iteration-help h2", version_print)
        # The pale "Capabilities: none claimed" line must print black.
        self.assertIn(".capability-none,main a{color:#000}", version_print)
        self.assertIn("main .playback-notice h2,main .playback-notice p{color:#000}", version_print)
        self.assertIn(".version-still{max-width:100%;height:auto}", VERSION_STYLE)
        # #637: the avoid rule names the card and the timeline entry, and external links print their URL.
        self.assertRegex(shared_print, r"\.iteration[^{]*\{[^}]*page-break-inside:avoid")
        self.assertRegex(shared_print, r"\.timeline li\{[^}]*page-break-inside:avoid")
        self.assertRegex(shared_print, r"a\[href\^=http\][^{]*::after")
        self.assertIn('.open-version[href*="://"]{display:block!important}', version_print)


class VersionPageScreenWeightTest(unittest.TestCase):
    def test_still_image_loads_only_for_print_and_screen_keeps_the_text_link(self):
        pages = version_page_files()
        slug = next(item["slug"] for item in ENGINEERED_ITERATIONS if item["slug"] in VERSION_STILL_ALT)
        page = pages[f"{slug}/index.html"].decode() if f"{slug}/index.html" in pages else next(
            body.decode() for name, body in pages.items() if f"/{slug}/" in name or name.startswith(slug))
        self.assertIn('<p class="still-link"><a href="../../visual-proof/versions/', page)
        self.assertRegex(
            page,
            r'<img class="version-still" src="[^"]+" width="480" height="270" loading="lazy" alt="[^"]*" hidden>')
        self.assertNotRegex(page, r'<img class="version-still"[^>]* data-src=')
        self.assertLess(len(page.encode()), 32768)


class RenderedPrintTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.site = Path(cls.temp.name)
        stage_studio(cls.site)
        shutil.copytree(Path(__file__).resolve().parents[1] / "evidence" / "visual-proof" / "versions",
                        cls.site / "visual-proof" / "versions")
        for relative, content in version_page_files().items():
            target = cls.site / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(content)
        handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=cls.site)
        cls.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        from playwright.sync_api import sync_playwright
        executable = browser_executable()
        cls.playwright = sync_playwright().start()
        cls.browser = silent_launch(cls.playwright.chromium, executable_path=executable, headless=True)
        cls.origin = f"http://127.0.0.1:{cls.server.server_port}"

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.playwright.stop()
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join()
        cls.temp.cleanup()

    def printed(self, path, checks):
        page = self.browser.new_page()
        self.addCleanup(page.close)
        page.goto(self.origin + path)
        page.evaluate("dispatchEvent(new Event('beforeprint'))")
        page.emulate_media(media="print")
        for selector, visible in checks.items():
            locator = page.locator(selector).first
            self.assertGreater(locator.count(), 0, selector)
            self.assertEqual(locator.is_visible(), visible, selector)
        return page

    @staticmethod
    def decoded(page, selector, *, first=False):
        """Bounded wait until the matched image, or every match, has decoded pixels.

        Does not scroll. Scrolling would let the catalog observer load the screen copies and hide a print path
        that never set ``src``. Page CSP forbids ``wait_for_function``. ``first`` waits on only the first match,
        because print media does not fetch every lazy image the way a real print does.
        """
        if first:
            expression = ("(()=>{const i=document.querySelector('" + selector +
                          "');return !!(i&&i.complete&&i.naturalWidth>0);})()")
        else:
            expression = ("[...document.querySelectorAll('" + selector +
                          "')].every(i=>i.complete&&i.naturalWidth>0)")
        for _ in range(50):
            if page.evaluate(expression):
                return True
            time.sleep(0.2)
        return False

    def first_print_pdf(self, path):
        """The first print, with no media emulation beforehand. Returns ``(page, pdf_bytes)``."""
        page = self.browser.new_page()
        self.addCleanup(page.close)
        page.goto(self.origin + path, wait_until="load")
        pdf = page.pdf(print_background=True)
        self.assertIn(b"/Subtype /Image", pdf)
        self.assertGreater(len(pdf), 5000)
        return page, pdf

    def test_version_page_prints_the_record_not_replay_controls(self):
        record = next(item for item in ENGINEERED_ITERATIONS
                      if item.get("url") and "://" not in item["url"] and item["slug"] in VERSION_STILL_ALT
                      and VERSION_CONTROLS.get(item["slug"], {}).get("controls"))
        page = self.printed(f'/versions/{record["slug"]}/', {
            "body > header": False, ".open-version": False, ".copy-caption": False,
            "h1": True, "time": True, ".description": True, ".version-still": True,
            ".iteration-help li": True, ".print-permalink": True,
        })
        for selector in (".change h2", ".iteration-help h2", ".availability strong",
                         ".playback-notice h2", ".playback-notice p"):
            if page.locator(selector).count():
                self.assertEqual(page.evaluate(f"getComputedStyle(document.querySelector({selector!r})).color"),
                                 "rgb(0, 0, 0)", selector)
        self.assertTrue(self.decoded(page, ".version-still"), ".version-still did not decode")
        self.assertGreater(page.evaluate("document.querySelector('.version-still').naturalWidth"), 0)

    def test_first_print_pdf_contains_the_version_still(self):
        record = next(item for item in ENGINEERED_ITERATIONS
                      if item.get("url") and item["slug"] in VERSION_STILL_ALT)
        requested = []
        page = self.browser.new_page()
        self.addCleanup(page.close)
        page.on("request", lambda request: requested.append(request.url))
        page.goto(f'{self.origin}/versions/{record["slug"]}/', wait_until="load")
        self.assertFalse([url for url in requested if url.endswith(".png")],
                         "the hidden still must not load with the screen page")
        pdf = page.pdf(print_background=True)
        self.assertIn(b"/Subtype /Image", pdf)
        self.assertGreater(page.evaluate("document.querySelector('.version-still').naturalWidth"), 0)

    def test_process_page_prints_timeline_without_navigation_or_copy_buttons(self):
        page = self.printed("/process.html", {
            "body > header": False, ".process-graphic": False, ".process-event": True,
            ".process-event time": True, ".process-event h2": True,
            ".process-event .permanent-link": True, ".process-copy-link": False,
        })
        self.assertEqual(page.evaluate(
            "getComputedStyle(document.querySelector('.process-event .permanent-link'),'::after').content"),
            page.evaluate("'\"' + ' (' + document.querySelector('.process-event .permanent-link').href + ')' + '\"'"))
        for selector in (".process-event time", ".process-event a", "p"):
            self.assertEqual(page.evaluate(f"getComputedStyle(document.querySelector({selector!r})).color"),
                             "rgb(0, 0, 0)", selector)

    def test_iterations_page_prints_cards_and_stills_without_screen_controls(self):
        page = self.printed("/iterations.html", {
            "body > header": False, ".catalog-filters": False, ".iteration": True,
            ".iteration h2": True, ".iteration time": True, ".iteration-still": True,
            ".iteration .copy-link": True, ".iteration .copy-status": False,
        })
        # The card's permalink is the only copy of it in the markup (data-permalink); print must show it as text.
        self.assertRegex(page.evaluate(
            "getComputedStyle(document.querySelector('.iteration .copy-link'),'::after').content"),
            r"iterations\.html#")
        self.assertEqual(page.evaluate("getComputedStyle(document.querySelector('.iteration p')).color"),
                         "rgb(0, 0, 0)")
        # Visibility is not enough: a sized image with no pixels still looks present. The first card's still
        # has to have decoded, and beforeprint has to drop data-src so the observer cannot set it again.
        self.assertEqual(page.evaluate("document.querySelectorAll('[data-src]').length"), 0)
        self.assertTrue(self.decoded(page, ".iteration-still", first=True), ".iteration-still did not decode")
        self.assertGreater(page.evaluate("document.querySelector('.iteration-still').naturalWidth"), 0)

    def test_first_print_pdf_contains_a_catalog_still(self):
        page, _pdf = self.first_print_pdf("/iterations.html")
        self.assertTrue(self.decoded(page, "img.iteration-still, img.edition-diagram"),
                        "a catalog image did not decode for the PDF")
        self.assertGreater(page.evaluate("document.querySelector('.iteration-still').naturalWidth"), 0)
        self.assertEqual(page.evaluate("document.querySelectorAll('[data-src]').length"), 0)

    def test_print_shows_preserved_deployment_urls_without_scrolling_for_images(self):
        page = self.browser.new_page()
        self.addCleanup(page.close)
        page.goto(self.origin + "/iterations.html")
        page.evaluate("dispatchEvent(new Event('beforeprint'))")
        page.emulate_media(media="print")
        prepared = page.evaluate("""() => {
          const images = [...document.querySelectorAll('.iteration-still,.edition-diagram')];
          const offscreen = images.filter(image => image.getBoundingClientRect().top > innerHeight);
          const link = document.querySelector('.iteration-open[href^="https://"]');
          const relative = document.querySelector('.iteration-open:not([href*="://"])');
          return {
            offscreen: offscreen.length,
            eager: offscreen.every(image => image.loading === 'eager' && image.getAttribute('src')),
            milestones: document.getElementById('milestones').open,
            display: getComputedStyle(link).display,
            after: getComputedStyle(link, '::after').content,
            href: link.href,
            relativeDisplay: relative ? getComputedStyle(relative).display : null,
          };
        }""")
        self.assertGreater(prepared["offscreen"], 0)
        self.assertTrue(prepared["eager"])
        self.assertTrue(prepared["milestones"])
        self.assertNotEqual(prepared["display"], "none")
        self.assertIn(prepared["href"], prepared["after"])
        self.assertEqual(prepared["relativeDisplay"], "none")
        page.evaluate("dispatchEvent(new Event('afterprint'))")
        self.assertFalse(page.evaluate("document.getElementById('milestones').open"))

    def test_preserved_deployment_version_page_prints_its_url(self):
        record = next(item for item in ENGINEERED_ITERATIONS if "://" in item.get("url", ""))
        page = self.printed(f'/versions/{record["slug"]}/', {"h1": True, ".open-version": True})
        content = page.evaluate("getComputedStyle(document.querySelector('.open-version'),'::after').content")
        display = page.evaluate("getComputedStyle(document.querySelector('.open-version')).display")
        self.assertNotEqual(display, "none")
        self.assertIn(record["url"], content)
