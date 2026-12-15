"""The crop check: enlargement after fit-to-cell and the blown-out share of a pane."""
from __future__ import annotations

import contextlib
import io
import tempfile
import unittest
from pathlib import Path

from PIL import Image

from tools.publishing import crop_check as cc

PORTRAIT = (540, 960)
LANDSCAPE = (960, 540)
SOURCE = (1920, 1080)


def run(*args):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = cc.main([str(a) for a in args])
    return code, out.getvalue(), err.getvalue()


class EnlargementTests(unittest.TestCase):
    def test_portrait_cell_passing_crop(self):
        self.assertAlmostEqual(cc.enlargement(SOURCE, (0, 0, 608, 1080), PORTRAIT), max(540 / 608, 960 / 1080))
        self.assertLessEqual(cc.enlargement(SOURCE, (0, 0, 608, 1080), PORTRAIT), cc.ENLARGEMENT_LIMIT)

    def test_landscape_cell_passing_crop(self):
        self.assertAlmostEqual(cc.enlargement(SOURCE, (100, 100, 960, 540), LANDSCAPE), 1.0)

    def test_the_short_side_of_the_crop_sets_the_factor_in_a_portrait_cell(self):
        # A wide crop filling a tall cell is scaled by the height ratio.
        self.assertAlmostEqual(cc.enlargement(SOURCE, (0, 0, 1920, 480), PORTRAIT), 2.0)

    def test_over_enlarged_crop_in_both_cells(self):
        # The reported case: an 11x36 area filling a whole pane.
        self.assertGreater(cc.enlargement((640, 360), (10, 10, 11, 36), PORTRAIT), 24)
        self.assertGreater(cc.enlargement(SOURCE, (0, 0, 200, 100), LANDSCAPE), cc.ENLARGEMENT_LIMIT)

    def test_exactly_the_limit_passes(self):
        self.assertEqual(cc.enlargement(SOURCE, (0, 0, 240, 135), LANDSCAPE), 4.0)
        code, _, _ = run('--source', '1920x1080', '--crop', '0,0,240,135', '--cell', '960x540')
        self.assertEqual(code, 0)

    def test_crop_outside_the_source_is_rejected(self):
        with self.assertRaises(ValueError):
            cc.enlargement(SOURCE, (1900, 0, 100, 100), LANDSCAPE)
        self.assertEqual(run('--source', '1920x1080', '--crop', '1900,0,100,100', '--cell', '960x540')[0], 2)


class PaneTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: __import__('shutil').rmtree(self.folder, True))

    def pane(self, name, bright_columns, size=(100, 100), bright=240):
        image = Image.new('L', size, 100)
        for x in range(bright_columns):
            for y in range(size[1]):
                image.putpixel((x, y), bright)
        path = self.folder / name
        image.save(path)
        return path

    def test_share_at_235_counts_and_234_does_not(self):
        self.assertAlmostEqual(cc.blown_out_share(self.pane('a.png', 10, bright=235)), 0.10)
        self.assertEqual(cc.blown_out_share(self.pane('b.png', 10, bright=234)), 0.0)

    def test_blown_out_pane_fails_with_a_passing_crop(self):
        code, out, err = run('--source', '1920x1080', '--crop', '0,0,960,540', '--cell', '960x540',
                             '--pane', self.pane('white.png', 60))
        self.assertEqual(code, 1, out + err)
        self.assertIn('blown out', err)

    def test_normal_pane_passes_and_exactly_25_percent_passes(self):
        code, out, err = run('--source', '1920x1080', '--crop', '0,0,960,540', '--cell', '960x540',
                             '--pane', self.pane('ok.png', 25))
        self.assertEqual(code, 0, out + err)
        self.assertIn('All clear', out)

    def test_over_enlarged_crop_fails_even_with_a_dark_pane(self):
        code, _, err = run('--source', '640x360', '--crop', '10,10,11,36', '--cell', '540x960',
                           '--pane', self.pane('dark.png', 0), )
        self.assertEqual(code, 1)
        self.assertIn('enlarged', err)

    def test_missing_pane_exits_2(self):
        self.assertEqual(run('--source', '1920x1080', '--crop', '0,0,960,540', '--cell', '960x540',
                             '--pane', self.folder / 'none.png')[0], 2)


if __name__ == '__main__':
    unittest.main()
