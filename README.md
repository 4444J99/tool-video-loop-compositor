# Independent Loop Compositor

Reusable software for independently clocked simultaneous audiovisual compositions.
N video loops share one screen at the same time, each on its own clock. Adding a
panel adds a loop, and turning the screen chooses another authored layout without
resetting, duplicating or substituting any loop. It compiles authored loop states
and orientation layouts, plays them in a browser Studio, and renders audiovisual
exports.

**Live:** <https://loop-compositor-studio.pages.dev/>, the Studio playing the
public library. Nothing needs installing.

## The Studio

![A first visit: four loops in strips, the one-sentence card and the flashing notice.](evidence/visual-proof/frames/launch-first-visit.png)

A first visit: four loops in strips, the one-sentence card and the flashing notice.

![Twelve strips: twelve independent loops, each on its own clock.](evidence/visual-proof/frames/launch-twelve-strips.png)

Twelve strips: twelve independent loops, each on its own clock.

<img src="evidence/visual-proof/frames/launch-authored-portrait.png" width="360" alt="Five loops in an authored layout, in a portrait window.">

Five loops in an authored layout, in a portrait window.

These pictures are made from the Studio in this repository, not drawn. The
command below builds a small library from FFmpeg's own generators, stages the
Studio as Pages receives it, opens each composition by its address in headless
Chromium, pauses it once the field has settled, and saves one screenshot. Its
test makes them again, so a change to the Studio shows up here when the command
is rerun.

```bash
python3 -m tools.publishing.launch_captures
```

## Play modes

A play mode is a saved configuration of four dials (order, path, relation and
timing) that chooses which clip each loop shows. `python3 -m tools.media.play_state`
builds a composition from a prepared library with one of them, and `--list-modes`
lists them. [Play modes](docs/architecture/PLAY_MODES.md) describes every setting. In the Studio,
`watch.html?mode=<name>` lets a mode choose the public library's clips, with the same engine ported to the
browser and held to Python byte for byte ([Play modes in the Studio](docs/authoring/BROWSER_STUDIO.md#play-modes)).

- `random`: Totally random: uniform over free clips, no immediate repeat, cooldown honoured.
- `chronological`: Oldest to newest by capture time; loops start evenly spaced along the timeline and wrap.
- `reverse_chronological`: Newest to oldest by capture time.
- `oldest_meets_newest`: Loops alternate between the oldest and newest ends and move toward each other, meet at the middle of the order (for any loop count), then bounce back out.
- `newest_meets_oldest`: The same, with loop 0 starting at the newest end (an odd loop count gives that end the extra loop).
- `round_clips`: A round (canon) in time: loop 0 walks the timeline and each later loop plays the same clips 3 beats (6 s) after the one before. Nothing in it is random, so every seed shows the same clips.
- `round_tags`: A round of tags: every loop plays the same sequence of shot sizes, each loop on different clips of that size.
- `opposites`: Repel: clips unlike what is already on screen are favoured (negative strength). It tilts the odds toward unlike clips; it does not choose the least related one (see GRAVITY.md).
- `city_vs_nature`: Match colour and tone but contrast environment: urban beside nature.
- `near_vs_far`: Contrast shot size: close-ups beside wide shots, everything else neutral.
- `drift`: Mild gravity: related clips are slightly favoured (about 1.3 times uniform at N=5).
- `sticky`: Gravity: related clips tend to appear together (about 2.5 times uniform at N=5). The starting values of every setting.
- `magnetic`: Strong gravity: tight clusters of related clips (about 4.8 times uniform at N=5).
- `calm_to_intense`: Ordered by measured motion, calm to intense and back (bounce), gravity-flavoured over a window of 5 clips.
- `dark_to_light`: Ordered by luma, dark to light, loops side by side, gravity-flavoured over 5 clips.
- `rainbow`: Ordered by hue around the colour wheel, loops side by side, wrapping.
- `polyrhythm`: Locked clocks (clocking sync): the loops play at 1, 3/2 and 2 times the master in turn and start evenly spaced through a 4 s cycle, so the whole field comes back to its starting phases every 8 s. The clips are chosen as in sticky.
- `phasing`: Drifting clocks (clocking free): every loop plays at the master rate and starts in unison, but each is detuned by a seeded drift of at most 1/100, so the loops slide slowly out of phase with one another. The clips are chosen as in sticky.

## Your own library

- In the Studio, **Add your own videos** (or drag files onto the page) plays your
  clips in place of the library. The page reads them in the browser and uploads nothing.
- Any folder of clips becomes a library the Studio plays with the
  [manifest builder](docs/authoring/MANIFEST_BUILDER.md).
- A Photos library plays without downloading every original:
  [Your own library](docs/authoring/OWN_LIBRARY.md).
- On a Mac, [the Mac app](tools/mac-app/README.md) plays the Studio over your Photos videos.

## Quick start

On a Mac, with Python 3.12 or newer, Git and FFmpeg installed (the guide has the
Windows PowerShell spelling):

```bash
git clone https://github.com/4444J99/tool-video-loop-compositor.git
cd tool-video-loop-compositor
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e .
python -m independent_loop_compositor doctor
python -m independent_loop_compositor proxy "your clips" --out var/work/proxies
python -m simvltanea.browser.browser_studio --output var/work/studio
python -m http.server 8000 --bind 127.0.0.1 --directory var/work/studio
```

Put your videos in a folder named `your clips` inside the checkout before the
`proxy` line. Then open <http://127.0.0.1:8000/watch.html> and add the files in
`var/work/proxies`. The [quick start](docs/authoring/QUICK_START.md) explains
each step and runs every one of these commands in CI.

## Identity

| Identity | Authority |
| --- | --- |
| Software | `independent-loop-compositor` |
| New Python API | `independent_loop_compositor` |
| Compatibility distribution and implementation namespace | `simvltanea` |
| Repository | `4444J99/simvltanea`, stable GitHub id `1364497735` |
| Artwork | **SIMVLTANEA**, recorded in `ace-manifest.json` |
| Historical instantiation | **TripTicks** (ETCETER4, 17 August 2017) |

[ACE identity contract](ace-manifest.json) separates software, capabilities,
modules, compositions, artwork, editions, source records, and archives.
[Migration and compatibility](docs/governance/IDENTITY_MIGRATION.md) explain the
retained implementation paths and how another artwork uses the same software.

```bash
python -m independent_loop_compositor preview --help
python -m independent_loop_compositor render --help
# After installation, the equivalent command is independent-loop-compositor.
```

On Windows or macOS, see [Windows and macOS](docs/authoring/WINDOWS_AND_MAC.md) for FFmpeg setup, PowerShell commands and what is macOS-only.

## Mac app

`tools/mac-app` is a native Mac app that plays the Studio over your own Photos videos, with sound
measured per clip. See [its README](tools/mac-app/README.md).

## Processing responsibility

N independently authored video-loop instances occupy one authored spatial
composition at the same time. Adding a panel adds a loop. Orientation changes
choose a different authored layout and must not reset, duplicate, or substitute
those loops.

TripTicks is the three-panel historical instantiation. A triptych is one
configuration. The project identity is the simultaneous field, not the number
three.

## Historical origin

| Field | Recovered fact | Status |
| --- | --- | --- |
| Title | TripTicks | verified on YouTube |
| Channel | ETCETER4 | verified |
| Upload | 2017-08-17 18:52:55 GMT | verified |
| URL | https://www.youtube.com/watch?v=PHP7mOJT60I | verified |
| Description | empty | verified |
| Original source MOV / archive bytes | not retrieved | missing |
| Family / nature / friends category order | prior note only | historical claim |

Do not treat the YouTube encode as the complete present system. It specifies lineage.

## Invariant

```text
N independent loops
+ authored portrait and landscape layouts
+ independent local clocks
+ simultaneous temporal coexistence
+ presentation-only orientation changes
+ no filler, no implicit duplication
```

Variable: panel count, source per loop, geometry, orientation, ordering,
dimensions, offsets, hold/reroll/swap/move events.

The software preserves independent loop identity and authored relational geometry.
Source identifiers, composition identities, and artwork titles are caller data.

## Supported configurations

Two layout families exist. **Strips** (default) are computed full-bleed partitions
for any count from 1 through 12. **Authored** engineering pairs exist for 2 through
7. Each family places exactly one cell per independent loop. A count outside the
selected family's range fails explicitly and is never filled, duplicated or moved
to the other family: `build_artifact001(8)` still raises, and strips at 13 raise.

| N | Family | Portrait | Landscape |
| --- | --- | --- | --- |
| 1 | strips | one full-canvas strip | one full-canvas strip |
| 2 to 7 | strips (default) | rows | columns |
| 2 to 7 | authored | authored | authored |
| 8 to 12 | strips | rows | columns |
| 13 or more | none | refused | refused |

Every cell is a distinct loop (no filler), sources are never reused (no implicit
duplication), and no family substitutes for another. N=1 is a field of one loop,
by the owner's explicit choice.

Strips touch edge to edge with no gutter or margin. Zoom is tied to N through
the state-wide slice, `zoom(N) = 8 / N^(3/5)` (8× at 1, 3.05× at 5, 1.80× at 12).
Strips and the zoom curve are engineering presets matched to the owner's sketch,
not artist-approved designs. See [Layout presets](docs/authoring/LAYOUT_PRESETS.md)
and [`layout_presets.py`](src/simvltanea/authoring/layout_presets.py).

The seven-loop authored pair promotes the previously experimental Portvs
geometry into the reviewed engineering family. Authored layouts live in
[`src/simvltanea/authoring/artifact001_layouts.py`](src/simvltanea/authoring/artifact001_layouts.py).
They are synthetic engineering geometries, not artist-approved designs.

Capacity is measured on one desktop only (Apple M5, headless Chrome 156, synthetic
540×720 clips): twelve strips dropped 4.6–8.9% of frames. No claim is made about
phones, Safari/WebKit or real footage.

## Repository Layout

```text
independent-loop-compositor/
├── ace-manifest.json # Typed software, artwork, edition, and archive identities
├── .github/      # CI, templates, security, contributions, and ownership
├── config/lint/  # Naming and Markdown lint policy
├── src/independent_loop_compositor/ # Functional public API and commands
├── src/simvltanea/ # Existing implementation and compatibility imports
├── tools/        # Edition, media, publishing, preservation, and verification commands
├── tests/        # Browser, render, model, edition, and governance suites
├── editions/     # Production edition registry
├── examples/     # Safe authoring templates
├── fixtures/     # Tracked regression inputs
├── evidence/     # Reviewed proof ledgers and frames
├── docs/         # Architecture, authoring, governance, provenance, and plans
├── archive/      # Retained ChatGPT and incubation records
├── var/          # Ignored generated and private local outputs
└── pyproject.toml # Packaging, verification dependencies, and pytest settings
```

## Rendering Model

- Schema: silent `visual-form-composition/v1`; opt-in audio `visual-form-composition/v1.1`
- Authoring model: [`src/simvltanea/authoring/composition_model.py`](src/simvltanea/authoring/composition_model.py)
- Compiler / state: [`src/simvltanea/authoring/composition.py`](src/simvltanea/authoring/composition.py)
- FFmpeg renderer: [`src/simvltanea/rendering/render_triptych.py`](src/simvltanea/rendering/render_triptych.py)
- Browser preview: [`src/simvltanea/browser/browser_runtime.py`](src/simvltanea/browser/browser_runtime.py) / [`src/simvltanea/browser/browser.runtime.js`](src/simvltanea/browser/browser.runtime.js)
- Release seal: `build_simvltanea_release_seal` (Wave 5) produces a SHA-256 digested seal covering spatial amalgamation manifest and custody parity for release readiness.

Schema-1 loop exports remain silent. Explicit v1.1 states support a synchronized
soundtrack or spatial loop mix. Legacy `none` / `panel` / `mix` audio routing is
preserved on the historical three-panel path. See [Audio architecture](docs/architecture/AUDIO_ARCHITECTURE.md)
for the version contract, synthetic examples, and verification boundaries.

## Verify

Run the complete go-live preflight the day before an announcement. It runs every local launch gate,
prints one `GO` or `NO-GO` verdict, and writes `var/proofs/preflight/receipt.json`; add `--live URL`
to include the deployed-site and live-Studio checks, or use `--list` / `--only NAME` to inspect or
run one gate.

```bash
python3 -m tools.verification.preflight
python3 -m tools.verification.preflight --verify-receipt --max-age-hours 24
```

The receipt names the tested commit, whether the tree was dirty, UTC start and end times, the gates run
and each result, and digests of the staged site, its build manifest and the configuration files.
`--verify-receipt` (offline, runs no gates) refuses a receipt for a different commit, a dirty or edited
input, a failed, skipped or missing required gate, a malformed or old-schema receipt, and, with
`--max-age-hours`, a stale one. It does not mean owner-only device checks ran.

Physical locations and placement policy use a [configurable layout](docs/governance/LAYOUT.md).
Authoring templates refer to logical paths such as `@samples/inaugural`.

CI also enforces [file and directory naming](docs/governance/NAMING.md),
[repository structure](docs/governance/STRUCTURE.md), and added or edited Markdown,
including MD041 titles and MD047 final newlines. See
[Contributing](.github/CONTRIBUTING.md#verify-before-pr) for pinned tools and local
governance commands.

Install the verification dependencies from the pinned set, so a new release of a package cannot turn
main red without a change here: `python3 -m pip install -c constraints/verification.txt -e ".[verification]"`.
After editing the `verification` extra in `pyproject.toml`, install it in a clean virtual environment and run
`python3 -m tools.verification.sync_constraints --write` to refresh `constraints/verification.txt`;
`python3 -m tools.verification.sync_constraints --check` is the gate and fails when the file and
`pyproject.toml` disagree (a missing, stale or out-of-range pin).

```bash
# Run the full unit, media, browser, provenance, and governance suite
python3 -m unittest discover -s tests

# Only the end-to-end Studio journey (build, serve, drive in headless Chromium; 240 s budget)
python3 -m unittest tests.test_studio_e2e -v

# Only the accessibility audit: the Studio (names, focus order, contrast, announcements) and every public page
# of the built site outside it (alt text, headings, landmarks, light and dark, reduced motion); headless Chromium
python3 -m tools.verification.verify_studio_accessibility

# Or run with pytest
pytest

# Verify worktree cleanliness
python3 -m tools.verification.verify_local_lifecycle

# Verify public archive identifiers and paths resolve
python3 -m tools.verification.verify_archive_citations

# Stage the pinned public library and prove every local iteration replay starts real media
python3 -m tools.verification.verify_iteration_playback
```

### Cutting a release

The version lives in one place, `version` under `[project]` in `pyproject.toml`.
`independent-loop-compositor --version` and the Studio help overlay read it from there;
the Mac app's `tools/mac-app/app_info.plist` (`CFBundleShortVersionString`) states it
again and must match (`tools/mac-app/release_app.sh` also stamps it into a release build).
[CHANGELOG.md](CHANGELOG.md) records what changed.

1. Bump the one source: set the new `version` in `pyproject.toml`, and the same value in
   `CFBundleShortVersionString` in `tools/mac-app/app_info.plist`.
2. In `CHANGELOG.md`, move the entries under `## [Unreleased]` into a new
   `## [X.Y.Z] - YYYY-MM-DD` section directly below it, and leave `## [Unreleased]` empty above it.
3. Run the check, then the full suite:

```bash
python3 -m tools.verification.verify_version # must print "version ok: X.Y.Z"
python3 -m tools.verification.verify_changelog # every merged PR is recorded or explicitly skipped
python3 -m pytest -q
```

The version check fails if the command line, the Mac app or the Studio states a different version,
or if `CHANGELOG.md` has no section for it, or a newer section sits above it. An installed
copy reports the version it was installed with, so reinstall (`python3 -m pip install -e .`)
after a bump. The changelog check compares its links with the repository's first-parent merge
history, so a release cannot omit a merged pull request; it skips clearly in a shallow clone whose
history is incomplete. Every pull request must add its own number to a release entry, or explicitly
list itself as skipped, in the same change.

After a preflight run, `python3 -m tools.publishing.release_handoff` writes `var/handoff/release-X.Y.Z.md`:
a local sheet of the version, commit, artifact hashes, passed gates, the owner's unproved checks and the
commands to verify again. It refuses a receipt for another version or commit, or a changelog without that
release section, and it never tags, deploys or decides to release.

To build the distributable bundle in one step, run `python3 -m tools.publishing.release_candidate`
(add `--library DIR` to stage an already admitted library instead of the pinned public one). It exports the
committed tree, builds the wheel and sdist, stages the public site, runs the version, changelog, privacy,
site-manifest, static-budget and rendered-budget checks, and writes
`var/packages/release-candidates/release-X.Y.Z-<commit>/` holding the four deliverables (wheel, sdist, public-site zip and a CycloneDX SBOM) and
`release-candidate.json` (SHA-256, byte size, version and source commit of each, the exact gate commands,
and the limitations). The directory is assembled aside and renamed into place only when every step passed;
a failed step leaves no candidate (its output goes to `failures/`), and a dirty tree, an existing candidate
or a leftover partial directory is refused. It never uploads, tags, signs or deploys. Each candidate also
contains deterministic `VERIFY.md` instructions and a standard-library-only `verify.py`, both recorded in
the manifest. An offline recipient can copy the directory anywhere and run `python3 -I verify.py` inside it (or
`python3 -I /path/to/verify.py /path/to/candidate`; `-I` stops Python importing modules from the candidate directory) with Python 3.12; it checks the manifest schema, exact file
set, sizes and SHA-256 values without executing or extracting deliverables, and prints the version, commit and
limitations. `VERIFY.md` documents the trust boundary: before running anything, the recipient must
authenticate `verify.py` (or the whole directory) out of band and compare the manifest with an authenticated
copy. Authenticating only one of the script or manifest is insufficient because replacing the other can
either execute malicious code or make altered deliverables appear valid. The deeper authoritative repository check remains
`python3 -m tools.verification.release_candidate DIR`.

To see why two candidates differ, run `python3 -m tools.verification.compare_release_candidates OLD NEW`.
Both must pass the verifier above (otherwise it refuses with that verifier's reasons, exit 2). Identical
candidates print one success line (exit 0); otherwise it prints the first differences in a fixed order, manifest lines before deliverable lines (exit 1):
manifest version, commit and gates, then for each deliverable whose bytes differ the archive members added,
removed or reordered, content digests and sizes, modes, dates, owners, compression and the gzip header, and
for the SBOM the components that changed. It checks archive headers against fixed bounds before verifying. The verifier it calls unpacks the wheel,
sdist and site into a temporary scratch directory; only the comparison itself streams archives without
extracting them. It prints digests and member names but never file content, and it redacts the candidate
directories from its own messages (a differing archive owner name is printed as recorded). It never normalises, repairs or
blesses a mismatch.

The SBOM (`simvltanea-sbom-X.Y.Z-<commit>.cdx.json`, CycloneDX 1.5 JSON) is an inventory, nothing more. It
names the project, version and source commit; the verification dependencies, direct from `pyproject.toml`
(with the declared range) and resolved from `constraints/verification.txt`, each an exact pin; the Python
packages the wheel ships; and every public site asset with its SHA-256. It carries no clock, host, absolute
path or random id (the serial number is derived from the version and commit), so two builds of one commit
give identical bytes, and building fails on any unpinned dependency or one that does not satisfy
`pyproject.toml`. The sdist carries `constraints/verification.txt` (via `MANIFEST.in`) so verification can compare every direct and resolved pin. Candidate verification reads the SBOM against the candidate's own wheel, site and sdist
and rejects a missing, edited, reordered or mismatched one. It is not a vulnerability report: it makes no
network lookup and no claim about known flaws or licences, the verification pins are not run-time
dependencies of the wheel (it declares none), and the interpreter, build tools and operating system are not
listed.

To make the go/no-go proof cover that exact candidate, run
`python3 -m tools.verification.preflight --candidate DIR`. It verifies the candidate first (and refuses to
write a receipt for an inconsistent one or one built from another commit), then records the candidate
manifest digest, version, source commit and the wheel, sdist and public-site digests in the GO receipt
(schema `simvltanea.preflight/3`; no path or host). One offline command proves the two still match byte for
byte: `python3 -m tools.verification.preflight --verify-receipt var/proofs/preflight/receipt.json --candidate DIR`.
It refuses a missing, edited, different-version or different-commit candidate. A `preflight/2` receipt stays
valid without `--candidate` but is refused with a message to re-run if you ask it to vouch for a candidate,
and a `/3` receipt is refused unless `--candidate` is given. `--only` still never produces GO.
`release_handoff --candidate DIR` then takes the artifact digests from the bound record. Nothing here tags,
uploads or deploys.

After the owner creates the local release tag, and before uploading any artifact or pushing the tag, bind it
back to the candidate with `python3 -m tools.verification.verify_release_tag DIR vX.Y.Z`. This read-only check
accepts lightweight and annotated tags, peels either to the candidate's full source commit, and requires the
tag name, tagged project version, and newest clean changelog release section to agree with the candidate. A
missing, moved, wrong-version, or stale tag is refused with a one-line command-oriented remedy. The check
never creates, moves, signs, fetches, pushes, or publishes a tag.

Generate the synthetic Artifact 001 family:

```bash
PYTHONPATH=src python3 -m simvltanea.make_artifact_001
```

## Artwork lineage

```text
PERSONA / VISUAL FORM CANON
        │
        ├── NARCISSUS          (separate work; do not merge)
        ├── SIMVLTANEA         (an artwork using this software)
        ├── Floating Points    (historical; original bytes unresolved)
        ├── Up the Hill Backwards (historical; original bytes unresolved)
        └── other visual works
```

Portvs is the portal / previous incubator, not the artwork.
ORGANVM supplies the ideal-form → instantiation → observation loop.
TripTicks is one historical instantiation. The N-loop renderer is reusable
software; independent works supply their own compositions and source records.

## Naming

See `docs/governance/NAMING.md`. TripTicks remains the historical title.
Triptych remains a configuration word.
`organvm/visual-composition-engine` was a provisioning-pending extract name
from Portvs PR #11 and was never created.

## Provenance

Recovered from `organvm/portvs` branch
`work/n-loop-paired-compositions-2026-09-05` at
`c9fa438847da98cbb6901c032f94ca443f607a21`.

The Portvs incubator copy is not deleted.

## Archive & Project Manifest

Historical ChatGPT transcripts, execution handoffs, receipts, telemetry traces, bundles, and media proofs are cataloged in the master annotated bibliography:

- **[Project Manifest & Annotated Bibliography](archive/PROJECT_MANIFEST.md)** (`archive/PROJECT_MANIFEST.md`)
- **[Classified Archive Directory](archive/chatgpt)** (`archive/chatgpt/`)
