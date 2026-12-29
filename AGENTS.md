# SIMVLTANEA: notes for coding agents

Independent Loop Compositor: N video loops share one screen, each on its own clock. A Python package
(`src/simvltanea`, Python 3.12 or newer) compiles compositions, a browser Studio plays them, and the tools
under `tools/` render, verify and publish. The live Studio is <https://loop-compositor-studio.pages.dev/>.

Every agent starts here. `CLAUDE.md` only imports this file, so project notes live in one place. Keep this
file a short map: a new rule goes in the document that owns the subject, with a pointer below.

## Rules that fail a pull request

- Never commit to `main`. Work on `work/<lane>/<short-intent>` or
  `feat|fix|chore|docs|test|hotfix/<short-intent>`, one worktree per branch and one intention per pull
  request, with a linked issue.
- The layout is a contract. Root files and folders are fixed by `src/simvltanea/layout.toml`; a new script
  goes under `tools/` or `src/simvltanea/`. A file in an unapproved place fails the structure gate.
- Generated output goes under `var/` and is never committed. The few generated files that are tracked, such as
  `src/simvltanea/browser/terms.json`, are registered source exceptions: `docs/governance/STRUCTURE.md` lists
  them and the command that regenerates each, and a change to their source must regenerate them.
- Every Playwright launch goes through a helper in `src/simvltanea/browser/silent_browser.py` (`silent_launch`,
  `silent_launch_persistent_context`) or `src/simvltanea/browser/silent_browser.js` (`silentLaunch`,
  `silentLaunchPersistentContext`). Nothing here may make sound on the host, and a lint fails a launch that
  skips them.
- A test that spawns a render, an ffmpeg or ffprobe decode, or a node fixture runs it through
  `simvltanea.subprocess_retry.run`.
- Names: Python and JavaScript files in snake_case; Markdown in SCREAMING_SNAKE_CASE or kebab-case; folders
  in kebab-case, snake_case under `src/`.

## Before opening a pull request

```bash
python3 -m tools.verification.sync_layout
python3 -m tools.verification.verify_repository_structure   # prints "repository structure ok"
ls-lint --config config/lint/ls-lint.yml
python3 -m pytest -q
python3 -m tools.verification.verify_local_lifecycle        # prints "local lifecycle ok"
python3 -m tools.verification.verify_editions               # prints "edition presets ok"
```

Install the test dependencies with `python3 -m pip install -c constraints/verification.txt -e ".[verification]"`.
Lint changed Markdown with the pinned command in `.github/CONTRIBUTING.md`.

## Read when

- Branches, lanes, merging -> `docs/governance/BRANCHES.md`
- Adding, moving or renaming a file or folder -> `docs/governance/STRUCTURE.md`, `docs/governance/LAYOUT.md`,
  `docs/governance/NAMING.md`
- Writing or running tests -> `tests/README.md`, `docs/governance/TEST_CHILD_PROCESSES.md`
- Anything that opens a browser -> `docs/governance/SILENT_BROWSERS.md`
- Running a tool -> `tools/README.md`
- What the project is and how it got here -> `docs/README.md`, `docs/STORY.md`, `docs/PROCESS.md`
- Launch state and what only the owner can do -> `docs/LAUNCH.md`
- Whether CI is green right now -> `docs/governance/STATUS.md`, which says how to read live data
- Setup, the full verify list, generated folders -> `.github/CONTRIBUTING.md`
