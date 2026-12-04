"""Tests for archive identifier and path citation integrity."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from tools.verification import verify_archive_citations as citations


class ArchiveCitationTests(unittest.TestCase):
    def tree(self, readme: str) -> Path:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        (root / "README.md").write_text(readme, encoding="utf-8")
        (root / "docs").mkdir()
        (root / "archive" / "chatgpt" / "threads").mkdir(parents=True)
        (root / "archive" / "PROJECT_MANIFEST.md").write_text("# Manifest\n", encoding="utf-8")
        (root / "archive" / "chatgpt" / "threads" / "THRD-001_real.md").write_text(
            "record body must not be scanned: RCPT-999\n", encoding="utf-8")
        return root

    def test_valid_citations_pass_and_uncited_records_are_informational(self):
        root = self.tree("# Project\n\nTHRD-001 at `archive/chatgpt/threads/THRD-001_real.md`.\n")
        self.assertEqual(citations.check(root), ([], []))
        (root / "README.md").write_text("# Project\n", encoding="utf-8")
        self.assertEqual(citations.check(root), ([], ["THRD-001"]))

    def test_planted_bad_identifier_and_path_both_fail(self):
        root = self.tree("# Project\n\nSee HNDF-404 and archive/chatgpt/receipts/missing.md.\n")
        failures, uncited = citations.check(root)
        self.assertEqual(uncited, ["THRD-001"])
        self.assertEqual(failures, [
            "README.md:3: HNDF-404 (no archive/chatgpt record)",
            "README.md:3: archive/chatgpt/receipts/missing.md (no such path)",
        ])

    def test_process_document_is_scanned_when_present(self):
        root = self.tree("# Project\n")
        (root / "docs" / "PROCESS.md").write_text("# Process\n\nRCPT-777\n", encoding="utf-8")
        failures, _ = citations.check(root)
        self.assertEqual(failures, ["docs/PROCESS.md:3: RCPT-777 (no archive/chatgpt record)"])

    def test_binary_documentation_assets_are_not_scanned(self):
        root = self.tree("# Project\n")
        (root / "docs" / "diagram.png").write_bytes(b"\x89PNG\r\n\x1a\nRCPT-777")
        self.assertEqual(citations.check(root), ([], ["THRD-001"]))


if __name__ == "__main__":
    unittest.main()
