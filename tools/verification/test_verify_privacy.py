"""Tests for the privacy gate: planted personal data fails, the repository today passes."""
from __future__ import annotations

import contextlib
import io
import tempfile
import unittest
from pathlib import Path

from tools.paths import REPO_ROOT
from tools.verification import verify_privacy as privacy

# Built from pieces so this file never contains a live-looking secret itself.
PLANTED = {
    "email address": "contact " + "jane.doe" + "@" + "mailbox.org" + " today",
    "phone number": "call " + "(415) 555" + "-0134" + " now",
    "street address": "lives at " + "221 Baker" + " Street London",
    "API token or key": "key " + "sk" + "-" + "a1B2c3D4e5F6g7H8i9J0",
}
TOKENS = ("ghp" + "_" + "A" * 36, "github_pat" + "_" + "B" * 30, "AKIA" + "C" * 16, "op" + "://Vault/item/field",
          "-----BEGIN " + "PRIVATE KEY-----", "  -----BEGIN RSA " + "PRIVATE KEY-----", "-----BEGIN OPENSSH " + "PRIVATE KEY-----",
          "xoxb" + "-" + "1234567890-abc")


def run_check(files: dict[str, str], deny: str = "", sites: dict[str, str] | None = None) -> list[str]:
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        for name, text in files.items():
            path = root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
        (root / "config").mkdir(exist_ok=True)
        (root / privacy.DENYLIST).write_text(deny, encoding="utf-8")
        site = root / "site"
        for name, text in (sites or {}).items():
            (site / name).parent.mkdir(parents=True, exist_ok=True)
            (site / name).write_text(text, encoding="utf-8")
        return privacy.check(root, sorted(files), [site])


class PrivacyGateTests(unittest.TestCase):
    def test_each_kind_of_planted_data_fails_in_every_scanned_root(self):
        for root in ("archive", "docs", "editions", "examples"):
            for kind, text in PLANTED.items():
                with self.subTest(root=root, kind=kind):
                    self.assertEqual(run_check({f"{root}/note.md": f"fine\n{text}\n"}), [f"{root}/note.md:2: {kind}"])

    def test_every_token_shape_fails(self):
        for token in TOKENS:
            with self.subTest(token=token[:6]):
                self.assertEqual(run_check({"docs/a.md": f"x {token}\n"}), ["docs/a.md:1: API token or key"])

    def test_compact_phone_numbers_and_every_street_case_fail(self):
        for text, kind in (("+1415" + "5550134", "phone number"), 
                           ("221 baker" + " street", "street address"), ("221 BAKER" + " STREET", "street address")):
            with self.subTest(text=text[:5]):
                self.assertEqual(run_check({"docs/a.md": text + "\n"}), [f"docs/a.md:1: {kind}"])

    def test_long_text_without_an_at_sign_scans_in_linear_time(self):
        import time
        started = time.perf_counter()
        self.assertEqual(privacy.scan_text("A" * 200000, []), [])
        self.assertLess(time.perf_counter() - started, 2.0)

    def test_relocated_roots_and_deny_list_follow_the_layout(self):
        class Moved:
            places = {"archive": "keep", "docs": "words", "editions": "content/editions", "examples": "inputs/templates",
                      "config": "settings"}

            def relative(self, role):
                return self.places[role]

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name, text in {"inputs/templates/a.json": PLANTED["email address"], "content/editions/b.md": "ok",
                               "settings/privacy-denylist.txt": "hidden name", "words/c.md": "a Hidden Name"}.items():
                (root / name).parent.mkdir(parents=True, exist_ok=True)
                (root / name).write_text(text, encoding="utf-8")
            files = ["inputs/templates/a.json", "content/editions/b.md", "words/c.md"]
            self.assertEqual(privacy.check(root, files, layout=Moved()),
                             ["inputs/templates/a.json:1: email address", "words/c.md:1: deny-list entry 1"])
            self.assertEqual(privacy.check(root, files), [])  # the default layout would have missed all of it

    def test_oversize_text_is_still_scanned(self):
        text = "x" * (9 * 1024 * 1024) + "\n" + PLANTED["email address"] + "\n"
        self.assertEqual(run_check({"docs/big.md": text}), ["docs/big.md:2: email address"])

    def test_failures_never_repeat_the_matched_text(self):
        output = "\n".join(run_check({"docs/a.md": "\n".join(PLANTED.values())}))
        for text in ("jane.doe", "555", "Baker", "a1B2c3D4"):
            self.assertNotIn(text, output)

    def test_generated_site_output_is_scanned(self):
        self.assertEqual(run_check({}, sites={"versions/index.html": "<p>" + PLANTED["email address"] + "</p>"}),
                         ["site/versions/index.html:1: email address"])

    def test_the_owner_deny_list_fails_case_insensitively_without_naming_the_entry(self):
        failures = run_check({"docs/a.md": "by Some Private Name\n"}, deny="# note\n\nsome private name\n")
        self.assertEqual(failures, ["docs/a.md:1: deny-list entry 1"])

    def test_files_outside_the_scanned_roots_and_binary_files_are_ignored(self):
        self.assertEqual(run_check({"src/a.py": PLANTED["email address"]}), [])
        with tempfile.TemporaryDirectory() as tmp:
            blob = Path(tmp) / "a.bin"
            blob.write_bytes(b"\0" + PLANTED["email address"].encode())
            self.assertIsNone(privacy.read_text(blob))

    def test_plainly_public_text_passes(self):
        public = ("24796448+4444J99@users.noreply.github.com", "git@github.com:4444J99/tool-video-loop-compositor.git",
                  "noreply@anthropic.com", "me@example.com", "https://github.com/4444J99/tool-video-loop-compositor",
                  "version 1.2.3, 2026-12-03, 1920 x 1080, 60 fps, 12345678", "the 3 Way Mix of 10 Drive tests")
        self.assertEqual(run_check({"docs/a.md": "\n".join(public) + "\n"}), [])

    def test_the_repository_today_is_clean_and_output_is_stable(self):
        def run() -> tuple[int, str]:
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                status = privacy.main([])
            return status, out.getvalue()

        first, second = run(), run()
        self.assertEqual(first, (0, "privacy check ok\n"), first[1])
        self.assertEqual(first, second)
        self.assertTrue((REPO_ROOT / privacy.DENYLIST).is_file())


if __name__ == "__main__":
    unittest.main()
