"""The Process page prints the drawn timeline and narrative on its first sheet (#657)."""
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest

from .browser_shell import PROCESS_HTML, ITERATIONS_HTML, STYLE
from .browser_studio import studio_files
from .process_graphic import BACKGROUND, EVENT, INK, MUTED
from .process_print import PROCESS_PRINT_STYLE, with_process_print
from .silent_browser import silent_launch
from tools.publishing.process_timeline import load_timeline

try:
    from playwright.sync_api import sync_playwright
except ImportError:  # pragma: no cover
    sync_playwright = None


class ProcessPrintStyleTest(unittest.TestCase):
    def test_only_the_process_page_carries_the_print_layout(self):
        files = studio_files()
        self.assertIn(PROCESS_PRINT_STYLE, files['process.html'].decode())
        for name in ('index.html', 'iterations.html', 'watch.html'):
            self.assertNotIn('<style media="print">', files[name].decode(), name)
        self.assertNotIn('<style media="print">', ITERATIONS_HTML)
        self.assertNotIn('break-before:page', STYLE)

    def test_style_is_print_only_and_applied_once(self):
        page = with_process_print(PROCESS_HTML)
        self.assertEqual(page.count('<style media="print">'), 1)
        self.assertEqual(page.count('</head>'), 1)
        with self.assertRaises(ValueError):
            with_process_print(page)

    def test_graphic_is_restored_and_repainted_for_paper(self):
        css = PROCESS_PRINT_STYLE
        self.assertIn('.process-graphic{display:block!important', css)
        self.assertIn('.timeline{break-before:page', css)
        self.assertIn('.process-event{break-inside:avoid', css)
        for colour in (BACKGROUND, EVENT, INK, MUTED):
            self.assertIn(colour, css)
        self.assertNotIn('url(', css)


@unittest.skipIf(sync_playwright is None, 'playwright is not installed')
class ProcessPrintRenderedTest(unittest.TestCase):
    def test_pdf_has_graphic_and_narrative_on_the_first_sheet(self):
        with tempfile.TemporaryDirectory() as tmp:
            page_file = Path(tmp) / 'process.html'
            page_file.write_bytes(studio_files()['process.html'])
            with sync_playwright() as p:
                browser = silent_launch(p.chromium)
                try:
                    page = browser.new_page()
                    page.goto(page_file.as_uri())
                    page.emulate_media(media='print')
                    box = page.evaluate("""() => {
                        const g = document.querySelector('.process-graphic svg').getBoundingClientRect();
                        const i = document.querySelector('#process .intro').getBoundingClientRect();
                        const t = document.querySelector('#process .timeline').getBoundingClientRect();
                        const fill = getComputedStyle(document.querySelector('.process-graphic svg rect')).fill;
                        return {gw: g.width, gh: g.height, gtop: g.top, gbottom: g.bottom, itop: i.top,
                                ttop: t.top, fill, shown: getComputedStyle(document.querySelector('.process-graphic')).display};
                    }""")
                    pdf = page.pdf(format='A4', print_background=False)
                finally:
                    browser.close()
        self.assertEqual(box['shown'], 'block')
        self.assertEqual(box['fill'], 'rgb(255, 255, 255)')
        self.assertGreater(box['gw'], 300)
        self.assertGreater(box['gh'], 200)
        self.assertLess(box['itop'], box['gtop'])
        self.assertGreaterEqual(box['ttop'], box['gbottom'])
        pages = len(re.findall(rb'/Type\s*/Page[^s]', pdf))
        self.assertGreaterEqual(pages, 2)
        if shutil.which('pdftotext'):
            sheets = {}
            for number in (1, 2):
                sheets[number] = subprocess.run(
                    ['pdftotext', '-f', str(number), '-l', str(number), '-', '-'], input=pdf,
                    capture_output=True, check=True).stdout.decode()
            entries = load_timeline()
            self.assertIn('Process', sheets[1])
            self.assertIn(entries[-1]['title'], sheets[1])  # the legend's final row is on sheet 1
            first_body = entries[0]['body'].replace('`', '').split('.')[0][:60]
            self.assertNotIn(first_body, sheets[1].replace('\n', ' '))
            self.assertIn(first_body, sheets[2].replace('\n', ' '))


if __name__ == '__main__':
    unittest.main()
