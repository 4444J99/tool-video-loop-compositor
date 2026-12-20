"""Unit tests for the post-pack project path containment guard."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from tools.publishing import build_post_pack



def _symlinks_supported() -> bool:
    """True when this host lets the test user create symlinks (Windows often does not)."""
    with tempfile.TemporaryDirectory() as tmp:
        try:
            (Path(tmp) / "link").symlink_to(Path(tmp), target_is_directory=True)
        except (OSError, NotImplementedError):
            return False
    return True


requires_symlinks = unittest.skipUnless(_symlinks_supported(), "host cannot create symlinks")

class PathInsideTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name) / "repo"
        self.root.mkdir()
        self.outside = Path(self._tmp.name) / "outside"
        self.outside.mkdir()

    def test_nested_path_is_inside(self) -> None:
        nested = self.root / "work" / "editions" / "demo" / "project.json"
        self.assertTrue(build_post_pack.path_inside(nested, self.root))

    def test_root_itself_is_inside(self) -> None:
        self.assertTrue(build_post_pack.path_inside(self.root, self.root))

    def test_relative_prefix_match_outside_is_rejected(self) -> None:
        sibling = self.root.with_name("repo-extension") / "project.json"
        self.assertFalse(build_post_pack.path_inside(sibling, self.root))

    def test_unrelated_outside_path_is_rejected(self) -> None:
        self.assertFalse(build_post_pack.path_inside(self.outside / "project.json", self.root))

    def test_parent_traversal_is_rejected(self) -> None:
        escaping = self.root / "work" / ".." / ".." / "outside" / "project.json"
        self.assertFalse(build_post_pack.path_inside(escaping, self.root))

    def test_parent_traversal_that_stays_inside_is_accepted(self) -> None:
        inside = self.root / "work" / ".." / "work" / "project.json"
        self.assertTrue(build_post_pack.path_inside(inside, self.root))

    @requires_symlinks
    def test_symlink_escape_is_rejected(self) -> None:
        link = self.root / "work" / "editions" / "demo"
        link.parent.mkdir(parents=True)
        link.symlink_to(self.outside, target_is_directory=True)
        self.assertFalse(build_post_pack.path_inside(link / "project.json", self.root))

    @requires_symlinks
    def test_symlink_file_escape_is_rejected(self) -> None:
        target = self.outside / "project.json"
        target.write_text("{}", encoding="utf-8")
        link = self.root / "project.json"
        link.symlink_to(target)
        self.assertFalse(build_post_pack.path_inside(link, self.root))


class RequireInsideTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name) / "repo"
        (self.root / "work").mkdir(parents=True)
        self.outside = Path(self._tmp.name) / "outside"
        self.outside.mkdir()
        patcher = mock.patch.object(build_post_pack, "SCRIPT_DIR", self.root)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_inside_path_returns_normally(self) -> None:
        self.assertIsNone(build_post_pack.require_inside(self.root / "work" / "project.json", "project"))

    def test_outside_path_exits_with_labelled_message(self) -> None:
        with self.assertRaises(SystemExit) as caught:
            build_post_pack.require_inside(self.outside / "project.json", "project")
        self.assertEqual(
            str(caught.exception),
            "project must stay inside the SIMVLTANEA repository root.",
        )
        self.assertNotIsInstance(caught.exception.code, int)

    def test_parent_traversal_exits(self) -> None:
        escaping = self.root / "work" / ".." / ".." / "outside" / "project.json"
        with self.assertRaises(SystemExit):
            build_post_pack.require_inside(escaping, "project")

    @requires_symlinks
    def test_symlink_escape_exits(self) -> None:
        link = self.root / "work" / "demo"
        link.symlink_to(self.outside, target_is_directory=True)
        with self.assertRaises(SystemExit):
            build_post_pack.require_inside(link / "project.json", "project")

    def test_message_uses_the_given_label(self) -> None:
        with self.assertRaises(SystemExit) as caught:
            build_post_pack.require_inside(self.outside, "manifest")
        self.assertTrue(str(caught.exception).startswith("manifest must stay inside"))


if __name__ == "__main__":
    unittest.main()
