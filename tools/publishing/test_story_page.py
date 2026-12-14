"""Checks for the generated, evidence-linked first-visitor Story page."""
from html.parser import HTMLParser
from pathlib import Path
import re
import unittest

from simvltanea.browser import ENGINEERED_ITERATIONS
from simvltanea.browser.browser_shell import ITERATIONS_HTML, PROCESS_HTML, PROCESS_TIMELINE
from tools.paths import REPO_ROOT
from tools.publishing.about_page import CAPTURES, STORY_SOURCE, public_pages, render_page


ORIGIN = "https://loop-compositor-studio.pages.dev"


class StoryParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.ids = set()
        self.links = []
        self.images = []
        self.paragraphs = []
        self._paragraph = None

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if attrs.get("id"):
            self.ids.add(attrs["id"])
        if tag == "a" and attrs.get("href"):
            self.links.append(attrs["href"])
        if tag == "img":
            self.images.append((attrs.get("src"), attrs.get("alt")))
        if tag == "p":
            self._paragraph = {"text": [], "links": []}
        if tag == "a" and self._paragraph is not None and attrs.get("href"):
            self._paragraph["links"].append(attrs["href"])

    def handle_data(self, data):
        if self._paragraph is not None:
            self._paragraph["text"].append(data)

    def handle_endtag(self, tag):
        if tag == "p" and self._paragraph is not None:
            self.paragraphs.append(self._paragraph)
            self._paragraph = None


class StoryPageTests(unittest.TestCase):
    def setUp(self):
        self.html = public_pages()["story/index.html"].decode()
        self.parsed = StoryParser()
        self.parsed.feed(self.html)

    def test_story_is_generated_from_the_documented_wording(self):
        self.assertEqual(public_pages()["story/index.html"], render_page(STORY_SOURCE, "story"))
        source = STORY_SOURCE.read_text(encoding="utf-8")
        words = re.findall(r"\b[\w’'-]+\b", re.sub(r"\([^)]*\)", "", source))
        self.assertGreaterEqual(len(words), 600)
        self.assertLessEqual(len(words), 900)
        self.assertIsNone(re.search(r"\b(?:I|me|my|mine|we|us|our|ours)\b", source, re.IGNORECASE))

    def test_every_claim_paragraph_cites_canonical_process_or_catalog_data(self):
        process = {entry["slug"] for entry in PROCESS_TIMELINE}
        catalog_anchors = {"versions"} | {f'v-{item["slug"]}' for item in ENGINEERED_ITERATIONS}
        catalog_urls = {"/" + item["url"] for item in ENGINEERED_ITERATIONS
                        if item.get("url", "").startswith("iterations/")}
        for paragraph in self.parsed.paragraphs:
            text = "".join(paragraph["text"]).strip()
            if text == "Open the Studio":
                continue
            citations = []
            for raw in paragraph["links"]:
                href = raw.removeprefix(ORIGIN)
                if href.startswith("/process.html#"):
                    self.assertIn(href.split("#", 1)[1], process)
                    citations.append(href)
                elif href.startswith("/iterations.html#"):
                    self.assertIn(href.split("#", 1)[1], catalog_anchors)
                    citations.append(href)
                elif href in catalog_urls:
                    citations.append(href)
            self.assertTrue(citations, f"uncited paragraph: {text}")

    def test_claims_cite_the_entries_that_support_them(self):
        needs = {"cropped slices": ("v-seamed-slices",), "spatial sound": ("v-spatial-audio",),
                 "source viewports": ("v-viewport-composition",),
                 "Filters then made": ("v-presence-filters", "v-adjustable-filters")}
        for phrase, anchors in needs.items():
            paragraph = next(p for p in self.parsed.paragraphs if phrase in "".join(p["text"]))
            for anchor in anchors:
                self.assertIn(f"/iterations.html#{anchor}", [l.removeprefix(ORIGIN) for l in paragraph["links"]], phrase)

    def test_story_prose_is_not_inside_the_image_gallery(self):
        from html.parser import HTMLParser
        class Gallery(HTMLParser):
            depth = 0
            bad = []
            def handle_starttag(self, tag, attrs):
                if self.depth:
                    self.depth += 1
                    if tag != "img":
                        self.bad.append(tag)
                    if tag == "img":
                        self.depth -= 1
                elif tag == "div" and dict(attrs).get("class") == "captures":
                    self.depth = 1
            def handle_endtag(self, tag):
                if self.depth and tag != "img":
                    self.depth -= 1
        gallery = Gallery()
        gallery.feed(self.html)
        self.assertEqual(gallery.bad, [])
        about = public_pages()["about/index.html"].decode()
        self.assertEqual(about.count('<div class="captures">'), 1)
        self.assertEqual(about.count('<img src="captures/'), 3)

    def test_every_cited_anchor_and_section_share_anchor_exists(self):
        targets = StoryParser()
        targets.feed(PROCESS_HTML + ITERATIONS_HTML)
        for href in self.parsed.links:
            local = href.removeprefix(ORIGIN)
            if local.startswith(("/process.html#", "/iterations.html#")):
                self.assertIn(local.split("#", 1)[1], targets.ids)
        headings = re.findall(r'<h2 id="([^"]+)">', self.html)
        self.assertGreaterEqual(len(headings), 4)
        for anchor in headings:
            self.assertIn(f'href="#{anchor}"', self.html)

    def test_launch_pictures_and_start_here_links_are_present(self):
        self.assertEqual({f"captures/{name}" for name in CAPTURES}, {src for src, _ in self.parsed.images})
        self.assertTrue(all(alt for _, alt in self.parsed.images))
        links = set(self.parsed.links)
        self.assertIn("/#watch", links)
        local_replays = [item for item in ENGINEERED_ITERATIONS
                         if item.get("url", "").startswith("iterations/")]
        self.assertIn("/" + local_replays[0]["url"], links)
        self.assertIn("/" + local_replays[-1]["url"], links)

    def test_about_process_and_iterations_link_to_story(self):
        self.assertIn('href="/story/"', public_pages()["about/index.html"].decode())
        self.assertIn('href="/story/"', PROCESS_HTML)
        self.assertIn('href="/story/"', ITERATIONS_HTML)

    def test_only_reviewed_capture_bytes_are_published(self):
        frames = REPO_ROOT / "evidence" / "visual-proof" / "frames"
        pages = public_pages()
        for name in CAPTURES:
            self.assertEqual((frames / name).read_bytes(), pages[f"story/captures/{name}"])


if __name__ == "__main__":
    unittest.main()
