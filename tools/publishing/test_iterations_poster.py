"""The printable iterations poster and its Chromium print rendering."""
from __future__ import annotations

from html.parser import HTMLParser
import importlib.util
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

from simvltanea.browser import ENGINEERED_ITERATIONS
from simvltanea.browser.browser_iterations import catalog_counts
from tools.publishing.about_page import public_pages
from tools.publishing.iterations_poster import POSTER_PATH, STYLE, render_poster
from tools.publishing.process_timeline import load_timeline


class PosterParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.versions, self.scripts, self.links = [], 0, []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "li" and attrs.get("data-version"):
            self.versions.append(attrs["data-version"])
        if tag == "script":
            self.scripts += 1
        if tag == "a":
            self.links.append(attrs.get("href"))


class IterationsPosterTests(unittest.TestCase):
    def test_every_playable_version_is_in_canonical_date_order(self):
        parser = PosterParser()
        parser.feed(render_poster().decode())
        playable = [item for item in ENGINEERED_ITERATIONS if item.get("url")]
        self.assertEqual(parser.versions, [item["slug"] for item in playable])
        self.assertEqual([item["committed_at"] for item in playable],
                         sorted(item["committed_at"] for item in playable))
        text = render_poster().decode()
        for item in playable:
            self.assertEqual(text.count(f'data-version="{item["slug"]}"'), 1)
            self.assertIn(item["title"], text)
            self.assertIn(f'iterations.html#v-{item["slug"]}', text)

    def test_poster_describes_itself_for_link_previews(self):
        html = render_poster().decode()
        self.assertIn('<meta name="description"', html)
        self.assertIn("printable one-page poster", html)
        self.assertNotIn(ENGINEERED_ITERATIONS[0]["description"][:60], html.split("<main>")[0])

    def test_counts_sources_links_and_print_contract(self):
        html = render_poster().decode()
        parser = PosterParser()
        parser.feed(html)
        playable, editions, milestones = catalog_counts(ENGINEERED_ITERATIONS)
        self.assertIn(f"{playable} playable versions · {editions} editions · {milestones} repository milestones", html)
        self.assertIn(f"{len(load_timeline())} process milestones", html)
        self.assertEqual(parser.scripts, 0)
        self.assertIn("break-inside:avoid", STYLE)
        self.assertIn("page-break-inside:avoid", STYLE)
        self.assertIn("color:#000", STYLE)
        self.assertIn("background:#fff", STYLE)
        self.assertEqual(public_pages()[POSTER_PATH], render_poster())


def _has_print_tools() -> bool:
    if importlib.util.find_spec("playwright") is None or not shutil.which("pdftotext"):
        return False
    from playwright.sync_api import sync_playwright
    with sync_playwright() as playwright:
        return Path(playwright.chromium.executable_path).is_file()


HAS_PRINT_TOOLS = _has_print_tools()


@unittest.skipUnless(HAS_PRINT_TOOLS, "Playwright and pdftotext prerequisites")
class IterationsPosterChromiumTests(unittest.TestCase):
    def test_pdfs_fit_large_sheets_and_never_split_an_entry(self):
        from playwright.sync_api import sync_playwright
        from simvltanea.browser.silent_browser import silent_launch

        with tempfile.TemporaryDirectory(prefix="iterations-poster-") as temp:
            root = Path(temp)
            page_file = root / "index.html"
            page_file.write_bytes(render_poster())
            with sync_playwright() as playwright:
                browser = silent_launch(playwright.chromium, headless=True)
                page = browser.new_page()
                page.goto(page_file.as_uri(), wait_until="load")
                page.emulate_media(media="print")
                for paper in ("A3", "Tabloid", "A4", "Letter"):
                    pdf = root / f"poster-{paper}.pdf"
                    page.pdf(path=str(pdf), format=paper, print_background=True, prefer_css_page_size=False)
                    self._assert_complete_uncut_pdf(pdf, one_page=paper in ("A3", "Tabloid"))
                browser.close()

    def _assert_complete_uncut_pdf(self, pdf: Path, *, one_page: bool):
        self.assertGreater(pdf.stat().st_size, 1000)
        extracted = subprocess.run(["pdftotext", str(pdf), "-"], check=True,
                                   stdout=subprocess.PIPE, text=True).stdout
        pages = ["".join(page.split()) for page in extracted.split("\f")]   # drop all whitespace: wrapped titles and links rejoin
        if pages and not pages[-1].strip():
            pages.pop()
        if one_page:
            self.assertEqual(len(pages), 1, f"{pdf.name} must fit one sheet")
        playable = [item for item in ENGINEERED_ITERATIONS if item.get("url")]
        for item in playable:
            title = "".join(item["title"].split())   # a long title may wrap on narrow paper
            title_pages = [i for i, text in enumerate(pages) if title in text]
            link_pages = [i for i, text in enumerate(pages) if f'iterations.html#v-{item["slug"]}' in text]
            self.assertEqual(title_pages, link_pages, f'{item["slug"]} was cut across PDF pages')
            self.assertEqual(len(title_pages), 1, f'{item["slug"]} missing or duplicated in PDF')


if __name__ == "__main__":
    unittest.main()
