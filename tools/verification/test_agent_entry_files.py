"""The agent entry files stay true: what they name exists, and one file holds the notes."""
import re
import tomllib
import unittest

from tools.paths import REPO_ROOT

AGENTS = REPO_ROOT / "AGENTS.md"
CLAUDE = REPO_ROOT / "CLAUDE.md"
# An entry file is loaded into every session of every agent, so it is a map, not a manual.
MAX_LINES = 60
# The whole of CLAUDE.md. It imports the notes and says so; an instruction of its own would be a second copy
# that can contradict the first, so any other wording has to be changed here as well.
CLAUDE_TEXT = (
    "# CLAUDE.md\n"
    "\n"
    "Claude Code starts from this file; other coding agents start from `AGENTS.md`. "
    "The notes live there, in one place.\n"
    "\n"
    "@AGENTS.md\n"
)
_CODE_SPAN = re.compile(r"`([^`\n]+)`")
_FENCE = re.compile(r"^```\w*\n(.*?)^```", re.MULTILINE | re.DOTALL)
_MODULE = re.compile(r"python3 -m ([\w.]+)")
_PRINTS = re.compile(r'python3 -m ([\w.]+)\s+# prints "([^"]+)"')
# `path/to/file.py` (`one_helper`, `another_helper`)
_HELPERS = re.compile(r"`([^`\s]+\.(?:py|js))`\s+\(((?:`\w+`,?\s*)+)\)")
_DOTTED = re.compile(r"`(simvltanea(?:\.\w+)+)`")
_NOT_OURS = {"pytest", "pip"}
_FILE_ENDINGS = (".md", ".toml", ".txt", ".yml", ".json", ".py", ".js")


def named_paths(text):
    """Repository paths named in code, alone or as an argument of a command.

    Inline code spans and fenced blocks are read one word at a time. A word is a path when it has a slash or a
    file ending. Placeholders (`<lane>`), alternations (`feat|fix`), options, extras and URLs are left out.
    """
    paths = []
    for code in _CODE_SPAN.findall(_FENCE.sub("", text)) + _FENCE.findall(text):
        for word in code.split():
            word = word.strip("\"'(),;")
            if not word or word.startswith(("-", "#", "http")) or any(mark in word for mark in "<|[@"):
                continue
            if "/" in word or word.endswith(_FILE_ENDINGS):
                paths.append(word.rstrip("/"))
    return paths


class AgentEntryFilesTest(unittest.TestCase):
    def test_every_path_the_entry_file_names_exists(self):
        missing = [path for path in named_paths(AGENTS.read_text()) if not (REPO_ROOT / path).exists()]
        self.assertEqual(missing, [])

    def test_the_path_check_reads_real_paths_and_skips_what_is_not_one(self):
        text = (
            "`docs/README.md` and `var/` and `CLAUDE.md`, but not `main`, `work/<lane>/<short-intent>`, "
            "`feat|fix/<short-intent>`, `simvltanea.subprocess_retry.run` or `python3 -m pytest -q`. "
            'A command names its arguments: `pip install -c constraints/verification.txt -e ".[verification]"`.\n'
            "\n"
            "```bash\n"
            'ls-lint --config config/lint/ls-lint.yml   # prints "ok"\n'
            "```\n"
        )
        self.assertEqual(
            named_paths(text),
            ["docs/README.md", "var", "CLAUDE.md", "constraints/verification.txt", "config/lint/ls-lint.yml"],
        )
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

    def test_every_helper_it_names_is_defined_in_the_file_it_names(self):
        named = [
            (path, name)
            for path, listed in _HELPERS.findall(AGENTS.read_text())
            for name in _CODE_SPAN.findall(listed)
        ]
        self.assertGreaterEqual(len(named), 4)
        for path, name in named:
            with self.subTest(helper=name):
                keyword = "def" if path.endswith(".py") else "function"
                self.assertRegex((REPO_ROOT / path).read_text(), rf"(?m)^(?:async )?{keyword} {re.escape(name)}\(")

    def test_every_dotted_name_it_gives_is_a_module_or_a_function_in_one(self):
        dotted = _DOTTED.findall(AGENTS.read_text())
        self.assertGreaterEqual(len(dotted), 1)
        for name in dotted:
            with self.subTest(name=name):
                if (REPO_ROOT / "src" / (name.replace(".", "/") + ".py")).is_file():
                    continue
                module, _, function = name.rpartition(".")
                source = REPO_ROOT / "src" / (module.replace(".", "/") + ".py")
                self.assertTrue(source.is_file(), f"no module {module}")
                self.assertRegex(source.read_text(), rf"(?m)^(?:async )?def {re.escape(function)}\(")

    def test_the_claude_file_is_the_import_and_nothing_else(self):
        self.assertEqual(CLAUDE.read_text(), CLAUDE_TEXT)
        self.assertIn("@AGENTS.md", CLAUDE_TEXT.splitlines())

    def test_the_entry_file_stays_a_short_map(self):
        self.assertLessEqual(len(AGENTS.read_text().splitlines()), MAX_LINES)

    def test_both_files_are_approved_root_files(self):
        policy = tomllib.loads((REPO_ROOT / "src/simvltanea/layout.toml").read_text())["policy"]
        self.assertIn("AGENTS.md", policy["approved_root_files"])
        self.assertIn("CLAUDE.md", policy["approved_root_files"])


if __name__ == "__main__":
    unittest.main()
