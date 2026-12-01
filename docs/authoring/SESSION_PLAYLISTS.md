# Session playlists

A session playlist is a plain JSON file that records what one play run showed:
the mode, the seed, the fully resolved settings and every clip, in the order it
appeared, by its stable id. Reopening the file on a library plays the same clips
at the same moments. The file names clips and nothing else, so it carries no
media and can travel to another copy of the same library.

## Save a session

Add `--save-session` to any `play_state` run. The state and its `.play.json`
record are written as before, and the playlist is written beside them:

```bash
python3 -m tools.media.play_state --root /path/to/private-root --out /path/to/private-root/play-state.json \
  --mode drift --n 4 --duration 120 --seed 7 --save-session /path/to/evening.session.json
```

The path follows the same rules as `--out`: a `.json` file under `var/work/` or
outside every Git working tree, replaced only with `--force`. It must be another
file than the state and its record.

## Reopen a session

```bash
python3 -m tools.media.play_state --root /path/to/private-root --out /path/to/private-root/reopened.json \
  --open-session /path/to/evening.session.json
```

The session supplies the mode, seed, loop count, duration, frame rate, layout
and settings. `--mode`, `--presets-file`, `--config`, `--set`, `--seed`, `--n`,
`--layout-preset`, `--duration`, `--fps`, `--anchor`, `--pin` and `--exclude-id`
are refused with `--open-session`. `--force`, `--verify-media` and
`--save-session` still apply. No `.play.json` record is written for a reopened
session: the session file is its record.

On a library that holds every clip of the session, the reopened state is byte
for byte the state of the original run. That includes the loops' clocks: the
configuration's `clocking` section (see
[Clocking](../architecture/PLAY_MODES.md#clocking-tempo-relationships-between-loops))
and the seed give every loop the rate and offset it had in the run.

### When the library lacks clips

The library under `--root` may not hold every clip, for example a second Mac
that has not exported them all, or a clip deleted since. The session's own
exclusion rules are applied to the library first, so a clip that has since been
tagged unsafe or private is hidden too. Each such clip is skipped, and the
command names it on standard error:

```text
skipped 2 clip(s) this library does not hold: 8F1C-..., 03AB-...
skipped 1 clip(s) the session's exclusion rules now hide: 77D2-...
replay: 3 change(s) to a skipped clip dropped (the loop holds its clip), 0 dropped so no clip plays on two loops at once, 1 loop(s) start on another session clip
```

The replay keeps the session's clips and moments, with these rules:

| Situation | What happens |
| --- | --- |
| A change would show a skipped clip | The change is dropped. The loop keeps showing its clip until its next change |
| A loop's first clip is skipped | The loop starts on its own next playable clip. Failing that, it starts on the first playable session clip that no other loop shows at frame 0 |
| A change would put a clip on a second loop | The change is dropped and counted. No clip ever plays on two loops at once |
| Fewer playable clips than loops | The session is refused and nothing is written |

Only clips named in the session are ever shown. Nothing is padded, repeated or
brought in from the rest of the library to fill a gap. Add
`--save-session <file>` to a reopen to keep what actually plays now. On a full
library that file is byte for byte the session you opened.

## The file

The schema is `simvltanea.play-session/1`. Keys are sorted and indented by two
spaces, with one final newline, so the same session always gives the same
bytes.

| Key | Meaning |
| --- | --- |
| `schema` | `simvltanea.play-session/1` |
| `mode` | The saved mode the run started from, or `null` when the run replayed a `--config` file |
| `seed` | The seed, equal to `config.seed` |
| `config`, `config_sha256` | The fully resolved play configuration (see [play modes](../architecture/PLAY_MODES.md)) and its digest; a `clocking` section left at its starting values is not part of the digest, so files written before that section existed still verify |
| `n`, `duration_seconds`, `fps` | Loop count, length and frame rate |
| `layout_preset` | The strips preset name or path, or `null` for the authored layouts |
| `loops` | Loop ids in panel order |
| `clips` | Every clip shown, by id, in the order it first appeared |
| `initial` | `[loop, clip]` for each loop at frame 0 |
| `changes` | Every change in the order it applies: `{"frame", "op": "show", "loop", "clip"}` or `{"frame", "op": "swap", "a", "b"}` |

The file holds no media, no source paths, no digests or durations of clips, and
no captions or tags. A file that breaks these rules is refused when it is read.
Unknown keys, a seed that differs from the configuration, a wrong digest,
malformed ids, frames out of order and a clip on two loops at once are all
refused.

**Treat the file like the `.play.json` record.** Clip ids are library
identifiers, such as Photos UUIDs. Anyone who holds the file learns which
library items played. Share it only with a library that holds the same clips,
such as your own second machine.

The code is in
[`play_session.py`](../../src/simvltanea/authoring/play_session.py). The tests
are in
[`test_play_session.py`](../../src/simvltanea/authoring/test_play_session.py)
and
[`test_play_session_cli.py`](../../tools/media/test_play_session_cli.py).
