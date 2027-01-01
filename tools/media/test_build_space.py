"""Session grouping and the people/speech screen, on synthetic records only."""
from __future__ import annotations

import contextlib
import io
import json
import pathlib
import re
import shutil
import subprocess
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

from simvltanea import subprocess_retry as retry
from simvltanea.media_metadata import metadata_problem
from tools.media import build_public_demo as demo
from tools.media import build_space, screen_music

OPTIONS = demo.build_parser().parse_args(["--root", "unused", "--out", "unused"])
RECORD = {"needs_review": False, "analysis": {
    "safety": {"verdict": "clear", "categories": []},
    "privacy": {**{flag: False for flag in demo.PRIVACY_FLAGS}, "sharing_sensitivity": "low"},
    "people": {"count": "0", "faces_visible": False, "minors_apparent": False}}}
QUIET = {"screened": True, "has_audio": True, "speech": False, "flags": [], "low_confidence": False}
CLEAR = {"windows": 4, "music": 0, "speech": 0, "max_speech": 0.1, "tops": {"wind": 4},
         "peaks": {"wind": 0.9, "speech": 0.1}}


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

    def test_fewer_than_one_clip_per_session_is_refused(self):
        for value in ("0", "-2"):
            with self.subTest(value=value), tempfile.TemporaryDirectory() as folder:
                out = pathlib.Path(folder, "page")
                with contextlib.redirect_stderr(io.StringIO()) as said, self.assertRaises(SystemExit):
                    build_space.main(["--root", folder, "--out", str(out), "--exclude", "held", "--music", "music",
                                      "--record", "record.json", "--clips-per-session", value, "--dry-run"])
                self.assertIn("--clips-per-session must be at least 1", said.getvalue())

    def test_long_sessions_are_sampled_across_their_length(self):
        self.assertEqual(build_space.spread(list(range(12)), 4), [0, 3, 6, 9])
        self.assertEqual(build_space.spread([1, 2], 4), [1, 2])

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.work = pathlib.Path(directory.name).resolve()

    def synthetic_root(self, *, held="", verdict=..., sensitivity="low"):
        """A private root with one clip whose tag stem is upper case, and ``main()``'s arguments for it."""
        name = "AAAAAAAA-0000-4000-8000-000000000001"
        root = pathlib.Path(tempfile.mkdtemp(dir=self.work))
        privacy = {**RECORD["analysis"]["privacy"], "sharing_sensitivity": sensitivity}
        if sensitivity is None:
            del privacy["sharing_sensitivity"]
        for kind, record in (("tags", {**RECORD, "analysis": {**RECORD["analysis"], "privacy": privacy}}),
                             ("audio", QUIET)):
            (root / "analysis" / kind).mkdir(parents=True)
            (root / "analysis" / kind / f"{name}.json").write_text(json.dumps(record), encoding="utf-8")
        (root / "originals" / name).mkdir(parents=True)
        (root / "originals" / name / f"{name}.mov").write_bytes(b"synthetic")
        holds, music = self.work / f"{root.name}.held", self.work / f"{root.name}.music"
        holds.write_text(held, encoding="utf-8")
        verdicts = {name.lower(): CLEAR} if verdict is ... else verdict
        music.write_text(json.dumps(verdicts), encoding="utf-8")
        records = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, records)
        return root, ["--root", str(root), "--out", f"{root}-page", "--exclude", str(holds), "--music", str(music),
                      "--record", str(records / "selection.json")]

    def run_main(self, arguments):
        with mock.patch.object(build_space, "capture_time", return_value=datetime(2000, 1, 1, tzinfo=timezone.utc)):
            with contextlib.redirect_stdout(io.StringIO()) as said:
                build_space.main(arguments)
        return json.loads(said.getvalue())

    def build(self, **options):
        """Dry-run ``main()`` on the synthetic clip; return how many clips it would show."""
        _, arguments = self.synthetic_root(**options)
        return self.run_main([*arguments, "--dry-run"])["clips_shown"]

    def test_a_held_clip_never_reaches_the_encoder_or_the_page(self):
        name = "aaaaaaaa-0000-4000-8000-000000000001"
        for held, encoded in (("", 1), (name, 0)):
            with self.subTest(held=held):
                root, arguments = self.synthetic_root(held=held)
                with mock.patch.object(build_space, "encode_session", side_effect=lambda originals, preview:
                                       preview.write_bytes(b"invented preview")) as encoder:
                    self.run_main(arguments)
                self.assertEqual(encoder.call_count, encoded)
                data = (pathlib.Path(f"{root}-page") / "space-data.js").read_text(encoding="utf-8")
                self.assertEqual(data.count('"media"'), encoded)
                selection = json.loads(pathlib.Path(arguments[-1]).read_text(encoding="utf-8"))
                self.assertEqual(sum(map(len, selection["sessions"])), encoded)

    def test_a_screened_clip_is_shown(self):
        self.assertEqual(self.build(), 1)

    def test_a_hold_matches_in_any_case_and_after_a_byte_order_mark(self):
        name = "aaaaaaaa-0000-4000-8000-000000000001"
        for held in (name, name.upper(), "\ufeff" + name + "\n"):
            with self.subTest(held=ascii(held)):
                self.assertEqual(self.build(held=held), 0)

    def test_a_hold_entry_that_is_not_a_uuid_stops_the_build(self):
        with self.assertRaisesRegex(SystemExit, "not clip uuids"):
            self.build(held="aaaaaaaa-0000-4000-8000-000000000001,")

    def test_both_the_hold_list_and_the_music_verdicts_are_required(self):
        for given in (["--exclude", "held"], ["--music", "music"]):
            with self.subTest(given=given[0]), contextlib.redirect_stderr(io.StringIO()), \
                    self.assertRaises(SystemExit):
                build_space.main(["--root", "r", "--out", "o", "--record", "record.json", "--dry-run", *given])

    def test_a_clip_is_held_unless_its_verdict_heard_no_music(self):
        name = "AAAAAAAA-0000-4000-8000-000000000001"
        for verdict in ({}, {name: {**CLEAR, "music": 1}}, {name: {**CLEAR, "windows": 0}},
                        {name: {"windows": 4}}, {name: True},
                        {name: CLEAR, name.lower(): {**CLEAR, "music": 2}}):
            with self.subTest(verdict=verdict):
                self.assertEqual(self.build(verdict=verdict), 0)

    def test_speech_heard_by_the_sound_classifier_holds_a_clip_the_transcript_passed(self):
        name = "AAAAAAAA-0000-4000-8000-000000000001"
        unrecorded = [{key: value for key, value in CLEAR.items() if key != gone} for gone in ("speech", "max_speech")]
        for verdict in ({**CLEAR, "speech": 1}, {**CLEAR, "max_speech": 0.28}, *unrecorded):
            with self.subTest(verdict=verdict):
                self.assertEqual(self.build(verdict={name: verdict}), 0)

    def test_music_or_a_voice_under_a_louder_sound_holds_a_clip(self):
        for label, peak, clear in (("music", 0.16, False), ("chime", 0.5, False), ("whispering", 0.28, False),
                                   ("baby_crying", 0.9, False), ("music", 0.15, True), ("whispering", 0.27, True),
                                   ("rain", 0.9, True), ("bicycle_bell", 0.9, True)):
            with self.subTest(label=label, peak=peak):
                self.assertIs(build_space.sound_clear({**CLEAR, "peaks": {label: peak}}), clear)

    def test_a_peak_just_over_a_limit_survives_the_classifier_line_and_holds_the_clip(self):
        swift = screen_music.sound_classify.SWIFT_SOURCE.read_text()
        self.assertEqual(re.findall(r'%\.(\d+)f', swift), ["17", "17"], "the classifier must not round what it prints")
        for label, peak in (("music", 0.1504), ("whispering", 0.2704)):
            with self.subTest(label=label):
                line = f"a.wav windows=3 speechTop=0 maxSpeech={0.0:.17f} peaks={label}:{peak:.17f} | water:3"
                verdict = screen_music.verdict(screen_music.sound_classify.parse_line(line))
                self.assertFalse(build_space.sound_clear(verdict))

    def test_a_top_label_is_judged_again_whatever_the_stored_counts_say(self):
        for label in ("piano", "cowbell", "church_bell", "whispering", "baby_crying", "laughter", "babble"):
            with self.subTest(label=label):
                self.assertFalse(build_space.sound_clear({**CLEAR, "tops": {"wind": 3, label: 1}}))

    def test_a_verdict_from_an_older_screen_or_with_odd_peaks_is_held(self):
        stale = [{key: value for key, value in CLEAR.items() if key != gone} for gone in ("tops", "peaks")]
        for verdict in (*stale, {**CLEAR, "peaks": {}}, {**CLEAR, "peaks": {"wind": "0.9"}}, {**CLEAR, "tops": []}):
            with self.subTest(verdict=verdict):
                self.assertFalse(build_space.sound_clear(verdict))

    def test_one_unreadable_original_is_counted_and_the_rest_are_built(self):
        names = ["AAAAAAAA-0000-4000-8000-000000000001", "BBBBBBBB-0000-4000-8000-000000000002"]
        root = self.work / "root"
        (root / "analysis" / "tags").mkdir(parents=True)
        (root / "analysis" / "audio").mkdir()
        for name in names:
            (root / "analysis" / "tags" / f"{name}.json").write_text(json.dumps(RECORD), encoding="utf-8")
            (root / "analysis" / "audio" / f"{name}.json").write_text(json.dumps(QUIET), encoding="utf-8")
            (root / "originals" / name).mkdir(parents=True)
            (root / "originals" / name / f"{name}.mov").write_bytes(b"synthetic")
        when = datetime(2000, 1, 1, tzinfo=timezone.utc)
        with mock.patch.object(build_space, "capture_time", side_effect=[demo.Failure("unreadable_media"), when]):
            _, sessions, dated, undated, unreadable = build_space.eligible_sessions(root, set(), OPTIONS, 60)
        self.assertEqual((sessions, dated, undated, unreadable), ([[names[1]]], 1, 0, 1))

    def test_a_gap_that_is_negative_or_not_a_number_is_refused(self):
        for main in (build_space.main, screen_music.main):
            for value in ("-1", "nan", "inf"):
                with self.subTest(value=value), contextlib.redirect_stderr(io.StringIO()) as said, \
                        self.assertRaises(SystemExit):
                    main(["--root", "r", "--out", "o", "--exclude", "held", f"--gap-minutes={value}"]
                         + (["--music", "music", "--record", "record.json"] if main is build_space.main else []))
                self.assertIn("finite number of minutes", said.getvalue())

    def test_the_screen_writes_no_verdict_for_a_clip_it_could_not_read(self):
        originals = {name: self.work / f"{name}.mov" for name in ("read", "broken")}

        def extract(original, wav):
            if original.name == "broken.mov":
                raise RuntimeError("ffmpeg failed to decode")
            wav.write_bytes(b"wav")

        line = "0001.wav windows=3 speechTop=0 maxSpeech=0.010000 peaks=wind:0.900,music:0.200 | wind:3\n"
        out = self.work / "verdicts.json"
        holds = self.work / "held"
        holds.write_text("", encoding="utf-8")
        with mock.patch.object(screen_music.build_space, "eligible_sessions",
                               return_value=(originals, [list(originals)], 2, 0, 0)), \
                mock.patch.object(screen_music.sound_classify, "compile_classifier", return_value=self.work / "c"), \
                mock.patch.object(screen_music.sound_classify, "extract_wav", side_effect=extract), \
                mock.patch.object(screen_music.subprocess, "run",
                                  return_value=subprocess.CompletedProcess([], 0, line, "")), \
                contextlib.redirect_stdout(io.StringIO()):
            screen_music.main(["--root", str(self.work / "root"), "--out", str(out), "--exclude", str(holds)])
        written = json.loads(out.read_text(encoding="utf-8"))
        self.assertEqual(list(written), ["read"])
        self.assertEqual(written["read"]["peaks"], {"wind": 0.9, "music": 0.2})

    def test_high_or_unrated_sharing_sensitivity_is_held(self):
        for level, shown in (("moderate", 1), ("high", 0), (None, 0), ("odd", 0)):
            with self.subTest(level=level):
                self.assertEqual(self.build(sensitivity=level), shown)

    def test_singing_counts_as_music_and_a_missing_classifier_writes_nothing(self):
        tops = {"wind": 2, "singing": 1, "music": 1, "piano": 1}
        entry = {"windows": 5, "speech_top": 0, "max_speech": 0.05, "tops": tops, "peaks": {"wind": 0.9}}
        self.assertEqual(screen_music.verdict(entry), {"windows": 5, "speech": 0, "max_speech": 0.05, "music": 3,
                                                       "tops": tops, "peaks": {"wind": 0.9}})
        with mock.patch.object(screen_music.sound_classify, "compile_classifier", return_value=None):
            with self.assertRaisesRegex(SystemExit, "no verdict file"):
                screen_music.classify({}, self.work)

    def test_output_in_another_checkout_or_over_an_earlier_build_is_refused(self):
        checkout = self.work / "other"
        subprocess.run(["git", "init", "-q", str(checkout)], check=True)
        with self.assertRaises(SystemExit):
            build_space.resolve_out(checkout / "page", self.work / "root")
        earlier = self.work / "page"
        earlier.mkdir()
        (earlier / "space-data.js").write_text("earlier", encoding="utf-8")
        with self.assertRaises(SystemExit):
            build_space.resolve_out(earlier, self.work / "root")

    def test_output_under_the_private_root_is_refused_in_any_spelling(self):
        # The default macOS volume ignores case and Unicode composition, so another spelling names the same folder.
        for root_name, alias in (("PrivateMedia", "PrivateMedia"), ("PrivateMedia", "privatemedia"),
                                 ("caf\u00e9-media", "cafe\u0301-media")):
            root = self.work / root_name
            root.mkdir(exist_ok=True)
            for out in (self.work / alias, self.work / alias / "preview"):
                with self.assertRaisesRegex(SystemExit, "outside the private root", msg=ascii(str(out))):
                    build_space.resolve_out(out, root)
        sibling = self.work / "PrivateMedia-page"
        self.assertEqual(build_space.resolve_out(sibling, self.work / "PrivateMedia"), sibling)

    def test_an_interrupted_build_leaves_nothing_behind(self):
        out = self.work / "page"
        with mock.patch.object(build_space, "encode_session", side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                build_space.write_generation(out, self.work / "root", [[self.work / "a.mov"]], "note", {},
                                             self.record_path())
        self.assertEqual(list(self.work.iterdir()), [])

    def record_path(self):
        """A record path in its own temporary folder, outside ``self.work``, which holds the test's ``--out``."""
        records = pathlib.Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, records)
        return records / "selection.json"

    def write_page(self, out, record):
        with mock.patch.object(build_space, "encode_session",
                               side_effect=lambda originals, preview: preview.write_bytes(b"invented preview")):
            build_space.write_generation(out, self.work / "root", [[self.work / "a.mov"]], "note",
                                         {"sessions": [["invented-clip"]]}, record)

    def test_nothing_private_is_written_beside_the_page(self):
        out, record = self.work / "page", self.record_path()
        self.write_page(out, record)
        self.assertEqual(sorted(path.name for path in out.rglob("*")),
                         sorted([*build_space.space_files(), "space-data.js"]))
        self.assertEqual(json.loads(record.read_text(encoding="utf-8")), {"sessions": [["invented-clip"]]})
        self.assertEqual(list(self.work.iterdir()), [out])

    def test_a_record_anywhere_under_the_folder_holding_the_page_is_refused(self):
        out = self.work / "page"
        link = self.record_path().parent / "link"
        link.symlink_to(self.work)
        for record in (self.work / "r.json", out / "r.json", self.work / "deeper" / "r.json", link / "r.json"):
            with self.subTest(record=record.relative_to(record.parents[1])):
                with self.assertRaisesRegex(SystemExit, "outside the folder that holds --out"):
                    self.write_page(out, record)
        self.assertEqual(list(self.work.iterdir()), [])

    def test_an_earlier_selection_record_is_not_written_over(self):
        out, record = self.work / "page", self.record_path()
        record.write_text("earlier", encoding="utf-8")
        with self.assertRaisesRegex(SystemExit, "already exists"):
            self.write_page(out, record)
        self.assertFalse(out.exists())
        self.assertEqual(record.read_text(encoding="utf-8"), "earlier")

    def test_the_record_is_written_after_the_page_and_a_failed_write_leaves_neither(self):
        out, record = self.work / "page", self.record_path()

        def fail(path, selection):
            self.assertTrue((out / "space-data.js").is_file())  # the page was already in place
            raise OSError("disk full")

        with mock.patch.object(build_space, "write_record", side_effect=fail), self.assertRaises(OSError):
            self.write_page(out, record)
        self.assertEqual(list(self.work.iterdir()), [])
        self.assertFalse(record.exists())

    def test_previews_drop_the_originals_tags(self):
        original, preview = self.work / "tagged.mov", self.work / "preview.mp4"
        retry.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc=size=320x240:duration=1",
                        "-f", "lavfi", "-i", "sine=duration=1", "-metadata", "title=invented",
                        "-metadata:s:v", "handler_name=invented", "-c:v", "libx264", "-c:a", "aac",
                        str(original)], check=True)
        build_space.encode_session([original], preview)
        self.assertIsNone(metadata_problem(preview, demo.run_ffprobe(preview)))
        self.assertNotIn(b"invented", preview.read_bytes())

    def test_previews_cap_highlights_under_the_turn_flash_threshold(self):
        original, preview = self.work / "bands.mov", self.work / "bands-preview.mp4"
        # Three vertical bands: black (0), midtone below HIGHLIGHT_KNEE (80), and pure white (255).
        bands = "format=rgb24,geq=r='if(lt(X,80),0,if(lt(X,160),80,255))':g='if(lt(X,80),0,if(lt(X,160),80,255))':b='if(lt(X,80),0,if(lt(X,160),80,255))'"
        retry.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "color=c=black:s=240x320:r=24:d=1",
                   "-f", "lavfi", "-i", "sine=duration=1", "-vf", f"{bands},format=yuv420p",
                   "-c:v", "libx264", "-crf", "10", "-c:a", "aac", str(original)], check=True)
        build_space.encode_session([original], preview)
        raw = retry.run(["ffmpeg", "-v", "error", "-i", str(preview), "-vframes", "1",
                         "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
                        check=True, capture_output=True).stdout
        self.assertEqual(len(raw), build_space.WIDTH * build_space.HEIGHT * 3)

        def band_mean(x0: int, x1: int) -> float:
            total, count = 0, 0
            for y in range(60, 260):
                row = y * build_space.WIDTH * 3
                for x in range(x0, x1):
                    at = row + x * 3
                    total += raw[at] + raw[at + 1] + raw[at + 2]
                    count += 3
            return total / count

        dark = band_mean(10, 70)
        mid = band_mean(90, 150)
        bright = band_mean(170, 230)
        self.assertLess(dark, 10)
        self.assertGreaterEqual(mid, 74)
        self.assertLessEqual(mid, 86)
        self.assertGreaterEqual(bright, 155)
        self.assertLessEqual(bright, build_space.HIGHLIGHT_CAP + 2)
        # Drawn at direct face gain (0.95 * 0.55 = 0.5225), relative luminance stays under the 0.10 flash step.
        drawn = (bright / 255.0) * 0.95 * 0.55
        luminance = drawn / 12.92 if drawn <= 0.04045 else ((drawn + 0.055) / 1.055) ** 2.4
        self.assertLess(luminance, 0.10)

    def test_previews_preserve_hue_under_the_highlight_shoulder(self):
        original, preview = self.work / "colours.mov", self.work / "colours-preview.mp4"
        # Three vertical bands: bright blue sky (120,165,240), bright red (240,60,40), midtone (50,80,100).
        bands = (
            "format=rgb24,"
            "geq=r='if(lt(X,80),120,if(lt(X,160),240,50))':"
            "g='if(lt(X,80),165,if(lt(X,160),60,80))':"
            "b='if(lt(X,80),240,if(lt(X,160),40,100))'"
        )
        retry.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "color=c=black:s=240x320:r=24:d=1",
                   "-f", "lavfi", "-i", "sine=duration=1", "-vf", f"{bands},format=yuv420p",
                   "-c:v", "libx264", "-crf", "10", "-c:a", "aac", str(original)], check=True)
        build_space.encode_session([original], preview)
        raw = retry.run(["ffmpeg", "-v", "error", "-i", str(preview), "-vframes", "1",
                         "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
                        check=True, capture_output=True).stdout

        def band_rgb(x0: int, x1: int) -> tuple[float, float, float]:
            totals = [0, 0, 0]
            count = 0
            for y in range(60, 260):
                row = y * build_space.WIDTH * 3
                for x in range(x0, x1):
                    at = row + x * 3
                    totals[0] += raw[at]
                    totals[1] += raw[at + 1]
                    totals[2] += raw[at + 2]
                    count += 1
            return tuple(t / count for t in totals)

        sky = band_rgb(10, 70)
        red = band_rgb(90, 150)
        mid = band_rgb(170, 230)
        # Every output channel stays capped at or below HIGHLIGHT_CAP (allowing small H.264 rounding).
        self.assertLessEqual(max(*sky, *red), build_space.HIGHLIGHT_CAP + 2, (sky, red))
        # Hue-preserving scaling keeps B/R ~ 2.0 on the sky (per-channel compression collapses it to ~1.38).
        self.assertGreater(sky[2] / sky[0], 1.80, sky)
        self.assertLess(sky[2] / sky[0], 2.20, sky)
        # Bright red keeps R/G ~ 4.0 (per-channel compression collapses it to ~2.7).
        self.assertGreater(red[0] / red[1], 3.3, red)
        # Midtone below HIGHLIGHT_KNEE stays untouched.
        for channel, expected in zip(mid, (50, 80, 100)):
            self.assertAlmostEqual(channel, expected, delta=6, msg=(mid, expected))


if __name__ == "__main__":
    unittest.main()
