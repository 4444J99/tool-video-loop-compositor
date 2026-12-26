"""Destination policy and receipts of the PhotoKit originals export, on synthetic folders with a fake helper."""
import contextlib
import io
import json
import os
import pathlib
import shutil
import tempfile
import unittest
from unittest import mock

from tools.media import export_photos_originals as originals
from tools.media.play_state import clip_receipt, excluded_receipts

try:
    import fcntl
except ImportError:
    fcntl = None

IDS = [f"{n:08d}-0000-0000-0000-000000000000/L0/001" for n in range(1, 7)]
EXTERNAL = originals.Volume("/Volumes/Synthetic", False, False, False)


class FakeHelper:
    def __init__(self, code: int = 0, *, still_bytes: bytes = b"still", still_suffix: str = "heic",
                 fail_still: bool = False) -> None:
        self.code, self.still_bytes = code, still_bytes
        self.still_suffix, self.fail_still = still_suffix, fail_still
        self.calls: list[list[str]] = []
        self.inputs: list[str | None] = []
        self.pass_fds: list[tuple[int, ...]] = []

    def __call__(self, command, *, stdin_text: str | None = None, pass_fds: tuple[int, ...] = ()):
        self.calls.append(command)
        self.inputs.append(stdin_text)
        self.pass_fds.append(pass_fds)
        if self.code:
            return self.code, ""
        if command[1:] == ["--check-access"]:
            return 0, ""
        dest = pathlib.Path(command[command.index("--dest") + 1])
        dest.mkdir(exist_ok=True)
        marker = dest / originals.MARKER
        if not marker.exists():
            marker.touch()
        skipped = {line.strip() for line in (stdin_text or "").splitlines() if line.strip()}
        for flag, value in zip(command, command[1:]):
            if flag == "--skip":
                skipped.add(value)
        chosen: list[str] = []
        if "--count" in command:
            count = int(command[command.index("--count") + 1])
            for photos_id in IDS:
                uuid = photos_id.split("/")[0]
                if uuid not in skipped:
                    chosen.append(photos_id)
                if len(chosen) == count:
                    break
        else:
            for flag, value in zip(command, command[1:]):
                if flag == "--id":
                    chosen.append(value)
        lines = []
        for value in chosen:
            uuid = value.split("/")[0]
            (dest / "originals").mkdir(exist_ok=True)
            folder = dest / f".staging-{uuid}"
            folder.mkdir()
            (folder / f"{uuid}.mov").write_bytes(b"movie")
            if self.fail_still:
                lines.append(f"fail {value}")  # the movie is left behind, as by a killed helper
                continue
            (folder / f"{uuid}.{self.still_suffix}").write_bytes(self.still_bytes)
            lines.append(f"ok {value}")
        return 1 if self.fail_still else 0, "\n".join(lines)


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

    def test_fresh_count_request_reaches_helper_and_streams_skips_over_stdin(self):
        have = self.base / "have"
        self.assertEqual(self.run_main(have, "--id", IDS[0]), 0)
        dest = self.base / "counted"
        self.assertEqual(self.run_main(dest, "--count", "2", "--have", str(have)), 0)
        export_call = self.helper.calls[-1]
        self.assertIn("--count", export_call)
        self.assertNotIn("--skip", export_call)
        self.assertIn("--skip-stdin", export_call)
        self.assertEqual(self.helper.inputs[-1], f"{IDS[0].split('/')[0]}\n")
        self.assertTrue((dest / "originals" / IDS[1].split("/")[0] / ".done").is_file())
        self.assertTrue((dest / "originals" / IDS[2].split("/")[0] / ".done").is_file())
        self.assertFalse((dest / "originals" / IDS[0].split("/")[0]).exists())

    def test_volume_refusals(self):
        for facts, reason in ((EXTERNAL._replace(internal=True), "internal disk"),
                              (EXTERNAL._replace(system_device=True), "internal disk"),
                              (EXTERNAL._replace(disk_image=True), "disk image"),
                              (EXTERNAL._replace(mount="/System/Volumes/Data"), "under /Volumes"),
                              (None, "could not be identified")):
            with self.subTest(facts=facts):
                self.assert_refused(self.base / "new", reason, facts)

    def test_synced_folders_and_markers_are_refused(self):
        for name in ("Dropbox", "iCloud Drive", "Google Drive", "OneDrive", "OneDrive - Personal", "CloudStorage"):
            with self.subTest(folder=name):
                parent = self.base / name
                parent.mkdir()
                self.assert_refused(parent / "new", "synced folder")
        for marker in (".dropbox", ".dropbox.cache"):
            with self.subTest(marker=marker):
                parent = self.base / f"sync-{marker.strip('.')}"
                parent.mkdir()
                (parent / marker).mkdir()
                self.assert_refused(parent / "new", "synced folder")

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

    def test_symlinked_marker_is_refused_and_target_is_untouched(self):
        target = self.base / "notes.txt"
        target.write_text("keep these bytes", encoding="utf-8")
        marked = self.base / "marked-link"
        marked.mkdir()
        (marked / originals.MARKER).symlink_to(target)
        self.assert_refused(marked, "symlink")
        self.assertEqual(target.read_text(encoding="utf-8"), "keep these bytes")

    def test_zero_byte_still_does_not_receive_a_receipt(self):
        self.helper = FakeHelper(still_bytes=b"")
        dest = self.base / "empty-still"
        self.assertEqual(self.run_main(dest, "--id", IDS[0]), 1)
        self.assertFalse((dest / "originals" / IDS[0].split("/")[0] / ".done").exists())

    @unittest.skipIf(fcntl is None, "POSIX flock only")
    def test_locked_destination_refuses_overlapping_run(self):
        dest = self.base / "locked"
        dest.mkdir()
        marker = dest / originals.MARKER
        marker.touch()
        fd = os.open(marker, os.O_RDONLY)
        self.addCleanup(os.close, fd)
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        self.assertEqual(self.run_main(dest, "--id", IDS[0]), originals.EXIT_LOCKED)
        self.assertEqual(self.helper.calls, [])
        self.assertTrue(marker.is_file())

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
        def broken(*_args, **_kwargs):
            raise FileNotFoundError(2, "gone", "/secret/path")

        self.helper = broken
        output = io.StringIO()
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
            code = originals.main(["--helper", "fake", "--dest", str(self.base / "new"), "--id", IDS[0]],
                                  volume=lambda _: EXTERNAL, helper=broken, probe_video=lambda _: {})
        self.assertEqual(code, 5)
        self.assertIn("FileNotFoundError", output.getvalue())
        self.assertNotIn("secret", output.getvalue())

    def test_a_receipt_counts_only_while_its_files_are_there_at_their_sizes(self):
        uuid = IDS[0].split("/")[0]
        for name, damage in (("deleted", lambda p: p.unlink()), ("cut", lambda p: p.write_bytes(b"m"))):
            with self.subTest(damage=name):
                self.helper = FakeHelper()
                first = self.base / name
                self.assertEqual(self.run_main(first, "--id", IDS[0]), 0)
                damage(first / "originals" / uuid / f"{uuid}.mov")
                self.assertEqual(originals.receipted(first), set())
                self.assertEqual(self.run_main(self.base / f"{name}-next", "--id", IDS[0], "--have", str(first)), 0)
                self.assertTrue((first / "originals" / uuid / ".done").is_file())  # --have is only read
                self.assertEqual(self.run_main(first, "--id", IDS[0]), 0)
                clip_receipt(first, uuid, verify=True)
                self.assertEqual(originals.receipted(first), {uuid})

    def test_receipt_that_names_nothing_or_is_not_json_does_not_count(self):
        folder = self.base / "root" / "originals" / IDS[0].split("/")[0]
        folder.mkdir(parents=True)
        for text in ("", "[]", "{}", json.dumps({"files": []}), json.dumps({"files": [{"name": "../x", "bytes": 1}]})):
            with self.subTest(receipt=text):
                (folder / ".done").write_text(text, encoding="utf-8")
                self.assertFalse(originals.receipt_holds(folder / ".done"))

    def test_receipt_is_not_written_through_a_planted_link(self):
        target = self.base / "notes.txt"
        target.write_text("keep these bytes", encoding="utf-8")
        uuid = IDS[0].split("/")[0]
        folder = self.base / "dest" / f".staging-{uuid}"
        folder.mkdir(parents=True)
        (folder / f"{uuid}.mov").write_bytes(b"movie")
        (folder / f"{uuid}.heic").write_bytes(b"still")
        (folder / ".done").symlink_to(target)
        self.assertTrue(originals.install_pair(self.base / "dest", IDS[0], lambda _: {"duration": 2.5}))
        folder = self.base / "dest" / "originals" / uuid
        self.assertEqual(target.read_text(encoding="utf-8"), "keep these bytes")
        self.assertFalse((folder / ".done").is_symlink())

    def test_ffprobe_is_asked_for_only_when_a_receipt_will_be_written(self):
        first = self.base / "first"
        self.assertEqual(self.run_main(first, "--id", IDS[0]), 0)
        calls = len(self.helper.calls)

        def run(dest, photos_id):
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                return originals.main(["--helper", "fake", "--dest", str(dest), "--id", photos_id],
                                      volume=lambda _: EXTERNAL, helper=self.helper)

        with mock.patch.object(originals.shutil, "which", return_value=None):
            self.assertEqual(run(first, IDS[0]), 0)
            with self.assertRaises(SystemExit):
                run(self.base / "second", IDS[1])
        self.assertEqual([c[1:] for c in self.helper.calls[calls:]], [["--check-access"]])
        self.assertFalse((self.base / "second").exists())

    def test_receipted_assets_are_not_requested_again(self):
        first = self.base / "first"
        self.run_main(first, "--id", IDS[0])
        export_calls_before = [c for c in self.helper.calls if "--dest" in c]
        self.run_main(first, "--id", IDS[0])
        self.run_main(first, "--count", "1")
        export_calls_after = [c for c in self.helper.calls if "--dest" in c]
        self.assertEqual(len(export_calls_before), 1)
        self.assertEqual(len(export_calls_after), 1)
        self.run_main(self.base / "second", "--id", IDS[0], "--id", IDS[1], "--have", str(first))
        call = self.helper.calls[-1]
        self.assertEqual([value for flag, value in zip(call, call[1:]) if flag == "--id"], [IDS[1]])
        self.assertNotIn("--skip", call)
        self.assertNotIn("--skip-stdin", call)

    def damaged_export(self):
        """A receipted export whose movie is then cut short: (root, folder of the asset, tree as it stands)."""
        root = self.base / "damaged"
        self.assertEqual(self.run_main(root, "--id", IDS[0]), 0)
        uuid = IDS[0].split("/")[0]
        folder = root / "originals" / uuid
        (folder / f"{uuid}.mov").write_bytes(b"m")
        return root, folder, self.tree(root)

    @staticmethod
    def tree(root):
        return {str(p.relative_to(root)): p.read_bytes() if p.is_file() else None for p in root.rglob("*")}

    def test_failed_repair_keeps_the_surviving_files_and_the_old_receipt(self):
        for name, helper in (("helper fails", FakeHelper(fail_still=True)),
                             ("empty still", FakeHelper(still_bytes=b"")), ("no access", FakeHelper(code=3))):
            with self.subTest(failure=name):
                self.helper = FakeHelper()
                root, _, before = self.damaged_export()
                self.helper = helper
                self.assertNotEqual(self.run_main(root, "--id", IDS[0]), 0)
                self.assertEqual(self.tree(root), before)
                shutil.rmtree(root)

    def test_an_unrequested_stale_receipt_still_excludes_by_digest(self):
        root, folder, _ = self.damaged_export()
        receipt = (folder / ".done").read_bytes()
        self.assertEqual(self.run_main(root, "--id", IDS[1]), 0)
        self.assertEqual((folder / ".done").read_bytes(), receipt)
        digests, _ = excluded_receipts(root, [folder.name])
        self.assertEqual(len(digests), 2)

    def test_repair_replaces_the_pair_and_drops_an_earlier_still_and_staging(self):
        root, folder, _ = self.damaged_export()
        self.helper = FakeHelper(still_suffix="jpg")
        self.assertEqual(self.run_main(root, "--count", "1"), 0)
        uuid = folder.name
        self.assertEqual(sorted(p.name for p in folder.iterdir()), [".done", f"{uuid}.jpg", f"{uuid}.mov"])
        clip_receipt(root, uuid, verify=True)
        self.assertEqual(list(root.glob(".staging-*")), [])

    def test_a_repair_stopped_at_any_replace_is_retried_and_loses_no_digest(self):
        real = os.replace
        for stop_at in range(1, 5):  # pending receipt, movie, still, final receipt
            with self.subTest(replace=stop_at):
                self.helper = FakeHelper()
                root, folder, _ = self.damaged_export()
                old, _ = excluded_receipts(root, [folder.name])
                self.helper = FakeHelper(still_bytes=b"STILL", still_suffix="jpg")  # other bytes, same sizes
                calls = []

                def stopping(source, target):
                    calls.append(target)
                    if len(calls) == stop_at:
                        raise OSError("stopped")
                    real(source, target)

                with mock.patch.object(originals.os, "replace", stopping):
                    self.assertEqual(self.run_main(root, "--id", IDS[0]), 5)
                self.assertEqual(originals.receipted(root), set())
                if json.loads((folder / ".done").read_text(encoding="utf-8")).get("repairing"):
                    with self.assertRaises(ValueError):  # playback must not take a half-installed pair
                        clip_receipt(root, folder.name)
                self.assertLessEqual(old, excluded_receipts(root, [folder.name])[0])
                self.assertEqual(self.run_main(root, "--id", IDS[0]), 0)
                clip_receipt(root, folder.name, verify=True)
                self.assertEqual(originals.receipted(root), {folder.name})
                self.assertLessEqual(old, excluded_receipts(root, [folder.name])[0])
                shutil.rmtree(root)

    def test_a_killed_runs_staging_is_removed_without_following_a_link(self):
        root, _, _ = self.damaged_export()
        outside = self.base / "outside"
        outside.mkdir()
        (outside / "keep").write_text("keep", encoding="utf-8")
        (root / ".staging-linked").symlink_to(outside)
        self.assertEqual(self.run_main(root, "--id", IDS[0]), 0)
        self.assertEqual(list(root.glob(".staging-*")), [])
        self.assertTrue((outside / "keep").is_file())


if __name__ == "__main__":
    unittest.main()
