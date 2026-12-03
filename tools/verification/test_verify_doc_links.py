"""Tests for the documentation link and index check."""
from __future__ import annotations

import contextlib
import io
import tempfile
import unittest
from pathlib import Path

from tools.paths import REPO_ROOT
from tools.verification import verify_doc_links as links


def build(root: Path, files: dict[str, str]) -> list[str]:
    for name, text in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return sorted(files)


HEALTHY = {
    "README.md": "# Project\n\nSee [docs](docs/README.md) and [the tool](tools/run.py#L3).\n",
    "docs/README.md": (
        "# Docs\n\n"
        "- [Guide](authoring/GUIDE.md#first-steps)\n"
        "- [Model](architecture/MODEL.md)\n"
        "- [Back home](../README.md#project), [tools](../tools/) and [the web](https://example.com/x.md#nope)\n"
    ),
    "docs/authoring/GUIDE.md": (
        "# Guide\n\n## First steps\n\nRead [the model's clock](../architecture/MODEL.md#clocks--timing).\n"
        "Jump to [the second intro](#intro-1), [the setext part](#setext-part) or [the marker](#marker).\n\n"
        "## Intro\n\n## Intro\n\nSetext part\n-----------\n\n<a id=\"marker\"></a>\n\n"
        "```markdown\n[inside a fence](MISSING.md)\n```\n\nInline `[code](MISSING.md)` is not a link.\n"
    ),
    "docs/architecture/MODEL.md": "# Model\n\n## Clocks — timing\n\nA `ref` with [a definition][def].\n\n[def]: ../authoring/GUIDE.md\n",
    "tools/run.py": "print('run')\n",
    "archive/OLD.md": "# Old\n\n[gone](NOWHERE.md)\n",
}


class DocLinkTests(unittest.TestCase):
    def check(self, files: dict[str, str]) -> list[str]:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            return links.check(root, build(root, files))

    def test_healthy_tree_passes(self):
        self.assertEqual(self.check(HEALTHY), [])

    def test_missing_file_is_reported_with_path_and_line(self):
        files = dict(HEALTHY)
        files["docs/authoring/GUIDE.md"] += "\nSee [gone](GONE.md).\n"
        line = files["docs/authoring/GUIDE.md"].splitlines().index("See [gone](GONE.md).") + 1
        self.assertEqual(self.check(files), [f"docs/authoring/GUIDE.md:{line}: GONE.md (no such file)"])

    def test_missing_anchor_is_reported(self):
        files = dict(HEALTHY)
        files["README.md"] = "# Project\n\n[bad](docs/authoring/GUIDE.md#last-steps) [self](#nothing)\n"
        self.assertEqual(self.check(files), [
            "README.md:3: docs/authoring/GUIDE.md#last-steps (no such anchor)",
            "README.md:3: #nothing (no such anchor)",
        ])

    def test_unlinked_guide_is_reported(self):
        files = dict(HEALTHY)
        files["docs/architecture/LONELY.md"] = "# Lonely\n"
        self.assertEqual(self.check(files), ["docs/README.md:1: architecture/LONELY.md (guide not linked from the index)"])

    def test_link_outside_repository_is_reported(self):
        files = dict(HEALTHY)
        files["README.md"] = "# Project\n\n[up](../elsewhere.md)\n"
        self.assertEqual(self.check(files), ["README.md:3: ../elsewhere.md (points outside the repository)"])

    def test_untracked_file_does_not_count(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            tracked = build(root, HEALTHY)
            (root / "docs" / "LOCAL.md").write_text("# Local\n", encoding="utf-8")
            (root / "README.md").write_text("# Project\n\n[local](docs/LOCAL.md)\n", encoding="utf-8")
            self.assertEqual(links.check(root, tracked), ["README.md:3: docs/LOCAL.md (no such file)"])

    def test_github_slugs(self):
        self.assertEqual(links.slug(links.heading_text("Integration status — November 8, 2026")),
                         "integration-status--november-8-2026")
        self.assertEqual(links.slug(links.heading_text("The `cue` event")), "the-cue-event")
        self.assertEqual(links.slug(links.heading_text("**Bold** and [a link](x.md) with snake_case")),
                         "bold-and-a-link-with-snake_case")
        self.assertEqual(links.slug(links.heading_text("Why? (Really!)")), "why-really")

    def test_balanced_parentheses_and_multiline_destinations(self):
        files = dict(HEALTHY)
        files["notes(v2).md"] = "# Notes\n"
        files["README.md"] += "\n[notes](notes(v2).md)\n[missing](\n  DOES_NOT_EXIST.md\n)\n"
        self.assertEqual(self.check(files), ["README.md:6: DOES_NOT_EXIST.md (no such file)"])

    def test_nested_balanced_parentheses_are_checked(self):
        files = dict(HEALTHY)
        files["README.md"] += "\n[missing](MISSING(v(2)).md)\n"
        self.assertEqual(self.check(files), ["README.md:5: MISSING(v(2)).md (no such file)"])

    def test_blank_lines_do_not_turn_prose_into_an_inline_link(self):
        text = "[Guide](\n\nauthoring/GUIDE.md\n)"
        self.assertIsNone(links.INLINE_LINK.search(text))
        self.assertEqual(links.rendered_targets(text), set())

    def test_generated_heading_ids_are_reserved(self):
        files = dict(HEALTHY)
        files["docs/authoring/GUIDE.md"] += "\n## Intro-1\n"
        files["README.md"] += "\n[collision](docs/authoring/GUIDE.md#intro-1-1)\n"
        self.assertEqual(self.check(files), [])

    def test_unused_reference_definition_does_not_link_a_guide(self):
        files = dict(HEALTHY)
        files["docs/README.md"] = files["docs/README.md"].replace(
            "- [Guide](authoring/GUIDE.md#first-steps)", "[unused]: authoring/GUIDE.md#first-steps")
        self.assertEqual(self.check(files),
                         ["docs/README.md:1: authoring/GUIDE.md (guide not linked from the index)"])

    def test_reference_links_in_every_form_link_a_guide(self):
        # Claude review of #310: shortcut [label] links render too (GFM), as do full and collapsed ones.
        for form, line in (("shortcut", "- [Guide]"), ("full", "- [the guide][Guide]"), ("collapsed", "- [guide][]")):
            with self.subTest(form=form):
                files = dict(HEALTHY)
                files["docs/README.md"] = files["docs/README.md"].replace(
                    "- [Guide](authoring/GUIDE.md#first-steps)", line) + "\n[guide]:  authoring/GUIDE.md#first-steps\n"
                self.assertEqual(self.check(files), [])

    def test_an_unused_definition_does_not_hide_an_inline_link_to_the_same_guide(self):
        files = dict(HEALTHY)
        files["docs/README.md"] += "\n[unused]: authoring/GUIDE.md#first-steps\n"
        self.assertEqual(self.check(files), [])

    def test_an_html_anchor_links_a_guide(self):
        # Codex review of 2490eb7 on #310: <a href> renders a hyperlink, so it counts toward coverage.
        files = dict(HEALTHY)
        files["docs/README.md"] = files["docs/README.md"].replace(
            "- [Guide](authoring/GUIDE.md#first-steps)", '- <a href="authoring/GUIDE.md#first-steps">Guide</a>')
        self.assertEqual(self.check(files), [])

    def test_a_reference_inside_code_links_nothing(self):
        files = dict(HEALTHY)
        files["docs/README.md"] = files["docs/README.md"].replace(
            "- [Guide](authoring/GUIDE.md#first-steps)", "- `[guide]`") + "\n[guide]: authoring/GUIDE.md#first-steps\n"
        self.assertEqual(self.check(files),
                         ["docs/README.md:1: authoring/GUIDE.md (guide not linked from the index)"])

    def test_an_image_or_a_commented_out_link_links_nothing(self):
        # Claude review of 9b671ec on #310: neither renders a hyperlink to the guide.
        unlinked = ["docs/README.md:1: authoring/GUIDE.md (guide not linked from the index)"]
        for form, line in (("image", "- ![Guide](authoring/GUIDE.md)"),
                           ("reference image", "- ![Guide]\n\n[guide]: authoring/GUIDE.md"),
                           ("comment", "<!-- - [Guide](authoring/GUIDE.md#first-steps) -->"),
                           ("multi-line comment", "<!--\n- [Guide](authoring/GUIDE.md#first-steps)\n-->"),
                           ("commented reference", "- [Guide]\n<!--\n[guide]: authoring/GUIDE.md\n-->")):
            with self.subTest(form=form):
                files = dict(HEALTHY)
                files["docs/README.md"] = files["docs/README.md"].replace(
                    "- [Guide](authoring/GUIDE.md#first-steps)", line)
                self.assertEqual(self.check(files), unlinked)

    def test_an_escaped_image_opener_leaves_a_hyperlink(self):
        files = dict(HEALTHY)
        files["docs/README.md"] = files["docs/README.md"].replace(
            "- [Guide](authoring/GUIDE.md#first-steps)", r"- \![Guide](authoring/GUIDE.md)")
        self.assertEqual(self.check(files), [])
        self.assertEqual(links.rendered_targets(r"\![Guide](authoring/GUIDE.md)"), {"authoring/GUIDE.md"})

    def test_reference_labels_in_html_attributes_are_not_links(self):
        files = dict(HEALTHY)
        files["docs/README.md"] = files["docs/README.md"].replace(
            "- [Guide](authoring/GUIDE.md#first-steps)",
            '<img src="../README.md" alt="[guide]">') + "\n[guide]: authoring/GUIDE.md\n"
        self.assertEqual(self.check(files),
                         ["docs/README.md:1: authoring/GUIDE.md (guide not linked from the index)"])
        self.assertEqual(links.rendered_targets('<span alt="[guide]">text</span>\n[guide]: target.md'), set())

    def test_reference_link_in_html_element_text_still_counts(self):
        self.assertEqual(links.rendered_targets("<span>[guide]</span>\n[guide]: target.md"), {"target.md"})

    def test_an_inline_link_inside_an_html_attribute_links_nothing(self):
        # CodeRabbit review of f431956 on #310: Markdown in an attribute value is raw HTML, not a link.
        files = dict(HEALTHY)
        files["docs/README.md"] = files["docs/README.md"].replace(
            "- [Guide](authoring/GUIDE.md#first-steps)", '- <span title="[Guide](authoring/GUIDE.md)">text</span>')
        self.assertEqual(self.check(files),
                         ["docs/README.md:1: authoring/GUIDE.md (guide not linked from the index)"])
        self.assertEqual(links.rendered_targets('<span title="[a](x.md)">[b](y.md)</span>'), {"y.md"})

    def test_angle_brackets_in_prose_do_not_hide_a_reference(self):
        # CodeRabbit review of f431956 on #310: `x < 3` and a `>` blockquote marker are not an HTML tag.
        files = dict(HEALTHY)
        files["docs/README.md"] = files["docs/README.md"].replace(
            "- [Guide](authoring/GUIDE.md#first-steps)",
            "Keep x < 3.\n\n- [Guide]\n\n> quoted\n\n[guide]: authoring/GUIDE.md")
        self.assertEqual(self.check(files), [])
        self.assertEqual(links.rendered_targets("Keep x < 3.\n\n- [Guide]\n\n> quoted\n\n[guide]: g.md"), {"g.md"})

    def test_an_angle_bracket_destination_is_a_link_not_a_tag(self):
        # Claude review of f4ac09d on #310: `<a b>` inside a link's parentheses is its destination, not an HTML tag.
        files = dict(HEALTHY)
        files["docs/README.md"] = files["docs/README.md"].replace(
            "- [Guide](authoring/GUIDE.md#first-steps)", "- [Guide](<authoring/GUIDE.md#first-steps>)")
        self.assertEqual(self.check(files), [])
        self.assertEqual(links.rendered_targets("[G](<authoring guide.md>)"), {"authoring guide.md"})
        self.assertEqual(links.rendered_targets("[G](<guide>)"), {"guide"})
        self.assertEqual(links.rendered_targets('[G](<a b>) <span title="[x](y.md)">[z](w.md)</span>'),
                         {"a b", "w.md"})

    def test_a_raw_tag_crossing_an_apparent_link_delimiter_wins(self):
        # CodeRabbit review of 3ec879e on #310: the tag begins in link text, so its title is not a destination.
        self.assertEqual(links.rendered_targets(
            '[prefix <span title="](authoring/GUIDE.md)">text</span>'), set())

    def test_html_anchor_href_attribute_forms(self):
        # CodeRabbit review of 3ec879e on #310: parse the validated tag rather than searching its text.
        cases = {
            "unquoted": ('<a href=authoring/GUIDE.md>Guide</a>', {"authoring/GUIDE.md"}),
            "single quoted": ("<a href='authoring/GUIDE.md'>Guide</a>", {"authoring/GUIDE.md"}),
            "double quoted": ('<a href="authoring/GUIDE.md">Guide</a>', {"authoring/GUIDE.md"}),
            "quoted greater-than": ('<a title=">" href="authoring/GUIDE.md">Guide</a>',
                                    {"authoring/GUIDE.md"}),
            "data href": ('<a data-href="authoring/GUIDE.md">Guide</a>', set()),
            "custom element": ('<a-card href="authoring/GUIDE.md">Guide</a-card>', set()),
        }
        for name, (source, expected) in cases.items():
            with self.subTest(name=name):
                self.assertEqual(links.rendered_targets(source), expected)

    def test_a_complete_tag_inside_link_text_keeps_the_link(self):
        # Codex review of ec4a813 on #310: `[<em>Guide</em>](...)` renders a hyperlink, so it links the guide.
        files = dict(HEALTHY)
        files["docs/README.md"] = files["docs/README.md"].replace(
            "- [Guide](authoring/GUIDE.md#first-steps)", "- [<em>Guide</em>](authoring/GUIDE.md#first-steps)")
        self.assertEqual(self.check(files), [])
        self.assertEqual(links.rendered_targets('[<em>Guide</em>](authoring/GUIDE.md)'), {"authoring/GUIDE.md"})
        self.assertEqual(links.rendered_targets('[a <span title="x">b</span> c](<g b.md>)'), {"g b.md"})
        # An anchor written inside the link text renders too, beside the Markdown link.
        self.assertEqual(links.rendered_targets('[a <a href="x.md">b</a> c](y.md)'), {"x.md", "y.md"})
        # A tag that crosses the `](` still owns the span.
        self.assertEqual(links.rendered_targets('[<em>a</em> <span title="](g.md)">t</span>'), set())

    def test_an_escaped_bracket_is_text_not_a_link(self):
        # CodeRabbit review of 3ec879e on #310: `\[Guide](...)` and `\[guide]` render as literal text.
        files = dict(HEALTHY)
        files["docs/README.md"] = files["docs/README.md"].replace(
            "- [Guide](authoring/GUIDE.md#first-steps)", "- \\[Guide](authoring/GUIDE.md#first-steps)")
        self.assertEqual(self.check(files),
                         ["docs/README.md:1: authoring/GUIDE.md (guide not linked from the index)"])
        cases = {
            "escaped inline": ("\\[Guide](g.md)", set()),
            "escaped backslash": ("\\\\[Guide](g.md)", {"g.md"}),
            "escaped shortcut": ("\\[guide]\n\n[guide]: g.md", set()),
            "escaped bracket in text": ("[link \\[bar](/uri)", {"/uri"}),
            "link later in escaped text": ("\\[a [b](c.md)", {"c.md"}),
            "escaped image opener": ("\\![G](g.md)", {"g.md"}),
            "escape in a reference label": ("[a\\]b]\n\n[a\\]b]: g.md", {"g.md"}),
            "escaped destination parenthesis": ("[G](g\\(1\\).md)", {"g(1).md"}),
            "escaped tag opener in link text": ('[a \\<span title="](g.md)">](h.md)', {"g.md"}),
        }
        for name, (source, expected) in cases.items():
            with self.subTest(name=name):
                self.assertEqual(links.rendered_targets(source), expected)

    def test_unclosed_brackets_tags_and_escapes_scan_in_linear_time(self):
        # Each of these took seconds (quadratic rescans of the whole page) before the review of ec4a813 on #310.
        import time
        started = time.perf_counter()
        self.assertEqual(links.rendered_targets("[x <em>y</em>" * 5000), set())
        self.assertEqual(links.rendered_targets("[" + "\\[" * 20000), set())
        self.assertEqual(links.rendered_targets("[a](b.md) " * 20000 + "<span>"), {"b.md"})
        self.assertLess(time.perf_counter() - started, 2.0)

    def test_an_image_inside_a_link_still_links_its_destination(self):
        files = dict(HEALTHY)
        files["docs/README.md"] = files["docs/README.md"].replace(
            "- [Guide](authoring/GUIDE.md#first-steps)", "- [![Guide](../README.md)](authoring/GUIDE.md)")
        self.assertEqual(self.check(files), [])
        self.assertEqual(links.rendered_targets("[![Guide](a.png)](authoring/GUIDE.md)"), {"authoring/GUIDE.md"})

    def test_backslashes_in_a_destination_do_not_backtrack(self):
        # Claude review of 9b671ec on #310: a backslash could match two branches, doubling the work per pair.
        import time
        started = time.perf_counter()
        self.assertIsNone(links.INLINE_LINK.search("[a](" + "\\x" * 24 + " y z)"))
        self.assertEqual(links.rendered_targets("[a](C:\\Temp\\x.md)"), {"C:\\Temp\\x.md"})
        self.assertLess(time.perf_counter() - started, 1.0)

    def test_repository_links_resolve_and_output_is_stable(self):
        def run() -> tuple[int, str]:
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                status = links.main()
            return status, out.getvalue()

        first, second = run(), run()
        self.assertEqual(first, (0, "documentation links ok\n"), first[1])
        self.assertEqual(first, second)
        index = (REPO_ROOT / "docs" / "README.md").read_text(encoding="utf-8")
        for name in ("PLAY_MODES.md", "WINDOWS_AND_MAC.md", "GRAVITY.md"):
            self.assertIn(name, index)


if __name__ == "__main__":
    unittest.main()
