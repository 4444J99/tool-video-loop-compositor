# Visual proof set — 2026-09-10

Synthetic fixtures only. Not TripTicks source footage. Not artist-approved geometry.

Command path: `artifact001_layouts.build_artifact001` → FFmpeg overlay of six hue-shifted `testsrc2` loops.

Inspected frames:

| File | Observed |
| --- | --- |
| `frames/n3-portrait.png` | 720x1280. Large upper field, two lower cells. Three distinct hues. |
| `frames/n3-landscape.png` | 1280x720. Wide left field, two stacked-right columns. Not a scaled portrait. |
| `frames/n4-portrait.png` | Four cells, staggered pair geometry. |
| `frames/n4-landscape.png` | Four cells, different hierarchy from portrait. |
| `frames/n5-portrait.png` | Wide header plus 2x2 lower bank. Five sources. |
| `frames/n5-landscape.png` | Tall left field plus 2x2 right bank. |
| `frames/n6-portrait.png` | Two top cells, wide mid band, three lower cells. Six sources. |
| `frames/n6-landscape.png` | Left stack, tall mid column, right stack of three. |

Independence checks in this package:

- N source files for N panels
- layout mapping is 1:1 (`loop-id` set equals placement set)
- portrait and landscape geometries are authored separately

Playback / orientation continuity of native video elements is covered by
Portvs PR #9 receipts, not re-executed as a live Chromium session here.
Model-level orientation continuity passed in `test_composition_model.py`.

## Launch captures

The README's three pictures of the Studio are generated, not hand-made:
`python3 -m tools.publishing.launch_captures` builds a library of FFmpeg-generated
clips, serves the staged Studio locally, opens each composition by its address in
headless Chromium, pauses it once the layout has settled, shows every panel at the
same point of its own clip, and writes the screenshot here. The same Studio, clips
and browser give the same bytes; `tools/publishing/test_launch_captures.py` makes
them twice and compares.

| File | Observed |
| --- | --- |
| `frames/launch-first-visit.png` | 1280x720. Four strips, first-visit card and flashing notice, control bar. |
| `frames/launch-twelve-strips.png` | 1280x720. Twelve strips, twelve distinct clips, controls faded. |
| `frames/launch-authored-portrait.png` | 720x1280. Authored five-panel portrait layout: one wide cell over a 2x2 bank. |

## Version stills

`python3 -m tools.publishing.version_stills` builds all twelve local replays with FFmpeg-generated media and
captures only the 480x270 replay player at a fixed instant, then re-encodes each capture as a 64-colour
optimised PNG (under 40,000 bytes; 195,745 bytes for all twelve, so `iterations.html` loads 309,574 bytes against a
320 KiB budget). The archived Studios and Labs open on a setup screen, so the command presses their own start
control and waits for the videos themselves. Each version gets a fixed random seed derived from its slug
(`Math.random` and `crypto.getRandomValues` in every frame), so the preserved pages choose the same clips on
every run without editing them.

Issue #511 originally named `evidence/visual-proof/versions/alt.json`; the implemented location is instead
`src/simvltanea/browser/version_still_alt.json` so the text is packaged with the browser and available when
the catalog is rendered. It is the one copy of the reviewed alt
text; it states how many loops show and the layout, and a test ties each sentence to a word from that replay's own
description. Seamed slices and Spatial audio share one visible plan (they differ in sound), so they share one
picture and say so.

Reproducibility: running the command with `--verify` captures twice and requires byte-identical files for nine
stills before publishing either capture set. The three Lab stills
(`modular-lab`, `modular-preload`, `modular-integrated`) keep the same layout but differ in pixels from run to
run, because the Lab animates its strips on timers the page does not expose. The test checks that the encoder is
deterministic and that every committed still is already in its final form; it does not claim the Lab stills
rerun identically.

## Process Pictures

The site build makes [Process Pictures](https://loop-compositor-studio.pages.dev/process/pictures/)
from these synthetic images. Edit [process-pictures.json](../../config/process-pictures.json)
for captions, alt text, and the Process entries for the proof and launch frames.
Version stills take their dates and Process entries from the catalog and timeline.
New images need a reviewed entry or an explicit omission with a reason. The page
loads small thumbnails and links to the unchanged full-size PNGs.
