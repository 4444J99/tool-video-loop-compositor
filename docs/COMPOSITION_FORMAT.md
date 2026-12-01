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
version is **2**.

| Version | First written by | Shape |
| --- | --- | --- |
| 1 | The Studio at `7374e95` (#186, 1 December 2026) | Every field below except `clocking` |
| 2 | The Studio that added clocking (#238, 1 December 2026) | This page |

Rules:

- A Studio writes only the current version.
- A Studio reads its own version and every earlier one. Each version has its own
  reader, which checks that version's fields and returns a current record.
- A later version adds a reader for itself. The earlier readers stay, each changed
  only to return the newer shape.
- A file from a later version is refused with the message that a newer Studio
  made it. It is never half-read.
- What an omitted field means is fixed when its version ships. It does not
  follow the Studio's own defaults, so a later Studio with a new roll version or
  piece length never changes what an existing file plays.

## Fields (version 2)

A file is one JSON object. Only `format` and `seed` are required. An omitted
field takes the default below. Version 1 has the same fields without `clocking`,
with the same meanings and defaults.

| Field | Type | Meaning | Limits | Default |
| --- | --- | --- | --- | --- |
| `format` | text | Format and version | Exactly `simvltanea.composition/2` (or `/1` for a version 1 file) | required |
| `name` | text | The composition's name | One line in Unicode NFC, at most 80 characters, no control characters, no leading, trailing or repeated spaces | `""` |
| `seed` | whole number | The roll: family, panel count, loops and strips framing | 0 to 4294967295 | required |
| `roll` | whole number | Which version of the roll the seed names | 1 or 2 | 2 |
| `mix` | text or `null` | Hand edits: the family's initial (`s` strips, `a` authored), then the loops by number, panel by panel | Like `s3.7.1`: 1 to 12 distinct numbers of up to 4 digits | `null` (no hand edits) |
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
| `phases` | list of rationals, or `even` | Where each panel starts in its cycle; `even` starts panel k of n at k/n | 0 to 1 each, 1 not included | `["0"]` |
| `drift` | list of rationals | Free mode only: a small change of each panel's rate; sync refuses any drift but 0 | -1/50 to 1/50 each | `["0"]` |

When `mix` names the panels, every panel's rate must lie from 1/16 to 8, the range a
browser plays. Without `mix`, every panel count up to twelve must. The Studio does
not offer play states' `seeded` phases and drift, or `drift_max`.

The loops in `mix` are numbers in the Studio's own pool: the twelve built-in loops,
or the deployed library's clips in id order. A file names no media, paths,
digests or tags.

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

A version 1 file still opens, as a version 2 record without clocking:

```json
{"format": "simvltanea.composition/1", "seed": 9, "volume": 55}
```

## Canonical bytes

The Studio writes every field, in the order of the table above (except
`interaction` at 0, which it leaves out so files from before #219 keep their bytes,
and `clocking` when it is off), as JSON with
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
| unknown field "…". | Any field not in the table; all are named |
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
| unknown clocking setting "…". | |
| the clocking mode must be off, free or sync. | |
| the clocking setting … is out of range. | Also a list of more than 12 values |
| sync clocking cannot drift. | A nonzero `drift` in sync mode |
| panel … would play at rate …, outside 1/16 to 8. | Names the first such panel |

## Earlier shapes, and how they open

Every shape an earlier Studio saved still opens. Each one has a fixture under
[`fixtures/compositions/`](../fixtures/compositions) produced by the code that
wrote it. The tests open each one, check that it means what it meant then, and
save it again. Every shape reads as a version 2 record without clocking, and
saving it again writes a version 2 file.

| Shape | Written by | How it opens | Fixture |
| --- | --- | --- | --- |
| Version 1 file, every field | **Download file**, Studio `7374e95` (#186) onward | Version 1 reader; saving again gives the same bytes, except `/1` becomes `/2` | `studio-186-minimal`, `studio-186-full`, `studio-186-authored` |
| Version 1 file with `interaction` | **Download file**, Studio `4f5b10a` (#219) onward | Version 1 reader; a file without it means 0 | `studio-219-interaction` |
| Version 1 file, fields left out | By hand, as the #186 documentation allows | Version 1 reader with the version 1 defaults; saving again writes the canonical form | `studio-186-sparse` |
| Starting points | `examples/starting-points/` (#197; version 2 since #238) | Version 2 reader; each file saves again to the same bytes | the files themselves |
| Saved in this browser | **Save**, Studio `7374e95` onward: storage key `simvltanea.compositions/1`, a JSON list of records (version 1 until #238, version 2 after) | Each entry through its version's reader; an entry that fails is left out, never repaired | `studio-186-shelf.json` |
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
  Lists are separated by commas.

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

The version 1 reader converts a version 1 file by returning it as a version 2
record with no clocking: version 2 only added a field, so nothing else changes.
A version 1 file that names `clocking` is refused as an unknown field, as a
version 1 Studio refuses it.
