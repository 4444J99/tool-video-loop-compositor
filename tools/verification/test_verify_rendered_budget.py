"""Tests for the rendered-page site budget: a request a script plants at run time fails it, a clean site passes."""
from __future__ import annotations

import contextlib
import io
import json
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from tools.verification import verify_rendered_budget as rendered
from tools.verification import verify_site_budget as budget
from tools.verification.verify_library_playback import Unprepared, browser_executable

CONFIG = {
    "schema": budget.SCHEMA,
    "kinds": [
        {"name": "front", "match": ["index.html"], "max_bytes": 20000, "reason": "test front page"},
        {"name": "heavy", "match": ["heavy.html"], "max_bytes": 1000, "rendered_max_bytes": 30000,
         "rendered_reason": "test: loads more than the static scan sees", "reason": "test heavy page"},
        {"name": "page", "match": ["*"], "max_bytes": 5000, "reason": "test other pages"},
    ],
    "hosts": {"own": ["example.test"], "allowed": {"www.w3.org": "namespace identifier, never fetched"}},
}
PAGE = '<!doctype html><script src="app.js"></script><p>hello</p>'


def build(files: dict[str, str | bytes]) -> Path:
    root = Path(tempfile.mkdtemp())
    for name, content in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content if isinstance(content, bytes) else content.encode("utf-8"))
    return root


def render(files: dict[str, str | bytes]) -> tuple[list[dict], list[str]]:
    site = build(files)
    try:
        return rendered.check(site, CONFIG, executable=browser_executable())
    finally:
        shutil.rmtree(site, ignore_errors=True)


class RenderedBudgetTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            browser_executable()
        except Unprepared as error:
            raise unittest.SkipTest(str(error)) from error

    def test_clean_site_passes(self):
        rows, findings = render({"index.html": PAGE, "app.js": "document.title='x'"})
        self.assertEqual(findings, [])
        self.assertEqual([row["page"] for row in rows], ["index.html"])
        self.assertGreater(rows[0]["bytes"], 0)

    def test_an_image_a_script_adds_at_run_time_fails_the_budget(self):
        # The static gate sees no reference: the file name is built from two strings.
        # The inline script runs in the head before body exists: append to the
        # existing head, not a null body, so the image joins the document. How its
        # size is read, and what happens when it cannot be, is tested below.
        script = "const i = new Image(); i.src = 'big' + '.png'; document.head.append(i);"
        rows, findings = render({"index.html": PAGE, "app.js": script, "big.png": b"x" * 30000})
        self.assertTrue(any("index.html" in f and "exceeds the front budget of 20000" in f for f in findings), (findings, rows))
        site = build({"index.html": PAGE, "app.js": script, "big.png": b"x" * 30000})
        try:
            self.assertEqual(budget.check(site, CONFIG)[1], [], "the static gate must not see the planted request")
        finally:
            shutil.rmtree(site, ignore_errors=True)

    def test_a_request_still_being_measured_when_the_settle_time_ends_is_counted(self):
        # The measure of a finished request is slowed, and there is no quiet time after the load event: the check
        # must wait until each local request is counted instead of closing the page on a clock.
        from playwright.sync_api import Request

        original = Request.sizes

        def slow(request):
            request.frame.page.wait_for_timeout(700)
            return original(request)

        script = "setTimeout(() => { const i = new Image(); i.src = 'big.png'; document.body.append(i); }, 300);"
        saved = rendered.SETTLE_MS
        rendered.SETTLE_MS = 0
        Request.sizes = slow
        try:
            _, findings = render({"index.html": PAGE, "app.js": script, "big.png": b"x" * 30000})
        finally:
            Request.sizes = original
            rendered.SETTLE_MS = saved
        self.assertTrue(any("exceeds the front budget of 20000" in f for f in findings), findings)

    def render_big_image_with(self, **replaced) -> tuple[list[dict], list[str]]:
        """Render a page whose script loads a 30,000-byte image, with the named ``Request`` methods replaced."""
        from playwright.sync_api import Request

        script = "const i = new Image(); i.src = 'big' + '.png'; document.head.append(i);"
        with contextlib.ExitStack() as stack:
            for name, method in replaced.items():
                stack.enter_context(mock.patch.object(Request, name, method))
            return render({"index.html": PAGE, "app.js": script, "big.png": b"x" * 30000})

    def test_a_size_the_browser_cannot_give_is_read_from_the_response(self):
        def raises(request):
            raise RuntimeError("no sizes")

        for name, sizes in {"raises": raises, "zero": lambda request: {"responseBodySize": 0},
                            "negative": lambda request: {"responseBodySize": -190},
                            "partial": lambda request: {"responseBodySize": 3718}}.items():
            with self.subTest(name):
                rows, findings = self.render_big_image_with(sizes=sizes)
                self.assertGreaterEqual(rows[0]["bytes"], 30000, (findings, rows))
                self.assertEqual(len(findings), 1, findings)
                self.assertIn("exceeds the front budget of 20000", findings[0])

    def test_an_image_that_arrives_in_two_parts_is_counted_whole(self):
        # A hosted run on ebdf11e1 passed this page at 3,846 bytes: the first 3,907 bytes of the image response
        # arrived alone, Chromium saw that they were no picture, and it reported 3,718 bytes for the 30,000. The run
        # on bb35e11f failed the same test, but its log gives no byte count.
        from tools.verification.verify_studio_accessibility import QuietHandler

        def in_two_parts(handler, source, output):
            data = source.read()
            output.write(data[:3907])
            output.flush()
            if len(data) > 3907:
                time.sleep(0.3)
                output.write(data[3907:])

        with mock.patch.object(QuietHandler, "copyfile", in_two_parts):
            rows, findings = self.render_big_image_with()
        self.assertGreaterEqual(rows[0]["bytes"], 30000, (findings, rows))
        self.assertTrue(any("exceeds the front budget of 20000" in f for f in findings), (findings, rows))

    def test_a_size_nothing_can_give_is_a_finding(self):
        def raises(request):
            raise RuntimeError("gone")

        _, findings = self.render_big_image_with(sizes=raises, response=raises)
        self.assertTrue(any("big.png could not be read" in f for f in findings), findings)

    def test_a_request_still_unmeasured_when_the_wait_ends_is_a_finding(self):
        from playwright.sync_api import Request

        original = Request.sizes

        def slow(request):
            request.frame.page.wait_for_timeout(1500)
            return original(request)

        with mock.patch.object(rendered, "SETTLE_MS", 0), mock.patch.object(rendered, "DRAIN_TIMEOUT_MS", 50):
            _, findings = self.render_big_image_with(sizes=slow)
        self.assertTrue(any("big.png could not be read" in f for f in findings), findings)

    def test_an_empty_response_and_a_redirect_are_not_findings(self):
        # The local server redirects a folder without its slash; the empty file really has no bytes.
        script = "fetch('empty.txt'); fetch('data');"
        rows, findings = render({"heavy.html": PAGE, "app.js": script, "empty.txt": b"", "data/index.html": "<p>x</p>"})
        self.assertEqual([f for f in findings if "could not be read" in f], [], rows)

    def test_a_foreign_host_a_script_requests_fails_and_is_not_fetched(self):
        script = "fetch('https://' + 'cdn.invalid' + '/lib.js').catch(() => {});"
        _, findings = render({"index.html": PAGE, "app.js": script})
        self.assertTrue(any("cdn.invalid" in f and "not loads" in f for f in findings), findings)

    def test_a_foreign_websocket_fails_and_is_not_opened(self):
        script = "try { new WebSocket('wss://' + 'sock.invalid' + '/feed'); } catch (e) {}"
        _, findings = render({"index.html": PAGE, "app.js": script})
        self.assertTrue(any("sock.invalid" in f for f in findings), findings)

    def test_a_foreign_websocket_check_finishes_within_a_time_limit(self):
        # With playwright 1.57.0 a sync web_socket.close() inside the route handler deadlocks, and the whole
        # suite then sits until the 6-hour job limit. Run the check in a child so a hang is a failure, not a stall.
        child = (
            "from tools.verification.test_verify_rendered_budget import PAGE, render\n"
            "_, findings = render({'index.html': PAGE, 'app.js': "
            "\"try { new WebSocket('wss://' + 'sock.invalid' + '/feed'); } catch (e) {}\"})\n"
            "print('FOREIGN' if any('sock.invalid' in f for f in findings) else 'MISSED')\n"
        )
        try:
            done = subprocess.run([sys.executable, "-c", child], capture_output=True, text=True, timeout=90,
                                  cwd=Path(__file__).resolve().parents[2])
        except subprocess.TimeoutExpired:
            self.fail("the rendered-budget check of a page that opens a foreign WebSocket did not finish in 90 s")
        self.assertEqual(done.returncode, 0, done.stderr[-2000:])
        self.assertIn("FOREIGN", done.stdout)

    def test_an_allowed_host_is_still_a_foreign_load(self):
        script = "fetch('https://www.w3.org/x').catch(() => {});"
        _, findings = render({"index.html": PAGE, "app.js": script})
        self.assertTrue(any("www.w3.org" in f for f in findings), findings)

    def test_a_missing_own_file_is_a_finding(self):
        _, findings = render({"index.html": PAGE.replace("app.js", "gone.js")})
        self.assertTrue(any("gone.js" in f and "failed" in f for f in findings), findings)

    def test_clip_media_is_listed_apart_and_not_counted(self):
        page = '<!doctype html><video src="clip.mp4" preload="auto" muted></video>'
        rows, findings = render({"index.html": page, "clip.mp4": b"\x00" * 60000})
        self.assertEqual(findings, [])
        self.assertGreater(rows[0]["media"], 0)

    def test_a_kind_may_set_its_own_rendered_budget(self):
        script = "const i = new Image(); i.src = 'big.png'; document.body.append(i);"
        files = {"heavy.html": PAGE, "app.js": script, "big.png": b"x" * 20000}
        rows, findings = render(files)
        self.assertEqual(findings, [])
        self.assertEqual(rows[0]["budget"], 30000)

    def test_main_exit_status(self):
        site = build({"index.html": PAGE, "app.js": "1"})
        config = site.parent / f"{site.name}-config.json"
        config.write_text(json.dumps(CONFIG), encoding="utf-8")
        try:
            with contextlib.redirect_stdout(io.StringIO()) as out:
                code = rendered.main(["--site-dir", str(site), "--config", str(config)])
            self.assertEqual(code, 0, out.getvalue())
            (site / "app.js").write_text("fetch('https://x.invalid/a')", encoding="utf-8")
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(rendered.main(["--site-dir", str(site), "--config", str(config)]), 1)
        finally:
            shutil.rmtree(site, ignore_errors=True)
            config.unlink(missing_ok=True)

    def test_no_pages_is_a_finding(self):
        _, findings = render({"app.js": "1"})
        self.assertTrue(any("no HTML pages" in f for f in findings), findings)

    def test_a_malformed_rendered_budget_is_refused(self):
        for bad in (None, True, "10", 0):
            kinds = [dict(CONFIG["kinds"][1], rendered_max_bytes=bad), CONFIG["kinds"][2]]
            path = Path(tempfile.mkdtemp()) / "c.json"
            path.write_text(json.dumps(dict(CONFIG, kinds=kinds)), encoding="utf-8")
            with self.assertRaises(ValueError, msg=repr(bad)):
                budget.load_config(path)

    def test_two_responses_for_one_url_both_count(self):
        script = "for (let n = 0; n < 2; n++) fetch('data.bin?x=1', {cache: 'no-store'});"
        rows, _ = render({"heavy.html": PAGE, "app.js": script, "data.bin": b"x" * 9000})
        self.assertGreaterEqual(rows[0]["bytes"], 18000)

    def test_a_browser_that_cannot_start_is_unprepared(self):
        site = build({"index.html": PAGE, "app.js": "1"})
        try:
            with self.assertRaises(Unprepared):
                rendered.check(site, CONFIG, executable="/nonexistent/chromium")
        finally:
            shutil.rmtree(site, ignore_errors=True)

    def test_shipped_config_is_valid(self):
        config = budget.load_config(budget.config_path())
        self.assertEqual(rendered.rendered_budget(budget.kind_of("check.html", config["kinds"])), 2882560)


if __name__ == "__main__":
    unittest.main()
