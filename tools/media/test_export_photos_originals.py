"""Destination policy and receipts of the PhotoKit originals export, on synthetic folders with a fake helper."""
import contextlib
import io
import os
import pathlib
import tempfile
import unittest

from tools.media import export_photos_originals as originals
from tools.media.play_state import clip_receipt

IDS = [f"{n:08d}-0000-0000-0000-000000000000/L0/001" for n in range(1, 7)]
EXTERNAL = originals.Volume("/Volumes/Synthetic", False, False, False)


class FakeHelper:
    def __init__(self, code: int = 0) -> None:
        self.code, self.calls = code, []

    def __call__(self, command):
        self.calls.append(command)
        if self.code:
            return self.code, ""
        dest = pathlib.Path(command[command.index("--dest") + 1])
        dest.mkdir(exist_ok=True)
        (dest / originals.MARKER).touch()
        lines = []
        for flag, value in zip(command, command[1:]):
            if flag == "--id":
                uuid = value.split("/")[0]
                folder = dest / "originals" / uuid
                folder.mkdir(parents=True)
                (folder / f"{uuid}.mov").write_bytes(b"movie")
                (folder / f"{uuid}.heic").write_bytes(b"still")
                lines.append(f"ok {value}")
        return 0, "\n".join(lines)


class ExportOriginalsTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.base = pathlib.Path(os.path.realpath(temporary.name))
        self.helper = FakeHelper()

    def run_main(self, dest, *extra, facts=EXTERNAL):
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            return originals.main(["--helper", "fake", "--dest", str(dest), *extra], volume=lambda _: facts,
                                  helper=self.helper, probe_video=lambda _: {"duration": 2.5})

    def assert_refused(self, dest, reason, facts=EXTERNAL):
        with self.assertRaises(SystemExit) as caught:
            self.run_main(dest, "--id", IDS[0], facts=facts)
        self.assertIn(reason, str(caught.exception.code))
        self.assertEqual(self.helper.calls, [])

    def test_accepted_destination_gets_receipts_the_screening_reader_accepts(self):
        dest = self.base / "new"
        self.assertEqual(self.run_main(dest, "--id", IDS[0]), 0)
        clip_receipt(dest, IDS[0].split("/")[0], verify=True)

    def test_volume_refusals(self):
        for facts, reason in ((EXTERNAL._replace(internal=True), "internal disk"),
                              (EXTERNAL._replace(system_device=True), "internal disk"),
                              (EXTERNAL._replace(disk_image=True), "disk image"),
                              (EXTERNAL._replace(mount="/System/Volumes/Data"), "under /Volumes"),
                              (None, "could not be identified")):
            with self.subTest(facts=facts):
                self.assert_refused(self.base / "new", reason, facts)

    def test_git_checkout_is_refused_for_a_directory_and_a_worktree_file(self):
        (self.base / "repo" / ".git").mkdir(parents=True)
        (self.base / "repo" / ".gitignore").write_text("var/\n", encoding="utf-8")
        (self.base / "repo" / "var").mkdir()
        (self.base / "tree").mkdir()
        (self.base / "tree" / ".git").write_text("gitdir: elsewhere\n", encoding="utf-8")
        for dest in (self.base / "repo" / "var" / "new", self.base / "tree" / "new"):
            with self.subTest(dest=dest.parent.name):
                self.assert_refused(dest, "git checkout")

    def test_photos_library_is_refused(self):
        (self.base / "A.photoslibrary").mkdir()
        self.assert_refused(self.base / "A.photoslibrary" / "new", "Photos library")

    def test_symlinks_and_dot_dot_are_refused(self):
        (self.base / "real").mkdir()
        (self.base / "link").symlink_to(self.base / "real", target_is_directory=True)
        self.assert_refused(self.base / "link" / "new", "symlink")
        self.assert_refused(f"{self.base}/real/../new", "'..'")
        marked = self.base / "marked"
        marked.mkdir()
        (marked / originals.MARKER).touch()
        (marked / "originals").symlink_to(self.base / "real", target_is_directory=True)
        self.assert_refused(marked, "symlink")

    def test_existing_folders_and_export_roots_are_refused(self):
        album = self.base / "album"
        (album / "originals").mkdir(parents=True)
        self.assert_refused(album, "already exists")
        self.assert_refused(album / "new", "inside an export root")

    def test_more_than_five_assets_are_refused(self):
        six = [argument for photos_id in IDS for argument in ("--id", photos_id)]
        for extra in (six, ["--count", "0"], ["--count", "6"]):
            with self.subTest(extra=extra[:2]), self.assertRaises(SystemExit):
                self.run_main(self.base / "new", *extra)
        self.assertEqual(self.helper.calls, [])

    def test_unauthorized_helper_leaves_nothing(self):
        self.helper = FakeHelper(code=3)
        self.assertEqual(self.run_main(self.base / "new", "--id", IDS[0]), 3)
        self.assertEqual(list(self.base.iterdir()), [])

    def test_file_errors_print_the_type_and_no_path(self):
        def broken(_):
            raise FileNotFoundError(2, "gone", "/secret/path")

        self.helper = broken
        output = io.StringIO()
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
            code = originals.main(["--helper", "fake", "--dest", str(self.base / "new"), "--id", IDS[0]],
                                  volume=lambda _: EXTERNAL, helper=broken, probe_video=lambda _: {})
        self.assertEqual(code, 5)
        self.assertIn("FileNotFoundError", output.getvalue())
        self.assertNotIn("secret", output.getvalue())

    def test_receipted_assets_are_not_requested_again(self):
        first = self.base / "first"
        self.run_main(first, "--id", IDS[0])
        self.run_main(first, "--id", IDS[0])
        self.run_main(first, "--count", "1")
        self.assertEqual(len(self.helper.calls), 1)
        self.run_main(self.base / "second", "--id", IDS[0], "--id", IDS[1], "--have", str(first))
        call = self.helper.calls[-1]
        self.assertEqual([value for flag, value in zip(call, call[1:]) if flag == "--id"], [IDS[1]])


if __name__ == "__main__":
    unittest.main()
