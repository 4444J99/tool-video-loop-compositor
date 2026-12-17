"""The sheet link check: missing local targets, absolute paths, ignored web links, and the exit codes."""
from __future__ import annotations

import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

from tools.publishing import sheet_links


def run(*paths, json_mode=False):
    argv = (['--json'] if json_mode else []) + [str(p) for p in paths]
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = sheet_links.main(argv)
    return code, out.getvalue(), err.getvalue()


class SheetLinkTests(unittest.TestCase):
    def setUp(self):
        self._dir = tempfile.TemporaryDirectory()
        self.addCleanup(self._dir.cleanup)
        self.root = Path(self._dir.name)

    def sheet(self, body, name='sheet.html'):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f'<html><body>\n{body}\n</body></html>', encoding='utf-8')
        return path

    def test_clean_sheet_exits_zero(self):
        (self.root / 'a.mp4').write_bytes(b'x')
        (self.root / 'a.jpg').write_bytes(b'x')
        sheet = self.sheet('<video src="a.mp4" poster="a.jpg"></video><a href="a.mp4#t=3">a</a>'
                           '<a href="https://example.com/x">w</a><a href="#top">t</a>'
                           '<a href="mailto:a@b.c">m</a><img src="data:image/gif;base64,AAAA">')
        code, out, _ = run(sheet)
        self.assertEqual(code, 0, out)

    def test_missing_href_src_and_poster_are_reported_with_lines(self):
        sheet = self.sheet('<a href="gone.html">a</a>\n<video src="gone.mp4" poster="gone.jpg"></video>')
        code, out, _ = run(sheet)
        self.assertEqual(code, 1)
        self.assertIn('href="gone.html" does not exist', out)
        self.assertIn('src="gone.mp4" does not exist', out)
        self.assertIn('poster="gone.jpg" does not exist', out)
        self.assertIn('sheet.html:2:', out)
        self.assertIn('sheet.html:3:', out)

    def test_absolute_and_file_paths_are_findings_even_when_they_exist(self):
        real = self.root / 'real.mp4'
        real.write_bytes(b'x')
        sheet = self.sheet(f'<video src="{real}"></video><a href="file:///tmp/x">f</a>'
                           '<img src="/Volumes/Archive/a.png"><img src="C:\\clips\\a.png">')
        code, out, _ = run(sheet)
        self.assertEqual(code, 1)
        self.assertEqual(out.count('is an absolute path'), 4)

    def test_query_fragment_and_percent_encoding_resolve(self):
        (self.root / 'my clip.mp4').write_bytes(b'x')
        sheet = self.sheet('<video src="my%20clip.mp4?v=2#t=1"></video>')
        self.assertEqual(run(sheet)[0], 0)

    def test_paths_resolve_from_the_sheets_own_folder(self):
        (self.root / 'post' / 'a.mp4').parent.mkdir()
        (self.root / 'post' / 'a.mp4').write_bytes(b'x')
        sheet = self.sheet('<video src="a.mp4"></video><a href="../top.html">u</a>', 'post/sheet.html')
        code, out, _ = run(sheet)
        self.assertEqual(code, 1)
        self.assertIn('../top.html', out)
        self.assertNotIn('a.mp4', out)

    def test_a_relative_base_href_moves_where_references_resolve(self):
        (self.root / 'clip.mp4').write_bytes(b'x')
        (self.root / 'media').mkdir()
        sheet = self.sheet('<base href="media/"><video src="clip.mp4"></video>')
        code, out, _ = run(sheet)
        self.assertEqual(code, 1)
        self.assertIn('src="clip.mp4" does not exist', out)
        (self.root / 'media' / 'clip.mp4').write_bytes(b'x')
        self.assertEqual(run(sheet)[0], 0)

    def test_a_base_without_a_trailing_slash_names_a_file_not_a_folder(self):
        (self.root / 'media').mkdir()
        (self.root / 'media' / 'clip.mp4').write_bytes(b'x')
        sheet = self.sheet('<base href="media"><video src="clip.mp4"></video>')
        self.assertEqual(run(sheet)[0], 1)
        (self.root / 'clip.mp4').write_bytes(b'x')
        self.assertEqual(run(sheet)[0], 0)

    def test_an_empty_first_base_href_still_counts_as_the_first(self):
        (self.root / 'media').mkdir()
        (self.root / 'media' / 'clip.mp4').write_bytes(b'x')
        sheet = self.sheet('<base href=""><base href="media/"><video src="clip.mp4"></video>')
        code, out, _ = run(sheet)
        self.assertEqual(code, 1)
        self.assertIn('clip.mp4', out)

    def test_a_link_to_sheet_html_is_checked_when_the_input_has_another_name(self):
        sheet = self.sheet('<a href="sheet.html">open</a>', 'season.html')
        code, out, _ = run(sheet)
        self.assertEqual(code, 1)
        self.assertIn('href="sheet.html" does not exist', out)
        self.sheet('<p>x</p>', 'sheet.html')
        self.assertEqual(run(sheet)[0], 0)

    def test_a_link_to_the_sheet_itself_resolves_under_its_own_name(self):
        sheet = self.sheet('<a href="season.html">self</a><a href="./season.html?x=1">self</a>', 'season.html')
        self.assertEqual(run(sheet)[0], 0)

    def test_a_fragment_only_base_leaves_the_folder_unchanged(self):
        (self.root / 'clip.mp4').write_bytes(b'x')
        sheet = self.sheet('<base href="#top"><video src="clip.mp4"></video><video src="gone.mp4"></video>')
        code, out, _ = run(sheet)
        self.assertEqual(code, 1)
        self.assertIn('gone.mp4', out)
        self.assertNotIn('clip.mp4', out)
        self.assertNotIn('<base', out)

    def test_backslashes_in_relative_references_and_bases_are_path_separators(self):
        (self.root / 'media').mkdir()
        (self.root / 'media' / 'clip.mp4').write_bytes(b'x')
        sheet = self.sheet('<video src="media\\clip.mp4"></video><video src="media\\gone.mp4"></video>')
        code, out, _ = run(sheet)
        self.assertEqual(code, 1)
        self.assertIn('gone.mp4', out)
        self.assertNotIn('"media\\clip.mp4"', out)
        based = self.sheet('<base href="media\\"><video src="clip.mp4"></video>', 'based.html')
        self.assertEqual(run(based)[0], 0)

    def test_a_trailing_slash_needs_a_folder_not_a_file(self):
        (self.root / 'clip.mp4').write_bytes(b'x')
        (self.root / 'folder').mkdir()
        sheet = self.sheet('<a href="folder/">ok</a><video src="clip.mp4/"></video>')
        code, out, _ = run(sheet)
        self.assertEqual(code, 1)
        self.assertIn('src="clip.mp4/" does not exist', out)
        self.assertNotIn('folder/', out)

    def test_percent_encoded_dot_segments_collapse_like_a_browser_does(self):
        (self.root / 'clip.mp4').write_bytes(b'x')
        sheet = self.sheet('<video src="media/%2e%2e/clip.mp4"></video><video src="x/%2E%2E/gone.mp4"></video>')
        code, out, _ = run(sheet)
        self.assertEqual(code, 1)
        self.assertIn('gone.mp4', out)
        self.assertNotIn('"media/%2e%2e/clip.mp4"', out)

    def test_empty_path_segments_survive_until_dot_segments_are_applied(self):
        (self.root / 'clip.mp4').write_bytes(b'x')
        sheet = self.sheet('<video src="media//../clip.mp4"></video>')
        code, out, _ = run(sheet)
        self.assertEqual(code, 1)
        self.assertIn('media//../clip.mp4', out)
        (self.root / 'media').mkdir()
        (self.root / 'media' / 'clip.mp4').write_bytes(b'x')
        self.assertEqual(run(sheet)[0], 0)

    def test_only_the_first_base_href_counts(self):
        (self.root / 'media').mkdir()
        (self.root / 'media' / 'a.mp4').write_bytes(b'x')
        sheet = self.sheet('<base href="media/"><base href="other/"><video src="a.mp4"></video>')
        self.assertEqual(run(sheet)[0], 0)

    def test_an_absolute_base_href_is_a_finding_and_relative_links_are_not_guessed(self):
        sheet = self.sheet('<base href="https://example.com/x/"><video src="gone.mp4"></video>')
        code, out, _ = run(sheet)
        self.assertEqual(code, 1)
        self.assertIn('<base href="https://example.com/x/"> is not a relative path', out)
        self.assertNotIn('gone.mp4', out)

    def test_several_sheets_are_all_checked(self):
        good = self.sheet('<p>ok</p>', 'one/sheet.html')
        bad = self.sheet('<img src="nope.png">', 'two/sheet.html')
        code, out, _ = run(good, bad)
        self.assertEqual(code, 1)
        self.assertIn('two', out)

    def test_missing_or_unreadable_sheet_exits_two(self):
        code, _, err = run(self.root / 'absent.html')
        self.assertEqual(code, 2)
        self.assertIn('unusable', err)
        binary = self.root / 'bin.html'
        binary.write_bytes(b'\xff\xfe\x00\xff')
        self.assertEqual(run(binary)[0], 2)
        self.assertEqual(run(self.root)[0], 2)

    def test_unusable_input_wins_over_findings(self):
        bad = self.sheet('<img src="nope.png">')
        self.assertEqual(run(bad, self.root / 'absent.html')[0], 2)


class SheetLinkJsonTests(unittest.TestCase):
    def setUp(self):
        self._dir = tempfile.TemporaryDirectory()
        self.addCleanup(self._dir.cleanup)
        self.root = Path(self._dir.name)

    def sheet(self, body, name='sheet.html'):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f'<html><body>\n{body}\n</body></html>', encoding='utf-8')
        return path

    def test_json_on_a_clean_sheet(self):
        (self.root / 'a.mp4').write_bytes(b'x')
        sheet = self.sheet('<video src="a.mp4"></video>')
        code, out, _ = run(sheet, json_mode=True)
        self.assertEqual(code, 0)
        report = json.loads(out)
        self.assertEqual(report['schema'], 'simvltanea.sheet-links/1')
        self.assertEqual(report['checked_sheets'], 1)
        self.assertIs(report['pass'], True)
        self.assertEqual(report['sheets'],
                         [dict(sheet=str(sheet), findings=[], error=None)])

    def test_json_reports_missing_and_absolute_findings(self):
        sheet = self.sheet('<a href="gone.html">a</a><img src="/abs/x.png">')
        code, out, _ = run(sheet, json_mode=True)
        self.assertEqual(code, 1)
        report = json.loads(out)
        self.assertIs(report['pass'], False)
        self.assertEqual(len(report['sheets']), 1)
        findings = report['sheets'][0]['findings']
        self.assertEqual(len(findings), 2)
        self.assertTrue(any('gone.html' in f and 'does not exist' in f for f in findings))
        self.assertTrue(any('/abs/x.png' in f and 'absolute path' in f for f in findings))
        self.assertIsNone(report['sheets'][0]['error'])

    def test_json_on_unusable_input_exits_two_with_the_error_field(self):
        code, out, err = run(self.root / 'absent.html', json_mode=True)
        self.assertEqual(code, 2)
        report = json.loads(out)
        self.assertIs(report['pass'], False)
        self.assertEqual(report['checked_sheets'], 1)
        self.assertEqual(report['sheets'][0]['sheet'], str(self.root / 'absent.html'))
        self.assertEqual(report['sheets'][0]['findings'], [])
        self.assertEqual(report['sheets'][0]['error'], 'not a file')
        self.assertIn('unusable', err)

    def test_json_sheets_are_sorted_by_input_path_and_keys_are_deterministic(self):
        (self.root / 'b').mkdir()
        (self.root / 'a').mkdir()
        bad = self.sheet('<img src="nope.png">', 'b/sheet.html')
        good = self.sheet('<p>ok</p>', 'a/sheet.html')
        code, out, _ = run(bad, good, json_mode=True)
        self.assertEqual(code, 1)
        first = out
        code, out2, _ = run(good, bad, json_mode=True)
        self.assertEqual(code, 1)
        report = json.loads(out)
        self.assertEqual(report, json.loads(out2))
        self.assertEqual([s['sheet'] for s in report['sheets']],
                         sorted([str(bad), str(good)]))
        self.assertEqual(out, first)
        self.assertEqual(list(json.loads(out)),
                         ['checked_sheets', 'pass', 'schema', 'sheets'])


if __name__ == '__main__':
    unittest.main()
