# Play modes — how the loops play

How a composition plays is configuration, not code. A **play mode** is a saved configuration
with four independent dials: **order**, **path**, **relation** and **timing**. Totally random,
chronological, "oldest meets newest", a round, opposites and gravity are all the same engine
with different values. Named presets are ordinary data, and anyone can add or override them
with a JSON file. [GRAVITY](GRAVITY.md) describes one dial in depth, the relation rule; this
page describes everything else.

Every mode produces the same kind of result: a composition state that uses only the existing
event vocabulary (`reroll` and `swap`) and the existing `ENGINE_VERSION`; the opt-in `encoding.events = cue` adds one
`cue` event and engine 1.2.0 (see [The cue event](#the-cue-event)). A mode chooses
which clip each independent loop shows. It never edits layouts or orientation behaviour, and it leaves each
loop's rate and offset as the layout set them unless the opt-in `clocking` section sets them (see
[Clocking](#clocking-tempo-relationships-between-loops)), so the invariant in [CANON](CANON.md) holds: N
independent loops, presentation-only orientation changes, no filler and no implicit duplication.

| Piece | Location |
| --- | --- |
| Configuration, validation, `describe_parameters()` | `src/simvltanea/authoring/play_config.py` |
| Presets (data table) | `src/simvltanea/authoring/play_presets.py` |
| Eligibility and exclusions | `src/simvltanea/authoring/play_pool.py` |
| Order, paths and the round voice | `play_order.py`, `play_paths.py` beside it |
| Scheduler | `play_engine.py` (integer softmax draws in `play_rng.py`) |
| Encoding into a state, render-segment count and bound | `play_encode.py` |
| Clocking: rates, phases, drift, cycle positions and their display | `play_clock.py` |
| Clock display command | `tools/media/clock_display.py` |
| Affinity between two clips | `gravity_affinity.py` |
| Earlier gravity entry point (a thin wrapper) | `gravity_scheduler.py` |
| Command | `tools/media/play_state.py` |
| Capture-time index (container creation time only) | `tools/media/index_clips.py` |
| Output and root guard | `tools/media/play_guard.py` |
| Keeps the generated tables below equal to the code | `tools/media/play_docs.py` |
| Worked examples (a traced run of every mode on the fixture clips) | `tools/media/play_examples.py` |
| Speed benchmark and budget on a large synthetic library ([PLAY_PERFORMANCE](PLAY_PERFORMANCE.md)) | `tools/media/play_benchmark.py` |

## Quick start

```bash
python3 -m tools.media.play_state --list-modes
python3 -m tools.media.play_state --describe
python3 -m tools.media.play_state --root /path/to/private-root --mode oldest_meets_newest \
  --n 5 --duration 120 --seed 7 --out /path/to/private-root/play-state.json
python3 -m tools.media.play_state --root /path/to/private-root --mode sticky \
  --set relation.strength=-2 --set timing.hold_min=6 --set timing.hold_max=10 --n 4
```

Precedence, lowest to highest: the mode, then `--config FILE`, then each `--set`, then the
shortcut flags (`--seed`, `--anchor`, `--pin`, `--exclude-id`). `--presets-file FILE` adds
modes or replaces built-in ones by name. A bad value fails with a message and writes nothing.

### Strips layouts: 8 to 12 panels

By default the panels are the authored Artifact 001 layouts, which exist for N = 2..7. `--layout-preset`
builds the panels from a strips layout preset instead (a built-in name, `strips`, or the path of a
`simvltanea.layout-preset/1` file): each panel is a cropped window in a mosaic of strips, and N may be
anything the preset accepts, up to 12 for the built-in. In Python the same choice is
`schedule_play(..., layout_preset="strips")`, which cannot be combined with `base_state`.

```bash
python3 -m tools.media.play_state --root /path/to/private-root --mode sticky \
  --layout-preset strips --n 12 --duration 120 --seed 7 --out /path/to/private-root/play-state.json
```

Limits: with a preset, N is 2..12 for the built-in `strips` (a strips layout alone allows N = 1, but a play
state needs at least two loops to relate); a count the preset refuses (13, say) stops with a message naming the
preset's range and writes nothing. Without `--layout-preset`, N stays 2..7 and the output is byte-identical to
earlier versions. The spatial gravity neighbours come from the strips cells (strips that share an edge, in
either orientation; the bleed overlap is presentation only and the cell rectangles abut), the usual render
segment and span limits apply, and the `.play.json` record keeps `layout_preset` so `--config` replays it.

The browser's client compiler reads these states too (issue #61; the paragraph on the in-browser client compiler
below says what it still refuses).

### Replaying a record

`--config` also reads the `.play.json` record of an earlier run (the file labelled
`schema: play-config/v1`, described under `--out` below). It uses the record's inner `config`, and its `n`, `duration_seconds` and `fps`
for whatever the command line leaves out, so this regenerates a state byte for byte from the same
private root:

```bash
python3 -m tools.media.play_state --root /path/to/private-root --out /path/to/play-state.json \
  --config /path/to/play-state.play.json --force
```

The record's configuration is complete, so `--mode` adds nothing; a later `--set`, `--seed`, `--n`,
`--duration` or `--fps` still wins, as for any other config file. A record with another `schema`, with no
`config` object or with an invalid one is refused and nothing is written. The record holds the digest
and count of the eligible clip ids, so when the pool has changed since (clips added, removed or newly
excluded) the command prints `warning: the eligible pool differs from the one in the record` on standard
error and the result is not a replay. The round trip is tested byte for byte for both files
(`test_a_state_regenerated_from_its_own_sidecar_is_byte_identical`).

`--verify-media` makes the command check each clip's size and SHA-256 against its export
receipt (it reads every media file; by default the receipt is trusted). `--exclude-id ID` that
matches no clip is an error; see "Privacy rules".

`--out` writes two files, never one:

| File | What it is for |
| --- | --- |
| `<name>.json` | The composition state: sources, loops, events. This is what `compile_plan` and the offline renderer read (see "What can read a play state" below). It contains opaque clip ids, source paths and digests, and no caption or personal text. |
| `<name>.play.json` | The record of the run (`schema: play-config/v1`): the fully resolved configuration, the seed, the duration, fps and loop count, the digest of the configuration, the count and a digest of the eligible clip ids, the state's digest and its render-segment count. Keep it with the state: the same pool and record reproduce the state byte for byte (see "Replaying a record" below), and it shows what a state was made from. Besides digests and counts, it holds the clip ids named in the configuration (`exclusion.exclude_ids`, `relation.anchors`, `path.pins`), because reproducing the run needs them. It never holds captions, tags or file names, and it never lists the eligible ids. Treat it like the configuration file you passed. |

**Both files are a private artifact: never commit them, never share them.** The clip ids are the Photos
library identifiers and the source paths (`originals/<uuid>/<uuid>.mov`) carry them again, by design (the renderer
needs them), so anyone who holds a state or a record learns which library items it was built from. Where they go
is only guarded against Git trees, not against synced folders such as iCloud or Dropbox, so keep `--out` somewhere
that is not synced or shared. The command ends every successful run with one line saying so (`private: ...`).

Both files go only under `var/work/` or outside every Git working tree. An existing file is
replaced only with `--force`, and a failed run leaves nothing behind (the one exception is a folder swapped for a link between the two writes, below). Source paths in the state
are `originals/<id>/<id><ext>`, relative to the state file, so write the state beside
`originals/` (`--out <root>/play-state.json`) to render or preview it (commands below, under
"What can read a play state").

### Saving and reopening a session

`--save-session <file>` also writes a session playlist: the mode, seed, settings and every clip shown,
in order, by id only. `--open-session <file>` reopens it on the library under `--root`, skipping and
naming any clip that library lacks. See [Session playlists](../authoring/SESSION_PLAYLISTS.md).

### What can read a play state

What works today: Python's `compile_plan` (`simvltanea.browser`) accepts a play state, and the offline renderer
(`render_triptych`) renders it as long as the state needs at most 1,024 render segments (see "The
renderer limit (L8)"). Two command-line previews also read a play state, because both run Python's
`compile_plan` (the in-browser studio compiler is not involved; see below). They stage a `plan.json`, the
verified media and `index.html` / `runtime.js` for `browser.runtime.js`, which only plays the per-loop spans:

```bash
python -m independent_loop_compositor preview --state <state> --output var/work/<name>
python -m simvltanea.browser.browser_runtime --state <state> --output var/work/<name>
```

Both print `{"frames": ..., "loops": ..., "spans": ..., "state_sha256": ...}` and exit 0. Each needs the output
directory to be inside this repository's `var/` (anything else stops with `preview must remain inside the
incubator`), and the state's sources must be `.mp4` files holding 8-bit `yuv420p` H.264: a Photos `.mov`
export is refused with `browser preview currently requires H.264 MP4`, so a state built from `.mov` files
renders offline but does not preview. The preview copies the media into its output directory, so that
directory is as private as the state. The sibling `time-moment-brief` checkout ("shared engine") may be absent:
the command then prints a notice (and writes `shared-engine-unavailable.txt`) and still stages the
preview, which plays without it. Both commands were run against a generated play state with reroll and
swap events and multi-source banks.

To render a state offline, give the renderer an explicit output inside this repository:

```bash
python -m independent_loop_compositor render --state <root>/play-state.json \
    --orientation portrait --output var/work/play-portrait.mp4
```

Without `--output` the renderer writes `<state directory>/<state name>-<orientation>.mp4`, and a state written
beside `originals/` is outside this repository, so the default is refused with `output must remain inside the
incubator`. The renderer, the preview and `play_state` all write under `var/` (git-ignored by `/var/*`;
`var/work/` is the place for private output). The rendered video is as private as the state.

The in-browser client compiler (`src/simvltanea/browser/browser.compiler.js`) also reads a play state. It
compiles the `reroll` and `swap` events and the multi-source banks with seeded selection, and returns the
plan that Python's `compile_plan` returns for the same file, byte for byte (see
[Browser compiler, Play states](../authoring/BROWSER_COMPILER.md#play-states)). A default 10-minute state for
7 loops, about 28,000 events, compiles in under 1 s in Node. A state with every loop pinned (`path.pins`,
one pin per loop) has no events and only one-source banks (`EventsAndBanksTests` in `test_play_modes.py`
checks that shape), and it compiles as before. What the browser still refuses, with a `CompilerError`
("outside the browser compiler subset"): `hold` and `move` events, which play states do not contain. The web
studio builds its states from the videos a visitor picks and has no control that opens a state file, so a page
or tool must pass the play state to the compiler itself. A `cue` state (engine 1.2.0) is refused by the
browser compiler (`unsupported === true`: Python compiles it) until the compiler learns it (see [The cue event](#the-cue-event)).

### Play modes in the browser

[`browser.play.js`](../../src/simvltanea/browser/browser.play.js) is a port of the play engine for the browser
(#285): for a pool of clip records, a mode (a preset name or a full configuration), a seed and a loop count,
`SimvltaneaPlay.schedulePlay` returns the schedule `schedule_play` builds, the same clips in the same order at the
same frames, with the same refusals and messages. It covers every preset `--list-modes` lists, every path shape,
swaps, pins, anchors, both encodings' budgets and clocking (`resolve_clocks`: each loop's ratio, phase, drift,
rate and offset, seeded ones included). It is a classic script with no dependencies (its own synchronous
SHA-256, BigInt where a value can pass 2**53, strings compared by code point), loaded by the Studio and usable in
Node.

The port stops at the schedule: Python then encodes a composition state and can still refuse it for the offline
renderer's span and segment limits; the browser writes no state. Anything it does not port throws
`PlayUnportedError`, naming it, and nothing is approximated: a keyword with non-ASCII letters while the
`keywords` component is weighted (its lower case is Python's `str.lower`), a duration or rational written with `_`
separators, non-ASCII digits or spaces around `/` (some Python versions read these, others do not), a capture time
outside `YYYY-MM-DD[THH:MM[:SS[.ffffff]]][Z|±HH:MM]` (the form `index_clips` writes), and a layout family other
than the authored layouts and the strips preset. JSON numbers are read as JavaScript reads them, so `7` and `7.0`
are one value.

`test_browser_play.py` holds it to Python: about 600 requests (every preset with several seeds, at 2, 3, 4, 5, 7
and 12 loops, over pools at the edges: empty, one clip, exactly N clips, never tagged, every exclusion reason,
more clips than `limits.max_candidates`, and the library pool below, plus every shape and setting no preset
reaches) give the same text in Python, Node and headless Chromium, as do the SHA-256 draws, the softmax, the
sample, the shuffle, validation messages, eligibility and capture times.

The Studio plays a mode over the public library with `watch.html?mode=<name>`
([Browser Studio, Play modes](../authoring/BROWSER_STUDIO.md#play-modes)). A library manifest becomes a pool
through `play_library.library_pool` (the same rule as `libraryRecord` in the port): its published tags (keywords,
mood, shot, palette) and orientation, its duration as decimal text, and, since the manifest is published already
screened and carries no safety section, `exclusion.require_safety_clear` off. `play_library.library_schedule`
is the Python schedule a Studio field plays.

## The four dials

Every behaviour below is reachable by configuration alone. At each change of a loop the engine
works in this order: the **path** proposes candidates, the **relation** scores them against what
is on screen, the **timing** decides when each loop changes, and the **order** is the sequence
the path walks.

### Order: what the clips are ordered by

`order.axis` is `none`, `captured_at`, a numeric local feature (`luma`, `luma_spread`,
`saturation`, `hue`, `motion`, `duration`) or a tag ordinal (`motion_level`, `shot`,
`time_of_day`). `order.direction` reverses it, but only an axis that has values: `none` is a seeded
shuffle with no lowest end, so the direction is ignored there (the ordered shapes refuse axis `none`; the others
accept it). Ties break by clip id, so the order is stable.
A clip without a value on the axis follows `order.missing`: `exclude`, `end` (sorted by id) or
`random` (seeded positions). Random, playlist and follow ignore the order.

`captured_at` comes from `tools/media/index_clips.py`, which reads only the container creation
time of each exported clip with `ffprobe` and writes `analysis/index/<id>.json`. It never reads
or writes location or any other metadata.

### Path: how each loop travels along the order

| Shape | Behaviour |
| --- | --- |
| `random` | Uniform over free clips (or weighted by the relation rule). No immediate repeat, cooldown honoured. |
| `sequential` | Walk forward or backward (`direction`, `step`). At the end: `wrap`, `bounce` or `stop`. `spread` starts loops evenly spaced or all together. |
| `converge` | Loops take the two ends of the order (`groups`, `first_end`) and move toward each other. The meeting point is the middle of the order, `ceil(size / 2)`, for every loop count: the low zone is the first half, the high zone the second. With an odd loop count the end that takes the extra loop still gets only its half of the order (the one exception: with exactly as many clips as loops and `first_end` = `high`, that end needs the room, so the middle moves one place; every clip is on screen then and nothing moves). At the meeting point `on_meet` is `bounce` (reverse and diverge back out), `restart`, `hold` or `stop`. Every loop changes on its own random clock, so the two fronts come within a few clips of each other (the median closest approach is 1 to 4 ranks over eight seeds in the tests), not exactly side by side. |
| `diverge` | Start in the middle and move toward both ends. The two zones are proportional to the loops each end starts, so every loop has about the same room to travel. |
| `pingpong` | Sweep end to end and back. |
| `round` | A canon. Loop 0 follows a base voice (`path.base`, itself any other shape) and loop k plays the same voice `k * delay_beats * beat_seconds` later. `voice: clips` plays identical clips, delayed; `voice: tags` plays the same sequence of tag values on different clips. |
| `playlist` | A shuffled deal that exhausts the pool before any clip repeats. |
| `follow` | Each loop walks from its previous clip to a related one (a per-loop gravity walk). |

`path.window` sets how strictly cursor shapes follow the order. 0 is exactly the next clip;
k chooses among the next k+1 clips using the relation rule, so "chronological but
gravity-flavoured" is `window` above 0 with a positive `relation.strength`.

A `round` with `voice: clips` needs `delay_beats * beat_seconds >= hold` so the same clip is
never on two loops at once; otherwise the configuration is refused with a clear error. The
hold must be a whole number of beats at the chosen fps, and a round requires
`timing.synchronized` with `hold_min == hold_max`. The flag is required but a round's loops are
not simultaneous: see the note under "Settings that have no effect".

A round's base voice must keep moving. A `round` whose base is `sequential` or `diverge` with
`path.wrap = stop`, or `converge` with `path.on_meet = stop` or `hold`, is refused when the
configuration is validated, with a message that names the setting (use `wrap` or `bounce`, or
`bounce` or `restart`). Without this check such a round could work for a short run and fail
on a long one, because a voice that has halted must repeat a clip on several loops. The same
settings remain valid for the ordered shapes themselves.

### Relation: how simultaneous loops relate to each other

`relation.strength` is a signed number from -4 to 4: positive attracts related clips (gravity),
zero is neutral, negative repels (opposites). `relation.weights` holds one signed weight per
affinity component. A positive weight matches that component, a negative weight contrasts it,
so one mode can match colour while contrasting environment (city against nature) or shot size
(near against far). Weights are data, not constants.

Two negatives cancel: a negative `relation.strength` multiplied by a negative weight is attraction, so
`opposites` plus "contrast environment" matches on environment (measured: 1.00 of on-screen pairs in the same
environment, against 0.15 with exactly one negative). The `opposites` preset also only biases the draw toward
unlike clips; it does not pick the least related one (the measured percentile of its picks, and what near-argmin
needs, are in [GRAVITY](GRAVITY.md), "Two negatives, and what \"opposites\" is"). The rule, the components and the
measurements are in [GRAVITY](GRAVITY.md).

### Timing: when each loop changes

`hold_min` and `hold_max` set how long a clip stays (drawn per change, at least 0.25 s),
`stagger` keeps two loops from changing in the same instant, `synchronized` makes all loops
change on the same beat, `cooldown` is a hard minimum before a clip returns (relaxed only when
nothing else is free, never by inventing filler), `recency` and `novelty` are soft pressures
for variety and coverage, and `swap_interval` turns on gravity-driven swaps of two loops'
clips.

### Settings that have no effect

Some settings are accepted everywhere but only read by some shapes. The table below is
generated from a small table in `tools/media/play_docs.py`, and a test changes each listed
setting and compares the generated state byte for byte, so a listed row cannot drift from the
code. The table lists the cases found by changing each setting in turn across the configurations
those tests run; it is not a proof that no other case exists, so a setting that is not listed
may still have no effect somewhere the tests do not look. Nothing is refused or warned about,
because every configuration carries a value for every setting (defaults are always filled in),
so a warning would fire on every configuration.

<!-- BEGIN GENERATED: inert -->
| Where | Settings with no effect | Why |
| --- | --- | --- |
| `path.shape` = `round` with `path.voice` = `clips` (every base) | `timing.cooldown`, `timing.recency`, `timing.recency_window`, `timing.novelty`, `relation.independence`, `relation.adjacency`, `relation.anchors`, `relation.anchor_pull` | The voice is generated once and every loop plays it back unchanged, so nothing is scored (anchors included). The canon replays each clip one delay later on purpose, which a cooldown would contradict. |
| a `round` with `voice` = `clips` whose base is `random` or `playlist` | `relation.strength`, `relation.temperature`, `relation.weights.*` | These bases never score a choice. (A `follow` base uses them, and so does a cursor base once `path.window` is above 0.) |
| `random` and `follow`, and a `round` whose base is `random`, `playlist` or `follow` | `path.window` | These shapes do not look ahead along an order. |
| `follow`, also as the base of a round with `voice` = `clips` | `relation.independence`, `relation.adjacency` | `follow` always relates each loop to its own current clip, which is what an independence of 1 means, and it has no field of other loops to be adjacent in. |
| cursor shapes (`sequential`, `converge`, `diverge`, `pingpong`) and `playlist` with `path.window` = 0, also as the base of a round with `voice` = `clips` (a round with `voice` = `tags` reads all of these) | `relation.strength`, `relation.temperature`, `relation.weights.*`, `relation.independence`, `relation.adjacency`, `relation.anchors`, `relation.anchor_pull`, `timing.recency`, `timing.recency_window`, `timing.novelty` | With window 0 the next clip is taken as it comes and nothing is scored (anchors only attract a scored choice). `timing.cooldown` still skips a clip that is cooling down, except under `playlist` (next row). |
| `timing.synchronized` = true, every shape (a `round` always is) | `timing.stagger` | All loops change on the same frame, so there is nothing to space apart. |
| every `path.shape` except `round` | `path.base`, `path.voice`, `path.tag`, `path.delay_beats`, `path.beat_seconds` | These describe a round's canon and are read only by a `round`. |
| `random`, `playlist` and `follow` | `order.axis`, `order.direction`, `order.missing`, `path.step`, `path.direction`, `path.wrap`, `path.spread`, `path.on_meet`, `path.groups`, `path.first_end` | These shapes do not walk an order, so the order and everything that moves a cursor along it is unused. |
| a `round`, whatever its base and voice | `path.spread`, `path.groups` | A canon has one voice (`play_paths.voice_walkers`): it always starts together and alternates between the two ends, so the start spread and the grouping of loops are not read. |
| a `round` whose base is `random` or `follow` | `path.step`, `path.direction`, `path.wrap`, `path.on_meet`, `path.first_end` | These bases do not walk the order, so nothing that moves a cursor along it is read. (`order.axis` and `order.direction` still shape the order the voice draws from, when the axis is not `none`.) |
| a `round` whose base is `random`, `playlist` or `follow`, with `order.axis` = `none` | `order.direction` | Axis `none` is a seeded shuffle, not an order with a lowest end, so there is nothing to reverse. (The other shapes that accept axis `none` are listed above; the ordered shapes refuse it.) |
| two loops (`n` = 2), every shape | `relation.adjacency` | With two loops each loop's field is the single clip on the other loop. Adjacency only weights the clips of a field against each other, and a swap of the two loops has no third loop to be adjacent to. |
| `converge` and `diverge`, also as the base of a round | `path.direction`, `path.spread` | The two ends are set by `path.groups` and `path.first_end`, not by a travel direction or a start spread. |
| `converge` and `pingpong`, also as the base of a round | `path.wrap` | `converge` ends by `path.on_meet` and `pingpong` always turns round. `sequential` and `diverge` read it. |
| `sequential`, `pingpong` and `diverge`, also as the base of a round | `path.on_meet` | Only `converge` has a meeting point. |
| `sequential` and `pingpong`, also as the base of a round | `path.groups`, `path.first_end` | Only `converge` and `diverge` split the loops between the two ends. |
| `playlist` at any `path.window`, window 0 or above | `timing.cooldown` | A playlist plays its order as it comes: a clip is never skipped because it is cooling down. (The cursor shapes do skip it, and a `round` with `voice` = `clips` ignores it in every base, first row.) |
| `clocking.mode` = `off` (the default), every shape | `clocking.master_rate`, `clocking.cycle_seconds`, `clocking.ratios`, `clocking.phases`, `clocking.drift`, `clocking.drift_max` | Off leaves every loop on its layout's clock, so nothing else in the section is read. |
| `clocking.mode` = `free` or `sync` with every `clocking.phases` value 0 | `clocking.cycle_seconds` | A phase is a fraction of the cycle, so with every phase 0 each loop starts at the start of its clock whatever the cycle length. The cycle still sets the clock display and the realignment interval. |
| `clocking.drift` given as values rather than `seeded`, and every `sync` | `clocking.drift_max` | Only a seeded drift is drawn between the bounds; `sync` refuses any drift but 0. |

`timing.synchronized` means two things. In every shape but `round`, all loops change on the same frame and `timing.stagger` is not used. A `round` requires it to be true, but its loops are never simultaneous: loop k plays loop 0's voice `k * delay_beats` beats later (`k * delay_beats * beat_seconds` seconds), every change on the shared beat grid. With the shipped rounds (delay 3 beats of 2 s, hold 4 s) loop 2 therefore changes 2 s off loop 1. For a `round` the flag has no other effect.
<!-- END GENERATED: inert -->

## Parameter reference

The tables in this section are generated from `describe_parameters()` by
`python3 -m tools.media.play_docs --write`, and a test fails when they differ from the code.
`python3 -m tools.media.play_state --describe --json` prints the same metadata for a UI.

<!-- BEGIN GENERATED: parameters -->
### `order`

| Parameter | Values | Default | Effect |
| --- | --- | --- | --- |
| `order.axis` | one of `none`, `captured_at`, `luma`, `luma_spread`, `saturation`, `hue`, `motion`, `duration`, `motion_level`, `shot`, `time_of_day` | `none` | What the clips are ordered by: none, capture time, a numeric local feature, or a tag ordinal. Ignored by the random, playlist and follow shapes. |
| `order.direction` | one of `ascending`, `descending` | `ascending` | ascending puts the lowest value (oldest) first; descending reverses the order; ignored when the axis is none, which is a seeded shuffle. Ties always break by clip id. |
| `order.missing` | one of `exclude`, `end`, `random` | `exclude` | Clips without a value on the axis: exclude them, put them at the end (sorted by id), or insert them at seeded random positions. |

### `path`

| Parameter | Values | Default | Effect |
| --- | --- | --- | --- |
| `path.shape` | one of `random`, `sequential`, `converge`, `diverge`, `pingpong`, `round`, `playlist`, `follow` | `random` | How each loop travels along the order. random: uniform (or relation-weighted) over free clips. sequential: walk the order. converge: loops start at the two ends and move toward each other. diverge: start in the middle, move toward both ends. pingpong: sweep end to end and back. round: a canon (loop k plays loop 0's voice k*delay_beats beats later). playlist: shuffled deal that exhausts the pool before any repeat. follow: each loop walks from its previous clip to a related one. |
| `path.direction` | one of `forward`, `backward` | `forward` | sequential/pingpong: travel along the order (forward) or against it (backward). |
| `path.step` | integer 1 to 50 | 1 | Positions advanced per change (sequential, pingpong, converge, diverge). |
| `path.wrap` | one of `wrap`, `bounce`, `stop` | `wrap` | At the end of the order (sequential) or of the outward travel (diverge): wrap jumps back to the start, bounce reverses, stop leaves the loop on its last clip. |
| `path.spread` | one of `even`, `together` | `even` | sequential/pingpong start positions: even = evenly spaced along the order, together = side by side at the start. Not read by a round (its single voice always starts together). |
| `path.on_meet` | one of `bounce`, `restart`, `hold`, `stop` | `bounce` | converge, when a loop reaches the meeting point: bounce = reverse and diverge back out, restart = jump back to its end, hold = that loop keeps its clip, stop = every loop freezes at the first meeting. |
| `path.groups` | one of `alternate`, `halves` | `alternate` | converge/diverge: how loops split between the two ends. alternate = loops take the ends in turn; halves = the first half takes one end, the rest the other. Not read by a round (its single voice alternates between the ends). |
| `path.first_end` | one of `low`, `high` | `low` | converge/diverge: the end (low = oldest/first, high = newest/last) that loop 0 takes; with an odd loop count that end gets the extra loop. |
| `path.window` | integer 0 to 100 | 0 | Cursor shapes and playlist: 0 = exactly the next clip; k = choose among the next k+1 clips with the relation rule (chronological but gravity-flavoured). Ignored by random and follow, and by a round whose base is random, playlist or follow. |
| `path.base` | one of `random`, `sequential`, `converge`, `diverge`, `pingpong`, `playlist`, `follow` | `sequential` | round only: the path shape of the base voice that loop 0 follows. |
| `path.voice` | one of `clips`, `tags` | `clips` | round only: clips = every loop plays the same clips, delayed (needs delay_beats*beat_seconds >= hold); tags = every loop plays the same sequence of tag values on different clips. |
| `path.tag` | one of `shot`, `time_of_day`, `motion_level`, `environment`, `setting` | `shot` | round with voice=tags: which single-valued tag forms the voice. |
| `path.delay_beats` | integer 1 to 64 | 2 | round: loop k starts the voice k*delay_beats beats after loop 0. |
| `path.beat_seconds` | number 0.25 to 3600 | 2 | round: length of a beat in seconds; the hold must be a whole number of beats and every change lands on the beat grid. |
| `path.pins` | list of [loop, clip] pairs | none | [loop id, clip id] pairs: that loop never changes. One pin per loop. |

### `relation`

| Parameter | Values | Default | Effect |
| --- | --- | --- | --- |
| `relation.strength` | number -4 to 4 | 2.5 | Signed pull between simultaneous loops: positive attracts related clips (gravity), 0 is neutral, negative repels (opposites). Only used where a choice is scored; see "Settings that have no effect" in PLAY_MODES.md. |
| `relation.temperature` | number 0.1 to 4 | 1 | Divides every score; higher means more random. |
| `relation.independence` | number 0 to 1 | 0.25 | 0 = attend to the whole field of other loops; 1 = each loop only relates to the clip it is showing when the pick is made (the one being replaced). Ignored by the follow shape (which always relates each loop that way) and wherever no choice is scored. |
| `relation.adjacency` | number 0 to 1 | 0.5 | Extra weight for spatially neighbouring cells (both orientations averaged). Ignored by the follow shape and wherever no choice is scored. |
| `relation.anchors` | list of clip ids | none | Clip ids that attract the whole field. Anchors only attract: anchor_pull is 0 to 2 and never negative, so an anchor cannot repel. At most 10,000 ids. |
| `relation.anchor_pull` | number 0 to 2 | 0 | Strength of the anchor term; 0 turns anchors off. |
| `relation.weights.subjects` | number -1 to 1 | 0.22 | Signed weight of the subjects component: positive matches it, negative contrasts it, 0 ignores it. |
| `relation.weights.keywords` | number -1 to 1 | 0.1 | Signed weight of the keywords component: positive matches it, negative contrasts it, 0 ignores it. |
| `relation.weights.context` | number -1 to 1 | 0.14 | Signed weight of the context component: positive matches it, negative contrasts it, 0 ignores it. |
| `relation.weights.mood` | number -1 to 1 | 0.1 | Signed weight of the mood component: positive matches it, negative contrasts it, 0 ignores it. |
| `relation.weights.color` | number -1 to 1 | 0.16 | Signed weight of the color component: positive matches it, negative contrasts it, 0 ignores it. |
| `relation.weights.tone` | number -1 to 1 | 0.1 | Signed weight of the tone component: positive matches it, negative contrasts it, 0 ignores it. |
| `relation.weights.motion` | number -1 to 1 | 0.1 | Signed weight of the motion component: positive matches it, negative contrasts it, 0 ignores it. |
| `relation.weights.framing` | number -1 to 1 | 0.08 | Signed weight of the framing component: positive matches it, negative contrasts it, 0 ignores it. |
| `relation.weights.environment` | number -1 to 1 | 0 | Signed weight of the environment component: positive matches it, negative contrasts it, 0 ignores it. |
| `relation.weights.shot` | number -1 to 1 | 0 | Signed weight of the shot component: positive matches it, negative contrasts it, 0 ignores it. |
| `relation.weights.orientation` | number -1 to 1 | 0 | Signed weight of the orientation component: positive matches it, negative contrasts it, 0 ignores it. |

### `timing`

| Parameter | Values | Default | Effect |
| --- | --- | --- | --- |
| `timing.hold_min` | number 0.25 to 3600 | 4 | Shortest stay of a clip on a loop, seconds. |
| `timing.hold_max` | number 0.25 to 3600 | 12 | Longest stay, seconds (>= hold_min); drawn per change. |
| `timing.stagger` | number 0 to 3600 | 0.5 | Minimum seconds between any two loops' changes (not used when synchronized). |
| `timing.synchronized` | true or false | false | All loops change together on the same frame (stagger is not used). A round requires true but is not simultaneous: loop k changes k * delay_beats beats after loop 0, every change on the shared beat grid, and the flag has no other effect there. |
| `timing.cooldown` | number 0 to 1e+06 | 30 | Hard minimum seconds before a clip may return; relaxed only when no other clip is free. Not used by the playlist shape (at any window), nor by a round with voice clips (the canon replays each clip on purpose). |
| `timing.recency` | number 0 to 2 | 0.6 | Soft penalty for recently shown clips. Only used where a choice is scored; not by a round with voice clips, nor by cursor shapes and playlist with window 0. |
| `timing.recency_window` | number 0.25 to 1e+06 | 120 | Seconds over which the recency penalty fades (unused wherever recency is). |
| `timing.novelty` | number 0 to 2 | 0.6 | Pressure toward under-shown clips (coverage). Only used where a choice is scored; not by a round with voice clips, nor by cursor shapes and playlist with window 0. |
| `timing.swap_interval` | number 0 to 1e+06 (0 or at least 0.25) | 0 | Seconds between gravity-driven swaps of two loops' clips; 0 = off (otherwise at least 0.25). Not available for ordered shapes. |

### `exclusion`

| Parameter | Values | Default | Effect |
| --- | --- | --- | --- |
| `exclusion.require_safety_clear` | true or false | true | Clips need safety verdict 'clear' and no pending review; a record the tagger refused (an error code or needs_review) is excluded too. A clip with no safety verdict at all (never tagged) is excluded under either untagged_policy. |
| `exclusion.exclude_privacy_flags` | list of `readable_text`, `license_plate`, `document_or_screen`, `location_identifiable` | `document_or_screen`, `license_plate`, `location_identifiable`, `readable_text` | Privacy flags that exclude a clip. A listed flag that is present but malformed (not a bool, number or short string) excludes the clip under either untagged_policy; a missing one follows untagged_policy. |
| `exclusion.exclude_minors` | true or false | true | Exclude clips where a minor is apparent. A malformed minors flag excludes the clip under either untagged_policy; a missing one follows untagged_policy. |
| `exclusion.max_sharing_sensitivity` | one of `low`, `moderate`, `high` | `moderate` | Clips rated above this are excluded. |
| `exclusion.untagged_policy` | one of `allow`, `exclude` | `allow` | What is done with what is UNKNOWN about a clip that carries a clear safety verdict: a missing or null sharing rating, a missing privacy flag, a missing minors flag. allow keeps the clip, exclude drops it. It also decides never-tagged clips when require_safety_clear is off; with require_safety_clear on, a clip with no safety verdict is excluded under either value. |
| `exclusion.exclude_ids` | list of clip ids | none | Clip ids that are never shown (letter case is ignored; byte-identical copies under other ids are excluded too). An id that matches no clip in the pool is counted and warned about, and is an error when given with --exclude-id. At most 10,000 ids. |

### `encoding`

| Parameter | Values | Default | Effect |
| --- | --- | --- | --- |
| `encoding.events` | one of `reroll`, `cue` | `reroll` | How a clip change is written into the state. reroll: a run of reroll events searched until the engine's hash lands on the clip (engine 1.0.0, readable by every engine). cue: one cue event that pins the loop to the clip (engine 1.2.0, about one event per change instead of about one per bank clip; a reader that does not know 1.2.0 refuses the state). |

### `clocking`

| Parameter | Values | Default | Effect |
| --- | --- | --- | --- |
| `clocking.mode` | one of `off`, `free`, `sync` | `off` | How the loops' clocks relate. off: every loop keeps the clock of its layout (the state is byte-identical to one made without this section). free: each loop runs at master_rate x ratio x (1 + drift), so a nonzero drift lets loops slowly slide against each other. sync: each loop runs at exactly master_rate x ratio, drift must be 0, and the whole field returns to its starting phases at a fixed interval. |
| `clocking.master_rate` | rational 1/16 to 8 | `1` | Playback rate of the master clock (1 = real time). A loop's rate is master_rate times its ratio, and every rate must stay in the renderer's range: above 0 and at most 8. |
| `clocking.cycle_seconds` | rational 1/4 to 3600 | `4` | Length of one master cycle, in seconds of wall time. A loop with ratio r completes r cycles per master cycle (r x (1 + drift) in free mode), and a phase is a fraction of the cycle. It moves footage only through the phases, so with every phase 0 it changes the clock display and the realignment interval, not the state. |
| `clocking.ratios` | list of rationals 1/16 to 8 | `1` | Each loop's rate as a ratio of the master, as rationals such as 3/2. Read in panel order and repeated when shorter than the loop count, so one value sets every loop alike. |
| `clocking.phases` | list of rationals 0 up to (not including) 1, or `even`, or `seeded` | `0` | Where each loop starts in its cycle, a fraction from 0 up to but not including 1 (read in panel order and repeated like ratios). even: loop k of n starts at k/n. seeded: each loop's phase is drawn from the seed in steps of 1/1000. |
| `clocking.drift` | list of rationals -1/50 to 1/50, or `seeded` | `0` | free only: a small signed deviation of each loop's rate, -1/50 to 1/50 (read in panel order and repeated like ratios); rate = master_rate x ratio x (1 + drift). seeded: each loop's drift is drawn from the seed between -drift_max and drift_max. sync refuses any drift but 0. |
| `clocking.drift_max` | rational 1/1000 to 1/50 | `1/200` | Bound of a seeded drift (clocking.drift = seeded): each loop draws its drift from -drift_max to drift_max in steps of drift_max/1000. Not read otherwise. |

### `limits`

| Parameter | Values | Default | Effect |
| --- | --- | --- | --- |
| `limits.max_events` | integer 100 to 1000000 | 150000 | Refuse a request whose estimated event count exceeds this (the repository's validate_state grows super-linearly with events). |
| `limits.max_candidates` | integer 8 to 5000 | 400 | At most this many candidates are scored per change; a larger free pool is sampled deterministically by a seeded draw. |
| `limits.max_score_ops` | integer 10000 to 10000000000 | 30000000 | Refuse a request whose estimated scheduling work (changes x candidates x loops affinity lookups) exceeds this. |
| `limits.max_render_segments` | integer 1 to 1024 | 1024 | Your own render-segment limit, which can only be LOWER than the offline renderer's fixed limit of 1024 (composition.MAX_SEGMENTS). Whether a state is renderable is always judged against the renderer's limit; this value only decides when refuse_unrenderable refuses and when the command warns that you are over your own limit. |
| `limits.refuse_unrenderable` | true or false | false | Refuse (instead of warn) a state that needs more render segments than max_render_segments (at most the renderer's limit). The default keeps long states: they are still written and still compile with compile_plan, but the offline renderer will not render them. |

### `seed`

| Parameter | Values | Default | Effect |
| --- | --- | --- | --- |
| `seed` | integer or string | 0 | Integer (within +/-(2**53 - 1), so JSON keeps it exact) or string; identical (pool, seed, config) give a byte-identical state. |
<!-- END GENERATED: parameters -->

## Presets

A preset is a complete configuration saved under a name. The starting values of every setting
are exactly `sticky`. The table is generated from the preset table.

<!-- BEGIN GENERATED: presets -->
| Preset | What it does |
| --- | --- |
| `random` | Totally random: uniform over free clips, no immediate repeat, cooldown honoured. |
| `chronological` | Oldest to newest by capture time; loops start evenly spaced along the timeline and wrap. |
| `reverse_chronological` | Newest to oldest by capture time. |
| `oldest_meets_newest` | Loops alternate between the oldest and newest ends and move toward each other, meet at the middle of the order (for any loop count), then bounce back out. |
| `newest_meets_oldest` | The same, with loop 0 starting at the newest end (an odd loop count gives that end the extra loop). |
| `round_clips` | A round (canon) in time: loop 0 walks the timeline and each later loop plays the same clips 3 beats (6 s) after the one before. Nothing in it is random, so every seed shows the same clips. |
| `round_tags` | A round of tags: every loop plays the same sequence of shot sizes, each loop on different clips of that size. |
| `opposites` | Repel: clips unlike what is already on screen are favoured (negative strength). It tilts the odds toward unlike clips; it does not choose the least related one (see GRAVITY.md). |
| `city_vs_nature` | Match colour and tone but contrast environment: urban beside nature. |
| `near_vs_far` | Contrast shot size: close-ups beside wide shots, everything else neutral. |
| `drift` | Mild gravity: related clips are slightly favoured (about 1.3 times uniform at N=5). |
| `sticky` | Gravity: related clips tend to appear together (about 2.5 times uniform at N=5). The starting values of every setting. |
| `magnetic` | Strong gravity: tight clusters of related clips (about 4.8 times uniform at N=5). |
| `calm_to_intense` | Ordered by measured motion, calm to intense and back (bounce), gravity-flavoured over a window of 5 clips. |
| `dark_to_light` | Ordered by luma, dark to light, loops side by side, gravity-flavoured over 5 clips. |
| `rainbow` | Ordered by hue around the colour wheel, loops side by side, wrapping. |
| `polyrhythm` | Locked clocks (clocking sync): the loops play at 1, 3/2 and 2 times the master in turn and start evenly spaced through a 4 s cycle, so the whole field comes back to its starting phases every 8 s. The clips are chosen as in sticky. |
| `phasing` | Drifting clocks (clocking free): every loop plays at the master rate and starts in unison, but each is detuned by a seeded drift of at most 1/100, so the loops slide slowly out of phase with one another. The clips are chosen as in sticky. |
<!-- END GENERATED: presets -->

### The owner's examples

| Example | Preset | Evidence that it behaves as described |
| --- | --- | --- |
| Totally random | `random` | `test_totally_random_has_no_order_and_covers_the_pool`: no rank correlation between time and luma, most of the pool shown. |
| Chronological order | `chronological` (and `reverse_chronological`) | `test_chronological_runs_oldest_to_newest_and_reverse_runs_the_other_way`: capture time strictly increasing (decreasing) on every loop. |
| The oldest with the newest, meeting in the middle | `oldest_meets_newest` (and `newest_meets_oldest`) | `test_oldest_meets_newest_in_the_middle`: two loops over 600 s start at the two ends, close in to within 4 clips at the middle of the order, and bounce back out. `test_the_two_fronts_meet_in_the_middle_for_every_loop_count_odd_or_even`: for 2, 3, 4, 5 and 7 loops, over eight seeds with the preset's own random holds, the median closest approach of the two fronts is at most 4 ranks and the turn is exactly at the middle. `test_every_walker_starts_inside_its_zone_whatever_the_order_size_loop_count_and_end`: no walker of the converge or diverge shape starts outside its zone, for any order size and loop count. |
| A round, like in classical music | `round_clips` and `round_tags` | `test_a_round_of_clips_is_an_exact_canon` and `test_a_round_of_tags_repeats_the_shot_sequence_on_different_clips`: loop k's sequence equals loop 0's shifted by k delays. |
| Opposites | `opposites` | `test_positive_strength_raises_and_negative_lowers_on_screen_affinity_against_random`: mean on-screen affinity below the random baseline. |
| City against nature | `city_vs_nature` | `test_city_against_nature_shows_different_environments_far_more_than_random`. |
| Near against far | `near_vs_far` | `test_near_against_far_shows_different_shot_sizes_more_than_random`. |
| Far apart in a feature, in order | `calm_to_intense`, `dark_to_light`, `rainbow` | `test_calm_to_intense_dark_to_light_and_rainbow_follow_their_axes`. |

All of these tests are in `src/simvltanea/authoring/test_play_examples.py` and
`test_play_modes.py`, on a synthetic pool only. The thresholds are conservative.

To make your own, write a JSON file shaped `{"name": {"description": "...", "config": {...}}}`
holding only the values that differ from the starting values, and pass it with
`--presets-file`. A name that matches a built-in preset replaces it for that run.

## Clocking: tempo relationships between loops

Every loop has its own clock, `local = offset + seconds * rate` (`composition.local_time`). What a loop shows at
that moment is its clip at `local` modulo the clip length, so the rate is how fast its footage plays and the offset
is where it starts. Without clocking those clocks come from the layout: the authored layouts give loop k a
slightly faster rate than loop k - 1 (1, 107/100, 57/50, ...) and a later offset, so the loops slide apart with no
stated relationship. The `clocking` section states the relationship instead, as a small set of settings that
combine: each loop's rate as a ratio of a master, where in its cycle it starts, an optional slow drift, and whether
the clocks are locked (`sync`) or free (`free`). It is part of the play configuration, so it is chosen by a preset,
`--config` or `--set` like every other setting and is saved with the composition.

### The settings

| Setting | What it means |
| --- | --- |
| `clocking.mode` | `off` (the default) leaves every loop on its layout's clock and changes nothing. `free` and `sync` set each loop's rate and offset from the settings below. |
| `clocking.master_rate` | The rate of a loop whose ratio is 1 (1 = real time). |
| `clocking.cycle_seconds` | The master cycle, in seconds of wall time. A loop's cycle is `cycle_seconds * master_rate` seconds of its own clock. |
| `clocking.ratios` | Each loop's rate as a ratio of the master: a loop with ratio r completes r cycles per master cycle. |
| `clocking.phases` | Where each loop starts in its cycle, from 0 up to but not including 1; `even` puts loop k of n at k/n, `seeded` draws each phase from the seed. |
| `clocking.drift` | `free` only: each loop's small signed rate deviation, at most 1/50 either way; `seeded` draws it from the seed within `clocking.drift_max`. |
| `clocking.drift_max` | The bound of a seeded drift, from 1/1000 to 1/50 (default 1/200). |

The per-loop lists are read in panel order and repeat when they are shorter than the loop count, so one value sets
every loop alike and `["1", "3/2"]` alternates over any number of loops. Values are exact rationals written as
text (`"3/2"`, `"0.25"`) or numbers, with denominators of at most 1000. With `--set` a list is JSON and a keyword is
bare: `--set 'clocking.ratios=["1","3/2","2"]'`, `--set clocking.phases=even`, `--set clocking.master_rate=3/4`.

```text
cycle      = cycle_seconds * master_rate                 seconds of a loop's own clock
rate_k     = master_rate * ratio_k                       sync
rate_k     = master_rate * ratio_k * (1 + drift_k)       free
offset_k   = phase_k * cycle
position_k = phase_k + t * rate_k / cycle                 cycles completed after t seconds of wall time
```

Loop k is in cycle `floor(position_k)`, at the fraction `position_k - floor(position_k)` of it. A rate must stay
in the renderer's range, above 0 and at most 8 (`composition.validate_state`): a combination that leaves it is
refused before anything is built, with a message naming the loop, its rate and the settings that make it.

### Sync and free

`sync` locks the clocks. Every rate is exactly `master_rate * ratio`, so the field is periodic: after a whole number
of master cycles every loop is back at the phase it started at, all at once. That interval is the smallest
`t > 0` at which every `t * rate_k / cycle` is a whole number; for ratios 1, 3/2 and 2 over a 4 s cycle it is 8 s
(two master cycles, because 3/2 needs two). `sync` refuses any drift but 0, since a drifting clock is not locked.

`free` lets each clock run on its own: rate `master_rate * ratio * (1 + drift)`. With drift 0 it is the same
arithmetic as `sync`; with a small drift the loops slide slowly against one another, like two players at almost
the same tempo, and the field comes back to its starting phases only after a very long time (about 4.6 days in the
worked example below). A seeded drift is `drift_max * k / 1000` for a whole k from -1000 to 1000 drawn from the seed, and a seeded
phase is `k / 1000`, so they are exact and the same seed gives the same clocks. A drifting rate whose exact value
needs a denominator above one million is rounded to the nearest millionth, half up, so that it stays inside the
state's rational format; no other value is rounded.

### What clocking changes, and what it does not

- Only the loops' `rate` and `offset` in the state. The clips shown, their order and every change frame are the
  same as without clocking (the schedule never reads a clock), the events and the engine version are unchanged,
  and the state is read by `compile_plan`, the browser compiler and the renderer like any other.
- `clocking.mode` = `off` writes exactly the state it wrote before the section existed, byte for byte, and a
  configuration whose `clocking` section is all starting values has the configuration digest it had then, so earlier
  `.play.json` records and session playlists still match their configurations.
- A faster loop reaches the end of its clip more often (every `clip length / rate` seconds), and each of those is a
  render segment and a browser span. The counts and the limits in "Guarantees" and "The renderer limit (L8)" are
  computed on the clocked state, so they stay exact; the segment table there assumes the layout's own rates.
- The `.play.json` record holds the whole resolved `clocking` section in its `config`, with the seed, so the record
  replays the same clocks byte for byte (`test_a_clocked_state_regenerated_from_its_record_is_byte_identical`), and a
  session playlist reopens with them (`test_a_clocked_session_reopens_with_the_same_clocks`). The command prints
  one line about the clocks when clocking is on.

### Worked example: a polyrhythm in sync

Three loops on a 4 s master cycle at ratios 1, 3/2 and 2, starting at phases 0, 1/4 and 1/2 of their cycles. The
table and the displays below are generated from the code (`play_clock` on the authored three-loop layout with its
3 s placeholder clips), so they cannot drift from it.

<!-- BEGIN GENERATED: clocking-sync -->
Settings: `clocking.mode` = `sync`, `clocking.cycle_seconds` = `4`, `clocking.ratios` = `1, 3/2, 2`, `clocking.phases` = `0, 1/4, 1/2`.

| Loop | Ratio | Phase | Rate | Offset (local seconds) | One cycle lasts |
| --- | --- | --- | --- | --- | --- |
| `loop-1` | 1 | 0 | 1 | 0 | 4 s |
| `loop-2` | 3/2 | 1/4 | 3/2 | 1 | 2.667 s |
| `loop-3` | 2 | 1/2 | 2 | 2 | 2 s |

```text
t = 0 s (frame 0 of 14400 at 24 fps); clocking sync: master cycle 4 s, master rate 1, all loops back at their starting phases every 8 s
loop    rate  ratio  cycle  position in cycle   phase  next cycle in  position in clip         clip wraps in
loop-1  1     1      0      [................]  0      4 s            [................] 0     3 s
loop-2  3/2   3/2    0      [####............]  1/4    2 s            [#####...........] 0.33  1.333 s
loop-3  2     2      0      [########........]  1/2    1 s            [##########......] 0.67  0.5 s

t = 2.5 s (frame 60 of 14400 at 24 fps); clocking sync: master cycle 4 s, master rate 1, all loops back at their starting phases every 8 s
loop    rate  ratio  cycle  position in cycle   phase  next cycle in  position in clip         clip wraps in
loop-1  1     1      0      [##########......]  5/8    1.5 s          [#############...] 0.83  0.5 s
loop-2  3/2   3/2    1      [###.............]  3/16   2.167 s        [#########.......] 0.58  0.833 s
loop-3  2     2      1      [############....]  3/4    0.5 s          [#####...........] 0.33  1 s

t = 8 s (frame 192 of 14400 at 24 fps); clocking sync: master cycle 4 s, master rate 1, all loops back at their starting phases every 8 s
loop    rate  ratio  cycle  position in cycle   phase  next cycle in  position in clip         clip wraps in
loop-1  1     1      2      [................]  0      4 s            [##########......] 0.67  1 s
loop-2  3/2   3/2    3      [####............]  1/4    2 s            [#####...........] 0.33  1.333 s
loop-3  2     2      4      [########........]  1/2    1 s            [................] 0     1.5 s
```
<!-- END GENERATED: clocking-sync -->

Reading the display at t = 2.5 s: `loop-2` runs at 3/2, so its clock has advanced `2.5 * 3/2 = 3.75` s past its
offset of 1 s (a quarter of its 4 s cycle) to 4.75 s. That is one whole cycle and 0.75 s into the next, the phase
3/16, and the next cycle begins after `(4 - 0.75) / (3/2)`, about 2.167 s of wall time. `loop-1` is at 2.5 of its
4 s, the phase 5/8, and `loop-3`, at rate 2, is at `2 + 2.5 * 2 = 7` s, the phase 3/4 of its second cycle. At
t = 8 s every loop is back at the phase it started at, as the header's "every 8 s" says. The `polyrhythm` preset is
this relationship with phases `even` (a third of a cycle apart).

### Worked example: phasing in free

Three loops at the same master rate, starting in unison, each detuned by a seeded drift of at most 1/100 (seed 7).
After one minute `loop-1`, the slowest, is still finishing its 15th cycle while the other two have begun their
16th. After ten minutes `loop-1` is 149 and 503/2000 cycles in and `loop-2`, the fastest, 150 and 201/250: they
have slid more than one and a half cycles apart, about 6 s of footage, without any loop ever jumping. They come
back into unison only after the interval the header gives. The `phasing` preset is this relationship.

<!-- BEGIN GENERATED: clocking-free -->
Settings: `clocking.mode` = `free`, `clocking.ratios` = `1`, `clocking.phases` = `0`, `clocking.drift` = `seeded`, `clocking.drift_max` = `1/100`, seed 7.

| Loop | Ratio | Phase | Drift | Rate | Offset (local seconds) | One cycle lasts |
| --- | --- | --- | --- | --- | --- | --- |
| `loop-1` | 1 | 0 | -499/100000 | 99501/100000 | 0 | 4.02 s |
| `loop-2` | 1 | 0 | 67/12500 | 12567/12500 | 0 | 3.979 s |
| `loop-3` | 1 | 0 | 189/50000 | 50189/50000 | 0 | 3.985 s |

```text
t = 0 s (frame 0 of 14400 at 24 fps); clocking free: master cycle 4 s, master rate 1, all loops back at their starting phases every 400000 s, about 4.6 days
loop    rate          ratio         cycle  position in cycle   phase  next cycle in  position in clip      clip wraps in
loop-1  99501/100000  99501/100000  0      [................]  0      4.02 s         [................] 0  3.015 s
loop-2  12567/12500   12567/12500   0      [................]  0      3.979 s        [................] 0  2.984 s
loop-3  50189/50000   50189/50000   0      [................]  0      3.985 s        [................] 0  2.989 s

t = 60 s (frame 1440 of 14400 at 24 fps); clocking free: master cycle 4 s, master rate 1, all loops back at their starting phases every 400000 s, about 4.6 days
loop    rate          ratio         cycle  position in cycle   phase        next cycle in  position in clip         clip wraps in
loop-1  99501/100000  99501/100000  14     [##############..]  18503/20000  0.301 s        [##############..] 0.9   0.301 s
loop-2  12567/12500   12567/12500   15     [#...............]  201/2500     3.659 s        [#...............] 0.11  2.664 s
loop-3  50189/50000   50189/50000   15     [................]  567/10000    3.759 s        [#...............] 0.08  2.763 s

t = 600 s (frame 14400 of 14400 at 24 fps); clocking free: master cycle 4 s, master rate 1, all loops back at their starting phases every 400000 s, about 4.6 days
loop    rate          ratio         cycle  position in cycle   phase     next cycle in  position in clip         clip wraps in
loop-1  99501/100000  99501/100000  149    [####............]  503/2000  3.009 s        [................] 0     3.009 s
loop-2  12567/12500   12567/12500   150    [############....]  201/250   0.78 s         [#...............] 0.07  2.769 s
loop-3  50189/50000   50189/50000   150    [#########.......]  567/1000  1.725 s        [############....] 0.76  0.729 s
```
<!-- END GENERATED: clocking-free -->

### Showing where each loop is

```bash
python3 -m tools.media.clock_display /path/to/play-state.json --at 0 --at 2.5 --at 8
python3 -m tools.media.clock_display /path/to/play-state.json --at 12 --width 40
python3 -m tools.media.clock_display /path/to/play-state.json --at 5/2 --json
```

The command reads a state and the `.play.json` record beside it (`--record PATH` names another, `--no-record`
ignores it). The record must be the one written with that state (its `state_sha256` is checked), and its
`clocking` section says what a cycle is; without a record, or with clocking off, each loop is shown in its clip
only. Each `--at` (seconds as `12`, `2.5` or `5/2`, rounded half up to a frame) prints one display: per loop its
rate, ratio, completed cycles, a bar and the exact fraction of its current cycle and the seconds to its next one,
then a bar of its place in the clip it shows and the seconds until that clip wraps. `--json` prints the same
positions as exact rationals. It prints loop ids only, never a clip id or a file name, and the same files and
options always print the same text. In Python, `play_clock.cycle_positions(state, frame, clocking)` returns the
positions and `play_clock.clock_display` the text; both read the state as it plays, events included.

## Worked examples

Each mode below is run once on the fixture clips, with a fixed seed, and every placement is
shown as the engine made it: the candidates the path offered, the odds the engine gave each
one, the clip it showed and why. Every preset comes first, then the four path shapes
that no preset uses (`playlist`, `follow`, `pingpong`, `diverge`), each with the fewest
settings that select it.

How to read a row. The **path** decides the candidates: a cursor shape offers the next place
along the order (or the next `path.window` + 1 free places), a round offers what its voice
dictates, a playlist offers the next card of its deck, and `random` and `follow` offer every
free clip. A clip is not free while another loop shows it or, for `random` and `follow`, while
it is cooling down (`timing.cooldown`). The **relation** then sets the odds; with no relation
pull every candidate has the same chance. "The only candidate" means nothing was drawn: the
path left one clip. The **timing** sets the change times, which is why the same instants
(6.21 s, 10.67 s and so on) recur across modes that share the default holds and the seed.

How it stays true. The block between the markers is generated by
`tools/media/play_examples.py`, which runs the real scheduler with a tracing subclass of its
engine. `python3 -m tools.media.play_docs` regenerates and compares it like every other
generated block, so a change to the engine, a preset or the fixture that alters any step fails
the check until the page is regenerated. `test_play_examples_doc.py` also proves that tracing
changes nothing (the traced state is byte-identical to an untraced one), that every recorded
odds figure is the one `play_rng.weighted_pick` draws from, that every shown clip is one of
its candidates and was free, and that each example does what its row says (the ordered
presets walk their order, a round of clips repeats loop 1 one delay later, a round of tags
repeats its shot sequence on different clips, a playlist shows no clip twice before the deck
is spent).

Every example reproduces exactly: `python3 -m tools.media.play_examples --mode NAME` prints
it again, the same seed always gives the same rows, and `--list` names them. The fixture is
invented data from the play-mode tests (no media, no location, no metadata read from any
file); the `play_state` command shown under each example runs the same configuration on your
own clips, whose output is a private artifact.

<!-- BEGIN GENERATED: worked-examples -->
Fixture: the first 20 records of the synthetic pool, 3 loops, 20 s at 24 fps, seed 7. Clips are named by number (07 is `clip-007`); rN is a clip's rank, counted from 0, in the order the path walks. The odds are the engine's own: the chance its integer softmax gave each candidate at that moment, rounded.

| Clip | Captured | Luma | Motion | Hue | Shot | Environment | Eligible |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 01 | 2024-10-01 | 0.516 | 0.007 | 0.029 | close_up | nature | yes |
| 02 | 2024-05-19 | 0.640 | 0.053 | 0.930 | close_up | nature | yes |
| 03 | none | 0.344 | 0.136 | 0.922 | medium | event | yes |
| 04 | 2023-09-06 | 0.509 | 0.113 | 0.045 | close_up | domestic | yes |
| 05 | 2023-05-30 | 0.706 | 0.069 | 0.515 | wide | nature | yes |
| 06 | none | 0.175 | 0.142 | 0.936 | wide | event | yes |
| 07 | 2024-11-21 | 0.514 | 0.105 | 0.173 | close_up | domestic | yes |
| 08 | 2024-01-24 | 0.611 | 0.037 | 0.876 | none | none | no (safety) |
| 09 | 2023-11-12 | 0.526 | 0.045 | 0.953 | close_up | domestic | yes |
| 10 | 2024-11-22 | 0.487 | 0.041 | 0.095 | medium | domestic | yes |
| 11 | 2023-02-03 | 0.488 | 0.056 | 0.081 | close_up | domestic | yes |
| 12 | 2023-03-05 | 0.427 | 0.052 | 0.106 | medium | domestic | yes |
| 13 | 2024-07-13 | 0.556 | 0.059 | 0.960 | close_up | domestic | yes |
| 14 | 2024-02-21 | 0.463 | 0.075 | 0.966 | close_up | domestic | yes |
| 15 | 2024-07-24 | 0.408 | 0.022 | 0.326 | wide | nature | yes |
| 16 | 2024-02-28 | 0.571 | 0.073 | 0.078 | close_up | domestic | yes |
| 17 | 2023-05-22 | 0.517 | 0.101 | 0.099 | close_up | domestic | yes |
| 18 | 2023-11-23 | 0.558 | 0.062 | 0.134 | close_up | domestic | yes |
| 19 | none | 0.386 | 0.118 | 0.861 | wide | event | yes |
| 20 | 2023-11-17 | 0.355 | 0.071 | 0.825 | wide | urban | yes |

### Preset `random`

Totally random: uniform over free clips, no immediate repeat, cooldown honoured.

Reproduce: `python3 -m tools.media.play_examples --mode random`. The same configuration on your own clips: `python3 -m tools.media.play_state --root ROOT --mode random --n 3 --duration 20 --seed 7`.

| t (s) | Loop | Candidates and odds | Shown | Why |
| --- | --- | --- | --- | --- |
| 0 | 3 | 19 clips, 5% each | **14** | Uniform draw over the free clips. |
| 0 | 1 | 18 clips, 6% each | **18** | Uniform draw over the free clips (1 on screen left out). |
| 0 | 2 | 17 clips, 6% each | **15** | Uniform draw over the free clips (2 on screen left out). |
| 6.21 | 2 | 16 clips, 6% each | **05** | Uniform draw over the free clips (3 on screen left out). |
| 10.67 | 1 | 15 clips, 7% each | **13** | Uniform draw over the free clips (3 on screen and 1 cooling down left out). |
| 11.17 | 3 | 14 clips, 7% each | **10** | Uniform draw over the free clips (3 on screen and 2 cooling down left out). |
| 12.04 | 2 | 13 clips, 8% each | **02** | Uniform draw over the free clips (3 on screen and 3 cooling down left out). |
| 14.83 | 1 | 12 clips, 8% each | **19** | Uniform draw over the free clips (3 on screen and 4 cooling down left out). |
| 16.29 | 2 | 11 clips, 9% each | **01** | Uniform draw over the free clips (3 on screen and 5 cooling down left out). |
| 19.04 | 1 | 10 clips, 10% each | **09** | Uniform draw over the free clips (3 on screen and 6 cooling down left out). |

Each loop in turn: loop 1 18 → 13 → 19 → 09; loop 2 15 → 05 → 02 → 01; loop 3 14 → 10.

### Preset `chronological`

Oldest to newest by capture time; loops start evenly spaced along the timeline and wrap.

Reproduce: `python3 -m tools.media.play_examples --mode chronological`. The same configuration on your own clips: `python3 -m tools.media.play_state --root ROOT --mode chronological --n 3 --duration 20 --seed 7`.

Order by `captured_at`, ascending: r0 11 (2023-02-03), r1 12 (2023-03-05), r2 17 (2023-05-22), r3 05 (2023-05-30), r4 04 (2023-09-06), r5 09 (2023-11-12), r6 20 (2023-11-17), r7 18 (2023-11-23), r8 14 (2024-02-21), r9 16 (2024-02-28), r10 02 (2024-05-19), r11 13 (2024-07-13), r12 15 (2024-07-24), r13 01 (2024-10-01), r14 07 (2024-11-21), r15 10 (2024-11-22). 03, 06, 19 have no value on the axis and are left out (`order.missing` = `exclude`).

| t (s) | Loop | Candidates and odds | Shown | Why |
| --- | --- | --- | --- | --- |
| 0 | 1 | 11 (r0), the only candidate | **11** (r0) | Start at r0: loop 1 starts 0 × 16 ÷ 3 places in, rounded down (`path.spread` = `even`). |
| 0 | 2 | 09 (r5), the only candidate | **09** (r5) | Start at r5: loop 2 starts 1 × 16 ÷ 3 places in, rounded down (`path.spread` = `even`). |
| 0 | 3 | 02 (r10), the only candidate | **02** (r10) | Start at r10: loop 3 starts 2 × 16 ÷ 3 places in, rounded down (`path.spread` = `even`). |
| 6.21 | 2 | 20 (r6), the only candidate | **20** (r6) | From r5 to r6. |
| 10.67 | 1 | 12 (r1), the only candidate | **12** (r1) | From r0 to r1. |
| 11.17 | 3 | 13 (r11), the only candidate | **13** (r11) | From r10 to r11. |
| 12.04 | 2 | 18 (r7), the only candidate | **18** (r7) | From r6 to r7. |
| 14.83 | 1 | 17 (r2), the only candidate | **17** (r2) | From r1 to r2. |
| 16.29 | 2 | 14 (r8), the only candidate | **14** (r8) | From r7 to r8. |
| 19.04 | 1 | 05 (r3), the only candidate | **05** (r3) | From r2 to r3. |

Each loop in turn: loop 1 11 → 12 → 17 → 05; loop 2 09 → 20 → 18 → 14; loop 3 02 → 13.

### Preset `reverse_chronological`

Newest to oldest by capture time.

Reproduce: `python3 -m tools.media.play_examples --mode reverse_chronological`. The same configuration on your own clips: `python3 -m tools.media.play_state --root ROOT --mode reverse_chronological --n 3 --duration 20 --seed 7`.

Order by `captured_at`, descending: r0 10 (2024-11-22), r1 07 (2024-11-21), r2 01 (2024-10-01), r3 15 (2024-07-24), r4 13 (2024-07-13), r5 02 (2024-05-19), r6 16 (2024-02-28), r7 14 (2024-02-21), r8 18 (2023-11-23), r9 20 (2023-11-17), r10 09 (2023-11-12), r11 04 (2023-09-06), r12 05 (2023-05-30), r13 17 (2023-05-22), r14 12 (2023-03-05), r15 11 (2023-02-03). 03, 06, 19 have no value on the axis and are left out (`order.missing` = `exclude`).

| t (s) | Loop | Candidates and odds | Shown | Why |
| --- | --- | --- | --- | --- |
| 0 | 1 | 10 (r0), the only candidate | **10** (r0) | Start at r0: loop 1 starts 0 × 16 ÷ 3 places in, rounded down (`path.spread` = `even`). |
| 0 | 2 | 02 (r5), the only candidate | **02** (r5) | Start at r5: loop 2 starts 1 × 16 ÷ 3 places in, rounded down (`path.spread` = `even`). |
| 0 | 3 | 09 (r10), the only candidate | **09** (r10) | Start at r10: loop 3 starts 2 × 16 ÷ 3 places in, rounded down (`path.spread` = `even`). |
| 6.21 | 2 | 16 (r6), the only candidate | **16** (r6) | From r5 to r6. |
| 10.67 | 1 | 07 (r1), the only candidate | **07** (r1) | From r0 to r1. |
| 11.17 | 3 | 04 (r11), the only candidate | **04** (r11) | From r10 to r11. |
| 12.04 | 2 | 14 (r7), the only candidate | **14** (r7) | From r6 to r7. |
| 14.83 | 1 | 01 (r2), the only candidate | **01** (r2) | From r1 to r2. |
| 16.29 | 2 | 18 (r8), the only candidate | **18** (r8) | From r7 to r8. |
| 19.04 | 1 | 15 (r3), the only candidate | **15** (r3) | From r2 to r3. |

Each loop in turn: loop 1 10 → 07 → 01 → 15; loop 2 02 → 16 → 14 → 18; loop 3 09 → 04.

### Preset `oldest_meets_newest`

Loops alternate between the oldest and newest ends and move toward each other, meet at the middle of the order (for any loop count), then bounce back out.

Reproduce: `python3 -m tools.media.play_examples --mode oldest_meets_newest`. The same configuration on your own clips: `python3 -m tools.media.play_state --root ROOT --mode oldest_meets_newest --n 3 --duration 20 --seed 7`.

Order by `captured_at`, ascending: r0 11 (2023-02-03), r1 12 (2023-03-05), r2 17 (2023-05-22), r3 05 (2023-05-30), r4 04 (2023-09-06), r5 09 (2023-11-12), r6 20 (2023-11-17), r7 18 (2023-11-23), r8 14 (2024-02-21), r9 16 (2024-02-28), r10 02 (2024-05-19), r11 13 (2024-07-13), r12 15 (2024-07-24), r13 01 (2024-10-01), r14 07 (2024-11-21), r15 10 (2024-11-22). 03, 06, 19 have no value on the axis and are left out (`order.missing` = `exclude`).

| t (s) | Loop | Candidates and odds | Shown | Why |
| --- | --- | --- | --- | --- |
| 0 | 1 | 11 (r0), the only candidate | **11** (r0) | Start at r0: loop 1 takes the low end (zone r0 to r7; `path.groups` = `alternate`). |
| 0 | 2 | 10 (r15), the only candidate | **10** (r15) | Start at r15: loop 2 takes the high end (zone r8 to r15; `path.groups` = `alternate`). |
| 0 | 3 | 12 (r1), the only candidate | **12** (r1) | Start at r1: loop 3 takes the low end (zone r0 to r7; `path.groups` = `alternate`). |
| 6.21 | 2 | 07 (r14), the only candidate | **07** (r14) | From r15 to r14. |
| 10.67 | 1 | 17 (r2), the only candidate | **17** (r2) | From r0 to r2; passed r1 (12, on screen), which it may not show. |
| 11.17 | 3 | 05 (r3), the only candidate | **05** (r3) | From r1 to r3; passed r2 (17, on screen), which it may not show. |
| 12.04 | 2 | 01 (r13), the only candidate | **01** (r13) | From r14 to r13. |
| 14.83 | 1 | 04 (r4), the only candidate | **04** (r4) | From r2 to r4; passed r3 (05, on screen), which it may not show. |
| 16.29 | 2 | 15 (r12), the only candidate | **15** (r12) | From r13 to r12. |
| 19.04 | 1 | 09 (r5), the only candidate | **09** (r5) | From r4 to r5. |

Each loop in turn: loop 1 11 → 17 → 04 → 09; loop 2 10 → 07 → 01 → 15; loop 3 12 → 05.

### Preset `newest_meets_oldest`

The same, with loop 0 starting at the newest end (an odd loop count gives that end the extra loop).

Reproduce: `python3 -m tools.media.play_examples --mode newest_meets_oldest`. The same configuration on your own clips: `python3 -m tools.media.play_state --root ROOT --mode newest_meets_oldest --n 3 --duration 20 --seed 7`.

Order by `captured_at`, ascending: r0 11 (2023-02-03), r1 12 (2023-03-05), r2 17 (2023-05-22), r3 05 (2023-05-30), r4 04 (2023-09-06), r5 09 (2023-11-12), r6 20 (2023-11-17), r7 18 (2023-11-23), r8 14 (2024-02-21), r9 16 (2024-02-28), r10 02 (2024-05-19), r11 13 (2024-07-13), r12 15 (2024-07-24), r13 01 (2024-10-01), r14 07 (2024-11-21), r15 10 (2024-11-22). 03, 06, 19 have no value on the axis and are left out (`order.missing` = `exclude`).

| t (s) | Loop | Candidates and odds | Shown | Why |
| --- | --- | --- | --- | --- |
| 0 | 1 | 10 (r15), the only candidate | **10** (r15) | Start at r15: loop 1 takes the high end (zone r8 to r15; `path.groups` = `alternate`). |
| 0 | 2 | 11 (r0), the only candidate | **11** (r0) | Start at r0: loop 2 takes the low end (zone r0 to r7; `path.groups` = `alternate`). |
| 0 | 3 | 07 (r14), the only candidate | **07** (r14) | Start at r14: loop 3 takes the high end (zone r8 to r15; `path.groups` = `alternate`). |
| 6.21 | 2 | 12 (r1), the only candidate | **12** (r1) | From r0 to r1. |
| 10.67 | 1 | 01 (r13), the only candidate | **01** (r13) | From r15 to r13; passed r14 (07, on screen), which it may not show. |
| 11.17 | 3 | 15 (r12), the only candidate | **15** (r12) | From r14 to r12; passed r13 (01, on screen), which it may not show. |
| 12.04 | 2 | 17 (r2), the only candidate | **17** (r2) | From r1 to r2. |
| 14.83 | 1 | 13 (r11), the only candidate | **13** (r11) | From r13 to r11; passed r12 (15, on screen), which it may not show. |
| 16.29 | 2 | 05 (r3), the only candidate | **05** (r3) | From r2 to r3. |
| 19.04 | 1 | 02 (r10), the only candidate | **02** (r10) | From r11 to r10. |

Each loop in turn: loop 1 10 → 01 → 13 → 02; loop 2 11 → 12 → 17 → 05; loop 3 07 → 15.

### Preset `round_clips`

A round (canon) in time: loop 0 walks the timeline and each later loop plays the same clips 3 beats (6 s) after the one before. Nothing in it is random, so every seed shows the same clips.

Reproduce: `python3 -m tools.media.play_examples --mode round_clips`. The same configuration on your own clips: `python3 -m tools.media.play_state --root ROOT --mode round_clips --n 3 --duration 20 --seed 7`.

Order by `captured_at`, ascending: r0 11 (2023-02-03), r1 12 (2023-03-05), r2 17 (2023-05-22), r3 05 (2023-05-30), r4 04 (2023-09-06), r5 09 (2023-11-12), r6 20 (2023-11-17), r7 18 (2023-11-23), r8 14 (2024-02-21), r9 16 (2024-02-28), r10 02 (2024-05-19), r11 13 (2024-07-13), r12 15 (2024-07-24), r13 01 (2024-10-01), r14 07 (2024-11-21), r15 10 (2024-11-22). 03, 06, 19 have no value on the axis and are left out (`order.missing` = `exclude`).

| t (s) | Loop | Candidates and odds | Shown | Why |
| --- | --- | --- | --- | --- |
| 0 | 1 | 05 (r3), the only candidate | **05** (r3) | Loop 1 sings the voice: voice step 3 is this very clip. |
| 0 | 2 | 12 (r1), the only candidate | **12** (r1) | 6 s behind loop 1 (the canon is already under way at 0 s): voice step 1 is this very clip. |
| 0 | 3 | 11 (r0), the only candidate | **11** (r0) | 12 s behind loop 1 (the canon is already under way at 0 s): voice step 0 is this very clip. |
| 2 | 2 | 17 (r2), the only candidate | **17** (r2) | 6 s behind loop 1 (the canon is already under way at 0 s): voice step 2 is this very clip. |
| 4 | 1 | 04 (r4), the only candidate | **04** (r4) | Loop 1 sings the voice: voice step 4 is this very clip. |
| 4 | 3 | 12 (r1), the only candidate | **12** (r1) | 12 s behind loop 1 (the canon is already under way at 0 s): voice step 1 is this very clip. |
| 6 | 2 | 05 (r3), the only candidate | **05** (r3) | 6 s behind loop 1, which reached this step at 0 s: voice step 3 is this very clip. |
| 8 | 1 | 09 (r5), the only candidate | **09** (r5) | Loop 1 sings the voice: voice step 5 is this very clip. |
| 8 | 3 | 17 (r2), the only candidate | **17** (r2) | 12 s behind loop 1 (the canon is already under way at 0 s): voice step 2 is this very clip. |
| 10 | 2 | 04 (r4), the only candidate | **04** (r4) | 6 s behind loop 1, which reached this step at 4 s: voice step 4 is this very clip. |
| 12 | 1 | 20 (r6), the only candidate | **20** (r6) | Loop 1 sings the voice: voice step 6 is this very clip. |
| 12 | 3 | 05 (r3), the only candidate | **05** (r3) | 12 s behind loop 1, which reached this step at 0 s: voice step 3 is this very clip. |
| 14 | 2 | 09 (r5), the only candidate | **09** (r5) | 6 s behind loop 1, which reached this step at 8 s: voice step 5 is this very clip. |
| 16 | 1 | 18 (r7), the only candidate | **18** (r7) | Loop 1 sings the voice: voice step 7 is this very clip. |
| 16 | 3 | 04 (r4), the only candidate | **04** (r4) | 12 s behind loop 1, which reached this step at 4 s: voice step 4 is this very clip. |
| 18 | 2 | 20 (r6), the only candidate | **20** (r6) | 6 s behind loop 1, which reached this step at 12 s: voice step 6 is this very clip. |

Each loop in turn: loop 1 05 → 04 → 09 → 20 → 18; loop 2 12 → 17 → 05 → 04 → 09 → 20; loop 3 11 → 12 → 17 → 05 → 04.

### Preset `round_tags`

A round of tags: every loop plays the same sequence of shot sizes, each loop on different clips of that size.

Reproduce: `python3 -m tools.media.play_examples --mode round_tags`. The same configuration on your own clips: `python3 -m tools.media.play_state --root ROOT --mode round_tags --n 3 --duration 20 --seed 7`.

A shot value can carry the voice only when at least 4 eligible clips share it (one per loop and one to change to): `close_up` (11 clips), `wide` (5 clips); too few: `medium` (3).

| t (s) | Loop | Candidates and odds | Shown | Why |
| --- | --- | --- | --- | --- |
| 0 | 1 | 11 clips, 9% each | **13** | Loop 1 sings the voice: voice step 3 is shot `close_up`; drawn among the free clips of that shot. |
| 0 | 2 | 15 27%, 05 22%, 19 18%, 06 17%, 20 17% | **15** | 6 s behind loop 1 (the canon is already under way at 0 s): voice step 1 is shot `wide`; drawn among the free clips of that shot, weighed by relation to the clips on screen. |
| 0 | 3 | 01 16%, 09 16%, 02 13%, 14 13%, 18 11%, 5 others 31% together | **16** | 12 s behind loop 1 (the canon is already under way at 0 s): voice step 0 is shot `close_up`; drawn among the free clips of that shot, weighed by relation to the clips on screen. |
| 2 | 2 | 18 16%, 09 15%, 07 12%, 01 10%, 14 10%, 4 others 37% together | **17** | 6 s behind loop 1 (the canon is already under way at 0 s): voice step 2 is shot `close_up`; drawn among the free clips of that shot, weighed by relation to the clips on screen. |
| 4 | 1 | 07 23%, 18 22%, 04 14%, 09 11%, 11 10%, 3 others 20% together | **14** | Loop 1 sings the voice: voice step 4 is shot `close_up`; drawn among the free clips of that shot, weighed by relation to the clips on screen. |
| 4 | 3 | 15 25%, 05 23%, 20 19%, 06 18%, 19 16% | **05** | 12 s behind loop 1 (the canon is already under way at 0 s): voice step 1 is shot `wide`; drawn among the free clips of that shot, weighed by relation to the clips on screen. |
| 6 | 2 | 02 13%, 07 12%, 18 12%, 13 12%, 16 12%, 4 others 40% together | **13** | 6 s behind loop 1, which reached this step at 0 s: voice step 3 is shot `close_up`; drawn among the free clips of that shot, weighed by relation to the clips on screen. |
| 8 | 1 | 15 40%, 20 23%, 19 19%, 06 18% | **06** | Loop 1 sings the voice: voice step 5 is shot `wide`; drawn among the free clips of that shot, weighed by relation to the clips on screen. |
| 8 | 3 | 02 14%, 09 14%, 01 14%, 14 10%, 18 10%, 5 others 39% together | **09** | 12 s behind loop 1 (the canon is already under way at 0 s): voice step 2 is shot `close_up`; drawn among the free clips of that shot, weighed by relation to the clips on screen. |
| 10 | 2 | 01 15%, 02 15%, 18 13%, 14 12%, 11 9%, 4 others 36% together | **16** | 6 s behind loop 1, which reached this step at 4 s: voice step 4 is shot `close_up`; drawn among the free clips of that shot, weighed by relation to the clips on screen. |
| 12 | 1 | 18 17%, 07 14%, 17 13%, 04 11%, 13 11%, 4 others 33% together | **14** | Loop 1 sings the voice: voice step 6 is shot `close_up`; drawn among the free clips of that shot, weighed by relation to the clips on screen. |
| 12 | 3 | 18 19%, 07 15%, 13 13%, 04 12%, 17 11%, 3 others 31% together | **18** | 12 s behind loop 1, which reached this step at 0 s: voice step 3 is shot `close_up`; drawn among the free clips of that shot, weighed by relation to the clips on screen. |
| 14 | 2 | 15 33%, 05 24%, 20 17%, 06 13%, 19 13% | **20** | 6 s behind loop 1, which reached this step at 8 s: voice step 5 is shot `wide`; drawn among the free clips of that shot, weighed by relation to the clips on screen. |
| 16 | 1 | 15 28%, 05 25%, 06 24%, 19 24% | **15** | Loop 1 sings the voice: voice step 7 is shot `wide`; drawn among the free clips of that shot, weighed by relation to the clips on screen. |
| 16 | 3 | 09 13%, 02 12%, 13 10%, 14 10%, 16 10%, 5 others 45% together | **02** | 12 s behind loop 1, which reached this step at 4 s: voice step 4 is shot `close_up`; drawn among the free clips of that shot, weighed by relation to the clips on screen. |
| 18 | 2 | 01 17%, 09 15%, 14 13%, 13 13%, 18 10%, 5 others 32% together | **01** | 6 s behind loop 1, which reached this step at 12 s: voice step 6 is shot `close_up`; drawn among the free clips of that shot, weighed by relation to the clips on screen. |

Each loop in turn: loop 1 13 → 14 → 06 → 14 → 15; loop 2 15 → 17 → 13 → 16 → 20 → 01; loop 3 16 → 05 → 09 → 18 → 02.

### Preset `opposites`

Repel: clips unlike what is already on screen are favoured (negative strength). It tilts the odds toward unlike clips; it does not choose the least related one (see GRAVITY.md).

Reproduce: `python3 -m tools.media.play_examples --mode opposites`. The same configuration on your own clips: `python3 -m tools.media.play_state --root ROOT --mode opposites --n 3 --duration 20 --seed 7`.

| t (s) | Loop | Candidates and odds | Shown | Why |
| --- | --- | --- | --- | --- |
| 0 | 3 | 19 clips, 5% each | **14** | First loop placed (the placement order is seeded): nothing is on screen to relate to, so a uniform draw over the free clips. |
| 0 | 1 | 06 26%, 19 22%, 03 13%, 20 8%, 05 7%, 13 others 24% together | **19** | Draw over the free clips (1 on screen left out), repelled by the clips on screen (`relation.strength` = -2.5). |
| 0 | 2 | 05 13%, 10 10%, 16 9%, 17 9%, 12 9%, 12 others 50% together | **16** | Draw over the free clips (2 on screen left out), repelled by the clips on screen (`relation.strength` = -2.5). |
| 6.21 | 2 | 05 19%, 15 11%, 12 9%, 20 9%, 10 6%, 11 others 46% together | **05** | Draw over the free clips (3 on screen left out), repelled by the clips on screen (`relation.strength` = -2.5). |
| 10.67 | 1 | 17 11%, 12 11%, 11 10%, 04 10%, 07 8%, 10 others 50% together | **15** | Draw over the free clips (3 on screen and 1 cooling down left out), repelled by the clips on screen (`relation.strength` = -2.5). |
| 11.17 | 3 | 06 22%, 03 16%, 17 11%, 20 9%, 12 8%, 9 others 35% together | **10** | Draw over the free clips (3 on screen and 2 cooling down left out), repelled by the clips on screen (`relation.strength` = -2.5). |
| 12.04 | 2 | 06 26%, 03 16%, 20 16%, 11 6%, 04 6%, 8 others 30% together | **03** | Draw over the free clips (3 on screen and 3 cooling down left out), repelled by the clips on screen (`relation.strength` = -2.5). |
| 14.83 | 1 | 18 11%, 20 11%, 02 11%, 04 11%, 11 10%, 7 others 45% together | **18** | Draw over the free clips (3 on screen and 4 cooling down left out), repelled by the clips on screen (`relation.strength` = -2.5). |
| 16.29 | 2 | 20 32%, 06 23%, 01 13%, 02 10%, 13 5%, 6 others 17% together | **01** | Draw over the free clips (3 on screen and 5 cooling down left out), repelled by the clips on screen (`relation.strength` = -2.5). |
| 19.04 | 1 | 06 43%, 20 40%, 04 4%, 12 3%, 11 2%, 5 others 8% together | **06** | Draw over the free clips (3 on screen and 6 cooling down left out), repelled by the clips on screen (`relation.strength` = -2.5). |

Each loop in turn: loop 1 19 → 15 → 18 → 06; loop 2 16 → 05 → 03 → 01; loop 3 14 → 10.

### Preset `city_vs_nature`

Match colour and tone but contrast environment: urban beside nature.

Reproduce: `python3 -m tools.media.play_examples --mode city_vs_nature`. The same configuration on your own clips: `python3 -m tools.media.play_state --root ROOT --mode city_vs_nature --n 3 --duration 20 --seed 7`.

| t (s) | Loop | Candidates and odds | Shown | Why |
| --- | --- | --- | --- | --- |
| 0 | 3 | 19 clips, 5% each | **14** | First loop placed (the placement order is seeded): nothing is on screen to relate to, so a uniform draw over the free clips. |
| 0 | 1 | 01 78%, 02 11%, 20 7%, 15 3%, 19 1%, 13 others 1% together | **02** | Draw over the free clips (1 on screen left out), attracted to the clips on screen (`relation.strength` = 4), contrasting `environment` (a negative weight). |
| 0 | 2 | 20 82%, 03 9%, 19 6%, 06 3%, 01 <1%, 12 others <1% together | **20** | Draw over the free clips (2 on screen left out), attracted to the clips on screen (`relation.strength` = 4), contrasting `environment` (a negative weight). |
| 6.21 | 2 | 03 50%, 19 37%, 06 12%, 01 <1%, 11 <1%, 11 others <1% together | **03** | Draw over the free clips (3 on screen left out), attracted to the clips on screen (`relation.strength` = 4), contrasting `environment` (a negative weight). |
| 10.67 | 1 | 01 79%, 09 8%, 13 6%, 11 3%, 04 1%, 10 others 3% together | **01** | Draw over the free clips (3 on screen and 1 cooling down left out), attracted to the clips on screen (`relation.strength` = 4), contrasting `environment` (a negative weight). |
| 11.17 | 3 | 13 48%, 09 37%, 11 6%, 04 3%, 12 2%, 9 others 5% together | **13** | Draw over the free clips (3 on screen and 2 cooling down left out), attracted to the clips on screen (`relation.strength` = 4), contrasting `environment` (a negative weight). |
| 12.04 | 2 | 19 49%, 09 29%, 06 15%, 11 2%, 04 1%, 8 others 3% together | **06** | Draw over the free clips (3 on screen and 3 cooling down left out), attracted to the clips on screen (`relation.strength` = 4), contrasting `environment` (a negative weight). |
| 14.83 | 1 | 09 77%, 11 4%, 19 4%, 04 3%, 15 3%, 7 others 9% together | **12** | Draw over the free clips (3 on screen and 4 cooling down left out), attracted to the clips on screen (`relation.strength` = 4), contrasting `environment` (a negative weight). |
| 16.29 | 2 | 15 99%, 19 1%, 05 <1%, 04 <1%, 07 <1%, 6 others <1% together | **15** | Draw over the free clips (3 on screen and 5 cooling down left out), attracted to the clips on screen (`relation.strength` = 4), contrasting `environment` (a negative weight). |
| 19.04 | 1 | 19 >99%, 04 <1%, 05 <1%, 07 <1%, 09 <1%, 5 others <1% together | **19** | Draw over the free clips (3 on screen and 6 cooling down left out), attracted to the clips on screen (`relation.strength` = 4), contrasting `environment` (a negative weight). |

Each loop in turn: loop 1 02 → 01 → 12 → 19; loop 2 20 → 03 → 06 → 15; loop 3 14 → 13.

### Preset `near_vs_far`

Contrast shot size: close-ups beside wide shots, everything else neutral.

Reproduce: `python3 -m tools.media.play_examples --mode near_vs_far`. The same configuration on your own clips: `python3 -m tools.media.play_state --root ROOT --mode near_vs_far --n 3 --duration 20 --seed 7`.

| t (s) | Loop | Candidates and odds | Shown | Why |
| --- | --- | --- | --- | --- |
| 0 | 3 | 19 clips, 5% each | **14** | First loop placed (the placement order is seeded): nothing is on screen to relate to, so a uniform draw over the free clips. |
| 0 | 1 | 05 20%, 06 20%, 15 20%, 19 20%, 20 20%, 13 others <1% together | **20** | Draw over the free clips (1 on screen left out), attracted to the clips on screen (`relation.strength` = 4), contrasting `shot` (a negative weight). |
| 0 | 2 | 17 clips, 6% each | **15** | Uniform draw over the free clips (2 on screen left out). |
| 6.21 | 2 | 01 10%, 02 10%, 04 10%, 07 10%, 09 10%, 11 others 50% together | **04** | Draw over the free clips (3 on screen left out), attracted to the clips on screen (`relation.strength` = 4), contrasting `shot` (a negative weight). |
| 10.67 | 1 | 05 33%, 06 33%, 19 33%, 01 <1%, 02 <1%, 10 others <1% together | **19** | Draw over the free clips (3 on screen and 1 cooling down left out), attracted to the clips on screen (`relation.strength` = 4), contrasting `shot` (a negative weight). |
| 11.17 | 3 | 05 50%, 06 50%, 01 <1%, 02 <1%, 03 <1%, 9 others <1% together | **06** | Draw over the free clips (3 on screen and 2 cooling down left out), attracted to the clips on screen (`relation.strength` = 4), contrasting `shot` (a negative weight). |
| 12.04 | 2 | 01 11%, 02 11%, 07 11%, 09 11%, 11 11%, 8 others 44% together | **02** | Draw over the free clips (3 on screen and 3 cooling down left out), attracted to the clips on screen (`relation.strength` = 4), contrasting `shot` (a negative weight). |
| 14.83 | 1 | 01 12%, 07 12%, 09 12%, 11 12%, 13 12%, 7 others 39% together | **17** | Draw over the free clips (3 on screen and 4 cooling down left out), attracted to the clips on screen (`relation.strength` = 4), contrasting `shot` (a negative weight). |
| 16.29 | 2 | 05 99%, 03 1%, 10 1%, 12 1%, 01 <1%, 6 others <1% together | **05** | Draw over the free clips (3 on screen and 5 cooling down left out), attracted to the clips on screen (`relation.strength` = 4), contrasting `shot` (a negative weight). |
| 19.04 | 1 | 01 14%, 07 14%, 09 14%, 11 14%, 13 14%, 5 others 29% together | **09** | Draw over the free clips (3 on screen and 6 cooling down left out), attracted to the clips on screen (`relation.strength` = 4), contrasting `shot` (a negative weight). |

Each loop in turn: loop 1 20 → 19 → 17 → 09; loop 2 15 → 04 → 02 → 05; loop 3 14 → 06.

### Preset `drift`

Mild gravity: related clips are slightly favoured (about 1.3 times uniform at N=5).

Reproduce: `python3 -m tools.media.play_examples --mode drift`. The same configuration on your own clips: `python3 -m tools.media.play_state --root ROOT --mode drift --n 3 --duration 20 --seed 7`.

| t (s) | Loop | Candidates and odds | Shown | Why |
| --- | --- | --- | --- | --- |
| 0 | 3 | 19 clips, 5% each | **14** | First loop placed (the placement order is seeded): nothing is on screen to relate to, so a uniform draw over the free clips. |
| 0 | 1 | 01 12%, 09 11%, 13 11%, 02 10%, 11 7%, 13 others 49% together | **17** | Draw over the free clips (1 on screen left out), attracted to the clips on screen (`relation.strength` = 1). |
| 0 | 2 | 07 11%, 18 10%, 16 10%, 04 8%, 09 8%, 12 others 55% together | **15** | Draw over the free clips (2 on screen left out), attracted to the clips on screen (`relation.strength` = 1). |
| 6.21 | 2 | 18 10%, 07 9%, 16 9%, 09 8%, 13 8%, 11 others 56% together | **06** | Draw over the free clips (3 on screen left out), attracted to the clips on screen (`relation.strength` = 1). |
| 10.67 | 1 | 03 9%, 19 9%, 07 7%, 13 7%, 09 7%, 10 others 61% together | **13** | Draw over the free clips (3 on screen and 1 cooling down left out), attracted to the clips on screen (`relation.strength` = 1). |
| 11.17 | 3 | 09 11%, 01 10%, 03 10%, 19 10%, 02 9%, 9 others 51% together | **10** | Draw over the free clips (3 on screen and 2 cooling down left out), attracted to the clips on screen (`relation.strength` = 1). |
| 12.04 | 2 | 09 12%, 12 9%, 16 9%, 01 8%, 03 8%, 8 others 54% together | **02** | Draw over the free clips (3 on screen and 3 cooling down left out), attracted to the clips on screen (`relation.strength` = 1). |
| 14.83 | 1 | 09 17%, 01 15%, 18 11%, 16 9%, 12 8%, 7 others 40% together | **18** | Draw over the free clips (3 on screen and 4 cooling down left out), attracted to the clips on screen (`relation.strength` = 1). |
| 16.29 | 2 | 16 17%, 09 15%, 07 12%, 11 11%, 04 10%, 6 others 35% together | **01** | Draw over the free clips (3 on screen and 5 cooling down left out), attracted to the clips on screen (`relation.strength` = 1). |
| 19.04 | 1 | 09 18%, 16 15%, 07 13%, 11 12%, 12 11%, 5 others 31% together | **09** | Draw over the free clips (3 on screen and 6 cooling down left out), attracted to the clips on screen (`relation.strength` = 1). |

Each loop in turn: loop 1 17 → 13 → 18 → 09; loop 2 15 → 06 → 02 → 01; loop 3 14 → 10.

### Preset `sticky`

Gravity: related clips tend to appear together (about 2.5 times uniform at N=5). The starting values of every setting.

Reproduce: `python3 -m tools.media.play_examples --mode sticky`. The same configuration on your own clips: `python3 -m tools.media.play_state --root ROOT --mode sticky --n 3 --duration 20 --seed 7`.

| t (s) | Loop | Candidates and odds | Shown | Why |
| --- | --- | --- | --- | --- |
| 0 | 3 | 19 clips, 5% each | **14** | First loop placed (the placement order is seeded): nothing is on screen to relate to, so a uniform draw over the free clips. |
| 0 | 1 | 01 23%, 09 18%, 13 18%, 02 15%, 11 5%, 13 others 21% together | **15** | Draw over the free clips (1 on screen left out), attracted to the clips on screen (`relation.strength` = 2.5). |
| 0 | 2 | 01 24%, 09 17%, 02 16%, 13 13%, 18 7%, 12 others 23% together | **13** | Draw over the free clips (2 on screen left out), attracted to the clips on screen (`relation.strength` = 2.5). |
| 6.21 | 2 | 01 26%, 09 25%, 02 18%, 18 8%, 11 4%, 11 others 19% together | **02** | Draw over the free clips (3 on screen left out), attracted to the clips on screen (`relation.strength` = 2.5). |
| 10.67 | 1 | 01 47%, 09 25%, 18 8%, 05 4%, 11 3%, 10 others 14% together | **09** | Draw over the free clips (3 on screen and 1 cooling down left out), attracted to the clips on screen (`relation.strength` = 2.5). |
| 11.17 | 3 | 01 58%, 18 16%, 11 5%, 16 4%, 07 3%, 9 others 15% together | **01** | Draw over the free clips (3 on screen and 2 cooling down left out), attracted to the clips on screen (`relation.strength` = 2.5). |
| 12.04 | 2 | 18 30%, 11 11%, 16 10%, 07 8%, 10 8%, 8 others 33% together | **05** | Draw over the free clips (3 on screen and 3 cooling down left out), attracted to the clips on screen (`relation.strength` = 2.5). |
| 14.83 | 1 | 18 20%, 10 13%, 07 11%, 16 10%, 11 9%, 7 others 37% together | **18** | Draw over the free clips (3 on screen and 4 cooling down left out), attracted to the clips on screen (`relation.strength` = 2.5). |
| 16.29 | 2 | 16 21%, 07 17%, 17 14%, 11 14%, 04 10%, 6 others 24% together | **04** | Draw over the free clips (3 on screen and 5 cooling down left out), attracted to the clips on screen (`relation.strength` = 2.5). |
| 19.04 | 1 | 16 29%, 17 22%, 07 21%, 11 12%, 10 7%, 5 others 10% together | **11** | Draw over the free clips (3 on screen and 6 cooling down left out), attracted to the clips on screen (`relation.strength` = 2.5). |

Each loop in turn: loop 1 15 → 09 → 18 → 11; loop 2 13 → 02 → 05 → 04; loop 3 14 → 01.

### Preset `magnetic`

Strong gravity: tight clusters of related clips (about 4.8 times uniform at N=5).

Reproduce: `python3 -m tools.media.play_examples --mode magnetic`. The same configuration on your own clips: `python3 -m tools.media.play_state --root ROOT --mode magnetic --n 3 --duration 20 --seed 7`.

| t (s) | Loop | Candidates and odds | Shown | Why |
| --- | --- | --- | --- | --- |
| 0 | 3 | 19 clips, 5% each | **14** | First loop placed (the placement order is seeded): nothing is on screen to relate to, so a uniform draw over the free clips. |
| 0 | 1 | 01 42%, 09 23%, 13 21%, 02 13%, 11 <1%, 13 others <1% together | **13** | Draw over the free clips (1 on screen left out), attracted to the clips on screen (`relation.strength` = 4). |
| 0 | 2 | 09 63%, 01 28%, 02 8%, 18 <1%, 11 <1%, 12 others <1% together | **09** | Draw over the free clips (2 on screen left out), attracted to the clips on screen (`relation.strength` = 4). |
| 6.21 | 2 | 01 65%, 02 31%, 18 3%, 11 <1%, 16 <1%, 11 others <1% together | **01** | Draw over the free clips (3 on screen left out), attracted to the clips on screen (`relation.strength` = 4). |
| 10.67 | 1 | 02 >99%, 11 <1%, 15 <1%, 18 <1%, 03 <1%, 10 others <1% together | **02** | Draw over the free clips (3 on screen and 1 cooling down left out), attracted to the clips on screen (`relation.strength` = 4). |
| 11.17 | 3 | 15 43%, 18 41%, 11 8%, 05 3%, 07 2%, 9 others 4% together | **15** | Draw over the free clips (3 on screen and 2 cooling down left out), attracted to the clips on screen (`relation.strength` = 4). |
| 12.04 | 2 | 18 52%, 05 40%, 11 2%, 12 2%, 07 1%, 8 others 3% together | **05** | Draw over the free clips (3 on screen and 3 cooling down left out), attracted to the clips on screen (`relation.strength` = 4). |
| 14.83 | 1 | 18 68%, 10 9%, 07 6%, 16 5%, 12 4%, 7 others 9% together | **18** | Draw over the free clips (3 on screen and 4 cooling down left out), attracted to the clips on screen (`relation.strength` = 4). |
| 16.29 | 2 | 16 57%, 07 18%, 04 9%, 17 7%, 11 4%, 6 others 5% together | **04** | Draw over the free clips (3 on screen and 5 cooling down left out), attracted to the clips on screen (`relation.strength` = 4). |
| 19.04 | 1 | 16 69%, 07 16%, 17 13%, 11 2%, 10 1%, 5 others <1% together | **16** | Draw over the free clips (3 on screen and 6 cooling down left out), attracted to the clips on screen (`relation.strength` = 4). |

Each loop in turn: loop 1 13 → 02 → 18 → 16; loop 2 09 → 01 → 05 → 04; loop 3 14 → 15.

### Preset `calm_to_intense`

Ordered by measured motion, calm to intense and back (bounce), gravity-flavoured over a window of 5 clips.

Reproduce: `python3 -m tools.media.play_examples --mode calm_to_intense`. The same configuration on your own clips: `python3 -m tools.media.play_state --root ROOT --mode calm_to_intense --n 3 --duration 20 --seed 7`.

Order by `motion`, ascending: r0 01 (0.007), r1 15 (0.022), r2 10 (0.041), r3 09 (0.045), r4 12 (0.052), r5 02 (0.053), r6 11 (0.056), r7 13 (0.059), r8 18 (0.062), r9 05 (0.069), r10 20 (0.071), r11 16 (0.073), r12 14 (0.075), r13 17 (0.101), r14 07 (0.105), r15 04 (0.113), r16 19 (0.118), r17 03 (0.136), r18 06 (0.142).

| t (s) | Loop | Candidates and odds | Shown | Why |
| --- | --- | --- | --- | --- |
| 0 | 1 | 01 (r0), the only candidate | **01** (r0) | Start at r0: loop 1 starts 0 places in (`path.spread` = `together`). |
| 0 | 2 | 15 (r1), the only candidate | **15** (r1) | Start at r1: loop 2 starts 1 place in (`path.spread` = `together`). |
| 0 | 3 | 10 (r2), the only candidate | **10** (r2) | Start at r2: loop 3 starts 2 places in (`path.spread` = `together`). |
| 6.21 | 2 | 09 (r3) 24%, 02 (r5) 22%, 13 (r7) 22%, 12 (r4) 17%, 11 (r6) 15% | **12** (r4) | From r1 to r4; passed r2 (10, on screen), which it may not show; `path.window` = 4, so the next 5 free places are offered and weighed by relation to the clips on screen. |
| 10.67 | 1 | 11 (r6) 26%, 09 (r3) 23%, 13 (r7) 22%, 02 (r5) 18%, 15 (r1) 12% | **11** (r6) | From r0 to r6; passed r2 (10, on screen), r4 (12, on screen), which it may not show; `path.window` = 4, so the next 5 free places are offered and weighed by relation to the clips on screen. |
| 11.17 | 3 | 18 (r8) 32%, 09 (r3) 23%, 13 (r7) 21%, 02 (r5) 14%, 05 (r9) 11% | **13** (r7) | From r2 to r7; passed r4 (12, on screen), r6 (11, on screen), which it may not show; `path.window` = 4, so the next 5 free places are offered and weighed by relation to the clips on screen. |
| 12.04 | 2 | 18 (r8) 35%, 16 (r11) 23%, 02 (r5) 22%, 05 (r9) 10%, 20 (r10) 10% | **02** (r5) | From r4 to r5; `path.window` = 4, so the next 5 free places are offered and weighed by relation to the clips on screen. |
| 14.83 | 1 | 14 (r12) 30%, 18 (r8) 30%, 16 (r11) 17%, 05 (r9) 14%, 20 (r10) 9% | **14** (r12) | From r6 to r12; passed r7 (13, on screen), which it may not show; `path.window` = 4, so the next 5 free places are offered and weighed by relation to the clips on screen. |
| 16.29 | 2 | 18 (r8) 31%, 11 (r6) 23%, 16 (r11) 20%, 05 (r9) 15%, 20 (r10) 11% | **11** (r6) | From r5 to r6; `path.window` = 4, so the next 5 free places are offered and weighed by relation to the clips on screen. |
| 19.04 | 1 | 07 (r14) 28%, 04 (r15) 24%, 17 (r13) 23%, 03 (r17) 15%, 19 (r16) 10% | **07** (r14) | From r12 to r14; `path.window` = 4, so the next 5 free places are offered and weighed by relation to the clips on screen. |

Each loop in turn: loop 1 01 → 11 → 14 → 07; loop 2 15 → 12 → 02 → 11; loop 3 10 → 13.

### Preset `dark_to_light`

Ordered by luma, dark to light, loops side by side, gravity-flavoured over 5 clips.

Reproduce: `python3 -m tools.media.play_examples --mode dark_to_light`. The same configuration on your own clips: `python3 -m tools.media.play_state --root ROOT --mode dark_to_light --n 3 --duration 20 --seed 7`.

Order by `luma`, ascending: r0 06 (0.175), r1 03 (0.344), r2 20 (0.355), r3 19 (0.386), r4 15 (0.408), r5 12 (0.427), r6 14 (0.463), r7 10 (0.487), r8 11 (0.488), r9 04 (0.509), r10 07 (0.514), r11 01 (0.516), r12 17 (0.517), r13 09 (0.526), r14 13 (0.556), r15 18 (0.558), r16 16 (0.571), r17 02 (0.640), r18 05 (0.706).

| t (s) | Loop | Candidates and odds | Shown | Why |
| --- | --- | --- | --- | --- |
| 0 | 1 | 06 (r0), the only candidate | **06** (r0) | Start at r0: loop 1 starts 0 places in (`path.spread` = `together`). |
| 0 | 2 | 03 (r1), the only candidate | **03** (r1) | Start at r1: loop 2 starts 1 place in (`path.spread` = `together`). |
| 0 | 3 | 20 (r2), the only candidate | **20** (r2) | Start at r2: loop 3 starts 2 places in (`path.spread` = `together`). |
| 6.21 | 2 | 19 (r3) 54%, 12 (r5) 16%, 10 (r7) 12%, 14 (r6) 10%, 15 (r4) 9% | **19** (r3) | From r1 to r3; passed r2 (20, on screen), which it may not show; `path.window` = 4, so the next 5 free places are offered and weighed by relation to the clips on screen. |
| 10.67 | 1 | 03 (r1) 54%, 12 (r5) 15%, 10 (r7) 11%, 15 (r4) 10%, 14 (r6) 10% | **12** (r5) | From r0 to r5; passed r2 (20, on screen), r3 (19, on screen), which it may not show; `path.window` = 4, so the next 5 free places are offered and weighed by relation to the clips on screen. |
| 11.17 | 3 | 10 (r7) 24%, 11 (r8) 23%, 04 (r9) 21%, 15 (r4) 16%, 14 (r6) 16% | **10** (r7) | From r2 to r7; passed r3 (19, on screen), r5 (12, on screen), which it may not show; `path.window` = 4, so the next 5 free places are offered and weighed by relation to the clips on screen. |
| 12.04 | 2 | 11 (r8) 29%, 04 (r9) 23%, 07 (r10) 23%, 14 (r6) 13%, 15 (r4) 12% | **14** (r6) | From r3 to r6; passed r5 (12, on screen), which it may not show; `path.window` = 4, so the next 5 free places are offered and weighed by relation to the clips on screen. |
| 14.83 | 1 | 11 (r8) 25%, 01 (r11) 20%, 17 (r12) 20%, 07 (r10) 19%, 04 (r9) 17% | **17** (r12) | From r5 to r12; passed r6 (14, on screen), r7 (10, on screen), which it may not show; `path.window` = 4, so the next 5 free places are offered and weighed by relation to the clips on screen. |
| 16.29 | 2 | 07 (r10) 30%, 04 (r9) 21%, 11 (r8) 19%, 09 (r13) 18%, 01 (r11) 13% | **11** (r8) | From r6 to r8; passed r7 (10, on screen), which it may not show; `path.window` = 4, so the next 5 free places are offered and weighed by relation to the clips on screen. |
| 19.04 | 1 | 16 (r16) 31%, 18 (r15) 29%, 09 (r13) 16%, 13 (r14) 14%, 02 (r17) 10% | **18** (r15) | From r12 to r15; `path.window` = 4, so the next 5 free places are offered and weighed by relation to the clips on screen. |

Each loop in turn: loop 1 06 → 12 → 17 → 18; loop 2 03 → 19 → 14 → 11; loop 3 20 → 10.

### Preset `rainbow`

Ordered by hue around the colour wheel, loops side by side, wrapping.

Reproduce: `python3 -m tools.media.play_examples --mode rainbow`. The same configuration on your own clips: `python3 -m tools.media.play_state --root ROOT --mode rainbow --n 3 --duration 20 --seed 7`.

Order by `hue`, ascending: r0 01 (0.029), r1 04 (0.045), r2 16 (0.078), r3 11 (0.081), r4 10 (0.095), r5 17 (0.099), r6 12 (0.106), r7 18 (0.134), r8 07 (0.173), r9 15 (0.326), r10 05 (0.515), r11 20 (0.825), r12 19 (0.861), r13 03 (0.922), r14 02 (0.930), r15 06 (0.936), r16 09 (0.953), r17 13 (0.960), r18 14 (0.966).

| t (s) | Loop | Candidates and odds | Shown | Why |
| --- | --- | --- | --- | --- |
| 0 | 1 | 01 (r0), the only candidate | **01** (r0) | Start at r0: loop 1 starts 0 places in (`path.spread` = `together`). |
| 0 | 2 | 04 (r1), the only candidate | **04** (r1) | Start at r1: loop 2 starts 1 place in (`path.spread` = `together`). |
| 0 | 3 | 16 (r2), the only candidate | **16** (r2) | Start at r2: loop 3 starts 2 places in (`path.spread` = `together`). |
| 6.21 | 2 | 3 clips, 33% each | **11** (r3) | From r1 to r3; passed r2 (16, on screen), which it may not show; `path.window` = 2, so the next 3 free places are offered, evenly. |
| 10.67 | 1 | 3 clips, 33% each | **17** (r5) | From r0 to r5; passed r2 (16, on screen), r3 (11, on screen), which it may not show; `path.window` = 2, so the next 3 free places are offered, evenly. |
| 11.17 | 3 | 3 clips, 33% each | **12** (r6) | From r2 to r6; passed r3 (11, on screen), r5 (17, on screen), which it may not show; `path.window` = 2, so the next 3 free places are offered, evenly. |
| 12.04 | 2 | 3 clips, 33% each | **10** (r4) | From r3 to r4; `path.window` = 2, so the next 3 free places are offered, evenly. |
| 14.83 | 1 | 3 clips, 33% each | **15** (r9) | From r5 to r9; passed r6 (12, on screen), which it may not show; `path.window` = 2, so the next 3 free places are offered, evenly. |
| 16.29 | 2 | 3 clips, 33% each | **17** (r5) | From r4 to r5; `path.window` = 2, so the next 3 free places are offered, evenly. |
| 19.04 | 1 | 3 clips, 33% each | **20** (r11) | From r9 to r11; `path.window` = 2, so the next 3 free places are offered, evenly. |

Each loop in turn: loop 1 01 → 17 → 15 → 20; loop 2 04 → 11 → 10 → 17; loop 3 16 → 12.

### Preset `polyrhythm`

Locked clocks (clocking sync): the loops play at 1, 3/2 and 2 times the master in turn and start evenly spaced through a 4 s cycle, so the whole field comes back to its starting phases every 8 s. The clips are chosen as in sticky.

Reproduce: `python3 -m tools.media.play_examples --mode polyrhythm`. The same configuration on your own clips: `python3 -m tools.media.play_state --root ROOT --mode polyrhythm --n 3 --duration 20 --seed 7`.

| t (s) | Loop | Candidates and odds | Shown | Why |
| --- | --- | --- | --- | --- |
| 0 | 3 | 19 clips, 5% each | **14** | First loop placed (the placement order is seeded): nothing is on screen to relate to, so a uniform draw over the free clips. |
| 0 | 1 | 01 23%, 09 18%, 13 18%, 02 15%, 11 5%, 13 others 21% together | **15** | Draw over the free clips (1 on screen left out), attracted to the clips on screen (`relation.strength` = 2.5). |
| 0 | 2 | 01 24%, 09 17%, 02 16%, 13 13%, 18 7%, 12 others 23% together | **13** | Draw over the free clips (2 on screen left out), attracted to the clips on screen (`relation.strength` = 2.5). |
| 6.21 | 2 | 01 26%, 09 25%, 02 18%, 18 8%, 11 4%, 11 others 19% together | **02** | Draw over the free clips (3 on screen left out), attracted to the clips on screen (`relation.strength` = 2.5). |
| 10.67 | 1 | 01 47%, 09 25%, 18 8%, 05 4%, 11 3%, 10 others 14% together | **09** | Draw over the free clips (3 on screen and 1 cooling down left out), attracted to the clips on screen (`relation.strength` = 2.5). |
| 11.17 | 3 | 01 58%, 18 16%, 11 5%, 16 4%, 07 3%, 9 others 15% together | **01** | Draw over the free clips (3 on screen and 2 cooling down left out), attracted to the clips on screen (`relation.strength` = 2.5). |
| 12.04 | 2 | 18 30%, 11 11%, 16 10%, 07 8%, 10 8%, 8 others 33% together | **05** | Draw over the free clips (3 on screen and 3 cooling down left out), attracted to the clips on screen (`relation.strength` = 2.5). |
| 14.83 | 1 | 18 20%, 10 13%, 07 11%, 16 10%, 11 9%, 7 others 37% together | **18** | Draw over the free clips (3 on screen and 4 cooling down left out), attracted to the clips on screen (`relation.strength` = 2.5). |
| 16.29 | 2 | 16 21%, 07 17%, 17 14%, 11 14%, 04 10%, 6 others 24% together | **04** | Draw over the free clips (3 on screen and 5 cooling down left out), attracted to the clips on screen (`relation.strength` = 2.5). |
| 19.04 | 1 | 16 29%, 17 22%, 07 21%, 11 12%, 10 7%, 5 others 10% together | **11** | Draw over the free clips (3 on screen and 6 cooling down left out), attracted to the clips on screen (`relation.strength` = 2.5). |

Each loop in turn: loop 1 15 → 09 → 18 → 11; loop 2 13 → 02 → 05 → 04; loop 3 14 → 01.

### Preset `phasing`

Drifting clocks (clocking free): every loop plays at the master rate and starts in unison, but each is detuned by a seeded drift of at most 1/100, so the loops slide slowly out of phase with one another. The clips are chosen as in sticky.

Reproduce: `python3 -m tools.media.play_examples --mode phasing`. The same configuration on your own clips: `python3 -m tools.media.play_state --root ROOT --mode phasing --n 3 --duration 20 --seed 7`.

| t (s) | Loop | Candidates and odds | Shown | Why |
| --- | --- | --- | --- | --- |
| 0 | 3 | 19 clips, 5% each | **14** | First loop placed (the placement order is seeded): nothing is on screen to relate to, so a uniform draw over the free clips. |
| 0 | 1 | 01 23%, 09 18%, 13 18%, 02 15%, 11 5%, 13 others 21% together | **15** | Draw over the free clips (1 on screen left out), attracted to the clips on screen (`relation.strength` = 2.5). |
| 0 | 2 | 01 24%, 09 17%, 02 16%, 13 13%, 18 7%, 12 others 23% together | **13** | Draw over the free clips (2 on screen left out), attracted to the clips on screen (`relation.strength` = 2.5). |
| 6.21 | 2 | 01 26%, 09 25%, 02 18%, 18 8%, 11 4%, 11 others 19% together | **02** | Draw over the free clips (3 on screen left out), attracted to the clips on screen (`relation.strength` = 2.5). |
| 10.67 | 1 | 01 47%, 09 25%, 18 8%, 05 4%, 11 3%, 10 others 14% together | **09** | Draw over the free clips (3 on screen and 1 cooling down left out), attracted to the clips on screen (`relation.strength` = 2.5). |
| 11.17 | 3 | 01 58%, 18 16%, 11 5%, 16 4%, 07 3%, 9 others 15% together | **01** | Draw over the free clips (3 on screen and 2 cooling down left out), attracted to the clips on screen (`relation.strength` = 2.5). |
| 12.04 | 2 | 18 30%, 11 11%, 16 10%, 07 8%, 10 8%, 8 others 33% together | **05** | Draw over the free clips (3 on screen and 3 cooling down left out), attracted to the clips on screen (`relation.strength` = 2.5). |
| 14.83 | 1 | 18 20%, 10 13%, 07 11%, 16 10%, 11 9%, 7 others 37% together | **18** | Draw over the free clips (3 on screen and 4 cooling down left out), attracted to the clips on screen (`relation.strength` = 2.5). |
| 16.29 | 2 | 16 21%, 07 17%, 17 14%, 11 14%, 04 10%, 6 others 24% together | **04** | Draw over the free clips (3 on screen and 5 cooling down left out), attracted to the clips on screen (`relation.strength` = 2.5). |
| 19.04 | 1 | 16 29%, 17 22%, 07 21%, 11 12%, 10 7%, 5 others 10% together | **11** | Draw over the free clips (3 on screen and 6 cooling down left out), attracted to the clips on screen (`relation.strength` = 2.5). |

Each loop in turn: loop 1 15 → 09 → 18 → 11; loop 2 13 → 02 → 05 → 04; loop 3 14 → 01.

### Shape `playlist` (no preset uses it)

A shuffled deck dealt to the loops: every clip is shown once before any clip repeats.

Reproduce: `python3 -m tools.media.play_examples --mode playlist`. The same configuration on your own clips: `python3 -m tools.media.play_state --root ROOT --mode sticky --set path.shape=playlist --set relation.strength=0 --n 3 --duration 20 --seed 7`.

| t (s) | Loop | Candidates and odds | Shown | Why |
| --- | --- | --- | --- | --- |
| 0 | 3 | 11, the only candidate | **11** | The next card of the deck (deck 1 is shuffled now, from the seed); 18 cards left before the next shuffle. |
| 0 | 1 | 10, the only candidate | **10** | The next card of the deck; 17 cards left before the next shuffle. |
| 0 | 2 | 17, the only candidate | **17** | The next card of the deck; 16 cards left before the next shuffle. |
| 6.21 | 2 | 12, the only candidate | **12** | The next card of the deck; 15 cards left before the next shuffle. |
| 10.67 | 1 | 18, the only candidate | **18** | The next card of the deck; 14 cards left before the next shuffle. |
| 11.17 | 3 | 09, the only candidate | **09** | The next card of the deck; 13 cards left before the next shuffle. |
| 12.04 | 2 | 03, the only candidate | **03** | The next card of the deck; 12 cards left before the next shuffle. |
| 14.83 | 1 | 07, the only candidate | **07** | The next card of the deck; 11 cards left before the next shuffle. |
| 16.29 | 2 | 20, the only candidate | **20** | The next card of the deck; 10 cards left before the next shuffle. |
| 19.04 | 1 | 16, the only candidate | **16** | The next card of the deck; 9 cards left before the next shuffle. |

Each loop in turn: loop 1 10 → 18 → 07 → 16; loop 2 17 → 12 → 03 → 20; loop 3 11 → 09.

### Shape `follow` (no preset uses it)

Each loop walks from its own current clip to a related one (gravity to its own thread only).

Reproduce: `python3 -m tools.media.play_examples --mode follow`. The same configuration on your own clips: `python3 -m tools.media.play_state --root ROOT --mode sticky --set path.shape=follow --n 3 --duration 20 --seed 7`.

| t (s) | Loop | Candidates and odds | Shown | Why |
| --- | --- | --- | --- | --- |
| 0 | 3 | 19 clips, 5% each | **14** | First loop placed (the placement order is seeded): nothing is on screen to relate to, so a uniform draw over the free clips. |
| 0 | 1 | 18 clips, 6% each | **18** | Uniform draw over the free clips (1 on screen left out). |
| 0 | 2 | 17 clips, 6% each | **15** | Uniform draw over the free clips (2 on screen left out). |
| 6.21 | 2 | 01 23%, 09 15%, 02 15%, 05 14%, 13 8%, 11 others 25% together | **02** | Draw over the free clips (3 on screen left out), weighed by relation to this loop's own clip (`relation.strength` = 2.5). |
| 10.67 | 1 | 16 36%, 17 16%, 07 11%, 09 10%, 04 9%, 10 others 18% together | **16** | Draw over the free clips (3 on screen and 1 cooling down left out), weighed by relation to this loop's own clip (`relation.strength` = 2.5). |
| 11.17 | 3 | 01 31%, 09 25%, 13 25%, 11 7%, 07 4%, 9 others 9% together | **09** | Draw over the free clips (3 on screen and 2 cooling down left out), weighed by relation to this loop's own clip (`relation.strength` = 2.5). |
| 12.04 | 2 | 01 68%, 13 20%, 05 5%, 11 1%, 12 1%, 8 others 5% together | **01** | Draw over the free clips (3 on screen and 3 cooling down left out), weighed by relation to this loop's own clip (`relation.strength` = 2.5). |
| 14.83 | 1 | 07 47%, 17 25%, 04 11%, 10 10%, 11 3%, 7 others 3% together | **17** | Draw over the free clips (3 on screen and 4 cooling down left out), weighed by relation to this loop's own clip (`relation.strength` = 2.5). |
| 16.29 | 2 | 13 74%, 11 5%, 03 5%, 07 4%, 12 3%, 6 others 10% together | **05** | Draw over the free clips (3 on screen and 5 cooling down left out), weighed by relation to this loop's own clip (`relation.strength` = 2.5). |
| 19.04 | 1 | 07 59%, 04 16%, 10 14%, 12 5%, 11 3%, 5 others 3% together | **07** | Draw over the free clips (3 on screen and 6 cooling down left out), weighed by relation to this loop's own clip (`relation.strength` = 2.5). |

Each loop in turn: loop 1 18 → 16 → 17 → 07; loop 2 15 → 02 → 01 → 05; loop 3 14 → 09.

### Shape `pingpong` (no preset uses it)

Sweep the capture-time order end to end and back (four places per change, so the example reaches an end).

Reproduce: `python3 -m tools.media.play_examples --mode pingpong`. The same configuration on your own clips: `python3 -m tools.media.play_state --root ROOT --mode sticky --set order.axis=captured_at --set path.shape=pingpong --set path.step=4 --set relation.strength=0 --set timing.novelty=0 --set timing.recency=0 --set timing.cooldown=0 --n 3 --duration 20 --seed 7`.

Order by `captured_at`, ascending: r0 11 (2023-02-03), r1 12 (2023-03-05), r2 17 (2023-05-22), r3 05 (2023-05-30), r4 04 (2023-09-06), r5 09 (2023-11-12), r6 20 (2023-11-17), r7 18 (2023-11-23), r8 14 (2024-02-21), r9 16 (2024-02-28), r10 02 (2024-05-19), r11 13 (2024-07-13), r12 15 (2024-07-24), r13 01 (2024-10-01), r14 07 (2024-11-21), r15 10 (2024-11-22). 03, 06, 19 have no value on the axis and are left out (`order.missing` = `exclude`).

| t (s) | Loop | Candidates and odds | Shown | Why |
| --- | --- | --- | --- | --- |
| 0 | 1 | 11 (r0), the only candidate | **11** (r0) | Start at r0: loop 1 starts 0 × 16 ÷ 3 places in, rounded down (`path.spread` = `even`). |
| 0 | 2 | 09 (r5), the only candidate | **09** (r5) | Start at r5: loop 2 starts 1 × 16 ÷ 3 places in, rounded down (`path.spread` = `even`). |
| 0 | 3 | 02 (r10), the only candidate | **02** (r10) | Start at r10: loop 3 starts 2 × 16 ÷ 3 places in, rounded down (`path.spread` = `even`). |
| 6.21 | 2 | 16 (r9), the only candidate | **16** (r9) | From r5 to r9, 4 places at a time (`path.step` = 4). |
| 10.67 | 1 | 04 (r4), the only candidate | **04** (r4) | From r0 to r4, 4 places at a time (`path.step` = 4). |
| 11.17 | 3 | 07 (r14), the only candidate | **07** (r14) | From r10 to r14, 4 places at a time (`path.step` = 4). |
| 12.04 | 2 | 01 (r13), the only candidate | **01** (r13) | From r9 to r13, 4 places at a time (`path.step` = 4). |
| 14.83 | 1 | 14 (r8), the only candidate | **14** (r8) | From r4 to r8, 4 places at a time (`path.step` = 4). |
| 16.29 | 2 | 16 (r9), the only candidate | **16** (r9) | From r13 to r9, 4 places at a time (`path.step` = 4); the cursor turns round at the end of its zone (r0 to r15); passed r13 (01, already on this loop), which it may not show. |
| 19.04 | 1 | 15 (r12), the only candidate | **15** (r12) | From r8 to r12, 4 places at a time (`path.step` = 4). |

Each loop in turn: loop 1 11 → 04 → 14 → 15; loop 2 09 → 16 → 01 → 16; loop 3 02 → 07.

### Shape `diverge` (no preset uses it)

Start in the middle of the capture-time order and move out toward both ends.

Reproduce: `python3 -m tools.media.play_examples --mode diverge`. The same configuration on your own clips: `python3 -m tools.media.play_state --root ROOT --mode sticky --set order.axis=captured_at --set path.shape=diverge --set relation.strength=0 --set timing.novelty=0 --set timing.recency=0 --set timing.cooldown=0 --n 3 --duration 20 --seed 7`.

Order by `captured_at`, ascending: r0 11 (2023-02-03), r1 12 (2023-03-05), r2 17 (2023-05-22), r3 05 (2023-05-30), r4 04 (2023-09-06), r5 09 (2023-11-12), r6 20 (2023-11-17), r7 18 (2023-11-23), r8 14 (2024-02-21), r9 16 (2024-02-28), r10 02 (2024-05-19), r11 13 (2024-07-13), r12 15 (2024-07-24), r13 01 (2024-10-01), r14 07 (2024-11-21), r15 10 (2024-11-22). 03, 06, 19 have no value on the axis and are left out (`order.missing` = `exclude`).

| t (s) | Loop | Candidates and odds | Shown | Why |
| --- | --- | --- | --- | --- |
| 0 | 1 | 02 (r10), the only candidate | **02** (r10) | Start at r10: loop 1 starts beside the middle and heads for the low end (zone r0 to r10). |
| 0 | 2 | 13 (r11), the only candidate | **13** (r11) | Start at r11: loop 2 starts beside the middle and heads for the high end (zone r11 to r15). |
| 0 | 3 | 16 (r9), the only candidate | **16** (r9) | Start at r9: loop 3 starts beside the middle and heads for the low end (zone r0 to r10). |
| 6.21 | 2 | 15 (r12), the only candidate | **15** (r12) | From r11 to r12. |
| 10.67 | 1 | 14 (r8), the only candidate | **14** (r8) | From r10 to r8; passed r9 (16, on screen), which it may not show. |
| 11.17 | 3 | 18 (r7), the only candidate | **18** (r7) | From r9 to r7; passed r8 (14, on screen), which it may not show. |
| 12.04 | 2 | 01 (r13), the only candidate | **01** (r13) | From r12 to r13. |
| 14.83 | 1 | 20 (r6), the only candidate | **20** (r6) | From r8 to r6; passed r7 (18, on screen), which it may not show. |
| 16.29 | 2 | 07 (r14), the only candidate | **07** (r14) | From r13 to r14. |
| 19.04 | 1 | 09 (r5), the only candidate | **09** (r5) | From r6 to r5. |

Each loop in turn: loop 1 02 → 14 → 20 → 09; loop 2 13 → 15 → 01 → 07; loop 3 16 → 18.
<!-- END GENERATED: worked-examples -->

## Guarantees

All of these are tested on synthetic pools.

- Identical pool, seed and configuration give a byte-identical state, independent of pool
  order and of `PYTHONHASHSEED` (child processes with different values are compared).
- A different seed gives a different state (the seed is stored in it), and a different composition for every
  built-in mode that draws something at random (hold lengths, random, playlist and follow picks, scored choices,
  the candidate sample). The exception is `round_clips`: a sequential base with window 0, fixed 4 s holds and a
  canon that starts at the oldest clip draws nothing, so every seed shows the same clips at every frame, and only
  the `seed` field and the reroll encoding in the state change
  (`test_the_states_always_differ_but_the_composition_differs_for_every_preset_except_round_clips`).
- If fewer eligible clips exist than loops the call fails; no filler and no duplicated clip is
  ever created, and one clip is never on two loops at once.
- The `sticky` preset is deterministic and equals the score-everything path **while the eligible
  pool has at most `limits.max_candidates` clips (400 by default)**: inside that condition no
  free pool can reach the limit, so any limit at or above it gives the identical state. Above it
  the engine scores a seeded sample of the free clips and the state differs from the
  score-everything state (see [GRAVITY](GRAVITY.md); raising the limit to its maximum of 5,000
  restores score-everything only while the eligible pool has at most 5,000 clips). It does **not**
  reproduce the output of the earlier, pre-play-mode gravity scheduler any more. That held until
  the exclusion rules were tightened (a clip with no safety verdict is now excluded) and then
  until the `relation.independence` fix, which changed every gravity-scored pick on purpose: a
  loop's own thread is now the clip it is showing, not the clip two changes back. The digests
  pinned in `test_play_modes.py` were re-pinned to the current output after each of those two
  changes, so they catch future drift; they are not a comparison with the older implementation
  (`test_sticky_and_schedule_gravity_match_the_pinned_digests`). `schedule_gravity` remains as a
  wrapper over the same engine, and the equality with the score-everything path inside the
  condition is tested by
  `test_the_score_everything_equality_holds_while_every_free_pool_fits_in_max_candidates`.
- Selection uses integer arithmetic after each affinity component is quantised, and an integer
  softmax, so no floating-point rounding decides a pick and a port can match exactly.
- Every generated state passes `validate_state`, round-trips through `save_state` and
  `load_state`, and compiles with `compile_plan` to the scheduled sources. The generator counts
  the spans `compile_plan` will produce (exactly: `play_encode.count_plan_spans`, checked
  against the real plan on many varied states) and refuses a state with more than 1,024 spans
  per loop (`composition.MAX_SEGMENTS`), before `validate_state` and before anything is
  written. The message gives the spans needed against the 1,024 allowed per loop and says
  which cause dominates, counted on that very state. A shorter `--duration` always helps. Spans
  also come from every loop reaching the end of its clip, which repeats every
  `clip length / rate` seconds whatever the holds are, so when clip ends dominate (the usual
  case for the default `sticky` mode on long runs of short clips) only a shorter duration or
  longer source clips help, and a larger `timing.hold_min` does not. A larger hold floor is
  suggested only when source changes (the holds) dominate. Fewer loops and a lower fps never
  help: the limit grows with the loop count and spans follow seconds, not frames. The offline
  renderer has a separate, stricter limit on whole-state segments (see "The renderer limit").
- An integer seed must be within plus or minus 2**53 - 1, so it survives JSON unchanged; larger
  values are given as strings (the command keeps a longer number as a string).
- Seed text follows one rule on every path (`--seed`, `--set seed=` and the seed in `--config` and
  `--presets-file` files): text that is exactly an integer written the canonical way (an optional `-`, no
  leading zeros, ASCII digits, within the limit above) becomes that integer, and everything else stays a
  string. So `7` and `-7` are integers while `007`, `-0`, `+7` and `1.5` are strings, and each gives the same
  state whichever way it is passed. (`-0` is a string because the integer 0 is written `0`.) Code that calls
  `schedule_play(seed=...)` or `validate_config` with a Python value is not text: `1` and `"1"` stay different.
- A string seed must be encodable as UTF-8. A lone surrogate (an invalid byte in a command-line argument
  decodes to one) is refused by `validate_config` with a message that does not echo the text.
- Excluded clips never appear in a pool, an order, a bank, a source list, an event or the shown
  timeline.
- Work is bounded: the request is refused before anything is built when the estimated events
  exceed `limits.max_events` or the estimated scoring work exceeds `limits.max_score_ops`; at
  most `limits.max_candidates` clips are scored per change (a larger free pool is sampled by a
  seeded draw, so output stays reproducible); holds and beats have a floor of 0.25 s.
- A base state that carries events or loop trims is refused, never silently stripped.

## Seeds and repeatability

Every play mode chooses its clips from one seed. The same library, mode and seed always produce
the same state, byte for byte. There is no unseeded path: when no seed is given, the mode's own
`seed` is used, and the starting value is `0`.

### Giving a seed

| Where | Example | Notes |
| --- | --- | --- |
| Command line | `--seed 7` | Highest precedence: overrides the mode, `--config` and `--set`. |
| A single value | `--set seed=night-walk` | The same as `--seed`. |
| Configuration or presets file | `{"seed": 7}` at the top level of the config | A preset can carry its own seed. |
| A replayed record | `--config play-state.play.json` | The record holds the seed it was made with. |
| Python | `schedule_play(pool, n, config, seconds, fps, seed=7)` | `seed=None` keeps `config["seed"]`. |

A seed is an integer within plus or minus 2**53 - 1, or a string of at most 200 characters. Text
follows one rule everywhere (see "Guarantees"): `7` is the integer 7, while `007` and `night-walk`
are strings. The command prints the seed it used (`config: sha256=... seed=7`), and the
`.play.json` record keeps it, so any run can be repeated later.

### What the seed decides, and what it does not

The seed decides every random draw: hold lengths, the clip a `random`, `playlist` or `follow`
loop picks, the scored choice in the relation modes, the shuffle when `order.axis` is `none`, the
places of clips that `order.missing = random` inserts, and the sample taken when the free clips
outnumber `limits.max_candidates`.

The result depends only on the eligible clips (their ids and tags), the resolved configuration,
the seed, the loop count, the duration and the fps. It does **not** depend on:

- the order in which the library lists its clips;
- clips the exclusion rules remove: adding untagged or flagged clips to a library leaves every
  mode's state byte-identical (`test_adding_untagged_clips_to_a_library_changes_nothing_in_any_mode`);
- `PYTHONHASHSEED`, the machine or the process.

Changing the seed changes the state of every mode. It changes which clips play in every mode except
`round_clips`, which draws nothing at random, so the seed only changes the stored `seed` field and
the reroll encoding.

### Libraries at the edges

Each case below is tested for every built-in preset in `test_play_mode_edges.py`:

| Library | What every mode does |
| --- | --- |
| Empty | Refused: `need 2 eligible distinct clips, have 0; no filler is created` (with the loop count you asked for), at every N and with strips layouts (`test_every_mode_refuses_an_empty_library_with_the_same_message`). |
| Every clip excluded | Refused with the same message, followed by the reasons as counts only, for example `(12 excluded: safety 12)`. No clip id appears in the message (`test_a_library_whose_every_clip_is_excluded_is_refused_with_counted_reasons`). |
| One clip | Refused: `have 1`. One clip is never shown on two loops, and a single loop is not a play state (N = 1 is refused even on strips) (`test_every_mode_refuses_a_single_clip_and_never_shows_it_twice`). |
| As many clips as loops | Plays, with every clip on screen the whole time, except the two rounds. They refuse it explicitly: `round_clips` needs more clips than loops for its delayed canon, and `round_tags` needs a shot value shared by more clips than loops (`test_a_library_of_exactly_n_clips_plays_both_clips_in_every_mode_that_can`). |
| Only untagged clips | Refused by default (`untagged N` in the reasons), because a clip with no safety verdict is never shown. Tag the clips first (`tools.media.tag_clips`) (`test_a_library_of_only_untagged_clips_is_refused_by_default_in_every_mode`). |
| Untagged clips, admitted | With `exclusion.require_safety_clear = false` and `untagged_policy = allow`, untagged clips play on their measured features alone and stay repeatable under the seed. `round_tags` refuses, because it has no shot tags to follow (`test_untagged_clips_play_repeatably_under_a_seed_when_admitted`). |
| Very large (12,000 clips) | Byte-identical for the same seed whatever the listing order, with no clip duplicated, and the seed still changes the picks (`test_every_mode_repeats_byte_for_byte_on_a_very_large_library_listed_in_any_order`). |

The refusal for a library that is too small comes before anything else is built, so an ordered mode
does not blame `order.axis` when the real problem is that no clip is eligible.

## Privacy rules

- The pool is filtered before anything else is built. A clip is excluded when:
  - its id is in `exclusion.exclude_ids` (letter case is ignored);
  - safety is required (the default) and the record needs review, carries an error code (any
    value that is not null, however falsy: `""`, `0`, `false`, `[]`), or has a safety verdict
    other than `clear`. A refused record is excluded before anything else, and the error text
    is never read;
  - **safety is required and the clip has no safety verdict at all (never tagged): it is
    excluded under either `untagged_policy`** (reason `untagged`). This is a deliberate
    tightening: until the review of this lane, `untagged_policy = allow` showed such clips;
  - a tagged record has an analysis that sanitises to nothing (reason `safety` while safety is
    required);
  - a privacy flag in `exclusion.exclude_privacy_flags` is set, or `people.minors_apparent` is
    set while `exclusion.exclude_minors` is on;
  - one of those flags, or the sharing rating, is **present but malformed** (a list, an object,
    a string longer than 40 characters, null for a flag, or any rating that is not `low`,
    `moderate` or `high`): reasons `privacy_invalid`, `minors_invalid`, `sharing_invalid`.
    Intake keeps an explicit invalid marker instead of dropping the value, and a malformed
    value is excluded under either policy and is never read as permission. The same holds for
    a whole `privacy` or `people` section that is present but is not an object (a list, a
    string, a number, null): `privacy_invalid` (always) and `minors_invalid` (while
    `exclusion.exclude_minors` is on), under either policy and every sharing limit. Only a
    section that is absent is "unknown";
  - `sharing_sensitivity` is above `exclusion.max_sharing_sensitivity`;
  - something about a clip that DOES carry a clear verdict is unknown and the policy is
    `exclude`: a missing sharing rating (`sharing_unknown`), a missing or absent privacy flag
    or section (`privacy_unknown`), a missing `minors_apparent` or `people` section
    (`minors_unknown`). With `allow` these pass;
  - safety is not required, the clip is untagged and the policy is `exclude` (`untagged`);
  - it has no valid sha256 or duration.

  `untagged_policy` therefore governs only what is unknown about a clip that carries a clear
  verdict, and never-tagged clips when `require_safety_clear` is off.
- Exclusion follows content. Every other record carrying the sha256 of an excluded clip is
  excluded as well, with a reason that does not name the other id. The command also reads the
  export receipt of every id in `exclusion.exclude_ids`, tagged or not, so a clip that was
  exported but never tagged still hides its byte-identical copies. An id is matched to its
  `originals/` directory by comparing letter-case-folded names against a listing of
  `originals/`, never by asking the volume to resolve a differently spelled path, so the
  result is the same on a case-sensitive and a case-insensitive volume. For this exclusion
  direction only, the receipt is read leniently and a symlinked `originals/<id>/` (or
  `originals/`) is read through: reading can only add a digest to the hidden set, so it fails
  closed, and the id counts as an existing clip. Every `files[].sha256` in the receipt is
  hidden even when the clip's media file is missing or a link, its `.done` is a link, or its
  duration is text. The same holds for a tagged clip that is skipped because its receipt fails
  the display checks: if its own tag would exclude it (unsafe verdict, minors apparent, a
  privacy flag, a sharing rating over the limit, or a malformed record that cannot be judged),
  its receipt digests are hidden too, so its byte-identical copies stay out; a clean clip with
  a broken receipt hides nothing. Showing media stays strict and refuses all of those (see
  below). A directory that resolves into a `.photoslibrary` package (letter case and Unicode folded, as
  for `--root`) is never read: the run is refused with nothing written. `originals/` is listed
  once per run, however many ids are excluded, and each id list (`exclusion.exclude_ids`,
  `relation.anchors`) holds at most 10,000 ids.
- An exclude id that matches no clip in the pool is never silent. A listed id that is a typo
  excludes nothing, so the command counts such ids and prints `warning: N exclude id(s) match
  no clip in the pool; those are NOT excluded` on standard error, with how many of them are one
  character away from a pool id. An id given with `--exclude-id` that matches no clip (no pool
  record and no `originals/<id>/` directory) is an error: exit non-zero, nothing written. Both messages give
  counts, never the id.
- Only opaque ids matching `[A-Za-z0-9_-]{1,80}` enter the pool. Tag text is reduced to a
  whitelist of controlled vocabulary and numbers on intake: captions, sharing notes, safety
  reasons and error messages are never read into the pool or written to the state, the record
  or the output.
- The command prints counts and digests only: no ids, no captions, no file names, and the
  report holds counts by reason, never a per-id classification.
- A malformed record is skipped and counted, never fatal and never named.
- Output goes only under `var/work/` or outside every Git working tree, through an exclusive
  temporary file and an atomic replace that never follows a planted symlink. Case-variant
  paths, sibling worktrees, `.photoslibrary` packages and tracked files are refused. The destination is checked when
  the command starts and again, with the same guard, immediately before each of the two writes (the state, then the
  record): a folder on the path that was swapped for a link into a tracked directory or a Photos package while the
  pool was loading is refused with nothing written. If the swap happens between the two writes, the state is already
  down and the record is refused. The remaining window between a check and its write is a few instructions, not minutes.
- A root must not be the checkout or inside a Photos library package, and a root inside a Git
  working tree must be ignored by Git (for example under `var/`). The ignore check runs `git` with every `GIT_*`
  environment variable removed, so `GIT_DIR`, `GIT_WORK_TREE` and the like cannot point it at another repository. Inside the root, a symlinked
  `originals/` or `originals/<id>/` is never followed: the clip is skipped and counted as
  `no_usable_export_receipt` before its receipt is opened (a link could lead into a Photos
  library or another tree). `play_state` also refuses to run, exit non-zero with nothing
  written, when `analysis/`, `analysis/tags/` or `analysis/index/` is a link or resolves outside
  the root, so records cannot be fed in from another tree. `index_clips` refuses a symlinked `originals/`, and refuses to write
  when `analysis/` or `analysis/index/` is a link, is not a real directory, resolves elsewhere
  or holds `.git`, so it can never write into another repository's tracked files.
  Every index file it writes also passes through the same destination guard as `--out` (under `var/work/` or outside
  every Git working tree; Photos library names are compared after Unicode case folding), at the moment of the write, so a
  link planted mid-run is caught too. A root inside an ignored directory of a working tree can therefore be read but not indexed.
- Trust boundary of the media digests: by default the sha256 of a clip is the one the exporter
  wrote into its `.done` receipt after copying and hashing the file; the command does not read
  the media bytes (that would cost time proportional to the whole corpus). A file replaced
  after export without rewriting its receipt would therefore carry a stale digest, and content
  exclusion would not see it. `--verify-media` checks each file's size and SHA-256 against its
  receipt and skips mismatches as `no_usable_export_receipt`; use it before a shared build.
  Someone who can change files under `originals/` can also edit the tag records.

## Cost and limits

Start-up, time to first frame, clip-switch time and memory for every mode on a 30,000-clip synthetic
library, and the budget test that keeps them from regressing, are in [PLAY_PERFORMANCE](PLAY_PERFORMANCE.md).

Scheduling cost is dominated by affinity scoring: at each change, every candidate (at most
`limits.max_candidates`) is scored against the clips on the other loops. The affinity model
prepares each clip once per pool (terms already weighted by their IDF, palettes with their
share totals, categorical tags interned) and memoises the categorical components per pair of
tag combinations. This produces the same integers as the plain per-pair functions: a test
compares the two paths on every pair of a fixed synthetic pool, with default, signed and
malformed inputs, and the state digest was unchanged on the pools and presets measured (measured on 2026-11-05, not regenerated by the drift guards).

Measured on 2026-11-05 (every figure in this subsection, the digest included, is hand-written and is not regenerated by the drift guards: `python3 -m tools.media.play_docs` and `measure_gravity --check` do not run it) with the real command on synthetic pools of 6,500 records, `--n 7 --duration 600
--fps 24 --seed 1` with the default `sticky` mode, on a shared 10-core machine whose load
average was 8 to 10 (so absolute times vary run to run; the figures are single runs, all of
them listed). The pools are built from the repository's synthetic generator (no real media),
from the repository root:

```sh
# mixed pool: 6,500 records, 554 of them untagged (no analysis), 5,946 tagged
python -c "import sys; sys.path[:0]=['.','src']; from pathlib import Path; \
from tools.media.test_play_state import build_root; build_root(Path('var/work/root6500'), 6500)"
# tagged-only pool: the same generator, keeping only the 5,946 records that carry an analysis
python -c "import sys; sys.path[:0]=['.','src']; from pathlib import Path; \
from tools.media.test_play_state import add_clip; from simvltanea.authoring.test_gravity_pool import make_pool; \
[add_clip(Path('var/work/root6500t'), r['id'], r) for r in make_pool(6500) if r['analysis'] is not None]"
# the run (repeat per root); /usr/bin/time -l reports wall, user CPU and peak memory
/usr/bin/time -l python -m tools.media.play_state --root var/work/root6500t \
  --out var/work/out/state.json --n 7 --duration 600 --fps 24 --seed 1
```

Untagged clips are excluded by default (a clip with no safety verdict is never shown; see
"Privacy rules"), and this changes the output for any pool that contains untagged records:
state digests from before that change cannot be compared with current ones. Both pools give
5,253 eligible clips and the same state, `sha256` `f26635daffe79d8061a5aacb40ce427a1e7696f2bcaa35b34133e4e9a8195e9b`
(523 sources, 37,719 events, 2,539 render segments). That digest is from after the fix to
`relation.independence`, which changed every gravity-scored state (it was
`9b7426e52abf8610b4a1458cbf8c5dab5b951452422a4bc3800d4f82ac836b6b`, 40,244 events and 2,523 segments
before; with only that fix reverted, the current code reproduces the old digest); on the mixed pool 1,247 records are excluded (864
safety, 109 minors, 123 privacy flags, 151 sharing sensitivity; the 554 untagged records are
counted under safety because the synthetic ones carry a tagger refusal code), on the
tagged-only pool 693 are.

| Run | Wall time | User CPU time | Peak memory |
| --- | --- | --- | --- |
| Default, mixed pool (3 runs) | 15.5 s, 16.9 s, 17.1 s | 12.4 s, 13.3 s, 13.5 s | 148 MB, 139 MB, 143 MB |
| Default, tagged-only pool (3 runs) | 16.2 s, 18.1 s, 16.4 s | 13.2 s, 14.5 s, 13.4 s | 135 MB, 129 MB, 143 MB |
| Default, tagged-only pool, after the independence fix (1 run, load average 8.5) | 15.7 s | 13.4 s | 147 MB |
| Default, mixed pool, after the independence fix (1 run) | 13.0 s | 12.4 s | 145 MB |
| Reference path, tagged-only pool (2 runs) | 27.8 s, 24.4 s | 22.6 s, 21.1 s | 127 MB, 138 MB |

The reference path is the plain per-pair component functions (`affinity_milli_uncached`)
substituted for the prepared path for that run only; it produced the identical state digest.
The `validate_state` of the repository grows super-linearly with events, which is why the
event budget exists.

### The renderer limit (L8)

The offline renderer (`render_triptych`) stops with "composition exceeds segment resource
guard" when a state needs more than 1,024 render segments (`composition.MAX_SEGMENTS`).
**A 10-minute state with 7 loops generated with default settings does not render offline.**
Measured on synthetic pools with the `sticky` mode, N=7, 600 s, seed 1 (reproduce with
`play(cfg("sticky"), 7, 600, 1, pool=N)` from `test_play_support.py`): 2,455 segments on a pool of
120 clips and 2,536 on a pool of 1,000 (re-measured after the independence fix; 2,489 and 2,503 before it; measured on 2026-11-05, not regenerated by the drift guards). `compile_plan` has a
separate, looser limit: at most 1,024 spans per loop (`composition.MAX_SEGMENTS` times the
loop count in total), where a span starts at a source change or a wrap of that one loop. The
renderer's limit is on the whole state (a segment starts whenever ANY loop changes or wraps),
which is why a 10-minute N=7 default state passes `compile_plan`'s limit (about 400 spans per
loop) and fails the renderer's. A state over `compile_plan`'s limit is refused by the command
(see "Guarantees"); a state over only the renderer's limit is written, because it still previews with
`compile_plan` (that is the default: `limits.refuse_unrenderable` is false), and the command then prints
a loud, exact warning on standard error:

```text
WARNING: NOT RENDERABLE OFFLINE: this state needs 1243 render segments and the offline renderer allows 1024 (219 over); ...
```

`report.renderable` (and `renderable` in the `.play.json` record) is always judged against
`composition.MAX_SEGMENTS`, 1,024, whatever the configuration says. `limits.max_render_segments` can only be
LOWER than that constant (a larger value is refused when the configuration is validated, so it can no longer
mark an unrenderable state renderable). A lower value is your own ceiling: when the state is over it the
command prints a second, milder warning, and `--set limits.refuse_unrenderable=true` refuses the state at
that ceiling (at 1,024 when you did not lower it). The report carries `configured_render_segment_limit` and
`over_configured_limit` next to the renderer's own `render_segment_limit`.

A render segment starts at frame 0, at every frame where any loop changes its source, and
wherever a loop's local clock wraps past the end of its current clip. Because every loop
wraps every `clip length / rate` seconds, the count grows with the loop count and the duration
and falls with longer clips; hold settings matter less, since wraps dominate.
`play_encode.render_segment_bound` computes a bound from settings alone:

```text
changes per loop <= (frames - 1) // hold_frames + 1          (hold_frames from timing.hold_min)
segments <= 1 + sum over loops of (2 * changes + 1 + seconds * rate / shortest_clip)
```

and `render_segment_estimate` gives the expected count, `1 + seconds * sum(rate / mean_clip +
1 / mean_hold)`. The bound held against the exact count in every case tested; the estimate
landed within 15 percent in the test and within about 6 percent in the measurements (measured on 2026-11-05, not regenerated by the drift guards). The table
gives the longest whole-second duration for which the count stays within 1,024, using the
default authored layouts and their loop rates, with swaps off. "Guaranteed" comes from the
bound; "typical" is the estimate with a 10 percent margin for clips averaging 2.4 s and the
default 4 to 12 s holds, and is not a guarantee. Durations are capped at 600 s.

<!-- BEGIN GENERATED: segments -->
| Loops (N) | Typical estimate | Guaranteed: holds from 4 s, clips from 1.5 s | Guaranteed: holds from 12 s, clips from 1.5 s | Guaranteed: holds from 4 s, clips from 3 s |
| --- | --- | --- | --- | --- |
| 2 | 600 s | 428 s | 594 s | 600 s |
| 3 | 540 s | 280 s | 384 s | 396 s |
| 4 | 395 s | 204 s | 280 s | 292 s |
| 5 | 305 s | 160 s | 217 s | 230 s |
| 6 | 250 s | 132 s | 178 s | 188 s |
| 7 | 210 s | 110 s | 147 s | 160 s |
<!-- END GENERATED: segments -->

What was actually rendered: a 12 s state with N=3 (20 segments) generated by the command from
14 synthetic clips rendered with `render_triptych` and ffmpeg at 360 by 640 into a 24 fps,
288-frame, 12.0 s file. The 600 s, N=7 state generated from the same 14 clips needed 2,260
segments (counted before the independence fix; not re-run, and not regenerated by the drift guards) and the renderer refused it with the guard message above. No longer state was
rendered, so the table is derived from the counting rule in the code, not from long renders.

## The cue event

`cue` pins one loop to one named source: `{"op": "cue", "frame": F, "loop": "loop-3", "source": "clip-id"}`.
It replaces a run of `reroll` events searched until the hash lands on the wanted clip, so a clip change costs one
event, not about one per bank clip. It applies in array order at its frame, exactly as a `swap` pin does: the loop
shows `source` from that frame until the next `reroll`, `cue` or `swap` touches it, and the source must still fit the
loop's trim. The source must be one of the state's sources; it need not be in the loop's bank.

Versioning, so nothing existing changes:

- A state that carries no cue keeps `engine_version` 1.0.0 and its bytes; the default is `encoding.events = reroll`.
- `encoding.events = cue` writes the state with `engine_version` 1.2.0 (`CUE_ENGINE_VERSION`), schema 1 only. The
  1.0.0 validator refuses a `cue` by name (`unsupported event: cue`), and the 1.2.0 validator also accepts every
  1.0.0 event, so a 1.2.0 state without cues is valid.
- A cue-encoded state shows, at every frame, what the reroll-encoded state of the same schedule shows
  (`test_cue_event.py`).
- The browser compiler reads engine 1.0.0 and 1.2.0 (a cue state compiles to Python's plan exactly, plan 1,
  silent audio), and the runtime accepts a plan-1 1.2.0 plan. Teaching them 1.2.0 was the versioned roll of the
  compiler and runtime pair (issue 140): a 1.0.0 state still compiles byte-identically, and existing share links
  keep their bytes (the roll digest is unchanged).

## Owner decisions

Decided 2026-11-15 (issue 71), from the measurements and recommendations in this document. Defaults are not
changed except where a decision says so.

1. **A `cue` event: yes, opt-in, engine 1.2.0.** Decided and built (see [The cue event](#the-cue-event)); the
   measurements that motivated it follow. Without one, each change to a loop is encoded as a run of `reroll`
   events searched until the engine's hash lands on the wanted clip, about one event per bank
   clip. A 10-minute N=7 state on a pool of 120 clips measured 28,061 `reroll` events (27,822 before the independence fix; measured on 2026-11-05, not regenerated by the drift guards), and
   `compile_plan` took 21.2 s (25.2 s earlier on a loaded machine; the scout measured about 31 s with scripts outside this repository). The event counts reproduce with `play(cfg("sticky"), 7, 600, 1, pool=120)`; the times depend on the machine. A `cue`
   event that pins a loop to a named source would need one event per change: this run had 517
   clip changes, and the scout's spike measured 501 events, about 51 KB and 4 s (measured outside this repository with scripts that are not in it, so not reproducible from it). It changes the
   state schema (old engines would reject it), so it has its own engine version, 1.2.0, and the old encoding
   stays the default so every existing state, share link and pinned digest is untouched.
2. **The default preset: `sticky`, unchanged.** `sticky` is the default for the command and the starting values
   of every setting (about 2.5 times as many same-theme pairs as the zero-gravity baseline at N=5; the generated table in [GRAVITY](GRAVITY.md) is kept equal to a fresh measurement by `tools/media/measure_gravity.py --check`, this sentence is not). `random`,
   `drift` and `magnetic` are the alternatives. Untagged material needs stronger settings to
   cluster. The studio's own default is a separate matter (it starts from its authored layouts and plays real
   clips only where a visitor supplies them), and nothing here changes it.
3. **`exclusion.untagged_policy`: default stays `allow`; shared builds pass `exclude`.** A deliberate
   tightening was made after the review: with
   `require_safety_clear` on (the default), a clip with no safety verdict at all (never
   tagged) is now excluded under either policy, because "make sure there is nothing bad in
   them" cannot hold for a clip nobody checked. `untagged_policy` governs only what is
   unknown about a clip that DOES carry a clear verdict: a missing sharing rating, a missing
   privacy flag, a missing minors flag. It defaults to `allow`, which shows such a clip; that
   is fine for a fully tagged personal corpus and too lax for anything shared.
   Decision: the library default stays `allow` because a play state is a private artifact (`play_state.py`
   refuses to write it inside a Git tree and tells the owner never to share it), because changing a default
   moves every pinned digest and every replay of an earlier `.play.json`, and because the library's one publishing
   path, `tools/media/build_public_demo.py`, does not use this setting at all: it applies its own owner-decided rules
   (needs-review, safety verdict, the four privacy flags, each failing closed on a missing fact) and by design reads
   neither the minors flag nor the sharing rating. For any play state that is shared, use `--set exclusion.untagged_policy=exclude`; it also drops clips with an unknown rating or
   an unknown flag. The tightening itself (a clip with no safety verdict is excluded under either value) stays:
   turning `require_safety_clear` off restores the old behaviour for untagged clips, and every other safety
   check with it.

Still open from the gravity lane, recorded in [GRAVITY](GRAVITY.md): hold times against short
Live Photos, the component weights, and whether gravity-driven swaps are wanted. Decisions on the speech policy,
the Live Photos export and the lab are in [LAB](../authoring/LAB.md#decisions) and issue 71.

## Known limits

- The measurements use synthetic pools; real tags may separate less cleanly.
- The scout's JavaScript port is not in this repository. Its successor is
  [`browser.play.js`](#play-modes-in-the-browser), held to byte parity with Python in Node and headless Chromium
  (#285); Firefox and WebKit are not run by its tests. It stops at the schedule and names what it does not port.
- The Studio plays a mode's opening clips for its seed: the schedule's later changes (holds, cooldowns, swaps)
  are not played there, and its clocking presets choose clips as `sticky` does without setting the panels' clocks
  (the Studio's own clocking control does that). The public library carries no capture times and no measured
  features, so the modes ordered by them (`chronological`, `calm_to_intense`, ...) are refused for it and the roll
  chooses the clips.
- A custom `base_state` must have no events or trims, and with clocking on its loops' rates and offsets are
  replaced by the clocked ones. The render-segment table assumes the default authored layouts and their loop
  rates, that is clocking off; a clocked state's segments are counted on the state itself.
- Clocking sets constant clocks. Nothing changes a loop's rate during a run (the state has no such event), so a
  tempo change over time, an accelerando, cannot be expressed; drift is a constant detuning, not a wander.
- The clock display is a text display (and JSON). The browser Studio has its own cycle display and clocking control
  ([Clocking](../authoring/BROWSER_STUDIO.md#clocking), #238), with `seeded` phases and drift drawn from the
  composition's seed exactly as here (#287).
- Swaps are not available for ordered shapes and rounds, and pins are not available for
  rounds; the configuration is refused.
