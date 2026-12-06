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

`python3 -m tools.publishing.version_stills` builds all twelve local replays with
FFmpeg-generated media, starts the two archived Studios that wait for their Play
button, fixes playback at a slug-specific instant, and captures only the replay
player. FFmpeg deterministically downsizes each capture to a 104x59 WebP of at
most 4,000 bytes. Six captures are byte-identical on rerun with fixed Chromium
and FFmpeg versions: the four early engines and the two Studios that wait for
Play. The other six preserved interfaces (`studio-instant`, `studio-library`,
and the four `modular-*` Labs) choose a clip or advance original UI state before
the wrapper can freeze them, so their pixels are the only tolerated
nondeterministic part. `verify_reproduction` rejects changes to any capture
outside that explicit set; the codec test repeats the deterministic WebP
encoding. Browser rasterization changes after tool upgrades require review via
the committed hashes. `src/simvltanea/browser/version_still_alt.json`
(packaged with the browser) is the single source of the reviewed, unique alt text
used by the Iterations cards.
