"""Validate the Mac release inputs without requiring macOS or signing credentials.

The check deliberately reads the plist, shell, and documentation files directly, so it can
catch the common notarisation failures in Linux CI::

    python3 -m tools.verification.verify_mac_release
"""
from __future__ import annotations

import plistlib
import re
import sys
from pathlib import Path

from tools.paths import REPO_ROOT
from tools.verification.verify_version import source_version

APP = Path("tools/mac-app")
INFO = APP / "app_info.plist"
ENTITLEMENTS = APP / "app_entitlements.plist"
RELEASE = APP / "release_app.sh"
README = APP / "README.md"
BUNDLE_IDENTIFIER = "io.github.4444j99.simvltanea"
ALLOWED_ENTITLEMENTS = {
    "com.apple.security.personal-information.photos-library",
    "com.apple.security.network.client",
    "com.apple.security.network.server",
}
VERSION = re.compile(r"^[0-9]+(?:\.[0-9]+){1,2}$")
ABSOLUTE_PATH = re.compile(r"(?<![A-Za-z0-9~.])/(?:Users|home|private|Volumes)/[^\s'\"`<>]+")
SECRET = re.compile(
    r"(?:-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----|"
    r"(?:apple-id|password|keychain-profile|team-id)\s+(?!<|\$)[^\s'\"`]+|"
    r"Developer ID Application:\s+(?!<|\$)[^\n]+\([A-Z0-9]{10}\))",
    re.IGNORECASE,
)


def _plist(path: Path, label: Path, found: list[str]) -> dict[str, object]:
    try:
        with path.open("rb") as handle:
            value = plistlib.load(handle)
        if not isinstance(value, dict):
            raise ValueError("top level is not a dictionary")
        return value
    except (OSError, plistlib.InvalidFileException, ValueError) as exc:
        found.append(f"{label}: missing or invalid plist ({exc})")
        return {}


def problems(root: Path = REPO_ROOT) -> list[str]:
    """Return every release-input defect found below ``root``."""
    found: list[str] = []
    app = root / APP
    info = _plist(root / INFO, INFO, found)
    entitlements = _plist(root / ENTITLEMENTS, ENTITLEMENTS, found)

    keys = set(entitlements)
    missing = sorted(ALLOWED_ENTITLEMENTS - keys)
    extra = sorted(keys - ALLOWED_ENTITLEMENTS)
    if missing:
        found.append(f"{ENTITLEMENTS}: missing required hardened-runtime entitlements: {', '.join(missing)}")
    if extra:
        found.append(f"{ENTITLEMENTS}: unnecessary entitlements: {', '.join(extra)}")
    if any(entitlements.get(key) is not True for key in ALLOWED_ENTITLEMENTS & keys):
        found.append(f"{ENTITLEMENTS}: every entitlement must be enabled with true")

    try:
        readme = (root / README).read_text(encoding="utf-8")
    except OSError as exc:
        found.append(f"{README}: missing ({exc})")
        readme = ""
    for key in sorted(ALLOWED_ENTITLEMENTS):
        if not re.search(rf"\|\s*`{re.escape(key)}`\s*\|\s*\S", readme):
            found.append(f"{README}: entitlement {key} needs a table-row justification")

    usage = info.get("NSPhotoLibraryUsageDescription")
    if not isinstance(usage, str) or len(usage.split()) < 8 or not re.search(r"\b(?:photo|video)s?\b", usage, re.I):
        found.append(f"{INFO}: NSPhotoLibraryUsageDescription must plainly explain why Photos videos are read")
    if info.get("CFBundleIdentifier") != BUNDLE_IDENTIFIER:
        found.append(f"{INFO}: CFBundleIdentifier must be {BUNDLE_IDENTIFIER}")
    try:
        expected_version = source_version(root)
    except (OSError, KeyError, ValueError) as exc:
        found.append(f"pyproject.toml: cannot read project version ({exc})")
        expected_version = ""
    if info.get("CFBundleShortVersionString") != expected_version:
        found.append(f"{INFO}: CFBundleShortVersionString must equal pyproject.toml version {expected_version!r}")
    minimum = info.get("LSMinimumSystemVersion")
    if not isinstance(minimum, str) or not VERSION.fullmatch(minimum):
        found.append(f"{INFO}: LSMinimumSystemVersion must state a numeric minimum macOS version")
    elif not re.search(rf"macOS\s+{re.escape(minimum)}(?:\b|\s)", readme, re.I):
        found.append(f"{README}: must state the app's minimum macOS {minimum} version")

    for path in sorted(app.rglob("*")) if app.is_dir() else []:
        if not path.is_file() or path.suffix.lower() not in {".md", ".plist", ".sh", ".swift", ".py"}:
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        relative = path.relative_to(root)
        if match := ABSOLUTE_PATH.search(text):
            found.append(f"{relative}: embedded absolute path {match.group(0)!r}")
        if SECRET.search(text):
            found.append(f"{relative}: possible embedded signing credential or secret")

    try:
        script = (root / RELEASE).read_text(encoding="utf-8")
    except OSError as exc:
        found.append(f"{RELEASE}: missing ({exc})")
        script = ""
    codesign = next((line for line in script.splitlines() if line.startswith("run codesign ") and "--sign \"$identity\"" in line), "")
    if not codesign or "--options runtime" not in codesign:
        found.append(f"{RELEASE}: Developer ID codesign must pass --options runtime")
    if not codesign or "--timestamp" not in codesign:
        found.append(f"{RELEASE}: Developer ID codesign must request a secure timestamp")
    notary = next((line for line in script.splitlines() if "notarytool submit" in line and line.startswith("run ")), "")
    if not notary or "--wait" not in notary:
        found.append(f"{RELEASE}: notarytool submit must pass --wait")
    return found


def main(argv: list[str] | None = None) -> int:
    del argv
    found = problems()
    if found:
        print("\n".join(found), file=sys.stderr)
        return 1
    print("Mac release inputs ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
