# Your own library, without downloading it all

A person can play their own Photos library in the Studio without first
downloading every original from iCloud. Each step asks only for the clips the
composition shows, and three tools check that the pieces still agree. This page
covers the Python and web side. The Mac app has [its own guide](../../tools/mac-app/README.md).
A plain folder of clips, not from Photos, becomes a library with the
[manifest builder](MANIFEST_BUILDER.md).

## 1. Request only the visible set

A Studio field shows at most twelve loops. `--visible N` (from 1 to 12) bounds a
request to the clips a demo of N panels plays.

```bash
python3 -m tools.media.export_photos_album --root /path/to/live-photos --visible 4
python3 -m tools.media.build_public_demo --root /path/to/live-photos --out /path/outside/repo --visible 4
```

- `export_photos_album --visible N` puts the first N album items (after
  `--offset`) in scope. Items already exported count toward the N and are not
  requested again. Nothing past them is asked of iCloud. A later run with a
  larger N requests only the difference. The run prints, for example,
  `visible set of 4: 2 already exported, 2 to request`.
- `build_public_demo --visible N` builds proxies for the first N selectable
  clips and records `visible` in its count report.
- `--visible` cannot be combined with `--limit`, and a value outside 1 to 12 is
  refused before anything is requested.

The selection, privacy and metadata rules of
[the public demo](PUBLIC_DEMO.md) are unchanged. Every proxy is still stripped
of GPS, capture time and device metadata and re-probed before the manifest is
written.

## 2. The Studio fetches clips as panels need them

In library mode the page reads `library/manifest.json` once and then fetches
clip files only when a panel needs one: the clips of the roll on screen, a
clip for a tapped panel, or the clips added when the panel count grows.

Fetches are ordered by need, at most two at a time:

1. Clips that a panel is waiting for go first, in panel order.
2. The next shuffle's clips are prefetched while the page is idle. A prefetch
   starts only while no panel clip is waiting or loading, so it never delays a
   panel. It is skipped when the browser asks to save data.
3. A clip queued for the next shuffle that a panel comes to need moves ahead
   of the other prefetches.

`SimvltaneaStudio.snapshot().library.queue` shows the queue as clip ids and
priorities (`panel` or `spare`), never tags.

## 3. Reconcile tagged proxies against the album

`tools.media.reconcile_library` reads the album inventory and the files that
describe its proxies. It reports every input that does not match. It never
writes.

```bash
python3 -m tools.media.reconcile_library --album /path/to/live-photos/album-ids.json \
    --index /path/to/library-root/photos_index.json --library /path/to/library-root/library \
    --tags /path/to/live-photos/analysis/tags
```

| Input | Option | What it is |
| --- | --- | --- |
| Album inventory | `--album` | JSON list of Photos media item ids (`album-ids.json`) |
| Import index | `--index` | `photos_index.json`: Photos id to clip id, plus refused ids |
| Proxy library | `--library` | Directory with `manifest.json` (`simvltanea.public-demo/1`) |
| Tag records | `--tags` | `analysis/tags/<uuid>.json` from `tag_clips` |
| Export manifest | `--export-manifest` | `export-manifest.jsonl` from `export_photos_album` |
| Export failures | `--export-failures` | `export-failures.jsonl` from `export_photos_album` |

A private export root has no `photos_index.json`. Reconcile it directly with
`--export-manifest`, `--export-failures` and `--tags`. Pass each log only
when the file exists: the exporter creates `export-failures.jsonl` after its
first failed attempt, so a root with no failures has none. A log that is named
but missing exits 2. The report adds an
`export` block of counts (album, exported, failed, tagged, exported but
untagged, unattempted) and lists, by id only, failed items, exported items not
in the album, exported items with no tag record and tag records not in the
album. Unattempted album items count as unmatched only with `--require-complete`.

`--library` is always paired with `--index`: the manifest alone cannot prove
which Photos assets were refused during import.

`--album` is required, together with at least one of the others. The report
names each kind of mismatch:

| Key | Meaning |
| --- | --- |
| `manifest_clips_not_in_index` | A proxy that no imported album item accounts for |
| `index_clips_not_in_manifest` | An import whose proxy is missing from the library |
| `index_items_not_in_album` | An import whose Photos item is not in the album |
| `skipped_items_not_in_album` | A refusal recorded for an item that is not in the album |
| `tag_records_not_in_album` | A tag record whose clip is not in the album |
| `untagged_manifest_clips` | A proxy with no keyword, mood, shot or palette |
| `malformed_inputs` | Entries that are not ids of the expected shape, per input |

Album items that are not imported yet are counted under `pending`, because
with `--visible` most of an album is expected to be absent.
`--require-complete` reports them as unmatched as well. The report holds ids
only: Photos ids, tag-record UUIDs and public clip ids, never names, captions,
tags or paths. `--counts-only` leaves the ids out too. The exit code is 0 when
everything matches, 1 when anything is unmatched and 2 when an input cannot be
read.

## 4. Check four panels play with sound

`tools.verification.verify_library_playback` opens the Studio in a silent
headless Chromium with a four-panel strips mix and checks three things:

- **Playback.** Exactly four panels play. Each one presents new video frames
  and advances its media time.
- **Sound.** After one real click the audio context runs, and each panel's own
  clip is routed into the mix with a gain above zero. An analyser tapped
  after each panel's gain must hear that clip (RMS of at least 0.001).
- **On demand.** The first clips requested are the four visible ones. Every
  clip requested is visible or prefetched for the next shuffle. Fewer clips
  are requested than the library holds, and none twice.

```bash
python3 -m tools.verification.verify_library_playback          # sixteen fixture clips under var/
python3 -m tools.verification.verify_library_playback --site var/site/deploy --json
```

Without `--site` it builds sixteen synthetic FFmpeg clips, each with its own
sine tone. It stages them with `stage_studio` and `stage_library_site` under
`var/proofs/library-playback/`, so no personal media is read. With `--site` it
serves an already staged site on 127.0.0.1 and only reads it. The browser is
muted at the source (see [silent browsers](../governance/SILENT_BROWSERS.md)):
the analysers read the Web Audio graph, and nothing is played on the host.
The exit code is 0 on a pass, 1 when a check fails and 2 when the site or
browser could not be prepared. `test_verify_library_playback` runs it on the
fixtures and on silent fixture clips, which must fail the sound check.

This is one headless Chromium on one machine. It makes no claim about Safari,
WebKit, phones or real footage.

## Not done here

- The Mac app's import picker has its own clip count and is not changed here.
- Publishing or redeploying the public site is a separate, owner-run step.
