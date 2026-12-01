"""Clocking through the commands: play_state saves the clocks in its record and replays them, and clock_display shows
where each loop is in its cycle."""
from __future__ import annotations

import contextlib
import io
import json
import unittest

from simvltanea.authoring import composition, config_digest, play_clock
from tools.media import clock_display
from tools.media.test_play_state import Base, run, run_all

POLYRHYTHM = ("--set", "clocking.mode=sync", "--set", 'clocking.ratios=["1","3/2","2"]',
              "--set", 'clocking.phases=["0","1/4","1/2"]')


def show(*argv) -> tuple[object, str, str]:
    """(exit code or SystemExit message, stdout, stderr) of one clock_display command line."""
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            code = clock_display.main([str(a) for a in argv])
        except SystemExit as exc:
            code = exc.code
    return code, out.getvalue(), err.getvalue()


class RecordTests(Base):
    def test_a_clocked_state_regenerated_from_its_record_is_byte_identical(self):
        code, stdout = run(*self.common, *POLYRHYTHM)
        self.assertEqual(code, 0)
        side = self.sidecar()
        self.assertEqual(side["config"]["clocking"], {"mode": "sync", "master_rate": "1", "cycle_seconds": "4",
                                                      "ratios": ["1", "3/2", "2"], "phases": ["0", "1/4", "1/2"],
                                                      "drift": ["0"], "drift_max": "1/200"})
        self.assertEqual(side["config_sha256"], config_digest(side["config"]))
        self.assertEqual([(x["rate"], x["offset"]) for x in self.load()["loops"]], [("1", "0"), ("3/2", "1"), ("2", "2")])
        self.assertIn("clocking sync: master cycle 4 s, master rate 1, all loops back at their starting phases every 8 s",
                      stdout)
        state, record = self.out.read_bytes(), self.side.read_bytes()
        again = self.tmp / "again.json"
        code, _ = run("--root", self.root, "--out", again, "--config", self.side)
        self.assertEqual(code, 0)
        self.assertEqual(again.read_bytes(), state)
        self.assertEqual((self.tmp / "again.play.json").read_bytes(), record)

    def test_seeded_clocks_replay_from_the_record_and_follow_the_seed(self):
        seeded = ("--set", "clocking.mode=free", "--set", "clocking.drift=seeded", "--set", "clocking.phases=seeded")
        self.assertEqual(run(*self.common, *seeded)[0], 0)
        first = self.out.read_bytes()
        again = self.tmp / "again.json"
        self.assertEqual(run("--root", self.root, "--out", again, "--config", self.side)[0], 0)
        self.assertEqual(again.read_bytes(), first)
        other = self.tmp / "other.json"
        self.assertEqual(run("--root", self.root, "--out", other, "--config", self.side, "--seed", "8")[0], 0)
        rates = lambda path: [(x["rate"], x["offset"]) for x in composition.load_state(path)["loops"]]  # noqa: E731
        self.assertNotEqual(rates(other), rates(again))

    def test_off_prints_no_clocking_line_and_the_record_shows_off(self):
        code, stdout = run(*self.common)
        self.assertEqual(code, 0)
        self.assertNotIn("clocking", stdout)
        self.assertEqual(self.sidecar()["config"]["clocking"]["mode"], "off")

    def test_a_rate_out_of_range_writes_nothing(self):
        code, _, _ = run_all(*self.common, "--set", "clocking.mode=sync", "--set", "clocking.master_rate=5",
                             "--set", 'clocking.ratios=["1","2"]')
        self.assertIn("clocking: loop-2 would play at rate 10", str(code))
        self.assertFalse(self.out.exists() or self.side.exists())

    def test_describe_names_the_rational_settings(self):
        code, stdout = run("--describe")
        self.assertEqual(code, 0)
        self.assertIn("clocking.ratios  [list of rationals 1/16..8]", stdout)
        self.assertIn("clocking.phases  [list of rationals 0..1 (max not included) | even | seeded]", stdout)
        self.assertIn("clocking.master_rate  [rational 1/16..8]", stdout)


class DisplayCommandTests(Base):
    def setUp(self):
        super().setUp()
        self.assertEqual(run(*self.common, *POLYRHYTHM)[0], 0)
        self.state = self.load()
        self.clocking = self.sidecar()["config"]["clocking"]

    def test_the_display_reads_the_record_beside_the_state(self):
        code, stdout, _ = show(self.out, "--at", "0", "--at", "2.5", "--at", "8")
        self.assertEqual(code, 0)
        expected = "\n\n".join(play_clock.clock_display(self.state, frame, self.clocking) for frame in (0, 60, 192))
        self.assertEqual(stdout, expected + "\n")
        self.assertIn("loop-2  3/2   3/2    1      [####....................]  3/16", stdout)

    def test_the_output_is_the_same_every_time_and_names_no_clip(self):
        first = show(self.out, "--at", "5/2", "--width", "10")[1]
        self.assertEqual(show(self.out, "--at", "5/2", "--width", "10")[1], first)
        for source in self.state["sources"]:
            self.assertNotIn(source["id"], first)
            self.assertNotIn(source["path"], first)

    def test_json_gives_the_exact_positions(self):
        code, stdout, _ = show(self.out, "--at", "2.5", "--json")
        self.assertEqual(code, 0)
        data = json.loads(stdout)
        self.assertEqual(data["clocking"], self.clocking)
        loop2 = data["at"][0]["loops"][1]
        self.assertEqual((data["at"][0]["frame"], data["at"][0]["seconds"]), (60, "5/2"))
        self.assertEqual((loop2["loop"], loop2["cycle"], loop2["phase"], loop2["local"], loop2["ratio"]),
                         ("loop-2", 1, "3/16", "19/4", "3/2"))
        self.assertEqual(loop2["seconds_to_boundary"], "13/6")

    def test_without_a_record_only_the_clips_are_shown(self):
        code, stdout, _ = show(self.out, "--at", "1", "--no-record")
        self.assertEqual(code, 0)
        self.assertIn("clocking off: each loop is shown in its clip only", stdout)
        self.assertNotIn("position in cycle", stdout)
        self.side.unlink()
        self.assertEqual(show(self.out, "--at", "1")[1], stdout)

    def test_a_record_of_another_state_and_bad_moments_are_refused(self):
        other = self.tmp / "other.json"
        self.assertEqual(run(*self.common, "--out", other, "--seed", "9")[0], 0)
        code, _, _ = show(self.out, "--record", self.tmp / "other.play.json")
        self.assertIn("describes another state", str(code))
        for at in ("31", "-1", "abc", "1e3", "1/0"):
            with self.subTest(at=at):
                code, stdout, _ = show(self.out, "--at", at)
                self.assertNotEqual(code, 0)
                self.assertEqual(stdout, "")
        self.assertIn("display width", str(show(self.out, "--width", "2")[0]))
        self.assertEqual(show(self.out, "--at", "30")[0], 0)                       # the last frame is allowed


if __name__ == "__main__":
    unittest.main()
