# Composition format

A composition file is what the Studio's **Download file** writes and **Open file**
reads (see [Studio compositions](authoring/STUDIO_COMPOSITIONS.md)). This page is
the format's definition: every field, its meaning and limits, the version rule,
how a file is checked when it opens, and how every earlier shape still opens.

The Studio's reader and writer are in
[`browser.studio.js`](../src/simvltanea/browser/browser.studio.js)
(`compositionVersion`, `normalizeComposition`, `compositionFile`,
`parseCompositionFile`); the `clocking` field is checked by
[`browser.clocking.js`](../src/simvltanea/browser/browser.clocking.js). The tests are
[`test_browser_composition_format.py`](../src/simvltanea/browser/test_browser_composition_format.py).

A second reader, in Python, is
[`composition_file.py`](../src/simvltanea/authoring/composition_file.py)
(`composition_version`, `normalize_composition`, `normalize_clocking`,
`composition_file`, `parse_composition_file`, `read_composition_bytes`). It reads
every version this page defines, applies the same checks and defaults in the same
order, returns the same current record, writes the same canonical bytes and
refuses the same files with the same messages. The starting-points generator and
the `composition check` command use it. The parity test,
[`test_browser_composition_parity.py`](../src/simvltanea/browser/test_browser_composition_parity.py),
feeds one table of files to both readers and requires identical answers: every
example on this page, every earlier shape below, each starting point and a set of
malformed files covering every rule. A later version adds its reader to both.

To check a file without a browser:

```bash
independent-loop-compositor composition check night-window.simvltanea.json
# ok night-window.simvltanea.json
independent-loop-compositor composition check --json night-window.simvltanea.json
# the normalised record, as one line of JSON
```

The command reads each file as **Open file** does and prints `ok FILE`, or one
line `FILE: This composition cannot be opened: …` with the reason below. It exits
0 when every file opens, 1 when any is refused and 2 for a usage error.

## Version

The `format` field names the format and its version:
`simvltanea.composition/N`, where `N` is a whole number from 1. The current
version is **5**.

| Version | First written by | Shape |
| --- | --- | --- |
| 1 | The Studio at `7374e95` (#186, 1 December 2026) | Every field below except `clocking`, `own_clips` and `mode` |
| 2 | The Studio that added clocking (#238, 1 December 2026) | Every field below except `own_clips` and `mode` |
| 3 | The Studio that saves compositions of your own clips (#239, 1 December 2026) | Every field below except `mode` |
| 4 | The Studio that plays the library with a play mode (#285, 2 December 2026) | Every field below, with `clocking` never seeded |
| 5 | The Studio with seeded clocking (#287, 2 December 2026) | This page |

Rules:

- A Studio writes each record in the newest version it needs. A composition with
  [seeded clocking](#seeded-clocking) needs version 5, one with a
  [play mode](#play-mode) version 4, and one of [own clips](#own-clips) version 3. Every other composition is written as version 2, byte for byte as the
  #238 Studio wrote it, so it still opens in a Studio that predates version 3.
- A Studio reads its own version and every earlier one. Each version has its own
  reader, which checks that version's fields and returns a current record.
- A later version adds a reader for itself. The earlier readers stay, each changed
  only to return the newer shape.
- A file from a later version is refused with the message that a newer Studio
  made it. It is never half-read.
- What an omitted field means is fixed when its version ships. It does not
  follow the Studio's own defaults, so a later Studio with a new roll version or
  piece length never changes what an existing file plays.

## Fields (version 5)

A file is one JSON object. Only `format` and `seed` are required. An omitted
field takes the default below. Version 4 has the same fields, with a `clocking`
that is never seeded (no `seeded` value and no `drift_max`). Version 3 has them without `mode`,
version 2 has them without `own_clips` as well, and version 1 without `clocking`
too, with the same meanings and defaults.

| Field | Type | Meaning | Limits | Default |
| --- | --- | --- | --- | --- |
| `format` | text | Format and version | `simvltanea.composition/5` (needed for seeded clocking), `/4` (needed for `mode`), `/3` (needed for `own_clips`), `/2`, or `/1` for a version 1 file | required |
| `name` | text | The composition's name | One line in Unicode NFC, at most 80 characters, no control characters, no leading, trailing or repeated spaces | `""` |
| `seed` | whole number | The roll: family, panel count, loops and strips framing | 0 to 4294967295 | required |
| `roll` | whole number | Which version of the roll the seed names | 1 or 2 | 2 |
| `mix` | text or `null` | Hand edits: the family's initial (`s` strips, `a` authored), then the loops by number, panel by panel | Like `s3.7.1`: 1 to 12 distinct numbers of up to 4 digits. For own clips, an uppercase initial marks the seed-only framing used by newly saved records; lowercase preserves legacy roll framing. | `null` (no hand edits) |
| `builtin` | `true` or `false` | Play the built-in loops even where a library is deployed | | `false` |
| `seconds` | whole number | Length of one pass of the piece | 1 to 600 | 120 |
| `loop` | text | Loop direction | `boomerang` or `forward` | `boomerang` |
| `evolve` | `true` or `false` | `true` lets the field evolve; `false` holds the loops | | `true` |
| `filters` | `true` or `false` | Clip presence filters on or off | | `true` |
| `filter_settings` | object | The filters' settings (below); any setting left out takes its default | Only the keys below | all defaults |
| `volume` | whole number | Master level | 0 to 100 | 70 |
| `muted_panels` | list of whole numbers | Panels muted on their own, numbered from 1 | Distinct, ascending, 1 to 12, and within the panel count when `mix` names it | `[]` |
| `interaction` | whole number | How strongly the panels listen to each other: a louder panel makes the others yield (#219) | 0 to 100 | 0 (off) |
| `clocking` | object or `null` | Each panel's rate as a ratio of a master clock and where in its cycle it starts (#238); settings below | Only the keys below, every panel's rate from 1/16 to 8 | `null` (off) |
| `own_clips` | list of text, or `null` | Your own clips (from your folder, #239, or dropped one by one, #288), panel by panel, each named by the SHA-256 of its bytes | 1 to 12 distinct fingerprints of 64 lowercase hex digits. `mix` must then number the panels from 0, one per clip (like `s0.1.2`), and `builtin` must be `false` | `null`: the built-in loops or the public library |
| `mode` | text or `null` | The play mode that chooses the public library's clips (#285); see [Play mode](#play-mode) | One of the play modes `python3 -m tools.media.play_state --list-modes` lists. `builtin` must be `false` and `own_clips` `null` | `null` (the roll chooses the clips) |

`filter_settings`:

| Key | Type | Meaning | Limits | Default |
| --- | --- | --- | --- | --- |
| `attackSeconds` | number | How long a clip takes to rise | 0.1 to 5 | 1.2 |
| `curve` | text | Shape of the rise | `linear` or `smooth` | `linear` |
| `tail` | number | Presence of a clip that is waiting | 0.05 to 0.5 | 0.12 |
| `gainDepth` | number | Volume swell | 0 to 1 | 1 |
| `lowpassDepth` | number | Low-pass filter | 0 to 1 | 1 |
| `brightnessDepth` | number | Brightness swell | 0 to 1 | 1 |
| `saturationDepth` | number | Colour swell | 0 to 1 | 1 |
| `blurPx` | number | Blur, in CSS pixels | 0 to 2 | 2 |

### `clocking`

The same model as play states' clocking section
([Clocking](architecture/PLAY_MODES.md#clocking-tempo-relationships-between-loops)).
A loop's cycle is `cycle_seconds × master_rate` seconds of its own clock. Its rate is
`master_rate × ratio` in sync mode and `master_rate × ratio × (1 + drift)` in free
mode, and its phase starts it `phase × cycle` seconds into that clock. Values are
rationals written as text (`"3/2"`, `"0.25"`) or numbers, with a denominator of at
most 1000; the Studio writes them as `"3/2"` or `"2"`. A list is read in panel
order and repeats when shorter than the panel count, and holds 1 to 12 values. An
omitted setting takes the default below. A rate that needs a denominator above one
million is rounded to the nearest millionth.

| Key | Type | Meaning | Limits | Default |
| --- | --- | --- | --- | --- |
| `mode` | text | `off`: no clocking (the file then leaves the field out); `sync`: exact ratios; `free`: ratios with drift | `off`, `sync` or `free` | `off` |
| `master_rate` | rational | Rate of a loop whose ratio is 1 | 1/16 to 8 | `1` |
| `cycle_seconds` | rational | The master cycle, in seconds | 1/4 to 3600 | `4` |
| `ratios` | list of rationals | Cycles each panel completes per master cycle | 1/16 to 8 each | `["1"]` |
| `phases` | list of rationals, `even` or `seeded` | Where each panel starts in its cycle; `even` starts panel k of n at k/n; `seeded` draws each from the seed (version 5) | 0 to 1 each, 1 not included | `["0"]` |
| `drift` | list of rationals, or `seeded` | Free mode only: a small change of each panel's rate; `seeded` draws each from the seed (version 5); sync refuses any drift but 0 | -1/50 to 1/50 each | `["0"]` |
| `drift_max` | rational | Only beside a seeded drift: each panel's drift lies from minus to plus this (version 5) | 1/1000 to 1/50 | `1/200` |

When `mix` names the panels, every panel's rate must lie from 1/16 to 8, the range a
browser plays. Without `mix`, every panel count up to twelve must. A seeded drift is
checked at both of its bounds, so the rates are in range for every seed.

### Seeded clocking

From version 5 (#287), `phases` and `drift` may each be `seeded`, as in a play
state's clocking section ([Clocking](architecture/PLAY_MODES.md#the-settings)).
Panel k's phase is then `n/1000`, with `n` drawn from the composition's `seed`, and
its drift `drift_max × m/1000`, with `m` drawn from −1000 to 1000. They are drawn
exactly as `play_clock.resolve_clocks` draws them for the loop `loop-<k+1>`: the
SHA-256 counter draws under `clock-phase` and `clock-drift`. The same seed gives the
same clocks on any device and in Python. The file keeps `seeded` as written, never
the drawn values, and `drift_max` appears exactly when the drift is seeded (`1/200`
when the file leaves it out). Because the values follow the seed, a shuffle, which
draws a new seed, draws new phases and drifts too.

The loops in `mix` are numbers in the Studio's own pool: the twelve built-in loops,
or the deployed library's clips in id order. With `own_clips`, `mix` keeps only the
family and the panel count, and the fingerprints name the clips. A file names no
media, file names, paths, sizes, dates or tags.

## Own clips

`own_clips` (version 3, #239) names clips from a folder chosen in
[Your library](authoring/BROWSER_STUDIO.md#your-own-library), or videos dropped on the
page one by one or picked with the add-yours icon (#288): the field is the same
for both, so a file of dropped videos is an ordinary version 3 file. Each clip is named by
its **fingerprint**: the SHA-256 of the clip file's bytes, as 64 lowercase hex
digits. This is the digest the Studio already computes when a panel first needs
the clip, so a saved composition never makes the page read anything new. A
panel that plays a boomerang variant built on the device is still named by its
source clip's fingerprint, not the variant's.

Two other ids exist, and neither is used:

- The local library's 12-digit clip id hashes the file's path, size and
  modification time. It would put a path-derived name in the file, and it
  changes when the folder is moved or a file is renamed.
- The [manifest builder](authoring/MANIFEST_BUILDER.md#stable-ids)'s id (#196)
  is the first 12 digits of the SHA-256 of an encoded proxy, not of the clip you
  chose. It applies to a built library, not to a folder read in the browser.

The fingerprint names content only: the same bytes give the same fingerprint
under any name, in any folder, on any device. A file, link or saved entry with
`own_clips` therefore holds no file name, folder name, path, size or date. It
opens only where the same clips are present. Opening it asks for the clips: the
same videos, dropped or chosen in any order, or the folder that holds them; the
Studio then finds each fingerprint among them.
A clip that is not found is reported as missing and its panel is left out. No
other clip takes its place. [Studio compositions](authoring/STUDIO_COMPOSITIONS.md#your-own-clips)
describes what the visitor sees.

## Play mode

`mode` (version 4, #285) names one of the
[play modes](architecture/PLAY_MODES.md), such as `magnetic` or `round_tags`.
With it, the roll still draws the family, the panel count and the strips framing
from the seed, but from the counts a play mode plays (the authored family at 2 to
7 panels, strips at 2 to 12), and the clips are the ones that mode's schedule opens
with for that seed, field and piece length, instead of the roll's tag-guided
choice. [Library mode](authoring/BROWSER_STUDIO.md#play-modes) describes how the
Studio plays it. Hand edits in `mix` still name the clips panel by panel, as
without a mode. The built-in loops and own clips have no play mode, so a file
naming one beside `builtin: true` or `own_clips` is refused.

## Example

A file the Studio wrote, with every field (`interaction` is left out at 0 and
`clocking` when it is off):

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
  "muted_panels": [
    1,
    3
  ]
}
```

A file written by hand, which leaves out every optional field it does not
change. It opens with the defaults, and its clocking plays the three panels at
one, one and a half and two times the master rate, a third of a cycle apart:

```json
{"format": "simvltanea.composition/2", "seed": 9, "mix": "s3.7.1", "volume": 55, "interaction": 40,
 "clocking": {"mode": "sync", "ratios": ["1", "3/2", "2"], "phases": "even"}}
```

A link with a play mode, saved as a file:

```json
{"format": "simvltanea.composition/4", "seed": 31, "roll": 2, "mode": "magnetic"}
```

A file with seeded clocking: free clocks whose phases and drifts, of at most 1/100,
are drawn from the seed 31:

```json
{"format": "simvltanea.composition/5", "seed": 31, "mix": "s4.0.9",
 "clocking": {"mode": "free", "phases": "seeded", "drift": "seeded", "drift_max": "1/100"}}
```

A version 1 file still opens, as a version 2 record without clocking:

```json
{"format": "simvltanea.composition/1", "seed": 9, "volume": 55}
```

## Canonical bytes

The Studio writes every field, in the order of the table above (except
`interaction` at 0, which it leaves out so files from before #219 keep their bytes,
`clocking` when it is off, and `own_clips` and `mode` when they are `null`), as JSON with
two-space indentation and a final newline. `filter_settings` keys follow their
table's order. The same composition always gives the same bytes, and a written
file read and written again gives the same bytes. A hand-written file may leave
fields out or order them freely; saving it again writes the canonical form.

## Checked on load

A file over 64 KiB, text that is not JSON, or a record that breaks any rule above
is refused. The page stays as it was and says why. Every message begins
`This composition cannot be opened:` and ends with one of these reasons:

| Reason | When |
| --- | --- |
| it is not text. | The file could not be read as text |
| the file is too large. | Over 64 KiB |
| it is not valid JSON. | |
| it is not a composition record. | JSON that is not an object |
| it is not a SIMVLTANEA composition. | `format` missing or not `simvltanea.composition/…` |
| unknown format "…". | `format` with a version that is not a whole number from 1, such as `/0` or `/1.0` |
| it was made by a newer Studio (…). | A later version than this Studio reads |
| unknown field "…". | Any field not in the table; all are named. Also `clocking` in a version 1 file, `own_clips` before version 3 and `mode` before version 4 |
| the name must be text. | |
| the name must be one line of at most 80 characters. | |
| the seed must be a whole number from 0 to 4294967295. | Also when `seed` is missing |
| the roll version must be 1 or 2. | |
| the panels must be a family letter and distinct loop numbers, like s3.7.1. | `mix` malformed or with a repeated loop |
| builtin must be true or false. | |
| evolve must be true or false. | |
| filters must be true or false. | |
| the length must be a whole number of seconds from 1 to 600. | |
| the loop direction must be boomerang or forward. | |
| the filter settings must be a record. | |
| unknown filter setting "…". | |
| the filter setting … is out of range. | Also a `curve` other than `linear` or `smooth` |
| the volume must be a whole number from 0 to 100. | |
| the muted panels must be distinct panel numbers from 1 to 12, in ascending order. | |
| a muted panel is beyond the panel count. | A muted panel past the panels `mix` names |
| the interaction must be a whole number from 0 to 100. | |
| the clocking must be a record. | |
| unknown clocking setting "…". | Also `drift_max` before version 5 |
| the clocking mode must be off, free or sync. | |
| the clocking setting … is out of range. | Also a list of more than 12 values, and `seeded` before version 5 |
| drift_max needs seeded drift. | `drift_max` beside a drift that is not `seeded` |
| sync clocking cannot drift. | A nonzero or seeded `drift` in sync mode |
| panel … would play at rate …, outside 1/16 to 8. | Names the first such panel |
| the own clips must be 1 to 12 distinct fingerprints of 64 hex digits. | `own_clips` not a list, empty, too long, repeated, or with a malformed fingerprint |
| the panels of own clips must be numbered from 0, one per clip, like s0.1.2. | `mix` missing, or not numbering the panels from 0 to one fewer than the clips |
| a composition of own clips cannot play the built-in loops. | `own_clips` with `builtin` set to `true` |
| the play mode must be text. | `mode` neither text nor `null` |
| unknown play mode "…". | `mode` that names no play mode |
| the built-in loops have no play mode. | `mode` with `builtin` set to `true` |
| a composition of own clips has no play mode. | `mode` beside `own_clips` |

## Earlier shapes, and how they open

Every shape an earlier Studio saved still opens. Each one has a fixture under
[`fixtures/compositions/`](../fixtures/compositions) produced by the code that
wrote it. The tests open each one, check that it means what it meant then, and
save it again. Every earlier shape reads as a version 5 record without clocking,
own clips or a play mode, and saving it again writes a version 2 file.

| Shape | Written by | How it opens | Fixture |
| --- | --- | --- | --- |
| Version 1 file, every field | **Download file**, Studio `7374e95` (#186) onward | Version 1 reader; saving again gives the same bytes, except `/1` becomes `/2` | `studio-186-minimal`, `studio-186-full`, `studio-186-authored` |
| Version 1 file with `interaction` | **Download file**, Studio `4f5b10a` (#219) onward | Version 1 reader; a file without it means 0 | `studio-219-interaction` |
| Version 3 file with `own_clips` | **Download file** of a composition of own clips, Studio of #239 onward | Version 3 reader; saving again gives the same bytes | `studio-239-own` |
| Version 4 file with `mode` | **Download file** of a composition with a play mode, Studio of #285 onward | Version 4 reader; saving again gives the same bytes | `studio-285-mode` |
| Version 5 file with seeded clocking | **Download file** of a composition with seeded phases or drift, Studio of #287 onward | Version 5 reader; saving again gives the same bytes | `studio-287-seeded` |
| Version 1 file, fields left out | By hand, as the #186 documentation allows | Version 1 reader with the version 1 defaults; saving again writes the canonical form | `studio-186-sparse` |
| Starting points | `examples/starting-points/` (#197; version 2 since #238) | Version 2 reader; each file saves again to the same bytes | the files themselves |
| Saved in this browser | **Save**, Studio `7374e95` onward: storage key `simvltanea.compositions/1`, a JSON list of records (version 1 until #238, version 2 after, version 3 for own clips from #239, version 4 for a play mode from #285, version 5 for seeded clocking from #287) | Each entry through its version's reader; an entry that fails is left out, never repaired. A Studio before #239 leaves out version 3 entries, one before #285 version 4 entries, and one before #287 version 5 entries | `studio-186-shelf.json` |
| A Studio address | Every Studio: the page's own link (`?seed=…&rv=…&mix=…`) | `compositionFromSearch`, then saved as a file | `studio-links.json`, `studio-219-links.json` |

An address is how Studios before #186 kept a composition. It has its own history:

- A seed without `rv` replays the version 1 roll.
- `rv=2` replays the current roll.
- `mix`, `gen`, `seconds`, `loop`, `evolve`, `fx` and the `fx_…` settings were
  written by the Studio at `9c4edf4`, the oldest commit in this repository.
- `vol`, `mute` and `name` arrived with #186.
- `listen`, which carries `interaction`, arrived with #219.
- `clock`, `cr`, `cycle`, `ratios`, `phases` and `drift`, which carry `clocking`,
  arrived with #238. `clock` is `sync` or `free`; without it the others are ignored.
- `own`, which carries `own_clips` as the fingerprints joined by `.`, arrived
  with #239. It counts only beside a `mix` that numbers the panels from 0, one
  per clip, and without `gen=1`. New records capitalize that mix's family
  initial to mark seed-only framing; lowercase retains the framing of records
  saved before that rule. Otherwise the page reads it as no own clips.
  Lists are separated by commas.
- `mode`, which carries `mode`, arrived with #285. A name that is not a play
  mode, or `mode` beside `gen=1` or own clips, reads as no play mode.
- `phases=seeded`, `drift=seeded` and `dmax`, which carries `drift_max`, arrived
  with #287.

Parameters may come in any order, and values the page would ignore read as their
defaults. The canonical link is described in
[Studio compositions](authoring/STUDIO_COMPOSITIONS.md#what-a-composition-records).

### How the fixtures were made

Apart from the hand-written `studio-186-sparse.simvltanea.json`, the
`studio-186-*` files and the records in `studio-links.json` were made by running
`browser.studio.js` and `browser.presence.js` in Node as they were at `7374e95`
(#186), the first Studio that saved files. The `studio-219-*` fixtures were made
the same way at `4f5b10a` (#219), with `browser.mix.js` as well:

```bash
git show 7374e95:src/simvltanea/browser/browser.studio.js > old/browser.studio.js
git show 7374e95:src/simvltanea/browser/browser.presence.js > old/browser.presence.js
```

The files are the output of that code's `compositionFile`. The saved list is
written through `createCompositionShelf(...).save`. Each link goes through
`compositionFromSearch` and `compositionSearch`. The fixtures are kept byte for
byte and must never be regenerated by a later Studio.

`studio-239-own.simvltanea.json` was made by `compositionFile` of the #239
Studio, with three example fingerprints (the SHA-256 of the texts `clip one`,
`clip two` and `clip three`), not of any real clip.

`studio-285-mode.simvltanea.json` was made by `compositionFile` of the #285
Studio, for the record that `?seed=31&rv=2&mode=magnetic&vol=55` reads as.

`studio-287-seeded.simvltanea.json` was made by `compositionFile` of the #287
Studio, for the record that
`?seed=31&rv=2&mix=s4.0.9&clock=free&phases=seeded&drift=seeded&dmax=1%2F100`
reads as.

The version 1 reader converts a version 1 file by returning it as a version 2
record with no clocking: version 2 only added a field, so nothing else changes.
A version 1 file that names `clocking` is refused as an unknown field, as a
version 1 Studio refuses it.

The version 2 reader converts a version 2 file, and through it a version 1 file,
by returning it as a version 3 record with `own_clips` set to `null`, which
means what every earlier file meant: the built-in loops or the public library.
A file before version 3 that names `own_clips` is refused as an unknown field.

The version 3 reader converts a version 3 file, and through it every earlier
one, by returning it as a version 4 record with `mode` set to `null`, which
means what every earlier file meant: the roll chooses the clips. A file before
version 4 that names `mode` is refused as an unknown field.

The version 4 reader converts a version 4 file, and through it every earlier one,
by returning it as a version 5 record: version 5 only adds seeded clocking, which
no earlier file can hold. A file before version 5 whose clocking says `seeded` is
refused as out of range, and one that names `drift_max` as an unknown clocking
setting, as an earlier Studio refuses them.
