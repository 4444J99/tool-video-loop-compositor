# Changelog

All notable changes to the Independent Loop Compositor (`independent-loop-compositor`,
distribution `simvltanea`) are recorded here, in the form of
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/). Each entry is taken from
the title and description of the pull request it links.

The version is held in one place, `pyproject.toml`; `python3 -m tools.verification.verify_version`
checks that the command line, the Mac app and the Studio report the same version and that this
file has a section for it. How a release is cut is described in the README, under Verify.

## [Unreleased]

Everything below has merged since version 0.1.0. Documentation-only and record-keeping pull
requests are not listed: [#6](https://github.com/4444J99/tool-video-loop-compositor/pull/6),
[#7](https://github.com/4444J99/tool-video-loop-compositor/pull/7),
[#8](https://github.com/4444J99/tool-video-loop-compositor/pull/8),
[#9](https://github.com/4444J99/tool-video-loop-compositor/pull/9),
[#13](https://github.com/4444J99/tool-video-loop-compositor/pull/13),
[#14](https://github.com/4444J99/tool-video-loop-compositor/pull/14),
[#16](https://github.com/4444J99/tool-video-loop-compositor/pull/16),
[#49](https://github.com/4444J99/tool-video-loop-compositor/pull/49),
[#131](https://github.com/4444J99/tool-video-loop-compositor/pull/131),
[#148](https://github.com/4444J99/tool-video-loop-compositor/pull/148),
[#149](https://github.com/4444J99/tool-video-loop-compositor/pull/149),
[#152](https://github.com/4444J99/tool-video-loop-compositor/pull/152),
[#183](https://github.com/4444J99/tool-video-loop-compositor/pull/183),
[#191](https://github.com/4444J99/tool-video-loop-compositor/pull/191),
[#205](https://github.com/4444J99/tool-video-loop-compositor/pull/205),
[#253](https://github.com/4444J99/tool-video-loop-compositor/pull/253),
[#274](https://github.com/4444J99/tool-video-loop-compositor/pull/274),
[#275](https://github.com/4444J99/tool-video-loop-compositor/pull/275),
and [#276](https://github.com/4444J99/tool-video-loop-compositor/pull/276).

### Studio

- A tapped panel whose new clip is not ready in time tries that same clip up to two more times, and the Studio says "new clip" only once it is on screen
- A browser test times every Studio pane after a switch from Compose: a returning Studio redraws all panes within 0.2 s of Play, and a first entry draws them within 1.5 s (about 0.4 to 0.7 s measured, one panel at a time) ([#711](https://github.com/4444J99/tool-video-loop-compositor/issues/711))
- Process Pictures presents dated proof frames, replay stills, and launch captures with captions, Process links, and share anchors ([#652](https://github.com/4444J99/tool-video-loop-compositor/pull/652))
- The web Studio: a page where a visitor chooses 2 to 7 of their own video loops and watches them play at once on independent clocks, entirely in the browser ([#51](https://github.com/4444J99/tool-video-loop-compositor/pull/51))
- The Studio opens already playing built-in generative loops with sound, re-rolls on shuffle or a panel tap with a reproducible `?seed`, and replaces the text wall with a floating icon bar ([#75](https://github.com/4444J99/tool-video-loop-compositor/pull/75))
- A public demo library mode that fetches only the clips in the current roll, with seeded, palette-aware selection ([#79](https://github.com/4444J99/tool-video-loop-compositor/pull/79))
- Start-up no longer stalls waiting for decoded data, and compilation runs in a same-origin worker ([#86](https://github.com/4444J99/tool-video-loop-compositor/pull/86))
- Continuous playback, boomerang loops and evolving sound ([#88](https://github.com/4444J99/tool-video-loop-compositor/pull/88))
- Handoffs are bounded so a stalled clip cannot hold playback indefinitely; clips rise and recede through linked sound and image presence filters ([#90](https://github.com/4444J99/tool-video-loop-compositor/pull/90), [#91](https://github.com/4444J99/tool-video-loop-compositor/pull/91))
- Adjustable, synchronised clip audio and image filters: rise time, curve, waiting presence, effect strengths, bypass and reset ([#92](https://github.com/4444J99/tool-video-loop-compositor/pull/92))
- Clip changes publish only settled residents, so playback, shared links and generated sound stay consistent through edits, recording and recovery ([#95](https://github.com/4444J99/tool-video-loop-compositor/pull/95))
- Clip succession keeps moving on small libraries, and native loop wraps recover from a frozen first frame ([#96](https://github.com/4444J99/tool-video-loop-compositor/pull/96))
- One persistent Watch / Compose / Iterations application, with separate in-memory sessions per view ([#98](https://github.com/4444J99/tool-video-loop-compositor/pull/98))
- Iterations restores a chronological catalogue of playable engineered versions ([#99](https://github.com/4444J99/tool-video-loop-compositor/pull/99))
- Iterations can search and filter its complete catalog while preserving permanent version links ([#556](https://github.com/4444J99/tool-video-loop-compositor/pull/556))
- Version still descriptions match their visible panel geometry, and verification checks panel counts and requires its browser dependency ([#565](https://github.com/4444J99/tool-video-loop-compositor/pull/565))
- A script-free printable poster presents every playable iteration, its change and permanent link on one large sheet, with clean small-sheet pagination ([#622](https://github.com/4444J99/tool-video-loop-compositor/pull/622))
- Playback accepts media-clock progress while the page is starved of animation frames, measured over the most recent window ([#103](https://github.com/4444J99/tool-video-loop-compositor/pull/103), [#107](https://github.com/4444J99/tool-video-loop-compositor/pull/107))
- A versioned seeded roll: the Studio offers authored 8 to 12 panels, and existing share links keep their rolls ([#106](https://github.com/4444J99/tool-video-loop-compositor/pull/106))
- A deferred loop-mode handoff is re-attempted, bounded, and repaired across edits, relaunches and sibling replacement ([#117](https://github.com/4444J99/tool-video-loop-compositor/pull/117), [#136](https://github.com/4444J99/tool-video-loop-compositor/pull/136))
- Keyboard control for every control, with a help overlay that lists the keys ([#179](https://github.com/4444J99/tool-video-loop-compositor/pull/179))
- Save, name, reopen and share a composition by link or file ([#192](https://github.com/4444J99/tool-video-loop-compositor/pull/192))
- Viewer safety: flash measurement and limit, calm mode and a first-screen warning; the notice never covers a panel tap ([#200](https://github.com/4444J99/tool-video-loop-compositor/pull/200), [#217](https://github.com/4444J99/tool-video-loop-compositor/pull/217))
- The first minute: a welcome card over the playing library ([#201](https://github.com/4444J99/tool-video-loop-compositor/pull/201))
- Ten starting compositions of the public library ([#207](https://github.com/4444J99/tool-video-loop-compositor/pull/207))
- Composition files: a written format, a version-aware reader, and every earlier shape still opens; the reader carries the mix interaction setting ([#233](https://github.com/4444J99/tool-video-loop-compositor/pull/233), [#234](https://github.com/4444J99/tool-video-loop-compositor/pull/234))
- Accessibility: screen-reader names, focus order and contrast, with an automated check in headless Chromium ([#237](https://github.com/4444J99/tool-video-loop-compositor/pull/237))
- Touch and small screens: a wrapping thumb dock, 44 px targets, gestures and first-touch sound ([#235](https://github.com/4444J99/tool-video-loop-compositor/pull/235))
- When things go wrong the Studio says so plainly and recovers: a clip that will not load or decode is skipped, and a polite trouble panel explains ([#248](https://github.com/4444J99/tool-video-loop-compositor/pull/248), [#258](https://github.com/4444J99/tool-video-loop-compositor/pull/258))
- Clocking in the Studio: per-panel ratio, phase and drift, a cycle display, composition format 2 and a canon starting point ([#260](https://github.com/4444J99/tool-video-loop-compositor/pull/260))
- Review fixes to the viewer-safety guard, the trouble panel and its audit, play modes on a one-clip library, and compositions of dropped videos (separate drops, framing, a folder chosen before) ([#315](https://github.com/4444J99/tool-video-loop-compositor/pull/315), re-landed with conflict resolution in [#338](https://github.com/4444J99/tool-video-loop-compositor/pull/338))
- Installable, offline Studio builds that update without serving stale assets ([#272](https://github.com/4444J99/tool-video-loop-compositor/pull/272))
- The phone control bar stays on one row at every panel count and the first screen fits when it wraps ([#270](https://github.com/4444J99/tool-video-loop-compositor/pull/270))
- Accessibility coverage for the clocking and trouble dialogs, cycle display, device check and 404 page ([#293](https://github.com/4444J99/tool-video-loop-compositor/pull/293))
- Review and regression fixes keep welcome, mix, own-library navigation, dropped-video state, play modes and touch behaviour correct ([#291](https://github.com/4444J99/tool-video-loop-compositor/pull/291), [#299](https://github.com/4444J99/tool-video-loop-compositor/pull/299), [#301](https://github.com/4444J99/tool-video-loop-compositor/pull/301), [#310](https://github.com/4444J99/tool-video-loop-compositor/pull/310), [#312](https://github.com/4444J99/tool-video-loop-compositor/pull/312), [#313](https://github.com/4444J99/tool-video-loop-compositor/pull/313), [#320](https://github.com/4444J99/tool-video-loop-compositor/pull/320), [#327](https://github.com/4444J99/tool-video-loop-compositor/pull/327), [#333](https://github.com/4444J99/tool-video-loop-compositor/pull/333), [#356](https://github.com/4444J99/tool-video-loop-compositor/pull/356), [#357](https://github.com/4444J99/tool-video-loop-compositor/pull/357), [#358](https://github.com/4444J99/tool-video-loop-compositor/pull/358); #312 and #313 were re-landed with conflict resolution in [#336](https://github.com/4444J99/tool-video-loop-compositor/pull/336) and [#334](https://github.com/4444J99/tool-video-loop-compositor/pull/334))
- WebKit playback no longer starves when viewer-safety sampling is active; presented video frames are sampled with bounded reads, stalled playback is rescued, and cuts are softened before the first sample ([#280](https://github.com/4444J99/tool-video-loop-compositor/pull/280), [#292](https://github.com/4444J99/tool-video-loop-compositor/pull/292), [#359](https://github.com/4444J99/tool-video-loop-compositor/pull/359), [#383](https://github.com/4444J99/tool-video-loop-compositor/pull/383), [#425](https://github.com/4444J99/tool-video-loop-compositor/pull/425))
- A very short clip can take its panel in Safari again: after a loop seam, a handoff's frame count starts from the clip's current position instead of the position it had when promotion began ([#877](https://github.com/4444J99/tool-video-loop-compositor/pull/877))
- A plain-language About page explains the work, with a visible heading, accessible link target and review corrections ([#389](https://github.com/4444J99/tool-video-loop-compositor/pull/389), [#415](https://github.com/4444J99/tool-video-loop-compositor/pull/415), [#423](https://github.com/4444J99/tool-video-loop-compositor/pull/423))
- A revealed successor whose WebKit frame callbacks stall gets one visible `play()` reassertion inside the unchanged handoff deadline, and the held-source diagnostic names which transition identity check failed ([#868](https://github.com/4444J99/tool-video-loop-compositor/pull/868))
- The rendered page-weight check asks the response itself when the browser's own byte count is missing or not positive, and reports a request whose size nobody could read instead of counting it as nothing ([#868](https://github.com/4444J99/tool-video-loop-compositor/pull/868))

### Play modes

- Gravity selection and four-dial play modes for choosing which clips play, and the `play_state` command ([#67](https://github.com/4444J99/tool-video-loop-compositor/pull/67))
- Play states for 8 to 12 panels through a strips layout preset ([#72](https://github.com/4444J99/tool-video-loop-compositor/pull/72))
- The browser compiler reads play-mode states (reroll and swap events, multi-source banks) with the same plan as Python ([#77](https://github.com/4444J99/tool-video-loop-compositor/pull/77))
- Play states are validated in one pass instead of replaying every event per frame ([#80](https://github.com/4444J99/tool-video-loop-compositor/pull/80))
- The opt-in `cue` event (engine 1.2.0), compiled in Python and in the browser compiler and runtime ([#138](https://github.com/4444J99/tool-video-loop-compositor/pull/138), [#145](https://github.com/4444J99/tool-video-loop-compositor/pull/145))
- Save and reopen a play session as a playlist file ([#178](https://github.com/4444J99/tool-video-loop-compositor/pull/178))
- Seeded, repeatable selection in every mode; ordered modes accept an empty library or untagged clips ([#182](https://github.com/4444J99/tool-video-loop-compositor/pull/182))
- A play benchmark of start-up and clip switching on a large library, held to a budget ([#202](https://github.com/4444J99/tool-video-loop-compositor/pull/202), [#221](https://github.com/4444J99/tool-video-loop-compositor/pull/221))
- Clocking: tempo relationships between loops (ratios, phase, drift, sync or free) and a cycle display ([#210](https://github.com/4444J99/tool-video-loop-compositor/pull/210))
- Seeded phases and drift in the Studio's clocking, drawn from the composition's seed exactly as `play_clock` draws them (composition format 5) ([#296](https://github.com/4444J99/tool-video-loop-compositor/pull/296))
- Play modes in the browser: a port of the play engine held to Python byte for byte, and `?mode=` choosing the public library's clips in the Studio (composition format 4) ([#294](https://github.com/4444J99/tool-video-loop-compositor/pull/294))

### Sound

- Audio v1.1: a synchronised soundtrack and spatial loop mix, with historical parity ([#10](https://github.com/4444J99/tool-video-loop-compositor/pull/10))
- Authenticated shared-engine generations composed with spatial audio ([#30](https://github.com/4444J99/tool-video-loop-compositor/pull/30))
- Generated Studio audio is restored after recording ([#84](https://github.com/4444J99/tool-video-loop-compositor/pull/84))
- Per-panel volume, loudness matching from the manifest, a soft limiter on the mix, and a four-panel signal proof ([#195](https://github.com/4444J99/tool-video-loop-compositor/pull/195))
- Panels that listen to each other: optional ducking and equal-power crossfades at clip changes ([#223](https://github.com/4444J99/tool-video-loop-compositor/pull/223))

### Export

- The renderer draws strips with hidden bleed, a corner mask and jitter; legacy states render byte-identically ([#59](https://github.com/4444J99/tool-video-loop-compositor/pull/59))
- Rate-changed loops hold the floor source frame instead of running up to one frame ahead ([#70](https://github.com/4444J99/tool-video-loop-compositor/pull/70))
- The Studio exports the playing composition as one video with its mixed sound, at a chosen length and size, deterministic under a seed ([#206](https://github.com/4444J99/tool-video-loop-compositor/pull/206))
- Exported voices already sound at the seeded starting phase, and the export paints live bleed and rounded corners ([#216](https://github.com/4444J99/tool-video-loop-compositor/pull/216))
- Export writes MP4 (H.264 + AAC) where the browser can encode it, so it opens in QuickTime, Photos and on iPhone, and WebM otherwise ([#255](https://github.com/4444J99/tool-video-loop-compositor/pull/255))
- Exported videos hold the same flash limit as the screen ([#263](https://github.com/4444J99/tool-video-loop-compositor/pull/263))
- The export flash limiter measures the rounded bytes actually written, including saturated-red flashes ([#268](https://github.com/4444J99/tool-video-loop-compositor/pull/268), [#271](https://github.com/4444J99/tool-video-loop-compositor/pull/271))

### Own library

- Export and tag a Photos album's Live Photos safely at album scale ([#43](https://github.com/4444J99/tool-video-loop-compositor/pull/43))
- Live Photos clips are tagged with their displayed orientation ([#68](https://github.com/4444J99/tool-video-loop-compositor/pull/68))
- Play your own library without downloading it all (`--visible N`) ([#170](https://github.com/4444J99/tool-video-loop-compositor/pull/170))
- A tag coverage report that accounts for every album clip ([#172](https://github.com/4444J99/tool-video-loop-compositor/pull/172))
- Your own library in the browser: a chosen or dropped folder is read locally and never uploaded ([#203](https://github.com/4444J99/tool-video-loop-compositor/pull/203))
- A manifest builder turns any folder of clips into a Studio library ([#208](https://github.com/4444J99/tool-video-loop-compositor/pull/208))
- Boomerang loops for your own clips, built on the device ([#266](https://github.com/4444J99/tool-video-loop-compositor/pull/266))
- Compositions of your own clips save, name, reopen and share, each clip named only by the SHA-256 of its bytes; missing clips are counted and their panels left out (composition format 3) ([#267](https://github.com/4444J99/tool-video-loop-compositor/pull/267))
- Compositions of videos dropped one by one save, name and reopen by fingerprint; the same videos, under any names and in any order, bring them back ([#297](https://github.com/4444J99/tool-video-loop-compositor/pull/297))
- Review fixes to the manifest builder, own library and lab: a full FFmpeg fingerprint for the cache, thumbnail digest checks, a duplicate race, walk caps and fullscreen state ([#247](https://github.com/4444J99/tool-video-loop-compositor/pull/247))

### Privacy

- Staged previews carry no build-machine paths ([#39](https://github.com/4444J99/tool-video-loop-compositor/pull/39))
- The library gate refuses clips carrying location, capture-time or device metadata, including a 3GPP `loci` box ([#155](https://github.com/4444J99/tool-video-loop-compositor/pull/155), [#157](https://github.com/4444J99/tool-video-loop-compositor/pull/157))
- Source metadata is stripped from web proxies, visual sketches and lab boomerangs ([#156](https://github.com/4444J99/tool-video-loop-compositor/pull/156))
- `verify_public_site` refuses media carrying capture metadata ([#158](https://github.com/4444J99/tool-video-loop-compositor/pull/158))
- EXIF and GPS are stripped from lab stills, Photos stills and motion clips ([#160](https://github.com/4444J99/tool-video-loop-compositor/pull/160), [#163](https://github.com/4444J99/tool-video-loop-compositor/pull/163))
- GPS, creation and device metadata are stripped from Mac app clips ([#161](https://github.com/4444J99/tool-video-loop-compositor/pull/161))
- The proxy command strips and verifies private metadata in video proxies ([#162](https://github.com/4444J99/tool-video-loop-compositor/pull/162))
- A mirror of the live demo that refuses capture metadata in what Pages serves ([#177](https://github.com/4444J99/tool-video-loop-compositor/pull/177))
- A privacy gate scans tracked publishing sources and the generated site for personal data ([#376](https://github.com/4444J99/tool-video-loop-compositor/pull/376))

### Mac app

- A native Mac app: the Studio over the user's Photos videos, with per-clip sound ([#101](https://github.com/4444J99/tool-video-loop-compositor/pull/101))
- An import picker for album, date range and clip count ([#164](https://github.com/4444J99/tool-video-loop-compositor/pull/164))
- Per-clip tags and boomerang variants in native import ([#165](https://github.com/4444J99/tool-video-loop-compositor/pull/165))
- A release build ready for Developer ID signing and notarisation, its version stamped from `pyproject.toml` ([#250](https://github.com/4444J99/tool-video-loop-compositor/pull/250))

### Layouts and rendering

- The authored seven-loop portrait and landscape pair is promoted into the supported family ([#15](https://github.com/4444J99/tool-video-loop-compositor/pull/15))
- The browser preview consumes the digest-pinned shared engine, and preview replacement and rendered poses are bound to verified generations ([#28](https://github.com/4444J99/tool-video-loop-compositor/pull/28), [#29](https://github.com/4444J99/tool-video-loop-compositor/pull/29))
- A recoverable browser runtime lifecycle, safe Photos staging and bounded preview labelling ([#34](https://github.com/4444J99/tool-video-loop-compositor/pull/34))
- Custody parity, amalgamated composition manifests and a SHA-256 release seal ([#35](https://github.com/4444J99/tool-video-loop-compositor/pull/35), [#36](https://github.com/4444J99/tool-video-loop-compositor/pull/36), [#37](https://github.com/4444J99/tool-video-loop-compositor/pull/37))
- A client-side composition compiler and authored-layout bundle ([#41](https://github.com/4444J99/tool-video-loop-compositor/pull/41))
- The full-bleed strips layout family, zoom tied to panel count, 1 to 12 panels ([#52](https://github.com/4444J99/tool-video-loop-compositor/pull/52))
- Layout validation refuses oversized count keys and wrong cell counts first ([#56](https://github.com/4444J99/tool-video-loop-compositor/pull/56))
- The browser draws strips full-bleed: overlap bleed, crop-then-cover slice, corners and jitter, with exact adjacency ([#57](https://github.com/4444J99/tool-video-loop-compositor/pull/57), [#64](https://github.com/4444J99/tool-video-loop-compositor/pull/64))
- The browser compiles 1 to 12 loops and the global slice, with layout bundle v2 and strips in the Studio ([#58](https://github.com/4444J99/tool-video-loop-compositor/pull/58))
- Authored mosaics for 8 to 12 loops, and the JavaScript refusal names the authored range 2..12 ([#104](https://github.com/4444J99/tool-video-loop-compositor/pull/104), [#110](https://github.com/4444J99/tool-video-loop-compositor/pull/110))

### Lab and Composition Workspace

- The playable lab is brought into the repository ([#81](https://github.com/4444J99/tool-video-loop-compositor/pull/81))
- A panel editing workspace for independent audiovisual clips, integrated with reliable media restoration ([#93](https://github.com/4444J99/tool-video-loop-compositor/pull/93), [#94](https://github.com/4444J99/tool-video-loop-compositor/pull/94))
- Composition Workspace becomes a peer of the Studio, with its own `workspace.html` route ([#97](https://github.com/4444J99/tool-video-loop-compositor/pull/97))
- A lab performance mode with keyboard and MIDI control, and a printable key map ([#209](https://github.com/4444J99/tool-video-loop-compositor/pull/209))

### Command line and media tools

- `tools.media.reconcile_library` reconciles a private export root directly: `--export-manifest` and `--export-failures` read `export-manifest.jsonl` and `export-failures.jsonl`, and the report counts exported, failed, tagged, untagged and unattempted album items and lists their ids only (#808).
- Flash traces beside the library: each clip is traced at its own cadence (source rate rounded up, bounded to 30-120 fps, area-averaged to the flash meter's 72 px long side) as an SVFT file keyed by clip SHA-256 in flash-traces.json, so the Studio can measure flashing without reading playing WebKit video back; VFR clips are traced at a constant rate with a notice, undecodable clips are skipped, and `required`/`auto`/`off` modes are set with --flash-traces/--ffmpeg ([#677](https://github.com/4444J99/tool-video-loop-compositor/pull/677))
- `python3 -m tools.publishing.release_handoff` writes a deterministic Markdown handoff sheet under `var/` from a GO preflight receipt and the matching changelog section, and refuses a mismatched version, commit or missing release section ([#480](https://github.com/4444J99/tool-video-loop-compositor/pull/480))
- `python3 -m tools.publishing.release_candidate` builds the wheel, sdist and public-site zip, runs the existing release gates and writes one atomic candidate directory with a manifest of SHA-256, size, version and source commit; `tools.verification.release_candidate` re-checks it ([#488](https://github.com/4444J99/tool-video-loop-compositor/pull/488))
- The `independent_loop_compositor` package and `independent-loop-compositor preview|render` command, compatible with the existing APIs ([#32](https://github.com/4444J99/tool-video-loop-compositor/pull/32))
- `doctor`, `--version` and friendly one-line errors ([#45](https://github.com/4444J99/tool-video-loop-compositor/pull/45))
- `composition check`: a Python reader for composition files, held to parity with the Studio's ([#265](https://github.com/4444J99/tool-video-loop-compositor/pull/265))
- `proxy`: light, colour-correct proxies of phone clips, running on FFmpeg 6.1 ([#47](https://github.com/4444J99/tool-video-loop-compositor/pull/47), [#54](https://github.com/4444J99/tool-video-loop-compositor/pull/54))
- The Python tools run on Windows as well as macOS, with UTF-8 text I/O throughout ([#73](https://github.com/4444J99/tool-video-loop-compositor/pull/73), [#78](https://github.com/4444J99/tool-video-loop-compositor/pull/78))
- The audio screen, lab dataset builder and speech-model fetcher move into the repository ([#74](https://github.com/4444J99/tool-video-loop-compositor/pull/74))
- The staged Studio deploys with the existing clip library ([#87](https://github.com/4444J99/tool-video-loop-compositor/pull/87))
- The public site gets security headers, a 404 page, `robots.txt` and link previews ([#262](https://github.com/4444J99/tool-video-loop-compositor/pull/262))
- A complete versions index and a curated process timeline are published from repository records ([#377](https://github.com/4444J99/tool-video-loop-compositor/pull/377), [#378](https://github.com/4444J99/tool-video-loop-compositor/pull/378))
- Atom feeds and a sitemap cover versions and process entries ([#381](https://github.com/4444J99/tool-video-loop-compositor/pull/381))
- Every public page has link-preview metadata and a generated title card and is included in the accessibility audit ([#398](https://github.com/4444J99/tool-video-loop-compositor/pull/398))
- Site builds are reproducible and publish a SHA-256 manifest of their commit, paths, sizes and contents ([#395](https://github.com/4444J99/tool-video-loop-compositor/pull/395))
- The live-site check verifies the deployed pages, assets, headers and feeds; a separate browser check exercises the deployed Studio end to end ([#335](https://github.com/4444J99/tool-video-loop-compositor/pull/335), [#384](https://github.com/4444J99/tool-video-loop-compositor/pull/384))
- Process-page publishing, the public-record allowlist and frame probing were repaired after the timeline landed ([#402](https://github.com/4444J99/tool-video-loop-compositor/pull/402))
- The post kit refuses footage not on a checked-in clip allowlist: `config/post-kit-allowlist.json` pairs each pinned public-library clip id with what it shows, `post_kit_allowlist.py` raises on any unlisted identifier, and `layout_clips --library` / `version_clips --library` select only allowlisted clips ([#713](https://github.com/4444J99/tool-video-loop-compositor/pull/713))
- The repeat-sound post-kit check also measures the undifferenced low band below 500 Hz: a recurring low swell that correlates with itself at a fixed lag now fails even when the first-differenced accent stays below the limit ([#778](https://github.com/4444J99/tool-video-loop-compositor/pull/778))
- `python3 -m tools.publishing.before_after OLD NEW --output OUT` writes a side-by-side clip: the old post on the left, the new post on the right, the new file's audio, even dimensions, faststart, at most two ffmpeg threads; inputs whose frame counts differ are refused ([#829](https://github.com/4444J99/tool-video-loop-compositor/pull/829))
- The season gate's picture wrap also fails when the restart step is over `max(3, 1.5 × p95)` of the panel's ordinary steps (p95 is their 95th percentile), so a shaky median can no longer hide a snap. A panel whose p95 is over `max(3, 2 × median)` gets a note about uneven movement that never fails the post ([#853](https://github.com/4444J99/tool-video-loop-compositor/pull/853))

### Tooling

- The macOS seek-cohort retry stays closed for the recorded 3929 ms prelude gap from run 48023943400 ([#682](https://github.com/4444J99/tool-video-loop-compositor/pull/682))
- Bound the macOS WebKit seek-cohort retry to its setup-observation flake while retaining both attempts and every existing gate (issue #655; [#662](https://github.com/4444J99/tool-video-loop-compositor/pull/662))

- A bounded command compares two verified release candidates and explains the first differences in their archives, metadata and SBOM ([#516](https://github.com/4444J99/tool-video-loop-compositor/pull/516))
- The release candidate's wheel check refuses RECORD digests weaker than sha256 and rows without a size ([#515](https://github.com/4444J99/tool-video-loop-compositor/pull/515))
- The release candidate carries a deterministic CycloneDX software bill of materials as a fourth deliverable, verified offline against its own wheel, site and sdist ([#505](https://github.com/4444J99/tool-video-loop-compositor/pull/505))
- Release candidates carry deterministic offline verification instructions and a standard-library-only verifier that checks their manifest, exact file set, sizes and hashes without executing deliverables ([#497](https://github.com/4444J99/tool-video-loop-compositor/pull/497))
- One go-live preflight command runs every launch gate, reports `GO` or `NO-GO`, and writes a privacy-safe receipt ([#450](https://github.com/4444J99/tool-video-loop-compositor/pull/450)). Its feeds gate checks the Studio build (`verify_studio_feeds`); `--only` runs never write a go-live verdict; failing gates keep their output in `var/proofs/preflight/logs`. The gates run from an uninstalled checkout, stale failure logs are discarded, and a real built-site fixture covers feed verification ([#458](https://github.com/4444J99/tool-video-loop-compositor/pull/458))

- The retained portrait study's archive provenance is corrected ([#11](https://github.com/4444J99/tool-video-loop-compositor/pull/11))
- Repository naming, structure and Markdown governance are enforced, and file names inside `src/` are checked ([#17](https://github.com/4444J99/tool-video-loop-compositor/pull/17), [#69](https://github.com/4444J99/tool-video-loop-compositor/pull/69))
- Scoped repository profiles derived from registered facts ([#19](https://github.com/4444J99/tool-video-loop-compositor/pull/19))
- Feature imports go through package interfaces, and test discovery needs no path changes ([#20](https://github.com/4444J99/tool-video-loop-compositor/pull/20))
- The built wheel is verified in an isolated synthetic consumer ([#22](https://github.com/4444J99/tool-video-loop-compositor/pull/22))
- Current status and plan indexes derived from authoritative observations ([#24](https://github.com/4444J99/tool-video-loop-compositor/pull/24))
- Exact media atoms are preserved and retained archive provenance is measured ([#26](https://github.com/4444J99/tool-video-loop-compositor/pull/26))
- CI runner images pinned to `ubuntu-24.04`; the strips preset is checked; superseded pull-request runs are cancelled ([#31](https://github.com/4444J99/tool-video-loop-compositor/pull/31), [#76](https://github.com/4444J99/tool-video-loop-compositor/pull/76), [#78](https://github.com/4444J99/tool-video-loop-compositor/pull/78))
- Pillow 13.0.0 for verification ([#33](https://github.com/4444J99/tool-video-loop-compositor/pull/33))
- Browser and export are shown to use the same source rows per strip ([#63](https://github.com/4444J99/tool-video-loop-compositor/pull/63))
- Native loop seams are proved from frame callbacks, not tick cadence ([#100](https://github.com/4444J99/tool-video-loop-compositor/pull/100))
- The macOS WebKit playback gate: seek-cohort, held-source, stall, rescue and cancelled-read rules judged on evidence ([#108](https://github.com/4444J99/tool-video-loop-compositor/pull/108), [#109](https://github.com/4444J99/tool-video-loop-compositor/pull/109), [#125](https://github.com/4444J99/tool-video-loop-compositor/pull/125), [#133](https://github.com/4444J99/tool-video-loop-compositor/pull/133), [#134](https://github.com/4444J99/tool-video-loop-compositor/pull/134), [#135](https://github.com/4444J99/tool-video-loop-compositor/pull/135), [#137](https://github.com/4444J99/tool-video-loop-compositor/pull/137), [#141](https://github.com/4444J99/tool-video-loop-compositor/pull/141), [#142](https://github.com/4444J99/tool-video-loop-compositor/pull/142), [#143](https://github.com/4444J99/tool-video-loop-compositor/pull/143), [#146](https://github.com/4444J99/tool-video-loop-compositor/pull/146))
- The wrap diagnostic opens the Studio page, and the fixed seek cohort is exempt from natural succession ([#151](https://github.com/4444J99/tool-video-loop-compositor/pull/151), [#153](https://github.com/4444J99/tool-video-loop-compositor/pull/153))
- Two flaky browser tests hardened ([#112](https://github.com/4444J99/tool-video-loop-compositor/pull/112))
- Test children killed by an outside SIGTERM are retried, every test child goes through the retry helper, and a lint refuses new bare children ([#114](https://github.com/4444J99/tool-video-loop-compositor/pull/114), [#116](https://github.com/4444J99/tool-video-loop-compositor/pull/116), [#118](https://github.com/4444J99/tool-video-loop-compositor/pull/118), [#119](https://github.com/4444J99/tool-video-loop-compositor/pull/119), [#169](https://github.com/4444J99/tool-video-loop-compositor/pull/169))
- Browser tests are permanently silent: a silent launch helper, init script and fail-closed lint; closed shadow roots are refused at pre-flight ([#121](https://github.com/4444J99/tool-video-loop-compositor/pull/121), [#123](https://github.com/4444J99/tool-video-loop-compositor/pull/123), [#147](https://github.com/4444J99/tool-video-loop-compositor/pull/147), [#150](https://github.com/4444J99/tool-video-loop-compositor/pull/150))
- Studio playback and Windows path handling are proved on every system ([#168](https://github.com/4444J99/tool-video-loop-compositor/pull/168))
- An end-to-end Studio journey in headless Chromium, in the gate with a time budget ([#199](https://github.com/4444J99/tool-video-loop-compositor/pull/199))
- A launch checklist of every owner ask, its proof, and what only the owner can do ([#204](https://github.com/4444J99/tool-video-loop-compositor/pull/204))
- README launch captures made by a script from the running Studio over a generated library ([#249](https://github.com/4444J99/tool-video-loop-compositor/pull/249))
- Every guide is linked from the docs index, and relative links and anchors are checked in the gate ([#254](https://github.com/4444J99/tool-video-loop-compositor/pull/254))
- The launch checklist records proofs for asks merged since #204 and lists only open work in flight ([#251](https://github.com/4444J99/tool-video-loop-compositor/pull/251))
- One command runs the Windows checks and writes a verifiable receipt ([#256](https://github.com/4444J99/tool-video-loop-compositor/pull/256))
- The release record and single-source version check establish the changelog, CLI, Studio and Mac app version contract ([#264](https://github.com/4444J99/tool-video-loop-compositor/pull/264))
- A one-tap physical-iPhone playback check produces a receipt that can be verified in the repository ([#261](https://github.com/4444J99/tool-video-loop-compositor/pull/261))
- Browser Studio benchmarks cover large libraries and emulated phones, count failed replacements, wait for the complete first frame, pace long fetches, and enforce budgets ([#269](https://github.com/4444J99/tool-video-loop-compositor/pull/269), [#273](https://github.com/4444J99/tool-video-loop-compositor/pull/273), [#300](https://github.com/4444J99/tool-video-loop-compositor/pull/300), [#304](https://github.com/4444J99/tool-video-loop-compositor/pull/304), [#309](https://github.com/4444J99/tool-video-loop-compositor/pull/309), [#314](https://github.com/4444J99/tool-video-loop-compositor/pull/314), [#339](https://github.com/4444J99/tool-video-loop-compositor/pull/339), re-landed with conflict resolution in [#324](https://github.com/4444J99/tool-video-loop-compositor/pull/324))
- The owner's launch runbook groups every check by where it runs and verifies its command surface ([#298](https://github.com/4444J99/tool-video-loop-compositor/pull/298))
- The changelog is checked against squash and merge commits in first-parent history; each pull request records itself ([#430](https://github.com/4444J99/tool-video-loop-compositor/pull/430), [#439](https://github.com/4444J99/tool-video-loop-compositor/pull/439))
- Test and offline-worker child processes consistently use the retry helper, including launch-checklist and Node children ([#302](https://github.com/4444J99/tool-video-loop-compositor/pull/302), [#363](https://github.com/4444J99/tool-video-loop-compositor/pull/363))
- Archive integrity verification checks the recorded archive bytes and identifiers ([#386](https://github.com/4444J99/tool-video-loop-compositor/pull/386))
- The post kit reports each pane's loop-restart step and largest ordinary step in absolute luma levels, with their ratio, at half scale and at 432 px wide (`python3 -m tools.publishing.restart_step_scales`) ([#787](https://github.com/4444J99/tool-video-loop-compositor/pull/787))
- The post kit labels clip sound with Apple's SoundAnalysis classifier and fails on speech or music above stated limits, skipping cleanly off macOS (`python3 -m tools.publishing.sound_classify`) ([#801](https://github.com/4444J99/tool-video-loop-compositor/pull/801))
- The post kit writes one self-contained index page over a folder of dated process entries, newest first (`python3 -m tools.publishing.process_index`) ([#802](https://github.com/4444J99/tool-video-loop-compositor/pull/802))
- The post kit can mix the sound of the library clips on a preserved workspace's panels into its recorded clip (`version_clips --workspace-sound`); workspaces whose clips have no audio stay silent.
- `python3 -m tools.publishing.season_diff` gains ``--json`` (one structured object with the old and new manifest digests, the changed/added/removed/unchanged lists and counts) and ``--only-posts`` (report filtered to rendered post videos, while every manifest entry is still verified) ([#813](https://github.com/4444J99/tool-video-loop-compositor/issues/813))

## 0.1.0

The version recorded in `pyproject.toml` before the changes above. It was not tagged.

[Unreleased]: https://github.com/4444J99/tool-video-loop-compositor/commits/main
