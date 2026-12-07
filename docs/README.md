# SIMVLTANEA documentation

- [About SIMVLTANEA](ABOUT.md): the plain-language public introduction, Studio captures, privacy statement and guide links
- [Process and proof](PROCESS.md): how the public account separates test-proven behaviour from owner-only review
- [Command-line troubleshooting](authoring/TROUBLESHOOTING.md): every doctor and media-tool diagnostic, with exact macOS and Windows fixes
- [Quick start](authoring/QUICK_START.md): your own clips playing in the Studio in ten minutes on a Mac or Windows PC, then play modes and saved sessions
- [Process](PROCESS.md): a curated chronology of the lineage, decisions, handoffs, evidence, Studio, library demo, and launch
- [Launch readiness](LAUNCH.md): every thing the owner asked for, its proof, and what only the owner can do
- [Architecture and audio](architecture/AUDIO_ARCHITECTURE.md), [canon](architecture/CANON.md), and [slice field](architecture/SEAMED_SLICE_FIELD.md)
- [Play modes](architecture/PLAY_MODES.md): how the loops play, as a saved configuration with four independent dials (order, path, relation and timing)
- [Gravity](architecture/GRAVITY.md): related clips tend to appear together, with odds weighted by how related each incoming clip is to what is on screen
- [Play performance](architecture/PLAY_PERFORMANCE.md): start-up and clip switching on a large library, how they are measured, and the budget that keeps them fast
- [Edition authoring](authoring/EDITION_AUTHORING.md), [configuration](authoring/CONFIG.md), and the [browser compiler](authoring/BROWSER_COMPILER.md)
- [Live Photos edition](authoring/LIVE_PHOTOS_EDITION.md): the `simvl-live` edition, sourced from the Live Photo motion assets of one Photos album
- [TMB composition](authoring/TMB_COMPOSITION.md): a local engineering edition from two eight-second four-view atlases on independent clocks
- [Proxy clips](authoring/PROXY_CLIPS.md): small, browser-playable copies of phone clips
- [Manifest builder](authoring/MANIFEST_BUILDER.md): turn any folder of clips into a library the Studio can play, incrementally, with stable content ids
- [Your own library](authoring/OWN_LIBRARY.md): request only the visible clips, fetch them as panels need them, reconcile proxies against the album, and check four panels play with sound
- [Session playlists](authoring/SESSION_PLAYLISTS.md): save what a play run showed as a plain file and reopen it on a library, skipping and naming missing clips
- [Layout presets](authoring/LAYOUT_PRESETS.md): full-bleed strips for 1 to 12 loops, zoom tied to the count, and authored pairs for 2 to 7
- [Browser studio](authoring/BROWSER_STUDIO.md): play your own 2 to 7 loops at once in a static, client-only page, and export what plays as one video with sound
- [When things go wrong](authoring/BROWSER_STUDIO.md#when-things-go-wrong): missing clips, slow networks, unsupported video and browsers, each said plainly and recovered from
- [Continuous Studio playback](authoring/STUDIO_PLAYBACK.md): the persistent native-video session, how many panels play at once, and clip presence filters
- [Studio loading proof](authoring/STUDIO_LOADING_PROOF.md): the 7 November 2026 benchmark of deferred decoded-frame startup on synthetic media
- [Adjustable clip filters](authoring/CLIP_FILTER_VERIFICATION.md): implementation and verification receipts for the clip filters, with their integration status
- [Studio compositions](authoring/STUDIO_COMPOSITIONS.md): save, name, reopen and share a Studio arrangement as a link or a small file
- [Composition format](COMPOSITION_FORMAT.md): the composition file, field by field, its versions, the checks on load and how every earlier shape still opens
- [Viewer safety](authoring/VIEWER_SAFETY.md): how the Studio measures flashing, holds it under the threshold, and what calm mode changes
- [Starting points](authoring/STARTING_POINTS.md): ten named compositions of the public library, each a different relationship between its loops, opened with one click or one link
- [The lab](authoring/LAB.md): a playable, modular-synth-style instrument for many loops at once, with every parameter a live control
- [Composition Workspace](authoring/EFFECTS_LAB.md): a media bin, spatial panel preview, arrangement timeline, clip inspector and performance view, opened from Compose in Studio
- [Optional public media sources](authoring/EFFECTS_LAB_OPEN_MEDIA.md): the fixed catalog of recorded footage and found sound the workspace can fetch, with source and rights records
- [Public demo package](authoring/PUBLIC_DEMO.md): turn exported, tagged Live Photos clips into small proxies and a manifest the Studio can load
- [Studio deployment](authoring/STUDIO_DEPLOYMENT.md): the Cloudflare Pages project, its build settings and production branch, and the generated `feed.xml` (Atom, versions and process entries), `versions.json` (the catalog as data) and `sitemap.xml`
- [macOS WebKit verification](authoring/WEBKIT_VERIFICATION.md): the WebKit playback workflow on macOS, with no Linux or Chromium fallback, and the receipt it records
- [Windows and macOS](authoring/WINDOWS_AND_MAC.md): what runs where, installing FFmpeg, running the tools from PowerShell, and getting phone clips onto a Windows PC
- [Configurable layout](governance/LAYOUT.md)
- [Structure](governance/STRUCTURE.md), [naming](governance/NAMING.md), [branches](governance/BRANCHES.md), and [status](governance/STATUS.md)
- [Documentation links](../tools/verification/verify_doc_links.py): `python3 -m tools.verification.verify_doc_links` checks every relative link and anchor, and that this index links every guide
- [Archive citations](../tools/verification/verify_archive_citations.py): `python3 -m tools.verification.verify_archive_citations` checks that every cited `THRD-`, `HNDF-`, and `RCPT-` identifier has a record and every cited `archive/...` path exists; uncited records are informational
- [Privacy gate](../tools/verification/verify_privacy.py): `python3 -m tools.verification.verify_privacy` fails on email addresses, phone numbers, street addresses, tokens and keys, and any entry of the owner's [deny list](../config/privacy-denylist.txt), in `archive/`, `docs/`, `editions/`, `examples/` and the generated site; it also runs in the test suite
- [Site budget](../tools/verification/verify_site_budget.py): `python3 -m tools.verification.verify_site_budget` fails when a built page's first-load weight is over its kind's budget in [`config/site-budget.json`](../config/site-budget.json), or when anything refers to a host other than the site's own; how to change a budget on purpose is in [Studio deployment](authoring/STUDIO_DEPLOYMENT.md#page-weight-and-host-budget)
- [Rendered site budget](../tools/verification/verify_rendered_budget.py): `python3 -m tools.verification.verify_rendered_budget` opens every built page in headless Chromium, records every request it makes before interaction and applies the same per-kind budgets and host policy from `config/site-budget.json`; it sees what the static scan cannot (see [Studio deployment](authoring/STUDIO_DEPLOYMENT.md#page-weight-and-host-budget))
- [Test child processes](governance/TEST_CHILD_PROCESSES.md): why tests run render, ffmpeg and node children through a retry helper
- [Provenance](provenance/PROVENANCE.md) and [recovery](provenance/RECOVERY.md)
- [Plans](plans/INDEX.md)
- [Retained incubation records](../archive/incubation/README.md) and [archive manifest](../archive/PROJECT_MANIFEST.md)

Archived records preserve original paths and commands as historical evidence;
use the current guides for runnable commands.
