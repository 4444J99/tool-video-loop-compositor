"""The season plan check: a valid season, each kind of mismatch, and the exit codes."""
from __future__ import annotations

import contextlib
import io
import tempfile
import unittest
from pathlib import Path

from tools.publishing import check_season_plan as csp

POSTS = [
    ('post-01', '2027-01-11', 'First card & caption.'),
    ('post-02', '2027-01-12', 'Second card caption.'),
    ('post-03', '2027-01-13', 'Third card caption.'),
]


def run(*paths):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = csp.main([str(p) for p in paths])
    return code, out.getvalue(), err.getvalue()


def write_season(root: Path, posts=POSTS) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    rows = ['| Post | Date | Slug | Video | Cover | Caption |', '| --- | --- | --- | --- | --- | --- |']
    figures = []
    for number, (slug, date, caption) in enumerate(posts, 1):
        video, cover = f'posts/{slug}/post.mp4', f'posts/{slug}/cover.jpg'
        (root / 'posts' / slug).mkdir(parents=True, exist_ok=True)
        (root / video).write_bytes(b'v')
        (root / cover).write_bytes(b'c')
        (root / 'posts' / slug / 'caption.txt').write_text(caption + '\n', encoding='utf-8')
        rows.append(f'| {number:02d} | {date} | `{slug}` | `{video}` | `{cover}` | {caption} |')
        escaped = caption.replace('&', '&amp;')
        figures.append(
            f'<figure id="{slug}"><video src="{video}" poster="{cover}"></video>'
            f'<figcaption><time datetime="{date}">{date}</time>{escaped}</figcaption></figure>')
    (root / 'plan.md').write_text('# Season\n\n' + '\n'.join(rows) + '\n', encoding='utf-8')
    (root / 'sheet.html').write_text('<html><body>' + '\n'.join(figures) + '</body></html>', encoding='utf-8')
    return root


class SeasonPlanTests(unittest.TestCase):
    def setUp(self):
        self._dir = tempfile.TemporaryDirectory()
        self.addCleanup(self._dir.cleanup)
        self.season = write_season(Path(self._dir.name) / 'season')

    def edit(self, name: str, old: str, new: str):
        path = self.season / name
        text = path.read_text(encoding='utf-8')
        self.assertIn(old, text)
        path.write_text(text.replace(old, new, 1), encoding='utf-8')

    def test_valid_season_exits_zero(self):
        code, out, err = run(self.season)
        self.assertEqual((code, err), (0, ''), out)

    def test_date_mismatch(self):
        self.edit('sheet.html', 'datetime="2027-01-12"', 'datetime="2027-01-20"')
        code, out, _ = run(self.season)
        self.assertEqual(code, 1)
        self.assertIn('post 2 (post-02): date differs', out)

    def test_caption_drift_between_sheet_and_caption_file(self):
        (self.season / 'posts/post-03/caption.txt').write_text('Third card caption!\n', encoding='utf-8')
        code, out, _ = run(self.season)
        self.assertEqual(code, 1)
        self.assertIn('posts/post-03/caption.txt differs', out)

    def test_caption_drift_between_plan_and_sheet(self):
        self.edit('plan.md', 'Second card caption.', 'Second card caption, edited.')
        code, out, _ = run(self.season)
        self.assertEqual(code, 1)
        self.assertIn('post 2 (post-02): caption differs', out)

    def test_entities_are_unescaped_before_comparing(self):
        # "&amp;" in sheet.html equals "&" in caption.txt; a plain ampersand mismatch would be flagged.
        self.assertEqual(run(self.season)[0], 0)
        (self.season / 'posts/post-01/caption.txt').write_text('First card &amp; caption.\n', encoding='utf-8')
        self.assertEqual(run(self.season)[0], 1)

    def test_missing_caption_file(self):
        (self.season / 'posts/post-01/caption.txt').unlink()
        code, out, _ = run(self.season)
        self.assertEqual(code, 1)
        self.assertIn('missing posts/post-01/caption.txt', out)

    def test_missing_media_file(self):
        (self.season / 'posts/post-02/cover.jpg').unlink()
        (self.season / 'posts/post-03/post.mp4').unlink()
        code, out, _ = run(self.season)
        self.assertEqual(code, 1)
        self.assertIn("cover 'posts/post-02/cover.jpg' does not exist", out)
        self.assertIn("video 'posts/post-03/post.mp4' does not exist", out)

    def test_reordered_figure(self):
        text = (self.season / 'sheet.html').read_text(encoding='utf-8')
        figures = text[len('<html><body>'):-len('</body></html>')].split('\n')
        figures[0], figures[1] = figures[1], figures[0]
        (self.season / 'sheet.html').write_text('<html><body>' + '\n'.join(figures) + '</body></html>',
                                                encoding='utf-8')
        code, out, _ = run(self.season)
        self.assertEqual(code, 1)
        self.assertIn('different order', out)

    def test_post_count_mismatch(self):
        write_season(self.season, POSTS[:2])
        write_sheet_only = write_season(self.season.parent / 'three', POSTS)
        (self.season / 'sheet.html').write_text((write_sheet_only / 'sheet.html').read_text(encoding='utf-8'),
                                                encoding='utf-8')
        code, out, _ = run(self.season)
        self.assertEqual(code, 1)
        self.assertIn('plan.md lists 2 posts but sheet.html has 3 figures', out)
        self.assertIn("figure 'post-03'", out)

    def test_media_path_escaping_the_season_is_reported(self):
        self.edit('sheet.html', 'posts/post-01/post.mp4', '../outside.mp4')
        code, out, _ = run(self.season)
        self.assertEqual(code, 1)
        self.assertIn('is not a relative path inside the season directory', out)

    def test_short_plan_row_reports_missing_cells(self):
        self.edit('plan.md', '| 01 | 2027-01-11 | `post-01` | `posts/post-01/post.mp4` | `posts/post-01/cover.jpg` | First card & caption. |',
                  '| 01 | 2027-01-11 | `post-01` |')
        code, out, _ = run(self.season)
        self.assertEqual(code, 1)
        self.assertIn('post 1 (post-01): video path differs', out)
        self.assertIn('post 1 (post-01): caption differs', out)

    def test_duplicate_slugs_are_reported(self):
        self.edit('plan.md', '`post-02`', '`post-01`')
        self.edit('sheet.html', 'id="post-02"', 'id="post-01"')
        code, out, _ = run(self.season)
        self.assertEqual(code, 1)
        self.assertIn("plan.md lists slug 'post-01' more than once", out)
        self.assertIn("sheet.html lists slug 'post-01' more than once", out)

    def test_url_escaped_media_names_resolve_on_disk(self):
        video = self.season / 'posts/post-01/post one.mp4'
        (self.season / 'posts/post-01/post.mp4').rename(video)
        self.edit('plan.md', 'posts/post-01/post.mp4', 'posts/post-01/post%20one.mp4')
        self.edit('sheet.html', 'posts/post-01/post.mp4', 'posts/post-01/post%20one.mp4')
        code, out, _ = run(self.season)
        self.assertEqual(code, 0, out)

    def test_media_fragment_and_query_are_not_part_of_the_file_name(self):
        self.edit('plan.md', 'posts/post-01/post.mp4', 'posts/post-01/post.mp4#t=0.1')
        self.edit('sheet.html', 'posts/post-01/post.mp4', 'posts/post-01/post.mp4#t=0.1')
        self.edit('sheet.html', 'posts/post-02/cover.jpg', 'posts/post-02/cover.jpg?v=2')
        self.edit('plan.md', 'posts/post-02/cover.jpg', 'posts/post-02/cover.jpg?v=2')
        code, out, _ = run(self.season)
        self.assertEqual(code, 0, out)

    def test_fallback_slug_ignores_fragment_in_the_video_reference(self):
        text = (self.season / 'plan.md').read_text(encoding='utf-8')
        lines = []
        for line in text.splitlines():
            cells = line.split(' | ')
            if line.startswith('| Post'):
                cells = [cells[0], cells[1], *cells[3:]]
            elif line.startswith('| ---'):
                cells = cells[:-1]
            elif line.startswith('| 0'):
                cells = [cells[0], cells[1], *cells[3:]]
                cells[2] = cells[2].replace('.mp4`', '.mp4#t=0.1`')
            lines.append(' | '.join(cells))
        (self.season / 'plan.md').write_text('\n'.join(lines) + '\n', encoding='utf-8')
        for slug in ('post-01', 'post-02', 'post-03'):
            (self.season / 'posts' / slug / f'{slug}.mp4').write_bytes(b'v')
            self.edit('plan.md', f'posts/{slug}/post.mp4#t=0.1', f'posts/{slug}/{slug}.mp4#t=0.1')
            self.edit('sheet.html', f'posts/{slug}/post.mp4', f'posts/{slug}/{slug}.mp4#t=0.1')
        code, out, _ = run(self.season)
        self.assertEqual(code, 0, out)

    def test_absent_cover_on_both_sides_is_not_a_mismatch(self):
        self.edit('plan.md', '| `posts/post-03/cover.jpg` |', '|  |')
        self.edit('sheet.html', ' poster="posts/post-03/cover.jpg"', '')
        code, out, _ = run(self.season)
        self.assertEqual(code, 0, out)
        self.edit('plan.md', '|  |', '| `posts/post-03/cover.jpg` |')
        code, out, _ = run(self.season)
        self.assertEqual(code, 1)
        self.assertIn('post 3 (post-03): cover path differs', out)

    def test_br_in_a_caption_is_a_line_break(self):
        self.edit('plan.md', '| Post | Date | Slug | Video | Cover | Caption |', '| Post | Date | Slug | Video | Cover |')
        self.edit('plan.md', '| --- | --- | --- | --- | --- | --- |', '| --- | --- | --- | --- | --- |')
        text = (self.season / 'plan.md').read_text(encoding='utf-8')
        (self.season / 'plan.md').write_text(
            '\n'.join(line.rsplit(' | ', 1)[0] + ' |' if line.startswith('| 0') else line
                      for line in text.splitlines()) + '\n', encoding='utf-8')
        self.edit('sheet.html', 'Second card caption.', 'Second card<br>caption.')
        (self.season / 'posts/post-02/caption.txt').write_text('Second card\ncaption.\n', encoding='utf-8')
        code, out, _ = run(self.season)
        self.assertEqual(code, 0, out)
        (self.season / 'posts/post-02/caption.txt').write_text('Second cardcaption.\n', encoding='utf-8')
        self.assertEqual(run(self.season)[0], 1)

    def test_non_relative_media_references_are_rejected(self):
        for ref in ('file:posts/post-01/post.mp4', 'http://host/posts/post-01/post.mp4',
                    str((self.season / 'posts/post-01/post.mp4').resolve())):
            with self.subTest(ref=ref):
                season = write_season(self.season.parent / 'abs', POSTS)
                for name in ('plan.md', 'sheet.html'):
                    path = season / name
                    path.write_text(path.read_text(encoding='utf-8').replace('posts/post-01/post.mp4', ref),
                                    encoding='utf-8')
                code, out, _ = run(season)
                self.assertEqual(code, 1, out)
                self.assertIn('is not a relative path inside the season directory', out)

    def test_slug_that_climbs_out_of_posts_is_rejected(self):
        outside = self.season.parent / 'outside'
        outside.mkdir()
        (outside / 'caption.txt').write_text('First card & caption.\n', encoding='utf-8')
        self.edit('plan.md', '`post-01`', '`../../outside`')
        self.edit('sheet.html', 'id="post-01"', 'id="../../outside"')
        code, out, _ = run(self.season)
        self.assertEqual(code, 1)
        self.assertIn('is not a single folder name inside posts/', out)

    def test_malformed_sequence_cell_exits_two_and_other_seasons_still_run(self):
        self.edit('plan.md', '| 03 |', '| x3 |')
        other = write_season(self.season.parent / 'other')
        (other / 'posts/post-01/caption.txt').unlink()
        code, out, err = run(self.season, other)
        self.assertEqual(code, 2)
        self.assertIn('no valid sequence number', err)
        self.assertIn('missing posts/post-01/caption.txt', out)

    def test_unicode_digit_sequence_and_bad_url_do_not_crash(self):
        self.edit('plan.md', '| 03 |', '| \u00b2 |')
        code, _, err = run(self.season)
        self.assertEqual(code, 2)
        self.assertIn('no valid sequence number', err)
        season = write_season(self.season.parent / 'bad-url', POSTS)
        sheet = season / 'sheet.html'
        sheet.write_text(sheet.read_text(encoding='utf-8').replace('posts/post-01/post.mp4', 'http://[bad'),
                         encoding='utf-8')
        code, out, _ = run(season)
        self.assertEqual(code, 1, out)

    def test_nul_in_a_media_path_is_reported_not_raised(self):
        other = write_season(self.season.parent / 'other')
        self.edit('plan.md', 'posts/post-01/post.mp4', 'posts/post-01/post%00.mp4')
        self.edit('sheet.html', 'posts/post-01/post.mp4', 'posts/post-01/post%00.mp4')
        code, out, _ = run(self.season, other)
        self.assertEqual(code, 1)
        self.assertIn('is not a relative path inside the season directory', out)
        self.assertIn('plan.md, sheet.html and captions agree', out)

    def test_missing_directory_exits_two(self):
        code, _, err = run(self.season.parent / 'nope')
        self.assertEqual(code, 2)
        self.assertIn('not a directory', err)

    def test_missing_plan_exits_two(self):
        (self.season / 'plan.md').unlink()
        code, _, err = run(self.season)
        self.assertEqual(code, 2)
        self.assertIn('plan.md', err)

    def test_several_seasons_report_the_worst_exit(self):
        other = write_season(self.season.parent / 'other')
        (other / 'posts/post-01/caption.txt').unlink()
        self.assertEqual(run(self.season, other)[0], 1)
        self.assertEqual(run(self.season, other, self.season.parent / 'nope')[0], 2)


if __name__ == '__main__':
    unittest.main()
