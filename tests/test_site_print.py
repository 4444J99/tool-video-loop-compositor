"""Rendered and static print-style checks for the public chronology pages."""
from __future__ import annotations

import functools
import http.server
import shutil
import tempfile
import threading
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
        self.assertIn(".permanent-link::after", STYLE)
        # Shared (Process/Iterations) block must keep timeline entries whole and print external URLs.
        shared_print = STYLE[STYLE.index("@media print"):]
        self.assertIn(".iteration,.timeline li{page-break-inside:avoid}", shared_print)
        self.assertIn('a[href^="http"]:not([href*="compositor-studio.pages"])::after', shared_print)
        self.assertIn('content:" (" attr(href) ")"', shared_print)
        self.assertIn(".print-permalink", VERSION_STYLE)


class VersionPageScreenWeightTest(unittest.TestCase):
    def test_still_image_loads_only_for_print_and_screen_keeps_the_text_link(self):
        pages = version_page_files()
        slug = next(item["slug"] for item in ENGINEERED_ITERATIONS if item["slug"] in VERSION_STILL_ALT)
        page = pages[f"{slug}/index.html"].decode() if f"{slug}/index.html" in pages else next(
            body.decode() for name, body in pages.items() if f"/{slug}/" in name or name.startswith(slug))
        self.assertIn('<p class="still-link"><a href="../../visual-proof/versions/', page)
        self.assertRegex(page, r'<img class="version-still" data-src="[^"]+"[^>]* hidden>')
        self.assertNotRegex(page, r'<img class="version-still"[^>]* src=')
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
        cls.playwright = sync_playwright().start()
        cls.browser = silent_launch(cls.playwright.chromium, executable_path=browser_executable(), headless=True)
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

    def test_version_page_prints_the_record_not_replay_controls(self):
        record = next(item for item in ENGINEERED_ITERATIONS
                      if item.get("url") and item["slug"] in VERSION_STILL_ALT
                      and VERSION_CONTROLS.get(item["slug"], {}).get("controls"))
        self.printed(f'/versions/{record["slug"]}/', {
            "body > header": False, ".open-version": False, ".copy-caption": False,
            "h1": True, "time": True, ".description": True, ".version-still": True,
            ".iteration-help li": True, ".print-permalink": True,
        })

    def test_process_page_prints_timeline_without_navigation_or_copy_buttons(self):
        self.printed("/process.html", {
            "body > header": False, ".process-graphic": False, ".process-event": True,
            ".process-event time": True, ".process-event h2": True,
            ".process-event .permanent-link": True, ".process-copy-link": False,
        })

    def test_iterations_page_prints_cards_and_stills_without_screen_controls(self):
        self.printed("/iterations.html", {
            "body > header": False, ".catalog-filters": False, ".iteration": True,
            ".iteration h2": True, ".iteration time": True, ".iteration-still": True,
            ".iteration .copy-link": False,
        })
