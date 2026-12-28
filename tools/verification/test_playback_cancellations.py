"""Offline cancellation matching for saved macOS WebKit playback reports (#886)."""
from __future__ import annotations

import unittest

from tools.verification import playback_cancellations as pc

URL = "blob:http://127.0.0.1:9/aaaa-bbbb"


def deck(deck_id="loop-2", index=1, url=URL, wall_state=None, **overrides):
    row = {
        "id": deck_id, "deck": index, "active": False, "populated": True,
        "paused": False, "weight": 0.0, "src": url, "currentSrc": url,
        "progress": {"url": url, "epoch": 1, "foreground": False, "mediaTime": 0.1},
    }
    row.update(overrides)
    return row


def sample(wall, decks):
    return {"wall": wall, "decks": decks}


def report(samples, events, failures):
    return {"phase": "sustained", "samples": samples, "events": events,
            "requestFailures": failures}


def failure(wall, url=URL, error="cancelled", phase="controls"):
    return {"wall": wall, "phase": phase, "url": url,
            "failure": {"errorText": error}}


class CancellationDialectTests(unittest.TestCase):
    def test_only_cancelled_and_aborted_qualify(self):
        self.assertTrue(pc.is_cancellation(failure(0)))
        self.assertTrue(pc.is_cancellation(failure(0, error="net::ERR_ABORTED")))
        self.assertFalse(pc.is_cancellation(
            failure(0, error="The operation couldn’t be completed. (WebKitBlobResource error 1.)")))
        self.assertFalse(pc.is_cancellation(failure(0, error="net::ERR_FAILED")))


class MatchTests(unittest.TestCase):
    def test_visible_incoming_deck_matches_issue_886_shape(self):
        # Mirrors run 51775144181 attempt 1 controls: visible fading-in deck,
        # cancel, retirement +91 ms, handoff-deferred in the fade phase.
        rep = report(
            samples=[
                sample(900, [deck(weight=0.47, active=False,
                                  progress={"url": URL, "epoch": 1, "foreground": True,
                                            "mediaTime": 0.1})]),
                sample(1200, [deck(src="", currentSrc=URL, paused=True, populated=False,
                                   weight=0,
                                   progress={"url": URL, "epoch": 1, "foreground": False,
                                             "mediaTime": 0.1})]),
            ],
            events=[
                {"type": "resource-retired", "id": "loop-2", "wall": 1091, "url": URL,
                 "readyState": 0, "paused": True},
                {"type": "handoff-deferred", "id": "loop-2", "wall": 1094, "url": URL,
                 "phase": "fade", "visible": True, "noProgressMs": 800},
            ],
            failures=[failure(1000)],
        )
        (row,) = pc.scan_report(rep, "controls.json")
        self.assertEqual(row["deck"], "loop-2/1")
        self.assertEqual(row["visibility"], "visible")
        self.assertEqual(row["weight"], 0.47)
        self.assertEqual(row["stateWall"], 900)
        self.assertEqual(row["lastPlayWall"], 900)
        self.assertEqual(row["lastPlayDeltaMs"], 100)
        self.assertEqual(row["retireOffsetMs"], 91)
        self.assertEqual(row["phase"], "controls")
        self.assertEqual(row["handoff"]["type"], "handoff-deferred")
        self.assertEqual(row["handoff"]["phase"], "fade")

    def test_hidden_standby_is_not_visible(self):
        rep = report(
            samples=[sample(500, [deck(weight=0, active=False, populated=True,
                                        progress={"url": URL, "epoch": 2,
                                                  "foreground": False, "mediaTime": 3.0})])],
            events=[{"type": "resource-retired", "id": "loop-2", "wall": 700, "url": URL}],
            failures=[failure(600)],
        )
        (row,) = pc.scan_report(rep)
        self.assertEqual(row["visibility"], "hidden")
        self.assertEqual(row["retireOffsetMs"], 100)

    def test_missing_deck_and_retirement_evidence(self):
        rep = report(
            samples=[sample(100, [deck(url="blob:http://x/other", currentSrc="blob:http://x/other")])],
            events=[],
            failures=[failure(200, url="blob:http://x/unseen")],
        )
        (row,) = pc.scan_report(rep)
        self.assertIsNone(row["deck"])
        self.assertEqual(row["visibility"], "unknown")
        self.assertIsNone(row["lastPlayWall"])
        self.assertIsNone(row["retireOffsetMs"])
        self.assertEqual(row["retirements"], 0)

    def test_retirement_before_cancel_reports_negative_offset(self):
        rep = report(
            samples=[sample(400, [deck(weight=0)])],
            events=[{"type": "resource-retired", "id": "loop-2", "wall": 350, "url": URL}],
            failures=[failure(500)],
        )
        (row,) = pc.scan_report(rep)
        self.assertEqual(row["retireOffsetMs"], -150)

    def test_paused_deck_has_no_last_play(self):
        rep = report(
            samples=[sample(400, [deck(paused=True, weight=0)])],
            events=[],
            failures=[failure(500)],
        )
        (row,) = pc.scan_report(rep)
        self.assertIsNone(row["lastPlayWall"])

    def test_blob_error_is_not_a_cancellation_row(self):
        rep = report(
            samples=[],
            events=[],
            failures=[failure(100, error="The operation couldn’t be completed. (WebKitBlobResource error 1.)")],
        )
        self.assertEqual(pc.scan_report(rep), [])

    def test_table_renders(self):
        rep = report(
            samples=[sample(900, [deck(weight=0.5,
                                        progress={"url": URL, "epoch": 1,
                                                  "foreground": True, "mediaTime": 0.2})])],
            events=[{"type": "resource-retired", "id": "loop-2", "wall": 1000, "url": URL}],
            failures=[failure(950)],
        )
        table = pc.render_table(pc.scan_report(rep, "r.json"))
        self.assertIn("visible", table)
        self.assertIn("loop-2/1", table)
        self.assertIn("+50ms", table)


if __name__ == "__main__":
    unittest.main()
