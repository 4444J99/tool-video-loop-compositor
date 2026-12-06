"""Focused synthetic failures for the iteration playback gate."""
import tempfile
from pathlib import Path
import unittest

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
            (site / "library/manifest.json").write_text('{"clips": []}')
            with self.assertRaisesRegex(gate.GateFailure, "no clips"):
                gate.validate_site(site, [{"slug": "lost", "url": "iterations/lost/"}])

    def test_stalled_current_time_is_rejected(self):
        rows = [{"src": "http://local/library/a.mp4", "time": 1.0, "paused": False, "error": None}]
        with self.assertRaisesRegex(gate.GateFailure, "stalled"):
            gate.assess_progress(rows, rows, {"http://local/library/a.mp4"})

    def test_reused_source_is_rejected(self):
        before = [{"src": "http://local/library/a.mp4", "time": 1.0, "error": None}] * 2
        after = [{"src": "http://local/library/a.mp4", "time": 2.0, "error": None}] * 2
        with self.assertRaisesRegex(gate.GateFailure, "reused"):
            gate.assess_progress(before, after, {"http://local/library/a.mp4"})

    def test_non_public_source_is_rejected(self):
        before = [{"src": "http://private/secret.mp4", "time": 1.0, "error": None}]
        after = [{"src": "http://private/secret.mp4", "time": 2.0, "error": None}]
        with self.assertRaisesRegex(gate.GateFailure, "pinned public"):
            gate.assess_progress(before, after, {"http://local/library/a.mp4"})


if __name__ == "__main__":
    unittest.main()
