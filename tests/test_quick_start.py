"""Runs every command in docs/authoring/QUICK_START.md, as written, so the page cannot go stale.

The test reads the fenced code blocks from the page and executes them in order, the way a new person would:
it clones this repository (from the local checkout in place of the GitHub address, so a pull request tests its
own commit), makes and activates a virtual environment, installs the package into it, runs ``doctor``, makes
proxies of FFmpeg-generated clips placed in ``your clips``, stages the Studio, serves it with ``http.server`` and
plays the proxies in headless Chromium through the real file picker, lists the play modes, and saves and reopens
a session on a synthetic library folder at ``var/work/live-photos``.

What is substituted, and nothing else: ``python3`` before the environment exists is this interpreter; the clone
URL is this checkout; port ``8000`` is a free port. On Linux and macOS the activation line is sourced by ``bash``
and the environment it sets is used for every later command. On Windows the PowerShell block is the one that
applies; its activation is reproduced by putting ``.venv\\Scripts`` first on ``PATH``.

It also checks the parts of the page that describe output: the keyboard table equals the list the Studio's
``?`` overlay shows, the mode paragraphs name exactly the modes ``--list-modes`` prints, the reopened session's
state has the same bytes as the original, and every message quoted in "Common failures" is what the commands
print in that situation.

Requires Git, FFmpeg and ffprobe on PATH, Playwright with a Chromium, and network access to the Python package
index (``pip install -e .`` builds the package in isolation). Missing tools fail; nothing is skipped.
"""
from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.request
from pathlib import Path

from simvltanea import subprocess_retry as retry
from simvltanea.browser.silent_browser import silent_launch
from simvltanea.browser.test_browser_runtime import browser_executable
from tools.media.test_play_state import build_root

ROOT = Path(__file__).resolve().parents[1]
DOC = ROOT / "docs" / "authoring" / "QUICK_START.md"
CLONE_URL = "https://github.com/4444J99/tool-video-loop-compositor.git"
PORT = "8000"
# (file name, seconds, hue, audio channels): names with a space and an accent, as phone exports often have.
CLIPS = (("Beach café.mp4", 1.4, 20, 2), ("dog run.mp4", 1.7, 140, 1), ("IMG_0042.mp4", 2.0, 260, 2))
TIMEOUT = 600


def tool(name: str) -> str:
    found = shutil.which(name)
    if not found:
        raise RuntimeError(f"{name} must be on PATH for the quick start check (no skip substituted)")
    return found


def fenced_blocks(text: str) -> list[tuple[str, list[str]]]:
    """``(language, command lines)`` for every fenced block, in page order."""
    return [(lang, [line.strip() for line in body.splitlines() if line.strip()])
            for lang, body in re.findall(r"^```(\w*)\n(.*?)^```$", text, flags=re.MULTILINE | re.DOTALL)]


def section(text: str, title: str) -> str:
    match = re.search(rf"^## {re.escape(title)}\n(.*?)(?=^## |\Z)", text, flags=re.MULTILINE | re.DOTALL)
    if not match:
        raise AssertionError(f"QUICK_START.md has no section {title!r}")
    return match.group(1)


def table_rows(text: str) -> list[list[str]]:
    rows = [[cell.strip() for cell in line.strip().strip("|").split("|")]
            for line in text.splitlines() if line.startswith("|")]
    return [row for row in rows[1:] if not set("".join(row)) <= set("- ")]


def free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def make_clip(folder: Path, name: str, seconds: float, hue: int, channels: int) -> None:
    retry.run([tool("ffmpeg"), "-v", "error", "-y", "-f", "lavfi", "-i",
               f"testsrc2=size=480x640:rate=30:duration={seconds},hue=h={hue}",
               "-f", "lavfi", "-i", f"sine=frequency={300 + hue}:sample_rate=48000",
               "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
               "-c:a", "aac", "-ac", str(channels), "-shortest",
               "-map_metadata", "-1", str(folder / name)], check=True, capture_output=True, timeout=120)


class QuickStartTests(unittest.TestCase):
    """One walk through the page, shared by every test below (it is slow: a clone and an install)."""

    @classmethod
    def setUpClass(cls):
        cls.text = DOC.read_text(encoding="utf-8")
        cls.blocks = fenced_blocks(cls.text)
        cls._directory = tempfile.TemporaryDirectory(prefix="quick start é ")
        cls.addClassCleanup(cls._directory.cleanup)
        cls.workspace = Path(cls._directory.name).resolve()
        cls.cwd = cls.workspace
        cls.env = dict(os.environ)
        cls.env.pop("PYTHONPATH", None)          # the page never sets it; the install must be enough
        cls.env["PYTHONUTF8"] = "1"
        cls.results: dict[str, subprocess.CompletedProcess] = {}
        cls.server: subprocess.Popen | None = None
        cls.port = free_port()
        cls.addClassCleanup(cls.stop_server)
        for lang, lines in cls.blocks:
            if lang == "powershell" and os.name != "nt" or lang == "bash" and os.name == "nt" and cls.windows_twin(lines):
                continue
            for line in lines:
                cls.execute(line)

    # ---- running the page ---------------------------------------------------

    @staticmethod
    def windows_twin(lines: list[str]) -> bool:
        """The bash block that the PowerShell block replaces on Windows."""
        return any(line.startswith("source ") for line in lines)

    @classmethod
    def stop_server(cls):
        if cls.server is not None and cls.server.poll() is None:
            cls.server.terminate()
            cls.server.wait(timeout=30)
        if cls.server is not None:
            cls.server.stderr.close()

    @classmethod
    def python(cls) -> str:
        return shutil.which("python", path=cls.env.get("PATH")) or sys.executable

    @classmethod
    def argv(cls, line: str) -> list[str]:
        words = shlex.split(line, posix=True)
        if words[:2] == ["py", "-3"]:
            return [sys.executable, *words[2:]]
        if words[0] == "python3":
            return [sys.executable, *words[1:]]
        if words[0] == "python":
            return [cls.python(), *words[1:]]
        return words

    @classmethod
    def run_line(cls, argv: list[str], cwd: Path | None = None, env: dict | None = None) -> subprocess.CompletedProcess:
        return retry.run(argv, cwd=cwd or cls.cwd, env=env or cls.env, capture_output=True, text=True,
                         encoding="utf-8", errors="replace", timeout=TIMEOUT)

    @classmethod
    def execute(cls, line: str):
        words = shlex.split(line, posix=True)
        if words[0] == "cd":
            cls.cwd = (cls.cwd / words[1]).resolve()
            cls.prepare_fixtures()
            done = subprocess.CompletedProcess(line, 0 if cls.cwd.is_dir() else 1, "", f"no folder {cls.cwd}")
        elif words[0] == "git" and words[1] == "clone":
            if words[2] != CLONE_URL:
                raise AssertionError(f"the page clones {words[2]}, not this repository ({CLONE_URL})")
            words = [tool("git"), "clone", "--quiet", "--no-hardlinks", str(ROOT),
                     *(words[3:] or [Path(CLONE_URL).stem])]
            done = cls.run_line(words)
        elif words[0] == "source":
            done = cls.run_line(["bash", "-c", f"source {shlex.quote(words[1])} && "
                                 "python -c 'import json, os; print(json.dumps(dict(os.environ)))'"])
            if done.returncode == 0:
                cls.env = json.loads(done.stdout.strip().splitlines()[-1])
        elif line.endswith("Activate.ps1"):
            scripts = cls.cwd / Path(line.replace("\\", "/")).parent
            if not (scripts / "Activate.ps1").is_file():
                raise AssertionError(f"{line}: no activation script")
            cls.env["PATH"] = str(scripts) + os.pathsep + cls.env.get("PATH", "")
            cls.env["VIRTUAL_ENV"] = str(scripts.parent)
            done = subprocess.CompletedProcess(line, 0, "", "")
        elif words[2:4] == ["http.server", PORT] or words[1:3] == ["-m", "http.server"]:
            argv = [str(cls.port) if word == PORT else word for word in cls.argv(line)]
            cls.server = subprocess.Popen(argv, cwd=cls.cwd, env=cls.env, stdout=subprocess.DEVNULL,
                                          stderr=subprocess.PIPE, text=True)
            cls.wait_for_server()
            done = subprocess.CompletedProcess(argv, 0, "", "")
        else:
            done = cls.run_line(cls.argv(line))
        cls.results[line] = done
        if done.returncode != 0:
            raise AssertionError(f"quick start command failed ({done.returncode}): {line}\n"
                                 f"{done.stdout[-3000:]}\n{done.stderr[-3000:]}")

    @classmethod
    def wait_for_server(cls):
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            if cls.server.poll() is not None:
                raise AssertionError(f"http.server exited: {cls.server.stderr.read()}")
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{cls.port}/watch.html", timeout=5) as response:
                    if response.status == 200:
                        return
            except OSError:
                time.sleep(0.2)
        raise AssertionError("http.server did not answer within 30 s")

    @classmethod
    def prepare_fixtures(cls):
        """What the page asks the reader to bring: a folder of clips and, for play modes, a library folder."""
        clips = cls.cwd / "your clips"
        if cls.cwd.parent == cls.workspace and not clips.exists():
            clips.mkdir()
            for clip in CLIPS:
                make_clip(clips, *clip)
            build_root(cls.cwd / "var" / "work" / "live-photos")

    # ---- helpers ------------------------------------------------------------

    def commands(self, prefix: str) -> list[str]:
        found = [line for line in self.results if line.startswith(prefix)]
        self.assertTrue(found, f"no command starting {prefix!r} ran")
        return found

    def output(self, prefix: str) -> str:
        done = self.results[self.commands(prefix)[0]]
        return done.stdout + done.stderr

    def browser(self):
        from playwright.sync_api import sync_playwright
        executable = browser_executable()
        playwright = sync_playwright().start()
        self.addCleanup(playwright.stop)
        browser = silent_launch(playwright.chromium, executable_path=executable, headless=True,
                                args=["--no-sandbox", "--disable-dev-shm-usage"])
        self.addCleanup(browser.close)
        context = browser.new_context(viewport={"width": 1280, "height": 720})
        self.addCleanup(context.close)
        page = context.new_page()
        page.errors = []
        page.on("pageerror", lambda error: page.errors.append(str(error)))
        return page

    def studio_url(self) -> str:
        url = re.search(r"<(http://127\.0\.0\.1:8000/[^>]+)>", self.text).group(1)
        return url.replace(f":{PORT}/", f":{self.port}/")

    def proxies(self) -> list[Path]:
        return sorted((self.cwd / "var" / "work" / "proxies").glob("*.mp4"))

    # ---- the page as a whole ------------------------------------------------

    def test_every_code_block_ran(self):
        expected = [line for lang, lines in self.blocks for line in lines
                    if not (lang == "powershell" and os.name != "nt")
                    and not (lang == "bash" and os.name == "nt" and self.windows_twin(lines))]
        self.assertEqual(list(self.results), expected)
        self.assertEqual({lang for lang, _ in self.blocks}, {"bash", "powershell"})

    def test_the_powershell_block_is_the_windows_spelling_of_the_bash_block(self):
        bash = next(lines for lang, lines in self.blocks if lang == "bash" and self.windows_twin(lines))
        powershell = next(lines for lang, lines in self.blocks if lang == "powershell")
        self.assertEqual(powershell, [bash[0].replace("python3", "py -3", 1),
                                      bash[1].removeprefix("source ").replace("bin/activate", "Scripts\\Activate.ps1")
                                      .replace("/", "\\")])

    def test_commands_run_in_the_environment_not_the_system_python(self):
        venv = (self.cwd / ".venv").resolve()
        self.assertEqual(Path(self.env["VIRTUAL_ENV"]).resolve(), venv)
        self.assertTrue(Path(self.python()).resolve().is_relative_to(venv) or
                        Path(self.python()).parent.resolve().is_relative_to(venv), self.python())

    def test_doctor_passes_in_the_new_environment(self):
        out = self.output("python -m independent_loop_compositor doctor")
        self.assertIn("all required checks passed", out)
        self.assertIn("python >= 3.12", out)
        self.assertRegex(out, r"(?m)^info  shared engine")

    def test_proxies_are_small_h264_copies_and_the_originals_are_untouched(self):
        self.assertEqual([p.stem for p in self.proxies()], sorted(Path(name).stem for name, *_ in CLIPS))
        for proxy in self.proxies():
            facts = json.loads(retry.run([tool("ffprobe"), "-v", "error", "-select_streams", "v:0", "-show_entries",
                                          "stream=codec_name,pix_fmt", "-of", "json", str(proxy)],
                                         check=True, capture_output=True, text=True, encoding="utf-8",
                                         timeout=60).stdout)["streams"][0]
            self.assertEqual((facts["codec_name"], facts["pix_fmt"]), ("h264", "yuv420p"), proxy.name)
        self.assertEqual(sorted(p.name for p in (self.cwd / "your clips").iterdir()), sorted(c[0] for c in CLIPS))

    def test_studio_plays_the_proxies_from_the_add_button(self):
        page = self.browser()
        page.goto(self.studio_url())
        page.wait_for_function("() => window.SimvltaneaStudio && SimvltaneaStudio.snapshot().seed !== null",
                               timeout=60000)
        self.assertEqual(page.get_attribute("#add", "aria-label"), "Add your own videos")
        self.assertIn("**Add your own videos**", self.text)
        page.set_input_files("#files", [str(p) for p in self.proxies()])
        page.wait_for_function("() => !SimvltaneaStudio.snapshot().busy", timeout=60000)
        snapshot = page.evaluate("SimvltaneaStudio.snapshot()")
        self.assertEqual((snapshot["source"], snapshot["panels"], snapshot["refusals"]), ("own", len(CLIPS), []))
        page.wait_for_function(
            """count => { const r = compositionRuntime;
              return r.error || (r.running && r.snapshot().compositionTime > 0.3 && r.nodes.size === count &&
                [...r.nodes.values()].every(n => !n.busy && n.media && n.media.readyState >= 2)); }""",
            arg=len(CLIPS), timeout=60000)
        self.assertIsNone(page.evaluate("compositionRuntime.error"))
        self.assertEqual(page.errors, [])

    def test_keyboard_table_is_the_list_the_studio_shows(self):
        page = self.browser()
        page.goto(self.studio_url())
        page.wait_for_function("() => window.SimvltaneaStudio && SimvltaneaStudio.snapshot().seed !== null",
                               timeout=60000)
        page.keyboard.press("?")
        self.assertTrue(page.is_visible("#about"))
        shown = page.evaluate("""() => [...document.querySelectorAll('#key-list dt')].map((term, index) =>
          [term.textContent, document.querySelectorAll('#key-list dd')[index].textContent])""")
        self.assertEqual(table_rows(section(self.text, "Keyboard controls")), shown)
        page.keyboard.press("Escape")
        self.assertTrue(page.is_hidden("#about"))

    def test_mode_paragraphs_name_exactly_the_modes_the_command_lists(self):
        listed = [line.split(":", 1)[0] for line in self.output("python -m tools.media.play_state --list-modes")
                  .splitlines() if line.strip()]
        described = re.findall(r"^\*\*(\w+)\.\*\*", section(self.text, "Play modes"), flags=re.MULTILINE)
        self.assertEqual(sorted(described), sorted(listed))
        self.assertEqual(len(described), len(set(described)))

    def test_a_saved_session_reopens_to_the_same_bytes(self):
        library = self.cwd / "var" / "work" / "live-photos"
        for name in ("play-state.json", "play-state.play.json", "evening.session.json", "reopened.json"):
            self.assertTrue((library / name).is_file(), name)
        self.assertEqual((library / "reopened.json").read_bytes(), (library / "play-state.json").read_bytes())
        session = json.loads((library / "evening.session.json").read_text(encoding="utf-8"))
        self.assertEqual((session["schema"], session["mode"], session["seed"], session["n"]),
                         ("simvltanea.play-session/1", "drift", 7, 4))

    # ---- common failures ----------------------------------------------------

    def failures(self) -> list[list[str]]:
        return table_rows(section(self.text, "Common failures"))

    def failure_row(self, needle: str) -> list[str]:
        rows = [row for row in self.failures() if needle in row[0]]
        self.assertEqual(len(rows), 1, needle)
        return rows[0]

    def quoted(self, needle: str) -> list[str]:
        return re.findall(r"`([^`]+)`", self.failure_row(needle)[0])

    def play_state(self, *arguments: str, cwd: Path | None = None) -> subprocess.CompletedProcess:
        return self.run_line([self.python(), "-m", "tools.media.play_state", *arguments], cwd=cwd)

    def test_missing_ffmpeg_is_named_by_doctor(self):
        quoted = self.quoted("FAIL  ffmpeg")
        env = dict(self.env, PATH=str(Path(self.python()).parent))
        done = self.run_line([self.python(), "-m", "independent_loop_compositor", "doctor"], env=env)
        self.assertEqual(done.returncode, 1)
        for text in quoted[1:]:
            self.assertIn(text, done.stdout)
        self.assertRegex(done.stdout, r"(?m)^FAIL  ffmpeg +not found on PATH$")
        self.assertRegex(done.stdout, r"(?m)^FAIL  ffprobe +not found on PATH$")
        self.assertIn("python >= 3.12", self.quoted("FAIL  python")[1])

    def test_running_outside_the_checkout_says_no_module_named_tools(self):
        self.assertEqual(self.quoted("No module named")[0], "No module named 'tools'")
        done = self.play_state("--list-modes", cwd=self.workspace)
        self.assertNotEqual(done.returncode, 0)
        self.assertIn("No module named 'tools'", done.stderr)

    def test_a_busy_port_stops_http_server_and_another_port_works(self):
        self.assertIn("8001", self.failure_row("address is already in use")[2])
        busy = self.run_line([self.python(), "-m", "http.server", str(self.port), "--bind", "127.0.0.1",
                              "--directory", "var/work/studio"])
        self.assertNotEqual(busy.returncode, 0)
        self.assertRegex(busy.stderr, r"(?i)address already in use|only one usage of each socket address")

    def test_opening_the_page_as_a_file_plays_nothing(self):
        self.failure_row("double-clicking")
        page = self.browser()
        page.goto((self.cwd / "var" / "work" / "studio" / "watch.html").as_uri())
        page.wait_for_timeout(3000)
        self.assertEqual(page.evaluate("[SimvltaneaStudio.snapshot().seed, compositionRuntime.running]"),
                         [None, False])

    def test_making_proxies_again_names_the_existing_files(self):
        self.assertIn("already exists in --out", self.quoted("already exists")[1])
        line = self.commands("python -m independent_loop_compositor proxy")[0]
        done = self.run_line(self.argv(line))
        self.assertIn("already exists in --out (use --force to replace it)", done.stdout + done.stderr)

    def test_play_state_refusals_are_quoted_exactly(self):
        inside = self.quoted("--out must stay")[1]
        done = self.play_state("--root", "var/work/live-photos", "--out", "play-state.json")
        self.assertEqual(done.returncode, 1)
        self.assertIn(inside, done.stderr)

        untagged = self.quoted("--root has no")[1]
        done = self.play_state("--root", "var/work/proxies", "--out", "var/work/x.json")
        self.assertEqual(done.returncode, 1)
        self.assertIn(untagged, done.stderr)

        authored = self.quoted("refuses `--n 8`")
        self.assertEqual(authored[1], "--n 8")
        done = self.play_state("--root", "var/work/live-photos", "--n", "8", "--out", "var/work/eight.json")
        self.assertEqual(done.returncode, 1)
        self.assertIn(authored[2], done.stderr)
        self.assertIn("--layout-preset strips", self.failure_row("refuses `--n 8`")[2])
        done = self.play_state("--root", "var/work/live-photos", "--n", "8", "--layout-preset", "strips",
                               "--out", "var/work/eight.json")
        self.assertEqual(done.returncode, 0, done.stderr)


if __name__ == "__main__":
    unittest.main()
