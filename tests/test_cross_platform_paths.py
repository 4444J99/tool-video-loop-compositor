"""Path handling in every command the Windows and macOS guide calls, with Windows separators and drive letters.

Two kinds of proof, and the same file runs on Windows, macOS and Linux:

* Each command named in docs/authoring/WINDOWS_AND_MAC.md runs for real in a child process, on paths inside a
  folder whose name has a space and a non-ASCII letter. Every path is passed in each spelling the platform
  accepts: on Windows that is the native ``C:\\...`` form (drive letter, backslashes), the same path with
  forward slashes and the same path with a lower-case drive letter. On macOS and Linux it is the native form.
* The helpers that turn a path into text (project JSON, an FFmpeg concat list, the missing-FFmpeg message)
  are fed Windows-form paths and Windows error shapes on every platform, so a Linux run still checks what a
  Windows run would meet.

FFmpeg and ffprobe must be on PATH; missing tools fail, nothing skips. See the Windows job described in
docs/authoring/WINDOWS_AND_MAC.md for how to run this file on a Windows runner.
"""
from __future__ import annotations

import errno
import hashlib
import json
import ntpath
import os
import re
import shutil
import subprocess
import sys
import tempfile
import types
import unittest
from simvltanea import subprocess_retry as retry
from pathlib import Path, PureWindowsPath
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
GUIDE = ROOT / "docs/authoring/WINDOWS_AND_MAC.md"
WINDOWS = os.name == "nt"
# Every command the guide runs; test_every_guide_command_is_covered keeps this list and the guide in step.
COVERED = {
    "independent_loop_compositor doctor",
    "independent_loop_compositor render",
    "independent_loop_compositor preview",
    "independent_loop_compositor proxy",
    "tools.media.import_folder",
    "tools.media.export_photos_album",
    "tools.verification.windows_check",
}
PROJECT_PACKAGES = {"independent_loop_compositor", "simvltanea", "tools"}
SPACED = "cross platform café "


def guide_commands() -> set[str]:
    """``-m module [command]`` and ``independent-loop-compositor command`` calls in the guide's code blocks."""
    blocks = re.findall(r"```(?:bash|powershell)\n(.*?)```", GUIDE.read_text(encoding="utf-8"), re.S)
    found = set()
    for block in blocks:
        for module, command in re.findall(r"-m ([\w.]+)(?: (\w+))?", block):
            if module.split(".")[0] not in PROJECT_PACKAGES:
                continue  # pip, playwright, pytest: setup tooling, not this project's commands
            found.add(f"{module} {command}" if module == "independent_loop_compositor" else module)
        for command in re.findall(r"independent-loop-compositor (\w+)", block):
            found.add(f"independent_loop_compositor {command}")
    return found


def spellings(path: Path) -> list[str]:
    """Each way a person may type ``path`` on this platform."""
    native = str(path)
    if not WINDOWS:
        return [native]
    drive = PureWindowsPath(native).drive
    forms = [native, path.as_posix()]
    if len(drive) == 2 and drive[1] == ":":
        forms.append(drive.lower() + native[2:])
    return forms


def joined(base: str, name: str) -> str:
    """Append ``name`` to a typed path with the separator that spelling already uses."""
    return f"{base}{'/' if '/' in base else os.sep}{name}"


def child_environment(**extra: str) -> dict[str, str]:
    environment = {key: value for key, value in os.environ.items() if key != "SIMVLTANEA_DEBUG"}
    environment.update(PYTHONPATH=os.pathsep.join([str(ROOT), str(ROOT / "src")]), PYTHONIOENCODING="utf-8",
                       PYTHONDONTWRITEBYTECODE="1", **extra)
    return environment


def run_module(module: str, *arguments: str, cwd: Path | None = None, timeout: int = 300,
               **extra: str) -> subprocess.CompletedProcess:
    return retry.run([sys.executable, "-m", module, *arguments], cwd=cwd or ROOT, env=child_environment(**extra),
                          capture_output=True, text=True, encoding="utf-8", timeout=timeout)


def tool(name: str) -> str:
    found = shutil.which(name)
    if not found:
        raise RuntimeError(f"{name} must be on PATH for the cross-platform path checks (no skip substituted)")
    return found


def make_clip(path: Path, seconds: float = 1.0, hue: int = 0, audio: bool = True) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    sound = ["-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000"] if audio else []
    codec = ["-c:a", "aac", "-shortest"] if audio else ["-an"]
    retry.run([tool("ffmpeg"), "-v", "error", "-y", "-f", "lavfi", "-i",
                    f"testsrc2=size=160x120:rate=24,hue=h={hue}", *sound, "-t", str(seconds),
                    "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", *codec,
                    "-map_metadata", "-1", str(path)], check=True, capture_output=True, timeout=120)
    return path


def make_state(folder: Path) -> Path:
    """A two-loop composition state beside its media, as a person keeps one in a project folder."""
    from simvltanea.authoring import build_artifact001, from_authoring_model, save_state
    sources = {}
    for index in range(2):
        clip = make_clip(folder / "media" / f"loop {index + 1}.mp4", seconds=2, hue=index * 90, audio=False)
        sources[f"fixtures/loop-{index + 1}.mp4"] = dict(
            id=f"media-{index + 1}", path=f"media/loop {index + 1}.mp4",
            sha256=hashlib.sha256(clip.read_bytes()).hexdigest(), kind="video", duration="2")
    path = folder / "state.json"
    save_state(from_authoring_model(build_artifact001(2), sources), path)
    return path


class WorkspaceTestCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tool("ffmpeg")
        tool("ffprobe")
        cls._directory = tempfile.TemporaryDirectory(prefix=SPACED)
        cls.addClassCleanup(cls._directory.cleanup)
        cls.workspace = Path(cls._directory.name).resolve()
        if WINDOWS:
            assert PureWindowsPath(str(cls.workspace)).drive, cls.workspace

    def repository_scratch(self, name: str) -> Path:
        """A fresh folder under var/work for commands that must write inside the checkout."""
        from simvltanea.paths import WORK_DIR
        WORK_DIR.mkdir(parents=True, exist_ok=True)
        folder = Path(tempfile.mkdtemp(prefix=f"{name} ", dir=WORK_DIR)).resolve()
        self.addCleanup(shutil.rmtree, folder, True)
        return folder


class GuideCoverageTests(unittest.TestCase):
    def test_every_guide_command_is_covered(self):
        found = guide_commands()
        self.assertTrue({"tools.media.import_folder", "independent_loop_compositor proxy"} <= found, found)
        self.assertEqual(found - COVERED, set(), "a command in WINDOWS_AND_MAC.md has no path check here")

    def test_spellings_cover_drive_letters_and_both_separators_on_windows(self):
        forms = spellings(Path(tempfile.gettempdir()).resolve())
        if WINDOWS:
            self.assertEqual(len(forms), 3, forms)
            self.assertIn("\\", forms[0])
            self.assertRegex(forms[0], r"^[A-Za-z]:\\")
            self.assertNotIn("\\", forms[1])
            self.assertRegex(forms[2], r"^[a-z]:\\")
        else:
            self.assertEqual(forms, [str(Path(tempfile.gettempdir()).resolve())])


class WindowsFormHelperTests(unittest.TestCase):
    """Windows-form paths and errors through the text-producing helpers, on every platform."""

    def test_project_paths_are_relative_with_forward_slashes(self):
        from tools.media import import_folder

        class WindowsPath(PureWindowsPath):
            def absolute(self):
                return self

        windows_os = types.SimpleNamespace(path=ntpath, sep="\\")
        with mock.patch.object(import_folder, "os", windows_os):
            staged = import_folder.relative_to_base(
                WindowsPath(r"C:\Users\Ana María\repo\samples\folder-import\001_clip one.mov"),
                WindowsPath(r"c:\users\ana maría\repo\var\work"))
            other_drive = import_folder.relative_to_base(
                WindowsPath(r"D:\Clips\001_clip.mov"), WindowsPath(r"C:\Users\ana\repo\var\work"))
            share = import_folder.relative_to_base(
                WindowsPath(r"\\nas\media\clip.mov"), WindowsPath(r"C:\repo\var\work"))
        self.assertEqual(staged, "../../samples/folder-import/001_clip one.mov")
        self.assertEqual(other_drive, "D:/Clips/001_clip.mov")
        self.assertEqual(share, "//nas/media/clip.mov")

    def test_missing_ffmpeg_on_windows_points_at_doctor(self):
        from independent_loop_compositor import cli
        absent = {"ffmpeg": "C:\\ffmpeg\\bin\\ffmpeg.exe", "ffprobe": None}
        with mock.patch.object(cli.shutil, "which", side_effect=absent.get):
            # CreateProcess failures carry no filename on Windows.
            self.assertEqual(cli._missing_tool(FileNotFoundError(errno.ENOENT, "The system cannot find the file "
                                                                               "specified")), "ffprobe")
            message = cli._string_exit("composition: [WinError 2] The system cannot find the file specified")
            self.assertTrue(message.endswith(f"ffprobe not found on PATH. {cli.DOCTOR_HINT}"), message)
        for filename in ("ffprobe", "/usr/local/bin/ffprobe", r"C:\ffmpeg\bin\FFPROBE.EXE", "C:/ffmpeg/ffprobe.exe"):
            self.assertEqual(cli._missing_tool(FileNotFoundError(errno.ENOENT, "missing", filename)), "ffprobe")
            self.assertTrue(cli._string_exit(f"composition: [Errno 2] No such file or directory: '{filename}'")
                            .endswith(cli.DOCTOR_HINT), filename)
        self.assertIsNone(cli._missing_tool(FileNotFoundError(errno.ENOENT, "missing", r"C:\clips\a.mov")))
        with mock.patch.object(cli.shutil, "which", return_value="ffmpeg"):
            self.assertIsNone(cli._missing_tool(FileNotFoundError(errno.ENOENT, "missing")))
            self.assertEqual(cli._string_exit("[WinError 2] nope"), "[WinError 2] nope")

    def test_concat_list_keeps_drive_letters_and_backslashes(self):
        from simvltanea.rendering.render_triptych import concat_escape
        self.assertEqual(concat_escape(PureWindowsPath(r"C:\Users\O'Neil\render work\seg 001.mp4")),
                         r"C:\Users\O'\''Neil\render work\seg 001.mp4")


class CommandPathTests(WorkspaceTestCase):
    """The guide's commands, run for real on spaced, non-ASCII paths in every spelling."""

    def assert_forward_slashes(self, text: str, where: str):
        self.assertNotIn("\\", text, f"{where} holds a backslash; written paths must use '/'")

    def test_doctor_runs_from_any_folder(self):
        result = run_module("independent_loop_compositor", "doctor", "--json", cwd=self.workspace)
        self.assertEqual(result.returncode, 0, result.stderr)
        checks = {check["id"]: check for check in json.loads(result.stdout)["checks"]}
        for identifier in ("ffmpeg", "ffprobe", "workspace"):
            self.assertEqual(checks[identifier]["status"], "ok", checks[identifier])

    def test_proxy_reads_and_writes_every_spelling(self):
        source = self.workspace / "phone clips"
        make_clip(source / "café clip.mov")
        for index, (inputs, out) in enumerate(zip(spellings(source), spellings(self.workspace / "proxies"))):
            with self.subTest(spelling=inputs):
                destination = f"{out} {index}"
                result = run_module("independent_loop_compositor", "proxy", inputs, "--out", destination, "--json")
                self.assertEqual(result.returncode, 0, result.stderr)
                report = json.loads(result.stdout)
                self.assertEqual(report["summary"]["converted"], 1, report)
                clip = report["clips"][0]
                self.assertEqual((clip["input"], clip["output"]), ("café clip.mov", "café clip.mp4"))
                self.assertTrue((Path(destination) / "café clip.mp4").is_file())

    def test_render_reads_state_and_writes_output_in_every_spelling(self):
        state = make_state(self.workspace / "project")
        renders = self.repository_scratch("render")  # render output must stay inside the checkout
        for index, (state_text, out) in enumerate(zip(spellings(state), spellings(renders))):
            with self.subTest(spelling=state_text):
                output = joined(out, f"render {index}.mp4")
                result = run_module("independent_loop_compositor", "render", "--state", state_text,
                                    "--orientation", "landscape", "--width", "320", "--height", "180",
                                    "--preset", "ultrafast", "--output", output)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertTrue(Path(output).is_file() and Path(output).stat().st_size > 0, output)

    def test_render_concat_list_survives_quotes_spaces_and_backslashes(self):
        from simvltanea.rendering.render_triptych import concat_segments
        # On Windows the native path already has a drive letter and backslashes; elsewhere a folder name with a
        # literal backslash proves the concat list keeps it verbatim instead of reading it as an escape.
        folder = self.workspace / ("O'Neil segments" if WINDOWS else "O'Neil seg\\ments")
        segments = [make_clip(folder / f"seg {index}.mp4", seconds=1, hue=index * 60, audio=False)
                    for index in range(2)]
        output = folder / "joined.mp4"
        concat_segments(segments, output, folder / "concat.ffconcat")
        frames = retry.run([tool("ffprobe"), "-v", "error", "-count_frames", "-select_streams", "v:0",
                                 "-show_entries", "stream=nb_read_frames", "-of", "csv=p=0", str(output)],
                                check=True, capture_output=True, text=True, encoding="utf-8", timeout=60)
        self.assertEqual(int(frames.stdout.strip()), 48)

    def test_preview_writes_forward_slash_pages_from_every_spelling(self):
        state = make_state(self.workspace / "preview project")
        scratch = self.repository_scratch("preview")
        for index, (state_text, out) in enumerate(zip(spellings(state), spellings(scratch))):
            with self.subTest(spelling=state_text):
                output = joined(out, f"site {index}")
                result = run_module("independent_loop_compositor", "preview", "--state", state_text,
                                    "--output", output)
                self.assertEqual(result.returncode, 0, result.stderr)
                site = Path(output)
                plan = json.loads((site / "plan.json").read_text(encoding="utf-8"))
                written = [path for path in site.rglob("*") if path.suffix in (".json", ".html", ".js")]
                self.assertTrue(written, list(site.rglob("*")))
                for page in written:
                    text = page.read_text(encoding="utf-8")
                    for value in re.findall(r'"path"\s*:\s*"([^"]*)"', text):
                        self.assertFalse(PureWindowsPath(value).drive or value.startswith("/"), value)
                        self.assert_forward_slashes(value, page.name)
                    self.assertNotIn(str(self.workspace), text, f"{page.name} leaks the local state folder")
                media = sorted(path.relative_to(site).as_posix() for path in (site / "media").rglob("*.mp4"))
                self.assertEqual(len(media), 2, media)
                self.assertEqual(sorted(source["path"] for source in plan["sources"]), media)

    def test_folder_import_writes_forward_slash_project_json_from_every_spelling(self):
        source = self.workspace / "chosen clips"
        for name in ("b clip.mov", "a café.mp4"):
            make_clip(source / name)
        scratch = self.repository_scratch("import")
        for index, (source_text, out) in enumerate(zip(spellings(source), spellings(scratch))):
            with self.subTest(spelling=source_text):
                staged, project = joined(out, f"staged {index}"), joined(out, f"project {index}.json")
                result = run_module("tools.media.import_folder", source_text, "--output-dir", staged,
                                    "--project", project, "--mode", "copy")
                self.assertEqual(result.returncode, 0, result.stderr)
                text = Path(project).read_text(encoding="utf-8")
                document = json.loads(text)
                recorded = document["folder_import"]["source_dir"]
                self.assertEqual(os.path.normcase(recorded), os.path.normcase(source.resolve().as_posix()))
                self.assert_forward_slashes(json.dumps(document, ensure_ascii=False), Path(project).name)
                self.assertNotIn(str(ROOT), text, "the project names no absolute checkout path")
                self.assertEqual([clip["path"] for clip in document["clips"]],
                                 [f"staged {index}/001_a-café.mp4", f"staged {index}/002_b-clip.mov"])
                self.assertEqual(document["input_dir"], f"staged {index}")
                for clip in document["clips"]:
                    self.assertTrue((Path(project).parent / clip["path"]).is_file(), clip)

    def test_windows_check_verifies_a_receipt_in_every_spelling(self):
        from tools.verification import windows_check
        commit = retry.run(["git", "rev-parse", "HEAD"], cwd=ROOT, check=True, capture_output=True, text=True,
                           encoding="utf-8", timeout=60).stdout.strip()
        body = {"schema": windows_check.SCHEMA, "commit": commit, "tree_clean": True,
                "os": {"system": "Windows", "release": "11", "version": "10.0.26100", "machine": "AMD64"},
                "checks": {check.id: {"result": "passed"} for check in windows_check.CHECKS}, "passed": True}
        receipt = self.workspace / "receipts café" / "receipt.json"
        receipt.parent.mkdir(parents=True, exist_ok=True)
        receipt.write_text(windows_check.render(windows_check.make_receipt(body, {"total": 1.0})), encoding="utf-8")
        for spelling in spellings(receipt):
            with self.subTest(spelling=spelling):
                result = run_module("tools.verification.windows_check", "--verify-receipt", spelling)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertTrue(result.stdout.startswith("receipt ok: 3 of 3 checks passed on Windows 11"),
                                result.stdout)

    def test_photos_export_refuses_any_root_spelling_without_macos(self):
        # A child process hides fcntl, as on Windows, then calls the documented entry point.
        # Only the exporter's own view of sys says win32, so shutil and Git keep working on the real platform.
        script = (
            "import sys, types\n"
            "sys.modules['fcntl'] = None\n"
            "import tools.media.export_photos_album as exporter\n"
            "windows = types.ModuleType('sys')\n"
            "windows.__dict__.update(vars(sys))\n"
            "windows.platform = 'win32'\n"
            "exporter.sys = windows\n"
            "sys.exit(exporter.main(['--root', sys.argv[1]]))\n"
        )
        for root in spellings(self.workspace / "live photos"):
            with self.subTest(spelling=root):
                done = retry.run([sys.executable, "-c", script, root], cwd=ROOT, env=child_environment(),
                                      capture_output=True, text=True, encoding="utf-8", timeout=60)
                self.assertNotEqual(done.returncode, 0)
                self.assertNotIn("Traceback", done.stderr)
                self.assertTrue(done.stderr.strip().startswith("Photos export needs macOS"), done.stderr)
                self.assertFalse((self.workspace / "live photos").exists(), "nothing is written before refusal")


if __name__ == "__main__":
    unittest.main()
