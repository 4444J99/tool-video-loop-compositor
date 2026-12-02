# Studio compositions

A composition is an arrangement in the Studio that you can name, save, reopen and
share. It records which loops play in which panels, the seed, the play mode, the
filters and the levels. There is no account and nothing is stored on a server.
The link carries everything, and so does a small file.

## Save, open and share

Press **S**, or the bookmark icon in the top corner, to open **Compositions**.
It also lists ten [starting points](STARTING_POINTS.md) that ship with the Studio.

| Control | Effect |
| --- | --- |
| Name and **Save** | Saves the composition under that name in this browser. Saving the same name again replaces it |
| Link and **Copy link** | The address that reproduces the composition for anyone who opens the public Studio |
| **Download file** | Saves the same record as `<name>.simvltanea.json` |
| **Open file** | Opens a composition file. A dropped file, or one picked with the add-yours icon, opens the same way |
| Saved list | Opens a saved composition, or deletes it with × |

Opening a composition, whether from the list, a file or a link, loads the page at
that composition's address. This is the same path a shared link takes, so it
plays identically for everyone. The page's own address always describes what is
playing. The link in the dialog is that address in its canonical form.

Saved compositions live in this browser's storage only. In a private window, or
when site data is blocked, they are kept for the current visit. The dialog then
says so, and the link and the file still carry the whole composition.

Compositions use the built-in loops, the deployed public library, clips from
[your own library](BROWSER_STUDIO.md#your-own-library) (a folder or files chosen
with **Your library**), or videos dropped on the page one by one or picked with
the add-yours icon (#288). Your own clips, from a library or dropped, are named
only by a fingerprint of their bytes (see [Your own clips](#your-own-clips)).

Layout files are not clips, so a composition that uses one cannot be saved or
shared. The dialog says so and turns off Save, Copy link and Download file.

## Your own clips

A composition of your own clips, from your library or dropped on the page one by
one, saves, names and reopens like any other. The dialog says plainly that these
clips are your own and that the composition opens only where the same clips are
present.

Each clip is named by its fingerprint: the SHA-256 of the file's bytes, which
the Studio computes anyway when a panel first plays the clip. A panel that plays
a boomerang built on the device is named by its source clip. The saved entry,
the link and the file carry the fingerprints and nothing else about the clips:
no file name, folder name, path, size or date. Nothing is uploaded. The clips
themselves stay on the device.

Opening such a composition, from the saved list, a link or a file, loads its
address. The page then waits for the clips:

- In a browser that can reopen a remembered folder (Chrome, Edge) and still has
  permission to read it, the folder opens by itself.
- Otherwise a panel says how many videos of your own the composition plays and
  offers **Choose the videos**. Choose or drop the same videos, under any names
  and in any order, or press **O** and choose the folder that holds them (or
  reopen it). Until then the address keeps naming the composition, and the page
  plays as it would without it. A link opened on another device says the same:
  it needs the same videos there.

Videos dropped or chosen this way are hashed as they are added, the same SHA-256
a composition names, so each one matches by its bytes alone. A video with other
bytes, even under the missing clip's name, never takes its place.

The Studio then finds each fingerprint among the folder's clips. It checks the
fingerprints it remembers from earlier visits first, then reads and hashes the
other clips in path order until every clip is found. The same clips play in the
same panels, with the composition's seed, layout family, loop direction and
levels. A renamed or moved file is still found, because only its bytes count.

When clips are not there, the page says so: for example **1 of 4 clips are
missing from “Clips”: its panel is left out, and no other clip takes its place.**
(For dropped videos it reads **missing from the videos you added**.)
The remaining clips keep their order, and a muted panel stays muted. As with
starting points over a changed public library, a missing clip is never replaced
by another one. When none of the clips is in the folder, the composition cannot
play there: the page says so and the folder plays as usual.

## What a composition records

| Field | Link parameter | Meaning |
| --- | --- | --- |
| `name` | `name` | One line, at most 80 characters |
| `seed`, `roll` | `seed`, `rv` | The roll: family, panel count, loops and strips framing. A seed without `rv` is a version 1 roll |
| `mix` | `mix` | Hand edits: the family's initial and the loops by number, panel by panel (for example `s3.7.1`) |
| `builtin` | `gen=1` | Play the built-in loops even where a library is deployed |
| `seconds` | `seconds` | Length of one pass of the piece, 1 to 600 |
| `loop` | `loop` | `boomerang` or `forward` loops |
| `evolve` | `evolve=0` | `false` holds the loops; `true` lets the field evolve |
| `filters`, `filter_settings` | `fx`, `fx_attack`, `fx_curve`, `fx_tail`, `fx_gain`, `fx_lowpass`, `fx_brightness`, `fx_saturation`, `fx_blur` | Clip presence filters and their settings |
| `volume` | `vol` | Master level, 0 to 100 (default 70) |
| `muted_panels` | `mute` | Panels muted on their own, numbered from 1 (for example `mute=1.3`) |
| `interaction` | `listen` | How strongly the panels listen to each other, 0 to 100 (default 0, off). See [panels that listen](../architecture/AUDIO_ARCHITECTURE.md#panels-that-listen-to-each-other) |
| `clocking` | `clock`, `cr`, `cycle`, `ratios`, `phases`, `drift`, `dmax` | Each panel's rate as a ratio of a master clock, and its phase (default off); phases and drift may be `seeded` from the seed. See [Clocking](BROWSER_STUDIO.md#clocking) |
| `own_clips` | `own` | Clips from your own library, panel by panel, by fingerprint (fingerprints joined by `.`). `mix` then numbers the panels from 0, for example `s0.1.2`. See [Your own clips](#your-own-clips) |
| `mode` | `mode` | The play mode that chooses the public library's clips, for example `mode=magnetic` (default none: the roll chooses them). See [Play modes](BROWSER_STUDIO.md#play-modes) |

The canonical link writes the parameters in this order, with `own` right
after `mix` and `mode` right after `gen`, and leaves out every default. Equal compositions therefore give equal links.

The loops are named by their number in the Studio's own pool. That pool is the
twelve built-in loops, or the library's clips in id order. A link therefore
reproduces the composition wherever the same Studio and library are deployed.
Clips from your own library are named by fingerprint instead, so their link
reproduces the composition wherever the same clips are chosen.
Each loop keeps its own clock, at its own length, unless the composition has a
clocking: then each panel plays at its ratio of the master clock from its phase.

Sound still starts at the first gesture, as browsers require. The saved levels
apply from that moment.

## The file

The file is the record as JSON, schema `simvltanea.composition/2`,
`simvltanea.composition/3` for a composition of your own clips, which adds
`own_clips`, `simvltanea.composition/4` for a composition with a play mode,
which adds `mode`, or `simvltanea.composition/5` for seeded clocking. Every field,
its limits, the version rule and how older files open are defined in
[Composition format](../COMPOSITION_FORMAT.md).

```json
{
  "format": "simvltanea.composition/2",
  "name": "Night window",
  "seed": 4242,
  "roll": 2,
  "mix": "s5.3.11",
  "builtin": true,
  "seconds": 90,
  "loop": "forward",
  "evolve": false,
  "filters": true,
  "filter_settings": {
    "attackSeconds": 2.5,
    "curve": "smooth",
    "tail": 0.3,
    "gainDepth": 1,
    "lowpassDepth": 1,
    "brightnessDepth": 1,
    "saturationDepth": 1,
    "blurPx": 2
  },
  "volume": 35,
  "muted_panels": [1, 3]
}
```

The bytes are canonical: fields in this order, two-space indentation and a final
newline. The same composition always gives the same file. Only `format` and
`seed` are required. Any other field left out takes its default.

`interaction` comes last and is written only when it is above 0, as
`"interaction": 40`. A composition whose panels do not listen to each other
therefore has the same bytes it had before the field existed, and still opens in
a Studio that predates it.

`clocking` follows it, written only when clocking is on:

```json
  "clocking": {
    "mode": "sync",
    "master_rate": "1",
    "cycle_seconds": "4",
    "ratios": ["1", "3/2", "2"],
    "phases": "even",
    "drift": ["0"]
  }
```

The reader is strict. It refuses each of these with a reason and leaves the page
as it was:

- an unknown field;
- a value of the wrong type or out of range;
- a name longer than one line of 80 characters;
- a `mix` with repeated loops;
- muted panels that are unsorted, repeated, or beyond the panel count;
- a file over 64 KiB;
- a clocking setting out of range, drift in sync mode, or a panel whose rate would leave 1/16 to 8;
- `own_clips` that are not 1 to 12 distinct fingerprints, or beside a `mix` that
  does not number the panels from 0, or beside `builtin`;
- a newer format, such as `simvltanea.composition/4`. The message says that a newer Studio made it.

## Check a file

If a file will not open, or before you share one, check it from a terminal. No
browser is needed:

```bash
independent-loop-compositor composition check night-window.simvltanea.json
```

The command reads the file exactly as **Open file** does. It prints
`ok night-window.simvltanea.json` when the Studio would open it. Otherwise it
prints one line with the reason the Studio would give, such as
`night-window.simvltanea.json: This composition cannot be opened: the volume must be a whole number from 0 to 100.`
Name several files to check them all. The command exits 0 when every file opens
and 1 when any is refused.

Add `--json` to see what a file means. It prints the composition as the Studio
reads it, one line per file, with every field left out filled in with its
default. Saving that composition from the Studio gives the canonical file.

From Python, the same reader is `simvltanea.authoring.parse_composition_file`
(text) or `read_composition_bytes` (a file's bytes). It returns the record or
raises `CompositionFileError` with the Studio's message.

## Links from older versions

Every link an earlier Studio wrote still opens as it did:

- `?seed=` alone replays the version 1 roll it named.
- `?seed=&rv=2` replays the current roll.
- `?mix=` keeps its panels.
- `fx`, `loop` and the filter parameters keep their meaning.

A link without levels or a name opens at the default volume with no panel muted.
A file or link without `interaction` opens with the panels on their own (0).
A version 1 file, or a link without `clock`, opens unclocked.
A file before version 4, or a link without `mode`, lets the roll choose the clips.
Saving or sharing such a link keeps its roll version, so a version 1 link never
turns into a different roll.

## Where it lives

| Piece | Location |
| --- | --- |
| Record, link, file and saved list (pure helpers) | `src/simvltanea/browser/browser.studio.js` (`compositionFromSearch`, `compositionSearch`, `compositionFile`, `parseCompositionFile`, `createCompositionShelf`) |
| Finding own clips by fingerprint | `src/simvltanea/browser/browser.studio.js` (`findOwnClips`, `ownSelection`) |
| Dialog markup | `src/simvltanea/browser/browser_studio.py` |
| Python reader and `composition check` | `src/simvltanea/authoring/composition_file.py`, `src/independent_loop_compositor/composition.py` |
| Tests | `src/simvltanea/browser/test_browser_studio_compositions.py`, `src/simvltanea/browser/test_browser_composition_parity.py`, `src/simvltanea/authoring/test_composition_file.py`, `test_browser_composition_format.py` and, for own clips, `test_browser_studio_own_library.py` |
