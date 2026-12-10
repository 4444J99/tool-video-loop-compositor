"""Validate the ready-to-copy Windows and macOS GitHub Actions workflows."""

from __future__ import annotations

import importlib.util
from pathlib import Path
import re
import shlex
import tomllib
import unittest

import yaml


ROOT = Path(__file__).resolve().parents[2]
WINDOWS_WORKFLOW = ROOT / "docs/ci/windows-ci.yml"
MAC_WORKFLOW = ROOT / "docs/ci/mac-swift-ci.yml"
WINDOWS_GUIDE = ROOT / "docs/authoring/WINDOWS_AND_MAC.md"


def _load(path: Path) -> dict:
    document = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(document, dict):
        raise AssertionError(f"{path.relative_to(ROOT)} is not a YAML mapping")
    return document


def _guide_windows_job() -> dict:
    guide = WINDOWS_GUIDE.read_text(encoding="utf-8")
    section = guide.split("### Windows job", 1)[1].split(
        "## Run the checks on a Windows PC with one command", 1
    )[0]
    match = re.search(r"```yaml\n(?P<job>.*?)\n```", section, re.DOTALL)
    if match is None:
        raise AssertionError("the Windows guide has no YAML job")
    embedded = yaml.safe_load("jobs:\n" + match.group("job"))
    return embedded["jobs"]["windows-playback"]


class ReadyMadeCIWorkflowTests(unittest.TestCase):
    def test_workflows_are_yaml_with_expected_runner_labels(self):
        windows = _load(WINDOWS_WORKFLOW)
        mac = _load(MAC_WORKFLOW)
        self.assertEqual(windows["jobs"]["windows-playback"]["runs-on"], "windows-2025")
        self.assertEqual(mac["jobs"]["mac-swift-tests"]["runs-on"], "macos-15")

    def test_installed_windows_workflow_matches_the_reference_copy(self):
        installed = ROOT / ".github/workflows/windows.yml"
        self.assertEqual(_load(installed), _load(WINDOWS_WORKFLOW))

    def test_windows_guide_job_is_the_ready_made_workflow_job(self):
        expected = _load(WINDOWS_WORKFLOW)["jobs"]["windows-playback"]
        self.assertEqual(_guide_windows_job(), expected)

    def test_repository_commands_refer_to_importable_modules_and_present_paths(self):
        workflows = (_load(WINDOWS_WORKFLOW), _load(MAC_WORKFLOW))
        commands = [
            step["run"]
            for workflow in workflows
            for job in workflow["jobs"].values()
            for step in job["steps"]
            if "run" in step
        ]

        modules: set[str] = set()
        repository_paths: set[str] = set()
        for command in commands:
            for line in command.splitlines():
                tokens = shlex.split(line, posix=False)
                if "-m" in tokens:
                    modules.add(tokens[tokens.index("-m") + 1].strip("'\""))
                repository_paths.update(
                    token.strip("'\"")
                    for token in tokens
                    if token.strip("'\"").startswith(("tests/", "tools/"))
                )

        self.assertEqual(modules, {"pip", "playwright", "pytest"})
        project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
        verification = project["project"]["optional-dependencies"]["verification"]
        declared = {re.split(r"[<>=!~]", dependency, maxsplit=1)[0].lower() for dependency in verification}
        for module in modules:
            self.assertTrue(
                importlib.util.find_spec(module) is not None or module.lower() in declared,
                f"module is neither importable nor a verification dependency: {module}",
            )
        for relative in repository_paths:
            self.assertTrue((ROOT / relative).exists(), f"workflow path does not exist: {relative}")

        mac_command = commands[-1]
        self.assertIn("cd tools/mac-app", mac_command)
        self.assertTrue((ROOT / "tools/mac-app/Package.swift").is_file())
        package = (ROOT / "tools/mac-app/Package.swift").read_text(encoding="utf-8")
        self.assertIn('name: "simv-tests"', package)


if __name__ == "__main__":
    unittest.main()
