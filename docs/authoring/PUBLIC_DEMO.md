# Public demo package

`tools/media/build_public_demo.py` turns exported, already-tagged Live Photos
clips into a public demo: small proxies plus a manifest the studio can load.
The private root is read-only input. Nothing is written into it.

```bash
python3 -m tools.media.build_public_demo --root /path/to/live-photos --out /path/outside/repo --dry-run
python3 -m tools.media.build_public_demo --root /path/to/live-photos --out /path/outside/repo --limit 20
```

`--visible N` (1 to 12) builds only the visible set of a demo of N panels: the
first N selectable clips. It cannot be combined with `--limit`. See
[your own library](OWN_LIBRARY.md) for exporting only those clips from Photos,
reconciling proxies against the album and checking playback.

`--out` must be outside the checkout or under `var/`, and must not contain the
private root. `--dry-run` prints counts only and writes nothing. Output is
counts only: no identifier, caption, file name or path of a single clip is
printed.

## Which clips are selected

A clip is published only if its tag record passes every rule. Each rule is a
named option, on by default, and can be relaxed with its `--no-...` form.
Unknown or missing facts exclude the clip.

| Rule | Option | Excludes the clip when |
| --- | --- | --- |
| needs_review | `--exclude-needs-review` | the record is not exactly `needs_review: false` |
| unsafe | `--exclude-unsafe` | safety is not verdict `clear` with no categories, or is missing |
| document_or_screen | `--exclude-document-or-screen` | the privacy flag is not exactly `false` |
| license_plate | `--exclude-license-plate` | the privacy flag is not exactly `false` |
| location_identifiable | `--exclude-location-identifiable` | the privacy flag is not exactly `false` |
| readable_text | `--exclude-readable-text` | the privacy flag is not exactly `false` |

Clips with no usable analysis, an unreadable record or no original video are
always excluded. The report lists how many clips each reason excluded (each
clip under the first reason that applies, plus the overlapping flag hits).

## Tag coverage of the album

The manifest lists the tagged clips but not how many clips the album holds.
`tools/media/tag_coverage.py` supplies that denominator from the inventories
under the private root and, optionally, checks the public manifest:

```bash
python3 -m tools.media.tag_coverage --root /path/to/live-photos --library /path/outside/repo
```

Source clips are the union of the album inventory (`album-ids.json`), the
export receipts, `export-manifest.jsonl` and the tag records. Each lands in
exactly one bucket, so `tagged + screened_out + untagged == source_clips`:

| Bucket | Meaning |
| --- | --- |
| `tagged` | A tag record that passes every rule above and has its original |
| `screened_out` | A tag record excluded, counted under the first rule that applies (`screened_out_by_rule`) |
| `untagged` | No tag record, by cause (`untagged_by_cause`) |

Untagged causes are `not_exported` (in the album, no export receipt),
`frame_extraction_failed`, `awaiting_batch` (uploaded, not collected yet) and
`not_yet_submitted`. The untagged clips are listed by album UUID in
`untagged_ids`. The rules take the same `--no-exclude-...` options as the
builder, so the `tagged` count matches what the builder would select.

With `--library DIR` or `--manifest FILE`, every clip in the public manifest
must carry at least one keyword, mood, shot or palette value. A clip without
tags fails the run with exit code 1 and is listed by its public id. An entry
without a valid public id cannot be checked, so it fails the run too; it is
counted under `malformed`, never echoed.

The report holds counts and ids only: no path, file name, caption, tag, GPS or
EXIF value. `--counts-only` leaves the ids out too. It is private output: keep
it beside the root, not in Git. Exit codes: 0 complete, 1 an untagged or
malformed clip in the manifest, 2 a refused `--root` or an
unreadable manifest, 5 a local file error.

## Audio

`--audio keep` is the default: the owner decided that people and their voices
may be published, so each proxy carries one AAC 64k mono stream. `--audio mute`
writes no audio stream at all. Metadata is stripped either way. Stage-time
verification fails if the output does not follow the chosen rule.

## Proxies and metadata stripping

Each proxy is H.264 `yuv420p`, at most 480 px on the long side after the
display rotation is applied, CRF 28, `+faststart`. Global, stream and chapter
metadata are dropped (`-map_metadata -1`, `-map_chapters -1`, bit-exact
muxing), so no GPS, creation time or device tags survive. HDR and 10-bit
sources are skipped rather than published with wrong colors.

Every output is re-probed with `ffprobe` before the manifest is written. The
check fails closed: unexpected streams, tags, side data (rotation), chapters,
non-empty metadata boxes, a wrong audio rule or a hash that does not match the
file name stop the run with exit code 3 and no manifest is written.

Files are named `clips/<first 12 hex of the SHA-256 of the proxy>.mp4`, so no
original identifier is public. A re-run reuses existing files and rewrites the
manifest atomically. Files in `clips/` that the manifest does not list are
reported as orphans and never deleted.

## Manifest schema

`manifest.json`, schema `simvltanea.public-demo/1`:

```json
{
  "schema": "simvltanea.public-demo/1",
  "clips": [
    {
      "id": "0123456789ab",
      "file": "clips/0123456789ab.mp4",
      "width": 270,
      "height": 480,
      "orientation": "portrait",
      "duration_seconds": 3.0,
      "bytes": 250000,
      "tags": {
        "keywords": ["sea", "light"],
        "mood": ["calm"],
        "shot": "wide",
        "palette": ["blue"]
      }
    }
  ]
}
```

`keywords` are limited to the first five short plain words. `mood`, `shot` and
`palette` come from the fixed tag vocabularies. Captions, people, sharing
notes, settings, subjects, original identifiers, timestamps and locations are
never copied.
