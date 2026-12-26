# Simvltanea for Mac

A native macOS app that plays the Studio over your own Photos videos. The Studio is the same
one the web site ships; the app adds a private clip library built from Photos with PhotoKit.

## What is here

| Part | Path | Job |
| --- | --- | --- |
| Kit | `sources/kit` | Library format, audio analysis, local server, Photos import planning |
| App | `sources/app` | SwiftUI window around a web view, plus the Photos import picker |
| Tool | `sources/tool` | `simv-library`: import a folder, verify a library, serve a Studio without the app |
| Tests | `tests/kit` | `simv-tests`, an assertion runner (the Command Line Tools ship no XCTest) |

## How it works

1. **Import.** "Import from Photos…" opens a picker: an album (or every video), an optional
   range of days (the last day included, in the Mac's time zone), favourites only, and at most
   how many clips (48 by default, never more than the library has room for). Albums are listed
   only when you press "List albums", after Photos access is granted. PhotoKit then lists that
   album's videos and `ExportPlanner` keeps those between 1 and 30 seconds, inside the days,
   that were not imported or refused before, favourites first and then newest first. Each is
   exported to MP4 (at most 64 MiB and 4096 px, with smaller presets as fallbacks) and
   probed for size and duration.
2. **Sound.** Each clip's audio is decoded once and measured: peak, BS.1770-4 integrated
   loudness with the R128 gates, and a 10 Hz RMS envelope. Silent clips record explicit nulls.
3. **Library.** Files are named by the first 12 hex digits of their SHA-256 and listed in
   `library/manifest.json` (`simvltanea.public-demo/1`), written atomically.
   `tests/test_macos_app.py` proves the Python stager accepts this library unchanged.
4. **Play.** A loopback-only HTTP server (with range support) serves the staged Studio and
   the library to the web view. `127.0.0.1` is a secure context, so the Studio's
   `crypto.subtle` clip check works, and WebKit gets the range requests video needs.

Originals in Photos are never modified. The library lives in
`~/Library/Application Support/Simvltanea`. Nothing is uploaded.

## Build and run

The app requires **macOS 13.0 or newer**, as declared by `LSMinimumSystemVersion` in
`app_info.plist`.

```bash
tools/mac-app/build_app.sh            # writes var/site/mac-app/Simvltanea.app, ad-hoc signed
open var/site/mac-app/Simvltanea.app

cd tools/mac-app
swift build --build-system native
swift run --build-system native simv-tests          # the Swift suite
.build/debug/simv-library import-folder <videos> <root>
.build/debug/simv-library verify <root>
.build/debug/simv-library serve <studio-dir> <root>
```

`--build-system native` is needed on this toolchain; the default build system fails to start.

## Release, signing and notarisation

`tools/mac-app/release_app.sh` builds the app in release configuration, stamps
`CFBundleShortVersionString` and `CFBundleVersion` from `[project] version` in `pyproject.toml`
(the single version source), and packages it.

Before using an Apple account, run the Linux-safe bundle-input check:

```bash
python3 -m tools.verification.verify_mac_release
```

It parses the committed files and checks every notarisation prerequisite the repository can
prove without Apple credentials:

- the three hardened-runtime entitlements below are present, enabled, and the complete set;
- every entitlement has a justification in this release-signing section;
- the Photos usage description is present and plainly says why videos are read;
- the bundle identifier is `io.github.4444j99.simvltanea`;
- the bundle version equals `[project] version` in `pyproject.toml`;
- the minimum supported macOS version is stated in both the plist and this guide;
- Mac app release inputs contain no developer-machine absolute paths or signing secrets; and
- Developer ID `codesign` enables the hardened runtime and secure timestamp, while
  `notarytool submit` waits for Apple's result.

Without a signing identity it ad-hoc signs, as `build_app.sh` does, and writes
`var/site/mac-app/Simvltanea-<version>-unsigned.zip`. That zip runs on the Mac that built it;
Gatekeeper refuses it anywhere else.

### What the owner needs

- An Apple Developer Program membership.
- A **Developer ID Application** certificate with its private key in the login keychain.
  `security find-identity -v -p codesigning` lists it as `Developer ID Application: <name> (<team>)`.
- A `notarytool` keychain profile, made once with an app-specific password:
  `xcrun notarytool store-credentials <profile-name> --apple-id <apple-id> --team-id <team>`.

None of these is stored in the repository. The script reads them from the environment only and
prints `"$SIMV_DEVELOPER_ID"` and `"$SIMV_NOTARY_PROFILE"` in place of their values.

### The one command

```bash
SIMV_DEVELOPER_ID="Developer ID Application: <name> (<team>)" \
SIMV_NOTARY_PROFILE=<profile-name> \
  tools/mac-app/release_app.sh
```

It signs with the hardened runtime and `app_entitlements.plist`, submits the zip with
`xcrun notarytool submit --wait`, staples the ticket, verifies with `xcrun stapler validate`,
`spctl --assess --type execute` and `codesign --verify --deep --strict`, and writes
`var/site/mac-app/Simvltanea-<version>.zip`. Any failing step stops the script. Setting only one
of the two variables, or an identity that is not a Developer ID Application one, is refused with
one line before anything is built. `SIMV_DRY_RUN=1` prints every command without running it, on
any system; `tests/test_macos_release.py` checks both sequences that way.

The entitlements are only what the app uses:

| Entitlement | Why |
| --- | --- |
| `com.apple.security.personal-information.photos-library` | The hardened runtime blocks PhotoKit without it; import reads Photos |
| `com.apple.security.network.server` | The loopback server (`NWListener`) the Studio is served from |
| `com.apple.security.network.client` | The web view loads the Studio and its clips from that server |

The app is not sandboxed, so the two network keys are declarations; they become the needed ones if
the App Sandbox is turned on. Photos access asks with `NSPhotoLibraryUsageDescription` in
`app_info.plist`.

### Check the result

```bash
unzip -q var/site/mac-app/Simvltanea-<version>.zip -d /tmp/simv-check
spctl --assess --type execute --verbose=2 /tmp/simv-check/Simvltanea.app   # "source=Notarized Developer ID"
codesign --display --verbose=2 /tmp/simv-check/Simvltanea.app              # "flags=0x10000(runtime)"
xcrun stapler validate /tmp/simv-check/Simvltanea.app                      # "The validate action worked!"
```

Then copy the zip to another Mac, open the app, and confirm Gatekeeper opens it without a warning.

## Not done yet

- Playback was checked in Chromium, not in WebKit. A hidden Browser pane showed one of four
  decks playing and "That loop could not start" on the rest; the cause was the pane giving the
  page about 3 animation frames a second, which starved the Studio's two-fresh-frames check
  (fixed in `browser.live.js`; the same site played all four decks in unthrottled headless
  Chromium, and in the pane after the fix). Whether all four decks play in the app's WKWebView
  is unobserved.
- The app was built and its library and server were exercised, but the Photos permission
  prompt and the web view playing a real Photos import have not been observed in a running
  app window.
- The import picker (album, days, favourites, clip count) is built and its planning is covered
  by `simv-tests`, but the sheet and the album list have not been seen in a running window
  with real Photos access.
- Per-clip tags (shot from orientation, a favourite keyword) and a boomerang variant are made at
  import (#165) and covered by `simv-tests`, but neither has been seen in a running app window.
- Developer ID signing and notarisation are one command (above), but need the owner's Apple
  account and have not been run.

## Exporting a few originals (`simv-originals`, issue #887)

`python3 -m tools.media.export_photos_originals --helper <built simv-originals> --dest <new folder> --count 2`
writes at most 5 Live Photo originals to an external volume. It refuses unless Photos access is already granted.
The helper exports only with the lock descriptor this command passes (`--lock-fd`), so it cannot be run directly
past the destination rules by mistake. A `.done` receipt counts only while the files it names are there at the
recorded sizes. The helper writes each pair to `<dest>/.staging-<uuid>/`; the command moves it into
`originals/<uuid>/` only when both files are complete, so a failed repair keeps the earlier files and receipt.
`simv-originals --probe < ids.txt` prints `local`, `icloud` or `unknown` for each asset identifier,
reading with the network off; it writes nothing. The command
holds an exclusive lock on the destination from selection through receipt writing, and refuses common synced-folder
names and markers (`Dropbox`, `iCloud Drive`, `Google Drive`, `OneDrive`, `CloudStorage`, `.dropbox`, `.dropbox.cache`;
this list is not complete — do not point `--dest` at any other cloud-synced folder).
The only mode that asks is `simv-originals --request-access`, which requires an interactive terminal and typing `allow`
before calling PhotoKit, so an unattended run cannot raise the macOS permission dialog.

This has never been exercised, because access is not granted. Open questions:

- Which identity macOS records the grant against: the tool, the terminal or the agent host.
- Whether the grant survives a rebuild.
- How many bytes an export adds on the internal disk (not measured; #887 stays open until it is).

## Privacy

Every clip written to `library/clips` is stripped of location, creation-date and device metadata (refs #154). `ClipTranscoder.prepare` always re-exports (even an MP4 that already fits), `MetadataStripper` remuxes the media into a fresh container with no source metadata (`AVAssetExportSession` passes MP4 `udta` GPS/date atoms through), and `MetadataAudit` fails closed on any remaining atom or marker. `LibraryStore.ingest` re-checks, so no path can bypass it.
