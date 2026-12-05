# Launch readiness

Everything the owner asked the Studio and the Mac app to do, the proof behind each ask, and what only
the owner can do. The asks come from the issues, pull requests and guides in this repository.

This page is generated from `tools/verification/launch_checklist.py`. Regenerate it with
`python3 -m tools.verification.launch_checklist --write`. The check
`python3 -m tools.verification.launch_checklist` fails when the page is stale, when a proof names a
test that does not exist, or when a linked guide is missing. Run every proof, ask by ask, with
`python3 -m tools.verification.launch_checklist --run`. The [owner's runbook](#owners-runbook) puts
every check that only the owner can make in one list grouped by place; print it alone with `--owner`.

A proof is a pytest node id; `python3 -m pytest -q` runs every one of them. A check that plays sound
reads the Web Audio graph in a muted headless Chromium; none plays through a speaker. A run is not
recorded on this page, so the page stays the same bytes for the same checklist.

## Summary

| Ask | Status |
| --- | --- |
| [Play your own Photos library without downloading it all](#own-library) | Proven by tests; a check remains that only the owner can make |
| [Clips play with sound, checked with four panels at once](#four-panels-sound) | Proven by tests; a check remains that only the owner can make |
| [Playback on Windows as well as Mac](#windows-and-mac) | Proven by tests; a check remains that only the owner can make |
| [Tag and screen the whole album with small proxies](#tag-and-screen-album) | Proven by tests; a check remains that only the owner can make |
| [N independently clocked loops in one field, no filler, no duplication](#independent-loops) | Proven by tests |
| [Full-bleed strips for 1 to 12 panels, zoom tied to the count](#full-bleed-strips) | Proven by tests; a check remains that only the owner can make |
| [Authored portrait and landscape pairs](#authored-layouts) | Proven by tests |
| [Turning the screen never resets a loop](#orientation-continuity) | Proven by tests |
| [A synchronized soundtrack or a spatial loop mix](#audio-modes) | Proven by tests |
| [A page where anyone drops their own loops and watches them play](#studio-page) | Proven by tests |
| [A first minute that shows what this is and gets a new person playing](#first-minute) | Proven by tests |
| [A launch section in the README, with captures made from the Studio itself](#launch-page) | Proven by tests |
| [Pick a folder of your own clips in the browser, nothing uploaded](#own-library-browser) | Proven by tests |
| [Compile a composition in the browser, without Python](#client-compiler) | Proven by tests |
| [Keyboard control and a help overlay](#keyboard) | Proven by tests |
| [Touch and small screens: compose on a phone or tablet](#touch) | Proven by tests; a check remains that only the owner can make |
| [Keyboard and screen-reader use, checked in the gate](#accessibility) | Proven by tests |
| [Continuous playback, boomerang loops and evolving sound](#continuous-playback) | Proven by tests; a check remains that only the owner can make |
| [Choose which clips play: gravity and play modes](#play-modes) | Proven by tests |
| [Speed on a large library: start-up and clip switching held to a budget](#play-speed) | Proven by tests |
| [Clocking: tempo relationships between loops](#clocking) | Proven by tests |
| [Save and reopen what was played](#session-playlists) | Proven by tests |
| [Save, name, reopen and share a composition by link](#compositions) | Proven by tests |
| [Composition files: a written format with versions, and old files that still open](#composition-format) | Proven by tests |
| [Tempo relationships between the Studio's loops: ratios, phases, drift and a cycle display](#studio-clocking) | Proven by tests |
| [Panels that listen to each other: ducking and equal-power crossfades](#panels-listen) | Proven by tests; a check remains that only the owner can make |
| [Ten named starting compositions that ship with the Studio](#starting-points) | Proven by tests |
| [Record a composition: export what plays as one video with sound](#export-video) | Proven by tests; a check remains that only the owner can make |
| [Viewer safety: flash limits and a calm mode](#viewer-safety) | Proven by tests |
| [End-to-end tests against the built Studio](#studio-end-to-end) | Proven by tests |
| [Live check: one command drives the deployed Studio from load to every play mode](#live-studio-check) | Proven by tests |
| [Install the Studio to a home screen and play offline, never a stale build](#offline-install) | Proven by tests; a check remains that only the owner can make |
| [A new person playing their own clips in ten minutes on Mac or Windows](#quick-start) | Proven by tests; a check remains that only the owner can make |
| [Light, colour-correct, browser-playable proxies](#proxies) | Proven by tests |
| [An installed command with a version, a prerequisite check and one-line errors](#cli-doctor) | Proven by tests |
| [Turn any folder of clips into a library the Studio can play](#manifest-builder) | Proven by tests |
| [Export Live Photos safely at album scale](#safe-export) | Proven by tests; a check remains that only the owner can make |
| [The public demo never carries GPS or EXIF](#no-gps-exif) | Proven by tests |
| [Performance mode: full screen, no chrome, keyboard and MIDI control](#performance-mode) | Proven by tests; a check remains that only the owner can make |
| [A native Mac app over the owner's Photos videos, with sound](#mac-app) | Proven by tests; a check remains that only the owner can make |

## The four asks named for launch

<a id="own-library"></a>

### Play your own Photos library without downloading it all

- **Asked in:** [#166](https://github.com/4444J99/tool-video-loop-compositor/issues/166), [#164](https://github.com/4444J99/tool-video-loop-compositor/issues/164), [#184](https://github.com/4444J99/tool-video-loop-compositor/issues/184)
- **Ask:** Play a person's own Photos library, fetching only the clips the panels show, not the whole album from iCloud.
- **Status:** Proven by tests; a check remains that only the owner can make
- **Guide:** [docs/authoring/OWN_LIBRARY.md](authoring/OWN_LIBRARY.md), [tools/mac-app/README.md](../tools/mac-app/README.md)
- **Proof:**
  - `tools/media/test_export_photos_album.py::VisibleSetTests`
  - `tools/media/test_build_public_demo.py::SelectionCountTests`
  - `src/simvltanea/browser/test_browser_library_fetch_order.py::FetchQueueTests`
  - `src/simvltanea/browser/test_browser_library_fetch_order.py::LibraryFetchOrderBrowserTests`
  - `src/simvltanea/browser/test_browser_library_prefetch.py`
  - `tools/media/test_reconcile_library.py::ReconcileTests`
  - `tests/test_macos_app.py::SwiftLibraryPassesPythonChecks`
- **Run it:**
  - `python3 -m tools.verification.verify_library_playback`
- **Only the owner:** On a Mac with the real library: open the Mac app, grant Photos access, import with a clip count of 4, and watch the four panels play. `export_photos_album --visible N` and the Mac app's import both drive Photos, which cannot run in CI. The Swift planning that bounds the import (`simv-tests`) also runs only on a Mac.

<a id="four-panels-sound"></a>

### Clips play with sound, checked with four panels at once

- **Asked in:** [#166](https://github.com/4444J99/tool-video-loop-compositor/issues/166), [#167](https://github.com/4444J99/tool-video-loop-compositor/issues/167), [#185](https://github.com/4444J99/tool-video-loop-compositor/issues/185), [#184](https://github.com/4444J99/tool-video-loop-compositor/issues/184)
- **Ask:** Every panel is heard and mixed sensibly (per-panel volume, loudness matching), and the check plays four panels at once.
- **Status:** Proven by tests; a check remains that only the owner can make
- **Guide:** [docs/authoring/OWN_LIBRARY.md](authoring/OWN_LIBRARY.md), [docs/architecture/AUDIO_ARCHITECTURE.md](architecture/AUDIO_ARCHITECTURE.md)
- **Proof:**
  - `tools/verification/test_verify_library_playback.py::LibraryPlaybackCheckTests::test_four_fixture_panels_play_and_each_is_heard`
  - `tools/verification/test_verify_library_playback.py::LibraryPlaybackCheckTests::test_silent_clips_fail_the_sound_check`
  - `tests/test_cross_platform_playback.py::CrossPlatformStudioPlaybackTests::test_four_panels_play_with_audio_from_every_panel`
  - `tests/test_cross_platform_playback.py::CrossPlatformStudioPlaybackTests::test_a_clip_without_audio_is_reported_silent`
  - `src/simvltanea/browser/test_browser_live_audio.py`
  - `src/simvltanea/browser/test_browser_studio_sound.py::LoudnessMatchTests`
  - `src/simvltanea/browser/test_browser_studio_sound.py::FourPanelSoundTests`
- **Run it:**
  - `python3 -m tools.verification.verify_library_playback`
- **Only the owner:** Listen. The checks read the Web Audio graph in a muted headless Chromium; nothing is played through a speaker. An audible review of four panels on real footage is the owner's.

<a id="windows-and-mac"></a>

### Playback on Windows as well as Mac

- **Asked in:** [#167](https://github.com/4444J99/tool-video-loop-compositor/issues/167), [#184](https://github.com/4444J99/tool-video-loop-compositor/issues/184)
- **Ask:** "This needs to work for both Windows and Mac."
- **Status:** Proven by tests; a check remains that only the owner can make
- **Guide:** [docs/authoring/WINDOWS_AND_MAC.md](authoring/WINDOWS_AND_MAC.md), [docs/authoring/WEBKIT_VERIFICATION.md](authoring/WEBKIT_VERIFICATION.md)
- **Proof:**
  - `tests/test_cross_platform_playback.py::CrossPlatformStudioPlaybackTests`
  - `tests/test_cross_platform_paths.py`
  - `tests/test_platform_portability.py`
  - `src/simvltanea/browser/test_webkit_verifier.py`
- **Only the owner:** Run `py -3 -m tools.verification.windows_check` once on a Windows PC and attach the receipt it writes to a comment on #167 (steps in the Windows guide; `--verify-receipt` checks it), or add the ready-made `windows-2025` job from the guide to `.github/workflows/ci.yml` (the automation token cannot write workflow files). Until then Windows is proven only by tests that run unchanged on every system and are exercised on Linux. Mac browser playback runs in the `macOS WebKit playback` workflow on every pull request.

<a id="tag-and-screen-album"></a>

### Tag and screen the whole album with small proxies

- **Asked in:** [#42](https://github.com/4444J99/tool-video-loop-compositor/issues/42), [#171](https://github.com/4444J99/tool-video-loop-compositor/issues/171), [#46](https://github.com/4444J99/tool-video-loop-compositor/issues/46), [#184](https://github.com/4444J99/tool-video-loop-compositor/issues/184)
- **Ask:** Tag the whole album, screen every clip for safety, and work from small copies rather than originals.
- **Status:** Proven by tests; a check remains that only the owner can make
- **Guide:** [docs/authoring/LIVE_PHOTOS_EDITION.md](authoring/LIVE_PHOTOS_EDITION.md), [docs/authoring/PUBLIC_DEMO.md](authoring/PUBLIC_DEMO.md), [docs/authoring/PROXY_CLIPS.md](authoring/PROXY_CLIPS.md)
- **Proof:**
  - `tools/media/test_tag_clips.py::RequestBuildingTests`
  - `tools/media/test_tag_clips.py::SubmitAndConsentTests`
  - `tools/media/test_tag_clips.py::UploadSafetyTests`
  - `tools/media/test_tag_clips.py::SafetyPrivacySplitTests`
  - `tools/media/test_tag_coverage.py::CoverageTests`
  - `tools/media/test_build_public_demo.py::ExclusionRuleTests`
  - `tools/media/test_screen_audio.py`
  - `src/independent_loop_compositor/test_proxy.py::ProxyCommandTests`
- **Run it:**
  - `python3 -m tools.media.tag_coverage --root /path/to/live-photos --counts-only`
- **Only the owner:** Resume the paused Live Photos export on the Mac that holds the library, then run `tag_clips run --confirm-upload` with the owner's API key (nothing is uploaded without that flag) and read `tag_coverage` until `untagged` is zero.

## The field and its layouts

<a id="independent-loops"></a>

### N independently clocked loops in one field, no filler, no duplication

- **Asked in:** [README](../README.md)
- **Ask:** Adding a panel adds a loop; a loop is never padded, duplicated or substituted.
- **Status:** Proven by tests
- **Guide:** [docs/architecture/CANON.md](architecture/CANON.md)
- **Proof:**
  - `src/simvltanea/authoring/test_authoring_contract.py`
  - `src/simvltanea/authoring/test_composition_model.py`
  - `src/simvltanea/authoring/test_layout_presets.py::SelectionTests`

<a id="full-bleed-strips"></a>

### Full-bleed strips for 1 to 12 panels, zoom tied to the count

- **Asked in:** [#48](https://github.com/4444J99/tool-video-loop-compositor/issues/48)
- **Ask:** Panels abut with no gutter or margin and fill any screen; zoom falls as panels are added.
- **Status:** Proven by tests; a check remains that only the owner can make
- **Guide:** [docs/authoring/LAYOUT_PRESETS.md](authoring/LAYOUT_PRESETS.md)
- **Proof:**
  - `src/simvltanea/authoring/test_layout_presets.py::SeamGeometryTests`
  - `src/simvltanea/authoring/test_layout_presets.py::ZoomTests`
  - `tools/verification/test_verify_layouts.py`
- **Only the owner:** Approve or change the strips and the zoom curve; they are engineering presets matched to the owner's sketch, not artist-approved designs.

<a id="authored-layouts"></a>

### Authored portrait and landscape pairs

- **Asked in:** [#3](https://github.com/4444J99/tool-video-loop-compositor/issues/3), [#104](https://github.com/4444J99/tool-video-loop-compositor/issues/104)
- **Ask:** Authored layouts for 2 to 7 loops (and mosaics for 8 to 12); counts outside a family are refused.
- **Status:** Proven by tests
- **Guide:** [docs/authoring/LAYOUT_PRESETS.md](authoring/LAYOUT_PRESETS.md)
- **Proof:**
  - `src/simvltanea/authoring/test_layout_presets.py::AuthoredRegressionTests`
  - `src/simvltanea/browser/test_browser_compiler.py::LoopCountTests`

<a id="orientation-continuity"></a>

### Turning the screen never resets a loop

- **Asked in:** [README](../README.md)
- **Ask:** Orientation changes are presentation only: no loop is reset, duplicated or substituted.
- **Status:** Proven by tests
- **Guide:** [docs/authoring/STUDIO_PLAYBACK.md](authoring/STUDIO_PLAYBACK.md)
- **Proof:**
  - `src/simvltanea/browser/test_browser_continuity.py::ContinuityTests`

<a id="audio-modes"></a>

### A synchronized soundtrack or a spatial loop mix

- **Asked in:** [#2](https://github.com/4444J99/tool-video-loop-compositor/issues/2)
- **Ask:** Two explicit audio modes in renders and in the browser; schema-1 states stay silent.
- **Status:** Proven by tests
- **Guide:** [docs/architecture/AUDIO_ARCHITECTURE.md](architecture/AUDIO_ARCHITECTURE.md)
- **Proof:**
  - `src/simvltanea/authoring/test_audio_model.py`
  - `src/simvltanea/rendering/test_audio_render.py::AudioRenderTests`
  - `src/simvltanea/browser/test_browser_audio.py::NativeAudioTests`

## The Studio

<a id="studio-page"></a>

### A page where anyone drops their own loops and watches them play

- **Asked in:** [#50](https://github.com/4444J99/tool-video-loop-compositor/issues/50)
- **Ask:** A static, client-only page: files never leave the device, phone clips work, play, pause, restart and orientation controls.
- **Status:** Proven by tests
- **Guide:** [docs/authoring/BROWSER_STUDIO.md](authoring/BROWSER_STUDIO.md)
- **Proof:**
  - `src/simvltanea/browser/test_browser_studio.py::StageStudioTests`
  - `src/simvltanea/browser/test_browser_studio.py::StudioBrowserTests`

<a id="first-minute"></a>

### A first minute that shows what this is and gets a new person playing

- **Asked in:** [#188](https://github.com/4444J99/tool-video-loop-compositor/issues/188)
- **Ask:** A first visit says what the Studio is in the README's own words, starts the field with sound in one action, and leads on to the visitor's own videos.
- **Status:** Proven by tests
- **Guide:** [docs/authoring/BROWSER_STUDIO.md](authoring/BROWSER_STUDIO.md)
- **Proof:**
  - `src/simvltanea/browser/test_browser_studio.py::StageStudioTests::test_welcome_line_is_the_readmes_own_description`
  - `src/simvltanea/browser/test_browser_studio.py::StudioBrowserTests::test_first_visit_says_what_this_is_and_gets_a_person_playing`
  - `src/simvltanea/browser/test_browser_studio.py::StudioBrowserTests::test_welcome_play_turns_sound_on_and_hands_focus_to_the_controls`
  - `src/simvltanea/browser/test_browser_studio.py::StudioBrowserTests::test_welcome_leads_to_the_visitors_own_videos`
  - `src/simvltanea/browser/test_browser_studio.py::StudioBrowserTests::test_welcome_fits_phones_beside_the_controls_and_survives_blocked_storage`

<a id="launch-page"></a>

### A launch section in the README, with captures made from the Studio itself

- **Asked in:** [#214](https://github.com/4444J99/tool-video-loop-compositor/issues/214)
- **Ask:** What this is in one plain paragraph, the live link, captures regenerated from the running Studio, the play modes, your own library and the quick start.
- **Status:** Proven by tests
- **Guide:** [README.md](../README.md)
- **Proof:**
  - `tools/publishing/test_launch_captures.py::CaptureDefinitionTests`
  - `tools/publishing/test_launch_captures.py::ReadmeLaunchSectionTests`
  - `tools/publishing/test_launch_captures.py::CaptureRegenerationTests`
- **Run it:**
  - `python3 -m tools.publishing.launch_captures`

<a id="own-library-browser"></a>

### Pick a folder of your own clips in the browser, nothing uploaded

- **Asked in:** [#193](https://github.com/4444J99/tool-video-loop-compositor/issues/193)
- **Ask:** Choose or drop a folder and compose with its clips in every play mode; the files are read locally and never leave the device.
- **Status:** Proven by tests
- **Guide:** [docs/authoring/BROWSER_STUDIO.md](authoring/BROWSER_STUDIO.md)
- **Proof:**
  - `src/simvltanea/browser/test_browser_studio_own_library.py::LocalManifestTests`
  - `src/simvltanea/browser/test_browser_studio_own_library.py::LocalLibraryBrowserTests`

<a id="client-compiler"></a>

### Compile a composition in the browser, without Python

- **Asked in:** [#40](https://github.com/4444J99/tool-video-loop-compositor/issues/40), [#61](https://github.com/4444J99/tool-video-loop-compositor/issues/61), [#140](https://github.com/4444J99/tool-video-loop-compositor/issues/140)
- **Ask:** The browser compiles what Python compiles, including play states and cue events.
- **Status:** Proven by tests
- **Guide:** [docs/authoring/BROWSER_COMPILER.md](authoring/BROWSER_COMPILER.md)
- **Proof:**
  - `src/simvltanea/browser/test_browser_compiler.py::CompilerParityTests`
  - `src/simvltanea/browser/test_browser_compiler.py::PlayStateCompilerTests`

<a id="keyboard"></a>

### Keyboard control and a help overlay

- **Asked in:** [#173](https://github.com/4444J99/tool-video-loop-compositor/issues/173)
- **Ask:** Every Studio control reachable by keyboard, with a help overlay and visible focus.
- **Status:** Proven by tests
- **Guide:** [docs/authoring/BROWSER_STUDIO.md](authoring/BROWSER_STUDIO.md)
- **Proof:**
  - `src/simvltanea/browser/test_browser_studio.py::StudioBrowserTests::test_keyboard_reaches_every_control_with_a_help_overlay`

<a id="touch"></a>

### Touch and small screens: compose on a phone or tablet

- **Asked in:** [#213](https://github.com/4444J99/tool-video-loop-compositor/issues/213)
- **Ask:** Panels reflow, every control reachable with a thumb and at least 44 px, gestures for swap, mute and mode, no hover-only affordances, orientation changes handled, and audio starting after the first touch.
- **Status:** Proven by tests; a check remains that only the owner can make
- **Guide:** [docs/authoring/BROWSER_STUDIO.md](authoring/BROWSER_STUDIO.md)
- **Proof:**
  - `src/simvltanea/browser/test_browser_studio_touch.py::GestureClassifierTests`
  - `src/simvltanea/browser/test_browser_studio_touch.py::TouchStagingTests`
  - `src/simvltanea/browser/test_browser_studio_touch.py::TouchStudioTests`
- **Only the owner:** Compose with a finger on a physical phone and tablet, Safari included. The checks emulate a touch screen in headless Chromium at three sizes; no real device or WebKit touch runs in CI.

<a id="accessibility"></a>

### Keyboard and screen-reader use, checked in the gate

- **Asked in:** [#220](https://github.com/4444J99/tool-video-loop-compositor/issues/220), [#286](https://github.com/4444J99/tool-video-loop-compositor/issues/286)
- **Ask:** Every Studio control has an accessible name and state, focus follows the layout and is visible, text keeps 4.5:1 contrast, live changes are announced politely and nothing traps focus, checked automatically in headless Chromium, on every surface the site serves: the dialogs, the cycle display, the trouble panel, the device check page and the 404 page. The Iterations catalog and every version's replay page (every public page outside the Studio, found by walking the built site) are audited the same way, in light and dark, with alt text, heading order, landmarks and reduced motion checked too, and each carries link-preview tags and a title card.
- **Status:** Proven by tests
- **Guide:** [docs/authoring/BROWSER_STUDIO.md](authoring/BROWSER_STUDIO.md)
- **Proof:**
  - `tools/verification/test_verify_studio_accessibility.py::StudioAuditTests`
  - `tools/verification/test_verify_studio_accessibility.py::AuditFindsFaultsTests`
  - `tools/verification/test_verify_studio_accessibility.py::AuditFindsStudioFaultsTests`
  - `tools/verification/test_verify_studio_accessibility.py::PublicPageStructureTests`
  - `tools/verification/test_verify_studio_accessibility.py::PublicSiteAuditTests`
  - `tools/verification/test_page_previews.py`
- **Run it:**
  - `python3 -m tools.verification.verify_studio_accessibility`

<a id="continuous-playback"></a>

### Continuous playback, boomerang loops and evolving sound

- **Asked in:** [#89](https://github.com/4444J99/tool-video-loop-compositor/issues/89), [#88](https://github.com/4444J99/tool-video-loop-compositor/issues/88), [#95](https://github.com/4444J99/tool-video-loop-compositor/issues/95), [#240](https://github.com/4444J99/tool-video-loop-compositor/issues/240)
- **Ask:** Changing one panel never disturbs its neighbours; loops play forward-reverse without turnaround freezes, your own clips too; panels compete for sound.
- **Status:** Proven by tests; a check remains that only the owner can make
- **Guide:** [docs/authoring/STUDIO_PLAYBACK.md](authoring/STUDIO_PLAYBACK.md), [docs/authoring/BROWSER_STUDIO.md](authoring/BROWSER_STUDIO.md), [docs/authoring/WEBKIT_VERIFICATION.md](authoring/WEBKIT_VERIFICATION.md)
- **Proof:**
  - `src/simvltanea/browser/test_browser_ecosystem.py::EcosystemTests`
  - `src/simvltanea/browser/test_browser_handoff.py`
  - `tools/media/test_build_boomerangs.py`
  - `src/simvltanea/browser/test_browser_boomerang.py`
- **Only the owner:** Open the device check page (`check.html`, linked from the help overlay) on a physical iPhone, tap once, turn the phone, then check the receipt with `python3 -m tools.verification.verify_device_receipt PATH --platform iPhone` and record it in the WebKit verification guide; #89 stays open for that device run only.

<a id="play-modes"></a>

### Choose which clips play: gravity and play modes

- **Asked in:** [#66](https://github.com/4444J99/tool-video-loop-compositor/issues/66), [#174](https://github.com/4444J99/tool-video-loop-compositor/issues/174), [#175](https://github.com/4444J99/tool-video-loop-compositor/issues/175), [#285](https://github.com/4444J99/tool-video-loop-compositor/issues/285)
- **Ask:** Stickiness between related clips, presets as data, the same seed giving the same bytes at every library edge, a worked example for every mode, and the modes in the browser Studio.
- **Status:** Proven by tests
- **Guide:** [docs/architecture/PLAY_MODES.md](architecture/PLAY_MODES.md), [docs/architecture/GRAVITY.md](architecture/GRAVITY.md), [docs/authoring/BROWSER_STUDIO.md](authoring/BROWSER_STUDIO.md)
- **Proof:**
  - `src/simvltanea/authoring/test_play_modes.py`
  - `src/simvltanea/authoring/test_gravity_scheduler.py`
  - `tools/media/test_play_state.py`
  - `src/simvltanea/authoring/test_play_mode_edges.py`
  - `tools/media/test_play_examples_doc.py`
  - `src/simvltanea/browser/test_browser_play.py`
  - `src/simvltanea/browser/test_browser_studio_play_modes.py`

<a id="play-speed"></a>

### Speed on a large library: start-up and clip switching held to a budget

- **Asked in:** [#180](https://github.com/4444J99/tool-video-loop-compositor/issues/180), [#243](https://github.com/4444J99/tool-video-loop-compositor/issues/243), [#290](https://github.com/4444J99/tool-video-loop-compositor/issues/290)
- **Ask:** Measure start-up and clip switching on a large library for every play mode and in the browser Studio, on a desktop and on an emulated phone, and fail when either goes over its budget.
- **Status:** Proven by tests
- **Guide:** [docs/architecture/PLAY_PERFORMANCE.md](architecture/PLAY_PERFORMANCE.md)
- **Proof:**
  - `tools/media/test_play_benchmark.py::PlayBudgetTests`
  - `tools/media/test_play_benchmark.py::ReportTests`
  - `tools/media/test_play_benchmark.py::SyntheticLibraryTests`
  - `src/simvltanea/authoring/test_play_switch_cost.py`
  - `tools/media/test_studio_benchmark.py::StudioBudgetTests`
  - `tools/media/test_studio_benchmark.py::BudgetArithmeticTests`
  - `tools/media/test_studio_benchmark.py::FixtureTests`
  - `tools/media/test_studio_benchmark.py::PhoneBudgetTests`
  - `tools/media/test_studio_benchmark.py::PhoneProfileTests`
- **Run it:**
  - `python3 -m tools.media.play_benchmark --check-budget`
  - `python3 -m tools.media.studio_benchmark --check-budget`
  - `python3 -m tools.media.studio_benchmark --profile phone --check-budget`

<a id="clocking"></a>

### Clocking: tempo relationships between loops

- **Asked in:** [#190](https://github.com/4444J99/tool-video-loop-compositor/issues/190)
- **Ask:** Ratios, phase and drift between loops as one composable control, synchronized or free, repeatable under a seed, with a display of where each loop is in its cycle.
- **Status:** Proven by tests
- **Guide:** [docs/architecture/PLAY_MODES.md](architecture/PLAY_MODES.md)
- **Proof:**
  - `src/simvltanea/authoring/test_play_clock.py`
  - `tools/media/test_clock_display.py`
  - `src/simvltanea/browser/test_browser_compiler.py::PlayStateCompilerTests`

<a id="session-playlists"></a>

### Save and reopen what was played

- **Asked in:** [#176](https://github.com/4444J99/tool-video-loop-compositor/issues/176)
- **Ask:** A plain playlist file of clip ids, mode, seed and settings; missing clips are skipped and named.
- **Status:** Proven by tests
- **Guide:** [docs/authoring/SESSION_PLAYLISTS.md](authoring/SESSION_PLAYLISTS.md)
- **Proof:**
  - `src/simvltanea/authoring/test_play_session.py`
  - `tools/media/test_play_session_cli.py`

<a id="compositions"></a>

### Save, name, reopen and share a composition by link

- **Asked in:** [#186](https://github.com/4444J99/tool-video-loop-compositor/issues/186), [#239](https://github.com/4444J99/tool-video-loop-compositor/issues/239), [#245](https://github.com/4444J99/tool-video-loop-compositor/issues/245), [#288](https://github.com/4444J99/tool-video-loop-compositor/issues/288)
- **Ask:** An arrangement can be saved under a name, reopened, and shared as a link, including one made from a person's own folder of clips or from videos dropped one by one, named by fingerprint only and reopened where the same clips are present. A composition file can be checked without the Studio, by a second reader held to the Studio's.
- **Status:** Proven by tests
- **Guide:** [docs/authoring/STUDIO_COMPOSITIONS.md](authoring/STUDIO_COMPOSITIONS.md), [docs/COMPOSITION_FORMAT.md](COMPOSITION_FORMAT.md)
- **Proof:**
  - `src/simvltanea/browser/test_browser_studio_compositions.py::CompositionRecordTests`
  - `src/simvltanea/browser/test_browser_studio_compositions.py::CompositionBrowserTests`
  - `src/simvltanea/browser/test_browser_studio_compositions.py::CompositionBrowserTests::test_dropped_videos_save_by_fingerprint_and_reopen_from_the_same_videos_in_any_order`
  - `src/simvltanea/browser/test_browser_composition_parity.py::ReaderParityTests`
  - `src/simvltanea/authoring/test_composition_file.py::DocumentedFieldTests`
  - `src/simvltanea/authoring/test_composition_file.py::StartingPointTests`
  - `tests/test_composition_check.py`
  - `src/simvltanea/browser/test_browser_composition_format.py::OwnClipsTests`
  - `src/simvltanea/browser/test_browser_studio_own_library.py::LocalLibraryBrowserTests::test_a_composition_of_own_clips_is_saved_named_and_reopened_by_fingerprint`
  - `src/simvltanea/browser/test_browser_studio_own_library.py::LocalLibraryBrowserTests::test_a_remembered_folder_reopens_a_composition_of_own_clips_by_itself`
- **Run it:**
  - `independent-loop-compositor composition check examples/starting-points/*.simvltanea.json`

<a id="composition-format"></a>

### Composition files: a written format with versions, and old files that still open

- **Asked in:** [#218](https://github.com/4444J99/tool-video-loop-compositor/issues/218)
- **Ask:** Every field of the composition file written down with its limits and a version number, validated on load, with every earlier shape migrated and still opening.
- **Status:** Proven by tests
- **Guide:** [docs/COMPOSITION_FORMAT.md](COMPOSITION_FORMAT.md), [docs/authoring/STUDIO_COMPOSITIONS.md](authoring/STUDIO_COMPOSITIONS.md)
- **Proof:**
  - `src/simvltanea/browser/test_browser_composition_format.py::WrittenFormatTests`
  - `src/simvltanea/browser/test_browser_composition_format.py::VersionTests`
  - `src/simvltanea/browser/test_browser_composition_format.py::EarlierShapeTests`

<a id="studio-clocking"></a>

### Tempo relationships between the Studio's loops: ratios, phases, drift and a cycle display

- **Asked in:** [#238](https://github.com/4444J99/tool-video-loop-compositor/issues/238), [#287](https://github.com/4444J99/tool-video-loop-compositor/issues/287)
- **Ask:** Each panel's rate as a ratio of a master clock, its phase and an optional drift, in sync or free mode, with a display of where each loop is in its cycle, saved with the composition and its link; phases and drift may be seeded from the composition's seed, as play_clock seeds them.
- **Status:** Proven by tests
- **Guide:** [docs/authoring/BROWSER_STUDIO.md](authoring/BROWSER_STUDIO.md), [docs/COMPOSITION_FORMAT.md](COMPOSITION_FORMAT.md), [docs/architecture/PLAY_MODES.md](architecture/PLAY_MODES.md)
- **Proof:**
  - `src/simvltanea/browser/test_browser_clocking.py::ParityTests`
  - `src/simvltanea/browser/test_browser_clocking.py::SeededParityTests`
  - `src/simvltanea/browser/test_browser_clocking.py::LinkTests`
  - `src/simvltanea/browser/test_browser_clocking.py::StudioClockingBrowserTests`
  - `src/simvltanea/browser/test_browser_composition_format.py::EarlierShapeTests`
  - `src/simvltanea/browser/test_browser_starting_points.py::StartingPointTableTests`

<a id="panels-listen"></a>

### Panels that listen to each other: ducking and equal-power crossfades

- **Asked in:** [#219](https://github.com/4444J99/tool-video-loop-compositor/issues/219)
- **Ask:** The loudness envelopes shape the mix: optional ducking so one panel yields when another peaks, equal-power crossfades at clip changes, and a per-composition interaction strength (off by default), deterministic and saved with the composition.
- **Status:** Proven by tests; a check remains that only the owner can make
- **Guide:** [docs/architecture/AUDIO_ARCHITECTURE.md](architecture/AUDIO_ARCHITECTURE.md), [docs/authoring/STUDIO_COMPOSITIONS.md](authoring/STUDIO_COMPOSITIONS.md)
- **Proof:**
  - `src/simvltanea/browser/test_browser_mix.py::DuckingTests`
  - `src/simvltanea/browser/test_browser_mix.py::CrossfadeTests`
  - `src/simvltanea/browser/test_browser_mix.py::ExportDuckingTests`
  - `src/simvltanea/browser/test_browser_mix.py::CompositionInteractionTests`
  - `src/simvltanea/browser/test_browser_mix.py::StudioDuckingBrowserTests`
- **Only the owner:** Listen, and choose the strength. The checks read gains on synthetic tones in a muted headless Chromium; how strongly real footage should interact is the owner's ear.

<a id="starting-points"></a>

### Ten named starting compositions that ship with the Studio

- **Asked in:** [#197](https://github.com/4444J99/tool-video-loop-compositor/issues/197)
- **Ask:** Ten compositions of the public library, each a different relationship between its loops, opened with one click or one link.
- **Status:** Proven by tests
- **Guide:** [docs/authoring/STARTING_POINTS.md](authoring/STARTING_POINTS.md)
- **Proof:**
  - `src/simvltanea/browser/test_browser_starting_points.py::StartingPointTableTests`
  - `src/simvltanea/browser/test_browser_starting_points.py::StartingPointsResolveTests`
  - `src/simvltanea/browser/test_browser_starting_points.py::StartingPointsBrowserTests`
  - `tools/verification/test_verify_starting_points.py`
- **Run it:**
  - `python3 -m tools.verification.verify_starting_points`

<a id="export-video"></a>

### Record a composition: export what plays as one video with sound

- **Asked in:** [#187](https://github.com/4444J99/tool-video-loop-compositor/issues/187)
- **Ask:** Export the composition that is playing as one video file with its mixed sound, repeatable for the same seed, with progress and cancel.
- **Status:** Proven by tests; a check remains that only the owner can make
- **Guide:** [docs/authoring/BROWSER_STUDIO.md](authoring/BROWSER_STUDIO.md)
- **Proof:**
  - `src/simvltanea/browser/test_browser_export.py::ExportHelperTests`
  - `src/simvltanea/browser/test_browser_export.py::ExportBrowserTests`
- **Only the owner:** Open an exported file and watch and listen to it. The tests decode the file and read its sound in a muted headless Chromium; nobody has yet heard one.

<a id="viewer-safety"></a>

### Viewer safety: flash limits and a calm mode

- **Asked in:** [#198](https://github.com/4444J99/tool-video-loop-compositor/issues/198), [#241](https://github.com/4444J99/tool-video-loop-compositor/issues/241), [#242](https://github.com/4444J99/tool-video-loop-compositor/issues/242), [#284](https://github.com/4444J99/tool-video-loop-compositor/issues/284)
- **Ask:** Flashes are measured and limited, with a calm, reduced-motion mode and a first-screen warning; an exported video holds the same limit as the screen.
- **Status:** Proven by tests
- **Guide:** [docs/authoring/VIEWER_SAFETY.md](authoring/VIEWER_SAFETY.md)
- **Proof:**
  - `src/simvltanea/browser/test_browser_safety.py::FlashMeterTests`
  - `src/simvltanea/browser/test_browser_safety.py::FlashLimiterTests`
  - `src/simvltanea/browser/test_browser_safety.py::RedFlashTests`
  - `src/simvltanea/browser/test_browser_safety.py::SafetyBrowserTests`
  - `src/simvltanea/browser/test_browser_safety_gpu.py::VideoSourceChoiceTests`
  - `src/simvltanea/browser/test_browser_safety_gpu.py::GpuSafetyBrowserTests`
  - `src/simvltanea/browser/test_browser_export_safety.py::ExportGuardTests`
  - `src/simvltanea/browser/test_browser_export_safety.py::ExportSafetyBrowserTests`

<a id="studio-end-to-end"></a>

### End-to-end tests against the built Studio

- **Asked in:** [#189](https://github.com/4444J99/tool-video-loop-compositor/issues/189)
- **Ask:** A headless browser walks the built Studio from first load to playing, in the gate.
- **Status:** Proven by tests
- **Guide:** [docs/authoring/BROWSER_STUDIO.md](authoring/BROWSER_STUDIO.md)
- **Proof:**
  - `tests/test_studio_e2e.py::StudioEndToEndTests`

<a id="live-studio-check"></a>

### Live check: one command drives the deployed Studio from load to every play mode

- **Asked in:** [#211](https://github.com/4444J99/tool-video-loop-compositor/issues/211)
- **Ask:** A command that drives the live public Studio in headless Chromium: loads, fetches the manifest, starts panels, confirms video frames advance and audio graphs are connected, switches each play mode, opens one preset composition by link, and reports any console error or failed request; exits non-zero on failure. The public library carries no captured_at, motion, luma or hue, so the modes ordered on those axes (chronological, reverse_chronological, oldest_meets_newest, newest_meets_oldest, round_clips, calm_to_intense, dark_to_light, rainbow) refuse there: the check accepts only that refusal, requires the Studio's random fallback to play, and reports those modes as refused, not as played.
- **Status:** Proven by tests
- **Guide:** [docs/authoring/BROWSER_STUDIO.md](authoring/BROWSER_STUDIO.md)
- **Proof:**
  - `tools/verification/test_verify_live_studio.py::LiveStudioCheckTests::test_live_studio_check_passes_against_staged_site`
  - `tools/verification/test_verify_live_studio.py::LiveStudioCheckTests::test_a_panel_that_stops_presenting_frames_fails_while_its_clock_moves`
  - `tools/verification/test_verify_live_studio.py::LiveStudioCheckTests::test_a_panel_graph_that_carries_no_signal_fails`
  - `tools/verification/test_verify_live_studio.py::LiveStudioCheckTests::test_live_studio_check_fails_on_a_site_that_is_not_a_studio`
- **Run it:**
  - `python3 -m tools.verification.verify_live_studio`

<a id="offline-install"></a>

### Install the Studio to a home screen and play offline, never a stale build

- **Asked in:** [#244](https://github.com/4444J99/tool-video-loop-compositor/issues/244)
- **Ask:** A web app manifest and an offline worker: the Studio opens and plays its built-in loops and any clips already played without a network, and a new deployment replaces the cache.
- **Status:** Proven by tests; a check remains that only the owner can make
- **Guide:** [docs/authoring/BROWSER_STUDIO.md](authoring/BROWSER_STUDIO.md), [docs/authoring/STUDIO_DEPLOYMENT.md](authoring/STUDIO_DEPLOYMENT.md)
- **Proof:**
  - `tests/test_studio_offline.py::StudioOfflineTests`
  - `src/simvltanea/browser/test_browser_offline.py::OfflineFilesTests`
  - `tools/verification/test_build_studio_site.py::BuildStudioSiteTests::test_worker_whose_cache_name_does_not_match_the_build_refuses_publication`
- **Only the owner:** Add the deployed Studio to an iPhone home screen, open it once online, then in flight mode; the tests drive Chromium, not Safari.

<a id="quick-start"></a>

### A new person playing their own clips in ten minutes on Mac or Windows

- **Asked in:** [#181](https://github.com/4444J99/tool-video-loop-compositor/issues/181)
- **Ask:** One guide takes a newcomer from nothing to their own clips playing, on either system.
- **Status:** Proven by tests; a check remains that only the owner can make
- **Guide:** [docs/authoring/QUICK_START.md](authoring/QUICK_START.md)
- **Proof:**
  - `tests/test_quick_start.py::QuickStartTests`
- **Only the owner:** Hand the quick start to someone new, on a Mac and on a Windows PC, and time it; the test runs every command in the guide but cannot time a person.

## Clips, privacy and the command line

<a id="proxies"></a>

### Light, colour-correct, browser-playable proxies

- **Asked in:** [#46](https://github.com/4444J99/tool-video-loop-compositor/issues/46), [#53](https://github.com/4444J99/tool-video-loop-compositor/issues/53)
- **Ask:** Small H.264 proxies with rotation baked in and the correct colour range; bad inputs refused one line at a time.
- **Status:** Proven by tests
- **Guide:** [docs/authoring/PROXY_CLIPS.md](authoring/PROXY_CLIPS.md)
- **Proof:**
  - `src/independent_loop_compositor/test_proxy.py::ProxyCommandTests`

<a id="cli-doctor"></a>

### An installed command with a version, a prerequisite check and one-line errors

- **Asked in:** [#44](https://github.com/4444J99/tool-video-loop-compositor/issues/44)
- **Ask:** `doctor` checks FFmpeg; errors are one line, not tracebacks.
- **Status:** Proven by tests
- **Guide:** [docs/authoring/WINDOWS_AND_MAC.md](authoring/WINDOWS_AND_MAC.md)
- **Proof:**
  - `tools/verification/test_cli_doctor.py::CommandLineTests`

<a id="manifest-builder"></a>

### Turn any folder of clips into a library the Studio can play

- **Asked in:** [#196](https://github.com/4444J99/tool-video-loop-compositor/issues/196)
- **Ask:** One command builds proxies, thumbnails and a manifest from a folder, rebuilds only what changed, and stages the library beside the Studio.
- **Status:** Proven by tests
- **Guide:** [docs/authoring/MANIFEST_BUILDER.md](authoring/MANIFEST_BUILDER.md)
- **Proof:**
  - `tools/media/test_build_library_manifest.py::BuildLibraryManifestTests`
- **Run it:**
  - `python3 -m tools.media.build_library_manifest /path/to/clips --out /path/to/library --dry-run`

<a id="safe-export"></a>

### Export Live Photos safely at album scale

- **Asked in:** [#42](https://github.com/4444J99/tool-video-loop-compositor/issues/42)
- **Ask:** Resumable, stoppable export that refuses a metered link and never writes into the Photos library or the repository.
- **Status:** Proven by tests; a check remains that only the owner can make
- **Guide:** [docs/authoring/LIVE_PHOTOS_EDITION.md](authoring/LIVE_PHOTOS_EDITION.md)
- **Proof:**
  - `tools/media/test_export_photos_album.py::ResumeAndRetryTests`
  - `tools/media/test_export_photos_album.py::StopTests`
  - `tools/media/test_export_photos_album.py::MeteredLinkTests`
  - `tools/media/test_export_photos_album.py::PrivateRootTests`
- **Only the owner:** Resume the export from its receipt on the Mac that holds the library; it is paused at 897 clips (#71).

<a id="no-gps-exif"></a>

### The public demo never carries GPS or EXIF

- **Asked in:** [#154](https://github.com/4444J99/tool-video-loop-compositor/issues/154)
- **Ask:** Every clip and still that can reach the public site is stripped and checked for location, capture time and device data.
- **Status:** Proven by tests
- **Guide:** [docs/authoring/PUBLIC_DEMO.md](authoring/PUBLIC_DEMO.md)
- **Proof:**
  - `tools/verification/test_media_metadata_stripping.py::MetadataStrippingTests`
  - `tools/verification/test_public_site.py::PublicMediaTagTests`
  - `tools/verification/test_verify_live_site.py::LiveSiteTests`
  - `src/independent_loop_compositor/test_proxy.py::ProxyCommandTests::test_proxy_strips_gps_and_private_stream_handler`

## The lab

<a id="performance-mode"></a>

### Performance mode: full screen, no chrome, keyboard and MIDI control

- **Asked in:** [#194](https://github.com/4444J99/tool-video-loop-compositor/issues/194)
- **Ask:** Play a composition full screen with no chrome, every action on the keyboard and on a MIDI controller, with a printable key map.
- **Status:** Proven by tests; a check remains that only the owner can make
- **Guide:** [docs/authoring/LAB.md](authoring/LAB.md)
- **Proof:**
  - `src/simvltanea/lab/test_lab_unit.py::LabUnitTests::test_node_unit_suite_passes`
  - `src/simvltanea/lab/test_lab_unit.py::KeymapTests`
- **Only the owner:** Play performance mode with a real MIDI controller. The tests drive the mapping with synthetic MIDI messages; no hardware controller has been tried.

## The Mac app

<a id="mac-app"></a>

### A native Mac app over the owner's Photos videos, with sound

- **Asked in:** [#101](https://github.com/4444J99/tool-video-loop-compositor/issues/101), [#164](https://github.com/4444J99/tool-video-loop-compositor/issues/164), [#165](https://github.com/4444J99/tool-video-loop-compositor/issues/165), [#161](https://github.com/4444J99/tool-video-loop-compositor/issues/161)
- **Ask:** Import from Photos with a picker (album, days, favourites, clip count), measure each clip's sound, tag clips and build boomerang variants, strip private metadata, and play the Studio over the result.
- **Status:** Proven by tests; a check remains that only the owner can make
- **Guide:** [tools/mac-app/README.md](../tools/mac-app/README.md)
- **Proof:**
  - `tests/test_macos_app.py::SwiftLimitsMatchThePythonStager`
  - `tests/test_macos_app.py::SwiftLibraryPassesPythonChecks`
  - `tests/test_macos_release.py::ReleaseScriptDryRun`
- **Run it:**
  - `cd tools/mac-app && swift run --build-system native simv-tests`
  - `SIMV_DEVELOPER_ID=... SIMV_NOTARY_PROFILE=... tools/mac-app/release_app.sh`
- **Only the owner:** Run `simv-tests` on a Mac, open the app window with real Photos access, and watch four decks play in its web view; then decide on Developer ID signing and notarisation.

## Owner's runbook

Every check that only the owner can make, in one list grouped by where it is done, so a few sittings
close them all. Each step names what to run or open, the receipt it leaves and the command that
checks it (or "no receipt" where the checklist names none), where the result is recorded and the
asks it closes. Print this section alone with `python3 -m tools.verification.launch_checklist --owner`.

### On the Mac with the real library

<a id="owner-mac-app"></a>

#### 1. Import four clips in the Mac app and watch them play

- **Run:** `cd tools/mac-app && swift run --build-system native simv-tests`
- **Do:** Open the Mac app, grant Photos access, import with a clip count of 4 and watch the four decks play in its web view. Then decide on Developer ID signing and notarisation; once decided, `SIMV_DEVELOPER_ID=... SIMV_NOTARY_PROFILE=... tools/mac-app/release_app.sh` builds the release.
- **Receipt:** no receipt
- **Recorded in:** [tools/mac-app/README.md](../tools/mac-app/README.md), [docs/authoring/OWN_LIBRARY.md](authoring/OWN_LIBRARY.md)
- **Closes:** [Play your own Photos library without downloading it all](#own-library), [A native Mac app over the owner's Photos videos, with sound](#mac-app)

<a id="owner-album"></a>

#### 2. Resume the album export, tag every clip and count what is left

- **Run:** `python3 -m tools.media.export_photos_album --root /path/to/live-photos`
- **Run:** `python3 -m tools.media.tag_clips run --root /path/to/live-photos --confirm-upload`
- **Do:** The export resumes from its receipts (it is paused at 897 clips). The tagger needs the owner's API key; nothing is uploaded without `--confirm-upload`.
- **Receipt:** the `tag_coverage` counts; the album is done when `untagged` is zero; check it with `python3 -m tools.media.tag_coverage --root /path/to/live-photos --counts-only`
- **Recorded in:** [#71](https://github.com/4444J99/tool-video-loop-compositor/issues/71), [docs/authoring/LIVE_PHOTOS_EDITION.md](authoring/LIVE_PHOTOS_EDITION.md)
- **Closes:** [Tag and screen the whole album with small proxies](#tag-and-screen-album), [Export Live Photos safely at album scale](#safe-export)

### On a Windows PC

<a id="owner-windows-check"></a>

#### 3. Run the Windows checks once and keep the receipt

- **Run:** `py -3 -m tools.verification.windows_check`
- **Do:** Follow the Windows guide on a Windows 10 or 11 PC; the command checks the prerequisites, runs the three checks and writes a receipt.
- **Receipt:** `var\proofs\windows-check\receipt.json`; check it with `py -3 -m tools.verification.windows_check --verify-receipt var\proofs\windows-check\receipt.json`
- **Recorded in:** [#167](https://github.com/4444J99/tool-video-loop-compositor/issues/167), [docs/authoring/WINDOWS_AND_MAC.md](authoring/WINDOWS_AND_MAC.md#run-the-checks-on-a-windows-pc-with-one-command)
- **Closes:** [Playback on Windows as well as Mac](#windows-and-mac)

<a id="owner-quick-start"></a>

#### 4. Time a newcomer through the quick start, on Windows and on a Mac

- **Do:** Hand the quick start to someone new, on a Windows PC and on a Mac, and time them from nothing to their own clips playing.
- **Receipt:** no receipt
- **Recorded in:** [#181](https://github.com/4444J99/tool-video-loop-compositor/issues/181), [docs/authoring/QUICK_START.md](authoring/QUICK_START.md)
- **Closes:** [A new person playing their own clips in ten minutes on Mac or Windows](#quick-start)

### On an iPhone and a tablet

<a id="owner-device-check"></a>

#### 5. Run the device check page on a physical iPhone

- **Do:** Open `check.html` on the deployed Studio in Safari (it is linked from the help overlay), tap once, turn the phone sideways and back, then copy the receipt into a file.
- **Receipt:** the device check receipt, saved as a file; check it with `python3 -m tools.verification.verify_device_receipt PATH --platform iPhone`
- **Recorded in:** [#89](https://github.com/4444J99/tool-video-loop-compositor/issues/89), [docs/authoring/WEBKIT_VERIFICATION.md](authoring/WEBKIT_VERIFICATION.md#recording-the-run)
- **Closes:** [Continuous playback, boomerang loops and evolving sound](#continuous-playback)

<a id="owner-touch"></a>

#### 6. Compose with a finger on a phone and a tablet

- **Do:** On a physical phone and a tablet, Safari included, compose in the Studio by touch: swap, mute and change mode with gestures, and turn the device.
- **Receipt:** no receipt
- **Recorded in:** [#213](https://github.com/4444J99/tool-video-loop-compositor/issues/213), [docs/authoring/BROWSER_STUDIO.md](authoring/BROWSER_STUDIO.md)
- **Closes:** [Touch and small screens: compose on a phone or tablet](#touch)

<a id="owner-offline"></a>

#### 7. Add the Studio to an iPhone home screen and play it offline

- **Do:** Add the deployed Studio to an iPhone home screen, open it once online, then again in flight mode.
- **Receipt:** no receipt
- **Recorded in:** [#244](https://github.com/4444J99/tool-video-loop-compositor/issues/244), [docs/authoring/STUDIO_DEPLOYMENT.md](authoring/STUDIO_DEPLOYMENT.md)
- **Closes:** [Install the Studio to a home screen and play offline, never a stale build](#offline-install)

### In GitHub settings

<a id="owner-windows-ci"></a>

#### 8. Add the Windows job to CI

- **Do:** Paste the ready-made `windows-2025` job from the Windows guide into `.github/workflows/ci.yml`; the automation token cannot write workflow files. The job then runs on every pull request.
- **Receipt:** no receipt
- **Recorded in:** [docs/authoring/WINDOWS_AND_MAC.md](authoring/WINDOWS_AND_MAC.md#windows-job)
- **Closes:** in place of step 3 ([Run the Windows checks once and keep the receipt](#owner-windows-check)), the same asks

### By listening or looking

<a id="owner-listen"></a>

#### 9. Listen to four panels of real footage and to one exported video

- **Do:** Play four panels of real footage with sound and listen for balance and clipping; set the panel interaction strength by ear; then export a composition and watch and listen to the file.
- **Receipt:** no receipt
- **Recorded in:** [#166](https://github.com/4444J99/tool-video-loop-compositor/issues/166), [#219](https://github.com/4444J99/tool-video-loop-compositor/issues/219), [#187](https://github.com/4444J99/tool-video-loop-compositor/issues/187)
- **Closes:** [Clips play with sound, checked with four panels at once](#four-panels-sound), [Panels that listen to each other: ducking and equal-power crossfades](#panels-listen), [Record a composition: export what plays as one video with sound](#export-video)

<a id="owner-design"></a>

#### 10. Approve or change the strips and the zoom curve

- **Do:** Look at the full-bleed strips for 1 to 12 panels and the zoom curve, and approve or change them; they are engineering presets matched to the owner's sketch.
- **Receipt:** no receipt
- **Recorded in:** [#48](https://github.com/4444J99/tool-video-loop-compositor/issues/48), [docs/authoring/LAYOUT_PRESETS.md](authoring/LAYOUT_PRESETS.md)
- **Closes:** [Full-bleed strips for 1 to 12 panels, zoom tied to the count](#full-bleed-strips)

<a id="owner-midi"></a>

#### 11. Play performance mode with a real MIDI controller

- **Do:** Open the lab's performance mode and play it from a hardware MIDI controller; the tests use synthetic messages.
- **Receipt:** no receipt
- **Recorded in:** [#194](https://github.com/4444J99/tool-video-loop-compositor/issues/194), [docs/authoring/LAB.md](authoring/LAB.md#performance-mode)
- **Closes:** [Performance mode: full screen, no chrome, keyboard and MIDI control](#performance-mode)

## What only the owner can do

| Item | What |
| --- | --- |
| Windows in CI | Paste the `windows-2025` job from [Windows and macOS](authoring/WINDOWS_AND_MAC.md#windows-job) into `.github/workflows/ci.yml`. The automation token cannot write workflow files. |
| Mac app on real Photos | Run `simv-tests`, open the app, grant Photos access, import four clips and watch them play with sound. No window has been observed with real Photos access. |
| Signing | Developer ID signing and notarisation of the Mac app need the owner's Apple account; then run `SIMV_DEVELOPER_ID=... SIMV_NOTARY_PROFILE=... tools/mac-app/release_app.sh` ([Mac app](../tools/mac-app/README.md#release-signing-and-notarisation)). |
| Physical iPhone | Run the device check page (`check.html`) on an iPhone and record its receipt in [WebKit verification](authoring/WEBKIT_VERIFICATION.md#physical-iphone-the-device-check-page); this is all that keeps #89 open. |
| The album | Resume the Live Photos export (paused at 897 clips), run the tagger with `--confirm-upload` and the owner's API key, and read `tag_coverage` until nothing is untagged. |
| Listening | An audible review of four panels of real footage, including clipping, and of one exported video. |
| MIDI controller | Play the lab's performance mode with a real MIDI controller; the tests use synthetic messages. |
| Design approval | Approve or change the strips, the zoom curve and the authored layouts; all are engineering presets, not artist-approved designs. |
| Announcement | Choose the go-live date for announcing the public Studio. Publishing or redeploying the site is the owner's step; no automated run here publishes. |
| Historical originals | The TripTicks source MOV is still missing; only the owner can supply it. |

## Asked and still being built

These asks have their own open issues; each records its proof when it closes.

- [#212](https://github.com/4444J99/tool-video-loop-compositor/issues/212): When things go wrong: missing clips, slow networks and unsupported video handled plainly
- [#226](https://github.com/4444J99/tool-video-loop-compositor/issues/226): Export: write MP4 (H.264 + AAC) so exported compositions open in QuickTime, Photos and on iPhone
- [#227](https://github.com/4444J99/tool-video-loop-compositor/issues/227): Public site: security and cache headers, a 404 page, robots.txt and link previews
- [#228](https://github.com/4444J99/tool-video-loop-compositor/issues/228): Docs: link every guide from the index and check every relative link and anchor
- [#229](https://github.com/4444J99/tool-video-loop-compositor/issues/229): Release record: CHANGELOG since 0.1.0 and one version across package, CLI, Studio and Mac app
- [#230](https://github.com/4444J99/tool-video-loop-compositor/issues/230): Windows: one command that runs the Windows checks on a PC and writes a verifiable receipt
- [#231](https://github.com/4444J99/tool-video-loop-compositor/issues/231): Device check page: a one-tap iPhone playback check that produces a receipt
