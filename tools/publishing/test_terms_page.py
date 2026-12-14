"""Checks for the Key terms page and the term links on version pages and catalog cards."""
from html.parser import HTMLParser
import re
import unittest

from simvltanea.browser import (
    ENGINEERED_ITERATIONS, TERMS, earliest_record, link_terms, record_text, terms_used, version_page_files)
from simvltanea.browser.browser_shell import ITERATIONS_HTML
from tools.paths import REPO_ROOT
from tools.publishing.about_page import public_pages
from tools.publishing.terms_page import (
    TERMS_JSON, TERMS_PATH, TERMS_SOURCE, parse_terms, render_terms, terms_json, version_href)

# Words the version descriptions use that a first-time visitor may not know. Each must be defined in docs/TERMS.md
# (as one of a term's Words) or be allowed here with the reason it needs no definition.
JARGON = ["loop", "clock", "panel", "slice", "crop", "seam", "feathered", "strip", "authored", "studio", "lab", "preload", "edition", "library", "manifest", "replay", "viewport", "presence", "filter", "viewports", "deterministic", "compositor", "orientation", "deck", "decks", "queue", "queues", "timeline", "prominence", "repository", "tag", "revision", "worker", "adapter", "archive", "package", "pipeline", "successor", "spatial"]
ALLOWED = {
    "filter": "ordinary English: a control that changes how the picture or sound looks or sounds",
    "orientation": "ordinary English: portrait or landscape, which the descriptions say in the same sentence",
    "deck": "ordinary English in these descriptions: a playing video slot",
    "decks": "ordinary English in these descriptions: playing video slots",
    "queue": "ordinary English: a waiting line of clips",
    "queues": "ordinary English: waiting lines of clips",
    "timeline": "ordinary English: a row of events in time order",
    "prominence": "ordinary English: how noticeable a clip is",
    "spatial": "ordinary English: placed across space, which the descriptions explain with speakers or panels",
    "deterministic": "appears only in the same sentence as 'partial-frame crops', which says what is fixed",
    "compositor": "appears only in the project's own name",
    "repository": "ordinary developer English; appears only in records that are not playable versions",
    "tag": "labelled 'Git tag' on its own cards; those cards are records, not versions to play",
    "revision": "appears only in records that are not playable versions",
    "worker": "appears only in records that are not playable versions",
    "adapter": "appears only in records that are not playable versions",
    "archive": "ordinary English",
    "package": "ordinary English for an installable software package; appears only in records that are not playable versions",
    "pipeline": "appears only in records that are not playable versions",
    "successor": "ordinary English: the next video",
}
ALLOWLIST = {"jargon": JARGON, "allowed": ALLOWED}


class Collector(HTMLParser):
    def __init__(self):
        super().__init__()
        self.ids, self.links, self.term_links = set(), [], []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if attrs.get("id"):
            self.ids.add(attrs["id"])
        if tag == "a" and attrs.get("href"):
            self.links.append(attrs["href"])
            if attrs.get("class") == "term":
                self.term_links.append(attrs["href"])


def collect(html: str) -> Collector:
    parser = Collector()
    parser.feed(html)
    return parser


class TermsPageTests(unittest.TestCase):
    def test_packaged_terms_are_generated_from_the_documented_wording(self):
        self.assertEqual(TERMS_JSON.read_text(encoding="utf-8"), terms_json())
        self.assertEqual(public_pages()[TERMS_PATH], render_terms())
        _, _, terms = parse_terms(TERMS_SOURCE.read_text(encoding="utf-8"))
        self.assertEqual(list(TERMS), terms)
        self.assertTrue(12 <= len(terms) <= 20, len(terms))

    def test_each_term_is_defined_once_in_one_or_two_plain_sentences(self):
        names = [term["term"].lower() for term in TERMS]
        slugs = [term["slug"] for term in TERMS]
        words = [word.lower() for term in TERMS for word in term["words"]]
        self.assertEqual(len(set(names)), len(names))
        self.assertEqual(len(set(slugs)), len(slugs))
        self.assertEqual(len(set(words)), len(words), "a word is listed under two terms")
        for term in TERMS:
            sentences = re.findall(r"[^.!?]+[.!?]", term["definition"])
            self.assertTrue(1 <= len(sentences) <= 2, term["term"])
            self.assertEqual("".join(sentences).strip(), term["definition"])

    def test_every_anchor_and_every_earliest_version_link_resolves(self):
        page = collect(render_terms().decode())
        versions = {f"/versions/{item['slug']}/" for item in ENGINEERED_ITERATIONS if item.get("url")}
        cards = {f"/iterations.html#v-{item['slug']}" for item in ENGINEERED_ITERATIONS}
        for term in TERMS:
            self.assertIn(term["slug"], page.ids)
            self.assertIn("#" + term["slug"], page.links, "share anchor")
            record = earliest_record(term, ENGINEERED_ITERATIONS)
            self.assertIsNotNone(record, term["term"])
            self.assertIn(version_href(record), versions | cards)
            self.assertIn(version_href(record), page.links)

    def test_earliest_version_is_computed_from_the_catalog_not_listed(self):
        loop = next(term for term in TERMS if term["slug"] == "loop")
        records = [dict(item) for item in ENGINEERED_ITERATIONS]
        self.assertEqual(earliest_record(loop, records)["slug"], "authored-loops")
        playable = [item for item in records if item.get("url")]
        self.assertEqual(earliest_record(loop, list(reversed(playable)))["date"], "2026-09-10")
        later = [item for item in playable if item["date"] > "2026-09-10"]
        self.assertGreater(earliest_record(loop, later)["date"], "2026-09-10", "follows the records it is given")
        replay = next(term for term in TERMS if term["slug"] == "replay")
        self.assertTrue(earliest_record(replay, records).get("url"), "a playable version is preferred")

    def test_every_jargon_word_in_a_catalog_description_is_defined_or_allowed(self):
        defined = {word.lower() for term in TERMS for word in term["words"]}
        allowed = set(ALLOWLIST["allowed"])
        self.assertFalse(defined & allowed, "a word is both defined and allowed")
        self.assertLessEqual(allowed, set(ALLOWLIST["jargon"]))
        for item in ENGINEERED_ITERATIONS:
            used = set(re.findall(r"[a-z]+", record_text(item).lower()))
            for word in used & set(ALLOWLIST["jargon"]):
                self.assertTrue(word in defined or word in allowed, f"{item['slug']}: {word}")
        for term in TERMS:
            self.assertTrue(any(_used(term, item) for item in ENGINEERED_ITERATIONS), term["term"])

    def test_version_pages_and_cards_link_only_the_first_use_of_each_term(self):
        pages = version_page_files()
        slugs = {term["slug"] for term in TERMS}
        card_links = collect(ITERATIONS_HTML).term_links
        self.assertTrue(card_links)
        for href in card_links:
            self.assertRegex(href, r"^terms/#")
            self.assertIn(href.split("#", 1)[1], slugs)
        for item in (item for item in ENGINEERED_ITERATIONS if item.get("url")):
            html = pages[f"versions/{item['slug']}/index.html"].decode()
            links = collect(html).term_links
            expected = [f"../../terms/#{term['slug']}" for term in terms_used(item["description"])]
            self.assertEqual(links, expected, item["slug"])
            self.assertEqual(len(set(links)), len(links), "each term is linked once")

    def test_link_terms_escapes_and_keeps_the_text(self):
        text = "A <loop> & its seamed slices play on separate clocks."
        html = link_terms(text, "terms/")
        self.assertEqual(re.sub(r"<[^>]+>", "", html).replace("&lt;", "<").replace("&gt;", ">").replace("&amp;", "&"), text)
        self.assertEqual(html.count('class="term"'), 4)
        self.assertEqual(link_terms("loop and loops", "t/").count("<a "), 1)
        self.assertEqual(link_terms("nothing here", "t/"), "nothing here")

    def test_terms_page_is_in_the_navigation_and_documented(self):
        html = render_terms().decode()
        self.assertIn('<a href="/terms/" aria-current="page">Terms</a>', html)
        self.assertIn("(TERMS.md)", (REPO_ROOT / "docs" / "README.md").read_text(encoding="utf-8"))
        self.assertIn("/terms/", (REPO_ROOT / "docs" / "ABOUT.md").read_text(encoding="utf-8"))
        for private in ("/home/", "/Users/", "padavano"):
            self.assertNotIn(private, html)

    def test_parse_terms_accepts_blank_lines_and_rejects_malformed_blocks(self):
        title, intro, terms = parse_terms(
            "# Key terms\n\nIntro line.\n\n## Loop\n\nWords: loop, loops\n\nRepeats.\n"
        )
        self.assertEqual((title, intro), ("Key terms", "Intro line."))
        self.assertEqual(terms, [{"slug": "loop", "term": "Loop", "words": ["loop", "loops"], "definition": "Repeats."}])
        for bad in (
            "## Loop\n\nWords: loop\n\nRepeats.\n",
            "# Key terms\n\nIntro.\n\n## Loop\n\nloop\n\nRepeats.\n",
            "# Key terms\n\nIntro.\n\n## Loop\n\nWords: loop\n\nOne.\n\nTwo.\n",
            "# Key terms\n\nIntro.\n\n## Loop\n\nWords: loop, \n\nRepeats.\n",
        ):
            with self.assertRaises(ValueError):
                parse_terms(bad)


def _used(term, record):
    return bool(re.search(r"\b(?:" + "|".join(map(re.escape, term["words"])) + r")\b", record_text(record), re.I))


if __name__ == "__main__":
    unittest.main()
