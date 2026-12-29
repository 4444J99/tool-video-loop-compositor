"""The agent entry files stay true: what they name exists, and one file holds the notes."""
import re
import tomllib
import unittest

from tools.paths import REPO_ROOT

AGENTS = REPO_ROOT / "AGENTS.md"
CLAUDE = REPO_ROOT / "CLAUDE.md"
# An entry file is loaded into every session of every agent, so it is a map, not a manual.
MAX_LINES = 60
_CODE_SPAN = re.compile(r"`([^`\n]+)`")
_MODULE = re.compile(r"python3 -m ([\w.]+)")
_PRINTS = re.compile(r'python3 -m ([\w.]+)\s+# prints "([^"]+)"')
_NOT_OURS = {"pytest", "pip"}


def named_paths(text):
    """Repository paths named in code spans. Commands, branch patterns and dotted names are left out."""
    paths = []
    for token in _CODE_SPAN.findall(text):
        if any(mark in token for mark in (" ", "<", "|")) or token.startswith("http"):
            continue
        if "/" in token or token.endswith((".md", ".toml", ".txt", ".yml")):
            paths.append(token.rstrip("/"))
    return paths


class AgentEntryFilesTest(unittest.TestCase):
    def test_every_path_the_entry_file_names_exists(self):
        missing = [path for path in named_paths(AGENTS.read_text()) if not (REPO_ROOT / path).exists()]
        self.assertEqual(missing, [])

    def test_the_path_check_reads_real_paths_and_skips_what_is_not_one(self):
        text = (
            "`docs/README.md` and `var/` and `CLAUDE.md`, but not `main`, `work/<lane>/<short-intent>`, "
            "`feat|fix/<short-intent>`, `simvltanea.subprocess_retry.run` or `python3 -m pytest -q`."
        )
        self.assertEqual(named_paths(text), ["docs/README.md", "var", "CLAUDE.md"])
        self.assertGreaterEqual(len(named_paths(AGENTS.read_text())), 20)

    def test_every_command_it_lists_is_a_module_in_this_repository(self):
        modules = [name for name in _MODULE.findall(AGENTS.read_text()) if name not in _NOT_OURS]
        self.assertGreaterEqual(len(modules), 4)
        for name in modules:
            with self.subTest(module=name):
                self.assertTrue((REPO_ROOT / (name.replace(".", "/") + ".py")).is_file())

    def test_every_success_line_it_quotes_is_printed_by_that_tool(self):
        quoted = _PRINTS.findall(AGENTS.read_text())
        self.assertGreaterEqual(len(quoted), 3)
        for name, line in quoted:
            with self.subTest(module=name):
                self.assertIn(f'print("{line}")', (REPO_ROOT / (name.replace(".", "/") + ".py")).read_text())

    def test_the_helpers_it_names_are_defined_where_it_says(self):
        self.assertIn("def silent_launch(", (REPO_ROOT / "src/simvltanea/browser/silent_browser.py").read_text())
        self.assertIn("function silentLaunch(", (REPO_ROOT / "src/simvltanea/browser/silent_browser.js").read_text())
        self.assertIn("def run(", (REPO_ROOT / "src/simvltanea/subprocess_retry.py").read_text())

    def test_the_claude_file_imports_the_entry_file_and_holds_no_notes_of_its_own(self):
        lines = [line.strip() for line in CLAUDE.read_text().splitlines() if line.strip()]
        self.assertIn("@AGENTS.md", lines)
        self.assertLessEqual(len(lines), 3)

    def test_the_entry_file_stays_a_short_map(self):
        self.assertLessEqual(len(AGENTS.read_text().splitlines()), MAX_LINES)

    def test_both_files_are_approved_root_files(self):
        policy = tomllib.loads((REPO_ROOT / "src/simvltanea/layout.toml").read_text())["policy"]
        self.assertIn("AGENTS.md", policy["approved_root_files"])
        self.assertIn("CLAUDE.md", policy["approved_root_files"])


if __name__ == "__main__":
    unittest.main()
