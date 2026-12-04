from pathlib import Path
import tempfile
import unittest

from tools.publishing.about_page import ABOUT_SOURCE, CAPTURES, public_pages, render_page
from tools.publishing.launch_files import write_launch_files


class AboutPageTests(unittest.TestCase):
    def test_built_about_is_exactly_the_document_source_rendered(self):
        pages = public_pages()
        self.assertEqual(pages["about/index.html"], render_page(ABOUT_SOURCE, "about"))

    def test_copy_disagreement_is_detected(self):
        pages = public_pages()
        changed = pages["about/index.html"].replace(b"About SIMVLTANEA", b"Different copy", 1)
        self.assertNotEqual(changed, render_page(ABOUT_SOURCE, "about"))

    def test_three_existing_studio_captures_are_published(self):
        pages = public_pages()
        self.assertEqual({f"about/captures/{name}" for name in CAPTURES},
                         {name for name in pages if name.startswith("about/captures/")})
        self.assertTrue(all(pages[f"about/captures/{name}"].startswith(b"\x89PNG") for name in CAPTURES))

    def test_public_build_writes_the_same_about_bytes(self):
        with tempfile.TemporaryDirectory() as temp:
            site = Path(temp)
            # A minimal clip list is enough for the generated launch preview.
            write_launch_files(site, [])
            self.assertEqual((site / "about/index.html").read_bytes(), render_page(ABOUT_SOURCE, "about"))


if __name__ == "__main__":
    unittest.main()
