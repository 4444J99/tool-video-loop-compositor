"""Focused synthetic failures for the iteration playback gate."""
import hashlib
import json
import tempfile
from pathlib import Path
import unittest
from unittest import mock

from tools.verification import verify_iteration_playback as gate

PUBLIC_URL = "http://127.0.0.1/library/a.mp4"
PUBLIC_CLIPS = {1: {"a": PUBLIC_URL}}


class IterationPlaybackGateTests(unittest.TestCase):
    def test_catalog_rejects_uncovered_or_malformed_external_replay(self):
        records = ({"slug": "local", "url": "iterations/local/", "kind": "replay"},
                   {"slug": "remote", "url": "https://example.org/", "kind": "deployment"})
        with self.assertRaisesRegex(gate.GateFailure, "deployment contract"):
            gate.classify_catalog(records)

    def test_missing_catalog_page_fails_before_browser(self):
        with tempfile.TemporaryDirectory() as temporary:
            site = Path(temporary)
            (site / "library").mkdir()
            (site / "library/a.mp4").write_bytes(b"a")
            (site / "library/manifest.json").write_text(
                '{"clips": [{"id": "a", "file": "a.mp4", "bytes": 1}]}')
            with self.assertRaisesRegex(gate.GateFailure, "page is missing"):
                gate.validate_site(site, [{"slug": "lost", "url": "iterations/lost/"}])

    def test_staged_replay_omitted_from_catalog_is_rejected(self):
        with tempfile.TemporaryDirectory() as temporary:
            site = Path(temporary)
            (site / "library").mkdir()
            (site / "library/a.mp4").write_bytes(b"a")
            (site / "library/manifest.json").write_text(
                '{"clips": [{"id": "a", "file": "a.mp4", "bytes": 1}]}')
            (site / "iterations/uncatalogued").mkdir(parents=True)
            (site / "iterations/uncatalogued/index.html").write_text("<video>")
            with self.assertRaisesRegex(gate.GateFailure, "omitted from catalog"):
                gate.validate_site(site, [])

    def test_library_index_uses_content_digest_not_catalog_id(self):
        with tempfile.TemporaryDirectory() as temporary:
            site = Path(temporary)
            (site / "library").mkdir()
            (site / "library/a.mp4").write_bytes(b"public")
            (site / "library/manifest.json").write_text(json.dumps({"clips": [
                {"id": "descriptive-id", "file": "a.mp4", "bytes": 6}
            ]}))
            indexed = gate.validate_site(site, [])
        digest = hashlib.sha256(b"public").hexdigest()[:12]
        self.assertEqual(list(indexed), [6])
        self.assertEqual(list(indexed[6]), [digest])

    def test_stalled_current_time_is_rejected(self):
        rows = [{"src": "http://local/library/a.mp4", "time": 1.0, "paused": False, "error": None}]
        with self.assertRaisesRegex(gate.GateFailure, "stalled"):
            gate.assess_progress([rows, rows], {"http://local/library/a.mp4"})

    def test_one_advancing_video_cannot_hide_a_frozen_video(self):
        second = "http://127.0.0.1/library/b.mp4"
        first_frame = [{"id": 0, "src": PUBLIC_URL, "time": 0},
                       {"id": 1, "src": second, "time": 0}]
        next_frame = [{**first_frame[0], "time": 1}, first_frame[1]]
        with self.assertRaisesRegex(gate.GateFailure, "stalled"):
            gate.assess_progress([first_frame, next_frame], {PUBLIC_URL, second})

    def test_loop_wrap_counts_as_playback_progress(self):
        source = "http://local/library/a.mp4"
        samples = [[{"src": source, "time": value, "error": None}]
                   for value in (0.97, 0.09, 0.39)]
        self.assertIn("advanced", gate.assess_progress(samples, {source}))

    def test_reused_source_is_rejected(self):
        before = [{"src": "http://local/library/a.mp4", "time": 1.0, "error": None}] * 2
        after = [{"src": "http://local/library/a.mp4", "time": 2.0, "error": None}] * 2
        with self.assertRaisesRegex(gate.GateFailure, "reused"):
            gate.assess_progress([before, after], {"http://local/library/a.mp4"})

    def test_distinct_blob_urls_with_one_public_identity_are_rejected(self):
        source = "http://local/library/a.mp4"
        before = [{"src": "blob:one", "identity": source, "time": 0, "error": None},
                  {"src": "blob:two", "identity": source, "time": 0, "error": None}]
        after = [{**row, "time": 1} for row in before]
        with self.assertRaisesRegex(gate.GateFailure, "reused"):
            gate.assess_progress([before, after], {source})

    def test_unproven_blob_is_rejected_even_after_public_request(self):
        rows = [{"src": "blob:unrelated", "time": 0, "error": None}]
        later = [{**rows[0], "time": 1}]
        with self.assertRaisesRegex(gate.GateFailure, "pinned public"):
            gate.assess_progress([rows, later], {"http://local/library/a.mp4"})

    def test_non_public_source_is_rejected(self):
        before = [{"src": "http://private/secret.mp4", "time": 1.0, "error": None}]
        after = [{"src": "http://private/secret.mp4", "time": 2.0, "error": None}]
        with self.assertRaisesRegex(gate.GateFailure, "pinned public"):
            gate.assess_progress([before, after], {"http://local/library/a.mp4"})

    def test_probe_ignores_favicon_404_but_reports_page_asset_404(self):
        class Response:
            def __init__(self, url): self.status, self.url = 404, url

        class Page:
            def __init__(self, response): self.handlers, self.response = {}, response
            def route(self, pattern, callback): self.route_pattern = pattern
            def on(self, event, callback): self.handlers[event] = callback
            def add_init_script(self, script): self.script = script
            def goto(self, *args, **kwargs): self.handlers["response"](self.response)
            def wait_for_function(self, *args, **kwargs): pass
            def evaluate(self, script):
                return [{"src": PUBLIC_URL, "time": self.calls * .1, "error": None}]
            def wait_for_timeout(self, timeout): self.calls += 1
            calls = 0

        with mock.patch.object(gate, "_start_real_controls"):
            self.assertIn("advanced", gate.probe(Page(Response("http://host/favicon.ico")),
                                                 "http://host/page", PUBLIC_CLIPS, gate.time.monotonic() + 5))
            with self.assertRaisesRegex(gate.GateFailure, "missing asset"):
                gate.probe(Page(Response("http://host/missing.js")), "http://host/page",
                           PUBLIC_CLIPS, gate.time.monotonic() + 5)

    def test_probe_reports_page_exceptions(self):
        class Page:
            calls = 0
            def route(self, *args): pass
            def on(self, event, callback): self.handlers[event] = callback
            def add_init_script(self, script): pass
            def goto(self, *args, **kwargs): self.handlers["pageerror"]("broken replay")
            def wait_for_function(self, *args, **kwargs): pass
            def wait_for_timeout(self, timeout): self.calls += 1
            def evaluate(self, script):
                return [{"src": PUBLIC_URL, "time": self.calls * .1, "error": None}]
            def __init__(self): self.handlers = {}

        with mock.patch.object(gate, "_start_real_controls"):
            with self.assertRaisesRegex(gate.GateFailure, "runtime error: broken replay"):
                gate.probe(Page(), "http://host/page", PUBLIC_CLIPS, gate.time.monotonic() + 5)

    def test_probe_reports_the_original_failure_when_the_page_also_logged_errors(self):
        class Page:
            def __init__(self): self.handlers = {}
            def route(self, *args): pass
            def on(self, event, callback): self.handlers[event] = callback
            def add_init_script(self, script): pass
            def goto(self, *args, **kwargs): self.handlers["pageerror"]("broken replay")

        def stall(*args):
            raise gate.GateFailure("no visible video had a media source")

        with mock.patch.object(gate, "_start_real_controls", side_effect=stall):
            with self.assertRaises(gate.GateFailure) as caught:
                gate.probe(Page(), "http://host/page", PUBLIC_CLIPS, gate.time.monotonic() + 5)
        message = str(caught.exception)
        self.assertTrue(message.startswith("no visible video had a media source"), message)
        self.assertIn("runtime error: broken replay", message)

    def test_main_formats_missing_browser_as_a_gate_failure(self):
        with mock.patch.object(gate, "run", side_effect=gate.Unprepared("Chromium missing")), \
                mock.patch("sys.stderr", new_callable=__import__("io").StringIO) as stderr:
            self.assertEqual(gate.main(["--site", "."]), 2)
        self.assertEqual(stderr.getvalue(), "FAIL: Chromium missing\n")

    def test_probe_cannot_spend_the_sampling_budget_on_controls(self):
        page = mock.Mock()
        with self.assertRaisesRegex(gate.GateFailure, "no time left"):
            gate.probe(page, "http://127.0.0.1/", PUBLIC_CLIPS, gate.time.monotonic() + .5)
        page.evaluate.assert_not_called()

    def test_browser_traces_final_blob_bytes_and_ignores_hidden_standby(self):
        from playwright.sync_api import Error as BrowserError, sync_playwright

        digest = hashlib.sha256(b"public").hexdigest()[:12]
        clips = {6: {digest: PUBLIC_URL}}
        try:
            executable = gate.browser_executable()
        except gate.Unprepared as error:
            self.skipTest(str(error))
        with sync_playwright() as playwright:
            try:
                browser = gate.silent_launch(playwright.chromium, executable_path=executable,
                                             headless=True, timeout=10000)
            except BrowserError as error:
                self.skipTest(f"installed browser could not start: {error}")
            try:
                page = browser.new_page()
                page.route("http://127.0.0.1/**", lambda route: (
                    route.fulfill(body=b"public") if route.request.url == PUBLIC_URL
                    else route.fulfill(content_type="text/html", body="<iframe></iframe>")))
                page.add_init_script(f"({gate.PROVENANCE_SCRIPT})({json.dumps(clips)})")
                page.goto("http://127.0.0.1/", timeout=5000)
                page.evaluate("""async (url) => {
                  const frame = document.querySelector('iframe');
                  const child = frame.contentWindow;
                  const doc = child.document;
                  const button = doc.createElement('button');
                  button.textContent = 'Play';
                  button.disabled = true;
                  const active = doc.createElement('video');
                  active.preload = 'none';
                  const slow = doc.createElement('video');
                  slow.preload = 'none';
                  const standby = doc.createElement('video');
                  standby.style.opacity = 0;
                  doc.body.append(button, active, slow, standby);

                  const bytes = await (await fetch(url)).arrayBuffer();
                  const blob = new Blob([bytes]);
                  const transfer = new child.DataTransfer();
                  transfer.items.add(new child.File([blob], 'a.mp4'));
                  const pinned = child.URL.createObjectURL(transfer.files[0]);
                  const unrelated = child.URL.createObjectURL(new child.Blob(['random']));
                  window.fixture = {pinned, unrelated, clicks: 0};

                  // Simulate the playback state here. This test isolates the DOM
                  // probe and provenance hooks from video decoder availability.
                  button.onclick = () => {
                    fixture.clicks++;
                    active.src = pinned;
                    Object.defineProperty(active, 'paused', {value: false});
                    slow.src = pinned;
                    Object.defineProperty(slow, 'paused', {value: true, configurable: true});
                    setTimeout(() => Object.defineProperty(slow, 'paused', {value: false}), 300);
                  };
                  setTimeout(() => { button.disabled = false; }, 250);
                }""", PUBLIC_URL)
                gate._start_real_controls(page, {PUBLIC_URL}, 5000)
                rows = page.evaluate(gate.VIDEO_STATE)
                self.assertEqual([row["identity"] for row in rows], [PUBLIC_URL, PUBLIC_URL])
                self.assertTrue(all(not row["paused"] for row in rows))
                self.assertEqual(page.evaluate("fixture.clicks"), 1)
                self.assertFalse(page.evaluate("""() => {
                  const child = document.querySelector('iframe').contentWindow;
                  return child.__iterationPlayback.sources.has(fixture.unrelated);
                }"""))
            finally:
                browser.close()


if __name__ == "__main__":
    unittest.main()
