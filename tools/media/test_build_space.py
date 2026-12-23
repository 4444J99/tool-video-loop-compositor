"""Session grouping and the people/speech screen, on synthetic records only."""
from __future__ import annotations

import unittest
from datetime import datetime, timedelta, timezone

from tools.media import build_public_demo as demo
from tools.media import build_space

OPTIONS = demo.build_parser().parse_args(["--root", "unused", "--out", "unused"])
RECORD = {"needs_review": False, "analysis": {
    "safety": {"verdict": "clear", "categories": []},
    "privacy": {flag: False for flag in demo.PRIVACY_FLAGS},
    "people": {"count": "0", "faces_visible": False, "minors_apparent": False}}}
QUIET = {"screened": True, "has_audio": True, "speech": False, "flags": [], "low_confidence": False}


class BuildSpaceTests(unittest.TestCase):
    def test_sessions_split_on_gaps_in_capture_order(self):
        start = datetime(2000, 1, 1, tzinfo=timezone.utc)
        timed = [(start + timedelta(minutes=m), str(m)) for m in (200, 0, 30, 91)]
        self.assertEqual(build_space.group_sessions(timed, 60), [["0", "30"], ["91"], ["200"]])

    def test_only_explicitly_personless_and_speechless_clips_pass(self):
        self.assertTrue(build_space.screened(RECORD, QUIET, OPTIONS))
        for key, value in (("count", "1"), ("faces_visible", None), ("minors_apparent", True)):
            record = {**RECORD, "analysis": {**RECORD["analysis"],
                                             "people": {**RECORD["analysis"]["people"], key: value}}}
            self.assertFalse(build_space.screened(record, QUIET, OPTIONS), key)
        for key, value in (("speech", True), ("screened", False), ("flags", ["x"]), ("low_confidence", True)):
            self.assertFalse(build_space.screened(RECORD, {**QUIET, key: value}, OPTIONS), key)
        self.assertFalse(build_space.screened(RECORD, None, OPTIONS))

    def test_long_sessions_are_sampled_across_their_length(self):
        self.assertEqual(build_space.spread(list(range(12)), 4), [0, 3, 6, 9])
        self.assertEqual(build_space.spread([1, 2], 4), [1, 2])


if __name__ == "__main__":
    unittest.main()
