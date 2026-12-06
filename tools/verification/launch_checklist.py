"""Keep docs/LAUNCH.md: every thing the owner asked for, the proof behind it, and what only the owner can do.

The checklist is data in this module. ``docs/LAUNCH.md`` is rendered from it, byte for byte, so the page can
never claim a proof the repository does not hold:

* every proof is a pytest node id (``path``, ``path::Class`` or ``path::Class::test``) whose file exists and
  whose class and test are defined in that file;
* every guide the page links to exists;
* the page on disk equals the rendering (same data, same bytes).

Commands::

    python3 -m tools.verification.launch_checklist            # check the page and every reference; exit 1 if not
    python3 -m tools.verification.launch_checklist --write    # rewrite docs/LAUNCH.md from the data
    python3 -m tools.verification.launch_checklist --run      # also run every proof with pytest, ask by ask
    python3 -m tools.verification.launch_checklist --run --only own-library --json
    python3 -m tools.verification.launch_checklist --owner    # print the owner's runbook alone
    python3 -m tools.verification.launch_checklist --refresh-issues  # refresh the checked-in issue snapshot

``--run`` prints one line per ask (``PASS``, ``FAIL`` or ``SKIP`` when pytest skipped every proof, for example
without a browser) and exits 1 if any ask failed. The page itself never records a run, so rendering it is
deterministic; a run is evidence for a pull request, not part of the page.
"""
from __future__ import annotations

import argparse
import ast
import json
import os
import re
import subprocess
import sys
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener

REPO_ROOT = Path(__file__).resolve().parents[2]
PAGE = Path("docs/LAUNCH.md")
ISSUE_SNAPSHOT = Path("config/issue-states.json")
GITHUB_REPOSITORY = "4444J99/tool-video-loop-compositor"
SNAPSHOT_MAX_AGE = timedelta(days=30)

STATUSES = {
    "proven": "Proven by tests",
    "proven-owner-check": "Proven by tests; a check remains that only the owner can make",
    "owner": "Only the owner can do this",
}


@dataclass(frozen=True)
class Ask:
    key: str
    title: str
    sources: tuple[str, ...]
    asked: str
    status: str
    proofs: tuple[str, ...]
    guides: tuple[str, ...] = ()
    commands: tuple[str, ...] = ()
    owner: str = ""


@dataclass(frozen=True)
class Group:
    title: str
    asks: tuple[Ask, ...]


GROUPS: tuple[Group, ...] = (
    Group("The four asks named for launch", (
        Ask(
            key="own-library",
            title="Play your own Photos library without downloading it all",
            sources=("#166", "#164", "#184"),
            asked="Play a person's own Photos library, fetching only the clips the panels show, not the whole "
                  "album from iCloud.",
            status="proven-owner-check",
            proofs=(
                "tools/media/test_export_photos_album.py::VisibleSetTests",
                "tools/media/test_build_public_demo.py::SelectionCountTests",
                "src/simvltanea/browser/test_browser_library_fetch_order.py::FetchQueueTests",
                "src/simvltanea/browser/test_browser_library_fetch_order.py::LibraryFetchOrderBrowserTests",
                "src/simvltanea/browser/test_browser_library_prefetch.py",
                "tools/media/test_reconcile_library.py::ReconcileTests",
                "tests/test_macos_app.py::SwiftLibraryPassesPythonChecks",
            ),
            guides=("docs/authoring/OWN_LIBRARY.md", "tools/mac-app/README.md"),
            commands=("python3 -m tools.verification.verify_library_playback",),
            owner="On a Mac with the real library: open the Mac app, grant Photos access, import with a clip "
                  "count of 4, and watch the four panels play. `export_photos_album --visible N` and the Mac "
                  "app's import both drive Photos, which cannot run in CI. The Swift planning that bounds the "
                  "import (`simv-tests`) also runs only on a Mac.",
        ),
        Ask(
            key="four-panels-sound",
            title="Clips play with sound, checked with four panels at once",
            sources=("#166", "#167", "#185", "#184"),
            asked="Every panel is heard and mixed sensibly (per-panel volume, loudness matching), and the check "
                  "plays four panels at once.",
            status="proven-owner-check",
            proofs=(
                "tools/verification/test_verify_library_playback.py::LibraryPlaybackCheckTests::"
                "test_four_fixture_panels_play_and_each_is_heard",
                "tools/verification/test_verify_library_playback.py::LibraryPlaybackCheckTests::"
                "test_silent_clips_fail_the_sound_check",
                "tests/test_cross_platform_playback.py::CrossPlatformStudioPlaybackTests::"
                "test_four_panels_play_with_audio_from_every_panel",
                "tests/test_cross_platform_playback.py::CrossPlatformStudioPlaybackTests::"
                "test_a_clip_without_audio_is_reported_silent",
                "src/simvltanea/browser/test_browser_live_audio.py",
                "src/simvltanea/browser/test_browser_studio_sound.py::LoudnessMatchTests",
                "src/simvltanea/browser/test_browser_studio_sound.py::FourPanelSoundTests",
            ),
            guides=("docs/authoring/OWN_LIBRARY.md", "docs/architecture/AUDIO_ARCHITECTURE.md"),
            commands=("python3 -m tools.verification.verify_library_playback",),
            owner="Listen. The checks read the Web Audio graph in a muted headless Chromium; nothing is played "
                  "through a speaker. An audible review of four panels on real footage is the owner's.",
        ),
        Ask(
            key="windows-and-mac",
            title="Playback on Windows as well as Mac",
            sources=("#167", "#184"),
            asked='"This needs to work for both Windows and Mac."',
            status="proven-owner-check",
            proofs=(
                "tests/test_cross_platform_playback.py::CrossPlatformStudioPlaybackTests",
                "tests/test_cross_platform_paths.py",
                "tests/test_platform_portability.py",
                "src/simvltanea/browser/test_webkit_verifier.py",
            ),
            guides=("docs/authoring/WINDOWS_AND_MAC.md", "docs/authoring/WEBKIT_VERIFICATION.md"),
            owner="Run `py -3 -m tools.verification.windows_check` once on a Windows PC and attach the receipt "
                  "it writes to a comment on #167 (steps in the Windows guide; `--verify-receipt` checks it), "
                  "or copy `docs/ci/windows-ci.yml` to `.github/workflows/` (the "
                  "automation token cannot write workflow files). Until then Windows is proven only by tests "
                  "that run unchanged on every system and are exercised on Linux. Mac browser playback runs "
                  "in the `macOS WebKit playback` workflow on every pull request.",
        ),
        Ask(
            key="tag-and-screen-album",
            title="Tag and screen the whole album with small proxies",
            sources=("#42", "#171", "#46", "#184"),
            asked="Tag the whole album, screen every clip for safety, and work from small copies rather than "
                  "originals.",
            status="proven-owner-check",
            proofs=(
                "tools/media/test_tag_clips.py::RequestBuildingTests",
                "tools/media/test_tag_clips.py::SubmitAndConsentTests",
                "tools/media/test_tag_clips.py::UploadSafetyTests",
                "tools/media/test_tag_clips.py::SafetyPrivacySplitTests",
                "tools/media/test_tag_coverage.py::CoverageTests",
                "tools/media/test_build_public_demo.py::ExclusionRuleTests",
                "tools/media/test_screen_audio.py",
                "src/independent_loop_compositor/test_proxy.py::ProxyCommandTests",
            ),
            guides=("docs/authoring/LIVE_PHOTOS_EDITION.md", "docs/authoring/PUBLIC_DEMO.md",
                    "docs/authoring/PROXY_CLIPS.md"),
            commands=("python3 -m tools.media.tag_coverage --root /path/to/live-photos --counts-only",),
            owner="Resume the paused Live Photos export on the Mac that holds the library, then run "
                  "`tag_clips run --confirm-upload` with the owner's API key (nothing is uploaded without that "
                  "flag) and read `tag_coverage` until `untagged` is zero.",
        ),
    )),
    Group("The field and its layouts", (
        Ask(
            key="independent-loops",
            title="N independently clocked loops in one field, no filler, no duplication",
            sources=("README",),
            asked="Adding a panel adds a loop; a loop is never padded, duplicated or substituted.",
            status="proven",
            proofs=(
                "src/simvltanea/authoring/test_authoring_contract.py",
                "src/simvltanea/authoring/test_composition_model.py",
                "src/simvltanea/authoring/test_layout_presets.py::SelectionTests",
            ),
            guides=("docs/architecture/CANON.md",),
        ),
        Ask(
            key="full-bleed-strips",
            title="Full-bleed strips for 1 to 12 panels, zoom tied to the count",
            sources=("#48",),
            asked="Panels abut with no gutter or margin and fill any screen; zoom falls as panels are added.",
            status="proven-owner-check",
            proofs=(
                "src/simvltanea/authoring/test_layout_presets.py::SeamGeometryTests",
                "src/simvltanea/authoring/test_layout_presets.py::ZoomTests",
                "tools/verification/test_verify_layouts.py",
            ),
            guides=("docs/authoring/LAYOUT_PRESETS.md",),
            owner="Approve or change the strips and the zoom curve; they are engineering presets matched to "
                  "the owner's sketch, not artist-approved designs.",
        ),
        Ask(
            key="authored-layouts",
            title="Authored portrait and landscape pairs",
            sources=("#3", "#104"),
            asked="Authored layouts for 2 to 7 loops (and mosaics for 8 to 12); counts outside a family are "
                  "refused.",
            status="proven",
            proofs=(
                "src/simvltanea/authoring/test_layout_presets.py::AuthoredRegressionTests",
                "src/simvltanea/browser/test_browser_compiler.py::LoopCountTests",
            ),
            guides=("docs/authoring/LAYOUT_PRESETS.md",),
        ),
        Ask(
            key="orientation-continuity",
            title="Turning the screen never resets a loop",
            sources=("README",),
            asked="Orientation changes are presentation only: no loop is reset, duplicated or substituted.",
            status="proven",
            proofs=("src/simvltanea/browser/test_browser_continuity.py::ContinuityTests",),
            guides=("docs/authoring/STUDIO_PLAYBACK.md",),
        ),
        Ask(
            key="audio-modes",
            title="A synchronized soundtrack or a spatial loop mix",
            sources=("#2",),
            asked="Two explicit audio modes in renders and in the browser; schema-1 states stay silent.",
            status="proven",
            proofs=(
                "src/simvltanea/authoring/test_audio_model.py",
                "src/simvltanea/rendering/test_audio_render.py::AudioRenderTests",
                "src/simvltanea/browser/test_browser_audio.py::NativeAudioTests",
            ),
            guides=("docs/architecture/AUDIO_ARCHITECTURE.md",),
        ),
    )),
    Group("The Studio", (
        Ask(
            key="studio-page",
            title="A page where anyone drops their own loops and watches them play",
            sources=("#50",),
            asked="A static, client-only page: files never leave the device, phone clips work, play, pause, "
                  "restart and orientation controls.",
            status="proven",
            proofs=(
                "src/simvltanea/browser/test_browser_studio.py::StageStudioTests",
                "src/simvltanea/browser/test_browser_studio.py::StudioBrowserTests",
            ),
            guides=("docs/authoring/BROWSER_STUDIO.md",),
        ),
        Ask(
            key="first-minute",
            title="A first minute that shows what this is and gets a new person playing",
            sources=("#188",),
            asked="A first visit says what the Studio is in the README's own words, starts the field with sound "
                  "in one action, and leads on to the visitor's own videos.",
            status="proven",
            proofs=(
                "src/simvltanea/browser/test_browser_studio.py::StageStudioTests::"
                "test_welcome_line_is_the_readmes_own_description",
                "src/simvltanea/browser/test_browser_studio.py::StudioBrowserTests::"
                "test_first_visit_says_what_this_is_and_gets_a_person_playing",
                "src/simvltanea/browser/test_browser_studio.py::StudioBrowserTests::"
                "test_welcome_play_turns_sound_on_and_hands_focus_to_the_controls",
                "src/simvltanea/browser/test_browser_studio.py::StudioBrowserTests::"
                "test_welcome_leads_to_the_visitors_own_videos",
                "src/simvltanea/browser/test_browser_studio.py::StudioBrowserTests::"
                "test_welcome_fits_phones_beside_the_controls_and_survives_blocked_storage",
            ),
            guides=("docs/authoring/BROWSER_STUDIO.md",),
        ),
        Ask(
            key="launch-page",
            title="A launch section in the README, with captures made from the Studio itself",
            sources=("#214",),
            asked="What this is in one plain paragraph, the live link, captures regenerated from the running "
                  "Studio, the play modes, your own library and the quick start.",
            status="proven",
            proofs=(
                "tools/publishing/test_launch_captures.py::CaptureDefinitionTests",
                "tools/publishing/test_launch_captures.py::ReadmeLaunchSectionTests",
                "tools/publishing/test_launch_captures.py::CaptureRegenerationTests",
            ),
            guides=("README.md",),
            commands=("python3 -m tools.publishing.launch_captures",),
        ),
        Ask(
            key="own-library-browser",
            title="Pick a folder of your own clips in the browser, nothing uploaded",
            sources=("#193",),
            asked="Choose or drop a folder and compose with its clips in every play mode; the files are read "
                  "locally and never leave the device.",
            status="proven",
            proofs=(
                "src/simvltanea/browser/test_browser_studio_own_library.py::LocalManifestTests",
                "src/simvltanea/browser/test_browser_studio_own_library.py::LocalLibraryBrowserTests",
            ),
            guides=("docs/authoring/BROWSER_STUDIO.md",),
        ),
        Ask(
            key="client-compiler",
            title="Compile a composition in the browser, without Python",
            sources=("#40", "#61", "#140"),
            asked="The browser compiles what Python compiles, including play states and cue events.",
            status="proven",
            proofs=(
                "src/simvltanea/browser/test_browser_compiler.py::CompilerParityTests",
                "src/simvltanea/browser/test_browser_compiler.py::PlayStateCompilerTests",
            ),
            guides=("docs/authoring/BROWSER_COMPILER.md",),
        ),
        Ask(
            key="keyboard",
            title="Keyboard control and a help overlay",
            sources=("#173",),
            asked="Every Studio control reachable by keyboard, with a help overlay and visible focus.",
            status="proven",
            proofs=(
                "src/simvltanea/browser/test_browser_studio.py::StudioBrowserTests::"
                "test_keyboard_reaches_every_control_with_a_help_overlay",
            ),
            guides=("docs/authoring/BROWSER_STUDIO.md",),
        ),
        Ask(
            key="touch",
            title="Touch and small screens: compose on a phone or tablet",
            sources=("#213",),
            asked="Panels reflow, every control reachable with a thumb and at least 44 px, gestures for swap, "
                  "mute and mode, no hover-only affordances, orientation changes handled, and audio starting "
                  "after the first touch.",
            status="proven-owner-check",
            proofs=(
                "src/simvltanea/browser/test_browser_studio_touch.py::GestureClassifierTests",
                "src/simvltanea/browser/test_browser_studio_touch.py::TouchStagingTests",
                "src/simvltanea/browser/test_browser_studio_touch.py::TouchStudioTests",
            ),
            guides=("docs/authoring/BROWSER_STUDIO.md",),
            owner="Compose with a finger on a physical phone and tablet, Safari included. The checks emulate a "
                  "touch screen in headless Chromium at three sizes; no real device or WebKit touch runs in CI.",
        ),
        Ask(
            key="accessibility",
            title="Keyboard and screen-reader use, checked in the gate",
            sources=("#220", "#286"),
            asked="Every Studio control has an accessible name and state, focus follows the layout and is "
                  "visible, text keeps 4.5:1 contrast, live changes are announced politely and nothing traps "
                  "focus, checked automatically in headless Chromium, on every surface the site serves: the "
                  "dialogs, the cycle display, the trouble panel, the device check page and the 404 page. The "
                  "Iterations catalog and every version's replay page (every public page outside the Studio, "
                  "found by walking the built site) are audited the same way, in light and dark, with alt "
                  "text, heading order, landmarks and reduced motion checked too, and each carries "
                  "link-preview tags and a title card.",
            status="proven",
            commands=("python3 -m tools.verification.verify_studio_accessibility",),
            proofs=(
                "tools/verification/test_verify_studio_accessibility.py::StudioAuditTests",
                "tools/verification/test_verify_studio_accessibility.py::AuditFindsFaultsTests",
                "tools/verification/test_verify_studio_accessibility.py::AuditFindsStudioFaultsTests",
                "tools/verification/test_verify_studio_accessibility.py::PublicPageStructureTests",
                "tools/verification/test_verify_studio_accessibility.py::PublicSiteAuditTests",
                "tools/verification/test_page_previews.py",
            ),
            guides=("docs/authoring/BROWSER_STUDIO.md",),
        ),
        Ask(
            key="continuous-playback",
            title="Continuous playback, boomerang loops and evolving sound",
            sources=("#89", "#88", "#95", "#240"),
            asked="Changing one panel never disturbs its neighbours; loops play forward-reverse without "
                  "turnaround freezes, your own clips too; panels compete for sound.",
            status="proven-owner-check",
            proofs=(
                "src/simvltanea/browser/test_browser_ecosystem.py::EcosystemTests",
                "src/simvltanea/browser/test_browser_handoff.py",
                "tools/media/test_build_boomerangs.py",
                "src/simvltanea/browser/test_browser_boomerang.py",
            ),
            guides=("docs/authoring/STUDIO_PLAYBACK.md", "docs/authoring/BROWSER_STUDIO.md",
                    "docs/authoring/WEBKIT_VERIFICATION.md"),
            owner="Open the device check page (`check.html`, linked from the help overlay) on a physical iPhone, "
                  "tap once, turn the phone, then check the receipt with "
                  "`python3 -m tools.verification.verify_device_receipt PATH --platform iPhone` and record it in "
                  "the WebKit verification guide; #89 stays open for that device run only.",
        ),
        Ask(
            key="play-modes",
            title="Choose which clips play: gravity and play modes",
            sources=("#66", "#174", "#175", "#285"),
            asked="Stickiness between related clips, presets as data, the same seed giving the same bytes at every "
                  "library edge, a worked example for every mode, and the modes in the browser Studio.",
            status="proven",
            proofs=(
                "src/simvltanea/authoring/test_play_modes.py",
                "src/simvltanea/authoring/test_gravity_scheduler.py",
                "tools/media/test_play_state.py",
                "src/simvltanea/authoring/test_play_mode_edges.py",
                "tools/media/test_play_examples_doc.py",
                "src/simvltanea/browser/test_browser_play.py",
                "src/simvltanea/browser/test_browser_studio_play_modes.py",
            ),
            guides=("docs/architecture/PLAY_MODES.md", "docs/architecture/GRAVITY.md",
                    "docs/authoring/BROWSER_STUDIO.md"),
        ),
        Ask(
            key="play-speed",
            title="Speed on a large library: start-up and clip switching held to a budget",
            sources=("#180", "#243", "#290"),
            asked="Measure start-up and clip switching on a large library for every play mode and in the browser "
                  "Studio, on a desktop and on an emulated phone, and fail when either goes over its budget.",
            status="proven",
            proofs=(
                "tools/media/test_play_benchmark.py::PlayBudgetTests",
                "tools/media/test_play_benchmark.py::ReportTests",
                "tools/media/test_play_benchmark.py::SyntheticLibraryTests",
                "src/simvltanea/authoring/test_play_switch_cost.py",
                "tools/media/test_studio_benchmark.py::StudioBudgetTests",
                "tools/media/test_studio_benchmark.py::BudgetArithmeticTests",
                "tools/media/test_studio_benchmark.py::FixtureTests",
                "tools/media/test_studio_benchmark.py::PhoneBudgetTests",
                "tools/media/test_studio_benchmark.py::PhoneProfileTests",
            ),
            guides=("docs/architecture/PLAY_PERFORMANCE.md",),
            commands=("python3 -m tools.media.play_benchmark --check-budget",
                      "python3 -m tools.media.studio_benchmark --check-budget",
                      "python3 -m tools.media.studio_benchmark --profile phone --check-budget"),
        ),
        Ask(
            key="clocking",
            title="Clocking: tempo relationships between loops",
            sources=("#190",),
            asked="Ratios, phase and drift between loops as one composable control, synchronized or free, "
                  "repeatable under a seed, with a display of where each loop is in its cycle.",
            status="proven",
            proofs=(
                "src/simvltanea/authoring/test_play_clock.py",
                "tools/media/test_clock_display.py",
                "src/simvltanea/browser/test_browser_compiler.py::PlayStateCompilerTests",
            ),
            guides=("docs/architecture/PLAY_MODES.md",),
        ),
        Ask(
            key="session-playlists",
            title="Save and reopen what was played",
            sources=("#176",),
            asked="A plain playlist file of clip ids, mode, seed and settings; missing clips are skipped and "
                  "named.",
            status="proven",
            proofs=(
                "src/simvltanea/authoring/test_play_session.py",
                "tools/media/test_play_session_cli.py",
            ),
            guides=("docs/authoring/SESSION_PLAYLISTS.md",),
        ),
        Ask(
            key="compositions",
            title="Save, name, reopen and share a composition by link",
            sources=("#186", "#239", "#245", "#288"),
            asked="An arrangement can be saved under a name, reopened, and shared as a link, including one made "
                  "from a person's own folder of clips or from videos dropped one by one, named by fingerprint "
                  "only and reopened where the same clips are present. A composition file can be checked without "
                  "the Studio, by a second reader held to the Studio's.",
            status="proven",
            proofs=(
                "src/simvltanea/browser/test_browser_studio_compositions.py::CompositionRecordTests",
                "src/simvltanea/browser/test_browser_studio_compositions.py::CompositionBrowserTests",
                "src/simvltanea/browser/test_browser_studio_compositions.py::CompositionBrowserTests::"
                "test_dropped_videos_save_by_fingerprint_and_reopen_from_the_same_videos_in_any_order",
                "src/simvltanea/browser/test_browser_composition_parity.py::ReaderParityTests",
                "src/simvltanea/authoring/test_composition_file.py::DocumentedFieldTests",
                "src/simvltanea/authoring/test_composition_file.py::StartingPointTests",
                "tests/test_composition_check.py",
                "src/simvltanea/browser/test_browser_composition_format.py::OwnClipsTests",
                "src/simvltanea/browser/test_browser_studio_own_library.py::LocalLibraryBrowserTests::"
                "test_a_composition_of_own_clips_is_saved_named_and_reopened_by_fingerprint",
                "src/simvltanea/browser/test_browser_studio_own_library.py::LocalLibraryBrowserTests::"
                "test_a_remembered_folder_reopens_a_composition_of_own_clips_by_itself",
            ),
            guides=("docs/authoring/STUDIO_COMPOSITIONS.md", "docs/COMPOSITION_FORMAT.md"),
            commands=("independent-loop-compositor composition check examples/starting-points/*.simvltanea.json",),
        ),
        Ask(
            key="composition-format",
            title="Composition files: a written format with versions, and old files that still open",
            sources=("#218",),
            asked="Every field of the composition file written down with its limits and a version number, "
                  "validated on load, with every earlier shape migrated and still opening.",
            status="proven",
            proofs=(
                "src/simvltanea/browser/test_browser_composition_format.py::WrittenFormatTests",
                "src/simvltanea/browser/test_browser_composition_format.py::VersionTests",
                "src/simvltanea/browser/test_browser_composition_format.py::EarlierShapeTests",
            ),
            guides=("docs/COMPOSITION_FORMAT.md", "docs/authoring/STUDIO_COMPOSITIONS.md"),
        ),
        Ask(
            key="studio-clocking",
            title="Tempo relationships between the Studio's loops: ratios, phases, drift and a cycle display",
            sources=("#238", "#287"),
            asked="Each panel's rate as a ratio of a master clock, its phase and an optional drift, in sync or free "
                  "mode, with a display of where each loop is in its cycle, saved with the composition and its link; "
                  "phases and drift may be seeded from the composition's seed, as play_clock seeds them.",
            status="proven",
            proofs=(
                "src/simvltanea/browser/test_browser_clocking.py::ParityTests",
                "src/simvltanea/browser/test_browser_clocking.py::SeededParityTests",
                "src/simvltanea/browser/test_browser_clocking.py::LinkTests",
                "src/simvltanea/browser/test_browser_clocking.py::StudioClockingBrowserTests",
                "src/simvltanea/browser/test_browser_composition_format.py::EarlierShapeTests",
                "src/simvltanea/browser/test_browser_starting_points.py::StartingPointTableTests",
            ),
            guides=("docs/authoring/BROWSER_STUDIO.md", "docs/COMPOSITION_FORMAT.md",
                    "docs/architecture/PLAY_MODES.md"),
        ),
        Ask(
            key="panels-listen",
            title="Panels that listen to each other: ducking and equal-power crossfades",
            sources=("#219",),
            asked="The loudness envelopes shape the mix: optional ducking so one panel yields when another "
                  "peaks, equal-power crossfades at clip changes, and a per-composition interaction strength "
                  "(off by default), deterministic and saved with the composition.",
            status="proven-owner-check",
            proofs=(
                "src/simvltanea/browser/test_browser_mix.py::DuckingTests",
                "src/simvltanea/browser/test_browser_mix.py::CrossfadeTests",
                "src/simvltanea/browser/test_browser_mix.py::ExportDuckingTests",
                "src/simvltanea/browser/test_browser_mix.py::CompositionInteractionTests",
                "src/simvltanea/browser/test_browser_mix.py::StudioDuckingBrowserTests",
            ),
            guides=("docs/architecture/AUDIO_ARCHITECTURE.md", "docs/authoring/STUDIO_COMPOSITIONS.md"),
            owner="Listen, and choose the strength. The checks read gains on synthetic tones in a muted headless "
                  "Chromium; how strongly real footage should interact is the owner's ear.",
        ),
        Ask(
            key="starting-points",
            title="Ten named starting compositions that ship with the Studio",
            sources=("#197",),
            asked="Ten compositions of the public library, each a different relationship between its loops, "
                  "opened with one click or one link.",
            status="proven",
            proofs=(
                "src/simvltanea/browser/test_browser_starting_points.py::StartingPointTableTests",
                "src/simvltanea/browser/test_browser_starting_points.py::StartingPointsResolveTests",
                "src/simvltanea/browser/test_browser_starting_points.py::StartingPointsBrowserTests",
                "tools/verification/test_verify_starting_points.py",
            ),
            guides=("docs/authoring/STARTING_POINTS.md",),
            commands=("python3 -m tools.verification.verify_starting_points",),
        ),
        Ask(
            key="export-video",
            title="Record a composition: export what plays as one video with sound",
            sources=("#187",),
            asked="Export the composition that is playing as one video file with its mixed sound, repeatable "
                  "for the same seed, with progress and cancel.",
            status="proven-owner-check",
            proofs=(
                "src/simvltanea/browser/test_browser_export.py::ExportHelperTests",
                "src/simvltanea/browser/test_browser_export.py::ExportBrowserTests",
            ),
            guides=("docs/authoring/BROWSER_STUDIO.md",),
            owner="Open an exported file and watch and listen to it. The tests decode the file and read its "
                  "sound in a muted headless Chromium; nobody has yet heard one.",
        ),
        Ask(
            key="viewer-safety",
            title="Viewer safety: flash limits and a calm mode",
            sources=("#198", "#241", "#242", "#284"),
            asked="Flashes are measured and limited, with a calm, reduced-motion mode and a first-screen warning; "
                  "an exported video holds the same limit as the screen.",
            status="proven",
            proofs=(
                "src/simvltanea/browser/test_browser_safety.py::FlashMeterTests",
                "src/simvltanea/browser/test_browser_safety.py::FlashLimiterTests",
                "src/simvltanea/browser/test_browser_safety.py::RedFlashTests",
                "src/simvltanea/browser/test_browser_safety.py::SafetyBrowserTests",
                "src/simvltanea/browser/test_browser_safety_gpu.py::VideoSourceChoiceTests",
                "src/simvltanea/browser/test_browser_safety_gpu.py::GpuSafetyBrowserTests",
                "src/simvltanea/browser/test_browser_export_safety.py::ExportGuardTests",
                "src/simvltanea/browser/test_browser_export_safety.py::ExportSafetyBrowserTests",
            ),
            guides=("docs/authoring/VIEWER_SAFETY.md",),
        ),
        Ask(
            key="studio-end-to-end",
            title="End-to-end tests against the built Studio",
            sources=("#189",),
            asked="A headless browser walks the built Studio from first load to playing, in the gate.",
            status="proven",
            proofs=("tests/test_studio_e2e.py::StudioEndToEndTests",),
            guides=("docs/authoring/BROWSER_STUDIO.md",),
        ),
        Ask(
            key="live-studio-check",
            title="Live check: one command drives the deployed Studio from load to every play mode",
            sources=("#211",),
            asked="A command that drives the live public Studio in headless Chromium: loads, fetches the "
                  "manifest, starts panels, confirms video frames advance and audio graphs are connected, "
                  "switches each play mode, opens one preset composition by link, and reports any console "
                  "error or failed request; exits non-zero on failure. The public library carries no "
                  "captured_at, motion, luma or hue, so the modes ordered on those axes (chronological, "
                  "reverse_chronological, oldest_meets_newest, newest_meets_oldest, round_clips, "
                  "calm_to_intense, dark_to_light, rainbow) refuse there: the check accepts only that "
                  "refusal, requires the Studio's random fallback to play, and reports those modes as "
                  "refused, not as played.",
            status="proven",
            proofs=(
                "tools/verification/test_verify_live_studio.py::"
                "LiveStudioCheckTests::test_live_studio_check_passes_against_staged_site",
                "tools/verification/test_verify_live_studio.py::"
                "LiveStudioCheckTests::test_a_panel_that_stops_presenting_frames_fails_while_its_clock_moves",
                "tools/verification/test_verify_live_studio.py::"
                "LiveStudioCheckTests::test_a_panel_graph_that_carries_no_signal_fails",
                "tools/verification/test_verify_live_studio.py::"
                "LiveStudioCheckTests::test_live_studio_check_fails_on_a_site_that_is_not_a_studio",
            ),
            commands=("python3 -m tools.verification.verify_live_studio",),
            guides=("docs/authoring/BROWSER_STUDIO.md",),
        ),
        Ask(
            key="offline-install",
            title="Install the Studio to a home screen and play offline, never a stale build",
            sources=("#244",),
            asked="A web app manifest and an offline worker: the Studio opens and plays its built-in loops "
                  "and any clips already played without a network, and a new deployment replaces the cache.",
            status="proven-owner-check",
            proofs=("tests/test_studio_offline.py::StudioOfflineTests",
                    "src/simvltanea/browser/test_browser_offline.py::OfflineFilesTests",
                    "tools/verification/test_build_studio_site.py::BuildStudioSiteTests::"
                    "test_worker_whose_cache_name_does_not_match_the_build_refuses_publication"),
            guides=("docs/authoring/BROWSER_STUDIO.md", "docs/authoring/STUDIO_DEPLOYMENT.md"),
            owner="Add the deployed Studio to an iPhone home screen, open it once online, then in flight mode; "
                  "the tests drive Chromium, not Safari.",
        ),
        Ask(
            key="quick-start",
            title="A new person playing their own clips in ten minutes on Mac or Windows",
            sources=("#181",),
            asked="One guide takes a newcomer from nothing to their own clips playing, on either system.",
            status="proven-owner-check",
            proofs=("tests/test_quick_start.py::QuickStartTests",),
            guides=("docs/authoring/QUICK_START.md",),
            owner="Hand the quick start to someone new, on a Mac and on a Windows PC, and time it; the test "
                  "runs every command in the guide but cannot time a person.",
        ),
    )),
    Group("Clips, privacy and the command line", (
        Ask(
            key="proxies",
            title="Light, colour-correct, browser-playable proxies",
            sources=("#46", "#53"),
            asked="Small H.264 proxies with rotation baked in and the correct colour range; bad inputs refused "
                  "one line at a time.",
            status="proven",
            proofs=("src/independent_loop_compositor/test_proxy.py::ProxyCommandTests",),
            guides=("docs/authoring/PROXY_CLIPS.md",),
        ),
        Ask(
            key="cli-doctor",
            title="An installed command with a version, a prerequisite check and one-line errors",
            sources=("#44",),
            asked="`doctor` checks FFmpeg; errors are one line, not tracebacks.",
            status="proven",
            proofs=("tools/verification/test_cli_doctor.py::CommandLineTests",),
            guides=("docs/authoring/WINDOWS_AND_MAC.md",),
        ),
        Ask(
            key="manifest-builder",
            title="Turn any folder of clips into a library the Studio can play",
            sources=("#196",),
            asked="One command builds proxies, thumbnails and a manifest from a folder, rebuilds only what "
                  "changed, and stages the library beside the Studio.",
            status="proven",
            proofs=("tools/media/test_build_library_manifest.py::BuildLibraryManifestTests",),
            guides=("docs/authoring/MANIFEST_BUILDER.md",),
            commands=("python3 -m tools.media.build_library_manifest /path/to/clips --out /path/to/library "
                      "--dry-run",),
        ),
        Ask(
            key="safe-export",
            title="Export Live Photos safely at album scale",
            sources=("#42",),
            asked="Resumable, stoppable export that refuses a metered link and never writes into the Photos "
                  "library or the repository.",
            status="proven-owner-check",
            proofs=(
                "tools/media/test_export_photos_album.py::ResumeAndRetryTests",
                "tools/media/test_export_photos_album.py::StopTests",
                "tools/media/test_export_photos_album.py::MeteredLinkTests",
                "tools/media/test_export_photos_album.py::PrivateRootTests",
            ),
            guides=("docs/authoring/LIVE_PHOTOS_EDITION.md",),
            owner="Resume the export from its receipt on the Mac that holds the library; it is paused at 897 "
                  "clips (#71).",
        ),
        Ask(
            key="no-gps-exif",
            title="The public demo never carries GPS or EXIF",
            sources=("#154",),
            asked="Every clip and still that can reach the public site is stripped and checked for location, "
                  "capture time and device data.",
            status="proven",
            proofs=(
                "tools/verification/test_media_metadata_stripping.py::MetadataStrippingTests",
                "tools/verification/test_public_site.py::PublicMediaTagTests",
                "tools/verification/test_verify_live_site.py::LiveSiteTests",
                "src/independent_loop_compositor/test_proxy.py::ProxyCommandTests::"
                "test_proxy_strips_gps_and_private_stream_handler",
            ),
            guides=("docs/authoring/PUBLIC_DEMO.md",),
        ),
    )),
    Group("The lab", (
        Ask(
            key="performance-mode",
            title="Performance mode: full screen, no chrome, keyboard and MIDI control",
            sources=("#194",),
            asked="Play a composition full screen with no chrome, every action on the keyboard and on a MIDI "
                  "controller, with a printable key map.",
            status="proven-owner-check",
            proofs=(
                "src/simvltanea/lab/test_lab_unit.py::LabUnitTests::test_node_unit_suite_passes",
                "src/simvltanea/lab/test_lab_unit.py::KeymapTests",
            ),
            guides=("docs/authoring/LAB.md",),
            owner="Play performance mode with a real MIDI controller. The tests drive the mapping with "
                  "synthetic MIDI messages; no hardware controller has been tried.",
        ),
    )),
    Group("The Mac app", (
        Ask(
            key="mac-app",
            title="A native Mac app over the owner's Photos videos, with sound",
            sources=("#101", "#164", "#165", "#161"),
            asked="Import from Photos with a picker (album, days, favourites, clip count), measure each clip's "
                  "sound, tag clips and build boomerang variants, strip private metadata, and play the Studio "
                  "over the result.",
            status="proven-owner-check",
            proofs=(
                "tests/test_macos_app.py::SwiftLimitsMatchThePythonStager",
                "tests/test_macos_app.py::SwiftLibraryPassesPythonChecks",
                "tests/test_macos_release.py::ReleaseScriptDryRun",
                "tools/verification/test_verify_mac_release.py::MacReleaseValidatorTests",
            ),
            guides=("tools/mac-app/README.md",),
            commands=("python3 -m tools.verification.verify_mac_release",
                      "cd tools/mac-app && swift run --build-system native simv-tests",
                      "SIMV_DEVELOPER_ID=... SIMV_NOTARY_PROFILE=... tools/mac-app/release_app.sh"),
            owner="Run `simv-tests` on a Mac, open the app window with real Photos access, and watch four decks "
                  "play in its web view; then decide on Developer ID signing and notarisation.",
        ),
    )),
)

OWNER_ONLY: tuple[tuple[str, str], ...] = (
    ("Windows in CI", "Copy `docs/ci/windows-ci.yml` to `.github/workflows/`. The automation token cannot "
                      "write workflow files."),
    ("Mac app on real Photos", "Run `simv-tests`, open the app, grant Photos access, import four clips and watch "
                               "them play with sound. No window has been observed with real Photos access."),
    ("Signing", "Developer ID signing and notarisation of the Mac app need the owner's Apple account; then run "
                "`SIMV_DEVELOPER_ID=... SIMV_NOTARY_PROFILE=... tools/mac-app/release_app.sh` "
                "([Mac app](../tools/mac-app/README.md#release-signing-and-notarisation))."),
    ("Physical iPhone", "Run the device check page (`check.html`) on an iPhone and record its receipt in "
                        "[WebKit verification](authoring/WEBKIT_VERIFICATION.md#physical-iphone-the-device-check-page); "
                        "this is all that keeps #89 open."),
    ("The album", "Resume the Live Photos export (paused at 897 clips), run the tagger with "
                  "`--confirm-upload` and the owner's API key, and read `tag_coverage` until nothing is "
                  "untagged."),
    ("Listening", "An audible review of four panels of real footage, including clipping, and of one exported "
                  "video."),
    ("MIDI controller", "Play the lab's performance mode with a real MIDI controller; the tests use synthetic "
                        "messages."),
    ("Design approval", "Approve or change the strips, the zoom curve and the authored layouts; all are "
                        "engineering presets, not artist-approved designs."),
    ("Announcement", "The day before posting, run `python3 -m tools.verification.preflight --live URL` and "
                     "continue only when it prints `GO`; then choose the go-live date. Publishing or "
                     "redeploying the site is the owner's step; the preflight never publishes."),
    ("Historical originals", "The TripTicks source MOV is still missing; only the owner can supply it."),
)

IN_FLIGHT: tuple[tuple[str, str], ...] = (
    ("#89", "Continuous playback awaiting the owner's device receipt"),
    ("#71", "Owner decisions pending"),
    ("#375", "Public-site page-weight and third-party budget"),
)


PLACES: tuple[tuple[str, str], ...] = (
    ("mac", "On the Mac with the real library"),
    ("windows", "On a Windows PC"),
    ("devices", "On an iPhone and a tablet"),
    ("github", "In GitHub settings"),
    ("senses", "By listening or looking"),
)

NO_RECEIPT = "no receipt"


@dataclass(frozen=True)
class OwnerStep:
    """One step of the owner's runbook, restating what the asks it closes already say for the owner.

    ``commands`` are run as written; ``action`` is what to open, do or watch. ``receipt`` is the file or output
    the step leaves and ``verify`` the command that checks it; a step with neither says ``no receipt``.
    ``recorded`` names where the result goes: issues (``#N``) and guides (``path`` or ``path#anchor``), each
    one the checklist already names for an ask the step closes. ``closes`` lists those asks. A step that is
    another way to close the same asks as an earlier step names that step in ``instead_of`` and closes none
    itself, so every ask appears in the runbook exactly once.
    """
    key: str
    place: str
    title: str
    action: str
    recorded: tuple[str, ...]
    closes: tuple[str, ...] = ()
    commands: tuple[str, ...] = ()
    receipt: str = ""
    verify: str = ""
    instead_of: str = ""


LIVE_ROOT = "/path/to/live-photos"

OWNER_STEPS: tuple[OwnerStep, ...] = (
    OwnerStep(
        key="owner-mac-app",
        place="mac",
        title="Import four clips in the Mac app and watch them play",
        commands=("cd tools/mac-app && swift run --build-system native simv-tests",),
        action="Open the Mac app, grant Photos access, import with a clip count of 4 and watch the four decks "
               "play in its web view. Then decide on Developer ID signing and notarisation; once decided, "
               "`SIMV_DEVELOPER_ID=... SIMV_NOTARY_PROFILE=... tools/mac-app/release_app.sh` builds the release.",
        recorded=("tools/mac-app/README.md", "docs/authoring/OWN_LIBRARY.md"),
        closes=("own-library", "mac-app"),
    ),
    OwnerStep(
        key="owner-album",
        place="mac",
        title="Resume the album export, tag every clip and count what is left",
        commands=(f"python3 -m tools.media.export_photos_album --root {LIVE_ROOT}",
                  f"python3 -m tools.media.tag_clips run --root {LIVE_ROOT} --confirm-upload"),
        action="The export resumes from its receipts (it is paused at 897 clips). The tagger needs the owner's "
               "API key; nothing is uploaded without `--confirm-upload`.",
        receipt="the `tag_coverage` counts; the album is done when `untagged` is zero",
        verify=f"python3 -m tools.media.tag_coverage --root {LIVE_ROOT} --counts-only",
        recorded=("#71", "docs/authoring/LIVE_PHOTOS_EDITION.md"),
        closes=("tag-and-screen-album", "safe-export"),
    ),
    OwnerStep(
        key="owner-windows-check",
        place="windows",
        title="Run the Windows checks once and keep the receipt",
        commands=("py -3 -m tools.verification.windows_check",),
        action="Follow the Windows guide on a Windows 10 or 11 PC; the command checks the prerequisites, runs "
               "the three checks and writes a receipt.",
        receipt="`var\\proofs\\windows-check\\receipt.json`",
        verify="py -3 -m tools.verification.windows_check --verify-receipt var\\proofs\\windows-check\\receipt.json",
        recorded=("#167", "docs/authoring/WINDOWS_AND_MAC.md#run-the-checks-on-a-windows-pc-with-one-command"),
        closes=("windows-and-mac",),
    ),
    OwnerStep(
        key="owner-quick-start",
        place="windows",
        title="Time a newcomer through the quick start, on Windows and on a Mac",
        action="Hand the quick start to someone new, on a Windows PC and on a Mac, and time them from nothing "
               "to their own clips playing.",
        recorded=("#181", "docs/authoring/QUICK_START.md"),
        closes=("quick-start",),
    ),
    OwnerStep(
        key="owner-device-check",
        place="devices",
        title="Run the device check page on a physical iPhone",
        action="Open `check.html` on the deployed Studio in Safari (it is linked from the help overlay), tap "
               "once, turn the phone sideways and back, then copy the receipt into a file.",
        receipt="the device check receipt, saved as a file",
        verify="python3 -m tools.verification.verify_device_receipt PATH --platform iPhone",
        recorded=("#89", "docs/authoring/WEBKIT_VERIFICATION.md#recording-the-run"),
        closes=("continuous-playback",),
    ),
    OwnerStep(
        key="owner-touch",
        place="devices",
        title="Compose with a finger on a phone and a tablet",
        action="On a physical phone and a tablet, Safari included, compose in the Studio by touch: swap, mute "
               "and change mode with gestures, and turn the device.",
        recorded=("#213", "docs/authoring/BROWSER_STUDIO.md"),
        closes=("touch",),
    ),
    OwnerStep(
        key="owner-offline",
        place="devices",
        title="Add the Studio to an iPhone home screen and play it offline",
        action="Add the deployed Studio to an iPhone home screen, open it once online, then again in flight "
               "mode.",
        recorded=("#244", "docs/authoring/STUDIO_DEPLOYMENT.md"),
        closes=("offline-install",),
    ),
    OwnerStep(
        key="owner-windows-ci",
        place="github",
        title="Add the Windows job to CI",
        action="Copy `docs/ci/windows-ci.yml` to `.github/workflows/`; the automation token cannot write "
               "workflow files. The job then runs on every pull request.",
        recorded=("docs/authoring/WINDOWS_AND_MAC.md#windows-job",),
        instead_of="owner-windows-check",
    ),
    OwnerStep(
        key="owner-listen",
        place="senses",
        title="Listen to four panels of real footage and to one exported video",
        action="Play four panels of real footage with sound and listen for balance and clipping; set the "
               "panel interaction strength by ear; then export a composition and watch and listen to the "
               "file.",
        recorded=("#166", "#219", "#187"),
        closes=("four-panels-sound", "panels-listen", "export-video"),
    ),
    OwnerStep(
        key="owner-design",
        place="senses",
        title="Approve or change the strips and the zoom curve",
        action="Look at the full-bleed strips for 1 to 12 panels and the zoom curve, and approve or change "
               "them; they are engineering presets matched to the owner's sketch.",
        recorded=("#48", "docs/authoring/LAYOUT_PRESETS.md"),
        closes=("full-bleed-strips",),
    ),
    OwnerStep(
        key="owner-midi",
        place="senses",
        title="Play performance mode with a real MIDI controller",
        action="Open the lab's performance mode and play it from a hardware MIDI controller; the tests use "
               "synthetic messages.",
        recorded=("#194", "docs/authoring/LAB.md#performance-mode"),
        closes=("performance-mode",),
    ),
)


def all_asks() -> tuple[Ask, ...]:
    return tuple(ask for group in GROUPS for ask in group.asks)


def owner_asks() -> tuple[Ask, ...]:
    """The asks whose status says a check remains that only the owner can make."""
    return tuple(ask for ask in all_asks() if ask.status != "proven")


def runbook_steps() -> list[tuple[int, OwnerStep]]:
    """Every owner step, numbered in one list ordered by place."""
    ordered = [step for place, _ in PLACES for step in OWNER_STEPS if step.place == place]
    return list(enumerate(ordered, start=1))


MODULE_COMMAND = re.compile(r"(?:^|&&\s*|\s)(?:python3|py -3) -m ([A-Za-z_][\w.]*)")


def runbook_modules() -> tuple[str, ...]:
    """Every Python module the runbook tells the owner to run, in first-named order."""
    modules: list[str] = []
    for step in OWNER_STEPS:
        for text in (*step.commands, step.verify, step.action):
            for module in MODULE_COMMAND.findall(text):
                if module not in modules:
                    modules.append(module)
    return tuple(modules)


def _issue_link(ref: str) -> str:
    if ref.startswith("#"):
        return f"[{ref}](https://github.com/4444J99/tool-video-loop-compositor/issues/{ref[1:]})"
    return f"[{ref}](../{ref}.md)"


def _page_link(path: str) -> str:
    target = os.path.relpath(path, "docs").replace(os.sep, "/")
    return f"[{path}]({target})"


def _cell(text: str) -> str:
    return text.replace("|", "\\|")


def render() -> str:
    lines = [
        "# Launch readiness",
        "",
        "Everything the owner asked the Studio and the Mac app to do, the proof behind each ask, and what only",
        "the owner can do. The asks come from the issues, pull requests and guides in this repository.",
        "",
        "This page is generated from `tools/verification/launch_checklist.py`. Regenerate it with",
        "`python3 -m tools.verification.launch_checklist --write`. The check",
        "`python3 -m tools.verification.launch_checklist` fails when the page is stale, when a proof names a",
        "test that does not exist, or when a linked guide is missing. Run every proof, ask by ask, with",
        "`python3 -m tools.verification.launch_checklist --run`. The [owner's runbook](#owners-runbook) puts",
        "every check that only the owner can make in one list grouped by place; print it alone with `--owner`.",
        "",
        "A proof is a pytest node id; `python3 -m pytest -q` runs every one of them. A check that plays sound",
        "reads the Web Audio graph in a muted headless Chromium; none plays through a speaker. A run is not",
        "recorded on this page, so the page stays the same bytes for the same checklist.",
        "",
        "## Summary",
        "",
        "| Ask | Status |",
        "| --- | --- |",
    ]
    for ask in all_asks():
        lines.append(f"| [{_cell(ask.title)}](#{ask.key}) | {STATUSES.get(ask.status, ask.status)} |")
    for group in GROUPS:
        lines += ["", f"## {group.title}"]
        for ask in group.asks:
            lines += ["", f'<a id="{ask.key}"></a>', "", f"### {ask.title}", ""]
            lines.append(f"- **Asked in:** {', '.join(_issue_link(ref) for ref in ask.sources)}")
            lines.append(f"- **Ask:** {ask.asked}")
            lines.append(f"- **Status:** {STATUSES.get(ask.status, ask.status)}")
            if ask.guides:
                lines.append(f"- **Guide:** {', '.join(_page_link(path) for path in ask.guides)}")
            lines.append("- **Proof:**")
            lines += [f"  - `{proof}`" for proof in ask.proofs]
            if ask.commands:
                lines.append("- **Run it:**")
                lines += [f"  - `{command}`" for command in ask.commands]
            if ask.owner:
                lines.append(f"- **Only the owner:** {ask.owner}")
    lines += ["", *render_runbook().rstrip("\n").split("\n")]
    lines += ["", "## What only the owner can do", "", "| Item | What |", "| --- | --- |"]
    lines += [f"| {_cell(item)} | {_cell(what)} |" for item, what in OWNER_ONLY]
    lines += ["", "## Asked and still being built", "",
              "These asks have their own open issues; each records its proof when it closes.", ""]
    lines += [f"- {_issue_link(ref)}: {title}" for ref, title in IN_FLIGHT]
    lines.append("")
    return "\n".join(lines)


def _recorded_link(ref: str) -> str:
    if ref.startswith("#"):
        return _issue_link(ref)
    path, _, anchor = ref.partition("#")
    target = os.path.relpath(path, "docs").replace(os.sep, "/")
    return f"[{path}]({target}{'#' + anchor if anchor else ''})"


def render_runbook() -> str:
    """The owner's runbook: one numbered list of every owner step, grouped by place (Markdown)."""
    asks = {ask.key: ask for ask in all_asks()}
    steps = runbook_steps()
    number = {step.key: (n, step) for n, step in steps}
    lines = [
        "## Owner's runbook",
        "",
        "Every check that only the owner can make, in one list grouped by where it is done, so a few sittings",
        "close them all. Each step names what to run or open, the receipt it leaves and the command that",
        "checks it (or \"no receipt\" where the checklist names none), where the result is recorded and the",
        "asks it closes. Print this section alone with `python3 -m tools.verification.launch_checklist --owner`.",
    ]
    for place, heading in PLACES:
        lines += ["", f"### {heading}"]
        for n, step in steps:
            if step.place != place:
                continue
            lines.append("")
            lines += [f'<a id="{step.key}"></a>', "", f"#### {n}. {step.title}", ""]
            lines += [f"- **Run:** `{command}`" for command in step.commands]
            lines.append(f"- **Do:** {step.action}")
            if step.receipt:
                lines.append(f"- **Receipt:** {step.receipt}; check it with `{step.verify}`")
            else:
                lines.append(f"- **Receipt:** {NO_RECEIPT}")
            lines.append(f"- **Recorded in:** {', '.join(_recorded_link(ref) for ref in step.recorded)}")
            if step.instead_of:
                other_n, other = number[step.instead_of]
                lines.append(f"- **Closes:** in place of step {other_n} "
                             f"([{_cell(other.title)}](#{other.key})), the same asks")
            else:
                lines.append(f"- **Closes:** " + ", ".join((f"[{_cell(asks[key].title)}](#{key})" if key in asks else f"`{key}`")
                                                            for key in step.closes))
    lines.append("")
    return "\n".join(lines)


def runbook_problems(root: Path = REPO_ROOT) -> list[str]:
    """Every owner ask is closed by exactly one runbook step, and every step uses only what the checklist names."""
    found: list[str] = []
    asks = {ask.key: ask for ask in all_asks()}
    places = {place for place, _ in PLACES}
    keys = [step.key for step in OWNER_STEPS]
    found += [f"runbook: duplicate step {key}" for key in sorted({k for k in keys if keys.count(k) > 1})]
    closed = [key for step in OWNER_STEPS for key in step.closes]
    for ask in owner_asks():
        if closed.count(ask.key) != 1:
            found.append(f"runbook: {ask.key} is closed by {closed.count(ask.key)} steps, not one")
    steps = {step.key: step for step in OWNER_STEPS}
    for step in OWNER_STEPS:
        where = f"runbook: {step.key}"
        if step.place not in places:
            found.append(f"{where}: unknown place {step.place}")
        for key in step.closes:
            if key not in asks:
                found.append(f"{where}: closes unknown ask {key}")
            elif asks[key].status == "proven":
                found.append(f"{where}: closes {key}, which is proven and leaves the owner nothing")
        if bool(step.instead_of) == bool(step.closes):
            found.append(f"{where}: must either close asks or stand in place of another step")
        if step.instead_of and (step.instead_of not in steps or not steps[step.instead_of].closes):
            found.append(f"{where}: stands in place of {step.instead_of}, which is not a step that closes asks")
        if bool(step.receipt) != bool(step.verify):
            found.append(f"{where}: a receipt needs the command that verifies it, and a command a receipt")
        source = steps[step.instead_of] if step.instead_of in steps else step
        named = [ask for key in source.closes if key in asks for ask in [asks[key]]]
        for ref in step.recorded:
            path = ref.partition("#")[0]
            if ref.startswith("#"):
                ok = any(ref in ask.sources or re.search(rf"{re.escape(ref)}\b", ask.owner) for ask in named)
            else:
                ok = any(path in ask.guides for ask in named)
                if not (root / path).is_file():
                    found.append(f"{where}: {path} does not exist")
            if not ok:
                found.append(f"{where}: records in {ref}, which the asks it closes do not name")
        if not step.recorded:
            found.append(f"{where}: names nowhere to record the result")
    for module in runbook_modules():
        relative = Path(*module.split("."))
        if not ((root / relative).with_suffix(".py").is_file() or (root / relative / "__main__.py").is_file()):
            found.append(f"runbook: python module {module} does not exist")
    return found


def _defined(tree: ast.Module, parts: list[str]) -> bool:
    """True when ``Class[::Inner]::name`` is defined: every part but the last is a class."""
    body = tree.body
    for depth, name in enumerate(parts):
        last = depth == len(parts) - 1
        kinds = (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef) if last else (ast.ClassDef,)
        node = next((n for n in body if isinstance(n, kinds) and n.name == name), None)
        if node is None:
            return False
        body = node.body
    return True


def proof_problems(proof: str, root: Path = REPO_ROOT) -> list[str]:
    path, *parts = proof.split("::")
    file = root / path
    if not path.endswith(".py") or not Path(path).name.startswith("test_"):
        return [f"{proof}: not a test file"]
    if not file.is_file():
        return [f"{proof}: file does not exist"]
    if not parts:
        return []
    tree = ast.parse(file.read_text(encoding="utf-8"), filename=path)
    if not _defined(tree, parts):
        return [f"{proof}: {'::'.join(parts)} is not defined in {path}"]
    return []


class IssueReadError(RuntimeError):
    """A redacted GitHub issue collection failure."""


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, request, fp, code, message, headers, newurl):
        raise IssueReadError(f"redirect-refused:{code}")


class IssueReader:
    """Read issue objects from the one configured GitHub REST host."""

    def __init__(self, token: str | None = None):
        self.token = token
        self.opener = build_opener(_NoRedirect())

    def issue(self, number: int) -> dict[str, Any]:
        if number < 1:
            raise ValueError("invalid issue number")
        url = f"https://api.github.com/repos/{GITHUB_REPOSITORY}/issues/{number}"
        headers = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28",
                   "User-Agent": "simvltanea-launch-checklist"}
        if self.token:
            headers["Authorization"] = "Bearer " + self.token
        try:
            with self.opener.open(Request(url, headers=headers, method="GET"), timeout=30) as response:
                payload = response.read(1024 * 1024 + 1)
            if len(payload) > 1024 * 1024:
                raise IssueReadError("response-too-large")
            value = json.loads(payload)
        except HTTPError as error:
            raise IssueReadError(f"http:{error.code}") from None
        except (URLError, OSError, ValueError, json.JSONDecodeError):
            raise IssueReadError("unavailable-or-invalid-json") from None
        if (not isinstance(value, dict) or value.get("number") != number or
                value.get("state") not in ("open", "closed") or not isinstance(value.get("title"), str) or
                "pull_request" in value):
            raise IssueReadError("invalid-issue-object")
        return value


def issue_snapshot(reader: IssueReader, now: datetime | None = None) -> dict[str, Any]:
    """Collect the issue state needed by the offline launch check."""
    observed = now or datetime.now(timezone.utc)
    if observed.tzinfo is None:
        raise ValueError("snapshot time must include a timezone")
    issues = []
    for ref, _ in IN_FLIGHT:
        number = int(ref[1:])
        value = reader.issue(number)
        issues.append({"number": number, "state": value["state"], "title": value["title"]})
    return {"schema": "simvltanea.issue-states.v1", "repository": GITHUB_REPOSITORY,
            "observed_at": observed.astimezone(timezone.utc).isoformat(), "issues": issues}


def write_issue_snapshot(reader: IssueReader | None = None, root: Path = REPO_ROOT,
                         now: datetime | None = None) -> None:
    """Refresh the public state-only snapshot; credentials are never serialized."""
    report = issue_snapshot(reader or IssueReader(os.environ.get("GITHUB_TOKEN")), now)
    path = root / ISSUE_SNAPSHOT
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8", newline="\n")


def load_issue_snapshot(root: Path = REPO_ROOT) -> tuple[dict[int, str], list[str], list[str]]:
    """Return states, failures, and non-failing age warnings from the checked-in snapshot."""
    path = root / ISSUE_SNAPSHOT
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
        if (value.get("schema") != "simvltanea.issue-states.v1" or
                value.get("repository") != GITHUB_REPOSITORY or not isinstance(value.get("issues"), list)):
            raise ValueError
        observed = datetime.fromisoformat(value["observed_at"])
        if observed.tzinfo is None:
            raise ValueError
        states = {row["number"]: row["state"] for row in value["issues"]
                  if isinstance(row, dict) and isinstance(row.get("number"), int)
                  and row.get("state") in ("open", "closed")}
    except (OSError, ValueError, TypeError, KeyError, json.JSONDecodeError):
        return {}, [f"{ISSUE_SNAPSHOT.as_posix()} is missing or invalid; run with --refresh-issues"], []
    warnings = []
    if datetime.now(timezone.utc) - observed.astimezone(timezone.utc) > SNAPSHOT_MAX_AGE:
        warnings.append(f"{ISSUE_SNAPSHOT.as_posix()} is older than 30 days; refresh recommended")
    return states, [], warnings


def in_flight_problems(root: Path = REPO_ROOT) -> list[str]:
    """An ask is either proven (an ``Ask`` cites its issue) or still being built (``IN_FLIGHT``), never both, where "cited" counts only asks whose status is `proven` (an owner-check ask may cite an issue that is still open)."""
    cited = {ref for ask in all_asks() if ask.status == "proven" for ref in ask.sources}
    refs = [ref for ref, _ in IN_FLIGHT]
    found = [f"in flight: duplicate {ref}" for ref in sorted({r for r in refs if refs.count(r) > 1})]
    found += [f"in flight: {ref} is cited as the source of a proven ask; remove it from IN_FLIGHT"
              for ref in refs if ref in cited]
    states, snapshot_errors, _ = load_issue_snapshot(root)
    found += snapshot_errors
    for ref in refs:
        number = int(ref[1:])
        if number not in states:
            found.append(f"in flight: {ref} is absent from {ISSUE_SNAPSHOT.as_posix()}")
        elif states[number] == "closed":
            found.append(f"in flight: {ref} is closed in {ISSUE_SNAPSHOT.as_posix()}; remove it from IN_FLIGHT")
    return found


def problems(root: Path = REPO_ROOT) -> list[str]:
    found: list[str] = []
    keys = [ask.key for ask in all_asks()]
    found += [f"duplicate ask key {key}" for key in sorted({k for k in keys if keys.count(k) > 1})]
    for ask in all_asks():
        if ask.status not in STATUSES:
            found.append(f"{ask.key}: unknown status {ask.status}")
        if not ask.proofs and ask.status != "owner":
            found.append(f"{ask.key}: no proof")
        if ask.status != "proven" and not ask.owner:
            found.append(f"{ask.key}: status {ask.status} names nothing for the owner")
        if ask.status == "proven" and ask.owner:
            found.append(f"{ask.key}: proven, yet names something for the owner")
        for proof in ask.proofs:
            found += [f"{ask.key}: {problem}" for problem in proof_problems(proof, root)]
        found += [f"{ask.key}: guide {guide} does not exist" for guide in ask.guides if not (root / guide).is_file()]
    found += in_flight_problems(root)
    found += runbook_problems(root)
    page = root / PAGE
    if not page.is_file():
        found.append(f"{PAGE.as_posix()} does not exist; run with --write")
    elif page.read_text(encoding="utf-8") != render():
        found.append(f"{PAGE.as_posix()} is stale; run with --write")
    return found


def run_proofs(asks: tuple[Ask, ...], root: Path = REPO_ROOT) -> list[dict]:
    results = []
    for ask in asks:
        junit = root / "var" / "proofs" / "launch" / f"{ask.key}.xml"
        junit.parent.mkdir(parents=True, exist_ok=True)
        proc = subprocess.run(
            [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", f"--junitxml={junit}", *ask.proofs],
            cwd=root, capture_output=True, text=True, encoding="utf-8", errors="replace")
        summary = next((line for line in reversed(proc.stdout.splitlines()) if line.strip()), "")
        if proc.returncode == 0:
            verdict = "SKIP" if " passed" not in summary and "skipped" in summary else "PASS"
        else:
            verdict = "FAIL"
        results.append({"ask": ask.key, "verdict": verdict, "pytest": summary.strip("= ")})
    return results


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--write", action="store_true", help="rewrite docs/LAUNCH.md from the checklist data")
    parser.add_argument("--refresh-issues", action="store_true",
                        help="refresh config/issue-states.json from the GitHub REST API")
    parser.add_argument("--run", action="store_true", help="run every proof with pytest, ask by ask")
    parser.add_argument("--only", action="append", default=[], metavar="KEY", help="with --run: only this ask")
    parser.add_argument("--json", action="store_true", help="with --run: print the results as JSON")
    parser.add_argument("--owner", action="store_true", help="print the owner's runbook alone and exit")
    args = parser.parse_args(argv)
    if args.owner:
        if args.write or args.refresh_issues or args.run or args.only or args.json:
            print("--owner prints the runbook alone; it takes no other option", file=sys.stderr)
            return 2
        sys.stdout.write(render_runbook())
        return 0
    known = {ask.key for ask in all_asks()}
    unknown = [key for key in args.only if key not in known]
    if unknown:
        print(f"unknown ask: {', '.join(unknown)}", file=sys.stderr)
        return 2
    if args.refresh_issues:
        try:
            write_issue_snapshot()
        except (IssueReadError, ValueError):
            print("issue snapshot refresh failed", file=sys.stderr)
            return 2
    if args.write:
        (REPO_ROOT / PAGE).write_text(render(), encoding="utf-8", newline="\n")
    _, _, warnings = load_issue_snapshot()
    for warning in warnings:
        print(f"warning: {warning}", file=sys.stderr)
    found = problems()
    for problem in found:
        print(problem, file=sys.stderr)
    if found:
        return 1
    if not args.run:
        print("launch checklist ok")
        return 0
    chosen = tuple(ask for ask in all_asks() if not args.only or ask.key in args.only)
    results = run_proofs(chosen)
    if args.json:
        print(json.dumps(results, indent=2, sort_keys=True))
    else:
        for result in results:
            print(f"{result['verdict']} {result['ask']}: {result['pytest']}")
    return 1 if any(result["verdict"] == "FAIL" for result in results) else 0


if __name__ == "__main__":
    sys.exit(main())
