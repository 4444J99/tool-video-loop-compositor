#!/bin/bash
# Build a release Simvltanea.app and package it, signed and notarised when the owner's identity is set.
#   tools/mac-app/release_app.sh [output-dir]      (default: var/site/mac-app)
#
# Without SIMV_DEVELOPER_ID and SIMV_NOTARY_PROFILE: ad-hoc sign, as build_app.sh does, and write
#   Simvltanea-<version>-unsigned.zip.
# With both set (a "Developer ID Application: ..." identity in the keychain and a notarytool keychain
#   profile name): sign with the hardened runtime and app_entitlements.plist, notarise with
#   `xcrun notarytool submit --wait`, staple, verify with codesign and spctl, and write Simvltanea-<version>.zip.
# SIMV_DRY_RUN=1 prints every command instead of running it, on any system. The identity and the profile
#   name are never printed: commands show them as "$SIMV_DEVELOPER_ID" and "$SIMV_NOTARY_PROFILE".
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
repo="$(cd "$here/../.." && pwd)"
out="${1:-$repo/var/site/mac-app}"
identity="${SIMV_DEVELOPER_ID:-}"
profile="${SIMV_NOTARY_PROFILE:-}"
dry="${SIMV_DRY_RUN:-}"

if [ -n "$identity" ] && [ -z "$profile" ]; then
  echo "release_app.sh: SIMV_DEVELOPER_ID is set but SIMV_NOTARY_PROFILE is not; set both to sign and notarise, or neither for an unsigned build." >&2
  exit 2
fi
if [ -z "$identity" ] && [ -n "$profile" ]; then
  echo "release_app.sh: SIMV_NOTARY_PROFILE is set but SIMV_DEVELOPER_ID is not; set both to sign and notarise, or neither for an unsigned build." >&2
  exit 2
fi
case "$identity" in
  ""|"Developer ID Application: "?*) ;;
  *)
    echo "release_app.sh: SIMV_DEVELOPER_ID must name a \"Developer ID Application: ...\" identity." >&2
    exit 2
    ;;
esac

# The single version source is [project] version in pyproject.toml.
version="$(awk '/^\[/ { section = $0 } section == "[project]" && /^version[ \t]*=/ { sub(/^[^"]*"/, ""); sub(/".*$/, ""); print; exit }' "$repo/pyproject.toml")"
if ! printf '%s' "$version" | grep -Eq '^[0-9]+(\.[0-9]+){1,2}$'; then
  echo "release_app.sh: no numeric [project] version in pyproject.toml." >&2
  exit 2
fi

# Print a command with secrets masked, then run it unless this is a dry run.
run() {
  local shown=() word
  for word in "$@"; do
    if [ -n "$identity" ] && [ "$word" = "$identity" ]; then
      # shellcheck disable=SC2016  # the variable's name is shown on purpose, never its value
      shown+=('"$SIMV_DEVELOPER_ID"')
    elif [ -n "$profile" ] && [ "$word" = "$profile" ]; then
      # shellcheck disable=SC2016  # the variable's name is shown on purpose, never its value
      shown+=('"$SIMV_NOTARY_PROFILE"')
    else
      shown+=("$(printf '%q' "$word")")
    fi
  done
  echo "+ ${shown[*]}"
  if [ -z "$dry" ]; then
    "$@"
  fi
}

app="$out/Simvltanea.app"
plist="$app/Contents/Info.plist"
entitlements="$here/app_entitlements.plist"
stage='import sys; from pathlib import Path; from simvltanea.browser import stage_studio; stage_studio(Path(sys.argv[1]))'

cd "$repo"
run swift build --package-path "$here" --build-system native -c release --product simvltanea-mac
run rm -rf "$app"
run mkdir -p "$app/Contents/MacOS" "$app/Contents/Resources"
run cp "$here/.build/release/simvltanea-mac" "$app/Contents/MacOS/simvltanea-mac"
run cp "$here/app_info.plist" "$plist"
run plutil -replace CFBundleShortVersionString -string "$version" "$plist"
run plutil -replace CFBundleVersion -string "$version" "$plist"
run env PYTHONPATH="$repo/src" python3 -c "$stage" "$app/Contents/Resources/studio"

if [ -z "$identity" ]; then
  # An ad-hoc signature runs on this Mac only; Gatekeeper will refuse the zip elsewhere.
  run codesign --force --sign - "$app"
  run codesign --verify --deep --strict "$app"
  run ditto -c -k --keepParent "$app" "$out/Simvltanea-$version-unsigned.zip"
  echo "$out/Simvltanea-$version-unsigned.zip"
  exit 0
fi

submission="$out/Simvltanea-$version-notarisation.zip"
run codesign --force --options runtime --timestamp --entitlements "$entitlements" --sign "$identity" "$app"
run codesign --verify --deep --strict --verbose=2 "$app"
run rm -f "$submission"
run ditto -c -k --keepParent "$app" "$submission"
run xcrun notarytool submit "$submission" --keychain-profile "$profile" --wait
run xcrun stapler staple "$app"
run xcrun stapler validate "$app"
run spctl --assess --type execute --verbose=2 "$app"
run codesign --verify --deep --strict --verbose=2 "$app"
run rm -f "$submission"
run ditto -c -k --keepParent "$app" "$out/Simvltanea-$version.zip"
echo "$out/Simvltanea-$version.zip"
