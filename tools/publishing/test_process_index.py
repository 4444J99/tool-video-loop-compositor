"""Tests for the dated-entries index page, built in a temporary folder."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

import tools.paths  # noqa: F401 - puts src/ on sys.path for a checkout without an install
from tools.publishing import process_index as pi

SHEET = """<!doctype html><html><head><title>Season 2: before (r9) and after (r10)</title></head>
<body><h1>Season 2</h1></body></html>"""
SHEET_H1_ONLY = "<html><body><h1>Watch posters</h1></body></html>"
SHEET_NO_TITLE = "<html><body><p>nothing</p></body></html>"
NOTE = "# The panel that stayed empty (December 14)\n\nProcess note.\n"
NOTE_NO_HEADING = "Just a paragraph, no heading.\n"


class Fixture(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.folder = Path(self.temp.name) / 'pool'
        self.folder.mkdir()

    def tearDown(self):
        self.temp.cleanup()

    def entry(self, name, sheet=None, note=None):
        """Add a dated subfolder with sheet.html or a loose .md note."""
        if sheet is not None:
            sub = self.folder / name
            sub.mkdir()
            (sub / 'sheet.html').write_text(sheet, encoding='utf-8')
        if note is not None:
            (self.folder / name).write_text(note, encoding='utf-8')
        return self.folder / name


class ScanTests(Fixture):
    def test_newest_first_with_titles_and_links(self):
        self.entry('2026-12-11-older', sheet=SHEET.replace('Season 2: before (r9) and after (r10)', 'Older page'))
        self.entry('2026-12-14-newer', sheet=SHEET)
        self.entry('2026-12-12-note.md', note=NOTE)
        entries, skipped = pi.scan(self.folder)
        self.assertEqual(skipped, [])
        self.assertEqual([e['name'] for e in entries],
                         ['2026-12-14-newer', '2026-12-12-note.md', '2026-12-11-older'])
        self.assertEqual(entries[0]['title'], 'Season 2: before (r9) and after (r10)')
        self.assertEqual(entries[0]['href'], '2026-12-14-newer/sheet.html')
        self.assertEqual(entries[0]['kind'], 'page')
        self.assertEqual(entries[1]['title'], 'The panel that stayed empty (December 14)')
        self.assertEqual(entries[1]['href'], '2026-12-12-note.md')
        self.assertEqual(entries[1]['kind'], 'note')
        self.assertEqual(entries[2]['date'].isoformat(), '2026-12-11')

    def test_h1_is_the_fallback_title(self):
        self.entry('2026-12-13-watch', sheet=SHEET_H1_ONLY)
        entries, _ = pi.scan(self.folder)
        self.assertEqual(entries[0]['title'], 'Watch posters')

    def test_untitled_page_and_note_are_skipped_and_named(self):
        self.entry('2026-12-13-blank', sheet=SHEET_NO_TITLE)
        self.entry('2026-12-13-empty.md', note=NOTE_NO_HEADING)
        entries, skipped = pi.scan(self.folder)
        self.assertEqual(entries, [])
        self.assertEqual(sorted(skipped), ['2026-12-13-blank (no title)',
                                           '2026-12-13-empty.md (no title)'])

    def test_undated_entries_are_skipped(self):
        self.entry('season-02-r10', sheet=SHEET)
        self.entry('undated.md', note=NOTE)
        self.entry('2026-13-40-bad', sheet=SHEET)
        entries, skipped = pi.scan(self.folder)
        self.assertEqual(entries, [])
        self.assertEqual(len(skipped), 3)
        self.assertTrue(all('date' in name for name in skipped))

    def test_same_date_sorts_by_name(self):
        self.entry('2026-12-12-b', sheet=SHEET)
        self.entry('2026-12-12-a', sheet=SHEET)
        entries, _ = pi.scan(self.folder)
        self.assertEqual([e['name'] for e in entries], ['2026-12-12-a', '2026-12-12-b'])

    def test_unrelated_children_are_ignored(self):
        (self.folder / 'README.txt').write_text('x')
        sub = self.folder / 'no-sheet'
        sub.mkdir()
        (sub / 'other.html').write_text('x')
        entries, skipped = pi.scan(self.folder)
        self.assertEqual((entries, skipped), ([], []))


class BuildTests(Fixture):
    def test_writes_index_html_in_the_folder(self):
        self.entry('2026-12-14-newer', sheet=SHEET)
        self.entry('2026-12-12-note.md', note=NOTE)
        self.entry('2026-12-13-blank', sheet=SHEET_NO_TITLE)
        entries, skipped = pi.build(self.folder)
        page = (self.folder / 'index.html').read_text(encoding='utf-8')
        self.assertEqual(len(entries), 2)
        self.assertIn('href="2026-12-14-newer/sheet.html"', page)
        self.assertIn('href="2026-12-12-note.md"', page)
        self.assertIn('Season 2: before (r9) and after (r10)', page)
        self.assertIn('<!-- skipped: 2026-12-13-blank (no title) -->', page)
        # Newest first in the document.
        self.assertLess(page.index('2026-12-14'), page.index('2026-12-12'))
        # No external assets.
        self.assertNotIn('http://', page)
        self.assertNotIn('https://', page)
        self.assertNotIn('<script', page)
        self.assertNotIn('<link', page)

    def test_out_elsewhere_keeps_links_relative(self):
        self.entry('2026-12-14-newer', sheet=SHEET)
        out = Path(self.temp.name) / 'elsewhere' / 'index.html'
        out.parent.mkdir()
        pi.build(self.folder, out)
        page = out.read_text(encoding='utf-8')
        self.assertIn(f'href="../{self.folder.name}/2026-12-14-newer/sheet.html"', page)

    def test_empty_folder_still_writes_a_page(self):
        pi.build(self.folder)
        page = (self.folder / 'index.html').read_text(encoding='utf-8')
        self.assertIn('<ul>\n</ul>', page)


class MainTests(Fixture):
    def test_missing_folder_is_usage_error(self):
        import io
        from contextlib import redirect_stderr
        err = io.StringIO()
        with redirect_stderr(err):
            self.assertEqual(pi.main([str(self.folder / 'nope')]), 2)
        self.assertIn('not a folder', err.getvalue())

    def test_main_writes_and_reports_skips(self):
        import io
        from contextlib import redirect_stderr, redirect_stdout
        self.entry('2026-12-14-newer', sheet=SHEET)
        self.entry('2026-12-13-blank', sheet=SHEET_NO_TITLE)
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = pi.main([str(self.folder)])
        self.assertEqual(code, 0)
        self.assertTrue((self.folder / 'index.html').is_file())
        self.assertIn('skipped 2026-12-13-blank', err.getvalue())
        self.assertIn('1 entries, 1 skipped', out.getvalue())


class CheckTests(Fixture):
    def quiet_main(self, argv):
        import io
        from contextlib import redirect_stderr, redirect_stdout
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = pi.main(argv)
        return code, out.getvalue(), err.getvalue()

    def test_up_to_date_index_exits_zero(self):
        self.entry('2026-12-14-newer', sheet=SHEET)
        pi.build(self.folder)
        code, out, _ = self.quiet_main([str(self.folder), '--check'])
        self.assertEqual(code, 0)
        self.assertIn('--check up to date', out)

    def test_stale_index_exits_one(self):
        self.entry('2026-12-14-newer', sheet=SHEET)
        pi.build(self.folder)
        self.entry('2026-12-15-later', sheet=SHEET.replace('Season 2', 'Season 3'))
        before = (self.folder / 'index.html').read_bytes()
        code, _, err = self.quiet_main([str(self.folder), '--check'])
        self.assertEqual(code, 1)
        self.assertIn('stale', err)
        self.assertEqual((self.folder / 'index.html').read_bytes(), before)

    def test_missing_index_exits_one_and_writes_nothing(self):
        self.entry('2026-12-14-newer', sheet=SHEET)
        code, _, err = self.quiet_main([str(self.folder), '--check'])
        self.assertEqual(code, 1)
        self.assertIn('missing', err)
        self.assertFalse((self.folder / 'index.html').exists())

    def test_check_honours_out_elsewhere(self):
        self.entry('2026-12-14-newer', sheet=SHEET)
        out = Path(self.temp.name) / 'elsewhere' / 'index.html'
        out.parent.mkdir()
        pi.build(self.folder, out)
        code, _, _ = self.quiet_main([str(self.folder), '--out', str(out), '--check'])
        self.assertEqual(code, 0)
        out.write_text('tampered', encoding='utf-8')
        code, _, _ = self.quiet_main([str(self.folder), '--out', str(out), '--check'])
        self.assertEqual(code, 1)

    def test_check_missing_folder_is_usage_error(self):
        code, _, err = self.quiet_main([str(self.folder / 'nope'), '--check'])
        self.assertEqual(code, 2)
        self.assertIn('not a folder', err)


class ReviewFixTests(Fixture):
    def test_html_entities_in_title_decode_once(self):
        self.entry('2026-12-14-amp', sheet='<html><head><title>Before &amp; after &#8212; r9</title></head></html>')
        entries, _ = pi.scan(self.folder)
        self.assertEqual(entries[0]['title'], 'Before & after \u2014 r9')
        page = pi.render(entries, [], 'pool')
        self.assertIn('Before &amp; after \u2014 r9', page)
        self.assertNotIn('&amp;amp;', page)

    def test_href_percent_encodes_reserved_characters(self):
        self.entry('2026-12-14-notes#1.md', note=NOTE)
        entries, _ = pi.scan(self.folder)
        page = pi.render(entries, [], 'pool')
        self.assertIn('href="2026-12-14-notes%231.md"', page)

    def test_href_encoding_survives_out_prefix(self):
        self.entry('2026-12-14-a b', sheet=SHEET)
        out = self.folder.parent / 'out dir' / 'index.html'
        out.parent.mkdir()
        entries, _ = pi.build(self.folder, out)
        self.assertIn('../pool/2026-12-14-a%20b/sheet.html', out.read_text(encoding='utf-8'))

    def test_fenced_code_comment_is_not_a_title(self):
        note = '```sh\n# Build the sheet\n```\n\n# Real title\n'
        self.assertEqual(pi.note_title(note), 'Real title')
        self.assertIsNone(pi.note_title('~~~\n# only an example\n~~~\n'))
        self.assertIsNone(pi.note_title('```\n# unclosed example\n'))

    def test_build_writes_lf_bytes_that_check_accepts(self):
        self.entry('2026-12-14-a', sheet=SHEET)
        pi.build(self.folder)
        data = (self.folder / 'index.html').read_bytes()
        self.assertNotIn(b'\r\n', data)
        code, _, _ = pi.check(self.folder)
        self.assertEqual(code, 0)


if __name__ == '__main__':
    unittest.main()
