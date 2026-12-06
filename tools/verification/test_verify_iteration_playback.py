"""Focused synthetic failures for the iteration playback gate."""
import tempfile
from pathlib import Path
import unittest
from unittest import mock

from tools.verification import verify_iteration_playback as gate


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

    def test_stalled_current_time_is_rejected(self):
        rows = [{"src": "http://local/library/a.mp4", "time": 1.0, "paused": False, "error": None}]
        with self.assertRaisesRegex(gate.GateFailure, "stalled"):
            gate.assess_progress([rows, rows], {"http://local/library/a.mp4"})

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
                return [{"src": "http://local/library/a.mp4", "time": self.calls * .1,
                         "error": None}] if "const rows" in script else True
            def wait_for_timeout(self, timeout): self.calls += 1
            calls = 0

        public = {"http://local/library/a.mp4"}
        with mock.patch.object(gate, "_start_real_controls"):
            self.assertIn("advanced", gate.probe(Page(Response("http://host/favicon.ico")),
                                                   "http://host/page", public, 5000))
            with self.assertRaisesRegex(gate.GateFailure, "missing asset"):
                gate.probe(Page(Response("http://host/missing.js")), "http://host/page", public, 5000)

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
                return [{"src": "http://local/library/a.mp4", "time": self.calls * .1,
                         "error": None}] if "const rows" in script else True
            def __init__(self): self.handlers = {}

        with mock.patch.object(gate, "_start_real_controls"):
            with self.assertRaisesRegex(gate.GateFailure, "runtime error: broken replay"):
                gate.probe(Page(), "http://host/page", {"http://local/library/a.mp4"}, 5000)

    def test_main_formats_missing_browser_as_a_gate_failure(self):
        with mock.patch.object(gate, "run", side_effect=gate.Unprepared("Chromium missing")), \
                mock.patch("sys.stderr", new_callable=__import__("io").StringIO) as stderr:
            self.assertEqual(gate.main(["--site", "."]), 2)
        self.assertEqual(stderr.getvalue(), "FAIL: Chromium missing\n")

    def test_controls_keep_polling_until_a_delayed_enabled_control_plays(self):
        class Page:
            def __init__(self): self.polls = 0
            def evaluate(self, script):
                if "ClickedControls" in script:
                    self.polls += 1
                    return self.polls == 3
                return self.polls >= 3
            def wait_for_timeout(self, timeout): pass

        page = Page()
        gate._start_real_controls(page, gate.time.monotonic() + 1)
        self.assertEqual(page.polls, 3)


if __name__ == "__main__":
    unittest.main()
