import re
import unittest

from simvltanea.browser import ENGINEERED_ITERATIONS, version_page_files
from tools.publishing.test_qr_code import decode
from tools.publishing.version_qr import MARKER, add_version_qr, version_link


def matrix_from_svg(svg):
    """Rebuild the module matrix from the emitted SVG path (4-module quiet zone removed)."""
    side = int(re.search(r'viewBox="0 0 (\d+) ', svg).group(1)) - 8
    matrix = [[False] * side for _ in range(side)]
    for x, y, width in re.findall(r'M(\d+) (\d+)h(\d+)v1h-\d+z', svg):
        for i in range(int(width)):
            matrix[int(y) - 4][int(x) - 4 + i] = True
    return matrix


class VersionQrTests(unittest.TestCase):
    def setUp(self):
        self.base = version_page_files()
        self.pages = add_version_qr(self.base)
        self.playable = [item for item in ENGINEERED_ITERATIONS if item.get('url')]

    def test_every_playable_version_has_a_code_that_decodes_to_its_link(self):
        self.assertTrue(self.playable)
        for item in self.playable:
            html = self.pages[f'versions/{item["slug"]}/index.html'].decode()
            self.assertNotIn(MARKER, html)
            self.assertEqual(html.count('<svg'), 1)
            self.assertIn('aria-labelledby="qr-title qr-desc"', html)
            self.assertIn(f'QR code for {item["title"].replace("&", "&amp;")}', html.replace('&#x27;', "'"))
            self.assertIn('href="qr.svg" download=', html)
            self.assertIn('>Download SVG</a>', html)
            self.assertEqual(decode(matrix_from_svg(self.pages[f'versions/{item["slug"]}/qr.svg'].decode())),
                             version_link(item['slug']))
            self.assertTrue(version_link(item['slug']).startswith('https://'))

    def test_standalone_svg_matches_the_inline_one_and_is_deterministic(self):
        again = add_version_qr(version_page_files())
        self.assertEqual(self.pages, again)
        for item in self.playable:
            svg = self.pages[f'versions/{item["slug"]}/qr.svg'].decode()
            self.assertIn(svg, self.pages[f'versions/{item["slug"]}/index.html'].decode())
            self.assertTrue(svg.startswith('<svg xmlns="http://www.w3.org/2000/svg"'))

    def test_page_stays_small_and_makes_no_network_call(self):
        for name, body in self.pages.items():
            if name.endswith('index.html'):
                self.assertLess(len(body), 32768, name)
                self.assertGreater(len(body), len(self.base[name]))
                self.assertNotRegex(body.decode(), r'<img(?![^>]*class="version-still"[^>]*\shidden)[^>]*\ssrc=|qr(server|code)\.|chart\.googleapis')

    def test_a_page_without_the_placeholder_is_refused(self):
        name = next(iter(self.base))
        broken = dict(self.base)
        broken[name] = self.base[name].replace(MARKER.encode(), b'')
        with self.assertRaises(ValueError):
            add_version_qr(broken)


if __name__ == '__main__':
    unittest.main()
