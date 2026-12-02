"""Tests for ``python -m tools.verification.windows_check``: prerequisites, receipt, verification and the guide.

Most tests replace the slow parts (the browser launch, ``doctor`` and the three pytest children) with fixed
stand-ins so they can look at exactly what the command prints and writes. Where the platform matters (the remedies
it prints, the user folder it must keep out of the receipt) ``IS_WINDOWS`` is patched to Windows and Windows-form
paths and environment variables are supplied, so the Windows rules run on Linux and macOS too.

``GuideStepsTests`` runs the steps in docs/authoring/WINDOWS_AND_MAC.md for real, in a fresh clone of this
checkout, and verifies the receipt they produce.
"""
from __future__ import annotations

import io
import json
import os
import re
import shlex
import shutil
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

from simvltanea import subprocess_retry as retry
from tools.paths import REPO_ROOT, WORK_DIR
from tools.verification import launch_checklist, windows_check as wc

GUIDE = REPO_ROOT / "docs" / "authoring" / "WINDOWS_AND_MAC.md"
SECTION = "Run the checks on a Windows PC with one command"
CLONE_URL = "https://github.com/4444J99/tool-video-loop-compositor.git"
BROWSER = {"engine": "chromium", "version": "141.0.7390.37"}
WINDOWS_ENV = {"USERPROFILE": r"C:\Users\Ada Lovelace", "HOMEPATH": r"\Users\Ada Lovelace",
               "USERNAME": "adalovelace", "COMPUTERNAME": "ADA-DESKTOP"}


def head_commit() -> str:
    return retry.run(["git", "rev-parse", "HEAD"], cwd=REPO_ROOT, check=True, capture_output=True, text=True,
                     encoding="utf-8", timeout=60).stdout.strip()


def doctor_ok() -> list[dict]:
    return [{"id": name, "required": True, "status": "ok", "detail": f"/usr/bin/{name}", "remedy": ""}
            for name in ("python", "ffmpeg", "ffprobe", "encoder-libx264", "encoder-aac", "workspace")]


def passing_runner(seconds: float = 1.5):
    def runner(check, logs):
        return ({"path": check.path, "exit_status": 0, "result": "passed", "tests": 7, "failures": 0,
                 "errors": 0, "skipped": 0}, seconds)
    return runner


def facts() -> dict[str, str]:
    return {"system": "Windows", "release": "11", "version": "10.0.26100", "machine": "AMD64"}


class VarScratch(unittest.TestCase):
    """A folder under var/work for receipts (the command refuses to write outside var/)."""

    def setUp(self):
        WORK_DIR.mkdir(parents=True, exist_ok=True)
        self.scratch = Path(tempfile.mkdtemp(prefix="windows check é ", dir=WORK_DIR)).resolve()
        self.addCleanup(shutil.rmtree, self.scratch, True)

    def run_command(self, output: Path, **overrides) -> tuple[int, list[str]]:
        lines: list[str] = []
        options = {"browser_probe": lambda: dict(BROWSER), "run_doctor": doctor_ok,
                   "check_runner": passing_runner(), "echo": lines.append}
        options.update(overrides)
        with mock.patch.object(wc, "check_git", return_value=([wc.Prerequisite("git", True, "commit")],
                                                               head_commit())), \
                mock.patch.object(wc, "system_facts", facts), \
                mock.patch.object(wc, "tool_banner", lambda name: f"{name} version 7.1-full_build-www.gyan.dev"):
            status = wc.run(output, **options)
        return status, lines


class PrerequisiteTests(VarScratch):
    def test_every_missing_prerequisite_is_one_line_and_nothing_runs(self):
        def broken_doctor():
            return [
                {"id": "python", "required": True, "status": "ok", "detail": "3.12.4", "remedy": ""},
                {"id": "ffmpeg", "required": True, "status": "fail", "detail": "not found on PATH", "remedy": "x"},
                {"id": "ffprobe", "required": True, "status": "fail", "detail": "not found on PATH", "remedy": "x"},
                {"id": "encoder-libx264", "required": True, "status": "fail",
                 "detail": "ffmpeg is unavailable, so encoders cannot be listed\nsecond line", "remedy": "x"},
                {"id": "shared-engine", "required": False, "status": "info", "detail": "absent", "remedy": "y"},
            ]

        def no_browser():
            raise RuntimeError("Installed Chromium/Chrome is required\nTraceback (most recent call last):")

        ran = []
        output = self.scratch / "receipt.json"
        with mock.patch.object(wc, "IS_WINDOWS", True), \
                mock.patch.object(wc, "check_python", lambda: wc.Prerequisite(
                    "python", False, "Python 3.11.9", wc.remedy("python"))), \
                mock.patch.object(wc, "check_pytest", lambda: wc.Prerequisite(
                    "pytest", False, "pytest is not installed", wc.remedy("pytest"))):
            status, lines = self.run_command(output, run_doctor=broken_doctor, browser_probe=no_browser,
                                             check_runner=lambda check, logs: ran.append(check))
        self.assertEqual(status, 1)
        self.assertEqual(ran, [], "no check runs while a prerequisite is missing")
        self.assertFalse(output.exists(), "no receipt is written while a prerequisite is missing")
        failed = [line for line in lines if line.startswith("FAIL")]
        self.assertEqual([line.split(":")[0] for line in failed],
                         ["FAIL  python", "FAIL  ffmpeg", "FAIL  ffprobe", "FAIL  encoder-libx264",
                          "FAIL  pytest", "FAIL  browser"])
        for line in lines:
            self.assertNotIn("\n", line)
            self.assertNotIn("Traceback", line)
        self.assertEqual(lines[-1], "6 prerequisite(s) missing; no check was run and no receipt was written")
        by_id = {line.split(":")[0].split()[-1]: line for line in failed}
        self.assertIn("winget install Gyan.FFmpeg", by_id["ffmpeg"])
        self.assertIn("py -3 -m playwright install chromium", by_id["browser"])
        self.assertIn('py -3 -m pip install -e ".[verification]"', by_id["pytest"])
        self.assertIn("python.org", by_id["python"])
        self.assertNotIn("shared-engine", "\n".join(lines), "optional doctor checks are not prerequisites")

    def test_remedies_follow_the_platform(self):
        self.assertIn("winget install Git.Git", wc.remedy("git", windows=True))
        self.assertIn("apt install git", wc.remedy("git", windows=False))
        self.assertIn("python3 -m playwright", wc.remedy("browser", windows=False))
        with mock.patch.object(wc, "IS_WINDOWS", True):
            self.assertEqual(wc.python_command(), "py -3")

    def test_python_version_gate(self):
        self.assertFalse(wc.check_python((3, 11, 9)).ok)
        self.assertTrue(wc.check_python((3, 12, 0)).ok)
        self.assertEqual(wc.check_python((3, 11, 9)).detail, "Python 3.11.9")

    def test_missing_git_and_a_changed_checkout_are_named(self):
        with mock.patch.object(wc.shutil, "which", return_value=None):
            found, commit = wc.check_git()
        self.assertEqual((found[0].id, found[0].ok, commit), ("git", False, ""))
        with tempfile.TemporaryDirectory(prefix="not a checkout ") as folder:
            with mock.patch.object(wc, "REPO_ROOT", Path(folder)):
                found, commit = wc.check_git()
        self.assertEqual((found[0].id, found[0].ok, commit), ("checkout", False, ""))
        self.assertIn("downloaded zip", found[0].line())
        with tempfile.TemporaryDirectory(prefix="changed checkout ") as folder:
            root = Path(folder)
            for command in (["init", "-q"], ["-c", "user.name=t", "-c", "user.email=t@example.invalid",
                                             "commit", "-q", "--allow-empty", "-m", "start"]):
                retry.run(["git", *command], cwd=root, check=True, capture_output=True, timeout=60)
            (root / "tracked.txt").write_text("one\n", encoding="utf-8")
            retry.run(["git", "add", "tracked.txt"], cwd=root, check=True, capture_output=True, timeout=60)
            with mock.patch.object(wc, "REPO_ROOT", root):
                found, commit = wc.check_git()
        self.assertRegex(commit, r"^[0-9a-f]{40}$")
        self.assertEqual([(item.id, item.ok) for item in found], [("git", True), ("checkout", False)])
        self.assertIn("1 tracked file(s) changed", found[1].line())

    def test_the_browser_named_is_the_one_the_playback_check_uses(self):
        # Codex review of #256: tests/test_cross_platform_playback.py resolves its browser with
        # simvltanea.browser.test_browser_runtime.browser_executable (which knows the macOS applications);
        # the prerequisite and the version in the receipt must come from the same resolver.
        from playwright import sync_api
        from simvltanea.browser import test_browser_runtime

        launched = []

        class Browser:
            version = "131.0.0.0"
            browser_type = mock.Mock()
            browser_type.name = "chromium"

            def close(self):
                pass

        class Playwright:
            chromium = object()

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

        def launch(engine, **options):
            launched.append(options["executable_path"])
            return Browser()

        with mock.patch.object(test_browser_runtime, "browser_executable", lambda: "/Applications/Chrome"), \
                mock.patch.object(sync_api, "sync_playwright", Playwright), \
                mock.patch("simvltanea.browser.silent_launch", launch):
            facts = wc.browser_version()
        self.assertEqual(launched, ["/Applications/Chrome"])
        self.assertIn("131.0.0.0", json.dumps(facts))

    def test_browser_failure_is_one_line(self):
        def explode():
            raise RuntimeError("first line\nsecond line")
        found, browser = wc.check_browser(explode)
        self.assertFalse(found.ok)
        self.assertEqual(browser, {})
        self.assertIn("(first line)", found.line())
        self.assertNotIn("\n", found.line())


class ReceiptTests(VarScratch):
    def test_receipt_shape(self):
        output = self.scratch / "receipt.json"
        status, lines = self.run_command(output)
        self.assertEqual(status, 0, lines)
        self.assertTrue(lines[-1].startswith("all 3 checks passed; receipt written to var/"), lines[-1])
        receipt = json.loads(output.read_text(encoding="utf-8"))
        self.assertEqual(set(receipt), {"body", "digest", "timings"})
        body = receipt["body"]
        self.assertEqual(set(body), {"schema", "commit", "tree_clean", "os", "python", "ffmpeg", "ffprobe",
                                     "browser", "packages", "checks", "passed"})
        self.assertEqual(body["schema"], wc.SCHEMA)
        self.assertEqual(body["commit"], head_commit())
        self.assertEqual(body["os"], facts())
        self.assertEqual(body["browser"], BROWSER)
        self.assertEqual(set(body["python"]), {"implementation", "version"})
        self.assertEqual(set(body["packages"]), {"playwright", "pytest"})
        self.assertEqual(list(body["checks"]), sorted(check.id for check in wc.CHECKS))
        self.assertEqual({entry["path"] for entry in body["checks"].values()},
                         {"tests/test_cross_platform_playback.py", "tests/test_cross_platform_paths.py",
                          "tests/test_platform_portability.py"})
        self.assertIs(body["passed"], True)
        self.assertEqual(receipt["digest"], wc.digest(body))
        self.assertEqual(set(receipt["timings"]),
                         {"prerequisites", "total", *(check.id for check in wc.CHECKS)})
        self.assertEqual(receipt["timings"]["paths"], 1.5)

    def test_checks_named_in_the_guide(self):
        text = GUIDE.read_text(encoding="utf-8")
        checks_section = re.search(r"^## Checks on every system\n(.*?)^### ", text, re.M | re.S).group(1)
        named = re.findall(r"tests/test_[\w]+\.py", checks_section)
        self.assertEqual(named, [check.path for check in wc.CHECKS])

    def test_same_inputs_same_bytes_apart_from_timings(self):
        first, second = self.scratch / "first.json", self.scratch / "second.json"
        self.assertEqual(self.run_command(first, check_runner=passing_runner(1.25))[0], 0)
        self.assertEqual(self.run_command(second, check_runner=passing_runner(9.5))[0], 0)
        one = json.loads(first.read_text(encoding="utf-8"))
        two = json.loads(second.read_text(encoding="utf-8"))
        self.assertNotEqual(one["timings"], two["timings"])
        self.assertEqual(wc.canonical(one["body"]), wc.canonical(two["body"]))
        self.assertEqual(one["digest"], two["digest"])
        one["timings"] = two["timings"] = {}
        self.assertEqual(wc.render(one), wc.render(two))
        text = first.read_text(encoding="utf-8")
        self.assertEqual(text, json.dumps(json.loads(text), indent=2, sort_keys=True, ensure_ascii=False) + "\n",
                         "keys are sorted and the layout is fixed")
        self.assertNotIn("\r", text)

    def test_a_failed_check_is_recorded_and_exits_1(self):
        def runner(check, logs):
            entry, seconds = passing_runner()(check, logs)
            if check.id == "paths":
                entry.update(result="failed", exit_status=1, failures=2)
            return entry, seconds
        output = self.scratch / "receipt.json"
        status, lines = self.run_command(output, check_runner=runner)
        self.assertEqual(status, 1)
        self.assertIn("FAIL  paths with spaces, accents and drive letters (2 failed, 0 errors, 0 skipped of 7; "
                      "output in var/", "\n".join(lines))
        body = json.loads(output.read_text(encoding="utf-8"))["body"]
        self.assertIs(body["passed"], False)
        with self.assertRaisesRegex(wc.ReceiptError, "not every check passed: paths failed"):
            wc.verify_receipt(output)

    def test_output_outside_var_is_refused(self):
        with tempfile.TemporaryDirectory() as folder:
            status, lines = self.run_command(Path(folder) / "receipt.json")
        self.assertEqual(status, 1)
        self.assertTrue(lines[0].startswith("FAIL  output: the receipt must stay inside"), lines)


class PersonalDataTests(VarScratch):
    def windows_markers(self) -> dict[str, set[str]]:
        return wc.personal_markers(windows=True, environ=WINDOWS_ENV)

    def test_windows_markers_cover_both_separators(self):
        markers = self.windows_markers()
        self.assertIn("adalovelace", markers["user name"])
        self.assertIn("Ada Lovelace", markers["user name"], "the home folder's name counts as the user's name")
        self.assertIn("ADA-DESKTOP", markers["host name"])
        self.assertTrue({r"C:\Users\Ada Lovelace", "C:/Users/Ada Lovelace"} <= markers["home folder"])

    def test_receipt_holds_no_user_host_or_home(self):
        output = self.scratch / "receipt.json"
        with mock.patch.dict(os.environ, WINDOWS_ENV), mock.patch.object(wc, "IS_WINDOWS", True):
            status, lines = self.run_command(output)
            markers = wc.personal_markers()
        self.assertEqual(status, 0, lines)
        text = output.read_text(encoding="utf-8")
        self.assertEqual(wc.personal_data(text, markers), [])
        self.assertEqual(wc.personal_data(text, wc.personal_markers(windows=False)), [])
        for value in ("Lovelace", "adalovelace", "ADA-DESKTOP", "Users", str(Path.home()), str(REPO_ROOT),
                      str(self.scratch)):
            self.assertNotIn(value.casefold(), text.casefold())

    def test_a_receipt_that_would_hold_personal_data_is_not_written(self):
        output = self.scratch / "receipt.json"
        leaky = dict(facts(), version="10.0.26100 on ADA-DESKTOP")
        with mock.patch.dict(os.environ, WINDOWS_ENV), mock.patch.object(wc, "IS_WINDOWS", True), \
                mock.patch.object(wc, "check_git", return_value=([], head_commit())), \
                mock.patch.object(wc, "system_facts", lambda: leaky):
            lines: list[str] = []
            status = wc.run(output, browser_probe=lambda: dict(BROWSER), run_doctor=doctor_ok,
                            check_runner=passing_runner(), echo=lines.append)
        self.assertEqual(status, 1)
        self.assertEqual(lines[-1], "FAIL  receipt: the receipt would contain this computer's host name; "
                                    "nothing was written")
        self.assertFalse(output.exists())

    def test_personal_data_in_any_spelling(self):
        markers = self.windows_markers()
        for text, kind in (
                (r'"C:\\Users\\Ada Lovelace\\repo"', "home folder"),
                ('"c:/users/ada lovelace/repo"', "home folder"),
                ('"built by adalovelace"', "user name"),
                ('"ada-desktop"', "host name"),
                (r'"D:\\Users\\someone\\x"', "a path in a user folder"),
                ('"/home/someone/repo"', "a path in a user folder"),
                ('"/Users/someone/repo"', "a path in a user folder")):
            with self.subTest(text=text):
                self.assertIn(kind, wc.personal_data(text, markers))
        self.assertEqual(wc.personal_data('"adalovelaces" "ada-desktops" "C:/Program Files/x"', markers), [])


class VerifyReceiptTests(VarScratch):
    def write(self, body: dict, digest: str | None = None, name: str = "receipt.json") -> Path:
        receipt = wc.make_receipt(body, {"total": 2.0})
        if digest is not None:
            receipt["digest"] = digest
        path = self.scratch / name
        path.write_text(wc.render(receipt), encoding="utf-8")
        return path

    def good_body(self) -> dict:
        output = self.scratch / "made.json"
        self.assertEqual(self.run_command(output)[0], 0)
        return json.loads(output.read_text(encoding="utf-8"))["body"]

    def test_a_good_receipt_is_accepted(self):
        path = self.write(self.good_body())
        line = wc.verify_receipt(path)
        self.assertEqual(line, f"receipt ok: 3 of 3 checks passed on Windows 11 (10.0.26100) at commit "
                               f"{head_commit()[:12]}")
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(wc.main(["--verify-receipt", str(path)]), 0)
        self.assertEqual(out.getvalue(), line + "\n")

    def test_a_tampered_receipt_is_refused(self):
        body = self.good_body()
        honest = wc.digest(body)
        cases = {}
        changed = json.loads(json.dumps(body))
        changed["checks"]["paths"]["failures"] = 0
        changed["checks"]["paths"]["tests"] = 99
        cases["body edited"] = (self.write(changed, digest=honest, name="edited.json"), "digest does not match")
        cases["digest edited"] = (self.write(body, digest="sha256:" + "0" * 64, name="digest.json"),
                                  "digest does not match")
        cases["malformed digest"] = (self.write(body, digest="md5:1", name="malformed.json"), "malformed")
        unknown = dict(body, commit="0123456789abcdef0123456789abcdef01234567")
        cases["unknown commit"] = (self.write(unknown, name="unknown.json"), "commit 0123456789ab is not in")
        short = dict(body, commit=body["commit"][:12])
        cases["short commit"] = (self.write(short, name="short.json"), "does not name a full commit")
        dirty = dict(body, tree_clean=False)
        cases["changed checkout"] = (self.write(dirty, name="dirty.json"), "changed files")
        failing = json.loads(json.dumps(body))
        failing["checks"]["studio-playback"]["result"] = "failed"
        cases["failed check"] = (self.write(failing, name="failing.json"), "studio-playback failed")
        missing = json.loads(json.dumps(body))
        del missing["checks"]["portability"]
        cases["missing check"] = (self.write(missing, name="missing.json"), "exactly the three")
        other = dict(body, schema="something/v9")
        cases["schema"] = (self.write(other, name="schema.json"), "schema")
        extra = self.scratch / "extra.json"
        extra.write_text(json.dumps({**wc.make_receipt(body, {}), "note": "x"}), encoding="utf-8")
        cases["extra key"] = (extra, "exactly body, digest and timings")
        garbage = self.scratch / "garbage.json"
        garbage.write_text("{not json", encoding="utf-8")
        cases["not json"] = (garbage, "not readable JSON")
        cases["no file"] = (self.scratch / "absent.json", "no receipt at")
        for name, (path, message) in cases.items():
            with self.subTest(case=name):
                with self.assertRaises(wc.ReceiptError) as caught:
                    wc.verify_receipt(path)
                self.assertIn(message, str(caught.exception))
                out = io.StringIO()
                with redirect_stdout(out):
                    self.assertEqual(wc.main(["--verify-receipt", str(path)]), 1)
                self.assertEqual(out.getvalue().count("\n"), 1, out.getvalue())
                self.assertTrue(out.getvalue().startswith("receipt refused: "))

    def test_timings_are_not_covered_by_the_digest(self):
        path = self.write(self.good_body())
        receipt = json.loads(path.read_text(encoding="utf-8"))
        receipt["timings"]["total"] = 123.0
        path.write_text(wc.render(receipt), encoding="utf-8")
        self.assertTrue(wc.verify_receipt(path).startswith("receipt ok"))


class RunCheckTests(unittest.TestCase):
    """``run_check`` against tiny pytest files: a skip is not a pass."""

    def check_in(self, source: str) -> dict:
        with tempfile.TemporaryDirectory(prefix="run check é ") as folder:
            root = Path(folder)
            (root / "test_tiny.py").write_text(source, encoding="utf-8")
            entry, seconds = wc.run_check(wc.Check("tiny", "tiny", "test_tiny.py"), root / "logs", root=root)
            self.assertGreaterEqual(seconds, 0)
            self.assertTrue((root / "logs" / "tiny.log").is_file())
        return entry

    def test_pass_fail_and_skip(self):
        passed = self.check_in("def test_one():\n    assert True\n\ndef test_two():\n    assert 1 + 1 == 2\n")
        self.assertEqual(passed, {"path": "test_tiny.py", "exit_status": 0, "result": "passed", "tests": 2,
                                  "failures": 0, "errors": 0, "skipped": 0})
        failed = self.check_in("def test_one():\n    assert False\n")
        self.assertEqual((failed["result"], failed["failures"], failed["exit_status"]), ("failed", 1, 1))
        skipped = self.check_in("import pytest\n\ndef test_one():\n    pytest.skip('no browser')\n")
        self.assertEqual((skipped["result"], skipped["skipped"], skipped["exit_status"]), ("failed", 1, 0))

    def test_an_inherited_selection_cannot_shrink_the_run(self):
        # Codex review of #256: a -k in PYTEST_ADDOPTS would deselect the failing test (deselected tests are not
        # skips in JUnit) and record a pass. The child runs every test in the file whatever the caller set.
        with mock.patch.dict(os.environ, {"PYTEST_ADDOPTS": "-k test_one"}):
            entry = self.check_in("def test_one():\n    assert True\n\ndef test_two():\n    assert False\n")
        self.assertEqual((entry["result"], entry["tests"], entry["failures"]), ("failed", 2, 1))

    def test_junit_counts_reads_both_report_shapes(self):
        with tempfile.TemporaryDirectory() as folder:
            report = Path(folder) / "junit.xml"
            report.write_text('<testsuites><testsuite tests="3" failures="1" errors="0" skipped="1"/>'
                              '<testsuite tests="2" failures="0" errors="1" skipped="0"/></testsuites>',
                              encoding="utf-8")
            self.assertEqual(wc.junit_counts(report), {"tests": 5, "failures": 1, "errors": 1, "skipped": 1})
            report.write_text('<testsuite tests="4" failures="0" errors="0" skipped="0"/>', encoding="utf-8")
            self.assertEqual(wc.junit_counts(report)["tests"], 4)
            self.assertEqual(wc.junit_counts(Path(folder) / "absent.xml")["tests"], 0)


class LaunchChecklistTests(unittest.TestCase):
    def test_windows_ask_names_the_command(self):
        asks = {ask.key: ask for group in launch_checklist.GROUPS for ask in group.asks}
        owner = asks["windows-and-mac"].owner
        self.assertIn("py -3 -m tools.verification.windows_check", owner)
        self.assertIn("--verify-receipt", owner)
        self.assertIn("#167", owner)
        self.assertIn("py -3 -m tools.verification.windows_check",
                      (REPO_ROOT / "docs" / "LAUNCH.md").read_text(encoding="utf-8"))


def guide_steps() -> list[tuple[str, list[str]]]:
    text = GUIDE.read_text(encoding="utf-8")
    match = re.search(rf"^## {re.escape(SECTION)}\n(.*?)(?=^## |\Z)", text, re.M | re.S)
    if not match:
        raise AssertionError(f"WINDOWS_AND_MAC.md has no section {SECTION!r}")
    blocks = re.findall(r"^[ ]*```(\w*)\n(.*?)^[ ]*```$", match.group(1), re.M | re.S)
    return [(lang, [line.strip() for line in body.splitlines() if line.strip()]) for lang, body in blocks]


class GuideStepsTests(unittest.TestCase):
    """The guide's PowerShell steps, run in a fresh clone of this checkout.

    Substituted, and nothing else: ``winget install`` is not run (it needs Windows and installs system software);
    the test checks that the tool it installs is on ``PATH`` instead. The clone URL is this checkout, so a pull
    request tests its own commit. ``pip install`` and ``playwright install`` are not run, because this interpreter
    already has the package's checks installed and the command's own prerequisites confirm it; ``py -3`` is this
    interpreter. On Linux and macOS the receipt path is given with ``/``.
    """

    @classmethod
    def setUpClass(cls):
        cls.steps = guide_steps()
        cls._directory = tempfile.TemporaryDirectory(prefix="windows guide é ")
        cls.addClassCleanup(cls._directory.cleanup)
        cls.cwd = Path(cls._directory.name).resolve()
        cls.environment = {key: value for key, value in os.environ.items() if key != "PYTHONPATH"}
        cls.environment["PYTHONUTF8"] = "1"
        cls.done: dict[str, object] = {}
        for lang, lines in cls.steps:
            assert lang == "powershell", f"the Windows steps are PowerShell, not {lang!r}"
            for line in lines:
                cls.done[line] = cls.execute(line)

    @classmethod
    def execute(cls, line: str):
        words = shlex.split(line.replace("\\", "/") if os.name != "nt" else line, posix=os.name != "nt")
        if words[:2] == ["winget", "install"]:
            tool = {"Git.Git": "git", "Gyan.FFmpeg": "ffmpeg"}[words[2]]
            if shutil.which(tool) is None:
                raise AssertionError(f"{tool} must be on PATH, as `{line}` installs it")
            return None
        if words[:2] == ["git", "clone"]:
            if words[2] != CLONE_URL:
                raise AssertionError(f"the guide clones {words[2]}, not this repository")
            retry.run(["git", "clone", "--quiet", "--no-hardlinks", str(REPO_ROOT), "tool-video-loop-compositor"],
                      cwd=cls.cwd, check=True, capture_output=True, timeout=600)
            return None
        if words[0] == "cd":
            cls.cwd = (cls.cwd / words[1]).resolve()
            if not cls.cwd.is_dir():
                raise AssertionError(f"`{line}`: no folder {cls.cwd}")
            return None
        if words[:2] != ["py", "-3"]:
            raise AssertionError(f"the guide runs `{line}`, which this test does not know how to run")
        if words[2:4] in (["-m", "pip"], ["-m", "playwright"]):
            return None
        return retry.run([sys.executable, *words[2:]], cwd=cls.cwd, env=cls.environment, capture_output=True,
                         text=True, encoding="utf-8", errors="replace", timeout=1800)

    def runs(self) -> dict[str, object]:
        return {line: done for line, done in self.done.items() if "tools.verification.windows_check" in line}

    def test_guide_runs_the_command_then_verifies_its_receipt(self):
        lines = list(self.runs())
        self.assertEqual(len(lines), 2, lines)
        self.assertEqual(lines[0], "py -3 -m tools.verification.windows_check")
        self.assertEqual(lines[1], r"py -3 -m tools.verification.windows_check --verify-receipt "
                                   r"var\proofs\windows-check\receipt.json")
        for line, done in self.runs().items():
            with self.subTest(line=line):
                self.assertEqual(done.returncode, 0, done.stdout[-3000:] + done.stderr[-3000:])
                self.assertNotIn("Traceback", done.stdout + done.stderr)
        run, verify = (done.stdout for done in self.runs().values())
        self.assertEqual([line.split()[0] for line in run.splitlines()][-4:], ["PASS", "PASS", "PASS", "all"])
        self.assertTrue(verify.startswith("receipt ok: 3 of 3 checks passed"), verify)

    def test_receipt_from_the_clone_verifies_here_and_holds_nothing_personal(self):
        receipt = self.cwd / "var" / "proofs" / "windows-check" / "receipt.json"
        self.assertTrue(receipt.is_file())
        self.assertTrue(wc.verify_receipt(receipt).startswith("receipt ok"))
        text = receipt.read_text(encoding="utf-8")
        self.assertEqual(wc.personal_data(text), [])
        self.assertNotIn(str(self.cwd), text)
        self.assertNotIn(self.cwd.as_posix(), text)
        body = json.loads(text)["body"]
        self.assertEqual(body["commit"], head_commit())
        for check in wc.CHECKS:
            self.assertTrue((receipt.parent / "logs" / f"{check.id}.log").is_file())

    def test_guide_names_the_receipt_place_and_the_launch_checklist(self):
        text = GUIDE.read_text(encoding="utf-8")
        self.assertIn("issues/167", text)
        self.assertIn("var\\proofs\\windows-check\\receipt.json", text)
        self.assertIn("(#run-the-checks-on-a-windows-pc-with-one-command)", text)


if __name__ == "__main__":
    unittest.main()
