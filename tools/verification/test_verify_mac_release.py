"""Linux-safe regression fixtures for the Mac release validator."""
from __future__ import annotations

import plistlib
import shutil
import tempfile
import unittest
from pathlib import Path

from tools.verification.verify_mac_release import problems

ROOT = Path(__file__).resolve().parents[2]
FILES = (
    "pyproject.toml",
    "tools/mac-app/app_info.plist",
    "tools/mac-app/app_entitlements.plist",
    "tools/mac-app/release_app.sh",
    "tools/mac-app/README.md",
)


class MacReleaseValidatorTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        for name in FILES:
            destination = self.root / name
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(ROOT / name, destination)

    def assert_problem(self, fragment: str) -> None:
        found = problems(self.root)
        self.assertTrue(any(fragment in item for item in found), "\n".join(found))

    def rewrite_plist(self, name: str, change) -> None:
        path = self.root / "tools/mac-app" / name
        with path.open("rb") as handle:
            data = plistlib.load(handle)
        change(data)
        with path.open("wb") as handle:
            plistlib.dump(data, handle)

    def rewrite(self, name: str, old: str, new: str) -> None:
        path = self.root / name
        text = path.read_text(encoding="utf-8")
        self.assertIn(old, text)
        path.write_text(text.replace(old, new, 1), encoding="utf-8")

    def test_passing_fixture(self):
        self.assertEqual(problems(self.root), [])

    def test_missing_hardened_runtime_entitlement_fails(self):
        self.rewrite_plist("app_entitlements.plist", lambda value: value.pop("com.apple.security.network.client"))
        self.assert_problem("missing required hardened-runtime entitlements")

    def test_nonminimal_entitlements_fail(self):
        self.rewrite_plist("app_entitlements.plist", lambda value: value.update({"com.apple.security.cs.allow-jit": True}))
        self.assert_problem("unnecessary entitlements")

    def test_undocumented_entitlement_fails(self):
        self.rewrite("tools/mac-app/README.md", "`com.apple.security.network.client`", "`network client`")
        self.assert_problem("needs a table-row justification")

    def test_missing_photos_usage_text_fails(self):
        self.rewrite_plist("app_info.plist", lambda value: value.pop("NSPhotoLibraryUsageDescription"))
        self.assert_problem("NSPhotoLibraryUsageDescription")

    def test_wrong_bundle_identifier_fails(self):
        self.rewrite_plist("app_info.plist", lambda value: value.update({"CFBundleIdentifier": "invalid"}))
        self.assert_problem("CFBundleIdentifier")

    def test_version_different_from_pyproject_fails(self):
        self.rewrite_plist("app_info.plist", lambda value: value.update({"CFBundleShortVersionString": "9.9.9"}))
        self.assert_problem("must equal pyproject.toml version")

    def test_missing_minimum_macos_version_fails(self):
        self.rewrite_plist("app_info.plist", lambda value: value.pop("LSMinimumSystemVersion"))
        self.assert_problem("LSMinimumSystemVersion")

    def test_unstated_minimum_macos_version_fails(self):
        self.rewrite("tools/mac-app/README.md", "macOS 13.0", "supported macOS")
        self.assert_problem("must state the app's minimum macOS")

    def test_embedded_absolute_path_fails(self):
        with (self.root / "tools/mac-app/README.md").open("a", encoding="utf-8") as handle:
            handle.write("\nBuild input: /Users/example/private/input.mov\n")
        self.assert_problem("embedded absolute path")

    def test_embedded_secret_fails(self):
        with (self.root / "tools/mac-app/README.md").open("a", encoding="utf-8") as handle:
            handle.write("\nDeveloper ID Application: Release User (A1B2C3D4E5)\n")
        self.assert_problem("possible embedded signing credential or secret")

    def test_codesign_without_hardened_runtime_fails(self):
        self.rewrite("tools/mac-app/release_app.sh", "--options runtime ", "")
        self.assert_problem("must pass --options runtime")

    def test_codesign_without_timestamp_fails(self):
        self.rewrite("tools/mac-app/release_app.sh", "--timestamp ", "")
        self.assert_problem("must request a secure timestamp")

    def test_notarytool_without_wait_fails(self):
        self.rewrite("tools/mac-app/release_app.sh", " --wait\n", "\n")
        self.assert_problem("notarytool submit must pass --wait")


if __name__ == "__main__":
    unittest.main()
