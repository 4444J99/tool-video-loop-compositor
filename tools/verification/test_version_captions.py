"""Contract checks for generated, catalog-only publishing captions."""
import re
import unittest

from tools.paths import REPO_ROOT  # first project import: puts src/ on sys.path
from simvltanea.browser import ENGINEERED_ITERATIONS
from simvltanea.browser.browser_iterations import (
    CAPTION_CHARACTER_LIMIT, PUBLIC_ITERATIONS_URL, caption_description, version_caption)
from tools.publishing.version_captions import generate, playable_captions, render


class VersionCaptionsTest(unittest.TestCase):
    def test_exact_format_and_catalog_only_content(self):
        for record, caption in playable_captions():
            expected = (f'{record["title"]} ({record["date"]})\n\n'
                        f'{caption_description(record)}\n\n'
                        f'{PUBLIC_ITERATIONS_URL}#v-{record["slug"]}')
            self.assertEqual(caption, expected)
            self.assertEqual(caption, version_caption(record))
            text_without_link = caption.rsplit("\n\n", 1)[0]
            self.assertNotRegex(text_without_link, r"[#\U0001F300-\U0001FAFF]")

    def test_every_and_only_playable_version_has_one_caption(self):
        playable = [item for item in ENGINEERED_ITERATIONS if item.get("url")]
        self.assertEqual(len(playable_captions()), len(playable))
        self.assertTrue(all("caption" in item for item in playable))
        self.assertTrue(all("caption" not in item for item in ENGINEERED_ITERATIONS
                            if item["kind"] in ("edition", "tag")))

    def test_limit_and_first_sentence_rule(self):
        for record, caption in playable_captions():
            body, link = caption.rsplit("\n\n", 1)
            self.assertLessEqual(len(body + "\n\n"), CAPTION_CHARACTER_LIMIT)
            self.assertEqual(link, f'{PUBLIC_ITERATIONS_URL}#v-{record["slug"]}')
        sample = dict(ENGINEERED_ITERATIONS[0], url="iterations/sample/", slug="sample",
                      title="Title", date="2026-01-02",
                      description="First catalog claim. " + "Second catalog claim. " * 30)
        self.assertEqual(caption_description(sample), "First catalog claim.")

    def test_dates_numbers_and_claims_are_verbatim_catalog_fields(self):
        for record, caption in playable_captions():
            body = caption.rsplit("\n\n", 1)[0]
            self.assertEqual(re.findall(r"\d+", body),
                             re.findall(r"\d+", " ".join((record["title"], record["date"],
                                                            caption_description(record)))))
            self.assertIn(caption_description(record), record["description"])

    def test_document_and_check_mode_are_current(self):
        self.assertEqual((REPO_ROOT / "docs/VERSION_CAPTIONS.md").read_text(encoding="utf-8"), render())
        generate(check=True)


if __name__ == "__main__":
    unittest.main()
